<script setup lang="ts">
import { Files, FolderOpen, RotateCcw, UploadCloud } from "@lucide/vue";
import { shallowRef, useTemplateRef } from "vue";

import { formatBytes } from "@/format";
import { currentLocale, ui } from "@/i18n";
import { droppedFiles, selectedFiles } from "@/uploads/files";
import type { SelectedFile } from "@/uploads/tasks";

const props = defineProps<{
  count: number;
  totalBytes: number;
  settingsLocked: boolean;
  loadingBatch: boolean;
  canReattach: boolean;
  canRecover: boolean;
}>();
const emit = defineEmits<{
  add: [files: SelectedFile[]];
  reattach: [files: File[]];
  recover: [];
  error: [message: () => string];
}>();
const fileInput = useTemplateRef<HTMLInputElement>("fileInput");
const folderInput = useTemplateRef<HTMLInputElement>("folderInput");
const reattachFileInput = useTemplateRef<HTMLInputElement>("reattachFileInput");
const reattachFolderInput = useTemplateRef<HTMLInputElement>("reattachFolderInput");
const readingDrop = shallowRef(false);

function onSelect(event: Event) {
  const input = event.target as HTMLInputElement;
  if (!props.settingsLocked) emit("add", selectedFiles(input.files));
  input.value = "";
}

function onReattach(event: Event) {
  const input = event.target as HTMLInputElement;
  if (props.canReattach && !props.loadingBatch && input.files?.length) emit("reattach", Array.from(input.files));
  input.value = "";
}

async function onDrop(event: DragEvent) {
  if (!event.dataTransfer || props.settingsLocked || readingDrop.value) return;
  readingDrop.value = true;
  try {
    const files = await droppedFiles(event.dataTransfer);
    if (!props.settingsLocked) emit("add", files);
  } catch (error) {
    emit("error", () => error instanceof Error ? ui("couldNotReadDroppedFolder", error.message) : ui("couldNotReadDroppedFolderLabel"));
  } finally {
    readingDrop.value = false;
  }
}
</script>

<template>
  <div class="upload-source">
    <header><h2>{{ ui('fileSource') }}</h2><span>{{ ui('countTotal', count.toLocaleString(currentLocale())) }}</span></header>
    <div class="upload-dropzone" :aria-busy="readingDrop" @dragover.prevent @drop.prevent="onDrop" :aria-disabled="settingsLocked">
      <UploadCloud :size="25" aria-hidden="true" />
      <strong>{{ ui('dropFiles') }}</strong>
      <span>{{ readingDrop ? ui('readingFolder') : formatBytes(totalBytes) }}</span>
    </div>
    <div class="upload-source-actions">
      <input ref="fileInput" class="sr-only" type="file" multiple :disabled="settingsLocked" @change="onSelect">
      <input ref="folderInput" class="sr-only" type="file" multiple webkitdirectory :disabled="settingsLocked" @change="onSelect">
      <button class="command-button command-button-secondary" type="button" :title="ui('selectAgainToAppendFilesToThe')" :disabled="settingsLocked" @click="fileInput?.click()">
        <Files :size="16" aria-hidden="true" />{{ ui('selectFile') }}
      </button>
      <button class="command-button command-button-secondary" type="button" :title="ui('appendFolders')" :disabled="settingsLocked" @click="folderInput?.click()">
        <FolderOpen :size="16" aria-hidden="true" />{{ ui('selectFolder') }}
      </button>
    </div>
    <div v-if="canReattach" class="reattach-files">
      <input ref="reattachFileInput" class="sr-only" type="file" multiple :disabled="loadingBatch" @change="onReattach">
      <input ref="reattachFolderInput" class="sr-only" type="file" multiple webkitdirectory :disabled="loadingBatch" @change="onReattach">
      <button class="command-button command-button-secondary" type="button" :title="ui('selectAgainToAppendFilesToThe')" :disabled="loadingBatch" @click="reattachFileInput?.click()">
        <Files :size="16" aria-hidden="true" />{{ ui('reselectFiles') }}
      </button>
      <button class="command-button command-button-secondary" type="button" :title="ui('appendFolders')" :disabled="loadingBatch" @click="reattachFolderInput?.click()">
        <FolderOpen :size="16" aria-hidden="true" />{{ ui('reselectFolder') }}
      </button>
      <button
        v-if="canRecover"
        class="command-button command-button-secondary"
        type="button"
        :disabled="loadingBatch"
        @click="emit('recover')"
      >
        <RotateCcw :size="16" aria-hidden="true" />{{ ui('recoverInterruptedUpload') }}
      </button>
    </div>
  </div>
</template>
