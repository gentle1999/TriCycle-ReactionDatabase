<script setup lang="ts">
import { ui, useMessage } from "@/i18n";
import { ArrowLeft, ArrowUpRight, Check, Clipboard, Network } from "@lucide/vue";
import { useQuery } from "@tanstack/vue-query";
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { RouterLink, useRoute, useRouter } from "vue-router";

import { api } from "@/api";
import ChemDoodleMolecule from "@/components/ChemDoodleMolecule.vue";
import GeometryBrowser from "@/components/GeometryBrowser.vue";
import PaginationControls from "@/components/PaginationControls.vue";
import TopologyFacts from "@/components/TopologyFacts.vue";
import ReactionPathCard from "@/components/ReactionPathCard.vue";
import { useProjectContext } from "@/composables/useProjectContext";
import { usePaginatedQuery } from "@/composables/usePaginatedQuery";
import { formatNumber, labelFor, shortId } from "@/format";
import { withoutCatalogFilters } from "@/catalogFilterUrl";
import {
  DEFAULT_TOPOLOGY_CARD_PAGE_SIZE,
  TOPOLOGY_CARD_PAGE_SIZE_MAX,
  TOPOLOGY_REACTION_PAGE_SIZE_STORAGE_KEY,
  loadPageSize,
  normalizePageSize,
  savePageSize,
} from "@/pagination";
import { topologyCatalogQuery } from "@/topologyQuery";

const route = useRoute();
const router = useRouter();
const projectContext = useProjectContext();
const currentProjectId = projectContext.currentProjectId;
const topologyId = computed(() => typeof route.params.topologyId === "string" ? route.params.topologyId : null);
const navigationQuery = computed(() => topologyCatalogQuery(route.query));
const reactionPageSize = ref(loadPageSize(
  TOPOLOGY_REACTION_PAGE_SIZE_STORAGE_KEY,
  DEFAULT_TOPOLOGY_CARD_PAGE_SIZE,
  TOPOLOGY_CARD_PAGE_SIZE_MAX,
));
const transitionStatePageLimit = 24;
const reactionOffset = ref(0);
const transitionStateReactionOffset = ref(0);

const topologyQuery = useQuery({
  queryKey: computed(() => ["topology-detail", { id: topologyId.value, projectId: currentProjectId.value }]),
  queryFn: ({ signal }) => api.topology(
    topologyId.value ?? "",
    { projectId: currentProjectId.value ?? undefined },
    signal,
  ),
  enabled: computed(() => topologyId.value !== null && currentProjectId.value !== null),
  staleTime: 60_000,
});

function reactionPageOptions(offset: number) {
  return {
    projectId: currentProjectId.value ?? undefined,
    topologyId: topologyId.value ?? undefined,
    sortBy: "created_at",
    sortDirection: "desc",
    limit: reactionPageSize.value,
    offset,
  } as const;
}

function reactionPageQueryKey(offset: number) {
  return ["topology-reactions", reactionPageOptions(offset)] as const;
}

const reactionsQuery = usePaginatedQuery({
  queryKey: computed(() => reactionPageQueryKey(reactionOffset.value)),
  enabled: computed(() => topologyId.value !== null && currentProjectId.value !== null),
  offset: reactionOffset,
  fetchPage: (offset, signal) => api.reactions(reactionPageOptions(offset), signal),
  queryKeyForOffset: reactionPageQueryKey,
  staleTime: 60_000,
});

function transitionStateReactionPageQueryKey(offset: number) {
  return ["topology-transition-state-reactions", {
    topologyId: topologyId.value,
    projectId: currentProjectId.value,
    nodeRole: "transition_state",
    limit: transitionStatePageLimit,
    offset,
  }] as const;
}

function fetchTransitionStateReactionPage(offset: number, signal: AbortSignal) {
  return api.mappedReactions({
    projectId: currentProjectId.value ?? undefined,
    topologyId: topologyId.value ?? undefined,
    nodeRole: "transition_state",
    limit: transitionStatePageLimit,
    offset,
  }, signal);
}

