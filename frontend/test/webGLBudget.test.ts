import { strict as assert } from "node:assert";
import { test } from "node:test";
import { selectWebGLViews, waitForWebGLFrame, type WebGLOption } from "../src/chem/webGLBudget.ts";

function view(fields: Partial<WebGLOption> = {}): WebGLOption {
  return { foreground: true, visible: true, movie: false, interaction: 0, active: false, ...fields };
}

test("the context budget keeps existing peers and shrinks on narrow screens", () => {
  const active = Array.from({ length: 6 }, () => view({ active: true }));
  const candidates = [view(), view(), ...active];
  assert.deepEqual([...selectWebGLViews(candidates, false)], active);
  assert.deepEqual([...selectWebGLViews(candidates, true)], active.slice(0, 4));
});

test("foreground views, visibility and explicit activation take priority over speculative views", () => {
  const background = view({ foreground: false, interaction: 5, active: true });
  const nearby = view({ visible: false, movie: true, active: true });
  const movie = view({ movie: true });
  const clicked = view({ interaction: 4 });
  const previous = view({ interaction: 2 });
  const visible = view();
  const candidates = [background, nearby, visible, previous, movie, clicked];
  const selected = [...selectWebGLViews(candidates, true)];
  assert.equal(selected[0], clicked);
  assert.equal(selected[1], previous);
  assert.equal(selected[2], movie);
  assert.equal(selected[3], visible);
});

test("creation is spread across frames and cancelled viewers do not block successors", async t => {
  const callbacks = new Map<number, FrameRequestCallback>();
  let id = 0;
  globalThis.requestAnimationFrame = callback => {
    callbacks.set(++id, callback);
    return id;
  };
  globalThis.cancelAnimationFrame = handle => { callbacks.delete(handle); };
  t.after(() => {
    Reflect.deleteProperty(globalThis, "requestAnimationFrame");
    Reflect.deleteProperty(globalThis, "cancelAnimationFrame");
  });

  const started: string[] = [];
  function enqueue(name: string) {
    const task = new AbortController();
    void waitForWebGLFrame(task.signal).then(() => {
      if (!task.signal.aborted) started.push(name);
    });
    return task;
  }
  function advance() {
    assert.equal(callbacks.size, 1);
    const [callback] = callbacks.values();
    callbacks.clear();
    callback(0);
  }

  enqueue("first");
  const cancelled = enqueue("cancelled");
  enqueue("last");
  cancelled.abort();
  advance();
  await Promise.resolve();
  assert.deepEqual(started, ["first"]);
  advance();
  await Promise.resolve();
  assert.deepEqual(started, ["first", "last"]);
  assert.equal(callbacks.size, 0);
  enqueue("unmounted").abort();
  assert.equal(callbacks.size, 0);
});
