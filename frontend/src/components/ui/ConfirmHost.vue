<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { confirmState, resolveConfirm } from "../../services/confirm";
import ModalShell from "./ModalShell.vue";

const typed = ref("");

const options = computed(() => confirmState.options);
const required = computed(() => options.value?.requireText || "");
const canConfirm = computed(() => !required.value || typed.value.trim() === required.value);

watch(
  () => confirmState.options,
  () => {
    typed.value = "";
  },
);
</script>

<template>
  <ModalShell
    v-if="confirmState.open && options"
    :title="options.title"
    size="sm"
    @close="resolveConfirm(false)"
  >
    <div class="stack">
      <p class="secondary">{{ options.message }}</p>
      <ul
        v-if="options.details && options.details.length"
        class="small muted"
        style="margin: 0; padding-left: 18px"
      >
        <li v-for="(line, index) in options.details" :key="index">{{ line }}</li>
      </ul>
      <div v-if="required" class="field">
        <label for="confirm-echo">请输入 <b class="mono">{{ required }}</b> 以确认</label>
        <input
          id="confirm-echo"
          v-model="typed"
          data-autofocus
          class="input"
          autocomplete="off"
          @keyup.enter="canConfirm && resolveConfirm(true)"
        />
      </div>
    </div>
    <template #footer>
      <div class="row between w-100">
        <span class="tiny muted">按 Esc 取消</span>
        <div class="row">
          <button class="btn secondary" @click="resolveConfirm(false)">
            {{ options.cancelText || "取消" }}
          </button>
          <button
            class="btn"
            :class="options.danger ? 'danger' : 'primary'"
            :disabled="!canConfirm"
            @click="resolveConfirm(true)"
          >
            {{ options.confirmText || "确定" }}
          </button>
        </div>
      </div>
    </template>
  </ModalShell>
</template>
