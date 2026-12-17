"""目录缓存按账号、课程、班级、类型隔离，浏览器只接收展示字段。"""
import json
import sqlite3

import pytest

from app import accounts, catalog_service, main
from app.database import Database


def test_catalog_rejects_ambiguous_class_and_drops_private_fields(app_client, monkeypatch):
    account = app_client.post("/api/accounts", json={"username": "13800000442", "password": "test"}).json()
    account_id = account["id"]
    main.db.replace_courses(account_id, [
        {"course_id": "c", "class_id": group, "name": "same", "cpi": "p" + group}
        for group in ("a", "b")
    ])
    calls = []

    def fake(job):
        calls.append((job["class_id"], job["cpi"], job["kind"]))
        return [{"id": job["class_id"], "title": "item", "url": "https://example.invalid/?token=secret",
                 "enc": "private", "extra": {"password": "private"}}]

    monkeypatch.setattr(catalog_service, "_run_catalog_job", fake)
    url = f"/api/accounts/{account_id}/courses/c/catalog"
    assert app_client.get(url).status_code == 400
    assert app_client.get(url + "?class_id=missing").status_code == 400
    for group, kind, cached in [("a", "work", False), ("b", "work", False),
                                ("a", "exam", False), ("a", "work", True)]:
        data = app_client.get(url, params={"class_id": group, "kind": kind}).json()
        assert data["class_id"] == group
        assert data["from_cache"] is cached
        assert data["items"] == [{"id": group, "title": "item"}]
        assert "secret" not in str(data) and "private" not in str(data)
    assert calls == [("a", "pa", "work"), ("b", "pb", "work"), ("a", "pa", "exam")]
    stored = main.db._query("SELECT items_json FROM course_catalog")
    assert "private" not in str(stored) and "secret" not in str(stored)


def test_legacy_catalog_upgrades_only_unambiguous_courses(tmp_path):
    path = str(tmp_path / "previous.db")
    db = Database(path)
    db.replace_courses("owner", [
        {"course_id": course, "class_id": clazz} for course, clazz in
        [("same", "a"), ("same", "b"), ("only", "a")]
    ])
    db.close()
    with sqlite3.connect(path) as conn:
        conn.execute("DROP TABLE course_catalog")
        conn.execute("""CREATE TABLE course_catalog (
            account_id TEXT NOT NULL, course_id TEXT NOT NULL, kind TEXT NOT NULL,
            items_json TEXT, fetched_at REAL NOT NULL, PRIMARY KEY(account_id,course_id,kind))""")
        for course in ("only", "same"):
            conn.execute("INSERT INTO course_catalog VALUES(?,?,?,?,?)",
                         ("owner", course, "exam", json.dumps([{"id": "item", "enc": "old-secret"}]), 1))
    conn.close()
    for _ in range(2):
        upgraded = Database(path)
        try:
            assert upgraded.get_catalog("owner", "same", "exam", class_id="a") is None
            assert upgraded.get_catalog("owner", "same", "exam", class_id="b") is None
            kept = upgraded.get_catalog("owner", "only", "exam", class_id="a")
            assert kept["items"] == [{"id": "item"}] and kept["fetched_at"] == 1
            assert "old-secret" not in str(upgraded._query("SELECT * FROM course_catalog"))
            assert len(upgraded.list_courses("owner")) == 3
        finally:
            upgraded.close()


def test_exam_url_must_match_a_single_target(sandbox):
    from app.task_model import RunCreateRequest, build_tasks
    from courseark.content.exam_answer_page import ExamUrlError, parse_exam_url

    account_id = accounts.create_account("13800998877", "test-password")["id"]
    target = {"account_id": account_id, "course_id": "course", "class_id": "first"}
    url = ("https://mooc1.chaoxing.com/exam-ans/exam/test/reVersionTestStartNew"
           "?courseId=course&classId=first&tId=t&id=i&enc=test")

    def submit(*targets):
        return build_tasks(RunCreateRequest(
            feature="exam", targets=targets, params={"exam": {"url": url}},
        ))

    submit(target)
    with pytest.raises(ValueError, match="只允许"):
        submit(target, target)
    with pytest.raises(ValueError, match="不一致"):
        submit({**target, "class_id": "second"})
    for key in ("courseId", "classId", "tId", "id", "enc"):
        with pytest.raises(ExamUrlError, match="重复"):
            parse_exam_url(url + "&" + key + "=other")
