<script setup lang="ts">
import { ui } from "@/i18n";
import { useQuery } from "@tanstack/vue-query";
import { computed } from "vue";

import { api } from "@/api";
import { catalogKey } from "@/catalogCache";
import type { CatalogScope } from "@/browseScope";

const props = defineProps<{
  projectId: string | null;
  scope?: CatalogScope | null;
  overview?: boolean;
}>();

const totals = useQuery({
  queryKey: computed(() => catalogKey("totals", props.projectId, props.scope)),
  enabled: computed(() => Boolean(props.scope || props.projectId)),
  queryFn: ({ signal, queryKey: [, , target] }) => {
    if (target.scope) return api.workspaceTotals({ scope: target.scope }, signal);
    if (target.projectId) return api.workspaceTotals({ projectId: target.projectId }, signal);
    throw new Error(ui("noBrowseScopeSelected"));
  },
  staleTime: 30_000,
});

const metrics = [
  ["reactions", "totalReactions"],
  ["mappedReactions", "totalMappings"],
  ["geometries", "totalGeometries"],
  ["artifacts", "totalFiles"],
  ["frames", "totalFrames"],
] as const;
const overviewMetrics = [["reactions", "logicalReactions"], ["frames", "calculationFrames"], ["artifacts", "rawFiles"]] as const;
</script>

<template>
  <section
    :class="overview ? 'project-facts' : 'metrics-band'"
    :aria-label="overview ? ui('projectStatistics') : scope ? ui('crossProjectOverview') : ui('currentProjectOverview')"
    :aria-busy="totals.isFetching.value"
  >
    <div v-for="[key, label] in overview ? overviewMetrics : metrics" :key="key">
      <span>{{ ui(label) }}</span>
      <strong>{{ totals.data.value?.[key] ?? (totals.isLoading.value ? "…" : "—") }}</strong>
    </div>
  </section>
  <div v-if="totals.isError.value" class="notice" role="alert">
    {{ totals.data.value ? ui('staleTotals') : ui('couldNotLoadTotals') }}
    <button type="button" class="text-button" :disabled="totals.isFetching.value" @click="totals.refetch()">{{ ui('retryTotals') }}</button>
  </div>
</template>
