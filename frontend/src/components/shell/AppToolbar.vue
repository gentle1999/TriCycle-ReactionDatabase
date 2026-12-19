<script setup lang="ts">
import { Activity, Building2, Code2, ExternalLink, FolderKanban, LogIn, LogOut, RefreshCw, UserRound } from "@lucide/vue";
import { useQuery, useQueryClient } from "@tanstack/vue-query";
import { computed, onBeforeUnmount, onMounted, shallowRef } from "vue";
import { useI18n } from "vue-i18n";
import { RouterLink, type LocationQueryRaw, useRoute } from "vue-router";

import { api, apiUrl } from "@/api";
import { invalidateCatalogs } from "@/catalogCache";
import { useProjectContext } from "@/composables/useProjectContext";
import { useSession } from "@/composables/useSession";
import { refreshLocale, selectedLocale, supportedLocales } from "@/i18n";

defineProps<{ navigationQuery: LocationQueryRaw }>();

const { t } = useI18n();
const route = useRoute();
const queryClient = useQueryClient();
const { user, refresh } = useSession();
const { projects, currentProjectId, catalogProjectId, catalogScope, browseScope, selectProject } = useProjectContext();
const apiDocsUrl = apiUrl("/docs");
const refreshing = shallowRef(false);
const loggingOut = shallowRef(false);
const { data: health, isError: healthError, refetch: refreshHealth } = useQuery({
  queryKey: ["health"],
  queryFn: ({ signal }) => api.health(signal),
  retry: false,
});

const projectGroups = computed(() => {
  const groups = new Map<string, { organizationId: string; organizationName: string; projects: typeof projects.value }>();
  for (const project of projects.value) {
    const group = groups.get(project.organization_id) ?? { organizationId: project.organization_id, organizationName: project.organization_name, projects: [] };
    group.projects.push(project);
    groups.set(project.organization_id, group);
  }
  return [...groups.values()].sort((a, b) => a.organizationName.localeCompare(b.organizationName));
});

async function refreshApplication(): Promise<void> {
  refreshing.value = true;
  try {
    await Promise.all([refreshHealth(), refresh(), queryClient.invalidateQueries({ queryKey: ["workspace"] })]);
    const projectId = catalogProjectId.value;
    const owners = catalogScope.value?.projectIds ?? (projectId ? [projectId] : []);
    await Promise.all([
      invalidateCatalogs(queryClient, owners),
      queryClient.invalidateQueries({ queryKey: ["catalog", "artifact-frames"], type: "active" }),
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

onMounted(() => window.addEventListener("languagechange", refreshLocale));
onBeforeUnmount(() => window.removeEventListener("languagechange", refreshLocale));
</script>

<template>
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
        :value="browseScope ?? currentProjectId ?? ''"
        :aria-label="t('app.navigation.currentProject')"
        @change="selectProject(($event.target as HTMLSelectElement).value)"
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
</template>
