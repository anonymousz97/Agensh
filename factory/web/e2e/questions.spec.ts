import { expect, test, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

const headers = { "x-factory-request": "1" };
const feed = "/api/pending-plan-questions";
const runs = new WeakMap<Page, string[]>();
const login = (page: Page, username = "operator") =>
  page.request.post("/api/login", {
    headers,
    data: {
      username,
      password:
        username === "operator"
          ? "browser-tests-only-123"
          : "browser-member-only-123",
    },
  });

async function fixture(page: Page, name: string) {
  const { repository_root } = await (
    await page.request.get("/api/system")
  ).json();
  const { id } = await (
    await page.request.post("/api/projects", {
      headers,
      data: {
        name,
        repository: repository_root + "/fixture",
        checks: [["python3", "-V"]],
      },
    })
  ).json();
  const root = "/api/projects/" + id;
  const run = await (
    await page.request.post(root + "/runs", {
      headers,
      data: { name: "Run câu hỏi", runtime: "codex" },
    })
  ).json();
  const paths = runs.get(page) ?? [];
  paths.push(root + "/runs/" + run.id);
  runs.set(page, paths);
  const plan = await (
    await page.request.post(root + "/plans", {
      headers,
      data: {
        run_id: run.id,
        goal: "Nhập hóa đơn",
        idempotency_key: "questions-e2e",
      },
    })
  ).json();
  const path = root + "/plans/" + plan.id;
  return { id, root, run, path, planner: plan.items[0].attempt_id as string };
}

async function reply(page: Page, attempt: string, data: unknown) {
  const response = await page.request.post("/__test__/plan-reply/" + attempt, {
    headers,
    data,
  });
  expect(response.ok(), await response.text()).toBeTruthy();
}

const bell = (page: Page) =>
  page.getByRole("button", { name: /^Câu hỏi chờ trả lời/ });
const inbox = (page: Page) =>
  page.getByRole("region", { name: "Câu hỏi chờ trả lời" });
const preference = (page: Page) =>
  page.getByRole("checkbox", { name: "Thông báo trình duyệt trên máy này" });

test.afterEach(async ({ page }) => {
  for (const path of runs.get(page) ?? []) {
    const current = await page.request.get(path);
    expect(current.ok()).toBeTruthy();
    const run = await current.json();
    const response = await page.request.post(path + "/commands", {
      headers,
      data: {
        action: "stop",
        version: run.version,
        idempotency_key: "stop-question-" + run.id,
      },
    });
    expect(response.ok(), await response.text()).toBeTruthy();
  }
});

test("a question in another project reaches Help and leaves the current draft alone", async ({
  page,
  context,
}) => {
  await context.addInitScript(() => {
    Object.defineProperty(window, "Notification", { value: undefined });
  });
  await login(page);
  const source = await fixture(page, "Dự án hóa đơn");
  const selected = await fixture(page, "Dự án đang xem");
  const other = await context.newPage();
  await other.goto("/#/help");
  await page.goto("/#/tasks");
  const project = page.getByRole("combobox", { name: "Chọn dự án" });
  await project.selectOption(selected.id);
  await page
    .getByRole("button", { name: "Giao việc lớn", exact: true })
    .click();
  const draft = page
    .getByRole("dialog")
    .getByRole("textbox", { name: "Mục tiêu", exact: true });
  await draft.fill("Mục tiêu đang viết");
  await reply(page, source.planner, { question: "Chọn định dạng nào?" });
  await expect(page).toHaveTitle(/^\(1\)/, { timeout: 9000 });
  await expect(draft).toBeFocused();
  await expect(draft).toHaveValue("Mục tiêu đang viết");
  await page.keyboard.press("Escape");
  await page.goto("/#/help");
  await page
    .getByRole("combobox", { name: "Giao diện", exact: true })
    .selectOption("system");
  await expect(bell(page)).toHaveAccessibleName("Câu hỏi chờ trả lời · 1");
  await expect(other).toHaveTitle(/^\(1\)/);

  await page.setViewportSize({ width: 1090, height: 730 });
  await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
  await bell(page).click();
  await expect(inbox(page)).toBeInViewport({ ratio: 0.9 });
  await expect(inbox(page)).toContainText("Dự án hóa đơn");
  await expect(inbox(page).locator("time")).toHaveCount(1);
  await expect(preference(page)).toBeDisabled();
  await page.setViewportSize({ width: 320, height: 720 });
  for (const colorScheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme });
    const report = await new AxeBuilder({ page }).analyze();
    expect(
      report.violations.map((v) => [v.id, v.nodes.map((n) => n.target)]),
    ).toEqual([]);
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBeLessThanOrEqual(320);
  }

  await bell(page).focus();
  await page.keyboard.press("Escape");
  await expect(bell(page)).toBeFocused();
  await page.keyboard.press("Enter");
  const link = inbox(page).getByRole("button", {
    name: /Planner · .*Nhập hóa đơn/,
  });
  await link.press("Enter");
  const dialog = page.getByRole("dialog");
  const answer = dialog.getByRole("textbox", { name: "Câu trả lời" });
  await expect(dialog).toContainText("Chọn định dạng nào?");
  await expect(answer).toBeFocused();
  await bell(other).click();
  await inbox(other)
    .getByRole("button", { name: /Planner/ })
    .click();
  const otherDialog = other.getByRole("dialog");
  await otherDialog
    .getByRole("textbox", { name: "Câu trả lời" })
    .fill("JSON đang soạn");
  expect(
    await (await page.request.get(source.root + "/attempts")).json(),
  ).toHaveLength(1);
  await answer.fill("CSV UTF-8");
  await dialog.getByRole("button", { name: "Trả lời và tiếp tục" }).click();
  await expect(dialog).toContainText("Câu hỏi đã chọn không còn chờ trả lời.");
  await expect(page).not.toHaveTitle(/^\(1\)/);
  await expect(other).not.toHaveTitle(/^\(1\)/);
  await otherDialog.getByText("Bản nháp chưa gửi của câu hỏi trước").click();
  await expect(otherDialog.getByText("JSON đang soạn")).toBeVisible();
  expect(
    await (await page.request.get(source.root + "/attempts")).json(),
  ).toHaveLength(2);
  await page.keyboard.press("Escape");
  await expect(project).toHaveValue(selected.id);
});

