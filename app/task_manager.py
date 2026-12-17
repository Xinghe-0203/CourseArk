"""
TaskManager：批次与子任务调度

职责：
- 维护任务状态机，展开批次为子任务并落库
- 按全局活动 Worker 上限调度 pending 任务（同账号的活动任务串行执行）
- 为每个子任务拉起一个 Worker 子进程，读取其 JSON Lines 事件
- 事件先校验任务 ID，再写 task_events/tasks，最后推送 SSE
- 暂停/继续/停止通过控制文件下达，停止优先等待协作退出，超时才强制终止
- WebUI 重启后把找不到 Worker 的非终态任务标记为 interrupted

并发精度：进程级由全局 Worker 上限控制，线程级由任务自身的视频线程数控制。
"""

import logging
import math
import os
import re
import subprocess
import threading
import time

from courseark.protocol import decode_object

from . import control, events, narrative, paths, settings
from .database import Database
from courseark.redaction import redact, redact_data
from .subprocess_runner import iter_lines, spawn, stop_process, wait_exit, worker_env
from .task_model import TERMINAL_STATES, TaskParams, can_transition, format_schedule
from .task_events import WorkerEvent, WorkerOutput, task_changes

_logger = logging.getLogger("courseark.scheduler")

# 仅在 Worker 到达检查点并确认暂停后释放执行名额。
_SLOT_EXEMPT_STATUSES = ("paused",)

# Worker 没有正常收尾时的退出码 → 给用户看的原因与下一步。
# 1 / 2 是 worker/runner.py 自己的返回值；其余大数是 Windows 的 NTSTATUS
# （Python 在 Windows 上把它原样作为返回码交出来）。
_WORKER_EXIT_HINTS = {
    1: "任务执行中出错。多数是网络中断、登录失效或平台页面变化，请在任务详情的「日志」里查看最后几条记录",
    2: "后台进程启动参数不完整（任务快照缺失或损坏），请重新创建任务",
    0xC0000005: "后台进程发生内存访问错误，多为依赖库或系统环境问题；请到「设置 → 环境自检」检查运行环境",
    0xC000013A: "后台进程被强行中断（常见于电脑休眠、关机或被安全软件结束），可以重新执行",
    0xC0000142: "后台进程初始化失败，通常是系统资源不足或被安全软件拦截；请重启电脑后重试",
    0xC0000409: "后台进程触发了系统的安全保护而终止，请查看日志；反复出现请到「设置 → 环境自检」检查运行环境",
    0xC0000FD: "系统内存不足，后台进程无法继续；请关闭一些程序后重试",
}


def worker_exit_hint(exit_code) -> str:
    """把 Worker 的退出码翻译成用户能据此行动的一句话；不认识的退出码给出通用建议。"""
    try:
        code = int(exit_code)
    except (TypeError, ValueError):
        return ""
    if code in _WORKER_EXIT_HINTS:
        return _WORKER_EXIT_HINTS[code]
    if code < 0 or code > 256:
        return "后台进程被系统终止（不是任务本身的错误）。请查看日志；反复出现请到「设置 → 环境自检」检查运行环境"
    return "任务没有正常结束。请在任务详情的「日志」里查看最后几条记录"


# 任务状态的中文名：控制被拒绝时的说明用，不再是裸的状态代码
STATUS_LABELS = {
    "pending": "排队中", "starting": "启动中", "logging_in": "正在登录",
    "loading_courses": "正在读取课程", "running": "运行中", "pausing": "正在暂停",
    "paused": "已暂停", "stopping": "正在停止", "succeeded": "已完成", "failed": "失败",
    "stopped": "已停止", "interrupted": "已中断",
}


def control_refusal(command: str, status: str) -> str:
    """某个任务当前状态不允许该操作时，告诉用户「为什么不行、该做什么」。"""
    label = STATUS_LABELS.get(status, status or "未知状态")
    if command == "pause":
        if status == "paused":
            return "任务已经处于暂停状态"
        if status == "pausing":
            return "任务正在暂停，请稍候"
        if status == "pending":
            return "排队中的任务还没有开始，不需要暂停；如果不想执行，请直接停止"
        return f"任务当前是「{label}」，不能暂停"
    if command == "resume":
        if status == "pending":
            return "排队中的任务开始后会自动运行，不需要手动继续"
        if status in ("starting", "logging_in", "loading_courses", "running"):
            return "任务正在运行中，不需要继续"
        if status == "pausing":
            return "任务正在暂停，等暂停完成后再继续"
        return f"任务当前是「{label}」，不能继续"
    # stop
    if status in ("succeeded", "failed", "stopped", "interrupted"):
        return f"任务已经结束（{label}），不需要停止；想再跑一次请用「重新执行」"
    return f"任务当前是「{label}」，不能停止"


