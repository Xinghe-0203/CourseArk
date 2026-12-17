"""课程同步兼容性、部分失败与数据保留。"""

import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app import accounts, events, sync_service
from app.courses import course_view
from app.database import Database, SCHEMA
from courseark import runtime
from courseark.errors import AntispiderException, LoginException, RequestException
from courseark.platform.course import Course
from courseark.platform.user import User
from worker.login import locate_course
from worker.queries import sync_courses


@pytest.fixture
def db(sandbox):
    instance = Database()
    try:
        yield instance
    finally:
        instance.close()


def _course(group, *, done=3, total=8, available=True):
    return {"course_id": "common", "class_id": str(group), "cpi": str(group),
            "name": f"班级{group}", "mission_fn": done, "mission_all": total,
            "if_open": True, "progress_available": available}


def _roster(count, *, error=None):
    courses = []
    for index in range(count):
        course = Course("common", str(index), "", f"班级{index}", "", cpi=str(index))
        course.get_mission_progress = Mock(return_value=(index, 12), side_effect=error)
        courses.append(course)
    return SimpleNamespace(course_list=courses, uid="test", name="测试")


def test_closed_courses_keep_their_history_without_failing_sync(db, monkeypatch):
    monkeypatch.setattr(runtime, "sleep", Mock())
    account_id = accounts.create_account("13800002281", "offline")["id"]
    db.replace_courses(account_id, [_course(0, done=6)])
    previous = db.get_course(account_id, "common", "0")
    user = _roster(7)
    for course in user.course_list[:-1]:
        course.if_open = False
        course.get_mission_progress.side_effect = ValueError("未找到课程任务点进度")
    sink = Mock()
    result = sync_courses(user, {}, sink)
    assert len(result["courses"]) == 7
    assert result["progress_missing"] == 0 and not result["course_errors"]
    assert all(not c.get_mission_progress.called for c in user.course_list[:-1])
    assert result["courses"][-1]["mission_fn"] == 6
    assert not any(call.kwargs.get("level") == "warning" for call in sink.emit.call_args_list)
    hub = events.EventHub()
    sync_service._finalize(db, hub, account_id, result, "", 0)
    assert accounts.get_account(account_id)["last_sync_status"] == "ok"
    assert hub.replay_since(0)[0]["level"] == "success"
    old = db.get_course(account_id, "common", "0")
    assert old["mission_fn"] == 6 and old["synced_at"] == previous["synced_at"]
    assert not old["if_open"] and not old["progress_stale"]
    assert not course_view({**old, "progress_stale": 1})["progress_stale"]
    assert db.get_course(account_id, "common", "1")["synced_at"] == 0
    # 恢复开放但暂时读取失败时，仍要保留之前的进度并提示刷新。
    db.replace_courses(account_id, [_course(0, available=False)])
    reopened = db.get_course(account_id, "common", "0")
    assert reopened["progress_stale"] and reopened["mission_fn"] == 6


def test_missing_count_after_early_stop_only_includes_open_courses(monkeypatch):
    monkeypatch.setattr(runtime, "sleep", Mock())
    user = _roster(4, error=LoginException("登录已过期"))
    user.course_list[1].if_open = user.course_list[3].if_open = False
    result = sync_courses(user, {}, Mock())
    assert result["progress_missing"] == 2 and len(result["course_errors"]) == 1


def test_failure_cutoff_does_not_shorten_course_roster(db, monkeypatch):
    monkeypatch.setattr(runtime, "sleep", Mock())
    user = _roster(9, error=TimeoutError("read timed out"))
    result = sync_courses(user, {}, Mock())
    assert len(result["courses"]) == result["progress_missing"] == 9
    assert sum(c.get_mission_progress.call_count for c in user.course_list) == 5
    db.replace_courses("acc", [_course(i, done=i) for i in range(9)])
    db.replace_courses("acc", result["courses"])
    rows = db.list_courses("acc")
    assert len(rows) == 9 and all(course_view(c)["progress_stale"] for c in rows)
    assert all(c["mission_fn"] == int(c["class_id"]) for c in rows)


@pytest.mark.parametrize("error", [AntispiderException(), LoginException("登录已过期")])
def test_platform_verification_stops_further_course_reads(error, monkeypatch):
    monkeypatch.setattr(runtime, "sleep", Mock())
    user = _roster(5, error=error)
    result = sync_courses(user, {}, Mock())
    assert sum(c.get_mission_progress.call_count for c in user.course_list) == 1
    assert len(result["courses"]) == 5
    assert "验证" in result["course_errors"][0]["error"] or "登录" in result["course_errors"][0]["error"]


