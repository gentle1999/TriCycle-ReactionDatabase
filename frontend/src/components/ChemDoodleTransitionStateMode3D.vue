<script setup lang="ts">
import { ui, useMessage } from "@/i18n";
import { ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight, Pause, Play } from "@lucide/vue";
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch } from "vue";

import { getTransitionStateAnchorMolfile } from "@/api";
import { loadChemRenderer, RendererError } from "@/chem/useChemRenderer";

type Anchor = "negative" | "center" | "positive";

interface MovieCanvas extends ChemDoodleViewer {
  frames: Array<{ mols: unknown[]; shapes: unknown[] }>;
  frameNumber: number;
  playMode: number;
  timeout: number;
  nextFrame(elapsed: number): void;
  addFrame(molecules: unknown[], shapes: unknown[]): void;
  startAnimation(): void;
  stopAnimation(): void;
  isRunning(): boolean;
}

interface MovieApi extends ChemDoodleApi {
  MovieCanvas3D: {
    new (id: string, width: number, height: number): MovieCanvas;
    PLAY_LOOP: number;
  };
}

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

const host = ref<HTMLElement | null>(null);
const canvasId = `chemdoodle-ts-mode-${useId()}`;
const canvasGeneration = ref(0);
const loading = ref(true);
const error = useMessage("");
const recovering = ref(false);
const recoveryCount = ref(0);
const currentFrame = ref(0);
const movieFrameCount = ref(0);
const playing = ref(false);
const canvasElementId = computed(() => `${canvasId}-${canvasGeneration.value}`);
const webglState = computed(() => (
  error.value ? "error" : recovering.value ? "recovering" : loading.value ? "loading" : "ready"
));
const panelStyle = computed(() => ({ height: `${props.height}px` }));
const signedModeRatio = computed(() => {
  const fraction = (currentFrame.value - 10) / 10;
  return fraction < 0
    ? fraction * props.negativeDisplacementRatio
    : fraction * props.positiveDisplacementRatio;
});

let movie: MovieCanvas | null = null;
let cachedMolecules: unknown[] = [];
let contextCanvas: HTMLCanvasElement | null = null;
let resizeObserver: ResizeObserver | null = null;
let requestController: AbortController | null = null;
let resizeFrame = 0;
let recoveryTimer = 0;
let recoveryAttempt = 0;
let creatingMovie = false;
let resumeAfterRecovery = true;
let unmounted = false;

function currentCanvas(): HTMLCanvasElement | null {
  return document.getElementById(canvasElementId.value) as HTMLCanvasElement | null;
}

function detachContextListener(): void {
  contextCanvas?.removeEventListener("webglcontextlost", handleContextLost);
  contextCanvas = null;
}

function loseContext(canvas: HTMLCanvasElement | null): void {
  const gl = canvas?.getContext("webgl")
    ?? canvas?.getContext("experimental-webgl") as WebGLRenderingContext | null;
  gl?.getExtension("WEBGL_lose_context")?.loseContext();
}

function discardMovie(replaceCanvas: boolean): void {
  const canvas = contextCanvas ?? currentCanvas();
  movie?.stopAnimation();
  detachContextListener();
  movie = null;
  loseContext(canvas);
  if (replaceCanvas && !unmounted) canvasGeneration.value += 1;
}

function scheduleRecovery(): void {
  if (unmounted || recoveryTimer || !cachedMolecules.length) return;
  recovering.value = true;
  loading.value = true;
  const delay = Math.min(200 * (2 ** recoveryAttempt), 4000);
  recoveryAttempt += 1;
  recoveryTimer = window.setTimeout(() => {
    recoveryTimer = 0;
    void rebuildMovie(currentFrame.value, resumeAfterRecovery);
  }, delay);
}

function handleContextLost(event: Event): void {
  event.preventDefault();
  if (event.currentTarget !== contextCanvas || unmounted) return;
  resumeAfterRecovery = playing.value || Boolean(movie?.isRunning());
  movie?.stopAnimation();
  detachContextListener();
  movie = null;
  playing.value = false;
  recoveryCount.value += 1;
  canvasGeneration.value += 1;
  scheduleRecovery();
}

