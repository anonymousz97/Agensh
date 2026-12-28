import { test, expect, type Page } from "@playwright/test";

async function post(page: Page, url: string, data = {}) {
  const result = await page.request.post(url, {
    headers: { "x-factory-request": "1" },
    data,
  });
  expect(result.ok()).toBeTruthy();
  return result.json();
}

test.beforeEach(async ({ page }) => {
  await post(page, "/api/login", {
    username: "operator",
    password: "browser-tests-only-123",
  });
});

async function openProject(page: Page, project: string, tab: string) {
  await page.goto("/#/" + tab);
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(project);
}

test("sync keeps the run title and revision, loads patch and excerpts only on demand", async ({
  page,
}) => {
  const { repository_root } = await (
    await page.request.get("/api/system")
  ).json();
  const project = await post(page, "/api/projects", {
    name: "Attempt sync summary",
    repository: repository_root + "/fixture",
    checks: [["python3", "-c", "print('summary check')"]],
  });
  const root = "/api/projects/" + project.id;
  const name = "Đồng bộ bản phát hành";
  const run = await post(page, root + "/runs", { name, runtime: "checks" });
  const { sha } = await post(page, "/__test__/new-source-commit");
  const { base_sha } = await (await page.request.get(root + "/source")).json();
  const attempt = await post(page, root + "/sync", {
    run_id: run.id,
    base_sha,
    source_sha: sha,
    idempotency_key: "attempt-summary",
  });
  await post(page, root + "/runs", { name: "Run khác", runtime: "checks" });
  let finishScope!: () => void;
  const pendingScope = new Promise<void>((resolve) => {
    finishScope = resolve;
  });
  await page.route(
    (url) =>
      url.pathname === root + "/readiness" &&
      url.searchParams.get("attempt_id") === attempt.id,
    async (route) => {
      const response = await route.fetch();
      await pendingScope;
      await route.fulfill({ response });
    },
  );
  const reads: URL[] = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.pathname.startsWith(root + "/")) reads.push(url);
  });
  await openProject(page, project.id, "tasks");
  await page.getByRole("button", { name: "Danh sách", exact: true }).click();
  const trigger = page
    .getByRole("region", { name: "Bảng công việc" })
    .getByRole("button", { name, exact: true });
  await trigger.click();
  const dialog = page.getByRole("dialog", {
    name: "Attempt " + attempt.id.slice(0, 8),
  });
  const summary = dialog.getByRole("region", { name: "Tóm tắt" });
  await expect(
    summary.getByRole("heading", { name, exact: true }),
  ).toBeVisible();
  await expect(summary).toContainText("Đồng bộ main · " + sha.slice(0, 10));
  await expect(summary).toContainText("Factory Runner");
  await expect(summary).toContainText("Đang chờ");
  await expect(summary).toContainText("0 token AI");
  await expect(summary).toContainText("Không gọi AI");
  await expect(summary).not.toContainText("Run khác");
  await post(page, root + "/runs/" + run.id + "/commands", {
    action: "start",
    version: run.version,
    idempotency_key: "start-summary",
  });
  await expect(summary).toContainText("Chờ nghiệm thu", { timeout: 20000 });
  await expect(summary).toContainText("1/1 đạt");
  await expect(summary).toContainText("1 file");
  await expect(summary).toContainText("+1 / −1 dòng");
  await expect(summary).toContainText("Đã chạy xong");
  await expect(summary).not.toContainText("Đã nghiệm thu");
  const stats = reads.filter((url) => url.pathname.endsWith("/diff"));
  expect(stats).toHaveLength(1);
  expect(stats[0].searchParams.get("stat_only")).toBe("true");
  expect(stats[0].searchParams.get("base")).toBe(base_sha);
  expect(
    reads.some(
      (url) =>
        url.pathname.includes("/evidence/") || url.pathname.endsWith("/usage"),
    ),
  ).toBe(false);
  for (const [label, id] of [
    ["Thay đổi code", "changes"],
    ["Kiểm thử", "tests"],
    ["Logs", "logs"],
    ["Tóm tắt", "summary"],
  ]) {
    await dialog
      .getByRole("button", { name: label, exact: true })
      .press("Enter");
    await expect(dialog.locator("#attempt-" + id)).toBeFocused();
    if (id === "changes") {
      const openDiff = dialog.getByRole("button", {
        name: "Xem diff bàn giao",
      });
      await openDiff.scrollIntoViewIfNeeded();
      const before = (await openDiff.boundingBox())!;
      finishScope();
      const changes = dialog.locator("#attempt-changes");
      await expect(changes).toContainText("Không đo độ bao phủ thực tế");
      const after = (await openDiff.boundingBox())!;
      expect(Math.abs(after.y - before.y)).toBeLessThan(1);
      await page.mouse.click(
        before.x + before.width / 2,
        before.y + before.height / 2,
      );
      await expect(dialog.locator("pre.diff")).toContainText(
        "Additional revision",
      );
      await expect(
        dialog.getByRole("link", { name: "Mở trên Git tree" }),
      ).toHaveAttribute("href", new RegExp(base_sha));
      const scope = changes.getByLabel("Phạm vi kiểm thử");
      await expect(scope.locator("summary")).toContainText("cảnh báo");
      await scope.locator("summary").press("Enter");
      await expect(
        scope.getByText(/Không đo độ bao phủ thực tế/),
      ).toBeVisible();
      await expect(dialog.locator("pre.diff")).toContainText(
        "Additional revision",
      );
    }
    if (id === "tests")
      await expect(dialog.getByText(/PASS · head 1/)).toBeVisible();
    if (id === "logs") {
      await dialog.getByRole("button", { name: "Mở log head 1" }).click();
      await expect(
        dialog
          .getByRole("region", { name: "Bằng chứng kiểm thử" })
          .locator("pre"),
      ).toHaveText("summary check");
    }
  }
  await page.keyboard.press("Escape");
  await expect(trigger).toBeFocused();
  const running = await (
    await page.request.get(root + "/runs/" + run.id)
  ).json();
  await post(page, root + "/runs/" + run.id + "/commands", {
    action: "stop",
    version: running.version,
    idempotency_key: "stop-summary",
  });
});

