<script setup lang="ts">
import { FlaskConical, LoaderCircle } from "@lucide/vue";
import { computed } from "vue";

import CatalogWorkspace from "@/components/CatalogWorkspace.vue";
import PaginationControls from "@/components/PaginationControls.vue";
import ReactionFilters from "@/components/ReactionFilters.vue";
import ReactionPathCard from "@/components/ReactionPathCard.vue";
import { useProjectContext } from "@/composables/useProjectContext";
import { useReactionCatalog } from "@/composables/useReactionCatalog";
import { ui } from "@/i18n";
import { REACTION_PAGE_SIZE_MAX } from "@/pagination";
import { REACTION_SORT_FIELDS } from "@/reactionQuery";

const { catalogProjectId: projectId, catalogScope: scope, projectNames } = useProjectContext();
const {
  reactions, page, totals, loading, querying, error, invalidFilter,
  filters, applyFilters, sortBy, sortDirection, pageSize, jumpPage, updatePageSize,
} = useReactionCatalog();

const resultTitle = computed(() => {
  if (filters.value.filterExpression) return ui("advancedSearchResults");
  if (filters.value.similarityReactionSmiles) return ui("mappedReactionSimilarityResults");
  if (filters.value.reactionSmarts) return ui("mappedReactionStructureResults");
  return ui("reactionPaths");
});
</script>

<template>
  <CatalogWorkspace :error="error">
    <template #recovery>
      <button v-if="invalidFilter" class="command-button" @click="applyFilters({})">{{ ui('clearSearch') }}</button>
    </template>
    <section v-if="!invalidFilter" class="reaction-browser" aria-labelledby="reaction-view-title">
      <ReactionFilters
        :scope="scope"
        :project-id="projectId"
        :querying="querying"
        :query-filters="filters"
        :total="page.total"
        :mapped-reaction-total="totals?.mapped_reaction_total"
        :transition-state-total="totals?.transition_state_total"
        @apply-filters="applyFilters"
      />
      <section class="reaction-results" aria-labelledby="reaction-results-title" :aria-busy="querying">
        <header class="catalog-results-header reaction-results-header">
          <div>
            <span class="eyebrow">{{ ui('reactionCatalogSection') }}</span>
            <h2 id="reaction-results-title">{{ resultTitle }}</h2>
          </div>
          <div class="catalog-header-actions">
            <div class="catalog-sort-controls" :aria-label="ui('reactionSorting')">
              <label>
                <span>{{ ui('sortByLabel') }}</span>
                <select v-model="sortBy" :aria-label="ui('reactionSortField')">
                  <option v-if="filters.similarityReactionSmiles" value="similarity">{{ ui('similarity') }}</option>
                  <option v-for="field in REACTION_SORT_FIELDS" :key="field.value" :value="field.value">{{ field.label }}</option>
                </select>
              </label>
              <label>
                <span>{{ ui('order') }}</span>
                <select v-model="sortDirection" :aria-label="ui('reactionSortDirection')" :disabled="sortBy === 'similarity'">
                  <option value="asc">{{ ui('ascending') }}</option>
                  <option value="desc">{{ ui('descending') }}</option>
                </select>
              </label>
            </div>
            <PaginationControls :page="page" :page-size="pageSize" :max-page-size="REACTION_PAGE_SIZE_MAX" :label="ui('reactionPagesTop')" @jump="jumpPage" @page-size-change="updatePageSize" />
          </div>
        </header>
        <div class="catalog-query-status-slot" aria-live="polite">
          <div v-if="querying" class="catalog-query-status" role="status"><LoaderCircle class="is-spinning" :size="16" aria-hidden="true" /><span>{{ reactions.length ? ui('searchingShowingPreviousResults') : ui('loadingFilteredResults') }}</span></div>
        </div>
        <div v-if="loading && !reactions.length" class="workspace-loading"><div class="loading-block is-wide"></div><div class="loading-block is-wide"></div></div>
        <div v-else-if="!reactions.length" class="workspace-empty"><FlaskConical :size="32" /><strong>{{ ui('noMatchingLogicalReactions') }}</strong><p>{{ ui('reactionSearchEmptyHint') }}</p></div>
        <div v-else class="reaction-card-list">
          <template v-for="item in reactions" :key="item.id">
            <ReactionPathCard
              :reaction="item"
              :project-id="item.project_id ?? projectId"
              :project-name="scope && item.project_id ? projectNames.get(item.project_id) : undefined"
            />
          </template>
        </div>
        <PaginationControls :page="page" :page-size="pageSize" :max-page-size="REACTION_PAGE_SIZE_MAX" :label="ui('reactionPagesBottom')" @jump="jumpPage" @page-size-change="updatePageSize" />
      </section>
    </section>
  </CatalogWorkspace>
</template>
