import type { StructureExpression, StructureFieldOption } from "./structureQuery";
import { ui } from "@/i18n";
export type GeometryQueryField =
  | "topology_id"
  | "geometry_hash"
  | "internal_coordinate_hash"
  | "canonicalization_version"
  | "topology_derivation_id"
  | "reaction_node_role"
  | "topology_smiles"
  | "topology_mol_block"
  | "topology_smarts"
  | "thermodynamic_only"
  | "imaginary_frequency_status"
  | "minimum_atom_count"
  | "maximum_atom_count";

export type GeometryImaginaryFrequencyStatus = "present" | "absent" | "unavailable" | "transition_state";

export const GEOMETRY_SORT_FIELDS = [
  "default", "similarity", "created_at", "atom_count", "calculation_count",
] as const;

export type GeometrySortBy = typeof GEOMETRY_SORT_FIELDS[number];

export interface GeometrySort {
  sortBy: GeometrySortBy;
  sortDirection: "asc" | "desc";
}

export interface GeometryQueryFilters {
  projectId?: string;
  topologyId?: string;
  geometryHash?: string;
  internalCoordinateHash?: string;
  canonicalizationVersion?: string;
  topologyDerivationId?: string;
  reactionNodeRole?: string;
  topologySmiles?: string;
  topologyMolBlock?: string;
  topologySmarts?: string;
  similaritySmiles?: string;
  similarityMetric?: "tanimoto" | "dice";
  thermodynamicOnly?: boolean;
  imaginaryFrequencyStatus?: GeometryImaginaryFrequencyStatus;
  minimumAtomCount?: number;
  maximumAtomCount?: number;
  filterExpression?: GeometryQueryExpression;
}

export type GeometryQueryExpression = StructureExpression<GeometryQueryField>;
export type GeometryQueryFieldOption = StructureFieldOption<GeometryQueryField>;

export const geometryQueryFieldOptions: GeometryQueryFieldOption[] = [
  { value: "topology_id", get label() { return ui("topologyId"); }, kind: "text" },
  { value: "geometry_hash", get label() { return ui("geometryHash"); }, kind: "text" },
  { value: "internal_coordinate_hash", get label() { return ui("internalCoordinateHash"); }, kind: "text" },
  { value: "canonicalization_version", get label() { return ui("normalizationVersion"); }, kind: "text" },
  { value: "topology_derivation_id", get label() { return ui("topologyDerivationId"); }, kind: "text" },
  { value: "reaction_node_role", get label() { return ui("reactionNodeRole"); }, kind: "text" },
  { value: "topology_smiles", get label() { return ui("topologySmiles"); }, kind: "smiles" },
  { value: "topology_mol_block", get label() { return ui("topologyMolBlock"); }, kind: "mol_block" },
  { value: "topology_smarts", get label() { return ui("topologySmarts"); }, kind: "smarts" },
  { value: "thermodynamic_only", get label() { return ui("thermodynamicData"); }, kind: "boolean" },
  { value: "imaginary_frequency_status", get label() { return ui("imaginaryFrequencyStatus"); }, kind: "status" },
  { value: "minimum_atom_count", get label() { return ui("minimumAtomCount"); }, kind: "integer", min: 1 },
  { value: "maximum_atom_count", get label() { return ui("maximumAtomCount"); }, kind: "integer", min: 1 },
];
