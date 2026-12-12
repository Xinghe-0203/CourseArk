<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import {
  Database,
  Layers,
  Target,
  Download,
  Search,
  ShieldAlert,
  Trash2,
  Upload,
} from "lucide-vue-next";
import { api, describeError } from "../api";
import { useLiveRefresh } from "../store";
import { toast } from "../services/toast";
import { confirm } from "../services/confirm";
import { date } from "../format";
import Callout from "../components/ui/Callout.vue";
import EmptyState from "../components/ui/EmptyState.vue";
import Pagination from "../components/ui/Pagination.vue";
import ImportDialog from "../components/bank/ImportDialog.vue";
import type { BankItem, BankStats } from "../types";

const stats = ref<BankStats | null>(null);
const items = ref<BankItem[]>([]);
const total = ref(0);
const keyword = ref("");
const questionType = ref("");
const offset = ref(0);
const loading = ref(false);
const error = ref("");
const importOpen = ref(false);

const LIMIT = 20;

let searchTimer: ReturnType<typeof setTimeout> | undefined;

async function loadStats() {
  try {
    stats.value = await api.bank.stats();
  } catch (exc) {
    error.value = describeError(exc);
  }
}

async function loadItems() {
  loading.value = true;
  try {
    const data = await api.bank.search({
      q: keyword.value.trim() || undefined,
      question_type: questionType.value || undefined,
      limit: LIMIT,
      offset: offset.value,
    });
    items.value = data.items;
    total.value = data.total;
    error.value = "";
  } catch (exc) {
    error.value = describeError(exc);
  } finally {
    loading.value = false;
  }
}

useLiveRefresh(() => {
  void loadStats();
  void loadItems();
}, 30000);

function onSearch() {
  if (searchTimer) clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    offset.value = 0;
    void loadItems();
  }, 350);
}

watch(questionType, () => {
  offset.value = 0;
  void loadItems();
});

function changePage(next: number) {
  offset.value = next;
  void loadItems();
}

const types = computed(() => stats.value?.by_type || []);

const suspicious = computed(() => Number(stats.value?.suspicious || 0));

const hitRate = computed(() => {
  const rate = Number(stats.value?.hit_rate || 0);
  return stats.value?.lookups ? `${Math.round(rate * 100)}%` : "—";
});

async function removeItem(item: BankItem) {
  const ok = await confirm({
    title: "删除这条缓存",
    message: "删除后，下次遇到同一道题会重新作答（可能再次调用 AI）。",
    confirmText: "删除",
    danger: true,
    details: [item.question_text.slice(0, 120)],
  });
  if (!ok) return;
  try {
    await api.bank.remove(item.hash);
    toast.success("已删除这条缓存");
    await loadStats();
    await loadItems();
  } catch (error_) {
    toast.error(describeError(error_));
  }
}

async function cleanAnomalies() {
  const ok = await confirm({
    title: "清理异常缓存",
    message: `将删除 ${suspicious.value} 条题干或答案疑似乱码的记录。这些记录在作答时本来就会被跳过。`,
    confirmText: "清理",
    danger: true,
  });
  if (!ok) return;
  try {
    const result = await api.bank.cleanAnomalies();
    toast.success(`已清理 ${result.deleted} 条异常缓存`);
    await loadStats();
    await loadItems();
  } catch (err) {
    toast.error(describeError(err));
  }
}

async function clearAll() {
  const ok = await confirm({
    title: "清空全部答题缓存",
    message: "将删除本机记住的全部答案与命中统计。此操作不可恢复。",
    confirmText: "清空",
    danger: true,
    requireText: "清空",
    details: ["源 CLI 的题库文件不会被修改；导入的数据也会一起删除。"],
  });
  if (!ok) return;
  try {
    const result = await api.bank.clear();
    toast.success(`已清空 ${result.deleted} 条缓存`);
    await loadStats();
    await loadItems();
  } catch (err) {
    toast.error(describeError(err));
  }
}

function exportBank(format: "json" | "csv") {
  window.location.href = api.bank.exportUrl(format);
}

function typeLabel(type: string): string {
  return type || "未知";
}

onMounted(() => {
  void loadStats();
});
</script>

