<script setup lang="ts">
import { computed, shallowRef, toRef } from "vue";

import CalculationFrameList from "@/components/CalculationFrameList.vue";
import ChemDoodleFrameMovie3D from "@/components/ChemDoodleFrameMovie3D.vue";
import FrameDrawer from "@/components/FrameDrawer.vue";
import { useArtifactFrames, useFrameDetail } from "@/composables/useEntityQueries";
import { ui } from "@/i18n";

const props = defineProps<{ artifactId: string; projectId: string }>();
const projectId = toRef(props, "projectId");
const selectedFrameId = shallowRef<string | null>(null);
const frame = useFrameDetail(projectId, selectedFrameId);
const list = useArtifactFrames(projectId, toRef(props, "artifactId"));
const frames = computed(() => list.data.value?.items ?? []);
</script>

<template>
  <div class="artifact-frames-panel">
    <div class="artifact-frames-content">
      <section class="artifact-frame-list-pane">
        <header>
          <div><span class="eyebrow">CalculationFrame</span><strong>{{ ui("allCalculationFramesInThisFile") }}</strong></div>
          <span>{{ ui("frames", frames.length) }}</span>
        </header>
        <div class="artifact-frame-list-scroll">
          <CalculationFrameList :project-id="projectId" :frames="frames" :loading="list.isLoading.value"
            :error="list.error.value?.message ?? ''" @open="selectedFrameId = $event" />
        </div>
      </section>
      <ChemDoodleFrameMovie3D :frames="frames" :project-id="projectId" />
    </div>
  </div>
  <FrameDrawer :open="selectedFrameId !== null" :loading="frame.isLoading.value" :error="frame.error.value?.message ?? ''"
    :frame="frame.data.value ?? null" :project-id="projectId" @close="selectedFrameId = null" />
</template>
