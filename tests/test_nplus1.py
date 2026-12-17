# -*- coding: utf-8 -*-
"""T5 5.6：列表端点 SQL 语句数上界回归

用 sqlite3 set_trace_callback 统计一次请求触发的 SQL 条数：
- /api/tasks?limit=100        未完成单元数必须走一次批量预取，不能逐行查询
- /api/completed?limit=30     逐题明细必须走一次批量预取
- /api/workspace/accounts     跨账号批量汇总及分页

阈值取实测值上浮少量余量，防止未来改动悄悄退回 N+1。
"""
import pytest
from fastapi.testclient import TestClient

from app import accounts, main as main_module


@pytest.fixture()
def app_client(sandbox):
    """使用统一隔离路径，避开调度器的后台轮询对 SQL 计数的干扰。"""
    client = TestClient(main_module.create_app(), base_url="http://127.0.0.1:8848")
    yield client, main_module.db
    client.close()


def _seed_workspace(client, db, n_tasks=30):
    """1 账号 + n_tasks 任务（一半带 work_plan/work_result，一半 succeeded）"""
    created = client.post("/api/accounts", json={
        "username": "13800007777", "password": "pwd123", "label": "压测账号",
    })
    assert created.status_code == 201, created.text
    account_id = created.json()["id"]
    db.create_run("run-nplus1", n_tasks)
    for i in range(n_tasks):
        status = "succeeded" if i % 2 == 0 else "running"
        task_id = f"np-{i:03d}"
        db.create_task({
            "id": task_id, "run_id": "run-nplus1", "account_id": account_id,
            "account_label": "压测账号", "course_id": f"c{i}", "class_id": "k1",
            "cpi": "cpi1", "course_name": f"课程 {i}", "feature": "course_all",
            "status": status, "params": {}, "created_at": 1000.0 + i,
        })
        if status == "succeeded":
            continue
        units = [{"id": f"ch{i}-{j}", "name": f"章节 {j}", "kind": "video"}
                 for j in range(10)]
        db.add_event(task_id, account_id, "work_plan", "计划", stage="task",
                     payload={"units": units})
        for j in range(5):
            db.add_event(task_id, account_id, "work_result", "完成", stage="task",
                         payload={"id": f"ch{i}-{j}", "status": "succeeded"})
        if i % 2 == 1:
            for j in range(4):
                db.add_event(task_id, account_id, "answer_result", "作答", stage="answer",
                             payload={"media": f"m{j}", "index": j, "total": 4,
                                      "question": "题目", "answer": "A", "source": "ai",
                                      "status": "answered"})
    return account_id


def _count_sql(db, fn):
    # 预置事件的写入不属于被测读取操作，先排空缓冲。
    db.flush_events()
    count = {"n": 0}

    def tracer(statement):
        count["n"] += 1

    db._conn.set_trace_callback(tracer)
    try:
        fn()
    finally:
        db._conn.set_trace_callback(None)
    return count["n"]


def test_tasks_list_sql_upper_bound(app_client):
    """/api/tasks 未完成单元数走批量预取：SQL 数不随任务数线性增长"""
    client, db = app_client
    _seed_workspace(client, db, n_tasks=30)
    baseline = _count_sql(db, lambda: client.get("/api/tasks?limit=100"))
    # 30 任务 → 列表 1 + count 1 + plans 1 + results 1 ≈ 4；给宽裕上界 12
    assert baseline <= 12, f"/api/tasks SQL 数 {baseline} 超过上界（疑似 N+1 回退）"


def test_completed_sql_upper_bound(app_client):
    """/api/completed 逐题明细走批量预取：SQL 数不随任务数线性增长"""
    client, db = app_client
    _seed_workspace(client, db, n_tasks=30)
    baseline = _count_sql(db, lambda: client.get("/api/completed?limit=30"))
    assert baseline <= 12, f"/api/completed SQL 数 {baseline} 超过上界（疑似 N+1 回退）"


def test_workspace_sql_upper_bound(app_client):
    """/api/workspace/accounts 跨账号批量汇总及分页"""
    client, db = app_client
    _seed_workspace(client, db, n_tasks=30)
    baseline = _count_sql(db, lambda: client.get("/api/workspace/accounts"))
    assert baseline <= 10, f"/api/workspace/accounts SQL 数 {baseline} 超过上界"


