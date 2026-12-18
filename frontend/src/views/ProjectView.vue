<script setup lang="ts">
import { ui, currentLocale, useMessage } from "@/i18n";
import { Check, Copy, MailPlus, RefreshCw, Search, UserPlus, X } from "@lucide/vue";
import { computed, ref, watch } from "vue";
import { RouterLink, useRoute } from "vue-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/vue-query";

import { ApiError, api } from "@/api";
import DatabaseTotals from "@/components/DatabaseTotals.vue";
import { useSession } from "@/composables/useSession";
import type { AuditEventView } from "@/types";

const route = useRoute();
const session = useSession();
const queryClient = useQueryClient();
const projectId = computed(() => typeof route.params.projectId === "string" ? route.params.projectId : null);
const project = computed(() => session.projectAccess(projectId.value ?? ""));
const enabled = computed(() => projectId.value !== null && project.value !== null);
const isMembersRoute = computed(() => route.name === "project-members");
const canManage = computed(() => project.value?.permissions.includes("project:manage") ?? false);
const formError = useMessage(null);
const inviteForm = ref({ email: "", role: "viewer", expires_in_days: 7 });
const createdInviteUrl = ref<string | null>(null);
const copyMessage = useMessage(null);
const memberRole = ref<Record<string, string>>({});
const showAddMember = ref(false);
const memberSearch = ref("");
const addMemberForm = ref({ user_id: "", role: "viewer" });
const invitationFilter = ref("all");

const members = useQuery({
  queryKey: computed(() => ["project-members", projectId.value]),
  queryFn: ({ signal }) => api.projectMembers(projectId.value ?? "", signal),
  enabled: computed(() => enabled.value && isMembersRoute.value && canManage.value),
  staleTime: 15_000,
});
const userDirectory = useQuery({
  queryKey: computed(() => ["project-user-directory", projectId.value, memberSearch.value.trim()]),
  queryFn: ({ signal }) => api.users({ projectId: projectId.value ?? undefined, query: memberSearch.value.trim(), limit: 50 }, signal),
  enabled: computed(() => enabled.value && isMembersRoute.value && canManage.value && showAddMember.value),
  staleTime: 15_000,
});
const invitations = useQuery({
  queryKey: computed(() => ["project-invitations", projectId.value]),
  queryFn: ({ signal }) => api.projectInvitations(projectId.value ?? "", signal),
  enabled: computed(() => enabled.value && isMembersRoute.value && canManage.value),
  staleTime: 15_000,
});
const audit = useQuery({
  queryKey: computed(() => ["project-audit", projectId.value]),
  queryFn: ({ signal }) => api.projectAudit(projectId.value ?? "", {}, signal),
  enabled: computed(() => enabled.value && isMembersRoute.value && canManage.value),
  staleTime: 15_000,
});

function invalidateMembers(): Promise<void> {
  return Promise.all([
    queryClient.invalidateQueries({ queryKey: ["project-members", projectId.value] }),
    queryClient.invalidateQueries({ queryKey: ["project-invitations", projectId.value] }),
    queryClient.invalidateQueries({ queryKey: ["project-audit", projectId.value] }),
    queryClient.invalidateQueries({ queryKey: ["session"] }),
  ]).then(() => undefined);
}

