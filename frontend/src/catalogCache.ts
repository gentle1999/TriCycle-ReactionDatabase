import type { QueryClient, QueryKey } from "@tanstack/vue-query";

import type { CatalogScope } from "./browseScope";

type CatalogResource = "artifacts" | "reactions" | "geometries" | "topologies" | "statistics" | "levels" | "totals";

// Keep the owner set separate from pagination and filters. A preview owner
// inside an organization must not narrow that organization's catalog.
export function catalogKey<T = undefined>(
  resource: CatalogResource,
  projectId: string | null,
  scope: CatalogScope | null | undefined,
  criteria?: T,
) {
  const target = {
    projectId: scope ? null : projectId,
    scope: scope?.scope,
    projectIds: scope?.projectIds ?? (projectId ? [projectId] : []),
  };
  return ["catalog", resource, target, criteria] as const;
}

export function includesProject(key: QueryKey, projects: ReadonlySet<string>) {
  const [group, , target] = key;
  if (group !== "catalog" || !target || typeof target !== "object") return false;
  return "projectIds" in target && Array.isArray(target.projectIds)
    && target.projectIds.some(id => projects.has(id));
}

export function invalidateCatalogs(client: QueryClient, projectIds: Iterable<string>) {
  const affected = new Set(projectIds);
  return client.invalidateQueries({
    queryKey: ["catalog"],
    predicate: query => includesProject(query.queryKey, affected),
  });
}
