<script setup lang="ts">
import { ui } from "@/i18n";
defineProps<{
  reaction: {
    has_compatibility_endpoints?: boolean;
    has_single_endpoint_fallback?: boolean;
    has_dual_endpoint_fallback?: boolean;
  };
  detail?: boolean;
}>();
</script>

<template>
  <span v-if="reaction.has_compatibility_endpoints" class="compatibility-warning" :role="detail ? 'note' : undefined">
    <strong>{{ ui('fallbackReactionUnverified') }}</strong>
    <span v-if="reaction.has_single_endpoint_fallback">{{ ui('singleEndFallback') }}</span>
    <span v-if="reaction.has_dual_endpoint_fallback">{{ ui('dualEndFallback') }}</span>
    <span v-if="detail">{{ ui('atLeastOneSourceUsedOpenBabel') }}</span>
  </span>
</template>

<style scoped>
.compatibility-warning {
  display: flex;
  flex-wrap: wrap;
  gap: 0.35rem 0.65rem;
  align-items: center;
  padding: 0.55rem 0.75rem;
  margin: 0.5rem 0;
  border: 1px solid #b45309;
  border-left: 4px solid #b45309;
  border-radius: 0.4rem;
  background: #fff7ed;
  color: #7c2d12;
  font-size: 0.85rem;
  line-height: 1.5;
}
</style>
