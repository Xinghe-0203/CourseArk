<script setup lang="ts">
import { computed, ref, watch } from "vue";
import {
  ArrowLeft,
  CalendarClock,
  CircleCheck,
  Clock3,
  Download,
  ExternalLink,
  Gauge,
  Pause,
  Play,
  RotateCcw,
  Square,
  Trash2,
} from "lucide-vue-next";
import { api } from "../../api";
import { useTaskDetail } from "../../useTaskDetail";
import { closeTaskDetail, controlTask, dismissResumeTask, state } from "../../store";
import { confirm } from "../../services/confirm";
import { toast } from "../../services/toast";
import { activityOf, elapsedSeconds, formatDuration, unitText } from "../../live";
import { dateTime, durationText, fromNow, statusLabel, type Tone } from "../../format";
import ModalShell from "../ui/ModalShell.vue";
import Callout from "../ui/Callout.vue";
import ProgressBar from "../ui/ProgressBar.vue";
import StatusPill from "../ui/StatusPill.vue";
import ScheduleDialog from "./ScheduleDialog.vue";
import AnswerPanel from "./AnswerPanel.vue";
import LogViewer from "./LogViewer.vue";
import UnitList from "./UnitList.vue";
import type { TaskEvent, UnitItem } from "../../types";

const { current, loading, refreshing, error, load } = useTaskDetail(state);
const tab = ref<"overview" | "units" | "answers" | "logs" | "params">("overview");
const scheduling = ref(false);
const showingSource = ref(false);
const sourceId = computed(() =>
  showingSource.value && current.value?.retry_source_available ? current.value.retry_of : null,
);

watch(() => state.detailTaskId, () => {
  scheduling.value = false;
  showingSource.value = false;
  tab.value = "overview";
});
watch(() => current.value?.retry_source_available, (available) => {
  if (!available) showingSource.value = false;
});

const stats = computed<Record<string, unknown>>(() => (current.value?.stats || {}) as Record<string, unknown>);
const quizFailure = computed(() => current.value?.status === "failed" ? current.value.stats?.quiz_failure : undefined);

function num(key: string): number {
  const value = Number(stats.value[key] ?? 0);
  return Number.isFinite(value) ? value : 0;
}

const finished = computed(() =>
  ["succeeded", "failed", "stopped", "interrupted"].includes(current.value?.status || ""),
);
const canPause = computed(() =>
  ["starting", "logging_in", "loading_courses", "running"].includes(current.value?.status || ""),
);
const canResume = computed(() => ["paused", "pausing"].includes(current.value?.status || ""));
const canRetry = computed(() =>
  ["failed", "interrupted", "stopped"].includes(current.value?.status || ""),
);
const canStop = computed(
  () => !finished.value && !["stopping", "paused"].includes(current.value?.status || ""),
);
const canSchedule = computed(() => current.value?.status === "pending");

const percent = computed(() => {
  const value = current.value?.progress?.percent;
  return value === null || value === undefined ? 0 : value;
});

/** 尚未确认任务点范围时（长课程读取目录可能要十几分钟），先展示目录读取进度。 */
const scanProgress = computed(() => {
  const activity = (stats.value.activity || {}) as Record<string, unknown>;
  const current = Number(activity.current);
  const total = Number(activity.total);
  if (!Number.isFinite(current) || !Number.isFinite(total) || total <= 0) return null;
  return { current, total, name: String(activity.name || "") };
});
const scanPercent = computed(() => {
  const scan = scanProgress.value;
  return scan ? Math.round(Math.min(scan.current, scan.total) * 100 / scan.total) : 0;
});
const stoppedDuringScan = computed(() =>
  ["stopped", "interrupted"].includes(current.value?.status || "")
  && !current.value?.progress?.total
  && Boolean(scanProgress.value),
);

const elapsed = computed(() => {
  if (!current.value) return null;
  return elapsedSeconds(current.value);
});

const durationSeconds = computed(() => {
  const item = current.value;
  if (!item?.started_at) return null;
  const end = item.finished_at || Date.now() / 1000;
  return Math.max(0, end - item.started_at);
});

const businessEvents = computed(() => (current.value?.activity_events || []).slice(-8).reverse());

