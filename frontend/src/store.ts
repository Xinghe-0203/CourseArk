// 根状态与动作：连本机服务、刷新、提示、任务控制。
// 页面数据各自取自己需要的接口，并在 state.revision 变化时重新对账；
// 不在一处把所有数据都拉一遍（旧版每轮刷新固定 4 个大请求 + 逐任务详情）。

import { onUnmounted, reactive, watch } from "vue";
import { ApiError, api, describeError } from "./api";
import * as stream from "./services/events";
import { notify, notificationPermission } from "./services/notify";
import { toast } from "./services/toast";
import { router } from "./router";
import { nextDismissedResumeTasks } from "./mission";
import type {
  Account,
  AccountsStorage,
  AppSettings,
  CreatePrefill,
  Overview,
  ServerEvent,
  Task,
  View,
} from "./types";

export const state = reactive({
  /** 本机服务是否可达（HTTP 刷新成功或 SSE 已连上） */
  online: true,
  ready: false,
  accounts: [] as Account[],
  accountsStorage: null as AccountsStorage | null,
  overview: null as Overview | null,
  settings: {} as AppSettings,
  settingsLoaded: false,
  /** 每次全局刷新自增：页面监听它重新取数（含 SSE 触发的合并刷新与 10 秒心跳） */
  revision: 0,
  /** SSE 事件计数（需要逐事件反应的视图用） */
  eventRevision: 0,
  busy: new Set<string>(),
  detailTaskId: "",
  createPrefill: null as CreatePrefill | null,
  /** 桌面验证窗捕获到、等待下一次新建考试任务使用的答题页地址 */
  capturedExamUrl: "",
});

export function isBusy(key: string): boolean {
  return state.busy.has(key);
}

/** 执行一个动作：忙碌标记 + 成功提示 + 失败提示；失败返回 undefined 而不是抛出。 */
export async function act<T>(
  key: string,
  action: () => Promise<T>,
  success?: string | ((result: T) => string),
): Promise<T | undefined> {
  if (state.busy.has(key)) return undefined;
  state.busy.add(key);
  try {
    const result = await action();
    if (success) {
      toast.success(typeof success === "function" ? success(result) : success);
    }
    await refresh();
    return result;
  } catch (error) {
    toast.error(describeError(error));
    await refresh();
    return undefined;
  } finally {
    state.busy.delete(key);
  }
}

let generation = 0;

/** 全局刷新：账号列表 + 总览聚合（轻量），不拉任务列表与工作台。 */
export async function refresh(): Promise<void> {
  const current = ++generation;
  try {
    const [accounts, overview] = await Promise.all([
      api.accounts.list(),
      api.overview("problem").catch(() => null),
    ]);
    if (current !== generation) return;
    state.accounts = accounts.items;
    state.accountsStorage = accounts.storage || null;
    state.overview = overview;
    state.online = true;
    state.revision += 1;
  } catch {
    if (current === generation) state.online = false;
  }
}

export async function loadSettings(force = false): Promise<AppSettings> {
  if (state.settingsLoaded && !force) return state.settings;
  state.settings = await api.settings.get();
  state.settingsLoaded = true;
  return state.settings;
}

/** 保存设置：被自动调整的字段用回执提示出来（后端 adjustments）。 */
export async function saveSettings(
  patch: Record<string, unknown>,
): Promise<{ ok: boolean; error?: ApiError }> {
  try {
    const data = await api.settings.patch(patch);
    state.settings = data;
    state.settingsLoaded = true;
    const adjustments = data.adjustments || [];
    if (adjustments.length) {
      toast.warning(`设置已保存，其中 ${adjustments.length} 项被自动调整`, {
        detail: adjustments.map((item) => item.reason).join("；"),
        duration: 9000,
      });
    } else {
      toast.success("设置已保存");
    }
    return { ok: true };
  } catch (error) {
    const apiError = error instanceof ApiError ? error : new ApiError(describeError(error));
    toast.error(describeError(apiError));
    return { ok: false, error: apiError };
  }
}

/** 把某个任务 id 加入「不再提醒」列表（只影响这个任务）。 */
export async function dismissResumeTask(taskId: string): Promise<void> {
  const next = nextDismissedResumeTasks(state.settings, taskId);
  await act(
    "dismiss-" + taskId,
    async () => {
      await api.settings.patch({ ui: { dismissed_resume_tasks: next } });
      state.settings.ui = { ...(state.settings.ui || {}), dismissed_resume_tasks: next };
    },
    "不再提醒这个未完成任务",
  );
}

// ------------------------------------------------------------
// 任务控制
// ------------------------------------------------------------

export type ControlOperation = "pause" | "resume" | "stop" | "retry" | "delete";

const CONTROL_LABELS: Record<ControlOperation, string> = {
  pause: "暂停",
  resume: "继续",
  stop: "停止",
  retry: "重新执行",
  delete: "删除",
};

