"""多任务调度、批量日志和中断恢复的故障注入测试。"""

import json
import os
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

import pytest

from app import control, events, paths, settings
from app.database import Database
from app.task_manager import RunningTask, TaskManager


@pytest.fixture
def manager(sandbox):
    db = Database()
    try:
        yield TaskManager(db, events.EventHub())
    finally:
        db.close()


def _add(manager, task_id, *, account="a", status="running", order=1):
    return manager.db.create_task({"id": task_id, "account_id": account, "feature": "course_all",
                                   "status": status, "created_at": order})


def _send(manager, task, name, payload=None, **fields):
    manager._handle_line(task, "a", json.dumps({"task_id": task, "event": name, "payload": payload, **fields}))


def test_interleaved_tracebacks_and_private_result_are_isolated(manager):
    for task in ("left", "right"):
        _add(manager, task)
        manager._handle_line(task, "a", "Traceback (most recent call last):")
    manager._handle_line("left", "a", "LeftError: password=hidden-test")
    manager._handle_line("right", "a", "RightError: timeout")
    _send(manager, "left", "session_result", {"value": "private-result"})
    for task in ("right", "left"):
        manager._flush_traceback(task, "a")
        messages = [row["message"] for row in manager.db.list_events(task) if row["stage"] == "raw"]
        assert len(messages) == 1
        assert ("LeftError" in messages[0]) == (task == "left")
        assert ("RightError" in messages[0]) == (task == "right")
    assert manager._streams == {}
    for content in (manager.hub.replay_since(0), manager.db.recent_events()):
        assert "private-result" not in str(content) and "hidden-test" not in str(content)


def test_interleaved_work_progress_and_commit_before_sse(manager, monkeypatch):
    observed = []
    original = manager.hub.publish

    def publish(item):
        if item["event"] == "task_succeeded":
            observed.append(manager.db.get_task(item["task_id"])["status"])
        original(item)

    monkeypatch.setattr(manager.hub, "publish", publish)

    def job(index):
        task = f"job-{index}"
        _add(manager, task)
        _send(manager, task, "work_plan", {"units": [{"id": task, "name": task}], "sealed": True})
        for value in range(12):
            _send(manager, task, "work_progress", {"id": task, "current": value})
        _send(manager, task, "work_result", {"id": task, "status": "succeeded"})
        _send(manager, task, "task_succeeded", {"stats": {"success": 1}})
        _send(manager, task, "work_progress", {"id": task, "current": 0})
        manager._flush_traceback(task, "a")
        stats = json.loads(manager.db.get_task(task)["stats_json"])
        unit = stats["work"]["units"][task]
        assert unit["status"] == "succeeded" and unit["current"] == 11
        assert stats["success"] == 1 and stats["work"]["sealed"]

    with ThreadPoolExecutor(6) as pool:
        list(pool.map(job, range(12)))
    assert observed == ["succeeded"] * 12
    keys = [item["id"] for item in manager.hub.replay_since(0)]
    assert keys == sorted(set(keys))


def test_illegal_transition_strict_mode_does_not_overwrite_database(manager, monkeypatch):
    _add(manager, "guard", status="loading_courses")
    monkeypatch.setenv("TASK_STATE_GUARD_STRICT", "1")
    _send(manager, "guard", "login_started", stage="login")
    assert manager.db.get_task("guard")["status"] == "loading_courses"
    assert "已拦截" in manager.db.list_events("guard")[0]["message"]


def test_non_string_event_and_invalid_counters_do_not_break_next_line(manager):
    _add(manager, "bad")
    _send(manager, "bad", ["work_result"], stage={"bad": True}, message=2)
    _send(manager, "bad", "work_plan", {"units": 123})
    _send(manager, "bad", "exam_stats", {"questions": "unknown", "submit_fail": 2})
    _send(manager, "bad", "task_failed", {"stats": "invalid"}, message="可读取下一条")
    row = manager.db.get_task("bad")
    assert row["error"] == "可读取下一条"
    assert json.loads(row["stats_json"])["submit_fail"] == 2


def test_failed_event_transaction_keeps_buffer_and_rolls_back_task(manager, monkeypatch):
    _add(manager, "transaction")
    db = manager.db
    _send(manager, "transaction", "log", message="buffered")
    original = db._insert_events

    def fail_after_insert(rows):
        original(rows)
        raise sqlite3.OperationalError("simulated full disk")

    with monkeypatch.context() as patch:
        patch.setattr(db, "_insert_events", fail_after_insert)
        with pytest.raises(sqlite3.OperationalError):
            _send(manager, "transaction", "task_succeeded")
        with pytest.raises(sqlite3.OperationalError):
            db.flush_events()
        assert db.task_for_event("transaction")["status"] == "running"
        assert len(db._event_buffer) == 1
    _send(manager, "transaction", "task_failed", message="recovered")
    assert [r["event"] for r in db.list_events("transaction")] == ["log", "task_failed"]
    assert db.get_task("transaction")["status"] == "failed"


