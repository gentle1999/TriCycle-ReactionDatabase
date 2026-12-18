<script setup lang="ts">
import { ui, currentLocale, useMessage } from "@/i18n";
import { Download, RefreshCw } from "@lucide/vue";
import { computed, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { useQuery } from "@tanstack/vue-query";

import { api, apiUrl, downloadCalculationInfo } from "@/api";
import { REACTION_QUERY_EXAMPLE } from "@/reactionQuery";
import { useProjectContext } from "@/composables/useProjectContext";
import type { UnitsTsDatasetExportCreated, UnitsTsDatasetExportStatus } from "@/types";

const router = useRouter();
const route = useRoute();
const projectContext = useProjectContext();
const currentProjectId = projectContext.currentProjectId;
const currentProject = projectContext.currentProject;
const canDownloadProjectData = computed(() => projectContext.can("artifact:download"));
const canDownloadScope = computed(() => projectContext.browseScope.value
  ? projectContext.scopedProjects.value.some(p => p.permissions.includes("artifact:download"))
  : canDownloadProjectData.value);
function exportMetadata(dataset: "files" | "frames") {
  if (!canDownloadScope.value) return;
  downloadCalculationInfo({
    dataset, selection: "scope", organizationId: projectContext.organizationId.value,
    projectId: projectContext.browseScope.value ? undefined : currentProjectId.value ?? undefined,
  });
}
function workspaceJsonlUrl(dataset: string) {
  const params = new URLSearchParams(projectContext.organizationId.value ? {organization_id: projectContext.organizationId.value} : {});
  return apiUrl(`/api/workspace/export/${dataset}.jsonl?${params}`);
}
const geometryJsonlUrl = computed(() => {
  if (projectContext.browseScope.value) return workspaceJsonlUrl("geometries");
  const projectId = currentProjectId.value;
  if (!projectId) return "";
  const query = new URLSearchParams({ project_id: projectId });
  return apiUrl(`/api/mapped-reactions/transition-state-geometries/export.jsonl?${query}`);
});
const unitsJsonlUrl = computed(() => {
  if (projectContext.browseScope.value) return workspaceJsonlUrl("units");
  const projectId = currentProjectId.value;
  if (!projectId) return "";
  const query = new URLSearchParams({ project_id: projectId });
  return apiUrl(`/api/units-ts-datasets/export.jsonl?${query}`);
});
const csvDownloading = ref(false);
const csvError = useMessage("");
const reactionSmarts = ref("");
const requireActivationEnergy = ref(true);
const requireReactionEnergy = ref(true);
const unitsStartingProjectIds = ref<Set<string>>(new Set());
const unitsCreateErrorsByProject = ref<Record<string, string>>({});
const unitsJobsByProject = ref<Record<string, UnitsTsDatasetExportCreated>>({});
const unitsJob = computed(() => {
  const projectId = currentProjectId.value;
  return projectId ? unitsJobsByProject.value[projectId] ?? null : null;
});
const unitsStarting = computed(() => (
  currentProjectId.value !== null
  && unitsStartingProjectIds.value.has(currentProjectId.value)
));
const unitsCreateError = computed(() => (
  currentProjectId.value
    ? unitsCreateErrorsByProject.value[currentProjectId.value] ?? ""
    : ""
));
const unitsJobProjectName = computed(() => (
  projectContext.projects.value.find((project) => project.project_id === unitsJob.value?.project_id)?.project_name
  ?? unitsJob.value?.project_id
  ?? "—"
));

const unitsStatusQuery = useQuery<UnitsTsDatasetExportStatus>({
  queryKey: computed(() => [
    "units-ts-dataset-export",
    currentProjectId.value,
    unitsJob.value?.job_id ?? null,
  ]),
  queryFn: ({ signal }) => {
    const jobId = unitsJob.value?.job_id;
    if (!jobId) throw new Error(ui("noActiveUnitsExportJob"));
    return api.unitsTsDatasetExportStatus(jobId, signal);
  },
  enabled: computed(() => unitsJob.value !== null),
  refetchInterval: (query) => {
    const status = query.state.data?.status ?? unitsJob.value?.status;
    return status === "pending" || status === "processing" ? 2_000 : false;
  },
});

const unitsStatus = computed(() => {
  const job = unitsJob.value;
  if (!job) return null;
  const status = unitsStatusQuery.data.value;
  return status?.job_id === job.job_id ? status : job;
});
const unitsStatusError = computed(() => (
  unitsJob.value ? unitsStatusQuery.error.value : null
));
const unitsStatusLabel = computed(() => {
  switch (unitsStatus.value?.status) {
    case "pending": return ui("queuedLabel");
    case "processing": return ui("generatingLabel");
    case "completed": return ui("completed");
    case "failed": return ui("failed");
    case "expired": return ui("expired");
    default: return ui("notStarted");
  }
});
const unitsStatusClass = computed(() => `is-${unitsStatus.value?.status ?? "idle"}`);
const skipReasons = computed(() => Object.entries(unitsStatus.value?.skip_reasons ?? {}));
const unitsCanStart = computed(() => (
  currentProjectId.value !== null
  && canDownloadProjectData.value
  && !unitsStarting.value
  && unitsStatus.value?.status !== "pending"
  && unitsStatus.value?.status !== "processing"
));

function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.rel = "noopener";
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1_000);
}

