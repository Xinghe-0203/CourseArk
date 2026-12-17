<script setup lang="ts">
import { accountTitle } from "../services/accountSync";
import { computed, onUnmounted, ref, watch } from "vue";
import { useRoute } from "vue-router";
import {
  History,
  Pause,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  Square,
  Trash2,
} from "lucide-vue-next";
import { api, describeError } from "../api";
import { bulkControl, deleteTasks, openCreate, state, useLiveRefresh } from "../store";
import { confirm } from "../services/confirm";
import { featureOptions } from "../format";
import Callout from "../components/ui/Callout.vue";
import Pagination from "../components/ui/Pagination.vue";
import TaskTable from "../components/task/TaskTable.vue";
import CleanHistoryDialog from "../components/task/CleanHistoryDialog.vue";
import type { Task, TaskQuery } from "../types";

type Tab = "active" | "issues" | "done" | "all";

const tabs: {
  key: Tab;
  label: string;
  status: string;
  limit: number;
  empty: { title: string; hint: string };
}[] = [
  {
    key: "active",
    label: "进行中",
    status: "pending,starting,logging_in,loading_courses,running,pausing,paused,stopping",
    limit: 200,
    empty: {
      title: "没有进行中的任务",
      hint: "到「课程」页为课程创建任务，或到「需处理」重新执行失败的任务。",
    },
  },
  {
    key: "issues",
    label: "需处理",
    status: "failed,interrupted",
    limit: 100,
    empty: {
      title: "没有需要处理的任务",
      hint: "失败或中断的任务会出现在这里，可直接重新执行（沿用原参数）。",
    },
  },
  {
    key: "done",
    label: "已结束",
    status: "succeeded,failed,stopped,interrupted",
    limit: 50,
    empty: {
      title: "还没有结束的任务",
      hint: "任务结束后可以在这里查看结果、耗时与逐题明细，也可以清理旧记录。",
    },
  },
  {
    key: "all",
    label: "全部",
    status: "",
    limit: 50,
    empty: { title: "还没有任何任务", hint: "创建第一个任务后，所有记录都会出现在这里。" },
  },
];

const route = useRoute();
const tab = ref<Tab>("active");
const accountId = ref("");
const feature = ref("");
const keyword = ref("");
const offset = ref(0);
const total = ref(0);
const items = ref<Task[]>([]);
const selected = ref<string[]>([]);
const loading = ref(false);
const error = ref("");
const cleanupOpen = ref(false);

let searchTimer: ReturnType<typeof setTimeout> | undefined;

function tabDef() {
  return tabs.find((item) => item.key === tab.value) || tabs[0]!;
}

function readTab(): Tab {
  const value = String((route.query.tab as string) || "");
  return (tabs.find((item) => item.key === value)?.key || "active") as Tab;
}

let requestVersion = 0;
onUnmounted(() => {
  requestVersion += 1;
  if (searchTimer) clearTimeout(searchTimer);
});

async function load(): Promise<void> {
  const version = ++requestVersion;
  loading.value = true;
  try {
    const def = tabDef();
    const params: TaskQuery = {
      limit: def.limit,
      status: def.status || undefined,
      account_id: accountId.value || undefined,
      feature: feature.value || undefined,
      q: keyword.value.trim() || undefined,
      include_live: tab.value === "active" ? 1 : undefined,
      actionable: def.key === "issues" || undefined,
      offset: offset.value,
    };
    const data = await api.tasks.list(params);
    if (version !== requestVersion) return;
    if (!data.items.length && offset.value > 0 && data.total <= offset.value) {
      offset.value = Math.max(0, Math.floor((data.total - 1) / def.limit) * def.limit);
      return load();
    }
    items.value = data.items;
    total.value = data.total;
    error.value = "";
    selected.value = selected.value.filter((id) => data.items.some((task) => task.id === id));
  } catch (exc) {
    if (version === requestVersion) error.value = describeError(exc);
  } finally {
    if (version === requestVersion) loading.value = false;
  }
}

