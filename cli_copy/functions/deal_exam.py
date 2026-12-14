"""
AutoChaoxingCLI - 答题/作业处理器

负责：
1. 获取课程中所有待完成的作业（含章节测验和独立作业）
2. 解析作业页面中的题目
3. 两级回退答题：本地答题缓存 → AI 作答
4. 提交答案到服务器

支持的题型：单选题、多选题、判断题、填空题、简答题
"""

import json
import random
import re
import time
from urllib.parse import urlencode

import requests

from core import runtime
from core.answer_quality import encoding_issues as _encoding_issues
from core.runtime import logger
from lxml import etree

from core import work_form
from core.config import Config
from core.exceptions import AntispiderException, LoginException, RequestException
from core.font_decoder import FontDecoder, SECRET_FONT_PREDICATE
from functions.deal_course import _clean_name
from core.request_client import get as doGet, post as doPost, xpath_first
from utils.llm_client import LLMClient
from utils.question_bank import QuestionBank

# 题型图标
TYPE_ICONS = {
    "单选题": "单选", "多选题": "多选", "判断题": "判断",
    "填空题": "填空", "简答题": "简答",
}

# 题型编码映射
QUESTION_TYPE_MAP = {
    "0": "单选题", "1": "多选题", "2": "填空题",
    "3": "判断题", "4": "简答题",
}
QUESTION_TYPE_REVERSE = {v: k for k, v in QUESTION_TYPE_MAP.items()}

SUBMIT_URL = "https://mooc1.chaoxing.com/mooc-ans/work/addStudentWorkNewWeb"
WORK_API_URL = "https://mooc1.chaoxing.com/mooc-ans/api/work"
# 作业详情页：api/work 只回空壳时，题目仍渲染在这个文档里
WORK_PAGE_URL = "https://mooc1.chaoxing.com/mooc-ans/work/doHomeWorkNew"


def job_id_from_work(work_id: str) -> str:
    """由 workId 推导 jobid（独立作业无 jobid 时的兜底）"""
    work_id = str(work_id or "")
    if work_id.startswith("work-"):
        return work_id
    return f"work-{work_id}" if work_id else ""


