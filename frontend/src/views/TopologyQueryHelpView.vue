<script setup lang="ts">
import { ArrowLeft, CircleHelp } from "@lucide/vue";
import { RouterLink, useRoute } from "vue-router";

import { ui } from "@/i18n";
import { topologyCatalogQuery } from "@/topologyQuery";

const route = useRoute();
</script>

<template>
  <main class="query-help-page" aria-labelledby="topology-query-help-title">
    <header class="query-help-header">
      <div>
        <RouterLink class="entity-back-link" :to="{ name: 'topologies', query: topologyCatalogQuery(route.query), hash: route.hash }">
          <ArrowLeft :size="15" aria-hidden="true" />{{ ui("backToTopologies") }}
        </RouterLink>
        <span class="eyebrow">MolecularTopology</span>
        <h1 id="topology-query-help-title">{{ ui("topologySearchHelp") }}</h1>
        <p>{{ ui("topologyQueryIntro") }}</p>
      </div>
      <div class="query-help-mark" aria-hidden="true"><CircleHelp :size="25" /></div>
    </header>
    <section class="query-help-section">
      <header><span class="eyebrow">{{ ui("quickIntro") }}</span><h2>{{ ui("quickSmilesSearch") }}</h2></header>
      <p>{{ ui("topologySimilarityHelp") }}</p>
      <div class="query-help-example"><code>CCO</code><span>{{ ui("topologyEthanolExample") }}</span></div>
      <p>{{ ui("topologyOptionsHelp") }}</p>
      <dl class="query-help-list">
        <div><dt>{{ ui("topologySimilarity") }}</dt><dd>{{ ui("topologyMetricHelp") }}</dd></div>
        <div><dt>{{ ui("exactSmiles") }}</dt><dd>{{ ui("topologyExactHelp") }}</dd></div>
        <div><dt>{{ ui("topologySubstructure") }}</dt><dd><code>[#6]=O</code> {{ ui("topologySmartsHelp") }}</dd></div>
        <div><dt>{{ ui("topologyTextSearch") }}</dt><dd>{{ ui("topologyTextHelp") }}</dd></div>
      </dl>
    </section>
    <section class="query-help-section">
      <header><span class="eyebrow">{{ ui("advancedIntro") }}</span><h2>{{ ui("advancedSearch") }}</h2></header>
      <p>{{ ui("topologyAdvancedHelp") }}</p>
      <p>{{ ui("topologyLogicHelp") }}</p>
      <div class="query-help-example"><code>C2H6O</code><span>{{ ui("topologyLogicExample") }}</span></div>
      <p>{{ ui("shareQuery") }} <code>#topo_filter=</code> {{ ui("shareQueryPrivacy") }}</p>
    </section>
    <section class="query-help-section">
      <header><span class="eyebrow">{{ ui("metadataIntro") }}</span><h2>{{ ui("topologyStatistics") }}</h2></header>
      <p>{{ ui("topologyCountsHelp") }}</p>
      <p>{{ ui("topologyCountFilterHelp") }}</p>
      <p>{{ ui("topologyCountSortHelp") }}</p>
      <p>{{ ui("totalFormalRadicals") }} · {{ ui("totalFormalRadicalsHint") }}</p>
    </section>
  </main>
</template>
