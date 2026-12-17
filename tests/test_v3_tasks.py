"""v3.0.0 任务管理：失败原因明细、定时开始、排队信息、批量控制、删除与清理、保留期。"""

import io
import json
import os
import time

import pytest

from app import accounts, paths, settings
from app import main as main_module
from app import work_progress
from app.database import Database
from app.events import EventHub
from app.task_manager import TaskManager


@pytest.fixture(autouse=True)
def _no_background_launch(monkeypatch):
    """用例里常有排队任务：后台调度线程一拍就会去启动它们。默认把启动换成空操作，
    需要验证调度的用例自己再 patch _launch。"""
    monkeypatch.setattr(TaskManager, "_launch", lambda self, row: None)


def _account(client, username="13800003111"):
    response = client.post("/api/accounts", json={"username": username, "password": "pwd123"})
    assert response.status_code == 201, response.text
    return response.json()


def _run(client, feature="course_all", count=1, username="13800003222", **extra):
    account = _account(client, username)
    targets = [{"account_id": account["id"], "course_id": f"c{i}", "class_id": f"k{i}",
                "course_name": f"课程{i}"} for i in range(count)]
    response = client.post("/api/runs", json={"feature": feature, "targets": targets, **extra})
    assert response.status_code == 201, response.text
    return account, response.json()


def _feed(task_id, event, message, payload=None, level="info", stage=""):
    main_module.manager._handle_line(task_id, "", json.dumps(
        {"event": event, "task_id": task_id, "message": message, "payload": payload or {},
         "level": level, "stage": stage}, ensure_ascii=False))


def _mark(client, task_id, status, finished=False):
    main_module.db.set_task_status(task_id, status, finished=finished)


# ============================================================
# 失败原因：Worker 带上说明，Web 进程汇总成具体原因
# ============================================================

def test_work_result_always_carries_a_detail(monkeypatch):
    from courseark import runtime
    stream = io.StringIO()
    monkeypatch.setattr(runtime.current(), "sink", runtime.EventSink(task_id="t", stream=stream))

    runtime.emit("work_result", "播放超时", stage="video",
                 payload={"id": "v1", "status": "failed"})
    record = json.loads(stream.getvalue())
    assert record["payload"]["detail"] == "播放超时"  # 没写 detail：用事件文案兜底

    stream.seek(0)
    stream.truncate()
    runtime.emit("work_result", "随便写", payload={"id": "v2", "status": "failed", "detail": "自定义说明"})
    assert json.loads(stream.getvalue())["payload"]["detail"] == "自定义说明"  # 显式的优先

    stream.seek(0)
    stream.truncate()
    runtime.emit("work_result", "只是一个任务名", payload={"id": "v3", "status": "failed", "detail": ""})
    assert json.loads(stream.getvalue())["payload"]["detail"] == ""  # 显式留空：不拿任务名充数

    stream.seek(0)
    stream.truncate()
    runtime.emit("work_result", "无载荷")  # 不是 work_result 单元：原样通过
    assert json.loads(stream.getvalue())["payload"] == {}


def test_course_execution_result_puts_reason_in_payload(monkeypatch):
    from courseark import runtime
    from courseark.execution.course import CourseExecution
    captured = []
    monkeypatch.setattr(runtime, "emit",
                        lambda event, message="", **kwargs: captured.append((event, message, kwargs)))
    job = {"id": "w1", "name": "第一章测验", "kind": "work"}
    CourseExecution(None).result(job, "blocked", "3 道题未获得可靠答案，未提交")
    event, message, kwargs = captured[0]
    assert event == "work_result" and kwargs["level"] == "warning"
    assert kwargs["payload"]["detail"] == "3 道题未获得可靠答案，未提交"


def test_units_without_detail_get_a_default_explanation():
    state = {"units": {
        "a": {"id": "a", "name": "1.1 视频", "kind": "video", "status": "failed", "detail": "播放超时"},
        "b": {"id": "b", "name": "测验", "kind": "work", "status": "blocked"},
        "c": {"id": "c", "name": "已完成", "kind": "video", "status": "succeeded"},
        "d": {"id": "d", "name": "没轮到", "kind": "read", "status": "pending"},
    }}
    items = work_progress.unfinished(state)
    assert [item["id"] for item in items] == ["a", "b", "d"]
    assert items[0]["detail"] == "播放超时" and items[0]["kind_label"] == "视频"
    assert items[0]["status_label"] == "未完成"
    assert "网页端手动处理" in items[1]["detail"] and items[1]["kind_label"] == "作业"
    assert "还没有处理到" in items[2]["detail"]
    assert len(work_progress.unit_items(state)) == 4
    assert work_progress.unfinished({}) == [] and work_progress.unfinished(None) == []


