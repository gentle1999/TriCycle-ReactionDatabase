<script setup lang="ts">
import { ListFilter, LoaderCircle, RotateCcw, Search } from "@lucide/vue";

import QueryValidationIndicator from "@/components/QueryValidationIndicator.vue";
import StructureQueryHelpLink from "@/components/StructureQueryHelpLink.vue";
import { useStructureValidation } from "@/composables/useStructureValidation";
import { ui } from "@/i18n";

const input = defineModel<string>({ required: true });
const props = defineProps<{
  catalog: "geometry" | "topology";
  busy: boolean;
  kind: "smiles" | "smarts" | null;
  label?: string;
  placeholder?: string;
  maxLength?: number;
}>();
const emit = defineEmits<{ search: [value: string]; advanced: []; clear: [] }>();
const { validation, validate } = useStructureValidation(input, () => props.kind);

async function submit() {
  if (!props.busy && await validate()) emit("search", input.value.trim());
}
</script>

<template>
  <form class="geometry-filter-form" @submit.prevent="submit">
    <label class="search-field" :class="`is-validation-${validation.status}`">
      <Search :size="15" aria-hidden="true" />
      <input v-model="input" type="search" spellcheck="false" :maxlength="maxLength"
        :placeholder="placeholder ?? ui('enterSmilesEGCco')" :aria-label="label ?? ui('quickSmilesSearch')"
        :aria-invalid="validation.status === 'invalid'">
      <QueryValidationIndicator :status="validation.status" :message="validation.message" />
    </label>
    <div class="filter-actions">
      <button class="command-button" type="submit" :disabled="busy">
        <LoaderCircle v-if="busy" class="is-spinning" :size="15" aria-hidden="true" />
        <Search v-else :size="15" aria-hidden="true" />{{ busy ? ui('searching') : ui('search') }}
      </button>
      <button class="command-button command-button-muted" type="button" @click="emit('advanced')">
        <ListFilter :size="15" aria-hidden="true" />{{ ui('advancedSearch') }}
      </button>
      <StructureQueryHelpLink :catalog="catalog" />
      <button class="icon-button" type="button" :title="ui('clearSearch')" :aria-label="ui('clearSearch')" @click="emit('clear')">
        <RotateCcw :size="15" aria-hidden="true" />
      </button>
    </div>
    <slot />
  </form>
</template>
