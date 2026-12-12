// 弹窗栈：Esc 只关闭最上层的弹窗；外层弹窗保持打开。
// 以前 ModalShell 把 stack/locks 写在 <script setup> 里（每个实例各一份），
// Esc 会把所有堆叠弹窗一起关掉，inert 锁也会提早释放。

import { reactive } from "vue";

interface ModalEntry {
  id: number;
  close: () => void;
}

const entries: ModalEntry[] = [];
let nextId = 1;

export const modalState = reactive({ count: 0 });

function sync() {
  modalState.count = entries.length;
}

/** 注册一个弹窗，返回 id；close 是 Esc 时应该做的事。 */
export function pushModal(close: () => void): number {
  const id = nextId++;
  entries.push({ id, close });
  sync();
  return id;
}

export function popModal(id: number) {
  const index = entries.findIndex((entry) => entry.id === id);
  if (index >= 0) entries.splice(index, 1);
  sync();
}

/** 是否是最上层（最上层才响应 Esc 与初始焦点）。 */
export function isTopModal(id: number): boolean {
  return entries.length > 0 && entries[entries.length - 1]!.id === id;
}

/** Esc：关闭最上层弹窗；没有弹窗时返回 false（调用方不拦截）。 */
export function handleEscape(): boolean {
  const top = entries[entries.length - 1];
  if (!top) return false;
  top.close();
  return true;
}

/** 是否有任何弹窗/抽屉打开（外壳据此给主内容加 inert）。 */
export function anyModalOpen(): boolean {
  return modalState.count > 0;
}
