<script setup lang="ts">
import { ui } from "@/i18n";
import { ArrowUpRight, ChevronRight, Download, Network } from "@lucide/vue";
import { computed } from "vue";
import { RouterLink, useRoute } from "vue-router";

import { apiUrl } from "@/api";
import { useSession } from "@/composables/useSession";
import { formatDurationSeconds, formatEnergy, formatNumber, shortId } from "@/format";
import { withoutCatalogFilters } from "@/catalogFilterUrl";
import { withoutAccessState } from "@/routeAccessState";
import type { GeometryDetail } from "@/types";

import ChemDoodleGeometry3D from "./ChemDoodleGeometry3D.vue";
import GeometryDofPreview from "./GeometryDofPreview.vue";

const props = defineProps<{
  geometry: GeometryDetail;
  projectId?: string;
}>();

const { can } = useSession();
const canDownload = computed(() => can(props.projectId ?? null, "artifact:download"));
const emit = defineEmits<{ openFrame: [id: string] }>();
const route = useRoute();
const navigationQuery = computed(() => withoutAccessState(route.query));
const totalSpin = computed<number | null>(() => {
  const multiplicity = props.geometry.multiplicity;
  return multiplicity === null ? null : (multiplicity - 1) / 2;
});
const imaginaryFrequencyLabel = computed(() => ({
  present: ui("imaginaryFrequencyBadge"),
  absent: ui("noImaginaryFrequencies"),
  unavailable: ui("frequencyDataUnavailable"),
})[props.geometry.imaginary_frequency_status]);

function energySourceLabel(id: string | null): string {
  return id ? shortId(id) : ui("noneSelected");
}

function formatSpin(value: number | null): string {
  if (value === null) return "—";
  return Number.isInteger(value) ? String(value) : value.toFixed(1);
}

function geometryDownloadUrl(format: "sdf" | "xyz"): string {
  const query = new URLSearchParams();
  if (props.projectId) query.set("project_id", props.projectId);
  const suffix = query.size > 0 ? `?${query.toString()}` : "";
  return apiUrl(`/api/depictions/geometry/${encodeURIComponent(props.geometry.id)}.${format}${suffix}`);
}
</script>

