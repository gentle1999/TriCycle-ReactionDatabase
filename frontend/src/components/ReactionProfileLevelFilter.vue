<script setup lang="ts">
import { useQuery } from "@tanstack/vue-query";
import { computed } from "vue";

import { api } from "@/api";
import { catalogKey } from "@/catalogCache";
import type { CatalogScope } from "@/browseScope";
import { ui } from "@/i18n";

const props = defineProps<{
  projectId: string | null;
  scope: CatalogScope | null;
  level?: string;
}>();
const emit = defineEmits<{ change: [level: string | undefined] }>();
const levels = useQuery({
  queryKey: computed(() => catalogKey("levels", props.projectId, props.scope)),
  queryFn: ({ signal, queryKey: [, , target] }) => api.reactionProfileLevels(target.projectId, target.scope, signal),
  enabled: computed(() => Boolean(props.scope || props.projectId)),
  staleTime: 60_000,
});
</script>

<template>
  <label class="filter-select-field profile-level-filter">
    <span>{{ ui("reactionProfileLevel") }}</span>
    <select
      :aria-label="ui('reactionProfileLevel')"
      :title="level || ui('allProfileLevels')"
      :value="level ?? ''"
      @change="emit('change', ($event.target as HTMLSelectElement).value || undefined)"
    >
      <option value="">{{ levels.isLoading.value ? ui("loadingProfileLevels") : ui("allProfileLevels") }}</option>
      <option v-if="level && !levels.data.value?.includes(level)" :value="level">{{ level }}</option>
      <option v-for="item in levels.data.value" :key="item" :value="item">{{ item }}</option>
    </select>
    <small v-if="levels.isError.value" class="filter-error" role="alert">{{ ui("profileLevelsFailed") }}</small>
  </label>
</template>
