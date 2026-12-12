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

SCHEMA_VERSION = 1

# 单条事件 payload 序列化后的字节数上限（T6）：超过则截断为骨架，
# 防止大对象（整章题目、exam_stats 明细）撑爆 task_events 表。
MAX_PAYLOAD_JSON = 4000

# 事件批量缓冲（T6）：高频事件（log/media_progress）不再逐条 commit，
# 攒够条数或超时后一次性 executemany，读方法消费前强制 flush 保证读己之写。
EVENT_BUFFER_LIMIT = 8
EVENT_BUFFER_SECONDS = 2.0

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
    not_before REAL
);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
CREATE INDEX IF NOT EXISTS idx_tasks_run ON tasks(run_id);
CREATE INDEX IF NOT EXISTS idx_tasks_created ON tasks(created_at DESC);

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

-- 课程目录缓存：独立作业 / 独立考试的待做列表（由 worker/catalog_runner.py 拉取）
CREATE TABLE IF NOT EXISTS course_catalog (
    account_id TEXT NOT NULL,
    course_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    items_json TEXT DEFAULT '[]',
    fetched_at REAL NOT NULL,
    PRIMARY KEY (account_id, course_id, kind)
);
"""

# 非终态：WebUI 重启后需要标记为 interrupted
ACTIVE_STATUSES = (
    "pending", "starting", "logging_in", "loading_courses", "running",
    "pausing", "paused", "stopping",
)
TERMINAL_STATUSES = ("succeeded", "failed", "stopped", "interrupted")


class Database:
    def __init__(self, path: str = None):
        self.path = path or paths.DATABASE_FILE
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, timeout=30.0)
        self._conn.row_factory = sqlite3.Row
        self._event_buffer = []
        self._buffer_flushed_at = time.time()
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA busy_timeout=30000")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._migrate()
            self._conn.execute(
                "INSERT OR REPLACE INTO settings_meta(key, value) VALUES('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )
            self._conn.commit()
            self._event_id_floor = self._load_event_id_floor()

    def _migrate(self):
        """增量迁移（只加列，不动既有数据）：旧版本的数据文件打开即升级。"""
        columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(tasks)")}
        if "not_before" not in columns:
            self._conn.execute("ALTER TABLE tasks ADD COLUMN not_before REAL")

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
        with self._lock:
            cursor = self._conn.execute(sql, params)
            self._conn.commit()
            return cursor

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
        """整体替换某账号的课程缓存，保证同名课程按账号隔离"""
        now = time.time()
        with self._lock:
            self._conn.execute("DELETE FROM courses WHERE account_id = ?", (account_id,))
            for course in courses:
                self._conn.execute(
                    """INSERT INTO courses
                       (account_id, course_id, class_id, cpi, name, author, if_open,
                        mission_fn, mission_all, raw_json, synced_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        account_id,
                        str(course.get("course_id", "")),
                        str(course.get("class_id", "")),
                        str(course.get("cpi", "")),
                        course.get("name", ""),
                        course.get("author", ""),
                        1 if course.get("if_open", True) else 0,
                        int(course.get("mission_fn", 0) or 0),
                        int(course.get("mission_all", 0) or 0),
                        json.dumps(course, ensure_ascii=False),
                        now,
                    ),
                )
            self._conn.commit()

    def list_courses(self, account_id: str) -> list:
        return self._query(
            "SELECT * FROM courses WHERE account_id = ? ORDER BY name", (account_id,)
        )

    def get_course(self, account_id: str, course_id: str, class_id: str = "") -> dict:
        if class_id:
            row = self._query_one(
                "SELECT * FROM courses WHERE account_id = ? AND course_id = ? AND class_id = ?",
                (account_id, course_id, class_id),
            )
        else:
            row = self._query_one(
                "SELECT * FROM courses WHERE account_id = ? AND course_id = ? LIMIT 1",
                (account_id, course_id),
            )
        return row

    # --------------------------------------------------------
    # 课程目录缓存（作业 / 考试列表）
    # --------------------------------------------------------

    def get_catalog(self, account_id: str, course_id: str, kind: str) -> dict:
        row = self._query_one(
            "SELECT * FROM course_catalog WHERE account_id = ? AND course_id = ? AND kind = ?",
            (account_id, course_id, kind),
        )
        if not row:
            return None
        try:
            items = json.loads(row.get("items_json") or "[]")
        except ValueError:
            items = []
        if not isinstance(items, list):
            items = []
        return {"account_id": row["account_id"], "course_id": row["course_id"],
                "kind": row["kind"], "items": items, "fetched_at": row["fetched_at"]}

    def save_catalog(self, account_id: str, course_id: str, kind: str, items: list,
                     fetched_at: float = None) -> dict:
        self._execute(
            """INSERT OR REPLACE INTO course_catalog(account_id, course_id, kind, items_json, fetched_at)
               VALUES (?, ?, ?, ?, ?)""",
            (account_id, course_id, kind,
             json.dumps(items or [], ensure_ascii=False),
             float(fetched_at if fetched_at is not None else time.time())),
        )
        return self.get_catalog(account_id, course_id, kind)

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
        with self._lock:
            self._conn.execute(
                "INSERT INTO runs(id, created_at, source, status, total, note) VALUES(?, ?, 'web', 'running', ?, ?)",
                (run_id, now, len(tasks), note),
            )
            for task in tasks:
                self._conn.execute(
                    """INSERT INTO tasks
                       (id, run_id, account_id, account_label, course_id, class_id, cpi, course_name,
                        feature, status, params_json, progress_json, stats_json, created_at, not_before)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        task["id"],
                        run_id,
                        task["account_id"],
                        task.get("account_label", ""),
                        task.get("course_id", ""),
                        task.get("class_id", ""),
                        task.get("cpi", ""),
                        task.get("course_name", ""),
                        task["feature"],
                        task.get("status", "pending"),
                        json.dumps(task.get("params", {}), ensure_ascii=False),
                        json.dumps(task.get("progress", {}), ensure_ascii=False),
                        json.dumps(task.get("stats", {}), ensure_ascii=False),
                        task.get("created_at", now),
                        task.get("not_before") or None,
                    ),
                )
            self._conn.commit()
        return self.get_run(run_id)

    def run_notes(self, run_ids: list) -> dict:
        """批量取批次备注：{run_id: note}（任务列表每行显示「这一批是干什么的」）。"""
        ids = [str(value) for value in run_ids if value]
        if not ids:
            return {}
        return {row["id"]: row["note"] for row in self._query(
            "SELECT id, note FROM runs WHERE id IN (%s)" % ",".join("?" for _ in ids), tuple(ids))}

    def get_run(self, run_id: str):
        return self._query_one("SELECT * FROM runs WHERE id = ?", (run_id,))

    def list_runs(self, limit: int = 50, offset: int = 0) -> list:
        return self._query(
            "SELECT * FROM runs ORDER BY created_at DESC LIMIT ? OFFSET ?", (limit, offset)
        )

    def refresh_run_status(self, run_id: str):
        """根据子任务状态汇总批次状态"""
        rows = self._query("SELECT status, COUNT(*) AS c FROM tasks WHERE run_id = ? GROUP BY status", (run_id,))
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

    def create_task(self, task: dict):
        self._execute(
            """INSERT INTO tasks
               (id, run_id, account_id, account_label, course_id, class_id, cpi, course_name,
                feature, status, params_json, progress_json, stats_json, created_at, not_before)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                task["id"],
                task.get("run_id"),
                task["account_id"],
                task.get("account_label", ""),
                task.get("course_id", ""),
                task.get("class_id", ""),
                task.get("cpi", ""),
                task.get("course_name", ""),
                task["feature"],
                task.get("status", "pending"),
                json.dumps(task.get("params", {}), ensure_ascii=False),
                json.dumps(task.get("progress", {}), ensure_ascii=False),
                json.dumps(task.get("stats", {}), ensure_ascii=False),
                task.get("created_at", time.time()),
                task.get("not_before") or None,
            ),
        )
        return self.get_task(task["id"])

    def get_task(self, task_id: str):
        return self._query_one("SELECT * FROM tasks WHERE id = ?", (task_id,))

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
        if not fields:
            return
        allowed = {
            "status", "stage", "pid", "progress_json", "stats_json", "error",
            "started_at", "finished_at", "account_label", "course_name", "not_before",
        }
        updates = {key: value for key, value in fields.items() if key in allowed}
        if not updates:
            return
        assignments = ", ".join(f"{key} = ?" for key in updates)
        self._execute(f"UPDATE tasks SET {assignments} WHERE id = ?", (*updates.values(), task_id))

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
                ORDER BY created_at ASC LIMIT 5""",
            (account_id, course_id or "", class_id or "", feature, *statuses, exclude_id))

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
                  ts: float = None) -> int:
        """写入事件。高频事件进入内存缓冲，攒够 EVENT_BUFFER_LIMIT 条或
        距上次落库超过 EVENT_BUFFER_SECONDS 秒才批量 executemany。
        id 预分配（MAX(id)+缓冲数 推进）保证调用方立刻拿到真实行 id，
        可直接用作 SSE 游标；未落库的行由 flush_events 按显式 id 写入。"""
        with self._lock:
            next_id = self._next_event_id()
            # 水位即时推进（落库时再持久化）：同一批缓冲里的后续事件继续往上编号
            self._event_id_floor = next_id
            record = (
                next_id,
                task_id,
                account_id or "",
                ts if ts is not None else time.time(),
                level or "info",
                event or "log",
                stage or "",
                message or "",
                self._truncate_payload(payload),
            )
            self._event_buffer.append(record)
            due = (len(self._event_buffer) >= EVENT_BUFFER_LIMIT
                   or time.time() - self._buffer_flushed_at >= EVENT_BUFFER_SECONDS)
            if due:
                self.flush_events()
        return next_id

    def _next_event_id(self) -> int:
        """推算下一个事件 id：表内 MAX(id)、缓冲中已预分配的最大 id、历史水位三者的最大值 + 1
        （须持锁调用）。"""
        row = self._conn.execute("SELECT COALESCE(MAX(id), 0) AS m FROM task_events").fetchone()
        buffered = self._event_buffer[-1][0] if self._event_buffer else 0
        return max(int(row["m"] if row else 0), buffered,
                   getattr(self, "_event_id_floor", 0)) + 1

    def flush_events(self):
        """把缓冲中的事件一次性写入数据库（须持锁调用；id 已预分配，显式写入）"""
        if not self._event_buffer:
            self._buffer_flushed_at = time.time()
            return
        rows = self._event_buffer
        self._event_buffer = []
        self._buffer_flushed_at = time.time()
        self._conn.executemany(
            """INSERT INTO task_events(id, task_id, account_id, ts, level, event, stage, message, payload_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            rows,
        )
        # 水位随缓冲落库：重启后也不会把删掉的事件 id 发给新事件
        self._conn.execute(
            "INSERT OR REPLACE INTO settings_meta(key, value) VALUES('event_id_floor', ?)",
            (str(int(getattr(self, "_event_id_floor", 0))),),
        )
        self._conn.commit()

    def list_events(self, task_id: str, after_id: int = 0, limit: int = 200,
                    level: str = None, event: str = None, latest: bool = False,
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
        if event and event != "all":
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
            clauses.append("(event NOT IN ('log', 'task_progress', 'work_progress', 'media_progress', 'worker_exit') "
                           "OR (event = 'log' AND level IN ('warning', 'error')))" )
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
        """每个任务的最近一条 work_plan 事件：{task_id: row}；单查询覆盖全部任务。"""
        ids = [str(value) for value in task_ids if value]
        if not ids:
            return {}
        placeholders = ",".join("?" for _ in ids)
        rows = self._query(
            f"""SELECT * FROM task_events
                WHERE id IN (
                    SELECT MAX(id) FROM task_events
                    WHERE event = 'work_plan' AND task_id IN ({placeholders})
                    GROUP BY task_id
                )""",
            tuple(ids),
        )
        return {row["task_id"]: row for row in rows}

    def events_after_batch(self, task_ids: list, after_ids: dict,
                           event: str, limit_per_task: int) -> dict:
        """每个任务在 after_ids[task_id] 之后（不含）的指定事件（id ASC）。

        {task_id: [row, ...]}；after_id 缺失或为 0 的任务从 0 开始。
        每任务上限 limit_per_task，超限取最新（对 work_result 对账语义足够）。
        """
        ids = [str(value) for value in task_ids if value]
        if not ids:
            return {}
        result = {task_id: [] for task_id in ids}
        if event != "work_result":
            # 通用兜底：单查询按任务分组取最新 N 条（窗口函数不可用时的等价写法）
            placeholders = ",".join("?" for _ in ids)
            rows = self._query(
                f"""SELECT * FROM (
                        SELECT *, ROW_NUMBER() OVER (
                            PARTITION BY task_id ORDER BY id DESC) AS _rn
                        FROM task_events
                        WHERE event = ? AND task_id IN ({placeholders})
                    ) WHERE _rn <= ? ORDER BY task_id, id ASC""",
                (event, *ids, int(limit_per_task)),
            )
            for row in rows:
                result.setdefault(row["task_id"], []).append(row)
            return result
        # work_result 主路径：after_ids 过滤下推 SQL，避免整段历史扫描
        clauses, params = [], []
        for task_id in ids:
            after = int(after_ids.get(task_id) or 0)
            clauses.append("(task_id = ? AND id > ?)")
            params.extend([task_id, after])
        where = " OR ".join(clauses)
        rows = self._query(
            f"""SELECT * FROM (
                    SELECT *, ROW_NUMBER() OVER (
                        PARTITION BY task_id ORDER BY id DESC) AS _rn
                    FROM task_events
                    WHERE event = 'work_result' AND ({where})
                ) WHERE _rn <= ? ORDER BY task_id, id ASC""",
            (*params, int(limit_per_task)),
        )
        for row in rows:
            result.setdefault(row["task_id"], []).append(row)
        return result

    def answers_batch(self, task_ids: list, limit_per_task: int = 500) -> dict:
        """每个任务最近的 answer_result 事件（id ASC，单查询）：{task_id: [row, ...]}。"""
        ids = [str(value) for value in task_ids if value]
        if not ids:
            return {}
        placeholders = ",".join("?" for _ in ids)
        rows = self._query(
            f"""SELECT * FROM (
                    SELECT *, ROW_NUMBER() OVER (
                        PARTITION BY task_id ORDER BY id DESC) AS _rn
                    FROM task_events
                    WHERE event = 'answer_result' AND task_id IN ({placeholders})
                ) WHERE _rn <= ? ORDER BY task_id, id ASC""",
            (*ids, int(limit_per_task)),
        )
        result = {task_id: [] for task_id in ids}
        for row in rows:
            result.setdefault(row["task_id"], []).append(row)
        return result

    def events_after(self, last_id: int, limit: int = 500) -> list:
        return self._query(
            "SELECT * FROM task_events WHERE id > ? ORDER BY id ASC LIMIT ?",
            (int(last_id or 0), int(limit)),
        )

    def events_window(self, since: float = 0, until: float = 0,
                      after_id: int = 0, limit: int = 1000) -> list:
        """跨任务事件窗口导出（v2.4.0 T12）：id 游标 + 可选时间范围。"""
        clauses = ["id > ?"]
        args = [int(after_id or 0)]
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
