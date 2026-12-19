import { computed, onScopeDispose, ref, shallowRef, watch } from "vue";
import { useRoute, useRouter } from "vue-router";

import { api, ApiError } from "@/api";
import { currentLocale, ui, useMessage } from "@/i18n";
import type { UploadBatch } from "@/types";
import { isUploadBatchActive } from "@/uploadQueueState";
import { fetchBatchItems } from "@/uploads/batches";
import { lastBatchId, rememberBatch } from "@/uploads/preferences";
import {
  createQueue, createQueuedTask, MAX_QUEUE_FILES, reattachFiles, validateSelection, type LocalQueue, type SelectedFile,
} from "@/uploads/tasks";
import { useProjectContext } from "./useProjectContext";
import { useUploadHistory } from "./useUploadHistory";

export function useUploadBatch() {
  const route = useRoute();
  const router = useRouter();
  const { currentProjectId, catalogScope, scopedProjects } = useProjectContext();
  const uploadProjects = computed(() => scopedProjects.value.filter(p => p.permissions.includes("artifact:upload")));
  const selectedProjectId = shallowRef(currentProjectId.value ?? "");
  const artifactKind = shallowRef<UploadBatch["artifact_kind"]>("calculation_output");
  const canUpload = computed(() => uploadProjects.value.some(p => p.project_id === selectedProjectId.value));
  const history = useUploadHistory(selectedProjectId);
  const batch = shallowRef<UploadBatch | null>(null);
  // A history entry has no local files until the user reattaches them.
  const queue = ref<LocalQueue | null>(createQueue());
  const setupError = useMessage("");
  const loadingBatch = shallowRef(false);
  let request: AbortController | null = null;
  let disposed = false;

  onScopeDispose(() => {
    disposed = true;
    request?.abort();
  });

  function addFiles(files: SelectedFile[]) {
    const local = queue.value;
    if (!local || batch.value || loadingBatch.value || !files.length) return;
    setupError.value = "";
    const error = validateSelection(local.tasks, files);
    if (error) {
      if (error.issue === "limit") setupError.value = () => ui("upToFilesPerQueue", MAX_QUEUE_FILES.toLocaleString(currentLocale()));
      else if (error.issue === "duplicate") setupError.value = () => ui("duplicateRelativePaths");
      else setupError.value = () => ui("alreadyInTheQueue", error.path);
      return;
    }
    local.tasks.push(...files.map(createQueuedTask));
  }

  function reset() {
    request?.abort();
    request = null;
    loadingBatch.value = false;
    batch.value = null;
    queue.value = createQueue();
    setupError.value = "";
  }

  function newBatch() {
    reset();
    rememberBatch(null);
    return router.replace({ query: { ...route.query, batch: undefined } });
  }

  function selectBatch(value: UploadBatch) {
    batch.value = value;
    selectedProjectId.value = value.project_id;
    artifactKind.value = value.artifact_kind;
    if (disposed) return;
    rememberBatch(value.id);
    return router.replace({ query: { ...route.query, project_id: value.project_id, batch: value.id } });
  }

  async function openBatch(batchId: string, owner = selectedProjectId.value) {
    request?.abort();
    const controller = new AbortController();
    request = controller;
    loadingBatch.value = true;
    setupError.value = "";
    try {
      if (!owner) throw new Error(ui("selectAProject"));
      const selected = await api.uploadBatch(batchId, owner, controller.signal);
      if (controller.signal.aborted) return;
      queue.value = null;
      await selectBatch(selected);
    } catch (error) {
      if (controller.signal.aborted) return;
      if (error instanceof ApiError && error.status === 404) {
        if (lastBatchId() === batchId) rememberBatch(null);
        if (route.query.batch === batchId) await newBatch();
        return;
      }
      setupError.value = () => error instanceof Error ? error.message : ui("couldNotLoadUploadBatch");
    } finally {
      if (request === controller) {
        request = null;
        loadingBatch.value = false;
      }
    }
  }

  async function ensureBatch(metadata: Record<string, string>) {
    if (batch.value) return batch.value;
    if (!canUpload.value) throw new Error(ui("selectAProject"));
    const local = queue.value;
    if (!local?.tasks.length) throw new Error(ui("selectFiles"));
    const created = await api.createUploadBatch({
      project_id: selectedProjectId.value,
      artifact_kind: artifactKind.value,
      shared_metadata: metadata,
      files: local.tasks.map(task => ({
        client_file_id: task.clientFileId,
        original_filename: task.filename,
        relative_path: task.relativePath,
        size_bytes: task.size,
        media_type: task.mediaType,
      })),
    });
    if (!disposed && queue.value === local) {
      await selectBatch(created);
      void history.refresh();
    }
    return created;
  }

  async function restoreBatch(files?: File[]) {
    const current = batch.value;
    if (!current || isUploadBatchActive(current.id) || loadingBatch.value) return;
    const controller = new AbortController();
    request = controller;
    loadingBatch.value = true;
    setupError.value = "";
    try {
      let items = files ? await fetchBatchItems(current, controller.signal) : [];
      if (!files || items.some(item => item.status === "uploading")) {
        const restored = await api.recoverUploadBatch(current.id, controller.signal);
        if (controller.signal.aborted) return;
        batch.value = restored;
        setupError.value = () => ui(files ? "interruptedUploadRestored" : "reselectInterruptedUpload");
        if (files) items = await fetchBatchItems(restored, controller.signal);
      }
      if (files && !controller.signal.aborted) {
        const merged = reattachFiles(items, queue.value?.tasks ?? [], files);
        queue.value = createQueue(merged);
        const missing = merged.filter(task => task.status === "queued" && !task.file).length;
        if (missing) setupError.value = () => ui("missingFilesCount", missing.toLocaleString(currentLocale()));
      }
    } catch (error) {
      if (!controller.signal.aborted) {
        setupError.value = () => error instanceof Error ? error.message : ui(files ? "couldNotRelinkFiles" : "couldNotRecoverInterruptedUpload");
      }
    } finally {
      if (request === controller) {
        request = null;
        loadingBatch.value = false;
      }
    }
  }

  // selectBatch writes its owner and ID together. Other changes come from
  // project navigation or browser history and must supersede a pending load.
  watch([currentProjectId, () => route.query.batch], ([owner, requested]) => {
    if (route.name !== "uploads") return;
    if (batch.value && batch.value.id === requested && batch.value.project_id === owner) return;
    reset();
    selectedProjectId.value = owner ?? "";
  });

  // Wait for history once so a cross-project deep link can resolve its owner.
  // A late history response must never replace files already picked by the user.
  let initial = true;
  watch([() => route.query.batch, history.loading], ([value, loading]) => {
    if (loading || loadingBatch.value) return;
    const explicit = typeof value === "string" ? value : null;
    const remembered = initial && !catalogScope.value ? lastBatchId() : null;
    initial = false;
    const known = history.batches.value.find(item => item.id === (explicit ?? remembered));
    const id = explicit ?? known?.id;
    if (id && id !== batch.value?.id && !queue.value?.tasks.length) void openBatch(id, known?.project_id);
  }, { immediate: true });

  return {
    batch, queue, uploadProjects, selectedProjectId, artifactKind, canUpload, setupError, loadingBatch, history,
    addFiles, newBatch, openBatch, ensureBatch, restoreBatch,
  };
}
