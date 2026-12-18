<script setup lang="ts">
import { computed, ref } from "vue";
import { RouterLink, useRoute } from "vue-router";

import { ApiError, api } from "@/api";
import { internalRedirect } from "@/routeAccessState";
import { frontendAppName } from "@/branding";
import { useMessage } from "@/i18n";
import { useI18n } from "vue-i18n";

const route = useRoute();
const { t } = useI18n();
const returnTo = computed(() => internalRedirect(route.query.redirect) ?? "/reactions");
const token = ref("");
const signingIn = ref(false);
const loginError = useMessage("");

async function signIn() {
  signingIn.value = true;
  loginError.value = "";
  try {
    await api.developmentLogin(token.value);
    window.location.assign(returnTo.value);
  } catch (error) {
    loginError.value = () => t(error instanceof ApiError && error.status === 503 ? "auth.tokenUnavailable" : "auth.invalidToken");
  } finally {
    token.value = "";
    signingIn.value = false;
  }
}
const error = computed(() => typeof route.query.error === "string" ? route.query.error : null);
</script>

<template>
  <main class="auth-page" aria-labelledby="login-title">
    <section class="state-page auth-card">
      <span class="eyebrow">{{ t("auth.eyebrow") }}</span>
      <h1 id="login-title">{{ t("auth.title", { app: frontendAppName }) }}</h1>
      <form v-if="route.query.development === '1'" class="form-grid" @submit.prevent="signIn">
        <label>{{ t("auth.developmentToken") }}<input v-model="token" type="password" required autocomplete="current-password" /></label>
        <button class="command-button" type="submit" :disabled="signingIn">{{ t("auth.continue") }}</button>
        <p v-if="loginError" class="error-text" role="alert">{{ loginError }}</p>
      </form>
      <p v-else>{{ t("auth.description") }}</p>
      <p v-if="error" class="error-text" role="alert">{{ t("auth.loginFailed", { error }) }}</p>
      <a v-if="route.query.development !== '1'" class="command-button" :href="api.loginUrl(returnTo)">{{ t("auth.continue") }}</a>
      <RouterLink class="text-link" :to="{ name: 'reactions' }">{{ t("auth.publicBrowse") }}</RouterLink>
    </section>
  </main>
</template>
