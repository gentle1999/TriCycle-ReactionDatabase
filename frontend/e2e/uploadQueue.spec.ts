import { expect, test } from "@playwright/test";

import { loginForDevelopment } from "./developmentSession";

test.beforeEach(loginForDevelopment);

function uploadBatchFixture(
  id: string,
  values: Partial<Record<string, unknown>> = {},
): Record<string, unknown> {
  return {
    id,
    created_at: "2026-08-20T08:00:00Z",
    updated_at: "2026-08-20T08:00:00Z",
    project_id: "00000000-0000-7000-8000-000000000201",
    created_by_user_id: "00000000-0000-7000-8000-000000000002",
    artifact_kind: "auxiliary",
    status: "active",
    shared_metadata: { campaign: "e2e-screen" },
    total_count: 3,
    total_bytes: 30,
    succeeded_count: 0,
    failed_count: 0,
    cancelled_count: 0,
    uploading_count: 0,
    ...values,
  };
}

function uploadBatchItemFixture(
  clientFileId: string,
  filename: string,
  values: Partial<Record<string, unknown>> = {},
): Record<string, unknown> {
  return {
    id: crypto.randomUUID(),
    created_at: "2026-08-20T08:00:00Z",
    updated_at: "2026-08-20T08:00:00Z",
    client_file_id: clientFileId,
    position: 0,
    original_filename: filename,
    relative_path: filename,
    size_bytes: 10,
    media_type: "text/plain",
    status: "succeeded",
    attempt_count: 1,
    artifact_file_id: "00000000-0000-7000-8000-000000000905",
    error_code: null,
    error_message: null,
    metadata: { campaign: "e2e-screen" },
    ...values,
  };
}

