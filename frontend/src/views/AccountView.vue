<script setup lang="ts">
import { ui, currentLocale, useMessage } from "@/i18n";
import { computed, ref, watch } from "vue";
import { RouterLink } from "vue-router";
import { useQuery, useQueryClient } from "@tanstack/vue-query";

import { ApiError, api } from "@/api";
import { useSession } from "@/composables/useSession";
import type { AuditEventView } from "@/types";

const session = useSession();
const queryClient = useQueryClient();
const user = session.user;
const projects = computed(() => user.value?.projects ?? []);
const profile = ref({ display_name: "", primary_email: "" });
const profileMessage = useMessage(null);
const profileError = useMessage(null);
const busy = ref(false);
watch(user, (value) => {
  if (value) profile.value = { display_name: value.display_name, primary_email: value.primary_email ?? "" };
}, { immediate: true });

const organizationQuery = useQuery({
  queryKey: ["organizations"],
  queryFn: ({ signal }) => api.organizations(signal),
  enabled: computed(() => user.value !== null),
  staleTime: 30_000,
});

const organizations = computed(() => {
  const groups = new Map<string, { id: string; name: string; role: string | null; projects: typeof projects.value }>();
  for (const organization of organizationQuery.data.value ?? []) {
    groups.set(organization.id, {
      id: organization.id,
      name: organization.name,
      role: organization.role,
      projects: [],
    });
  }
  for (const project of projects.value) {
    const group = groups.get(project.organization_id) ?? {
      id: project.organization_id,
      name: project.organization_name,
      role: project.organization_role,
      projects: [],
    };
    group.projects.push(project);
    groups.set(project.organization_id, group);
  }
  return [...groups.values()];
});
const sessions = useQuery({ queryKey: ["account-sessions"], queryFn: ({ signal }) => api.sessions(signal), enabled: computed(() => user.value !== null), staleTime: 15_000 });
const mcpTokens = useQuery({ queryKey: ["account-mcp-tokens"], queryFn: ({ signal }) => api.mcpTokens(signal), enabled: computed(() => user.value !== null), staleTime: 15_000 });
const audit = useQuery({ queryKey: ["account-audit"], queryFn: ({ signal }) => api.accountAudit({}, signal), enabled: computed(() => user.value !== null), staleTime: 15_000 });
const mcpTokenName = ref("MCP client");
const createdMcpToken = ref<string | null>(null);
const mcpTokenMessage = useMessage(null);
const mcpTokenError = useMessage(null);
const mcpTokenBusy = ref(false);

async function saveProfile(): Promise<void> {
  busy.value = true;
  profileError.value = null;
  profileMessage.value = null;
  try {
    const updated = await api.updateProfile({ display_name: profile.value.display_name.trim() });
    if (updated) queryClient.setQueryData(["session"], { user: updated, projects: updated.projects });
    profileMessage.value = () => ui("accountProfileUpdated");
  } catch (error) {
    profileError.value = () => error instanceof ApiError ? error.message : ui("couldNotUpdateTheAccountProfile");
  } finally {
    busy.value = false;
  }
}

async function revoke(id: string): Promise<void> {
  await api.revokeSession(id);
  await sessions.refetch();
}

async function revokeAll(): Promise<void> {
  if (!window.confirm(ui("revokeOtherSessionsPrompt"))) return;
  await api.revokeAllSessions();
  await sessions.refetch();
}

async function copyText(value: string): Promise<void> {
  if (navigator.clipboard?.writeText) {
    await navigator.clipboard.writeText(value);
    return;
  }
  const textarea = document.createElement("textarea");
  textarea.value = value;
  textarea.setAttribute("readonly", "");
  textarea.style.position = "fixed";
  textarea.style.opacity = "0";
  document.body.appendChild(textarea);
  textarea.select();
  const copied = document.execCommand("copy");
  textarea.remove();
  if (!copied) throw new Error("clipboard unavailable");
}

