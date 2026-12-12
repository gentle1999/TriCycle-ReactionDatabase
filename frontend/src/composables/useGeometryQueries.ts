import { computed, type Ref } from "vue";
import { useQuery } from "@tanstack/vue-query";

import type { CatalogScope } from "@/browseScope";
import { api } from "@/api";
import type { GeometryQueryFilters, GeometrySort } from "@/geometryQuery";

import { usePaginatedQuery } from "./usePaginatedQuery";

function geometryPageQueryKey(
  filters: GeometryQueryFilters,
  sort: GeometrySort,
  pageSize: number,
  offset: number,
  scope?: string,
) {
  return ["geometries", { scope, filters, sort, offset, limit: pageSize }] as const;
}

function fetchGeometryPage(
  filters: GeometryQueryFilters,
  sort: GeometrySort,
  pageSize: number,
  offset: number,
  signal: AbortSignal,
  scope?: string,
) {
  return api.geometries(
    {
      ...filters,
      scope,
      ...sort,
      limit: pageSize,
      offset,
    },
    signal,
  );
}

export function useGeometryQueries(
  projectId: Ref<string | null>,
  geometryId: Ref<string | null>,
  offset: Ref<number>,
  pageSize: Ref<number>,
  sort: Ref<GeometrySort>,
  topologySmiles: Ref<string> = computed(() => ""),
  advancedFilters: Ref<GeometryQueryFilters | null> = computed(() => null),
  thermodynamicOnly: Ref<boolean> = computed(() => true),
  scope: Ref<CatalogScope | null> = computed(() => null),
  showTopologies: Ref<boolean> = computed(() => false),
) {
  const catalogProjectId = computed(() => scope.value ? undefined : projectId.value ?? undefined);
  const activeFilters = computed<GeometryQueryFilters>(() => {
    if (advancedFilters.value) {
      return { ...advancedFilters.value, projectId: catalogProjectId.value };
    }
    const smiles = topologySmiles.value.trim();
    return {
      projectId: catalogProjectId.value,
      similaritySmiles: smiles || undefined,
      similarityMetric: smiles ? "tanimoto" : undefined,
      thermodynamicOnly: thermodynamicOnly.value,
    };
  });
  const list = usePaginatedQuery({
    queryKey: computed(() => geometryPageQueryKey(activeFilters.value, sort.value, pageSize.value, offset.value, scope.value?.key)),
    enabled: computed(() => !showTopologies.value && (scope.value !== null || projectId.value !== null)),
    prefetchRadius: scope.value ? 0 : undefined,
    offset,
    fetchPage: (pageOffset, signal) =>
      fetchGeometryPage(activeFilters.value, sort.value, pageSize.value, pageOffset, signal, scope.value?.scope),
    queryKeyForOffset: (pageOffset) => geometryPageQueryKey(activeFilters.value, sort.value, pageSize.value, pageOffset, scope.value?.key),
    staleTime: 30_000,
  });

  const detail = useQuery({
    queryKey: computed(() => ["geometry", { projectId: projectId.value, geometryId: geometryId.value }]),
    queryFn: ({ signal }) =>
      api.geometry(
        geometryId.value ?? "",
        { projectId: projectId.value ?? undefined },
        signal,
      ),
    enabled: computed(() => projectId.value !== null && geometryId.value !== null),
    staleTime: 60_000,
  });

  return { list, detail };
}
