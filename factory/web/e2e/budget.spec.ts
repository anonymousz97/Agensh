import { expect, test } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

test("project reservation, stale edits and a distinct grant on a spent run", async ({
  page,
}) => {
  const headers = { "x-factory-request": "1" };
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const { project, run } = await (
    await page.request.post("/__test__/metered-project", { headers })
  ).json();
  await page.goto("/#/usage");
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(project);
  const open = page.getByRole("button", { name: "Hạn mức dự án" });
  await open.click();
  const behavior = page.getByLabel("Khi hết ngân sách");
  await expect(behavior.locator("option:checked")).toHaveText(
    "Tạm dừng cấp việc",
  );
  await expect(page.getByRole("dialog")).toContainText("vẫn có thể dùng token");
  await page.getByLabel("Hạn mức token dự án").fill("3000000");
  await page.getByLabel("Giữ chỗ mỗi lượt").fill("200000");
  await page.getByLabel("Số slot tối đa").fill("1");
  await page.getByLabel("Lý do thay đổi").fill("Dành slot cho dự án thứ hai");
  await page.getByRole("button", { name: "Lưu hạn mức" }).click();
  await expect(page.getByRole("dialog")).not.toBeVisible();
  const report = page.getByRole("region", { name: "Ngân sách và giữ chỗ" });
  await expect(report).toContainText("200.000 token/lượt");
  await expect(report).toContainText("1.900.000");
  await page.getByRole("button", { name: /Tạo run/ }).click();
  await expect(behavior.locator("option:checked")).toHaveText(
    "Tạm dừng cấp việc",
  );
  await expect(page.getByRole("dialog")).toContainText("hết thời gian chờ");
  await expect(page.getByRole("dialog")).toContainText("vẫn có thể dùng token");
  await behavior.selectOption("stop");
  await expect(behavior.locator("option:checked")).toHaveText(
    "Yêu cầu dừng ngay",
  );
  await page.getByRole("button", { name: "Đóng" }).click();
  await open.click();
  const write = await page.request.put("/api/projects/" + project + "/budget", {
    headers,
    data: {
      version: 1,
      reason: "Thay đổi quota trong phiên khác",
      reservation_tokens: 200000,
      token_limit: 3100000,
      max_workers: 1,
    },
  });
  expect(write.ok()).toBeTruthy();
  await page.getByLabel("Lý do thay đổi").fill("Chỉnh theo số liệu cũ");
  await page.getByRole("button", { name: "Lưu hạn mức" }).click();
  await expect(page.getByRole("dialog").getByRole("alert")).toContainText(
    "updated",
  );
  await page.getByRole("button", { name: "Đóng" }).click();
  await page
    .getByRole("combobox", { name: "Project Run", exact: true })
    .selectOption(run);
  await expect(report).toContainText("Đã hết ngân sách");
  await page.getByRole("button", { name: "Tăng ngân sách run" }).click();
  await page.getByLabel("Hạn mức mới").fill("2000000");
  await page.getByLabel("Lý do thay đổi").fill("Duyệt thêm token cho lượt sau");
  await page.getByRole("button", { name: "Duyệt hạn mức" }).click();
  await expect(page.getByRole("dialog")).not.toBeVisible();
  await expect(page.getByRole("button", { name: "Resume run" })).toBeEnabled();
  await expect(report).toContainText("900.000", { timeout: 8000 });
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
});

test("removing a paused run's cap preserves usage and requires a separate resume", async ({
  page,
}) => {
  const headers = { "x-factory-request": "1" };
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const { project, run } = await (
    await page.request.post("/__test__/metered-project", { headers })
  ).json();
  await page.goto("/#/usage");
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(project);
  await page.getByRole("combobox", { name: "Project Run" }).selectOption(run);
  await expect(page.getByText(/Đã chạm hạn mức token của run/)).toBeVisible();
  const grant = page.getByRole("button", { name: "Tăng ngân sách run" });
  await grant.click();
  const dialog = page.getByRole("dialog");
  const remove = dialog.getByRole("checkbox", {
    name: "Bỏ hạn mức token của run",
  });
  await expect(remove).not.toBeChecked();
  await dialog.getByLabel("Hạn mức mới").fill("2000000");
  await remove.check();
  await expect(dialog.getByLabel("Hạn mức mới")).toBeDisabled();
  await remove.uncheck();
  await expect(dialog.getByLabel("Hạn mức mới")).toHaveValue("2000000");
  await remove.check();
  await expect(dialog).toContainText("dự án");
  await page.setViewportSize({ width: 320, height: 680 });
  await page.emulateMedia({ colorScheme: "dark" });
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  const save = dialog.getByRole("button", { name: "Xác nhận bỏ hạn mức" });
  await save.click();
  await expect(dialog.getByLabel("Lý do thay đổi")).toBeFocused();
  await dialog
    .getByLabel("Lý do thay đổi")
    .fill("Cho phép chạy tiếp tác vụ đã duyệt");
  await save.click();
  await expect(dialog).not.toBeVisible();
  await expect(grant).toHaveCount(0);
  await expect(page.getByText(/Đã bỏ hạn mức token của run/)).toBeVisible();
  await expect(page.getByRole("button", { name: "Resume run" })).toBeEnabled();
  await expect(page.locator(".run-facts")).toContainText("1.1M / ∞");
  await page.reload();
  await expect(page.locator(".run-facts")).toContainText("1.1M / ∞");
  const row = page
    .getByRole("row")
    .filter({ has: page.getByText("Run", { exact: true }) });
  await expect(row).toContainText("Không giới hạn");
  await expect(row).toContainText("1.100.000");
  await expect(page.getByRole("button", { name: "Resume run" })).toBeVisible();
});
