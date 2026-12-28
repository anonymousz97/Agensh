import { expect, test } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

test("route a task through a reviewed fallback and retain quota evidence after reload", async ({
  page,
}, info) => {
  test.skip(process.env.FACTORY_LIVE_CODEX === "1", "Fixture only");
  test.setTimeout(90_000);
  const headers = { "x-factory-request": "1" };
  const post = async (url: string, data: unknown) => {
    const response = await page.request.post(url, { headers, data });
    expect(response.ok(), await response.text()).toBeTruthy();
    return response.json();
  };
  await post("/api/login", {
    username: "operator",
    password: "browser-tests-only-123",
  });
  const { repository_root } = await (
    await page.request.get("/api/system")
  ).json();
  const project = await post("/api/projects", {
    name: "Pool routing",
    repository: repository_root + "/fixture",
    checks: [["python3", "-V"]],
  });
  const api = "/api/projects/" + project.id;
  const run = (name: string, model: string) =>
    post(api + "/runs", {
      name,
      runtime: "codex",
      model,
      auto_recover: true,
      timeout: 30,
    });
  const primary = await run("First choice", "fixture-not-listed");
  const fallback = await run("Approved fallback", "fixture-primary");
  for (const r of [primary, fallback]) {
    await post(api + "/runs/" + r.id + "/commands", {
      action: "start",
      version: r.version,
      idempotency_key: "start-" + r.id,
    });
  }
  await expect
    .poll(
      async () =>
        (await (await page.request.get(api + "/runs")).json()).map(
          (r: { state: string }) => r.state,
        ),
      { timeout: 18000 },
    )
    .toEqual(["running", "running"]);
  const item = await post(api + "/tasks", {
    title: "Route this change",
    criteria: "Configured checks pass",
  });
  await post("/__test__/routing?enabled=true", {});
  const dialog = page.getByRole("dialog");
  const pools = page.getByRole("button", { name: "Quỹ token", exact: true });
  const inspect = async () => {
    const report = await new AxeBuilder({ page }).analyze();
    expect(
      report.violations.map((v) => [v.id, v.nodes.map((n) => n.target)]),
    ).toEqual([]);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBeTruthy();
  };
  try {
    await page.goto("/#/agents");
    await page
      .getByRole("combobox", { name: "Chọn dự án" })
      .selectOption(project.id);
    await pools.click();
    await page.getByRole("button", { name: "Tạo quỹ" }).click();
    await dialog.getByLabel("Tên quỹ").fill("Shared approval");
    await dialog.getByLabel("Trần token").fill("500");
    await dialog.getByLabel("Token giữ chỗ").fill("100");
    await dialog.getByLabel("Chọn run để thêm").selectOption(primary.id);
    await dialog.getByLabel("Chọn run để thêm").selectOption(fallback.id);
    await dialog.getByLabel("Lý do").fill("Approve protected routing");
    await page.setViewportSize({ width: 320, height: 900 });
    await inspect();
    await dialog.getByRole("button", { name: "Lưu quỹ" }).click();
    await expect(dialog).not.toBeVisible();
    await expect(
      page.getByText("Shared approval", { exact: true }),
    ).toBeVisible();
    await inspect();
    await page.setViewportSize({ width: 1080, height: 900 });
    await page.reload();
    await pools.click();
    await expect(
      page.getByText("Shared approval", { exact: true }),
    ).toBeVisible();
    await page.getByRole("link", { name: "Giao việc", exact: true }).click();
    await page.getByRole("button", { name: "Danh sách", exact: true }).click();
    const row = page.getByRole("row").filter({ hasText: item.title });
    await row.getByRole("button", { name: "Chọn run theo quỹ" }).press("Enter");
    await expect(dialog).toContainText("Approved fallback");
    await expect(dialog).toContainText("fixture-primary");
    await expect(dialog).toContainText("Chờ model đã chọn khả dụng");
    await page.setViewportSize({ width: 320, height: 900 });
    await inspect();
    await dialog.screenshot({ path: info.outputPath("routing-320.png") });
    await page.setViewportSize({ width: 1080, height: 900 });
    await dialog.screenshot({ path: info.outputPath("routing-1080.png") });
    // The owner changes the allocation while this operator has the preview open.
    const {
      pools: [pool],
    } = await (await page.request.get(api + "/routing")).json();
    const update = await page.request.put(api + "/routing", {
      headers,
      data: {
        id: pool.id,
        version: pool.version,
        name: pool.name,
        token_limit: pool.token_limit,
        reservation_tokens: 120,
        max_workers: pool.max_workers,
        rules: pool.rules,
        paused: false,
        reason: "Approve a higher reservation",
      },
    });
    expect(update.ok(), await update.text()).toBeTruthy();
    await dialog
      .getByRole("button", { name: "Xác nhận giao · Dùng token" })
      .click();
    await expect(dialog.getByRole("alert")).toContainText("Kiểm tra lại");
    expect(await (await page.request.get(api + "/attempts")).json()).toEqual(
      [],
    );
    await dialog.getByRole("button", { name: "Kiểm tra lại" }).click();
    await expect(dialog).toContainText("Giữ chỗ 120 token");
    await dialog
      .getByRole("button", { name: "Xác nhận giao · Dùng token" })
      .click();
    await expect(dialog).not.toBeVisible();
    await expect
      .poll(
        async () =>
          (await (await page.request.get(api + "/attempts")).json())[0]?.status,
        { timeout: 20000 },
      )
      .toBe("review");
    const [assigned] = await (await page.request.get(api + "/attempts")).json();
    expect(assigned.run_id).toBe(fallback.id);
    expect(assigned.reservation_tokens).toBe(120);
    await page.reload();
    await row.getByRole("button", { name: "Xem attempt" }).click();
    await dialog.getByText("Lý do chọn run").click();
    await expect(dialog).toContainText("Shared approval");
    await expect(dialog).toContainText("First choice");
    await page.keyboard.press("Escape");
    await page
      .getByRole("link", { name: "Agents & Models", exact: true })
      .click();
    await pools.click();
    await expect(page.getByText("14 / 500 token")).toBeVisible();
    await expect(
      page.getByText("Còn 486 token", { exact: false }),
    ).toBeVisible();
    await inspect();
  } finally {
    await post("/__test__/routing?enabled=false", {});
  }
});
