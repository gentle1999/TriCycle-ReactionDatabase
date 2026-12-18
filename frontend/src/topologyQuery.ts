import { stringifyQuery, type LocationQuery, type LocationQueryRaw } from "vue-router";

import { QUERY_BUDGET, decodeFilter, encodeFilter } from "./catalogFilterUrl";
import { ui } from "./i18n";
import { validStructureNumber, type StructureExpression, type StructureFieldOption } from "./structureQuery";
import { crossProjectScope } from "./browseScope";

export const topologySortFields = {
  created_at: "created",
  geometry_count: "topologyGeometryCount",
  conformer_count: "topologyConformerCount",
  thermodynamic_geometry_count: "topologyThermoGeometryCount",
  hill_formula: "hillFormula",
  atom_count: "atomCount",
  heavy_atom_count: "heavyAtomCount",
  formal_charge: "formalCharge",
  similarity: "similarity",
} as const;
export type TopologySort = keyof typeof topologySortFields;

export const topologyModes = {
  term: "topologyTextSearch",
  exact_smiles: "exactSmiles",
  smarts: "topologySubstructure",
  similarity_smiles: "topologySimilarity",
} as const;

const descriptorRanges = [
  ["molecular_weight", "molecularWeight", 0, "any"],
  ["logp", "topologyLogP", undefined, "any"],
  ["tpsa", "topologyTpsa", 0, "any"],
  ["ring_count", "rings", 0, 1],
  ["hba_count", "topologyHba", 0, 1],
  ["hbd_count", "topologyHbd", 0, 1],
] as const;

const topologyRanges = [
  ["geometry_count", "topologyGeometryCount", 0, 1],
  ["conformer_count", "topologyConformerCount", 0, 1],
  ["thermodynamic_geometry_count", "topologyThermoGeometryCount", 0, 1],
  ...descriptorRanges,
] as const;
type RangeName = typeof topologyRanges[number][0];
type Field = keyof typeof topologyModes | `${"minimum" | "maximum"}_${RangeName}`
  | "formula_hill_formula" | "formal_charge" | "atom_count" | "heavy_atom_count"
  | "stereo_status" | "sanitization_status" | "scaffold_smiles"
  | "minimum_similarity" | "similarity_metric" | "minimum_substructure_matches" | "match_chirality";
type TopologyField = Exclude<Field, "similarity_smiles" | "minimum_similarity" | "similarity_metric"
  | "minimum_substructure_matches" | "match_chirality"> | "mol_block" | "topology_id";
export type TopologyExpression = StructureExpression<TopologyField>;
export type TopologyFilters = Partial<Record<Field, string>> & { filterExpression?: TopologyExpression };

export const topologyFieldOptions: StructureFieldOption<TopologyField>[] = [
  { value: "exact_smiles", get label() { return ui("exactSmiles"); }, kind: "smiles" },
  { value: "smarts", get label() { return ui("topologySubstructure"); }, kind: "smarts" },
  { value: "mol_block", get label() { return ui("topologyMolBlock"); }, kind: "mol_block" },
  { value: "scaffold_smiles", get label() { return ui("scaffoldSmiles"); }, kind: "smiles" },
  { value: "term", get label() { return ui("topologyTextSearch"); }, kind: "text" },
  { value: "topology_id", get label() { return ui("topologyId"); }, kind: "text" },
  { value: "formula_hill_formula", get label() { return ui("hillFormula"); }, kind: "text" },
  { value: "formal_charge", get label() { return ui("formalCharge"); }, kind: "integer" },
  { value: "atom_count", get label() { return ui("atomCount"); }, kind: "integer", min: 1 },
  { value: "heavy_atom_count", get label() { return ui("heavyAtomCount"); }, kind: "integer", min: 0 },
  { value: "stereo_status", get label() { return ui("stereochemistry"); }, kind: "choice",
    choices: ["assigned", "unassigned", "ambiguous", "conflict", "unknown"] },
  { value: "sanitization_status", get label() { return ui("sanitizationStatus"); }, kind: "choice",
    choices: ["sanitized", "failed"] },
  ...topologyRanges.flatMap(([name, label, min, step]) =>
    (["minimum", "maximum"] as const).map((bound): StructureFieldOption<TopologyField> => ({
      value: `${bound}_${name}`, kind: step === 1 ? "integer" : "number", min,
      get label() { return ui(bound === "minimum" ? "topologyMinimum" : "topologyMaximum", ui(label)); },
    }))),
];

export function validateTopologyExpression(expression: TopologyExpression): string {
  if (expression.operator === "and") {
    for (const [name] of topologyRanges) {
      const bounds = (field: string) => expression.conditions
        .filter(c => !c.negated && c.field === field).map(c => Number(c.value));
      if (Math.max(...bounds("minimum_" + name)) > Math.min(...bounds("maximum_" + name))) {
        return ui("invalidTopologyRange");
      }
    }
  }
  return "";
}

