<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { Trash2 } from "lucide-vue-next";
import { api, describeError } from "../../api";
import { refresh } from "../../store";
import { toast } from "../../services/toast";
import { confirm } from "../../services/confirm";
import { date } from "../../format";
import ModalShell from "../ui/ModalShell.vue";
import type { CleanupResult } from "../../types";

const emit = defineEmits<{ (e: "close"): void }>();

const STATUS_OPTIONS = [
  { key: "succeeded", label: "已完成" },
  { key: "failed", label: "失败" },
  { key: "stopped", label: "已停止" },
  { key: "interrupted", label: "被中断" },
];

const statuses = ref<string[]>(STATUS_OPTIONS.map((item) => item.key));
const days = ref(0);
const keepLatest = ref(0);
const preview = ref<CleanupResult | null>(null);
const loading = ref(false);
const deleting = ref(false);
const error = ref("");

const statusParam = computed(() => statuses.value.join(","));
const canDelete = computed(() => (preview.value?.count || 0) > 0 && !loading.value);

async function loadPreview() {
  loading.value = true;
  error.value = "";
  try {
    preview.value = await api.tasks.cleanup({
      status: statusParam.value || undefined,
      older_than_days: days.value || undefined,
      keep_latest: keepLatest.value || undefined,
      preview: true,
    });
  } catch (exc) {
    error.value = describeError(exc);
    preview.value = null;
  } finally {
    loading.value = false;
  }
}

function toggleStatus(key: string) {
  statuses.value = statuses.value.includes(key)
    ? statuses.value.filter((item) => item !== key)
    : [...statuses.value, key];
}

async function remove() {
  if (!preview.value || !canDelete.value) return;
  const count = preview.value.count;
  const ok = await confirm({
    title: "删除历史记录",
    message: `将删除 ${count} 条已结束的任务记录（含日志与逐题明细）。进行中的任务不会受影响。`,
    confirmText: `删除 ${count} 条`,
    danger: true,
    details: [
      `范围：${statuses.value.map((key) => STATUS_OPTIONS.find((item) => item.key === key)?.label || key).join("、") || "（未选择）"}`,
      days.value ? `只看 ${days.value} 天前结束的` : "不限结束时间",
      keepLatest.value ? `每个账号保留最近 ${keepLatest.value} 条` : "不保留额外记录",
      "删除后无法恢复；答题缓存与账号不受影响。",
    ],
  });
  if (!ok) return;
  deleting.value = true;
  try {
    const result = await api.tasks.cleanup({
      status: statusParam.value || undefined,
      older_than_days: days.value || undefined,
      keep_latest: keepLatest.value || undefined,
    });
    toast.success(`已删除 ${result.deleted || 0} 条历史记录`);
    await refresh();
    emit("close");
  } catch (exc) {
    toast.error(describeError(exc));
  } finally {
    deleting.value = false;
  }
}

watch([statusParam, days, keepLatest], () => {
  void loadPreview();
});

onMounted(() => {
  void loadPreview();
});
</script>

<template>
  <ModalShell
    title="清理历史记录"
    subtitle="只删除已结束的任务；进行中的任务永远不受影响"
    size="md"
    @close="emit('close')"
  >
    <div class="stack">
      <div class="field">
        <label>要清理哪些状态</label>
        <div class="row wrap">
          <label v-for="option in STATUS_OPTIONS" :key="option.key" class="check-chip">
            <input
              class="check"
              type="checkbox"
              :checked="statuses.includes(option.key)"
              @change="toggleStatus(option.key)"
            />
            {{ option.label }}
          </label>
        </div>
      </div>

      <div class="grid-2">
        <div class="field">
          <label for="cleanup-days">结束时间范围</label>
          <select id="cleanup-days" v-model.number="days" class="select">
            <option :value="0">全部时间</option>
            <option :value="7">7 天前结束的</option>
            <option :value="30">30 天前结束的</option>
            <option :value="90">90 天前结束的</option>
            <option :value="365">一年前结束的</option>
          </select>
        </div>
        <div class="field">
          <label for="cleanup-keep">保留最近记录</label>
          <select id="cleanup-keep" v-model.number="keepLatest" class="select">
            <option :value="0">不保留</option>
            <option :value="5">每个账号保留 5 条</option>
            <option :value="10">每个账号保留 10 条</option>
            <option :value="20">每个账号保留 20 条</option>
          </select>
        </div>
      </div>

      <div v-if="error" class="callout error">
        <span class="grow">{{ error }}</span>
        <button class="btn sm secondary" @click="loadPreview">重试</button>
      </div>

      <div v-else class="card pad" style="background: var(--surface-muted)">
        <div v-if="loading" class="loading-inline"><span class="loading-dot" />正在统计…</div>
        <div v-else-if="preview" class="stack" style="gap: 6px">
          <div class="row between">
            <span class="strong">将删除 {{ preview.count }} 条记录</span>
            <span class="tiny muted">
              <template v-if="preview.oldest && preview.newest">
                最早 {{ date(preview.oldest) }} · 最近 {{ date(preview.newest) }}
              </template>
            </span>
          </div>
          <div class="row wrap small muted" style="gap: 10px">
            <span v-for="(count, key) in preview.by_status" :key="key">
              {{ STATUS_OPTIONS.find((item) => item.key === key)?.label || key }} {{ count }}
            </span>
            <span v-if="!Object.keys(preview.by_status).length">没有符合条件的已结束任务</span>
          </div>
        </div>
      </div>
    </div>

    <template #footer>
      <div class="row between w-100">
        <span class="tiny muted">删除后无法恢复；答题缓存、账号与课程不受影响。</span>
        <div class="row">
          <button class="btn secondary" @click="emit('close')">取消</button>
          <button class="btn danger" :disabled="!canDelete || deleting" @click="remove">
            <Trash2 :size="14" />
            {{ deleting ? "删除中…" : `删除 ${preview?.count || 0} 条` }}
          </button>
        </div>
      </div>
    </template>
  </ModalShell>
</template>

<style scoped>
.check-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 10px;
  border: 1px solid var(--border);
  border-radius: var(--r-pill);
  cursor: pointer;
  font-size: var(--fs-sm);
}
.check-chip:hover {
  border-color: var(--accent);
}
</style>
