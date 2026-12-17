<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import {
  BookOpen,
  CloudDownload,
  ExternalLink,
  GraduationCap,
  ListChecks,
  Loader2,
  LogIn,
  Plus,
  RefreshCw,
  Users,
} from "lucide-vue-next";
import { api, describeError } from "../api";
import { act, navigate, openCreate, openTaskDetail, state, useLiveRefresh } from "../store";
import { toast } from "../services/toast";
import { missionState, missionTotals } from "../mission";
import { courseRows } from "../course";
import { accountTitle, loginNotice, syncText, verifyAndSyncAccount } from "../services/accountSync";
import { featureLabel, loginState, shortStamp } from "../format";
import { desktopBridge } from "../desktop";
import Callout from "../components/ui/Callout.vue";
import EmptyState from "../components/ui/EmptyState.vue";
import ProgressBar from "../components/ui/ProgressBar.vue";
import StatusPill from "../components/ui/StatusPill.vue";
import type { AccountWorkspace } from "../types";

const workspaces = ref<AccountWorkspace[]>([]);
const loading = ref(true);
const loadError = ref("");
const selectedId = ref("");
const openBusy = ref("");
const verifyBusy = ref("");

let loadVersion = 0;
async function load() {
  const version = ++loadVersion;
  try {
    const data = await api.workspace();
    if (version !== loadVersion) return;
    workspaces.value = data.items;
    loadError.value = "";
    if (!data.items.some((item) => item.account.id === selectedId.value)) {
      const preferred =
        data.items.find((item) => item.account.enabled && item.account.login_state === "ok") ||
        data.items.find((item) => item.account.enabled) ||
        data.items[0];
      selectedId.value = preferred?.account.id || "";
    }
  } catch (error) {
    if (version === loadVersion) loadError.value = describeError(error);
  } finally {
    if (version === loadVersion) loading.value = false;
  }
}

useLiveRefresh(load);

onMounted(() => {
  if (state.createPrefill?.accountId) selectedId.value = state.createPrefill.accountId;
});

const selected = computed<AccountWorkspace | undefined>(() =>
  workspaces.value.find((item) => item.account.id === selectedId.value),
);

const totals = computed(() =>
  selected.value ? missionTotals(selected.value.courses) : { fn: 0, all: 0, synced: false },
);

const sessionText = computed(() => {
  const session = selected.value?.account.session;
  if (!session) return "";
  if (session.fetching) return "正在获取登录会话…";
  if (session.has_session) return session.fresh ? "登录缓存有效" : "登录缓存可能已过期";
  return "没有登录缓存";
});

const rows = computed(() => {
  const workspace = selected.value;
  if (!workspace) return [];
  return courseRows(workspace).map((row) => ({
    ...row,
    mission: missionState(row.course, row.course.progress_pending ?? workspace.account.syncing),
  }));
});
const verifying = computed(() => Boolean(selected.value?.account.session?.fetching || verifyBusy.value));
const syncing = computed(() => Boolean(selected.value?.account.syncing || state.busy.has("sync-" + selectedId.value)));

async function verifyLogin() {
  if (!selected.value) return;
  const id = selected.value.account.id;
  verifyBusy.value = id;
  await act(
    "verify-" + id,
    () => api.accounts.session(id),
    loginNotice,
  );
  verifyBusy.value = "";
}

async function syncCourses() {
  if (!selected.value) return;
  const id = selected.value.account.id;
  await act(
    "sync-" + id,
    () => api.accounts.sync(id),
    (result: { started: boolean; reason: string }) =>
      result.started ? "已开始同步课程" : result.reason || "同步没有开始",
  );
}

async function openChaoxing() {
  if (!selected.value) return;
  const id = selected.value.account.id;
  openBusy.value = id;
  try {
    const result = await api.accounts.openChaoxing(id);
    toast.success(result.note || "已在浏览器中打开学习通");
  } catch (error) {
    toast.error(describeError(error));
  } finally {
    openBusy.value = "";
  }
}

