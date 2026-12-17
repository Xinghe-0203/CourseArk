import { afterEach, describe, expect, it, vi } from "vitest";
import { api, request } from "./api";
import { courseRows } from "./course";
import { accountTitle, syncText, verifyAndSyncAccount } from "./services/accountSync";
import { overrideError, overrideParams, scheduleError, type TaskOverrides } from "./taskOptions";
import type { Account, AccountWorkspace, Task } from "./types";

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("课程页", () => {
  it("按班级及功能补齐较早结果，执行中任务优先于排队，历史条数按实际显示项扣除", () => {
    const make = (status: string, id: string) =>
      ({ status, id, feature: "course_all", course_id: "1", class_id: "a" }) as Task;
    const common = {
      course_id: "1", cpi: "course", if_open: true, mission_fn: 0, mission_all: 0, author: "", name: "测试",
    };
    const workspace: AccountWorkspace = {
      account: { id: "u", label: "测试", username: "user", course_count: 2, enabled: true, syncing: false },
      counts: { active: 1, pending: 1, paused: 0, succeeded: 3, failed: 1 },
      tasks: [make("pending", "next"), make("running", "now")],
      recent: [make("failed", "recent")],
      courses: [
        { ...common, class_id: "a", task_history: { course_all: { id: "recent", count: 3, status: "failed" } } },
        { ...common, class_id: "b", task_history: { exam: { id: "earlier", count: 1, status: "succeeded" } } },
      ],
    };
    const [a, b] = courseRows(workspace);
    expect(a.entries.find((item) => item.key === "course_all")?.id).toBe("now");
    expect(a.hidden).toBe(4);
    expect(b.entries.find((item) => item.key === "exam")).toMatchObject({ id: "earlier", status: "succeeded" });
    expect(b.entries.find((item) => item.key === "course_all")?.id).toBeUndefined();
    expect(b.hidden).toBe(0);
    workspace.tasks = [];
    delete workspace.courses[0].task_history;
    expect(courseRows(workspace)[0].entries[0].id).toBe("recent");
  });

  it("保留手填备注，默认名显示真实昵称，展示后台同步计数", () => {
    const user = { label: "账号 01", display_name: "星河", syncing: true,
      sync_progress: { courses: 29, done: 1, total: 2, cached: 23 } } as Account;
    expect(accountTitle(user)).toBe("星河");
    expect(accountTitle({ ...user, label: "周末" })).toBe("周末");
    expect(syncText(user)).toContain("1/2");
    expect(syncText(user)).toContain("23");
  });

  it("服务已接管登录后同步时，不重复调用同步接口", async () => {
    vi.spyOn(api.accounts, "session").mockResolvedValue({ started: true, reason: "", auto_sync: true });
    const sync = vi.spyOn(api.accounts, "sync");
    await verifyAndSyncAccount("u");
    expect(sync).not.toHaveBeenCalled();
  });

  it("旧服务必须等验证成功后再同步同一个账号", async () => {
    vi.useFakeTimers();
    vi.spyOn(api.accounts, "session").mockResolvedValue({ started: true, reason: "" });
    vi.spyOn(api.accounts, "sessionStatus")
      .mockResolvedValueOnce({ fetching: true, has_session: true })
      .mockResolvedValueOnce({ fetching: false, has_session: true, last_result: { ok: true } });
    const sync = vi.spyOn(api.accounts, "sync").mockResolvedValue({ started: true, reason: "" });
    const completion = verifyAndSyncAccount("u");
    await vi.advanceTimersByTimeAsync(500);
    expect(sync).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(500);
    await completion;
    expect(sync).toHaveBeenCalledWith("u");
  });

  it("上次的 Cookie 不能掩盖这次登录失败", async () => {
    vi.spyOn(api.accounts, "session").mockResolvedValue({ started: true, reason: "" });
    vi.spyOn(api.accounts, "sessionStatus").mockResolvedValue({
      fetching: false, has_session: true, last_result: { ok: false, message: "登录失败" },
    });
    const sync = vi.spyOn(api.accounts, "sync");
    await expect(verifyAndSyncAccount("u")).rejects.toThrow("登录失败");
    expect(sync).not.toHaveBeenCalled();
  });
});

it("写入后重新读取，旧请求结束不会把新请求的合并记录删除", async () => {
  let finishOld!: (r: Response) => void;
  let finishNew!: (r: Response) => void;
  const fetcher = vi.fn()
    .mockReturnValueOnce(new Promise<Response>((ok) => { finishOld = ok; }))
    .mockResolvedValueOnce(Response.json({ ok: true }))
    .mockReturnValueOnce(new Promise<Response>((ok) => { finishNew = ok; }));
  vi.stubGlobal("fetch", fetcher);
  const before = request("/settings");
  await request("/settings", "PATCH", {});
  const after = request("/settings");
  finishOld(Response.json({ old: true }));
  await before;
  const again = request("/settings");
  expect(fetcher).toHaveBeenCalledTimes(3);
  finishNew(Response.json({ old: false }));
  expect(await Promise.all([after, again])).toEqual([{ old: false }, { old: false }]);
});

describe("创建任务的参数与后端范围一致", () => {
  const options: TaskOverrides = {
    videoMode: "", videoWorkers: "", randomProgress: null,
    answerMode: "", noAnswerAction: "", submitDelay: "", autoSubmit: null,
  };
  it("留空不覆盖默认值，保留零、关闭以及小数等待时间", () => {
    expect(overrideParams(options, true)).toEqual({});
    const values = { ...options, videoWorkers: 0, submitDelay: 0, autoSubmit: false, randomProgress: false };
    expect(overrideParams(values, true)).toEqual({
      video: { max_workers: 0, random_progress: false }, answer: { submit_delay: 0, auto_submit: false },
    });
    expect(overrideParams({ ...values, submitDelay: 0.5 }, false)).toEqual({ answer: { submit_delay: 0.5, auto_submit: false } });
    expect(overrideError({ ...options, videoWorkers: 2.5 }, true)).toContain("整数");
    expect(overrideError({ ...options, submitDelay: 601 }, false)).toContain("600");
  });
  it("定时范围验证", () => {
    expect(scheduleError(125, 120)).toBe("");
    expect(scheduleError(120, 125)).not.toBe("");
    expect(scheduleError(367 * 86400, 120)).toContain("一年");
  });
});
