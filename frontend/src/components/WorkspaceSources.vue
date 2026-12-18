<script setup lang="ts">
import { ui } from "@/i18n";
import { computed } from "vue";
import { useRoute } from "vue-router";
import { useQuery } from "@tanstack/vue-query";
import { api } from "@/api";
import { useProjectContext } from "@/composables/useProjectContext";

const props = defineProps<{ resource: "artifacts" | "frames"; id: string }>();
const context = useProjectContext();
const route = useRoute();
const sources = useQuery({
  queryKey: computed(() => ["workspace", "sources", props.resource, props.id, context.browseScope.value, context.scopedProjects.value.map(p => p.project_id)]),
  queryFn: ({signal}) => api.workspaceSources(props.resource, props.id, context.organizationId.value, signal),
});
</script>
<template>
  <nav v-if="sources.data.value?.length" class="source-links workspace-sources" :aria-label="ui('sourceProjects')">
    <span>{{ ui('sourceProjects') }}</span>
    <RouterLink v-for="s in sources.data.value" :key="s.id" :title="s.label" :to="{
      name: route.name ?? undefined,
      params: resource === 'frames' ? {frameId: s.id} : {artifactId: s.id},
      query: {scope: context.browseScope.value, project_id: s.project_id}
    }" :aria-current="s.id === id ? 'page' : undefined">{{ context.projectNames.value.get(s.project_id) ?? s.project_id }}</RouterLink>
  </nav>
</template>
<style scoped>
.workspace-sources { margin: 1rem auto 0; max-width: 1800px; padding: 0 3vw; }
</style>
