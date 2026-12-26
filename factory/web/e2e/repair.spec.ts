import { expect, test } from "@playwright/test";

test("the bell resumes a task from the failed SHA after two automatic repairs", async ({
  page,
}) => {
  test.skip(process.env.FACTORY_LIVE_CODEX === "1", "Uses the disposable CLI");
  await page.goto("/");
  await page.getByLabel("Mật khẩu").fill("browser-tests-only-123");
  await page.getByRole("button", { name: "Vào công xưởng" }).click();
  const headers = { "x-factory-request": "1" };
  const system = async () =>
    page.request.get("/api/system").then((response) => response.json());
  await expect.poll(async () => (await system()).codex_available).toBe(true);
  const project = await page.request
    .post("/api/projects", {
      headers,
      data: {
        name: "Repair browser fixture",
        repository: (await system()).repository_root + "/fixture",
        checks: [
          [
            "python3",
            "-c",
            "from pathlib import Path; assert Path('first-change.txt').is_file()",
          ],
          [
            "python3",
            "-c",
            "from pathlib import Path; actual = int(Path('implementation.txt').read_text()); print('Acceptance failure: expected version 4'); print('Authorization: Bearer fixture-secret-for-tests-123'); raise SystemExit(actual < 4)",
          ],
        ],
      },
    })
    .then(async (res) => {
      expect(res.ok()).toBe(true);
      return res.json();
    });
  const root = "/api/projects/" + project.id;
  const model = "fixture-browser-repair";
  const item = await page.request
    .post(root + "/tasks", {
      headers,
      data: {
        title: "Repair this implementation",
        criteria: "The complete suite must pass",
        agent: { model },
      },
    })
    .then((res) => res.json());
  const dispatch = await page.request.post(
    root + "/tasks/" + item.id + "/dispatch",
    {
      headers,
      data: {
        version: item.version,
        runtime: "codex",
        idempotency_key: "browser-repair-chain",
      },
    },
  );
  expect(dispatch.ok()).toBe(true);
  const attempts = async () =>
    page.request.get(root + "/attempts").then((res) => res.json());
  const pending = async () =>
    page.request
      .get("/api/pending-plan-questions")
      .then((res) => res.json())
      .then((value) =>
        value.questions.filter(
          (question: { project_id: string }) =>
            question.project_id === project.id,
        ),
      );
  await expect
    .poll(async () => (await pending()).length, { timeout: 25_000 })
    .toBe(1);
  const bell = page.getByRole("button", { name: /^Câu hỏi chờ trả lời · \d+/ });
  await expect(bell).toBeVisible();
  const [pinned, firstRepair, initial] = await attempts();
  expect(pinned.status).toBe("question");
  expect(pinned.repair.round).toBe(2);
  expect(firstRepair.repair.round).toBe(1);
  expect(initial.status).toBe("failed");

  async function lockModel(locked: boolean) {
    const { global } = await page.request
      .get(root + "/agents")
      .then((res) => res.json());
    const disabled = new Set<string>(global.disabled_models);
    if (locked) disabled.add(model);
    else disabled.delete(model);
    const result = await page.request.put("/api/agents", {
      headers,
      data: {
        version: global.version,
        profiles: global.profiles,
        rules: global.rules,
        disabled_models: [...disabled],
      },
    });
    expect(result.ok()).toBe(true);
  }
  const question = page.getByRole("dialog", {
    name: "Kẹt sau hai lượt tự sửa",
  });
  await lockModel(true);
  try {
    await bell.click();
    await page
      .getByRole("button", {
        name: /Kẹt kiểm thử · Repair this implementation/,
      })
      .click();
    await expect(question).toContainText("Chưa thể tiếp tục lượt sửa");
    await expect(
      question.getByRole("button", { name: "Trả lời và tiếp tục" }),
    ).toHaveCount(0);
    expect(await attempts()).toHaveLength(3);
  } finally {
    await lockModel(false);
  }
  const refresh = question.getByRole("button", {
    name: "Kiểm tra lại điều kiện",
  });
  if (await refresh.isVisible()) await refresh.click();
  await expect(
    question.getByRole("heading", { name: item.title }),
  ).toBeVisible();
  await question.getByText("Kiểm tra 2 · mã thoát 1").click();
  await expect(
    question.getByText("Acceptance failure: expected version 4"),
  ).toBeVisible();
  await expect(question).not.toContainText("fixture-secret-for-tests-123");
  await question
    .getByLabel("Câu trả lời")
    .fill("Use the existing implementation and finish");
  await question.getByRole("button", { name: "Trả lời và tiếp tục" }).click();
  await expect(question.getByRole("status")).toHaveText(
    "Đã lưu chỉ dẫn và xếp hàng lượt tiếp theo.",
  );
  await expect.poll(async () => (await pending()).length).toBe(0);

  await expect
    .poll(async () => (await attempts())[0]?.status, { timeout: 12_000 })
    .toBe("review");
  const rows = await attempts();
  expect(rows).toHaveLength(4);
  expect(rows[0].repair.head_sha).toBe(pinned.head_sha);
  expect(rows[0].task_id).toBe(item.id);
  expect(
    rows[0].checks.map((check: { exit_code: number }) => check.exit_code),
  ).toEqual([0, 0]);
  const timeline = await page.request
    .get(root + "/progress")
    .then((res) => res.json());
  expect(timeline.accepted).toBe(0);
});
