"""章节测验的刷新、重试和提交边界。所有网络请求及等待均由替身接管。"""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests

from courseark import runtime
from courseark.errors import AntispiderException, LoginException, QuizStopped, RequestException
from courseark.platform import works
from courseark.platform.http import RequestClient, single_attempt_reads
from courseark.execution import course as course_flow, chapters, work as work_service, video as video_batch, quizzes
from courseark.execution.work import WorkService


def quiz(n, **extra):
    return dict(job=True, jobid=f"work-{n}", type="workid", enc="fresh",
                property={"name": f"测验{n}"}, **extra)


def planned(n=1):
    return {"id": f"ch:work-{n}", "name": f"测验{n}", "chapter": {"knowledge_id": "ch"},
            "media": quiz(n), "defaults": {"ktoken": "old"}, "kind": "work"}


@pytest.fixture
def flow(monkeypatch):
    chapter = {"knowledge_id": "ch", "available": True, "name": "刷新后"}
    course = SimpleNamespace(course_id="course", class_id="k", if_open=True, get_chapter=Mock(),
                             cpi="fresh", course_name="课程",
                             chapter_list=[{"child_chapter": [chapter]}])
    other = SimpleNamespace(course_id="course", class_id="other", course_name="课程")
    user = SimpleNamespace(headers={}, get_courses=Mock(), course_list=[other, course])
    handler = SimpleNamespace(course=SimpleNamespace(if_open=True), course_id="course", class_id="k",
                              ui=None, user=user,
                              log=Mock(), video_mode="video", max_workers=1, mission_list=[chapter],
                              deal_chapter=Mock(return_value=[{"attachments": [quiz(1), quiz(2)],
                                                              "defaults": {"ktoken": "fresh"}}]))
    events, waits = [], []
    monkeypatch.setattr(runtime, "emit", lambda event, message, **kwargs: events.append(
        (event, message, kwargs.get("payload", {}))))
    monkeypatch.setattr(runtime, "sleep", waits.append)
    exam = Mock()
    exam.read_work.return_value = {"questions": ["test"]}
    exam.answer_prepared.return_value = {"questions": 1, "submit_ok": 1}
    monkeypatch.setattr(work_service, "WorkService", Mock(return_value=exam))
    monkeypatch.setattr(course_flow, "Video", Mock())
    video = Mock(return_value={"success": 1, "failed": 0})
    monkeypatch.setattr(video_batch, "VideoBatch", Mock(return_value=SimpleNamespace(batch_run_videos=video)))
    work = Mock()
    work.return_value.do_finish.return_value = True
    monkeypatch.setattr(course_flow, "Work", work)
    execution = course_flow.CourseExecution(handler)
    execution.discover = Mock()
    execution.jobs = [dict(planned(), id="video", kind="video"), planned(1), planned(2)]
    return SimpleNamespace(run=execution.run, execution=execution, handler=handler, exam=exam,
                           video=video, work=work, waits=waits, events=events, refresh=course.get_chapter)


def test_video_refresh_precedes_quiz_and_uses_new_card_for_confirmation(flow):
    order = Mock()
    for name, fn in (("video", flow.video), ("courses", flow.handler.user.get_courses),
                     ("refresh", flow.refresh), ("cards", flow.handler.deal_chapter),
                     ("read", flow.exam.read_work), ("submit", flow.exam.answer_prepared)):
        order.attach_mock(fn, name)
    flow.handler.deal_chapter.return_value[0]["attachments"] = [quiz(2, isPassed=True), quiz(1)]
    result = flow.run()
    assert [c[0] for c in order.mock_calls] == ["video", "courses", "refresh", "cards", "read", "submit"]
    assert flow.handler.course is flow.exam.course and flow.exam.cpi == flow.handler.cpi == "fresh"
    assert flow.handler.deal_chapter.call_args.kwargs == {"strict": True}
    media, defaults, chapter = flow.exam.read_work.call_args.args
    assert (media["jobid"], defaults["ktoken"], chapter["name"]) == ("work-1", "fresh", "刷新后")
    flow.work.assert_called_once_with(media, {}, defaults, "course")
    assert (result["success"], result["already_done"]) == (2, 1)


