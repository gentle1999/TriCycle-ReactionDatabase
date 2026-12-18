<script setup lang="ts">
import { ui, currentLocale, useMessage } from "@/i18n";
import {
  CircleAlert,
  ChevronLeft,
  ChevronRight,
  FileStack,
  Files,
  FolderOpen,
  Pause,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Trash2,
  UploadCloud,
  X,
} from "@lucide/vue";
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { onBeforeRouteLeave, RouterLink, useRoute, useRouter } from "vue-router";
import { useI18n } from "vue-i18n";
import { randomUUID } from "@/uuid";

import { ApiError, api } from "@/api";
import { useProjectContext } from "@/composables/useProjectContext";
import { UiButton, UiDrawer, UiIconButton } from "@/components/ui";
import { formatBytes, shortId } from "@/format";
import {
  isUploadBatchActive,
  markUploadBatchActive,
  markUploadBatchInactive,
} from "@/uploadQueueState";
import type {
  ArtifactUploadResult,
  ArtifactSummary,
  UploadBatch,
  UploadBatchItem,
  UploadBatchItemStatus,
} from "@/types";

interface MetadataRow {
  id: string;
  key: string;
  value: string;
}

interface QueueTask {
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
  ingestionError: string;
  parsePhase: string | null;
  parseCompleted: number;
  parseTotal: number;
  controller: AbortController | null;
  reserved: boolean;
}

interface DroppedFile {
  file: File;
  relativePath: string;
}

const MAX_QUEUE_FILES = 20_000;
const MAX_AUTOMATIC_ATTEMPTS = 6;
// Keep each HTTP request within the validated local upload window. The API
// may enforce a smaller deployment-specific limit; runTaskBatch can split a
// rejected multi-file request and retry the smaller batches.
const MOLOP_BATCH_MAX_FILES = 32;
const MOLOP_BATCH_MAX_BYTES = 256 * 1024 * 1024;
// Leave the completed batch summary on screen briefly before resetting the
// queue so the user (and the acceptance suite) can observe the final counts.
const BATCH_COMPLETION_RESET_DELAY_MS = 2_000;
const PAGE_SIZE = 100;
const UPLOAD_PROGRESS_METADATA_KEY = "__tricycle_upload_progress";
const UPLOAD_PROGRESS_POLL_INTERVAL_MS = 1_500;
const UPLOAD_PROGRESS_UPDATE_INTERVAL_MS = 100;
const route = useRoute();
const router = useRouter();
const projectContext = useProjectContext();
const { t } = useI18n();
const fileInput = ref<HTMLInputElement | null>(null);
const folderInput = ref<HTMLInputElement | null>(null);
const reattachFileInput = ref<HTMLInputElement | null>(null);
const reattachFolderInput = ref<HTMLInputElement | null>(null);
const selectedProjectId = ref(projectContext.currentProjectId.value ?? "");
const artifactKind = ref<ArtifactUploadResult["artifact_kind"]>("calculation_output");
const concurrency = ref(Number(window.localStorage.getItem("tricycle.uploadConcurrency") || 3));
const metadataRows = ref<MetadataRow[]>([{ id: randomUUID(), key: "", value: "" }]);
const tasks = ref<QueueTask[]>([]);
const batch = ref<UploadBatch | null>(null);
const recentBatches = ref<UploadBatch[]>([]);
const historyOffset = ref(0);
const historyTotal = ref(0);
const remoteItems = ref<QueueTask[]>([]);
const remoteTotal = ref(0);
const remoteMode = ref(false);
const statusFilter = ref<UploadBatchItemStatus | "all">("all");
const queuePage = ref(0);
const queueRunning = ref(false);
const queuePaused = ref(false);
const queueCancelled = ref(false);
const loadingBatch = ref(false);
const setupError = useMessage("");
const queueError = useMessage("");
const selectedErrorTask = ref<QueueTask | null>(null);
const readingDrop = ref(false);
let queueRunId = 0;
let viewMounted = false;
let preserveQueueOnUnmount = false;
let progressPollTimer: number | null = null;
let progressPollInFlight = false;
let nextTaskClaimIndex = 0;
let deferredTaskQueue: QueueTask[] = [];
let deferredTaskQueueHead = 0;

onBeforeRouteLeave(() => {
  preserveQueueOnUnmount = true;
});

const uploadProjects = computed(() =>
  projectContext.scopedProjects.value.filter((project) => project.permissions.includes("artifact:upload")),
);
const settingsLocked = computed(() => batch.value !== null);
const localFilteredTasks = computed(() => statusFilter.value === "all"
  ? tasks.value
  : tasks.value.filter((task) => task.status === statusFilter.value));
const visibleTasks = computed(() => remoteMode.value
  ? remoteItems.value
  : localFilteredTasks.value.slice(queuePage.value * PAGE_SIZE, (queuePage.value + 1) * PAGE_SIZE));
const filteredTotal = computed(() => remoteMode.value ? remoteTotal.value : localFilteredTasks.value.length);
const pageCount = computed(() => Math.max(1, Math.ceil(filteredTotal.value / PAGE_SIZE)));
const succeededCount = computed(() => tasks.value.filter((task) => task.status === "succeeded").length);
const failedCount = computed(() => tasks.value.filter((task) => task.status === "failed").length);
const cancelledCount = computed(() => tasks.value.filter((task) => task.status === "cancelled").length);

function uploadCount(value: number | null | undefined): number {
  return typeof value === "number" && Number.isFinite(value) ? value : 0;
}

const uploadedBytes = ref(0);

function replaceLocalTasks(nextTasks: QueueTask[]): void {
  tasks.value = nextTasks;
  uploadedBytes.value = nextTasks.reduce((total, task) => total + task.loaded, 0);
}

function setTaskLoaded(task: QueueTask, loaded: number): void {
  const nextLoaded = Math.min(task.size, Math.max(0, Math.round(loaded)));
  if (nextLoaded === task.loaded) return;
  uploadedBytes.value += nextLoaded - task.loaded;
  task.loaded = nextLoaded;
}

const totalBytes = computed(() => tasks.value.reduce((total, task) => total + task.size, 0));
const overallPercent = computed(() => totalBytes.value
  ? Math.round((uploadedBytes.value / totalBytes.value) * 100)
  : 0);