/** 单任务控制：成功与失败都提示；返回是否成功。 */
export async function controlTask(
  task: Pick<Task, "id">,
  operation: ControlOperation,
  options: { quiet?: boolean } = {},
): Promise<boolean> {
  const key = `${operation}-${task.id}`;
  if (state.busy.has(key)) return false;
  state.busy.add(key);
  try {
    // 「重新执行 / 已结束任务继续」会新建一个任务：把详情抽屉切到新任务，
    // 否则界面还停在旧任务的「未完成部分」上，看起来像点了没生效。
    // 新任务创建成功后再删掉旧任务：失败原因、未完成项与日志不再留在列表里。
    let created: Task | null = null;
    let cleanupFailed = false;
    let cleanupError = "";
    if (operation === "delete") await api.tasks.remove(task.id);
    else if (operation === "retry") {
      const result = await api.tasks.retry(task.id);
      if (result && result.id && result.id !== task.id) created = result;
    } else if (operation === "resume") {
      const result = await api.tasks.resume(task.id);
      if (result?.new_task_id && result.id !== task.id) created = result;
    } else await api.tasks[operation](task.id);
    if (created) {
      try {
        await api.tasks.remove(task.id);
      } catch (exc) {
        // 旧任务已不存在（404）视为已清理；其它失败只提示，不挡住新任务
        if (!(exc instanceof ApiError && exc.status === 404)) {
          cleanupFailed = true;
          cleanupError = describeError(exc);
        }
      }
    }
    if (operation === "delete" && state.detailTaskId === task.id) closeTaskDetail();
    await refresh();
    if (created) {
      if (!options.quiet) {
        if (cleanupFailed) {
          toast.warning(`${operation === 'retry' ? '已重新执行' : '已继续执行'}，但旧任务记录未能删除`, {
            detail: cleanupError,
            duration: 7000,
          });
        } else {
          toast.success(operation === "retry" ? "已重新执行" : "已继续执行", {
            detail: "原任务的错误记录已删除，已打开新任务的详情",
          });
        }
      }
      openTaskDetail(created.id);
    } else if (!options.quiet) {
      toast.success(`已${CONTROL_LABELS[operation]}`);
    }
    return true;
  } catch (error) {
    toast.error(describeError(error));
    await refresh();
    return false;
  } finally {
    state.busy.delete(key);
  }
}

/** 批量控制：给出一条汇总提示（含被拒绝的数量与首条原因）。 */
export async function bulkControl(
  taskIds: string[],
  operation: "pause" | "resume" | "stop" | "retry",
): Promise<void> {
  if (!taskIds.length) return;
  const key = "bulk-" + operation;
  if (state.busy.has(key)) return;
  state.busy.add(key);
  try {
    const result = await api.tasks.control({ operation, task_ids: taskIds });
    const label = CONTROL_LABELS[operation];
    // 重新执行/已结束任务继续会建新任务；把被替换的旧任务一并删掉
    const replacedIds = result.items
      .filter((item) => item.ok && item.new_task_id && item.new_task_id !== item.id)
      .map((item) => item.id);
    let cleanupFailed = false;
    if (replacedIds.length) {
      try {
        await api.tasks.cleanup({ task_ids: replacedIds });
      } catch {
        cleanupFailed = true;
      }
    }
    if (result.accepted) {
      toast.success(`已对 ${result.accepted} 个任务执行「${label}」`, {
        detail: replacedIds.length ? "原任务的错误记录已删除" : "",
      });
    }
    if (cleanupFailed) {
      toast.warning("新任务已创建，但有旧任务记录未能删除", { duration: 7000 });
    }
    if (result.rejected) {
      const reasons = result.items
        .filter((item) => !item.ok)
        .slice(0, 2)
        .map((item) => `「${item.id.slice(0, 6)}」${item.reason || "未执行"}`);
      toast.warning(`${result.rejected} 个任务没有执行`, {
        detail: reasons.join("；") + (result.rejected > 2 ? " 等" : ""),
        duration: 7000,
      });
    }
    if (!result.accepted && !result.rejected) toast.info("没有符合条件的任务");
    await refresh();
  } catch (error) {
    toast.error(describeError(error));
  } finally {
    state.busy.delete(key);
  }
}

/** 批量删除已结束任务（后端会跳过进行中的任务）。 */
export async function deleteTasks(taskIds: string[]): Promise<number> {
  if (!taskIds.length) return 0;
  try {
    const result = await api.tasks.cleanup({ task_ids: taskIds });
    if (state.detailTaskId && taskIds.includes(state.detailTaskId)) closeTaskDetail();
    await refresh();
    if (result.skipped_active) {
      toast.warning(`已删除 ${result.deleted || 0} 个任务`, {
        detail: `${result.skipped_active} 个任务还在进行中，没有删除`,
      });
    } else {
      toast.success(`已删除 ${result.deleted || 0} 个任务`);
    }
    return result.deleted || 0;
  } catch (error) {
    toast.error(describeError(error));
    return 0;
  }
}

// ------------------------------------------------------------
// 页面导航与任务详情
// ------------------------------------------------------------

export function navigate(view: View, query: Record<string, string> = {}) {
  void router.push({ name: view, query });
}

export function openTaskDetail(id: string) {
  if (id) state.detailTaskId = id;
}

