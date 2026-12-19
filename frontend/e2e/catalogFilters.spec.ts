import { expect, test, type Page } from "@playwright/test";
import { deflateRawSync, inflateRawSync } from "node:zlib";
import { createHash } from "node:crypto";

const level = "M06-2X/def2-TZVP//B3LYP/6-31+G(d)";
const project = "00000000-0000-7000-8000-000000000401";

async function mockSearch(page: Page) {
  const requests: Record<string, unknown>[] = [];
  await page.route("**/health/ready", route => route.fulfill({ json: { status: "ok" } }));
  await page.route("**/api/**", route => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.pathname === "/api/workspace/reaction-profile-levels") {
      return route.fulfill({ json: ["HF/3-21G", level] });
    }
    if (url.pathname === "/api/auth/me") return route.fulfill({ status: 401, json: {} });
    if (url.pathname === "/api/workspace/projects") return route.fulfill({ json: [{
      project_id: project, project_name: "Example", is_public: true, permissions: ["artifact:read"],
    }] });
    // The editor conversion endpoint also ends in /reactions. It is not a catalog request.
    if (url.pathname === "/api/chemistry/reactions") return route.fulfill({ status: 422, json: {} });
    if (url.pathname.endsWith("/validate")) return route.fulfill({ json: { valid: true } });
    if (/\/(reactions|geometries|logical-reactions|list_logical_reactions|list_geometries|statistics)$/.test(url.pathname)) {
      const body = request.method() === "GET" ? Object.fromEntries(url.searchParams) : request.postDataJSON();
      if (String(body.totals_only) !== "true") requests.push(body);
      if (url.pathname.endsWith("/statistics")) return route.fulfill({ json: {
        mapped_reaction_count: 0, profile_count: 0, activation_profile_count: 0, reaction_profile_count: 0,
        complete_profile_count: 0, activation_gibbs_free_energy_kcal_mol: [], reaction_gibbs_free_energy_kcal_mol: [],
        temperature_kelvin: [], level_of_theory: [], scatter: [],
      } });
      return route.fulfill({ json: { items: [], page: { total: 150, limit: Number(body.limit), offset: Number(body.offset) } } });
    }
    return route.fulfill({ status: 404 });
  });
  return requests;
}

const expression = { operator: "or", conditions: [
  { field: "label", value: "加成 + [C:1] # % & /" },
  { field: "minimum_activation_gibbs_free_energy_kcal_mol", value: -0.5, negated: true },
] };

async function applyReaction(page: Page) {
  await page.getByRole("button", { name: "高级查询", exact: true }).click();
  const dialog = page.getByRole("dialog");
  const fields = dialog.locator('select[id^="reaction-advanced-query-field-"]');
  await fields.first().selectOption("label");
  await dialog.getByLabel("反应名称条件值").fill(String(expression.conditions[0].value));
  await dialog.getByRole("button", { name: "添加条件" }).click();
  await fields.nth(1).selectOption(expression.conditions[1].field);
  await dialog.locator('input[type="number"]').fill("-0.5");
  await dialog.getByRole("checkbox").nth(1).check();
  await dialog.getByLabel("反应高级查询逻辑运算").selectOption("or");
  await dialog.getByRole("button", { name: "应用高级查询" }).click();
  await expect(page).toHaveURL(/[?&]filter=z1\./, { timeout: 4000 });
}

