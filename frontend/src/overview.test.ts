import { describe, it, expect } from "vitest";
import { summarizeWork, overviewCounts, engineTotals, attentionCounts, metricPercent } from "./overview";
import type { AccountWorkspace, Overview, Task } from "./types";

describe("summarizeWork", () => {
  it("汇总 stats.work 的四项计数，缺失与脏值按 0 处理", () => {
    expect(
      summarizeWork({ stats: { work: { completed: 3, total: 8, failed: 1 } } }),
    ).toEqual({ completed: 3, total: 8, failed: 1, blocked: 0 });
    expect(summarizeWork({ stats: {} })).toEqual({
      completed: 0,
      total: 0,
      failed: 0,
      blocked: 0,
    });
    expect(summarizeWork({ stats: { work: { completed: "x" } } }).completed).toBe(
      0,
    );
  });
});

describe("overviewCounts", () => {
  const workspaces = [
    { account: { id: "a" }, courses: [{ course_id: "1" }, { course_id: "2" }] },
    { account: { id: "b" }, courses: [{ course_id: "3" }] },
  ] as unknown as AccountWorkspace[];
  it("有 overview 时用真值账号数，课程数沿用工作台缓存", () => {
    const overview = { accounts: { total: 6 } } as Overview;
    expect(overviewCounts(overview, workspaces)).toEqual({
      accounts: 6,
      courses: 3,
    });
  });
  it("overview 缺席时回退本地工作台", () => {
    expect(overviewCounts(null, workspaces)).toEqual({
      accounts: 2,
      courses: 3,
    });
  });
});

describe("engineTotals", () => {
  const tasks = [
    { status: "running" },
    { status: "starting" },
    { status: "paused" },
    { status: "pending" },
    { status: "succeeded" },
  ] as Task[];
  it("有 overview 时直接用后端口径", () => {
    const overview = {
      tasks: { active: 2, paused: 1, pending: 1 },
    } as Overview;
    expect(engineTotals(overview, tasks)).toEqual({
      running: 2,
      paused: 1,
      pending: 1,
    });
  });
  it("overview 缺席时回退本地任务统计", () => {
    expect(engineTotals(null, tasks)).toEqual({
      running: 2,
      paused: 1,
      pending: 1,
    });
  });
});

describe("attentionCounts", () => {
  it("分级统计「需要处理」的条目", () => {
    const overview = {
      attention: [
        { key: "a", level: "error", title: "x", detail: "", action: "", route: null },
        { key: "b", level: "warning", title: "y", detail: "", action: "", route: null },
        { key: "c", level: "warning", title: "z", detail: "", action: "", route: null },
      ],
    } as unknown as Overview;
    expect(attentionCounts(overview)).toEqual({ total: 3, errors: 1, warnings: 2 });
    expect(attentionCounts(null)).toEqual({ total: 0, errors: 0, warnings: 0 });
  });
});

describe("metricPercent", () => {
  it("无样本不显示虚假的 0% 或成功率", () => {
    expect(metricPercent(0, 0)).toBeNull();
    expect(metricPercent(NaN, 1)).toBeNull();
    expect(metricPercent(0, 5)).toBe(0);
  });
  it("保留绘图精度，限制超出范围的数值", () => {
    expect(metricPercent(1, 3)).toBeCloseTo(33.333);
    expect(metricPercent(0.853, 1)).toBeCloseTo(85.3);
    expect(metricPercent(12, 8)).toBe(100);
    expect(metricPercent(-1, 8)).toBe(0);
  });
});