test("authenticated artifact upload controls fit desktop, tablet, and mobile", async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 1440, height: 960 });
  await page.goto("/artifacts");
  await expect(page.getByRole("heading", { name: "原始文件" })).toBeVisible();
  await page.getByRole("link", { name: "批量上传" }).click();
  await expect(page.getByRole("heading", { name: "批量文件上传" })).toBeVisible();
  await expect(page.getByRole("button", { name: "选择文件", exact: true })).toBeVisible();
  await expect(page.getByRole("combobox", { name: "上传文件类型" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.screenshot({ path: testInfo.outputPath("desktop-artifact-upload.png"), fullPage: true });

  await page.setViewportSize({ width: 820, height: 900 });
  await expect(page.getByRole("button", { name: "选择文件", exact: true })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.screenshot({ path: testInfo.outputPath("tablet-artifact-upload.png"), fullPage: true });

  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.getByRole("button", { name: "选择文件", exact: true })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.screenshot({ path: testInfo.outputPath("mobile-artifact-upload.png"), fullPage: true });
});

test("upload file and folder selections append to one queue", async ({ page }) => {
  await page.goto("/uploads");
  const inputs = page.locator('.upload-source-actions input[type="file"]');

  await inputs.nth(0).evaluate((element) => {
    const transfer = new DataTransfer();
    transfer.items.add(new File(["file"], "single.log", { type: "text/plain" }));
    const input = element as HTMLInputElement;
    input.files = transfer.files;
    input.dispatchEvent(new Event("change", { bubbles: true }));
  });
  await inputs.nth(1).evaluate((element) => {
    const transfer = new DataTransfer();
    for (const path of ["folder-a/a.log", "folder-b/b.log"]) {
      const filename = path.slice(path.lastIndexOf("/") + 1);
      const file = new File([path], filename, { type: "text/plain" });
      Object.defineProperty(file, "webkitRelativePath", { value: path });
      transfer.items.add(file);
    }
    const input = element as HTMLInputElement;
    input.files = transfer.files;
    input.dispatchEvent(new Event("change", { bubbles: true }));
  });

  await expect(page.locator(".upload-source header")).toContainText("3 个");
  await expect(page.locator(".upload-task-list")).toContainText("folder-a/a.log");
  await expect(page.locator(".upload-task-list")).toContainText("folder-b/b.log");
});

test("dropping multiple folders recursively adds every file", async ({ page }) => {
  await page.goto("/uploads");
  await page.locator(".upload-dropzone").evaluate((zone) => {
    const fileEntry = (name: string, content: string) => ({
      isFile: true,
      isDirectory: false,
      name,
      file: (success: (file: File) => void) => success(new File([content], name, { type: "text/plain" })),
    });
    const directoryEntry = (name: string, children: unknown[]) => {
      let firstRead = true;
      return {
        isFile: false,
        isDirectory: true,
        name,
        createReader: () => ({
          readEntries: (success: (entries: unknown[]) => void) => {
            // Defer the callback: the application's readNext loop drives the
            // next read synchronously, so a synchronous mock would recurse
            // before this reader can flip its `firstRead` flag.
            queueMicrotask(() => {
              success(firstRead ? children : []);
              firstRead = false;
            });
          },
        }),
      };
    };
    const entries = [
      directoryEntry("folder-a", [fileEntry("a.log", "a")]),
      directoryEntry("folder-b", [
        fileEntry("b.log", "b"),
        directoryEntry("nested", [fileEntry("c.log", "c")]),
      ]),
    ];
    const transfer = new DataTransfer();
    entries.forEach((_, index) => {
      transfer.items.add(new File([String(index)], `folder-${index}.placeholder`));
    });
    const event = new DragEvent("drop", { bubbles: true, cancelable: true, dataTransfer: transfer });
    // Chromium wraps each item again on access. Override the prototype only
    // for the synchronous drop event so later interactions use the native API.
    const proto = DataTransferItem.prototype;
    const original = Object.getOwnPropertyDescriptor(proto, "webkitGetAsEntry");
    Object.defineProperty(proto, "webkitGetAsEntry", {
      configurable: true,
      value: () => entries.shift() ?? null,
    });
    try {
      zone.dispatchEvent(event);
    } finally {
      if (original) Object.defineProperty(proto, "webkitGetAsEntry", original);
      else Reflect.deleteProperty(proto, "webkitGetAsEntry");
    }
  });

  await expect(page.locator(".upload-source header")).toContainText("3 个");
  await expect(page.locator(".upload-task-list")).toContainText("folder-a/a.log");
  await expect(page.locator(".upload-task-list")).toContainText("folder-b/b.log");
  await expect(page.locator(".upload-task-list")).toContainText("folder-b/nested/c.log");
});

test("selected artifact files use one MolOP batch request", async ({ page }) => {
  const batchId = "00000000-0000-7000-8000-000000000801";
  let batchRequests = 0;
  let completedUploads = 0;
  const manifest = new Map<string, { name: string; size: number }>();
  await page.route("**/api/upload-batches**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.pathname === "/api/upload-batches" && request.method() === "GET") {
      await route.fulfill({ contentType: "application/json", body: JSON.stringify({ items: [], total: 0, limit: 8, offset: 0 }) });
      return;
    }
    if (url.pathname === "/api/upload-batches" && request.method() === "POST") {
      const body = request.postDataJSON() as { files: Array<{ client_file_id: string; original_filename: string; size_bytes: number }>; shared_metadata: Record<string, string> };
      expect(body.shared_metadata).toEqual({ campaign: "parallel-screen" });
      for (const file of body.files) manifest.set(file.client_file_id, { name: file.original_filename, size: file.size_bytes });
      await route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify(uploadBatchFixture(batchId, { total_count: 3, total_bytes: 30, shared_metadata: body.shared_metadata })) });
      return;
    }
    if (url.pathname === `/api/upload-batches/${batchId}` && request.method() === "GET") {
      await route.fulfill({ contentType: "application/json", body: JSON.stringify(uploadBatchFixture(batchId, { status: completedUploads === 3 ? "completed" : "active", succeeded_count: completedUploads, total_count: 3, total_bytes: 30 })) });
      return;
    }
    if (!url.pathname.endsWith(`/upload-batches/${batchId}/files`) || request.method() !== "POST") {
      await route.fallback();
      return;
    }
    batchRequests += 1;
    completedUploads = manifest.size;
    await route.fulfill({
      contentType: "application/json",
      body: JSON.stringify([...manifest.entries()].map(([clientFileId, file]) =>
        uploadBatchItemFixture(clientFileId, file.name, { size_bytes: file.size }),
      )),
    });
  });

  await page.goto("/uploads");
  await page.getByRole("combobox", { name: "上传文件类型" }).selectOption("auxiliary");
  await page.getByLabel("元数据键").fill("campaign");
  await page.getByLabel("元数据值").fill("parallel-screen");
  await page.locator('.upload-source-actions input[type="file"]').first().setInputFiles(
    Array.from({ length: 3 }, (_, index) => ({
      name: `parallel-${index}.txt`,
      mimeType: "text/plain",
      buffer: Buffer.from(`parallel-${index}`),
    })),
  );

  await page.getByRole("button", { name: "开始上传" }).click();
  await expect(page.locator(".upload-progress-band")).toContainText("3完成");
  expect(batchRequests).toBe(1);
});

