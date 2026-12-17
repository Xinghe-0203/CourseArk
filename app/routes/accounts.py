"""账号路由：账号 CRUD、课程同步、学习通会话（一键登录）、课程与目录查询。"""

from fastapi import APIRouter, Body, HTTPException, Request

from .. import accounts, catalog_service, sync_service
from ..errors import ApiError
from ..task_model import COURSE_FEATURES
from .. import main

router = APIRouter()


_RECOVER_ACTION = ("请在「账号」页点击「从备份恢复」；或手动把 data/accounts.json.bak 复制为 "
                   "accounts.json 后重启本机服务")


@router.get("/api/accounts")
def list_accounts():
    items = accounts.list_accounts()
    counts = main.db.course_counts() if items else {}
    sessions = main.sessions.statuses(item["id"] for item in items) if items else {}
    live = sync_service.live_snapshots()
    items = [sync_service.account_view(item, sessions[item["id"]], counts.get(item["id"], 0), live)
             for item in items]
    payload = {"items": items}
    # 账号文件损坏：列表为空并不是「还没有账号」，必须把原因和恢复方式一起带回去
    status = accounts.storage_status()
    if not status["ok"]:
        payload["storage"] = status
    return payload


@router.post("/api/accounts/sync-on-open")
def sync_on_open(request: Request):
    return {"started": main.sync_on_open(request.app)}


@router.post("/api/accounts/recover")
def recover_accounts_file():
    """账号文件损坏时，用最近的完好备份恢复（损坏文件另存保留）。"""
    try:
        return accounts.recover_from_backup()
    except accounts.AccountsFileError as exc:
        raise ApiError(409, str(exc), code="accounts_backup_missing",
                       action="请手动修复 data/accounts.json 后重启本机服务")


def _start_saved_login(account):
    if not account.get("enabled") or main._auto_sync_disabled():
        return account
    try:
        result = main.fetch_session(account["id"])
    except (RuntimeError, KeyError):
        # 保存已成功，不能返回创建失败让用户重复添加。
        return {**account, "login_started": False, "login_error": "账号已保存，未能启动验证，请手动验证登录"}
    return {**account, "login_started": result["started"]}


@router.post("/api/accounts", status_code=201)
def create_account(payload: main.AccountCreate):
    try:
        account = accounts.create_account(payload.username.strip(), payload.password,
                                          payload.label, payload.enabled)
        return _start_saved_login(account)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except accounts.AccountsFileError as exc:
        raise ApiError(503, str(exc), code="accounts_file_corrupt", action=_RECOVER_ACTION)


def _ensure_idle(account_id):
    if sync_service.is_syncing(account_id) or main.db.count_tasks({
        "account_id": account_id, "status": ",".join(main.ACTIVE_STATES),
    }):
        raise HTTPException(status_code=409, detail="账号正在同步或有未结束的任务，请先停止任务再更换或删除账号")


@router.patch("/api/accounts/{account_id}")
def update_account(account_id: str, payload: main.AccountUpdate):
    updates = payload.model_dump(exclude_none=True)
    if "username" in updates:
        updates["username"] = updates["username"].strip()
    try:
        previous = accounts.get_account(account_id, public=False)
        if not previous:
            raise KeyError("账号不存在")
        identity_changed = bool(updates.get("username") and updates["username"] != previous["username"])
        password_changed = bool(updates.get("password") and updates["password"] != previous["password"])
        if identity_changed:
            _ensure_idle(account_id)
        account = accounts.update_account(account_id, updates)
        if password_changed or (previous.get("enabled") and not account["enabled"]):
            sync_service.cancel_account(account_id)
        if identity_changed or password_changed:
            main.sessions.drop(account_id)
            main.db.delete_catalog(account_id)
        if identity_changed:
            main.db.replace_courses(account_id, [])
        if identity_changed or password_changed or (account["enabled"] and not previous.get("enabled")):
            return _start_saved_login(account)
        return account
    except KeyError:
        raise HTTPException(status_code=404, detail="账号不存在")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except accounts.AccountsFileError as exc:
        raise ApiError(503, str(exc), code="accounts_file_corrupt", action=_RECOVER_ACTION)


