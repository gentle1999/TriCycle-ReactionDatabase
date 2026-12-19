import { computed, inject, provide, type InjectionKey } from "vue";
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

function createSession() {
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

  const accessByProject = computed(() => new Map(projects.value.map(project => [project.project_id, project])));

  function projectAccess(projectId: string) {
    return accessByProject.value.get(projectId) ?? null;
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
export type Session = ReturnType<typeof createSession>;
const sessionKey: InjectionKey<Session> = Symbol("session");

// The shell owns the single query observer and its outage recovery timer.
export function provideSession(): Session {
  const session = createSession();
  provide(sessionKey, session);
  return session;
}

export function useSession(): Session {
  const session = inject(sessionKey);
  if (!session) throw new Error("useSession requires provideSession in the application shell");
  return session;
}
