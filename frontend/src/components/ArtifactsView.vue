<script setup lang="ts">
import { ui, currentLocale, useMessage } from "@/i18n";
import { ArrowDown, ArrowDownUp, ArrowUp, ArrowUpRight, ChevronDown, ChevronRight, CircleHelp, Download, Eye, Globe2, ListFilter, LoaderCircle, LockKeyhole, RotateCcw, Search, Trash2, UploadCloud, X } from "@lucide/vue";
import { computed, ref, watch } from "vue";
import { RouterLink, useRoute } from "vue-router";

import { api, artifactDownloadUrl, downloadCalculationInfo } from "@/api";
import { useSession } from "@/composables/useSession";
import type { ArtifactBatchDownloadProgress } from "@/api";
import { emptyArtifactFilters, type ArtifactFilterValues, type ArtifactSort, type ArtifactSortBy } from "@/artifactQuery";
import { formatBytes, formatDurationSeconds, labelFor, shortId, statusTone } from "@/format";
import { CATALOG_PAGE_SIZE_MAX } from "@/pagination";
import { queryClient } from "@/queryClient";
import { withoutAccessState } from "@/routeAccessState";
import type { ArtifactSummary, CalculationFrameSummary, Page, PageInfo, UploadBatchItem } from "@/types";
import ArtifactIngestionStatus from "./ArtifactIngestionStatus.vue";
import CalculationFrameList from "./CalculationFrameList.vue";
import ArtifactAdvancedQueryModal from "./ArtifactAdvancedQueryModal.vue";
import ChemDoodleFrameMovie3D from "./ChemDoodleFrameMovie3D.vue";
import PaginationControls from "./PaginationControls.vue";
import QueryValidationIndicator from "./QueryValidationIndicator.vue";

const props = defineProps<{
  artifacts: ArtifactSummary[];
  queryFilters: ArtifactFilterValues;
  filterText: string;
  loading: boolean;
  querying: boolean;
  selectedProjectId: string | null;
  projectNames?: Map<string, string>;
  expandedArtifactId: string | null;
  expandedFrames: CalculationFrameSummary[];
  framesLoading: boolean;
  framesError: string;
  total: number;
  page: PageInfo;
  pageSize: number;
  sort: ArtifactSort;
}>();

const route = useRoute();
const { projects, projectAccess, isAuthenticated } = useSession();
const navigationQuery = computed(() => withoutAccessState(route.query));
function ownerQuery(projectId: string) {
  return props.projectNames ? { ...navigationQuery.value, project_id: projectId } : navigationQuery.value;
}

const emit = defineEmits<{
  preview: [id: string];
  deleted: [ids: string[]];
  reparsed: [ids: string[]];
  toggleFrames: [id: string];
  openFrame: [id: string];
  previousPage: [];
  nextPage: [];
  jumpPage: [offset: number];
  pageSizeChange: [pageSize: number];
  applyFilters: [filters: ArtifactFilterValues];
  updateSort: [sort: ArtifactSort];
}>();

const filterText = ref(props.filterText);
const advancedQueryOpen = ref(false);
type QueryValidationStatus = "idle" | "valid" | "invalid";
const quickValidation = computed<{ status: QueryValidationStatus; message: string }>(() => {
  const value = filterText.value.trim();
  if (!value) return { status: "idle", message: "" };
  if (/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value)) {
    return { status: "valid", message: ui("validFileId") };
  }
  if (/^[0-9a-f]{64}$/i.test(value)) return { status: "valid", message: ui("validSha") };
  if (/^[0-9a-f-]{20,}$/i.test(value) && value.includes("-")) {
    return { status: "invalid", message: ui("theFileIdMustBeAUuid") };
  }
  if (/^[0-9a-f]{32,}$/i.test(value)) {
    return { status: "invalid", message: ui("shaMustContainHexadecimalDigits") };
  }
  return { status: "idle", message: ui("textMatchesPartOfTheFilename") };
});
const advancedConditionCount = computed(() => Object.values(props.queryFilters).filter(Boolean).length);
type ArtifactOperation = "delete" | "reparse";
const selectedArtifactIds = ref<Set<string>>(new Set());
const operationArtifactId = ref<string | null>(null);
const operationKind = ref<ArtifactOperation | null>(null);
const batchOperation = ref<ArtifactOperation | null>(null);
const batchDownloadBusy = ref(false);
const batchDownloadProgress = ref<ArtifactBatchDownloadProgress | null>(null);
const batchProgress = ref({ completed: 0, total: 0 });
const operationError = useMessage("");
const operationResult = useMessage("");

