"""总览聚合路由。"""

import os
import time

from fastapi import APIRouter

from courseark.platform.cooldown import STATE_FILE, read_state

from .. import accounts, question_bank_manager, settings
from .. import main
from ..task_model import actionable_filters

router = APIRouter()

_ACTIVE = "running,starting,logging_in,loading_courses,pausing,stopping"


def _attention(db, account_summary: dict) -> list:
    """
    「需要处理」清单：把散落在各处的问题汇成一份，每条都写明「出了什么事、该做什么」。

    只做汇总与指路，明细在各自页面里看。level：error（会导致任务失败）/
    warning（建议处理）/ info（知悉即可）。
    """
    items = []

    def add(key, level, title, detail, action, route, **extra):
        entry = {"key": key, "level": level, "title": title, "detail": detail,
                 "action": action, "route": route}
        entry.update(extra)
        items.append(entry)

    if account_summary.get("file_problem"):
        status = accounts.storage_status()
        add("accounts_file", "error", "账号文件已损坏，账号的新增、修改和删除已暂停",
            status["problem"],
            "从备份恢复" if status["backup_available"] else "手动修复账号文件",
            {"name": "accounts"})

    failed = [item for item in accounts.list_accounts()
              if item.get("enabled", True) and item.get("login_state") == "failed"]
    if failed:
        names = "、".join(str(item.get("label") or item.get("username_masked") or "")
                         for item in failed[:4])
        add("account_login", "error", f"{len(failed)} 个账号登录失败，这些账号的任务无法执行",
            names + (" 等" if len(failed) > 4 else "") + "：请在「账号」页核对密码",
            "去处理", {"name": "accounts"}, ids=[item["id"] for item in failed])

    if str(settings.resolve("defaults.answer.mode", "ai") or "ai") == "ai":
        if not str(settings.resolve("llm.api_key", "") or "").strip():
            add("llm_missing", "error", "答题方式是 AI，但还没有配置 API Key",
                "遇到答题缓存里没有的题目时将无法作答",
                "配置 AI 服务", {"name": "settings", "section": "ai"})

    state = read_state(os.path.join(main.paths.DATA_DIR, STATE_FILE))
    if state and state.needs_verification:
        add("antispider", "error", "学习通连续限制访问，请检查账号与安全验证",
            f"已连续 {state.streak} 次访问受限。本程序不绕过人机验证。",
            "请先在学习通核对账号和课程权限，按平台提示完成验证后再试", None)

    unhandled = db.actionable_course_count(actionable_filters(reminders=True))
    if unhandled:
        add("task_failed", "warning",
            f"{unhandled} 门课程的任务失败或中断后还没有重新执行",
            "可以直接重新执行（沿用原参数），或查看原因后再决定",
            "查看并处理", {"name": "tasks", "tab": "issues"})

    paused = db.count_tasks({"status": "paused"})
    if paused:
        add("task_paused", "info", f"{paused} 个任务处于暂停状态",
            "暂停的任务不会自动继续", "查看", {"name": "tasks", "tab": "active"})

    scheduled = sum(1 for row in db.pending_queue()
                    if float(row.get("not_before") or 0) > time.time())
    if scheduled:
        add("task_scheduled", "info", f"{scheduled} 个任务在等待定时开始",
            "到点后自动开始，也可以在任务页调整或取消", "查看",
            {"name": "tasks", "tab": "active"})
    return items


@router.get("/api/overview")
def overview(level: str = "all"):
    """总览聚合（v2.4.0 T7）；level=problem 时 recent_events 只含告警与错误。"""
    db = main.db
    day_start = time.mktime(time.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d"))
    stats = db.dashboard_stats(day_start)
    tasks_today = db.count_tasks({"since": day_start})
    active = db.list_tasks({"status": _ACTIVE}, limit=50)
    paused = db.list_tasks({"status": "paused"}, limit=50)
    pending = db.list_tasks({"status": "pending"}, limit=50)
    # level=problem：总览只关心需要处理的问题（warning/error），日志噪音不上屏
    recent = (db.problem_events(limit=60) if level == "problem"
              else db.recent_events(limit=60))
    # 轻量计数：总览每次刷新都会走到这里，不做全表扫描
    bank = question_bank_manager.counters()
    account_summary = accounts.summary()
    # 队列项直接用任务视图（与任务列表同一形状）：未完成单元数、排队位次、批次备注
    # 各走一次批量预取，不随任务数增长
    queue_rows = (active + paused + pending)[:60]
    precomputed = main._unfinished_units_batch(queue_rows)
    batch = main._batch_info(queue_rows)
    items = [main._task_view(row, precomputed, batch) for row in queue_rows]
    live = main._live_views(queue_rows)
    for item in items:
        if item["status"] in main.LIVE_STATUSES:
            item["live"] = live.get(item["id"])
    return {
        "accounts": account_summary,
        "tasks": {
            "active": db.count_tasks({"status": _ACTIVE}),
            "paused": db.count_tasks({"status": "paused"}),
            "pending": db.count_tasks({"status": "pending"}),
            "today_total": tasks_today,
        },
        "today": stats,
        "workers": main.manager.snapshot(),
        "question_bank": bank,
        "queue": items,
        "recent_events": [main._event_view(item) for item in recent],
        # 「需要处理」清单：账号、AI 配置、平台验证、失败任务、暂停与定时
        "attention": _attention(db, account_summary),
    }
