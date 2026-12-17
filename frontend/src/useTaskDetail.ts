import { computed, onScopeDispose, shallowRef, ref, watch } from "vue";
import { api, ApiError, describeError } from "./api";
import type { Task } from "./types";

interface DetailState {
  detailTaskId: string;
  revision: number;
  eventRevision: number;
}

/** 抽屉只接收当前任务的响应。请求期间到达的一批事件合并为一次后续刷新。 */
export function useTaskDetail(state: DetailState, read = api.tasks.detail) {
  const current = shallowRef<Task | null>(null);
  const error = ref("");
  const reading = ref(false);
  const loading = computed(() => reading.value && !current.value);
  const refreshing = computed(() => reading.value && !!current.value);
  let generation = 0;
  let dirty = false;
  let timer: ReturnType<typeof setTimeout> | undefined;

  function cancel() {
    generation++;
    clearTimeout(timer);
    timer = undefined;
    dirty = false;
    reading.value = false;
  }

  function schedule() {
    if (!state.detailTaskId || timer !== undefined) return;
    if (reading.value) {
      dirty = true;
      return;
    }
    timer = setTimeout(load, 500);
  }

  async function load() {
    const id = state.detailTaskId;
    if (!id || reading.value) return;
    clearTimeout(timer);
    timer = undefined;
    const request = generation;
    const active = () => request === generation && id === state.detailTaskId;
    reading.value = true;
    try {
      const result = await read(id);
      if (!active()) return;
      if (result.id !== id) throw new Error("详情与所选任务不一致，请重新读取");
      current.value = result;
      error.value = "";
    } catch (exc) {
      if (!active()) return;
      if (exc instanceof ApiError && exc.status === 404) current.value = null;
      error.value = describeError(exc);
    } finally {
      if (active()) {
        reading.value = false;
        if (dirty) {
          dirty = false;
          schedule();
        }
      }
    }
  }

  watch(() => state.detailTaskId, () => {
    cancel();
    current.value = null;
    error.value = "";
    void load();
  }, { immediate: true, flush: "sync" });
  watch([() => state.eventRevision, () => state.revision], schedule);
  onScopeDispose(cancel);

  return { current, loading, refreshing, error, load };
}
