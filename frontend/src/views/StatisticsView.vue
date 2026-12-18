<script setup lang="ts">
import { ui, useMessage } from "@/i18n";
import { Download, ListFilter, RefreshCw, RotateCcw, Search } from "@lucide/vue";
import { useQuery } from "@tanstack/vue-query";
import type { EChartsOption } from "echarts";
import { BarChart, ScatterChart } from "echarts/charts";
import {
  GridComponent,
  LegendComponent,
  MarkLineComponent,
  TitleComponent,
  TooltipComponent,
} from "echarts/components";
import { use } from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import { computed, ref, watch } from "vue";
import VChart from "vue-echarts";
import { useRoute, useRouter } from "vue-router";

import { api } from "@/api";
import ReactionProfileLevelFilter from "@/components/ReactionProfileLevelFilter.vue";
import ReactionAdvancedQueryModal from "@/components/ReactionAdvancedQueryModal.vue";
import { useProjectContext } from "@/composables/useProjectContext";
import { shortId } from "@/format";
import type { ReactionQueryFilters } from "@/reactionQuery";
import { filterLocation, invalidFilterMessage, reactionControlQuery, reactionControls, readFilter, withoutCatalogFilters } from "@/catalogFilterUrl";
import type { ThermodynamicDistributionBin, ThermodynamicScatterPoint } from "@/types";

use([
  BarChart,
  ScatterChart,
  CanvasRenderer,
  GridComponent,
  LegendComponent,
  MarkLineComponent,
  TitleComponent,
  TooltipComponent,
]);

const projectContext = useProjectContext();
const route = useRoute();
const router = useRouter();
const currentProjectId = projectContext.currentProjectId;
const currentProject = projectContext.currentProject;
const navigationQuery = computed(() => withoutCatalogFilters(route.query));
const canDownload = computed(() => projectContext.browseScope.value
  ? projectContext.scopedProjects.value.some(p => p.permissions.includes("artifact:download"))
  : projectContext.can("artifact:download"));
const downloading = ref(false);
const downloadError = useMessage("");
const expression = computed(() => readFilter(route, "reaction"));
const filters = computed<ReactionQueryFilters>(() => ({
  ...reactionControls(route.query),
  reactionSmarts: typeof route.query.reaction_smarts === "string" ? route.query.reaction_smarts : undefined,
  filterExpression: expression.value ?? undefined,
}));
const quickReactionInput = ref("");
const hasActivationGibbsFreeEnergy = ref(false);
const hasReactionGibbsFreeEnergy = ref(false);
const reactantProductChanged = ref<boolean | null>(null);
const advancedQueryOpen = ref(false);
const filterError = useMessage("");
const validatingQuickFilter = ref(false);
const hoveredScatterDatum = ref<ScatterDatum | null>(null);

watch(filters, value => {
  quickReactionInput.value = value.reactionSmarts ?? "";
  hasActivationGibbsFreeEnergy.value = value.hasActivationGibbsFreeEnergy ?? false;
  hasReactionGibbsFreeEnergy.value = value.hasReactionGibbsFreeEnergy ?? false;
  reactantProductChanged.value = value.reactantProductChanged ?? null;
  filterError.value = "";
}, { immediate: true });

const appliedFilters = computed<ReactionQueryFilters>(() => ({
  ...filters.value,
  ...(currentProjectId.value ? { projectId: currentProjectId.value } : {}),
}));
const activeFilterCount = computed(() => (
  (filters.value.profileLevel ? 1 : 0)
  + (filters.value.reactionSmarts ? 1 : 0)
  + (filters.value.filterExpression?.conditions.length ?? 0)
  + (filters.value.hasActivationGibbsFreeEnergy ? 1 : 0)
  + (filters.value.hasReactionGibbsFreeEnergy ? 1 : 0)
  + (filters.value.reactantProductChanged === undefined ? 0 : 1)
));

interface ScatterDatum {
  value: [number, number];
  mappedReactionId: string;
  mappedReactionSmiles: string;
  detailHref: string;
}

interface ScatterEvent {
  data?: unknown;
  dataIndex?: number;
}

const statistics = useQuery({
  queryKey: computed(() => ["thermodynamic-statistics", appliedFilters.value, projectContext.browseScope.value, projectContext.scopedProjects.value.map(p => p.project_id)]),
  queryFn: ({ signal }) => projectContext.browseScope.value
    ? api.workspaceStatistics(appliedFilters.value, projectContext.organizationId.value, signal)
    : api.mappedReactionThermodynamicStatistics(
    appliedFilters.value,
    signal,
  ),
  enabled: computed(() => expression.value !== null && Boolean(projectContext.browseScope.value || currentProjectId.value)),
  staleTime: 60_000,

});

