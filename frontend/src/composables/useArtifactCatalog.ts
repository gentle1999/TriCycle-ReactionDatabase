import { computed } from "vue";
import { useRoute, useRouter } from "vue-router";

import { api } from "@/api";
import { catalogKey } from "@/catalogCache";
import { artifactFilterQuery, readArtifactFilters, type ArtifactFilterValues } from "@/artifactFilters";
import { ARTIFACT_SORT_FIELDS } from "@/artifactQuery";
import { ARTIFACT_PAGE_SIZE_STORAGE_KEY, CATALOG_PAGE_SIZE_MAX, DEFAULT_CATALOG_PAGE_SIZE } from "@/pagination";
import { withoutAccessState } from "@/routeAccessState";
import { useCatalogPagination } from "./useCatalogPagination";
import { useCatalogSort } from "./useCatalogSort";
import { usePaginatedQuery } from "./usePaginatedQuery";
import { useProjectContext } from "./useProjectContext";

export function useArtifactCatalog() {
  const route = useRoute();
  const router = useRouter();
  const { catalogProjectId: projectId, catalogScope: scope } = useProjectContext();
  const filters = computed(() => readArtifactFilters(route.query, Boolean(scope.value)));
  const { offset, pageSize, jumpPage, updatePageSize } = useCatalogPagination({
    storageKey: ARTIFACT_PAGE_SIZE_STORAGE_KEY,
    defaultSize: DEFAULT_CATALOG_PAGE_SIZE,
    maxSize: CATALOG_PAGE_SIZE_MAX,
  });
  const { sort, updateSort } = useCatalogSort(
    ARTIFACT_SORT_FIELDS, { sortBy: "latest_parse_at", sortDirection: "desc" },
  );
  const list = usePaginatedQuery({
    enabled: () => route.name === "artifacts" && Boolean(scope.value || projectId.value),
    offset,
    pageOptions(offset) {
      const params = {
        ...filters.value,
        ...sort.value,
        projectId: projectId.value ?? undefined,
        scope: scope.value?.scope,
        limit: pageSize.value,
        offset,
      };
      return {
        queryKey: catalogKey("artifacts", projectId.value, scope.value, params),
        queryFn: ({ signal }) => api.artifacts(params, signal),
      };
    },
    staleTime: 30_000,
    prefetchRadius: 0,
    refetchInterval(result) {
      if (scope.value || !result) return false;
      const active = result.items.some(item =>
        item.storage_status === "pending" || item.ingestion_status === "pending" || item.ingestion_status === "processing",
      );
      return active ? 5_000 : 30_000;
    },
  });

  function applyFilters(next: ArtifactFilterValues) {
    return router.push({ name: "artifacts", query: artifactFilterQuery(withoutAccessState(route.query), next) });
  }

  return {
    filters, applyFilters, sort, updateSort, pageSize, jumpPage, updatePageSize,
    artifacts: computed(() => list.data.value?.items ?? []),
    page: computed(() => list.data.value?.page ?? { total: 0, limit: pageSize.value, offset: offset.value }),
    loading: list.isLoading,
    querying: list.querying,
    error: computed(() => list.error.value?.message),
  };
}
