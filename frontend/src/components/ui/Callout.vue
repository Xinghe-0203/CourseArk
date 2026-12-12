<script setup lang="ts">
import { computed } from "vue";
import { AlertTriangle, CheckCircle2, Info, ShieldAlert } from "lucide-vue-next";

const props = withDefaults(
  defineProps<{
    level?: "info" | "success" | "warning" | "error" | "muted";
    title?: string;
  }>(),
  { level: "info", title: "" },
);

const icon = computed(() => {
  if (props.level === "success") return CheckCircle2;
  if (props.level === "warning") return AlertTriangle;
  if (props.level === "error") return ShieldAlert;
  return Info;
});
</script>

<template>
  <div class="callout" :class="level" role="status">
    <component :is="icon" class="icon" :size="16" />
    <div class="callout-body">
      <span v-if="title" class="callout-title">{{ title }}</span>
      <slot />
      <div v-if="$slots.actions" class="callout-actions">
        <slot name="actions" />
      </div>
    </div>
  </div>
</template>
