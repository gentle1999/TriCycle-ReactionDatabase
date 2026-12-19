<script setup lang="ts">
import { computed, shallowRef, watch } from "vue";
import VChart from "vue-echarts";
import { useRouter } from "vue-router";

import { shortId } from "@/format";
import { ui } from "@/i18n";
import type { MappedReactionThermodynamicStatistics } from "@/types";
import { histogramOption, levelOption, scatterOption, temperatureOption } from "./chartOptions";

const props = defineProps<{
  statistics: MappedReactionThermodynamicStatistics;
  projectId: string | null;
  scope: string | null;
}>();
const router = useRouter();
const hoveredHref = shallowRef<string | null>(null);
watch(() => props.statistics, () => { hoveredHref.value = null; });

const activationOption = computed(() => histogramOption(
  ui("activationFreeEnergyG"),
  props.statistics.activation_gibbs_free_energy_kcal_mol ?? [],
  "#a63e35",
));

const reactionOption = computed(() => histogramOption(
  ui("reactionFreeEnergyG"),
  props.statistics.reaction_gibbs_free_energy_kcal_mol ?? [],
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

// Resolve only the hovered point. Building a router link for every point in
// a large distribution used to dominate chart setup.
function scatterTooltip(params: unknown): string {
  const event: unknown = Array.isArray(params) ? params[0] : params;
  hoveredHref.value = null;
  if (!event || typeof event !== "object" || !("dataIndex" in event) || typeof event.dataIndex !== "number") return "";
  const point = props.statistics.scatter[event.dataIndex];
  if (!point) return "";
  const detailHref = router.resolve({
    name: "mapped-reaction-detail",
    params: { mappedReactionId: point.mapped_reaction_id },
    query: { scope: props.scope ?? undefined, project_id: point.project_id ?? props.projectId ?? undefined },
  }).href;
  hoveredHref.value = detailHref;
  const reaction = point.reaction_gibbs_free_energy_kcal_mol;
  const activation = point.activation_gibbs_free_energy_kcal_mol;
  return [
    '<div class="thermo-point-tooltip">',
    `<span class="thermo-point-tooltip-label">${ui("mappedReactionTitle")}</span>`,
    `<code>${escapeHtml(point.mapped_reaction_smiles)}</code>`,
    '<dl>',
    `<div><dt>ΔG</dt><dd>${reaction.toFixed(2)} kcal/mol</dd></div>`,
    `<div><dt>ΔG‡</dt><dd>${activation.toFixed(2)} kcal/mol</dd></div>`,
    `<div><dt>ID</dt><dd>${escapeHtml(shortId(point.mapped_reaction_id))}</dd></div>`,
    '</dl>',
    `<a href="${escapeHtml(detailHref)}">${ui("mappedReactionDetailsLink")}</a>`,
    '</div>',
  ].join("");
}

function openHoveredScatterPoint() {
  // The axis tooltip also selects nearby points between symbols.
  if (hoveredHref.value) void router.push(hoveredHref.value);
}

const scatter = computed(() => scatterOption(props.statistics.scatter ?? [], scatterTooltip));
const levels = computed(() => levelOption(props.statistics.level_of_theory ?? []));
const temperatures = computed(() => temperatureOption(props.statistics.temperature_kelvin ?? []));

function formatCoverage(value: number, denominator: number): string {
  if (!denominator) return ui("noData");
  return ui("ratioPercent", value, denominator, ((value / denominator) * 100).toFixed(1));
}
</script>

<template>
  <section class="analytics-kpis" :aria-label="ui('thermodynamicDataCoverage')">
    <div><span>{{ ui('mappedReactionTitle') }}</span><strong>{{ statistics.mapped_reaction_count }}</strong></div>
    <div><span>{{ ui('thermodynamicProfiles') }}</span><strong>{{ statistics.profile_count }}</strong></div>
    <div><span>{{ ui('withActivationEnergy') }}</span><strong>{{ formatCoverage(statistics.activation_profile_count, statistics.profile_count) }}</strong></div>
    <div><span>{{ ui('withReactionEnergy') }}</span><strong>{{ formatCoverage(statistics.reaction_profile_count, statistics.profile_count) }}</strong></div>
    <div><span>ΔG‡ + ΔG</span><strong>{{ formatCoverage(statistics.complete_profile_count, statistics.profile_count) }}</strong></div>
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
      <div class="analytics-scatter-chart-shell" @click="openHoveredScatterPoint" @mouseleave="hoveredHref = null">
        <VChart class="analytics-chart analytics-chart-tall analytics-scatter-chart" :option="scatter" autoresize />
      </div>
    </article>
    <article class="analytics-panel">
      <div class="analytics-panel-heading"><div><span class="eyebrow">{{ ui('methodSection') }}</span><h2>{{ ui('levelsOfTheory') }}</h2></div><span>{{ ui('profiles') }}</span></div>
      <VChart class="analytics-chart analytics-chart-level" :option="levels" autoresize />
    </article>
    <article class="analytics-panel">
      <div class="analytics-panel-heading"><div><span class="eyebrow">{{ ui('conditionSection') }}</span><h2>{{ ui('temperatureConditions') }}</h2></div><span>{{ ui('profiles') }}</span></div>
      <VChart class="analytics-chart" :option="temperatures" autoresize />
    </article>
  </section>
</template>
