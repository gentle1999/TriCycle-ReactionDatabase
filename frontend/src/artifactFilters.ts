import type { LocationQuery, LocationQueryRaw } from "vue-router";

export const artifactFilterKeys = {
  artifact_id: "artifactId",
  content_sha256: "contentSha256",
  original_filename_contains: "originalFilenameContains",
  artifact_kind: "artifactKind",
  storage_status: "storageStatus",
  ingestion_status: "ingestionStatus",
} as const;

export type ArtifactQueryField = keyof typeof artifactFilterKeys;
export type ArtifactFilterValues = Record<typeof artifactFilterKeys[ArtifactQueryField], string | null>;
const fields = Object.keys(artifactFilterKeys) as ArtifactQueryField[];

export const artifactIdPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
export const contentHashPattern = /^[0-9a-f]{64}$/i;

export function emptyArtifactFilters(): ArtifactFilterValues {
  return {
    artifactId: null,
    contentSha256: null,
    originalFilenameContains: null,
    artifactKind: null,
    storageStatus: null,
    ingestionStatus: null,
  };
}

export function readArtifactFilters(query: LocationQuery, crossProject: boolean): ArtifactFilterValues {
  const filters = emptyArtifactFilters();
  for (const field of fields) {
    const value = query[field];
    if (typeof value === "string") filters[artifactFilterKeys[field]] = value;
  }
  // Legacy workspace links used a single search key for a hash or a filename.
  if (crossProject && !query.catalog && typeof query.search === "string") {
    if (contentHashPattern.test(query.search)) filters.contentSha256 ??= query.search;
    else if (!filters.contentSha256) filters.originalFilenameContains ??= query.search;
  }
  return filters;
}

export function artifactFilterQuery(base: LocationQueryRaw, filters: ArtifactFilterValues): LocationQueryRaw {
  const query = { ...base };
  delete query.search;
  delete query.page;
  for (const field of fields) {
    const value = filters[artifactFilterKeys[field]];
    if (value) query[field] = value;
    else delete query[field];
  }
  return query;
}

export function artifactFilterText(filters: ArtifactFilterValues): string {
  return filters.artifactId ?? filters.contentSha256 ?? filters.originalFilenameContains ?? "";
}

export function parseArtifactSearch(text: string) {
  const value = text.trim();
  const filters = emptyArtifactFilters();
  if (artifactIdPattern.test(value)) filters.artifactId = value;
  else if (contentHashPattern.test(value)) filters.contentSha256 = value;
  else if (/^[0-9a-f-]{20,}$/i.test(value) && value.includes("-")) return { error: "theFileIdMustBeAUuid" } as const;
  else if (/^[0-9a-f]{32,}$/i.test(value)) return { error: "shaMustContainHexadecimalDigits" } as const;
  else if (value) filters.originalFilenameContains = value;
  return { filters };
}