def test_recovery_uses_existing_stop_channel_without_touching_reused_pid(manager, monkeypatch):
    task = "b" * 32
    _add(manager, task)
    manager.db.update_task(task, pid=os.getpid())
    control.ensure_run(task)
    probe = Mock(side_effect=AssertionError("must never send a signal to a stored PID"))
    monkeypatch.setattr(os, "kill", probe)
    stale = [Path(paths.TASK_DIR) / name for name in
             (f"sync-{task}.json", f"session-{task}.json.tmp", f"catalog-{task}-123-work.json")]
    unrelated = Path(paths.CONTROL_DIR) / "notes.json"
    for file in [*stale, unrelated]:
        file.write_text("{}", encoding="utf-8")
    manager._purge_stale_files(manager._recover_interrupted())
    assert control.read_command(task)["command"] == "stop"
    assert all(not file.exists() for file in stale) and unrelated.exists()
    assert manager.db.get_task(task)["status"] == "interrupted"
    probe.assert_not_called()


def test_scheduler_does_not_skip_next_page_as_queue_shrinks(manager, monkeypatch):
    settings.save({"scheduler": {"max_active_workers": 3}})
    for index in range(200):
        _add(manager, f"a-{index}", status="pending", order=index + 1)
    _add(manager, "b", account="b", status="pending", order=201)
    _add(manager, "c", account="c", status="pending", order=202)
    launched = []

    def launch(row):
        launched.append(row["id"])
        manager.db.set_task_status(row["id"], "starting")

    monkeypatch.setattr(manager, "_launch_pending", launch)
    manager._tick()
    assert launched == ["a-0", "b", "c"]


def test_schedule_race_and_nonfinite_timestamps(manager, monkeypatch):
    queued = _add(manager, "future", status="pending")
    launch = Mock()
    monkeypatch.setattr(manager, "_launch_pending", launch)
    manager.schedule("future", time.time() + 600)
    manager._launch(queued)
    launch.assert_not_called()
    for value in (float("nan"), float("inf"), -1):
        with pytest.raises(ValueError):
            manager.schedule("future", value)


def test_pruning_does_not_wait_for_monitor_that_still_needs_scheduler_lock(manager):
    monitor = Mock()
    monitor.is_alive.return_value = True
    process = Mock()
    process.poll.return_value = 0
    handle = RunningTask("waiting", process, monitor)
    manager._running["waiting"] = handle
    manager._prune_finished()
    monitor.join.assert_not_called()
    assert manager._running.get("waiting") is handle
    monitor.is_alive.return_value = False
    manager._prune_finished()
    assert "waiting" not in manager._running


def test_monitor_read_failure_is_not_a_success(manager):
    _add(manager, "broken")
    proc = Mock()
    proc.stdout.readline.side_effect = OSError("password=test-only")
    proc.poll.return_value = 0
    manager._monitor("broken", proc)
    row = manager.db.get_task("broken")
    assert row["status"] == "failed" and "监控线程" in row["error"]
    assert "test-only" not in str(manager.db.list_events("broken"))


@pytest.mark.parametrize("invalid", [
    "", "{", "[]", "null", '{"selection":"selected"}',
    '{"selection":{"mode":"selected","ids":[]}}',
    '{"selection":{"ids":["unit"]}}',
    '{"selection":{"mode":"all","ids":["unit"]}}',
    '{"selection":{"selected_ids":["unit"]}}',
    '{"download":{"chapters":["unit"]}}',
    '{"download":{"scope":"all","chapters":["unit"]}}',
    '{"advanced":{"request_delay":NaN}}',
])
def test_invalid_snapshot_never_launches_or_retries_with_default_scope(manager, monkeypatch, invalid):
    from app import accounts, task_manager

    key = accounts.create_account("13800006689", "isolated")["id"]
    row = _add(manager, "bad-params", account=key, status="pending")
    manager.db._execute("UPDATE tasks SET params_json=? WHERE id=?", (invalid, row["id"]))
    spawn = Mock()
    monkeypatch.setattr(task_manager, "spawn", spawn)
    manager._launch(row)
    spawn.assert_not_called()
    failed = manager.db.get_task(row["id"])
    assert failed["status"] == "failed"
    assert "任务参数" in failed["error"]
    with pytest.raises(ValueError, match="任务参数"):
        manager.retry_task(row["id"])
    assert not manager.db.active_task_ids()


