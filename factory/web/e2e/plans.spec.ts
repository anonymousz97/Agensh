import { expect, test, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

async function openProject(page: Page, name: string) {
  const headers = { "x-factory-request": "1" };
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const { repository_root } = await (
    await page.request.get("/api/system")
  ).json();
  const p = await (
    await page.request.post("/api/projects", {
      headers,
      data: {
        name,
        repository: repository_root + "/fixture",
        checks: [["python3", "-V"]],
      },
    })
  ).json();
  const root = "/api/projects/" + p.id;
  const run = await (
    await page.request.post(root + "/runs", {
      headers,
      data: { name: "Analysis draft", runtime: "codex" },
    })
  ).json();
  await page.goto("/#/tasks");
  await page.getByRole("combobox", { name: "Chọn dự án" }).selectOption(p.id);
  return { root, run, headers };
}

test("A large goal is one read-only request and stays queued on an unstarted run", async ({
  page,
}) => {
  const { root, run } = await openProject(page, "Planner UI");
  const open = page.getByRole("button", { name: "Giao việc lớn", exact: true });
  await open.click();
  const dialog = page.getByRole("dialog");
  const goal = dialog.getByLabel("Mục tiêu", { exact: true });
  await goal.fill("Nhập dữ liệu hóa đơn từ CSV, xử lý dữ liệu không hợp lệ.");
  await dialog.getByLabel("Run phân tích và thực thi").selectOption(run.id);
  await expect(dialog.getByLabel("Dự báo token")).toContainText(
    "Chưa đủ lịch sử",
  );
  const check = async () => {
    const report = await new AxeBuilder({ page }).analyze();
    expect(
      report.violations.map((v) => [v.id, v.nodes.map((n) => n.target)]),
    ).toEqual([]);
    expect(
      await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth + 1),
    ).toBeTruthy();
  };
  await check();
  await page.setViewportSize({ width: 375, height: 812 });
  await check();
  await dialog.getByRole("button", { name: "Xếp hàng phân tích" }).click();
  await expect(
    dialog.getByRole("heading", { name: "Kế hoạch công việc" }),
  ).toBeVisible();
  await expect(
    dialog.getByText("Chỉ đọc", { exact: false }).first(),
  ).toBeVisible();
  await check();
  await page.keyboard.press("Escape");
  await page.reload();
  const panel = page.getByRole("region", { name: "Việc lớn" });
  await panel.getByRole("button", { name: /Nhập dữ liệu hóa đơn/ }).click();
  await expect(
    dialog.getByText("Analysis draft", { exact: false }).first(),
  ).toBeVisible();
  await expect(
    dialog.getByRole("button", { name: "Xem lượt Planner" }),
  ).toBeVisible();
  const [attempt] = await (await page.request.get(root + "/attempts")).json();
  expect(attempt.status).toBe("queued");
  expect(attempt.agent_profile.permissions).toBe("read-only");
  expect(await (await page.request.get(root + "/tasks")).json()).toHaveLength(
    1,
  );
  await dialog.getByRole("button", { name: "Xem lượt Planner" }).click();
  await dialog.getByRole("button", { name: "Mở kế hoạch công việc" }).click();
  await expect(
    dialog.getByRole("button", { name: "Xem lượt Planner" }),
  ).toBeVisible();
  await expect(
    dialog.getByText(/1 lượt · Chưa có số liệu token/),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Danh sách", exact: true }).click();
  await expect(
    page.getByRole("row").filter({ hasText: "Lập kế hoạch" }),
  ).toHaveCount(0);
});

test("Review UI preserves dependency order and never approves on Enter", async ({
  page,
}) => {
  const { root, run, headers } = await openProject(page, "Plan review UI");
  const goal = "Rà soát phụ thuộc của báo cáo doanh thu";
  const plan = await (
    await page.request.post(root + "/plans", {
      headers,
      data: {
        run_id: run.id,
        goal,
        idempotency_key: "review-ui-only",
      },
    })
  ).json();
  // UI-only response fixture. The real server stays in draft, with no agent or approval.
  const path = root + "/plans/" + plan.id;
  const proposal_id = plan.items[0].attempt_id;
  const steps = ["Đọc dữ liệu", "Chuyển đổi", "Lập báo cáo"].map(
    (title, i) => ({
      title,
      description: "Trong thư mục reports",
      criteria: "Đủ bộ kiểm thử",
      role: "developer",
      depends_on: i ? [i] : [],
    }),
  );
  const approvals: unknown[] = [];
  await page.route("**" + path, (route) =>
    route.fulfill({
      json: {
        ...plan,
        state: "review",
        run_state: "running",
        workflow: "parallel",
        delivery: "local",
        repair_readers: ["tester"],
        summary: "Ba bước có thứ tự",
        proposal_id,
        steps,
        items: [{ ...plan.items[0], status: "planned" }],
      },
    }),
  );
  await page.route("**" + path + "/approve", async (route) => {
    approvals.push(route.request().postDataJSON());
    await route.fulfill({
      status: 409,
      json: { detail: "Đề xuất đã thay đổi" },
    });
  });
  await page.reload();
  await page.getByRole("button", { name: new RegExp(goal) }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("button", { name: "Chỉnh sửa" }).click();
  const first = dialog.getByLabel("Tên công việc").first();
  const routing = dialog.getByRole("checkbox", {
    name: /Cho phép Developer sửa lỗi tích hợp/,
  });
  await expect(routing).toHaveCount(0);
  await dialog.getByLabel("Vai trò").last().selectOption("tester");
  await expect(routing).toBeChecked();
  await routing.uncheck();
  await first.fill("Đọc nguồn");
  await first.press("Enter");
  await dialog.getByRole("button", { name: "Bỏ bước 2" }).click();
  await expect(dialog.getByLabel("Dự báo token")).toContainText("2 bước");
  await expect(
    dialog.getByRole("checkbox", { name: /Đọc nguồn/ }),
  ).toBeChecked();
  await expect(
    dialog.getByRole("button", { name: /Duyệt và tự giao 2/ }),
  ).toBeEnabled();
  expect(approvals).toHaveLength(0);
  await dialog.getByRole("button", { name: "Xem trước" }).click();
  await expect(routing).not.toBeChecked();
  await dialog.getByRole("button", { name: /Duyệt và tự giao 2/ }).click();
  await expect(dialog.getByRole("alert")).toBeInViewport();
  expect(approvals).toEqual([
    {
      proposal_id,
      summary: "Ba bước có thứ tự",
      steps: [
        { ...steps[0], title: "Đọc nguồn" },
        { ...steps[2], role: "tester", depends_on: [1] },
      ],
    },
  ]);
  await dialog.getByRole("button", { name: "Chỉnh sửa" }).click();
  await routing.check();
  await dialog.getByRole("button", { name: /Duyệt và tự giao 2/ }).click();
  await expect.poll(() => approvals.length).toBe(2);
  expect(approvals[1]).toMatchObject({ repair_integration: true, proposal_id });
  await dialog.getByRole("checkbox", { name: /Đọc nguồn/ }).uncheck();
  await expect(routing).toHaveCount(0);
  await expect(dialog.getByText(/Thêm bước 3/)).toContainText("bước 1, 2");
  const approve = dialog.getByRole("button", {
    name: "Duyệt và tự giao 3 việc",
  });
  await approve.click();
  await expect.poll(() => approvals.length).toBe(3);
  expect(approvals[2]).toMatchObject({ combine_leaves: true, proposal_id });
  expect(approvals[2]).not.toHaveProperty("repair_integration");
  expect((await (await page.request.get(path)).json()).state).toBe("planning");
});

test("A text reply alone cannot transfer an integration defect to a writer", async ({
  page,
}) => {
  const { root, run, headers } = await openProject(page, "Routing consent");
  const goal = "Xác nhận chuyển lỗi trên bản ghép";
  const plan = await (
    await page.request.post(root + "/plans", {
      headers,
      data: { run_id: run.id, goal, idempotency_key: "consent-ui-only" },
    })
  ).json();
  const path = root + "/plans/" + plan.id;
  const steps = ["developer", "tester"].map((role, i) => ({
    title: ["Đọc dữ liệu", "Kiểm tra tích hợp"][i],
    role,
    description: "Báo cáo",
    criteria: "Kiểm tra",
    depends_on: i ? [1] : [],
  }));
  const planner = { ...plan.items[0], status: "planned" };
  const first = {
    ...planner,
    id: "1".repeat(32),
    position: 1,
    title: steps[0].title,
    status: "staged",
  };
  const attempt_id = "4".repeat(32);
  const pending = {
    ...planner,
    id: "2".repeat(32),
    position: 2,
    title: steps[1].title,
    status: "question",
    phase: "qa",
    can_route_repair: true,
    can_reverify: true,
    attempt_id,
    dependencies: [first.id],
    dialogue: [
      {
        question: "Chuyển lỗi cho Developer?",
        attempt_id,
        asked_at: plan.created_at,
      },
    ],
  };
  // Simulate an existing plan pending the operator's grant. No execution on this server.
  await page.route("**" + path, (route) =>
    route.fulfill({
      json: {
        ...plan,
        state: "running",
        run_state: "running",
        workflow: "parallel",
        delivery: "local",
        steps,
        summary: goal,
        approved_by: "operator",
        dispatch_by: "operator",
        items: [planner, first, pending],
      },
    }),
  );
  const answers: unknown[] = [];
  await page.route("**" + path + "/answers", async (route) => {
    answers.push(route.request().postDataJSON());
    await route.fulfill({
      status: 409,
      json: { detail: "Hãy tải lại câu hỏi" },
    });
  });
  await page.reload();
  await page.getByRole("button", { name: new RegExp(goal) }).click();
  const dialog = page.getByRole("dialog");
  const grant = dialog.getByRole("radio", { name: /Cho phép Developer/ });
  const recheck = dialog.getByRole("radio", { name: /Chỉ yêu cầu Tester/ });
  await expect(grant).not.toBeChecked();
  await expect(recheck).not.toBeChecked();
  const answer = "Sửa phạm vi đã duyệt";
  await dialog
    .getByRole("textbox", { name: "Câu trả lời", exact: true })
    .fill(answer);
  const resume = dialog.getByRole("button", { name: "Trả lời và tiếp tục" });
  await expect(resume).toBeDisabled();
  await grant.check();
  await recheck.check();
  await expect(grant).not.toBeChecked();
  await resume.click();
  await expect
    .poll(() => answers)
    .toEqual([{ attempt_id, answer, reverify: true }]);
  await grant.check();
  await expect(recheck).not.toBeChecked();
  await resume.click();
  await expect
    .poll(() => answers)
    .toEqual([
      { attempt_id, answer, reverify: true },
      { attempt_id, answer, repair_integration: true },
    ]);
  expect((await (await page.request.get(path)).json()).state).toBe("planning");
});

test("a stopped local run keeps the final review above closed plans without offering a new dispatch", async ({
  page,
}) => {
  const { root, run, headers } = await openProject(
    page,
    "Stopped final review",
  );
  const goal = "Chờ chủ dự án đọc bản ghép";
  const draft = await (
    await page.request.post(root + "/plans", {
      headers,
      data: { run_id: run.id, goal, idempotency_key: "stopped-review-ui" },
    })
  ).json();
  // Only present an archived history in the browser. Leave the actual plan unapproved.
  const reviewed = {
    ...draft,
    state: "running",
    run_state: "stopped",
    delivery: "local",
    workflow: "parallel",
    approved_by: "operator",
    dispatch_by: "operator",
    total: 1,
    done: 0,
    ready_for_review: 1,
    steps: [
      {
        title: "Thay đổi",
        description: "Tích hợp",
        criteria: "Kiểm tra",
        role: "developer",
        depends_on: [],
      },
    ],
    items: [
      { ...draft.items[0], status: "planned" },
      {
        ...draft.items[0],
        id: "c".repeat(32),
        position: 1,
        status: "review",
        phase: "qa",
        title: "Thay đổi",
        attempt_id: "d".repeat(32),
        head_sha: "1".repeat(40),
      },
    ],
  };
  const path = root + "/plans/" + draft.id;
  const closed = [0, 1, 2].map((n) => ({
    ...reviewed,
    id: String(n).repeat(32),
    goal: "Closed PR " + n,
    delivery: "gitea",
  }));
  await page.route("**" + root + "/plans", (route) =>
    route.fulfill({ json: [...closed, reviewed] }),
  );
  await page.route("**" + path, (route) => route.fulfill({ json: reviewed }));
  await page
    .getByRole("button", { name: "Làm mới dữ liệu", exact: true })
    .click();
  const rows = page.getByRole("region", { name: "Việc lớn" });
  const item = rows.getByRole("button").filter({ hasText: goal });
  await expect(item).toContainText("Chờ duyệt cuối");
  await expect(item).toContainText(/đã dừng/i);
  await expect(
    rows.getByRole("button").filter({ hasText: "Chờ duyệt cuối" }),
  ).toHaveCount(1);
  await item.click();
  const dialog = page.getByRole("dialog");
  await expect(
    dialog.getByRole("button", { name: /Xem bản ghép cuối/ }),
  ).toBeVisible();
  await expect(dialog).not.toContainText("giao việc lớn trên run mới");
  await expect(
    dialog.getByRole("button", { name: /Start run|Tiếp tục run/ }),
  ).toHaveCount(0);
  expect((await (await page.request.get(path)).json()).state).toBe("planning");
});
