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

async function openTasks(page: Page, id: string) {
  await page.goto("/#/tasks");
  await page.getByRole("combobox", { name: "Chọn dự án" }).selectOption(id);
  await page.getByRole("button", { name: "Danh sách", exact: true }).click();
  await page
    .getByRole("combobox", { name: "Giao diện", exact: true })
    .selectOption("system");
  return page.getByRole("region", { name: "Bảng công việc" });
}

test("owner opens a pinned file on demand and reads checks without an agent journal", async ({
  page,
}) => {
  test.setTimeout(60000);
  const { repository_root } = await (
    await page.request.get("/api/system")
  ).json();
  const { id } = await post(page, "/api/projects", {
    name: "Theo dõi bản đồng bộ",
    repository: repository_root + "/fixture",
    checks: [["python3", "-c", "print('activity check passed')"]],
  });
  const root = "/api/projects/" + id;
  const { sha } = await post(page, "/__test__/new-source-commit");
  const { base_sha } = await (await page.request.get(root + "/source")).json();
  const attempt = await post(page, root + "/sync", {
    base_sha,
    source_sha: sha,
    idempotency_key: "activity-sync",
  });
  const detail = async () =>
    (await page.request.get(root + "/attempts/" + attempt.id)).json();
  await expect
    .poll(async () => (await detail()).status, { timeout: 20000 })
    .toBe("review");
  const { head_sha, task_id } = await detail();
  const path = root + "/tasks/" + task_id + "/logs/" + attempt.id + "/activity";
  const reads: string[] = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.pathname.startsWith(path)) reads.push(url.pathname + url.search);
  });

  const tasks = await openTasks(page, id);
  const trigger = tasks.getByRole("button", { name: "Logs", exact: true });
  await trigger.press("Enter");
  const modal = page.getByRole("dialog");
  await expect(modal.getByRole("searchbox")).toBeVisible();
  await expect(
    modal.getByRole("button", { name: "Nhật ký", exact: true }),
  ).toHaveAttribute("aria-pressed", "true");
  expect(reads).toHaveLength(0);
  await modal
    .getByRole("button", { name: "Hoạt động", exact: true })
    .press("Enter");
  const activity = modal.getByRole("region", { name: "Hoạt động của agent" });
  await expect(activity).toContainText("Runner đã nhận việc");
  await expect(activity).toContainText("Đã ghim SHA");
  await expect(activity).toContainText(base_sha.slice(0, 8));
  await expect(activity).toContainText(head_sha.slice(0, 8));
  const file = activity.getByRole("button", { name: /Sửa.*README\.md/ });
  await expect(file).toHaveAttribute("aria-expanded", "false");
  expect(reads).toEqual([path, path + "/changes"]);
  await file.press("Enter");
  const patch = activity.locator("pre.activity-diff");
  await expect(patch.locator(".diff-hunk")).toContainText("@@");
  await expect(patch.locator(".diff-add")).toContainText(
    "+Additional revision",
  );
  await expect(patch.locator(".diff-delete")).toHaveText(/^-/);
  expect(reads[2]).toMatch(new RegExp("^" + path + "/changes/[a-f0-9]{32}$"));
  await activity
    .getByRole("button", { name: "Xem log kiểm thử head 1" })
    .click();
  await expect(activity.locator(".log-artifact pre")).toContainText(
    "activity check passed",
  );
  const nextPatch = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === reads[2] && response.ok(),
  );
  await activity.getByRole("button", { name: "Làm mới", exact: true }).click();
  await nextPatch;
  await expect(file).toHaveAttribute("aria-expanded", "true");
  await expect(activity.locator(".log-artifact pre")).toContainText(
    "activity check passed",
  );

  await page.setViewportSize({ width: 320, height: 720 });
  for (const colorScheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme });
    await expect(modal).toHaveCSS("color-scheme", colorScheme);
    for (const area of [modal, activity, patch]) {
      expect(
        await area.evaluate((el) => el.scrollWidth - el.clientWidth),
      ).toBeLessThanOrEqual(1);
    }
  }
  await file.press("Enter");
  await expect(patch).toHaveCount(0);
  await page.keyboard.press("Escape");
  await expect(trigger).toBeFocused();

  await tasks.getByRole("button", { name: "Xem attempt" }).click();
  await modal.getByRole("button", { name: "Logs", exact: true }).press("Enter");
  const shortcut = modal.getByRole("button", { name: "Xem hoạt động" });
  await shortcut.press("Enter");
  await expect(modal).toHaveCount(1);
  const picker = activity.getByRole("combobox", { name: "Lượt chạy" });
  await expect(picker).toHaveValue(attempt.id);
  await expect(file).toBeVisible();
  await picker.press("Escape");
  await expect(shortcut).toBeFocused();
  await expect(activity).toHaveCount(0);
  await expect(modal).toHaveAccessibleName("Attempt " + attempt.id.slice(0, 8));
});

