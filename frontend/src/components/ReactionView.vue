<script setup lang="ts">
import { ui, useMessage } from "@/i18n";
import { CircleHelp, FlaskConical, ListFilter, LoaderCircle, RotateCcw, Search, X } from "@lucide/vue";
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { RouterLink } from "vue-router";

import { api } from "@/api";
import type { CatalogScope } from "@/browseScope";
import ReactionProfileLevelFilter from "./ReactionProfileLevelFilter.vue";
import QueryValidationIndicator from "@/components/QueryValidationIndicator.vue";
import { REACTION_PAGE_SIZE_MAX } from "@/pagination";
import type { LogicalReactionSummary, PageInfo } from "@/types";
import { REACTION_SORT_FIELDS, type ReactionQueryFilters, type ReactionSort, type ReactionSortBy } from "@/reactionQuery";

import ReactionAdvancedQueryModal from "./ReactionAdvancedQueryModal.vue";
import ReactionPathCard from "./ReactionPathCard.vue";
import PaginationControls from "./PaginationControls.vue";

const props = defineProps<{
  reactions: LogicalReactionSummary[];
  loading: boolean;
  querying: boolean;
  projectId: string | null;
  scope: CatalogScope | null;
  projectNames?: Map<string, string>;
  total: number;
  mappedReactionTotal?: number;
  transitionStateTotal?: number;
  page: PageInfo;
  pageSize: number;
  queryFilters: ReactionQueryFilters;
  sort: ReactionSort;
}>();

const emit = defineEmits<{
  previousPage: [];
  nextPage: [];
  jumpPage: [offset: number];
  pageSizeChange: [pageSize: number];
  applyFilters: [filters: ReactionQueryFilters];
  updateSort: [sort: ReactionSort];
}>();

const quickReactionInput = ref(props.queryFilters.similarityReactionSmiles ?? props.queryFilters.reactionSmarts ?? "");
const hasActivationGibbsFreeEnergy = ref(props.queryFilters.hasActivationGibbsFreeEnergy ?? false);
const hasReactionGibbsFreeEnergy = ref(props.queryFilters.hasReactionGibbsFreeEnergy ?? false);
const reactantProductChanged = ref<boolean | null>(props.queryFilters.reactantProductChanged ?? null);
const compatibilityFilter = ref("all");
watch(() => props.queryFilters, (filters) => {
  compatibilityFilter.value = filters.hasDualEndpointFallback ? "dual"
    : filters.hasSingleEndpointFallback ? "single"
    : filters.hasCompatibilityEndpoints === true ? "any"
    : filters.hasCompatibilityEndpoints === false ? "none" : "all";
}, { immediate: true });
const minimumMappedReactionCount = ref<number | string | null>(props.queryFilters.minimumMappedReactionCount ?? null);
const maximumMappedReactionCount = ref<number | string | null>(props.queryFilters.maximumMappedReactionCount ?? null);
const validationError = useMessage("");
type QueryValidationStatus = "idle" | "pending" | "valid" | "invalid";
const quickValidation = ref<{ status: QueryValidationStatus; message: string }>({ status: "idle", message: "" });
const advancedQueryOpen = ref(false);
let quickValidationTimer: number | null = null;
let quickValidationController: AbortController | null = null;
let quickValidationGeneration = 0;
const advancedConditionCount = computed(() => props.queryFilters.filterExpression?.conditions.length ?? 0);
const resultTitle = computed(() => {
  if (advancedConditionCount.value) return ui("advancedSearchResults");
  if (props.queryFilters.similarityReactionSmiles) return ui("mappedReactionSimilarityResults");
  if (props.queryFilters.reactionSmarts) return ui("mappedReactionStructureResults");
  return ui("reactionPaths");
});

watch(() => props.queryFilters.similarityReactionSmiles ?? props.queryFilters.reactionSmarts, (value) => {
  if (value !== quickReactionInput.value) quickReactionInput.value = value ?? "";
});
watch(() => props.queryFilters.hasActivationGibbsFreeEnergy, (value) => {
  hasActivationGibbsFreeEnergy.value = value ?? false;
});
watch(() => props.queryFilters.hasReactionGibbsFreeEnergy, (value) => {
  hasReactionGibbsFreeEnergy.value = value ?? false;
});
watch(() => props.queryFilters.reactantProductChanged, (value) => {
  reactantProductChanged.value = value ?? null;
});
watch(() => props.queryFilters.minimumMappedReactionCount, (value) => {
  minimumMappedReactionCount.value = value ?? null;
});
watch(() => props.queryFilters.maximumMappedReactionCount, (value) => {
  maximumMappedReactionCount.value = value ?? null;
});

