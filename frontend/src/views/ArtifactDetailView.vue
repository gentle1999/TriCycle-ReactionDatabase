<script setup lang="ts">
import { ui, currentLocale, useMessage } from "@/i18n";
import { ArrowLeft, Download, FileText, LoaderCircle, RotateCcw, Save, Trash2 } from "@lucide/vue";
import { useQuery } from "@tanstack/vue-query";
import { computed, ref, watch } from "vue";
import { RouterLink, useRoute, useRouter } from "vue-router";

import { clearArtifactDetails, useArtifactFrames, useArtifactPreview, useFrameDetail } from "@/composables/useEntityQueries";
import { api, artifactDownloadUrl, downloadCalculationInfo } from "@/api";
import ArtifactParseDiagnostics from "@/components/ArtifactParseDiagnostics.vue";
import ArtifactIngestionStatus from "@/components/ArtifactIngestionStatus.vue";
import CalculationTimes from "@/components/CalculationTimes.vue";
import CalculationFrameList from "@/components/CalculationFrameList.vue";
import ChemDoodleFrameMovie3D from "@/components/ChemDoodleFrameMovie3D.vue";
import FrameDrawer from "@/components/FrameDrawer.vue";
import { useProjectContext } from "@/composables/useProjectContext";
import { formatBytes, formatProtocolLevel, labelFor, shortId, statusTone } from "@/format";
import { queryClient } from "@/queryClient";
import { withoutAccessState } from "@/routeAccessState";
import type { ArtifactSummary, Page } from "@/types";

const route = useRoute();
const router = useRouter();
const projectContext = useProjectContext();
const currentProjectId = projectContext.currentProjectId;
const artifactId = computed(() => typeof route.params.artifactId === "string" ? route.params.artifactId : null);
const navigationQuery = computed(() => withoutAccessState(route.query));
const selectedFrameId = ref<string | null>(null);

const artifactQuery = useQuery({
  queryKey: computed(() => ["artifact-detail", { id: artifactId.value, projectId: currentProjectId.value }]),
  queryFn: ({ signal }) => api.artifact(artifactId.value ?? "", { projectId: currentProjectId.value ?? undefined }, signal),
  enabled: computed(() => artifactId.value !== null && currentProjectId.value !== null),
  staleTime: 60_000,
  refetchInterval: 5_000,
});

const artifact = computed(() => artifactQuery.data.value ?? null);
const parseRevisionsQuery = useQuery({
  queryKey: computed(() => ["artifact-detail-parse-revisions", { artifactId: artifactId.value, projectId: currentProjectId.value }]),
  queryFn: ({ signal }) => api.parseRevisions({
    artifactFileId: artifactId.value ?? "", projectId: currentProjectId.value ?? undefined,
    newestFirst: true, includeProtocols: true, limit: 1,
  }, signal),
  enabled: computed(() => artifact.value !== null && currentProjectId.value !== null),
  staleTime: 30_000,
});

const latestParseRevision = computed(() => parseRevisionsQuery.data.value?.items[0] ?? null);
const protocols = computed(() => latestParseRevision.value?.segment_protocols ?? []);
const fileComments = computed(() => latestParseRevision.value?.comments?.items ?? []);
const canManageNotes = computed(() => projectContext.can("artifact:manage"));
const canDownloadArtifact = computed(() => Boolean(
  artifact.value
  && artifact.value.storage_status === "available"
  && projectContext.can("artifact:download"),
));
const canReparseArtifact = computed(() => Boolean(
  artifact.value
  && artifact.value.artifact_kind === "calculation_output"
  && artifact.value.storage_status === "available"
  && !["pending", "processing"].includes(artifact.value.ingestion_status ?? "")
  && projectContext.can("artifact:upload"),
));
const canDeleteArtifact = computed(() => projectContext.can("artifact:delete"));
type ArtifactOperation = "delete" | "reparse";
const artifactOperation = ref<ArtifactOperation | null>(null);
const operationError = ref("");
const operationResult = useMessage("");
const operationBusy = computed(() => artifactOperation.value !== null);
const noteDraft = ref("");
const noteSaving = ref(false);
const noteError = useMessage("");
const noteSaved = useMessage("");

