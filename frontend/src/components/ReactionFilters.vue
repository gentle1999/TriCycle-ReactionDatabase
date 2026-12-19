<script setup lang="ts">
import { CircleHelp, ListFilter, LoaderCircle, RotateCcw, Search, X } from "@lucide/vue";
import { computed } from "vue";
import { RouterLink } from "vue-router";

import type { CatalogScope } from "@/browseScope";
import { useFilterDraft, useReactionFilterDraft } from "@/composables/useReactionFilterDraft";
import { ui } from "@/i18n";
import type { ReactionQueryFilters } from "@/reactionQuery";
import QueryValidationIndicator from "./QueryValidationIndicator.vue";
import ReactionAdvancedQueryModal from "./ReactionAdvancedQueryModal.vue";
import ReactionProfileLevelFilter from "./ReactionProfileLevelFilter.vue";

const props = defineProps<{
  querying: boolean;
  projectId: string | null;
  scope: CatalogScope | null;
  total: number;
  mappedReactionTotal?: number | null;
  transitionStateTotal?: number | null;
  queryFilters: ReactionQueryFilters;
}>();
const emit = defineEmits<{ applyFilters: [filters: ReactionQueryFilters] }>();

const {
  quickReactionInput, hasActivationGibbsFreeEnergy, hasReactionGibbsFreeEnergy, reactantProductChanged,
  advancedQueryOpen, validationError, quickValidation, validatingQuickFilter, validatedReaction, energyFilters, resetDraft,
} = useReactionFilterDraft(() => props.queryFilters);
const compatibilityFilter = useFilterDraft<string>(() => {
  const filters = props.queryFilters;
  return filters.hasDualEndpointFallback ? "dual"
    : filters.hasSingleEndpointFallback ? "single"
    : filters.hasCompatibilityEndpoints === true ? "any"
    : filters.hasCompatibilityEndpoints === false ? "none" : "all";
});
const minimumMappedReactionCount = useFilterDraft<number | string | null>(() => props.queryFilters.minimumMappedReactionCount ?? null);
const maximumMappedReactionCount = useFilterDraft<number | string | null>(() => props.queryFilters.maximumMappedReactionCount ?? null);
const advancedConditionCount = computed(() => props.queryFilters.filterExpression?.conditions.length ?? 0);

function selectedEnergyFilters(): ReactionQueryFilters {
  const minimumMappedCount = mappedReactionCountValue(minimumMappedReactionCount.value);
  const maximumMappedCount = mappedReactionCountValue(maximumMappedReactionCount.value);
  return {
    ...energyFilters.value,
    hasCompatibilityEndpoints: compatibilityFilter.value === "any" ? true
      : compatibilityFilter.value === "none" ? false : undefined,
    hasSingleEndpointFallback: compatibilityFilter.value === "single" ? true : undefined,
    hasDualEndpointFallback: compatibilityFilter.value === "dual" ? true : undefined,
    minimumMappedReactionCount: minimumMappedCount,
    maximumMappedReactionCount: maximumMappedCount,
  };
}

function mappedReactionCountValue(value: number | string | null): number | undefined {
  if (value === null || (typeof value === "string" && !value.trim())) return undefined;
  return typeof value === "number" ? value : Number(value);
}

function validateMappedReactionCountRange(): boolean {
  for (const [value, labelKey] of [
    [mappedReactionCountValue(minimumMappedReactionCount.value), "minimumMappedReactions"],
    [mappedReactionCountValue(maximumMappedReactionCount.value), "maximumMappedReactions"],
  ] as const) {
    if (value !== undefined && (!Number.isInteger(value) || value < 0)) {
      validationError.value = () => ui("mustBeANonnegativeInteger", ui(labelKey));
      return false;
    }
  }
  const minimumMappedCount = mappedReactionCountValue(minimumMappedReactionCount.value);
  const maximumMappedCount = mappedReactionCountValue(maximumMappedReactionCount.value);
  if (
    minimumMappedCount !== undefined
    && maximumMappedCount !== undefined
    && minimumMappedCount > maximumMappedCount
  ) {
    validationError.value = () => ui("invalidMappingRange");
    return false;
  }
  return true;
}

function applyOuterFilters(changes: ReactionQueryFilters = {}): void {
  if (!validateMappedReactionCountRange()) return;
  validationError.value = "";
  emit("applyFilters", { ...props.queryFilters, ...selectedEnergyFilters(), ...changes });
}

async function applyQuickQuery(): Promise<void> {
  if (!validateMappedReactionCountRange()) return;
  const reaction = await validatedReaction();
  if (reaction === null) return;
  emit("applyFilters", { ...selectedEnergyFilters(), similarityReactionSmiles: reaction || undefined });
}

function clearFilters(): void {
  resetDraft();
  compatibilityFilter.value = "all";
  minimumMappedReactionCount.value = null;
  maximumMappedReactionCount.value = null;
  emit("applyFilters", {});
}

function applyAdvancedQuery(filters: ReactionQueryFilters): void {
  if (!validateMappedReactionCountRange()) return;
  quickReactionInput.value = "";
  validationError.value = "";
  advancedQueryOpen.value = false;
  emit("applyFilters", {
    ...filters,
    ...selectedEnergyFilters(),
  });
}
</script>

