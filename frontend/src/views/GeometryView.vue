<script setup lang="ts">
import { ui } from "@/i18n";
import { computed, ref } from "vue";
import { RouterLink, useRoute, useRouter } from "vue-router";

import { ArrowUpRight } from "@lucide/vue";
import GeometryBrowser from "@/components/GeometryBrowser.vue";
import DatabaseTotals from "@/components/DatabaseTotals.vue";
import GeometryDetailContent from "@/components/GeometryDetailContent.vue";
import FrameDrawer from "@/components/FrameDrawer.vue";
import { UiDrawer } from "@/components/ui";
import { useFrameDetail, useGeometryDetail } from "@/composables/useEntityQueries";
import { useProjectContext } from "@/composables/useProjectContext";
import { withoutAccessState } from "@/routeAccessState";
import type { GeometryDetail } from "@/types";

const route = useRoute();
const router = useRouter();
const projectContext = useProjectContext();
const currentProjectId = projectContext.currentProjectId;
const selectedFrameId = ref<string | null>(null);
const frameQuery = useFrameDetail(currentProjectId, selectedFrameId);
const frame = computed(() => frameQuery.data.value ?? null);
const frameLoading = frameQuery.isLoading;
const frameError = computed(() => frameQuery.error.value instanceof Error ? frameQuery.error.value.message : "");
const selectedGeometryId = computed(() => typeof route.query.preview_geometry === "string" ? route.query.preview_geometry : null);
const scope = projectContext.catalogScope;
const detail = useGeometryDetail(currentProjectId, selectedGeometryId);
const selectedGeometry = computed<GeometryDetail | null>(() => detail.data.value ?? null);
const detailError = computed(() => detail.error.value instanceof Error ? detail.error.value.message : "");

function openGeometry(id: string, owner?: string | null): void {
  const query = withoutAccessState(route.query);
  if (scope.value && owner) query.project_id = owner;
  void router.replace({ name: "geometries", hash: route.hash, query: { ...query, preview_geometry: id } });
}
function closeGeometry(): void {
  const query = withoutAccessState(route.query);
  delete query.preview_geometry;
  if (scope.value) delete query.project_id;
  void router.replace({ name: "geometries", hash: route.hash, query });
}
function openFrame(id: string): void { selectedFrameId.value = id; }
function closeFrame(): void { selectedFrameId.value = null; }
</script>

<template>
  <main class="workspace-main" aria-labelledby="geometry-view-title">
    <DatabaseTotals :project-id="currentProjectId" :scope="scope" />

    <GeometryBrowser
      :project-id="currentProjectId"
      :scope="scope"
      :project-names="projectContext.projectNames.value"
      :selected-geometry-id="selectedGeometryId"
      @open="openGeometry"
    />

    <UiDrawer
      :open="selectedGeometryId !== null"
      :title="ui('geometryDetailsLabel')"
      :eyebrow="ui('geometryDrawer')"
      title-id="geometry-detail-title"
      :close-label="ui('closeGeometryDetails')"
      width-class="geometry-detail-drawer"
      @close="closeGeometry"
    >
      <template #actions>
        <RouterLink
          v-if="selectedGeometryId"
          class="icon-button"
          :to="{ name: 'geometry-detail', params: { geometryId: selectedGeometryId }, hash: route.hash, query: withoutAccessState(route.query) }"
          :title="ui('openOnASeparatePage')"
          :aria-label="ui('openGeometryOnASeparatePageLabel')"
        ><ArrowUpRight :size="18" aria-hidden="true" /></RouterLink>
      </template>
      <div v-if="detail.isLoading.value" class="drawer-loading"><div class="loading-block"></div><div class="loading-block is-wide"></div></div>
      <div v-else-if="detailError" class="drawer-error">{{ detailError }}</div>
      <div v-else-if="!selectedGeometry" class="drawer-error">{{ ui('geometryNotVisible') }}</div>
      <GeometryDetailContent v-else-if="selectedGeometry" :geometry="selectedGeometry" :project-id="currentProjectId ?? undefined" @open-frame="openFrame" />
    </UiDrawer>
    <FrameDrawer :open="selectedFrameId !== null" :loading="frameLoading" :error="frameError" :frame="frame" :project-id="currentProjectId ?? undefined" @close="closeFrame" />
  </main>
</template>
