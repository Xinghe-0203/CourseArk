"""任务进度与统计。"""
import threading



class TaskProgress:
    """在同一把锁内累加计数并上报快照，保证并行任务的进度不倒退。"""

    def __init__(self, sink: "runtime.EventSink"):
        self.sink = sink
        self.stats = {
            "success": 0, "failed": 0, "skipped": 0, "already_done": 0,
            "questions": 0, "cache_hits": 0, "llm_calls": 0,
            "random_answers": 0, "submit_ok": 0, "submit_fail": 0,
        }
        self._lock = threading.Lock()
        self._chapter_total = 0

    # --- 课程/章节进度 ---
    def start_course(self, course_name, index=1, total=1):
        self.sink.emit("course_started", f"[{index}/{total}] 处理课程: {course_name}",
                       stage="course", payload={"course_name": course_name})

    def start_section(self, section_name, index=1, total=1):
        self._chapter_total = max(self._chapter_total, int(total or 0))
        self.sink.emit("chapter_started", f"  [{index}/{total}] {section_name}",
                       stage="chapter", payload={"chapter": section_name,
                                                 "current": index, "total": total})
        self._flush_progress()

    def task_already_done(self, task_name, task_type=""):
        self._bump(already_done=1)

    # --- 计数 ---
    def count_success(self, n=1):
        self._bump(success=n)

    def count_failed(self, n=1):
        self._bump(failed=n)

    def count_skipped(self, n=1):
        self._bump(skipped=n)

    def record_course_result(self, success, failed, already_done=0):
        self._bump(success=int(success or 0), failed=int(failed or 0),
                   already_done=int(already_done or 0))

    def record_exam_result(self, questions, cache, llm, random_answers,
                           submit_ok, submit_fail):
        self._bump(questions=int(questions or 0), cache_hits=int(cache or 0),
                   llm_calls=int(llm or 0), random_answers=int(random_answers or 0),
                   submit_ok=int(submit_ok or 0), submit_fail=int(submit_fail or 0))

    def _bump(self, **deltas):
        with self._lock:
            for key, delta in deltas.items():
                self.stats[key] = int(self.stats.get(key, 0) or 0) + int(delta or 0)
            # 快照在锁内发出：并发回调时事件顺序与计数顺序一致，前端不会看到倒退
            self.sink.emit("task_progress", "任务统计更新", stage="progress",
                           payload=dict(self.stats))

    def _flush_progress(self):
        with self._lock:
            self.sink.emit("task_progress", "任务统计更新", stage="progress",
                           payload=dict(self.stats))
