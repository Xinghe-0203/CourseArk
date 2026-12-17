"""把已校验的任务快照分派给课程引擎。"""
from app import paths as webui_paths
from courseark import runtime
from .progress import TaskProgress


class TaskAborted(Exception):
    """任务参数不允许执行。"""


def run_feature(user, course, task: dict, ui: TaskProgress, sink) -> dict:
    feature = task["feature"]
    params = task.get("params", {})

    if feature == "course_all":
        # 只完成章节任务点；独立作业是独立功能，需单独创建任务，
        # 避免一次点击同时提交作业（用户明确要求分开）
        from courseark.execution.chapters import CourseTasks
        CourseTasks(user, course, sink, ui).do_finish()
        return {}

    if feature == "chapter_exam":
        from courseark.execution.work import WorkService
        WorkService(user, course, sink, ui).do_finish()
        return {}

    if feature == "independent_homework":
        from courseark.execution.homework import HomeworkTasks
        HomeworkTasks(user, course, sink, ui).do_finish(selection=params.get("selection"))
        return {}

    if feature == "exam":
        exam_params = params.get("exam") or {}
        exam_url = str(exam_params.get("url") or "").strip()
        if exam_url:
            from courseark.execution.exam_page import ExamRoomByUrl
            ExamRoomByUrl(user, course, sink, ui).do_finish(exam_url)
        else:
            from courseark.execution.exams import ExamTasks
            ExamTasks(user, course, sink, ui).do_finish(selection=params.get("selection"))
        return {}

    if feature == "video":
        from courseark.execution.video import VideoBatch
        # ui 传进视频批量：每个视频完成就计数（不再等整批跑完才上报一次）
        dv = VideoBatch(user, course, sink, ui)
        videos = dv.get_videos()
        if not videos:
            sink.info(f"课程'{course.course_name}'没有待刷取的视频")
            return {}
        video_params = params.get("video", {})
        runtime.emit('work_plan', '视频范围已读取', stage='video', payload={
            'sealed': True})
        tasks = [{"video": v, "mode": video_params.get("mode", "hybrid")} for v in videos]
        dv.batch_run_videos(tasks, int(video_params.get("max_workers", 8)))
        return {}

    if feature == "learn_count":
        from courseark.execution.visits import run as run_time
        learn = params.get("learn_count", {})
        wanted = int(learn.get('times', 10))
        runtime.emit('work_plan', '访问范围已确定', stage='progress', payload={
            'units': [{'id': 'visit:'+str(i), 'name': f'学习访问 {i+1}', 'kind': 'progress'} for i in range(wanted)], 'sealed': True})
        added = run_time(
            user, course, sink, ui,
            times=int(learn.get("times", 10)),
            params={
                "dwell": learn.get("dwell", 30),
                "request_delay": params.get("advanced", {}).get("request_delay", 1.0),
            },
        )
        ui.record_course_result(int(added or 0), 0, 0)
        for i in range(wanted):
            runtime.emit('work_result', '学习访问已记录' if i < int(added or 0) else '学习访问未完成', stage='progress',
                         payload={'id': 'visit:'+str(i), 'status': 'succeeded' if i < int(added or 0) else 'failed'})
        ui.stats['failed'] += max(0, wanted-int(added or 0))
        return {}

    if feature == "download":
        from courseark.execution.downloads import MediaDownload
        download = params.get("download", {})
        if download.get("scope") == "chapters" and not download.get("chapters"):
            raise TaskAborted("指定章节下载时必须填写章节 ID，任务未执行")
        md = MediaDownload(user, course, sink)
        md.deal_course()
        if not md.chapter_all:
            return {}
        save_path = webui_paths.resolve_download_path(download.get("path"))
        if download.get("scope") == "chapters" and download.get("chapters"):
            from courseark.platform.chapters import work_id
            wanted = {str(item) for item in download["chapters"]}
            stats = {"ok": 0, "fail": 0, "skipped": 0}
            found = {str(c.get('knowledge_id')) for c in md.chapter_all}
            missing = wanted - found
            stats['fail'] += len(missing)
            queue = []
            seen = set()
            for chapter in md.chapter_all:
                if str(chapter.get("knowledge_id")) not in wanted:
                    continue
                runtime.checkpoint()
                for attach_item in md.deal_chapter(chapter):
                    for media in attach_item.get("attachments", []):
                        if not md._is_downloadable(media):
                            stats["skipped"] += 1
                            continue
                        key = 'download:'+work_id(media)
                        if key not in seen:
                            queue.append(media)
                            seen.add(key)
            runtime.emit('work_plan', '下载范围已读取', stage='download', payload={
                'units': [{'id': 'download:'+work_id(m), 'name': (m.get('property') or {}).get('name'), 'kind': 'download'} for m in queue]
                    + [{'id': 'missing:'+chapter, 'name': '章节 '+chapter, 'kind': 'chapter'} for chapter in sorted(missing)], 'sealed': True})
            for chapter in sorted(missing):
                runtime.emit('work_result', '指定章节不在课程中，请核对章节 ID', stage='chapter', level='warning',
                             payload={'id': 'missing:'+chapter, 'status': 'blocked', 'name': '章节 '+chapter})
            for media in queue:
                runtime.checkpoint()
                if md.do_download(save_path, media):
                    stats['ok'] += 1
                else:
                    stats['fail'] += 1
        else:
            stats = md.download_all(save_path)
        ui.stats["download_ok"] = stats["ok"]
        ui.stats["download_fail"] = stats["fail"]
        # 下载跳过的是“不可下载的附件”，与任务点“已完成”不是同一口径
        ui.stats["skipped"] += int(stats.get("skipped", 0) or 0)
        ui.record_course_result(stats["ok"], stats["fail"], 0)
        return {}

    raise TaskAborted(f"未知功能类型: {feature}")
