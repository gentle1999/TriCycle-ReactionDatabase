<script setup lang="ts">
import { Database } from "@lucide/vue";
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { RouterLink, useRoute, useRouter, type LocationQueryRaw } from "vue-router";

import { frontendAppName, frontendBrandName, frontendTagline } from "@/branding";
import type { CatalogName } from "@/browseScope";
import { useProjectContext } from "@/composables/useProjectContext";
import { useSession } from "@/composables/useSession";
import { withoutAccessState } from "@/routeAccessState";
import AppToolbar from "./AppToolbar.vue";

const route = useRoute();
const router = useRouter();
const { t } = useI18n();
const { user, projects } = useSession();
const { browseScope } = useProjectContext();
const activeView = computed(() => route.meta.detail?.catalog ?? route.meta.catalog);
const navigationQuery = computed(() => ({
  scope: route.query.scope,
  project_id: browseScope.value ? undefined : route.query.project_id,
}));

function catalogLink(name: CatalogName) {
  // Filters, pagination and the optional compressed URL fragment belong to
  // their catalog. A different tab inherits only the browsing scope.
  if (name !== activeView.value || route.name === "uploads") return { name, query: navigationQuery.value };
  const query: LocationQueryRaw = withoutAccessState(route.query);
  delete query.batch;
  if (browseScope.value) {
    delete query.project_id;
    if (query.catalog) {
      delete query.page;
      delete query.search;
      delete query.catalog;
    }
  }
  let hash = route.hash;
  if (name === "topologies") {
    // A topology detail can contain its own nested geometry search.
    for (const key of Object.keys(query)) if (key.startsWith("geometry_")) delete query[key];
    if (!hash.startsWith("#topo_filter=")) hash = "";
  }
  return { name, query, hash };
}

const tabs = computed(() => [
  { name: "reactions" as const, label: t("app.navigation.reactions") },
  { name: "topologies" as const, label: t("app.navigation.topologies") },
  { name: "geometries" as const, label: t("app.navigation.geometry") },
  { name: "artifacts" as const, label: t("app.navigation.artifacts") },
  { name: "statistics" as const, label: t("app.navigation.statistics") },
  ...(user.value && projects.value.some(p => p.permissions.includes("artifact:download"))
    ? [{ name: "exports" as const, label: t("app.navigation.exports") }]
    : []),
]);
</script>

<template>
  <header class="topbar">
    <RouterLink class="brand" :to="catalogLink('reactions')" :aria-label="`${frontendAppName}${t('app.navigation.reactions')}`">
      <span class="brand-mark" aria-hidden="true"><Database :size="21" /></span>
      <span>
        <strong>{{ frontendAppName }}</strong>
        <small>{{ frontendBrandName }} · {{ frontendTagline() }}</small>
      </span>
    </RouterLink>
    <AppToolbar :navigation-query="navigationQuery" />
  </header>

  <nav class="view-tabs" :aria-label="t('app.navigation.dataViews')">
    <button
      v-for="tab in tabs"
      :key="tab.name"
      class="view-tab"
      :class="{ 'is-active': activeView === tab.name }"
      :aria-current="activeView === tab.name ? 'page' : undefined"
      type="button"
      @click="router.push(catalogLink(tab.name))"
    >
      <span>{{ tab.label }}</span>
    </button>
  </nav>
</template>
