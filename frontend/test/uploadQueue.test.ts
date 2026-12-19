import { strict as assert } from "node:assert";
import { test } from "node:test";
import type { UploadBatchItem } from "../src/types.ts";
import {
  applyItem, createQueue, createQueuedTask, MAX_QUEUE_FILES, normalizeConcurrency, queueTaskFromRemote, reattachFiles,
  setTaskLoaded, settleInterruptedTasks, taskCounts, uploadGroups, validateSelection,
} from "../src/uploads/tasks.ts";

function selection(path: string, contents = "data") {
  const file = new File([contents], path.split("/").at(-1)!);
  Object.defineProperty(file, "webkitRelativePath", { value: path });
  return { file, relativePath: path };
}

function serverItem(path: string, status: UploadBatchItem["status"] = "queued"): UploadBatchItem {
  return {
    id: path, batch_id: "batch", created_at: "", updated_at: "", position: 0,
    client_file_id: path, original_filename: path.split("/").at(-1)!, relative_path: path,
    size_bytes: 4, media_type: "text/plain", status, attempt_count: 1, processing_attempt_count: 0,
    content_sha256: null, artifact_file_id: null, ingestion_status: null,
    ingestion_error_message: null, error_code: null, error_message: null, metadata: {},
  };
}

test("a queue validates full relative paths and the total file count before appending", () => {
  const first = selection("a/input.log");
  const second = selection("b/input.log");
  assert.equal(validateSelection([], [first, second]), null);
  assert.deepEqual(validateSelection([], [second, second]), { issue: "duplicate" });
  const task = createQueuedTask(first);
  assert.deepEqual(validateSelection([task], [second, first]), { issue: "queued", path: "a/input.log" });
  assert.deepEqual(validateSelection(Array(MAX_QUEUE_FILES).fill(task), [second]), { issue: "limit" });
});

test("reattachment preserves earlier folders and rejects a mismatched size for the same path", () => {
  const items = [serverItem("a/input.log"), serverItem("b/input.log")];
  const first = selection("a/input.log").file;
  const second = selection("b/input.log").file;
  const initial = reattachFiles(items, [], [first, selection("b/input.log", "larger").file]);
  assert.deepEqual(initial.map(task => task.file), [first, null]);
  const complete = reattachFiles(items, initial, [second]);
  assert.equal(complete[0].file, first);
  assert.equal(complete[1].file, second);
  assert.deepEqual(complete.map(task => task.clientFileId), ["a/input.log", "b/input.log"]);
});

test("workers claim only queued files, once each and in order, up to the request count limit", () => {
  const tasks = Array.from({ length: 68 }, (_, i) => createQueuedTask(selection(i + ".log")));
  tasks[4].file = null;
  tasks[32].status = "failed";
  tasks[60].status = "succeeded";
  const groups = uploadGroups(tasks);
  const first = groups.next().value!;
  const second = groups.next().value!;
  const last = groups.next().value!;
  assert.equal(groups.next().done, true);
  assert.deepEqual([first.length, second.length, last.length], [32, 32, 1]);
  assert.deepEqual([...first, ...second, ...last], tasks.filter(task => task.file && task.status === "queued"));
});

test("grouping respects the byte limit and isolates a single oversized file", () => {
  const mib = 1024 * 1024;
  const tasks = [128, 128, 1, 257, 64].map((size, i) => ({
    ...createQueuedTask(selection(i + ".log")), size: size * mib,
  }));
  assert.deepEqual([...uploadGroups(tasks)].map(group => group.map(task => task.size / mib)),
    [[128, 128], [1], [257], [64]]);
});

test("progress deltas are bounded and repeated server updates never double count bytes", () => {
  const task = createQueuedTask(selection("a.log"));
  const queue = createQueue([task, createQueuedTask(selection("b.log"))]);
  setTaskLoaded(queue, task, 90);
  assert.equal(queue.uploadedBytes, 4);
  setTaskLoaded(queue, task, -10);
  assert.equal(queue.uploadedBytes, 0);
  setTaskLoaded(queue, task, 2);
  applyItem(queue, task, serverItem("a.log", "staged"));
  applyItem(queue, task, { ...serverItem("a.log", "processing"),
    metadata: { __tricycle_upload_progress: { phase: "parsing", completed: 2, total: 3 } } });
  assert.equal(task.parseCompleted, 2);
  assert.equal(queue.uploadedBytes, 4);
  applyItem(queue, task, serverItem("a.log", "succeeded"));
  assert.equal(task.parsePhase, null);
  assert.equal(task.parseCompleted, 0);
  assert.equal(queue.uploadedBytes, 4);
  assert.deepEqual(taskCounts(queue.tasks), {
    succeeded: 1, failed: 0, staged: 0, processing: 0, cancelled: 0, total: 2,
  });
});

test("an interrupted transfer can resume without resending completed or staged files", () => {
  const tasks = ["done.log", "staged.log", "pending.log"].map(name => createQueuedTask(selection(name)));
  const queue = createQueue(tasks);
  const pendingFile = tasks[2].file;
  applyItem(queue, tasks[0], serverItem("done.log", "succeeded"));
  applyItem(queue, tasks[1], serverItem("staged.log", "staged"));
  tasks[2].status = "uploading";
  setTaskLoaded(queue, tasks[2], 3);
  settleInterruptedTasks(queue, "queued");
  assert.equal(queue.uploadedBytes, 8);
  assert.deepEqual(tasks.map(task => task.status), ["succeeded", "staged", "queued"]);
  assert.equal(tasks[2].file, pendingFile);
  assert.deepEqual([...uploadGroups(tasks)], [[tasks[2]]]);
});

test("cancelled items keep their own diagnostics separate from subsequent artifact processing", () => {
  const item = {
    ...serverItem("cancelled.log", "cancelled"), artifact_file_id: "original",
    ingestion_status: "processing" as const, ingestion_error_message: "unrelated parser failure",
  };
  const task = queueTaskFromRemote(item);
  assert.equal(task.artifactId, "original");
  assert.equal(task.ingestionStatus, null);
  assert.equal(task.error, "");
  applyItem(createQueue([task]), task, { ...item, error_message: "batch cancelled" });
  assert.equal(task.error, "batch cancelled");
});

test("invalid persisted worker preferences fall back to safe integer limits", () => {
  assert.deepEqual([null, "", "NaN", "2.9", "-1", "50", Infinity].map(normalizeConcurrency), [3, 3, 3, 2, 1, 6, 3]);
});
