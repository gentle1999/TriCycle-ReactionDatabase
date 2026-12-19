<script setup lang="ts">
import { computed, watch } from "vue";
import { RouterView, useRoute, useRouter } from "vue-router";

import AppFooter from "@/components/shell/AppFooter.vue";
import AppNavigation from "@/components/shell/AppNavigation.vue";
import WorkspaceSources from "@/components/WorkspaceSources.vue";
import { provideProjectContext } from "@/composables/useProjectContext";
import { provideSession } from "@/composables/useSession";
import { internalRedirect, withoutAccessState } from "@/routeAccessState";

const route = useRoute();
const router = useRouter();
const session = provideSession();
const { user } = session;
const { browseScope, catalogScope, currentProjectId } = provideProjectContext(session);

// Discard drawers, selections and placeholder rows when the browse target changes.
// A preview's owner can change within the same cross-project catalog.
const viewKey = computed(() => catalogScope.value?.key
  ?? (route.meta.projectScoped ? currentProjectId.value : null) ?? "project");

let recoveringAccessState = false;
async function recoverRouteAfterSession(): Promise<void> {
  const unavailable = route.query.unavailable;
  const recoverable = route.name === "login" || Boolean(route.query.login) || (Boolean(unavailable) && unavailable !== "forbidden");
  if (!user.value || !recoverable || route.query.forbidden || recoveringAccessState) return;

  recoveringAccessState = true;
  try {
    const redirect = internalRedirect(route.query.redirect);
    const target = redirect ? router.resolve(redirect) : router.currentRoute.value;
    await router.replace({
      path: target.path,
      query: withoutAccessState(target.query),
      hash: target.hash,
    });
  } finally {
    recoveringAccessState = false;
  }
}

watch(
  [user, () => route.name, () => route.query.login, () => route.query.unavailable, () => route.query.redirect],
  () => void recoverRouteAfterSession(),
  { immediate: true },
);
</script>

<template>
  <div class="app-shell">
    <AppNavigation />
    <WorkspaceSources v-if="browseScope && route.name === 'artifact-detail'" resource="artifacts" :id="String(route.params.artifactId)" />
    <WorkspaceSources v-if="browseScope && route.name === 'calculation-detail'" resource="frames" :id="String(route.params.frameId)" />
    <RouterView :key="viewKey" />
  </div>
  <AppFooter />
</template>
