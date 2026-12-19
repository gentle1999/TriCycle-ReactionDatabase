import type { EChartsOption } from "echarts";
import { BarChart, ScatterChart } from "echarts/charts";
import { GridComponent, MarkLineComponent, TooltipComponent } from "echarts/components";
import { use } from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";

import { ui } from "@/i18n";
import type { ThermodynamicDistributionBin, ThermodynamicDistributionCategory, ThermodynamicScatterPoint } from "@/types";

use([BarChart, ScatterChart, CanvasRenderer, GridComponent, MarkLineComponent, TooltipComponent]);

export function histogramOption(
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

export function scatterOption(points: ThermodynamicScatterPoint[], tooltip: (params: unknown) => string): EChartsOption {
  let minimum = Infinity;
  let maximum = -Infinity;
  const data = points.map(point => {
    const x = point.reaction_gibbs_free_energy_kcal_mol;
    const y = point.activation_gibbs_free_energy_kcal_mol;
    minimum = Math.min(minimum, x, y);
    maximum = Math.max(maximum, x, y);
    return [x, y];
  });
  if (!data.length) minimum = maximum = 0;
  // Use the same scale on both axes so the ΔG‡ = ΔG reference stays meaningful.
  const span = maximum - minimum;
  const padding = span > 0 ? span * 0.08 : Math.max(Math.abs(minimum) * 0.08, 1);
  const referenceMinimum = Math.floor(minimum - padding);
  const referenceMaximum = Math.ceil(maximum + padding);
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
      formatter: tooltip,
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
      data,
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
}

export function levelOption(levels: ThermodynamicDistributionCategory[]): EChartsOption {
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
}

export function temperatureOption(temperatures: ThermodynamicDistributionCategory[]): EChartsOption {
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
}
