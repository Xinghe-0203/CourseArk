<script setup lang="ts">
import { computed } from "vue";
import { Clock, Inbox } from "lucide-vue-next";
import EmptyState from "../ui/EmptyState.vue";
import ProgressBar from "../ui/ProgressBar.vue";
import StatusPill from "../ui/StatusPill.vue";
import TaskActions from "./TaskActions.vue";
import { activityOf, formatEta } from "../../live";
import { date, statusHint } from "../../format";
import { openTaskDetail } from "../../store";
import type { Task } from "../../types";

const props = withDefaults(
  defineProps<{
    tasks: Task[];
    selectable?: boolean;
    selected?: string[];
    emptyTitle?: string;
    emptyHint?: string;
  }>(),
  { selectable: false, selected: () => [], emptyTitle: "这里还没有任务", emptyHint: "" },
);

const emit = defineEmits<{
  (e: "toggle", id: string): void;
  (e: "toggle-all", checked: boolean): void;
}>();

const allChecked = computed(
  () => props.tasks.length > 0 && props.tasks.every((task) => props.selected.includes(task.id)),
);

function progressPercent(task: Task): number {
  const percent = task.progress?.percent;
  return percent === null || percent === undefined ? 0 : percent;
}

function progressText(task: Task): string {
  const progress = task.progress;
  if (!progress || (!progress.total && progress.percent === null)) return "";
  const parts = [`${progress.completed}/${progress.total} 项`];
  if (progress.percent !== null) parts.push(`${progress.percent}%`);
  return parts.join(" · ");
}

function etaText(task: Task): string {
  if (task.live?.eta_seconds !== null && task.live?.eta_seconds !== undefined) {
    return `剩余 ${formatEta(task.live.eta_seconds)}`;
  }
  return "";
}
</script>

<template>
  <div v-if="!tasks.length">
    <EmptyState :title="emptyTitle" :hint="emptyHint">
      <template #icon><Inbox :size="20" /></template>
    </EmptyState>
  </div>
  <div v-else class="table-wrap task-wrap">
    <table class="table task-table responsive-table">
      <thead>
        <tr>
          <th v-if="selectable" style="width: 48px">
            <input
              class="check"
              type="checkbox"
              :checked="allChecked"
              aria-label="全选当前列表"
              @change="emit('toggle-all', ($event.target as HTMLInputElement).checked)"
            />
          </th>
          <th>课程 / 账号</th>
          <th style="width: 112px">状态</th>
          <th style="width: 24%">进度</th>
          <th>原因与备注</th>
          <th class="col-time" style="width: 120px">时间</th>
          <th style="width: 68px"></th>
        </tr>
      </thead>
      <tbody>
        <tr
          v-for="task in tasks"
          :key="task.id"
          :class="{ chosen: selected.includes(task.id) }"
          class="pointer"
          @click="openTaskDetail(task.id)"
        >
          <td v-if="selectable" @click.stop>
            <input
              class="check"
              type="checkbox"
              :checked="selected.includes(task.id)"
              :aria-label="`选择 ${task.course_name || task.id}`"
              @change="emit('toggle', task.id)"
            />
          </td>
          <td>
            <span class="cell-main ellipsis" style="display: block" :title="task.course_name">
              {{ task.course_name || task.course_id || "未命名课程" }}
            </span>
            <span class="cell-sub">
              {{ task.account_label || "未命名账号" }} · {{ task.feature_label }}
              <template v-if="task.run_note"> · {{ task.run_note }}</template>
            </span>
          </td>
          <td>
            <StatusPill :status="task.status" />
            <span v-if="statusHint(task)" class="cell-sub">{{ statusHint(task) }}</span>
          </td>
          <td>
            <ProgressBar
              v-if="task.progress?.percent !== null && task.progress?.percent !== undefined"
              :percent="progressPercent(task)"
              :tone="task.status === 'failed' ? 'danger' : task.status === 'paused' ? 'warning' : task.status === 'running' ? 'accent' : 'muted'"
              thin
            />
            <div class="cell-sub">
              <template v-if="task.status === 'running' || ['starting', 'logging_in', 'loading_courses'].includes(task.status)">
                {{ activityOf(task) }}<template v-if="etaText(task)"> · {{ etaText(task) }}</template>
              </template>
              <template v-else-if="task.status === 'pending'">
                {{ task.queue?.position ? `第 ${task.queue.position} 位 · ` : "" }}{{ task.queue?.label || "等待执行" }}
              </template>
              <template v-else>{{ progressText(task) || "—" }}</template>
            </div>
          </td>
          <td>
            <template v-if="task.status === 'failed' && task.stats?.quiz_failure">
              <span class="small" :title="task.error">{{ task.stats.quiz_failure.reason }}</span>
              <span class="cell-sub">
                {{ task.stats.quiz_failure.retried ? "已重试 1 次" : "未自动重试" }}
                <template v-if="task.stats.quiz_failure.remaining">
                  · {{ task.stats.quiz_failure.remaining }} 个测验未开始
                </template>
              </span>
            </template>
            <span
              v-else-if="task.error || task.issues?.summary"
              :title="task.error || task.issues?.summary"
              class="small"
              style="color: var(--text-secondary); display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden"
            >
              {{ task.error || task.issues?.summary }}
            </span>
            <span v-else class="muted small no-reason">—</span>
            <span v-if="!task.stats?.quiz_failure && task.issues?.count" class="cell-sub">
              未完成 {{ task.issues.count }} 项
            </span>
          </td>
          <td class="col-time">
            <span class="small muted nowrap">{{ date(task.created_at) }}</span>
            <span class="cell-sub nowrap">
              <Clock :size="11" style="vertical-align: -1px" />
              {{ task.finished_at ? date(task.finished_at) : "未结束" }}
            </span>
          </td>
          <td @click.stop>
            <TaskActions :task="task" />
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<style scoped>
.task-wrap {
  overflow: visible;
}
.task-table {
  table-layout: fixed;
  overflow-wrap: anywhere;
}
.task-table th:first-child {
  border-top-left-radius: var(--r-lg);
}
.task-table th:last-child {
  border-top-right-radius: var(--r-lg);
}
.task-table tbody tr:last-child:not(:first-child) :deep(.menu-pop) {
  top: auto;
  bottom: calc(100% + 4px);
}
@container page (min-width: 780px) and (max-width: 975px) {
  .col-time { display: none; }
}
@container page (max-width: 779px) {
  .task-table thead tr {
    display: flex;
    align-items: center;
    padding: 8px 16px;
    gap: 12px;
    border-bottom: 1px solid var(--border);
  }
  .task-table thead th {
    display: none;
  }
  .task-table thead th:nth-child(-n+2) {
    display: block;
    width: auto !important;
    padding: 0;
    border: none;
    background: transparent;
  }
  .task-table tbody tr {
    grid-template-columns: 18px minmax(0, 1fr) auto;
    gap: 7px 10px;
  }
  .task-table td:nth-child(3),
  .task-table td:nth-child(4),
  .task-table td:nth-child(5),
  .task-table .col-time {
    grid-column: 2 / -1;
  }
  .task-table td:nth-child(3) .cell-sub, .col-time .cell-sub {
    display: inline;
    margin-left: 8px;
  }
  .task-table td:nth-child(5):has(.no-reason:only-child) {
    display: none;
  }
  .task-table td:last-child { grid-area: 1 / 3; }
}
</style>
