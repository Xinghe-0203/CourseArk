"""任务资源、管道协议与控制状态。子进程用例只接受非法输入或预置停止指令。"""

import io
import json
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from pathlib import Path
from unittest.mock import Mock

import pytest
import requests

from app import control, paths, subprocess_runner
from courseark import runtime, storage
from courseark.context import current, execution_scope
from courseark.platform.http import get_client
from courseark.protocol import MAX_JOB_BYTES, encode_job, read_job


def test_execution_scope_keeps_jobs_separate_and_closes_resources(monkeypatch):
    closes = []
    session_close = requests.Session.close

    def observe(session):
        closes.append(session)
        session_close(session)

    monkeypatch.setattr(requests.Session, "close", observe)
    outer = current()
    stream = io.StringIO()
    sink = runtime.EventSink("local", stream=stream)
    with pytest.raises(runtime.StopRequested), execution_scope({"video": {"max_workers": 2}}, sink=sink) as scope:
        assert scope is current() and scope is not outer
        assert scope.settings["video"]["max_workers"] == 2
        client = get_client()
        # 在任务里复制上下文以运行子线程，不绑定到下一个池任务。
        with ThreadPoolExecutor(1) as pool:
            assert pool.submit(copy_context().run, get_client).result() is client
            assert pool.submit(current).result() is not scope
        with execution_scope() as other:
            assert other.settings["video"]["max_workers"] != 2
            nested = get_client()
            assert nested is not client
        scope.stopped.set()
        runtime.checkpoint()
    assert current() is outer and not outer.stopped.is_set()
    assert closes == [nested.external_session, nested.session, client.external_session, client.session]


def test_level_filter_preserves_business_events_and_private_results(tmp_path):
    log = tmp_path / "job.log"
    stream = io.StringIO()
    sink = runtime.EventSink("local", stream=stream, level="warning", file_path=str(log))
    with execution_scope(sink=sink):
        runtime.logger.info("应过滤")
        runtime.logger.warning("password=MASKME")
        runtime.emit("work_result", "进度", payload={"id": "unit", "token": "MASKME"})
        sink.emit("session_result", "私有结果", payload={"cookies": [{"value": "private-only"}]})
    lines = [json.loads(line) for line in stream.getvalue().splitlines()]
    assert [line["event"] for line in lines] == ["log", "work_result", "session_result"]
    assert lines[-1]["payload"]["cookies"][0]["value"] == "private-only"
    text = log.read_text(encoding="utf-8")
    assert "进度" in text and "私有结果" not in text
    assert all(word not in text + stream.getvalue() for word in ("应过滤", "MASKME"))
    assert "private-only" not in text


def test_spawn_only_uses_stdin_and_drops_shutdown_token(sandbox, monkeypatch):
    captured = {}

    class Pipe(io.BytesIO):
        def close(self):
            captured["packet"] = self.getvalue()
            super().close()

    def popen(cmd, **kwargs):
        captured.update(cmd=cmd, **kwargs)
        return Mock(stdin=Pipe())

    monkeypatch.setenv("AUTOCXWEBUI_SHUTDOWN_TOKEN", "private-parent")
    monkeypatch.setattr(subprocess_runner.subprocess, "Popen", popen)
    job = {"username": "example", "password": "fake-only", "label": "测试"}
    handle = subprocess_runner.spawn("sync", job)
    assert handle.stdin is None
    assert captured["cmd"][1:] == ["-B", paths.WORKER_RUNNER, "sync"]
    assert "AUTOCXWEBUI_SHUTDOWN_TOKEN" not in captured["env"]
    assert read_job(io.BytesIO(captured["packet"])) == job
    assert list(Path(paths.TASK_DIR).iterdir()) == []


def test_pipe_failure_reaps_child(sandbox, monkeypatch):
    class BrokenPipe(io.BytesIO):
        def write(self, data):
            raise BrokenPipeError("closed")

    process = Mock(stdin=BrokenPipe(), stdout=io.BytesIO())
    monkeypatch.setattr(subprocess_runner.subprocess, "Popen", lambda *a, **k: process)
    stop = Mock()
    monkeypatch.setattr(subprocess_runner, "stop_process", stop)
    with pytest.raises(BrokenPipeError):
        subprocess_runner.spawn("session", {})
    stop.assert_called_once_with(process, 0.5)
    assert process.stdout.closed and process.stdin.closed


@pytest.mark.parametrize("raw", [
    b"", b"[]", b"null", b"123", b"\xff", b"{}garbage",
    b'{"delay":NaN}', b'{"delay":Infinity}', b'{"nested":[1e999]}',
])
def test_malformed_packet_rejected(raw):
    with pytest.raises(ValueError):
        read_job(io.BytesIO(raw))


