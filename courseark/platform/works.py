"""只读的作业页面访问。仅在正常空内容时尝试另一个页面，保留原始错误分类。"""

import re
import time
from dataclasses import dataclass
from urllib.parse import urlencode, urljoin

from courseark.content import questions, work_form
from courseark.content.font_decoder import FontDecoder
from courseark.errors import PageUnavailable, RequestException
from .http import get as doGet
from .urls import platform_url

WORK_API_URL = "https://mooc1.chaoxing.com/mooc-ans/api/work"
# 作业详情页：api/work 只回空壳时，题目仍渲染在这个文档里
WORK_PAGE_URL = "https://mooc1.chaoxing.com/mooc-ans/work/doHomeWorkNew"


@dataclass(slots=True)
class WorkPages:
    course_id: str
    class_id: str
    cpi: str
    headers: dict
    font_decoder: FontDecoder

    def independent(self, page_url: str, work_id: str, answer_id: str = ""):
        if page_url:
            page_url = platform_url(page_url)
            html = doGet(url=page_url, headers=self.headers)
            result = self._parse(html, page_url)
            if result:
                return result
            next_url = self._find_work_question_url(html)
            if next_url:
                next_url = platform_url(urljoin(page_url, next_url))
                if next_url != page_url:
                    result = self._parse(doGet(url=next_url, headers=self.headers), next_url)
                    if result:
                        return result
        return self._fetch_independent_via_api(work_id, answer_id)

    def _parse(self, html: str, base_url: str):
        if not html:
            return None
        decoded = self.font_decoder.decode_page(html)
        items = questions.parse_questions(decoded)
        if not items:
            # 仅在没有题面时解释平台状态，不用题干中的文字推断开放或完成状态。
            message = questions.unavailable_reason(decoded)
            if message:
                raise PageUnavailable(message)
            return None
        return items, questions.hidden_fields(decoded), work_form.parse_form(decoded, base_url=base_url)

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
        return self.api(params)

    def chapter(self, work_id: str, jobid: str, defaults: dict,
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

        result = self.api(params)
        if result and result[0]:
            return result
        page = self._fetch_questions_from_page(work_id, defaults, enc, ktoken)
        if not page:
            raise RequestException("测验接口和详情页均未返回可识别的题目，请核对开放时间和提交状态")
        return page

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
        return self._parse(doGet(url=url, headers=self.headers), url)

    def find_enc(self, jobid: str) -> str | None:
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

    def find_ktoken(self, jobid: str, enc: str | None) -> str | None:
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

    def api(self, params: dict):
        # 表单的相对 action 以实际呈现页面为基准。
        referer = (f"{WORK_PAGE_URL}?workId={params.get('workId', '')}&courseid={self.course_id}"
                   f"&clazzid={params.get('clazzId', '')}&ut=s")
        headers = {"Referer": referer, "X-Requested-With": "XMLHttpRequest", **self.headers}
        html = doGet(url=f"{WORK_API_URL}?{urlencode(params)}", headers=headers)
        return self._parse(html, referer)
