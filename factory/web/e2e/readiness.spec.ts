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
  await page.getByRole("button", { name: "Danh sách", exact: true }).click();
  const panel = page.getByRole("group", { name: "Kiểm tra trước khi giao" });
  await expect(panel).toContainText("chỉ kiểm tra cú pháp");
  const row = page.getByRole("row").filter({ hasText: "Refresh services" });
  await expect(row).toContainText("ngoài phạm vi");
  await panel.locator("summary").click();
  await expect(panel).toContainText(
    "Lệnh 1 · 0 đường dẫn có trong cây Git · 1 thiếu",
  );
  await expect(panel).toContainText("Lệnh chuẩn bị có thể tạo thêm tệp");
  await expect(panel).not.toContainText("libs/contracts/src");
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
  const draft = dialog.getByLabel(/Acceptance commands/);
  const evaluation = dialog.getByRole("button", { name: "Đánh giá lệnh" });
  const preview = dialog.locator(".policy-preview-result");
  const varied = JSON.stringify([
    ["pytest", "README.md", "old-missing-private.py", "tests/*.py"],
  ]);
  await draft.fill(varied);
  await evaluation.click();
  await expect(preview).toContainText(
    "1 đường dẫn có trong cây Git · 1 thiếu · 1 chưa xác minh",
  );
  await expect(preview).not.toContainText("old-missing-private");
  await expect(preview).not.toContainText("pytest");
  // Editing a draft invalidates even a delayed response for the previous value.
  await draft.fill(JSON.stringify([["pytest", "README.md"]]));
  await expect(preview).not.toContainText("1 thiếu");
  let unblock!: () => void;
  const pending = new Promise<void>((resolve) => {
    unblock = resolve;
  });
  const endpoint = "**/readiness/preview";
  await page.route(
    endpoint,
    async (route) => {
      const result = await route.fetch();
      await pending;
      await route.fulfill({ response: result });
    },
    { times: 1 },
  );
  const requested = page.waitForRequest((r) =>
    r.url().endsWith("/readiness/preview"),
  );
  await evaluation.click();
  await requested;
  await draft.fill(varied);
  unblock();
  await expect(evaluation).toBeEnabled();
  await expect(preview).not.toContainText("0 thiếu");
  await expect(preview).not.toContainText("trong cây Git");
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
  await expect(dialog.locator(".policy-preview-result")).toContainText(
    "1 thiếu",
  );
  expect(
    (await (await page.request.get("/api" + url + "/attempts")).json()).length,
  ).toBe(0);
  const projects = await (await page.request.get("/api/projects")).json();
  expect(
    projects.find((row: { id: string }) => row.id === project.id).checks,
  ).toEqual(JSON.parse(original));
});

test("a new pytest file in the selected module remains visible as a scope gap", async ({
  page,
}) => {
  const headers = { "x-factory-request": "1" };
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const { repository_root } = await (
    await page.request.get("/api/system")
  ).json();
  const post = async (path: string, data: unknown) => {
    const response = await page.request.post(path, { headers, data });
    expect(response.ok()).toBeTruthy();
    return response.json();
  };
  const project = await post("/api/projects", {
    name: "Targeted pytest selection",
    repository: repository_root + "/fixture",
    checks: [["pytest", "factory/tests/test_already_selected.py"]],
  });
  const root = "/api/projects/" + project.id;
  await post(root + "/tasks", {
    title: "Thêm factory/tests/test_new_behavior.py",
    criteria: "Check new behavior",
  });
  await post(root + "/tasks", {
    title: "Sửa factory/tests/test_already_selected.py",
    criteria: "Check selected behavior",
  });
  await page.goto("/#/tasks");
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(project.id);
  await page.getByRole("button", { name: "Danh sách", exact: true }).click();
  const warning = "nằm ngoài danh sách đường dẫn pytest";
  const row = page.getByRole("row").filter({ hasText: "test_new_behavior" });
  await expect(row).toContainText(warning);
  await expect(row).not.toContainText("test_already_selected");
  const selected = page
    .getByRole("row")
    .filter({ hasText: "test_already_selected" });
  await expect(selected).toBeVisible();
  await expect(selected).not.toContainText(warning);
  expect(await (await page.request.get(root + "/attempts")).json()).toEqual([]);
});

for (const width of [1280, 360]) {
  test(
    "a late Git check keeps the task button under the pointer at " +
      width +
      "px",
    async ({ page }) => {
      await page.setViewportSize({ width, height: 1120 });
      const headers = { "x-factory-request": "1" };
      await page.request.post("/api/login", {
        headers,
        data: { username: "operator", password: "browser-tests-only-123" },
      });
      const { repository_root } = await (
        await page.request.get("/api/system")
      ).json();
      const created = await page.request.post("/api/projects", {
        headers,
        data: {
          name: "Stable layout " + width,
          repository: repository_root + "/fixture",
          checks: [["python3", "-m", "compileall", "missing-dir"]],
        },
      });
      expect(created.ok()).toBeTruthy();
      const { id } = await created.json();
      const root = "/api/projects/" + id;
      const title = "Open task " + width;
      const task = await page.request.post(root + "/tasks", {
        headers,
        data: { title, criteria: "Inspect task" },
      });
      expect(task.ok()).toBeTruthy();
      let finish!: () => void;
      const wait = new Promise<void>((resolve) => {
        finish = resolve;
      });
      await page.route("**" + root + "/readiness", async (route) => {
        const response = await route.fetch();
        await wait;
        await route.fulfill({ response });
      });
      await page.goto("/#/tasks");
      await page.getByRole("combobox", { name: "Chọn dự án" }).selectOption(id);
      await page
        .getByRole("button", { name: "Danh sách", exact: true })
        .click();
      const trigger = page.getByRole("button", { name: title, exact: true });
      await expect(trigger).toBeVisible();
      await trigger.scrollIntoViewIfNeeded();
      await expect(page.getByText(/Đang đối chiếu Git/)).toBeVisible();
      const before = (await trigger.boundingBox())!;
      const x = before.x + before.width / 2;
      const y = before.y + before.height / 2;
      await page.mouse.move(x, y);
      finish();
      const panel = page.getByRole("group", {
        name: "Kiểm tra trước khi giao",
      });
      await expect(panel).toContainText("chỉ kiểm tra cú pháp");
      const after = (await trigger.boundingBox())!;
      expect(Math.abs(after.y - before.y)).toBeLessThan(1);
      expect(
        await panel.evaluate((el) => el.scrollWidth <= el.clientWidth + 1),
      ).toBeTruthy();
      const toggle = (await panel.locator("summary").boundingBox())!;
      const bounds = (await panel.boundingBox())!;
      expect(toggle.y + toggle.height).toBeLessThanOrEqual(
        bounds.y + bounds.height + 1,
      );
      if (width === 360) expect(toggle.height).toBeGreaterThanOrEqual(44);
      await page.mouse.click(x, y);
      await expect(
        page.getByRole("dialog", { name: "Chỉnh sửa công việc" }),
      ).toBeVisible();
    },
  );
}