def test_workspace_course_history_is_not_truncated_to_the_account_recent_list(app_client):
    client, db = app_client
    account_id = _seed_workspace(client, db, n_tasks=32)
    db.replace_courses(account_id, [{"course_id": "c0", "class_id": k} for k in ("k1", "k2", "k3")])
    for task_id, group, feature, status in [
        ("before", "k1", "course_all", "failed"),
        ("other-class", "k2", "course_all", "interrupted"),
        ("other-feature", "k1", "exam", "stopped"),
        ("not-listed", "k1", "download", "succeeded"),
    ]:
        db.create_task({"id": task_id, "account_id": account_id, "course_id": "c0",
                        "class_id": group, "feature": feature, "status": status, "created_at": 999})
    db.create_task({"id": "other-account", "account_id": "another", "course_id": "c0",
                    "class_id": "k3", "feature": "exam", "status": "succeeded"})
    profile, = client.get("/api/workspace/accounts").json()["items"]
    assert profile["account"]["course_count"] == 3
    assert len(profile["recent"]) == 12
    assert not any(task["course_id"] == "c0" for task in profile["recent"])
    first, second, third = profile["courses"]
    assert first["task_history"] == {
        "course_all": {"id": "np-000", "status": "succeeded", "count": 2},
        "exam": {"id": "other-feature", "status": "stopped", "count": 1},
    }
    assert second["task_history"] == {"course_all": {"id": "other-class", "status": "interrupted", "count": 1}}
    assert third["task_history"] == {}


def test_truncated_work_plan_uses_the_full_sealed_snapshot(app_client):
    client, db = app_client
    units = {str(i): {"id": str(i), "name": "模拟视频" * 6} for i in range(125)}
    for i in range(72):
        units[str(i)]["status"] = "succeeded"
    db.create_task({"id": "large-plan", "account_id": "test", "feature": "course_all", "status": "running",
                    "stats": {"work": {"sealed": True, "units": units}}})
    db.add_event("large-plan", "test", "work_plan", "计划", payload={"units": list(units.values())})
    assert "truncated" in db.list_events("large-plan")[0]["payload_json"]
    detail = client.get("/api/tasks/large-plan").json()
    assert detail["unfinished_units"] == 53
    assert client.get("/api/tasks").json()["items"][0]["unfinished_units"] == 53


def test_task_timeline_limits_only_matching_events(app_client):
    client, db = app_client
    account_id = _seed_workspace(client, db, n_tasks=1)
    db.add_event("np-000", account_id, "work_started", "开始", payload={"id": "v1"})
    for _ in range(510):
        db.add_event("np-000", account_id, "media_progress", "进度")
    db.add_event("np-000", account_id, "work_result", "此前已完成",
                 payload={"id": "v1", "status": "succeeded"})
    rows = client.get("/api/tasks/np-000").json()["unit_timeline"]
    assert [row["event"] for row in rows] == ["work_started", "work_result"]
    assert rows[1]["status"] == "already_done"
    assert main_module._unit_timeline("np-000", limit=1) == rows[1:]


def test_many_accounts_constant_queries_and_separate_history(app_client, monkeypatch):
    client, db = app_client
    ids = []
    for index in range(20):
        key = accounts.create_account(f"1380000{index:04d}", "test-password")["id"]
        ids.append(key)
        db.replace_courses(key, [{"course_id": "same", "class_id": key, "name": f"课程 {index}"}])
        statuses = ["succeeded"] * 14 + ["failed", "interrupted", "paused", "running", "pending"]
        for number, status in enumerate(statuses):
            db.create_task({"id": f"{key}-{number:02}", "account_id": key, "feature": "exam",
                            "status": status, "created_at": 1000 + number})
        db.create_task({"id": f"hidden-{key}", "account_id": key,
                        "feature": "learn_count", "status": "failed"})
    main_module.sessions.save(ids[-1], [{"name": "sid", "value": "private"}])
    loads = []
    original = main_module.sessions._all

    def load_sessions():
        loads.append(True)
        return original()

    monkeypatch.setattr(main_module.sessions._get(), "_all", load_sessions)
    responses = []
    count = _count_sql(db, lambda: responses.append(client.get("/api/workspace/accounts")))
    assert count <= 10
    assert len(loads) == 1
    assert responses[0].status_code == 200
    assert "private" not in responses[0].text
    groups = responses[0].json()["items"]
    assert len(groups) == len(ids)
    for group in groups:
        key = group["account"]["id"]
        assert group["account"]["session"]["has_session"] == (key == ids[-1])
        assert [c["class_id"] for c in group["courses"]] == [key]
        assert group["counts"] == {"active": 1, "pending": 1, "paused": 1,
                                    "succeeded": 14, "failed": 2}
        assert [item["status"] for item in group["tasks"]] == ["pending", "running", "paused"]
        assert [item["id"] for item in group["recent"]] == [
            f"{key}-{number:02}" for number in range(15, 3, -1)]
    assert _count_sql(db, lambda: responses.append(client.get("/api/accounts"))) == 1
    assert all(item["course_count"] == 1 for item in responses[-1].json()["items"])
    assert len(loads) == 2


