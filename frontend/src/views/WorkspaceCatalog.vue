<script setup lang="ts">
import { Search } from "@lucide/vue";
import { useQuery } from "@tanstack/vue-query";
import { computed, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";

import { api } from "@/api";
import ChemDoodleMolecule from "@/components/ChemDoodleMolecule.vue";
import FramesView from "@/components/FramesView.vue";
import { useProjectContext } from "@/composables/useProjectContext";
import { shortId } from "@/format";
import type { WorkspaceSource } from "@/types";

const props = defineProps<{ resource: "frames" | "topologies" }>();
const route = useRoute();
const router = useRouter();
const { catalogScope, organizationId, projectNames } = useProjectContext();
const pageSize = 24;
const page = computed(() => Math.max(1, Math.floor(Number(route.query.page) || 1)));
const term = computed(() => typeof route.query.search === "string" ? route.query.search : "");
const search = ref(term.value);
watch(term, value => { search.value = value; });
const entries = useQuery({
  queryKey: computed(() => ["workspace", props.resource, catalogScope.value?.key, term.value, page.value]),
  queryFn: ({ signal }) => {
    const params = new URLSearchParams({
      search: term.value, limit: String(pageSize + 1), offset: String((page.value - 1) * pageSize),
    });
    if (props.resource === "frames") params.set("include_frames", "true");
    if (organizationId.value) params.set("organization_id", organizationId.value);
    return api.workspaceCatalog(props.resource, params, signal);
  },
});
const items = computed(() => entries.data.value?.slice(0, pageSize) ?? []);
const frames = computed(() => items.value.flatMap(item => item.frame ? [item.frame] : []));
const sources = computed(() => new Map(items.value.map(item => [item.frame?.id, item.sources])));

function sourceLink(source: WorkspaceSource) {
  const query = { scope: catalogScope.value?.scope, project_id: source.project_id };
  return props.resource === "frames"
    ? { name: "calculation-detail", params: { frameId: source.id }, query }
    : { name: "topology-detail", params: { topologyId: source.id }, query };
}
function openFrame(id: string) {
  const source = sources.value.get(id)?.[0];
  if (source) void router.push(sourceLink(source));
}
function changePage(next: number) {
  void router.push({ query: { ...route.query, page: next > 1 ? next : undefined } });
}
function applySearch() {
  void router.push({ query: { ...route.query, search: search.value.trim() || undefined, page: undefined } });
}
</script>

<template>
  <section class="geometry-browser">
    <aside class="geometry-filter-sidebar">
      <header class="panel-heading">
        <span class="eyebrow">{{ resource === "frames" ? "CalculationFrame" : "MolecularTopology" }}</span>
        <h1>{{ resource === "frames" ? "计算帧" : "分子拓扑" }}</h1>
        <p v-if="resource === 'frames'">相同解析的计算帧只显示一次，点击项目名查看对应来源。</p>
      </header>
      <form class="geometry-filter-form" @submit.prevent="applySearch">
        <label class="search-field">
          <Search :size="15" aria-hidden="true" />
          <input v-model="search" type="search" maxlength="256" :placeholder="resource === 'frames' ? '文件名或标识' : 'SMILES 或标识'" aria-label="搜索记录">
        </label>
        <div class="filter-actions">
          <button class="command-button" :disabled="entries.isFetching.value">查询</button>
          <RouterLink class="command-button command-button-muted" :to="{ query: { scope: catalogScope?.scope } }">
            {{ resource === "frames" ? "原始文件" : "几何构象" }}
          </RouterLink>
        </div>
      </form>
    </aside>
    <section class="geometry-results" :aria-busy="entries.isFetching.value">
      <header class="geometry-results-header">
        <h2>{{ term || (resource === "frames" ? "全部计算帧" : "全部分子拓扑") }}</h2>
        <nav class="pagination-controls" aria-label="分页">
          <button class="command-button command-button-muted" :disabled="page === 1" @click="changePage(page - 1)">上一页</button>
          <span>第 {{ page }} 页</span>
          <button class="command-button command-button-muted" :disabled="(entries.data.value?.length ?? 0) <= pageSize" @click="changePage(page + 1)">下一页</button>
        </nav>
      </header>
      <div v-if="entries.error.value" class="notice" role="alert">{{ entries.error.value.message }}</div>
      <FramesView v-else-if="resource === 'frames'" embedded :frames="frames" :loading="entries.isPending.value" @open-frame="openFrame">
        <template #sources="{ frame }">
          <div class="source-links">
            <RouterLink v-for="source in sources.get(frame.id)" :key="source.id" :to="sourceLink(source)" :title="source.label" @click.stop @keydown.stop>
              {{ projectNames.get(source.project_id) }}
            </RouterLink>
          </div>
        </template>
      </FramesView>
      <div v-else-if="entries.isPending.value" class="workspace-loading"><div class="loading-block is-wide"></div></div>
      <div v-else-if="!items.length" class="workspace-empty">没有匹配的分子拓扑</div>
      <div v-else class="geometry-card-grid">
        <article v-for="{ key, sources: [source] } in items" :key="key" class="geometry-card-shell">
          <RouterLink class="geometry-card" :to="sourceLink(source)">
            <ChemDoodleMolecule :topology-id="source.id" :project-id="source.project_id" :label="source.label" :height="210" />
            <span class="geometry-card-title" :title="source.label">{{ source.label }}</span>
            <code>{{ shortId(source.id) }} · {{ projectNames.get(source.project_id) }}</code>
          </RouterLink>
        </article>
      </div>
    </section>
  </section>
</template>