test("upload creation locks the manifest and split requests honor the selected concurrency", async ({ page }) => {
  const id = "00000000-0000-7000-8000-000000000833";
  type FileEntry = { client_file_id: string; original_filename: string };
  let files: FileEntry[] = [];
  let creates = 0;
  let releaseCreation!: () => void;
  const creation = new Promise<void>(resolve => { releaseCreation = resolve; });
  let releasePart!: () => void;
  const firstPart = new Promise<void>(resolve => { releasePart = resolve; });
  const groups: number[] = [];
  const completed: string[] = [];
  await page.route("**/api/upload-batches**", async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path === "/api/upload-batches") {
      if (request.method() === "GET") return route.fulfill({ json: { items: [], total: 0, limit: 8, offset: 0 } });
      creates++;
      files = request.postDataJSON().files;
      await creation;
      return route.fulfill({ status: 201, json: uploadBatchFixture(id, { total_count: files.length }) });
    }
    if (path === `/api/upload-batches/${id}/files`) {
      const body = request.postDataBuffer()?.toString() ?? "";
      const group = files.filter(file => body.includes(file.client_file_id));
      groups.push(group.length);
      if (group.length > 2) return route.fulfill({ status: 413, json: { detail: "request too large" } });
      if (groups.length === 2) await firstPart;
      completed.push(...group.map(file => file.client_file_id));
      return route.fulfill({ json: group.map(file => uploadBatchItemFixture(file.client_file_id, file.original_filename)) });
    }
    return route.fulfill({ json: uploadBatchFixture(id, {
      total_count: files.length, succeeded_count: completed.length, status: "completed",
    }) });
  });
  await page.goto("/uploads");
  await page.getByRole("slider", { name: "上传并发数" }).press("Home");
  const picker = page.locator('.upload-source-actions input[type="file"]').first();
  await picker.setInputFiles(Array.from({ length: 4 }, (_, index) => ({
    name: index + ".log", mimeType: "text/plain", buffer: Buffer.from("content"),
  })));
  await page.getByRole("button", { name: "开始上传" }).evaluate((button: HTMLButtonElement) => {
    button.click();
    button.click();
  });
  await expect(picker).toBeDisabled();
  await page.locator(".upload-dropzone").evaluate(zone => {
    const dataTransfer = new DataTransfer();
    dataTransfer.items.add(new File(["late"], "late.log"));
    zone.dispatchEvent(new DragEvent("drop", { bubbles: true, dataTransfer }));
  });
  await expect(page.locator(".upload-task-row")).toHaveCount(4);
  releaseCreation();
  await expect.poll(() => groups.length).toBeGreaterThanOrEqual(2);
  expect(creates).toBe(1);
  expect(groups).toEqual([4, 2]);
  releasePart();
  await expect(page.locator(".upload-progress-band")).toContainText("4完成");
  expect(groups).toEqual([4, 2, 2]);
  expect(completed).toEqual(files.map(file => file.client_file_id));
});

test("upload queue automatically retries a rate-limited file", async ({ page }) => {
  const batchId = "00000000-0000-7000-8000-000000000806";
  let clientFileId = "";
  let uploadAttempts = 0;
  await page.route("**/api/upload-batches**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.pathname === "/api/upload-batches" && request.method() === "GET") {
      await route.fulfill({ contentType: "application/json", body: JSON.stringify({ items: [], total: 0, limit: 8, offset: 0 }) });
      return;
    }
    if (url.pathname === "/api/upload-batches" && request.method() === "POST") {
      const body = request.postDataJSON() as { files: Array<{ client_file_id: string }> };
      clientFileId = body.files[0].client_file_id;
      await route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify(uploadBatchFixture(batchId, { total_count: 1, total_bytes: 4 })) });
      return;
    }
    if (url.pathname === `/api/upload-batches/${batchId}` && request.method() === "GET") {
      await route.fulfill({ contentType: "application/json", body: JSON.stringify(uploadBatchFixture(batchId, { status: uploadAttempts === 2 ? "completed" : "active", total_count: 1, total_bytes: 4, succeeded_count: uploadAttempts === 2 ? 1 : 0 })) });
      return;
    }
    if (url.pathname.endsWith(`/upload-batches/${batchId}/files`) && request.method() === "POST") {
      uploadAttempts += 1;
      if (uploadAttempts === 1) {
        await route.fulfill({ status: 429, headers: { "retry-after": "0" }, contentType: "application/json", body: JSON.stringify({ detail: "rate limited" }) });
        return;
      }
      await route.fulfill({ contentType: "application/json", body: JSON.stringify([
        uploadBatchItemFixture(clientFileId, "retry-after.log", { size_bytes: 4, attempt_count: 1 }),
      ]) });
      return;
    }
    await route.fallback();
  });

  await page.goto("/uploads");
  await page.locator('.upload-source-actions input[type="file"]').first().setInputFiles({
    name: "retry-after.log",
    mimeType: "text/plain",
    buffer: Buffer.from("data"),
  });
  await page.getByRole("button", { name: "开始上传" }).click();
  const row = page.locator(".upload-task-row").filter({ hasText: "retry-after.log" });
  await expect(row).toHaveCount(0);
  await expect(page.locator(".upload-source header")).toContainText("0 个");
  expect(uploadAttempts).toBe(2);
});

