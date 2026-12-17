"""任务路由：批次创建、任务列表/详情/控制（单个与批量）、定时开始、删除与清理、
事件检索与导出、历史与已完成。"""

import json
import re
import time

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse

from pydantic import ValidationError

from ..errors import ApiError, validation_detail
from courseark.redaction import redact, redact_data
from ..task_manager import STATUS_LABELS, control_refusal
from ..task_model import RunCreateRequest, actionable_filters, build_tasks, is_terminal
from ..work_progress import unit_items
from .. import main

router = APIRouter()


@router.post("/api/runs", status_code=201)
def create_run(payload: RunCreateRequest):
    try:
        run_id, tasks, params = build_tasks(payload)
    except ValidationError as exc:
        raise ApiError(400, validation_detail(exc.errors()), code="invalid_request") from None
    except ValueError as exc:
        raise ApiError(400, str(exc), code="invalid_request")
    main.manager.create_run(tasks, run_id, note=payload.note)
    return {
        "run_id": run_id,
        "task_ids": [task["id"] for task in tasks],
        "count": len(tasks),
        "params": redact_data(params.snapshot()),
        # 定时开始时间原样带回，界面据此提示「将于 X 自动开始」
        "not_before": payload.not_before or None,
    }


@router.get("/api/runs")
def list_runs(limit: int = Query(default=50, ge=1, le=200),
              offset: int = Query(default=0, ge=0)):
    db = main.db
    rows = db.list_runs(limit, offset)
    return {"items": redact_data(rows)}


def _resolve_task_ids(payload) -> list:
    """批量接口的目标：优先用任务 id 列表，否则按筛选条件选中一批（有上限）。"""
    if payload.task_ids:
        return list(dict.fromkeys(payload.task_ids))
    filters = {"status": payload.status, "account_id": payload.account_id,
               "feature": payload.feature, "run_id": getattr(payload, "run_id", ""),
               "q": payload.q}
    if not any(filters.values()):
        raise ApiError(400, "请提供任务列表，或至少一个筛选条件（状态、账号、功能等）",
                       code="missing_field")
    ids, offset = [], 0
    while True:
        page = main.db.list_tasks(filters, limit=500, offset=offset)
        ids.extend(row["id"] for row in page)
        if len(page) < 500 or len(ids) >= main.BULK_LIMIT:
            break
        offset += len(page)
    return ids[:main.BULK_LIMIT]


@router.get("/api/tasks")
def list_tasks(status: str = "", account_id: str = "", run_id: str = "",
               feature: str = "", course_id: str = "", q: str = "",
               since: float = 0, until: float = 0,
               include_live: int = 0, actionable: bool = False,
               limit: int = Query(default=100, ge=1, le=500),
               offset: int = Query(default=0, ge=0)):
    """
    任务列表。

    include_live=1 时同时返回非终态任务的 live 快照（当前动作 / 已用时 / ETA）。
    前端此前只能先拿列表、再对每个运行中任务各打一次 /tasks/{id} 补 live，
    8 个小窗/列表同时刷新就是 8 次带逐题明细的详情请求；这里合并成一次。
    """
    db = main.db
    filters = {"status": status, "account_id": account_id, "run_id": run_id,
               "feature": feature, "course_id": course_id, "q": q,
               "since": since or None, "until": until or None}
    if actionable:
        filters.update(actionable_filters())
    rows = db.list_tasks(filters, limit, offset)
    # T5：一次批量预取非 succeeded 任务的未完成单元数，替代逐行 _unfinished_units
    precomputed = main._unfinished_units_batch(rows)
    # 批次备注与排队位次各一条 SQL，不随任务数增长
    batch = main._batch_info(rows)
    items = [main._task_view(row, precomputed, batch) for row in rows]
    if include_live:
        live = main._live_views(rows)
        for item in items:
            if item.get("status") in main.LIVE_STATUSES:
                item["live"] = live.get(item["id"])
    return {"total": db.count_tasks(filters), "items": items}


