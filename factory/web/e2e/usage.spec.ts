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
  const analysis = page.getByRole("region", { name: "Hiệu quả sử dụng token" });
  await expect(analysis).toContainText("700.000", { timeout: 3200 });
  await expect(analysis).toContainText("30%");
  await expect(analysis).toContainText("1.100.000");
  await expect(analysis).toContainText("Measured task");
  await expect(analysis).toContainText("Credit Standard");
  await expect(page.locator(".usage-summary")).toContainText(
    "đọc cache 300.000 (1/2)",
  );
  await expect(page.locator(".usage-summary")).toContainText(
    "ghi cache 100.000 (1/2)",
  );
  await expect(page.locator(".usage-summary")).toContainText("reasoning —");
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

test("zero-token reports keep a zero peak and distinguish missing detail", async ({
  page,
}) => {
  const headers = { "x-factory-request": "1" };
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const { project } = await (
    await page.request.post("/__test__/metered-project?zero=true", { headers })
  ).json();
  await page.goto("/#/usage");
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(project);
  await expect(
    page.getByRole("img", { name: /cao nhất 0 token/ }),
  ).toBeVisible();
  await expect(page.getByText("Đỉnh 0 token/phút")).toBeVisible();
  await expect(page.locator(".usage-summary")).toContainText(
    "đọc cache 0 · ghi cache —",
  );
  await expect(page.locator(".usage-summary")).toContainText("reasoning —");
  await expect(
    page.locator(".metric").filter({ hasText: "Burn rate" }),
  ).toContainText("0/phút");
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
});

test("recent spend forecasts the selected budget and opens the flagged session", async ({
  page,
}) => {
  const headers = { "x-factory-request": "1" };
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const { project } = await (
    await page.request.post("/__test__/metered-project?recent=true", {
      headers,
    })
  ).json();
  await page.goto("/#/usage");
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(project);
  const panel = page.getByRole("region", { name: "Hiệu quả sử dụng token" });
  await expect(panel.getByRole("status")).toContainText("khoảng 1 phút");
  await expect(panel).toContainText("14,7");
  await expect(panel).toContainText("3 lệnh liên tiếp cho cùng kết quả");
  await panel.getByRole("button", { name: /Mở lượt/ }).click();
  const trace = page.getByRole("region", { name: "Diễn biến phiên" });
  await trace.getByText(/1 sự kiện · tối đa/).click();
  await expect(trace).toContainText("3 lệnh liên tiếp cho cùng kết quả", {
    timeout: 3000,
  });
  await page.getByRole("button", { name: "Đóng" }).click();
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
});
