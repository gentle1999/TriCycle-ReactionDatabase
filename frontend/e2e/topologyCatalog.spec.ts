import { expect, test } from "@playwright/test";

test("topology search modes replace one another and persist with geometry totals", async ({ page }) => {
  const project = "00000000-0000-7000-8000-000000000431";
  const topology = {
    project_id: project, id: "00000000-0000-7000-8000-000000000432", graph_hash: "a".repeat(64),
    canonical_isomeric_smiles: "CCO", hill_formula: "C2H6O", molecular_weight: 46.07,
    geometry_count: 17, thermodynamic_geometry_count: 6, conformer_count: 4,
    heavy_atom_count: 3, formal_charge: -1, radical_electron_count: 5, stereo_status: "assigned", sanitization_status: "sanitized",
  };
  const searches: Record<string, unknown>[] = [];
  let geometryRequests = 0;
  await page.route("**/health/ready", route => route.fulfill({ json: { status: "ok" } }));
  await page.route("**/api/**", route => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    if (path === "/api/auth/me") return route.fulfill({ status: 401, json: {} });
    if (path === "/api/workspace/projects") return route.fulfill({ json: [{
      project_id: project, project_name: "Example", is_public: true, permissions: ["artifact:read"],
    }] });
    if (path === "/api/workspace/topologies") {
      const body = req.postDataJSON();
      searches.push(body);
      return route.fulfill({ json: {
        items: [topology], page: { total: 120, limit: body.limit, offset: body.offset },
      } });
    }
    if (path.endsWith("/validate")) return route.fulfill({ json: { valid: req.postDataJSON().value !== "[" } });
    if (path.endsWith("/get_topology")) return route.fulfill({ json: topology });
    if (path.endsWith("geometries")) geometryRequests++;
    if (path.endsWith(".svg")) return route.fulfill({ contentType: "image/svg+xml", body: '<svg xmlns="http://www.w3.org/2000/svg"/>' });
    return route.fulfill({ json: { items: [], page: { total: 0, limit: 3, offset: 0 } } });
  });
  await page.goto("/geometries?catalog=topologies&scope=project&project_id=" + project + "&search=CCO");
  const card = page.locator(".topology-card");
  await expect(card).toContainText("C2H6O");
  await expect(page).toHaveURL(/\/topologies\?/);
  expect(searches.at(-1)).toMatchObject({ project_id: project, term: "CCO", sort_by: "created_at" });
  const thermal = page.getByRole("checkbox", { name: "仅显示含热力学数据的拓扑" });
  await expect(thermal).toBeChecked();
  expect(searches.at(-1)?.thermodynamic_only).toBe(true);
  const facts = card.locator(".topology-facts-grid");
  await expect(facts.locator("dt")).toHaveText(["几何结构总数", "构象数", "分子量", "重原子数", "总电荷", "总形式自由基数"]);
  await expect(facts.locator("dd")).toHaveText(["17", "4", "46.07", "3", "-1", "5"]);
  await expect(card).not.toContainText(/assigned|已指定/);
  const mode = page.getByLabel("匹配方式");
  const input = page.getByRole("searchbox");
  const submit = page.getByRole("button", { name: "查询", exact: true });
  await expect(input).toHaveValue("CCO");
  await page.getByRole("button", { name: "清空查询" }).click();
  const quick = page.getByRole("searchbox", { name: "SMILES 快速查询" });
  await expect(quick).toBeVisible();
  await expect(mode).not.toBeVisible();
  await quick.fill("CCO");
  await expect(submit).toBeEnabled();
  await quick.press("Enter");
  await expect(page).toHaveURL(/topo_similarity_smiles=CCO/);
  await expect(card).toBeVisible();
  expect(searches.at(-1)).toMatchObject({ similarity_smiles: "CCO", sort_by: "similarity", sort_direction: "desc" });
  const help = page.getByRole("link", { name: "分子拓扑查询帮助", exact: true });
  const back = page.getByRole("link", { name: "返回分子拓扑" });
  const quickUrl = page.url();
  await help.click();
  await expect(page).toHaveURL(/help\/topology-query/);
  await expect(page.getByRole("heading", { name: "分子拓扑查询帮助" })).toBeVisible();
  await expect(page.locator(".query-help-page")).toContainText("Tanimoto");
  await back.click();
  await expect(page).toHaveURL(quickUrl);
  await expect(quick).toHaveValue("CCO");
  await page.locator(".topology-options summary").click();
  await mode.selectOption("smarts");
  await input.fill("[");
  await submit.click();
  await expect(input).toHaveAttribute("aria-invalid", "true");
  await expect(page).not.toHaveURL(/topo_smarts/);
  await input.fill("[#6]O");
  await submit.click();
  await expect(page).toHaveURL(/topo_smarts/);
  const advanced = page.getByRole("button", { name: /^高级查询/ });
  await advanced.click();
  const dialog = page.getByRole("dialog");
  const rows = dialog.locator(".advanced-query-row");
  const add = dialog.getByRole("button", { name: "添加条件" });
  const apply = dialog.getByRole("button", { name: "应用高级查询" });
  const setCondition = async (index: number, field: string, value: string) => {
    if (index) await add.click();
    const row = rows.nth(index);
    await row.locator(".advanced-query-row-header select").selectOption(field);
    await row.locator(".advanced-query-value input").fill(value);
  };
  await setCondition(0, "formula_hill_formula", "C2H6O");
  await setCondition(1, "formal_charge", "0");
  await setCondition(2, "minimum_molecular_weight", "40");
  await setCondition(3, "maximum_molecular_weight", "10");
  await apply.click();
  await expect(dialog.getByRole("alert")).toBeVisible();
  await rows.nth(3).getByRole("button", { name: "删除条件" }).click();
  await setCondition(3, "formula_hill_formula", "C6H6");
  await rows.nth(3).getByRole("checkbox").check();
  await dialog.getByLabel("高级查询逻辑运算").selectOption("or");
  await apply.click();
  await expect(page).toHaveURL(/topo_filter=z1[.]/);
  await expect(page).not.toHaveURL(/topo_smarts/);
  await expect(input).toHaveValue("");
  await expect(page.locator(".advanced-query-active")).toContainText("4 个条件");
  await expect(card).toBeVisible();
  const sort = page.getByLabel("拓扑排序字段");
  await sort.selectOption("conformer_count");
  await expect.poll(() => searches.at(-1)?.sort_by).toBe("conformer_count");
  await sort.selectOption("geometry_count");
  await expect.poll(() => searches.at(-1)?.sort_by).toBe("geometry_count");
  await page.getByRole("navigation", { name: "分子拓扑分页", exact: true }).getByRole("button", { name: "下一页" }).click();
  await expect(page).toHaveURL(/page=2/);
  await thermal.uncheck();
  await expect(page).toHaveURL(/topo_thermo=0/);
  await expect(page).not.toHaveURL(/page=2/);
  await expect.poll(() => searches.at(-1)).toMatchObject({
    thermodynamic_only: false, sort_by: "geometry_count", offset: 0,
  });
  await sort.selectOption("thermodynamic_geometry_count");
  await page.getByLabel("拓扑排序方向").selectOption("asc");
  await page.getByRole("navigation", { name: "分子拓扑分页", exact: true }).getByRole("button", { name: "下一页" }).click();
  await expect(page).toHaveURL(/page=2/);
  await page.reload();
  await expect(card).toBeVisible();
  await expect(thermal).not.toBeChecked();
  await expect(sort).toHaveValue("thermodynamic_geometry_count");
  expect(searches.at(-1)).toMatchObject({
    sort_by: "thermodynamic_geometry_count", sort_direction: "asc", thermodynamic_only: false, offset: 24,
  });
  expect(searches.at(-1)).not.toHaveProperty("smarts");
  expect(JSON.parse(String(searches.at(-1)?.filter_expression))).toEqual({
    operator: "or", conditions: [
      { field: "formula_hill_formula", value: "C2H6O" },
      { field: "formal_charge", value: 0 },
      { field: "minimum_molecular_weight", value: 40 },
      { field: "formula_hill_formula", value: "C6H6", negated: true },
    ],
  });
  expect(geometryRequests).toBe(0);
  await card.click();
  await expect(page.locator(".topology-facts-panel .topology-facts-grid dd").nth(3)).toHaveText("5");
  await expect(page.locator(".entity-count-band strong").nth(1)).toHaveText("4");
  await page.getByRole("link", { name: "分子拓扑总览" }).click();
  await expect(page).toHaveURL(/page=2/);
  await advanced.click();
  await expect(dialog.getByLabel("高级查询逻辑运算")).toHaveValue("or");
  await expect(rows.nth(1).locator(".advanced-query-value input")).toHaveValue("0");
  await expect(rows.nth(3).getByRole("checkbox")).toBeChecked();
  const advancedUrl = page.url();
  await dialog.getByRole("link", { name: "查看分子拓扑查询帮助" }).click();
  await expect(page.getByRole("heading", { name: "分子拓扑查询帮助" })).toBeVisible();
  await back.click();
  await expect(page).toHaveURL(advancedUrl);
  await expect(thermal).not.toBeChecked();
  await expect(sort).toHaveValue("thermodynamic_geometry_count");
  await expect(page.locator(".advanced-query-active")).toContainText("4 个条件");
  await advanced.click();
  await expect(dialog.getByLabel("高级查询逻辑运算")).toHaveValue("or");
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await advanced.click();
  await rows.nth(0).locator(".advanced-query-row-header select").selectOption("minimum_geometry_count");
  await rows.nth(0).locator(".advanced-query-value input").fill("2");
  await rows.nth(1).locator(".advanced-query-row-header select").selectOption("maximum_thermodynamic_geometry_count");
  await rows.nth(1).locator(".advanced-query-value input").fill("0");
  await apply.click();
  await expect(dialog).toBeHidden();
  await expect.poll(() => JSON.parse(String(searches.at(-1)?.filter_expression)).conditions.slice(0, 2)).toEqual([
    { field: "minimum_geometry_count", value: 2 },
    { field: "maximum_thermodynamic_geometry_count", value: 0 },
  ]);
  expect(searches.at(-1)?.thermodynamic_only).toBe(false);
  const reference = "[CH2]".repeat(900);
  await quick.fill(reference);
  await page.getByRole("button", { name: "查询", exact: true }).click();
  await expect(page).toHaveURL(/#topo_filter=z1\./);
  await expect(page.locator(".advanced-query-active")).toHaveCount(0);
  await expect(page).not.toHaveURL(/page=2/);
  expect(new URL(page.url()).search.length).toBeLessThan(4096);
  await page.reload();
  await expect(card).toBeVisible();
  expect(searches.at(-1)).toMatchObject({ similarity_smiles: reference, sort_by: "similarity" });
  await expect(input).toHaveValue(reference);
  expect(searches.at(-1)).not.toHaveProperty("filter_expression");
  const longUrl = page.url();
  await help.click();
  await expect(back).toBeVisible();
  await expect(page).toHaveURL(/help\/topology-query.*#topo_filter=z1\./);
  await page.reload();
  await back.click();
  await expect(page).toHaveURL(longUrl);
  await expect(thermal).not.toBeChecked();
  await expect(quick).toHaveValue(reference);
  await page.getByRole("button", { name: "清空查询" }).click();
  await expect(thermal).toBeChecked();
  await expect(page).not.toHaveURL(/topo_thermo=0/);
  const base = "/topologies?scope=project&project_id=" + project;
  await page.goto(base + "&topo_term=CCO&topo_formal_charge=0");
  await expect(card).toBeVisible();
  expect(searches.at(-1)).toMatchObject({ term: "CCO", formal_charge: "0" });
  await advanced.click();
  await expect(rows.first().locator(".advanced-query-value input")).toHaveValue("0");
  await apply.click();
  await expect(page).toHaveURL(/topo_filter=/);
  await page.getByRole("button", { name: "清除高级查询" }).click();
  await expect(page).not.toHaveURL(/topo_/);
  await page.goto(base + "&topo_filter=broken");
  await expect(page.locator(".topology-results [role=alert]")).toBeVisible();
  await expect(card).toHaveCount(0);
});
