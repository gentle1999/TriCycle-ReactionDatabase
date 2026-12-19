import { computed, shallowRef } from "vue";
import { useRoute, useRouter, type LocationQuery, type LocationQueryRaw } from "vue-router";

import { loadPageSize, normalizePageSize, savePageSize } from "@/pagination";
import { withoutAccessState } from "@/routeAccessState";

interface CatalogPaginationOptions {
  storageKey: string;
  defaultSize: number;
  maxSize: number;
  prefix?: string;
  navigationQuery?: (query: LocationQuery) => LocationQueryRaw;
}

/** The URL owns the page number. Only the per-catalog page size is a preference. */
export function useCatalogPagination({
  storageKey, defaultSize, maxSize, prefix = "", navigationQuery = withoutAccessState,
}: CatalogPaginationOptions) {
  const route = useRoute();
  const router = useRouter();
  const pageKey = prefix + "page";
  const pageSize = shallowRef(loadPageSize(storageKey, defaultSize, maxSize));
  const resetting = shallowRef(false);
  const offset = computed(() => {
    if (resetting.value) return 0;
    const value = route.query[pageKey];
    const page = Number(Array.isArray(value) ? value[0] : value);
    const start = (page - 1) * pageSize.value;
    return Number.isSafeInteger(page) && page > 0 && Number.isSafeInteger(start) ? start : 0;
  });

  function jumpPage(nextOffset: number, replace = false) {
    const page = Math.floor(nextOffset / pageSize.value) + 1;
    const query = { ...navigationQuery(route.query), [pageKey]: page > 1 ? String(page) : undefined };
    return replace ? router.replace({ query, hash: route.hash }) : router.push({ query, hash: route.hash });
  }

  async function updatePageSize(value: number) {
    const next = normalizePageSize(value, pageSize.value, maxSize);
    if (next === pageSize.value) return;
    // Do not request the old page number with the new limit during navigation.
    resetting.value = true;
    pageSize.value = next;
    savePageSize(storageKey, next, maxSize);
    try {
      await jumpPage(0, true);
    } finally {
      resetting.value = false;
    }
  }

  return { pageSize, offset, jumpPage, updatePageSize };
}
