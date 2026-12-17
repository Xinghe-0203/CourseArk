"""系统级路由：健康检查、内部关机、SSE 事件流。"""

import asyncio
import hmac
import os
import queue
import time

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from .. import __version__, paths
from ..database import SCHEMA_VERSION
from .. import main

router = APIRouter()


@router.get("/api/health")
def health(request: Request):
    started_at = getattr(request.app.state, "started_at", None) or time.time()
    return {
        "ok": True,
        # 版本与运行时长：界面「关于 / 环境自检」展示，排查问题时先确认跑的是哪一版
        "version": __version__,
        "uptime_seconds": int(max(0, time.time() - started_at)),
        "data_dir": paths.DATA_DIR,
        "source_cli_dir": paths.SOURCE_CLI_DIR,
        "source_cli_writable": False,
        "schema_version": SCHEMA_VERSION,
        "worker_runner": os.path.exists(paths.WORKER_RUNNER),
        "scheduler": main.manager.snapshot(),
        "sse_subscribers": main.hub.subscriber_count(),
        "time": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime()),
    }


@router.get("/api/system/diagnostics")
def system_diagnostics():
    """环境自检：运行环境、AI 配置、账号、平台风控、调度与存储的逐项结论与建议。
    只读本地状态，不访问学习通。"""
    from .. import diagnostics
    return diagnostics.run()


@router.post("/api/internal/shutdown", status_code=202, include_in_schema=False)
def request_shutdown(request: Request):
    expected = os.environ.get("AUTOCXWEBUI_SHUTDOWN_TOKEN", "")
    if not expected:
        raise HTTPException(status_code=404, detail="Not found")
    supplied = request.headers.get("X-AutoCx-Shutdown-Token", "")
    if not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=403, detail="无权关闭本机服务")
    server = getattr(request.app.state, "uvicorn_server", None)
    if server is None:
        raise HTTPException(status_code=503, detail="服务尚未就绪")
    server.should_exit = True
    cancel = getattr(request.app.state, "cancel_startup", None)
    if cancel is not None:
        cancel.set()
    main.manager.request_shutdown()
    return {"ok": True}


@router.get("/api/events/stream")
async def stream(request: Request, last_event_id: int = Query(default=0, ge=0),
                 tail: int = 0):
    header = request.headers.get("last-event-id")
    if header is not None:
        try:
            last_event_id = int(header)
            if last_event_id < 0:
                raise ValueError
        except ValueError:
            raise HTTPException(status_code=400, detail="无效的事件游标")
    if tail < 0 or tail > 2000:
        raise HTTPException(status_code=400, detail="初次回放条数应在 0 到 2000 之间")
    if last_event_id > 2 ** 63 - 1:
        raise HTTPException(status_code=400, detail="无效的事件游标")
    state = getattr(getattr(request, "app", None), "state", None)
    server = getattr(state, "uvicorn_server", None)
    hub = main.hub
    subscriber = hub.subscribe()

    async def generator():
        cursor = last_event_id
        heartbeat = time.monotonic()

        async def ordered(record):
            nonlocal cursor
            event_id = record.get("id", 0)
            if event_id and event_id <= cursor:
                return
            if event_id > cursor + 1:
                # 提交与推送可能乱序；数据库是持久事件顺序的唯一依据。
                while cursor < event_id:
                    missing = main.db.events_after(cursor, limit=500)
                    missing = [row for row in missing if row["id"] <= event_id]
                    if not missing:
                        break
                    for row in missing:
                        cursor = row["id"]
                        yield main._sse(main._event_view(row))
                if event_id <= cursor:
                    return
            cursor = max(cursor, event_id)
            yield main._sse(record)

        try:
            # 初次打开页面仅回放最近一段。断线重连的显式游标优先，始终完整续传。
            if not cursor and tail:
                cursor = main.db.cursor_before_latest(tail)
            while not getattr(server, "should_exit", False):
                rows = main.db.events_after(cursor, limit=500)
                if not rows:
                    break
                for row in rows:
                    cursor = row["id"]
                    yield main._sse(main._event_view(row))
                await asyncio.sleep(0)
            # 同步服务等内存事件保留兼容；数据库事件已经发送过则跳过。
            if getattr(server, "should_exit", False):
                return
            backlog = hub.replay_since(cursor, limit=2000)
            for record in backlog:
                async for chunk in ordered(record):
                    yield chunk
            while not getattr(server, "should_exit", False):
                if await request.is_disconnected():
                    break
                try:
                    record = subscriber.get_nowait()
                except queue.Empty:
                    await asyncio.sleep(0.5)
                    if time.monotonic() - heartbeat >= 15:
                        yield ": keep-alive\n\n"
                        heartbeat = time.monotonic()
                    continue
                async for chunk in ordered(record):
                    yield chunk
        finally:
            hub.unsubscribe(subscriber)

    return StreamingResponse(generator(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})