function configureMovie(target: MovieCanvas): void {
  target.styles.backgroundColor = "#fbfcfa";
  target.styles.projectionPerspective_3D = true;
  target.styles.atoms_display = true;
  target.styles.atoms_useJMOLColors = true;
  target.styles.atoms_sphereDiameter_3D = 0.42;
  target.styles.bonds_display = true;
  target.styles.bonds_renderAsLines_3D = false;
  target.styles.bonds_cylinderDiameter_3D = 0.09;
  target.styles.bonds_pillDiameter_3D = 0.09;
  target.styles.bonds_showBondOrders_3D = true;
  target.timeout = 140;
  const nextFrame = target.nextFrame.bind(target);
  target.nextFrame = (elapsed) => {
    const renderedFrame = target.frameNumber;
    nextFrame(elapsed);
    if (movieFrameCount.value) currentFrame.value = Math.min(renderedFrame, movieFrameCount.value - 1);
  };
}

function resizeMovie(): void {
  if (!host.value || !movie) return;
  movie.resize(Math.max(240, Math.floor(host.value.clientWidth)), Math.max(210, Math.floor(host.value.clientHeight)));
  movie.repaint();
}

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
): unknown[] {
  const center = ChemDoodle.readMOL(molfiles.center, 1);
  const negative = ChemDoodle.readMOL(molfiles.negative, 1);
  const positive = ChemDoodle.readMOL(molfiles.positive, 1);
  if (!center || !negative || !positive) throw new RendererError("couldNotParseMolDataForThe");
  const frames: unknown[] = [];
  for (let step = 10; step >= 1; step -= 1) {
    frames.push(copyWithCoordinates(ChemDoodle, molfiles.negative, center, negative, step / 10));
  }
  frames.push(center);
  for (let step = 1; step <= 10; step += 1) {
    frames.push(copyWithCoordinates(ChemDoodle, molfiles.positive, center, positive, step / 10));
  }
  return frames;
}

async function rebuildMovie(frameIndex: number, shouldPlay: boolean): Promise<void> {
  if (creatingMovie || unmounted || !cachedMolecules.length) return;
  creatingMovie = true;
  try {
    const ChemDoodle = await loadChemRenderer() as MovieApi;
    if (!ChemDoodle?.MovieCanvas3D) throw new RendererError("movieRendererMissing");
    await nextTick();
    if (unmounted || !host.value) return;
    if (!movie) {
      ChemDoodle._Canvas3D.PRESERVE_DRAWING_BUFFER = true;
      movie = new ChemDoodle.MovieCanvas3D(
        canvasElementId.value,
        Math.max(240, Math.floor(host.value.clientWidth)),
        Math.max(210, Math.floor(host.value.clientHeight)),
      );
      const canvas = currentCanvas();
      if (!canvas) throw new RendererError("couldNotCreateTheWebglCanvas");
      const gl = canvas.getContext("webgl")
        ?? canvas.getContext("experimental-webgl") as WebGLRenderingContext | null;
      if (!gl || gl.isContextLost()) throw new RendererError("webglContextUnavailable");
      contextCanvas = canvas;
      contextCanvas.addEventListener("webglcontextlost", handleContextLost);
      configureMovie(movie);
    } else {
      movie.stopAnimation();
      movie.frames = [];
      movie.frameNumber = 0;
    }
    movie.playMode = ChemDoodle.MovieCanvas3D.PLAY_LOOP;
    for (const molecule of cachedMolecules) movie.addFrame([molecule], []);
    movieFrameCount.value = movie.frames.length;
    const bounded = Math.max(0, Math.min(frameIndex, movieFrameCount.value - 1));
    movie.loadMolecule(movie.frames[bounded].mols[0]);
    movie.frameNumber = bounded;
    currentFrame.value = bounded;
    resizeMovie();
    if (shouldPlay) movie.startAnimation();
    else movie.repaint();
    playing.value = shouldPlay;
    resumeAfterRecovery = shouldPlay;
    recoveryAttempt = 0;
    recovering.value = false;
    loading.value = false;
    error.value = "";
  } catch (caught) {
    discardMovie(true);
    if (caught instanceof RendererError && caught.key === "movieRendererMissing") {
      loading.value = false;
      recovering.value = false;
      error.value = () => caught.message;
    } else {
      scheduleRecovery();
    }
  } finally {
    creatingMovie = false;
  }
}

