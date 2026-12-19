<script setup lang="ts">
import { Download, RefreshCw } from "@lucide/vue";
import { useQuery } from "@tanstack/vue-query";
import { computed, shallowRef } from "vue";
import { useRoute, useRouter } from "vue-router";

import { api, triggerBlobDownload } from "@/api";
import { catalogKey } from "@/catalogCache";
import { filterLocation, invalidFilterMessage, reactionControlQuery, reactionControls, readFilter } from "@/catalogFilterUrl";
import StatisticsFilters from "@/components/statistics/StatisticsFilters.vue";
import ThermodynamicCharts from "@/components/statistics/ThermodynamicCharts.vue";
import { useProjectContext } from "@/composables/useProjectContext";
import { ui, useMessage } from "@/i18n";
import type { ReactionQueryFilters } from "@/reactionQuery";

const route = useRoute();
const router = useRouter();
const project = useProjectContext();
const { catalogProjectId: projectId, catalogScope, currentProject, browseScope, scopeLabel, organizationId } = project;
const canDownload = computed(() => browseScope.value
  ? project.scopedProjects.value.some(p => p.permissions.includes("artifact:download"))
  : project.can("artifact:download"));
const downloading = shallowRef(false);
const downloadError = useMessage("");
const expression = computed(() => readFilter(route, "reaction"));
const filters = computed<ReactionQueryFilters>(() => ({
  ...reactionControls(route.query),
  reactionSmarts: typeof route.query.reaction_smarts === "string" ? route.query.reaction_smarts : undefined,
  filterExpression: expression.value ?? undefined,
}));
const appliedFilters = computed(() => ({ ...filters.value, projectId: projectId.value ?? undefined }));
const enabled = computed(() => expression.value !== null && Boolean(browseScope.value || projectId.value));
const statistics = useQuery(computed(() => {
  const params = appliedFilters.value;
  const scope = browseScope.value;
  const organization = organizationId.value;
  return {
    queryKey: catalogKey("statistics", projectId.value, catalogScope.value, params),
    queryFn: ({ signal }: { signal: AbortSignal }) => scope
      ? api.workspaceStatistics(params, organization, signal)
      : api.mappedReactionThermodynamicStatistics(params, signal),
    enabled: enabled.value,
    staleTime: 60_000,
  };
}));

const errorMessage = computed(() => {
  if (expression.value === null) return invalidFilterMessage();
  if (downloadError.value) return downloadError.value;
  return statistics.error.value instanceof Error ? statistics.error.value.message : "";
});

function applyFilters({ reactionSmarts, filterExpression, ...controls }: ReactionQueryFilters) {
  downloadError.value = "";
  void router.push(filterLocation(route, {
    ...reactionControlQuery(controls),
    reaction_smarts: reactionSmarts || undefined,
  }, filterExpression));
}

async function downloadExport() {
  if (!enabled.value || !canDownload.value || downloading.value) return;
  downloading.value = true;
  downloadError.value = "";
  const slug = currentProject.value?.project_slug ?? "project";
  try {
    const blob = browseScope.value
      ? await api.workspaceExport(appliedFilters.value, organizationId.value)
      : await api.mappedReactionThermodynamicExport(appliedFilters.value);
    triggerBlobDownload(blob, `mapped-reaction-thermodynamics-${slug}.csv`);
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
        <p>{{ browseScope ? scopeLabel : currentProject?.project_name ?? ui('currentProject') }} {{ ui('statisticsScope') }}</p>
      </div>
      <button v-if="canDownload" class="command-button" type="button" :disabled="!enabled || downloading" @click="downloadExport">
        <Download :size="15" aria-hidden="true" />
        <span>{{ downloading ? ui('exportingLabel') : ui('exportResultsAsCsv') }}</span>
      </button>
    </section>

    <StatisticsFilters
      :filters="filters"
      :scope="catalogScope"
      :project-id="projectId"
      :updating="statistics.isFetching.value && !statistics.isLoading.value"
      @apply="applyFilters"
    />

    <div v-if="errorMessage" class="notice analytics-notice" role="alert">{{ errorMessage }}</div>
    <div v-else-if="statistics.isLoading.value" class="analytics-state">
      <RefreshCw :size="18" class="is-spinning" aria-hidden="true" />
      <span>{{ ui('calculatingStatistics') }}</span>
    </div>
    <ThermodynamicCharts
      v-else-if="statistics.data.value"
      :statistics="statistics.data.value"
      :project-id="projectId"
      :scope="browseScope"
    />
    <div v-else class="analytics-state">{{ ui('noProjectProfiles') }}</div>
  </main>
</template>

<style src="@/styles/statistics.css"></style>