const transitionStateReactionsQuery = usePaginatedQuery({
  queryKey: computed(() => transitionStateReactionPageQueryKey(transitionStateReactionOffset.value)),
  enabled: computed(() => topologyId.value !== null && currentProjectId.value !== null),
  offset: transitionStateReactionOffset,
  fetchPage: fetchTransitionStateReactionPage,
  queryKeyForOffset: transitionStateReactionPageQueryKey,
  staleTime: 60_000,
});

const topology = computed(() => topologyQuery.data.value ?? null);
const reactions = computed(() => reactionsQuery.data.value?.items ?? []);
const transitionStateReactions = computed(() => transitionStateReactionsQuery.data.value?.items ?? []);
const copiedSmiles = ref(false);
const smilesCopyError = useMessage("");
let smilesCopyResetTimer: number | null = null;
const reactionPage = computed(() => reactionsQuery.data.value?.page ?? {
  total: 0,
  limit: reactionPageSize.value,
  offset: reactionOffset.value,
});
const transitionStateReactionPage = computed(() => transitionStateReactionsQuery.data.value?.page ?? {
  total: 0,
  limit: transitionStatePageLimit,
  offset: transitionStateReactionOffset.value,
});
const detailError = computed(() => topologyQuery.error.value instanceof Error ? topologyQuery.error.value.message : "");

async function copyText(value: string): Promise<void> {
  if (navigator.clipboard?.writeText) {
    await navigator.clipboard.writeText(value);
    return;
  }
  const textarea = document.createElement("textarea");
  textarea.value = value;
  textarea.setAttribute("readonly", "");
  textarea.style.position = "fixed";
  textarea.style.opacity = "0";
  document.body.appendChild(textarea);
  textarea.select();
  const copied = document.execCommand("copy");
  textarea.remove();
  if (!copied) throw new Error("clipboard unavailable");
}

async function copyTopologySmiles(): Promise<void> {
  const smiles = topology.value?.canonical_isomeric_smiles;
  if (!smiles) return;
  smilesCopyError.value = "";
  try {
    await copyText(smiles);
    copiedSmiles.value = true;
    if (smilesCopyResetTimer !== null) window.clearTimeout(smilesCopyResetTimer);
    smilesCopyResetTimer = window.setTimeout(() => {
      copiedSmiles.value = false;
      smilesCopyResetTimer = null;
    }, 1600);
  } catch {
    copiedSmiles.value = false;
    smilesCopyError.value = () => ui("smilesCopyBlocked");
  }
}

watch([currentProjectId, topologyId], () => {
  reactionOffset.value = 0;
  transitionStateReactionOffset.value = 0;
});

function previousReactionPage(): void {
  reactionOffset.value = Math.max(0, reactionOffset.value - reactionPage.value.limit);
}

function nextReactionPage(): void {
  if (reactionOffset.value + reactionPage.value.limit < reactionPage.value.total) {
    reactionOffset.value += reactionPage.value.limit;
  }
}

function jumpReactionPage(offset: number): void {
  reactionOffset.value = offset;
}

function updateReactionPageSize(value: number): void {
  const size = normalizePageSize(value, reactionPageSize.value, TOPOLOGY_CARD_PAGE_SIZE_MAX);
  if (size === reactionPageSize.value) return;
  reactionPageSize.value = size;
  reactionOffset.value = 0;
  savePageSize(TOPOLOGY_REACTION_PAGE_SIZE_STORAGE_KEY, size, TOPOLOGY_CARD_PAGE_SIZE_MAX);
}

function previousTransitionStateReactionPage(): void {
  transitionStateReactionOffset.value = Math.max(
    0,
    transitionStateReactionOffset.value - transitionStateReactionPage.value.limit,
  );
}

function nextTransitionStateReactionPage(): void {
  if (
    transitionStateReactionOffset.value + transitionStateReactionPage.value.limit
    < transitionStateReactionPage.value.total
  ) {
    transitionStateReactionOffset.value += transitionStateReactionPage.value.limit;
  }
}

function jumpTransitionStateReactionPage(offset: number): void {
  transitionStateReactionOffset.value = offset;
}

function openGeometry(id: string): void {
  void router.push({ name: "geometry-detail", params: { geometryId: id }, query: { scope: route.query.scope, project_id: currentProjectId.value } });
}