class RunningTask:
    """运行期任务句柄"""

    def __init__(self, task_id: str, process: subprocess.Popen, monitor: threading.Thread):
        self.task_id = task_id
        self.process = process
        self.monitor = monitor
        self.stop_requested_at = None
        self.force_stopped = False
        self.stop_warning_sent = False
        self.monitor_failure = ""
        self.status = ""
        self.account_id = ""


class TaskManager:
    def __init__(self, db: Database, hub: events.EventHub):
        self.db = db
        self.hub = hub
        self._lock = threading.RLock()
        self._running = {}
        self._thread = None
        self._stopping = threading.Event()
        self._shutdown_at = None
        self._streams: dict[str, WorkerOutput] = {}

    # --------------------------------------------------------
    # 生命周期
    # --------------------------------------------------------

    def start(self):
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stopping.clear()
            self._shutdown_at = None
            signals = self._recover_interrupted()
            self._purge_stale_files(keep_controls=signals)
            self._thread = threading.Thread(target=self._scheduler_loop, name="task-scheduler", daemon=True)
            self._thread.start()

    def request_shutdown(self):
        """停止接受新作业并同时通知全部在途任务，宽限时间从第一次通知开始。"""
        self._stopping.set()
        with self._lock:
            if self._shutdown_at is not None:
                return
            self._shutdown_at = time.monotonic()
            task_ids = list(self._running)
        for task_id in task_ids:
            try:
                control.write_command(task_id, control.STOP, reason="webui_shutdown")
            except OSError:
                _logger.warning("无法写入退出指令，等待后台进程退出")

    def shutdown(self, grace: float = 25.0):
        self.request_shutdown()
        deadline = self._shutdown_at + max(0.0, grace)
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=max(2.0, deadline - time.monotonic()))
        with self._lock:
            running = list(self._running.values())
        for handle in running:
            remaining = deadline - time.monotonic()
            if remaining > 0:
                try:
                    handle.process.wait(timeout=remaining)
                except (subprocess.TimeoutExpired, OSError):
                    pass
            if handle.process.poll() is None:
                self._force_stop(handle)
        # 所有 monitor 共用一个收尾期限，避免任务数成倍放大退出等待时间。
        finish_by = time.monotonic() + 2.0
        for handle in running:
            if handle.monitor is not threading.current_thread():
                handle.monitor.join(timeout=max(0.0, finish_by - time.monotonic()))

    def _recover_interrupted(self) -> set[str]:
        """保留排队任务。仅向上次的任务控制通道发停止指令，磁盘里的 PID 可能已复用。"""
        signals = set()
        for task_id in self.db.active_task_ids():
            row = self.db.get_task(task_id)
            if not row or row["status"] == "pending":
                continue
            message = "WebUI 重启，上次运行的任务已中断"
            if os.path.isfile(paths.control_path(task_id)):
                try:
                    control.write_command(task_id, control.STOP, reason="restart")
                    signals.add(task_id)
                except OSError:
                    message += "，无法写入停止指令，请检查数据目录权限"
            self._record_event(task_id, row["account_id"], "interrupted", message,
                               level="warning", stage="recovery",
                               updates={"status": "interrupted", "error": message, "finished_at": time.time()})
        return signals

    # --------------------------------------------------------
    # 批次与子任务
    # --------------------------------------------------------

    def create_run(self, tasks: list, run_id: str, note: str = "") -> dict:
        self.db.create_run_with_tasks(run_id, tasks, note=note)
        for task in tasks:
            name = task['course_name'] or task['course_id']
            scheduled_at = task.get("not_before")
            message = (f"任务已创建，将于 {format_schedule(scheduled_at)} 自动开始: {name}"
                       if scheduled_at else f"任务已创建: {name}")
            self.db.add_event(task["id"], task["account_id"], "task_created",
                              message, level="info", stage="queue",
                              payload={"feature": task["feature"], "run_id": run_id,
                                       "not_before": scheduled_at or None})
        return self.db.get_run(run_id)

    def retry_task(self, task_id: str) -> dict:
        """检查与创建受同一把调度锁保护，避免并行重试请求同时入队。"""
        with self._lock:
            return self._retry_locked(task_id)

    def _retry_locked(self, task_id: str) -> dict:
        from . import accounts
        from .task_model import new_task_id

        row = self.db.get_task(task_id)
        if not row:
            raise KeyError("任务不存在")
        if row["status"] not in TERMINAL_STATES:
            raise ValueError("任务仍在进行中")
        account = accounts.get_account(row["account_id"])
        if not account:
            raise ValueError("原账号已删除或已更换，请在课程页为当前账号新建任务")
        if not account.get("enabled", True):
            raise ValueError("账号已停用，请先启用账号")
        snapshot, effective = self._load_params(row)
        duplicates = self.db.find_active_duplicate(
            row["account_id"], row.get("course_id"), row.get("class_id"),
            row.get("feature"), exclude_id=task_id)
        for candidate in duplicates:
            try:
                _, other = self._load_params(candidate)
            except ValueError:
                continue
            if other == effective:
                return {**candidate, "retry_reused": True}
        if duplicates:
            raise ValueError("同一课程已有参数或选择范围不同的任务，请等待该任务结束或先停止它")
        new_id = new_task_id()
        run_id = row.get("run_id")
        created = self.db.create_task({
            "id": new_id,
            "run_id": run_id,
            "account_id": row["account_id"],
            "account_label": account.get("label", row["account_label"]),
            "retry_of": task_id,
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
        return created

    @staticmethod
    def _load_params(row: dict) -> tuple[dict, dict]:
        """保留原始快照作历史证据，用校验并归一化后的参数比对和启动。"""
        snapshot = decode_object(row.get("params_json"))
        if snapshot is None:
            raise ValueError("任务参数已损坏，请核对原执行范围后重新创建任务")
        try:
            parsed = TaskParams.model_validate(snapshot)
            parsed.check_target(row["feature"], row.get("course_id", ""), row.get("class_id", ""))
        except ValueError:
            raise ValueError("任务参数不完整或已失效，请核对原执行范围后重新创建任务") from None
        return snapshot, parsed.for_feature(row["feature"])

    # --------------------------------------------------------
    # 调度循环
    # --------------------------------------------------------

    def _scheduler_loop(self):
        last_maintenance = 0.0
        while not self._stopping.is_set():
            try:
                self._tick()
                # 定期维护（每小时）：事件保留期清理 + 已结束任务保留期清理
                if time.time() - last_maintenance >= 3600:
                    last_maintenance = time.time()
                    self._run_maintenance()
            except Exception:  # 调度器不允许因单次异常退出
                _logger.exception("调度循环异常")
            self._stopping.wait(1.0)

    def _run_maintenance(self):
        """每小时一次的清理；任何一步失败只记日志，绝不影响调度。"""
        try:
            days = int(settings.resolve("storage.log_retention_days", 7) or 0)
            removed = self.db.prune_events(days)
            if removed:
                _logger.info("已清理 %s 条超过 %s 天的事件", removed, days)
        except Exception:
            _logger.exception("事件保留期清理失败")
        try:
            removed = self.cleanup_expired_tasks()
            if removed:
                _logger.info("已按保留期删除 %s 个已结束任务", removed)
        except Exception:
            _logger.exception("已结束任务保留期清理失败")

    def cleanup_expired_tasks(self) -> int:
        """
        按「已结束任务保留天数」删除历史任务及其事件；0 表示不自动清理。

        分批删除（每批 500，单次最多 20 批），避免一次长时间占住数据库锁与调度线程。
        """
        try:
            days = int(settings.resolve("storage.task_retention_days", 0) or 0)
        except (TypeError, ValueError):
            days = 0
        if days <= 0:
            return 0
        cutoff = time.time() - days * 86400
        removed = 0
        for _ in range(20):
            ids = self.db.terminal_task_ids_before(cutoff, limit=500)
            if not ids:
                break
            removed += self.db.delete_tasks(ids)
            for task_id in ids:
                self._remove_task_files(task_id)
            if len(ids) < 500:
                break
        return removed

    def _tick(self):
        self._prune_finished()
        limit = int(settings.resolve("scheduler.max_active_workers", 8))
        with self._lock:
            free = limit - self._active_slots()
            busy = self._busy_accounts()
        if free <= 0 or self._stopping.is_set():
            return
        # 只取队列的标识和时间快照。启动后 pending 会减少，按 offset 翻页会跳过候选任务。
        now = time.time()
        for row in self.db.pending_queue():
            if row["not_before"] > now or row["account_id"] in busy:
                continue
            if self._launch(row) is False:
                continue
            busy.add(row["account_id"])
            free -= 1
            if free <= 0 or self._stopping.is_set():
                break

    def _busy_accounts(self) -> set:
        """调用时持有调度锁。暂停的任务让出执行名额。"""
        busy = set()
        for task_id, handle in self._running.items():
            if handle.status in _SLOT_EXEMPT_STATUSES:
                continue
            account_id = getattr(handle, "account_id", "")
            if not account_id:
                account_id = (self.db.task_for_event(task_id) or {}).get("account_id")
            if account_id:
                busy.add(account_id)
        return busy

    def _active_slots(self) -> int:
        return sum(handle.status not in _SLOT_EXEMPT_STATUSES for handle in self._running.values())

    def _prune_finished(self):
        overdue = []
        grace = float(settings.resolve("scheduler.stop_grace_seconds", 25))
        with self._lock:
            for task_id, handle in list(self._running.items()):
                code = handle.process.poll()
                if code is not None:
                    # monitor 也需要调度锁才能提交末尾事件，不能在锁内 join。
                    if not handle.monitor.is_alive():
                        if handle.monitor_failure:
                            self._reconcile_exit(task_id, handle.account_id, code, handle.monitor_failure)
                            control.clear(task_id)
                            self._remove_task_files(task_id)
                        self._running.pop(task_id, None)
                elif (handle.stop_requested_at and not handle.force_stopped
                      and time.time() - handle.stop_requested_at > grace):
                    overdue.append(handle)
        for handle in overdue:
            self._force_stop(handle)

    # --------------------------------------------------------
    # Worker 进程
    # --------------------------------------------------------

    def _launch(self, row: dict):
        # 排队快照可能已经过期；停止与启动共用锁，防止已停止任务被重新拉起。
        with self._lock:
            current = self.db.get_task(row["id"])
            if (not current or current["status"] != "pending" or self._stopping.is_set()
                    or (current["not_before"] or 0) > time.time()
                    or row["id"] in self._running
                    or current["account_id"] in self._busy_accounts()
                    or self._active_slots() >= int(settings.resolve("scheduler.max_active_workers", 8))):
                return False
            self._launch_pending(current)
            return True

    def _launch_pending(self, row: dict):
        from . import accounts

        task_id = row["id"]
        account = accounts.get_account(row["account_id"], public=False)
        if not account or not account.get("enabled", True):
            message = "账号已被删除" if not account else "账号已停用"
            self._accept_event(task_id, row["account_id"], WorkerEvent("task_failed", message, "error", "queue"))
            return

        process = None
        try:
            task_payload = self._build_task_payload(row, account)
            control.ensure_run(task_id)
            self._record_event(task_id, row["account_id"], "worker_starting",
                               "正在启动 Worker 进程", stage="boot",
                               updates={"status": "starting", "started_at": row.get("started_at") or time.time()})
            process = spawn("task", task_payload, worker_env({"WEBUI_TASK_ID": task_id}))
            self.db.update_task(task_id, pid=process.pid)
            monitor = threading.Thread(target=self._monitor, args=(task_id, process),
                                       name=f"monitor-{task_id[:8]}", daemon=True)
            handle = RunningTask(task_id, process, monitor)
            handle.status = "starting"
            handle.account_id = row["account_id"]
            self._running[task_id] = handle
            monitor.start()
        except Exception as exc:
            self._running.pop(task_id, None)
            if process is not None:
                stop_process(process, 0.5)
                wait_exit(process, timeout=1)
            control.clear(task_id)
            message = redact(f"Worker 启动失败: {exc}")
            self._accept_event(task_id, row["account_id"], WorkerEvent("task_failed", message, "error", "boot"))

    def _build_task_payload(self, row: dict, account: dict) -> dict:
        """组装仅供管道传输的任务快照：账号凭据 + 课程 + 功能 + 参数快照 + 外部服务配置"""
        _, params = self._load_params(row)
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
            "params": params,
            "llm": config.get("llm", {}),
            "question_bank_path": paths.QUESTION_BANK_FILE,
            "question_bank_enabled": bool(question_bank.get("enabled", True)),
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
            params["advanced"].setdefault("log_level", log_level)
        return task_payload

    def _monitor(self, task_id: str, process: subprocess.Popen):
        row = self.db.get_task(task_id) or {}
        account_id = row.get("account_id", "")
        failure = ""
        try:
            try:
                for text in iter_lines(process):
                    if text:
                        self._handle_line(task_id, account_id, text)
            finally:
                self._flush_traceback(task_id, account_id)
        except Exception as exc:
            failure = redact(f"监控线程读取 Worker 输出失败: {exc}")
            if process.poll() is None:
                try:
                    control.write_command(task_id, control.STOP, reason="monitor_failure")
                except OSError:
                    _logger.warning("无法写入停止指令")
        finally:
            exit_code = wait_exit(process, timeout=2 if failure else 10)
            if process.poll() is None:
                # 读管道失败或关闭并不等于进程已退出。保留 STOP 和占用名额，调度线程负责确认。
                self._defer_exit(task_id, account_id, failure)
            else:
                try:
                    self._reconcile_exit(task_id, account_id, exit_code, failure)
                finally:
                    control.clear(task_id)
                    self._remove_task_files(task_id)

    def _defer_exit(self, task_id, account_id, failure):
        message = failure or "后台进程关闭了输出通道但尚未退出，正在停止"
        with self._lock:
            handle = self._running.get(task_id)
            if not handle:
                return
            handle.monitor_failure = message
            handle.stop_requested_at = handle.stop_requested_at or time.time()
            handle.status = "stopping"
            try:
                control.write_command(task_id, control.STOP, reason="monitor_failure")
            except OSError:
                _logger.warning("无法写入停止指令，将按宽限时间终止进程")
            row = self.db.get_task(task_id)
            if row and row["status"] not in TERMINAL_STATES:
                self._publish_event(task_id, account_id,
                                    WorkerEvent("stop_delayed", message, "error", "monitor"),
                                    row, {"status": "stopping", "error": message})

    def _reconcile_exit(self, task_id: str, account_id: str, exit_code: int, failure: str):
        """Worker 来不及发终态时补记结果。读管道失败不能推断任务成功。"""
        with self._lock:
            row = self.db.get_task(task_id)
            if not row:
                return
            if failure:
                self._record_event(task_id, account_id, "worker_crash", failure, level="error", stage="monitor")
            if row["status"] in TERMINAL_STATES:
                return
            handle = self._running.get(task_id)
            if handle and handle.force_stopped:
                final, level, message = "stopped", "warning", "超过宽限时间，已强制终止"
            elif failure:
                final, level, message = "failed", "error", failure
            elif exit_code == 3 or (exit_code == 0 and row["status"] == "stopping"):
                final, level, message = "stopped", "warning", "任务已停止"
            elif exit_code == 0:
                final, level, message = "succeeded", "success", "任务完成"
            else:
                hint = worker_exit_hint(exit_code)
                message = f"后台进程异常退出（退出码 {exit_code}）" + (f"：{hint}" if hint else "")
                final, level = "failed", "error"
            fields = {"status": final, "finished_at": time.time(), "error": "" if final == "succeeded" else message}
            self._publish_event(task_id, account_id, WorkerEvent(final, message, level, "finish"), row, fields)
            self._record_event(task_id, account_id, "worker_exit",
                               f"后台进程已退出 (code {exit_code})",
                               level="error" if final == "failed" else "info", stage="finish",
                               payload={"exit_code": exit_code})

    def _handle_line(self, task_id: str, account_id: str, text: str):
        # 每个子进程只有一个读取线程，解码与脱敏在调度锁之外进行。
        with self._lock:
            stream = self._streams.get(task_id)
        if stream is None:
            stream = WorkerOutput()
            with self._lock:
                self._streams[task_id] = stream
        for event in stream.feed(task_id, text):
            self._accept_event(task_id, account_id, event)

    def _flush_traceback(self, task_id: str, account_id: str):
        with self._lock:
            stream = self._streams.pop(task_id, None)
        if stream is not None:
            for event in stream.flush():
                self._accept_event(task_id, account_id, event)

    def _accept_event(self, task_id: str, account_id: str, event: WorkerEvent):
        with self._lock:
            row = self.db.task_for_event(task_id)
            if not row:
                return
            if event.name in ("paused", "resumed"):
                # 旧确认可能在下一条命令后才到达。不能据此把正在运行的账号错误地让给队列。
                signal = control.read_command(task_id)
                expected = control.PAUSE if event.name == "paused" else control.RUN
                version = event.payload.get("control_version")
                if signal and (signal.get("command") != expected
                               or (version is not None and version != signal.get("version"))):
                    return
            fields = task_changes(row, event, time.time())
            target = fields.get("status")
            if target and not self._guard_status(task_id, row["status"], target):
                return
            self._publish_event(task_id, account_id, event, row, fields)

    def _guard_status(self, task_id: str, current: str, target: str):
        """默认记录异常迁移。严格模式下不应用非法状态事件。"""
        if current == target:
            return True
        if can_transition(current, target):
            return True
        row = self.db.get_task(task_id)
        account_id = row.get("account_id", "") if row else ""
        strict = os.environ.get("TASK_STATE_GUARD_STRICT") == "1"
        result = "已拦截" if strict else "观察模式，未拦截"
        text = f"状态机告警: {current} → {target} 不在允许的迁移表内（{result}）"
        self.db.add_event(task_id, account_id, "state_guard", text,
                          level="warning", stage="state_guard")
        return not strict

    def _remember_status(self, task_id: str, status: str):
        """刷新运行期句柄缓存的状态（并发槽计数使用，不查库）"""
        with self._lock:
            handle = self._running.get(task_id)
            if handle is not None:
                handle.status = status

    def _record_event(self, task_id: str, account_id: str, event: str, message: str,
                      level: str = "info", stage: str = "", payload: dict = None, *, updates: dict = None):
        item = WorkerEvent(event, redact(message), level, stage, redact_data(payload or {}))
        with self._lock:
            row = self.db.task_for_event(task_id)
            if row:
                return self._publish_event(task_id, account_id, item, row, updates or {})

    def _publish_event(self, task_id: str, account_id: str, item: WorkerEvent, task: dict, fields: dict):
        """在调度锁内按顺序提交状态、更新句柄、推送 SSE。"""
        now = time.time()
        event_id = self.db.add_event(task_id, account_id, item.name, item.message,
                                     level=item.level, stage=item.stage, payload=item.payload,
                                     ts=now, task_updates=fields)
        if "status" in fields:
            self._remember_status(task_id, fields["status"])
            if fields["status"] in TERMINAL_STATES and task.get("run_id"):
                self.db.refresh_run_status(task["run_id"])
        feature = task.get("feature", "")
        description = narrative.describe(item.name, item.message, level=item.level, stage=item.stage,
                                         payload=item.payload, feature=feature)
        record = events.make_record(
            event_id, task_id, account_id, item.name, item.message,
            level=item.level, stage=item.stage, payload=item.payload, ts=now,
            narrative=description,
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
        if status in TERMINAL_STATES:
            raise ValueError(control_refusal("stop", status))
        handle = self._running.get(task_id)
        if handle is None and status == "pending":
            # 还没有进程读取指令，终态和日志一次落库，无需创建控制文件。
            self._record_event(task_id, row["account_id"], "stop_requested", "任务在开始前被停止",
                               level="warning", stage="control", updates={
                                   "status": "stopped", "error": "任务在开始前被停止", "finished_at": time.time(),
                               })
        else:
            control.write_command(task_id, control.STOP, reason="user")
            if handle and handle.stop_requested_at is None:
                handle.stop_requested_at = time.time()
            self._record_event(task_id, row["account_id"], "stop_requested",
                               "用户请求停止任务", level="warning", stage="control",
                               updates={"status": "stopping"})
        return self.db.get_task(task_id)

    def _command(self, task_id: str, command: str, allowed: tuple) -> dict:
        with self._lock:
            return self._command_locked(task_id, command, allowed)

    def _command_locked(self, task_id: str, command: str, allowed: tuple) -> dict:
        row = self.db.get_task(task_id)
        if not row:
            raise KeyError("任务不存在")
        status = row.get("status")
        if status in TERMINAL_STATES or status not in allowed:
            raise ValueError(control_refusal(command, status))

        if self._stopping.is_set():
            raise ValueError("服务正在退出，不能再暂停或继续任务")
        if command == "pause":
            signal = control.write_command(task_id, control.PAUSE, reason="user")
            updates = {"status": "pausing"}
            message = "用户请求暂停任务"
        else:
            # pausing 尚未释放名额，此时继续只是撤销暂停。已暂停的任务必须重新取得名额。
            if status == "paused":
                if row["account_id"] in self._busy_accounts():
                    raise ValueError("同一账号已有任务运行，请等它结束或确认暂停后再继续")
                if self._active_slots() >= int(settings.resolve("scheduler.max_active_workers", 8)):
                    raise ValueError("运行任务数已达并发上限，请等待空闲名额后再继续")
            signal = control.write_command(task_id, control.RUN, reason="user")
            updates = {"status": "running", "started_at": row.get("started_at") or time.time()}
            message = "用户请求继续任务"
        self._record_event(task_id, row["account_id"], f"{command}_requested", message,
                           stage="control", payload={"control_version": signal["version"]}, updates=updates)
        return self.db.get_task(task_id)

    def _force_stop(self, handle: RunningTask):
        with self._lock:
            if handle.force_stopped or handle.process.poll() is not None:
                return
            handle.force_stopped = True
        self._terminate(handle)
        with self._lock:
            if handle.process.poll() is None:
                # 信号发送失败时仍占用账号和执行名额，下个宽限周期再尝试，避免报假成功。
                handle.force_stopped = False
                handle.stop_requested_at = time.time()
                if not handle.stop_warning_sent:
                    handle.stop_warning_sent = True
                    row = self.db.get_task(handle.task_id)
                    if row and row["status"] not in TERMINAL_STATES:
                        self._record_event(handle.task_id, row["account_id"], "stop_delayed",
                                           "后台进程尚未退出，将继续尝试停止", level="warning", stage="control")
                return
            row = self.db.get_task(handle.task_id)
            if not row or row["status"] in TERMINAL_STATES:
                return
            fields = {"status": "stopped", "error": "超过宽限时间，已强制终止", "finished_at": time.time()}
            event = WorkerEvent("force_stop", "Worker 未在宽限时间内退出，已强制终止", "warning", "control")
            self._publish_event(handle.task_id, row["account_id"], event, row, fields)

    @staticmethod
    def _terminate(handle: RunningTask):
        stop_process(handle.process, 5.0)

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

    # --------------------------------------------------------
    # 定时开始、排队信息
    # --------------------------------------------------------

    def schedule(self, task_id: str, not_before) -> dict:
        """设置或取消排队中任务的定时开始时间；None / 0 表示取消（按排队顺序执行）。"""
        with self._lock:
            return self._schedule_locked(task_id, not_before)

    def _schedule_locked(self, task_id: str, not_before) -> dict:
        row = self.db.get_task(task_id)
        if not row:
            raise KeyError("任务不存在")
        if row.get("status") != "pending":
            raise ValueError("只有排队中的任务可以设置定时开始时间；任务开始后不能再修改")
        try:
            value = float(not_before or 0)
        except (TypeError, ValueError):
            raise ValueError("定时开始时间格式不正确")
        if not math.isfinite(value):
            raise ValueError("定时开始时间格式不正确")
        if value and value < time.time():
            raise ValueError("定时开始时间已经过去，请选择将来的时间")
        if value and value > time.time() + 366 * 86400:
            raise ValueError("定时开始时间最多只能设置到一年以内")
        stored = value or None
        self.db.update_task(task_id, not_before=stored)
        message = (f"已设置定时开始：{format_schedule(stored)}" if stored
                   else "已取消定时开始，任务按排队顺序执行")
        self.db.add_event(task_id, row["account_id"], "schedule_changed", message,
                          level="info", stage="queue", payload={"not_before": stored})
        return self.db.get_task(task_id)

    def queue_info(self, rows: list) -> dict:
        """
        排队任务的位次与等待原因：{task_id: {position, reason, label}}。

        只计算传入行里 status=pending 的任务。位次按调度顺序（先创建先执行）在
        「已到开始时间」的排队任务里排；原因有四种：
        scheduled（等定时）/ account_busy（同账号串行）/ slots_full（并发已满）/ starting（即将开始）。
        """
        wanted = {row["id"] for row in rows if row.get("status") == "pending"}
        if not wanted:
            return {}
        queue = self.db.pending_queue()
        if not queue:
            return {}
        with self._lock:
            busy = self._busy_accounts()
            slots = self._active_slots()
        limit = max(1, int(settings.resolve("scheduler.max_active_workers", 8)))
        now = time.time()
        info, position = {}, 0
        for item in queue:
            due = float(item.get("not_before") or 0) <= now
            if due:
                position += 1
            task_id = item["id"]
            if task_id not in wanted:
                continue
            if not due:
                info[task_id] = {"position": None, "reason": "scheduled", "not_before": item["not_before"],
                                 "label": f"将于 {format_schedule(item['not_before'])} 自动开始"}
            elif item["account_id"] in busy:
                info[task_id] = {"position": position, "reason": "account_busy", "not_before": None,
                                 "label": "同一账号的其它任务正在执行，结束后自动开始"}
            elif position <= max(0, limit - slots):
                info[task_id] = {"position": position, "reason": "starting", "not_before": None,
                                 "label": "即将开始"}
            else:
                info[task_id] = {"position": position, "reason": "slots_full", "not_before": None,
                                 "label": f"同时执行的任务数已满（{limit} 个），前面的任务结束后自动开始"}
        return info

    # --------------------------------------------------------
    # 批量控制、删除历史
    # --------------------------------------------------------

    CONTROL_OPERATIONS = ("pause", "resume", "stop", "retry")

    def control_many(self, task_ids: list, operation: str) -> dict:
        """
        批量下达控制命令。逐个执行，单个被拒绝不影响其余；
        返回 {accepted, total, items: [{id, ok, status?, new_task_id?, reason?}]}。
        """
        if operation not in self.CONTROL_OPERATIONS:
            raise ValueError("不支持的批量操作，只能是暂停、继续、停止或重新执行")
        ids = list(dict.fromkeys(str(value) for value in task_ids if value))
        # 「继续 / 重新执行」要先知道每个任务是否已结束：一次批量取回，不逐个查
        known = ({row["id"]: row for row in self.db.get_tasks(ids)}
                 if operation in ("resume", "retry") and ids else {})
        items = []
        for task_id in ids:
            try:
                if operation in ("resume", "retry"):
                    row = known.get(task_id)
                    if not row:
                        raise KeyError("任务不存在")
                    if row.get("status") in TERMINAL_STATES:
                        # 已结束的任务「继续」等于用原参数重新执行（与单任务接口一致）
                        new_row = self.retry_task(task_id)
                        items.append({"id": task_id, "ok": True, "status": new_row.get("status"),
                                      "new_task_id": new_row.get("id"),
                                      "retry_reused": bool(new_row.get("retry_reused"))})
                        continue
                    if operation == "retry":
                        raise ValueError("只有已结束的任务可以重新执行")
                row = getattr(self, operation)(task_id)
                items.append({"id": task_id, "ok": True,
                              "status": row.get("status") if isinstance(row, dict) else None})
            except KeyError:
                items.append({"id": task_id, "ok": False, "reason": "任务不存在（可能已被删除）"})
            except (ValueError, RuntimeError) as exc:
                items.append({"id": task_id, "ok": False, "reason": str(exc)})
        accepted = sum(1 for item in items if item["ok"])
        return {"accepted": accepted, "total": len(items),
                "rejected": len(items) - accepted, "items": items}

    def delete_tasks(self, task_ids: list) -> dict:
        """
        删除已结束的任务（连同事件与残留文件）。进行中的任务不删，逐条说明原因。
        返回 {deleted, skipped: [{id, status, reason}]}。
        """
        ids = list(dict.fromkeys(str(value) for value in task_ids if value))
        rows = {row["id"]: row for row in self.db.get_tasks(ids)}
        removable, skipped = [], []
        for task_id in ids:
            row = rows.get(task_id)
            if row is None:
                skipped.append({"id": task_id, "status": None, "reason": "任务不存在"})
            elif row.get("status") not in TERMINAL_STATES:
                skipped.append({"id": task_id, "status": row.get("status"),
                                "reason": "任务还没有结束，不能删除；请先停止它"})
            else:
                removable.append(task_id)
        deleted = self.db.delete_tasks(removable) if removable else 0
        for task_id in removable:
            self._remove_task_files(task_id, control=True)
        return {"deleted": deleted, "skipped": skipped}

    def cleanup_history(self, status: str = "", account_id: str = "", feature: str = "",
                        q: str = "", before=0, keep_latest: int = 0,
                        preview: bool = False, task_ids: list = None) -> dict:
        """
        按条件清理已结束的任务。只碰终态任务——筛选条件里出现非终态状态直接拒绝，
        避免把「清理历史」误用成「删除进行中的任务」。

        给了 task_ids 时只在这些任务里挑（进行中的会被跳过并计数）；
        keep_latest：无论条件如何，保留每个账号最近 N 条已结束记录（续跑入口在其中）。
        """
        if task_ids:
            rows, skipped_active = [], 0
            for row in self.db.get_tasks(task_ids):
                if row.get("status") in TERMINAL_STATES:
                    rows.append(row)
                else:
                    skipped_active += 1
        else:
            skipped_active = 0
            wanted = [item for item in str(status or "").split(",") if item]
            invalid = [item for item in wanted if item not in TERMINAL_STATES]
            if invalid:
                raise ValueError("只能清理已结束的任务（已完成 / 失败 / 已停止 / 已中断）")
            filters = {"status": ",".join(wanted) or ",".join(TERMINAL_STATES),
                       "account_id": account_id, "feature": feature, "q": q,
                       "finished_before": before or None}
            rows, offset = [], 0
            while True:
                page = self.db.list_tasks(filters, limit=500, offset=offset)  # 新的在前
                rows.extend(page)
                if len(page) < 500:
                    break
                offset += len(page)
        try:
            keep = max(0, int(keep_latest or 0))
        except (TypeError, ValueError):
            keep = 0
        if keep:
            seen = {}
            kept_rows = []
            for row in rows:  # rows 按创建时间从新到旧
                count = seen.get(row["account_id"], 0)
                if count < keep:
                    seen[row["account_id"]] = count + 1
                else:
                    kept_rows.append(row)
            rows = kept_rows
        by_status = {}
        for row in rows:
            by_status[row["status"]] = by_status.get(row["status"], 0) + 1
        summary = {"count": len(rows), "by_status": by_status,
                   "skipped_active": skipped_active,
                   "oldest": min((row.get("finished_at") or 0 for row in rows), default=None),
                   "newest": max((row.get("finished_at") or 0 for row in rows), default=None)}
        if preview:
            return {"preview": True, **summary}
        ids = [row["id"] for row in rows]
        deleted = self.db.delete_tasks(ids) if ids else 0
        for task_id in ids:
            self._remove_task_files(task_id, control=True)
        return {"preview": False, **summary, "deleted": deleted}

    @staticmethod
    def _remove_task_files(task_id: str, control: bool = False):
        """清理旧版本的任务快照及可选的控制文件。"""
        targets = [paths.task_file_path(task_id)]
        if control:
            targets.append(paths.control_path(task_id))
        for path in targets:
            for name in (path, path + ".tmp"):
                try:
                    os.remove(name)
                except OSError:
                    pass

    def _purge_stale_files(self, keep_controls=()):
        """只清理旧版本生成的作业快照与过期控制文件，保留重启时刚写入的停止指令。"""
        for folder, pattern in ((paths.TASK_DIR, _JOB_FILE), (paths.CONTROL_DIR, _CONTROL_FILE)):
            try:
                names = os.listdir(folder)
            except OSError:
                continue
            for name in names:
                if not pattern.fullmatch(name):
                    continue
                if folder == paths.CONTROL_DIR and name.partition(".")[0] in keep_controls:
                    continue
                try:
                    os.remove(os.path.join(folder, name))
                except OSError:
                    _logger.warning("未能清理旧作业文件，请检查数据目录权限")


_CONTROL_FILE = re.compile(r"[0-9a-f]{32}\.json(?:\.tmp)?")
_JOB_FILE = re.compile(
    r"(?:(?:sync-|session-)?[0-9a-f]{32}|catalog-[0-9a-f]{32}-[\w-]{1,32}-(?:work|exam))"
    r"\.json(?:\.tmp)?"
)
