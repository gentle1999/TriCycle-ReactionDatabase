<script setup lang="ts">
import { CircleAlert, FileStack, RotateCcw } from "@lucide/vue";
import { shallowRef } from "vue";
import { useI18n } from "vue-i18n";
import { RouterLink, useRoute } from "vue-router";

import { UiDrawer } from "@/components/ui";
import { formatBytes } from "@/format";
import { ui } from "@/i18n";
import type { QueueTask } from "@/uploads/tasks";

defineProps<{ visibleTasks: QueueTask[]; loading: boolean; disabled: boolean }>();
const emit = defineEmits<{ retry: [task: QueueTask] }>();
const { t } = useI18n();
const route = useRoute();
const selectedErrorTask = shallowRef<QueueTask | null>(null);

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
    cancelled: ui("cancelled"),
  }[task.status];
}
</script>

<template>
  <div class="upload-task-list" role="list" :aria-label="ui('uploadFileStatus')">
    <div v-if="loading" class="table-loading">{{ ui('loadingUploadBatch') }}</div>
    <div v-else-if="!visibleTasks.length" class="compact-empty">{{ ui('queueEmpty') }}</div>
    <div v-for="task in visibleTasks" v-else :key="task.clientFileId" class="upload-task-row" :class="[`is-${task.status}`, { 'is-parsing': task.ingestionStatus === 'processing' }]" role="listitem">
      <span class="upload-task-status" :title="taskStatusLabel(task)"></span>
      <div class="upload-task-name"><strong>{{ task.filename }}</strong><span>{{ task.relativePath }}</span></div>
      <span class="upload-task-size">{{ formatBytes(task.size) }}</span>
      <div class="upload-task-progress">
        <progress :value="task.loaded" :max="Math.max(1, task.size)"></progress>
        <span>{{ taskStatusLabel(task) }}<template v-if="task.attempt"> {{ ui('attempts', task.attempt) }}</template></span>
      </div>
      <button
        v-if="task.error"
        class="upload-task-error"
        type="button"
        :title="ui('viewFullError')"
        :aria-label="ui('viewFullErrorFor', task.filename)"
        @click="selectedErrorTask = task"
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
      <button v-else-if="task.status === 'failed' && task.file" class="icon-button" type="button" :title="ui('retryFile')" :aria-label="ui('retryFile')" :disabled="disabled" @click="emit('retry', task)">
        <RotateCcw :size="15" aria-hidden="true" />
      </button>
      <span v-else class="upload-task-action-placeholder"></span>
    </div>
  </div>

  <UiDrawer
    :open="selectedErrorTask !== null"
    :title="t('upload.errorTitle')"
    :eyebrow="t('upload.diagnostics')"
    title-id="upload-error-title"
    width-class="upload-error-drawer"
    @close="selectedErrorTask = null"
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
</template>
