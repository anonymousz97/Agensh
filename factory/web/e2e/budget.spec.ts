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
