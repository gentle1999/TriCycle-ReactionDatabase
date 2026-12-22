<script setup lang="ts">
import { ArrowUpRight, ChevronDown, ChevronRight, Download, Eye, Globe2, LoaderCircle, LockKeyhole, RotateCcw, Trash2 } from "@lucide/vue";
import { computed, shallowRef, watch } from "vue";
import { RouterLink, useRoute } from "vue-router";

import { artifactDownloadUrl } from "@/api";
import type { ArtifactSort } from "@/artifactQuery";
import ArtifactIngestionStatus from "@/components/ArtifactIngestionStatus.vue";
import ArtifactPreviewDrawer from "@/components/ArtifactPreviewDrawer.vue";
import { useArtifactPreview } from "@/composables/useEntityQueries";
import { useProjectContext } from "@/composables/useProjectContext";
import { useSession } from "@/composables/useSession";
import { formatBytes, formatDurationSeconds, labelFor, shortId, statusTone } from "@/format";
import { ui, currentLocale, useMessage } from "@/i18n";
import { useArtifactActions, type ArtifactOperation } from "@/composables/useArtifactActions";
import { withoutAccessState } from "@/routeAccessState";
import type { ArtifactSummary } from "@/types";
import ArtifactBulkActions from "./ArtifactBulkActions.vue";
import ArtifactFramesPanel from "./ArtifactFramesPanel.vue";
import ArtifactTableHeader from "./ArtifactTableHeader.vue";

const props = defineProps<{
  artifacts: ArtifactSummary[];
  loading: boolean;
  sort: ArtifactSort;
}>();
const emit = defineEmits<{
  deleted: [];
  updateSort: [sort: ArtifactSort];
}>();

const route = useRoute();
const { projectAccess, isAuthenticated } = useSession();
const columnCount = computed(() => isAuthenticated.value ? 12 : 11);
const { catalogScope, projectNames } = useProjectContext();
const { canDownload, canDelete, canReparse, operationOwners, runSingle } = useArtifactActions();
const expandedArtifactId = shallowRef<string | null>(null);
const preview = shallowRef<ArtifactSummary | null>(null);
const previewQuery = useArtifactPreview(computed(() => preview.value?.project_id), computed(() => preview.value?.id));

function ownerQuery(projectId: string) {
  const query = withoutAccessState(route.query);
  if (catalogScope.value) query.project_id = projectId;
  return query;
}

function toggleFrames(id: string) {
  expandedArtifactId.value = expandedArtifactId.value === id ? null : id;
}

const selectedArtifactIds = shallowRef(new Set<string>());
const singleAction = shallowRef<{ id: string; operation: ArtifactOperation } | null>(null);
const batchBusy = shallowRef(false);
const operationBusy = computed(() => batchBusy.value || singleAction.value !== null);
const operationError = useMessage("");
const operationResult = useMessage("");

function canSelectArtifact(artifact: ArtifactSummary) {
  return canDownload(artifact) || canDelete(artifact) || canReparse(artifact);
}

const selectableArtifacts = computed(() => props.artifacts.filter(canSelectArtifact));
const selectedArtifacts = computed(() => selectableArtifacts.value.filter(item => selectedArtifactIds.value.has(item.id)));
const someSelectableSelected = computed(() => selectedArtifacts.value.length > 0);
const allSelectableSelected = computed(() =>
  someSelectableSelected.value && selectedArtifacts.value.length === selectableArtifacts.value.length,
);

function toggleAllCurrentPage(event: Event) {
  const checked = (event.currentTarget as HTMLInputElement).checked;
  selectedArtifactIds.value = new Set(checked ? selectableArtifacts.value.map(item => item.id) : []);
}

function onBatchBusy(busy: boolean) {
  batchBusy.value = busy;
  if (busy) {
    operationError.value = "";
    operationResult.value = "";
  }
}

