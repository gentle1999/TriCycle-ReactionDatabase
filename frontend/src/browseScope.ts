export interface CatalogScope {
  scope: string;
  key: string;
}

export const BROWSE_SCOPE_STORAGE_KEY = "tricycle.browseScope";

export function crossProjectScope(value: unknown): string | null {
  return typeof value === "string" && (value === "all" || /^org:[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(value))
    ? value : null;
}

export function scopeOrganization(scope: string | null): string | undefined {
  return scope?.startsWith("org:") ? scope.slice(4) : undefined;
}

export const scopeDetails: Record<string, { catalog: string; resource: string; param: string } | undefined> = {
  "artifact-detail": { catalog: "artifacts", resource: "artifacts", param: "artifactId" },
  "calculation-detail": { catalog: "artifacts", resource: "frames", param: "frameId" },
  "geometry-detail": { catalog: "geometries", resource: "geometries", param: "geometryId" },
  "topology-detail": { catalog: "topologies", resource: "topologies", param: "topologyId" },
  "reaction-detail": { catalog: "reactions", resource: "reactions", param: "logicalReactionId" },
  "mapped-reaction-detail": { catalog: "reactions", resource: "mapped-reactions", param: "mappedReactionId" },
};
