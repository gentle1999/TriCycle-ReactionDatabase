import { createRouter, createWebHistory } from "vue-router";

import { ApiError, api } from "./api";
import {
  crossProjectScope, preferredProjectId, scopeOrganization, storedBrowseScope,
  type CatalogName, type DetailTarget,
} from "./browseScope";
import { sessionQuery } from "./composables/useSession";
import { ui } from "./i18n";
import { queryClient } from "./queryClient";

declare module "vue-router" {
  interface RouteMeta {
    projectScoped?: boolean;
    catalog?: CatalogName;
    detail?: DetailTarget;
    requiresAuth?: boolean;
    title?: () => string;
  }
}

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: "/", redirect: { name: "reactions" } },
    {
      path: "/login", name: "login",
      component: () => import("./views/LoginView.vue"),
      meta: { title: () => ui("signIn") },
    },
    {
      path: "/reactions", name: "reactions",
      component: () => import("./views/ReactionCatalogView.vue"),
      meta: { catalog: "reactions", projectScoped: true },
    },
    {
      path: "/help/reaction-query", name: "reaction-query-help",
      component: () => import("./views/ReactionQueryHelpView.vue"),
      meta: { catalog: "reactions", title: () => ui("reactionSearchHelp") },
    },
    {
      path: "/help/topology-query", name: "topology-query-help",
      component: () => import("./views/TopologyQueryHelpView.vue"),
      meta: { catalog: "topologies", title: () => ui("topologySearchHelp") },
    },
    {
      path: "/help/geometry-query", name: "geometry-query-help",
      component: () => import("./views/GeometryQueryHelpView.vue"),
      meta: { catalog: "geometries", title: () => ui("geometrySearchHelp") },
    },
    {
      path: "/help/artifact-query", name: "artifact-query-help",
      component: () => import("./views/ArtifactQueryHelpView.vue"),
      meta: { catalog: "artifacts", title: () => ui("fileSearchHelp") },
    },
    {
      path: "/reactions/:logicalReactionId", name: "reaction-detail",
      component: () => import("./views/ReactionDetailView.vue"),
      meta: {
        detail: { catalog: "reactions", resource: "reactions", param: "logicalReactionId" },
        projectScoped: true, title: () => ui("reactionPaths"),
      },
    },
    {
      path: "/mapped-reactions/:mappedReactionId", name: "mapped-reaction-detail",
      component: () => import("./views/ReactionDetailView.vue"),
      meta: {
        detail: { catalog: "reactions", resource: "mapped-reactions", param: "mappedReactionId" },
        projectScoped: true, title: () => ui("mappedReactionTitle"),
      },
    },
    {
      path: "/geometries", name: "geometries",
      component: () => import("./views/GeometryView.vue"),
      meta: { catalog: "geometries", projectScoped: true },
    },
    {
      path: "/geometries/:geometryId", name: "geometry-detail",
      component: () => import("./views/GeometryDetailView.vue"),
      meta: {
        detail: { catalog: "geometries", resource: "geometries", param: "geometryId" },
        projectScoped: true, title: () => ui("geometries"),
      },
    },
    {
      path: "/topologies", name: "topologies",
      component: () => import("./views/TopologyView.vue"),
      meta: { catalog: "topologies", projectScoped: true, title: () => ui("molecularTopology") },
    },
    {
      path: "/topologies/:topologyId", name: "topology-detail",
      component: () => import("./views/TopologyDetailView.vue"),
      meta: {
        detail: { catalog: "topologies", resource: "topologies", param: "topologyId" },
        projectScoped: true, title: () => ui("molecularTopology"),
      },
    },
    {
      path: "/statistics", name: "statistics",
      component: () => import("./views/StatisticsView.vue"),
      meta: { catalog: "statistics", projectScoped: true, title: () => ui("statistics") },
    },
    {
      path: "/exports", name: "exports",
      component: () => import("./views/ExportsView.vue"),
      meta: { catalog: "exports", projectScoped: true, requiresAuth: true, title: () => ui("dataExports") },
    },
    // Keep the catalog consolidated, while individual frames have stable detail URLs.
    { path: "/calculations", redirect: { name: "artifacts" } },
    {
      path: "/calculations/:frameId", name: "calculation-detail",
      component: () => import("./views/FrameDetailView.vue"),
      meta: {
        detail: { catalog: "artifacts", resource: "frames", param: "frameId" },
        projectScoped: true, title: () => ui("calculationFrames"),
      },
    },
    {
      path: "/artifacts", name: "artifacts",
      component: () => import("./views/ArtifactCatalogView.vue"),
      meta: { catalog: "artifacts", projectScoped: true },
    },
    {
      path: "/artifacts/:artifactId", name: "artifact-detail",
      component: () => import("./views/ArtifactDetailView.vue"),
      meta: {
        detail: { catalog: "artifacts", resource: "artifacts", param: "artifactId" },
        projectScoped: true, title: () => ui("rawFiles"),
      },
    },
    {
      path: "/uploads", name: "uploads",
      component: () => import("./views/UploadView.vue"),
      meta: { catalog: "artifacts", requiresAuth: true, title: () => ui("batchFileUpload") },
    },
    // Keep prior links usable while consolidating exploration into resource-specific filters.
    { path: "/search", redirect: (to) => ({ name: "geometries", query: to.query }) },
    {
      path: "/account", name: "account",
      component: () => import("./views/AccountView.vue"),
      meta: { requiresAuth: true, title: () => ui("account") },
    },
    {
      path: "/organizations", name: "organizations",
      component: () => import("./views/OrganizationsView.vue"),
      meta: { requiresAuth: true, title: () => ui("organizations") },
    },
    {
      path: "/projects", name: "projects",
      component: () => import("./views/ProjectsView.vue"),
      meta: { requiresAuth: true, title: () => ui("projects") },
    },
    {
      path: "/nexusx", name: "nexusx",
      component: () => import("./views/NexusXView.vue"),
      meta: { requiresAuth: true, title: () => ui("nexusx") },
    },
    {
      path: "/projects/:projectId", name: "project",
      component: () => import("./views/ProjectView.vue"),
      meta: { requiresAuth: true, title: () => ui("projectOverview") },
    },
    {
      path: "/projects/:projectId/members", name: "project-members",
      component: () => import("./views/ProjectView.vue"),
      meta: { requiresAuth: true, title: () => ui("projectMembers") },
    },
    {
      path: "/invitations/:token", name: "invitation",
      component: () => import("./views/InvitationView.vue"),
      meta: { requiresAuth: true, title: () => ui("projectInvitation") },
    },
    {
      path: "/:pathMatch(.*)*", name: "not-found",
      component: () => import("./views/AccessStateView.vue"),
      meta: { title: () => ui("pageNotFound") },
    },
  ],
});

