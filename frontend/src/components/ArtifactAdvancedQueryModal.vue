<script setup lang="ts">
import { ui, useMessage } from "@/i18n";
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { CircleHelp, Plus, Search, Trash2, X } from "@lucide/vue";
import { RouterLink } from "vue-router";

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

type QueryValidationStatus = "idle" | "pending" | "valid" | "invalid";
interface ConditionValidationState {
  status: QueryValidationStatus;
  message: string;
}

const dialog = ref<HTMLElement | null>(null);
const conditions = ref<ArtifactQueryCondition[]>([]);
const nextConditionId = ref(1);
const validationError = useMessage("");
const validationStates = ref<Record<number, ConditionValidationState>>({});
const validationTimers = new Map<number, number>();

function clearConditionValidation(id: number): void {
  const timer = validationTimers.get(id);
  if (timer !== undefined) window.clearTimeout(timer);
  validationTimers.delete(id);
  const next = { ...validationStates.value };
  delete next[id];
  validationStates.value = next;
}

function newCondition(field: ArtifactQueryField = "artifact_id", value = ""): ArtifactQueryCondition {
  return { id: nextConditionId.value++, field, value };
}

function reset(): void {
  for (const condition of conditions.value) clearConditionValidation(condition.id);
  nextConditionId.value = 1;
  const initial = props.initialFilters;
  const values: Array<[ArtifactQueryField, string | null]> = [
    ["artifact_id", initial.artifactId],
    ["content_sha256", initial.contentSha256],
    ["original_filename_contains", initial.originalFilenameContains],
    ["artifact_kind", initial.artifactKind],
    ["storage_status", initial.storageStatus],
    ["ingestion_status", initial.ingestionStatus],
  ];
  conditions.value = values
    .filter(([, value]) => Boolean(value))
    .map(([field, value]) => newCondition(field, value ?? ""));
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
  clearConditionValidation(id);
  conditions.value = conditions.value.filter((condition) => condition.id !== id);
  if (!conditions.value.length) conditions.value = [newCondition()];
  validationError.value = "";
}

function changeField(condition: ArtifactQueryCondition): void {
  clearConditionValidation(condition.id);
  condition.value = "";
  validationError.value = "";
}

function fieldKind(condition: ArtifactQueryCondition): string {
  return artifactQueryFieldOption(condition.field).kind;
}

function validationFor(condition: ArtifactQueryCondition): ConditionValidationState {
  const value = condition.value.trim();
  if (!value || fieldKind(condition) !== "identifier") return { status: "idle", message: "" };
  if (condition.field === "artifact_id") {
    const valid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value);
    return valid
      ? { status: "valid", get message() { return ui("validFileId"); } }
      : { status: "invalid", get message() { return ui("theFileIdMustBeAUuid"); } };
  }
  const valid = /^[0-9a-f]{64}$/i.test(value);
  return valid
    ? { status: "valid", get message() { return ui("validSha"); } }
    : { status: "invalid", get message() { return ui("shaMustContainHexadecimalDigits"); } };
}

function scheduleValidation(condition: ArtifactQueryCondition): void {
  const timer = validationTimers.get(condition.id);
  if (timer !== undefined) window.clearTimeout(timer);
  validationTimers.delete(condition.id);
  const immediate = validationFor(condition);
  if (immediate.status === "idle") {
    const next = { ...validationStates.value, [condition.id]: immediate };
    validationStates.value = next;
    return;
  }
  validationStates.value = { ...validationStates.value, [condition.id]: { status: "pending", get message() { return ui("waitingToValidate"); } } };
  validationTimers.set(condition.id, window.setTimeout(() => {
    validationTimers.delete(condition.id);
    validationStates.value = { ...validationStates.value, [condition.id]: validationFor(condition) };
  }, 180));
}

function buildFilters(): ArtifactFilterValues | null {
  const filters = emptyArtifactFilters();
  for (const condition of conditions.value) {
    const value = condition.value.trim();
    if (!value) {
      validationError.value = () => ui("enterAValueFor", artifactQueryFieldOption(condition.field).label);
      return null;
    }
    const validation = validationFor(condition);
    validationStates.value = { ...validationStates.value, [condition.id]: validation };
    if (validation.status === "invalid") {
      validationError.value = () => validation.message;
      return null;
    }
    if (condition.field === "artifact_id") filters.artifactId = value;
    if (condition.field === "content_sha256") filters.contentSha256 = value;
    if (condition.field === "original_filename_contains") filters.originalFilenameContains = value;
    if (condition.field === "artifact_kind") filters.artifactKind = value;
    if (condition.field === "storage_status") filters.storageStatus = value;
    if (condition.field === "ingestion_status") filters.ingestionStatus = value;
  }
  validationError.value = "";
  return filters;
}

function apply(): void {
  const filters = buildFilters();
  if (filters) emit("apply", filters);
}

function close(): void { emit("close"); }

function onKeydown(event: KeyboardEvent): void {
  if (event.key === "Escape" && props.open) close();
}

watch(() => props.open, (open) => {
  document.body.classList.toggle("drawer-open", open);
  if (open) {
    reset();
    void nextTick(() => dialog.value?.querySelector<HTMLInputElement>("input, select")?.focus());
  }
}, { immediate: true });
watch(conditions, (nextConditions) => {
  for (const condition of nextConditions) scheduleValidation(condition);
}, { deep: true });
onMounted(() => window.addEventListener("keydown", onKeydown));
onBeforeUnmount(() => {
  window.removeEventListener("keydown", onKeydown);
  document.body.classList.remove("drawer-open");
  for (const condition of conditions.value) clearConditionValidation(condition.id);
});
</script>

<template>
  <Teleport to="body">
    <Transition name="advanced-query-fade">
      <button v-if="open" class="advanced-query-backdrop" type="button" :aria-label="ui('closeAdvancedFileFilters')" @click="close"></button>
    </Transition>
    <Transition name="advanced-query-panel">
      <section
        v-if="open"
        ref="dialog"
        class="advanced-query-dialog artifact-advanced-query-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="artifact-advanced-query-title"
      >
        <header class="advanced-query-header">
          <div>
            <span class="eyebrow">{{ ui('fileBuilder') }}</span>
            <h2 id="artifact-advanced-query-title">{{ ui('advancedFilters') }}</h2>
          </div>
          <div class="advanced-query-header-actions">
            <RouterLink class="icon-button" :to="{ name: 'artifact-query-help' }" :title="ui('viewFileSearchHelp')" :aria-label="ui('viewFileSearchHelp')">
              <CircleHelp :size="17" aria-hidden="true" />
            </RouterLink>
            <button class="icon-button" type="button" :title="ui('closeAdvancedFilters')" :aria-label="ui('closeAdvancedFilters')" @click="close">
              <X :size="18" aria-hidden="true" />
            </button>
          </div>
        </header>

        <div class="advanced-query-content">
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
        </div>

        <footer class="advanced-query-footer">
          <button class="command-button command-button-muted" type="button" @click="close">{{ ui('cancel') }}</button>
          <button class="command-button" type="button" @click="apply"><Search :size="15" aria-hidden="true" />{{ ui('applyFilters') }}</button>
        </footer>
      </section>
    </Transition>
  </Teleport>
</template>
