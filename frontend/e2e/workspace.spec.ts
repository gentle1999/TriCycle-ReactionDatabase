import { expect, test, type Page } from "@playwright/test";

async function mockWorkspace(page: Page) {
  const org = "11689a64-8616-4412-bb27-40fe88712123";
  const projects = ["00000000-0000-4000-8000-000000000001", "00000000-0000-4000-8000-000000000002"];
  const sources = projects.map((project_id, index) => ({
    project_id, id: project_id.replace("4000", "4111"), label: index ? "copy.log" : "original.log",
  }));
  await page.route("**/api/**", async r => {
    const url = new URL(r.request().url());
    if (url.pathname === "/api/auth/me") return r.fulfill({json: {
      id: "user", display_name: "Reviewer", identity: {subject: "local"},
      projects: projects.map((id,i) => ({project_id: id, project_name: "Project " + (i + 1),
        project_slug: String(i), organization_id: org, organization_name: "Lab",
        permissions: ["artifact:read", "artifact:upload"]})),
    }});
    const pagination = {total: 1, limit: 25, offset: 0};
    if (url.pathname === "/api/workspace/totals") return r.fulfill({json: {
      reactions: 1, mappedReactions: 1, geometries: 1, artifacts: 1, frames: 2,
    }});
    if (url.pathname === "/api/workspace/artifacts") return r.fulfill({json: {
      items: [{
        ...sources[0], original_filename: sources[0].label, size_bytes: 42,
        media_type: "text/plain", artifact_kind: "calculation_output", content_sha256: "same",
        visibility: "project", storage_status: "available", ingestion_status: "succeeded",
        running_time_seconds: null, latest_parse_at: null,
      }],
      page: pagination, sources: {same: sources},
    }});
    if (url.pathname === "/api/workspace/reactions") return r.fulfill({json: {
      items: [{...sources[1], reaction_key: "DA", reaction_class: "cycloaddition",
        minimum_activation_gibbs_free_energy_kcal_mol: 12.34,
        minimum_reaction_gibbs_free_energy_kcal_mol: null, similarity_score: null}],
      page: pagination, mapped_reaction_total: 1, transition_state_total: 1,
    }});
    if (url.pathname === "/api/workspace/geometries") return r.fulfill({json: {
      items: [{...sources[1], canonical_isomeric_smiles: "CCO", similarity_score: null,
        imaginary_frequency_status: "absent", atom_count: 9, calculation_count: 1, reaction_binding_count: 1}],
      page: pagination,
    }});
    if (url.pathname === "/api/workspace/topologies") return r.fulfill({json: {
      items: [{...sources[1], canonical_isomeric_smiles: "CCO", hill_formula: "C2H6O",
        molecular_weight: 46.07, heavy_atom_count: 3, formal_charge: 0, radical_electron_count: 0,
        geometry_count: 2, thermodynamic_geometry_count: 1, conformer_count: 1}],
      page: pagination,
    }});
    if (url.pathname === "/api/workspace/uploads") return r.fulfill({json: {
      items: [], total: 0, limit: 8, offset: 0,
    }});
    if (url.pathname.startsWith("/api/workspace/sources/")) return r.fulfill({json: sources});
    if (url.pathname.startsWith("/api/workspace/catalog/")) return r.fulfill({json: []});
    if (url.pathname === "/api/workspace/statistics") return r.fulfill({json: {
      profile_count: 0, mapped_reaction_count: 0, activation_profile_count: 0,
      reaction_profile_count: 0, complete_profile_count: 0,
      activation_gibbs_free_energy_kcal_mol: [], reaction_gibbs_free_energy_kcal_mol: [],
      scatter: [], level_of_theory: [], temperature_kelvin: [],
    }});
    return r.fulfill({status: 404, json: {detail: "empty fixture"}});
  });
  await page.route("**/health/ready", r => r.fulfill({json: {postgresql_version: "test"}}));
  return { org, projects, sources };
}

test("catalogs leave the same space between the header divider and the first result", async ({ page }) => {
  await mockWorkspace(page);
  const gaps = new Map<number, number>();
  for (const [path, firstResult] of [
    ["reactions", ".reaction-path-card"], ["topologies", ".topology-card"],
    ["geometries", ".geometry-card-shell"], ["artifacts", ".data-table-wrap"],
  ]) {
    await page.goto(`/${path}?scope=all`);
    const first = page.locator(firstResult).first();
    await expect(first).toBeVisible();
    for (const width of [1800, 1090, 390]) {
      await page.setViewportSize({ width, height: 900 });
      const gap = await first.evaluate(el => el.getBoundingClientRect().top
        - document.querySelector(".catalog-results-header")!.getBoundingClientRect().bottom);
      if (!gaps.has(width)) gaps.set(width, gap);
      expect(gap, path + " at " + width).toBeCloseTo(gaps.get(width)!, 1);
    }
  }
});

