import { expect, test, type Page } from "@playwright/test";

async function waitForHandoff(page: Page, project: string, child: string) {
  // HTTP 202 precedes the work. A retry (including its follow-up Tester)
  // can still occupy the same worker slots needed by the next fixture.
  await expect
    .poll(
      async () => {
        const response = await page.request.get(
          `/api/projects/${project}/attempts`,
        );
        expect(response.ok()).toBeTruthy();
        const attempts: { id: string; status: string }[] =
          await response.json();
        return (
          attempts.some((a) => a.id === child) &&
          !attempts.some((a) =>
            ["queued", "running", "unknown"].includes(a.status),
          )
        );
      },
      { timeout: 20000 },
    )
    .toBe(true);
}

test("operator can configure independent verification, setup and automatic timing", async ({
  page,
}) => {
  const headers = { "x-factory-request": "1" };
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const system = await (await page.request.get("/api/system")).json();
  const name = "Workspace " + Date.now();
  await page.goto("/");
  await page.getByRole("button", { name: "Kết nối dự án" }).first().click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Tên dự án").fill(name);
  await dialog
    .getByLabel("Đường dẫn repository")
    .fill(system.repository_root + "/fixture");
  await dialog.getByLabel("Acceptance commands").fill('[["python3","-V"]]');
  await dialog.getByLabel("Lệnh chuẩn bị").fill('[["python3","-V"]]');
  await dialog.getByRole("button", { name: "Kết nối dự án" }).click();
  await expect(dialog).not.toBeVisible();
  const project = (await (await page.request.get("/api/projects")).json()).find(
    (p: { name: string }) => p.name === name,
  );
  expect(project.setup).toEqual([["python3", "-V"]]);
  await page.getByRole("button", { name: /Tạo run/ }).click();
  await dialog.getByLabel("Tên run").fill(name);
  const workflow = dialog.getByRole("combobox", {
    name: "Quy trình",
    exact: true,
  });
  await expect(workflow).toHaveValue("integrated");
  const recover = dialog.getByRole("checkbox", { name: /Tự phục hồi/ });
  await expect(recover).toBeChecked();
  await expect(dialog).toContainText("chưa nhận lệnh");
  await recover.uncheck();
  await expect(recover).not.toBeChecked();
  await recover.check();
  await expect(dialog).toContainText("duyệt cuối");
  await expect(dialog).toContainText("1 lệnh chuẩn bị");
  await expect(
    dialog.getByRole("spinbutton", { name: /Timeout/ }),
  ).toHaveAttribute("placeholder", /1800/);
  await workflow.selectOption("parallel");
  await expect(dialog).toContainText("ít nhất 2 worker");
  await expect(dialog).toContainText("một lần duyệt cuối");
  await workflow.selectOption("verified");
  const delivery = dialog.getByRole("combobox", {
    name: "Bàn giao",
    exact: true,
  });
  await delivery.selectOption("gitea");
  await expect(dialog).toContainText("không tự giao lại lệnh Gitea");
  await expect(workflow).toHaveValue("verified");
  await expect(dialog).toContainText("Một chủ dự án khác phải duyệt PR");
  await delivery.selectOption("local");
  await expect(workflow).toHaveValue("verified");
  await dialog
    .getByRole("combobox", { name: "Runtime", exact: true })
    .selectOption("checks");
  await expect(workflow).toHaveCount(0);
  await dialog
    .getByRole("combobox", { name: "Runtime", exact: true })
    .selectOption("codex");
  await expect(workflow).toHaveValue("verified");
  await dialog.getByRole("button", { name: "Tạo run", exact: true }).click();
  await expect(dialog).not.toBeVisible();
  const runs = await (
    await page.request.get("/api/projects/" + project.id + "/runs")
  ).json();
  expect(runs).toHaveLength(1);
  expect(runs[0]).toMatchObject({
    setup: project.setup,
    auto_recover: true,
    workflow: "verified",
    timeout: 1800,
    duration: 21600,
  });
  await expect(
    page.getByText("Tester độc lập · Duyệt từng việc", { exact: true }),
  ).toBeVisible();
  await expect(page.getByText("Tự phục hồi", { exact: true })).toBeVisible();
});