const roleMutation = useMutation({
  mutationFn: ({ userId, role }: { userId: string; role: string }) => api.updateProjectMember(projectId.value ?? "", userId, role),
  onSuccess: invalidateMembers,
  onError: (error) => { formError.value = () => error instanceof ApiError ? error.message : ui("couldNotUpdateMemberRole"); },
});
const removeMutation = useMutation({
  mutationFn: (userId: string) => api.removeProjectMember(projectId.value ?? "", userId),
  onSuccess: invalidateMembers,
  onError: (error) => { formError.value = () => error instanceof ApiError ? error.message : ui("couldNotRemoveMember"); },
});
const inviteMutation = useMutation({
  mutationFn: () => api.createProjectInvitation(projectId.value ?? "", inviteForm.value),
  onSuccess: async (result) => {
    createdInviteUrl.value = result?.accept_url ?? null;
    copyMessage.value = null;
    inviteForm.value = { email: "", role: "viewer", expires_in_days: 7 };
    formError.value = result?.delivery_status === "failed"
      ? (result.delivery_error ?? ui("inviteResendHint"))
      : null;
    await invalidateMembers();
  },
  onError: (error) => { formError.value = () => error instanceof ApiError ? error.message : ui("couldNotCreateInvitation"); },
});
const revokeInviteMutation = useMutation({
  mutationFn: (invitationId: string) => api.revokeProjectInvitation(projectId.value ?? "", invitationId),
  onSuccess: invalidateMembers,
  onError: (error) => { formError.value = () => error instanceof ApiError ? error.message : ui("couldNotRevokeInvitation"); },
});
const resendInviteMutation = useMutation({
  mutationFn: (invitationId: string) => api.resendProjectInvitation(projectId.value ?? "", invitationId),
  onSuccess: async (result) => {
    createdInviteUrl.value = result?.accept_url ?? null;
    copyMessage.value = null;
    formError.value = () => result?.delivery_status === "failed" ? (result.delivery_error ?? ui("invitationDeliveryFailed")) : null;
    await invalidateMembers();
  },
  onError: (error) => { formError.value = () => error instanceof ApiError ? error.message : ui("couldNotResendInvitation"); },
});
const addMemberMutation = useMutation({
  mutationFn: () => api.addProjectMember(projectId.value ?? "", addMemberForm.value),
  onSuccess: async () => {
    addMemberForm.value = { user_id: "", role: "viewer" };
    memberSearch.value = "";
    showAddMember.value = false;
    formError.value = null;
    await invalidateMembers();
    await queryClient.invalidateQueries({ queryKey: ["project-user-directory", projectId.value] });
  },
  onError: (error) => { formError.value = () => error instanceof ApiError ? error.message : ui("couldNotAddMember"); },
});

const availableUsers = computed(() => (userDirectory.data.value?.items ?? []).filter((item) => !item.project_role && !item.is_service_account));
const visibleInvitations = computed(() => (invitations.data.value ?? []).filter((invitation) => {
  if (invitationFilter.value === "all") return true;
  if (invitationFilter.value === "accepted") return Boolean(invitation.accepted_at);
  if (invitationFilter.value === "revoked") return Boolean(invitation.revoked_at);
  if (invitationFilter.value === "expired") return !invitation.accepted_at && !invitation.revoked_at && new Date(invitation.expires_at) < new Date();
  if (invitationFilter.value === "failed") return !invitation.accepted_at && !invitation.revoked_at && invitation.delivery_status === "failed";
  return !invitation.accepted_at && !invitation.revoked_at && new Date(invitation.expires_at) >= new Date();
}));

watch(() => members.data.value, (items) => {
  for (const member of items ?? []) memberRole.value[member.user_id] = member.role;
}, { immediate: true });

function updateRole(userId: string): void {
  const role = memberRole.value[userId];
  if (role) roleMutation.mutate({ userId, role });
}

function removeMember(userId: string, name: string): void {
  if (window.confirm(ui("removeMember", name))) removeMutation.mutate(userId);
}

function toggleAddMember(): void {
  showAddMember.value = !showAddMember.value;
  memberSearch.value = "";
  addMemberForm.value = { user_id: "", role: "viewer" };
  formError.value = null;
}

function addMember(): void {
  if (addMemberForm.value.user_id) addMemberMutation.mutate();
}

function roleLabel(role: string | null | undefined): string {
  return role === "manager" ? ui("administrator") : role === "contributor" ? ui("contributor") : ui("viewer");
}

function invitationStatus(invitation: { accepted_at: string | null; revoked_at: string | null; expires_at: string; delivery_status: string }): string {
  if (invitation.accepted_at) return ui("accepted");
  if (invitation.revoked_at) return ui("revoked");
  if (new Date(invitation.expires_at) < new Date()) return ui("expired");
  if (invitation.delivery_status === "failed") return ui("deliveryFailed");
  if (invitation.delivery_status === "sent") return ui("emailSent");
  return ui("awaitingAcceptance");
}

