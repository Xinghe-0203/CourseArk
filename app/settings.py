"""
WebUI 全局设置

- SQLite（键 global）保存全局默认值、Worker 上限、LLM 与存储位置
- 首次启动时可以从源 CLI 的 config.yml 只读导入一次（源文件永不写回）
- 对外 API 只返回敏感值的"是否已配置"，不返回明文
- 规范化：每一类设置都有明确的类型 / 范围 / 枚举规则（见下方规则表）。
  读取与导入时**宽松**处理（非法值回退为默认值，服务不会起不来）；
  界面提交时额外做**严格**校验（类型错误、地址格式错误直接拒绝并指出字段），
  被自动调整过的取值通过 `adjustments` 回执告诉前端。
"""

import copy
import json
import os
import re
import threading
from urllib.parse import urlsplit

from . import paths
from .store import SettingsStore

# 设置在主数据库中的键名
SETTINGS_KEY = "global"

# 敏感字段：API 只返回是否存在，不返回值
SECRET_PATHS = (
    "llm.api_key",
)

# 仅本机运行：监听地址固定为回环地址，不接受局域网访问
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")

DEFAULT_SETTINGS = {
    "server": {
        "host": "127.0.0.1",
        "port": 8848,
    },
    "scheduler": {
        "max_active_workers": 8,
        "stop_grace_seconds": 25,
        # 启动时自动同步已登录账号的课程（v2.2.1：解决课程列表永远 0/0 任务点）
        "sync_on_start": True,
    },
    "defaults": {
        "video": {
            "mode": "hybrid",
            "max_workers": 8,
            "random_progress": True,
        },
        "answer": {
            "mode": "ai",
            "no_answer_action": "skip",
            "submit_delay": 2,
            "auto_submit": True,
        },
        "learn_count": {
            "times": 10,
            "dwell": 30,
        },
        "download": {
            "path": "data/downloads",
            "scope": "all",
            "chapters": [],
        },
        # 一键完成课程任务点：只处理章节任务点。
        # 独立作业属于独立功能（independent_homework），需单独创建任务。
        "course_all": {},
    },
    "llm": {
        "base_url": "https://api.deepseek.com/v1",
        "api_key": "",
        "model": "deepseek-chat",
        "temperature": 0.1,
        "max_tokens": 4096,
        "timeout": 180,
    },
    "question_bank": {
        "enabled": True,
        "auto_save": True,
    },
    "advanced": {
        "request_delay": 1.0,
        "request_delay_jitter": 0.5,
        "max_retries": 3,
        "retry_delay": 5,
        "learn_count_dwell": 30,
        "rotate_ua": True,
        "log_level": "INFO",
    },
    "storage": {
        "download_dir": "data/downloads",
        "log_retention_days": 7,
        # 已结束任务的保留天数，0 表示不自动清理
        "task_retention_days": 0,
    },
    # 界面偏好（v2.2.3）
    "ui": {
        # 用户点过「不再提醒」的任务 id：只对这些任务隐藏续跑提示，
        # 出现新的中断任务仍会照常提醒
        "dismissed_resume_tasks": [],
        # 「已结束」列表每页条数
        "completed_page_size": 30,
        # 任务结束时发送本机系统通知（任务跑完不必守着看）
        "desktop_notifications": True,
    },
}

# 「不再提醒」列表最多保存多少条，避免设置文件无限增长
DISMISSED_TASKS_LIMIT = 100

# ------------------------------------------------------------
# 校验规则表（单一来源）
# ------------------------------------------------------------

# 路径 → (类型, 下限, 上限)
NUMBER_RULES = {
    "scheduler.max_active_workers": (int, 1, 20),
    "scheduler.stop_grace_seconds": (int, 3, 300),
    "server.port": (int, 1, 65535),
    "defaults.video.max_workers": (int, 0, 200),
    "defaults.answer.submit_delay": (float, 0, 600),
    "defaults.learn_count.times": (int, 1, 9999),
    "defaults.learn_count.dwell": (float, 0, 3600),
    "advanced.request_delay": (float, 0, 60),
    "advanced.request_delay_jitter": (float, 0, 60),
    "advanced.max_retries": (int, 0, 10),
    "advanced.retry_delay": (float, 0, 300),
    "advanced.learn_count_dwell": (float, 0, 3600),
    "llm.temperature": (float, 0, 2),
    "llm.max_tokens": (int, 0, 200000),
    "llm.timeout": (int, 5, 1800),
    "storage.log_retention_days": (int, 1, 3650),
    "storage.task_retention_days": (int, 0, 3650),
    "ui.completed_page_size": (int, 10, 100),
}

