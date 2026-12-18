<script setup lang="ts">
import { ui } from "@/i18n";
import { computed, ref, watch } from "vue";
import { type LocationQueryRaw, useRoute, useRouter } from "vue-router";

import ArtifactPreviewDrawer from "@/components/ArtifactPreviewDrawer.vue";
import ArtifactsView from "@/components/ArtifactsView.vue";
import DatabaseTotals from "@/components/DatabaseTotals.vue";
import FrameDrawer from "@/components/FrameDrawer.vue";
import ReactionView from "@/components/ReactionView.vue";
import { ARTIFACT_SORT_FIELDS, type ArtifactFilterValues } from "@/artifactQuery";
import { filterLocation, invalidFilterMessage, reactionControlQuery, reactionControls, readFilter } from "@/catalogFilterUrl";
import { useCatalogSort } from "@/composables/useCatalogSort";
import { useCatalogQueries, type CatalogView } from "@/composables/useCatalogQueries";
import { clearArtifactDetails } from "@/composables/useEntityQueries";
import { useProjectContext } from "@/composables/useProjectContext";
import { queryClient } from "@/queryClient";
import {
  ARTIFACT_PAGE_SIZE_STORAGE_KEY,
  CATALOG_PAGE_SIZE_MAX,
  DEFAULT_CATALOG_PAGE_SIZE,
  DEFAULT_REACTION_PAGE_SIZE,
  REACTION_PAGE_SIZE_MAX,
  REACTION_PAGE_SIZE_STORAGE_KEY,
  loadPageSize,
  normalizePageSize,
  savePageSize,
} from "@/pagination";
import { withoutAccessState } from "@/routeAccessState";
import { REACTION_SORT_FIELDS, type ReactionQueryFilters, type ReactionSortBy } from "@/reactionQuery";
import type { PageInfo } from "@/types";

const route = useRoute();
const router = useRouter();
const projectContext = useProjectContext();
const scope = projectContext.catalogScope;
const currentProjectId = computed(() => scope.value ? null : projectContext.currentProjectId.value);
const projectNames = computed(() => scope.value ? projectContext.projectNames.value : undefined);

function pageNumberFromQuery(value: unknown): number {
  const candidate = Array.isArray(value) ? value[0] : value;
  const page = Number(candidate);
  return Number.isInteger(page) && page >= 1 ? page : 1;
}

function offsetFromPage(value: unknown, limit: number): number {
  return (pageNumberFromQuery(value) - 1) * limit;
}

function pageNumberFromOffset(offset: number, limit: number): number {
  return Math.floor(Math.max(0, offset) / limit) + 1;
}

const activeView = computed<CatalogView>(() =>
  route.name === "reactions" || route.name === "reaction-detail" || route.name === "mapped-reaction-detail"
    ? "reactions"
    : "artifacts",
);
function artifactRouteQueryValue(name: string): string | null {
  const value = route.query[name];
  return typeof value === "string" ? value : null;
}
const artifactFilterId = computed(() =>
  route.name === "artifacts"
    ? artifactRouteQueryValue("artifact_id")
    : null,
);
const artifactKindFilter = computed(() => route.name === "artifacts" ? artifactRouteQueryValue("artifact_kind") : null);
const legacySearch = computed(() => scope.value && !route.query.catalog ? artifactRouteQueryValue("search") : null);
const artifactContentShaFilter = computed(() => route.name === "artifacts" ? artifactRouteQueryValue("content_sha256") ?? (/^[a-f0-9]{64}$/i.test(legacySearch.value ?? "") ? legacySearch.value : null) : null);
const artifactFilenameFilter = computed(() => route.name === "artifacts" ? artifactRouteQueryValue("original_filename_contains") ?? (artifactContentShaFilter.value ? null : legacySearch.value) : null);
const artifactStorageStatusFilter = computed(() => route.name === "artifacts" ? artifactRouteQueryValue("storage_status") : null);
const artifactIngestionStatusFilter = computed(() => route.name === "artifacts" ? artifactRouteQueryValue("ingestion_status") : null);
const artifactFilterText = computed(() =>
  artifactFilterId.value
  ?? artifactContentShaFilter.value
  ?? artifactFilenameFilter.value
  ?? "",
);
const artifactQueryFilters = computed<ArtifactFilterValues>(() => ({
  artifactId: artifactFilterId.value,
  contentSha256: artifactContentShaFilter.value,
  originalFilenameContains: artifactFilenameFilter.value,
  artifactKind: artifactKindFilter.value,
  storageStatus: artifactStorageStatusFilter.value,
  ingestionStatus: artifactIngestionStatusFilter.value,
}));
const selectedFrameId = ref<string | null>(null);
const selectedArtifactId = ref<string | null>(null);
const expandedArtifactId = ref<string | null>(null);
const reactionPageSize = ref(loadPageSize(
  REACTION_PAGE_SIZE_STORAGE_KEY,
  DEFAULT_REACTION_PAGE_SIZE,
  REACTION_PAGE_SIZE_MAX,
));
const artifactPageSize = ref(loadPageSize(
  ARTIFACT_PAGE_SIZE_STORAGE_KEY,
  DEFAULT_CATALOG_PAGE_SIZE,
  CATALOG_PAGE_SIZE_MAX,
));
const reactionOffset = computed(() =>
  route.name === "reactions" ? offsetFromPage(route.query.page, reactionPageSize.value) : 0,
);
const {
  sort: reactionSort, updateSort: updateReactionSort,
  search: reactionSmiles, searchQuery: reactionSearchQuery,
} = useCatalogSort<ReactionSortBy>(
  [...REACTION_SORT_FIELDS.map(field => field.value), "similarity"],
  { sortBy: "created_at", sortDirection: "desc" },
  "similarity_reaction_smiles",
);
const expression = computed(() => route.name === "reactions" ? readFilter(route, "reaction") : undefined);
const invalidFilter = computed(() => expression.value === null);
const reactionFilters = computed<ReactionQueryFilters>(() => ({
  ...reactionControls(route.query),
  filterExpression: expression.value ?? undefined,
  similarityReactionSmiles: reactionSmiles.value || undefined,
}));
const artifactOffset = computed(() =>
  route.name === "artifacts" ? offsetFromPage(route.query.page, artifactPageSize.value) : 0,
);
const { sort: artifactSort, updateSort: updateArtifactSort } = useCatalogSort(
  ARTIFACT_SORT_FIELDS, { sortBy: "latest_parse_at", sortDirection: "desc" },
);

