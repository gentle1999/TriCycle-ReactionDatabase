import { expect, test } from "@playwright/test";

const projectId = "00000000-0000-7000-8000-000000000201";

test.beforeEach(async ({ page }) => {
  await page.route("**/health/ready", route => route.fulfill({ json: { postgresql_version: "16" } }));
  await page.route("**/api/**", route => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/api/auth/me") return route.fulfill({ json: {
      id: "user", display_name: "Reviewer", identity: { subject: "local" },
      projects: [{
        project_id: projectId, project_name: "Sample", project_slug: "sample",
        organization_id: projectId, organization_name: "Lab",
        permissions: ["artifact:read", "artifact:upload", "artifact:download"],
      }],
    } });
    if (path.endsWith("/totals")) return route.fulfill({ json: {
      reactions: 0, mappedReactions: 0, geometries: 0, artifacts: 0, frames: 0,
    } });
    if (path.endsWith("/statistics")) return route.fulfill({ json: {
      mapped_reaction_count: 0, profile_count: 0, activation_profile_count: 0, reaction_profile_count: 0,
      complete_profile_count: 0, activation_gibbs_free_energy_kcal_mol: [], reaction_gibbs_free_energy_kcal_mol: [],
      temperature_kelvin: [], level_of_theory: [], scatter: [],
    } });
    if (/\/(reactions|geometries|topologies|artifacts|uploads)$/.test(path)) return route.fulfill({ json: {
      items: [], total: 0, page: { total: 0, limit: 25, offset: 0 },
    } });
    return route.fulfill({ json: [] });
  });
});

test.describe("system language", () => {
  test.use({ locale: "en-GB" });

  test("follows the browser until overridden and resumes after reset", async ({ page }) => {
    const locale = page.locator(".locale-selector select");
    const html = page.locator("html");
    const saved = () => page.evaluate(() => localStorage.getItem("tricycle.locale"));
    const switchSystem = (language: string) => page.evaluate(value => {
      Object.defineProperty(navigator, "languages", { configurable: true, value: [value] });
      window.dispatchEvent(new Event("languagechange"));
    }, language);
    await page.goto("/reactions?scope=all");
    await expect(locale).toHaveValue("auto");
    await expect(html).toHaveAttribute("lang", "en-US");
    await expect(page.getByRole("button", { name: "Advanced search", exact: true })).toBeVisible();
    expect(await saved()).toBeNull();
    await switchSystem("zh-TW");
    await expect(html).toHaveAttribute("lang", "zh-CN");
    await expect(page.getByLabel("界面语言")).toHaveValue("auto");
    await locale.selectOption("zh-CN");
    await switchSystem("en-CA");
    await expect(html).toHaveAttribute("lang", "zh-CN");
    await page.reload();
    await expect(locale).toHaveValue("zh-CN");
    await expect(html).toHaveAttribute("lang", "zh-CN");
    await locale.selectOption("auto");
    await expect(html).toHaveAttribute("lang", "en-US");
    expect(await saved()).toBeNull();
    await page.reload();
    await expect(page.getByLabel("Language", { exact: true })).toHaveValue("auto");
  });
});

test("changing language updates open forms, validation and sorting without changing the query", async ({ page }) => {
  await page.goto("/reactions?scope=all&sort_by=reaction_class&sort_direction=asc");
  const locale = page.locator(".locale-selector select");
  const input = page.getByRole("searchbox");
  await input.fill("bad");
  await expect(page.locator(".query-validation-indicator")).toHaveAttribute("title", /请输入/);
  const url = page.url();
  await locale.selectOption("en-US");
  await expect(page.locator("html")).toHaveAttribute("lang", "en-US");
  await expect(page.locator(".query-validation-indicator")).toHaveAttribute("title", /reactants>>products/);
  await expect(input).toHaveValue("bad");
  await expect(page.getByLabel("Reaction sort field")).toHaveValue("reaction_class");
  await expect(page.getByLabel("Reaction sort field").locator("option:checked")).toHaveText("Reaction class");
  await page.getByRole("button", { name: "Advanced search", exact: true }).click();
  const dialog = page.getByRole("dialog");
  const fields = dialog.locator('select[id^="reaction-advanced-query-field-"]');
  await fields.selectOption("label");
  await dialog.getByRole("button", { name: "Apply advanced search" }).click();
  await expect(dialog.getByRole("alert")).toContainText("Reaction name");
  await locale.selectOption("zh-CN");
  await expect(dialog.getByRole("alert")).toContainText("反应名称");
  await dialog.getByLabel("反应名称条件值").fill("底物 A + [C:1]");
  await locale.selectOption("en-US");
  await expect(dialog.getByLabel("Value for Reaction name")).toHaveValue("底物 A + [C:1]");
  await expect(page).toHaveURL(url);
  await page.reload();
  await expect(page.getByLabel("Language", { exact: true })).toHaveValue("en-US");
  await expect(page.getByLabel("Reaction sort direction")).toHaveValue("asc");
});