@router.delete("/api/accounts/{account_id}")
def delete_account(account_id: str):
    _ensure_idle(account_id)
    try:
        removed = accounts.delete_account(account_id)
    except accounts.AccountsFileError as exc:
        raise ApiError(503, str(exc), code="accounts_file_corrupt", action=_RECOVER_ACTION)
    if not removed:
        raise HTTPException(status_code=404, detail="账号不存在")
    main.sessions.drop(account_id)
    main.db.delete_catalog(account_id)
    main.db.replace_courses(account_id, [])
    return {"ok": True}


@router.post("/api/accounts/{account_id}/sync")
def sync_account(account_id: str):
    try:
        result = sync_service.sync_account(main.db, main.hub, account_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="账号不存在")
    except RuntimeError as exc:
        # 子进程拉不起来（解释器/脚本缺失、被安全软件拦截）：服务暂时不可用，不是请求有误
        raise ApiError(503, str(exc), code="sync_unavailable",
                       action="请到「设置 → 环境自检」查看运行环境后重试")
    if not result["started"]:
        raise HTTPException(status_code=409, detail=result["reason"])
    return result


# ---------------- 学习通会话（一键登录网页） ----------------

@router.get("/api/accounts/{account_id}/session/cookies")
def session_cookies_export(account_id: str):
    """导出已保存会话的 Cookie（供桌面端「应用内验证窗」注入登录态）。

    服务只监听本机回环，Cookie 不出本机；无会话时 409 提示先获取会话。
    """
    if not accounts.get_account(account_id):
        raise HTTPException(status_code=404, detail="账号不存在")
    snapshot = main.sessions.browser_snapshot(account_id)
    if not snapshot["items"]:
        raise HTTPException(status_code=409, detail="该账号还没有可用会话，请先获取会话")
    return snapshot


@router.post("/api/accounts/{account_id}/session/cookies")
def session_cookies_import(account_id: str, payload: dict = Body(default={})):
    """把验证窗里完成人机验证后的 Cookie 写回会话缓存。

    会话版本与原账号必须匹配。任务进程仍自行登录，窗口的 Cookie 仅更新本机浏览器缓存。
    """
    if not accounts.get_account(account_id):
        raise HTTPException(status_code=404, detail="账号不存在")
    items = payload.get("items")
    if not isinstance(items, list) or not items:
        raise HTTPException(status_code=400, detail="缺少 Cookie 列表")
    if not all(isinstance(c, dict) and c.get("name") and c.get("value") is not None
               for c in items):
        raise HTTPException(status_code=400, detail="Cookie 列表格式不正确")
    clean = main.sessions.normalize_cookies(items)
    if len(clean) != len(items):
        raise HTTPException(status_code=400, detail="Cookie 域名或有效期不符合学习通会话要求")
    try:
        revision = main.sessions.save_browser_cookies(account_id, clean, payload.get("revision"))
    except KeyError:
        raise HTTPException(status_code=404, detail="账号不存在")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return {"ok": True, "count": len(clean), "revision": revision}


@router.get("/api/accounts/{account_id}/session")
def session_status(account_id: str):
    if not accounts.get_account(account_id):
        raise HTTPException(status_code=404, detail="账号不存在")
    return main.sessions.status(account_id)


@router.post("/api/accounts/{account_id}/session")
def session_fetch(account_id: str):
    """用账号密码换取登录 Cookie 并保存（供一键打开学习通使用）"""
    try:
        result = main.fetch_session(account_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="账号不存在")
    except RuntimeError as exc:
        raise ApiError(503, str(exc), code="session_unavailable",
                       action="请稍后重试；若持续出现，请到「设置 → 环境自检」查看运行环境")
    if not result["started"]:
        raise HTTPException(status_code=409, detail=result["reason"])
    return result


@router.delete("/api/accounts/{account_id}/session")
def session_drop(account_id: str):
    if not accounts.get_account(account_id):
        raise HTTPException(status_code=404, detail="账号不存在")
    main.sessions.drop(account_id)
    return {"ok": True}