def test_large_packet_is_rejected_in_both_directions():
    with pytest.raises(ValueError):
        encode_job({"value": "课" * (MAX_JOB_BYTES // 3 + 1)})
    with pytest.raises(ValueError):
        read_job(io.BytesIO(b"x" * (MAX_JOB_BYTES + 1)))


def _child(tmp_path, kind, packet):
    env = subprocess_runner.worker_env({"AUTOCXWEBUI_DATA_DIR": str(tmp_path)})
    return subprocess.run([sys.executable, "-B", paths.WORKER_RUNNER, kind], input=packet,
                          cwd=tmp_path, env=env, capture_output=True, timeout=25, check=False,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


@pytest.mark.parametrize("kind", ["sync", "task", "catalog", "session", "invalid"])
def test_malformed_worker_input_exits_without_echoing_credentials(tmp_path, kind):
    result = _child(tmp_path, kind, b'{"password":"private-test"}')
    assert result.returncode == 2
    assert b"private-test" not in result.stderr + result.stdout
    assert b"Traceback" not in result.stderr


def test_real_worker_stops_before_login(tmp_path):
    signal = tmp_path / "control.json"
    storage.write_json(signal, {"command": "stop", "version": 1})
    job = {"task_id": "stopped", "username": "offline", "password": "private-test",
           "feature": "course_all", "control_path": str(signal), "log_dir": str(tmp_path)}
    result = _child(tmp_path, "task", encode_job(job))
    assert result.returncode == 3, result.stderr.decode("utf-8", "replace")
    events = [json.loads(line)["event"] for line in result.stdout.decode("utf-8").splitlines()]
    assert "task_stopped" in events and "login_started" not in events
    assert b"private-test" not in result.stderr + result.stdout
    assert not (tmp_path / "tasks").exists()
    assert b"private-test" not in (tmp_path / "stopped.log").read_bytes()


def test_atomic_write_permission_error_preserves_previous_and_cleans_temp(tmp_path, monkeypatch):
    path = tmp_path / "accounts.json"
    path.write_bytes(b"previous")
    replace = Mock(side_effect=PermissionError("sharing violation"))
    monkeypatch.setattr(storage.os, "replace", replace)
    monkeypatch.setattr(storage.time, "sleep", lambda _: None)
    with pytest.raises(PermissionError):
        storage.atomic_write(path, b"next", durable=True)
    assert replace.call_count == 4
    assert path.read_bytes() == b"previous"
    assert list(tmp_path.iterdir()) == [path]


def test_command_versions_are_serialized_and_stop_is_final(sandbox):
    task = "control"
    with ThreadPoolExecutor(5) as pool:
        versions = list(pool.map(lambda _: control.ensure_run(task)["version"], range(15)))
    assert sorted(versions) == list(range(1, 16))
    state = runtime.ControlState(paths.control_path(task))
    control.write_command(task, control.STOP)
    with pytest.raises(runtime.StopRequested):
        state.check()
    control.ensure_run(task)
    assert state.command == "stop"


def test_multiple_threads_emit_one_pause_and_one_resume(sandbox):
    task = "shared"
    control.write_command(task, control.PAUSE)
    paused = threading.Event()
    events = []

    def record(name, *args, **kwargs):
        events.append(name)
        if name == "paused":
            paused.set()

    state = runtime.ControlState(paths.control_path(task), sink=Mock(emit=record), poll_interval=0.01)
    with ThreadPoolExecutor(4) as pool:
        futures = [pool.submit(state.check) for _ in range(4)]
        try:
            assert paused.wait(2)
        finally:
            control.write_command(task, control.RUN)
        for future in futures:
            future.result(timeout=3)
    assert events == ["paused", "resumed"]


def test_pause_repeated_between_polls_acknowledges_latest_version(sandbox, monkeypatch):
    task = "repeat-between-polls"
    first = control.write_command(task, control.PAUSE)
    sink = Mock()
    state = runtime.ControlState(paths.control_path(task), sink=sink)
    expected = [("paused", first["version"])]

    def switch(_):
        if len(expected) == 1:
            control.write_command(task, control.RUN)
            signal = control.write_command(task, control.PAUSE)
            expected.append(("paused", signal["version"]))
        else:
            assert len(expected) == 2
            signal = control.write_command(task, control.RUN)
            expected.append(("resumed", signal["version"]))

    monkeypatch.setattr(runtime.time, "sleep", switch)
    state.check()
    assert [(call.args[0], call.kwargs["payload"]["control_version"])
            for call in sink.emit.call_args_list] == expected