def test_task_detail_unit_timeline_lists_names_and_outcomes(app_client):
    """任务详情必须逐条说清执行过哪些任务点、结果如何（含「此前已完成」的区分）。"""
    _, created = _run(app_client, username="13800003777")
    task_id = created["task_ids"][0]
    _mark(app_client, task_id, "running")
    _feed(task_id, "work_plan", "范围", {"units": [
        {"id": "v1", "name": "1.1 绪论", "kind": "video"},
        {"id": "w1", "name": "第一章测验", "kind": "work"},
        {"id": "v2", "name": "1.2 正文", "kind": "video"}], "sealed": True})
    _feed(task_id, "work_started", "开始播放", {"id": "v2", "name": "1.2 正文", "status": "running"},
          stage="video")
    _feed(task_id, "work_result", "1.1 绪论：播放超时", {"id": "v1", "name": "1.1 绪论",
          "kind": "video", "status": "failed", "detail": "1.1 绪论：播放超时"},
          level="warning", stage="video")
    _feed(task_id, "work_result", "此前已完成", {"id": "w1", "name": "第一章测验",
          "status": "succeeded", "already_done": True,
          "detail": "平台记录这个任务点此前已完成，本次未重复处理"}, stage="work")

    detail = app_client.get(f"/api/tasks/{task_id}").json()
    rows = detail["unit_timeline"]
    assert [row["unit_id"] for row in rows] == ["v2", "v1", "w1"]
    assert rows[0]["name"] == "1.2 正文" and rows[0]["status"] == "running"
    assert rows[1]["status"] == "failed" and rows[1]["kind"] == "video"
    assert rows[1]["detail"] == "1.1 绪论：播放超时"
    # 「平台本来就完成了」不能混成「这次执行成功」
    assert rows[2]["status"] == "already_done"
    assert "此前已完成" in rows[2]["detail"]

    by_id = {unit["id"]: unit for unit in detail["units"]}
    assert by_id["w1"]["already_done"] is True
    assert by_id["w1"]["status_label"] == "此前已完成"
    assert "此前已完成" in by_id["w1"]["detail"]


def test_succeeded_unit_without_detail_has_a_honest_default():
    state = {"units": {"a": {"id": "a", "name": "已完成", "kind": "video",
                             "status": "succeeded"}}}
    item = work_progress.unit_items(state)[0]
    assert item["detail"] == "任务点已完成"
    assert "还没有处理到" not in item["detail"]


def test_failure_summary_lists_what_and_why():
    state = {"units": {
        str(index): {"id": str(index), "name": f"任务点{index}", "kind": "video", "status": "failed",
                     "detail": f"原因{index}"} for index in range(5)
    }}
    summary = work_progress.failure_summary(state)
    assert summary.startswith("5 个任务点未完成：")
    assert "任务点0」：原因0" in summary and "原因2" in summary
    assert "原因3" not in summary and "等 5 项" in summary
    assert len(work_progress.failure_summary(state, limit=50)) <= 300
    assert work_progress.failure_summary({"units": {}}) == ""


def test_specific_failure_only_replaces_the_generic_text():
    units = {"units": {"a": {"id": "a", "name": "视频一", "kind": "video", "status": "failed",
                             "detail": "播放超时"}}}
    generic = "部分内容未完成，请在任务详情查看具体问题"
    assert "视频一" in work_progress.specific_failure(generic, units)
    assert work_progress.specific_failure(generic, {}) == generic   # 没有单元数据：保留原文
    assert work_progress.specific_failure("登录失败：密码错误", units) == "登录失败：密码错误"
    assert work_progress.specific_failure("", units) == ""