const uploadProjects = computed(() =>
  projects.value.filter((project) => project.permissions.includes("artifact:upload")),
);
const canUpload = computed(() => Boolean(
  uploadProjects.value.some(project => props.projectNames?.has(project.project_id) || project.project_id === props.selectedProjectId),
));
const deletableProjectIds = computed(() => new Set(
  projects.value
    .filter((project) => project.permissions.includes("artifact:delete"))
    .map((project) => project.project_id),
));
const reparseableProjectIds = computed(() => new Set(
  projects.value
    .filter((project) => project.permissions.includes("artifact:upload"))
    .map((project) => project.project_id),
));
const downloadableProjectIds = computed(() => new Set(
  projects.value
    .filter((project) => project.permissions.includes("artifact:download"))
    .map((project) => project.project_id),
));

const operationBusy = computed(() =>
  operationArtifactId.value !== null || batchOperation.value !== null || batchDownloadBusy.value,
);

function canReparseArtifact(artifact: ArtifactSummary): boolean {
  return artifact.artifact_kind === "calculation_output"
    && artifact.storage_status === "available"
    && !["pending", "processing"].includes(artifact.ingestion_status ?? "")
    && reparseableProjectIds.value.has(artifact.project_id);
}

function canSelectArtifact(artifact: ArtifactSummary): boolean {
  return canDownloadArtifact(artifact) || canDeleteArtifact(artifact) || canReparseArtifact(artifact);
}

function applyAcceptedReparse(artifactId: string, item: UploadBatchItem): void {
  const ingestionStatus: "pending" | "processing" =
    item.status === "processing" || item.ingestion_status === "processing"
      ? "processing"
      : "pending";
  queryClient.setQueriesData<Page<ArtifactSummary>>(
    { queryKey: ["catalog", "artifacts"] },
    (page) => {
      if (!page) return page;
      let changed = false;
      const items = page.items.map((artifact) => {
        if (artifact.id !== artifactId) return artifact;
        changed = true;
        return {
          ...artifact,
          ingestion_status: ingestionStatus,
          source_frame_count: null,
          transition_state_frame_count: null,
          running_time_seconds: null,
          ingestion_error_code: null,
          ingestion_error_message: null,
        };
      });
      return changed ? { ...page, items } : page;
    },
  );
}

const selectableArtifacts = computed(() => props.artifacts.filter(canSelectArtifact));
const selectedArtifacts = computed(() => props.artifacts.filter((artifact) => selectedArtifactIds.value.has(artifact.id)));
const selectedDownloadableArtifacts = computed(() => selectedArtifacts.value.filter(canDownloadArtifact));
function exportSelected(dataset: "files" | "frames") {
  downloadCalculationInfo({
    dataset, selection: "files", ids: selectedDownloadableArtifacts.value.map(file => file.id),
    projectId: props.projectNames ? undefined : props.selectedProjectId ?? undefined,
  });
}

const selectedDeletableArtifacts = computed(() => selectedArtifacts.value.filter(canDeleteArtifact));
const selectedReparseableArtifacts = computed(() => selectedArtifacts.value.filter(canReparseArtifact));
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
const allSelectableSelected = computed(() =>
  selectableArtifacts.value.length > 0
  && selectableArtifacts.value.every((artifact) => selectedArtifactIds.value.has(artifact.id)),
);
const someSelectableSelected = computed(() =>
  selectableArtifacts.value.some((artifact) => selectedArtifactIds.value.has(artifact.id)),
);

