import { expect, test, type Page, type Route } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

type Fixture = {
  project_id: string;
  other_project_id: string;
  run_id: string;
  other_run_id: string;
  empty_run_id: string;
  old_active_id: string;
};
const marker = { "X-Factory-Request": "1" };
const rows = (page: Page) => page.locator("tr[data-attempt-id]");
const ids = (page: Page) =>
  rows(page).evaluateAll((elements) =>
    elements.map((element) => element.getAttribute("data-attempt-id")),
  );
const more = (page: Page) =>
  page.getByRole("button", { name: "Tải thêm lịch sử", exact: true });
const manualRefresh = (page: Page) =>
  page.getByRole("button", { name: "Làm mới dữ liệu" });

const leases = new WeakMap<Page, string>();
test.afterEach(async ({ page }) => {
  const project = leases.get(page);
  if (project)
    expect(
      (
        await page.request.delete("/__test__/session-history/" + project, {
          headers: marker,
        })
      ).ok(),
    ).toBeTruthy();
});

async function setup(page: Page): Promise<Fixture> {
  await page.request.post("/api/login", {
    headers: marker,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const response = await page.request.post("/__test__/session-history", {
    headers: marker,
  });
  expect(response.ok()).toBeTruthy();
  const fixture: Fixture = await response.json();
  leases.set(page, fixture.project_id);
  await page.goto("/#/sessions");
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(fixture.project_id);
  await page
    .getByRole("combobox", { name: "Project Run", exact: true })
    .selectOption(fixture.run_id);
  await expect(rows(page)).toHaveCount(50);
  return fixture;
}

async function expectedIds(page: Page, fixture: Fixture) {
  let cursor: string | null = null;
  const result: string[] = [];
  do {
    const params = new URLSearchParams({ run_id: fixture.run_id });
    if (cursor) params.set("cursor", cursor);
    const response = await page.request.get(
      `/api/projects/${fixture.project_id}/attempts/page?${params}`,
    );
    expect(response.ok()).toBeTruthy();
    const value = await response.json();
    result.push(...value.items.map((item: { id: string }) => item.id));
    cursor = value.next_cursor;
  } while (cursor);
  return result;
}

// Hold a real server response until released; only transport faults are mocked.
async function holdNext(page: Page, path: string, cursor: boolean) {
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  let started!: () => void;
  const ready = new Promise<void>((resolve) => {
    started = resolve;
  });
  let finished!: () => void;
  const done = new Promise<void>((resolve) => {
    finished = resolve;
  });
  let held = false;
  let requests = 0;
  const handler = async (route: Route) => {
    requests++;
    if (
      held ||
      new URL(route.request().url()).searchParams.has("cursor") !== cursor
    ) {
      await route.continue();
      return;
    }
    held = true;
    const response = await route.fetch();
    started();
    await gate;
    await route.fulfill({ response });
    finished();
  };
  await page.route(path, handler);
  return {
    ready,
    done,
    release,
    requests: () => requests,
    remove: () => page.unroute(path, handler),
  };
}

test("parallel native sessions stay distinct across history pages", async ({
  page,
}) => {
  const fixture = await setup(page);
  const history = await expectedIds(page, fixture);
  const first = "01a2b75a-0001-7000-8000-000000a1b2c3";
  const second = "01a2b75a-0002-7000-8000-000000d4e5f6";
  const older = "01a2b75a-0000-7000-8000-000000a1b2c3";
  const native = new Map([
    [history[0], first],
    [history[1], second],
    [history[2], "short-id"],
    [history[50], older],
  ]);
  // Keep the real page boundaries and order, substituting only the provider IDs.
  await page.route(
    `**/api/projects/${fixture.project_id}/attempts/page?*`,
    async (route) => {
      const response = await route.fetch();
      const data = await response.json();
      for (const item of data.items)
        item.native_session = native.get(item.id) ?? null;
      await route.fulfill({ response, json: data });
    },
  );
  await manualRefresh(page).click();
  await expect(rows(page).nth(0)).toContainText("01a2b75a…a1b2c3");
  await expect(rows(page).nth(1).getByTitle(second)).toHaveText(
    "Native: 01a2b75a…d4e5f6",
  );
  await expect(rows(page).nth(2)).toContainText("Native: short-id");
  await expect(rows(page).nth(3)).not.toContainText("Native:");
  await more(page).click();
  await expect(rows(page)).toHaveCount(100);
  await expect(rows(page).nth(0)).toContainText(first);
  await expect(rows(page).nth(50)).toContainText(older);
  await expect(rows(page).nth(1)).toContainText("01a2b75a…d4e5f6");
});

test("Sessions pages past 100, preserves and refreshes the loaded horizon, retries atomically", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  const fixture = await setup(page);
  const path = `**/api/projects/${fixture.project_id}/attempts/page?*`;
  const expected = await expectedIds(page, fixture);
  expect(expected).toHaveLength(125);
  await expect(
    page.getByText("Đang chạy · toàn run", { exact: true }),
  ).toBeVisible();
  await expect(
    page.getByText(/Đã tải 50 attempts trong phạm vi run đã chọn/),
  ).toBeVisible();
  const runningMetric = page
    .locator(".metric")
    .filter({ hasText: "Đang chạy · toàn run" });
  await expect(runningMetric.locator("strong")).toHaveText("1");
  const sessions = page
    .locator(".metric")
    .filter({ hasText: "Phiên agent đã ghi nhận" });
  await expect(sessions.locator("strong")).toHaveText("0");
  await expect(sessions).toContainText("0 phiên đang mở");
  const slots = page.getByRole("region", { name: "Năng lực worker" });
  await expect(slots).toContainText("Slot 1");
  await expect(slots).toContainText("Chưa có số đo CPU/RAM");
  await expect(slots).toContainText("125 lượt");
  const slotInset = () =>
    slots
      .getByRole("listitem")
      .first()
      .evaluate((row) => getComputedStyle(row).paddingInlineStart);
  const activeInset = await slotInset();
  expect(parseFloat(activeInset)).toBeGreaterThan(0);

  // A failed load-more leaves the first page and cursor intact.
  const failMore = async (route: Route) => {
    if (new URL(route.request().url()).searchParams.has("cursor")) {
      await route.fulfill({
        status: 503,
        json: { detail: "History temporarily unavailable" },
      });
    } else await route.continue();
  };
  await page.route(path, failMore);
  await more(page).click();
  await expect(page.getByRole("alert")).toContainText(
    "Không tải được lịch sử Sessions",
  );
  expect(await ids(page)).toEqual(expected.slice(0, 50));
  await page.unroute(path, failMore);
  await page.getByRole("button", { name: "Thử lại lịch sử" }).click();
  await expect(rows(page)).toHaveCount(100);

  // Hold load-more across a poll tick: no head refresh may race its cursor.
  const held = await holdNext(page, path, true);
  await more(page).click();
  await held.ready;
  await expect(
    page.getByRole("status").filter({ hasText: "Đang tải thêm lịch sử…" }),
  ).toBeVisible();
  await expect(more(page)).toBeDisabled();
  await expect(manualRefresh(page)).toBeDisabled();
  await page.waitForTimeout(4300);
  expect(held.requests()).toBe(1);
  held.release();
  await held.done;
  await held.remove();
  await expect(rows(page)).toHaveCount(125);
  expect(await ids(page)).toEqual(expected);
  await expect(runningMetric.locator("strong")).toHaveText("1");
  await expect(
    page.getByText("Đã tải hết lịch sử trong phạm vi này."),
  ).toBeVisible();

  // Polling must traverse new pages through the old active attempt, not merely
  // refresh page one or the old number of pages. All responses use the real API.
  const advanced = await page.request.post(
    `/__test__/session-history/${fixture.project_id}/advance`,
    { headers: marker },
  );
  expect(advanced.ok()).toBeTruthy();
  await expect(rows(page)).toHaveCount(185, { timeout: 15000 });
  await expect(
    page.locator(`[data-attempt-id="${fixture.old_active_id}"] .badge`),
  ).toHaveText("Thất bại");
  await expect(runningMetric.locator("strong")).toHaveText("0");
  await expect(slots).toContainText("Không có slot đang sử dụng");
  expect(await slotInset()).toBe(activeInset);
  const updated = await expectedIds(page, fixture);
  expect(await ids(page)).toEqual(updated);
  expect(new Set(await ids(page)).size).toBe(185);

  // A later refresh-page failure keeps the entire previous snapshot and retries
  // refresh (not load-more), including the older active row.
  let failed = false;
  const failRefresh = async (route: Route) => {
    if (!failed && new URL(route.request().url()).searchParams.has("cursor")) {
      failed = true;
      await route.fulfill({
        status: 503,
        json: { detail: "Later refresh page failed" },
      });
    } else await route.continue();
  };
  await page.route(path, failRefresh);
  await expect(manualRefresh(page)).toBeEnabled();
  await manualRefresh(page).click();
  await expect(page.getByRole("alert")).toContainText(
    "Later refresh page failed",
  );
  expect(await ids(page)).toEqual(updated);
  await page.unroute(path, failRefresh);
  await page.getByRole("button", { name: "Thử lại lịch sử" }).click();
  await expect(page.getByRole("alert")).toHaveCount(0);
  await expect(manualRefresh(page)).toBeEnabled();
  expect(await ids(page)).toEqual(updated);

  await page
    .getByRole("navigation")
    .getByRole("link", { name: /Tiến độ/ })
    .click();
  await page
    .getByRole("navigation")
    .getByRole("link", { name: /Sessions/ })
    .click();
  await expect(rows(page)).toHaveCount(185);
  await expect(manualRefresh(page)).toBeEnabled();
  expect(await ids(page)).toEqual(updated);
  await manualRefresh(page).click();
  await expect(manualRefresh(page)).toBeEnabled();
  expect(await ids(page)).toEqual(updated);

  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  for (const width of [1440, 1024, 768, 320]) {
    await page.setViewportSize({ width, height: 960 });
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBeTruthy();
  }
  expect(errors).toEqual([]);
});

test("Sessions fences delayed old run refresh and old project load-more, resets to empty scopes", async ({
  page,
}) => {
  const fixture = await setup(page);
  const path = `**/api/projects/${fixture.project_id}/attempts/page?*`;
  const oldRun = await holdNext(page, path, false);
  await manualRefresh(page).click();
  await oldRun.ready;
  await page
    .getByRole("combobox", { name: "Project Run", exact: true })
    .selectOption(fixture.other_run_id);
  await expect(rows(page)).toHaveCount(3);
  const runB = await ids(page);
  oldRun.release();
  await oldRun.done;
  await oldRun.remove();
  // Let the delayed JSON response reach React before checking the new scope.
  await page.waitForTimeout(100);
  await expect(rows(page)).toHaveCount(3);
  expect(await ids(page)).toEqual(runB);

  await page
    .getByRole("combobox", { name: "Project Run", exact: true })
    .selectOption(fixture.empty_run_id);
  await expect(
    page.getByRole("heading", { name: "Chưa có session" }),
  ).toBeVisible();
  await expect(
    page.getByText("Đã tải hết lịch sử trong phạm vi này."),
  ).toBeVisible();
  await expect(rows(page)).toHaveCount(0);
  await page
    .getByRole("combobox", { name: "Project Run", exact: true })
    .selectOption(fixture.run_id);
  await expect(rows(page)).toHaveCount(50);

  const oldRunMore = await holdNext(page, path, true);
  await more(page).click();
  await oldRunMore.ready;
  await page
    .getByRole("combobox", { name: "Project Run", exact: true })
    .selectOption(fixture.other_run_id);
  await expect(rows(page)).toHaveCount(3);
  oldRunMore.release();
  await oldRunMore.done;
  await oldRunMore.remove();
  await page.waitForTimeout(100);
  expect(await ids(page)).toEqual(runB);
  await page
    .getByRole("combobox", { name: "Project Run", exact: true })
    .selectOption(fixture.run_id);
  await expect(rows(page)).toHaveCount(50);

  const oldProject = await holdNext(page, path, true);
  await more(page).click();
  await oldProject.ready;
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(fixture.other_project_id);
  await expect(rows(page)).toHaveCount(4);
  const projectB = await ids(page);
  oldProject.release();
  await oldProject.done;
  await oldProject.remove();
  await page.waitForTimeout(100);
  await expect(rows(page)).toHaveCount(4);
  expect(await ids(page)).toEqual(projectB);
  await expect(page.getByRole("alert")).toHaveCount(0);

  // Project-wide history includes both runs and legacy records, with no run_id.
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(fixture.project_id);
  await page
    .getByRole("combobox", { name: "Project Run", exact: true })
    .selectOption("");
  await expect(rows(page)).toHaveCount(50);
  await expect(manualRefresh(page)).toBeEnabled();
  await more(page).click();
  await expect(rows(page)).toHaveCount(100);
  await more(page).click();
  await expect(rows(page)).toHaveCount(130);
  expect(new Set(await ids(page)).size).toBe(130);
  await expect(
    page.getByText(/Đã tải 130 attempts trong phạm vi dự án/),
  ).toBeVisible();
});

test("a retired attempt cursor can rebuild history in the selected run", async ({
  page,
}) => {
  const fixture = await setup(page);
  const path = "**/api/projects/" + fixture.project_id + "/attempts/page?*";
  const first = await ids(page);
  let expired = true;
  await page.route(path, (route) => {
    if (expired && new URL(route.request().url()).searchParams.has("cursor")) {
      expired = false;
      return route.fulfill({
        status: 422,
        json: { detail: "Invalid attempt page cursor" },
      });
    }
    return route.continue();
  });
  await more(page).click();
  await expect(page.getByRole("alert")).toContainText(
    "Invalid attempt page cursor",
  );
  await page
    .getByRole("button", { name: "Đọc lại từ đầu" })
    .click({ timeout: 3000 });
  await expect(page.getByRole("alert")).toHaveCount(0);
  await expect(rows(page)).toHaveCount(50);
  expect(await ids(page)).toEqual(first);
  await more(page).click();
  await expect(rows(page)).toHaveCount(100);
  expect(await ids(page)).toEqual(
    (await expectedIds(page, fixture)).slice(0, 100),
  );
  await expect(
    page.getByRole("combobox", { name: "Project Run", exact: true }),
  ).toHaveValue(fixture.run_id);
});
