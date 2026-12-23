import { test, expect } from "@playwright/test";

test("Git tree stages incoming commits and requires checks and approval before updating mirror", async ({
  page,
}) => {
  const headers = { "x-factory-request": "1" };
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const system = await (await page.request.get("/api/system")).json();
  const { id } = await (
    await page.request.post("/api/projects", {
      headers,
      data: {
        name: "Sync live fixture",
        repository: system.repository_root + "/fixture",
        checks: [["python3", "-V"]],
      },
    })
  ).json();
  const { sha } = await (
    await page.request.post("/__test__/new-source-commit", { headers })
  ).json();
  await page.goto("/#/git");
  await page.getByRole("combobox", { name: "Chọn dự án" }).selectOption(id);
  const panel = page.getByRole("region", { name: "Đồng bộ nguồn" });
  await expect(panel).toContainText(sha.slice(0, 8));
  await panel.getByRole("button", { name: "Đồng bộ và kiểm tra" }).click();
  await expect(panel).toContainText("Chờ nghiệm thu", { timeout: 15000 });
  expect(
    (await (await page.request.get("/api/projects/" + id + "/git")).json())
      .base_sha,
  ).not.toBe(sha);
  await panel.getByRole("button", { name: "Xem lượt đồng bộ" }).click();
  const modal = page.getByRole("dialog");
  await expect(modal).toContainText("PASS");
  await modal.getByRole("button", { name: "Xem diff bàn giao" }).click();
  await expect(modal).toContainText("Additional revision");
  await modal
    .getByLabel("Lý do nghiệm thu")
    .fill("Reviewed diff with compiler version check");
  await modal.getByRole("button", { name: "Nghiệm thu revision" }).click();
  await expect(modal).not.toBeVisible();
  await expect(panel).toContainText("Đã đồng bộ", { timeout: 10000 });
  const observed = page.getByRole("region", { name: "Checkout của worker" });
  await expect(observed).toContainText(sha.slice(0, 8), { timeout: 10000 });
  await expect(observed).toContainText("1/1 đạt");
  await observed.getByRole("button", { name: /Đồng bộ main/ }).click();
  await expect(modal).toContainText("Đã chấp nhận");
  await page.keyboard.press("Escape");
  await page
    .locator(".branches")
    .getByRole("button", { name: /Xem lượt/ })
    .click();
  await expect(modal).toContainText("PASS");
  await page.keyboard.press("Escape");
  expect(
    (await (await page.request.get("/api/projects/" + id + "/git")).json())
      .base_sha,
  ).toBe(sha);
});
