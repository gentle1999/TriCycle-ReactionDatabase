import { onBeforeUnmount, ref, watch, type Ref } from "vue";

import { api } from "@/api";
import { ui } from "@/i18n";

type Status = "idle" | "pending" | "valid" | "invalid";

export function useStructureValidation(input: Ref<string>, kind: () => "smiles" | "smarts" | null) {
  const validation = ref<{ status: Status; message: string }>({ status: "idle", message: "" });
  let timer: number | undefined;
  let controller: AbortController | undefined;

  function cancel() {
    window.clearTimeout(timer);
    controller?.abort();
    controller = undefined;
  }

  async function validate(): Promise<boolean> {
    const value = input.value.trim();
    const format = kind();
    if (!value || !format || validation.value.status === "valid") return true;
    cancel();
    const request = new AbortController();
    controller = request;
    const smiles = format === "smiles";
    validation.value = { status: "pending", get message() { return ui(smiles ? "validatingSmiles" : "validatingFormat"); } };
    try {
      const result = await api.validateChemistryRepresentation({ kind: format, value }, request.signal);
      if (request.signal.aborted) return false;
      validation.value = result.valid
        ? { status: "valid", get message() { return ui(smiles ? "validSmiles" : "validFormat"); } }
        : { status: "invalid", get message() { return result.error ?? ui(smiles ? "couldNotParseSmiles" : "couldNotParseInput"); } };
      return result.valid;
    } catch {
      if (!request.signal.aborted) {
        validation.value = { status: "invalid", get message() { return ui("validationTemporarilyUnavailable"); } };
      }
      return false;
    } finally {
      if (controller === request) controller = undefined;
    }
  }

  watch([input, kind], ([value, format]) => {
    cancel();
    if (!value.trim() || !format) {
      validation.value = { status: "idle", message: "" };
      return;
    }
    validation.value = { status: "pending", get message() { return ui("waitingToValidate"); } };
    timer = window.setTimeout(validate, 320);
  }, { immediate: true, flush: "sync" });
  onBeforeUnmount(cancel);
  return { validation, validate };
}
