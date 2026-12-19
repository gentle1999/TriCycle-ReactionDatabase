import { ApiError, api } from "@/api";
import { ui } from "@/i18n";
import { applyItem, normalizeConcurrency, setTaskLoaded, uploadGroups, type LocalQueue, type QueueTask } from "./tasks";

const MAX_AUTOMATIC_ATTEMPTS = 6;
const PROGRESS_INTERVAL_MS = 100;

interface TransferOptions {
  batchId: string;
  queue: LocalQueue;
  concurrency: number;
  signal: AbortSignal;
  paused: () => boolean;
}

function progressHandler(queue: LocalQueue, group: QueueTask[]) {
  const bytes = group.reduce((sum, task) => sum + task.size, 0);
  let lastProgressAt = 0;
  let lastLoaded = -1;
  return (loaded: number, total: number) => {
    const complete = total > 0 && loaded >= total;
    const now = Date.now();
    if (!complete && (now - lastProgressAt < PROGRESS_INTERVAL_MS || loaded === lastLoaded)) return;
    lastProgressAt = now;
    lastLoaded = loaded;
    let remaining = total > 0 ? Math.min(bytes, Math.round(loaded / total * bytes)) : 0;
    for (const task of group) {
      setTaskLoaded(queue, task, remaining);
      remaining = Math.max(0, remaining - task.size);
      if (complete && task.status === "uploading") task.parsePhase = "parsing";
    }
  };
}

async function waitForRetry(seconds: number, { signal, paused }: TransferOptions) {
  const deadline = Date.now() + seconds * 1_000;
  while (Date.now() < deadline && !paused() && !signal.aborted) {
    await new Promise<void>(resolve => {
      function finish() {
        window.clearTimeout(timer);
        signal.removeEventListener("abort", finish);
        resolve();
      }
      const timer = window.setTimeout(finish, Math.min(1_000, deadline - Date.now()));
      signal.addEventListener("abort", finish, { once: true });
    });
  }
}

function failTask(task: QueueTask, message: string) {
  task.status = "failed";
  task.error = message;
  task.parsePhase = "failed";
}

async function transferGroup(group: QueueTask[], options: TransferOptions): Promise<void> {
  const { queue, batchId, signal, paused } = options;
  while (!signal.aborted && !paused()) {
    for (const task of group) {
      task.status = "uploading";
      task.attempt++;
      setTaskLoaded(queue, task, 0);
      task.error = "";
      task.parsePhase = "uploading";
      task.parseCompleted = 0;
      task.parseTotal = group.length;
    }
    try {
      const items = await api.uploadBatchFiles(
        batchId,
        group.map(task => ({ clientFileId: task.clientFileId, file: task.file! })),
        progressHandler(queue, group),
        signal,
      );
      if (signal.aborted) return;
      const results = new Map(items.map(item => [item.client_file_id, item]));
      for (const task of group) {
        const item = results.get(task.clientFileId);
        if (item) applyItem(queue, task, item);
        else failTask(task, ui("batchUploadReturnedNoResultFor", task.filename));
      }
      return;
    } catch (error) {
      if (signal.aborted) return;
      // A server can have a smaller request limit. Keep both halves inside
      // this worker so repeated splits cannot exceed the user's concurrency.
      if (error instanceof ApiError && [413, 500].includes(error.status) && group.length > 1) {
        const midpoint = Math.ceil(group.length / 2);
        for (const task of group) {
          task.status = "queued";
          setTaskLoaded(queue, task, 0);
          task.error = ui("adjustingBatchSize");
          task.parsePhase = null;
        }
        await transferGroup(group.slice(0, midpoint), options);
        await transferGroup(group.slice(midpoint), options);
        return;
      }
      const retryable = error instanceof ApiError && [0, 429, 502, 503, 504].includes(error.status);
      const attempt = Math.max(...group.map(task => task.attempt));
      if (!retryable || attempt >= MAX_AUTOMATIC_ATTEMPTS) {
        for (const task of group) failTask(task, error instanceof Error ? error.message : ui("uploadFailed"));
        return;
      }
      const seconds = error.retryAfterSeconds ?? Math.min(30, 2 ** (attempt - 1));
      for (const task of group) {
        task.status = "queued";
        task.error = ui("retryingInSeconds", seconds);
      }
      await waitForRetry(seconds, options);
    }
  }
}

export async function transferFiles(options: TransferOptions) {
  const groups = uploadGroups(options.queue.tasks);
  async function worker() {
    while (!options.paused() && !options.signal.aborted) {
      const next = groups.next();
      if (next.done) return;
      await transferGroup(next.value, options);
    }
  }
  await Promise.all(Array.from({ length: normalizeConcurrency(options.concurrency) }, worker));
}