onBeforeUnmount(() => {
  if (smilesCopyResetTimer !== null) window.clearTimeout(smilesCopyResetTimer);
});
</script>

<template>
  <main class="entity-detail-page" aria-labelledby="topology-detail-title">
    <header class="entity-detail-header">
      <div>
        <RouterLink class="entity-back-link" :to="{ name: 'topologies', query: navigationQuery, hash: route.hash.startsWith('#topo_filter=') ? route.hash : '' }"><ArrowLeft :size="15" aria-hidden="true" />{{ ui('topologyCatalog') }}</RouterLink>
        <span class="eyebrow">MolecularTopology</span>
        <h1 id="topology-detail-title">{{ ui('molecularTopology') }}</h1>
        <p>{{ ui('topologyDetailIntro') }}</p>
      </div>
      <span class="entity-kind-mark" aria-hidden="true"><Network :size="22" /></span>
    </header>

    <section v-if="topologyQuery.isLoading.value" class="entity-detail-loading"><div class="loading-block"></div><div class="loading-block is-wide"></div></section>
    <section v-else-if="detailError" class="entity-detail-state is-error" role="alert"><strong>{{ ui('couldNotLoadMolecularTopology') }}</strong><p>{{ detailError }}</p></section>
    <section v-else-if="!topology" class="entity-detail-state"><strong>{{ ui('thisTopologyDoesNotExistOrIs') }}</strong></section>
    <template v-else>
      <section class="topology-overview">
        <div class="topology-structure-panel">
          <ChemDoodleMolecule :topology-id="topology.id" :project-id="currentProjectId ?? undefined" :label="topology.canonical_isomeric_smiles ?? undefined" :height="360" />
          <div class="topology-smiles-row">
            <code
              class="topology-smiles-value"
              :title="topology.canonical_isomeric_smiles ?? undefined"
            >{{ topology.canonical_isomeric_smiles ?? ui('smilesUnavailable') }}</code>
            <button
              class="command-button command-button-muted topology-smiles-copy-button"
              type="button"
              :disabled="!topology.canonical_isomeric_smiles"
              :title="copiedSmiles ? ui('fullSmilesCopied') : ui('copyFullSmiles')"
              :aria-label="copiedSmiles ? ui('fullSmilesCopied') : ui('copyFullSmiles')"
              @click="copyTopologySmiles"
            >
              <Check v-if="copiedSmiles" :size="14" aria-hidden="true" />
              <Clipboard v-else :size="14" aria-hidden="true" />
              {{ copiedSmiles ? ui('copied') : ui('copy') }}
            </button>
          </div>
          <p v-if="smilesCopyError" class="topology-smiles-copy-status is-error" role="alert">{{ smilesCopyError }}</p>
          <p v-else-if="copiedSmiles" class="topology-smiles-copy-status" role="status" aria-live="polite">{{ ui('fullSmilesCopiedLabel') }}</p>
        </div>
        <div class="topology-facts-panel">
          <header><strong>{{ topology.hill_formula }}</strong><code :title="topology.id">{{ topology.id }}</code></header>
          <TopologyFacts :topology="topology" detailed>
            <div><dt>{{ ui('atomCount') }}</dt><dd>{{ topology.atom_count }}</dd></div>
            <div><dt>{{ ui('fragments') }}</dt><dd>{{ topology.fragment_count }}</dd></div>
            <div><dt>{{ ui('stereochemistry') }}</dt><dd>{{ labelFor(topology.stereo_status) }}</dd></div>
            <div><dt>{{ ui('sanitizationStatus') }}</dt><dd>{{ labelFor(topology.sanitization_status) }}</dd></div>
          </TopologyFacts>
          <dl class="detail-list topology-descriptors">
            <div><dt>LogP</dt><dd>{{ formatNumber(topology.logp, 4) }}</dd></div>
            <div><dt>TPSA</dt><dd>{{ formatNumber(topology.tpsa, 4) }}</dd></div>
            <div><dt>HBA / HBD</dt><dd>{{ topology.hba_count ?? "—" }} / {{ topology.hbd_count ?? "—" }}</dd></div>
            <div><dt>{{ ui('rings') }}</dt><dd>{{ topology.ring_count ?? "—" }}</dd></div>
            <div><dt>{{ ui('scaffoldSmiles') }}</dt><dd>{{ topology.scaffold_smiles ?? "—" }}</dd></div>
            <div><dt>{{ ui('graphHash') }}</dt><dd :title="topology.graph_hash">{{ shortId(topology.graph_hash) }}</dd></div>
          </dl>
        </div>
      </section>

      <section class="entity-count-band" :aria-label="ui('topologyStatistics')">
        <div><span>{{ ui('topologyGeometryCount') }}</span><strong>{{ topology.geometry_count }}</strong></div>
        <div :title="ui('topologyCountsHelp')"><span>{{ ui('topologyConformerCount') }}</span><strong>{{ topology.conformer_count }}</strong></div>
        <div><span>{{ ui('logicalReactions') }}</span><strong>{{ topology.logical_reaction_count }}</strong></div>
        <div><span>{{ ui('topologyDerivation') }}</span><strong>{{ topology.derivation_count }}</strong></div>
      </section>

      <GeometryBrowser
        :key="topology.id"
        :project-id="currentProjectId"
        :topology-id="topology.id"
        @open="openGeometry"
      />

      <section class="entity-related-section" aria-labelledby="related-reactions-title">
        <header><div><span class="eyebrow">LogicalReaction</span><h2 id="related-reactions-title">{{ ui('relatedReactions') }}</h2></div><span>{{ ui('countTotal', reactionsQuery.data.value?.page.total ?? topology.logical_reaction_count) }}</span></header>
        <div v-if="reactionsQuery.isLoading.value" class="entity-related-loading"><div class="loading-block is-wide"></div></div>
        <div v-else-if="reactionsQuery.error.value" class="compact-empty">{{ ui('couldNotLoadRelatedReactions') }}</div>
        <div v-else-if="!reactions.length" class="compact-empty">{{ ui('noVisibleReactionsInThisProject') }}</div>
        <div v-else class="reaction-card-list">
          <ReactionPathCard
            v-for="reaction in reactions"
            :key="reaction.id"
            :reaction="reaction"
            :project-id="reaction.project_id ?? currentProjectId"
          />
        </div>
        <PaginationControls
          :page="reactionPage"
          :page-size="reactionPageSize"
          :max-page-size="TOPOLOGY_CARD_PAGE_SIZE_MAX"
          :label="ui('relatedReactionPages')"
          @previous="previousReactionPage"
          @next="nextReactionPage"
          @jump="jumpReactionPage"
          @page-size-change="updateReactionPageSize"
        />
      </section>

      <section class="entity-related-section">
        <header><div><span class="eyebrow">MappedReaction · transition_state</span><h2>{{ ui('topologyTsMappings') }}</h2></div><span>{{ ui('countTotal', transitionStateReactionsQuery.data.value?.page.total ?? 0) }}</span></header>
        <div v-if="transitionStateReactionsQuery.isLoading.value" class="entity-related-loading"><div class="loading-block is-wide"></div></div>
        <div v-else-if="transitionStateReactionsQuery.error.value" class="compact-empty">{{ ui('tsMappingsError') }}</div>
        <div v-else-if="!transitionStateReactions.length" class="compact-empty">{{ ui('noTsMappings') }}</div>
        <div v-else class="topology-reaction-list">
          <RouterLink v-for="mappedReaction in transitionStateReactions" :key="mappedReaction.id" :to="{ name: 'mapped-reaction-detail', params: { mappedReactionId: mappedReaction.id }, query: withoutCatalogFilters(route.query) }">
            <span><strong>{{ mappedReaction.label || mappedReaction.mapped_reaction_key }}</strong><small>{{ mappedReaction.mapped_reaction_kind }} · {{ mappedReaction.mapped_reaction_smiles }}</small></span>
            <code>{{ shortId(mappedReaction.id) }}</code><ArrowUpRight :size="15" aria-hidden="true" />
          </RouterLink>
        </div>
        <PaginationControls :page="transitionStateReactionPage" :label="ui('tsMappedReactionPages')" @previous="previousTransitionStateReactionPage" @next="nextTransitionStateReactionPage" @jump="jumpTransitionStateReactionPage" />
      </section>
    </template>
  </main>
</template>