def test_quiz_retry_is_visible_and_failure_keeps_progress(app_client):
    from courseark.errors import QuizStopped

    _, created = _run(app_client)
    task_id = created["task_ids"][0]
    _mark(app_client, task_id, "running")
    _feed(task_id, "work_plan", "范围", {"units": [
        {"id": "v", "kind": "video", "name": "视频"},
        {"id": "q1", "kind": "work", "name": "测验一"},
        {"id": "q2", "kind": "work", "name": "测验二"}], "sealed": True})
    _feed(task_id, "work_result", "完成", {"id": "v", "status": "succeeded"})
    _feed(task_id, "work_started", "开始", {"id": "q1", "status": "running"})
    _feed(task_id, "quiz_retry", "读取测验题目失败，HTTP 403。预计 12:01:03 自动重试一次",
          {"name": "测验一"}, level="warning", stage="work")
    detail = app_client.get(f"/api/tasks/{task_id}").json()
    assert "HTTP 403" in detail["live"]["activity"] and "12:01:03" in detail["live"]["activity"]
    failure = QuizStopped("读取测验题目失败，HTTP 403，平台拒绝访问", "测验一", True, 1)
    _feed(task_id, "work_result", failure.info["reason"],
          {"id": "q1", "status": "blocked", "detail": failure.info["reason"]})
    _feed(task_id, "task_failed", str(failure), {"stats": {"quiz_failure": failure.info}},
          level="error", stage="finish")
    for task in (app_client.get("/api/tasks").json()["items"][0],
                 app_client.get(f"/api/tasks/{task_id}").json()):
        assert task["status"] == "failed" and task["error"] == str(failure)
        assert task["stats"]["quiz_failure"] == failure.info
        assert task["progress"]["completed"] == 1 and task["progress"]["blocked"] == 1
        assert task["issues"]["count"] == 2


def test_task_failure_reason_names_the_unfinished_units(app_client):
    _, created = _run(app_client, username="13800003333")
    task_id = created["task_ids"][0]
    _mark(app_client, task_id, "running")
    _feed(task_id, "work_plan", "范围", {"units": [
        {"id": "v1", "name": "1.1 绪论", "kind": "video"},
        {"id": "w1", "name": "第一章测验", "kind": "work"},
        {"id": "v2", "name": "1.2 正文", "kind": "video"}], "sealed": True})
    # 真实链路里 detail 由 Worker 的 runtime.emit 补齐（见上一个用例），这里直接给
    _feed(task_id, "work_result", "播放超时", {"id": "v1", "status": "failed", "detail": "播放超时"})
    _feed(task_id, "work_result", "未作答", {"id": "w1", "status": "blocked",
                                            "detail": "3 道题未获得可靠答案，未提交"})
    _feed(task_id, "task_failed", "部分内容未完成，请在任务详情查看具体问题", {"stats": {"failed": 2}},
          level="warning", stage="finish")

    row = main_module.db.get_task(task_id)
    assert row["status"] == "failed"
    assert "3 个任务点未完成" in row["error"]
    assert "视频「1.1 绪论」：播放超时" in row["error"]
    assert "3 道题未获得可靠答案" in row["error"]

    listed = app_client.get("/api/tasks").json()["items"][0]
    assert listed["issues"]["count"] == 3
    assert "3 个任务点未完成" in listed["issues"]["summary"]
    assert listed["error"] == row["error"]

    detail = app_client.get(f"/api/tasks/{task_id}").json()
    assert [item["id"] for item in detail["issues"]["items"]] == ["v1", "w1", "v2"]
    assert detail["issues"]["items"][0]["detail"] == "播放超时"
    assert [unit["id"] for unit in detail["units"]] == ["v1", "w1", "v2"]
    assert detail["units"][2]["status"] == "pending"

    history = app_client.get("/api/history").json()["items"][0]
    assert history["issues"]["count"] == 3
    completed = app_client.get("/api/completed").json()["items"][0]
    assert "3 个任务点未完成" in completed["outcome"]["reason"]


def test_specific_worker_reasons_are_kept_verbatim(app_client):
    _, created = _run(app_client, username="13800003444")
    task_id = created["task_ids"][0]
    _mark(app_client, task_id, "running")
    _feed(task_id, "work_plan", "范围", {"units": [{"id": "v1", "name": "视频", "kind": "video"}]})
    _feed(task_id, "task_failed", "触发反爬虫验证: 需要人工验证", level="error")
    row = main_module.db.get_task(task_id)
    assert row["error"] == "触发反爬虫验证: 需要人工验证"
    # 单元还没处理到：如实报告为未完成，原因列仍是 Worker 给的具体原因
    assert app_client.get("/api/tasks").json()["items"][0]["issues"]["count"] == 1


def test_legacy_failure_text_is_made_specific_on_read(app_client):
    _, created = _run(app_client, username="13800003555")
    task_id = created["task_ids"][0]
    _mark(app_client, task_id, "failed", finished=True)
    main_module.db.update_task(task_id, error="部分内容未完成，请在任务详情查看具体问题",
                               stats_json=json.dumps({"work": {"units": {
                                   "a": {"id": "a", "name": "旧任务的视频", "kind": "video",
                                         "status": "failed"}}}}))
    listed = app_client.get("/api/tasks").json()["items"][0]
    assert "旧任务的视频" in listed["error"]
    assert "旧任务的视频" in listed["issues"]["summary"]