test("a blocked Tester handoff keeps the checked commit and resumes only Tester", async ({
  page,
  browser,
}) => {
  test.skip(process.env.FACTORY_LIVE_CODEX === "1", "Uses the disposable CLI");
  const headers = { "x-factory-request": "1" };
  const login = await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  expect(login.ok()).toBeTruthy();
  const fixture = await page.request.post("/__test__/tester-handoff", {
    headers,
  });
  expect(fixture.ok()).toBeTruthy();
  const { project, attempt, head } = await fixture.json();
  const membership = `/api/projects/${project}/members/member`;
  const grant = (role: string) =>
    page.request.put(membership, {
      headers,
      data: { role },
    });

  await page.goto("/#/tasks");
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(project);
  await page.getByRole("button", { name: "Danh sách", exact: true }).click();
  const row = page.getByRole("row").filter({ hasText: "Blocked Tester" });
  await expect(row.getByText("Chờ Tester", { exact: true })).toBeVisible();
  await expect(row).toContainText("Kiểm thử đã đạt");
  await expect(row.locator("code")).toHaveAttribute("title", head);
  await expect(
    row.getByRole("button", { name: /Giao Codex|Kiểm tra baseline/ }),
  ).toHaveCount(0);
  const rejected = page
    .getByRole("row")
    .filter({ hasText: "Rejected delivery" });
  await expect(
    rejected.getByText("Yêu cầu sửa", { exact: true }),
  ).toBeVisible();
  const failed = page.getByRole("row").filter({ hasText: "Failed Developer" });
  await expect(failed.getByText("Thất bại", { exact: true })).toBeVisible();
  await expect(
    failed.getByRole("button", { name: /Giao Codex/ }),
  ).toBeVisible();

  const retryPath = `/api/projects/${project}/attempts/${attempt}/retry`;
  const mutations: string[] = [];
  page.on("request", (request) => {
    if (
      request.method() === "POST" &&
      /\/(retry|dispatch)$/.test(request.url())
    )
      mutations.push(request.url());
  });
  const openTester = { name: "Tiếp tục bước Tester", exact: true };
  const confirmTester = { name: "Chạy Tester trên commit đã lưu · Dùng token" };
  await row.getByRole("button", openTester).press("Enter");
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByText("Chờ Tester", { exact: true })).toBeVisible();
  await expect(dialog).toContainText("Kiểm thử đã đạt trên commit này");
  await expect(dialog.getByRole("button", confirmTester)).toBeEnabled();
  await dialog.getByText("Chẩn đoán bước Tester", { exact: true }).click();
  await expect(dialog).toContainText(
    "The assigned model is disabled in Factory",
  );
  const fresh = dialog.getByRole("checkbox", {
    name: "Làm lại từ nhánh gốc bằng Developer",
  });
  await expect(fresh).not.toBeChecked();
  await fresh.check();
  await expect(
    dialog.getByRole("button", { name: "Làm lại từ nhánh gốc · Dùng token" }),
  ).toBeVisible();
  await expect(dialog.getByRole("button", confirmTester)).toHaveCount(0);
  await fresh.uncheck();
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await expect(row.getByRole("button", openTester)).toBeFocused();
  expect(mutations).toEqual([]);

  for (const [title, reason] of [
    ["Paused Tester run", "Run nguồn đang tạm dừng."],
    ["Failed Tester run", "Run nguồn đã thất bại."],
  ]) {
    const blocked = page.getByRole("row").filter({ hasText: title });
    await expect(blocked).toContainText(reason);
    await expect(blocked.getByRole("button", openTester)).toHaveCount(0);
    await blocked
      .getByRole("button", { name: "Xem tình trạng Tester" })
      .click();
    await expect(dialog).toContainText(reason);
    await expect(
      dialog.getByRole("button", { name: /Dùng token/ }),
    ).toHaveCount(0);
    await page.keyboard.press("Escape");
    await expect(dialog).toHaveCount(0);
  }
  expect(mutations).toEqual([]);

  const other = await browser.newContext({
    baseURL: new URL(page.url()).origin,
  });
  try {
    expect((await grant("viewer")).ok()).toBeTruthy();
    const member = await other.newPage();
    const login = await member.request.post("/api/login", {
      headers,
      data: { username: "member", password: "browser-member-only-123" },
    });
    expect(login.ok()).toBeTruthy();
    await member.goto("/#/tasks");
    await member
      .getByRole("button", { name: "Danh sách", exact: true })
      .click();
    const memberRow = member
      .getByRole("row")
      .filter({ hasText: "Blocked Tester" });
    const memberDialog = member.getByRole("dialog");
    await expect(
      memberRow.getByText("Chờ Tester", { exact: true }),
    ).toBeVisible();
    await expect(memberRow.getByRole("button", openTester)).toHaveCount(0);
    await memberRow.getByRole("button", { name: "Xem attempt" }).click();
    await expect(memberDialog.getByText("Tester chưa khởi động")).toBeVisible();
    await expect(memberDialog.getByText("Chẩn đoán bước Tester")).toHaveCount(
      0,
    );
    await expect(memberDialog).not.toContainText("disabled in Factory");
    await expect(
      memberDialog.getByRole("button", { name: /Dùng token/ }),
    ).toHaveCount(0);

    expect((await grant("operator")).ok()).toBeTruthy();
    await member.reload();
    await memberRow.getByRole("button", openTester).click();
    await member.route(
      `**${retryPath}`,
      (route) =>
        route.fulfill({
          status: 409,
          json: { detail: "Private provider diagnostic" },
        }),
      { times: 1 },
    );
    await memberDialog.getByRole("button", confirmTester).click();
    await expect(
      memberDialog.getByText(/Factory vẫn giữ commit đã kiểm thử/),
    ).toBeVisible();
    await expect(memberDialog).not.toContainText("Private provider diagnostic");
    const recovered = member.waitForResponse(
      (response) =>
        response.url().endsWith(retryPath) &&
        response.request().method() === "POST",
    );
    await memberDialog.getByRole("button", confirmTester).click();
    const response = await recovered;
    expect(response.status()).toBe(202);
    expect(response.request().postDataJSON()).toMatchObject({
      version: 4,
      fresh: false,
    });
    const child = await response.json();
    expect(child).toMatchObject({
      agent_role: "tester",
      flow: { kind: "qa", source_id: attempt, head_sha: head },
    });
    await expect(
      memberDialog.getByRole("heading", {
        name: `Attempt ${child.id.slice(0, 8)}`,
      }),
    ).toBeVisible();
    await expect(
      memberDialog.getByText("Kiểm thử độc lập", { exact: true }),
    ).toBeVisible();
    await expect(memberDialog).not.toContainText("Phiên bản công việc đã đổi");
    await waitForHandoff(page, project, child.id);
  } finally {
    await other.close();
    expect(
      (await page.request.delete(membership, { headers })).ok(),
    ).toBeTruthy();
  }
});

