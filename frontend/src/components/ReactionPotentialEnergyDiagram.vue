<script setup lang="ts">
import { ui } from "@/i18n";
import type { EChartsOption, LineSeriesOption } from "echarts";
import { LineChart } from "echarts/charts";
import { GridComponent, TooltipComponent } from "echarts/components";
import { use } from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import { computed, ref } from "vue";
import VChart from "vue-echarts";

import { formatReactionNumber } from "@/format";

use([LineChart, CanvasRenderer, GridComponent, TooltipComponent]);

export interface ReactionPotentialEnergyStageInput {
  id: string;
  label: string;
  energyHartree: number;
  relativeEnergy: number;
}

export interface ReactionPotentialEnergyProfile {
  id: string;
  number: number | null;
  pressureAtm: number | null;
  levelOfTheory: string | null;
  temperatureKelvin: number | null;
  stages: ReactionPotentialEnergyStageInput[];
  reactionEnergyKcalMol: number | null;
  forwardBarrierKcalMol: number | null;
  reverseBarrierKcalMol: number | null;
}

interface EnergyDatum {
  value: number;
  curveLabel: string;
  color: string;
  stageLabel: string;
  energyHartree: number;
}

const props = defineProps<{
  profiles: ReactionPotentialEnergyProfile[];
}>();

const palette = ["#a63e35", "#11746e", "#315c9a", "#8d6511", "#79429c", "#495b36"];
const symbols = ["circle", "diamond", "triangle", "rect"];
const selectedId = ref<string | null>(null);

const curves = computed(() => props.profiles.map((profile, index) => {
  const name = profile.number === null ? ui("nodeEnergies") : ui("profileNumber", String(profile.number).padStart(2, "0"));
  const color = palette[index % palette.length];
  const conditions = [
    profile.levelOfTheory,
    profile.temperatureKelvin === null ? null : `${formatReactionNumber(profile.temperatureKelvin)} K`,
    profile.pressureAtm === null ? null : `${formatReactionNumber(profile.pressureAtm)} atm`,
  ].filter(Boolean).join(" · ");
  return {
    profile, color, name, conditions, symbol: symbols[index % symbols.length], dashed: index % 2 === 1,
    data: profile.stages.map((stage): EnergyDatum => ({
      value: stage.relativeEnergy,
      curveLabel: name,
      color,
      stageLabel: stage.label,
      energyHartree: stage.energyHartree,
    })),
  };
}));
const selected = computed(() => curves.value.find((curve) => curve.profile.id === selectedId.value));
const visible = computed(() => selected.value ? [selected.value] : curves.value);
const stages = computed(() => props.profiles[0].stages);
const comparing = computed(() => visible.value.length > 1);

function signed(value: number | null): string {
  if (value === null || value === undefined) return "—";
  return `${value >= 0 ? "+" : ""}${formatReactionNumber(value)}`;
}

function isEnergyDatum(value: unknown): value is EnergyDatum {
  if (!value || typeof value !== "object") return false;
  const candidate = value as Partial<EnergyDatum>;
  return typeof candidate.value === "number"
    && typeof candidate.curveLabel === "string"
    && typeof candidate.color === "string"
    && typeof candidate.stageLabel === "string"
    && typeof candidate.energyHartree === "number";
}

