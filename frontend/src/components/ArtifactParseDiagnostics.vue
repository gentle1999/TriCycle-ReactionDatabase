<script setup lang="ts">
import { ui } from "@/i18n";
import { useQuery } from "@tanstack/vue-query";
import { computed, ref, watch } from "vue";
import { api } from "@/api";
import { collectParseDiagnostics, diagnosticStage } from "@/parseDiagnostics";
import type { ArtifactSummary, CalculationFrameSummary, ParseRevisionSummary, TransitionStateInferenceSummary } from "@/types";

const props = defineProps<{
  artifact: ArtifactSummary;
  revision: ParseRevisionSummary | null;
  frames: CalculationFrameSummary[];
  loading: boolean;
  framesLoading: boolean;
  framesError: string;
  error: string;
}>();
const emit = defineEmits<{ openFrame: [id: string]; retry: [] }>();
const processing = computed(() => ["pending", "processing"].includes(props.artifact.ingestion_status ?? ""));
const inferenceQuery = useQuery({
  queryKey: computed(() => ["artifact-diagnostics-inferences", props.artifact.project_id, props.revision?.id]),
  enabled: computed(() => Boolean(props.revision) && !processing.value),
  queryFn: async ({ signal }) => {
    const items: TransitionStateInferenceSummary[] = [];
    for (let offset = 0; ; offset += 200) {
      const page = await api.transitionStateInferences({ projectId: props.artifact.project_id,
        parseRevisionId: props.revision!.id, status: "failed", limit: 200, offset }, signal);
      items.push(...page.items);
      if (!page.items.length || offset + page.items.length >= page.page.total) return items;
    }
  },
  staleTime: 30_000,
});
const diagnostics = computed(() => collectParseDiagnostics(props.artifact, props.revision, inferenceQuery.data.value ?? [], props.frames));
const queryError = computed(() => props.error || props.framesError || (inferenceQuery.error.value instanceof Error ? inferenceQuery.error.value.message : ""));
const search = ref("");
const page = ref(1);
watch([search, () => props.revision?.id, () => props.artifact.id], () => { page.value = 1; });
const filtered = computed(() => diagnostics.value.items.filter((item) =>
  [item.message, item.code, diagnosticStage(item.stage), item.frameIndex === null ? ui("fileLevel") : ui("frame", item.frameIndex + 1)]
    .join(" ").toLowerCase().includes(search.value.trim().toLowerCase()),
));
const pageCount = computed(() => Math.max(1, Math.ceil(filtered.value.length / 20)));
const currentPage = computed(() => Math.min(page.value, pageCount.value));
const visible = computed(() => filtered.value.slice((currentPage.value - 1) * 20, currentPage.value * 20));
const affectedFrames = computed(() => new Set(diagnostics.value.items.flatMap((item) => item.frameIndex === null ? [] : [item.frameIndex])).size);
const loading = computed(() => props.loading || inferenceQuery.isFetching.value);
function retry() { emit("retry"); if (props.revision) void inferenceQuery.refetch(); }
</script>

