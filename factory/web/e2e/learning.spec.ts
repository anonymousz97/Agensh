import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

test("an owner can trace, activate and retire an accepted observation", async ({
  page,
}, info) => {
  const headers = { "x-factory-request": "1" };
  const post = async (url: string, data: object) => {
    const response = await page.request.post(url, { headers, data });
    expect(response.ok()).toBeTruthy();
    return response.json();
  };
  await post("/api/login", {
    username: "operator",
    password: "browser-tests-only-123",
  });
  const system = await (await page.request.get("/api/system")).json();
  const project = await post("/api/projects", {
    name: "Kinh nghiệm kiểm thử",
    repository: system.repository_root + "/fixture",
    checks: [["python3", "-V"]],
  });
  const root = "/api/projects/" + project.id;
  const task = await post(root + "/tasks", {
    title: "Đọc phiên bản Python",
    criteria: "In được phiên bản khi chạy ở môi trường sạch",
    agent: { kind: "test" },
  });
  const row = await post(root + "/tasks/" + task.id + "/dispatch", {
    version: task.version,
    runtime: "checks",
    idempotency_key: "lesson-check-delivery",
  });
  const read = async () =>
    (await page.request.get(root + "/attempts/" + row.id)).json();
  await expect
    .poll(async () => (await read()).status, { timeout: 18000 })
    .toBe("review");
  await post(root + "/attempts/" + row.id + "/accept", {
    head_sha: (await read()).head_sha,
    reason: "Đã xác nhận phiên bản Python",
  });
  await page.goto("/#/tasks");
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(project.id);
  await page.getByRole("button", { name: "Danh sách", exact: true }).click();
  await page
    .getByRole("row")
    .filter({ hasText: task.title })
    .getByRole("button", { name: "Xem attempt" })
    .click();
  const modal = page.getByRole("dialog");
  await modal.getByText(/Ghi lại bài học từ lượt đã nghiệm thu/).click();
  const observation = modal.getByLabel("Điều đã kiểm chứng");
  await observation.fill("token=invalid-private-example");
  await modal.getByRole("button", { name: "Lưu đề xuất" }).click();
  await expect(
    modal.getByRole("alert").filter({ hasText: "credentials" }),
  ).toBeVisible();
  const note = "Lệnh in phiên bản thành công khi chưa cài thư viện dự án.";
  await observation.fill(note);
  await modal.getByRole("button", { name: "Lưu đề xuất" }).click();
  await expect(modal).toContainText("Chờ xác minh");
  await page.keyboard.press("Escape");
  await page.goto("/#/agents");
  const tab = page.getByRole("button", { name: "Bài học", exact: true });
  await tab.click();
  const shelf = page.getByRole("region", { name: "Bài học dự án" });
  const entry = shelf.getByRole("article");
  await expect(entry).toContainText(note);
  await expect(entry).toContainText("Kiểm thử");
  await entry.getByRole("button", { name: /Xem nguồn/ }).click();
  await expect(modal).toContainText(task.title);
  await page.keyboard.press("Escape");
  const activate = entry.getByRole("button", { name: "Xác minh", exact: true });
  await activate.focus();
  await page.keyboard.press("Enter");
  await expect(entry).toContainText("Chờ xác minh");
  await entry.getByRole("button", { name: "Cho phép dùng lại" }).click();
  await expect(entry).toContainText("Đã xác minh");
  await page.reload();
  await tab.click();
  await expect(entry).toContainText("Đã xác minh");
  for (const width of [1440, 360]) {
    await page.setViewportSize({ width, height: width === 360 ? 1060 : 840 });
    expect(
      await shelf.evaluate((el) => el.scrollWidth <= el.clientWidth + 1),
    ).toBeTruthy();
    await shelf.screenshot({
      path: info.outputPath("learning-" + width + ".png"),
    });
  }
  expect(
    (await new AxeBuilder({ page }).analyze()).violations.map((v) => [
      v.id,
      v.nodes[0].target,
    ]),
  ).toEqual([]);
  await entry.getByRole("button", { name: "Lưu trữ", exact: true }).click();
  await entry.getByRole("button", { name: "Ngừng cấp bài học" }).click();
  await expect(shelf).toContainText("Chưa có bài học đang dùng");
  await shelf.getByRole("button", { name: "Xem đã lưu trữ" }).click();
  await expect(entry).toContainText("Đã lưu trữ");
  await expect(
    entry.getByRole("button", { name: "Xác minh", exact: true }),
  ).toHaveCount(0);
  await expect.poll(async () => (await read()).task_accepted).toBe(true);
});
