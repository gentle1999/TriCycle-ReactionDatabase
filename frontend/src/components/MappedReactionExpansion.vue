<script setup lang="ts">
import { ui } from "@/i18n";
import ReactionCompatibilityBadge from "./ReactionCompatibilityBadge.vue";
import ReactionThermodynamicProfiles from "./ReactionThermodynamicProfiles.vue";
import { ArrowRight, ArrowUpRight, ChevronRight } from "@lucide/vue";
import { useQuery } from "@tanstack/vue-query";
import { computed, defineAsyncComponent, ref, watch } from "vue";
import { RouterLink, useRoute } from "vue-router";

import { api } from "@/api";
import { formatDurationSeconds, formatProtocolLevel, formatReactionNumber, labelFor, shortId } from "@/format";
import { withoutCatalogFilters } from "@/catalogFilterUrl";
import type {
  LogicalReactionDetail,
  MappedReactionDetail,
  MappedReactionNode,
  MappedReactionNodeGeometry,
  PageInfo,
} from "@/types";

import ChemDoodleGeometry3D from "./ChemDoodleGeometry3D.vue";
import ChemDoodleMolecule from "./ChemDoodleMolecule.vue";
import PaginationControls from "./PaginationControls.vue";
import type { ReactionPotentialEnergyProfile } from "./ReactionPotentialEnergyDiagram.vue";

const ReactionPotentialEnergyDiagram = defineAsyncComponent(() => import("./ReactionPotentialEnergyDiagram.vue"));

const props = defineProps<{
  reaction: LogicalReactionDetail;
  mappedReaction: MappedReactionDetail | null;
  mappedLoading: boolean;
  projectId: string | null;
}>();

const emit = defineEmits<{
  openFrame: [id: string];
}>();
const route = useRoute();
const navigationQuery = computed(() => withoutCatalogFilters(route.query));

const nodeRoleOrder: Record<string, number> = {
  reactant: 0,
  reactant_complex: 1,
  transition_state: 2,
  intermediate: 3,
  product_complex: 4,
  product: 5,
  other: 6,
};

const activeNodeId = ref<string | null>(null);
const logicalParticipantsById = computed(() => new Map(
  props.reaction.participants.map((participant) => [participant.id, participant]),
));
const mappedReactants = computed(() => [...(props.mappedReaction?.participants ?? [])]
  .filter((participant) => participant.side === "reactant")
  .sort((left, right) => left.template_index - right.template_index));
const mappedProducts = computed(() => [...(props.mappedReaction?.participants ?? [])]
  .filter((participant) => participant.side === "product")
  .sort((left, right) => left.template_index - right.template_index));
const orderedNodes = computed(() => [...(props.mappedReaction?.nodes ?? [])].sort((left, right) => {
  const roleDifference = (nodeRoleOrder[left.role] ?? nodeRoleOrder.other) - (nodeRoleOrder[right.role] ?? nodeRoleOrder.other);
  return roleDifference || left.node_index - right.node_index;
}));
const selectedNode = computed<MappedReactionNode | null>(() => {
  const nodes = orderedNodes.value;
  return nodes.find((node) => node.id === activeNodeId.value) ?? nodes[0] ?? null;
});
const selectedGeometryRows = computed(() => {
  const rows = new Map<string, {
    key: string;
    componentIndex: number;
    componentKey: string;
    participantRole: string | null;
    geometries: MappedReactionNodeGeometry[];
  }>();
  for (const geometry of selectedNode.value?.geometries ?? []) {
    const key = `${geometry.component_index}:${geometry.component_key}`;
    const row = rows.get(key) ?? {
      key,
      componentIndex: geometry.component_index,
      componentKey: geometry.component_key,
      participantRole: geometry.participant_role,
      geometries: [],
    };
    row.geometries.push(geometry);
    rows.set(key, row);
  }
  return [...rows.values()]
    .sort((left, right) => left.componentIndex - right.componentIndex || left.componentKey.localeCompare(right.componentKey))
    .map((row) => ({
      ...row,
      geometries: [...row.geometries].sort((left, right) => left.coordinate_index - right.coordinate_index),
    }));
});
const GEOMETRY_PAGE_LIMIT = 6;
const geometryPageOffset = ref(0);
const selectedGeometryTotal = computed(() => selectedGeometryRows.value
  .reduce((total, row) => total + row.geometries.length, 0));
