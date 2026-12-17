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
    total = len(courses)
    errors = []
    consecutive = 0
    for index, (course, item) in enumerate(zip(user.course_list, courses), 1):
        runtime.checkpoint()
        progress = {"done": index, "total": total, "course": item["name"]}
        try:
            done, count = course.get_mission_progress()
            if not 0 <= done <= count:
                raise ValueError("任务点进度超出范围")
            item.update(mission_fn=done, mission_all=count, progress_available=True)
            progress.update(mission_fn=done, mission_all=count)
            consecutive = 0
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
            sink.emit("sync_progress", f"任务点进度 {index}/{total}，{done}/{count}",
                      stage="course", payload=progress)
        if index < total:
            runtime.sleep(0.25)
    missing = sum(not c["progress_available"] for c in courses)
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
