<script setup lang="ts">
import { LoaderCircle } from "@lucide/vue";

import CatalogWorkspace from "@/components/CatalogWorkspace.vue";
import PaginationControls from "@/components/PaginationControls.vue";
import ArtifactFilters from "@/components/artifacts/ArtifactFilters.vue";
import ArtifactTable from "@/components/artifacts/ArtifactTable.vue";
import { useArtifactCatalog } from "@/composables/useArtifactCatalog";
import { ui } from "@/i18n";
import { CATALOG_PAGE_SIZE_MAX } from "@/pagination";

const {
  artifacts, page, loading, querying, error,
  filters, applyFilters, sort, updateSort, pageSize, jumpPage, updatePageSize,
} = useArtifactCatalog();
</script>

<template>
  <CatalogWorkspace :error="error">
    <section class="artifact-browser" aria-labelledby="artifact-view-title">
      <ArtifactFilters :filters="filters" :querying="querying" :total="page.total"
        :count="artifacts.length" @apply="applyFilters" />
      <section class="artifact-results" aria-labelledby="artifact-results-title" :aria-busy="querying">
        <header class="catalog-results-header artifact-results-header">
          <div>
            <span class="eyebrow">{{ ui('artifactSection') }}</span>
            <h2 id="artifact-results-title">{{ ui('fileCatalog') }}</h2>
          </div>
          <div class="catalog-header-actions">
            <PaginationControls :page="page" :page-size="pageSize" :max-page-size="CATALOG_PAGE_SIZE_MAX" :label="ui('filePagesTop')" @jump="jumpPage" @page-size-change="updatePageSize" />
          </div>
        </header>
        <div class="catalog-query-status-slot" aria-live="polite">
          <div v-if="querying" class="catalog-query-status" role="status"><LoaderCircle class="is-spinning" :size="16" aria-hidden="true" /><span>{{ artifacts.length ? ui('searchingShowingPreviousResults') : ui('loadingFilteredResults') }}</span></div>
        </div>

        <ArtifactTable
          :artifacts="artifacts"
          :loading="loading"
          :sort="sort"
          @update-sort="updateSort"
          @deleted="jumpPage(0, true)"
        />
        <PaginationControls :page="page" :page-size="pageSize" :max-page-size="CATALOG_PAGE_SIZE_MAX" :label="ui('filePagesBottom')" @jump="jumpPage" @page-size-change="updatePageSize" />
        <p class="table-summary">{{ page.total >= 0 ? ui('showingOfFiles', artifacts.length, page.total) : ui('showingFilesOnThisPage', artifacts.length) }}</p>
      </section>
    </section>
  </CatalogWorkspace>
</template>