const selectedGeometryPage = computed<PageInfo>(() => ({
  total: selectedGeometryTotal.value,
  limit: GEOMETRY_PAGE_LIMIT,
  offset: geometryPageOffset.value,
}));
const visibleSelectedGeometryRows = computed(() => {
  let skip = geometryPageOffset.value;
  let remaining = GEOMETRY_PAGE_LIMIT;
  const rows: typeof selectedGeometryRows.value = [];
  for (const row of selectedGeometryRows.value) {
    if (remaining <= 0) break;
    if (skip >= row.geometries.length) {
      skip -= row.geometries.length;
      continue;
    }
    const geometries = row.geometries.slice(skip, skip + remaining);
    if (geometries.length) rows.push({ ...row, geometries });
    remaining -= geometries.length;
    skip = 0;
  }
  return rows;
});
const thermodynamics = useQuery({
  queryKey: computed(() => ["catalog", "mapped-reaction-thermodynamics", { id: props.mappedReaction?.id, projectId: props.projectId }]),
  queryFn: ({ signal }) => api.mappedReactionThermodynamics(props.mappedReaction?.id ?? "", { projectId: props.projectId ?? undefined }, signal),
  enabled: computed(() => Boolean(props.projectId && props.mappedReaction?.id)),
  staleTime: 120_000,
});
const profiles = computed(() => thermodynamics.data.value?.profiles ?? []);

const HARTREE_TO_KCAL_MOL = 627.5094740631;

function finiteNumber(value: number | null | undefined): value is number {
  return value !== null && value !== undefined && Number.isFinite(value);
}

// Keep each state, reference and barrier within a single calculation profile.
// Preserve the original profile number even if incomplete profiles are omitted.
const thermodynamicPotentialProfiles = computed(() => profiles.value.flatMap<ReactionPotentialEnergyProfile>((profile, index) => {
  const reference = profile.reactants?.gibbs_free_energy_hartree;
  const ts = profile.transition_state?.gibbs_free_energy_hartree;
  const product = profile.products?.gibbs_free_energy_hartree;
  if (!finiteNumber(reference) || !finiteNumber(ts) || !finiteNumber(product)) return [];

  const forward = profile.activation?.gibbs_free_energy_kcal_mol;
  const reaction = profile.reaction?.gibbs_free_energy_kcal_mol;
  const barrier = finiteNumber(forward) ? forward : (ts - reference) * HARTREE_TO_KCAL_MOL;
  const change = finiteNumber(reaction) ? reaction : (product - reference) * HARTREE_TO_KCAL_MOL;
  const id = JSON.stringify([
    profile.mapped_reaction_id, profile.electronic_level, profile.thermochemistry_level,
    profile.level_of_theory, profile.temperature_kelvin, profile.pressure_atm, profile.policy_version, index,
  ]);
  return [{
    id,
    number: index + 1,
    levelOfTheory: profile.level_of_theory,
    temperatureKelvin: profile.temperature_kelvin,
    pressureAtm: profile.pressure_atm,
    stages: [
      { id: "reactant", label: ui("reactant"), energyHartree: reference, relativeEnergy: 0 },
      { id: "transition_state", label: "TS", energyHartree: ts, relativeEnergy: barrier },
      { id: "product", label: ui("product"), energyHartree: product, relativeEnergy: change },
    ],
    reactionEnergyKcalMol: change,
    forwardBarrierKcalMol: barrier,
    reverseBarrierKcalMol: barrier - change,
  }];
}));

