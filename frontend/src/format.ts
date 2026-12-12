import type { Task } from "./types";

export type Tone = "accent" | "success" | "warning" | "danger" | "info" | "muted";

export const statuses: Record<string, string> = {
  pending: "排队中",
  starting: "准备中",
  logging_in: "登录中",
  loading_courses: "读取课程",
  running: "进行中",
  pausing: "正在暂停",
  paused: "已暂停",
  stopping: "正在停止",
  succeeded: "已完成",
  failed: "失败",
  stopped: "已停止",
  interrupted: "被中断",
};

export const statusTones: Record<string, Tone> = {
  pending: "info",
  starting: "info",
  logging_in: "info",
  loading_courses: "info",
  running: "accent",
  pausing: "warning",
  paused: "warning",
  stopping: "warning",
  succeeded: "success",
  failed: "danger",
  stopped: "muted",
  interrupted: "warning",
};

export const features: Record<string, string> = {
  course_all: "课程任务点",
  independent_homework: "独立作业",
  exam: "独立考试",
};

/** 创建任务时可选的三类功能（与后端 course_all / independent_homework / exam 对应）。 */
export const featureOptions = [
  {
    key: "course_all",
    label: "课程任务点",
    tone: "accent" as Tone,
    description: "视频、章节测验、阅读等任务点，按平台顺序逐个完成",
  },
  {
    key: "independent_homework",
    label: "独立作业",
    tone: "info" as Tone,
    description: "课程目录里的独立作业：AI 作答并提交",
  },
  {
    key: "exam",
    label: "独立考试",
    tone: "warning" as Tone,
    description: "课程目录里的考试，或直接粘贴某场考试的答题页地址",
  },
];

export const categories: Record<string, string> = {
  video: "视频学习",
  audio: "音频学习",
  live: "直播学习",
  exam: "考试与测验",
  work: "作业与测验",
  homework: "独立作业",
  download: "资源下载",
  course: "课程读取",
  finish: "任务结果",
  login: "账号登录",
  sync: "课程同步",
  llm: "AI 服务",
  answer: "答题与提交",
  font: "题目识别",
  media: "视频与资源",
  chapter: "章节解析",
  network: "网络连接",
  antispider: "平台验证",
  bank: "答题缓存",
  worker: "运行服务",
  task: "任务结果",
  general: "其他问题",
  progress: "学习进度",
};

export const active = (t: Task) =>
  ["starting", "logging_in", "loading_courses", "running", "pausing", "stopping"].includes(t.status);

export const terminal = (t: Task) =>
  ["succeeded", "failed", "stopped", "interrupted"].includes(t.status);

export function statusLabel(status: string): string {
  return statuses[status] || status || "未知";
}

export function statusTone(status: string): Tone {
  return statusTones[status] || "muted";
}

export function isTerminalStatus(status: string): boolean {
  return ["succeeded", "failed", "stopped", "interrupted"].includes(status);
}

export function featureLabel(feature: string): string {
  return features[feature] || feature;
}

export function levelTone(level: string): Tone {
  if (level === "error") return "danger";
  if (level === "warning") return "warning";
  if (level === "success") return "success";
  if (level === "debug") return "muted";
  return "muted";
}

export function groupTasks(tasks: Task[]) {
  const groups = new Map<string, { id: string; label: string; tasks: Task[] }>();
  for (const task of tasks) {
    if (!groups.has(task.account_id))
      groups.set(task.account_id, {
        id: task.account_id,
        label: task.account_label || "未命名账号",
        tasks: [],
      });
    groups.get(task.account_id)!.tasks.push(task);
  }
  return [...groups.values()];
}

export function percent(task: Task): number | null {
  return task.progress?.percent ?? null;
}

/** 时间：MM-DD HH:MM（列表紧凑显示）。 */
export function date(ts?: number | null) {
  return ts
    ? new Date(ts * 1000).toLocaleString("zh-CN", {
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
      })
    : "—";
}

