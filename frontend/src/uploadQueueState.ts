import { shallowReactive } from "vue";

// Route changes stop progress polling, but an in-flight transfer belongs to
// its batch. A reopened history entry can still cancel it or detect recovery.
const activeBatches = shallowReactive(new Map<string, AbortController>());

export function isUploadBatchActive(batchId: string): boolean {
  return activeBatches.has(batchId);
}

export function abortUploadBatch(batchId: string): void {
  activeBatches.get(batchId)?.abort();
}

export async function withActiveUpload(batchId: string, transfer: (signal: AbortSignal) => Promise<void>) {
  if (activeBatches.has(batchId)) return;
  const controller = new AbortController();
  activeBatches.set(batchId, controller);
  try {
    await transfer(controller.signal);
  } finally {
    activeBatches.delete(batchId);
  }
}
