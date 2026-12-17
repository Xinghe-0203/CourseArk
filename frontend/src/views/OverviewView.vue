<script setup lang="ts">
import { computed, ref } from "vue";
import {
  Inbox,
  AlarmClock,
  ArrowRight,
  BookOpenCheck,
  CircleCheck,
  Clock3,
  Gauge,
  Info,
  ChevronRight,
  Pause,
  Play,
  RotateCcw,
  ShieldAlert,
  Database,
  Square,
  TriangleAlert,
  Users,
} from "lucide-vue-next";
import { api } from "../api";
import {
  controlTask,
  dismissResumeTask,
  navigate,
  openCreate,
  openTaskDetail,
  state,
  useLiveRefresh,
} from "../store";
import { activityOf, formatEta } from "../live";
import { date, durationText, fromNow } from "../format";
import { metricPercent } from "../overview";
import MetricRing from "../components/ui/MetricRing.vue";
import EmptyState from "../components/ui/EmptyState.vue";
import ProgressBar from "../components/ui/ProgressBar.vue";
import StatusPill from "../components/ui/StatusPill.vue";
import type { AttentionItem, CompletedTask, Task } from "../types";

const failedTasks = ref<CompletedTask[]>([]);
const recentFinished = ref<CompletedTask[]>([]);

const overview = computed(() => state.overview);
const today = computed(() => overview.value?.today);
const attention = computed<AttentionItem[]>(() => overview.value?.attention || []);
const queue = computed<Task[]>(() => overview.value?.queue || []);
const activeTasks = computed(() =>
  queue.value.filter((task) => !["pending", "paused"].includes(task.status)),
);
const pausedTasks = computed(() => queue.value.filter((task) => task.status === "paused"));
const pendingTasks = computed(() => queue.value.filter((task) => task.status === "pending"));

const accountsTotal = computed(() => overview.value?.accounts?.total ?? state.accounts.length);
const accountsOnline = computed(() => overview.value?.accounts?.online ?? 0);
const loginFailed = computed(() => overview.value?.accounts?.login_failed ?? 0);

const todaySuccess = computed(() => Number(today.value?.success || 0));
const todayFailed = computed(() => Number(today.value?.failed || 0));
const todayQuestions = computed(() => Number(today.value?.questions || 0));
const cacheHits = computed(() => Number(today.value?.cache_hits || 0));
const llmCalls = computed(() => Number(today.value?.llm_calls || 0));
const submitOk = computed(() => Number(today.value?.submit_ok || 0));
const submitFail = computed(() => Number(today.value?.submit_fail || 0));

const bank = computed(() => overview.value?.question_bank);

const workers = computed(
  () => overview.value?.workers || { running: 0, limit: 8, busy: 0, workers: 0 },
);

async function load() {
  try {
    const [failed, finished] = await Promise.all([
      api.tasks.list({ status: "failed,interrupted", actionable: true, limit: 5 }),
      api.completed({ limit: 8 }),
    ]);
    failedTasks.value = failed.items as CompletedTask[];
    recentFinished.value = finished.items;
  } catch {
    // 这两个摘要失败不阻塞总览（顶部已有连接状态提示）
  }
}

useLiveRefresh(load, 20000);

function go(item: AttentionItem) {
  if (!item.route) return;
  const query: Record<string, string> = {};
  if (item.route.tab) query.tab = item.route.tab;
  if (item.route.section) query.section = item.route.section;
  navigate(item.route.name, query);
}

function attentionIcon(level: string) {
  return level === "error" ? ShieldAlert : level === "warning" ? TriangleAlert : Info;
}

function eta(task: Task): string {
  const value = task.live?.eta_seconds;
  return value === null || value === undefined ? "" : formatEta(value);
}

const hasQueueContent = computed(
  () => activeTasks.value.length + pausedTasks.value.length + pendingTasks.value.length > 0,
);

