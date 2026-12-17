"""动态页面入口和表单目标的共同约束。"""
from urllib.parse import urlsplit


def platform_url(value: str) -> str:
    url = str(value or "").strip()
    if url.startswith("//"):
        url = "https:" + url
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if (parts.scheme != "https" or not (host == "chaoxing.com" or host.endswith(".chaoxing.com"))
            or parts.username is not None or parts.password is not None
            or parts.port not in (None, 443) or "\\" in url or any(ch.isspace() for ch in url)):
        raise ValueError("请使用学习通（chaoxing.com）的 HTTPS 页面地址")
    return url
