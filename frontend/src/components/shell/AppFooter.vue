<script setup lang="ts">
import { Mail } from "@lucide/vue";
import { useI18n } from "vue-i18n";

import { siteFooter as footer } from "@/branding";

const { t } = useI18n();
</script>

<template>
  <footer v-if="footer" class="site-footer" :aria-label="t('app.footer.label')">
    <div class="footer-content">
      <div v-if="footer.copyright || footer.operator || footer.contact" class="footer-group">
        <span v-if="footer.copyright">{{ footer.copyright }}</span>
        <span v-if="footer.operator">{{ t("app.footer.operator", { name: footer.operator }) }}</span>
        <a
          v-if="footer.contact"
          :href="`mailto:${footer.contact}`"
          :aria-label="t('app.footer.contact', { email: footer.contact })"
        >
          <Mail :size="14" aria-hidden="true" />{{ footer.contact }}
        </a>
      </div>
      <div v-if="footer.documents.length" class="footer-group footer-documents">
        <a
          v-for="link in footer.documents"
          :key="link.kind"
          :href="link.href"
          target="_blank"
          rel="noopener noreferrer"
        >{{ t(`app.footer.${link.kind}`) }}</a>
      </div>
      <div v-if="footer.filings.length" class="footer-group">
        <a
          v-for="filing in footer.filings"
          :key="filing.href"
          :href="filing.href"
          target="_blank"
          rel="noopener noreferrer"
        >
          <img v-if="filing.icon" :src="filing.icon" width="16" height="16" alt="">
          {{ filing.label }}
        </a>
      </div>
    </div>
  </footer>
</template>

<style scoped>
.site-footer {
  border-top: 1px solid var(--line);
  background: var(--surface);
  color: var(--ink-soft);
  font-size: 13px;
  line-height: 1.6;
}

.footer-content,
.footer-group {
  display: flex;
  align-items: center;
  justify-content: center;
  flex-wrap: wrap;
  min-width: 0;
  gap: 4px 18px;
  overflow-wrap: anywhere;
}

.footer-content {
  max-width: 1800px;
  margin-inline: auto;
  padding: 14px 28px;
  gap: 6px 32px;
  text-align: center;
}

.site-footer a {
  display: inline-flex;
  align-items: center;
  min-width: 0;
  max-width: 100%;
  min-height: 28px;
  gap: 6px;
  color: inherit;
  text-decoration: none;
  text-underline-offset: 3px;
}

.footer-documents a,
.site-footer a:hover,
.site-footer a:focus-visible {
  color: var(--teal);
}

.site-footer a:hover,
.site-footer a:focus-visible {
  text-decoration: underline;
}

@media (max-width: 720px) {
  .footer-content { flex-direction: column; padding: 16px 14px; }
  .site-footer a { min-height: 36px; }
}
</style>
