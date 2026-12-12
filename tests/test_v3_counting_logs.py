"""任务点计数与日志文件的行为测试（v3.0.0 修复：计数不实时、假进行中、日志空文件）。"""

import io
import json
import sqlite3

import pytest


class RecordingSink:
    def __init__(self):
        self.events = []

    def emit(self, event, message="", level="info", stage="", payload=None):
        self.events.append({"event": event, "message": message, "level": level,
                            "stage": stage, "payload": payload or {}})

    def progress_payloads(self):
        return [item["payload"] for item in self.events if item["event"] == "task_progress"]


def test_event_sink_writes_redacted_task_log(tmp_path):
    from core import runtime

    log_path = tmp_path / "task.log"
    stream = io.StringIO()
    sink = runtime.EventSink(task_id="t", stream=stream, file_path=str(log_path))
    sink.emit("log", "GET https://example/x?enc=sig-secret&playingTime=60 password=s3cret",
              level="warning", stage="video")
    sink.close()

    file_text = log_path.read_text(encoding="utf-8")
    assert "sig-secret" not in file_text and "s3cret" not in file_text
    assert "playingTime=60" in file_text
    assert "WARNING" in file_text and "video" in file_text
    assert json.loads(stream.getvalue().strip())["message"]


def test_event_sink_file_failure_does_not_break_events(tmp_path):
    from core import runtime

    sink = runtime.EventSink(task_id="t", stream=io.StringIO(),
                             file_path=str(tmp_path / "no-such-dir" / "deep" / "t.log"))
    # 目录可以自动创建；再模拟写入失败：把目标换成目录路径
    sink._file_path = str(tmp_path)  # 目录不能作为文件打开
    sink.emit("log", "仍然要进入事件流")
    assert "仍然要进入事件流" in sink._stream.getvalue()
    sink.close()


def test_stats_ui_reports_each_completion_in_order():
    from worker.runner import TaskStatsUI

    sink = RecordingSink()
    ui = TaskStatsUI(sink)

    ui.count_success()
    assert sink.progress_payloads()[-1]["success"] == 1
    ui.count_success(2)
    ui.count_failed()
    ui.task_already_done("旧任务点", "video")
    ui.count_skipped()
    last = sink.progress_payloads()[-1]
    assert last["success"] == 3 and last["failed"] == 1
    assert last["already_done"] == 1 and last["skipped"] == 1

    ui.record_exam_result(10, 4, 3, 1, 9, 1)
    last = sink.progress_payloads()[-1]
    assert last["questions"] == 10 and last["submit_ok"] == 9
    assert ui.stats["success"] == 3


def test_deal_video_counts_ui_per_video(monkeypatch):
    from unittest.mock import Mock

    from functions.deal_video import DealVideo

    class FakeVideo:
        def __init__(self, name, ok=True):
            self.name = name
            self.do_finish = lambda: ok

    ui = RecordingSink()
    ui.count_success = lambda n=1: ui.emit("count", payload={"success": n})
    ui.count_failed = lambda n=1: ui.emit("count", payload={"failed": n})
    ui.count_skipped = lambda n=1: ui.emit("count", payload={"skipped": n})

    good = FakeVideo("视频一")
    DealVideo(None, None, Mock(), ui).batch_run_videos(
        [{"video": good, "mode": "instant"}], 1)
    assert {"success": 1} in [item["payload"] for item in ui.events if item["event"] == "count"]

    bad = FakeVideo("视频二", ok=False)
    monkeypatch.setattr(DealVideo, "run_video", staticmethod(lambda *a, **k: False))
    ui2 = RecordingSink()
    ui2.count_failed = lambda n=1: ui2.emit("count", payload={"failed": n})
    DealVideo(None, None, Mock(), ui2).batch_run_videos(
        [{"video": bad, "mode": "instant"}], 1)
    assert {"failed": 1} in [item["payload"] for item in ui2.events if item["event"] == "count"]


