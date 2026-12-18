import { ui } from "@/i18n";
import { createRouter, createWebHistory } from "vue-router";

import { BROWSE_SCOPE_STORAGE_KEY, crossProjectScope, scopeDetails, scopeOrganization } from "./browseScope";
import { queryClient } from "./queryClient";
import { sessionQuery } from "./composables/useSession";
import { ApiError, api } from "./api";
import WorkspaceView from "./views/WorkspaceView.vue";
import AccessStateView from "./views/AccessStateView.vue";
import GeometryView from "./views/GeometryView.vue";
import AccountView from "./views/AccountView.vue";
import ProjectsView from "./views/ProjectsView.vue";
import OrganizationsView from "./views/OrganizationsView.vue";
import NexusXView from "./views/NexusXView.vue";
import ProjectView from "./views/ProjectView.vue";
import LoginView from "./views/LoginView.vue";
import InvitationView from "./views/InvitationView.vue";

const StatisticsView = () => import("./views/StatisticsView.vue");
const ExportsView = () => import("./views/ExportsView.vue");
const TopologyView = () => import("./views/TopologyView.vue");
const TopologyDetailView = () => import("./views/TopologyDetailView.vue");
const FrameDetailView = () => import("./views/FrameDetailView.vue");
const GeometryDetailView = () => import("./views/GeometryDetailView.vue");
const ArtifactDetailView = () => import("./views/ArtifactDetailView.vue");
const ReactionDetailView = () => import("./views/ReactionDetailView.vue");
const ReactionQueryHelpView = () => import("./views/ReactionQueryHelpView.vue");
const TopologyQueryHelpView = () => import("./views/TopologyQueryHelpView.vue");
const GeometryQueryHelpView = () => import("./views/GeometryQueryHelpView.vue");
const ArtifactQueryHelpView = () => import("./views/ArtifactQueryHelpView.vue");
const UploadView = () => import("./views/UploadView.vue");

const protectedNames = new Set(["uploads", "account", "organizations", "projects", "project", "exports", "nexusx"]);
const projectScopedNames = new Set([
  "reactions",
  "reaction-detail",
  "mapped-reaction-detail",
  "geometries",
  "topologies",
  "geometry-detail",
  "topology-detail",
  "calculation-detail",
  "artifacts",
  "artifact-detail",
  "statistics",
  "exports",
]);
const ACTIVE_PROJECT_STORAGE_KEY = "tricycle.activeProjectId";

