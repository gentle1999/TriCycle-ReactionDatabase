import { ui } from "@/i18n";

// A drawable [4+2] example. Only submitted when a user applies the edited query.
export const REACTION_QUERY_EXAMPLE = "C=C.C=CC=C>>C1=CCCCC1";

export type ReactionQueryField =
  | "has_compatibility_endpoints"
  | "has_single_endpoint_fallback"
  | "has_dual_endpoint_fallback"
  | "topology_id"
  | "reaction_key"
  | "label"
  | "reaction_hash"
  | "reaction_class"
  | "smarts"
  | "reactant_smarts"
  | "product_smarts"
  | "reaction_smarts"
  | "rxn_smarts"
  | "reactant_mol_block"
  | "product_mol_block"
  | "minimum_activation_gibbs_free_energy_kcal_mol"
  | "maximum_activation_gibbs_free_energy_kcal_mol"
  | "minimum_reaction_gibbs_free_energy_kcal_mol"
  | "maximum_reaction_gibbs_free_energy_kcal_mol"
  | "has_activation_gibbs_free_energy"
  | "has_reaction_gibbs_free_energy"
  | "minimum_mapped_reaction_count"
  | "maximum_mapped_reaction_count"
  | "reactant_product_changed"
  | "created_after"
  | "created_before";

export type ReactionQueryLogicalOperator = "and" | "or";

export const REACTION_SORT_FIELDS = [
  { value: "created_at", get label() { return ui("created"); } },
  { value: "reactants", get label() { return ui("reactantLabel"); } },
  { value: "reaction_key", get label() { return ui("reactionKey"); } },
  { value: "reaction_class", get label() { return ui("reactionClass"); } },
  { value: "minimum_activation_gibbs_free_energy", get label() { return ui("minimumActivationEnergy"); } },
  { value: "minimum_reaction_gibbs_free_energy", get label() { return ui("minimumReactionEnergy"); } },
] as const;

export type ReactionSortBy = typeof REACTION_SORT_FIELDS[number]["value"] | "similarity";

export interface ReactionSort {
  sortBy: ReactionSortBy;
  sortDirection: "asc" | "desc";
}

/**
 * Reaction structure fields are evaluated on MappedReaction rows; the
 * reaction catalog only groups those matches back into LogicalReaction paths.
 */
export interface ReactionQueryFilters {
  profileLevel?: string;
  hasCompatibilityEndpoints?: boolean;
  hasSingleEndpointFallback?: boolean;
  hasDualEndpointFallback?: boolean;
  projectId?: string;
  topologyId?: string;
  reactionKey?: string;
  label?: string;
  reactionHash?: string;
  reactionClass?: string;
  reactionSmarts?: string;
  similarityReactionSmiles?: string;
  similarityMetric?: "tanimoto" | "dice";
  reactantMolBlock?: string;
  productMolBlock?: string;
  minimumActivationGibbsFreeEnergyKcalMol?: number;
  maximumActivationGibbsFreeEnergyKcalMol?: number;
  minimumReactionGibbsFreeEnergyKcalMol?: number;
  maximumReactionGibbsFreeEnergyKcalMol?: number;
  minimumMappedReactionCount?: number;
  maximumMappedReactionCount?: number;
  hasActivationGibbsFreeEnergy?: boolean;
  hasReactionGibbsFreeEnergy?: boolean;
  reactantProductChanged?: boolean;
  createdAfter?: string;
  createdBefore?: string;
  filterExpression?: ReactionQueryExpression;
}

export interface ReactionQueryExpressionCondition {
  field: ReactionQueryField;
  value: string | number | boolean;
  negated?: boolean;
}

export interface ReactionQueryExpression {
  operator: ReactionQueryLogicalOperator;
  conditions: Array<ReactionQueryExpressionCondition | ReactionQueryExpression>;
}

export interface ReactionQueryCondition {
  id: number;
  field: ReactionQueryField;
  value: string;
  reactantSmiles: string;
  productSmiles: string;
  molfile: string;
  negated: boolean;
}

export interface ReactionQueryFieldOption {
  value: ReactionQueryField;
  label: string;
  kind: "text" | "smarts" | "number" | "datetime" | "class" | "boolean" | "reaction" | "mol_block";
}