def test_partial_sync_keeps_matching_class_and_distinguishes_verified_zero(db):
    account_id = accounts.create_account("13800002280", "offline")["id"]
    db.replace_courses(account_id, [_course("first"), _course("second", done=5)])
    db.replace_courses("other", [_course("third", done=6)])
    previous = db.get_course(account_id, "common", "second")
    hub = events.EventHub()
    result = {
        "courses": [_course("first", done=0, total=0), _course("second", available=False),
                    _course("third", available=False)],
        "course_errors": [{"error": "网络中断，token=private-test"}],
        "display_name": "测试用户",
    }
    sync_service._finalize(db, hub, account_id, result, "", 0)
    first, second, third = [db.get_course(account_id, "common", key) for key in ("first", "second", "third")]
    assert first["mission_all"] == first["mission_fn"] == first["progress_stale"] == 0
    assert second["mission_fn"] == 5 and second["synced_at"] == previous["synced_at"]
    assert second["progress_stale"] and json.loads(second["raw_json"])["mission_fn"] == 5
    assert third["mission_fn"] == third["synced_at"] == 0 and third["progress_stale"]
    state = accounts.get_account(account_id)
    assert state["login_state"] == "ok" and state["last_sync_status"] == "partial"
    assert "2 门" in state["last_sync_error"]
    assert "private-test" not in str(state)
    event, = hub.replay_since(0)
    assert event["level"] == "warning" and event["payload"] == {"courses": 3, "progress_missing": 2}
    assert "private-test" not in str(event)
    sync_service._finalize(db, hub, account_id, {"courses": [_course("second", done=8)]}, "", 0)
    assert accounts.get_account(account_id)["last_sync_status"] == "ok"
    assert not db.get_course(account_id, "common", "second")["progress_stale"]


@pytest.mark.parametrize("bad", [[{}], [None], [_course(1), _course(1)],
                                  [_course(1, done=9)], [_course("a", done=-1)]])
def test_bad_snapshot_never_erases_existing_rows(db, bad):
    db.replace_courses("a", [_course("original")])
    original = db.list_courses("a")
    with pytest.raises(ValueError):
        db.replace_courses("a", bad)
    assert db.list_courses("a") == original


def test_db_constraint_failure_after_delete_rolls_back_snapshot(db):
    db.replace_courses("a", [_course("original")])
    original = db.list_courses("a")
    db._execute("""CREATE TRIGGER simulate_full BEFORE INSERT ON courses
                   WHEN NEW.class_id = 'broken' BEGIN SELECT RAISE(FAIL, 'full'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        db.replace_courses("a", [_course("ok"), _course("broken")])
    assert db.list_courses("a") == original


def test_older_course_tables_upgrade_in_place_without_losing_progress(tmp_path):
    path = str(tmp_path / "old.db")
    conn = sqlite3.connect(path)
    with conn:
        conn.executescript(SCHEMA.replace("    progress_stale INTEGER NOT NULL DEFAULT 0,\n", ""))
        conn.execute("""INSERT INTO courses(account_id,course_id,class_id,mission_fn,mission_all,synced_at)
                        VALUES('a','common','old',4,9,100)""")
    conn.close()
    db = Database(path)
    try:
        assert not db.get_course("a", "common", "old")["progress_stale"]
        db.replace_courses("a", [_course("old", available=False)])
        row = db.get_course("a", "common", "old")
        assert row["mission_fn"] == 4 and row["mission_all"] == 9 and row["synced_at"] == 100
    finally:
        db.close()


def test_roster_structure_and_ambiguous_course_fail_closed(monkeypatch):
    user = User.__new__(User)
    user.course_list = _roster(2).course_list
    user.headers = {}
    assert locate_course(user, {"course_id": "common"}) is None
    assert locate_course(user, {"course_id": "common", "class_id": "1"}) is user.course_list[1]
    for html in ('<html>登录</html>', '<ul id="courseList"><li><div>invalid</div></li></ul>'):
        monkeypatch.setattr("courseark.platform.http.get", Mock(return_value=html))
        with pytest.raises(RequestException):
            user.get_courses()
        assert len(user.course_list) == 2
    monkeypatch.setattr("courseark.platform.http.get", Mock(return_value='<ul id="courseList"></ul>'))
    user.get_courses()
    assert user.course_list == []


def test_missing_progress_is_distinct_from_explicit_zero(monkeypatch):
    course = _roster(1).course_list[0]
    page = '<div class="fanyaChapterWhite">{}</div>'
    response = Mock(side_effect=[page.format("任务点加载中"), page.format("已完成任务点 0/0")])
    monkeypatch.setattr("courseark.platform.course.doGet", response)
    with pytest.raises(RequestException):
        Course.get_mission_progress(course)
    assert Course.get_mission_progress(course) == (0, 0)