watch(
  () => artifact.value?.id,
  () => {
    noteDraft.value = artifact.value?.notes ?? "";
    noteError.value = "";
    noteSaved.value = "";
  },
  { immediate: true },
);

async function saveArtifactNotes(): Promise<void> {
  if (!artifact.value || noteSaving.value) return;
  noteSaving.value = true;
  noteError.value = "";
  noteSaved.value = "";
  try {
    const updated = await api.updateArtifactNotes(
      artifact.value.id,
      noteDraft.value.trim() || null,
    );
    noteDraft.value = updated.notes ?? "";
    queryClient.setQueryData(
      ["artifact-detail", { id: updated.id, projectId: currentProjectId.value }],
      updated,
    );
    queryClient.setQueriesData<Page<ArtifactSummary>>(
      { queryKey: ["catalog", "artifacts"] },
      (page) => {
        if (!page) return page;
        const items = page.items.map((item) => item.id === updated.id ? updated : item);
        return items.some((item, index) => item !== page.items[index])
          ? { ...page, items }
          : page;
      },
    );
    noteSaved.value = () => ui("noteSaved");
  } catch (error) {
    noteError.value = () => error instanceof Error ? error.message : ui("couldNotSaveNote");
  } finally {
    noteSaving.value = false;
  }
}

function operationErrorMessage(error: unknown): string {
  return error instanceof Error ? error.message : ui("operationFailed");
}

function applyAcceptedReparse(item: { status?: string | null; ingestion_status?: string | null }): void {
  if (!artifact.value) return;
  const ingestionStatus: ArtifactSummary["ingestion_status"] =
    item.status === "processing" || item.ingestion_status === "processing"
      ? "processing"
      : "pending";
  const updated: ArtifactSummary = {
    ...artifact.value,
    ingestion_status: ingestionStatus,
    latest_parse_at: null,
    source_frame_count: null,
    transition_state_frame_count: null,
    running_time_seconds: null,
    ingestion_error_code: null,
    ingestion_error_message: null,
  };
  queryClient.setQueryData(
    ["artifact-detail", { id: updated.id, projectId: currentProjectId.value }],
    updated,
  );
  queryClient.setQueriesData<Page<ArtifactSummary>>(
    { queryKey: ["catalog", "artifacts"] },
    (page) => {
      if (!page) return page;
      const items = page.items.map((item) => item.id === updated.id ? updated : item);
      return items.some((item, index) => item !== page.items[index]) ? { ...page, items } : page;
    },
  );
  clearArtifactDetails([updated.id]);
  queryClient.invalidateQueries({
    queryKey: ["artifact-detail-parse-revisions", { artifactId: updated.id, projectId: currentProjectId.value }],
  });
  queryClient.invalidateQueries({
    queryKey: ["catalog", "artifact-frames", { artifactId: updated.id, projectId: updated.project_id }],
  });
}

async function reparseArtifact(): Promise<void> {
  if (!artifact.value || !canReparseArtifact.value || operationBusy.value) return;
  const currentArtifact = artifact.value;
  const confirmed = window.confirm(
    ui("confirmReparse", currentArtifact.original_filename),
  );
  if (!confirmed) return;

  artifactOperation.value = "reparse";
  operationError.value = "";
  operationResult.value = "";
  try {
    const accepted = await api.reparseArtifact(currentArtifact.id);
    applyAcceptedReparse(accepted.item);
    operationResult.value = () => ui("queuedForReparsing", currentArtifact.original_filename);
  } catch (error) {
    operationError.value = operationErrorMessage(error);
  } finally {
    artifactOperation.value = null;
  }
}

async function deleteArtifact(): Promise<void> {
  if (!artifact.value || !canDeleteArtifact.value || operationBusy.value) return;
  const currentArtifact = artifact.value;
  const confirmed = window.confirm(
    ui("confirmDelete", currentArtifact.original_filename),
  );
  if (!confirmed) return;

  artifactOperation.value = "delete";
  operationError.value = "";
  operationResult.value = "";
  try {
    await api.deleteArtifact(currentArtifact.id);
    clearArtifactDetails([currentArtifact.id]);
    queryClient.removeQueries({ queryKey: ["artifact-detail", { id: currentArtifact.id }] });
    queryClient.removeQueries({ queryKey: ["catalog", "artifact-preview", { id: currentArtifact.id }] });
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["catalog", "artifacts"] }),
      queryClient.invalidateQueries({ queryKey: ["catalog", "totals"] }),
      queryClient.invalidateQueries({ queryKey: ["catalog", "artifact-frames"] }),
    ]);
    await router.push({ name: "artifacts", query: navigationQuery.value });
  } catch (error) {
    operationError.value = operationErrorMessage(error);
  } finally {
    artifactOperation.value = null;
  }
}