def test_event_batch_over_expression_and_binding_limits(app_client):
    _, db = app_client
    ids = [f"task-{i}" for i in range(1201)]
    offsets = {}
    for key in (ids[0], ids[399], ids[400], ids[999], ids[1200]):
        db.add_event(key, "a", "work_result", "previous")
        offsets[key] = db.add_event(key, "a", "work_plan", "latest")
        db.add_event(key, "a", "work_result", "one")
        db.add_event(key, "a", "work_result", "two")
    plans = db.work_plans_batch(ids)
    assert plans.keys() == offsets.keys()
    cursors = {key: plan["id"] for key, plan in plans.items()}
    result = db.events_after_batch(ids + ids, cursors, "work_result", 5)
    assert set(result) == set(ids)
    assert result[ids[741]] == []
    for key in offsets:
        assert [row["message"] for row in result[key]] == ["one", "two"]
    last = db.events_after_batch(ids, cursors, "work_result", 1)
    assert last[ids[1200]][0]["message"] == "two"


def test_batch_methods_shape(app_client):
    """三个批量方法返回形状契约"""
    client, db = app_client
    _seed_workspace(client, db, n_tasks=6)
    ids = [f"np-{i:03d}" for i in range(6)]
    plans = db.work_plans_batch(ids)
    assert set(plans.keys()) <= set(ids)
    results = db.events_after_batch(ids, {tid: 0 for tid in ids}, "work_result", 2000)
    assert set(results.keys()) == set(ids)
    answers = db.answers_batch(ids, 500)
    assert set(answers.keys()) == set(ids)
    for tid in ("np-001", "np-003", "np-005"):
        assert len(answers[tid]) == 4
        assert answers[tid][0]["event"] == "answer_result"


def test_live_history_and_run_counts_are_batched(app_client):
    client, db = app_client
    _seed_workspace(client, db, n_tasks=40)
    for i in range(1, 40, 2):
        db.update_task(f"np-{i:03d}", started_at=1234)
    for i in range(140):
        db.add_event("np-001", "a", "log", f"普通消息 {i}")
    db.add_event("np-001", "a", "media_progress", "视频进度", stage="video",
                 payload={"name": "当前课程", "current": 20, "total": 80})

    responses = []
    count = _count_sql(db, lambda: responses.append(client.get("/api/tasks?include_live=1")))
    assert count <= 10
    live = {row["id"]: row.get("live") for row in responses[-1].json()["items"]}
    single = client.get("/api/tasks/np-001").json()["live"]
    assert live["np-001"]["activity"] == single["activity"]
    assert "当前课程" in single["activity"]
    assert live["np-001"]["unit"] == single["unit"]
    assert live["np-002"] is None
    assert db.latest_events_batch(["np-001"], 60, business=True)["np-001"] == db.list_events(
        "np-001", limit=60, latest=True, business=True)

    for i in range(1, 40, 2):
        db.set_task_status(f"np-{i:03d}", "failed")
        db.create_run(f"empty-{i}", 0)
    count = _count_sql(db, lambda: responses.append(client.get("/api/completed?limit=100")))
    assert count <= 8
    items = responses[-1].json()["items"]
    assert len(items) == 40
    assert all(row["unfinished_units"] == (5 if row["status"] == "failed" else 0) for row in items)
    assert _count_sql(db, lambda: responses.append(client.get("/api/runs"))) == 1
    counts = {row["id"]: row["tasks"] for row in responses[-1].json()["items"]}
    assert counts["run-nplus1"] == 40
    assert counts["empty-1"] == 0
