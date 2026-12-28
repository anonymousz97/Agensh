import { expect, test } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

test("model settings, assignment preview and role routing survive a reload", async ({
  page,
}) => {
  test.setTimeout(90_000);
  page.setDefaultTimeout(8000);
  const headers = { "x-factory-request": "1" };
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const { repository_root } = await (
    await page.request.get("/api/system")
  ).json();
  const project = await (
    await page.request.post("/api/projects", {
      headers,
      data: {
        name: "Agent routing",
        repository: repository_root + "/fixture",
        checks: [["python3", "-V"]],
      },
    })
  ).json();
  const path = "/api/projects/" + project.id;
  await page.goto("/#/agents");
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(project.id);
  const heading = page.getByRole("heading", {
    name: "Agents & Models",
    exact: true,
  });
  await expect(heading).toBeVisible({ timeout: 3500 });
  const check = async () => {
    const report = await new AxeBuilder({ page }).analyze();
    expect(
      report.violations.map((v) => [v.id, v.nodes.map((n) => n.target)]),
    ).toEqual([]);
  };
  const configure = page.getByRole("button", {
    name: "Cấu hình Helper",
    exact: true,
  });
  await configure.click();
  const dialog = page.getByRole("dialog");
  const model = dialog
    .getByRole("combobox", { name: "Model", exact: true })
    .or(dialog.getByRole("textbox", { name: "Model", exact: true }));
  const isSelect = await model.evaluate((e) => e.tagName === "SELECT");
  const id = isSelect
    ? await model.locator("option:not([disabled])").nth(1).getAttribute("value")
    : "offline-model";
  if (isSelect) await model.selectOption(id!);
  else await model.fill(id!);
  await dialog.getByLabel("Runtime").selectOption("codex");
  await dialog.getByLabel("Token tối đa mỗi lượt").fill("12500");
  await dialog.getByLabel("Số lượt song song").fill("1");
  await dialog
    .getByLabel("Đọc code theo phạm vi")
    .selectOption("true", { timeout: 3200 });
  await dialog
    .getByLabel("Tắt Apps, plugin và tìm kiếm web")
    .selectOption("true");
  await dialog.getByLabel("Token mỗi kết quả công cụ").fill("2000");
  await dialog.getByLabel("Kiểm tra trước khi gọi model").selectOption("true");
  await dialog.getByLabel("Cảnh báo lệnh lặp").selectOption("true");
  await dialog.getByLabel("Cảnh báo chưa có chỉnh sửa").selectOption("false");
  await dialog.getByLabel("Quyền trên repo").selectOption("read-only");
  await check();
  await dialog.getByRole("button", { name: "Lưu hồ sơ" }).click();
  await expect(dialog).not.toBeVisible();
  await page.reload();
  await expect(page.getByRole("row").filter({ has: configure })).toContainText(
    id!,
  );
  await page.getByRole("button", { name: "Quy tắc định tuyến" }).click();
  await page.getByRole("button", { name: "Thêm quy tắc" }).click();
  await dialog.getByLabel("Loại việc").selectOption("review");
  await dialog.getByLabel("Độ phức tạp").selectOption("simple");
  await dialog.getByLabel("Vai trò").selectOption("helper");
  await dialog.getByRole("button", { name: "Lưu quy tắc" }).click();
  await expect(dialog).not.toBeVisible();
  await check();
  await page.getByRole("button", { name: "Model Registry" }).click();
  await expect(page.getByText("Codex", { exact: false }).first()).toBeVisible();
  await check();
  await page.getByRole("button", { name: "Hồ sơ agent", exact: true }).click();
  for (const width of [320, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 920 });
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBeTruthy();
  }
  await check();
  await page.getByRole("link", { name: "Giao việc" }).click();
  await page.getByRole("button", { name: /Tạo run/ }).click();
  await dialog.getByLabel("Tên run").fill("Profiles");
  await expect(
    dialog.getByRole("combobox", { name: "Runtime", exact: true }),
  ).toHaveValue("auto");
  await dialog.getByRole("button", { name: "Tạo run", exact: true }).click();
  await page.getByRole("button", { name: "Tạo công việc" }).click();
  await dialog.getByLabel("Tiêu đề").fill("Review the routing");
  await dialog.getByLabel("Tiêu chí nghiệm thu").fill("Evidence reviewed");
  await dialog.getByLabel("Loại việc").selectOption("review");
  await dialog.getByLabel("Độ phức tạp").selectOption("simple");
  await dialog.getByRole("button", { name: "Lưu công việc" }).click();
  await page.getByRole("button", { name: "Danh sách", exact: true }).click();
  const row = page.getByRole("row").filter({ hasText: "Review the routing" });
  await expect(row).toContainText("Helper");
  await expect(row).toContainText(id!);
  await row.getByRole("button", { name: /Giao vào run/ }).click();
  await expect(row).toContainText("Đã giao");
  const [attempt] = await (await page.request.get(path + "/attempts")).json();
  expect(attempt.status).toBe("queued");
  expect(attempt.agent_profile.token_limit).toBe(12500);
  expect(attempt.agent_profile).toMatchObject({
    targeted_reads: true,
    compact_tools: true,
    tool_output_token_limit: 2000,
    baseline_checks: true,
    detect_repeated_actions: true,
    no_progress_warning: false,
  });
  expect(attempt.agent_profile.permissions).toBe("read-only");
  await page.getByRole("link", { name: "Sessions" }).click();
  await expect(
    page.getByRole("row").filter({ hasText: "Review the routing" }),
  ).toContainText(id!);
});

