<script setup lang="ts">
import { computed, ref } from "vue";
import {
  AlertTriangle,
  ExternalLink,
  KeyRound,
  Loader2,
  LogIn,
  Pencil,
  Plus,
  RefreshCw,
  ShieldCheck,
  Trash2,
  Users,
} from "lucide-vue-next";
import { api, describeError } from "../api";
import { accountTitle, loginNotice, syncText } from "../services/accountSync";
import { act, refresh, state } from "../store";
import { toast } from "../services/toast";
import { confirm } from "../services/confirm";
import { date, loginState, shortStamp } from "../format";
import AccountDialog from "../components/account/AccountDialog.vue";
import Callout from "../components/ui/Callout.vue";
import EmptyState from "../components/ui/EmptyState.vue";
import StatusPill from "../components/ui/StatusPill.vue";
import type { Account } from "../types";

const dialogOpen = ref(false);
const editing = ref<Account | null>(null);

const accounts = computed(() => state.accounts);
const storage = computed(() => state.accountsStorage);
const verifyBusy = ref("");
const openBusy = ref("");

function addAccount() {
  editing.value = null;
  dialogOpen.value = true;
}

function editAccount(account: Account) {
  editing.value = account;
  dialogOpen.value = true;
}

async function verifyLogin(account: Account) {
  verifyBusy.value = account.id;
  await act(
    "verify-" + account.id,
    () => api.accounts.session(account.id),
    loginNotice,
  );
  verifyBusy.value = "";
}

async function syncCourses(account: Account) {
  await act(
    "sync-" + account.id,
    () => api.accounts.sync(account.id),
    (result: { started: boolean; reason: string }) =>
      result.started ? "已开始同步课程" : result.reason || "同步没有开始",
  );
}

async function openChaoxing(account: Account) {
  openBusy.value = account.id;
  try {
    const result = await api.accounts.openChaoxing(account.id);
    toast.success(result.note || "已在浏览器中打开学习通");
  } catch (error) {
    toast.error(describeError(error));
  } finally {
    openBusy.value = "";
  }
}

async function dropSession(account: Account) {
  const ok = await confirm({
    title: "清除登录缓存",
    message: `将删除「${account.label || account.username_masked}」在本机保存的学习通登录 Cookie。下次做任务需要重新登录。`,
    confirmText: "清除缓存",
    danger: true,
  });
  if (!ok) return;
  await act("drop-session-" + account.id, () => api.accounts.dropSession(account.id), "已清除登录缓存");
}

async function toggleEnabled(account: Account, enabled: boolean) {
  await act(
    "toggle-" + account.id,
    () => api.accounts.update(account.id, { enabled }),
    (result) => result.login_error || (enabled ? (result.login_started ? "已启用，正在验证并同步课程" : "已启用这个账号") : "已停用这个账号（不会再为它创建任务）"),
  );
}

async function remove(account: Account) {
  const ok = await confirm({
    title: "删除账号",
    message: `将删除「${account.label || account.username_masked}」及其登录信息。已创建的历史任务记录会保留，但不再能重新执行这个账号的任务。`,
    confirmText: "删除账号",
    danger: true,
  });
  if (!ok) return;
  await act("delete-" + account.id, () => api.accounts.remove(account.id), "账号已删除");
}

async function recover() {
  const ok = await confirm({
    title: "从备份恢复账号",
    message: "将用最近的完好备份覆盖损坏的账号文件；损坏的文件会另存保留，方便事后人工找回。",
    confirmText: "从备份恢复",
  });
  if (!ok) return;
  await act("accounts-recover", () => api.accounts.recover(), "已从备份恢复账号列表");
}

const sessionText = (account: Account): string => {
  const session = account.session || {};
  if (session.fetching) return "正在获取会话…";
  if (session.has_session) {
    return session.fresh
      ? `已保存（${date(session.saved_at)}）`
      : `可能过期（${date(session.saved_at)}）`;
  }
  return "未保存";
};

const lastResult = (account: Account): string => {
  const result = account.session?.last_result;
  if (!result || !result.message) return "";
  return String(result.message);
};
</script>

