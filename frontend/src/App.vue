<script setup lang="ts">
import { Activity, Building2, Code2, Database, ExternalLink, FolderKanban, LogIn, LogOut, RefreshCw, UserRound } from "@lucide/vue";
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { RouterLink, RouterView, type LocationQueryRaw, useRoute, useRouter } from "vue-router";

import WorkspaceSources from "@/components/WorkspaceSources.vue";
import { api, apiUrl } from "@/api";
import { frontendAppName, frontendBrandName, frontendTagline } from "@/branding";
import { withoutCatalogFilters } from "@/catalogFilterUrl";
import { useProjectContext } from "@/composables/useProjectContext";
import { useSession } from "@/composables/useSession";
import { refreshLocale, selectedLocale, supportedLocales } from "@/i18n";
import { topologyCatalogQuery } from "@/topologyQuery";
import { queryClient } from "@/queryClient";
import { internalRedirect, withoutAccessState } from "@/routeAccessState";
import type { HealthStatus } from "@/types";
import { useI18n } from "vue-i18n";

type ViewName = "reactions" | "artifacts" | "topologies" | "geometry" | "statistics" | "exports";

const route = useRoute();
const router = useRouter();
const session = useSession();
const projectContext = useProjectContext();
const { t } = useI18n();
const user = session.user;
const projects = projectContext.projects;
const currentProjectId = projectContext.currentProjectId;
const projectGroups = computed(() => {
  const groups = new Map<string, { organizationId: string; organizationName: string; projects: typeof projects.value }>();
  for (const project of projects.value) {
    const group = groups.get(project.organization_id) ?? { organizationId: project.organization_id, organizationName: project.organization_name, projects: [] };
    group.projects.push(project);
    groups.set(project.organization_id, group);
  }
  return [...groups.values()].sort((a, b) => a.organizationName.localeCompare(b.organizationName));
});
const health = ref<HealthStatus | null>(null);
const healthError = ref(false);
const refreshing = ref(false);
const loggingOut = ref(false);
let recoveringAccessState = false;
const apiDocsUrl = apiUrl("/docs");
const navigationQuery = computed(() => {
  const query = withoutCatalogFilters(route.query);
  if (projectContext.browseScope.value) delete query.project_id;
  return query;
});

const activeView = computed<ViewName>(() => {
  if (route.name === "artifacts" || route.name === "artifact-detail" || route.name === "uploads") return "artifacts";
  if (route.name === "geometries" || route.name === "geometry-detail") return "geometry";
  if (route.name === "topologies" || route.name === "topology-detail" || route.name === "topology-query-help") return "topologies";
  if (route.name === "calculation-detail") return "geometry";
  if (route.name === "statistics") return "statistics";
  if (route.name === "exports") return "exports";
  return "reactions";
});

function keepsFilters(target: string): boolean {
  return (target === "reactions" && ["reactions", "reaction-detail", "mapped-reaction-detail"].includes(String(route.name)))
    || (target === "geometries" && ["geometries", "geometry-detail"].includes(String(route.name)))
    || (target === "topologies" && ["topologies", "topology-detail", "topology-query-help"].includes(String(route.name)))
    || (target === "statistics" && route.name === "statistics");
}

function queryForTarget(target: string): LocationQueryRaw {
  if (target === "topologies" && keepsFilters(target)) return topologyCatalogQuery(route.query);
  const query = keepsFilters(target) ? withoutAccessState(route.query) : { ...navigationQuery.value };
  const keepsCatalogPage = keepsFilters(target)
    || (target === "artifacts" && activeView.value === "artifacts");
  if (projectContext.browseScope.value) {
    delete query.project_id;
    if (query.catalog) delete query.page;
    delete query.catalog;
    delete query.search;
    delete query.batch;
  }
  if (!keepsCatalogPage) delete query.page;
  if (!keepsCatalogPage) {
    delete query.sort_by;
    delete query.sort_direction;
  }
  return query;
}

const reactionsNavigationQuery = computed(() => queryForTarget("reactions"));

