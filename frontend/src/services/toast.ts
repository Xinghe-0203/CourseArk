// 提示条（toast）：带严重级别与可选的操作按钮。
// 错误提示不会自动消失前先给足时间（8 秒），其余 4 秒。

import { reactive } from "vue";
import type { ToastLevel } from "../types";

export interface ToastAction {
  label: string;
  run: () => void;
}

export interface ToastItem {
  id: number;
  level: ToastLevel;
  message: string;
  detail: string;
  action: ToastAction | null;
}

export interface ToastOptions {
  detail?: string;
  action?: ToastAction;
  duration?: number;
}

export const toasts = reactive<ToastItem[]>([]);
let nextId = 1;
const timers = new Map<number, ReturnType<typeof setTimeout>>();

export function dismissToast(id: number) {
  const index = toasts.findIndex((item) => item.id === id);
  if (index >= 0) toasts.splice(index, 1);
  const timer = timers.get(id);
  if (timer) clearTimeout(timer);
  timers.delete(id);
}

function push(level: ToastLevel, message: string, options: ToastOptions = {}) {
  // 同样的提示（同级别同文案）不叠成多条：把旧的顶掉，避免连点按钮刷出一串
  const existing = toasts.find((item) => item.level === level && item.message === message);
  if (existing) dismissToast(existing.id);
  const id = nextId++;
  toasts.push({
    id,
    level,
    message,
    detail: options.detail || "",
    action: options.action || null,
  });
  const duration = options.duration ?? (level === "error" ? 8000 : 4000);
  if (duration > 0) {
    timers.set(
      id,
      setTimeout(() => dismissToast(id), duration),
    );
  }
  // 最多同时显示 4 条
  while (toasts.length > 4) dismissToast(toasts[0]!.id);
}

export const toast = {
  info: (message: string, options?: ToastOptions) => push("info", message, options),
  success: (message: string, options?: ToastOptions) => push("success", message, options),
  warning: (message: string, options?: ToastOptions) => push("warning", message, options),
  error: (message: string, options?: ToastOptions) => push("error", message, options),
  dismiss: dismissToast,
};
