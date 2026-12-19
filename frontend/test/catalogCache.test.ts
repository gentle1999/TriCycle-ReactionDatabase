import { strict as assert } from "node:assert";
import { test } from "node:test";
import { QueryClient } from "@tanstack/vue-query";

import { catalogKey, invalidateCatalogs } from "../src/catalogCache.ts";

const organization = { scope: "org:1", key: "org:1/a/b", projectIds: ["a", "b"] };
const all = { scope: "all", key: "all/a/b/c", projectIds: ["a", "b", "c"] };

test("preview ownership never splits a cross-project catalog, but membership changes do", () => {
  const first = catalogKey("artifacts", "a", organization, { offset: 10 });
  const second = catalogKey("artifacts", "b", organization, { offset: 10 });
  const restricted = catalogKey("artifacts", "a", { ...organization, projectIds: ["a"] }, { offset: 10 });
  assert.deepEqual(first, second);
  assert.notDeepEqual(first, restricted);
  assert.notDeepEqual(first, catalogKey("artifacts", "a", null, { offset: 10 }));
});

test("a mutation marks related pages and aggregates stale without expiring other owners or entity details", async () => {
  const client = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity } } });
  const affected = [
    catalogKey("artifacts", "a", null, { offset: 0 }),
    catalogKey("artifacts", "a", null, { offset: 10 }),
    catalogKey("totals", null, all),
    catalogKey("reactions", null, organization, { totalsOnly: true }),
    catalogKey("topologies", null, organization),
    catalogKey("geometries", "a", null, { topologyId: "topology" }),
    catalogKey("statistics", "a", null),
    catalogKey("levels", "a", null),
  ];
  const unaffected = [
    catalogKey("artifacts", "b", null),
    catalogKey("totals", null, { scope: "org:2", key: "org:2/b/c", projectIds: ["b", "c"] }),
    ["catalog", "artifact-preview", { projectId: "a", id: "other" }],
    ["catalog", "frame", { projectId: "a", id: "other" }],
    ["session"],
  ];
  for (const key of [...affected, ...unaffected]) client.setQueryData(key, { value: "cached" });
  await invalidateCatalogs(client, ["a", "a"]);
  for (const key of affected) assert.equal(client.getQueryState(key)?.isInvalidated, true, JSON.stringify(key));
  for (const key of unaffected) assert.equal(client.getQueryState(key)?.isInvalidated, false, JSON.stringify(key));
  client.clear();
});
