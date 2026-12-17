"""账号变更、会话和异步写回必须指向同一身份。"""
import json
import threading

import pytest

from app import accounts, catalog_service, main, session_service, sync_service


@pytest.fixture()
def profile(app_client):
    key = accounts.create_account("13800004421", "sample-password")["id"]
    accounts.mark_sync(key, True, display_name="原账号")
    main.sessions.save(key, [{"name": "sid", "value": "private"}], "原账号")
    main.db.replace_courses(key, [{"course_id": "c", "class_id": "k"}])
    main.db.save_catalog(key, "c", "work", [{"id": "original"}], class_id="k")
    return key


def test_label_keeps_session_change_password_invalidates_login(app_client, profile):
    url = f"/api/accounts/{profile}"
    response = app_client.patch(url, json={"label": "新备注", "password": ""})
    assert response.status_code == 200
    assert main.sessions.status(profile)["has_session"]
    assert main.db.get_catalog(profile, "c", "work", class_id="k")
    response = app_client.patch(url, json={"password": "replacement"})
    account = response.json()
    assert account["id"] == profile and account["login_state"] == "unknown"
    assert "replacement" not in response.text
    assert not main.sessions.status(profile)["has_session"]
    assert not main.db.get_catalog(profile, "c", "work", class_id="k")
    assert main.db.list_courses(profile)


def test_replacement_never_reuses_old_password_or_history(app_client, profile):
    main.db.create_task({"id": "done", "feature": "exam", "account_id": profile, "status": "failed"})
    url = f"/api/accounts/{profile}"
    assert app_client.patch(url, json={"username": "13800004422"}).status_code == 400
    assert main.sessions.status(profile)["has_session"]
    response = app_client.patch(url, json={"username": "13800004422", "password": "replacement"})
    assert response.status_code == 200
    new = response.json()
    assert new["id"] != profile
    assert new["last_sync_at"] is None and new["display_name"] == ""
    assert accounts.get_account(profile) is None
    assert not main.sessions.get(profile)
    assert not main.db.list_courses(profile)
    assert not main.db.get_catalog(profile, "c", "work", class_id="k")
    assert main.db.get_task("done")["account_id"] == profile
    assert app_client.get("/api/workspace/accounts").json()["items"][0]["recent"] == []
    assert app_client.post(url + "/session/cookies", json={"items": [{"name": "old", "value": "a"}]}).status_code == 404
    assert not main.sessions.get(new["id"])


def test_active_task_blocks_account_replacement_and_deletion(app_client, profile):
    main.db.create_task({"id": "paused", "feature": "exam", "account_id": profile, "status": "paused"})
    url = f"/api/accounts/{profile}"
    assert app_client.patch(url, json={"username": "13800004422", "password": "other"}).status_code == 409
    assert app_client.delete(url).status_code == 409
    assert main.sessions.status(profile)["has_session"]
    main.db.set_task_status("paused", "stopped")
    assert app_client.delete(url).status_code == 200
    assert main.db.get_task("paused") and not main.db.list_courses(profile)
    assert not main.sessions.get(profile)


@pytest.mark.parametrize("domain", ["outside.invalid", "chaoxing.com.other.invalid", "notchaoxing.com"])
def test_session_rejects_unrelated_cookie_domain(app_client, profile, domain):
    response = app_client.post(f"/api/accounts/{profile}/session/cookies", json={
        "items": [{"name": "test", "value": "wrong", "domain": domain}]})
    assert response.status_code == 400
    assert main.sessions.get(profile)["cookies"][0]["name"] == "sid"


@pytest.mark.parametrize("failed", [False, True])
def test_catalog_in_flight_cannot_return_or_write_stale_data(app_client, profile, monkeypatch, failed):
    def change_login(job):
        app_client.patch(f"/api/accounts/{profile}", json={"password": "replacement"})
        if failed:
            raise RuntimeError("读取失败")
        return [{"id": "stale"}]

    monkeypatch.setattr(catalog_service, "_run_catalog_job", change_login)
    with pytest.raises(RuntimeError):
        catalog_service.fetch_catalog(main.db, profile, "c", refresh=True, class_id="k")
    assert not main.db.get_catalog(profile, "c", "work", class_id="k")


@pytest.mark.parametrize("service", [sync_service, session_service])
def test_result_after_password_change_is_ignored(profile, app_client, monkeypatch, service):
    def lines(process):
        response = app_client.patch(f"/api/accounts/{profile}", json={"password": "replacement"})
        assert response.status_code == 200
        if service is sync_service:
            yield json.dumps({"event": "sync_result", "payload": {"courses": [{"course_id": "bad"}]}})
        else:
            yield json.dumps({"event": "session_result",
                              "payload": {"cookies": [{"name": "sid", "value": "stale"}]}})

    monkeypatch.setattr(service, "spawn", lambda *args: object())
    monkeypatch.setattr(service, "iter_lines", lines)
    monkeypatch.setattr(service, "wait_exit", lambda *args, **kwargs: 0)
    monkeypatch.setattr(main.sessions._get(), "_stop_process", lambda *args: None)
    if service is sync_service:
        service.sync_account(main.db, main.hub, profile, blocking=True)
    else:
        main.sessions.fetch(profile, blocking=True)
    assert accounts.get_account(profile)["login_state"] == "unknown"
    assert not main.sessions.is_fetching(profile)
    assert not main.sessions.get(profile)
    assert not main.sessions.last_result(profile)
    assert main.db.list_courses(profile)[0]["course_id"] == "c"


def test_discarded_fetch_cannot_overwrite_next_session(app_client, profile, monkeypatch):
    service = main.sessions._get()
    stop = threading.Event()

    def spawn(*args):
        return object()

    def lines(process):
        service.drop(profile)
        service.save(profile, [{"name": "sid", "value": "latest"}])
        yield json.dumps({"event": "session_result", "payload": {
            "cookies": [{"name": "sid", "value": "stale"}]}})

    monkeypatch.setattr(session_service, "spawn", spawn)
    monkeypatch.setattr(session_service, "iter_lines", lines)
    monkeypatch.setattr(session_service, "wait_exit", lambda *args, **kwargs: 0)
    monkeypatch.setattr(service, "_stop_process", lambda *args: stop.set())
    service.fetch(profile, blocking=True)
    assert stop.is_set()
    assert service.get(profile)["cookies"][0]["value"] == "latest"
    assert service.last_result(profile) == {}
