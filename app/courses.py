"""课程快照。同一账号的同名课程仍按课程 ID 和班级 ID 区分。"""
import json


def course_view(row: dict) -> dict:
    return {
        "course_id": row["course_id"], "class_id": row["class_id"], "cpi": row["cpi"],
        "name": row["name"], "author": row["author"], "if_open": bool(row["if_open"]),
        "mission_fn": row["mission_fn"], "mission_all": row["mission_all"],
        "synced_at": row["synced_at"], "progress_stale": bool(row.get("progress_stale")),
    }


def snapshot_rows(account_id: str, courses: list, previous: list, now: float) -> list:
    """读取失败沿用该班级最近一次可信进度及其时间。拒绝不完整或重复的键。"""
    old = {(row["course_id"], row["class_id"]): row for row in previous}
    rows, seen = [], set()
    for course in courses:
        if not isinstance(course, dict):
            raise ValueError("无效的课程记录")
        key = (str(course.get("course_id") or ""), str(course.get("class_id") or ""))
        if not key[0] or key in seen:
            raise ValueError("课程标识缺失或重复")
        seen.add(key)
        stale = course.get("progress_available") is False
        source = old.get(key, {}) if stale else course
        done = int(source.get("mission_fn") or 0)
        total = int(source.get("mission_all") or 0)
        if not 0 <= done <= total:
            raise ValueError("课程进度超出范围")
        stamp = source.get("synced_at", 0) if stale else now
        snapshot = {**course, "mission_fn": done, "mission_all": total}
        rows.append((
            account_id, *key, str(course.get("cpi") or ""), course.get("name") or "",
            course.get("author") or "", int(bool(course.get("if_open", True))),
            done, total, json.dumps(snapshot, ensure_ascii=False), stamp, int(stale),
        ))
    return rows


_CATALOG_FIELDS = ("id", "title", "status", "valid", "time_left", "start_time", "end_time", "limit_time")


def catalog_items(items) -> list:
    """目录只展示条目信息。签名、入口地址和提交字段不能写入缓存或返回给浏览器。"""
    if not isinstance(items, list):
        return []
    return [{key: item[key] for key in _CATALOG_FIELDS if key in item}
            for item in items if isinstance(item, dict) and item.get("id")]
