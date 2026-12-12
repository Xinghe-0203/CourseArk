// 确认框（promise 形态）：破坏性操作必须二次确认，可以要求用户输入指定文字。

import { reactive } from "vue";

export interface ConfirmOptions {
  title: string;
  message: string;
  confirmText?: string;
  cancelText?: string;
  /** 破坏性操作：确认按钮用危险色 */
  danger?: boolean;
  /** 需要用户输入这段文字才能确认（清空、删除大量数据时用） */
  requireText?: string;
  /** 补充说明（逐条列在消息下方） */
  details?: string[];
}

interface ConfirmState {
  open: boolean;
  options: ConfirmOptions | null;
}

export const confirmState = reactive<ConfirmState>({ open: false, options: null });
let resolver: ((ok: boolean) => void) | null = null;

export function confirmDialog(options: ConfirmOptions): Promise<boolean> {
  // 上一个确认框还开着时：先按取消收掉，避免 promise 永远悬着
  resolver?.(false);
  confirmState.options = options;
  confirmState.open = true;
  return new Promise<boolean>((resolve) => {
    resolver = (ok: boolean) => {
      confirmState.open = false;
      confirmState.options = null;
      resolver = null;
      resolve(ok);
    };
  });
}

export function resolveConfirm(ok: boolean) {
  resolver?.(ok);
}

/** 便捷写法：await confirm({...}) */
export const confirm = confirmDialog;
