"""
账号课程同步服务

- 同步在独立子进程中执行，Web 进程不持有超星 Session
- 结果写入 courses 表（按账号隔离）并更新账号的登录/同步状态
- 同步失败时保留上一次课程快照，只记录错误与“课程可能过期”标记
"""

import re
import threading
import time

from courseark.redaction import redact, redact_data

from . import accounts, events, narrative
from .subprocess_runner import account_job, iter_lines, parse_record, spawn, stop_process, wait_exit

_lock = threading.RLock()
_running = {}  # account_id -> {"started_at": float, "process": Popen}


def is_syncing(account_id: str) -> bool:
    with _lock:
        return account_id in _running


def syncing_accounts() -> list:
    with _lock:
        return list(_running)


def shutdown(grace: float = 3.0) -> None:
    """Stop sync subprocesses before the API process exits."""
    with _lock:
        running = list(_running.values())
        _running.clear()
    deadline = time.monotonic() + max(0.0, grace)
    for reservation in running:
        process = reservation.get("process")
        if process is not None:
            _stop_process(process, max(0.1, deadline - time.monotonic()))


def _stop_process(process, grace: float) -> None:
    stop_process(process, grace)


def sync_account(db, hub: events.EventHub, account_id: str, blocking: bool = False,
                 *, cancel: threading.Event | None = None) -> dict:
    """
    触发账号同步

    Returns:
        dict: {"started": bool, "reason": str}
    """
    account = accounts.get_account(account_id, public=False)
    if not account:
        raise KeyError("账号不存在")
    with _lock:
        if cancel is not None and (cancel.is_set() or not account.get("enabled", True)
                                   or account.get("login_state") != "ok"):
            return {"started": False, "reason": "启动同步已取消"}
        if is_syncing(account_id):
            return {"started": False, "reason": "该账号正在同步中"}
        reservation = {"started_at": time.time(), "process": None}
        _running[account_id] = reservation

    try:
        process = spawn("sync", account_job(account))
    except Exception as exc:
        with _lock:
            if _running.get(account_id) is reservation:
                _running.pop(account_id, None)
        raise RuntimeError("无法启动课程同步进程，请重试") from exc
    with _lock:
        cancelled = _running.get(account_id) is not reservation
        if not cancelled:
            reservation["process"] = process
    if cancelled:
        _stop_process(process, 1.0)
        wait_exit(process, timeout=1)
        raise RuntimeError("本机服务正在关闭")

    def publish(event, message, **kwargs):
        with _lock:
            if _running.get(account_id) is reservation:
                _publish(db, hub, account_id, event, message, **kwargs)

    def _consume():
        result = None
        failure = None
        failure_payload = None
        missing_module = None
        try:
            for text in iter_lines(process):
                if not text:
                    continue
                record = parse_record(text)
                if record is None:
                    match = re.fullmatch(r"ModuleNotFoundError: No module named '([\w.]{1,100})'", text)
                    if match:
                        missing_module = match.group(1)
                    publish("log", text[:1000], level="info")
                    continue
                event = record.get("event", "log")
                message = record.get("message", "")
                payload = record.get("payload") or {}
                if not isinstance(payload, dict):
                    continue
                if event == "sync_result":
                    # 完整课程清单只用于合并，避免复制到事件表和 SSE。
                    result = payload
                    continue
                if event not in ("log", "sync_progress", "sync_failed", "login_started",
                                 "login_succeeded", "courses_loaded", "antispider_required"):
                    continue
                if event == "sync_failed":
                    # 由 _finalize 统一记录一次失败，保留 Worker 的诊断信息。
                    failure = message or "课程同步失败"
                    failure_payload = payload
                    continue
                publish(event, message, level=record.get("level", "info"), payload=payload)
        except Exception:
            failure = "读取课程同步结果失败，请重试"
        finally:
            code = wait_exit(process)
            try:
                if code and not failure and missing_module:
                    failure = f"课程同步缺少 Python 模块 {missing_module}，请在「设置 → 环境自检」检查运行依赖"
                with _lock, accounts.current_credentials(account) as current:
                    if current and _running.get(account_id) is reservation:
                        _finalize(db, hub, account_id, result, failure, code, failure_payload)
            finally:
                with _lock:
                    if _running.get(account_id) is reservation:
                        _running.pop(account_id, None)

    if blocking:
        _consume()
        return {"started": True, "reason": ""}
    threading.Thread(target=_consume, name=f"sync-{account_id[:8]}", daemon=True).start()
    return {"started": True, "reason": ""}


def _finalize(db, hub, account_id: str, result, failure, exit_code: int, failure_payload=None):
    if exit_code == 0 and not failure and isinstance(result, dict) and isinstance(result.get("courses"), list):
        courses = result["courses"]
        try:
            db.replace_courses(account_id, courses)
        except Exception:
            failure = "课程列表保存失败，已保留上次快照，请检查课程数据和本机存储"
        else:
            missing = sum(c.get("progress_available") is False for c in courses)
            detail = ""
            if missing:
                detail = f"{missing} 门课程进度未更新，已有进度已保留"
                errors = result.get("course_errors") or []
                if errors and isinstance(errors[0], dict) and errors[0].get("error"):
                    detail += "。" + redact(errors[0]["error"])[:160]
            accounts.mark_sync(account_id, True, error=detail, missing=missing,
                               display_name=result.get("display_name", ""))
            message = f"已同步 {len(courses)} 门课程" + (f"，{detail}" if detail else "")
            _publish(db, hub, account_id, "sync_completed", message,
                     level="warning" if missing else "success",
                     payload={"courses": len(courses), "progress_missing": missing})
            return
    message = redact(failure or f"同步进程异常退出 (exit={exit_code})")
    accounts.mark_sync(account_id, False, error=message, login_failed=message.startswith("登录失败"))
    _publish(db, hub, account_id, "sync_failed", message, level="error", payload=failure_payload)


def _publish(db, hub: events.EventHub, account_id: str, event: str, message: str,
             level: str = "info", payload: dict = None):
    """同步事件落库 + 推送（v2.4.0 T10）。

    此前事件 id 恒为 0 仅存内存：SSE 不写 id: 行、重启即丢、事件页看不到。
    现在写入 task_events 哨兵行（task_id="0"，该表无外键约束），
    拿到真实 id 后再 publish，SSE 据此携带游标、断线可增量续传。
    """
    message = redact(message)
    payload = redact_data(payload)
    event_id = db.add_event("0", account_id, event, message, level=level,
                            stage="sync", payload=payload)
    hub.publish(events.make_record(event_id, "0", account_id, event, message,
                                   level=level, stage="sync", payload=payload,
                                   narrative=narrative.describe(event, message, level=level, stage="sync", payload=payload)))
