<script setup lang="ts">
import { ui } from "@/i18n";
import { computed, ref, toRef, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { LoaderCircle, X } from "@lucide/vue";

import GeometryCatalogCard from "@/components/GeometryCatalogCard.vue";
import StructureAdvancedQueryModal from "@/components/StructureAdvancedQueryModal.vue";
import PaginationControls from "@/components/PaginationControls.vue";
import StructureQuickSearch from "@/components/StructureQuickSearch.vue";
import { filterLocation, invalidFilterMessage, readFilter } from "@/catalogFilterUrl";
import { useCatalogSort } from "@/composables/useCatalogSort";
import type { CatalogScope } from "@/browseScope";
import { useGeometryQueries } from "@/composables/useGeometryQueries";
import { withoutAccessState } from "@/routeAccessState";
import {
  CATALOG_PAGE_SIZE_MAX,
  DEFAULT_CATALOG_PAGE_SIZE,
  DEFAULT_TOPOLOGY_CARD_PAGE_SIZE,
  GEOMETRY_PAGE_SIZE_STORAGE_KEY,
  TOPOLOGY_CARD_PAGE_SIZE_MAX,
  TOPOLOGY_GEOMETRY_PAGE_SIZE_STORAGE_KEY,
  loadPageSize,
  normalizePageSize,
  savePageSize,
} from "@/pagination";
import { GEOMETRY_SORT_FIELDS, geometryQueryFieldOptions, type GeometryQueryFilters, type GeometrySortBy } from "@/geometryQuery";

const route = useRoute();
const router = useRouter();

const props = defineProps<{
  projectId: string | null;
  topologyId?: string;
  scope?: CatalogScope | null;
  projectNames?: ReadonlyMap<string, string>;
  selectedGeometryId?: string | null;
}>();
const emit = defineEmits<{ open: [id: string, owner?: string | null] }>();

// The enclosing catalog may already have its own page, sort and filters in the URL.
const prefix = props.topologyId ? "geometry_" : "";
const pageSizeKey = props.topologyId ? TOPOLOGY_GEOMETRY_PAGE_SIZE_STORAGE_KEY : GEOMETRY_PAGE_SIZE_STORAGE_KEY;
const pageSizeMax = props.topologyId ? TOPOLOGY_CARD_PAGE_SIZE_MAX : CATALOG_PAGE_SIZE_MAX;
const pageSize = ref(loadPageSize(
  pageSizeKey,
  props.topologyId ? DEFAULT_TOPOLOGY_CARD_PAGE_SIZE : DEFAULT_CATALOG_PAGE_SIZE,
  pageSizeMax,
));
const offset = computed(() => {
  const page = Number(route.query[prefix + "page"]);
  return Number.isSafeInteger(page) && page > 0 ? (page - 1) * pageSize.value : 0;
});
const {
  sort: geometrySort, updateSort: updateGeometrySort,
  search: topologySmiles, searchQuery: geometrySearchQuery,
} = useCatalogSort(GEOMETRY_SORT_FIELDS, { sortBy: "default", sortDirection: "asc" }, "topology", prefix);
const sortBy = computed({
  get: () => geometrySort.value.sortBy,
  set: (value: GeometrySortBy) => updateGeometrySort({ ...geometrySort.value, sortBy: value }),
});
const sortDirection = computed({
  get: () => geometrySort.value.sortDirection,
  set: (value: "asc" | "desc") => updateGeometrySort({ ...geometrySort.value, sortDirection: value }),
});
const quickSmilesInput = ref(topologySmiles.value);
const advancedQueryOpen = ref(false);
const expression = computed(() => readFilter(route, "geometry", prefix));
const advancedFilters = computed<GeometryQueryFilters | null>(() =>
  expression.value ? { filterExpression: expression.value } : null,
);
const thermodynamicOnly = computed({
  get: () => route.query[prefix + "thermo"] !== "0",
  set: (value: boolean) => syncRouteQuery(topologySmiles.value, undefined, value),
});

const list = useGeometryQueries({
  projectId: toRef(props, "projectId"),
  topologyId: toRef(props, "topologyId"),
  scope: computed(() => props.scope ?? null),
  offset,
  pageSize,
  sort: geometrySort,
  topologySmiles,
  advancedFilters,
  thermodynamicOnly,
  disabled: computed(() => expression.value === null),
});
const geometries = computed(() => list.data.value?.items ?? []);
const page = computed(() => list.data.value?.page ?? { total: 0, limit: pageSize.value, offset: offset.value });
const listError = computed(() => {
  if (expression.value === null) return invalidFilterMessage();
  const error = list.error.value;
  return error instanceof Error ? error.message : "";
});
const catalogLoading = computed(() => list.isLoading.value);
const catalogQuerying = computed(() =>
  list.isFetching.value
  && (list.isLoading.value || list.isPlaceholderData.value),
);
const advancedConditionCount = computed(() => advancedFilters.value?.filterExpression?.conditions.length ?? 0);

watch(topologySmiles, value => {
  quickSmilesInput.value = value;
});

function syncRouteQuery(smiles = "", filters?: GeometryQueryFilters, thermo = thermodynamicOnly.value): void {
  void router.push(filterLocation(route, {
    ...geometrySearchQuery(smiles),
    ...(!props.topologyId && { search: undefined, smarts: undefined, imaginary_frequency: undefined }),
    [prefix + "thermo"]: thermo ? undefined : "0",
  }, filters?.filterExpression, prefix));
}

function clearFilters(): void {
  quickSmilesInput.value = "";
  syncRouteQuery("", undefined, true);
}
function applyAdvancedQuery(filters: GeometryQueryFilters): void {
  quickSmilesInput.value = "";
  advancedQueryOpen.value = false;
  syncRouteQuery("", filters);
}
function clearAdvancedQuery(): void {
  syncRouteQuery();
}
function jumpPage(nextOffset: number, replace = false): void {
  const page = Math.floor(nextOffset / pageSize.value) + 1;
  const navigate = replace ? router.replace : router.push;
  void navigate({ query: { ...withoutAccessState(route.query), [prefix + "page"]: page > 1 ? page : undefined }, hash: route.hash });
}
function nextPage(): void {
  if (page.value.offset + page.value.limit < page.value.total) jumpPage(page.value.offset + page.value.limit);
}
function previousPage(): void {
  if (page.value.offset > 0) jumpPage(Math.max(0, page.value.offset - page.value.limit));
}

function updatePageSize(value: number): void {
  const nextPageSize = normalizePageSize(value, pageSize.value, pageSizeMax);
  if (nextPageSize === pageSize.value) return;
  pageSize.value = nextPageSize;
  savePageSize(pageSizeKey, nextPageSize, pageSizeMax);
  jumpPage(0, true);
}
</script>

<template>
  <section class="geometry-browser" :class="{ 'related-geometry-browser': topologyId }" aria-labelledby="geometry-view-title">
    <aside class="geometry-filter-sidebar">
      <header class="panel-heading">
        <span class="eyebrow">{{ ui('geometrySection') }}</span>
        <h2 v-if="topologyId" id="geometry-view-title">{{ ui('relatedGeometries') }}</h2>
        <h1 v-else id="geometry-view-title">{{ ui('geometries') }}</h1>
        <p>{{ ui('enterSmilesForQuickSearchOrUse') }}</p>
      </header>
      <StructureQuickSearch v-model="quickSmilesInput" catalog="geometry" kind="smiles" :busy="catalogQuerying"
        @search="syncRouteQuery($event)" @advanced="advancedQueryOpen = true" @clear="clearFilters" />
      <label class="toggle-filter">
        <input v-model="thermodynamicOnly" type="checkbox" :aria-label="ui('thermoOnlyFilter')" :disabled="advancedConditionCount > 0">
        <span><strong>{{ ui('thermoOnlyFilter') }}</strong><small>{{ advancedConditionCount ? ui('advancedSearchControlsTheFilters') : ui('thermoFilterDefault') }}</small></span>
      </label>
      <div v-if="advancedConditionCount" class="advanced-query-active">
        <span>{{ ui('advancedSearch') }}</span><strong>{{ ui('conditions', advancedConditionCount) }}</strong>
        <button class="icon-button" type="button" :title="ui('clearAdvancedSearch')" :aria-label="ui('clearAdvancedSearch')" @click="clearAdvancedQuery"><X :size="14" aria-hidden="true" /></button>
      </div>
      <div class="filter-result-count"><strong>{{ page.total }}</strong><span>{{ ui('matchingGeometries') }}</span></div>
    </aside>

    <section class="geometry-results" :aria-busy="catalogQuerying">
      <header class="catalog-results-header geometry-results-header">
        <div><span class="eyebrow">{{ ui('conformerSection') }}</span><h2>{{ advancedConditionCount ? ui('advancedSearchResults') : topologySmiles ? ui('molecularSimilarityResults') : thermodynamicOnly ? ui('geometriesWithThermodynamicData') : ui('allGeometries') }}</h2></div>
        <div class="catalog-header-actions">
          <div class="catalog-sort-controls" :aria-label="ui('geometrySorting')">
            <label>
              <span>{{ ui('sortByLabel') }}</span>
              <select v-model="sortBy" :aria-label="ui('geometrySortField')">
                <option v-if="topologySmiles" value="similarity">{{ ui('similarity') }}</option>
                <option v-else value="default">{{ ui('defaultOrder') }}</option>
                <option value="created_at">{{ ui('created') }}</option>
                <option value="atom_count">{{ ui('atomCount') }}</option>
                <option value="calculation_count">{{ ui('frameCount') }}</option>
              </select>
            </label>
            <label>
              <span>{{ ui('order') }}</span>
              <select v-model="sortDirection" :aria-label="ui('geometrySortDirection')" :disabled="sortBy === 'default' || sortBy === 'similarity'">
                <option value="asc">{{ ui('ascending') }}</option>
                <option value="desc">{{ ui('descending') }}</option>
              </select>
            </label>
          </div>
          <PaginationControls :page="page" :page-size="pageSize" :max-page-size="pageSizeMax" :label="topologyId ? ui('relatedGeometryPages') : ui('geometryPages')" @previous="previousPage" @next="nextPage" @jump="jumpPage" @page-size-change="updatePageSize" />
        </div>
      </header>
      <div class="catalog-query-status-slot" aria-live="polite">
        <div v-if="catalogQuerying" class="catalog-query-status" role="status"><LoaderCircle class="is-spinning" :size="16" aria-hidden="true" /><span>{{ geometries.length ? ui('searchingShowingPreviousResults') : ui('loadingFilteredResults') }}</span></div>
      </div>
      <div v-if="listError" class="notice" role="alert">{{ listError }}</div>
      <div v-else-if="catalogLoading" class="geometry-card-grid"><div v-for="i in 6" :key="i" class="geometry-card geometry-card-skeleton"><div></div><span></span><span></span></div></div>
      <div v-else-if="!geometries.length" class="workspace-empty">
        <strong>{{ ui('noMatchingGeometries') }}</strong>
        <p>{{ thermodynamicOnly && !advancedConditionCount && !topologySmiles ? ui('thermoEmptyHint') : ui('geometrySearchEmptyHint') }}</p>
      </div>
      <div v-else class="geometry-card-grid">
        <GeometryCatalogCard
          v-for="geometry in geometries"
          :key="geometry.id"
          :geometry="geometry"
          :project-id="geometry.project_id ?? projectId"
          :project-name="scope && geometry.project_id ? projectNames?.get(geometry.project_id) : undefined"
          :active="geometry.id === selectedGeometryId"
          @open="emit('open', $event, geometry.project_id)"
        />
      </div>
      <PaginationControls :page="page" :page-size="pageSize" :max-page-size="pageSizeMax" :label="ui('geometryPagesBottom')" @previous="previousPage" @next="nextPage" @jump="jumpPage" @page-size-change="updatePageSize" />
      <p class="table-summary">{{ ui('showingOfGeometries', geometries.length, page.total) }}</p>
    </section>
    <StructureAdvancedQueryModal :open="advancedQueryOpen" :project-id="projectId" catalog="geometry"
      :fields="geometryQueryFieldOptions" first-field="topology_smiles" next-field="topology_id"
      :expression="advancedFilters?.filterExpression" @close="advancedQueryOpen = false" @apply="applyAdvancedQuery({ filterExpression: $event })" />
  </section>
</template>