test("activity follows the selected run through completion and clears on owner revocation", async ({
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
  async function role(value: string) {
    const response = await page.request.put(grant, {
      headers,
      data: { role: value },
    });
    expect(response.ok()).toBeTruthy();
  }
  try {
    const member = await context.newPage();
    await post(member, "/api/login", {
      username: "member",
      password: "browser-member-only-123",
    });
    await role("owner");
    const tasks = await openTasks(member, project_id);
    const trigger = tasks.getByRole("button", { name: "Logs", exact: true });
    await trigger.click();
    const modal = member.getByRole("dialog");
    const picker = modal.getByRole("combobox", { name: "Lượt chạy" });
    const more = modal.getByRole("button", { name: "Tải lượt cũ hơn" });
    await more.click();
    await expect(picker.locator("option")).toHaveCount(100);
    await more.click();
    await expect(picker.locator("option")).toHaveCount(130);
    await modal.getByRole("button", { name: "Hoạt động", exact: true }).click();
    const activity = modal.getByRole("region", { name: "Hoạt động của agent" });
    await expect(activity.locator(".badge")).toHaveText("Thất bại");
    await picker.selectOption(old_active_id);
    await expect(activity).toContainText("Project Run · History run A");
    await expect(activity).toContainText("Chưa ghi nhận sự kiện");
    await activity.getByRole("button", { name: "Tạm dừng theo dõi" }).click();
    await post(page, "/__test__/session-history/" + project_id + "/advance");
    await expect(activity.locator(".badge")).toHaveText("Đang chạy");
    await activity.getByRole("button", { name: "Tiếp tục theo dõi" }).click();
    await expect(activity.locator(".badge")).toHaveText("Thất bại", {
      timeout: 10000,
    });
    await expect(picker).toHaveValue(old_active_id);
    await activity
      .getByRole("button", { name: "Nhật ký", exact: true })
      .press("Enter");
    await expect(modal.getByRole("searchbox")).toBeVisible();
    await expect(picker).toHaveValue(old_active_id);
    await modal
      .getByRole("button", { name: "Hoạt động", exact: true })
      .press("Enter");
    await expect(activity).toContainText("Chưa ghi nhận sự kiện");
    await role("viewer");
    await expect(modal).toHaveCount(0, { timeout: 10000 });
    await expect(tasks).toContainText("History task 0");
    await expect(trigger).toHaveCount(0);
    await tasks.getByRole("button", { name: "Xem attempt" }).click();
    await expect(
      modal.getByRole("heading", { name: "Logs", exact: true }),
    ).toBeVisible();
    await expect(
      modal.getByRole("button", { name: "Xem hoạt động" }),
    ).toHaveCount(0);
  } finally {
    await context.close();
    await page.request.delete(grant, { headers });
    await page.request.delete("/__test__/session-history/" + project_id, {
      headers,
    });
  }
});
