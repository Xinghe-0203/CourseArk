"""
AutoChaoxingCLI - 自定义异常类

定义项目中使用的所有自定义异常。
"""


class LoginException(Exception):
    """登录异常 - 登录失败时抛出"""

    def __init__(self, msg: str):
        self.msg = msg

    def __str__(self):
        return self.msg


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
            return self.response
        url = getattr(self.response, 'url', 'unknown')
        status = getattr(self.response, 'status_code', 'unknown')
        method_name = ['GET', 'POST'][self.method] if self.method in (0, 1) else 'UNKNOWN'
        return f"Url: {url}\nMethod: {method_name}\nStatus: {status}"


class AntispiderException(Exception):
    """反爬虫检测异常 - 服务器返回反爬虫验证页面时抛出"""

    def __init__(self, url: str = "", detail: str = "触发反爬虫验证"):
        self.url = url
        self.detail = detail

    def __str__(self):
        return f"反爬虫检测: {self.detail} (URL: {self.url})"


# 网络类错误的识别：UI 与日志只说人话，不再把 urllib3 堆栈当任务原因
_NETWORK_MARKERS = (
    'getaddrinfo failed', 'failed to resolve', 'name resolution',
    'name or service not known', 'max retries exceeded',
    'connection refused', 'connection reset', 'connection aborted',
    'connect timeout', 'read timeout', 'timed out', 'proxy error', 'proxyerror',
    'ssleoferror', 'unexpected_eof_while_reading', 'eof occurred in violation of protocol',
    '网络连接失败', '网络错误', '无法解析学习通', '无法连接学习通',
)
_DNS_MARKERS = (
    'getaddrinfo failed', 'failed to resolve', 'name resolution',
    'name or service not known', 'errno 11001', 'errno 11002', 'dns',
)


def is_network_error(error) -> bool:
    text = str(error or '').lower()
    return any(marker in text for marker in _NETWORK_MARKERS)


def is_dns_error(error) -> bool:
    text = str(error or '').lower()
    return any(marker in text for marker in _DNS_MARKERS)


def network_error_message(error) -> str:
    if is_dns_error(error):
        return ("网络连接失败：无法解析学习通域名（DNS 失败）。"
                "请检查网络、DNS 或代理设置，恢复后重新执行")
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
