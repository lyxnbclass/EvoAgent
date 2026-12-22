import { test, expect, type Page } from "@playwright/test";
import { get as httpGet } from "node:http";
import { spawn, type ChildProcess } from "node:child_process";
import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const e2eDirectory = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(e2eDirectory, "../..");
const python = join(workspaceRoot, ".venv", "Scripts", "python.exe");
const apiBase = "http://127.0.0.1:18000";
const webDirectory = resolve(e2eDirectory, "..");
const configuredE2eRoot = process.env.EVOAGENT_E2E_DIR?.trim();
const e2eRoot = configuredE2eRoot
  ? resolve(configuredE2eRoot)
  : resolve(tmpdir(), "evoagent-playwright-e2e");

let databaseDirectory = "";
let databasePath = "";
let mismatchExperimentId = "";
let apiProcess: ChildProcess | null = null;
let workerProcess: ChildProcess | null = null;
let webProcess: ChildProcess | null = null;
let markerDirectory = "";
let webOutput = "";
let apiOutput = "";

test.beforeAll(async () => {
  if (!existsSync(python)) throw new Error(`Python environment not found: ${python}`);
  mkdirSync(e2eRoot, { recursive: true });
  databaseDirectory = mkdtempSync(join(e2eRoot, "run-"));
  databasePath = join(databaseDirectory, "acceptance.sqlite3");
  markerDirectory = join(databaseDirectory, "markers");
  mkdirSync(markerDirectory);

  const seeded = execFileSync(
    python,
    [join(webDirectory, "e2e", "seed_incompatible_demo.py"), "--db", databasePath],
    { cwd: workspaceRoot, encoding: "utf8" },
  );
  mismatchExperimentId = (JSON.parse(seeded.trim()) as { experiment_id: string }).experiment_id;
  startWeb();
  await waitForWeb();
  startApi();
  await waitForApi();
  startWorker();
  await expect.poll(async () => {
    const experiment = await getExperiment(mismatchExperimentId);
    return experiment.latest_job?.status ?? "missing";
  }, { timeout: 60_000 }).toBe("completed");
});

test.afterAll(async () => {
  await stopProcess(workerProcess);
  await stopProcess(apiProcess);
  await stopProcess(webProcess);
  workerProcess = null;
  apiProcess = null;
  webProcess = null;
});