const frameProjectId = ref(currentProjectId.value);
const previewProjectId = ref(currentProjectId.value);
const expandedProjectId = ref(currentProjectId.value);
const queries = useCatalogQueries({
  scope, frameProjectId, previewProjectId, expandedProjectId,
  projectId: currentProjectId,
  activeView,
  reactionOffset,
  reactionPageSize,
  reactionFilters,
  invalidFilter,
  reactionSort,
  artifactOffset,
  artifactPageSize,
  artifactSort,
  artifactFilterId,
  artifactKindFilter,
  artifactContentShaFilter,
  artifactFilenameFilter,
  artifactStorageStatusFilter,
  artifactIngestionStatusFilter,
  frameId: selectedFrameId,
  artifactId: selectedArtifactId,
  expandedArtifactId,
});

const reactions = computed(() => queries.reactions.data.value?.items ?? []);
const artifacts = computed(() => queries.artifacts.data.value?.items ?? []);
const selectedFrame = computed(() => queries.frame.data.value ?? null);
const artifactPreview = computed(() => queries.artifactPreview.data.value ?? null);
const reactionPage = computed<PageInfo>(() => queries.reactions.data.value?.page ?? { total: 0, limit: reactionPageSize.value, offset: reactionOffset.value });
const artifactPage = computed<PageInfo>(() => queries.artifacts.data.value?.page ?? { total: 0, limit: artifactPageSize.value, offset: artifactOffset.value });
const loading = computed(() => activeView.value === "reactions" ? queries.reactions.isLoading.value : queries.artifacts.isLoading.value);
const querying = computed(() => {
  const query = activeView.value === "reactions" ? queries.reactions : queries.artifacts;
  return query.isFetching.value && (query.isLoading.value || query.isPlaceholderData.value);
});
const globalError = computed(() => {
  if (invalidFilter.value) return invalidFilterMessage();
  const errors = activeView.value === "reactions"
    ? [queries.reactions.error.value]
    : [queries.artifacts.error.value];
  const error = errors.find((item): item is Error => item instanceof Error);
  return error?.message ?? "";
});
const drawerError = computed(() => queries.frame.error.value instanceof Error ? queries.frame.error.value.message : "");
const artifactPreviewError = computed(() => queries.artifactPreview.error.value instanceof Error ? queries.artifactPreview.error.value.message : "");
const forbiddenNotice = computed(() => Boolean(route.query.forbidden) || route.query.unavailable === "forbidden");

watch(currentProjectId, (next, previous) => {
  if (next === previous) return;
  if (previous !== null && previous !== undefined) {
    if (route.name === "reactions") setReactionPage(0, true);
    if (route.name === "artifacts") setArtifactPage(0, true);
  }
  selectedFrameId.value = null;
  selectedArtifactId.value = null;
  expandedArtifactId.value = null;
  if (previous) {
    queryClient.removeQueries({ predicate: (query) => query.queryKey.some((part) => part === previous) });
  }
});
watch(
  [
    artifactFilterId,
    artifactKindFilter,
    artifactContentShaFilter,
    artifactFilenameFilter,
    artifactStorageStatusFilter,
    artifactIngestionStatusFilter,
  ],
  () => {
    if (expandedArtifactId.value !== artifactFilterId.value) {
      expandedArtifactId.value = null;
    }
  },
);