<template>
  <aside class="reaction-filter-sidebar">
    <div class="panel-heading">
      <span class="eyebrow">LogicalReaction</span>
      <h1 id="reaction-view-title">{{ ui('reactionPaths') }}</h1>
      <p>{{ ui('reactionSearchIntro') }}</p>
    </div>
    <form class="reaction-filter-form" @submit.prevent="applyQuickQuery">
      <label class="search-field" :class="`is-validation-${quickValidation.status}`">
        <Search :size="15" aria-hidden="true" />
        <span class="sr-only">{{ ui('quickReactionSearch') }}</span>
        <input v-model="quickReactionInput" type="search" :placeholder="ui('mappedReactantsProductsEGCC')" :aria-label="ui('quickReactionSearch')" :aria-invalid="quickValidation.status === 'invalid'">
        <QueryValidationIndicator :status="quickValidation.status" :message="quickValidation.message" />
      </label>
      <div class="filter-actions">
        <button class="command-button" type="submit" :disabled="querying || validatingQuickFilter"><LoaderCircle v-if="querying" class="is-spinning" :size="15" aria-hidden="true" /><Search v-else :size="15" aria-hidden="true" />{{ querying ? ui('searching') : ui('search') }}</button>
        <button class="command-button command-button-muted" type="button" @click="advancedQueryOpen = true"><ListFilter :size="15" aria-hidden="true" />{{ ui('advancedSearch') }}</button>
        <RouterLink class="icon-button" :to="{ name: 'reaction-query-help' }" :title="ui('reactionSearchHelp')" :aria-label="ui('reactionSearchHelp')">
          <CircleHelp :size="16" aria-hidden="true" />
        </RouterLink>
        <button class="icon-button" type="button" :title="ui('clearSearch')" :aria-label="ui('clearSearch')" @click="clearFilters"><RotateCcw :size="15" aria-hidden="true" /></button>
      </div>
    </form>
    <p v-if="validationError" class="filter-error" role="alert">{{ validationError }}</p>
    <ReactionProfileLevelFilter
      :scope="scope" :project-id="projectId" :level="queryFilters.profileLevel"
      @change="applyOuterFilters({ profileLevel: $event })"
    />
    <div class="reaction-energy-filters" :aria-label="ui('freeEnergyFilters')">
      <label class="toggle-filter">
        <input v-model="hasActivationGibbsFreeEnergy" type="checkbox" :aria-label="ui('requireActivationEnergy')" @change="applyOuterFilters()">
        <span><strong>{{ ui('hasActivationFreeEnergy') }}</strong><small>{{ ui('activationEnergyOnly') }}</small></span>
      </label>
      <label class="toggle-filter">
        <input v-model="hasReactionGibbsFreeEnergy" type="checkbox" :aria-label="ui('requireReactionEnergy')" @change="applyOuterFilters()">
        <span><strong>{{ ui('hasReactionFreeEnergy') }}</strong><small>{{ ui('reactionEnergyOnly') }}</small></span>
      </label>
    </div>
    <label class="filter-select-field reaction-change-filter">
      <span>{{ ui('endpointTopology') }}</span>
      <select v-model="reactantProductChanged" :aria-label="ui('reactantAndProductTopologyChange')" @change="applyOuterFilters()">
        <option :value="null">{{ ui('allReactions') }}</option>
        <option :value="true">{{ ui('changed') }}</option>
        <option :value="false">{{ ui('unchanged') }}</option>
      </select>
    </label>
    <label class="filter-select-field">
      <span>{{ ui('tsEndpointCompatibility') }}</span>
      <select v-model="compatibilityFilter" :aria-label="ui('tsEndpointCompatibilityFilter')" @change="applyOuterFilters()">
        <option value="all">{{ ui('allReactions') }}</option>
        <option value="any">{{ ui('anyFallback') }}</option>
        <option value="single">{{ ui('singleEndFallbackLabel') }}</option>
        <option value="dual">{{ ui('dualEndFallbackLabel') }}</option>
        <option value="none">{{ ui('noFallbackRecorded') }}</option>
      </select>
      <small>{{ ui('singleAndDualEndFallbacksMayCome') }}</small>
    </label>
    <div class="reaction-mapping-count-filters" :aria-label="ui('filterByMappedReactionCount')">
      <span class="filter-field-label">{{ ui('mappedReactionsLabel') }}</span>
      <div class="reaction-mapping-count-range">
        <label>
          <span>{{ ui('atLeast') }}</span>
          <input
            v-model.number="minimumMappedReactionCount"
            type="number"
            min="0"
            step="1"
            :placeholder="ui('any')"
            :aria-label="ui('minimumMappedReactions')"
            @change="applyOuterFilters()"
          >
        </label>
        <span class="reaction-mapping-count-range-separator" aria-hidden="true">–</span>
        <label>
          <span>{{ ui('atMost') }}</span>
          <input
            v-model.number="maximumMappedReactionCount"
            type="number"
            min="0"
            step="1"
            :placeholder="ui('any')"
            :aria-label="ui('maximumMappedReactions')"
            @change="applyOuterFilters()"
          >
        </label>
      </div>
    </div>
    <div v-if="advancedConditionCount" class="advanced-query-active">
      <span>{{ ui('advancedSearch') }}</span><strong>{{ ui('conditions', advancedConditionCount) }}</strong>
      <button class="icon-button" type="button" :title="ui('clearAdvancedSearch')" :aria-label="ui('clearAdvancedSearch')" @click="clearFilters"><X :size="14" aria-hidden="true" /></button>
    </div>
    <div class="filter-summary reaction-filter-summary" :aria-label="ui('filteredTotals')">
      <div><strong>{{ total }}</strong><span>{{ ui('logicalReactionCount') }}</span></div>
      <div><strong>{{ mappedReactionTotal ?? "—" }}</strong><span>{{ ui('mappedReactionCount') }}</span></div>
      <div><strong>{{ transitionStateTotal ?? "—" }}</strong><span>{{ ui('tsCount') }}</span></div>
    </div>
  </aside>

  <ReactionAdvancedQueryModal
    :open="advancedQueryOpen"
    :project-id="projectId"
    :initial-filters="queryFilters"
    @close="advancedQueryOpen = false"
    @apply="applyAdvancedQuery"
  />
</template>