const tabs = computed(() => [
  { id: "reactions" as const, label: t("app.navigation.reactions"), route: "reactions" },
  { id: "topologies" as const, label: t("app.navigation.topologies"), route: "topologies" },
  { id: "geometry" as const, label: t("app.navigation.geometry"), route: "geometries" },
  { id: "artifacts" as const, label: t("app.navigation.artifacts"), route: "artifacts" },
  { id: "statistics" as const, label: t("app.navigation.statistics"), route: "statistics" },
  ...(user.value && projects.value.some(p => p.permissions.includes("artifact:download"))
    ? [{ id: "exports" as const, label: t("app.navigation.exports"), route: "exports" }]
    : []),
]);

async function refreshHealth(): Promise<void> {
  try {
    health.value = await api.health();
    healthError.value = false;
  } catch {
    health.value = null;
    healthError.value = true;
  }
}

async function selectTab(view: ViewName): Promise<void> {
  const target = tabs.value.find((tab) => tab.id === view)?.route ?? "reactions";
  await router.push({ name: target, query: queryForTarget(target), hash: keepsFilters(target) ? route.hash : "" });
}

async function recoverRouteAfterSession(): Promise<void> {
  const unavailable = route.query.unavailable;
  const recoverable = route.name === "login" || Boolean(route.query.login) || (Boolean(unavailable) && unavailable !== "forbidden");
  if (!user.value || !recoverable || route.query.forbidden || recoveringAccessState) return;

  recoveringAccessState = true;
  try {
    const redirect = internalRedirect(route.query.redirect);
    const target = redirect ? router.resolve(redirect) : router.currentRoute.value;
    await router.replace({
      path: target.path,
      query: withoutAccessState(target.query),
      hash: target.hash,
    });
  } finally {
    recoveringAccessState = false;
  }
}

async function refreshApplication(): Promise<void> {
  refreshing.value = true;
  try {
    await Promise.all([refreshHealth(), session.refresh(), queryClient.invalidateQueries({queryKey: ["workspace"]})]);
    const projectId = projectContext.catalogScope.value ? null : currentProjectId.value;
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["catalog", "totals"] }),
      queryClient.invalidateQueries({ queryKey: ["catalog", "artifacts", { projectId }] }),
      queryClient.invalidateQueries({ queryKey: ["catalog", "artifact-frames"] }),
      queryClient.invalidateQueries({ queryKey: ["catalog", "reactions", { projectId }] }),
      queryClient.invalidateQueries({ queryKey: ["catalog", "topologies"] }),
      queryClient.invalidateQueries({ queryKey: ["geometries"] }),
      queryClient.invalidateQueries({ queryKey: ["thermodynamic-statistics", { projectId }] }),
    ]);
  } finally {
    refreshing.value = false;
  }
}

async function logout(): Promise<void> {
  loggingOut.value = true;
  try {
    await api.logout();
  } finally {
    window.location.assign(api.logoutUrl(route.fullPath));
  }
}

onMounted(() => {
  window.addEventListener("languagechange", refreshLocale);
  void refreshHealth();
});
onBeforeUnmount(() => window.removeEventListener("languagechange", refreshLocale));
watch(
  [user, () => route.name, () => route.query.login, () => route.query.unavailable, () => route.query.redirect],
  () => void recoverRouteAfterSession(),
  { immediate: true },
);
</script>