const ownerId = computed(() => artifact.value?.project_id);
const previewQuery = useArtifactPreview(
  ownerId, computed(() => artifact.value?.storage_status === "available" ? artifactId.value : null),
);
const effectiveMediaType = computed(
  () => previewQuery.data.value?.media_type ?? artifact.value?.media_type ?? "application/octet-stream",
);

const framesQuery = useArtifactFrames(ownerId, artifactId);
const selectedFrames = ref<string[]>([]);
watch(() => framesQuery.data.value?.items, () => { selectedFrames.value = []; });

function exportFile(dataset: "files" | "frames") {
  if (!artifact.value) return;
  downloadCalculationInfo({
    dataset, selection: "files", projectId: artifact.value.project_id, ids: [artifact.value.id],
  });
}

watch(
  () => [artifact.value?.id, artifact.value?.ingestion_status, artifact.value?.latest_parse_at] as const,
  ([id, status, completedAt], [previousId, previousStatus, previousCompletedAt]) => {
    if (id !== previousId) selectedFrameId.value = null;
    if (id === previousId && !["pending", "processing"].includes(status ?? "")
      && (completedAt !== previousCompletedAt || ["pending", "processing"].includes(previousStatus ?? ""))) {
      selectedFrameId.value = null;
      if (id) clearArtifactDetails([id]);
      void framesQuery.refetch();
      void parseRevisionsQuery.refetch();
    }
  },
);

const frameQuery = useFrameDetail(ownerId, selectedFrameId);

const detailError = computed(() => artifactQuery.error.value instanceof Error ? artifactQuery.error.value.message : "");
const previewError = computed(() => previewQuery.error.value instanceof Error ? previewQuery.error.value.message : "");
const framesError = computed(() => framesQuery.error.value instanceof Error ? framesQuery.error.value.message : "");
const diagnosticsError = computed(() => parseRevisionsQuery.error.value instanceof Error ? parseRevisionsQuery.error.value.message : "");
const frameError = computed(() => frameQuery.error.value instanceof Error ? frameQuery.error.value.message : "");
</script>

