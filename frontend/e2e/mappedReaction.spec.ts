import { deflateRawSync } from "node:zlib";
import { expect, test } from "@playwright/test";

for (const scenario of ["complete profile", "multiple profiles", "partial profile", "no transition state"]) {
  test(`mapped detail reuses the card's thermodynamics and checks for fallback with ${scenario}`, async ({ page }, testInfo) => {
    const project = "00000000-0000-7000-8000-000000000201";
    const logical = "00000000-0000-7000-8000-000000000202";
    const id = "00000000-0000-7000-8000-000000000203";
    const mapped = {
      id, logical_reaction_id: logical, mapped_reaction_key: "path", mapping_hash: "a".repeat(64),
      mapped_reaction_smiles: "[H:1][H:2]>>[H:1][H:2]", participants: [], nodes: [],
      edges: scenario === "no transition state" ? [] : [{ transition_state_node_id: "ts" }],
      minimum_activation_gibbs_free_energy_kcal_mol: null, minimum_reaction_gibbs_free_energy_kcal_mol: null,
    };
    const state = { topologies: [], enthalpy_hartree: -12345.678901, gibbs_free_energy_hartree: -12346, entropy_cal_mol_k: 123.456 };
    const multiple = scenario === "multiple profiles";
    const complete = multiple || scenario === "complete profile";
    let profileRequests = 0;
    let fallbackRequests = 0;
    await page.route("**/health/ready", route => route.fulfill({ json: { status: "ok" } }));
    await page.route("**/api/**", route => {
      const path = new URL(route.request().url()).pathname;
      if (path === "/api/auth/me") return route.fulfill({ status: 401, json: {} });
      if (path === "/api/workspace/projects") return route.fulfill({ json: [{
        project_id: project, project_name: "Example", is_public: true, permissions: ["artifact:read"],
      }] });
      if (path === `/api/logical-reactions/${logical}`) return route.fulfill({ json: {
        id: logical, reaction_key: "example", participants: [], mapped_reactions: [mapped],
      } });
      if (path === `/api/mapped-reactions/${id}`) return route.fulfill({ json: mapped });
      if (path.endsWith("/thermodynamics")) {
        profileRequests++;
        const base = {
          mapped_reaction_id: id, level_of_theory: "B3LYP", temperature_kelvin: 298.15, pressure_atm: 1,
          reactants: state, transition_state: { ...state, gibbs_free_energy_hartree: -12345.9701 },
          products: complete ? { ...state, gibbs_free_energy_hartree: -12346.01 } : null,
          activation: { enthalpy_kcal_mol: 18, gibbs_free_energy_kcal_mol: 18.7625, entropy_cal_mol_k: -2.557 },
          reaction: complete
            ? { enthalpy_kcal_mol: -7, gibbs_free_energy_kcal_mol: -6.2751, entropy_cal_mol_k: -2.43 }
            : null,
        };
        const profiles = multiple ? [
          base,
          { ...base, level_of_theory: "Incomplete", reactants: null, activation: null, reaction: null },
          {
            ...base, level_of_theory: "wB97M-V/def2-TZVPP//B3LYP/def2-SVP", temperature_kelvin: 310, pressure_atm: 2,
            reactants: { ...state, gibbs_free_energy_hartree: -510 },
            transition_state: { ...state, gibbs_free_energy_hartree: -509.96 },
            products: { ...state, gibbs_free_energy_hartree: -510.02 },
            activation: { ...base.activation, gibbs_free_energy_kcal_mol: 25.10038 },
            reaction: { ...base.reaction, gibbs_free_energy_kcal_mol: -12.55019 },
          },
        ] : [base];
        return route.fulfill({ json: { mapped_reaction_id: id, profiles } });
      }
      if (path.endsWith("/energy-profile")) {
        fallbackRequests++;
        return route.fulfill({ json: { points: [], edges: [] } });
      }
      return route.fulfill({ status: 404 });
    });

    async function checkMetrics(selector: string) {
      const values = page.locator(`${selector} .thermo-metrics`).first().locator("strong");
      const reaction = complete ? ["-7.00", "-6.28", "-2.43"] : [];
      await expect(values).toHaveText(["18.00", "18.76", "-2.56", ...reaction, "-12345.68", "-12345.97", "123.46"]);
      for (const width of [1280, 390, 320]) {
        await page.setViewportSize({ width, height: 844 });
        expect(await values.evaluateAll(elements => elements.every(element => {
          const cell = element.parentElement!;
          return cell.scrollWidth <= cell.clientWidth && element.scrollWidth <= element.clientWidth;
        }))).toBe(true);
      }
    }

    const filter = deflateRawSync(JSON.stringify({
      operator: "and", conditions: [{ field: "reaction_key", value: "example" }],
    })).toString("base64url");
    const hash = "#filter=z1." + filter;
    await page.goto(`/reactions/${logical}?project_id=${project}&page=3${hash}`);
    const backLink = new URL(await page.locator(".entity-back-link").first().getAttribute("href") ?? "", page.url());
    expect(backLink.hash).toBe(hash);
    expect(backLink.searchParams.get("page")).toBe("3");
    await page.locator(".mapped-summary-card summary").click();
    await expect(page.locator(".mapped-summary-card .thermo-profile").first()).toBeVisible();
    await checkMetrics(".mapped-summary-card");
    await page.getByRole("link", { name: "打开映射反应详情" }).click();
    await expect(page.locator(".mapped-reaction-expansion .thermo-profile").first()).toBeVisible();
    await checkMetrics(".mapped-reaction-expansion");
    expect(new URL(page.url()).hash).toBe(hash);
    if (scenario === "complete profile") {
      const diagram = page.locator(".reaction-potential-energy");
      await expect(diagram).toBeVisible();
      await expect(diagram.locator(".potential-absolute-label")).toHaveText(["G -12346.00 Eh", "G -12345.97 Eh", "G -12346.01 Eh"]);
      await expect(diagram.locator(".potential-relative-label").nth(1)).toHaveText("+18.76 kcal/mol");
      await page.getByLabel("界面语言").selectOption("en-US");
      await expect(diagram).toContainText("Gibbs free energy");
      await expect(page.locator(".thermo-metrics")).toContainText("Reaction ΔG");
      await checkMetrics(".mapped-reaction-expansion");
      expect(new URL(page.url()).hash).toBe(hash);
    }
    if (multiple) {
      const diagram = page.locator(".reaction-potential-energy");
      const options = diagram.getByRole("group", { name: "势能面计算方案" });
      const rows = diagram.locator(".reaction-potential-energy-metrics dl");
      const chart = diagram.locator("canvas");
      await expect(chart).toBeVisible();
      await expect(options.getByRole("button")).toHaveCount(3);
      await expect(options).not.toContainText("Incomplete");
      await expect(options).toContainText("310.00 K · 2.00 atm");
      await expect(rows).toHaveCount(2);
      await expect(rows.nth(0)).toContainText("+18.76");
      await expect(rows.nth(1)).toContainText("+25.10");
      await expect(rows.nth(1)).toContainText("+37.65");
      await expect(rows.nth(1)).toContainText("-12.55");
      await expect(diagram.locator(".potential-relative-label")).toHaveText([
        "+0.00 kcal/mol", "+0.00 kcal/mol", "+18.76 kcal/mol", "+25.10 kcal/mol", "-6.28 kcal/mol", "-12.55 kcal/mol",
      ]);
      for (const width of [320, 1280]) {
        await page.setViewportSize({ width, height: 980 });
        await expect.poll(() => chart.evaluate(el => {
          const container = el.closest(".reaction-potential-energy-chart")!;
          return Math.abs(el.clientWidth - container.clientWidth) <= 1;
        })).toBe(true);
        expect(await diagram.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
        await diagram.evaluate(el => el.scrollIntoView({ block: "center" }));
        await diagram.screenshot({ path: testInfo.outputPath(`gibbs-${width}.png`) });
      }
      await chart.hover();
      await expect(diagram.locator(".potential-energy-tooltip")).toContainText("+25.10");
      await expect(diagram.locator(".potential-energy-tooltip")).toContainText("+18.76");
      await options.getByRole("button", { name: /计算方案 03/ }).click();
      await expect(rows).toHaveCount(1);
      await expect(rows).toContainText("25.10");
      await expect(diagram.locator(".potential-absolute-label")).toHaveText(["G -510.00 Eh", "G -509.96 Eh", "G -510.02 Eh"]);
      await page.getByLabel("界面语言").selectOption("en-US");
      await expect(diagram.getByRole("button", { name: /Profile 03/ })).toHaveAttribute("aria-pressed", "true");
      await diagram.getByRole("button", { name: "Compare all" }).click();
      await expect(rows).toHaveCount(2);
    }
    if (scenario === "partial profile") await expect.poll(() => fallbackRequests).toBe(1);
    expect(profileRequests).toBe(1);
    expect(fallbackRequests).toBe(scenario === "partial profile" ? 1 : 0);
  });
}