type Notice = { title: string; body: string; onclick?: () => void };
type NotificationFixture = {
  hidden: boolean;
  permission: NotificationPermission;
  next: NotificationPermission;
  prompts: number;
  notices: Notice[];
  throws: boolean;
};
declare global {
  interface Window {
    notificationFixture: NotificationFixture;
  }
}

function mockNotifications() {
  const state: NotificationFixture = {
    hidden: false,
    permission: "default",
    next: "denied",
    prompts: 0,
    notices: [],
    throws: false,
  };
  window.notificationFixture = state;
  Object.defineProperty(document, "hidden", { get: () => state.hidden });
  class BrowserNotification {
    static get permission() {
      return state.permission;
    }
    static async requestPermission() {
      state.prompts++;
      return (state.permission = state.next);
    }
    constructor(
      public title: string,
      options: NotificationOptions,
    ) {
      if (state.throws) throw new Error("Notifications unavailable");
      this.body = options.body ?? "";
      state.notices.push(this);
    }
    body: string;
    close() {}
  }
  Object.defineProperty(window, "Notification", { value: BrowserNotification });
}

test("background notifications are opt-in, private, and deduplicated across windows and attempts", async ({
  page,
  context,
}) => {
  await context.addInitScript(mockNotifications);
  await login(page);
  const source = await fixture(page, "Dự án kín");
  await page.goto("/#/help");
  await bell(page).click();
  await expect(preference(page)).not.toBeChecked();
  expect(await page.evaluate(() => window.notificationFixture.prompts)).toBe(0);
  await preference(page).click();
  await expect(inbox(page)).toContainText("Trình duyệt đã chặn thông báo");
  expect(await page.evaluate(() => window.notificationFixture.prompts)).toBe(1);
  await expect(preference(page)).not.toBeChecked();
  await page.evaluate(() => {
    window.notificationFixture.permission = "default";
    window.notificationFixture.next = "granted";
  });
  await preference(page).click();
  await expect(preference(page)).toBeChecked();

  const other = await context.newPage();
  await other.goto("/#/sessions");
  await bell(other).click();
  await expect(preference(other)).toBeChecked();
  for (const tab of [page, other]) {
    await tab.evaluate(() => {
      window.notificationFixture.hidden = true;
      window.notificationFixture.permission = "granted";
    });
  }
  await reply(page, source.planner, {
    summary: "Hai bước nhập",
    steps: ["Đọc CSV", "Kiểm tra hóa đơn"].map((title) => ({
      title,
      description: "Xử lý dữ liệu",
      criteria: "Có kiểm thử",
      depends_on: [],
    })),
  });
  const proposed = await (await page.request.get(source.path)).json();
  const approved = await (
    await page.request.post(source.path + "/approve", {
      headers,
      data: {
        steps: proposed.steps,
        summary: proposed.summary,
        proposal_id: proposed.proposal_id,
      },
    })
  ).json();
  const second = approved.items[2].attempt_id;
  await reply(page, second, { question: "Dữ liệu bí mật thử nghiệm?" });
  const noticeCounts = () =>
    Promise.all(
      [page, other].map((tab) =>
        tab.evaluate(() => window.notificationFixture.notices.length),
      ),
    );
  await expect
    .poll(async () => (await noticeCounts()).reduce((a, b) => a + b), {
      timeout: 9000,
    })
    .toBe(1);
  await expect(other).toHaveTitle(/^\(1\)/);
  await expect(page).toHaveTitle(/^\(1\)/);
  const [first] = await noticeCounts();
  const recipient = first ? page : other;
  const inactive = first ? other : page;
  const nextPoll = inactive.waitForResponse("**" + feed);
  await nextPoll;
  expect((await noticeCounts()).reduce((a, b) => a + b)).toBe(1);
  const displayed = await recipient.evaluate(() => {
    const { title, body } = window.notificationFixture.notices[0];
    return { title, body, storage: JSON.stringify(localStorage) };
  });
  expect(displayed).toMatchObject({
    title: "SWE-Agent-Factory",
    body: "Agent đang chờ bạn trả lời.",
  });
  expect(displayed.storage).not.toMatch(
    /Dữ liệu bí mật|Dự án kín|Nhập hóa đơn|Kiểm tra hóa đơn/,
  );
  await recipient.evaluate(() =>
    window.notificationFixture.notices[0].onclick?.(),
  );
  const dialog = recipient.getByRole("dialog");
  await expect(dialog).toContainText("Bước 2 · Kiểm tra hóa đơn");
  const answer = dialog.getByRole("textbox", { name: "Câu trả lời" });
  await expect(answer).toBeFocused();
  await inactive.reload();
  await expect(inactive).toHaveTitle(/^\(1\)/);
  await expect(
    inactive.getByText("Có câu hỏi mới cần bạn trả lời."),
  ).toHaveCount(0);
  await inactive.evaluate(() => {
    window.notificationFixture.hidden = true;
  });
  await answer.fill("Dùng dữ liệu tổng hợp");
  await dialog.getByRole("button", { name: "Trả lời và tiếp tục" }).click();
  await expect(inactive).not.toHaveTitle(/^\(1\)/);
  const after = await (await page.request.get(source.path)).json();
  const followup = after.items[2].attempt_id;
  expect(followup).not.toBe(second);
  await recipient.keyboard.press("Escape");
  await recipient.evaluate(() => {
    window.notificationFixture.throws = true;
  });
  await reply(page, followup, { question: "Cùng bước có câu hỏi mới?" });
  await expect(
    recipient.getByText("Có câu hỏi mới cần bạn trả lời."),
  ).toBeVisible({ timeout: 9000 });
  await recipient
    .getByRole("button", { name: "Mở câu hỏi", exact: true })
    .click();
  await expect(dialog).toContainText("Cùng bước có câu hỏi mới?");
  await dialog
    .getByRole("textbox", { name: "Câu trả lời" })
    .fill("Có thể tiếp tục");
  await dialog.getByRole("button", { name: "Trả lời và tiếp tục" }).click();
  await expect(recipient).not.toHaveTitle(/^\(1\)/);
  await recipient.keyboard.press("Escape");
  await preference(recipient).uncheck();
  await bell(inactive).click();
  await expect(preference(inactive)).not.toBeChecked();
});

