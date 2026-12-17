"""共享暂停状态的并发和错误恢复。使用隔离目录，所有请求均为模拟。"""
import json
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import Mock

import pytest

from app import paths
from courseark.errors import AntispiderException
from courseark.platform import cooldown
from courseark.platform.cooldown import Cooldown, MANUAL_THRESHOLD, STATE_FILE, read_state
from courseark.platform.http import RequestClient


def test_concurrent_processes_never_lose_refusals(tmp_path):
    state_file = tmp_path / STATE_FILE
    script = (
        "import sys,time\n"
        "from courseark.platform.cooldown import Cooldown\n"
        "store=Cooldown(sys.argv[1])\n"
        "for _ in range(12):\n"
        "    store.refused()\n"
        "    time.sleep(0.002)\n"
    )
    children = [subprocess.Popen([sys.executable, "-B", "-c", script, str(state_file)],
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                for _ in range(4)]
    try:
        assert [child.wait(timeout=15) for child in children] == [0] * 4
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=2)
    state = read_state(state_file)
    assert state.streak == 48
    assert state.until > time.time()
    assert not list(tmp_path.glob("*.tmp"))


def test_response_started_before_new_limit_cannot_clear_state(tmp_path):
    path = tmp_path / STATE_FILE
    first, second = Cooldown(path), Cooldown(path)
    old = first.refused()
    assert second.read() == old
    later = first.refused()
    assert later.until > old.until
    second.succeeded(old.until + 0.1)
    assert first.read() == later
    second.succeeded(later.until + 1)
    assert first.read().streak == 0


def test_write_failure_keeps_pause_in_memory(tmp_path, monkeypatch):
    path = tmp_path / STATE_FILE
    store = Cooldown(path)
    monkeypatch.setattr(cooldown, "write_json", Mock(side_effect=PermissionError("busy")))
    state = store.refused()
    assert state.streak == 1 and store.read().until == state.until


def test_shared_limit_stops_subsequent_requests_without_sleep(sandbox, monkeypatch):
    client = RequestClient()
    second = RequestClient()
    for _ in range(MANUAL_THRESHOLD):
        client._note_antispider()
    send = Mock()
    monkeypatch.setattr(second.session, "get", send)
    with pytest.raises(AntispiderException, match="人工验证"):
        second.get("https://example.invalid/")
    send.assert_not_called()


@pytest.mark.parametrize("payload", [[], {"until": "nan"}, {"streak": -1}, {"until": 1e200}])
def test_unreadable_pause_never_breaks_dashboard(app_client, payload):
    path = Path(paths.DATA_DIR) / STATE_FILE
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert read_state(path) is None
    assert app_client.get("/api/overview").status_code == 200
    items = app_client.get("/api/system/diagnostics").json()["items"]
    assert next(item for item in items if item["key"] == "antispider")["level"] == "warning"


def test_rate_limit_preserves_server_delay_and_prevents_other_process_requests(sandbox, monkeypatch):
    from types import SimpleNamespace
    from app import diagnostics
    from courseark.errors import RateLimitException, humanize_error
    from courseark.execution.quizzes import read_failure

    first, second = RequestClient(), RequestClient()
    earlier = time.time()
    response = SimpleNamespace(status_code=429, headers={"Retry-After": "360"})
    send = Mock(return_value=response)
    monkeypatch.setattr(first.session, "get", send)
    with pytest.raises(RateLimitException) as failure:
        first.get("https://example.invalid/")
    send.assert_called_once()
    assert "429" in humanize_error(failure.value)
    assert read_failure(failure.value)[1] is None
    assert "429" in diagnostics.check_antispider()["message"]
    state = first._cooldown.read()
    assert state.rate_until >= earlier + 360 and not state.needs_verification
    assert state.streak == 0
    first._cooldown.rate_limited(15)
    first._cooldown.succeeded(earlier)
    assert first._cooldown.read().rate_until == state.rate_until
    blocked = Mock()
    monkeypatch.setattr(second.session, "post", blocked)
    with pytest.raises(RateLimitException):
        second.post("https://example.invalid/")
    blocked.assert_not_called()
    first._cooldown.succeeded(state.rate_until + 1)
    assert first._cooldown.read() == cooldown.State()


def test_retry_after_handles_http_date_and_invalid_data():
    from email.utils import formatdate
    from courseark.platform.responses import retry_after_seconds

    assert 175 <= retry_after_seconds(formatdate(time.time() + 180, usegmt=True)) <= 180
    for value in (None, "", "-1", "NaN", "9" * 999, "invalid"):
        assert retry_after_seconds(value) == 0
