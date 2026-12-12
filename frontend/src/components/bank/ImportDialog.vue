<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { FileUp, Loader2, RefreshCw, UploadCloud } from "lucide-vue-next";
import { api, describeError } from "../../api";
import { toast } from "../../services/toast";
import Callout from "../ui/Callout.vue";
import ModalShell from "../ui/ModalShell.vue";
import type { BankImportResult, BankPreview, BankSourceInfo } from "../../types";

const emit = defineEmits<{ (e: "close"): void }>();

type Tab = "source" | "file" | "content";
const tab = ref<Tab>("source");
const overwrite = ref(false);
const sourceInfo = ref<BankSourceInfo | null>(null);
const loading = ref(false);
const error = ref("");
const preview = ref<BankPreview | null>(null);
const result = ref<BankImportResult | null>(null);

const files = ref<File[]>([]);
const content = ref("");
const format = ref<"json" | "csv">("json");

const busy = computed(() => loading.value);

function reset() {
  preview.value = null;
  result.value = null;
  error.value = "";
}

onMounted(async () => {
  try {
    sourceInfo.value = await api.bank.source();
  } catch (exc) {
    error.value = describeError(exc);
  }
});

function pickFiles(event: Event) {
  const input = event.target as HTMLInputElement;
  files.value = Array.from(input.files || []);
  reset();
}

async function run(previewOnly: boolean) {
  reset();
  loading.value = true;
  try {
    let data: BankPreview | BankImportResult;
    if (tab.value === "source") {
      data = await api.bank.importSource({ overwrite: overwrite.value, preview_only: previewOnly });
    } else if (tab.value === "file") {
      if (!files.value.length) {
        error.value = "请选择要导入的题库文件（.db 可连同 -wal / -shm 一起选）";
        return;
      }
      data = await api.bank.importDbFile(files.value, {
        overwrite: overwrite.value,
        preview_only: previewOnly,
      });
    } else {
      if (!content.value.trim()) {
        error.value = "请粘贴要导入的内容";
        return;
      }
      data = await api.bank.importContent({
        content: content.value,
        format: format.value,
        overwrite: overwrite.value,
        preview_only: previewOnly,
      });
    }
    if (previewOnly) preview.value = data as BankPreview;
    else {
      result.value = data as BankImportResult;
      toast.success(`导入完成：新增 ${result.value.imported || 0} 题，覆盖 ${result.value.updated || 0} 题`);
    }
  } catch (exc) {
    error.value = describeError(exc);
  } finally {
    loading.value = false;
  }
}
</script>

