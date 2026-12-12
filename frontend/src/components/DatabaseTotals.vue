<script setup lang="ts">
import { useQuery } from "@tanstack/vue-query";
import { computed } from "vue";

import { api } from "@/api";
import type { CatalogScope } from "@/browseScope";

const props = defineProps<{
  projectId: string | null;
  scope?: CatalogScope | null;
  overview?: boolean;
}>();

// A preview's owning project must not narrow the cross-project totals.
const target = computed(() => {
  if (props.scope) return { scope: props.scope.scope };
  return props.projectId ? { projectId: props.projectId } : null;
});
const totals = useQuery({
  queryKey: computed(() => ["catalog", "totals", {
    projectId: props.scope ? null : props.projectId, scope: props.scope?.key,
  }]),
  enabled: computed(() => target.value !== null),
  queryFn: ({ signal }) => {
    if (!target.value) throw new Error("未选择浏览范围");
    return api.workspaceTotals(target.value, signal);
  },
  staleTime: 30_000,
});

const metrics = [
  ["reactions", "逻辑反应总数"],
  ["mappedReactions", "映射方案总数"],
  ["geometries", "几何构象总数"],
  ["artifacts", "原始文件总数"],
  ["frames", "计算帧总数"],
] as const;
const overviewMetrics = [["reactions", "逻辑反应"], ["frames", "计算帧"], ["artifacts", "原始文件"]] as const;
</script>

<template>
  <section
    :class="overview ? 'project-facts' : 'metrics-band'"
    :aria-label="overview ? '项目统计' : scope ? '跨项目数据库概览' : '当前项目数据库概览'"
    :aria-busy="totals.isFetching.value"
  >
    <div v-for="[key, label] in overview ? overviewMetrics : metrics" :key="key">
      <span>{{ label }}</span>
      <strong>{{ totals.data.value?.[key] ?? (totals.isLoading.value ? "…" : "—") }}</strong>
    </div>
  </section>
  <div v-if="totals.isError.value" class="notice" role="alert">
    {{ totals.data.value ? "统计更新失败，仍显示上次结果。" : "统计加载失败。" }}
    <button type="button" class="text-button" :disabled="totals.isFetching.value" @click="totals.refetch()">重试统计</button>
  </div>
</template>
