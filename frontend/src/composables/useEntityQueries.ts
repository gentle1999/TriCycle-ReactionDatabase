import { useQuery } from "@tanstack/vue-query";
import { computed, type Ref } from "vue";

import { api } from "@/api";
import { queryClient } from "@/queryClient";
import type { CalculationFrameSummary, GeometryDetail, Page } from "@/types";

type EntityId = Readonly<Ref<string | null | undefined>>;

// Use the owning project and entity ID across drawers and standalone routes.
export function useFrameDetail(projectId: EntityId, id: EntityId) {
  return useQuery({
    queryKey: computed(() => ["catalog", "frame", { projectId: projectId.value, id: id.value }] as const),
    queryFn: ({ signal, queryKey: [, , key] }) => api.frame(key.id!, { projectId: key.projectId! }, signal),
    enabled: computed(() => Boolean(projectId.value && id.value)),
    staleTime: 60_000,
  });
}

export function useGeometryDetail(projectId: EntityId, geometryId: EntityId) {
  return useQuery({
    queryKey: computed(() => ["geometry", { projectId: projectId.value, geometryId: geometryId.value }] as const),
    queryFn: ({ signal, queryKey: [, key] }) => api.geometry(key.geometryId!, { projectId: key.projectId! }, signal),
    enabled: computed(() => Boolean(projectId.value && geometryId.value)),
    staleTime: 60_000,
  });
}

export function useArtifactPreview(projectId: EntityId, id: EntityId) {
  return useQuery({
    queryKey: computed(() => ["catalog", "artifact-preview", { projectId: projectId.value, id: id.value }] as const),
    queryFn: ({ signal, queryKey: [, , key] }) => api.artifactPreview(key.id!, { projectId: key.projectId! }, signal),
    enabled: computed(() => Boolean(projectId.value && id.value)),
    staleTime: 60_000,
  });
}

export function useArtifactFrames(projectId: EntityId, artifactId: EntityId) {
  return useQuery({
    queryKey: computed(() => ["catalog", "artifact-frames", { projectId: projectId.value, artifactId: artifactId.value, all: true }] as const),
    queryFn: ({ signal, queryKey: [, , key] }) => loadAllArtifactFrames(key.projectId!, key.artifactId!, signal),
    enabled: computed(() => Boolean(projectId.value && artifactId.value)),
    staleTime: 30_000,
  });
}

// A reparse can replace frame IDs and their geometry associations.
export function clearArtifactDetails(artifactIds: string[]) {
  const ids = new Set(artifactIds);
  queryClient.removeQueries({
    queryKey: ["catalog", "frame"],
    predicate: query => {
      const frame = query.state.data as CalculationFrameSummary | undefined;
      return !!frame && ids.has(frame.artifact_file_id);
    },
  });
  queryClient.removeQueries({
    queryKey: ["geometry"],
    predicate: query => {
      const geometry = query.state.data as GeometryDetail | undefined;
      return !!geometry?.frames.some(frame => ids.has(frame.artifact_file_id));
    },
  });
}

async function loadAllArtifactFrames(
  projectId: string,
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
