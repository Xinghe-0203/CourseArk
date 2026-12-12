<script setup lang="ts">
import { computed } from "vue";
import type { Tone } from "../../format";

const props = withDefaults(
  defineProps<{
    percent?: number | null;
    tone?: Tone;
    thin?: boolean;
    large?: boolean;
    indeterminate?: boolean;
  }>(),
  { percent: null, tone: "accent", thin: false, large: false, indeterminate: false },
);

const width = computed(() => {
  const value = props.percent;
  if (value === null || value === undefined || !Number.isFinite(value)) return 0;
  return Math.max(0, Math.min(100, value));
});
</script>

<template>
  <div
    class="progress"
    :class="[`tone-${tone}`, { thin, lg: large, indeterminate }]"
    role="progressbar"
    :aria-valuenow="indeterminate ? undefined : Math.round(width)"
    aria-valuemin="0"
    aria-valuemax="100"
  >
    <span :style="indeterminate ? undefined : { width: width + '%' }" />
  </div>
</template>
