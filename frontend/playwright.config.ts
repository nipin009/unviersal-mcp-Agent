import { defineConfig, devices } from "@playwright/test";

// E2E against the real stack: API (uv) + Vite dev server. Needs `make up` (Postgres) and
// Ollama running. Credentials come from the repo's .env (NEXUS_ADMIN_EMAIL/PASSWORD).
export default defineConfig({
  testDir: "./e2e",
  timeout: 240_000,
  expect: { timeout: 180_000 },
  workers: 1,
  reporter: [["list"]],
  use: {
    baseURL: "http://127.0.0.1:5173",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    ...devices["Desktop Chrome"],
    viewport: { width: 1360, height: 860 },
  },
  webServer: [
    {
      command: "uv run nexus serve --port 8000",
      cwd: "..",
      url: "http://127.0.0.1:8000/health/live",
      reuseExistingServer: true,
      timeout: 120_000,
    },
    {
      command: "npm run dev -- --host 127.0.0.1",
      url: "http://127.0.0.1:5173",
      reuseExistingServer: true,
      timeout: 60_000,
    },
  ],
});
