import { expect, test, type Page } from "@playwright/test";
import { expectFullWidthArtifactPanel } from "./artifactTable";

async function mockFrameDetails(page: Page) {
  const project = "00000000-0000-7000-8000-000000000301";
  const geometry = "00000000-0000-7000-8000-000000000302";
  const frame = {
    id: "00000000-0000-7000-8000-000000000303", geometry_id: geometry,
    topology_id: "00000000-0000-7000-8000-000000000304",
    artifact_file_id: "00000000-0000-7000-8000-000000000305",
    original_filename: "example.log", file_frame_index: 0, project_id: project,
    frequency_count: 0, negative_frequency_count: 0,
    wall_time_seconds: 8, cpu_time_seconds: 32, cpu_time_source: "estimated", cpu_time_num_processes: 4,
    scientific_arrays: [], transition_state_endpoints: [],
    topology_derivation: { provenance_hash: "a".repeat(64) },
  };
  let geometryRequests = 0;
  let frameRequests = 0;
  await page.route("**/health/ready", route => route.fulfill({ json: { status: "ok" } }));
  await page.route("**/api/**", route => {
    const url = new URL(route.request().url());
    if (url.pathname === "/api/auth/me") return route.fulfill({ status: 401, json: {} });
    if (url.pathname === "/api/workspace/projects") return route.fulfill({ json: [{
      project_id: project, project_name: "Example", is_public: true, permissions: ["artifact:read"],
    }] });
    if (url.pathname === "/api/geometry_query_service/get_geometry") {
      geometryRequests++;
      return route.fulfill({ json: {
        id: geometry, project_id: project, topology_id: frame.topology_id, frames: [frame],
        coordinates: [], energy_view: {}, imaginary_frequency_status: "unavailable",
      } });
    }
    if (url.pathname === `/api/calculation-frames/${frame.id}`) {
      expect(url.searchParams.get("project_id")).toBe(project);
      frameRequests++;
      return route.fulfill({ json: frame });
    }
    return route.fulfill({ status: 404 });
  });

  return {
    project, geometry,
    get geometryRequests() { return geometryRequests; },
    get frameRequests() { return frameRequests; },
  };
}

test("Escape closes the nested frame first and restores focus and scrolling in order", async ({ page }) => {
  const { project, geometry } = await mockFrameDetails(page);
  await page.goto(`/geometries?project_id=${project}&preview_geometry=${geometry}`);
  const geometryDrawer = page.locator(".geometry-detail-drawer");
  const frameButton = geometryDrawer.locator(".frame-list-row");
  await frameButton.click();
  await expect(page.locator(".detail-drawer")).toHaveCount(2);
  await expect(page.locator("body")).toHaveClass(/drawer-open/);
  await page.keyboard.press("Escape");
  await expect(page.locator(".detail-drawer")).toHaveCount(1);
  await expect(frameButton).toBeFocused();
  await expect(page.locator("body")).toHaveClass(/drawer-open/);
  await expect(page).toHaveURL(/preview_geometry=/);
  await page.keyboard.press("Escape");
  await expect(geometryDrawer).toHaveCount(0);
  await expect(page.locator("body")).not.toHaveClass(/drawer-open/);
  await expect(page).not.toHaveURL(/preview_geometry=/);
});

test("reuses frame and geometry details across drawers and standalone pages", async ({ page }) => {
  const data = await mockFrameDetails(page);
  const { project, geometry } = data;
  await page.setViewportSize({ width: 1920, height: 960 });
  await page.goto(`/geometries/${geometry}?project_id=${project}`);
  await expect(page.getByRole("main")).toHaveCSS("width", "1800px");
  await expect(page.locator(".geometry-detail-page-content")).toHaveCSS("width", "1744px");
  await page.locator(".frame-list-row").click();
  await page.getByRole("link", { name: "在独立页面打开计算帧", exact: true }).click();
  const detail = page.locator(".frame-detail-page-content");
  await expect(detail).toBeVisible();
  await expect(detail).toHaveCSS("width", "1744px");
  await expect(detail.locator(".drawer-metrics")).toContainText("按 4 个进程估算");
  await expect(detail.locator(".drawer-metrics")).not.toContainText("负频数");
  await detail.getByRole("link", { name: "查看几何构象" }).click();
  await expect(page.locator(".geometry-detail-page-content")).toBeVisible();
  expect(data.frameRequests).toBe(1);
  expect(data.geometryRequests).toBe(1);
});

