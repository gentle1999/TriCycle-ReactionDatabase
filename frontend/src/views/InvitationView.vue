<script setup lang="ts">
import { ui, useMessage } from "@/i18n";
import { computed, ref } from "vue";
import { RouterLink, useRoute, useRouter } from "vue-router";

import { ApiError, api } from "@/api";
import { useSession } from "@/composables/useSession";

const route = useRoute();
const router = useRouter();
const session = useSession();
const isAuthenticated = session.isAuthenticated;
const token = computed(() => typeof route.params.token === "string" ? route.params.token : "");
const busy = ref(false);
const error = useMessage(null);
const accepted = ref(false);

async function accept(): Promise<void> {
  if (!token.value) return;
  busy.value = true;
  error.value = null;
  try {
    await api.acceptInvitation(token.value);
    accepted.value = true;
    await session.refresh();
    await router.push({ name: "projects" });
  } catch (cause) {
    error.value = () => cause instanceof ApiError ? cause.message : ui("acceptInvitationFailed");
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <main class="auth-page" aria-labelledby="invitation-title">
    <section class="state-page auth-card">
      <span class="eyebrow">{{ ui('invitationTitle') }}</span>
      <h1 id="invitation-title">{{ ui('acceptProjectInvitation') }}</h1>
      <p v-if="!isAuthenticated">{{ ui('invitationSignIn') }}</p>
      <p v-else-if="accepted">{{ ui('invitationAccepted') }}</p>
      <p v-else>{{ ui('invitationRoleHint') }}</p>
      <p v-if="error" class="error-text" role="alert">{{ error }}</p>
      <a v-if="!isAuthenticated" class="command-button" :href="api.loginUrl(route.fullPath)">{{ ui('signInFirst') }}</a>
      <button v-else class="command-button" type="button" :disabled="busy" @click="accept">{{ busy ? ui('accepting') : ui('acceptInvitation') }}</button>
      <RouterLink class="text-link" :to="{ name: 'projects' }">{{ ui('backToProjects') }}</RouterLink>
    </section>
  </main>
</template>
