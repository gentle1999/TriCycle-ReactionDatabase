import { useQueryClient } from "@tanstack/vue-query";

import { invalidateCatalogs } from "@/catalogCache";
import { api } from "@/api";
import { ui, currentLocale } from "@/i18n";
import type { ArtifactSummary, Page } from "@/types";
import { clearArtifactDetails } from "./useEntityQueries";
import { useProjectContext } from "./useProjectContext";
import { useSession } from "./useSession";

export type ArtifactOperation = "delete" | "reparse";

interface ArtifactBatchFailure {
  artifact: ArtifactSummary;
  message: string;
}

export function useArtifactActions() {
  const { can } = useSession();
  const client = useQueryClient();
  const { catalogScope, projectNames } = useProjectContext();

  function operationOwners(items: ArtifactSummary[]): string {
    if (!catalogScope.value) return "";
    const counts = new Map<string, number>();
    for (const { project_id } of items) counts.set(project_id, (counts.get(project_id) ?? 0) + 1);
    const labels = [...counts].map(([id, count]) => ui("itemWithDetails", projectNames.value.get(id) ?? id, count));
    return ui("affectedProjects", labels.join(currentLocale() === "zh-CN" ? "、" : ", "));
  }

  function canDownload(artifact: ArtifactSummary) {
    return artifact.storage_status === "available" && can(artifact.project_id, "artifact:download");
  }

  function canDelete(artifact: ArtifactSummary) {
    return can(artifact.project_id, "artifact:delete");
  }

  function canReparse(artifact: ArtifactSummary) {
    return artifact.artifact_kind === "calculation_output"
      && artifact.storage_status === "available"
      && !["pending", "processing"].includes(artifact.ingestion_status ?? "")
      && can(artifact.project_id, "artifact:upload");
  }

  // Patch existing records only. A catalog row may also contain cross-project sources
  // that are not present on the corresponding single-project detail response.
  function patchArtifact(artifact: ArtifactSummary, patch: Partial<ArtifactSummary>) {
    client.setQueriesData<ArtifactSummary>(
      { queryKey: ["artifact-detail", { id: artifact.id, projectId: artifact.project_id }] },
      current => current && { ...current, ...patch },
    );
    const matches = (row: ArtifactSummary) => row.id === artifact.id && row.project_id === artifact.project_id;
    client.setQueriesData<Page<ArtifactSummary>>({
      queryKey: ["catalog", "artifacts"],
      predicate: query => Boolean((query.state.data as Page<ArtifactSummary> | undefined)?.items.some(matches)),
    }, page => page && ({
      ...page, items: page.items.map(row => matches(row) ? { ...row, ...patch } : row),
    }));
  }

  async function saveNotes(artifact: ArtifactSummary, notes: string) {
    const updated = await api.updateArtifactNotes(artifact.id, notes.trim() || null);
    patchArtifact(artifact, { notes: updated.notes });
    return updated.notes;
  }

  async function changeArtifact(artifact: ArtifactSummary, operation: ArtifactOperation) {
    if (operation === "delete") {
      await api.deleteArtifact(artifact.id);
      client.removeQueries({ queryKey: ["artifact-detail", { id: artifact.id }] });
      client.removeQueries({ queryKey: ["catalog", "artifact-preview", { id: artifact.id }] });
      client.removeQueries({ queryKey: ["catalog", "artifact-frames", { artifactId: artifact.id }] });
      client.removeQueries({ queryKey: ["artifact-detail-parse-revisions", { artifactId: artifact.id }] });
      return;
    }
    const { item } = await api.reparseArtifact(artifact.id);
    patchArtifact(artifact, {
      ingestion_status: item.status === "processing" || item.ingestion_status === "processing" ? "processing" : "pending",
      latest_parse_at: null,
      source_frame_count: null,
      transition_state_frame_count: null,
      running_time_seconds: null,
      ingestion_error_code: null,
      ingestion_error_message: null,
    });
    await Promise.all([
      client.invalidateQueries({ queryKey: ["artifact-detail-parse-revisions", { artifactId: artifact.id }] }),
      client.invalidateQueries({ queryKey: ["catalog", "artifact-frames", { artifactId: artifact.id }] }),
    ]);
  }

  async function refreshCatalog(changed: ArtifactSummary[]) {
    if (!changed.length) return;
    clearArtifactDetails(client, changed.map(item => item.id));
    await invalidateCatalogs(client, changed.map(item => item.project_id));
  }

  async function runSingle(artifact: ArtifactSummary, operation: ArtifactOperation) {
    await changeArtifact(artifact, operation);
    await refreshCatalog([artifact]);
  }

  async function runBatch(artifacts: ArtifactSummary[], operation: ArtifactOperation, onProgress: (completed: number) => void) {
    const succeeded: ArtifactSummary[] = [];
    const failed: ArtifactBatchFailure[] = [];
    let nextIndex = 0;
    async function worker() {
      while (nextIndex < artifacts.length) {
        const artifact = artifacts[nextIndex++];
        try {
          await changeArtifact(artifact, operation);
          succeeded.push(artifact);
        } catch (error) {
          failed.push({ artifact, message: error instanceof Error ? error.message : ui("operationFailed") });
        }
        onProgress(succeeded.length + failed.length);
      }
    }
    await Promise.all(Array.from({ length: Math.min(4, artifacts.length) }, worker));
    await refreshCatalog(succeeded);
    return { succeeded: succeeded.map(item => item.id), failed };
  }

  return { canDownload, canDelete, canReparse, operationOwners, saveNotes, runSingle, runBatch };
}
