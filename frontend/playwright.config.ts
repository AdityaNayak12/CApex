import { randomBytes } from "node:crypto";
import { defineConfig, devices } from "@playwright/test";

// End-to-end tests drive the production build (CSP on) against a real backend on a throwaway SQLite database.
// Ports differ from the dev stack (8000/5173), so a running `docker compose` does not get in the way.
const API_PORT = 8100;
const WEB_PORT = 4180;
const API = `http://127.0.0.1:${API_PORT}`;
const WEB = `http://127.0.0.1:${WEB_PORT}`;
const python = process.env.E2E_PYTHON ?? "python";

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false, // tests share one backend; registration is rate-limited per IP
  workers: 1,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: { baseURL: WEB, trace: "retain-on-failure" },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: [
    {
      cwd: "../backend",
      command: `rm -rf .e2e && mkdir .e2e && ${python} -m alembic upgrade head && ${python} -m uvicorn app.main:app --host 127.0.0.1 --port ${API_PORT}`,
      url: `${API}/health/ready`,
      timeout: 120_000,
      reuseExistingServer: false,
      env: {
        DATABASE_URL: "sqlite:///./.e2e/e2e.db",
        EVIDENCE_STORAGE_ROOT: ".e2e/evidence",
        SECRET_KEY: randomBytes(32).toString("hex"),
        GOOGLE_CLIENT_ID: "e2e.apps.googleusercontent.com",
        ALLOWED_HOSTS: "127.0.0.1,localhost",
        CORS_ORIGINS: WEB,
        BCRYPT_ROUNDS: "4",
        APP_BASE_URL: WEB,
        EMAIL_OUTBOX_DIR: ".e2e/outbox", // sign-up confirmation links land here; e2e/journey.spec.ts opens them
      },
    },
    {
      command: `npx vite build && npx vite preview --host 127.0.0.1 --port ${WEB_PORT} --strictPort`,
      url: WEB,
      timeout: 120_000,
      reuseExistingServer: false,
      env: { VITE_API_BASE_URL: API, VITE_GOOGLE_CLIENT_ID: "" },
    },
  ],
});
