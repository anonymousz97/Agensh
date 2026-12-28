import { expect, test } from "@playwright/test";

test("project membership, viewer restrictions, operator grant and live revocation", async ({
  page,
  browser,
}) => {
  const headers = { "x-factory-request": "1" };
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const { repository_root } = await (
    await page.request.get("/api/system")
  ).json();
  const { id } = await (
    await page.request.post("/api/projects", {
      headers,
      data: {
        name: "Restricted team",
        repository: repository_root + "/fixture",
        checks: [["python3", "-V"]],
      },
    })
  ).json();
  expect(
    (
      await page.request.post("/api/projects/" + id + "/tasks", {
        headers,
        data: {
          title: "Review-only card",
          criteria: "Read the pinned evidence.",
        },
      })
    ).ok(),
  ).toBeTruthy();
  await page.goto("/");
  await page.getByRole("combobox", { name: "Chọn dự án" }).selectOption(id);
  await page.getByRole("button", { name: "Chi tiết dự án" }).click();
  const modal = page.getByRole("dialog");
  await expect(modal).toContainText("Restricted team");
  await modal.getByLabel("Tài khoản thành viên").fill("member");
  await modal.getByLabel("Vai trò thành viên").selectOption("viewer");
  await modal.getByRole("button", { name: "Cấp quyền" }).click();
  await expect(
    modal.getByRole("button", { name: "Thu hồi quyền của member" }),
  ).toBeVisible();
  const other = await browser.newContext({
    baseURL: new URL(page.url()).origin,
  });
  const member = await other.newPage();
  await member.request.post("/api/login", {
    headers,
    data: { username: "member", password: "browser-member-only-123" },
  });
  await member.goto("/");
  await expect(
    member.getByRole("combobox", { name: "Chọn dự án" }),
  ).toHaveValue(id);
  await expect(
    member.getByRole("button", {
      name: /Kết nối dự án|Cấu hình|Tạm dừng cấp việc|Tạo công việc|Tạo run/,
    }),
  ).toHaveCount(0);
  const card = member
    .locator(".board-face")
    .filter({ hasText: "Review-only card" });
  await card.dragTo(member.locator('[data-lane="active"]'));
  await expect(member.getByRole("dialog")).toHaveCount(0);
  await expect(member.locator(".board-status")).toContainText("vẫn giữ nguyên");
  await card.click();
  const sheet = member.getByRole("dialog");
  await expect(sheet).toContainText("Read the pinned evidence.");
  await expect(
    sheet.getByRole("button", {
      name: /Sửa công việc|Kiểm tra baseline|Giao Codex|Chọn run theo quỹ/,
    }),
  ).toHaveCount(0);
  await member.keyboard.press("Escape");
  await member.getByRole("link", { name: /Conflicts/ }).click();
  await expect(
    member.getByRole("heading", { name: "Conflicts", exact: true }),
  ).toBeVisible();
  await expect(
    member.getByRole("button", { name: /Kiểm tra hai revision|Kiểm tra lại/ }),
  ).toHaveCount(0);
  await member.getByRole("link", { name: "Agents & Models" }).click();
  await expect(
    member.getByRole("heading", { name: "Hồ sơ theo dự án" }),
  ).toBeVisible();
  await expect(
    member.getByRole("button", { name: /Cấu hình Helper|Cấu hình Main/ }),
  ).toHaveCount(0);
  await member.getByRole("button", { name: "Model Registry" }).click();
  await expect(
    member.getByRole("button", { name: /Tạm khóa|Mở lại/ }),
  ).toHaveCount(0);
  await member.goto("/#/tasks");
  await modal.getByLabel("Tài khoản thành viên").fill("member");
  await modal.getByLabel("Vai trò thành viên").selectOption("operator");
  await modal.getByRole("button", { name: "Cấp quyền" }).click();
  await expect(
    member.getByRole("button", { name: "Tạo công việc" }),
  ).toBeVisible({ timeout: 9000 });
  await member.getByRole("button", { name: "Tạo công việc" }).click();
  await expect(member.getByRole("dialog")).toBeVisible();
  await modal.getByRole("button", { name: "Thu hồi quyền của member" }).click();
  await expect(member.getByRole("dialog")).toHaveCount(0, { timeout: 9000 });
  await expect(member.getByText("Chưa được cấp dự án")).toBeVisible();
  await expect(
    member.getByRole("combobox", { name: "Chọn dự án" }),
  ).toHaveValue("");
  await other.close();
});
