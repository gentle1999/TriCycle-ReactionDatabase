<script setup lang="ts">
import { ui, useMessage } from "@/i18n";
import { computed, ref, watch } from "vue";
import { CircleHelp, Plus, Trash2 } from "@lucide/vue";
import { RouterLink } from "vue-router";

import { artifactFilterKeys, artifactIdPattern, contentHashPattern } from "@/artifactFilters";
import type { ValidationState } from "@/composables/useStructureValidation";
import AdvancedQueryDialog from "@/components/AdvancedQueryDialog.vue";
import QueryValidationIndicator from "@/components/QueryValidationIndicator.vue";
import {
  artifactKindOptions,
  artifactQueryFieldOption,
  artifactQueryFieldOptions,
  emptyArtifactFilters,
  ingestionStatusOptions,
  storageStatusOptions,
  type ArtifactFilterValues,
  type ArtifactQueryCondition,
  type ArtifactQueryField,
} from "@/artifactQuery";

const props = defineProps<{
  open: boolean;
  initialFilters: ArtifactFilterValues;
}>();

const emit = defineEmits<{
  close: [];
  apply: [filters: ArtifactFilterValues];
}>();

const conditions = ref<ArtifactQueryCondition[]>([]);
const nextConditionId = ref(1);
const validationError = useMessage("");
const validationStates = computed(() => Object.fromEntries(
  conditions.value.map(condition => [condition.id, validationFor(condition)]),
));

function newCondition(field: ArtifactQueryField = "artifact_id", value = ""): ArtifactQueryCondition {
  return { id: nextConditionId.value++, field, value };
}

function reset(): void {
  nextConditionId.value = 1;
  conditions.value = artifactQueryFieldOptions.flatMap(({ value: field }) => {
    const value = props.initialFilters[artifactFilterKeys[field]];
    return value ? [newCondition(field, value)] : [];
  });
  if (!conditions.value.length) conditions.value = [newCondition()];
  validationError.value = "";
}

function addCondition(): void {
  const used = new Set(conditions.value.map((condition) => condition.field));
  const next = artifactQueryFieldOptions.find((option) => !used.has(option.value));
  if (!next) return;
  conditions.value.push(newCondition(next.value));
  validationError.value = "";
}

function removeCondition(id: number): void {
  conditions.value = conditions.value.filter((condition) => condition.id !== id);
  if (!conditions.value.length) conditions.value = [newCondition()];
  validationError.value = "";
}

function changeField(condition: ArtifactQueryCondition): void {
  condition.value = "";
  validationError.value = "";
}

function fieldKind(condition: ArtifactQueryCondition): string {
  return artifactQueryFieldOption(condition.field).kind;
}

function validationFor(condition: ArtifactQueryCondition): ValidationState {
  const value = condition.value.trim();
  if (!value || fieldKind(condition) !== "identifier") return { status: "idle", message: "" };
  if (condition.field === "artifact_id") {
    const valid = artifactIdPattern.test(value);
    return valid
      ? { status: "valid", get message() { return ui("validFileId"); } }
      : { status: "invalid", get message() { return ui("theFileIdMustBeAUuid"); } };
  }
  const valid = contentHashPattern.test(value);
  return valid
    ? { status: "valid", get message() { return ui("validSha"); } }
    : { status: "invalid", get message() { return ui("shaMustContainHexadecimalDigits"); } };
}

function buildFilters(): ArtifactFilterValues | null {
  const filters = emptyArtifactFilters();
  for (const condition of conditions.value) {
    const value = condition.value.trim();
    if (!value) {
      validationError.value = () => ui("enterAValueFor", artifactQueryFieldOption(condition.field).label);
      return null;
    }
    const validation = validationStates.value[condition.id];
    if (validation.status === "invalid") {
      validationError.value = () => validation.message;
      return null;
    }
    filters[artifactFilterKeys[condition.field]] = value;
  }
  validationError.value = "";
  return filters;
}

function apply(): void {
  const filters = buildFilters();
  if (filters) emit("apply", filters);
}

watch(() => props.open, open => {
  if (open) reset();
}, { immediate: true });
</script>

