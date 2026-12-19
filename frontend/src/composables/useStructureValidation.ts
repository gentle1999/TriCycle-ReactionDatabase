import { onScopeDispose, shallowRef, toValue, watch, type MaybeRefOrGetter } from "vue";

import { api, type ChemistryValidationKind } from "@/api";
import { ui } from "@/i18n";

export interface ValidationState {
  status: "idle" | "pending" | "valid" | "invalid";
  message: string;
}

export interface StructureInput {
  kind: ChemistryValidationKind;
  value: string;
}

const generic = ["validatingFormat", "validFormat", "couldNotParseInput"] as const;
const quickMessages = {
  smiles: ["validatingSmiles", "validSmiles", "couldNotParseSmiles"],
  smarts: generic,
  rxn_smiles: ["validatingReaction", "validReaction", "couldNotParseTheReaction"],
} as const;
type QuickFormat = keyof typeof quickMessages;

export function createStructureCheck(quick = false) {
  const validation = shallowRef<ValidationState>({ status: "idle", message: "" });
  let input: StructureInput | null = null;
  let timer: number | undefined;
  let pending: { controller: AbortController; result: Promise<boolean> } | undefined;

  function cancel() {
    window.clearTimeout(timer);
    pending?.controller.abort();
    pending = undefined;
  }

  async function check(current: StructureInput, controller: AbortController) {
    const labels = quick && (current.kind === "smiles" || current.kind === "rxn_smiles")
      ? quickMessages[current.kind] : generic;
    const [checking, valid, invalid] = labels;
    validation.value = { status: "pending", get message() { return ui(checking); } };
    try {
      const result = await api.validateChemistryRepresentation(current, controller.signal);
      if (controller.signal.aborted) return false;
      validation.value = result.valid
        ? { status: "valid", get message() { return ui(valid); } }
        : { status: "invalid", get message() { return result.error ?? ui(invalid); } };
      return result.valid;
    } catch {
      if (!controller.signal.aborted) {
        validation.value = { status: "invalid", get message() { return ui("validationTemporarilyUnavailable"); } };
      }
      return false;
    } finally {
      if (pending?.controller === controller) pending = undefined;
    }
  }

  async function validate(): Promise<boolean> {
    if (!input?.value || validation.value.status === "valid") return true;
    if (input.kind === "rxn_smiles" && !input.value.includes(">>")) return false;
    // Applying a filter while its debounce is pending starts it immediately.
    // If the request already started, reuse it instead of racing it.
    if (pending) return pending.result;
    window.clearTimeout(timer);
    const controller = new AbortController();
    pending = { controller, result: check(input, controller) };
    return pending.result;
  }

  function schedule(next: StructureInput | null) {
    if (input?.kind === next?.kind && input?.value === next?.value) return;
    cancel();
    input = next;
    if (!input?.value) {
      validation.value = { status: "idle", message: "" };
    } else if (input.kind === "rxn_smiles" && !input.value.includes(">>")) {
      validation.value = { status: "invalid", get message() { return ui("useTheFormatReactantsProducts"); } };
    } else {
      validation.value = { status: "pending", get message() { return ui("waitingToValidate"); } };
      timer = window.setTimeout(validate, 320);
    }
  }

  return { validation, validate, schedule, cancel };
}

export function useStructureValidation(input: MaybeRefOrGetter<string>, kind: MaybeRefOrGetter<QuickFormat | null>) {
  const { validation, validate, schedule, cancel } = createStructureCheck(true);
  watch([() => toValue(input).trim(), () => toValue(kind)], ([value, kind]) => {
    schedule(kind ? { kind, value } : null);
  }, { immediate: true, flush: "sync" });
  onScopeDispose(cancel);
  return { validation, validate };
}
