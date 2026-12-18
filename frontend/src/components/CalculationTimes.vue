<script setup lang="ts">
import { formatDurationSeconds } from "@/format";
import { ui } from "@/i18n";
import type { ParseRevisionSummary } from "@/types";

defineProps<{
  timing?: Pick<ParseRevisionSummary, "wall_time_seconds" | "cpu_time_seconds" | "cpu_time_source" | "cpu_time_num_processes"> | null;
  legacySeconds: number | null;
  legacyLabel: string;
}>();
</script>

<template>
  <div v-if="timing?.wall_time_seconds == null && legacySeconds != null">
    <dt>{{ legacyLabel }}</dt><dd>{{ formatDurationSeconds(legacySeconds) }}</dd>
  </div>
  <div v-else>
    <dt>{{ ui("wallClockTime") }}</dt><dd>{{ formatDurationSeconds(timing?.wall_time_seconds) }}</dd>
  </div>
  <div>
    <dt>{{ ui("cpuClockTime") }}</dt>
    <dd>
      {{ formatDurationSeconds(timing?.cpu_time_seconds) }}
      <small v-if="timing?.cpu_time_seconds != null && timing.cpu_time_source === 'estimated'">
        {{ timing.cpu_time_num_processes ? ui("estimatedTimeProcesses", timing.cpu_time_num_processes) : ui("estimatedTime") }}
      </small>
    </dd>
  </div>
</template>

<style scoped>
small { display: block; color: var(--ink-soft); white-space: normal; font-size: inherit; }
</style>