BOOL_RULES = (
    "scheduler.sync_on_start",
    "defaults.video.random_progress",
    "defaults.answer.auto_submit",
    "question_bank.enabled",
    "question_bank.auto_save",
    "advanced.rotate_ua",
    "ui.desktop_notifications",
)

# 路径 → 允许值（大小写不敏感的用大写列出，统一归一为大写）
ENUM_RULES = {
    "defaults.video.mode": ("instant", "real_time", "hybrid"),
    "defaults.answer.mode": ("ai", "manual"),
    "defaults.answer.no_answer_action": ("skip", "random"),
    "defaults.download.scope": ("all", "chapters"),
    "advanced.log_level": ("DEBUG", "INFO", "WARNING", "ERROR"),
}

# 路径 → 中文名：错误信息与回执里用
FIELD_LABELS = {
    "scheduler.max_active_workers": "同时执行的任务数",
    "scheduler.stop_grace_seconds": "停止任务的等待时间",
    "scheduler.sync_on_start": "启动时自动同步课程",
    "server.port": "本机服务端口",
    "server.host": "本机服务监听地址",
    "defaults.video.mode": "视频播放方式",
    "defaults.video.max_workers": "同时播放的视频数",
    "defaults.video.random_progress": "视频进度随机推进",
    "defaults.answer.mode": "答题方式",
    "defaults.answer.no_answer_action": "没有可靠答案时",
    "defaults.answer.submit_delay": "提交前等待",
    "defaults.answer.auto_submit": "自动提交答案",
    "defaults.learn_count.times": "每个任务点学习次数",
    "defaults.learn_count.dwell": "每次停留时间",
    "defaults.download.path": "资源保存目录",
    "defaults.download.scope": "资源下载范围",
    "llm.base_url": "AI 接口地址",
    "llm.api_key": "API Key",
    "llm.model": "模型名称",
    "llm.temperature": "回答随机程度",
    "llm.max_tokens": "最大输出长度",
    "llm.timeout": "响应等待时间",
    "question_bank.enabled": "启用答题缓存",
    "question_bank.auto_save": "自动保存已验证的答案",
    "advanced.request_delay": "请求间隔",
    "advanced.request_delay_jitter": "随机间隔",
    "advanced.max_retries": "失败重试次数",
    "advanced.retry_delay": "重试间隔",
    "advanced.learn_count_dwell": "学习访问停留时间",
    "advanced.rotate_ua": "轮换浏览器标识",
    "advanced.log_level": "诊断记录级别",
    "storage.log_retention_days": "日志保留天数",
    "storage.task_retention_days": "已结束任务保留天数",
    "ui.completed_page_size": "「已结束」列表每页条数",
    "ui.desktop_notifications": "任务结束系统通知",
}

# GET /api/settings 里附加的只读信息：PATCH 时必须剔除，不能写回存储
READ_ONLY_KEYS = ("features", "source_config", "secrets", "adjustments")
READ_ONLY_STORAGE_KEYS = ("backend", "database", "table", "backup", "host_mode")

_TRUTHY = {"1", "true", "yes", "on"}
_FALSY = {"0", "false", "no", "off", ""}


class SettingsValidationError(ValueError):
    """界面提交的设置不合法：带上出错的字段路径，前端据此定位到输入框。"""

    def __init__(self, path: str, message: str):
        super().__init__(message)
        self.path = path
        self.message = message


# 可重入锁：load()/save() 会互相调用，普通 Lock 会自锁
_lock = threading.RLock()
_cache = None
_storage = None


