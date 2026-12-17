<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRoute } from "vue-router";
import {
  AlertTriangle,
  Bell,
  BellRing,
  CheckCircle2,
  Download,
  FileUp,
  Loader2,
  Moon,
  RefreshCw,
  Save,
  ShieldCheck,
  Sun,
  Trash2,
  Upload,
} from "lucide-vue-next";
import { api, describeError } from "../api";
import { loadSettings, navigate, saveSettings, state } from "../store";
import { toast } from "../services/toast";
import { confirm } from "../services/confirm";
import { cycleTheme, isDark, setTheme, themeMode, type ThemeMode } from "../services/theme";
import {
  notificationPermission,
  notificationsSupported,
  requestNotificationPermission,
} from "../services/notify";
import { sections, clone, getPath, setPath, type FieldDef } from "../settingsSchema";
import Callout from "../components/ui/Callout.vue";
import StatusPill from "../components/ui/StatusPill.vue";
import type { DiagnosticItem, DiagnosticReport, LlmTestResult } from "../types";

const route = useRoute();
const section = ref(String((route.query.section as string) || "ai"));
const draft = ref<Record<string, unknown>>({});
const saving = ref(false);
const fieldError = ref<{ path: string; message: string } | null>(null);
const loading = ref(true);

watch(
  () => route.query.section,
  () => {
    const next = String((route.query.section as string) || "ai");
    if (next !== section.value) section.value = next;
  },
);

const activeSection = computed(
  () => sections.find((item) => item.key === section.value) || sections[0]!,
);

const secretConfigured = computed(() =>
  Boolean((state.settings as unknown as { secrets?: { llm_api_key_configured?: boolean } }).secrets
    ?.llm_api_key_configured),
);

async function resetDraft() {
  try {
    await loadSettings(true);
  } catch (error) {
    toast.error("设置读取失败：" + describeError(error));
  }
  draft.value = clone(state.settings) as Record<string, unknown>;
}

onMounted(async () => {
  loading.value = true;
  await resetDraft();
  loading.value = false;
});

function valueOf(field: FieldDef): unknown {
  return getPath(draft.value, field.path);
}

function initialValue(field: FieldDef): unknown {
  return getPath(state.settings, field.path);
}

function setValue(field: FieldDef, value: unknown) {
  setPath(draft.value, field.path, value);
  if (fieldError.value?.path === field.path) fieldError.value = null;
}

const changes = computed(() => {
  const list: { path: string; value: unknown }[] = [];
  for (const group of sections) {
    for (const field of group.fields) {
      const current = valueOf(field);
      const initial = initialValue(field);
      if (JSON.stringify(current) !== JSON.stringify(initial)) {
        // 密钥字段：留空表示不修改（不提交空值，否则会被当作「清除」）
        if (field.type === "password" && (current === "" || current === null || current === undefined)) continue;
        list.push({ path: field.path, value: current });
      }
    }
  }
  return list;
});

const dirty = computed(() => changes.value.length > 0);

async function save() {
  if (!dirty.value || saving.value) return;
  saving.value = true;
  fieldError.value = null;
  const patch: Record<string, unknown> = {};
  for (const change of changes.value) setPath(patch, change.path, change.value);
  const result = await saveSettings(patch);
  saving.value = false;
  if (result.ok) {
    await resetDraft();
  } else if (result.error?.field) {
    fieldError.value = { path: result.error.field, message: result.error.message };
  }
}

function discard() {
  draft.value = clone(state.settings) as Record<string, unknown>;
  fieldError.value = null;
  toast.info("已放弃未保存的修改");
}

async function clearApiKey() {
  const ok = await confirm({
    title: "清除 API Key",
    message: "清除后，AI 作答会停止工作，直到重新填写密钥。已保存的答题缓存仍然可用。",
    confirmText: "清除密钥",
    danger: true,
  });
  if (!ok) return;
  const result = await saveSettings({ llm: { api_key: null } });
  if (result.ok) await resetDraft();
}

// ---------- AI 连接测试 ----------
const llmTesting = ref(false);
const llmResult = ref<LlmTestResult | null>(null);

async function testLlm() {
  if (llmTesting.value) return;
  llmTesting.value = true;
  llmResult.value = null;
  try {
    const draftLlm = getPath(draft.value, "llm") as Record<string, unknown> | undefined;
    llmResult.value = await api.settings.testLlm({
      base_url: String(draftLlm?.base_url || ""),
      api_key: String(draftLlm?.api_key || ""),
      model: String(draftLlm?.model || ""),
    });
  } catch (exc) {
    llmResult.value = {
      ok: false,
      code: "request_failed",
      message: describeError(exc),
      action: "",
      latency_ms: 0,
      model: "",
      reply: "",
    };
  } finally {
    llmTesting.value = false;
  }
}

