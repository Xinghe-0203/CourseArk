"""
WebUI SQLite 持久化

表结构：
- courses     账号课程缓存（按账号隔离）
- course_catalog 课程作业 / 考试目录缓存（TTL 由调用方控制）
- runs        批次
- tasks       子任务（含参数快照、状态、进度、统计）
- task_events 结构化事件（消息与 payload 分开存储）
- presets     参数预设
- settings_meta 数据库版本与迁移信息

所有写操作串行化（单连接 + 线程锁），配合 WAL 支持 Web 进程多线程访问。
"""

import json
import os
import sqlite3
import threading
import time

from . import paths
from .courses import catalog_items, snapshot_rows

SCHEMA_VERSION = 4

# 单条事件 payload 序列化后的字节数上限（T6）：超过则截断为骨架，
# 防止大对象（整章题目、exam_stats 明细）撑爆 task_events 表。
MAX_PAYLOAD_JSON = 4000

# 事件批量缓冲（T6）：高频事件（log/media_progress）不再逐条 commit，
# 攒够条数或超时后一次性 executemany，读方法消费前强制 flush 保证读己之写。
EVENT_BUFFER_LIMIT = 8
EVENT_BUFFER_SECONDS = 2.0

_BUSINESS_EVENT = (
    "(event NOT IN ('log', 'task_progress', 'work_progress', 'media_progress', 'worker_exit') "
    "OR (event = 'log' AND level IN ('warning', 'error')))"
)

CATALOG_SCHEMA = """
CREATE TABLE IF NOT EXISTS course_catalog (
    account_id TEXT NOT NULL,
    course_id TEXT NOT NULL,
    class_id TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL,
    items_json TEXT DEFAULT '[]',
    fetched_at REAL NOT NULL,
    PRIMARY KEY (account_id, course_id, class_id, kind)
);
"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS courses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id TEXT NOT NULL,
    course_id TEXT NOT NULL,
    class_id TEXT NOT NULL,
    cpi TEXT DEFAULT '',
    name TEXT DEFAULT '',
    author TEXT DEFAULT '',
    if_open INTEGER DEFAULT 1,
    mission_fn INTEGER DEFAULT 0,
    mission_all INTEGER DEFAULT 0,
    raw_json TEXT DEFAULT '{}',
    synced_at REAL NOT NULL,
    progress_stale INTEGER NOT NULL DEFAULT 0,
    UNIQUE(account_id, course_id, class_id)
);
CREATE INDEX IF NOT EXISTS idx_courses_account ON courses(account_id);

CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    created_at REAL NOT NULL,
    source TEXT DEFAULT 'web',
    status TEXT DEFAULT 'pending',
    total INTEGER DEFAULT 0,
    note TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_runs_created ON runs(created_at DESC);

CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    run_id TEXT,
    account_id TEXT NOT NULL,
    account_label TEXT DEFAULT '',
    course_id TEXT DEFAULT '',
    class_id TEXT DEFAULT '',
    cpi TEXT DEFAULT '',
    course_name TEXT DEFAULT '',
    feature TEXT NOT NULL,
    status TEXT DEFAULT 'pending',
    params_json TEXT DEFAULT '{}',
    pid INTEGER,
    stage TEXT DEFAULT '',
    progress_json TEXT DEFAULT '{}',
    stats_json TEXT DEFAULT '{}',
    error TEXT DEFAULT '',
    created_at REAL NOT NULL,
    started_at REAL,
    finished_at REAL,
    retry_of TEXT,
    not_before REAL
);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
CREATE INDEX IF NOT EXISTS idx_tasks_run ON tasks(run_id);
CREATE INDEX IF NOT EXISTS idx_tasks_created ON tasks(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_tasks_account_recent ON tasks(account_id, created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_tasks_course_recent ON tasks(account_id, course_id, class_id, feature, created_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS task_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    account_id TEXT DEFAULT '',
    ts REAL NOT NULL,
    level TEXT DEFAULT 'info',
    event TEXT DEFAULT 'log',
    stage TEXT DEFAULT '',
    message TEXT DEFAULT '',
    payload_json TEXT DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_events_task ON task_events(task_id, id);
CREATE INDEX IF NOT EXISTS idx_events_ts ON task_events(ts DESC);

CREATE TABLE IF NOT EXISTS presets (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    params_json TEXT DEFAULT '{}',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS settings_meta (
    key TEXT PRIMARY KEY,
    value TEXT
);

""" + CATALOG_SCHEMA

# 非终态。重启时仅中断执行中的任务，保留等待调度的任务。
ACTIVE_STATUSES = (
    "pending", "starting", "logging_in", "loading_courses", "running",
    "pausing", "paused", "stopping",
)
TERMINAL_STATUSES = ("succeeded", "failed", "stopped", "interrupted")


# 重新执行保留原始记录。后继任务被用户停止时，原失败仍可继续处理。
_UNREPLACED = """NOT EXISTS (
    SELECT 1 FROM tasks newer WHERE newer.retry_of = tasks.id AND newer.status != 'stopped'
)"""

_ADD_TASK = """INSERT INTO tasks
    (id, run_id, account_id, account_label, course_id, class_id, cpi, course_name,
     feature, status, params_json, progress_json, stats_json, created_at, not_before, retry_of)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"""