test("opening an uploaded file keeps the remaining upload request alive", async ({ page }) => {
  const batchId = "00000000-0000-7000-8000-000000000807";
  const artifactId = "00000000-0000-7000-8000-000000000808";
  const manifest = new Map<string, { name: string; size: number }>();
  const statuses = new Map<string, "queued" | "succeeded">();
  let uploadRequestCount = 0;
  let uploadRequestFailures = 0;
  let releaseDelayedUpload!: () => void;
  const delayedUploadRelease = new Promise<void>((resolve) => {
    releaseDelayedUpload = resolve;
  });
  let delayedUploadStartedResolve!: () => void;
  const delayedUploadStarted = new Promise<void>((resolve) => {
    delayedUploadStartedResolve = resolve;
  });
  let delayedUploadCompletedResolve!: () => void;
  const delayedUploadCompleted = new Promise<void>((resolve) => {
    delayedUploadCompletedResolve = resolve;
  });
  page.on("requestfailed", (request) => {
    if (new URL(request.url()).pathname === `/api/upload-batches/${batchId}/files`) {
      uploadRequestFailures += 1;
    }
  });

  await page.route("**/api/upload-batches**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.pathname === "/api/upload-batches" && request.method() === "GET") {
      await route.fulfill({
        contentType: "application/json",
        body: JSON.stringify({
          items: manifest.size ? [uploadBatchFixture(batchId, {
            total_count: manifest.size,
            total_bytes: [...manifest.values()].reduce((sum, file) => sum + file.size, 0),
            succeeded_count: [...statuses.values()].filter((status) => status === "succeeded").length,
          })] : [],
          total: manifest.size ? 1 : 0,
          limit: 8,
          offset: 0,
        }),
      });
      return;
    }
    if (url.pathname === "/api/upload-batches" && request.method() === "POST") {
      const body = request.postDataJSON() as {
        files: Array<{ client_file_id: string; original_filename: string; size_bytes: number }>;
      };
      for (const file of body.files) {
        manifest.set(file.client_file_id, { name: file.original_filename, size: file.size_bytes });
        statuses.set(file.client_file_id, "queued");
      }
      await route.fulfill({
        status: 201,
        contentType: "application/json",
        body: JSON.stringify(uploadBatchFixture(batchId, {
          total_count: manifest.size,
          total_bytes: [...manifest.values()].reduce((sum, file) => sum + file.size, 0),
        })),
      });
      return;
    }
    if (url.pathname === `/api/upload-batches/${batchId}` && request.method() === "GET") {
      const succeeded = [...statuses.values()].filter((status) => status === "succeeded").length;
      await route.fulfill({
        contentType: "application/json",
        body: JSON.stringify(uploadBatchFixture(batchId, {
          status: succeeded === manifest.size ? "completed" : "active",
          total_count: manifest.size,
          total_bytes: [...manifest.values()].reduce((sum, file) => sum + file.size, 0),
          succeeded_count: succeeded,
          uploading_count: succeeded === manifest.size ? 0 : manifest.size - succeeded,
        })),
      });
      return;
    }
    if (url.pathname === `/api/upload-batches/${batchId}/items` && request.method() === "GET") {
      const items = [...manifest.entries()].map(([clientFileId, file], position) =>
        uploadBatchItemFixture(clientFileId, file.name, {
          position,
          size_bytes: file.size,
          status: statuses.get(clientFileId),
          artifact_file_id: statuses.get(clientFileId) === "succeeded" ? artifactId : null,
        }),
      );
      await route.fulfill({
        contentType: "application/json",
        body: JSON.stringify({ items, total: items.length, limit: 100, offset: 0 }),
      });
      return;
    }
    if (url.pathname !== `/api/upload-batches/${batchId}/files` || request.method() !== "POST") {
      await route.fallback();
      return;
    }
    uploadRequestCount += 1;
    const requestBody = request.postDataBuffer()?.toString() ?? "";
    const selected = [...manifest.entries()].filter(([clientFileId]) => requestBody.includes(clientFileId));
    if (uploadRequestCount === 2) {
      delayedUploadStartedResolve();
      await delayedUploadRelease;
    }
    for (const [clientFileId] of selected) statuses.set(clientFileId, "succeeded");
    await route.fulfill({
      contentType: "application/json",
      body: JSON.stringify(selected.map(([clientFileId, file], position) =>
        uploadBatchItemFixture(clientFileId, file.name, {
          position,
          size_bytes: file.size,
          artifact_file_id: artifactId,
        }),
      )),
    });
    if (uploadRequestCount === 2) delayedUploadCompletedResolve();
  });

  await page.goto("/uploads");
  await page.getByRole("combobox", { name: "上传文件类型" }).selectOption("auxiliary");
  await page.getByRole("slider", { name: "上传并发数" }).fill("2");
  await page.locator('.upload-source-actions input[type="file"]').first().setInputFiles(
    Array.from({ length: 33 }, (_, index) => ({
      name: `detail-navigation-${String(index).padStart(2, "0")}.txt`,
      mimeType: "text/plain",
      buffer: Buffer.from(`file-${index}`),
    })),
  );
  await page.getByRole("button", { name: "开始上传" }).click();
  await delayedUploadStarted;
  const uploadedRow = page.locator(".upload-task-row.is-succeeded").first();
  await expect(uploadedRow).toBeVisible();
  await uploadedRow.getByRole("link", { name: "查看文件" }).click();
  await expect(page).toHaveURL(new RegExp(`/artifacts/${artifactId}`));

  releaseDelayedUpload();
  await delayedUploadCompleted;
  expect(uploadRequestFailures).toBe(0);
  await page.goto(`/uploads?batch=${batchId}`);
  await expect(page.locator(".upload-progress-band")).toContainText("33完成");
});