test("a stopped Tester run can restart from the base branch in a new run", async ({
  page,
}) => {
  await restartInNewRun(page, false);
});

test("a Tester interrupted after reporting pass still requires Tester in the new run", async ({
  page,
}) => {
  await restartInNewRun(page, true);
});

async function restartInNewRun(page: Page, afterVerdict: boolean) {
  const headers = { "x-factory-request": "1" };
  const login = await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  expect(login.ok()).toBeTruthy();
  const fixture = await page.request.post(
    "/__test__/tester-handoff" +
      (afterVerdict ? "?interruption=session-cancelled&verdict=pass" : ""),
    { headers },
  );
  expect(fixture.ok()).toBeTruthy();
  const { project, attempt, head } = await fixture.json();
  const root = `/api/projects/${project}`;
  const attemptPath = `${root}/attempts/${attempt}`;
  const author = await (await page.request.get(attemptPath)).json();
  const replacement = await page.request.post(root + "/runs", {
    headers,
    data: { name: "Run làm lại", runtime: "codex", workflow: "verified" },
  });
  expect(replacement.status()).toBe(201);
  const run = await replacement.json();
  const manual = await page.request.post(root + "/runs", {
    headers,
    data: { name: "Run thủ công", runtime: "codex", workflow: "manual" },
  });
  expect(manual.status()).toBe(201);
  const manualRun = await manual.json();

  await page.goto("/#/tasks");
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(project);
  const runs = page.getByRole("combobox", { name: "Project Run" });
  await page.getByRole("button", { name: "Danh sách", exact: true }).click();
  const row = page.getByRole("row").filter({ hasText: "Blocked Tester" });
  const restart = row.getByRole("button", {
    name: "Làm lại từ nhánh gốc",
    exact: true,
  });
  const dialog = page.getByRole("dialog");
  const confirm = dialog.getByRole("button", {
    name: "Làm lại từ nhánh gốc · Dùng token",
  });

  await runs.selectOption(run.id);
  await expect(
    row.getByRole("button", { name: "Tiếp tục bước Tester" }),
  ).toBeVisible();
  await expect(restart).toHaveCount(0);
  await runs.selectOption(author.run_id);
  await page.getByRole("button", { name: "Stop run", exact: true }).click();
  await expect(page.locator(".run-facts .badge")).toHaveText("Đã dừng", {
    timeout: 20000,
  });
  const stopped = await (await page.request.get(attemptPath)).json();
  expect(stopped).toMatchObject({
    retry_stage: "qa",
    command: { retry_version: null },
  });
  const viewStatus = row.getByRole("button", {
    name: "Xem tình trạng Tester",
  });
  await viewStatus.click();
  await expect(dialog).toContainText("Run cũ đã dừng hẳn");
  await expect(dialog.getByRole("button", { name: /Dùng token/ })).toHaveCount(
    0,
  );
  await page.keyboard.press("Escape");

  await runs.selectOption(manualRun.id);
  await expect(restart).toHaveCount(0);
  await expect(
    row.getByRole("button", { name: /Giao Codex|Kiểm tra baseline/ }),
  ).toHaveCount(0);
  await viewStatus.click();
  await expect(dialog).toContainText("chọn một run có Tester bắt buộc");
  await expect(confirm).toHaveCount(0);
  await page.keyboard.press("Escape");

  await runs.selectOption(run.id);
  await expect(row.getByText("Chờ Tester", { exact: true })).toBeVisible();
  const mutations: string[] = [];
  page.on("request", (request) => {
    if (
      request.method() === "POST" &&
      /\/(retry|dispatch)$/.test(request.url())
    )
      mutations.push(new URL(request.url()).pathname);
  });
  await restart.press("Enter");
  await expect(dialog).toContainText("Kiểm thử đã đạt trên commit này");
  await expect(dialog).toContainText(
    "Developer từ nhánh gốc trong run “Run làm lại”",
  );
  await expect(dialog.getByRole("button", { name: /Chạy Tester/ })).toHaveCount(
    0,
  );
  await expect(confirm).toBeEnabled();
  expect(mutations).toEqual([]);

  const dispatchPath = `${root}/tasks/${author.task_id}/dispatch`;
  const dispatched = page.waitForResponse(
    (response) =>
      response.url().endsWith(dispatchPath) &&
      response.request().method() === "POST",
  );
  await confirm.click();
  const response = await dispatched;
  expect(response.status()).toBe(202);
  expect(mutations).toEqual([dispatchPath]);
  expect(response.request().postDataJSON()).toMatchObject({
    version: afterVerdict ? 7 : 4,
    runtime: "codex",
    run_id: run.id,
  });
  const child = await response.json();
  expect(child).toMatchObject({
    agent_role: "developer",
    flow: null,
    run_id: run.id,
    independent_qa: true,
  });
  await expect(
    dialog.getByRole("heading", { name: `Attempt ${child.id.slice(0, 8)}` }),
  ).toBeVisible();
  const saved = await (await page.request.get(attemptPath)).json();
  expect(saved).toMatchObject(
    afterVerdict
      ? { status: "cancelled", flow: { verdict: "pass", head_sha: head } }
      : { status: "tested", head_sha: head },
  );
}

