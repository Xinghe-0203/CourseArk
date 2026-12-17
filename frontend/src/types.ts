// 前端类型定义：与后端视图一一对应（只列界面真正用到的字段）。
// 桌面壳与前端共用 bridge 相关类型。

export type View = "overview" | "courses" | "tasks" | "accounts" | "bank" | "settings" | "mini";
export type ToastLevel = "info" | "success" | "warning" | "error";
export type AttentionLevel = "error" | "warning" | "info";

// ------------------------------------------------------------
// 账号 / 会话
// ------------------------------------------------------------

export interface SessionInfo {
  revision?: string;
  has_session?: boolean;
  fresh?: boolean;
  cookie_count?: number;
  saved_at?: number;
  display_name?: string;
  fetching?: boolean;
  last_result?: { ok?: boolean; message?: string; at?: number };
}

export interface Account {
  id: string;
  label: string;
  username: string;
  username_masked?: string;
  enabled: boolean;
  course_count: number;
  syncing: boolean;
  sync_progress?: { courses: number; total: number; done: number; cached: number } | null;
  login_started?: boolean;
  login_error?: string;
  login_state?: "ok" | "failed" | "unknown" | string;
  last_login_at?: string | null;
  last_sync_at?: string | null;
  last_sync_status?: string;
  last_sync_error?: string;
  last_error?: string;
  display_name?: string;
  has_password?: boolean;
  session?: SessionInfo;
}

/** 账号文件的健康状况（损坏时列表里会带 storage，界面据此展示恢复入口）。 */
export interface AccountsStorage {
  ok: boolean;
  problem: string;
  file: string;
  backup: string;
  backup_available: boolean;
  backup_accounts: number;
  backup_at: string | null;
}

// ------------------------------------------------------------
// 课程 / 目录
// ------------------------------------------------------------

export interface Course {
  /** 工作台按账号、课程、班级分组的最近终态任务。旧服务没有该字段。 */
  task_history?: Record<string, { id: string; status: string; count: number }>;
  progress_stale?: boolean;
  progress_pending?: boolean;
  synced_at?: number;
  course_id: string;
  class_id: string;
  cpi: string;
  name: string;
  author: string;
  if_open: boolean;
  mission_fn: number;
  mission_all: number;
}

export interface CatalogItem {
  id: string;
  title: string;
  status?: string;
  valid?: boolean;
  time_left?: string;
  start_time?: string;
  end_time?: string;
  limit_time?: number | string;
}

export interface CatalogResponse {
  account_id: string;
  course_id: string;
  class_id: string;
  kind: string;
  items: CatalogItem[];
  fetched_at?: number;
  from_cache?: boolean;
  error?: string;
}

export interface SelectionParams {
  mode: "all" | "selected";
  ids: string[];
}

export interface CoursesResponse {
  items: Course[];
  synced_at?: string | null;
  sync_status?: string;
  sync_progress?: Account["sync_progress"];
  stale?: boolean;
  syncing?: boolean;
}

// ------------------------------------------------------------
// 任务
// ------------------------------------------------------------

export interface ActiveUnit {
  id: string;
  name: string;
  kind: string;
  current?: number | null;
  total?: number | null;
}

export interface Progress {
  percent: number | null;
  completed: number;
  total: number;
  failed: number;
  blocked: number;
  skipped?: number;
  sealed: boolean;
  active: ActiveUnit[];
}

/** 任务点的执行记录（一次开始/结果事件；详情「执行记录」用）。 */
export interface UnitTimelineItem {
  ts: number;
  event: string;
  unit_id: string;
  name: string;
  kind: string;
  status: string;
  detail: string;
  level: string;
  message: string;
}

/** 任务点（单元）明细：状态 + 为什么没完成（丢失时为按状态的默认解释）。 */
export interface UnitItem {
  id: string;
  name: string;
  kind: string;
  kind_label: string;
  status: string;
  status_label: string;
  already_done?: boolean;
  detail: string;
  current?: number | null;
  total?: number | null;
}

