export interface StructureCondition<Field extends string> {
  field: Field;
  value: string | number | true;
  negated?: boolean;
}

export interface StructureExpression<Field extends string> {
  operator: "and" | "or";
  conditions: StructureCondition<Field>[];
}

export interface StructureFieldOption<Field extends string> {
  value: Field;
  label: string;
  kind: "text" | "integer" | "number" | "boolean" | "status" | "choice" | "smiles" | "mol_block" | "smarts";
  choices?: readonly string[];
  min?: number;
}

export function validStructureNumber(option: StructureFieldOption<string>, value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value)
    && (option.kind !== "integer" || Number.isSafeInteger(value))
    && (option.min === undefined || value >= option.min);
}
