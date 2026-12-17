"""多账号工作台聚合路由。"""

from fastapi import APIRouter

from .. import accounts, sync_service
from ..task_model import ACTIVE_STATES, COURSE_FEATURES
from .. import main

router = APIRouter()

_EXECUTING = ACTIVE_STATES - {"pending", "paused"}


def _counts(statuses):
    return {
        "active": sum(statuses.get(key, 0) for key in _EXECUTING),
        "pending": statuses.get("pending", 0),
        "paused": statuses.get("paused", 0),
        "succeeded": statuses.get("succeeded", 0),
        "failed": statuses.get("failed", 0) + statuses.get("interrupted", 0),
    }


@router.get("/api/workspace/accounts")
def account_workspace():
    """一次读取全部账号的课程、当前任务和各自最近 12 条结果。"""
    profiles = accounts.list_accounts()
    if not profiles:
        return {"items": []}
    ids = [account["id"] for account in profiles]
    grouped = main.db.workspace_rows(ids, COURSE_FEATURES)
    rows = [row for group in grouped.values() for key in ("tasks", "recent") for row in group[key]]
    precomputed = main._unfinished_units_batch(rows)
    batch = main._batch_info(rows)
    sessions = main.sessions.statuses(ids)
    live = sync_service.live_snapshots(with_courses=True)
    items = []
    for account in profiles:
        key = account["id"]
        group = grouped[key]
        items.append({
            "account": sync_service.account_view(account, sessions[key], len(group["courses"]), live),
            "courses": sync_service.course_views(group["courses"], live.get(key), history=True),
            "tasks": [main._task_view(row, precomputed, batch) for row in group["tasks"]],
            "recent": [main._task_view(row, precomputed, batch) for row in group["recent"]],
            "counts": _counts(group["statuses"]),
        })
    return {"items": items}