router.beforeEach(async (to, from) => {
  // Drop the retired catalog flag while preserving shared filters and pagination.
  if ("da" in to.query) {
    const query = { ...to.query };
    delete query.da;
    return { path: to.path, query, hash: to.hash, replace: true };
  }
  // Old frame-list bookmarks should open files in the same scope. Their
  // search terms and page numbers belonged to a different result set.
  if (to.name === "artifacts" && to.query.catalog === "frames") {
    const query = { ...to.query };
    delete query.catalog;
    delete query.search;
    delete query.page;
    return { name: "artifacts", query, hash: to.hash, replace: true };
  }
  if (to.name === "geometries" && to.query.catalog === "topologies") {
    const { scope, project_id, page, search } = to.query;
    return { name: "topologies", query: { scope, project_id, page, topo_term: search }, replace: true };
  }
  const routeName = String(to.name);
  if (routeName.endsWith("-query-help") && !to.query.scope) {
    const scope = crossProjectScope(from.query.scope) ?? storedBrowseScope();
    if (scope) return { path: to.path, query: { ...to.query, scope }, hash: to.hash };
  }
  if (!to.meta.requiresAuth && !to.meta.projectScoped) return true;
  let session: Awaited<ReturnType<typeof sessionQuery.queryFn>>;
  try {
    session = await queryClient.ensureQueryData(sessionQuery);
  } catch (error) {
    // The public Artifact catalog must be able to render after an outage
    // redirect. Otherwise the guard asks for the same failed session query
    // again and redirects the catalog to itself indefinitely.
    if (to.name === "artifacts" && (
      to.query.forbidden || to.query.login || to.query.unavailable
    )) return true;
    const forbidden = error instanceof ApiError && error.status === 403;
    return {
      name: "artifacts",
      query: {
        ...(forbidden ? { forbidden: "true" } : { unavailable: "true" }),
        redirect: to.fullPath,
      },
    };
  }
  const { user, projects } = session;
  if (!user && to.meta.requiresAuth) {
    return { name: "login", query: { redirect: to.fullPath } };
  }
  const requestedProjectId = to.query.project_id;
  if (!user && !requestedProjectId && !crossProjectScope(to.query.scope)) {
    // An unscoped public link, including the home page, covers all public projects.
    return { path: to.path, query: { ...to.query, scope: crossProjectScope(from.query.scope) ?? "all" }, hash: to.hash };
  }
  if (!user && requestedProjectId && !projects.some(p => p.project_id === requestedProjectId)) {
    return { name: to.meta.detail?.catalog ?? routeName, query: { scope: "all", forbidden: "true" } };
  }
  if (!to.query.scope) {
    const inherited = crossProjectScope(from.query.scope) ??
      (!requestedProjectId ? storedBrowseScope() : null);
    if (inherited) return { path: to.path, query: { ...to.query, scope: inherited }, hash: to.hash };
  }
  const scope = crossProjectScope(to.query.scope);
  if (scope) {
    const organization = scopeOrganization(scope);
    const allowed = projects.filter(p => !organization || p.organization_id === organization);
    const inScope = allowed.some(p => p.project_id === requestedProjectId);
    const detail = to.meta.detail;
    if (detail && !inScope) {
      const id = String(to.params[detail.param]);
      try {
        const sources = await api.workspaceSources(detail.resource, id, organization);
        const owner = sources.find(source => source.id === id);
        if (owner && allowed.some(p => p.project_id === owner.project_id)) {
          return { path: to.path, query: { ...to.query, project_id: owner.project_id }, hash: to.hash };
        }
      } catch {
        return { name: detail.catalog, query: { scope, unavailable: "true" } };
      }
      return { name: detail.catalog, query: { scope, forbidden: "true" } };
    }
    if ((routeName === "uploads" || routeName === "exports") && requestedProjectId && !inScope) {
      return { name: routeName, query: { scope } };
    }
    if ((routeName === "project" || routeName === "project-members") &&
        !allowed.some(p => p.project_id === to.params.projectId)) {
      return { name: "projects", query: { scope, forbidden: "true" } };
    }
  }
  if (
    user && !scope && to.meta.projectScoped
    && (typeof requestedProjectId !== "string" || requestedProjectId.length === 0)
  ) {
    const projectId = preferredProjectId(projects);
    if (projectId) {
      return {
        path: to.path,
        query: { ...to.query, project_id: projectId },
        hash: to.hash,
      };
    }
  }
  if (to.name === "project" || to.name === "project-members") {
    const projectId = typeof to.params.projectId === "string" ? to.params.projectId : null;
    if (!projectId || !projects.some((project) => project.project_id === projectId)) {
      return { name: "projects", query: { forbidden: "true", redirect: to.fullPath } };
    }
  }
  return true;
});
