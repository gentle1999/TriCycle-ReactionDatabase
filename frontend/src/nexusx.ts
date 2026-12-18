import { ui } from "@/i18n";
export type NexusXEndpointIcon = "graphql" | "paginated" | "mcp" | "voyager";

export interface NexusXEndpoint {
  id: string;
  name: string;
  kind: string;
  description: string;
  purpose: string;
  usage: string;
  output: string;
  mode: string;
  exampleQuery?: string;
  request: string;
  path: string;
  servicePath: string;
  url: string;
  icon: NexusXEndpointIcon;
}

function endpointUrl(environmentKey: string, proxyPath: string): string {
  const configured = import.meta.env[environmentKey]?.trim();
  if (configured) return configured;
  if (typeof window === "undefined") return proxyPath;
  return `${window.location.origin}${proxyPath}`;
}

export const nexusxEndpoints: NexusXEndpoint[] = [
  {
    id: "graphql",
    name: "Direct-list GraphQL",
    kind: "GraphQL Playground",
    get description() { return ui("graphqlIntro"); },
    get purpose() { return ui("graphqlPurpose"); },
    get usage() { return ui("graphqlUsage"); },
    get output() { return ui("graphqlOutput"); },
    get mode() { return ui("graphqlScope"); },
    exampleQuery: `{
  GraphQLCatalogService {
    list_artifacts(limit: 5) {
      id
      original_filename
      artifact_kind
      size_bytes
    }
  }
}`,
    get request() { return ui("getPagePostQuery"); },
    path: "/nexusx/graphql",
    servicePath: "/graphql",
    url: endpointUrl("VITE_NEXUSX_GRAPHQL_URL", "/nexusx/graphql"),
    icon: "graphql",
  },
  {
    id: "paginated-graphql",
    name: "Paginated GraphQL",
    kind: "GraphQL",
    get description() { return ui("paginatedIntro"); },
    get purpose() { return ui("paginatedPurpose"); },
    get usage() { return ui("paginatedUsage"); },
    get output() { return ui("paginatedOutput"); },
    get mode() { return ui("paginatedScope"); },
    exampleQuery: `{
  ArtifactQueryService {
    list_artifacts(limit: 5, offset: 0) {
      items {
        id
        original_filename
        artifact_kind
        size_bytes
      }
      page { total limit offset }
    }
  }
}`,
    get request() { return ui("getPagePostQuery"); },
    path: "/nexusx/paginated-graphql",
    servicePath: "/graphql",
    url: endpointUrl("VITE_NEXUSX_PAGINATED_GRAPHQL_URL", "/nexusx/paginated-graphql"),
    icon: "paginated",
  },
  {
    id: "mcp",
    name: "UseCase MCP",
    kind: "MCP",
    get description() { return ui("mcpIntro"); },
    get purpose() { return ui("connectMcpClientsSuchAsClaudeAnd"); },
    get usage() { return ui("addThisUrlToAnMcpClient"); },
    get output() { return ui("jsonRpcToolResultsAsJsonOr"); },
    request: "POST JSON-RPC",
    path: "/nexusx/mcp/",
    servicePath: "/mcp/",
    url: endpointUrl("VITE_NEXUSX_MCP_URL", "/nexusx/mcp/"),
    icon: "mcp",
    get mode() { return ui("useAnMcpClientToCallTools"); },
  },
  {
    id: "voyager",
    name: "Voyager",
    kind: "Visualization",
    get description() { return ui("voyagerIntro"); },
    get purpose() { return ui("voyagerPurpose"); },
    get usage() { return ui("voyagerUsage"); },
    get output() { return ui("voyagerOutput"); },
    get request() { return ui("getVisualizationPage"); },
    path: "/nexusx/voyager/",
    servicePath: "/voyager/",
    url: endpointUrl("VITE_NEXUSX_VOYAGER_URL", "/nexusx/voyager/"),
    icon: "voyager",
    get mode() { return ui("voyagerScope"); },
  },
];
