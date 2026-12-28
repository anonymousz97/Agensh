import { test, expect, type Page } from "@playwright/test";

const headers = { "x-factory-request": "1" };

async function newRevision(page: Page, name: string) {
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const system = await (await page.request.get("/api/system")).json();
  const { id } = await (
    await page.request.post("/api/projects", {
      headers,
      data: {
        name,
        repository: system.repository_root + "/fixture",
        checks: [["python3", "-V"]],
      },
    })
  ).json();
  const { sha } = await (
    await page.request.post("/__test__/new-source-commit", { headers })
  ).json();
  return { id, sha };
}

test("a named sync shows its own run and keeps the source revision", async ({
  page,
}) => {
  const { id, sha } = await newRevision(page, "Named sync");
  const root = "/api/projects/" + id;
  const name = "Kiểm tra viền chọn dự án";
  const run = await (
    await page.request.post(root + "/runs", {
      headers,
      data: { name, runtime: "checks", workers: 1 },
    })
  ).json();
  const { base_sha } = await (await page.request.get(root + "/source")).json();
  const sync = await page.request.post(root + "/sync", {
    headers,
    data: {
      run_id: run.id,
      base_sha,
      source_sha: sha,
      idempotency_key: "named-sync",
    },
  });
  expect(sync.ok()).toBeTruthy();
  const attempt = await sync.json();
  await page.goto("/#/tasks");
  await page.getByRole("combobox", { name: "Chọn dự án" }).selectOption(id);
  await page.getByRole("button", { name: "Danh sách", exact: true }).click();
  const tasks = page.getByRole("region", { name: "Bảng công việc" });
  const title = tasks.getByRole("button", { name, exact: true });
  await expect(title).toBeVisible();
  const source = tasks.getByText("Đồng bộ main · " + sha.slice(0, 10));
  await expect(source).toBeVisible();
  await source.click();
  await expect(tasks.getByText(/Chạy đầy đủ acceptance checks/)).toBeVisible();
  await expect(source).toBeVisible();
  await title.click();
  await expect(page.getByRole("dialog")).toContainText(
    "Attempt " + attempt.id.slice(0, 8),
  );
  await page.keyboard.press("Escape");
  await page.getByRole("link", { name: "Tiến độ" }).click();
  await expect(
    page
      .getByRole("region", { name: "Bảng tiến độ" })
      .getByRole("button", { name, exact: true }),
  ).toBeVisible();
  await page.getByRole("link", { name: "Sessions" }).click();
  await expect(page.locator(`[data-attempt-id="${attempt.id}"]`)).toContainText(
    name,
  );
});

test("Git tree stages incoming commits and requires checks and approval before updating mirror", async ({
  page,
}) => {
  const { id, sha } = await newRevision(page, "Sync live fixture");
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
