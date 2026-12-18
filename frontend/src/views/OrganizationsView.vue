<script setup lang="ts">
import { ui, useMessage } from "@/i18n";
import { ArrowRight, Building2, FolderKanban, Plus, X } from "@lucide/vue";
import { computed, ref } from "vue";
import { RouterLink } from "vue-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/vue-query";

import { ApiError, api } from "@/api";
import type { OrganizationAccessView, ProjectView } from "@/types";

import { useProjectContext } from "@/composables/useProjectContext";

const {organizationId} = useProjectContext();
const queryClient = useQueryClient();
const showCreate = ref(false);
const formError = useMessage(null);
const createForm = ref({ slug: "", name: "" });

const organizationQuery = useQuery({
  queryKey: ["organizations"],
  queryFn: ({ signal }) => api.organizations(signal),
  staleTime: 30_000,
});
const projectQuery = useQuery({
  queryKey: ["projects", true],
  queryFn: ({ signal }) => api.projects(true, signal),
  staleTime: 15_000,
});
const organizations = computed(() => (organizationQuery.data.value ?? []).filter(o => !organizationId.value || o.id === organizationId.value));
const projects = computed(() => (projectQuery.data.value ?? []).filter(p => !organizationId.value || p.organization_id === organizationId.value));

type OrganizationCard = OrganizationAccessView & { projects: ProjectView[]; activeCount: number; archivedCount: number };
const organizationCards = computed<OrganizationCard[]>(() => {
  const cards = new Map<string, OrganizationCard>();
  for (const organization of organizations.value) {
    cards.set(organization.id, { ...organization, projects: [], activeCount: 0, archivedCount: 0 });
  }
  for (const project of projects.value) {
    const card = cards.get(project.organization_id);
    if (!card) continue;
    card.projects.push(project);
    if (project.status === "archived") card.archivedCount += 1;
    else card.activeCount += 1;
  }
  return [...cards.values()].sort((a, b) => a.name.localeCompare(b.name));
});

function invalidate(): Promise<void> {
  return Promise.all([
    queryClient.invalidateQueries({ queryKey: ["organizations"] }),
    queryClient.invalidateQueries({ queryKey: ["projects"] }),
    queryClient.invalidateQueries({ queryKey: ["session"] }),
  ]).then(() => undefined);
}

const createMutation = useMutation({
  mutationFn: () => api.createOrganization(createForm.value),
  onSuccess: async () => {
    createForm.value = { slug: "", name: "" };
    showCreate.value = false;
    formError.value = null;
    await invalidate();
  },
  onError: (error) => {
    formError.value = () => error instanceof ApiError ? error.message : ui("couldNotCreateOrganization");
  },
});

function toggleCreate(): void {
  showCreate.value = !showCreate.value;
  formError.value = null;
}

function roleLabel(role: string | null): string {
  return role === "owner" ? ui("owner") : role === "admin" ? ui("administrator") : ui("member");
}

function projectRoleLabel(project: ProjectView): string {
  const role = project.role || project.organization_role;
  return role === "owner" ? ui("organizationOwner") : role === "admin" ? ui("organizationAdministrator") : role === "manager" ? ui("projectManager") : role === "contributor" ? ui("contributor") : ui("viewer");
}
</script>