async function openVerifyWindow() {
  const bridge = desktopBridge();
  if (!bridge || !selected.value) return;
  const { account } = selected.value;
  if (!account.session?.has_session) {
    toast.warning("请先点「验证登录」，确认当前账号后再打开验证窗");
    return;
  }
  openBusy.value = account.id;
  try {
    const { items, revision } = await api.accounts.sessionCookies(account.id);
    if (selected.value?.account.id !== account.id) return;
    const opened = await bridge.openVerify({ accountId: account.id, cookies: items, revision });
    if (!opened && selected.value?.account.id === account.id) {
      toast.warning("应用内验证窗没有打开，可用「打开学习通」在浏览器中继续");
    }
  } catch (error) {
    toast.error(describeError(error));
  } finally {
    openBusy.value = "";
  }
}

async function verifyAndSync() {
  if (!selected.value || verifying.value || syncing.value) return;
  const id = selected.value.account.id;
  verifyBusy.value = id;
  try {
    await act("sync-" + id, () => verifyAndSyncAccount(id), (result) =>
      result.auto_sync ? loginNotice(result) : "登录验证通过，已开始同步课程",
    );
  } finally {
    verifyBusy.value = "";
  }
}
</script>

<template>
  <div class="stack" style="gap: 16px">
    <Callout v-if="loadError" level="error" title="课程读取失败">
      <span>{{ loadError }}</span>
      <template #actions>
        <button class="btn sm secondary" @click="load">重试</button>
      </template>
    </Callout>

    <div v-if="loading && !workspaces.length" class="loading-inline" style="padding: 24px">
      <span class="loading-dot" />正在读取账号与课程…
    </div>

    <EmptyState
      v-else-if="!workspaces.length"
      title="还没有账号"
      hint="先在「账号」页添加学习通账号，验证登录并同步课程后，这里会列出每门课程的任务点与任务。"
    >
      <template #icon><Users :size="20" /></template>
      <button class="btn primary" @click="navigate('accounts')">去添加账号</button>
    </EmptyState>

    <div v-else class="split">
      <!-- 账号栏 -->
      <aside class="rail" aria-label="账号列表">
        <button
          v-for="item in workspaces"
          :key="item.account.id"
          class="rail-item"
          :class="{ on: item.account.id === selectedId }"
          @click="selectedId = item.account.id"
        >
          <span
            class="dot"
            :style="{
              width: '7px',
              height: '7px',
              borderRadius: '50%',
              flex: 'none',
              background:
                item.account.login_state === 'ok'
                  ? 'var(--success)'
                  : item.account.login_state === 'failed'
                    ? 'var(--danger)'
                    : 'var(--text-muted)',
            }"
          />
          <div class="rail-main">
            <div class="rail-name">
              {{ accountTitle(item.account) }}
              <span v-if="!item.account.enabled" class="pill tone-muted">停用</span>
            </div>
            <div class="rail-sub">
              {{ item.courses.length }} 门课程
              <template v-if="item.counts.active || item.counts.pending || item.counts.paused">
                · {{ item.counts.active + item.counts.pending + item.counts.paused }} 个任务
              </template>
              <template v-if="item.account.syncing">· {{ syncText(item.account) }}</template>
            </div>
          </div>
        </button>
      </aside>

      <!-- 课程面板 -->
      <div v-if="selected" class="stack" style="gap: 14px">
        <div class="card">
          <div class="card-head" style="gap: 12px; flex-wrap: wrap">
            <GraduationCap :size="16" />
            <h2>{{ accountTitle(selected.account) }}</h2>
            <StatusPill
              :tone="loginState(selected.account).tone"
              :label="loginState(selected.account).text"
            />
            <span class="small muted">{{ selected.account.username_masked }}</span>
            <span class="divider vertical" />
            <span class="small muted">
              {{ selected.courses.length }} 门课程 · 开放课程任务点 {{ totals.fn }}/{{ totals.all || "—" }}
            </span>
            <div class="right row wrap course-actions">
              <button
                class="btn sm secondary"
                :disabled="verifying || syncing"
                @click="verifyLogin"
              >
                <Loader2
                  v-if="verifyBusy === selected.account.id || selected.account.session?.fetching"
                  :size="13"
                  class="spin"
                />
                <LogIn v-else :size="13" />验证登录
              </button>
              <button class="btn sm secondary" :disabled="verifying || syncing" @click="syncCourses">
                <RefreshCw :size="13" :class="{ spin: selected.account.syncing }" />同步课程
              </button>
              <button class="btn sm ghost" :disabled="openBusy === selected.account.id" @click="openChaoxing">
                <ExternalLink :size="13" />打开学习通
              </button>
              <button
                class="btn sm primary"
                :disabled="!selected.account.enabled"
                @click="openCreate({ accountId: selected.account.id })"
              >
                <Plus :size="13" />新建任务
              </button>
            </div>
          </div>
          <div class="card-body small" style="padding-top: 10px; padding-bottom: 10px">
            <div class="row wrap" style="gap: 12px">
              <span class="muted">上次同步：{{ shortStamp(selected.account.last_sync_at) }}</span>
              <span v-if="selected.account.display_name && selected.account.display_name !== accountTitle(selected.account)" class="muted">
                平台昵称：{{ selected.account.display_name }}
              </span>
              <span v-if="sessionText" class="muted">· {{ sessionText }}</span>
              <span v-if="selected.account.syncing" class="small" role="status">{{ syncText(selected.account) }}</span>
              <span v-else-if="selected.account.last_sync_status === 'failed'" class="error-ink">
                上次同步失败，{{ selected.account.last_sync_error || selected.account.last_error || "原因未知" }}
              </span>
              <span v-else-if="selected.account.last_sync_status === 'partial'" class="warning-ink">
                {{ selected.account.last_sync_error || "部分课程进度未更新" }}
              </span>
              <span class="muted">点「同步课程」可重新查询全部开放课程。</span>
            </div>
          </div>
        </div>

        <Callout v-if="selected.account.login_state === 'failed'" level="error" title="这个账号登录失败">
          <span>
            {{ selected.account.last_error || "登录失败，原因没有记录" }}
            登录失败时任务会在开始时停下；请核对密码后点「验证登录」。
          </span>
          <template #actions>
            <button class="btn sm primary" :disabled="verifying || syncing" @click="verifyLogin">重新验证登录</button>
            <button class="btn sm secondary" @click="navigate('accounts')">管理账号</button>
          </template>
        </Callout>

        <div v-if="!selected.courses.length" class="card">
          <EmptyState
            :title="selected.account.syncing || selected.account.session?.fetching ? '正在读取账号与课程…' : '这个账号还没有课程'"
            hint="验证登录后会自动读取课程。已有登录记录时，也可以直接同步课程。"
          >
            <template #icon><CloudDownload :size="20" /></template>
            <button class="btn primary" :disabled="verifying || syncing" @click="verifyAndSync">
              {{ verifyBusy === selected.account.id ? "正在验证登录…" : "验证并同步" }}
            </button>
            <button class="btn secondary" :disabled="verifying || syncing" @click="syncCourses">只同步课程</button>
          </EmptyState>
        </div>

        <div v-else class="card">
          <div class="card-head">
            <ListChecks :size="15" />
            <h2>课程</h2>
            <span class="card-caption">每门课程的任务点进度与最近任务；点击任务查看详情</span>
          </div>
          <div class="table-wrap">
            <table class="table course-table responsive-table">
              <thead>
                <tr>
                  <th class="course-name">课程</th>
                  <th class="course-progress">任务点</th>
                  <th>最近任务</th>
                  <th class="course-operation"></th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="{ course, mission, entries, hidden } in rows" :key="course.course_id + ':' + course.class_id">
                  <td>
                    <span class="cell-main">{{ course.name }}</span>
                    <span class="cell-sub">
                      {{ course.author || "—" }}<template v-if="course.class_id"> · 班级 {{ course.class_id }}</template>
                    </span>
                  </td>
                  <td>
                    <template v-if="course.mission_all > 0">
                      <div class="row between small muted">
                        <span class="num">{{ course.mission_fn }} / {{ course.mission_all }}</span>
                        <span>{{ mission.percent }}%</span>
                      </div>
                      <ProgressBar
                        :percent="mission.percent"
                        :tone="mission.tone === 'pending' ? 'warning' : mission.tone === 'ok' ? 'success' : 'muted'"
                        thin
                        style="margin-top: 4px"
                      />
                    </template>
                    <span
                      class="cell-sub"
                      :class="{ 'warning-ink': course.if_open && course.progress_stale && !course.progress_pending }"
                    >
                      {{ mission.tone === "muted" ? mission.text : mission.pending ? `待完成 ${mission.pending} 项` : "任务点已完成" }}
                    </span>
                  </td>
                  <td>
                    <div class="row wrap" style="gap: 6px">
                      <button
                        v-for="entry in entries"
                        :key="entry.key"
                        class="task-chip"
                        :title="entry.id ? '查看任务详情' : '这个功能还没有任务'"
                        :disabled="!entry.id"
                        @click="entry.id && openTaskDetail(entry.id)"
                      >
                        <span>{{ featureLabel(entry.key) }}</span>
                        <StatusPill v-if="entry.status" :status="entry.status" :dot="false" />
                        <span v-else class="tiny muted">{{ course.task_history ? "未创建" : "暂无记录" }}</span>
                        <span
                          v-if="entry.percent != null"
                          class="tiny muted num"
                        >
                          {{ entry.percent }}%
                        </span>
                      </button>
                    </div>
                    <span v-if="hidden > 0" class="cell-sub">
                      还有 {{ hidden }} 条历史记录
                    </span>
                  </td>
                  <td>
                    <button
                      class="btn sm secondary"
                      :disabled="!course.if_open || !selected.account.enabled"
                      :title="!course.if_open ? '课程已关闭，不能创建任务' : ''"
                      @click="
                        openCreate({
                          accountId: selected.account.id,
                          courseId: course.course_id,
                          classId: course.class_id,
                        })
                      "
                    >
                      <Plus :size="13" />创建任务
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <div class="row small muted">
          <BookOpen :size="13" />
          <span>任务点数字来自平台同步；做任务时以平台为准。课程任务点、独立作业、独立考试分别创建任务。</span>
          <button v-if="desktopBridge()" class="btn link small right" :disabled="Boolean(openBusy) || !selected.account.enabled" @click="openVerifyWindow">
            在应用内打开学习通（可捕获考试地址）
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.course-table {
  table-layout: fixed;
}
.task-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  white-space: nowrap;
  padding: 3px 8px;
  border: 1px solid var(--border);
  border-radius: var(--r-sm);
  background: var(--surface);
  color: var(--text-secondary);
  font-size: var(--fs-xs);
}
.task-chip:hover:not(:disabled) {
  border-color: var(--accent);
  background: var(--accent-soft);
}
.task-chip:disabled {
  border-color: transparent;
  background: var(--surface-muted);
  color: var(--text-muted);
  cursor: default;
}
.course-name { width: 22%; }
.course-progress { width: 23%; }
.course-operation { width: 138px; }
@container page (max-width: 779px) {
  .course-actions { margin-left: 0; }
  .course-table tbody tr {
    grid-template-columns: minmax(0, 1fr) auto;
  }
  .course-table td:nth-child(2),
  .course-table td:nth-child(3) { grid-column: 1 / -1; }
  .course-table td:last-child { grid-area: 1 / 2; }
}
</style>
