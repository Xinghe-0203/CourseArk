"""平台协议测试独享临时缓存。"""
import pytest


@pytest.fixture(autouse=True)
def isolated_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOCXWEBUI_DATA_DIR", str(tmp_path))
