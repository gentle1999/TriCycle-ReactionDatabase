import { useQuery } from "@tanstack/vue-query";
import { computed } from "vue";
import { useRoute, useRouter } from "vue-router";

import { api } from "@/api";
import { catalogKey } from "@/catalogCache";
import { filterLocation, invalidFilterMessage, reactionControlQuery, reactionControls, readFilter } from "@/catalogFilterUrl";
import { DEFAULT_REACTION_PAGE_SIZE, REACTION_PAGE_SIZE_MAX, REACTION_PAGE_SIZE_STORAGE_KEY } from "@/pagination";
import { REACTION_SORT_FIELDS, type ReactionQueryFilters, type ReactionSortBy } from "@/reactionQuery";
import { useCatalogPagination } from "./useCatalogPagination";
import { useCatalogSort } from "./useCatalogSort";
import { usePaginatedQuery } from "./usePaginatedQuery";
import { useProjectContext } from "./useProjectContext";

export function useReactionCatalog() {
  const route = useRoute();
  const router = useRouter();
  const { catalogProjectId: projectId, catalogScope: scope } = useProjectContext();
  const { offset, pageSize, jumpPage, updatePageSize } = useCatalogPagination({
    storageKey: REACTION_PAGE_SIZE_STORAGE_KEY,
    defaultSize: DEFAULT_REACTION_PAGE_SIZE,
    maxSize: REACTION_PAGE_SIZE_MAX,
  });
  const { sort, sortBy, sortDirection, search, searchQuery } = useCatalogSort<ReactionSortBy>(
    [...REACTION_SORT_FIELDS.map(field => field.value), "similarity"],
    { sortBy: "created_at", sortDirection: "desc" },
    "similarity_reaction_smiles",
  );
  const expression = computed(() => readFilter(route, "reaction"));
  const invalidFilter = computed(() => expression.value === null);
  const filters = computed<ReactionQueryFilters>(() => ({
    ...reactionControls(route.query),
    filterExpression: expression.value ?? undefined,
    similarityReactionSmiles: search.value || undefined,
  }));

  function applyFilters(next: ReactionQueryFilters) {
    return router.push(filterLocation(route, {
      ...searchQuery(next.similarityReactionSmiles),
      ...reactionControlQuery(next),
    }, next.filterExpression));
  }

  const enabled = computed(() => route.name === "reactions" && !invalidFilter.value && Boolean(scope.value || projectId.value));
  const request = computed(() => ({
    ...filters.value,
    scope: scope.value?.scope,
    projectId: projectId.value ?? undefined,
  }));
  const list = usePaginatedQuery({
    enabled,
    offset,
    prefetchRadius: () => scope.value ? 0 : undefined,
    pageOptions(offset) {
      const limit = pageSize.value;
      const params = { ...request.value, ...sort.value, limit, offset };
      return {
        queryKey: catalogKey("reactions", projectId.value, scope.value, params),
        queryFn: ({ signal }) => api.reactions(params, signal),
      };
    },
    staleTime: 30_000,
  });

  // Child totals are shared across page changes, sorting and adjacent-page prefetches.
  const totals = useQuery(computed(() => {
    const params = { ...request.value, totalsOnly: true, limit: 1, offset: 0 };
    return {
      queryKey: catalogKey("reactions", projectId.value, scope.value, params),
      queryFn: ({ signal }: { signal: AbortSignal }) => api.reactions(params, signal),
      enabled: enabled.value,
      staleTime: 30_000,
    };
  }));

  return {
    filters, invalidFilter, applyFilters, sortBy, sortDirection, pageSize, jumpPage, updatePageSize,
    reactions: computed(() => list.data.value?.items ?? []),
    page: computed(() => list.data.value?.page ?? { total: 0, limit: pageSize.value, offset: offset.value }),
    totals: totals.data,
    loading: list.isLoading,
    querying: list.querying,
    error: computed(() => invalidFilter.value ? invalidFilterMessage() : list.error.value?.message),
  };
}
