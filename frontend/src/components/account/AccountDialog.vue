<script setup lang="ts">
import { computed, nextTick, reactive, ref } from "vue";
import { api, describeError } from "../../api";
import { refresh } from "../../store";
import { toast } from "../../services/toast";
import ModalShell from "../ui/ModalShell.vue";
import type { Account } from "../../types";

const props = defineProps<{ account?: Account | null }>();
const emit = defineEmits<{ (e: "close"): void }>();

const editing = computed(() => Boolean(props.account));
const form = reactive({
  label: props.account?.label || "",
  username: props.account?.username || "",
  password: "",
  enabled: props.account?.enabled ?? true,
});
const changingIdentity = computed(() => editing.value && form.username.trim() !== props.account?.username);
const keepPassword = computed(() => editing.value && !changingIdentity.value);
const saving = ref(false);
const error = ref("");
// 按钮不静默禁用：点击时校验并把原因写到字段下方（禁用 + 无说明 = 用户以为「点了没反应」）
const fieldErrors = reactive({ username: "", password: "" });
const usernameInput = ref<HTMLInputElement | null>(null);
const passwordInput = ref<HTMLInputElement | null>(null);

function validate(): boolean {
  fieldErrors.username =
    form.username.trim().length >= 5 ? "" : "请填写学习通手机号（至少 5 位）";
  if (!keepPassword.value && !form.password) {
    fieldErrors.password = "请填写学习通登录密码";
  } else if (form.password && /\s/.test(form.password)) {
    fieldErrors.password = "密码里不能包含空格";
  } else {
    fieldErrors.password = "";
  }
  return !fieldErrors.username && !fieldErrors.password;
}

const footerHint = computed(() => {
  if (saving.value) return "正在保存…";
  if (fieldErrors.username && fieldErrors.password) return "请填写手机号与密码后再提交";
  if (fieldErrors.username) return fieldErrors.username;
  if (fieldErrors.password) return fieldErrors.password;
  return "密码用于登录学习通，请确认是本机使用的账号。";
});

async function submit() {
  if (saving.value) return;
  if (!validate()) {
    await nextTick();
    (fieldErrors.username ? usernameInput.value : passwordInput.value)?.focus();
    return;
  }
  saving.value = true;
  error.value = "";
  try {
    if (editing.value && props.account) {
      await api.accounts.update(props.account.id, {
        label: form.label.trim(),
        username: form.username.trim(),
        password: form.password || undefined,
        enabled: form.enabled,
      });
      toast.success("账号已更新");
    } else {
      await api.accounts.create({
        username: form.username.trim(),
        password: form.password,
        label: form.label.trim(),
        enabled: form.enabled,
      });
      toast.success("账号已添加");
    }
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
    :title="editing ? '编辑账号' : '添加账号'"
    subtitle="账号密码只保存在本机 data/accounts.json，不会上传"
    size="sm"
    @close="emit('close')"
  >
    <form class="stack" @submit.prevent="submit">
      <div class="field">
        <label for="account-label">备注名</label>
        <input
          id="account-label"
          v-model="form.label"
          data-autofocus
          class="input"
          maxlength="64"
          placeholder="例如：我的主号"
          @keyup.enter="submit"
        />
        <span class="hint">列表里显示这个名称，便于区分多个账号。</span>
      </div>
      <div class="field" :class="{ invalid: fieldErrors.username }">
        <label for="account-username">学习通手机号</label>
        <input
          id="account-username"
          ref="usernameInput"
          v-model="form.username"
          class="input"
          autocomplete="username"
          maxlength="32"
          placeholder="手机号"
          :aria-invalid="Boolean(fieldErrors.username)"
          @keyup.enter="submit"
        />
        <span v-if="fieldErrors.username" class="error-text">{{ fieldErrors.username }}</span>
        <span v-else-if="changingIdentity" class="hint">
          更换账号会清除原会话和课程缓存。历史任务保留在原账号下，请为新账号重新同步课程。
        </span>
        <span v-else class="hint">登录学习通用的手机号或账号。</span>
      </div>
      <div class="field" :class="{ invalid: fieldErrors.password }">
        <label for="account-password">{{ keepPassword ? "新密码（留空表示不修改）" : "密码" }}</label>
        <input
          id="account-password"
          ref="passwordInput"
          v-model="form.password"
          class="input"
          type="password"
          autocomplete="new-password"
          maxlength="128"
          :placeholder="keepPassword ? '不修改就留空' : '学习通登录密码'"
          :aria-invalid="Boolean(fieldErrors.password)"
          @keyup.enter="submit"
        />
        <span v-if="fieldErrors.password" class="error-text">{{ fieldErrors.password }}</span>
      </div>
      <label class="switch">
        <input v-model="form.enabled" type="checkbox" />
        <span class="track" />
        <span>
          <span class="switch-label">启用这个账号</span>
          <span class="switch-hint">停用后不能为它创建新任务，已有任务不受影响</span>
        </span>
      </label>
      <p v-if="error" class="callout error small">{{ error }}</p>
    </form>
    <template #footer>
      <div class="row between w-100">
        <span
          class="tiny"
          :class="fieldErrors.username || fieldErrors.password ? 'error-ink' : 'muted'"
        >
          {{ footerHint }}
        </span>
        <div class="row">
          <button class="btn secondary" @click="emit('close')">取消</button>
          <button class="btn primary" :disabled="saving" @click="submit">
            {{ saving ? "保存中…" : editing ? "保存" : "添加" }}
          </button>
        </div>
      </div>
    </template>
  </ModalShell>
</template>
