import { expect, test } from "@playwright/test";

test("operator can configure independent verification, setup and automatic timing", async ({
  page,
}) => {
  const headers = { "x-factory-request": "1" };
  await page.request.post("/api/login", {
    headers,
    data: { username: "operator", password: "browser-tests-only-123" },
  });
  const system = await (await page.request.get("/api/system")).json();
  const name = "Workspace " + Date.now();
  await page.goto("/");
  await page.getByRole("button", { name: "Kết nối dự án" }).first().click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Tên dự án").fill(name);
  await dialog
    .getByLabel("Đường dẫn repository")
    .fill(system.repository_root + "/fixture");
  await dialog.getByLabel("Acceptance commands").fill('[["python3","-V"]]');
  await dialog.getByLabel("Lệnh chuẩn bị").fill('[["python3","-V"]]');
  await dialog.getByRole("button", { name: "Kết nối dự án" }).click();
  await expect(dialog).not.toBeVisible();
  const project = (await (await page.request.get("/api/projects")).json()).find(
    (p: { name: string }) => p.name === name,
  );
  expect(project.setup).toEqual([["python3", "-V"]]);
  await page.getByRole("button", { name: /Tạo run/ }).click();
  await dialog.getByLabel("Tên run").fill(name);
  const workflow = dialog.getByRole("combobox", {
    name: "Quy trình",
    exact: true,
  });
  await expect(workflow).toHaveValue("integrated");
  await expect(dialog).toContainText("duyệt cuối");
  await expect(dialog).toContainText("1 lệnh chuẩn bị");
  await expect(
    dialog.getByRole("spinbutton", { name: /Timeout/ }),
  ).toHaveAttribute("placeholder", /1800/);
  await workflow.selectOption("verified");
  const delivery = dialog.getByRole("combobox", {
    name: "Bàn giao",
    exact: true,
  });
  await delivery.selectOption("gitea");
  await expect(workflow).toHaveValue("verified");
  await expect(dialog).toContainText("Một chủ dự án khác phải duyệt PR");
  await delivery.selectOption("local");
  await expect(workflow).toHaveValue("verified");
  await dialog
    .getByRole("combobox", { name: "Runtime", exact: true })
    .selectOption("checks");
  await expect(workflow).toHaveCount(0);
  await dialog
    .getByRole("combobox", { name: "Runtime", exact: true })
    .selectOption("codex");
  await expect(workflow).toHaveValue("verified");
  await dialog.getByRole("button", { name: "Tạo run", exact: true }).click();
  await expect(dialog).not.toBeVisible();
  const runs = await (
    await page.request.get("/api/projects/" + project.id + "/runs")
  ).json();
  expect(runs).toHaveLength(1);
  expect(runs[0]).toMatchObject({
    setup: project.setup,
    workflow: "verified",
    timeout: 1800,
    duration: 21600,
  });
  await expect(
    page.getByText("Tester độc lập · Duyệt từng việc", { exact: true }),
  ).toBeVisible();
});
