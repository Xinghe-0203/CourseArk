// 本机服务的请求层：统一错误结构（detail / code / action / field）+ 端点封装。
// 后端的统一错误处理会保证每个失败响应都有可读的 detail；这里把它变成 ApiError。

import type {
  Account,
  AccountsStorage,
  AppSettings,
  BankImportResult,
  BankItem,
  BankPreview,
  BankSearchResponse,
  BankSourceInfo,
  BankStats,
  CatalogResponse,
  CleanupResult,
  CompletedTask,
  ControlResult,
  CoursesResponse,
  DiagnosticReport,
  EventsResponse,
  LlmTestResult,
  Overview,
  RunCreateBody,
  RunCreated,
  SessionInfo,
  Task,
  TaskEvent,
  TaskListResponse,
  TaskQuery,
  AccountWorkspace,
} from "./types";

export class ApiError extends Error {
  status: number;
  code: string;
  action: string;
  field: string;
  errors: { loc: string; msg: string; type: string }[];

  constructor(
    message: string,
    options: {
      status?: number;
      code?: string;
      action?: string;
      field?: string;
      errors?: { loc: string; msg: string; type: string }[];
    } = {},
  ) {
    super(message);
    this.name = "ApiError";
    this.status = options.status ?? 0;
    this.code = options.code ?? "";
    this.action = options.action ?? "";
    this.field = options.field ?? "";
    this.errors = options.errors ?? [];
  }
}

/** 把任意异常转成一句能显示给用户的话（含下一步建议）。 */
export function describeError(error: unknown): string {
  if (error instanceof ApiError) {
    return error.action ? `${error.message}（${error.action}）` : error.message;
  }
  if (error instanceof Error) return error.message;
  return String(error);
}

const inflight = new Map<string, Promise<unknown>>();

export interface RequestOptions {
  /** 毫秒；默认 30 秒（「打开学习通」这类长操作单独放大） */
  timeout?: number;
}

export async function request<T>(
  path: string,
  method = "GET",
  body?: unknown,
  options: RequestOptions = {},
): Promise<T> {
  const execute = async (): Promise<T> => {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), options.timeout ?? 30000);
    try {
      const form = body instanceof FormData;
      const response = await fetch("/api" + path, {
        method,
        signal: controller.signal,
        headers: body === undefined || form ? {} : { "Content-Type": "application/json" },
        body: form ? body : body === undefined ? undefined : JSON.stringify(body),
      });
      const value = (await response.json().catch((error) => {
        if (controller.signal.aborted) throw error;
        throw new ApiError("本机服务返回的数据格式异常，请刷新后核对结果", { status: response.status });
      })) as Record<string, unknown>;
      if (!response.ok) {
        const detail = value.detail;
        const message =
          typeof detail === "string"
            ? detail
            : Array.isArray(detail)
              ? detail
                  .map((item: { loc?: string[]; msg?: string }) =>
                    `${(item.loc || []).slice(1).join(" / ")}：${item.msg || ""}`,
                  )
                  .join("；")
              : "服务暂时不可用，请稍后重试";
        throw new ApiError(message, {
          status: response.status,
          code: String(value.code || ""),
          action: String(value.action || ""),
          field: String(value.field || ""),
          errors: Array.isArray(value.errors)
            ? (value.errors as { loc: string; msg: string; type: string }[])
            : [],
        });
      }
      return value as T;
    } catch (error) {
      if (error instanceof ApiError) throw error;
      const name = error instanceof Error ? error.name : "";
      throw new ApiError(
        name === "AbortError"
          ? "等待服务响应超时，请检查后台服务是否仍在运行"
          : "无法连接本机服务，请确认程序仍在运行",
      );
    } finally {
      clearTimeout(timer);
    }
  };
  // 写入前启动的读取可能还在返回旧快照，写入后的刷新不能复用它。
  if (method !== "GET") return execute().finally(() => inflight.clear());
  const key = path;
  if (inflight.has(key)) return inflight.get(key) as Promise<T>;
  const result = execute().finally(() => {
    if (inflight.get(key) === result) inflight.delete(key);
  });
  inflight.set(key, result);
  return result;
}

function query(params: Record<string, unknown>): string {
  const parts = Object.entries(params)
    .filter(([, value]) => value !== undefined && value !== null && value !== "")
    .map(([key, value]) => `${encodeURIComponent(key)}=${encodeURIComponent(String(value))}`);
  return parts.length ? "?" + parts.join("&") : "";
}

