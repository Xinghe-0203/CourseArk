"""平台 HTTP 会话、请求间隔和有限的只读重试。外部服务使用独立会话。"""

import binascii
import random
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from urllib.parse import urlsplit

import pyDes
import requests
from courseark import runtime
from courseark.context import current
from courseark.runtime import logger
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from courseark.errors import AntispiderException, RateLimitException, RequestException, humanize_error
from courseark.paths import get_user_data_path
from .cooldown import Cooldown, STATE_FILE
from .responses import validate_response

# 同一个会话保持相同的 User-Agent。
USER_AGENT_POOL = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.6778.86 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.6723.117 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.6613.120 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.6778.86 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:132.0) Gecko/20100101 Firefox/132.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:133.0) Gecko/20100101 Firefox/133.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.6778.86 Safari/537.36 Edg/131.0.0.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.6723.117 Safari/537.36 Edg/130.0.0.0",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.6778.86 Safari/537.36",
]

DEFAULT_USER_AGENT = USER_AGENT_POOL[0]

# 由上层按一次完整的读取操作控制重试，不能在 HTTP 层再叠加重试/冷却。
_single_attempt = ContextVar('single_attempt', default=False)


@contextmanager
def single_attempt_reads():
    token = _single_attempt.set(True)
    try:
        yield
    finally:
        _single_attempt.reset(token)

# 请求延迟配置
REQUEST_DELAY_BASE = 1.0  # 基础请求延迟
REQUEST_DELAY_JITTER = 0.5  # 延迟抖动范围


