// vue-router hash 模式路由表（6 个主页面 + 迷你监控子窗）。
// 旧路由 /progress 与 /completed 分别重定向到「课程」与「任务」，避免旧链接 404。
import { createRouter, createWebHashHistory, type RouteRecordRaw } from "vue-router";
import OverviewView from "./views/OverviewView.vue";
import CoursesView from "./views/CoursesView.vue";
import TasksView from "./views/TasksView.vue";
import AccountsView from "./views/AccountsView.vue";
import BankView from "./views/BankView.vue";
import SettingsView from "./views/SettingsView.vue";

const routes: RouteRecordRaw[] = [
  { path: "/", redirect: "/overview" },
  {
    path: "/overview",
    name: "overview",
    component: OverviewView,
    meta: { title: "总览", description: "需要处理什么、正在跑什么、今天做成了什么。" },
  },
  {
    path: "/courses",
    name: "courses",
    component: CoursesView,
    meta: {
      title: "课程",
      description: "按账号查看课程任务点与最近任务，从这里为课程创建任务。",
    },
  },
  {
    path: "/tasks",
    name: "tasks",
    component: TasksView,
    meta: {
      title: "任务",
      description: "全部任务在这里：进行中、需要处理、已结束，可批量暂停/继续/停止/重新执行。",
    },
  },
  {
    path: "/accounts",
    name: "accounts",
    component: AccountsView,
    meta: { title: "账号", description: "添加账号、验证登录、同步课程与登录缓存。" },
  },
  {
    path: "/bank",
    name: "bank",
    component: BankView,
    meta: { title: "答题缓存", description: "做过的题不再重复调用 AI；可搜索、导入与清理。" },
  },
  {
    path: "/settings",
    name: "settings",
    component: SettingsView,
    meta: { title: "设置", description: "AI 服务、学习方式、调度、存储、通知与环境自检。" },
  },
  { path: "/progress", redirect: (to) => ({ name: "courses", query: to.query }) },
  { path: "/completed", redirect: (to) => ({ name: "tasks", query: { tab: "done", ...to.query } }) },
  {
    path: "/mini",
    name: "mini",
    component: () => import("./views/MiniView.vue"),
    meta: { title: "迷你监控" },
  },
];

export const router = createRouter({
  history: createWebHashHistory(),
  routes,
});