<template>
  <div class="stack" style="gap: 16px">
    <!-- 统计 -->
    <div class="grid-4">
      <div class="stat-tile">
        <span class="stat-label"><Database :size="13" />缓存题目</span>
        <span class="stat-value">{{ stats?.total ?? 0 }}</span>
        <span class="stat-sub">最近 {{ stats?.recent_days ?? 7 }} 天新增 {{ stats?.recent_count ?? 0 }}</span>
      </div>
      <div class="stat-tile">
        <span class="stat-label"><Target />命中次数</span>
        <span class="stat-value">{{ stats?.hits ?? 0 }}</span>
        <span class="stat-sub">查询 {{ stats?.lookups ?? 0 }} 次 · 命中率 {{ hitRate }}</span>
      </div>
      <div class="stat-tile">
        <span class="stat-label"><Layers />题型分布</span>
        <span class="stat-value" style="font-size: var(--fs-lg)">
          {{ types.slice(0, 2).map((item) => `${typeLabel(item.type)} ${item.count}`).join(" · ") || "—" }}
        </span>
        <span class="stat-sub">{{ types.length }} 种题型</span>
      </div>
      <div class="stat-tile">
        <span class="stat-label"><ShieldAlert />疑似乱码</span>
        <span class="stat-value" :class="{ 'tone-warning': suspicious }">{{ suspicious }}</span>
        <span class="stat-sub">旧版字体加密残留，可一键清理</span>
      </div>
    </div>

    <Callout v-if="suspicious" class="bank-notice" level="warning" title="发现疑似乱码缓存">
      <span>
        有 {{ suspicious }} 条记录的题干或答案含字体加密残留，作答时不会使用它们；可以清理掉让界面更干净。
      </span>
      <template #actions>
        <button class="btn sm danger-quiet" @click="cleanAnomalies">清理异常缓存</button>
      </template>
    </Callout>

    <!-- 工具栏 -->
    <div class="toolbar">
      <div class="input-search">
        <Search :size="14" />
        <input
          v-model="keyword"
          class="input sm"
          type="search"
          placeholder="搜索题干内容"
          @input="onSearch"
        />
      </div>
      <select v-model="questionType" class="select" style="width: auto" aria-label="按题型筛选">
        <option value="">全部题型</option>
        <option v-for="item in types" :key="item.type" :value="item.type">
          {{ typeLabel(item.type) }}（{{ item.count }}）
        </option>
      </select>
      <div class="right row wrap">
        <button class="btn sm primary" @click="importOpen = true">
          <Upload :size="13" />导入题库
        </button>
        <button class="btn sm secondary" @click="exportBank('json')">
          <Download :size="13" />导出 JSON
        </button>
        <button class="btn sm ghost" @click="exportBank('csv')">
          <Download :size="13" />导出 CSV
        </button>
        <button class="btn sm danger-quiet" @click="clearAll">
          <Trash2 :size="13" />清空
        </button>
      </div>
    </div>

    <Callout v-if="error" level="error" title="答题缓存读取失败">
      <span>{{ error }}</span>
      <template #actions>
        <button class="btn sm secondary" @click="loadItems">重试</button>
      </template>
    </Callout>

    <!-- 列表 -->
    <div class="card">
      <div v-if="loading && !items.length" class="loading-inline" style="padding: 20px">
        <span class="loading-dot" />正在读取缓存…
      </div>
      <EmptyState
        v-else-if="!items.length"
        :title="keyword || questionType ? '没有匹配的题目' : '答题缓存还是空的'"
        :hint="
          keyword || questionType
            ? '换一个关键词或清空筛选再试。'
            : '作答并提交成功后，答案会自动记在本机；下次遇到同一题可直接复用。'
        "
      >
        <template #icon><Database :size="20" /></template>
        <button v-if="!keyword && !questionType" class="btn secondary sm" @click="importOpen = true">
          导入题库
        </button>
      </EmptyState>
      <div v-else class="table-wrap">
        <table class="table bank-table responsive-table">
          <thead>
            <tr>
              <th>题干</th>
              <th style="width: 110px">题型</th>
              <th style="width: 130px">答案</th>
              <th style="width: 90px">命中</th>
              <th style="width: 130px">更新时间</th>
              <th style="width: 50px"></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in items" :key="item.hash">
              <td>
                <span class="cell-main" style="display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden">
                  {{ item.question_text }}
                </span>
                <span v-if="item.quality && item.quality.length" class="cell-sub" style="color: var(--warning-ink)">
                  <ShieldAlert :size="11" style="vertical-align: -1px" />
                  {{ item.quality.join("；") }}
                </span>
              </td>
              <td class="small">{{ typeLabel(item.question_type) }}</td>
              <td class="mono small" data-label="答案">{{ item.answer }}</td>
              <td class="small num" data-label="命中">{{ item.hit_count ?? 1 }}</td>
              <td class="small muted">{{ date(item.created_at) }}</td>
              <td>
                <button class="icon-btn danger" title="删除这条缓存" aria-label="删除" @click="removeItem(item)">
                  <Trash2 :size="14" />
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div style="padding: 0 12px">
        <Pagination :total="total" :limit="LIMIT" :offset="offset" unit="题" @change="changePage" />
      </div>
    </div>

    <p class="tiny muted">
      答题缓存只保存在本机，用于「做过的题不再重复调用 AI」；它不包含账号信息，也不会同步到任何服务器。
    </p>

    <ImportDialog v-if="importOpen" @close="importOpen = false; loadStats(); loadItems()" />
  </div>
</template>

<style scoped>
.bank-table {
  table-layout: fixed;
  overflow-wrap: anywhere;
}
.bank-notice {
  background: var(--surface-muted);
  border-color: var(--border);
}
@container page (min-width: 780px) {
  .bank-notice :deep(.callout-body) {
    flex: 1;
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
  }
  .bank-notice :deep(.callout-actions) {
    grid-area: 1 / 2 / span 2;
    align-items: center;
    margin: 0;
  }
}
@container page (max-width: 779px) {
  .bank-table tbody tr {
    grid-template-columns: minmax(0, 1fr) auto;
  }
  .bank-table td:nth-child(3) { grid-area: 2 / 1 / 3 / -1; }
  .bank-table td:nth-child(4) { grid-area: 3 / 2; }
  .bank-table td:last-child { grid-area: 1 / 2; }
  .bank-table td:nth-child(5) { grid-column: 1 / -1; }
  td[data-label]::before {
    content: attr(data-label) "　";
    font-family: var(--font);
    color: var(--text-muted);
  }
}
</style>
