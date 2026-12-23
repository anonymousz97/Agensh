import { test, expect } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

test("reload pins a real pair across projects and rejects invalid Git links", async ({
  page,
}) => {
  const headers = { "x-factory-request": "1" };
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const { id, base, head } = await (
    await page.request.post("/__test__/git-project", { headers })
  ).json();
  const url = "/#/git?project=" + id + "&base=" + base + "&head=" + head;
  await page.goto(url);
  const diff = page.getByRole("region", { name: "So sánh revision" });
  await expect(diff).toContainText("+Feature from the side branch");
  await page.goto(url + "bad");
  await expect(diff).toContainText("Liên kết cần đủ hai SHA");
  await expect(diff.locator("pre")).toHaveCount(0);
  await page.goto(url.replace(id, "1".repeat(32)));
  await expect(page.getByText(/Liên kết thuộc dự án khác/)).toBeVisible();
  await expect(page.locator(".diff")).toHaveCount(0);
});
test("Git history, parent graph, page cursors and shareable pinned patch", async ({
  page,
}) => {
  const headers = { "x-factory-request": "1" };
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const { id, head, base, feature } = await (
    await page.request.post("/__test__/git-project", { headers })
  ).json();
  await page.goto("/#/git");
  await page.getByRole("combobox", { name: "Chọn dự án" }).selectOption(id);
  const commits = page.getByRole("region", { name: "Lịch sử commit" });
  await expect(commits.locator("svg")).toBeVisible();
  await expect(commits.locator("svg path").first()).toHaveAttribute(
    "d",
    /^M6 27 C/,
  );
  await expect(commits.locator("svg path").nth(1)).toBeVisible();
  await expect(
    page.getByRole("region", { name: "Đồng bộ nguồn" }),
  ).toContainText("Đã đồng bộ");
  await page.screenshot({
    path: "test-results/git-history.png",
    fullPage: true,
  });
  await expect(commits.locator(".commit").first()).toContainText(
    feature.slice(0, 8),
  );
  await commits.getByRole("button", { name: "Commit cũ hơn" }).click();
  await expect(commits).toContainText("Graph origin");
  await commits.getByRole("button", { name: "Commit mới hơn" }).click();
  const link = commits.getByRole("link", { name: /Merge to release/ }).first();
  await link.focus();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(
    new RegExp("#/git\\?project=" + id + "&base=" + base + "&head=" + head),
  );
  const diff = page.getByRole("region", { name: "So sánh revision" });
  await expect(diff).toContainText("+Feature from the side branch");
  await page.reload();
  await expect(diff).toContainText("+Feature from the side branch");
  await page.getByRole("button", { name: "Nhánh sau" }).click();
  await expect(page.locator(".branches")).toContainText("topic/41");
  await page.getByLabel("Tìm nhánh").fill("topic/40");
  await expect(page.locator(".branches li")).toHaveCount(1);
  await expect(page.locator(".branches")).toContainText("topic/40");
  await page.setViewportSize({ width: 320, height: 850 });
  await expect(commits.locator("svg")).not.toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    320,
  );
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
});
