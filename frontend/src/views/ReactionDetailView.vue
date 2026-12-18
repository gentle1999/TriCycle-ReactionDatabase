<script setup lang="ts">
import { ui } from "@/i18n";
import { ArrowLeft, ArrowUpRight } from "@lucide/vue";
import { useQuery } from "@tanstack/vue-query";
import { computed, ref } from "vue";
import { RouterLink, useRoute } from "vue-router";

import { useFrameDetail } from "@/composables/useEntityQueries";
import { api } from "@/api";
import ChemDoodleMolecule from "@/components/ChemDoodleMolecule.vue";
import FrameDrawer from "@/components/FrameDrawer.vue";
import MappedReactionExpansion from "@/components/MappedReactionExpansion.vue";
import MappedReactionSummaryCard from "@/components/MappedReactionSummaryCard.vue";
import ReactionCompatibilityBadge from "@/components/ReactionCompatibilityBadge.vue";
import { useProjectContext } from "@/composables/useProjectContext";
import { labelFor, shortId } from "@/format";
import { withoutCatalogFilters } from "@/catalogFilterUrl";
import { withoutAccessState } from "@/routeAccessState";
import type { LogicalReactionParticipant, MappedReactionSummary } from "@/types";

const route = useRoute();
const projectContext = useProjectContext();
const currentProjectId = projectContext.currentProjectId;
const logicalReactionId = computed(() =>
  typeof route.params.logicalReactionId === "string" ? route.params.logicalReactionId : null,
);
const mappedReactionId = computed(() =>
  typeof route.params.mappedReactionId === "string" ? route.params.mappedReactionId : null,
);
const isMappedReactionPage = computed(() => mappedReactionId.value !== null);
const navigationQuery = computed(() => withoutAccessState(route.query));
const selectedFrameId = ref<string | null>(null);

const mappedQuery = useQuery({
  queryKey: computed(() => ["reaction-detail-mapped", { id: mappedReactionId.value, projectId: currentProjectId.value }]),
  queryFn: ({ signal }) => api.mappedReaction(
    mappedReactionId.value ?? "",
    { projectId: currentProjectId.value ?? undefined },
    signal,
  ),
  enabled: computed(() => mappedReactionId.value !== null && currentProjectId.value !== null),
  staleTime: 60_000,
});

const reactionId = computed(() =>
  logicalReactionId.value ?? mappedQuery.data.value?.logical_reaction_id ?? null,
);
const reactionQuery = useQuery({
  queryKey: computed(() => ["reaction-detail-page", { id: reactionId.value, projectId: currentProjectId.value }]),
  queryFn: ({ signal }) => api.reaction(
    reactionId.value ?? "",
    { projectId: currentProjectId.value ?? undefined },
    signal,
  ),
  enabled: computed(() => reactionId.value !== null && currentProjectId.value !== null),
  staleTime: 60_000,
});

const error = computed(() => {
  const source = mappedQuery.error.value ?? reactionQuery.error.value;
  return source instanceof Error ? source.message : "";
});
const frameQuery = useFrameDetail(currentProjectId, selectedFrameId);
const frameError = computed(() => frameQuery.error.value instanceof Error ? frameQuery.error.value.message : "");
const reaction = computed(() => reactionQuery.data.value ?? null);
const mappedReaction = computed(() => mappedQuery.data.value ?? null);
const logicalReactants = computed(() =>
  [...(reaction.value?.participants ?? [])]
    .filter((participant) => participant.side === "reactant")
    .sort((left, right) => left.participant_index - right.participant_index),
);
const logicalProducts = computed(() =>
  [...(reaction.value?.participants ?? [])]
    .filter((participant) => participant.side === "product")
    .sort((left, right) => left.participant_index - right.participant_index),
);
const mappedSummaries = computed<MappedReactionSummary[]>(() => reaction.value?.mapped_reactions ?? []);
const mappedCount = computed(() => reaction.value?.mapped_reaction_count ?? mappedSummaries.value.length);

function participantRole(participant: LogicalReactionParticipant): string {
  return participant.role ? labelFor(participant.role) : labelFor(participant.side);
}
</script>

