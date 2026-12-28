import { test, expect } from "@playwright/test";

test("a real Codex task reaches independent PR acceptance through the browser", async ({
  page,
  browser,
}) => {
  test.skip(
    process.env.FACTORY_TEST_GITEA !== "1" ||
      process.env.FACTORY_LIVE_CODEX !== "1",
    "Opt into a billable Codex call and disposable Gitea with make live-browser",
  );
  test.setTimeout(360_000);
  page.setDefaultTimeout(15_000);
  const headers = { "x-factory-request": "1" };
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto("/");
  await page.getByLabel("Mật khẩu").fill("browser-tests-only-123");
  await page.getByRole("button", { name: "Vào công xưởng" }).click();
  await expect(
    page.getByRole("heading", { name: "Giao việc", exact: true }),
  ).toBeVisible();
  const system = await (await page.request.get("/api/system")).json();
  await page.getByRole("button", { name: "Kết nối dự án" }).first().click();
  const modal = page.getByRole("dialog");
  await modal.getByLabel("Tên dự án").fill("Browser live PR");
  await modal
    .getByLabel("Đường dẫn repository")
    .fill(system.repository_root + "/fixture");
  // The baseline has no proof yet. Verify its exact addition in the review diff.
  const check =
    "from pathlib import Path; p = Path('proof.txt'); assert Path('README.md').is_file() and (not p.exists() or p.read_bytes() == b'verified\\n')";
  await modal
    .getByLabel("Acceptance commands")
    .fill(JSON.stringify([["python3", "-c", check]]));
  await modal.getByLabel(/Bắt buộc PR Gitea/).check();
  await modal.getByRole("button", { name: "Kết nối dự án" }).click();
  await expect(modal).not.toBeVisible();
  await expect(page.getByText(/Codex sẵn sàng · codex-cli/)).toBeVisible({
    timeout: 30000,
  });
  const project = await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .inputValue();
  expect(project).toMatch(/^[a-f0-9]{32}$/);
  const root = "/api/projects/" + project;
  const read = async (path: string) => {
    const response = await page.request.get(root + path);
    expect(response.ok()).toBeTruthy();
    return response.json();
  };
  const base = (await read("/source")).source_sha;
  expect(
    (
      await page.request.put(root + "/members/alice", {
        headers,
        data: { role: "owner" },
      })
    ).ok(),
  ).toBeTruthy();

  const { registry } = await read("/agents");
  const selected =
    registry.models.find((m: { id: string }) => m.id === "gpt-6.2-sol") ??
    registry.models.find((m: { default: boolean }) => m.default) ??
    registry.models[0];
  expect(selected).toBeTruthy();
  await page.getByRole("link", { name: "Agents & Models" }).click();
  await page.getByRole("button", { name: "Cấu hình Main Agent" }).click();
  await modal
    .getByRole("combobox", { name: "Model", exact: true })
    .selectOption(selected.id);
  await modal
    .getByRole("combobox", { name: "Reasoning effort" })
    .selectOption(selected.default_effort);
  await modal.getByRole("button", { name: "Lưu hồ sơ" }).click();
  await expect(modal).not.toBeVisible();
  await page.getByRole("link", { name: "Giao việc" }).click();
  await page.getByRole("button", { name: /Tạo run/ }).click();
  await modal.getByLabel("Tên run").fill("Browser ACP");
  await modal
    .getByRole("combobox", { name: "Runtime", exact: true })
    .selectOption("agensh");
  await expect(
    modal.getByRole("combobox", { name: "Bàn giao", exact: true }),
  ).toHaveValue("gitea");
  await modal
    .getByRole("combobox", { name: "Quy trình" })
    .selectOption("verified");
  await modal.getByLabel(/Timeout mỗi process/).fill("160");
  await modal.getByLabel(/Thời hạn run/).fill("330");
  await modal.getByLabel("Soft token cap").fill("0");
  await modal.getByRole("button", { name: "Tạo run", exact: true }).click();
  await page.getByRole("button", { name: "Start run" }).click();
  await expect(page.locator(".run-facts .badge")).toHaveText("Đang chạy", {
    timeout: 50000,
  });
  await page.getByRole("button", { name: "Tạo công việc" }).click();
  const title = "Add the browser test marker";
  await modal.getByLabel("Tiêu đề").fill(title);
  await modal
    .getByLabel("Mô tả")
    .fill(
      "This is a temporary test repo. Add only proof.txt with the word verified on one line ending with a newline. No other changes, commits, network or subagents. Finish promptly.",
    );
  await modal
    .getByLabel("Tiêu chí nghiệm thu")
    .fill("One new file proof.txt containing verified and a newline.");
  await modal.getByRole("button", { name: "Lưu công việc" }).click();
  await page.getByRole("button", { name: "Danh sách", exact: true }).click();
  const row = page.getByRole("row").filter({ hasText: title });
  await row.getByRole("button", { name: /Giao vào run · Agensh ACP/ }).click();
  await expect(row).toContainText("Chờ nghiệm thu", { timeout: 210000 });
  const attempts = await read("/attempts");
  expect(attempts).toHaveLength(2);
  const [attempt, author] = attempts;
  expect(attempt.native_session).toBeTruthy();
  expect(author.native_session).toBeTruthy();
  expect(attempt.native_session).not.toBe(author.native_session);
  expect(attempt.agent_role).toBe("tester");
  expect(attempt.agent_profile.permissions).toBe("read-only");
  expect(attempt.flow).toMatchObject({
    kind: "qa",
    verdict: "pass",
    source_id: author.id,
  });
  expect(attempt.head_sha).toBe(author.head_sha);
  expect(author.status).toBe("tested");
  expect(author.agent_role).toBe("main");
  expect(author.agent_profile).toMatchObject({
    model: selected.id,
    effort: selected.default_effort,
    model_source: "project.main",
  });
  expect(attempt.base_sha).toBe(base);
  expect(attempt.head_sha).not.toBe(base);
  await row.getByRole("button", { name: "Xem attempt" }).click();
  await expect(modal).toContainText(attempt.native_session);
  await expect(modal).not.toContainText("Phiên bản công việc đã đổi");
  await modal
    .locator("#attempt-summary")
    .getByRole("button", { name: "Mở báo cáo Tester" })
    .click();
  await expect(
    modal
      .getByRole("region", { name: "Nhận xét của Tester" })
      .getByRole("listitem")
      .first(),
  ).toBeVisible();
  await expect(modal.getByText("Bản gốc của báo cáo")).toBeVisible();
  await expect(
    modal.getByRole("button", { name: "Duyệt và xếp hàng" }),
  ).toBeDisabled();
  await page.keyboard.press("Escape");
  expect((await read("/progress")).accepted).toBe(0);
  const context = await browser.newContext({
    baseURL: new URL(page.url()).origin,
  });
  try {
    const peer = await context.newPage();
    peer.on("pageerror", (e) => errors.push(e.message));
    expect(
      (
        await peer.request.post("/api/login", {
          headers,
          data: { username: "alice", password: "browser-member-only-123" },
        })
      ).ok(),
    ).toBeTruthy();
    await peer.goto("/#/tasks");
    await peer
      .getByRole("combobox", { name: "Chọn dự án" })
      .selectOption(project);
    await peer.getByRole("button", { name: "Danh sách", exact: true }).click();
    await peer.getByRole("button", { name: "Xem attempt" }).click();
    const review = peer.getByRole("dialog");
    const evidence = review.getByRole("region", { name: "Bàn giao PR" });
    await expect(evidence).toContainText("Base 1/1");
    await expect(evidence).toContainText("Head 1/1");
    await expect(evidence).toContainText(attempt.head_sha.slice(0, 8));
    await review.getByRole("button", { name: "Xem diff bàn giao" }).click();
    await expect(review.locator("pre.diff")).toBeVisible();
    const patch = await review.locator("pre.diff").innerText();
    expect(patch.trim()).toMatch(
      /^diff --git a\/proof\.txt b\/proof\.txt\nnew file mode 100644\nindex [0-9a-f.]+\n--- \/dev\/null\n\+\+\+ b\/proof\.txt\n@@ -0,0 \+1 @@\n\+verified$/,
    );
    await review
      .getByLabel("Lý do nghiệm thu")
      .fill("Verified exact marker diff, base check and PR head check.");
    await review.getByRole("button", { name: "Duyệt và xếp hàng" }).click();
    await expect(evidence).toContainText("Đã tích hợp", { timeout: 30000 });
    await expect(evidence).toContainText("Người duyệt alice");
  } finally {
    await context.close();
  }
  await expect(row).toContainText("Đã nghiệm thu", { timeout: 15000 });
  expect((await read("/progress")).accepted).toBe(1);
  const source = await read("/source");
  expect(source.base_sha).toBe(attempt.head_sha);
  expect(source.source_sha).toBe(base);
  const usage = await read("/usage");
  expect(usage.budget_tokens).toBeGreaterThan(0);
  expect(
    usage.groups.some((g: { model: string }) => g.model === selected.id),
  ).toBeTruthy();
  const capacity = await read("/capacity");
  expect(capacity.sessions).toEqual({
    observed: 2,
    open: 0,
    missing_identity: 0,
  });
  expect(capacity.slots).toHaveLength(0);
  await page.getByRole("button", { name: "Stop run" }).click();
  await expect(page.locator(".run-facts .badge")).toHaveText("Đã dừng", {
    timeout: 25000,
  });
  expect(errors).toEqual([]);
  console.log(
    "Live PR",
    attempt.id,
    attempt.head_sha,
    usage.budget_tokens,
    "tokens",
  );
});
