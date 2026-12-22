<script setup lang="ts">
import { computed } from "vue";

import { getTransitionStateAnchorMolfile } from "@/api";
import { useChem3D } from "@/chem/useChem3D";
import { RendererError } from "@/chem/useChemRenderer";
import { ui } from "@/i18n";
import Chem3DStatus from "./Chem3DStatus.vue";
import ChemMovieControls from "./ChemMovieControls.vue";

const props = withDefaults(defineProps<{
  frameId: string;
  projectId?: string;
  negativeDisplacementRatio?: number;
  positiveDisplacementRatio?: number;
  height?: number;
}>(), {
  negativeDisplacementRatio: 1,
  positiveDisplacementRatio: 1,
  height: 350,
});

const panelStyle = computed(() => ({ height: `${props.height}px` }));
type Anchor = "negative" | "center" | "positive";

function copyWithCoordinates(
  ChemDoodle: ChemDoodleApi,
  molfile: string,
  center: ChemDoodleMoleculeModel,
  endpoint: ChemDoodleMoleculeModel,
  fraction: number,
): ChemDoodleMoleculeModel {
  const molecule = ChemDoodle.readMOL(molfile, 1);
  if (!molecule || molecule.atoms.length !== center.atoms.length || molecule.atoms.length !== endpoint.atoms.length) {
    throw new RendererError("anchorOrderMismatch");
  }
  molecule.atoms.forEach((atom, index) => {
    const centerAtom = center.atoms[index];
    const endpointAtom = endpoint.atoms[index];
    atom.x = centerAtom.x + fraction * (endpointAtom.x - centerAtom.x);
    atom.y = centerAtom.y + fraction * (endpointAtom.y - centerAtom.y);
    atom.z = centerAtom.z + fraction * (endpointAtom.z - centerAtom.z);
  });
  return molecule;
}

function buildInterpolatedFrames(
  ChemDoodle: ChemDoodleApi,
  molfiles: Record<Anchor, string>,
): ChemDoodleMoleculeModel[] {
  const center = ChemDoodle.readMOL(molfiles.center, 1);
  const negative = ChemDoodle.readMOL(molfiles.negative, 1);
  const positive = ChemDoodle.readMOL(molfiles.positive, 1);
  if (!center?.atoms.length || !negative?.atoms.length || !positive?.atoms.length) {
    throw new RendererError("couldNotParseMolDataForThe");
  }
  const frames: ChemDoodleMoleculeModel[] = [];
  for (let step = 10; step >= 1; step -= 1) {
    frames.push(copyWithCoordinates(ChemDoodle, molfiles.negative, center, negative, step / 10));
  }
  frames.push(center);
  for (let step = 1; step <= 10; step += 1) {
    frames.push(copyWithCoordinates(ChemDoodle, molfiles.positive, center, positive, step / 10));
  }
  return frames;
}

const {
  canvasElementId, hasSlot, webglState, recoveryCount, loading, recovering, ready, error, activate, retry,
  currentFrame, movieFrameCount, playing, togglePlayback, showFrame,
} = useChem3D({
  kind: "ts-mode",
  source: () => JSON.stringify([props.projectId, props.frameId]),
  initialFrame: 10,
  errorKey: "couldNotLoadTheImaginaryMode",
  async load(api, signal) {
    const [negative, center, positive] = await Promise.all([
      getTransitionStateAnchorMolfile(props.frameId, "negative", props.projectId, signal),
      getTransitionStateAnchorMolfile(props.frameId, "center", props.projectId, signal),
      getTransitionStateAnchorMolfile(props.frameId, "positive", props.projectId, signal),
    ]);
    signal.throwIfAborted();
    return buildInterpolatedFrames(api, { negative, center, positive });
  },
});

const signedModeRatio = computed(() => {
  const fraction = (currentFrame.value - 10) / 10;
  return fraction < 0
    ? fraction * props.negativeDisplacementRatio
    : fraction * props.positiveDisplacementRatio;
});
</script>

<template>
  <section
    class="frame-movie-pane"
    data-renderer="chemdoodle-ts-mode-3d"
    :data-frame-count="movieFrameCount"
    :data-webgl-state="webglState"
    :data-webgl-recovery-count="recoveryCount"
    :style="panelStyle"
  >
    <header>
      <div><span class="eyebrow">{{ ui('modeSection') }}</span><strong>{{ ui('imaginaryModeInterpolation') }}</strong></div>
      <span class="frame-movie-position" aria-live="polite">{{ movieFrameCount ? `mode ${signedModeRatio.toFixed(3)}` : "—" }}</span>
    </header>
    <div ref="host" class="frame-movie-canvas molecule-canvas geometry-canvas-3d">
      <canvas v-if="hasSlot" ref="canvas" :id="canvasElementId" :key="canvasElementId" :aria-label="ui('imaginaryModeAnimation')" role="img"></canvas>
      <div v-if="loading" class="molecule-state">{{ recovering ? ui('restoringImaginaryMode') : ui('generatingImaginaryModeAnchors') }}</div>
      <Chem3DStatus v-else-if="error || webglState === 'waiting'" :error="error" @activate="activate" @retry="retry" />
    </div>
    <ChemMovieControls
      mode
      :ready="ready"
      :playing="playing"
      :current="currentFrame"
      :count="movieFrameCount"
      @toggle="togglePlayback"
      @seek="showFrame"
    />
  </section>
</template>
