<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { RouterLink, useRoute, useRouter } from "vue-router";
import { useQuery } from "@tanstack/vue-query";
import { ArrowUpRight, LoaderCircle } from "@lucide/vue";

import { api, ApiError, apiUrl } from "@/api";
import DatabaseTotals from "@/components/DatabaseTotals.vue";
import PaginationControls from "@/components/PaginationControls.vue";
import TopologyFacts from "@/components/TopologyFacts.vue";
import TopologyQueryForm from "@/components/TopologyQueryForm.vue";
import { useCatalogSort } from "@/composables/useCatalogSort";
import { useProjectContext } from "@/composables/useProjectContext";
import { shortId } from "@/format";
import { ui } from "@/i18n";
import { CATALOG_PAGE_SIZE_MAX, TOPOLOGY_PAGE_SIZE_STORAGE_KEY, loadPageSize, savePageSize } from "@/pagination";
import {
  topologyCatalogQuery, topologyLocation, readTopologySearch, topologySortFields,
  type TopologyFilters, type TopologyRequest, type TopologySort,
} from "@/topologyQuery";

const route = useRoute();
const router = useRouter();
const { currentProjectId, catalogScope: scope, projectNames } = useProjectContext();
const projectId = computed(() => scope.value ? null : currentProjectId.value);
const parsed = computed(() => readTopologySearch(route.query, route.hash));
const filters = computed(() => parsed.value ?? {});
const thermodynamicOnly = computed({
  get: () => route.query.topo_thermo !== "0",
  set: (enabled: boolean) => {
    void router.push({
      hash: route.hash,
      query: { ...navigation.value, topo_thermo: enabled ? undefined : "0", page: undefined },
    });
  },
});
const fields = Object.keys(topologySortFields) as TopologySort[];
const { sort, updateSort, searchQuery } = useCatalogSort(fields,
  { sortBy: "created_at", sortDirection: "desc" }, () => filters.value.similarity_smiles);
const size = ref(loadPageSize(TOPOLOGY_PAGE_SIZE_STORAGE_KEY, 24, CATALOG_PAGE_SIZE_MAX));
const offset = computed(() => {
  const page = Number(route.query.page);
  return Number.isSafeInteger(page) && page > 0 ? (page - 1) * size.value : 0;
});
const options = computed<TopologyRequest>(() => ({
  ...filters.value, scope: scope.value?.scope, project_id: projectId.value ?? undefined,
  thermodynamic_only: thermodynamicOnly.value,
  sort_by: sort.value.sortBy, sort_direction: sort.value.sortDirection, limit: size.value, offset: offset.value,
}));
const catalog = useQuery({
  queryKey: computed(() => ["catalog", "topologies", scope.value?.key, options.value]),
  queryFn: ({ signal }) => api.topologies(options.value, signal),
  enabled: computed(() => parsed.value !== null && Boolean(scope.value || projectId.value)),
  staleTime: 60_000,
  retry: false,
});
const items = computed(() => catalog.data.value?.items ?? []);
const page = computed(() => catalog.data.value?.page ?? { total: 0, limit: size.value, offset: offset.value });
const problem = computed(() => {
  if (!parsed.value) return ui("invalidAdvancedQuery");
  const error = catalog.error.value;
  if (error instanceof ApiError && error.status === 413) return ui("topologyTooBroad");
  if (error instanceof ApiError && [503, 504].includes(error.status)) return ui("topologyTimeout");
  if (error instanceof ApiError && error.status === 422) return ui("topologyInvalid");
  return error?.message ?? "";
});
const navigation = computed(() => topologyCatalogQuery(route.query));

const resultsTitle = computed(() => {
  if (filters.value.filterExpression) return ui("advancedSearchResults");
  if (filters.value.similarity_smiles) return ui("molecularSimilarityResults");
  if (Object.keys(filters.value).length) return ui("topologyResults");
  return ui(thermodynamicOnly.value ? "thermalTopologies" : "allMolecularTopologies");
});

function apply(next: TopologyFilters, reset = false) {
  void router.push(topologyLocation({
    scope: route.query.scope, project_id: projectId.value ?? undefined,
    sort_by: route.query.sort_by, sort_direction: route.query.sort_direction,
    ...searchQuery(next.similarity_smiles),
    topo_thermo: reset || thermodynamicOnly.value ? undefined : "0",
  }, next));
}
function jump(next: number) {
  void router.push({ hash: route.hash, query: { ...navigation.value, page: next > 0 ? Math.floor(next / size.value) + 1 : undefined } });
}
function resize(next: number) {
  savePageSize(TOPOLOGY_PAGE_SIZE_STORAGE_KEY, next, CATALOG_PAGE_SIZE_MAX);
  size.value = next;
  jump(0);
}
watch(() => catalog.data.value?.page, value => {
  if (value && value.offset > 0 && value.offset >= value.total) {
    void router.replace({ hash: route.hash, query: { ...navigation.value, page: undefined } });
  }
});
</script>