@router.get("/api/tasks/{task_id}")
def task_detail(task_id: str, include_exam_link: bool = False):
    db = main.db
    row = db.get_task(task_id)
    if not row:
        raise HTTPException(status_code=404, detail="任务不存在")
    detail = main._task_view(row)
    if row.get("retry_of"):
        # 历史清理保留来源编号。只有同一账号、课程、班级和功能之间才能跳转。
        source = db.get_task(row["retry_of"])
        detail["retry_source_available"] = bool(
            source and source["id"] != task_id
            and all(source[key] == row[key] for key in ("account_id", "course_id", "class_id", "feature"))
        )
    if include_exam_link and row.get("feature") == "exam":
        # 仅供本机详情页的打开按钮使用。参数显示、复制、历史和日志仍使用脱敏视图。
        from courseark.content.exam_answer_page import parse_exam_url
        params = main._json(row.get("params_json"))
        exam = params.get("exam") if isinstance(params, dict) else None
        if isinstance(exam, dict) and isinstance(exam.get("url"), str) and exam["url"]:
            try:
                parsed = parse_exam_url(exam["url"])
            except ValueError:
                pass
            else:
                if (parsed["course_id"] == row["course_id"] and parsed["class_id"] == row["class_id"]):
                    detail["exam_page_url"] = parsed["url"]
    detail["events"] = [main._event_view(item) for item in db.list_events(task_id, limit=50, latest=True)]
    detail["activity_events"] = [main._event_view(item) for item in db.list_events(task_id, limit=50, latest=True, business=True)]
    # 逐题作答明细：老任务没有 answer_result 事件时返回空数组与零值汇总
    answers = main._task_answers(task_id)
    detail["answers"] = answers
    detail["answers_summary"] = main._answers_summary(answers, detail.get("stats") or {})
    # 明细为空时说明原因，避免「显示已完成但看不到任何作答」
    detail["answers_note"] = main._answers_note(row, answers, detail.get("stats") or {})
    detail["live"] = main._live_view(row)
    # 任务点明细（计划顺序，每项带状态与结果说明）；已结束的任务另给出未完成项
    units = unit_items((detail.get("stats") or {}).get("work"))
    detail["units"] = units
    # 执行记录（哪个任务点是何时开始、成功/失败/受阻、原因）
    detail["unit_timeline"] = main._unit_timeline(task_id)
    if detail.get("issues"):
        detail["issues"]["items"] = [item for item in units if item["status"] != "succeeded"]
    return detail


# ---------------- 控制：单个 ----------------

@router.post("/api/tasks/{task_id}/pause")
def pause_task(task_id: str):
    return main._control(main.manager.pause, task_id)


@router.post("/api/tasks/{task_id}/resume")
def resume_task(task_id: str):
    """
    继续任务

    - interrupted / stopped / failed：用原参数快照新建 pending 任务（Worker 会按平台
      状态重新发现未完成任务点），返回新任务视图，并给出 resumed_from / new_task_id
    - paused / pausing：恢复原 Worker（v2.1 行为，保持不变）
    - 其它状态：409
    """
    db = main.db
    row = db.get_task(task_id)
    if not row:
        raise HTTPException(status_code=404, detail="任务不存在")
    status = row.get("status", "")
    if status in ("interrupted", "stopped", "failed"):
        try:
            new_row = main.manager.retry_task(task_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="任务不存在")
        except ValueError as exc:
            raise ApiError(409, str(exc), code="invalid_state")
        detail = main._task_view(new_row)
        detail["retry_reused"] = bool(new_row.get("retry_reused"))
        detail["resumed_from"] = task_id
        detail["new_task_id"] = new_row["id"]
        return detail
    if status in ("paused", "pausing"):
        return main._control(main.manager.resume, task_id)
    raise ApiError(409, control_refusal("resume", status), code="invalid_state")


@router.post("/api/tasks/{task_id}/stop")
def stop_task(task_id: str):
    return main._control(main.manager.stop, task_id)


