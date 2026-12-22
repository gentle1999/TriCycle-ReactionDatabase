<script setup lang="ts">
import { ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight, Pause, Play } from "@lucide/vue";
import { computed } from "vue";
import { ui } from "@/i18n";

const props = defineProps<{
  mode?: boolean;
  ready: boolean;
  playing: boolean;
  current: number;
  count: number;
}>();
const emit = defineEmits<{ toggle: []; seek: [index: number] }>();
const first = computed(() => props.mode ? ui("negativeEndpoint") : ui("firstFrame"));
const last = computed(() => props.mode ? ui("positiveEndpoint") : ui("lastFrame"));
const play = computed(() => props.playing ? ui("pauseAnimation") : ui("playAnimation"));
const offset = computed(() => props.mode ? 0 : 1);

function seek(event: Event): void {
  emit("seek", (event.target as HTMLInputElement).valueAsNumber - offset.value);
}
</script>

<template>
  <div class="frame-movie-controls" role="group" :aria-label="mode ? ui('imaginaryModeControls') : ui('animationControls')">
    <button class="icon-button" type="button" :title="first" :aria-label="first" :disabled="!ready" @click="emit('seek', 0)">
      <ChevronsLeft :size="15" aria-hidden="true" />
    </button>
    <button class="icon-button" type="button" :title="ui('previousFrame')" :aria-label="ui('previousFrame')" :disabled="!ready || current === 0" @click="emit('seek', current - 1)">
      <ChevronLeft :size="15" aria-hidden="true" />
    </button>
    <button class="icon-button frame-movie-play" type="button" :title="play" :aria-label="play" :disabled="!ready" @click="emit('toggle')">
      <Pause v-if="playing" :size="15" aria-hidden="true" />
      <Play v-else :size="15" aria-hidden="true" />
    </button>
    <button class="icon-button" type="button" :title="ui('nextFrame')" :aria-label="ui('nextFrame')" :disabled="!ready || current >= count - 1" @click="emit('seek', current + 1)">
      <ChevronRight :size="15" aria-hidden="true" />
    </button>
    <button class="icon-button" type="button" :title="last" :aria-label="last" :disabled="!ready" @click="emit('seek', count - 1)">
      <ChevronsRight :size="15" aria-hidden="true" />
    </button>
    <label class="frame-movie-slider">
      <span class="sr-only">{{ mode ? ui('imaginaryModePosition') : ui('currentFrame') }}</span>
      <input type="range" :min="offset" :max="Math.max(0, count - 1) + offset" :value="current + offset" :disabled="!ready" @input="seek">
    </label>
  </div>
</template>
