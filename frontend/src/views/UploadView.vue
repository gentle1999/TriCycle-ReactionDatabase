<script setup lang="ts">
import { ChevronLeft, ChevronRight, FileStack, Pause, Play, Plus, RefreshCw, RotateCcw, Trash2, X } from "@lucide/vue";
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { RouterLink, useRoute } from "vue-router";

import { artifactKindOptions } from "@/artifactQuery";
import { UiButton, UiIconButton } from "@/components/ui";
import UploadFileSource from "@/components/uploads/UploadFileSource.vue";
import UploadHistory from "@/components/uploads/UploadHistory.vue";
import UploadTaskList from "@/components/uploads/UploadTaskList.vue";
import { useProjectContext } from "@/composables/useProjectContext";
import { useUploadBatch } from "@/composables/useUploadBatch";
import { useUploadItems } from "@/composables/useUploadItems";
import { useUploadProgress } from "@/composables/useUploadProgress";
import { useUploadTransfer } from "@/composables/useUploadTransfer";
import { formatBytes, shortId } from "@/format";
import { currentLocale, ui } from "@/i18n";
import { batchStatusLabel } from "@/uploads/labels";
import { randomUUID } from "@/uuid";

const route = useRoute();
const { t } = useI18n();
const { catalogScope } = useProjectContext();
const state = useUploadBatch();
const {
  batch, queue, uploadProjects, selectedProjectId, artifactKind, canUpload, setupError, loadingBatch,
  addFiles, newBatch, openBatch, restoreBatch,
} = state;
const { offset: historyOffset, total: historyTotal, batches: recentBatches } = state.history;
const {
  remoteMode, statusFilter, queuePage, visibleTasks, pageCount, filteredTotal, batchCounters,
  totalBytes, uploadedBytes, overallPercent, loadingItems, itemsError, refreshRemoteItems,
} = useUploadItems(batch, queue);
const progress = useUploadProgress(batch, queue, refreshRemoteItems);
const {
  concurrency, queueRunning, queuePaused, queueError, busy, active, canStart, canCancel,
  updating, startQueue, pauseQueue, cancelQueue, retry,
} = useUploadTransfer(state, progress);
const settingsLocked = computed(() => !!batch.value || busy.value);
const canReattach = computed(() => {
  const current = batch.value;
  if (!current || current.status === "cancelled" || !canUpload.value || active.value) return false;
  if (current.status === "completed" && !current.failed_count) return false;
  return remoteMode.value || !!queue.value?.tasks.some(task => !task.file && ["queued", "failed"].includes(task.status));
});

async function recover() {
  await restoreBatch();
  if (remoteMode.value) await refreshRemoteItems();
}

async function refreshBatch() {
  queueError.value = "";
  try {
    await progress.refresh();
  } catch (error) {
    queueError.value = () => error instanceof Error ? error.message : ui("couldNotLoadUploadBatch");
  }
}

const metadataRows = ref([{ id: randomUUID(), key: "", value: "" }]);

function addMetadataRow(): void {
  metadataRows.value.push({ id: randomUUID(), key: "", value: "" });
}

function removeMetadataRow(id: string): void {
  metadataRows.value = metadataRows.value.filter((row) => row.id !== id);
  if (!metadataRows.value.length) addMetadataRow();
}

function sharedMetadata(): Record<string, string> | null {
  const metadata: Record<string, string> = Object.create(null);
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

function submit() {
  const metadata = batch.value ? {} : sharedMetadata();
  if (metadata) void startQueue(metadata);
}
</script>

<template>
  <main class="upload-page">
    <header class="upload-page-header">
      <div>
        <span class="eyebrow">{{ ui('uploadSection') }}</span>
        <h1>{{ ui('batchFileUpload') }}</h1>
      </div>
      <div class="upload-page-header-actions">
        <UiButton v-if="batch" variant="secondary" :disabled="busy" @click="newBatch">
          <Plus :size="16" aria-hidden="true" />{{ ui('newBatch') }}
        </UiButton>
        <RouterLink class="command-button command-button-secondary" :to="{ name: 'artifacts', query: { scope: route.query.scope, project_id: catalogScope ? undefined : selectedProjectId } }">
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
            <option v-if="catalogScope" value="" disabled>{{ ui('selectDestinationProject') }}</option>
            <option v-for="project in uploadProjects" :key="project.project_id" :value="project.project_id">
              {{ project.organization_name }} / {{ project.project_name }}
            </option>
          </select>
        </label>
        <label>
          <span>{{ ui('fileType') }}</span>
          <select v-model="artifactKind" :disabled="settingsLocked" :aria-label="ui('uploadFileType')">
            <option v-for="kind in artifactKindOptions" :key="kind.value" :value="kind.value">{{ kind.label }}</option>
          </select>
        </label>
        <label>
          <span>{{ ui('concurrency') }} <strong>{{ concurrency }}</strong></span>
          <input v-model.number="concurrency" :disabled="queueRunning" type="range" min="1" max="6" step="1" :aria-label="ui('concurrentUploads')">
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
      <UploadFileSource
        :count="batchCounters.total"
        :total-bytes="totalBytes"
        :settings-locked="settingsLocked"
        :loading-batch="busy"
        :can-reattach="canReattach"
        :can-recover="Boolean(batch?.uploading_count || batch?.processing_count)"
        @add="addFiles"
        @reattach="restoreBatch"
        @recover="recover"
        @error="message => setupError = message"
      />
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
          <button v-if="!queueRunning" class="command-button" type="button" :disabled="!canStart" @click="submit">
            <Play :size="16" aria-hidden="true" />{{ batch?.status === "paused" ? ui('resume') : ui('startUpload') }}
          </button>
          <button v-else class="command-button command-button-secondary" type="button" :disabled="queuePaused || !active || updating" @click="pauseQueue">
            <Pause :size="16" aria-hidden="true" />{{ ui('pause') }}
          </button>
          <button v-if="batchCounters.failed && !remoteMode" class="command-button command-button-secondary" type="button" :disabled="busy || !canUpload" @click="retry()">
            <RotateCcw :size="16" aria-hidden="true" />{{ ui('retryFailedItems') }}
          </button>
          <button v-if="batch && batch.status !== 'completed' && batch.status !== 'cancelled'" class="icon-button" type="button" :title="ui('cancelBatch')" :aria-label="ui('cancelBatch')" :disabled="!canCancel" @click="cancelQueue">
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
        <UiIconButton :label="t('upload.previousBatch')" :disabled="queuePage === 0" @click="queuePage--">
          <ChevronLeft :size="16" aria-hidden="true" />
        </UiIconButton>
        <UiIconButton :label="t('upload.nextBatch')" :disabled="queuePage + 1 >= pageCount" @click="queuePage++">
          <ChevronRight :size="16" aria-hidden="true" />
        </UiIconButton>
        <UiIconButton v-if="remoteMode" :label="t('upload.refreshBatch')" :disabled="busy || loadingItems" @click="refreshBatch">
          <RefreshCw :size="16" aria-hidden="true" />
        </UiIconButton>
      </div>
      <p v-if="itemsError" class="inline-error" role="alert">{{ itemsError.message }}</p>
      <UploadTaskList
        :key="batch?.id"
        :visible-tasks="visibleTasks"
        :loading="loadingBatch || loadingItems"
        :disabled="busy || !canUpload"
        @retry="retry"
      />
    </section>

    <UploadHistory
      v-model:offset="historyOffset"
      :batches="recentBatches"
      :total="historyTotal"
      :active-id="batch?.id"
      :disabled="busy"
      @open="openBatch"
    />
  </main>
</template>

<style src="@/styles/upload.css"></style>
