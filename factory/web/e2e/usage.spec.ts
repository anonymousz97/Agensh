import { expect, test } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

test("usage windows show unknown rate, missing records, evaluation split, attribution and priced coverage", async ({
  page,
}) => {
  const headers = { "x-factory-request": "1" };
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const { project, attempt } = await (
    await page.request.post("/__test__/metered-project", { headers })
  ).json();
  await page.goto("/#/usage");
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(project);
  await expect(page.getByText("2,25 USD", { exact: true })).toBeVisible();
  await expect(page.getByText(/25 token đánh giá cuối/)).toBeVisible();
  await expect(page.getByText(/1 bản ghi thiếu usage/)).toBeVisible();
  await expect(page.getByText(/legacy · rotated/)).toBeVisible();
  await expect(
    page.locator(".metric").filter({ hasText: "Burn rate" }),
  ).toContainText("Chưa có số đo");
  await page
    .getByRole("button", { name: "Lọc lượt " + attempt.slice(0, 8) })
    .click();
  await expect(page.getByRole("button", { name: /Bỏ lọc lượt/ })).toBeVisible();
  await expect(page.getByText(/1 bản ghi thiếu usage/)).toHaveCount(0);
  await page
    .getByRole("button", { name: "Xem lượt " + attempt.slice(0, 8) })
    .click();
  await expect(page.getByRole("dialog")).toContainText("generation-1");
  const trace = page.getByRole("region", { name: "Diễn biến phiên" });
  await trace.getByText(/30 sự kiện/).click();
  await expect(trace.locator("details[open] li")).toHaveCount(30);
  await trace.getByText(/1 turn/).click();
  await expect(trace).toContainText("8 lần dùng công cụ");
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  await page.getByRole("button", { name: "Đóng" }).click();
  await page.getByRole("button", { name: /Bỏ lọc lượt/ }).click();
  await expect(page.getByText("2,25 USD", { exact: true })).toBeVisible();
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  await page.getByLabel("Cửa sổ usage").selectOption("5");
  await expect(
    page.getByText("Chưa có số đo token", { exact: true }),
  ).toBeVisible();
  await expect(page.getByText("2,25 USD", { exact: true })).toHaveCount(0);
  await expect(page.getByText(/1 bản ghi thiếu usage/)).toBeVisible();
});