for (const [interruption, edited, verdict] of [
  ["queued", false],
  ["queued", true],
  ["claimed", false],
  ["claimed", true],
  ["failed", false],
  ["failed", true],
  ["session-failed", false],
  ["session-failed", true],
  ["session-cancelled", false],
  ["session-cancelled", true],
  ["session-cancelled", false, "pass"],
  ["session-cancelled", true, "pass"],
  ["session-failed", false, "inconclusive"],
  ["session-failed", true, "inconclusive"],
  ["recovered", false],
  ["recovered", true],
  ["session-question", false],
  ["session-question", true],
] as const) {
  test(`an interrupted Tester (${interruption}${verdict ? `, ${verdict}` : ""}) offers ${edited ? "a fresh start after editing" : "Tester-only continuation"}`, async ({
    page,
  }) => {
    test.skip(
      process.env.FACTORY_LIVE_CODEX === "1",
      "Uses the disposable CLI",
    );
    const headers = { "x-factory-request": "1" };
    const login = await page.request.post("/api/login", {
      headers,
      data: { username: "operator", password: "browser-tests-only-123" },
    });
    expect(login.ok()).toBeTruthy();
    const fixture = await page.request.post(
      `/__test__/tester-handoff?interruption=${interruption}${verdict ? `&verdict=${verdict}` : ""}`,
      { headers },
    );
    expect(fixture.ok()).toBeTruthy();
    const { project, attempt, head } = await fixture.json();
    const path = `/api/projects/${project}/attempts/${attempt}`;
    if (interruption === "session-question") {
      const closed = await page.request.post(path + "/cancel", { headers });
      expect(closed.ok()).toBeTruthy();
    }
    const saved = await (await page.request.get(path)).json();
    expect(saved).toMatchObject({
      status:
        interruption.endsWith("failed") || interruption === "recovered"
          ? "failed"
          : "cancelled",
      started_at: interruption === "queued" ? null : expect.any(Number),
      native_session: interruption.startsWith("session-")
        ? expect.any(String)
        : null,
      head_sha: null,
      flow: { kind: "qa", head_sha: head },
    });
    if (verdict) expect(saved.flow.verdict).toBe(verdict);

    await page.goto("/#/tasks");
    await page
      .getByRole("combobox", { name: "Chọn dự án" })
      .selectOption(project);
    await page
      .getByRole("combobox", { name: "Lọc trạng thái task" })
      .selectOption(saved.status);
    await page.getByRole("button", { name: "Danh sách", exact: true }).click();
    const row = page.getByRole("row").filter({ hasText: "Blocked Tester" });
    await expect(row.getByText("Chờ Tester", { exact: true })).toBeVisible();
    await expect(row).toContainText("Kiểm thử đã đạt");
    await expect(row.locator("code")).toHaveAttribute("title", head);
    await expect(
      row.getByRole("button", { name: /Giao Codex|Kiểm tra baseline/ }),
    ).toHaveCount(0);
    const edit = row.getByRole("button", { name: "Sửa công việc" });
    await expect(edit).toBeEnabled();
    const dialog = page.getByRole("dialog");

    if (edited) {
      await edit.click();
      await expect(dialog).toHaveAccessibleName("Chỉnh sửa công việc");
      await dialog
        .getByLabel("Tiêu chí nghiệm thu")
        .fill("Updated acceptance criteria");
      await dialog.getByRole("button", { name: "Lưu công việc" }).click();
      await expect(dialog).toHaveCount(0);
      await expect(row).toContainText("Phiên bản công việc đã đổi");
      await expect(row).toContainText("Cần làm lại từ nhánh gốc");
      await expect(
        row.getByRole("button", { name: /Tiếp tục bước Tester|Giao Codex/ }),
      ).toHaveCount(0);
    }

    const mutations: string[] = [];
    page.on("request", (request) => {
      if (
        request.method() === "POST" &&
        /\/(retry|dispatch)$/.test(request.url())
      )
        mutations.push(new URL(request.url()).pathname);
    });
    await row
      .getByRole("button", {
        name: edited ? "Làm lại từ nhánh gốc" : "Tiếp tục bước Tester",
        exact: true,
      })
      .click();
    const handoff = dialog.getByRole("region", { name: "Bước Tester" });
    await expect(handoff.getByRole("heading")).toHaveText(
      interruption.startsWith("session-")
        ? "Tester chưa hoàn tất"
        : "Tester chưa khởi động",
    );
    await expect(handoff).toContainText("Kiểm thử đã đạt trên commit này");
    if (verdict === "pass") {
      await expect(handoff).toContainText(
        "Runner chưa hoàn tất kiểm tra lại commit.",
      );
    }
    await expect(handoff.locator("code")).toHaveAttribute("title", head);
    const resume = dialog.getByRole("button", {
      name: "Chạy Tester trên commit đã lưu · Dùng token",
    });
    if (edited) {
      await expect(handoff).toContainText("Phiên bản công việc đã đổi");
      await expect(resume).toHaveCount(0);
      await expect(
        dialog.getByRole("button", { name: /Dùng token/ }),
      ).toHaveCount(0);
      await dialog
        .getByRole("checkbox", { name: "Làm lại từ nhánh gốc bằng Developer" })
        .check();
    }
    const confirm = edited
      ? dialog.getByRole("button", {
          name: "Làm lại từ nhánh gốc · Dùng token",
        })
      : resume;
    await expect(confirm).toBeEnabled();
    expect(mutations).toEqual([]);
    const retried = page.waitForResponse(
      (response) =>
        response.url().endsWith(path + "/retry") &&
        response.request().method() === "POST",
    );
    await confirm.click();
    const response = await retried;
    expect(response.status()).toBe(202);
    expect(mutations).toEqual([path + "/retry"]);
    expect(response.request().postDataJSON()).toMatchObject({ fresh: edited });
    const child = await response.json();
    expect(child).toMatchObject(
      edited
        ? { agent_role: "developer", flow: null }
        : {
            agent_role: "tester",
            flow: {
              kind: "qa",
              source_id: saved.flow.source_id,
              head_sha: head,
            },
          },
    );
    await waitForHandoff(page, project, child.id);
  });
}