function openFrame(id: string): void {
  frameProjectId.value = expandedProjectId.value;
  selectedFrameId.value = id;
}

function applyReactionFilters(filters: ReactionQueryFilters): void {
  void router.push(filterLocation(route, {
    ...reactionSearchQuery(filters.similarityReactionSmiles),
    ...reactionControlQuery(filters),
  }, filters.filterExpression));
}

function closeFrame(): void {
  selectedFrameId.value = null;
}

function artifactOwner(id: string): string | null {
  return scope.value ? artifacts.value.find(item => item.id === id)?.project_id ?? null : currentProjectId.value;
}

function toggleArtifactFrames(id: string): void {
  expandedProjectId.value = artifactOwner(id);
  expandedArtifactId.value = expandedArtifactId.value === id ? null : id;
}

function openArtifactPreview(id: string): void {
  previewProjectId.value = artifactOwner(id);
  selectedArtifactId.value = id;
}

const artifactFilterQueryKeys = [
  "search",
  "artifact_id",
  "artifact_kind",
  "content_sha256",
  "original_filename_contains",
  "storage_status",
  "ingestion_status",
  "page",
] as const;

function artifactFilterQuery(filters: ArtifactFilterValues): LocationQueryRaw {
  const query = { ...withoutAccessState(route.query) };
  for (const key of artifactFilterQueryKeys) delete query[key];
  if (filters.artifactId) query.artifact_id = filters.artifactId;
  if (filters.contentSha256) query.content_sha256 = filters.contentSha256;
  if (filters.originalFilenameContains) query.original_filename_contains = filters.originalFilenameContains;
  if (filters.artifactKind) query.artifact_kind = filters.artifactKind;
  if (filters.storageStatus) query.storage_status = filters.storageStatus;
  if (filters.ingestionStatus) query.ingestion_status = filters.ingestionStatus;
  return query;
}

function applyArtifactFilters(filters: ArtifactFilterValues): void {
  expandedArtifactId.value = null;
  void router.push({ name: "artifacts", query: artifactFilterQuery(filters) });
}

function updateReactionPageSize(value: number): void {
  const nextPageSize = normalizePageSize(value, reactionPageSize.value, REACTION_PAGE_SIZE_MAX);
  if (nextPageSize === reactionPageSize.value) return;
  reactionPageSize.value = nextPageSize;
  savePageSize(REACTION_PAGE_SIZE_STORAGE_KEY, nextPageSize, REACTION_PAGE_SIZE_MAX);
  setReactionPage(0, true);
}

function updateArtifactPageSize(value: number): void {
  const nextPageSize = normalizePageSize(value, artifactPageSize.value, CATALOG_PAGE_SIZE_MAX);
  if (nextPageSize === artifactPageSize.value) return;
  artifactPageSize.value = nextPageSize;
  savePageSize(ARTIFACT_PAGE_SIZE_STORAGE_KEY, nextPageSize, CATALOG_PAGE_SIZE_MAX);
  setArtifactPage(0, true);
}

function closeArtifactPreview(): void {
  selectedArtifactId.value = null;
}

async function refreshAfterDelete(artifactIds: string[]): Promise<void> {
  if (selectedArtifactId.value && artifactIds.includes(selectedArtifactId.value)) closeArtifactPreview();
  if (expandedArtifactId.value && artifactIds.includes(expandedArtifactId.value)) expandedArtifactId.value = null;
  clearArtifactDetails(artifactIds);
  for (const artifactId of artifactIds) {
    queryClient.removeQueries({ queryKey: ["artifact-detail", { id: artifactId }] });
    queryClient.removeQueries({ queryKey: ["catalog", "artifact-preview", { id: artifactId }] });
  }
  setArtifactPage(0, true);
  await Promise.all([
    queryClient.invalidateQueries({ queryKey: ["catalog", "artifacts"] }),
    queryClient.invalidateQueries({ queryKey: ["catalog", "totals"] }),
    queryClient.invalidateQueries({ queryKey: ["catalog", "artifact-frames"] }),
  ]);
}

async function refreshAfterReparse(artifactIds: string[]): Promise<void> {
  clearArtifactDetails(artifactIds);
  await Promise.all([
    queryClient.invalidateQueries({ queryKey: ["catalog", "artifacts"] }),
    queryClient.invalidateQueries({ queryKey: ["catalog", "totals"] }),
    queryClient.invalidateQueries({ queryKey: ["catalog", "artifact-frames"] }),
  ]);
}

function catalogPageQuery(page: number): LocationQueryRaw {
  const query = { ...withoutAccessState(route.query) };
  if (page <= 1) delete query.page;
  else query.page = String(page);
  return query;
}

