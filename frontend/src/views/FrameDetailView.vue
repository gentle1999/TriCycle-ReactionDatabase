<script setup lang="ts">
import { ui } from "@/i18n";
import { ArrowLeft, FileText } from "@lucide/vue";
import { computed } from "vue";
import { RouterLink, useRoute } from "vue-router";

import { useFrameDetail } from "@/composables/useEntityQueries";
import FrameDetailContent from "@/components/FrameDetailContent.vue";
import { useProjectContext } from "@/composables/useProjectContext";
import { withoutAccessState } from "@/routeAccessState";

const route = useRoute();
const projectContext = useProjectContext();
const currentProjectId = projectContext.currentProjectId;
const frameId = computed(() => typeof route.params.frameId === "string" ? route.params.frameId : null);
const navigationQuery = computed(() => withoutAccessState(route.query));

const frameQuery = useFrameDetail(currentProjectId, frameId);

const error = computed(() => frameQuery.error.value instanceof Error ? frameQuery.error.value.message : "");
</script>

<template>
  <main class="entity-detail-page" aria-labelledby="frame-detail-title">
    <header class="entity-detail-header">
      <div>
        <RouterLink class="entity-back-link" :to="{ name: 'artifacts', query: navigationQuery }">
          <ArrowLeft :size="15" aria-hidden="true" />{{ ui('rawFiles') }}
        </RouterLink>
        <span class="eyebrow">CalculationFrame</span>
        <h1 id="frame-detail-title">{{ ui('calculationFrameDetails') }}</h1>
        <p>{{ ui('frameDetailIntro') }}</p>
      </div>
      <RouterLink v-if="frameQuery.data.value" class="command-button is-quiet" :to="{ name: 'artifact-detail', params: { artifactId: frameQuery.data.value.artifact_file_id }, query: navigationQuery }">
        <FileText :size="15" aria-hidden="true" />{{ ui('viewSourceFileLabel') }}
      </RouterLink>
    </header>

    <section v-if="frameQuery.isLoading.value" class="entity-detail-loading"><div class="loading-block"></div><div class="loading-block is-wide"></div></section>
    <section v-else-if="error" class="entity-detail-state is-error" role="alert"><strong>{{ ui('couldNotReadCalculationFrame') }}</strong><p>{{ error }}</p></section>
    <section v-else-if="!frameQuery.data.value" class="entity-detail-state"><strong>{{ ui('thisFrameDoesNotExistOrIs') }}</strong></section>
    <FrameDetailContent
      v-else
      class="frame-detail-page-content"
      :frame="frameQuery.data.value"
      :project-id="currentProjectId ?? undefined"
    />
  </main>
</template>
