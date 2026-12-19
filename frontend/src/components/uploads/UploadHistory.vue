<script setup lang="ts">
import { useProjectContext } from "@/composables/useProjectContext";
import { HISTORY_PAGE_SIZE } from "@/composables/useUploadHistory";
import { shortId } from "@/format";
import { currentLocale, ui } from "@/i18n";
import type { UploadBatch } from "@/types";
import { batchStatusLabel } from "@/uploads/labels";

defineProps<{ batches: UploadBatch[]; total: number; activeId?: string; disabled: boolean }>();
const offset = defineModel<number>("offset", { required: true });
const emit = defineEmits<{ open: [id: string, projectId: string] }>();
const { catalogScope, projectNames } = useProjectContext();
</script>

<template>
  <section class="upload-history" aria-labelledby="upload-history-title">
    <header><div><span class="eyebrow">{{ ui('batchesSection') }}</span><h2 id="upload-history-title">{{ ui('recentBatches') }}</h2></div></header>
    <nav v-if="total > HISTORY_PAGE_SIZE" class="pagination-controls" :aria-label="ui('uploadBatchPages')">
      <button class="command-button command-button-muted" :disabled="offset === 0" @click="offset -= HISTORY_PAGE_SIZE">{{ ui('previousPage') }}</button>
      <button class="command-button command-button-muted" :disabled="offset + HISTORY_PAGE_SIZE >= total" @click="offset += HISTORY_PAGE_SIZE">{{ ui('nextPage') }}</button>
    </nav>
    <div class="upload-history-list">
      <button v-for="item in batches" :key="item.id" type="button" :class="{ 'is-active': item.id === activeId }" :disabled="disabled || item.id === activeId" @click="emit('open', item.id, item.project_id)">
        <span><strong><template v-if="catalogScope">{{ projectNames.get(item.project_id) }} · </template>{{ shortId(item.id) }}</strong><small>{{ new Date(item.created_at).toLocaleString(currentLocale()) }}</small></span>
        <span>{{ item.succeeded_count.toLocaleString(currentLocale()) }} / {{ item.total_count.toLocaleString(currentLocale()) }}</span>
        <span :class="`status-${item.status}`">{{ batchStatusLabel(item.status) }}</span>
      </button>
      <div v-if="!batches.length" class="compact-empty">{{ ui('noUploadBatchesYet') }}</div>
    </div>
  </section>
</template>
