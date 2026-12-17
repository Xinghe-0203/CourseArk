"""任务诊断输出脱敏。内部作业和登录会话有独立的传输协议。"""
import math
import re

_MASK = "[已隐藏]"
_KEYS = (
    r"(?:password|passwd|pwd|username|uname|phone|api[_-]?key|authorization|"
    r"(?:set-)?cookies?|(?:jsessionid|session[_-]?id|sid)|[a-z0-9_-]*token|"
    r"enc(?:[_-]?work|remaintime|lastupdatetime)?|(?:job|op|p|ut|stu|course[_-]?|"
    r"exam[_-]?|work[_-]?|attduration|videofacecapture|inf[_-]?)enc|"
    r"totalquestionnum|sign|signature|x-amz-signature)"
)
_SECRET_KEY = re.compile(_KEYS, re.IGNORECASE)
# 字段名前必须有边界。引号内部识别转义字符，避免密码中的引号截断匹配。
_FIELD = r"(?<![\w-])" + _KEYS + r"""["']?\s*[:=]\s*"""
_QUOTED = re.compile(
    "(?i)(" + _FIELD + r""")("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')"""
)
_UNQUOTED = re.compile("(?i)(" + _FIELD + r""")[^&\s"'<>]+""")
_HEADER = re.compile(r"(?im)((?<![\w-])(?:authorization|(?:set-)?cookies?)\s*[:=])[^\r\n]+")
_COOKIE_LIST = re.compile(r"""(?i)((?<![\w-])cookies?['"]?\s*[:=]\s*)[\[{].*""")
_BEARER = re.compile(r"(?i)(Bearer\s+)[a-z0-9._~+/\-=]+")
_CREDENTIAL_URL = re.compile(r"(?i)(https?://)[^/\s?#@]+@")
_PLAYBACK_PATH = re.compile(r"(?i)(/(?:multimedia/)?log/(?:[^/?\s]+/)+)[^/?\s]+(?=\?)")
_BARE_PHONE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_BARE_ID = re.compile(r"(账号|学号|工号|用户名)\s*[:：]?\s*[0-9]{6,12}(?!\d)")


def _mask_value(match):
    return match[1] + _MASK


def redact(message):
    text = str(message or "")
    text = _COOKIE_LIST.sub(_mask_value, text)
    text = _HEADER.sub(_mask_value, text)
    text = _QUOTED.sub(lambda m: m[1] + m[2][0] + _MASK + m[2][-1], text)
    text = _UNQUOTED.sub(_mask_value, text)
    text = _CREDENTIAL_URL.sub(lambda m: m[1] + _MASK + "@", text)
    text = _PLAYBACK_PATH.sub(_mask_value, text)
    text = _BARE_ID.sub(lambda m: m[1] + " " + _MASK, text)
    return _BARE_PHONE.sub(_MASK, _BEARER.sub(_mask_value, text))


def redact_data(value):
    """仅供诊断输出和对外展示，不修改内部存储和用于重试的参数。"""
    if isinstance(value, dict):
        return {key: _MASK if _SECRET_KEY.fullmatch(str(key)) else redact_data(item)
                for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [redact_data(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return redact(value) if isinstance(value, str) else value


def patch_record(record):
    record["message"] = redact(record["message"])