test("factory defaults, project overrides and a concurrent edit stay separate", async ({
  page,
}) => {
  page.setDefaultTimeout(8500);
  const headers = { "x-factory-request": "1" };
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const { repository_root } = await (
    await page.request.get("/api/system")
  ).json();
  async function project(name: string) {
    return (
      await page.request.post("/api/projects", {
        headers,
        data: {
          name,
          repository: repository_root + "/fixture",
          checks: [["python3", "-V"]],
        },
      })
    ).json();
  }
  const first = await project("Routing A"),
    second = await project("Routing B");
  const base = "/api/projects/" + first.id;
  const before = (await (await page.request.get(base + "/agents")).json())
    .global;
  const choose = page.getByRole("combobox", { name: "Chọn dự án" });
  const modal = page.getByRole("dialog");
  const main = page.getByRole("button", { name: "Cấu hình Main Agent" });
  const row = page.getByRole("row").filter({ has: main });
  const submit = modal.getByRole("button", { name: "Lưu hồ sơ" });
  try {
    await page.goto("/#/agents");
    await choose.selectOption(first.id);
    await page.getByRole("button", { name: "Toàn Factory" }).click();
    await main.click();
    await modal.getByLabel("Token tối đa mỗi lượt").fill("23456");
    await submit.click();
    await expect(row).toContainText("23.456");
    await page.getByRole("button", { name: "Dự án · Routing A" }).click();
    await main.click();
    await modal.getByLabel("Token tối đa mỗi lượt").fill("78901");
    await submit.click();
    await expect(row).toContainText("78.901");
    await choose.selectOption(second.id);
    await expect(
      page.getByRole("button", { name: "Dự án · Routing B" }),
    ).toBeVisible();
    await expect(row).toContainText("23.456");
    await choose.selectOption(first.id);
    await expect(row).toContainText("78.901");
    await main.click();
    const concurrent = await page.request.put(base + "/agents", {
      headers,
      data: { version: 1, profiles: { main: { token_limit: 98765 } } },
    });
    expect(concurrent.ok()).toBeTruthy();
    await submit.click();
    await expect(modal.getByRole("alert")).toContainText(
      "Agent settings changed",
    );
    await page.keyboard.press("Escape");
    await page.getByRole("button", { name: "Làm mới dữ liệu" }).click();
    await expect(row).toContainText("98.765");
    await main.click();
    await modal.getByRole("button", { name: "Đặt lại về kế thừa" }).click();
    await expect(row).toContainText("23.456");
  } finally {
    const current = (await (await page.request.get(base + "/agents")).json())
      .global;
    if (current.version === before.version + 1) {
      const result = await page.request.put("/api/agents", {
        headers,
        data: {
          version: current.version,
          profiles: before.profiles,
          rules: before.rules,
          disabled_models: before.disabled_models,
        },
      });
      expect(result.ok()).toBeTruthy();
    }
  }
});