/* -------------------- 执行记录 -------------------- */
const UNIT_RESULTS: Record<string, { label: string; tone: Tone }> = {
  succeeded: { label: "成功", tone: "success" },
  failed: { label: "失败", tone: "danger" },
  blocked: { label: "受阻", tone: "warning" },
  skipped: { label: "跳过", tone: "muted" },
  already_done: { label: "此前已完成", tone: "info" },
  running: { label: "执行中", tone: "accent" },
};
const KIND_LABELS: Record<string, string> = {
  video: "视频",
  audio: "音频",
  live: "直播",
  work: "作业",
  chapter: "章节",
  read: "阅读",
  document: "文档",
  book: "图书",
  vote: "投票",
  bbs: "讨论",
  exam: "考试",
  course: "课程",
  unsupported: "不支持",
};

const unitById = computed(() => {
  const map = new Map<string, UnitItem>();
  for (const unit of current.value?.units || []) map.set(unit.id, unit);
  return map;
});

interface ExecRecord {
  key: string;
  name: string;
  kindLabel: string;
  status: string;
  statusLabel: string;
  tone: Tone;
  detail: string;
  ts: number;
}

/** 任务结束后仍停在“进行中”的单元，如实写成“未完成”，不能继续显示执行中。 */
const runningMeta = computed(() =>
  finished.value ? { label: "未完成", tone: "warning" as Tone } : UNIT_RESULTS.running,
);

/** 每个任务点只保留最新一条事件：work_result 是结果，work_started 表示还在处理。 */
const eventRecords = computed<ExecRecord[]>(() => {
  const rows = current.value?.unit_timeline || [];
  const seen = new Set<string>();
  const records: ExecRecord[] = [];
  for (let index = rows.length - 1; index >= 0; index -= 1) {
    const row = rows[index];
    const key = row.unit_id;
    if (!key || seen.has(key)) continue;
    seen.add(key);
    const unit = unitById.value.get(key);
    const name = row.name || unit?.name || "未命名任务点";
    const kind = row.kind || unit?.kind || "";
    const started = row.event === "work_started";
    const status = started ? "running" : row.status || "succeeded";
    const meta = status === "running" ? runningMeta.value : UNIT_RESULTS[status] || runningMeta.value;
    let detail = (row.detail || "").trim();
    // 视频失败事件写的是「名称：原因」，名称已单独展示，这里只留原因
    const prefix = `${name}：`;
    if (detail.startsWith(prefix)) detail = detail.slice(prefix.length);
    if (started && (!detail || detail === "正在处理任务")) detail = "正在处理这个任务点…";
    records.push({
      key,
      name,
      kindLabel: KIND_LABELS[kind] || kind || "任务点",
      status,
      statusLabel: meta.label,
      tone: meta.tone,
      detail,
      ts: row.ts,
    });
  }
  return records;
});

/** 事件可能已被清理（或旧任务没记录）：按任务点当前状态补齐，保证列表不空。
    「此前已完成」与本次成功分开显示。 */
const derivedRecords = computed<ExecRecord[]>(() => {
  const covered = new Set(eventRecords.value.map((record) => record.key));
  const records: ExecRecord[] = [];
  for (const unit of current.value?.units || []) {
    if (covered.has(unit.id) || unit.status === "pending") continue;
    const status = unit.status === "succeeded" && unit.already_done ? "already_done" : unit.status;
    const meta = status === "running" ? runningMeta.value : UNIT_RESULTS[status] || runningMeta.value;
    records.push({
      key: unit.id,
      name: unit.name,
      kindLabel: KIND_LABELS[unit.kind] || unit.kind_label || "任务点",
      status,
      statusLabel: meta.label,
      tone: meta.tone,
      // 运行中的任务不能用「任务结束时仍在处理」这种收尾文案
      detail: status === "running" && !finished.value
        ? "正在处理这个任务点…"
        : unit.detail || "",
      ts: 0,
    });
  }
  return records;
});

/** 正在处理的排最前，其余按事件时间倒序；没有事件时间的按计划顺序跟在后面。 */
const execRecords = computed<ExecRecord[]>(() => [
  ...derivedRecords.value.filter((record) => record.status === "running"),
  ...eventRecords.value,
  ...derivedRecords.value.filter((record) => record.status !== "running"),
]);

const shownRecords = computed(() => execRecords.value.slice(0, 10));

