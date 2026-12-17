"""任务配置归一化与作用域隔离。"""
from courseark.config import options
from courseark.context import current, execution_scope


def test_defaults_use_webui_baseline():
    from app.settings import DEFAULT_SETTINGS
    data = options()
    assert data["video"] == DEFAULT_SETTINGS["defaults"]["video"]
    assert data["answer"] == DEFAULT_SETTINGS["defaults"]["answer"]
    assert data["llm"] == DEFAULT_SETTINGS["llm"]


def test_removed_keys_stay_removed():
    data = options({"account": {"password": "do-not-copy"}, "advanced": {"log_file": "x"}})
    assert "account" not in data
    assert "log_level" not in data["advanced"]
    assert "log_file" not in data["advanced"]


def test_numeric_clamping():
    data = options({
        "video": {"max_workers": 9999},
        "advanced": {"max_retries": "bad", "request_delay": -3},
        "llm": {"temperature": 9, "timeout": float("inf")},
    })
    assert data["video"]["max_workers"] == 200
    assert data["advanced"]["max_retries"] == 3
    assert data["advanced"]["request_delay"] == 0.0
    assert data["llm"]["temperature"] == 2.0
    assert data["llm"]["timeout"] == 180


def test_enum_fallback():
    data = options({"video": {"mode": "turbo"}, "answer": {"mode": "tiku"}})
    assert data["video"]["mode"] == "hybrid"
    assert data["answer"]["mode"] == "ai"


def test_corrupted_sections_replaced_by_defaults():
    data = options({"video": "garbage", "answer": None})
    assert isinstance(data["video"], dict)
    assert isinstance(data["answer"], dict)
    assert data["video"]["mode"] == "hybrid"


def test_explicit_scopes_restore_outer_settings():
    with execution_scope({"video": {"max_workers": 4}}) as outer:
        assert current().settings["video"]["max_workers"] == 4
        with execution_scope() as inner:
            assert inner.settings["video"]["max_workers"] == 8
            assert inner is not outer
            inner.stopped.set()
        assert current() is outer and not outer.stopped.is_set()
        assert current().settings["video"]["max_workers"] == 4
