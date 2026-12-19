<script setup lang="ts">
import { Download, LoaderCircle, RotateCcw, Trash2 } from "@lucide/vue";
import { computed, shallowRef, toRef, watch } from "vue";

import { api, downloadCalculationInfo, type ArtifactBatchDownloadProgress } from "@/api";
import { useArtifactActions, type ArtifactOperation } from "@/composables/useArtifactActions";
import { useProjectContext } from "@/composables/useProjectContext";
import { formatBytes } from "@/format";
import { ui, currentLocale, useMessage } from "@/i18n";
import type { ArtifactSummary } from "@/types";

const props = defineProps<{ selected: ArtifactSummary[]; disabled: boolean }>();
const emit = defineEmits<{
  busy: [value: boolean];
  clear: [];
  completed: [operation: ArtifactOperation, ids: string[]];
}>();
const selectedArtifacts = toRef(props, "selected");
const { catalogProjectId: selectedProjectId } = useProjectContext();
const { canDownload, canDelete, canReparse, operationOwners, runBatch } = useArtifactActions();

const batchOperation = shallowRef<ArtifactOperation | null>(null);
const batchDownloadProgress = shallowRef<ArtifactBatchDownloadProgress | null>(null);
const batchDownloadBusy = computed(() => batchDownloadProgress.value !== null);
const batchProgress = shallowRef({ completed: 0, total: 0 });
const operationError = useMessage("");
const operationResult = useMessage("");

const operationBusy = computed(() => props.disabled || batchOperation.value !== null || batchDownloadBusy.value);
watch(() => batchOperation.value !== null || batchDownloadBusy.value, busy => emit("busy", busy));
watch(() => props.disabled, disabled => {
  if (disabled) {
    operationError.value = "";
    operationResult.value = "";
  }
});

const selectedDownloadableArtifacts = computed(() => selectedArtifacts.value.filter(canDownload));
function exportSelected(dataset: "files" | "frames") {
  downloadCalculationInfo({
    dataset, selection: "files", ids: selectedDownloadableArtifacts.value.map(file => file.id),
    projectId: selectedProjectId.value ?? undefined,
  });
}

const selectedDeletableArtifacts = computed(() => selectedArtifacts.value.filter(canDelete));
const selectedReparseableArtifacts = computed(() => selectedArtifacts.value.filter(canReparse));
const batchDownloadPercent = computed(() => {
  const progress = batchDownloadProgress.value;
  if (!progress || progress.totalBytes === null || progress.totalBytes <= 0) return null;
  return Math.min(100, Math.round((progress.receivedBytes / progress.totalBytes) * 100));
});
const batchDownloadStatusText = computed(() => {
  const progress = batchDownloadProgress.value;
  if (!progress) return "";
  if (progress.phase === "preparing") {
    return ui("preparingAnArchiveOfFiles", selectedDownloadableArtifacts.value.length);
  }
  if (progress.phase === "complete") return ui("savingArchive");
  if (batchDownloadPercent.value !== null) {
    return ui("downloadingArchive", batchDownloadPercent.value);
  }
  return ui("downloadingArchiveReceived", formatBytes(progress.receivedBytes));
});
function operationErrorMessage(error: unknown): string {
  return error instanceof Error ? error.message : ui("operationFailed");
}

async function downloadSelectedArtifacts(): Promise<void> {
  if (operationBusy.value) return;
  const candidates = selectedDownloadableArtifacts.value;
  if (!candidates.length) return;

  const batches = new Map<string, string[]>();
  for (const artifact of candidates) {
    const owner = selectedProjectId.value ?? artifact.project_id;
    const ids = batches.get(owner) ?? [];
    ids.push(artifact.id);
    batches.set(owner, ids);
  }

  batchDownloadProgress.value = { phase: "preparing", receivedBytes: 0, totalBytes: null };
  operationError.value = "";
  operationResult.value = "";
  try {
    for (const [projectId, ids] of batches) {
      await api.submitArtifactBatchDownload(ids, projectId, (progress) => {
        batchDownloadProgress.value = progress;
      });
    }
    emit("clear");
    operationResult.value = () => ui("startedDownloadingFiles", candidates.length);
  } catch (error) {
    operationError.value = () => ui("batchDownloadFailed", operationErrorMessage(error));
  } finally {
    batchDownloadProgress.value = null;
  }
}

async function operateSelected(operation: ArtifactOperation): Promise<void> {
  if (operationBusy.value) return;
  const candidates = operation === "delete"
    ? selectedDeletableArtifacts.value
    : selectedReparseableArtifacts.value;
  if (!candidates.length) return;

  const actionLabel = () => operation === "delete" ? ui("delete") : ui("reparse");
  const skippedCount = selectedArtifacts.value.length - candidates.length;
  const skippedNotice = skippedCount
    ? ui("skippedFiles", skippedCount)
    : "";
  const confirmed = window.confirm(
    ui("confirmBatchOperation", actionLabel(), candidates.length, operationOwners(candidates), operation === "delete" ? ui("batchDeleteWarning") : ui("batchReparseNotice"), skippedNotice),
  );
  if (!confirmed) return;

  batchOperation.value = operation;
  batchProgress.value = { completed: 0, total: candidates.length };
  operationError.value = "";
  operationResult.value = "";
  try {
    const result = await runBatch(candidates, operation, completed => {
      batchProgress.value = { completed, total: candidates.length };
    });
    if (result.succeeded.length) {
      operationResult.value = () => ui("batchSuccess", actionLabel(), result.succeeded.length, result.failed.length ? ui("failedCount", result.failed.length) : "");
      emit("completed", operation, result.succeeded);
    }
    if (result.failed.length) {
      const details = result.failed
        .slice(0, 3)
        .map(({ artifact, message }) => ui("itemWithDetails", artifact.original_filename, message))
        .join(currentLocale() === "zh-CN" ? "；" : ", ");
      operationError.value = () => ui("batchFailureDetails", actionLabel(), details, result.failed.length > 3 ? "…" : "");
    }
  } catch (error) {
    operationError.value = () => ui("batchFailure", actionLabel(), operationErrorMessage(error));
  } finally {
    batchOperation.value = null;
  }
}
</script>

