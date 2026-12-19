<script setup lang="ts" generic="Field extends string">
import { ui } from "@/i18n";
import { ref, watch, type Ref } from "vue";
import { Plus, Trash2 } from "@lucide/vue";
import StructureQueryHelpLink from "@/components/StructureQueryHelpLink.vue";

import { filterTooLarge } from "@/catalogFilterUrl";
import { useConditionValidation } from "@/composables/useConditionValidation";
import type { StructureInput } from "@/composables/useStructureValidation";
import ChemDoodleTopologyEditor from "@/components/ChemDoodleTopologyEditor.vue";
import AdvancedQueryDialog from "@/components/AdvancedQueryDialog.vue";
import QueryValidationIndicator from "@/components/QueryValidationIndicator.vue";
import { labelFor } from "@/format";
import { validStructureNumber, type StructureCondition, type StructureExpression, type StructureFieldOption } from "@/structureQuery";

type Draft = { id: number; field: Field; value: string; molfile: string; negated: boolean };

const props = defineProps<{
  open: boolean;
  projectId: string | null;
  catalog: "geometry" | "topology";
  fields: StructureFieldOption<Field>[];
  firstField: Field;
  nextField: Field;
  expression?: StructureExpression<Field>;
  validateExpression?: (expression: StructureExpression<Field>) => string;
  maxConditions?: number;
}>();

const emit = defineEmits<{
  close: [];
  apply: [expression: StructureExpression<Field>];
}>();

const conditions = ref([]) as Ref<Draft[]>;
const nextConditionId = ref(1);
const logicalOperator = ref<"and" | "or">("and");
const { validationError, validationStates, validateAll } = useConditionValidation(
  () => props.open, conditions, validationInput,
);

function fieldOption(field: Field) {
  return props.fields.find(option => option.value === field)!;
}

function inputValue(condition: Draft): string {
  const raw = String(condition.value);
  // The first three lines of a MOL block are positional, even if blank.
  return fieldKind(condition) === "mol_block" ? raw : raw.trim();
}

function validationInput(condition: Draft): StructureInput | null {
  const kind = fieldKind(condition);
  const value = inputValue(condition);
  if (kind === "smiles") return { kind: "smiles", value };
  if (kind === "smarts") return { kind: "smarts", value };
  if (kind === "mol_block") return { kind: "mol_block", value };
  return null;
}

function initialValue(field: Field): string {
  if (field === "thermodynamic_only") return "true";
  if (field === "imaginary_frequency_status") return "present";
  return fieldOption(field).choices?.[0] ?? "";
}

function newCondition(field: Field = props.firstField): Draft {
  return { id: nextConditionId.value++, field, value: initialValue(field), molfile: "", negated: false };
}

function conditionFromExpression(
  expressionCondition: StructureCondition<Field>,
): Draft {
  const condition = newCondition(expressionCondition.field);
  condition.value = String(expressionCondition.value);
  condition.negated = expressionCondition.negated === true;
  return condition;
}

function reset(): void {
  nextConditionId.value = 1;
  const expression = props.expression;
  logicalOperator.value = expression?.operator ?? "and";
  const initialConditions = expression?.conditions.map(conditionFromExpression) ?? [];
  conditions.value = initialConditions.length ? initialConditions : [newCondition()];
  validationError.value = "";
}

function addCondition(): void {
  conditions.value.push(newCondition(props.nextField));
  validationError.value = "";
}

function removeCondition(id: number): void {
  conditions.value = conditions.value.filter((condition) => condition.id !== id);
  validationError.value = "";
}

function changeField(condition: Draft): void {
  condition.value = initialValue(condition.field);
  condition.molfile = "";
  condition.negated = false;
  validationError.value = "";
}

function fieldKind(condition: Draft): string {
  return fieldOption(condition.field).kind;
}

function buildExpression(): StructureExpression<Field> | null {
  const expressionConditions: StructureCondition<Field>[] = [];
  let minimumAtomCount: number | undefined;
  let maximumAtomCount: number | undefined;
  for (const condition of conditions.value) {
    const value = inputValue(condition);
    if (!value.trim()) {
      validationError.value = () => ui("enterAValueFor", fieldOption(condition.field).label);
      return null;
    }
    let expressionValue: StructureCondition<Field>["value"] = value;
    const option = fieldOption(condition.field);
    if (option.kind === "boolean") {
      expressionValue = true;
    } else if (option.kind === "integer" || option.kind === "number") {
      const parsed = Number(value);
      if (!validStructureNumber(option, parsed)) {
        validationError.value = () => props.catalog === "geometry" ? ui("atomCountMustBeAPositiveInteger") : ui("topologyInvalid");
        return null;
      }
      expressionValue = parsed;
      if (!condition.negated && condition.field === "minimum_atom_count") minimumAtomCount = parsed;
      if (!condition.negated && condition.field === "maximum_atom_count") maximumAtomCount = parsed;
    }
    expressionConditions.push({
      field: condition.field,
      value: expressionValue,
      ...(condition.negated ? { negated: true } : {}),
    });
  }
  if (
    logicalOperator.value === "and"
    && minimumAtomCount !== undefined
    && maximumAtomCount !== undefined
    && minimumAtomCount > maximumAtomCount
  ) {
    validationError.value = () => ui("invalidAtomRange");
    return null;
  }
  validationError.value = "";
  return { operator: logicalOperator.value, conditions: expressionConditions };
}

