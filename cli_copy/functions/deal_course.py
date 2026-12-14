"""
AutoChaoxingCLI - 课程任务处理器

负责：
1. 获取课程章节列表
2. 解析每个章节的任务点
3. 根据任务类型分发给对应处理器
4. 管理视频刷取的 ThreadPoolExecutor 并发任务
5. 对作业/测验自动调用AI答题
"""

import re
import time

from core import runtime
from core.runtime import logger
from lxml import etree

from core.chapter_parser import parse_cards
from core.config import Config
from core.exceptions import AntispiderException, RequestException
from core.request_client import get as doGet, get_client, xpath_first


_TAG_LIKE = re.compile(r"<[^>]{1,120}>")


def _clean_name(value):
    """去掉名称里的 HTML 标签与多余空白（字体反爬会在名称中留下 <font> 标记）"""
    if not value:
        return value
    text = _TAG_LIKE.sub("", str(value))
    text = text.replace("&nbsp;", " ").replace("&amp;", "&")
    return re.sub(r"\s{2,}", " ", text).strip() or None


class DealCourse:
    """
    课程任务处理器

    Attributes:
        user: 用户对象
        course: 课程对象
        log: 日志对象
        mission_list: 待完成任务列表
        video_mode: 视频完成模式 (instant/real_time)
        max_workers: 最大并发线程数
    """

    def __init__(self, user, course, log, ui=None):
        self.user = user
        self.course = course
        self.log = log
        self.ui = ui
        self.course_name = course.course_name
        self.class_id = course.class_id
        self.course_id = course.course_id
        self.cpi = course.cpi
        self.mission_list = []
        self.video_mode = Config.get("video.mode", "hybrid")
        self.max_workers = Config.get("video.max_workers", 20)
        # 连续反爬达到阈值后置位：剩余章节不再逐页撞墙，直接终止本课程
        self.antispider_blocked = False

    clean_name = staticmethod(_clean_name)

    def do_finish(self):
        from functions.course_execution import CourseExecution
        return CourseExecution(self).run()

    def deal_course(self):
        """获取并展示课程章节列表"""
        self.mission_list.clear()
        self.log.info(f"正在获取'{self.course_name}'课程的章节...")
        self.course.get_chapter()

        if self.course.chapter_list:
            self.log.success(f"'{self.course_name}'课程章节获取成功")
            runtime.sleep(0.4)
            for catalog_item in self.course.chapter_list:
                self.log.info(f"  [+] {catalog_item.get('catalog_name')}")
                for chapter_item in catalog_item.get("child_chapter"):
                    self.mission_list.append(chapter_item)
                    indent = "    " + "  " * chapter_item.get("depth", 0)
                    job_count = chapter_item.get("job_count", 0)
                    job_str = f" [{job_count}个待完成]" if job_count > 0 else " [全部完成]"
                    locked = "[锁] " if not chapter_item.get("available") else ""
                    self.log.info(f"{indent}{locked}{chapter_item.get('name')}{job_str}")
            self.log.success(f"'{self.course_name}'课程章节展示完毕 (共{len(self.mission_list)}个章节)")
            runtime.emit("course_started", f"课程'{self.course_name}'章节已就绪", stage="course", payload={
                "course_name": self.course_name,
                "chapter_total": len(self.mission_list),
            })
        else:
            self.log.info(f"'{self.course_name}'当前暂无章节与课程任务点")

    def _study_empty_page(self, chapter_item: dict) -> bool:
        """
        完成"空页面"任务点

        部分章节的任务点是"进入章节即完成"（无具体多媒体附件）。
        通过访问 studentstudyAjax 接口即可将该任务点标记为已完成。

        Args:
            chapter_item: 章节信息，需包含knowledge_id

        Returns:
            bool: 完成成功返回True
        """
        knowledge_id = chapter_item.get("knowledge_id")
        if not knowledge_id:
            return False
        _url = (f"https://mooc1.chaoxing.com/mooc-ans/mycourse/studentstudyAjax?"
                f"courseId={self.course_id}&clazzid={self.class_id}"
                f"&chapterId={knowledge_id}&cpi={self.cpi}"
                f"&verificationcode=&mooc2=1&microTopicId=0&editorPreview=0")
        rsp = self._safe_doGet(_url, self.user.headers)
        if not rsp or 'login' in rsp.lower() or 'antispider' in rsp.lower():
            return False
        # 页面访问不等于完成；重新获取章节，确认待完成数量确实归零。
        self.course.get_chapter()
        for catalog in self.course.chapter_list or []:
            for item in catalog.get('child_chapter') or []:
                if str(item.get('knowledge_id')) == str(knowledge_id):
                    return item.get('job_count') == 0
        return False

    def deal_chapter(self, chapter_item: dict, *, strict: bool = False) -> list:
        """
        处理单个章节，获取其媒体附件列表

        Args:
            chapter_item: 章节字典，需包含knowledge_id
            strict: 刷新测验时由调用方统一重试，禁止吞掉错误或使用不完整的页面

        Returns:
            list: 媒体附件列表
        """
        read = doGet if strict else self._safe_doGet
        knowledge_id = chapter_item.get("knowledge_id")
        page_count = (self._safe_read_card_count(knowledge_id, strict=True) if strict
                      else self._safe_read_card_count(knowledge_id))
        attach_list = []
        not_open = False
        failed_pages: list[str] = []
        chapter_name = chapter_item.get("name", "未知章节")
        for page in range(page_count):
            try:
                medias_url = (f"https://mooc1.chaoxing.com/knowledge/cards?"
                              f"clazzid={self.class_id}&courseid={self.course_id}"
                              f"&knowledgeid={chapter_item.get('knowledge_id')}"
                              f"&num={page}&ut=s&cpi={self.cpi}&v=20160407-1")
                medias_rsp = read(medias_url, self.user.headers)
                if not medias_rsp:
                    raise RequestException("章节任务页返回空响应")
                if "章节未开放" in medias_rsp:
                    not_open = True
                    break
                attach_list.extend(parse_cards(medias_rsp))
            except Exception as e:
                if strict:
                    raise
                # 此前只记 debug 并静默跳过：章节悄悄丢任务点，最后表现成
                # 「平台还有 N 个任务点未完成但识别不到」这类迷惑性失败。
                # 升级为 warning + 结构化事件，让任务详情直接可见根因。
                failed_pages.append(str(page + 1))
                self.log.warning(
                    f"章节'{chapter_name}'第{page + 1}页任务数据读取失败"
                    f"（网络原因），本章任务可能不完整: {e}")
                # 连续反爬已判定需要人工验证：继续翻页只会给同一面墙再撞几次，
                # 直接收手并把结论抛给用户（由 course_execution 中止整个课程）。
                client = get_client()
                if client.needs_manual_verification:
                    self.antispider_blocked = True
                    runtime.emit("antispider_required", self._antispider_abort_reason(),
                                 stage="antispider", level="error",
                                 payload={"chapter": chapter_name,
                                          "streak": client.antispider_streak})
                    break
                continue
        if failed_pages:
            runtime.emit("chapter_warning",
                         f"章节'{chapter_name}'有 {len(failed_pages)} 页任务数据读取失败",
                         stage="chapter", level="warning",
                         payload={"chapter": chapter_name,
                                  "failed_pages": ",".join(failed_pages),
                                  "pages": page_count})
        if not_open:
            self.log.info(f"  章节'{chapter_name}'未开放，跳过")
            chapter_item["_not_open"] = True
        return attach_list

    def _safe_doGet(self, url: str, headers: dict, max_retries: int = 3) -> str:
        """安全的 GET：网络错误静默跳过；反爬按「连续次数」决定是否值得重试。

        实测（Photoshop 121 章课程）：每次冷却结束的第一次请求必然再被 202，
        4 页的章节空了 49 分钟才放弃，随后下一章继续撞同一面墙。平台要的是
        人工验证，不是等时间——所以连续反爬达到阈值时立即放弃，由上层把
        「需要人工验证」报给用户，而不是把整个任务耗在冷却里。
        """
        for attempt in range(max_retries + 1):
            try:
                return doGet(url=url, headers=headers)
            except AntispiderException as e:
                client = get_client()
                if client.needs_manual_verification:
                    logger.error(
                        f"连续 {client.antispider_streak} 次反爬，需要人工验证，"
                        f"本页放弃：{url[:90]}")
                    return ""
                if attempt >= max_retries:
                    logger.error("反爬虫重试后仍失败，放弃此请求")
                    return ""
                # 读取全局冷却剩余时间，避免在冷却期内重试
                with client.lock:
                    remaining = client.antispider_until - time.time()  # epoch 秒，跨进程共享
                wait_time = max(remaining + 5, 30)
                logger.warning(f"触发反爬虫({e})，等待{wait_time:.0f}秒后重试")
                # runtime.sleep：反爬冷却期间保持暂停/停止响应（v2.4.0 T1）
                runtime.sleep(wait_time)
            except RequestException:
                return ""
        return ""

    def _antispider_abort_reason(self) -> str:
        """连续反爬时给用户的结论：不是「稍后重试」，而是必须去网页端验证。"""
        client = get_client()
        return (f"连续 {client.antispider_streak} 次触发平台反爬验证，"
                f"请在浏览器打开学习通完成人机验证后再执行本课程")

    def _safe_read_card_count(self, knowledge_id, *, strict: bool = False) -> int:
        """安全获取章节的总页码数"""
        _url = 'https://mooc1.chaoxing.com/mycourse/studentstudyAjax?'
        data = (f"courseId={self.course_id}&clazzid={self.class_id}"
                f"&chapterId={knowledge_id}&cpi={self.cpi}"
                f"&verificationcode=&mooc2=1")
        read = doGet if strict else self._safe_doGet
        rsp = read(_url + data, self.user.headers)
        if not rsp:
            if strict:
                raise RequestException("章节目录返回空响应")
            return 0
        rsp_HTML = etree.HTML(rsp)
        card_count_str = xpath_first(rsp_HTML, "//input[@id='cardcount']/@value")
        if not card_count_str:
            match = re.search(r'\bcardcount\s*[:=]\s*["\']?(\d+)', rsp, re.I)
            # 新页面没有旧的隐藏 input 时仍读取第一页卡片，不能直接判为空章节。
            return int(match.group(1)) if match else 1
        try:
            return int(card_count_str)
        except (ValueError, TypeError):
            return 0