def _deep_merge(base: dict, override: dict) -> dict:
    """递归合并；类型防御（T6）：override 用非 dict 值覆盖 base 的 dict 槽位时丢弃该键，
    防止配置文件坏节（如 "scheduler": "reset"）在运行期深处才爆发——
    normalize 的 _clamp 只能兜数字与枚举，兜不住「分组被整体替换成标量」"""
    result = base.copy()
    for key, value in override.items():
        if key in result and isinstance(result[key], dict):
            if isinstance(value, dict):
                result[key] = _deep_merge(result[key], value)
            # 非 dict 覆盖 dict 槽位：丢弃，保留 base 默认结构
        else:
            result[key] = value
    return result


def _set_path(data: dict, key_path: str, value):
    keys = key_path.split(".")
    target = data
    for key in keys[:-1]:
        if not isinstance(target.get(key), dict):
            target[key] = {}
        target = target[key]
    target[keys[-1]] = value


def _get_path(data: dict, key_path: str, default=None):
    value = data
    for key in key_path.split("."):
        if not isinstance(value, dict):
            return default
        value = value.get(key)
        if value is None:
            return default
    return value


def _path_exists(data: dict, key_path: str) -> bool:
    """键路径是否真实出现在提交结构里（值可以是 None——与 _get_path 的区别：
    _get_path 把显式 None 视同缺失，apply_updates 的 null 清除协议需要区分两者）"""
    value = data
    for key in key_path.split("."):
        if not isinstance(value, dict) or key not in value:
            return False
        value = value[key]
    return True


def _clamp(value, minimum, maximum, fallback):
    """保留的旧接口：把数值钳到 [minimum, maximum]，无法转换时回退 fallback。"""
    try:
        number = type(fallback)(value)
    except (TypeError, ValueError):
        return fallback
    return max(minimum, min(number, maximum))


def _coerce_bool(value, default: bool):
    """布尔归一化：兼容 "false"/"0"/"off" 这类字符串（bool("false") 会得到 True）。"""
    if isinstance(value, bool):
        return value, True
    if isinstance(value, (int, float)):
        return bool(value), True
    if isinstance(value, str):
        text = value.strip().lower()
        if text in _TRUTHY:
            return True, True
        if text in _FALSY:
            return False, True
    return default, False


def _coerce_number(value, kind: int):
    """数值归一化：返回 (数值, 是否有效)。布尔值不算数字；整数字段的小数会被取整。"""
    if isinstance(value, bool) or value is None:
        return None, False, False
    if isinstance(value, (int, float)):
        number = value
    elif isinstance(value, str) and value.strip():
        try:
            number = float(value.strip())
        except ValueError:
            return None, False, False
    else:
        return None, False, False
    if number != number or number in (float("inf"), float("-inf")):
        return None, False, False
    if kind is int:
        rounded = int(round(number))
        return rounded, True, rounded != number
    return float(number), True, False


def _is_http_url(value: str) -> bool:
    try:
        parts = urlsplit(value)
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.netloc)