<template>
  <div class="geometry-detail-content">
    <nav class="frame-resource-links" :aria-label="ui('relatedGeometryResources')">
      <RouterLink :to="{ name: 'topology-detail', params: { topologyId: geometry.topology_id }, hash: route.hash, query: navigationQuery }" :title="ui('viewMolecularTopology')" :aria-label="ui('viewMolecularTopology')">
        <Network :size="15" aria-hidden="true" /><span>{{ ui('molecularTopology') }}</span>
      </RouterLink>
      <a v-if="canDownload" :href="geometryDownloadUrl('xyz')" :download="`geometry-${geometry.id}.xyz`" :title="ui('downloadXyzCoordinates')">
        <Download :size="15" aria-hidden="true" /><span>{{ ui('downloadXyz') }}</span>
      </a>
      <a v-if="canDownload" :href="geometryDownloadUrl('sdf')" :download="`geometry-${geometry.id}.sdf`" :title="ui('downloadSdfStructure')">
        <Download :size="15" aria-hidden="true" /><span>{{ ui('downloadSdf') }}</span>
      </a>
    </nav>
    <section class="geometry-structure-views" :aria-label="ui('geometryStructureView')">
      <section class="geometry-structure-view">
        <header><strong>{{ ui('geometry3D') }}</strong></header>
        <ChemDoodleGeometry3D :geometry-id="geometry.id" :project-id="projectId" :label="geometry.canonical_isomeric_smiles ?? undefined" :height="320" />
      </section>
      <section class="geometry-structure-view">
        <header><strong>{{ ui('molecularTopology') }}</strong></header>
        <GeometryDofPreview :geometry-id="geometry.id" :project-id="projectId" :label="geometry.canonical_isomeric_smiles ?? ui('geometryTopologyView')" :height="320" />
      </section>
    </section>
    <header class="geometry-detail-identity"><strong class="geometry-detail-smiles">{{ geometry.canonical_isomeric_smiles ?? ui('smilesUnavailable') }}</strong><code :title="geometry.id">{{ geometry.id }}</code></header>
    <dl class="energy-facts">
      <div><dt>{{ ui('totalCharge') }}</dt><dd>{{ geometry.charge }}</dd></div>
      <div><dt>{{ ui('spinMultiplicity') }}</dt><dd>{{ geometry.multiplicity }}</dd></div>
      <div><dt>{{ ui('totalSpinS') }}</dt><dd>{{ formatSpin(totalSpin) }}</dd></div>
      <div><dt>{{ ui('geometryRole') }}</dt><dd><span class="geometry-transition-state-status" :class="{ 'is-not-transition-state': !geometry.is_transition_state }">{{ geometry.is_transition_state ? ui('transitionState') : ui('notMarkedAsATransitionState') }}</span></dd></div>
      <div><dt>{{ ui('imaginaryFrequency') }}</dt><dd><span class="geometry-frequency-status" :class="`is-${geometry.imaginary_frequency_status}`">{{ imaginaryFrequencyLabel }}</span></dd></div>
      <div><dt>{{ ui('electronicEnergy') }}</dt><dd>{{ formatEnergy(geometry.energy_view.electronic_energy_hartree) }}</dd></div>
      <div><dt>{{ ui('enthalpyH') }}</dt><dd>{{ formatEnergy(geometry.energy_view.enthalpy_hartree) }}</dd></div>
      <div><dt>Gibbs G</dt><dd>{{ formatEnergy(geometry.energy_view.gibbs_free_energy_hartree) }}</dd></div>
      <div><dt>{{ ui('entropyS') }}</dt><dd>{{ formatNumber(geometry.energy_view.entropy_cal_mol_k, 3) }} cal/mol/K</dd></div>
      <div><dt>{{ ui('temperaturePressure') }}</dt><dd>{{ geometry.energy_view.temperature_kelvin ?? "—" }} K · {{ geometry.energy_view.pressure_atm ?? "—" }} atm</dd></div>
    </dl>
    <p class="source-note">{{ ui('electronicEnergySourceFrame') }} <code>{{ energySourceLabel(geometry.energy_view.electronic_energy_source_frame_id) }}</code>{{ ui('thermochemistrySourceFrame') }} <code>{{ energySourceLabel(geometry.energy_view.thermochemistry_source_frame_id) }}</code>{{ ui('fullStop') }}</p>
    <section class="geometry-coordinates-section">
      <header><div><span class="eyebrow">{{ ui('canonicalGeometry') }}</span><h3>{{ ui('atomicCoordinates') }}</h3></div><span>{{ geometry.coordinates.length }} atoms · Å</span></header>
      <div class="geometry-coordinate-table-wrap">
        <div class="geometry-coordinate-table" role="table" :aria-label="ui('coordinateUnitsAngstrom')">
          <div class="geometry-coordinate-row is-header" role="row"><span role="columnheader">#</span><span role="columnheader">{{ ui('element') }}</span><span role="columnheader">X / Å</span><span role="columnheader">Y / Å</span><span role="columnheader">Z / Å</span></div>
          <div v-for="coordinate in geometry.coordinates" :key="coordinate.atom_index" class="geometry-coordinate-row" role="row"><code role="cell">{{ coordinate.atom_index + 1 }}</code><strong role="cell">{{ coordinate.element }}</strong><code role="cell">{{ formatNumber(coordinate.x_angstrom, 8) }}</code><code role="cell">{{ formatNumber(coordinate.y_angstrom, 8) }}</code><code role="cell">{{ formatNumber(coordinate.z_angstrom, 8) }}</code></div>
        </div>
      </div>
    </section>
    <section class="geometry-frame-section">
      <header><div><span class="eyebrow">CalculationFrame</span><h3>{{ ui('sourceFrames') }}</h3></div><span>{{ ui('frames', geometry.frames.length) }}</span></header>
      <div class="frame-list">
        <div v-for="item in geometry.frames" :key="item.id" class="frame-list-item">
          <button class="frame-list-row" type="button" @click="emit('openFrame', item.id)">
            <span class="frame-list-index">{{ String(item.file_frame_index + 1).padStart(2, "0") }}</span>
            <span class="frame-list-main"><strong>{{ item.original_filename }}</strong><small>{{ ui('frameRoleNumber', item.file_frame_index + 1, item.frame_role) }}</small></span>
            <span class="frame-list-energy">{{ formatEnergy(item.selected_energy_hartree) }}</span>
            <span class="frame-list-runtime" :title="ui('frameRuntime', formatDurationSeconds(item.running_time_seconds))">{{ formatDurationSeconds(item.running_time_seconds) }}</span>
            <ChevronRight :size="15" aria-hidden="true" />
          </button>
          <RouterLink class="frame-list-direct-link" :to="{ name: 'calculation-detail', params: { frameId: item.id }, query: withoutCatalogFilters(route.query) }" :title="ui('openOnASeparatePage')" :aria-label="ui('openFrameById', item.id)"><ArrowUpRight :size="15" aria-hidden="true" /></RouterLink>
        </div>
      </div>
    </section>
  </div>
</template>
