<script setup lang="ts">
import { ui } from "@/i18n";
import { ArrowLeft, CircleHelp, ExternalLink } from "@lucide/vue";
import { RouterLink } from "vue-router";
</script>

<template>
  <main class="query-help-page" aria-labelledby="geometry-query-help-title">
    <header class="query-help-header">
      <div>
        <RouterLink class="entity-back-link" :to="{ name: 'geometries' }"><ArrowLeft :size="15" aria-hidden="true" />{{ ui('backToGeometries') }}</RouterLink>
        <span class="eyebrow">{{ ui('geometryReference') }}</span>
        <h1 id="geometry-query-help-title">{{ ui('geometrySearchHelp') }}</h1>
        <p>{{ ui('geometrySearchIntro') }}</p>
        <p>{{ ui('shareQuery') }} <code>#filter=</code> {{ ui('shareQueryPrivacy') }}</p>
      </div>
      <div class="query-help-mark" aria-hidden="true"><CircleHelp :size="25" /></div>
    </header>
    <section class="query-help-section">
      <header><span class="eyebrow">{{ ui('quickIntro') }}</span><h2>{{ ui('topologySmiles') }}</h2></header>
        <p>{{ ui('geometrySmilesExample') }} <code>CCO</code>{{ ui('smilesValidationHelp') }}</p>
      <div class="query-help-example"><code>c1ccccc1</code><span>{{ ui('benzeneTopologySmiles') }}</span></div>
    </section>
    <section class="query-help-section">
      <header><span class="eyebrow">{{ ui('structureIntro') }}</span><h2>{{ ui('structureFilters') }}</h2></header>
      <div class="query-help-table-wrap"><table class="query-help-table"><thead><tr><th>{{ ui('field') }}</th><th>{{ ui('input') }}</th><th>{{ ui('matchingRuleLabel') }}</th></tr></thead><tbody>
            <tr><th><code>topology_smiles</code></th><td>{{ ui('chemdoodleDrawingOrSmiles') }}</td><td>{{ ui('topologyMatchHelp') }}</td></tr>
        <tr><th><code>topology_smarts</code></th><td>{{ ui('smartsText') }}</td><td>{{ ui('rdkitSmartsSubstructureMatch') }}</td></tr>
        <tr><th><code>topology_mol_block</code></th><td>{{ ui('molBlockText') }}</td><td>{{ ui('molBlockMatchHelp') }}</td></tr>
      </tbody></table></div>
    </section>
    <section class="query-help-section">
      <header><span class="eyebrow">{{ ui('metadataIntro') }}</span><h2>{{ ui('metadataAndLogic') }}</h2></header>
      <p>{{ ui('geometryAdvancedFilters') }}</p>
      <p>{{ ui('tsFilterHelp') }}</p>
      <a class="query-help-doc-link" href="https://www.rdkit.org/docs/RDKit_Book.html#smarts-support" target="_blank" rel="noreferrer">{{ ui('rdkitSmartsReference') }} <ExternalLink :size="14" aria-hidden="true" /></a>
    </section>
  </main>
</template>
