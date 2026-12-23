import { test, expect } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

test("Gitea PR requires a distinct owner and reconciles the right revision", async ({
  page,
  browser,
}) => {
  test.skip(
    process.env.FACTORY_TEST_GITEA !== "1",
    "Requires Docker Gitea and CI images",
  );
  test.setTimeout(120_000);
  page.setDefaultTimeout(10_000);
  const headers = { "x-factory-request": "1" };
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const system = await (await page.request.get("/api/system")).json();
  const project = await (
    await page.request.post("/api/projects", {
      headers,
      data: {
        name: "PR acceptance",
        checks: [
          [
            "python3",
            "-c",
            "from pathlib import Path; assert not Path('README.md').read_text().startswith('FAIL-CI')",
          ],
        ],
        require_pr: true,
        repository: system.repository_root + "/fixture",
      },
    })
  ).json();
  const root = "/api/projects/" + project.id;
  expect(
    (
      await page.request.put(root + "/members/alice", {
        headers,
        data: { role: "owner" },
      })
    ).ok(),
  ).toBeTruthy();
  await page.goto("/#/git");
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(project.id);
  await page.getByRole("button", { name: /Tạo run/ }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Tên run").fill("Strict PR");
  await dialog
    .getByRole("combobox", { name: "Runtime", exact: true })
    .selectOption("checks");
  await expect(
    dialog.getByRole("combobox", { name: "Bàn giao", exact: true }),
  ).toHaveValue("gitea");
  await dialog.getByRole("button", { name: "Tạo run", exact: true }).click();
  await page.getByRole("button", { name: "Start run" }).click();
  await expect(page.locator(".run-facts .badge")).toHaveText("Đang chạy", {
    timeout: 35000,
  });
  const panel = page.getByRole("region", { name: "Đồng bộ nguồn" });
  const failed = await (
    await page.request.post("/__test__/new-source-commit?fail=true", {
      headers,
    })
  ).json();
  await expect(panel).toContainText(failed.sha.slice(0, 8), { timeout: 10000 });
  await panel.getByRole("button", { name: "Đồng bộ và kiểm tra" }).click();
  await expect(panel).toContainText("Thất bại", { timeout: 30000 });
  await panel.getByRole("button", { name: "Xem lượt đồng bộ" }).click();
  await expect(
    dialog.getByRole("region", { name: "Bàn giao PR" }),
  ).toContainText("Head 0/1");
  await expect(
    dialog.getByRole("button", { name: "Duyệt và xếp hàng" }),
  ).toHaveCount(0);
  await page.keyboard.press("Escape");
  expect(
    (await (await page.request.get(root + "/progress")).json()).accepted,
  ).toBe(0);
  const { sha } = await (
    await page.request.post("/__test__/new-source-commit", { headers })
  ).json();
  await expect(panel).toContainText(sha.slice(0, 8), { timeout: 10000 });
  await panel.getByRole("button", { name: "Đồng bộ và kiểm tra" }).click();
  await expect(panel).toContainText("Chờ nghiệm thu", { timeout: 30000 });
  await panel.getByRole("button", { name: "Xem lượt đồng bộ" }).click();
  await expect(
    dialog.getByRole("region", { name: "Bàn giao PR" }),
  ).toContainText(/PR #\d+/);
  await expect(
    dialog.getByRole("button", { name: "Duyệt và xếp hàng" }),
  ).toBeDisabled();
  const context = await browser.newContext({
    baseURL: new URL(page.url()).origin,
    viewport: { width: 360, height: 840 },
  });
  const other = await context.newPage();
  other.setDefaultTimeout(10_000);
  try {
    await other.request.post("/api/login", {
      headers,
      data: { username: "alice", password: "browser-member-only-123" },
    });
    await other.goto("/#/git");
    await other
      .getByRole("combobox", { name: "Chọn dự án" })
      .selectOption(project.id);
    await other.getByRole("button", { name: "Xem lượt đồng bộ" }).click();
    const modal = other.getByRole("dialog");
    const evidence = modal.getByRole("region", { name: "Bàn giao PR" });
    await expect(evidence).toContainText("Base 1/1");
    await expect(evidence).toContainText("Head 1/1");
    expect(
      (await new AxeBuilder({ page: other }).analyze()).violations.map((v) => [
        v.id,
        v.nodes[0].target,
      ]),
    ).toEqual([]);
    await modal
      .getByLabel("Lý do nghiệm thu")
      .fill("Đã kiểm tra các thay đổi đồng bộ và CI.");
    await modal.getByRole("button", { name: "Duyệt và xếp hàng" }).click();
    await expect(evidence).toContainText("Đã tích hợp", { timeout: 25000 });
    await expect(evidence).toContainText(sha.slice(0, 8));
    await expect(dialog).toContainText("Đã tích hợp", { timeout: 15000 });
    expect(
      (await (await page.request.get(root + "/git")).json()).base_sha,
    ).toBe(sha);
  } finally {
    await context.close();
  }
  await page.keyboard.press("Escape");
  const workerTree = page.getByRole("region", { name: "Checkout của worker" });
  await expect(workerTree).toContainText("merged", { timeout: 10000 });
  await expect(workerTree).toContainText("PR #");
  await expect(workerTree).toContainText("0/1 đạt");
  await expect(workerTree).toContainText("1/1 đạt");
  await page.getByRole("button", { name: "Stop run" }).click();
  await expect(page.locator(".run-facts .badge")).toHaveText("Đã dừng", {
    timeout: 20000,
  });
});
