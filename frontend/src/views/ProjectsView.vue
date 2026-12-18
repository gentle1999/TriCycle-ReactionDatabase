<script setup lang="ts">
import { ui, currentLocale, useMessage } from "@/i18n";
import { ArchiveRestore, Building2, FolderPlus, Search, X } from "@lucide/vue";
import { computed, ref } from "vue";
import { RouterLink, useRoute } from "vue-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/vue-query";

import { ApiError, api } from "@/api";
import type { OrganizationAccessView, ProjectView } from "@/types";

import { useProjectContext } from "@/composables/useProjectContext";

const {organizationId} = useProjectContext();
const queryClient = useQueryClient();
const route = useRoute();
const includeArchived = ref(false);
const searchQuery = ref("");
const selectedOrganizationId = ref(typeof route.query.organization_id === "string" ? route.query.organization_id : "all");
const showCreate = ref(route.query.create === "true");
const formError = useMessage(null);
const createForm = ref({ organization_id: selectedOrganizationId.value === "all" ? "" : selectedOrganizationId.value, slug: "", name: "", is_public: false });
const editingId = ref<string | null>(null);
const editForm = ref({ slug: "", name: "", is_public: false });

const query = useQuery({
  queryKey: computed(() => ["projects", includeArchived.value]),
  queryFn: ({ signal }) => api.projects(includeArchived.value, signal),
  staleTime: 15_000,
});
const organizationQuery = useQuery({
  queryKey: ["organizations"],
  queryFn: ({ signal }) => api.organizations(signal),
  staleTime: 30_000,
});
const projects = computed(() => (query.data.value ?? []).filter(p => !organizationId.value || p.organization_id === organizationId.value));
const allOrganizations = computed(() => (organizationQuery.data.value ?? []).filter(o => !organizationId.value || o.id === organizationId.value));
const organizations = computed(() => allOrganizations.value.filter((organization) => organization.can_create_projects));
const canCreate = computed(() => organizations.value.length > 0);
const normalizedSearch = computed(() => searchQuery.value.trim().toLocaleLowerCase());
const filteredProjects = computed(() => projects.value.filter((project) => {
  if (selectedOrganizationId.value !== "all" && project.organization_id !== selectedOrganizationId.value) return false;
  if (!normalizedSearch.value) return true;
  return [project.name, project.slug, project.organization_name]
    .some((value) => value.toLocaleLowerCase().includes(normalizedSearch.value));
}));
type OrganizationGroup = OrganizationAccessView & { projects: ProjectView[]; activeCount: number; archivedCount: number };
const organizationGroups = computed<OrganizationGroup[]>(() => {
  const groups = new Map<string, OrganizationGroup>();
  for (const organization of allOrganizations.value) {
    groups.set(organization.id, { ...organization, projects: [], activeCount: 0, archivedCount: 0 });
  }
  for (const project of filteredProjects.value) {
    const group = groups.get(project.organization_id) ?? {
      id: project.organization_id,
      slug: project.organization_slug,
      name: project.organization_name,
      status: "active",
      role: project.organization_role,
      can_create_projects: false,
      projects: [],
      activeCount: 0,
      archivedCount: 0,
    };
    group.projects.push(project);
    if (project.status === "archived") group.archivedCount += 1;
    else group.activeCount += 1;
    groups.set(project.organization_id, group);
  }
  return [...groups.values()]
    .filter((group) => selectedOrganizationId.value === "all" || group.id === selectedOrganizationId.value)
    .sort((a, b) => a.name.localeCompare(b.name));
});
const activeProjectCount = computed(() => projects.value.filter((project) => project.status !== "archived").length);
const archivedProjectCount = computed(() => projects.value.filter((project) => project.status === "archived").length);
const hasFilters = computed(() => Boolean(normalizedSearch.value) || selectedOrganizationId.value !== "all" || includeArchived.value);
const accessStatus = computed<401 | 403 | null>(() => {
  if (route.query.forbidden) return 403;
  const errors = [query.error.value, organizationQuery.error.value];
  const error = errors.find((item): item is ApiError => item instanceof ApiError);
  return error?.status === 401 ? 401 : error?.status === 403 ? 403 : null;
});

function invalidate(): Promise<void> {
  return Promise.all([
    queryClient.invalidateQueries({ queryKey: ["projects"] }),
    queryClient.invalidateQueries({ queryKey: ["organizations"] }),
    queryClient.invalidateQueries({ queryKey: ["session"] }),
  ]).then(() => undefined);
}

const createMutation = useMutation({
  mutationFn: () => api.createProject(createForm.value),
  onSuccess: async () => {
    showCreate.value = false;
    createForm.value = { organization_id: "", slug: "", name: "", is_public: false };
    formError.value = null;
    await invalidate();
  },
  onError: (error) => { formError.value = () => error instanceof ApiError ? error.message : ui("couldNotCreateProject"); },
});

const updateMutation = useMutation({
  mutationFn: ({ id, body }: { id: string; body: { slug?: string; name?: string; status?: string; is_public?: boolean } }) => api.updateProject(id, body),
  onSuccess: async () => { editingId.value = null; formError.value = null; await invalidate(); },
  onError: (error) => { formError.value = () => error instanceof ApiError ? error.message : ui("couldNotUpdateProject"); },
});

