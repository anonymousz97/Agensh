import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

const projectPicker = (page: Page) =>
  page.getByRole("combobox", { name: "Chọn dự án", exact: true });
const navigation = (page: Page) =>
  page.getByRole("navigation", { name: "Điều hướng công xưởng" });

async function populatedWorkspace(page: Page) {
  const headers = { "x-factory-request": "1" };
  const login = await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  expect(login.ok()).toBeTruthy();
  const { project } = await (
    await page.request.post("/__test__/paged-project", { headers })
  ).json();
  // A hash change alone would leave the unauthenticated app mounted at /.
  await page.goto("/?workspace#/tasks");
  await expect(projectPicker(page)).toHaveCount(1);
  await projectPicker(page).selectOption(project);
  await page.getByRole("button", { name: "Danh sách", exact: true }).click();
  await expect(
    page.getByRole("row").filter({ hasText: "Task number 111" }),
  ).toBeVisible();
  return project;
}

async function contrast(page: Page) {
  const result = await new AxeBuilder({ page })
    .withRules(["color-contrast"])
    .analyze();
  expect(
    result.violations.flatMap((v) =>
      v.nodes.map((n) => [n.target, n.failureSummary]),
    ),
  ).toEqual([]);
}

test("the compact sidebar keeps navigation, account and project actions", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const project = await populatedWorkspace(page);
  await expect(page.getByRole("combobox", { name: "Project Run" })).toHaveValue(
    "",
  );
  const first = page.locator("tbody tr").first();
  expect(
    await first.evaluate((row) => row.getBoundingClientRect().top),
  ).toBeLessThanOrEqual(340);
  const width = () => page.locator(".sidebar").evaluate((el) => el.clientWidth);
  const expanded = await width();
  const toggle = page.getByRole("button", { name: /thanh bên/ });
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  const quick = page.getByRole("button", { name: "Chuyển nhanh", exact: true });
  await expect(quick.locator("kbd")).toBeVisible();
  const scan = await new AxeBuilder({ page }).analyze();
  expect(
    scan.violations.map(({ id, nodes }) => [id, nodes.map((n) => n.target)]),
  ).toEqual([]);
  await toggle.press("Enter");
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await page.reload();
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  expect(await width()).toBeLessThan(expanded);
  await expect(navigation(page).getByRole("link")).toHaveCount(8);
  for (const name of [
    "Kết nối dự án",
    "Chi tiết dự án",
    "Cấu hình",
    "Đăng xuất",
    "Chuyển nhanh",
    "Tạo công việc",
    "Làm mới dữ liệu",
  ]) {
    await expect(page.getByRole("button", { name, exact: true })).toBeVisible();
  }
  await navigation(page).getByRole("link", { name: "Sessions" }).click();
  await expect(
    page.getByRole("region", { name: "Lịch sử thực thi" }),
  ).toBeVisible();
  await expect(
    page
      .getByRole("region", { name: "Lịch sử thực thi" })
      .getByText("Task number 109", { exact: true }),
  ).toBeVisible();
  await navigation(page).getByRole("link", { name: "Help" }).click();
  await expect(
    page
      .getByRole("navigation", { name: "Chủ đề Help" })
      .getByText("01", { exact: true }),
  ).toBeVisible();
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  expect(await width()).toBe(expanded);
  await expect(projectPicker(page)).toHaveValue(project);
});

test("workspace controls survive blocked storage and preserve the first visible character", async ({
  page,
}) => {
  const headers = { "x-factory-request": "1" };
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const system = await (await page.request.get("/api/system")).json();
  const project = await page.request.post("/api/projects", {
    headers,
    data: {
      name: "🇻🇳 Xưởng phần mềm",
      repository: system.repository_root + "/fixture",
      checks: [],
    },
  });
  expect(project.ok()).toBeTruthy();
  await page.addInitScript(() => {
    for (const key of ["localStorage", "sessionStorage"]) {
      Object.defineProperty(window, key, {
        get() {
          throw new DOMException("Storage blocked", "SecurityError");
        },
      });
    }
  });
  await page.goto("/#/tasks");
  await projectPicker(page).selectOption((await project.json()).id);
  await expect(page.locator(".project-stamp")).toHaveText("🇻🇳");
  await expect(page.getByRole("combobox", { name: "Project Run" })).toHaveValue(
    "",
  );
  const toggle = page.getByRole("button", { name: /thanh bên/ });
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await page.reload();
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
});

