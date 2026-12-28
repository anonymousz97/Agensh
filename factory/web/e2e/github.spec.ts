import AxeBuilder from "@axe-core/playwright";
import { test, expect } from "@playwright/test";

test("GitHub publishes the reviewed source once, then observes a human merge", async ({
  page,
  browser,
}, info) => {
  test.setTimeout(100_000);
  page.setDefaultTimeout(10_000);
  const headers = { "x-factory-request": "1" };
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const system = await (await page.request.get("/api/system")).json();
  const project = await (
    await page.request.post("/api/projects", {
      headers,
      data: {
        name: "GitHub delivery",
        repository: system.repository_root + "/github-source",
        checks: [["python3", "-V"]],
        require_pr: true,
      },
    })
  ).json();
  const root = "/api/projects/" + project.id;
  expect(
    (
      await page.request.put(root + "/members/alice", {
        headers,
        data: { role: "owner" },
      })
    ).ok(),
  ).toBeTruthy();
  await page.goto("/#/git");
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(project.id);
  await page.getByRole("button", { name: "Cấu hình", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Cho phép mở PR trên GitHub.com").check();
  await dialog.getByLabel("Kho GitHub").fill("demo/widgets");
  await expect(dialog.getByLabel("Tạo PR nháp")).toBeChecked();
  await dialog.getByLabel("Check bắt buộc").fill("unit");
  const commands = dialog.getByLabel(/Acceptance commands/);
  const previous = await commands.inputValue();
  await commands.fill("[]");
  await dialog.getByRole("button", { name: "Lưu cấu hình" }).click();
  await expect(dialog.getByRole("alert").first()).toBeVisible();
  expect(
    (await (await page.request.get(root)).json()).github_config,
  ).toBeNull();
  await commands.fill(previous);
  await dialog.getByRole("button", { name: "Lưu cấu hình" }).click();
  await expect(dialog).not.toBeVisible();
  await page.getByRole("button", { name: /Tạo run/ }).click();
  await dialog.getByLabel("Tên run").fill("GitHub review");
  await dialog
    .getByRole("combobox", { name: "Runtime", exact: true })
    .selectOption("checks");
  const mode = dialog.getByRole("combobox", { name: "Bàn giao", exact: true });
  await expect(mode).toHaveValue("gitea");
  await mode.selectOption("github");
  await expect(dialog).toContainText("demo/widgets");
  await expect(dialog).toContainText("unit");
  await dialog.getByRole("button", { name: "Tạo run", exact: true }).click();
  await page.getByRole("button", { name: "Start run" }).click();
  await expect(page.locator(".run-facts .badge")).toHaveText("Đang chạy", {
    timeout: 20000,
  });
  const panel = page.getByRole("region", { name: "Đồng bộ nguồn" });
  await expect(panel).toContainText("PR GitHub");
  const change = await (
    await page.request.post("/__test__/github-change", { headers })
  ).json();
  await expect(panel).toContainText(change.sha.slice(0, 8), { timeout: 12000 });
  await panel.getByRole("button", { name: "Đồng bộ và kiểm tra" }).click();
  await expect(panel).toContainText("Chờ nghiệm thu", { timeout: 30000 });
  await panel.getByRole("button", { name: "Xem lượt đồng bộ" }).click();
  await expect(
    dialog.getByRole("button", { name: "Duyệt để mở PR" }),
  ).toBeDisabled();
  await expect(dialog.getByText(/Không push về repository nguồn/)).toHaveCount(
    0,
  );
  const context = await browser.newContext({
    baseURL: new URL(page.url()).origin,
    viewport: { width: 360, height: 840 },
  });
  const other = await context.newPage();
  other.setDefaultTimeout(12000);
  try {
    await other.request.post("/api/login", {
      headers,
      data: { username: "alice", password: "browser-member-only-123" },
    });
    await other.goto("/#/git");
    await other
      .getByRole("combobox", { name: "Chọn dự án" })
      .selectOption(project.id);
    await other.getByRole("button", { name: "Xem lượt đồng bộ" }).click();
    const modal = other.getByRole("dialog");
    const evidence = modal.getByRole("region", { name: "Bàn giao PR" });
    await expect(evidence).toContainText("Chờ duyệt trước khi đẩy nhánh");
    await evidence.getByText("Xem lịch sử sẽ đẩy").click();
    await expect(
      evidence.getByRole("link", { name: /Additional revision/ }),
    ).toHaveAttribute("href", new RegExp(change.sha));
    await modal
      .getByLabel("Lý do nghiệm thu")
      .fill("Đã kiểm tra diff và hai lượt CI.");
    await modal.getByRole("button", { name: "Duyệt để mở PR" }).click();
    const pr = "https://github.com/demo/widgets/pull/1";
    await expect(
      evidence.getByRole("link", { name: "GitHub PR #1" }),
    ).toHaveAttribute("href", pr, { timeout: 15000 });
    await expect(evidence).toContainText("Bản nháp");
    await expect(evidence).toContainText("Chờ check bắt buộc");
    await expect(evidence).toContainText("Chưa đạt · unit");
    expect(
      await evidence.evaluate((el) => el.scrollWidth <= el.clientWidth + 1),
    ).toBeTruthy();
    expect(
      (await new AxeBuilder({ page: other }).analyze()).violations.map((v) => [
        v.id,
        v.nodes[0].target,
      ]),
    ).toEqual([]);
    await evidence.screenshot({ path: info.outputPath("github-mobile.png") });
    expect(
      (await (await page.request.get(root + "/progress")).json()).accepted,
    ).toBe(0);
    const merge = await (
      await page.request.post("/__test__/github-merge", { headers })
    ).json();
    await evidence.getByRole("button", { name: "Đồng bộ GitHub" }).click();
    await expect(evidence).toContainText("Đã tích hợp", { timeout: 15000 });
    await expect(evidence).toContainText("1 check tham khảo bị lỗi");
    await expect(evidence).toContainText(merge.sha.slice(0, 8));
    await expect(evidence).toContainText(change.sha.slice(0, 8));
    await expect(
      modal.getByRole("button", { name: "Đồng bộ GitHub" }),
    ).toHaveCount(0);
    await expect(dialog).toContainText("Đã tích hợp", { timeout: 15000 });
    await dialog
      .getByRole("region", { name: "Bàn giao PR" })
      .screenshot({ path: info.outputPath("github-desktop.png") });
    await page.keyboard.press("Escape");
    const checkoutPR = page
      .getByRole("region", { name: "Checkout của worker" })
      .getByRole("link", { name: "GitHub PR #1" });
    await expect(checkoutPR).toHaveAttribute("href", pr, { timeout: 10000 });
    for (const colorScheme of ["dark", "light"] as const) {
      await page.emulateMedia({ colorScheme });
      await expect(checkoutPR).toHaveCSS("text-decoration-line", "underline");
    }
    await page.getByRole("link", { name: "Tiến độ" }).click();
    await expect(
      page
        .getByRole("region", { name: "Bảng tiến độ" })
        .getByRole("link", { name: "GitHub PR #1" }),
    ).toHaveAttribute("href", pr);
    expect(
      (await (await page.request.get(root + "/progress")).json()).accepted,
    ).toBe(1);
    expect(
      (await (await page.request.get(root + "/git")).json()).base_sha,
    ).toBe(merge.sha);
    await test.step("a squash can be retired without changing accepted work", async () => {
      await other.keyboard.press("Escape");
      const before = (await (await page.request.get(root)).json())
        .github_config;
      expect(
        (
          await page.request.put(root + "/github", {
            headers,
            data: {
              previous: before,
              config: { ...before, required_checks: [] },
            },
          })
        ).ok(),
      ).toBeTruthy();
      const run = await (
        await page.request.post(root + "/runs", {
          headers,
          data: { name: "Local tests", runtime: "checks", delivery: "github" },
        })
      ).json();
      const runUrl = root + "/runs/" + run.id;
      expect(
        (
          await page.request.post(runUrl + "/commands", {
            headers,
            data: {
              action: "start",
              version: run.version,
              idempotency_key: "start-local-tests",
            },
          })
        ).ok(),
      ).toBeTruthy();
      await expect
        .poll(
          async () => (await (await page.request.get(runUrl)).json()).state,
          { timeout: 20000 },
        )
        .toBe("running");
      const next = await (
        await page.request.post("/__test__/github-change", { headers })
      ).json();
      const queued = await (
        await page.request.post(root + "/sync", {
          headers,
          data: {
            run_id: run.id,
            base_sha: merge.sha,
            source_sha: next.sha,
            idempotency_key: "unsupported-squash",
          },
        })
      ).json();
      const url = root + "/attempts/" + queued.id;
      await expect
        .poll(async () => (await (await page.request.get(url)).json()).status, {
          timeout: 30000,
        })
        .toBe("review");
      expect(
        (
          await other.request.post(url + "/accept", {
            headers,
            data: { head_sha: next.sha, reason: "Review second revision" },
          })
        ).ok(),
      ).toBeTruthy();
      await expect
        .poll(
          async () =>
            (await (await page.request.get(url)).json()).delivery.pull,
          { timeout: 15000 },
        )
        .toBe(2);
      const squash = await (
        await page.request.post("/__test__/github-merge?squash=true", {
          headers,
        })
      ).json();
      await other.request.post(url + "/github/sync", {
        headers,
        data: { head_sha: next.sha },
      });
      await other.reload();
      await other.getByRole("button", { name: "Xem lượt đồng bộ" }).click();
      await expect(evidence).toContainText(squash.sha.slice(0, 8), {
        timeout: 15000,
      });
      await expect(evidence).toContainText("Chỉ tham khảo");
      await expect(evidence).toContainText("Test local");
      await expect(evidence).not.toContainText("Chờ check bắt buộc");
      await modal.getByText("Không thể nghiệm thu merge này").click();
      await modal
        .getByLabel("Lý do kết thúc lượt")
        .fill("Đã đối chiếu squash và cần kiểm tra lại");
      await modal
        .getByRole("button", { name: "Kết thúc lượt, không nghiệm thu" })
        .click();
      await expect(modal).not.toBeVisible();
      expect((await (await page.request.get(url)).json()).status).toBe(
        "rejected",
      );
      expect(
        (await (await page.request.get(root + "/git")).json()).base_sha,
      ).toBe(merge.sha);
      expect(
        (await (await page.request.get(root + "/progress")).json()).accepted,
      ).toBe(1);
    });
  } finally {
    await context.close();
  }
});