const recordSummary = computed(() => {
  const counts: Record<string, number> = {};
  for (const record of execRecords.value) counts[record.status] = (counts[record.status] || 0) + 1;
  const parts = ["succeeded", "failed", "blocked", "skipped", "already_done", "running"]
    .filter((status) => counts[status])
    .map((status) => {
      const label = status === "succeeded"
        ? "本次成功"
        : status === "running"
          ? finished.value ? "未完成" : "执行中"
          : UNIT_RESULTS[status].label;
      return `${label} ${counts[status]}`;
    });
  return parts.join(" · ");
});

/* 动态里补上「是哪个任务点」：Worker 的成功事件只有文案（播放完成），名称在 payload 里 */
function eventUnitName(event: TaskEvent): string {
  const payload = event.payload || {};
  const name = String(payload.name || "");
  if (name) return name;
  const unit = payload.id ? unitById.value.get(String(payload.id)) : undefined;
  return unit?.name || "";
}

function eventTitle(event: TaskEvent): string {
  return event.narrative?.title || event.message || "";
}

function eventDetail(event: TaskEvent): string {
  const narrative = event.narrative?.detail || "";
  if (narrative) return narrative;
  const payload = event.payload || {};
  const detail = String(payload.detail || payload.reason || "");
  const name = eventUnitName(event);
  const prefix = name ? `${name}：` : "";
  return detail.startsWith(prefix) ? detail.slice(prefix.length) : detail;
}

function showEventUnit(event: TaskEvent): boolean {
  const name = eventUnitName(event);
  return Boolean(name) && !eventTitle(event).includes(name);
}

/** 「当前动作」已经包含当前项名称时，不再单独重复一行 unitText */
const showLiveUnit = computed(() => {
  const unit = current.value?.live?.unit;
  if (!unit?.label) return false;
  return !activityOf(current.value!).includes(unit.label);
});

/** 考试任务的答题页地址（从参数快照里取，模板里不做类型断言） */
const examUrl = computed(() => {
  const params = (current.value?.params || {}) as { exam?: { url?: unknown } };
  return String(params.exam?.url || "");
});

function operation(op: "pause" | "resume" | "stop" | "retry") {
  if (!current.value) return;
  void controlTask(current.value, op);
}

async function removeTask() {
  const target = current.value;
  if (!target) return;
  const ok = await confirm({
    title: "删除任务记录",
    message: `将删除「${target.course_name || "这个任务"}」及其全部日志、逐题记录。此操作不可恢复。`,
    confirmText: "删除",
    danger: true,
  });
  if (ok && current.value?.id === target.id) await controlTask(target, "delete");
}

function copyParams() {
  if (!current.value) return;
  void navigator.clipboard
    ?.writeText(JSON.stringify(current.value.params, null, 2))
    .then(() => toast.success("参数已复制到剪贴板"))
    .catch(() => toast.error("复制失败，请手动选择参数内容"));
}
</script>

