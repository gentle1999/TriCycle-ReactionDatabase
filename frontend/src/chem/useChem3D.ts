import { computed, onBeforeUnmount, onMounted, shallowRef, useId, useTemplateRef, watch } from "vue";

import { ui, useMessage, type UiKey } from "@/i18n";
import { createChem3DViewer } from "./chem3DViewer";
import { loadChemRenderer, RendererError } from "./useChemRenderer";
import { useWebGLSlot } from "./useWebGLSlot";
import { waitForWebGLFrame } from "./webGLBudget";

interface Options {
  kind: "geometry" | "frame-movie" | "ts-mode";
  source: () => string | null;
  load(api: ChemDoodleApi, signal: AbortSignal): Promise<ChemDoodleMoleculeModel[]>;
  initialFrame?: number;
  errorKey: UiKey;
}

const retryDelays = [200, 400, 800];

export function useChem3D(options: Options) {
  const host = useTemplateRef<HTMLElement>("host");
  const canvas = useTemplateRef<HTMLCanvasElement>("canvas");
  const id = `chemdoodle-${options.kind}-${useId()}`;
  const generation = shallowRef(0);
  const canvasElementId = computed(() => `${id}-${generation.value}`);
  const movie = options.kind !== "geometry";
  const source = computed(options.source);
  const error = useMessage("");
  const enabled = computed(() => source.value !== null && !error.value);
  const { state, animate, activate } = useWebGLSlot(host, enabled, movie);
  const hasSlot = computed(() => state.value === "active" && enabled.value);
  const recoveryCount = shallowRef(0);
  const recovering = shallowRef(false);
  const ready = shallowRef(false);
  const currentFrame = shallowRef(options.initialFrame ?? 0);
  const movieFrameCount = shallowRef(0);
  const playing = shallowRef(movie);
  const webglState = computed(() => {
    if (error.value) return "error";
    if (source.value === null) return "empty";
    if (state.value !== "active") return state.value;
    if (recovering.value) return "recovering";
    return ready.value ? "ready" : "loading";
  });
  const loading = computed(() => webglState.value === "loading" || webglState.value === "recovering");

  let viewer: ReturnType<typeof createChem3DViewer> | undefined;
  let models: ChemDoodleMoleculeModel[] | undefined;
  let rotation: number[] | undefined;
  let controller: AbortController | undefined;
  let observer: ResizeObserver | undefined;
  let resizeFrame = 0;
  let retryTimer = 0;
  let failures = 0;
  let lastFailure = 0;

  function syncPlayback(): void {
    viewer?.play(ready.value && playing.value && animate.value);
  }

  function togglePlayback(): void {
    if (!ready.value) return;
    playing.value = !playing.value;
    syncPlayback();
  }

  function showFrame(index: number): void {
    if (!ready.value) return;
    playing.value = false;
    syncPlayback();
    viewer?.seek(Math.max(0, Math.min(index, movieFrameCount.value - 1)));
  }

  function cancelWork(): void {
    window.clearTimeout(retryTimer);
    cancelAnimationFrame(resizeFrame);
    controller?.abort();
    controller = undefined;
    ready.value = recovering.value = false;
    viewer?.play(false);
  }

  function release(): void {
    cancelWork();
    if (viewer) {
      rotation = viewer.rotation();
      viewer.dispose();
      viewer = undefined;
    }
    generation.value++;
  }

  function recover(): void {
    const now = Date.now();
    if (now - lastFailure > 30_000) failures = 0;
    lastFailure = now;
    const delay = retryDelays[failures++];
    if (delay === undefined) {
      error.value = () => ui("webglContextUnavailable");
      return;
    }
    release();
    recovering.value = true;
    retryTimer = window.setTimeout(render, delay);
  }

  function onLost(event: Event): void {
    if (event.target !== canvas.value || !hasSlot.value) return;
    // Replace the canvas: ChemDoodle cannot rebind all GPU resources in place.
    recoveryCount.value++;
    recover();
  }

  async function render(): Promise<void> {
    if (!hasSlot.value) return;
    controller = new AbortController();
    const { signal } = controller;
    try {
      const api = await loadChemRenderer();
      if (signal.aborted) return;
      if (movie && !api.MovieCanvas3D) throw new RendererError("movieRendererMissing");
      if (!models) {
        const result = await options.load(api, signal);
        if (signal.aborted) return;
        if (!result.length) throw new RendererError("noPlayableGeometriesInThisFile");
        models = result;
        movieFrameCount.value = result.length;
      }
      if (!viewer) await waitForWebGLFrame(signal);
      if (signal.aborted || !hasSlot.value) return;
      if (!host.value || !canvas.value) throw new RendererError("couldNotCreateTheWebglCanvas");
      viewer ??= createChem3DViewer(api, host.value, canvas.value, onLost, movie ? {
        onFrame: index => { currentFrame.value = index; },
        toggle: togglePlayback,
      } : undefined);
      viewer.load(models, currentFrame.value, rotation);
      recovering.value = false;
      ready.value = true;
      syncPlayback();
    } catch (cause) {
      if (signal.aborted) return;
      if (cause instanceof RendererError && cause.key === "webglContextUnavailable") recover();
      else error.value = () => cause instanceof Error && cause.message ? cause.message : ui(options.errorKey);
    }
  }

  function retry(): void {
    failures = 0;
    activate();
    error.value = "";
  }

  // A failure also revokes the slot. Release synchronously so a replacement
  // cannot briefly exceed the budget. Cache models only for the same source.
  watch(hasSlot, granted => {
    if (!granted) release();
  }, { flush: "sync" });
  watch(animate, syncPlayback, { flush: "sync" });
  watch(source, () => {
    cancelWork();
    models = undefined;
    rotation = undefined;
    currentFrame.value = options.initialFrame ?? 0;
    movieFrameCount.value = 0;
    playing.value = movie;
    failures = 0;
    error.value = "";
  });
  // Coalesce prop updates and grants. A new generation also handles a
  // hide/show pair that occurs within a single Vue update.
  watch([source, hasSlot, generation], () => {
    if (hasSlot.value && !recovering.value) void render();
  }, { flush: "post" });

  onMounted(() => {
    observer = new ResizeObserver(([entry]) => {
      if (!viewer || !ready.value || !entry.contentRect.width || !entry.contentRect.height) return;
      cancelAnimationFrame(resizeFrame);
      resizeFrame = requestAnimationFrame(() => viewer?.resize());
    });
    observer.observe(host.value!);
  });
  onBeforeUnmount(() => {
    observer?.disconnect();
    release();
    models = undefined;
  });

  return {
    canvasElementId, hasSlot, webglState, recoveryCount, loading, recovering, ready, error,
    retry, activate, currentFrame, movieFrameCount, playing, showFrame, togglePlayback,
  };
}
