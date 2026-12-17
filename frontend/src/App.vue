<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { RouterView, useRoute } from "vue-router";
import {
  BookOpen,
  PanelLeftClose,
  PanelLeftOpen,
  CircleHelp,
  Database,
  LayoutDashboard,
  ListTodo,
  Moon,
  Monitor,
  Plus,
  RefreshCw,
  Settings,
  Sun,
  Users,
} from "lucide-vue-next";
import { api, describeError } from "./api";
import { capturedExamPrefill } from "./catalog";
import {
  closeCreate,
  initialize,
  navigate,
  openCreate,
  refresh,
  state,
  teardown,
} from "./store";
import { attentionCounts, engineTotals } from "./overview";
import { cycleTheme, initTheme, themeMode } from "./services/theme";
import { handleEscape, modalState } from "./services/modal";
import { desktopBridge, onDesktopVerifyCaptured } from "./desktop";
import { toast } from "./services/toast";
import TaskDetail from "./components/task/TaskDetail.vue";
import TaskCreateDialog from "./components/task/TaskCreateDialog.vue";
import RunningBar from "./components/task/RunningBar.vue";
import ConfirmHost from "./components/ui/ConfirmHost.vue";
import ToastHost from "./components/ui/ToastHost.vue";
import type { DesktopVerifyCaptured, View } from "./types";

const route = useRoute();
const isMini = computed(() => route.name === "mini");
const isOverview = computed(() => route.name === "overview");
const title = computed(() => String(route.meta.title || "课舟"));
const description = computed(() => String(route.meta.description || ""));

const COLLAPSE_KEY = "courseark.sidebar.collapsed";
const collapsed = ref(false);
try {
  collapsed.value = localStorage.getItem(COLLAPSE_KEY) === "1";
} catch {
  collapsed.value = false;
}

function toggleSidebar() {
  collapsed.value = !collapsed.value;
  try {
    localStorage.setItem(COLLAPSE_KEY, collapsed.value ? "1" : "0");
  } catch {
    /* 只影响本次会话 */
  }
}

const navItems = [
  { key: "overview" as View, label: "总览", icon: LayoutDashboard },
  { key: "courses" as View, label: "课程", icon: BookOpen },
  { key: "tasks" as View, label: "任务", icon: ListTodo },
  { key: "accounts" as View, label: "账号", icon: Users },
  { key: "bank" as View, label: "答题缓存", icon: Database },
  { key: "settings" as View, label: "设置", icon: Settings },
];

const attention = computed(() => attentionCounts(state.overview));
const activeCount = computed(() => {
  const tasks = state.overview?.tasks;
  return (tasks?.active || 0) + (tasks?.paused || 0) + (tasks?.pending || 0);
});
const loginFailed = computed(() => state.overview?.accounts?.login_failed || 0);

function badgeFor(key: View): { text: string; cls: string } | null {
  if (key === "overview" && attention.value.total) {
    return { text: String(attention.value.total), cls: attention.value.errors ? "danger" : "warn" };
  }
  if (key === "tasks" && activeCount.value) {
    return { text: String(activeCount.value), cls: "" };
  }
  if (key === "accounts" && loginFailed.value) {
    return { text: String(loginFailed.value), cls: "danger" };
  }
  return null;
}

const port = computed(() => Number(state.settings.server?.port) || 8848);
const engine = computed(() => engineTotals(state.overview, []));

const showNewTask = computed(() => ["overview", "courses"].includes(String(route.name)));

const themeIcon = computed(() =>
  themeMode.value === "light" ? Sun : themeMode.value === "dark" ? Moon : Monitor,
);
const themeLabel = computed(() =>
  themeMode.value === "auto" ? "跟随系统" : themeMode.value === "dark" ? "深色" : "浅色",
);

function onKeydown(event: KeyboardEvent) {
  if (event.key !== "Escape") return;
  if (handleEscape()) event.preventDefault();
}

// 主窗只保留仍有登录缓存的启用账号所对应的验证窗。
watch(
  () => state.accounts.filter((account) => account.enabled && account.session?.has_session)
    .map((account) => account.id).sort().join(","),
  (ids) => {
    if (!isMini.value) void desktopBridge()?.retainVerify(ids ? ids.split(",") : []).catch(() => {
      toast.warning("未能更新验证窗状态，请手动关闭旧窗口");
    });
  },
);

let unsubscribeVerify: (() => void) | undefined;

async function handleVerifyCaptured(data: DesktopVerifyCaptured) {
  const prefill = capturedExamPrefill(data.accountId, data.url);
  if (!prefill || !data.cookies.length) {
    toast.warning("未能核对答题页或登录会话，请重新验证登录");
    return;
  }
  try {
    const saved = await api.accounts.saveSessionCookies(data.accountId, data.cookies, data.revision);
    if (!unsubscribeVerify) return;
    prefill.sessionRevision = saved.revision;
    void refresh();
    toast.success("已核对考试答题页和登录账号", {
      detail: "点击下方按钮，将地址带入对应账号和班级",
      duration: 20000,
      action: {
        label: "创建考试任务",
        run: () => {
          if (state.createPrefill) {
            toast.warning("已有任务正在编辑，请关闭后重新打开验证窗");
            return;
          }
          openCreate(prefill);
        },
      },
    });
  } catch (error) {
    toast.warning("验证结果未保存", { detail: describeError(error) });
  }
}