function escapeHtml(value: string): string {
  return value.replace(/[&<>"']/g, (character) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  })[character] ?? character);
}

function datumFromParams(params: unknown): EnergyDatum | null {
  const candidate = Array.isArray(params) ? params[0] : params;
  if (!candidate || typeof candidate !== "object") return null;
  const data = (candidate as { data?: unknown }).data;
  return isEnergyDatum(data) ? data : null;
}

function tooltipFormatter(params: unknown): string {
  const points = (Array.isArray(params) ? params : [params]).map(datumFromParams).filter(isEnergyDatum);
  if (!points.length) return "";
  return [
    '<div class="potential-energy-tooltip">',
    `<strong>${escapeHtml(points[0].stageLabel)}</strong>`,
    ...points.map((datum) =>
      `<b style="color:${datum.color}">${escapeHtml(datum.curveLabel)}</b>`
      + `<span>ΔG ${signed(datum.value)} kcal/mol</span>`
      + `<span>G ${formatReactionNumber(datum.energyHartree)} Eh</span>`,
    ),
    "</div>",
  ].join("");
}

function labelFormatter(params: unknown): string {
  const datum = datumFromParams(params);
  if (!datum) return "";
  if (comparing.value) return `{relative|${signed(datum.value)}}`;
  return `{relative|${signed(datum.value)} kcal/mol}\n{absolute|G ${formatReactionNumber(datum.energyHartree)} Eh}`;
}

const energyScale = computed(() => {
  const values = visible.value.flatMap((curve) => curve.data.map((datum) => datum.value));
  const minimumValue = Math.min(0, ...values);
  const maximumValue = Math.max(0, ...values);
  const span = Math.max(maximumValue - minimumValue, 8);
  const padding = Math.max(span * 0.2, 4);
  return {
    minimum: Math.floor((minimumValue - padding) / 5) * 5,
    maximum: Math.ceil((maximumValue + padding) / 5) * 5,
  };
});

const chartOption = computed<EChartsOption>(() => ({
  animation: false,
  aria: {
    enabled: true,
    label: {
      description: ui("gibbsSurfaceFor", visible.value.map((curve) =>
        [curve.name, curve.conditions, ...curve.data.map((datum) => `${datum.stageLabel} ${signed(datum.value)} kcal/mol`)].join(", "),
      ).join(". ")),
    },
  },
  grid: { top: comparing.value ? 52 : 82, right: 18, bottom: 44, left: 36, containLabel: true },
  tooltip: {
    trigger: "axis",
    axisPointer: { type: "line", lineStyle: { color: "#aeb8b1" } },
    confine: true,
    renderMode: "html",
    className: "potential-energy-tooltip-shell",
    formatter: tooltipFormatter,
  },
  xAxis: {
    type: "category",
    boundaryGap: true,
    data: stages.value.map((stage) => stage.label),
    axisLine: { lineStyle: { color: "#aeb8b1" } },
    axisTick: { show: false },
    axisLabel: { color: "#18201c", fontSize: 12, fontWeight: 700, margin: 14 },
  },
  yAxis: {
    type: "value",
    name: "ΔG / kcal/mol",
    nameLocation: "middle",
    nameGap: 48,
    min: energyScale.value.minimum,
    max: energyScale.value.maximum,
    splitNumber: 5,
    nameTextStyle: { color: "#5b6861", fontSize: 11 },
    axisLabel: {
      color: "#5b6861",
      fontSize: 10,
      formatter: (value: number) => signed(value),
    },
    axisLine: { show: true, lineStyle: { color: "#aeb8b1" } },
    splitLine: { lineStyle: { color: "#d3d9d4", type: "dashed" } },
  },
  series: visible.value.map((curve): LineSeriesOption => ({
    id: curve.profile.id,
    name: curve.name,
    type: "line",
    data: curve.data.map((datum, stage) => {
      if (!comparing.value) return datum;
      // Each trace starts at zero. Put the two extrema on opposite sides
      // and keep every value available in the shared axis tooltip.
      const values = visible.value.map((item) => item.data[stage].value);
      const high = values.indexOf(Math.max(...values));
      const low = values.indexOf(Math.min(...values));
      const index = visible.value.indexOf(curve);
      return {
        ...datum,
        label: { show: index === high || index === low, position: index === high ? "top" : "bottom" },
      };
    }),
    smooth: 0.46,
    smoothMonotone: "x",
    symbol: curve.symbol,
    symbolSize: 11,
    showSymbol: true,
    lineStyle: { color: curve.color, width: 3, type: curve.dashed ? "dashed" : "solid" },
    itemStyle: { color: "#ffffff", borderColor: curve.color, borderWidth: 3 },
    emphasis: {
      scale: 1.25,
      itemStyle: { color: "#f3ead5", borderColor: "#946a19", borderWidth: 3 },
    },
    label: {
      show: true,
      position: "top",
      distance: comparing.value ? 8 : 14,
      formatter: labelFormatter,
      backgroundColor: "rgba(255, 255, 255, 0.96)",
      borderColor: "#d3d9d4",
      borderWidth: 1,
      borderRadius: 3,
      padding: [6, 8],
      rich: {
        relative: { color: curve.color, fontSize: 11, fontWeight: 700, lineHeight: 16 },
        absolute: { color: "#5b6861", fontSize: 10, fontFamily: "monospace", lineHeight: 15 },
      },
    },
    labelLayout: { hideOverlap: true, moveOverlap: "shiftY" },
  })),
}));
</script>

<template>
  <section class="reaction-potential-energy" aria-labelledby="reaction-potential-energy-title">
    <header class="reaction-potential-energy-header">
      <div>
        <span class="eyebrow">{{ ui('energySurface') }}</span>
        <h3 id="reaction-potential-energy-title">{{ ui('gibbsFreeEnergySurface') }}</h3>
      </div>
      <span class="reaction-potential-energy-context">
        <template v-if="curves.length === 1">{{ curves[0].conditions || curves[0].name }}</template>
        <template v-else>{{ ui('calculationProfiles', curves.length) }}</template>
        {{ ui('relativeToReactants') }}
      </span>
    </header>
    <div v-if="curves.length > 1" class="potential-profile-options" role="group" :aria-label="ui('energySurfaceProfiles')">
      <button type="button" :aria-pressed="!selected" @click="selectedId = null">{{ ui('compareProfiles') }}</button>
      <button v-for="curve in curves" :key="curve.profile.id" type="button"
        :aria-pressed="selected === curve" @click="selectedId = curve.profile.id">
        <span :style="{ color: curve.color }">
          <i class="potential-curve-key" :class="{ dashed: curve.dashed }" aria-hidden="true"></i>
          {{ curve.name }}
        </span>
        <code>{{ curve.conditions }}</code>
      </button>
    </div>
    <div class="reaction-potential-energy-chart" data-renderer="echarts-potential-energy">
      <VChart class="reaction-potential-energy-echart" :option="chartOption" :update-options="{ notMerge: true }" autoresize />
    </div>
    <div class="sr-only potential-stage-values" :aria-label="ui('energyAtEachNode')">
      <div v-for="(stage, index) in stages" :key="stage.id">
        <span class="potential-stage-label">{{ stage.label }}</span>
        <div v-for="curve in visible" :key="curve.profile.id">
          {{ curve.name }}
          <span class="potential-relative-label">{{ signed(curve.data[index].value) }} kcal/mol</span>
          <span class="potential-absolute-label">G {{ formatReactionNumber(curve.data[index].energyHartree) }} Eh</span>
        </div>
      </div>
    </div>
    <div class="reaction-potential-energy-metrics" aria-live="polite">
      <dl v-for="curve in visible" :key="curve.profile.id" :class="{ 'with-profile': curves.length > 1 }">
        <div v-if="curves.length > 1" class="potential-metric-profile" :style="{ color: curve.color }">
          <dt class="sr-only">{{ ui('energySurfaceProfiles') }}</dt>
          <dd><i class="potential-curve-key" :class="{ dashed: curve.dashed }" aria-hidden="true"></i>{{ curve.name }}</dd>
        </div>
        <div><dt>{{ ui('forwardActivationFreeEnergy') }}</dt><dd>{{ signed(curve.profile.forwardBarrierKcalMol) }} <small>kcal/mol</small></dd></div>
        <div><dt>{{ ui('reverseActivationFreeEnergy') }}</dt><dd>{{ signed(curve.profile.reverseBarrierKcalMol) }} <small>kcal/mol</small></dd></div>
        <div><dt>{{ ui('reactionFreeEnergy') }}</dt><dd>{{ signed(curve.profile.reactionEnergyKcalMol) }} <small>kcal/mol</small></dd></div>
      </dl>
    </div>
    <p class="reaction-potential-energy-caption">{{ ui(curves[0].profile.number === null ? 'nodeEnergyHelp' : 'gibbsCurveHelp') }}</p>
  </section>
</template>
