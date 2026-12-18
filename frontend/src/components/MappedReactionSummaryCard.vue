<script setup lang="ts">
import { ui } from "@/i18n";
import { ArrowUpRight } from "@lucide/vue";
import { useQuery } from "@tanstack/vue-query";
import { computed, ref } from "vue";
import { RouterLink, useRoute } from "vue-router";

import { api, reactionDepictionUrl } from "@/api";
import { formatReactionNumber, shortId } from "@/format";
import { withoutAccessState } from "@/routeAccessState";
import type { MappedReactionSummary } from "@/types";
import ReactionCompatibilityBadge from "./ReactionCompatibilityBadge.vue";
import ReactionThermodynamicProfiles from "./ReactionThermodynamicProfiles.vue";

const props = defineProps<{
  mapped: MappedReactionSummary;
  index: number;
  projectId: string | null;
}>();

const route = useRoute();
const navigationQuery = computed(() => withoutAccessState(route.query));
const isOpen = ref(false);
const depictionError = ref(false);

const depictionUrl = computed(() => reactionDepictionUrl(props.mapped.mapped_reaction_smiles));
const thermodynamics = useQuery({
  queryKey: computed(() => [
    "catalog", "mapped-reaction-thermodynamics",
    { id: props.mapped.id, projectId: props.projectId },
  ]),
  queryFn: ({ signal }) => api.mappedReactionThermodynamics(
    props.mapped.id,
    { projectId: props.projectId ?? undefined },
    signal,
  ),
  enabled: computed(() => isOpen.value && Boolean(props.projectId)),
  staleTime: 120_000,
});
const profiles = computed(() => thermodynamics.data.value?.profiles ?? []);
const thermodynamicsError = computed(() => (
  thermodynamics.error.value instanceof Error
    ? thermodynamics.error.value.message
    : ""
));

function onToggle(event: Event): void {
  isOpen.value = (event.currentTarget as HTMLDetailsElement).open;
}

function energyRange(minimum: number | null, maximum: number | null): string {
  if (minimum === null) return ui("none");
  const upper = maximum ?? minimum;
  return `${formatReactionNumber(minimum)}–${formatReactionNumber(upper)} kcal/mol`;
}
</script>

<template>
  <details class="mapped-summary-card" @toggle="onToggle">
    <summary>
      <span class="mapped-summary-index">{{ ui('mappingNumber', String(index + 1).padStart(2, "0")) }}</span>
      <strong>{{ mapped.label || mapped.mapped_reaction_key }}</strong>
      <ReactionCompatibilityBadge :reaction="mapped" />
      <code :title="mapped.mapping_hash">{{ shortId(mapped.mapping_hash) }}</code>
    </summary>
    <div class="mapped-summary-content">
      <div class="mapped-summary-meta">
        <span>{{ mapped.mapped_reaction_kind }}</span>
        <code :title="mapped.id">{{ mapped.id }}</code>
        <span>ΔG‡ {{ energyRange(mapped.minimum_activation_gibbs_free_energy_kcal_mol, mapped.maximum_activation_gibbs_free_energy_kcal_mol) }}</span>
        <span>ΔG {{ energyRange(mapped.minimum_reaction_gibbs_free_energy_kcal_mol, mapped.maximum_reaction_gibbs_free_energy_kcal_mol) }}</span>
      </div>

      <figure v-if="!depictionError" class="mapped-summary-representation">
        <img
          :src="depictionUrl"
          :alt="ui('mappedReactionDiagram', mapped.label || mapped.mapped_reaction_key)"
          loading="lazy"
          @error="depictionError = true"
        >
        <figcaption><span>{{ ui('reactionDiagram') }}</span><code>{{ ui('diagramLegend') }}</code></figcaption>
      </figure>
      <div v-else class="mapped-summary-representation-state is-error" role="img" :aria-label="ui('diagramUnavailableFor', mapped.mapped_reaction_key)">
        {{ ui('diagramFallback') }}
      </div>
      <code class="mapped-summary-smiles">{{ mapped.mapped_reaction_smiles }}</code>

      <section class="reaction-thermodynamics mapped-summary-thermodynamics" :aria-label="ui('mappedThermoLabel')">
        <header class="thermo-section-header">
          <div><span class="eyebrow">{{ ui('thermoSection') }}</span><h3>{{ ui('mappedThermoLabel') }}</h3></div>
          <span>{{ profiles.length ? ui('calculationProfiles', profiles.length) : ui('loadOnDemand') }}</span>
        </header>
        <div v-if="thermodynamics.isPending.value || thermodynamics.isFetching.value" class="loading-block is-wide"></div>
        <div v-else-if="thermodynamicsError" class="compact-empty is-error" role="alert">{{ ui('couldNotLoadThermodynamics', thermodynamicsError) }}</div>
        <div v-else-if="!profiles.length" class="compact-empty">{{ ui('emptyMappedProfiles') }}</div>
        <ReactionThermodynamicProfiles v-else :profiles="profiles" />
      </section>

      <RouterLink class="command-button is-quiet" :to="{ name: 'mapped-reaction-detail', params: { mappedReactionId: mapped.id }, query: navigationQuery, hash: route.hash }"><ArrowUpRight :size="15" aria-hidden="true" />{{ ui('openMappedReactionDetails') }}</RouterLink>
    </div>
  </details>
</template>