test("creates, runs, compares, exports, cancels, recovers, and retains DEMO history", async ({ page }) => {
  test.setTimeout(360_000);
  await page.goto("/experiments/new");
  const hillId = await createExperiment(page, "m5b-e2e-cancel-resume-hill-climb", "hill_climb");

  const runRequest = page.waitForRequest((request) =>
    request.method() === "POST" && request.url().endsWith(`/experiments/${hillId}/runs`),
  );
  const runResponse = page.waitForResponse((response) =>
    response.request().method() === "POST" && response.url().endsWith(`/experiments/${hillId}/runs`),
  );
  await page.getByRole("button", { name: "Start DEMO run" }).click();
  const startRequest = await runRequest;
  const acceptedResponse = await runResponse;
  expect(acceptedResponse.status()).toBe(202);
  const idempotencyKey = (await startRequest.headers())["idempotency-key"];
  expect(idempotencyKey).toBeTruthy();
  const accepted = await acceptedResponse.json() as { job_id: string; status: string };
  const duplicate = await page.request.post(
    `${apiBase}/api/v1/experiments/${hillId}/runs`,
    { headers: { "Idempotency-Key": idempotencyKey! } },
  );
  expect(duplicate.status()).toBe(202);
  expect((await duplicate.json()).job_id).toBe(accepted.job_id);
  await expect.poll(async () => (await getJob(accepted.job_id)).status).toBe("running");

  await expect(page.getByRole("button", { name: "Cancel run" })).toBeVisible();
  page.once("dialog", (dialog) => dialog.accept());
  await page.getByRole("button", { name: "Cancel run" }).click();
  await expect.poll(async () => (await getJob(accepted.job_id)).status).toBe("cancelled");
  await expect(page.getByRole("button", { name: "Resume run" })).toBeVisible();

  const resumeResponse = page.waitForResponse((response) =>
    response.request().method() === "POST" && response.url().endsWith(`/runs/${hillId}/resume`),
  );
  await page.getByRole("button", { name: "Resume run" }).click();
  const resumed = await resumeResponse;
  expect(resumed.status()).toBe(202);
  const resumedJob = await resumed.json() as { job_id: string };
  await expect.poll(async () => (await getJob(resumedJob.job_id)).status, { timeout: 60_000 }).toBe("completed");
  const cancellationStats = JSON.parse(execFileSync(
    python,
    [join(webDirectory, "e2e", "verify_e2e_records.py"), "--db", databasePath, "--experiment-id", hillId],
    { cwd: workspaceRoot, encoding: "utf8" },
  ).trim()) as { job_count: number; baseline_attempts: number; baseline_certifications: number };
  expect(cancellationStats).toEqual({ job_count: 2, baseline_attempts: 2, baseline_certifications: 2 });
  await expect(page.locator(".detail-heading")).toContainText("completed");
  await expect(page.getByText("gate-001", { exact: true }).first()).toBeVisible();
  await expect(page.getByText("gate-002", { exact: true }).first()).toBeVisible();

  const jsonDownloadPromise = page.waitForEvent("download");
  await page.getByRole("link", { name: "Export JSON" }).click();
  const jsonDownload = await jsonDownloadPromise;
  const jsonText = readFileSync((await jsonDownload.path())!, "utf8");
  const jsonExport = JSON.parse(jsonText) as {
    experiment: { experiment_id: string };
    tasks: unknown[];
  };
  expect(jsonExport.experiment.experiment_id).toBe(hillId);
  expect(jsonExport.tasks).toHaveLength(8);

  const csvDownloadPromise = page.waitForEvent("download");
  await page.getByRole("link", { name: "Export CSV" }).click();
  const csvDownload = await csvDownloadPromise;
  const csvText = readFileSync((await csvDownload.path())!, "utf8");
  expect(csvText).toContain("gate-001");
  expect(csvText).toContain("gate-002");
  expect(csvText.split(/\r?\n/).filter(Boolean)).toHaveLength(9);

  await page.getByRole("link", { name: /Open candidate lineage/ }).click();
  await expect(page.getByRole("heading", { name: "Candidate lineage" })).toBeVisible();
  await expect(page.getByText("Root candidate").first()).toBeVisible();
  await page.getByRole("link", { name: "Back to run detail" }).click();

  const crashId = await createExperiment(page, "m5b-e2e-worker-crash-hill-climb", "hill_climb");
  const crashAccepted = await startThroughUi(page, crashId);
  const crashMarkerPath = join(markerDirectory, `crash-ready-${crashId}`);
  await waitForFile(crashMarkerPath, 30_000);
  await stopProcess(workerProcess);
  workerProcess = null;
  await delay(3_500);
  startWorker();
  await expect.poll(async () => {
    const job = await getJob(crashAccepted.job_id);
    return `${job.status}:${job.attempt_number}`;
  }, { timeout: 60_000 }).toBe("completed:2");
  await expect.poll(async () => (await getExperiment(crashId)).status, { timeout: 30_000 }).toBe("completed");
  const recoveryStats = JSON.parse(execFileSync(
    python,
    [join(webDirectory, "e2e", "verify_e2e_records.py"), "--db", databasePath, "--experiment-id", crashId],
    { cwd: workspaceRoot, encoding: "utf8" },
  ).trim()) as { job_count: number; baseline_attempts: number; baseline_certifications: number };
  expect(recoveryStats).toEqual({ job_count: 1, baseline_attempts: 2, baseline_certifications: 2 });

  await page.goto("/experiments/new");
  const ppcId = await createExperiment(page, "m5b-e2e-ppc", "ppc");
  const ppcAccepted = await startThroughUi(page, ppcId);
  await expect.poll(async () => (await getJob(ppcAccepted.job_id)).status, { timeout: 60_000 }).toBe("completed");
  await expect.poll(async () => (await getExperiment(ppcId)).status, { timeout: 30_000 }).toBe("completed");
  await page.goto(`/lineage/${encodeURIComponent(ppcId)}`);
  await expect(page.getByRole("heading", { name: "Candidate lineage" })).toBeVisible();
  const secondGeneration = page.getByRole("button", { name: /Gen 2/ }).first();
  await expect(secondGeneration).toBeVisible();
  await secondGeneration.click();
  await expect(page.getByText(/Lessons:\s*lesson-/).first()).toBeVisible();
  await expect(page.getByText(/Evidence IDs:\s*trace-/).first()).toBeVisible();

  await page.goto("/compare");
  await expect(page.getByRole("heading", { name: "Strategy comparison" })).toBeVisible();
  await page.getByRole("button", { name: "Compare selected runs" }).click();
  await expect(page.getByText("Gate score comparability")).toBeVisible();
  await expect(page.getByText("Comparable", { exact: true })).toBeVisible();
  await expect(page.getByText("Per-task Gate matrix")).toBeVisible();
  await expect(page.getByText("gate-001", { exact: true })).toBeVisible();
  await expect(page.getByText("gate-002", { exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: "JSON" }).first()).toBeVisible();
  await expect(page.getByRole("link", { name: "CSV" }).first()).toBeVisible();
  const comparisonScreenshot = join(databaseDirectory, "comparison.png");
  await page.screenshot({ path: comparisonScreenshot, fullPage: true });
  writeFileSync(join(databaseDirectory, "evidence.txt"), `Hill Climb: ${hillId}\nPPC: ${ppcId}\nMismatch: ${mismatchExperimentId}\nScreenshot: ${comparisonScreenshot}\n`);

  await page.getByRole("button", { name: "Switch to Chinese" }).click();
  await page.getByRole("checkbox", { name: new RegExp(mismatchExperimentId) }).check();
  await expect(page.getByRole("alert")).toContainText("这些记录使用不同的冻结 Gate 评分契约");
  await page.getByRole("button", { name: "查看对照被拒绝的原因" }).click();
  await expect(page.getByRole("alert").last()).toContainText("不一致的评测字段：evaluation_tasks");
  await page.screenshot({ path: join(databaseDirectory, "incompatible-compare-zh.png"), fullPage: true });

  await stopProcess(workerProcess);
  workerProcess = null;
  await stopProcess(apiProcess);
  apiProcess = null;
  startApi();
  await waitForApi();
  startWorker();
  await page.goto("/experiments");
  await expect(page.getByText("m5b-e2e-cancel-resume-hill-climb")).toBeVisible();
  await expect(page.getByText("m5b-e2e-worker-crash-hill-climb")).toBeVisible();
  await expect(page.getByText("m5b-e2e-ppc")).toBeVisible();
  await expect(page.getByText("m5b-e2e-incompatible-contract")).toBeVisible();
});

