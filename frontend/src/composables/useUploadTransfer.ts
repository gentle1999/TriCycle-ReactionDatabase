import { useQueryClient } from "@tanstack/vue-query";
import { computed, onScopeDispose, shallowRef, watch } from "vue";

import { invalidateCatalogs } from "@/catalogCache";
import { api } from "@/api";
import { ui, useMessage } from "@/i18n";
import { abortUploadBatch, isUploadBatchActive, withActiveUpload } from "@/uploadQueueState";
import { rememberedConcurrency, rememberConcurrency } from "@/uploads/preferences";
import { applyItem, settleInterruptedTasks, type QueueTask } from "@/uploads/tasks";
import { transferFiles } from "@/uploads/transfer";
import { invalidateUploadHistory } from "./useUploadHistory";
import type { useUploadBatch } from "./useUploadBatch";
import type { useUploadProgress } from "./useUploadProgress";

const SUMMARY_DELAY_MS = 2_000;

export function useUploadTransfer(
  state: ReturnType<typeof useUploadBatch>,
  progress: ReturnType<typeof useUploadProgress>,
) {
  const { batch, queue, canUpload, loadingBatch, setupError, ensureBatch, newBatch } = state;
  const client = useQueryClient();
  const concurrency = shallowRef(rememberedConcurrency());
  const queueRunning = shallowRef(false);
  const queuePaused = shallowRef(false);
  const queueError = useMessage("");
  const action = shallowRef<"retry" | "cancel" | "pause" | null>(null);
  const busy = computed(() => loadingBatch.value || !!action.value || queueRunning.value);
  const active = computed(() => !!batch.value && isUploadBatchActive(batch.value.id));
  const canStart = computed(() => !busy.value && !active.value && canUpload.value
    && batch.value?.status !== "cancelled" && queue.value?.tasks.some(task => task.status === "queued" && task.file));
  const canCancel = computed(() => canUpload.value && !action.value && !loadingBatch.value
    && (!queueRunning.value || active.value)
    && (batch.value?.status === "active" || batch.value?.status === "paused"));
  let resetTimer: number | undefined;
  let disposed = false;

  watch(concurrency, rememberConcurrency);
  watch(() => batch.value?.id, () => {
    window.clearTimeout(resetTimer);
    queuePaused.value = false;
    queueError.value = "";
  });
  onScopeDispose(() => {
    disposed = true;
    window.clearTimeout(resetTimer);
  });

  async function startQueue(metadata: Record<string, string>) {
    const local = queue.value;
    if (!local || !canStart.value) return;
    // Lock before creating the manifest. Repeated clicks or late drops must
    // never start a second upload or change its list of files.
    queueRunning.value = true;
    queuePaused.value = false;
    setupError.value = "";
    queueError.value = "";
    progress.stopRefresh();
    try {
      const current = await ensureBatch(metadata);
      await withActiveUpload(current.id, async signal => {
        if (current.status === "paused") {
          const resumed = await api.updateUploadBatchStatus(current.id, "active", signal);
          if (signal.aborted) return;
          if (queue.value === local) batch.value = resumed;
        }
        // Keep the captured files alive across normal route changes. Only an
        // explicit cancel should abort an already submitted batch.
        await transferFiles({
          batchId: current.id, queue: local, signal, concurrency: concurrency.value, paused: () => queuePaused.value,
        });
        if (signal.aborted) return;
        void invalidateUploadHistory(client, current.project_id);
        void invalidateCatalogs(client, [current.project_id]);
        if (disposed || batch.value?.id !== current.id || action.value) return;
        await progress.refresh();
        const result = batch.value;
        if (disposed || signal.aborted || result?.id !== current.id || result.status !== "completed"
          || result.failed_count || result.cancelled_count || !local.tasks.every(task => task.status === "succeeded")) return;
        resetTimer = window.setTimeout(() => {
          if (batch.value === result && !busy.value) void newBatch();
        }, SUMMARY_DELAY_MS);
      });
    } catch (error) {
      if (action.value !== "cancel") queueError.value = () => error instanceof Error ? error.message : ui("couldNotStartQueue");
    } finally {
      queueRunning.value = false;
    }
  }

  async function pauseQueue() {
    const current = batch.value;
    if (!current || !queueRunning.value || queuePaused.value || action.value) return;
    queuePaused.value = true;
    action.value = "pause";
    progress.stopRefresh();
    try {
      const paused = await api.updateUploadBatchStatus(current.id, "paused");
      if (batch.value?.id === current.id) batch.value = paused;
      void invalidateUploadHistory(client, current.project_id);
    } catch (error) {
      queuePaused.value = false;
      queueError.value = () => error instanceof Error ? error.message : ui("couldNotPause");
    } finally {
      action.value = null;
    }
  }

  async function cancelQueue() {
    const current = batch.value;
    if (!current || !canCancel.value) return;
    const local = queue.value;
    action.value = "cancel";
    queueError.value = "";
    progress.stopRefresh();
    abortUploadBatch(current.id);
    try {
      const cancelled = await api.cancelUploadBatch(current.id);
      void invalidateUploadHistory(client, current.project_id);
      if (disposed || batch.value?.id !== current.id) return;
      batch.value = cancelled;
      if (!local) {
        await progress.refresh();
      } else if (cancelled.cancelled_count === local.tasks.length) {
        settleInterruptedTasks(local, "cancelled");
      } else {
        // A partially cancelled batch may contain files already accepted by the
        // server. Drop the file handles and read its definitive list of results.
        queue.value = null;
      }
    } catch (error) {
      if (disposed || batch.value?.id !== current.id) return;
      if (local) settleInterruptedTasks(local, "queued");
      queueError.value = () => error instanceof Error ? error.message : ui("couldNotCancel");
    } finally {
      action.value = null;
    }
  }

  async function retry(task?: QueueTask) {
    const current = batch.value;
    const local = queue.value;
    if (!current || !local || current.status === "cancelled" || busy.value || !canUpload.value || active.value) return;
    if (task && (!task.file || task.status !== "failed")) return;
    action.value = "retry";
    queueError.value = "";
    progress.stopRefresh();
    try {
      if (task) {
        applyItem(local, task, await api.retryUploadBatchItem(current.id, task.clientFileId));
      } else {
        // The server may have recovered the original artifact and queued
        // only its parsing. Send bytes again only for files it still needs.
        const retried = await api.retryFailedUploadBatchItems(current.id);
        if (disposed || queue.value !== local) return;
        await progress.refresh({ retried });
      }
      void invalidateUploadHistory(client, current.project_id);
    } catch (error) {
      queueError.value = () => error instanceof Error ? error.message : ui("couldNotRetry");
      return;
    } finally {
      action.value = null;
    }
    if (!disposed && queue.value === local) await startQueue({});
  }

  return {
    concurrency, queueRunning, queuePaused, queueError, busy, active, canStart, canCancel,
    updating: computed(() => !!action.value),
    startQueue, pauseQueue, cancelQueue, retry,
  };
}
