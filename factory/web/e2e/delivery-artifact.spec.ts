import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

async function review(page: Page, unsafe = false) {
  const headers = { "x-factory-request": "1" };
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const response = await page.request.post("/__test__/artifact-project", {
    headers,
    params: { unsafe },
  });
  expect(response.ok()).toBeTruthy();
  const { id, sha } = await response.json();
  let reads = 0;
  page.on("request", (request) => {
    if (request.url().includes("/artifact?")) reads++;
  });
  await page.goto("/#/git");
  await page.getByRole("combobox", { name: "Chọn dự án" }).selectOption(id);
  const source = page.getByRole("region", { name: "Đồng bộ nguồn" });
  await expect(source).toContainText(sha.slice(0, 8));
  await source.getByRole("button", { name: "Đồng bộ và kiểm tra" }).click();
  await expect(source).toContainText("Chờ nghiệm thu", { timeout: 20000 });
  await source.getByRole("button", { name: "Xem lượt đồng bộ" }).click();
  return { sha, reads: () => reads };
}

async function open(page: Page, unsafe = false) {
  const { sha, reads } = await review(page, unsafe);
  const panel = page.getByRole("region", { name: "Gói bàn giao" });
  const button = panel.getByRole("button", { name: "Xem gói bàn giao" });
  await expect(button).toBeVisible();
  expect(reads()).toBe(0);
  await button.focus();
  await page.keyboard.press("Enter");
  await expect(panel).toContainText("Chưa nghiệm thu");
  await expect(panel).toContainText(sha.slice(0, 12));
  return { panel, sha };
}

test("the owner can inspect inert text and verify a complete patch archive", async ({
  page,
}, info) => {
  const requests: string[] = [];
  page.on("request", (r) => {
    if (r.url().includes("/__test__/unexpected")) requests.push(r.url());
  });
  const { panel, sha } = await open(page);
  await panel.getByRole("button", { name: "Xem tệp" }).click();
  const preview = panel.locator("pre");
  await expect(preview).toContainText("<script>");
  await expect(panel.locator("script,img,iframe")).toHaveCount(0);
  await panel.getByRole("button", { name: "Xem diff của tệp" }).click();
  await expect(preview).toContainText("+<img");
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    panel.getByRole("button", { name: "Tải ZIP" }).click(),
  ]);
  expect(download.suggestedFilename()).toContain(sha.slice(0, 12) + ".zip");
  const bytes = await readFile(await download.path());
  expect(bytes.toString("ascii", 0, 2)).toBe("PK");
  await expect(panel).toContainText(
    createHash("sha256").update(bytes).digest("hex"),
  );
  expect(requests).toEqual([]);
  for (const width of [1280, 320]) {
    await page.setViewportSize({ width, height: width === 320 ? 1150 : 900 });
    expect(
      await panel.evaluate((el) => el.scrollWidth <= el.clientWidth + 1),
    ).toBe(true);
    await panel.screenshot({
      path: info.outputPath("delivery-" + width + ".png"),
    });
  }
  const audit = await new AxeBuilder({ page })
    .include('[aria-label="Gói bàn giao"]')
    .analyze();
  expect(audit.violations.map((v) => [v.id, v.nodes[0].target])).toEqual([]);
  await page.setViewportSize({ width: 1280, height: 900 });
  const modal = page.getByRole("dialog");
  await modal
    .getByLabel("Lý do nghiệm thu")
    .fill("Đã đọc bản vá trên đúng SHA");
  await modal.getByRole("button", { name: "Nghiệm thu revision" }).click();
  await expect(modal).not.toBeVisible();
  await expect(
    page.getByRole("region", { name: "Đồng bộ nguồn" }),
  ).toContainText("Đã đồng bộ");
  await page
    .locator(".branches")
    .getByRole("button", { name: /Xem lượt/ })
    .click();
  await panel.getByRole("button", { name: "Xem gói bàn giao" }).click();
  await expect(panel).toContainText("Đã nghiệm thu");
  await expect(panel).toContainText(sha.slice(0, 12));
  await expect(panel).not.toContainText(
    createHash("sha256").update(bytes).digest("hex"),
  );
});

test("omitted files block the ZIP and stale previews disappear on permission loss", async ({
  page,
}) => {
  const { panel } = await open(page, true);
  await expect(panel).toContainText("Đã ẩn 1 tệp");
  await expect(panel.getByRole("button", { name: "Tải ZIP" })).toHaveCount(0);
  await expect(panel).not.toContainText(".env.local");
  await panel.getByRole("button", { name: "Xem tệp" }).click();
  await expect(panel.locator("pre")).toContainText("<script>");
  await page.route("**/artifact?*", (route) => route.fulfill({ status: 403 }));
  await panel.getByRole("button", { name: "Làm mới gói" }).click();
  await expect(panel.getByRole("alert")).toContainText("quyền");
  await expect(panel).not.toContainText("demo.html");
  await expect(panel.locator("pre")).toHaveCount(0);
});

test("a damaged ZIP with a valid header never reaches downloads", async ({
  page,
}) => {
  const { panel } = await open(page);
  const saved: string[] = [];
  page.on("download", (file) => saved.push(file.suggestedFilename()));
  await page.route("**/artifact/download", async (route) => {
    const response = await route.fetch();
    const bytes = await response.body();
    bytes[10] ^= 1;
    await route.fulfill({ response, body: bytes });
  });
  await panel.getByRole("button", { name: "Tải ZIP" }).click();
  await expect(panel.getByRole("alert")).toContainText("không khớp");
  expect(saved).toEqual([]);
});

test("a missing preview chunk leaves the normal review controls usable", async ({
  page,
}) => {
  await page.route("**/assets/DeliveryArtifact-*.js", (route) => route.abort());
  await review(page);
  const modal = page.getByRole("dialog");
  await expect(modal).toContainText("Không tải được mục bàn giao");
  await modal.getByRole("button", { name: "Xem diff bàn giao" }).click();
  await expect(modal).toContainText("demo.html");
});
