<script setup lang="ts">
import { ui } from "@/i18n";
import { ArrowUpRight, Eye, LoaderCircle } from "@lucide/vue";
import { computed } from "vue";
import { RouterLink, useRoute } from "vue-router";

import { UiStatusBadge } from "@/components/ui";
import { formatDurationSeconds, formatEnergy, labelFor } from "@/format";
import { withoutAccessState } from "@/routeAccessState";
import type { CalculationFrameSummary } from "@/types";

const props = defineProps<{
  frames: CalculationFrameSummary[];
  loading?: boolean;
  error?: string;
  compact?: boolean;
  selectable?: boolean;
  projectId?: string;
}>();

const selected = defineModel<string[]>("selected", { default: () => [] });
const emit = defineEmits<{ open: [id: string] }>();
const route = useRoute();
const navigationQuery = computed(() => {
  const query = withoutAccessState(route.query);
  if (props.projectId) query.project_id = props.projectId;
  return query;
});
</script>

<template>
  <div class="frame-list" :class="{ 'is-compact': compact }">
    <div v-if="loading" class="frame-list-state"><LoaderCircle class="is-spinning" :size="16" />{{ ui('loadingCalculationFrames') }}</div>
    <div v-else-if="error" class="frame-list-state is-error">{{ error }}</div>
    <div v-else-if="!frames.length" class="frame-list-state">{{ ui('noVisibleFrames') }}</div>
    <div
      v-for="frame in frames"
      v-else
      :key="frame.id"
      class="frame-list-item"
      :class="{ 'is-selectable': selectable }"
    >
      <input v-if="selectable" v-model="selected" type="checkbox" :value="frame.id"
        :disabled="selected.length >= 500 && !selected.includes(frame.id)"
        :aria-label="ui('selectFrameToExport', frame.file_frame_index + 1)" />
      <button class="frame-list-row" type="button" @click="emit('open', frame.id)">
        <span class="frame-list-index">{{ String(frame.file_frame_index + 1).padStart(2, "0") }}</span>
        <span class="frame-list-main"><strong>{{ labelFor(frame.frame_role) }}</strong><small>{{ ui('framePosition', frame.segment_index + 1, frame.frame_index + 1) }}</small></span>
        <span class="frame-list-energy">{{ formatEnergy(frame.selected_energy_hartree) }}</span>
        <UiStatusBadge :status="frame.optimization_status" />
        <span class="frame-list-runtime" :title="ui('frameRuntime', formatDurationSeconds(frame.running_time_seconds))">{{ formatDurationSeconds(frame.running_time_seconds) }}</span>
        <Eye :size="15" aria-hidden="true" />
      </button>
      <RouterLink class="frame-list-direct-link" :to="{ name: 'calculation-detail', params: { frameId: frame.id }, query: navigationQuery }" :title="ui('openOnASeparatePage')" :aria-label="ui('openFrameById', frame.id)"><ArrowUpRight :size="15" aria-hidden="true" /></RouterLink>
    </div>
  </div>
</template>
