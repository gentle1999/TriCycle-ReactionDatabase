<script setup lang="ts">
import { ui } from "@/i18n";
import { Check, Clipboard, Download } from "@lucide/vue";
import { computed, shallowRef, watch } from "vue";

import { artifactDownloadUrl } from "@/api";
import { UiDrawer } from "./ui";
import { useSession } from "@/composables/useSession";
import { formatBytes, shortId } from "@/format";
import type { ArtifactPreview } from "@/types";

const props = defineProps<{
  open: boolean;
  loading: boolean;
  error: string;
  preview: ArtifactPreview | null;
  projectId?: string | null;
}>();

const { can } = useSession();
const canDownload = computed(() => can(props.projectId ?? null, "artifact:download"));
const emit = defineEmits<{ close: [] }>();
const copied = shallowRef(false);
const downloadUrl = computed(() =>
  props.preview ? artifactDownloadUrl(props.preview.id, props.projectId ?? undefined) : "#",
);

watch(copied, (value, _, onCleanup) => {
  if (!value) return;
  const timer = window.setTimeout(() => { copied.value = false; }, 1600);
  onCleanup(() => window.clearTimeout(timer));
});
watch(() => props.open, () => { copied.value = false; });

async function copyPreview() {
  const preview = props.preview;
  if (!preview || !navigator.clipboard?.writeText) return;
  try {
    await navigator.clipboard.writeText(preview.preview_text);
    copied.value = props.open && preview === props.preview;
  } catch {
    // Clipboard access can be denied even on a secure origin.
    copied.value = false;
  }
}
</script>

<template>
  <UiDrawer
    :open="open"
    :title="ui('filePreview')"
    :eyebrow="ui('rustfsArtifact')"
    title-id="artifact-preview-title"
    width-class="artifact-preview-drawer"
    :close-label="ui('close')"
    :backdrop-label="ui('closeFilePreview')"
    @close="emit('close')"
  >
    <template #actions>
      <button
        class="icon-button"
        type="button"
        :title="ui('copyPreview')"
        :aria-label="ui('copyPreview')"
        :disabled="!preview"
        @click="copyPreview"
      >
        <Check v-if="copied" :size="17" aria-hidden="true" />
        <Clipboard v-else :size="17" aria-hidden="true" />
      </button>
      <a
        v-if="preview && canDownload"
        class="icon-button"
        :href="downloadUrl"
        :download="preview.original_filename"
        :title="ui('downloadOriginal')"
        :aria-label="ui('downloadOriginal')"
      >
        <Download :size="17" aria-hidden="true" />
      </a>
    </template>
    <div v-if="loading" class="drawer-loading">
      <div class="loading-block"></div>
      <div class="loading-block is-wide"></div>
    </div>
    <div v-else-if="error" class="drawer-error">{{ error }}</div>
    <div v-else-if="preview" class="artifact-preview-content">
      <header class="artifact-preview-meta">
        <div>
          <strong>{{ preview.original_filename }}</strong>
          <span>{{ preview.media_type }} · {{ formatBytes(preview.size_bytes) }}</span>
        </div>
        <code :title="preview.content_sha256">SHA-256 {{ shortId(preview.content_sha256) }}</code>
      </header>
      <p v-if="preview.truncated" class="preview-truncated">
        {{ ui('previewTruncated', formatBytes(preview.preview_bytes)) }}
      </p>
      <pre class="artifact-preview-text"><code>{{ preview.preview_text }}</code></pre>
    </div>
  </UiDrawer>
</template>