useLiveRefresh(load);

watch(
  () => route.query.tab,
  () => {
    const next = readTab();
    if (next !== tab.value) {
      tab.value = next;
      offset.value = 0;
      selected.value = [];
      void load();
    }
  },
  { immediate: true },
);

watch([tab, accountId, feature], () => {
  offset.value = 0;
  selected.value = [];
  void load();
});

function onSearch() {
  if (searchTimer) clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    offset.value = 0;
    void load();
  }, 350);
}

function changePage(next: number) {
  offset.value = next;
  void load();
}

function toggle(id: string) {
  selected.value = selected.value.includes(id)
    ? selected.value.filter((item) => item !== id)
    : [...selected.value, id];
}

function toggleAll(checked: boolean) {
  selected.value = checked ? items.value.map((task) => task.id) : [];
}

const selectedTasks = computed(() => items.value.filter((task) => selected.value.includes(task.id)));
const pauseIds = computed(() =>
  selectedTasks.value
    .filter((task) => ["running", "starting", "logging_in", "loading_courses"].includes(task.status))
    .map((task) => task.id),
);
const resumeIds = computed(() =>
  selectedTasks.value.filter((task) => task.status === "paused").map((task) => task.id),
);
const stopIds = computed(() =>
  selectedTasks.value
    .filter(
      (task) =>
        !["succeeded", "failed", "stopped", "interrupted", "stopping", "paused"].includes(task.status),
    )
    .map((task) => task.id),
);
const retryIds = computed(() =>
  selectedTasks.value
    .filter((task) => ["failed", "interrupted", "stopped"].includes(task.status))
    .map((task) => task.id),
);
const deleteIds = computed(() =>
  selectedTasks.value
    .filter((task) => ["succeeded", "failed", "stopped", "interrupted"].includes(task.status))
    .map((task) => task.id),
);

async function removeSelected() {
  const count = deleteIds.value.length;
  if (!count) return;
  const ok = await confirm({
    title: "删除选中的任务记录",
    message: `将删除 ${count} 条已结束的任务记录及其日志、逐题明细。进行中的任务不会被删除。`,
    confirmText: `删除 ${count} 条`,
    danger: true,
  });
  if (!ok) return;
  const deleted = await deleteTasks(deleteIds.value);
  if (deleted) selected.value = [];
  await load();
}

const accountOptions = computed(() =>
  state.accounts.map((account) => ({
    value: account.id,
    label: accountTitle(account),
  })),
);

const activeCount = computed(() => {
  const tasks = state.overview?.tasks;
  return (tasks?.active || 0) + (tasks?.paused || 0) + (tasks?.pending || 0);
});

function tabCount(key: Tab): number {
  return key === tab.value ? total.value : -1;
}

const hasFilters = computed(() => Boolean(accountId.value || feature.value || keyword.value.trim()));

function clearFilters() {
  accountId.value = "";
  feature.value = "";
  keyword.value = "";
  offset.value = 0;
  void load();
}
</script>