async function createMcpToken(): Promise<void> {
  mcpTokenBusy.value = true;
  mcpTokenMessage.value = null;
  mcpTokenError.value = null;
  try {
    const result = await api.createMcpToken({ name: mcpTokenName.value.trim() || "MCP client" });
    if (!result) throw new Error("MCP token response was empty");
    createdMcpToken.value = result.access_token;
    await mcpTokens.refetch();
    mcpTokenMessage.value = () => ui("tokenShownOnce");
  } catch (error) {
    mcpTokenError.value = () => error instanceof ApiError ? error.message : ui("couldNotCreateMcpToken");
  } finally {
    mcpTokenBusy.value = false;
  }
}

async function revokeMcpToken(id: string): Promise<void> {
  if (!window.confirm(ui("revokeMcpTokenPrompt"))) return;
  await api.revokeMcpToken(id);
  await mcpTokens.refetch();
  createdMcpToken.value = null;
}

async function copyCreatedMcpToken(): Promise<void> {
  if (!createdMcpToken.value) return;
  try {
    await copyText(createdMcpToken.value);
    mcpTokenMessage.value = () => ui("tokenCopied");
  } catch {
    mcpTokenError.value = () => ui("tokenCopyBlocked");
  }
}

const auditLabels: Record<string, string> = {
  get "auth.login"() { return ui("signedIn"); },
  get "auth.logout"() { return ui("signedOut"); },
  get "auth.session.revoked"() { return ui("sessionRevoked"); },
  get "auth.sessions.revoked_all"() { return ui("otherSessionsRevoked"); },
  get "auth.mcp_token.created"() { return ui("mcpTokenCreated"); },
  get "auth.mcp_token.revoked"() { return ui("mcpTokenRevoked"); },
  get "account.profile_updated"() { return ui("accountProfileUpdatedLabel"); },
  get "organization.created"() { return ui("createOrganization"); },
};

function auditLabel(action: string): string {
  return auditLabels[action] ?? action;
}

function auditDetail(event: AuditEventView): string {
  const metadata = event.metadata_json;
  const values = [metadata.display_name, metadata.name, metadata.slug]
    .filter((value): value is string => typeof value === "string" && value.length > 0);
  return values.join(" · ") || event.entity_type;
}
</script>

