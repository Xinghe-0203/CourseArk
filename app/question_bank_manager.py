"""
共享答题缓存管理

所有账号与 Worker 使用同一个 data/question_bank.db（本地答题缓存，只做同题复用）：
- 统计：总数、命中、按题型、按课程、最近写入
- 搜索：按题干模糊查询
- 导出：JSON / CSV
- 导入：先校验格式与数量并预览，按题目哈希去重，事务写入

WebUI 自己打开连接（WAL + busy_timeout），与 Worker 并发读写互不损坏。
"""

import csv
import io
import json
import os
import sqlite3
import time

from courseark.answers.schema import connect_cache, make_hash, normalize_options
from courseark.content.answer_quality import encoding_issues as _encoding_issues

from . import paths
from .bank_io import parse_import, read_db_records, source_record_count


def _cache_issues(question_text: str, answer: str) -> list:
    return _encoding_issues(question_text or "", "题干") + _encoding_issues(answer or "", "答案")


def _connect() -> sqlite3.Connection:
    return connect_cache(paths.QUESTION_BANK_FILE)


def _count_rows() -> int:
    """当前 WebUI 题库的题目数量"""
    conn = _connect()
    try:
        return int(conn.execute("SELECT COUNT(*) FROM question_cache").fetchone()[0] or 0)
    finally:
        conn.close()


def source_info() -> dict:
    """源 CLI 题库信息（界面用于显示可导入数量）"""
    exists = os.path.exists(paths.SOURCE_QUESTION_BANK)
    info = {
        "exists": exists,
        "path": paths.SOURCE_QUESTION_BANK,
        "source_total": 0,
        "current_total": _count_rows(),
    }
    if exists:
        try:
            info["source_total"] = source_record_count(paths.SOURCE_QUESTION_BANK)
        except (sqlite3.Error, ValueError, OSError) as exc:
            info["error"] = str(exc)
    return info


def import_from_source(overwrite: bool = False) -> dict:
    """把源 CLI 题库合并进来（源文件只读，重复题目按哈希跳过或覆盖）"""
    if not os.path.exists(paths.SOURCE_QUESTION_BANK):
        raise FileNotFoundError(paths.SOURCE_QUESTION_BANK)
    records = read_db_records(paths.SOURCE_QUESTION_BANK)
    result = merge_records(records, overwrite=overwrite)
    result["source"] = "cli"
    result["source_total"] = len(records)
    return result


def import_from_db_file(db_path: str, overwrite: bool = False, *, uploaded=False) -> dict:
    """从上传或指定的题库文件合并（先校验格式，再事务写入）"""
    records = read_db_records(db_path, uploaded=uploaded)
    if not records:
        return {"imported": 0, "updated": 0, "skipped": 0,
                "errors": ["文件中没有可导入的题目（缺少题干或答案）"], "error_count": 1}
    result = merge_records(records, overwrite=overwrite)
    result["source"] = "file"
    result["source_total"] = len(records)
    return result


def import_from_source_once():
    """首次启动时把源 CLI 的题库并入（同一题目按哈希去重，重复执行安全）"""
    if _count_rows() > 0:
        return {"imported": False, "reason": "题库已有内容"}
    if not os.path.exists(paths.SOURCE_QUESTION_BANK):
        return {"imported": False, "reason": "源题库不存在"}
    try:
        result = import_from_source(overwrite=False)
    except (sqlite3.Error, ValueError, OSError) as exc:
        return {"imported": False, "reason": f"源题库读取失败: {exc}"}
    return {"imported": True, "count": result.get("imported", 0), **result}


def counters() -> dict:
    """总览用的轻量统计：总数、命中、查询次数、命中率。

    stats() 每次都要把全表题目读出来逐条判断是否乱码；总览每次刷新都调用它，
    题库大了以后这是整页最慢的一步。这里只读计数，不扫描题目内容。
    """
    conn = _connect()
    try:
        total = conn.execute("SELECT COUNT(*) FROM question_cache").fetchone()[0]
        hits = conn.execute("SELECT COALESCE(SUM(hit_count), 0) FROM question_cache").fetchone()[0]
        counters = dict(conn.execute("SELECT key, value FROM question_stats").fetchall())
    finally:
        conn.close()
    lookups = int(counters.get("lookups", 0) or 0)
    cache_hits = int(counters.get("hits", 0) or 0)
    return {
        "total": int(total or 0),
        "hits": int(hits or 0),
        "lookups": lookups,
        "hit_rate": round(cache_hits / lookups, 4) if lookups else 0.0,
    }


