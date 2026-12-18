<script setup lang="ts">
import { ui } from "@/i18n";
import { ArrowLeft, ArrowUpRight } from "@lucide/vue";
import { computed, ref } from "vue";
import { RouterLink, useRoute } from "vue-router";

import { useFrameDetail, useGeometryDetail } from "@/composables/useEntityQueries";
import FrameDrawer from "@/components/FrameDrawer.vue";
import GeometryDetailContent from "@/components/GeometryDetailContent.vue";
import { useProjectContext } from "@/composables/useProjectContext";
import { withoutAccessState } from "@/routeAccessState";

const route = useRoute();
const projectContext = useProjectContext();
const currentProjectId = projectContext.currentProjectId;
const geometryId = computed(() => typeof route.params.geometryId === "string" ? route.params.geometryId : null);
const navigationQuery = computed(() => withoutAccessState(route.query));
const selectedFrameId = ref<string | null>(null);

const geometryQuery = useGeometryDetail(currentProjectId, geometryId);
const frameQuery = useFrameDetail(currentProjectId, selectedFrameId);

const detailError = computed(() => geometryQuery.error.value instanceof Error ? geometryQuery.error.value.message : "");
const frameError = computed(() => frameQuery.error.value instanceof Error ? frameQuery.error.value.message : "");
</script>

<template>
  <main class="entity-detail-page" aria-labelledby="geometry-page-title">
    <header class="entity-detail-header">
      <div>
        <RouterLink class="entity-back-link" :to="{ name: 'geometries', query: navigationQuery, hash: route.hash }"><ArrowLeft :size="15" aria-hidden="true" />{{ ui('geometryCatalog') }}</RouterLink>
        <span class="eyebrow">{{ ui('geometrySection') }}</span><h1 id="geometry-page-title">{{ ui('geometryDetails') }}</h1><p>{{ ui('geometryDetailIntro') }}</p>
      </div>
      <RouterLink v-if="geometryQuery.data.value" class="command-button is-quiet" :to="{ name: 'topology-detail', params: { topologyId: geometryQuery.data.value.topology_id }, hash: route.hash, query: navigationQuery }"><ArrowUpRight :size="15" aria-hidden="true" />{{ ui('molecularTopology') }}</RouterLink>
    </header>
    <section v-if="geometryQuery.isLoading.value" class="entity-detail-loading"><div class="loading-block"></div><div class="loading-block is-wide"></div></section>
    <section v-else-if="detailError" class="entity-detail-state is-error" role="alert"><strong>{{ ui('couldNotReadGeometry') }}</strong><p>{{ detailError }}</p></section>
    <section v-else-if="!geometryQuery.data.value" class="entity-detail-state"><strong>{{ ui('thisGeometryDoesNotExistOrIs') }}</strong></section>
    <GeometryDetailContent v-else class="geometry-detail-page-content" :geometry="geometryQuery.data.value" :project-id="currentProjectId ?? undefined" @open-frame="selectedFrameId = $event" />
    <FrameDrawer :open="selectedFrameId !== null" :loading="frameQuery.isLoading.value" :error="frameError" :frame="frameQuery.data.value ?? null" :project-id="currentProjectId ?? undefined" @close="selectedFrameId = null" />
  </main>
</template>
