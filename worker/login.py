"""子进程登录和课程匹配。登录信息仅由当前作业使用。"""
from courseark import runtime
from courseark.platform.user import User


def login(job, sink, *, load_courses: bool, verified_session=None):
    runtime.checkpoint()
    if verified_session is None:
        sink.emit("login_started", "正在验证登录", stage="login")
        user = User(job["username"], job["password"])
    else:
        user = User.from_verified_session(job["username"], verified_session)
    sink.emit("login_succeeded", "登录成功", stage="login")
    if load_courses:
        runtime.checkpoint()
        user.get_courses()
        total = len(user.course_list)
        sink.emit("courses_loaded", f"课程读取成功，共 {total} 门",
                  stage="course", payload={"courses": total})
    return user


def locate_course(user, job):
    """未传班级时仅接受唯一匹配，防止同课多班选错。"""
    course_id = str(job.get("course_id") or "")
    class_id = str(job.get("class_id") or "")
    matches = [
        course for course in user.course_list
        if str(course.course_id) == course_id
        and (not class_id or str(course.class_id) == class_id)
    ]
    return matches[0] if len(matches) == 1 else None
