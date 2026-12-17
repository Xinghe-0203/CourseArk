"""从登录到课程页的离线回归，不连接学习通。"""
import json
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from lxml import etree

from app import accounts, main, session_service, settings, sync_service
from courseark.errors import LoginException, RateLimitException
from courseark.platform import http
from courseark.platform.profile import login_nickname, page_nickname
from courseark.platform.user import User
from worker.queries import sync_courses

SESSION = {"uid": "3456789", "display_name": "星河",
           "cookies": [{"name": "_uid", "value": "3456789"}, {"name": "sid", "value": "private-session"}]}


def course(group, *, opened=True):
    return {"course_id": "c", "class_id": group, "cpi": group, "name": "课程" + group, "if_open": opened,
            "progress_available": False}


def message(event, **payload):
    return json.dumps({"event": event, "payload": payload})


def wait_for(predicate):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(.01)
    assert predicate()


def test_login_profile_fallback_does_not_show_identifiers_or_teacher(sandbox, monkeypatch):
    assert login_nickname({"name": "其他", "userInfo": {"nickName": "  星河 "}}) == "星河"
    for value in ("None", "123456789", "138****0000", None, "user@example.invalid"):
        assert login_nickname({"name": value}) == ""
    root = etree.HTML('<ul id="courseList"><li class="userName">授课教师</li></ul>')
    assert not page_nickname(root)
    session = {**SESSION, "cookies": session_service.SessionService.normalize_cookies(SESSION["cookies"])}
    user = User.from_verified_session("13800000000", session)
    assert http.get_session().cookies.get("_uid") == SESSION["uid"]
    profile = Mock(return_value='<span class="personalName" title="测试昵称">测试…</span>')
    monkeypatch.setattr(http, "get", profile)
    assert user.read_nickname() == "测试昵称"
    assert profile.call_count == 1
    assert user.read_nickname() == "测试昵称" and profile.call_count == 1
    with pytest.raises(LoginException):
        User.from_verified_session("13800000000", {**session, "uid": "different"})
    with pytest.raises(LoginException):
        User.from_verified_session("13800000000", {**session, "cookies": [{"domain": "example.invalid"}]})


def test_login_verify_and_sync_share_one_session_and_preview(app_client, monkeypatch):
    monkeypatch.delenv(main.AUTO_SYNC_DISABLE_ENV)
    jobs, release, updated = [], threading.Event(), threading.Event()
    roster = [course("a"), course("b", opened=False), course("c")]

    def spawn(profile, job):
        jobs.append((profile, job))
        return object()

    def lines(_):
        yield message("sync_roster", courses=roster, display_name="星河")
        yield message("sync_progress", index=0, done=1, total=2, mission_fn=2, mission_all=4)
        updated.set()
        release.wait(5)
        yield message("sync_result", display_name="星河", courses=[
            {**roster[0], "progress_available": True, "mission_fn": 2, "mission_all": 4},
            roster[1], {**roster[2], "progress_available": True, "mission_fn": 0, "mission_all": 0}])

    for service in (session_service, sync_service):
        monkeypatch.setattr(service, "spawn", spawn)
        monkeypatch.setattr(service, "wait_exit", lambda *args, **kwargs: 0)
    monkeypatch.setattr(session_service, "iter_lines", lambda _: iter([message("session_result", **SESSION)]))
    monkeypatch.setattr(sync_service, "iter_lines", lines)
    created = app_client.post("/api/accounts", json={
        "username": "13800000002", "label": "备注", "password": "demo-password"}).json()
    key = created["id"]
    try:
        assert created["login_started"] and updated.wait(5)
        assert [kind for kind, _ in jobs] == ["session", "sync"]
        assert "password" not in jobs[-1][1]
        assert jobs[-1][1]["verified_session"]["uid"] == SESSION["uid"]
        assert app_client.post(f"/api/accounts/{key}/sync").status_code == 409
        workspace = app_client.get("/api/workspace/accounts").json()["items"][0]
        profile = app_client.get("/api/accounts").json()["items"][0]
        assert profile == workspace["account"]
        assert profile["course_count"] == 3 and profile["syncing"]
        assert profile["label"] == "备注" and profile["display_name"] == "星河"
        assert profile["sync_progress"] == {"courses": 3, "done": 1, "total": 2, "cached": 0}
        assert profile["session"]["last_result"]["ok"] and not profile["session"]["fetching"]
        first, closed, waiting = workspace["courses"]
        assert first["mission_fn"] == 2 and not first["progress_pending"]
        assert not closed["progress_pending"] and waiting["progress_pending"]
        assert not main.db.list_courses(key)
        assert sync_service.preview_course(key, "c", "a")["mission_fn"] == 2
        with pytest.raises(ValueError):
            sync_service.preview_course(key, "c", "")
        assert len(app_client.get(f"/api/accounts/{key}/courses").json()["items"]) == 3
        assert "private-session" not in str((workspace, main.hub.replay_since(0), main.db.recent_events()))
        assert "星河" not in str(main.hub.replay_since(0))
    finally:
        release.set()
        wait_for(lambda: not sync_service.is_syncing(key))
    assert len(main.db.list_courses(key)) == 3
    assert accounts.get_account(key)["last_sync_status"] == "ok"
    response = app_client.post(f"/api/accounts/{key}/session")
    assert response.json()["auto_sync"] is True
    wait_for(lambda: len(jobs) == 4 and not sync_service.is_syncing(key))
    assert len(jobs[3][1]["recent_courses"]) == 2


