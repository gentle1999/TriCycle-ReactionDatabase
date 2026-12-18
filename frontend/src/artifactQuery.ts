import { ui } from "@/i18n";
export type ArtifactQueryField =
  | "artifact_id"
  | "content_sha256"
  | "original_filename_contains"
  | "artifact_kind"
  | "storage_status"
  | "ingestion_status";

export const ARTIFACT_SORT_FIELDS = [
  "latest_parse_at", "created_at", "original_filename", "size_bytes",
  "artifact_kind", "storage_status", "running_time_seconds",
] as const;

export type ArtifactSortBy = typeof ARTIFACT_SORT_FIELDS[number];

export interface ArtifactSort {
  sortBy: ArtifactSortBy;
  sortDirection: "asc" | "desc";
}

export interface ArtifactFilterValues {
  artifactId: string | null;
  contentSha256: string | null;
  originalFilenameContains: string | null;
  artifactKind: string | null;
  storageStatus: string | null;
  ingestionStatus: string | null;
}

export interface ArtifactQueryCondition {
  id: number;
  field: ArtifactQueryField;
  value: string;
}

export interface ArtifactQueryFieldOption {
  value: ArtifactQueryField;
  label: string;
  kind: "identifier" | "text" | "enum";
}

export const artifactQueryFieldOptions: ArtifactQueryFieldOption[] = [
  { value: "artifact_id", get label() { return ui("fileId"); }, kind: "identifier" },
  { value: "content_sha256", label: "SHA-256", kind: "identifier" },
  { value: "original_filename_contains", get label() { return ui("filenameContains"); }, kind: "text" },
  { value: "artifact_kind", get label() { return ui("fileType"); }, kind: "enum" },
  { value: "storage_status", get label() { return ui("storageStatus"); }, kind: "enum" },
  { value: "ingestion_status", get label() { return ui("parseStatus"); }, kind: "enum" },
];

export function artifactQueryFieldOption(field: ArtifactQueryField): ArtifactQueryFieldOption {
  return artifactQueryFieldOptions.find((option) => option.value === field) ?? artifactQueryFieldOptions[0];
}

export const artifactKindOptions = [
  { value: "calculation_output", get label() { return ui("calculationOutput"); } },
  { value: "input", get label() { return ui("calculationInput"); } },
  { value: "workflow_manifest", get label() { return ui("workflowManifest"); } },
  { value: "auxiliary", get label() { return ui("auxiliaryFile"); } },
] as const;

export const storageStatusOptions = [
  { value: "available", get label() { return ui("available"); } },
  { value: "pending", get label() { return ui("pending"); } },
  { value: "missing", get label() { return ui("missing"); } },
  { value: "corrupt", get label() { return ui("corrupt"); } },
] as const;

export const ingestionStatusOptions = [
  { value: "succeeded", get label() { return ui("succeeded"); } },
  { value: "partial", get label() { return ui("partiallySucceeded"); } },
  { value: "filtered", get label() { return ui("filteredNoCalculationFrames"); } },
  { value: "processing", get label() { return ui("parsing"); } },
  { value: "pending", get label() { return ui("waitingToParse"); } },
  { value: "failed", get label() { return ui("failed"); } },
] as const;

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
