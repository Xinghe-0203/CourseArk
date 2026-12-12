<script setup lang="ts">
withDefaults(defineProps<{ title: string; hint?: string }>(), { hint: "" });
</script>

<template>
  <div class="empty">
    <div class="empty-icon">
      <slot name="icon" />
    </div>
    <div class="empty-title">{{ title }}</div>
    <div v-if="hint" class="empty-hint">{{ hint }}</div>
    <div class="empty-actions">
      <slot />
    </div>
  </div>
</template>