<template>
  <section id="parse-diagnostics" class="artifact-detail-section parse-diagnostics" aria-labelledby="parse-diagnostics-title">
    <header class="artifact-detail-section-header">
      <div><h2 id="parse-diagnostics-title">{{ ui('parseDiagnostics') }}</h2><p>{{ ui('diagnosticsIntro') }}</p></div>
      <span v-if="revision && !processing">{{ ui('parseRevision', revision.revision_number) }}</span>
    </header>
    <p v-if="processing" role="status">{{ ui('diagnosticsPending') }}</p>
    <template v-else>
      <p v-if="loading" role="status">{{ ui('loadingDiagnostics') }}</p>
      <div v-if="queryError" class="inline-error" role="alert">{{ ui('someDiagnosticsCouldNotBeLoaded', queryError) }} <button type="button" class="command-button is-quiet" @click="retry">{{ ui('retry') }}</button></div>
      <p v-if="diagnostics.unreadable" class="inline-error" role="alert">{{ ui('diagnosticsIncomplete') }}</p>
      <template v-if="diagnostics.items.length">
        <div class="diagnostic-toolbar">
          <span>{{ ui('diagnosticsAffectedFrames', diagnostics.items.length, affectedFrames) }} <small>{{ ui('frameNumbering') }}</small></span>
          <input v-model="search" type="search" :placeholder="ui('searchByFrameReasonOrErrorCode')" :aria-label="ui('searchDiagnostics')" />
        </div>
        <ol class="diagnostic-list">
          <li v-for="(item, index) in visible" :key="`${currentPage}-${index}`" class="diagnostic-item">
            <div class="diagnostic-meta">
              <span class="diagnostic-severity" :class="item.severity">{{ { error: ui('error'), warning: ui('warning'), info: ui('info') }[item.severity] }}</span>
              <strong>{{ item.frameIndex === null ? ui('fileDiagnosticNoFrameNumber') : ui('sourceFrame', item.frameIndex + 1) }}</strong>
              <span v-if="item.segmentIndex !== null">{{ ui('segment', item.segmentIndex + 1) }}</span>
              <span>{{ diagnosticStage(item.stage) }}</span>
              <span v-if="item.sourceLine !== null">{{ ui('sourceLine', item.sourceLine + 1) }}</span>
            </div>
            <p class="diagnostic-message">{{ item.message }}</p>
            <code class="diagnostic-code">{{ item.code }}</code>
            <div class="diagnostic-actions">
              <button v-if="item.frameId" class="command-button is-quiet" type="button" @click="emit('openFrame', item.frameId)">{{ item.frameIndex === null ? ui('viewMatchingFrame') : ui('viewFrame', item.frameIndex + 1) }}</button>
              <span v-else-if="item.frameIndex !== null" class="diagnostic-unavailable">{{ framesLoading ? ui('findingFrame') : framesError ? ui('framesLoadError') : ui('frameNotRecorded') }}</span>
              <a href="#artifact-content-title">{{ ui('viewOriginalFile') }}</a>
            </div>
            <details><summary>{{ ui('rawDiagnostics') }}</summary><pre>{{ JSON.stringify(item.evidence, null, 2) }}</pre></details>
          </li>
        </ol>
        <p v-if="!filtered.length">{{ ui('noMatchingDiagnostics') }}</p>
        <nav v-if="pageCount > 1" class="diagnostic-pagination" :aria-label="ui('diagnosticPages')">
          <button class="command-button is-quiet" type="button" :disabled="currentPage <= 1" @click="page = currentPage - 1">{{ ui('previousPage') }}</button>
          <span>{{ ui('entries', currentPage, pageCount, filtered.length) }}</span>
          <button class="command-button is-quiet" type="button" :disabled="currentPage >= pageCount" @click="page = currentPage + 1">{{ ui('nextPage') }}</button>
        </nav>
      </template>
      <p v-else-if="!loading && !queryError && !diagnostics.unreadable">{{ ['failed', 'partial'].includes(artifact.ingestion_status ?? '') ? ui('noFrameDiagnostics') : ui('cleanParse') }}</p>
    </template>
  </section>
</template>

<style scoped>
.parse-diagnostics { scroll-margin-top: 24px; }
.parse-diagnostics header p { margin: 6px 0 0; color: var(--muted, #66736c); font-size: 13px; }
.diagnostic-toolbar, .diagnostic-meta, .diagnostic-actions, .diagnostic-pagination { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; }
.diagnostic-toolbar { justify-content: space-between; margin: 18px 0; }
.diagnostic-toolbar input { min-width: 0; width: 270px; max-width: 100%; padding: 9px 12px; border: 1px solid #ccd6ce; border-radius: 8px; background: transparent; color: inherit; }
.diagnostic-list { list-style: none; padding: 0; margin: 0; display: grid; gap: 12px; }
.diagnostic-item { min-width: 0; padding: 16px; border: 1px solid #dce3dd; border-radius: 10px; background: #fafcf9; }
.diagnostic-meta { font-size: 13px; color: #56655c; }
.diagnostic-meta strong { color: #243e2e; }
.diagnostic-severity { border-radius: 5px; padding: 3px 7px; background: #eaf0ec; }
.diagnostic-severity.error { color: #9a3029; background: #fbe9e6; }
.diagnostic-severity.warning { color: #805615; background: #fff1d6; }
.diagnostic-message { white-space: pre-wrap; overflow-wrap: anywhere; margin: 12px 0 8px; }
.diagnostic-code { font-size: 12px; overflow-wrap: anywhere; }
.diagnostic-actions { margin: 12px 0; font-size: 13px; }
.diagnostic-unavailable { color: #69746c; }
.diagnostic-item summary { cursor: pointer; font-size: 13px; color: #526359; }
.diagnostic-item pre { max-height: 320px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; font-size: 12px; }
.diagnostic-pagination { justify-content: flex-end; margin-top: 16px; }
@media (max-width: 600px) { .diagnostic-toolbar input { width: 100%; } .diagnostic-item { padding: 12px; } }
</style>