export const api = {
  // ---------------- 系统 ----------------
  overview: (level?: string) => request<Overview>("/overview" + query({ level })),
  diagnostics: () => request<DiagnosticReport>("/system/diagnostics"),
  health: () => request<Record<string, unknown>>("/health"),

  // ---------------- 账号 ----------------
  accounts: {
    list: () => request<{ items: Account[]; storage?: AccountsStorage }>("/accounts"),
    create: (body: { username: string; password: string; label?: string; enabled?: boolean }) =>
      request<Account>("/accounts", "POST", body),
    update: (id: string, body: Partial<{ username: string; password: string; label: string; enabled: boolean }>) =>
      request<Account>(`/accounts/${id}`, "PATCH", body),
    remove: (id: string) => request<{ ok: boolean }>(`/accounts/${id}`, "DELETE"),
    syncOnOpen: () => request<{ started: boolean }>("/accounts/sync-on-open", "POST"),
    sync: (id: string) => request<{ started: boolean; reason: string }>(`/accounts/${id}/sync`, "POST"),
    session: (id: string) => request<{ started: boolean; reason: string; auto_sync?: boolean }>(`/accounts/${id}/session`, "POST"),
    sessionStatus: (id: string) => request<SessionInfo>(`/accounts/${id}/session`),
    dropSession: (id: string) => request<{ ok: boolean }>(`/accounts/${id}/session`, "DELETE"),
    sessionCookies: (id: string) =>
      request<{ items: Record<string, unknown>[]; revision: string }>(`/accounts/${id}/session/cookies`),
    saveSessionCookies: (id: string, items: Record<string, unknown>[], revision: string) =>
      request<{ ok: boolean; count: number; revision: string }>(`/accounts/${id}/session/cookies`, "POST", { items, revision }),
    recover: () => request<AccountsStorage>("/accounts/recover", "POST"),
    openChaoxing: (id: string, url = "") =>
      request<{ opened: boolean; url: string; note: string }>(
        `/accounts/${id}/open-chaoxing`,
        "POST",
        { url },
        { timeout: 65000 },
      ),
    courses: (id: string) => request<CoursesResponse>(`/accounts/${id}/courses`),
    catalog: (id: string, courseId: string, classId: string, kind: "work" | "exam", refresh = false) =>
      request<CatalogResponse>(
        `/accounts/${id}/courses/${courseId}/catalog` + query({ kind, class_id: classId, refresh: refresh ? "true" : "" }),
        "GET",
        undefined,
        { timeout: 190000 },
      ),
    control: (id: string, operation: "pause" | "resume" | "stop") =>
      request<{ accepted: number; changed: number; total: number }>(
        `/accounts/${id}/tasks/${operation}`,
        "POST",
      ),
  },

  // ---------------- 工作台 ----------------
  workspace: () => request<{ items: AccountWorkspace[] }>("/workspace/accounts"),

  // ---------------- 任务 ----------------
  tasks: {
    list: (params: TaskQuery = {}) =>
      request<TaskListResponse>("/tasks" + query(params as Record<string, unknown>)),
    detail: (id: string) => request<Task>(`/tasks/${id}?include_exam_link=true`),
    pause: (id: string) => request<Task>(`/tasks/${id}/pause`, "POST"),
    resume: (id: string) => request<Task>(`/tasks/${id}/resume`, "POST"),
    stop: (id: string) => request<Task>(`/tasks/${id}/stop`, "POST"),
    retry: (id: string) => request<Task>(`/tasks/${id}/retry`, "POST"),
    remove: (id: string) => request<{ ok: boolean; id: string }>(`/tasks/${id}`, "DELETE"),
    schedule: (id: string, notBefore: number | null) =>
      request<Task>(`/tasks/${id}/schedule`, "POST", { not_before: notBefore }),
    control: (body: {
      operation: "pause" | "resume" | "stop" | "retry";
      task_ids?: string[];
      status?: string;
      account_id?: string;
      feature?: string;
      q?: string;
    }) => request<ControlResult>("/tasks/control", "POST", body),
    cleanup: (body: {
      task_ids?: string[];
      status?: string;
      account_id?: string;
      feature?: string;
      q?: string;
      older_than_days?: number;
      keep_latest?: number;
      preview?: boolean;
    }) => request<CleanupResult>("/tasks/cleanup", "POST", body),
    events: (
      id: string,
      params: {
        after_id?: number;
        before_id?: number;
        limit?: number;
        level?: string;
        stage?: string;
        q?: string;
        latest?: boolean;
        since?: number;
        until?: number;
      } = {},
    ) => request<EventsResponse>(`/tasks/${id}/events` + query(params as Record<string, unknown>)),
    logsUrl: (id: string) => `/api/tasks/${id}/logs`,
    eventsExportUrl: (params: { format?: string; task_id?: string } = {}) =>
      "/api/events/export" + query(params as Record<string, unknown>),
  },
  runs: {
    create: (body: RunCreateBody) => request<RunCreated>("/runs", "POST", body),
  },
  completed: (params: {
    feature?: string;
    account_id?: string;
    q?: string;
    status?: string;
    limit?: number;
    offset?: number;
  } = {}) =>
    request<{ total: number; items: CompletedTask[] }>(
      "/completed" + query(params as Record<string, unknown>),
    ),

  // ---------------- 答题缓存 ----------------
  bank: {
    stats: (days = 7) => request<BankStats>("/question-bank/stats" + query({ days })),
    search: (params: { q?: string; question_type?: string; limit?: number; offset?: number }) =>
      request<BankSearchResponse>("/question-bank/search" + query(params as Record<string, unknown>)),
    source: () => request<BankSourceInfo>("/question-bank/source"),
    importSource: (body: { overwrite?: boolean; preview_only?: boolean }) =>
      request<BankPreview | BankImportResult>("/question-bank/import-source", "POST", body, { timeout: 120000 }),
    importDbFile: async (files: File[], options: { overwrite?: boolean; preview_only?: boolean } = {}) => {
      const form = new FormData();
      for (const file of files) form.append("file", file, file.name);
      form.append("overwrite", options.overwrite ? "true" : "false");
      form.append("preview_only", options.preview_only ? "true" : "false");
      return request<BankPreview | BankImportResult>("/question-bank/import-db", "POST", form, { timeout: 120000 });
    },
    importDbPath: (body: { path: string; overwrite?: boolean; preview_only?: boolean }) =>
      request<BankPreview | BankImportResult>("/question-bank/import-db", "POST", body, { timeout: 120000 }),
    importContent: (body: { content: string; format: "json" | "csv"; overwrite?: boolean; preview_only?: boolean }) =>
      request<BankPreview | BankImportResult>("/question-bank/import", "POST", body, { timeout: 120000 }),
    exportUrl: (format: "json" | "csv") => `/api/question-bank/export` + query({ format }),
    remove: (hash: string) =>
      request<{ ok: boolean }>(`/question-bank/${encodeURIComponent(hash)}`, "DELETE"),
    cleanAnomalies: () => request<{ deleted: number }>("/question-bank/anomalies", "DELETE"),
    clear: () => request<{ deleted: number }>("/question-bank", "DELETE"),
    itemList: () => request<BankSearchResponse>("/question-bank/search" + query({ limit: 1 })),
  },

  // ---------------- 设置 ----------------
  settings: {
    get: () => request<AppSettings>("/settings"),
    patch: (patch: Record<string, unknown>) => request<AppSettings>("/settings", "PATCH", patch),
    testLlm: (body: { base_url?: string; api_key?: string; model?: string } = {}) =>
      request<LlmTestResult>("/settings/llm/test", "POST", body, { timeout: 45000 }),
    importSource: (onlyEmpty = true) =>
      request<{ imported: boolean; reason?: string; applied: string[]; count?: number }>(
        "/settings/import-source",
        "POST",
        { only_empty: onlyEmpty },
      ),
    exportUrl: "/api/settings/export",
    importJson: (content: string) => request<AppSettings>("/settings/import", "POST", { content }),
  },

  presets: {
    list: () => request<{ items: { id: string; name: string; params: Record<string, unknown> }[] }>("/presets"),
    create: (body: { id?: string; name: string; params: Record<string, unknown> }) =>
      request<{ id: string; name: string; params: Record<string, unknown> }>("/presets", "POST", body),
    remove: (id: string) => request<{ ok: boolean }>(`/presets/${id}`, "DELETE"),
  },
};

export type { BankItem, TaskEvent };