def test_successful_tasks_do_not_report_issues(app_client):
    _, created = _run(app_client, username="13800003666")
    task_id = created["task_ids"][0]
    main_module.db.update_task(task_id, stats_json=json.dumps({"work": {"units": {
        "a": {"id": "a", "name": "x", "kind": "video", "status": "succeeded"}}}}))
    _mark(app_client, task_id, "succeeded", finished=True)
    item = app_client.get("/api/tasks").json()["items"][0]
    assert item["issues"] is None and item["error"] == ""


# ============================================================
# 定时开始与排队信息
# ============================================================

def test_scheduled_task_waits_and_shows_when_it_starts(app_client, monkeypatch):
    starts_at = time.time() + 3600
    _, created = _run(app_client, username="13800003777", not_before=starts_at)
    task_id = created["task_ids"][0]
    assert created["not_before"] == pytest.approx(starts_at, abs=1)

    launched = []
    monkeypatch.setattr(main_module.manager, "_launch", lambda row: launched.append(row["id"]))
    detail = app_client.get(f"/api/tasks/{task_id}").json()
    assert detail["status"] == "pending" and detail["not_before"] == pytest.approx(starts_at, abs=1)
    assert detail["queue"]["reason"] == "scheduled" and detail["queue"]["position"] is None
    assert "自动开始" in detail["queue"]["label"]
    events = app_client.get(f"/api/tasks/{task_id}/events").json()["items"]
    assert "自动开始" in events[0]["message"]

    main_module.manager._tick()
    assert launched == []  # 还没到时间：不启动

    main_module.db.update_task(task_id, not_before=time.time() - 1)
    main_module.manager._tick()
    assert task_id in launched


def test_run_rejects_past_or_far_future_schedule(app_client):
    account = _account(app_client, "13800003888")
    target = [{"account_id": account["id"], "course_id": "c"}]
    past = app_client.post("/api/runs", json={"feature": "video", "targets": target,
                                              "not_before": time.time() - 600})
    assert past.status_code == 422 and "定时开始时间已经过去" in past.json()["detail"]
    far = app_client.post("/api/runs", json={"feature": "video", "targets": target,
                                             "not_before": time.time() + 400 * 86400})
    assert far.status_code == 422 and "一年以内" in far.json()["detail"]


def test_schedule_endpoint_sets_and_clears(app_client):
    _, created = _run(app_client, username="13800003999")
    task_id = created["task_ids"][0]
    starts_at = time.time() + 600
    response = app_client.post(f"/api/tasks/{task_id}/schedule", json={"not_before": starts_at})
    assert response.status_code == 200, response.text
    assert response.json()["not_before"] == pytest.approx(starts_at, abs=1)

    past = app_client.post(f"/api/tasks/{task_id}/schedule", json={"not_before": time.time() - 5})
    assert past.status_code == 409 and "已经过去" in past.json()["detail"]

    cleared = app_client.post(f"/api/tasks/{task_id}/schedule", json={"not_before": None})
    assert cleared.status_code == 200 and cleared.json()["not_before"] is None

    _mark(app_client, task_id, "running")
    late = app_client.post(f"/api/tasks/{task_id}/schedule", json={"not_before": starts_at})
    assert late.status_code == 409 and "只有排队中的任务" in late.json()["detail"]
    assert app_client.post("/api/tasks/ghost/schedule", json={"not_before": starts_at}).status_code == 404
    assert app_client.post(f"/api/tasks/{task_id}/schedule", json={"not_before": -5}).status_code == 422


def test_pending_tasks_survive_a_restart_and_keep_their_schedule(sandbox):
    db = Database()
    try:
        starts_at = time.time() + 3600
        db.create_task({"id": "later", "account_id": "a", "feature": "course_all",
                        "status": "pending", "params": {}, "not_before": starts_at})
        TaskManager(db, EventHub())._recover_interrupted()
        row = db.get_task("later")
        assert row["status"] == "pending" and row["not_before"] == starts_at
    finally:
        db.close()


class _Handle:
    def __init__(self, status="running"):
        self.status = status
        self.stop_requested_at = None
        self.force_stopped = False
        self.process = None


@pytest.fixture()
def manager(sandbox):
    db = Database()
    yield TaskManager(db, EventHub())
    db.close()


def _queue_task(db, task_id, account_id, status="pending", created_at=1.0, not_before=None):
    db.create_task({"id": task_id, "account_id": account_id, "feature": "course_all",
                    "course_id": task_id, "class_id": "k", "status": status, "params": {},
                    "created_at": created_at, "not_before": not_before})
    return db.get_task(task_id)


