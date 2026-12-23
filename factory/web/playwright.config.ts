import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  workers: 1,
  timeout: 45000,
  use: { baseURL: "http://127.0.0.1:8790", trace: "retain-on-failure" },
  webServer: {
    command: "uv run --project .. python ../tests/e2e_server.py",
    url: "http://127.0.0.1:8790/healthz",
    reuseExistingServer: false,
    gracefulShutdown: { signal: "SIGTERM", timeout: 15000 },
    timeout: 30000,
  },
});