test("reuses artifact data across pages and refreshes frames on reparse", async ({ page }) => {
  const artifact = {
    id: "00000000-0000-7000-8000-000000000311",
    project_id: "00000000-0000-7000-8000-000000000312",
    original_filename: "sample.log", content_sha256: "a".repeat(64), size_bytes: 6,
    storage_status: "available", artifact_kind: "calculation_output", media_type: "text/plain",
    ingestion_status: "succeeded", source_frame_count: 1,
  };
  const frame = {
    id: "00000000-0000-7000-8000-000000000313", artifact_file_id: artifact.id,
    original_filename: artifact.original_filename, file_frame_index: 0,
  };
  let previews = 0;
  let frameLists = 0;
  let frameDetails = 0;
  await page.route("**/health/ready", route => route.fulfill({ json: { status: "ok" } }));
  await page.route("**/api/**", route => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    if (path === "/api/auth/me") return route.fulfill({ status: 401, json: {} });
    if (path === "/api/workspace/projects") return route.fulfill({ json: [{
      project_id: artifact.project_id, project_name: "Example", is_public: true, permissions: ["artifact:read", "artifact:upload"],
    }] });
    if (path === "/api/artifacts" || path === "/api/workspace/artifacts") {
      return route.fulfill({ json: { items: [artifact], page: { total: 1, limit: 50, offset: 0 } } });
    }
    if (path === `/api/artifacts/${artifact.id}`) return route.fulfill({ json: artifact });
    if (path === `/api/artifacts/${artifact.id}/preview`) {
      previews++;
      return route.fulfill({ json: { ...artifact, preview_text: "sample", preview_bytes: 6, truncated: false } });
    }
    if (path === `/api/artifacts/${artifact.id}/reparse`) {
      return route.fulfill({ json: { item: { status: "processing" } } });
    }
    if (path === `/api/calculation-frames/${frame.id}`) {
      frameDetails++;
      return route.fulfill({ json: {
        ...frame, frequency_count: 60, negative_frequency_count: 0, geometry_id: "00000000-0000-7000-8000-000000000314",
        topology_id: "00000000-0000-7000-8000-000000000315",
        scientific_arrays: [], transition_state_endpoints: [],
        topology_derivation: { provenance_hash: "a".repeat(64) },
      } });
    }
    if (path === "/api/calculation-frames") {
      expect(url.searchParams.get("artifact_file_id")).toBe(artifact.id);
      frameLists++;
      return route.fulfill({ json: { items: [frame], page: { total: 1, limit: 200, offset: 0 } } });
    }
    if (path.endsWith("/list_parse_revisions")) {
      expect(route.request().postDataJSON()).toMatchObject({ include_protocols: true, newest_first: true, limit: 1 });
      return route.fulfill({ json: { items: [{
        revision_number: 3, wall_time_seconds: 7, cpu_time_seconds: 28, cpu_time_source: "observed",
        segment_protocols: ["opt", "freq"].map((task, segment_index) => ({
          segment_index, protocol_level: ["DFT", null, null, "B3LYP", "def2SVP"],
          qm_software: "Gaussian", qm_software_version: "16", task_requests: [task],
        })),
      }], page: { total: 3, limit: 1, offset: 0 } } });
    }
    return route.fulfill({ status: 404 });
  });

  await page.goto(`/artifacts?project_id=${artifact.project_id}`);
  await page.locator(".artifact-name-button").click();
  await expect(page.locator(".artifact-frames-panel .frame-list-row")).toBeVisible();
  await expectFullWidthArtifactPanel(page);
  await page.getByRole("button", { name: "预览文件" }).click();
  await expect(page.locator(".artifact-preview-drawer .artifact-preview-text")).toContainText("sample");
  await page.locator(".artifact-preview-drawer").getByRole("button", { name: "关闭" }).click();
  await page.getByRole("link", { name: "在独立页面打开原始文件 sample.log" }).click();
  await expect(page.locator(".artifact-detail-preview")).toContainText("sample");
  await expect(page.locator(".artifact-detail-page .frame-list-row")).toBeVisible();
  expect(previews).toBe(1);
  expect(frameLists).toBe(1);
  await expect(page.locator(".artifact-detail-facts")).toContainText("28 s");
  await expect(page.locator(".file-protocols article")).toHaveCount(2);
  await expect(page.locator(".file-protocols article").last()).toContainText("freq");

  const row = page.locator(".artifact-detail-page .frame-list-row");
  await row.click();
  const drawer = page.locator(".detail-drawer");
  await expect(drawer.locator(".drawer-content")).toBeVisible();
  await expect(drawer.locator(".drawer-metrics div").filter({ hasText: "负频数" }).locator("dd")).toHaveText("0");
  await drawer.getByRole("button", { name: "关闭", exact: true }).click();
  page.once("dialog", dialog => dialog.accept());
  await page.getByRole("button", { name: "重新解析文件 sample.log" }).click();
  await expect.poll(() => frameLists).toBeGreaterThan(1);
  await row.click();
  await expect(drawer.locator(".drawer-content")).toBeVisible();
  expect(frameDetails).toBe(2);
  expect(previews).toBe(1);
});
