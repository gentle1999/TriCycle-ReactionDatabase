import { ui } from "@/i18n";
import { computed, watch } from "vue";
import { useRoute, useRouter } from "vue-router";

import { useSession } from "./useSession";
import { withoutAccessState } from "@/routeAccessState";

import { BROWSE_SCOPE_STORAGE_KEY, crossProjectScope, scopeDetails, scopeOrganization } from "@/browseScope";

const PROJECT_STORAGE_KEY = "tricycle.activeProjectId";

export function useProjectContext() {
  const route = useRoute();
  const router = useRouter();
  const session = useSession();
  const projects = session.projects;
  const browseScope = computed(() => crossProjectScope(route.query.scope));
  const organizationId = computed(() => scopeOrganization(browseScope.value));
  const scopedProjects = computed(() => projects.value.filter(p =>
    !organizationId.value || p.organization_id === organizationId.value));
  const catalogScope = computed(() => browseScope.value ? {
    scope: browseScope.value,
    key: [browseScope.value, ...scopedProjects.value.map(p => p.project_id)].join("/"),
  } : null);
  const projectNames = computed(() => new Map(scopedProjects.value.map(p => [p.project_id, p.project_name])));
  const scopeLabel = computed(() => organizationId.value
    ? scopedProjects.value[0]?.organization_name ?? ui("organizations")
    : session.user.value ? ui("allReadableProjects") : ui("allPublicProjects"));
  const routeProjectId = computed(() => {
    const value = route.query.project_id;
    return typeof value === "string" && value.length > 0 ? value : null;
  });
  const storedProjectId = typeof window === "undefined" ? null : window.localStorage.getItem(PROJECT_STORAGE_KEY);
  const currentProjectId = computed(() => {
    // An explicit URL scope must reach the API unchanged so unauthorized IDs produce 403.
    if (routeProjectId.value) return routeProjectId.value;
    if (browseScope.value) return null;
    if (storedProjectId && projects.value.some((project) => project.project_id === storedProjectId)) {
      return storedProjectId;
    }
    return projects.value[0]?.project_id ?? null;
  });
  const currentProject = computed(() =>
    projects.value.find((project) => project.project_id === currentProjectId.value) ?? null,
  );

  async function selectProject(projectId: string): Promise<void> {
    const cross = crossProjectScope(projectId);
    if (cross && (!scopeOrganization(cross) || projects.value.some(p => p.organization_id === scopeOrganization(cross)))) {
      window.localStorage.setItem(BROWSE_SCOPE_STORAGE_KEY, cross);
      const query = withoutAccessState(route.query);
      for (const key of ["page", "batch", "offset", "preview_geometry"]) delete query[key];
      const next = routeProjectId.value;
      let name = route.name ?? "reactions";
      const detail = scopeDetails[String(name)];
      const keepOwner = detail && projects.value.some(p =>
        p.project_id === next && (!scopeOrganization(cross) || p.organization_id === scopeOrganization(cross)));
      if (detail && !keepOwner) name = detail.catalog;
      if (name === "project" || name === "project-members") name = "projects";
      await router.push({
        name, hash: route.hash, params: name === route.name ? route.params : {},
        query: { ...query, scope: cross, project_id: keepOwner ? next : undefined },
      });
      return;
    }
    if (!projects.value.some((project) => project.project_id === projectId)) return;
    window.localStorage.removeItem(BROWSE_SCOPE_STORAGE_KEY);
    window.localStorage.setItem(PROJECT_STORAGE_KEY, projectId);
    let name = route.name ?? "reactions";
    const changedOwner = routeProjectId.value !== projectId;
    const detail = scopeDetails[String(name)];
    if (changedOwner && detail) name = detail.catalog;
    await router.push({
      name,
      hash: route.hash,
      params: name === "project" || name === "project-members" ? { projectId } : (name === route.name ? route.params : {}),
      query: { ...withoutAccessState(route.query), scope: "project", project_id: projectId, batch: undefined, page: undefined, catalog: undefined, preview_geometry: undefined, search: undefined },
    });
  }

  watch(
    [projects, routeProjectId, () => route.name],
    ([available, requested]) => {
      if (!session.user.value || browseScope.value || !available.length || requested || !currentProjectId.value) return;
      void router.isReady().then(() => {
        const currentRoute = router.currentRoute.value;
        if (
          crossProjectScope(currentRoute.query.scope) || currentRoute.query.project_id
          || currentRoute.query.forbidden
          || currentRoute.query.login
          || currentRoute.query.unavailable
          || typeof currentRoute.name !== "string"
        ) return;
        void router.replace({
          name: currentRoute.name,
          hash: currentRoute.hash,
          params: currentRoute.params,
          query: { ...currentRoute.query, project_id: currentProjectId.value },
        });
      });
    },
    { immediate: true },
  );

  return {
    projects, scopedProjects, projectNames, catalogScope, browseScope, scopeLabel, organizationId,
    currentProjectId,
    currentProject,
    selectProject,
    can: (permission: string) => session.can(currentProjectId.value, permission),
  };
}