const canStart = computed(() => Boolean(
  selectedProjectId.value
  && tasks.value.some((task) => task.status === "queued" && task.file)
  && !queueRunning.value
  && !queueCancelled.value,
));
const batchCounters = computed(() => batch.value ? {
  succeeded: remoteMode.value ? uploadCount(batch.value.succeeded_count) : succeededCount.value,
  failed: remoteMode.value ? uploadCount(batch.value.failed_count) : failedCount.value,
  cancelled: remoteMode.value ? uploadCount(batch.value.cancelled_count) : cancelledCount.value,
  staged: remoteMode.value ? uploadCount(batch.value.staged_count) : tasks.value.filter((task) => task.status === "staged").length,
  processing: remoteMode.value ? uploadCount(batch.value.processing_count) : tasks.value.filter((task) => task.status === "processing").length,
  total: uploadCount(batch.value.total_count),
} : {
  succeeded: succeededCount.value,
  failed: failedCount.value,
  cancelled: cancelledCount.value,
  staged: tasks.value.filter((task) => task.status === "staged").length,
  processing: tasks.value.filter((task) => task.status === "processing").length,
  total: tasks.value.length,
});

function fileRelativePath(file: File): string {
  return (file as File & { webkitRelativePath?: string }).webkitRelativePath || file.name;
}

interface UploadProgressMetadata {
  phase: string;
  completed: number;
  total: number;
}

function uploadProgress(metadata: Record<string, unknown>): UploadProgressMetadata | null {
  const value = metadata[UPLOAD_PROGRESS_METADATA_KEY];
  if (!value || typeof value !== "object") return null;
  const progress = value as Record<string, unknown>;
  if (typeof progress.phase !== "string") return null;
  return {
    phase: progress.phase,
    completed: typeof progress.completed === "number" ? progress.completed : 0,
    total: typeof progress.total === "number" ? progress.total : 0,
  };
}

function queueTaskFromRemote(item: UploadBatchItem, file: File | null = null): QueueTask {
  const progress = uploadProgress(item.metadata);
  return {
    clientFileId: item.client_file_id,
    file,
    filename: item.original_filename,
    relativePath: item.relative_path,
    size: item.size_bytes,
    mediaType: item.media_type,
    status: item.status,
    attempt: item.attempt_count,
    loaded: ["staged", "processing", "succeeded"].includes(item.status) ? item.size_bytes : 0,
    error: item.error_message ?? item.ingestion_error_message ?? "",
    artifactId: item.artifact_file_id,
    ingestionStatus: item.ingestion_status,
    ingestionError: item.ingestion_error_message ?? "",
    parsePhase: progress?.phase ?? null,
    parseCompleted: progress?.completed ?? 0,
    parseTotal: progress?.total ?? 0,
    controller: null,
    reserved: false,
  };
}

function createQueuedTask(file: File, relativePath = fileRelativePath(file)): QueueTask {
  return {
    clientFileId: randomUUID(),
    file,
    filename: file.name,
    relativePath,
    size: file.size,
    mediaType: file.type || "application/octet-stream",
    status: "queued",
    attempt: 0,
    loaded: 0,
    error: "",
    artifactId: null,
    ingestionStatus: null,
    ingestionError: "",
    parsePhase: null,
    parseCompleted: 0,
    parseTotal: 0,
    controller: null,
    reserved: false,
  };
}

function setSelectedFiles(files: File[], relativePaths = files.map(fileRelativePath)): void {
  setupError.value = "";
  if (!files.length) return;

  if (relativePaths.length !== files.length) {
    setupError.value = () => ui("couldNotReadTheDroppedFileS");
    return;
  }
  const incomingPaths = relativePaths;
  const seenIncoming = new Set<string>();
  const duplicateIncoming = incomingPaths.find((path) => {
    if (seenIncoming.has(path)) return true;
    seenIncoming.add(path);
    return false;
  });
  const existingPaths = new Set(tasks.value.map((task) => task.relativePath));
  const duplicateExisting = incomingPaths.find((path) => existingPaths.has(path));
  if (duplicateIncoming || duplicateExisting) {
    setupError.value = () => duplicateIncoming
      ? ui("duplicateRelativePaths")
      : ui("alreadyInTheQueue", duplicateExisting);
    return;
  }
  if (tasks.value.length + files.length > MAX_QUEUE_FILES) {
    setupError.value = () => ui("upToFilesPerQueue", MAX_QUEUE_FILES.toLocaleString(currentLocale()));
    return;
  }

  // A file or folder picker may be used repeatedly. Keep earlier selections
  // in the queue so files and folders can be combined before starting a batch.
  batch.value = null;
  remoteMode.value = false;
  queueCancelled.value = false;
  queuePaused.value = false;
  queuePage.value = 0;
  statusFilter.value = "all";
  tasks.value.push(...files.map((file, index) => createQueuedTask(file, relativePaths[index])));
}

function selectedFiles(event: Event): void {
  const input = event.target as HTMLInputElement;
  setSelectedFiles(Array.from(input.files ?? []));
  input.value = "";
}

function readFileEntry(entry: FileSystemFileEntry): Promise<File> {
  return new Promise((resolve, reject) => entry.file(resolve, reject));
}

function readDirectoryEntries(entry: FileSystemDirectoryEntry): Promise<FileSystemEntry[]> {
  const reader = entry.createReader();
  const entries: FileSystemEntry[] = [];
  return new Promise((resolve, reject) => {
    const readNext = (): void => {
      reader.readEntries((batch) => {
        if (!batch.length) {
          resolve(entries);
          return;
        }
        entries.push(...batch);
        readNext();
      }, reject);
    };
    readNext();
  });
}

async function collectDroppedEntry(entry: FileSystemEntry, relativePath = entry.name): Promise<DroppedFile[]> {
  if (entry.isFile) {
    return [{ file: await readFileEntry(entry as FileSystemFileEntry), relativePath }];
  }
  const children = await readDirectoryEntries(entry as FileSystemDirectoryEntry);
  const files: DroppedFile[] = [];
  for (const child of children) {
    files.push(...await collectDroppedEntry(child, `${relativePath}/${child.name}`));
  }
  return files;
}

async function droppedFiles(event: DragEvent): Promise<void> {
  if (readingDrop.value) return;
  const transfer = event.dataTransfer;
  if (!transfer) return;
  readingDrop.value = true;
  setupError.value = "";
  try {
    const entries = Array.from(transfer.items ?? [])
      .filter((item) => item.kind === "file")
      .map((item) => item.webkitGetAsEntry?.())
      .filter((entry): entry is FileSystemEntry => Boolean(entry));
    if (!entries.length) {
      setSelectedFiles(Array.from(transfer.files ?? []));
      return;
    }
    const dropped = (await Promise.all(entries.map((entry) => collectDroppedEntry(entry)))).flat();
    setSelectedFiles(dropped.map((item) => item.file), dropped.map((item) => item.relativePath));
  } catch (error) {
    setupError.value = () => error instanceof Error ? ui("couldNotReadDroppedFolder", error.message) : ui("couldNotReadDroppedFolderLabel");
  } finally {
    readingDrop.value = false;
  }
}

