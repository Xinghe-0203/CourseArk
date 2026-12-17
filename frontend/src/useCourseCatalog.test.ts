import { effectScope, nextTick, ref } from "vue";
import { describe, expect, it, vi } from "vitest";
import { capturedExamPrefill, examUrlError, matchesExamSession, prefilledCourse } from "./catalog";
import type { CatalogResponse, Course } from "./types";
import { useCourseCatalog, type CatalogTarget } from "./useCourseCatalog";

const base: CatalogTarget = { accountId: "account", courseId: "course", classId: "first", kind: "work" };
const response = (group: string): CatalogResponse => ({
  account_id: "account",
  course_id: "course",
  class_id: group,
  kind: "work",
  items: [{ id: group, title: group }],
});

describe("多班级任务", () => {
  it("较早的响应不会覆盖新班级，取消选择会清空条目", async () => {
    const target = ref<CatalogTarget | null>(base);
    const scope = effectScope();
    let resolveFirst!: (value: CatalogResponse) => void;
    const first = new Promise<CatalogResponse>((resolve) => { resolveFirst = resolve; });
    const read = vi.fn().mockReturnValueOnce(first).mockResolvedValueOnce(response("second"));
    const state = scope.run(() => useCourseCatalog(target, read))!;
    expect(state.catalogLoading.value).toBe(true);
    target.value = { ...base, classId: "second" };
    await nextTick();
    await nextTick();
    expect(read).toHaveBeenLastCalledWith("account", "course", "second", "work", false);
    expect(state.catalog.value?.class_id).toBe("second");
    resolveFirst(response("first"));
    await nextTick();
    expect(state.catalog.value?.class_id).toBe("second");
    state.catalogSelected.value = ["second"];
    target.value = null;
    await nextTick();
    expect(state.catalog.value).toBeNull();
    expect(state.catalogSelected.value).toEqual([]);
    expect(state.catalogLoading.value).toBe(false);
    scope.stop();
  });

  it("拒绝班级不匹配的目录，刷新后显示缓存提示", async () => {
    const target = ref<CatalogTarget | null>(base);
    const scope = effectScope();
    const read = vi.fn().mockResolvedValueOnce(response("wrong"))
      .mockResolvedValueOnce({ ...response("first"), from_cache: true, error: "网络中断" });
    const state = scope.run(() => useCourseCatalog(target, read))!;
    await nextTick();
    expect(state.catalogError.value).toContain("不一致");
    expect(state.catalog.value).toBeNull();
    await state.loadCatalog(true);
    expect(state.catalog.value?.error).toBe("网络中断");
    expect(state.catalogError.value).toBe("");
    scope.stop();
  });

  it("预选课程时同一课程有多个班级必须精确匹配", () => {
    const courses = ["first", "second"].map((class_id) => ({
      course_id: "course", class_id, if_open: true, name: "测试课程",
      author: "", mission_fn: 0, mission_all: 10, cpi: "",
    } satisfies Course));
    expect(prefilledCourse(courses, { courseId: "course" })).toBeUndefined();
    expect(prefilledCourse(courses, { courseId: "course", classId: "second" })).toEqual(courses[1]);
    expect(prefilledCourse([courses[0]], { courseId: "course" })).toEqual(courses[0]);
    expect(prefilledCourse([{ ...courses[0], if_open: false }], { courseId: "course" })).toBeUndefined();
  });

  it("链接只允许平台 HTTPS，且所属班级与当前选择一致", () => {
    const course = { course_id: "course", class_id: "first" };
    const url = "https://mooc1.chaoxing.com/exam-ans/exam/test/reVersionTestStartNew?courseId=course&classId=first&tId=t&id=i";
    expect(examUrlError(url, course)).toBe("");
    expect(examUrlError(url.replace("first", "second"), course)).toContain("不一致");
    for (const other of ["http://mooc1.chaoxing.com", "https://chaoxing.com.example.org",
      "https://user@mooc1.chaoxing.com", "https://mooc1.chaoxing.com:8443"]) {
      expect(examUrlError(url.replace("https://mooc1.chaoxing.com", other), course)).toContain("HTTPS");
    }
  });
});


describe("验证窗带回的地址", () => {
  const url = "https://mooc1.chaoxing.com/exam-ans/exam/test/reVersionTestStartNew?courseId=c&classId=k&tId=t&id=i&enc=sample";

  it("只允许原账号和本次验证对应的会话预填", () => {
    const prefill = capturedExamPrefill("a", url)!;
    expect(prefill).toEqual({ accountId: "a", classId: "k", courseId: "c", feature: "exam", examUrl: url });
    expect(matchesExamSession(prefill, { id: "a" })).toBe(false);
    prefill.sessionRevision = "new";
    expect(matchesExamSession(prefill, { id: "a", session: { revision: "new" } })).toBe(true);
    expect(matchesExamSession(prefill, { id: "b", session: { revision: "new" } })).toBe(false);
    expect(matchesExamSession(prefill, { id: "a", session: { revision: "old" } })).toBe(false);
  });

  it("不预填作业页、缺失签名、重复班级和外站页面", () => {
    expect(capturedExamPrefill("", url)).toBeNull();
    for (const invalid of [url + "&classId=other", url.replace("reVersionTestStartNew", "doHomeWorkNew"),
      url.replace(".com", ".com.example.org"), url.replace("&enc=sample", "")]) {
      expect(capturedExamPrefill("a", invalid)).toBeNull();
    }
  });
});