<template>
  <ModalShell title="导入题库" subtitle="导入本机题库文件；重复题目按题干哈希去重" size="wide" @close="emit('close')">
    <div class="stack">
      <div class="tabs" role="tablist">
        <button role="tab" :aria-selected="tab === 'source'" :class="{ on: tab === 'source' }" @click="tab = 'source'; reset()">从源 CLI 题库导入</button>
        <button role="tab" :aria-selected="tab === 'file'" :class="{ on: tab === 'file' }" @click="tab = 'file'; reset()">上传 .db 文件</button>
        <button role="tab" :aria-selected="tab === 'content'" :class="{ on: tab === 'content' }" @click="tab = 'content'; reset()">粘贴 JSON / CSV</button>
      </div>

      <div v-if="tab === 'source'" class="stack">
        <Callout v-if="sourceInfo && !sourceInfo.exists" level="info">
          没有找到源 CLI 的题库文件（{{ sourceInfo.path }}）。可以改用上传或粘贴导入。
        </Callout>
        <Callout v-else-if="sourceInfo?.error" level="error" title="源题库读取失败">
          {{ sourceInfo.error }}
        </Callout>
        <div v-else-if="sourceInfo" class="grid-2">
          <div class="stat-tile">
            <span class="stat-label">源题库</span>
            <span class="stat-value">{{ sourceInfo.source_total }}</span>
            <span class="stat-sub">可导入的题目</span>
          </div>
          <div class="stat-tile">
            <span class="stat-label">本机已有</span>
            <span class="stat-value">{{ sourceInfo.current_total }}</span>
            <span class="stat-sub">当前缓存题目</span>
          </div>
        </div>
      </div>

      <div v-else-if="tab === 'file'" class="stack">
        <label class="drop-zone">
          <FileUp :size="20" />
          <b>选择题库文件</b>
          <span class="small muted">
            建议同时选中 .db、.db-wal、.db-shm 三个文件（CLI 未正常退出时，题目可能在 -wal 里）
          </span>
          <input type="file" accept=".db,.sqlite" multiple class="sr-only" @change="pickFiles" />
        </label>
        <div v-if="files.length" class="row wrap small">
          <span v-for="file in files" :key="file.name" class="chip">{{ file.name }}</span>
        </div>
      </div>

      <div v-else class="stack">
        <div class="field">
          <label for="bank-format">内容格式</label>
          <select id="bank-format" v-model="format" class="select" style="width: 190px">
            <option value="json">JSON（数组或 {items:[...]}）</option>
            <option value="csv">CSV（带 question_text / answer 表头）</option>
          </select>
        </div>
        <div class="field">
          <label for="bank-content">内容</label>
          <textarea
            id="bank-content"
            v-model="content"
            class="textarea"
            rows="10"
            placeholder='[{"question_text": "题干", "answer": "B", "question_type": "单选题", "options": ["A. ...", "B. ..."]}]'
          />
        </div>
      </div>

      <label class="switch">
        <input v-model="overwrite" type="checkbox" />
        <span class="track" />
        <span>
          <span class="switch-label">覆盖同题目的已有答案</span>
          <span class="switch-hint">不勾选时重复题目会被跳过，只补充新题</span>
        </span>
      </label>

      <div v-if="error" class="callout error">
        <span class="grow">{{ error }}</span>
        <button class="btn sm secondary" @click="reset">清除</button>
      </div>

      <div v-if="preview" class="card pad" style="background: var(--surface-muted)">
        <div class="row between wrap">
          <b>预览：解析 {{ preview.parsed }} 题</b>
          <span class="small muted">
            新增 <b>{{ preview.new }}</b> · 重复 {{ preview.duplicate }}
            <template v-if="preview.error_count"> · 错误 {{ preview.error_count }}</template>
          </span>
        </div>
        <ul v-if="preview.errors.length" class="small muted" style="margin: 8px 0 0; padding-left: 18px">
          <li v-for="(line, index) in preview.errors.slice(0, 5)" :key="index">{{ line }}</li>
        </ul>
      </div>

      <div v-if="result" class="callout success">
        <div>
          <b>导入完成</b>
          <div class="small">
            新增 {{ result.imported || 0 }} 题 · 覆盖 {{ result.updated || 0 }} 题 · 跳过
            {{ result.skipped || 0 }} 题
          </div>
          <div v-if="result.wal_warning" class="tiny muted" style="margin-top: 4px">{{ result.wal_warning }}</div>
        </div>
      </div>
    </div>

    <template #footer>
      <div class="row between w-100">
        <span class="tiny muted">
          {{ preview ? "已预览；点「确认导入」写入本机题库。" : "先点「预览」确认数量，再点「确认导入」写入。" }}
        </span>
        <div class="row">
          <button class="btn secondary" @click="emit('close')">关闭</button>
          <button class="btn secondary" :disabled="busy" @click="run(true)">
            <RefreshCw :size="13" :class="{ spin: loading }" />预览
          </button>
          <button class="btn primary" :disabled="busy || !preview" @click="run(false)">
            <Loader2 v-if="loading" :size="13" class="spin" />
            <UploadCloud v-else :size="14" />
            {{ loading ? "导入中…" : "确认导入" }}
          </button>
        </div>
      </div>
    </template>
  </ModalShell>
</template>

<style scoped>
.drop-zone {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  padding: 24px;
  border: 1.5px dashed var(--border-strong);
  border-radius: var(--r-md);
  background: var(--surface-muted);
  cursor: pointer;
  text-align: center;
}
.drop-zone:hover {
  border-color: var(--accent);
  background: var(--accent-soft);
}
</style>
