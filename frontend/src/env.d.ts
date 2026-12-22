/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_API_BASE_URL?: string;
  readonly VITE_API_PROXY_TARGET?: string;
  readonly VITE_APP_NAME?: string;
  readonly VITE_BRAND_NAME?: string;
  readonly VITE_APP_TAGLINE?: string;
  readonly VITE_MCP_SERVER_NAME?: string;
  readonly VITE_FOOTER_OPERATOR?: string;
  readonly VITE_FOOTER_COPYRIGHT?: string;
  readonly VITE_FOOTER_CONTACT_EMAIL?: string;
  readonly VITE_FOOTER_ICP_NUMBER?: string;
  readonly VITE_FOOTER_PUBLIC_SECURITY_NUMBER?: string;
  readonly VITE_FOOTER_PUBLIC_SECURITY_ICON_URL?: string;
  readonly VITE_FOOTER_PRIVACY_URL?: string;
  readonly VITE_FOOTER_TERMS_URL?: string;
  readonly VITE_FOOTER_LICENSE_URL?: string;
  readonly VITE_CSRF_COOKIE_NAME?: string;
  readonly VITE_CSRF_HEADER_NAME?: string;
  readonly VITE_REACTION_PAGE_SIZE_MAX?: string;
  readonly VITE_CATALOG_PAGE_SIZE_MAX?: string;
  readonly VITE_DEFAULT_REACTION_PAGE_SIZE?: string;
  readonly VITE_DEFAULT_CATALOG_PAGE_SIZE?: string;
  readonly VITE_PAGE_PREFETCH_RADIUS?: string;
  readonly VITE_NEXUSX_GRAPHQL_URL?: string;
  readonly VITE_NEXUSX_CORE_URL?: string;
  readonly VITE_NEXUSX_PAGINATED_GRAPHQL_URL?: string;
  readonly VITE_NEXUSX_MCP_URL?: string;
  readonly VITE_NEXUSX_REST_URL?: string;
  readonly VITE_NEXUSX_VOYAGER_URL?: string;
}

interface ChemDoodleViewer {
  styles: Record<string, unknown>;
  loadMolecule(molecule: unknown): void;
  repaint(): void;
  resize(width: number, height: number): void;
}

interface ChemDoodleInteractionTarget {
  prehandleEvent(event: Event): void;
  drag?(event: Event): void;
  mouseup?(event: Event): void;
  keydown?(event: Event): void;
  keypress?(event: Event): void;
  keyup?(event: Event): void;
}

interface ChemDoodleViewer3D extends ChemDoodleViewer, ChemDoodleInteractionTarget {
  pixelRatio: number;
  shadowTextureSize: number;
  isSupportDeferred(): boolean;
  setupScene(): void;
  rotationMatrix: number[];
}

interface ChemDoodleMovie extends ChemDoodleViewer3D {
  frames: Array<{ mols: ChemDoodleMoleculeModel[]; shapes: unknown[] }>;
  frameNumber: number;
  playMode: number;
  timeout: number;
  nextFrame(elapsed: number): void;
  addFrame(molecules: ChemDoodleMoleculeModel[], shapes: unknown[]): void;
  startAnimation(): void;
  stopAnimation(): void;
  isRunning(): boolean;
  dblclick(): void;
}

interface ChemDoodleMonitor {
  CANVAS_DRAGGING: ChemDoodleInteractionTarget | undefined;
  CANVAS_OVER: ChemDoodleInteractionTarget | undefined;
  ALT: boolean;
  SHIFT: boolean;
  META: boolean;
}

interface ChemDoodleAtom {
  label: string;
  charge: number;
  implicitH: number;
  x: number;
  y: number;
  z: number;
  altLabel?: string;
}

interface ChemDoodleMoleculeModel {
  atoms: ChemDoodleAtom[];
  labelMesh?: unknown;
}

interface ChemDoodleApi {
  monitor: ChemDoodleMonitor;
  ViewerCanvas: new (id: string, width: number, height: number) => ChemDoodleViewer;
  TransformCanvas3D: new (id: string, width: number, height: number) => ChemDoodleViewer3D;
  MovieCanvas3D?: {
    new (id: string, width: number, height: number): ChemDoodleMovie;
    PLAY_LOOP: number;
  };
  readMOL(content: string, coordinateMultiplier?: number): ChemDoodleMoleculeModel;
}

interface Window {
  ChemDoodle?: ChemDoodleApi;
}