function invitationClass(invitation: { accepted_at: string | null; revoked_at: string | null; expires_at: string; delivery_status: string }): string {
  if (invitation.accepted_at) return "status-pill";
  if (invitation.revoked_at || new Date(invitation.expires_at) < new Date()) return "status-pill muted";
  if (invitation.delivery_status === "failed") return "status-pill danger";
  return "status-pill";
}

async function copyInviteUrl(): Promise<void> {
  if (!createdInviteUrl.value) return;
  copyMessage.value = null;
  // navigator.clipboard only exists in secure contexts (HTTPS/localhost);
  // degrade with a manual-copy hint when served over plain HTTP on a LAN host.
  if (!navigator.clipboard?.writeText) {
    copyMessage.value = () => ui("linkCopyBlocked");
    return;
  }
  try {
    await navigator.clipboard.writeText(createdInviteUrl.value);
    copyMessage.value = () => ui("invitationLinkCopied");
  } catch {
    copyMessage.value = () => ui("linkCopyBlocked");
  }
}

const auditLabels: Record<string, string> = {
  get "project.created"() { return ui("createProject"); },
  get "project.updated"() { return ui("updateProject"); },
  get "project.member.added"() { return ui("addMember"); },
  get "project.member.role_changed"() { return ui("changeMemberRole"); },
  get "project.member.removed"() { return ui("removeMemberLabel"); },
  get "project.invitation.created"() { return ui("createInvitation"); },
  get "project.invitation.delivery_failed"() { return ui("invitationDeliveryFailedLabel"); },
  get "project.invitation.accepted"() { return ui("acceptInvitation"); },
  get "project.invitation.revoked"() { return ui("revokeInvitation"); },
};

function auditLabel(action: string): string {
  return auditLabels[action] ?? action;
}

function auditDetail(event: AuditEventView): string {
  const metadata = event.metadata_json;
  const values = [metadata.name, metadata.email, metadata.role, metadata.status]
    .filter((value): value is string => typeof value === "string" && value.length > 0);
  return values.join(" · ") || event.entity_type;
}
</script>

