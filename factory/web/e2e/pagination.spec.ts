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
  await page.goto("/");
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(project);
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
  await page.getByRole("button", { name: "Tải thêm run" }).click();
  await expect(
    page.locator("option").filter({ hasText: "Run number 61" }),
  ).toHaveCount(1);
  await page.getByRole("button", { name: "Tải thêm run" }).click();
  const runs = page
    .getByRole("region", { name: "Project Run" })
    .getByRole("combobox");
  await runs.selectOption(old_run);
  await page.reload();
  await expect(runs).toHaveValue(old_run);
  await expect(
    page.getByRole("heading", { name: "Tiến độ", exact: true }),
  ).toBeVisible();
});
