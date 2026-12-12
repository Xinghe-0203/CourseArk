<script setup lang="ts">
import { onMounted, onUnmounted, ref } from "vue";
import { X } from "lucide-vue-next";
import { isTopModal, popModal, pushModal } from "../../services/modal";

withDefaults(
  defineProps<{
    title: string;
    subtitle?: string;
    size?: "sm" | "md" | "wide" | "xwide";
    drawer?: boolean;
    flush?: boolean;
  }>(),
  { subtitle: "", size: "md", drawer: false, flush: false },
);

const emit = defineEmits<{ (e: "close"): void }>();

const panel = ref<HTMLElement | null>(null);
let modalId = 0;

function focusFirst() {
  const element =
    panel.value?.querySelector<HTMLElement>("[data-autofocus]") ||
    panel.value?.querySelector<HTMLElement>(
      "input:not([disabled]), select:not([disabled]), textarea:not([disabled]), button:not([disabled])",
    );
  element?.focus?.();
}

function onKeydown(event: KeyboardEvent) {
  if (event.key !== "Tab" || !isTopModal(modalId) || !panel.value) return;
  const focusables = Array.from(
    panel.value.querySelectorAll<HTMLElement>(
      "button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex='-1'])",
    ),
  ).filter((item) => item.offsetParent !== null);
  if (!focusables.length) return;
  const first = focusables[0]!;
  const last = focusables[focusables.length - 1]!;
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault();
    first.focus();
  }
}

onMounted(() => {
  // 栈式弹窗：Esc 只关闭最上层；本实例卸载时精确出栈
  modalId = pushModal(() => emit("close"));
  document.addEventListener("keydown", onKeydown);
  requestAnimationFrame(focusFirst);
});

onUnmounted(() => {
  document.removeEventListener("keydown", onKeydown);
  popModal(modalId);
});
</script>

<template>
  <!-- 必须 Teleport 到 body：外壳在弹窗打开时给整页加 inert，
       如果弹窗挂在页面组件里，它自己也会被 inert 冻住（按钮看着能点、实际无反应）。 -->
  <Teleport to="body">
  <div v-if="drawer" class="drawer-backdrop" @mousedown.self="emit('close')">
    <section
      ref="panel"
      class="drawer"
      :class="{ wide: size === 'wide' || size === 'xwide' }"
      role="dialog"
      aria-modal="true"
      :aria-label="title"
    >
      <header class="drawer-head">
        <div class="row between">
          <div>
            <h2>{{ title }}</h2>
            <p v-if="subtitle" class="small muted">{{ subtitle }}</p>
          </div>
          <button class="icon-btn" aria-label="关闭" @click="emit('close')">
            <X :size="16" />
          </button>
        </div>
        <slot name="header" />
      </header>
      <div class="drawer-body">
        <slot />
      </div>
      <footer v-if="$slots.footer" class="drawer-foot">
        <slot name="footer" />
      </footer>
    </section>
  </div>

  <div v-else class="backdrop" @mousedown.self="emit('close')">
    <section
      ref="panel"
      class="modal"
      :class="{ wide: size === 'wide', xwide: size === 'xwide' }"
      role="dialog"
      aria-modal="true"
      :aria-label="title"
    >
      <header class="modal-head">
        <div class="grow">
          <h2>{{ title }}</h2>
          <p v-if="subtitle" class="modal-sub">{{ subtitle }}</p>
        </div>
        <slot name="header" />
        <button class="icon-btn" aria-label="关闭" @click="emit('close')">
          <X :size="16" />
        </button>
      </header>
      <div class="modal-body" :class="{ flush }">
        <slot />
      </div>
      <footer v-if="$slots.footer" class="modal-foot">
        <slot name="footer" />
      </footer>
    </section>
  </div>
  </Teleport>
</template>
