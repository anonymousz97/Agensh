import { expect, test, type Page } from "@playwright/test";

const headers = { "x-factory-request": "1" };

async function post(page: Page, url: string, data = {}) {
  const response = await page.request.post(url, { headers, data });
  expect(response.ok()).toBeTruthy();
  return response.json();
}

test.beforeEach(async ({ page }) => {
  await post(page, "/api/login", {
    username: "operator",
    password: "browser-tests-only-123",
  });
});

async function openTasks(page: Page, project: string) {
  await page.goto("/#/tasks");
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(project);
  await page.getByRole("button", { name: "Danh sách", exact: true }).click();
  await page
    .getByRole("combobox", { name: "Giao diện", exact: true })
    .selectOption("system");
  return page.getByRole("region", { name: "Bảng công việc" });
}

test("owner reads filtered checks, searches events and changes history without changing the review", async ({
  page,
}) => {
  test.setTimeout(60000);
  const { repository_root } = await (
    await page.request.get("/api/system")
  ).json();
  const project = await post(page, "/api/projects", {
    name: "Nhật ký kiểm thử",
    repository: repository_root + "/fixture",
    checks: [
      [
        "python3",
        "-c",
        "print('start marker'); print('output line\\n' * 800); print('token=hidden-fixture'); print('end marker')",
      ],
    ],
  });
  const root = "/api/projects/" + project.id;
  const title = "Kiểm tra lịch sử bàn giao";
  const task = await post(page, root + "/tasks", {
    title,
    criteria: "Check the test output",
  });
  const path = root + "/tasks/" + task.id;
  async function run(version: number) {
    const { id } = await post(page, path + "/dispatch", {
      version,
      runtime: "checks",
      idempotency_key: "log-history-" + version,
    });
    const read = async () =>
      (await page.request.get(root + "/attempts/" + id)).json();
    await expect
      .poll(async () => (await read()).status, { timeout: 20000 })
      .toBe("review");
    return read();
  }
  const first = await run(task.version);
  const reason = "Bổ sung kiểm thử giao diện";
  await post(page, root + "/attempts/" + first.id + "/reject", {
    head_sha: first.head_sha,
    reason,
  });
  const [updated] = await (await page.request.get(root + "/tasks")).json();
  const second = await run(updated.version);

  const requests: string[] = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.pathname.startsWith(path + "/logs"))
      requests.push(request.method() + " " + url.pathname);
  });
  const table = await openTasks(page, project.id);
  const row = table.getByRole("row").filter({ hasText: title });
  const trigger = row.getByRole("button", { name: "Logs", exact: true });
  await expect(trigger).toBeVisible();
  expect(requests).toHaveLength(0);
  await trigger.click();
  const modal = page.getByRole("dialog");
  const viewer = modal.getByRole("region", {
    name: "Nhật ký công việc",
    exact: true,
  });
  const select = viewer.getByRole("combobox", { name: "Lượt chạy" });
  const search = viewer.getByRole("searchbox");
  const filter = viewer.getByRole("combobox", { name: "Lọc nguồn nhật ký" });
  await expect(viewer.getByRole("heading", { name: title })).toBeVisible();
  await expect(viewer).toContainText(task.id.slice(0, 8));
  await expect(select).toHaveValue(second.id);
  await expect(viewer).toContainText("Runner đã nhận việc");
  await expect(viewer).not.toContainText("python3");
  await expect(select.locator("option")).toHaveCount(2);
  await filter.selectOption({ label: "Giao việc" });
  await expect(viewer).not.toContainText("Kết thúc phiên");
  await search.fill("xếp hàng");
  await expect(viewer).toContainText("attempt.queued");
  await expect(viewer).not.toContainText("Runner đã nhận việc");
  await select.selectOption(first.id);
  await expect(viewer).toContainText(reason);
  await expect(search).toHaveValue("");
  await expect(filter).toHaveValue("");
  expect(requests.some((url) => url.includes("/checks/"))).toBe(false);
  await viewer.getByRole("button", { name: "Xem log kiểm thử head 1" }).click();
  const text = viewer.locator("pre");
  await expect(text).toContainText("start marker");
  await expect(text).toContainText("[redacted]");
  await expect(text).not.toContainText("hidden-fixture");
  await expect(viewer).toContainText("Nội dung mở rộng đã lọc");
  await search.fill("marker");
  await viewer.getByRole("button", { name: "Kết quả tiếp theo" }).click();
  await expect(viewer).toContainText("2 / 2 kết quả");
  await expect(text.locator("mark")).toBeInViewport();
  await page.setViewportSize({ width: 320, height: 720 });
  for (const colorScheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme });
    await expect(modal).toHaveCSS("color-scheme", colorScheme);
    for (const area of [modal, viewer, text]) {
      expect(
        await area.evaluate((el) => el.scrollWidth - el.clientWidth),
      ).toBeLessThanOrEqual(1);
    }
  }
  await page.keyboard.press("Escape");
  await expect(trigger).toBeFocused();
  await page.setViewportSize({ width: 1100, height: 800 });
  await row.getByRole("button", { name: "Xem attempt" }).click();
  await modal.getByRole("button", { name: "Logs", exact: true }).click();
  const expand = modal.getByRole("button", { name: "Xem nhật ký công việc" });
  await expand.press("Enter");
  await expect(modal).toHaveCount(1);
  await expect(select).toHaveValue(second.id);
  await select.selectOption(first.id);
  await expect(viewer).toContainText(reason);
  await expect(modal).toHaveAccessibleName("Attempt " + second.id.slice(0, 8));
  await expect(
    modal.getByRole("button", { name: /Nghiệm thu revision/ }),
  ).toBeVisible();
  await search.press("Escape");
  await expect(expand).toBeFocused();
  await expect(viewer).toHaveCount(0);
  await expect(
    modal.getByRole("button", { name: "Mở log head 1" }),
  ).toBeVisible();
  expect(requests.every((url) => url.startsWith("GET "))).toBeTruthy();
});

