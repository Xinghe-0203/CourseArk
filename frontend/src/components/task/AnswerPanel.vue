<script setup lang="ts">
import { computed, ref } from "vue";
import { Loader } from "lucide-vue-next";
import { groupAnswers, summarizeAnswers } from "../../answers";
import EmptyState from "../ui/EmptyState.vue";
import StatusPill from "../ui/StatusPill.vue";
import type { AnswerItem, Task } from "../../types";

const props = defineProps<{ task: Task }>();

const filter = ref("all");

const summary = computed(() =>
  summarizeAnswers(props.task.answers || [], props.task.answers_summary),
);
const groups = computed(() =>
  groupAnswers(props.task.answers || []).filter(
    (group) => filter.value === "all" || group.items.some((item) => item.status === filter.value),
  ),
);

function items(group: { items: AnswerItem[] }): AnswerItem[] {
  return filter.value === "all" ? group.items : group.items.filter((item) => item.status === filter.value);
}

function sourceTone(source: string): "accent" | "info" | "warning" | "danger" | "muted" {
  if (source === "cache") return "accent";
  if (source === "ai") return "info";
  if (source === "random") return "warning";
  return "danger";
}

function sourceLabel(source: string): string {
  return ({ ai: "AI", cache: "缓存", random: "随机", failed: "未作答" } as Record<string, string>)[source] || source;
}
</script>

<template>
  <div class="stack">
    <div class="grid-metrics">
      <div class="stat-tile">
        <span class="stat-label">本次作答</span>
        <span class="stat-value">{{ summary.answered }}<span class="small muted"> / {{ summary.total }}</span></span>
        <span class="stat-sub">已作答 / 题目总数</span>
      </div>
      <div class="stat-tile">
        <span class="stat-label">提交结果</span>
        <span class="stat-value">{{ summary.submit_ok }}</span>
        <span class="stat-sub">
          平台接受 <template v-if="summary.submit_fail">· 失败 {{ summary.submit_fail }}</template>
        </span>
      </div>
      <div class="stat-tile">
        <span class="stat-label">答案来源</span>
        <span class="stat-value" style="font-size: var(--fs-lg)">缓存 {{ summary.cache }} · AI {{ summary.ai }}</span>
        <span class="stat-sub">随机 {{ summary.random }} · 未作答 {{ summary.failed }}</span>
      </div>
      <div class="stat-tile">
        <span class="stat-label">未作答</span>
        <span class="stat-value" :class="{ 'tone-warning': summary.skipped > 0 }">{{ summary.skipped }}</span>
        <span class="stat-sub">跳过或题干无法识别</span>
      </div>
    </div>

    <div v-if="task.answers_note" class="callout info">
      <span>{{ task.answers_note }}</span>
    </div>

    <div class="segmented" role="group" aria-label="作答状态筛选">
      <button :class="{ on: filter === 'all' }" @click="filter = 'all'">全部</button>
      <button :class="{ on: filter === 'answered' }" @click="filter = 'answered'">已作答</button>
      <button :class="{ on: filter === 'skipped' }" @click="filter = 'skipped'">未作答</button>
    </div>

    <EmptyState
      v-if="!groups.length"
      title="没有可展示的逐题明细"
      hint="老任务或只处理视频的任务不会记录逐题明细；考试在平台交卷后也不提供回顾。"
    >
      <template #icon><Loader :size="18" /></template>
    </EmptyState>

    <div v-for="group in groups" :key="group.media" class="card">
      <div class="card-head">
        <h3 class="grow ellipsis">{{ group.media }}</h3>
        <span class="small muted nowrap">
          {{ group.answered }}/{{ group.total }} 题
          <template v-if="group.skipped">· {{ group.skipped }} 跳过</template>
        </span>
      </div>
      <div class="card-body flush">
        <div class="answer-list">
          <div v-for="item in items(group)" :key="item.key" class="answer-row">
            <span class="answer-index">{{ item.index }}</span>
            <div class="answer-main">
              <div class="answer-question">{{ item.question }}</div>
              <ul v-if="item.options && item.options.length" class="answer-options">
                <li v-for="(option, index) in item.options" :key="index">{{ option }}</li>
              </ul>
              <div class="row wrap" style="gap: 6px; margin-top: 5px">
                <span class="chip">答案：<b>{{ item.answer || "—" }}</b></span>
                <StatusPill :tone="sourceTone(item.source)" :label="sourceLabel(item.source)" :dot="false" />
                <StatusPill
                  v-if="item.status !== 'answered'"
                  :tone="item.status === 'unreadable' ? 'danger' : 'warning'"
                  :label="item.status === 'unreadable' ? '题干未识别' : '跳过'"
                  :dot="false"
                />
                <span v-if="item.note" class="tiny muted">{{ item.note }}</span>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.answer-list {
  display: flex;
  flex-direction: column;
}
.answer-row {
  display: flex;
  gap: 10px;
  padding: 10px 16px;
  border-bottom: 1px solid var(--border);
}
.answer-row:last-child {
  border-bottom: 0;
}
.answer-index {
  flex: none;
  width: 22px;
  height: 22px;
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: 50%;
  background: var(--surface-muted);
  color: var(--text-muted);
  font-size: var(--fs-xs);
}
.answer-main {
  min-width: 0;
  flex: 1;
}
.answer-question {
  color: var(--text);
  line-height: 1.55;
  word-break: break-word;
}
.answer-options {
  margin: 4px 0 0;
  padding-left: 16px;
  color: var(--text-secondary);
  font-size: var(--fs-sm);
  line-height: 1.6;
}
</style>