async function createExperiment(page: Page, name: string, strategy: "hill_climb" | "ppc"): Promise<string> {
  await page.goto("/experiments/new");
  await page.getByLabel("Experiment name").fill(name);
  await page.getByRole("combobox").first().selectOption(strategy);
  await page.getByRole("button", { name: "Create experiment" }).click();
  await expect(page.getByRole("heading", { name })).toBeVisible();
  const url = new URL(page.url());
  return decodeURIComponent(url.pathname.split("/").at(-1) ?? "");
}

async function startThroughUi(page: Page, experimentId: string): Promise<{ job_id: string }> {
  const response = page.waitForResponse((item) =>
    item.request().method() === "POST" && item.url().endsWith(`/experiments/${experimentId}/runs`),
  );
  await page.getByRole("button", { name: "Start DEMO run" }).click();
  const accepted = await response;
  expect(accepted.status()).toBe(202);
  return await accepted.json() as { job_id: string };
}

async function getJob(jobId: string): Promise<{ status: string; attempt_number: number }> {
  return getJson(`${apiBase}/api/v1/jobs/${jobId}`);
}

async function getExperiment(experimentId: string): Promise<{
  status: string;
  latest_job: { status: string } | null;
}> {
  return getJson(`${apiBase}/api/v1/experiments/${experimentId}`);
}

function startApi(): void {
  apiOutput = "";
  apiProcess = spawn(python, [
    "-m", "uvicorn", "evoagent.api.app:app", "--host", "127.0.0.1", "--port", "18000",
  ], { cwd: workspaceRoot, env: { ...process.env, EVOAGENT_DB: databasePath }, stdio: ["ignore", "pipe", "pipe"], windowsHide: true });
  apiProcess.stdout?.setEncoding("utf8");
  apiProcess.stderr?.setEncoding("utf8");
  apiProcess.stdout?.on("data", (chunk: string) => { apiOutput += chunk; });
  apiProcess.stderr?.on("data", (chunk: string) => { apiOutput += chunk; });
  apiProcess.on("error", (error) => { apiOutput += `spawn error: ${error.message}`; });
}