test("pages across runs, follows an older active attempt and clears the viewer on role loss", async ({
  page,
  browser,
  baseURL,
}) => {
  const { project_id, old_active_id } = await post(
    page,
    "/__test__/session-history",
  );
  const grant = "/api/projects/" + project_id + "/members/member";
  const context = await browser.newContext({ baseURL });
  try {
    const member = await context.newPage();
    await post(member, "/api/login", {
      username: "member",
      password: "browser-member-only-123",
    });
    async function role(value: string) {
      expect(
        (
          await page.request.put(grant, { headers, data: { role: value } })
        ).ok(),
      ).toBeTruthy();
    }
    await role("owner");
    const table = await openTasks(member, project_id);
    const trigger = table.getByRole("button", { name: "Logs", exact: true });
    await trigger.click();
    const modal = member.getByRole("dialog");
    const select = modal.getByRole("combobox", { name: "Lượt chạy" });
    const more = modal.getByRole("button", { name: "Tải lượt cũ hơn" });
    await more.click();
    await expect(select.locator("option")).toHaveCount(100);
    await more.click();
    await expect(select.locator("option")).toHaveCount(130);
    await expect(select).toContainText("History run B");
    await select.selectOption(old_active_id);
    await expect(modal).toContainText("Project Run · History run A");
    await expect(modal).toContainText("Chưa ghi nhận sự kiện");
    await modal.getByRole("button", { name: "Tạm dừng theo dõi" }).click();
    await post(page, "/__test__/session-history/" + project_id + "/advance");
    await modal.getByRole("button", { name: "Tiếp tục theo dõi" }).click();
    await expect(modal.locator(".badge")).toHaveText("Thất bại", {
      timeout: 10000,
    });
    await expect(select).toHaveValue(old_active_id);
    await role("viewer");
    await expect(modal).toHaveCount(0, { timeout: 10000 });
    await expect(table).toContainText("History task 0");
    await expect(trigger).toHaveCount(0);
  } finally {
    await context.close();
    await page.request.delete(grant, { headers });
    await page.request.delete("/__test__/session-history/" + project_id, {
      headers,
    });
  }
});
