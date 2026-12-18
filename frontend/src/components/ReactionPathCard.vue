<script setup lang="ts">
import { ui } from "@/i18n";
import { ArrowRight, ArrowUpRight, CircleAlert } from "@lucide/vue";
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { RouterLink, useRoute } from "vue-router";
import { formatReactionNumber, labelFor } from "@/format";
import { withoutAccessState } from "@/routeAccessState";
import type { LogicalReactionSummary } from "@/types";

import ChemDoodleGeometry3D from "./ChemDoodleGeometry3D.vue";
import ChemDoodleMolecule from "./ChemDoodleMolecule.vue";
import ReactionCompatibilityBadge from "./ReactionCompatibilityBadge.vue";

const props = defineProps<{
  reaction: LogicalReactionSummary;
  projectId: string | null;
  projectName?: string;
}>();

const route = useRoute();
// Only the reaction catalog owns filters and pagination for the detail page's back link.
const fromCatalog = computed(() => route.name === "reactions");
const detailRoute = computed(() => ({
  name: "reaction-detail",
  hash: fromCatalog.value ? route.hash : "",
  params: { logicalReactionId: props.reaction.id },
  query: {
    ...(fromCatalog.value ? withoutAccessState(route.query) : { scope: route.query.scope }),
    project_id: props.projectId ?? undefined,
  },
}));
const cardRoot = ref<HTMLElement | null>(null);
const isVisible = ref(false);
let observer: IntersectionObserver | null = null;

const reactants = computed(() => props.reaction.reactant_topology_ids ?? []);
const products = computed(() => props.reaction.product_topology_ids ?? []);

onMounted(() => {
  if (!cardRoot.value || typeof IntersectionObserver === "undefined") {
    isVisible.value = true;
    return;
  }
  // The reaction filter sidebar contains two topology editors on mobile.
  // Preload the first cards below that sidebar while keeping desktop lazy
  // loading bounded to the visible result area.
  const rootMargin = window.matchMedia("(max-width: 900px)").matches ? "1800px 0px" : "320px 0px";
  observer = new IntersectionObserver((entries) => {
    const entry = entries.find((candidate) => candidate.target === cardRoot.value);
    if (entry) isVisible.value = entry.isIntersecting;
  }, { rootMargin });
  observer.observe(cardRoot.value);
});
onBeforeUnmount(() => observer?.disconnect());
</script>

<template>
  <article ref="cardRoot" class="reaction-path-card">
    <header class="reaction-card-header">
      <div>
        <span class="eyebrow">LogicalReaction · {{ reaction.cycloaddition_pattern || labelFor(reaction.reaction_class) }}<template v-if="projectName"> · {{ projectName }}</template></span>
        <h3>{{ reaction.label || reaction.reaction_key }}</h3>
      </div>
    </header>
    <ReactionCompatibilityBadge :reaction="reaction" />
    <div class="reaction-path-strip" :aria-label="ui('reactionPathDirection')">
      <div class="path-stage">
        <div class="path-stage-label">{{ ui('substrate') }}</div>
        <div v-if="isVisible && reactants.length" class="path-molecules">
          <ChemDoodleMolecule
            v-for="topologyId in reactants.slice(0, 2)"
            :key="topologyId"
            :topology-id="topologyId"
            :project-id="projectId ?? undefined"
            :height="112"
            :label="ui('substrateTopology', topologyId)"
          />
        </div>
        <div v-else class="path-stage-placeholder"><CircleAlert :size="17" />{{ reactants.length ? ui('scrollToLoadStructure') : ui('noStructure') }}</div>
      </div>
      <ArrowRight class="path-arrow" :size="20" aria-hidden="true" />
      <div class="path-stage is-transition">
        <div class="path-stage-label">{{ ui('transitionState') }}</div>
        <ChemDoodleGeometry3D
          v-if="isVisible && reaction.transition_state_geometry_id"
          :geometry-id="reaction.transition_state_geometry_id"
          :project-id="projectId ?? undefined"
          :height="112"
          :label="ui('transitionState')"
        />
        <div v-else class="path-stage-placeholder">{{ reaction.transition_state_geometry_id ? ui('scrollToLoadStructure') : ui('noTsGeometry') }}</div>
      </div>
      <ArrowRight class="path-arrow" :size="20" aria-hidden="true" />
      <div class="path-stage">
        <div class="path-stage-label">{{ ui('productLabel') }}</div>
        <div v-if="isVisible && products.length" class="path-molecules">
          <ChemDoodleMolecule
            v-for="topologyId in products.slice(0, 2)"
            :key="topologyId"
            :topology-id="topologyId"
            :project-id="projectId ?? undefined"
            :height="112"
            :label="ui('productTopology', topologyId)"
          />
        </div>
        <div v-else class="path-stage-placeholder"><CircleAlert :size="17" />{{ products.length ? ui('scrollToLoadStructure') : ui('noStructure') }}</div>
      </div>
    </div>
    <footer class="reaction-card-footer">
      <span>{{ ui('substratesProducts', reactants.length, products.length) }}</span>
      <span v-if="reaction.similarity_score !== null" class="reaction-similarity">{{ ui('mappedReactionSimilarity', formatReactionNumber(reaction.similarity_score * 100)) }}</span>
      <span v-if="reaction.minimum_activation_gibbs_free_energy_kcal_mol !== null" class="reaction-barrier">
        ΔG‡ {{ formatReactionNumber(reaction.minimum_activation_gibbs_free_energy_kcal_mol) }}–{{ formatReactionNumber(reaction.maximum_activation_gibbs_free_energy_kcal_mol ?? reaction.minimum_activation_gibbs_free_energy_kcal_mol) }} kcal/mol
      </span>
      <span v-else class="reaction-barrier is-missing">{{ ui('missingActivationEnergy') }}</span>
      <span v-if="reaction.minimum_reaction_gibbs_free_energy_kcal_mol !== null" class="reaction-barrier">
        ΔG {{ formatReactionNumber(reaction.minimum_reaction_gibbs_free_energy_kcal_mol) }}–{{ formatReactionNumber(reaction.maximum_reaction_gibbs_free_energy_kcal_mol ?? reaction.minimum_reaction_gibbs_free_energy_kcal_mol) }} kcal/mol
      </span>
      <span v-else class="reaction-barrier is-missing">{{ ui('missingReactionEnergy') }}</span>
      <span class="reaction-mapping-count">{{ ui('mappedReactions', reaction.mapped_reaction_count ?? "—") }}</span>
      <RouterLink class="reaction-card-detail-link" :to="detailRoute">{{ ui('openLogicalReactionDetails') }} <ArrowUpRight :size="14" aria-hidden="true" /></RouterLink>
      <code>{{ reaction.reaction_key }}</code>
    </footer>
    <RouterLink class="reaction-card-direct-link" :to="detailRoute" :title="ui('openOnASeparatePage')" :aria-label="ui('openReactionPathOnASeparatePage', reaction.id)"><ArrowUpRight :size="16" aria-hidden="true" /></RouterLink>
  </article>
</template>
