import type { AccountWorkspace, Overview, Task } from "./types";

/** 汇总单个任务的 work 单元计数。
 *  后端视图的 stats.work 可能只带 units 与 sealed（不带汇总），这里以单元状态现算，
 *  旧字段存在时优先。 */
export function summarizeWork(task: Pick<Task, "stats">) {
  const work = (task.stats?.work ?? {}) as {
    completed?: number;
    total?: number;
    failed?: number;
    blocked?: number;
    units?: Record<string, { status?: string } | undefined>;
  };
  const units = work.units && typeof work.units === "object" ? Object.values(work.units) : [];
  const counted = (status: string) => units.filter((unit) => unit?.status === status).length;
  const derived = {
    completed: counted("succeeded"),
    total: units.length,
    failed: counted("failed"),
    blocked: counted("blocked"),
  };
  return {
    completed: Number(work.completed) || derived.completed,
    total: Number(work.total) || derived.total,
    failed: Number(work.failed) || derived.failed,
    blocked: Number(work.blocked) || derived.blocked,
  };
}

/** /api/overview 的账号与课程数（课程数沿用工作台缓存）。 */
export function overviewCounts(overview: Overview | null, fallbackWorkspaces: AccountWorkspace[]) {
  if (overview)
    return {
      accounts: overview.accounts?.total ?? fallbackWorkspaces.length,
      courses: fallbackWorkspaces.reduce((sum, p) => sum + p.courses.length, 0),
    };
  return {
    accounts: fallbackWorkspaces.length,
    courses: fallbackWorkspaces.reduce((sum, p) => sum + p.courses.length, 0),
  };
}

/** 顶栏与侧栏心跳共用的运行口径，overview 缺席时回退本地任务列表。 */
export function engineTotals(overview: Overview | null, tasks: Task[]) {
  if (overview)
    return {
      running: overview.tasks?.active ?? 0,
      paused: overview.tasks?.paused ?? 0,
      pending: overview.tasks?.pending ?? 0,
    };
  const running = tasks.filter((t) => ["starting", "logging_in", "loading_courses", "running"].includes(t.status)).length;
  const paused = tasks.filter((t) => t.status === "paused").length;
  const pending = tasks.filter((t) => t.status === "pending").length;
  return { running, paused, pending };
}

/** 「需要处理」的分级计数（侧栏徽标与总览标题用）。 */
export function attentionCounts(overview: Overview | null) {
  const items = overview?.attention || [];
  return {
    total: items.length,
    errors: items.filter((item) => item.level === "error").length,
    warnings: items.filter((item) => item.level === "warning").length,
  };
}

/** 图表用 0–100 表示占比。分母为零代表暂无样本，和有效的 0% 区分。 */
export function metricPercent(part: number, total: number): number | null {
  if (!Number.isFinite(part) || !Number.isFinite(total) || total <= 0) return null;
  return Math.max(0, Math.min(100, (part / total) * 100));
}
