<script setup lang="ts">
import { ui } from "@/i18n";
import { ArrowUpRight, X } from "@lucide/vue";
import { computed, onBeforeUnmount, onMounted, watch } from "vue";
import { RouterLink, useRoute } from "vue-router";

import { withoutAccessState } from "@/routeAccessState";
import type { CalculationFrameDetail } from "@/types";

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

function onKeydown(event: KeyboardEvent): void {
  if (event.key === "Escape" && props.open) emit("close");
}

watch(
  () => props.open,
  (open) => document.body.classList.toggle("drawer-open", open),
);

onMounted(() => window.addEventListener("keydown", onKeydown));
onBeforeUnmount(() => {
  window.removeEventListener("keydown", onKeydown);
  document.body.classList.remove("drawer-open");
});
</script>

<template>
  <Teleport to="body">
    <Transition name="drawer">
      <button v-if="open" type="button" class="drawer-backdrop" :aria-label="ui('closeFrameDetails')" @click="emit('close')"></button>
    </Transition>
    <Transition name="drawer-panel">
      <aside v-if="open" class="detail-drawer" aria-labelledby="drawer-title">
        <header class="drawer-header">
          <div><span class="eyebrow">CalculationFrame</span><h2 id="drawer-title">{{ ui('frameDetails') }}</h2></div>
          <div class="drawer-actions">
            <RouterLink
              v-if="frame"
              class="icon-button"
              :to="{ name: 'calculation-detail', params: { frameId: frame.id }, query: navigationQuery }"
              :title="ui('openOnASeparatePage')"
              :aria-label="ui('openFramePage')"
              @click="emit('close')"
            ><ArrowUpRight :size="18" aria-hidden="true" /></RouterLink>
            <button class="icon-button" type="button" :title="ui('close')" :aria-label="ui('close')" @click="emit('close')"><X :size="18" aria-hidden="true" /></button>
          </div>
        </header>
        <div v-if="loading" class="drawer-loading"><div class="loading-block"></div><div class="loading-block is-wide"></div></div>
        <div v-else-if="error" class="drawer-error">{{ error }}</div>
        <div v-else-if="!frame" class="drawer-error">{{ ui('thisFrameDoesNotExistOrIs') }}</div>
        <FrameDetailContent v-else class="drawer-content" :frame="frame" :project-id="projectId" @navigate="emit('close')" />
      </aside>
    </Transition>
  </Teleport>
</template>