export function closeTaskDetail() {
  state.detailTaskId = "";
}

export function openCreate(prefill: CreatePrefill = {}) {
  state.createPrefill = prefill;
}

export function closeCreate() {
  state.createPrefill = null;
}

// ------------------------------------------------------------
// 事件流 → 刷新 / 通知
// ------------------------------------------------------------

const FINISH_EVENT_LABELS: Record<string, { title: string; level: "success" | "warning" | "error" }> = {
  task_succeeded: { title: "任务完成", level: "success" },
  succeeded: { title: "任务完成", level: "success" },
  task_failed: { title: "任务失败", level: "error" },
  failed: { title: "任务失败", level: "error" },
  login_failed: { title: "登录失败", level: "error" },
  task_stopped: { title: "任务已停止", level: "warning" },
  stopped: { title: "任务已停止", level: "warning" },
  interrupted: { title: "任务被中断", level: "warning" },
};

/** 已经提醒过的任务（一个任务只提醒一次，避免 login_failed + task_failed 重复） */
const announced = new Set<string>();

function notifyFinished(event: ServerEvent) {
  const label = FINISH_EVENT_LABELS[event.event];
  if (!label) return;
  // 连上事件流时服务端会补发历史事件：只对「刚刚发生」的结果提醒，
  // 否则每次打开页面都会把昨晚的失败重新弹一遍
  if (!event.ts || Date.now() / 1000 - event.ts > 120) return;
  const taskId = String(event.task_id || "");
  if (!taskId || announced.has(taskId)) return;
  announced.add(taskId);
  if (announced.size > 500) announced.clear();

  const context = event.context || {};
  const course = String(context.course_name || "");
  const feature = String(context.feature_label || "");
  const headline = [course, feature].filter(Boolean).join(" · ") || "任务";
  const detail = String(event.narrative?.detail || event.narrative?.title || event.message || "");
  const title = `${label.title}：${headline}`;
  const body = detail.slice(0, 180);

  const desktopEnabled = state.settings?.ui?.desktop_notifications !== false;
  if (desktopEnabled) {
    notify(title, body || "点击查看任务详情", {
      tag: taskId,
      onClick: () => openTaskDetail(taskId),
    });
  }
  // 失败类事件在页面里也要提示（系统通知只在页面不可见时发）
  if (label.level === "error" || label.level === "warning") {
    const push = label.level === "error" ? toast.error : toast.warning;
    push(title, {
      detail: body,
      duration: 9000,
      action: { label: "查看详情", run: () => openTaskDetail(taskId) },
    });
  }
}

let refreshTimer: ReturnType<typeof setTimeout> | undefined;

function scheduleRefresh(delay = 500) {
  if (refreshTimer) return;
  refreshTimer = setTimeout(() => {
    refreshTimer = undefined;
    void refresh();
  }, delay);
}

function handleServerEvent(event: ServerEvent) {
  state.eventRevision += 1;
  notifyFinished(event);
  if (event.event === "sync_completed" || event.event === "sync_failed") {
    void refresh();
    return;
  }
  scheduleRefresh();
}

let heartbeat: ReturnType<typeof setInterval> | undefined;
let unsubscribeEvent: (() => void) | undefined;
let unsubscribeConnection: (() => void) | undefined;

function visibility() {
  if (document.hidden) {
    stream.pauseStream();
  } else {
    stream.reconnectStream();
    void refresh();
  }
}

/** 首次挂载：加载设置、订阅事件、启动 10 秒心跳。 */
export async function initialize(): Promise<void> {
  unsubscribeEvent = stream.onServerEvent(handleServerEvent);
  unsubscribeConnection = stream.onConnectionState((online) => {
    state.online = online;
    if (online) void refresh();
  });
  try {
    await loadSettings();
  } catch (error) {
    toast.error("设置读取失败：" + describeError(error));
  }
  await refresh();
  state.ready = true;
  stream.connectStream();
  document.addEventListener("visibilitychange", visibility);
  heartbeat = setInterval(() => {
    if (!document.hidden) void refresh();
  }, 10000);
  // 通知权限不在这里主动申请（浏览器要求用户手势触发），由设置页的按钮申请
  void notificationPermission();
}

export function teardown(): void {
  unsubscribeEvent?.();
  unsubscribeConnection?.();
  stream.disconnectStream();
  document.removeEventListener("visibilitychange", visibility);
  if (heartbeat) clearInterval(heartbeat);
  if (refreshTimer) clearTimeout(refreshTimer);
}

/** 页面数据：挂载时取一次；全局刷新（含 SSE 合并与心跳）后重新对账。 */
export function useLiveRefresh(run: () => void | Promise<void>, intervalMs = 0): void {
  const stop = watch(
    () => state.revision,
    () => {
      void run();
    },
  );
    // 立即执行一次（等待设置/账号就绪后即可取到真实数据）
  void run();
  if (intervalMs > 0) {
    const timer = setInterval(() => {
      if (!document.hidden) void run();
    }, intervalMs);
    onUnmounted(() => clearInterval(timer));
  }
  onUnmounted(stop);
}