def stats(days: int = 7, light: bool = False) -> dict:
    """答题缓存统计。light=True 时跳过「疑似乱码」的全表扫描（suspicious 记为 None）。"""
    conn = _connect()
    try:
        total = conn.execute("SELECT COUNT(*) FROM question_cache").fetchone()[0]
        hits = conn.execute("SELECT COALESCE(SUM(hit_count), 0) FROM question_cache").fetchone()[0]
        counters = dict(conn.execute("SELECT key, value FROM question_stats").fetchall())
        by_type = conn.execute(
            "SELECT question_type, COUNT(*) AS c FROM question_cache GROUP BY question_type ORDER BY c DESC"
        ).fetchall()
        by_course = conn.execute(
            """SELECT course_id, COUNT(*) AS c FROM question_cache
               WHERE course_id IS NOT NULL AND course_id != '' GROUP BY course_id ORDER BY c DESC LIMIT 20"""
        ).fetchall()
        recent = conn.execute(
            "SELECT COUNT(*) FROM question_cache WHERE created_at >= ?",
            (time.time() - days * 86400,),
        ).fetchone()[0]
        latest = conn.execute(
            "SELECT question_text, answer, created_at FROM question_cache ORDER BY created_at DESC LIMIT 5"
        ).fetchall()
        suspicious = None
        if not light:
            suspicious = 0
            for row in conn.execute("SELECT question_text, answer FROM question_cache"):
                if _cache_issues(row["question_text"], row["answer"]):
                    suspicious += 1
    finally:
        conn.close()

    total = int(total or 0)
    lookups = int(counters.get("lookups", 0) or 0)
    cache_hits = int(counters.get("hits", 0) or 0)
    return {
        "total": total,
        "hits": int(hits or 0),
        "lookups": lookups,
        # 命中率 = 命中次数 / 查询次数（由各 Worker 进程累计）
        "hit_rate": round(cache_hits / lookups, 4) if lookups else 0.0,
        "by_type": [{"type": row["question_type"] or "未知", "count": row["c"]} for row in by_type],
        "by_course": [{"course_id": row["course_id"], "count": row["c"]} for row in by_course],
        "recent_days": days,
        "recent_count": int(recent or 0),
        "suspicious": suspicious,
        "latest": [{"question": row["question_text"][:120], "answer": row["answer"],
                    "created_at": row["created_at"]} for row in latest],
    }


def search(keyword: str = "", question_type: str = "", limit: int = 50, offset: int = 0) -> dict:
    conn = _connect()
    try:
        clauses, params = [], []
        if keyword:
            clauses.append("question_text LIKE ?")
            params.append(f"%{keyword}%")
        if question_type:
            clauses.append("question_type = ?")
            params.append(question_type)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        total = conn.execute(f"SELECT COUNT(*) FROM question_cache {where}", tuple(params)).fetchone()[0]
        rows = conn.execute(
            f"""SELECT hash, question_text, question_type, options, answer, course_id, created_at, hit_count
                FROM question_cache {where} ORDER BY created_at DESC LIMIT ? OFFSET ?""",
            tuple(params) + (int(limit), int(offset)),
        ).fetchall()
    finally:
        conn.close()

    items = []
    for row in rows:
        try:
            options = json.loads(row["options"]) if row["options"] else []
        except ValueError:
            options = row["options"] or ""
        items.append({
            "hash": row["hash"],
            "question_text": row["question_text"],
            "question_type": row["question_type"],
            "options": options,
            "answer": row["answer"],
            "course_id": row["course_id"],
            "created_at": row["created_at"],
            "hit_count": row["hit_count"],
            "quality": _cache_issues(row["question_text"], row["answer"]),
        })
    return {"total": int(total or 0), "items": items}


# ============================================================
# 导入导出
# ============================================================

def export_json() -> str:
    conn = _connect()
    try:
        rows = conn.execute(
            """SELECT question_text, question_type, options, answer, course_id, chapter_id,
                      created_at, hit_count FROM question_cache ORDER BY created_at DESC"""
        ).fetchall()
    finally:
        conn.close()
    payload = []
    for row in rows:
        try:
            options = json.loads(row["options"]) if row["options"] else []
        except ValueError:
            options = row["options"] or ""
        payload.append({
            "question_text": row["question_text"],
            "question_type": row["question_type"],
            "options": options,
            "answer": row["answer"],
            "course_id": row["course_id"],
            "chapter_id": row["chapter_id"],
            "created_at": row["created_at"],
            "hit_count": row["hit_count"],
        })
    return json.dumps(payload, ensure_ascii=False, indent=2)


def export_csv() -> str:
    conn = _connect()
    try:
        rows = conn.execute(
            """SELECT question_text, question_type, options, answer, course_id, created_at, hit_count
               FROM question_cache ORDER BY created_at DESC"""
        ).fetchall()
    finally:
        conn.close()
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["question_text", "question_type", "options", "answer", "course_id",
                     "created_at", "hit_count"])
    for row in rows:
        writer.writerow([row["question_text"], row["question_type"], row["options"],
                         row["answer"], row["course_id"], row["created_at"], row["hit_count"]])
    return buffer.getvalue()


