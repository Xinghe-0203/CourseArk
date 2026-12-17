"""按稳定工作单元合并真实进度，与日志和答题统计独立。"""
import math

# 任务点类型的中文名（界面与失败摘要共用）
KIND_LABELS = {
    "video": "视频", "audio": "音频", "live": "直播", "work": "作业", "workid": "作业",
    "chapter": "章节", "read": "阅读", "document": "文档", "book": "图书", "vote": "投票",
    "bbs": "讨论", "homework": "独立作业", "exam": "考试", "progress": "学习访问",
    "download": "资源下载", "course": "课程", "unsupported": "暂不支持的类型",
}

STATUS_LABELS = {
    "pending": "未开始", "running": "进行中", "succeeded": "已完成",
    "failed": "未完成", "skipped": "已跳过", "blocked": "受阻",
}

# 单元没有带说明时，按状态给出的默认解释
_DEFAULT_DETAIL = {
    "succeeded": "任务点已完成",
    "blocked": "平台未确认完成，需要在学习通网页端手动处理",
    "failed": "处理未成功，可以重新执行该任务",
    "skipped": "本次未处理（已跳过）",
    "running": "任务结束时仍在处理，尚未完成",
    "pending": "任务结束时还没有处理到",
}


def kind_label(kind) -> str:
    text = str(kind or "")
    return KIND_LABELS.get(text, text or "任务点")


def reduce_progress(state: dict, event: str, payload: dict) -> dict:
    """合并一条进度事件，返回新 state（写时复制，不修改传入对象）。

    v2.4.0 T4：原来每个事件 deepcopy 整个 state（含全部 units）——每任务几百个
    单元 × 每秒多条播放事件时开销显著。改为单层复制：state/units 两个容器每次
    新建，但未被本事件触及的 unit dict 原样共享（它们在原 state 里也不会再被
    修改——本函数的所有写入都落在新建容器或复制后的 unit 上）。
    """
    src = state if isinstance(state, dict) else None
    prior = src.get('units') if src else None
    result = {
        'units': dict(prior) if isinstance(prior, dict) else {},
        'sealed': bool(src.get('sealed')) if src else False,
    }
    units = result['units']
    if event == 'work_plan':
        planned = payload.get('units')
        for item in planned if isinstance(planned, list) else ():
            if isinstance(item, dict) and item.get('id'):
                key = str(item['id'])
                # payload 先展开、旧 unit 后展开：与 deepcopy 版语义一致（旧值优先）
                units[key] = {**item, **units.get(key, {}), 'id': key}
        if 'sealed' in payload:
            result['sealed'] = bool(payload['sealed'])
    elif payload.get('id'):
        key = str(payload['id'])
        old = units.get(key) or {'id': key}
        # 重复/晚到的播放事件不能把终态工作回退为运行中。
        if old.get('status') not in ('succeeded', 'failed', 'skipped', 'blocked'):
            units[key] = {**old, **payload, 'id': key}
            if event == 'work_progress':
                units[key]['status'] = 'running'
        else:
            units[key] = old
    return result


def _unit_item(unit: dict) -> dict:
    status = str(unit.get('status') or 'pending')
    detail = str(unit.get('detail') or '').strip()[:300]
    if not detail:
        detail = _DEFAULT_DETAIL.get(status, _DEFAULT_DETAIL['pending'])
    return {
        'id': unit.get('id'),
        'name': str(unit.get('name') or '') or '未命名任务点',
        'kind': str(unit.get('kind') or ''),
        'kind_label': kind_label(unit.get('kind')),
        'status': status,
        'already_done': bool(unit.get('already_done')),
        'status_label': ('此前已完成' if status == 'succeeded' and unit.get('already_done')
                         else STATUS_LABELS.get(status, status)),
        'detail': detail,
        'current': unit.get('current'),
        'total': unit.get('total'),
    }


def unit_items(state: dict) -> list:
    """全部单元（保持计划顺序）的展示项；单元没有带说明时按状态给出默认解释。"""
    units = (state or {}).get('units') if isinstance(state, dict) else None
    return [_unit_item(unit) for unit in (units or {}).values() if isinstance(unit, dict)]


def unfinished(state: dict) -> list:
    """未完成的单元（状态不是 succeeded），保持计划顺序。

    `detail` 是这个单元为什么没完成的人话说明：Worker 在 work_result 里带来；
    旧任务没有记录时按状态给出默认解释，保证不会出现「只知道没完成、不知道为什么」。
    """
    return [item for item in unit_items(state) if item['status'] != 'succeeded']


def failure_summary(state: dict, limit: int = 3) -> str:
    """
    「哪些没完成、为什么」的一句话摘要（任务列表的原因列、总览的「需要处理」用）。

    返回空串表示没有未完成单元——此时调用方应保留任务原本的失败原因。
    """
    items = unfinished(state)
    if not items:
        return ""
    by_status = {}
    for item in items:
        by_status[item['status_label']] = by_status.get(item['status_label'], 0) + 1
    # 「未完成 5」这种和总数重复的分项不再单列
    parts = [f"{count} 个{label}" for label, count in by_status.items()
             if label != STATUS_LABELS['failed']]
    head = f"{len(items)} 个任务点未完成"
    if parts:
        head += "（" + "、".join(parts) + "）"
    shown = []
    for item in items[:max(1, limit)]:
        shown.append(f"{item['kind_label']}「{item['name']}」：{item['detail']}")
    tail = f" 等 {len(items)} 项" if len(items) > limit else ""
    return (head + "：" + "；".join(shown) + tail)[:300]


# Worker 收尾时的笼统失败文案（worker/runner.py）：命中它才用单元明细替换
GENERIC_FAILURE = "部分内容未完成"


def specific_failure(error, state: dict) -> str:
    """
    任务级失败原因。

    Worker 自己给出的具体原因（登录失败、触发反爬、课程不存在……）原样保留；
    只有笼统的「部分内容未完成」才换成「哪些任务点没完成、为什么」。
    """
    text = str(error or "").strip()
    if GENERIC_FAILURE not in text:
        return text
    summary = failure_summary(state)
    if not summary:
        return text
    return f"{summary}。可在任务详情的「任务点」里逐项查看"


def summarize(state: dict) -> dict:
    units = list((state or {}).get('units', {}).values())
    counts = {s: sum(u.get('status') == s for u in units) for s in ('succeeded', 'failed', 'skipped', 'blocked')}
    done = counts['succeeded']
    fractional = 0.0
    for unit in units:
        if unit.get('status') != 'running':
            continue
        try:
            ratio = float(unit.get('current', 0)) / float(unit.get('total', 0))
            if math.isfinite(ratio):
                fractional += max(0, min(ratio, .99))
        except (TypeError, ValueError, ZeroDivisionError):
            pass
    known = bool((state or {}).get('sealed')) and bool(units)
    return {'total': len(units), 'completed': done, **counts,
            'sealed': bool((state or {}).get('sealed')),
            'percent': round((done + fractional) * 100 / len(units), 1) if known else None,
            'active': [{'id': u['id'], 'name': u.get('name', ''), 'kind': u.get('kind', ''),
                        'current': u.get('current'), 'total': u.get('total')}
                       for u in units if u.get('status') == 'running'][:20]}
