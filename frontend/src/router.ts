import { createRouter, createWebHistory } from "vue-router";

import { BROWSE_SCOPE_STORAGE_KEY, crossProjectScope, scopeDetails, scopeOrganization } from "./browseScope";
import { queryClient } from "./queryClient";
import { SESSION_KEY } from "./composables/useSession";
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
const TopologyDetailView = () => import("./views/TopologyDetailView.vue");
const FrameDetailView = () => import("./views/FrameDetailView.vue");
const GeometryDetailView = () => import("./views/GeometryDetailView.vue");
const ArtifactDetailView = () => import("./views/ArtifactDetailView.vue");
const ReactionDetailView = () => import("./views/ReactionDetailView.vue");
const ReactionQueryHelpView = () => import("./views/ReactionQueryHelpView.vue");
const GeometryQueryHelpView = () => import("./views/GeometryQueryHelpView.vue");
const ArtifactQueryHelpView = () => import("./views/ArtifactQueryHelpView.vue");
const UploadView = () => import("./views/UploadView.vue");

const protectedNames = new Set(["uploads", "account", "organizations", "projects", "project", "statistics", "exports", "nexusx"]);
const projectScopedNames = new Set([
  "reactions",
  "reaction-detail",
  "mapped-reaction-detail",
  "geometries",
  "geometry-detail",
  "topology-detail",
  "calculation-detail",
  "artifacts",
  "artifact-detail",
  "statistics",
  "exports",
]);
const publicArtifactNames = new Set(["artifacts", "artifact-detail"]);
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
    { path: "/login", name: "login", component: LoginView, meta: { title: "登录" } },
    { path: "/reactions", name: "reactions", component: WorkspaceView, meta: { requiresAuth: true } },
    { path: "/help/reaction-query", name: "reaction-query-help", component: ReactionQueryHelpView, meta: { title: "反应查询帮助" } },
    { path: "/help/geometry-query", name: "geometry-query-help", component: GeometryQueryHelpView, meta: { title: "几何构象查询帮助" } },
    { path: "/help/artifact-query", name: "artifact-query-help", component: ArtifactQueryHelpView, meta: { title: "原始文件查询帮助" } },
    { path: "/reactions/:logicalReactionId", name: "reaction-detail", component: ReactionDetailView, meta: { requiresAuth: true, title: "反应路径" } },
    { path: "/mapped-reactions/:mappedReactionId", name: "mapped-reaction-detail", component: ReactionDetailView, meta: { requiresAuth: true, title: "映射反应" } },
    { path: "/geometries", name: "geometries", component: GeometryView, meta: { requiresAuth: true } },
    { path: "/geometries/:geometryId", name: "geometry-detail", component: GeometryDetailView, meta: { requiresAuth: true, title: "几何构象" } },
    { path: "/topologies/:topologyId", name: "topology-detail", component: TopologyDetailView, meta: { requiresAuth: true, title: "分子拓扑" } },
    { path: "/statistics", name: "statistics", component: StatisticsView, meta: { requiresAuth: true, title: "分布统计" } },
    { path: "/exports", name: "exports", component: ExportsView, meta: { requiresAuth: true, title: "数据导出" } },
    // Keep the catalog consolidated, while individual frames have stable detail URLs.
    { path: "/calculations", redirect: { name: "artifacts" } },
    { path: "/calculations/:frameId", name: "calculation-detail", component: FrameDetailView, meta: { requiresAuth: true, title: "计算帧" } },
    { path: "/artifacts", name: "artifacts", component: WorkspaceView },
    { path: "/artifacts/:artifactId", name: "artifact-detail", component: ArtifactDetailView, meta: { title: "原始文件" } },
    { path: "/uploads", name: "uploads", component: UploadView, meta: { requiresAuth: true, title: "批量文件上传" } },
    // Keep prior links usable while consolidating exploration into resource-specific filters.
    { path: "/search", redirect: (to) => ({ name: "geometries", query: to.query }) },
    { path: "/account", name: "account", component: AccountView, meta: { requiresAuth: true, title: "账户" } },
    { path: "/organizations", name: "organizations", component: OrganizationsView, meta: { requiresAuth: true, title: "组织" } },
    { path: "/projects", name: "projects", component: ProjectsView, meta: { requiresAuth: true, title: "项目" } },
    { path: "/nexusx", name: "nexusx", component: NexusXView, meta: { requiresAuth: true, title: "增强接口" } },
    { path: "/projects/:projectId", name: "project", component: ProjectView, meta: { requiresAuth: true, title: "项目概览" } },
    { path: "/projects/:projectId/members", name: "project-members", component: ProjectView, meta: { requiresAuth: true, title: "项目成员" } },
    { path: "/invitations/:token", name: "invitation", component: InvitationView, meta: { requiresAuth: true, title: "项目邀请" } },
    { path: "/:pathMatch(.*)*", name: "not-found", component: AccessStateView, meta: { title: "页面不存在" } },
  ],
});

router.beforeEach(async (to, from) => {
  const routeName = String(to.name);
  const isPublicArtifactRoute = publicArtifactNames.has(routeName);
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
  let user: Awaited<ReturnType<typeof api.currentUser>>;
  try {
    user = await queryClient.ensureQueryData({
      queryKey: SESSION_KEY,
      queryFn: ({ signal }) => api.currentUser(signal),
      staleTime: 60_000,
    });
  } catch (error) {
    // The public Artifact catalog must be able to render after an outage
    // redirect. Otherwise the guard asks for the same failed session query
    // again and redirects the catalog to itself indefinitely.
    if (isPublicArtifactRoute && to.name === "artifacts" && (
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
  if (user) {
    const requestedProjectId = to.query.project_id;
    if (!to.query.scope) {
      const inherited = crossProjectScope(from.query.scope) ??
        (!requestedProjectId ? crossProjectScope(window.localStorage.getItem(BROWSE_SCOPE_STORAGE_KEY)) : null);
      if (inherited) return {path: to.path, query: {...to.query, scope: inherited}, hash: to.hash};
    }
    const scope = crossProjectScope(to.query.scope);
    if (scope) {
      const organization = scopeOrganization(scope);
      const allowed = user.projects.filter(p => !organization || p.organization_id === organization);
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
      !scope && projectScopedNames.has(routeName)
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
      if (!projectId || !user.projects.some((project) => project.project_id === projectId)) {
        return { name: "projects", query: { forbidden: "true", redirect: to.fullPath } };
      }
    }
    return true;
  }
  // Artifact rows and public previews remain available to anonymous users;
  // project-scoped routes continue through the authenticated branch below.
  if (!user && isPublicArtifactRoute) return true;
  if (to.name === "reactions") {
    return { name: "artifacts", query: { login: "required", redirect: to.fullPath } };
  }
  return { name: "login", query: { redirect: to.fullPath } };
});
