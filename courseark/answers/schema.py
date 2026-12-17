"""答题缓存的表定义和历史记录兼容键，供应用和任务进程共同使用。"""
import hashlib
import json
import os
import sqlite3
import time


TABLE_SQL = """
CREATE TABLE IF NOT EXISTS question_cache (
    hash TEXT PRIMARY KEY,
    question_text TEXT NOT NULL,
    question_type TEXT NOT NULL,
    options TEXT DEFAULT '',
    answer TEXT NOT NULL,
    course_id TEXT DEFAULT '',
    chapter_id TEXT DEFAULT '',
    created_at REAL NOT NULL,
    hit_count INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS question_stats (
    key TEXT PRIMARY KEY,
    value INTEGER NOT NULL DEFAULT 0
)
"""


def connect_cache(path: str, *, shared_threads: bool = False) -> sqlite3.Connection:
    """在完整配置和建表后才返回连接，避免失败时泄漏文件锁。"""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    conn = sqlite3.connect(path, timeout=1.0, check_same_thread=not shared_threads)
    conn.row_factory = sqlite3.Row
    try:
        for attempt in range(5):
            try:
                conn.execute("PRAGMA journal_mode=WAL")
                if shared_threads:
                    conn.execute("PRAGMA synchronous=NORMAL")
                conn.executescript(TABLE_SQL)
                conn.execute("PRAGMA busy_timeout=30000")
                return conn
            except sqlite3.OperationalError as exc:
                busy = any(word in str(exc).lower() for word in ("busy", "locked"))
                if not busy or attempt == 4:
                    raise
                time.sleep(0.1 * (attempt + 1))
    except BaseException:
        conn.close()
        raise


def normalize_options(options) -> str:
    if isinstance(options, (list, dict)):
        return json.dumps(options, ensure_ascii=False, sort_keys=True)
    return str(options) if options else ""


def make_hash(question_text: str, options: str = "") -> str:
    return hashlib.md5((question_text + options).encode("utf-8")).hexdigest()
