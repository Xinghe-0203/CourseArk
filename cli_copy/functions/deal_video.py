"""
AutoChaoxingCLI - 视频时长刷取处理器

支持 ThreadPoolExecutor 并发控制（0-200线程）：
- instant 模式：立即完成视频任务点
- real_time 模式：按实际时长刷取视频，定期发送播放进度

反爬虫策略：
- 使用全局 RequestClient 的冷却机制（120-180秒）
- 视频进度报告加入随机偏移（0-30秒），避免多线程同时请求
- 触发反爬虫后自动等待重试
"""

import random
import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import List

from core import runtime
from core.runtime import logger

from core.config import Config
from core.exceptions import (AntispiderException, NetworkException,
                             is_network_error, network_error_message)
from core.request_client import get as doGet, get_client
from functions.deal_course import _clean_name
from media.video import Video, VIDEO_REFERER_VERSION
from media.live import Live

# 反爬虫重试配置
MAX_ANTISPIDER_RETRY = 3

# 视频进度报告间隔（秒）+ 随机偏移
PROGRESS_REPORT_INTERVAL = 60
PROGRESS_REPORT_JITTER = 30

# 平台可能延迟确认已播放的任务点；只做有限次结算确认。
FINAL_CONFIRM_DELAYS = (5, 10, 15)


def _doGet_with_retry(url, headers, video_name, max_retry=MAX_ANTISPIDER_RETRY):
    """带反爬虫重试的 doGet 封装。

    与章节抓取共用同一套判定：连续反爬达到阈值时平台要的是人工验证，
    继续在冷却里重试只会白耗时间（实测一次可空转十几分钟）。
    """
    for attempt in range(max_retry):
        try:
            return doGet(url, headers)
        except AntispiderException as e:
            client = get_client()
            if client.needs_manual_verification:
                logger.error(
                    f"视频'{video_name}'连续 {client.antispider_streak} 次触发反爬，"
                    f"需要人工验证，放弃本次上报")
                raise
            if attempt < max_retry - 1:
                # 读取全局冷却剩余时间
                with client.lock:
                    remaining = client.antispider_until - time.time()  # epoch 秒，跨进程共享
                wait_time = max(remaining + 5, 30)
                logger.warning(f"视频'{video_name}'触发反爬虫(第{attempt+1}次)，等待{wait_time:.0f}秒后重试...")
                runtime.sleep(wait_time)
            else:
                logger.error(f"视频'{video_name}'反爬虫重试{max_retry}次仍失败，放弃")
                raise


