<script setup lang="ts">
import { ArrowDown, ArrowDownUp, ArrowUp } from "@lucide/vue";
import { computed } from "vue";

import type { ArtifactSort, ArtifactSortBy } from "@/artifactQuery";
import { ui } from "@/i18n";

const props = defineProps<{
  sort: ArtifactSort;
  field: ArtifactSortBy;
  label: string;
  title?: string;
}>();
const emit = defineEmits<{ sort: [sort: ArtifactSort] }>();
const active = computed(() => props.sort.sortBy === props.field);
const ascending = computed(() => props.sort.sortDirection === "asc");
const direction = computed(() => active.value ? ascending.value ? "ascending" : "descending" : undefined);
const buttonLabel = computed(() => {
  const label = props.title ?? props.label;
  return direction.value ? ui("currentlyClickToReverse", label, ui(direction.value)) : ui("sortBy", label);
});
</script>

<template>
  <th scope="col" :aria-sort="direction">
    <button class="data-table-sort-button" type="button" :data-sort-by="field" :aria-label="buttonLabel"
      @click="emit('sort', { sortBy: field, sortDirection: active && ascending ? 'desc' : 'asc' })">
      <span>{{ label }}</span>
      <ArrowDownUp v-if="!active" :size="13" aria-hidden="true" />
      <ArrowUp v-else-if="ascending" :size="13" aria-hidden="true" />
      <ArrowDown v-else :size="13" aria-hidden="true" />
    </button>
  </th>
</template>