test("organization scope follows file evidence to its owning project and across tabs", async ({ page }) => {
  const { org, projects, sources } = await mockWorkspace(page);
  await page.goto("/artifacts?scope=all");
  await expect(page.locator(".artifact-browser .artifact-filter-form")).toBeVisible();
  await expect(page.locator(".metrics-band strong")).toHaveText(["1", "1", "1", "1", "2"]);
  const scoped = page.waitForRequest(req => req.url().includes("/api/workspace/artifacts?organization_id=" + org));
  await page.getByRole("combobox", {name: "当前项目"}).selectOption("org:" + org);
  expect((await scoped).postDataJSON()).not.toHaveProperty("project_id");
  await expect(page).toHaveURL(new RegExp("scope=org"));
  const row = page.locator(".artifact-browser .data-table .artifact-row").filter({hasText: "original.log"});
  await expect(row).toHaveCount(1);
  await row.getByRole("link", {name: /Project 2/}).click();
  await expect(page).toHaveURL(new RegExp(sources[1].id + ".*project_id=" + projects[1]));
  await expect(page.getByRole("navigation", {name: "项目来源"})).toBeVisible();
  await page.goto("/artifacts/" + sources[1].id + "?scope=all");
  await expect(page).toHaveURL(new RegExp("project_id=" + projects[1]));
  await page.getByRole("combobox", {name: "当前项目"}).selectOption("org:" + org);
  await page.locator(".view-tab").filter({hasText: "反应"}).first().click();
  const reaction = page.locator(".reaction-browser .reaction-path-card");
  await expect(reaction).toContainText("12.3");
  await expect(reaction.locator(".reaction-card-detail-link")).toHaveAttribute("href", new RegExp("project_id=" + projects[1]));
  await expect(page.getByRole("checkbox", { name: /DA 反应中心/ })).toHaveCount(0);
  const filtered = page.waitForRequest(req => req.url().includes("/api/workspace/reactions") && req.postDataJSON().has_activation_gibbs_free_energy);
  await page.getByRole("checkbox", { name: "仅显示含有活化自由能的反应路径" }).check();
  expect((await filtered).postDataJSON()).not.toHaveProperty("da_reaction_center");
  await page.locator(".view-tab").filter({hasText: "几何"}).click();
  const card = page.locator(".geometry-browser .geometry-card-shell");
  await expect(card).toContainText("CCO");
  await expect(card.locator(".geometry-card-direct-link")).toHaveAttribute("href", new RegExp("project_id=" + projects[1]));
  await card.locator(".geometry-card").click();
  await expect(page).toHaveURL(new RegExp("preview_geometry=" + sources[1].id));
  expect(new URL(page.url()).searchParams.get("project_id")).toBe(projects[1]);
  await page.goto("/artifacts?scope=org:" + org);
  await page.getByRole("link", {name: "批量上传"}).click();
  await expect(page.getByRole("combobox", {name: "上传项目"})).toHaveValue("");
  await expect(page.getByRole("heading", {name:"最近批次"})).toBeVisible();
  const stats = page.waitForRequest(req => req.url().endsWith("/api/workspace/statistics"));
  await page.locator(".view-tab").filter({hasText: "统计"}).click();
  expect((await stats).postDataJSON().organization_id).toBe(org);
  await page.reload();
  await expect(page.getByRole("combobox", {name: "当前项目"})).toHaveValue("org:" + org);
  await page.getByRole("combobox", {name: "当前项目"}).selectOption(projects[0]);
  await expect(page).toHaveURL(new RegExp("project_id=" + projects[0]));
});

test("project counts stay scoped, show zero and can retry without fetching a frame page", async ({ page }) => {
  const first = "00000000-0000-4000-8000-000000000001";
  const second = "00000000-0000-4000-8000-000000000002";
  let fail = true;
  const frameRequests: string[] = [];
  await page.route("**/health/ready", r => r.fulfill({ json: { postgresql_version: "test" } }));
  await page.route("**/api/**", async route => {
    const url = new URL(route.request().url());
    if (url.pathname === "/api/auth/me") return route.fulfill({ json: {
      id: "user", display_name: "Reviewer", identity: { subject: "local" },
      projects: [first, second].map((project_id, i) => ({
        project_id, project_name: "Project " + i, project_slug: String(i),
        organization_id: "11689a64-8616-4412-bb27-40fe88712123", organization_name: "Lab",
        permissions: ["artifact:read"],
      })),
    } });
    if (url.pathname === "/api/workspace/totals") {
      const id = url.searchParams.get("project_id");
      if (fail && id === second) return route.fulfill({ status: 503, json: { detail: "Timed out" } });
      return route.fulfill({ json: {
        reactions: 0, mappedReactions: 0, geometries: 75, artifacts: 3,
        frames: id === first ? 454188 : id === second ? 125397 : 0,
      } });
    }
    if (url.pathname === "/api/calculation-frames") frameRequests.push(route.request().url());
    if (url.pathname === "/api/artifacts") {
      return route.fulfill({ json: { items: [], page: { limit: 50, offset: 0, total: 0 } } });
    }
    return route.fulfill({ status: 503, json: { detail: "List unavailable" } });
  });

  await page.goto("/artifacts?project_id=" + first);
  const counters = page.locator(".metrics-band strong");
  await expect(counters).toHaveText(["0", "0", "75", "3", "454188"]);
  await page.getByRole("combobox", { name: "当前项目" }).selectOption(second);
  const retry = page.getByRole("button", { name: "重试统计" });
  await expect(retry).toBeVisible();
  await expect(counters.last()).not.toHaveText("454188");
  fail = false;
  await retry.click();
  await expect(counters).toHaveText(["0", "0", "75", "3", "125397"]);
  await expect(retry).not.toBeVisible();
  await page.goto("/projects/" + first + "?project_id=" + first);
  await expect(page.locator(".project-facts strong")).toHaveText(["0", "454188", "3"]);
  expect(frameRequests).toEqual([]);
});