def normalize(data, adjustments: list = None) -> dict:
    """
    校正关键字段，避免非法配置在运行期深处才爆发

    宽松模式：任何非法取值都回退为默认值，绝不抛异常（服务启动、配置导入都走这里）。
    传入 adjustments（list）时，被调整的字段会追加一条
    {path, submitted, applied, reason}，供界面保存后回执。
    """
    if not isinstance(data, dict):
        data = {}
    data = _deep_merge(copy.deepcopy(DEFAULT_SETTINGS), data)
    adjustments = adjustments if adjustments is not None else None

    def note(path, submitted, applied, reason):
        if adjustments is not None:
            adjustments.append({"path": path, "submitted": submitted,
                                "applied": applied, "reason": reason})

    for path, (kind, minimum, maximum) in NUMBER_RULES.items():
        if not _path_exists(data, path):
            continue
        submitted = _get_path(data, path)
        default_value = _get_path(DEFAULT_SETTINGS, path)
        label = FIELD_LABELS.get(path, path)
        number, valid, rounded = _coerce_number(submitted, kind)
        if not valid:
            _set_path(data, path, default_value)
            note(path, submitted, default_value, f"{label}不是有效的数字，已恢复为 {default_value}")
            continue
        if rounded:
            note(path, submitted, number, f"{label}需要整数，已取整为 {number}")
        if number < minimum or number > maximum:
            clamped = max(minimum, min(number, maximum))
            _set_path(data, path, clamped)
            note(path, submitted, clamped,
                 f"{label}超出允许范围 {minimum}–{maximum}，已调整为 {clamped}")
            continue
        _set_path(data, path, number)

    for path in BOOL_RULES:
        if not _path_exists(data, path):
            continue
        submitted = _get_path(data, path)
        default_value = bool(_get_path(DEFAULT_SETTINGS, path, True))
        value, ok = _coerce_bool(submitted, default_value)
        if not ok:
            note(path, submitted, value,
                 f"{FIELD_LABELS.get(path, path)}不是开关值，已恢复为 {'开启' if value else '关闭'}")
        _set_path(data, path, value)

    # 只允许回环地址：即使配置被人为改成 0.0.0.0 也强制收回本机
    host = str(data["server"].get("host") or "").strip()
    if host not in LOOPBACK_HOSTS:
        data["server"]["host"] = "127.0.0.1"
        note("server.host", host, "127.0.0.1", "本机服务只监听本机回环地址，已改回 127.0.0.1")

    # v2.1：在线题库已删除。旧配置里残留的 tiku 组与 fallback_to_tiku 直接丢弃，
    # 旧 answer.mode == "tiku" 归一化为 "ai"（不报错，避免旧配置导入失败）。
    data.pop("tiku", None)
    defaults = data["defaults"]
    defaults["answer"].pop("fallback_to_tiku", None)
    if defaults["answer"].get("mode") == "tiku":
        defaults["answer"]["mode"] = "ai"

    for path, allowed in ENUM_RULES.items():
        if not _path_exists(data, path):
            continue
        submitted = _get_path(data, path)
        default_value = _get_path(DEFAULT_SETTINGS, path)
        text = str(submitted).strip()
        if path == "advanced.log_level":
            text = text.upper()
        if text not in allowed:
            _set_path(data, path, default_value)
            note(path, submitted, default_value,
                 f"{FIELD_LABELS.get(path, path)}只能是 {' / '.join(allowed)} 之一，已恢复为 {default_value}")
        else:
            _set_path(data, path, text)
    if not isinstance(defaults["download"].get("chapters"), list):
        defaults["download"]["chapters"] = []

    for path in ("llm.base_url", "llm.api_key", "llm.model", "defaults.download.path",
                 "storage.download_dir"):
        if not _path_exists(data, path):
            continue
        submitted = _get_path(data, path)
        if isinstance(submitted, str):
            continue
        # None / 数字等一律转成字符串；None 视同「未填写」（显式 null 清除密钥依赖这一点）
        _set_path(data, path, "" if submitted is None else str(submitted))

    # v2.2.3：界面偏好。「不再提醒」的任务 id 去重、限长、只保留字符串；
    # 每页条数按 10..100 收敛，避免前端提交任意值把分页打散。
    ui = data["ui"]
    dismissed = ui.get("dismissed_resume_tasks")
    if not isinstance(dismissed, list):
        dismissed = []
    seen, cleaned = set(), []
    for item in dismissed:
        text = str(item or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        cleaned.append(text)
        if len(cleaned) >= DISMISSED_TASKS_LIMIT:
            break
    ui["dismissed_resume_tasks"] = cleaned
    return data


def _validate_updates(updates: dict) -> None:
    """
    界面提交的严格校验：类型错误、地址格式错误直接拒绝（SettingsValidationError）。
    范围与枚举不在这里处理——它们由 normalize 钳制并回执。
    """
    for path in NUMBER_RULES:
        if not _path_exists(updates, path):
            continue
        submitted = _get_path(updates, path)
        _, valid, _ = _coerce_number(submitted, int)
        if not valid:
            raise SettingsValidationError(
                path, f"{FIELD_LABELS.get(path, path)}必须是数字（收到：{submitted!r}）")

    if _path_exists(updates, "llm.base_url"):
        base_url = str(_get_path(updates, "llm.base_url") or "").strip()
        if base_url and (not _is_http_url(base_url) or any(ch.isspace() for ch in base_url)):
            raise SettingsValidationError(
                "llm.base_url",
                "AI 接口地址必须以 http:// 或 https:// 开头的完整地址，"
                "例如 https://api.deepseek.com/v1")
    if _path_exists(updates, "llm.api_key"):
        api_key = _get_path(updates, "llm.api_key")
        if api_key is not None and not isinstance(api_key, str):
            raise SettingsValidationError("llm.api_key", "API Key 必须是文本")
        if api_key and re.search(r"\s", api_key.strip()):
            raise SettingsValidationError("llm.api_key", "API Key 不能包含空格")
    if _path_exists(updates, "defaults.download.path"):
        download_path = str(_get_path(updates, "defaults.download.path") or "").strip()
        if download_path:
            try:
                resolved = paths.resolve_download_path(download_path)
            except ValueError as exc:
                raise SettingsValidationError("defaults.download.path", str(exc)) from exc
            if os.path.normcase(os.path.abspath(resolved)) == os.path.normcase(
                    os.path.abspath(paths.DATA_DIR)):
                raise SettingsValidationError(
                    "defaults.download.path",
                    "资源保存目录不能是数据目录本身：请填写数据目录下的子目录（如 data/downloads）"
                    "或其它文件夹的完整路径")


def _strip_read_only(updates: dict) -> dict:
    """剔除 GET 接口附加的只读信息：它们是展示用的派生数据，不能写回设置存储。"""
    for key in READ_ONLY_KEYS:
        updates.pop(key, None)
    storage = updates.get("storage")
    if isinstance(storage, dict):
        for key in READ_ONLY_STORAGE_KEYS:
            storage.pop(key, None)
        if not storage:
            updates.pop("storage", None)
    return updates


def _read_source_config() -> dict:
    """只读解析源 CLI 的 config.yml（源文件永不写回）"""
    if not os.path.exists(paths.SOURCE_CONFIG):
        return {}
    try:
        import yaml
        with open(paths.SOURCE_CONFIG, "r", encoding="utf-8") as f:
            legacy = yaml.safe_load(f) or {}
    except Exception:
        return {}
    return legacy if isinstance(legacy, dict) else {}


# 源配置文件 -> WebUI 设置的字段映射
_SOURCE_MAPPING = {
    "video": "defaults.video",
    "answer": "defaults.answer",
    "llm": "llm",
}
_SOURCE_ADVANCED_KEYS = ("request_delay", "request_delay_jitter", "max_retries",
                         "retry_delay", "learn_count_dwell", "rotate_ua", "log_level")


def _apply_source_config(data: dict, legacy: dict, only_empty: bool = False) -> list:
    """
    把源 CLI 配置合并进设置字典

    only_empty=True（默认）时，只有当本地值仍等于 WebUI 默认值（即用户没改过）
    才用源配置填充；这样既能补齐 LLM Key 等空缺，
    又不会覆盖用户在设置页里手动修改过的值。
    返回实际生效的字段路径列表。
    """
    applied = []

    def assign(target_path: str, value):
        if value is None or value == "":
            return
        current = _get_path(data, target_path)
        if current == value:
            return  # 值已一致，无需变更（保证重复导入是幂等的）
        if only_empty:
            default_value = _get_path(DEFAULT_SETTINGS, target_path)
            if current != default_value:
                return  # 用户已自定义，保持本地值
        _set_path(data, target_path, value)
        applied.append(target_path)

    for source_key, target_root in _SOURCE_MAPPING.items():
        section = legacy.get(source_key)
        if not isinstance(section, dict):
            continue
        for key, value in section.items():
            if key == "db_path":
                continue  # 本地答题缓存路径由 WebUI 自己管理
            if key == "fallback_to_tiku":
                continue  # v2.1 已删除在线题库回退开关
            assign(f"{target_root}.{key}", value)

    advanced = legacy.get("advanced")
    if isinstance(advanced, dict):
        for key in _SOURCE_ADVANCED_KEYS:
            if key in advanced:
                assign(f"advanced.{key}", advanced[key])

    if not data["defaults"]["video"].get("max_workers"):
        data["defaults"]["video"]["max_workers"] = 8
    # CLI 的 0 线程代表不限制，WebUI 默认值保留原意但限制在 0-200
    data["defaults"]["video"]["max_workers"] = _clamp(
        data["defaults"]["video"].get("max_workers"), 0, 200, 8
    )
    return applied


def source_config_info() -> dict:
    """源配置可用性（界面用于显示可导入项）"""
    legacy = _read_source_config()
    llm = legacy.get("llm", {}) if isinstance(legacy.get("llm"), dict) else {}
    return {
        "exists": bool(legacy),
        "path": paths.SOURCE_CONFIG,
        "has_llm_key": bool(str(llm.get("api_key", "")).strip()),
        "llm_model": llm.get("model", ""),
        "llm_base_url": llm.get("base_url", ""),
    }


def import_from_source_config(only_empty: bool = True) -> dict:
    """
    从源 CLI 的 config.yml 导入 LLM / 请求参数并持久化到本地数据库

    only_empty=True（默认）只填充本地未自定义的字段，不覆盖用户在 WebUI 里保存的设置。
    """
    legacy = _read_source_config()
    if not legacy:
        return {"imported": False, "reason": "未找到源 CLI 的配置文件", "applied": []}

    global _cache
    with _lock:
        current = _cache if _cache is not None else load()
        merged = copy.deepcopy(current)
        applied = _apply_source_config(merged, legacy, only_empty=only_empty)
        if not applied:
            return {"imported": False, "reason": "没有需要导入的字段（本地均已配置）",
                    "applied": []}
        merged = normalize(merged)
        _persist(merged)
        _cache = merged
    return {"imported": True, "applied": applied, "count": len(applied)}


def _store() -> SettingsStore:
    """惰性创建设置存储（放在 webui.db 里，与任务数据同一文件）"""
    global _storage
    with _lock:
        if _storage is None:
            _storage = SettingsStore()
        return _storage


def _migrate_from_json_once():
    """
    一次性迁移：把历史 data/settings.json 导入数据库

    迁移成功后把原文件改名为 settings.json.migrated 作为备份，
    避免之后两台"真相来源"互相覆盖。
    """
    if not os.path.exists(paths.SETTINGS_FILE):
        return
    try:
        with open(paths.SETTINGS_FILE, "r", encoding="utf-8") as f:
            legacy = json.load(f)
    except (OSError, ValueError):
        legacy = None
    if isinstance(legacy, dict) and legacy:
        _store().set(SETTINGS_KEY, normalize(legacy))
    try:
        os.replace(paths.SETTINGS_FILE, paths.SETTINGS_FILE + ".migrated")
    except OSError:
        pass


def ensure_initialized():
    """
    首次启动写默认值

    源 CLI 配置的导入由服务启动时调用 import_from_source_config(only_empty=True) 完成，
    这样"导入"接口报告的结果始终反映真实发生的变更。
    """
    store = _store()
    if store.has(SETTINGS_KEY):
        return
    _migrate_from_json_once()
    if not store.has(SETTINGS_KEY):
        store.set(SETTINGS_KEY, copy.deepcopy(DEFAULT_SETTINGS))


def _persist(data: dict):
    """写入数据库，同时留一份 JSON 备份便于人工查看"""
    _store().set(SETTINGS_KEY, data)
    try:
        tmp = paths.SETTINGS_BACKUP_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, paths.SETTINGS_BACKUP_FILE)
    except OSError:
        pass  # 备份失败不影响主存储