test("the folder and project name share one focus ring and click target", async ({
  page,
  browserName,
}) => {
  await page.setViewportSize({ width: 1175, height: 800 });
  await page.emulateMedia({ colorScheme: "dark" });
  const project = await populatedWorkspace(page);
  const picker = projectPicker(page);
  const connect = page.getByRole("button", { name: "Kết nối dự án" });
  await page.getByRole("button", { name: /thanh bên/ }).press("Tab");
  await expect(picker).toBeFocused();
  const folder = page.locator(".project-controls svg").first();
  await expect(folder).toBeVisible();
  const center = await folder.evaluate((icon) => {
    const box = icon.getBoundingClientRect();
    return { x: box.left + box.width / 2, y: box.top + box.height / 2 };
  });
  expect(
    await picker.evaluate(
      (el, { x, y }) => document.elementFromPoint(x, y) === el,
      center,
    ),
  ).toBe(true);
  await expect(picker).toHaveCSS("outline-width", "2px");
  // WebKit on macOS uses Option-Tab to include buttons in keyboard navigation.
  const macWebKit = browserName === "webkit" && process.platform === "darwin";
  await page.keyboard.press(macWebKit ? "Alt+Tab" : "Tab");
  await expect(connect).toBeFocused();
  await connect.press("Enter");
  await expect(
    page.getByRole("dialog", { name: "Kết nối dự án" }),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(picker).toHaveValue(project);
});

test("quick navigation respects editing, dialogs, composition, focus and browser history", async ({
  page,
}) => {
  const project = await populatedWorkspace(page);
  const button = page.getByRole("button", { name: "Chuyển nhanh" });
  const popup = page.getByRole("dialog", { name: "Chuyển nhanh" });
  const search = popup.getByRole("combobox");
  const origin = navigation(page).getByRole("link", { name: "Giao việc" });
  await origin.focus();
  await page.keyboard.press("Control+k");
  await expect(search).toBeFocused();
  await expect(popup.getByRole("option")).toHaveCount(8);
  const current = popup.getByRole("option", { name: "Giao việc", exact: true });
  const scan = await new AxeBuilder({ page }).analyze();
  expect(
    scan.violations.map(({ id, nodes }) => [id, nodes.map((n) => n.target)]),
  ).toEqual([]);
  await expect(current).toHaveAttribute("aria-current", "page");
  await search.press("ArrowDown");
  await expect(
    popup.getByRole("option", { selected: true }),
  ).toHaveAccessibleName("Tiến độ");
  await expect(current).toHaveAttribute("aria-selected", "false");
  await expect(current).toHaveAttribute("aria-current", "page");
  await search.press("ArrowUp");
  await expect(
    popup.getByRole("option", { selected: true }),
  ).toHaveAccessibleName("Giao việc");
  await search.fill("xyz999");
  await search.press("Enter");
  await expect(popup.getByRole("status")).toContainText("Không tìm thấy");
  await search.press("Escape");
  await expect(origin).toBeFocused();
  await page.keyboard.press("Meta+k");
  await expect(search).toBeFocused();
  await search.fill("TIEN do");
  await expect(popup.getByRole("option")).toHaveCount(1);
  await search.press("Enter");
  await expect(page).toHaveURL(/#\/progress$/);
  await expect(origin).toBeFocused();
  await expect(projectPicker(page)).toHaveValue(project);
  await page.goBack();
  await expect(origin).toHaveAttribute("aria-current", "page");
  await page.goForward();
  await expect(
    page.getByRole("heading", { name: "Tiến độ", exact: true }),
  ).toBeVisible();

  // A cancelled event would steal an unrelated browser or input shortcut.
  const dispatch = (
    init: Pick<
      KeyboardEventInit,
      "key" | "isComposing" | "ctrlKey" | "altKey" | "metaKey" | "shiftKey"
    >,
  ) =>
    page.evaluate(
      (options) =>
        document.activeElement!.dispatchEvent(
          new KeyboardEvent("keydown", {
            key: "k",
            ctrlKey: true,
            bubbles: true,
            cancelable: true,
            ...options,
          }),
        ),
      init,
    );
  await button.focus();
  for (const options of [
    { shiftKey: true },
    { altKey: true },
    { metaKey: true },
    { isComposing: true },
    { key: "l" },
    { ctrlKey: false },
  ])
    expect(await dispatch(options)).toBe(true);
  await projectPicker(page).focus();
  expect(await dispatch({})).toBe(true);
  await expect(popup).not.toBeVisible();

  await page.getByRole("button", { name: "Chi tiết dự án" }).click();
  const details = page.getByRole("dialog");
  await details.getByRole("button", { name: "Đóng", exact: true }).focus();
  expect(await dispatch({})).toBe(true);
  await expect(details).toHaveCount(1);
  await page.keyboard.press("Escape");
  await button.click();
  await popup.getByRole("option", { name: "Help" }).click();
  await expect(button).toBeFocused();
  const input = page.getByRole("searchbox", { name: "Tìm trong hướng dẫn" });
  await input.fill("chuyen nhanh");
  expect(await dispatch({})).toBe(true);
  await expect(input).toBeFocused();
  await expect(popup).not.toBeVisible();
  await expect(
    page.getByRole("region", { name: "Kết quả tìm kiếm" }),
  ).toContainText("Ctrl+K");
});

test("opening another attempt while the previous detail is loading keeps the latest selection", async ({
  page,
}) => {
  const project = await populatedWorkspace(page);
  await navigation(page).getByRole("link", { name: "Tiến độ" }).click();
  const pipeline = page.getByRole("region", { name: "Tiến độ công việc" });
  const detail = page.getByRole("dialog");
  const endpoint = new RegExp(
    "/api/projects/" + project + "/attempts/[0-9a-f]{32}$",
  );
  let release!: () => void;
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route(
    endpoint,
    async (route) => {
      await held;
      await route.continue();
    },
    { times: 1 },
  );
  const pending = page.waitForRequest(endpoint);
  await pipeline
    .getByRole("button", { name: "Task number 109", exact: true })
    .click();
  const first = await pending;
  try {
    await expect(detail.getByRole("status")).toContainText("Đang tải");
    await page.keyboard.press("Escape");
    await expect(detail).toHaveCount(0);
    const next = page.waitForRequest(endpoint);
    await pipeline
      .getByRole("button", { name: "Task number 108", exact: true })
      .click();
    const second = await next;
    expect(first.url()).not.toBe(second.url());
    const shortId = second.url().split("/").pop()!.slice(0, 8);
    await expect(detail).toHaveAccessibleName("Attempt " + shortId);
    await expect(detail).toContainText("Chờ nghiệm thu");
    release();
    await first.response();
    await expect(detail).toHaveAccessibleName("Attempt " + shortId);
    await expect(detail).toContainText("Chờ nghiệm thu");
  } finally {
    release();
  }
});

test("login, all eight views and sheets follow live appearance changes without horizontal page scroll", async ({
  page,
}) => {
  test.setTimeout(120_000);
  const schemes = ["light", "dark"] as const;
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await expect(page.getByLabel("Mật khẩu")).toBeVisible();
  await page
    .getByRole("combobox", { name: "Giao diện", exact: true })
    .selectOption("system");
  for (const colorScheme of schemes) {
    await page.emulateMedia({ colorScheme });
    await expect(page.getByLabel("Mật khẩu")).toHaveCSS(
      "color-scheme",
      colorScheme,
    );
    await contrast(page);
  }
  await populatedWorkspace(page);
  const views = [
    ["Giao việc", ".task-table tbody"],
    ["Tiến độ", ".timeline"],
    ["Git tree", ".commits"],
    ["Conflicts", ".conflict-filters"],
    ["Sessions", "tr[data-attempt-id]"],
    ["Token burn", ".usage-metrics"],
    ["Agents & Models", ".profile-table"],
    ["Help", ".help-article"],
  ];
  for (const [name, content] of views) {
    const link = navigation(page).getByRole("link", { name, exact: true });
    await link.click();
    await expect(link).toHaveAttribute("aria-current", "page");
    await expect(page.locator(content).first()).toBeVisible();
    for (const width of [320, 390, 768, 1024, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      await expect(projectPicker(page)).toBeInViewport();
      await expect(
        page.getByRole("button", { name: "Chuyển nhanh", exact: true }),
      ).toBeInViewport();
      if (name === "Giao việc" && width >= 1024) {
        const priorities = page.locator(".task-table .priority");
        await expect(priorities.first()).toBeVisible();
        expect(
          await priorities.evaluateAll((items) =>
            items
              .filter((el) => el.getClientRects().length > 1)
              .map((el) => el.textContent),
          ),
        ).toEqual([]);
      }
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth),
        name,
      ).toBeLessThanOrEqual(width);
    }
    const colors = [];
    for (const colorScheme of schemes) {
      await page.emulateMedia({ colorScheme });
      await expect(projectPicker(page)).toHaveCSS("color-scheme", colorScheme);
      colors.push(
        await page
          .locator("html")
          .evaluate((el) => getComputedStyle(el).backgroundColor),
      );
      await contrast(page);
    }
    expect(colors[0]).not.toBe(colors[1]);
  }
  await page.setViewportSize({ width: 320, height: 700 });
  await navigation(page).getByRole("link", { name: "Giao việc" }).click();
  for (const name of ["Tạo công việc", "Chuyển nhanh"]) {
    const trigger = page.getByRole("button", { name, exact: true });
    await trigger.click();
    const sheet = page.getByRole("dialog", { name, exact: true });
    for (const colorScheme of schemes) {
      await page.emulateMedia({ colorScheme });
      await expect(sheet).toHaveCSS("color-scheme", colorScheme);
      expect(
        await sheet.evaluate((el) => el.scrollWidth - el.clientWidth),
      ).toBeLessThanOrEqual(1);
      await contrast(page);
    }
    await page.keyboard.press("Escape");
    await expect(sheet).not.toBeVisible();
    if (name === "Chuyển nhanh") await expect(trigger).toBeFocused();
  }
});
