import { useQuery } from "@tanstack/vue-query";
import { computed, shallowRef, watch, type Ref } from "vue";

import type { UploadBatch, UploadBatchItemStatus } from "@/types";
import { api } from "@/api";
import { queueTaskFromRemote, taskCounts, PAGE_SIZE, type LocalQueue } from "@/uploads/tasks";

export function useUploadItems(batch: Readonly<Ref<UploadBatch | null>>, queue: Readonly<Ref<LocalQueue | null>>) {
  const statusFilter = shallowRef<UploadBatchItemStatus | "all">("all");
  const queuePage = shallowRef(0);
  const remoteMode = computed(() => queue.value === null);
  const tasks = computed(() => queue.value?.tasks ?? []);
  const batchCounters = computed(() => taskCounts(tasks.value, remoteMode.value ? batch.value : null));
  const filteredTasks = computed(() => statusFilter.value === "all"
    ? tasks.value : tasks.value.filter(task => task.status === statusFilter.value));

  watch(statusFilter, () => { queuePage.value = 0; });
  watch(() => batch.value?.id, () => {
    queuePage.value = 0;
    statusFilter.value = "all";
  });

  const remote = useQuery({
    queryKey: computed(() => ["uploads", "items", batch.value?.id, {
      projectId: batch.value?.project_id,
      status: statusFilter.value === "all" ? undefined : statusFilter.value,
      offset: queuePage.value * PAGE_SIZE,
      limit: PAGE_SIZE,
    }] as const),
    enabled: computed(() => remoteMode.value && Boolean(batch.value)),
    queryFn: ({ signal, queryKey: [, , id, params] }) =>
      api.uploadBatchItems(id!, { ...params, projectId: params.projectId! }, signal),
    gcTime: 0,
    retry: false,
  });
  const filteredTotal = computed(() => remoteMode.value ? remote.data.value?.total ?? 0 : filteredTasks.value.length);
  const pageCount = computed(() => Math.max(1, Math.ceil(filteredTotal.value / PAGE_SIZE)));
  watch([pageCount, () => remote.data.value?.total], ([count]) => {
    if ((!remoteMode.value || remote.data.value) && queuePage.value >= count) queuePage.value = count - 1;
  });
  const visibleTasks = computed(() => {
    if (remoteMode.value) return remote.data.value?.items.map(item => queueTaskFromRemote(item)) ?? [];
    const start = queuePage.value * PAGE_SIZE;
    return filteredTasks.value.slice(start, start + PAGE_SIZE);
  });
  const totalBytes = computed(() => tasks.value.reduce((total, task) => total + task.size, 0));
  const uploadedBytes = computed(() => queue.value?.uploadedBytes ?? 0);
  const overallPercent = computed(() => totalBytes.value ? Math.round(uploadedBytes.value / totalBytes.value * 100) : 0);

  return {
    remoteMode, statusFilter, queuePage, visibleTasks, pageCount, filteredTotal, batchCounters,
    totalBytes, uploadedBytes, overallPercent, loadingItems: remote.isLoading, itemsError: remote.error,
    refreshRemoteItems: () => remote.refetch(),
  };
}
