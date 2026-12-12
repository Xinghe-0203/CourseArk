// 本机系统通知：任务跑完/失败时提醒（浏览器 Notification API，零依赖、不外发数据）。

export function notificationsSupported(): boolean {
  return typeof window !== "undefined" && "Notification" in window;
}

export function notificationPermission(): NotificationPermission | "unsupported" {
  if (!notificationsSupported()) return "unsupported";
  return Notification.permission;
}

export async function requestNotificationPermission(): Promise<NotificationPermission | "unsupported"> {
  if (!notificationsSupported()) return "unsupported";
  try {
    return await Notification.requestPermission();
  } catch {
    return Notification.permission;
  }
}

/**
 * 发一条本机通知。页面在前台且可见时不打扰（用户自己看得到界面）。
 * 返回是否真的发了通知。
 */
export function notify(
  title: string,
  body: string,
  options: { tag?: string; onClick?: () => void } = {},
): boolean {
  if (!notificationsSupported() || Notification.permission !== "granted") return false;
  if (typeof document !== "undefined" && document.visibilityState === "visible") return false;
  try {
    const notification = new Notification(title, { body, tag: options.tag, silent: false });
    if (options.onClick) {
      notification.onclick = () => {
        try {
          window.focus();
        } catch {
          /* 有些环境不允许 focus，忽略 */
        }
        options.onClick!();
        notification.close();
      };
    }
    return true;
  } catch {
    // 某些环境（无通知服务）构造会抛错：静默降级，不影响任务
    return false;
  }
}