test("retrying a scope check keeps the diff control stable on a narrow screen", async ({
  page,
}) => {
  const { project } = await post(page, "/__test__/paged-project");
  await openProject(page, project, "progress");
  await page.setViewportSize({ width: 360, height: 780 });
  await page.route(
    (url) =>
      url.pathname === `/api/projects/${project}/readiness` &&
      url.searchParams.has("attempt_id"),
    (route) => route.fulfill({ status: 503, json: { detail: "Try again" } }),
    { times: 1 },
  );
  await page
    .getByRole("button", { name: "Task number 108", exact: true })
    .click();
  const changes = page.getByRole("dialog").locator("#attempt-changes");
  const openDiff = changes.getByRole("button", { name: "Xem diff bàn giao" });
  await expect(changes).toContainText("Chưa tải được phạm vi kiểm thử");
  await changes.scrollIntoViewIfNeeded();
  const before = (await openDiff.boundingBox())!;
  await changes.getByRole("button", { name: "Thử lại" }).click();
  const scope = changes.getByLabel("Phạm vi kiểm thử");
  await expect(scope.locator("summary")).toBeVisible();
  const after = (await openDiff.boundingBox())!;
  expect(Math.abs(after.y - before.y)).toBeLessThan(1);
  await scope.locator("summary").click();
  await expect(scope).toHaveAttribute("open", "");
  await expect(scope.getByText(/Không đo độ bao phủ thực tế/)).toBeVisible();
  expect(
    await changes.evaluate((node) => node.scrollWidth <= node.clientWidth),
  ).toBe(true);
});

test("old id-only attempts show the task, distinguish stale checks and keep technical IDs collapsed", async ({
  page,
}) => {
  const { project, old_run } = await post(page, "/__test__/paged-project");
  await openProject(page, project, "progress");
  const pipeline = page.getByRole("region", { name: "Tiến độ công việc" });
  const trigger = (n: number) =>
    pipeline.getByRole("button", { name: "Task number " + n, exact: true });
  const dialog = page.getByRole("dialog");
  const summary = dialog.getByRole("region", { name: "Tóm tắt" });
  await trigger(108).click();
  await expect(
    summary.getByRole("heading", { name: "Task number 108" }),
  ).toBeVisible();
  await expect(summary).toContainText("Project Run · Run number 0");
  await expect(summary).toContainText("Chỉ kiểm tra");
  await expect(summary).toContainText("0/1 đạt");
  await expect(summary).toContainText("1 lệch SHA");
  await expect(dialog).toContainText("LỆCH SHA");
  await expect(summary).toContainText("0 file");
  await expect(summary).toContainText("Chưa rõ");
  const technical = dialog.getByText("Thông tin kỹ thuật", { exact: true });
  await expect(technical).toBeVisible();
  expect(await dialog.innerText()).not.toContain(old_run);
  await technical.click();
  expect(await dialog.innerText()).toContain(old_run);
  await page.keyboard.press("Escape");
  await trigger(109).click();
  await expect(summary).toContainText("1 lỗi");
  await expect(summary).not.toContainText("lệch SHA");
  await expect(summary.locator("details[open]")).toHaveCount(0);
  await dialog.getByRole("button", { name: "Đóng", exact: true }).click();
  await expect(trigger(109)).toBeFocused();
});