<template>
  <main class="organizations-page" aria-labelledby="organizations-page-title">
    <header class="page-heading">
      <span class="eyebrow">{{ ui('organizationsSection') }}</span>
      <h1 id="organizations-page-title">{{ ui('organizations') }}</h1>
      <p>{{ ui('organizationsIntro') }}</p>
    </header>

    <section class="organization-create-callout" aria-labelledby="organization-create-title">
      <div>
        <span class="eyebrow">{{ ui('workspaceSetup') }}</span>
        <h2 id="organization-create-title">{{ ui('createAnOrganization') }}</h2>
        <p>{{ ui('newOrganizationHint') }}</p>
      </div>
      <button class="command-button" type="button" @click="toggleCreate"><X v-if="showCreate" :size="15" aria-hidden="true" /><Plus v-else :size="15" aria-hidden="true" />{{ showCreate ? ui('cancelCreation') : ui('newOrganization') }}</button>
    </section>

    <form v-if="showCreate" class="management-form organization-create-form" @submit.prevent="createMutation.mutate()">
      <div class="form-grid">
        <label>{{ ui('organizationId') }}<input v-model="createForm.slug" required pattern="[a-z0-9]+(?:-[a-z0-9]+)*" placeholder="research-group" /></label>
        <label>{{ ui('organizationName') }}<input v-model="createForm.name" required :placeholder="ui('researchGroupOrTeamName')" /></label>
        <button class="command-button" type="submit" :disabled="createMutation.isPending.value"><Plus :size="15" aria-hidden="true" />{{ createMutation.isPending.value ? ui('creating') : ui('createOrganization') }}</button>
      </div>
    </form>
    <p v-if="formError" class="error-text" role="alert">{{ formError }}</p>

    <section v-if="organizationQuery.isLoading.value || projectQuery.isLoading.value" class="state-page"><p>{{ ui('loadingOrganizations') }}</p></section>
    <section v-else-if="organizationQuery.error.value" class="state-page" role="alert"><h2>{{ ui('organizationsUnavailable') }}</h2><p>{{ ui('organizationAccessError') }}</p></section>
    <section v-else-if="projectQuery.error.value" class="state-page" role="alert"><h2>{{ ui('projectSummaryUnavailable') }}</h2><p>{{ ui('projectCountsError') }}</p></section>
    <section v-else-if="!organizationCards.length" class="state-page"><h2>{{ ui('noOrganizationsYet') }}</h2><p>{{ ui('noOrganizationsHint') }}</p><button class="command-button" type="button" @click="showCreate = true"><Plus :size="15" aria-hidden="true" />{{ ui('createFirstOrganization') }}</button></section>
    <section v-else class="organization-card-grid">
      <article v-for="organization in organizationCards" :key="organization.id" class="organization-card">
        <header class="organization-card-heading">
          <span class="organization-icon" aria-hidden="true"><Building2 :size="19" /></span>
          <div><h2>{{ organization.name }}</h2><code>{{ organization.slug }}</code></div>
          <span class="role-pill">{{ roleLabel(organization.role) }}</span>
        </header>
        <div class="organization-facts"><div><span>{{ ui('activeProjects') }}</span><strong>{{ organization.activeCount }}</strong></div><div><span>{{ ui('archived') }}</span><strong>{{ organization.archivedCount }}</strong></div><div><span>{{ ui('createProject') }}</span><strong>{{ organization.can_create_projects ? ui('allowed') : ui('noneLabel') }}</strong></div></div>
        <ul v-if="organization.projects.length" class="organization-project-list">
          <li v-for="project in organization.projects.slice(0, 4)" :key="project.id"><RouterLink :to="{ name: 'project', params: { projectId: project.id }, query: { project_id: project.id } }"><span><strong>{{ project.name }}</strong><small>{{ project.status === "archived" ? ui('archived') : projectRoleLabel(project) }}</small></span><ArrowRight :size="15" aria-hidden="true" /></RouterLink></li>
        </ul>
        <p v-else class="muted-text">{{ ui('noProjectsInThisOrganizationYet') }}</p>
        <footer class="organization-card-actions"><RouterLink class="text-button" :to="{ name: 'projects', query: { organization_id: organization.id } }"><FolderKanban :size="14" aria-hidden="true" />{{ ui('viewProjects') }}<span v-if="organization.projects.length > 4">（{{ organization.projects.length }}）</span></RouterLink><RouterLink v-if="organization.can_create_projects" class="text-button" :to="{ name: 'projects', query: { organization_id: organization.id, create: 'true' } }"><Plus :size="14" aria-hidden="true" />{{ ui('newProject') }}</RouterLink></footer>
      </article>
    </section>
  </main>
</template>