<template>
  <ModalShell
    v-if="state.detailTaskId"
    drawer
    size="wide"
    :title="sourceId ? '原任务日志' : current?.course_name || '任务详情'"
    :subtitle="current ? `${current.account_label || '未命名账号'} · ${current.feature_label}` : ''"
    @close="closeTaskDetail"
  >
    <template #header>
      <StatusPill v-if="current && !sourceId" :status="current.status" size="lg" />
      <span v-if="refreshing" class="loading-inline tiny"><span class="loading-dot" />更新中</span>
    </template>

    <div v-if="loading && !current" class="stack" style="padding: 8px">
      <div class="loading-inline"><span class="loading-dot" />正在读取任务详情…</div>
    </div>

    <div v-else-if="error && !current" class="callout error">
      <span class="grow">{{ error }}</span>
      <button class="btn sm secondary" @click="load()">重试</button>
    </div>

    <div v-else-if="current && sourceId" class="stack" style="padding: 18px 20px">
      <div class="row between wrap small muted">
        <span>{{ current.course_name }}</span>
        <span class="mono">{{ sourceId }}</span>
      </div>
      <LogViewer :key="sourceId" :task-id="sourceId" />
    </div>

    <div v-else-if="current" class="stack" style="padding: 18px 20px; gap: 16px">
      <div v-if="error" class="callout warning">
        <span class="grow">详情更新失败，当前显示上次读取的内容。{{ error }}</span>
        <button class="btn sm secondary" :disabled="refreshing" @click="load()">重试</button>
      </div>
      <!-- 概况条：进度 + 关键时间 -->
      <div class="row wrap" style="gap: 20px">
        <div class="grow" style="min-width: 240px">
          <div class="row between small muted">
            <span>{{ current.progress.total ? "任务点进度" : scanProgress ? "读取课程目录" : "任务点进度" }}</span>
            <span class="num">
              <template v-if="current.progress.total">
                {{ current.progress.completed }}/{{ current.progress.total }} 项<template
                  v-if="current.progress.percent !== null"
                >
                  · {{ current.progress.percent }}%</template>
              </template>
              <template v-else-if="scanProgress">
                {{ scanProgress.current }}/{{ scanProgress.total }} 章节 · {{ scanPercent }}%
              </template>
              <template v-else>尚未开始</template>
            </span>
          </div>
          <ProgressBar
            :percent="current.progress.total ? percent : scanPercent"
            style="margin-top: 6px"
          />
          <div class="row wrap tiny muted" style="margin-top: 6px; gap: 10px">
            <span v-if="current.progress.failed">失败 {{ current.progress.failed }}</span>
            <span v-if="current.progress.blocked">受阻 {{ current.progress.blocked }}</span>
            <span v-if="!current.progress.total && scanProgress">
              {{ finished ? "停止时" : "正在" }}读取课程目录，这个阶段还不会开始处理任务点
            </span>
            <span v-else-if="!current.progress.total">尚未确认任务点范围</span>
          </div>
        </div>
        <div class="stack tiny muted" style="gap: 4px; min-width: 190px">
          <span>创建：{{ dateTime(current.created_at) }}</span>
          <span>开始：{{ current.started_at ? dateTime(current.started_at) : "—" }}</span>
          <span>结束：{{ current.finished_at ? dateTime(current.finished_at) : "尚未结束" }}</span>
          <span>耗时：{{ durationText(durationSeconds) }}</span>
        </div>
      </div>

      <div v-if="current.retry_of" class="row between wrap small muted">
        <span>原任务 <span class="mono">{{ current.retry_of }}</span></span>
        <button v-if="current.retry_source_available" class="btn sm secondary" @click="showingSource = true">
          查看原任务日志
        </button>
        <span v-else>原任务记录不可用或已清理</span>
      </div>

      <!-- 失败/中断原因 -->
      <Callout
        v-if="quizFailure || current.error || current.issues"
        :level="current.status === 'failed' ? 'error' : 'warning'"
        :title="quizFailure ? '测验中断 · ' + quizFailure.name : current.status === 'failed' ? '为什么失败' : '任务未完成的部分'"
      >
        <template v-if="quizFailure">
          <div>{{ quizFailure.reason }}</div>
          <div class="row wrap small muted" style="margin-top: 6px; gap: 4px 14px">
            <span>{{ quizFailure.retried ? "已自动重试 1 次" : "未自动重试" }}</span>
            <span v-if="quizFailure.remaining">后续 {{ quizFailure.remaining }} 个测验未开始</span>
            <span v-if="current.progress.completed">已保留 {{ current.progress.completed }} 个已完成任务点</span>
          </div>
        </template>
        <span v-else>{{ current.error || current.issues?.summary }}</span>
        <ul v-if="!quizFailure && current.issues?.items?.length" class="small" style="margin: 6px 0 0; padding-left: 18px">
          <li v-for="unit in current.issues.items.slice(0, 4)" :key="unit.id">
            {{ unit.kind_label }}「{{ unit.name }}」：{{ unit.detail }}
          </li>
        </ul>
        <template v-if="canRetry || current.issues || quizFailure" #actions>
          <button v-if="canRetry" class="btn sm primary" @click="operation('retry')">
            <RotateCcw :size="13" />重新执行
          </button>
          <button v-if="quizFailure" class="btn sm secondary" @click="tab = 'logs'">查看日志</button>
          <button v-if="current.issues" class="btn sm secondary" @click="dismissResumeTask(current.id)">
            不再提醒这个任务
          </button>
        </template>
      </Callout>

      <Callout v-if="stoppedDuringScan" level="warning" title="任务在读取课程目录时停止">
        <span>
          已读取 {{ scanProgress?.current }}/{{ scanProgress?.total }} 个章节，本次还没有开始处理任务点。
          重新执行会重新读取课程目录；长课程读取阶段通常需要几分钟到十几分钟。
        </span>
        <template #actions>
          <button class="btn sm primary" @click="operation('retry')">
            <RotateCcw :size="13" />重新执行
          </button>
        </template>
      </Callout>

      <Callout v-if="current.run_note" level="info" title="批次备注">
        <span>{{ current.run_note }}</span>
      </Callout>

      <Callout v-if="current.not_before && current.status === 'pending'" level="info" title="定时开始">
        <span>将于 {{ dateTime(current.not_before) }}（{{ fromNow(current.not_before) }}）自动开始。</span>
      </Callout>

      <!-- 考试信息 -->
      <div v-if="current.feature === 'exam'" class="card">
        <div class="card-head">
          <h3>考试</h3>
          <span class="right small muted">
            {{ examUrl ? "按答题页地址作答" : "按课程目录作答" }}
          </span>
        </div>
        <div class="card-body small secondary">
          <template v-if="examUrl">
            答题页：<span class="mono" style="word-break: break-all">{{ examUrl }}</span>
          </template>
          <template v-else>按课程目录里的考试列表作答。</template>
        </div>
      </div>

      <!-- 页签内容 -->
      <div>
        <div class="tabs" role="tablist">
          <button :class="{ on: tab === 'overview' }" role="tab" @click="tab = 'overview'">概览</button>
          <button :class="{ on: tab === 'units' }" role="tab" @click="tab = 'units'">
            任务点<span class="tab-count">{{ (current.units || []).length }}</span>
          </button>
          <button :class="{ on: tab === 'answers' }" role="tab" @click="tab = 'answers'">
            答题<span class="tab-count">{{ (current.answers || []).length }}</span>
          </button>
          <button :class="{ on: tab === 'logs' }" role="tab" @click="tab = 'logs'">日志</button>
          <button :class="{ on: tab === 'params' }" role="tab" @click="tab = 'params'">参数</button>
        </div>
        <div style="padding-top: 14px">
          <div v-if="tab === 'overview'" class="stack">
            <div class="grid-metrics">
              <div class="stat-tile">
                <span class="stat-label">任务点</span>
                <span class="stat-value">{{ num("success") }}<span class="small muted"> 完成</span></span>
                <span class="stat-sub">
                  失败 {{ num("failed") }}<template v-if="num('already_done')"> · 此前已完成 {{ num("already_done") }}</template>
                </span>
              </div>
              <div class="stat-tile">
                <span class="stat-label">答题</span>
                <span class="stat-value">{{ num("questions") }}</span>
                <span class="stat-sub">
                  缓存 {{ num("cache_hits") }} · AI {{ num("llm_calls") }} · 随机 {{ num("random_answers") }}
                </span>
              </div>
              <div class="stat-tile">
                <span class="stat-label">提交</span>
                <span class="stat-value" :class="{ 'tone-danger': num('submit_fail') > 0 }">{{ num("submit_ok") }}</span>
                <span class="stat-sub">
                  平台接受<template v-if="num('submit_fail')"> · 失败 {{ num("submit_fail") }}</template>
                </span>
              </div>
              <div class="stat-tile">
                <span class="stat-label">下载</span>
                <span class="stat-value">{{ num("download_ok") }}</span>
                <span class="stat-sub">
                  成功<template v-if="num('download_fail')"> · 失败 {{ num("download_fail") }}</template>
                  <template v-else>· 本任务未下载资源</template>
                </span>
              </div>
            </div>

            <!-- 执行记录：逐条写清执行过哪些任务点、成功还是失败 -->
            <div v-if="execRecords.length" class="card">
              <div class="card-head">
                <h3>执行记录</h3>
                <span class="tiny muted">{{ recordSummary }}</span>
              </div>
              <div class="card-body flush">
                <div class="exec-list">
                  <div
                    v-for="record in shownRecords"
                    :key="record.key"
                    class="exec-row"
                    :class="`st-${record.status}`"
                  >
                    <StatusPill :label="record.statusLabel" :tone="record.tone" class="exec-pill" />
                    <div class="exec-main">
                      <div class="exec-title">
                        <span class="exec-name">{{ record.name }}</span>
                        <span class="chip">{{ record.kindLabel }}</span>
                      </div>
                      <div class="exec-detail">{{ record.detail || "—" }}</div>
                    </div>
                    <span v-if="record.ts" class="exec-time mono">{{ fromNow(record.ts) }}</span>
                  </div>
                </div>
                <div class="exec-footer">
                  <span class="tiny muted">
                    每个任务点显示最新一次结果，共 {{ execRecords.length }} 项有执行记录
                  </span>
                  <button class="btn sm secondary" @click="tab = 'units'">
                    查看全部 {{ (current.units || []).length }} 个任务点
                  </button>
                </div>
              </div>
            </div>
            <div v-else-if="!finished" class="card">
              <div class="card-body">
                <p class="small muted" style="margin: 0">
                  还没有任务点开始执行。开始后会在这里逐条列出任务点名称、类型，以及成功 / 失败 / 受阻 / 跳过。
                </p>
              </div>
            </div>

            <div v-if="!finished || businessEvents.length" class="card">
              <div class="card-head">
                <h3>{{ finished ? "最近动态" : "当前动态" }}</h3>
                <span v-if="!finished" class="tiny muted">实时播放进度也会出现在这里</span>
              </div>
              <div class="card-body flush">
                <div class="timeline">
                  <div v-if="!finished" class="timeline-row live">
                    <span class="timeline-time mono">现在</span>
                    <span class="timeline-dot live" aria-hidden="true" />
                    <div class="grow">
                      <div class="small">
                        <b>
                          {{
                            current.status === "pending"
                              ? "排队等待开始"
                              : current.status === "paused"
                                ? "已暂停，等待继续"
                                : activityOf(current)
                          }}
                        </b>
                      </div>
                      <div v-if="showLiveUnit && current.live?.unit" class="tiny muted">
                        {{ unitText(current.live.unit) }}
                      </div>
                      <div v-if="current.queue" class="tiny muted">{{ current.queue.label }}</div>
                      <div v-if="current.live" class="tiny muted">
                        已用时 {{ formatDuration(elapsed) }}
                        <template
                          v-if="current.live?.eta_seconds !== null && current.live?.eta_seconds !== undefined"
                        >
                          · 预计剩余 {{ formatDuration(current.live?.eta_seconds) }}
                        </template>
                      </div>
                    </div>
                  </div>
                  <div v-for="event in businessEvents" :key="event.id" class="timeline-row">
                    <span class="timeline-time mono">{{ fromNow(event.ts) }}</span>
                    <span class="timeline-dot" :class="`lvl-${event.level}`" />
                    <div class="grow">
                      <div class="small">
                        {{ eventTitle(event) }}
                        <span v-if="showEventUnit(event)" class="muted">·「{{ eventUnitName(event) }}」</span>
                      </div>
                      <div v-if="eventDetail(event)" class="tiny muted">{{ eventDetail(event) }}</div>
                    </div>
                  </div>
                </div>
              </div>
            </div>

            <div class="kv-table">
              <dt>任务编号</dt>
              <dd class="mono">{{ current.id }}</dd>
              <dt>功能</dt>
              <dd>{{ current.feature_label }}</dd>
              <dt>课程编号</dt>
              <dd class="mono">{{ current.course_id || "—" }}</dd>
              <dt>班级</dt>
              <dd>{{ current.class_id || "—" }}</dd>
              <dt>阶段</dt>
              <dd>{{ current.stage || "—" }}</dd>
            </div>
            <div class="row wrap">
              <button v-if="canPause" class="btn secondary sm" @click="operation('pause')">
                <Pause :size="13" />暂停
              </button>
              <button v-if="canResume" class="btn secondary sm" @click="operation('resume')">
                <Play :size="13" />继续
              </button>
              <button v-if="canStop" class="btn secondary sm" @click="operation('stop')">
                <Square :size="13" />停止
              </button>
              <button v-if="canRetry" class="btn secondary sm" @click="operation('retry')">
                <RotateCcw :size="13" />重新执行
              </button>
              <button v-if="canSchedule" class="btn secondary sm" @click="scheduling = true">
                <CalendarClock :size="13" />定时开始
              </button>
            </div>
          </div>
          <UnitList v-else-if="tab === 'units'" :units="current.units || []" :finished="finished" />
          <AnswerPanel v-else-if="tab === 'answers'" :task="current" />
          <LogViewer v-else-if="tab === 'logs'" :task-id="current.id" />
          <div v-else class="stack">
            <div class="row between">
              <p class="small muted">创建任务时冻结的参数快照；改动全局设置不会影响这个任务。</p>
              <button class="btn sm secondary" @click="copyParams">复制</button>
            </div>
            <pre class="params-json">{{ JSON.stringify(current.params, null, 2) }}</pre>
          </div>
        </div>
      </div>
    </div>

    <template #footer>
      <div v-if="sourceId" class="row between w-100">
        <button class="btn sm secondary" @click="showingSource = false">
          <ArrowLeft :size="13" />返回重试任务
        </button>
        <a class="btn sm secondary" :href="api.tasks.eventsExportUrl({ format: 'json', task_id: sourceId })" download>
          <Download :size="13" />导出原任务事件
        </a>
      </div>
      <div v-else-if="current" class="row between w-100">
        <div class="row small muted">
          <Clock3 :size="13" />
          <span>{{ finished ? `结束状态：${statusLabel(current.status)}` : statusLabel(current.status) }}</span>
          <span class="divider vertical" />
          <Gauge :size="13" />
          <span>耗时 {{ durationText(durationSeconds) }}</span>
        </div>
        <div class="row">
          <a
            class="btn sm secondary"
            :href="api.tasks.eventsExportUrl({ format: 'json', task_id: current.id })"
            download
          >
            <Download :size="13" />导出事件
          </a>
          <a v-if="current.exam_page_url" class="btn sm secondary" :href="current.exam_page_url" target="_blank" rel="noreferrer noopener">
            <ExternalLink :size="13" />打开考试页
          </a>
          <button v-if="finished" class="btn sm danger-quiet" @click="removeTask">
            <Trash2 :size="13" />删除记录
          </button>
          <button class="btn sm primary" @click="closeTaskDetail">
            <CircleCheck :size="13" />关闭
          </button>
        </div>
      </div>
      <div v-else class="row between w-100">
        <span class="small muted">{{ error ? "详情读取失败" : "读取中…" }}</span>
        <button class="btn sm secondary" @click="closeTaskDetail">关闭</button>
      </div>
    </template>
  </ModalShell>
  <ScheduleDialog v-if="scheduling && current" :task="current" @close="scheduling = false" />
