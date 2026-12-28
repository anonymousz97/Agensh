import { test, expect } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

test("an operator can resume full checks on a committed change without another author", async ({
  page,
}, info) => {
  test.skip(process.env.FACTORY_LIVE_CODEX === "1", "Uses the disposable CLI");
  const post = async (path: string, data = {}) => {
    const result = await page.request.post("/api" + path, {
      headers: { "x-factory-request": "1" },
      data,
    });
    expect(result.ok()).toBeTruthy();
    return result.json();
  };
  const read = async (path: string) =>
    (await page.request.get("/api" + path)).json();
  await post("/login", {
    username: "operator",
    password: "browser-tests-only-123",
  });
  await expect
    .poll(async () => (await read("/system")).codex_available)
    .toBe(true);
  const project = await post("/projects", {
    name: "Checkpoint recovery",
    repository: (await read("/system")).repository_root + "/fixture",
    checks: [
      [
        "python3",
        "-c",
        "from pathlib import Path; assert Path('implementation.txt').read_text() == '1'",
      ],
      [
        "python3",
        "-c",
        "from pathlib import Path; import time; time.sleep(30 if Path('../agent.log').exists() else 0)",
      ],
    ],
  });
  const root = "/projects/" + project.id;
  const task = await post(root + "/tasks", {
    title: "Continue interrupted checks",
    criteria: "Verify both commands",
  });
  const source = await post(root + "/tasks/" + task.id + "/dispatch", {
    runtime: "codex",
    version: task.version,
    idempotency_key: "browser-save-commit",
  });
  const path = root + "/attempts/" + source.id;
  await expect
    .poll(async () => (await read(path)).checkpoint?.completed?.length, {
      timeout: 15000,
    })
    .toBe(1);
  await post(path + "/cancel");
  await expect
    .poll(async () => (await read(path)).checkpoint?.can_resume)
    .toBe(true);
  const record = await read(path);
  await page.setViewportSize({ width: 390, height: 824 });
  await page.goto("/#/sessions");
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(project.id);
  await page
    .locator('[data-attempt-id="' + source.id + '"] .text-button')
    .first()
    .click();
  const dialog = page.getByRole("dialog", {
    name: "Attempt " + source.id.slice(0, 8),
  });
  const checkpoint = dialog.getByRole("region", {
    name: "Checkpoint của worker",
  });
  await expect(checkpoint).toContainText(
    record.checkpoint.head_sha.slice(0, 8),
  );
  await expect(checkpoint).toContainText("1/2");
  await expect(checkpoint).toContainText("không gọi lại Developer");
  await expect(
    checkpoint.getByRole("link", { name: "Xem diff đã lưu" }),
  ).toHaveAttribute("href", new RegExp(record.checkpoint.head_sha + "$"));
  expect(
    (await new AxeBuilder({ page }).include("dialog").analyze()).violations,
  ).toEqual([]);
  expect(
    await checkpoint.evaluate((el) => el.scrollWidth <= el.clientWidth),
  ).toBe(true);
  await checkpoint.screenshot({ path: info.outputPath("checkpoint-390.png") });
  await page.keyboard.press("Escape");
  await page.getByRole("link", { name: "Git tree" }).click();
  const checkout = page
    .getByRole("region", { name: "Checkout của worker" })
    .getByRole("button", { name: task.title });
  await checkout.click();
  await checkpoint.getByRole("link", { name: "Xem diff đã lưu" }).click();
  await expect(dialog).not.toBeVisible();
  const diff = page.getByRole("region", { name: "So sánh revision" });
  await expect(diff).toBeFocused();
  await expect(diff.locator("pre")).toContainText("implementation.txt");
  await expect(page).toHaveURL(
    "/#/git?project=" +
      project.id +
      "&base=" +
      record.checkpoint.base_sha +
      "&head=" +
      record.checkpoint.head_sha,
  );
  await checkout.click();
  const resume = checkpoint.getByRole("button", {
    name: "Chạy lại toàn bộ kiểm tra",
  });
  await resume.focus();
  await page.keyboard.press("Enter");
  await expect
    .poll(async () => (await read(root + "/attempts"))[0].status, {
      timeout: 15000,
    })
    .toBe("review");
  const attempts = await read(root + "/attempts");
  expect(attempts).toHaveLength(2);
  const child = attempts[0];
  expect(child.head_sha).toBe(record.checkpoint.head_sha);
  expect(child.checks).toHaveLength(2);
  expect(child.native_session).toBeNull();
  expect((await read(root + "/usage")).budget_tokens).toBe(14);
  const next = page.getByRole("dialog", {
    name: "Attempt " + child.id.slice(0, 8),
  });
  await expect(next).toContainText("Kiểm tra từ checkpoint");
  await next
    .getByRole("button", { name: "Lượt gốc · " + source.id.slice(0, 8) })
    .click();
  await expect(
    checkpoint.getByRole("button", { name: /Mở lượt kiểm tra/ }),
  ).toBeVisible();
  await expect(resume).toHaveCount(0);
});
