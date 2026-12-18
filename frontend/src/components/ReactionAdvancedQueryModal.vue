<script setup lang="ts">
import { ui, useMessage } from "@/i18n";
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { CircleHelp, Plus, Search, Trash2, X } from "@lucide/vue";
import { RouterLink } from "vue-router";

import { filterTooLarge } from "@/catalogFilterUrl";
import { api, type ChemistryValidationKind } from "@/api";
import ChemDoodleReactionEditor from "@/components/ChemDoodleReactionEditor.vue";
import ChemDoodleTopologyEditor from "@/components/ChemDoodleTopologyEditor.vue";
import QueryValidationIndicator from "@/components/QueryValidationIndicator.vue";
import {
  REACTION_QUERY_EXAMPLE,
  reactionQueryFieldOption,
  reactionQueryFieldOptions,
  type ReactionQueryCondition,
  type ReactionQueryExpressionCondition,
  type ReactionQueryExpression,
  type ReactionQueryField,
  type ReactionQueryFilters,
  type ReactionQueryLogicalOperator,
} from "@/reactionQuery";

const props = defineProps<{
  open: boolean;
  projectId: string | null;
  initialFilters?: ReactionQueryFilters;
}>();

const emit = defineEmits<{
  close: [];
  apply: [filters: ReactionQueryFilters];
}>();

const dialog = ref<HTMLElement | null>(null);
const conditions = ref<ReactionQueryCondition[]>([]);
const nextConditionId = ref(1);
const validationError = useMessage("");
const logicalOperator = ref<ReactionQueryLogicalOperator>("and");
type QueryValidationStatus = "idle" | "pending" | "valid" | "invalid";
interface ConditionValidationState {
  status: QueryValidationStatus;
  message: string;
}

const validationStates = ref<Record<number, ConditionValidationState>>({});
const validationTimers = new Map<number, number>();
const validationControllers = new Map<number, AbortController>();

function isExpressionCondition(
  condition: ReactionQueryExpressionCondition | ReactionQueryExpression,
): condition is ReactionQueryExpressionCondition {
  return "field" in condition;
}

function datetimeLocalValue(value: string): string {
  const parsed = new Date(value);
  if (Number.isNaN(parsed.valueOf())) return value.slice(0, 16);
  const pad = (part: number): string => String(part).padStart(2, "0");
  return `${parsed.getFullYear()}-${pad(parsed.getMonth() + 1)}-${pad(parsed.getDate())}T${pad(parsed.getHours())}:${pad(parsed.getMinutes())}`;
}

function clearConditionValidation(id: number): void {
  cancelValidationTimer(id);
  validationControllers.get(id)?.abort();
  validationControllers.delete(id);
  const next = { ...validationStates.value };
  delete next[id];
  validationStates.value = next;
}

function cancelValidationTimer(id: number): void {
  const timer = validationTimers.get(id);
  if (timer !== undefined) window.clearTimeout(timer);
  validationTimers.delete(id);
}

function validationInput(condition: ReactionQueryCondition): { kind: ChemistryValidationKind; value: string } | null {
  const kind = fieldKind(condition);
  if (kind === "reaction") return { kind: "rxn_smarts", value: condition.value.trim() };
  if (kind === "smarts") return { kind: "smarts", value: condition.value.trim() };
  if (kind === "mol_block") return { kind: "mol_block", value: condition.molfile.trim() };
  return null;
}

async function validateCondition(condition: ReactionQueryCondition): Promise<boolean> {
  const input = validationInput(condition);
  if (!input || !input.value) {
    validationStates.value = { ...validationStates.value, [condition.id]: { status: "idle", message: "" } };
    return true;
  }
  validationControllers.get(condition.id)?.abort();
  const controller = new AbortController();
  validationControllers.set(condition.id, controller);
  validationStates.value = { ...validationStates.value, [condition.id]: { status: "pending", get message() { return ui("validatingFormat"); } } };
  try {
    const result = await api.validateChemistryRepresentation(input, controller.signal);
    if (validationControllers.get(condition.id) !== controller) return false;
    validationStates.value = {
      ...validationStates.value,
      [condition.id]: result.valid
        ? { status: "valid", get message() { return ui("validFormat"); } }
        : { status: "invalid", get message() { return result.error ?? ui("couldNotParseInput"); } },
    };
    return result.valid;
  } catch {
    if (controller.signal.aborted) return false;
    validationStates.value = { ...validationStates.value, [condition.id]: { status: "invalid", get message() { return ui("validationTemporarilyUnavailable"); } } };
    return false;
  } finally {
    if (validationControllers.get(condition.id) === controller) validationControllers.delete(condition.id);
  }
}