function addMetadataRow(): void {
  metadataRows.value.push({ id: randomUUID(), key: "", value: "" });
}

function removeMetadataRow(id: string): void {
  metadataRows.value = metadataRows.value.filter((row) => row.id !== id);
  if (!metadataRows.value.length) addMetadataRow();
}

function sharedMetadata(): Record<string, string> | null {
  const metadata: Record<string, string> = {};
  for (const row of metadataRows.value) {
    const key = row.key.trim();
    if (!key && !row.value.trim()) continue;
    if (!key) {
      setupError.value = () => ui("metadataKeysCannotBeEmpty");
      return null;
    }
    if (Object.hasOwn(metadata, key)) {
      setupError.value = () => ui("duplicateMetadataKey", key);
      return null;
    }
    metadata[key] = row.value;
  }
  return metadata;
}

async function refreshRecentBatches(offset = historyOffset.value): Promise<void> {
  const scope = projectContext.catalogScope.value;
  if (!scope && !selectedProjectId.value) return;
  try {
    const result = scope
      ? await api.workspaceUploads(scope.scope, offset)
      : await api.uploadBatches({ projectId: selectedProjectId.value, limit: 8 });
    recentBatches.value = result.items;
    historyOffset.value = result.offset;
    historyTotal.value = result.total;
  } catch {
    recentBatches.value = [];
  }
}

async function refreshBatch(): Promise<void> {
  if (!batch.value) return;
  if (!selectedProjectId.value) return;
  batch.value = await api.uploadBatch(batch.value.id, selectedProjectId.value);
}

async function pollUploadProgress(): Promise<void> {
  const serverPending = batch.value !== null && (
    batch.value.uploading_count > 0
    || batch.value.staged_count > 0
    || batch.value.processing_count > 0
  );
  if (
    !viewMounted
    || !batch.value
    || (!queueRunning.value && !serverPending)
    || progressPollInFlight
  ) return;
  progressPollInFlight = true;
  try {
    const changedSince = batch.value.updated_at;
    await refreshBatch();
    if (remoteMode.value) {
      await refreshRemoteItems();
      return;
    }
    // While a multipart request is still transferring, its item rows remain
    // in the browser-owned upload state.  Re-reading the whole changed slice
    // every poll only adds database and Vue work; the terminal XHR response
    // supplies those rows, and polling is needed only after staging starts.
    const localParsePending = tasks.value.some((task) =>
      task.status === "staged" || task.status === "processing",
    );
    if (
      batch.value.uploading_count === 0
      && (
        batch.value.staged_count > 0
        || batch.value.processing_count > 0
        || localParsePending
      )
    ) {
      await refreshLocalItems(changedSince);
    }
  } catch {
    // The upload request remains authoritative; a transient progress poll may fail.
  } finally {
    progressPollInFlight = false;
  }
}

async function refreshRemoteItems(): Promise<void> {
  if (!remoteMode.value || !batch.value) return;
  if (!selectedProjectId.value) return;
  const page = await api.uploadBatchItems(batch.value.id, {
    projectId: selectedProjectId.value,
    status: statusFilter.value === "all" ? undefined : statusFilter.value,
    limit: PAGE_SIZE,
    offset: queuePage.value * PAGE_SIZE,
  });
  remoteItems.value = page.items.map((item) => queueTaskFromRemote(item));
  remoteTotal.value = page.total;
}

async function refreshLocalItems(updatedAfter: string | null = null): Promise<void> {
  if (!batch.value || remoteMode.value) return;
  if (!selectedProjectId.value) return;
  const localTasks = new Map(tasks.value.map((task) => [task.clientFileId, task]));
  let offset = 0;
  while (true) {
    const page = await api.uploadBatchItems(batch.value.id, {
      projectId: selectedProjectId.value,
      ...(updatedAfter ? { updatedAfter } : {}),
      limit: 200,
      offset,
    });
    for (const item of page.items) {
      const task = localTasks.get(item.client_file_id);
      if (task) applyItem(task, item);
    }
    offset += page.items.length;
    if (!page.items.length || offset >= page.total) return;
  }
}

async function openBatch(batchId: string, owner = selectedProjectId.value): Promise<void> {
  loadingBatch.value = true;
  queueError.value = "";
  queueRunId += 1;
  try {
    if (!owner) throw new Error(ui("selectAProject"));
    batch.value = await api.uploadBatch(batchId, owner);
    selectedProjectId.value = batch.value.project_id;
    artifactKind.value = batch.value.artifact_kind;
    remoteMode.value = true;
    resetTaskClaimQueue();
    replaceLocalTasks([]);
    queuePage.value = 0;
    statusFilter.value = "all";
    await refreshRemoteItems();
    window.localStorage.setItem("tricycle.lastUploadBatch", batchId);
    await router.replace({ query: { ...route.query, project_id: batch.value.project_id, batch: batchId } });
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) {
      // The database can be replaced independently of the browser session.
      // A route/localStorage batch id from the previous database is therefore
      // stale and must not prevent the upload page from being used.
      if (window.localStorage.getItem("tricycle.lastUploadBatch") === batchId) {
        window.localStorage.removeItem("tricycle.lastUploadBatch");
      }
      if (route.query.batch === batchId) {
        const nextQuery = { ...route.query };
        delete nextQuery.batch;
        await router.replace({ query: nextQuery });
      }
      batch.value = null;
      remoteMode.value = false;
      remoteItems.value = [];
      remoteTotal.value = 0;
      queuePage.value = 0;
      return;
    }
    queueError.value = () => error instanceof Error ? error.message : ui("couldNotLoadUploadBatch");
  } finally {
    loadingBatch.value = false;
  }
}

async function fetchAllBatchItems(batchId: string): Promise<UploadBatchItem[]> {
  if (!selectedProjectId.value) return [];
  const items: UploadBatchItem[] = [];
  while (true) {
    const page = await api.uploadBatchItems(batchId, {
      projectId: selectedProjectId.value,
      limit: 200,
      offset: items.length,
    });
    items.push(...page.items);
    if (items.length >= page.total) return items;
  }
}

