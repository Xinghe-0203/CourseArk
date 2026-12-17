// 验证窗与主窗隔离。只传递学习通域内的会话字段，不记录 Cookie 值。
function validDomain(value) {
  return typeof value === "string" && /^\.?(?:[a-z0-9-]+\.)*chaoxing\.com$/i.test(value);
}

function toElectronCookie(cookie) {
  if (!cookie || typeof cookie.name !== "string" || !cookie.name || typeof cookie.value !== "string") return null;
  const domain = cookie.domain || ".chaoxing.com";
  const path = cookie.path || "/";
  if (!validDomain(domain) || typeof path !== "string" || !path.startsWith("/")) return null;
  const host = domain.replace(/^\./, "");
  const item = { url: "https://" + host + path, name: cookie.name, value: cookie.value, path };
  if (domain.startsWith(".")) item.domain = domain;
  const expires = Number(cookie.expires ?? 0);
  if (!Number.isFinite(expires)) return null;
  if (expires > 0) {
    if (expires <= Date.now() / 1000) return null;
    item.expirationDate = expires;
  }
  for (const flag of ["secure", "httpOnly"]) {
    if (typeof cookie[flag] === "boolean") item[flag] = cookie[flag];
  }
  const sameSite = { Strict: "strict", Lax: "lax", None: "no_restriction" }[cookie.sameSite];
  if (sameSite) item.sameSite = sameSite;
  return item;
}

async function injectChaoxingCookies(ses, cookies) {
  let injected = 0;
  for (const cookie of Array.isArray(cookies) ? cookies : []) {
    const item = toElectronCookie(cookie);
    if (!item) continue;
    try {
      await ses.cookies.set(item);
      injected += 1;
    } catch {
      // 会话已过期时用户可在独立窗口重新登录。
    }
  }
  return injected;
}

async function captureChaoxingCookies(ses) {
  // 此处只接收验证窗的临时分区。主域筛选可能遗漏仅属于子域的 Cookie。
  const items = await ses.cookies.get({});
  return items.filter((item) => validDomain(item.domain)).map((item) => ({
    name: item.name,
    value: item.value,
    domain: item.domain,
    path: item.path,
    expires: item.expirationDate,
    secure: item.secure,
    httpOnly: item.httpOnly,
    sameSite: { strict: "Strict", lax: "Lax", no_restriction: "None" }[item.sameSite],
  }));
}

module.exports = { injectChaoxingCookies, captureChaoxingCookies };
