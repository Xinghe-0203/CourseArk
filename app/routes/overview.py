"""总览聚合路由。"""

import json
import os
import time

from fastapi import APIRouter

from .. import accounts, question_bank_manager, settings
from .. import main

router = APIRouter()

_ACTIVE = "running,starting,logging_in,loading_courses,pausing,stopping"
# 连续反爬达到这个次数后，平台要求的是人工验证（与 cli_copy 的阈值一致，仅用于展示）
_MANUAL_VERIFY_THRESHOLD = 3


def _antispider_state() -> dict:
    try:
        with open(os.path.join(main.paths.DATA_DIR, "antispider_state.json"), "r",
                  encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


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

    state = _antispider_state()
    if int(state.get("streak") or 0) >= _MANUAL_VERIFY_THRESHOLD:
        add("antispider", "error", "学习通正在要求人机验证，任务开始后会立即停下",
            f"已连续 {int(state.get('streak') or 0)} 次被要求验证。本程序不绕过人机验证。",
            "请先在手机或网页版学习通里手动完成验证，再重新执行任务", None)

    # 失败/中断且还没有重新执行的任务：同一门课（账号 + 课程 + 班级 + 功能）已有在途任务、
    # 或用户点过「不再提醒」的，都不再催
    dismissed = {str(value) for value in (settings.resolve("ui.dismissed_resume_tasks", []) or [])}
    broken = [row for row in db.list_tasks({"status": "failed,interrupted"}, limit=200)
              if row["id"] not in dismissed]

    def key_of(row):
        return (row["account_id"], row.get("course_id"), row.get("class_id"), row.get("feature"))

    handled = {key_of(row) for row in db.list_tasks(
        {"status": _ACTIVE + ",paused,pending"}, limit=500)}
    unhandled = {key_of(row) for row in broken} - handled
    if unhandled:
        add("task_failed", "warning",
            f"{len(unhandled)} 门课程的任务失败或中断后还没有重新执行",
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
    queue_rows = active + paused + pending
    precomputed = main._unfinished_units_batch(queue_rows)
    batch = main._batch_info(queue_rows)
    items = [main._task_view(row, precomputed, batch) for row in queue_rows[:60]]
    for row, item in zip(queue_rows[:60], items):
        # 运行中快照只给非终态任务（通常 ≤ 并发上限），总览页据此显示「当前在做什么/预计剩余」
        if item["status"] in main.LIVE_STATUSES:
            item["live"] = main._live_view(row)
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