<template>
  <main class="project-page" aria-labelledby="project-page-title">
    <section v-if="!project" class="state-page" role="alert">
      <span class="eyebrow">{{ ui('accessDenied') }}</span><h1 id="project-page-title">{{ ui('projectUnavailable') }}</h1><p>{{ ui('thisSessionHasNoAccessToThe') }}</p><RouterLink class="command-button" :to="{ name: 'projects' }">{{ ui('backToProjects') }}</RouterLink>
    </section>
    <template v-else>
      <header class="page-heading"><span class="eyebrow">{{ project.organization_name }}</span><h1 id="project-page-title">{{ project.project_name }}</h1><p>{{ project.project_slug }} · {{ project.is_public ? ui('public') : ui('private') }} · {{ project.project_role || project.organization_role || ui('readOnlyAccess') }}</p></header>
      <nav class="project-links" :aria-label="ui('projectNavigation')"><RouterLink :to="{ name: 'project', params: { projectId: project.project_id }, query: { project_id: project.project_id } }">{{ ui('overview') }}</RouterLink><RouterLink v-if="canManage" :to="{ name: 'project-members', params: { projectId: project.project_id }, query: { project_id: project.project_id } }">{{ ui('membersAndInvitations') }}</RouterLink></nav>

      <template v-if="!isMembersRoute">
        <DatabaseTotals :project-id="project.project_id" overview />
        <section class="project-permissions"><header class="section-heading"><div><span class="eyebrow">{{ ui('capabilities') }}</span><h2>{{ ui('currentPermissions') }}</h2></div></header><div class="permission-list"><span v-for="permission in project.permissions" :key="permission">{{ permission }}</span></div></section>
      </template>

      <template v-else-if="!canManage">
        <section class="state-page project-blocked"><h2>{{ ui('noPermissionToManageMembers') }}</h2><p>{{ ui('memberPermissions') }}</p></section>
      </template>
      <template v-else>
        <p v-if="formError" class="error-text" role="alert">{{ formError }}</p>
        <section class="management-form invite-form-panel">
          <div class="form-panel-heading"><div><span class="eyebrow">{{ ui('inviteSection') }}</span><h2>{{ ui('inviteAMember') }}</h2><p>{{ ui('inviteesCanSignInAndUseA') }}</p></div><MailPlus :size="20" aria-hidden="true" /></div>
          <form class="form-grid" @submit.prevent="inviteMutation.mutate()">
            <label>{{ ui('email') }}<input v-model="inviteForm.email" type="email" required placeholder="name@example.com" /></label>
            <label>{{ ui('role') }}<select v-model="inviteForm.role"><option value="viewer">{{ ui('viewer') }}</option><option value="contributor">{{ ui('contributor') }}</option><option value="manager">{{ ui('administrator') }}</option></select></label>
            <label>{{ ui('validForDays') }}<input v-model.number="inviteForm.expires_in_days" type="number" min="1" max="30" required /></label>
            <button class="command-button" type="submit" :disabled="inviteMutation.isPending.value"><MailPlus :size="15" aria-hidden="true" />{{ inviteMutation.isPending.value ? ui('generating') : ui('generateInvitationLink') }}</button>
          </form>
          <div v-if="createdInviteUrl" class="invite-result">
            <strong>{{ ui('invitationLinkCreated') }}</strong>
            <div class="invite-link-row"><code>{{ createdInviteUrl }}</code><button class="icon-button" type="button" :title="ui('copyInvitationLink')" :aria-label="ui('copyInvitationLink')" @click="copyInviteUrl"><Check v-if="copyMessage === ui('invitationLinkCopied')" :size="15" aria-hidden="true" /><Copy v-else :size="15" aria-hidden="true" /></button></div>
            <p v-if="copyMessage" class="success-text">{{ copyMessage }}</p>
          </div>
        </section>

        <section class="management-section">
          <header class="section-heading"><div><span class="eyebrow">{{ ui('membersSection') }}</span><h2>{{ ui('projectMembers') }}</h2></div><div class="section-heading-actions"><span>{{ ui('members', members.data.value?.length ?? "—") }}</span><button class="text-button" type="button" @click="toggleAddMember"><X v-if="showAddMember" :size="14" aria-hidden="true" /><UserPlus v-else :size="14" aria-hidden="true" />{{ showAddMember ? ui('cancelAdding') : ui('addExistingUser') }}</button></div></header>
          <div v-if="showAddMember" class="add-member-panel">
            <div class="add-member-search"><Search :size="15" aria-hidden="true" /><label for="member-directory-search">{{ ui('searchUsersWhoHaveSignedIn') }}</label><input id="member-directory-search" v-model="memberSearch" type="search" :placeholder="ui('nameOrEmail')" /></div>
            <div v-if="userDirectory.isLoading.value" class="muted-text">{{ ui('findingUsers') }}</div>
            <div v-else-if="userDirectory.error.value" class="error-text" role="alert">{{ ui('userDirectoryError') }}</div>
            <div v-else-if="!availableUsers.length" class="muted-text">{{ ui('noEligibleUsers') }}</div>
            <form v-else class="add-member-controls" @submit.prevent="addMember">
              <label for="project-member-user">{{ ui('user') }}<select id="project-member-user" v-model="addMemberForm.user_id" :aria-label="ui('userToAdd')" required><option value="" disabled>{{ ui('selectUser') }}</option><option v-for="item in availableUsers" :key="item.id" :value="item.id">{{ item.display_name }}{{ item.primary_email ? ` · ${item.primary_email}` : "" }}</option></select></label>
              <label>{{ ui('role') }}<select v-model="addMemberForm.role"><option value="viewer">{{ ui('viewer') }}</option><option value="contributor">{{ ui('contributor') }}</option><option value="manager">{{ ui('administrator') }}</option></select></label>
              <button class="command-button" type="submit" :disabled="addMemberMutation.isPending.value || !addMemberForm.user_id"><UserPlus :size="15" aria-hidden="true" />{{ addMemberMutation.isPending.value ? ui('adding') : ui('addMember') }}</button>
            </form>
          </div>
          <div v-if="members.isLoading.value" class="muted-text">{{ ui('loadingMembers') }}</div>
          <div v-else-if="members.error.value" class="error-text" role="alert">{{ ui('membersLoadError') }}</div>
          <div v-else-if="!(members.data.value ?? []).length" class="muted-text">{{ ui('noProjectMembersYet') }}</div>
          <div v-else class="data-table"><div v-for="member in members.data.value ?? []" :key="member.user_id" class="data-row"><div><strong>{{ member.display_name }}</strong><small>{{ member.primary_email || ui('emailUnavailable') }} · {{ roleLabel(member.role) }}</small></div><select v-model="memberRole[member.user_id]" :aria-label="ui('roleFor', member.display_name)" @change="updateRole(member.user_id)"><option value="viewer">{{ ui('viewer') }}</option><option value="contributor">{{ ui('contributor') }}</option><option value="manager">{{ ui('administrator') }}</option></select><button class="text-button danger" type="button" :disabled="removeMutation.isPending.value" @click="removeMember(member.user_id, member.display_name)">{{ ui('remove') }}</button></div></div>
        </section>

        <section class="management-section">
          <header class="section-heading"><div><span class="eyebrow">{{ ui('invitationSection') }}</span><h2>{{ ui('invitationHistory') }}</h2></div><label class="compact-filter"><span class="sr-only">{{ ui('invitationStatus') }}</span><select v-model="invitationFilter" :aria-label="ui('invitationStatus')"><option value="all">{{ ui('allStatuses') }}</option><option value="active">{{ ui('awaitingAcceptance') }}</option><option value="failed">{{ ui('deliveryFailed') }}</option><option value="expired">{{ ui('expired') }}</option><option value="accepted">{{ ui('accepted') }}</option><option value="revoked">{{ ui('revoked') }}</option></select></label></header>
          <div v-if="invitations.isLoading.value" class="muted-text">{{ ui('loadingInvitations') }}</div>
          <div v-else-if="invitations.error.value" class="error-text" role="alert">{{ ui('invitationsLoadError') }}</div>
          <div v-else-if="!visibleInvitations.length" class="muted-text">{{ ui('noMatchingInvitations') }}</div>
          <div v-else class="data-table"><div v-for="invitation in visibleInvitations" :key="invitation.id" class="data-row"><div><strong>{{ invitation.email }}</strong><small>{{ ui('invitationSummary', roleLabel(invitation.role), new Date(invitation.expires_at).toLocaleDateString(currentLocale()), invitation.delivery_error || "") }}</small></div><span :class="invitationClass(invitation)">{{ invitationStatus(invitation) }}</span><template v-if="!invitation.accepted_at && !invitation.revoked_at"><button v-if="invitation.delivery_status === 'failed' || new Date(invitation.expires_at) < new Date()" class="text-button" type="button" :disabled="resendInviteMutation.isPending.value" @click="resendInviteMutation.mutate(invitation.id)"><RefreshCw :size="14" aria-hidden="true" />{{ ui('resend') }}</button><button class="text-button danger" type="button" :disabled="revokeInviteMutation.isPending.value" @click="revokeInviteMutation.mutate(invitation.id)">{{ ui('revoke') }}</button></template></div></div>
        </section>
        <section class="management-section"><header class="section-heading"><div><span class="eyebrow">{{ ui('auditSection') }}</span><h2>{{ ui('projectActivity') }}</h2></div><span>{{ ui('records', audit.data.value?.length ?? "—") }}</span></header><div v-if="audit.isLoading.value" class="muted-text">{{ ui('loadingActivity') }}</div><div v-else-if="!(audit.data.value ?? []).length" class="muted-text">{{ ui('noProjectActivityYet') }}</div><div v-else class="audit-list"><div v-for="event in audit.data.value" :key="event.id"><div><strong>{{ auditLabel(event.action) }}</strong><small>{{ auditDetail(event) }}</small></div><span>{{ event.created_at ? new Date(event.created_at).toLocaleString(currentLocale()) : "" }}</span></div></div></section>
      </template>
    </template>
  </main>
</template>
