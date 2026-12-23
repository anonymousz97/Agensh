import { test, expect } from "@playwright/test";

test("retry opens the new command, cancel ends only that generation", async ({
  page,
}) => {
  const headers = { "x-factory-request": "1" };
  const post = async (path: string, data: object) =>
    (await page.request.post("/api" + path, { headers, data })).json();
  await post("/login", {
    username: "operator",
    password: "browser-tests-only-123",
  });
  const system = await (await page.request.get("/api/system")).json();
  const project = await post("/projects", {
    name: "Retries",
    repository: system.repository_root + "/fixture",
    checks: [["python3", "-c", "raise SystemExit(1)"]],
  });
  const base = "/projects/" + project.id;
  const task = await post(base + "/tasks", {
    title: "Try again",
    criteria: "Checks pass",
  });
  const first = await post(base + "/tasks/" + task.id + "/dispatch", {
    version: task.version,
    runtime: "checks",
    idempotency_key: "first-attempt",
  });
  await page.goto("/#/sessions");
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(project.id);
  await page
    .locator('tr[data-attempt-id="' + first.id + '"] .text-button')
    .click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText("Thất bại", { timeout: 12000 });
  const update = await page.request.put("/api" + base + "/checks", {
    headers,
    data: { checks: [["python3", "-c", "import time;time.sleep(9)"]] },
  });
  expect(update.ok()).toBeTruthy();
  const retry = dialog.getByRole("button", { name: "Thử lại trong lượt mới" });
  await expect(retry).toBeVisible({ timeout: 5000 });
  await retry.click();
  await expect(dialog).not.toContainText(first.id.slice(0, 8));
  await expect(
    dialog.getByRole("region", { name: "Lệnh giao việc" }),
  ).toContainText("Đang thực thi", { timeout: 10000 });
  await dialog.getByRole("button", { name: "Hủy lượt này" }).click();
  await expect(
    dialog.getByRole("region", { name: "Lệnh giao việc" }),
  ).toContainText("Đã hủy", { timeout: 12000 });
  const attempts = await (
    await page.request.get("/api" + base + "/attempts")
  ).json();
  expect(attempts.map((a: { status: string }) => a.status)).toEqual([
    "cancelled",
    "failed",
  ]);
  expect(attempts[0].generation).not.toEqual(attempts[1].generation);
});
