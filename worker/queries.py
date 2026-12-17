"""只读作业共用的生命周期。成功时仅写入一次私有结果。"""
from courseark import runtime
from courseark.config import job_options
from courseark.context import execution_scope
from courseark.errors import AntispiderException, LoginException, humanize_error
from courseark.platform.http import get_client

from . import common
from .login import login, locate_course


def session_info(user, job, sink):
    cookies = [
        {"name": item.name, "value": item.value, "domain": item.domain or ".chaoxing.com",
         "path": item.path or "/", "expires": int(item.expires) if item.expires else None,
         "secure": bool(item.secure)}
        for item in get_client().session.cookies if item.value is not None
    ]
    return {"cookies": cookies, "display_name": user.name, "uid": user.uid}


def normalize_work_item(item: dict) -> dict:
    return {
        "id": str(item.get("work_id") or ""),
        "title": item.get("title") or "未命名作业",
        "status": item.get("status") or "",
        "time_left": item.get("time_left") or "",
        "valid": bool(item.get("valid", True)),
    }


def normalize_exam_item(item: dict) -> dict:
    return {
        "id": str(item.get("exam_id") or item.get("id") or ""),
        "title": item.get("title") or "未命名考试",
        "status": item.get("status") or "",
        "start_time": item.get("start_time") or "",
        "end_time": item.get("end_time") or "",
        "limit_time": item.get("limit_time"),
        "valid": bool(item.get("valid", True)),
    }


def catalog(user, job, sink):
    course = locate_course(user, job)
    if course is None:
        raise ValueError("未找到对应的课程和班级，请先同步该账号的课程列表")
    if job["kind"] == "work":
        items = [normalize_work_item(item) for item in course.get_work_list()]
    else:
        items = [normalize_exam_item(item) for item in course.get_exam_list()]
    return {"items": items}


def sync_courses(user, job, sink):
    """先保留完整名册，再逐门填进度。失败或未尝试的进度交给服务端合并。"""
    courses = [
        {"course_id": str(course.course_id), "class_id": str(course.class_id),
         "cpi": str(course.cpi), "name": course.course_name, "author": course.course_author,
         "if_open": bool(course.if_open), "progress_available": False}
        for course in user.course_list
    ]
    # 缓存只由服务端为自动同步构造，必须连同班级、选课标识一起匹配。
    reusable = {tuple(key) for key in job.get("recent_courses", [])}
    pending = []
    for index, item in enumerate(courses):
        if not item["if_open"]:
            continue
        if (item["course_id"], item["class_id"], item["cpi"]) in reusable:
            item["progress_reused"] = True
        else:
            pending.append(index)
    total = len(pending)
    sink.emit("sync_roster", "课程名单已就绪", stage="course",
              payload={"courses": [c.copy() for c in courses], "display_name": user.name})
    errors = []
    consecutive = 0
    if not user.name and hasattr(user, "read_nickname"):
        try:
            user.read_nickname()
        except runtime.StopRequested:
            raise
        except AntispiderException as exc:
            # 个人页触发平台限制时同样停止追加请求。
            errors.append({"error": humanize_error(exc)[:240]})
            pending = []
        except Exception:
            # 昵称缺失不能使已取得的课程名单失效。
            pass
        if user.name:
            sink.emit("sync_identity", "已获取平台昵称", stage="course",
                      payload={"display_name": user.name})
    for done_count, index in enumerate(pending, 1):
        runtime.checkpoint()
        course, item = user.course_list[index], courses[index]
        progress = {"done": done_count, "total": total, "index": index, "course": item["name"]}
        try:
            done, count = course.get_mission_progress()
            if not 0 <= done <= count:
                raise ValueError("任务点进度超出范围")
            item.update(mission_fn=done, mission_all=count, progress_available=True)
            progress.update(mission_fn=done, mission_all=count)
            consecutive = 0
        except runtime.StopRequested:
            raise
        except Exception as exc:
            consecutive += 1
            reason = humanize_error(exc)[:240]
            progress["error"] = reason
            errors.append({"course_id": item["course_id"], "class_id": item["class_id"], "error": reason})
            sink.emit("sync_progress", f"课程进度未更新，{reason}", level="warning", stage="course",
                      payload=progress)
            if isinstance(exc, (AntispiderException, LoginException)) or consecutive >= 5:
                break
        else:
            sink.emit("sync_progress", f"任务点进度 {done_count}/{total}，{done}/{count}",
                      stage="course", payload=progress)
        # 平台 HTTP 客户端统一控制间隔和冷却，不再额外叠加固定延时。
    missing = sum(1 for c in courses if c["if_open"] and not c.get("progress_reused") and not c["progress_available"])
    return {"courses": courses, "display_name": user.name, "uid": user.uid,
            "course_errors": errors[:20], "progress_missing": missing}


_QUERIES = {"session": session_info, "catalog": catalog, "sync": sync_courses}
_LABELS = {"session": "会话获取", "catalog": "目录读取", "sync": "课程同步"}


def run_query(profile: str, job: dict) -> int:
    label = _LABELS[profile]
    sink = runtime.EventSink(task_id=f"{profile}-{job['account_id']}")
    with execution_scope(job_options(job, profile), sink=sink):
        common.setup_common_logging(sink, level=job.get("advanced", {}).get("log_level", "INFO"))
        try:
            if profile == "sync" and "verified_session" in job:
                user = login(job, sink, load_courses=True, verified_session=job["verified_session"])
            else:
                user = login(job, sink, load_courses=profile != "session")
            payload = _QUERIES[profile](user, job, sink)
            sink.emit(f"{profile}_result", f"{label}完成", stage=profile, payload=payload)
            return 0
        except runtime.StopRequested:
            return 3
        except Exception as exc:
            stage = "login" if isinstance(exc, LoginException) else profile
            prefix = "登录失败" if stage == "login" else f"{label}失败"
            sink.emit(f"{profile}_failed", f"{prefix}，{humanize_error(exc)}",
                      level="error", stage=stage)
            return 1
