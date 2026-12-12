<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { Activity, ListTodo, Pause, Play, Square } from "lucide-vue-next";
import { api } from "../api";
import { controlTask, useLiveRefresh } from "../store";
import { activityOf, formatEta } from "../live";
import ProgressBar from "../components/ui/ProgressBar.vue";
import type { Task } from "../types";

const tasks = ref<Task[]>([]);
const error = ref("");

async function load() {
  try {
    const data = await api.tasks.list({
      status: "pending,starting,logging_in,loading_courses,running,pausing,paused,stopping",
      limit: 20,
      include_live: 1,
    });
    tasks.value = data.items;
    error.value = "";
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : String(exc);
  }
}

useLiveRefresh(load, 4000);

const running = computed(() => tasks.value.filter((task) => task.status === "running"));
const paused = computed(() => tasks.value.filter((task) => task.status === "paused"));
const pending = computed(() => tasks.value.filter((task) => task.status === "pending"));
const live = computed(() => [...running.value, ...paused.value, ...pending.value]);

function percentOf(value?: number | null): number {
  return value === null || value === undefined ? 0 : value;
}

function eta(task: Task): string {
  const value = task.live?.eta_seconds;
  return value === null || value === undefined ? "" : formatEta(value);
}

onMounted(() => {
  // 迷你窗不做通知/弹窗，只做监控与暂停/停止
});
</script>

<template>
  <div class="mini">
    <header class="mini-head">
      <Activity :size="14" />
      <b>课舟</b>
      <span class="mini-count">
        {{ running.length }} 执行 · {{ pending.length }} 排队
        <template v-if="paused.length"> · {{ paused.length }} 暂停</template>
      </span>
    </header>

    <div v-if="error" class="mini-empty">{{ error }}</div>
    <div v-else-if="!live.length" class="mini-empty">现在没有任务在执行</div>
    <div v-else class="mini-body">
      <div v-for="task in live" :key="task.id" class="mini-task">
        <div class="mini-line">
          <span class="mini-name">{{ task.course_name || task.course_id }}</span>
          <span class="tiny muted">{{ task.account_label }}</span>
        </div>
        <ProgressBar
          :percent="percentOf(task.progress?.percent)"
          :tone="task.status === 'paused' ? 'warning' : 'accent'"
          thin
        />
        <div class="mini-line tiny muted">
          <span class="ellipsis">
            {{
              task.status === "paused"
                ? "已暂停"
                : task.status === "pending"
                  ? task.queue?.label || "排队中"
                  : activityOf(task)
            }}
          </span>
          <span v-if="eta(task)" class="right nowrap">{{ eta(task) }}</span>
        </div>
        <div class="mini-line" style="gap: 4px">
          <button
            v-if="task.status === 'running'"
            class="icon-btn"
            title="暂停"
            aria-label="暂停"
            @click="controlTask(task, 'pause', { quiet: true })"
          >
            <Pause :size="13" />
          </button>
          <button
            v-if="task.status === 'paused'"
            class="icon-btn"
            title="继续"
            aria-label="继续"
            @click="controlTask(task, 'resume', { quiet: true })"
          >
            <Play :size="13" />
          </button>
          <button
            v-if="!['stopping'].includes(task.status)"
            class="icon-btn"
            title="停止"
            aria-label="停止"
            @click="controlTask(task, 'stop', { quiet: true })"
          >
            <Square :size="13" />
          </button>
        </div>
      </div>
    </div>

    <footer class="mini-foot">
      <ListTodo :size="11" />
      <span>实时进度 · 点按钮可直接暂停/停止</span>
    </footer>
  </div>
</template>
