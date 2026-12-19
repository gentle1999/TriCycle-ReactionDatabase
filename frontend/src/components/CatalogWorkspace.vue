<script setup lang="ts">
import { computed } from "vue";
import { useRoute } from "vue-router";

import { useProjectContext } from "@/composables/useProjectContext";
import { ui } from "@/i18n";
import DatabaseTotals from "./DatabaseTotals.vue";

defineProps<{ error?: string; labelledBy?: string }>();
const route = useRoute();
const { catalogProjectId, catalogScope } = useProjectContext();
const notice = computed(() => {
  if (route.query.login) return ui("publicAccessNotice");
  if (route.query.forbidden || route.query.unavailable === "forbidden") return ui("resourceAccessDenied");
  if (route.query.unavailable) return ui("serviceReconnecting");
  return "";
});
</script>

<template>
  <div v-if="notice" class="notice" role="status">{{ notice }}</div>
  <div v-if="error" class="notice" role="alert">{{ error }} <slot name="recovery" /></div>
  <main class="workspace-main" :aria-labelledby="labelledBy">
    <DatabaseTotals :project-id="catalogProjectId" :scope="catalogScope" />
    <slot />
  </main>
</template>