// ---------- 通知 ----------
const permission = ref(notificationPermission());

async function allowNotifications() {
  permission.value = await requestNotificationPermission();
  if (permission.value === "granted") toast.success("已允许系统通知");
  else if (permission.value === "denied") {
    toast.warning("浏览器拒绝了通知权限", {
      detail: "需要到浏览器/系统设置里允许本页面的通知；桌面版通常默认允许",
    });
  }
}

const permissionLabel = computed(() => {
  if (!notificationsSupported()) return "当前环境不支持系统通知";
  if (permission.value === "granted") return "已允许通知";
  if (permission.value === "denied") return "通知被拒绝";
  return "还没有申请通知权限";
});

// ---------- 主题 ----------
function applyTheme(mode: ThemeMode) {
  setTheme(mode);
}

// ---------- 备份与迁移 ----------
const importing = ref(false);
const importSourceOnlyEmpty = ref(true);
const importingSource = ref(false);
const fileInput = ref<HTMLInputElement | null>(null);

async function importSettingsFile(event: Event) {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file) return;
  importing.value = true;
  try {
    const content = await file.text();
    await api.settings.importJson(content);
    await resetDraft();
    toast.success("设置已导入");
  } catch (exc) {
    toast.error(describeError(exc));
  } finally {
    importing.value = false;
    input.value = "";
  }
}

async function importFromSource() {
  importingSource.value = true;
  try {
    const result = await api.settings.importSource(importSourceOnlyEmpty.value);
    if (result.imported) {
      await resetDraft();
      toast.success(`已从旧版配置导入 ${result.count || result.applied.length} 项设置`);
    } else {
      toast.info(result.reason || "没有需要导入的设置");
    }
  } catch (exc) {
    toast.error(describeError(exc));
  } finally {
    importingSource.value = false;
  }
}

async function exportSettings() {
  window.location.href = api.settings.exportUrl;
}

// ---------- 环境自检 ----------
const report = ref<DiagnosticReport | null>(null);
const reportLoading = ref(false);

async function loadDiagnostics() {
  reportLoading.value = true;
  try {
    report.value = await api.diagnostics();
  } catch (exc) {
    toast.error(describeError(exc));
  } finally {
    reportLoading.value = false;
  }
}

watch(
  () => section.value,
  (value) => {
    if (value === "diagnostics" && !report.value) void loadDiagnostics();
  },
  { immediate: true },
);

function itemTone(level: string): "success" | "warning" | "danger" | "info" {
  if (level === "error") return "danger";
  if (level === "warning") return "warning";
  if (level === "ok") return "success";
  return "info";
}

function itemIcon(item: DiagnosticItem) {
  if (item.level === "error") return AlertTriangle;
  if (item.level === "warning") return AlertTriangle;
  if (item.level === "ok") return CheckCircle2;
  return ShieldCheck;
}
</script>

