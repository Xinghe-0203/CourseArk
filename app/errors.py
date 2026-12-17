"""
统一错误处理

目标：任何失败都以前端可读的 JSON 返回，并带上「出了什么事、该做什么」。

- ApiError：业务代码主动抛出的错误（状态码 + 中文说明 + 可选的处置建议/附加数据）
- 全局处理器：
  * RequestValidationError（pydantic 422）→ 一句人话（"limit 不能大于 100"），原始错误另放 errors
  * HTTPException → 统一补 code；路由不存在的 404 给出实际请求的方法与路径
  * 未捕获异常 → JSON 500 + 错误引用号（写入日志），不再返回纯文本 "Internal Server Error"

兼容约束：响应顶层始终有字符串 detail（既有测试与前端都读它），既有状态码不变。
"""

import logging
import traceback
import uuid

from fastapi import FastAPI, HTTPException as FastAPIHTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from courseark.redaction import redact, redact_data

_logger = logging.getLogger("courseark.errors")

# 常见参数名的中文名：422 文案里用「每页条数 limit」而不是裸字段名
PARAM_LABELS = {
    "limit": "数量上限",
    "offset": "偏移量",
    "since": "起始时间",
    "until": "结束时间",
    "account_id": "账号",
    "task_id": "任务",
    "course_id": "课程",
    "last_event_id": "事件游标",
    "days": "天数",
    "username": "学习通账号",
    "password": "密码",
    "label": "账号备注",
    "feature": "功能类型",
    "targets": "目标任务",
    "params": "任务参数",
    "content": "内容",
    "format": "格式",
    "path": "文件路径",
    "name": "名称",
    "id": "ID",
    "not_before": "定时开始时间",
    "note": "批次备注",
    "operation": "操作类型",
    "task_ids": "任务列表",
    "older_than_days": "保留天数",
}


class ApiError(Exception):
    """业务错误：detail 给用户看，action 是可选的下一步建议，extra 附加结构化数据。"""

    def __init__(self, status_code: int, detail: str, *, code: str = "",
                 action: str = "", **extra):
        super().__init__(detail)
        self.status_code = int(status_code)
        self.detail = detail
        self.code = code or _default_code(self.status_code)
        self.action = action
        self.extra = extra

    def body(self) -> dict:
        payload = {"detail": self.detail, "code": self.code}
        if self.action:
            payload["action"] = self.action
        payload.update(self.extra)
        return payload


def _default_code(status_code: int) -> str:
    return {
        400: "bad_request", 401: "unauthorized", 403: "forbidden", 404: "not_found",
        405: "method_not_allowed", 408: "timeout", 409: "conflict", 413: "payload_too_large",
        422: "validation_error", 429: "too_many_requests", 502: "upstream_error",
        503: "unavailable", 504: "gateway_timeout",
    }.get(int(status_code), "error" if status_code >= 500 else "request_error")


def _label(location: list) -> str:
    """把 pydantic 的 loc（['body', 'targets', 0, 'account_id']）压成可读字段名"""
    parts = [str(item) for item in location if item not in ("body", "query", "path", "header")]
    if not parts:
        return "请求参数"
    name = ".".join(parts)
    leaf = parts[-1]
    label = PARAM_LABELS.get(leaf)
    if label and len(parts) == 1:
        return f"{label} {name}"
    return name