test("an interrupted upload batch can be returned to the waiting queue", async ({ page }) => {
  const batchId = "00000000-0000-7000-8000-000000000809";
  const clientFileId = "00000000-0000-7000-8000-000000000810";
  let recovered = false;
  await page.route("**/api/upload-batches**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const batch = uploadBatchFixture(batchId, {
      total_count: 1,
      total_bytes: 7,
      uploading_count: recovered ? 0 : 1,
    });
    if (url.pathname === "/api/upload-batches" && request.method() === "GET") {
      await route.fulfill({
        contentType: "application/json",
        body: JSON.stringify({ items: [batch], total: 1, limit: 8, offset: 0 }),
      });
      return;
    }
    if (url.pathname === `/api/upload-batches/${batchId}` && request.method() === "GET") {
      await route.fulfill({ contentType: "application/json", body: JSON.stringify(batch) });
      return;
    }
    if (url.pathname === `/api/upload-batches/${batchId}/recover` && request.method() === "POST") {
      recovered = true;
      await route.fulfill({
        contentType: "application/json",
        body: JSON.stringify(uploadBatchFixture(batchId, {
          total_count: 1,
          total_bytes: 7,
          uploading_count: 0,
        })),
      });
      return;
    }
    if (url.pathname === `/api/upload-batches/${batchId}/items` && request.method() === "GET") {
      const item = uploadBatchItemFixture(clientFileId, "interrupted.log", {
        size_bytes: 7,
        status: recovered ? "queued" : "uploading",
        artifact_file_id: null,
        attempt_count: 1,
      });
      await route.fulfill({
        contentType: "application/json",
        body: JSON.stringify({ items: [item], total: 1, limit: 100, offset: 0 }),
      });
      return;
    }
    await route.fallback();
  });

  await page.goto(`/uploads?batch=${batchId}`);
  await expect(page.locator(".upload-task-row").filter({ hasText: "interrupted.log" })).toContainText("上传中");
  await page.getByRole("button", { name: "恢复中断上传" }).click();
  await expect(page.getByRole("alert")).toContainText("已恢复到等待队列");
  await expect(page.locator(".upload-task-row").filter({ hasText: "interrupted.log" })).toContainText("等待");
  await expect(page.getByRole("button", { name: "重新选择文件", exact: true })).toBeVisible();
});

test("upload queue shows artifact parsing after transport succeeds", async ({ page }) => {
  const batchId = "00000000-0000-7000-8000-000000000818";
  const clientFileId = "00000000-0000-7000-8000-000000000819";

  await page.route("**/api/upload-batches**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.pathname === "/api/upload-batches" && request.method() === "GET") {
      await route.fulfill({
        contentType: "application/json",
        body: JSON.stringify({
          items: [uploadBatchFixture(batchId, { status: "completed", succeeded_count: 1, total_count: 1 })],
          total: 1,
          limit: 25,
          offset: 0,
        }),
      });
      return;
    }
    if (url.pathname === `/api/upload-batches/${batchId}` && request.method() === "GET") {
      await route.fulfill({
        contentType: "application/json",
        body: JSON.stringify(uploadBatchFixture(batchId, { status: "completed", succeeded_count: 1, total_count: 1 })),
      });
      return;
    }
    if (url.pathname === `/api/upload-batches/${batchId}/items` && request.method() === "GET") {
      const item = uploadBatchItemFixture(clientFileId, "background-parse.log", {
        ingestion_status: "pending",
        ingestion_error_message: null,
      });
      await route.fulfill({
        contentType: "application/json",
        body: JSON.stringify({ items: [item], total: 1, limit: 100, offset: 0 }),
      });
      return;
    }
    await route.fallback();
  });

  await page.goto(`/uploads?batch=${batchId}`);
  const row = page.locator(".upload-task-row").filter({ hasText: "background-parse.log" });
  await expect(row).toContainText("已上传，等待解析");
  await expect(row).not.toHaveClass(/is-parsing/);
});

test("reopening a cancelled batch ignores stale parsing information on its artifacts", async ({ page }) => {
  const id = "00000000-0000-7000-8000-000000000835";
  const batch = uploadBatchFixture(id, { status: "cancelled", cancelled_count: 2, total_count: 2 });
  const items = ["pending", "processing"].map(ingestion_status =>
    uploadBatchItemFixture(crypto.randomUUID(), ingestion_status + ".log", { status: "cancelled", ingestion_status }));
  await page.route("**/api/upload-batches**", async route => {
    const { pathname } = new URL(route.request().url());
    if (pathname.endsWith("/items")) return route.fulfill({ json: { items, total: 2 } });
    if (pathname.endsWith(id)) return route.fulfill({ json: batch });
    return route.fulfill({ json: { items: [batch], total: 1 } });
  });
  await page.goto(`/uploads?batch=${id}`);
  await expect(page.locator(".upload-task-row")).toHaveCount(2);
  await page.reload();
  await expect(page.locator(".upload-task-row").filter({ hasText: "已取消" })).toHaveCount(2);
  await expect(page.locator(".upload-task-row.is-parsing")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "开始上传" })).toBeDisabled();
  await expect(page.getByRole("button", { name: "取消批次" })).toHaveCount(0);
});

