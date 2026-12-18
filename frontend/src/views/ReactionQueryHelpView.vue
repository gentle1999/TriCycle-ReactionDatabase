<!--
 * @Author: TMJ
 * @Date: 2026-08-18 20:09:28
 * @LastEditors: TMJ
 * @LastEditTime: 2026-08-18 20:14:28
 * @Description: 请填写简介
-->
<script setup lang="ts">
import { ui } from "@/i18n";
import { ArrowLeft, CircleHelp, ExternalLink } from "@lucide/vue";
import { RouterLink } from "vue-router";
</script>

<template>
  <main class="query-help-page" aria-labelledby="reaction-query-help-title">
    <header class="query-help-header">
      <div>
        <RouterLink class="entity-back-link" :to="{ name: 'reactions' }">
          <ArrowLeft :size="15" aria-hidden="true" />{{ ui('backToReactionPaths') }}
        </RouterLink>
        <span class="eyebrow">{{ ui('reactionReference') }}</span>
        <h1 id="reaction-query-help-title">{{ ui('reactionSearchHelp') }}</h1>
        <p>{{ ui('reactionSearchDefaults') }}</p>
        <p><code>profile_level</code> {{ ui('reactionProfileLevelHelp') }}</p>
        <p>{{ ui('shareQuery') }} <code>#filter=</code> {{ ui('shareQueryPrivacy') }}</p>
      </div>
      <div class="query-help-mark" aria-hidden="true"><CircleHelp :size="25" /></div>
    </header>

    <section class="query-help-section" aria-labelledby="query-help-quick-title">
      <header>
        <span class="eyebrow">{{ ui('quickIntro') }}</span>
        <h2 id="query-help-quick-title">{{ ui('quickReactionSyntax') }}</h2>
      </header>
      <p>{{ ui('reactionSyntaxIntro') }} <code>&gt;&gt;</code> {{ ui('separatorExample') }} <code>C=C&gt;&gt;CC</code>{{ ui('reactionSyntaxValidation') }}</p>
      <div class="query-help-example"><code>[C:1]=[C:2]>>[C:1]-[C:2]</code><span>{{ ui('atomMappedReactionPattern') }}</span></div>
        <p class="query-help-note">{{ ui('reactionFingerprintHelp') }}</p>
    </section>

    <section class="query-help-section" aria-labelledby="query-help-rxn-title">
      <header>
        <span class="eyebrow">{{ ui('reactionIntro') }}</span>
        <h2 id="query-help-rxn-title">{{ ui('writingRxnSmarts') }}</h2>
      </header>
      <dl class="query-help-list">
        <div><dt>{{ ui('reactantsAndProducts') }}</dt><dd><code>{{ ui('reactantsProducts') }}</code>{{ ui('withReagentsUse') }} <code>{{ ui('reactantsReagentsProducts') }}</code>{{ ui('fullStop') }}</dd></div>
        <div><dt>{{ ui('multipleComponents') }}</dt><dd>{{ ui('componentSeparator') }} <code>.</code> {{ ui('separatorExample') }} <code>CC.O&gt;&gt;CCO</code>{{ ui('fullStop') }}</dd></div>
        <div><dt>{{ ui('atomMapping') }}</dt><dd>{{ ui('use') }} <code>{{ ui('mapNumber') }}</code> {{ ui('toMarkCorrespondingAtomsEG') }} <code>[C:1]</code>{{ ui('mapAtomsInvolvedInBondChanges') }}</dd></div>
        <div><dt>{{ ui('smartsConstraints') }}</dt><dd>{{ ui('smartsConstraintsHelp') }}</dd></div>
        <div><dt>{{ ui('limits') }}</dt><dd>{{ ui('queryLimits') }}</dd></div>
      </dl>
    </section>

    <section class="query-help-section" aria-labelledby="query-help-fields-title">
      <header>
        <span class="eyebrow">{{ ui('advancedFieldsIntro') }}</span>
        <h2 id="query-help-fields-title">{{ ui('advancedSearchFields') }}</h2>
      </header>
      <div class="query-help-table-wrap">
        <table class="query-help-table">
          <thead><tr><th>{{ ui('field') }}</th><th>{{ ui('input') }}</th><th>{{ ui('matchingRuleLabel') }}</th></tr></thead>
          <tbody>
            <tr><th><code>reactant_smarts</code></th><td>{{ ui('molecularSmarts') }}</td><td>{{ ui('matchesTheReactantSideOfAMapped') }} <code>[C]=[C]</code>{{ ui('fullStop') }}</td></tr>
            <tr><th><code>product_smarts</code></th><td>{{ ui('molecularSmarts') }}</td><td>{{ ui('matchesTheProductSideOfAMapped') }} <code>[C][C]</code>{{ ui('fullStop') }}</td></tr>
            <tr><th><code>rxn_smarts</code> / <code>reaction_smarts</code></th><td>{{ ui('completeRxnSmarts') }}</td><td>{{ ui('rxnMatchHelp') }}</td></tr>
            <tr><th><code>reactant_mol_block</code> / <code>product_mol_block</code></th><td>{{ ui('drawingEditorOrMolBlock') }}</td><td>{{ ui('parsedAsAMoleculeForAMapped') }}</td></tr>
            <tr><th><code>smarts</code></th><td>{{ ui('molecularSmarts') }}</td><td>{{ ui('matchEitherEndpoint') }}</td></tr>
            <tr><th><code>reactant_product_changed</code></th><td>{{ ui('boolean') }} <code>true</code> / <code>false</code></td><td>{{ ui('topologyComparison') }}</td></tr>
            <tr><th><code>minimum_mapped_reaction_count</code> / <code>maximum_mapped_reaction_count</code></th><td>{{ ui('nonnegativeInteger') }}</td><td>{{ ui('setsLowerOrUpperBoundsOnThe') }}</td></tr>
            <tr><th>{{ ui('metadataAndEnergy') }}</th><td>{{ ui('metadataExamples') }}</td><td>{{ ui('metadataMatchRules') }}</td></tr>
          </tbody>
        </table>
      </div>
    </section>

    <section class="query-help-section" aria-labelledby="query-help-logic-title">
      <header>
        <span class="eyebrow">{{ ui('logicIntro') }}</span>
        <h2 id="query-help-logic-title">{{ ui('combineConditions') }}</h2>
      </header>
      <div class="query-help-logic-grid">
        <div><strong>AND</strong><p>{{ ui('andHelp') }}</p></div>
        <div><strong>OR</strong><p>{{ ui('orHelp') }}</p></div>
        <div><strong>NOT</strong><p>{{ ui('notHelp') }}</p></div>
      </div>
      <p class="query-help-note">{{ ui('nestedExpressionIntro') }} <code>not</code> {{ ui('nodesWithADepthLimitPerRequest') }}</p>
    </section>

    <section class="query-help-section" aria-labelledby="query-help-editor-title">
      <header>
        <span class="eyebrow">{{ ui('editorIntro') }}</span>
        <h2 id="query-help-editor-title">{{ ui('drawingEditor') }}</h2>
      </header>
      <p>{{ ui('drawingEditorHelp') }}</p>
      <a class="query-help-doc-link" href="https://www.rdkit.org/docs/RDKit_Book.html#smarts-support" target="_blank" rel="noreferrer">
        {{ ui('rdkitSmartsReference') }} <ExternalLink :size="14" aria-hidden="true" />
      </a>
    </section>
  </main>
</template>