function scheduleConditionValidation(condition: ReactionQueryCondition): void {
  const input = validationInput(condition);
  cancelValidationTimer(condition.id);
  validationControllers.get(condition.id)?.abort();
  validationControllers.delete(condition.id);
  if (!input || !input.value) {
    validationStates.value = { ...validationStates.value, [condition.id]: { status: "idle", message: "" } };
    return;
  }
  validationStates.value = { ...validationStates.value, [condition.id]: { status: "pending", get message() { return ui("waitingToValidate"); } } };
  validationTimers.set(condition.id, window.setTimeout(() => {
    validationTimers.delete(condition.id);
    void validateCondition(condition);
  }, 320));
}

function newCondition(field: ReactionQueryField = "rxn_smarts"): ReactionQueryCondition {
  return {
    id: nextConditionId.value++,
    field,
    value: field === "reactant_product_changed" ? "true" : "",
    reactantSmiles: "",
    productSmiles: "",
    molfile: "",
    negated: false,
  };
}

function conditionFromExpression(
  expressionCondition: ReactionQueryExpressionCondition,
): ReactionQueryCondition {
  const condition = newCondition(expressionCondition.field);
  const value = String(expressionCondition.value);
  condition.negated = expressionCondition.negated === true;
  if (fieldKind(condition) === "mol_block") {
    condition.molfile = value;
  } else if (fieldKind(condition) === "datetime") {
    condition.value = datetimeLocalValue(value);
  } else {
    condition.value = value;
  }
  return condition;
}

function initialExpressionConditions(): ReactionQueryCondition[] {
  const expression = props.initialFilters?.filterExpression;
  if (expression && expression.conditions.every(isExpressionCondition)) {
    return expression.conditions.map(conditionFromExpression);
  }
  // Statistics quick search stores its exact RXN condition as a flat field
  // instead of an expression. Keep that condition editable as well.
  if (props.initialFilters?.reactionSmarts) {
    return [conditionFromExpression({ field: "rxn_smarts", value: props.initialFilters.reactionSmarts })];
  }
  return [];
}

function reset(): void {
  for (const condition of conditions.value) clearConditionValidation(condition.id);
  nextConditionId.value = 1;
  const expression = props.initialFilters?.filterExpression;
  logicalOperator.value = expression?.operator ?? "and";
  const initialConditions = initialExpressionConditions();
  conditions.value = initialConditions.length ? initialConditions : [newCondition()];
  validationError.value = "";
}

function addCondition(): void {
  conditions.value.push(newCondition("reaction_key"));
  validationError.value = "";
}

function removeCondition(id: number): void {
  clearConditionValidation(id);
  conditions.value = conditions.value.filter((condition) => condition.id !== id);
  validationError.value = "";
}

function changeField(condition: ReactionQueryCondition): void {
  clearConditionValidation(condition.id);
  condition.value = condition.field === "reactant_product_changed" ? "true" : "";
  condition.reactantSmiles = "";
  condition.productSmiles = "";
  condition.molfile = "";
  condition.negated = false;
  validationError.value = "";
}

function fieldKind(condition: ReactionQueryCondition): string {
  return reactionQueryFieldOption(condition.field).kind;
}