const errorMessage = computed(() => {
  if (expression.value === null) return invalidFilterMessage();
  if (downloadError.value) return downloadError.value;
  return statistics.error.value instanceof Error ? statistics.error.value.message : "";
});

function histogramOption(
  title: string,
  bins: ThermodynamicDistributionBin[],
  color: string,
): EChartsOption {
  return {
    animation: false,
    grid: { top: 16, right: 18, bottom: 44, left: 48 },
    tooltip: { trigger: "axis", axisPointer: { type: "shadow" } },
    xAxis: {
      type: "category",
      name: "kcal/mol",
      nameLocation: "middle",
      nameGap: 30,
      data: bins.map((bin) => `${bin.lower.toFixed(1)}–${bin.upper.toFixed(1)}`),
      axisLabel: { rotate: bins.length > 8 ? 36 : 0, fontSize: 10 },
    },
    yAxis: { type: "value", name: ui("profiles"), minInterval: 1 },
    series: [{
      name: title,
      type: "bar",
      barMaxWidth: 28,
      data: bins.map((bin) => bin.count),
      itemStyle: { color },
    }],
  };
}

const activationOption = computed(() => histogramOption(
  ui("activationFreeEnergyG"),
  statistics.data.value?.activation_gibbs_free_energy_kcal_mol ?? [],
  "#a63e35",
));

const reactionOption = computed(() => histogramOption(
  ui("reactionFreeEnergyG"),
  statistics.data.value?.reaction_gibbs_free_energy_kcal_mol ?? [],
  "#15736c",
));

