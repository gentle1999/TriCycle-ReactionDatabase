import { shareMolfileRequests } from "@/chem/molfileRequests";
import { scopeOrganization } from "@/browseScope";
import type {
  ArtifactPreview,
  WorkspaceSource,
  ArtifactSummary,
  CalculationFrameDetail,
  CalculationFrameSummary,
  CurrentUser,
  OrganizationAccessView,
  GeometryDetail,
  GeometrySummary,
  HealthStatus,
  McpAccessTokenCreateResult,
  McpAccessTokenView,
  LogicalReactionDetail,
  LogicalReactionPage,
  MappedReactionDetail,
  MappedReactionSummary,
  MappedReactionThermodynamicStatistics,
  MolecularTopologyDetail,
  TopologyCatalogItem,
  Page,
  ArtifactUploadAccepted,
  AuditEventView,
  ReactionEnergyProfile,
  MappedReactionThermodynamics,
  ParseRevisionPage,
  ProjectInvitationCreateResult,
  ProjectInvitationView,
  ProjectMemberView,
  ProjectView,
  ScientificArrayPreview,
  TransitionStateInferenceSummary,
  SessionView,
  UserPage,
  UploadBatchPage,
  UnitsTsDatasetExportCreated,
  UnitsTsDatasetExportStatus,
} from "./types";
import type { GeometryQueryFilters, GeometrySort } from "./geometryQuery";
import {
  reactionFilterExpression,
  type ReactionQueryFilters,
  type ReactionSort,
} from "./reactionQuery";
import type { ArtifactFilterValues, ArtifactSort } from "./artifactQuery";

import { apiUrl, checkResponse, request, requestCsv, requestEmpty, requestJson, requestMutation } from "./client/http";
import { submitArtifactBatchDownload } from "./client/downloads";
import { uploadApi } from "./client/uploads";

export { apiUrl, ApiError } from "./client/http";
export * from "./client/downloads";

export interface ChemistryRepresentation {
  smiles: string;
  molfile: string;
}

export interface ChemistryReactionRepresentation {
  reaction_smiles: string;
  rxn: string;
}

export type ChemistryValidationKind = "smiles" | "smarts" | "rxn_smiles" | "rxn_smarts" | "mol_block" | "rxn";

export interface ChemistryValidationResult {
  kind: ChemistryValidationKind;
  valid: boolean;
  normalized: string | null;
  error: string | null;
}

function reactionAnalyticsPayload(options: ReactionQueryFilters): Record<string, unknown> {
  const filterExpression = reactionFilterExpression(options);
  return {
    project_id: options.projectId ?? null,
    profile_level: options.profileLevel,
    filter_expression: filterExpression ? JSON.stringify(filterExpression) : null,
    has_activation_gibbs_free_energy: options.hasActivationGibbsFreeEnergy ?? null,
    has_reaction_gibbs_free_energy: options.hasReactionGibbsFreeEnergy ?? null,
  };
}

async function requestCurrentUser(signal?: AbortSignal): Promise<CurrentUser | null> {
  const response = await fetch(apiUrl("/api/auth/me"), {
    headers: { accept: "application/json" },
    credentials: "include",
    signal,
  });
  if (response.status === 401) {
    // Guest sessions are expected. Drain the small authentication challenge
    // so browsers can finish the request before public queries start.
    await response.text();
    return null;
  }
  await checkResponse(response);
  return (await response.json()) as CurrentUser;
}

function workspaceUrl(resource: string, scope: string, params = new URLSearchParams()) {
  const organizationId = scopeOrganization(scope);
  if (organizationId) params.set("organization_id", organizationId);
  return `/api/workspace/${resource}${params.size ? `?${params}` : ""}`;
}

function workspaceAnalyticsPayload(options: ReactionQueryFilters, organizationId?: string) {
  const payload = reactionAnalyticsPayload(options);
  delete payload.project_id;
  return {...payload, organization_id: organizationId ?? null};
}

// The geometry API accepts either flat filters or one expression. Keep a
// detail page's topology outside the user-editable group, including OR queries.
function geometryFilterExpression({ topologyId, filterExpression }: GeometryQueryFilters) {
  if (!filterExpression) return null;
  if (!topologyId) return JSON.stringify(filterExpression);
  return JSON.stringify({
    operator: "and",
    conditions: [{ field: "topology_id", value: topologyId }, filterExpression],
  });
}