def test_queue_info_explains_why_a_task_is_waiting(manager):
    db = manager.db
    _queue_task(db, "a-running", "acc-a", status="running", created_at=0.5)
    manager._running = {"a-running": _Handle("running")}
    waiting_same = _queue_task(db, "a-queued", "acc-a", created_at=1.0)
    waiting_other = _queue_task(db, "b-queued", "acc-b", created_at=2.0)
    scheduled = _queue_task(db, "c-later", "acc-c", created_at=3.0, not_before=time.time() + 600)

    info = manager.queue_info([waiting_same, waiting_other, scheduled, db.get_task("a-running")])
    assert info["a-queued"]["reason"] == "account_busy" and info["a-queued"]["position"] == 1
    assert "同一账号" in info["a-queued"]["label"]
    assert info["b-queued"]["reason"] == "starting" and info["b-queued"]["position"] == 2
    assert info["c-later"]["reason"] == "scheduled" and info["c-later"]["position"] is None
    assert "a-running" not in info  # 非排队任务没有排队信息

    settings.save({"scheduler": {"max_active_workers": 1}})
    info = manager.queue_info([waiting_other])
    assert info["b-queued"]["reason"] == "slots_full"
    assert "1 个" in info["b-queued"]["label"]
    assert manager.queue_info([]) == {}


# ============================================================
# 批量控制
# ============================================================

def test_bulk_control_reports_each_task_outcome(app_client):
    _, created = _run(app_client, count=4, username="13800004040")
    t1, t2, t3, t4 = created["task_ids"]
    _mark(app_client, t1, "running")
    _mark(app_client, t3, "failed", finished=True)
    _mark(app_client, t4, "paused")

    paused = app_client.post("/api/tasks/control", json={"operation": "pause",
                                                         "task_ids": [t1, t2, t3, "ghost", t1]})
    assert paused.status_code == 200, paused.text
    body = paused.json()
    assert body["accepted"] == 1 and body["rejected"] == 3 and body["total"] == 4  # 重复 id 去重
    reasons = {item["id"]: item.get("reason") for item in body["items"]}
    assert "不需要暂停" in reasons[t2]
    assert "不能暂停" in reasons[t3]
    assert "不存在" in reasons["ghost"]
    assert main_module.db.get_task(t1)["status"] == "pausing"
    assert main_module.db.get_task(t2)["status"] == "pending"

    resumed = app_client.post("/api/tasks/control", json={"operation": "resume", "task_ids": [t3, t4]})
    items = {item["id"]: item for item in resumed.json()["items"]}
    assert items[t4]["status"] == "running" and "new_task_id" not in items[t4]
    assert items[t3]["new_task_id"] and items[t3]["new_task_id"] != t3
    assert main_module.db.get_task(items[t3]["new_task_id"])["status"] == "pending"
    # 原失败任务保持不变（历史还在）
    assert main_module.db.get_task(t3)["status"] == "failed"


def test_bulk_control_by_filter(app_client):
    _, created = _run(app_client, count=3, username="13800004141")
    t1, t2, t3 = created["task_ids"]
    _mark(app_client, t1, "failed", finished=True)
    _mark(app_client, t2, "interrupted", finished=True)

    response = app_client.post("/api/tasks/control",
                               json={"operation": "resume", "status": "failed,interrupted"})
    assert response.status_code == 200 and response.json()["accepted"] == 2
    assert main_module.db.count_tasks({"status": "pending"}) == 3  # t3 + 两个续跑

    stopped = app_client.post("/api/tasks/control", json={"operation": "stop", "status": "pending"})
    assert stopped.json()["accepted"] == 3
    assert main_module.db.count_tasks({"status": "stopped"}) == 3


def test_bulk_control_validation(app_client):
    no_target = app_client.post("/api/tasks/control", json={"operation": "stop"})
    assert no_target.status_code == 400 and no_target.json()["code"] == "missing_field"

    bad_state = app_client.post("/api/tasks/control", json={"operation": "stop", "status": "runing"})
    assert bad_state.status_code == 422 and "runing" in bad_state.json()["detail"]

    bad_operation = app_client.post("/api/tasks/control", json={"operation": "delete", "task_ids": ["x"]})
    assert bad_operation.status_code == 422
    assert main_module.db.count_tasks({"status": "stopped"}) == 0


# ============================================================
# 删除与清理
# ============================================================

