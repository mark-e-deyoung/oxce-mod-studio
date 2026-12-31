// Bake-off boot probe: stage one arm's stock engine output behind
// boot-host.html, drive it in headless Chromium, and record how far the
// engine actually gets (factory load, instantiation, native main, first
// canvas content, engine log, exit/failure), plus Chromium heap figures.
//
// This is a probe, not a pass/fail gate: with only the engine's bundled
// data the engine is expected to stop at its data checks, and the exact
// stopping point is the evidence. A menu-reaching boot needs the Signal
// Frontier content build staged the way rdte/browser-runtime/stage-smoke.py
// does it (pipeline receipt + source archive); that wiring is round 2.
//
// Usage: node boot-test.mjs <stock-dist-dir> <evidence-dir>
// Requires: playwright (chromium) installed by the workflow job.
import { createServer } from 'node:http';
import { readFile, writeFile, mkdir, readdir, stat, copyFile, cp } from 'node:fs/promises';
import { join, extname, relative } from 'node:path';
import { chromium } from 'playwright';

const distDir = process.argv[2];
const evidenceDir = process.argv[3];
if (!distDir || !evidenceDir) throw Error('usage: boot-test.mjs <stock-dist-dir> <evidence-dir>');
await mkdir(evidenceDir, { recursive: true });

// Stage: serve root = <evidence>/serve with stock/ = the arm's dist and
// data files listed in boot-input.json (paths relative to /runtime/).
const serve = join(evidenceDir, 'serve');
await mkdir(join(serve, 'stock'), { recursive: true });
// Copy the WHOLE dist tree (engine binary, glue and data/) into the serve
// root — round-1 run 1 copied only the two engine files, so every data
// file in the manifest 404'd and the probe stopped at its size check.
await cp(distDir, join(serve, 'stock'), { recursive: true });
await copyFile(new URL('./boot-host.html', import.meta.url).pathname, join(serve, 'index.html'));
const entries = [];
async function walk(base, prefix) {
  for (const name of await readdir(base, { withFileTypes: true })) {
    const full = join(base, name.name);
    if (name.isDirectory()) await walk(full, prefix);
    else {
      const rel = relative(distDir, full).split('\\').join('/');
      entries.push({ path: prefix + rel.replace(/^data\//, ''), url: 'stock/' + rel, size: (await stat(full)).size });
    }
  }
}
await walk(join(distDir, 'data'), 'data/');
await writeFile(join(serve, 'boot-input.json'), JSON.stringify({ files: entries }));

const types = { '.html': 'text/html', '.mjs': 'text/javascript', '.js': 'text/javascript', '.json': 'application/json', '.wasm': 'application/wasm' };
const server = createServer(async (req, res) => {
  try {
    const name = decodeURIComponent(new URL(req.url, 'http://x').pathname).replace(/^\//, '') || 'index.html';
    const body = await readFile(join(serve, name));
    res.writeHead(200, { 'content-type': types[extname(name)] || 'application/octet-stream' });
    res.end(body);
  } catch { res.writeHead(404); res.end('not found'); }
});
await new Promise((r) => server.listen(0, '127.0.0.1', r));
const url = `http://127.0.0.1:${server.address().port}/`;

const result = { url, stagedFiles: entries.length, status: 'NOT_RUN', probe: null, errors: [] };
const browser = await chromium.launch({ args: ['--enable-precise-memory-info'] });
try {
  const page = await browser.newPage();
  page.on('pageerror', (e) => result.errors.push(String(e)));
  page.on('console', (m) => { if (m.type() === 'error') result.errors.push(m.text()); });
  const t0 = Date.now();
  await page.goto(url, { waitUntil: 'load', timeout: 60000 });
  // The engine main loop is asyncify-driven; give it time, then sample.
  await page.waitForTimeout(20000);
  result.probe = await page.evaluate(() => globalThis.__probe || null);
  result.wallClockMs = Date.now() - t0;
  result.memory = await page.evaluate(() => (performance.memory
    ? { usedJSHeapSize: performance.memory.usedJSHeapSize, totalJSHeapSize: performance.memory.totalJSHeapSize }
    : null));
  const pixels = await page.evaluate(() => {
    const c = document.querySelector('#canvas');
    const g = c.getContext('webgl2') || c.getContext('webgl');
    if (!g) return null;
    const px = new Uint8Array(4 * 64);
    g.readPixels(0, 0, 8, 8, g.RGBA, g.UNSIGNED_BYTE, px);
    // Count colour bytes only: the alpha channel reads back 255 on an
    // uncleared buffer and would fake a "rendered" signal (run 2 did
    // exactly that — the screenshot showed a black canvas).
    let colourBytes = 0;
    for (let i = 0; i < px.length; i += 4) {
      if (px[i] !== 0 || px[i + 1] !== 0 || px[i + 2] !== 0) colourBytes += 3;
    }
    return { colourBytes };
  });
  result.canvas = pixels;
  await page.screenshot({ path: join(evidenceDir, 'boot.png') });
  const mainEntered = result.probe && result.probe.stage === 'main-running-or-returned' && !result.probe.failure;
  result.status = !mainEntered
    ? 'ENGINE_STOPPED_OR_HOST_ERROR'
    : (pixels && pixels.colourBytes > 0 ? 'ENGINE_RENDERING' : 'MAIN_ENTERED_NO_FRAME');
} catch (e) {
  result.status = 'HARNESS_ERROR';
  result.errors.push(String(e));
} finally {
  await browser.close();
  server.close();
}
await writeFile(join(evidenceDir, 'boot-result.json'), JSON.stringify(result, null, 2) + '\n');
console.log(JSON.stringify(result, null, 2));