function beginEdit(project: ProjectView): void {
  editingId.value = project.id;
  editForm.value = { slug: project.slug, name: project.name, is_public: project.is_public };
  formError.value = null;
}

function canManage(project: ProjectView): boolean {
  return project.permissions.includes("project:manage");
}

async function archive(project: ProjectView): Promise<void> {
  if (!window.confirm(ui("archiveProjectPrompt", project.name))) return;
  await updateMutation.mutateAsync({ id: project.id, body: { status: "archived" } });
}

async function restore(project: ProjectView): Promise<void> {
  await updateMutation.mutateAsync({ id: project.id, body: { status: "active" } });
}

function submitCreate(): void {
  if (!createForm.value.organization_id && organizations.value[0]) createForm.value.organization_id = organizations.value[0].id;
  createMutation.mutate();
}

function toggleProjectForm(): void {
  showCreate.value = !showCreate.value;
  if (showCreate.value) {
    if (!createForm.value.organization_id && organizations.value[0]) {
      createForm.value.organization_id = organizations.value[0].id;
    }
  }
  formError.value = null;
}

function submitEdit(id: string): void {
  updateMutation.mutate({ id, body: { ...editForm.value } });
}

function clearFilters(): void {
  searchQuery.value = "";
  selectedOrganizationId.value = "all";
  includeArchived.value = false;
}

function projectRoleLabel(project: ProjectView): string {
  const role = project.role || project.organization_role;
  return role === "owner" ? ui("organizationOwner") : role === "admin" ? ui("organizationAdministrator") : role === "manager" ? ui("projectManager") : role === "contributor" ? ui("contributor") : ui("viewer");
}
</script>