function parseNumber(value: string | number): number | null {
  if (typeof value === "string" && !value.trim()) return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function parseDatetime(value: string): string | null {
  if (!value.trim()) return null;
  const parsed = new Date(value);
  return Number.isNaN(parsed.valueOf()) ? null : parsed.toISOString();
}

function buildFilters(): ReactionQueryFilters | null {
  const expressionConditions: ReactionQueryExpressionCondition[] = [];
  for (const condition of conditions.value) {
    let expressionValue: string | number | boolean;
    const structureInput = validationInput(condition);
    const structureValidation = validationStates.value[condition.id];
    if (fieldKind(condition) === "reaction") {
      expressionValue = condition.value.trim();
      if (!expressionValue) {
        validationError.value = () => ui("reactionInputRequired");
        return null;
      }
    } else if (fieldKind(condition) === "mol_block") {
      expressionValue = condition.molfile.trim();
      if (!expressionValue) {
        validationError.value = () => ui("drawTheStructureFor", reactionQueryFieldOption(condition.field).label);
        return null;
      }
    } else if (fieldKind(condition) === "number") {
      const parsed = parseNumber(condition.value);
      if (parsed === null) {
        validationError.value = () => ui("mustBeAFiniteNumber", reactionQueryFieldOption(condition.field).label);
        return null;
      }
      expressionValue = parsed;
    } else if (fieldKind(condition) === "datetime") {
      const parsed = parseDatetime(condition.value);
      if (parsed === null) {
        validationError.value = () => ui("mustBeAValidDateAndTime", reactionQueryFieldOption(condition.field).label);
        return null;
      }
      expressionValue = parsed;
    } else if (fieldKind(condition) === "boolean") {
      if (condition.value !== "true" && condition.value !== "false") {
        validationError.value = () => ui("selectTrueOrFalseFor", reactionQueryFieldOption(condition.field).label);
        return null;
      }
      expressionValue = condition.value === "true";
    } else {
      expressionValue = condition.value.trim();
      if (!expressionValue) {
        validationError.value = () => ui("enterAValueFor", reactionQueryFieldOption(condition.field).label);
        return null;
      }
    }
    if (structureInput && structureValidation?.status === "invalid") {
      validationError.value = () => structureValidation.message;
      return null;
    }
    if (structureInput && structureValidation?.status === "pending") {
      validationError.value = () => ui("waitForValidation");
      return null;
    }
    expressionConditions.push({
      field: condition.field,
      value: expressionValue,
      ...(condition.negated ? { negated: true } : {}),
    });
  }
  validationError.value = "";
  return {
    filterExpression: {
      operator: logicalOperator.value,
      conditions: expressionConditions,
    },
  };
}

async function apply(): Promise<void> {
  // Do not let a debounce callback start a second validation and abort the
  // immediate validation that gates query submission.
  for (const condition of conditions.value) cancelValidationTimer(condition.id);
  const validationResults = await Promise.all(conditions.value.map((condition) => validateCondition(condition)));
  if (!validationResults.every(Boolean)) {
    validationError.value = () => conditions.value
      .map((condition) => validationStates.value[condition.id])
      .find((state) => state?.status === "invalid")?.message ?? ui("invalidStructureConditions");
    return;
  }
  const filters = buildFilters();
  if (filters?.filterExpression && filterTooLarge(filters.filterExpression)) {
    validationError.value = () => ui("queryTooLong");
    return;
  }
  if (filters) emit("apply", filters);
}

function close(): void {
  emit("close");
}

function onKeydown(event: KeyboardEvent): void {
  if (event.key === "Escape" && props.open) close();
}

watch(
  () => props.open,
  (open) => {
    document.body.classList.toggle("drawer-open", open);
    if (open) {
      reset();
      void nextTick(() => dialog.value?.querySelector<HTMLSelectElement>("select")?.focus());
    }
  },
  { immediate: true },
);

onMounted(() => window.addEventListener("keydown", onKeydown));
onBeforeUnmount(() => {
  window.removeEventListener("keydown", onKeydown);
  document.body.classList.remove("drawer-open");
  for (const condition of conditions.value) clearConditionValidation(condition.id);
});

watch(
  conditions,
  (nextConditions) => {
    for (const condition of nextConditions) scheduleConditionValidation(condition);
  },
  { deep: true },
);
</script>

<template>
  <Teleport to="body">
    <Transition name="advanced-query-fade">
      <button
        v-if="open"
        class="advanced-query-backdrop"
        type="button"
        :aria-label="ui('closeAdvancedSearch')"
        @click="close"
      ></button>
    </Transition>
    <Transition name="advanced-query-panel">
      <section
        v-if="open"
        ref="dialog"
        class="advanced-query-dialog reaction-advanced-query-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="reaction-advanced-query-title"
      >
        <header class="advanced-query-header">
          <div>
            <span class="eyebrow">{{ ui('mappedSearchBuilder') }}</span>
            <h2 id="reaction-advanced-query-title">{{ ui('advancedSearch') }}</h2>
          </div>
          <div class="advanced-query-header-actions">
            <RouterLink class="icon-button" :to="{ name: 'reaction-query-help' }" :title="ui('viewReactionSearchHelp')" :aria-label="ui('viewReactionSearchHelp')">
              <CircleHelp :size="17" aria-hidden="true" />
            </RouterLink>
            <button class="icon-button" type="button" :title="ui('closeAdvancedSearch')" :aria-label="ui('closeAdvancedSearch')" @click="close">
              <X :size="18" aria-hidden="true" />
            </button>
          </div>
        </header>

        <div class="advanced-query-content">
          <div class="advanced-query-toolbar">
            <label class="advanced-query-logic">
              <span>{{ ui('combineConditions') }}</span>
              <select v-model="logicalOperator" :aria-label="ui('advancedReactionSearchLogic')">
                <option value="and">{{ ui('matchAllAnd') }}</option>
                <option value="or">{{ ui('matchAnyOr') }}</option>
              </select>
            </label>
            <button class="command-button command-button-muted" type="button" @click="addCondition">
              <Plus :size="15" aria-hidden="true" />{{ ui('addCondition') }}
            </button>
          </div>

          <div class="advanced-query-conditions">
            <div v-for="condition in conditions" :key="condition.id" class="advanced-query-row">
              <div class="advanced-query-row-header">
                <span class="advanced-query-index">{{ String(condition.id).padStart(2, "0") }}</span>
                <label :for="`reaction-advanced-query-field-${condition.id}`">{{ ui('field') }}</label>
                <select
                  :id="`reaction-advanced-query-field-${condition.id}`"
                  v-model="condition.field"
                  @change="changeField(condition)"
                >
                  <option v-for="option in reactionQueryFieldOptions" :key="option.value" :value="option.value">
                    {{ option.label }}
                  </option>
                </select>
                <label class="advanced-query-negation">
                  <input v-model="condition.negated" type="checkbox">
                  <span>{{ ui('excludeNot') }}</span>
                </label>
                <button
                  class="icon-button advanced-query-remove"
                  type="button"
                  :title="ui('removeCondition')"
                  :aria-label="ui('removeCondition')"
                  :disabled="conditions.length === 1"
                  @click="removeCondition(condition.id)"
                >
                  <Trash2 :size="15" aria-hidden="true" />
                </button>
              </div>

              <div
                class="advanced-query-value"
                :data-query-field="condition.field"
                :data-validation-status="validationStates[condition.id]?.status ?? 'idle'"
              >
                <ChemDoodleReactionEditor v-if="fieldKind(condition) === 'reaction'" v-model="condition.value" :height="250">
                  <template #validation>
                    <QueryValidationIndicator
                      :status="validationStates[condition.id]?.status ?? 'idle'"
                      :message="validationStates[condition.id]?.message ?? ''"
                    />
                  </template>
                </ChemDoodleReactionEditor>
                <ChemDoodleTopologyEditor
                  v-else-if="fieldKind(condition) === 'mol_block'"
                  v-model="condition.value"
                  v-model:molfile="condition.molfile"
                  :height="210"
                >
                  <template #validation>
                    <QueryValidationIndicator
                      :status="validationStates[condition.id]?.status ?? 'idle'"
                      :message="validationStates[condition.id]?.message ?? ''"
                    />
                  </template>
                </ChemDoodleTopologyEditor>
                <select v-else-if="fieldKind(condition) === 'class'" v-model="condition.value" :aria-label="ui('reactionClassCondition')">
                  <option value="" disabled>{{ ui('selectReactionClass') }}</option>
                  <option value="cycloaddition">{{ ui('cycloaddition') }}</option>
                </select>
                <select v-else-if="fieldKind(condition) === 'boolean'" v-model="condition.value" :aria-label="ui('conditionValue', reactionQueryFieldOption(condition.field).label)">
                  <option value="true">{{ ui('yes') }}</option>
                  <option value="false">{{ ui('no') }}</option>
                </select>
                <div v-else class="query-input-with-validation">
                  <input
                    v-model="condition.value"
                    :type="fieldKind(condition) === 'number' ? 'number' : fieldKind(condition) === 'datetime' ? 'datetime-local' : 'text'"
                    :step="fieldKind(condition) === 'number' ? '0.1' : undefined"
                    :placeholder="fieldKind(condition) === 'smarts' ? '[C;H2]=[C;H2]' : fieldKind(condition) === 'text' ? ui('enterAValue') : undefined"
                    :aria-label="ui('conditionValue', reactionQueryFieldOption(condition.field).label)"
                    :aria-invalid="validationStates[condition.id]?.status === 'invalid'"
                  >
                  <QueryValidationIndicator
                    v-if="fieldKind(condition) === 'smarts'"
                    :status="validationStates[condition.id]?.status ?? 'idle'"
                    :message="validationStates[condition.id]?.message ?? ''"
                  />
                </div>
                <button
                  v-if="fieldKind(condition) === 'reaction' && !condition.value"
                  type="button"
                  class="text-button"
                  @click="condition.value = REACTION_QUERY_EXAMPLE"
                >{{ ui('insertReactionExample') }}</button>
              </div>
            </div>
          </div>

          <p v-if="validationError" class="advanced-query-error" role="alert">{{ validationError }}</p>
          <p v-if="projectId" class="advanced-query-context">{{ ui('currentProjectLabel') }}<code>{{ projectId }}</code></p>
        </div>

        <footer class="advanced-query-footer">
          <button class="command-button command-button-muted" type="button" @click="close">{{ ui('cancel') }}</button>
          <button class="command-button" type="button" @click="apply">
            <Search :size="15" aria-hidden="true" />{{ ui('applyAdvancedSearch') }}
          </button>
        </footer>
      </section>
    </Transition>
  </Teleport>
</template>
