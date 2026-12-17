"""v3.0.0 后端加固：统一错误处理、设置校验与回执、账号文件防损、调度公平性、环境自检。"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import __version__, accounts, errors, paths, question_bank_manager, settings
from app import main as main_module
from app.database import Database
from app.events import EventHub
from app.task_manager import TaskManager, control_refusal, worker_exit_hint
from app import task_manager as task_manager_module


@pytest.fixture(autouse=True)
def _no_background_launch(monkeypatch):
    """用例里常有排队任务：后台调度线程一拍就会去启动它们。默认把启动换成空操作，
    需要验证调度的用例自己再 patch _launch。"""
    monkeypatch.setattr(TaskManager, "_launch", lambda self, row: None)


def _account(client, username="13800001111"):
    response = client.post("/api/accounts", json={"username": username, "password": "pwd123"})
    assert response.status_code == 201, response.text
    return response.json()


def _run(client, feature="video", count=1, username="13800005555", **extra):
    account = _account(client, username)
    targets = [{"account_id": account["id"], "course_id": f"c{i}", "class_id": f"k{i}",
                "course_name": f"课程{i}"} for i in range(count)]
    response = client.post("/api/runs", json={"feature": feature, "targets": targets, **extra})
    assert response.status_code == 201, response.text
    return account, response.json()


# ============================================================
# 统一错误处理
# ============================================================

def test_unknown_route_and_method_return_readable_json(app_client):
    missing = app_client.get("/api/no-such-endpoint")
    assert missing.status_code == 404
    body = missing.json()
    assert body["code"] == "not_found"
    assert "GET /api/no-such-endpoint" in body["detail"]

    wrong_method = app_client.delete("/api/overview")
    assert wrong_method.status_code == 405
    assert wrong_method.json()["code"] == "method_not_allowed"
    assert "DELETE" in wrong_method.json()["detail"]


def test_validation_error_is_human_readable(app_client):
    response = app_client.get("/api/tasks?limit=9999")
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "validation_error"
    assert "数量上限 limit" in body["detail"] and "500" in body["detail"]
    assert body["errors"] and body["errors"][0]["loc"] == ["query", "limit"]

    created = app_client.post("/api/accounts", json={"username": "1", "password": "x"})
    assert created.status_code == 422
    assert "至少" in created.json()["detail"]


def test_validator_message_has_no_pydantic_prefix(app_client):
    response = app_client.post("/api/runs", json={
        "feature": "video", "targets": [{"account_id": "ghost", "course_id": "c"}],
        "not_before": time.time() - 3600})
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert "定时开始时间已经过去" in detail
    assert "Value error" not in detail


def test_route_errors_carry_a_code(app_client):
    response = app_client.post("/api/tasks/ghost/pause")
    assert response.status_code == 404
    assert response.json() == {"detail": "任务不存在", "code": "not_found"}

    conflict = app_client.post("/api/accounts/ghost/tasks/stop")
    assert conflict.status_code == 404
    assert conflict.json()["code"] == "not_found"


def test_unhandled_exception_becomes_json_500_with_reference(sandbox):
    app = main_module.create_app()

    @app.get("/api/_boom")
    def _boom():
        raise RuntimeError("内部细节 C:\\Users\\someone\\secret")

    client = TestClient(app, base_url="http://127.0.0.1:8848", raise_server_exceptions=False)
    response = client.get("/api/_boom")
    assert response.status_code == 500
    body = response.json()
    assert body["code"] == "internal_error"
    assert body["error_id"] and len(body["error_id"]) == 12
    assert "引用号" in body["detail"]
    assert "secret" not in response.text  # 本机路径等细节不外泄


def test_cross_site_mutation_is_rejected_with_code(app_client):
    response = app_client.post("/api/runs", json={"feature": "video", "targets": []},
                               headers={"Origin": "https://evil.example"})
    assert response.status_code == 403
    assert response.json()["code"] == "forbidden"
    local = app_client.post("/api/runs", json={"feature": "video", "targets": []},
                            headers={"Origin": "http://127.0.0.1:8848"})
    assert local.status_code == 422  # 来自本机页面：进入正常校验


def test_api_error_body_shape():
    error = errors.ApiError(409, "不行", code="x", action="去做", field="a.b")
    assert error.body() == {"detail": "不行", "code": "x", "action": "去做", "field": "a.b"}
    assert errors.ApiError(404, "没找到").code == "not_found"
    assert errors.validation_detail([{"loc": ["body", "x"], "msg": "bad", "type": "other"}]) == \
        "参数校验失败：x：bad"


def test_bank_import_db_rejects_bad_json_instead_of_crashing(app_client):
    bad_json = app_client.post("/api/question-bank/import-db", content="{not json",
                               headers={"Content-Type": "application/json"})
    assert bad_json.status_code == 400
    assert bad_json.json()["code"] == "invalid_json"

    not_object = app_client.post("/api/question-bank/import-db", json=[1, 2, 3])
    assert not_object.status_code == 400
    assert not_object.json()["code"] == "invalid_json"

    wrong_types = app_client.post("/api/question-bank/import-db",
                                  json={"path": 123, "overwrite": "yes"})
    assert wrong_types.status_code == 422
    assert wrong_types.json()["code"] == "validation_error"

    empty = app_client.post("/api/question-bank/import-db", json={"path": ""})
    assert empty.status_code == 400
    assert empty.json()["code"] == "missing_field"


def test_sync_and_session_spawn_failure_return_503(app_client, monkeypatch):
    from app import sync_service
    account = _account(app_client)

    def broken(*args, **kwargs):
        raise RuntimeError("无法启动课程同步进程，请重试")

    monkeypatch.setattr(sync_service, "sync_account", broken)
    response = app_client.post(f"/api/accounts/{account['id']}/sync")
    assert response.status_code == 503
    assert response.json()["code"] == "sync_unavailable"
    assert "环境自检" in response.json()["action"]


# ============================================================
# 设置：严格校验 + 调整回执 + 只读键
# ============================================================

def test_settings_reject_wrong_types_with_field(app_client):
    response = app_client.patch("/api/settings", json={"scheduler": {"max_active_workers": "abc"}})
    assert response.status_code == 400
    body = response.json()
    assert body["code"] == "invalid_setting"
    assert body["field"] == "scheduler.max_active_workers"
    assert "同时执行的任务数" in body["detail"]
    # 被拒绝的提交不落库
    assert app_client.get("/api/settings").json()["scheduler"]["max_active_workers"] == 8


def test_settings_reject_bad_ai_url_and_key(app_client):
    response = app_client.patch("/api/settings", json={"llm": {"base_url": "ftp://x"}})
    assert response.status_code == 400
    assert response.json()["field"] == "llm.base_url"

    spaced = app_client.patch("/api/settings", json={"llm": {"api_key": "sk-abc def"}})
    assert spaced.status_code == 400
    assert spaced.json()["field"] == "llm.api_key"

    outside = app_client.patch("/api/settings", json={"defaults": {"download": {"path": "../escape"}}})
    assert outside.status_code == 400
    assert outside.json()["field"] == "defaults.download.path"

    data_root = app_client.patch("/api/settings", json={"defaults": {"download": {"path": "data"}}})
    assert data_root.status_code == 400
    assert "不能是数据目录本身" in data_root.json()["detail"]


def test_settings_report_adjustments_for_clamped_values(app_client):
    response = app_client.patch("/api/settings", json={
        "scheduler": {"max_active_workers": 999},
        "llm": {"temperature": 12},
        "advanced": {"log_level": "verbose", "max_retries": 2.6},
        "ui": {"completed_page_size": 5},
    })
    assert response.status_code == 200, response.text
    body = response.json()
    # 响应顶层仍是设置字典（smoke test 直接这样读）
    assert body["scheduler"]["max_active_workers"] == 20
    adjustments = {item["path"]: item for item in body["adjustments"]}
    assert set(adjustments) == {"scheduler.max_active_workers", "llm.temperature",
                                "advanced.log_level", "advanced.max_retries",
                                "ui.completed_page_size"}
    assert adjustments["scheduler.max_active_workers"]["submitted"] == 999
    assert adjustments["scheduler.max_active_workers"]["applied"] == 20
    assert "20" in adjustments["scheduler.max_active_workers"]["reason"]
    assert adjustments["advanced.max_retries"]["applied"] == 3
    assert adjustments["advanced.log_level"]["applied"] == "INFO"
    # 没有被调整的提交不产生回执
    clean = app_client.patch("/api/settings", json={"scheduler": {"max_active_workers": 6}})
    assert clean.json()["adjustments"] == []
    assert clean.json()["scheduler"]["max_active_workers"] == 6


def test_settings_round_trip_does_not_persist_read_only_keys(app_client):
    fetched = app_client.get("/api/settings").json()
    assert "features" in fetched and "source_config" in fetched and "secrets" in fetched
    response = app_client.patch("/api/settings", json=fetched)
    assert response.status_code == 200, response.text
    stored = settings.load()
    for key in ("features", "source_config", "secrets", "adjustments"):
        assert key not in stored
    for key in ("backend", "database", "table", "backup", "host_mode"):
        assert key not in stored["storage"]
    # 只读信息仍然可以在 GET 里看到
    again = app_client.get("/api/settings").json()
    assert again["storage"]["backend"] == "sqlite" and again["source_config"] is not None


def test_settings_boolean_and_enum_normalization(sandbox):
    data = settings.apply_updates({"question_bank": {"enabled": "false"},
                                   "advanced": {"rotate_ua": "0", "log_level": "debug"},
                                   "defaults": {"answer": {"mode": "AI"}}})
    assert data["question_bank"]["enabled"] is False
    assert data["advanced"]["rotate_ua"] is False
    assert data["advanced"]["log_level"] == "DEBUG"
    assert data["defaults"]["answer"]["mode"] == "ai"


def test_settings_adjustments_only_for_submitted_paths(sandbox):
    # 历史脏值在读取时被规范化，不该算作「这次提交被调整了」
    settings.save({"ui": {"completed_page_size": 9999}})
    result = settings.apply_updates({"llm": {"model": "m"}})
    assert result["adjustments"] == []


def test_settings_secret_protocol_survives_strict_validation(sandbox):
    settings.apply_updates({"llm": {"api_key": "sk-live"}})
    settings.apply_updates({"llm": {"api_key": ""}})
    assert settings.masked()["secrets"]["llm_api_key_configured"] is True
    assert "sk-live" not in json.dumps(settings.masked())
    settings.apply_updates({"llm": {"api_key": None}})
    assert settings.resolve("llm.api_key") == ""


def test_import_source_flag_is_parsed_literally(app_client, monkeypatch):
    seen = {}

    def spy(only_empty=True):
        seen["only_empty"] = only_empty
        return {"imported": False, "applied": []}

    monkeypatch.setattr(settings, "import_from_source_config", spy)
    app_client.post("/api/settings/import-source", json={"only_empty": "false"})
    assert seen["only_empty"] is False


def test_settings_import_rejects_non_text_content(app_client):
    response = app_client.post("/api/settings/import", json={"content": {"llm": {}}})
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_json"
    broken = app_client.post("/api/settings/import", json={"content": "{bad"})
    assert broken.status_code == 400
    assert "JSON" in broken.json()["detail"]


# ============================================================
# AI 连接测试
# ============================================================

class _FakeResponse:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


def test_llm_test_success_and_failures(app_client, monkeypatch):
    from app import llm_check
    calls = []

    def post(url, headers=None, json=None, timeout=None):
        calls.append({"url": url, "model": json["model"], "auth": headers["Authorization"]})
        return post.response
    post.response = _FakeResponse(200, {"choices": [{"message": {"content": "1"}}]})

    monkeypatch.setattr(llm_check.requests, "post", post)
    settings.apply_updates({"llm": {"base_url": "https://ai.example/v1", "api_key": "sk-test",
                                    "model": "m-1"}})
    ok = app_client.post("/api/settings/llm/test", json={}).json()
    assert ok["ok"] is True and ok["code"] == "ok" and ok["reply"] == "1"
    assert calls[-1]["url"] == "https://ai.example/v1/chat/completions"
    assert "sk-test" not in json.dumps(ok)  # 绝不回传 Key

    # 未保存的值也能先测：请求里的字段优先
    post.response = _FakeResponse(401)
    failed = app_client.post("/api/settings/llm/test",
                             json={"api_key": "sk-wrong", "model": "m-2"}).json()
    assert failed["ok"] is False and failed["code"] == "auth_failed"
    assert calls[-1]["model"] == "m-2"

    post.response = _FakeResponse(404)
    assert app_client.post("/api/settings/llm/test", json={}).json()["code"] == "not_found"
    post.response = _FakeResponse(429)
    assert app_client.post("/api/settings/llm/test", json={}).json()["code"] == "rate_limited"
    post.response = _FakeResponse(503)
    assert app_client.post("/api/settings/llm/test", json={}).json()["code"] == "server_error"
    post.response = _FakeResponse(200, {"choices": [{"message": {"content": ""}}]})
    assert app_client.post("/api/settings/llm/test", json={}).json()["code"] == "empty_reply"


def test_llm_test_network_and_config_errors(app_client, monkeypatch):
    from app import llm_check
    import requests

    def timeout(*args, **kwargs):
        raise requests.exceptions.Timeout()
    monkeypatch.setattr(llm_check.requests, "post", timeout)
    settings.apply_updates({"llm": {"base_url": "https://ai.example/v1", "api_key": "k"}})
    assert app_client.post("/api/settings/llm/test", json={"model": "m"}).json()["code"] == "timeout"

    def offline(*args, **kwargs):
        raise requests.exceptions.ConnectionError()
    monkeypatch.setattr(llm_check.requests, "post", offline)
    assert app_client.post("/api/settings/llm/test", json={"model": "m"}).json()["code"] == "unreachable"

    # 不发请求就能判定的问题
    assert llm_check.test_connection("https://a/v1", "", "m")["code"] == "missing_key"
    assert llm_check.test_connection("not-a-url", "k", "m")["code"] == "invalid_url"
    assert llm_check.test_connection("https://a/v1", "k", "")["code"] == "missing_model"


# ============================================================
# 账号文件防损
# ============================================================

def test_corrupt_accounts_file_is_never_overwritten(sandbox):
    created = accounts.create_account("13800001234", "pw", label="甲")
    accounts.create_account("13800005678", "pw", label="乙")  # 这次写入把「只有甲」的状态留作备份
    with open(paths.ACCOUNTS_FILE, "w", encoding="utf-8") as handle:
        handle.write('{"accounts": [{"id": "x", "username": "1380000')  # 截断的 JSON
    original = open(paths.ACCOUNTS_FILE, encoding="utf-8").read()

    assert accounts.list_accounts() == []  # 页面仍能打开
    status = accounts.storage_status()
    assert status["ok"] is False and "已暂停" in status["problem"]
    assert status["backup_available"] is True and status["backup_accounts"] == 1

    with pytest.raises(accounts.AccountsFileError):
        accounts.create_account("13800009999", "pw")
    with pytest.raises(accounts.AccountsFileError):
        accounts.update_account(created["id"], {"label": "y"})
    with pytest.raises(accounts.AccountsFileError):
        accounts.delete_account(created["id"])
    # 后台回写状态也放弃，不抛异常
    assert accounts.mark_login(created["id"], False, error="x") is None
    assert accounts.summary()["file_problem"]
    # 损坏文件原样保留
    assert open(paths.ACCOUNTS_FILE, encoding="utf-8").read() == original


def test_accounts_recover_from_backup_keeps_corrupt_copy(sandbox):
    first = accounts.create_account("13800001234", "pw", label="甲")
    accounts.create_account("13800005678", "pw", label="乙")   # 这次写入把「只有甲」的状态留作备份
    with open(paths.ACCOUNTS_FILE, "w", encoding="utf-8") as handle:
        handle.write("[]]]")
    before = sorted(os.listdir(os.path.dirname(paths.ACCOUNTS_FILE)))

    status = accounts.recover_from_backup()
    assert status["ok"] is True
    restored = accounts.list_accounts()
    assert [item["id"] for item in restored] == [first["id"]]
    after = os.listdir(os.path.dirname(paths.ACCOUNTS_FILE))
    kept = [name for name in after if ".corrupt-" in name]
    assert len(kept) == 1 and len(after) == len(before) + 1
    assert accounts.get_account(first["id"], public=False)["password"] == "pw"


def test_accounts_recover_without_backup_explains(sandbox):
    with open(paths.ACCOUNTS_FILE, "w", encoding="utf-8") as handle:
        handle.write("{broken")
    with pytest.raises(accounts.AccountsFileError) as excinfo:
        accounts.recover_from_backup()
    assert "没有可用的账号备份" in str(excinfo.value)
    assert open(paths.ACCOUNTS_FILE, encoding="utf-8").read() == "{broken"


def test_accounts_api_surfaces_corruption_and_recovery(app_client):
    first = _account(app_client, "13800001234")
    _account(app_client, "13800005678")
    with open(paths.ACCOUNTS_FILE, "w", encoding="utf-8") as handle:
        handle.write("{broken")

    listed = app_client.get("/api/accounts").json()
    assert listed["items"] == []
    assert listed["storage"]["ok"] is False and listed["storage"]["backup_available"] is True

    created = app_client.post("/api/accounts", json={"username": "13800009999", "password": "x"})
    assert created.status_code == 503
    assert created.json()["code"] == "accounts_file_corrupt"
    assert "从备份恢复" in created.json()["action"]

    overview = app_client.get("/api/overview").json()
    assert "已暂停" in overview["accounts"]["file_problem"]

    recovered = app_client.post("/api/accounts/recover")
    assert recovered.status_code == 200 and recovered.json()["ok"] is True
    assert [item["id"] for item in app_client.get("/api/accounts").json()["items"]] == [first["id"]]
    assert app_client.post("/api/accounts/recover").status_code == 200  # 幂等


def test_account_file_keeps_a_rolling_backup(sandbox):
    accounts.create_account("13800001234", "pw", label="甲")
    assert not os.path.exists(accounts.backup_file())  # 首次创建没有旧文件可备份
    accounts.create_account("13800005678", "pw", label="乙")
    backup = accounts._load(accounts.backup_file())
    assert [item["label"] for item in backup["accounts"]] == ["甲"]


# ============================================================
# 调度：公平性、重启恢复、遗留文件
# ============================================================

class _FakeHandle:
    status = "running"
    stop_requested_at = None
    force_stopped = False
    process = None


def _pending(db, task_id, account_id, created_at, feature="course_all"):
    db.create_task({"id": task_id, "run_id": "run-x", "account_id": account_id,
                    "course_id": task_id, "class_id": "k", "cpi": "1", "course_name": task_id,
                    "feature": feature, "status": "pending", "params": {}, "created_at": created_at})


def test_scheduler_does_not_starve_accounts_behind_a_busy_one(sandbox, monkeypatch):
    """队首全是忙碌账号的任务时，后面其它账号的任务也必须能轮到。"""
    db = Database()
    try:
        manager = TaskManager(db, EventHub())
        launched = []
        monkeypatch.setattr(manager, "_launch", lambda row: launched.append(row["id"]))
        monkeypatch.setattr(manager, "_prune_finished", lambda: None)
        settings.save({"scheduler": {"max_active_workers": 2}})
        # 账号甲已在跑 1 个（占 1 个槽），还有 5 个更早排队的任务；并发上限 2 → 只剩 1 个空位
        for index in range(5):
            _pending(db, f"a-{index}", "acc-a", 1.0 + index)
        _pending(db, "b-0", "acc-b", 9.0)
        db.create_task({"id": "a-running", "account_id": "acc-a", "feature": "course_all",
                        "status": "running", "params": {}})
        manager._running = {"a-running": _FakeHandle()}

        manager._tick()
        assert launched == ["b-0"]
    finally:
        db.close()


def test_recovery_keeps_queued_tasks_and_only_interrupts_started_ones(sandbox):
    db = Database()
    try:
        db.create_task({"id": "queued", "account_id": "a", "feature": "course_all",
                        "status": "pending", "params": {}})
        db.create_task({"id": "started", "account_id": "a", "feature": "course_all",
                        "status": "running", "params": {}})
        db.update_task("started", pid=999999999)
        TaskManager(db, EventHub())._recover_interrupted()
        assert db.get_task("queued")["status"] == "pending"
        assert db.get_task("queued")["error"] == ""
        assert db.get_task("started")["status"] == "interrupted"
    finally:
        db.close()


def test_start_purges_stale_task_and_control_files(sandbox):
    db = Database()
    try:
        db.create_task({"id": "d" * 32, "account_id": "a", "feature": "course_all",
                        "status": "succeeded", "params": {}})
        os.makedirs(paths.TASK_DIR, exist_ok=True)
        stale_task = paths.task_file_path("d" * 32)
        with open(stale_task, "w", encoding="utf-8") as handle:
            handle.write('{"password": "明文密码"}')
        stale_control = paths.control_path("d" * 32)
        os.makedirs(os.path.dirname(stale_control), exist_ok=True)
        with open(stale_control, "w", encoding="utf-8") as handle:
            handle.write("{}")
        other_job = os.path.join(paths.TASK_DIR, "sync-abc.json")   # 不归调度器管
        with open(other_job, "w", encoding="utf-8") as handle:
            handle.write("{}")

        manager = TaskManager(db, EventHub())
        manager._purge_stale_files()
        assert not os.path.exists(stale_task)
        assert not os.path.exists(stale_control)
        assert os.path.exists(other_job)
    finally:
        db.close()


def test_worker_exit_removes_task_file_with_credentials(sandbox):
    db = Database()
    try:
        task = {"id": "e" * 32, "account_id": "a", "feature": "course_all",
                "status": "running", "params": {}}
        db.create_task(task)
        os.makedirs(paths.TASK_DIR, exist_ok=True)
        with open(paths.task_file_path(task["id"]), "w", encoding="utf-8") as handle:
            handle.write("{}")

        class _Stream:
            def readline(self, *args):
                return b""

            def close(self):
                pass

        class _Process:
            pid = 1
            stdout = _Stream()

            def poll(self):
                return 0

            def wait(self, timeout=None):
                return 0

        manager = TaskManager(db, EventHub())
        manager._monitor(task["id"], _Process())
        assert not os.path.exists(paths.task_file_path(task["id"]))
        assert db.get_task(task["id"])["status"] == "succeeded"
    finally:
        db.close()


def test_worker_exit_hint_is_actionable():
    assert "日志" in worker_exit_hint(1)
    assert "重新创建任务" in worker_exit_hint(2)
    assert "内存访问错误" in worker_exit_hint(0xC0000005)
    assert "休眠" in worker_exit_hint(0xC000013A)
    assert "系统终止" in worker_exit_hint(-1073741515)
    assert worker_exit_hint("x") == ""


def test_control_refusal_explains_why_and_what_to_do():
    assert "不需要暂停" in control_refusal("pause", "pending")
    assert "等暂停完成" in control_refusal("resume", "pausing")
    assert "重新执行" in control_refusal("stop", "succeeded")
    assert "「正在停止」" in control_refusal("pause", "stopping")


def test_refusal_message_reaches_the_api(app_client):
    _, created = _run(app_client, "video", count=1, username="13800002111")
    task_id = created["task_ids"][0]
    response = app_client.post(f"/api/tasks/{task_id}/pause")
    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "conflict"
    assert "不需要暂停" in body["detail"]
    assert "当前状态(" not in body["detail"]


def test_tests_never_start_a_real_worker(sandbox):
    """沙箱内启动 Worker 子进程必须被拦下：用例里有排队任务时调度线程不会真的联网。"""
    with pytest.raises(RuntimeError) as excinfo:
        subprocess.Popen([sys.executable, paths.WORKER_RUNNER, "x.json"])
    assert "禁止启动" in str(excinfo.value)
    # 其它子进程不受影响
    probe = subprocess.run([sys.executable, "-c", "print(7)"], capture_output=True, text=True)
    assert probe.stdout.strip() == "7"


# ============================================================
# 其它：健康检查、环境自检、题库
# ============================================================

def test_health_reports_version_and_uptime(app_client):
    data = app_client.get("/api/health").json()
    assert data["version"] == __version__
    for package in ("desktop", "frontend"):
        manifest = Path(__file__).resolve().parents[1] / package / "package.json"
        assert json.loads(manifest.read_text(encoding="utf-8"))["version"] == __version__
    assert isinstance(data["uptime_seconds"], int) and data["uptime_seconds"] >= 0


def test_diagnostics_shape_and_findings(app_client, sandbox):
    from app import diagnostics
    report = app_client.get("/api/system/diagnostics").json()
    keys = [item["key"] for item in report["items"]]
    assert {"runtime", "data_dir", "worker", "dependencies", "llm", "accounts",
            "antispider", "scheduler", "stuck_tasks", "storage", "question_bank",
            "downloads", "logs"} <= set(keys)
    for item in report["items"]:
        assert item["level"] in diagnostics.LEVELS
        assert item["message"]
        # 有问题时必须告诉用户该做什么
        if item["level"] in ("warning", "error"):
            assert item["action"], item
    by_key = {item["key"]: item for item in report["items"]}

    # 默认设置：答题方式为 AI 但没有 Key → 必须报错；没有账号 → 提醒
    assert by_key["llm"]["level"] == "error" and "API Key" in by_key["llm"]["message"]
    assert by_key["accounts"]["level"] == "warning"
    assert report["overall"] == "error" and report["errors"] >= 1
    assert all(item["level"] in ("warning", "error") for item in report["problems"])
    assert by_key["antispider"]["level"] == "ok"

    settings.apply_updates({"llm": {"api_key": "sk-x", "base_url": "https://ai.example/v1",
                                    "model": "m"}})
    _account(app_client, "13800002222")
    report = app_client.get("/api/system/diagnostics").json()
    by_key = {item["key"]: item for item in report["items"]}
    assert by_key["llm"]["level"] == "ok" and by_key["accounts"]["level"] == "ok"
    assert report["errors"] == 0


def test_diagnostics_reports_manual_verification_state(app_client, sandbox):
    with open(os.path.join(paths.DATA_DIR, "antispider_state.json"), "w", encoding="utf-8") as handle:
        json.dump({"until": time.time() + 600, "streak": 3, "updated": time.time()}, handle)
    by_key = {item["key"]: item for item in app_client.get("/api/system/diagnostics").json()["items"]}
    assert by_key["antispider"]["level"] == "error"
    assert "不绕过人机验证" in by_key["antispider"]["action"]

    with open(os.path.join(paths.DATA_DIR, "antispider_state.json"), "w", encoding="utf-8") as handle:
        json.dump({"until": time.time() + 600, "streak": 1, "updated": time.time()}, handle)
    by_key = {item["key"]: item for item in app_client.get("/api/system/diagnostics").json()["items"]}
    assert by_key["antispider"]["level"] == "warning" and "冷却" in by_key["antispider"]["message"]


def test_diagnostics_reports_corrupt_accounts_file(app_client):
    with open(paths.ACCOUNTS_FILE, "w", encoding="utf-8") as handle:
        handle.write("{oops")
    report = app_client.get("/api/system/diagnostics").json()
    item = {item["key"]: item for item in report["items"]}["accounts_file"]
    assert item["level"] == "error" and "accounts.json" in item["action"]


def test_diagnostics_survives_a_failing_check(monkeypatch):
    from app import diagnostics

    def boom():
        raise RuntimeError("炸了")

    monkeypatch.setattr(diagnostics, "CHECKS", diagnostics.CHECKS + (boom,))
    report = diagnostics.run()
    item = {item["key"]: item for item in report["items"]}["boom"]
    assert item["level"] == "error" and "炸了" in item["message"]
    assert len(report["items"]) == len(diagnostics.CHECKS)
    assert item in report["problems"]


def test_overview_uses_light_bank_counters(app_client, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("总览不应调用全表扫描的 stats()")

    monkeypatch.setattr(question_bank_manager, "stats", forbidden)
    data = app_client.get("/api/overview").json()
    assert set(data["question_bank"]) == {"total", "hits", "hit_rate", "lookups"}
    assert "file_problem" in data["accounts"]
    _, created = _run(app_client, "video", count=1, username="13800002333")
    queue = {item["id"]: item for item in app_client.get("/api/overview").json()["queue"]}
    assert queue[created["task_ids"][0]]["queue"]["reason"] == "starting"


def test_bank_preview_handles_more_rows_than_sql_variable_limit(sandbox):
    records = [{"hash": f"{index:032x}", "question_text": f"题{index}", "question_type": "单选",
                "options": "[]", "answer": "A", "course_id": "", "chapter_id": "",
                "created_at": 1.0, "hit_count": 1} for index in range(1200)]
    preview = question_bank_manager.preview_records(records)
    assert preview["parsed"] == 1200 and preview["new"] == 1200
    merged = question_bank_manager.merge_records(records[:1000], overwrite=False)
    assert merged["imported"] == 1000
    again = question_bank_manager.preview_records(records)
    assert again["duplicate"] == 1000 and again["new"] == 200
    assert question_bank_manager.stats(light=True)["suspicious"] is None
    assert question_bank_manager.stats(light=False)["suspicious"] == 0


def test_question_bank_switch_reaches_the_worker(sandbox):
    settings.apply_updates({"question_bank": {"enabled": False, "auto_save": False}})
    from courseark.config import job_options
    db = Database()
    try:
        manager = TaskManager(db, EventHub())
        account = accounts.create_account("13800002444", "pw")
        row = db.create_task({"id": "f" * 32, "account_id": account["id"], "feature": "course_all",
                              "status": "pending", "params": {}})
        task_file = manager._build_task_payload(row, accounts.get_account(account["id"], public=False))
        assert task_file["question_bank_enabled"] is False
        config = job_options(task_file, "task")
        assert config["question_bank"]["enabled"] is False
        assert config["question_bank"]["auto_save"] is False
        assert config["question_bank"]["db_path"] == paths.QUESTION_BANK_FILE
    finally:
        db.close()


def test_create_run_persists_note_and_is_atomic(app_client):
    _, created = _run(app_client, "video", count=2, username="13800002555", note="  晚自习  ")
    listed = app_client.get("/api/tasks").json()["items"]
    assert {item["run_note"] for item in listed} == {"晚自习"}
    runs = {item["id"]: item for item in app_client.get("/api/runs").json()["items"]}
    assert runs[created["run_id"]]["note"] == "晚自习"


# ============================================================
# 总览的「需要处理」清单
# ============================================================

def test_overview_attention_lists_what_needs_action(app_client):
    from app import main as main_module

    def attention():
        return {item["key"]: item for item in app_client.get("/api/overview").json()["attention"]}

    items = attention()
    assert items["llm_missing"]["level"] == "error"
    assert items["llm_missing"]["route"] == {"name": "settings", "section": "ai"}
    assert items["llm_missing"]["action"] == "配置 AI 服务"
    assert "task_failed" not in items and "account_login" not in items

    # 登录失败的启用账号要处理；停用的不打扰
    bad = _account(app_client, "13800002777")
    off = _account(app_client, "13800002888")
    accounts.mark_login(bad["id"], False, error="登录失败: 密码错误")
    accounts.mark_login(off["id"], False, error="登录失败: 密码错误")
    accounts.update_account(off["id"], {"enabled": False})
    items = attention()
    assert items["account_login"]["ids"] == [bad["id"]]
    assert "1 个账号登录失败" in items["account_login"]["title"]

    # 失败任务：还没重新执行时要提醒
    account, created = _run(app_client, count=1, username="13800002999")
    task_id = created["task_ids"][0]
    main_module.db.set_task_status(task_id, "failed", error="登录失败", finished=True)
    items = attention()
    assert "1 门课程的任务失败或中断" in items["task_failed"]["title"]
    assert items["task_failed"]["route"]["tab"] == "issues"

    # 暂停与定时只是知悉项
    _, second = _run(app_client, count=2, username="13800003030",
                     not_before=time.time() + 7200)
    main_module.db.set_task_status(second["task_ids"][1], "paused")
    items = attention()
    assert items["task_paused"]["level"] == "info"
    assert items["task_scheduled"]["level"] == "info"

    # 重新执行（出现同门课的在途任务）后不再催
    app_client.post(f"/api/tasks/{task_id}/resume")
    assert "task_failed" not in attention()

    # 在途任务停掉后又该催；用户点过「不再提醒」则不再出现
    pending_id = app_client.get("/api/tasks?status=pending").json()["items"][0]["id"]
    app_client.post(f"/api/tasks/{pending_id}/stop")
    assert "task_failed" in attention()
    settings.apply_updates({"ui": {"dismissed_resume_tasks": [task_id]}})
    assert "task_failed" not in attention()


def test_overview_attention_flags_manual_verification(app_client):
    with open(os.path.join(paths.DATA_DIR, "antispider_state.json"), "w", encoding="utf-8") as handle:
        json.dump({"until": 0, "streak": 4, "updated": time.time()}, handle)
    items = {item["key"]: item for item in app_client.get("/api/overview").json()["attention"]}
    assert items["antispider"]["level"] == "error" and items["antispider"]["route"] is None
    assert "不绕过" in items["antispider"]["detail"]


def test_overview_attention_flags_corrupt_accounts_file(app_client):
    with open(paths.ACCOUNTS_FILE, "w", encoding="utf-8") as handle:
        handle.write("{nope")
    items = {item["key"]: item for item in app_client.get("/api/overview").json()["attention"]}
    assert items["accounts_file"]["level"] == "error"
    assert items["accounts_file"]["action"] == "手动修复账号文件"  # 没有备份时


def test_llm_test_handles_reasoning_models_and_retries_on_truncation(app_client, monkeypatch):
    """推理型模型：正文为空但 finish_reason=length 时换更大额度重试；只有推理过程也算连通。"""
    from app import llm_check

    calls = []

    def make_post(sequence):
        def post(url, headers=None, json=None, timeout=None):
            calls.append(json)
            return sequence.pop(0)

        return post

    settings.apply_updates({"llm": {"base_url": "https://ai.example/v1",
                                    "api_key": "sk-test", "model": "reasoner"}})

    # 1) 第一次输出额度被思考占满 → 自动用更大额度重试并拿到正文
    calls.clear()
    monkeypatch.setattr(llm_check.requests, "post", make_post([
        _FakeResponse(200, {"choices": [{"finish_reason": "length",
                                         "message": {"content": ""}}]}),
        _FakeResponse(200, {"choices": [{"finish_reason": "stop",
                                         "message": {"content": "1"}}],
                            "usage": {"completion_tokens_details": {"reasoning_tokens": 31}}}),
    ]))
    result = app_client.post("/api/settings/llm/test", json={}).json()
    assert result["ok"] is True and result["code"] == "ok" and result["reply"] == "1"
    assert result["reasoning_tokens"] == 31
    assert calls[0]["max_tokens"] == llm_check.PROBE_MAX_TOKENS
    assert calls[1]["max_tokens"] == llm_check.PROBE_RETRY_MAX_TOKENS

    # 2) 只返回推理过程：连通性成立，但要提示正文为空
    calls.clear()
    monkeypatch.setattr(llm_check.requests, "post", make_post([
        _FakeResponse(200, {"choices": [{"finish_reason": "stop", "message": {
            "content": "", "reasoning_content": "The user asks for 1.",
        }}]}),
    ]))
    result = app_client.post("/api/settings/llm/test", json={}).json()
    assert result["ok"] is True and result["code"] == "reasoning_only"
    assert "最大输出长度" in result["action"]
    assert calls[0]["max_tokens"] == llm_check.PROBE_MAX_TOKENS

    # 3) content 是分段列表（部分 OpenAI 兼容实现）
    calls.clear()
    monkeypatch.setattr(llm_check.requests, "post", make_post([
        _FakeResponse(200, {"choices": [{"finish_reason": "stop", "message": {
            "content": [{"type": "text", "text": "1"}]}}]}),
    ]))
    result = app_client.post("/api/settings/llm/test", json={}).json()
    assert result["ok"] is True and result["reply"] == "1"

    # 4) 额度不够且没有任何正文/推理 → 仍算连通，但提示输出受限
    calls.clear()
    monkeypatch.setattr(llm_check.requests, "post", make_post([
        _FakeResponse(200, {"choices": [{"finish_reason": "length",
                                         "message": {"content": ""}}]}),
        _FakeResponse(200, {"choices": [{"finish_reason": "length",
                                         "message": {"content": ""}}]}),
    ]))
    result = app_client.post("/api/settings/llm/test", json={}).json()
    assert result["ok"] is True and result["code"] == "output_limited"