@router.post("/api/tasks/{task_id}/retry", status_code=201)
def retry_task(task_id: str):
    db = main.db
    row = db.get_task(task_id)
    if not row:
        raise HTTPException(status_code=404, detail="任务不存在")
    if not is_terminal(row["status"]):
        raise ApiError(409, f"任务还在进行中（{STATUS_LABELS.get(row['status'], row['status'])}），"
                            "不需要重新执行；想从头再来请先停止它", code="invalid_state")
    try:
        new_row = main.manager.retry_task(task_id)
        return {**main._task_view(new_row), "retry_reused": bool(new_row.get("retry_reused"))}
    except KeyError:
        raise HTTPException(status_code=404, detail="任务不存在")
    except ValueError as exc:
        raise ApiError(409, str(exc), code="invalid_state")


@router.post("/api/tasks/{task_id}/schedule")
def schedule_task(task_id: str, payload: main.ScheduleRequest):
    """设置 / 取消排队中任务的定时开始时间。"""
    try:
        return main._task_view(main.manager.schedule(task_id, payload.not_before))
    except KeyError:
        raise HTTPException(status_code=404, detail="任务不存在")
    except ValueError as exc:
        raise ApiError(409, str(exc), code="invalid_state")


@router.delete("/api/tasks/{task_id}")
def delete_task(task_id: str):
    """删除一个已结束的任务（连同事件与残留文件）。"""
    result = main.manager.delete_tasks([task_id])
    if result["deleted"]:
        return {"ok": True, "id": task_id}
    skipped = result["skipped"][0]
    if skipped["status"] is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    raise ApiError(409, skipped["reason"], code="invalid_state")


# ---------------- 控制：批量 ----------------

@router.post("/api/tasks/control")
def control_tasks(payload: main.BulkControlRequest):
    """
    批量暂停 / 继续 / 停止 / 重新执行。

    逐个下达，单个被拒绝不影响其余；响应里逐条给出结果与被拒绝的原因。
    「继续」对已结束（失败 / 中断 / 已停止）的任务等于用原参数重新执行。
    """
    task_ids = _resolve_task_ids(payload)
    try:
        return main.manager.control_many(task_ids, payload.operation)
    except ValueError as exc:
        raise ApiError(400, str(exc), code="invalid_operation")


@router.post("/api/tasks/cleanup")
def cleanup_tasks(payload: main.HistoryCleanupRequest):
    """
    清理历史（只针对已结束的任务）。preview=true 只统计不删除，供确认框展示数量。
    进行中的任务任何条件下都不会被删除。
    """
    before = payload.before or 0
    if payload.older_than_days:
        days_ago = time.time() - payload.older_than_days * 86400
        before = max(before, days_ago)
    try:
        return main.manager.cleanup_history(
            status=payload.status, account_id=payload.account_id, feature=payload.feature,
            q=payload.q, before=before, keep_latest=payload.keep_latest,
            preview=payload.preview, task_ids=payload.task_ids)
    except ValueError as exc:
        raise ApiError(400, str(exc), code="invalid_request")


@router.get("/api/tasks/{task_id}/events")
def task_events(task_id: str, after_id: int = 0, limit: int = Query(default=200, ge=1, le=1000),
                level: str = "all", event: str = "all", latest: bool = False,
                stage: str = "all", since: float = 0, until: float = 0,
                q: str = "", before_id: int = Query(default=0, ge=0)):
    """事件检索（v2.4.0 T10.8）：游标分页 + 阶段/时间窗/关键词过滤。

    after_id 用于正向读取。latest=true 时用 before_id 逐页向前翻，
    每页仍按 id 升序展示，同一时间戳下的多条记录也不会漏掉。
    """
    db = main.db
    if not db.get_task(task_id):
        raise HTTPException(status_code=404, detail="任务不存在")
    # 倒序查询时多读一条，确保恰好整页时也能判断还有没有历史。
    rows = db.list_events(task_id, after_id, limit + int(latest), level, event, latest=latest,
                          stage=stage or "all", since=since or 0, until=until or 0,
                          q=q or None, before_id=before_id)
    has_older = latest and len(rows) > limit
    if has_older:
        rows = rows[1:]
    items = [main._event_view(item) for item in rows]
    next_after_id = items[-1]["id"] if len(items) >= limit else 0
    return {"items": items, "next_after_id": next_after_id,
            "next_before_id": items[0]["id"] if has_older else 0}


