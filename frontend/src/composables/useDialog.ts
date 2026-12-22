import { computed, shallowReactive, watch, type Ref } from "vue";

const openPanels = shallowReactive<HTMLElement[]>([]);
export const activeDialog = computed(() => openPanels.at(-1));
const focusable = "button, a[href], input, select, textarea, [tabindex], [contenteditable=true]";

// Panels share the document scroll lock. Only the top panel owns Escape and
// Tab, even if another drawer is still mounted under it.
export function useDialog(
  panel: Readonly<Ref<HTMLElement | null>>,
  close: () => void,
  initialFocus?: string,
) {
  watch(panel, (element, _, onCleanup) => {
    if (!element) return;
    const previous = document.activeElement;
    const covered = openPanels.at(-1);
    if (covered) covered.inert = true;
    openPanels.push(element);
    document.body.classList.add("drawer-open");
    const target = initialFocus ? element.querySelector<HTMLElement>(initialFocus) : null;
    (target ?? element).focus({ preventScroll: true });

    function onKeydown(event: KeyboardEvent) {
      if (event.defaultPrevented || openPanels.at(-1) !== element) return;
      if (event.key === "Escape") {
        event.preventDefault();
        close();
        return;
      }
      if (event.key !== "Tab" || !element) return;
      const controls = Array.from(element.querySelectorAll<HTMLElement>(focusable))
        .filter(item => item.tabIndex >= 0 && !item.matches(":disabled") && item.getClientRects().length);
      const first = controls[0] ?? element;
      const last = controls.at(-1) ?? element;
      const current = document.activeElement;
      if (current === (event.shiftKey ? first : last) || current === element || !element.contains(current)) {
        event.preventDefault();
        (event.shiftKey ? last : first).focus();
      }
    }

    window.addEventListener("keydown", onKeydown);
    onCleanup(() => {
      window.removeEventListener("keydown", onKeydown);
      const top = openPanels.at(-1) === element;
      openPanels.splice(openPanels.indexOf(element), 1);
      const active = openPanels.at(-1);
      if (active) active.inert = false;
      else document.body.classList.remove("drawer-open");
      if (top && previous instanceof HTMLElement && previous.isConnected) previous.focus({ preventScroll: true });
    });
  }, { flush: "post" });
}
