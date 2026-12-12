<script setup lang="ts">
import { computed } from "vue";

const props = defineProps<{ percent: number | null; label: string; detail: string }>();
const value = computed(() => {
  const p = props.percent;
  if (p === null) return "—";
  if (p > 0 && p < 1) return "<1%";
  if (p > 99 && p < 100) return ">99%";
  return Math.round(p) + "%";
});
</script>

<template>
  <div
    class="metric-ring"
    role="img"
    :aria-label="label + ' ' + (percent === null ? '暂无数据' : value)"
    :title="detail"
  >
    <svg viewBox="0 0 80 80" fill="none" stroke-width="6" aria-hidden="true">
      <circle :class="{ unavailable: percent === null }" class="track" cx="40" cy="40" r="36" />
      <circle
        v-if="percent"
        class="arc"
        cx="40" cy="40" r="36"
        pathLength="100"
        stroke-dasharray="100"
        :stroke-dashoffset="100 - percent"
        stroke-linecap="round"
        transform="rotate(-90 40 40)"
      />
    </svg>
    <b>{{ value }}</b>
    <small>{{ label }}</small>
  </div>
</template>

<style scoped>
.metric-ring {
  display: flex;
  justify-content: center;
  align-items: center;
  flex-direction: column;
  position: relative;
  width: clamp(66px, 6.2cqw, 78px);
  aspect-ratio: 1;
  line-height: 1.25;
}
.metric-ring svg {
  width: 100%;
  position: absolute;
  inset: 0;
}
.track {
  stroke: color-mix(in srgb, var(--metric) 16%, var(--surface));
}
.unavailable {
  stroke-dasharray: 6 3;
  stroke: color-mix(in srgb, var(--metric) 27%, var(--surface));
}
.arc {
  stroke: var(--metric);
  transition: stroke-dashoffset .5s ease;
}
b {
  font-size: clamp(14px, 1.4cqw, 17px);
  font-weight: 650;
  letter-spacing: -.03em;
}
small {
  color: var(--text-muted);
  font-size: 11px;
  margin-top: 2px;
}
</style>
