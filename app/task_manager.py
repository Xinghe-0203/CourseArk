"""
TaskManager：批次与子任务调度

职责：
- 维护任务状态机，展开批次为子任务并落库
- 按全局活动 Worker 上限调度 pending 任务（同账号并行由用户明确允许）
- 为每个子任务拉起一个 Worker 子进程，读取其 JSON Lines 事件
- 事件先校验任务 ID，再写 task_events/tasks，最后推送 SSE
- 暂停/继续/停止通过控制文件下达，停止优先等待协作退出，超时才强制终止
- WebUI 重启后把找不到 Worker 的非终态任务标记为 interrupted

并发精度：进程级由全局 Worker 上限控制，线程级由任务自身的视频线程数控制。
"""

import json
import os
import subprocess
import sys
import threading
import time

from . import control, events, narrative, paths, settings
from .database import Database
from .log_redaction import redact, redact_data
from .subprocess_runner import spawn, worker_env, write_json_atomic
from .task_model import TERMINAL_STATES, can_transition, is_terminal

# 事件到状态/阶段的映射
STAGE_EVENTS = {
    "login_started": "logging_in",
    "login_succeeded": "loading_courses",
    "courses_loaded": "loading_courses",
    "course_started": "running",
    "stage_changed": "running",
}

# v2.4.0 T4：事件处理器表——_apply_event 由 24+ 分支 if/elif 收拢为查表分发，
# 行为等价：统计类事件只写 stats，终态事件落库收敛，状态类事件经守卫写 status。
_EVENT_HANDLERS = {
    "work_plan": "_ev_work",
    "work_started": "_ev_work",
    "work_progress": "_ev_work",
    "work_result": "_ev_work",
    "task_progress": "_ev_stats_update",
    "exam_stats": "_ev_exam_stats",
    "chapter_started": "_ev_chapter_started",
    "media_progress": "_ev_media_progress",
    "task_succeeded": "_ev_task_succeeded",
    "task_failed": "_ev_task_failed",
    "task_stopped": "_ev_task_stopped",
    "login_failed": "_ev_login_failed",
    "paused": "_ev_paused",
    "resumed": "_ev_resumed",
    "stop_requested": "_ev_stop_requested",
    "worker_exit": "_ev_worker_exit",
}

# 不占用并发槽的状态：Worker 进程常驻（暂停等待恢复），但让出调度槽位
_SLOT_EXEMPT_STATUSES = ("paused", "pausing")


class RunningTask:
    """运行期任务句柄"""

    def __init__(self, task_id: str, process: subprocess.Popen, monitor: threading.Thread):
        self.task_id = task_id
        self.process = process
        self.monitor = monitor
        self.stop_requested_at = None
        self.force_stopped = False
        # v2.4.0 T4：句柄缓存最近一次已知状态，供并发槽计数免查库；
        # _apply_event/_monitor 每次写状态时同步刷新。
        self.status = ""


class _FakeHandle:
    """孤儿进程清理用最小句柄（只有 pid，无 Popen 对象）——供 terminate_gracefully 阶梯使用"""

    def __init__(self, pid: int):
        self.pid = int(pid)

    def poll(self):
        # 每次实时探测：不存在则视为已退出
        return None if _pid_alive(self.pid) else 0

    def wait(self, timeout=None):
        import time as _t
        deadline = _t.monotonic() + (timeout or 0)
        while _t.monotonic() < deadline:
            if not _pid_alive(self.pid):
                return 0
            _t.sleep(0.1)
        if not _pid_alive(self.pid):
            return 0
        raise subprocess.TimeoutExpired(cmd=f"pid-{self.pid}", timeout=timeout)


