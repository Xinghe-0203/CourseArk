<script setup lang="ts">
import { computed } from "vue";
import { ChevronLeft, ChevronRight } from "lucide-vue-next";

const props = withDefaults(
  defineProps<{ total: number; limit: number; offset: number; unit?: string }>(),
  { unit: "条" },
);

const emit = defineEmits<{ (e: "change", offset: number): void }>();

const from = computed(() => (props.total ? props.offset + 1 : 0));
const to = computed(() => Math.min(props.total, props.offset + props.limit));
const canPrev = computed(() => props.offset > 0);
const canNext = computed(() => props.offset + props.limit < props.total);

function prev() {
  if (canPrev.value) emit("change", Math.max(0, props.offset - props.limit));
}
function next() {
  if (canNext.value) emit("change", props.offset + props.limit);
}
</script>

<template>
  <div v-if="total > limit" class="row small muted" style="justify-content: flex-end; padding: 8px 4px">
    <span class="nowrap">第 {{ from }}–{{ to }} {{ unit }} / 共 {{ total }} {{ unit }}</span>
    <button class="icon-btn" :disabled="!canPrev" aria-label="上一页" title="上一页" @click="prev">
      <ChevronLeft :size="15" />
    </button>
    <button class="icon-btn" :disabled="!canNext" aria-label="下一页" title="下一页" @click="next">
      <ChevronRight :size="15" />
    </button>
  </div>
</template>
