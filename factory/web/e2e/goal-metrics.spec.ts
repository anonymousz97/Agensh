import { expect, test } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

test("progress and token burn share scoped goals and provide a keyboard link to the exact attempt", async ({
  page,
}) => {
  const headers = { "x-factory-request": "1" };
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const { project, attempt, run } = await (
    await page.request.post("/__test__/metered-project", { headers })
  ).json();
  await page.goto("/#/progress");
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(project);
  const panel = page.getByRole("region", { name: "Mức tự chủ của Factory" });
  await expect(panel).toContainText("0/1");
  await expect(panel).toContainText("1 bị chặn");
  await panel.locator("summary").click();
  const entry = panel.getByRole("button", { name: "Measured task" });
  await entry.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("dialog")).toContainText(attempt.slice(0, 8));
  await page.keyboard.press("Escape");
  await expect(entry).toBeFocused();
  await page
    .getByRole("region", { name: "Project Run" })
    .getByRole("combobox")
    .selectOption(run);
  await expect(panel).toContainText("0/1");
  await page.goto("/#/usage");
  const costs = page.getByRole("region", { name: "Token theo mục tiêu" });
  await costs.locator("summary").click();
  await expect(costs).toContainText("Measured task");
  await expect(costs).toContainText("300.000");
  await expect(costs).not.toContainText("final-evaluation");
  await page.setViewportSize({ width: 375, height: 812 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    375,
  );
  expect(
    (await new AxeBuilder({ page }).include(".goal-metrics").analyze())
      .violations,
  ).toEqual([]);
  await page.getByLabel("Cửa sổ usage").selectOption({ index: 1 });
  await expect(costs).toHaveCount(0);
});
