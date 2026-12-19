<script setup lang="ts">
import { CircleHelp, ListFilter, LoaderCircle, RotateCcw, Search, UploadCloud, X } from "@lucide/vue";
import { computed, shallowRef, watch } from "vue";
import { RouterLink, useRoute } from "vue-router";

import { artifactFilterText, emptyArtifactFilters, parseArtifactSearch, type ArtifactFilterValues } from "@/artifactFilters";
import ArtifactAdvancedQueryModal from "@/components/ArtifactAdvancedQueryModal.vue";
import QueryValidationIndicator from "@/components/QueryValidationIndicator.vue";
import { useProjectContext } from "@/composables/useProjectContext";
import { useSession } from "@/composables/useSession";
import { ui } from "@/i18n";

const props = defineProps<{ filters: ArtifactFilterValues; querying: boolean; total: number; count: number }>();
const emit = defineEmits<{ apply: [filters: ArtifactFilterValues] }>();
const route = useRoute();
const { catalogProjectId: projectId, catalogScope: scope, scopedProjects } = useProjectContext();
const { isAuthenticated, can } = useSession();
const canUpload = computed(() => scope.value
  ? scopedProjects.value.some(project => can(project.project_id, "artifact:upload"))
  : can(projectId.value, "artifact:upload"));
const filterText = shallowRef(artifactFilterText(props.filters));
const advancedQueryOpen = shallowRef(false);
const advancedConditionCount = computed(() => Object.values(props.filters).filter(Boolean).length);
const search = computed(() => parseArtifactSearch(filterText.value));
const quickValidation = computed(() => {
  const result = search.value;
  if (result.error) return { status: "invalid", message: ui(result.error) } as const;
  if (result.filters.artifactId) return { status: "valid", message: ui("validFileId") } as const;
  if (result.filters.contentSha256) return { status: "valid", message: ui("validSha") } as const;
  return { status: "idle", message: result.filters.originalFilenameContains ? ui("textMatchesPartOfTheFilename") : "" } as const;
});

watch(() => artifactFilterText(props.filters), value => { filterText.value = value; });

function applyFilters() {
  if (search.value.filters) emit("apply", search.value.filters);
}

function applyAdvancedFilters(filters: ArtifactFilterValues) {
  advancedQueryOpen.value = false;
  filterText.value = artifactFilterText(filters);
  emit("apply", filters);
}

function clearFilters() {
  applyAdvancedFilters(emptyArtifactFilters());
}
</script>

<template>
  <aside class="artifact-filter-sidebar">
    <header class="panel-heading">
      <span class="eyebrow">{{ ui('immutableArtifact') }}</span>
      <h1 id="artifact-view-title">{{ ui('rawFiles') }}</h1>
      <p>{{ ui('searchByFileIdShaOrName') }}</p>
    </header>

    <form class="artifact-filter-form" :aria-label="ui('fileFilters')" @submit.prevent="applyFilters">
      <label class="search-field" :class="`is-validation-${quickValidation.status}`">
        <Search :size="15" aria-hidden="true" />
        <span class="sr-only">{{ ui('filterByFileIdShaOrName') }}</span>
        <input v-model="filterText" type="search" :placeholder="ui('fileIdShaOrName')" :aria-label="ui('filterByFileIdShaOrName')" :aria-invalid="quickValidation.status === 'invalid'">
        <QueryValidationIndicator :status="quickValidation.status" :message="quickValidation.message" />
      </label>
      <div class="filter-actions">
        <button class="command-button" type="submit" :disabled="querying"><LoaderCircle v-if="querying" class="is-spinning" :size="15" aria-hidden="true" /><Search v-else :size="15" aria-hidden="true" />{{ querying ? ui('searching') : ui('search') }}</button>
        <button class="command-button command-button-muted" type="button" @click="advancedQueryOpen = true"><ListFilter :size="15" aria-hidden="true" />{{ ui('advancedFilters') }}</button>
        <RouterLink class="icon-button" :to="{ name: 'artifact-query-help' }" :title="ui('fileSearchHelp')" :aria-label="ui('fileSearchHelp')"><CircleHelp :size="16" aria-hidden="true" /></RouterLink>
        <button class="icon-button" type="button" :title="ui('clearFileFilters')" :aria-label="ui('clearFileFilters')" @click="clearFilters"><RotateCcw :size="15" aria-hidden="true" /></button>
      </div>
    </form>
    <div v-if="advancedConditionCount" class="advanced-query-active">
      <span>{{ ui('activeFilters') }}</span><strong>{{ ui('conditions', advancedConditionCount) }}</strong>
      <button class="icon-button" type="button" :title="ui('clearArtifactSearch')" :aria-label="ui('clearArtifactSearch')" @click="clearFilters"><X :size="14" aria-hidden="true" /></button>
    </div>
    <div class="filter-result-count"><strong>{{ total >= 0 ? total : count }}</strong><span>{{ total >= 0 ? ui('matchingFiles') : ui('filesOnThisPage') }}</span></div>
    <div v-if="canUpload || (isAuthenticated && scope)" class="artifact-upload-toolbar">
      <RouterLink class="command-button" :to="{ name: 'uploads', query: { scope: route.query.scope, project_id: projectId ?? undefined } }">
        <UploadCloud :size="16" aria-hidden="true" />{{ canUpload ? ui('batchUpload') : ui('uploadJobs') }}
      </RouterLink>
    </div>
  </aside>

  <ArtifactAdvancedQueryModal :open="advancedQueryOpen" :initial-filters="filters"
    @close="advancedQueryOpen = false" @apply="applyAdvancedFilters" />
</template>
