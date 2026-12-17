"""纯内存任务配置。凭据由登录入口消费，不进入通用配置。"""
from copy import deepcopy
from math import isfinite

VIDEO = {"max_workers": 8, "mode": "hybrid", "random_progress": True}
ANSWER = {"mode": "ai", "no_answer_action": "skip", "submit_delay": 2, "auto_submit": True}
LLM = {
    "base_url": "https://api.deepseek.com/v1", "api_key": "", "model": "deepseek-chat",
    "temperature": 0.1, "max_tokens": 4096, "timeout": 180,
}
BANK = {"enabled": True, "auto_save": True}
ADVANCED = {
    "request_delay": 1.0, "request_delay_jitter": 0.5, "max_retries": 3, "retry_delay": 5,
    "learn_count_dwell": 30, "rotate_ua": True,
}

# 服务端保存设置和执行端读取快照共用范围。旧快照中损坏的值退回默认值。
NUMBER_RULES = {
    "defaults.video.max_workers": (int, 0, 200),
    "defaults.answer.submit_delay": (float, 0, 600),
    "advanced.request_delay": (float, 0, 60),
    "advanced.request_delay_jitter": (float, 0, 60),
    "advanced.max_retries": (int, 0, 10),
    "advanced.retry_delay": (float, 0, 300),
    "advanced.learn_count_dwell": (float, 0, 3600),
    "llm.temperature": (float, 0, 2),
    "llm.max_tokens": (int, 0, 200000),
    "llm.timeout": (int, 5, 1800),
}
ENUM_RULES = {
    "defaults.video.mode": ("instant", "real_time", "hybrid"),
    "defaults.answer.mode": ("ai", "manual"),
    "defaults.answer.no_answer_action": ("skip", "random"),
}

_DEFAULTS = {
    "video": VIDEO, "answer": ANSWER, "llm": LLM,
    "question_bank": {**BANK, "db_path": "question_bank.db"}, "advanced": ADVANCED,
}


def options(overrides: dict | None = None) -> dict:
    """只接收已声明的字段，各任务拥有独立副本。"""
    data = deepcopy(_DEFAULTS)
    for section, values in data.items():
        raw = (overrides or {}).get(section)
        if not isinstance(raw, dict):
            continue
        for key, default in values.items():
            value = raw.get(key, default)
            path = f"{section}.{key}"
            if section in ("video", "answer"):
                path = "defaults." + path
            if path in NUMBER_RULES:
                cast, lower, upper = NUMBER_RULES[path]
                try:
                    value = cast(value)
                    if isfinite(value):
                        values[key] = min(upper, max(lower, value))
                except (ValueError, TypeError, OverflowError):
                    pass
            elif path in ENUM_RULES:
                if value in ENUM_RULES[path]:
                    values[key] = value
            elif isinstance(value, type(default)):
                values[key] = value
    return data


def job_options(job: dict, profile: str) -> dict:
    """只读进程始终关闭提交、答题缓存与外部模型。"""
    advanced = job.get("advanced") or {}
    if profile == "task":
        params = job.get("params") or {}
        return options({
            "advanced": params.get("advanced") or advanced,
            "video": params.get("video"), "answer": params.get("answer"),
            "llm": job.get("llm"),
            "question_bank": {
                "enabled": job.get("question_bank_enabled", True),
                "db_path": job.get("question_bank_path", "question_bank.db"),
                "auto_save": job.get("question_bank_auto_save", True),
            },
        })
    if profile not in ("sync", "catalog", "session"):
        raise ValueError(f"未知 profile: {profile}")
    defaults = {"max_retries": 2, "retry_delay": 3}
    if profile == "session":
        defaults.update(request_delay=0.5, request_delay_jitter=0.2, max_retries=1, retry_delay=2)
    settings = {**defaults, **advanced, "learn_count_dwell": 0}
    if profile == "session":
        settings["rotate_ua"] = False
    return options({
        "advanced": settings,
        "video": {"max_workers": 1, "mode": "instant", "random_progress": False},
        "answer": {"mode": "manual", "submit_delay": 0, "auto_submit": False},
        "llm": {"api_key": "", "base_url": "", "model": "", "max_tokens": 0, "timeout": 30},
        "question_bank": {"enabled": False, "db_path": "", "auto_save": False},
    })
