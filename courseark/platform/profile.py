"""从登录响应或当前用户的个人栏识别昵称，不把登录标识当作姓名。"""
import re


def nickname(value, *, username="", uid="") -> str:
    if not isinstance(value, str):
        return ""
    text = " ".join(value.split()).strip()
    if (not text or len(text) > 64 or text in (str(username), str(uid))
            or text.lower() in {"null", "none", "undefined", "登录", "未登录", "个人中心", "个人空间"}
            or re.fullmatch(r"[+*\d\s-]+", text) or "@" in text or "://" in text):
        return ""
    return text


def login_nickname(data, **identity) -> str:
    """优先取平台昵称，再取当前用户的显示名。只认明确的账户字段。"""
    sources = [data] + [data.get(key) for key in ("user", "userInfo", "data", "msg")]
    for key in ("nickName", "nickname", "nick_name", "displayName", "name", "realName", "realname"):
        for source in sources:
            if isinstance(source, dict):
                name = nickname(source.get(key), **identity)
                if name:
                    return name
    return ""


def page_nickname(root, **identity) -> str:
    """只读个人栏节点。课程标题、教师姓名以及页面脚本均不作为昵称。"""
    if root is None:
        return ""
    for node in root.xpath(
        "//*[@id='messageName' or @id='userName' or @id='nickname' or @id='personalName'"
        " or contains(concat(' ',normalize-space(@class),' '),' personalName ')"
        " or contains(concat(' ',normalize-space(@class),' '),' personal-name ')"
        " or contains(concat(' ',normalize-space(@class),' '),' user-name ')"
        " or contains(concat(' ',normalize-space(@class),' '),' userName ')]"
        "[not(ancestor::ul[@id='courseList'])]"
    ):
        if node.tag in ("script", "style"):
            continue
        for value in (node.get("title"), node.get("value"), "".join(node.itertext())):
            name = nickname(value, **identity)
            if name:
                return name
    return ""
