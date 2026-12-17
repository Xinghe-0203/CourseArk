"""视频结束后刷新待做测验。重试只覆盖读取，不跨过提交边界。"""
import math
import time

import requests

from courseark import runtime
from courseark.platform.chapters import work_id
from courseark.errors import (AntispiderException, LoginException, PageUnavailable, QuizStopped,
                             RateLimitException, RequestException, is_dns_error, is_network_error)
from courseark.platform.cooldown import BASE_SECONDS, JITTER_SECONDS
from courseark.platform.http import get_client, single_attempt_reads


def read_failure(exc, fallback="无法读取平台数据"):
    """返回可展示的原因和重试等待秒数。None 表示需要人工处理。"""
    if isinstance(exc, PageUnavailable):
        return exc.text, None
    if isinstance(exc, RateLimitException):
        return exc.detail, None
    if isinstance(exc, AntispiderException):
        if "登录" in exc.detail:
            return "HTTP 403，平台返回登录页，请重新验证登录", None
        if "冷却" in exc.detail:
            return "平台仍在限制访问，请稍后再试", None
        if "403" in exc.detail:
            if "验证" in exc.detail:
                return "HTTP 403，平台要求安全验证，请在学习通完成验证", None
            client = get_client()
            wait = max(1, math.ceil(client.antispider_until - time.time()))
            if (not client.needs_manual_verification
                    and wait <= BASE_SECONDS + JITTER_SECONDS):
                return "HTTP 403，平台拒绝访问", wait
            return "HTTP 403，平台拒绝访问，请在学习通核对登录状态和安全验证", None
        code = "HTTP 202，" if "202" in exc.detail else ""
        return code + "平台要求安全验证，请在学习通完成验证", None
    if isinstance(exc, LoginException):
        return "登录已失效，请在账号页重新验证登录", None
    code = getattr(getattr(exc, "response", None), "status_code", None)
    if code:
        if code in (401, 403):
            return f"HTTP {code}，请在学习通核对登录状态和课程权限", None
        if code == 429:
            return "HTTP 429，平台限制请求频率，请稍后再试", None
        return f"平台请求失败（HTTP {code}）", 2 if code >= 500 or code == 408 else None
    if is_dns_error(exc):
        return "无法解析学习通域名，请检查 DNS 和网络", 2
    if isinstance(exc, (requests.Timeout, TimeoutError)):
        return "读取超时，请检查网络连接", 2
    if isinstance(exc, (requests.ConnectionError, ConnectionError)) or is_network_error(exc):
        return "网络连接中断，请检查网络或代理", 2
    if isinstance(exc, RequestException) and isinstance(exc.response, str):
        # 只透传本地构造的页面诊断，原始 HTTP 异常可能携带完整 URL。
        if exc.text.startswith(("课程列表", "课程章节", "课程有任务点", "章节目录", "章节任务页", "测验")):
            return exc.text, None if "未开放" in exc.text else 2
    if isinstance(exc, ValueError):
        return "平台返回的数据格式异常，无法解析", 2
    return f"{fallback}（{type(exc).__name__}），请查看任务日志", None


class QuizReader:
    def __init__(self, handler, after_video):
        self.handler = handler
        self.refresh_needed = after_video
        self.chapters = None
        self.cards = {}
        self.waited_for_access = False
        self.retried = False

    def _refresh(self, exam):
        handler = self.handler
        user = handler.user
        user.get_courses()
        course = next((c for c in user.course_list
                       if str(c.course_id) == str(handler.course_id)
                       and str(c.class_id) == str(handler.class_id)), None)
        if course is None:
            raise RequestException("课程列表中未找到原课程和班级，请核对选课状态")
        if not course.if_open:
            raise RequestException("课程列表显示该课程未开放")
        course.get_chapter()
        # 两个处理器构造时都保存了课程参数。刷新后读卡片、题目和确认进度须指向同一班级。
        for target in (handler, exam):
            target.course = course
            target.cpi = course.cpi
            target.course_name = course.course_name
        self.chapters = {
            str(chapter["knowledge_id"]): chapter
            for catalog in course.chapter_list
            for chapter in catalog.get("child_chapter") or []
            if chapter.get("knowledge_id") and chapter.get("available", True)
        }
        self.cards.clear()
        self.refresh_needed = False

    def _current_job(self, job):
        if self.chapters is None:
            return job
        chapter_id = str(job["chapter"].get("knowledge_id") or "")
        chapter = self.chapters.get(chapter_id)
        if not chapter:
            raise RequestException("测验所在章节已变更或未开放，请在课程页核对")
        if chapter_id not in self.cards:
            cards = self.handler.deal_chapter(chapter, strict=True)
            if chapter.get("_not_open"):
                raise RequestException("测验所在章节未开放")
            # 按原计划的章节和任务点 ID 匹配，不能用位置或标题替换另一份测验。
            self.cards[chapter_id] = {
                work_id(media, chapter_id): (media, card.get("defaults") or {})
                for card in cards for media in card.get("attachments") or []
                if isinstance(media, dict) and (
                    (media.get("property") or {}).get("module") in ("insertwork", "work")
                    or media.get("type") in ("work", "workid"))
            }
        match = self.cards[chapter_id].get(job["id"])
        if not match:
            raise RequestException("测验已不在刷新后的章节任务中，请在学习通核对")
        media, defaults = match
        return dict(job, chapter=chapter, media=media, defaults=defaults)

    def read(self, exam, job, remaining):
        for attempt in range(2):
            runtime.checkpoint()
            self.retried = bool(attempt)
            stage = "刷新课程信息"
            try:
                with single_attempt_reads():
                    if self.refresh_needed or attempt:
                        runtime.emit("stage_changed", "正在刷新课程信息、章节目录和待做测验", stage="work")
                        self._refresh(exam)
                    stage = "读取章节任务"
                    current = self._current_job(job)
                    media = current["media"]
                    if media.get("isPassed") is True or media.get("job") is False:
                        return current, None
                    if media.get("job") is None:
                        raise RequestException("测验任务状态缺失，请在学习通核对")
                    stage = "读取测验题目"
                    questions = exam.read_work(media, current["defaults"], current["chapter"])
                    return current, questions
            except Exception as exc:
                reason, delay = read_failure(exc)
                denied = isinstance(exc, AntispiderException)
                if attempt or delay is None or (denied and self.waited_for_access):
                    if denied and delay is not None:
                        reason += "，请在学习通核对登录状态和安全验证"
                    raise QuizStopped(f"{stage}失败，{reason}", job["name"],
                                      self.retried, remaining) from None
                # 整批最多等待一次平台冷却，其他进程延长冷却时立即停止。
                self.waited_for_access |= denied
                retry_at = time.time() + delay
                when = time.strftime("%H:%M:%S", time.localtime(retry_at))
                runtime.emit("quiz_retry", f"{stage}失败，{reason}。预计 {when} 自动重试一次",
                             level="warning", stage="work",
                             payload={"name": job["name"], "retry_at": retry_at})
                runtime.sleep(delay)