async function reattachSelectedFiles(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement;
  const files = Array.from(input.files ?? []);
  input.value = "";
  if (!batch.value || !files.length) return;
  loadingBatch.value = true;
  setupError.value = "";
  try {
    let items = await fetchAllBatchItems(batch.value.id);
    if (items.some((item) => item.status === "uploading") && !isUploadBatchActive(batch.value.id)) {
      batch.value = await api.recoverUploadBatch(batch.value.id);
      items = await fetchAllBatchItems(batch.value.id);
      setupError.value = () => ui("interruptedUploadRestored");
    }
    // Reattach can also be done in several rounds (for example one folder at
    // a time). Preserve files already associated with the queue and merge the
    // latest selection by relative path.
    const fileMap = new Map(
      tasks.value.flatMap((task) => task.file ? [[task.relativePath, task.file] as const] : []),
    );
    for (const file of files) fileMap.set(fileRelativePath(file), file);
    replaceLocalTasks(items.map((item) => {
      const file = fileMap.get(item.relative_path) ?? null;
      return queueTaskFromRemote(item, file && file.size === item.size_bytes ? file : null);
    }));
    const missing = tasks.value.filter((task) => task.status === "queued" && !task.file).length;
    remoteMode.value = false;
    queuePage.value = 0;
    if (missing) setupError.value = () => ui("missingFilesCount", missing.toLocaleString(currentLocale()));
  } catch (error) {
    setupError.value = () => error instanceof Error ? error.message : ui("couldNotRelinkFiles");
  } finally {
    loadingBatch.value = false;
  }
}

async function recoverInterruptedUpload(): Promise<void> {
  if (!batch.value || isUploadBatchActive(batch.value.id)) return;
  loadingBatch.value = true;
  setupError.value = "";
  try {
    batch.value = await api.recoverUploadBatch(batch.value.id);
    await refreshRemoteItems();
    setupError.value = () => ui("reselectInterruptedUpload");
  } catch (error) {
    setupError.value = () => error instanceof Error ? error.message : ui("couldNotRecoverInterruptedUpload");
  } finally {
    loadingBatch.value = false;
  }
}

async function ensureBatch(): Promise<UploadBatch> {
  if (batch.value) return batch.value;
  const metadata = sharedMetadata();
  if (metadata === null) throw new Error(setupError.value);
  if (!selectedProjectId.value) throw new Error(ui("selectAProject"));
  if (!tasks.value.length) throw new Error(ui("selectFiles"));
  const created = await api.createUploadBatch({
    project_id: selectedProjectId.value,
    artifact_kind: artifactKind.value,
    shared_metadata: metadata,
    files: tasks.value.map((task) => ({
      client_file_id: task.clientFileId,
      original_filename: task.filename,
      relative_path: task.relativePath,
      size_bytes: task.size,
      media_type: task.mediaType,
    })),
  });
  batch.value = created;
  window.localStorage.setItem("tricycle.lastUploadBatch", created.id);
  await router.replace({ query: { ...route.query, project_id: created.project_id, batch: created.id } });
  await refreshRecentBatches();
  return created;
}

function applyItem(task: QueueTask, item: UploadBatchItem): void {
  task.status = item.status;
  task.attempt = item.attempt_count;
  if (["staged", "processing", "succeeded"].includes(item.status)) setTaskLoaded(task, task.size);
  else if (item.status !== "uploading") setTaskLoaded(task, 0);
  task.error = item.error_message ?? item.ingestion_error_message ?? "";
  task.artifactId = item.artifact_file_id;
  task.ingestionStatus = item.ingestion_status;
  task.ingestionError = item.ingestion_error_message ?? "";
  const progress = uploadProgress(item.metadata);
  task.parsePhase = progress?.phase ?? task.parsePhase;
  task.parseCompleted = progress?.completed ?? task.parseCompleted;
  task.parseTotal = progress?.total ?? task.parseTotal;
}

function openTaskError(task: QueueTask): void {
  if (task.error) selectedErrorTask.value = task;
}

function closeTaskError(): void {
  selectedErrorTask.value = null;
}

function updateBatchProgress(selected: QueueTask[], loaded: number, total: number): void {
  const selectedBytes = selected.reduce((sum, task) => sum + task.size, 0);
  let remaining = total > 0
    ? Math.min(selectedBytes, Math.round((loaded / total) * selectedBytes))
    : 0;
  for (const task of selected) {
    setTaskLoaded(task, remaining);
    remaining = Math.max(0, remaining - task.size);
  }
}

function resetTaskClaimQueue(): void {
  nextTaskClaimIndex = 0;
  deferredTaskQueue = [];
  deferredTaskQueueHead = 0;
}

function claimTaskBatch(): QueueTask[] {
  const selected: QueueTask[] = [];
  let selectedBytes = 0;
  const deferred: QueueTask[] = [];
  while (selected.length < MOLOP_BATCH_MAX_FILES) {
    const task = deferredTaskQueueHead < deferredTaskQueue.length
      ? deferredTaskQueue[deferredTaskQueueHead++]
      : tasks.value[nextTaskClaimIndex++];
    if (!task) break;
    if (task.status !== "queued" || !task.file || task.reserved) continue;
    if (selected.length && selectedBytes + task.size > MOLOP_BATCH_MAX_BYTES) {
      deferred.push(task);
      continue;
    }
    task.reserved = true;
    selected.push(task);
    selectedBytes += task.size;
  }
  deferredTaskQueue.push(...deferred);
  if (deferredTaskQueueHead > 1024 && deferredTaskQueueHead * 2 >= deferredTaskQueue.length) {
    deferredTaskQueue = deferredTaskQueue.slice(deferredTaskQueueHead);
    deferredTaskQueueHead = 0;
  }
  return selected;
}

