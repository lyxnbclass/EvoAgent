import { defineConfig } from "@playwright/test";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const configuredE2eRoot = process.env.EVOAGENT_E2E_DIR?.trim();
const e2eRoot = configuredE2eRoot
  ? resolve(configuredE2eRoot)
  : resolve(tmpdir(), "evoagent-playwright-e2e");

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  workers: 1,
  timeout: 150_000,
  globalTimeout: 480_000,
  expect: { timeout: 20_000 },
  outputDir: join(e2eRoot, "playwright-output"),
  reporter: [
    ["list"],
    ["json", { outputFile: join(e2eRoot, "playwright-results.json") }],
  ],
  use: {
    baseURL: "http://127.0.0.1:15174",
    browserName: "chromium",
    channel: "msedge",
    headless: true,
    acceptDownloads: true,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
});