def test_transient_read_refreshes_again_but_submits_once(flow):
    flow.execution.jobs = [planned()]
    flow.exam.read_work.side_effect = [requests.ReadTimeout("sensitive url"), {"questions": ["test"]}]
    flow.run()
    assert flow.waits == [2]
    assert [c.args[1]["ktoken"] for c in flow.exam.read_work.call_args_list] == ["old", "fresh"]
    assert flow.refresh.call_count == flow.exam.answer_prepared.call_count == 1
    assert len([e for e in flow.events if e[0] == "work_result"]) == 1
    assert "sensitive" not in str(flow.events)


def test_refresh_failure_stops_before_stale_quiz(flow):
    flow.refresh.side_effect = RequestException(SimpleNamespace(status_code=503, url="secret"))
    with pytest.raises(QuizStopped, match="刷新课程信息失败.*503") as caught:
        flow.run()
    assert flow.refresh.call_count == 2 and flow.waits == [2]
    assert "secret" not in str(caught.value)
    assert caught.value.info["remaining"] == 1
    flow.exam.read_work.assert_not_called()


def test_same_course_in_other_class_is_not_a_match(flow):
    flow.handler.user.course_list.pop()
    with pytest.raises(QuizStopped, match="原课程和班级"):
        flow.run()
    assert flow.handler.user.get_courses.call_count == 2
    flow.refresh.assert_not_called()
    flow.exam.read_work.assert_not_called()


def test_19_quizzes_denied_wait_once_no_detail_page_or_submission(flow, monkeypatch):
    flow.execution.jobs = [planned(i) for i in range(1, 20)]
    exam = WorkService.__new__(WorkService)
    exam.log, exam.headers, exam.cpi, exam.class_id, exam.course_id = Mock(), {}, "p", "k", "c"
    exam.font_decoder = Mock()
    flow.exam.read_work.side_effect = exam.read_work
    client = SimpleNamespace(needs_manual_verification=False, antispider_until=1128)
    monkeypatch.setattr(quizzes, "get_client", lambda: client)
    monkeypatch.setattr(quizzes, "time", SimpleNamespace(time=lambda: 1000, localtime=lambda t: t,
                                                          strftime=lambda fmt, t: "12:02:08"))
    get = Mock(side_effect=AntispiderException("private-url", "状态码403，被拒绝访问"))
    monkeypatch.setattr(works, "doGet", get)
    with pytest.raises(QuizStopped, match="读取测验题目失败.*HTTP 403") as caught:
        flow.run()
    assert flow.waits == [128]
    assert get.call_count == 2
    assert all(c.kwargs["url"].startswith(works.WORK_API_URL) for c in get.call_args_list)
    assert flow.refresh.call_count == 1
    assert caught.value.info["retried"] and caught.value.info["remaining"] == 18
    assert "private-url" not in str(caught.value)
    assert len([e for e in flow.events if e[0] == "work_started"]) == 1
    assert [e[2]["status"] for e in flow.events if e[0] == "work_result"] == ["blocked"]
    assert [e[2]["retry_at"] for e in flow.events if e[0] == "quiz_retry"] == [1128]
    flow.exam.answer_prepared.assert_not_called()


def test_second_403_after_recovery_does_not_restart_cooldown_loop(flow, monkeypatch):
    client = SimpleNamespace(needs_manual_verification=False, antispider_until=quizzes.time.time() + 120)
    monkeypatch.setattr(quizzes, "get_client", lambda: client)
    denied = AntispiderException(detail="状态码403，被拒绝访问")
    flow.exam.read_work.side_effect = [denied, {"questions": ["test"]}, denied]
    with pytest.raises(QuizStopped, match="测验2") as stopped:
        flow.run()
    assert not stopped.value.info["retried"]
    assert len(flow.waits) == 1
    assert flow.exam.answer_prepared.call_count == 1
    assert [e[2]["status"] for e in flow.events if e[0] == "work_result"] == ["succeeded", "blocked"]


def test_strict_chapter_read_propagates_error_without_nested_retries(flow, monkeypatch):
    get = Mock(side_effect=['<input id="cardcount" value="1">', requests.ReadTimeout()])
    monkeypatch.setattr(chapters, "doGet", get)
    handler = chapters.CourseTasks.__new__(chapters.CourseTasks)
    handler.course_id, handler.class_id, handler.cpi, handler.user = "c", "k", "p", flow.handler.user
    handler._safe_doGet = Mock(side_effect=AssertionError("unexpected nested retry"))
    with pytest.raises(requests.ReadTimeout):
        handler.deal_chapter({"knowledge_id": "ch"}, strict=True)
    assert get.call_count == 2 and not flow.waits


