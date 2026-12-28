import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

test("desktop preferences, scoped task search and live preview navigation", async ({
  page,
}, info) => {
  const headers = { "x-factory-request": "1" };
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.emulateMedia({ colorScheme: "light" });
  await page.goto("/");
  await expect(page.locator("html")).toHaveCSS("color-scheme", "dark");
  await page.screenshot({ path: info.outputPath("login.png") });
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const project = await (
    await page.request.post("/__test__/paged-project", { headers })
  ).json();
  await page.goto("/?desktop#/tasks");
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(project.project);
  const board = page.locator(".task-board");
  await expect(
    board.getByText("Task number 111", { exact: true }),
  ).toBeVisible();
  const views = page.getByRole("region", { name: "Cửa sổ xem nhanh" });
  await expect(views.getByRole("link")).toHaveCount(3);
  const layout = page.getByRole("button", { name: "Bảng Kanban", exact: true });
  await expect(layout).toHaveAttribute("aria-pressed", "true");
  const theme = page.getByRole("combobox", { name: "Giao diện", exact: true });
  for (const width of [1440, 1175, 1024, 768, 390, 320]) {
    await page.setViewportSize({ width, height: 900 });
    await expect(
      page.getByRole("button", { name: "Chuyển nhanh" }),
    ).toBeInViewport();
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBeLessThanOrEqual(width);
    await page.screenshot({ path: info.outputPath("tasks-" + width + ".png") });
  }
  await page.setViewportSize({ width: 1440, height: 900 });
  for (const mode of ["light", "dark"] as const) {
    await theme.selectOption(mode);
    await expect(page.locator("html")).toHaveCSS("color-scheme", mode);
    const scan = await new AxeBuilder({ page }).analyze();
    expect(
      scan.violations.map((v) => [
        v.id,
        v.nodes.map((n) => [n.target, n.failureSummary]),
      ]),
    ).toEqual([]);
  }
  await views.getByRole("link", { name: /Nhánh Git/ }).click();
  await expect(page).toHaveURL(/#\/git$/);
  await page.keyboard.press("Meta+k");
  const palette = page.getByRole("dialog", { name: "Chuyển nhanh" });
  await palette
    .getByRole("combobox")
    .fill("#" + project.old_task.slice(0, 8).toUpperCase());
  await expect(
    palette.getByRole("option", { name: /Task number 0/ }),
  ).toBeVisible();
  await page.keyboard.press("Enter");
  const details = page.getByRole("dialog", {
    name: "Công việc " + project.old_task.slice(0, 8),
  });
  await expect(details).toContainText("Test out-of-page dependencies");
  await expect(details).toContainText("Đã nghiệm thu");
  await page.keyboard.press("Escape");
  await expect(details).toHaveCount(0);
  await expect(board.locator(".board-card")).toHaveCount(1);
  await page.getByRole("button", { name: "Xóa tìm kiếm" }).click();
  await expect(
    board.getByText("Task number 111", { exact: true }),
  ).toBeVisible();
  const list = page.getByRole("button", { name: "Danh sách", exact: true });
  await list.click();
  await expect(page.locator(".task-table")).toBeVisible();
  await page.reload();
  await expect(list).toHaveAttribute("aria-pressed", "true");
  await layout.click();
  await expect(board).toBeVisible();
});

test("Kanban runs a baseline and requires a human decision for the matching revision", async ({
  page,
}, info) => {
  const headers = { "x-factory-request": "1" };
  await page.setViewportSize({ width: 1280, height: 900 });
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
        name: "Agensh · Kiểm thử Kanban",
        repository: repository_root + "/fixture",
        checks: [["python3", "-c", "print('ready')"]],
      },
    })
  ).json();
  const root = "/api/projects/" + project.id;
  await page.goto("/#/tasks");
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(project.id);
  const lanes = page.getByRole("region", { name: "Bảng Kanban", exact: true });
  const title = "Kiểm tra cấu hình trước khi bàn giao";
  const search = page.getByRole("searchbox", { name: /Tìm công việc/ });
  await search.fill("nothing");
  await search.press("Enter");
  await expect(
    page.getByText("Không tìm thấy công việc phù hợp"),
  ).toBeVisible();
  await page
    .getByRole("button", { name: "Tạo công việc", exact: true })
    .click();
  const form = page.getByRole("dialog", { name: "Tạo công việc" });
  await form.getByLabel("Tiêu đề", { exact: true }).fill(title);
  await form
    .getByLabel("Tiêu chí nghiệm thu")
    .fill("Lệnh kiểm tra trả về mã thoát 0.");
  await form.getByRole("button", { name: "Lưu công việc" }).click();
  await expect(search).toHaveValue("");
  const lane = (key: string) => lanes.locator('[data-lane="' + key + '"]');
  const face = (key: string) =>
    lane(key).locator(".board-face").filter({ hasText: title });
  await face("waiting").click();
  const card = page.getByRole("dialog", { name: /^Công việc / });
  await expect(card).toContainText("Lệnh kiểm tra trả về mã thoát 0.");
  await page.keyboard.press("Escape");
  await expect(face("waiting")).toBeFocused();
  await lane("waiting")
    .locator(".board-grip")
    .dragTo(lane("active"), { timeout: 4000 });
  await expect(card).toBeVisible();
  expect(await (await page.request.get(root + "/attempts")).json()).toEqual([]);
  await card.getByRole("button", { name: "Kiểm tra baseline" }).click();
  await expect(card).toHaveCount(0);
  await expect(face("review")).toBeVisible({ timeout: 20_000 });
  await expect(face("review").locator('[role="meter"]')).toHaveAttribute(
    "aria-valuenow",
    "1",
  );
  await lane("review").locator(".board-grip").dragTo(lane("done"));
  await expect(card).toContainText("Chờ nghiệm thu");
  await expect(face("done")).toHaveCount(0);
  await card.getByRole("button", { name: "Xem attempt" }).click();
  const review = page.getByRole("dialog");
  await expect(review).toContainText("PASS");
  await review
    .getByLabel("Lý do nghiệm thu")
    .fill("Đã đối chiếu kết quả kiểm tra trên đúng revision.");
  await review.getByRole("button", { name: "Nghiệm thu revision" }).click();
  await expect(review).toHaveCount(0);
  await expect(face("done")).toBeVisible();
  const previews = page.getByRole("region", { name: "Cửa sổ xem nhanh" });
  await expect(previews).toContainText("1 / 1 đã nghiệm thu");
  await expect(previews).toContainText("Chưa có bản sửa trên trang");
  await page.reload();
  await expect(face("done")).toBeVisible();
  await expect(previews).toContainText("1 / 1 đã nghiệm thu");
  await page.screenshot({ path: info.outputPath("board-approved.png") });
  const attempts = await (await page.request.get(root + "/attempts")).json();
  expect(attempts).toHaveLength(1);
});

