import { expect, test } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

test("task scope, mirror and policy differences are visible before dispatch", async ({
  page,
}) => {
  const headers = { "x-factory-request": "1" };
  const send = async (url: string, data: unknown, method = "POST") => {
    const response = await page.request.fetch("/api" + url, {
      headers,
      data,
      method,
    });
    expect(response.ok()).toBeTruthy();
    return response.json();
  };
  await send("/login", {
    username: "operator",
    password: "browser-tests-only-123",
  });
  const { repository_root } = await (
    await page.request.get("/api/system")
  ).json();
  const project = await send("/projects", {
    name: "Readiness",
    repository: repository_root + "/fixture",
    checks: [["npm", "--prefix", "services/dashboard", "test"]],
  });
  const url = "/projects/" + project.id;
  const run = await send(url + "/runs", {
    name: "Checked UI",
    runtime: "codex",
    workflow: "parallel",
  });
  await send(
    url + "/checks",
    { checks: [["python3", "-m", "compileall", "-q", "libs/contracts/src"]] },
    "PUT",
  );
  await send(url + "/tasks", {
    title: "Refresh services/dashboard/src/page.tsx",
    criteria: "Verify the checkout",
  });
  await page.goto("/#/tasks");
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(project.id);
  const panel = page.getByRole("group", { name: "Kiểm tra trước khi giao" });
  await expect(panel).toContainText("chỉ kiểm tra cú pháp");
  const row = page.getByRole("row").filter({ hasText: "Refresh services" });
  await expect(row).toContainText("ngoài phạm vi");
  await panel.locator("summary").click();
  await expect(panel).toContainText("Checked UI");
  await expect(panel).toContainText("Mirror và nguồn");
  await expect(panel).toContainText("cùng commit");
  await page.setViewportSize({ width: 390, height: 840 });
  expect(
    await panel.evaluate((el) => el.scrollWidth <= el.clientWidth + 1),
  ).toBeTruthy();
  const report = await new AxeBuilder({ page }).include(".readiness").analyze();
  expect(report.violations.map((v) => v.id)).toEqual([]);
  await page.getByRole("button", { name: "Cấu hình", exact: true }).click();
  const dialog = page.getByRole("dialog");
  const original = await dialog.getByLabel(/Acceptance commands/).inputValue();
  await dialog
    .getByLabel(/Acceptance commands/)
    .fill(JSON.stringify([["git", "diff", "--exit-code", "aed7cf9", "HEAD"]]));
  await dialog.getByRole("button", { name: "Đánh giá lệnh" }).click();
  await expect(dialog).toContainText("giống hệt commit");
  await page.keyboard.press("Escape");
  await page
    .getByRole("button", { name: "Giao việc lớn", exact: true })
    .click();
  await dialog.getByLabel("Run phân tích và thực thi").selectOption(run.id);
  await dialog
    .getByLabel("Mục tiêu", { exact: true })
    .fill("Sửa libs/contracts/src/api.py");
  await dialog.getByRole("button", { name: "Kiểm tra phạm vi" }).click();
  await expect(dialog).toContainText("ngoài phạm vi");
  await expect(dialog).toContainText("khác cấu hình dự án");
  expect(
    (await (await page.request.get("/api" + url + "/attempts")).json()).length,
  ).toBe(0);
  const projects = await (await page.request.get("/api/projects")).json();
  expect(
    projects.find((row: { id: string }) => row.id === project.id).checks,
  ).toEqual(JSON.parse(original));
});
