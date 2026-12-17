import { effectScope, nextTick, reactive } from "vue";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "./api";
import type { Task } from "./types";
import { useTaskDetail } from "./useTaskDetail";

function deferred() {
  let resolve!: (value: Task) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<Task>((ok, fail) => { resolve = ok; reject = fail; });
  return { promise, resolve, reject };
}

const task = (id: string) => ({ id } as Task);
const store = () => reactive({ detailTaskId: "a", eventRevision: 0, revision: 0 });

afterEach(() => vi.useRealTimers());

describe("任务详情请求", () => {
  it("切换任务后忽略旧错误和旧数据，包括短时间内重新打开同一任务", async () => {
    const state = store();
    const first = deferred(), second = deferred(), third = deferred();
    const read = vi.fn().mockReturnValueOnce(first.promise)
      .mockReturnValueOnce(second.promise).mockReturnValueOnce(third.promise);
    const scope = effectScope();
    const detail = scope.run(() => useTaskDetail(state, read))!;
    state.detailTaskId = "b";
    state.detailTaskId = "a";
    first.resolve(task("a"));
    second.reject(new Error("旧错误"));
    await nextTick();
    expect(detail.error.value).toBe("");
    expect(detail.current.value).toBeNull();
    expect(detail.loading.value).toBe(true);
    third.resolve(task("a"));
    await nextTick();
    expect(detail.current.value?.id).toBe("a");
    expect(detail.loading.value).toBe(false);
    scope.stop();
  });

  it("慢请求期间的多次更新只补读一次，关闭抽屉后停止刷新", async () => {
    vi.useFakeTimers();
    const state = store(), slow = deferred();
    const read = vi.fn().mockReturnValueOnce(slow.promise).mockResolvedValue(task("a"));
    const scope = effectScope();
    const detail = scope.run(() => useTaskDetail(state, read))!;
    for (let i = 0; i < 5; i++) {
      state.eventRevision++;
      state.revision++;
      await vi.advanceTimersByTimeAsync(600);
    }
    expect(read).toHaveBeenCalledTimes(1);
    slow.resolve(task("a"));
    await vi.advanceTimersByTimeAsync(501);
    expect(read).toHaveBeenCalledTimes(2);
    expect(detail.current.value?.id).toBe("a");
    state.eventRevision++;
    await nextTick();
    scope.stop();
    await vi.advanceTimersByTimeAsync(1000);
    expect(read).toHaveBeenCalledTimes(2);
  });

  it("拒绝错配的任务，临时故障保留上次结果，已删除任务立即清空", async () => {
    const state = store();
    const read = vi.fn().mockResolvedValueOnce(task("different")).mockResolvedValueOnce(task("a"))
      .mockRejectedValueOnce(new Error("连接中断")).mockRejectedValueOnce(new ApiError("已清理", { status: 404 }));
    const scope = effectScope();
    const detail = scope.run(() => useTaskDetail(state, read))!;
    await nextTick();
    expect(detail.current.value).toBeNull();
    expect(detail.error.value).toContain("不一致");
    await detail.load();
    expect(detail.error.value).toBe("");
    await detail.load();
    expect(detail.error.value).toBe("连接中断");
    expect(detail.current.value?.id).toBe("a");
    await detail.load();
    expect(detail.error.value).toBe("已清理");
    expect(detail.current.value).toBeNull();
    scope.stop();
  });
});
