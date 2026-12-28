import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

test("owner enables affected CI and reviews the early results independently of acceptance", async ({
  page,
}, info) => {
  const headers = { "x-factory-request": "1" };
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const { id, sha } = await (
    await page.request.post("/__test__/affected-ci", { headers })
  ).json();
  await page.goto("/#/git");
  await page.getByRole("combobox", { name: "Chọn dự án" }).selectOption(id);
  await page.getByRole("button", { name: "Cấu hình", exact: true }).click();
  const dialog = page.getByRole("dialog");
  const optIn = dialog.getByRole("checkbox", { name: /Affected CI/ });
  await expect(optIn).not.toBeChecked();
  await optIn.press("Space");
  await expect(optIn).toBeChecked();
  await dialog.getByRole("button", { name: "Lưu cấu hình" }).click();
  await expect(dialog).not.toBeVisible();
  expect(
    (await (await page.request.get("/api/projects/" + id)).json()).affected_ci,
  ).toBe(true);

  const panel = page.getByRole("region", { name: "Đồng bộ nguồn" });
  await expect(panel).toContainText(sha.slice(0, 8));
  await panel.getByRole("button", { name: "Đồng bộ và kiểm tra" }).click();
  await expect(panel).toContainText("Chờ nghiệm thu", { timeout: 20000 });
  await panel.getByRole("button", { name: "Xem lượt đồng bộ" }).click();
  const report = dialog.getByLabel("Affected CI", { exact: true });
  await expect(report).toContainText("Git phát hiện lỗi");
  await expect(report.locator("summary")).toContainText("Ưu tiên 1/1 đạt");
  await report.locator("summary").press("Enter");
  await expect(report).toContainText("Skills");
  await expect(report).toContainText(sha.slice(0, 8));
  await expect(report).toContainText("Lệnh 2 đạt");
  await expect(dialog).toContainText("2/2 đạt");
  await expect(
    dialog.getByRole("button", { name: "Nghiệm thu revision" }),
  ).toBeVisible();
  for (const width of [1280, 320]) {
    await page.setViewportSize({ width, height: 850 });
    expect(
      await report.evaluate((el) => el.scrollWidth <= el.clientWidth + 1),
    ).toBe(true);
    await report.screenshot({
      path: info.outputPath("affected-ci-" + width + ".png"),
    });
    expect(
      (
        await new AxeBuilder({ page })
          .include('[aria-label="Affected CI"]')
          .analyze()
      ).violations,
    ).toEqual([]);
  }
  expect(errors).toEqual([]);
});