test("upload queue refreshes the terminal parse state after staging", async ({ page }) => {
  const batchId = "00000000-0000-7000-8000-000000000820";
  let clientFileId = "";
  let parseComplete = false;

  await page.route("**/api/auth/me", async (route) => {
    await route.fulfill({
      contentType: "application/json",
      body: JSON.stringify({
        id: "00000000-0000-7000-8000-000000000822",
        display_name: "Upload Tester",
        primary_email: "upload-tester@example.test",
        is_service_account: false,
        identity: { issuer: "https://issuer.example.test", subject: "upload-tester" },
        projects: [{
          project_id: "00000000-0000-7000-8000-000000000201",
          project_slug: "upload-project",
          project_name: "Upload Project",
          organization_id: "00000000-0000-7000-8000-000000000202",
          organization_slug: "upload-organization",
          organization_name: "Upload Organization",
          organization_role: "member",
          project_role: "member",
          permissions: ["artifact:upload"],
        }],
      }),
    });
  });

  await page.route("**/api/upload-batches**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.pathname === "/api/upload-batches" && request.method() === "GET") {
      await route.fulfill({
        contentType: "application/json",
        body: JSON.stringify({ items: [], total: 0, limit: 8, offset: 0 }),
      });
      return;
    }
    if (url.pathname === "/api/upload-batches" && request.method() === "POST") {
      const body = request.postDataJSON() as { files: Array<{ client_file_id: string }> };
      clientFileId = body.files[0].client_file_id;
      await route.fulfill({
        status: 201,
        contentType: "application/json",
        body: JSON.stringify(uploadBatchFixture(batchId, {
          total_count: 1,
          total_bytes: 4,
          artifact_kind: "calculation_output",
        })),
      });
      return;
    }
    if (url.pathname === `/api/upload-batches/${batchId}` && request.method() === "GET") {
      await route.fulfill({
        contentType: "application/json",
        body: JSON.stringify(uploadBatchFixture(batchId, {
          status: parseComplete ? "completed" : "active",
          total_count: 1,
          total_bytes: 4,
          succeeded_count: parseComplete ? 1 : 0,
          staged_count: parseComplete ? 0 : 1,
          processing_count: 0,
        })),
      });
      return;
    }
    if (url.pathname === `/api/upload-batches/${batchId}/items` && request.method() === "GET") {
      await route.fulfill({
        contentType: "application/json",
        body: JSON.stringify({
          items: [uploadBatchItemFixture(clientFileId, "race-parse.log", {
            size_bytes: 4,
            status: parseComplete ? "succeeded" : "staged",
            artifact_file_id: parseComplete
              ? "00000000-0000-7000-8000-000000000821"
              : null,
            ingestion_status: parseComplete ? "succeeded" : "pending",
          })],
          total: 1,
          limit: 100,
          offset: 0,
        }),
      });
      return;
    }
    if (url.pathname === `/api/upload-batches/${batchId}/files` && request.method() === "POST") {
      await route.fulfill({
        contentType: "application/json",
        body: JSON.stringify([uploadBatchItemFixture(clientFileId, "race-parse.log", {
          size_bytes: 4,
          status: "staged",
          artifact_file_id: "00000000-0000-7000-8000-000000000821",
          ingestion_status: "pending",
        })]),
      });
      return;
    }
    await route.fallback();
  });

  await page.goto("/uploads");
  await page.locator('.upload-source-actions input[type="file"]').first().setInputFiles({
    name: "race-parse.log",
    mimeType: "text/plain",
    buffer: Buffer.from("data"),
  });
  await page.getByRole("button", { name: "开始上传" }).click();
  const row = page.locator(".upload-task-row").filter({ hasText: "race-parse.log" });
  await expect(row).toContainText("已上传，等待解析");

  // The worker finishes between two polls. The next poll must still fetch the
  // item row even though the batch counters are already terminal.
  parseComplete = true;
  await expect(row).toContainText("解析完成", { timeout: 5_000 });
});