/** 未完成项汇总：列表只给数量与一句话摘要，详情再带逐项 items。 */
export interface Issues {
  count: number;
  summary: string;
  items?: UnitItem[];
}

/** 排队中任务的位次与为什么在等。 */
export interface QueueInfo {
  position: number | null;
  reason: "scheduled" | "account_busy" | "slots_full" | "starting";
  label: string;
  not_before: number | null;
}

export interface LiveUnit {
  label: string;
  current: number;
  total: number;
}

export interface TaskLive {
  activity?: string;
  activity_at?: number;
  elapsed_seconds?: number | null;
  unit?: LiveUnit | null;
  eta_seconds?: number | null;
  eta_source?: string | null;
}

export interface AnswerItem {
  key: string;
  index: number;
  total: number;
  media: string;
  question_type: string;
  question: string;
  options?: string[];
  answer: string;
  source: string;
  status: string;
  note?: string;
  ts: number;
  time?: string;
}

export interface AnswersSummary {
  answered: number;
  skipped: number;
  total: number;
  ai: number;
  cache: number;
  random: number;
  failed: number;
  submit_ok: number;
  submit_fail: number;
}

export interface TaskEvent {
  id: number;
  task_id?: string;
  event: string;
  message: string;
  level: string;
  stage: string;
  ts: number;
  timestamp?: string;
  payload: Record<string, unknown>;
  presentation?: { category: string; title: string; detail: string; action: string; visible: boolean };
  narrative?: { title: string; detail: string; kind: string; progress?: number | null };
}

export interface QuizFailure {
  name: string;
  reason: string;
  retried: boolean;
  remaining: number;
}

export interface Task {
  id: string;
  exam_page_url?: string;
  retry_of?: string | null;
  retry_source_available?: boolean;
  retry_reused?: boolean;
  run_id?: string | null;
  account_id: string;
  account_label: string;
  course_id: string;
  class_id: string;
  cpi?: string;
  course_name: string;
  feature: string;
  feature_label: string;
  status: string;
  stage: string;
  pid?: number | null;
  params: Record<string, unknown>;
  stats: Record<string, unknown> & { quiz_failure?: QuizFailure };
  progress: Progress;
  error: string;
  created_at: number;
  started_at: number | null;
  finished_at: number | null;
  /** 从工作单元恢复的未完成任务点数；无计划事件为 null（未知）。 */
  unfinished_units?: number | null;
  /** 仅已结束且有未完成单元的任务非空。 */
  issues?: Issues | null;
  /** 定时开始时间（Unix 秒）；null 表示未设置。 */
  not_before?: number | null;
  /** 创建任务时填写的批次备注。 */
  run_note?: string;
  /** 排队任务的位次与原因；非排队任务为 null。 */
  queue?: QueueInfo | null;
  live?: TaskLive | null;
  // 仅任务详情接口返回：
  events?: TaskEvent[];
  activity_events?: TaskEvent[];
  answers?: AnswerItem[];
  answers_summary?: Partial<AnswersSummary>;
  answers_note?: string;
  units?: UnitItem[];
  unit_timeline?: UnitTimelineItem[];
  resumed_from?: string;
  new_task_id?: string;
}

/** 已结束任务的完整视图（/api/completed、/api/history）。 */
export interface CompletedTask extends Task {
  answers_count?: number;
  duration_seconds?: number | null;
  outcome?: { status: string; reason: string };
  exam?: { title: string; exam_id: string; url: string; already_done?: boolean; detail?: string } | null;
}

export interface TaskQuery {
  status?: string;
  account_id?: string;
  feature?: string;
  course_id?: string;
  run_id?: string;
  q?: string;
  since?: number;
  until?: number;
  /** 后端参数是整数：1 表示同时返回运行中快照 */
  include_live?: number;
  actionable?: boolean;
  limit?: number;
  offset?: number;
}