class DealExam:
    """
    课程测验与作业处理器

    支持章节测验和独立作业的自动答题。
    两级回退：本地答题缓存 → AI 作答
    """

    def __init__(self, user, course, log, ui=None):
        self.user = user
        self.course = course
        self.log = log
        self.ui = ui
        self.course_name = course.course_name if course else ""
        self.class_id = course.class_id if course else ""
        self.course_id = course.course_id if course else ""
        self.cpi = course.cpi if course else ""
        self.headers = user.headers

        # 字体解密器
        self.font_decoder = FontDecoder()

        # 答题缓存（本地 SQLite，命中即复用，不再查询任何在线题库）
        exam_config = Config.data().get("question_bank", {})
        if exam_config.get("enabled", True):
            self.question_bank = QuestionBank(
                db_path=exam_config.get("db_path", "data/question_bank.db")
            )
        else:
            self.question_bank = None

        # LLM客户端
        llm_config = Config.data().get("llm", {})
        self.llm = LLMClient(
            api_base=llm_config.get("base_url", "https://api.deepseek.com/v1"),
            api_key=llm_config.get("api_key", ""),
            model=llm_config.get("model", "deepseek-chat"),
            temperature=float(llm_config.get("temperature", 0.1)),
            max_tokens=int(llm_config.get("max_tokens", 4096)),
            timeout=int(llm_config.get("timeout", 180)),
        )
        self.auto_submit = Config.get("answer.auto_submit", True)
        self.submit_delay = Config.get("answer.submit_delay", 2)
        self.answer_mode = str(Config.get("answer.mode", "ai")).lower()
        self.no_answer_action = str(Config.get("answer.no_answer_action", "skip")).lower()
        self.auto_save = exam_config.get("auto_save", True)

        # 当前作答单元（供 LLM 提示词携带课程/章节/作业上下文，提升答题准确率）
        self.active_unit_id = ""
        self.active_media_name = ""
        self.active_kind = "作业"
        self.active_chapter_name = ""
        # LLM 批量作答：一次请求带多道题，摊薄提示词开销并让模型从同批题目
        # 互相印证学科范围；批量失败/个别题解析不出时回退逐题链路
        self.llm_batch_size = 6

    def do_finish(self):
        from functions.deal_course import DealCourse
        from functions.course_execution import CourseExecution
        handler = DealCourse(self.user, self.course, self.log, self.ui)
        return CourseExecution(handler).run(kinds={'work'})

    def _find_work_tasks(self) -> list[dict]:
        """查找包含作业的章节"""
        tasks = []
        for catalog in self.course.chapter_list:
            for chapter in catalog.get("child_chapter", []):
                if chapter.get("job_count", 0) > 0 and chapter.get("available"):
                    task = dict(chapter)
                    task["catalog_name"] = catalog.get("catalog_name", "")
                    tasks.append(task)
        return tasks

    def _process_work_task(self, chapter: dict) -> dict:
        """处理单个章节的作业"""
        chapter_name = chapter.get("name", "未知章节")
        knowledge_id = chapter.get("knowledge_id", "")

        from functions.deal_course import DealCourse
        dc = DealCourse(self.user, self.course, self.log)
        attach_list = dc.deal_chapter({"knowledge_id": knowledge_id})
        if not attach_list:
            self.log.warning(f"'{chapter_name}' 没有获取到任务数据")
            return {"questions": 0, "cache_hits": 0, "llm_calls": 0,
                    "random_answers": 0, "submit_ok": 0, "submit_fail": 0}

        stats = {"questions": 0, "cache_hits": 0, "llm_calls": 0,
                 "random_answers": 0, "submit_ok": 0, "submit_fail": 0}
        for attach_item in attach_list:
            medias = attach_item.get("attachments", [])
            defaults = attach_item.get("defaults", {})
            for media in medias:
                media_type = media.get("type")
                media_module = media.get("property", {}).get("module")
                if media_type not in ("workid", "work") and media_module != "work":
                    continue
                if media.get("job") is None:
                    continue
                s = self.answer_work(media, defaults, chapter)
                if s:
                    for k in stats:
                        stats[k] += s.get(k, 0)
        return stats

    def answer_work(self, attachment: dict, defaults: dict, chapter: dict) -> dict:
        """
        处理单个章节测验/作业任务点（答题+提交）

        这是核心答题方法，被 DealCourse 和 DealExam 共用。
        注意：此方法用于"章节任务点内的作业/测验"，其题目通过
        jobid(work-xxx)+knowledgeid+ktoken 定位。独立的"课程作业"
        请使用 answer_independent_work()。

        Args:
            attachment: 附件数据
            defaults: 默认参数
            chapter: 章节信息

        Returns:
            dict: 统计信息
        """
        return self.answer_prepared(**self.read_work(attachment, defaults, chapter))

    def read_work(self, attachment: dict, defaults: dict, chapter: dict) -> dict:
        """只读取测验。重试边界在生成答案与提交之前。"""
        jobid = attachment.get("jobid") or (attachment.get("property") or {}).get("jobid", "")
        if not jobid:
            raise RequestException("测验缺少任务编号，请在学习通核对")
        work_id = jobid.replace("work-", "") if jobid.startswith("work-") else jobid
        media_name = _clean_name(
            attachment.get("property", {}).get("name")) or chapter.get("name", "未知作业")
        self.log.info(f"作业: {media_name}")
        # 章节名进 AI 上下文：测验标题（"12.6 章节测试7"）本身不含学科信息，
        # 章节名（如"第三章 Vuex状态管理"）才是 AI 判断考点范围的关键
        self.active_chapter_name = _clean_name(chapter.get("name")) or ""

        # 获取加密参数
        enc = attachment.get("enc") or self._find_enc(jobid)
        ktoken = defaults.get("ktoken") or self._find_ktoken(jobid, enc)

        # 获取作业题目
        result = self._fetch_work_questions(work_id, jobid, defaults, enc, ktoken)
        if not result or not result[0]:
            raise RequestException("测验接口和详情页均未返回可识别的题目")
        questions, hidden_fields, page_form = result
        return dict(
            questions=questions, hidden_fields=hidden_fields, media_name=media_name,
            work_id=work_id, defaults=defaults, jobid=jobid, enc=enc, ktoken=ktoken,
            page_form=page_form,
        )

    def answer_independent_work(self, work_item: dict) -> dict:
        """
        处理课程"独立作业"（区别于章节任务点内的测验）

        独立作业位于课程"作业"标签页，有独立截止时间，需单独提交，
        通过 workId + workAnswerId 定位，不含 knowledgeid/ktoken。
        其题目页需先访问作业详情页（dowork），再从页面隐藏字段中
        还原出题目接口与提交所需的参数。

        Args:
            work_item: get_work_list() 返回的作业条目，需含 work_id/title/url

        Returns:
            dict: 统计信息
        """
        empty_stats = {"questions": 0, "cache_hits": 0, "llm_calls": 0,
                       "random_answers": 0, "submit_ok": 0, "submit_fail": 0}
        media_name = _clean_name(work_item.get("title")) or "独立作业"
        work_id = str(work_item.get("work_id", ""))
        if not work_id:
            self.log.warning(f"独立作业'{media_name}'缺少workId，跳过")
            return empty_stats

        self.log.info(f"独立作业: {media_name} (workId={work_id})")

        # 访问作业详情页，解析题目与隐藏字段
        page_url = work_item.get("url") or ""
        result = self._fetch_independent_work_page(page_url, work_id, work_item.get("answer_id", ""))
        if not result:
            self.log.warning(f"'{media_name}' 未获取到题目")
            return empty_stats
        questions, hidden_fields, page_form = result

        if not questions:
            self.log.warning(f"'{media_name}' 题目列表为空（可能教师未创建完成该测验）")
            return empty_stats

        # 独立作业无 knowledgeid/ktoken，用隐藏字段还原上下文
        defaults = {
            "clazzId": hidden_fields.get("classId") or self.class_id,
            "knowledgeid": hidden_fields.get("knowledgeid", ""),
            "userid": str(self.user.uid or ""),
        }
        jobid = hidden_fields.get("originJobId") or hidden_fields.get("jobid") or job_id_from_work(work_id)
        enc = hidden_fields.get("enc") or work_item.get("enc", "")

        return self.answer_prepared(
            questions, hidden_fields, media_name,
            work_id=work_id, defaults=defaults, jobid=jobid, enc=enc, ktoken=None,
            page_form=page_form, page_url=page_url,
        )

    def answer_prepared(self, questions: list, hidden_fields: dict, media_name: str,
                           work_id: str, defaults: dict, jobid: str,
                           enc: str | None, ktoken: str | None,
                           page_form: dict = None, page_url: str = "",
                           kind: str = "作业") -> dict:
        """共享的答题与提交流程（章节测验、独立作业与考试复用）"""
        if questions:
            self.log.info(f"[答题] '{media_name}' 共 {len(questions)} 道题，开始答题...")
        else:
            self.log.warning(f"[答题] '{media_name}' 平台没有返回题目内容，本题无法作答")
        self.active_media_name = media_name
        self.active_kind = kind

        total = len(questions)
        counters = {"cache": 0, "llm": 0, "random": 0}
        answers_by_pos: list[dict | None] = [None] * total
        self.submit_error = ""
        self.stop_quizzes = False

        def _record(pos: int, ans: dict | None):
            """记录一题结果并发该题的实时事件（进度 + 逐题明细 + 统计）。"""
            idx = pos + 1
            if getattr(self, 'active_unit_id', ''):
                runtime.emit('work_progress', '正在作答', stage='exam', payload={
                    'id': self.active_unit_id, 'name': media_name,
                    'current': idx, 'total': total})
            if ans is not None:
                source = ans.get("source", "")
                if source in counters:
                    counters[source] += 1
            self._emit_answer_result(questions[pos], ans, idx, total, media_name)
            runtime.emit("exam_stats", "答题进度", stage="exam", payload={
                "media": media_name,
                "current": idx,
                "total": total,
                "cache_hits": counters["cache"],
                "llm_calls": counters["llm"],
                "random_answers": counters["random"],
            })

        # 第1步：门控 + 缓存预取；未命中的进批量队列
        pending: list[int] = []
        for pos, q in enumerate(questions):
            # 每题之间是暂停/停止的安全边界
            runtime.checkpoint()
            progress = f"[{pos + 1}/{total}]"
            if not self._answerable(q, progress):
                _record(pos, None)
                continue
            ans = self._answer_from_cache(q, progress)
            answers_by_pos[pos] = ans
            _record(pos, ans)
            if ans is None:
                pending.append(pos)

        # 第2步：批量 LLM 作答（batch_size=1 时等价逐题），结果按原题序上报
        if pending and self.answer_mode == "ai":
            batch_size = max(1, int(getattr(self, "llm_batch_size", 6) or 1))
            for start in range(0, len(pending), batch_size):
                runtime.checkpoint()
                chunk = pending[start:start + batch_size]
                if batch_size > 1:
                    chunk_answers = self._answer_batch([questions[p] for p in chunk])
                else:
                    chunk_answers = [self._answer_question(questions[p], p + 1, total)
                                     for p in chunk]
                for pos, ans in zip(chunk, chunk_answers):
                    answers_by_pos[pos] = ans
                    _record(pos, ans)
        elif pending:
            # 未知作答模式：与旧逐题链路一致，直接走随机/跳过兜底
            for pos in pending:
                answers_by_pos[pos] = self._fallback_answer(questions[pos], pos + 1, total)
                _record(pos, answers_by_pos[pos])

        answered = [a for a in answers_by_pos if a is not None]
        cache_hits, llm_calls, random_answers = (counters["cache"], counters["llm"],
                                                 counters["random"])
        # 页面题目全集：提交时 answerwqbid 必须是「全部题号」，见 build_submission
        page_qids = [str(q.get("question_id")) for q in questions if q.get("question_id")]
        unreadable_count = sum(1 for q in questions if q.get("unreadable"))

        # 提交答案：无题目ID的备用解析结果不能构造有效表单
        submit_ok = 0
        submit_fail = len(questions) - len(answered) if self.auto_submit else 0
        if answered:
            submittable = [item for item in answered if item.get("question_id")]
            missing_id_count = len(answered) - len(submittable)
            if missing_id_count:
                self.log.warning(f"  [{media_name}] {missing_id_count}题缺少题目ID，已跳过提交")

            if not self.auto_submit:
                self.log.info(f"  [{media_name}] auto_submit=false，仅生成答案，未提交")
            else:
                submit_fail += missing_id_count
            if self.auto_submit and submittable:
                ok, fail = self._submit_answers(
                    work_id, submittable, defaults, jobid, enc, ktoken, hidden_fields,
                    page_form=page_form, page_url=page_url, page_qids=page_qids,
                )
                submit_ok += ok
                submit_fail += fail
                # 结构化提交结果：此前只有普通 log 行（淹没在 debug 里），
                # 任务详情/动态流无法按事件类型筛选提交成败
                runtime.emit("work_submit",
                             f"{media_name} 提交成功" if ok and not fail
                             else f"{media_name} 提交失败",
                             stage="exam" if kind == "考试" else "work",
                             level="success" if ok and not fail else "warning",
                             payload={"kind": "exam" if kind == "考试" else "homework",
                                      "media": media_name, "ok": ok, "fail": fail})

            if submit_ok and not submit_fail:
                self.log.success(f"  [{media_name}] 服务器已接受 {submit_ok}题答案")
                self._save_submitted_answers(submittable)
            elif submit_ok:
                self.log.warning(f"  [{media_name}] 服务器接受 {submit_ok}题，{submit_fail}题未提交")
                self._save_submitted_answers(submittable)
            elif self.auto_submit:
                self.log.error(f"  [{media_name}] 答题提交失败")
        elif self.auto_submit and questions:
            self.log.warning(
                f"  [{media_name}] {len(questions)} 道题均未获得答案，未发起提交"
                f"（{unreadable_count} 道题题干或选项未能识别）")

        # 提交结果事件对「有答案」与「一题都没答」两条路径都要发，
        # 否则任务详情里看不到该测验的提交结论
        if self.auto_submit and questions:
            runtime.emit("exam_stats", "提交结果", stage="exam", payload={
                "media": media_name,
                "questions": len(questions),
                "submit_ok": submit_ok,
                "submit_fail": submit_fail,
            })

        return {
            "questions": len(questions),
            "cache_hits": cache_hits,
            "llm_calls": llm_calls,
            "random_answers": random_answers,
            "submit_ok": submit_ok,
            "submit_fail": submit_fail,
            "unreadable": unreadable_count,
            "submit_error": self.submit_error,
            "stop_quizzes": self.stop_quizzes,
        }

    def _emit_answer_result(self, question: dict, answer: dict | None, index: int,
                            total: int, media_name: str):
        """逐题上报作答结果，前端据此渲染「AI 做题」明细。"""
        try:
            if answer is None:
                source = "failed"
                status = "unreadable" if question.get("unreadable") else "skipped"
                ans_text = ""
                note = question.get("unreadable_reason") or (
                    "手动模式，未作答" if self.answer_mode == "manual" else "未获得可靠答案")
            else:
                source = "ai" if answer.get("source") == "llm" else answer.get("source", "")
                status = "answered"
                ans_text = answer.get("answer", "")
                note = ""
            runtime.emit("answer_result", "答题结果", stage="exam", payload={
                "index": index,
                "total": total,
                "media": media_name,
                "question_id": question.get("question_id", ""),
                "question_type": question.get("question_type", ""),
                "question": (question.get("question_text") or "")[:300],
                "options": question.get("options", []),
                "answer": ans_text,
                "source": source,
                "status": status,
                "note": note,
            })
        except Exception as e:
            logger.debug(f"上报答题结果失败: {e}")

    def _fetch_independent_work_page(self, page_url: str, work_id: str, answer_id: str = ""):
        """
        获取独立作业的题目与隐藏字段

        独立作业详情页(dowork)可能直接内嵌题目表单，也可能通过
        iframe / 转发到题目页。依次尝试：
        1. 访问列表给出的 data 链接，若已含题目表单则直接解析
        2. 从页面中寻找 iframe / doHomeWorkNew 链接，二次抓取
        3. 直接调用题目接口(api/work)，以 workId+workAnswerId 定位

        Returns:
            tuple(list, dict, dict) 或 None：(题目, 隐藏字段, 提交表单)
        """
        _headers = {"Referer": "https://mooc1.chaoxing.com/mooc2/work/list"}

        # 尝试1：直接访问详情页
        if page_url:
            try:
                html = doGet(url=page_url, headers=self.headers)
            except Exception as e:
                logger.debug(f"访问作业详情页失败: {e}")
                html = ""
            if html:
                parsed = self._extract_independent_page(html, base_url=page_url)
                if parsed:
                    return parsed
                next_url = self._find_work_question_url(html)
                if next_url:
                    try:
                        html2 = doGet(url=next_url, headers=self.headers)
                    except Exception as e:
                        logger.debug(f"访问作业题目页失败: {e}")
                        html2 = ""
                    if html2:
                        parsed = self._extract_independent_page(html2, base_url=next_url)
                        if parsed:
                            return parsed

        # 尝试2：直接调用题目接口
        return self._fetch_independent_via_api(work_id, answer_id)

    def _extract_independent_page(self, html: str, base_url: str = ""):
        """从作业页面提取题目、隐藏字段与提交表单，无题目时返回None"""
        if not html:
            return None
        decoded = self.font_decoder.decode_page(html)
        questions = self._parse_questions_from_html(decoded)
        if not questions:
            return None
        hidden = self._extract_form_hidden_fields(decoded)
        form = work_form.parse_form(decoded, base_url=base_url)
        return (questions, hidden, form)

    @staticmethod
    def _find_work_question_url(html: str) -> str:
        """从作业页面中寻找真正的题目页地址（iframe 或 doHomeWorkNew 链接）"""
        if not html:
            return ""
        match = re.search(r'<iframe[^>]+src=["\']([^"\']*(?:doHomeWork|dowork)[^"\']*)["\']', html, re.I)
        if match:
            return match.group(1)
        match = re.search(r'["\'](https?://[^"\']*mooc-ans/work/doHomeWorkNew[^"\']*)["\']', html)
        if match:
            return match.group(1)
        return ""

    def _fetch_independent_via_api(self, work_id: str, answer_id: str):
        """直接以 workId+workAnswerId 调用题目接口"""
        params = {
            "api": "1", "workId": work_id, "jobid": "",
            "originJobId": "", "needRedirect": "true", "skipHeader": "true",
            "knowledgeid": "", "cpi": self.cpi, "ut": "s",
            "clazzId": self.class_id, "courseid": self.course_id,
            "type": "", "mooc2": "1",
        }
        if answer_id:
            params["workAnswerId"] = answer_id
        return self._try_fetch_questions_via_api(params)

    def _fetch_work_questions(self, work_id: str, jobid: str, defaults: dict,
                               enc: str | None = None, ktoken: str | None = None):
        """获取作业题目"""
        params = {
            "api": "1", "workId": work_id, "jobid": jobid,
            "originJobId": jobid, "needRedirect": "true",
            "skipHeader": "true",
            "knowledgeid": defaults.get("knowledgeid", ""),
            "cpi": self.cpi, "ut": "s",
            "clazzId": defaults.get("clazzId", self.class_id),
            "courseid": self.course_id, "type": "", "mooc2": "1",
        }
        if enc:
            params["enc"] = enc
        if ktoken:
            params["ktoken"] = ktoken

        result = self._try_fetch_questions_via_api(params)
        if result and result[0]:
            return result
        # api/work 有时只回一个不含题目的空壳（实测「共 0 道题」后整门课被判
        # 未完成，2026-11 实机日志），此时退回作业详情页直接解析题目。
        page = self._fetch_questions_from_page(work_id, defaults, enc, ktoken)
        if page and page[0]:
            logger.debug(f"接口未返回题目，改用作业详情页解析到 {len(page[0])} 道题")
            return page
        return result

    def _fetch_questions_from_page(self, work_id: str, defaults: dict,
                                   enc: str | None = None,
                                   ktoken: str | None = None):
        """从 doHomeWorkNew 详情页解析题目（api/work 返回空壳时的兜底）。"""
        query = {
            "workId": work_id,
            "courseid": self.course_id,
            "clazzid": defaults.get("clazzId", self.class_id),
            "knowledgeid": defaults.get("knowledgeid", ""),
            "cpi": self.cpi, "ut": "s", "mooc2": "1",
        }
        if enc:
            query["enc"] = enc
        if ktoken:
            query["ktoken"] = ktoken
        url = f"{WORK_PAGE_URL}?{urlencode(query)}"
        rsp = doGet(url=url, headers=self.headers)
        if not rsp:
            return None
        try:
            decoded = self.font_decoder.decode_page(rsp)
            questions = self._parse_questions_from_html(decoded)
            if not questions:
                logger.warning(f"作业详情页同样没有解析到题目（返回 {len(decoded)} 字符）")
                return None
            hidden = self._extract_form_hidden_fields(decoded)
            form = work_form.parse_form(decoded, base_url=url)
            return (questions, hidden, form)
        except Exception as exc:
            raise RequestException("测验详情页解析失败") from exc

    def _find_enc(self, jobid: str) -> str | None:
        """查找作业的enc加密参数"""
        _url = (f"https://mooc2-ans.chaoxing.com/mooc2-ans/mycourse/studentcourse?"
                f"courseid={self.course_id}&clazzid={self.class_id}"
                f"&cpi={self.cpi}&ut=s&t={int(time.time() * 1000)}")
        rsp = doGet(url=_url, headers=self.headers)
        if not rsp:
            return None
        enc_match = re.findall(rf'{re.escape(jobid)}.*?enc[=:]["\']?([a-f0-9]+)', rsp, re.IGNORECASE)
        if enc_match:
            return enc_match[0]
        enc_match = re.findall(r'"enc"\s*:\s*"([a-f0-9]+)"', rsp)
        if enc_match:
            return enc_match[0]
        enc_match = re.findall(r'enc=([a-f0-9]+)', rsp)
        if enc_match:
            return enc_match[0]
        return None

    def _find_ktoken(self, jobid: str, enc: str | None) -> str | None:
        """查找作业的ktoken参数"""
        work_id = jobid.replace("work-", "") if jobid.startswith("work-") else jobid
        _url = (f"https://mooc1.chaoxing.com/mooc-ans/work/doHomeWorkNew?"
                f"workId={work_id}&courseid={self.course_id}"
                f"&clazzid={self.class_id}&ut=s&cpi={self.cpi}"
                f"&enc={enc or ''}")
        rsp = doGet(url=_url, headers=self.headers)
        if not rsp:
            return None
        m = re.search(r'ktoken["\']?\s*[:=]\s*["\']([^"\']+)["\']', rsp)
        if m:
            return m.group(1)
        m = re.search(r'"ktoken"\s*:\s*"([^"]+)"', rsp)
        if m:
            return m.group(1)
        m = re.search(r'ktoken=([a-f0-9]+)', rsp)
        if m:
            return m.group(1)
        return None

    def _try_fetch_questions_via_api(self, params: dict):
        """通过API获取作业题目"""
        try:
            _headers = {
                "Referer": (f"https://mooc1.chaoxing.com/mooc-ans/work/doHomeWorkNew?"
                            f"workId={params.get('workId', '')}&courseid={self.course_id}"
                            f"&clazzid={params.get('clazzId', '')}&ut=s"),
                "X-Requested-With": "XMLHttpRequest",
            }
            _headers.update(self.headers)
            query_string = urlencode(params)
            rsp = doGet(url=f"{WORK_API_URL}?{query_string}", headers=_headers)
            if not rsp:
                return None
            decoded = self.font_decoder.decode_page(rsp)
            hidden = self._extract_form_hidden_fields(decoded)
            questions = self._parse_questions_from_html(decoded)
            if not questions:
                logger.warning(f"作业接口没有返回题目（{len(decoded)} 字符），将改用作业详情页")
            # 相对 action 的解析基准：这份 HTML 实际渲染在 doHomeWorkNew 文档里
            #（浏览器端表单按该地址解析相对 action），不能按域名根解析。
            base_url = (f"https://mooc1.chaoxing.com/mooc-ans/work/doHomeWorkNew?"
                        f"workId={params.get('workId', '')}&courseid={self.course_id}"
                        f"&clazzid={params.get('clazzId', '')}&ut=s")
            form = work_form.parse_form(decoded, base_url=base_url)
            return (questions, hidden, form)
        except Exception as e:
            if params.get("jobid"):
                # 章节测验只在正常空页时回退，拒绝访问或断网不能被空页掩盖。
                raise
            logger.error(f"获取作业题目失败: {e}")
            return None

    def _extract_form_hidden_fields(self, html: str) -> dict:
        """从HTML中提取表单隐藏字段"""
        try:
            ele = etree.HTML(html)
            hidden = {}
            for inp in ele.xpath("//form//input[@type='hidden']"):
                name = inp.get("name")
                value = inp.get("value", "")
                if name and name not in hidden:
                    hidden[name] = str(value)
            return hidden
        except Exception:
            return {}

    def _parse_questions_from_html(self, html: str) -> list[dict]:
        """从HTML中解析题目。

        优先使用 work_form 的新版解析器（div.questionLi 结构，2024+ 页面），
        无结果时回退到旧版 TiMu 选择器与正则兜底。
        """
        questions = []
        try:
            questions = work_form.parse_questions(html)
            if questions:
                logger.debug(f"新版解析器识别到 {len(questions)} 道题")
                return questions

            ele = etree.HTML(html)
            timu_elements = ele.xpath("//div[@class='TiMu']")
            if not timu_elements:
                timu_elements = ele.xpath("//div[contains(@class, 'questionLi')]")
            if not timu_elements:
                timu_elements = ele.xpath("//div[contains(@class, 'question')]")

            for timu in timu_elements:
                q = self._parse_single_question(timu)
                if q:
                    questions.append(q)

            if not questions:
                questions = self._parse_questions_via_regex(html)
        except Exception as e:
            logger.error(f"HTML 解析题目失败: {e}")
            questions = self._parse_questions_via_regex(html)
        return questions

    def _parse_single_question(self, element) -> dict | None:
        """解析单道题目"""
        try:
            title_text = "".join(element.xpath(
                ".//div[contains(@class, 'Zy_TItle') or contains(@class, 'questionTit')]//text()"
            )).strip()
            if not title_text:
                title_text = "".join(element.xpath(".//div[@class='clearfix']//text()")).strip()
            if not title_text:
                title_text = xpath_first(element, "string(.)").strip()[:300]

            # 识别题型
            q_type = "单选题"
            if "单选" in title_text:
                q_type = "单选题"
            elif "多选" in title_text:
                q_type = "多选题"
            elif "判断" in title_text:
                q_type = "判断题"
            elif "填空" in title_text:
                q_type = "填空题"
            elif "简答" in title_text or "问答" in title_text:
                q_type = "简答题"
            elif element.xpath(".//input[@type='checkbox']"):
                q_type = "多选题"
            elif element.xpath(".//input[@type='radio']"):
                q_type = "单选题"
            elif element.xpath(".//textarea[contains(@name, 'answerEditor')]") or element.xpath(".//input[contains(@name, 'tiankongsize')]"):
                q_type = "填空题"

            q_text = re.sub(r'[\[【（(]\s*(单选|多选|判断|填空|简答|问答)\s*[\]】）)]', '', title_text).strip()

            # 提取选项
            options = []
            font_test = '@data-font-unresolved="true" or ' + SECRET_FONT_PREDICATE
            font_nodes = element.xpath(f'self::*[{font_test}] | .//*[{font_test}] | ancestor::*[{font_test}]')
            reasons = list(dict.fromkeys(node.get('data-font-reason') or '题目字体尚未完成可靠解码' for node in font_nodes))
            unreadable = bool(font_nodes)
            option_items = element.xpath(".//li[contains(@class, 'option')] | .//div[contains(@class, 'option')]")
            if not option_items:
                option_items = element.xpath(".//li")
            for i, opt in enumerate(option_items):
                opt_text = xpath_first(opt, "string(.)").strip()
                images = opt.xpath('.//img')
                if images:
                    image_text = ' '.join(img.get('alt', '').strip() for img in images).strip()
                    if not image_text:
                        unreadable = True
                        reasons.append('选项图片内容没有可读说明')
                    opt_text += ' ' + (image_text or '[图片内容未识别]')
                label = chr(65 + i) + ". "
                opt_text = label + re.sub(r'^[A-Z][.、．:：)）]\s*', '', opt_text)
                options.append(opt_text)
            title_images = element.xpath('.//div[contains(@class,"Zy_TItle") or contains(@class,"questionTit")]//img')
            if any(not img.get('alt', '').strip() for img in title_images):
                unreadable = True
                reasons.append('题干图片内容没有可读说明')

            # 提取题目ID
            question_id = ""
            type_inputs = element.xpath(".//input[contains(@name, 'answertype')]")
            if type_inputs:
                name = type_inputs[0].get("name", "")
                qid_match = re.search(r'answertype(\d+)', name)
                if qid_match:
                    question_id = qid_match.group(1)

            if not question_id:
                tk_inputs = element.xpath(".//input[contains(@name, 'tiankongsize')]")
                if tk_inputs:
                    name = tk_inputs[0].get("name", "")
                    qid_match = re.search(r'tiankongsize(\d+)', name)
                    if qid_match:
                        question_id = qid_match.group(1)

            if not question_id:
                qid_inputs = element.xpath(
                    ".//input[contains(@name, 'answer') and not(contains(@name, 'answerEditor')) "
                    "and not(contains(@name, 'answerId')) and not(contains(@name, 'answerwqbid'))]"
                )
                if qid_inputs:
                    name = qid_inputs[0].get("name", "")
                    qid_match = re.search(r'answer\[(\d+)\]|answer(\d+)', name)
                    if qid_match:
                        question_id = qid_match.group(1) or qid_match.group(2)

            # 方式4：从div的id或data属性中提取
            if not question_id:
                for attr_name in element.attrib:
                    attr_val = element.get(attr_name, "")
                    qid_match = re.search(r'(\d{8,})', str(attr_val))
                    if qid_match:
                        question_id = qid_match.group(1)
                        break

            return {
                "question_id": question_id,
                "question_type": q_type,
                "question_text": q_text,
                "options": options,
                "unreadable": unreadable,
                "unreadable_reason": '；'.join(dict.fromkeys(reasons)),
            }
        except Exception as e:
            logger.debug(f"单题解析失败: {e}")
            return None

    def _parse_questions_via_regex(self, html: str) -> list[dict]:
        """正则表达式解析题目（备用）"""
        questions = []
        type_patterns = [
            (r'【单选[题]?】', "单选题"), (r'\[单选[题]?\]', "单选题"),
            (r'【多选[题]?】', "多选题"), (r'\[多选[题]?\]', "多选题"),
            (r'【判断[题]?】', "判断题"), (r'\[判断[题]?\]', "判断题"),
            (r'【填空[题]?】', "填空题"), (r'\[填空[题]?\]', "填空题"),
            (r'【简答[题]?】', "简答题"), (r'\[简答[题]?\]', "简答题"),
        ]
        blocks = re.split(r'<div[^>]*class="[^"]*TiMu[^"]*"[^>]*>', html)
        for block in blocks[1:]:
            block_text = re.sub(r'<[^>]+>', '', block[:500]).strip()
            q_type = "单选题"
            for pattern, t_name in type_patterns:
                if re.search(pattern, block_text):
                    q_type = t_name
                    break
            q_text = re.sub(r'[\[【（(]\s*(单选|多选|判断|填空|简答|问答)\s*[\]】）)]', '', block_text).strip()
            if q_text and len(q_text) > 5:
                questions.append({
                    "question_id": "", "question_type": q_type,
                    "question_text": q_text[:200], "options": [],
                })
        return questions

    @staticmethod
    def _meta_of(question: dict) -> dict:
        return {
            "question_id": question.get("question_id", ""),
            "question_text": question.get("question_text", ""),
            "question_type": question.get("question_type", "单选题"),
            "options": question.get("options", []),
            "kind": question.get("kind"),
            "blank_count": question.get("blank_count", 0),
            "answer_type": question.get("answer_type", ""),
        }

    def _answerable(self, question: dict, progress: str = "") -> bool:
        """可自动作答性检查；不可作答时记录原因。"""
        icon = TYPE_ICONS.get(question.get("question_type", ""), "未知")
        if not question.get("question_text"):
            return False
        if question.get('unreadable'):
            reason = question.get('unreadable_reason') or '题目字体或图片内容未完整识别'
            self.log.warning(f'{reason}，请在学习通中核对后处理')
            return False
        # work_form 已在解析期标记；这里是第二道闸，覆盖旧版解析器/其他入口。
        residue = _encoding_issues(question.get("question_text", ""), label="题干")
        if residue:
            self.log.warning(f'{residue[0]}，已跳过作答，请在学习通中核对题目')
            return False
        if self.answer_mode == "manual":
            self.log.info(f"  {progress}{icon} 手动模式，跳过自动作答")
            return False
        return True

    def _answer_from_cache(self, question: dict, progress: str = "") -> dict | None:
        """只查本地答题缓存（批量预取阶段用），命中返回答案项。"""
        q_text = question.get("question_text", "")
        q_type = question.get("question_type", "单选题")
        options = question.get("options", [])
        if not self.question_bank:
            return None
        cached = self.question_bank.lookup(q_text, options)
        normalized = self._normalize_answer(q_type, cached, options) if cached else ""
        if not normalized:
            return None
        display_text = q_text[:50] + "..." if len(q_text) > 50 else q_text
        self.log.info(f"  {progress}{TYPE_ICONS.get(q_type, '未知')} {display_text} -> {normalized} (缓存)")
        return {**self._meta_of(question), "answer": normalized, "source": "cache"}

    def _llm_context(self) -> dict:
        context = {
            "course": self.course_name,
            "media": self.active_media_name or "",
            "kind": self.active_kind,
        }
        chapter = getattr(self, "active_chapter_name", "")
        if chapter:
            context["extra"] = f"所属章节：{chapter}"
        return context

    def _answer_via_llm_single(self, question: dict, idx: int = 0, total: int = 0) -> dict | None:
        """单题 LLM 链路（批量作答的回退路径）：严格重试一次 → 随机/跳过。"""
        q_type = question.get("question_type", "单选题")
        options = question.get("options", [])
        display_text = question.get("question_text", "")[:50] + "..." \
            if len(question.get("question_text", "")) > 50 else question.get("question_text", "")
        icon = TYPE_ICONS.get(q_type, "未知")
        progress = f"[{idx}/{total}]" if total > 0 else ""
        self.log.info(f"  {progress}{icon} {display_text}")
        self.log.info("    -> 调用 LLM...")
        llm_result = self.llm.answer_single(question, context=self._llm_context())
        answer = self._normalize_answer(q_type, llm_result, options) if llm_result else ""
        if not answer:
            self.log.info("    -> 首次未得到可用答案，使用严格模式重试...")
            llm_result = self.llm.answer_single(question, context=self._llm_context(), strict=True)
            answer = self._normalize_answer(q_type, llm_result, options) if llm_result else ""
        if answer:
            self.log.info(f"    -> 答案: {answer} (LLM)")
            return {**self._meta_of(question), "answer": answer, "source": "llm"}
        self.log.warning(f"    -> LLM 返回内容无法用于该题型: {str(llm_result)[:60]}")
        return None

    def _fallback_answer(self, question: dict, idx: int = 0, total: int = 0) -> dict | None:
        """无答案时的兜底：按配置随机，非客观题跳过。"""
        q_type = question.get("question_type", "单选题")
        options = question.get("options", [])
        q_text = question.get("question_text", "")
        display_text = q_text[:50] + "..." if len(q_text) > 50 else q_text
        icon = TYPE_ICONS.get(q_type, "未知")
        progress = f"[{idx}/{total}]" if total > 0 else ""
        random_answer = self._random_answer(q_type, options)
        if random_answer:
            self.log.warning(f"  {progress}{icon} {display_text} -> {random_answer} (随机)")
            return {**self._meta_of(question), "answer": random_answer, "source": "random"}
        self.log.warning(f"  {progress}{icon} {display_text} -> 获取失败")
        return None

    def _answer_question(self, question: dict, idx: int = 0, total: int = 0) -> dict | None:
        """回答单道题目（回退链：答题缓存 → LLM → 随机/跳过）"""
        progress = f"[{idx}/{total}]" if total > 0 else ""
        if not self._answerable(question, progress):
            return None
        cached = self._answer_from_cache(question, progress)
        if cached:
            return cached
        if self.answer_mode != "ai":
            return self._fallback_answer(question, idx, total)
        answered = self._answer_via_llm_single(question, idx, total)
        if answered:
            return answered
        return self._fallback_answer(question, idx, total)

    def _answer_batch(self, questions: list[dict]) -> list[dict | None]:
        """批量 LLM 作答：一次请求带多道题。

        解析不出的题先整批严格重试；仍失败时——若本批至少解出一题
        （说明 LLM 活着）回退逐题链路，若全败视为 LLM 不可用、直接走
        随机/跳过兜底，避免对每题发起注定失败的调用。
        """
        count = len(questions)
        if not count:
            return []
        results: list[dict | None] = [None] * count
        context = self._llm_context()

        def _apply(raw_list, positions) -> list[int]:
            """把一批 LLM 返回写回 results；返回未解析题的位置。"""
            unresolved = []
            for pos, raw in zip(positions, raw_list):
                q = questions[pos]
                q_type = q.get("question_type", "单选题")
                answer = self._normalize_answer(q_type, raw, q.get("options")) if raw else ""
                if answer:
                    results[pos] = {**self._meta_of(q), "answer": answer, "source": "llm"}
                else:
                    unresolved.append(pos)
            return unresolved

        positions = list(range(count))
        self.log.info(f"    -> 批量调用 LLM（{count} 题）...")
        unresolved = _apply(self.llm.answer(questions, context=context), positions)
        if unresolved:
            self.log.info(f"    批量作答有 {len(unresolved)} 题未解析，严格模式重试...")
            retry_questions = [questions[p] for p in unresolved]
            unresolved = _apply(self.llm.answer(retry_questions, context=context, strict=True),
                                unresolved)
        if not unresolved:
            return results

        if any(item is not None for item in results):
            # LLM 可用，个别顽固题走单题链路（缓存→严格重试→随机）
            for pos in unresolved:
                results[pos] = self._answer_question(questions[pos])
        else:
            self.log.warning("    本批 LLM 全部未解析，按兜底策略处理")
            for pos in unresolved:
                results[pos] = self._fallback_answer(questions[pos])
        return results

    def _normalize_answer(self, q_type: str, answer: str, options: list = None) -> str:
        from core.answer_validation import normalize_answer
        return normalize_answer(q_type, answer, options)
    def _random_answer(self, q_type: str, options: list) -> str | None:
        """按配置在无答案时生成随机选择，非客观题仍跳过。"""
        if self.no_answer_action != "random":
            return None
        if q_type == "判断题":
            return random.choice(["true", "false"])
        if q_type == "单选题" and options:
            return chr(65 + random.randrange(min(len(options), 26)))
        if q_type == "多选题" and options:
            count = min(len(options), 26)
            chosen = random.sample(range(count), k=random.randint(1, count))
            return "".join(chr(65 + i) for i in sorted(chosen))
        return None

    def _save_submitted_answers(self, answered: list[dict]):
        """仅在服务器接受提交后写入缓存；缓存命中项与随机答案不重复写入。"""
        if not self.question_bank or not self.auto_save:
            return
        for item in answered:
            if item.get("source") != "llm" or not item.get("answer"):
                continue
            try:
                self.question_bank.save(
                    question_text=item.get("question_text", ""),
                    question_type=item.get("question_type", ""),
                    answer=item.get("answer", ""),
                    options=item.get("options", []),
                    course_id=self.course_id,
                )
            except Exception as e:  # 缓存失败不影响提交结果
                logger.debug(f"答题缓存写入失败: {e}")

    def _legacy_submission(self, work_id: str, answered: list[dict], defaults: dict,
                           jobid: str, enc: str | None,
                           hidden_fields: dict | None) -> tuple[str, dict]:
        """旧版表单拼装：页面缺少 form 时兜底使用。"""
        type_code_map = {
            "单选题": "0", "多选题": "1", "填空题": "2", "判断题": "3", "简答题": "4",
        }

        form_data = {}
        if hidden_fields:
            form_data.update(hidden_fields)

        keys_to_remove = [k for k in form_data if
                          k.startswith("answerEditor") or
                          (k.startswith("answer") and not k.startswith("answerwqbid")
                           and not k.startswith("answerId"))]
        for k in keys_to_remove:
            del form_data[k]

        question_ids = [str(item.get("question_id", "")) for item in answered if item.get("question_id")]

        form_data.update({
            "courseId": str(self.course_id),
            "classId": str(defaults.get("clazzId", self.class_id)),
            "jobid": str(jobid),
            "originJobId": str(jobid),
            "knowledgeid": str(defaults.get("knowledgeid", "")),
            "cpi": str(self.cpi),
            "enc": str(enc or ""),
            "answerwqbid": ",".join(question_ids) + "," if question_ids else "",
            "oldWorkId": str(work_id),
            "pyFlag": "",
            "userId": str(self.user.uid or ""),
        })

        for item in answered:
            idx = item.get("question_id", "")
            answer = item.get("answer", "")
            if not idx:
                continue
            q_type_name = item.get("question_type", "单选题")
            type_code = type_code_map.get(q_type_name, "0")

            if q_type_name == "填空题":
                blanks = re.split(r'[;；]', answer) if answer else [""]
                if len(blanks) == 1 and (',' in answer or '，' in answer):
                    blanks = re.split(r'[,，]', answer)

                tk_key = f"tiankongsize{idx}"
                tk_size = int(hidden_fields.get(tk_key, len(blanks))) if hidden_fields and hidden_fields.get(tk_key) else len(blanks)
                form_data[tk_key] = str(tk_size)

                for bi in range(1, tk_size + 1):
                    blank_answer = blanks[bi - 1].strip() if bi - 1 < len(blanks) else ""
                    form_data[f"answerEditor{idx}{bi}"] = blank_answer
            elif answer:
                form_data[f"answer{idx}"] = answer

            form_data[f"answertype{idx}"] = type_code

        form_data.update({
            "_classId": str(defaults.get("clazzId", self.class_id)),
            "courseid": str(self.course_id),
            "token": form_data.get("enc_work", ""),
            "workid": form_data.get("workRelationId") or str(work_id),
            "testmooc2": "1",
            "wMicroNodeId": form_data.get("wMicroNodeId", "0"),
        })
        # totalQuestionNum 是页面下发的 32 位令牌，不是题目数量。
        # 缺失时不能拿题数顶替（会被服务端判为无效参数），只提示后原样提交。
        if not form_data.get("totalQuestionNum"):
            logger.warning("提交表单缺少 totalQuestionNum 令牌，服务端可能拒绝本次提交")
        return (SUBMIT_URL, form_data)

    def _check_submit_ready(self) -> tuple[bool, str]:
        """提交前校验作业状态：1=异常 2=需要验证码 3=正常。

        校验失败不阻断提交（接口可能变动），只在校验明确给出异常/验证码时拦截，
        避免把「验证码未过」误报成难以理解的 code-2 参数错误。
        """
        try:
            url = (f"https://mooc1.chaoxing.com/mooc-ans/work/validate?"
                   f"courseId={self.course_id}&classId={self.class_id}"
                   f"&cpi={self.cpi}&wMicroNodeId=")
            rsp = doGet(url=url, headers=self.headers)
            if not rsp:
                return (True, "")
            data = json.loads(rsp)
            if str(data.get("status")) == "1":
                return (False, "作业提交校验未通过（账号或课程状态异常）")
            if str(data.get("status")) == "2":
                return (False, "作业提交需要验证码，请在网页端完成验证后再试")
        except (AntispiderException, LoginException):
            raise
        except RequestException as exc:
            if getattr(exc.response, "status_code", None) in (401, 403, 429):
                raise
            logger.debug("提交校验接口不可用")
        except Exception as e:
            logger.debug(f"提交校验接口不可用: {type(e).__name__}")
        return (True, "")

    def _post_submission(self, url: str, headers: dict, data) -> str:
        """只重试连接超时或提交端点直接返回的 404。响应超时、跳转后 404 均无法证明未交卷。"""
        try:
            return doPost(url=url, headers=headers, data=data)
        except requests.ConnectTimeout:
            self.log.warning("提交前连接超时，2 秒后重试一次")
        except RequestException as exc:
            if getattr(exc.response, "status_code", None) != 404 or getattr(exc.response, "history", None):
                raise
            self.log.warning("提交地址返回 HTTP 404，2 秒后重试一次")
        runtime.sleep(2.0)
        return doPost(url=url, headers=headers, data=data)

    def _submit_answers(self, work_id: str, answered: list[dict], defaults: dict,
                        jobid: str, enc: str | None, ktoken: str | None,
                        hidden_fields: dict = None, page_form: dict = None,
                        page_url: str = "", page_qids: list = None) -> tuple[int, int]:
        """提交答案到服务器。

        学习通现行页面把提交端点与令牌写在页面 form 的 action 查询串里
        （addStudentWorkNewWeb?_classId=..&courseid=..&token=..&totalQuestionNum=..），
        因此优先按页面真实表单构造请求，仅在拿不到 form 时回退旧拼装方式。
        """
        self.log.info(f"  提交 {len(answered)} 道题的答案...")

        if page_form and page_form.get("found") and page_form.get("controls"):
            submit_url, form_data = work_form.build_submission(
                page_form, answered, fallback_qids=page_qids)
            logger.debug("按页面表单提交")
        else:
            submit_url, form_data = self._legacy_submission(
                work_id, answered, defaults, jobid, enc, hidden_fields)
            logger.warning("页面未提供提交表单，使用兼容模式提交")

        try:
            referer = page_url or (f"https://mooc1.chaoxing.com/mooc-ans/work/doHomeWorkNew?"
                                   f"workId={work_id}&courseid={self.course_id}"
                                   f"&clazzid={defaults.get('clazzId', self.class_id)}"
                                   f"&knowledgeid={defaults.get('knowledgeid', '')}&jobid={jobid}")
            _headers = {
                "Referer": referer,
                "X-Requested-With": "XMLHttpRequest",
                "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            }
            _headers.update(self.headers)

            # 延迟提交（模拟人工操作，可配置），等待期间可暂停/停止
            runtime.sleep(self.submit_delay)
            ready, reason = self._check_submit_ready()
            if not ready:
                self.log.error(f"  提交前校验未通过: {reason}")
                self.submit_error = reason
                self.stop_quizzes = True
                return (0, len(answered))
            rsp = self._post_submission(url=submit_url, headers=_headers, data=form_data)
            if not rsp:
                self.log.error("  提交失败: 无响应")
                self.submit_error = "平台未返回响应"
                return (0, len(answered))
            if 'antispider' in str(rsp).lower() or '<html' in str(rsp).lower():
                self.log.error("  提交失败: 触发反爬虫验证页面")
                self.submit_error = "提交返回验证页面，请在学习通核对验证和提交状态"
                self.stop_quizzes = True
                return (0, len(answered))
            try:
                result = json.loads(rsp)
                from core.answer_validation import accepted_response
                if accepted_response(result):
                    self.log.info("  提交成功!")
                    return (len(answered), 0)
                else:
                    msg = result.get('msg', '未知错误')
                    self.log.error(f"  提交失败! {msg}")
                    self.submit_error = f"平台拒绝提交：{msg}"
                    return (0, len(answered))
            except (json.JSONDecodeError, TypeError):
                self.log.warning(f"  提交响应非JSON: {rsp[:100]}")
                self.submit_error = "平台返回内容无法解析，可能是登录状态失效"
                return (0, len(answered))
        except (AntispiderException, LoginException):
            raise
        except Exception as exc:
            code = getattr(getattr(exc, "response", None), "status_code", None)
            reason = f"HTTP {code}" if code else type(exc).__name__
            if isinstance(exc, requests.Timeout):
                reason = "连接超时" if isinstance(exc, requests.ConnectTimeout) else "响应超时"
            elif isinstance(exc, requests.ConnectionError):
                reason = "网络连接中断"
            self.submit_error = f"测验提交异常（{reason}），请在学习通核对提交状态"
            self.stop_quizzes = True
            self.log.error(self.submit_error)
            return (0, len(answered))