<template>
  <div class="app-shell">
    <header class="topbar">
      <RouterLink class="brand" :to="{ name: 'reactions', query: reactionsNavigationQuery, hash: keepsFilters('reactions') ? route.hash : '' }" :aria-label="`${frontendAppName}${t('app.navigation.reactions')}`">
        <span class="brand-mark" aria-hidden="true"><Database :size="21" /></span>
        <span>
          <strong>{{ frontendAppName }}</strong>
          <small>{{ frontendBrandName }} · {{ frontendTagline() }}</small>
        </span>
      </RouterLink>
      <div class="topbar-actions">
        <nav v-if="user" class="utility-nav" :aria-label="t('app.navigation.accountNav')">
          <RouterLink class="utility-link" :to="{ name: 'organizations', query: navigationQuery }" :title="t('app.navigation.organizations')">
            <Building2 :size="15" aria-hidden="true" /><span>{{ t("app.navigation.organizations") }}</span>
          </RouterLink>
          <RouterLink class="utility-link" :to="{ name: 'projects', query: navigationQuery }" :title="t('app.navigation.projects')">
            <FolderKanban :size="15" aria-hidden="true" /><span>{{ t("app.navigation.projects") }}</span>
          </RouterLink>
          <RouterLink class="utility-link" :to="{ name: 'nexusx', query: navigationQuery }" :title="t('app.navigation.nexusx')">
            <Code2 :size="15" aria-hidden="true" /><span>{{ t("app.navigation.nexusx") }}</span>
          </RouterLink>
          <RouterLink class="utility-link" :to="{ name: 'account', query: navigationQuery }" :title="t('app.navigation.account')">
            <UserRound :size="15" aria-hidden="true" /><span>{{ t("app.navigation.account") }}</span>
          </RouterLink>
        </nav>
        <label v-if="projects.length" class="project-selector">
          <span>{{ t("app.navigation.browseScope") }}</span>
          <select
            :value="projectContext.browseScope.value ?? currentProjectId ?? ''"
            :aria-label="t('app.navigation.currentProject')"
            @change="projectContext.selectProject(($event.target as HTMLSelectElement).value)"
          >
            <option value="all">{{ t(user ? "app.navigation.allProjects" : "app.navigation.publicProjects") }}</option>
            <optgroup v-for="group in projectGroups" :key="group.organizationId" :label="group.organizationName">
              <option :value="'org:' + group.organizationId">{{ t("app.navigation.wholeOrg") }}</option>
              <option v-for="project in group.projects" :key="project.project_id" :value="project.project_id">
                {{ project.project_name }}
              </option>
            </optgroup>
          </select>
        </label>
        <span class="current-user" :class="{ 'is-guest': !user }" :title="user?.primary_email || user?.identity.subject || t('app.navigation.anonymous')">
          <UserRound :size="14" aria-hidden="true" />
          <span>{{ user?.display_name || t("app.navigation.anonymous") }}</span>
        </span>
        <a v-if="!user" class="utility-link" :href="api.loginUrl(route.fullPath)" :title="t('app.navigation.login')">
          <LogIn :size="15" aria-hidden="true" /><span>{{ t("app.navigation.login") }}</span>
        </a>
        <button v-else class="icon-button" type="button" :title="t('app.navigation.logout')" :aria-label="t('app.navigation.logout')" :disabled="loggingOut" @click="logout">
          <LogOut :size="16" aria-hidden="true" />
        </button>
        <span class="health" :title="health ? `PostgreSQL ${health.postgresql_version}` : undefined" :class="{ 'is-ready': health, 'is-error': healthError }">
          <Activity :size="14" aria-hidden="true" />
          <span>{{ health ? `PostgreSQL ${health.postgresql_version}` : healthError ? t("app.navigation.databaseUnavailable") : t("app.navigation.connecting") }}</span>
        </span>
        <a class="api-link" :href="apiDocsUrl" target="_blank" rel="noreferrer">{{ t("app.navigation.apiDocs") }} <ExternalLink :size="13" aria-hidden="true" /></a>
        <label class="locale-selector">
          <span class="sr-only">{{ t("app.locale.label") }}</span>
          <select v-model="selectedLocale" :aria-label="t('app.locale.label')">
            <option value="auto">{{ t("app.locale.auto") }}</option>
            <option v-for="value in supportedLocales" :key="value" :value="value">
              {{ value === "zh-CN" ? t("app.locale.zhCN") : t("app.locale.enUS") }}
            </option>
          </select>
        </label>
        <button class="icon-button" :class="{ 'is-spinning': refreshing }" type="button" :title="t('app.navigation.refresh')" :aria-label="t('app.navigation.refresh')" :disabled="refreshing" @click="refreshApplication">
          <RefreshCw :size="18" aria-hidden="true" />
        </button>
      </div>
    </header>

    <nav class="view-tabs" :aria-label="t('app.navigation.dataViews')">
      <button
        v-for="tab in tabs"
        :key="tab.id"
        class="view-tab"
        :class="{ 'is-active': activeView === tab.id }"
        type="button"
        @click="selectTab(tab.id)"
      >
        <span>{{ tab.label }}</span>
      </button>
    </nav>

    <WorkspaceSources v-if="projectContext.browseScope.value && route.name === 'artifact-detail'" resource="artifacts" :id="String(route.params.artifactId)" />
    <WorkspaceSources v-if="projectContext.browseScope.value && route.name === 'calculation-detail'" resource="frames" :id="String(route.params.frameId)" />
    <RouterView :key="projectContext.catalogScope.value?.key ?? 'project'" />
  </div>
</template>