export interface TaskListResponse {
  total: number;
  items: Task[];
}

export interface RunCreateBody {
  feature: string;
  targets: { account_id: string; course_id: string; class_id?: string; cpi?: string; course_name?: string }[];
  params?: Record<string, unknown>;
  note?: string;
  not_before?: number;
}

export interface RunCreated {
  run_id: string;
  task_ids: string[];
  count: number;
  not_before?: number | null;
  params: Record<string, unknown>;
}

export interface EventsResponse {
  items: TaskEvent[];
  next_after_id: number;
  next_before_id: number;
}

export interface ControlResult {
  accepted: number;
  total: number;
  rejected: number;
  items: { id: string; ok: boolean; status?: string | null; new_task_id?: string | null; retry_reused?: boolean; reason?: string }[];
}

export interface CleanupResult {
  preview: boolean;
  count: number;
  by_status: Record<string, number>;
  skipped_active?: number;
  oldest?: number | null;
  newest?: number | null;
  deleted?: number;
}

// ------------------------------------------------------------
// 工作台 / 总览
// ------------------------------------------------------------

export interface AccountWorkspace {
  account: Account;
  courses: Course[];
  tasks: Task[];
  recent: Task[];
  counts: { active: number; pending: number; paused: number; succeeded: number; failed: number };
}

export interface TodayStats {
  success: number;
  failed: number;
  skipped: number;
  already_done: number;
  questions: number;
  cache_hits: number;
  tiku_hits: number;
  llm_calls: number;
  random_answers: number;
  submit_ok: number;
  submit_fail: number;
  download_ok: number;
  download_fail: number;
}

export interface AttentionItem {
  key: string;
  level: AttentionLevel;
  title: string;
  detail: string;
  action: string;
  route: { name: View; tab?: string; section?: string } | null;
  ids?: string[];
}

/** /api/overview 聚合视图。 */
export interface Overview {
  accounts: {
    total: number;
    enabled: number;
    online: number;
    login_failed: number;
    file_problem?: string;
  };
  tasks: { active: number; paused: number; pending: number; today_total: number };
  today: TodayStats;
  workers: { running: number; limit: number; busy: number; workers: number };
  question_bank: { total: number; hits: number; hit_rate: number; lookups: number };
  queue: Task[];
  recent_events: TaskEvent[];
  attention: AttentionItem[];
}

// ------------------------------------------------------------
// 设置
// ------------------------------------------------------------

export interface Adjustment {
  path: string;
  submitted: unknown;
  applied: unknown;
  reason: string;
}

export interface AppSettings {
  server: { host: string; port: number };
  scheduler: { max_active_workers: number; stop_grace_seconds: number; sync_on_start: boolean };
  defaults: {
    video: { mode: string; max_workers: number; random_progress: boolean };
    answer: { mode: string; no_answer_action: string; submit_delay: number; auto_submit: boolean };
    learn_count: { times: number; dwell: number };
    download: { path: string; scope: string; chapters: string[] };
  };
  llm: { base_url: string; api_key: string; model: string; temperature: number; max_tokens: number; timeout: number };
  question_bank: { enabled: boolean; auto_save: boolean };
  advanced: {
    request_delay: number;
    request_delay_jitter: number;
    max_retries: number;
    retry_delay: number;
    learn_count_dwell: number;
    rotate_ua: boolean;
    log_level: string;
  };
  storage: {
    download_dir: string;
    log_retention_days: number;
    task_retention_days: number;
    backend?: string;
    database?: string;
    table?: string;
    backup?: string;
    host_mode?: string;
  };
  ui: { dismissed_resume_tasks: string[]; completed_page_size: number; desktop_notifications: boolean };
  features?: { key: string; label: string }[];
  source_config?: {
    exists: boolean;
    path: string;
    has_llm_key?: boolean;
    llm_model?: string;
    llm_base_url?: string;
  };
  secrets?: { llm_api_key_configured?: boolean };
  adjustments?: Adjustment[];
}