<template>
  <main class="entity-detail-page artifact-detail-page" aria-labelledby="artifact-detail-title">
    <header class="entity-detail-header">
      <div>
        <RouterLink class="entity-back-link" :to="{ name: 'artifacts', query: navigationQuery }">
          <ArrowLeft :size="15" aria-hidden="true" />{{ ui('rawFileCatalog') }}
        </RouterLink>
        <span class="eyebrow">{{ ui('immutableArtifact') }}</span>
        <h1 id="artifact-detail-title">{{ ui('fileDetails') }}</h1>
        <p>{{ artifact?.original_filename ?? ui('fileDetailIntro') }}</p>
      </div>
      <div v-if="artifact" class="artifact-detail-actions" :aria-label="ui('fileActions')">
        <button v-if="canDownloadArtifact" type="button" class="command-button is-quiet" @click="exportFile('files')">
          <Download :size="15" aria-hidden="true" />{{ ui("exportFileInfo") }}
        </button>
        <a
          v-if="canDownloadArtifact"
          class="command-button is-quiet"
          :href="artifactDownloadUrl(artifact.id, artifact.project_id)"
          :download="artifact.original_filename"
          :title="ui('downloadOriginalFile')"
          :aria-label="ui('downloadOriginalFile')"
        >
          <Download :size="15" aria-hidden="true" />{{ ui('downloadFile') }}
        </a>
        <button
          v-if="canReparseArtifact"
          class="command-button is-quiet"
          type="button"
          :disabled="operationBusy"
          :aria-label="ui('reparseFileLabel', artifact.original_filename)"
          @click="reparseArtifact"
        >
          <LoaderCircle v-if="artifactOperation === 'reparse'" class="is-spinning" :size="15" aria-hidden="true" />
          <RotateCcw v-else :size="15" aria-hidden="true" />
          {{ artifactOperation === "reparse" ? ui('submitting') : ui('reparseAction') }}
        </button>
        <button
          v-if="canDeleteArtifact"
          class="command-button command-button-danger"
          type="button"
          :disabled="operationBusy"
          :aria-label="ui('deleteFileLabel', artifact.original_filename)"
          @click="deleteArtifact"
        >
          <LoaderCircle v-if="artifactOperation === 'delete'" class="is-spinning" :size="15" aria-hidden="true" />
          <Trash2 v-else :size="15" aria-hidden="true" />
          {{ artifactOperation === "delete" ? ui('deleting') : ui('deleteFile') }}
        </button>
      </div>
    </header>

    <section v-if="artifactQuery.isLoading.value" class="entity-detail-loading"><div class="loading-block"></div><div class="loading-block is-wide"></div></section>
    <section v-else-if="detailError" class="entity-detail-state is-error" role="alert"><strong>{{ ui('couldNotReadFile') }}</strong><p>{{ detailError }}</p></section>
    <section v-else-if="!artifact" class="entity-detail-state"><strong>{{ ui('thisFileDoesNotExistOrIs') }}</strong></section>
    <template v-else>
      <p v-if="operationResult" class="upload-result artifact-detail-operation-message" role="status">{{ operationResult }}</p>
      <p v-if="operationError" class="inline-error artifact-detail-operation-message" role="alert">{{ operationError }}</p>
      <section class="artifact-detail-overview" :aria-label="ui('fileMetadata')">
        <div class="artifact-detail-identity">
          <div class="artifact-detail-file-mark" aria-hidden="true"><FileText :size="24" /></div>
          <div>
            <strong>{{ artifact.original_filename }}</strong>
            <span>{{ effectiveMediaType }} · {{ formatBytes(artifact.size_bytes) }}</span>
            <code :title="artifact.id">{{ artifact.id }}</code>
          </div>
        </div>
        <dl class="detail-list artifact-detail-facts">
          <div><dt>{{ ui('fileType') }}</dt><dd>{{ labelFor(artifact.artifact_kind) }}</dd></div>
          <div><dt>{{ ui('visibility') }}</dt><dd>{{ projectContext.currentProject.value?.is_public ? ui('public') : ui('projectOnly') }}</dd></div>
          <div><dt>{{ ui('storageStatus') }}</dt><dd><span class="status-dot" :class="statusTone(artifact.storage_status)">{{ labelFor(artifact.storage_status) }}</span></dd></div>
          <div><dt>{{ ui('parseStatus') }}</dt><dd><ArtifactIngestionStatus :status="artifact.ingestion_status" :error-message="artifact.ingestion_error_message" /></dd></div>
          <CalculationTimes :timing="latestParseRevision"
            :legacy-seconds="latestParseRevision?.running_time_seconds ?? artifact.running_time_seconds"
            :legacy-label="ui('totalRuntime')" />
          <div><dt>{{ ui('calculationFrames') }}</dt><dd>{{ artifact.source_frame_count ?? "—" }}</dd></div>
          <div><dt>{{ ui('transitionStateFrames') }}</dt><dd>{{ artifact.transition_state_frame_count ?? "—" }}</dd></div>
          <div><dt>SHA-256</dt><dd><code :title="artifact.content_sha256">{{ shortId(artifact.content_sha256) }}</code></dd></div>
          <div v-if="latestParseRevision?.shared_result_id"><dt>{{ ui('sharedParseResults') }}</dt><dd><code :title="latestParseRevision.shared_result_id">{{ shortId(latestParseRevision.shared_result_id) }}</code></dd></div>
          <div><dt>{{ ui('projectId') }}</dt><dd><code>{{ artifact.project_id }}</code></dd></div>
          <div><dt>{{ ui('lastParsed') }}</dt><dd>{{ artifact.latest_parse_at ? new Date(artifact.latest_parse_at).toLocaleString(currentLocale()) : "—" }}</dd></div>
        </dl>
      </section>

      <section v-if="protocols.length" class="artifact-detail-section" aria-labelledby="file-protocols-title">
        <header class="artifact-detail-section-header">
          <h2 id="file-protocols-title">{{ ui("fileProtocols") }}</h2>
        </header>
        <div class="file-protocols">
          <article v-for="protocol in protocols" :key="protocol.segment_index">
            <h3>{{ ui("segment", protocol.segment_index + 1) }} · {{ formatProtocolLevel(protocol.protocol_level) }}</h3>
            <dl class="detail-list">
              <div><dt>{{ ui("protocolSoftware") }}</dt><dd>{{ protocol.qm_software }} {{ protocol.qm_software_version }}</dd></div>
              <div v-if="protocol.task_requests.length"><dt>{{ ui("protocolTasks") }}</dt><dd>{{ protocol.task_requests.join(" · ") }}</dd></div>
              <div v-if="protocol.reference_method"><dt>{{ ui("protocolReference") }}</dt><dd>{{ protocol.reference_method }}</dd></div>
              <div v-if="protocol.auxiliary_basis_set"><dt>{{ ui("protocolAuxiliaryBasis") }}</dt><dd>{{ protocol.auxiliary_basis_set }}</dd></div>
              <div v-if="protocol.dispersion_model"><dt>{{ ui("protocolDispersion") }}</dt><dd>{{ protocol.dispersion_model }}</dd></div>
              <div v-if="protocol.solvation_model || protocol.solvent"><dt>{{ ui("protocolSolvation") }}</dt>
                <dd>{{ [protocol.solvation_model, protocol.solvent].filter(Boolean).join(" · ") }}</dd>
              </div>
            </dl>
          </article>
        </div>
      </section>

      <ArtifactParseDiagnostics
        v-if="artifact.artifact_kind === 'calculation_output'"
        :artifact="artifact"
        :revision="latestParseRevision"
        :frames="framesQuery.data.value?.items ?? []"
        :loading="parseRevisionsQuery.isFetching.value"
        :frames-loading="framesQuery.isFetching.value"
        :frames-error="framesError"
        :error="diagnosticsError"
        @open-frame="selectedFrameId = $event"
        @retry="parseRevisionsQuery.refetch(); framesQuery.refetch()"
      />

      <section class="artifact-detail-section artifact-notes-section" aria-labelledby="artifact-notes-title">
        <header class="artifact-detail-section-header">
          <div><span class="eyebrow">{{ ui('userMetadata') }}</span><h2 id="artifact-notes-title">{{ ui('fileNotes') }}</h2></div>
          <span>{{ ui('leavesTheOriginalFileUnchanged') }}</span>
        </header>
        <p class="artifact-notes-help">{{ ui('fileNotesHint') }}</p>
        <textarea
          v-model="noteDraft"
          class="artifact-notes-input"
          maxlength="16384"
          rows="4"
          :placeholder="ui('enterANoteOrLeaveBlankTo')"
          :aria-label="ui('fileNotes')"
          :readonly="!canManageNotes"
        ></textarea>
        <div class="artifact-notes-actions">
          <button v-if="canManageNotes" class="command-button" type="button" :disabled="noteSaving" @click="saveArtifactNotes">
            <LoaderCircle v-if="noteSaving" class="is-spinning" :size="15" aria-hidden="true" />
            <Save v-else :size="15" aria-hidden="true" />
            {{ ui('saveNote') }}
          </button>
          <span v-else class="artifact-notes-permission">{{ ui('fileNotesPermissions') }}</span>
          <span v-if="noteSaved" class="upload-result" role="status">{{ noteSaved }}</span>
          <span v-if="noteError" class="inline-error" role="alert">{{ noteError }}</span>
        </div>
      </section>

      <section v-if="fileComments.length" class="artifact-detail-section parsed-comments-section" aria-labelledby="artifact-comments-title">
        <header class="artifact-detail-section-header">
          <div><span class="eyebrow">{{ ui('commentsSection') }}</span><h2 id="artifact-comments-title">{{ ui('fileComments') }}</h2></div>
          <span>{{ ui('entriesRevision', fileComments.length, latestParseRevision?.revision_number) }}</span>
        </header>
        <ol class="parsed-comments-list">
          <li v-for="(comment, index) in fileComments" :key="index" class="parsed-comment">
            <div class="parsed-comment-meta">
              <span class="role-pill">{{ comment.kind }}</span>
              <span v-if="comment.source_format">{{ comment.source_format }}</span>
              <span v-if="comment.source_line !== null">{{ ui('lineNumber', comment.source_line + 1) }}</span>
            </div>
            <p>{{ comment.text }}</p>
            <code v-if="comment.raw && comment.raw !== comment.text">{{ comment.raw }}</code>
          </li>
        </ol>
      </section>

      <section v-if="artifact.ingestion_status === 'filtered'" class="artifact-detail-section" :aria-label="ui('parseResults')">
        <div class="artifact-detail-empty">{{ ui('noFramesParsed') }}</div>
      </section>


      <section class="artifact-detail-section" aria-labelledby="artifact-content-title">
        <header class="artifact-detail-section-header">
          <div><span class="eyebrow">{{ ui('contentSection') }}</span><h2 id="artifact-content-title">{{ ui('fileContents') }}</h2></div>
          <span v-if="previewQuery.data.value">{{ ui('showing', formatBytes(previewQuery.data.value.preview_bytes)) }}</span>
        </header>
        <div v-if="artifact.storage_status !== 'available'" class="artifact-detail-empty">{{ ui('fileContentUnavailable') }}</div>
        <div v-else-if="previewQuery.isLoading.value" class="entity-detail-loading"><div class="loading-block is-wide"></div></div>
        <div v-else-if="previewError" class="artifact-detail-empty is-error" role="alert">{{ previewError }}</div>
        <template v-else-if="previewQuery.data.value">
          <p v-if="previewQuery.data.value.truncated" class="preview-truncated">{{ ui('previewTruncated', formatBytes(previewQuery.data.value.preview_bytes)) }}</p>
          <pre class="artifact-preview-text artifact-detail-preview"><code>{{ previewQuery.data.value.preview_text }}</code></pre>
        </template>
      </section>

      <section class="artifact-detail-section" aria-labelledby="artifact-frames-title">
        <header class="artifact-detail-section-header">
          <div><span class="eyebrow">CalculationFrame</span><h2 id="artifact-frames-title">{{ ui('relatedCalculationFrames') }}</h2></div>
          <div v-if="canDownloadArtifact && framesQuery.data.value?.page.total" class="artifact-bulk-actions">
            <button v-if="selectedFrames.length" class="command-button" type="button"
              @click="downloadCalculationInfo({ dataset: 'frames', selection: 'frames', ids: selectedFrames, projectId: artifact.project_id })">
              {{ ui("exportSelectedFrames", selectedFrames.length) }}
            </button>
            <button class="command-button command-button-muted" type="button" @click="exportFile('frames')">
              <Download :size="15" aria-hidden="true" />{{ ui("exportAllFileFrames") }}
            </button>
          </div>
          <span>{{ ui('frames', framesQuery.data.value?.page.total ?? "—") }}</span>
        </header>
        <div class="artifact-frames-content">
          <section class="artifact-frame-list-pane">
            <header>
              <div><span class="eyebrow">CalculationFrame</span><strong>{{ ui('allCalculationFramesInThisFile') }}</strong></div>
              <span>{{ ui('frames', framesQuery.data.value?.items.length ?? 0) }}</span>
            </header>
            <div class="artifact-frame-list-scroll">
              <CalculationFrameList v-model:selected="selectedFrames" :selectable="canDownloadArtifact" :project-id="artifact.project_id" :frames="framesQuery.data.value?.items ?? []" :loading="framesQuery.isLoading.value" :error="framesError" @open="selectedFrameId = $event" />
            </div>
          </section>
          <ChemDoodleFrameMovie3D
            :frames="framesQuery.data.value?.items ?? []"
            :project-id="artifact.project_id"
            :title="ui('optimizationAnimation')"
            :canvas-label="ui('sourceFileOptimizationAnimation')"
          />
        </div>
      </section>
    </template>

    <FrameDrawer
      :open="selectedFrameId !== null"
      :loading="frameQuery.isLoading.value"
      :error="frameError"
      :frame="frameQuery.data.value ?? null"
      :project-id="artifact?.project_id ?? currentProjectId ?? undefined"
      @close="selectedFrameId = null"
    />
  </main>
</template>