async function runTaskBatch(selected: QueueTask[], runId: number): Promise<void> {
  if (!batch.value || !selected.length) return;
  try {
    while (runId === queueRunId && !queueCancelled.value) {
      for (const task of selected) {
        task.status = "uploading";
        task.attempt += 1;
        setTaskLoaded(task, 0);
        task.error = "";
        task.parsePhase = "uploading";
        task.parseCompleted = 0;
        task.parseTotal = selected.length;
      }
      const controller = new AbortController();
      for (const task of selected) task.controller = controller;
      let lastProgressAt = 0;
      let lastProgressLoaded = -1;
      try {
        const items = await api.uploadBatchFiles(
          batch.value.id,
          selected.map((task) => ({ clientFileId: task.clientFileId, file: task.file! })),
          (loaded, total) => {
            const complete = total > 0 && loaded >= total;
            const now = Date.now();
            if (
              !complete
              && (now - lastProgressAt < UPLOAD_PROGRESS_UPDATE_INTERVAL_MS
                || loaded === lastProgressLoaded)
            ) return;
            lastProgressAt = now;
            lastProgressLoaded = loaded;
            updateBatchProgress(selected, loaded, total);
            if (complete) {
              for (const task of selected) {
                if (task.status === "uploading") task.parsePhase = "parsing";
              }
            }
          },
          controller.signal,
        );
        const itemsByClientId = new Map(items.map((item) => [item.client_file_id, item]));
        for (const task of selected) {
          const item = itemsByClientId.get(task.clientFileId);
          if (!item) throw new Error(ui("batchUploadReturnedNoResultFor", task.filename));
          applyItem(task, item);
        }
        return;
      } catch (error) {
        if (error instanceof DOMException && error.name === "AbortError") {
          for (const task of selected) {
            task.status = "cancelled";
            task.error = "";
            task.parsePhase = null;
          }
          return;
        }
        // The API may be configured with a smaller request window than the
        // frontend's local window. A preflight 413, or an unexpected batch
        // 500 after some files have committed, is recoverable by recursively
        // splitting the same reserved tasks; a singleton remains a genuine
        // per-file failure.
        if (
          error instanceof ApiError
          && (error.status === 413 || error.status === 500)
          && selected.length > 1
        ) {
          const midpoint = Math.ceil(selected.length / 2);
          for (const task of selected) {
            task.status = "queued";
            setTaskLoaded(task, 0);
            task.error = ui("adjustingBatchSize");
            task.parsePhase = null;
          }
          await Promise.all([
            runTaskBatch(selected.slice(0, midpoint), runId),
            runTaskBatch(selected.slice(midpoint), runId),
          ]);
          return;
        }
        const retryable = error instanceof ApiError
          && (error.status === 0 || error.status === 429 || error.status === 502 || error.status === 503 || error.status === 504);
        if (!retryable || selected.some((task) => task.attempt >= MAX_AUTOMATIC_ATTEMPTS)) {
          for (const task of selected) {
            task.status = "failed";
            task.error = error instanceof Error ? error.message : ui("uploadFailed");
            task.parsePhase = "failed";
          }
          return;
        }
        const attempt = Math.max(...selected.map((task) => task.attempt));
        const retrySeconds = error.retryAfterSeconds ?? Math.min(30, 2 ** (attempt - 1));
        for (const task of selected) {
          task.status = "queued";
          task.error = ui("retryingInSeconds", retrySeconds);
        }
        const retryAt = Date.now() + retrySeconds * 1000;
        while (
          Date.now() < retryAt
          && runId === queueRunId
          && !queuePaused.value
          && !queueCancelled.value
        ) {
          await new Promise((resolve) => window.setTimeout(resolve, Math.min(1000, retryAt - Date.now())));
        }
        if (queuePaused.value || queueCancelled.value || runId !== queueRunId) return;
      } finally {
        for (const task of selected) task.controller = null;
      }
    }
  } finally {
    for (const task of selected) {
      task.reserved = false;
      if (runId !== queueRunId && task.status === "uploading") task.status = "cancelled";
    }
  }
}

async function queueWorker(runId: number): Promise<void> {
  while (runId === queueRunId && !queuePaused.value && !queueCancelled.value) {
    const selected = claimTaskBatch();
    if (!selected.length) return;
    await runTaskBatch(selected, runId);
  }
}

async function startQueue(): Promise<void> {
  if (!canStart.value) return;
  setupError.value = "";
  queueError.value = "";
  try {
    const activeBatch = await ensureBatch();
    if (activeBatch.status === "paused") {
      batch.value = await api.updateUploadBatchStatus(activeBatch.id, "active");
    }
    queuePaused.value = false;
    queueCancelled.value = false;
    resetTaskClaimQueue();
    queueRunning.value = true;
    const runId = ++queueRunId;
    markUploadBatchActive(activeBatch.id);
    try {
      await Promise.all(Array.from({ length: concurrency.value }, () => queueWorker(runId)));
      if (runId === queueRunId && viewMounted) {
        await refreshBatch();
        // Upload requests may only reach `staged` or `processing`; reconcile
        // those server-side transitions while avoiding an extra items request
        // after a terminal upload response has already supplied every item.
        if (
          batch.value?.status !== "completed"
          || tasks.value.some((task) => ["uploading", "staged", "processing"].includes(task.status))
        ) {
          await refreshLocalItems();
        }
        await refreshRecentBatches();
        if (
          batch.value?.status === "completed"
          && batch.value.failed_count === 0
          && batch.value.cancelled_count === 0
        ) {
          // Keep the completed summary visible briefly, then reset the queue
          // for the next batch. The summary is rendered from the still-present
          // batch/task state so users can see the finished counts.
          const completedBatchId = batch.value.id;
          window.setTimeout(() => {
            if (viewMounted && batch.value?.id === completedBatchId) void newBatch();
          }, BATCH_COMPLETION_RESET_DELAY_MS);
        }
      }
    } finally {
      markUploadBatchInactive(activeBatch.id);
    }
  } catch (error) {
    queueError.value = () => error instanceof Error ? error.message : ui("couldNotStartQueue");
  } finally {
    queueRunning.value = false;
  }
}

async function pauseQueue(): Promise<void> {
  if (!batch.value || queuePaused.value) return;
  queuePaused.value = true;
  try {
    batch.value = await api.updateUploadBatchStatus(batch.value.id, "paused");
  } catch (error) {
    queueError.value = () => error instanceof Error ? error.message : ui("couldNotPause");
  }
}

async function cancelQueue(): Promise<void> {
  if (!batch.value || queueCancelled.value) return;
  queueCancelled.value = true;
  queuePaused.value = true;
  queueRunId += 1;
  for (const task of tasks.value) {
    if (task.status === "queued") task.status = "cancelled";
    task.controller?.abort();
  }
  try {
    batch.value = await api.cancelUploadBatch(batch.value.id);
    await refreshRecentBatches();
  } catch (error) {
    queueError.value = () => error instanceof Error ? error.message : ui("couldNotCancel");
  }
}

async function retryTask(task: QueueTask): Promise<void> {
  if (!batch.value || !task.file || task.status !== "failed") return;
  try {
    const item = await api.retryUploadBatchItem(batch.value.id, task.clientFileId);
    applyItem(task, item);
    await refreshBatch();
    queueCancelled.value = false;
    await startQueue();
  } catch (error) {
    task.error = error instanceof Error ? error.message : ui("couldNotRetry");
  }
}

async function retryFailed(): Promise<void> {
  if (!batch.value) return;
  try {
    batch.value = await api.retryFailedUploadBatchItems(batch.value.id);
    for (const task of tasks.value) {
      if (task.status === "failed" && task.file) {
        task.status = "queued";
        task.error = "";
        task.ingestionStatus = null;
        task.ingestionError = "";
      }
    }
    queueCancelled.value = false;
    await startQueue();
  } catch (error) {
    queueError.value = () => error instanceof Error ? error.message : ui("couldNotRetry");
  }
}

