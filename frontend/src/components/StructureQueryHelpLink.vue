<script setup lang="ts">
import { computed } from "vue";
import { CircleHelp } from "@lucide/vue";
import { RouterLink, useRoute } from "vue-router";

import { ui } from "@/i18n";
import { topologyCatalogQuery } from "@/topologyQuery";

const props = defineProps<{ catalog: "geometry" | "topology"; advanced?: boolean }>();
const route = useRoute();
const destination = computed(() => props.catalog === "topology"
  ? { name: "topology-query-help", query: topologyCatalogQuery(route.query), hash: route.hash }
  : { name: "geometry-query-help" });
const label = computed(() => props.catalog === "topology"
  ? ui(props.advanced ? "viewTopologySearchHelp" : "topologySearchHelp")
  : ui(props.advanced ? "viewGeometrySearchHelp" : "geometrySearchHelp"));
</script>

<template>
  <RouterLink class="icon-button" :to="destination" :title="label" :aria-label="label">
    <CircleHelp :size="advanced ? 17 : 16" aria-hidden="true" />
  </RouterLink>
</template>
