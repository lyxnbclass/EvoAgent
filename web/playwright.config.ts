import { defineConfig } from "@playwright/test";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const webDirectory = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(webDirectory, "..");

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  workers: 1,
  timeout: 150_000,
  globalTimeout: 480_000,
  expect: { timeout: 20_000 },
  outputDir: resolve(workspaceRoot, ".evoagent/m5b-playwright-output"),
  reporter: [
    ["list"],
    ["json", { outputFile: resolve(workspaceRoot, ".evoagent/m5b-playwright-results.json") }],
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
