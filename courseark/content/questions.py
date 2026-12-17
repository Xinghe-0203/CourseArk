"""题面解析。兼容不同版本的 HTML 结构，不触发网络访问。"""

import re

from lxml import etree

from courseark.runtime import logger
from . import work_form
from .font_decoder import SECRET_FONT_PREDICATE


def hidden_fields(html: str) -> dict:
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


def parse_questions(html: str) -> list[dict]:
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
            q = parse_single_question(timu)
            if q:
                questions.append(q)

        if not questions:
            questions = _parse_questions_via_regex(html)
    except Exception as e:
        logger.warning(f"题目页面格式异常，{type(e).__name__}")
        questions = _parse_questions_via_regex(html)
    return questions


def parse_single_question(element) -> dict | None:
    """解析单道题目"""
    try:
        title_text = "".join(element.xpath(
            ".//div[contains(@class, 'Zy_TItle') or contains(@class, 'questionTit')]//text()"
        )).strip()
        if not title_text:
            title_text = "".join(element.xpath(".//div[@class='clearfix']//text()")).strip()
        if not title_text:
            title_text = element.xpath("string(.)").strip()[:300]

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
            opt_text = opt.xpath("string(.)").strip()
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
        logger.debug(f"单题解析失败，{type(e).__name__}")
        return None


def _parse_questions_via_regex(html: str) -> list[dict]:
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


def unavailable_reason(html: str) -> str:
    """已识别的平台提示不再当作临时空白页刷新，也不推断作业已成功。"""
    root = etree.HTML(html) if html else None
    if root is None:
        return ""
    lines = root.xpath("//body//text()[not(ancestor::script) and not(ancestor::style)]")
    visible = " ".join(line.strip() for line in lines if line.strip())[:2000]
    cases = (
        (("作业未开始", "测验未开始", "作业未开放", "未到开放时间"), "作业尚未开放，请核对开放时间"),
        (("作业已截止", "作业已过期", "已超过截止时间"), "作业已截止，请在学习通核对截止时间"),
        (("作业已提交", "您已提交", "作业已批阅", "已完成该作业"), "平台提示已提交或已批阅，请核对完成状态"),
        (("没有访问权限", "无权访问", "无权查看", "无权限访问"), "当前账号没有访问权限，请核对课程和班级"),
        (("参数传递不正确", "链接已失效", "访问链接过期"), "作业链接已失效，请刷新课程后再试"),
    )
    return next((reason for labels, reason in cases if any(label in visible for label in labels)), "")
