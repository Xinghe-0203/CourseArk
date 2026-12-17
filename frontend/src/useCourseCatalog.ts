import { onScopeDispose, ref, watch, type Ref } from "vue";
import { api, describeError } from "./api";
import type { CatalogKind } from "./catalog";
import type { CatalogResponse } from "./types";

export interface CatalogTarget {
  accountId: string;
  courseId: string;
  classId: string;
  kind: CatalogKind;
}

/** 目录和已选条目只属于当前账号、课程、班级、功能组合。 */
export function useCourseCatalog(
  target: Readonly<Ref<CatalogTarget | null>>,
  fetchCatalog = api.accounts.catalog,
) {
  const catalog = ref<CatalogResponse | null>(null);
  const catalogLoading = ref(false);
  const catalogError = ref("");
  const catalogSelected = ref<string[]>([]);
  let sequence = 0;

  async function loadCatalog(refresh = false) {
    const request = ++sequence;
    const selected = target.value;
    catalog.value = null;
    catalogSelected.value = [];
    catalogError.value = "";
    catalogLoading.value = !!selected;
    if (!selected) return;
    const { accountId, courseId, classId, kind } = selected;
    try {
      const result = await fetchCatalog(accountId, courseId, classId, kind, refresh);
      if (sequence !== request) return;
      if (
        result.account_id !== accountId ||
        result.course_id !== courseId ||
        result.class_id !== classId ||
        result.kind !== kind
      ) {
        catalogError.value = "目录与所选课程或班级不一致，请刷新列表";
        return;
      }
      catalog.value = result;
    } catch (error) {
      if (sequence === request) catalogError.value = describeError(error);
    } finally {
      if (sequence === request) catalogLoading.value = false;
    }
  }

  watch(target, () => void loadCatalog(), { immediate: true });
  onScopeDispose(() => {
    sequence++;
  });

  return { catalog, catalogLoading, catalogError, catalogSelected, loadCatalog };
}