def _export_stem(task_id):
    return re.sub(r"[^A-Za-z0-9_.-]", "_", task_id)[:100] or "all"


def _log_text(pages):
    for page in pages:
        lines = []
        for row in page:
            stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(row["ts"]))
            lines.append(f"{stamp} | {row['level']} | {row['stage']} | {redact(row['message'])}\n")
        yield "".join(lines)


def _log_json(pages):
    total = 0
    yield '{"items":['
    for page in pages:
        entries = (json.dumps(main._event_view(row), ensure_ascii=False, separators=(",", ":"))
                   for row in page)
        yield ("," if total else "") + ",".join(entries)
        total += len(page)
    yield '],"total":' + str(total) + '}'


@router.get("/api/tasks/{task_id}/logs")
def task_logs(task_id: str):
    if not main.db.get_task(task_id):
        raise HTTPException(status_code=404, detail="任务不存在")
    name = f"task-{_export_stem(task_id)}.log"
    pages = main.db.event_pages(task_id)
    return StreamingResponse(_log_text(pages), media_type="text/plain",
                             headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/api/events/export")
def events_export(format: str = "json", task_id: str = "",
                  since: float = 0, until: float = 0):
    """按任务和时间范围导出事件。文本和 JSON 共用相同的游标和脱敏逻辑。"""
    fmt = (format or "json").lower()
    if fmt not in ("json", "txt"):
        raise HTTPException(status_code=422, detail="format 仅支持 json 或 txt")
    pages = main.db.event_pages(task_id, since, until)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    name = f"events-{_export_stem(task_id)}-{stamp}.{fmt}"
    body = _log_json(pages) if fmt == "json" else _log_text(pages)
    return StreamingResponse(body, media_type="application/json" if fmt == "json" else "text/plain",
                             headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ---------------- 历史 ----------------

@router.get("/api/history")
def history(status: str = "", account_id: str = "", feature: str = "",
            q: str = "", since: float = 0, until: float = 0,
            limit: int = Query(default=50, ge=1, le=200),
            offset: int = Query(default=0, ge=0)):
    db = main.db
    filters = {"status": status or "succeeded,failed,stopped,interrupted", "account_id": account_id, "feature": feature,
               "q": q, "since": since or None, "until": until or None}
    rows = db.list_tasks(filters, limit, offset)
    precomputed = main._unfinished_units_batch(rows)
    batch = main._batch_info(rows)
    return {"total": db.count_tasks(filters),
            "items": [main._task_view(row, precomputed, batch) for row in rows]}


@router.get("/api/completed")
def completed_tasks(feature: str = "", account_id: str = "", q: str = "",
                    status: str = "", since: float = 0, until: float = 0,
                    limit: int = Query(default=30, ge=1, le=100),
                    offset: int = Query(default=0, ge=0)):
    """
    已结束任务的完整视图（「已结束」页签数据源）

    与 /api/history 的区别：这里逐条补充逐题汇总、耗时、结果说明与考试信息，
    批量读取逐题明细和任务计划，包含未成功的终态任务。

    status 支持按终态过滤（succeeded/failed/stopped/interrupted，可逗号分隔）；
    为空时返回全部终态。分页语义在过滤后依然成立——前端不再需要先取 200 条
    再本地筛选（旧实现会导致「筛选时不能翻页」且丢失逐题汇总）。
    """
    db = main.db
    terminal = "succeeded,failed,stopped,interrupted"
    filters = {"status": status or terminal,
               "account_id": account_id, "feature": feature, "q": q,
               "since": since or None, "until": until or None}
    rows = db.list_tasks(filters, limit, offset)
    # T5：逐题明细一次批量预取（每任务最近 ANSWER_EVENT_LIMIT 条），消灭逐行 _task_answers
    answer_map = db.answers_batch([row["id"] for row in rows], main.ANSWER_EVENT_LIMIT)
    batch = main._batch_info(rows)
    precomputed = main._unfinished_units_batch(rows)
    views = [main._completed_view(row, answer_map.get(row["id"]), batch, precomputed) for row in rows]
    return {"total": db.count_tasks(filters), "items": views}