async function loadMovie(): Promise<void> {
  window.clearTimeout(recoveryTimer);
  recoveryTimer = 0;
  recoveryAttempt = 0;
  requestController?.abort();
  requestController = new AbortController();
  const controller = requestController;
  loading.value = true;
  recovering.value = false;
  error.value = "";
  playing.value = false;
  cachedMolecules = [];
  try {
    const ChemDoodle = await loadChemRenderer() as MovieApi;
    if (!ChemDoodle?.MovieCanvas3D) throw new RendererError("movieRendererMissing");
    const [negative, center, positive] = await Promise.all([
      getTransitionStateAnchorMolfile(props.frameId, "negative", props.projectId, controller.signal),
      getTransitionStateAnchorMolfile(props.frameId, "center", props.projectId, controller.signal),
      getTransitionStateAnchorMolfile(props.frameId, "positive", props.projectId, controller.signal),
    ]);
    if (controller.signal.aborted) return;
    cachedMolecules = buildInterpolatedFrames(ChemDoodle, { negative, center, positive });
    await rebuildMovie(10, true);
  } catch (caught) {
    if (controller.signal.aborted) return;
    loading.value = false;
    recovering.value = false;
    error.value = () => caught instanceof Error ? caught.message : ui("couldNotLoadTheImaginaryMode");
  }
}

function showFrame(index: number): void {
  if (!movie || loading.value || error.value || !movieFrameCount.value) return;
  const bounded = Math.max(0, Math.min(index, movieFrameCount.value - 1));
  movie.stopAnimation();
  movie.frameNumber = bounded;
  movie.loadMolecule(movie.frames[bounded].mols[0]);
  movie.repaint();
  currentFrame.value = bounded;
  resumeAfterRecovery = false;
  playing.value = false;
}

function seekFrame(event: Event): void {
  showFrame(Number((event.target as HTMLInputElement).value));
}

function togglePlayback(): void {
  if (!movie || loading.value || error.value) return;
  if (movie.isRunning()) {
    movie.stopAnimation();
    playing.value = false;
    resumeAfterRecovery = false;
  } else {
    movie.startAnimation();
    playing.value = true;
    resumeAfterRecovery = true;
  }
}

function releaseMovie(): void {
  unmounted = true;
  window.clearTimeout(recoveryTimer);
  requestController?.abort();
  cachedMolecules = [];
  discardMovie(false);
}

onMounted(() => {
  resizeObserver = new ResizeObserver(() => {
    cancelAnimationFrame(resizeFrame);
    resizeFrame = requestAnimationFrame(resizeMovie);
  });
  if (host.value) resizeObserver.observe(host.value);
  void loadMovie();
});

watch(() => [props.frameId, props.projectId], () => void loadMovie());

onBeforeUnmount(() => {
  releaseMovie();
  cancelAnimationFrame(resizeFrame);
  resizeObserver?.disconnect();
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
      <canvas :id="canvasElementId" :key="canvasElementId" :aria-label="ui('imaginaryModeAnimation')" role="img"></canvas>
      <div v-if="loading" class="molecule-state">{{ recovering ? ui('restoringImaginaryMode') : ui('generatingImaginaryModeAnchors') }}</div>
      <div v-else-if="error" class="molecule-state is-error">{{ error }}</div>
    </div>
    <div class="frame-movie-controls" role="group" :aria-label="ui('imaginaryModeControls')">
      <button class="icon-button" type="button" :title="ui('negativeEndpoint')" :aria-label="ui('negativeEndpoint')" :disabled="loading || Boolean(error)" @click="showFrame(0)"><ChevronsLeft :size="15" aria-hidden="true" /></button>
      <button class="icon-button" type="button" :title="ui('previousFrame')" :aria-label="ui('previousFrame')" :disabled="loading || Boolean(error) || currentFrame === 0" @click="showFrame(currentFrame - 1)"><ChevronLeft :size="15" aria-hidden="true" /></button>
      <button class="icon-button frame-movie-play" type="button" :title="playing ? ui('pauseAnimation') : ui('playAnimation')" :aria-label="playing ? ui('pauseAnimation') : ui('playAnimation')" :disabled="loading || Boolean(error)" @click="togglePlayback">
        <Pause v-if="playing" :size="15" aria-hidden="true" /><Play v-else :size="15" aria-hidden="true" />
      </button>
      <button class="icon-button" type="button" :title="ui('nextFrame')" :aria-label="ui('nextFrame')" :disabled="loading || Boolean(error) || currentFrame >= movieFrameCount - 1" @click="showFrame(currentFrame + 1)"><ChevronRight :size="15" aria-hidden="true" /></button>
      <button class="icon-button" type="button" :title="ui('positiveEndpoint')" :aria-label="ui('positiveEndpoint')" :disabled="loading || Boolean(error)" @click="showFrame(movieFrameCount - 1)"><ChevronsRight :size="15" aria-hidden="true" /></button>
      <label class="frame-movie-slider"><span class="sr-only">{{ ui('imaginaryModePosition') }}</span><input type="range" min="0" :max="Math.max(0, movieFrameCount - 1)" :value="currentFrame" :disabled="loading || Boolean(error)" @input="seekFrame"></label>
    </div>
  </section>
</template>
