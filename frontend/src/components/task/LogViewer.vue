<script setup lang="ts">
import { onUnmounted, ref, watch } from "vue";
import { Download, Loader, RefreshCw, Search } from "lucide-vue-next";
import { api, describeError } from "../../api";
import { appendEventPage } from "../../live";
import { state } from "../../store";
import { levelTone } from "../../format";
import { toast } from "../../services/toast";
import EmptyState from "../ui/EmptyState.vue";
import StatusPill from "../ui/StatusPill.vue";
import type { TaskEvent } from "../../types";

const props = defineProps<{ taskId: string }>();

const events = ref<TaskEvent[]>([]);
const level = ref("all");
const stage = ref("all");
const keyword = ref("");
const loading = ref(false);
const beforeId = ref(0);
const readingHistory = ref(false);
const error = ref("");
const expanded = ref<Record<number, boolean>>({});

let requestId = 0;
let searchTimer: ReturnType<typeof setTimeout> | undefined;
let liveTimer: ReturnType<typeof setTimeout> | undefined;

const stages = [
  { value: "all", label: "全部阶段" },
  { value: "login", label: "登录" },
  { value: "course", label: "课程" },
  { value: "chapter", label: "章节" },
  { value: "video", label: "视频" },
  { value: "exam", label: "答题" },
  { value: "homework", label: "作业" },
  { value: "progress", label: "学习访问" },
  { value: "download", label: "下载" },
  { value: "log", label: "运行日志" },
  { value: "control", label: "控制" },
  { value: "finish", label: "收尾" },
];

function clock(event: TaskEvent): string {
  const stamp = event.ts ? new Date(event.ts * 1000) : null;
  return stamp
    ? stamp.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", second: "2-digit" })
    : "";
}

function title(event: TaskEvent): string {
  return String(event.narrative?.title || event.message || event.event);
}

function detailLine(event: TaskEvent): string {
  const detail = String(event.narrative?.detail || "");
  if (detail && detail !== title(event)) return detail;
  return "";
}

function isRaw(event: TaskEvent): boolean {
  return event.event === "log" && (!event.narrative || !event.narrative.title);
}

async function loadPage(older = false) {
  if (older && (loading.value || !beforeId.value)) return;
  const id = ++requestId;
  loading.value = true;
  error.value = "";
  try {
    const data = await api.tasks.events(props.taskId, {
      limit: 200,
      latest: true,
      before_id: older ? beforeId.value : undefined,
      level: level.value !== "all" ? level.value : undefined,
      stage: stage.value !== "all" ? stage.value : undefined,
      q: keyword.value.trim() || undefined,
    });
    if (id !== requestId) return;
    events.value = older ? appendEventPage(data.items, events.value) : data.items;
    beforeId.value = data.next_before_id;
    readingHistory.value = older;
  } catch (exc) {
    if (id !== requestId) return;
    if (older) toast.error(describeError(exc));
    else error.value = describeError(exc);
  } finally {
    if (id === requestId) loading.value = false;
  }
}

function refresh() {
  clearTimeout(searchTimer);
  clearTimeout(liveTimer);
  liveTimer = undefined;
  void loadPage();
}

watch([() => props.taskId, level, stage, keyword], (current, previous) => {
  // 筛选变化立即作废旧请求和游标，避免跨条件合并历史记录。
  requestId++;
  beforeId.value = 0;
  events.value = [];
  expanded.value = {};
  loading.value = true;
  clearTimeout(searchTimer);
  readingHistory.value = false;
  error.value = "";
  if (previous?.length && current[3] !== previous[3]) searchTimer = setTimeout(refresh, 300);
  else refresh();
}, { immediate: true });

watch(() => state.eventRevision, () => {
  // 批量事件合并刷新。阅读历史时保留当前页，手动刷新回到最新记录。
  if (liveTimer || readingHistory.value || level.value !== "all" || stage.value !== "all" || keyword.value.trim()) return;
  liveTimer = setTimeout(() => {
    liveTimer = undefined;
    if (!readingHistory.value && !loading.value) void loadPage();
  }, 500);
});

onUnmounted(() => {
  requestId++;
  clearTimeout(searchTimer);
  clearTimeout(liveTimer);
});

function toggleDetail(id: number) {
  expanded.value[id] = !expanded.value[id];
}
</script>

