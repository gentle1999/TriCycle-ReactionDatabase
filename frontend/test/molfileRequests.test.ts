import { strict as assert } from "node:assert";
import { test } from "node:test";
import { shareMolfileRequests } from "../src/chem/molfileRequests.ts";

test("concurrent readers share text only within a project, without caching completed reads", async () => {
  let calls = 0;
  const load = shareMolfileRequests(async () => String(++calls));
  assert.deepEqual(await Promise.all([
    load("geometry/a", "one"), load("geometry/a", "one"), load("geometry/a", "two"),
    load("geometry/b", "one"), load("geometry/a"),
  ]), ["1", "1", "2", "3", "4"]);
  assert.equal(await load("geometry/a", "one"), "5");
});

test("only the last cancellation aborts the fetch and a late response cannot evict its replacement", async () => {
  const calls: { signal?: AbortSignal; resolve: (text: string) => void }[] = [];
  const load = shareMolfileRequests((_, __, signal) => new Promise(resolve => calls.push({ signal, resolve })));
  const a = new AbortController();
  const b = new AbortController();
  const first = load("a", "project", a.signal);
  const second = load("a", "project", b.signal);
  a.abort();
  await assert.rejects(first, { name: "AbortError" });
  assert.equal(calls[0].signal?.aborted, false);
  b.abort();
  await assert.rejects(second, { name: "AbortError" });
  assert.equal(calls[0].signal?.aborted, true);
  const replacement = load("a", "project");
  calls[0].resolve("old");
  await new Promise(resolve => setImmediate(resolve));
  const another = load("a", "project");
  assert.equal(calls.length, 2);
  calls[1].resolve("new");
  assert.deepEqual(await Promise.all([replacement, another]), ["new", "new"]);
});

test("failed and already aborted reads leave the next attempt usable", async () => {
  let calls = 0;
  const load = shareMolfileRequests(async () => {
    if (++calls === 1) throw new Error("offline");
    return "ok";
  });
  await assert.rejects(load("a", undefined, AbortSignal.abort()), { name: "AbortError" });
  await assert.rejects(load("a"), /offline/);
  assert.equal(await load("a"), "ok");
});