test("fallback settings handle a worker default lock and an unavailable catalog", async ({
  page,
}) => {
  const headers = { "x-factory-request": "1" };
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const { repository_root } = await (
    await page.request.get("/api/system")
  ).json();
  const project = await (
    await page.request.post("/api/projects", {
      headers,
      data: {
        name: "Fallback settings",
        repository: repository_root + "/fixture",
        checks: [["python3", "-V"]],
      },
    })
  ).json();
  const path = "/api/projects/" + project.id;
  const read = async () => (await page.request.get(path + "/agents")).json();
  await page.goto("/#/agents");
  await page
    .getByRole("combobox", { name: "Chọn dự án" })
    .selectOption(project.id);
  const dialog = page.getByRole("dialog");
  const open = page.getByRole("button", { name: "Cấu hình Helper" });
  const save = dialog.getByRole("button", { name: "Lưu hồ sơ" });
  await open.click();
  const control = dialog
    .getByRole("combobox", { name: "Model dự phòng", exact: true })
    .or(dialog.getByRole("textbox", { name: "Model dự phòng", exact: true }));
  if (await control.evaluate((e) => e.tagName === "INPUT")) {
    const off = dialog.getByLabel("Tắt dự phòng");
    await off.check();
    await expect(control).toBeDisabled();
    await save.click();
    await expect(dialog).not.toBeVisible();
    expect((await read()).project.profiles.helper.fallback_model).toBe("");
    await open.click();
    await expect(off).toBeChecked();
    await off.uncheck();
    await control.fill("alternate-id");
    await save.click();
    await expect(dialog).not.toBeVisible();
    expect((await read()).project.profiles.helper.fallback_model).toBe(
      "alternate-id",
    );
    return;
  }
  const { registry, global: initial } = await read();
  const primary = registry.models.find((m: { default: boolean }) => m.default);
  const spare = registry.models.find((m: { default: boolean }) => !m.default);
  test.skip(
    !primary || !spare,
    "Need a default and an alternate from the worker",
  );
  await control.selectOption(spare.id);
  await save.click();
  await expect(dialog).not.toBeVisible();
  await page.getByRole("button", { name: "Model Registry" }).click();
  const lock = page.getByRole("button", {
    name: "Tạm khóa " + primary.id,
    exact: true,
  });
  const unlock = page.getByRole("button", {
    name: "Mở lại " + primary.id,
    exact: true,
  });
  const draft = await (
    await page.request.post(path + "/tasks", {
      headers,
      data: {
        title: "Inspect only",
        criteria: "Show result",
        agent: { role: "helper" },
      },
    })
  ).json();
  const preview = async () =>
    (
      await (
        await page.request.get(path + "/tasks/" + draft.id + "/agent")
      ).json()
    ).agent_profile;
  expect((await preview()).model).toBe(primary.id);
  try {
    await lock.click();
    await dialog.getByRole("button", { name: "Tạm khóa model" }).click();
    await expect(unlock).toBeVisible();
    expect(await preview()).toMatchObject({
      model: spare.id,
      requested_model: primary.id,
      fallback_reason: "disabled",
    });
    await unlock.click();
    await dialog.getByRole("button", { name: "Mở lại model" }).click();
    await expect(lock).toBeVisible();
    expect((await preview()).model).toBe(primary.id);
  } finally {
    const state = (await read()).global;
    if (state.version === initial.version + 1) {
      await page.request.put("/api/agents", {
        headers,
        data: {
          version: state.version,
          profiles: initial.profiles,
          rules: initial.rules,
          disabled_models: initial.disabled_models,
        },
      });
    }
  }
});
