import { computed, shallowRef, watch } from "vue";

import { ui, useMessage } from "@/i18n";
import type { ReactionQueryFilters } from "@/reactionQuery";
import { useStructureValidation } from "./useStructureValidation";

// Sync each applied value independently. Sorting or paging must not discard
// text the user has typed into a different field but has not submitted yet.
export function useFilterDraft<T extends string | number | boolean | null>(read: () => T) {
  const draft = shallowRef<T>(read());
  watch(read, next => { draft.value = next; });
  return draft;
}

export function useReactionFilterDraft(applied: () => ReactionQueryFilters) {
  const quickReactionInput = useFilterDraft(() => applied().similarityReactionSmiles ?? applied().reactionSmarts ?? "");
  const hasActivationGibbsFreeEnergy = useFilterDraft(() => applied().hasActivationGibbsFreeEnergy ?? false);
  const hasReactionGibbsFreeEnergy = useFilterDraft(() => applied().hasReactionGibbsFreeEnergy ?? false);
  const reactantProductChanged = useFilterDraft(() => applied().reactantProductChanged ?? null);
  const validationError = useMessage("");
  const validatingQuickFilter = shallowRef(false);
  const advancedQueryOpen = shallowRef(false);
  const { validation: quickValidation, validate } = useStructureValidation(quickReactionInput, "rxn_smiles");
  const energyFilters = computed<ReactionQueryFilters>(() => ({
    profileLevel: applied().profileLevel,
    hasActivationGibbsFreeEnergy: hasActivationGibbsFreeEnergy.value || undefined,
    hasReactionGibbsFreeEnergy: hasReactionGibbsFreeEnergy.value || undefined,
    reactantProductChanged: reactantProductChanged.value ?? undefined,
  }));

  async function validatedReaction() {
    const reaction = quickReactionInput.value.trim();
    if (validatingQuickFilter.value) return null;
    if (reaction && !reaction.includes(">>")) {
      validationError.value = () => ui("reactionSmilesRequired");
      return null;
    }
    validatingQuickFilter.value = true;
    try {
      if (!await validate() || reaction !== quickReactionInput.value.trim()) {
        const failure = quickValidation.value;
        if (failure.status === "invalid" && reaction === quickReactionInput.value.trim()) {
          validationError.value = () => failure.message;
        }
        return null;
      }
      validationError.value = "";
      return reaction;
    } finally {
      validatingQuickFilter.value = false;
    }
  }

  function resetDraft() {
    quickReactionInput.value = "";
    hasActivationGibbsFreeEnergy.value = false;
    hasReactionGibbsFreeEnergy.value = false;
    reactantProductChanged.value = null;
    validationError.value = "";
    advancedQueryOpen.value = false;
  }

  return {
    quickReactionInput, hasActivationGibbsFreeEnergy, hasReactionGibbsFreeEnergy, reactantProductChanged,
    advancedQueryOpen, validationError, quickValidation, validatingQuickFilter, validatedReaction, energyFilters, resetDraft,
  };
}
