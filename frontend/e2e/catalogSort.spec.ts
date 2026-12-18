import { expect, test, type Page } from "@playwright/test";

const project = "00000000-0000-7000-8000-000000000401";

async function mockCatalog(page: Page) {
  const sorts: string[] = [];
  await page.route("**/health/ready", route => route.fulfill({ json: { status: "ok" } }));
  await page.route("**/api/**", route => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    if (path === "/api/auth/me") return route.fulfill({ status: 401, json: {} });
    if (path === "/api/workspace/projects") return route.fulfill({ json: [{
      project_id: project, project_name: "Example", is_public: true, permissions: ["artifact:read"],
    }] });
    if (path === "/api/chemistry/reactions/validate") return route.fulfill({ json: { valid: true } });
    if (["/api/logical-reactions", "/api/workspace/reactions", "/api/workspace/geometries",
      "/api/workspace/artifacts", "/api/artifacts"].includes(path)
      || path.endsWith("/list_logical_reactions") || path.endsWith("/list_geometries")) {
      const params = request.method() === "GET" ? Object.fromEntries(url.searchParams) : request.postDataJSON();
      if (String(params.totals_only) !== "true") sorts.push(`${params.sort_by} ${params.sort_direction}`);
      return route.fulfill({ json: { items: [], page: { total: 0, limit: 12, offset: 0 } } });
    }
    return route.fulfill({ status: 404 });
  });
  return sorts;
}

for (const scope of ["scope=all", `project_id=${project}`]) {
  test(`reaction sort defaults to newest first and survives reload for ${scope}`, async ({ page }) => {
    const sorts = await mockCatalog(page);
    await page.goto(`/reactions?${scope}`);
    const field = page.getByLabel("反应排序字段");
    const direction = page.getByLabel("反应排序方向");
    await expect(field).toHaveValue("created_at");
    await expect(direction).toHaveValue("desc");
    await expect.poll(() => sorts[0]).toBe("created_at desc");
    await field.selectOption("reaction_key");
    await direction.selectOption("asc");
    await expect.poll(() => sorts.at(-1)).toBe("reaction_key asc");
    await expect(page).toHaveURL(/sort_by=reaction_key&sort_direction=asc/);
    await page.goBack();
    await expect(direction).toHaveValue("desc");
    await page.goForward();
    await expect(direction).toHaveValue("asc");

    sorts.length = 0;
    await page.reload();
    await expect(field).toHaveValue("reaction_key");
    await expect(direction).toHaveValue("asc");
    await expect.poll(() => sorts[0]).toBe("reaction_key asc");

    await page.getByLabel("仅显示含有活化自由能的反应路径").check();
    await expect.poll(() => sorts.at(1)).toBe("reaction_key asc");
    await page.getByLabel("映射反应 SMILES 快速查询").fill("C=C>>CC");
    await page.getByRole("button", { name: "查询", exact: true }).click();
    await expect.poll(() => sorts.at(-1)).toBe("similarity desc");
    expect(new URL(page.url()).searchParams.get("similarity_reaction_smiles")).toBe("C=C>>CC");
    await page.getByLabel("清空查询").click();
    await expect(field).toHaveValue("reaction_key");
    await expect(direction).toHaveValue("asc");
  });
}

test("similarity links need a matching reference structure", async ({ page }) => {
  const sorts = await mockCatalog(page);
  await page.goto("/reactions?scope=all&sort_by=similarity&sort_direction=desc");
  await expect.poll(() => sorts[0]).toBe("created_at desc");
  await page.goto("/reactions?scope=all&sort_by=similarity&sort_direction=desc&similarity_reaction_smiles=C%3DC%3E%3ECC");
  await expect.poll(() => sorts[1]).toBe("similarity desc");
  await expect(page.getByLabel("映射反应 SMILES 快速查询")).toHaveValue("C=C>>CC");
  await expect(page.getByLabel("反应排序方向")).toBeDisabled();
});

test("geometry links keep the requested sort on reload and reset it on tab changes", async ({ page }) => {
  const sorts = await mockCatalog(page);
  await page.goto("/geometries?scope=all&sort_by=atom_count&sort_direction=desc");
  await expect.poll(() => sorts[0]).toBe("atom_count desc");
  await page.getByLabel("几何构象排序字段").selectOption("calculation_count");
  await page.getByLabel("几何构象排序方向").selectOption("asc");
  await expect(page).toHaveURL(/sort_by=calculation_count&sort_direction=asc/);
  sorts.length = 0;
  await page.reload();
  await expect.poll(() => sorts[0]).toBe("calculation_count asc");
  await expect(page.getByLabel("几何构象排序字段")).toHaveValue("calculation_count");
  await page.getByRole("button", { name: "反应路径", exact: true }).click();
  await expect(page.getByLabel("反应排序字段")).toHaveValue("created_at");
  expect(new URL(page.url()).searchParams.has("sort_by")).toBe(false);
});

test("artifact table sort keeps filters and resets pagination", async ({ page }) => {
  const sorts = await mockCatalog(page);
  await page.goto("/artifacts?scope=all&page=2&original_filename_contains=example");
  await expect.poll(() => sorts[0]).toBe("latest_parse_at desc");
  const size = page.locator('button[data-sort-by="size_bytes"]');
  await size.click();
  await expect(page).toHaveURL(/sort_by=size_bytes&sort_direction=asc/);
  const query = new URL(page.url()).searchParams;
  expect(query.get("original_filename_contains")).toBe("example");
  expect(query.has("page")).toBe(false);
  await size.click();
  await expect(page).toHaveURL(/sort_by=size_bytes&sort_direction=desc/);
  sorts.length = 0;
  await page.reload();
  await expect.poll(() => sorts[0]).toBe("size_bytes desc");
  await expect(page.locator('th[aria-sort="descending"] button')).toHaveAttribute("data-sort-by", "size_bytes");
});