<template>
  <div class="stack">
    <div class="toolbar">
      <div class="segmented" role="group" aria-label="日志级别">
        <button :class="{ on: level === 'all' }" @click="level = 'all'">全部</button>
        <button :class="{ on: level === 'problem' }" @click="level = 'problem'">只看问题</button>
      </div>
      <select v-model="stage" class="select" aria-label="按阶段筛选" style="width: auto">
        <option v-for="item in stages" :key="item.value" :value="item.value">{{ item.label }}</option>
      </select>
      <div class="input-search grow">
        <Search :size="14" />
        <input
          v-model="keyword"
          class="input sm"
          type="search"
          placeholder="搜索日志内容"
        />
      </div>
      <button v-if="readingHistory" class="btn sm secondary" @click="refresh">
        <RefreshCw :size="14" />返回最新日志
      </button>
      <button v-else class="icon-btn" title="刷新" aria-label="刷新日志" @click="refresh">
        <RefreshCw :size="15" :class="{ spin: loading }" />
      </button>
      <a class="btn sm secondary" :href="api.tasks.logsUrl(taskId)" download>
        <Download :size="13" />下载日志
      </a>
    </div>

    <div v-if="error" class="callout error">
      <span class="grow">{{ error }}</span>
      <button class="btn sm secondary" @click="refresh">重试</button>
    </div>

    <div v-if="loading && !events.length" class="loading-inline">
      <span class="loading-dot" />正在读取日志…
    </div>

    <EmptyState
      v-else-if="!error && !events.length"
      title="没有匹配的日志"
      hint="换一个级别或阶段，或清空搜索词试试。"
    >
      <template #icon><Search :size="18" /></template>
    </EmptyState>

    <div v-else class="log-list">
      <button v-if="beforeId" class="btn sm quiet block" :disabled="loading" @click="loadPage(true)">
        <Loader v-if="loading" :size="13" class="spin" />{{ loading ? "加载中…" : "加载更早的日志" }}
      </button>
      <div
        v-for="event in events"
        :key="event.id"
        class="log-row"
        :class="`lvl-${levelTone(event.level)}`"
      >
        <span class="log-time mono">{{ clock(event) }}</span>
        <span class="log-dot" aria-hidden="true" />
        <div class="log-copy">
          <div class="log-title">
            <span :class="{ 'raw-message': isRaw(event) }">{{ title(event) }}</span>
            <StatusPill
              v-if="event.level === 'warning' || event.level === 'error'"
              :tone="event.level === 'error' ? 'danger' : 'warning'"
              :label="event.level === 'error' ? '错误' : '警告'"
              :dot="false"
            />
            <button
              v-if="event.payload && Object.keys(event.payload).length"
              class="btn link tiny muted"
              @click="toggleDetail(event.id)"
            >
              {{ expanded[event.id] ? "收起" : "详情" }}
            </button>
          </div>
          <div v-if="detailLine(event)" class="log-detail">{{ detailLine(event) }}</div>
          <pre v-if="expanded[event.id]" class="log-raw">{{ JSON.stringify(event.payload, null, 2) }}</pre>
        </div>
        <span v-if="event.stage" class="log-stage tiny muted">{{ event.stage }}</span>
      </div>
    </div>
  </div>
</template>

<style scoped>
.log-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 6px 0;
}
.log-row {
  display: grid;
  grid-template-columns: 68px 8px minmax(0, 1fr) auto;
  align-items: start;
  gap: 9px;
  padding: 10px;
  border-bottom: 1px solid var(--border);
  border-radius: var(--r-sm);
  font-size: var(--fs-sm);
}
.log-row:hover {
  background: var(--surface-muted);
}
.log-time {
  color: var(--text-muted);
  font-size: var(--fs-xs);
  padding-top: 2px;
}
.log-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  margin-top: 7px;
  background: var(--text-muted);
}
.log-row.lvl-danger .log-dot {
  background: var(--danger);
}
.log-row.lvl-warning .log-dot {
  background: var(--warning);
}
.log-row.lvl-success .log-dot {
  background: var(--success);
}
.log-copy {
  min-width: 0;
}
.log-title {
  display: flex;
  flex-wrap: wrap;
  overflow-wrap: anywhere;
  align-items: center;
  gap: 8px;
  color: var(--text);
  line-height: 1.45;
}
.log-detail {
  overflow-wrap: anywhere;
  color: var(--text-muted);
  font-size: var(--fs-xs);
  line-height: 1.5;
  margin-top: 1px;
}
.raw-message {
  white-space: pre-wrap;
  font-family: var(--font-mono);
}
.log-raw {
  margin: 4px 0 0;
  padding: 6px 8px;
  background: var(--surface-sunken);
  border-radius: var(--r-sm);
  font-family: var(--font-mono);
  font-size: 11px;
  line-height: 1.5;
  color: var(--text-secondary);
  white-space: pre-wrap;
  word-break: break-all;
  max-height: 320px;
  overflow: auto;
}
.log-stage {
  padding-top: 2px;
}
@media (max-width: 640px) {
  .toolbar .input-search { flex: 1 1 100%; }
  .log-row { grid-template-columns: 68px 8px minmax(0, 1fr); }
  .log-stage { grid-area: 1 / 3; }
  .log-copy { grid-column: 1 / -1; }
}
</style>