export const api = {
  workspaceTotals: (target: { scope: string } | { projectId: string }, signal?: AbortSignal) =>
    request<Record<"reactions" | "mappedReactions" | "geometries" | "artifacts" | "frames", number>>(
      "scope" in target
        ? workspaceUrl("totals", target.scope)
        : `/api/workspace/totals?project_id=${encodeURIComponent(target.projectId)}`,
      signal,
    ),
  workspaceUploads: (scope: string, offset: number, signal?: AbortSignal) =>
    request<UploadBatchPage>(workspaceUrl("uploads", scope, new URLSearchParams({ offset: String(offset) })), signal),
  workspaceSources: (resource: string, id: string, organizationId?: string, signal?: AbortSignal) =>
    request<WorkspaceSource[]>(`/api/workspace/sources/${resource}/${encodeURIComponent(id)}?${new URLSearchParams(organizationId ? { organization_id: organizationId } : {})}`, signal),
  workspaceStatistics: (options: ReactionQueryFilters, organizationId?: string, signal?: AbortSignal) =>
    requestJson<MappedReactionThermodynamicStatistics>("/api/workspace/statistics", workspaceAnalyticsPayload(options, organizationId), signal),
  workspaceExport: (options: ReactionQueryFilters, organizationId?: string, signal?: AbortSignal) =>
    requestCsv("/api/workspace/export.csv", workspaceAnalyticsPayload(options, organizationId), signal),
  health: (signal?: AbortSignal) => request<HealthStatus>("/health/ready", signal),
  convertChemistryRepresentation: (
    body: { smiles?: string; molfile?: string },
    signal?: AbortSignal,
  ) => requestJson<ChemistryRepresentation>("/api/chemistry/representations", body, signal),
  convertChemistryReactionRepresentation: (
    body: { reaction_smiles?: string; rxn?: string },
    signal?: AbortSignal,
  ) => requestJson<ChemistryReactionRepresentation>("/api/chemistry/reactions", body, signal),
  validateChemistryRepresentation: (
    body: { kind: ChemistryValidationKind; value: string },
    signal?: AbortSignal,
  ) => requestJson<ChemistryValidationResult>("/api/chemistry/reactions/validate", body, signal),
  currentUser: (signal?: AbortSignal) => requestCurrentUser(signal),
  publicProjects: (signal?: AbortSignal) =>
    request<CurrentUser["projects"]>("/api/workspace/projects", signal),
  developmentLogin: async (token: string) => {
    const response = await fetch(apiUrl("/api/auth/login"), {
      method: "POST",
      credentials: "include",
      headers: { Authorization: "Bearer " + token.trim() },
    });
    await checkResponse(response);
  },
  organizations: (signal?: AbortSignal) => request<OrganizationAccessView[]>("/api/organizations", signal),
  createOrganization: (body: { slug: string; name: string }, signal?: AbortSignal) =>
    requestMutation<OrganizationAccessView>("/api/organizations", "POST", body, signal),
  loginUrl: (returnTo = "/reactions") => apiUrl(`/api/auth/login?return_to=${encodeURIComponent(returnTo)}`),
  logoutUrl: (returnTo = "/") => apiUrl(`/api/auth/logout?return_to=${encodeURIComponent(returnTo)}`),
  logout: (signal?: AbortSignal) => requestEmpty("/api/auth/logout", "POST", signal),
  updateProfile: (body: { display_name: string }, signal?: AbortSignal) =>
    requestMutation<CurrentUser>("/api/auth/me", "PATCH", body, signal),
  sessions: (signal?: AbortSignal) => request<SessionView[]>("/api/auth/sessions", signal),
  mcpTokens: (signal?: AbortSignal) => request<McpAccessTokenView[]>("/api/auth/mcp-tokens", signal),
  createMcpToken: (body: { name: string }, signal?: AbortSignal) =>
    requestMutation<McpAccessTokenCreateResult>("/api/auth/mcp-tokens", "POST", body, signal),
  revokeMcpToken: (id: string, signal?: AbortSignal) =>
    requestEmpty(`/api/auth/mcp-tokens/${encodeURIComponent(id)}`, "DELETE", signal),
  revokeSession: (id: string, signal?: AbortSignal) =>
    requestEmpty(`/api/auth/sessions/${encodeURIComponent(id)}`, "DELETE", signal),
  revokeAllSessions: (signal?: AbortSignal) => requestEmpty("/api/auth/sessions/revoke-all", "POST", signal),
  accountAudit: (options: { limit?: number; offset?: number } = {}, signal?: AbortSignal) =>
    request<AuditEventView[]>(`/api/auth/audit?limit=${options.limit ?? 50}&offset=${options.offset ?? 0}`, signal),
  users: (options: { projectId?: string; query?: string; limit?: number; offset?: number } = {}, signal?: AbortSignal) =>
    request<UserPage>(`/api/users?${new URLSearchParams({
      ...(options.projectId ? { project_id: options.projectId } : {}),
      ...(options.query ? { q: options.query } : {}),
      limit: String(options.limit ?? 50),
      offset: String(options.offset ?? 0),
    })}`, signal),
  projects: (includeArchived = false, signal?: AbortSignal) =>
    request<ProjectView[]>(`/api/projects?include_archived=${includeArchived ? "true" : "false"}`, signal),
  createProject: (body: { organization_id: string; slug: string; name: string; is_public?: boolean }, signal?: AbortSignal) =>
    requestMutation<ProjectView>("/api/projects", "POST", body, signal),
  updateProject: (id: string, body: { slug?: string; name?: string; status?: string; is_public?: boolean }, signal?: AbortSignal) =>
    requestMutation<ProjectView>(`/api/projects/${encodeURIComponent(id)}`, "PATCH", body, signal),
  projectMembers: (id: string, signal?: AbortSignal) =>
    request<ProjectMemberView[]>(`/api/projects/${encodeURIComponent(id)}/members`, signal),
  addProjectMember: (id: string, body: { user_id: string; role: string }, signal?: AbortSignal) =>
    requestMutation<ProjectMemberView>(`/api/projects/${encodeURIComponent(id)}/members`, "POST", body, signal),
  updateProjectMember: (projectId: string, userId: string, role: string, signal?: AbortSignal) =>
    requestMutation<ProjectMemberView>(
      `/api/projects/${encodeURIComponent(projectId)}/members/${encodeURIComponent(userId)}`,
      "PATCH",
      { role },
      signal,
    ),
  removeProjectMember: (projectId: string, userId: string, signal?: AbortSignal) =>
    requestEmpty(
      `/api/projects/${encodeURIComponent(projectId)}/members/${encodeURIComponent(userId)}`,
      "DELETE",
      signal,
    ),
  projectInvitations: (id: string, signal?: AbortSignal) =>
    request<ProjectInvitationView[]>(`/api/projects/${encodeURIComponent(id)}/invitations`, signal),
  createProjectInvitation: (id: string, body: { email: string; role: string; expires_in_days?: number }, signal?: AbortSignal) =>
    requestMutation<ProjectInvitationCreateResult>(
      `/api/projects/${encodeURIComponent(id)}/invitations`,
      "POST",
      body,
      signal,
    ),
  revokeProjectInvitation: (projectId: string, invitationId: string, signal?: AbortSignal) =>
    requestEmpty(
      `/api/projects/${encodeURIComponent(projectId)}/invitations/${encodeURIComponent(invitationId)}`,
      "DELETE",
      signal,
    ),
  resendProjectInvitation: (projectId: string, invitationId: string, signal?: AbortSignal) =>
    requestMutation<ProjectInvitationCreateResult>(
      `/api/projects/${encodeURIComponent(projectId)}/invitations/${encodeURIComponent(invitationId)}/resend`,
      "POST",
      {},
      signal,
    ),
  acceptInvitation: (token: string, signal?: AbortSignal) =>
    requestMutation<ProjectInvitationView>(`/api/auth/invitations/${encodeURIComponent(token)}/accept`, "POST", {}, signal),
  projectAudit: (id: string, options: { limit?: number; offset?: number } = {}, signal?: AbortSignal) =>
    request<AuditEventView[]>(`/api/projects/${encodeURIComponent(id)}/audit?limit=${options.limit ?? 50}&offset=${options.offset ?? 0}`, signal),
  reactionProfileLevels: (projectId: string | null, scope?: string, signal?: AbortSignal) =>
    request<string[]>(workspaceUrl("reaction-profile-levels", scope ?? "", new URLSearchParams(
      !scope && projectId ? { project_id: projectId } : {},
    )), signal),
  reactions: (options: ReactionQueryFilters & Partial<ReactionSort> & { scope?: string; limit?: number; offset?: number; includeTotals?: boolean; totalsOnly?: boolean } = {}, signal?: AbortSignal) => {
    const limit = options.limit ?? 50;
    const offset = options.offset ?? 0;
    if (options.filterExpression || options.hasCompatibilityEndpoints !== undefined
      || options.hasSingleEndpointFallback !== undefined || options.hasDualEndpointFallback !== undefined) {
      const filterExpression = reactionFilterExpression(options);
      return requestJson<LogicalReactionPage>(
        options.scope ? workspaceUrl("reactions", options.scope) : "/api/logical_reaction_query_service/list_logical_reactions",
        {
          ...(!options.scope && { project_id: options.projectId ?? null }),
          profile_level: options.profileLevel,
          topology_id: null,
          reaction_key: null,
          label: null,
          reaction_hash: null,
          reaction_class: null,
          reaction_smarts: null,
          similarity_reaction_smiles: options.similarityReactionSmiles ?? null,
          similarity_metric: options.similarityMetric ?? "tanimoto",
          reactant_mol_block: null,
          product_mol_block: null,
          minimum_activation_gibbs_free_energy_kcal_mol: null,
          maximum_activation_gibbs_free_energy_kcal_mol: null,
          minimum_reaction_gibbs_free_energy_kcal_mol: null,
          maximum_reaction_gibbs_free_energy_kcal_mol: null,
          has_activation_gibbs_free_energy: null,
          has_reaction_gibbs_free_energy: null,
          reactant_product_changed: null,
          created_after: null,
          created_before: null,
          filter_expression: JSON.stringify(filterExpression),
          sort_by: options.sortBy ?? "default",
          sort_direction: options.sortDirection ?? "asc",
          limit,
          offset,
          include_totals: options.includeTotals ?? false,
          totals_only: options.totalsOnly ?? false,
        },
        signal,
      );
    }
    const params = {
        limit: String(limit),
        offset: String(offset),
        include_totals: String(options.includeTotals ?? false),
        totals_only: String(options.totalsOnly ?? false),
        ...(!options.scope && options.projectId ? { project_id: options.projectId } : {}),
        ...(options.topologyId ? { topology_id: options.topologyId } : {}),
        ...(options.profileLevel ? { profile_level: options.profileLevel } : {}),
        ...(options.reactionClass ? { reaction_class: options.reactionClass } : {}),
        ...(options.reactionSmarts ? { reaction_smarts: options.reactionSmarts } : {}),
        ...(options.similarityReactionSmiles ? { similarity_reaction_smiles: options.similarityReactionSmiles } : {}),
        ...(options.similarityMetric ? { similarity_metric: options.similarityMetric } : {}),
        ...(options.reactantMolBlock ? { reactant_mol_block: options.reactantMolBlock } : {}),
        ...(options.productMolBlock ? { product_mol_block: options.productMolBlock } : {}),
        ...(options.minimumActivationGibbsFreeEnergyKcalMol !== undefined ? { minimum_activation_gibbs_free_energy_kcal_mol: String(options.minimumActivationGibbsFreeEnergyKcalMol) } : {}),
        ...(options.maximumActivationGibbsFreeEnergyKcalMol !== undefined ? { maximum_activation_gibbs_free_energy_kcal_mol: String(options.maximumActivationGibbsFreeEnergyKcalMol) } : {}),
        ...(options.minimumReactionGibbsFreeEnergyKcalMol !== undefined ? { minimum_reaction_gibbs_free_energy_kcal_mol: String(options.minimumReactionGibbsFreeEnergyKcalMol) } : {}),
        ...(options.maximumReactionGibbsFreeEnergyKcalMol !== undefined ? { maximum_reaction_gibbs_free_energy_kcal_mol: String(options.maximumReactionGibbsFreeEnergyKcalMol) } : {}),
        ...(options.minimumMappedReactionCount !== undefined ? { minimum_mapped_reaction_count: String(options.minimumMappedReactionCount) } : {}),
        ...(options.maximumMappedReactionCount !== undefined ? { maximum_mapped_reaction_count: String(options.maximumMappedReactionCount) } : {}),
        ...(options.hasActivationGibbsFreeEnergy ? { has_activation_gibbs_free_energy: "true" } : {}),
        ...(options.hasReactionGibbsFreeEnergy ? { has_reaction_gibbs_free_energy: "true" } : {}),
        ...(options.reactantProductChanged !== undefined ? { reactant_product_changed: String(options.reactantProductChanged) } : {}),
        ...(options.sortBy ? { sort_by: options.sortBy } : {}),
        ...(options.sortDirection ? { sort_direction: options.sortDirection } : {}),
    };
    if (options.scope) {
      return requestJson<LogicalReactionPage>(workspaceUrl("reactions", options.scope), params, signal);
    }
    return request<LogicalReactionPage>(`/api/logical-reactions?${new URLSearchParams(params)}`, signal);
  },
  mappedReactionThermodynamics: (id: string, options: { projectId?: string } = {}, signal?: AbortSignal) =>
    request<MappedReactionThermodynamics>(
      `/api/mapped-reactions/${encodeURIComponent(id)}/thermodynamics?${new URLSearchParams(options.projectId ? { project_id: options.projectId } : {})}`,
      signal,
    ),
  mappedReactionThermodynamicStatistics: (options: ReactionQueryFilters = {}, signal?: AbortSignal) =>
    requestJson<MappedReactionThermodynamicStatistics>(
      "/api/mapped-reactions/thermodynamics/statistics",
      reactionAnalyticsPayload(options),
      signal,
    ),
  mappedReactionThermodynamicExport: (options: ReactionQueryFilters = {}, signal?: AbortSignal) =>
    requestCsv(
      "/api/mapped-reactions/thermodynamics/export.csv",
      reactionAnalyticsPayload(options),
      signal,
    ),
  mappedReactionEnergyTimeExport: (options: {
    projectId: string;
    reactionSmarts?: string;
    hasActivationGibbsFreeEnergy?: boolean;
    hasReactionGibbsFreeEnergy?: boolean;
  }, signal?: AbortSignal) => {
    const reactionSmarts = options.reactionSmarts?.trim();
    return requestCsv(
      "/api/mapped-reactions/thermodynamics/export.csv",
      {
        project_id: options.projectId,
        ...(reactionSmarts
          ? {
            filter_expression: JSON.stringify({
              field: "reaction_smarts",
              value: reactionSmarts,
            }),
          }
          : {}),
        ...(options.hasActivationGibbsFreeEnergy
          ? { has_activation_gibbs_free_energy: true }
          : {}),
        ...(options.hasReactionGibbsFreeEnergy
          ? { has_reaction_gibbs_free_energy: true }
          : {}),
      },
      signal,
    );
  },
  createUnitsTsDatasetExport: (projectId: string, signal?: AbortSignal) =>
    requestJson<UnitsTsDatasetExportCreated>(
      "/api/units-ts-datasets",
      { project_id: projectId },
      signal,
    ),
  unitsTsDatasetExportStatus: (jobId: string, signal?: AbortSignal) =>
    request<UnitsTsDatasetExportStatus>(
      `/api/units-ts-datasets/${encodeURIComponent(jobId)}`,
      signal,
    ),
  reaction: (id: string, options: { projectId?: string } = {}, signal?: AbortSignal) =>
    request<LogicalReactionDetail>(
      `/api/logical-reactions/${encodeURIComponent(id)}${options.projectId ? `?project_id=${encodeURIComponent(options.projectId)}` : ""}`,
      signal,
    ),
  mappedReaction: (id: string, options: { projectId?: string } = {}, signal?: AbortSignal) =>
    request<MappedReactionDetail>(
      `/api/mapped-reactions/${encodeURIComponent(id)}${options.projectId ? `?project_id=${encodeURIComponent(options.projectId)}` : ""}`,
      signal,
    ),
  mappedReactions: (options: {
    projectId?: string;
    logicalReactionId?: string;
    topologyId?: string;
    nodeRole?: string;
    minimumActivationGibbsFreeEnergyKcalMol?: number;
    maximumActivationGibbsFreeEnergyKcalMol?: number;
    minimumReactionGibbsFreeEnergyKcalMol?: number;
    maximumReactionGibbsFreeEnergyKcalMol?: number;
    reactantProductChanged?: boolean;
    limit?: number;
    offset?: number;
  } = {}, signal?: AbortSignal) =>
    request<Page<MappedReactionSummary>>(
      `/api/mapped-reactions?${new URLSearchParams({
        limit: String(options.limit ?? 50),
        offset: String(options.offset ?? 0),
        ...(options.projectId ? { project_id: options.projectId } : {}),
        ...(options.logicalReactionId ? { logical_reaction_id: options.logicalReactionId } : {}),
        ...(options.topologyId ? { topology_id: options.topologyId } : {}),
        ...(options.nodeRole ? { node_role: options.nodeRole } : {}),
        ...(options.minimumActivationGibbsFreeEnergyKcalMol !== undefined ? { minimum_activation_gibbs_free_energy_kcal_mol: String(options.minimumActivationGibbsFreeEnergyKcalMol) } : {}),
        ...(options.maximumActivationGibbsFreeEnergyKcalMol !== undefined ? { maximum_activation_gibbs_free_energy_kcal_mol: String(options.maximumActivationGibbsFreeEnergyKcalMol) } : {}),
        ...(options.minimumReactionGibbsFreeEnergyKcalMol !== undefined ? { minimum_reaction_gibbs_free_energy_kcal_mol: String(options.minimumReactionGibbsFreeEnergyKcalMol) } : {}),
        ...(options.maximumReactionGibbsFreeEnergyKcalMol !== undefined ? { maximum_reaction_gibbs_free_energy_kcal_mol: String(options.maximumReactionGibbsFreeEnergyKcalMol) } : {}),
        ...(options.reactantProductChanged !== undefined ? { reactant_product_changed: String(options.reactantProductChanged) } : {}),
      })}`,
      signal,
    ),
  transitionStateInferences: (options: {
    projectId?: string;
    artifactIngestionId?: string;
    parseRevisionId?: string;
    status?: string;
    logicalReactionId?: string;
    mappedReactionId?: string;
    calculationFrameId?: string;
    minimumImaginaryFrequencyCm1?: number;
    maximumImaginaryFrequencyCm1?: number;
    reactantProductChanged?: boolean;
    limit?: number;
    offset?: number;
  } = {}, signal?: AbortSignal) =>
    requestJson<Page<TransitionStateInferenceSummary>>(
      "/api/transition_state_inference_query_service/list_transition_state_inferences",
      {
        project_id: options.projectId ?? null,
        artifact_ingestion_id: options.artifactIngestionId ?? null,
        parse_revision_id: options.parseRevisionId ?? null,
        status: options.status ?? null,
        logical_reaction_id: options.logicalReactionId ?? null,
        mapped_reaction_id: options.mappedReactionId ?? null,
        calculation_frame_id: options.calculationFrameId ?? null,
        minimum_imaginary_frequency_cm1: options.minimumImaginaryFrequencyCm1 ?? null,
        maximum_imaginary_frequency_cm1: options.maximumImaginaryFrequencyCm1 ?? null,
        reactant_product_changed: options.reactantProductChanged ?? null,
        limit: options.limit ?? 50,
        offset: options.offset ?? 0,
      },
      signal,
    ),
  parseRevisions: (options: {
    projectId?: string;
    artifactFileId?: string;
    status?: string;
    sourceFormat?: string;
    newestFirst?: boolean;
    includeProtocols?: boolean;
    limit?: number;
    offset?: number;
  } = {}, signal?: AbortSignal) =>
    requestJson<ParseRevisionPage>(
      "/api/parse_revision_query_service/list_parse_revisions",
      {
        project_id: options.projectId ?? null,
        artifact_file_id: options.artifactFileId ?? null,
        status: options.status ?? null,
        source_format: options.sourceFormat ?? null,
        newest_first: options.newestFirst ?? false,
        include_protocols: options.includeProtocols ?? false,
        limit: options.limit ?? 50,
        offset: options.offset ?? 0,
      },
      signal,
    ),
  reactionEnergyProfile: (
    id: string,
    options: { projectId?: string; energyKind?: string; referenceNodeId?: string } = {},
    signal?: AbortSignal,
  ) =>
    request<ReactionEnergyProfile>(
      `/api/mapped-reactions/${encodeURIComponent(id)}/energy-profile?${new URLSearchParams({
        ...(options.projectId ? { project_id: options.projectId } : {}),
        ...(options.energyKind ? { energy_kind: options.energyKind } : {}),
        ...(options.referenceNodeId ? { reference_node_id: options.referenceNodeId } : {}),
      })}`,
      signal,
    ),
  frames: (options: { projectId?: string; artifactFileId?: string; geometryId?: string; limit?: number; offset?: number } = {}, signal?: AbortSignal) =>
    request<Page<CalculationFrameSummary>>(
      `/api/calculation-frames?${new URLSearchParams({ limit: String(options.limit ?? 50), offset: String(options.offset ?? 0), ...(options.projectId ? { project_id: options.projectId } : {}), ...(options.artifactFileId ? { artifact_file_id: options.artifactFileId } : {}), ...(options.geometryId ? { geometry_id: options.geometryId } : {}) })}`,
      signal,
    ),
  frame: (id: string, options: { projectId?: string } = {}, signal?: AbortSignal) =>
    request<CalculationFrameDetail>(
      `/api/calculation-frames/${encodeURIComponent(id)}${options.projectId ? `?project_id=${encodeURIComponent(options.projectId)}` : ""}`,
      signal,
    ),
  scientificArrayPreview: (id: string, options: { maxElements?: number; projectId?: string } = {}, signal?: AbortSignal) =>
    request<ScientificArrayPreview>(
      `/api/scientific-arrays/${encodeURIComponent(id)}/preview?${new URLSearchParams({
        max_elements: String(options.maxElements ?? 512),
        ...(options.projectId ? { project_id: options.projectId } : {}),
      })}`,
      signal,
    ),
  artifacts: (options: Partial<ArtifactSort & ArtifactFilterValues> & { scope?: string; projectId?: string; limit?: number; offset?: number; cursor?: string } = {}, signal?: AbortSignal) => {
    const params = {
        limit: String(options.limit ?? 50),
        offset: String(options.offset ?? 0),
        ...(options.artifactId ? { artifact_id: options.artifactId } : {}),
        ...(options.artifactKind ? { artifact_kind: options.artifactKind } : {}),
        ...(options.contentSha256 ? { content_sha256: options.contentSha256 } : {}),
        ...(options.originalFilenameContains ? { original_filename_contains: options.originalFilenameContains } : {}),
        ...(!options.scope && options.projectId ? { project_id: options.projectId } : {}),
        ...(options.storageStatus ? { storage_status: options.storageStatus } : {}),
        ...(options.ingestionStatus ? { ingestion_status: options.ingestionStatus } : {}),
        ...(!options.scope && options.cursor !== undefined ? { cursor: options.cursor } : {}),
        ...(options.sortBy ? { sort_by: options.sortBy } : {}),
        ...(options.sortDirection ? { sort_direction: options.sortDirection } : {}),
    };
    if (options.scope) {
      return requestJson<Page<ArtifactSummary> & { sources: Record<string, WorkspaceSource[]> }>(
        workspaceUrl("artifacts", options.scope), params, signal,
      ).then(({ items, page, sources }) => ({
        page, items: items.map(item => ({ ...item, sources: sources[item.content_sha256] })),
      }));
    }
    return request<Page<ArtifactSummary>>(`/api/artifacts?${new URLSearchParams(params)}`, signal);
  },
  artifact: (id: string, options: { projectId?: string } = {}, signal?: AbortSignal) =>
    request<ArtifactSummary>(
      `/api/artifacts/${encodeURIComponent(id)}${options.projectId ? `?project_id=${encodeURIComponent(options.projectId)}` : ""}`,
      signal,
    ),
  updateArtifactNotes: (id: string, notes: string | null, signal?: AbortSignal) =>
    requestMutation<ArtifactSummary>(
      "/api/artifacts/" + encodeURIComponent(id),
      "PATCH",
      { notes },
      signal,
    ),
  geometries: (
    options: GeometryQueryFilters & Partial<GeometrySort> & { scope?: string; limit?: number; offset?: number } = {},
    signal?: AbortSignal,
  ) =>
    requestJson<Page<GeometrySummary>>(
      options.scope ? workspaceUrl("geometries", options.scope) : "/api/geometry_query_service/list_geometries",
      {
        project_id: options.scope ? undefined : options.projectId ?? null,
        topology_id: options.filterExpression ? null : options.topologyId ?? null,
        geometry_hash: options.geometryHash ?? null,
        internal_coordinate_hash: options.internalCoordinateHash ?? null,
        canonicalization_version: options.canonicalizationVersion ?? null,
        topology_derivation_id: options.topologyDerivationId ?? null,
        reaction_node_role: options.reactionNodeRole ?? null,
        topology_smiles: options.topologySmiles ?? null,
        topology_mol_block: options.topologyMolBlock ?? null,
        topology_smarts: options.topologySmarts ?? null,
        similarity_smiles: options.similaritySmiles ?? null,
        similarity_metric: options.similarityMetric ?? "tanimoto",
        thermodynamic_only: options.thermodynamicOnly ?? false,
        imaginary_frequency_status: options.imaginaryFrequencyStatus ?? null,
        minimum_atom_count: options.minimumAtomCount ?? null,
        maximum_atom_count: options.maximumAtomCount ?? null,
        filter_expression: geometryFilterExpression(options),
        sort_by: options.sortBy ?? "default",
        sort_direction: options.sortDirection ?? "asc",
        limit: options.limit ?? 50,
        offset: options.offset ?? 0,
      },
      signal,
    ),
  geometry: (id: string, options: { projectId?: string } = {}, signal?: AbortSignal) =>
    requestJson<GeometryDetail | null>(
      "/api/geometry_query_service/get_geometry",
      { geometry_id: id, project_id: options.projectId ?? null },
      signal,
    ),
  topologies: (options: import("./topologyQuery").TopologyRequest, signal?: AbortSignal) => {
    const { scope, filterExpression, ...body } = options;
    return requestJson<Page<TopologyCatalogItem>>(workspaceUrl("topologies", scope ?? ""), {
      ...body, filter_expression: filterExpression && JSON.stringify(filterExpression),
    }, signal);
  },
  topology: (id: string, options: { projectId?: string } = {}, signal?: AbortSignal) =>
    requestJson<MolecularTopologyDetail | null>(
      "/api/molecular_topology_detail_query_service/get_topology",
      { topology_id: id, project_id: options.projectId ?? null },
      signal,
    ),
  artifactPreview: (id: string, options: { projectId?: string } = {}, signal?: AbortSignal) =>
    request<ArtifactPreview>(
      `/api/artifacts/${encodeURIComponent(id)}/preview?${new URLSearchParams({
        max_bytes: "131072",
        ...(options.projectId ? { project_id: options.projectId } : {}),
      })}`,
      signal,
    ),
  submitArtifactBatchDownload,
  reparseArtifact: (id: string, signal?: AbortSignal) =>
    requestMutation<ArtifactUploadAccepted>(
      `/api/artifacts/${encodeURIComponent(id)}/reparse`,
      "POST",
      undefined,
      signal,
    ),
  deleteArtifact: (id: string, signal?: AbortSignal) =>
    requestEmpty(`/api/artifacts/${encodeURIComponent(id)}`, "DELETE", signal),
  ...uploadApi,
};