class RequestClient:
    """每个执行作用域一个客户端。HTTP 连接池不执行任何隐式重试。"""

    def __init__(self):
        self._session = requests.Session()
        self._external_session = requests.Session()

        # 配置参数
        self._glo_headers: dict = {}
        self._glo_timeout: int = 10
        self._max_retries = 0
        self._retry_delay = 0.0
        self._if_delay: bool = True
        self._time_delay: float = REQUEST_DELAY_BASE
        self._delay_jitter: float = REQUEST_DELAY_JITTER
        self._rotate_ua: bool = True

        # 共享状态（线程锁保护）
        self._last_request_time: float = 0.0
        self._lock = threading.Lock()
        # requests.Session 不保证线程安全，实际网络操作串行化
        self._session_lock = threading.Lock()

        # UA 在整个进程生命周期内固定：Cookie 是登录时那个 UA 签发的，
        # 若每个请求都换 UA，就等于告诉平台「同一 Cookie 从几十种浏览器发请求」。
        # 实测这是 202 反爬的主要诱因之一（大请求量的课程最先撞上）。
        self._ua_index = random.randint(0, len(USER_AGENT_POOL) - 1)
        self._fixed_ua: str = USER_AGENT_POOL[self._ua_index]
        self._cooldown = Cooldown(get_user_data_path(STATE_FILE))

    def init_from_config(self, config: dict):
        """
        从配置字典初始化会话

        Args:
            config: 全局配置字典
        """
        advanced = config.get("advanced", {})
        self._glo_timeout = 10
        self._if_delay = True
        self._time_delay = max(0.0, float(advanced.get("request_delay", REQUEST_DELAY_BASE)))
        self._delay_jitter = max(0.0, float(advanced.get("request_delay_jitter", REQUEST_DELAY_JITTER)))
        self._rotate_ua = advanced.get("rotate_ua", True)

        self._max_retries = min(10, max(0, int(advanced.get("max_retries", 3))))
        self._retry_delay = max(0.0, float(advanced.get("retry_delay", 0.5)))
        # urllib3 的连接错误可能绕过 allowed_methods。显式禁用底层重放。
        self._session.max_redirects = 8
        for prefix in ("https://", "http://"):
            self._session.mount(prefix, HTTPAdapter(max_retries=Retry(total=0, read=False)))

        # 设置默认headers：UA 在本进程内固定（见 __init__ 的说明）。
        # rotate_ua 只决定「跨进程」是否可能不同，不影响同一会话内的一致性。
        ua = self._fixed_ua if self._rotate_ua else DEFAULT_USER_AGENT
        self._glo_headers = {
            "User-Agent": ua,
        }
        self._session.headers.clear()
        self._session.headers.update(self._glo_headers)
        self._external_session.headers.clear()
        self._external_session.headers.update({"User-Agent": ua})

    @property
    def session(self) -> requests.Session:
        """获取底层 requests.Session"""
        return self._session

    @property
    def external_session(self) -> requests.Session:
        """获取不含超星Cookie的外部API Session"""
        return self._external_session

    @property
    def lock(self) -> threading.Lock:
        """获取线程锁（供外部模块如视频刷取使用）"""
        return self._lock

    @property
    def antispider_until(self) -> float:
        """当前反爬冷却截止时间（epoch 秒，跨进程共享）。"""
        return self._cooldown.read().until

    @property
    def timeout(self) -> int:
        """获取请求超时时间"""
        return self._glo_timeout

    def _get_random_ua(self) -> str:
        return self._fixed_ua

    def _throttle(self):
        """
        请求节流：确保请求间隔，带随机抖动（线程安全）

        如果在反爬虫冷却期内，等待冷却结束（带随机抖动防雪崩）
        """
        while True:
            # 暂停/停止只在请求之间的安全边界生效，不打断进行中的网络请求
            runtime.checkpoint()
            with self._lock:
                now = time.time()
                state = self._cooldown.read()
                until = state.until
                if now < state.rate_until:
                    raise RateLimitException(state.rate_until - now)
                if state.needs_verification and (_single_attempt.get() or now < until):
                    raise AntispiderException(detail="需要人工验证")
                if now < until:
                    if _single_attempt.get():
                        raise AntispiderException(detail="平台冷却仍在进行，请稍后再试")
                    remaining = until - now
                    extra = random.uniform(1, 10)
                    wait = remaining + extra
                    logger.warning(f"反爬虫冷却中，等待 {remaining:.0f}+{extra:.0f} 秒")
                else:
                    monotonic_now = time.monotonic()
                    min_gap = self._time_delay if self._if_delay else 0
                    gap = min_gap + random.uniform(0, self._delay_jitter)
                    wait = max(0.0, self._last_request_time + gap - monotonic_now)
                    if wait <= 0:
                        # 预留本次请求时间槽，其他线程醒来后会重新计算
                        self._last_request_time = monotonic_now
                        return
            runtime.sleep(wait)

    @property
    def needs_manual_verification(self) -> bool:
        return self._cooldown.read().needs_verification

    @property
    def antispider_streak(self) -> int:
        return self._cooldown.read().streak

    def _note_antispider(self):
        state = self._cooldown.refused()
        if state.needs_verification:
            logger.error(f"连续 {state.streak} 次访问受限，请在平台完成验证后再试")
        else:
            end = time.strftime("%H:%M:%S", time.localtime(state.until))
            logger.warning(f"平台限制访问，冷却至 {end}")

    def _inject_ua(self, headers: dict) -> dict:
        """补上本进程固定的 User-Agent（已有 UA 不覆盖）"""
        headers = dict(headers) if headers else {}
        if not self._rotate_ua:
            return headers
        if "User-Agent" not in headers:
            headers["User-Agent"] = self._fixed_ua
        return headers

    def _handle_response(self, response, url: str, if_full_back: bool, method: int = 0,
                         *, started_at=None):
        try:
            validate_response(response, method=method, login=if_full_back and method == 1)
        except RateLimitException as exc:
            state = self._cooldown.rate_limited(exc.retry_after)
            remaining = max(1, int(state.rate_until - time.time() + 0.999))
            logger.warning(f"HTTP 429，平台限制请求频率，已暂停访问约 {remaining} 秒")
            raise
        except AntispiderException as exc:
            if "登录" not in exc.detail:
                self._note_antispider()
            raise
        self._cooldown.succeeded(time.time() if started_at is None else started_at)
        return response if if_full_back else response.text

    def _request(self, method, url, headers, full, data=None, *, timeout=None):
        writing = method == "POST"
        retries = 0 if writing or _single_attempt.get() else self._max_retries
        kwargs = {"url": url, "headers": self._inject_ua(headers or self._glo_headers),
                  "timeout": self._glo_timeout if timeout is None else timeout}
        if writing:
            # 307/308 重定向会再次发送表单，提交结果不明确时不能自动重放。
            kwargs.update(data=data, allow_redirects=False)
        host = urlsplit(url).hostname or "平台"
        for attempt in range(retries + 1):
            try:
                with self._session_lock:
                    self._throttle()
                    runtime.checkpoint()
                    logger.debug(f"{method} {host}")
                    request = self._session.post if writing else self._session.get
                    started_at = time.time()
                    response = request(**kwargs)
                    return self._handle_response(response, url, full, method=int(writing), started_at=started_at)
            except RequestException as exc:
                status = getattr(exc.response, "status_code", None)
                if status not in (408, 500, 502, 503, 504) or attempt >= retries:
                    raise
                reason = f"HTTP {status}"
            except (requests.ConnectionError, requests.Timeout) as exc:
                reason = humanize_error(exc)
                if (attempt >= retries or isinstance(exc, requests.exceptions.SSLError)
                        or "DNS" in reason and attempt >= 1):
                    logger.warning(f"{method} {host} 失败，{reason}")
                    raise
            delay = min(self._retry_delay * 2 ** attempt, 300)
            logger.warning(f"{method} {host} 读取失败，{reason}，{delay:g} 秒后重试（{attempt + 1}/{retries}）")
            runtime.sleep(delay)

    def get(self, url: str, headers: dict = None, if_full_back: bool = False, *, timeout=None):
        return self._request("GET", url, headers, if_full_back, timeout=timeout)

    def post(self, url: str, headers: dict = None, data=None, if_full_back: bool = False):
        return self._request("POST", url, headers, if_full_back, data)


