import { computed, type Ref } from "vue";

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

export function useGeometryQueries({
  projectId, topologyId, scope, offset, pageSize, sort, topologySmiles, advancedFilters, thermodynamicOnly, disabled,
}: {
  projectId: Ref<string | null>;
  topologyId: Ref<string | undefined>;
  scope: Ref<CatalogScope | null>;
  offset: Ref<number>;
  pageSize: Ref<number>;
  sort: Ref<GeometrySort>;
  topologySmiles: Ref<string>;
  advancedFilters: Ref<GeometryQueryFilters | null>;
  thermodynamicOnly: Ref<boolean>;
  disabled: Ref<boolean>;
}) {
  const activeFilters = computed<GeometryQueryFilters>(() => {
    const constraints = {
      projectId: scope.value ? undefined : projectId.value ?? undefined,
      topologyId: topologyId.value,
    };
    if (advancedFilters.value) return { ...advancedFilters.value, ...constraints };
    const smiles = topologySmiles.value.trim();
    return {
      ...constraints,
      similaritySmiles: smiles || undefined,
      similarityMetric: smiles ? "tanimoto" : undefined,
      thermodynamicOnly: thermodynamicOnly.value,
    };
  });
  return usePaginatedQuery({
    queryKey: computed(() => geometryPageQueryKey(activeFilters.value, sort.value, pageSize.value, offset.value, scope.value?.key)),
    enabled: computed(() => !disabled.value && (scope.value !== null || projectId.value !== null)),
    prefetchRadius: scope.value ? 0 : undefined,
    offset,
    fetchPage: (pageOffset, signal) =>
      fetchGeometryPage(activeFilters.value, sort.value, pageSize.value, pageOffset, signal, scope.value?.scope),
    queryKeyForOffset: (pageOffset) => geometryPageQueryKey(activeFilters.value, sort.value, pageSize.value, pageOffset, scope.value?.key),
    staleTime: 30_000,
  });
}
