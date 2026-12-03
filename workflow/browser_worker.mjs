/*
 * Execute and record real canvas input with Playwright in an isolated Chromium context.
 * Python validates the plan and runs the loopback HTTP server.
 */
import fs from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";

const options = JSON.parse(fs.readFileSync(0, "utf8"));
const require = createRequire(import.meta.url);
const report = { status: "not_run", cases: [], console: [], page_errors: [] };
let browser;

async function openGame() {
  const viewport = options.viewport || { width: 960, height: 640 };
  const page = await browser.newPage({ viewport, serviceWorkers: "block" });
  await page.route("**/*", route => route.request().url().startsWith(options.origin + "/")
    ? route.continue() : route.abort());
  await page.routeWebSocket("**/*", socket => socket.close());
  page.on("console", message => report.console.push({ level: message.type(), text: message.text() }));
  page.on("pageerror", error => report.page_errors.push(error.message));
  await page.goto(options.origin + "/index.html", { waitUntil: "domcontentloaded", timeout: 30000 });
  const canvas = options.surface === "page" ? null : page.locator("canvas").first();
  if (canvas) {
    await canvas.waitFor({ state: "visible", timeout: 30000 });
    await canvas.focus();
  }
  return { page, canvas, gameState: page.locator("html") };
}

async function performSteps(game, steps) {
  const { page, canvas } = game;
  for (const step of steps) {
    if (step.action === "click") {
      if (canvas) {
        await canvas.click({ position: { x: step.x, y: step.y }, timeout: 5000 });
      } else {
        await page.mouse.click(step.x, step.y);
      }
    } else if (step.action === "hold") {
      await page.keyboard.down(step.key);
      try {
        await page.waitForTimeout(step.ms);
      } finally {
        await page.keyboard.up(step.key);
      }
    } else {
      await page.keyboard.press(step.key);
    }
  }
}

function waitForState(game, expected) {
  return game.page.waitForFunction(
    state => document.documentElement.dataset.gameState === state,
    expected, { timeout: 15000 }
  );
}

async function inspectFraming(game, result) {
  if (!result.framing?.length) return;
  const bounds = await game.page.evaluate(async () => {
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    return JSON.parse(document.documentElement.dataset.gameBounds || "{}");
  });
  result.framing_results = result.framing.map(({ id, area, max_size }) => {
    const rect = bounds?.[id];
    const valid = Array.isArray(rect) && rect.length === 4 && rect.every(Number.isFinite)
      && rect[2] > 0 && rect[3] > 0;
    if (!valid) {
      return { id, status: "failed", reason: "缺少角色的实际绘制边界" };
    }
    const [x, y, w, h] = rect;
    const [left, top, width, height] = area;
    const inside = x >= left && y >= top && x + w <= left + width && y + h <= top + height;
    const fits = w <= max_size[0] && h <= max_size[1];
    return { id, actual: rect, status: inside && fits ? "passed" : "failed",
      reason: !inside ? "角色越出可见区域" : !fits ? "角色尺寸超过上限" : undefined };
  });
  const failures = result.framing_results.filter(entry => entry.status === "failed");
  if (failures.length) {
    throw new Error(failures.map(entry =>
      "画面检查 " + entry.id + " · " + entry.reason + " · 实测 " + JSON.stringify(entry.actual ?? null)
    ).join(" / "));
  }
}

async function inspectSprites(game, result) {
  const checks = options.sprites?.[result.id];
  if (!checks?.length) return;
  result.sprite_results = await game.page.evaluate(async checks => {
    const end = performance.now() + 1800;
    let results;
    do {
      await new Promise(resolve => requestAnimationFrame(resolve));
      let sprites;
      try {
        sprites = JSON.parse(document.documentElement.dataset.gameSprites || "{}");
      } catch {
        sprites = {};
      }
      results = checks.map(({ id, pose, texture, region }) => {
        const drawn = sprites?.[id];
        const actual = drawn && { texture: drawn.texture, region: drawn.region, visible: drawn.visible };
        const matchingFrame = Array.isArray(actual?.region) && actual.region.length === 4
          && region.every((value, n) => value === actual.region[n]);
        const passed = actual?.visible === true && actual.texture === texture && matchingFrame;
        return { id, pose, status: passed ? "passed" : "failed", actual: actual ?? null };
      });
      if (results.every(item => item.status === "passed")) break;
    } while (performance.now() < end);
    return results;
  }, checks);
  const failures = result.sprite_results.filter(item => item.status === "failed");
  if (failures.length) {
    throw new Error(failures.map(({ id, pose, actual }) =>
      "主体贴图 " + id + " · 预期 " + pose + " · 实测 " + JSON.stringify(actual)
    ).join(" / "));
  }
}

try {
  const { chromium } = require(path.resolve(options.playwright));
  browser = await chromium.launch({
    executablePath: options.executable || undefined,
    args: ["--enable-unsafe-swiftshader"],
  });
  report.browser_version = browser.version();
  if (options.probe) {
    report.status = "passed";
  } else {
    let game = await openGame();
    let blocked = false;
    for (const testCase of options.cases) {
      const result = { ...testCase, status: "not_run" };
      report.cases.push(result);
      const choice = testCase.id === "choice_a" || testCase.id === "choice_b";
      if (blocked && !choice) {
        result.reason = "前置路径失败";
        continue;
      }
      const start = performance.now();
      try {
        if (choice) {
          await game?.page.close();
          game = null;
          game = await openGame();
          await waitForState(game, options.cases[0].expected);
          await performSteps(game, testCase.setup.steps);
          await waitForState(game, testCase.setup.expected);
          result.setup_actual = await game.gameState.getAttribute("data-game-state");
        }
        const before = await game.gameState.getAttribute("data-game-state");
        if (before === testCase.expected && testCase.steps.length) {
          throw new Error("操作前已经处于预期状态，无法证明此路径有效");
        }
        await performSteps(game, testCase.steps);
        await waitForState(game, testCase.expected);
        await inspectSprites(game, result);
        if (options.check_framing) await inspectFraming(game, result);
        result.status = "passed";
      } catch (error) {
        result.status = "failed";
        result.error = error.message;
        if (!choice) blocked = true;
      }
      result.actual = game ? await game.gameState.getAttribute("data-game-state") : null;
      result.seconds = Math.round(performance.now() - start) / 1000;
      if (game) {
        result.screenshot = testCase.id + ".png";
        await game.page.screenshot({ path: path.join(options.out, result.screenshot), timeout: 10000 });
      }
    }
    const blockingError = message => options.actionable_errors
      ? /SCRIPT ERROR|WebAssembly\.(?:RuntimeError|CompileError|LinkError)|WebGL context lost/i.test(message.text)
      : message.level === "error";
    report.runtime_errors = report.console.filter(blockingError).map(message => message.text);
    const noErrors = !report.page_errors.length && !report.runtime_errors.length;
    report.status = noErrors && report.cases.every(entry => entry.status === "passed")
      ? "passed" : "failed";
  }
} catch (error) {
  report.error = error.message;
  report.status = "failed";
} finally {
  if (browser) await browser.close();
  process.stdout.write(JSON.stringify(report));
}