<template>
  <div class="stack" style="gap: 16px">
    <Callout v-if="storage && !storage.ok" level="error" title="账号文件已损坏">
      <span>{{ storage.problem }}</span>
      <span class="small">
        账号的新增、修改与删除已暂停；历史任务、课程缓存与答题缓存不受影响。
      </span>
      <template #actions>
        <button v-if="storage.backup_available" class="btn sm primary" @click="recover">
          从备份恢复（{{ storage.backup_at }}，含 {{ storage.backup_accounts }} 个账号）
        </button>
        <button class="btn sm secondary" @click="refresh">刷新状态</button>
      </template>
    </Callout>

    <div class="row between wrap accounts-toolbar">
      <div class="row" style="gap: 8px">
        <Users :size="17" />
        <span class="small muted">
          共 {{ accounts.length }} 个
          <template v-if="accounts.length">
            · 已验证 {{ accounts.filter((item) => item.login_state === 'ok').length }}
            · 登录失败 {{ accounts.filter((item) => item.login_state === 'failed').length }}
          </template>
        </span>
      </div>
      <div class="row">
        <button class="btn sm secondary" :disabled="state.busy.has('accounts-refresh')" @click="refresh">
          <RefreshCw :size="13" />刷新
        </button>
        <button class="btn sm primary" @click="addAccount">
          <Plus :size="13" />添加账号
        </button>
      </div>
    </div>

    <div v-if="!accounts.length" class="card">
      <EmptyState
        title="还没有学习通账号"
        hint="添加并启用账号后，课舟会自动验证登录、读取昵称和同步课程。"
      >
        <template #icon><Users :size="20" /></template>
        <button class="btn primary" @click="addAccount">添加第一个账号</button>
      </EmptyState>
    </div>

    <div v-else class="card">
      <div class="table-wrap">
        <table class="table account-table responsive-table">
          <thead>
            <tr>
              <th>账号</th>
              <th>登录状态</th>
              <th>课程</th>
              <th>登录缓存</th>
              <th>启用</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="account in accounts" :key="account.id">
              <td>
                <span class="cell-main">{{ accountTitle(account) }}</span>
                <span class="cell-sub">{{ account.username_masked || account.username }}</span>
                <span v-if="account.display_name && account.display_name !== accountTitle(account)" class="cell-sub">
                  平台昵称：{{ account.display_name }}
                </span>
              </td>
              <td>
                <StatusPill :tone="loginState(account).tone" :label="loginState(account).text" />
                <span v-if="loginState(account).reason" class="cell-sub">{{ loginState(account).reason }}</span>
                <span v-if="lastResult(account)" class="cell-sub">{{ lastResult(account) }}</span>
                <span v-if="account.last_login_at" class="cell-sub">
                  上次 {{ shortStamp(account.last_login_at) }}
                </span>
              </td>
              <td class="course-total">
                <span class="num">{{ account.course_count }}</span>
                <span class="cell-sub">
                  <span v-if="account.syncing" role="status">{{ syncText(account) }}</span>
                  <template v-else-if="account.last_sync_status === 'ok'">
                    已同步 {{ shortStamp(account.last_sync_at) }}
                  </template>
                  <span v-else-if="account.last_sync_status === 'partial'" class="warning-ink" :title="account.last_sync_error">
                    部分进度未更新
                  </span>
                  <template v-else-if="account.last_sync_status === 'failed'">同步失败</template>
                  <template v-else>还没有同步</template>
                </span>
              </td>
              <td class="session-status">
                <span class="small">{{ sessionText(account) }}</span>
                <button
                  v-if="account.session?.has_session"
                  class="btn link tiny"
                  style="margin-top: 2px; display: block"
                  @click="dropSession(account)"
                >
                  清除缓存
                </button>
              </td>
              <td>
                <label class="switch">
                  <input
                    type="checkbox"
                    :checked="account.enabled"
                    @change="toggleEnabled(account, ($event.target as HTMLInputElement).checked)"
                  />
                  <span class="track" />
                  <span class="switch-hint">{{ account.enabled ? "启用中" : "已停用" }}</span>
                </label>
              </td>
              <td>
                <div class="row wrap" style="gap: 6px">
                  <button
                    class="btn sm secondary"
                    :disabled="Boolean(account.session?.fetching) || Boolean(verifyBusy) || account.syncing"
                    @click="verifyLogin(account)"
                  >
                    <Loader2 v-if="account.session?.fetching || verifyBusy === account.id" :size="13" class="spin" />
                    <LogIn v-else :size="13" />验证登录
                  </button>
                  <button class="btn sm secondary" :disabled="account.syncing || account.session?.fetching || state.busy.has('sync-' + account.id)" @click="syncCourses(account)">
                    <RefreshCw :size="13" :class="{ spin: account.syncing }" />同步课程
                  </button>
                  <button
                    class="btn sm ghost"
                    :disabled="openBusy === account.id"
                    title="在本机打开一个浏览器窗口（已注入登录态）"
                    @click="openChaoxing(account)"
                  >
                    <ExternalLink :size="13" />打开学习通
                  </button>
                  <button class="icon-btn" title="编辑账号" aria-label="编辑账号" @click="editAccount(account)">
                    <Pencil :size="14" />
                  </button>
                  <button class="icon-btn danger" title="删除账号" aria-label="删除账号" @click="remove(account)">
                    <Trash2 :size="14" />
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <div class="grid-3 small muted">
      <div class="row" style="align-items: flex-start; gap: 6px">
        <KeyRound :size="14" />
        <span>账号密码只保存在本机 data/accounts.json（明文），不会上传到任何服务器。</span>
      </div>
      <div class="row" style="align-items: flex-start; gap: 6px">
        <ShieldCheck :size="14" />
        <span>「验证登录」只用账号密码换取登录态，不做任何刷课动作。</span>
      </div>
      <div class="row" style="align-items: flex-start; gap: 6px">
        <AlertTriangle :size="14" />
        <span>平台要求人机验证时任务会安全停止，本程序不会尝试绕过。</span>
      </div>
    </div>

    <AccountDialog v-if="dialogOpen" :account="editing" @close="dialogOpen = false" />
  </div>
</template>

<style scoped>
.account-table {
  table-layout: fixed;
  overflow-wrap: anywhere;
}
.account-table th:first-child { width: 18%; }
.account-table th:nth-child(2) { width: 18%; }
.account-table th:nth-child(3) { width: 16%; }
.account-table th:nth-child(5) { width: 128px; }
.account-table th:last-child { width: 254px; }
.account-table .switch { white-space: nowrap; }
@container page (max-width: 965px) {
  .account-table :is(th, td) {
    padding-inline: 10px;
  }
  .account-table th:nth-child(5) { width: 108px; }
  .account-table th:last-child { width: 220px; }
}
@container page (max-width: 779px) {
  .account-table tbody tr {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    align-items: start;
  }
  .account-table td:nth-child(5) { grid-area: 1 / 2; justify-self: end; }
  .account-table td:nth-child(2), .account-table td:last-child {
    grid-column: 1 / -1;
  }
  .course-total::before, .session-status::before {
    color: var(--text-muted);
    font-size: var(--fs-sm);
  }
  .course-total::before { content: "课程　"; }
  .session-status::before { content: "登录缓存　"; }
  .account-table td:last-child .row { justify-content: flex-start; }
}
</style>
