function isInternalNavigation(candidateUrl, backendOrigin) {
  try {
    return new URL(candidateUrl).origin === new URL(backendOrigin).origin;
  } catch {
    return false;
  }
}

function externalHttpUrl(candidateUrl) {
  try {
    const target = new URL(candidateUrl);
    if (!new Set(["http:", "https:"]).has(target.protocol)) return null;
    if (target.username || target.password) return null;
    return target.href;
  } catch {
    return null;
  }
}

function isExamPage(candidateUrl) {
  if (typeof candidateUrl !== "string" || /[\s\\]/.test(candidateUrl)) return false;
  try {
    const url = new URL(candidateUrl);
    return url.protocol === "https:" && !url.username && !url.password && !url.port &&
      /^(?:[a-z0-9-]+\.)*chaoxing\.com$/i.test(url.hostname) &&
      /^\/exam-ans\/exam\/test\/reVersionTestStartNew\/?$/.test(url.pathname) &&
      ["courseId", "classId", "tId", "id", "enc"].every((key) =>
        url.searchParams.getAll(key).length === 1 && url.searchParams.get(key).trim());
  } catch {
    return false;
  }
}

module.exports = { isInternalNavigation, externalHttpUrl, isExamPage };
