// The browser half of scripts/first_hour_walk.py: one headless Chromium page driven by JSON lines on stdin, one JSON reply a line on stdout.
// Headless only: no window opens and nothing takes the keyboard. PLAYWRIGHT_MODULE may point to an existing Playwright installation (as the page tests in
// landing-page/tests do), BROWSER_EXECUTABLE to a Chromium to use instead of Playwright's own.
//
// Each request is {id, op, ...}; each reply {id, ok, result | error, counts}. counts are running totals: clicks (presses, fills, picks and file choices a
// person makes), pages (addresses the page showed) and api (requests to /api/). problems: the /api/ answers since the last `problems` op that refused or
// failed (a status of 400 or more, or a 200 whose body says refused), each with what the service said.
import { createInterface } from "node:readline";
import path from "node:path";

const { chromium } = await import(process.env.PLAYWRIGHT_MODULE || "playwright");

let browser, context, page, shots;
const counts = { clicks: 0, pages: 0, api: 0 };
let problems = [];
let lastUrl = "";

const said = (body) => {
  if (!body || typeof body !== "object") return null;
  return body.error ?? body.reason ?? null;
};

function all(spec) {
  const scope = spec.within === "dialog" ? page.getByRole("dialog") : page;
  if (spec.role) return scope.getByRole(spec.role, { name: spec.name, exact: spec.exact ?? false, ...(spec.disabled === undefined ? {} : { disabled: spec.disabled }) });
  if (spec.label) return scope.getByLabel(spec.label, { exact: spec.exact ?? false });
  if (spec.placeholder) return scope.getByPlaceholder(spec.placeholder);
  if (spec.text) return scope.getByText(spec.text, { exact: spec.exact ?? false });
  return scope.locator(spec.css);
}

const locate = (spec) => all(spec).nth(spec.nth ?? 0);

async function visibleTexts(selector) {
  return page.$$eval(selector, (els) => els.filter((e) => e.offsetParent !== null || e.getClientRects().length).map((e) => e.innerText.trim()).filter(Boolean));
}

const ops = {
  async start({ base, locale = "en-US", shotDir, timeout = 8000 }) {
    shots = shotDir;
    browser = await chromium.launch({ headless: true, ...(process.env.BROWSER_EXECUTABLE ? { executablePath: process.env.BROWSER_EXECUTABLE } : {}),
      args: ["--disable-gpu", "--disable-software-rasterizer"] });
    context = await browser.newContext({ locale, acceptDownloads: true, viewport: { width: 1360, height: 900 } });
    page = await context.newPage();
    page.setDefaultTimeout(timeout);
    page.on("framenavigated", (frame) => {
      if (frame === page.mainFrame() && frame.url() !== lastUrl) {
        lastUrl = frame.url();
        counts.pages += 1;
      }
    });
    page.on("request", (request) => {
      if (new URL(request.url()).pathname.startsWith("/api/")) counts.api += 1;
    });
    page.on("response", async (response) => {
      const url = new URL(response.url());
      if (!url.pathname.startsWith("/api/")) return;
      let body = null;
      try {
        if ((response.headers()["content-type"] || "").includes("json")) body = await response.json();
      } catch {
        body = null;
      }
      const refused = body && typeof body === "object" && body.status === "refused";
      if (response.status() >= 400 || refused) {
        problems.push({ method: response.request().method(), path: url.pathname, status: response.status(), said: said(body), refused: Boolean(refused) });
      }
    });
    return { base };
  },
  async goto({ base, path: where }) {
    await page.goto(base + where);
    await page.waitForLoadState("networkidle").catch(() => {});
    return { url: page.url() };
  },
  async click(spec) {
    await locate(spec).click();
    counts.clicks += 1;
    await page.waitForLoadState("networkidle").catch(() => {});
    return {};
  },
  async fill(spec) {
    await locate(spec).fill(spec.value);
    counts.clicks += 1;
    return {};
  },
  async check(spec) {
    await locate(spec).check();
    counts.clicks += 1;
    return {};
  },
  async select(spec) {
    await locate(spec).selectOption(spec.option);
    counts.clicks += 1;
    return {};
  },
  async upload(spec) {
    await locate(spec).setInputFiles(spec.files);
    counts.clicks += 1;
    return {};
  },
  async wait(spec) {
    await locate(spec).waitFor({ state: "visible", timeout: spec.timeout });
    return {};
  },
  async idle() {
    await page.waitForLoadState("networkidle").catch(() => {});
    return {};
  },
  async shot({ name }) {
    const file = path.join(shots, `${name}.png`);
    await page.screenshot({ path: file, fullPage: true });
    return { file };
  },
  async alerts() {
    return { texts: [...new Set(await visibleTexts('[role="alert"], .error'))] };
  },
  async body() {
    return { text: await page.locator("body").innerText() };
  },
  async text(spec) {
    return { text: (await locate(spec).innerText()).trim() };
  },
  async count(spec) {
    return { count: await all(spec).count() };
  },
  async download(spec) {
    const [download] = await Promise.all([page.waitForEvent("download"), locate(spec).click()]);
    counts.clicks += 1;
    const file = path.join(shots, download.suggestedFilename());
    await download.saveAs(file);
    return { file, name: download.suggestedFilename() };
  },
  async problems() {
    const out = problems;
    problems = [];
    return { problems: out };
  },
  async stop() {
    if (browser) await browser.close();
    browser = null;
    return {};
  },
};

const lines = createInterface({ input: process.stdin });
for await (const line of lines) {
  if (!line.trim()) continue;
  const request = JSON.parse(line);
  let reply;
  try {
    reply = { id: request.id, ok: true, result: await ops[request.op](request) };
  } catch (error) {
    reply = { id: request.id, ok: false, error: String(error?.message ?? error).split("\n")[0] };
  }
  process.stdout.write(JSON.stringify({ ...reply, counts }) + "\n");
  if (request.op === "stop") break;
}
if (browser) await browser.close();