function setReactionPage(offset: number, replace = false): void {
  const nextOffset = Math.max(0, offset);
  const page = pageNumberFromOffset(nextOffset, reactionPageSize.value);
  const navigate = replace ? router.replace : router.push;
  void navigate({ name: "reactions", query: catalogPageQuery(page), hash: route.hash });
}

function setArtifactPage(offset: number, replace = false): void {
  const nextOffset = Math.max(0, offset);
  const page = pageNumberFromOffset(nextOffset, artifactPageSize.value);
  const navigate = replace ? router.replace : router.push;
  void navigate({ name: "artifacts", query: catalogPageQuery(page) });
}

function previousReactionPage(): void { setReactionPage(reactionOffset.value - reactionPage.value.limit); }
function nextReactionPage(): void {
  if (reactionOffset.value + reactionPage.value.limit < reactionPage.value.total) {
    setReactionPage(reactionOffset.value + reactionPage.value.limit);
  }
}
function jumpReactionPage(offset: number): void { setReactionPage(offset); }
function previousArtifactPage(): void {
  setArtifactPage(artifactOffset.value - artifactPage.value.limit);
}
function nextArtifactPage(): void {
  if (artifactOffset.value + artifactPage.value.limit < artifactPage.value.total) {
    setArtifactPage(artifactOffset.value + artifactPage.value.limit);
  }
}
function jumpArtifactPage(offset: number): void { setArtifactPage(offset); }
</script>

<template>
  <div v-if="route.query.login || forbiddenNotice || route.query.unavailable" class="notice" role="status">
    <span v-if="route.query.login">{{ ui('publicAccessNotice') }}</span>
    <span v-else-if="forbiddenNotice">{{ ui('resourceAccessDenied') }}</span>
    <span v-else>{{ ui('serviceReconnecting') }}</span>
  </div>
  <div v-if="globalError" class="notice" role="alert">
    {{ globalError }}
    <button v-if="invalidFilter" class="command-button" @click="applyReactionFilters({})">{{ ui('clearSearch') }}</button>
  </div>
  <main class="workspace-main">
    <DatabaseTotals :project-id="currentProjectId" :scope="scope" />

    <ReactionView
      :project-names="projectNames"
      v-if="activeView === 'reactions' && !invalidFilter"
      :scope="scope"
      :reactions="reactions"
      :loading="loading"
      :querying="querying"
      :project-id="currentProjectId"
      :total="reactionPage.total"
      :mapped-reaction-total="queries.reactionTotals.data.value?.mapped_reaction_total ?? undefined"
      :transition-state-total="queries.reactionTotals.data.value?.transition_state_total ?? undefined"
      :page="reactionPage"
      :page-size="reactionPageSize"
      :query-filters="reactionFilters"
      :sort="reactionSort"
      @previous-page="previousReactionPage"
      @next-page="nextReactionPage"
      @jump-page="jumpReactionPage"
      @page-size-change="updateReactionPageSize"
      @apply-filters="applyReactionFilters"
      @update-sort="updateReactionSort"
    />
    <ArtifactsView
      :project-names="projectNames"
      v-if="activeView === 'artifacts'"
      :artifacts="artifacts"
      :query-filters="artifactQueryFilters"
      :filter-text="artifactFilterText"
      :loading="loading"
      :querying="querying"
      :selected-project-id="currentProjectId"
      :expanded-artifact-id="expandedArtifactId"
      :expanded-frames="queries.artifactFrames.data.value?.items ?? []"
      :frames-loading="queries.artifactFrames.isLoading.value"
      :frames-error="queries.artifactFrames.error.value instanceof Error ? queries.artifactFrames.error.value.message : ''"
      :total="artifactPage.total"
      :page="artifactPage"
      :page-size="artifactPageSize"
      :sort="artifactSort"
      @apply-filters="applyArtifactFilters"
      @update-sort="updateArtifactSort"
      @preview="openArtifactPreview"
      @deleted="refreshAfterDelete"
      @reparsed="refreshAfterReparse"
      @toggle-frames="toggleArtifactFrames"
      @open-frame="openFrame"
      @previous-page="previousArtifactPage"
      @next-page="nextArtifactPage"
      @jump-page="jumpArtifactPage"
      @page-size-change="updateArtifactPageSize"
    />

    <FrameDrawer :open="selectedFrameId !== null" :loading="queries.frame.isLoading.value" :error="drawerError" :frame="selectedFrame" :project-id="frameProjectId ?? undefined" @close="closeFrame" />
    <ArtifactPreviewDrawer :open="selectedArtifactId !== null" :loading="queries.artifactPreview.isLoading.value" :error="artifactPreviewError" :preview="artifactPreview" :project-id="previewProjectId" @close="closeArtifactPreview" />
  </main>
</template>