function selectedEnergyFilters(): ReactionQueryFilters {
  const minimumMappedCount = mappedReactionCountValue(minimumMappedReactionCount.value);
  const maximumMappedCount = mappedReactionCountValue(maximumMappedReactionCount.value);
  return {
    profileLevel: props.queryFilters.profileLevel,
    hasCompatibilityEndpoints: compatibilityFilter.value === "any" ? true
      : compatibilityFilter.value === "none" ? false : undefined,
    hasSingleEndpointFallback: compatibilityFilter.value === "single" ? true : undefined,
    hasDualEndpointFallback: compatibilityFilter.value === "dual" ? true : undefined,
    ...(hasActivationGibbsFreeEnergy.value ? { hasActivationGibbsFreeEnergy: true } : { hasActivationGibbsFreeEnergy: undefined }),
    ...(hasReactionGibbsFreeEnergy.value ? { hasReactionGibbsFreeEnergy: true } : { hasReactionGibbsFreeEnergy: undefined }),
    ...(reactantProductChanged.value === null ? { reactantProductChanged: undefined } : { reactantProductChanged: reactantProductChanged.value }),
    ...(minimumMappedCount === undefined ? { minimumMappedReactionCount: undefined } : { minimumMappedReactionCount: minimumMappedCount }),
    ...(maximumMappedCount === undefined ? { maximumMappedReactionCount: undefined } : { maximumMappedReactionCount: maximumMappedCount }),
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

async function validateQuickQuery(value: string): Promise<boolean> {
  const reaction = value.trim();
  if (!reaction) {
    quickValidation.value = { status: "idle", message: "" };
    return true;
  }
  if (!reaction.includes(">>")) {
    quickValidation.value = { status: "invalid", get message() { return ui("useTheFormatReactantsProducts"); } };
    return false;
  }
  quickValidationController?.abort();
  const controller = new AbortController();
  quickValidationController = controller;
  const generation = ++quickValidationGeneration;
  quickValidation.value = { status: "pending", get message() { return ui("validatingReaction"); } };
  try {
    const result = await api.validateChemistryRepresentation(
      { kind: "rxn_smiles", value: reaction },
      controller.signal,
    );
    if (generation !== quickValidationGeneration) return false;
    quickValidation.value = result.valid
      ? { status: "valid", get message() { return ui("validReaction"); } }
      : { status: "invalid", get message() { return result.error ?? ui("couldNotParseTheReaction"); } };
    return result.valid;
  } catch {
    if (controller.signal.aborted) return false;
    quickValidation.value = { status: "invalid", get message() { return ui("validationTemporarilyUnavailable"); } };
    return false;
  } finally {
    if (quickValidationController === controller) quickValidationController = null;
  }
}

function scheduleQuickValidation(value: string): void {
  if (quickValidationTimer !== null) window.clearTimeout(quickValidationTimer);
  quickValidationController?.abort();
  quickValidationController = null;
  const reaction = value.trim();
  if (!reaction) {
    quickValidation.value = { status: "idle", message: "" };
    return;
  }
  if (!reaction.includes(">>")) {
    quickValidation.value = { status: "invalid", get message() { return ui("useTheFormatReactantsProducts"); } };
    return;
  }
  quickValidation.value = { status: "pending", get message() { return ui("waitingToValidate"); } };
  quickValidationTimer = window.setTimeout(() => {
    quickValidationTimer = null;
    void validateQuickQuery(reaction);
  }, 320);
}

async function applyQuickQuery(): Promise<void> {
  if (!validateMappedReactionCountRange()) return;
  if (quickValidationTimer !== null) window.clearTimeout(quickValidationTimer);
  quickValidationTimer = null;
  const reactionSmarts = quickReactionInput.value.trim();
  if (reactionSmarts && !reactionSmarts.includes(">>")) {
    validationError.value = () => ui("reactionSmilesRequired");
    return;
  }
  if (!(await validateQuickQuery(reactionSmarts))) {
    const failure = quickValidation.value;
    validationError.value = () => failure.message;
    return;
  }
  validationError.value = "";
  emit("applyFilters", { ...selectedEnergyFilters(), similarityReactionSmiles: reactionSmarts || undefined });
}

function clearFilters(): void {
  if (quickValidationTimer !== null) window.clearTimeout(quickValidationTimer);
  quickValidationTimer = null;
  quickValidationController?.abort();
  quickValidationController = null;
  quickValidation.value = { status: "idle", message: "" };
  quickReactionInput.value = "";
  hasActivationGibbsFreeEnergy.value = false;
  hasReactionGibbsFreeEnergy.value = false;
  reactantProductChanged.value = null;
  compatibilityFilter.value = "all";
  minimumMappedReactionCount.value = null;
  maximumMappedReactionCount.value = null;
  validationError.value = "";
  advancedQueryOpen.value = false;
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

function applyOuterEnergyFilters(): void {
  applyOuterFilters();
}

function updateSortBy(event: Event): void {
  emit("updateSort", {
    sortBy: (event.target as HTMLSelectElement).value as ReactionSortBy,
    sortDirection: props.sort.sortDirection,
  });
}

function updateSortDirection(event: Event): void {
  emit("updateSort", {
    sortBy: props.sort.sortBy,
    sortDirection: (event.target as HTMLSelectElement).value as ReactionSort["sortDirection"],
  });
}

watch(quickReactionInput, (value) => scheduleQuickValidation(value));
onBeforeUnmount(() => {
  if (quickValidationTimer !== null) window.clearTimeout(quickValidationTimer);
  quickValidationController?.abort();
});
</script>

<template>
  <section class="reaction-browser" aria-labelledby="reaction-view-title">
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
          <button class="command-button" type="submit" :disabled="querying"><LoaderCircle v-if="querying" class="is-spinning" :size="15" aria-hidden="true" /><Search v-else :size="15" aria-hidden="true" />{{ querying ? ui('searching') : ui('search') }}</button>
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
          <input v-model="hasActivationGibbsFreeEnergy" type="checkbox" :aria-label="ui('requireActivationEnergy')" @change="applyOuterEnergyFilters">
          <span><strong>{{ ui('hasActivationFreeEnergy') }}</strong><small>{{ ui('activationEnergyOnly') }}</small></span>
        </label>
        <label class="toggle-filter">
          <input v-model="hasReactionGibbsFreeEnergy" type="checkbox" :aria-label="ui('requireReactionEnergy')" @change="applyOuterEnergyFilters">
          <span><strong>{{ ui('hasReactionFreeEnergy') }}</strong><small>{{ ui('reactionEnergyOnly') }}</small></span>
        </label>
      </div>
      <label class="filter-select-field reaction-change-filter">
        <span>{{ ui('endpointTopology') }}</span>
        <select v-model="reactantProductChanged" :aria-label="ui('reactantAndProductTopologyChange')" @change="applyOuterEnergyFilters">
          <option :value="null">{{ ui('allReactions') }}</option>
          <option :value="true">{{ ui('changed') }}</option>
          <option :value="false">{{ ui('unchanged') }}</option>
        </select>
      </label>
      <label class="filter-select-field">
        <span>{{ ui('tsEndpointCompatibility') }}</span>
        <select v-model="compatibilityFilter" :aria-label="ui('tsEndpointCompatibilityFilter')" @change="applyOuterEnergyFilters">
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
              <select :value="sort.sortBy" :aria-label="ui('reactionSortField')" @change="updateSortBy">
                <option v-if="queryFilters.similarityReactionSmiles" value="similarity">{{ ui('similarity') }}</option>
                <option v-for="field in REACTION_SORT_FIELDS" :key="field.value" :value="field.value">{{ field.label }}</option>
              </select>
            </label>
            <label>
              <span>{{ ui('order') }}</span>
              <select :value="sort.sortDirection" :aria-label="ui('reactionSortDirection')" :disabled="sort.sortBy === 'similarity'" @change="updateSortDirection">
                <option value="asc">{{ ui('ascending') }}</option>
                <option value="desc">{{ ui('descending') }}</option>
              </select>
            </label>
          </div>
          <PaginationControls :page="page" :page-size="pageSize" :max-page-size="REACTION_PAGE_SIZE_MAX" :label="ui('reactionPagesTop')" @previous="emit('previousPage')" @next="emit('nextPage')" @jump="emit('jumpPage', $event)" @page-size-change="emit('pageSizeChange', $event)" />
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
            :project-name="item.project_id ? projectNames?.get(item.project_id) : undefined"
          />
        </template>
      </div>
      <PaginationControls :page="page" :page-size="pageSize" :max-page-size="REACTION_PAGE_SIZE_MAX" :label="ui('reactionPagesBottom')" @previous="emit('previousPage')" @next="emit('nextPage')" @jump="emit('jumpPage', $event)" @page-size-change="emit('pageSizeChange', $event)" />
    </section>

    <ReactionAdvancedQueryModal
      :open="advancedQueryOpen"
      :project-id="projectId"
      :initial-filters="queryFilters"
      @close="advancedQueryOpen = false"
      @apply="applyAdvancedQuery"
    />
  </section>
</template>
