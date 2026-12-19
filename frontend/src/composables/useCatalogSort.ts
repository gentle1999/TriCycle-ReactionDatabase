import { computed } from "vue";
import { useRoute, useRouter, type LocationQueryRaw } from "vue-router";

import { withoutAccessState } from "@/routeAccessState";

type Sort<T extends string> = { sortBy: T; sortDirection: "asc" | "desc" };

// Resolve before the first fetch, including reloads and browser history navigation.
export function useCatalogSort<T extends string>(
  fields: readonly T[],
  fallback: Sort<T>,
  searchField?: string | (() => string | undefined),
  prefix = "",
) {
  const route = useRoute();
  const router = useRouter();
  const similarityKey = typeof searchField === "string" ? prefix + searchField : undefined;
  const sortKey = prefix + "sort_by";
  const directionKey = prefix + "sort_direction";
  const search = computed(() => {
    const value = typeof searchField === "function" ? searchField() : similarityKey && route.query[similarityKey];
    return typeof value === "string" ? value.trim() : "";
  });
  const sort = computed<Sort<T>>(() => {
    const field = fields.find(item => item === route.query[sortKey]);
    const direction = route.query[directionKey];
    const similarity = search.value && fields.find(item => item === "similarity");
    if (!field || field === "similarity" || field === "default") {
      return similarity ? { sortBy: similarity, sortDirection: "desc" } : fallback;
    }
    return {
      sortBy: field,
      sortDirection: direction === "asc" || direction === "desc" ? direction : fallback.sortDirection,
    };
  });

  function updateSort(next: Sort<T>): void {
    void router.push({
      hash: route.hash,
      query: {
        ...withoutAccessState(route.query),
        [prefix + "page"]: undefined,
        [sortKey]: next.sortBy,
        [directionKey]: next.sortBy === "similarity" ? "desc"
          : next.sortBy === "default" ? fallback.sortDirection : next.sortDirection,
      },
    });
  }

  // Similarity requires a search input. Change both in one navigation so a
  // reload cannot issue a similarity request without its reference structure.
  let beforeSearch: Sort<T> | undefined;
  function searchQuery(value = ""): LocationQueryRaw {
    if (!searchField || value === search.value) return {};
    const input = similarityKey ? { [similarityKey]: value || undefined } : {};
    if (value) {
      if (sort.value.sortBy !== "similarity") beforeSearch = sort.value;
      return { ...input, [sortKey]: "similarity", [directionKey]: "desc" };
    }
    const previous = sort.value.sortBy === "similarity" ? beforeSearch : sort.value;
    beforeSearch = undefined;
    return { ...input, [sortKey]: previous?.sortBy, [directionKey]: previous?.sortDirection };
  }

  const sortBy = computed({
    get: () => sort.value.sortBy,
    set: (sortBy: T) => updateSort({ ...sort.value, sortBy }),
  });
  const sortDirection = computed({
    get: () => sort.value.sortDirection,
    set: (sortDirection: Sort<T>["sortDirection"]) => updateSort({ ...sort.value, sortDirection }),
  });
  return { sort, sortBy, sortDirection, updateSort, search, searchQuery };
}