def load() -> dict:
    """读取全局设置（带内存缓存）"""
    global _cache
    with _lock:
        if _cache is None:
            ensure_initialized()
            raw = _store().get(SETTINGS_KEY, {})
            _cache = normalize(raw)
        return copy.deepcopy(_cache)


def _save(updates: dict, adjustments: list = None) -> dict:
    """更新设置：局部合并后规范化并持久化"""
    global _cache
    with _lock:
        current = _cache if _cache is not None else load()
        merged = _deep_merge(copy.deepcopy(current), updates or {})
        merged = normalize(merged, adjustments)
        _persist(merged)
        _cache = merged
        return copy.deepcopy(_cache)


def save(updates: dict) -> dict:
    """宽松更新（导入等内部路径使用）：只规范化，不产生回执。"""
    return _save(updates)


def storage_info() -> dict:
    """存储位置信息（界面展示用）"""
    return {
        "backend": "sqlite",
        "database": paths.DATABASE_FILE,
        "table": "app_settings",
        "backup": paths.SETTINGS_BACKUP_FILE,
        "host_mode": "local-only",
    }


# 导出脱敏占位符（T6）：导出文件里敏感字段一律替换为它；导入时遇到它则跳过该字段
REDACTED_PLACEHOLDER = "<redacted>"


