import { expect, test } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

test("Antigravity requires a live profile, resets the model and pins one assignment", async ({
  page,
}) => {
  test.setTimeout(90_000);
  page.setDefaultTimeout(8000);
  const headers = { "x-factory-request": "1" };
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const { repository_root } = await (
    await page.request.get("/api/system")
  ).json();
  const project = await (
    await page.request.post("/api/projects", {
      headers,
      data: {
        name: "Antigravity routing",
        repository: repository_root + "/fixture",
        checks: [["python3", "-V"]],
      },
    })
  ).json();
  const path = "/api/projects/" + project.id;
  const native = process.env.FACTORY_TEST_AGY === "1";
  const check = async () => {
    const report = await new AxeBuilder({ page }).analyze();
    expect(
      report.violations.map((v) => [v.id, v.nodes.map((n) => n.target)]),
    ).toEqual([]);
  };
  await page.goto("/#/agents");
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(project.id);
  await page.getByRole("button", { name: "Antigravity", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Antigravity", exact: true }),
  ).toBeVisible();
  if (native) {
    await expect(page.locator(".agy-account").nth(1)).toBeVisible({
      timeout: 38_000,
    });
    await page.locator(".agy-account summary").first().focus();
    await page.keyboard.press("Enter");
    await expect(page.locator(".agy-account code").first()).toBeVisible();
    await expect(page.locator(".agy-account meter").first()).toBeVisible();
    await page.setViewportSize({ width: 375, height: 812 });
    await expect(
      page
        .locator("body")
        .evaluate((body) => body.scrollWidth <= window.innerWidth),
    ).resolves.toBeTruthy();
    await check();
    await page.setViewportSize({ width: 1280, height: 880 });
  }
  await check();
  await page.getByRole("link", { name: "Giao việc" }).click();
  await page.getByRole("button", { name: /Tạo run/ }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Tên run").fill("Native profile");
  await dialog
    .getByRole("combobox", { name: "Runtime", exact: true })
    .selectOption("antigravity");
  const create = dialog.getByRole("button", { name: "Tạo run", exact: true });
  await expect(create).toBeDisabled();
  if (!native) {
    await expect(
      dialog.getByText(
        /Chưa có model khả dụng|Worker chưa báo|Worker đang ngoại tuyến/,
      ),
    ).toBeVisible();
    await check();
    await dialog
      .getByRole("combobox", { name: "Runtime", exact: true })
      .selectOption("codex");
    await expect(create).toBeEnabled();
    return;
  }
  const account = dialog.getByLabel("Profile Antigravity");
  const model = dialog.getByLabel("Model Antigravity");
  await expect(model).toBeDisabled();
  await account.selectOption({ index: 1 });
  await account.focus();
  await page.keyboard.press("Tab");
  await expect(model).toBeFocused();
  await model.selectOption({ index: 1 });
  await expect(create).toBeEnabled();
  await account.selectOption({ index: 2 });
  await expect(model).toHaveValue("");
  await expect(create).toBeDisabled();
  const [choice] = await model.selectOption({ index: 2 });
  const selected = await account.inputValue();
  await check();
  await create.click();
  await expect(dialog).toHaveCount(0);
  await page.getByRole("button", { name: "Tạo công việc" }).click();
  await dialog.getByLabel("Tiêu đề").fill("Review README");
  await dialog.getByLabel("Tiêu chí nghiệm thu").fill("Verify first line");
  await expect(dialog.getByText(/Run Antigravity dùng/)).toContainText(choice);
  await dialog.getByRole("button", { name: "Lưu công việc" }).click();
  await page.getByRole("button", { name: "Danh sách", exact: true }).click();
  const row = page.getByRole("row").filter({ hasText: "Review README" });
  await expect(row).toContainText(choice);
  await row.getByRole("button", { name: /Giao vào run · Antigravity/ }).click();
  await expect(row).toContainText("Đã giao");
  const [attempt] = await (await page.request.get(path + "/attempts")).json();
  const [run] = await (await page.request.get(path + "/runs")).json();
  expect(run.mgy_profile === selected).toBeTruthy();
  expect(attempt.agent_profile.mgy_profile === selected).toBeTruthy();
  expect((await row.innerText()).includes(selected)).toBeTruthy();
  expect(run.state).toBe("draft"); // Never charge a profile from a browser test.
  expect(attempt.agent_profile).toMatchObject({
    runtime: "antigravity",
    model: choice,
    model_source: "run",
  });
  await page.reload();
  await expect(row).toContainText(choice);
});
