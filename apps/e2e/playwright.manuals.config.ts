import { execFileSync } from "node:child_process";

import { defineConfig, devices } from "@playwright/test";

import {
  API_PORT,
  API_URL,
  DOCTOR_TOTP_SECRET,
  MINIAPP_URL,
  PASSWORD,
  ROOT,
  WEB_URL,
  envValue,
} from "./src/env";

/**
 * Screenshots for the user manuals (`docs/manuals/img`), not a test suite.
 *
 * Run with `make manuals-screens`. The target moves every port off the
 * development ones and points Redis at its own database, so a running
 * `make api` / `make web` is not disturbed. Postgres is the local one, but the
 * data lives in a separate `<db>_manuals` database that `seed_manuals.py`
 * drops and fills on every run: a tidy, invented clinic instead of the e2e
 * leftovers of the working database. Real patient data is never involved.
 */
const DATABASE_URL = manualsDatabase(envValue("DATABASE_URL", ""));

function manualsDatabase(url: string): string {
  if (!url) throw new Error("DATABASE_URL is not set in the root .env");
  const parsed = new URL(url.replace("+asyncpg", ""));
  const name = parsed.pathname.replace("/", "") || "ketocare";
  return url.replace(
    /\/[^/?]+(\?|$)/,
    `/${name.endsWith("_manuals") ? name : `${name}_manuals`}$1`,
  );
}

function seed(): void {
  execFileSync("uv", ["run", "python", "infra/scripts/seed_manuals.py"], {
    cwd: ROOT,
    stdio: "inherit",
    env: {
      ...process.env,
      DATABASE_URL: envValue("DATABASE_URL", ""),
      MANUALS_PASSWORD: PASSWORD,
      MANUALS_TOTP_SECRET: DOCTOR_TOTP_SECRET,
    },
  });
}

// The seed runs here, before the servers start: the API must not hold
// connections to a database that is about to be dropped. Workers load this
// file again (they have TEST_WORKER_INDEX) and must not reseed.
if (!process.env.TEST_WORKER_INDEX) seed();

// A neutral bot name: the developer's own test bot would otherwise appear on
// the «Интеграции» screen.
const serverEnv = {
  ...process.env,
  DATABASE_URL,
  BOT_USERNAME: "clinic_keto_bot",
} as Record<string, string>;

export default defineConfig({
  testDir: "./manuals",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [["list"]],
  timeout: 180_000,
  expect: { timeout: 15_000 },
  use: {
    baseURL: WEB_URL,
    locale: "ru-RU",
    timezoneId: "Asia/Tashkent",
    colorScheme: "light",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: [
    {
      command: `uv run uvicorn api.main:app --app-dir apps/api/src --no-proxy-headers --port ${API_PORT}`,
      url: `${API_URL}/health`,
      cwd: ROOT,
      env: serverEnv,
      reuseExistingServer: false,
      timeout: 120_000,
    },
    {
      command: "pnpm --filter @ketocare/web run dev -- --strictPort",
      url: WEB_URL,
      cwd: ROOT,
      env: serverEnv,
      reuseExistingServer: false,
      timeout: 120_000,
    },
    {
      command: "pnpm --filter @ketocare/miniapp run dev -- --strictPort",
      url: MINIAPP_URL,
      cwd: ROOT,
      env: serverEnv,
      reuseExistingServer: false,
      timeout: 120_000,
    },
  ],
});