async function apply(): Promise<void> {
  if (!await validateAll()) return;
  const expression = buildExpression();
  if (!expression) return;
  const error = props.validateExpression?.(expression);
  if (error) {
    validationError.value = error;
    return;
  }
  if (filterTooLarge(expression)) {
    validationError.value = () => ui("queryTooLong");
    return;
  }
  emit("apply", expression);
}

watch(() => props.open, open => {
  if (open) reset();
}, { immediate: true });
</script>

<template>
  <AdvancedQueryDialog
    :open="open"
    title-id="advanced-query-title"
    :title="ui('advancedSearch')"
    :eyebrow="catalog === 'geometry' ? ui('geometryBuilder') : ui('molecularTopology')"
    :close-label="ui('closeAdvancedSearch')"
    :apply-label="ui('applyAdvancedSearch')"
    @close="emit('close')"
    @apply="apply"
  >
    <template #help>
      <StructureQueryHelpLink :catalog="catalog" advanced />
    </template>
    <div class="advanced-query-toolbar">
      <label class="advanced-query-logic">
        <span>{{ ui('combineConditions') }}</span>
        <select v-model="logicalOperator" :aria-label="ui('advancedSearchLogic')">
          <option value="and">{{ ui('matchAllAnd') }}</option>
          <option value="or">{{ ui('matchAnyOr') }}</option>
        </select>
      </label>
      <button class="command-button command-button-muted" type="button" :disabled="maxConditions !== undefined && conditions.length >= maxConditions" @click="addCondition">
        <Plus :size="15" aria-hidden="true" />{{ ui('addCondition') }}
      </button>
    </div>

    <div class="advanced-query-conditions">
      <div v-for="condition in conditions" :key="condition.id" class="advanced-query-row">
        <div class="advanced-query-row-header">
          <span class="advanced-query-index">{{ String(condition.id).padStart(2, "0") }}</span>
          <label :for="`advanced-query-field-${condition.id}`">{{ ui('field') }}</label>
          <select
            :id="`advanced-query-field-${condition.id}`"
            v-model="condition.field"
            @change="changeField(condition)"
          >
            <option v-for="option in fields" :key="option.value" :value="option.value">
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

        <div class="advanced-query-value" :data-query-field="condition.field" :data-validation-status="validationStates[condition.id]?.status ?? 'idle'">
          <ChemDoodleTopologyEditor
            v-if="fieldKind(condition) === 'smiles'"
            v-model="condition.value"
            v-model:molfile="condition.molfile"
            :height="230"
          >
            <template #validation><QueryValidationIndicator :status="validationStates[condition.id]?.status ?? 'idle'" :message="validationStates[condition.id]?.message ?? ''" /></template>
          </ChemDoodleTopologyEditor>
          <div v-else-if="fieldKind(condition) === 'mol_block'" class="query-textarea-with-validation">
            <textarea v-model="condition.value" rows="9" :placeholder="ui('pasteAVVMolBlock')" aria-label="MOL Block" :aria-invalid="validationStates[condition.id]?.status === 'invalid'"></textarea>
            <QueryValidationIndicator :status="validationStates[condition.id]?.status ?? 'idle'" :message="validationStates[condition.id]?.message ?? ''" />
          </div>
          <select v-else-if="fieldKind(condition) === 'boolean'" v-model="condition.value" :aria-label="ui('thermodynamicDataFilter')">
            <option value="true">{{ ui('withThermodynamicDataOnly') }}</option>
          </select>
          <select v-else-if="fieldKind(condition) === 'status'" v-model="condition.value" :aria-label="ui('imaginaryFrequencyFilter')">
            <option value="transition_state">{{ ui('transitionState') }}</option>
            <option value="present">{{ ui('withImaginaryFrequencies') }}</option>
            <option value="absent">{{ ui('noImaginaryFrequencies') }}</option>
            <option value="unavailable">{{ ui('frequencyDataUnavailable') }}</option>
          </select>
          <select v-else-if="fieldKind(condition) === 'choice'" v-model="condition.value" :aria-label="ui('conditionValue', fieldOption(condition.field).label)">
            <option v-for="choice in fieldOption(condition.field).choices" :key="choice" :value="choice">{{ labelFor(choice) }}</option>
          </select>
          <div v-else class="query-input-with-validation">
            <input v-model="condition.value" :type="['number', 'integer'].includes(fieldKind(condition)) ? 'number' : 'text'"
              :min="fieldOption(condition.field).min" :step="fieldKind(condition) === 'integer' ? 1 : 'any'"
              :placeholder="fieldKind(condition) === 'smarts' ? '[C;H2]=[C;H2]' : ui('enterAValue')" :aria-label="ui('conditionValue', fieldOption(condition.field).label)" :aria-invalid="validationStates[condition.id]?.status === 'invalid'">
            <QueryValidationIndicator v-if="fieldKind(condition) === 'smarts'" :status="validationStates[condition.id]?.status ?? 'idle'" :message="validationStates[condition.id]?.message ?? ''" />
          </div>
        </div>
      </div>
    </div>

    <p v-if="validationError" class="advanced-query-error" role="alert">{{ validationError }}</p>
    <p v-if="projectId" class="advanced-query-context">{{ ui('currentProjectLabel') }}<code>{{ projectId }}</code></p>
  </AdvancedQueryDialog>
</template>
