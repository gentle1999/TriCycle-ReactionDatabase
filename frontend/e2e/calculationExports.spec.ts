import { expect, test, type Locator } from "@playwright/test";
import { expectFullWidthArtifactPanel } from "./artifactTable";

test("file and frame metadata download separately for records, selections and scope", async ({ page }) => {
  const project = "00000000-0000-7000-8000-000000000881";
  const org = "00000000-0000-7000-8000-000000000880";
  const files = [1, 2].map(n => ({
    id: "00000000-0000-7000-8000-00000000089" + n, project_id: project,
    original_filename: "example-" + n + ".log", content_sha256: String(n).repeat(64), size_bytes: 20,
    storage_status: "available", artifact_kind: "calculation_output", media_type: "text/plain",
    ingestion_status: "succeeded", source_frame_count: 2,
  }));
  const frames = [1, 2].map(n => ({
    id: "00000000-0000-7000-8000-00000000090" + n, artifact_file_id: files[0].id,
    original_filename: files[0].original_filename, file_frame_index: n - 1, segment_index: 0, frame_index: n - 1,
    geometry_id: "00000000-0000-7000-8000-000000000910", topology_id: "00000000-0000-7000-8000-000000000911",
    scientific_arrays: [], transition_state_endpoints: [], topology_derivation: { provenance_hash: "a".repeat(64) },
  }));
  const frameCatalogRequests: string[] = [];
  await page.route("**/health/ready", r => r.fulfill({ json: { status: "ok" } }));
  await page.route("**/api/**", r => {
    const url = new URL(r.request().url());
    if (url.pathname === "/api/auth/me") return r.fulfill({ json: {
      id: "user", display_name: "Test", identity: { subject: "local" },
      projects: [{ project_id: project, project_name: "Test", organization_id: org, organization_name: "Lab",
        permissions: ["artifact:read", "artifact:download"] }],
    } });
    if (url.pathname === "/api/workspace/catalog/frames") frameCatalogRequests.push(url.href);
    if (url.pathname === "/api/workspace/artifacts") return r.fulfill({ json: {
      items: files, sources: {}, page: { total: files.length, limit: 25, offset: 0 },
    } });
    if (url.pathname === "/api/workspace/calculations.jsonl") return r.fulfill({
      contentType: "application/x-ndjson", headers: { "Content-Disposition": 'attachment; filename="metadata.jsonl"' },
      body: '{"id":"test"}\n',
    });
    if (url.pathname === "/api/artifacts/" + files[0].id) return r.fulfill({ json: files[0] });
    if (url.pathname.endsWith("/preview")) return r.fulfill({ json: { preview_text: "test", truncated: false } });
    if (url.pathname === "/api/calculation-frames/" + frames[0].id) return r.fulfill({ json: frames[0] });
    const items = url.pathname === "/api/artifacts" ? files : url.pathname === "/api/calculation-frames" ? frames : [];
    return r.fulfill({ json: { items, page: { total: items.length, limit: 200, offset: 0 } } });
  });
  async function download(button: Locator, dataset: string, selection: string, ids: string[]) {
    const [req, attachment] = await Promise.all([
      page.waitForRequest(req => req.url().endsWith("/calculations.jsonl")),
      page.waitForEvent("download"), button.click(),
    ]);
    const fields = new URLSearchParams(req.postData() ?? "");
    expect(fields.get("dataset")).toBe(dataset);
    expect(fields.get("selection")).toBe(selection);
    expect(fields.getAll("record_ids")).toEqual(ids);
    expect(fields.get("x-csrf-token")).toBe("example");
    expect(await attachment.failure()).toBeNull();
    return fields;
  }
  const button = (name: string) => page.getByRole("button", { name, exact: true });
  await page.goto("/artifacts?scope=project&project_id=" + project);
  await page.context().addCookies([{ name: "example_csrf", value: "example", url: page.url() }]);
  await expect(page.locator(".artifact-select-checkbox")).toHaveCount(2);
  for (const row of await page.locator(".artifact-select-checkbox").all()) await row.check();
  const ids = files.map(file => file.id);
  await download(button("导出文件信息（2）"), "files", "files", ids);
  await download(button("导出所选文件的全部帧"), "frames", "files", ids);
  await page.goto("/artifacts/" + files[0].id + "?scope=project&project_id=" + project);
  await download(button("导出文件信息"), "files", "files", [ids[0]]);
  await download(button("导出文件全部帧"), "frames", "files", [ids[0]]);
  await page.getByLabel("选择第 1 帧").check();
  await page.getByLabel("选择第 2 帧").check();
  await download(button("导出所选帧（2）"), "frames", "frames", frames.map(f => f.id));
  await page.locator(".frame-list-row").first().click();
  await download(button("导出帧信息"), "frames", "frames", [frames[0].id]);
  await page.goto("/artifacts?scope=org:" + org + "&catalog=frames&page=12&search=" + frames[0].id);
  await expect(page.locator(".artifact-name-button")).toHaveCount(2);
  const query = new URL(page.url()).searchParams;
  expect(query.get("scope")).toBe("org:" + org);
  for (const key of ["catalog", "page", "search"]) expect(query.has(key)).toBe(false);
  await expect(page.getByRole("link", { name: "计算帧", exact: true })).toHaveCount(0);
  expect(frameCatalogRequests).toEqual([]);
  const request = page.waitForRequest(req => new URL(req.url()).pathname === "/api/calculation-frames");
  await page.locator(".artifact-name-button").first().click();
  const frameQuery = new URL((await request).url()).searchParams;
  expect(frameQuery.get("artifact_file_id")).toBe(files[0].id);
  expect(frameQuery.get("project_id")).toBe(project);
  await expect(page.locator(".artifact-frames-panel .frame-list-row")).toHaveCount(2);
  await expectFullWidthArtifactPanel(page);
  await page.goto("/exports?scope=project&project_id=" + project);
  const scoped = await download(button("导出文件信息"), "files", "scope", []);
  expect(scoped.get("project_id")).toBe(project);
  await page.goto("/exports?scope=org:" + org);
  const grouped = await download(button("导出帧信息"), "frames", "scope", []);
  expect(grouped.get("organization_id")).toBe(org);
  expect(grouped.has("project_id")).toBe(false);
});