def test_failed_login_or_disabled_account_does_not_start_sync(app_client, monkeypatch):
    monkeypatch.delenv(main.AUTO_SYNC_DISABLE_ENV)
    login = Mock(return_value=object())
    start = Mock()
    monkeypatch.setattr(session_service, "spawn", login)
    monkeypatch.setattr(session_service, "wait_exit", lambda *a, **k: 1)
    monkeypatch.setattr(session_service, "iter_lines", lambda _: iter([message("session_failed")]))
    monkeypatch.setattr(sync_service, "spawn", start)
    key = app_client.post("/api/accounts", json={
        "username": "13800000003", "password": "test-password", "enabled": False}).json()["id"]
    assert not login.called
    route = f"/api/accounts/{key}"
    for count, change in enumerate([{"enabled": True}, {"password": "changed"}], 1):
        assert app_client.patch(route, json=change).json()["login_started"]
        wait_for(lambda: not main.sessions.is_fetching(key))
        assert login.call_count == count
        assert accounts.get_account(key)["login_state"] == "failed"
    app_client.patch(route, json={"label": "只修改备注"})
    assert login.call_count == 2 and not start.called


@pytest.mark.parametrize("change", [{"enabled": False}, {"password": "new-password"}])
def test_credential_change_releases_old_sync_and_ignores_late_snapshot(app_client, change, monkeypatch):
    key = accounts.create_account("13800000170", "mock-password")["id"]
    stop = Mock()
    monkeypatch.setattr(sync_service, "spawn", lambda *args: object())
    monkeypatch.setattr(sync_service, "_stop_process", stop)
    monkeypatch.setattr(sync_service, "wait_exit", lambda *args: 0)

    def lines(_):
        yield message("sync_roster", courses=[course("a")])
        assert app_client.patch(f"/api/accounts/{key}", json=change).status_code == 200
        yield message("sync_result", courses=[course("a")])

    monkeypatch.setattr(sync_service, "iter_lines", lines)
    sync_service.sync_account(main.db, main.hub, key, blocking=True)
    stop.assert_called_once()
    assert not sync_service.is_syncing(key)
    assert not main.db.list_courses(key)
    assert not accounts.get_account(key)["last_sync_at"]


def test_auto_cache_is_scoped_and_manual_sync_refreshes(app_client):
    db = main.db
    for account in ("a", "b"):
        db.replace_courses(account, [{**course(k), "progress_available": True, "mission_fn": 2, "mission_all": 4}
                                     for k in ("a", "b", "c")])
    old = db.get_course("a", "c", "a")
    db.create_task({"id": "running", "account_id": "a", "course_id": "c", "class_id": "b",
                    "status": "running", "feature": "course_all", "created_at": 1})
    keys = db.recent_course_keys("a", time.time() - 900)
    assert set(keys) == {("c", "a", "a"), ("c", "c", "c")}
    assert len(db.recent_course_keys("b", time.time() - 900)) == 3
    roster = [SimpleNamespace(course_id="c", class_id=k, cpi=k if k != "c" else "new", if_open=True,
                              course_name=k, course_author="", get_mission_progress=Mock(return_value=(3, 4)))
              for k in "abc"]
    user = SimpleNamespace(name="测试", uid="", course_list=roster)
    result = sync_courses(user, {"recent_courses": keys}, Mock())
    assert result["progress_missing"] == 0
    assert [c.get_mission_progress.call_count for c in roster] == [0, 1, 1]
    db.replace_courses("a", result["courses"])
    reused = db.get_course("a", "c", "a")
    assert reused["mission_fn"] == 2 and reused["synced_at"] == old["synced_at"] and not reused["progress_stale"]
    assert not db.recent_course_keys("a", time.time() + 1)
    sync_courses(user, {}, Mock())
    assert [c.get_mission_progress.call_count for c in roster] == [1, 2, 2]


def test_nickname_is_optional_and_rate_limit_stops_followup():
    unit = SimpleNamespace(course_id="1", class_id="b", cpi="", if_open=True, course_name="测试",
                           course_author="", get_mission_progress=Mock(return_value=(0, 0)))
    user = SimpleNamespace(name="", uid="", course_list=[unit], read_nickname=Mock(side_effect=TimeoutError()))
    assert sync_courses(user, {}, Mock())["progress_missing"] == 0
    user.read_nickname.side_effect = RateLimitException(60)
    assert sync_courses(user, {}, Mock())["progress_missing"] == 1
    assert unit.get_mission_progress.call_count == 1


def test_reopening_main_page_coalesces_with_startup_and_respects_setting(sandbox, monkeypatch):
    monkeypatch.delenv(main.AUTO_SYNC_DISABLE_ENV)
    calls = []
    monkeypatch.setattr(main, "_auto_sync_accounts", lambda cancel: calls.append(cancel))
    app = main.create_app()
    with TestClient(app, base_url="http://127.0.0.1:8848") as client:
        app.state.auto_sync_thread.join(2)
        assert len(calls) == 1
        route = "/api/accounts/sync-on-open"
        assert not client.post(route).json()["started"]
        app.state.auto_sync_at -= 11
        assert client.post(route).json()["started"]
        app.state.auto_sync_thread.join(2)
        assert len(calls) == 2
        settings.save({"scheduler": {"sync_on_start": False}})
        app.state.auto_sync_at -= 11
        assert not client.post(route).json()["started"]
    assert calls[0].is_set()