<template>
  <main class="account-page" aria-labelledby="account-page-title">
    <header class="page-heading"><span class="eyebrow">{{ ui('accountSection') }}</span><h1 id="account-page-title">{{ ui('accountAndAccess') }}</h1><p>{{ ui('accountIntro') }}</p><RouterLink class="text-link" :to="{ name: 'organizations' }">{{ ui('manageOrganizationsAndProjects') }}</RouterLink></header>
    <section v-if="user" class="account-grid">
      <article class="state-page account-card"><span class="eyebrow">{{ ui('profileSection') }}</span><h2>{{ user.display_name }}</h2><form class="stack-form" @submit.prevent="saveProfile"><label>{{ ui('displayName') }}<input v-model="profile.display_name" required maxlength="512" /></label><label>{{ ui('emailManagedByIdentityProvider') }}<input v-model="profile.primary_email" type="email" readonly /></label><button class="command-button" type="submit" :disabled="busy">{{ busy ? ui('saving') : ui('saveProfile') }}</button><p v-if="profileMessage" class="success-text">{{ profileMessage }}</p><p v-if="profileError" class="error-text" role="alert">{{ profileError }}</p></form><dl class="account-facts"><div><dt>{{ ui('identityProvider') }}</dt><dd>{{ user.identity.issuer }}</dd></div><div><dt>{{ ui('projectAccess') }}</dt><dd>{{ ui('projectsLabel', projects.length) }}</dd></div></dl></article>
      <article v-for="organization in organizations" :key="organization.id" class="account-card"><span class="eyebrow">{{ ui('organizationSection') }}</span><h2>{{ organization.name }}</h2><p class="muted-text">{{ organization.role || ui('projectMembers') }}</p><ul class="project-summary-list"><li v-for="project in organization.projects" :key="project.project_id"><RouterLink :to="{ name: 'project', params: { projectId: project.project_id }, query: { project_id: project.project_id } }"><strong>{{ project.project_name }}</strong><span>{{ project.project_role || project.organization_role || ui('readOnlyAccess') }}</span></RouterLink></li></ul><p v-if="!organization.projects.length" class="muted-text">{{ ui('noProjectsYet') }}</p></article>
    </section>
    <section v-else class="state-page"><h2>{{ ui('authenticationRequired') }}</h2><p>{{ ui('noAccountInfo') }}</p></section>
    <section v-if="user" class="management-section"><header class="section-heading"><div><span class="eyebrow">{{ ui('sessionsSection') }}</span><h2>{{ ui('sessions') }}</h2></div><button class="text-button danger" type="button" @click="revokeAll">{{ ui('otherSessionsRevoked') }}</button></header><div class="data-table"><div v-for="item in sessions.data.value ?? []" :key="item.id" class="data-row"><div><strong>{{ item.current ? ui('currentBrowser') : (item.user_agent || ui('unknownDevice')) }}</strong><small>{{ item.ip_address || ui('unknownIp') }} {{ ui('lastSeen') }} {{ new Date(item.last_seen_at).toLocaleString(currentLocale()) }}</small></div><span v-if="item.current" class="status-text">{{ ui('current') }}</span><button v-else class="text-button danger" type="button" @click="revoke(item.id)">{{ ui('revoke') }}</button></div></div></section>
    <section v-if="user" class="management-section">
      <header class="section-heading">
        <div><span class="eyebrow">{{ ui('mcpAccess') }}</span><h2>{{ ui('mcpAccessTokens') }}</h2></div>
        <RouterLink class="text-link" :to="{ name: 'nexusx' }">{{ ui('openAdvancedInterfaces') }}</RouterLink>
      </header>
      <p class="muted-text">{{ ui('mcpAccessHelp') }}</p>
      <form class="inline-actions mcp-account-create" @submit.prevent="createMcpToken">
        <label>{{ ui('tokenName') }}<input v-model="mcpTokenName" maxlength="128" /></label>
        <button class="command-button" type="submit" :disabled="mcpTokenBusy">{{ mcpTokenBusy ? ui('generating') : ui('generateToken') }}</button>
      </form>
      <div v-if="createdMcpToken" class="invite-result mcp-account-token-result">
        <strong>{{ ui('newToken') }}</strong>
        <code>{{ createdMcpToken }}</code>
        <div class="inline-actions"><button class="command-button" type="button" @click="copyCreatedMcpToken">{{ ui('copyToken') }}</button><span>{{ ui('configurationFormat') }}<code>Authorization: Bearer {{ createdMcpToken }}</code></span></div>
      </div>
      <p v-if="mcpTokenMessage" class="success-text">{{ mcpTokenMessage }}</p>
      <p v-if="mcpTokenError" class="error-text" role="alert">{{ mcpTokenError }}</p>
      <div class="data-table mcp-account-token-list">
        <div v-for="item in mcpTokens.data.value ?? []" :key="item.id" class="data-row">
          <div><strong>{{ item.name }}</strong><small>{{ ui('expires', new Date(item.expires_at).toLocaleString(currentLocale())) }}<span v-if="item.last_used_at"> {{ ui('lastUsed', new Date(item.last_used_at).toLocaleString(currentLocale())) }}</span></small></div>
          <span class="status-text">{{ ui('active') }}</span>
          <button class="text-button danger" type="button" @click="revokeMcpToken(item.id)">{{ ui('revoke') }}</button>
        </div>
        <p v-if="!(mcpTokens.data.value ?? []).length" class="muted-text">{{ ui('noMcpTokensYet') }}</p>
      </div>
    </section>
    <section v-if="user" class="management-section"><header class="section-heading"><div><span class="eyebrow">{{ ui('auditSection') }}</span><h2>{{ ui('accountActivity') }}</h2></div></header><div v-if="!(audit.data.value ?? []).length" class="muted-text">{{ ui('noAccountActivityYet') }}</div><div v-else class="audit-list"><div v-for="event in audit.data.value" :key="event.id"><div><strong>{{ auditLabel(event.action) }}</strong><small>{{ auditDetail(event) }}</small></div><span>{{ event.created_at ? new Date(event.created_at).toLocaleString(currentLocale()) : "" }}</span></div></div></section>
  </main>
</template>
