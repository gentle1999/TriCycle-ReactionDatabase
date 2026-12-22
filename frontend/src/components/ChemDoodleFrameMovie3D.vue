<script setup lang="ts">
import { computed, shallowRef } from "vue";

import { geometryDepictionUrl, getGeometryMolfile } from "@/api";
import { useChem3D } from "@/chem/useChem3D";
import { RendererError } from "@/chem/useChemRenderer";
import { ui } from "@/i18n";
import type { CalculationFrameSummary } from "@/types";
import Chem3DStatus from "./Chem3DStatus.vue";
import ChemMovieControls from "./ChemMovieControls.vue";

const props = withDefaults(defineProps<{
  frames: CalculationFrameSummary[];
  projectId?: string;
  height?: number;
  title?: string;
  canvasLabel?: string;
}>(), { height: 360 });

const panelStyle = computed(() => ({ height: `${props.height}px` }));
const loadedFrameCount = shallowRef(0);
const orderedFrames = computed(() => [...props.frames].sort(
  (left, right) => left.file_frame_index - right.file_frame_index,
));
const uniqueGeometryCount = computed(() => new Set(
  orderedFrames.value.map((frame) => frame.geometry_id),
).size);

async function loadMolfiles(
  geometryIds: string[],
  signal: AbortSignal,
): Promise<Map<string, string>> {
  const cache = new Map<string, string>();
  let cursor = 0;
  async function worker(): Promise<void> {
    while (!signal.aborted) {
      const index = cursor;
      cursor += 1;
      if (index >= geometryIds.length) return;
      const geometryId = geometryIds[index];
      const molfile = await getGeometryMolfile(geometryId, props.projectId, signal);
      signal.throwIfAborted();
      cache.set(geometryId, molfile);
      loadedFrameCount.value = cache.size;
    }
  }
  await Promise.all(Array.from(
    { length: Math.min(6, geometryIds.length) },
    () => worker(),
  ));
  return cache;
}

const {
  canvasElementId, hasSlot, webglState, recoveryCount, loading, recovering, ready, error, activate, retry,
  currentFrame, movieFrameCount, playing, togglePlayback, showFrame,
} = useChem3D({
  kind: "frame-movie",
  source: () => orderedFrames.value.length
    ? JSON.stringify([props.projectId, orderedFrames.value.map(frame => [frame.id, frame.geometry_id])])
    : null,
  errorKey: "couldNotLoadTheAnimation",
  async load(api, signal) {
    loadedFrameCount.value = 0;
    const frames = orderedFrames.value;
    const geometryIds = [...new Set(frames.map(frame => frame.geometry_id))];
    const molfiles = await loadMolfiles(geometryIds, signal);
    signal.throwIfAborted();
    return frames.map(frame => {
      const molecule = api.readMOL(molfiles.get(frame.geometry_id) ?? "", 1);
      if (!molecule?.atoms.length) throw new RendererError("couldNotParseMolDataForFrame", frame.file_frame_index + 1);
      return molecule;
    });
  },
});

const preview = computed(() => {
  const frame = orderedFrames.value[currentFrame.value];
  return frame ? geometryDepictionUrl(frame.geometry_id, props.projectId) : undefined;
});
</script>

<template>
  <section
    class="frame-movie-pane"
    data-renderer="chemdoodle-movie-3d"
    :data-frame-count="movieFrameCount"
    :data-webgl-state="webglState"
    :data-webgl-recovery-count="recoveryCount"
    :style="panelStyle"
  >
    <header>
      <div><span class="eyebrow">MovieCanvas3D</span><strong>{{ title ?? ui('allFrameAnimation') }}</strong></div>
      <span class="frame-movie-position" aria-live="polite">{{ movieFrameCount ? ui('frameOf', currentFrame + 1, movieFrameCount) : "—" }}</span>
    </header>
    <div ref="host" class="frame-movie-canvas molecule-canvas geometry-canvas-3d">
      <canvas v-if="hasSlot" ref="canvas" :id="canvasElementId" :key="canvasElementId" :aria-label="canvasLabel ?? ui('frameAnimationLabel')" role="img"></canvas>
      <div v-if="loading" class="molecule-state">{{ recovering ? ui('restoringAnimation') : ui('loadingOfGeometries', loadedFrameCount, uniqueGeometryCount) }}</div>
      <Chem3DStatus
        v-else-if="error || webglState === 'waiting'"
        :error="error"
        :preview="preview"
        @activate="activate"
        @retry="retry"
      />
      <div v-else-if="!frames.length" class="molecule-state">{{ ui('noPlayableCalculationFrames') }}</div>
    </div>
    <ChemMovieControls
      :ready="ready"
      :playing="playing"
      :current="currentFrame"
      :count="movieFrameCount"
      @toggle="togglePlayback"
      @seek="showFrame"
    />
  </section>
</template>