onMounted(() => {
  initTheme();
  // 仅主页面打开触发一次。迷你监控窗和页面切换不发起额外同步。
  if (!isMini.value) void api.accounts.syncOnOpen().catch(() => undefined);
  void initialize();
  window.addEventListener("keydown", onKeydown);
  unsubscribeVerify = onDesktopVerifyCaptured(handleVerifyCaptured);
});

onUnmounted(() => {
  unsubscribeVerify?.();
  unsubscribeVerify = undefined;
  window.removeEventListener("keydown", onKeydown);
  teardown();
});
</script>

<template>
  <!-- 迷你监控子窗：#/mini 只渲染监控面板（Electron 以小窗加载） -->
  <RouterView v-if="isMini" />

  <div v-else style="height: 100%">
    <div class="shell" :class="{ collapsed }" :inert="modalState.count > 0">
      <aside class="sidebar">
        <a class="brand" aria-label="课舟 CourseArk" href="#/overview" @click.prevent="navigate('overview')">
          <span class="brand-mark" aria-hidden="true">
            <svg viewBox="0 0 32 32" fill="currentColor">
              <path d="M14.5 3.4 4.6 19.2 15 17V3.6c0-.35-.3-.5-.5-.2Z"  />
              <path d="M17.1 5.5V17l10.2 2.2L17.6 5.4c-.2-.3-.5-.2-.5.1Z" />
              <path d="m2.4 22 13.1-2.8q.5-.1 1 0L29.6 22l-5.1 5q-.9.9-2.2.9H9.7q-1.3 0-2.2-.9Z" />
            </svg>
          </span>
          <span class="brand-copy">
            <b>课舟</b>
            <small>CourseArk</small>
          </span>
        </a>

        <nav class="nav" aria-label="主要导航">
          <button
            v-for="item in navItems"
            :key="item.key"
            class="nav-item"
            :aria-label="item.label"
            :title="item.label"
            :class="{ on: route.name === item.key }"
            :aria-current="route.name === item.key ? 'page' : undefined"
            @click="navigate(item.key)"
          >
            <component :is="item.icon" :size="20" :stroke-width="1.85" />
            <span>{{ item.label }}</span>
            <span v-if="badgeFor(item.key)" class="nav-badge" :class="badgeFor(item.key)!.cls">
              {{ badgeFor(item.key)!.text }}
            </span>
          </button>
        </nav>

        <div class="sidebar-foot">
          <div class="sidebar-status" :title="state.online ? '本机服务运行中' : '正在连接本机服务…'">
            <span class="dot" :class="{ off: !state.online }" />
            <div class="copy">
              <b>{{ state.online ? "本机服务运行中" : "正在连接本机服务…" }}</b>
              <small v-if="state.online">
                {{ engine.running }} 运行 · {{ engine.paused }} 暂停 · :{{ port }}
              </small>
              <small v-else>页面会自动重连</small>
            </div>
          </div>
          <div class="sidebar-tools">
            <button
              class="icon-btn"
              :title="`主题：${themeLabel}（点击切换）`"
              aria-label="切换主题"
              @click="cycleTheme()"
            >
              <component :is="themeIcon" :size="18" /><span class="btn-label">{{ themeLabel }}</span>
            </button>
            <button
              class="icon-btn"
              :title="collapsed ? '展开侧栏' : '收起侧栏'"
              :aria-label="collapsed ? '展开侧栏' : '收起侧栏'"
              @click="toggleSidebar"
            >
              <PanelLeftOpen v-if="collapsed" :size="18" />
              <PanelLeftClose v-else :size="18" />
            </button>
          </div>
        </div>
      </aside>

      <main class="workspace">
        <header class="topbar">
          <div class="topbar-title">
            <h1>{{ title }}</h1>
            <p v-if="!isOverview">{{ description }}</p>
          </div>
          <div class="topbar-actions">
            <button class="icon-btn" aria-label="刷新数据" title="刷新数据" @click="refresh">
              <RefreshCw :size="17" />
            </button>
            <button v-if="showNewTask" class="btn primary" @click="openCreate()">
              <Plus :size="18" />新建任务
            </button>
          </div>
        </header>

        <div class="page">
          <div v-if="!state.online" class="offline-banner">
            <span class="loading-dot" />
            <span class="grow">
              无法连接本机服务，界面上的数据可能不是最新的。请确认程序仍在运行；若刚启动，稍等几秒会自动重连。
            </span>
            <button class="btn sm secondary" @click="refresh">立即重试</button>
          </div>

          <div v-if="!state.ready" class="loading-inline" style="padding: 40px; justify-content: center">
            <span class="loading-dot" />正在读取本机数据…
          </div>

          <RouterView v-else v-slot="{ Component }">
            <component :is="Component" />
          </RouterView>

          <footer class="page-foot row tiny muted">
            <CircleHelp :size="12" />
            课舟 CourseArk · 数据只保存在本机 · 平台要求验证时任务会安全停止
          </footer>
        </div>

        <RunningBar v-if="!isOverview" />
      </main>
    </div>

    <TaskDetail v-if="state.detailTaskId" />
    <TaskCreateDialog v-if="state.createPrefill !== null" @close="closeCreate" />
    <ToastHost />
    <ConfirmHost />
  </div>
</template>
