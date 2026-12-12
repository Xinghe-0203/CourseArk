<script setup lang="ts">
import { AlertTriangle, CheckCircle2, Info, ShieldAlert, X } from "lucide-vue-next";
import { dismissToast, toasts } from "../../services/toast";

function icon(level: string) {
  if (level === "success") return CheckCircle2;
  if (level === "warning") return AlertTriangle;
  if (level === "error") return ShieldAlert;
  return Info;
}
</script>

<template>
  <div class="toast-host" aria-live="polite">
    <div v-for="item in toasts" :key="item.id" class="toast-item" :class="`lvl-${item.level}`">
      <component
        :is="icon(item.level)"
        class="toast-icon"
        :size="16"
        :color="
          item.level === 'error'
            ? 'var(--danger-ink)'
            : item.level === 'warning'
              ? 'var(--warning-ink)'
              : item.level === 'success'
                ? 'var(--success-ink)'
                : 'var(--info-ink)'
        "
      />
      <div class="toast-copy">
        <div class="toast-message">{{ item.message }}</div>
        <div v-if="item.detail" class="toast-detail">{{ item.detail }}</div>
        <div v-if="item.action" class="row" style="margin-top: 6px">
          <button
            class="btn sm secondary"
            @click="
              item.action!.run();
              dismissToast(item.id);
            "
          >
            {{ item.action.label }}
          </button>
        </div>
      </div>
      <button class="icon-btn" aria-label="关闭提示" @click="dismissToast(item.id)">
        <X :size="14" />
      </button>
    </div>
  </div>
</template>