def get_client() -> RequestClient:
    """同一执行作用域共享一个平台会话，与外部模型会话分别关闭。"""
    scope = current()
    with scope.client_lock:
        if scope.client is None:
            client = RequestClient()
            scope.resources.callback(client.session.close)
            scope.resources.callback(client.external_session.close)
            client.init_from_config(scope.settings)
            scope.client = client
        return scope.client


def get_session() -> requests.Session:
    return get_client().session


def get_external_session() -> requests.Session:
    return get_client().external_session


def get(url: str, headers: dict = None, if_full_back: bool = False, *, timeout=None):
    return get_client().get(url, headers, if_full_back, timeout=timeout)


def post(url: str, headers: dict = None, data=None, if_full_back: bool = False):
    return get_client().post(url, headers, data, if_full_back)


def encrypt_des(msg: str, key: str) -> bytes:
    """
    DES加密（用于超星登录密码加密）

    Args:
        msg: 明文
        key: 密钥

    Returns:
        bytes: 加密后的十六进制字节串
    """
    des_obj = pyDes.des(key, key, pad=None, padmode=pyDes.PAD_PKCS5)
    secret_bytes = des_obj.encrypt(msg, padmode=pyDes.PAD_PKCS5)
    return binascii.b2a_hex(secret_bytes)


def xpath_first(element, path):
    """
    XPath便捷函数：获取第一个匹配结果

    Args:
        element: lxml元素
        path: XPath表达式

    Returns:
        匹配结果，无匹配返回空字符串
    """
    from lxml.etree import _ElementUnicodeResult

    if element is None:
        return ""
    if isinstance(element, (str, int, bool)):
        return element
    res = element.xpath(path)
    if isinstance(res, bool):
        return res
    if isinstance(res, _ElementUnicodeResult):
        return res
    if isinstance(res, list):
        return res[0] if res else ""
    return ""
