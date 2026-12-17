"""
课程目录服务：独立作业 / 独立考试的待做列表

设计要点：
- 列表由子进程 `worker catalog` 登录后只读拉取，Web 进程不持有超星 Session
- 结果缓存在 SQLite `course_catalog` 表，TTL 600 秒；`refresh=true` 强制重取
- 子进程 stdout 每行一个 JSON：`log` / `catalog_result` / `catalog_failed`
- 取数失败但仍有旧缓存时返回旧列表并带上 error，前端提示可重试
"""

import subprocess
import time

from courseark.redaction import redact

from . import accounts, sync_service
from .subprocess_runner import account_job, parse_record, spawn, stop_process

CATALOG_TTL = 600
CATALOG_TIMEOUT = 180
KINDS = ("work", "exam")


def fetch_catalog(db, account_id: str, course_id: str, kind: str = "work",
                  refresh: bool = False, class_id: str = "") -> dict:
    """
    读取某账号某课程的作业 / 考试列表

    Raises:
        KeyError: 账号不存在
        ValueError: kind 非法
        RuntimeError: 无缓存且取数失败（路由转为 502）
    """
    kind = (kind or "work").strip() or "work"
    if kind not in KINDS:
        raise ValueError("目录类型必须是 work 或 exam")
    account = accounts.get_account(account_id, public=False)
    if not account:
        raise KeyError("账号不存在")

    # 首次登录时界面先展示内存中的名册，目录也必须能识别这些尚未落盘的班级。
    course = sync_service.preview_course(account_id, course_id, class_id)
    if course is None:
        course = db.get_course(account_id, course_id, class_id)
    if not course:
        raise ValueError("未找到对应的课程和班级，请先同步课程")
    class_id = course["class_id"]
    cached = db.get_catalog(account_id, course_id, kind, class_id=class_id)
    now = time.time()
    if cached and not refresh and now - float(cached.get("fetched_at") or 0) < CATALOG_TTL:
        return _response(cached, from_cache=True)

    job = {
        **account_job(account),
        "course_id": course_id,
        "class_id": course.get("class_id", ""),
        "cpi": course.get("cpi", ""),
        "kind": kind,
    }
    try:
        items = _run_catalog_job(job)
    except RuntimeError as exc:
        with accounts.current_credentials(account) as current:
            if current and cached:
                return _response(cached, from_cache=True, error=str(exc))
        raise

    with accounts.current_credentials(account) as current:
        if not current:
            raise RuntimeError("账号信息已变更，请重新读取目录")
        stored = db.save_catalog(account_id, course_id, kind, items,
                                 fetched_at=time.time(), class_id=class_id)
    return _response(stored, from_cache=False)


def _response(catalog: dict, from_cache: bool, error: str = "") -> dict:
    return {
        "account_id": catalog.get("account_id", ""),
        "course_id": catalog.get("course_id", ""),
        "class_id": catalog.get("class_id", ""),
        "kind": catalog.get("kind", ""),
        "items": catalog.get("items") or [],
        "fetched_at": catalog.get("fetched_at"),
        "from_cache": bool(from_cache),
        "error": redact(error),
    }


def _run_catalog_job(job: dict) -> list:
    """目录查询有总超时，返回值必须来自正常退出的 Worker。"""
    try:
        process = spawn("catalog", job)
    except OSError as exc:
        raise RuntimeError("无法启动作业列表读取进程，请重试") from exc

    try:
        stdout, _ = process.communicate(timeout=CATALOG_TIMEOUT)
    except subprocess.TimeoutExpired:
        # v2.4.0 T1：超时终止走 worker/common 优雅终止阶梯
        stop_process(process, 5.0)
        raise RuntimeError("读取作业列表超时，请稍后重试")
    except Exception as exc:
        stop_process(process, 5.0)
        raise RuntimeError("读取作业列表失败，请重试") from exc

    items, failure = None, ""
    for line in (stdout or b"").decode("utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        record = parse_record(line)
        if record is None:
            continue
        event = record.get("event") or "log"
        payload = record.get("payload") or {}
        if not isinstance(payload, dict):
            payload = {}
        if event == "catalog_result":
            value = payload.get("items")
            if isinstance(value, list):
                items = value
        elif event == "catalog_failed":
            failure = str(record.get("message") or "").strip() or "读取列表失败"

    if failure:
        raise RuntimeError(redact(failure))
    if process.returncode != 0 or items is None:
        raise RuntimeError("读取作业列表失败，请稍后重试")
    return items