function onCompleted(operation: ArtifactOperation, ids: string[]) {
  const completed = new Set(ids);
  selectedArtifactIds.value = new Set([...selectedArtifactIds.value].filter(id => !completed.has(id)));
  if (operation === "delete") {
    if (preview.value && completed.has(preview.value.id)) preview.value = null;
    if (expandedArtifactId.value && completed.has(expandedArtifactId.value)) expandedArtifactId.value = null;
    emit("deleted");
  }
}

async function operate(artifact: ArtifactSummary, operation: ArtifactOperation) {
  if (operationBusy.value || (operation === "delete" ? !canDelete(artifact) : !canReparse(artifact))) return;
  const prompt = operation === "delete" ? "confirmDeleteFile" : "confirmReparseFile";
  if (!window.confirm(ui(prompt, artifact.original_filename, operationOwners([artifact])))) return;

  singleAction.value = { id: artifact.id, operation };
  operationError.value = "";
  operationResult.value = "";
  try {
    await runSingle(artifact, operation);
    onCompleted(operation, [artifact.id]);
    operationResult.value = () => ui(operation === "delete" ? "deleted" : "queuedForReparsing", artifact.original_filename);
  } catch (error) {
    operationError.value = () => error instanceof Error ? error.message : ui("operationFailed");
  } finally {
    singleAction.value = null;
  }
}

watch(
  () => props.artifacts.map(artifact => artifact.id).join(","),
  () => {
    selectedArtifactIds.value = new Set();
    if (!props.artifacts.some(item => item.id === expandedArtifactId.value)) expandedArtifactId.value = null;
    if (!props.artifacts.some(item => item.id === preview.value?.id)) preview.value = null;
  },
);
</script>