def _strip_secrets(data: dict) -> dict:
    """导出前把 SECRET_PATHS 路径上的敏感值替换为占位符"""
    data = copy.deepcopy(data)
    for secret_path in SECRET_PATHS:
        value = _get_path(data, secret_path, None)
        if value:  # 空值保持空，不产生无意义占位符
            _set_path(data, secret_path, REDACTED_PLACEHOLDER)
    return data


def export_json() -> str:
    """导出设置 JSON（用于备份/迁移）；敏感字段脱敏为 <redacted>，
    导出文件不含明文密钥（T6）"""
    return json.dumps(_strip_secrets(load()), ensure_ascii=False, indent=2)


def _drop_placeholders(data: dict) -> dict:
    """导入时剔除 <redacted> 占位字段——该字段保持现状（不覆盖现有密钥）"""
    for secret_path in SECRET_PATHS:
        if _get_path(data, secret_path, None) == REDACTED_PLACEHOLDER:
            group, _, leaf = secret_path.partition(".")
            if isinstance(data.get(group), dict):
                data[group].pop(leaf, None)
                if not data[group]:
                    data.pop(group, None)
    return data


def import_json(content: str) -> dict:
    """导入设置 JSON（局部合并，不删除未提交的字段）；
    遇到 <redacted> 占位字段按「未提交」处理（T6）"""
    try:
        payload = json.loads(content)
    except ValueError as exc:
        raise ValueError(f"JSON 解析失败: {exc}")
    if not isinstance(payload, dict):
        raise ValueError("设置 JSON 应为对象")
    return save(_drop_placeholders(_strip_read_only(payload)))