def test_course_execution_counts_on_completion_without_double_report(monkeypatch):
    from functions import course_execution as module

    emitted = []
    monkeypatch.setattr(
        module.runtime, "emit",
        lambda event, message="", **k: emitted.append((event, k.get("payload", {})))
    )

    class FakeUI:
        def __init__(self):
            self.success = self.failed = 0

        def count_success(self, n=1):
            self.success += n

        def count_failed(self, n=1):
            self.failed += n

        def count_skipped(self, n=1):
            pass

        def task_already_done(self, *a):
            pass

        def record_course_result(self, *a, **k):  # 不应再被调用
            raise AssertionError("收尾不应再一次性补报")

    class FakeVideo:
        def __init__(self, *a, **k):
            self.name = k.get("name", "")
            self.work_unit_id = ""

    class FakeDealVideo:
        def __init__(self, user, course, log, ui=None):
            self.ui = ui

        def batch_run_videos(self, tasks, workers):
            return {"success": 0, "failed": 0}

    class Handler:
        course = type("C", (), {"if_open": True, "course_name": "课程"})()
        course_id = class_id = cpi = "x"
        user = type("U", (), {"headers": {}})()
        max_workers = 1
        video_mode = "instant"
        mission_list = []
        dark = 0
        antispider_blocked = False
        log = type("L", (), {"warning": lambda *a, **k: None,
                             "info": lambda *a, **k: None,
                             "success": lambda *a, **k: None,
                             "error": lambda *a, **k: None})()

        def __init__(self):
            self.ui = FakeUI()

        def _study_empty_page(self, chapter):
            return True

    monkeypatch.setattr(module, "Video", FakeVideo)
    monkeypatch.setattr("functions.deal_video.DealVideo", FakeDealVideo)
    execution = module.CourseExecution(Handler())
    monkeypatch.setattr(execution, "discover", lambda: None)
    execution.jobs = [
        {"id": "v1", "name": "视频一", "kind": "video", "media": {"job": True},
         "defaults": {}, "chapter": {}},
        {"id": "c1", "name": "章节", "kind": "chapter", "media": None, "defaults": {},
         "chapter": {"_not_open": True}},
    ]
    stats = execution.run()

    started = [payload.get("id") for event, payload in emitted if event == "work_started"]
    assert started == ["c1"]  # 视频只是入队，不能在发现阶段就标「进行中」
    assert execution.handler.ui.failed == 1 and execution.handler.ui.success == 0
    assert stats["chapters"] == 0


def test_network_errors_become_actionable_messages():
    from core.exceptions import is_dns_error, is_network_error, network_error_message

    raw = ("HTTPSConnectionPool(host='passport2.chaoxing.com', port=443): Max retries exceeded "
           "with url: /fanyalogin (Caused by NameResolutionError(\"Failed to resolve "
           "'passport2.chaoxing.com' ([Errno 11002] getaddrinfo failed)\"))")
    assert is_network_error(raw) and is_dns_error(raw)
    message = network_error_message(raw)
    assert "网络连接失败" in message and "DNS" in message
    assert "检查网络" in message and "getaddrinfo" not in message

    timeout = Exception("HTTPSConnectionPool(host='mooc1.chaoxing.com', port=443): Read timed out")
    assert is_network_error(timeout)
    assert "网络连接失败" in network_error_message(timeout)

    # 实机 19:36 的 TLS 断连同样属于可重试的网络错误
    ssl_error = Exception("SSLError(SSLEOFError(8, '[SSL: UNEXPECTED_EOF_WHILE_READING] "
                          "EOF occurred in violation of protocol (_ssl.c:1081)'))")
    assert is_network_error(ssl_error)
    # 平台正常但未确认完成，不是网络错误，不能被当成网络中断停止任务
    assert not is_network_error(Exception("平台尚未确认视频任务点，请核对播放结果"))


def test_worker_humanizes_network_failure_for_ui():
    from worker.runner import humanize_error

    raw = ("HTTPSConnectionPool(host='passport2.chaoxing.com', port=443): Max retries exceeded "
           "with url: /fanyalogin (Caused by NameResolutionError(\"Failed to resolve "
           "'passport2.chaoxing.com' ([Errno 11002] getaddrinfo failed)\"))")
    message = humanize_error(Exception(raw))
    assert message.startswith("网络连接失败") and "DNS" in message
    assert "getaddrinfo" not in message and "HTTPSConnectionPool" not in message
    assert humanize_error(Exception("登录失败: 密码错误")) == "登录失败: 密码错误"


def test_deal_video_retries_once_after_transient_network_failure(monkeypatch):
    """实机出现过单次 DNS 抖动、下一条视频立即成功：应重试一次而不是直接记失败。"""
    from unittest.mock import Mock

    from core.exceptions import network_error_message
    from functions.deal_video import DealVideo

    raw = ("HTTPSConnectionPool(host='mooc1-1.chaoxing.com', port=443): Max retries exceeded "
           "(Caused by NameResolutionError(\"Failed to resolve 'mooc1-1.chaoxing.com' "
           "([Errno 11002] getaddrinfo failed)\"))")
    calls = []

    class FakeVideo:
        name = "视频一"
        work_unit_id = "v1"
        last_error = ""
        skipped = False

    def fake_run_video(video, user, log, *args, **kwargs):
        calls.append(video.name)
        if len(calls) == 1:
            video.last_error = network_error_message(raw)
            return False
        video.last_error = ""
        return True

    class UI:
        success = 0

        def count_success(self, n=1):
            self.success += n

        def count_failed(self, n=1):
            pass

        def count_skipped(self, n=1):
            pass

    monkeypatch.setattr(DealVideo, "run_video", staticmethod(fake_run_video))
    monkeypatch.setattr("functions.deal_video.runtime.sleep", lambda seconds: None)
    ui = UI()
    stats = DealVideo(None, None, Mock(), ui).batch_run_videos(
        [{"video": FakeVideo(), "mode": "real_time"}], 1)
    assert len(calls) == 2
    assert stats["success"] == 1 and stats["failed"] == 0
    assert ui.success == 1


