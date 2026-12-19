<script setup lang="ts">
import { ListFilter, RefreshCw, RotateCcw, Search } from "@lucide/vue";
import { computed } from "vue";

import type { CatalogScope } from "@/browseScope";
import ReactionAdvancedQueryModal from "@/components/ReactionAdvancedQueryModal.vue";
import ReactionProfileLevelFilter from "@/components/ReactionProfileLevelFilter.vue";
import { useReactionFilterDraft } from "@/composables/useReactionFilterDraft";
import { ui } from "@/i18n";
import type { ReactionQueryFilters } from "@/reactionQuery";

const props = defineProps<{
  filters: ReactionQueryFilters;
  updating: boolean;
  projectId: string | null;
  scope: CatalogScope | null;
}>();
const emit = defineEmits<{ apply: [filters: ReactionQueryFilters] }>();
const {
  quickReactionInput, hasActivationGibbsFreeEnergy, hasReactionGibbsFreeEnergy, reactantProductChanged,
  advancedQueryOpen, validationError, validatingQuickFilter, validatedReaction, energyFilters, resetDraft,
} = useReactionFilterDraft(() => props.filters);
const activeFilterCount = computed(() => (
  (props.filters.profileLevel ? 1 : 0)
  + (props.filters.reactionSmarts ? 1 : 0)
  + (props.filters.filterExpression?.conditions.length ?? 0)
  + (props.filters.hasActivationGibbsFreeEnergy ? 1 : 0)
  + (props.filters.hasReactionGibbsFreeEnergy ? 1 : 0)
  + (props.filters.reactantProductChanged === undefined ? 0 : 1)
));

async function applyQuickFilter() {
  const reactionSmarts = await validatedReaction();
  if (reactionSmarts !== null) emit("apply", { ...energyFilters.value, reactionSmarts: reactionSmarts || undefined });
}

function applyOuterFilters(changes: ReactionQueryFilters = {}) {
  validationError.value = "";
  emit("apply", { ...props.filters, ...energyFilters.value, ...changes });
}

function applyAdvancedFilter(next: ReactionQueryFilters) {
  quickReactionInput.value = "";
  advancedQueryOpen.value = false;
  validationError.value = "";
  emit("apply", { ...next, ...energyFilters.value });
}

function clearFilters() {
  resetDraft();
  emit("apply", {});
}
</script>

<template>
  <section class="analytics-filters" :aria-label="ui('reactionStatisticsFilters')">
    <form class="analytics-filter-form" @submit.prevent="applyQuickFilter">
      <label class="search-field is-wide">
        <Search :size="15" aria-hidden="true" />
        <span class="sr-only">{{ ui('quickReactionSearch') }}</span>
        <input
          v-model="quickReactionInput"
          type="search"
          :placeholder="ui('mappedReactantsProductsEGCC')"
          :aria-label="ui('quickReactionSearch')"
        >
      </label>
      <button class="command-button" type="submit" :disabled="validatingQuickFilter">
        <RefreshCw v-if="validatingQuickFilter" class="is-spinning" :size="15" aria-hidden="true" />
        <Search v-else :size="15" aria-hidden="true" />
        {{ validatingQuickFilter ? ui('validating') : ui('queryStatistics') }}
      </button>
      <button class="command-button command-button-muted" type="button" @click="advancedQueryOpen = true">
        <ListFilter :size="15" aria-hidden="true" />{{ ui('advancedSearch') }}
      </button>
      <button class="icon-button" type="button" :title="ui('clearFiltersLabel')" :aria-label="ui('clearFiltersLabel')" @click="clearFilters">
        <RotateCcw :size="15" aria-hidden="true" />
      </button>
    </form>
    <div class="analytics-filter-options">
      <label class="analytics-filter-toggle">
        <input v-model="hasActivationGibbsFreeEnergy" type="checkbox" :aria-label="ui('requireActivationEnergy')" @change="applyOuterFilters()">
        <span>{{ ui('hasActivationFreeEnergy') }}</span>
      </label>
      <label class="analytics-filter-toggle">
        <input v-model="hasReactionGibbsFreeEnergy" type="checkbox" :aria-label="ui('requireReactionEnergy')" @change="applyOuterFilters()">
        <span>{{ ui('hasReactionFreeEnergy') }}</span>
      </label>
      <ReactionProfileLevelFilter
        :scope="scope" :project-id="projectId" :level="filters.profileLevel"
        @change="applyOuterFilters({ profileLevel: $event })"
      />
      <label class="filter-select-field analytics-change-filter">
        <span>{{ ui('endpointTopology') }}</span>
        <select v-model="reactantProductChanged" :aria-label="ui('reactantAndProductTopologyChange')" @change="applyOuterFilters()">
          <option :value="null">{{ ui('allReactions') }}</option>
          <option :value="true">{{ ui('changed') }}</option>
          <option :value="false">{{ ui('unchanged') }}</option>
        </select>
      </label>
      <span v-if="activeFilterCount" class="analytics-active-filter-count">{{ ui('filters', activeFilterCount) }}</span>
    </div>
    <p v-if="validationError" class="filter-error" role="alert">{{ validationError }}</p>
    <div class="analytics-query-status" aria-live="polite">
      <span v-if="updating">
        <RefreshCw class="is-spinning" :size="14" aria-hidden="true" />{{ ui('updatingFilteredStatistics') }}
      </span>
    </div>
  </section>

  <ReactionAdvancedQueryModal
    :open="advancedQueryOpen"
    :project-id="projectId"
    :initial-filters="filters"
    @close="advancedQueryOpen = false"
    @apply="applyAdvancedFilter"
  />
</template>