def _humanize_error(error: dict) -> str:
    """把单条 pydantic 错误翻译成一句人话；翻译不了就保留原文。"""
    label = _label(list(error.get("loc") or []))
    kind = str(error.get("type") or "")
    ctx = error.get("ctx") or {}
    message = str(error.get("msg") or "").strip()
    # pydantic 把校验器里 raise 的 ValueError 包成 "Value error, <原文>"：前缀对用户没有意义
    if message.startswith("Value error, "):
        message = message[len("Value error, "):]
    if kind == "missing":
        return f"缺少必填项 {label}"
    if kind == "json_invalid":
        return "请求内容不是合法的 JSON"
    if kind in ("less_than_equal", "less_than"):
        return f"{label} 不能大于 {ctx.get('le', ctx.get('lt', ''))}".strip()
    if kind in ("greater_than_equal", "greater_than"):
        return f"{label} 不能小于 {ctx.get('ge', ctx.get('gt', ''))}".strip()
    if kind == "string_too_short":
        return f"{label} 至少 {ctx.get('min_length', '')} 个字符".strip()
    if kind == "string_too_long":
        return f"{label} 最多 {ctx.get('max_length', '')} 个字符".strip()
    if kind in ("int_parsing", "int_type", "float_parsing", "float_type"):
        return f"{label} 必须是数字"
    if kind == "bool_parsing":
        return f"{label} 必须是 true 或 false"
    if kind == "list_type":
        return f"{label} 必须是列表"
    if kind == "dict_type":
        return f"{label} 必须是对象"
    # value_error：模型里的自定义校验，文案本身已是中文
    return f"{label}：{message}" if label not in message else message


def validation_detail(errors: list) -> str:
    parts = []
    for error in errors:
        text = _humanize_error(error)
        if text and text not in parts:
            parts.append(text)
    return ("参数校验失败：" + "；".join(parts)) if parts else "参数校验失败"


def _clean_errors(errors: list) -> list:
    """原始错误去掉 ctx 里的对象，保证可以 JSON 序列化"""
    clean = []
    for error in errors:
        item = {"loc": [str(part) for part in error.get("loc", [])],
                "msg": error.get("msg", ""), "type": error.get("type", "")}
        ctx = error.get("ctx")
        if isinstance(ctx, dict):
            item["ctx"] = {key: str(value) for key, value in ctx.items()}
        clean.append(item)
    return clean


def validation_response(status_code: int, exc_errors: list) -> JSONResponse:
    """请求体不在路由参数里（例如手工 await request.json() 后再构造模型）时，
    pydantic 抛出的 ValidationError 不会经过 RequestValidationError 处理器；
    用它转成与 422 处理器同构的响应。"""
    return JSONResponse(
        status_code=status_code,
        content={"detail": validation_detail(exc_errors),
                 "code": "validation_error", "errors": _clean_errors(exc_errors)},
    )


def install(app: FastAPI) -> None:
    """把全局异常处理器挂到应用上（在路由注册之前调用即可）。"""

    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError):
        return JSONResponse(status_code=exc.status_code, content=redact_data(exc.body()))

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError):
        return validation_response(422, exc.errors())

    # 两个键都要注册：FastAPI 自带的 HTTPException 处理器按键精确匹配，
    # 只注册基类的话路由里 raise 的 HTTPException 仍走默认处理器（没有 code）；
    # 而路由不存在 / 405 由 Starlette 抛的是基类。
    @app.exception_handler(FastAPIHTTPException)
    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException):
        detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
        if exc.status_code == 404 and detail == "Not Found":
            # 路由本身不存在：告诉用户实际请求的是什么，避免只看到 "Not Found"
            detail = f"接口不存在：{request.method} {request.url.path}"
        elif exc.status_code == 405 and detail == "Method Not Allowed":
            detail = f"接口不支持 {request.method} 方法：{request.url.path}"
        return JSONResponse(status_code=exc.status_code,
                            content={"detail": redact(detail), "code": _default_code(exc.status_code)},
                            headers=getattr(exc, "headers", None))

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        # 未预料的异常：对外只给引用号，完整堆栈进日志，避免把本机路径等细节暴露给页面
        reference = uuid.uuid4().hex[:12]
        _logger.error("未处理的异常 [%s] %s %s\n%s", reference, request.method,
                      redact(request.url.path), redact(traceback.format_exc()))
        return JSONResponse(
            status_code=500,
            content={
                "detail": f"服务处理该请求时出现内部错误（引用号 {reference}）",
                "code": "internal_error",
                "action": "请重试；若持续出现，请到「设置 → 环境自检」查看日志与运行环境",
                "error_id": reference,
            },
        )
