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