def test_delete_task_removes_events_files_and_empty_run(app_client):
    _, created = _run(app_client, count=1, username="13800004242")
    task_id = created["task_ids"][0]
    _mark(app_client, task_id, "failed", finished=True)
    main_module.db.add_event(task_id, "acc", "log", "一条日志")
    os.makedirs(paths.CONTROL_DIR, exist_ok=True)
    with open(paths.control_path(task_id), "w", encoding="utf-8") as handle:
        handle.write("{}")

    _mark(app_client, task_id, "running")
    refused = app_client.delete(f"/api/tasks/{task_id}")
    assert refused.status_code == 409 and refused.json()["code"] == "invalid_state"
    assert "不能删除" in refused.json()["detail"]

    _mark(app_client, task_id, "failed", finished=True)
    done = app_client.delete(f"/api/tasks/{task_id}")
    assert done.status_code == 200 and done.json() == {"ok": True, "id": task_id}
    assert main_module.db.get_task(task_id) is None
    assert main_module.db.list_events(task_id) == []
    assert not os.path.exists(paths.control_path(task_id))
    # 批次里已经没有任务 → 批次一并清掉
    assert main_module.db.get_run(created["run_id"]) is None

    assert app_client.delete(f"/api/tasks/{task_id}").status_code == 404
    assert app_client.get(f"/api/tasks/{task_id}").status_code == 404


def _seed_history(db, account_id, prefix, status, finished_ago=0.0, course=None):
    task_id = f"{prefix}-{status}"
    db.create_task({"id": task_id, "run_id": f"run-{prefix}", "account_id": account_id,
                    "course_id": course or task_id, "class_id": "k", "feature": "course_all",
                    "status": status, "params": {}, "created_at": time.time() - finished_ago,
                    "course_name": f"课程 {prefix}"})
    if status != "pending":
        db.update_task(task_id, finished_at=time.time() - finished_ago)
    return task_id


def test_cleanup_preview_then_delete_only_terminal_tasks(app_client):
    account = _account(app_client, "13800004343")
    other = _account(app_client, "13800004444")
    db = main_module.db
    old_failed = _seed_history(db, account["id"], "a", "failed", finished_ago=30 * 86400)
    old_stopped = _seed_history(db, account["id"], "a", "stopped", finished_ago=30 * 86400)
    new_ok = _seed_history(db, account["id"], "a", "succeeded")
    active = _seed_history(db, account["id"], "a", "pending")
    others = _seed_history(db, other["id"], "b", "failed", finished_ago=30 * 86400)

    preview = app_client.post("/api/tasks/cleanup", json={
        "older_than_days": 7, "preview": True}).json()
    assert preview["preview"] is True and preview["count"] == 3
    assert preview["by_status"] == {"failed": 2, "stopped": 1}
    assert db.get_task(old_failed) is not None  # 预览不删

    done = app_client.post("/api/tasks/cleanup", json={"older_than_days": 7}).json()
    assert done["deleted"] == 3 and done["preview"] is False
    for task_id in (old_failed, old_stopped, others):
        assert db.get_task(task_id) is None
    assert db.get_task(new_ok) is not None and db.get_task(active) is not None

    scoped = app_client.post("/api/tasks/cleanup", json={
        "status": "succeeded", "account_id": account["id"]}).json()
    assert scoped["deleted"] == 1 and db.get_task(new_ok) is None

    refused = app_client.post("/api/tasks/cleanup", json={"status": "pending"})
    assert refused.status_code == 400 and "只能清理已结束" in refused.json()["detail"]
    assert db.get_task(active) is not None


def test_cleanup_by_ids_skips_active_and_keeps_latest_per_account(app_client):
    account = _account(app_client, "13800004545")
    db = main_module.db
    ids = [_seed_history(db, account["id"], f"k{index}", "failed", finished_ago=100 - index)
           for index in range(4)]
    active = _seed_history(db, account["id"], "k", "running")

    result = app_client.post("/api/tasks/cleanup", json={"task_ids": ids + [active]}).json()
    assert result["deleted"] == 4 and result["skipped_active"] == 1
    assert db.get_task(active) is not None

    for index in range(3):
        _seed_history(db, account["id"], f"m{index}", "failed", finished_ago=50 - index)
    kept = app_client.post("/api/tasks/cleanup", json={"keep_latest": 2}).json()
    assert kept["count"] == 1 and kept["deleted"] == 1
    assert db.count_tasks({"status": "failed"}) == 2


