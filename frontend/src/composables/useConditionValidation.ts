import { computed, onScopeDispose, shallowReactive, watch, type Ref } from "vue";

import { ui, useMessage } from "@/i18n";
import { createStructureCheck, type StructureInput } from "./useStructureValidation";

// A change to one row must not restart validation for every other row.
export function useConditionValidation<Row extends { id: number }>(
  open: () => boolean,
  rows: Readonly<Ref<Row[]>>,
  inputFor: (row: Row) => StructureInput | null,
) {
  const checks = shallowReactive(new Map<number, ReturnType<typeof createStructureCheck>>());
  const validationStates = computed(() => Object.fromEntries(
    Array.from(checks, ([id, check]) => [id, check.validation.value]),
  ));
  const validationError = useMessage("");
  let version = 0;

  function clear() {
    version++;
    for (const check of checks.values()) check.cancel();
    checks.clear();
  }

  watch(() => open() ? rows.value.map(row => ({ id: row.id, input: inputFor(row) })) : [], inputs => {
    version++;
    const active = new Set(inputs.map(row => row.id));
    for (const [id, check] of checks) {
      if (active.has(id)) continue;
      check.cancel();
      checks.delete(id);
    }
    for (const { id, input } of inputs) {
      const check = checks.get(id) ?? createStructureCheck();
      checks.set(id, check);
      check.schedule(input);
    }
  }, { immediate: true });
  onScopeDispose(clear);

  async function validateAll() {
    const current = ++version;
    const results = await Promise.all(Array.from(checks.values(), check => check.validate()));
    if (current !== version || !open()) return false;
    if (results.every(Boolean)) return true;
    validationError.value = () => rows.value
      .map(row => validationStates.value[row.id])
      .find(state => state?.status === "invalid")?.message ?? ui("invalidStructureConditions");
    return false;
  }

  return { validationError, validationStates, validateAll };
}