<template>
  <div class="stack" style="gap: 14px">
    <div v-if="loading" class="loading-inline"><span class="loading-dot" />正在读取设置…</div>

    <div v-else class="split narrow">
      <aside class="rail" aria-label="设置分组">
        <button
          v-for="item in sections"
          :key="item.key"
          class="rail-item"
          :class="{ on: section === item.key }"
          @click="navigate('settings', { section: item.key })"
        >
          <component :is="item.icon" :size="15" />
          <div class="rail-main">
            <div class="rail-name">{{ item.title }}</div>
          </div>
        </button>
      </aside>

      <div class="stack" style="gap: 14px">
        <div class="card">
          <div class="card-head">
            <component :is="activeSection.icon" :size="16" />
            <h2>{{ activeSection.title }}</h2>
            <span class="card-caption">{{ activeSection.subtitle }}</span>
          </div>
          <div class="card-body">
            <div v-if="activeSection.fields.length" class="settings-fields">
              <div
                v-for="field in activeSection.fields"
                :key="field.path"
                class="field"
                :class="{ invalid: fieldError?.path === field.path }"
              >
                <div class="row between">
                  <label :for="'field-' + field.path">{{ field.label }}</label>
                  <span v-if="field.path === 'llm.api_key' && secretConfigured" class="pill tone-success">
                    已配置
                  </span>
                </div>

                <!-- 文本 / 密钥 -->
                <input
                  v-if="field.type === 'text'"
                  :id="'field-' + field.path"
                  class="input"
                  :value="valueOf(field) as string"
                  :placeholder="field.placeholder"
                  @input="setValue(field, ($event.target as HTMLInputElement).value)"
                />
                <input
                  v-else-if="field.type === 'password'"
                  :id="'field-' + field.path"
                  class="input"
                  type="password"
                  autocomplete="new-password"
                  :value="valueOf(field) as string"
                  :placeholder="secretConfigured ? '已配置（留空不修改）' : field.placeholder"
                  @input="setValue(field, ($event.target as HTMLInputElement).value)"
                />

                <!-- 数字 -->
                <div v-else-if="field.type === 'number'" class="row">
                  <input
                    :id="'field-' + field.path"
                    class="input"
                    type="number"
                    :min="field.min"
                    :max="field.max"
                    :step="field.step"
                    :value="valueOf(field) as number"
                    @input="
                      setValue(
                        field,
                        ($event.target as HTMLInputElement).value === ''
                          ? ''
                          : Number(($event.target as HTMLInputElement).value),
                      )
                    "
                  />
                  <span v-if="field.unit" class="small muted nowrap">{{ field.unit }}</span>
                </div>

                <!-- 滑杆 -->
                <div v-else-if="field.type === 'range'" class="row">
                  <input
                    :id="'field-' + field.path"
                    type="range"
                    :min="field.min"
                    :max="field.max"
                    :step="field.step"
                    :value="valueOf(field) as number"
                    @input="setValue(field, Number(($event.target as HTMLInputElement).value))"
                  />
                  <span class="small num nowrap" style="width: 42px; text-align: right">
                    {{ valueOf(field) }}
                  </span>
                </div>

                <!-- 下拉 -->
                <select
                  v-else-if="field.type === 'select'"
                  :id="'field-' + field.path"
                  class="select"
                  :value="valueOf(field) as string"
                  @change="setValue(field, ($event.target as HTMLSelectElement).value)"
                >
                  <option v-for="option in field.options" :key="String(option.value)" :value="option.value">
                    {{ option.label }}
                  </option>
                </select>

                <!-- 开关 -->
                <label v-else-if="field.type === 'switch'" class="switch" style="height: 32px">
                  <input
                    :id="'field-' + field.path"
                    type="checkbox"
                    :checked="Boolean(valueOf(field))"
                    @change="setValue(field, ($event.target as HTMLInputElement).checked)"
                  />
                  <span class="track" />
                  <span class="switch-hint">{{ Boolean(valueOf(field)) ? "开启" : "关闭" }}</span>
                </label>

                <span v-if="fieldError?.path === field.path" class="error-text">
                  {{ fieldError.message }}
                </span>
                <span v-else-if="field.hint" class="hint">{{ field.hint }}</span>

                <button
                  v-if="field.path === 'llm.api_key' && secretConfigured"
                  class="btn link tiny danger-ink"
                  style="align-self: flex-start"
                  @click="clearApiKey"
                >
                  <Trash2 :size="11" />清除已保存的密钥
                </button>
              </div>
            </div>
            <p v-else class="small muted">这一节没有需要逐项填写的设置。</p>

            <!-- AI 连接测试 -->
            <div v-if="activeSection.extras?.includes('llm-test')" class="stack" style="margin-top: 16px">
              <div class="divider" />
              <div class="row">
                <button class="btn secondary" :disabled="llmTesting" @click="testLlm">
                  <Loader2 v-if="llmTesting" :size="13" class="spin" />
                  <ShieldCheck v-else :size="13" />
                  {{ llmTesting ? "测试中…" : "测试连接" }}
                </button>
                <span class="tiny muted">会用当前填写的地址/密钥/模型发一个最小请求；不会暴露密钥。</span>
              </div>
              <Callout
                v-if="llmResult"
                :level="
                  llmResult.ok
                    ? llmResult.code === 'ok'
                      ? 'success'
                      : 'warning'
                    : 'error'
                "
                :title="
                  llmResult.ok
                    ? llmResult.code === 'ok'
                      ? '连接成功'
                      : '连接成功，但模型没有返回正文'
                    : '连接失败'
                "
              >
                <span>{{ llmResult.message }}</span>
                <span v-if="llmResult.action" class="small">{{ llmResult.action }}</span>
                <span v-if="llmResult.ok && llmResult.reply" class="small muted">
                  模型回复：{{ llmResult.reply }}
                </span>
              </Callout>
            </div>

            <!-- 存储位置（只读信息） -->
            <div v-if="activeSection.extras?.includes('storage-info')" class="stack" style="margin-top: 16px">
              <div class="divider" />
              <dl class="kv-table">
                <dt>数据目录</dt>
                <dd class="mono">{{ state.settings.storage?.database || "本机数据目录" }}</dd>
                <dt>数据库</dt>
                <dd class="mono">{{ state.settings.storage?.backend || "sqlite" }}</dd>
                <dt>设置备份</dt>
                <dd class="mono">{{ state.settings.storage?.backup || "data/settings.backup.json" }}</dd>
              </dl>
            </div>

            <!-- 通知 -->
            <div v-if="activeSection.extras?.includes('notifications')" class="stack" style="margin-top: 16px">
              <div class="divider" />
              <div class="row between wrap">
                <div class="row">
                  <Bell :size="14" />
                  <span class="small">{{ permissionLabel }}</span>
                </div>
                <button
                  v-if="notificationsSupported() && permission !== 'granted'"
                  class="btn sm secondary"
                  @click="allowNotifications"
                >
                  <BellRing :size="13" />允许系统通知
                </button>
              </div>
              <p class="tiny muted">
                任务完成或失败时，在页面切到后台的情况下发送一条本机系统通知；不会把任何数据发到外部。
              </p>
            </div>

            <!-- 主题 -->
            <div v-if="activeSection.extras?.includes('theme')" class="stack" style="margin-top: 16px">
              <div class="divider" />
              <div class="row between wrap">
                <span class="small">界面主题</span>
                <div class="row">
                  <button
                    class="btn sm"
                    :class="themeMode === 'light' ? 'primary' : 'secondary'"
                    @click="applyTheme('light')"
                  >
                    <Sun :size="13" />浅色
                  </button>
                  <button
                    class="btn sm"
                    :class="themeMode === 'dark' ? 'primary' : 'secondary'"
                    @click="applyTheme('dark')"
                  >
                    <Moon :size="13" />深色
                  </button>
                  <button
                    class="btn sm"
                    :class="themeMode === 'auto' ? 'primary' : 'secondary'"
                    @click="applyTheme('auto')"
                  >
                    跟随系统
                  </button>
                </div>
              </div>
              <p class="tiny muted">
                当前：{{ themeMode === "auto" ? (isDark() ? "跟随系统（深色）" : "跟随系统（浅色）") : themeMode === "dark" ? "深色" : "浅色" }}
                · 也可以点侧栏的主题按钮快速切换（<button class="btn link tiny" @click="cycleTheme()">切换</button>）
              </p>
            </div>

            <!-- 备份与迁移 -->
            <div v-if="activeSection.extras?.includes('backup')" class="stack" style="gap: 14px">
              <Callout level="info" title="导出设置">
                <span>导出文件里不会包含 API Key（会以 &lt;redacted&gt; 占位）；导入时占位字段保持本机原值。</span>
                <template #actions>
                  <button class="btn sm secondary" @click="exportSettings">
                    <Download :size="13" />导出设置 JSON
                  </button>
                </template>
              </Callout>

              <div class="field">
                <label>导入设置</label>
                <div class="row">
                  <button class="btn secondary" :disabled="importing" @click="fileInput?.click()">
                    <FileUp :size="13" />选择导出的 JSON 文件
                  </button>
                  <span v-if="importing" class="loading-inline"><span class="loading-dot" />导入中…</span>
                </div>
                <input ref="fileInput" type="file" accept=".json,application/json" class="sr-only" @change="importSettingsFile" />
                <span class="hint">导入是局部合并；文件里没有的字段保持本机当前值。</span>
              </div>

              <div v-if="state.settings.source_config?.exists" class="divider" />

              <div v-if="state.settings.source_config?.exists" class="field">
                <label>迁移旧版配置</label>
                <div class="row wrap">
                  <button class="btn secondary" :disabled="importingSource" @click="importFromSource">
                    <Loader2 v-if="importingSource" :size="13" class="spin" />
                    <Upload v-else :size="13" />
                    {{ importingSource ? "导入中…" : "导入旧版配置" }}
                  </button>
                  <label class="switch">
                    <input v-model="importSourceOnlyEmpty" type="checkbox" />
                    <span class="track" />
                    <span class="switch-hint">只补空缺（不覆盖我改过的值）</span>
                  </label>
                </div>
                <span class="hint">仅从旧版 config.yml 读取设置，保留原文件。</span>
              </div>
            </div>

            <!-- 环境自检 -->
            <div v-if="activeSection.extras?.includes('diagnostics')" class="stack">
              <div class="row between">
                <span class="small muted">
                  {{ report ? `检查时间：${report.generated_at} · 版本 ${report.version}` : "还没有检查" }}
                </span>
                <button class="btn secondary" :disabled="reportLoading" @click="loadDiagnostics">
                  <RefreshCw :size="13" :class="{ spin: reportLoading }" />重新检查
                </button>
              </div>

              <Callout
                v-if="report"
                :level="report.overall === 'error' ? 'error' : report.overall === 'warning' ? 'warning' : 'success'"
                :title="
                  report.overall === 'error'
                    ? `发现 ${report.errors} 个会导致任务失败的问题`
                    : report.overall === 'warning'
                      ? `有 ${report.warnings} 项建议处理`
                      : '环境正常'
                "
              >
                <span class="small">
                  {{
                    report.overall === "ok"
                      ? "所有检查项都正常，可以开始创建任务。"
                      : "逐项说明见下方列表；带「去处理」的条目建议先处理。"
                  }}
                </span>
              </Callout>

              <div v-if="reportLoading" class="loading-inline"><span class="loading-dot" />正在检查…</div>

              <div v-else-if="report" class="diag-list">
                <div v-for="item in report.items" :key="item.key" class="diag-row" :class="`lvl-${item.level}`">
                  <component :is="itemIcon(item)" :size="16" class="diag-icon" />
                  <div class="grow" style="min-width: 0">
                    <div class="row wrap" style="gap: 8px">
                      <b>{{ item.label }}</b>
                      <StatusPill
                        :tone="itemTone(item.level)"
                        :label="
                          item.level === 'error'
                            ? '需要处理'
                            : item.level === 'warning'
                              ? '建议处理'
                              : item.level === 'ok'
                                ? '正常'
                                : '说明'
                        "
                        :dot="false"
                      />
                    </div>
                    <div class="small" style="color: var(--text-secondary)">{{ item.message }}</div>
                    <div v-if="item.action" class="tiny" style="color: var(--accent-ink)">{{ item.action }}</div>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>

        <!-- 保存条 -->
        <div v-if="dirty" class="save-bar">
          <span class="small">
            有 {{ changes.length }} 项修改未保存
            <span v-if="fieldError" class="tiny" style="color: var(--danger-ink)">
              · {{ fieldError.message }}
            </span>
          </span>
          <div class="row right">
            <button class="btn secondary" :disabled="saving" @click="discard">放弃</button>
            <button class="btn primary" :disabled="saving" @click="save">
              <Loader2 v-if="saving" :size="14" class="spin" />
              <Save v-else :size="14" />
              {{ saving ? "保存中…" : "保存设置" }}
            </button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.settings-fields {
  display: grid;
}
.settings-fields .field {
  padding: 16px 0;
}
.settings-fields .field:first-child { padding-top: 0; }
.settings-fields .field:last-child { padding-bottom: 0; }
.settings-fields .field + .field { border-top: 1px solid var(--border); }
.settings-fields .row label { font-weight: 550; }
@container page (min-width: 850px) {
  .settings-fields .field {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(0, 1.05fr);
    gap: 4px 28px;
    align-items: center;
  }
  .settings-fields .field > :nth-child(2) {
    grid-area: 1 / 2 / span 2;
  }
  .settings-fields .switch { justify-self: end; }
  .settings-fields .field .btn { justify-self: start; }
}

.save-bar {
  position: sticky;
  bottom: 0;
  flex-wrap: wrap;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 14px;
  border: 1px solid var(--border);
  border-radius: var(--r-md);
  background: var(--overlay);
  backdrop-filter: var(--blur);
  box-shadow: var(--shadow-md);
  z-index: 6;
}
.diag-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.diag-row {
  display: flex;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: var(--r-md);
}
.diag-row.lvl-error {
  border-color: color-mix(in srgb, var(--danger) 40%, var(--border));
  background: var(--danger-soft);
}
.diag-row.lvl-warning {
  border-color: color-mix(in srgb, var(--warning) 40%, var(--border));
  background: var(--warning-soft);
}
.diag-icon {
  flex: none;
  margin-top: 2px;
}
.diag-row.lvl-error .diag-icon {
  color: var(--danger-ink);
}
.diag-row.lvl-warning .diag-icon {
  color: var(--warning-ink);
}
.diag-row.lvl-ok .diag-icon {
  color: var(--success-ink);
}
</style>