def test_retention_setting_deletes_expired_history(manager):
    db = manager.db
    old = _seed_history(db, "acc", "r", "failed", finished_ago=40 * 86400)
    recent = _seed_history(db, "acc", "r", "succeeded", finished_ago=3600)
    running = _seed_history(db, "acc", "r", "running")
    assert manager.cleanup_expired_tasks() == 0  # 默认不清理
    settings.save({"storage": {"task_retention_days": 30}})
    assert manager.cleanup_expired_tasks() == 1
    assert db.get_task(old) is None
    assert db.get_task(recent) is not None and db.get_task(running) is not None
    assert manager.cleanup_expired_tasks() == 0


def test_maintenance_prunes_events_and_history_without_breaking(manager, monkeypatch):
    db = manager.db
    old = _seed_history(db, "acc", "p", "failed", finished_ago=40 * 86400)
    db.add_event(old, "acc", "log", "老日志", ts=time.time() - 40 * 86400)
    settings.save({"storage": {"task_retention_days": 30, "log_retention_days": 7}})
    manager._run_maintenance()
    assert db.get_task(old) is None

    def boom(*args, **kwargs):
        raise RuntimeError("清理失败")

    monkeypatch.setattr(db, "prune_events", boom)
    manager._run_maintenance()  # 单步失败不抛出，另一项清理照常


def test_event_ids_are_never_reused_after_deleting_tasks(manager):
    """删掉最新的事件行后，新事件不能复用已被浏览器收到的 id（SSE 游标会把它当重复丢掉）。"""
    db = manager.db
    _seed_history(db, "acc", "e", "failed", finished_ago=86400)
    first = db.add_event("e-failed", "acc", "log", "第一条")
    second = db.add_event("e-failed", "acc", "log", "第二条")
    assert (first, second) == (1, 2)
    db.delete_tasks(["e-failed"])
    assert db._query("SELECT MAX(id) AS m FROM task_events")[0]["m"] is None
    third = db.add_event("other", "acc", "log", "删除后的新事件")
    assert third == 3

    path = db.path
    db.close()
    reopened = Database(path)   # 重启后水位仍在
    try:
        assert reopened.add_event("other", "acc", "log", "重启后") == 4
    finally:
        reopened.close()