def test_deal_video_aborts_serial_batch_after_repeated_network_failures(monkeypatch):
    """单次重试后仍连续失败 3 个：停止后续刷取，不再把剩余视频逐个记成失败。"""
    from unittest.mock import Mock

    from core.exceptions import NetworkException, network_error_message
    from functions.deal_video import DealVideo

    calls = []
    raw = ("HTTPSConnectionPool(host='mooc1-1.chaoxing.com', port=443): Max retries exceeded "
           "(Caused by NameResolutionError(\"Failed to resolve 'mooc1-1.chaoxing.com' "
           "([Errno 11002] getaddrinfo failed)\"))")

    class FakeVideo:
        def __init__(self, name):
            self.name = name
            self.work_unit_id = name
            self.last_error = ""
            self.skipped = False

    def fake_run_video(video, user, log, *args, **kwargs):
        calls.append(video.name)
        video.last_error = network_error_message(raw)
        return False

    class UI:
        def __init__(self):
            self.failed = 0

        def count_failed(self, n=1):
            self.failed += n

        def count_success(self, n=1):
            pass

        def count_skipped(self, n=1):
            pass

    monkeypatch.setattr(DealVideo, "run_video", staticmethod(fake_run_video))
    monkeypatch.setattr("functions.deal_video.runtime.sleep", lambda seconds: None)
    ui = UI()
    tasks = [{"video": FakeVideo(f"视频{i}"), "mode": "real_time"} for i in range(5)]
    with pytest.raises(NetworkException) as caught:
        DealVideo(None, None, Mock(), ui).batch_run_videos(tasks, 1)

    # 前 3 个视频各重试一次后仍失败；线程池可能已领到下一个任务，但结果不再计入
    assert len(calls) >= 6, calls
    assert ui.failed == 3
    assert "DNS" in str(caught.value)
    assert "已停止后续刷取" in str(caught.value)


def test_live_activity_prefers_recent_playback_progress(sandbox, monkeypatch):
    from app import main
    from app.database import Database
    from app.events import EventHub
    from app.task_manager import TaskManager
    import json as _json
    import time as _time

    db = Database()
    try:
        now = _time.time()
        db.create_task({"id": "live-1", "account_id": "a", "feature": "course_all",
                        "status": "running", "params": {}, "course_name": "课程",
                        "created_at": now - 900})
        db.update_task("live-1", started_at=now - 900)
        db.add_event("live-1", "a", "work_result", "任务点已完成", stage="video",
                     payload={"id": "u1", "name": "第一讲", "status": "succeeded"},
                     ts=now - 600)
        db.add_event("live-1", "a", "work_progress", "正在播放", stage="video",
                     payload={"id": "u2", "name": "第二讲", "kind": "video",
                              "current": 300, "total": 600}, ts=now - 30)
        # manager._apply_event 不应把日志事件的 stage=log 覆盖任务阶段
        manager = TaskManager(db, EventHub())
        manager._handle_line("live-1", "a", _json.dumps(
            {"event": "log", "task_id": "live-1", "message": "debug", "stage": "log",
             "level": "debug", "payload": {}}))
        db.update_task("live-1", stage="video")
        row = db.get_task("live-1")
        live = main._live_view(row)
        assert live["activity"].startswith("正在播放")
        assert "第二讲" in live["activity"] and "300/600" in live["activity"]
        assert live["unit"]["label"] == "第二讲"
    finally:
        db.close()


def test_worker_runner_writes_task_log_file(tmp_path, monkeypatch):
    """runner.main 必须把任务日志真正写进 data/logs/<task_id>.log（此前是 0 字节）。"""
    import json as _json
    import sys as _sys

    from core import runtime
    from core.exceptions import LoginException
    from worker import runner

    task = {
        "task_id": "log-check-task",
        "feature": "course_all",
        "username": "13800000000",
        "password": "pwd",
        "account_label": "日志测试",
        "course_id": "c1",
        "class_id": "k1",
        "cpi": "",
        "course_name": "课程",
        "params": {"advanced": {"log_level": "INFO"}},
        "control_path": str(tmp_path / "control.json"),
        "task_dir": str(tmp_path),
        "log_dir": str(tmp_path / "logs"),
        "log_retention_days": 7,
    }
    task_file = tmp_path / "task.json"
    task_file.write_text(_json.dumps(task, ensure_ascii=False), encoding="utf-8")

    def fake_login(task, sink):
        sink.emit("login_started", "正在登录账号 138***0000", stage="login")
        raise LoginException("模拟登录失败")

    previous_sink = runtime._sink
    monkeypatch.setattr(runner, "login_and_load", fake_login)
    monkeypatch.setattr(runner, "setup_logging", lambda sink, task=None: None)
    monkeypatch.setattr(_sys, "argv", ["runner.py", str(task_file)])
    try:
        code = runner.main()
    finally:
        runtime.set_sink(previous_sink)

    log_path = tmp_path / "logs" / "log-check-task.log"
    assert code == 1
    text = log_path.read_text(encoding="utf-8")
    assert "正在登录账号" in text
    assert "登录失败" in text and "Worker 进程退出" in text
    assert "worker_started" not in text  # 文件只记人话，不写事件名