class DealVideo:
    """
    视频时长刷取处理器

    支持 ThreadPoolExecutor 并发控制，可配置 0-200 线程。
    """

    DEFAULT_THREAD_TIMEOUT = 3600 * 2  # 2小时

    def __init__(self, user, course, log, ui=None):
        self.user = user
        self.course = course
        self.log = log
        self.ui = ui

    @staticmethod
    def unit_id(video):
        return str(getattr(video, 'work_unit_id', '') or getattr(video, 'jobid', '') or getattr(video, 'objectId', '') or video.name)

    @staticmethod
    def run_video(video: Video, user, log, all_time: int = 0):
        """
        执行视频时长刷取（等时长模式）

        Args:
            video: 视频对象
            user: 用户对象
            log: 日志对象
            all_time: 要刷取的时长（分钟），0表示刷取全部时长
        """
        try:
            video.last_error = ''
            runtime.checkpoint()
            video_status = video.get_status()
            if not video_status:
                # 保留原始错误：DNS/网络中断要说清楚，不能笼统写成「检查网络或平台验证」
                status_error = str(getattr(video, 'status_error', '') or '')
                if is_network_error(status_error):
                    video.last_error = network_error_message(status_error)
                    log.error(f"视频'{video.name}'状态获取失败：{video.last_error}")
                else:
                    video.last_error = '视频状态读取失败，请检查网络或平台验证'
                    log.error(f"视频'{video.name}'状态获取失败")
                return False

            duration = video_status.get('duration')
            dtoken = video_status.get('dtoken')

            if duration is None or dtoken is None:
                video.last_error = '平台视频状态缺少时长或播放令牌，请刷新课程后重试'
                log.error(f"视频'{video.name}'缺少duration或dtoken")
                return False
            try:
                duration = int(float(duration))
            except (TypeError, ValueError):
                video.last_error = '平台返回的视频时长格式无效'
                log.error(f"视频'{video.name}'时长格式无效({duration})")
                return False
            if duration <= 0:
                video.last_error = '平台返回的视频时长无效'
                log.error(f"视频'{video.name}'时长无效({duration})")
                return False

            _headers = {
                'Accept': '*/*',
                'Accept-Encoding': 'gzip, deflate, br',
                'Content-Type': 'application/json',
                'Sec-Fetch-Dest': 'empty',
                'Host': 'mooc1.chaoxing.com',
                'Sec-Fetch-Mode': 'cors',
                'Sec-Fetch-Site': 'same-origin',
                'Referer': f'https://mooc1.chaoxing.com/ananas/modules/video/index.html?v={VIDEO_REFERER_VERSION}'
            }
            _headers.update(user.headers)

            # 断点续传：若服务端/附件已记录播放进度，则从该进度继续，避免从头重刷
            attachment = getattr(video, "attachment", None) or {}
            try:
                initial_play = int(float(attachment.get("playTime") or 0)) // 1000
            except (TypeError, ValueError):
                initial_play = 0
            initial_play = max(0, min(initial_play, duration))
            # 终点时间不等于任务通过。未确认的终点缓存不能作为有效断点，
            # 否则整段真实播放会被跳过，再次结算仍返回 isPassed=false。
            if initial_play >= duration and not Video.is_passed_response(attachment):
                initial_play = 0
            if initial_play > 0:
                log.info(f"视频'{video.name}'检测到已观看{initial_play}秒，将断点续刷")

            # 计算目标刷取秒数
            if all_time > 0:
                target_seconds = min(all_time * 60, duration)
            else:
                target_seconds = duration
            target_seconds = max(target_seconds, initial_play)

            time_all_min = round(duration / 60, 2)

            def _refresh_status():
                """上报被拦截时刷新视频令牌，返回是否刷新成功"""
                nonlocal duration, dtoken
                status = video.get_status()
                if not status or not status.get('dtoken') or status.get('duration') is None:
                    return False
                dtoken = status.get('dtoken')
                try:
                    duration = int(float(status.get('duration')))
                except (TypeError, ValueError):
                    pass
                return True

            def _report(playing_time, play_type):
                """上报播放进度，遇验证码/403时刷新令牌并重试一次"""
                _url = video.get_url(playing_time, duration, dtoken, play_type)
                try:
                    return _doGet_with_retry(_url, _headers, video.name)
                except AntispiderException:
                    if _refresh_status():
                        logger.warning(f"视频'{video.name}'上报被拦截，已刷新令牌后重试")
                        _url = video.get_url(min(playing_time, duration), duration, dtoken, play_type)
                        return _doGet_with_retry(_url, _headers, video.name)
                    raise

            # 发送播放开始请求
            _rsp = _report(initial_play, 3)
            logger.debug(_rsp)

            # 随机偏移避免多视频同时上报
            progress_jitter = (
                random.uniform(0, PROGRESS_REPORT_JITTER)
                if Config.get("video.random_progress", True) else 0
            )
            # 按已等待的有效播放时长递增，暂停与网络请求耗时不用于快进。
            waited_seconds = 0

            # 只上报尚未到终点的整分钟进度，终点统一在循环后发送
            for playing_time in range(initial_play + PROGRESS_REPORT_INTERVAL,
                                      target_seconds, PROGRESS_REPORT_INTERVAL):
                target_elapsed = (playing_time - initial_play) + progress_jitter
                wait_time = target_elapsed - waited_seconds
                if wait_time > 0:
                    runtime.sleep(wait_time)
                waited_seconds = target_elapsed

                log.info(f"'{video.name}' 当前刷取时长{playing_time // 60}分钟, 总时长{time_all_min}分钟")
                runtime.emit("work_progress", "正在播放", stage="video", payload={
                    "id": DealVideo.unit_id(video), "name": video.name,
                    "current": int(playing_time), "total": int(target_seconds),
                    "media": video.name,
                    "playing_time": int(playing_time),
                    "target_seconds": int(target_seconds),
                    "duration": int(duration),
                })
                _rsp = _report(playing_time, 0)
                logger.debug(_rsp)

            target_elapsed = (target_seconds - initial_play) + progress_jitter
            wait_time = target_elapsed - waited_seconds
            if wait_time > 0:
                runtime.sleep(wait_time)

            is_complete = target_seconds >= duration
            play_type = 4 if is_complete else 0
            log.info(f"'{video.name}' 当前刷取时长{round(target_seconds / 60, 2)}分钟, 总时长{time_all_min}分钟")
            _rsp = _report(target_seconds, play_type)
            logger.debug(_rsp)

            if not is_complete:
                return bool(_rsp)
            # 已按实际时长播放，等待服务端落库后再确认；不得伪造通过。
            for delay in FINAL_CONFIRM_DELAYS:
                if Video.is_passed_response(_rsp):
                    return True
                runtime.sleep(delay)
                _rsp = _report(target_seconds, play_type)
                logger.debug(_rsp)
            if Video.is_passed_response(_rsp):
                return True
            try:
                response = _rsp if isinstance(_rsp, dict) else json.loads(_rsp)
            except (TypeError, ValueError):
                response = {}
            if isinstance(response, dict) and any(response.get(k) in (True, 'true') for k in ('videoTimeLimit', 'hasJobLimit')):
                video.last_error = '平台限制了当前视频学习，请在学习通检查课程开放时间和任务限制'
            else:
                video.last_error = '已按实际时长播放，但平台尚未确认视频任务点，请在学习通核对任务状态后重试'
            return False

        except AntispiderException:
            video.last_error = '视频播放被平台验证拦截，请在学习通完成验证后重试'
            log.error(f"视频'{video.name}'因反爬虫验证失败，刷取中断")
            return False
        except Exception as e:
            video.last_error = network_error_message(e) if is_network_error(e) else f'视频播放异常：{e}'
            log.error(f"视频'{video.name}'刷取异常: {e}")
            return False

    @staticmethod
    def run_live(live: Live, user, log):
        """执行直播时长刷取"""
        try:
            live_status = live.get_status()
            if not live_status:
                live.last_error = '直播状态读取失败，请在学习通核对这场直播是否仍在进行'
                log.error(f"直播'{live.name}'状态获取失败")
                return False

            temp = live_status.get("temp")
            data = temp.get("data") if temp else None
            duration = data.get('duration') if data else None

            if duration is None or duration <= 0:
                # 未开播/已结束的直播没有可刷时长，不是程序故障
                live.last_error = '直播尚未开播或已经结束，没有可观看时长'
                live.skipped = True
                log.warning(f"直播'{live.name}'没有可观看时长，跳过")
                return False

            _dis = (duration + 59) // 60
            for i in range(int(_dis)):
                log.info(f"'{live.name}' 当前刷取时长{i + 1}分钟, 总时长{_dis}分钟")
                if not live.do_finish():
                    if not live.last_error:
                        live.last_error = f'第 {i + 1} 分钟观看时长未被平台接受'
                    log.error(f"直播'{live.name}'第{i + 1}分钟上报失败")
                    return False
                runtime.emit("media_progress", f"直播'{live.name}'进度上报", stage="video", payload={
                    "media": live.name,
                    "current": i + 1,
                    "total": int(_dis),
                })
                if i < int(_dis) - 1:
                    runtime.sleep(59)

            return True
        except AntispiderException:
            live.last_error = '直播时长上报被平台验证拦截，请在学习通完成验证后重试'
            log.error(f"直播'{live.name}'因反爬虫验证失败，刷取中断")
            return False
        except Exception as e:
            live.last_error = f'直播处理异常：{e}'
            log.error(f"直播'{live.name}'刷取异常: {e}")
            return False

    def batch_run_videos(self, video_tasks: list[dict], max_workers: int = 5) -> dict:
        """
        批量并发刷取视频（ThreadPoolExecutor）

        Args:
            video_tasks: 视频任务列表，每个元素: {"video": Video, "mode": "instant"|"real_time"}
            max_workers: 最大并发线程数 (0=不限制, 1-200=指定)

        Returns:
            dict: {"success": int, "failed": int, "total": int}
        """
        total = len(video_tasks)
        if total == 0:
            return {"success": 0, "failed": 0, "total": 0}

        # 处理 max_workers=0 的情况（不限制）
        if max_workers <= 0:
            max_workers = min(total, 200)
        max_workers = max(1, min(max_workers, 200))  # 确保在 1-200 范围内

        self.log.info(f"开始并发刷取 {total} 个视频，最大并发数: {max_workers}")
        runtime.emit('work_plan', '视频任务已就绪', stage='video', payload={
            'units': [{'id': self.unit_id(t['video']), 'name': t['video'].name, 'kind': 'video'} for t in video_tasks]})

        success = 0
        failed = 0

        def _process_video(task):
            video = task["video"]
            mode = task.get("mode", "instant")
            runtime.emit('work_started', '开始播放', stage='video', payload={
                'id': self.unit_id(video), 'name': video.name, 'status': 'running'})

            def attempt():
                try:
                    if mode == "real_time":
                        return DealVideo.run_video(video, self.user, self.log)
                    elif mode == "live":
                        return DealVideo.run_live(video, self.user, self.log)
                    else:
                        # 普通回退不计失败，也不生成告警。
                        try:
                            # 同时屏蔽秒刷探测中的底层请求与错误日志。
                            with runtime.contextualize(instant_probe=True):
                                result = video.do_finish()
                        except Exception:
                            result = False
                        if result:
                            return True
                        return DealVideo.run_video(video, self.user, self.log)
                except Exception as e:
                    video.last_error = network_error_message(e) if is_network_error(e) else f'视频处理异常：{e}'
                    return False

            result = attempt()
            # 单次 DNS/TLS 抖动在实机出现过「失败后下一条立即成功」：给网络错误一次
            # 短暂重试，避免把可恢复的瞬间故障直接记成任务点失败。
            if not result and not getattr(video, 'skipped', False) \
                    and is_network_error(getattr(video, 'last_error', '')):
                self.log.warning(f"  [网络] {video.name} 连接失败，5 秒后重试一次")
                runtime.sleep(5)
                video.last_error = ""
                result = attempt()
            return result

        network_failures = 0
        abort_reason = ""
        executor = ThreadPoolExecutor(max_workers=max_workers)
        futures = {executor.submit(_process_video, task): task for task in video_tasks}
        try:
            finished = 0
            for future in as_completed(futures):
                task = futures[future]
                video_name = task["video"].name or "未命名"
                finished += 1
                skipped = False
                try:
                    # as_completed 产出的 future 已经结束，此处不再伪装无效的超时控制
                    result = future.result()
                    if result:
                        success += 1
                        self.log.success(f"  [OK] {video_name}")
                    else:
                        # 用 is True 判断：Mock 对象会凭空长出任何属性，bool() 会误判为跳过
                        skipped = getattr(task['video'], 'skipped', False) is True
                        if not skipped:
                            failed += 1
                except Exception as e:
                    failed += 1
                    network = is_network_error(e)
                    task['video'].last_error = network_error_message(e) if network else f'视频处理异常：{e}'
                    result = False
                reason = getattr(task['video'], 'last_error', '')
                if not isinstance(reason, str) or not reason:
                    reason = '平台尚未确认视频任务点，请在任务详情核对播放结果'
                status = 'succeeded' if result else ('skipped' if skipped else 'failed')
                detail = '播放完成' if result else f'{video_name}：{reason}'
                runtime.emit('work_result', detail,
                             level='info' if status != 'failed' else 'warning', stage='video',
                             payload={'id': self.unit_id(task['video']), 'name': video_name,
                                      'kind': 'video', 'reason': '' if result else reason,
                                      'status': status})
                if self.ui is not None:
                    # 每完成一个视频就计入「任务点」，长课程的总览与详情不必等整门课结束
                    if status == 'succeeded':
                        self.ui.count_success()
                    elif status == 'failed':
                        self.ui.count_failed()
                    else:
                        self.ui.count_skipped()
                runtime.emit("media_progress", "视频批量刷取进度", stage="video", payload={
                    "current": finished,
                    "total": total,
                    "success": success,
                    "failed": failed,
                })
                if status == 'failed' and is_network_error(reason):
                    network_failures += 1
                else:
                    network_failures = 0
                # 串行刷取时网络持续不可用：单次抖动已重试过一次，连续 3 个仍失败
                # 才停止（实测一次 DNS 中断会让剩余视频逐个空等 30 秒并被记失败）。
                if max_workers == 1 and network_failures >= 3:
                    abort_reason = network_error_message(reason)
                    break
        finally:
            for pending in futures:
                pending.cancel()
            executor.shutdown(wait=not abort_reason, cancel_futures=True)

        if abort_reason:
            raise NetworkException(
                f"{abort_reason}（{network_failures} 个视频因网络失败后已停止后续刷取，"
                f"本次成功 {success} 个；恢复网络后重新执行即可，已完成的视频不会重复）")

        return {"success": success, "failed": failed, "total": total}

    def get_videos(self) -> List[Video]:
        """获取课程中的所有视频对象"""
        from functions.deal_course import DealCourse
        from core.chapter_parser import work_id
        _data = self.course.get_progress_data()
        _video_list = []
        seen_object_ids = set()
        for i in _data:
            for j in i.get('list', []):
                if j.get('type') == '视频':
                    _dc = DealCourse(self.user, self.course, self.log)
                    attachments = _dc.deal_chapter({'knowledge_id': j.get("chapterId")})
                    for attach_item in attachments:
                        medias = attach_item.get("attachments") or []
                        defaults = attach_item.get("defaults") or {}
                        for media in medias:
                            media_type = media.get("type")
                            media_property = media.get('property')
                            media_module = media_property.get('module') if media_property else None
                            media_name = _clean_name(
                                media_property.get('name') if media_property else None)
                            object_id = media.get("objectId")
                            key = work_id(media, j.get('chapterId', ''))
                            if (media_type == "video" and media_module != "insertaudio"
                                    and object_id and key not in seen_object_ids and media.get('job') is not None):
                                seen_object_ids.add(key)
                                video = Video(media, self.user.headers, defaults, self.course.course_id, name=media_name)
                                video.work_unit_id = key
                                _video_list.append(video)
        return _video_list