const metrics = computed(() => [
  {
    label: "账号",
    icon: Users,
    value: accountsTotal.value,
    sub: `已验证 ${accountsOnline.value}` + (loginFailed.value ? ` · 登录失败 ${loginFailed.value}` : ""),
    rate: metricPercent(accountsOnline.value, accountsTotal.value),
    rateLabel: "验证率",
    detail: "已验证账号占全部账号的比例",
  },
  {
    label: "今日任务点",
    icon: BookOpenCheck,
    value: todaySuccess.value,
    sub: `失败 ${todayFailed.value} · 今日任务 ${overview.value?.tasks?.today_total ?? 0} 个`,
    rate: metricPercent(todaySuccess.value, todaySuccess.value + todayFailed.value),
    rateLabel: "成功率",
    detail: "今日成功任务点占成功与失败任务点之和的比例",
  },
  {
    label: "并发占用",
    icon: Gauge,
    value: workers.value.busy,
    limit: workers.value.limit,
    sub: `排队 ${overview.value?.tasks?.pending ?? 0} 个`,
    rate: overview.value ? metricPercent(workers.value.busy, workers.value.limit) : null,
    rateLabel: "使用率",
    detail: "当前占用的并发数占同时执行上限的比例",
  },
  {
    label: "答题缓存",
    icon: Database,
    value: bank.value?.total ?? 0,
    sub: `今日答题 ${todayQuestions.value} 次`,
    rate: bank.value?.lookups ? metricPercent(bank.value.hit_rate, 1) : null,
    rateLabel: "命中率",
    detail: "累计查询中命中缓存的比例",
  },
]);

const todayRows = computed(() => [
  {
    label: "任务点完成",
    value: todaySuccess.value,
    sub: `失败 ${todayFailed.value} · 此前已完成 ${Number(today.value?.already_done || 0)}`,
  },
  {
    label: "答题",
    value: todayQuestions.value,
    sub: `缓存命中 ${cacheHits.value} · AI ${llmCalls.value}`,
  },
  {
    label: "提交",
    value: submitOk.value,
    sub: submitFail.value ? `失败 ${submitFail.value}` : submitOk.value ? "全部被平台接受" : "暂无提交",
  },
  {
    label: "下载资源",
    value: Number(today.value?.download_ok || 0),
    sub: today.value?.download_fail ? `失败 ${today.value.download_fail}` : today.value?.download_ok ? "没有失败" : "暂无下载",
  },
]);
// 同一零点和刻度，柱长只比较次数，不把它当作完成比例。
const chartMax = computed(() => Math.max(0, ...todayRows.value.map((row) => row.value)));
</script>

