export interface TaskOverrides {
  videoMode: "" | "instant" | "real_time" | "hybrid";
  // Vue 的 .number 在清空输入后返回空字符串，0 则是有效的覆盖值。
  videoWorkers: number | "" | null;
  randomProgress: boolean | null;
  answerMode: "" | "ai" | "manual";
  noAnswerAction: "" | "skip" | "random";
  submitDelay: number | "" | null;
  autoSubmit: boolean | null;
}

export function overrideError(options: TaskOverrides, includeVideo: boolean) {
  const { videoWorkers, submitDelay } = options;
  if (includeVideo && videoWorkers != null && videoWorkers !== "" &&
      (!Number.isInteger(videoWorkers) || videoWorkers < 0 || videoWorkers > 200))
    return "同时播放的视频数必须是 0 到 200 之间的整数";
  if (submitDelay != null && submitDelay !== "" &&
      (!Number.isFinite(submitDelay) || submitDelay < 0 || submitDelay > 600))
    return "提交前等待时间应在 0 到 600 秒之间";
  return "";
}

export function overrideParams(options: TaskOverrides, includeVideo: boolean) {
  const params: Record<string, unknown> = {};
  if (includeVideo) {
    const video: Record<string, unknown> = {};
    if (options.videoMode) video.mode = options.videoMode;
    if (typeof options.videoWorkers === "number") video.max_workers = options.videoWorkers;
    if (options.randomProgress !== null) video.random_progress = options.randomProgress;
    if (Object.keys(video).length) params.video = video;
  }
  const answer: Record<string, unknown> = {};
  if (options.answerMode) answer.mode = options.answerMode;
  if (options.noAnswerAction) answer.no_answer_action = options.noAnswerAction;
  if (typeof options.submitDelay === "number") answer.submit_delay = options.submitDelay;
  if (options.autoSubmit !== null) answer.auto_submit = options.autoSubmit;
  if (Object.keys(answer).length) params.answer = answer;
  return params;
}

export function scheduleError(stamp: number, now = Date.now() / 1000): string {
  if (!Number.isFinite(stamp) || stamp <= now) return "请选择一个将来的时间";
  if (stamp > now + 366 * 86400) return "定时开始时间最多只能设置到一年以内";
  return "";
}