def _unique_records(records, overwrite=False):
    unique = {}
    for record in records:
        key = record["hash"]
        if overwrite or key not in unique:
            unique[key] = record
    return unique


def _existing_hashes(conn, keys):
    existing = set()
    keys = list(keys)
    for start in range(0, len(keys), 500):
        chunk = keys[start:start + 500]
        placeholders = ",".join("?" for _ in chunk)
        existing.update(row[0] for row in conn.execute(
            f"SELECT hash FROM question_cache WHERE hash IN ({placeholders})", chunk
        ))
    return existing


def preview_records(records: list, errors: list = None) -> dict:
    """同一次导入中的重复题只计一次新增，统计与写入使用相同键。"""
    unique = _unique_records(records)
    conn = _connect()
    try:
        new_count = len(unique) - len(_existing_hashes(conn, unique))
    finally:
        conn.close()
    return {
        "parsed": len(records),
        "new": new_count,
        "duplicate": len(records) - new_count,
        "errors": (errors or [])[:50],
        "error_count": len(errors or []),
    }


def preview_import(content: str, fmt: str = "json") -> dict:
    """导入前预览：解析数量、重复数量与错误"""
    records, errors = parse_import(content, fmt)
    return preview_records(records, errors)


def _immediate_transaction(conn: sqlite3.Connection):
    """写前取锁。连接的 busy_timeout 已限制等待时间，避免再叠加多轮重试。"""
    conn.execute("BEGIN IMMEDIATE")


def merge_records(records: list, overwrite: bool = False) -> dict:
    """先对本批次去重，再在同一个写事务中分块比对并批量写入。"""
    unique = _unique_records(records, overwrite)
    inserted = updated = 0
    errors = []
    if unique:
        conn = _connect()
        try:
            with conn:
                _immediate_transaction(conn)
                existing = _existing_hashes(conn, unique)
                conn.executemany(
                    """INSERT INTO question_cache
                       (hash, question_text, question_type, options, answer, course_id, chapter_id, created_at, hit_count)
                       VALUES (:hash, :question_text, :question_type, :options, :answer, :course_id,
                               :chapter_id, :created_at, :hit_count)""",
                    (item for key, item in unique.items() if key not in existing),
                )
                if overwrite and existing:
                    conn.executemany(
                        """UPDATE question_cache SET answer = :answer, question_type = :question_type,
                           question_text = :question_text, options = :options, course_id = :course_id,
                           chapter_id = :chapter_id WHERE hash = :hash""",
                        (unique[key] for key in existing),
                    )
            inserted = len(unique) - len(existing)
            updated = len(existing) if overwrite else 0
        except (sqlite3.Error, OverflowError, UnicodeError) as exc:
            busy = any(word in str(exc).lower() for word in ("busy", "locked"))
            errors.append("题库正在写入，请稍后重试" if busy else "写入题库失败，已回滚本批次")
        finally:
            conn.close()
    return {"imported": inserted, "updated": updated, "skipped": len(records) - inserted - updated,
            "errors": errors, "error_count": len(errors)}


def commit_import(content: str, fmt: str = "json", overwrite: bool = False) -> dict:
    """写入合法记录，解析错误和事务失败分别保留。"""
    records, errors = parse_import(content, fmt)
    result = merge_records(records, overwrite=overwrite)
    result["errors"] = (result["errors"] + errors)[:50]
    result["error_count"] += len(errors)
    return result


def delete_by_hash(question_hash: str) -> bool:
    conn = _connect()
    try:
        _immediate_transaction(conn)
        cursor = conn.execute("DELETE FROM question_cache WHERE hash = ?", (question_hash,))
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


def clear_cache() -> int:
    """清空全部本地答题缓存（含命中统计计数），返回删除的题目条数"""
    conn = _connect()
    try:
        _immediate_transaction(conn)
        cursor = conn.execute("DELETE FROM question_cache")
        deleted = cursor.rowcount
        conn.execute("DELETE FROM question_stats")
        conn.commit()
        return int(deleted or 0)
    finally:
        conn.close()


def clean_anomalies() -> int:
    """删除题干或答案含字体加密残留的缓存，返回删除条数。

    这些记录是旧版本/字体解码失败时写入的；Worker 的 lookup 已经会跳过它们，
    但残留记录仍会出现在界面上，所以提供一次性清理。
    """
    conn = _connect()
    try:
        _immediate_transaction(conn)
        hashes = [
            row["hash"] for row in conn.execute(
                "SELECT hash, question_text, answer FROM question_cache")
            if _cache_issues(row["question_text"], row["answer"])
        ]
        for question_hash in hashes:
            conn.execute("DELETE FROM question_cache WHERE hash = ?", (question_hash,))
        conn.commit()
        return len(hashes)
    finally:
        conn.close()
