import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

test("Kanban reorders locally without bypassing dispatch or acceptance", async ({
  page,
}, info) => {
  await page.setViewportSize({ width: 1440, height: 940 });
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const post = async (path: string, data: object) => {
    const response = await page.request.post("/api" + path, {
      headers: { "x-factory-request": "1" },
      data,
    });
    expect(response.ok()).toBeTruthy();
    return response.json();
  };
  await post("/login", {
    username: "operator",
    password: "browser-tests-only-123",
  });
  const system = await (await page.request.get("/api/system")).json();
  const { id } = await post("/projects", {
    name: "Kanban",
    repository: system.repository_root + "/fixture",
    checks: [["python3", "-V"]],
  });
  const path = "/projects/" + id + "/tasks";
  const items = [];
  for (const title of [
    "Kiểm tra bản phát hành",
    "Đọc lại tiêu chí",
    "Chuẩn bị kiểm thử",
  ]) {
    items.unshift(
      await post(path, { title, criteria: "Chờ xác nhận của người vận hành." }),
    );
  }
  await page.goto("/#/tasks");
  await page.getByRole("combobox", { name: "Chọn dự án" }).selectOption(id);
  const board = page.locator(".task-board");
  const queue = board.locator('[data-lane="waiting"]');
  const cards = queue.locator(".board-card");
  const titles = cards.locator(".board-title");
  const [a, b, c] = items.map((t) => t.title);
  await expect(titles).toHaveText([a, b, c]);
  await board.scrollIntoViewIfNeeded();
  await cards.first().locator(".board-face").dragTo(cards.nth(1));
  await expect(titles).toHaveText([b, a, c]);
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await page.reload();
  await expect(titles).toHaveText([b, a, c]);

  const face = cards.filter({ hasText: a }).locator(".board-face");
  await face.press("Alt+ArrowUp");
  await expect(titles).toHaveText([a, b, c]);
  await expect(face).toBeFocused();
  await cards.first().locator(".board-grip").click();
  await board.getByRole("button", { name: "Di chuyển xuống" }).click();
  await expect(titles).toHaveText([b, a, c]);
  await page.keyboard.press("Escape");

  const stored = await page.evaluate(
    (id) => localStorage.getItem("factory-board:" + id + ":direct:waiting"),
    id,
  );
  expect(JSON.parse(stored!)).toEqual([items[1].id, items[0].id, items[2].id]);

  await board.scrollIntoViewIfNeeded();
  await face.dragTo(board.locator('[data-lane="done"]'));
  await expect(board.locator(".board-status")).toContainText("vẫn giữ nguyên");
  await expect(titles).toHaveText([b, a, c]);
  await face.dragTo(board.locator('[data-lane="active"]'));
  const dialog = page.getByRole("dialog", {
    name: "Công việc " + items[0].id.slice(0, 8),
  });
  await expect(dialog).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(dialog).not.toBeVisible();
  const records = await (await page.request.get("/api" + path)).json();
  expect(records.map((t: { status: string }) => t.status)).toEqual([
    "backlog",
    "backlog",
    "backlog",
  ]);
  await expect(titles).toHaveText([b, a, c]);

  await page.emulateMedia({ reducedMotion: "reduce" });
  for (const width of [1440, 320]) {
    await page.setViewportSize({ width, height: 840 });
    expect(
      await board.evaluate(
        (el) => el.getBoundingClientRect().right <= window.innerWidth + 1,
      ),
    ).toBeTruthy();
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth + 1,
      ),
    ).toBeTruthy();
    const axe = await new AxeBuilder({ page }).include(".task-board").analyze();
    expect(axe.violations).toEqual([]);
    await board.screenshot({
      path: info.outputPath("kanban-" + width + ".png"),
    });
  }
  expect(errors).toEqual([]);
});
