"""本机请求边界。直接处理 ASGI 头部，不缓冲 SSE 或文件下载。"""

import re

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_AUTHORITY = re.compile(r"(127\.0\.0\.1|localhost|\[::1\])(?::([0-9]{1,5}))?", re.ASCII | re.IGNORECASE)
_READ_ONLY = {"GET", "HEAD", "OPTIONS"}


def _address(authority: str, scheme: str):
    match = _AUTHORITY.fullmatch(authority)
    if not match or scheme not in ("http", "https"):
        return None
    port = int(match[2]) if match[2] else (443 if scheme == "https" else 80)
    if 1 <= port <= 65535:
        return match[1].lower(), port
    return None


def accepts_request(headers: Headers, method: str, scheme: str) -> bool:
    hosts = headers.getlist("host")
    if len(hosts) != 1:
        return False
    address = _address(hosts[0], scheme)
    if not address:
        return False
    if method in _READ_ONLY:
        return True

    # 桌面端和命令行工具直接请求时没有 Origin。浏览器写操作须来自同一页面来源。
    if headers.get("sec-fetch-site") in ("cross-site", "same-site"):
        return False
    origins = headers.getlist("origin")
    if not origins:
        return True
    if len(origins) != 1:
        return False
    protocol, separator, authority = origins[0].partition("://")
    return bool(separator) and protocol.lower() == scheme and _address(authority, scheme) == address


class LocalHttp:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if not accepts_request(Headers(scope=scope), scope["method"], scope.get("scheme", "http")):
            response = JSONResponse(
                status_code=403,
                content={"detail": "仅接受本机地址和同一来源页面的操作", "code": "forbidden"},
                headers={"Cache-Control": "no-store"},
            )
            await response(scope, receive, send)
            return

        async def send_headers(message: Message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                if scope["path"].startswith("/api/"):
                    headers.setdefault("Cache-Control", "no-store")
                headers.setdefault("X-Frame-Options", "DENY")
                headers.setdefault("X-Content-Type-Options", "nosniff")
            await send(message)

        await self.app(scope, receive, send_headers)