test("ten-thousand-file queue keeps the rendered list paginated", async ({ page }) => {
  await page.goto("/uploads");
  await page.locator('.upload-source-actions input[type="file"]').first().evaluate((element) => {
    const transfer = new DataTransfer();
    for (let index = 0; index < 10_000; index += 1) {
      transfer.items.add(new File(["x"], `queue-${String(index).padStart(5, "0")}.log`, { type: "text/plain" }));
    }
    const input = element as HTMLInputElement;
    input.files = transfer.files;
    input.dispatchEvent(new Event("change", { bubbles: true }));
  });

  await expect(page.locator(".upload-source header")).toContainText("10,000 个");
  await expect(page.locator(".upload-list-controls")).toContainText("10,000 项");
  await expect(page.locator(".upload-task-row")).toHaveCount(100);
  await page.getByRole("button", { name: "下一页" }).click();
  await expect(page.locator(".upload-task-row").first()).toContainText("queue-00100.log");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test("upload queue isolates failures, retries them, and can cancel an active request", async ({ page }) => {
  let batchSequence = 0;
  let currentBatchId = "";
  let retryableAttempts = 0;
  let cancelledUploadStartedResolve!: () => void;
  const cancelledUploadStarted = new Promise<void>((resolve) => {
    cancelledUploadStartedResolve = resolve;
  });
  let releaseCancelledUpload!: () => void;
  const heldUpload = new Promise<void>(resolve => { releaseCancelledUpload = resolve; });
  const manifests = new Map<string, Map<string, { name: string; size: number }>>();
  const statuses = new Map<string, "queued" | "succeeded" | "failed" | "cancelled">();

  await page.route("**/api/upload-batches**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.pathname === "/api/upload-batches" && request.method() === "GET") {
      await route.fulfill({ contentType: "application/json", body: JSON.stringify({ items: [], total: 0, limit: 8, offset: 0 }) });
      return;
    }
    if (url.pathname === "/api/upload-batches" && request.method() === "POST") {
      batchSequence += 1;
      currentBatchId = `00000000-0000-7000-8000-${String(810 + batchSequence).padStart(12, "0")}`;
      const body = request.postDataJSON() as { files: Array<{ client_file_id: string; original_filename: string; size_bytes: number }> };
      const manifest = new Map(body.files.map((file) => [file.client_file_id, { name: file.original_filename, size: file.size_bytes }]));
      manifests.set(currentBatchId, manifest);
      for (const clientFileId of manifest.keys()) statuses.set(clientFileId, "queued");
      await route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify(uploadBatchFixture(currentBatchId, { total_count: manifest.size, total_bytes: [...manifest.values()].reduce((sum, file) => sum + file.size, 0), artifact_kind: "calculation_output", shared_metadata: {} })) });
      return;
    }
    const batchMatch = url.pathname.match(/^\/api\/upload-batches\/([^/]+)$/);
    if (batchMatch && request.method() === "GET") {
      const manifest = manifests.get(batchMatch[1]) ?? new Map();
      const values = [...manifest.keys()].map((id) => statuses.get(id));
      const succeeded = values.filter((value) => value === "succeeded").length;
      const failed = values.filter((value) => value === "failed").length;
      const cancelled = values.filter((value) => value === "cancelled").length;
      await route.fulfill({ contentType: "application/json", body: JSON.stringify(uploadBatchFixture(batchMatch[1], { total_count: manifest.size, total_bytes: [...manifest.values()].reduce((sum, file) => sum + file.size, 0), succeeded_count: succeeded, failed_count: failed, cancelled_count: cancelled, status: succeeded + failed + cancelled === manifest.size ? "completed" : "active" })) });
      return;
    }
    if (batchMatch && request.method() === "DELETE") {
      const manifest = manifests.get(batchMatch[1]) ?? new Map();
      for (const clientFileId of manifest.keys()) {
        if (statuses.get(clientFileId) === "queued") statuses.set(clientFileId, "cancelled");
      }
      await route.fulfill({ contentType: "application/json", body: JSON.stringify(uploadBatchFixture(batchMatch[1], { status: "cancelled", total_count: manifest.size, cancelled_count: manifest.size })) });
      return;
    }
    const retryMatch = url.pathname.match(/\/items\/([^/]+)\/retry$/);
    if (retryMatch && request.method() === "POST") {
      const clientFileId = retryMatch[1];
      const file = manifests.get(currentBatchId)?.get(clientFileId);
      statuses.set(clientFileId, "queued");
      await route.fulfill({ contentType: "application/json", body: JSON.stringify(uploadBatchItemFixture(clientFileId, file?.name ?? "retry.log", { size_bytes: file?.size ?? 0, status: "queued", artifact_file_id: null, attempt_count: 1 })) });
      return;
    }
    if (!url.pathname.endsWith(`/upload-batches/${currentBatchId}/files`) || request.method() !== "POST") {
      await route.fallback();
      return;
    }
    const manifest = manifests.get(currentBatchId) ?? new Map();
    const cancelFile = [...manifest.entries()].find(([, file]) => file.name === "cancel.log");
    if (cancelFile) {
      cancelledUploadStartedResolve();
      await heldUpload;
    }
    const items = [...manifest.entries()].map(([clientFileId, file]) => {
      if (file.name === "retry.log" && retryableAttempts++ === 0) {
        statuses.set(clientFileId, "failed");
        return uploadBatchItemFixture(clientFileId, file.name, {
          size_bytes: file.size,
          status: "failed",
          artifact_file_id: null,
          error_code: "ingestion_failed",
          error_message: "controlled upload failure",
        });
      }
      statuses.set(clientFileId, "succeeded");
      return uploadBatchItemFixture(clientFileId, file.name, { size_bytes: file.size });
    });
    await route.fulfill({ contentType: "application/json", body: JSON.stringify(items) });
  });

  await page.goto("/uploads");
  const input = page.locator('.upload-source-actions input[type="file"]').first();
  await input.setInputFiles([
    { name: "success.log", mimeType: "text/plain", buffer: Buffer.from("success") },
    { name: "retry.log", mimeType: "text/plain", buffer: Buffer.from("retry") },
  ]);
  await page.getByRole("button", { name: "开始上传" }).click();

  const retryRow = page.locator(".upload-task-row").filter({ hasText: "retry.log" });
  await expect(retryRow).toContainText("失败");
  await retryRow.getByRole("button", { name: "重试文件" }).click();
  await expect(retryRow).toHaveCount(0);
  expect(retryableAttempts).toBe(2);

  await expect(page.getByRole("heading", { name: "批量文件上传" })).toBeVisible();
  await expect(page.getByRole("button", { name: "新建批次" })).toHaveCount(0);
  await expect(page.locator(".upload-source header")).toContainText("0 个");
  await input.setInputFiles({ name: "cancel.log", mimeType: "text/plain", buffer: Buffer.from("cancel") });
  await page.getByRole("button", { name: "开始上传" }).click();
  await cancelledUploadStarted;
  await page.getByRole("button", { name: "取消批次" }).click();
  await expect(page.locator(".upload-task-row").filter({ hasText: "cancel.log" })).toContainText("取消");
  releaseCancelledUpload();
});

