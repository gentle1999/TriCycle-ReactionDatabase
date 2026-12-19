import { useQuery, type QueryClient } from "@tanstack/vue-query";
import { computed, shallowRef, toValue, watch, type MaybeRefOrGetter } from "vue";

import { api } from "@/api";
import { useProjectContext } from "./useProjectContext";

export const HISTORY_PAGE_SIZE = 8;

export function invalidateUploadHistory(client: QueryClient, projectId: string) {
  return client.invalidateQueries({
    queryKey: ["uploads", "history"],
    predicate: ({ queryKey: [, , target] }) => {
      if (!target || typeof target !== "object") return false;
      return ("owner" in target && target.owner === projectId)
        || ("projects" in target && Array.isArray(target.projects) && target.projects.includes(projectId));
    },
  });
}

export function useUploadHistory(destination: MaybeRefOrGetter<string>) {
  const { catalogScope } = useProjectContext();
  const owner = computed(() => catalogScope.value ? null : toValue(destination));
  const offset = shallowRef(0);
  watch([owner, () => catalogScope.value?.key], () => { offset.value = 0; });
  const history = useQuery({
    queryKey: computed(() => ["uploads", "history", {
      scope: catalogScope.value?.scope, projects: catalogScope.value?.projectIds, owner: owner.value, offset: offset.value,
    }] as const),
    enabled: computed(() => Boolean(catalogScope.value || owner.value)),
    queryFn: ({ signal, queryKey: [, , params] }) => params.scope
      ? api.workspaceUploads(params.scope, params.offset, signal)
      : api.uploadBatches({ projectId: params.owner!, limit: HISTORY_PAGE_SIZE, offset: params.offset }, signal),
    retry: false,
  });

  return {
    offset,
    total: computed(() => history.data.value?.total ?? 0),
    batches: computed(() => history.data.value?.items ?? []),
    loading: history.isLoading,
    refresh: () => history.refetch(),
  };
}
