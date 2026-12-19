import { keepPreviousData, useQuery, useQueryClient, type QueryKey } from "@tanstack/vue-query";
import { computed, toValue, watch, type MaybeRefOrGetter } from "vue";

import { configuredInteger } from "@/envNumbers";
import type { Page } from "@/types";

const DEFAULT_PAGE_PREFETCH_RADIUS = configuredInteger(import.meta.env.VITE_PAGE_PREFETCH_RADIUS, 3, 0);

interface PaginatedQueryOptions<TPage extends Page<unknown>> {
  enabled: MaybeRefOrGetter<boolean>;
  offset: MaybeRefOrGetter<number>;
  pageOptions: (offset: number) => {
    queryKey: QueryKey;
    queryFn: (context: { signal: AbortSignal }) => Promise<TPage>;
  };
  staleTime: number;
  prefetchRadius?: MaybeRefOrGetter<number | undefined>;
  refetchInterval?: (result: TPage | undefined) => number | false;
}

/** Build the key and fetcher from the same snapshot for both displayed and prefetched pages. */
export function usePaginatedQuery<TPage extends Page<unknown>>(options: PaginatedQueryOptions<TPage>) {
  const queryClient = useQueryClient();
  const query = useQuery<TPage>(computed(() => ({
    ...options.pageOptions(toValue(options.offset)),
    enabled: toValue(options.enabled),
    staleTime: options.staleTime,
    refetchInterval: query => options.refetchInterval?.(query.state.data) ?? false,
    placeholderData: keepPreviousData,
  })));

  watch([query.data, query.isPlaceholderData], ([result, placeholder]) => {
    if (!result || placeholder || !toValue(options.enabled) || result.page.offset !== toValue(options.offset)) return;
    const radius = toValue(options.prefetchRadius) ?? DEFAULT_PAGE_PREFETCH_RADIUS;
    const { offset, limit, total } = result.page;
    if (limit <= 0 || total <= 0 || radius <= 0) return;
    const before = Math.min(radius, Math.floor(offset / limit));
    const after = Math.min(radius, Math.floor((total - offset - 1) / limit));
    for (let step = -before; step <= after; step++) {
      if (step === 0) continue;
      const adjacent = offset + step * limit;
      void queryClient.prefetchQuery({
        ...options.pageOptions(adjacent),
        staleTime: options.staleTime,
      });
    }
  });

  const querying = computed(() => query.isFetching.value && (query.isLoading.value || query.isPlaceholderData.value));
  return { ...query, querying };
}
