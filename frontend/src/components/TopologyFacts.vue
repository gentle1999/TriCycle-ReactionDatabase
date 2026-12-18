<script setup lang="ts">
import { formatNumber } from "@/format";
import { ui } from "@/i18n";
import type { TopologyCatalogItem } from "@/types";

defineProps<{ topology: TopologyCatalogItem; detailed?: boolean }>();
</script>

<template>
  <dl class="topology-facts-grid">
    <template v-if="!detailed">
      <div class="topology-count"><dt>{{ ui("topologyGeometryCount") }}</dt><dd>{{ topology.geometry_count }}</dd></div>
      <div class="topology-count" :title="ui('topologyCountsHelp')" :class="{ 'has-thermo': topology.conformer_count > 0 }">
        <dt>{{ ui("topologyConformerCount") }}</dt><dd>{{ topology.conformer_count }}</dd>
      </div>
    </template>
    <div><dt>{{ ui("molecularWeight") }}</dt><dd>{{ formatNumber(topology.molecular_weight, detailed ? 4 : 2) }}</dd></div>
    <div><dt>{{ ui("heavyAtomCount") }}</dt><dd>{{ topology.heavy_atom_count }}</dd></div>
    <div><dt>{{ ui("totalCharge") }}</dt><dd>{{ topology.formal_charge }}</dd></div>
    <div :title="ui('totalFormalRadicalsHint')">
      <dt>{{ ui("totalFormalRadicals") }}</dt><dd>{{ topology.radical_electron_count }}</dd>
    </div>
    <slot />
  </dl>
</template>