@router.post("/api/accounts/{account_id}/open-chaoxing")
def open_chaoxing(account_id: str, payload: dict = Body(default={})):
    """
    一键用已保存会话打开学习通网页（浏览器直接进入登录态）

    未保存会话时自动先用账号密码取一次会话（阻塞到取完），
    避免用户还要手动点两次。
    """
    if not accounts.get_account(account_id):
        raise HTTPException(status_code=404, detail="账号不存在")
    auto_fetch = payload.get("auto_fetch", True)

    status = main.sessions.status(account_id)
    if not status.get("has_session") or (auto_fetch and not status.get("fresh")):
        if not auto_fetch:
            raise HTTPException(status_code=409, detail="该账号还没有可用会话，请先获取会话")
        try:
            result = main.fetch_session(account_id, blocking=True)
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        if not result.get("started") or not main.sessions.last_result(account_id).get("ok"):
            raise HTTPException(status_code=409, detail=result.get("reason") or
                                main.sessions.last_result(account_id).get("message") or "会话获取失败")
        status = main.sessions.status(account_id)
        if not status.get("has_session"):
            raise HTTPException(
                status_code=409,
                detail=main.sessions.last_result(account_id).get("message")
                or "会话获取失败，请检查账号密码")

    try:
        return main.sessions.open_browser(account_id, payload.get("url", ""))
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.get("/api/accounts/{account_id}/courses")
def account_courses(account_id: str):
    account = accounts.get_account(account_id)
    if not account:
        raise HTTPException(status_code=404, detail="账号不存在")
    rows = main.db.list_courses(account_id)
    live = sync_service.live_snapshots(with_courses=True).get(account_id)
    items = sync_service.course_views(rows, live)
    return {
        "items": items,
        "synced_at": account.get("last_sync_at"),
        "sync_status": account.get("last_sync_status", ""),
        "stale": account.get("last_sync_status") in ("failed", "partial"),
        "syncing": live is not None,
        "sync_progress": (live or {}).get("progress") or None,
    }


# ---------------- 课程目录（独立作业 / 独立考试） ----------------

@router.get("/api/accounts/{account_id}/courses/{course_id}/catalog")
def course_catalog(account_id: str, course_id: str, kind: str = "work",
                   refresh: bool = False, class_id: str = ""):
    """列出课程下待做的作业 / 考试；默认缓存 600 秒，refresh=true 强制重取"""
    try:
        return catalog_service.fetch_catalog(main.db, account_id, course_id,
                                             kind=kind, refresh=refresh, class_id=class_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="账号不存在")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


# ---------------- 账号级任务批量控制 ----------------

_ACCOUNT_CONTROL = {
    'pause': 'running,starting,logging_in,loading_courses',
    'resume': 'paused',
    'stop': 'pending,starting,logging_in,loading_courses,running,pausing,paused,stopping',
}


@router.post('/api/accounts/{account_id}/tasks/{operation}')
def account_task_control(account_id: str, operation: str):
    """对该账号在课程页管理的全部任务（课程任务点 / 独立作业 / 独立考试）批量下达指令。"""
    if not accounts.get_account(account_id):
        raise HTTPException(status_code=404, detail='账号不存在')
    if operation not in _ACCOUNT_CONTROL:
        raise ApiError(400, '批量指令仅支持暂停、继续和停止', code="invalid_operation",
                       action="请在任务页使用「重新执行」来重跑已结束的任务")
    db = main.db
    filters = {'account_id': account_id, 'feature': ','.join(COURSE_FEATURES),
               'status': _ACCOUNT_CONTROL[operation]}
    targets, offset = [], 0
    while True:
        rows = db.list_tasks(filters, limit=500, offset=offset)
        targets.extend(row['id'] for row in rows)
        if len(rows) < 500:
            break
        offset += len(rows)
    result = main.manager.control_many(targets, operation)
    # changed 是历史字段名，实际含义是「没有接受指令的任务数」（界面与测试都在用）
    return {'account_id': account_id, 'operation': operation, 'accepted': result['accepted'],
            'changed': result['rejected'], 'total': result['total'], 'items': result['items']}