function clearSelection(): void {
  selectedArtifactIds.value = new Set();
}

function toggleArtifactSelection(artifact: ArtifactSummary): void {
  if (operationBusy.value || !canSelectArtifact(artifact)) return;
  const next = new Set(selectedArtifactIds.value);
  if (next.has(artifact.id)) next.delete(artifact.id);
  else next.add(artifact.id);
  selectedArtifactIds.value = next;
}

function toggleAllCurrentPage(event: Event): void {
  if (operationBusy.value) return;
  const checked = (event.currentTarget as HTMLInputElement).checked;
  const next = new Set(selectedArtifactIds.value);
  if (checked) selectableArtifacts.value.forEach((artifact) => next.add(artifact.id));
  else selectableArtifacts.value.forEach((artifact) => next.delete(artifact.id));
  selectedArtifactIds.value = next;
}

function applyFilters(): void {
  if (quickValidation.value.status === "invalid") return;
  const filters = emptyArtifactFilters();
  const value = filterText.value.trim();
  if (/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value)) {
    filters.artifactId = value;
  } else if (/^[0-9a-f]{64}$/i.test(value)) {
    filters.contentSha256 = value;
  } else if (value) {
    filters.originalFilenameContains = value;
  }
  emit("applyFilters", filters);
}

function clearFilters(): void {
  filterText.value = "";
  advancedQueryOpen.value = false;
  emit("applyFilters", emptyArtifactFilters());
}

function applyAdvancedFilters(filters: ArtifactFilterValues): void {
  advancedQueryOpen.value = false;
  filterText.value = filters.artifactId ?? filters.contentSha256 ?? filters.originalFilenameContains ?? "";
  emit("applyFilters", filters);
}

function updateSortBy(event: Event): void {
  const sortBy = (event.currentTarget as HTMLButtonElement).dataset.sortBy as ArtifactSortBy;
  const sortDirection = props.sort.sortBy === sortBy
    ? props.sort.sortDirection === "asc" ? "desc" : "asc"
    : "asc";
  emit("updateSort", { sortBy, sortDirection });
}

function sortAriaValue(sortBy: ArtifactSortBy): "ascending" | "descending" | undefined {
  if (props.sort.sortBy !== sortBy) return undefined;
  return props.sort.sortDirection === "asc" ? "ascending" : "descending";
}

function sortButtonLabel(sortBy: ArtifactSortBy, label: string): string {
  if (props.sort.sortBy !== sortBy) return ui("sortBy", label);
  return ui("currentlyClickToReverse", label, props.sort.sortDirection === "asc" ? ui("ascending") : ui("descending"));
}

function canDeleteArtifact(artifact: ArtifactSummary): boolean {
  return deletableProjectIds.value.has(artifact.project_id);
}

function canDownloadArtifact(artifact: ArtifactSummary): boolean {
  return artifact.storage_status === "available"
    && downloadableProjectIds.value.has(artifact.project_id);
}

function operationErrorMessage(error: unknown): string {
  return error instanceof Error ? error.message : ui("operationFailed");
}

function operationOwners(items: ArtifactSummary[]): string {
  if (!props.projectNames) return "";
  const counts = new Map<string, number>();
  for (const { project_id } of items) counts.set(project_id, (counts.get(project_id) ?? 0) + 1);
  const labels = [...counts].map(([id, count]) => ui("itemWithDetails", props.projectNames?.get(id) ?? id, count));
  return ui("affectedProjects", labels.join(currentLocale() === "zh-CN" ? "、" : ", "));
}