test("viewer, revoked operator and another account cannot see or answer a private question", async ({
  page,
  browser,
  baseURL,
}) => {
  await login(page);
  const source = await fixture(page, "Dự án giới hạn");
  await reply(page, source.planner, { question: "Câu hỏi nội bộ?" });
  const grant = source.root + "/members/alice";
  const setRole = async (role: string) => {
    expect(
      (await page.request.put(grant, { headers, data: { role } })).ok(),
    ).toBeTruthy();
  };
  await setRole("viewer");
  const context = await browser.newContext({ baseURL });
  let release = () => {};
  const delayed = new Promise<void>((resolve) => {
    release = resolve;
  });
  try {
    const member = await context.newPage();
    expect((await member.request.get(feed)).status()).toBe(401);
    await login(member, "alice");
    await member.goto("/#/help");
    await bell(member).click();
    await expect(inbox(member)).toContainText("Không có câu hỏi");
    expect((await (await member.request.get(feed)).json()).questions).toEqual(
      [],
    );
    await setRole("operator");
    await expect(bell(member)).toHaveAccessibleName("Câu hỏi chờ trả lời · 1", {
      timeout: 9000,
    });
    await inbox(member)
      .getByRole("button", { name: /Planner/ })
      .click();
    const dialog = member.getByRole("dialog");
    await expect(dialog).toContainText("Câu hỏi nội bộ?");
    let captured = () => {};
    const arrived = new Promise<void>((resolve) => {
      captured = resolve;
    });
    await member.route(
      "**" + feed,
      async (route) => {
        const response = await route.fetch();
        expect((await response.json()).questions).toHaveLength(1);
        captured();
        await delayed;
        await route.fulfill({
          response,
          headers: { ...response.headers(), "x-test-delayed": "1" },
        });
      },
      { times: 1 },
    );
    const refresh = () =>
      member.evaluate(() =>
        window.dispatchEvent(
          new StorageEvent("storage", { key: "factory-plan-answers-changed" }),
        ),
      );
    await refresh();
    await arrived;
    await page.request.delete(grant, { headers });
    await refresh();
    await expect(dialog).toContainText("Bạn không còn quyền trả lời");
    const stale = member.waitForResponse(
      (r) => r.headers()["x-test-delayed"] === "1",
    );
    release();
    await stale;
    await expect(member).not.toHaveTitle(/^\(1\)/);
    await expect(dialog).not.toContainText("Câu hỏi nội bộ?");
    const answer = await member.request.post(source.path + "/answers", {
      headers,
      data: { attempt_id: source.planner, answer: "Hidden" },
    });
    expect(answer.status()).toBe(403);
    await login(member, "member");
    expect((await (await member.request.get(feed)).json()).questions).toEqual(
      [],
    );
  } finally {
    release();
    await context.close();
  }
});

