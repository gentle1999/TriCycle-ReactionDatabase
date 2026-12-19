<script setup lang="ts">
import { ui } from "@/i18n";
import { ArrowUpRight } from "@lucide/vue";
import { computed } from "vue";
import { RouterLink, useRoute } from "vue-router";

import { withoutAccessState } from "@/routeAccessState";
import type { CalculationFrameDetail } from "@/types";

import { UiDrawer } from "./ui";
import FrameDetailContent from "./FrameDetailContent.vue";

const props = defineProps<{
  open: boolean;
  loading: boolean;
  error: string;
  frame: CalculationFrameDetail | null;
  projectId?: string;
}>();

const emit = defineEmits<{ close: [] }>();
const route = useRoute();
const navigationQuery = computed(() => {
  const query = withoutAccessState(route.query);
  if (props.projectId) query.project_id = props.projectId;
  return query;
});
</script>

<template>
  <UiDrawer
    :open="open"
    :title="ui('frameDetails')"
    eyebrow="CalculationFrame"
    title-id="drawer-title"
    :close-label="ui('close')"
    :backdrop-label="ui('closeFrameDetails')"
    @close="emit('close')"
  >
    <template #actions>
      <RouterLink
        v-if="frame"
        class="icon-button"
        :to="{ name: 'calculation-detail', params: { frameId: frame.id }, query: navigationQuery }"
        :title="ui('openOnASeparatePage')"
        :aria-label="ui('openFramePage')"
        @click="emit('close')"
      ><ArrowUpRight :size="18" aria-hidden="true" /></RouterLink>
    </template>
    <div v-if="loading" class="drawer-loading"><div class="loading-block"></div><div class="loading-block is-wide"></div></div>
    <div v-else-if="error" class="drawer-error">{{ error }}</div>
    <div v-else-if="!frame" class="drawer-error">{{ ui('thisFrameDoesNotExistOrIs') }}</div>
    <FrameDetailContent v-else class="drawer-content" :frame="frame" :project-id="projectId" @navigate="emit('close')" />
  </UiDrawer>
</template>
