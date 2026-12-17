"""
自定义异常类

定义项目中使用的所有自定义异常。
"""


from .redaction import redact


class LoginException(Exception):
    """登录异常 - 登录失败时抛出"""

    def __init__(self, msg: str):
        self.msg = msg

    def __str__(self):
        return redact(self.msg)


class RequestException(Exception):
    """网络请求异常 - HTTP请求失败时抛出"""

    def __init__(self, response, method: int = 0):
        self.response = response
        self.method = method  # 0=GET, 1=POST
        if isinstance(response, str):
            self.text = response
        else:
            self.text = response.text if hasattr(response, 'text') else str(response)

    def __str__(self):
        if isinstance(self.response, str):
            return redact(self.response)
        url = getattr(self.response, 'url', 'unknown')
        status = getattr(self.response, 'status_code', 'unknown')
        method_name = ['GET', 'POST'][self.method] if self.method in (0, 1) else 'UNKNOWN'
        return f"Url: {redact(url)}\nMethod: {method_name}\nStatus: {status}"


class PageUnavailable(RequestException):
    """平台给出了具体不可用状态。继续读取同一页面没有意义。"""


class AntispiderException(Exception):
    """反爬虫检测异常 - 服务器返回反爬虫验证页面时抛出"""

    def __init__(self, url: str = "", detail: str = "触发反爬虫验证"):
        self.url = url
        self.detail = detail

    def __str__(self):
        return redact(f"反爬虫检测: {self.detail} (URL: {self.url})")


class RateLimitException(AntispiderException):
    """平台限流应停止继续请求，有明确的等待时间时供所有任务共享。"""

    def __init__(self, retry_after=0):
        super().__init__(detail="HTTP 429，平台限制请求频率，请稍后再试")
        self.retry_after = retry_after


# 网络类错误的识别：UI 与日志只说人话，不再把 urllib3 堆栈当任务原因
_NETWORK_MARKERS = (
    'getaddrinfo failed', 'failed to resolve', 'name resolution',
    'name or service not known', 'max retries exceeded',
    'connection refused', 'connection reset', 'connection aborted',
    'connect timeout', 'read timeout', 'timed out', 'proxy error', 'proxyerror',
    'ssleoferror', 'unexpected_eof_while_reading', 'eof occurred in violation of protocol',
    'connectionreseterror', 'winerror 10054', '远程主机强迫关闭', 'sslerror',
    '网络连接失败', '网络错误', '无法解析学习通', '无法连接学习通',
)
_DNS_MARKERS = (
    'getaddrinfo failed', 'failed to resolve', 'name resolution',
    'name or service not known', 'errno 11001', 'errno 11002', 'dns',
)


def is_network_error(error) -> bool:
    from requests.exceptions import ConnectionError as HTTPConnectionError, Timeout

    if isinstance(error, (TimeoutError, ConnectionError, HTTPConnectionError, Timeout, NetworkException)):
        return True
    text = str(error or '').lower()
    return any(marker in text for marker in _NETWORK_MARKERS)


def is_dns_error(error) -> bool:
    text = str(error or '').lower()
    return any(marker in text for marker in _DNS_MARKERS)


def network_error_message(error) -> str:
    if is_dns_error(error):
        return ("网络连接失败：无法解析学习通域名（DNS 失败）。"
                "请检查网络、DNS 或代理设置，恢复后重新执行")
    text = str(error).lower()
    if "ssl" in text or "tls" in text:
        return "网络连接失败：TLS 安全连接中断，请检查网络、系统时间和代理设置"
    if any(marker in text for marker in ("reset", "10054", "远程主机强迫关闭")):
        return "网络连接失败：远程主机重置了连接，请检查网络或代理，稍后重试"
    if "timeout" in text or "timed out" in text or isinstance(error, TimeoutError):
        return "网络连接失败：请求超时，请检查网络，稍后重试"
    return "网络连接失败：无法连接学习通服务器。请检查网络或代理设置，恢复后重新执行"


class NetworkException(Exception):
    """网络中断导致无法继续：保留已完成部分，停止把剩余任务点逐个记成失败。"""

    def __init__(self, detail: str = "网络连接失败"):
        self.detail = detail

    def __str__(self):
        return self.detail


class QuizStopped(Exception):
    """本轮测验无法继续。只携带可展示的原因，不包含原始请求。"""

    def __init__(self, reason: str, name: str, retried: bool, remaining: int):
        self.info = dict(reason=reason, name=name, retried=retried, remaining=remaining)
        detail = reason + ("（已重试一次）" if retried else "")
        super().__init__(f"{detail}。测验「{name}」未完成，后续 {remaining} 个测验未开始"
                         if remaining else f"{detail}。测验「{name}」未完成")

def humanize_error(exc) -> str:
    """对外错误不附请求地址、查询参数和 HTTP 库堆栈。"""
    if isinstance(exc, NetworkException):
        return redact(str(exc))
    if isinstance(exc, RateLimitException):
        return exc.detail
    if isinstance(exc, AntispiderException):
        if "登录" in exc.detail:
            return "登录已失效，请在账号页重新验证登录"
        if "403" in exc.detail and "验证" not in exc.detail:
            return "HTTP 403，平台拒绝访问，请在学习通核对课程权限和登录状态"
        return "平台要求安全验证，请在学习通完成验证后再操作"
    code = getattr(getattr(exc, "response", None), "status_code", None)
    if code:
        return f"平台请求失败（HTTP {code}），请检查登录状态和课程权限"
    if is_network_error(exc):
        return network_error_message(exc)
    return redact(str(exc or "").strip()) or type(exc).__name__
