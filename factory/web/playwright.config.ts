import { defineConfig } from "@playwright/test";

const port = Number(process.env.FACTORY_E2E_PORT || 8790);
if (!Number.isInteger(port) || port < 1024 || port > 65535)
  throw new Error("Invalid FACTORY_E2E_PORT");
const baseURL = `http://127.0.0.1:${port}`;
export default defineConfig({
  testDir: "./e2e",
  workers: 1,
  timeout: 45000,
  use: { baseURL, trace: "retain-on-failure" },
  webServer: {
    command: "uv run --project .. python ../tests/e2e_server.py",
    env: { FACTORY_E2E_WATCH_STDIN: "1" },
    url: baseURL + "/healthz",
    reuseExistingServer: false,
    gracefulShutdown: { signal: "SIGTERM", timeout: 15000 },
    timeout: 30000,
  },
});
