import { expect, test, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

const headers = { "x-factory-request": "1" };
const navigation = (page: Page) =>
  page.getByRole("navigation", { name: "Điều hướng công xưởng" });

async function checkAccessibility(page: Page) {
  const report = await new AxeBuilder({ page }).analyze();
  expect(
    report.violations.map((v) => [v.id, v.nodes.map((n) => n.target)]),
  ).toEqual([]);
}

test("a new member can get help before connecting a project", async ({
  page,
  browserName,
}) => {
  page.setDefaultTimeout(5000);
  if (browserName === "chromium") {
    await page.context().grantPermissions([]);
  } else {
    // Firefox and WebKit can allow writes on user gestures even with an
    // empty permission list. Exercise the clipboard-unavailable fallback.
    await page.addInitScript(() => {
      Object.defineProperty(navigator, "clipboard", { value: undefined });
    });
  }
  await page.goto("/#/help?topic=setup");
  await page.getByText("Trợ giúp đăng nhập", { exact: true }).click();
  await expect(
    page.getByText("bash factory/dev.sh", { exact: true }),
  ).toBeVisible();
  await page.getByLabel("Tài khoản").fill("member");
  await page.getByLabel("Mật khẩu").fill("browser-member-only-123");
  await page.getByRole("button", { name: "Vào công xưởng" }).click();
  await expect(
    page.getByRole("heading", { name: "Khởi động và đăng nhập" }),
  ).toBeVisible();
  await expect(
    navigation(page).getByRole("link", { name: "Help" }),
  ).toHaveAttribute("aria-current", "page");
  await expect(page.getByText(/chủ dự án cấp quyền/i)).toBeVisible();
  await expect(page.getByRole("button", { name: /Kết nối dự án/ })).toHaveCount(
    0,
  );
  await expect(page.getByRole("region", { name: "Project Run" })).toHaveCount(
    0,
  );
  await checkAccessibility(page);
  await page
    .getByRole("button", { name: "Sao chép Khởi động Factory" })
    .click();
  await expect(page.getByText(/Đã chọn nội dung/)).toBeVisible();
  expect(await page.evaluate(() => window.getSelection()?.toString())).toBe(
    "bash factory/dev.sh",
  );
  const search = page.getByRole("searchbox", { name: "Tìm trong hướng dẫn" });
  await search.fill("du phong");
  await page
    .getByRole("region", { name: "Kết quả tìm kiếm" })
    .getByRole("link", { name: /Agent và model/ })
    .click();
  await expect(
    page.getByRole("heading", { name: "Agent và model", exact: true }),
  ).toBeVisible();
  await expect(search).toHaveValue("");
  await expect(page).toHaveURL(/#\/help\?topic=agents&step=\d+$/);
  await page.reload();
  await expect(page.getByRole("article")).toContainText("Helper");
  await expect(page.getByRole("article")).toContainText(
    "Tắt Apps, plugin và tìm kiếm web",
    { timeout: 2500 },
  );
  const target = page
    .getByRole("listitem")
    .filter({ hasText: "model dự phòng" })
    .first();
  await expect(target).toBeFocused();
  // A repeat search can lead back to the same hash, with no hashchange event.
  await search.fill("dự phòng");
  await page
    .getByRole("region", { name: "Kết quả tìm kiếm" })
    .getByRole("link", { name: /Agent và model/ })
    .click();
  await expect(target).toBeFocused();
  await page.goBack();
  await expect(
    page.getByRole("heading", { name: "Khởi động và đăng nhập" }),
  ).toBeVisible();
  await search.fill("zzz-khong-khop");
  await expect(page.getByText("Không tìm thấy chủ đề")).toBeVisible();
  await page.getByRole("button", { name: "Xóa tìm kiếm" }).click();
  await expect(search).toBeFocused();
  await expect(search).toHaveValue("");
  await search.fill("AppArmor");
  await page
    .getByRole("region", { name: "Kết quả tìm kiếm" })
    .getByRole("link", { name: /Xử lý sự cố/ })
    .click();
  await expect(
    page.getByText("factory/deploy/stack.sh check-sandbox", { exact: true }),
  ).toBeVisible();
  await expect(page.getByRole("article")).toContainText("Giữ nguyên sandbox");
});

async function loginOperator(page: Page) {
  const response = await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  expect(response.ok()).toBeTruthy();
  const { repository_root } = await (
    await page.request.get("/api/system")
  ).json();
  return repository_root;
}

test("an operator can follow the Help baseline recipe on a real Git checkout", async ({
  page,
  browserName,
}) => {
  test.setTimeout(60_000);
  page.setDefaultTimeout(6500);
  if (browserName === "chromium") {
    await page.context().grantPermissions(["clipboard-write"]);
  }
  const repository_root = await loginOperator(page);
  await page.goto("/");
  await navigation(page).getByRole("link", { name: "Help" }).click();
  const article = page.getByRole("article");
  await expect(
    article.getByRole("heading", { name: "Chạy task đầu tiên" }),
  ).toBeVisible();
  await expect(article).toContainText("Chỉ acceptance checks");
  const checks = await article
    .getByRole("region", { name: "JSON kiểm tra README", exact: true })
    .innerText();
  expect(JSON.parse(checks)).toEqual([
    [
      "python3",
      "-c",
      "print(open('README.md', encoding='utf-8').read().splitlines()[0])",
    ],
  ]);
  await article
    .getByRole("button", { name: "Sao chép JSON kiểm tra README" })
    .click();
  await expect(article.getByText("Đã sao chép")).toBeVisible();
  await article.getByRole("button", { name: "Kết nối dự án" }).click();
  const modal = page.getByRole("dialog");
  await modal.getByLabel("Tên dự án").fill("Help walkthrough");
  await modal
    .getByLabel("Đường dẫn repository")
    .fill(repository_root + "/fixture");
  await modal.getByLabel("Acceptance commands").fill(checks);
  await modal.getByRole("button", { name: "Kết nối dự án" }).click();
  await expect(modal).not.toBeVisible();
  await expect(
    page.getByRole("region", { name: "Điều kiện chạy" }),
  ).toContainText("1 lệnh");
  await article.getByRole("link", { name: "Mở Giao việc" }).click();
  await page.getByRole("button", { name: /Tạo run/ }).click();
  await modal.getByLabel("Tên run").fill("Baseline Help");
  await modal.getByLabel("Runtime").selectOption("checks");
  await modal.getByRole("button", { name: "Tạo run", exact: true }).click();
  await page.getByRole("button", { name: "Start run", exact: true }).click();
  await expect(page.locator(".run-facts .badge")).toHaveText("Đang chạy", {
    timeout: 15000,
  });
  await page.getByRole("button", { name: /Tạo công việc/ }).click();
  await modal.getByLabel("Tiêu đề").fill("Kiểm tra README");
  await modal
    .getByLabel("Tiêu chí nghiệm thu")
    .fill("Đọc được dòng đầu của README.md");
  await modal.getByRole("button", { name: "Lưu công việc" }).click();
  await page.getByRole("button", { name: "Danh sách", exact: true }).click();
  const row = page.getByRole("row").filter({ hasText: "Kiểm tra README" });
  await row.getByRole("button", { name: "Kiểm tra baseline" }).click();
  await expect(row).toContainText("Chờ nghiệm thu", { timeout: 16000 });
  await row.getByRole("button", { name: "Xem attempt" }).click();
  const evidence = modal.getByRole("region", { name: "Bằng chứng kiểm thử" });
  await expect(evidence).toContainText("PASS");
  await evidence.getByRole("button", { name: /Mở log/ }).click();
  await expect(evidence.locator("pre")).toHaveText(
    /^(Browser fixture only|Additional revision \d+)\s*$/,
  );
  await modal
    .getByLabel("Lý do nghiệm thu")
    .fill("Đã kiểm tra kết quả và revision");
  await modal.getByRole("button", { name: /Nghiệm thu revision/ }).click();
  await expect(row).toContainText("Đã nghiệm thu");
  await navigation(page).getByRole("link", { name: "Help" }).click();
  await checkAccessibility(page);
  await navigation(page).getByRole("link", { name: "Giao việc" }).click();
  await expect(
    page
      .getByRole("combobox", { name: "Project Run" })
      .locator("option:checked"),
  ).toHaveText("Baseline Help");
  await page.getByRole("button", { name: "Stop run", exact: true }).click();
  await expect(page.locator(".run-facts .badge")).toHaveText("Đã dừng", {
    timeout: 15000,
  });
});

test("Help topics fit a phone and export commands follow the selected project", async ({
  page,
}) => {
  page.setDefaultTimeout(5000);
  const root = await loginOperator(page);
  const ids: string[] = [];
  for (const require_pr of [false, true]) {
    const response = await page.request.post("/api/projects", {
      headers,
      data: {
        name: require_pr ? "PR Guide" : "Mirror Guide",
        repository: root + "/fixture",
        checks: [["python3", "-V"]],
        require_pr,
      },
    });
    expect(response.ok()).toBeTruthy();
    ids.push((await response.json()).id);
  }
  await page.setViewportSize({ width: 320, height: 680 });
  await page.goto("/#/help?topic=unknown");
  const project = page.getByRole("combobox", {
    name: "Chọn dự án",
    exact: true,
  });
  await project.selectOption(ids[1]);
  await expect(page.getByText(/Dự án đang chọn bắt buộc PR/)).toBeVisible();
  const picker = page.getByRole("combobox", { name: "Chọn chủ đề Help" });
  const options = await picker.locator("option").allTextContents();
  expect(options).toHaveLength(10);
  for (const [index, title] of options.entries()) {
    await picker.selectOption({ index });
    await expect(page.getByRole("article")).toHaveAccessibleName(
      title.replace(/^\d+\. /, ""),
    );
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBeLessThanOrEqual(320);
  }
  await picker.selectOption("git");
  const command = page.getByRole("region", {
    name: "Xuất nhánh tích hợp",
    exact: true,
  });
  await expect(command).toContainText(
    "export " + ids[1] + " ../delivery-" + ids[1],
  );
  await project.selectOption(ids[0]);
  await expect(command).toContainText(
    "export " + ids[0] + " ../delivery-" + ids[0],
  );
  await expect(page.getByRole("article")).not.toContainText(ids[1]);
  await checkAccessibility(page);
});

test("Help covers one-review parallel runs, quota waits and measured goals", async ({
  page,
}) => {
  await loginOperator(page);
  for (const [topic, labels] of [
    [
      "runs",
      [
        "Song song · Tester độc lập · Một lần duyệt cuối",
        "Cho phép Developer sửa lỗi tích hợp",
        "Tự phục hồi",
        "chưa nhận lệnh",
        "Dự báo token",
      ],
    ],
    ["projects", ["Đánh giá lệnh", "Kiểm tra phạm vi"]],
    ["sessions", ["Mức tự chủ của Factory", "Token theo mục tiêu", "P90"]],
    ["git", ["upstream", "lần fetch"]],
    ["review", ["PR GitHub", "test local", "Create a merge commit"]],
    ["admin", ["make -C factory endurance", "SOAK_SECONDS"]],
  ] as const) {
    await page.goto("/#/help?topic=" + topic);
    for (const text of labels)
      await expect(page.getByRole("article")).toContainText(text);
  }
});