<template>
  <AdvancedQueryDialog
    :open="open"
    panel-class="artifact-advanced-query-dialog"
    title-id="artifact-advanced-query-title"
    :title="ui('advancedFilters')"
    :eyebrow="ui('fileBuilder')"
    :close-label="ui('closeAdvancedFilters')"
    :backdrop-label="ui('closeAdvancedFileFilters')"
    :apply-label="ui('applyFilters')"
    @close="emit('close')"
    @apply="apply"
  >
    <template #help>
      <RouterLink class="icon-button" :to="{ name: 'artifact-query-help' }" :title="ui('viewFileSearchHelp')" :aria-label="ui('viewFileSearchHelp')">
        <CircleHelp :size="17" aria-hidden="true" />
      </RouterLink>
    </template>
    <div class="advanced-query-toolbar">
      <div class="advanced-query-logic"><span>{{ ui('combineConditions') }}</span><strong>{{ ui('matchAllAnd') }}</strong></div>
      <button class="command-button command-button-muted" type="button" :disabled="conditions.length >= artifactQueryFieldOptions.length" @click="addCondition">
        <Plus :size="15" aria-hidden="true" />{{ ui('addCondition') }}
      </button>
    </div>
    <p class="advanced-query-context">{{ ui('artifactFilterLogic') }}</p>

    <div class="advanced-query-conditions">
      <div v-for="condition in conditions" :key="condition.id" class="advanced-query-row">
        <div class="advanced-query-row-header">
          <span class="advanced-query-index">{{ String(condition.id).padStart(2, "0") }}</span>
          <label :for="`artifact-advanced-query-field-${condition.id}`">{{ ui('field') }}</label>
          <select :id="`artifact-advanced-query-field-${condition.id}`" v-model="condition.field" @change="changeField(condition)">
            <option v-for="option in artifactQueryFieldOptions" :key="option.value" :value="option.value" :disabled="option.value !== condition.field && conditions.some((item) => item.field === option.value)">{{ option.label }}</option>
          </select>
          <button class="icon-button advanced-query-remove" type="button" :title="ui('removeCondition')" :aria-label="ui('removeCondition')" :disabled="conditions.length === 1" @click="removeCondition(condition.id)">
            <Trash2 :size="15" aria-hidden="true" />
          </button>
        </div>
        <div class="advanced-query-value" :data-validation-status="validationStates[condition.id]?.status ?? 'idle'">
          <div v-if="fieldKind(condition) === 'identifier'" class="query-input-with-validation">
            <input v-model="condition.value" type="text" :placeholder="condition.field === 'artifact_id' ? ui('uuidExample') : ui('digitHexadecimalSha')" :aria-label="ui('conditionValue', artifactQueryFieldOption(condition.field).label)" :aria-invalid="validationStates[condition.id]?.status === 'invalid'">
            <QueryValidationIndicator :status="validationStates[condition.id]?.status ?? 'idle'" :message="validationStates[condition.id]?.message ?? ''" />
          </div>
          <select v-else-if="condition.field === 'artifact_kind'" v-model="condition.value" :aria-label="ui('conditionValue', artifactQueryFieldOption(condition.field).label)">
            <option value="">{{ ui('selectFileType') }}</option>
            <option v-for="option in artifactKindOptions" :key="option.value" :value="option.value">{{ option.label }}</option>
          </select>
          <select v-else-if="condition.field === 'storage_status'" v-model="condition.value" :aria-label="ui('conditionValue', artifactQueryFieldOption(condition.field).label)">
            <option value="">{{ ui('selectStorageStatus') }}</option>
            <option v-for="option in storageStatusOptions" :key="option.value" :value="option.value">{{ option.label }}</option>
          </select>
          <select v-else-if="condition.field === 'ingestion_status'" v-model="condition.value" :aria-label="ui('conditionValue', artifactQueryFieldOption(condition.field).label)">
            <option value="">{{ ui('selectParseStatus') }}</option>
            <option v-for="option in ingestionStatusOptions" :key="option.value" :value="option.value">{{ option.label }}</option>
          </select>
          <input v-else v-model="condition.value" type="text" :placeholder="ui('enterPartOfAFilename')" :aria-label="ui('conditionValue', artifactQueryFieldOption(condition.field).label)">
        </div>
      </div>
    </div>
    <p v-if="validationError" class="advanced-query-error" role="alert">{{ validationError }}</p>
  </AdvancedQueryDialog>
</template>