<template>
  <div class="stack" style="gap: 14px">
    <div class="tabs" role="tablist">
      <button
        v-for="item in tabs"
        :key="item.key"
        role="tab"
        :aria-selected="tab === item.key"
        :class="{ on: tab === item.key }"
        @click="tab = item.key"
      >
        {{ item.label }}
        <span v-if="tabCount(item.key) >= 0" class="tab-count">{{ tabCount(item.key) }}</span>
        <span v-else-if="item.key === 'active' && activeCount" class="tab-count">{{ activeCount }}</span>
      </button>
    </div>

    <div class="toolbar">
      <div class="input-search">
        <Search :size="14" />
        <input
          v-model="keyword"
          class="input sm"
          type="search"
          placeholder="搜索课程或账号"
          @input="onSearch"
        />
      </div>
      <select v-model="accountId" class="select" aria-label="按账号筛选">
        <option value="">全部账号</option>
        <option v-for="item in accountOptions" :key="item.value" :value="item.value">{{ item.label }}</option>
      </select>
      <select v-model="feature" class="select" aria-label="按功能筛选">
        <option value="">全部功能</option>
        <option v-for="item in featureOptions" :key="item.key" :value="item.key">{{ item.label }}</option>
      </select>
      <button v-if="hasFilters" class="btn sm ghost" @click="clearFilters">清除筛选</button>
      <div class="row wrap right">
        <span class="small muted">
          {{
            tab === "active"
              ? `进行中/排队 ${total} 个`
              : tab === "issues"
                ? `需处理 ${total} 个`
                : `共 ${total} 条记录`
          }}
        </span>
        <button class="btn sm ghost" :disabled="loading" @click="load">
          <RefreshCw :size="13" :class="{ spin: loading }" />刷新
        </button>
        <button class="btn sm secondary" @click="cleanupOpen = true">
          <History :size="13" />清理历史
        </button>
        <button class="btn sm primary" @click="openCreate()">
          <Plus :size="13" />新建任务
        </button>
      </div>
    </div>

    <!-- 批量操作条 -->
    <div v-if="selected.length" class="bulkbar">
      <span class="small"><b>{{ selected.length }}</b> 个已选</span>
      <button class="btn sm secondary" :disabled="!pauseIds.length" @click="bulkControl(pauseIds, 'pause')">
        <Pause :size="13" />暂停{{ pauseIds.length ? ` ${pauseIds.length}` : "" }}
      </button>
      <button class="btn sm secondary" :disabled="!resumeIds.length" @click="bulkControl(resumeIds, 'resume')">
        <Play :size="13" />继续{{ resumeIds.length ? ` ${resumeIds.length}` : "" }}
      </button>
      <button class="btn sm secondary" :disabled="!stopIds.length" @click="bulkControl(stopIds, 'stop')">
        <Square :size="13" />停止{{ stopIds.length ? ` ${stopIds.length}` : "" }}
      </button>
      <button class="btn sm secondary" :disabled="!retryIds.length" @click="bulkControl(retryIds, 'retry')">
        <RotateCcw :size="13" />重新执行{{ retryIds.length ? ` ${retryIds.length}` : "" }}
      </button>
      <button class="btn sm danger-quiet" :disabled="!deleteIds.length" @click="removeSelected">
        <Trash2 :size="13" />删除{{ deleteIds.length ? ` ${deleteIds.length}` : "" }}
      </button>
      <button class="btn sm ghost right" @click="selected = []">取消选择</button>
    </div>

    <Callout v-if="error" level="error" title="任务读取失败">
      <span>{{ error }}</span>
      <template #actions>
        <button class="btn sm secondary" @click="load">重试</button>
      </template>
    </Callout>

    <div class="card">
      <div v-if="loading && !items.length" class="loading-inline" style="padding: 20px">
        <span class="loading-dot" />正在读取任务…
      </div>
      <TaskTable
        v-else
        :tasks="items"
        selectable
        :selected="selected"
        :empty-title="tabDef().empty.title"
        :empty-hint="tabDef().empty.hint"
        @toggle="toggle"
        @toggle-all="toggleAll"
      />
      <div v-if="total > tabDef().limit" style="padding: 0 12px">
        <Pagination :total="total" :limit="tabDef().limit" :offset="offset" unit="条" @change="changePage" />
      </div>
      <div v-if="loading && items.length" class="row small muted" style="padding: 6px 14px">
        <span class="loading-dot" />正在刷新…
      </div>
    </div>

    <CleanHistoryDialog v-if="cleanupOpen" @close="cleanupOpen = false; load()" />
  </div>
</template>

<style scoped>
.bulkbar {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  border: 1px solid var(--border);
  border-radius: var(--r-md);
  background: var(--overlay);
  backdrop-filter: var(--blur);
  box-shadow: var(--shadow-sm);
  position: sticky;
  top: 0;
  z-index: 5;
  flex-wrap: wrap;
}
</style>
