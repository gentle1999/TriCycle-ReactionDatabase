import { computed, type Ref } from "vue";

import type { CatalogScope } from "@/browseScope";
import { api } from "@/api";
import { catalogKey } from "@/catalogCache";
import type { GeometryQueryFilters, GeometrySort } from "@/geometryQuery";

import { usePaginatedQuery } from "./usePaginatedQuery";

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
    enabled: () => !disabled.value && (scope.value !== null || projectId.value !== null),
    prefetchRadius: () => scope.value ? 0 : undefined,
    offset,
    pageOptions(pageOffset) {
      const params = {
        ...activeFilters.value,
        ...sort.value,
        scope: scope.value?.scope,
        limit: pageSize.value,
        offset: pageOffset,
      };
      return {
        queryKey: catalogKey("geometries", projectId.value, scope.value, params),
        queryFn: ({ signal }) => api.geometries(params, signal),
      };
    },
    staleTime: 30_000,
  });
}
