import { expect, test } from "@playwright/test";

test("register a private Gitea repository by alias and retain its details after reload", async ({
  page,
}) => {
  test.skip(process.env.FACTORY_TEST_GITEA !== "1", "Requires loopback Gitea");
  const headers = { "x-factory-request": "1" };
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Kết nối dự án" }).first().click();
  const modal = page.getByRole("dialog");
  await modal.getByLabel("Tên dự án").fill("Private demo");
  await modal.getByLabel("Nguồn đã đăng ký").selectOption({ label: "team" });
  await expect(modal.getByLabel("Đường dẫn repository")).toHaveCount(0);
  await modal.getByLabel("Acceptance commands").fill('[["python3","-V"]]');
  await modal.getByRole("button", { name: "Kết nối dự án" }).click();
  await expect(modal).not.toBeVisible();
  await expect(
    page
      .getByRole("combobox", { name: "Chọn dự án" })
      .locator("option:checked"),
  ).toHaveText("Private demo");
  await page.reload();
  await expect(
    page
      .getByRole("combobox", { name: "Chọn dự án" })
      .locator("option:checked"),
  ).toHaveText("Private demo");
  await page.getByRole("button", { name: "Chi tiết dự án" }).click();
  await expect(modal).toContainText("team-owner/sample.git");
  await expect(modal).toContainText("python3 -V");
  await expect(modal).not.toContainText("password");
});
