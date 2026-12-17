"""Worker 输出解码及事件到任务状态的纯函数映射。每条输出流都有自己的栈缓冲。"""

import json
import re
import time
from dataclasses import dataclass, field

from courseark.protocol import decode_object
from courseark.redaction import redact, redact_data

from .task_model import TERMINAL_STATES
from .work_progress import reduce_progress, specific_failure

_STAGE_STATUS = {
    "login_started": "logging_in",
    "login_succeeded": "loading_courses",
    "courses_loaded": "loading_courses",
    "course_started": "running",
    "stage_changed": "running",
}
_FINAL_STATUS = {
    "task_succeeded": "succeeded",
    "task_failed": "failed",
    "login_failed": "failed",
    "task_stopped": "stopped",
}
_WORK = {"work_plan", "work_started", "work_progress", "work_result"}
_STATISTICS = _WORK | {"task_progress", "exam_stats", "chapter_started", "media_progress"}
_TRACE_HEADER = "Traceback (most recent call last):"
_TOKEN = re.compile(r"[\w.-]{1,80}")
_PRIVATE = {"session_result", "catalog_result", "sync_result"}


def _token(value, default=""):
    return value if isinstance(value, str) and _TOKEN.fullmatch(value) else default


@dataclass(frozen=True, slots=True)
class WorkerEvent:
    name: str
    message: str
    level: str = "info"
    stage: str = ""
    payload: dict = field(default_factory=dict)

    @classmethod
    def parse(cls, task_id, text):
        data = decode_object(text)
        if not isinstance(data, dict):
            return cls("log", redact(text)[:2000], stage="raw")
        if data.get("task_id") and data["task_id"] != task_id:
            return cls("log", "忽略来自其它任务的事件", "warning", "monitor")
        name = _token(data.get("event"), "log")
        if name in _PRIVATE:
            return cls("log", "已忽略非任务作业的内部结果", "warning", "monitor")
        payload = data.get("payload") or {}
        if not isinstance(payload, dict):
            payload = {"value": payload}
        try:
            return cls(name, redact(data.get("message")), _token(data.get("level"), "info"),
                       _token(data.get("stage")), redact_data(payload))
        except RecursionError:
            return cls("log", "已忽略嵌套过深的事件", "warning", "monitor")


@dataclass(slots=True)
class WorkerOutput:
    frames: list[str] | None = None
    started: float = 0.0

    def feed(self, task_id: str, line: str):
        text = line.strip()
        if not text:
            return
        header = text.startswith(_TRACE_HEADER)
        if self.frames is not None:
            if header or text.startswith("{"):
                yield from self.flush()
            else:
                self.frames.append(redact(text)[:4000])
                if len(self.frames) >= 50:
                    yield from self.flush()
                    self.frames, self.started = [], time.monotonic()
                elif time.monotonic() - self.started >= 2:
                    yield from self.flush()
                return
        if header:
            self.frames, self.started = [redact(text)[:4000]], time.monotonic()
            return
        yield WorkerEvent.parse(task_id, text)

    def flush(self):
        frames, self.frames = self.frames, None
        if frames:
            yield WorkerEvent("log", "\n".join(frames)[:4000], "error", "raw",
                              {"traceback": True, "lines": len(frames)})


def _statistics(row):
    try:
        stats = json.loads(row.get("stats_json") or "{}")
    except (ValueError, TypeError, RecursionError):
        return {}
    return stats if isinstance(stats, dict) else {}


def _count(value):
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


def _merge_stats(stats, name, payload):
    if name in _WORK:
        stats["work"] = reduce_progress(stats.get("work"), name, payload)
    elif name == "task_progress":
        stats.update(payload)
    elif name == "exam_stats":
        for key in ("cache_hits", "tiku_hits", "llm_calls", "random_answers"):
            if key in payload:
                stats[key] = max(_count(stats.get(key)), _count(payload[key]))
        for key in ("submit_ok", "submit_fail", "questions"):
            if key in payload:
                stats[key] = _count(stats.get(key)) + _count(payload[key])
    elif name == "chapter_started":
        stats["activity"] = {"kind": "chapter", "name": payload.get("chapter", ""),
                             "current": payload.get("current"), "total": payload.get("total")}
    elif name == "media_progress":
        stats["progress"] = payload
    elif isinstance(payload.get("stats"), dict):
        stats.update(payload["stats"])


def task_changes(row: dict, event: WorkerEvent, now: float) -> dict:
    """计算单次 UPDATE 所有字段。晚到的日志或重复终态事件不会回退进度。"""
    status = row.get("status")
    name, payload = event.name, event.payload
    if status in TERMINAL_STATES or name in ("worker_exit", "log"):
        return {}
    fields = {}
    if event.stage not in ("", "log", "raw", "monitor", row.get("stage")):
        fields["stage"] = event.stage
    if name in _STATISTICS or name in _FINAL_STATUS:
        stats = _statistics(row)
        _merge_stats(stats, name, payload)
        fields["stats_json"] = json.dumps(stats, ensure_ascii=False)
    if name in _FINAL_STATUS:
        error = ""
        if name == "task_failed":
            cause = str(payload.get("message") or event.message or "任务执行失败")
            error = specific_failure(cause, stats.get("work"))
        elif name == "login_failed":
            error = payload.get("message") or event.message or "学习通登录失败"
        fields.update(status=_FINAL_STATUS[name], error=redact(error), finished_at=now)
    elif name in _STAGE_STATUS and status in ("starting", "logging_in", "loading_courses", "pending"):
        fields["status"] = _STAGE_STATUS[name]
    elif name == "paused" and status in ("running", "pausing", "logging_in", "loading_courses", "starting"):
        fields["status"] = "paused"
    elif name == "resumed" and status in ("paused", "pausing"):
        fields["status"] = "running"
    elif name == "stop_requested":
        fields["status"] = "stopping"
    return {key: value for key, value in fields.items() if row.get(key) != value}
