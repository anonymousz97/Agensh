import { expect, test } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

test("operator creates a project and task, dispatches, reviews and inspects all eight views", async ({
  page,
}) => {
  // Includes seven live views and Help, two modal workflows, axe scans and four viewport sizes.
  test.setTimeout(90_000);
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/");
  await page.getByLabel("Mật khẩu").fill("browser-tests-only-123");
  await page.getByRole("button", { name: "Vào công xưởng" }).click();
  await expect(
    page.getByRole("heading", { name: "Giao việc", exact: true }),
  ).toBeVisible();
  const root = await page.request
    .get("/api/system")
    .then((response) => response.json())
    .then((value) => value.repository_root);
  await page.getByRole("button", { name: "Kết nối dự án" }).first().click();
  await page.getByLabel("Tên dự án").fill("Browser verification");
  await page.getByLabel("Đường dẫn repository").fill(root + "/fixture");
  await page
    .getByLabel("Acceptance commands")
    .fill('[["python3","-c","print(123)"]]');
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Kết nối dự án" })
    .click();
  await expect(page.getByRole("dialog")).not.toBeVisible();
  await expect
    .poll(async () => {
      const { codex_available: available, codex_version: version } =
        await page.request
          .get("/api/system")
          .then((response) => response.json());
      const label =
        available == null
          ? "Chưa xác nhận Codex trên worker"
          : available
            ? `Codex sẵn sàng · ${version}`
            : "Codex chưa sẵn sàng";
      return page.getByText(label, { exact: false }).isVisible();
    })
    .toBe(true);
  await page.getByRole("button", { name: "Danh sách", exact: true }).click();
  await page.getByRole("button", { name: "Tạo run", exact: false }).click();
  await page.getByLabel("Tên run").fill("Browser run");
  await page
    .getByRole("combobox", { name: "Runtime", exact: true })
    .selectOption("checks");
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Tạo run", exact: true })
    .click();
  await expect(page.getByRole("dialog")).not.toBeVisible();
  await page.getByRole("button", { name: "Kiểm tra trước khi chạy" }).click();
  await expect(page.getByText("Sẵn sàng khởi động")).toBeVisible({
    timeout: 15000,
  });
  await page.getByText("Sẵn sàng khởi động").click();
  await expect(
    page.locator(".run-probe").getByText("1 lệnh nghiệm thu", { exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Start run", exact: true }).click();
  await expect(page.locator(".run-facts .badge")).toHaveText("Đang chạy", {
    timeout: 15000,
  });
  await page.getByRole("button", { name: "Tạo công việc" }).click();
  const taskForm = page.getByRole("dialog", { name: "Tạo công việc" });
  await taskForm
    .getByLabel("Tiêu đề", { exact: true })
    .fill("Verify browser baseline");
  await taskForm
    .getByLabel("Tiêu chí nghiệm thu")
    .fill("Configured command returns exit code zero");
  await taskForm.getByRole("button", { name: "Lưu công việc" }).click();
  await expect(
    page.getByRole("button", { name: "Verify browser baseline", exact: true }),
  ).toBeVisible();
  const taskSearch = page.getByRole("searchbox", { name: /Tìm công việc/ });
  await taskSearch.fill("browser baseline");
  await taskSearch.press("Enter");
  await page.getByRole("button", { name: "Kiểm tra baseline" }).click();
  await expect(
    page.getByRole("row").filter({ hasText: "Verify browser baseline" }),
  ).toContainText("Chờ nghiệm thu", { timeout: 20000 });
  await page.getByRole("button", { name: "Xem attempt" }).click();
  await expect(page.getByRole("dialog")).toContainText("PASS");
  const receipt = page.getByRole("region", { name: "Lệnh giao việc" });
  await expect(receipt).toContainText("Đã chạy xong");
  await expect(receipt).toContainText("operator");
  await expect(receipt).toContainText("Slot 1");
  await page
    .getByLabel("Lý do nghiệm thu")
    .fill("Reviewed actual baseline acceptance evidence");
  await page.getByRole("button", { name: "Nghiệm thu revision" }).click();
  await expect(page.getByRole("dialog")).not.toBeVisible();
  await expect(
    page.getByRole("row").filter({ hasText: "Verify browser baseline" }),
  ).toContainText("Đã nghiệm thu");
  await page.setViewportSize({ width: 1440, height: 920 });
  await expect(page.locator(".pipeline .step-index").first()).toBeVisible();
  expect(
    (await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id),
  ).toEqual([]);
  for (const name of [
    "Tiến độ",
    "Git tree",
    "Sessions",
    "Token burn",
    "Agents & Models",
    "Help",
    "Conflicts",
  ]) {
    await page
      .getByRole("navigation", { name: "Điều hướng công xưởng" })
      .getByRole("link", { name: new RegExp(name) })
      .click();
    await expect(
      page.getByRole("heading", { name, exact: true }).first(),
    ).toBeVisible();
    if (name === "Tiến độ" || name === "Sessions") {
      const open =
        name === "Tiến độ" ? /Verify browser baseline/ : /^Chi tiết →$/;
      await page.getByRole("button", { name: open }).first().click();
      const panel = page.getByRole("region", { name: "Bằng chứng kiểm thử" });
      await panel.getByRole("button", { name: "Mở log head 1" }).click();
      await expect(panel.locator("pre")).toHaveText("123");
      expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
      await page.keyboard.press("Escape");
    }
    const accessibility = await new AxeBuilder({ page }).analyze();
    expect(
      accessibility.violations.map((v) => ({
        id: v.id,
        nodes: v.nodes.map((n) => n.target),
      })),
      name,
    ).toEqual([]);
  }
  await page
    .getByRole("combobox", { name: "Head", exact: true })
    .selectOption("main");
  await page.getByRole("button", { name: "Kiểm tra hai revision" }).click();
  await expect(page.locator(".conflict-list")).toContainText("Merge sạch", {
    timeout: 12000,
  });
  await page.reload();
  await expect(
    page.getByRole("heading", { name: "Conflicts", exact: true }),
  ).toBeVisible();
  await expect(page.getByRole("alert")).toHaveCount(0);
  expect(errors).toEqual([]);
  await page.getByRole("button", { name: "Pause run", exact: true }).click();
  await expect(page.locator(".run-facts .badge")).toHaveText("Đã pause", {
    timeout: 15000,
  });
  await page.getByRole("button", { name: "Resume run", exact: true }).click();
  await expect(page.locator(".run-facts .badge")).toHaveText("Đang chạy", {
    timeout: 15000,
  });
  await page.getByRole("button", { name: "Stop run", exact: true }).click();
  await expect(page.locator(".run-facts .badge")).toHaveText("Đã dừng", {
    timeout: 15000,
  });
  const accessibility = await new AxeBuilder({ page }).analyze();
  expect(
    accessibility.violations.map((v) => ({
      id: v.id,
      nodes: v.nodes.map((n) => n.target),
    })),
  ).toEqual([]);
  for (const width of [1440, 1024, 768, 320]) {
    await page.setViewportSize({ width, height: 960 });
    await expect(
      page.getByRole("heading", { name: "Conflicts", exact: true }),
    ).toBeVisible();
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBeTruthy();
    await page.screenshot({
      path: `test-results/factory-${width}.png`,
      fullPage: true,
    });
  }
});
