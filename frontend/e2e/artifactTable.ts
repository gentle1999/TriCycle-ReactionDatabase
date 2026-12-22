import { expect, type Page } from "@playwright/test";

export async function expectFullWidthArtifactPanel(page: Page) {
  const table = page.locator(".artifacts-table");
  const columns = await table.locator("thead th").count();
  await expect(table.locator(".artifact-frames-row > td")).toHaveJSProperty("colSpan", columns);
  const row = await table.locator(".artifact-row.is-expanded").boundingBox();
  const panel = await table.locator(".artifact-frames-panel").boundingBox();
  expect(row).not.toBeNull();
  expect(panel).not.toBeNull();
  expect(Math.abs(panel!.x - row!.x)).toBeLessThanOrEqual(1);
  expect(Math.abs(panel!.width - row!.width)).toBeLessThanOrEqual(1);
}
