export interface CatalogScope {
  scope: string;
  key: string;
  projectIds: string[];
}

const BROWSE_SCOPE_STORAGE_KEY = "tricycle.browseScope";
const PROJECT_STORAGE_KEY = "tricycle.activeProjectId";

function readPreference(key: string): string | null {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

export function preferredProjectId(projects: readonly { project_id: string }[]): string | null {
  const stored = readPreference(PROJECT_STORAGE_KEY);
  return projects.find(project => project.project_id === stored)?.project_id ?? projects[0]?.project_id ?? null;
}

export function storedBrowseScope(): string | null {
  return crossProjectScope(readPreference(BROWSE_SCOPE_STORAGE_KEY));
}

export function rememberBrowseTarget(target: string): void {
  try {
    if (crossProjectScope(target)) {
      window.localStorage.setItem(BROWSE_SCOPE_STORAGE_KEY, target);
    } else {
      window.localStorage.removeItem(BROWSE_SCOPE_STORAGE_KEY);
      window.localStorage.setItem(PROJECT_STORAGE_KEY, target);
    }
  } catch {
    // The URL still records the selection when browser storage is blocked.
  }
}

export function crossProjectScope(value: unknown): string | null {
  return typeof value === "string" && (value === "all" || /^org:[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(value))
    ? value : null;
}

export function scopeOrganization(scope: string | null): string | undefined {
  return scope?.startsWith("org:") ? scope.slice(4) : undefined;
}

export type CatalogName = "reactions" | "geometries" | "topologies" | "artifacts" | "statistics" | "exports";

export interface DetailTarget {
  catalog: CatalogName;
  resource: string;
  param: string;
}