test("attempt usage excludes project totals and cache, reports assigned effort and handles a narrow dark or light dialog", async ({
  page,
}) => {
  const { project, attempt } = await post(page, "/__test__/metered-project");
  const root = "/api/projects/" + project;
  await page.route("**" + root + "/attempts/" + attempt, async (route) => {
    const response = await route.fetch();
    const detail = await response.json();
    await route.fulfill({
      response,
      json: {
        ...detail,
        started_at: 10,
        ended_at: 75,
        agent_role: "main",
        agent_profile: {
          model: "assigned",
          effort: "high",
          model_source: "task",
          effort_source: "task",
          role_source: "task",
          versions: { global: 1, project: 2 },
        },
      },
    });
  });
  const evidence = root + "/attempts/" + attempt + "/evidence";
  const artifact = "e".repeat(32);
  let reads = 0;
  let canRead = true;
  await page.route("**" + evidence, async (route) => {
    const response = await route.fetch();
    await route.fulfill({
      response,
      json: {
        ...(await response.json()),
        can_read: canRead,
        agent: {
          id: artifact,
          state: "available",
          trust: "agent",
          digest: "fixture",
          captured_at: 75,
          size: 10,
        },
      },
    });
  });
  await page.route("**" + evidence + "/" + artifact, (route) => {
    reads++;
    return route.fulfill({
      json: { digest: "fixture", text: "Đã kiểm tra [redacted]" },
    });
  });
  await openProject(page, project, "sessions");
  await page
    .getByRole("combobox", { name: "Giao diện", exact: true })
    .selectOption("system");
  await page
    .locator('[data-attempt-id="' + attempt + '"] .text-button')
    .first()
    .click();
  const dialog = page.getByRole("dialog");
  const summary = dialog.getByRole("region", { name: "Tóm tắt" });
  await expect(
    summary.getByRole("heading", { name: "Measured task" }),
  ).toBeVisible();
  for (const text of [
    "Budget test",
    "Main Agent",
    "1 phút 5 giây",
    "Mức suy luận đã giao · high",
    "Model ghi nhận · " + project,
    "1.100.000",
    "Đầy đủ",
    "2,25 USD",
    "Chưa kiểm tra",
    "Chưa có SHA",
  ])
    await expect(summary).toContainText(text);
  await expect(summary).not.toContainText("1.100.025");
  const report = summary.getByRole("button", { name: "Mở báo cáo agent" });
  await expect(report).toBeVisible();
  expect(reads).toBe(0);
  await report.click();
  await expect(summary.locator("pre")).toHaveText("Đã kiểm tra [redacted]");
  await expect(summary).toContainText("Chưa xác minh");
  await page.setViewportSize({ width: 320, height: 720 });
  for (const colorScheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme });
    await expect(dialog).toHaveCSS("color-scheme", colorScheme);
    await expect(dialog.getByRole("button", { name: "Logs" })).toBeInViewport();
    expect(
      await dialog.evaluate((el) => el.scrollWidth - el.clientWidth),
    ).toBeLessThanOrEqual(0);
  }
  await page.keyboard.press("Escape");
  canRead = false;
  await page
    .locator('[data-attempt-id="' + attempt + '"] .text-button')
    .first()
    .click();
  await expect(dialog).toContainText("Chỉ chủ dự án có thể xem nội dung");
  await expect(report).toHaveCount(0);
  await expect(dialog).not.toContainText("[redacted]");
  expect(reads).toBe(1);
});

test("late usage stays with its attempt, missing and partial usage remain distinct", async ({
  page,
}) => {
  const { project } = await post(page, "/__test__/paged-project");
  const root = "/api/projects/" + project;
  await page.route(
    new RegExp(root + "/attempts/[a-f0-9]{32}$"),
    async (route) => {
      const response = await route.fetch();
      await route.fulfill({
        response,
        json: { ...(await response.json()), runtime: "codex" },
      });
    },
  );
  let release!: () => void;
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  let first = "";
  let partial = false;
  await page.route("**" + root + "/usage?attempt_id=*", async (route) => {
    const id = new URL(route.request().url()).searchParams.get("attempt_id")!;
    first ||= id;
    const response = await route.fetch();
    const usage = await response.json();
    if (id === first) await held;
    if (id !== first && !partial)
      return route.fulfill({ response, json: usage });
    await route.fulfill({
      response,
      json: {
        ...usage,
        available: true,
        coverage: "partial",
        requests: 2,
        measured_requests: 1,
        missing_usage: 1,
        input_tokens: id === first ? 9999 : 500,
        output_tokens: 21,
        reasoning_tokens: 20,
        cached_tokens: 250,
      },
    });
  });
  await openProject(page, project, "progress");
  const open = (n: number) =>
    page
      .getByRole("region", { name: "Tiến độ công việc" })
      .getByRole("button", { name: "Task number " + n, exact: true })
      .click();
  const dialog = page.getByRole("dialog");
  const summary = dialog.getByRole("region", { name: "Tóm tắt" });
  const pending = page.waitForRequest("**" + root + "/usage?attempt_id=*");
  await open(109);
  const request = await pending;
  try {
    await page.keyboard.press("Escape");
    await open(108);
    await expect(summary).toContainText("Chưa có số đo");
    release();
    await request.response();
    await expect(summary).toContainText("Task number 108");
    await expect(summary).not.toContainText("10.020");
  } finally {
    release();
  }
  await page.keyboard.press("Escape");
  partial = true;
  await open(108);
  await expect(summary).toContainText("521");
  await expect(summary).toContainText("Một phần · 1/2");
});
