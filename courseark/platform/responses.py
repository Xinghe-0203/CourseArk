"""平台响应分类。验证、登录失效和拒绝访问必须在 HTML 解析前识别。"""
import re
import time
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

from courseark.errors import AntispiderException, LoginException, RateLimitException, RequestException


_PASSWORD = re.compile(r"""\btype\s*=\s*['"]?password\b""", re.IGNORECASE)
_PASSPORT = {"passport.chaoxing.com", "passport2.chaoxing.com"}


def retry_after_seconds(value):
    """解析 Retry-After 的秒数及 HTTP 日期。无效响应使用默认冷却。"""
    raw = str(value or "").strip()
    try:
        remaining = int(raw) if raw.isascii() and raw.isdigit() else parsedate_to_datetime(raw).timestamp() - time.time()
        if 0 < remaining < 253402214400 - time.time():
            return remaining
    except (TypeError, ValueError, OverflowError, OSError):
        pass
    return 0


def validate_response(response, *, method: int, login=False):
    code = response.status_code
    if code == 429:
        headers = getattr(response, "headers", {}) or {}
        raise RateLimitException(retry_after_seconds(headers.get("Retry-After")))
    sample = (response.text or "")[:16000].lower()
    destination = urlsplit(str(getattr(response, "url", ""))).hostname
    login_form = bool(_PASSWORD.search(sample) and ("登录" in sample or "login" in sample))
    if code == 401 or (not login and (destination in _PASSPORT or login_form)):
        raise LoginException("平台返回登录页，请在账号页重新验证登录")
    if code == 202:
        raise AntispiderException(detail="HTTP 202，平台要求人工验证")
    if code == 403:
        if "passport.chaoxing.com" in sample or "login" in sample:
            raise AntispiderException(detail="HTTP 403，平台返回登录页")
        if any(word in sample for word in ("captcha", "antispider", "人机验证", "验证码")):
            raise AntispiderException(detail="HTTP 403，平台要求人工验证")
        raise AntispiderException(detail="HTTP 403，平台拒绝访问")
    if code != 200:
        raise RequestException(response, method)
    if ("antispider" in sample or "人机验证" in sample
            or ("captcha" in sample and ("验证码" in sample or "安全验证" in sample))):
        raise AntispiderException(detail="平台要求人工验证")
    if login and login_form:
        raise LoginException("登录未完成，请在平台核对账号状态")