def test_database_upgrades_old_files_in_place(tmp_path):
    """旧版本的数据文件没有 not_before 列：打开即升级，原数据保留。"""
    import sqlite3
    path = str(tmp_path / "old.db")
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE tasks (
            id TEXT PRIMARY KEY, run_id TEXT, account_id TEXT NOT NULL,
            account_label TEXT DEFAULT '', course_id TEXT DEFAULT '', class_id TEXT DEFAULT '',
            cpi TEXT DEFAULT '', course_name TEXT DEFAULT '', feature TEXT NOT NULL,
            status TEXT DEFAULT 'pending', params_json TEXT DEFAULT '{}',
            progress_json TEXT DEFAULT '{}', stats_json TEXT DEFAULT '{}', error TEXT DEFAULT '',
            created_at REAL NOT NULL, started_at REAL, finished_at REAL);
        INSERT INTO tasks(id, account_id, feature, status, created_at) VALUES ('old', 'a', 'video', 'succeeded', 1);
    """)
    conn.commit()
    conn.close()
    db = Database(path)
    try:
        assert db.get_task("old")["status"] == "succeeded"
        db.update_task("old", not_before=123.0)
        assert db.get_task("old")["not_before"] == 123.0
    finally:
        db.close()


def test_retry_is_idempotent_beyond_one_hundred_active_tasks(manager):
    """在途任务超过 100 条时，续跑仍要认出「同一门课已经在排队」。"""
    db = manager.db
    account = accounts.create_account("13800004646", "pw")
    for index in range(150):
        _queue_task(db, f"q-{index}", account["id"], created_at=1.0 + index)
    original = {"id": "origin", "run_id": "run-o", "account_id": account["id"],
                "course_id": "q-7", "class_id": "k", "cpi": "1", "course_name": "q-7",
                "feature": "course_all", "status": "failed", "params": {"x": 1}}
    db.create_task(original)
    retried = manager.retry_task("origin")
    assert retried["id"] == "q-7"
    assert manager.retry_task("origin")["id"] == "q-7"
    assert db.count_tasks({"status": "pending"}) == 150


def test_find_active_duplicate_ignores_stopping_tasks(manager):
    db = manager.db
    _queue_task(db, "stopping-one", "acc", status="stopping")
    assert db.find_active_duplicate("acc", "stopping-one", "k", "course_all") == []
    _queue_task(db, "paused-one", "acc", status="paused")
    assert [row["id"] for row in db.find_active_duplicate("acc", "paused-one", "k", "course_all")] == \
        ["paused-one"]


def test_retry_log_link_tracks_source_cleanup(app_client):
    _, run = _run(app_client)
    source = run["task_ids"][0]
    _mark(app_client, source, "failed", finished=True)
    result = app_client.post(f"/api/tasks/{source}/retry")
    assert result.status_code == 201
    retry = result.json()["id"]
    detail = app_client.get(f"/api/tasks/{retry}").json()
    assert detail["retry_of"] == source and detail["retry_source_available"] is True
    assert app_client.delete(f"/api/tasks/{source}").is_success
    detail = app_client.get(f"/api/tasks/{retry}").json()
    assert detail["retry_of"] == source and detail["retry_source_available"] is False


def test_retry_log_link_rejects_different_target(app_client):
    _, run = _run(app_client, count=2)
    first, second = run["task_ids"]
    main_module.db._execute("UPDATE tasks SET retry_of = ? WHERE id = ?", (first, second))
    detail = app_client.get(f"/api/tasks/{second}").json()
    assert detail["retry_source_available"] is False


def test_retry_only_reuses_matching_effective_params(app_client):
    params = {"selection": {"mode": "selected", "ids": ["first"]}, "answer": {"auto_submit": False}}
    account, run = _run(app_client, feature="independent_homework", params=params)
    original = run["task_ids"][0]
    _mark(app_client, original, "failed", finished=True)
    target = {"account_id": account["id"], "course_id": "c0", "class_id": "k0"}
    for other in ("second", "third", "fourth", "fifth", "sixth", "seventh"):
        existing = app_client.post("/api/runs", json={
            "feature": "independent_homework", "targets": [target],
            "params": {**params, "selection": {"mode": "selected", "ids": [other]}},
        })
        assert existing.status_code == 201
    for operation in ("retry", "resume"):
        conflict = app_client.post(f"/api/tasks/{original}/{operation}")
        assert conflict.status_code == 409
        assert "范围不同" in conflict.json()["detail"]
    assert main_module.db.count_tasks({"status": "pending"}) == 6
    # 第六条之后的相同范围也必须识别出来，不能复用第一条不同范围的任务。
    same = app_client.post("/api/runs", json={
        "feature": "independent_homework", "targets": [target], "params": params,
    }).json()["task_ids"][0]
    reused = app_client.post(f"/api/tasks/{original}/retry").json()
    assert reused["id"] == same and reused["retry_reused"] is True
    assert main_module.db.count_tasks({"status": "pending"}) == 7
    bulk = app_client.post("/api/tasks/control", json={"task_ids": [original], "operation": "resume"}).json()
    assert bulk["items"][0]["new_task_id"] == same and bulk["items"][0]["retry_reused"] is True


def test_selected_entries_cannot_be_applied_to_multiple_classes(app_client):
    account = _account(app_client)
    response = app_client.post("/api/runs", json={
        "feature": "independent_homework",
        "targets": [{"account_id": account["id"], "course_id": "c", "class_id": group}
                    for group in ("one", "two")],
        "params": {"selection": {"mode": "selected", "ids": ["a"]}},
    })
    assert response.status_code == 400
    assert main_module.db.count_tasks({}) == 0


def test_conflicting_exam_target_cannot_be_replayed(manager):
    account = accounts.create_account("13800004640", "pw")
    url = ("https://mooc1.chaoxing.com/exam-ans/exam/test/reVersionTestStartNew?"
           "courseId=1&classId=2&tId=3&id=4&enc=sample")
    row = manager.db.create_task({
        "id": "mismatch", "account_id": account["id"], "course_id": "1", "class_id": "3",
        "feature": "exam", "status": "failed", "params": {"exam": {"url": url}},
    })
    with pytest.raises(ValueError, match="任务参数"):
        manager.retry_task("mismatch")
    with pytest.raises(ValueError, match="任务参数"):
        manager._build_task_payload(row, account)
    assert manager.db.count_tasks({"status": "pending"}) == 0


def test_worker_receives_normalized_snapshot_and_retry_keeps_original(manager):
    account = accounts.create_account("13800004641", "pw")
    raw = {"selection": {"mode": "selected", "ids": [" a ", "a"]}, "answer": {"auto_submit": "false"}}
    manager.db.create_task({
        "id": "legacy", "account_id": account["id"], "course_id": "c", "class_id": "k",
        "feature": "independent_homework", "status": "failed", "params": raw,
    })
    new = manager.retry_task("legacy")
    assert json.loads(new["params_json"]) == raw
    payload = manager._build_task_payload(new, {**account, "password": "pw"})
    assert payload["params"]["selection"]["ids"] == ["a"]
    assert payload["params"]["answer"]["auto_submit"] is False
