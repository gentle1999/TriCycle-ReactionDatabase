<script setup lang="ts">
import { ui, useMessage } from "@/i18n";
import { Braces, Cable, Check, Clipboard, Code2, ExternalLink, KeyRound, Waypoints } from "@lucide/vue";
import { computed, onBeforeUnmount, ref } from "vue";

import { ApiError, api, apiUrl } from "@/api";
import { mcpServerName } from "@/branding";
import { nexusxEndpoints, type NexusXEndpoint } from "@/nexusx";

const endpointIcons = {
  graphql: Braces,
  paginated: Code2,
  mcp: Cable,
  voyager: Waypoints,
};

const endpointDisplayOrder = ["graphql", "paginated-graphql", "voyager", "mcp"];
const displayedEndpoints = endpointDisplayOrder
  .map((id) => nexusxEndpoints.find((endpoint) => endpoint.id === id))
  .filter((endpoint): endpoint is NexusXEndpoint => endpoint !== undefined);

function endpointIcon(endpoint: NexusXEndpoint) {
  return endpointIcons[endpoint.icon];
}

const apiDocsUrl = apiUrl("/docs");
const mcpEndpoint = nexusxEndpoints.find((endpoint) => endpoint.id === "mcp");
if (!mcpEndpoint) throw new Error("MCP endpoint metadata is missing");

interface McpClientConfig {
  id: string;
  name: string;
  file: string;
  config: string;
  note: string;
}

const mcpUrl = mcpEndpoint.url;
const jsonConfig = (value: unknown): string => JSON.stringify(value, null, 2);
const mcpClientDefinitions: Array<Omit<McpClientConfig, "config"> & { build: (authorization: string) => unknown }> = [
  {
    id: "claude-desktop",
    name: "Claude Desktop",
    file: "claude_desktop_config.json",
    build: (authorization) => ({ mcpServers: { [mcpServerName]: { url: mcpUrl, headers: { Authorization: authorization } } } }),
    get note() { return ui("mergeTheJsonIntoTheClaudeDesktop"); },
  },
  {
    id: "cursor",
    name: "Cursor",
    file: ".cursor/mcp.json",
    build: (authorization) => ({ mcpServers: { [mcpServerName]: { url: mcpUrl, headers: { Authorization: authorization } } } }),
    get note() { return ui("saveToCursorMcpJsonInThe"); },
  },
  {
    id: "cline",
    name: "Cline",
    file: "cline_mcp_settings.json",
    build: (authorization) => ({ mcpServers: { [mcpServerName]: { url: mcpUrl, headers: { Authorization: authorization } } } }),
    get note() { return ui("clineSetup"); },
  },
  {
    id: "windsurf",
    name: "Windsurf",
    file: "~/.codeium/windsurf/mcp_config.json",
    build: (authorization) => ({ mcpServers: { [mcpServerName]: { serverUrl: mcpUrl, headers: { Authorization: authorization } } } }),
    get note() { return ui("mergeIntoWindsurfSMcpConfigJson"); },
  },
  {
    id: "vscode",
    name: "VS Code / Copilot",
    file: ".vscode/mcp.json",
    build: (authorization) => ({ servers: { [mcpServerName]: { type: "http", url: mcpUrl, headers: { Authorization: authorization } } } }),
    get note() { return ui("saveToVscodeMcpJsonInYour"); },
  },
  {
    id: "claude-code",
    name: "Claude Code",
    get file() { return ui("terminalCommand"); },
    build: (authorization) => `claude mcp add --transport http --header \"Authorization: ${authorization}\" ${mcpServerName} ${mcpUrl}`,
    get note() { return ui("runTheCommandInATerminalThen"); },
  },
];
const mcpAccessToken = ref<string | null>(null);
const mcpTokenName = ref("NexusX client");
const mcpTokenError = useMessage(null);
const mcpTokenBusy = ref(false);
const copiedMcpToken = ref(false);
const copiedMcpHeader = ref(false);
const mcpAuthorization = computed(() => `Bearer ${mcpAccessToken.value ?? "<token>"}`);
const mcpAuthorizationHeader = computed(() => `Authorization: ${mcpAuthorization.value}`);
const mcpClientConfigs = computed<McpClientConfig[]>(() => mcpClientDefinitions.map((client) => ({
  id: client.id,
  name: client.name,
  file: client.file,
  config: jsonConfig(client.build(mcpAuthorization.value)),
  note: client.note,
})));
const activeMcpClientId = ref(mcpClientConfigs.value[0].id);
const copiedMcpClientId = ref<string | null>(null);
const mcpCopyError = useMessage(null);
const copiedGraphqlEndpointId = ref<string | null>(null);
const graphqlCopyError = useMessage(null);
let mcpCopyResetTimer: number | undefined;
let graphqlCopyResetTimer: number | undefined;
const activeMcpClient = computed(
  () => mcpClientConfigs.value.find((client) => client.id === activeMcpClientId.value) ?? mcpClientConfigs.value[0],
);

