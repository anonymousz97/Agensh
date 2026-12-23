import { expect, test } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

test("task pipeline stays in scope, links delivery and flags stale checks", async ({
  page,
}) => {
  const headers = { "x-factory-request": "1" };
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const { project, old_run } = await (
    await page.request.post("/__test__/paged-project", { headers })
  ).json();
  await page.goto("/#/progress");
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(project);
  const pipeline = page.getByRole("region", { name: "Tiến độ công việc" });
  await expect(page.locator(".metric").first()).toContainText("1 / 112");
  await expect(page.getByText(/Dữ liệu chưa đầy đủ/)).toBeVisible();
  await expect(pipeline).toContainText("Đợi Task number 109");
  await expect(pipeline).toContainText("1 check lệch SHA");
  await pipeline.getByRole("button", { name: "Nhóm sau" }).click();
  await expect(pipeline).toContainText("Task number 86");
  await page.getByLabel("Lọc tiến độ").selectOption("done");
  await expect(pipeline.locator("tbody tr")).toHaveCount(1);
  const accepted = pipeline.locator("tbody tr");
  await expect(accepted).toContainText("Duyệt bởi operator");
  const gaps = await accepted.evaluate((row) => {
    const boxes = (column: number) =>
      Array.from(row.children[column].children, (el) =>
        el.getBoundingClientRect(),
      );
    const [label, title] = boxes(0);
    const delivery = boxes(3);
    return [
      title.top - label.bottom,
      delivery.at(-1)!.top - delivery[0].bottom,
    ];
  });
  expect(Math.min(...gaps)).toBeGreaterThan(0);
  await pipeline.getByRole("button", { name: /Task number 0/ }).click();
  await expect(page.getByRole("dialog")).toContainText("PASS");
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Tải thêm run" }).click();
  await expect(
    page.locator("option").filter({ hasText: "Run number 61" }),
  ).toHaveCount(1);
  await page.getByRole("button", { name: "Tải thêm run" }).click();
  await page
    .getByRole("region", { name: "Project Run" })
    .getByRole("combobox")
    .selectOption(old_run);
  await expect(page.locator(".metric").first()).toContainText("1 / 4");
  await expect(pipeline.locator("tbody tr")).toHaveCount(4);
  await page.setViewportSize({ width: 320, height: 800 });
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toEqual(320);
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
});
