import type {
  ArtifactBatchUploadAccepted, ArtifactUploadAccepted, ArtifactUploadResult, UploadBatch, UploadBatchCreate,
  UploadBatchItem, UploadBatchItemPage, UploadBatchPage, UploadBatchStatus,
} from "@/types";
import { request, requestJson, requestMutation } from "./http";
import { uploadBatchFile, uploadBatchFiles } from "./multipart";

async function uploadArtifact(
  file: File,
  projectId: string,
  artifactKind: ArtifactUploadResult["artifact_kind"],
  signal?: AbortSignal,
): Promise<ArtifactUploadAccepted> {
  const form = new FormData();
  form.set("project_id", projectId);
  form.set("file", file);
  form.set("artifact_kind", artifactKind);
  return requestMutation<ArtifactUploadAccepted>("/api/artifacts", "POST", form, signal);
}

async function uploadArtifacts(
  files: File[],
  projectId: string,
  artifactKind: ArtifactUploadResult["artifact_kind"],
  signal?: AbortSignal,
): Promise<ArtifactBatchUploadAccepted> {
  const form = new FormData();
  form.set("project_id", projectId);
  for (const file of files) form.append("files", file);
  form.set("artifact_kind", artifactKind);
  return requestMutation<ArtifactBatchUploadAccepted>("/api/artifacts/batch", "POST", form, signal);
}

export const uploadApi = {
  uploadArtifact,
  uploadArtifacts,
  createUploadBatch: (payload: UploadBatchCreate, signal?: AbortSignal) =>
    requestJson<UploadBatch>("/api/upload-batches", payload, signal),
  uploadBatches: (options: { projectId: string; limit?: number; offset?: number }, signal?: AbortSignal) =>
    request<UploadBatchPage>(
      `/api/upload-batches?${new URLSearchParams({
        limit: String(options.limit ?? 25),
        offset: String(options.offset ?? 0),
        ...(options.projectId ? { project_id: options.projectId } : {}),
      })}`,
      signal,
    ),
  uploadBatch: (batchId: string, projectId: string, signal?: AbortSignal) =>
    request<UploadBatch>(
      `/api/upload-batches/${encodeURIComponent(batchId)}?project_id=${encodeURIComponent(projectId)}`,
      signal,
    ),
  recoverUploadBatch: (batchId: string, signal?: AbortSignal) =>
    requestMutation<UploadBatch>(
      `/api/upload-batches/${encodeURIComponent(batchId)}/recover`,
      "POST",
      undefined,
      signal,
    ),
  uploadBatchItems: (
    batchId: string,
    options: { projectId: string; status?: string; updatedAfter?: string; limit?: number; offset?: number },
    signal?: AbortSignal,
  ) => request<UploadBatchItemPage>(
    `/api/upload-batches/${encodeURIComponent(batchId)}/items?${new URLSearchParams({
      limit: String(options.limit ?? 100),
      offset: String(options.offset ?? 0),
      project_id: options.projectId,
      ...(options.status ? { item_status: options.status } : {}),
      ...(options.updatedAfter ? { updated_after: options.updatedAfter } : {}),
    })}`,
    signal,
  ),
  updateUploadBatchStatus: (batchId: string, status: Extract<UploadBatchStatus, "active" | "paused">, signal?: AbortSignal) =>
    requestMutation<UploadBatch>(
      `/api/upload-batches/${encodeURIComponent(batchId)}`,
      "PATCH",
      { status },
      signal,
    ),
  cancelUploadBatch: (batchId: string, signal?: AbortSignal) =>
    requestMutation<UploadBatch>(
      `/api/upload-batches/${encodeURIComponent(batchId)}`,
      "DELETE",
      undefined,
      signal,
    ),
  retryFailedUploadBatchItems: (batchId: string, signal?: AbortSignal) =>
    requestMutation<UploadBatch>(
      `/api/upload-batches/${encodeURIComponent(batchId)}/retry-failed`,
      "POST",
      undefined,
      signal,
    ),
  retryUploadBatchItem: (batchId: string, clientFileId: string, signal?: AbortSignal) =>
    requestMutation<UploadBatchItem>(
      `/api/upload-batches/${encodeURIComponent(batchId)}/items/${encodeURIComponent(clientFileId)}/retry`,
      "POST",
      undefined,
      signal,
    ),
  uploadBatchFile,
  uploadBatchFiles,
};