function preferredProjectId(user: Awaited<ReturnType<typeof api.currentUser>>): string | null {
  if (!user?.projects.length) return null;
  const stored = typeof window === "undefined"
    ? null
    : window.localStorage.getItem(ACTIVE_PROJECT_STORAGE_KEY);
  return user.projects.find((project) => project.project_id === stored)?.project_id
    ?? user.projects[0]?.project_id
    ?? null;
}

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: "/", redirect: { name: "reactions" } },
    { path: "/login", name: "login", component: LoginView, meta: { title: () => ui("signIn") } },
    { path: "/reactions", name: "reactions", component: WorkspaceView },
    { path: "/help/reaction-query", name: "reaction-query-help", component: ReactionQueryHelpView, meta: { title: () => ui("reactionSearchHelp") } },
    { path: "/help/topology-query", name: "topology-query-help", component: TopologyQueryHelpView, meta: { title: () => ui("topologySearchHelp") } },
    { path: "/help/geometry-query", name: "geometry-query-help", component: GeometryQueryHelpView, meta: { title: () => ui("geometrySearchHelp") } },
    { path: "/help/artifact-query", name: "artifact-query-help", component: ArtifactQueryHelpView, meta: { title: () => ui("fileSearchHelp") } },
    { path: "/reactions/:logicalReactionId", name: "reaction-detail", component: ReactionDetailView, meta: { title: () => ui("reactionPaths") } },
    { path: "/mapped-reactions/:mappedReactionId", name: "mapped-reaction-detail", component: ReactionDetailView, meta: { title: () => ui("mappedReactionTitle") } },
    { path: "/geometries", name: "geometries", component: GeometryView },
    { path: "/geometries/:geometryId", name: "geometry-detail", component: GeometryDetailView, meta: { title: () => ui("geometries") } },
    { path: "/topologies", name: "topologies", component: TopologyView, meta: { title: () => ui("molecularTopology") } },
    { path: "/topologies/:topologyId", name: "topology-detail", component: TopologyDetailView, meta: { title: () => ui("molecularTopology") } },
    { path: "/statistics", name: "statistics", component: StatisticsView, meta: { title: () => ui("statistics") } },
    { path: "/exports", name: "exports", component: ExportsView, meta: { requiresAuth: true, title: () => ui("dataExports") } },
    // Keep the catalog consolidated, while individual frames have stable detail URLs.
    { path: "/calculations", redirect: { name: "artifacts" } },
    { path: "/calculations/:frameId", name: "calculation-detail", component: FrameDetailView, meta: { title: () => ui("calculationFrames") } },
    { path: "/artifacts", name: "artifacts", component: WorkspaceView },
    { path: "/artifacts/:artifactId", name: "artifact-detail", component: ArtifactDetailView, meta: { title: () => ui("rawFiles") } },
    { path: "/uploads", name: "uploads", component: UploadView, meta: { requiresAuth: true, title: () => ui("batchFileUpload") } },
    // Keep prior links usable while consolidating exploration into resource-specific filters.
    { path: "/search", redirect: (to) => ({ name: "geometries", query: to.query }) },
    { path: "/account", name: "account", component: AccountView, meta: { requiresAuth: true, title: () => ui("account") } },
    { path: "/organizations", name: "organizations", component: OrganizationsView, meta: { requiresAuth: true, title: () => ui("organizations") } },
    { path: "/projects", name: "projects", component: ProjectsView, meta: { requiresAuth: true, title: () => ui("projects") } },
    { path: "/nexusx", name: "nexusx", component: NexusXView, meta: { requiresAuth: true, title: () => ui("nexusx") } },
    { path: "/projects/:projectId", name: "project", component: ProjectView, meta: { requiresAuth: true, title: () => ui("projectOverview") } },
    { path: "/projects/:projectId/members", name: "project-members", component: ProjectView, meta: { requiresAuth: true, title: () => ui("projectMembers") } },
    { path: "/invitations/:token", name: "invitation", component: InvitationView, meta: { requiresAuth: true, title: () => ui("projectInvitation") } },
    { path: "/:pathMatch(.*)*", name: "not-found", component: AccessStateView, meta: { title: () => ui("pageNotFound") } },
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
    const scope = crossProjectScope(from.query.scope) ??
      crossProjectScope(window.localStorage.getItem(BROWSE_SCOPE_STORAGE_KEY));
    if (scope) return {path: to.path, query: {...to.query, scope}, hash: to.hash};
  }
  if (
    !protectedNames.has(routeName)
    && !to.meta.requiresAuth
    && !projectScopedNames.has(routeName)
  ) return true;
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
  if (!user && (protectedNames.has(routeName) || to.meta.requiresAuth)) {
    return { name: "login", query: { redirect: to.fullPath } };
  }
  const requestedProjectId = to.query.project_id;
  if (!user && !requestedProjectId && !crossProjectScope(to.query.scope)) {
    // An unscoped public link, including the home page, covers all public projects.
    return { path: to.path, query: { ...to.query, scope: crossProjectScope(from.query.scope) ?? "all" }, hash: to.hash };
  }
  if (!user && requestedProjectId && !projects.some(p => p.project_id === requestedProjectId)) {
    return { name: scopeDetails[routeName]?.catalog ?? routeName, query: { scope: "all", forbidden: "true" } };
  }
  if (!to.query.scope) {
    const inherited = crossProjectScope(from.query.scope) ??
      (!requestedProjectId ? crossProjectScope(window.localStorage.getItem(BROWSE_SCOPE_STORAGE_KEY)) : null);
    if (inherited) return {path: to.path, query: {...to.query, scope: inherited}, hash: to.hash};
  }
  const scope = crossProjectScope(to.query.scope);
  if (scope) {
    const organization = scopeOrganization(scope);
    const allowed = projects.filter(p => !organization || p.organization_id === organization);
    const inScope = allowed.some(p => p.project_id === requestedProjectId);
    const detail = scopeDetails[routeName];
    if (detail && !inScope) {
      const id = String(to.params[detail.param]);
      try {
        const sources = await api.workspaceSources(detail.resource, id, organization);
        const owner = sources.find(source => source.id === id);
        if (owner && allowed.some(p => p.project_id === owner.project_id)) {
          return {path: to.path, query: {...to.query, project_id: owner.project_id}, hash: to.hash};
        }
      } catch {
        return {name: detail.catalog, query: {scope, unavailable: "true"}};
      }
      return {name: detail.catalog, query: {scope, forbidden: "true"}};
    }
    if ((routeName === "uploads" || routeName === "exports") && requestedProjectId && !inScope) {
      return {name: routeName, query: {scope}};
    }
    if ((routeName === "project" || routeName === "project-members") &&
        !allowed.some(p => p.project_id === to.params.projectId)) {
      return {name: "projects", query: {scope, forbidden: "true"}};
    }
  }
  if (
    user && !scope && projectScopedNames.has(routeName)
    && (typeof requestedProjectId !== "string" || requestedProjectId.length === 0)
  ) {
    const projectId = preferredProjectId(user);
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