function taskStatusLabel(task: QueueTask): string {
  if (task.ingestionStatus === "pending") return ui("uploadedWaitingToParse");
  if (task.ingestionStatus === "processing") return ui("claimedForParsing");
  if (task.ingestionStatus === "partial") return ui("parsedSomeFramesAvailable");
  if (task.ingestionStatus === "filtered") return ui("savedNoRecognizedFrames");
  if (task.ingestionStatus === "failed") return ui("uploadedParsingFailed");
  if (task.ingestionStatus === "succeeded") return ui("parsingComplete");
  if (task.status === "uploading" && task.parsePhase === "parsing") {
    const suffix = task.parseTotal > 0 ? ` · ${task.parseCompleted}/${task.parseTotal}` : "";
    return ui("parsingLabel", suffix);
  }
  if (task.status === "uploading" && task.parsePhase === "parsed") return ui("parsedSavingResults");
  if (task.status === "uploading" && task.parsePhase === "parse_failed") return ui("parsingFailedFinishingUp");
  return {
    queued: ui("queued"),
    uploading: ui("uploading"),
    staged: ui("uploadedWaitingToParse"),
    processing: ui("parsingOnServer"),
    succeeded: ui("complete"),
    failed: ui("failed"),
    cancelled: ui("cancel"),
  }[task.status];
}

function batchStatusLabel(status: UploadBatch["status"]): string {
  return { active: ui("inProgress"), paused: ui("paused"), completed: ui("finished"), cancelled: ui("cancelled") }[status];
}

async function newBatch(): Promise<void> {
  queueRunId += 1;
  for (const task of tasks.value) task.controller?.abort();
  batch.value = null;
  resetTaskClaimQueue();
  replaceLocalTasks([]);
  remoteItems.value = [];
  remoteMode.value = false;
  remoteTotal.value = 0;
  queuePage.value = 0;
  statusFilter.value = "all";
  queuePaused.value = false;
  queueCancelled.value = false;
  queueError.value = "";
  setupError.value = "";
  window.localStorage.removeItem("tricycle.lastUploadBatch");
  const query = { ...route.query };
  delete query.batch;
  await router.replace({ query });
}

function previousPage(): void {
  queuePage.value = Math.max(0, queuePage.value - 1);
}

function nextPage(): void {
  queuePage.value = Math.min(pageCount.value - 1, queuePage.value + 1);
}

watch(concurrency, (value) => {
  const normalized = Math.min(6, Math.max(1, Number(value) || 1));
  concurrency.value = normalized;
  window.localStorage.setItem("tricycle.uploadConcurrency", String(normalized));
});
watch(projectContext.currentProjectId, (value) => {
  if (!batch.value && !selectedProjectId.value && value) selectedProjectId.value = value;
});
watch(() => route.query.project_id, (value) => {
  if (!batch.value && typeof value === "string" && value) selectedProjectId.value = value;
});
watch(selectedProjectId, () => void refreshRecentBatches());
watch([statusFilter, queuePage], () => {
  if (remoteMode.value) void refreshRemoteItems();
});
watch(statusFilter, () => { queuePage.value = 0; });
onMounted(async () => {
  viewMounted = true;
  progressPollTimer = window.setInterval(
    () => void pollUploadProgress(),
    UPLOAD_PROGRESS_POLL_INTERVAL_MS,
  );
  await refreshRecentBatches();
  const routeBatch = typeof route.query.batch === "string" ? route.query.batch : null;
  const lastBatch = window.localStorage.getItem("tricycle.lastUploadBatch");
  if (routeBatch) await openBatch(routeBatch, recentBatches.value.find(item => item.id === routeBatch)?.project_id);
  else if (!projectContext.catalogScope.value && lastBatch && recentBatches.value.some((item) => item.id === lastBatch)) await openBatch(lastBatch);
});

onBeforeUnmount(() => {
  viewMounted = false;
  closeTaskError();
  if (progressPollTimer !== null) {
    window.clearInterval(progressPollTimer);
    progressPollTimer = null;
  }
  if (preserveQueueOnUnmount) return;
  queueRunId += 1;
  for (const task of tasks.value) task.controller?.abort();
});
</script>

