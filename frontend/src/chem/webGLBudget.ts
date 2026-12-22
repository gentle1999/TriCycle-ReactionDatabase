export interface WebGLOption {
  foreground: boolean;
  visible: boolean;
  interaction: number;
  movie: boolean;
  active: boolean;
}

// Keep headroom for other consumers. Equal candidates keep their contexts
// when an observer fires, instead of repeatedly displacing each other.
export function selectWebGLViews<T extends WebGLOption>(candidates: T[], narrow: boolean): Set<T> {
  const ranked = [...candidates].sort((a, b) =>
    Number(b.foreground) - Number(a.foreground)
    || Number(b.visible) - Number(a.visible)
    || b.interaction - a.interaction
    || Number(b.movie) - Number(a.movie)
    || Number(b.active) - Number(a.active),
  );
  return new Set(ranked.slice(0, narrow ? 4 : 6));
}

// Several viewers can finish the same MOL request together. Spread shader
// compilation across frames and drop work if the card has already gone away.
const pending = new Set<() => void>();
let frame = 0;

function advance(): void {
  frame = 0;
  const first = pending.values().next().value;
  first?.();
  if (pending.size) frame = requestAnimationFrame(advance);
}

export function waitForWebGLFrame(signal: AbortSignal): Promise<void> {
  signal.throwIfAborted();
  return new Promise(resolve => {
    function finish(): void {
      pending.delete(finish);
      signal.removeEventListener("abort", finish);
      if (!pending.size && frame) {
        cancelAnimationFrame(frame);
        frame = 0;
      }
      resolve();
    }
    pending.add(finish);
    signal.addEventListener("abort", finish, { once: true });
    if (!frame) frame = requestAnimationFrame(advance);
  });
}
