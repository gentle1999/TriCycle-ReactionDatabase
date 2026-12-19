import { strict as assert } from "node:assert";
import { test } from "node:test";
import type { LocationQuery } from "vue-router";
import {
  artifactFilterQuery, artifactFilterText, emptyArtifactFilters, parseArtifactSearch, readArtifactFilters,
} from "../src/artifactFilters.ts";

const id = "00000000-0000-7000-8000-000000000007";
const hash = "Ab".repeat(32);

test("artifact search distinguishes exact IDs and hashes from filenames, including mixed case", () => {
  const empty = emptyArtifactFilters();
  assert.deepEqual(parseArtifactSearch(" " + id), { filters: { ...empty, artifactId: id } });
  assert.deepEqual(parseArtifactSearch(hash), { filters: { ...empty, contentSha256: hash } });
  assert.deepEqual(parseArtifactSearch(" 测试.log "), { filters: { ...empty, originalFilenameContains: "测试.log" } });
  assert.deepEqual(parseArtifactSearch(" "), { filters: empty });
  assert.deepEqual(parseArtifactSearch(id.slice(1)), { error: "theFileIdMustBeAUuid" });
  assert.deepEqual(parseArtifactSearch(hash.slice(1)), { error: "shaMustContainHexadecimalDigits" });
});

test("advanced filters round trip without retaining stale fields, page numbers or legacy search", () => {
  const base = { project_id: "project-a", scope: "project", page: "4", search: "old", artifact_id: id, sort: "size" };
  const filters = {
    ...emptyArtifactFilters(), contentSha256: hash, originalFilenameContains: "input",
    artifactKind: "input", storageStatus: "available", ingestionStatus: "pending",
  };
  const query = artifactFilterQuery(base, filters) as LocationQuery;
  assert.deepEqual(query, {
    project_id: "project-a", scope: "project", sort: "size", content_sha256: hash,
    original_filename_contains: "input", artifact_kind: "input", storage_status: "available", ingestion_status: "pending",
  });
  assert.deepEqual(readArtifactFilters(query, false), filters);
  assert.equal(artifactFilterText(filters), hash);
  assert.deepEqual(artifactFilterQuery(query, emptyArtifactFilters()), { project_id: "project-a", scope: "project", sort: "size" });
  assert.equal(base.page, "4");
});

test("legacy search only affects the workspace catalog and defers to explicit filters", () => {
  assert.equal(readArtifactFilters({ search: hash }, true).contentSha256, hash);
  assert.equal(readArtifactFilters({ search: "file.log" }, true).originalFilenameContains, "file.log");
  assert.equal(readArtifactFilters({ search: "old", original_filename_contains: "new" }, true).originalFilenameContains, "new");
  assert.deepEqual(readArtifactFilters({ search: hash }, false), emptyArtifactFilters());
  assert.deepEqual(readArtifactFilters({ catalog: "frames", search: hash }, true), emptyArtifactFilters());
  assert.deepEqual(readArtifactFilters({ artifact_id: [id, id], storage_status: null }, false), emptyArtifactFilters());
});