</template>

<style scoped>
.timeline {
  display: flex;
  flex-direction: column;
  padding: 6px 0;
}
.timeline-row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 6px 16px;
}
.timeline-time {
  width: 74px;
  flex: none;
  color: var(--text-muted);
  font-size: var(--fs-xs);
  padding-top: 2px;
}
.timeline-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  margin-top: 7px;
  flex: none;
  background: var(--text-muted);
}
.timeline-dot.lvl-error {
  background: var(--danger);
}
.timeline-dot.lvl-warning {
  background: var(--warning);
}
.timeline-dot.lvl-success {
  background: var(--success);
}
.timeline-dot.live {
  background: var(--accent);
  animation: pulse 1.2s ease-in-out infinite;
}
.timeline-row.live .timeline-time {
  color: var(--accent-ink);
  font-weight: 600;
}
.exec-list {
  display: flex;
  flex-direction: column;
}
.exec-row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 8px 16px;
  border-top: 1px solid var(--border);
}
.exec-row:first-child {
  border-top: 0;
}
.exec-pill {
  flex: none;
  min-width: 76px;
  justify-content: center;
  margin-top: 1px;
}
.exec-main {
  min-width: 0;
  flex: 1;
}
.exec-title {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.exec-name {
  font-size: var(--fs-sm);
  font-weight: 500;
  word-break: break-all;
}
.exec-detail {
  margin-top: 2px;
  font-size: var(--fs-xs);
  color: var(--text-muted);
  line-height: 1.5;
  word-break: break-word;
}
.exec-row.st-failed .exec-detail {
  color: var(--danger-ink);
}
.exec-row.st-blocked .exec-detail {
  color: var(--warning-ink);
}
.exec-time {
  flex: none;
  width: 66px;
  text-align: right;
  padding-top: 2px;
  color: var(--text-muted);
  font-size: var(--fs-xs);
}
.exec-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  padding: 10px 16px;
  border-top: 1px solid var(--border);
}
.params-json {
  margin: 0;
  padding: 12px 14px;
  background: var(--surface-muted);
  border: 1px solid var(--border);
  border-radius: var(--r-md);
  font-family: var(--font-mono);
  font-size: var(--fs-sm);
  line-height: 1.55;
  max-height: 420px;
  overflow: auto;
  white-space: pre-wrap;
  word-break: break-all;
}
</style>
