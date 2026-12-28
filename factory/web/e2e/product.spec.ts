import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

test("owners record individual observations before approving a product revision", async ({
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
    name: "Đo kết quả sản phẩm",
    repository: system.repository_root + "/fixture",
    checks: [["python3", "-V"]],
  });
  const root = "/api/projects/" + project.id;
  await page.goto("/#/tasks");
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(project.id);
  await page.getByRole("button", { name: "Danh sách", exact: true }).click();
  await page.getByRole("button", { name: "Cấu hình", exact: true }).click();
  const modal = page.getByRole("dialog");
  await modal
    .getByLabel(/Bắt buộc đối chiếu từng tiêu chí/)
    .check({ timeout: 4500 });
  await modal.getByRole("button", { name: "Lưu cấu hình" }).click();
  await expect(modal).not.toBeVisible();
  const item = await post(root + "/tasks", {
    title: "Lọc kết quả",
    criteria: "Giữ bộ lọc khi quay lại\nHiện thông báo khi không có kết quả",
  });
  const attempt = await post(root + "/tasks/" + item.id + "/dispatch", {
    version: item.version,
    runtime: "checks",
    idempotency_key: "product-check-again",
  });
  await expect
    .poll(
      async () =>
        (
          await (
            await page.request.get(root + "/attempts/" + attempt.id)
          ).json()
        ).status,
      { timeout: 15000 },
    )
    .toBe("review");
  const open = async () => {
    await page
      .getByRole("row")
      .filter({ hasText: item.title })
      .getByRole("button", { name: "Xem attempt" })
      .click();
  };
  await open();
  const section = modal.getByRole("region", { name: "Nghiệm thu sản phẩm" });
  const accept = modal.getByRole("button", { name: /Nghiệm thu revision/ });
  await expect(section).toContainText("0/2 tiêu chí đạt");
  await modal.getByLabel("Lý do nghiệm thu").fill("Đã xem toàn bộ thay đổi");
  await expect(accept).toBeDisabled();
  const rows = section.getByRole("group");
  const save = section.getByRole("button", { name: "Lưu đánh giá" });
  await rows.first().getByLabel("Kết quả").selectOption("pass");
  await expect(save).toBeDisabled();
  await rows
    .first()
    .getByLabel("Bằng chứng")
    .fill("Bộ lọc được giữ nguyên khi quay lại");
  await rows.first().getByLabel("Đối chiếu").selectOption("0");
  await save.click();
  await expect(section).toContainText("1/2 tiêu chí đạt");
  await expect(accept).toBeDisabled();
  await page.keyboard.press("Escape");
  await open();
  await expect(rows.first().getByLabel("Bằng chứng")).toHaveValue(
    "Bộ lọc được giữ nguyên khi quay lại",
  );
  await rows.nth(1).getByLabel("Kết quả").selectOption("pass");
  await rows
    .nth(1)
    .getByLabel("Bằng chứng")
    .fill("Từ khóa lạ trả danh sách trống, có hướng dẫn");
  await save.click();
  await expect(section).toContainText("2/2 tiêu chí đạt");
  await modal.getByLabel("Lý do nghiệm thu").fill("Đối chiếu đúng hai ví dụ");
  await expect(accept).toBeEnabled();
  await rows.first().getByLabel("Kết quả").selectOption("fail");
  await expect(accept).toBeDisabled();
  await section.getByRole("button", { name: "Bỏ thay đổi" }).click();
  await expect(accept).toBeEnabled();
  for (const width of [1440, 360]) {
    await page.setViewportSize({ width, height: width === 360 ? 1200 : 840 });
    expect(
      await section.evaluate((el) => el.scrollWidth <= el.clientWidth + 1),
    ).toBeTruthy();
    await section.screenshot({
      path: info.outputPath("product-" + width + ".png"),
    });
  }
  expect(
    (await new AxeBuilder({ page }).analyze()).violations.map((v) => [
      v.id,
      v.nodes[0].target,
    ]),
  ).toEqual([]);
  await accept.click();
  await expect(modal).not.toBeVisible();
  await expect
    .poll(
      async () =>
        (await (await page.request.get(root + "/progress")).json()).accepted,
    )
    .toBe(1);
  await open();
  const bundle = modal.getByRole("region", { name: "Gói bàn giao" });
  await bundle.getByRole("button", { name: "Xem gói bàn giao" }).click();
  await expect(bundle).toContainText("1 kiểm tra đạt trên head");
  await expect(bundle).toContainText("2 tiêu chí đạt (đánh giá v2)");
});
