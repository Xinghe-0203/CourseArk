// 主题：浅色 / 深色 / 跟随系统。选择持久化在 localStorage，只改 html[data-theme]。

import { ref } from "vue";

export type ThemeMode = "light" | "dark" | "auto";

const KEY = "courseark.theme";
const VALID: ThemeMode[] = ["light", "dark", "auto"];

function read(): ThemeMode {
  try {
    const stored = localStorage.getItem(KEY);
    if (stored && VALID.includes(stored as ThemeMode)) return stored as ThemeMode;
  } catch {
    /* localStorage 不可用（隐私模式）：按系统 */
  }
  return "auto";
}

export const themeMode = ref<ThemeMode>("auto");
export const prefersDark = ref(false);

let media: MediaQueryList | null = null;

function apply() {
  const dark = themeMode.value === "dark" || (themeMode.value === "auto" && prefersDark.value);
  const root = document.documentElement;
  root.dataset.theme = dark ? "dark" : "light";
  root.style.colorScheme = dark ? "dark" : "light";
}

export function isDark(): boolean {
  return themeMode.value === "dark" || (themeMode.value === "auto" && prefersDark.value);
}

export function setTheme(mode: ThemeMode) {
  themeMode.value = mode;
  try {
    localStorage.setItem(KEY, mode);
  } catch {
    /* 存不下就只影响本次会话 */
  }
  apply();
}

/** 循环切换：浅色 → 深色 → 跟随系统。 */
export function cycleTheme(): ThemeMode {
  const next: ThemeMode = themeMode.value === "light" ? "dark" : themeMode.value === "dark" ? "auto" : "light";
  setTheme(next);
  return next;
}

export function initTheme() {
  themeMode.value = read();
  if (typeof window !== "undefined" && window.matchMedia) {
    media = window.matchMedia("(prefers-color-scheme: dark)");
    prefersDark.value = media.matches;
    const listener = (event: MediaQueryListEvent) => {
      prefersDark.value = event.matches;
      apply();
    };
    // Safari 14 之前只有 addListener；这里两种都兜住
    if (media.addEventListener) media.addEventListener("change", listener);
    else (media as unknown as { addListener: (fn: (e: MediaQueryListEvent) => void) => void }).addListener(listener);
  }
  apply();
}