def test_dead_monitor_retains_stop_and_slot_until_worker_exit(manager, monkeypatch):
    from app import task_manager

    _add(manager, "unconfirmed")
    control.ensure_run("unconfirmed")
    process = Mock()
    process.stdout.readline.side_effect = OSError("monitor failed")
    process.poll.return_value = None
    monitor = Mock()
    monitor.is_alive.return_value = False
    handle = RunningTask("unconfirmed", process, monitor)
    handle.status = "running"
    handle.account_id = "a"
    manager._running["unconfirmed"] = handle
    monkeypatch.setattr(task_manager, "wait_exit", lambda *args, **kwargs: -1)
    manager._monitor(handle.task_id, process)
    assert control.read_command(handle.task_id)["command"] == "stop"
    assert manager.db.get_task(handle.task_id)["status"] == "stopping"
    assert manager._busy_accounts() == {"a"}
    process.poll.return_value = 0
    manager._prune_finished()
    assert not manager._busy_accounts()
    assert not control.read_command(handle.task_id)
    assert manager.db.get_task(handle.task_id)["status"] == "failed"


@pytest.mark.parametrize("params", [
    {"selection": ["test"]}, {"selection": {"ids": ["test"]}}, {"advanced": 42},
    {"exam": "invalid"}, {"answer": None},
    {"selection": {"mode": "all", "ids": ["test"]}},
    {"selection": {"selected_ids": ["test"]}}, {"selections": {"ids": ["test"]}},
    {"exam": {"link": "internal-test-credential"}},
])
def test_malformed_request_does_not_expand_scope(app_client, params):
    from app import accounts

    key = accounts.create_account("13800006680", "isolated")["id"]
    response = app_client.post("/api/runs", json={
        "feature": "exam", "targets": [{"course_id": "c", "class_id": "k", "account_id": key}],
        "params": params,
    })
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_request"


def _running_handle(manager, task_id, status, account):
    _add(manager, task_id, account=account, status=status)
    handle = RunningTask(task_id, Mock(), Mock())
    handle.status = status
    handle.account_id = account
    handle.process.poll.return_value = None
    manager._running[task_id] = handle
    control.write_command(task_id, control.PAUSE if status == "paused" else control.RUN)
    return handle


def test_pausing_retains_account_and_late_confirmation_cannot_release_slot(manager, monkeypatch):
    _running_handle(manager, "current", "running", "a")
    _add(manager, "other", account="a", status="pending")
    launch = Mock()
    monkeypatch.setattr(manager, "_launch", launch)
    manager.pause("current")
    first = control.read_command("current")["version"]
    manager._tick()
    launch.assert_not_called()
    assert manager.snapshot()["busy"] == 1
    manager.resume("current")
    resume = control.read_command("current")["version"]
    _send(manager, "current", "paused", {"control_version": first})
    assert manager.db.get_task("current")["status"] == "running"
    manager.pause("current")
    last = control.read_command("current")["version"]
    _send(manager, "current", "resumed", {"control_version": resume})
    _send(manager, "current", "paused", {"control_version": first})
    assert manager.db.get_task("current")["status"] == "pausing"
    assert manager._busy_accounts() == {"a"}
    _send(manager, "current", "paused", {"control_version": last})
    assert manager._busy_accounts() == set()
    manager._tick()
    assert launch.call_count == 1 and launch.call_args.args[0]["id"] == "other"


def test_resume_validates_available_slots_and_account_before_sending_command(manager, monkeypatch):
    _running_handle(manager, "paused", "paused", "a")
    _running_handle(manager, "busy", "running", "a")
    signal = control.read_command("paused")
    with pytest.raises(ValueError, match="同一账号"):
        manager.resume("paused")
    assert control.read_command("paused") == signal
    assert manager.db.get_task("paused")["status"] == "paused"
    manager._running.pop("busy")
    _running_handle(manager, "another", "running", "b")
    monkeypatch.setattr(settings, "resolve", lambda path, fallback=None: 1)
    with pytest.raises(ValueError, match="并发上限"):
        manager.resume("paused")
    assert control.read_command("paused") == signal
    manager._running.pop("another")
    assert manager.resume("paused")["status"] == "running"
    assert manager.snapshot()["busy"] == 1


def test_parallel_resume_same_account_grants_only_one_slot(manager):
    tasks = [f"paused-{index}" for index in range(8)]
    for task in tasks:
        _running_handle(manager, task, "paused", "a")
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda task: manager.control_many([task], "resume"), tasks))
    assert sum(result["accepted"] for result in results) == 1
    assert sum(control.read_command(task)["command"] == control.RUN for task in tasks) == 1
    assert manager.snapshot()["busy"] == 1


def test_shutdown_signal_cannot_be_replaced_with_continue(manager):
    _running_handle(manager, "paused", "paused", "a")
    manager.request_shutdown()
    with pytest.raises(ValueError, match="正在退出"):
        manager.resume("paused")
    assert control.read_command("paused")["command"] == control.STOP


def test_stop_pending_commits_event_and_terminal_state_together_without_signal(manager, monkeypatch):
    _add(manager, "queued", status="pending")
    delivered = []
    monkeypatch.setattr(manager.hub, "publish", lambda record: delivered.append(
        (record["event"], manager.db.task_for_event("queued")["status"])))
    manager.stop("queued")
    assert delivered == [("stop_requested", "stopped")]
    assert control.read_command("queued") == {}