function startWeb(): void {
  webOutput = "";
  const entry = join(webDirectory, "node_modules", "vite", "bin", "vite.js");
  if (!existsSync(entry)) throw new Error(`Vite entry point not found: ${entry}`);
  webProcess = spawn(process.execPath, [
    entry,
    "--host", "127.0.0.1", "--port", "15174",
  ], {
    cwd: webDirectory,
    env: { ...process.env, EVOAGENT_API_PROXY: apiBase },
    stdio: ["ignore", "pipe", "pipe"],
    windowsHide: true,
  });
  webProcess.stdout?.setEncoding("utf8");
  webProcess.stderr?.setEncoding("utf8");
  webProcess.stdout?.on("data", (chunk: string) => { webOutput += chunk; });
  webProcess.stderr?.on("data", (chunk: string) => { webOutput += chunk; });
  webProcess.on("error", (error) => { webOutput += `spawn error: ${error.message}`; });
}

function startWorker(): void {
  workerProcess = spawn(python, [
    join(webDirectory, "e2e", "worker_harness.py"), "--db", databasePath, "--poll-seconds", "1",
  ], {
    cwd: workspaceRoot,
    env: {
      ...process.env,
      E2E_CANCEL_EXPERIMENT_NAME: "m5b-e2e-cancel-resume-hill-climb",
      E2E_CRASH_EXPERIMENT_NAME: "m5b-e2e-worker-crash-hill-climb",
      E2E_MARKER_DIRECTORY: markerDirectory,
    },
    stdio: "ignore",
    windowsHide: true,
  });
}

async function waitForApi(): Promise<void> {
  const deadline = Date.now() + 30_000;
  let lastError = "no response";
  while (Date.now() < deadline) {
    if (apiProcess?.exitCode !== null) {
      throw new Error(`API exited before becoming ready (${apiProcess?.exitCode}): ${apiOutput}`);
    }
    try {
      const response = await getText(`${apiBase}/api/v1/health`);
      if (response.status === 200) return;
      lastError = `HTTP ${response.status}: ${response.body}`;
    } catch (error: unknown) {
      lastError = error instanceof Error ? error.message : String(error);
    }
    await delay(250);
  }
  throw new Error(`API did not become ready (${lastError}): ${apiOutput}`);
}

async function waitForWeb(): Promise<void> {
  const deadline = Date.now() + 30_000;
  while (Date.now() < deadline) {
    if (webProcess?.exitCode !== null) {
      throw new Error(`Vite exited before becoming ready (${webProcess?.exitCode}): ${webOutput}`);
    }
    const plainOutput = webOutput.replace(
      /\u001b(?:\[[0-9;?]*[ -/]*[@-~]|\][^\u0007\u001b]*(?:\u0007|\u001b\\))/g,
      "",
    );
    if (plainOutput.includes("Local:   http://127.0.0.1:15174/")) return;
    await delay(250);
  }
  throw new Error(`Vite did not report ready at 127.0.0.1:15174: ${webOutput}`);
}

async function getJson<T>(url: string): Promise<T> {
  const response = await getText(url);
  if (response.status < 200 || response.status >= 300) {
    throw new Error(`HTTP request failed: ${response.status} ${url}`);
  }
  return JSON.parse(response.body) as T;
}

function getText(url: string): Promise<{ status: number; body: string }> {
  return new Promise((resolveResponse, reject) => {
    const request = httpGet(url, (response) => {
      const chunks: Buffer[] = [];
      response.on("data", (chunk: Buffer | string) => chunks.push(Buffer.from(chunk)));
      response.on("end", () => resolveResponse({
        status: response.statusCode ?? 0,
        body: Buffer.concat(chunks).toString("utf8"),
      }));
    });
    request.setTimeout(5_000, () => request.destroy(new Error("HTTP request timed out")));
    request.on("error", reject);
  });
}

async function waitForFile(path: string, timeoutMs: number): Promise<void> {
  await expect.poll(() => existsSync(path), { timeout: timeoutMs, intervals: [50, 100, 250] }).toBe(true);
}

async function stopProcess(child: ChildProcess | null): Promise<void> {
  if (!child || child.exitCode !== null || child.signalCode !== null) return;
  let exited = false;
  const exitPromise = new Promise<void>((resolveExit) => {
    child.once("exit", () => {
      exited = true;
      resolveExit();
    });
  });
  child.kill();
  await Promise.race([exitPromise, delay(5_000)]);
  if (!exited && child.exitCode === null && child.signalCode === null) {
    child.kill("SIGKILL");
    await Promise.race([exitPromise, delay(5_000)]);
  }
}
