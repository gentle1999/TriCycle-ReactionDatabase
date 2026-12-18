<script setup lang="ts">
import { ui } from "@/i18n";
import { ArrowLeft, CircleHelp } from "@lucide/vue";
import { RouterLink } from "vue-router";
</script>

<template>
  <main class="query-help-page" aria-labelledby="artifact-query-help-title">
    <header class="query-help-header">
      <div>
        <RouterLink class="entity-back-link" :to="{ name: 'artifacts' }"><ArrowLeft :size="15" aria-hidden="true" />{{ ui('backToFiles') }}</RouterLink>
        <span class="eyebrow">{{ ui('fileReference') }}</span>
        <h1 id="artifact-query-help-title">{{ ui('fileSearchHelp') }}</h1>
        <p>{{ ui('searchByFileIdShaOrFilename') }}</p>
      </div>
      <div class="query-help-mark" aria-hidden="true"><CircleHelp :size="25" /></div>
    </header>
    <section class="query-help-section">
      <header><span class="eyebrow">{{ ui('quickIntro') }}</span><h2>{{ ui('fileIdentifierOrName') }}</h2></header>
      <p>{{ ui('aCompleteUuidMatchesAFileId') }}</p>
      <div class="query-help-example"><code>output.log</code><span>{{ ui('partialFilenameMatch') }}</span></div>
    </section>
    <section class="query-help-section">
      <header><span class="eyebrow">{{ ui('advancedIntro') }}</span><h2>{{ ui('advancedFilterFields') }}</h2></header>
      <div class="query-help-table-wrap"><table class="query-help-table"><thead><tr><th>{{ ui('field') }}</th><th>{{ ui('matchingRule') }}</th></tr></thead><tbody>
        <tr><th><code>artifact_id</code></th><td>{{ ui('exactUuidMatch') }}</td></tr>
        <tr><th><code>content_sha256</code></th><td>{{ ui('exactDigitHexadecimalShaMatch') }}</td></tr>
        <tr><th><code>original_filename_contains</code></th><td>{{ ui('partialFilenameMatchLabel') }}</td></tr>
        <tr><th><code>artifact_kind</code> / <code>storage_status</code></th><td>{{ ui('exactEnumMatch') }}</td></tr>
      </tbody></table></div>
      <p class="query-help-note">{{ ui('fileFilterRules') }}</p>
    </section>
  </main>
</template>
