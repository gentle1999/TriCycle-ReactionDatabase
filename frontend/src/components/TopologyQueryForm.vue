<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ChevronDown, X } from "@lucide/vue";

import StructureAdvancedQueryModal from "@/components/StructureAdvancedQueryModal.vue";
import StructureQuickSearch from "@/components/StructureQuickSearch.vue";
import { ui } from "@/i18n";
import {
  topologyModes, topologyAdvancedExpression, topologyFieldOptions, validateTopologyExpression,
  type TopologyExpression, type TopologyFilters,
} from "@/topologyQuery";

const props = defineProps<{ filters: TopologyFilters; busy: boolean; projectId: string | null }>();
const emit = defineEmits<{ apply: [filters: TopologyFilters]; reset: [] }>();
type Mode = keyof typeof topologyModes;
const defaultMode = "similarity_smiles";
const mode = ref<Mode>(defaultMode);
const draft = ref<TopologyFilters>({});
const input = ref("");
const advancedOpen = ref(false);
const kind = computed(() => mode.value === "term" ? null : mode.value === "smarts" ? "smarts" : "smiles");
const quickFields = new Set([
  ...Object.keys(topologyModes), "minimum_similarity", "similarity_metric",
  "minimum_substructure_matches", "match_chirality",
]);
const advanced = computed(() => topologyAdvancedExpression(props.filters));
const hint = computed(() => mode.value === "term" ? ui("topologyTextHint")
  : mode.value === "smarts" ? "SMARTS · [#6]=O" : undefined);
watch(() => props.filters, filters => {
  mode.value = (Object.keys(topologyModes) as Mode[]).find(field => filters[field]) ?? defaultMode;
  input.value = filters[mode.value] ?? "";
  draft.value = Object.fromEntries(Object.entries(filters).filter(([name]) => quickFields.has(name)));
  advancedOpen.value = false;
}, { immediate: true });

function submit(value: string) {
  const values = { ...draft.value };
  for (const field of Object.keys(topologyModes) as Mode[]) delete values[field];
  if (value) values[mode.value] = value;
  if (!values.smarts) {
    delete values.match_chirality;
    delete values.minimum_substructure_matches;
  }
  if (!values.similarity_smiles) {
    delete values.similarity_metric;
    delete values.minimum_similarity;
  }
  emit("apply", values);
}
function applyAdvanced(filterExpression: TopologyExpression) {
  advancedOpen.value = false;
  input.value = "";
  emit("apply", { filterExpression });
}
function clearAdvanced() {
  // Only legacy links can have quick and advanced predicates at the same time.
  emit("apply", Object.fromEntries(Object.entries(props.filters).filter(([name]) => quickFields.has(name))));
}
function clear() {
  mode.value = defaultMode;
  input.value = "";
  draft.value = {};
  emit("reset");
}
</script>

<template>
  <StructureQuickSearch v-model="input" catalog="topology" :busy="busy" :kind="kind" :aria-label="ui('topologyQuery')"
    :placeholder="hint" :label="mode === defaultMode ? undefined : ui('topologySearchInput')" :max-length="mode === 'term' ? 256 : 16384"
    @search="submit" @advanced="advancedOpen = true" @clear="clear">
    <details class="topology-options">
      <summary>
        <span>{{ ui("matchingRule") }}</span>
        <span>{{ ui(topologyModes[mode]) }}</span>
        <ChevronDown :size="14" aria-hidden="true" />
      </summary>
      <div class="topology-form">
        <select v-model="mode" :aria-label="ui('matchingRule')">
          <option v-for="(label, key) in topologyModes" :key="key" :value="key">{{ ui(label) }}</option>
        </select>
        <template v-if="mode === 'similarity_smiles'">
          <div class="topology-pair">
            <label>{{ ui("similarityMetric") }}
              <select :value="draft.similarity_metric || 'tanimoto'" @change="draft.similarity_metric = ($event.target as HTMLSelectElement).value">
                <option value="tanimoto">Tanimoto</option><option value="dice">Dice</option>
              </select>
            </label>
            <label>{{ ui("minimumSimilarity") }}<input v-model="draft.minimum_similarity" type="number" min="0.000001" max="1" step="any" placeholder="0–1"></label>
          </div>
        </template>
        <template v-if="mode === 'smarts'">
          <label>{{ ui("minimumMatches") }}<input v-model="draft.minimum_substructure_matches" type="number" min="1" placeholder="1"></label>
          <label class="topology-check"><input v-model="draft.match_chirality" type="checkbox" true-value="true" false-value="">{{ ui("matchChirality") }}</label>
        </template>
      </div>
    </details>
  </StructureQuickSearch>
  <div v-if="advanced" class="advanced-query-active">
    <span>{{ ui('advancedSearch') }}</span><strong>{{ ui('conditions', advanced.conditions.length) }}</strong>
    <button class="icon-button" type="button" :title="ui('clearAdvancedSearch')" :aria-label="ui('clearAdvancedSearch')" @click="clearAdvanced"><X :size="14" aria-hidden="true" /></button>
  </div>
  <StructureAdvancedQueryModal :open="advancedOpen" :project-id="projectId" catalog="topology"
    :fields="topologyFieldOptions" first-field="exact_smiles" next-field="formula_hill_formula"
    :expression="advanced" :validate-expression="validateTopologyExpression" :max-conditions="32"
    @apply="applyAdvanced" @close="advancedOpen = false" />
</template>