async function removeArtifact(artifact: ArtifactSummary): Promise<void> {
  if (!canDeleteArtifact(artifact) || operationBusy.value) return;
  const confirmed = window.confirm(
    ui("confirmDeleteFile", artifact.original_filename, operationOwners([artifact])),
  );
  if (!confirmed) return;

  operationArtifactId.value = artifact.id;
  operationKind.value = "delete";
  operationError.value = "";
  operationResult.value = "";
  try {
    await api.deleteArtifact(artifact.id);
    selectedArtifactIds.value = new Set(
      [...selectedArtifactIds.value].filter((id) => id !== artifact.id),
    );
    operationResult.value = () => ui("deleted", artifact.original_filename);
    emit("deleted", [artifact.id]);
  } catch (error) {
    operationError.value = operationErrorMessage(error);
  } finally {
    operationArtifactId.value = null;
    operationKind.value = null;
  }
}

async function reparseArtifact(artifact: ArtifactSummary): Promise<void> {
  if (!canReparseArtifact(artifact) || operationBusy.value) return;
  const confirmed = window.confirm(
    ui("confirmReparseFile", artifact.original_filename, operationOwners([artifact])),
  );
  if (!confirmed) return;

  operationArtifactId.value = artifact.id;
  operationKind.value = "reparse";
  operationError.value = "";
  operationResult.value = "";
  try {
    const accepted = await api.reparseArtifact(artifact.id);
    applyAcceptedReparse(artifact.id, accepted.item);
    selectedArtifactIds.value = new Set(
      [...selectedArtifactIds.value].filter((id) => id !== artifact.id),
    );
    operationResult.value = () => ui("queuedForReparsing", artifact.original_filename);
    emit("reparsed", [artifact.id]);
  } catch (error) {
    operationError.value = operationErrorMessage(error);
  } finally {
    operationArtifactId.value = null;
    operationKind.value = null;
  }
}

interface ArtifactBatchFailure {
  artifact: ArtifactSummary;
  message: string;
}

async function executeBatchOperation(
  artifacts: ArtifactSummary[],
  operation: ArtifactOperation,
): Promise<{ succeeded: ArtifactSummary[]; failed: ArtifactBatchFailure[] }> {
  const succeeded: ArtifactSummary[] = [];
  const failed: ArtifactBatchFailure[] = [];
  let nextIndex = 0;
  let completed = 0;

  async function worker(): Promise<void> {
    while (true) {
      const index = nextIndex;
      nextIndex += 1;
      if (index >= artifacts.length) return;
      const artifact = artifacts[index];
      try {
        if (operation === "delete") await api.deleteArtifact(artifact.id);
        else {
          const accepted = await api.reparseArtifact(artifact.id);
          applyAcceptedReparse(artifact.id, accepted.item);
        }
        succeeded.push(artifact);
      } catch (error) {
        failed.push({ artifact, message: operationErrorMessage(error) });
      } finally {
        completed += 1;
        batchProgress.value = { completed, total: artifacts.length };
      }
    }
  }

  const workerCount = Math.min(4, artifacts.length);
  await Promise.all(Array.from({ length: workerCount }, () => worker()));
  return { succeeded, failed };
}

