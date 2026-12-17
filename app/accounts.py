"""
账号存储（data/accounts.json）

- 明文保存手机号与密码（用户明确的个人本地场景）
- 原子写入：临时文件 + os.replace，避免中途崩溃损坏文件
- 每次成功写入前，把当前完好的文件留作备份（accounts.json.bak）
- **损坏保护**：账号文件解析失败时绝不把它当成「没有账号」再写回——那会直接
  抹掉全部账号。此时读取返回空并记录问题，写入一律拒绝（AccountsFileError），
  直到用户从备份恢复（见 recover_from_backup / storage_status）
- 对 API 输出时移除密码字段，只返回 has_password
- 删除账号不会删除历史任务、课程快照或题库内容
"""

import json
import os
import re
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from courseark.platform.profile import nickname
from courseark.storage import atomic_write, write_json

from . import paths

DEFAULT_LABEL_PREFIX = "账号"
_lock = threading.RLock()

# 最近一次读取账号文件发现的问题；空串表示文件正常。所有读写都在 _lock 内更新它。
_problem = ""


class AccountsFileError(RuntimeError):
    """账号文件无法安全读写。写入路径抛出它以保护数据；读取路径只登记问题。"""


def backup_file() -> str:
    return paths.ACCOUNTS_FILE + ".bak"


def _load(path: str):
    """读取并校验一个账号文件：完好返回 {"accounts": [...]}，否则返回 None。"""
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if isinstance(data, list):  # 兼容裸数组形式
        data = {"accounts": data}
    if not isinstance(data, dict):
        return None
    items = data.get("accounts")
    if not isinstance(items, list):
        return None
    # 单条账号不是对象时丢弃该条，其余照常可用
    data["accounts"] = [item for item in items if isinstance(item, dict)]
    return data


def _read_raw(strict: bool = False) -> dict:
    """
    读取账号文件。

    strict=False（读取路径）：文件损坏时返回空结构并登记问题，页面仍可打开；
    strict=True（写入路径）：文件损坏时抛 AccountsFileError，宁可不写也不覆盖。
    """
    global _problem
    path = paths.ACCOUNTS_FILE
    if not os.path.exists(path):
        _problem = ""
        return {"accounts": []}
    data = _load(path)
    if data is not None:
        _problem = ""
        return data
    try:
        with open(path, "r", encoding="utf-8") as f:
            json.load(f)
        reason = "文件结构不对（缺少 accounts 列表）"
    except OSError as exc:
        reason = f"无法读取（{exc.strerror or exc}）"
    except ValueError as exc:
        reason = f"不是完整的 JSON（{exc}）"
    _problem = (f"账号文件内容已损坏：{reason}。为避免覆盖其中的账号信息，"
                "已暂停账号的新增、修改和删除。")
    if strict:
        raise AccountsFileError(_problem)
    return {"accounts": []}


def _write_raw(data: dict):
    """原子写入；替换前把当前完好的文件留作备份（损坏恢复的唯一来源）。"""
    path = Path(paths.ACCOUNTS_FILE)
    if _problem == "" and path.exists():
        try:
            atomic_write(backup_file(), path.read_bytes(), durable=True)
        except OSError:
            pass  # 备份不可写时仍允许保存主文件。
    write_json(path, data, durable=True)


def storage_status() -> dict:
    """账号文件健康状况（账号页与环境自检展示）。"""
    with _lock:
        _read_raw()
        problem = _problem
        backup_path = backup_file()
        backup = _load(backup_path)
        backup_at = None
        if backup is not None and os.path.exists(backup_path):
            backup_at = time.strftime("%Y-%m-%d %H:%M:%S",
                                      time.localtime(os.path.getmtime(backup_path)))
        return {
            "ok": not problem,
            "problem": problem,
            "file": paths.ACCOUNTS_FILE,
            "backup": backup_path,
            "backup_available": backup is not None,
            "backup_accounts": len(backup["accounts"]) if backup else 0,
            "backup_at": backup_at,
        }


