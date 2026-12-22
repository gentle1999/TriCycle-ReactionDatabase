import { RendererError } from "./useChemRenderer";

function dimensions(host: HTMLElement) {
  const width = Math.max(1, host.clientWidth);
  const height = Math.max(1, host.clientHeight);
  // Bound backing buffers independently of CSS layout on high-DPI displays.
  const ratio = Math.min(window.devicePixelRatio || 1, 2, Math.sqrt(1_000_000 / (width * height)));
  return { width, height, ratio };
}

function configure(viewer: ChemDoodleViewer3D, movie: boolean): void {
  const bond = movie ? 0.09 : 0.1;
  Object.assign(viewer.styles, {
    backgroundColor: "#fbfcfa",
    projectionPerspective_3D: true,
    atoms_display: true,
    atoms_useJMOLColors: true,
    atoms_sphereDiameter_3D: movie ? 0.42 : 0.45,
    bonds_display: true,
    bonds_renderAsLines_3D: false,
    bonds_cylinderDiameter_3D: bond,
    bonds_pillDiameter_3D: bond,
    bonds_showBondOrders_3D: true,
  });
}

interface MovieEvents {
  onFrame(index: number): void;
  toggle(): void;
}

export function createChem3DViewer(
  api: ChemDoodleApi,
  host: HTMLElement,
  canvas: HTMLCanvasElement,
  onLost: (event: Event) => void,
  events?: MovieEvents,
) {
  const Base: ChemDoodleApi["TransformCanvas3D"] | undefined = events ? api.MovieCanvas3D : api.TransformCanvas3D;
  if (!Base) throw new RendererError("movieRendererMissing");
  // These views use forward rendering. ChemDoodle otherwise allocates the
  // entire deferred pipeline and a 1024² shadow map even with effects off.
  // Override only our instances, including during the vendor constructor.
  class ForwardCanvas extends Base {
    override isSupportDeferred() { return false; }
    override setupScene() {
      this.shadowTextureSize = 1;
      super.setupScene();
    }
  }

  // Acquire first so even a partially constructed viewer can be released.
  // ChemDoodle reuses this context. No global drawing-buffer flag is needed.
  const attributes: WebGLContextAttributes = { preserveDrawingBuffer: true };
  const gl = canvas.getContext("webgl", attributes)
    ?? canvas.getContext("experimental-webgl", attributes) as WebGLRenderingContext | null;
  if (!gl || gl.isContextLost()) throw new RendererError("webglContextUnavailable");

  let size = dimensions(host);
  let viewer: ChemDoodleViewer3D;
  let movie: ChemDoodleMovie | undefined;
  let loaded: ChemDoodleMoleculeModel[] = [];

  function dispose(): void {
    canvas.removeEventListener("webglcontextlost", onLost);
    movie?.stopAnimation();
    if (api.monitor.CANVAS_DRAGGING === viewer) api.monitor.CANVAS_DRAGGING = undefined;
    if (api.monitor.CANVAS_OVER === viewer) api.monitor.CANVAS_OVER = undefined;
    // TextMesh owns WebGLBuffers. Reusing it with a new context causes
    // INVALID_OPERATION even if the molecule itself still draws correctly.
    for (const model of loaded) delete model.labelMesh;
    if (gl && !gl.isContextLost()) {
      const extension = gl.getExtension("WEBGL_lose_context");
      if (extension) extension.loseContext();
      else canvas.width = canvas.height = 1;
    }
  }

  function resize(): void {
    const next = dimensions(host);
    if (next.width === size.width && next.height === size.height && viewer.pixelRatio === next.ratio) return;
    size = next;
    viewer.pixelRatio = size.ratio;
    // resize already sets the viewport, updates the scene and repaints.
    viewer.resize(size.width, size.height);
  }

  try {
    canvas.addEventListener("webglcontextlost", onLost);
    // Limit the initial allocation too, before we can set the instance's pixelRatio.
    const scale = size.ratio / (window.devicePixelRatio || 1);
    const width = Math.max(1, Math.floor(size.width * scale));
    const height = Math.max(1, Math.floor(size.height * scale));
    viewer = new ForwardCanvas(canvas.id, width, height);
    if (events && api.MovieCanvas3D && viewer instanceof api.MovieCanvas3D) {
      const target = viewer;
      movie = target;
      target.timeout = 140;
      target.playMode = api.MovieCanvas3D.PLAY_LOOP;
      target.dblclick = events.toggle;
      const advance = target.nextFrame.bind(target);
      target.nextFrame = elapsed => {
        const index = target.frameNumber;
        advance(elapsed);
        events.onFrame(index);
      };
    }
    configure(viewer, Boolean(movie));
    resize();
  } catch (error) {
    dispose();
    throw error;
  }

  return {
    dispose,
    resize,
    rotation: () => Array.from(viewer.rotationMatrix),
    load(models: ChemDoodleMoleculeModel[], index: number, rotation?: number[]) {
      loaded = models;
      if (rotation) viewer.rotationMatrix = rotation;
      if (movie) {
        movie.frames = [];
        for (const model of models) movie.addFrame([model], []);
        movie.frameNumber = (index + 1) % models.length;
      }
      viewer.loadMolecule(models[index]);
      if (gl.isContextLost()) throw new RendererError("webglContextUnavailable");
    },
    play(running: boolean) {
      if (!movie || movie.isRunning() === running) return;
      if (running) movie.startAnimation();
      else movie.stopAnimation();
    },
    seek(index: number) {
      if (!movie) return;
      // Use the same path as playback. loadMolecule would re-center every
      // frame and rebuild the scene for every slider event.
      movie.frameNumber = index;
      movie.nextFrame(0);
      movie.repaint();
    },
  };
}