test("dispatching one card keeps other confirmations open until the worker request finishes", async ({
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
  const project = await (
    await page.request.post("/api/projects", {
      headers,
      data: {
        name: "Kanban · Hai lệnh",
        repository: repository_root + "/fixture",
        checks: [["python3", "-V"]],
      },
    })
  ).json();
  const root = "/api/projects/" + project.id;
  for (const title of ["First task", "Second task"]) {
    expect(
      (
        await page.request.post(root + "/tasks", {
          headers,
          data: { title, criteria: "Check process status." },
        })
      ).ok(),
    ).toBeTruthy();
  }
  await page.goto("/#/tasks");
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(project.id);
  let release!: () => void;
  const suspended = new Promise<void>((resolve) => {
    release = resolve;
  });
  let writes = 0;
  await page.route("**" + root + "/tasks/*/dispatch", async (route) => {
    if (++writes === 1) await suspended;
    await route.continue();
  });
  const face = (title: string) =>
    page.locator(".board-face").filter({ hasText: title });
  const details = page.getByRole("dialog", { name: /^Công việc / });
  const submit = details.getByRole("button", { name: "Kiểm tra baseline" });
  try {
    await face("First task").click();
    await submit.click();
    await expect.poll(() => writes).toBe(1);
    await face("Second task").click();
    await expect(details).toContainText("Second task");
    await expect(submit).toBeDisabled();
    await expect(details.locator(".dispatch")).toBeDisabled();
  } finally {
    release();
  }
  await expect(submit).toBeEnabled({ timeout: 15_000 });
  await submit.click();
  await expect.poll(() => writes).toBe(2);
  await expect(details).toHaveCount(0);
});

test("quick actions retain the selected run, show the GitHub target and require a verified base", async ({
  page,
}, info) => {
  const headers = { "x-factory-request": "1" };
  const send = async (path: string, data: object, method = "POST") => {
    const response = await page.request.fetch("/api" + path, {
      headers,
      method,
      data,
    });
    expect(response.ok()).toBeTruthy();
    return response.json();
  };
  await page.setViewportSize({ width: 1440, height: 920 });
  await send("/login", {
    username: "operator",
    password: "browser-tests-only-123",
  });
  const { repository_root } = await (
    await page.request.get("/api/system")
  ).json();
  const project = await send("/projects", {
    name: "Agensh · Đích bàn giao",
    repository: repository_root + "/github-source",
    checks: [["python3", "-V"]],
    require_pr: true,
  });
  const root = "/projects/" + project.id;
  await send(root + "/members/alice", { role: "owner" }, "PUT");
  await send(
    root + "/github",
    {
      config: {
        repo: "demo/widgets",
        remote: "origin",
        draft_pr: true,
        required_checks: [],
      },
    },
    "PUT",
  );
  const run = await send(root + "/runs", {
    name: "Kiểm tra PR",
    runtime: "codex",
    delivery: "github",
  });
  const task = await send(root + "/tasks", {
    title: "Xác minh nhánh Git",
    criteria: "Bàn giao chính xác commit đã xem.",
  });
  await page.goto("/#/tasks");
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(project.id);
  const runs = page
    .getByRole("region", { name: "Project Run" })
    .getByRole("combobox");
  await runs.selectOption(run.id);
  const windows = page.getByRole("region", { name: "Cửa sổ xem nhanh" });
  await expect(windows).toContainText("0 / 0 đã nghiệm thu");
  await expect(page.locator(".context-progress")).toContainText("0 / 0");
  await page.getByRole("link", { name: "Help", exact: true }).click();
  await expect(page).toHaveURL(/#\/help$/);
  const endpoint = "/api" + root + "/readiness?run_id=" + run.id;
  let available = false;
  await page.route(
    (url) => url.pathname + url.search === endpoint,
    (route) =>
      available
        ? route.continue()
        : route.fulfill({ status: 503, json: { detail: "Mirror busy" } }),
  );
  await page.keyboard.press("Meta+k");
  const menu = page.getByRole("dialog", { name: "Chuyển nhanh" });
  await menu.getByRole("combobox").fill("#" + task.id.slice(0, 8));
  await menu.getByRole("option", { name: /Xác minh nhánh Git/ }).click();
  const sheet = page.getByRole("dialog", { name: /^Công việc / });
  const action = sheet.getByRole("button", { name: /Giao vào run/ });
  await expect(sheet).toContainText("Kiểm tra PR");
  await expect(sheet).toContainText("demo/widgets");
  await expect(sheet).toContainText("Chưa đối chiếu được Git");
  await expect(action).toBeDisabled();
  expect(
    await (await page.request.get("/api" + root + "/attempts")).json(),
  ).toEqual([]);
  available = true;
  const ready = page.waitForResponse(
    (response) => response.url().endsWith(endpoint) && response.ok(),
  );
  await sheet.getByRole("button", { name: "Thử lại", exact: true }).click();
  const { git } = await (await ready).json();
  await expect(sheet).toContainText(git.mirror_sha.slice(0, 8));
  await expect(action).toBeEnabled();
  for (const width of [320, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    expect(
      await sheet.evaluate((el) => el.scrollWidth <= el.clientWidth + 1),
    ).toBeTruthy();
    await page.screenshot({
      path: info.outputPath("github-task-" + width + ".png"),
    });
  }
  const scan = await new AxeBuilder({ page }).include(".task-sheet").analyze();
  expect(
    scan.violations.map((v) => [v.id, v.nodes.map((n) => n.target)]),
  ).toEqual([]);
  // The run is deliberately left unstarted. Only an idempotent queue receipt is expected.
  const post = page.waitForResponse((r) =>
    r.url().endsWith("/tasks/" + task.id + "/dispatch"),
  );
  await action.click();
  const receipt = await post;
  expect(receipt.request().postDataJSON()).toMatchObject({
    run_id: run.id,
    expected_base_sha: git.mirror_sha,
  });
  expect(receipt.ok()).toBeTruthy();
  expect(await receipt.json()).toMatchObject({
    base_sha: git.mirror_sha,
    run_id: run.id,
    status: "queued",
  });
});

test("a legacy done flag without an accepted attempt stays out of completed cards", async ({
  page,
}) => {
  const headers = { "x-factory-request": "1" };
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const { project } = await (
    await page.request.post("/__test__/paged-project", { headers })
  ).json();
  await page.route(
    "**/projects/" + project + "/tasks/page?*",
    async (route) => {
      const response = await route.fetch();
      const pageData = await response.json();
      // Emulate an old done record with no receipt. The status alone is not proof.
      const first = pageData.items[0];
      first.status = "done";
      first.delivery = null;
      first.accepted_attempt_id = null;
      await route.fulfill({ response, json: pageData });
    },
  );
  await page.goto("/#/tasks");
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(project);
  const card = page
    .locator(".board-card")
    .filter({ hasText: "Task number 111" });
  await expect(card).toContainText("Thiếu bằng chứng");
  await expect(page.locator('[data-lane="done"] .board-card')).toHaveCount(0);
  await card.locator(".board-face").click();
  const details = page.getByRole("dialog");
  await expect(details).toContainText("Thiếu bằng chứng");
  await expect(
    details.getByRole("button", {
      name: /Nghiệm thu|Kiểm tra baseline|Giao Codex/,
    }),
  ).toHaveCount(0);
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Danh sách", exact: true }).click();
  await expect(
    page.getByRole("row").filter({ hasText: "Task number 111" }),
  ).toContainText("Thiếu bằng chứng");
});