def resolve(key_path: str, default=None):
    return _get_path(load(), key_path, default)


def masked() -> dict:
    """返回给前端的设置：敏感字段替换为 has_* 标记"""
    data = load()
    for secret_path in SECRET_PATHS:
        value = _get_path(data, secret_path, "")
        _set_path(data, secret_path, "")
        flag = secret_path.replace(".", "_").replace("-", "_") + "_configured"
        data.setdefault("secrets", {})[flag] = bool(str(value).strip())
    return data


def apply_updates(payload: dict) -> dict:
    """
    应用前端提交的设置

    规则：
    - 只处理提交里出现的字段，未提交的字段保持原值（局部合并）
    - 敏感字段提交空值或未提交时，保留已保存的密钥，避免回显空值把密钥清掉
    - 显式提交 null 表示清除该密钥（T6 协议）：_path_exists 确认键确实出现在
      提交里且值为 None 时跳过回填，让 None 落库（normalize 容忍空值）
    - 只读的派生字段（features / source_config / storage 信息等）不会写回
    - 返回值在设置字典之外附加顶层 `adjustments`：被自动钳制或恢复默认的字段回执
    """
    updates = _strip_read_only(copy.deepcopy(payload or {}))
    _validate_updates(updates)

    data = load()
    for secret_path in SECRET_PATHS:
        # 必须用嵌套路径取值判断：updates 是 {"llm": {"api_key": ...}} 这样的结构，
        # 用 "llm.api_key" in updates 判断会永远为 False，从而把用户提交的新密钥
        # 覆盖回旧值（表现为"设置页保存不了 API Key"）。
        submitted = _get_path(updates, secret_path, None)
        if submitted is not None and str(submitted).strip() != "":
            continue  # 用户提交了非空值，按提交值保存
        if _path_exists(updates, secret_path) and submitted is None:
            continue  # 显式 null：清除该密钥（T6）
        group = secret_path.split(".")[0]
        if group in updates:
            # 只在该分组确实被提交时才回填旧值，避免凭空创建空分组
            _set_path(updates, secret_path, _get_path(data, secret_path, ""))

    adjustments: list = []
    merged = _save(updates, adjustments)
    # 只回执用户这次真正提交过的字段；历史数据在读取时被规范化的不算
    adjustments = [item for item in adjustments if _path_exists(updates, item["path"])]
    merged["adjustments"] = adjustments
    return merged
