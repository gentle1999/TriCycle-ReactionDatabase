import { useQueryClient } from "@tanstack/vue-query";
import { computed, onScopeDispose, watch, type Ref } from "vue";

import { api } from "@/api";
import { invalidateCatalogs } from "@/catalogCache";
import type { UploadBatch } from "@/types";
import { isUploadBatchActive } from "@/uploadQueueState";
import { fetchBatchItems, hasPendingUploads } from "@/uploads/batches";
import { applyItem, type LocalQueue } from "@/uploads/tasks";
import { invalidateUploadHistory } from "./useUploadHistory";

const POLL_INTERVAL_MS = 1_500;

interface RefreshOptions {
  polling?: boolean;
  retried?: UploadBatch;
}

export function useUploadProgress(
  batch: Ref<UploadBatch | null>,
  queue: Readonly<Ref<LocalQueue | null>>,
  refreshRemoteItems: () => Promise<unknown>,
) {
  const client = useQueryClient();
  const activeId = computed(() => batch.value && isUploadBatchActive(batch.value.id) ? batch.value.id : null);
  const parsing = computed(() => queue.value?.tasks.some(task => task.status === "staged" || task.status === "processing"));
  const shouldPoll = computed(() => Boolean(batch.value
    && (activeId.value || hasPendingUploads(batch.value) || parsing.value)));
  let request: AbortController | null = null;

  function stopRefresh() {
    request?.abort();
    request = null;
  }

  async function refresh({ polling = false, retried }: RefreshOptions = {}) {
    const current = batch.value;
    if (!current || (polling && request) || (retried && retried.id !== current.id)) return;
    const local = queue.value;
    stopRefresh();
    const controller = new AbortController();
    const { signal } = controller;
    request = controller;
    const isCurrent = () => !signal.aborted && batch.value === current && queue.value === local;
    try {
      const updated = retried ?? await api.uploadBatch(current.id, current.project_id, signal);
      if (!isCurrent()) return;
      const needsItems = polling ? parsing.value && !updated.uploading_count
        : retried || parsing.value || updated.status !== "completed";
      if (!local) {
        await refreshRemoteItems();
      } else if (needsItems) {
        // Advance the cursor only after all pages arrive. A worker can finish
        // between two checks, so reconcile the last pending rows in full.
        const since = polling && hasPendingUploads(updated) ? current.updated_at : undefined;
        const items = await fetchBatchItems(updated, signal, since);
        if (!isCurrent()) return;
        const tasks = new Map(local.tasks.map(task => [task.clientFileId, task]));
        for (const item of items) {
          const task = tasks.get(item.client_file_id);
          // A failed browser request can still be queued on the server. Only
          // an explicit retry should clear its local error and allow resending.
          if (!task || (!retried && task.status === "failed" && item.status === "queued")) continue;
          // The multipart response owns files that are still in transit.
          if (!polling || task.status === "staged" || task.status === "processing") applyItem(local, task, item);
        }
      }
      if (!isCurrent()) return;
      batch.value = updated;
      if (polling && !activeId.value && hasPendingUploads(current) && !hasPendingUploads(updated)) {
        void invalidateCatalogs(client, [current.project_id]);
        void invalidateUploadHistory(client, current.project_id);
      }
    } catch (error) {
      // A transient poll failure must not turn a successful transfer into a failure.
      if (!polling && !signal.aborted) throw error;
    } finally {
      if (request === controller) request = null;
    }
  }

  watch(() => batch.value?.id, stopRefresh, { flush: "sync" });
  watch(shouldPoll, (enabled, _, onCleanup) => {
    if (!enabled) return;
    const timer = window.setInterval(() => void refresh({ polling: true }), POLL_INTERVAL_MS);
    onCleanup(() => window.clearInterval(timer));
  }, { immediate: true });
  watch(activeId, (next, previous) => {
    // The history tab may have reopened while another view owned the transfer.
    if (!next && previous === batch.value?.id && !queue.value) void refresh({ polling: true });
  });
  onScopeDispose(stopRefresh);
  return { refresh, stopRefresh };
}
