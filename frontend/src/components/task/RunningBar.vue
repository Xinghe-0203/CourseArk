<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ChevronDown, ChevronUp, ListTodo, Pause, Square } from "lucide-vue-next";
import { bulkControl, navigate, openTaskDetail, state } from "../../store";
import { confirm } from "../../services/confirm";
import { activityOf, formatEta } from "../../live";
import ProgressBar from "../ui/ProgressBar.vue";

const COLLAPSE_KEY = "courseark.runningbar.collapsed";

const collapsed = ref(false);
try {
  collapsed.value = localStorage.getItem(COLLAPSE_KEY) === "1";
} catch {
  collapsed.value = false;
}

function toggle() {
  collapsed.value = !collapsed.value;
  try {
    localStorage.setItem(COLLAPSE_KEY, collapsed.value ? "1" : "0");
  } catch {
    /* 只影响本次会话 */
  }
}

const queue = computed(() => state.overview?.queue || []);
const running = computed(() => queue.value.filter((task) => task.status === "running"));
const paused = computed(() => queue.value.filter((task) => task.status === "paused"));
const pending = computed(() => queue.value.filter((task) => task.status === "pending"));
const showItems = computed(() =>
  [...running.value, ...paused.value.filter((task) => !running.value.includes(task))].slice(0, 3),
);
const totalActive = computed(() => running.value.length + paused.value.length + pending.value.length);
const runningIds = computed(() => running.value.map((task) => task.id));
const stopIds = computed(() => queue.value.map((task) => task.id));

async function pauseAll() {
  await bulkControl(runningIds.value, "pause");
}

async function stopAll() {
  const ok = await confirm({
    title: "停止全部任务",
    message: `将停止当前 ${stopIds.value.length} 个任务（含排队中的）。已完成的进度会保留，之后可以重新执行。`,
    confirmText: "全部停止",
    danger: true,
  });
  if (ok) await bulkControl(stopIds.value, "stop");
}

function percentOf(percent: number | null | undefined): number {
  return percent === null || percent === undefined ? 0 : percent;
}

function etaOf(task: { live?: { eta_seconds?: number | null } | null }): string {
  const eta = task.live?.eta_seconds;
  return eta === null || eta === undefined ? "" : formatEta(eta);
}

watch(totalActive, (value) => {
  if (!value) collapsed.value = false;
});
</script>

<template>
  <div v-if="totalActive" class="runningbar" role="status" aria-label="运行中的任务">
    <div class="rb-count">
      <span class="loading-dot" />
      <span v-if="running.length" class="nowrap"><b>{{ running.length }}</b> 正在执行</span>
      <span v-else class="nowrap"><b>{{ paused.length }}</b> 已暂停</span>
      <span v-if="pending.length" class="muted nowrap">· {{ pending.length }} 排队</span>
      <span v-if="paused.length && running.length" class="muted nowrap">· {{ paused.length }} 暂停</span>
    </div>

    <div v-if="!collapsed" class="rb-items">
      <div
        v-for="task in showItems"
        :key="task.id"
        class="rb-task"
        role="button"
        tabindex="0"
        @click="openTaskDetail(task.id)"
        @keydown.enter="openTaskDetail(task.id)"
      >
        <div class="rb-name">
          <b>{{ task.course_name || task.course_id }}</b>
          <span class="muted">{{ task.account_label }}</span>
        </div>
        <ProgressBar
          :percent="percentOf(task.progress?.percent)"
          :tone="task.status === 'paused' ? 'warning' : 'accent'"
          thin
        />
        <div class="rb-meta">
          <span class="ellipsis">
            {{
              task.status === "paused"
                ? "已暂停"
                : task.status === "pending"
                  ? task.queue?.label || "排队中"
                  : activityOf(task)
            }}
          </span>
          <span v-if="etaOf(task)" class="right nowrap">{{ etaOf(task) }}</span>
        </div>
      </div>
      <div v-if="totalActive > showItems.length && !(paused.length && !running.length)" class="rb-more small">
        还有 {{ totalActive - showItems.length }} 个
      </div>
    </div>

    <div class="rb-actions">
      <button v-if="running.length" class="btn sm ghost" title="暂停所有正在执行的任务" @click="pauseAll">
        <Pause :size="13" />全部暂停
      </button>
      <button class="btn sm ghost" title="停止全部任务" @click="stopAll">
        <Square :size="13" />全部停止
      </button>
      <button class="btn sm secondary" @click="navigate('tasks', { tab: 'active' })">
        <ListTodo :size="13" />任务页
      </button>
      <button class="icon-btn" :aria-label="collapsed ? '展开运行条' : '收起运行条'" @click="toggle">
        <ChevronUp v-if="collapsed" :size="15" />
        <ChevronDown v-else :size="15" />
      </button>
    </div>
  </div>
</template>