/** 设置对象的别名（旧模块与单测沿用这个名字） */
export type Settings = AppSettings;

export interface LlmTestResult {
  ok: boolean;
  code: string;
  message: string;
  action: string;
  latency_ms: number;
  model: string;
  reply: string;
  http_status?: number;
}

export interface DiagnosticItem {
  key: string;
  label: string;
  level: "ok" | "info" | "warning" | "error";
  message: string;
  action: string;
}

export interface DiagnosticReport {
  version: string;
  generated_at: string;
  overall: "ok" | "warning" | "error";
  errors: number;
  warnings: number;
  problems: DiagnosticItem[];
  items: DiagnosticItem[];
}

// ------------------------------------------------------------
// 答题缓存
// ------------------------------------------------------------

export interface BankStats {
  total: number;
  hits: number;
  lookups: number;
  hit_rate: number;
  by_type: { type: string; count: number }[];
  by_course: { course_id: string; count: number }[];
  recent_days: number;
  recent_count: number;
  suspicious: number | null;
  latest: { question: string; answer: string; created_at: number }[];
}

export interface BankItem {
  hash: string;
  question_text: string;
  question_type: string;
  answer: string;
  options?: string[] | string;
  course_id?: string;
  created_at?: number;
  hit_count?: number;
  quality?: string[];
}

export interface BankSearchResponse {
  total: number;
  items: BankItem[];
}

export interface BankSourceInfo {
  exists: boolean;
  path: string;
  source_total: number;
  current_total: number;
  error?: string;
}

export interface BankPreview {
  parsed: number;
  new: number;
  duplicate: number;
  errors: string[];
  error_count: number;
  current_total?: number;
}

export interface BankImportResult {
  imported: number;
  updated: number;
  skipped: number;
  errors: string[];
  error_count: number;
  source?: string;
  source_total?: number;
  wal_warning?: string;
}

// ------------------------------------------------------------
// 桌面桥（仅 Electron 存在）
// ------------------------------------------------------------

export interface DesktopWindowPreset {
  title?: string;
  width?: number;
  height?: number;
  minWidth?: number;
  minHeight?: number;
  frame?: boolean;
  alwaysOnTop?: boolean;
  skipTaskbar?: boolean;
}

export interface DesktopVerifyPayload {
  revision: string;
  accountId: string;
  url?: string;
  cookies?: Record<string, unknown>[];
}

export interface DesktopVerifyCaptured {
  revision: string;
  accountId: string;
  url: string;
  cookies: Record<string, unknown>[];
}

export interface CoursearkDesktop {
  openMini: () => Promise<boolean>;
  closeMini: () => Promise<boolean>;
  openWindow: (route: string, preset?: DesktopWindowPreset) => Promise<boolean>;
  closeWindow: (route: string) => Promise<boolean>;
  openVerify: (payload: DesktopVerifyPayload) => Promise<boolean>;
  retainVerify: (accountIds: string[]) => Promise<boolean>;
  onVerifyCaptured: (handler: (data: DesktopVerifyCaptured) => void) => () => void;
}

declare global {
  interface Window {
    coursearkDesktop?: CoursearkDesktop;
  }
}

// ------------------------------------------------------------
// 前端内部使用的轻量视图模型
// ------------------------------------------------------------

export interface CreatePrefill {
  accountId?: string;
  courseId?: string;
  classId?: string;
  feature?: string;
  examUrl?: string;
  sessionRevision?: string;
}

/** SSE 推送的事件记录（/api/events/stream）。 */
export interface ServerEvent {
  id: number;
  task_id: string;
  account_id: string;
  event: string;
  message: string;
  level: string;
  stage: string;
  payload: Record<string, unknown>;
  narrative?: { title: string; detail: string; kind: string; progress?: number | null };
  context?: { account_label?: string; course_name?: string; feature_label?: string };
  ts: number;
  timestamp: string;
}
