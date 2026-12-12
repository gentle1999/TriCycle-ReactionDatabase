import { computed } from "vue";
import { useQuery } from "@tanstack/vue-query";

import { api } from "@/api";

const SESSION_KEY = ["session"] as const;

export const sessionQuery = {
  queryKey: SESSION_KEY,
  queryFn: async ({ signal }: { signal: AbortSignal }) => {
    const user = await api.currentUser(signal);
    return { user, projects: user?.projects ?? await api.publicProjects(signal) };
  },
  staleTime: 60_000,
};

export function useSession() {
  const query = useQuery({
    ...sessionQuery,
    retry: (failureCount, error) => {
      // Authentication failures are a valid anonymous state, not a retryable outage.
      if (error instanceof Error && /^401\b/.test(error.message)) return false;
      return failureCount < 2;
    },
    refetchInterval: (activeQuery) => activeQuery.state.status === "error" ? 2_000 : false,
  });

  const user = computed(() => query.data.value?.user ?? null);
  const projects = computed(() => query.data.value?.projects ?? []);
  const isAuthenticated = computed(() => user.value !== null);

  function projectAccess(projectId: string) {
    return projects.value.find((project) => project.project_id === projectId) ?? null;
  }

  function can(projectId: string | null, permission: string): boolean {
    if (!projectId) return false;
    return projectAccess(projectId)?.permissions.includes(permission) ?? false;
  }

  return {
    user,
    projects,
    identity: computed(() => user.value?.identity ?? null),
    isAuthenticated,
    isLoading: query.isLoading,
    error: query.error,
    refresh: query.refetch,
    projectAccess,
    can,
  };
}

export { SESSION_KEY };