function escapeHtml(value: string): string {
  return value.replace(/[&<>"']/g, (character) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  })[character] ?? character);
}

function scatterDatum(point: ThermodynamicScatterPoint): ScatterDatum {
  return {
    value: [
      point.reaction_gibbs_free_energy_kcal_mol,
      point.activation_gibbs_free_energy_kcal_mol,
    ],
    mappedReactionId: point.mapped_reaction_id,
    mappedReactionSmiles: point.mapped_reaction_smiles,
    detailHref: router.resolve({
      name: "mapped-reaction-detail",
      params: { mappedReactionId: point.mapped_reaction_id },
      query: {...navigationQuery.value, project_id: point.project_id ?? currentProjectId.value},
    }).href,
  };
}

function isScatterDatum(value: unknown): value is ScatterDatum {
  if (!value || typeof value !== "object") return false;
  const candidate = value as Partial<ScatterDatum>;
  return Array.isArray(candidate.value)
    && candidate.value.length === 2
    && typeof candidate.mappedReactionId === "string"
    && typeof candidate.mappedReactionSmiles === "string"
    && typeof candidate.detailHref === "string";
}

function scatterDatumFromEvent(params: unknown): ScatterDatum | null {
  const candidate = Array.isArray(params) ? params[0] : params;
  if (!candidate || typeof candidate !== "object") return null;
  const event = candidate as ScatterEvent;
  if (isScatterDatum(event.data)) return event.data;

  // ECharts can expose a normalized data array in callback params instead of
  // the original object. Resolve the stable data index against the API
  // response so the tooltip and click target still retain the 3D-derived
  // reaction identity and representation.
  if (typeof event.dataIndex !== "number" || event.dataIndex < 0) return null;
  const point = statistics.data.value?.scatter?.[event.dataIndex];
  return point ? scatterDatum(point) : null;
}

function scatterTooltip(params: unknown): string {
  const data = scatterDatumFromEvent(params);
  if (!data) return "";
  hoveredScatterDatum.value = data;
  const [reaction, activation] = data.value;
  return [
    '<div class="thermo-point-tooltip">',
    `<span class="thermo-point-tooltip-label">${ui("mappedReactionTitle")}</span>`,
    `<code>${escapeHtml(data.mappedReactionSmiles)}</code>`,
    '<dl>',
    `<div><dt>ΔG</dt><dd>${reaction.toFixed(2)} kcal/mol</dd></div>`,
    `<div><dt>ΔG‡</dt><dd>${activation.toFixed(2)} kcal/mol</dd></div>`,
    `<div><dt>ID</dt><dd>${escapeHtml(shortId(data.mappedReactionId))}</dd></div>`,
    '</dl>',
    `<a href="${escapeHtml(data.detailHref)}">${ui("mappedReactionDetailsLink")}</a>`,
    '</div>',
  ].join("");
}

function openHoveredScatterPoint(): void {
  // The axis tooltip deliberately resolves the nearest profile even when the
  // pointer lands between symbols. A native wrapper click keeps navigation
  // consistent with that visible selection because ECharts does not emit its
  // series click event for an axis-only hit.
  const data = hoveredScatterDatum.value;
  if (!data) return;
  void router.push(data.detailHref);
}

const scatterOption = computed<EChartsOption>(() => {
  const points = statistics.data.value?.scatter ?? [];
  const energyValues = points.flatMap((point) => [
    point.reaction_gibbs_free_energy_kcal_mol,
    point.activation_gibbs_free_energy_kcal_mol,
  ]);
  const dataMinimum = energyValues.length ? Math.min(...energyValues) : 0;
  const dataMaximum = energyValues.length ? Math.max(...energyValues) : 0;
  const dataSpan = dataMaximum - dataMinimum;
  const padding = dataSpan > 0
    ? dataSpan * 0.08
    : Math.max(Math.abs(dataMinimum) * 0.08, 1);
  const referenceMinimum = Math.floor(dataMinimum - padding);
  const referenceMaximum = Math.ceil(dataMaximum + padding);
  return {
    animation: false,
    grid: { top: 16, right: 18, bottom: 48, left: 56 },
    tooltip: {
      trigger: "axis",
      renderMode: "html",
      enterable: true,
      confine: true,
      hideDelay: 240,
      className: "thermo-scatter-tooltip",
      formatter: scatterTooltip,
    },
    xAxis: {
      type: "value",
      name: "ΔG / kcal/mol",
      nameLocation: "middle",
      nameGap: 30,
      min: referenceMinimum,
      max: referenceMaximum,
    },
    yAxis: {
      type: "value",
      name: "ΔG‡ / kcal/mol",
      nameLocation: "middle",
      nameGap: 42,
      min: referenceMinimum,
      max: referenceMaximum,
    },
    series: [{
      name: "thermodynamic profile",
      type: "scatter",
      symbolSize: 9,
      cursor: "pointer",
      data: points.map(scatterDatum),
      itemStyle: { color: "#32658a", opacity: 0.72 },
      emphasis: {
        scale: 1.7,
        itemStyle: { color: "#a63e35", opacity: 1, borderColor: "#ffffff", borderWidth: 1 },
      },
      markLine: {
        silent: true,
        symbol: ["none", "none"],
        label: {
          show: true,
          formatter: "ΔG‡ = ΔG",
          position: "insideEndTop",
          color: "#4d5751",
          fontSize: 10,
        },
        lineStyle: { color: "#6f7872", type: "dashed", width: 1.2, opacity: 0.9 },
        data: [[
          { coord: [referenceMinimum, referenceMinimum] },
          { coord: [referenceMaximum, referenceMaximum] },
        ]],
      },
    }],
  };
});

const levelOption = computed<EChartsOption>(() => {
  const levels = statistics.data.value?.level_of_theory ?? [];
  return {
    animation: false,
    grid: { top: 16, right: 18, bottom: 20, left: 150 },
    tooltip: { trigger: "axis", axisPointer: { type: "shadow" } },
    xAxis: { type: "value", minInterval: 1 },
    yAxis: { type: "category", inverse: true, data: levels.map((item) => item.label), axisLabel: { fontSize: 10 } },
    series: [{
      type: "bar",
      data: levels.map((item) => item.count),
      barMaxWidth: 22,
      itemStyle: { color: "#946a19" },
    }],
  };
});

const temperatureOption = computed<EChartsOption>(() => {
  const temperatures = statistics.data.value?.temperature_kelvin ?? [];
  return {
    animation: false,
    grid: { top: 16, right: 18, bottom: 36, left: 48 },
    tooltip: { trigger: "axis", axisPointer: { type: "shadow" } },
    xAxis: { type: "category", data: temperatures.map((item) => item.label), axisLabel: { fontSize: 10 } },
    yAxis: { type: "value", minInterval: 1 },
    series: [{
      type: "bar",
      data: temperatures.map((item) => item.count),
      barMaxWidth: 32,
      itemStyle: { color: "#32658a" },
    }],
  };
});

function formatCoverage(value: number, denominator: number): string {
  if (!denominator) return ui("noData");
  return ui("ratioPercent", value, denominator, ((value / denominator) * 100).toFixed(1));
}

function updateFilters({ reactionSmarts, filterExpression, profileLevel }: ReactionQueryFilters): void {
  filterError.value = "";
  void router.push(filterLocation(route, {
    ...reactionControlQuery({
      profileLevel,
      hasActivationGibbsFreeEnergy: hasActivationGibbsFreeEnergy.value || undefined,
      hasReactionGibbsFreeEnergy: hasReactionGibbsFreeEnergy.value || undefined,
      reactantProductChanged: reactantProductChanged.value ?? undefined,
    }),
    reaction_smarts: reactionSmarts || undefined,
  }, filterExpression));
}

async function applyQuickFilter(): Promise<void> {
  const reactionSmarts = quickReactionInput.value.trim();
  if (reactionSmarts && !reactionSmarts.includes(">>")) {
    filterError.value = () => ui("reactionSmilesRequired");
    return;
  }
  if (reactionSmarts) {
    validatingQuickFilter.value = true;
    try {
      const validation = await api.validateChemistryRepresentation({
        kind: "rxn_smiles",
        value: reactionSmarts,
      });
      if (!validation.valid) {
        filterError.value = () => validation.error ?? ui("couldNotParseTheReaction");
        return;
      }
    } catch (error) {
      filterError.value = () => error instanceof Error ? error.message : ui("reactionValidationFailed");
      return;
    } finally {
      validatingQuickFilter.value = false;
    }
  }
  updateFilters({ reactionSmarts, profileLevel: filters.value.profileLevel });
}

function applyOuterFilters(): void {
  updateFilters(filters.value);
}

function applyAdvancedFilter(nextFilters: ReactionQueryFilters): void {
  quickReactionInput.value = "";
  advancedQueryOpen.value = false;
  updateFilters({ ...nextFilters, profileLevel: filters.value.profileLevel });
}

function clearFilters(): void {
  quickReactionInput.value = "";
  hasActivationGibbsFreeEnergy.value = false;
  hasReactionGibbsFreeEnergy.value = false;
  reactantProductChanged.value = null;
  advancedQueryOpen.value = false;
  filterError.value = "";
  updateFilters({});
}

async function downloadExport(): Promise<void> {
  if (expression.value === null || !canDownload.value || (!currentProjectId.value && !projectContext.browseScope.value) || downloading.value) return;
  downloading.value = true;
  downloadError.value = "";
  try {
    const blob = projectContext.browseScope.value ? await api.workspaceExport(appliedFilters.value, projectContext.organizationId.value) : await api.mappedReactionThermodynamicExport(appliedFilters.value);
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `mapped-reaction-thermodynamics-${currentProject.value?.project_slug ?? "project"}.csv`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  } catch (error) {
    downloadError.value = () => error instanceof Error ? error.message : ui("exportFailed");
  } finally {
    downloading.value = false;
  }
}
</script>

<template>
  <main class="analytics-page">
    <section class="analytics-heading">
      <div>
        <span class="eyebrow">{{ ui('analyticsSection') }}</span>
        <h1>{{ ui('reactionPathDistributions') }}</h1>
        <p>{{ projectContext.browseScope.value ? projectContext.scopeLabel.value : currentProject?.project_name ?? ui('currentProject') }} {{ ui('statisticsScope') }}</p>
      </div>
      <button v-if="canDownload" class="command-button" type="button" :disabled="expression === null || downloading || (!currentProjectId && !projectContext.browseScope.value)" @click="downloadExport">
        <Download :size="15" aria-hidden="true" />
        <span>{{ downloading ? ui('exportingLabel') : ui('exportResultsAsCsv') }}</span>
      </button>
    </section>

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
          <input v-model="hasActivationGibbsFreeEnergy" type="checkbox" :aria-label="ui('requireActivationEnergy')" @change="applyOuterFilters">
          <span>{{ ui('hasActivationFreeEnergy') }}</span>
        </label>
        <label class="analytics-filter-toggle">
          <input v-model="hasReactionGibbsFreeEnergy" type="checkbox" :aria-label="ui('requireReactionEnergy')" @change="applyOuterFilters">
          <span>{{ ui('hasReactionFreeEnergy') }}</span>
        </label>
        <ReactionProfileLevelFilter
          :scope="projectContext.catalogScope.value" :project-id="currentProjectId" :level="filters.profileLevel"
          @change="updateFilters({ ...filters, profileLevel: $event })"
        />
        <label class="filter-select-field analytics-change-filter">
          <span>{{ ui('endpointTopology') }}</span>
          <select v-model="reactantProductChanged" :aria-label="ui('reactantAndProductTopologyChange')" @change="applyOuterFilters">
            <option :value="null">{{ ui('allReactions') }}</option>
            <option :value="true">{{ ui('changed') }}</option>
            <option :value="false">{{ ui('unchanged') }}</option>
          </select>
        </label>
        <span v-if="activeFilterCount" class="analytics-active-filter-count">{{ ui('filters', activeFilterCount) }}</span>
      </div>
      <p v-if="filterError" class="filter-error" role="alert">{{ filterError }}</p>
      <div class="analytics-query-status" aria-live="polite">
        <span v-if="statistics.isFetching.value && !statistics.isLoading.value">
          <RefreshCw class="is-spinning" :size="14" aria-hidden="true" />{{ ui('updatingFilteredStatistics') }}
        </span>
      </div>
    </section>

    <div v-if="errorMessage" class="notice analytics-notice" role="alert">{{ errorMessage }}</div>
    <div v-else-if="statistics.isLoading.value" class="analytics-state">
      <RefreshCw :size="18" class="is-spinning" aria-hidden="true" />
      <span>{{ ui('calculatingStatistics') }}</span>
    </div>
    <template v-else-if="statistics.data.value">
      <section class="analytics-kpis" :aria-label="ui('thermodynamicDataCoverage')">
        <div><span>{{ ui('mappedReactionTitle') }}</span><strong>{{ statistics.data.value.mapped_reaction_count }}</strong></div>
        <div><span>{{ ui('thermodynamicProfiles') }}</span><strong>{{ statistics.data.value.profile_count }}</strong></div>
        <div><span>{{ ui('withActivationEnergy') }}</span><strong>{{ formatCoverage(statistics.data.value.activation_profile_count, statistics.data.value.profile_count) }}</strong></div>
        <div><span>{{ ui('withReactionEnergy') }}</span><strong>{{ formatCoverage(statistics.data.value.reaction_profile_count, statistics.data.value.profile_count) }}</strong></div>
        <div><span>ΔG‡ + ΔG</span><strong>{{ formatCoverage(statistics.data.value.complete_profile_count, statistics.data.value.profile_count) }}</strong></div>
      </section>

      <section class="analytics-grid" :aria-label="ui('thermodynamicDistributions')">
        <article class="analytics-panel">
          <div class="analytics-panel-heading"><div><span class="eyebrow">{{ ui('kineticsSection') }}</span><h2>{{ ui('activationFreeEnergyDistribution') }}</h2></div><span>ΔG‡ / kcal/mol</span></div>
          <VChart class="analytics-chart" :option="activationOption" autoresize />
        </article>
        <article class="analytics-panel">
          <div class="analytics-panel-heading"><div><span class="eyebrow">{{ ui('thermalSection') }}</span><h2>{{ ui('reactionFreeEnergyDistribution') }}</h2></div><span>ΔG / kcal/mol</span></div>
          <VChart class="analytics-chart" :option="reactionOption" autoresize />
        </article>
        <article class="analytics-panel analytics-panel-wide">
          <div class="analytics-panel-heading"><div><span class="eyebrow">{{ ui('relationshipSection') }}</span><h2>{{ ui('kineticsAndThermodynamics') }}</h2></div><span>{{ ui('upToProfiles') }}</span></div>
          <div class="analytics-scatter-chart-shell" @click="openHoveredScatterPoint">
            <VChart class="analytics-chart analytics-chart-tall analytics-scatter-chart" :option="scatterOption" autoresize />
          </div>
        </article>
        <article class="analytics-panel">
          <div class="analytics-panel-heading"><div><span class="eyebrow">{{ ui('methodSection') }}</span><h2>{{ ui('levelsOfTheory') }}</h2></div><span>{{ ui('profiles') }}</span></div>
          <VChart class="analytics-chart analytics-chart-level" :option="levelOption" autoresize />
        </article>
        <article class="analytics-panel">
          <div class="analytics-panel-heading"><div><span class="eyebrow">{{ ui('conditionSection') }}</span><h2>{{ ui('temperatureConditions') }}</h2></div><span>{{ ui('profiles') }}</span></div>
          <VChart class="analytics-chart" :option="temperatureOption" autoresize />
        </article>
      </section>
    </template>
    <div v-else class="analytics-state">{{ ui('noProjectProfiles') }}</div>

    <ReactionAdvancedQueryModal
      :open="advancedQueryOpen"
      :project-id="currentProjectId"
      :initial-filters="filters"
      @close="advancedQueryOpen = false"
      @apply="applyAdvancedFilter"
    />
  </main>
</template>