for (const view of ["reactions", "statistics"]) {
  test(`${view} applies a project profile level independently of pagination`, async ({ page }) => {
    const requests = await mockSearch(page);
    const levels = page.waitForRequest(req => req.url().includes("reaction-profile-levels"));
    await page.goto(`/${view}?scope=project&project_id=${project}&page=2`);
    expect(new URL((await levels).url()).searchParams.get("project_id")).toBe(project);
    const select = page.getByLabel("反应 Profile 计算级别");
    await select.selectOption(level);
    await expect.poll(() => requests.at(-1)?.profile_level).toBe(level);
    expect(new URL(page.url()).searchParams.has("page")).toBe(false);
    await page.setViewportSize({ width: 390, height: 844 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await select.selectOption("");
    await expect(page).not.toHaveURL(/profile_level=/);
    await expect(select).toHaveValue("");
    // Clearing can reuse cached results. A fresh navigation must omit the level.
    requests.length = 0;
    await page.reload();
    await expect.poll(() => requests.length).toBeGreaterThan(0);
    expect(requests[0].profile_level).toBeUndefined();
  });

  test(`${view} restores advanced and outer conditions before fetching`, async ({ page }) => {
    const requests = await mockSearch(page);
    await page.goto(`/${view}?scope=all&page=2`);
    await page.getByLabel("反应 Profile 计算级别").selectOption(level);
    await expect.poll(() => requests.at(-1)?.profile_level).toBe(level);
    await applyReaction(page);
    const query = new URL(page.url()).searchParams;
    expect(query.has("page")).toBe(false);
    expect(query.get("profile_level")).toBe(level);
    const token = query.get("filter")!;
    expect(JSON.parse(inflateRawSync(Buffer.from(token.slice(3), "base64url")).toString())).toEqual(expression);
    await page.getByLabel("前后体拓扑是否发生变化").selectOption("false");
    await expect(page).toHaveURL(/reactant_product_changed=0/);
    const link = page.url();
    requests.length = 0;
    await page.reload();
    await expect.poll(() => requests.length).toBeGreaterThan(0);
    expect(requests[0].profile_level).toBe(level);
    await expect(page.getByLabel("反应 Profile 计算级别")).toHaveValue(level);
    expect(JSON.parse(String(requests[0].filter_expression))).toEqual({
      operator: "and", conditions: [expression, { field: "reactant_product_changed", value: false }],
    });
    await expect(page.getByLabel("前后体拓扑是否发生变化")).toHaveValue("false");
    await page.getByRole("button", { name: "高级查询", exact: true }).click();
    await expect(page.getByLabel("反应高级查询逻辑运算")).toHaveValue("or");
    await expect(page.getByLabel("反应名称条件值")).toHaveValue(String(expression.conditions[0].value));
    await expect(page.getByRole("dialog").getByRole("checkbox").nth(1)).toBeChecked();
    await page.keyboard.press("Escape");
    await page.getByLabel(view === "statistics" ? "清空筛选" : "清空查询", { exact: true }).click();
    await expect(page).not.toHaveURL(/filter=|reactant_product_changed|profile_level/);
    await expect(page.getByLabel("反应 Profile 计算级别")).toHaveValue("");
    await page.goBack();
    await expect(page).toHaveURL(link);
    await expect(page.getByLabel("前后体拓扑是否发生变化")).toHaveValue("false");
    await page.goForward();
    await expect(page).not.toHaveURL(/filter=/);
  });
}

test("a numeric first reaction condition submits and survives reload", async ({ page }) => {
  const requests = await mockSearch(page);
  await page.goto(`/reactions?scope=project&project_id=${project}`);
  await page.getByRole("button", { name: "高级查询", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.locator('select[id^="reaction-advanced-query-field-"]').selectOption("minimum_mapped_reaction_count");
  await dialog.locator('input[type="number"]').fill("1");
  await dialog.getByRole("button", { name: "应用高级查询" }).click();
  await expect(page).toHaveURL(/[?&]filter=z1\./);
  const filter = JSON.stringify({ operator: "and", conditions: [{ field: "minimum_mapped_reaction_count", value: 1 }] });
  await expect.poll(() => requests.at(-1)?.filter_expression).toBe(filter);
  requests.length = 0;
  await page.reload();
  await expect.poll(() => requests[0]?.filter_expression).toBe(filter);
});

test("long geometry filters survive sorting, pagination and a fresh navigation via the fragment", async ({ page }) => {
  const requests = await mockSearch(page);
  await page.goto("/geometries?scope=all&thermo=0");
  await expect(page.getByLabel("仅显示含有热力学属性的几何")).not.toBeChecked();
  await page.getByRole("button", { name: "高级查询", exact: true }).click();
  const dialog = page.getByRole("dialog");
  const mol = "example\n" + Array.from({ length: 200 }, (_, index) =>
    createHash("sha256").update(String(index)).digest("base64"),
  ).join("\n") + "\nM  END";
  await dialog.locator('select[id^="advanced-query-field-"]').selectOption("topology_mol_block");
  await dialog.getByLabel("MOL Block").fill(mol);
  await dialog.getByRole("button", { name: "应用高级查询" }).click();
  await expect(page).toHaveURL(/#filter=z1\./);
  const fragment = new URL(page.url()).hash;
  expect(fragment.length).toBeGreaterThan(8192);
  expect(new URL(page.url()).searchParams.has("filter")).toBe(false);
  await page.getByLabel("几何构象排序字段").selectOption("atom_count");
  await expect(page).toHaveURL(/sort_by=atom_count/);
  await page.getByRole("button", { name: "下一页", exact: true }).first().click();
  await expect(page).toHaveURL(/[?&]page=2/);
  expect(new URL(page.url()).hash).toBe(fragment);
  const link = page.url();
  await page.goto("about:blank");
  requests.length = 0;
  await page.goto(link);
  await expect.poll(() => requests.length).toBeGreaterThan(0);
  expect(requests[0].offset).toBe(requests[0].limit);
  expect(requests[0].sort_by).toBe("atom_count");
  expect(JSON.parse(String(requests[0].filter_expression))).toEqual({
    operator: "and", conditions: [{ field: "topology_mol_block", value: mol }],
  });
  await page.getByLabel("清除高级查询").click();
  await expect(page).not.toHaveURL(/filter=|page=2/);
  await page.goBack();
  await expect(page).toHaveURL(link);
  await page.getByRole("button", { name: "反应路径", exact: true }).click();
  await expect(page).not.toHaveURL(/filter=|thermo=|page=2/);
});

test("invalid and oversized links do not trigger unfiltered searches", async ({ page }) => {
  const requests = await mockSearch(page);
  const oversized = deflateRawSync(JSON.stringify({operator:"and", conditions:[{field:"label",value:"A".repeat(90000)}]}));
  for (const token of ["bad", "z1." + oversized.toString("base64url")]) {
    await page.goto("/reactions?scope=all&filter=" + token);
    await expect(page.getByRole("alert")).toContainText("高级查询条件无效");
    expect(requests).toHaveLength(0);
  }
  await page.getByRole("button", { name: "清空查询" }).click();
  await expect.poll(() => requests.length).toBeGreaterThan(0);
});

for (const view of ["reactions", "statistics"]) {
  test(`${view} uses the editable reaction example only on explicit submission`, async ({ page }) => {
    const requests = await mockSearch(page);
    await page.goto(`/${view}?scope=all&da=1&has_reaction_gibbs_free_energy=1`);
    await expect.poll(() => requests.length).toBeGreaterThan(0);
    expect(new URL(page.url()).searchParams.has("da")).toBe(false);
    expect(new URL(page.url()).searchParams.get("has_reaction_gibbs_free_energy")).toBe("1");
    expect(requests[0]).not.toHaveProperty("da_reaction_center");
    expect(JSON.stringify(requests[0])).not.toContain("rxn_smarts");
    await expect(page.getByRole("checkbox", { name: /DA 反应中心/ })).toHaveCount(0);

    await page.getByRole("button", { name: "高级查询", exact: true }).click();
    const dialog = page.getByRole("dialog");
    const input = dialog.getByRole("textbox", { name: "RXN SMILES / SMARTS" });
    await expect(input).toHaveValue("");
    await dialog.getByRole("button", { name: "填入反应示例" }).click();
    await expect(input).toHaveValue("C=C.C=CC=C>>C1=CCCCC1");
    await expect(page).not.toHaveURL(/filter=/);
    await input.fill("C=C>>CC");
    await dialog.getByRole("button", { name: "应用高级查询" }).click();
    await expect(page).toHaveURL(/filter=z1\./);
    await expect.poll(() => String(requests.at(-1)?.filter_expression)).toContain("C=C>>CC");
    expect(requests.at(-1)).not.toHaveProperty("da_reaction_center");
    expect(String(requests.at(-1)?.filter_expression)).not.toContain("C1=CCCCC1");
  });
}

test("related geometries default to thermodynamic data and stay within the current topology", async ({ page }) => {
  const topologyId = "00000000-0000-7000-8000-000000000407";
  const requests: Record<string, unknown>[] = [];
  await mockSearch(page);
  await page.route("**/api/molecular_topology_detail_query_service/get_topology", route =>
    route.fulfill({ json: { id: topologyId, canonical_isomeric_smiles: "CCO", geometry_count: 2, thermodynamic_geometry_count: 1, conformer_count: 0 } }));
  await page.route("**/api/geometry_query_service/list_geometries", route => {
    const body = route.request().postDataJSON();
    requests.push(body);
    const items = body.thermodynamic_only ? [] : [{
      id: "00000000-0000-7000-8000-000000000409", topology_id: topologyId,
      project_id: project, atom_count: 9, calculation_count: 1, reaction_binding_count: 0,
      imaginary_frequency_status: "unavailable", similarity_score: null,
    }];
    return route.fulfill({ json: { items, page: { total: items.length, limit: body.limit, offset: body.offset } } });
  });
  await page.goto(`/topologies/${topologyId}?scope=all&project_id=${project}&page=13&thermo=0&sort_by=atom_count`);
  const browser = page.getByRole("region", { name: "关联几何结构" });
  const toggle = browser.getByRole("checkbox", { name: "仅显示含有热力学属性的几何" });
  await expect(toggle).toBeChecked();
  await expect(browser.locator(".workspace-empty")).toBeVisible();
  expect(requests[0]).toMatchObject({
    project_id: project, topology_id: topologyId, thermodynamic_only: true, sort_by: "default", offset: 0,
  });
  await toggle.uncheck();
  await expect(browser.locator(".geometry-card")).toHaveCount(1);
  expect(requests.at(-1)).toMatchObject({ topology_id: topologyId, thermodynamic_only: false });
  await browser.getByLabel("几何构象排序字段").selectOption("created_at");
  await expect(page).toHaveURL(/geometry_sort_by=created_at/);
  requests.length = 0;
  await page.reload();
  await expect(toggle).not.toBeChecked();
  await expect.poll(() => requests[0]).toMatchObject({
    topology_id: topologyId, thermodynamic_only: false, sort_by: "created_at",
  });

  await browser.getByLabel("SMILES 快速查询").fill("CC");
  await browser.getByLabel("SMILES 快速查询").press("Enter");
  await expect.poll(() => requests.at(-1)).toMatchObject({
    topology_id: topologyId, similarity_smiles: "CC", sort_by: "similarity",
  });
  await browser.getByRole("button", { name: "高级查询", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "高级查询" });
  const fields = dialog.locator('select[id^="advanced-query-field-"]');
  await fields.first().selectOption("minimum_atom_count");
  await dialog.locator('input[type="number"]').fill("4");
  await dialog.getByRole("button", { name: "添加条件" }).click();
  await fields.nth(1).selectOption("imaginary_frequency_status");
  await dialog.getByLabel("虚频状态条件").selectOption("present");
  await dialog.getByLabel("高级查询逻辑运算").selectOption("or");
  await dialog.getByRole("button", { name: "应用高级查询" }).click();
  await expect(page).toHaveURL(/geometry_filter=z1\./);
  await expect(toggle).toBeDisabled();
  const expected = {
    project_id: project, topology_id: null, thermodynamic_only: false, similarity_smiles: null,
    filter_expression: JSON.stringify({ operator: "and", conditions: [
      { field: "topology_id", value: topologyId },
      { operator: "or", conditions: [
        { field: "minimum_atom_count", value: 4 },
        { field: "imaginary_frequency_status", value: "present" },
      ] },
    ] }),
  };
  await expect.poll(() => requests.at(-1)).toMatchObject(expected);
  requests.length = 0;
  await page.reload();
  await expect.poll(() => requests[0]).toMatchObject(expected);
  await browser.getByLabel("清空查询", { exact: true }).click();
  await expect(toggle).toBeChecked();
  await expect.poll(() => requests.at(-1)).toMatchObject({
    topology_id: topologyId, thermodynamic_only: true, filter_expression: null, offset: 0,
  });
  const query = new URL(page.url()).searchParams;
  expect(query.get("page")).toBe("13");
  expect(query.get("sort_by")).toBe("atom_count");
  expect(query.get("thermo")).toBe("0");
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test("topology reaction and geometry cards have independent page sizes and separate TS pagination", async ({ page }) => {
  const topologyId = "00000000-0000-7000-8000-000000000408";
  const reactions = Array.from({ length: 7 }, (_, index) => ({
    id: `00000000-0000-7000-8000-00000000042${index}`,
    project_id: project, reaction_key: `Path ${index + 1}`, reaction_class: "example",
    reactant_topology_ids: [], product_topology_ids: [], similarity_score: null,
    minimum_activation_gibbs_free_energy_kcal_mol: 10 + index,
    minimum_reaction_gibbs_free_energy_kcal_mol: -3, mapped_reaction_count: 1,
  }));
  const requests: URLSearchParams[] = [];
  const mappedRequests: URLSearchParams[] = [];
  await mockSearch(page);
  await page.route("**/api/geometry_query_service/list_geometries", route => {
    const { limit, offset } = route.request().postDataJSON();
    const items = reactions.slice(offset, offset + limit).map(({ id }) => ({
      id, project_id: project, topology_id: topologyId, atom_count: 9, calculation_count: 1,
      imaginary_frequency_status: "absent", similarity_score: null, reaction_binding_count: 0,
    }));
    return route.fulfill({ json: { items, page: { total: reactions.length, limit, offset } } });
  });
  await page.route("**/api/molecular_topology_detail_query_service/get_topology", route =>
    route.fulfill({ json: { id: topologyId, canonical_isomeric_smiles: "CCO", logical_reaction_count: reactions.length } }));
  await page.route("**/api/logical-reactions?*", route => {
    const query = new URL(route.request().url()).searchParams;
    requests.push(query);
    const limit = Number(query.get("limit"));
    const offset = Number(query.get("offset"));
    return route.fulfill({ json: {
      items: reactions.slice(offset, offset + limit), page: { total: reactions.length, limit, offset },
    } });
  });
  await page.route("**/api/mapped-reactions?*", route => {
    mappedRequests.push(new URL(route.request().url()).searchParams);
    return route.fulfill({ json: { items: [], page: { total: 0, offset: 0, limit: 24 } } });
  });
  await page.goto(`/topologies/${topologyId}?scope=project&project_id=${project}&page=13&geometry_thermo=0`);
  const related = page.getByRole("region", { name: "关联反应" });
  const cards = related.locator(".reaction-path-card");
  const nav = related.getByRole("navigation", { name: "关联反应分页" });
  await expect(cards.locator("h3")).toHaveText(["Path 1", "Path 2", "Path 3"]);
  await expect(cards.first().locator(".reaction-path-strip")).toBeVisible();
  await expect(cards.first().locator(".reaction-card-footer")).toContainText("ΔG‡");
  const reactionSize = nav.getByLabel("每页数量");
  const geometries = page.getByRole("region", { name: "关联几何结构" });
  const geometryCards = geometries.locator(".geometry-card-shell");
  const geometrySizes = geometries.getByLabel("每页数量");
  await expect(geometryCards).toHaveCount(3);
  await expect(geometrySizes).toHaveCount(2);
  for (const size of [reactionSize, geometrySizes.first(), geometrySizes.last()]) {
    await expect(size).toHaveValue("3");
    await expect(size).toHaveAttribute("max", "6");
  }
  await nav.getByRole("button", { name: "下一页" }).click();
  await expect(cards.locator("h3")).toHaveText(["Path 4", "Path 5", "Path 6"]);
  await nav.getByRole("button", { name: "末页" }).click();
  await expect(cards.locator("h3")).toHaveText(["Path 7"]);
  await expect(nav.getByRole("button", { name: "下一页" })).toBeDisabled();
  await nav.getByRole("button", { name: "首页" }).click();
  await expect(cards.locator("h3")).toHaveText(["Path 1", "Path 2", "Path 3"]);
  for (const query of requests) {
    expect(Object.fromEntries(query)).toMatchObject({
      project_id: project, topology_id: topologyId, limit: "3", sort_by: "created_at", sort_direction: "desc",
    });
  }
  expect(requests.map(query => query.get("offset"))).toEqual(expect.arrayContaining(["0", "3", "6"]));
  expect(Object.fromEntries(mappedRequests[0])).toMatchObject({
    project_id: project, topology_id: topologyId, node_role: "transition_state", limit: "24",
  });
  for (const link of await cards.first().getByRole("link").all()) {
    const href = new URL(await link.getAttribute("href") ?? "", page.url());
    expect(href.pathname).toBe(`/reactions/${reactions[0].id}`);
    expect(Object.fromEntries(href.searchParams)).toEqual({ project_id: project, scope: "project" });
  }
  await nav.getByRole("button", { name: "下一页" }).click();
  await expect(cards.first().locator("h3")).toHaveText("Path 4");
  await reactionSize.fill("9");
  await reactionSize.press("Enter");
  await expect(reactionSize).toHaveValue("6");
  await expect(cards).toHaveCount(6);
  await expect(cards.first().locator("h3")).toHaveText("Path 1");
  await expect(geometryCards).toHaveCount(3);

  await geometries.getByRole("button", { name: "下一页" }).first().click();
  await expect(page).toHaveURL(/geometry_page=2/);
  await geometrySizes.last().fill("7");
  await geometrySizes.last().press("Enter");
  await expect(page).not.toHaveURL(/geometry_page=/);
  await expect(geometrySizes.first()).toHaveValue("6");
  await expect(geometryCards).toHaveCount(6);
  await geometrySizes.first().fill("4");
  await geometrySizes.first().press("Enter");
  await expect(geometrySizes.last()).toHaveValue("4");
  await expect(geometryCards).toHaveCount(4);
  await page.reload();
  await expect(cards).toHaveCount(6);
  await expect(geometryCards).toHaveCount(4);
  expect(new URL(page.url()).searchParams.get("page")).toBe("13");

  for (const width of [1920, 1440, 390]) {
    await page.setViewportSize({ width, height: 960 });
    await expect(page.getByRole("main")).toHaveCSS("width", `${Math.min(width, 1800)}px`);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  }
});

test("applying during validation reuses the request and closing discards its result", async ({ page }) => {
  const requests = await mockSearch(page);
  const url = "**/api/chemistry/reactions/validate";
  let count = 0;
  let release!: () => void;
  const delayed = new Promise<void>(resolve => { release = resolve; });
  await page.route(url, async route => {
    count++;
    await delayed;
    await route.fulfill({ json: { valid: true } });
  });

  await page.goto("/reactions?scope=all");
  const opener = page.getByRole("button", { name: "高级查询", exact: true });
  await opener.click();
  const dialog = page.getByRole("dialog", { name: "高级查询" });
  await expect(dialog.getByLabel("反应高级查询逻辑运算")).toBeFocused();
  await dialog.locator(".reaction-editor-field .topology-smiles-input input").fill("C=C>>CC");
  await expect.poll(() => count).toBe(1);
  await dialog.getByRole("button", { name: "应用高级查询" }).click();
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await expect(opener).toBeFocused();
  release();
  await page.unrouteAll({ behavior: "wait" });
  expect(count).toBe(1);
  expect(requests.every(body => !body.filter_expression)).toBe(true);
  await expect(page).not.toHaveURL(/filter=/);
});