<template>
  <main class="projects-page" aria-labelledby="projects-page-title">
    <header class="page-heading">
      <span class="eyebrow">{{ ui('projectsSection') }}</span>
      <h1 id="projects-page-title">{{ ui('projects') }}</h1>
      <p>{{ ui('projectsIntro') }}</p>
    </header>

    <section v-if="accessStatus" class="state-page access-state" role="alert">
      <span class="eyebrow">HTTP {{ accessStatus }}</span>
      <h2>{{ accessStatus === 401 ? ui('sessionExpired') : ui('noProjectAccess') }}</h2>
      <p>{{ accessStatus === 401 ? ui('signInAgainToManageProjects') : ui('projectAccessDenied') }}</p>
      <RouterLink v-if="accessStatus === 401" class="command-button" :to="{ name: 'login', query: { redirect: route.fullPath } }">{{ ui('signInAgain') }}</RouterLink>
      <RouterLink v-else class="command-button" :to="{ name: 'projects' }">{{ ui('backToProjectsLabel') }}</RouterLink>
    </section>

    <section v-if="!accessStatus" class="management-toolbar" :aria-label="ui('projectActions')">
      <div class="management-toolbar-main">
        <label class="management-search">
          <Search :size="15" aria-hidden="true" />
          <span class="sr-only">{{ ui('filterProjects') }}</span>
          <input v-model="searchQuery" type="search" :placeholder="ui('searchProjectsIdsOrOrganizations')" />
        </label>
        <label class="management-filter">
          <Building2 :size="15" aria-hidden="true" />
          <span class="sr-only">{{ ui('filterByOrganization') }}</span>
          <select v-model="selectedOrganizationId" :aria-label="ui('filterByOrganization')">
            <option value="all">{{ ui('allOrganizations') }}</option>
            <option v-for="organization in allOrganizations" :key="organization.id" :value="organization.id">{{ organization.name }}</option>
          </select>
        </label>
      </div>
      <div class="management-toolbar-actions">
        <label class="toggle-field"><input v-model="includeArchived" type="checkbox" /> {{ ui('showArchived') }}</label>
        <button v-if="canCreate" class="command-button" type="button" @click="toggleProjectForm"><FolderPlus :size="15" aria-hidden="true" />{{ showCreate ? ui('cancelProjectCreation') : ui('newProject') }}</button>
        <span v-else-if="organizationQuery.isLoading.value" class="muted-text">{{ ui('loadingOrganizations') }}</span>
        <span v-else-if="allOrganizations.length" class="muted-text">{{ ui('projectCreationPermission') }}</span>
      </div>
    </section>

    <section v-if="!accessStatus" class="management-summary" :aria-label="ui('projectSummary')">
      <div><span>{{ ui('organizations') }}</span><strong>{{ allOrganizations.length }}</strong></div>
      <div><span>{{ ui('activeProjects') }}</span><strong>{{ activeProjectCount }}</strong></div>
      <div><span>{{ ui('archived') }}</span><strong>{{ archivedProjectCount }}</strong></div>
      <p v-if="hasFilters">{{ ui('showingProjects', filteredProjects.length) }}<span v-if="searchQuery">{{ ui('matching', searchQuery) }}</span></p>
      <button v-if="hasFilters" class="text-button" type="button" @click="clearFilters"><X :size="14" aria-hidden="true" />{{ ui('clearFilters') }}</button>
    </section>

    <form v-if="!accessStatus && showCreate" class="management-form" @submit.prevent="submitCreate">
      <h2>{{ ui('newProject') }}</h2>
      <div class="form-grid">
        <label>{{ ui('organizations') }}<select v-model="createForm.organization_id" required><option value="" disabled>{{ ui('selectOrganization') }}</option><option v-for="organization in organizations" :key="organization.id" :value="organization.id">{{ organization.name }}</option></select></label>
        <label>{{ ui('projectIdentifier') }}<input v-model="createForm.slug" required pattern="[a-z0-9]+(?:-[a-z0-9]+)*" placeholder="project-name" /></label>
        <label>{{ ui('projectName') }}<input v-model="createForm.name" required :placeholder="ui('projectName')" /></label>
      </div>
      <label class="toggle-field"><input v-model="createForm.is_public" type="checkbox" /> {{ ui('publicProject') }}</label>
      <small>{{ ui('publicProjectHelp') }}</small>
      <button class="command-button" type="submit" :disabled="createMutation.isPending.value">{{ ui('create') }}</button>
    </form>

    <p v-if="!accessStatus && formError" class="error-text" role="alert">{{ formError }}</p>
    <section v-if="query.isLoading.value" class="state-page"><p>{{ ui('loadingProjects') }}</p></section>
    <section v-else-if="query.error.value" class="state-page" role="alert"><h2>{{ ui('projectListUnavailable') }}</h2><p>{{ query.error.value }}</p></section>
    <section v-else-if="!projects.length" class="state-page"><h2>{{ allOrganizations.length ? ui('noAccessibleProjects') : ui('noOrganizationsYet') }}</h2><p>{{ allOrganizations.length ? ui('projectInvitationHint') : ui('firstProjectHint') }}</p></section>
    <section v-else-if="!filteredProjects.length" class="state-page filtered-empty">
      <h2>{{ ui('noMatchingProjects') }}</h2>
      <p>{{ ui('noMatchingProjectsHint') }}</p>
      <button class="command-button" type="button" @click="clearFilters">{{ ui('clearFilters') }}</button>
    </section>
    <section v-else class="organization-groups">
      <section v-for="organization in organizationGroups" :key="organization.id" class="organization-group">
        <header class="organization-heading">
          <div>
            <span class="eyebrow">{{ ui('organizationSection') }}</span>
            <h2>{{ organization.name }}</h2>
            <code>{{ organization.slug }}</code>
          </div>
          <div class="organization-counts"><span>{{ ui('activeProjectsLabel', organization.activeCount) }}</span><span v-if="organization.archivedCount">{{ ui('archivedLabel', organization.archivedCount) }}</span></div>
        </header>
        <div class="project-grid">
          <article v-for="project in organization.projects" :key="project.id" class="project-card" :class="{ 'is-archived': project.status === 'archived' }">
            <template v-if="editingId === project.id">
              <label>{{ ui('identifier') }}<input v-model="editForm.slug" required /></label>
              <label>{{ ui('name') }}<input v-model="editForm.name" required /></label>
              <label class="toggle-field"><input v-model="editForm.is_public" type="checkbox" /> {{ ui('publicProject') }}</label>
              <small>{{ ui('visitorAccess') }}</small>
              <div class="inline-actions"><button class="command-button" type="button" :disabled="updateMutation.isPending.value" @click="submitEdit(project.id)">{{ ui('save') }}</button><button class="text-button" type="button" @click="editingId = null">{{ ui('cancel') }}</button></div>
            </template>
            <template v-else>
              <RouterLink :to="{ name: 'project', params: { projectId: project.id }, query: { project_id: project.id } }"><strong>{{ project.name }}</strong><span>{{ project.slug }}</span></RouterLink>
              <div class="project-card-meta"><span :class="project.is_public ? 'status-pill' : 'status-pill muted'">{{ project.is_public ? ui('public') : ui('private') }}</span><span class="role-pill">{{ projectRoleLabel(project) }}</span><span :class="project.status === 'archived' ? 'status-pill archived' : 'status-pill'">{{ project.status === "archived" ? ui('archived') : ui('activeLabel') }}</span></div>
              <small>{{ ui('createdLabel', project.created_at ? new Date(project.created_at).toLocaleDateString(currentLocale()) : "—") }}</small>
              <div v-if="canManage(project)" class="inline-actions"><button class="text-button" type="button" @click="beginEdit(project)">{{ ui('edit') }}</button><button v-if="project.status !== 'archived'" class="text-button danger" type="button" @click="archive(project)">{{ ui('archive') }}</button><button v-else class="text-button" type="button" :disabled="updateMutation.isPending.value" @click="restore(project)"><ArchiveRestore :size="14" aria-hidden="true" />{{ ui('restore') }}</button><RouterLink class="text-button" :to="{ name: 'project-members', params: { projectId: project.id }, query: { project_id: project.id } }">{{ ui('member') }}</RouterLink></div>
            </template>
          </article>
        </div>
      </section>
    </section>
  </main>
</template>