function selectMcpClient(id: string): void {
  activeMcpClientId.value = id;
  copiedMcpClientId.value = null;
  mcpCopyError.value = null;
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

async function copyMcpConfig(): Promise<void> {
  const client = activeMcpClient.value;
  mcpCopyError.value = null;
  try {
    await copyText(client.config);
    copiedMcpClientId.value = client.id;
    if (mcpCopyResetTimer !== undefined) window.clearTimeout(mcpCopyResetTimer);
    mcpCopyResetTimer = window.setTimeout(() => {
      copiedMcpClientId.value = null;
    }, 1800);
  } catch {
    mcpCopyError.value = () => ui("configCopyBlocked");
  }
}

async function copyGraphqlExample(endpoint: NexusXEndpoint): Promise<void> {
  if (!endpoint.exampleQuery) return;
  graphqlCopyError.value = null;
  try {
    await copyText(endpoint.exampleQuery);
    copiedGraphqlEndpointId.value = endpoint.id;
    if (graphqlCopyResetTimer !== undefined) window.clearTimeout(graphqlCopyResetTimer);
    graphqlCopyResetTimer = window.setTimeout(() => {
      copiedGraphqlEndpointId.value = null;
    }, 1800);
  } catch {
    graphqlCopyError.value = () => ui("queryCopyBlocked");
  }
}

async function generateMcpToken(): Promise<void> {
  mcpTokenBusy.value = true;
  mcpTokenError.value = null;
  try {
    const result = await api.createMcpToken({ name: mcpTokenName.value.trim() || "NexusX client" });
    if (!result) throw new Error("MCP token response was empty");
    mcpAccessToken.value = result.access_token;
    copiedMcpToken.value = false;
    copiedMcpHeader.value = false;
  } catch (error) {
    mcpTokenError.value = () => error instanceof ApiError ? error.message : ui("couldNotCreateMcpToken");
  } finally {
    mcpTokenBusy.value = false;
  }
}

async function copyMcpToken(): Promise<void> {
  if (!mcpAccessToken.value) return;
  try {
    await copyText(mcpAccessToken.value);
    copiedMcpToken.value = true;
  } catch {
    mcpTokenError.value = () => ui("tokenCopyBlocked");
  }
}

async function copyMcpHeader(): Promise<void> {
  try {
    await copyText(mcpAuthorizationHeader.value);
    copiedMcpHeader.value = true;
  } catch {
    mcpTokenError.value = () => ui("authCopyBlocked");
  }
}

onBeforeUnmount(() => {
  if (mcpCopyResetTimer !== undefined) window.clearTimeout(mcpCopyResetTimer);
  if (graphqlCopyResetTimer !== undefined) window.clearTimeout(graphqlCopyResetTimer);
});
</script>

<template>
  <main class="nexusx-page" aria-labelledby="nexusx-page-title">
    <header class="page-heading">
      <span class="eyebrow">{{ ui('transportsSection') }}</span>
      <h1 id="nexusx-page-title">{{ ui('nexusx') }}</h1>
      <p>{{ ui('nexusxIntro') }}</p>
    </header>

    <section class="nexusx-launch-band" :aria-label="ui('nexusxStartupTips')">
      <div>
        <span class="eyebrow">{{ ui('servicesSection') }}</span>
        <h2>{{ ui('developerEndpoints') }}</h2>
        <p>{{ ui('endpointRouting') }}</p>
        <div class="nexusx-runtime-list">
          <span><strong>{{ ui('recommended') }}</strong> <code>make serve</code> + <code>make serve-frontend</code></span>
          <span><strong>{{ ui('standaloneDemo') }}</strong> <code>make serve-nexusx</code>{{ ui('avoidRunningBothServicesOnPort') }}</span>
        </div>
      </div>
      <a class="command-button nexusx-docs-link" :href="apiDocsUrl" target="_blank" rel="noreferrer">
        {{ ui('projectApiDocs') }} <ExternalLink :size="14" aria-hidden="true" />
      </a>
    </section>

    <section class="nexusx-endpoint-grid" :aria-label="ui('nexusxServices')">
      <article
        v-for="endpoint in displayedEndpoints"
        :key="endpoint.id"
        class="nexusx-endpoint-card"
        :class="`nexusx-endpoint-card--${endpoint.id}`"
      >
        <header class="nexusx-endpoint-heading">
          <span class="nexusx-endpoint-icon" aria-hidden="true"><component :is="endpointIcon(endpoint)" :size="19" /></span>
          <div>
            <span class="eyebrow">{{ endpoint.kind }}</span>
            <h2>{{ endpoint.name }}</h2>
          </div>
        </header>
        <p>{{ endpoint.description }}</p>
        <dl class="nexusx-endpoint-details">
          <div>
            <dt>{{ ui('purpose') }}</dt>
            <dd>{{ endpoint.purpose }}</dd>
          </div>
          <div>
            <dt>{{ ui('usage') }}</dt>
            <dd>{{ endpoint.usage }}</dd>
          </div>
          <div>
            <dt>{{ ui('response') }}</dt>
            <dd>{{ endpoint.output }}</dd>
          </div>
          <div>
            <dt>{{ ui('bestFor') }}</dt>
            <dd>{{ endpoint.mode }}</dd>
          </div>
        </dl>
        <section v-if="endpoint.exampleQuery" class="nexusx-graphql-start" :aria-label="ui('graphqlStarterQuery')">
          <header class="nexusx-graphql-start-heading">
            <div>
              <span class="eyebrow">{{ ui('startHere') }}</span>
              <h3>{{ ui('starterQuery') }}</h3>
            </div>
            <button class="command-button nexusx-copy-button" type="button" @click="copyGraphqlExample(endpoint)">
              <Check v-if="copiedGraphqlEndpointId === endpoint.id" :size="14" aria-hidden="true" />
              <Clipboard v-else :size="14" aria-hidden="true" />
              {{ copiedGraphqlEndpointId === endpoint.id ? ui('copied') : ui('copyQuery') }}
            </button>
          </header>
          <p>{{ ui('starterQueryHelp') }}</p>
          <pre class="nexusx-graphql-snippet"><code>{{ endpoint.exampleQuery }}</code></pre>
          <p v-if="graphqlCopyError" class="nexusx-mcp-copy-error" role="alert">{{ graphqlCopyError }}</p>
        </section>
        <section v-if="endpoint.id === 'mcp'" class="nexusx-mcp-config" aria-labelledby="mcp-config-title">
          <header class="nexusx-mcp-config-heading">
            <div>
              <span class="eyebrow">{{ ui('clientSetup') }}</span>
              <h3 id="mcp-config-title">{{ ui('copyClientConfiguration') }}</h3>
            </div>
            <code>{{ endpoint.url }}</code>
          </header>
          <section class="nexusx-mcp-token-panel" aria-labelledby="mcp-token-title">
            <div class="nexusx-mcp-token-heading">
              <div>
                <span class="eyebrow">{{ ui('authSection') }}</span>
                <h4 id="mcp-token-title">{{ ui('signInToGenerateAnMcpToken') }}</h4>
              </div>
              <KeyRound :size="18" aria-hidden="true" />
            </div>
            <p class="nexusx-mcp-token-help">{{ ui('externalClientAuth') }}</p>
            <div class="nexusx-mcp-token-actions">
              <label>{{ ui('tokenName') }}<input v-model="mcpTokenName" maxlength="128" /></label>
              <button class="command-button" type="button" :disabled="mcpTokenBusy" @click="generateMcpToken">
                {{ mcpTokenBusy ? ui('generating') : ui('generateToken') }}
              </button>
            </div>
            <div v-if="mcpAccessToken" class="nexusx-mcp-token-result">
              <span class="eyebrow">{{ ui('newTokenOnly') }}</span>
              <code class="nexusx-mcp-token-value">{{ mcpAccessToken }}</code>
              <div class="nexusx-mcp-token-copy-actions">
                <button class="command-button" type="button" @click="copyMcpToken">
                  <Check v-if="copiedMcpToken" :size="14" aria-hidden="true" />
                  <Clipboard v-else :size="14" aria-hidden="true" />
                  {{ copiedMcpToken ? ui('tokenCopiedLabel') : ui('copyToken') }}
                </button>
                <button class="command-button" type="button" @click="copyMcpHeader">
                  <Check v-if="copiedMcpHeader" :size="14" aria-hidden="true" />
                  <Clipboard v-else :size="14" aria-hidden="true" />
                  {{ copiedMcpHeader ? ui('headerCopied') : ui('copyAuthorization') }}
                </button>
              </div>
              <p class="nexusx-mcp-token-header"><code>{{ mcpAuthorizationHeader }}</code></p>
              <p class="nexusx-mcp-token-warning">{{ ui('theServerWillNotShowTheToken') }}</p>
            </div>
            <p v-if="mcpTokenError" class="nexusx-mcp-copy-error" role="alert">{{ mcpTokenError }}</p>
          </section>
          <div class="nexusx-mcp-client-tabs" role="tablist" :aria-label="ui('mcpClient')">
            <button
              v-for="client in mcpClientConfigs"
              :id="`mcp-client-${client.id}`"
              :key="client.id"
              class="nexusx-mcp-client-tab"
              :class="{ 'is-active': activeMcpClient.id === client.id }"
              type="button"
              role="tab"
              :aria-selected="activeMcpClient.id === client.id"
              @click="selectMcpClient(client.id)"
            >
              {{ client.name }}
            </button>
          </div>
          <pre class="nexusx-mcp-snippet"><code>{{ activeMcpClient.config }}</code></pre>
          <div class="nexusx-mcp-config-footer">
            <span>{{ ui('fileLabel') }}<code>{{ activeMcpClient.file }}</code></span>
            <button class="command-button nexusx-copy-button" type="button" @click="copyMcpConfig">
              <Check v-if="copiedMcpClientId === activeMcpClient.id" :size="14" aria-hidden="true" />
              <Clipboard v-else :size="14" aria-hidden="true" />
              {{ copiedMcpClientId === activeMcpClient.id ? ui('copied') : ui('copyConfiguration') }}
            </button>
          </div>
          <p class="nexusx-mcp-client-note">{{ activeMcpClient.note }}</p>
          <p v-if="mcpCopyError" class="nexusx-mcp-copy-error" role="alert">{{ mcpCopyError }}</p>
          <p class="nexusx-mcp-auth-note">{{ ui('theConfigurationAlreadyIncludes') }} <code>Authorization: Bearer &lt;token&gt;</code>{{ ui('tokenPlaceholderHelp') }}</p>
        </section>
        <div class="nexusx-endpoint-meta">
          <span>{{ endpoint.request }}</span>
          <code>{{ endpoint.path }}</code>
        </div>
        <a class="command-button nexusx-open-link" :href="endpoint.url" target="_blank" rel="noreferrer">
          {{ ui('openEndpoint') }} <ExternalLink :size="14" aria-hidden="true" />
        </a>
        <code class="nexusx-endpoint-url">{{ endpoint.url }}</code>
      </article>
    </section>

    <p class="nexusx-note">{{ ui('endpointPermissions') }}</p>
  </main>
</template>
