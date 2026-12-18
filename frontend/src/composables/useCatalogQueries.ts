import { computed, type ComputedRef, type Ref } from "vue";
import { useQuery } from "@tanstack/vue-query";

import type { CatalogScope } from "@/browseScope";
import { useArtifactFrames, useArtifactPreview, useFrameDetail } from "@/composables/useEntityQueries";
import { api } from "@/api";
import type { ArtifactSort } from "@/artifactQuery";
import type { ReactionQueryFilters, ReactionSort } from "@/reactionQuery";

import { usePaginatedQuery } from "./usePaginatedQuery";

export type CatalogView = "reactions" | "artifacts";

interface CatalogQueryOptions {
  scope: Ref<CatalogScope | null>;
  frameProjectId: Ref<string | null>;
  previewProjectId: Ref<string | null>;
  expandedProjectId: Ref<string | null>;
  projectId: Ref<string | null>;
  activeView: ComputedRef<CatalogView>;
  reactionOffset: Ref<number>;
  reactionPageSize: Ref<number>;
  reactionFilters: Ref<ReactionQueryFilters>;
  invalidFilter: Ref<boolean>;
  reactionSort: Ref<ReactionSort>;
  artifactOffset: Ref<number>;
  artifactPageSize: Ref<number>;
  artifactSort: Ref<ArtifactSort>;
  artifactFilterId: ComputedRef<string | null>;
  artifactKindFilter: ComputedRef<string | null>;
  artifactContentShaFilter: ComputedRef<string | null>;
  artifactFilenameFilter: ComputedRef<string | null>;
  artifactStorageStatusFilter: ComputedRef<string | null>;
  artifactIngestionStatusFilter: ComputedRef<string | null>;
  frameId: Ref<string | null>;
  artifactId: Ref<string | null>;
  expandedArtifactId: Ref<string | null>;
}

export function useCatalogQueries(options: CatalogQueryOptions) {
  const canBrowse = computed(() => options.scope.value !== null || options.projectId.value !== null);

  const reactionsEnabled = computed(() =>
    options.activeView.value === "reactions" && canBrowse.value && !options.invalidFilter.value,
  );

  function reactionPageQueryKey(offset: number) {
    return ["catalog", "reactions", {
      scope: options.scope.value?.key,
      projectId: options.projectId.value,
      reactionFilters: options.reactionFilters.value,
      sort: options.reactionSort.value,
      limit: options.reactionPageSize.value,
      offset,
    }] as const;
  }

  function fetchReactionPage(offset: number, signal: AbortSignal) {
    return api.reactions({
      scope: options.scope.value?.scope,
      projectId: options.projectId.value ?? undefined,
      ...options.reactionFilters.value,
      ...options.reactionSort.value,
      limit: options.reactionPageSize.value,
      offset,
    }, signal);
  }

  const reactions = usePaginatedQuery({
    queryKey: computed(() => reactionPageQueryKey(options.reactionOffset.value)),
    enabled: reactionsEnabled,
    offset: options.reactionOffset,
    fetchPage: fetchReactionPage,
    queryKeyForOffset: reactionPageQueryKey,
    prefetchRadius: options.scope.value ? 0 : undefined,
    staleTime: 30_000,
  });

  // A filter's child totals are shared by every page and sort order. Load
  // them separately so pagination and prefetch never wait for aggregation.
  const reactionTotals = useQuery({
    queryKey: computed(() => ["catalog", "reactions", {
      scope: options.scope.value?.key,
      projectId: options.projectId.value,
      reactionFilters: options.reactionFilters.value,
      totals: true,
    }]),
    queryFn: ({ signal }) => api.reactions({
      scope: options.scope.value?.scope,
      projectId: options.projectId.value ?? undefined,
      ...options.reactionFilters.value,
      totalsOnly: true,
      limit: 1,
      offset: 0,
    }, signal),
    enabled: reactionsEnabled,
    staleTime: 30_000,
  });

  const artifactFrames = useArtifactFrames(
    options.expandedProjectId,
    computed(() => options.activeView.value === "artifacts" ? options.expandedArtifactId.value : null),
  );
  const frame = useFrameDetail(options.frameProjectId, options.frameId);

  function artifactPageQueryKey(offset: number) {
    return ["catalog", "artifacts", {
      artifactId: options.artifactFilterId.value,
      artifactKind: options.artifactKindFilter.value,
      contentSha256: options.artifactContentShaFilter.value,
      originalFilenameContains: options.artifactFilenameFilter.value,
      scope: options.scope.value?.key,
      projectId: options.projectId.value,
      storageStatus: options.artifactStorageStatusFilter.value,
      ingestionStatus: options.artifactIngestionStatusFilter.value,
      sort: options.artifactSort.value,
      limit: options.artifactPageSize.value,
      offset,
    }] as const;
  }

  function fetchArtifactPage(offset: number, signal: AbortSignal) {
    return api.artifacts({
      artifactId: options.artifactFilterId.value ?? undefined,
      artifactKind: options.artifactKindFilter.value ?? undefined,
      contentSha256: options.artifactContentShaFilter.value ?? undefined,
      originalFilenameContains: options.artifactFilenameFilter.value ?? undefined,
      scope: options.scope.value?.scope,
      projectId: options.projectId.value ?? undefined,
      storageStatus: options.artifactStorageStatusFilter.value ?? undefined,
      ingestionStatus: options.artifactIngestionStatusFilter.value ?? undefined,
      ...options.artifactSort.value,
      limit: options.artifactPageSize.value,
      offset,
    }, signal);
  }

  const artifacts = usePaginatedQuery({
    queryKey: computed(() => artifactPageQueryKey(options.artifactOffset.value)),
    enabled: computed(() =>
      options.activeView.value === "artifacts" && canBrowse.value,
    ),
    offset: options.artifactOffset,
    fetchPage: fetchArtifactPage,
    queryKeyForOffset: artifactPageQueryKey,
    staleTime: 30_000,
    // Keep parsing progress live without repeating the full sort for idle pages.
    refetchInterval: result => {
      if (options.scope.value || !result) return false;
      const active = result.items.some(item =>
        item.storage_status === "pending" || item.ingestion_status === "pending" || item.ingestion_status === "processing",
      );
      return active ? 5_000 : 30_000;
    },
    prefetchRadius: 0,
  });

  const artifactPreview = useArtifactPreview(
    options.previewProjectId,
    computed(() => options.activeView.value === "artifacts" ? options.artifactId.value : null),
  );

  return {
    reactions,
    reactionTotals,
    artifactFrames,
    frame,
    artifacts,
    artifactPreview,
  };
}