def recover_from_backup() -> dict:
    """
    用最近的完好备份覆盖损坏的账号文件。

    损坏的文件不删除，另存为 accounts.json.corrupt-<时间>，方便事后人工找回
    备份之后新增的账号。
    """
    with _lock:
        backup = _load(backup_file())
        if backup is None:
            raise AccountsFileError(
                "没有可用的账号备份，无法自动恢复。请手动修复账号文件"
                "（保持 {\"accounts\": [...]} 结构）后刷新页面。")
        # 损坏的文件不删除，另存为 accounts.json.corrupt-<时间>，方便事后人工找回
        # 备份之后新增的账号；文件本身完好的话不必留副本
        if os.path.exists(paths.ACCOUNTS_FILE) and _load(paths.ACCOUNTS_FILE) is None:
            stamp = time.strftime("%Y%m%d-%H%M%S")
            kept = f"{paths.ACCOUNTS_FILE}.corrupt-{stamp}"
            try:
                os.replace(paths.ACCOUNTS_FILE, kept)
            except OSError as exc:
                raise AccountsFileError(f"无法另存损坏的账号文件，已中止恢复：{exc}")
        global _problem
        _problem = ""
        _write_raw(backup)
        return storage_status()


def mask_username(username: str) -> str:
    """手机号脱敏显示：保留前 3 位和后 4 位"""
    text = str(username or "")
    if len(text) < 7:
        return text
    return f"{text[:3]}****{text[-4:]}"


def mask_password(password: str) -> str:
    return "********" if password else ""


def public_view(account: dict, include_password: bool = False) -> dict:
    """对外视图：默认不含密码，只返回 has_password"""
    view = dict(account)
    password = view.pop("password", "")
    view["has_password"] = bool(password)
    view.setdefault("username", "")
    view["username_masked"] = mask_username(view["username"])
    view["display_name"] = nickname(view.get("display_name"), username=view["username"])
    view.pop("session_cookies", None)
    if include_password:
        view["password"] = password
    return view


def _next_label(accounts: list) -> str:
    used = {acc.get("label", "") for acc in accounts}
    index = 1
    while True:
        label = f"{DEFAULT_LABEL_PREFIX} {index:02d}"
        if label not in used:
            return label
        index += 1


def list_accounts(public: bool = True) -> list:
    with _lock:
        accounts = _read_raw()["accounts"]
    accounts.sort(key=lambda item: str(item.get("created_at") or ""))
    return [public_view(acc) for acc in accounts] if public else accounts


def get_account(account_id: str, public: bool = True):
    for account in list_accounts(public=False):
        if account.get("id") == account_id:
            return public_view(account) if public else account
    return None


@contextmanager
def current_credentials(snapshot: dict):
    """持有账号锁直到异步结果保存完成，防止检查通过后账号又被修改。"""
    with _lock:
        active = get_account(snapshot["id"], public=False)
        yield bool(active and all(snapshot.get(k) == active.get(k) for k in ("username", "password")))


def get_account_by_username(username: str):
    target = str(username or "").strip()
    for account in list_accounts(public=False):
        if str(account.get("username", "")).strip() == target:
            return account
    return None


def validate_username(username: str):
    text = str(username or "").strip()
    if not text:
        raise ValueError("手机号不能为空")
    if len(text) < 5:
        raise ValueError("手机号长度不合法")
    return text


def create_account(username: str, password: str, label: str = "", enabled: bool = True) -> dict:
    username = validate_username(username)
    if not password:
        raise ValueError("密码不能为空")
    with _lock:
        data = _read_raw(strict=True)
        if any(str(acc.get("username", "")).strip() == username for acc in data["accounts"]):
            raise ValueError("该手机号已存在")
        now = _now()
        account = {
            "id": uuid.uuid4().hex,
            "label": str(label or "").strip() or _next_label(data["accounts"]),
            "username": username,
            "password": password,
            "enabled": bool(enabled),
            "created_at": now,
            "updated_at": now,
            "login_state": "unknown",
            "last_login_at": None,
            "last_sync_at": None,
            "last_sync_status": "",
            "last_error": "",
            "display_name": "",
        }
        data["accounts"].append(account)
        _write_raw(data)
        return public_view(account)