const energyProfile = useQuery({
  queryKey: computed(() => ["catalog", "mapped-reaction-energy-profile", { id: props.mappedReaction?.id, projectId: props.projectId }]),
  queryFn: ({ signal }) => api.reactionEnergyProfile(
    props.mappedReaction?.id ?? "",
    { projectId: props.projectId ?? undefined, energyKind: "gibbs_free_energy_hartree" },
    signal,
  ),
  // The fallback endpoint rebuilds the detail and can only draw a TS edge.
  enabled: computed(() => Boolean(
    props.projectId && props.mappedReaction?.edges.some((edge) => edge.transition_state_node_id)
    && !thermodynamics.isPending.value && !thermodynamicPotentialProfiles.value.length,
  )),
  staleTime: 120_000,
});
const energyPotentialProfile = computed<ReactionPotentialEnergyProfile | null>(() => {
  const profile = energyProfile.data.value;
  if (!profile) return null;
  const points = new Map(profile.points.map((point) => [point.node_id, point]));
  const edge = profile.edges.find((candidate) => {
    const transitionStateId = candidate.transition_state_node_id;
    if (!transitionStateId) return false;
    return [candidate.source_node_id, transitionStateId, candidate.target_node_id]
      .every((id) => {
        const point = points.get(id);
        return finiteNumber(point?.energy_hartree) && finiteNumber(point.relative_energy_kcal_mol);
      });
  });
  if (!edge || !edge.transition_state_node_id) return null;
  const source = points.get(edge.source_node_id);
  const transitionState = points.get(edge.transition_state_node_id);
  const target = points.get(edge.target_node_id);
  if (!source || !transitionState || !target) return null;
  return {
    id: edge.edge_id,
    number: null,
    pressureAtm: null,
    levelOfTheory: null,
    temperatureKelvin: null,
    stages: [
      { id: source.node_id, label: ui("reactant"), energyHartree: source.energy_hartree!, relativeEnergy: source.relative_energy_kcal_mol! },
      { id: transitionState.node_id, label: "TS", energyHartree: transitionState.energy_hartree!, relativeEnergy: transitionState.relative_energy_kcal_mol! },
      { id: target.node_id, label: ui("product"), energyHartree: target.energy_hartree!, relativeEnergy: target.relative_energy_kcal_mol! },
    ],
    reactionEnergyKcalMol: edge.reaction_energy_kcal_mol,
    forwardBarrierKcalMol: edge.forward_barrier_kcal_mol,
    reverseBarrierKcalMol: edge.reverse_barrier_kcal_mol,
  };
});
// Prefer materialized endpoint thermochemistry; fall back to complete node composites for older paths.
const potentialEnergyProfiles = computed(() => {
  if (thermodynamicPotentialProfiles.value.length) return thermodynamicPotentialProfiles.value;
  return energyPotentialProfile.value ? [energyPotentialProfile.value] : [];
});

function mappedParticipantRole(logicalParticipantId: string, side: string): string {
  return logicalParticipantsById.value.get(logicalParticipantId)?.role ?? side;
}

function previousGeometryPage(): void {
  geometryPageOffset.value = Math.max(0, geometryPageOffset.value - GEOMETRY_PAGE_LIMIT);
}

function nextGeometryPage(): void {
  if (geometryPageOffset.value + GEOMETRY_PAGE_LIMIT < selectedGeometryTotal.value) {
    geometryPageOffset.value += GEOMETRY_PAGE_LIMIT;
  }
}

function jumpGeometryPage(offset: number): void {
  const maxOffset = selectedGeometryTotal.value > 0
    ? Math.floor((selectedGeometryTotal.value - 1) / GEOMETRY_PAGE_LIMIT) * GEOMETRY_PAGE_LIMIT
    : 0;
  geometryPageOffset.value = Math.max(0, Math.min(offset, maxOffset));
}

watch(orderedNodes, (nodes) => { activeNodeId.value = nodes[0]?.id ?? null; }, { immediate: true });
watch(() => selectedNode.value?.id, () => { geometryPageOffset.value = 0; }, { immediate: true });
watch(selectedGeometryTotal, (total) => {
  const maxOffset = total > 0
    ? Math.floor((total - 1) / GEOMETRY_PAGE_LIMIT) * GEOMETRY_PAGE_LIMIT
    : 0;
  geometryPageOffset.value = Math.min(geometryPageOffset.value, maxOffset);
});
</script>

