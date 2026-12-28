import { test, expect, type Page } from "@playwright/test";

async function setup(page: Page) {
  const headers = { "x-factory-request": "1" };
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const { project } = await (
    await page.request.post("/__test__/paged-project", { headers })
  ).json();
  await page.goto("/");
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(project);
  await page.getByRole("button", { name: "Danh sách", exact: true }).click();
  await expect(
    page.getByRole("row").filter({ hasText: "Task number 111" }),
  ).toBeVisible();
  return "/api/projects/" + project;
}

test("a slow page survives an intervening refresh and does not launch parallel copies", async ({
  page,
}) => {
  const root = await setup(page);
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  let hits = 0;
  let summaryCalls = 0;
  let released = false;
  await page.route("**" + root + "/progress/page?*", async (route) => {
    // A queued refresh can outlive the test if we fetch another response here.
    if (released) return route.continue();
    hits++;
    const response = await route.fetch();
    await gate;
    await route.fulfill({ response });
  });
  page.on("response", (response) => {
    if (new URL(response.url()).pathname === root + "/progress") summaryCalls++;
  });
  try {
    await page.getByRole("link", { name: /Tiến độ/ }).click();
    await expect.poll(() => hits).toBeGreaterThan(0);
    await page.getByRole("button", { name: "Làm mới dữ liệu" }).click();
    await expect.poll(() => summaryCalls).toBeGreaterThan(1);
    await expect(page.locator(".timeline")).toContainText("activity / 111");
    // Wait through a complete poll while the first real page is still held.
    await expect.poll(() => summaryCalls, { timeout: 7500 }).toBeGreaterThan(2);
    expect(hits).toEqual(1);
  } finally {
    released = true;
    release();
  }
  await expect(
    page.getByRole("region", { name: "Tiến độ công việc" }),
  ).toContainText("Task number 111");
});

test("offline tab recovers with the same project, expired page can restart", async ({
  page,
}) => {
  const root = await setup(page);
  await page.route("**" + root + "/conflicts/summary", (route) =>
    route.fulfill({ status: 503, json: { detail: "Dịch vụ tạm ngừng" } }),
  );
  await page.getByRole("link", { name: /Conflicts/ }).click();
  await expect(
    page.getByText("Dữ liệu tạm thời không khả dụng."),
  ).toBeVisible();
  await expect(page.getByRole("alert")).toContainText("Dịch vụ tạm ngừng");
  await expect(page.locator(".metric")).toHaveCount(0);
  await page.screenshot({
    path: "test-results/factory-unavailable.png",
    fullPage: true,
  });
  await page.unroute("**" + root + "/conflicts/summary");
  await page.getByRole("button", { name: "Làm mới dữ liệu" }).click();
  await expect(
    page.getByRole("heading", { name: "Hàng đợi Git" }),
  ).toBeVisible();
  await expect(page.getByRole("alert")).toHaveCount(0);
  await page.screenshot({
    path: "test-results/factory-connected.png",
    fullPage: true,
  });
  await page.getByRole("link", { name: /Giao việc/ }).click();
  await page.route("**" + root + "/tasks/page?*", (route) => {
    if (new URL(route.request().url()).searchParams.has("cursor")) {
      return route.fulfill({
        status: 422,
        json: { detail: "Invalid history page cursor" },
      });
    }
    return route.continue();
  });
  await page.getByRole("button", { name: /Trang tiếp/ }).click();
  await expect(page.getByRole("alert")).toContainText(
    "Invalid history page cursor",
  );
  await page
    .getByRole("button", { name: "Đọc lại từ đầu" })
    .click({ timeout: 3000 });
  await expect(
    page.getByRole("row").filter({ hasText: "Task number 111" }),
  ).toBeVisible();
  await expect(page.getByRole("alert")).toHaveCount(0);
  await expect(page.getByRole("combobox", { name: "Chọn dự án" })).toHaveValue(
    root.split("/").at(-1)!,
  );
});

test("rejected run cursor is replaced without losing an older selection", async ({
  page,
}) => {
  const root = await setup(page);
  const load = page.getByRole("button", { name: "Tải thêm run" });
  const runs = page.getByRole("combobox", { name: "Project Run", exact: true });
  await load.click();
  await runs.selectOption({ label: "Run number 61" });
  const selected = await runs.inputValue();
  let expired = true;
  await page.route("**" + root + "/runs/page?*", (route) => {
    if (expired) {
      expired = false;
      return route.fulfill({
        status: 422,
        json: { detail: "Invalid history page cursor" },
      });
    }
    return route.continue();
  });
  await load.click();
  await expect(
    page.getByRole("option", { name: "Run number 60", exact: true }),
  ).toHaveCount(0, { timeout: 3500 });
  await expect(runs).toHaveValue(selected);
  await load.click();
  await expect(
    page.getByRole("option", { name: "Run number 60", exact: true }),
  ).toHaveCount(1);
  await expect(
    page.getByRole("option", { name: "Run number 61", exact: true }),
  ).toHaveCount(1);
  await expect(runs).toHaveValue(selected);
});

test("restored system offers history without dispatch and control actions", async ({
  page,
}) => {
  const root = await setup(page);
  // Server-side enforcement is covered separately by test_maintenance.py.
  await page.route("**/api/system", async (route) => {
    const response = await route.fetch();
    await route.fulfill({
      response,
      json: {
        ...(await response.json()),
        restore_id: "2".repeat(32),
        paused: true,
        runner_online: false,
      },
    });
  });
  await page.reload();
  await expect(
    page.getByText("Đã khôi phục dữ liệu, đang chờ đối soát."),
  ).toBeVisible();
  await expect(
    page.getByRole("row").filter({ hasText: "Task number 111" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", {
      name: /Tạo công việc|Kiểm tra baseline|Tiếp tục cấp việc|Cấu hình|Tạo run/,
    }),
  ).toHaveCount(0);
  await page.getByRole("link", { name: /Tiến độ/ }).click();
  await expect(
    page.getByRole("region", { name: "Tiến độ công việc" }),
  ).toContainText("Task number 111");
  await expect(page.getByRole("combobox", { name: "Chọn dự án" })).toHaveValue(
    root.split("/").at(-1)!,
  );
});
