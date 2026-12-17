"""网页课程执行：先发现工作范围，再按稳定 ID 执行并确认结果。"""
from courseark import runtime
from courseark.platform.chapters import work_id
from courseark.errors import AntispiderException, LoginException, QuizStopped, RequestException, humanize_error
from courseark.platform.media.video import Video
from courseark.platform.media.live import Live
from courseark.platform.media.work import Work
from courseark.platform.media.read import Read
from courseark.platform.media.document import Document
from courseark.platform.media.book import Book
from courseark.platform.media.vote import Vote
from courseark.platform.media.bbs import Bbs


class CourseExecution:
    def __init__(self, handler):
        self.handler = handler
        self.jobs = []
        self.stats = {'success': 0, 'failed': 0, 'already_done': 0, 'skipped': 0}
        # ui 可为 None（单元测试直接构造），回调存在时每个任务点完成即计数
        self.ui = getattr(handler, 'ui', None)

    @staticmethod
    def _quiz_blocked_reason(result):
        """把测验未完成的原因说清楚：平台拒绝、部分题未识别、还是任务点未确认。"""
        error = (result.get('submit_error') or '').strip()
        if error:
            return error
        questions = int(result.get('questions') or 0)
        submit_ok = int(result.get('submit_ok') or 0)
        unreadable = int(result.get('unreadable') or 0)
        if not questions:
            return '平台没有返回题目内容（作业接口与详情页都没有解析到题目），请在网页端核对'
        if questions and not submit_ok:
            if unreadable >= questions:
                return f'{questions} 道题的题干或选项未能识别，未提交答案，请在网页端核对'
            return f'{questions} 道题未获得可靠答案，未提交，请在网页端核对'
        if submit_ok < questions:
            return f'平台只接受 {submit_ok}/{questions} 题答案，其余题未能作答或提交失败'
        return '测验有未作答题目或平台未确认完成，请核对'

    def result(self, job, status, detail=''):
        runtime.emit('work_result', detail or job['name'], stage=job['kind'],
                     level='warning' if status in ('failed', 'blocked') else 'info',
                     payload={'id': job['id'], 'name': job['name'], 'kind': job['kind'],
                              'status': status, 'detail': detail})
        if status == 'succeeded':
            self.stats['success'] += 1
            if self.ui is not None:
                self.ui.count_success()
        elif status in ('failed', 'blocked'):
            self.stats['failed'] += 1
            if self.ui is not None:
                self.ui.count_failed()
        else:
            self.stats['skipped'] += 1
            if self.ui is not None:
                self.ui.count_skipped()

    def _already_done(self, job):
        self.stats['already_done'] += 1
        runtime.emit('work_result', '此前已完成', stage=job['kind'],
                     payload={'id': job['id'], 'name': job['name'], 'status': 'succeeded',
                              'already_done': True, 'detail': '平台已确认完成，本次未重复处理'})
        if self.ui is not None:
            self.ui.task_already_done(job['name'], job['kind'])

    def discover(self):
        h = self.handler
        h.deal_course()
        seen = set()
        for index, chapter in enumerate(h.mission_list, 1):
            runtime.checkpoint()
            if not chapter.get('available') or not chapter.get('job_count', 0):
                continue
            if h.ui:
                h.ui.start_section(chapter.get('name', ''), index, len(h.mission_list))
            cards = h.deal_chapter(chapter)
            if chapter.get('_read_failed'):
                self.jobs.append({'id': 'read-error:' + str(chapter.get('knowledge_id')),
                                  'name': chapter.get('name', '章节'), 'kind': 'chapter',
                                  'chapter': chapter, 'media': None, 'defaults': {}})
                # 该章可能只有部分卡片，不能把缺失内容误认为「空页面」。
                continue
            if not cards:
                job = {'id': 'chapter:' + str(chapter.get('knowledge_id')), 'name': chapter.get('name', '章节'),
                       'kind': 'chapter', 'chapter': chapter, 'media': None, 'defaults': {}}
                self.jobs.append(job)
                continue
            for card in cards:
                defaults = card.get('defaults') or {}
                for media in card.get('attachments') or []:
                    if not isinstance(media, dict):
                        continue
                    prop = media.get('property') or {}
                    if media.get('job') is None and not media.get('jobid') and not prop.get('jobid') and not media.get('isPassed'):
                        # 普通资源不是任务点，不能充当“此前已完成”抬高百分比。
                        continue
                    key = work_id(media, chapter.get('knowledge_id', ''))
                    if key in seen:
                        continue
                    seen.add(key)
                    module = prop.get('module', '')
                    kind = {'insertaudio': 'audio', 'insertvideo': 'video', 'insertvote': 'vote',
                            'insertbbs': 'bbs', 'insertdoc': 'document', 'insertwork': 'work',
                            'work': 'work', 'insertbook': 'book'}.get(module, media.get('type') or '')
                    if kind == 'workid':
                        kind = 'work'
                    if not kind and prop.get('bookname'):
                        kind = 'book'
                    self.jobs.append({'id': key, 'name': h.clean_name(prop.get('name')) or chapter.get('name') or '未命名任务',
                                      'kind': kind or 'unsupported', 'chapter': chapter, 'media': media, 'defaults': defaults})
    def _finish_without_jobs(self, kinds=None):
        """发现阶段没有任务点时的收尾。

        平台任务点还有未完成（mission_fn < mission_all）却一个都识别不出来时，
        必须让任务失败：旧行为是静默 succeeded，用户会误以为「已完成，不做了」。
        """
        h = self.handler
        if kinds is not None:
            detail = '本次没有需要处理的' + '/'.join(sorted(kinds)) + '类型任务点'
            h.log.info(detail)
            runtime.emit('work_plan', '任务范围已读取', stage='course', payload={'units': [], 'sealed': True})
            if h.ui:
                h.ui.record_course_result(0, 0, 0)
            return {**self.stats, 'chapters': len(h.mission_list), 'no_pending': True}
        mission_all = int(getattr(h.course, 'mission_all', 0) or 0)
        mission_fn = int(getattr(h.course, 'mission_fn', 0) or 0)
        pending = max(0, mission_all - mission_fn)
        if mission_all > 0 and pending > 0:
            raise RequestException(
                f'平台显示还有 {pending} 个任务点未完成（{mission_fn}/{mission_all}），'
                f'但未能识别具体任务；请更新到最新版本或查看诊断日志')
        detail = (f'平台显示课程任务点已完成（{mission_fn}/{mission_all}），本次没有需要处理的任务'
                  if mission_all > 0 else '课程暂无任务点，本次没有需要处理的任务')
        h.log.success(detail)
        runtime.emit('work_plan', '任务范围已读取', stage='course', payload={'units': [], 'sealed': True})
        runtime.emit('work_result', detail, stage='course',
                     payload={'id': 'course', 'name': h.course.course_name,
                              'status': 'succeeded', 'kind': 'course', 'no_pending': True})
        if h.ui:
            h.ui.record_course_result(0, 0, 0)
        return {**self.stats, 'chapters': len(h.mission_list), 'no_pending': True}

    def run(self, kinds=None):
        h = self.handler
        if not h.course.if_open:
            h.log.warning('课程已关闭，无法执行任务')
            if h.ui:
                h.ui.record_course_result(0, 1, 0)
            return {'success': 0, 'failed': 1}
        self.discover()
        if kinds is not None:
            self.jobs = [j for j in self.jobs if j['kind'] in kinds or j['kind'] == 'chapter']
        if not self.jobs:
            return self._finish_without_jobs(kinds)
        runtime.emit('work_plan', '任务范围已读取', stage='course', payload={
            'units': [{'id': j['id'], 'name': j['name'], 'kind': j['kind']} for j in self.jobs], 'sealed': True})
        videos, exams = [], []
        for job in self.jobs:
            runtime.checkpoint()
            media, kind, defaults = job['media'], job['kind'], job['defaults']
            if media is not None and (media.get('job') is None or media.get('job') is False or media.get('isPassed') is True):
                self._already_done(job)
                continue
            # 「开始处理」只在真正要做的时刻上报：视频等批量任务此刻只是入队，
            # 以前在这里就把 72 个任务点全标成「进行中」，看起来像全都卡住了
            try:
                if kind in ('video', 'audio', 'live'):
                    cls = Live if kind == 'live' else Video
                    args = (media, h.user.headers, defaults, h.course_id)
                    obj = cls(*args) if kind == 'live' else cls(*args, dtype='Audio' if kind == 'audio' else 'Video', name=job['name'])
                    obj.name = job['name']
                    obj.work_unit_id = job['id']
                    videos.append({'video': obj, 'mode': 'live' if kind == 'live' else h.video_mode})
                elif kind == 'work':
                    exams.append(job)
                elif kind == 'chapter':
                    runtime.emit('work_started', '正在处理任务', stage=kind,
                                 payload={'id': job['id'], 'name': job['name'],
                                          'kind': kind, 'status': 'running'})
                    if job['chapter'].get('_read_failed'):
                        self.result(job, 'failed', '章节任务页读取不完整，请核对登录状态和课程权限')
                    elif job['chapter'].get('_not_open'):
                        self.result(job, 'blocked', '章节未开放，请在学习通查看开放时间')
                    else:
                        self.result(job, 'succeeded' if h._study_empty_page(job['chapter']) else 'failed', '核对章节任务点结果')
                else:
                    cls = {'read': Read, 'document': Document, 'book': Book, 'vote': Vote, 'bbs': Bbs}.get(kind)
                    if cls is None:
                        self.result(job, 'blocked', f'此章节任务类型尚未支持：{kind}，请在学习通处理')
                    else:
                        runtime.emit('work_started', '正在处理任务', stage=kind,
                                     payload={'id': job['id'], 'name': job['name'],
                                              'kind': kind, 'status': 'running'})
                        ok = cls(media, h.user.headers, defaults, h.course_id).do_finish()
                        self.result(job, 'succeeded' if ok else 'failed', '任务点已确认完成' if ok else '平台尚未确认任务点完成')
            except (AntispiderException, LoginException):
                raise
            except Exception as exc:
                self.result(job, 'failed', f'任务点处理失败：{humanize_error(exc)}')
        if videos:
            from courseark.execution.video import VideoBatch
            result = VideoBatch(h.user, h.course, h.log, self.ui).batch_run_videos(
                videos, h.max_workers)
            self.stats['success'] += result['success']
            self.stats['failed'] += result['failed']
        if exams:
            from courseark.execution.work import WorkService
            from courseark.execution.quizzes import QuizReader, read_failure
            exam = WorkService(h.user, h.course, h.log, h.ui)
            reader = QuizReader(h, after_video=bool(videos))
            for index, job in enumerate(exams):
                runtime.checkpoint()
                remaining = len(exams) - index - 1
                runtime.emit('work_started', '正在处理任务', stage='work',
                             payload={'id': job['id'], 'name': job['name'],
                                      'kind': 'work', 'status': 'running'})
                try:
                    exam.active_unit_id = job['id']
                    current, prepared = reader.read(exam, job, remaining)
                    if prepared is None:
                        self._already_done(job)
                        continue
                    runtime.checkpoint()
                    result = exam.answer_prepared(**prepared)
                    if h.ui:
                        h.ui.record_exam_result(*(result.get(k, 0) for k in ('questions', 'cache_hits', 'llm_calls', 'random_answers', 'submit_ok', 'submit_fail')))
                    if result.get('stop_quizzes'):
                        raise QuizStopped(result['submit_error'], job['name'], reader.retried, remaining)
                    answered_all = result.get('questions', 0) > 0 and result.get('submit_ok', 0) == result.get('questions') and not result.get('submit_fail')
                    if not answered_all:
                        self.result(job, 'blocked', self._quiz_blocked_reason(result))
                        continue
                    ok = Work(current['media'], h.user.headers, current['defaults'], h.course_id).do_finish()
                    self.result(job, 'succeeded' if ok else 'blocked', '测验任务点已确认' if ok else
                                '答案已提交，平台尚未确认任务点完成，请在学习通核对')
                except QuizStopped as exc:
                    self.result(job, 'blocked', exc.info['reason'])
                    raise
                except (AntispiderException, LoginException) as exc:
                    reason, _ = read_failure(exc)
                    detail = f'提交或确认测验时受阻，{reason}。请在学习通核对提交状态'
                    self.result(job, 'blocked', detail)
                    raise QuizStopped(detail, job['name'], reader.retried, remaining) from None
                except Exception as exc:
                    reason, _ = read_failure(exc, fallback='处理异常')
                    self.result(job, 'failed', f'测验处理失败，{reason}')
        # 计数已在每个任务点完成时增量上报（record_course_result 只在收尾
        # 补报会让长课程在几小时内一直显示 0）
        return {**self.stats, 'chapters': len(h.mission_list)}
