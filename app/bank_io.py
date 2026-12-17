"""从旧题库快照、JSON 和 CSV 读取答题缓存。读取阶段不写入本机题库。"""

import csv
import io
import json
import math
import shutil
import sqlite3
import tempfile
import time
from contextlib import closing, contextmanager
from pathlib import Path

from courseark.answers.schema import make_hash, normalize_options


@contextmanager
def _snapshot(db_path):
    """在私有副本里恢复 WAL，避免打开原文件时创建或改写 SQLite 辅助文件。"""
    source = Path(db_path)
    if not source.is_file():
        raise FileNotFoundError(db_path)
    with tempfile.TemporaryDirectory(prefix="courseark-bank-") as directory:
        target = Path(directory) / "bank.db"
        shutil.copyfile(source, target)
        wal = Path(str(source) + "-wal")
        if wal.is_file():
            # 共享内存索引由 SQLite 从 WAL 重建，不能复用其他进程的锁状态。
            shutil.copyfile(wal, str(target) + "-wal")
        with _open_copy(target) as conn:
            yield conn


@contextmanager
def _open_copy(target):
    with closing(sqlite3.connect(target)) as conn:
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA trusted_schema=OFF")
            conn.execute("PRAGMA query_only=ON")
            if not conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='question_cache'"
            ).fetchone():
                raise ValueError("该数据库不包含 question_cache 表，不是有效的题库文件")
            yield conn
        except sqlite3.DatabaseError as exc:
            raise ValueError("文件不是有效的 SQLite 数据库，或题库表结构不符") from exc


def source_record_count(db_path: str) -> int:
    """统计时不为每一行构建对象或计算题目哈希。"""
    with _snapshot(db_path) as conn:
        return conn.execute(
            """SELECT COUNT(*) FROM question_cache
               WHERE trim(question_text) <> '' AND trim(answer) <> ''"""
        ).fetchone()[0]


def _metadata(raw):
    created = raw.get("created_at")
    count = raw.get("hit_count")
    created = time.time() if created in ("", None) else float(created)
    count = 1 if count in ("", None) else int(count)
    if not math.isfinite(created) or not 0 <= created <= 253402300799 or not 0 <= count < 2**63 - 1:
        raise ValueError("时间或次数超出范围")
    return created, count


def _record(raw, text, answer, options):
    created_at, hit_count = _metadata(raw)
    return {
        "hash": make_hash(text, options),
        "question_text": text,
        "question_type": str(raw.get("question_type") or "未知").strip(),
        "options": options,
        "answer": answer,
        "course_id": str(raw.get("course_id") or ""),
        "chapter_id": str(raw.get("chapter_id") or ""),
        "created_at": created_at,
        "hit_count": hit_count,
    }


def read_db_records(db_path: str, *, uploaded: bool = False) -> list:
    records = []
    # 上传文件已经在私有目录中，无需第二次复制。用户指定的路径始终先复制再打开。
    with (_open_copy(db_path) if uploaded else _snapshot(db_path)) as conn:
        rows = conn.execute(
            """SELECT question_text, question_type, options, answer,
                      course_id, chapter_id, created_at, hit_count FROM question_cache"""
        )
        for index, row in enumerate(rows, 1):
            text = str(row["question_text"] or "").strip()
            answer = str(row["answer"] or "").strip()
            if not text or not answer:
                continue
            # 保留原库的选项序列化形式，确保旧题目键仍可命中。
            try:
                records.append(_record(dict(row), text, answer, str(row["options"] or "")))
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError(f"题库第 {index} 条的时间或次数无效") from exc
    return records


def _options(raw):
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            pass
    if raw is None or raw == "":
        raw = []
    return normalize_options(raw)


def parse_import(content: str, fmt: str = "json") -> tuple:
    """逐条校验，返回可写入记录和具有原始行号的错误。"""
    records, errors = [], []
    content = content.removeprefix("\ufeff")
    if fmt == "csv":
        rows = csv.DictReader(io.StringIO(content), strict=True)
        try:
            if not rows.fieldnames or "question_text" not in rows.fieldnames:
                return [], ["CSV 缺少 question_text 列"]
        except csv.Error:
            return [], ["CSV 表头格式不正确"]
    else:
        try:
            rows = json.loads(content)
        except (ValueError, RecursionError):
            return [], ["JSON 解析失败，请检查文件格式"]
        if isinstance(rows, dict):
            rows = rows.get("items", rows.get("questions"))
        if not isinstance(rows, list):
            return [], ["JSON 结构应为数组，或包含 items/questions 数组"]
    try:
        for index, raw in enumerate(rows, 1):
            if not isinstance(raw, dict):
                errors.append(f"第{index}条不是对象")
                continue
            text = str(raw.get("question_text") or raw.get("question") or "").strip()
            answer = str(raw.get("answer") or "").strip()
            if not text or not answer:
                field = "question_text" if not text else "answer"
                errors.append(f"第{index}条缺少 {field}")
                continue
            try:
                records.append(_record(raw, text, answer, _options(raw.get("options"))))
            except (TypeError, ValueError, OverflowError, RecursionError):
                errors.append(f"第{index}条的选项、时间或次数无效")
    except csv.Error:
        return [], ["CSV 解析失败，请检查引号、字段长度和换行"]
    return records, errors
