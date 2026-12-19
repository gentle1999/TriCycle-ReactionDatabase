import { ui } from "@/i18n";
import { computed, inject, provide, watch, type InjectionKey } from "vue";
import { useRoute, useRouter } from "vue-router";

import type { Session } from "./useSession";
import { withoutAccessState } from "@/routeAccessState";

import { crossProjectScope, preferredProjectId, rememberBrowseTarget, scopeOrganization } from "@/browseScope";

function createProjectContext(session: Session) {
  const route = useRoute();
  const router = useRouter();
  const projects = session.projects;
  const browseScope = computed(() => crossProjectScope(route.query.scope));
  const organizationId = computed(() => scopeOrganization(browseScope.value));
  const scopedProjects = computed(() => projects.value.filter(p =>
    !organizationId.value || p.organization_id === organizationId.value));
  const catalogScope = computed(() => {
    const scope = browseScope.value;
    if (!scope) return null;
    const projectIds = scopedProjects.value.map(p => p.project_id).sort();
    return { scope, projectIds, key: [scope, ...projectIds].join("/") };
  });
  const projectNames = computed(() => new Map(scopedProjects.value.map(p => [p.project_id, p.project_name])));
  const scopeLabel = computed(() => organizationId.value
    ? scopedProjects.value[0]?.organization_name ?? ui("organizations")
    : session.user.value ? ui("allReadableProjects") : ui("allPublicProjects"));
  const routeProjectId = computed(() => {
    const value = route.query.project_id;
    return typeof value === "string" && value.length > 0 ? value : null;
  });
  // An explicit URL owner must reach the API unchanged, including unauthorized IDs.
  const currentProjectId = computed(() => routeProjectId.value
    ?? (browseScope.value ? null : preferredProjectId(projects.value)));
  const currentProject = computed(() =>
    currentProjectId.value ? session.projectAccess(currentProjectId.value) : null,
  );
  // A cross-project preview may have an owner without narrowing its parent list.
  const catalogProjectId = computed(() => browseScope.value ? null : currentProjectId.value);

  async function selectProject(projectId: string): Promise<void> {
    const cross = crossProjectScope(projectId);
    if (cross && (!scopeOrganization(cross) || projects.value.some(p => p.organization_id === scopeOrganization(cross)))) {
      rememberBrowseTarget(cross);
      const query = withoutAccessState(route.query);
      for (const key of ["page", "batch", "offset", "preview_geometry"]) delete query[key];
      const next = routeProjectId.value;
      let name = route.name ?? "reactions";
      const detail = route.meta.detail;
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
    rememberBrowseTarget(projectId);
    let name = route.name ?? "reactions";
    const changedOwner = routeProjectId.value !== projectId;
    const detail = route.meta.detail;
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
    catalogProjectId,
    currentProject,
    selectProject,
    can: (permission: string) => session.can(currentProjectId.value, permission),
  };
}

type ProjectContext = ReturnType<typeof createProjectContext>;
const projectContextKey: InjectionKey<ProjectContext> = Symbol("projectContext");

export function provideProjectContext(session: Session): ProjectContext {
  const context = createProjectContext(session);
  provide(projectContextKey, context);
  return context;
}

export function useProjectContext(): ProjectContext {
  const context = inject(projectContextKey);
  if (!context) throw new Error("useProjectContext requires provideProjectContext in the application shell");
  return context;
}