async function downloadEnergyTimeCsv(): Promise<void> {
  const projectId = currentProjectId.value;
  if (!canDownloadScope.value || (!projectId && !projectContext.browseScope.value) || csvDownloading.value) return;
  const projectSlug = currentProject.value?.project_slug ?? projectId?.slice(0, 8) ?? "workspace";
  csvDownloading.value = true;
  csvError.value = "";
  try {
    const options = {
      reactionSmarts: reactionSmarts.value,
      hasActivationGibbsFreeEnergy: requireActivationEnergy.value,
      hasReactionGibbsFreeEnergy: requireReactionEnergy.value,
    };
    const blob = projectContext.browseScope.value
      ? await api.workspaceExport(options, projectContext.organizationId.value)
      : await api.mappedReactionEnergyTimeExport({...options, projectId: projectId!});
    saveBlob(blob, `mapped-reaction-energy-time-${projectSlug}.csv`);
  } catch (error) {
    csvError.value = () => error instanceof Error ? error.message : ui("csvExportFailed");
  } finally {
    csvDownloading.value = false;
  }
}

async function startUnitsExport(): Promise<void> {
  const projectId = currentProjectId.value;
  if (
    !projectId
    || !canDownloadProjectData.value
    || unitsStartingProjectIds.value.has(projectId)
  ) return;
  unitsStartingProjectIds.value = new Set(unitsStartingProjectIds.value).add(projectId);
  unitsCreateErrorsByProject.value = {
    ...unitsCreateErrorsByProject.value,
    [projectId]: "",
  };
  try {
    const job = await api.createUnitsTsDatasetExport(projectId);
    unitsJobsByProject.value = {
      ...unitsJobsByProject.value,
      [projectId]: job,
    };
  } catch (error) {
    unitsCreateErrorsByProject.value = {
      ...unitsCreateErrorsByProject.value,
      [projectId]: error instanceof Error ? error.message : ui("couldNotCreateTheUnitsDatasetJob"),
    };
  } finally {
    const starting = new Set(unitsStartingProjectIds.value);
    starting.delete(projectId);
    unitsStartingProjectIds.value = starting;
  }
}

function formatDate(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString(currentLocale());
}
</script>