<template>
  <div v-if="selectedArtifacts.length" class="artifact-bulk-toolbar" aria-live="polite">
    <div class="artifact-bulk-summary">
      <strong>{{ ui('selectedOnThisPage', selectedArtifacts.length) }}</strong>
      <span v-if="batchDownloadBusy">{{ batchDownloadStatusText }}</span>
      <span v-else-if="batchOperation">{{ batchOperation === "delete" ? ui('deletingFiles') : ui('reparsingFiles') }} {{ batchProgress.completed }} / {{ batchProgress.total }}</span>
      <span v-else>{{ ui('batchActions', selectedDownloadableArtifacts.length, selectedDeletableArtifacts.length, selectedReparseableArtifacts.length) }}</span>
    </div>
    <div class="artifact-bulk-actions">
      <button
        v-if="selectedDownloadableArtifacts.length"
        class="command-button"
        type="button"
        :disabled="operationBusy"
        @click="downloadSelectedArtifacts"
      >
        <LoaderCircle v-if="batchDownloadBusy" class="is-spinning" :size="15" aria-hidden="true" />
        <Download v-else :size="15" aria-hidden="true" />
        {{ ui('download', selectedDownloadableArtifacts.length) }}
      </button>
      <template v-if="selectedDownloadableArtifacts.length">
        <button class="command-button command-button-muted" type="button" :disabled="operationBusy" @click="exportSelected('files')">
          {{ ui("exportSelectedFiles", selectedDownloadableArtifacts.length) }}
        </button>
        <button class="command-button command-button-muted" type="button" :disabled="operationBusy" @click="exportSelected('frames')">
          {{ ui("exportFramesOfFiles") }}
        </button>
      </template>
      <button
        v-if="selectedReparseableArtifacts.length"
        class="command-button"
        type="button"
        :disabled="operationBusy"
        @click="operateSelected('reparse')"
      >
        <LoaderCircle v-if="batchOperation === 'reparse'" class="is-spinning" :size="15" aria-hidden="true" />
        <RotateCcw v-else :size="15" aria-hidden="true" />
        {{ ui('reparseLabel', selectedReparseableArtifacts.length) }}
      </button>
      <button
        v-if="selectedDeletableArtifacts.length"
        class="command-button command-button-danger"
        type="button"
        :disabled="operationBusy"
        @click="operateSelected('delete')"
      >
        <LoaderCircle v-if="batchOperation === 'delete'" class="is-spinning" :size="15" aria-hidden="true" />
        <Trash2 v-else :size="15" aria-hidden="true" />
        {{ ui('deleteLabel', selectedDeletableArtifacts.length) }}
      </button>
      <button class="command-button command-button-muted" type="button" :disabled="operationBusy" @click="emit('clear')">{{ ui('clearSelection') }}</button>
    </div>
  </div>

  <div
    v-if="batchDownloadBusy && batchDownloadProgress"
    class="artifact-batch-download-progress"
    role="status"
    aria-live="polite"
  >
    <div class="artifact-batch-download-progress-heading">
      <span><LoaderCircle class="is-spinning" :size="15" aria-hidden="true" />{{ batchDownloadStatusText }}</span>
      <strong v-if="batchDownloadPercent !== null">{{ batchDownloadPercent }}%</strong>
    </div>
    <progress
      v-if="batchDownloadPercent !== null"
      class="artifact-batch-download-progress-bar"
      :value="batchDownloadPercent"
      max="100"
      :aria-label="ui('batchDownloadProgress')"
    >{{ batchDownloadPercent }}%</progress>
    <div v-else class="artifact-batch-download-progress-track is-indeterminate" role="progressbar" :aria-label="ui('creatingArchive')">
      <span></span>
    </div>
    <div class="artifact-batch-download-progress-meta">
      <span v-if="batchDownloadProgress.phase === 'downloading'">{{ ui('received', formatBytes(batchDownloadProgress.receivedBytes)) }}<template v-if="batchDownloadProgress.totalBytes !== null"> / {{ formatBytes(batchDownloadProgress.totalBytes) }}</template></span>
      <span v-else>{{ ui('archivePreparing') }}</span>
      <span>{{ ui('eachFileWillDownloadOnlyOnce') }}</span>
    </div>
  </div>

  <p v-if="operationResult" class="upload-result" role="status">{{ operationResult }}</p>
  <p v-if="operationError" class="inline-error" role="alert">{{ operationError }}</p>
</template>
