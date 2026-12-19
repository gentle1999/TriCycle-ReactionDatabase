import type { ArtifactSummary, UploadBatch, UploadBatchItem, UploadBatchItemStatus } from "../types";
import { randomUUID } from "../uuid.ts";

export interface QueueTask {
  clientFileId: string;
  file: File | null;
  filename: string;
  relativePath: string;
  size: number;
  mediaType: string;
  status: UploadBatchItemStatus;
  attempt: number;
  loaded: number;
  error: string;
  artifactId: string | null;
  ingestionStatus: ArtifactSummary["ingestion_status"];
  parsePhase: string | null;
  parseCompleted: number;
  parseTotal: number;
}

export interface SelectedFile {
  file: File;
  relativePath: string;
}

export const MAX_QUEUE_FILES = 20_000;
export const PAGE_SIZE = 100;
const MAX_REQUEST_FILES = 32;
const MAX_REQUEST_BYTES = 256 * 1024 * 1024;
const emptyProgress = { parsePhase: null, parseCompleted: 0, parseTotal: 0 };

export function fileRelativePath(file: File): string {
  return file.webkitRelativePath || file.name;
}

export function validateSelection(existing: QueueTask[], incoming: SelectedFile[]) {
  if (existing.length + incoming.length > MAX_QUEUE_FILES) return { issue: "limit" } as const;
  const paths = new Set<string>();
  for (const { relativePath } of incoming) {
    if (paths.has(relativePath)) return { issue: "duplicate" } as const;
    paths.add(relativePath);
  }
  const duplicate = existing.find(task => paths.has(task.relativePath));
  return duplicate ? { issue: "queued", path: duplicate.relativePath } as const : null;
}

export function createQueuedTask({ file, relativePath }: SelectedFile): QueueTask {
  return {
    clientFileId: randomUUID(), file, filename: file.name, relativePath,
    size: file.size, mediaType: file.type || "application/octet-stream",
    status: "queued", attempt: 0, loaded: 0, error: "", artifactId: null,
    ingestionStatus: null, ...emptyProgress,
  };
}

function progressOf(item: UploadBatchItem) {
  const value = item.metadata?.__tricycle_upload_progress;
  if (!value || typeof value !== "object") return null;
  const progress = value as Record<string, unknown>;
  if (typeof progress.phase !== "string") return null;
  return {
    parsePhase: progress.phase,
    parseCompleted: typeof progress.completed === "number" ? progress.completed : 0,
    parseTotal: typeof progress.total === "number" ? progress.total : 0,
  };
}

function remoteStatus(item: UploadBatchItem) {
  // An artifact can outlive its cancelled batch. Its parser status and
  // diagnostics belong to that artifact, not to the cancelled queue entry.
  const cancelled = item.status === "cancelled";
  return {
    status: item.status,
    attempt: item.attempt_count,
    error: item.error_message ?? (cancelled ? "" : item.ingestion_error_message ?? ""),
    artifactId: item.artifact_file_id,
    ingestionStatus: cancelled ? null : item.ingestion_status,
  };
}

function transferred(status: UploadBatchItemStatus) {
  return status === "staged" || status === "processing" || status === "succeeded";
}

export function queueTaskFromRemote(item: UploadBatchItem, file: File | null = null): QueueTask {
  return {
    clientFileId: item.client_file_id,
    file,
    filename: item.original_filename,
    relativePath: item.relative_path,
    size: item.size_bytes,
    mediaType: item.media_type,
    loaded: transferred(item.status) ? item.size_bytes : 0,
    ...remoteStatus(item),
    ...(progressOf(item) ?? emptyProgress),
  };
}

export function reattachFiles(items: UploadBatchItem[], existing: QueueTask[], files: File[]): QueueTask[] {
  const byPath = new Map<string, File>();
  for (const task of existing) if (task.file) byPath.set(task.relativePath, task.file);
  for (const file of files) byPath.set(fileRelativePath(file), file);
  return items.map(item => {
    const file = byPath.get(item.relative_path);
    return queueTaskFromRemote(item, file?.size === item.size_bytes ? file : null);
  });
}

export function createQueue(tasks: QueueTask[] = []) {
  return { tasks, uploadedBytes: tasks.reduce((sum, task) => sum + task.loaded, 0) };
}

export type LocalQueue = ReturnType<typeof createQueue>;

// Progress events update a delta instead of summing thousands of files on every tick.
export function setTaskLoaded(queue: LocalQueue, task: QueueTask, loaded: number) {
  const next = Math.min(task.size, Math.max(0, Math.round(loaded)));
  if (next === task.loaded) return;
  queue.uploadedBytes += next - task.loaded;
  task.loaded = next;
}

export function applyItem(queue: LocalQueue, task: QueueTask, item: UploadBatchItem) {
  Object.assign(task, remoteStatus(item), progressOf(item) ?? emptyProgress);
  if (transferred(item.status)) setTaskLoaded(queue, task, task.size);
  else if (item.status !== "uploading") setTaskLoaded(queue, task, 0);
}

// Aborting the browser request doesn't mean the server cancelled its batch.
// Retain the file handles so a rejected cancellation can be resumed in place.
export function settleInterruptedTasks(queue: LocalQueue, status: "queued" | "cancelled") {
  for (const task of queue.tasks) {
    if (status === "queued" && task.status !== "queued" && task.status !== "uploading") continue;
    Object.assign(task, { status, error: "", ingestionStatus: null }, emptyProgress);
    setTaskLoaded(queue, task, 0);
  }
}

export function taskCounts(tasks: QueueTask[], remote?: UploadBatch | null) {
  if (remote) return {
    succeeded: remote.succeeded_count ?? 0,
    failed: remote.failed_count ?? 0,
    staged: remote.staged_count ?? 0,
    processing: remote.processing_count ?? 0,
    cancelled: remote.cancelled_count ?? 0,
    total: remote.total_count ?? 0,
  };
  const counts = { succeeded: 0, failed: 0, staged: 0, processing: 0, cancelled: 0, total: tasks.length };
  for (const { status } of tasks) {
    if (status !== "queued" && status !== "uploading") counts[status]++;
  }
  return counts;
}

export function normalizeConcurrency(value: unknown): number {
  const parsed = Number(value);
  return Number.isFinite(parsed) && value !== null && value !== "" ? Math.max(1, Math.min(6, Math.trunc(parsed))) : 3;
}

// Workers share a single iterator. Claiming a group advances it synchronously,
// so a paused or retried request cannot give another worker the same files.
export function* uploadGroups(tasks: QueueTask[]) {
  let group: QueueTask[] = [];
  let bytes = 0;
  for (const task of tasks) {
    if (!task.file || task.status !== "queued") continue;
    if (group.length && (group.length === MAX_REQUEST_FILES || bytes + task.size > MAX_REQUEST_BYTES)) {
      yield group;
      group = [];
      bytes = 0;
    }
    group.push(task);
    bytes += task.size;
  }
  if (group.length) yield group;
}