<template>
  <main class="workspace-main" aria-labelledby="topology-view-title">
    <DatabaseTotals :scope="scope" :project-id="projectId" />
    <section class="topology-browser">
      <aside class="topology-filter-sidebar">
        <header class="panel-heading">
          <span class="eyebrow">MolecularTopology</span>
          <h1 id="topology-view-title">{{ ui("molecularTopology") }}</h1>
          <p>{{ ui("enterSmilesForQuickSearchOrUse") }}</p>
        </header>
        <TopologyQueryForm :filters="filters" :project-id="projectId" :busy="catalog.isFetching.value" @apply="apply" @reset="apply({}, true)" />
        <label class="toggle-filter">
          <input v-model="thermodynamicOnly" type="checkbox" :aria-label="ui('topologyThermoOnly')">
          <span><strong>{{ ui("topologyThermoOnly") }}</strong><small>{{ ui("topologyThermoHint") }}</small></span>
        </label>
        <div v-if="!problem" class="filter-result-count"><strong>{{ page.total }}</strong><span>{{ ui('topologyResults') }}</span></div>
      </aside>
      <section class="topology-results" aria-labelledby="topology-results-title" :aria-busy="catalog.isFetching.value">
        <header class="catalog-results-header topology-results-header">
          <div>
            <span class="eyebrow">{{ ui("topologyCatalog") }}</span>
            <h2 id="topology-results-title">{{ resultsTitle }}</h2>
          </div>
          <div class="catalog-header-actions">
            <div class="catalog-sort-controls">
              <label>
                <span>{{ ui("sortByLabel") }}</span>
                <select :value="sort.sortBy" :aria-label="ui('topologySortField')" @change="updateSort({ ...sort, sortBy: ($event.target as HTMLSelectElement).value as TopologySort })">
                  <option v-for="field in fields.filter(key => key !== 'similarity' || filters.similarity_smiles)" :key="field" :value="field">{{ ui(topologySortFields[field]) }}</option>
                </select>
              </label>
              <label>
                <span>{{ ui("order") }}</span>
                <select :value="sort.sortDirection" :aria-label="ui('topologySortDirection')" :disabled="sort.sortBy === 'similarity'" @change="updateSort({ ...sort, sortDirection: ($event.target as HTMLSelectElement).value as 'asc' | 'desc' })">
                  <option value="desc">{{ ui("descending") }}</option>
                  <option value="asc">{{ ui("ascending") }}</option>
                </select>
              </label>
            </div>
            <PaginationControls :page="page" :page-size="size" :max-page-size="CATALOG_PAGE_SIZE_MAX" :label="ui('topologyPages')"
              @previous="jump(offset - size)" @next="jump(offset + size)" @jump="jump" @page-size-change="resize" />
          </div>
        </header>
        <div class="catalog-query-status-slot" aria-live="polite">
          <div v-if="catalog.isFetching.value" class="catalog-query-status" role="status">
            <LoaderCircle class="is-spinning" :size="16" aria-hidden="true" />{{ ui('loadingFilteredResults') }}
          </div>
        </div>
        <div v-if="problem" role="alert" class="notice">{{ problem }}</div>
        <div v-else-if="catalog.isPending.value" class="geometry-card-grid" aria-hidden="true">
          <div v-for="i in 6" :key="i" class="geometry-card geometry-card-skeleton"><div></div><span></span><span></span></div>
        </div>
        <div v-else-if="!items.length" class="workspace-empty">
          <strong>{{ ui("noMatchingMolecularTopologies") }}</strong>
          <p v-if="thermodynamicOnly">{{ ui("topologyThermoEmpty") }}</p>
        </div>
        <div v-else class="geometry-card-grid">
          <article v-for="item in items" :key="item.id" class="geometry-card-shell">
            <RouterLink class="geometry-card topology-card"
              :to="{ name: 'topology-detail', params: { topologyId: item.id }, hash: route.hash, query: { ...navigation, project_id: item.project_id } }">
              <img loading="lazy" :src="apiUrl('/api/depictions/topology/' + item.id + '.svg?project_id=' + item.project_id)" alt="">
              <span class="geometry-card-direct-link" aria-hidden="true"><ArrowUpRight :size="16" /></span>
              <span class="geometry-card-title" :title="item.canonical_isomeric_smiles || item.graph_hash">
                <strong>{{ item.hill_formula }}</strong>{{ item.canonical_isomeric_smiles || item.graph_hash }}
              </span>
              <span v-if="item.similarity_score != null || item.substructure_match_count != null" class="geometry-card-facts">
                <span v-if="item.similarity_score != null" class="geometry-similarity-score">{{ ui("similarityScore", (item.similarity_score * 100).toFixed(1)) }}</span>
                <span v-else>{{ ui("topologyMatches", item.substructure_match_count) }}</span>
              </span>
              <TopologyFacts :topology="item" />
              <code :title="item.id">{{ shortId(item.id) }}<template v-if="scope"> · {{ projectNames.get(item.project_id) }}</template></code>
            </RouterLink>
          </article>
        </div>
        <PaginationControls v-if="page.total > page.limit" :page="page" :label="ui('topologyPagesBottom')"
          @previous="jump(offset - size)" @next="jump(offset + size)" @jump="jump" />
      </section>
    </section>
  </main>
</template>
