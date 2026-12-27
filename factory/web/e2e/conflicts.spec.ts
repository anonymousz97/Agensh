import { test, expect } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

test("claim collision, conflict, assignment and verified repair", async ({
  page,
}) => {
  const headers = { "x-factory-request": "1" };
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const { id } = await (
    await page.request.post("/__test__/conflict-project", { headers })
  ).json();
  const root = "/api/projects/" + id;
  await page.request.put(root + "/members/alice", {
    headers,
    data: { role: "operator" },
  });
  const t = await (
    await page.request.post(root + "/tasks", {
      headers,
      data: { title: "Build queue", criteria: "Checks pass" },
    })
  ).json();
  for (const key of ["primary", "collision"]) {
    const response = await page.request.post(
      root + "/tasks/" + t.id + "/dispatch",
      {
        headers,
        data: {
          runtime: "checks",
          idempotency_key: "browser-" + key,
          version: 1,
        },
      },
    );
    expect(response.status()).toBe(key === "primary" ? 202 : 409);
  }
  await page.goto("/#/conflicts");
  await page.getByRole("combobox", { name: "Chọn dự án" }).selectOption(id);
  const audit = page.getByRole("region", { name: "Tranh chấp giao việc" });
  await expect(audit).toContainText("Build queue");
  await page
    .getByRole("combobox", { name: "Base", exact: true })
    .selectOption("left");
  await page
    .getByRole("combobox", { name: "Head", exact: true })
    .selectOption("right");
  await page.getByRole("button", { name: "Kiểm tra hai revision" }).click();
  const queue = page.getByRole("region", { name: "Kết quả kiểm tra Git" });
  await expect(queue).toContainText("Conflict xác nhận", { timeout: 15000 });
  await expect(queue).toContainText("README.md");
  await queue.getByLabel("Phân công xử lý").selectOption("alice");
  await queue.getByRole("button", { name: "Giao xử lý" }).click();
  await expect(queue).toContainText("Phụ trách · alice");
  await page.getByLabel("Lọc theo người phụ trách").selectOption("alice");
  await expect(queue).toContainText("README.md");
  const { sha } = await (
    await page.request.post("/__test__/conflict-repair/" + id, { headers })
  ).json();
  await expect(queue).toContainText("Nhánh đã đổi", { timeout: 11000 });
  await queue.getByRole("button", { name: "Kiểm tra lại" }).click();
  await expect(page.getByLabel("Lọc theo người phụ trách")).toHaveValue("");
  await page.getByLabel("Lọc kết quả Git").selectOption("resolved");
  await expect(queue).toContainText("Đã xử lý", { timeout: 15000 });
  await expect(queue).toContainText(sha.slice(0, 8));
  await page.setViewportSize({ width: 320, height: 900 });
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toEqual(320);
  expect(
    (await new AxeBuilder({ page }).analyze()).violations.map((v) => [
      v.id,
      v.nodes[0].target,
    ]),
  ).toEqual([]);
  await queue.getByRole("link", { name: "Xem diff đã kiểm tra lại" }).click();
  await expect(
    page.getByRole("region", { name: "So sánh revision" }),
  ).toContainText("+right");
});

test("multi-input conflicts link to the actual merge without inventing a branch pair", async ({
  page,
}) => {
  const headers = { "x-factory-request": "1" };
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const created = await page.request.post(
    "/__test__/conflict-project?multi=true",
    { headers },
  );
  expect(created.ok()).toBeTruthy();
  const { id, attempt } = await created.json();
  await page.goto("/#/conflicts");
  await page.getByRole("combobox", { name: "Chọn dự án" }).selectOption(id);
  const group = page.getByRole("region", { name: "Ghép nhiều nhánh" });
  await expect(group).toContainText("Combine independent branches");
  await expect(group).toContainText("3 nhánh");
  await group.locator("summary").click();
  await expect(group).toContainText("README.md");
  await expect(group.locator("code")).toHaveCount(3);
  const open = group.getByRole("button", {
    name: "Xem lần ghép " + attempt.slice(0, 8),
  });
  await open.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("dialog")).toContainText(attempt.slice(0, 8));
  await page.keyboard.press("Escape");
  await expect(open).toBeFocused();
  await page.setViewportSize({ width: 375, height: 812 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    375,
  );
});