<template>
  <div class="overview stack">
    <section class="grid-4 metrics" aria-label="关键指标">
      <div v-for="item in metrics" :key="item.label" class="stat-tile">
        <span class="stat-label"><component :is="item.icon" />{{ item.label }}</span>
        <span class="stat-value">
          {{ item.value.toLocaleString("zh-CN") }}<span v-if="item.limit != null" class="muted"> / {{ item.limit }}</span>
        </span>
        <span class="stat-sub">{{ item.sub }}</span>
        <MetricRing :percent="item.rate" :label="item.rateLabel" :detail="item.detail" />
      </div>
    </section>

    <div class="dashboard">
      <div class="column stack">
        <section class="card queue">
          <div class="card-head">
            <h2>正在执行</h2>
            <span class="card-caption">
              {{ activeTasks.length }} 个执行中
              <template v-if="pausedTasks.length"> · {{ pausedTasks.length }} 个暂停</template>
              <template v-if="pendingTasks.length"> · {{ pendingTasks.length }} 个排队</template>
            </span>
            <button class="btn link right" @click="navigate('tasks', { tab: 'active' })">
              全部任务 <ChevronRight :size="14" />
            </button>
          </div>
          <EmptyState
            v-if="!hasQueueContent"
            title="现在没有任务在执行"
            hint="到「课程」页选一门课程创建任务，任务会按排队顺序自动开始。"
          >
            <template #icon><Inbox :size="24" /></template>
            <button class="btn primary" @click="openCreate()">新建任务</button>
            <button class="btn secondary" @click="navigate('courses')">去课程页</button>
          </EmptyState>
          <div v-else class="active-list">
            <div v-for="task in [...activeTasks, ...pausedTasks]" :key="task.id"
              class="active-row" :class="{ paused: task.status === 'paused' }">
              <div class="row wrap task-name">
                <b class="ellipsis" :title="task.course_name">{{ task.course_name || task.course_id }}</b>
                <StatusPill :status="task.status" />
                <span class="tiny muted ellipsis">{{ task.account_label }}</span>
              </div>
              <div class="row task-controls">
                <button v-if="task.status === 'paused'" class="btn sm secondary" @click="controlTask(task, 'resume')">
                  <Play :size="13" />继续
                </button>
                <template v-else>
                  <button class="icon-btn" title="暂停" aria-label="暂停" @click="controlTask(task, 'pause')">
                    <Pause :size="15" />
                  </button>
                  <button class="icon-btn danger" title="停止" aria-label="停止" @click="controlTask(task, 'stop')">
                    <Square :size="14" />
                  </button>
                </template>
                <button class="btn sm ghost" @click="openTaskDetail(task.id)">详情</button>
              </div>
              <div class="task-progress row">
                <ProgressBar class="grow" :percent="task.progress?.percent"
                  :tone="task.status === 'paused' ? 'warning' : 'accent'" />
                <span class="tiny num strong">{{ task.progress?.percent == null ? "—" : task.progress.percent + "%" }}</span>
              </div>
              <div class="task-meta row tiny muted">
                <span v-if="task.status === 'paused'">暂停中，不会自动继续</span>
                <template v-else>
                  <span class="ellipsis" :title="activityOf(task)">{{ activityOf(task) }}</span>
                  <span v-if="eta(task)" class="right nowrap num">剩余 {{ eta(task) }}</span>
                </template>
              </div>
            </div>
            <div v-if="pendingTasks.length" class="pending-row row">
              <AlarmClock :size="16" />
              <span class="small">
                {{ pendingTasks.length }} 个任务在排队 · {{ pendingTasks[0]?.queue?.label || "等待空闲执行槽" }}
              </span>
              <button class="btn link right" @click="navigate('tasks', { tab: 'active' })">查看队列</button>
            </div>
          </div>
        </section>

        <div class="card recent">
          <div class="card-head">
          <h2>最近结束</h2>
          <button class="btn link right" @click="navigate('tasks', { tab: 'done' })">全部记录 <ChevronRight :size="14" /></button>
        </div>
        <div class="card-body flush">
          <EmptyState
            v-if="!recentFinished.length"
            title="还没有结束的任务"
            hint="任务跑完后会在这里显示结果与原因。"
          >
            <template #icon><Clock3 :size="18" /></template>
          </EmptyState>
          <div v-else class="history-list">
            <button
              v-for="task in recentFinished"
              :key="task.id"
              class="history-row"
              @click="openTaskDetail(task.id)"
            >
              <div class="grow" style="min-width: 0; text-align: left">
                <div class="row wrap" style="gap: 8px">
                  <b class="ellipsis">{{ task.course_name || task.course_id }}</b>
                  <StatusPill :status="task.status" />
                </div>
                <div class="tiny muted ellipsis">
                  {{ task.account_label }} · {{ task.feature_label }} ·
                  {{ task.finished_at ? fromNow(task.finished_at) : "" }}
                  <template v-if="task.duration_seconds !== null && task.duration_seconds !== undefined">
                    · 耗时 {{ durationText(task.duration_seconds) }}
                  </template>
                </div>
                <div v-if="task.outcome?.reason" class="tiny ellipsis" style="color: var(--warning-ink)">
                  {{ task.outcome.reason }}
                </div>
              </div>
              <ChevronRight :size="16" class="muted" />
            </button>
          </div>
        </div>
      </div>

      </div>

      <div class="column stack">
        <section class="card attention" aria-label="需要处理">
          <div class="card-head">
            <h2>需要处理</h2>
            <span v-if="attention.length" class="count">{{ attention.length }}</span>
          </div>
          <div v-if="!attention.length" class="attention-card lvl-ok">
            <div class="attention-icon"><CircleCheck :size="18" /></div>
            <div class="attention-copy">
              <b>一切正常</b>
              <span>账号、AI 服务与任务队列都没有需要处理的问题。</span>
            </div>
          </div>
          <div v-for="item in attention" :key="item.key" class="attention-card" :class="`lvl-${item.level}`">
            <div class="attention-icon"><component :is="attentionIcon(item.level)" :size="17" /></div>
            <div class="attention-copy">
              <b>{{ item.title }}</b>
              <span v-if="item.detail">{{ item.detail }}</span>
              <button v-if="item.route" class="btn link" @click="go(item)">
                {{ item.action }} <ArrowRight :size="13" />
              </button>
              <span v-else-if="item.action">{{ item.action }}</span>
            </div>
          </div>
        </section>

        <section class="card today">
          <div class="card-head"><h2>今日统计</h2></div>
          <div class="today-chart">
            <div v-for="row in todayRows" :key="row.label" class="today-row">
              <div class="row">
                <span class="small strong">{{ row.label }}</span>
                <span class="tiny muted">{{ row.sub }}</span>
                <b class="num right">{{ row.value.toLocaleString("zh-CN") }}</b>
              </div>
              <div class="bar" aria-hidden="true">
                <span :style="{ width: (metricPercent(row.value, chartMax) ?? 0) + '%' }" />
              </div>
            </div>
          </div>
        </section>
      </div>
    </div>

    <!-- 失败任务摘要 -->
    <div v-if="failedTasks.length" class="card">
      <div class="card-head">
        <TriangleAlert :size="15" style="color: var(--warning-ink)" />
        <h2>需要处理的任务</h2>
        <span class="card-caption">失败或中断后还没有重新执行</span>
        <button class="btn link right" @click="navigate('tasks', { tab: 'issues' })">查看全部 <ChevronRight :size="14" /></button>
      </div>
      <div class="card-body flush">
        <div class="history-list">
          <div v-for="task in failedTasks" :key="task.id" class="history-row static">
            <div class="grow" style="min-width: 0">
              <div class="row wrap" style="gap: 8px">
                <b class="ellipsis">{{ task.course_name || task.course_id }}</b>
                <StatusPill :status="task.status" />
                <span class="tiny muted">{{ task.account_label }} · {{ date(task.finished_at || task.created_at) }}</span>
              </div>
              <div class="small" style="color: var(--text-secondary); margin-top: 2px">
                {{ task.error || task.issues?.summary || "没有记录具体原因" }}
              </div>
            </div>
            <div class="row nowrap">
              <button class="btn sm secondary" @click="openTaskDetail(task.id)">查看</button>
              <button class="btn sm primary" @click="controlTask(task, 'retry')">
                <RotateCcw :size="13" />重新执行
              </button>
              <button class="icon-btn" title="不再提醒这个任务" @click="dismissResumeTask(task.id)">
                <Info :size="14" />
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- 最近动态 -->
    <div v-if="overview?.recent_events?.length" class="card">
      <div class="card-head">
        <Info :size="15" /><h2>需要注意的动态</h2>
        <span class="card-caption">只显示告警与错误</span>
      </div>
      <div class="card-body flush">
        <div class="event-list">
          <button
            v-for="event in overview!.recent_events.slice(0, 10)"
            :key="event.id"
            class="event-row"
            @click="event.task_id === '0' ? navigate('accounts') : event.task_id && openTaskDetail(event.task_id)"
          >
            <span class="event-time tiny mono">{{ fromNow(event.ts) }}</span>
            <StatusPill
              :tone="event.level === 'error' ? 'danger' : 'warning'"
              :label="event.level === 'error' ? '错误' : '警告'"
              :dot="false"
            />
            <div class="grow" style="min-width: 0; text-align: left">
              <div class="small ellipsis">{{ event.narrative?.title || event.message }}</div>
              <div v-if="event.narrative?.detail" class="tiny muted ellipsis">{{ event.narrative.detail }}</div>
            </div>
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.overview, .column {
  gap: var(--panel-gap);
}
.metrics {
  padding: 22px 0;
  gap: 0;
  border-block: 1px solid var(--border);
}
.metrics .stat-tile {
  grid-template-columns: minmax(0, 1fr) auto;
  padding: 0 clamp(16px, 2cqw, 30px);
  border: 0;
  border-radius: 0;
  background: none;
}
.metrics .stat-tile + .stat-tile {
  border-left: 1px solid var(--border);
}
.stat-label, .stat-sub {
  grid-column: 1;
}
.metric-ring {
  grid-column: 2;
  grid-row: 1 / 4;
}
@container page (min-width: 781px) {
  .metrics .stat-tile:first-child {
    padding-left: 0;
  }
  .metrics .stat-tile:last-child {
    padding-right: 0;
  }
}
.dashboard {
  display: grid;
  grid-template-columns: minmax(0, 1.65fr) minmax(350px, 1fr);
  gap: var(--panel-gap);
  align-items: start;
}
.card-head {
  border-bottom: 0;
  padding-block: 20px 12px;
  min-height: 0;
}
.card-head h2 {
  font-size: 18px;
}
.card-head .card-caption {
  margin-left: 4px;
}
.btn.link {
  font-size: var(--fs-sm);
  gap: 3px;
}
.count {
  display: grid;
  place-items: center;
  font-size: var(--fs-xs);
  font-weight: 600;
  border-radius: var(--r-pill);
  padding-inline: 7px;
  height: 21px;
  color: var(--accent-ink);
  background: var(--accent-soft);
}
.queue :deep(.empty) {
  padding: 34px var(--panel-pad) 48px;
}
.recent :deep(.empty) {
  padding-block: 16px 32px;
}
.active-list, .today-chart, .attention {
  padding-inline: var(--panel-pad);
}
.attention .card-head {
  padding-inline: 0;
}
.attention-card {
  display: flex;
  gap: 12px;
  padding: 12px 0;
}
.attention-card + .attention-card,
.active-row + .active-row,
.pending-row, .history-row + .history-row,
.event-row + .event-row {
  border-top: 1px solid var(--border);
}
.attention-card:last-child {
  padding-bottom: 20px;
}
.attention-icon {
  display: grid;
  place-items: center;
  flex: none;
  height: 22px;
  color: var(--info);
}
.lvl-ok .attention-icon {
  color: var(--success-ink);
}
.lvl-error .attention-icon {
  color: var(--danger);
}
.lvl-warning .attention-icon {
  color: var(--warning);
}
.attention-copy {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 3px;
  min-width: 0;
  overflow-wrap: anywhere;
}
.attention-copy span {
  font-size: var(--fs-sm);
  color: var(--text-muted);
}
.attention-copy .btn {
  margin-top: 2px;
}
.active-row {
  display: grid;
  align-items: center;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 5px 10px;
  padding-block: 14px 16px;
}
.active-row:first-child {
  padding-top: 8px;
}
.task-name b {
  font-size: 15px;
}
.task-progress, .task-meta {
  grid-column: 1 / -1;
}
.task-progress .num {
  text-align: right;
  min-width: 42px;
  color: var(--accent-ink);
}
.paused .task-progress .num {
  color: var(--warning-ink);
}
.task-controls {
  gap: 5px;
}
.task-controls .icon-btn {
  width: 31px;
  height: 31px;
  border: 0;
}
.task-controls .icon-btn:hover {
  background: var(--surface-hover);
}
.task-controls .danger:hover {
}
.task-controls .btn.ghost {
  padding-inline: 9px;
}
.pending-row {
  padding-block: 16px;
  color: var(--text-secondary);
}
.today-chart {
  display: grid;
  gap: 16px;
  padding-block: 8px var(--panel-pad);
}
.today-row:nth-child(1) { --series: var(--teal); }
.today-row:nth-child(2) { --series: var(--violet); }
.today-row:nth-child(3) { --series: var(--accent); }
.today-row:nth-child(4) { --series: var(--amber); }
.today-row .num {
  font-size: 17px;
}
.bar {
  margin-top: 6px;
  height: 6px;
  border-radius: var(--r-pill);
  background: var(--surface-sunken);
}
.bar span {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: var(--series);
  transition: width .35s ease;
}
.history-list, .event-list {
  padding: 0 10px 10px;
}
.history-row, .event-row {
  display: flex;
  width: 100%;
  align-items: center;
  gap: 12px;
  padding: 14px calc(var(--panel-pad) - 10px);
  border: 0;
  background: transparent;
  overflow-wrap: anywhere;
}
.history-row:not(.static):hover, .event-row:hover {
  background: var(--surface-hover);
  border-radius: var(--r-md);
}
.event-time {
  width: 68px;
  flex: none;
  color: var(--text-muted);
}
@container page (max-width: 940px) {
  .dashboard {
    grid-template-columns: minmax(0, 1.5fr) minmax(290px, 1fr);
  }
  .stat-label, .stat-sub { grid-column: 1 / -1; }
  .metric-ring { grid-row: 2; }
  .metrics .stat-tile {
    padding-inline: 14px;
    column-gap: 4px;
  }
  .card-caption {
    order: 1;
    flex-basis: 100%;
  }
}
@container page (max-width: 780px) {
  .metrics {
    row-gap: 20px;
    padding-block: 16px;
  }
  .metrics .stat-tile:nth-child(odd) {
    padding-left: 0;
    border-left: none;
  }
  .metrics .stat-tile:nth-child(even) {
    padding-right: 0;
  }
  .dashboard {
    display: flex;
    flex-direction: column;
    align-items: stretch;
  }
  .column {
    display: contents;
  }
  .attention {
    order: -1;
  }
  .recent {
    order: 1;
  }
  .history-row.static {
    flex-wrap: wrap;
  }
  .history-row.static .grow {
    flex-basis: 100%;
  }
  .history-row.static .nowrap {
    margin-left: auto;
  }
}
@container page (max-width: 500px) {
  .metrics .stat-tile {
    padding-inline: 10px;
    gap: 5px;
  }
  .stat-value {
    font-size: 25px;
  }
  .stat-value .muted {
    font-size: var(--fs-sm);
  }
  .metric-ring {
    width: 58px;
  }
  .stat-sub {
    font-size: 11px;
  }
  .task-controls .btn {
    padding-inline: 6px;
  }
  .task-controls {
    gap: 2px;
  }
  .task-name {
    gap: 4px;
  }
  .task-name b {
    flex-basis: 100%;
  }
  .task-meta {
    flex-wrap: wrap;
  }
}
</style>
