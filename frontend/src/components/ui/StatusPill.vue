<script setup lang="ts">
import { computed } from "vue";
import { statusLabel, statusTone, type Tone } from "../../format";

const props = withDefaults(
  defineProps<{
    status?: string;
    tone?: Tone;
    label?: string;
    dot?: boolean;
    size?: "sm" | "lg";
  }>(),
  { status: "", tone: "muted", label: "", dot: true, size: "sm" },
);

const resolvedLabel = computed(() => props.label || (props.status ? statusLabel(props.status) : ""));
const resolvedTone = computed<Tone>(() =>
  props.label && !props.status ? props.tone : props.status ? statusTone(props.status) : props.tone,
);
</script>

<template>
  <span class="pill" :class="[`tone-${resolvedTone}`, { lg: size === 'lg' }]">
    <span v-if="dot" class="dot" aria-hidden="true" />
    {{ resolvedLabel }}<slot />
  </span>
</template>