<template>
  <section class="mapped-reaction-expansion" :aria-labelledby="`mapped-reaction-title-${reaction.id}`">
    <header class="workspace-header compact-workspace-header">
      <div>
        <span class="eyebrow">{{ ui('mappedReactionLabel') }}</span>
        <ReactionCompatibilityBadge v-if="mappedReaction" :reaction="mappedReaction" detail />
        <h2 :id="`mapped-reaction-title-${reaction.id}`">{{ mappedReaction?.label || mappedReaction?.mapped_reaction_key || ui('mappedReactionDetails') }}</h2>
        <code class="mapped-reaction-smiles">{{ mappedReaction?.mapped_reaction_smiles ?? ui('loadingMappedReaction') }}</code>
      </div>
      <dl class="header-facts"><div><dt>{{ ui('logicalReaction') }}</dt><dd>{{ shortId(reaction.id) }}</dd></div><div><dt>{{ ui('participants') }}</dt><dd>{{ mappedReaction?.participants.length ?? "—" }}</dd></div></dl>
    </header>

    <section v-if="profiles.length" class="reaction-thermodynamics" :aria-label="ui('reactionThermodynamics')">
      <header class="thermo-section-header"><div><span class="eyebrow">{{ ui('thermoSection') }}</span><h3>{{ ui('thermodynamicsSummary') }}</h3></div><span>{{ ui('calculationProfiles', profiles.length) }}</span></header>
      <ReactionThermodynamicProfiles :profiles="profiles" />
    </section>

    <ReactionPotentialEnergyDiagram v-if="potentialEnergyProfiles.length" :profiles="potentialEnergyProfiles" />

    <section v-if="mappedReaction" class="reaction-equation compact-equation" :aria-label="ui('mappedSubstratesAndProducts')">
      <div class="equation-side">
        <article v-for="participant in mappedReactants" :key="participant.id" class="molecule-item">
          <div class="molecule-caption"><span><strong>{{ labelFor(mappedParticipantRole(participant.logical_reaction_participant_id, participant.side)) }}</strong><small>{{ participant.mapped_smiles }}</small></span><RouterLink :to="{ name: 'topology-detail', params: { topologyId: participant.topology_id }, query: navigationQuery }" :title="ui('viewSpecificMolecularTopology')" :aria-label="ui('viewTopologyById', participant.topology_id)"><ArrowUpRight :size="15" aria-hidden="true" /></RouterLink></div>
          <ChemDoodleMolecule :topology-id="participant.topology_id" :project-id="projectId ?? undefined" :atom-map-numbers="participant.atom_map_numbers" :height="170" :label="participant.mapped_smiles" />
          <div class="mapped-topology-links">
            <span>{{ ui('specificTopology') }}</span><RouterLink :to="{ name: 'topology-detail', params: { topologyId: participant.topology_id }, query: navigationQuery }">{{ shortId(participant.topology_id) }}</RouterLink>
            <template v-if="participant.logical_topology_id !== participant.topology_id">
              <span>{{ ui('logicalTopology') }}</span><RouterLink :to="{ name: 'topology-detail', params: { topologyId: participant.logical_topology_id }, query: navigationQuery }">{{ shortId(participant.logical_topology_id) }}</RouterLink>
            </template>
          </div>
        </article>
      </div>
      <div class="equation-arrow"><ArrowRight :size="24" aria-hidden="true" /></div>
      <div class="equation-side is-product">
        <article v-for="participant in mappedProducts" :key="participant.id" class="molecule-item">
          <div class="molecule-caption"><span><strong>{{ labelFor(mappedParticipantRole(participant.logical_reaction_participant_id, participant.side)) }}</strong><small>{{ participant.mapped_smiles }}</small></span><RouterLink :to="{ name: 'topology-detail', params: { topologyId: participant.topology_id }, query: navigationQuery }" :title="ui('viewSpecificMolecularTopology')" :aria-label="ui('viewTopologyById', participant.topology_id)"><ArrowUpRight :size="15" aria-hidden="true" /></RouterLink></div>
          <ChemDoodleMolecule :topology-id="participant.topology_id" :project-id="projectId ?? undefined" :atom-map-numbers="participant.atom_map_numbers" :height="170" :label="participant.mapped_smiles" />
          <div class="mapped-topology-links">
            <span>{{ ui('specificTopology') }}</span><RouterLink :to="{ name: 'topology-detail', params: { topologyId: participant.topology_id }, query: navigationQuery }">{{ shortId(participant.topology_id) }}</RouterLink>
            <template v-if="participant.logical_topology_id !== participant.topology_id">
              <span>{{ ui('logicalTopology') }}</span><RouterLink :to="{ name: 'topology-detail', params: { topologyId: participant.logical_topology_id }, query: navigationQuery }">{{ shortId(participant.logical_topology_id) }}</RouterLink>
            </template>
          </div>
        </article>
      </div>
    </section>
    <div v-else class="loading-block is-wide mapped-equation-loading"></div>

    <section class="mapped-section">
      <div class="section-heading mapped-heading">
        <div><span class="eyebrow">MappedReaction</span><h3>{{ ui('nodesAndGeometries') }}</h3></div>
      </div>
      <div v-if="mappedLoading" class="loading-block is-wide"></div>
      <div v-else-if="!mappedReaction" class="compact-empty">{{ ui('noMappedPathsForThisReaction') }}</div>
      <template v-else>
        <div class="mapped-meta"><span>{{ mappedReaction.mapped_reaction_kind }}</span><code>{{ mappedReaction.mapped_reaction_key }}</code><code :title="mappedReaction.mapping_hash">hash {{ shortId(mappedReaction.mapping_hash) }}</code></div>
        <nav class="node-rail" :aria-label="ui('reactionNodes')">
          <template v-for="(node, index) in orderedNodes" :key="node.id">
            <button type="button" class="node-step" :class="{ 'is-active': selectedNode?.id === node.id }" @click="activeNodeId = node.id"><span>{{ String(index + 1).padStart(2, "0") }}</span><strong>{{ labelFor(node.role) }}</strong><small>{{ ui('geometriesLabel', node.geometries.length) }}</small></button>
            <ChevronRight v-if="index < orderedNodes.length - 1" :size="18" aria-hidden="true" />
          </template>
        </nav>
        <section v-if="selectedNode" class="node-detail">
          <header class="node-detail-header"><div><span class="eyebrow">{{ ui('nodeNumber', selectedNode.node_key) }}</span><h3>{{ labelFor(selectedNode.role) }}</h3></div><dl v-if="selectedNode.additive_properties" class="node-energy-summary"><div><dt>{{ ui('electronicEnergy') }}</dt><dd>{{ formatReactionNumber(selectedNode.additive_properties.electronic_energy_hartree) }}</dd></div><div><dt>Gibbs</dt><dd>{{ formatReactionNumber(selectedNode.additive_properties.gibbs_free_energy_hartree) }}</dd></div></dl></header>
          <div class="geometry-component-list">
            <section v-for="row in visibleSelectedGeometryRows" :key="row.key" class="geometry-component-row">
              <header class="geometry-component-row-header"><div><span class="eyebrow">{{ ui('componentNumber', row.componentIndex + 1) }}</span><h4>{{ row.participantRole ? labelFor(row.participantRole) : row.componentKey }}</h4></div><code>{{ row.componentKey }}</code></header>
              <div class="geometry-grid"><article v-for="geometry in row.geometries" :key="geometry.id" class="geometry-item"><header><div><strong>{{ geometry.participant_role ? labelFor(geometry.participant_role) : geometry.component_key }}</strong><span>{{ ui('coordinates', geometry.coordinate_index + 1) }}</span></div><span v-if="geometry.is_primary" class="primary-tag">{{ ui('primaryGeometry') }}</span><RouterLink class="geometry-direct-link" :to="{ name: 'geometry-detail', params: { geometryId: geometry.geometry_id }, query: navigationQuery }" :title="ui('viewGeometry')" :aria-label="ui('viewGeometryLabel', geometry.geometry_id)"><ArrowUpRight :size="15" aria-hidden="true" /></RouterLink></header><ChemDoodleGeometry3D :geometry-id="geometry.geometry_id" :project-id="projectId ?? undefined" :label="geometry.canonical_isomeric_smiles ?? undefined" :height="220" /><code class="smiles-line">{{ geometry.canonical_isomeric_smiles ?? ui('smilesUnavailable') }}</code><dl class="property-grid"><div><dt>{{ ui('electronicStructureLevel') }}</dt><dd :title="formatProtocolLevel(geometry.energy_view.electronic_level)">{{ formatProtocolLevel(geometry.energy_view.electronic_level) }}</dd></div><div><dt>{{ ui('thermochemistryLevel') }}</dt><dd :title="formatProtocolLevel(geometry.energy_view.thermochemistry_level)">{{ formatProtocolLevel(geometry.energy_view.thermochemistry_level) }}</dd></div><div><dt>{{ ui('electronicEnergyEh') }}</dt><dd>{{ formatReactionNumber(geometry.energy_view.electronic_energy_hartree) }}</dd></div><div><dt>Gibbs / Eh</dt><dd>{{ formatReactionNumber(geometry.energy_view.gibbs_free_energy_hartree) }}</dd></div><div><dt>{{ ui('entropyCalMolK') }}</dt><dd>{{ formatReactionNumber(geometry.energy_view.entropy_cal_mol_k) }}</dd></div></dl><div class="frame-links"><div v-for="calculation in geometry.calculations" :key="calculation.id" class="frame-link-item"><button type="button" @click="emit('openFrame', calculation.id)"><span>{{ labelFor(calculation.frame_role) }}</span><code>{{ formatReactionNumber(calculation.selected_energy_hartree) }}</code><code class="frame-link-level" :title="ui('calculationLevel', formatProtocolLevel(calculation.protocol_level))">{{ formatProtocolLevel(calculation.protocol_level) }}</code><code class="frame-link-runtime" :title="ui('frameRuntime', formatDurationSeconds(calculation.running_time_seconds))">{{ formatDurationSeconds(calculation.running_time_seconds) }}</code><ChevronRight :size="15" aria-hidden="true" /></button><RouterLink :to="{ name: 'calculation-detail', params: { frameId: calculation.id }, query: navigationQuery }" :title="ui('openOnASeparatePage')" :aria-label="ui('openFrameById', calculation.id)"><ArrowUpRight :size="15" aria-hidden="true" /></RouterLink></div></div></article></div>
            </section>
          </div>
          <PaginationControls class="mapped-geometry-pagination" :page="selectedGeometryPage" :label="ui('nodeGeometryPages')" @previous="previousGeometryPage" @next="nextGeometryPage" @jump="jumpGeometryPage" />
        </section>
      </template>
    </section>

  </section>
</template>