<template>
  <ArtifactBulkActions :selected="selectedArtifacts" :disabled="singleAction !== null"
    @busy="onBatchBusy" @clear="selectedArtifactIds = new Set()" @completed="onCompleted" />
  <p v-if="operationResult" class="upload-result" role="status">{{ operationResult }}</p>
  <p v-if="operationError" class="inline-error" role="alert">{{ operationError }}</p>

  <div class="data-table-wrap">
    <table class="data-table artifacts-table">
      <thead>
        <tr>
          <th v-if="isAuthenticated" class="selection-header">
            <input
              type="checkbox"
              :checked="allSelectableSelected"
              :indeterminate="someSelectableSelected && !allSelectableSelected"
              :disabled="!selectableArtifacts.length || operationBusy"
              :aria-label="ui('selectEligibleFilesOnThisPage')"
              @change="toggleAllCurrentPage"
            >
          </th>
          <ArtifactTableHeader :sort="sort" field="original_filename" :label="ui('file')" :title="ui('filename')" @sort="emit('updateSort', $event)" />
          <ArtifactTableHeader :sort="sort" field="artifact_kind" :label="ui('type')" :title="ui('fileType')" @sort="emit('updateSort', $event)" />
          <th>{{ ui('visibility') }}</th>
          <ArtifactTableHeader :sort="sort" field="size_bytes" :label="ui('size')" :title="ui('fileSize')" @sort="emit('updateSort', $event)" />
          <ArtifactTableHeader :sort="sort" field="running_time_seconds" :label="ui('totalRuntime')" @sort="emit('updateSort', $event)" />
          <ArtifactTableHeader :sort="sort" field="storage_status" :label="ui('storageStatus')" @sort="emit('updateSort', $event)" />
          <th>{{ ui('parseStatus') }}</th>
          <th>SHA-256</th>
          <ArtifactTableHeader :sort="sort" field="created_at" :label="ui('created')" @sort="emit('updateSort', $event)" />
          <ArtifactTableHeader :sort="sort" field="latest_parse_at" :label="ui('lastParsed')" @sort="emit('updateSort', $event)" />
          <th><span class="sr-only">{{ ui('fileActions') }}</span></th>
        </tr>
      </thead>
      <tbody>
        <tr v-if="loading && !artifacts.length">
          <td :colspan="columnCount"><div class="table-loading">{{ ui('loadingFiles') }}</div></td>
        </tr>
        <tr v-else-if="!artifacts.length">
          <td :colspan="columnCount"><div class="compact-empty">{{ ui('noMatchingFiles') }}</div></td>
        </tr>
        <template v-for="artifact in artifacts" v-else :key="artifact.id">
          <tr class="artifact-row" :class="{ 'is-expanded': artifact.id === expandedArtifactId }" @click="toggleFrames(artifact.id)">
            <td v-if="isAuthenticated" class="selection-cell">
              <input
                type="checkbox"
                class="artifact-select-checkbox"
                v-model="selectedArtifactIds"
                :value="artifact.id"
                :disabled="!canSelectArtifact(artifact) || operationBusy"
                :title="canSelectArtifact(artifact) ? ui('selectFile') : ui('noActionsAvailableForThisAccount')"
                :aria-label="ui('selectFileLabel', artifact.original_filename)"
                @click.stop
              >
            </td>
            <td>
              <button class="artifact-name-button" type="button" :aria-expanded="artifact.id === expandedArtifactId" @click.stop="toggleFrames(artifact.id)">
                <ChevronDown :size="16" :class="{ 'is-rotated': artifact.id === expandedArtifactId }" aria-hidden="true" />
                <span>
                <strong>{{ artifact.original_filename }}</strong>
                <span>{{ artifact.media_type }}</span>
                <span v-if="artifact.notes" class="artifact-note-preview" :title="artifact.notes">{{ ui('note', artifact.notes) }}</span>
                </span>
              </button>
              <div v-if="artifact.sources?.length" class="source-links artifact-source-links">
                <RouterLink v-for="source in artifact.sources" :key="source.id"
                  :to="{ name: 'artifact-detail', params: { artifactId: source.id }, query: ownerQuery(source.project_id) }"
                  :title="source.label" :aria-current="source.id === artifact.id ? 'true' : undefined" @click.stop @keydown.stop>
                  {{ projectNames.get(source.project_id) ?? source.project_id }}
                </RouterLink>
              </div>
            </td>
            <td>{{ labelFor(artifact.artifact_kind) }}</td>
            <td>
              <span class="visibility-label">
                <Globe2 v-if="projectAccess(artifact.project_id)?.is_public" :size="14" aria-hidden="true" />
                <LockKeyhole v-else :size="14" aria-hidden="true" />
                {{ projectAccess(artifact.project_id)?.is_public ? ui('public') : ui('projectOnly') }}
              </span>
            </td>
            <td class="number-cell">{{ formatBytes(artifact.size_bytes) }}</td>
            <td class="number-cell">{{ formatDurationSeconds(artifact.running_time_seconds) }}</td>
            <td><span class="status-dot" :class="statusTone(artifact.storage_status)">{{ labelFor(artifact.storage_status) }}</span></td>
            <td>
              <RouterLink
                v-if="['failed', 'partial'].includes(artifact.ingestion_status ?? '')"
                class="artifact-diagnostic-status"
                :class="{ 'is-failed': artifact.ingestion_status === 'failed' }"
                :title="artifact.ingestion_error_message ? ui('viewParseDiagnosticsFor', artifact.ingestion_error_message) : ui('viewParseDiagnostics')"
                :to="{ name: 'artifact-detail', params: { artifactId: artifact.id }, query: ownerQuery(artifact.project_id) }"
                :aria-label="ui('viewParseDetailsFor', artifact.original_filename)"
                @click.stop
              >
                <ArtifactIngestionStatus :status="artifact.ingestion_status" />
                <ChevronRight :size="12" aria-hidden="true" />
              </RouterLink>
              <ArtifactIngestionStatus v-else :status="artifact.ingestion_status" :error-message="artifact.ingestion_error_message" />
            </td>
            <td><code :title="artifact.content_sha256">{{ shortId(artifact.content_sha256) }}</code></td>
            <td>{{ artifact.created_at ? new Date(artifact.created_at).toLocaleString(currentLocale()) : "—" }}</td>
            <td>{{ artifact.latest_parse_at ? new Date(artifact.latest_parse_at).toLocaleString(currentLocale()) : "—" }}</td>
            <td>
              <div class="table-actions">
                <RouterLink
                  class="table-action"
                  :to="{ name: 'artifact-detail', params: { artifactId: artifact.id }, query: ownerQuery(artifact.project_id) }"
                  :title="ui('openFileOnASeparatePage')"
                  :aria-label="ui('openFileOnASeparatePageLabel', artifact.original_filename)"
                  @click.stop
                >
                  <ArrowUpRight :size="15" aria-hidden="true" />
                </RouterLink>
                <button class="table-action" type="button" :title="ui('previewFile')" :aria-label="ui('previewFile')" :disabled="artifact.storage_status !== 'available'" @click.stop="preview = artifact">
                  <Eye :size="15" aria-hidden="true" />
                </button>
                <a v-if="canDownload(artifact)" class="table-action" :href="artifactDownloadUrl(artifact.id, artifact.project_id)" :download="artifact.original_filename" :title="ui('downloadFile')" :aria-label="ui('downloadFile')" @click.stop>
                  <Download :size="15" aria-hidden="true" />
                </a>
                <button
                  v-if="canReparse(artifact)"
                  class="table-action"
                  :class="{ 'is-spinning': singleAction?.id === artifact.id && singleAction.operation === 'reparse' }"
                  type="button"
                  :title="ui('reparseFile')"
                  :aria-label="ui('reparseFileLabel', artifact.original_filename)"
                  :disabled="operationBusy"
                  @click.stop="operate(artifact, 'reparse')"
                >
                  <LoaderCircle v-if="singleAction?.id === artifact.id && singleAction.operation === 'reparse'" :size="15" aria-hidden="true" />
                  <RotateCcw v-else :size="15" aria-hidden="true" />
                </button>
                <button
                  v-if="canDelete(artifact)"
                  class="table-action is-danger"
                  :class="{ 'is-spinning': singleAction?.id === artifact.id && singleAction.operation === 'delete' }"
                  type="button"
                  :title="ui('deleteFile')"
                  :aria-label="ui('deleteFileLabel', artifact.original_filename)"
                  :disabled="operationBusy"
                  @click.stop="operate(artifact, 'delete')"
                >
                  <LoaderCircle v-if="singleAction?.id === artifact.id && singleAction.operation === 'delete'" :size="15" aria-hidden="true" />
                  <Trash2 v-else :size="15" aria-hidden="true" />
                </button>
              </div>
            </td>
          </tr>
          <tr v-if="artifact.id === expandedArtifactId" class="artifact-frames-row">
            <td :colspan="columnCount">
              <ArtifactFramesPanel :artifact-id="artifact.id" :project-id="artifact.project_id" />
            </td>
          </tr>
        </template>
      </tbody>
    </table>
  </div>
  <ArtifactPreviewDrawer :open="preview !== null" :loading="previewQuery.isLoading.value"
    :error="previewQuery.error.value?.message ?? ''" :preview="previewQuery.data.value ?? null"
    :project-id="preview?.project_id" @close="preview = null" />
</template>

<style scoped>
.artifact-diagnostic-status {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 7px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: var(--amber-soft);
  color: var(--amber);
  text-decoration: none;
  white-space: nowrap;
  transition: border-color 120ms ease, background-color 120ms ease;
}
.artifact-diagnostic-status.is-failed {
  background: var(--red-soft);
  color: var(--danger);
}
.artifact-diagnostic-status:hover { border-color: currentColor; }
.artifact-diagnostic-status:focus-visible {
  outline: 2px solid currentColor;
  outline-offset: 3px;
}
.artifact-diagnostic-status > svg { flex: 0 0 auto; opacity: .65; }
.artifact-diagnostic-status:hover > svg,
.artifact-diagnostic-status:focus-visible > svg { opacity: 1; }
</style>