async function downloadSelectedArtifacts(): Promise<void> {
  if (operationBusy.value) return;
  const candidates = selectedDownloadableArtifacts.value;
  if (!candidates.length) return;

  const batches = new Map<string, string[]>();
  for (const artifact of candidates) {
    const owner = props.selectedProjectId ?? artifact.project_id;
    const ids = batches.get(owner) ?? [];
    ids.push(artifact.id);
    batches.set(owner, ids);
  }

  batchDownloadBusy.value = true;
  batchDownloadProgress.value = { phase: "preparing", receivedBytes: 0, totalBytes: null };
  operationError.value = "";
  operationResult.value = "";
  try {
    for (const [projectId, ids] of batches) {
      await api.submitArtifactBatchDownload(ids, projectId, (progress) => {
        batchDownloadProgress.value = progress;
      });
    }
    clearSelection();
    operationResult.value = () => ui("startedDownloadingFiles", candidates.length);
  } catch (error) {
    operationError.value = () => ui("batchDownloadFailed", operationErrorMessage(error));
  } finally {
    batchDownloadBusy.value = false;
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
    const result = await executeBatchOperation(candidates, operation);
    const succeededIds = new Set(result.succeeded.map((artifact) => artifact.id));
    selectedArtifactIds.value = new Set(
      [...selectedArtifactIds.value].filter((id) => !succeededIds.has(id)),
    );

    if (result.succeeded.length) {
      operationResult.value = () => ui("batchSuccess", actionLabel(), result.succeeded.length, result.failed.length ? ui("failedCount", result.failed.length) : "");
      if (operation === "delete") emit("deleted", result.succeeded.map((artifact) => artifact.id));
      else emit("reparsed", result.succeeded.map((artifact) => artifact.id));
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

watch(
  () => props.filterText,
  (nextText) => { filterText.value = nextText ?? ""; },
);

watch(
  () => `${props.page.offset}:${props.artifacts.map((artifact) => artifact.id).join(",")}`,
  clearSelection,
);
</script>

<template>
  <section class="artifact-browser" aria-labelledby="artifact-view-title">
    <aside class="artifact-filter-sidebar">
      <header class="panel-heading">
        <span class="eyebrow">{{ ui('immutableArtifact') }}</span>
        <h1 id="artifact-view-title">{{ ui('rawFiles') }}</h1>
        <p>{{ ui('searchByFileIdShaOrName') }}</p>
      </header>

      <form class="artifact-filter-form" :aria-label="ui('fileFilters')" @submit.prevent="applyFilters">
        <label class="search-field" :class="`is-validation-${quickValidation.status}`">
          <Search :size="15" aria-hidden="true" />
          <span class="sr-only">{{ ui('filterByFileIdShaOrName') }}</span>
          <input v-model="filterText" type="search" :placeholder="ui('fileIdShaOrName')" :aria-label="ui('filterByFileIdShaOrName')" :aria-invalid="quickValidation.status === 'invalid'">
          <QueryValidationIndicator :status="quickValidation.status" :message="quickValidation.message" />
        </label>
        <div class="filter-actions">
          <button class="command-button" type="submit" :disabled="querying"><LoaderCircle v-if="querying" class="is-spinning" :size="15" aria-hidden="true" /><Search v-else :size="15" aria-hidden="true" />{{ querying ? ui('searching') : ui('search') }}</button>
          <button class="command-button command-button-muted" type="button" @click="advancedQueryOpen = true"><ListFilter :size="15" aria-hidden="true" />{{ ui('advancedFilters') }}</button>
          <RouterLink class="icon-button" :to="{ name: 'artifact-query-help' }" :title="ui('fileSearchHelp')" :aria-label="ui('fileSearchHelp')"><CircleHelp :size="16" aria-hidden="true" /></RouterLink>
          <button class="icon-button" type="button" :title="ui('clearFileFilters')" :aria-label="ui('clearFileFilters')" @click="clearFilters"><RotateCcw :size="15" aria-hidden="true" /></button>
        </div>
      </form>
      <div v-if="advancedConditionCount" class="advanced-query-active">
        <span>{{ ui('activeFilters') }}</span><strong>{{ ui('conditions', advancedConditionCount) }}</strong>
        <button class="icon-button" type="button" :title="ui('clearArtifactSearch')" :aria-label="ui('clearArtifactSearch')" @click="clearFilters"><X :size="14" aria-hidden="true" /></button>
      </div>
      <div class="filter-result-count"><strong>{{ total >= 0 ? total : artifacts.length }}</strong><span>{{ total >= 0 ? ui('matchingFiles') : ui('filesOnThisPage') }}</span></div>
      <div v-if="canUpload || (isAuthenticated && projectNames)" class="artifact-upload-toolbar">
        <RouterLink class="command-button" :to="{ name: 'uploads', query: { scope: route.query.scope, project_id: selectedProjectId ?? undefined } }">
          <UploadCloud :size="16" aria-hidden="true" />{{ canUpload ? ui('batchUpload') : ui('uploadJobs') }}
        </RouterLink>
      </div>
    </aside>

    <section class="artifact-results" aria-labelledby="artifact-results-title" :aria-busy="querying">
      <header class="catalog-results-header artifact-results-header">
        <div>
          <span class="eyebrow">{{ ui('artifactSection') }}</span>
          <h2 id="artifact-results-title">{{ ui('fileCatalog') }}</h2>
        </div>
        <div class="catalog-header-actions">
          <PaginationControls :page="page" :page-size="pageSize" :max-page-size="CATALOG_PAGE_SIZE_MAX" :label="ui('filePagesTop')" @previous="emit('previousPage')" @next="emit('nextPage')" @jump="emit('jumpPage', $event)" @page-size-change="emit('pageSizeChange', $event)" />
        </div>
      </header>
      <div class="catalog-query-status-slot" aria-live="polite">
        <div v-if="querying" class="catalog-query-status" role="status"><LoaderCircle class="is-spinning" :size="16" aria-hidden="true" /><span>{{ artifacts.length ? ui('searchingShowingPreviousResults') : ui('loadingFilteredResults') }}</span></div>
      </div>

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
          <button class="command-button command-button-muted" type="button" :disabled="operationBusy" @click="clearSelection">{{ ui('clearSelection') }}</button>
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
            <th scope="col" :aria-sort="sortAriaValue('original_filename')">
              <button class="data-table-sort-button" type="button" :data-sort-by="'original_filename'" :aria-label="sortButtonLabel('original_filename', ui('filename'))" @click="updateSortBy">
                <span>{{ ui('file') }}</span>
                <ArrowUp v-if="sort.sortBy === 'original_filename' && sort.sortDirection === 'asc'" :size="13" aria-hidden="true" />
                <ArrowDown v-else-if="sort.sortBy === 'original_filename'" :size="13" aria-hidden="true" />
                <ArrowDownUp v-else :size="13" aria-hidden="true" />
              </button>
            </th>
            <th scope="col" :aria-sort="sortAriaValue('artifact_kind')">
              <button class="data-table-sort-button" type="button" :data-sort-by="'artifact_kind'" :aria-label="sortButtonLabel('artifact_kind', ui('fileType'))" @click="updateSortBy">
                <span>{{ ui('type') }}</span>
                <ArrowUp v-if="sort.sortBy === 'artifact_kind' && sort.sortDirection === 'asc'" :size="13" aria-hidden="true" />
                <ArrowDown v-else-if="sort.sortBy === 'artifact_kind'" :size="13" aria-hidden="true" />
                <ArrowDownUp v-else :size="13" aria-hidden="true" />
              </button>
            </th>
            <th>{{ ui('visibility') }}</th>
            <th scope="col" :aria-sort="sortAriaValue('size_bytes')">
              <button class="data-table-sort-button" type="button" :data-sort-by="'size_bytes'" :aria-label="sortButtonLabel('size_bytes', ui('fileSize'))" @click="updateSortBy">
                <span>{{ ui('size') }}</span>
                <ArrowUp v-if="sort.sortBy === 'size_bytes' && sort.sortDirection === 'asc'" :size="13" aria-hidden="true" />
                <ArrowDown v-else-if="sort.sortBy === 'size_bytes'" :size="13" aria-hidden="true" />
                <ArrowDownUp v-else :size="13" aria-hidden="true" />
              </button>
            </th>
            <th scope="col" :aria-sort="sortAriaValue('running_time_seconds')">
              <button class="data-table-sort-button" type="button" :data-sort-by="'running_time_seconds'" :aria-label="sortButtonLabel('running_time_seconds', ui('totalRuntime'))" @click="updateSortBy">
                <span>{{ ui('totalRuntime') }}</span>
                <ArrowUp v-if="sort.sortBy === 'running_time_seconds' && sort.sortDirection === 'asc'" :size="13" aria-hidden="true" />
                <ArrowDown v-else-if="sort.sortBy === 'running_time_seconds'" :size="13" aria-hidden="true" />
                <ArrowDownUp v-else :size="13" aria-hidden="true" />
              </button>
            </th>
            <th scope="col" :aria-sort="sortAriaValue('storage_status')">
              <button class="data-table-sort-button" type="button" :data-sort-by="'storage_status'" :aria-label="sortButtonLabel('storage_status', ui('storageStatus'))" @click="updateSortBy">
                <span>{{ ui('storageStatus') }}</span>
                <ArrowUp v-if="sort.sortBy === 'storage_status' && sort.sortDirection === 'asc'" :size="13" aria-hidden="true" />
                <ArrowDown v-else-if="sort.sortBy === 'storage_status'" :size="13" aria-hidden="true" />
                <ArrowDownUp v-else :size="13" aria-hidden="true" />
              </button>
            </th>
            <th>{{ ui('parseStatus') }}</th>
            <th>SHA-256</th>
            <th scope="col" :aria-sort="sortAriaValue('created_at')">
              <button class="data-table-sort-button" type="button" :data-sort-by="'created_at'" :aria-label="sortButtonLabel('created_at', ui('created'))" @click="updateSortBy">
                <span>{{ ui('created') }}</span>
                <ArrowUp v-if="sort.sortBy === 'created_at' && sort.sortDirection === 'asc'" :size="13" aria-hidden="true" />
                <ArrowDown v-else-if="sort.sortBy === 'created_at'" :size="13" aria-hidden="true" />
                <ArrowDownUp v-else :size="13" aria-hidden="true" />
              </button>
            </th>
            <th scope="col" :aria-sort="sortAriaValue('latest_parse_at')">
              <button class="data-table-sort-button" type="button" :data-sort-by="'latest_parse_at'" :aria-label="sortButtonLabel('latest_parse_at', ui('lastParsed'))" @click="updateSortBy">
                {{ ui('lastParsed') }}
                <ArrowUp v-if="sort.sortBy === 'latest_parse_at' && sort.sortDirection === 'asc'" :size="13" aria-hidden="true" />
                <ArrowDown v-else-if="sort.sortBy === 'latest_parse_at'" :size="13" aria-hidden="true" />
              </button>
            </th>
            <th><span class="sr-only">{{ ui('fileActions') }}</span></th>
          </tr>
        </thead>
        <tbody>
          <tr v-if="loading && !artifacts.length">
            <td :colspan="isAuthenticated ? 12 : 11"><div class="table-loading">{{ ui('loadingFiles') }}</div></td>
          </tr>
          <tr v-else-if="!artifacts.length">
            <td :colspan="isAuthenticated ? 12 : 11"><div class="compact-empty">{{ ui('noMatchingFiles') }}</div></td>
          </tr>
          <template v-for="artifact in artifacts" v-else :key="artifact.id">
          <tr class="artifact-row" :class="{ 'is-expanded': artifact.id === expandedArtifactId }" @click="emit('toggleFrames', artifact.id)">
            <td v-if="isAuthenticated" class="selection-cell">
              <input
                type="checkbox"
                class="artifact-select-checkbox"
                :checked="selectedArtifactIds.has(artifact.id)"
                :disabled="!canSelectArtifact(artifact) || operationBusy"
                :title="canSelectArtifact(artifact) ? ui('selectFile') : ui('noActionsAvailableForThisAccount')"
                :aria-label="ui('selectFileLabel', artifact.original_filename)"
                @click.stop
                @change="toggleArtifactSelection(artifact)"
              >
            </td>
            <td>
              <button class="artifact-name-button" type="button" @click.stop="emit('toggleFrames', artifact.id)">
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
                  {{ projectNames?.get(source.project_id) ?? source.project_id }}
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
                <button class="table-action" type="button" :title="ui('previewFile')" :aria-label="ui('previewFile')" :disabled="artifact.storage_status !== 'available'" @click.stop="emit('preview', artifact.id)">
                  <Eye :size="15" aria-hidden="true" />
                </button>
                <a v-if="canDownloadArtifact(artifact)" class="table-action" :href="artifactDownloadUrl(artifact.id, projectNames ? artifact.project_id : selectedProjectId ?? undefined)" :download="artifact.original_filename" :title="ui('downloadFile')" :aria-label="ui('downloadFile')" @click.stop>
                  <Download :size="15" aria-hidden="true" />
                </a>
                <button
                  v-if="canReparseArtifact(artifact)"
                  class="table-action"
                  :class="{ 'is-spinning': operationArtifactId === artifact.id && operationKind === 'reparse' }"
                  type="button"
                  :title="ui('reparseFile')"
                  :aria-label="ui('reparseFileLabel', artifact.original_filename)"
                  :disabled="operationBusy"
                  @click.stop="reparseArtifact(artifact)"
                >
                  <LoaderCircle v-if="operationArtifactId === artifact.id && operationKind === 'reparse'" :size="15" aria-hidden="true" />
                  <RotateCcw v-else :size="15" aria-hidden="true" />
                </button>
                <button
                  v-if="canDeleteArtifact(artifact)"
                  class="table-action is-danger"
                  :class="{ 'is-spinning': operationArtifactId === artifact.id && operationKind === 'delete' }"
                  type="button"
                  :title="ui('deleteFile')"
                  :aria-label="ui('deleteFileLabel', artifact.original_filename)"
                  :disabled="operationBusy"
                  @click.stop="removeArtifact(artifact)"
                >
                  <LoaderCircle v-if="operationArtifactId === artifact.id && operationKind === 'delete'" :size="15" aria-hidden="true" />
                  <Trash2 v-else :size="15" aria-hidden="true" />
                </button>
              </div>
            </td>
          </tr>
          <tr v-if="artifact.id === expandedArtifactId" class="artifact-frames-row">
            <td :colspan="isAuthenticated ? 12 : 11">
              <div class="artifact-frames-panel">
                <div class="artifact-frames-content">
                  <section class="artifact-frame-list-pane">
                    <header>
                      <div><span class="eyebrow">CalculationFrame</span><strong>{{ ui('allCalculationFramesInThisFile') }}</strong></div>
                      <span>{{ ui('frames', expandedFrames.length) }}</span>
                    </header>
                    <div class="artifact-frame-list-scroll">
                      <CalculationFrameList :project-id="projectNames ? artifact.project_id : undefined" :frames="expandedFrames" :loading="framesLoading" :error="framesError" @open="emit('openFrame', $event)" />
                    </div>
                  </section>
                  <ChemDoodleFrameMovie3D :frames="expandedFrames" :project-id="artifact.project_id" />
                </div>
              </div>
            </td>
          </tr>
          </template>
        </tbody>
      </table>
    </div>
    <PaginationControls :page="page" :page-size="pageSize" :max-page-size="CATALOG_PAGE_SIZE_MAX" :label="ui('filePagesBottom')" @previous="emit('previousPage')" @next="emit('nextPage')" @jump="emit('jumpPage', $event)" @page-size-change="emit('pageSizeChange', $event)" />
    <p class="table-summary">{{ total >= 0 ? ui('showingOfFiles', artifacts.length, total) : ui('showingFilesOnThisPage', artifacts.length) }}</p>
    </section>
    <ArtifactAdvancedQueryModal :open="advancedQueryOpen" :initial-filters="queryFilters" @close="advancedQueryOpen = false" @apply="applyAdvancedFilters" />
  </section>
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