def update_account(account_id: str, updates: dict) -> dict:
    with _lock:
        data = _read_raw(strict=True)
        for account in data["accounts"]:
            if account.get("id") != account_id:
                continue
            identity_changed = False
            password_changed = bool(updates.get("password") and updates["password"] != account.get("password"))
            if "username" in updates:
                username = validate_username(updates["username"])
                identity_changed = username != account["username"]
                if identity_changed and not updates.get("password"):
                    raise ValueError("更换登录账号时请填写对应的密码")
                if any(
                    str(other.get("username", "")).strip() == username and other.get("id") != account_id
                    for other in data["accounts"]
                ):
                    raise ValueError("该手机号已存在")
                account["username"] = username
            if "label" in updates and str(updates["label"] or "").strip():
                account["label"] = str(updates["label"]).strip()
            if "enabled" in updates:
                account["enabled"] = bool(updates["enabled"])
            # 密码只允许覆盖，不回显
            if updates.get("password"):
                account["password"] = str(updates["password"])
            if identity_changed or password_changed:
                account.update(login_state="unknown", last_login_at=None, last_error="")
            if identity_changed:
                # 历史任务和已打开的验证窗口仍归原账号，不能沿用新身份执行或回写。
                account.update(id=uuid.uuid4().hex, display_name="", last_sync_at=None,
                               last_sync_status="", last_sync_error="")
            account["updated_at"] = _now()
            _write_raw(data)
            return public_view(account)
    raise KeyError("账号不存在")


def delete_account(account_id: str) -> bool:
    with _lock:
        data = _read_raw(strict=True)
        before = len(data["accounts"])
        data["accounts"] = [acc for acc in data["accounts"] if acc.get("id") != account_id]
        if len(data["accounts"]) == before:
            return False
        _write_raw(data)
        return True


def mark_login(account_id: str, ok: bool, error: str = "", display_name: str = ""):
    _mark(account_id, {
        "login_state": "ok" if ok else "failed",
        "last_login_at": _now(),
        "last_error": "" if ok else str(error)[:500],
        **({"display_name": display_name} if display_name else {}),
    })


def mark_sync(account_id: str, ok: bool, error: str = "", *, missing: int = 0,
              display_name: str = "", login_failed: bool = False):
    """一次写入登录和同步状态，后续验证登录不会抹去最近一次同步结果。"""
    fields = {
        "last_sync_at": _now(),
        "last_sync_status": ("partial" if missing else "ok") if ok else "failed",
        "last_sync_error": str(error)[:500],
        "last_error": "" if ok else str(error)[:500],
    }
    if ok or login_failed:
        fields.update(login_state="ok" if ok else "failed", last_login_at=_now())
    if ok and display_name:
        fields["display_name"] = display_name
    _mark(account_id, fields)


def _mark(account_id: str, fields: dict):
    """后台服务（登录 / 同步）回写状态：文件损坏时放弃本次回写，不向上抛。"""
    with _lock:
        data = _read_raw()
        if _problem:
            return None
        for account in data["accounts"]:
            if account.get("id") == account_id:
                if "display_name" in fields:
                    name = nickname(fields["display_name"], username=account.get("username"))
                    if name:
                        fields["display_name"] = name
                    else:
                        fields.pop("display_name")
                account.update(fields)
                account["updated_at"] = _now()
                _write_raw(data)
                return public_view(account)
    return None


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())


def summary() -> dict:
    """总览用：账号数、最近在线、登录失败；账号文件损坏时附带 file_problem"""
    with _lock:
        accounts = list_accounts(public=False)
        problem = _problem
    online = sum(1 for acc in accounts if acc.get("login_state") == "ok")
    failed = sum(1 for acc in accounts if acc.get("login_state") == "failed")
    return {
        "total": len(accounts),
        "enabled": sum(1 for acc in accounts if acc.get("enabled", True)),
        "online": online,
        "login_failed": failed,
        "file_problem": problem,
    }


def is_valid_password(password: str) -> bool:
    return bool(str(password or "").strip()) and not re.search(r"\s", str(password))
