import { test, expect } from "@playwright/test";

test("data by tab, pages past 100 and links dependencies from older pages", async ({
  page,
}) => {
  const headers = { "x-factory-request": "1" };
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const { project, old_run, old_task } = await (
    await page.request.post("/__test__/paged-project", { headers })
  ).json();
  const calls: string[] = [];
  page.on("request", (request) => {
    const path = new URL(request.url()).pathname;
    if (path.startsWith("/api/projects/" + project + "/"))
      calls.push(path.split(project + "/")[1]);
  });
  // A late run cursor must not push the view switch away from a pending click.
  let release!: () => void;
  const holdRuns = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route(
    "**/api/projects/" + project + "/runs/page",
    async (route) => {
      await holdRuns;
      await route.continue();
    },
    { times: 1 },
  );
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto("/");
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(project);
  const list = page.getByRole("button", { name: "Danh sách", exact: true });
  const moreRuns = page.getByRole("button", { name: "Tải thêm run" });
  let top: number;
  try {
    await expect(
      page.locator(".task-board").getByText("Task number 111", { exact: true }),
    ).toBeVisible();
    await expect(moreRuns).toHaveCount(0);
    top = await list.evaluate((button) => button.getBoundingClientRect().top);
  } finally {
    release();
  }
  await expect(moreRuns).toBeVisible();
  expect(
    await list.evaluate((button) => button.getBoundingClientRect().top),
  ).toBe(top);
  const runs = page
    .getByRole("region", { name: "Project Run" })
    .getByRole("combobox");
  await expect(runs).toHaveAttribute("title", "Tất cả · giao trực tiếp");
  await list.click();
  const latest = page.getByRole("row").filter({ hasText: "Task number 111" });
  await expect(latest).toContainText("đã đạt");
  await expect(
    latest.getByRole("button", { name: "Kiểm tra baseline" }),
  ).toBeEnabled();
  await expect(page.getByRole("button", { name: "Trang tiếp" })).toBeEnabled();
  await page.getByRole("button", { name: "Trang tiếp" }).click();
  await expect(
    page.getByRole("row").filter({ hasText: "Task number 61" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Trang tiếp" }).click();
  await expect(
    page.getByRole("row").filter({ hasText: "Task number 0" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Trang trước" }).click();
  await expect(
    page.getByRole("row").filter({ hasText: "Task number 61" }),
  ).toBeVisible();
  await page.getByLabel("Lọc trạng thái task").selectOption("done");
  await expect(
    page.getByRole("row").filter({ hasText: "Task number 0" }),
  ).toBeVisible();
  await expect(page.locator("tbody tr")).toHaveCount(1);
  await page.getByLabel("Lọc trạng thái task").selectOption("all");
  await page.getByRole("button", { name: "Tạo công việc" }).click();
  const modal = page.getByRole("dialog");
  await modal.getByLabel("Tìm công việc phụ thuộc").fill("Task number 0");
  await expect(modal.locator('option[value="' + old_task + '"]')).toHaveCount(
    1,
  );
  await modal.getByRole("button", { name: "Đóng" }).click();
  expect(
    calls.some((c) =>
      [
        "git",
        "source",
        "usage",
        "conflicts",
        "events/page",
        "attempts",
      ].includes(c),
    ),
  ).toBeFalsy();
  await page.getByRole("link", { name: /Tiến độ/ }).click();
  await expect(page.locator(".timeline")).toContainText("activity / 111");
  await page.getByRole("button", { name: "Trang tiếp" }).click();
  await expect(page.locator(".timeline")).toContainText("activity / 61");
  await moreRuns.click();
  await expect(
    page.locator("option").filter({ hasText: "Run number 61" }),
  ).toHaveCount(1);
  await moreRuns.click();
  await runs.selectOption(old_run);
  await page.reload();
  await expect(runs).toHaveValue(old_run);
  await expect(
    page.getByRole("heading", { name: "Tiến độ", exact: true }),
  ).toBeVisible();
});

test("task search spans the project and combines with status from the keyboard", async ({
  page,
  browserName,
}) => {
  const headers = { "x-factory-request": "1" };
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const seed = async () => {
    const response = await page.request.post("/__test__/paged-project", {
      headers,
    });
    expect(response.ok()).toBeTruthy();
    return response.json();
  };
  const { project, old_task } = await seed();
  const other = await seed();
  await page.goto("/?task-search#/tasks");
  const projects = page.getByRole("combobox", { name: "Chọn dự án" });
  await projects.selectOption(project);
  await page.getByRole("button", { name: "Danh sách", exact: true }).click();
  const search = page.getByRole("searchbox", { name: /Tìm công việc/ });
  const rows = page
    .getByRole("region", { name: "Bảng công việc" })
    .locator("tbody tr");
  const oldest = rows.filter({ hasText: "Task number 0" });
  const status = page.getByLabel("Lọc trạng thái task");
  await expect(rows).toHaveCount(50);
  await expect(oldest).toHaveCount(0);
  await page.getByRole("button", { name: "Trang tiếp" }).click();
  await expect(rows.first()).toContainText("Task number 61");

  await search.fill("  NUMBER 0  ");
  await search.press("Enter");
  await expect(oldest).toContainText(old_task.slice(0, 8));
  await expect(oldest).toContainText("Test out-of-page dependencies");
  await expect(rows).toHaveCount(1);
  await expect(page.getByRole("button", { name: "Trang trước" })).toHaveCount(
    0,
  );
  await expect(search).toBeFocused();

  await status.selectOption("done");
  await expect(oldest).toContainText("Đã nghiệm thu");

  const shortCode = old_task.slice(0, 8);
  const codeResults = page.waitForResponse((response) => {
    const url = new URL(response.url());
    return (
      url.pathname === `/api/projects/${project}/tasks/page` &&
      url.searchParams.get("search") === shortCode &&
      url.searchParams.get("status") === "done" &&
      response.ok()
    );
  });
  await search.fill("#" + shortCode);
  await search.press("Enter");
  await codeResults;
  await expect(oldest).toContainText(shortCode);
  await status.selectOption("backlog");
  await expect(
    page
      .getByRole("status")
      .filter({ hasText: "Không tìm thấy công việc phù hợp" }),
  ).toBeVisible();
  const tab =
    browserName === "webkit" && process.platform === "darwin"
      ? "Alt+Tab"
      : "Tab";
  await search.press(tab);
  await page.keyboard.press(tab);
  const clear = page.getByRole("button", { name: "Xóa tìm kiếm" });
  await expect(clear).toBeFocused();
  await page.keyboard.press("Space");
  await expect(search).toHaveValue("");
  await expect(search).toBeFocused();
  await expect(status).toHaveValue("backlog");
  await expect(rows).toHaveCount(50);
  await expect(oldest).toHaveCount(0);

  await projects.selectOption(other.project);
  await expect(status).toHaveValue("all");
  await search.fill(old_task.slice(0, 8));
  await search.press("Enter");
  await expect(
    page.getByText("Không tìm thấy công việc phù hợp"),
  ).toBeVisible();
  await page.setViewportSize({ width: 320, height: 800 });
  await clear.scrollIntoViewIfNeeded();
  await expect(clear).toBeInViewport();
  await expect
    .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
    .toBeLessThanOrEqual(320);
});
