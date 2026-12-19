import { api } from "@/api";
import type { UploadBatch, UploadBatchItem } from "@/types";

export async function fetchBatchItems(batch: UploadBatch, signal: AbortSignal, updatedAfter?: string) {
  const items: UploadBatchItem[] = [];
  while (!signal.aborted) {
    const page = await api.uploadBatchItems(batch.id, {
      projectId: batch.project_id,
      updatedAfter,
      limit: 200,
      offset: items.length,
    }, signal);
    items.push(...page.items);
    if (!page.items.length || items.length >= page.total) break;
  }
  return items;
}

export function hasPendingUploads(batch: UploadBatch) {
  return batch.uploading_count > 0 || batch.staged_count > 0 || batch.processing_count > 0;
}
