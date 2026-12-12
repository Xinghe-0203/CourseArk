"""多账号工作台聚合路由。"""

from fastapi import APIRouter

from .. import accounts, sync_service
from ..task_model import COURSE_FEATURES
from .. import main

router = APIRouter()

# 课程页管理的功能（逗号分隔，供 SQL IN 使用）；旧版独立模块不计入
_FEATURES = ",".join(COURSE_FEATURES)
_CURRENT_STATES = "pending,starting,logging_in,loading_courses,running,pausing,paused,stopping"
_TERMINAL_STATES = "succeeded,failed,stopped,interrupted"


@router.get('/api/workspace/accounts')
def account_workspace():
    """多账号工作台，一次读取各账号课程、当前任务和最近结果。

    独立考试（exam）与课程任务点、独立作业同属课程页管理的功能，一并计入；
    此前被漏掉，考试任务在课程页上看不到、账号级批量操作也管不到。
    """
    db = main.db
    items = []
    for account in accounts.list_accounts():
        account_id = account['id']
        course_rows = db.list_courses(account_id)
        current, offset = [], 0
        filters = {'account_id': account_id, 'feature': _FEATURES, 'status': _CURRENT_STATES}
        while True:
            page = db.list_tasks(filters, limit=500, offset=offset)
            current.extend(page)
            if len(page) < 500:
                break
            offset += len(page)
        recent = db.list_tasks({'account_id': account_id, 'feature': _FEATURES,
                                'status': _TERMINAL_STATES}, limit=12)
        # T5：本账号 current+recent 一次性批量预取未完成单元数，消灭逐行 N+1
        precomputed = main._unfinished_units_batch(current + recent)
        batch = main._batch_info(current + recent)
        scope = {'account_id': account_id}
        items.append({
            'account': {**account, 'syncing': sync_service.is_syncing(account_id),
                        'session': main.sessions.status(account_id)},
            'courses': [{'course_id': c['course_id'], 'class_id': c['class_id'], 'cpi': c['cpi'],
                         'name': c['name'], 'author': c['author'], 'if_open': bool(c['if_open']),
                         'mission_fn': c['mission_fn'], 'mission_all': c['mission_all'],
                         'synced_at': c['synced_at']} for c in course_rows],
            'tasks': [main._task_view(t, precomputed, batch) for t in current],
            'recent': [main._task_view(t, precomputed, batch) for t in recent],
            'counts': {
                'active': db.count_tasks({**scope, 'feature': _FEATURES,
                                          'status': 'running,starting,logging_in,loading_courses,pausing,stopping'}),
                'pending': db.count_tasks({**scope, 'feature': _FEATURES, 'status': 'pending'}),
                'paused': db.count_tasks({**scope, 'feature': _FEATURES, 'status': 'paused'}),
                'succeeded': db.count_tasks({**scope, 'feature': _FEATURES, 'status': 'succeeded'}),
                'failed': db.count_tasks({**scope, 'feature': _FEATURES, 'status': 'failed,interrupted'}),
            },
        })
    return {'items': items}