class TaskManager:
    def __init__(self, db: Database, hub: events.EventHub):
        self.db = db
        self.hub = hub
        self._lock = threading.RLock()
        self._running = {}
        self._thread = None
        self._stopping = threading.Event()
        self._cancels = {}  # task_id -> 阻止继续调度的标记
        # v2.4.0 T11.4：traceback 聚合缓冲（task 内串行读取，无需额外锁）
        self._traceback_buffer = None

    # --------------------------------------------------------
    # 生命周期
    # --------------------------------------------------------

    def start(self):
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stopping.clear()
            self._recover_interrupted()
            self._thread = threading.Thread(target=self._scheduler_loop, name="task-scheduler", daemon=True)
            self._thread.start()

    def shutdown(self, grace: float = 25.0):
        """WebUI 退出：请求所有 Worker 停止，等待宽限（默认 25s，与运行期一致）后强制终止"""
        self._stopping.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=max(grace, 2))
        with self._lock:
            task_ids = list(self._running.keys())
        for task_id in task_ids:
            try:
                control.write_command(task_id, control.STOP, reason="webui_shutdown")
            except Exception:
                pass
        deadline = time.time() + grace
        with self._lock:
            running = list(self._running.values())
        for handle in running:
            remaining = deadline - time.time()
            if remaining > 0:
                try:
                    handle.process.wait(timeout=remaining)
                except Exception:
                    pass
            if handle.process.poll() is None:
                self._terminate(handle)
            if handle.monitor is not threading.current_thread():
                handle.monitor.join(timeout=2)

    def _recover_interrupted(self):
        """重启后清点非终态任务：标记 interrupted，并清理可能残留的孤儿进程"""
        for task_id in self.db.active_task_ids():
            row = self.db.get_task(task_id)
            message = "WebUI 重启，未找到对应的 Worker 进程"
            if row and row.get("pid"):
                alive = _pid_alive(row["pid"])
                if alive:
                    message = f"WebUI 重启，检测到残留 Worker (pid={row['pid']})，已标记为被打断"
                    try:
                        control.write_command(task_id, control.STOP, reason="orphan_cleanup")
                    except Exception:
                        pass
                    # v2.4.0 T1：残留孤儿进程改走优雅终止阶梯（先 taskkill 无 /F
                    # 给 Worker 优雅退出机会，超时才强杀），不再 sleep(0.2) 后裸强杀
                    from worker import common
                    common.terminate_gracefully(_FakeHandle(row["pid"]), 5.0)
            status = "interrupted"
            self.db.set_task_status(task_id, status, error=message, finished=True)
            self._record_event(task_id, row.get("account_id", "") if row else "", "interrupted",
                               message, level="warning", stage="recovery")
            if row and row.get("run_id"):
                self.db.refresh_run_status(row["run_id"])
            control.clear(task_id)

    # --------------------------------------------------------
    # 批次与子任务
    # --------------------------------------------------------

    def create_run(self, tasks: list, run_id: str, note: str = "") -> dict:
        self.db.create_run(run_id, len(tasks), source="web", note=note)
        for task in tasks:
            self.db.create_task(task)
            self.db.add_event(task["id"], task["account_id"], "task_created",
                              f"任务已创建: {task['course_name'] or task['course_id']}",
                              level="info", stage="queue",
                              payload={"feature": task["feature"], "run_id": run_id})
        return self.db.get_run(run_id)

    def retry_task(self, task_id: str) -> dict:
        """用原参数快照创建重试任务（终态任务不可直接继续）"""
        from .task_model import new_task_id

        row = self.db.get_task(task_id)
        if not row:
            raise KeyError("任务不存在")
        # 幂等：同一门「账号 + 课程 + 功能」已经有排队中的续跑任务时，直接返回它。
        # 实测（v2.5.4 取证）：原任务一直是 interrupted（retry 只新建不改原状态），
        # 于是总览的「继续执行」横幅长期存在，用户连点 26 次 → 9 秒内建了 26 个
        # 同课程任务 → 20 个 Worker 进程同时抓同一门课，平台必然判定脚本。
        for pending in self.db.list_tasks({"status": "pending,starting,logging_in,"
                                           "loading_courses,running,pausing,paused"},
                                          limit=100):
            if (pending["account_id"] == row["account_id"]
                    and pending.get("course_id") == row.get("course_id")
                    and pending.get("class_id") == row.get("class_id")
                    and pending.get("feature") == row.get("feature")
                    and pending["id"] != task_id):
                return self.db.get_task(pending["id"])
        account = self.db.get_account_snapshot(row["account_id"]) if hasattr(self.db, "get_account_snapshot") else None
        new_id = new_task_id()
        snapshot = self._load_params(row)
        run_id = self.db.get_task(task_id)["run_id"]
        self.db.create_task({
            "id": new_id,
            "run_id": run_id,
            "account_id": row["account_id"],
            "account_label": row["account_label"],
            "course_id": row["course_id"],
            "class_id": row["class_id"],
            "cpi": row["cpi"],
            "course_name": row["course_name"],
            "feature": row["feature"],
            "status": "pending",
            "params": snapshot,
            "created_at": time.time(),
        })
        self.db.add_event(new_id, row["account_id"], "task_created",
                          f"重试任务已创建（来源 {task_id[:8]}）", level="info", stage="queue")
        if row.get("run_id"):
            self.db.refresh_run_status(row["run_id"])
        del account
        return self.db.get_task(new_id)

    @staticmethod
    def _load_params(row: dict) -> dict:
        try:
            return json.loads(row.get("params_json") or "{}")
        except ValueError:
            return {}

    # --------------------------------------------------------
    # 调度循环
    # --------------------------------------------------------

    def _scheduler_loop(self):
        last_prune = 0.0
        while not self._stopping.is_set():
            try:
                self._tick()
                # 事件保留期清理（T10）：每小时节流；失败只打日志，绝不影响调度
                if time.time() - last_prune >= 3600:
                    last_prune = time.time()
                    try:
                        days = int(settings.resolve("storage.log_retention_days", 7))
                        self.db.prune_events(days)
                    except Exception as exc:
                        print(f"[scheduler] 事件清理失败: {exc}", file=sys.stderr)
            except Exception as exc:  # 调度器不允许因单次异常退出
                print(f"[scheduler] 调度异常: {exc}", file=sys.stderr)
            self._stopping.wait(1.0)

    def _tick(self):
        with self._lock:
            self._prune_finished()
            limit = int(settings.resolve("scheduler.max_active_workers", 8))
            active = self._active_slots()
        if active >= limit:
            return
        # 同账号串行：同一 Cookie 同时开多个任务时，请求速率会叠加到 ~2.5 req/s
        # （实测 3 个任务并发最容易触发 202）。这里让每条账号一次只占一个槽，
        # 排队的同账号任务等前一个结束；不同账号之间仍可并行。
        busy_accounts = self._busy_accounts()
        for row in self.db.pending_tasks(limit=limit - active):
            with self._lock:
                if row["id"] in self._running:
                    continue
                if self._active_slots() >= limit:
                    break
                if row["account_id"] in busy_accounts:
                    continue
            busy_accounts.add(row["account_id"])
            self._launch(row)

    def _busy_accounts(self) -> set:
        """当前占用并发槽（非暂停态）的账号集合。"""
        busy = set()
        for task_id in self._running:
            handle = self._running.get(task_id)
            if handle is not None and handle.status not in _SLOT_EXEMPT_STATUSES:
                row = self.db.get_task(task_id)
                if row and row.get("account_id"):
                    busy.add(row["account_id"])
        return busy

    def _active_slots(self) -> int:
        """v2.4.0 T4：并发槽按「非暂停态的常驻 Worker」计。

        paused/pausing 任务的 Worker 进程仍在等待恢复，但不应饿死排队任务；
        句柄状态由 _apply_event 在 paused/resumed 事件时刷新。
        """
        slots = 0
        for handle in self._running.values():
            if handle.status not in _SLOT_EXEMPT_STATUSES:
                slots += 1
        return slots

    def _prune_finished(self):
        for task_id, handle in list(self._running.items()):
            if handle.process.poll() is None:
                # 停止请求超时 → 强制终止
                if handle.stop_requested_at and not handle.force_stopped:
                    grace = float(settings.resolve("scheduler.stop_grace_seconds", 25))
                    if time.time() - handle.stop_requested_at > grace:
                        self._force_stop(handle)
                continue
            if handle.monitor.is_alive():
                handle.monitor.join(timeout=2.0)
            self._running.pop(task_id, None)

    # --------------------------------------------------------
    # Worker 进程
    # --------------------------------------------------------

    def _launch(self, row: dict):
        # 排队快照可能已经过期；停止与启动共用锁，防止已停止任务被重新拉起。
        with self._lock:
            current = self.db.get_task(row["id"])
            if not current or current["status"] != "pending" or self._stopping.is_set():
                return
            self._launch_pending(current)

    def _launch_pending(self, row: dict):
        from . import accounts

        task_id = row["id"]
        account = accounts.get_account(row["account_id"], public=False)
        if not account:
            self.db.set_task_status(task_id, "failed", error="账号已被删除", finished=True)
            self.db.add_event(task_id, row["account_id"], "task_failed",
                              "账号已被删除，无法执行", level="error", stage="queue")
            if row.get("run_id"):
                self.db.refresh_run_status(row["run_id"])
            return

        task_payload = self._build_task_file(row, account)
        path = paths.task_file_path(task_id)
        write_json_atomic(path, task_payload)

        control.ensure_run(task_id)
        self.db.set_task_status(task_id, "starting")
        self.db.add_event(task_id, row["account_id"], "worker_starting",
                          "正在启动 Worker 进程", level="info", stage="boot")

        env = worker_env({"WEBUI_TASK_ID": task_id})

        try:
            process = spawn(paths.WORKER_RUNNER, path, env)
        except Exception as exc:
            self.db.set_task_status(task_id, "failed", error=f"Worker 启动失败: {exc}", finished=True)
            self.db.add_event(task_id, row["account_id"], "task_failed",
                              f"Worker 启动失败: {exc}", level="error", stage="boot")
            if row.get("run_id"):
                self.db.refresh_run_status(row["run_id"])
            return

        self.db.update_task(task_id, pid=process.pid)
        monitor = threading.Thread(target=self._monitor, args=(task_id, process),
                                   name=f"monitor-{task_id[:8]}", daemon=True)
        with self._lock:
            handle = RunningTask(task_id, process, monitor)
            handle.status = "starting"
            self._running[task_id] = handle
        monitor.start()

    def _build_task_file(self, row: dict, account: dict) -> dict:
        """组装任务文件：账号凭据 + 课程 + 功能 + 参数快照 + 外部服务配置"""
        config = settings.load()
        question_bank = config.get("question_bank", {})
        try:
            retention_days = int(settings.resolve("storage.log_retention_days", 7))
        except (TypeError, ValueError):
            retention_days = 7
        task_payload = {
            "task_id": row["id"],
            "run_id": row.get("run_id"),
            "feature": row["feature"],
            "username": account["username"],
            "password": account["password"],
            "account_id": account["id"],
            "account_label": account.get("label", ""),
            "course_id": row.get("course_id", ""),
            "class_id": row.get("class_id", ""),
            "cpi": row.get("cpi", ""),
            "course_name": row.get("course_name", ""),
            "params": self._load_params(row),
            "llm": config.get("llm", {}),
            "question_bank_path": paths.QUESTION_BANK_FILE,
            "question_bank_auto_save": bool(question_bank.get("auto_save", True)),
            "control_path": paths.control_path(row["id"]),
            "task_dir": paths.TASK_DIR,
            "log_dir": paths.LOG_DIR,
            # v2.4.0 T11：文件日志保留期与设置单源（此前 runner 硬编码 7 days）
            "log_retention_days": retention_days,
        }
        # v2.4.0 T11：设置层 advanced.log_level 注入任务参数快照，
        # Worker 的 sink 级别据此收敛（任务 params 同名键优先，允许按任务覆盖）
        advanced_settings = config.get("advanced", {}) or {}
        log_level = str(advanced_settings.get("log_level", "")).strip().upper()
        if log_level in ("DEBUG", "INFO", "WARNING", "ERROR"):
            params = task_payload["params"]
            advanced_params = params.setdefault("advanced", {})
            if not isinstance(advanced_params, dict):
                params["advanced"] = advanced_params = {}
            advanced_params.setdefault("log_level", log_level)
        return task_payload

    def _monitor(self, task_id: str, process: subprocess.Popen):
        """读取 Worker 的 JSON Lines 输出，解析事件并落库/推送"""
        row = self.db.get_task(task_id)
        account_id = row.get("account_id", "") if row else ""
        stream = process.stdout
        try:
            for raw in iter(stream.readline, b""):
                text = raw.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                self._handle_line(task_id, account_id, text)
        except Exception as exc:
            # v2.4.0 T10：监控循环自身异常时记录 worker_crash——此前只写一条
            # log 事件，Worker 死因（崩溃/读管道失败）在动态页完全不可见；
            # 异常被吞后 stdout 不再被读取，Worker 若还在写管道会卡死在
            # 满缓冲的 PIPE 上，这里保持 except→finally 收尾语义不变。
            self.db.add_event(task_id, account_id, "worker_crash",
                              f"监控线程读取 Worker 输出失败: {exc}",
                              level="error", stage="monitor")
        finally:
            # T11.4：监控循环结束（含异常路径）先把残余 traceback 缓冲落库
            try:
                self._flush_traceback(task_id, account_id)
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass

        exit_code = process.poll()
        if exit_code is None:
            try:
                exit_code = process.wait(timeout=10)
            except Exception:
                exit_code = -1

        current = self.db.get_task(task_id)
        status = current.get("status") if current else None
        keep_terminal = status in ("succeeded", "failed", "stopped", "interrupted")
        with self._lock:
            handle = self._running.get(task_id)
            forced = handle.force_stopped if handle else False

        if not keep_terminal:
            if exit_code == 0:
                final, level, message = "succeeded", "success", "任务完成"
            elif exit_code == 3:
                final, level, message = "stopped", "warning", "任务已停止"
            else:
                final, level, message = "failed", "error", f"Worker 异常退出 (exit={exit_code})"
            self.db.set_task_status(task_id, final, finished=True,
                                    error="" if final == "succeeded" else message)
            self._remember_status(task_id, final)
            self._record_event(task_id, account_id, final, message, level=level, stage="finish")
            # v2.4.0 T10：worker_exit 落库并推送（此前仅在 HIDDEN_EVENTS 里静默）。
            # exit=3 是用户主动停止、exit=0 正常收尾，异常码才标 error。
            exit_level = "error" if exit_code not in (0, 3) else "info"
            self._record_event(task_id, account_id, "worker_exit",
                               f"后台进程已退出 (code {exit_code})",
                               level=exit_level, stage="finish",
                               payload={"exit_code": exit_code})
        elif forced:
            self.db.set_task_status(task_id, "stopped", error="超过宽限时间，已强制终止", finished=True)
            self._remember_status(task_id, "stopped")

        if row and row.get("run_id"):
            self.db.refresh_run_status(row["run_id"])
        control.clear(task_id)

    def _handle_line(self, task_id: str, account_id: str, text: str):
        """解析单行输出：JSON 事件按协议处理，非 JSON 作为普通日志"""
        text = (text or "").strip()
        if not text:
            return

        # v2.4.0 T11.4：traceback 聚合——Worker 的未捕获异常以多行
        # "Traceback (most recent call last):" 形式打到 stdout，此前被
        # _handle_line 拆成 N 条独立 raw log，动态页被刷屏且丢失整体结构。
        if self._traceback_buffer is not None:
            buffer = self._traceback_buffer
            # JSON 行出现即断（异常结束后恢复的协议输出）；
            # "Traceback (most recent call last):" 新开头重置缓冲
            if text.lstrip().startswith("{") or text.startswith("Traceback (most recent call last):"):
                self._flush_traceback(task_id, account_id)
            else:
                buffer[0].append(text)
                # 50 行上界 + 2s 滑窗：到界或超窗立即落库，
                # 防止管道静默时 traceback 尾部长期滞留内存
                if len(buffer[0]) >= 50:
                    self._flush_traceback(task_id, account_id)
                    # 上界截断后重开缓冲：同一 traceback 的剩余行继续聚合，
                    # 不会散落成 N 条独立日志（下一条 JSON 行/新 header 收口）
                    self._traceback_buffer = [[], time.time()]
                elif time.time() - buffer[1] >= 2.0:
                    self._flush_traceback(task_id, account_id)
                return

        if text.startswith("Traceback (most recent call last):"):
            # [行列表, 起始时间戳]：2s 滑窗从首行计
            self._traceback_buffer = [[text], time.time()]
            return

        try:
            record = json.loads(text)
            if not isinstance(record, dict):
                raise ValueError("非对象")
        except ValueError:
            self._record_event(task_id, account_id, "log", text[:2000], level="info", stage="raw")
            return

        # 校验任务 ID，避免串号
        if record.get("task_id") and record["task_id"] != task_id:
            self._record_event(task_id, account_id, "log",
                               f"忽略来自其它任务的事件: {record.get('task_id')}",
                               level="warning", stage="monitor")
            return

        event = record.get("event", "log")
        payload = record.get("payload") or {}
        if not isinstance(payload, dict):
            payload = {"value": payload}
        level = record.get("level", "info")
        stage = record.get("stage", "")
        message = redact(record.get("message", ""))
        payload = redact_data(payload)

        self._record_event(task_id, account_id, event, message, level=level, stage=stage,
                           payload=payload)
        self._apply_event(task_id, event, stage, payload, message=message)

    def _flush_traceback(self, task_id: str, account_id: str):
        """把缓冲中的 traceback 多行聚合为单条 error 级 raw log 事件"""
        buffer = self._traceback_buffer
        self._traceback_buffer = None
        if not buffer or not buffer[0]:
            return
        lines = buffer[0]
        joined = "\n".join(lines)[:4000]
        self._record_event(task_id, account_id, "log", joined,
                           level="error", stage="raw",
                           payload={"traceback": True, "lines": len(lines)})

    def _apply_event(self, task_id: str, event: str, stage: str, payload: dict, message: str = ""):
        """把事件映射为任务状态/阶段/统计的变更

        v2.4.0 T4：分支 if/elif 收拢为 _EVENT_HANDLERS 查表分发；状态写入统一经
        _guard_status 观察模式守卫（非法迁移记 warning 事件，状态照写）。
        """
        current = self.db.get_task(task_id)
        if not current:
            return
        status = current.get("status")
        if status in TERMINAL_STATES:
            return

        fields = {}
        if stage:
            fields["stage"] = stage

        handler_name = _EVENT_HANDLERS.get(event)
        handler = getattr(self, handler_name, None) if handler_name else None
        if handler is not None:
            # _current_event：work 系列四事件共用一个处理器，需要原始事件名传给 reduce_progress
            prev_event = getattr(self, "_current_event", None)
            self._current_event = event
            try:
                result = handler(task_id, current, status, fields, stage, payload, message)
            finally:
                self._current_event = prev_event
            if result:  # 终态处理器已完成落库，直接返回
                return
        if event in STAGE_EVENTS and status in ("starting", "logging_in", "loading_courses", "pending"):
            self._guard_status(task_id, status, STAGE_EVENTS[event])
            fields.setdefault("status", STAGE_EVENTS[event])

        if fields:
            self.db.update_task(task_id, **fields)
            new_status = fields.get("status")
            if new_status:
                self._remember_status(task_id, new_status)

    def _guard_status(self, task_id: str, current: str, target: str):
        """v2.4.0 T4 观察模式守卫：非法迁移只记 warning 事件，不拦截。

        - 同值幂等放行（终态同值重放不告警，且终态在 _apply_event 已早退）
        - 终态→pending 理论放行：本库 retry 是新建 pending 任务，不改原状态行，
          无实际触发点，仅在收紧模式预留语义
        - 收紧模式（TASK_STATE_GUARD_STRICT=1）拒绝非法迁移并返回 False
        """
        if current == target:
            return True
        if can_transition(current, target):
            return True
        row = self.db.get_task(task_id)
        account_id = row.get("account_id", "") if row else ""
        text = f"状态机告警: {current} → {target} 不在允许的迁移表内（观察模式，未拦截）"
        self.db.add_event(task_id, account_id, "state_guard", text,
                          level="warning", stage="state_guard")
        if os.environ.get("TASK_STATE_GUARD_STRICT") == "1":
            return False
        return True

    def _remember_status(self, task_id: str, status: str):
        """刷新运行期句柄缓存的状态（并发槽计数使用，不查库）"""
        with self._lock:
            handle = self._running.get(task_id)
            if handle is not None:
                handle.status = status

    # ---- 事件处理器（v2.4.0 T4：由 _apply_event 分支收拢）----
    # 统一签名 (task_id, current, status, fields, stage, payload, message)；
    # 返回 True 表示终态已落库（_apply_event 直接返回），None 继续公共路径。

    def _ev_work(self, task_id, current, status, fields, stage, payload, message):
        from .work_progress import reduce_progress
        stats = self._load_json(current.get("stats_json"))
        stats["work"] = reduce_progress(stats.get("work", {}), self._current_event, payload)
        fields["stats_json"] = json.dumps(stats, ensure_ascii=False)

    def _ev_stats_update(self, task_id, current, status, fields, stage, payload, message):
        if not payload:
            return
        stats = self._load_json(current.get("stats_json"))
        stats.update(payload)
        fields["stats_json"] = json.dumps(stats, ensure_ascii=False)

    def _ev_exam_stats(self, task_id, current, status, fields, stage, payload, message):
        stats = self._load_json(current.get("stats_json"))
        for key in ("cache_hits", "tiku_hits", "llm_calls", "random_answers"):
            if key in payload:
                stats[key] = max(int(payload.get(key, 0) or 0), int(stats.get(key, 0) or 0))
        if payload.get("submit_ok") is not None:
            stats["submit_ok"] = int(stats.get("submit_ok", 0) or 0) + int(payload.get("submit_ok", 0) or 0)
            stats["submit_fail"] = int(stats.get("submit_fail", 0) or 0) + int(payload.get("submit_fail", 0) or 0)
        if payload.get("questions"):
            stats["questions"] = int(stats.get("questions", 0) or 0) + int(payload.get("questions", 0) or 0)
        fields["stats_json"] = json.dumps(stats, ensure_ascii=False)

    def _ev_chapter_started(self, task_id, current, status, fields, stage, payload, message):
        stats = self._load_json(current.get('stats_json'))
        stats['activity'] = {'kind': 'chapter', 'name': payload.get('chapter', ''),
                             'current': payload.get('current'), 'total': payload.get('total')}
        fields['stats_json'] = json.dumps(stats, ensure_ascii=False)

    def _ev_media_progress(self, task_id, current, status, fields, stage, payload, message):
        stats = self._load_json(current.get("stats_json"))
        stats["progress"] = payload
        fields["stats_json"] = json.dumps(stats, ensure_ascii=False)

    def _ev_task_succeeded(self, task_id, current, status, fields, stage, payload, message):
        stats = self._load_json(current.get("stats_json"))
        stats.update(payload.get("stats") or {})
        if fields:
            self.db.update_task(task_id, **fields)
        self.db.update_task(task_id, stats_json=json.dumps(stats, ensure_ascii=False))
        self._finish(task_id, "succeeded", "")
        return True

    def _ev_task_failed(self, task_id, current, status, fields, stage, payload, message):
        if payload.get("stats"):
            stats = self._load_json(current.get('stats_json'))
            stats.update(payload['stats'])
            self.db.update_task(task_id, stats_json=json.dumps(stats, ensure_ascii=False))
        self._finish(task_id, "failed", payload.get("message") or message or "任务执行失败")
        return True

    def _ev_task_stopped(self, task_id, current, status, fields, stage, payload, message):
        if payload.get("stats"):
            stats = self._load_json(current.get('stats_json'))
            stats.update(payload['stats'])
            self.db.update_task(task_id, stats_json=json.dumps(stats, ensure_ascii=False))
        self._finish(task_id, "stopped", "")
        return True

    def _ev_login_failed(self, task_id, current, status, fields, stage, payload, message):
        if fields:
            self.db.update_task(task_id, **fields)
        self._finish(task_id, "failed", payload.get("message") or message or "学习通登录失败")
        return True

    def _ev_paused(self, task_id, current, status, fields, stage, payload, message):
        if status in ("running", "pausing", "logging_in", "loading_courses", "starting"):
            fields["status"] = "paused"

    def _ev_resumed(self, task_id, current, status, fields, stage, payload, message):
        if status in ("paused", "pausing"):
            fields["status"] = "running"

    def _ev_stop_requested(self, task_id, current, status, fields, stage, payload, message):
        if status != "stopping":
            fields["status"] = "stopping"

    def _ev_worker_exit(self, task_id, current, status, fields, stage, payload, message):
        return True  # worker_exit 只记录事件，不改状态

    def _finish(self, task_id: str, status: str, error: str):
        row = self.db.get_task(task_id)
        if not row:
            return
        self.db.set_task_status(task_id, status, error=redact(error), finished=True)
        self._remember_status(task_id, status)
        if row.get("run_id"):
            self.db.refresh_run_status(row["run_id"])

    @staticmethod
    def _load_json(text) -> dict:
        try:
            data = json.loads(text or "{}")
            return data if isinstance(data, dict) else {}
        except ValueError:
            return {}

    def _record_event(self, task_id: str, account_id: str, event: str, message: str,
                      level: str = "info", stage: str = "", payload: dict = None):
        """落库事件 -> 生成叙事 -> 推送 SSE"""
        message = redact(message)
        payload = redact_data(payload)
        event_id = self.db.add_event(task_id, account_id, event, message,
                                     level=level, stage=stage, payload=payload)

        task = self.db.get_task(task_id) or {}
        feature = task.get("feature", "")
        narrative_item = narrative.describe(event, message, level=level, stage=stage,
                                           payload=payload, feature=feature)

        record = events.make_record(
            event_id, task_id, account_id, event, message,
            level=level, stage=stage, payload=payload,
            narrative=narrative_item,
            context={
                "account_label": task.get("account_label", ""),
                "course_name": task.get("course_name", ""),
                "feature_label": narrative.feature_label(feature) if feature else "",
            },
        )
        self.hub.publish(record)

        return record

    # --------------------------------------------------------
    # 控制命令
    # --------------------------------------------------------

    def pause(self, task_id: str) -> dict:
        return self._command(task_id, "pause", allowed=("running", "starting", "logging_in", "loading_courses"))

    def resume(self, task_id: str) -> dict:
        return self._command(task_id, "resume", allowed=("paused", "pausing"))

    def stop(self, task_id: str) -> dict:
        with self._lock:
            return self._stop(task_id)

    def _stop(self, task_id: str) -> dict:
        row = self.db.get_task(task_id)
        if not row:
            raise KeyError("任务不存在")
        status = row.get("status")
        if status in ("succeeded", "failed", "stopped", "interrupted"):
            raise ValueError("终态任务不可停止，可用重试创建新任务")
        control.write_command(task_id, control.STOP, reason="user")
        self.db.set_task_status(task_id, "stopping")
        self._remember_status(task_id, "stopping")
        self._record_event(task_id, row["account_id"], "stop_requested",
                           "用户请求停止任务", level="warning", stage="control")
        with self._lock:
            handle = self._running.get(task_id)
            if handle and handle.stop_requested_at is None:
                handle.stop_requested_at = time.time()
            if handle is None and status == "pending":
                self.db.set_task_status(task_id, "stopped", error="任务在开始前被停止", finished=True)
                self._remember_status(task_id, "stopped")
                if row.get("run_id"):
                    self.db.refresh_run_status(row["run_id"])
        return self.db.get_task(task_id)

    def _command(self, task_id: str, command: str, allowed: tuple) -> dict:
        with self._lock:
            return self._command_locked(task_id, command, allowed)

    def _command_locked(self, task_id: str, command: str, allowed: tuple) -> dict:
        row = self.db.get_task(task_id)
        if not row:
            raise KeyError("任务不存在")
        status = row.get("status")
        if status in ("succeeded", "failed", "stopped", "interrupted"):
            raise ValueError("终态任务不可控制")
        if status not in allowed:
            raise ValueError(f"当前状态({status})不允许该操作")

        if command == "pause":
            control.write_command(task_id, control.PAUSE, reason="user")
            self.db.set_task_status(task_id, "pausing")
            self._remember_status(task_id, "pausing")
            self._record_event(task_id, row["account_id"], "pause_requested",
                               "用户请求暂停任务", level="info", stage="control")
        else:
            control.write_command(task_id, control.RUN, reason="user")
            self.db.set_task_status(task_id, "running")
            self._remember_status(task_id, "running")
            self._record_event(task_id, row["account_id"], "resume_requested",
                               "用户请求继续任务", level="info", stage="control")
        return self.db.get_task(task_id)

    def _force_stop(self, handle: RunningTask):
        handle.force_stopped = True
        row = self.db.get_task(handle.task_id)
        self._record_event(handle.task_id, row["account_id"] if row else "",
                           "force_stop", "Worker 未在宽限时间内退出，已强制终止",
                           level="warning", stage="control")
        self._terminate(handle)
        self.db.set_task_status(handle.task_id, "stopped",
                                error="超过宽限时间，已强制终止", finished=True)
        self._remember_status(handle.task_id, "stopped")
        if row and row.get("run_id"):
            self.db.refresh_run_status(row["run_id"])

    @staticmethod
    def _terminate(handle: RunningTask):
        # v2.4.0 T1：统一优雅终止阶梯（taskkill 无 /F → 等待 → CTRL_BREAK → 强杀），
        # Windows 不再直接 TerminateProcess——Worker 的 SIGTERM 处理器得以执行，
        # session.close / worker_exit 事件 / 文件日志落盘不再丢失。
        from worker import common

        try:
            common.terminate_gracefully(handle.process, 5.0)
        except Exception:
            pass

    # --------------------------------------------------------
    # 查询
    # --------------------------------------------------------

    def snapshot(self) -> dict:
        with self._lock:
            running = len(self._running)
            # v2.4.0 T4：busy/占用槽口径=非暂停态 Worker（paused 让出槽位）
            slots = self._active_slots()
        return {
            "running": slots,
            "limit": int(settings.resolve("scheduler.max_active_workers", 8)),
            "busy": slots,
            "workers": running,
        }


# ============================================================
# 平台工具
# ============================================================

def _pid_alive(pid) -> bool:
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        pass
    if os.name == "nt":
        try:
            import ctypes

            handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
            if handle:
                ctypes.windll.kernel32.CloseHandle(handle)
                return True
        except Exception:
            return False
    return False
