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
  await dialog.getByRole("button", { name: /Duyệt và tự giao 2/ }).click();
  await expect(dialog.getByRole("alert")).toBeInViewport();
  expect(approvals).toEqual([
    {
      proposal_id,
      summary: "Ba bước có thứ tự",
      steps: [
        { ...steps[0], title: "Đọc nguồn" },
        { ...steps[2], depends_on: [1] },
      ],
    },
  ]);
  await dialog.getByRole("button", { name: "Chỉnh sửa" }).click();
  await dialog.getByRole("checkbox", { name: /Đọc nguồn/ }).uncheck();
  await expect(dialog.getByText(/Thêm bước 3/)).toContainText("bước 1, 2");
  const approve = dialog.getByRole("button", {
    name: "Duyệt và tự giao 3 việc",
  });
  await approve.click();
  await expect.poll(() => approvals.length).toBe(2);
  expect(approvals[1]).toMatchObject({ combine_leaves: true, proposal_id });
  expect((await (await page.request.get(path)).json()).state).toBe("planning");
});
