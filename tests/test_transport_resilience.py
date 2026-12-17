"""平台错误和并发中止。所有请求均为本地替身。"""

import io
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests

from courseark import runtime
from courseark.context import current, execution_scope
from courseark.errors import AntispiderException, LoginException, NetworkException, RateLimitException, RequestException
from courseark.execution.chapters import CourseTasks
from courseark.execution.video import VideoBatch
from courseark.platform import http

URL = "https://example.invalid/course?token=test-secret&other=private-query"


def _response(code=200, body="ok", url=URL):
    return SimpleNamespace(status_code=code, text=body, url=url)


@pytest.fixture
def client(monkeypatch, sandbox):
    handle = http.get_client()
    monkeypatch.setattr(handle, "_throttle", Mock())
    monkeypatch.setattr(runtime, "sleep", Mock())
    return handle


def test_one_client_is_created_per_scope_even_with_simultaneous_access(monkeypatch):
    original = http.RequestClient
    init = Mock(side_effect=original)
    monkeypatch.setattr(http, "RequestClient", init)
    barrier = threading.Barrier(8, timeout=4)

    def get():
        barrier.wait()
        return http.get_client()

    with ThreadPoolExecutor(8) as pool:
        futures = [pool.submit(copy_context().run, get) for _ in range(8)]
        assert len({id(f.result()) for f in futures}) == 1
    assert init.call_count == 1


def test_retry_read_is_bounded_interruptible_and_logged_without_query(client, monkeypatch):
    sequence = Mock(side_effect=[_response(502), requests.ReadTimeout("private-query"), _response()])
    monkeypatch.setattr(client.session, "get", sequence)
    stream = io.StringIO()
    current().sink = runtime.EventSink("http", stream)
    assert client.get(URL) == "ok"
    assert sequence.call_count == 3
    assert [call.args[0] for call in runtime.sleep.call_args_list] == [5, 10]
    assert "private-query" not in stream.getvalue()
    assert "test-secret" not in stream.getvalue()


@pytest.mark.parametrize(("exc", "expected", "category"), [
    (requests.ConnectionError("getaddrinfo failed"), 2, "DNS"),
    (requests.exceptions.SSLError("SSLEOFError"), 1, "TLS"),
    (requests.ConnectionError("Connection reset by peer"), 4, "重置"),
    (requests.ReadTimeout("read timeout"), 4, "超时"),
])
def test_transient_and_persistent_network_errors(client, monkeypatch, exc, expected, category):
    fake = Mock(side_effect=exc)
    monkeypatch.setattr(client.session, "get", fake)
    output = io.StringIO()
    current().sink = runtime.EventSink("net", stream=output)
    with pytest.raises(type(exc)):
        client.get(URL)
    assert fake.call_count == expected
    assert category in output.getvalue()


@pytest.mark.parametrize("error", [requests.ConnectTimeout(), requests.ReadTimeout(),
                                   requests.ConnectionError("connection aborted")])
def test_post_never_replayed_on_connection_failure(client, monkeypatch, error):
    post = Mock(side_effect=error)
    monkeypatch.setattr(client.session, "post", post)
    with pytest.raises(type(error)):
        client.post(URL, data={"password": "test-secret"})
    assert post.call_count == 1 and post.call_args.kwargs["allow_redirects"] is False
    assert client.session.get_adapter(URL).max_retries.total == 0
    runtime.sleep.assert_not_called()


@pytest.mark.parametrize("code", [307, 308, 500, 503])
def test_post_rejected_without_redirect_or_replay(client, monkeypatch, code):
    post = Mock(return_value=_response(code))
    monkeypatch.setattr(client.session, "post", post)
    with pytest.raises(RequestException):
        client.post(URL)
    post.assert_called_once()
    runtime.sleep.assert_not_called()


@pytest.mark.parametrize(("response", "error"), [
    (_response(202), AntispiderException), (_response(403), AntispiderException),
    (_response(403, "captcha"), AntispiderException),
    (_response(200, "antispiderShowVerify"), AntispiderException),
    (_response(401), LoginException), (_response(429), RateLimitException),
    (_response(200, "<form>登录<input type='password'></form>"), LoginException),
    (_response(200, url="https://passport.chaoxing.com/login"), LoginException),
])
def test_denial_or_login_page_never_reaches_content_parser(client, response, error, monkeypatch):
    fake = Mock(return_value=response)
    monkeypatch.setattr(client.session, "get", fake)
    with pytest.raises(error):
        client.get(URL)
    fake.assert_called_once()
    runtime.sleep.assert_not_called()


def test_chapter_discovery_stops_on_first_manual_verification(monkeypatch):
    chapter = CourseTasks.__new__(CourseTasks)
    chapter.user = SimpleNamespace(headers={})
    chapter.class_id, chapter.course_id, chapter.cpi = "class", "course", "cpi"
    fake = Mock(side_effect=['<input id="cardcount" value="3">', AntispiderException()])
    monkeypatch.setattr("courseark.execution.chapters.doGet", fake)
    with pytest.raises(AntispiderException):
        chapter.deal_chapter({"knowledge_id": "id"})
    assert fake.call_count == 2


def test_verification_during_playback_is_not_retried_or_replaced_by_fallback(monkeypatch):
    video = Mock()
    video.name = "example"
    video.attachment = {}
    video.get_status.return_value = {"duration": 60, "dtoken": "private"}
    read = Mock(side_effect=AntispiderException())
    monkeypatch.setattr("courseark.execution.video.doGet", read)
    with pytest.raises(AntispiderException):
        VideoBatch(Mock(headers={}), None, Mock()).batch_run_videos([{"video": video, "mode": "real_time"}], 1)
    assert video.get_status.call_count == 1 and read.call_count == 1
    video.do_finish.side_effect = LoginException("登录失效")
    with pytest.raises(LoginException):
        VideoBatch(None, None, Mock()).batch_run_videos([{"video": video}], 1)
    assert video.get_status.call_count == 1


def test_parallel_network_breaker_does_not_enqueue_remaining_course(monkeypatch):
    calls = []
    stream = io.StringIO()

    def fail(video, *args):
        calls.append(video.name)
        video.last_error = "网络连接失败：无法解析学习通域名（DNS 失败）"
        return False

    monkeypatch.setattr(VideoBatch, "run_video", staticmethod(fail))
    monkeypatch.setattr(runtime, "sleep", lambda *_: None)
    tasks = [{"video": SimpleNamespace(name=str(i)), "mode": "real_time"} for i in range(100)]
    with execution_scope(sink=runtime.EventSink("parallel", stream=stream)):
        with pytest.raises(NetworkException, match="DNS"):
            VideoBatch(None, None, Mock()).batch_run_videos(tasks, 3)
    assert 3 <= len(set(calls)) <= 5
    assert all(calls.count(name) <= 2 for name in set(calls))
    events = [json.loads(line) for line in stream.getvalue().splitlines()]
    assert all(record["task_id"] == "parallel" for record in events)
    assert sum(record["event"] == "work_result" for record in events) == 3
    assert not any(t.name.startswith("course-video") for t in threading.enumerate())