@pytest.mark.parametrize("status,body,url,expected", [
    (200, "<html></html>", "https://passport.chaoxing.com/login", LoginException),
    (403, "captcha", "https://example.invalid", AntispiderException),
    (202, "", "https://example.invalid", AntispiderException),
])
def test_verification_page_is_recognized_before_parsing(monkeypatch, status, body, url, expected):
    client = RequestClient()
    monkeypatch.setattr(client, "_note_antispider", Mock())
    rsp = SimpleNamespace(status_code=status, text=body, url=url)
    with pytest.raises(expected) as caught, single_attempt_reads():
        client._handle_response(rsp, "https://example.invalid", False)
    reason, delay = quizzes.read_failure(caught.value)
    assert "验证" in reason and delay is None


def test_validation_block_cancels_following_quizzes(flow):
    flow.exam.answer_prepared.return_value = {
        "questions": 1, "submit_ok": 0, "submit_error": "作业提交需要验证码", "stop_quizzes": True}
    with pytest.raises(QuizStopped, match="验证码") as caught:
        flow.run()
    assert caught.value.info["remaining"] == 1 and not flow.waits
    assert flow.exam.answer_prepared.call_count == 1
    flow.work.assert_not_called()


@pytest.mark.parametrize("error", [AntispiderException(detail="HTTP 403，平台要求人工验证"),
                                   AntispiderException(detail="状态码202"), LoginException("secret")])
def test_login_or_verification_does_not_retry(flow, error):
    flow.exam.read_work.side_effect = error
    with pytest.raises(QuizStopped, match="验证") as caught:
        flow.run()
    assert not caught.value.info["retried"] and not flow.waits
    assert "secret" not in str(caught.value)
    flow.exam.answer_prepared.assert_not_called()


def test_replaced_quiz_with_same_name_is_not_submitted(flow):
    flow.handler.deal_chapter.return_value = [{"attachments": [dict(quiz(1), jobid="work-new")]}]
    with pytest.raises(QuizStopped, match="测验已不在"):
        flow.run()
    assert flow.refresh.call_count == 2
    flow.exam.read_work.assert_not_called()


def test_stop_interrupts_retry(flow, monkeypatch):
    flow.refresh.side_effect = requests.Timeout()
    monkeypatch.setattr(runtime, "sleep", Mock(side_effect=runtime.StopRequested))
    with pytest.raises(runtime.StopRequested):
        flow.run()
    assert flow.refresh.call_count == 1
    flow.exam.read_work.assert_not_called()


def test_unconfirmed_submission_never_replays_the_quiz(flow):
    flow.execution.jobs = [planned()]
    flow.work.return_value.do_finish.return_value = False
    assert flow.run()["failed"] == 1
    assert flow.exam.answer_prepared.call_count == 1
    assert not flow.waits
    assert "答案已提交" in flow.events[-1][1]


@pytest.mark.parametrize("error", [requests.ReadTimeout(), requests.ConnectTimeout(), RequestException(
    SimpleNamespace(status_code=404, history=[302]), 1)])
def test_uncertain_post_outcome_never_resubmits(monkeypatch, error):
    post = Mock(side_effect=error)
    monkeypatch.setattr(work_service, "doPost", post)
    with pytest.raises(type(error)):
        WorkService.__new__(WorkService)._post_submission("https://mooc1.chaoxing.com/work", {}, {})
    assert post.call_count == 1


def test_single_read_restores_session_retry_policy_on_error(monkeypatch):
    client = RequestClient()
    monkeypatch.setattr(client, "_throttle", lambda: None)
    adapter = client._session.get_adapter("https://example.invalid")
    original = adapter.max_retries

    def fail(**kwargs):
        assert adapter.max_retries.total == 0
        raise requests.ReadTimeout()

    monkeypatch.setattr(client._session, "get", fail)
    with pytest.raises(requests.ReadTimeout), single_attempt_reads():
        client.get("https://example.invalid")
    assert adapter.max_retries is original
