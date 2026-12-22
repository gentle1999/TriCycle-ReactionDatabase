import { onBeforeUnmount, onMounted, shallowRef, watch, type Ref } from "vue";

import { activeDialog } from "@/composables/useDialog";
import { selectWebGLViews, type WebGLOption } from "./webGLBudget";

type SlotState = "idle" | "waiting" | "active";

interface Entry extends WebGLOption {
  near: boolean;
  exitTimer?: number;
  enabled: boolean;
  update(state: SlotState, animate: boolean): void;
}

const entries = new Map<HTMLElement, Entry>();
let viewport: IntersectionObserver | undefined;
let nearby: IntersectionObserver | undefined;
let narrow: MediaQueryList;
let frame = 0;
let interaction = 0;
let pageHidden = false;

function reconcile(): void {
  frame = 0;
  const candidates: Entry[] = [];
  for (const [host, entry] of entries) {
    entry.foreground = !activeDialog.value || activeDialog.value.contains(host);
    if (!pageHidden && !document.hidden && entry.enabled && (entry.visible || entry.near)) {
      candidates.push(entry);
    }
  }
  const selected = selectWebGLViews(candidates, narrow.matches);
  // Revoke synchronously before any replacement can allocate a context.
  for (const entry of entries.values()) {
    if (selected.has(entry)) continue;
    entry.active = false;
    const waiting = entry.visible && entry.enabled && !pageHidden && !document.hidden;
    entry.update(waiting ? "waiting" : "idle", false);
  }
  for (const entry of selected) {
    entry.active = true;
    entry.update("active", entry.visible && entry.foreground);
  }
}

function schedule(): void {
  if (!frame && entries.size) frame = requestAnimationFrame(reconcile);
}

function visibilityChanged(event: Event): void {
  if (event.type === "pagehide") pageHidden = true;
  if (event.type === "pageshow") pageHidden = false;
  // A background tab may never get another animation frame.
  cancelAnimationFrame(frame);
  reconcile();
}

function observeIntersection(key: "visible" | "near", rootMargin: string) {
  return new IntersectionObserver((changes) => {
    for (const change of changes) {
      const entry = entries.get(change.target as HTMLElement);
      if (!entry) continue;
      const intersects = change.isIntersecting && change.intersectionRatio > 0;
      if (key === "visible") {
        entry.visible = intersects;
        if (!intersects) entry.interaction = 0;
      } else {
        window.clearTimeout(entry.exitTimer);
        // A responsive reflow can briefly move the canvas out of the preload
        // area. Pause now, but let it keep a spare slot until layout settles.
        if (entry.active && !intersects && change.boundingClientRect.width > 0) {
          entry.exitTimer = window.setTimeout(() => {
            entry.near = false;
            schedule();
          }, 250);
        } else {
          entry.near = intersects;
        }
      }
    }
    schedule();
  }, { rootMargin, threshold: 0.001 });
}

function start(): void {
  pageHidden = false;
  narrow = window.matchMedia("(max-width: 900px)");
  narrow.addEventListener("change", schedule);
  document.addEventListener("visibilitychange", visibilityChanged);
  window.addEventListener("pagehide", visibilityChanged);
  window.addEventListener("pageshow", visibilityChanged);
  if (typeof IntersectionObserver !== "undefined") {
    viewport = observeIntersection("visible", "0px");
    nearby = observeIntersection("near", "320px 0px");
  }
}

function stop(): void {
  cancelAnimationFrame(frame);
  frame = 0;
  viewport?.disconnect();
  nearby?.disconnect();
  viewport = nearby = undefined;
  narrow.removeEventListener("change", schedule);
  document.removeEventListener("visibilitychange", visibilityChanged);
  window.removeEventListener("pagehide", visibilityChanged);
  window.removeEventListener("pageshow", visibilityChanged);
}

export function useWebGLSlot(host: Readonly<Ref<HTMLElement | null>>, enabled: Ref<boolean>, movie: boolean) {
  const state = shallowRef<SlotState>("idle");
  const animate = shallowRef(false);
  const entry: Entry = {
    active: false, visible: false, near: false, foreground: true, interaction: 0, movie,
    enabled: enabled.value,
    update(next, play) {
      animate.value = play;
      state.value = next;
    },
  };

  function activate(): void {
    entry.interaction = ++interaction;
    schedule();
  }

  function rememberInteraction(): void {
    if (entry.active) activate();
  }

  watch(activeDialog, schedule);
  watch(enabled, value => {
    entry.enabled = value;
    schedule();
  }, { flush: "sync" });

  onMounted(() => {
    const element = host.value!;
    if (!entries.size) start();
    entries.set(element, entry);
    element.addEventListener("pointerdown", rememberInteraction);
    viewport?.observe(element);
    nearby?.observe(element);
    if (!viewport) entry.visible = true;
    schedule();
  });

  onBeforeUnmount(() => {
    const element = host.value!;
    element.removeEventListener("pointerdown", rememberInteraction);
    viewport?.unobserve(element);
    nearby?.unobserve(element);
    window.clearTimeout(entry.exitTimer);
    entries.delete(element);
    if (entries.size) schedule();
    else stop();
  });

  return { state, animate, activate };
}