<template>
  <main class="entity-detail-page reaction-detail-page" :aria-labelledby="isMappedReactionPage ? 'mapped-reaction-detail-title' : 'reaction-detail-title'">
    <template v-if="isMappedReactionPage">
      <header class="entity-detail-header">
        <div>
          <RouterLink
            v-if="reaction"
            class="entity-back-link"
            :to="{ name: 'reaction-detail', params: { logicalReactionId: reaction.id }, query: navigationQuery, hash: route.hash }"
          ><ArrowLeft :size="15" aria-hidden="true" />{{ ui('backToLogicalReaction') }}</RouterLink>
          <RouterLink v-else class="entity-back-link" :to="{ name: 'reactions', query: navigationQuery, hash: route.hash }"><ArrowLeft :size="15" aria-hidden="true" />{{ ui('reactionCatalog') }}</RouterLink>
          <span class="eyebrow">{{ ui('mappedReactionLabel') }}</span>
          <h1 id="mapped-reaction-detail-title">{{ mappedReaction?.label || mappedReaction?.mapped_reaction_key || ui('mappedReactionDetails') }}</h1>
          <p>{{ ui('mappedDetailIntro') }}</p>
          <ReactionCompatibilityBadge v-if="mappedReaction" :reaction="mappedReaction" detail />
        </div>
      </header>
    </template>
    <template v-else>
      <header class="entity-detail-header">
        <div>
          <RouterLink class="entity-back-link" :to="{ name: 'reactions', query: navigationQuery, hash: route.hash }"><ArrowLeft :size="15" aria-hidden="true" />{{ ui('reactionCatalog') }}</RouterLink>
          <span class="eyebrow">{{ ui('logicalReactionLabel') }}</span>
          <h1 id="reaction-detail-title">{{ reaction?.label || reaction?.reaction_key || ui('logicalReactionDetails') }}</h1>
          <p>{{ ui('logicalDetailIntro') }}</p>
          <ReactionCompatibilityBadge v-if="reaction" :reaction="reaction" detail />
        </div>
      </header>
    </template>

    <section v-if="reactionQuery.isLoading.value || mappedQuery.isLoading.value" class="entity-detail-loading"><div class="loading-block"></div><div class="loading-block is-wide"></div></section>
    <section v-else-if="error" class="entity-detail-state is-error" role="alert"><strong>{{ isMappedReactionPage ? ui('couldNotLoadMappedReaction') : ui('couldNotLoadLogicalReaction') }}</strong><p>{{ error }}</p></section>
    <section v-else-if="!reaction" class="entity-detail-state"><strong>{{ isMappedReactionPage ? ui('thisMappedReactionDoesNotExistOr') : ui('logicalReactionUnavailable') }}</strong></section>
    <section v-else-if="isMappedReactionPage" class="reaction-detail-body mapped-reaction-page-body">
      <div class="reaction-detail-summary"><span>MappedReaction</span><code :title="mappedReaction?.id">{{ shortId(mappedReaction?.id ?? mappedReactionId) }}</code><span>{{ ui('parentLogicalReaction', reaction.label || reaction.reaction_key) }}</span></div>
      <MappedReactionExpansion
        :reaction="reaction"
        :mapped-reaction="mappedReaction"
        :mapped-loading="mappedQuery.isLoading.value"
        :project-id="currentProjectId"
        @open-frame="selectedFrameId = $event"
      />
    </section>
    <section v-else class="reaction-detail-body logical-reaction-page-body">
      <div class="reaction-detail-summary"><span>LogicalReaction</span><code :title="reaction.id">{{ shortId(reaction.id) }}</code><span>{{ ui('logicalReactionTotals', reaction.participants.length, mappedCount) }}</span></div>

      <section class="logical-reaction-overview" aria-labelledby="logical-reaction-overview-title">
        <header class="section-heading"><div><span class="eyebrow">LogicalReaction</span><h2 id="logical-reaction-overview-title">{{ ui('logicalReactionParticipants') }}</h2></div><span>{{ ui('logicalTopologyDescription') }}</span></header>
        <div class="logical-equation">
          <div class="logical-equation-side">
            <article v-for="participant in logicalReactants" :key="participant.id" class="logical-participant-card">
              <header><strong>{{ participantRole(participant) }}</strong><RouterLink :to="{ name: 'topology-detail', params: { topologyId: participant.topology_id }, query: withoutCatalogFilters(route.query) }" :aria-label="ui('viewLogicalTopology', participant.topology_id)"><ArrowUpRight :size="15" aria-hidden="true" /></RouterLink></header>
              <ChemDoodleMolecule
                :topology-id="participant.topology_id"
                :project-id="currentProjectId ?? undefined"
                :height="180"
                :label="participant.canonical_isomeric_smiles ?? ui('logicalTopologyLabel', participant.topology_id)"
              />
              <code>{{ participant.canonical_isomeric_smiles ?? ui('smilesUnavailable') }}</code>
              <small>{{ ui('logicalTopologyLabel', shortId(participant.topology_id)) }}</small>
            </article>
          </div>
          <span class="logical-equation-arrow" aria-hidden="true">→</span>
          <div class="logical-equation-side is-product">
            <article v-for="participant in logicalProducts" :key="participant.id" class="logical-participant-card">
              <header><strong>{{ participantRole(participant) }}</strong><RouterLink :to="{ name: 'topology-detail', params: { topologyId: participant.topology_id }, query: withoutCatalogFilters(route.query) }" :aria-label="ui('viewLogicalTopology', participant.topology_id)"><ArrowUpRight :size="15" aria-hidden="true" /></RouterLink></header>
              <ChemDoodleMolecule
                :topology-id="participant.topology_id"
                :project-id="currentProjectId ?? undefined"
                :height="180"
                :label="participant.canonical_isomeric_smiles ?? ui('logicalTopologyLabel', participant.topology_id)"
              />
              <code>{{ participant.canonical_isomeric_smiles ?? ui('smilesUnavailable') }}</code>
              <small>{{ ui('logicalTopologyLabel', shortId(participant.topology_id)) }}</small>
            </article>
          </div>
        </div>
      </section>

      <section class="logical-mapped-reactions" aria-labelledby="logical-mapped-reactions-title">
        <header class="section-heading"><div><span class="eyebrow">MappedReaction</span><h2 id="logical-mapped-reactions-title">{{ ui('strictlyMappedReactions') }}</h2></div><span>{{ ui('collapsedByDefault', mappedCount) }}</span></header>
        <div v-if="!mappedSummaries.length" class="compact-empty">{{ ui('noMappedReactions') }}</div>
        <div v-else class="mapped-summary-list">
          <MappedReactionSummaryCard
            v-for="(mapped, index) in mappedSummaries"
            :key="mapped.id"
            :mapped="mapped"
            :index="index"
            :project-id="currentProjectId"
          />
        </div>
      </section>
    </section>

    <FrameDrawer :open="selectedFrameId !== null" :loading="frameQuery.isLoading.value" :error="frameError" :frame="frameQuery.data.value ?? null" :project-id="currentProjectId ?? undefined" @close="selectedFrameId = null" />
  </main>
</template>
