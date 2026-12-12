<script setup lang="ts">
import { computed, ref } from "vue";
import { CheckCircle2, Circle, Loader, MinusCircle, ShieldAlert, XCircle } from "lucide-vue-next";
import ProgressBar from "../ui/ProgressBar.vue";
import StatusPill from "../ui/StatusPill.vue";
import type { Tone } from "../../format";
import type { UnitItem } from "../../types";

const props = defineProps<{ units: UnitItem[]; finished?: boolean }>();

type Filter = "all" | "executed" | "unfinished";
// 默认列出全部：用户最关心的是「哪些做过了、成功还是失败」，而不是只看到待办
const filter = ref<Filter>("all");

const counts = computed(() => {
  const result = {
    total: props.units.length, succeeded: 0, already_done: 0,
    failed: 0, blocked: 0, skipped: 0, running: 0, pending: 0,
  };
  for (const unit of props.units) {
    if (unit.status === "succeeded") {
      result.succeeded += 1;
      if (unit.already_done) result.already_done += 1;
    } else if (unit.status === "failed") result.failed += 1;
    else if (unit.status === "blocked") result.blocked += 1;
    else if (unit.status === "skipped") result.skipped += 1;
    else if (unit.status === "running") result.running += 1;
    else result.pending += 1;
  }
  return result;
});

const executedCount = computed(() => counts.value.total - counts.value.pending);

const visible = computed(() => {
  if (filter.value === "all") return props.units;
  if (filter.value === "executed") return props.units.filter((unit) => unit.status !== "pending");
  return props.units.filter((unit) => unit.status !== "succeeded");
});

function toneOf(unit: UnitItem): Tone {
  if (unit.status === "succeeded") return unit.already_done ? "info" : "success";
  if (unit.status === "failed") return "danger";
  if (unit.status === "blocked") return "warning";
  if (unit.status === "running") return "accent";
  return "muted";
}

function icon(status: string) {
  if (status === "succeeded") return CheckCircle2;
  if (status === "failed") return XCircle;
  if (status === "blocked") return ShieldAlert;
  if (status === "skipped") return MinusCircle;
  if (status === "running") return Loader;
  return Circle;
}

function iconColor(status: string): string {
  if (status === "succeeded") return "var(--success)";
  if (status === "failed") return "var(--danger)";
  if (status === "blocked") return "var(--warning)";
  if (status === "running") return "var(--accent)";
  return "var(--text-muted)";
}

function detailOf(unit: UnitItem): string {
  if (!props.finished) {
    if (unit.status === "running") return "正在处理这个任务点…";
    if (unit.status === "pending") return "还没有轮到处理";
  }
  return unit.detail;
}

function unitPercent(unit: UnitItem): number | null {
  if (!unit.total || !Number.isFinite(unit.total)) return null;
  if (unit.current === null || unit.current === undefined) return null;
  return Math.max(0, Math.min(100, Math.round((Number(unit.current) / Number(unit.total)) * 100)));
}
</script>

<template>
  <div class="stack">
    <div class="row between wrap">
      <div class="segmented" role="group" aria-label="任务点筛选">
        <button :class="{ on: filter === 'all' }" @click="filter = 'all'">全部 {{ counts.total }}</button>
        <button :class="{ on: filter === 'executed' }" @click="filter = 'executed'">
          已执行 {{ executedCount }}
        </button>
        <button :class="{ on: filter === 'unfinished' }" @click="filter = 'unfinished'">
          未完成 {{ counts.total - counts.succeeded }}
        </button>
      </div>
      <div class="row small muted wrap" style="gap: 8px">
        <span v-if="counts.succeeded - counts.already_done">
          本次成功 {{ counts.succeeded - counts.already_done }}
        </span>
        <span v-if="counts.already_done">· 此前已完成 {{ counts.already_done }}</span>
        <span v-if="counts.failed">· 失败 {{ counts.failed }}</span>
        <span v-if="counts.blocked">· 受阻 {{ counts.blocked }}</span>
        <span v-if="counts.skipped">· 跳过 {{ counts.skipped }}</span>
        <span v-if="counts.running">· 执行中 {{ counts.running }}</span>
        <span v-if="counts.pending">· 未处理 {{ counts.pending }}</span>
      </div>
    </div>

    <div v-if="!visible.length" class="callout success">
      <span>这个任务的全部任务点都已完成。</span>
    </div>

    <div v-else class="unit-list">
      <div v-for="unit in visible" :key="unit.id" class="unit-row">
        <component :is="icon(unit.status)" :size="16" :color="iconColor(unit.status)" class="unit-icon" />
        <div class="unit-main">
          <div class="row wrap" style="gap: 8px">
            <span class="unit-name">{{ unit.name }}</span>
            <span class="chip">{{ unit.kind_label }}</span>
            <StatusPill :label="unit.status_label" :tone="toneOf(unit)" />
          </div>
          <p class="unit-detail">{{ detailOf(unit) }}</p>
          <div v-if="unitPercent(unit) !== null" style="max-width: 320px; margin-top: 4px">
            <ProgressBar :percent="unitPercent(unit)" thin />
            <span class="tiny muted">{{ unit.current }} / {{ unit.total }}</span>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.unit-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.unit-row {
  display: flex;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: var(--r-md);
  background: var(--surface);
}
.unit-icon {
  flex: none;
  margin-top: 2px;
}
.unit-main {
  min-width: 0;
  flex: 1;
}
.unit-name {
  font-weight: 500;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 340px;
}
.unit-detail {
  margin-top: 2px;
  font-size: var(--fs-xs);
  color: var(--text-muted);
  line-height: 1.5;
}
</style>
