import { api } from "../api";
import type { Account } from "../types";

export function accountTitle(account: Account) {
  if (account.display_name && (!account.label || /^账号 \d+$/.test(account.label)))
    return account.display_name;
  return account.label || account.display_name || account.username_masked || "账号";
}

export function syncText(account: Account) {
  const progress = account.sync_progress;
  if (!progress) return "正在读取课程名单…";
  const cached = progress.cached ? `，复用 ${progress.cached} 门近期进度` : "";
  return `进度更新 ${progress.done}/${progress.total}${cached}`;
}

export function loginNotice(result: { started: boolean; reason: string; auto_sync?: boolean }) {
  if (!result.started) return result.reason || "验证登录没有开始";
  return result.auto_sync ? "正在验证登录，通过后自动同步课程" : "正在验证登录";
}

/** 验证接口返回 started 时后台刚开始登录，旧 Cookie 仍可能存在。 */
export async function verifyAndSyncAccount(accountId: string) {
  const request = await api.accounts.session(accountId);
  if (!request.started) throw new Error(request.reason || "验证登录没有开始");
  // 新版服务会在登录成功时自动接续。旧版需等验证结束后显式发起同步。
  if (request.auto_sync) return request;
  const deadline = Date.now() + 90_000;
  while (Date.now() < deadline) {
    const session = await api.accounts.sessionStatus(accountId);
    if (!session.fetching) {
      if (!session.last_result?.ok || !session.has_session)
        throw new Error(session.last_result?.message || "未取得有效登录会话，未开始同步课程");
      const result = await api.accounts.sync(accountId);
      return { ...result, auto_sync: false };
    }
    await new Promise((resolve) => setTimeout(resolve, 1000));
  }
  throw new Error("登录验证仍未结束。请稍后查看账号状态，验证通过后再同步课程");
}