def _task_values(task, run_id, now):
    def encode(field):
        return json.dumps(task.get(field, {}), ensure_ascii=False, allow_nan=False)

    return (
        task["id"], run_id, task["account_id"], task.get("account_label", ""),
        task.get("course_id", ""), task.get("class_id", ""), task.get("cpi", ""),
        task.get("course_name", ""), task["feature"], task.get("status", "pending"),
        encode("params"), encode("progress"), encode("stats"), task.get("created_at", now),
        task.get("not_before") or None, task.get("retry_of") or None,
    )


def _id_groups(values, size=400):
    """每个 ID 最多绑定两个值，兼容限制为 999 个参数的 SQLite。"""
    ids = list(dict.fromkeys(str(value) for value in values if value))
    for start in range(0, len(ids), size):
        yield ids[start:start + size]


def _marks(values):
    return ",".join("?" for _ in values)


class Database:
    def __init__(self, path: str = None):
        self.path = path or paths.DATABASE_FILE
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, timeout=30.0)
        self._conn.row_factory = sqlite3.Row
        self._event_buffer = []
        self._buffer_flushed_at = time.monotonic()
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA busy_timeout=30000")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        with self._lock:
            self._conn.executescript(SCHEMA)
            with self._conn:
                self._conn.execute("BEGIN IMMEDIATE")
                self._migrate()
                self._conn.execute(
                    "INSERT OR REPLACE INTO settings_meta(key, value) VALUES('schema_version', ?)",
                    (str(SCHEMA_VERSION),),
                )
            # Web 进程是任务事件的唯一写入方。清理历史不能导致 SSE 游标回退。
            maximum = self._conn.execute("SELECT COALESCE(MAX(id), 0) FROM task_events").fetchone()[0]
            self._event_id_floor = max(self._load_event_id_floor(), maximum)

    def _migrate(self):
        """在一个事务内升级旧数据库。课程和历史任务保留原值。"""
        columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(tasks)")}
        if "not_before" not in columns:
            self._conn.execute("ALTER TABLE tasks ADD COLUMN not_before REAL")

        if "retry_of" not in columns:
            self._conn.execute("ALTER TABLE tasks ADD COLUMN retry_of TEXT")
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_retry ON tasks(retry_of)")

        course_columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(courses)")}
        if "progress_stale" not in course_columns:
            self._conn.execute("ALTER TABLE courses ADD COLUMN progress_stale INTEGER NOT NULL DEFAULT 0")

        catalog_columns = {r["name"] for r in self._conn.execute("PRAGMA table_info(course_catalog)")}
        if "class_id" not in catalog_columns:
            self._migrate_catalog()

    def _migrate_catalog(self):
        """旧目录没有班级键。仅在班级唯一时关联到该班，避免错误复用。"""
        self._conn.execute("ALTER TABLE course_catalog RENAME TO old_course_catalog")
        self._conn.execute(CATALOG_SCHEMA)
        rows = self._conn.execute("""
            SELECT old.*, COALESCE(classes.class_id, '') AS class_id
            FROM old_course_catalog old LEFT JOIN (
                SELECT account_id, course_id, MIN(class_id) AS class_id
                FROM courses GROUP BY account_id, course_id HAVING COUNT(*) = 1
            ) classes USING(account_id, course_id)
        """)
        for row in rows:
            try:
                items = catalog_items(json.loads(row["items_json"] or "[]"))
            except (ValueError, TypeError):
                continue
            self._conn.execute(
                """INSERT INTO course_catalog(account_id, course_id, class_id, kind, items_json, fetched_at)
                   VALUES(?, ?, ?, ?, ?, ?)""",
                (row["account_id"], row["course_id"], row["class_id"], row["kind"],
                 json.dumps(items, ensure_ascii=False), row["fetched_at"]),
            )
        self._conn.execute("DROP TABLE old_course_catalog")

    def _load_event_id_floor(self) -> int:
        """事件 id 的历史最高水位。

        删除任务会连带删除它的事件行，其中可能就有全表最大的 id。若只看表内 MAX(id)，
        新事件会复用浏览器已经收到过的 id，SSE 的游标去重会把它们当成重复全部丢弃
        （表现为删过一条历史后界面不再自动刷新）。
        """
        try:
            row = self._conn.execute(
                "SELECT value FROM settings_meta WHERE key = 'event_id_floor'").fetchone()
            return int(row["value"]) if row else 0
        except (sqlite3.Error, TypeError, ValueError):
            return 0

    def close(self):
        with self._lock:
            self.flush_events()
            self._conn.close()

    # --------------------------------------------------------
    # 低层封装
    # --------------------------------------------------------

    def _execute(self, sql: str, params=()):
        with self._lock, self._conn:
            return self._conn.execute(sql, params)

    def _query(self, sql: str, params=()) -> list:
        with self._lock:
            # 事件读前先落缓冲，保证「读己之写」：刚 add_event 的事件立即可查
            if self._event_buffer:
                self.flush_events()
            return [dict(row) for row in self._conn.execute(sql, params).fetchall()]

    def _query_one(self, sql: str, params=()):
        rows = self._query(sql, params)
        return rows[0] if rows else None

    # --------------------------------------------------------
    # 课程缓存
    # --------------------------------------------------------

    def replace_courses(self, account_id: str, courses: list):
        """先校验完整快照，再用一个事务替换；失败后旧数据仍可读。"""
        with self._lock:
            rows = snapshot_rows(account_id, courses, self.list_courses(account_id), time.time())
            with self._conn:
                self._conn.execute("DELETE FROM courses WHERE account_id = ?", (account_id,))
                self._conn.executemany(
                    """INSERT INTO courses
                       (account_id, course_id, class_id, cpi, name, author, if_open,
                        mission_fn, mission_all, raw_json, synced_at, progress_stale)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", rows)

    def list_courses(self, account_id: str) -> list:
        return self._query(
            "SELECT * FROM courses WHERE account_id = ? ORDER BY name, course_id, class_id", (account_id,)
        )

    def recent_course_keys(self, account_id: str, since: float) -> list:
        """自动同步可复用的进度。新任务和仍在执行的任务都可能改变平台进度。"""
        rows = self._query(
            """SELECT c.course_id, c.class_id, c.cpi FROM courses c
               WHERE c.account_id = ? AND c.if_open = 1 AND c.progress_stale = 0
                 AND c.synced_at BETWEEN ? AND ?
                 AND NOT EXISTS (
                     SELECT 1 FROM tasks t WHERE t.account_id = c.account_id
                       AND t.course_id = c.course_id AND t.class_id = c.class_id
                       AND (t.started_at >= c.synced_at OR t.finished_at >= c.synced_at
                            OR t.status NOT IN ('pending','succeeded','stopped','failed','interrupted'))
                 )""", (account_id, since, time.time()))
        return [(r["course_id"], r["class_id"], r["cpi"]) for r in rows]

    def course_counts(self) -> dict:
        rows = self._query("SELECT account_id, COUNT(*) AS total FROM courses GROUP BY account_id")
        return {row["account_id"]: row["total"] for row in rows}

    def workspace_rows(self, account_ids, features, recent_limit=12) -> dict:
        """同一读窗口内批量取课程、当前任务、历史计数和各账号最新结果。

        先按账号对终态任务 ID 排序，限量后再读参数与统计，避免加载全部历史任务。
        """
        grouped = {}
        with self._lock:
            for ids in _id_groups(account_ids):
                grouped.update({key: {"courses": [], "tasks": [], "recent": [], "statuses": {}}
                                for key in ids})
                courses = self._query(
                    f"""SELECT account_id, course_id, class_id, cpi, name, author, if_open,
                               mission_fn, mission_all, synced_at, progress_stale
                        FROM courses WHERE account_id IN ({_marks(ids)})
                        ORDER BY account_id, name, course_id, class_id""", ids)
                indexed = {}
                for row in courses:
                    row["task_history"] = {}
                    grouped[row["account_id"]]["courses"].append(row)
                    indexed[row["account_id"], row["course_id"], row["class_id"]] = row
                scope = f"account_id IN ({_marks(ids)}) AND feature IN ({_marks(features)})"
                params = (*ids, *features)
                # 账号的最近 12 条完整结果不覆盖全部课程。额外只取各班级、功能的
                # 最近一条终态任务索引和历史总数，避免读取所有参数和任务点明细。
                if indexed:
                    history = self._query(
                        f"""WITH ranked AS (
                                SELECT account_id, course_id, class_id, feature, id, status,
                                       ROW_NUMBER() OVER (
                                           PARTITION BY account_id, course_id, class_id, feature
                                           ORDER BY created_at DESC, id DESC
                                       ) AS position,
                                       COUNT(*) OVER (
                                           PARTITION BY account_id, course_id, class_id, feature
                                       ) AS n
                                FROM tasks WHERE {scope} AND status IN ({_marks(TERMINAL_STATUSES)})
                            )
                            SELECT * FROM ranked WHERE position = 1""", (*params, *TERMINAL_STATUSES))
                    for row in history:
                        course = indexed.get((row["account_id"], row["course_id"], row["class_id"]))
                        if course is not None:
                            course["task_history"][row["feature"]] = {
                                "id": row["id"], "status": row["status"], "count": row["n"],
                            }
                counts = self._query(
                    f"SELECT account_id, status, COUNT(*) AS n FROM tasks WHERE {scope} "
                    "GROUP BY account_id, status", params)
                for row in counts:
                    grouped[row["account_id"]]["statuses"][row["status"]] = row["n"]
                current = self._query(
                    f"""SELECT * FROM tasks WHERE {scope} AND status IN ({_marks(ACTIVE_STATUSES)})
                        ORDER BY account_id, created_at DESC, id DESC""", (*params, *ACTIVE_STATUSES))
                recent = self._query(
                    f"""WITH ranked AS (
                            SELECT id, ROW_NUMBER() OVER (
                                PARTITION BY account_id ORDER BY created_at DESC, id DESC
                            ) AS position
                            FROM tasks WHERE {scope} AND status IN ({_marks(TERMINAL_STATUSES)})
                        )
                        SELECT * FROM tasks WHERE id IN (SELECT id FROM ranked WHERE position <= ?)
                        ORDER BY account_id, created_at DESC, id DESC""",
                    (*params, *TERMINAL_STATUSES, recent_limit))
                for row in current:
                    grouped[row["account_id"]]["tasks"].append(row)
                for row in recent:
                    grouped[row["account_id"]]["recent"].append(row)
        return grouped

    def get_course(self, account_id: str, course_id: str, class_id: str = "") -> dict:
        if class_id:
            row = self._query_one(
                "SELECT * FROM courses WHERE account_id = ? AND course_id = ? AND class_id = ?",
                (account_id, course_id, class_id),
            )
        else:
            matches = self._query(
                "SELECT * FROM courses WHERE account_id = ? AND course_id = ? LIMIT 2",
                (account_id, course_id),
            )
            if len(matches) > 1:
                raise ValueError("这门课有多个班级，请指定班级后读取目录")
            row = matches[0] if matches else None
        return row

    # --------------------------------------------------------
    # 课程目录缓存（作业 / 考试列表）
    # --------------------------------------------------------

    def get_catalog(self, account_id: str, course_id: str, kind: str, *, class_id: str = ""):
        row = self._query_one(
            "SELECT * FROM course_catalog WHERE account_id = ? AND course_id = ? AND class_id = ? AND kind = ?",
            (account_id, course_id, class_id, kind),
        )
        if not row:
            return None
        try:
            row["items"] = catalog_items(json.loads(row.pop("items_json") or "[]"))
        except (TypeError, ValueError):
            return None
        return row

    def save_catalog(self, account_id: str, course_id: str, kind: str, items: list,
                     fetched_at: float = None, *, class_id: str = "") -> dict:
        clean = catalog_items(items)
        stamp = float(fetched_at if fetched_at is not None else time.time())
        self._execute(
            """INSERT OR REPLACE INTO course_catalog(account_id, course_id, class_id, kind, items_json, fetched_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (account_id, course_id, class_id, kind, json.dumps(clean, ensure_ascii=False), stamp),
        )
        return {"account_id": account_id, "course_id": course_id, "class_id": class_id,
                "kind": kind, "items": clean, "fetched_at": stamp}

    def delete_catalog(self, account_id: str, course_id: str = "", kind: str = "") -> int:
        clauses = ["account_id = ?"]
        params = [account_id]
        if course_id:
            clauses.append("course_id = ?")
            params.append(course_id)
        if kind:
            clauses.append("kind = ?")
            params.append(kind)
        cursor = self._execute(
            f"DELETE FROM course_catalog WHERE {' AND '.join(clauses)}", tuple(params))
        return int(cursor.rowcount or 0)

    # --------------------------------------------------------
    # 批次
    # --------------------------------------------------------

    def create_run(self, run_id: str, total: int, source: str = "web", note: str = "") -> dict:
        self._execute(
            "INSERT INTO runs(id, created_at, source, status, total, note) VALUES(?, ?, ?, 'running', ?, ?)",
            (run_id, time.time(), source, total, note),
        )
        return self.get_run(run_id)

    def create_run_with_tasks(self, run_id: str, tasks: list, note: str = "") -> dict:
        """批次与子任务在同一把锁内一次写入。

        「清理空批次」与「新建批次」都只看 tasks 表：若批次先落库、子任务随后才写，
        中间被清理线程插进来就会把刚建的批次当成空批次删掉。
        """
        now = time.time()
        values = [_task_values(task, run_id, now) for task in tasks]
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO runs(id, created_at, source, status, total, note) VALUES(?, ?, 'web', 'running', ?, ?)",
                (run_id, now, len(tasks), note),
            )
            self._conn.executemany(_ADD_TASK, values)
        return self.get_run(run_id)

    def run_notes(self, run_ids: list) -> dict:
        return {row["id"]: row["note"] for ids in _id_groups(run_ids)
                for row in self._query(f"SELECT id, note FROM runs WHERE id IN ({_marks(ids)})", ids)}

    def get_run(self, run_id: str):
        return self._query_one("SELECT * FROM runs WHERE id = ?", (run_id,))

    def list_runs(self, limit: int = 50, offset: int = 0) -> list:
        return self._query(
            """SELECT r.*, (SELECT COUNT(*) FROM tasks t WHERE t.run_id = r.id) AS tasks
               FROM runs r ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?""", (limit, offset)
        )

    def refresh_run_status(self, run_id: str):
        """根据子任务状态汇总批次状态"""
        rows = self._query(f"SELECT status, COUNT(*) AS c FROM tasks WHERE run_id = ? "
                           f"AND {_UNREPLACED} GROUP BY status", (run_id,))
        counts = {row["status"]: row["c"] for row in rows}
        if not counts:
            return
        active = sum(counts.get(status, 0) for status in ACTIVE_STATUSES)
        if active:
            status = "running"
        elif counts.get("failed", 0) and (counts.get("failed", 0) == sum(counts.values())):
            status = "failed"
        elif counts.get("failed", 0) or counts.get("interrupted", 0):
            status = "partial"
        elif counts.get("stopped", 0) and not counts.get("succeeded", 0):
            status = "stopped"
        else:
            status = "succeeded"
        self._execute("UPDATE runs SET status = ? WHERE id = ?", (status, run_id))

    # --------------------------------------------------------
    # 任务
    # --------------------------------------------------------

    def create_task(self, task: dict) -> dict:
        self._execute(_ADD_TASK, _task_values(task, task.get("run_id"), time.time()))
        return self.get_task(task["id"])

    def get_task(self, task_id: str):
        return self._query_one("SELECT * FROM tasks WHERE id = ?", (task_id,))

    def task_for_event(self, task_id: str):
        # 事件处理只读取任务行，避免在写入每条 Worker 日志前刷新缓冲。

        with self._lock:
            row = self._conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            return dict(row) if row else None

    def get_tasks(self, task_ids: list) -> list:
        """按 id 批量取任务行（保持传入顺序）。"""
        ids = list(dict.fromkeys(str(value) for value in task_ids if value))
        if not ids:
            return []
        rows = {}
        chunk = 500
        for start in range(0, len(ids), chunk):
            part = ids[start:start + chunk]
            rows.update({row["id"]: row for row in self._query(
                "SELECT * FROM tasks WHERE id IN (%s)" % ",".join("?" for _ in part), tuple(part))})
        return [rows[task_id] for task_id in ids if task_id in rows]

    def update_task(self, task_id: str, **fields):
        with self._lock, self._conn:
            self._update_task(task_id, fields)

    def _update_task(self, task_id: str, fields: dict):
        allowed = {
            "status", "stage", "pid", "progress_json", "stats_json", "error",
            "started_at", "finished_at", "account_label", "course_name", "not_before",
        }
        updates = {key: value for key, value in fields.items() if key in allowed}
        if not updates:
            return
        assignments = ", ".join(f"{key} = ?" for key in updates)
        self._conn.execute(f"UPDATE tasks SET {assignments} WHERE id = ?", (*updates.values(), task_id))

    def set_task_status(self, task_id: str, status: str, error: str = None,
                        finished: bool = False):
        """单语句条件更新（T6 CAS 化）：started_at 只在为空时补写，
        消除「读 started_at → 决定是否写」的读改写竞争窗口"""
        now = time.time()
        assignments = ["status = ?"]
        params = [status]
        if error is not None:
            assignments.append("error = ?")
            params.append(error)
        if finished:
            assignments.append("finished_at = ?")
            params.append(now)
        if status in ("running", "logging_in", "loading_courses", "starting"):
            assignments.append("started_at = COALESCE(NULLIF(started_at, 0), ?)")
            params.append(now)
        params.append(task_id)
        self._execute(
            f"UPDATE tasks SET {', '.join(assignments)} WHERE id = ?",
            tuple(params),
        )

    @staticmethod
    def _task_filter_clause(filters: dict) -> tuple:
        """构造任务过滤条件，list 与 count 共用，避免总数与列表口径不一致"""
        filters = filters or {}
        clauses, params = [], []
        if filters.get("actionable"):
            clauses.extend(["status IN ('failed','interrupted')", _UNREPLACED])
            # 其它入口排入同一课程和班级的任务也暂时消除提醒，不能依赖列表截取的前几百条。
            clauses.append(f"""NOT EXISTS (
                SELECT 1 FROM tasks busy WHERE busy.account_id = tasks.account_id
                  AND busy.course_id = tasks.course_id AND busy.class_id = tasks.class_id
                  AND busy.feature = tasks.feature AND busy.status IN ({_marks(ACTIVE_STATUSES)})
            )""")
            params.extend(ACTIVE_STATUSES)
            enabled = filters.get("enabled_ids")
            if enabled is not None:
                clauses.append(f"account_id IN ({_marks(enabled)})" if enabled else "0")
                params.extend(enabled)
            dismissed = filters.get("dismissed")
            if dismissed:
                clauses.append(f"id NOT IN ({_marks(dismissed)})")
                params.extend(dismissed)
        if filters.get("status"):
            statuses = filters["status"]
            if isinstance(statuses, str):
                statuses = [s for s in statuses.split(",") if s]
            if statuses:
                placeholders = ",".join("?" for _ in statuses)
                clauses.append(f"status IN ({placeholders})")
                params.extend(statuses)
        if filters.get('feature'):
            feature_values = [v for v in str(filters['feature']).split(',') if v]
            clauses.append('feature IN (' + ','.join('?' for _ in feature_values) + ')')
            params.extend(feature_values)
        for field in ("account_id", "run_id", "course_id"):
            if filters.get(field):
                clauses.append(f"{field} = ?")
                params.append(filters[field])
        if filters.get("since"):
            clauses.append("created_at >= ?")
            params.append(float(filters["since"]))
        if filters.get("until"):
            clauses.append("created_at <= ?")
            params.append(float(filters["until"]))
        if filters.get("finished_before"):
            # 清理历史用：只选「在此之前就已结束」的任务
            clauses.append("finished_at IS NOT NULL AND finished_at <= ?")
            params.append(float(filters["finished_before"]))
        if filters.get("q"):
            clauses.append("(course_name LIKE ? OR account_label LIKE ?)")
            like = f"%{filters['q']}%"
            params.extend([like, like])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        return where, params

    def list_tasks(self, filters: dict = None, limit: int = 100, offset: int = 0) -> list:
        where, params = self._task_filter_clause(filters)
        params.extend([limit, offset])
        return self._query(
            f"SELECT * FROM tasks {where} ORDER BY created_at DESC LIMIT ? OFFSET ?", tuple(params)
        )

    def actionable_course_count(self, filters):
        where, params = self._task_filter_clause(filters)
        row = self._query_one(
            "SELECT COUNT(*) AS n FROM (SELECT account_id, course_id, class_id, feature "
            f"FROM tasks {where} GROUP BY account_id, course_id, class_id, feature)", params)
        return row["n"]

    def count_tasks(self, filters: dict = None) -> int:
        where, params = self._task_filter_clause(filters)
        row = self._query_one(f"SELECT COUNT(*) AS c FROM tasks {where}", tuple(params))
        return int(row["c"]) if row else 0

    def active_task_ids(self) -> list:
        rows = self._query("SELECT id FROM tasks WHERE status IN (%s)" % ",".join(
            "?" for _ in ACTIVE_STATUSES), ACTIVE_STATUSES)
        return [row["id"] for row in rows]

    def pending_tasks(self, limit: int = 50, offset: int = 0, due_only: bool = True) -> list:
        """排队中的任务，先创建的先执行。due_only=True 时不含未到定时开始时间的任务。"""
        clause = "AND (not_before IS NULL OR not_before <= ?)" if due_only else ""
        params = ([time.time()] if due_only else []) + [int(limit), int(offset)]
        return self._query(
            f"SELECT * FROM tasks WHERE status = 'pending' {clause} "
            "ORDER BY created_at ASC, id ASC LIMIT ? OFFSET ?", tuple(params))

    def pending_queue(self) -> list:
        """全部排队任务的调度顺序（含未到时间的定时任务）：[{id, account_id, not_before}]"""
        return self._query(
            "SELECT id, account_id, COALESCE(not_before, 0) AS not_before "
            "FROM tasks WHERE status = 'pending' ORDER BY created_at ASC, id ASC")

    def find_active_duplicate(self, account_id: str, course_id: str, class_id: str,
                              feature: str, exclude_id: str = "") -> list:
        """同一「账号 + 课程 + 班级 + 功能」尚未结束的任务（续跑幂等用，不限条数）。

        不含 stopping：它马上就会结束，把它当作「已有在途任务」会让续跑凭空消失。
        """
        statuses = [status for status in ACTIVE_STATUSES if status != "stopping"]
        placeholders = ",".join("?" for _ in statuses)
        return self._query(
            f"""SELECT * FROM tasks
                WHERE account_id = ? AND course_id = ? AND class_id = ? AND feature = ?
                  AND status IN ({placeholders}) AND id != ?
                ORDER BY CASE WHEN retry_of = ? THEN 0 ELSE 1 END, created_at, id""",
            (account_id, course_id or "", class_id or "", feature, *statuses, exclude_id, exclude_id))

    def terminal_task_ids_before(self, cutoff: float, limit: int = 500) -> list:
        """结束时间早于 cutoff 的终态任务 id（保留期自动清理用），按结束时间从旧到新。"""
        placeholders = ",".join("?" for _ in TERMINAL_STATUSES)
        rows = self._query(
            f"""SELECT id FROM tasks
                WHERE status IN ({placeholders}) AND finished_at IS NOT NULL AND finished_at < ?
                ORDER BY finished_at ASC LIMIT ?""",
            (*TERMINAL_STATUSES, float(cutoff), int(limit)),
        )
        return [row["id"] for row in rows]

    def delete_tasks(self, task_ids: list, drop_empty_runs: bool = True, chunk: int = 200) -> int:
        """
        删除任务及其全部事件，返回删除的任务数。调用方须保证都是终态任务。

        同一把锁内完成：先落事件缓冲（否则缓冲里的事件会在任务删除后又被写回，
        成为指向不存在任务的孤儿行），删完再把没有任何任务的空批次一并清掉。
        """
        ids = [str(value) for value in task_ids if value]
        if not ids:
            return 0
        deleted = 0
        with self._lock:
            self.flush_events()
            try:
                for start in range(0, len(ids), chunk):
                    part = ids[start:start + chunk]
                    placeholders = ",".join("?" for _ in part)
                    self._conn.execute(
                        f"DELETE FROM task_events WHERE task_id IN ({placeholders})", tuple(part))
                    cursor = self._conn.execute(
                        f"DELETE FROM tasks WHERE id IN ({placeholders})", tuple(part))
                    deleted += cursor.rowcount or 0
                if drop_empty_runs:
                    self._conn.execute(
                        "DELETE FROM runs WHERE id NOT IN "
                        "(SELECT run_id FROM tasks WHERE run_id IS NOT NULL)")
                self._conn.commit()
            except sqlite3.Error:
                self._conn.rollback()
                raise
        return deleted

    def stale_active_count(self, older_than: float) -> int:
        """开始时间早于 older_than（Unix 秒）却仍未结束的任务数（环境自检用：
        正常情况下它们都该有对应的后台进程）。"""
        statuses = [status for status in ACTIVE_STATUSES if status != "pending"]
        placeholders = ",".join("?" for _ in statuses)
        row = self._query_one(
            f"""SELECT COUNT(*) AS c FROM tasks
                WHERE status IN ({placeholders}) AND started_at IS NOT NULL AND started_at < ?""",
            (*statuses, float(older_than)),
        )
        return int(row["c"]) if row else 0

    def count_active(self) -> int:
        row = self._query_one(
            "SELECT COUNT(*) AS c FROM tasks WHERE status IN (%s)"
            % ",".join("?" for _ in ACTIVE_STATUSES if _ != "pending"),
            tuple(status for status in ACTIVE_STATUSES if status != "pending"),
        )
        return int(row["c"]) if row else 0

    # --------------------------------------------------------
    # 事件
    # --------------------------------------------------------

    def _truncate_payload(self, payload) -> str:
        """payload 序列化；超过 MAX_PAYLOAD_JSON 时降级为骨架（保键名 + 预览）"""
        raw = json.dumps(payload or {}, ensure_ascii=False)
        if len(raw) <= MAX_PAYLOAD_JSON:
            return raw
        keys = list((payload or {}).keys())
        skeleton = {
            "truncated": True,
            "keys": keys[:20],
            "preview": raw[:600],
        }
        return json.dumps(skeleton, ensure_ascii=False)

    def add_event(self, task_id: str, account_id: str, event: str, message: str,
                  level: str = "info", stage: str = "", payload: dict = None,
                  ts: float = None, *, task_updates: dict = None) -> int:
        """状态变化和对应事件原子提交。普通日志按批次写入，共享单调递增的 SSE 游标。"""
        serialized = self._truncate_payload(payload)
        with self._lock:
            self._event_id_floor += 1
            event_id = self._event_id_floor
            record = (event_id, task_id, account_id or "", ts if ts is not None else time.time(),
                      level or "info", event or "log", stage or "", message or "", serialized)
            if task_updates:
                # 提交失败时旧缓冲保持原样，不能在重试时单独写入一条未生效的状态事件。
                with self._conn:
                    self._update_task(task_id, task_updates)
                    self._insert_events([*self._event_buffer, record])
                self._clear_event_buffer()
            else:
                self._event_buffer.append(record)
                if (len(self._event_buffer) >= EVENT_BUFFER_LIMIT
                        or time.monotonic() - self._buffer_flushed_at >= EVENT_BUFFER_SECONDS):
                    self.flush_events()
            return event_id

    def _insert_events(self, rows):
        self._conn.executemany(
            """INSERT INTO task_events(id, task_id, account_id, ts, level, event, stage, message, payload_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            rows,
        )
        self._conn.execute(
            "INSERT OR REPLACE INTO settings_meta(key, value) VALUES('event_id_floor', ?)",
            (str(self._event_id_floor),),
        )

    def _clear_event_buffer(self):
        self._event_buffer.clear()
        self._buffer_flushed_at = time.monotonic()

    def flush_events(self):
        """只在事务成功提交后清空缓冲。磁盘短暂不可写时，后续读写仍可重试。"""
        with self._lock:
            if self._event_buffer:
                with self._conn:
                    self._insert_events(self._event_buffer)
                self._clear_event_buffer()

    def list_events(self, task_id: str, after_id: int = 0, limit: int = 200,
                    level: str = None, event: str | tuple[str, ...] = None, latest: bool = False,
                    business: bool = False, stage: str = None,
                    since: float = 0, until: float = 0,
                    q: str = None, before_id: int = 0) -> list:
        clauses = ["task_id = ?", "id > ?"]
        params = [task_id, int(after_id or 0)]
        if before_id:
            clauses.append("id < ?")
            params.append(int(before_id))
        if level and level != "all":
            if level == "problem":
                clauses.append("level IN ('warning', 'error')")
            else:
                clauses.append("level = ?")
                params.append(level)
        if isinstance(event, tuple):
            if not event:
                return []
            clauses.append(f"event IN ({_marks(event)})")
            params.extend(event)
        elif event and event != "all":
            clauses.append("event = ?")
            params.append(event)
        # v2.4.0 T10.8：日志页检索扩展——阶段/时间窗/关键词，与 after_id 游标可组合
        if stage and stage != "all":
            clauses.append("stage = ?")
            params.append(stage)
        if since:
            clauses.append("ts >= ?")
            params.append(float(since))
        if until:
            clauses.append("ts <= ?")
            params.append(float(until))
        if q:
            clauses.append("(message LIKE ? OR payload_json LIKE ?)")
            like = f"%{q}%"
            params.extend([like, like])
        if business:
            # 独立读取业务动态，频繁播放上报与 DEBUG 日志不会挤掉处理结果。
            clauses.append(_BUSINESS_EVENT)
        params.append(int(limit))
        order = "DESC" if latest else "ASC"
        rows = self._query(
            f"SELECT * FROM task_events WHERE {' AND '.join(clauses)} ORDER BY id {order} LIMIT ?",
            tuple(params),
        )
        return list(reversed(rows)) if latest else rows

    def recent_events(self, limit: int = 100) -> list:
        return self._query(
            "SELECT * FROM task_events ORDER BY id DESC LIMIT ?", (int(limit),)
        )

    def problem_events(self, limit: int = 100) -> list:
        """最新 warning/error 事件（T10.8：总览 level=problem 视图）。"""
        return self._query(
            "SELECT * FROM task_events WHERE level IN ('warning', 'error') "
            "ORDER BY id DESC LIMIT ?",
            (int(limit),),
        )

    def prune_events(self, days: int) -> int:
        """删除 days 天前的事件行，返回删除条数。

        task_events 只增不减会让长期运行的库无限膨胀（v2.4.0 T10）；
        调用方（调度器）每小时节流调用一次。缓冲中的行不受影响——它们的
        ts 一定是刚刚产生的，远新于保留窗口。
        """
        try:
            days = int(days)
        except (TypeError, ValueError):
            return 0
        if days <= 0:
            return 0
        cutoff = time.time() - days * 86400
        with self._lock:
            self.flush_events()  # 先落缓冲，避免删到未落库行时窗口错位
            cursor = self._conn.execute(
                "DELETE FROM task_events WHERE ts < ?", (cutoff,)
            )
            removed = cursor.rowcount or 0
            self._conn.commit()
        return removed

    # --------------------------------------------------------
    # 批量预取（v2.4.0 T5：列表端点 N+1 消灭）
    # --------------------------------------------------------

    def work_plans_batch(self, task_ids: list) -> dict:
        """按任务取最近一次计划，返回值不包含没有计划的任务。"""
        plans = {}
        for ids in _id_groups(task_ids):
            rows = self._query(
                f"""SELECT * FROM task_events WHERE id IN (
                        SELECT MAX(id) FROM task_events
                        WHERE event = 'work_plan' AND task_id IN ({_marks(ids)})
                        GROUP BY task_id
                    )""", ids)
            plans.update((row["task_id"], row) for row in rows)
        return plans

    def latest_events_batch(self, task_ids, limit_per_task, *, after_ids=None,
                            event="", business=False) -> dict:
        """每任务按索引逆序截取最新 N 条，再按 id 升序返回。

        将游标作为一张临时表参与查询，避免大量 OR 触发表达式深度限制。
        先筛选主键，再读取包含大段正文的事件数据。
        """
        extra, filters = "", []
        if event:
            extra += " AND event = ?"
            filters.append(event)
        if business:
            extra += " AND " + _BUSINESS_EVENT
        result = {}
        offsets = after_ids or {}
        for ids in _id_groups(task_ids):
            result.update((key, []) for key in ids)
            values = ",".join("(?, ?)" for _ in ids)
            params = [value for key in ids for value in (key, int(offsets.get(key) or 0))]
            rows = self._query(
                f"""WITH cursors(task, after_id) AS (VALUES {values})
                    SELECT e.* FROM cursors c CROSS JOIN task_events e
                    WHERE e.id IN (
                        SELECT id FROM task_events
                        WHERE task_id = c.task AND id > c.after_id {extra}
                        ORDER BY id DESC LIMIT ?
                    )
                    ORDER BY e.task_id, e.id""",
                (*params, *filters, int(limit_per_task)))
            for row in rows:
                result[row["task_id"]].append(row)
        return result

    def events_after_batch(self, task_ids: list, after_ids: dict,
                           event: str, limit_per_task: int) -> dict:
        return self.latest_events_batch(task_ids, limit_per_task, after_ids=after_ids, event=event)

    def answers_batch(self, task_ids: list, limit_per_task: int = 500) -> dict:
        return self.events_after_batch(task_ids, {}, "answer_result", limit_per_task)

    def cursor_before_latest(self, count: int) -> int:
        row = self._query_one(
            "SELECT id FROM task_events ORDER BY id DESC LIMIT 1 OFFSET ?", (int(count),))
        return row["id"] if row else 0

    def events_after(self, last_id: int, limit: int = 500) -> list:
        return self._query(
            "SELECT * FROM task_events WHERE id > ? ORDER BY id ASC LIMIT ?",
            (int(last_id or 0), int(limit)),
        )

    def event_pages(self, task_id="", since=0, until=0, page_size=256):
        """固定导出上限，逐批读。消费方写文件或等待网络时不持有数据库锁。"""
        last = self._query_one("SELECT COALESCE(MAX(id), 0) AS id FROM task_events")["id"]
        after = 0
        while after < last:
            page = self.events_window(since, until, after, page_size, task_id=task_id, through_id=last)
            if not page:
                break
            after = page[-1]["id"]
            yield page

    def events_window(self, since: float = 0, until: float = 0,
                      after_id: int = 0, limit: int = 1000, *, task_id="", through_id=None) -> list:
        """跨任务事件窗口导出（v2.4.0 T12）：id 游标 + 可选时间范围。"""
        clauses = ["id > ?"]
        args = [int(after_id or 0)]
        if task_id:
            clauses.append("task_id = ?")
            args.append(task_id)
        if through_id is not None:
            clauses.append("id <= ?")
            args.append(through_id)
        if since:
            clauses.append("ts >= ?")
            args.append(float(since))
        if until:
            clauses.append("ts <= ?")
            args.append(float(until))
        args.append(int(limit))
        sql = (f"SELECT * FROM task_events WHERE {' AND '.join(clauses)} "
               "ORDER BY id ASC LIMIT ?")
        return self._query(sql, tuple(args))

    # --------------------------------------------------------
    # 预设
    # --------------------------------------------------------

    def list_presets(self) -> list:
        return self._query("SELECT * FROM presets ORDER BY updated_at DESC")

    def upsert_preset(self, preset_id: str, name: str, params: dict) -> dict:
        """单语句 upsert（T6 CAS 化）：消除「SELECT 存在性 → UPDATE/INSERT」二段竞争"""
        now = time.time()
        self._execute(
            """INSERT INTO presets(id, name, params_json, created_at, updated_at)
               VALUES(?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET
                   name = excluded.name,
                   params_json = excluded.params_json,
                   updated_at = excluded.updated_at""",
            (preset_id, name, json.dumps(params, ensure_ascii=False), now, now),
        )
        return self._query_one("SELECT * FROM presets WHERE id = ?", (preset_id,))

    def delete_preset(self, preset_id: str) -> bool:
        cursor = self._execute("DELETE FROM presets WHERE id = ?", (preset_id,))
        return cursor.rowcount > 0

    # --------------------------------------------------------
    # 统计
    # --------------------------------------------------------

    def dashboard_stats(self, since: float) -> dict:
        """今日统计：任务点成功/失败、答题数、来源命中、提交结果

        聚合对象是 stats_json JSON 的顶层键而非列（worker 落库的运行时统计），
        无法纯 SQL GROUP BY——保留 Python 聚合；此处修复的是状态白名单漏状态：
        旧版只统计 5 种状态，漏掉 pending/starting/logging_in/loading_courses/
        stopping/interrupted，导致运行中任务的已产出统计不计入今日看板。
        """
        placeholders = ",".join("?" for _ in ACTIVE_STATUSES + TERMINAL_STATUSES)
        rows = self._query(
            f"SELECT stats_json FROM tasks WHERE created_at >= ? AND status IN ({placeholders})",
            (since, *ACTIVE_STATUSES, *TERMINAL_STATUSES),
        )
        totals = {
            "success": 0, "failed": 0, "skipped": 0, "already_done": 0,
            "questions": 0, "cache_hits": 0, "tiku_hits": 0, "llm_calls": 0,
            "random_answers": 0, "submit_ok": 0, "submit_fail": 0,
            "download_ok": 0, "download_fail": 0,
        }
        for row in rows:
            try:
                stats = json.loads(row["stats_json"] or "{}")
            except ValueError:
                continue
            for key in totals:
                totals[key] += int(stats.get(key, 0) or 0)
        return totals