test("retrying a failed batch reuses files recovered by the server", async ({ page }) => {
  const id = "00000000-0000-7000-8000-000000000834";
  let clientFileId = "";
  let uploads = 0;
  let recovered = false;
  const batch = () => uploadBatchFixture(id, {
    total_count: 1, total_bytes: 4, failed_count: recovered ? 0 : uploads,
    staged_count: recovered ? 1 : 0, status: uploads && !recovered ? "completed" : "active",
  });
  const item = () => uploadBatchItemFixture(clientFileId, "recover.log", {
    size_bytes: 4, status: recovered ? "staged" : "failed",
    ingestion_status: recovered ? "pending" : "failed",
  });
  await page.route("**/api/upload-batches**", async route => {
    const request = route.request();
    const { pathname } = new URL(request.url());
    if (pathname === "/api/upload-batches") {
      if (request.method() === "GET") return route.fulfill({ json: { items: [], total: 0 } });
      clientFileId = request.postDataJSON().files[0].client_file_id;
      return route.fulfill({ status: 201, json: batch() });
    }
    if (pathname.endsWith("/files")) {
      uploads++;
      return route.fulfill({ json: [item()] });
    }
    if (pathname.endsWith("/retry-failed")) recovered = true;
    if (pathname.endsWith("/items")) return route.fulfill({ json: { items: [item()], total: 1 } });
    return route.fulfill({ json: batch() });
  });

  await page.goto("/uploads");
  await page.locator('.upload-source-actions input[type="file"]').first().setInputFiles({
    name: "recover.log", mimeType: "text/plain", buffer: Buffer.from("data"),
  });
  await page.getByRole("button", { name: "开始上传" }).click();
  await page.getByRole("button", { name: "重试失败项" }).click();
  await expect(page.locator(".upload-task-row")).toContainText("已上传，等待解析");
  expect(uploads).toBe(1);
});

test("a rejected cancellation keeps the same upload available to resume", async ({ page }) => {
  const batchId = "00000000-0000-7000-8000-000000000833";
  const batch = uploadBatchFixture(batchId, { total_count: 1, total_bytes: 4 });
  let clientFileId = "";
  let manifests = 0;
  let attempts = 0;
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/api/upload-batches**", async route => {
    const request = route.request();
    const { pathname } = new URL(request.url());
    if (pathname === "/api/upload-batches") {
      if (request.method() === "GET") return route.fulfill({ json: { items: [], total: 0 } });
      manifests++;
      clientFileId = request.postDataJSON().files[0].client_file_id;
      return route.fulfill({ status: 201, json: batch });
    }
    if (request.method() === "DELETE") {
      return route.fulfill({ status: 409, json: { detail: "cancellation refused" } });
    }
    const item = uploadBatchItemFixture(clientFileId, "resume.log", {
      status: attempts > 1 ? "succeeded" : "queued",
      size_bytes: 4,
      artifact_file_id: null,
    });
    if (pathname.endsWith("/files")) {
      attempts++;
      if (attempts === 1) await held;
      return route.fulfill({ json: [{ ...item, status: "succeeded" }] });
    }
    if (pathname.endsWith("/items")) return route.fulfill({ json: { items: [item], total: 1 } });
    return route.fulfill({ json: attempts > 1 ? { ...batch, status: "completed", succeeded_count: 1 } : batch });
  });

  await page.goto("/uploads");
  await page.locator('.upload-source-actions input[type="file"]').first().setInputFiles({
    name: "resume.log", mimeType: "text/plain", buffer: Buffer.from("data"),
  });
  const start = page.getByRole("button", { name: "开始上传" });
  await start.click();
  await expect.poll(() => attempts).toBe(1);
  await page.getByRole("button", { name: "取消批次" }).click();
  await expect(page.getByRole("alert")).toContainText("cancellation refused");
  release();
  await expect(start).toBeEnabled();
  await expect(page.locator(".upload-task-row")).not.toContainText("已取消");
  await start.click();
  await expect.poll(() => attempts).toBe(2);
  await expect(page.getByRole("alert")).toHaveCount(0);
  expect(manifests).toBe(1);
});