test("a direct question reaches the bell and the next attempt exactly once", async ({
  page,
}) => {
  await login(page);
  const { root, run } = await fixture(page, "Công việc trực tiếp");
  const item = await (
    await page.request.post(root + "/tasks", {
      headers,
      data: { title: "Báo cáo tuần", criteria: "Chờ ngày xác nhận" },
    })
  ).json();
  const { id } = await (
    await page.request.post(root + "/tasks/" + item.id + "/dispatch", {
      headers,
      data: {
        version: item.version,
        run_id: run.id,
        runtime: "codex",
        idempotency_key: "direct-question-ui",
      },
    })
  ).json();
  await reply(page, id, { question: "Bạn chọn ngày nào?" });
  await page.goto("/#/help");
  await expect(bell(page)).toHaveAccessibleName("Câu hỏi chờ trả lời · 1");
  await bell(page).click();
  await inbox(page)
    .getByRole("button", { name: /Agent · Báo cáo tuần/ })
    .click();
  const dlg = page.getByRole("dialog", { name: "Agent cần bạn trả lời" });
  await expect(dlg).toContainText("Bạn chọn ngày nào?");
  const answer = dlg.getByRole("textbox", { name: "Câu trả lời" });
  await expect(answer).toBeFocused();
  await answer.fill("Thứ Sáu");
  await dlg.getByRole("button", { name: "Trả lời và tiếp tục" }).click();
  await expect
    .poll(
      async () =>
        (await (await page.request.get(feed)).json()).questions.length,
    )
    .toBe(0);
  const attempts = (
    await (await page.request.get(root + "/attempts")).json()
  ).filter((a: { task_id: string }) => a.task_id === item.id);
  expect(attempts.map((a: { status: string }) => a.status)).toEqual([
    "queued",
    "question",
  ]);
  expect(
    await page.request
      .get(root + "/attempts/" + id + "/question")
      .then((r) => r.status()),
  ).toBe(409);
});
