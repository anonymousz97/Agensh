import { expect, test } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

test("A large goal is one read-only request and stays queued on an unstarted run", async ({
  page,
}) => {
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
        name: "Planner UI",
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
  const open = page.getByRole("button", { name: "Giao việc lớn", exact: true });
  await open.click();
  const dialog = page.getByRole("dialog");
  const goal = dialog.getByLabel("Mục tiêu", { exact: true });
  await goal.fill("Nhập dữ liệu hóa đơn từ CSV, xử lý dữ liệu không hợp lệ.");
  await dialog.getByLabel("Run phân tích và thực thi").selectOption(run.id);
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
  await page.keyboard.press("Escape");
  await expect(
    page.getByRole("row").filter({ hasText: "Lập kế hoạch" }),
  ).toHaveCount(0);
});
