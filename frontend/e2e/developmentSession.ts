import { expect, type Page, type TestInfo } from "@playwright/test";

export async function loginForDevelopment(
  { page, baseURL }: { page: Page; baseURL?: string },
  testInfo: TestInfo,
) {
  if (testInfo.tags.includes("@anonymous")) return;
  const token = process.env.TRICYCLE_DEVELOPMENT_ACCESS_TOKEN;
  if (!token || baseURL !== "http://127.0.0.1:5173") return;
  const login = await page.request.post("/api/auth/login", {
    headers: { Authorization: "Bearer " + token },
    maxRedirects: 0,
  });
  expect(login.status()).toBe(204);
}
