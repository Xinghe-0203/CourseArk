// 设置表单的单一来源：分组、字段、类型与范围。
// 界面只按这里的定义渲染；校验与钳制由后端负责（并返回 adjustments 回执）。

import type { Component } from "vue";
import {
  Bot,
  BookOpen,
  CalendarClock,
  HardDrive,
  Monitor,
  Save,
  Stethoscope,
} from "lucide-vue-next";

export interface SelectOption {
  value: string | number;
  label: string;
}

export interface FieldDef {
  path: string;
  label: string;
  hint?: string;
  type: "number" | "text" | "password" | "select" | "switch" | "range";
  min?: number;
  max?: number;
  step?: number;
  unit?: string;
  options?: SelectOption[];
  placeholder?: string;
}

export type ExtraKind = "llm-test" | "notifications" | "backup" | "diagnostics" | "theme" | "storage-info";

export interface SectionDef {
  key: string;
  title: string;
  subtitle: string;
  icon: Component;
  fields: FieldDef[];
  extras?: ExtraKind[];
}

export const sections: SectionDef[] = [
  {
    key: "ai",
    title: "AI 服务",
    subtitle: "作答用的 OpenAI 兼容接口；密钥只保存在本机",
    icon: Bot,
    fields: [
      {
        path: "llm.base_url",
        label: "接口地址",
        type: "text",
        placeholder: "https://api.deepseek.com/v1",
        hint: "以 http:// 或 https:// 开头，通常以 /v1 结尾；按服务商文档填写。",
      },
      {
        path: "llm.api_key",
        label: "API Key",
        type: "password",
        placeholder: "sk-...",
        hint: "只保存在本机；留空表示不修改已保存的密钥。",
      },
      { path: "llm.model", label: "模型名称", type: "text", placeholder: "deepseek-chat" },
      {
        path: "llm.temperature",
        label: "回答随机程度",
        type: "range",
        min: 0,
        max: 2,
        step: 0.1,
        hint: "越低越稳定；答题建议 0–0.3。",
      },
      {
        path: "llm.max_tokens",
        label: "最大输出长度",
        type: "number",
        min: 0,
        max: 200000,
        unit: "tokens",
        hint: "0 表示不限制（由模型决定）；一般 4096 足够。",
      },
      {
        path: "llm.timeout",
        label: "响应等待时间",
        type: "number",
        min: 5,
        max: 1800,
        unit: "秒",
      },
    ],
    extras: ["llm-test"],
  },
  {
    key: "learning",
    title: "学习方式",
    subtitle: "视频、答题、学习次数与答题缓存的默认值",
    icon: BookOpen,
    fields: [
      {
        path: "defaults.video.mode",
        label: "视频播放方式",
        type: "select",
        options: [
          { value: "hybrid", label: "先快速、失败再按真实时长" },
          { value: "instant", label: "快速完成（只做任务点确认）" },
          { value: "real_time", label: "按真实时长播放" },
        ],
        hint: "快速完成失败时 hybrid 会自动转真实播放；任务里也可以单独覆盖。",
      },
      {
        path: "defaults.video.max_workers",
        label: "同时播放的视频数",
        type: "number",
        min: 0,
        max: 200,
        unit: "个",
        hint: "0 表示不限制；太多并发容易触发平台限流。",
      },
      { path: "defaults.video.random_progress", label: "进度随机推进", type: "switch" },
      {
        path: "defaults.answer.mode",
        label: "答题方式",
        type: "select",
        options: [
          { value: "ai", label: "AI 作答（缓存优先）" },
          { value: "manual", label: "手动（只提交已有缓存）" },
        ],
        hint: "手动模式下，没有缓存答案的题会跳过，不会调用 AI。",
      },
      {
        path: "defaults.answer.no_answer_action",
        label: "没有可靠答案时",
        type: "select",
        options: [
          { value: "skip", label: "跳过" },
          { value: "random", label: "随机选择一个" },
        ],
      },
      {
        path: "defaults.answer.submit_delay",
        label: "提交前等待",
        type: "number",
        min: 0,
        max: 600,
        unit: "秒",
      },
      { path: "defaults.answer.auto_submit", label: "自动提交答案", type: "switch" },
      {
        path: "defaults.learn_count.times",
        label: "学习访问次数",
        type: "number",
        min: 1,
        max: 9999,
        unit: "次",
      },
      {
        path: "defaults.learn_count.dwell",
        label: "每次停留时间",
        type: "number",
        min: 0,
        max: 3600,
        unit: "秒",
      },
      {
        path: "question_bank.enabled",
        label: "启用答题缓存",
        type: "switch",
        hint: "开启后，做过的题会优先复用本机答案，减少 AI 调用。",
      },
      { path: "question_bank.auto_save", label: "自动保存已验证的答案", type: "switch" },
    ],
  },
  {
    key: "scheduler",
    title: "调度与运行",
    subtitle: "同时执行的任务数、请求节奏与日志级别",
    icon: CalendarClock,
    fields: [
      {
        path: "scheduler.max_active_workers",
        label: "同时执行的任务数",
        type: "number",
        min: 1,
        max: 20,
        unit: "个",
        hint: "同一账号同一时间只执行一个任务；不同账号可以并行。太多并发容易触发平台限流。",
      },
      {
        path: "scheduler.stop_grace_seconds",
        label: "停止任务的等待时间",
        type: "number",
        min: 3,
        max: 300,
        unit: "秒",
        hint: "超过这个时间后台进程还没退出才会被强制结束。",
      },
      { path: "scheduler.sync_on_start", label: "启动时自动同步课程", type: "switch" },
      {
        path: "advanced.request_delay",
        label: "请求间隔",
        type: "number",
        min: 0,
        max: 60,
        step: 0.1,
        unit: "秒",
        hint: "两次请求之间的基础间隔；平台限流频繁时调大。",
      },
      {
        path: "advanced.request_delay_jitter",
        label: "随机间隔",
        type: "number",
        min: 0,
        max: 60,
        step: 0.1,
        unit: "秒",
      },
      { path: "advanced.max_retries", label: "失败重试次数", type: "number", min: 0, max: 10 },
      { path: "advanced.retry_delay", label: "重试间隔", type: "number", min: 0, max: 300, unit: "秒" },
      { path: "advanced.rotate_ua", label: "轮换浏览器标识", type: "switch" },
      {
        path: "advanced.log_level",
        label: "诊断记录级别",
        type: "select",
        options: [
          { value: "DEBUG", label: "DEBUG（排查问题用，文件最大）" },
          { value: "INFO", label: "INFO（默认）" },
          { value: "WARNING", label: "WARNING" },
          { value: "ERROR", label: "ERROR（只记错误）" },
        ],
      },
    ],
  },
  {
    key: "storage",
    title: "存储位置",
    subtitle: "资源下载目录与日志、历史记录的保留期",
    icon: HardDrive,
    fields: [
      {
        path: "defaults.download.path",
        label: "课程资源保存目录",
        type: "text",
        placeholder: "data/downloads",
        hint: "相对路径相对数据目录（如 data/downloads）；也可以填绝对路径。",
      },
      {
        path: "storage.log_retention_days",
        label: "日志保留天数",
        type: "number",
        min: 1,
        max: 3650,
        unit: "天",
      },
      {
        path: "storage.task_retention_days",
        label: "已结束任务保留天数",
        type: "number",
        min: 0,
        max: 3650,
        unit: "天",
        hint: "0 表示不自动清理；也可以到「任务」页手动清理历史。",
      },
    ],
    extras: ["storage-info"],
  },
  {
    key: "ui",
    title: "界面与通知",
    subtitle: "列表长度、系统通知与主题",
    icon: Monitor,
    fields: [
      {
        path: "ui.completed_page_size",
        label: "「已结束」每页条数",
        type: "number",
        min: 10,
        max: 100,
        unit: "条",
      },
      {
        path: "ui.desktop_notifications",
        label: "任务结束时发送系统通知",
        type: "switch",
        hint: "只在页面不在前台时提醒；需要浏览器/系统允许通知。",
      },
    ],
    extras: ["notifications", "theme"],
  },
  {
    key: "backup",
    title: "备份与迁移",
    subtitle: "导出/导入设置；从源 CLI 只读导入配置",
    icon: Save,
    fields: [],
    extras: ["backup"],
  },
  {
    key: "diagnostics",
    title: "环境自检",
    subtitle: "运行环境、AI、账号、平台风控与存储的逐项检查",
    icon: Stethoscope,
    fields: [],
    extras: ["diagnostics"],
  },
];

export function getPath(obj: unknown, path: string): unknown {
  let value: unknown = obj;
  for (const key of path.split(".")) {
    if (value === null || typeof value !== "object") return undefined;
    value = (value as Record<string, unknown>)[key];
  }
  return value;
}

export function setPath(target: Record<string, unknown>, path: string, value: unknown): void {
  const keys = path.split(".");
  let current: Record<string, unknown> = target;
  for (const key of keys.slice(0, -1)) {
    const next = current[key];
    if (next === null || typeof next !== "object" || Array.isArray(next)) {
      current[key] = {};
    }
    current = current[key] as Record<string, unknown>;
  }
  current[keys[keys.length - 1]!] = value;
}

export function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}
