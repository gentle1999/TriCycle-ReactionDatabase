<script setup lang="ts">
import { ui } from "@/i18n";

defineProps<{
  error: string;
  preview?: string;
  label?: string;
}>();
defineEmits<{ activate: []; retry: [] }>();
</script>

<template>
  <div class="webgl-status" :class="{ 'has-preview': preview }">
    <img v-if="preview" :src="preview" :alt="label ?? ui('geometryDepthMap')" decoding="async">
    <div class="webgl-message">
      <span v-if="error" role="status">{{ error }}</span>
      <button v-if="error" class="command-button" type="button" @click="$emit('retry')">{{ ui("retry") }}</button>
      <button v-else class="command-button" type="button" @click="$emit('activate')">{{ ui("activate3D") }}</button>
    </div>
  </div>
</template>

<style scoped>
.webgl-status {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  grid-template-columns: minmax(0, 1fr);
  background: #fbfcfa;
}
.webgl-status img {
  width: 100%;
  height: 100%;
  object-fit: contain;
  min-height: 0;
}
.webgl-status.has-preview {
  grid-template-rows: minmax(0, 1fr) auto;
}
.webgl-message {
  display: flex;
  align-items: center;
  justify-content: center;
  flex-wrap: wrap;
  gap: 6px;
  padding: 4px;
  color: var(--danger);
  font-size: 11px;
  text-align: center;
  overflow-wrap: anywhere;
}
.webgl-message .command-button {
  min-width: 0;
  height: 26px;
  min-height: 26px;
  padding: 0 9px;
  font-size: 11px;
}
</style>