export const reactionQueryFieldOptions: ReactionQueryFieldOption[] = [
  { value: "has_compatibility_endpoints", get label() { return ui("hasFallbackEndpoints"); }, kind: "boolean" },
  { value: "has_single_endpoint_fallback", get label() { return ui("hasSingleEndFallbackInference"); }, kind: "boolean" },
  { value: "has_dual_endpoint_fallback", get label() { return ui("hasDualEndFallbackInference"); }, kind: "boolean" },
  { value: "topology_id", get label() { return ui("topologyId"); }, kind: "text" },
  { value: "reaction_key", get label() { return ui("reactionKey"); }, kind: "text" },
  { value: "label", get label() { return ui("reactionName"); }, kind: "text" },
  { value: "reaction_hash", get label() { return ui("reactionHash"); }, kind: "text" },
  { value: "reaction_class", get label() { return ui("reactionClass"); }, kind: "class" },
  { value: "reactant_smarts", get label() { return ui("mappedReactantSmarts"); }, kind: "smarts" },
  { value: "product_smarts", get label() { return ui("mappedProductSmarts"); }, kind: "smarts" },
  { value: "rxn_smarts", get label() { return ui("mappedRxnSmilesSmarts"); }, kind: "reaction" },
  { value: "reactant_mol_block", get label() { return ui("mappedReactantStructure"); }, kind: "mol_block" },
  { value: "product_mol_block", get label() { return ui("mappedProductStructure"); }, kind: "mol_block" },
  { value: "minimum_activation_gibbs_free_energy_kcal_mol", get label() { return ui("minActivationKcal"); }, kind: "number" },
  { value: "maximum_activation_gibbs_free_energy_kcal_mol", get label() { return ui("maxActivationKcal"); }, kind: "number" },
  { value: "minimum_reaction_gibbs_free_energy_kcal_mol", get label() { return ui("minimumReactionFreeEnergyKcalMol"); }, kind: "number" },
  { value: "maximum_reaction_gibbs_free_energy_kcal_mol", get label() { return ui("maximumReactionFreeEnergyKcalMol"); }, kind: "number" },
  { value: "has_activation_gibbs_free_energy", get label() { return ui("activationEnergyAvailable"); }, kind: "boolean" },
  { value: "has_reaction_gibbs_free_energy", get label() { return ui("reactionEnergyAvailable"); }, kind: "boolean" },
  { value: "minimum_mapped_reaction_count", get label() { return ui("minimumMappedReactions"); }, kind: "number" },
  { value: "maximum_mapped_reaction_count", get label() { return ui("maximumMappedReactions"); }, kind: "number" },
  { value: "reactant_product_changed", get label() { return ui("topologyChanged"); }, kind: "boolean" },
  { value: "created_after", get label() { return ui("createdOnOrAfter"); }, kind: "datetime" },
  { value: "created_before", get label() { return ui("createdOnOrBefore"); }, kind: "datetime" },
];

export function reactionQueryFieldOption(field: ReactionQueryField): ReactionQueryFieldOption {
  return reactionQueryFieldOptions.find((option) => option.value === field) ?? reactionQueryFieldOptions[0];
}

/** Convert flat and advanced controls into one expression without changing OR-group semantics. */
export function reactionFilterExpression(filters: ReactionQueryFilters): ReactionQueryExpression | undefined {
  const conditions: Array<ReactionQueryExpressionCondition | ReactionQueryExpression> = [];
  if (filters.filterExpression) conditions.push(filters.filterExpression);

  const add = (
    field: ReactionQueryField,
    value: string | number | boolean | undefined,
  ): void => {
    if (value !== undefined && value !== "") conditions.push({ field, value });
  };
  add("topology_id", filters.topologyId);
  add("has_compatibility_endpoints", filters.hasCompatibilityEndpoints);
  add("has_single_endpoint_fallback", filters.hasSingleEndpointFallback);
  add("has_dual_endpoint_fallback", filters.hasDualEndpointFallback);
  add("reaction_key", filters.reactionKey);
  add("label", filters.label);
  add("reaction_hash", filters.reactionHash);
  add("reaction_class", filters.reactionClass);
  add("rxn_smarts", filters.reactionSmarts);
  add("reactant_mol_block", filters.reactantMolBlock);
  add("product_mol_block", filters.productMolBlock);
  add(
    "minimum_activation_gibbs_free_energy_kcal_mol",
    filters.minimumActivationGibbsFreeEnergyKcalMol,
  );
  add(
    "maximum_activation_gibbs_free_energy_kcal_mol",
    filters.maximumActivationGibbsFreeEnergyKcalMol,
  );
  add(
    "minimum_reaction_gibbs_free_energy_kcal_mol",
    filters.minimumReactionGibbsFreeEnergyKcalMol,
  );
  add(
    "maximum_reaction_gibbs_free_energy_kcal_mol",
    filters.maximumReactionGibbsFreeEnergyKcalMol,
  );
  add("has_activation_gibbs_free_energy", filters.hasActivationGibbsFreeEnergy);
  add("has_reaction_gibbs_free_energy", filters.hasReactionGibbsFreeEnergy);
  add("minimum_mapped_reaction_count", filters.minimumMappedReactionCount);
  add("maximum_mapped_reaction_count", filters.maximumMappedReactionCount);
  add("reactant_product_changed", filters.reactantProductChanged);
  add("created_after", filters.createdAfter);
  add("created_before", filters.createdBefore);

  if (!conditions.length) return undefined;
  if (conditions.length === 1 && filters.filterExpression === conditions[0]) {
    return filters.filterExpression;
  }
  return { operator: "and", conditions };
}
