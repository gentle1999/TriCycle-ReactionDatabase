import { ui } from "@/i18n";
import { deflateSync, inflateSync } from "fflate";
import { stringifyQuery, type LocationQuery, type LocationQueryRaw } from "vue-router";

import { geometryQueryFieldOptions, type GeometryQueryExpression } from "./geometryQuery";
import { reactionQueryFieldOptions, type ReactionQueryExpression, type ReactionQueryFilters } from "./reactionQuery";
import { withoutAccessState } from "./routeAccessState";

type FilterRoute = { path: string; query: LocationQuery; hash: string };
type Expression = ReactionQueryExpression | GeometryQueryExpression;

// Leave room for the origin, detail paths, pagination and proxy request-line limits.
export const QUERY_BUDGET = 4096;
const MAX_FILTER_BYTES = 64 * 1024;
const PREFIX = "z1.";
export const invalidFilterMessage = () => ui("invalidAdvancedQuery");

export function filterTooLarge(expression: object): boolean {
  return new TextEncoder().encode(JSON.stringify(expression)).length > MAX_FILTER_BYTES;
}

export function encodeFilter(expression: object): string {
  const compressed = deflateSync(new TextEncoder().encode(JSON.stringify(expression)));
  const binary = Array.from(compressed, byte => String.fromCharCode(byte)).join("");
  return PREFIX + btoa(binary).replaceAll("+", "-").replaceAll("/", "_").replace(/=+$/, "");
}

export function decodeFilter(token: unknown): unknown {
  if (typeof token !== "string" || token.length > 2 * MAX_FILTER_BYTES || !token.startsWith(PREFIX)) return null;
  const encoded = token.slice(PREFIX.length);
  if (!/^[\w-]+$/.test(encoded)) return null;
  try {
    const binary = atob(encoded.replaceAll("-", "+").replaceAll("_", "/"));
    const compressed = Uint8Array.from(binary, char => char.charCodeAt(0));
    const bytes = inflateSync(compressed, { out: new Uint8Array(MAX_FILTER_BYTES + 1) });
    if (bytes.length > MAX_FILTER_BYTES) return null;
    return JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
  } catch {
    return null;
  }
}

function validCondition(condition: unknown, geometry: boolean): boolean {
  if (!condition || typeof condition !== "object" || !("field" in condition) || !("value" in condition)) return false;
  if ("negated" in condition && typeof condition.negated !== "boolean") return false;
  const options = geometry ? geometryQueryFieldOptions : reactionQueryFieldOptions;
  const kind = options.find(option => option.value === condition.field)?.kind;
  const value = condition.value;
  switch (kind) {
    case undefined: return false;
    case "boolean": return geometry ? value === true : typeof value === "boolean";
    case "integer": return Number.isSafeInteger(value) && Number(value) > 0;
    case "number": return Number.isFinite(value);
    case "datetime": return typeof value === "string" && Number.isFinite(Date.parse(value));
    case "status": return typeof value === "string" && ["present", "absent", "unavailable", "transition_state"].includes(value);
    default: return typeof value === "string" && value.trim().length > 0;
  }
}

// undefined means no filter. null means the URL was damaged or uses an unsupported schema.
export function readFilter(route: FilterRoute, catalog: "geometry", prefix?: string): GeometryQueryExpression | undefined | null;
export function readFilter(route: FilterRoute, catalog: "reaction"): ReactionQueryExpression | undefined | null;
export function readFilter(route: FilterRoute, catalog: "geometry" | "reaction", prefix = ""): Expression | undefined | null {
  const key = prefix + "filter";
  const marker = "#" + key + "=";
  const fragment = route.hash.startsWith(marker) ? route.hash.slice(marker.length) : undefined;
  if (fragment !== undefined && route.query[key] !== undefined) return null;
  const token = fragment ?? route.query[key];
  if (token === undefined) return undefined;
  const data = decodeFilter(token);
  if (!data || typeof data !== "object" || !("operator" in data) || !("conditions" in data)) return null;
  if ((data.operator !== "and" && data.operator !== "or") || !Array.isArray(data.conditions)
    || !data.conditions.length || !data.conditions.every((item: unknown) => validCondition(item, catalog === "geometry"))) return null;
  return { operator: data.operator, conditions: data.conditions };
}

export function filterLocation(route: FilterRoute, changes: LocationQueryRaw, expression?: Expression, prefix = "") {
  const key = prefix + "filter";
  const marker = "#" + key + "=";
  const query: LocationQueryRaw = { ...withoutAccessState(route.query), ...changes, [prefix + "page"]: undefined, [key]: undefined };
  let hash = route.hash.startsWith(marker) ? "" : route.hash;
  if (expression) {
    const token = encodeFilter(expression);
    query[key] = token;
    if (route.path.length + 1 + stringifyQuery(query).length > QUERY_BUDGET) {
      delete query[key];
      hash = marker + token;
    }
  }
  return { query, hash };
}

const toggles = {
  hasActivationGibbsFreeEnergy: "has_activation_gibbs_free_energy",
  hasReactionGibbsFreeEnergy: "has_reaction_gibbs_free_energy",
  reactantProductChanged: "reactant_product_changed",
  hasCompatibilityEndpoints: "has_compatibility_endpoints",
  hasSingleEndpointFallback: "has_single_endpoint_fallback",
  hasDualEndpointFallback: "has_dual_endpoint_fallback",
} as const;
const counts = {
  minimumMappedReactionCount: "minimum_mapped_reaction_count",
  maximumMappedReactionCount: "maximum_mapped_reaction_count",
} as const;

export function reactionControls(query: LocationQuery): ReactionQueryFilters {
  const result: ReactionQueryFilters = {};
  if (typeof query.profile_level === "string" && query.profile_level) result.profileLevel = query.profile_level;
  for (const key of Object.keys(toggles) as Array<keyof typeof toggles>) {
    const value = query[toggles[key]];
    if (value === "1" || value === "0") result[key] = value === "1";
  }
  for (const key of Object.keys(counts) as Array<keyof typeof counts>) {
    const value = query[counts[key]];
    if (typeof value === "string" && /^\d+$/.test(value) && Number.isSafeInteger(Number(value))) result[key] = Number(value);
  }
  return result;
}

export function reactionControlQuery(filters: ReactionQueryFilters): LocationQueryRaw {
  const query: LocationQueryRaw = { profile_level: filters.profileLevel };
  for (const key of Object.keys(toggles) as Array<keyof typeof toggles>) {
    const value = filters[key];
    query[toggles[key]] = value === undefined ? undefined : value ? "1" : "0";
  }
  for (const key of Object.keys(counts) as Array<keyof typeof counts>) query[counts[key]] = filters[key];
  return query;
}

export function withoutCatalogFilters(query: LocationQuery): LocationQueryRaw {
  const result = withoutAccessState(query);
  for (const key of Object.keys(result)) {
    if (key.startsWith("topo_") || key.startsWith("geometry_")) delete result[key];
  }
  for (const key of ["filter", "thermo", "profile_level", "reaction_smarts", "similarity_reaction_smiles", "topology",
    ...Object.values(toggles), ...Object.values(counts)]) delete result[key];
  return result;
}