/** 时间：YYYY-MM-DD HH:MM:SS（详情、日志用完整形式）。 */
export function dateTime(ts?: number | null) {
  return ts
    ? new Date(ts * 1000).toLocaleString("zh-CN", {
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
      })
    : "—";
}

/** 「多久之前」：3 分钟内说刚刚，1 小时内说分钟，24 小时内说小时，再久显示日期。 */
export function fromNow(ts?: number | null): string {
  if (!ts) return "—";
  const diff = Date.now() / 1000 - ts;
  if (diff < 0) return date(ts);
  if (diff < 180) return "刚刚";
  if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`;
  return date(ts);
}

/** 耗时：1 小时 5 分 / 12 分 30 秒 / 8 秒。 */
export function durationText(seconds?: number | null): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds) || seconds < 0) return "—";
  const total = Math.round(seconds);
  if (total < 60) return `${total} 秒`;
  const minutes = Math.floor(total / 60);
  const secs = total % 60;
  if (minutes < 60) return secs ? `${minutes} 分 ${secs} 秒` : `${minutes} 分钟`;
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  return rest ? `${hours} 小时 ${rest} 分` : `${hours} 小时`;
}

export function chapters(text: string) {
  return [
    ...new Set(
      text
        .split(/[\s,，、;；]+/)
        .map((x) => x.trim())
        .filter(Boolean),
    ),
  ];
}

/** datetime-local 输入框用的本地时间字符串（秒级时间戳 → "2026-01-31T20:30"）。 */
export function toLocalInput(ts?: number | null): string {
  if (!ts) return "";
  const dateObj = new Date(ts * 1000);
  const pad = (value: number) => String(value).padStart(2, "0");
  return `${dateObj.getFullYear()}-${pad(dateObj.getMonth() + 1)}-${pad(dateObj.getDate())}T${pad(
    dateObj.getHours(),
  )}:${pad(dateObj.getMinutes())}`;
}

/** datetime-local 字符串 → 秒级时间戳；无效返回 0。 */
export function fromLocalInput(value: string): number {
  if (!value) return 0;
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? 0 : Math.floor(parsed.getTime() / 1000);
}

/** 账号登录状态：ok / failed / unknown → 文案、语义色与简短原因。 */
export interface LoginState {
  key: "ok" | "failed" | "unknown";
  text: string;
  tone: Tone;
  reason: string;
}
export function loginState(account: {
  login_state?: string | null;
  last_error?: string | null;
  last_login_at?: string | null;
}): LoginState {
  const key =
    account.login_state === "ok" ? "ok" : account.login_state === "failed" ? "failed" : "unknown";
  const text = key === "ok" ? "已验证" : key === "failed" ? "登录失败" : "待验证";
  const raw = String(account.last_error || "").replace(/\s+/g, " ").trim();
  const reason = raw.length > 60 ? raw.slice(0, 58) + "…" : raw;
  return { key, text, tone: key === "ok" ? "success" : key === "failed" ? "danger" : "muted", reason };
}

/** 任务状态的一句话解释（列表里「状态」列的第二行）。 */
export function statusHint(task: Pick<Task, "status">): string {
  // 状态胶囊已经说明了状态本身，这里只补充「接下来会怎样 / 能做什么」，
  // 其余情况留空；排队位次、定时与进度都在「进度」列。
  if (task.status === "paused") return "不会自动继续";
  if (task.status === "failed" || task.status === "interrupted") return "可重新执行";
  return "";
}

/**
 * 时间戳统一显示。
 * - 数字：Unix 秒（任务、事件时间）
 * - 字符串：后端账号状态用的是本地时间串 "2026-12-12T10:00:00"
 */
export function shortStamp(value?: number | string | null): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "number") return date(value);
  const text = String(value);
  return text.includes("T") ? text.replace("T", " ").slice(0, 16) : text;
}