<template>
  <main class="exports-page" aria-labelledby="exports-page-title">
    <header class="page-heading exports-heading">
      <span class="eyebrow">{{ ui('exportSection') }}</span>
      <h1 id="exports-page-title">{{ ui('dataExports') }}</h1>
      <p>{{ ui('exportIntro') }}</p>
    </header>

    <label v-if="projectContext.browseScope.value">{{ ui('projectExportJobs') }}
      <select :value="currentProjectId ?? ''" @change="router.push({query: {...route.query, project_id: ($event.target as HTMLSelectElement).value || undefined}})">
        <option value="">{{ ui('selectTargetProject') }}</option>
        <option v-for="p in projectContext.scopedProjects.value.filter(p => p.permissions.includes('artifact:download'))" :key="p.project_id" :value="p.project_id">{{ p.project_name }}</option>
      </select>
    </label>
    <section class="export-card-grid" :aria-label="ui('availableExports')">
      <article class="export-card" aria-labelledby="calculation-export-title">
        <header class="export-card-heading">
          <div>
            <span class="eyebrow">ArtifactFile · CalculationFrame</span>
            <h2 id="calculation-export-title">{{ ui("calculationMetadata") }}</h2>
          </div>
          <span class="export-format">JSONL</span>
        </header>
        <p class="export-card-description">{{ ui("metadataScopeHelp") }}</p>
        <dl class="export-spec-list">
          <div><dt>{{ ui("browseScope") }}</dt><dd>{{ projectContext.browseScope.value ? projectContext.scopeLabel.value : currentProject?.project_name ?? ui("noProjectSelected") }}</dd></div>
        </dl>
        <p class="export-card-description">{{ ui("metadataFileHelp") }}</p>
        <button class="command-button export-action" type="button" :disabled="!canDownloadScope" @click="exportMetadata('files')">
          <Download :size="15" aria-hidden="true" />{{ ui("exportFileInfo") }}
        </button>
        <p class="export-card-description">{{ ui("metadataFrameHelp") }}</p>
        <button class="command-button export-action" type="button" :disabled="!canDownloadScope" @click="exportMetadata('frames')">
          <Download :size="15" aria-hidden="true" />{{ ui("exportFrameInfo") }}
        </button>
        <p class="export-input-help">{{ ui("metadataDownloadHint") }}</p>
        <p v-if="!canDownloadScope" class="export-message is-muted">{{ ui("noDownloadPermission") }}</p>
      </article>

      <article class="export-card" aria-labelledby="energy-export-title">
        <header class="export-card-heading">
          <div>
            <span class="eyebrow">{{ ui('mappedThermodynamics') }}</span>
            <h2 id="energy-export-title">{{ ui('exportEnergies') }}</h2>
          </div>
          <span class="export-format">CSV</span>
        </header>
        <p class="export-card-description">{{ ui('exportEnergiesHelp') }}</p>
        <p class="export-input-help">{{ ui('cpuTimeMethod') }}</p>

        <dl class="export-spec-list">
          <div><dt>{{ ui('browseScope') }}</dt><dd>{{ projectContext.browseScope.value ? projectContext.scopeLabel.value : currentProject?.project_name ?? ui('noProjectSelected') }}<code v-if="currentProjectId && !projectContext.browseScope.value">{{ currentProjectId }}</code></dd></div>
          <div><dt>{{ ui('dataCriteria') }}</dt><dd>{{ ui('cleanedRecordsOnly') }}</dd></div>
          <div><dt>{{ ui('units') }}</dt><dd>{{ ui('energyInKcalMolCpuTimeIn') }}</dd></div>
        </dl>

        <label class="export-input-label">
          <span>{{ ui('reactionSmartsOptional') }}</span>
          <textarea v-model="reactionSmarts" rows="3" :placeholder="ui('optionalSmartsHint')" />
        </label>
        <p class="export-input-help">
          {{ ui('mappingFilterScope') }}
          <button v-if="!reactionSmarts" type="button" class="text-button" @click="reactionSmarts = REACTION_QUERY_EXAMPLE">{{ ui('insertReactionExample') }}</button>
        </p>
        <div class="export-option-list" :aria-label="ui('energyFilters')">
          <label><input v-model="requireActivationEnergy" type="checkbox" />{{ ui('requireActivationGibbsFreeEnergy') }}</label>
          <label><input v-model="requireReactionEnergy" type="checkbox" />{{ ui('requireReactionGibbsFreeEnergy') }}</label>
        </div>

        <p v-if="!currentProjectId && !projectContext.browseScope.value" class="export-message is-muted">{{ ui('selectAProjectAtTheTopOf') }}</p>
        <div v-if="csvError" class="export-message is-error" role="alert">{{ csvError }}</div>
        <button class="command-button export-action" type="button" :disabled="!canDownloadScope || csvDownloading || (!currentProjectId && !projectContext.browseScope.value)" @click="downloadEnergyTimeCsv">
          <Download :size="15" aria-hidden="true" />
          {{ csvDownloading ? ui('exporting') : ui('downloadCsv') }}
        </button>
      </article>

      <article class="export-card" aria-labelledby="units-export-title">
        <header class="export-card-heading">
          <div>
            <span class="eyebrow">{{ ui('unitsTs') }}</span>
            <h2 id="units-export-title">{{ ui('transitionStateGeometryDataset') }}</h2>
          </div>
          <span class="export-format">NPY</span>
        </header>
        <p class="export-card-description">{{ ui('generateAnNpyFileInTheBackground') }}</p>

        <dl class="export-spec-list">
          <div><dt>{{ ui('currentProject') }}</dt><dd>{{ currentProject?.project_name ?? ui('noProjectSelected') }}<code v-if="currentProjectId">{{ currentProjectId }}</code></dd></div>
          <div><dt>{{ ui('accessRequirements') }}</dt><dd>{{ ui('downloadPermissionRequired') }}</dd></div>
          <div><dt>{{ ui('fileFormat') }}</dt><dd>{{ ui('unitsDatasetFormat') }}</dd></div>
        </dl>

        <p v-if="!currentProjectId" class="export-message is-muted">{{ ui('selectAProjectAtTheTopOf') }}</p>
        <p v-else-if="!canDownloadProjectData" class="export-message is-muted">{{ ui('noDownloadPermission') }}</p>
        <div v-if="unitsCreateError" class="export-message is-error" role="alert">{{ unitsCreateError }}</div>
        <div v-if="unitsStatusError" class="export-message is-error" role="alert">
          {{ ui('statusRequestFailed') }}{{ unitsStatusError instanceof Error ? unitsStatusError.message : ui('requestFailed') }}
          <button class="text-button" type="button" @click="unitsStatusQuery.refetch()">{{ ui('retryQuery') }}</button>
        </div>

        <div v-if="unitsStatus" class="export-job-state" aria-live="polite">
          <div class="export-job-heading">
            <span>{{ ui('jobStatus') }}</span>
            <span class="export-status" :class="unitsStatusClass">{{ unitsStatusLabel }}</span>
          </div>
          <dl class="export-job-metrics">
            <div><dt>{{ ui('jobProject') }}</dt><dd>{{ unitsJobProjectName }}</dd></div>
            <div><dt>{{ ui('samples') }}</dt><dd>{{ unitsStatus.sample_count }}</dd></div>
            <div><dt>{{ ui('skipped') }}</dt><dd>{{ unitsStatus.skipped_count }}</dd></div>
            <div><dt>{{ ui('submitted') }}</dt><dd>{{ formatDate(unitsStatus.requested_at) }}</dd></div>
          </dl>
          <p v-if="unitsStatus.status === 'failed'" class="export-message is-error">{{ unitsStatus.error_message || ui('exportJobFailed') }}</p>
          <div v-if="skipReasons.length" class="export-skip-reasons">
            <strong>{{ ui('reasonsForSkipping') }}</strong>
            <ul><li v-for="[reason, count] in skipReasons" :key="reason"><code>{{ reason }}</code><span>{{ count }}</span></li></ul>
          </div>
          <a
            v-if="unitsStatus.status === 'completed' && unitsJob?.download_url"
            class="command-button export-action"
            :href="unitsJob.download_url"
          >
            <Download :size="15" aria-hidden="true" />{{ ui('downloadNpy') }}
          </a>
          <p v-if="unitsStatus.status === 'completed'" class="export-expiry">{{ ui('downloadLinkValidUntil', formatDate(unitsStatus.expires_at)) }}</p>
        </div>

        <a
          v-if="canDownloadScope"
          class="command-button export-action"
          :href="unitsJsonlUrl"
        >
          <Download :size="15" aria-hidden="true" />{{ ui('streamUnitsJsonl') }}
        </a>
        <p class="export-input-help">{{ ui('unitsJsonlHelp') }}</p>

        <button class="command-button export-action" type="button" :disabled="!unitsCanStart" @click="startUnitsExport">
          <RefreshCw v-if="unitsStarting || unitsStatus?.status === 'pending' || unitsStatus?.status === 'processing'" class="is-spinning" :size="15" aria-hidden="true" />
          <Download v-else :size="15" aria-hidden="true" />
          {{ unitsStarting ? ui('submittingLabel') : unitsStatus?.status === "pending" || unitsStatus?.status === "processing" ? ui('generatingInBackground') : ui('generateNpyDataset') }}
        </button>
      </article>

      <article class="export-card" aria-labelledby="geometry-jsonl-export-title">
        <header class="export-card-heading">
          <div>
            <span class="eyebrow">{{ ui('mappedTs') }}</span>
            <h2 id="geometry-jsonl-export-title">{{ ui('mappedReactionsAndTsGeometries') }}</h2>
          </div>
          <span class="export-format">JSONL</span>
        </header>
        <p class="export-card-description">{{ ui('streamJsonlHelp') }}</p>

        <dl class="export-spec-list">
          <div><dt>{{ ui('browseScope') }}</dt><dd>{{ projectContext.browseScope.value ? projectContext.scopeLabel.value : currentProject?.project_name ?? ui('noProjectSelected') }}<code v-if="currentProjectId && !projectContext.browseScope.value">{{ currentProjectId }}</code></dd></div>
          <div><dt>{{ ui('dataCriteria') }}</dt><dd>{{ ui('verifiedTsOnly') }}</dd></div>
          <div><dt>{{ ui('coordinateUnits') }}</dt><dd>{{ ui('angstromsOrderedByAtomMapNumber') }}</dd></div>
        </dl>

        <p v-if="!currentProjectId && !projectContext.browseScope.value" class="export-message is-muted">{{ ui('selectAProjectAtTheTopOf') }}</p>
        <p v-else-if="!canDownloadScope" class="export-message is-muted">{{ ui('noDownloadPermission') }}</p>
        <a
          v-else
          class="command-button export-action"
          :href="geometryJsonlUrl"
        >
          <Download :size="15" aria-hidden="true" />{{ ui('streamJsonl') }}
        </a>
      </article>
    </section>
  </main>
</template>
