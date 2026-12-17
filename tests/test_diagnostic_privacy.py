"""新事件、历史任务和导出使用相同的脱敏规则。"""
import json
from types import SimpleNamespace

import pytest

from app import main
from courseark.errors import RequestException
from courseark.redaction import redact, redact_data


@pytest.mark.parametrize("message", [
    "Cookie: session_id=private; other=private",
    "Set-Cookie: abc=private; HttpOnly; Secure",
    "Authorization: Basic private==",
    "HTTP Bearer private==",
    "https://user:private@local.invalid/path",
    "?uname=private&enc_work=private&openc=private&stuenc=private&inf_enc=private",
    "jobEnc=private&pEnc=private&totalQuestionNum=private&access_token=private",
    "session_id=private",
    json.dumps({"password": 'test "private" other private'}),
    json.dumps({"cookies": [{"name": "sid", "value": "private"}]}),
])
def test_sensitive_text_redaction_is_idempotent(message):
    output = redact(message)
    assert "private" not in output
    assert "[已隐藏]" in output
    assert redact(output) == output


def test_redaction_leaves_useful_progress_and_original_data_intact():
    value = {"current": 10, "total": 100, "api-key": "private",
             "nested": [{"cookies": [{"name": "x", "value": "private"}]}],
             "url": "https://i.chaoxing.com/api?x=1&enc=private&time=345"}
    public = redact_data(value)
    assert "private" not in str(public)
    assert public["current"] == 10 and public["total"] == 100
    assert public["url"].endswith("x=1&enc=[已隐藏]&time=345")
    assert value["api-key"] == "private"
    error = str(RequestException(SimpleNamespace(url=value["url"], status_code=403, text="private"), 1))
    assert "private" not in error and "POST" in error and "403" in error


def test_legacy_records_are_masked_in_lists_details_exports_and_sse(app_client):
    url = ("https://mooc1.chaoxing.com/exam-ans/exam/test/reVersionTestStartNew"
           "?courseId=c&classId=k&tId=2&id=4&enc=private&openc=private")
    params = {"exam": {"url": url}, "llm": {"api_key": "private"}}
    main.db.create_task({"id": "task1", "account_id": "a", "course_id": "c", "class_id": "k",
                         "feature": "exam", "status": "failed", "params": params})
    main.db.add_event("task1", "a", "log", "Authorization: Bearer private",
                      payload={"url": url, "cookies": [{"name": "a", "value": "private"}]})
    for endpoint in ("/api/tasks", "/api/history", "/api/completed", "/api/tasks/task1",
                     "/api/tasks/task1/logs", "/api/tasks/task1/events",
                     "/api/events/export", "/api/events/export?format=txt"):
        response = app_client.get(endpoint)
        assert response.status_code == 200, endpoint
        assert "private" not in response.text, endpoint
    assert "private" not in main._sse({"payload": params, "message": url})
    response = app_client.get("/api/tasks/task1?include_exam_link=true")
    assert response.headers["Cache-Control"] == "no-store"
    detail = response.json()
    assert detail.pop("exam_page_url") == url
    assert "private" not in str(detail)
    assert json.loads(main.db.get_task("task1")["params_json"]) == params
    main.db.create_task({"id": "task2", "account_id": "a", "course_id": "c", "class_id": "other",
                         "feature": "exam", "status": "failed", "params": params})
    assert "exam_page_url" not in app_client.get("/api/tasks/task2?include_exam_link=true").json()


def test_export_bounds_pages_and_keeps_a_fixed_end(app_client):
    for number in range(518):
        main.db.add_event("a" if number % 2 else "b", "account", "log", f"记录 {number} token=private")
    pages = main.db.event_pages(page_size=100)
    first = next(pages)
    assert len(first) == 100
    main.db.add_event("a", "account", "log", "after export")
    original = first + [row for group in pages for row in group]
    assert len(original) == 518
    assert len({row["id"] for row in original}) == 518
    assert original[-1]["message"].startswith("记录 517")
    response = app_client.get("/api/events/export?task_id=a")
    assert "private" not in response.text
    exported = response.json()
    assert exported["total"] == len(exported["items"]) == 260
    assert all(row["task_id"] == "a" for row in exported["items"])
    assert exported["items"][-1]["message"] == "after export"
    text = app_client.get("/api/events/export?format=txt&task_id=b").text
    assert len(text.splitlines()) == 259 and "private" not in text
    empty = app_client.get("/api/events/export?task_id=missing").json()
    assert empty == {"total": 0, "items": []}