async function getDepictionMolfile(path: string, projectId?: string, signal?: AbortSignal): Promise<string> {
  const query = projectId ? `?project_id=${encodeURIComponent(projectId)}` : "";
  const response = await fetch(apiUrl(`/api/depictions/${path}.mol${query}`), {
    headers: { accept: "text/plain" }, credentials: "include", signal,
  });
  await checkResponse(response);
  return response.text();
}

export function getTopologyMolfile(topologyId: string, projectId?: string, signal?: AbortSignal): Promise<string> {
  return getDepictionMolfile(`topology/${encodeURIComponent(topologyId)}`, projectId, signal);
}

const get3DMolfile = shareMolfileRequests(getDepictionMolfile);

export function getGeometryMolfile(geometryId: string, projectId?: string, signal?: AbortSignal): Promise<string> {
  return get3DMolfile(`geometry/${encodeURIComponent(geometryId)}`, projectId, signal);
}

export function getTransitionStateAnchorMolfile(
  frameId: string,
  anchor: "negative" | "center" | "positive",
  projectId?: string,
  signal?: AbortSignal,
): Promise<string> {
  return get3DMolfile(
    `calculation-frame/${encodeURIComponent(frameId)}/transition-state/${anchor}`, projectId, signal,
  );
}

export function transitionStateModeDofAnimationUrl(frameId: string, projectId?: string): string {
  const query = projectId ? `?project_id=${encodeURIComponent(projectId)}` : "";
  return apiUrl(`/api/depictions/calculation-frame/${encodeURIComponent(frameId)}/transition-state.svg${query}`);
}

export function geometryDepictionUrl(geometryId: string, projectId?: string): string {
  const query = projectId ? `?project_id=${encodeURIComponent(projectId)}` : "";
  return apiUrl(`/api/depictions/geometry/${encodeURIComponent(geometryId)}.svg${query}`);
}

export function reactionDepictionUrl(reactionSmiles: string): string {
  const query = new URLSearchParams({ reaction_smiles: reactionSmiles });
  return apiUrl(`/api/depictions/reaction.svg?${query.toString()}`);
}
