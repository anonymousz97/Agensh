import { expect, test } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

test("expired local run can be renewed once after the owner confirms", async ({
  page,
}) => {
  const headers = { "x-factory-request": "1" };
  const post = async (path: string, data: unknown) => {
    const result = await page.request.post("/api" + path, { data, headers });
    expect(result.ok()).toBeTruthy();
    return result.json();
  };
  await post("/login", {
    username: "operator",
    password: "browser-tests-only-123",
  });
  const { repository_root } = await (
    await page.request.get("/api/system")
  ).json();
  const project = await post("/projects", {
    name: "Renew work",
    repository: repository_root + "/fixture",
    checks: [["git", "diff", "--check"]],
  });
  const path = "/projects/" + project.id + "/runs";
  const run = await post(path, {
    name: "Timed run",
    runtime: "checks",
    duration: 3,
  });
  const record = path + "/" + run.id;
  const read = async () => (await page.request.get("/api" + record)).json();
  await post(record + "/commands", {
    action: "start",
    version: run.version,
    idempotency_key: "renew-browser-start",
  });
  await expect
    .poll(async () => (await read()).state, { timeout: 25000 })
    .toBe("stopped");
  const before = await read();
  expect(before.reason).toBe("deadline");
  await page.goto("/#/tasks");
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(project.id);
  await page
    .getByRole("combobox", { name: "Project Run" })
    .selectOption(run.id);
  const open = page.getByRole("button", { name: "Gia hạn run", exact: true });
  await open.click();
  const dialog = page.getByRole("dialog", { name: "Gia hạn run đã hết giờ" });
  await expect(dialog).toContainText("3 giây");
  await expect(dialog).toContainText("giữ nguyên");
  await page.keyboard.press("Escape");
  await expect(dialog).not.toBeVisible();
  expect((await read()).version).toBe(run.version + 1);
  await page.setViewportSize({ width: 390, height: 840 });
  await open.click();
  await expect(dialog).toBeVisible();
  expect(
    (await new AxeBuilder({ page }).include("dialog").analyze()).violations,
  ).toEqual([]);
  await dialog.getByRole("button", { name: "Gia hạn và kiểm tra lại" }).click();
  await expect(dialog).not.toBeVisible();
  await expect.poll(async () => (await read()).version).toBe(run.version + 2);
  const after = await read();
  expect(after.started_at).toBe(before.started_at);
  expect(after.renewed_at).toBeGreaterThanOrEqual(before.ended_at);
  expect(after.used_tokens).toBe(before.used_tokens);
  const history = await (
    await page.request.get("/api" + record + "/commands")
  ).json();
  expect(
    history.filter((c: { action: string }) => c.action === "renew"),
  ).toHaveLength(1);
});