function isTopologyExpression(raw: object): raw is TopologyExpression {
  if (!("operator" in raw) || (raw.operator !== "and" && raw.operator !== "or")
      || !("conditions" in raw) || !Array.isArray(raw.conditions)
      || !raw.conditions.length || raw.conditions.length > 32) return false;
  return raw.conditions.every(item => {
    if (!item || typeof item !== "object" || ("negated" in item && typeof item.negated !== "boolean")) return false;
    const option = topologyFieldOptions.find(o => o.value === item.field);
    if (!option) return false;
    if (option.kind === "integer" || option.kind === "number") return validStructureNumber(option, item.value);
    return typeof item.value === "string" && item.value.trim() && (!option.choices || option.choices.includes(item.value));
  });
}

// Old URLs combined quick selectors and fixed fields. Keep their original
// request until the user submits a replacement, and let them edit the fields.
export function topologyAdvancedExpression(filters: TopologyFilters): TopologyExpression | undefined {
  if (filters.filterExpression) return filters.filterExpression;
  const conditions: TopologyExpression["conditions"] = [];
  for (const option of topologyFieldOptions) {
    const field = option.value;
    if (field in topologyModes || field === "mol_block" || field === "topology_id") continue;
    const value = filters[field];
    if (value) conditions.push({ field, value: ["integer", "number"].includes(option.kind) ? Number(value) : value });
  }
  return conditions.length ? { operator: "and", conditions } : undefined;
}

export type TopologyRequest = TopologyFilters & {
  scope?: string;
  project_id?: string;
  thermodynamic_only: boolean;
  sort_by: TopologySort;
  sort_direction: "asc" | "desc";
  limit: number;
  offset: number;
};

const fields = new Set([
  ...Object.keys(topologyModes), "formula_hill_formula", "formal_charge", "atom_count",
  "heavy_atom_count", "stereo_status", "sanitization_status", "scaffold_smiles",
  "minimum_similarity", "similarity_metric", "minimum_substructure_matches", "match_chirality",
  ...descriptorRanges.flatMap(([key]) => ["minimum_" + key, "maximum_" + key]),
]);

export function topologyFilters(query: LocationQuery): TopologyFilters {
  const result: TopologyFilters = {};
  for (const field of fields) {
    const value = query["topo_" + field];
    if (typeof value === "string" && value.trim()) result[field as Field] = value.trim();
  }
  return result;
}

export function topologyFilterQuery(filters: TopologyFilters): LocationQueryRaw {
  const result: LocationQueryRaw = {};
  for (const [field, raw] of Object.entries(filters)) {
    const value = String(raw ?? "").trim();
    if (fields.has(field) && value) result["topo_" + field] = value;
  }
  return result;
}

const fragment = "#topo_filter=";

export function readTopologySearch(query: LocationQuery, hash: string): TopologyFilters | null {
  const inHash = hash.startsWith(fragment);
  const flat = topologyFilters(query);
  if (!inHash && query.topo_filter === undefined) return flat;
  if (Object.keys(flat).length || (inHash && query.topo_filter !== undefined)) return null;
  const decoded = decodeFilter(inHash ? hash.slice(fragment.length) : query.topo_filter);
  if (!decoded || typeof decoded !== "object" || Array.isArray(decoded)) return null;
  if (isTopologyExpression(decoded)) return { filterExpression: decoded };
  if (!inHash) return null;
  const filters = topologyFilters(decoded as LocationQuery);
  const count = Object.keys(filters).length;
  return count && count === Object.keys(decoded).length ? filters : null;
}

export function topologyLocation(base: LocationQueryRaw, filters: TopologyFilters) {
  const parameters = filters.filterExpression
    ? { topo_filter: encodeFilter(filters.filterExpression) }
    : topologyFilterQuery(filters);
  const query = { ...base, ...parameters };
  return stringifyQuery(query).length <= QUERY_BUDGET
    ? { query, hash: "" }
    : { query: base, hash: fragment + (parameters.topo_filter ?? encodeFilter(parameters)) };
}

// Detail pages carry the record owner as well as the original catalog scope.
export function topologyCatalogQuery(query: LocationQuery): LocationQueryRaw {
  return {
    scope: query.scope,
    project_id: crossProjectScope(query.scope) ? undefined : query.project_id,
    page: query.page,
    sort_by: query.sort_by,
    sort_direction: query.sort_direction,
    topo_thermo: query.topo_thermo,
    topo_filter: query.topo_filter,
    ...topologyFilterQuery(topologyFilters(query)),
  };
}
