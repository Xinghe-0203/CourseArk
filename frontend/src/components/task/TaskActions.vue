<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from "vue";
import {
  CalendarClock,
  Eye,
  MoreHorizontal,
  Pause,
  Play,
  RotateCcw,
  Square,
  Trash2,
} from "lucide-vue-next";
import { controlTask, openTaskDetail } from "../../store";
import { confirm } from "../../services/confirm";
import type { Task } from "../../types";
import ScheduleDialog from "./ScheduleDialog.vue";

const props = defineProps<{ task: Task }>();

const open = ref(false);
const scheduling = ref(false);
const root = ref<HTMLElement | null>(null);

const canPause = computed(() =>
  ["starting", "logging_in", "loading_courses", "running"].includes(props.task.status),
);
const canResumeWorker = computed(() => ["paused", "pausing"].includes(props.task.status));
const canRetry = computed(() => ["failed", "interrupted", "stopped"].includes(props.task.status));
const canStop = computed(
  () =>
    !["succeeded", "failed", "stopped", "interrupted", "stopping", "paused"].includes(
      props.task.status,
    ),
);
const canSchedule = computed(() => props.task.status === "pending");
const canDelete = computed(() => ["succeeded", "failed", "stopped", "interrupted"].includes(props.task.status));

function onDocumentClick(event: MouseEvent) {
  if (!open.value) return;
  if (root.value && event.target instanceof Node && root.value.contains(event.target)) return;
  open.value = false;
}

onMounted(() => document.addEventListener("mousedown", onDocumentClick));
onUnmounted(() => document.removeEventListener("mousedown", onDocumentClick));

function run(operation: "pause" | "resume" | "stop" | "retry") {
  open.value = false;
  void controlTask(props.task, operation);
}

async function removeTask() {
  open.value = false;
  const ok = await confirm({
    title: "删除任务记录",
    message: `将删除「${props.task.course_name || "这个任务"}」及其全部日志、逐题记录。此操作不可恢复。`,
    confirmText: "删除",
    danger: true,
  });
  if (ok) await controlTask(props.task, "delete");
}

function schedule() {
  open.value = false;
  scheduling.value = true;
}
</script>

<template>
  <div ref="root" class="menu">
    <button
      class="icon-btn"
      aria-label="任务操作"
      title="任务操作"
      :aria-expanded="open"
      @click="open = !open"
    >
      <MoreHorizontal :size="15" />
    </button>
    <div v-if="open" class="menu-pop right">
      <button
        class="menu-item"
        @click="
          open = false;
          openTaskDetail(task.id);
        "
      >
        <Eye :size="14" />查看详情
      </button>
      <button v-if="canPause" class="menu-item" @click="run('pause')">
        <Pause :size="14" />暂停
      </button>
      <button v-if="canResumeWorker" class="menu-item" @click="run('resume')">
        <Play :size="14" />继续
      </button>
      <button v-if="canRetry" class="menu-item" @click="run('retry')">
        <RotateCcw :size="14" />重新执行
      </button>
      <button v-if="canStop" class="menu-item" @click="run('stop')">
        <Square :size="14" />停止
      </button>
      <button v-if="canSchedule" class="menu-item" @click="schedule">
        <CalendarClock :size="14" />{{ task.not_before ? "修改开始时间" : "定时开始" }}
      </button>
      <template v-if="canDelete">
        <div class="menu-sep" />
        <button class="menu-item danger" @click="removeTask">
          <Trash2 :size="14" />删除记录
        </button>
      </template>
    </div>
  </div>
  <ScheduleDialog v-if="scheduling" :task="task" @close="scheduling = false" />
</template>
