import { computed, type ComputedRef, type Ref } from "vue";
import { useQuery } from "@tanstack/vue-query";

import type { CatalogScope } from "@/browseScope";
import { api } from "@/api";
import type { CalculationFrameSummary, Page } from "@/types";
import type { ArtifactSort } from "@/artifactQuery";
import type { ReactionQueryFilters, ReactionSort } from "@/reactionQuery";

import { usePaginatedQuery } from "./usePaginatedQuery";

export type CatalogView = "reactions" | "frames" | "artifacts";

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

async function loadAllArtifactFrames(
  projectId: string | undefined,
  artifactFileId: string,
  signal: AbortSignal,
): Promise<Page<CalculationFrameSummary>> {
  const limit = 200;
  const firstPage = await api.frames({ projectId, artifactFileId, limit, offset: 0 }, signal);
  const remainingOffsets = Array.from(
    { length: Math.max(0, Math.ceil(firstPage.page.total / limit) - 1) },
    (_, index) => (index + 1) * limit,
  );
  const remainingPages = await Promise.all(remainingOffsets.map((offset) =>
    api.frames({ projectId, artifactFileId, limit, offset }, signal),
  ));
  const items = [firstPage, ...remainingPages]
    .flatMap((page) => page.items)
    .sort((left, right) => left.file_frame_index - right.file_frame_index);
  return { items, page: { total: firstPage.page.total, limit: items.length, offset: 0 } };
}

export function useCatalogQueries(options: CatalogQueryOptions) {
  const canBrowse = computed(() => options.scope.value !== null || options.projectId.value !== null);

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
    enabled: computed(() => options.activeView.value === "reactions" && canBrowse.value),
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
    enabled: computed(() => options.activeView.value === "reactions" && canBrowse.value),
    staleTime: 30_000,
  });

  const artifactFrames = useQuery({
    queryKey: computed(() => ["catalog", "artifact-frames", { projectId: options.expandedProjectId.value, artifactId: options.expandedArtifactId.value, all: true }]),
    queryFn: ({ signal }) => loadAllArtifactFrames(
      options.expandedProjectId.value ?? undefined,
      options.expandedArtifactId.value ?? "",
      signal,
    ),
    enabled: computed(() => options.activeView.value === "artifacts" && options.expandedProjectId.value !== null && options.expandedArtifactId.value !== null),
    staleTime: 30_000,
  });

  const frame = useQuery({
    queryKey: computed(() => ["catalog", "frame", { projectId: options.frameProjectId.value, id: options.frameId.value }]),
    queryFn: ({ signal }) => api.frame(options.frameId.value ?? "", { projectId: options.frameProjectId.value ?? undefined }, signal),
    enabled: computed(() => options.frameProjectId.value !== null && options.frameId.value !== null),
    staleTime: 60_000,
  });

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
    refetchInterval: options.scope.value ? false : 5_000,
    prefetchRadius: options.scope.value ? 0 : undefined,
  });

  const artifactPreview = useQuery({
    queryKey: computed(() => ["catalog", "artifact-preview", { id: options.artifactId.value, projectId: options.previewProjectId.value }]),
    queryFn: ({ signal }) => api.artifactPreview(options.artifactId.value ?? "", { projectId: options.previewProjectId.value ?? undefined }, signal),
    enabled: computed(() => options.activeView.value === "artifacts" && options.artifactId.value !== null),
    staleTime: 60_000,
  });

  return {
    reactions,
    reactionTotals,
    artifactFrames,
    frame,
    artifacts,
    artifactPreview,
  };
}
