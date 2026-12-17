"""
本地题库缓存模块 (SQLite)

提供题目缓存功能：
1. 缓存已回答过的题目及其答案
2. 重复题目直接从缓存获取
3. 记录命中次数

线程安全：使用threading.Lock确保并发访问安全。
"""

import os
import sqlite3
import threading
import time

from courseark.answers.schema import connect_cache, make_hash, normalize_options
from courseark.content.answer_quality import encoding_issues
from courseark.runtime import logger

from courseark.paths import get_user_data_path

# 多个 Worker 进程共享同一题库文件，写锁冲突时等待重试
WRITE_RETRY_TIMES = 5
WRITE_RETRY_DELAY = 0.4


class QuestionBank:
    """
    题库缓存管理器

    基于SQLite存储，使用WAL日志模式提高并发性能。

    Attributes:
        _lock (threading.Lock): 线程锁
        _conn (sqlite3.Connection): 数据库连接
    """

    def __init__(self, db_path: str = ""):
        if not db_path:
            db_path = get_user_data_path("question_bank.db")
        elif not os.path.isabs(db_path):
            db_path = get_user_data_path(db_path)
        self._lock = threading.Lock()
        self._conn = connect_cache(db_path, shared_threads=True)

    def _commit_with_retry(self) -> bool:
        """提交写入，遇跨进程写锁时退避重试"""
        for attempt in range(WRITE_RETRY_TIMES):
            try:
                self._conn.commit()
                return True
            except sqlite3.OperationalError as e:
                message = str(e).lower()
                if "locked" not in message and "busy" not in message:
                    raise
                time.sleep(WRITE_RETRY_DELAY * (attempt + 1))
        logger.warning("题库写入重试耗尽，本次答案未落库（不影响课程任务）")
        try:
            self._conn.rollback()
        except sqlite3.Error:
            pass
        return False

    _normalize_options = staticmethod(normalize_options)
    _make_hash = staticmethod(make_hash)

    def lookup(self, question_text: str, options=None) -> str | None:
        """查询题目答案，命中则增加计数。

        旧版本/字体解码失败时写入的答案可能含加密字体残留；这种缓存命中后
        会把乱码原样提交到学习通（用户能看到的就是乱码答案）。命中前先校验
        题干与答案，异常时按未命中处理，让调用方重新走 AI；不自动删除，
        用户可以在「答题缓存」页确认后批量清理。
        """
        opts_str = self._normalize_options(options)
        q_hash = self._make_hash(question_text, opts_str)
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT hash, answer FROM question_cache WHERE hash = ?", (q_hash,)
            ).fetchone()
            # 新旧题库分别用 [] 和空字符串表示无选项，优先精确键。
            if row is None and opts_str in ("[]", ""):
                q_hash = self._make_hash(question_text, "" if opts_str else "[]")
                row = self._conn.execute(
                    "SELECT hash, answer FROM question_cache WHERE hash = ?", (q_hash,)
                ).fetchone()
            if row:
                issues = (
                    encoding_issues(question_text, label="题干")
                    + encoding_issues(row[1] or "", label="答案")
                )
                if issues:
                    self._bump_stat("lookups")
                    self._bump_stat("rejected")
                    self._commit_with_retry()
                    logger.debug(
                        "答题缓存疑似乱码，已跳过: %s | %s",
                        question_text[:40], issues[0],
                    )
                    return None
                self._conn.execute(
                    "UPDATE question_cache SET hit_count = hit_count + 1 WHERE hash = ?",
                    (q_hash,),
                )
                self._bump_stat("lookups")
                self._bump_stat("hits")
                self._commit_with_retry()
                return row[1]
            self._bump_stat("lookups")
            self._commit_with_retry()
        return None

    def _bump_stat(self, key: str, amount: int = 1):
        """累计题库访问计数（与答案同事务提交，供命中率统计）"""
        self._conn.execute(
            """INSERT INTO question_stats(key, value) VALUES(?, ?)
               ON CONFLICT(key) DO UPDATE SET value = value + ?""",
            (key, amount, amount),
        )

    def batch_lookup(self, questions: list[dict]) -> dict[str, str]:
        """批量查询题目答案"""
        result = {}
        for q in questions:
            # 直接传原始options给lookup，由lookup内部调用_normalize_options
            ans = self.lookup(q.get("question_text", ""), q.get("options", ""))
            if ans:
                result[q.get("question_text", "")] = ans
        return result

    def save(self, question_text: str, question_type: str, answer: str,
             options=None, course_id: str = "", chapter_id: str = ""):
        """单条与批量写入共用校验、事务和命中数保留策略。"""
        self.batch_save([{
            "question_text": question_text, "question_type": question_type, "answer": answer,
            "options": options, "course_id": course_id, "chapter_id": chapter_id,
        }])

    def batch_save(self, questions: list[dict]):
        """写入失败时整批回滚，避免下次访问或关闭连接时意外提交半批数据。"""
        values = []
        for item in questions:
            question = item.get("question_text", "")
            answer = item.get("answer", "")
            if (not question or not answer or encoding_issues(question, label="题干")
                    or encoding_issues(answer, label="答案")):
                continue
            options = normalize_options(item.get("options"))
            values.append((
                make_hash(question, options), question, item.get("question_type", ""),
                options, answer, item.get("course_id", ""), item.get("chapter_id", ""), time.time(),
            ))
        if not values:
            return
        with self._lock, self._conn:
            self._conn.executemany(
                """INSERT INTO question_cache
                    (hash, question_text, question_type, options, answer, course_id, chapter_id, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(hash) DO UPDATE SET
                    question_text=excluded.question_text, question_type=excluded.question_type,
                    options=excluded.options, answer=excluded.answer, course_id=excluded.course_id,
                    chapter_id=excluded.chapter_id, created_at=excluded.created_at""", values,
            )
            self._commit_with_retry()

    def close(self):
        """写入操作都有明确的事务边界，关闭时不提交未完成的事务。"""
        with self._lock:
            self._conn.close()

    def stats(self) -> dict:
        """题库统计（总数、命中次数、命中率、按题型）"""
        with self._lock:
            total = self._conn.execute("SELECT COUNT(*) FROM question_cache").fetchone()[0]
            hits = self._conn.execute("SELECT COALESCE(SUM(hit_count), 0) FROM question_cache").fetchone()[0]
            counters = dict(self._conn.execute("SELECT key, value FROM question_stats").fetchall())
            by_type = self._conn.execute(
                "SELECT question_type, COUNT(*) FROM question_cache GROUP BY question_type"
            ).fetchall()
        lookups = int(counters.get("lookups", 0) or 0)
        cache_hits = int(counters.get("hits", 0) or 0)
        return {
            "total": int(total or 0),
            "hits": int(hits or 0),
            "lookups": lookups,
            # 命中率 = 命中次数 / 查询次数，无查询时为 0
            "hit_rate": round(cache_hits / lookups, 4) if lookups else 0.0,
            "by_type": {row[0] or "未知": row[1] for row in by_type},
        }