test("English covers catalogs, dialogs, help and account pages at desktop and mobile widths", async ({ page }) => {
  await page.goto("/reactions?scope=all");
  await page.getByLabel("界面语言").selectOption("en-US");
  for (const [path, text] of [
    ["reactions", "No matching logical reactions"], ["geometries", "No matching geometries"],
    ["topologies", "No matching molecular topologies"], ["help/topology-query", "Topology search help"],
    ["artifacts", "No matching files"], ["statistics", "Reaction path distributions"],
    ["exports", "Download CSV"], ["uploads", "Upload queue"], ["account", "Account and access"],
    ["projects", "Filter projects"], ["organizations", "New organization"], ["nexusx", "Developer endpoints"],
    ["help/reaction-query", "Writing RXN SMARTS"], ["help/geometry-query", "Structure filters"],
    ["help/artifact-query", "File identifier or name"],
  ]) {
    await page.goto(`/${path}?scope=all`);
    await expect(page.locator("body")).toContainText(text);
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: 850 });
      const fits = await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth &&
        [...document.querySelectorAll(".filter-actions button")].every(el => el.scrollWidth <= el.clientWidth + 1));
      expect(fits, path + " at " + width).toBe(true);
    }
    if (["reactions", "geometries", "topologies", "artifacts"].includes(path)) {
      await page.getByRole("button", { name: /^Advanced (search|filters)$/ }).click();
      await expect(page.getByRole("dialog")).toBeVisible();
    }
    const copy = await page.evaluate(() => [
      document.body.innerText, ...Array.from(document.body.querySelectorAll("[title], [placeholder], [aria-label]"), el =>
        ["title", "placeholder", "aria-label"].map(key => el.getAttribute(key)).join(" ")),
    ].join(" ").replaceAll("中文", ""));
    expect(copy, path).not.toMatch(/\p{Script=Han}|\bui\.\w+/u);
  }
});

test("CSV export starts without a reaction template and accepts a custom structure", async ({ page }) => {
  await page.route("**/api/workspace/export.csv", route => route.fulfill({ contentType: "text/csv", body: "id\n" }));
  await page.goto("/exports?scope=all");
  const input = page.locator(".export-input-label textarea");
  await expect(input).toHaveValue("");
  const download = async () => {
    const request = page.waitForRequest(req => req.url().endsWith("/api/workspace/export.csv"));
    await page.getByRole("button", { name: "下载 CSV" }).click();
    return (await request).postDataJSON();
  };
  const initial = await download();
  expect(initial).not.toHaveProperty("da_reaction_center");
  const energyFilters = [
    { field: "has_activation_gibbs_free_energy", value: true },
    { field: "has_reaction_gibbs_free_energy", value: true },
  ];
  expect(JSON.parse(initial.filter_expression).conditions).toEqual(energyFilters);
  await page.getByRole("button", { name: "填入反应示例" }).click();
  await expect(input).toHaveValue("C=C.C=CC=C>>C1=CCCCC1");
  await input.fill("C=C>>CC");
  const body = await download();
  expect(body).not.toHaveProperty("da_reaction_center");
  expect(JSON.parse(body.filter_expression).conditions).toEqual([{ field: "rxn_smarts", value: "C=C>>CC" }, ...energyFilters]);
});
