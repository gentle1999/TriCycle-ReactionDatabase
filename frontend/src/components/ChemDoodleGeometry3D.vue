<script setup lang="ts">
import { computed } from "vue";

import { geometryDepictionUrl, getGeometryMolfile } from "@/api";
import { useChem3D } from "@/chem/useChem3D";
import { RendererError } from "@/chem/useChemRenderer";
import { ui } from "@/i18n";
import Chem3DStatus from "./Chem3DStatus.vue";

const props = withDefaults(
  defineProps<{
    geometryId: string;
    projectId?: string;
    label?: string;
    height?: number;
  }>(),
  {
    height: 240,
  },
);

const style = computed(() => ({ height: `${props.height}px` }));
const {
  canvasElementId, hasSlot, webglState, recoveryCount, loading, recovering, error, activate, retry,
} = useChem3D({
  kind: "geometry",
  source: () => JSON.stringify([props.projectId, props.geometryId]),
  errorKey: "couldNotRenderTheDGeometry",
  async load(api, signal) {
    const molfile = await getGeometryMolfile(props.geometryId, props.projectId, signal);
    signal.throwIfAborted();
    // Preserve MOL coordinates instead of applying ChemDoodle's 2D bond-length multiplier.
    const molecule = api.readMOL(molfile, 1);
    if (!molecule?.atoms.length) throw new RendererError("couldNotParseMolData");
    return [molecule];
  },
});
</script>

<template>
  <div
    ref="host"
    class="molecule-canvas geometry-canvas-3d"
    data-renderer="chemdoodle-transform-3d"
    data-representation="enhanced-wireframe"
    :data-webgl-state="webglState"
    :data-webgl-recovery-count="recoveryCount"
    :style="style"
  >
    <canvas v-if="hasSlot" ref="canvas" :id="canvasElementId" :key="canvasElementId" :aria-label="label ?? ui('molecularGeometry3D')" role="img"></canvas>
    <div v-if="loading" class="molecule-state">{{ recovering ? ui('restoringDGeometry') : ui('renderingDGeometry') }}</div>
    <Chem3DStatus
      v-else-if="error || webglState === 'waiting'"
      :error="error"
      :label="label"
      :preview="geometryDepictionUrl(geometryId, projectId)"
      @activate="activate"
      @retry="retry"
    />
  </div>
</template>
