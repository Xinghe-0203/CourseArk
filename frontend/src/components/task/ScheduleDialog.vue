<script setup lang="ts">
import { ref } from "vue";
import { api } from "../../api";
import { describeError } from "../../api";
import { refresh } from "../../store";
import { toast } from "../../services/toast";
import { date, fromLocalInput, toLocalInput } from "../../format";
import ModalShell from "../ui/ModalShell.vue";
import type { Task } from "../../types";

const props = defineProps<{ task: Task }>();
const emit = defineEmits<{ (e: "close"): void }>();

const value = ref(toLocalInput(props.task.not_before));
const saving = ref(false);
const error = ref("");

async function save(clear = false) {
  if (saving.value) return;
  const notBefore = clear ? 0 : fromLocalInput(value.value);
  if (!clear && !notBefore) {
    error.value = "请选择一个将来的时间";
    return;
  }
  if (!clear && notBefore < Date.now() / 1000 + 30) {
    error.value = "定时开始时间需要比现在至少晚 30 秒";
    return;
  }
  saving.value = true;
  error.value = "";
  try {
    const task = await api.tasks.schedule(props.task.id, clear ? null : notBefore);
    toast.success(clear ? "已取消定时，按排队顺序执行" : `已设置 ${date(task.not_before)} 自动开始`);
    await refresh();
    emit("close");
  } catch (exc) {
    error.value = describeError(exc);
  } finally {
    saving.value = false;
  }
}
</script>

<template>
  <ModalShell
    title="定时开始"
    :subtitle="`${task.course_name || '任务'} · ${task.feature_label}`"
    size="sm"
    @close="emit('close')"
  >
    <div class="stack">
      <p class="small secondary">
        到点后任务会自动进入排队并开始执行。电脑需要保持开机、程序保持运行。
      </p>
      <div class="field">
        <label for="schedule-time">开始时间</label>
        <input id="schedule-time" v-model="value" data-autofocus type="datetime-local" class="input" />
        <span v-if="error" class="error-text">{{ error }}</span>
      </div>
      <p v-if="task.not_before" class="small muted">
        当前定时：{{ date(task.not_before) }}（可修改或取消）
      </p>
    </div>
    <template #footer>
      <div class="row between w-100">
        <button v-if="task.not_before" class="btn ghost danger-quiet" :disabled="saving" @click="save(true)">
          取消定时
        </button>
        <span v-else />
        <div class="row">
          <button class="btn secondary" @click="emit('close')">取消</button>
          <button class="btn primary" :disabled="saving" @click="save(false)">
            {{ saving ? "保存中…" : "保存" }}
          </button>
        </div>
      </div>
    </template>
  </ModalShell>
</template>
