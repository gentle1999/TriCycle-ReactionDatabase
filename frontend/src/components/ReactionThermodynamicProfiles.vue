<script setup lang="ts">
import { ui } from "@/i18n";
import { formatDurationSeconds, formatReactionNumber } from "@/format";
import type { MappedReactionThermodynamicsProfile } from "@/types";

defineProps<{ profiles: MappedReactionThermodynamicsProfile[] }>();
</script>

<template>
  <div class="thermo-profile-list">
    <article v-for="(profile, profileIndex) in profiles" :key="`${profile.level_of_theory}-${profile.temperature_kelvin}-${profile.pressure_atm}-${profileIndex}`" class="thermo-profile">
      <header class="thermo-profile-header">
        <div>
          <span class="eyebrow">{{ ui('profileNumber', String(profileIndex + 1).padStart(2, "0")) }}</span>
          <code class="thermo-level">{{ profile.level_of_theory }}</code>
        </div>
        <span>{{ formatReactionNumber(profile.temperature_kelvin) }} K · {{ formatReactionNumber(profile.pressure_atm) }} atm</span>
      </header>
      <div class="thermo-metrics">
        <template v-if="profile.activation">
          <div><span>ΔH‡</span><strong>{{ formatReactionNumber(profile.activation.enthalpy_kcal_mol) }}</strong><small>kcal/mol</small></div>
          <div><span>ΔG‡</span><strong>{{ formatReactionNumber(profile.activation.gibbs_free_energy_kcal_mol) }}</strong><small>kcal/mol</small></div>
          <div><span>ΔS‡</span><strong>{{ formatReactionNumber(profile.activation.entropy_cal_mol_k) }}</strong><small>cal/mol/K</small></div>
        </template>
        <template v-if="profile.reaction">
          <div><span>{{ ui('reactionEnthalpy') }}</span><strong>{{ formatReactionNumber(profile.reaction.enthalpy_kcal_mol) }}</strong><small>kcal/mol</small></div>
          <div><span>{{ ui('reactionGibbs') }}</span><strong>{{ formatReactionNumber(profile.reaction.gibbs_free_energy_kcal_mol) }}</strong><small>kcal/mol</small></div>
          <div><span>{{ ui('reactionEntropy') }}</span><strong>{{ formatReactionNumber(profile.reaction.entropy_cal_mol_k) }}</strong><small>cal/mol/K</small></div>
        </template>
        <template v-if="profile.transition_state">
          <div><span>TS H</span><strong>{{ formatReactionNumber(profile.transition_state.enthalpy_hartree) }}</strong><small>Eh</small></div>
          <div><span>TS G</span><strong>{{ formatReactionNumber(profile.transition_state.gibbs_free_energy_hartree) }}</strong><small>Eh</small></div>
          <div><span>TS S</span><strong>{{ formatReactionNumber(profile.transition_state.entropy_cal_mol_k) }}</strong><small>cal/mol/K</small></div>
        </template>
      </div>
      <dl class="thermo-runtime-facts" :aria-label="ui('cpuTimeAtThisLevelOfTheory')" :title="ui('runtimeScope')">
        <div><dt>{{ ui('reactantCpuTime') }}</dt><dd>{{ formatDurationSeconds(profile.reactants_running_time_seconds) }}</dd></div>
        <div><dt>{{ ui('tsCpuTime') }}</dt><dd>{{ formatDurationSeconds(profile.transition_state_running_time_seconds) }}</dd></div>
        <div><dt>{{ ui('productCpuTime') }}</dt><dd>{{ formatDurationSeconds(profile.products_running_time_seconds) }}</dd></div>
        <div><dt>{{ ui('totalCpuTime') }}</dt><dd>{{ formatDurationSeconds(profile.total_running_time_seconds) }}</dd></div>
      </dl>
    </article>
  </div>
</template>
