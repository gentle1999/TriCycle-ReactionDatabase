<script setup lang="ts">
import { ui } from "@/i18n";
import { Check, Clipboard, Download, X } from "@lucide/vue";
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";

import { artifactDownloadUrl } from "@/api";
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
const copied = ref(false);
const downloadUrl = computed(() =>
  props.preview ? artifactDownloadUrl(props.preview.id, props.projectId ?? undefined) : "#",
);

async function copyPreview(): Promise<void> {
  if (!props.preview) return;
  // navigator.clipboard only exists in secure contexts (HTTPS/localhost);
  // degrade to a no-op when the frontend is served over plan HTTP on a LAN host.
  if (!navigator.clipboard?.writeText) return;
  await navigator.clipboard.writeText(props.preview.preview_text);
  copied.value = true;
  window.setTimeout(() => {
    copied.value = false;
  }, 1600);
}

function onKeydown(event: KeyboardEvent): void {
  if (event.key === "Escape" && props.open) emit("close");
}

watch(
  () => props.open,
  (open) => {
    document.body.classList.toggle("drawer-open", open);
    if (!open) copied.value = false;
  },
);

onMounted(() => window.addEventListener("keydown", onKeydown));
onBeforeUnmount(() => {
  window.removeEventListener("keydown", onKeydown);
  document.body.classList.remove("drawer-open");
});
</script>

<template>
  <Teleport to="body">
    <Transition name="drawer">
      <button
        v-if="open"
        type="button"
        class="drawer-backdrop"
        :aria-label="ui('closeFilePreview')"
        @click="emit('close')"
      ></button>
    </Transition>
    <Transition name="drawer-panel">
      <aside v-if="open" class="detail-drawer artifact-preview-drawer" aria-labelledby="artifact-preview-title">
        <header class="drawer-header">
          <div>
            <span class="eyebrow">{{ ui('rustfsArtifact') }}</span>
            <h2 id="artifact-preview-title">{{ ui('filePreview') }}</h2>
          </div>
          <div class="drawer-actions">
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
            <button class="icon-button" type="button" :title="ui('close')" :aria-label="ui('close')" @click="emit('close')">
              <X :size="18" aria-hidden="true" />
            </button>
          </div>
        </header>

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
      </aside>
    </Transition>
  </Teleport>
</template>
