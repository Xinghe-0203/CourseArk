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
from courseark.platform.profile import nickname

from . import accounts, events, narrative
from .courses import course_view, merge_snapshot
from .subprocess_runner import account_job, iter_lines, parse_record, spawn, stop_process, wait_exit

PROGRESS_TTL = 15 * 60
_lock = threading.RLock()
_running = {}  # account_id -> {"started_at": float, "process": Popen}


def is_syncing(account_id: str) -> bool:
    with _lock:
        return account_id in _running


def syncing_accounts() -> list:
    with _lock:
        return list(_running)


def live_snapshots(*, with_courses=False) -> dict:
    """临时预览只供本机界面读取。最终结果成功前不替换数据库里的可信快照。"""
    with _lock:
        result = {}
        for key, active in _running.items():
            view = {"progress": dict(active.get("progress") or {})}
            if active.get("display_name"):
                view["display_name"] = active["display_name"]
            if with_courses and "courses" in active:
                view["courses"] = [dict(row) for row in active["courses"]]
            result[key] = view
        return result


def preview_course(account_id, course_id, class_id):
    with _lock:
        current = _running.get(account_id, {})
        if "courses" not in current:
            return None
        matches = [row for row in current["courses"] if row["course_id"] == course_id
                   and (not class_id or row["class_id"] == class_id)]
        if len(matches) != 1:
            raise ValueError("当前课程或班级不唯一，请核对课程名单")
        return dict(matches[0])


def account_view(account, session, course_count, live):
    current = live.get(account["id"], {})
    progress = current.get("progress") or {}
    return {
        **account, "session": session, "syncing": account["id"] in live,
        "course_count": progress.get("courses", course_count), "sync_progress": progress or None,
        "display_name": current.get("display_name") or account.get("display_name", ""),
    }


def course_views(rows, live, *, history=False):
    """同步中先展示完整名单，逐项更新。班级的历史任务仍可从原快照打开。"""
    if live is not None and "courses" in live:
        # 预览与落库后使用相同顺序，更新结束时不能让鼠标下的课程突然换行。
        items = sorted(live["courses"], key=lambda row: (row["name"], row["course_id"], row["class_id"]))
        if history:
            by_class = {(r["course_id"], r["class_id"]): r.get("task_history", {}) for r in rows}
            for item in items:
                item["task_history"] = by_class.get((item["course_id"], item["class_id"]), {})
        return items
    if history:
        return [{**course_view(row), "task_history": row["task_history"]} for row in rows]
    return [course_view(row) for row in rows]


def _preview(reservation, courses, previous):
    rows = merge_snapshot(courses, previous, time.time())
    visible = []
    for row in rows:
        view = course_view(row)
        view["progress_pending"] = view["progress_stale"]
        visible.append(view)
    reservation["courses"] = visible
    reservation["progress"] = {
        "courses": len(rows), "total": sum(r["progress_pending"] for r in visible), "done": 0,
        "cached": sum(1 for row in rows if row.get("progress_reused")),
    }


def _update_preview(reservation, payload):
    rows = reservation.get("courses", [])
    index = payload.get("index")
    if not isinstance(index, int) or not 0 <= index < len(rows):
        return
    row = rows[index]
    if not row["progress_pending"]:
        return
    row["progress_pending"] = False
    reservation["progress"]["done"] += 1
    done, total = payload.get("mission_fn"), payload.get("mission_all")
    if isinstance(done, int) and isinstance(total, int) and 0 <= done <= total:
        row.update(mission_fn=done, mission_all=total, progress_stale=False, synced_at=time.time())


def cancel_account(account_id: str) -> None:
    """撤销旧凭据对应的预览和同步。迟到结果不能覆盖新一轮同步。"""
    with _lock:
        active = _running.pop(account_id, None)
    if active and active.get("process") is not None:
        _stop_process(active["process"], 0.5)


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
                 *, cancel: threading.Event | None = None, verified=None) -> dict:
    """
    触发账号同步

    Returns:
        dict: {"started": bool, "reason": str}
    """
    account = accounts.get_account(account_id, public=False)
    if not account:
        raise KeyError("账号不存在")
    with _lock:
        automatic = cancel is not None or verified is not None
        if (cancel is not None and cancel.is_set()) or (automatic and not account.get("enabled", True)):
            return {"started": False, "reason": "自动同步已取消"}
        if verified is not None:
            original, session = verified
            if any(original.get(k) != account.get(k) for k in ("id", "username", "password")):
                return {"started": False, "reason": "账号已变更"}
        if is_syncing(account_id):
            return {"started": False, "reason": "该账号正在同步中"}
        reservation = {"started_at": time.time(), "process": None}
        _running[account_id] = reservation

    try:
        job = account_job(account)
        if automatic:
            job["recent_courses"] = db.recent_course_keys(account_id, time.time() - PROGRESS_TTL)
        if verified is not None:
            job.pop("password", None)
            job["verified_session"] = session
        process = spawn("sync", job)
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
                if event in ("sync_roster", "sync_identity"):
                    with _lock, accounts.current_credentials(account) as current:
                        if current and _running.get(account_id) is reservation:
                            name = nickname(payload.get("display_name"), username=account["username"])
                            if name:
                                reservation["display_name"] = name
                            if event == "sync_roster":
                                _preview(reservation, payload["courses"], db.list_courses(account_id))
                                publish("sync_roster_ready", "已读取课程名单", payload=dict(reservation["progress"]))
                            else:
                                publish("sync_profile_ready", "已读取账号资料")
                    continue
                if event == "sync_progress":
                    with _lock:
                        if _running.get(account_id) is reservation:
                            _update_preview(reservation, payload)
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
            missing = sum(1 for c in courses if c.get("if_open", True)
                          and not c.get("progress_reused") and c.get("progress_available") is False)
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


def report_failure(db, hub, account_id, message):
    _publish(db, hub, account_id, "sync_failed", message, level="error")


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