<template>
  <main class="upload-page">
    <header class="upload-page-header">
      <div>
        <span class="eyebrow">{{ ui('uploadSection') }}</span>
        <h1>{{ ui('batchFileUpload') }}</h1>
      </div>
      <div class="upload-page-header-actions">
        <UiButton v-if="batch" variant="secondary" :disabled="queueRunning" @click="newBatch">
          <Plus :size="16" aria-hidden="true" />{{ ui('newBatch') }}
        </UiButton>
        <RouterLink class="command-button command-button-secondary" :to="{ name: 'artifacts', query: { scope: route.query.scope, project_id: projectContext.catalogScope.value ? undefined : selectedProjectId } }">
          <FileStack :size="16" aria-hidden="true" />{{ ui('fileCatalog') }}
        </RouterLink>
      </div>
    </header>

    <section class="upload-setup" aria-labelledby="upload-setup-title">
      <div class="upload-settings">
        <header><h2 id="upload-setup-title">{{ ui('batchSettings') }}</h2><span v-if="batch">{{ shortId(batch.id) }}</span></header>
        <label>
          <span>{{ ui('projects') }}</span>
          <select v-model="selectedProjectId" :disabled="settingsLocked" :aria-label="ui('uploadProject')">
            <option v-if="projectContext.catalogScope.value" value="" disabled>{{ ui('selectDestinationProject') }}</option>
            <option v-for="project in uploadProjects" :key="project.project_id" :value="project.project_id">
              {{ project.organization_name }} / {{ project.project_name }}
            </option>
          </select>
        </label>
        <label>
          <span>{{ ui('fileType') }}</span>
          <select v-model="artifactKind" :disabled="settingsLocked" :aria-label="ui('uploadFileType')">
            <option value="calculation_output">{{ ui('calculationOutput') }}</option>
            <option value="input">{{ ui('calculationInput') }}</option>
            <option value="workflow_manifest">{{ ui('workflowManifest') }}</option>
            <option value="auxiliary">{{ ui('auxiliaryFile') }}</option>
          </select>
        </label>
        <label>
          <span>{{ ui('concurrency') }} <strong>{{ concurrency }}</strong></span>
          <input v-model.number="concurrency" type="range" min="1" max="6" step="1" :aria-label="ui('concurrentUploads')">
        </label>
      </div>

      <div class="upload-metadata">
        <header><h2>{{ ui('sharedMetadata') }}</h2><span>{{ ui('metadataCount', metadataRows.filter((row) => row.key.trim()).length) }}</span></header>
        <div class="metadata-rows">
          <div v-for="row in metadataRows" :key="row.id" class="metadata-row">
            <input v-model="row.key" :disabled="settingsLocked" type="text" maxlength="128" :placeholder="ui('key')" :aria-label="ui('metadataKey')">
            <input v-model="row.value" :disabled="settingsLocked" type="text" maxlength="2048" :placeholder="ui('value')" :aria-label="ui('metadataValue')">
            <button class="icon-button" type="button" :title="ui('removeMetadata')" :aria-label="ui('removeMetadata')" :disabled="settingsLocked" @click="removeMetadataRow(row.id)">
              <Trash2 :size="15" aria-hidden="true" />
            </button>
          </div>
        </div>
        <button class="command-button command-button-secondary metadata-add" type="button" :disabled="settingsLocked" @click="addMetadataRow">
          <Plus :size="15" aria-hidden="true" />{{ ui('addField') }}
        </button>
      </div>

      <div class="upload-source">
        <header><h2>{{ ui('fileSource') }}</h2><span>{{ ui('countTotal', tasks.length.toLocaleString(currentLocale())) }}</span></header>
        <div class="upload-dropzone" :aria-busy="readingDrop" @dragover.prevent @drop.prevent="droppedFiles">
          <UploadCloud :size="25" aria-hidden="true" />
          <strong>{{ ui('dropFiles') }}</strong>
          <span>{{ readingDrop ? ui('readingFolder') : formatBytes(totalBytes) }}</span>
        </div>
        <div class="upload-source-actions">
          <input ref="fileInput" class="sr-only" type="file" multiple @change="selectedFiles">
          <input ref="folderInput" class="sr-only" type="file" multiple webkitdirectory @change="selectedFiles">
          <button class="command-button command-button-secondary" type="button" :title="ui('selectAgainToAppendFilesToThe')" :disabled="settingsLocked" @click="fileInput?.click()">
            <Files :size="16" aria-hidden="true" />{{ ui('selectFile') }}
          </button>
          <button class="command-button command-button-secondary" type="button" :title="ui('appendFolders')" :disabled="settingsLocked" @click="folderInput?.click()">
            <FolderOpen :size="16" aria-hidden="true" />{{ ui('selectFolder') }}
          </button>
        </div>
        <div v-if="remoteMode && batch?.status !== 'completed' && batch?.status !== 'cancelled'" class="reattach-files">
          <input ref="reattachFileInput" class="sr-only" type="file" multiple @change="reattachSelectedFiles">
          <input ref="reattachFolderInput" class="sr-only" type="file" multiple webkitdirectory @change="reattachSelectedFiles">
          <button class="command-button command-button-secondary" type="button" :title="ui('selectAgainToAppendFilesToThe')" :disabled="loadingBatch" @click="reattachFileInput?.click()">
            <Files :size="16" aria-hidden="true" />{{ ui('reselectFiles') }}
          </button>
          <button class="command-button command-button-secondary" type="button" :title="ui('appendFolders')" :disabled="loadingBatch" @click="reattachFolderInput?.click()">
            <FolderOpen :size="16" aria-hidden="true" />{{ ui('reselectFolder') }}
          </button>
          <button
            v-if="batch && (batch.uploading_count || batch.processing_count) && !isUploadBatchActive(batch.id)"
            class="command-button command-button-secondary"
            type="button"
            :disabled="loadingBatch"
            @click="recoverInterruptedUpload"
          >
            <RotateCcw :size="16" aria-hidden="true" />{{ ui('recoverInterruptedUpload') }}
          </button>
        </div>
      </div>
    </section>

    <p v-if="setupError" class="inline-error upload-page-message" role="alert">{{ setupError }}</p>
    <p v-if="queueError" class="inline-error upload-page-message" role="alert">{{ queueError }}</p>

    <section class="upload-queue-workspace" aria-labelledby="upload-queue-title">
      <header class="upload-queue-toolbar">
        <div>
          <span class="eyebrow">{{ ui('queueSection') }}</span>
          <h2 id="upload-queue-title">{{ ui('uploadQueue') }}</h2>
        </div>
        <div class="upload-queue-actions">
          <button v-if="!queueRunning" class="command-button" type="button" :disabled="!canStart" @click="startQueue">
            <Play :size="16" aria-hidden="true" />{{ batch?.status === "paused" ? ui('resume') : ui('startUpload') }}
          </button>
          <button v-else class="command-button command-button-secondary" type="button" :disabled="queuePaused" @click="pauseQueue">
            <Pause :size="16" aria-hidden="true" />{{ ui('pause') }}
          </button>
          <button v-if="batchCounters.failed && !remoteMode" class="command-button command-button-secondary" type="button" :disabled="queueRunning" @click="retryFailed">
            <RotateCcw :size="16" aria-hidden="true" />{{ ui('retryFailedItems') }}
          </button>
          <button v-if="batch && batch.status !== 'completed' && batch.status !== 'cancelled'" class="icon-button" type="button" :title="ui('cancelBatch')" :aria-label="ui('cancelBatch')" @click="cancelQueue">
            <X :size="17" aria-hidden="true" />
          </button>
        </div>
      </header>

      <div class="upload-progress-band">
        <div><strong>{{ batchCounters.succeeded.toLocaleString(currentLocale()) }}</strong><span>{{ ui('complete') }}</span></div>
        <div><strong>{{ batchCounters.failed.toLocaleString(currentLocale()) }}</strong><span>{{ ui('failed') }}</span></div>
        <div><strong>{{ batchCounters.staged.toLocaleString(currentLocale()) }}</strong><span>{{ ui('waitingToParseLabel') }}</span></div>
        <div><strong>{{ batchCounters.processing.toLocaleString(currentLocale()) }}</strong><span>{{ ui('parsingStatus') }}</span></div>
        <div><strong>{{ batchCounters.cancelled.toLocaleString(currentLocale()) }}</strong><span>{{ ui('cancel') }}</span></div>
        <div><strong>{{ batchCounters.total.toLocaleString(currentLocale()) }}</strong><span>{{ ui('total') }}</span></div>
        <div class="upload-progress-total">
          <span>{{ remoteMode ? batchStatusLabel(batch?.status ?? "active") : `${overallPercent}% · ${formatBytes(uploadedBytes)}` }}</span>
          <progress :value="remoteMode ? batchCounters.succeeded : uploadedBytes" :max="remoteMode ? Math.max(1, batchCounters.total) : Math.max(1, totalBytes)"></progress>
        </div>
      </div>

      <div class="upload-list-controls">
        <label>
          <span class="sr-only">{{ ui('queueStatusFilter') }}</span>
          <select v-model="statusFilter" :aria-label="ui('queueStatusFilter')">
            <option value="all">{{ ui('allStatuses') }}</option>
            <option value="queued">{{ ui('queued') }}</option>
            <option value="uploading">{{ ui('uploading') }}</option>
            <option value="staged">{{ ui('waitingToParseLabel') }}</option>
            <option value="processing">{{ ui('parsingStatus') }}</option>
            <option value="succeeded">{{ ui('complete') }}</option>
            <option value="failed">{{ ui('failed') }}</option>
            <option value="cancelled">{{ ui('cancel') }}</option>
          </select>
        </label>
        <span>{{ ui('uploadPage', filteredTotal.toLocaleString(currentLocale()), queuePage + 1, pageCount) }}</span>
        <UiIconButton :label="t('upload.previousBatch')" :disabled="queuePage === 0" @click="previousPage">
          <ChevronLeft :size="16" aria-hidden="true" />
        </UiIconButton>
        <UiIconButton :label="t('upload.nextBatch')" :disabled="queuePage + 1 >= pageCount" @click="nextPage">
          <ChevronRight :size="16" aria-hidden="true" />
        </UiIconButton>
        <UiIconButton v-if="remoteMode" :label="t('upload.refreshBatch')" :disabled="loadingBatch" @click="refreshBatch().then(refreshRemoteItems)">
          <RefreshCw :size="16" aria-hidden="true" />
        </UiIconButton>
      </div>

      <div class="upload-task-list" role="list" :aria-label="ui('uploadFileStatus')">
        <div v-if="loadingBatch" class="table-loading">{{ ui('loadingUploadBatch') }}</div>
        <div v-else-if="!visibleTasks.length" class="compact-empty">{{ ui('queueEmpty') }}</div>
        <div v-for="task in visibleTasks" v-else :key="task.clientFileId" class="upload-task-row" :class="[`is-${task.status}`, { 'is-parsing': task.ingestionStatus === 'processing' }]" role="listitem">
          <span class="upload-task-status" :title="taskStatusLabel(task)"></span>
          <div class="upload-task-name"><strong>{{ task.filename }}</strong><span>{{ task.relativePath }}</span></div>
          <span class="upload-task-size">{{ formatBytes(task.size) }}</span>
          <div class="upload-task-progress">
            <progress :value="['staged', 'processing', 'succeeded'].includes(task.status) ? task.size : task.loaded" :max="Math.max(1, task.size)"></progress>
            <span>{{ taskStatusLabel(task) }}<template v-if="task.attempt"> {{ ui('attempts', task.attempt) }}</template></span>
          </div>
          <button
            v-if="task.error"
            class="upload-task-error"
            type="button"
            :title="ui('viewFullError')"
            :aria-label="ui('viewFullErrorFor', task.filename)"
            @click="openTaskError(task)"
          >
            <CircleAlert :size="14" aria-hidden="true" />
            <span>{{ task.error }}</span>
          </button>
          <span v-else class="upload-task-error-placeholder" aria-hidden="true"></span>
          <RouterLink
            v-if="task.artifactId"
            class="icon-button"
            :to="{ name: 'artifact-detail', params: { artifactId: task.artifactId }, query: route.query }"
            :title="ui('viewFile')"
            :aria-label="ui('viewFile')"
          >
            <FileStack :size="15" aria-hidden="true" />
          </RouterLink>
          <button v-else-if="task.status === 'failed' && task.file" class="icon-button" type="button" :title="ui('retryFile')" :aria-label="ui('retryFile')" :disabled="queueRunning" @click="retryTask(task)">
            <RotateCcw :size="15" aria-hidden="true" />
          </button>
          <span v-else class="upload-task-action-placeholder"></span>
        </div>
      </div>
    </section>

    <section class="upload-history" aria-labelledby="upload-history-title">
      <header><div><span class="eyebrow">{{ ui('batchesSection') }}</span><h2 id="upload-history-title">{{ ui('recentBatches') }}</h2></div></header>
      <nav v-if="projectContext.catalogScope.value && historyTotal > 8" class="pagination-controls" :aria-label="ui('uploadBatchPages')">
        <button class="command-button command-button-muted" :disabled="historyOffset === 0" @click="refreshRecentBatches(historyOffset - 8)">{{ ui('previousPage') }}</button>
        <button class="command-button command-button-muted" :disabled="historyOffset + 8 >= historyTotal" @click="refreshRecentBatches(historyOffset + 8)">{{ ui('nextPage') }}</button>
      </nav>
      <div class="upload-history-list">
        <button v-for="item in recentBatches" :key="item.id" type="button" :class="{ 'is-active': item.id === batch?.id }" @click="openBatch(item.id, item.project_id)">
          <span><strong><template v-if="projectContext.catalogScope.value">{{ projectContext.projectNames.value.get(item.project_id) }} · </template>{{ shortId(item.id) }}</strong><small>{{ new Date(item.created_at).toLocaleString(currentLocale()) }}</small></span>
          <span>{{ item.succeeded_count.toLocaleString(currentLocale()) }} / {{ item.total_count.toLocaleString(currentLocale()) }}</span>
          <span :class="`status-${item.status}`">{{ batchStatusLabel(item.status) }}</span>
        </button>
        <div v-if="!recentBatches.length" class="compact-empty">{{ ui('noUploadBatchesYet') }}</div>
      </div>
    </section>

    <UiDrawer
      :open="selectedErrorTask !== null"
      :title="t('upload.errorTitle')"
      :eyebrow="t('upload.diagnostics')"
      title-id="upload-error-title"
      width-class="upload-error-drawer"
      @close="closeTaskError"
    >
      <div v-if="selectedErrorTask" class="upload-error-content">
        <div class="upload-error-file">
          <strong>{{ selectedErrorTask.filename }}</strong>
          <span>{{ selectedErrorTask.relativePath }}</span>
        </div>
        <dl class="upload-error-meta">
          <div><dt>{{ t("upload.status") }}</dt><dd>{{ taskStatusLabel(selectedErrorTask) }}</dd></div>
          <div><dt>{{ t("upload.attempts") }}</dt><dd>{{ selectedErrorTask.attempt }}</dd></div>
        </dl>
        <section class="upload-error-message" aria-labelledby="upload-error-message-title">
          <h3 id="upload-error-message-title">{{ t("upload.message") }}</h3>
          <pre>{{ selectedErrorTask.error }}</pre>
        </section>
      </div>
    </UiDrawer>
  </main>
</template>