test("project file lists fetch only the requested page and poll while parsing", async ({ page }) => {
  await page.clock.install();
  const { projects, sources } = await mockWorkspace(page);
  const offsets: number[] = [];
  await page.route("**/api/artifacts?*", async route => {
    const url = new URL(route.request().url());
    const offset = Number(url.searchParams.get("offset"));
    offsets.push(offset);
    return route.fulfill({ json: {
      items: [{
        ...sources[0], original_filename: "progress.log", size_bytes: 42,
        media_type: "text/plain", artifact_kind: "calculation_output", content_sha256: "same",
        visibility: "project", storage_status: "available",
        ingestion_status: offsets.length === 1 ? "processing" : "succeeded",
        running_time_seconds: offsets.length === 1 ? null : 123, latest_parse_at: null,
      }],
      page: { limit: 50, offset, total: 1000 },
    } });
  });
  await page.goto("/artifacts?scope=project&project_id=" + projects[0]);
  const row = page.locator(".artifact-row").filter({ hasText: "progress.log" });
  await expect(row).toBeVisible();
  expect(offsets).toEqual([0]);
  await page.clock.fastForward(5_100);
  await expect.poll(() => offsets.length).toBe(2);
  await expect(row).toContainText("成功");
  await page.clock.fastForward(10_000);
  expect(offsets).toEqual([0, 0]);
});

test("an organization switch clears the previous file selection while its new list is loading", async ({ page }) => {
  const { org } = await mockWorkspace(page);
  let release!: () => void;
  const delayed = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/api/workspace/artifacts?organization_id=*", async route => {
    await delayed;
    return route.fallback();
  });
  await page.goto("/artifacts?scope=all&original_filename_contains=original&storage_status=available");
  const box = page.locator(".artifact-select-checkbox");
  await box.check();
  const loading = page.waitForRequest("**/api/workspace/artifacts?organization_id=*");
  await page.getByRole("combobox", { name: "当前项目" }).selectOption("org:" + org);
  await loading;
  await expect(page.locator(".artifact-row")).toHaveCount(0);
  release();
  await expect(box).toBeVisible();
  await expect(box).not.toBeChecked();
  await expect(page).toHaveURL(/original_filename_contains=original/);
  await page.getByRole("button", { name: "反应路径", exact: true }).click();
  await expect(page).toHaveURL(/\/reactions\?scope=org/);
  expect(new URL(page.url()).searchParams.get("scope")).toBe("org:" + org);
  expect(new URL(page.url()).searchParams.has("storage_status")).toBe(false);
  expect(new URL(page.url()).searchParams.has("original_filename_contains")).toBe(false);
});

test("a late batch response cannot reselect the previous project after switching", async ({ page }) => {
  const { projects } = await mockWorkspace(page);
  const batchId = "00000000-0000-7000-8000-000000000771";
  const batch = {
    id: batchId, project_id: projects[0], status: "active", artifact_kind: "input",
    created_at: "2026-08-20T08:00:00Z", total_count: 1, succeeded_count: 0,
  };
  let release!: () => void;
  const delayed = new Promise<void>(resolve => { release = resolve; });
  let responded!: () => void;
  const finished = new Promise<void>(resolve => { responded = resolve; });
  await page.route("**/api/upload-batches**", async route => {
    const url = new URL(route.request().url());
    if (url.pathname === "/api/upload-batches/" + batchId) {
      await delayed;
      await route.fulfill({ json: batch });
      responded();
      return;
    }
    const items = url.searchParams.get("project_id") === projects[0] ? [batch] : [];
    await route.fulfill({ json: { items, total: items.length, limit: 8, offset: 0 } });
  });
  const opening = page.waitForRequest("**/api/upload-batches/" + batchId + "?*");
  await page.goto("/uploads?project_id=" + projects[0] + "&batch=" + batchId);
  await opening;
  const selector = page.getByRole("combobox", { name: "当前项目" });
  await selector.selectOption(projects[1]);
  await expect(page).toHaveURL(new RegExp("project_id=" + projects[1]));
  release();
  await finished;
  const destination = page.getByRole("combobox", { name: "上传项目" });
  await expect(destination).toBeEnabled();
  await expect(destination).toHaveValue(projects[1]);
  await expect(selector).toHaveValue(projects[1]);
  await expect(page).not.toHaveURL(/batch=/);
});
