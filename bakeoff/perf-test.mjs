// Bake-off round-2 boot/perf harness (R2-1).
//
// Stages have already been prepared by bakeoff/stage-boot.sh: the serve
// root holds the production qualification page (engine-smoke.html, or
// bakeoff/split-host.html for the split arm), the arm's stock/ engine
// directory, smoke-input.json and native-fixture.asav.
//
// What it measures, per arm:
//   * menu boot, cold: a fresh browser context boots mode=game with the
//     Signal Frontier content staged; time-to-menu = click on Start ->
//     main menu detected on the canvas (see detection note below).
//   * menu boot, warm: the same boot again in the SAME context, so the
//     HTTP cache and JS code cache are warm (the server sends immutable
//     cache headers; cold is simply the first load in a fresh context).
//   * scenario: mode=load boots straight into the pinned native
//     strategic (Geoscape) save fixture; once the Geoscape is rendered,
//     a fixed window of unpaused Geoscape idle is sampled for frame
//     behaviour (canvas frame changes + requestAnimationFrame deltas)
//     and memory (JS heap + Wasm linear memory), giving the frame-
//     performance proxy and the in-play peak memory.
//
// Menu/Geoscape detection: the canvas is sampled from real screenshots
// (readPixels is unreliable on a non-preserved WebGL drawing buffer).
// "Rendered" = at least 15% of sampled pixels non-black AND at least 6
// distinct coarse colour buckets, sustained over 3 consecutive polls.
// Loading screens in this engine are near-black with a thin bar, so the
// fraction test separates them from the full-screen menu/Geoscape.
// Screenshots are saved with the evidence so the call can be audited.
//
// This is a measurement probe, not a gate: it always writes its JSON
// (status PERF_MEASURED / BOOT_FAILED / HARNESS_ERROR) and exits 0.
//
// Usage: node perf-test.mjs <serve-root> <arm> <out-dir>
//          [--host engine-smoke.html] [--scenario-seconds 20]
import { createServer } from 'node:http';
import { readFile, writeFile, mkdir } from 'node:fs/promises';
import { join, extname } from 'node:path';
import { inflateSync } from 'node:zlib';
import { chromium } from 'playwright';

const args = process.argv.slice(2);
const positional = args.filter((a) => !a.startsWith('--'));
const opt = {};
for (let i = 0; i < args.length; i++) {
  if (args[i].startsWith('--')) opt[args[i].slice(2)] = args[i + 1];
}
const [serveRoot, arm, outDir] = positional;
const hostPage = opt.host || 'engine-smoke.html';
const scenarioSeconds = Number(opt['scenario-seconds'] || 20);
if (!serveRoot || !arm || !outDir) {
  throw Error('usage: perf-test.mjs <serve-root> <arm> <out-dir> [--host PAGE] [--scenario-seconds N]');
}
await mkdir(outDir, { recursive: true });

const result = {
  arm, hostPage, status: 'HARNESS_ERROR', chromiumVersion: null,
  menu: { coldMs: null, warmMs: null, reachedCold: false, reachedWarm: false },
  scenario: null, errors: [],
};

// ---------------------------------------------------------------- server
const types = {
  '.html': 'text/html', '.mjs': 'text/javascript', '.js': 'text/javascript',
  '.json': 'application/json', '.wasm': 'application/wasm',
  '.png': 'image/png', '.jpg': 'image/jpeg', '.svg': 'image/svg+xml',
  '.css': 'text/css', '.yml': 'text/yaml', '.txt': 'text/plain',
};
const server = createServer(async (req, res) => {
  try {
    const name = decodeURIComponent(new URL(req.url, 'http://x').pathname).replace(/^\//, '') || hostPage;
    const body = await readFile(join(serveRoot, name));
    res.writeHead(200, {
      'content-type': types[extname(name)] || 'application/octet-stream',
      'cache-control': 'public, max-age=31536000, immutable',
    });
    res.end(body);
  } catch { res.writeHead(404); res.end('not found'); }
});
await new Promise((r) => server.listen(0, '127.0.0.1', r));
const base = `http://127.0.0.1:${server.address().port}/`;

// ------------------------------------------------------- PNG screenshot
// Minimal PNG decoder (8-bit RGB/RGBA, no interlace) over node:zlib,
// used to analyse canvas screenshots.
function decodePng(buf) {
  if (buf.readUInt32BE(0) !== 0x89504e47) throw Error('not a PNG');
  let pos = 8, width = 0, height = 0, bitDepth = 0, colourType = 0;
  const idat = [];
  while (pos < buf.length) {
    const len = buf.readUInt32BE(pos);
    const type = buf.toString('ascii', pos + 4, pos + 8);
    const data = buf.subarray(pos + 8, pos + 8 + len);
    if (type === 'IHDR') {
      width = data.readUInt32BE(0); height = data.readUInt32BE(4);
      bitDepth = data[8]; colourType = data[9];
      if (data[12] !== 0) throw Error('interlaced PNG unsupported');
    } else if (type === 'IDAT') idat.push(data);
    else if (type === 'IEND') break;
    pos += 12 + len;
  }
  if (bitDepth !== 8 || ![2, 6].includes(colourType)) {
    throw Error(`PNG format unsupported: depth ${bitDepth} type ${colourType}`);
  }
  const channels = colourType === 6 ? 4 : 3;
  const stride = width * channels;
  const raw = inflateSync(Buffer.concat(idat));
  const out = new Uint8Array(height * stride);
  let p = 0;
  for (let y = 0; y < height; y++) {
    const filter = raw[p++];
    const row = raw.subarray(p, p + stride); p += stride;
    const prev = y > 0 ? out.subarray((y - 1) * stride, y * stride) : null;
    const cur = out.subarray(y * stride, (y + 1) * stride);
    for (let x = 0; x < stride; x++) {
      const a = x >= channels ? cur[x - channels] : 0;
      const b = prev ? prev[x] : 0;
      const c = x >= channels && prev ? prev[x - channels] : 0;
      let v = row[x];
      if (filter === 1) v = (v + a) & 0xff;
      else if (filter === 2) v = (v + b) & 0xff;
      else if (filter === 3) v = (v + ((a + b) >> 1)) & 0xff;
      else if (filter === 4) {
        const pa = Math.abs(b - c), pb = Math.abs(a - c), pc = Math.abs(a + b - 2 * c);
        v = (v + (pa <= pb && pa <= pc ? a : pb <= pc ? b : c)) & 0xff;
      }
      cur[x] = v;
    }
  }
  return { width, height, channels, pixels: out };
}

function canvasStats(png) {
  // Input is a screenshot of the #canvas element alone, so the whole
  // image is engine output (the surrounding page chrome is white and
  // would fake a "rendered" reading).
  const { width, height, channels, pixels } = decodePng(png);
  const x0 = 4, y0 = 4, w = Math.max(0, width - 2 * x0), h = Math.max(0, height - 2 * y0);
  let sampled = 0, nonBlack = 0;
  const buckets = new Set();
  let hash = 0;
  for (let y = y0; y < y0 + h; y += 4) {
    for (let x = x0; x < x0 + w; x += 4) {
      const i = (y * width + x) * channels;
      const r = pixels[i], g = pixels[i + 1], b = pixels[i + 2];
      sampled++;
      if (r > 16 || g > 16 || b > 16) nonBlack++;
      buckets.add((r >> 5) << 6 | (g >> 5) << 3 | (b >> 5));
      hash = (hash * 31 + r * 3 + g * 5 + b * 7) >>> 0;
    }
  }
  return {
    nonBlackFraction: sampled ? nonBlack / sampled : 0,
    distinctBuckets: buckets.size,
    hash,
  };
}

function isRendered(stats) {
  return stats.nonBlackFraction >= 0.15 && stats.distinctBuckets >= 6;
}

// ------------------------------------------------------------------ boot
async function bootOnce(context, mode, label, timeoutMs = 240000) {
  const page = await context.newPage();
  const evidence = { label, mode, reached: false, ms: null, stagingMs: null,
                     failure: null, exit: null, stubCalls: 0, logTail: [] };
  page.on('pageerror', (e) => result.errors.push(`${label}: ${String(e)}`));
  try {
    const tNav = Date.now();
    await page.goto(`${base}${hostPage}?mode=${mode}&variant=stock`,
                    { waitUntil: 'load', timeout: 60000 });
    await page.waitForFunction(
      () => { const b = document.querySelector('#start'); return b && !b.disabled; },
      null, { timeout: 180000 });
    evidence.stagingMs = Date.now() - tNav;
    const tClick = Date.now();
    await page.click('#start');
    let sustained = 0;
    while (Date.now() - tClick < timeoutMs) {
      const state = await page.evaluate(() => ({
        failure: globalThis.__failure ?? null,
        exit: globalThis.__exit ?? null,
        stubCalls: (globalThis.__splitStubCalls || []).length,
        log: (globalThis.__output || []).slice(-40),
      }));
      evidence.failure = state.failure;
      evidence.exit = state.exit;
      evidence.stubCalls = state.stubCalls;
      evidence.logTail = state.log;
      if (state.failure || state.exit !== null) break;
      const shot = await page.locator('#canvas').screenshot();
      const stats = canvasStats(shot);
      if (isRendered(stats)) {
        sustained++;
        if (sustained >= 3) {
          evidence.reached = true;
          evidence.ms = Date.now() - tClick;
          await writeFile(join(outDir, `${label}.png`), shot);
          break;
        }
      } else sustained = 0;
      await page.waitForTimeout(500);
    }
    if (!evidence.reached && !evidence.failure && evidence.exit === null) {
      evidence.failure = `timeout after ${timeoutMs} ms without a rendered screen`;
      await page.screenshot({ path: join(outDir, `${label}-timeout.png`) }).catch(() => {});
    }
  } catch (e) {
    evidence.failure = evidence.failure || String(e);
    // Diagnosability: a boot that never enables #start otherwise
    // reports only the Playwright timeout, and the page's own failure
    // record is lost (round-2 run 2 cost a full run to this blind
    // spot). Capture whatever the page recorded before giving up.
    evidence.pageDiag = await page.evaluate(() => ({
      failure: globalThis.__failure ?? null,
      exit: globalThis.__exit ?? null,
      outputTail: (globalThis.__output || []).slice(-25),
      startDisabled: document.querySelector('#start')?.disabled ?? null,
    })).catch((err) => ({ evaluateError: String(err) }));
    if (evidence.pageDiag.failure) {
      evidence.failure = `${evidence.failure} | page failure: ${evidence.pageDiag.failure}`;
    }
  }
  evidence.page = page;
  return evidence;
}

const browser = await chromium.launch({
  args: ['--enable-precise-memory-info', '--enable-features=WebAssemblyJSPI'],
});
result.chromiumVersion = browser.version();
try {
  const context = await browser.newContext({ viewport: { width: 800, height: 600 } });
  await context.addInitScript(() => {
    const raf = { count: 0, deltas: [], last: 0 };
    globalThis.__raf = raf;
    const orig = window.requestAnimationFrame.bind(window);
    window.requestAnimationFrame = (cb) => orig((t) => {
      if (raf.last) {
        const d = t - raf.last;
        if (raf.deltas.length < 30000) raf.deltas.push(d);
      }
      raf.last = t; raf.count++;
      cb(t);
    });
  });

  // Menu, cold then warm (same context: warm reuses HTTP + code caches).
  const cold = await bootOnce(context, 'game', 'menu-cold');
  result.menu.coldMs = cold.ms;
  result.menu.reachedCold = cold.reached;
  result.menu.cold = cold;
  const warm = await bootOnce(context, 'game', 'menu-warm');
  result.menu.warmMs = warm.ms;
  result.menu.reachedWarm = warm.reached;
  result.menu.warm = warm;
  await cold.page.close().catch(() => {});
  await warm.page.close().catch(() => {});

  // Scenario: boot into the Geoscape save, then idle-sample the window.
  const scen = await bootOnce(context, 'load', 'scenario-boot');
  if (scen.reached) {
    const page = scen.page;
    // Frame statistics cover the idle window only, not the boot.
    await page.evaluate(() => {
      if (globalThis.__raf) {
        globalThis.__raf.deltas.length = 0;
        globalThis.__raf.count = 0;
        globalThis.__raf.last = 0;
      }
    });
    const samples = [];
    const t0 = Date.now();
    let prevHash = null, framesChanged = 0;
    while (Date.now() - t0 < scenarioSeconds * 1000) {
      const shot = await page.locator('#canvas').screenshot();
      const stats = canvasStats(shot);
      if (prevHash !== null && stats.hash !== prevHash) framesChanged++;
      prevHash = stats.hash;
      // Wasm memory comes from the instance the harness host pages
      // capture (window.__wasmMemoryBytes). Module.HEAPU8 is not
      // exported by this recipe and reading it aborts the page; that
      // was the round-2 run 1 scenario defect, fixed here. A failed
      // evaluate is recorded as a sample failure, not a harness crash.
      const mem = await page.evaluate(() => ({
        jsHeap: performance.memory ? performance.memory.usedJSHeapSize : null,
        wasmBytes: typeof globalThis.__wasmMemoryBytes === 'function'
          ? globalThis.__wasmMemoryBytes() : null,
        failure: globalThis.__failure ?? null,
        exit: globalThis.__exit ?? null,
        stubCalls: (globalThis.__splitStubCalls || []).length,
      })).catch((e) => ({ jsHeap: null, wasmBytes: null,
        failure: `memory evaluate failed: ${String(e)}`, exit: null,
        stubCalls: 0 }));
      samples.push({ tMs: Date.now() - t0, ...mem });
      if (mem.failure || mem.exit !== null) break;
      await page.waitForTimeout(500);
    }
    const raf = await page.evaluate(() => globalThis.__raf || { count: 0, deltas: [] });
    const deltas = raf.deltas.slice().sort((a, b) => a - b);
    const peak = (key) => samples.reduce((m, s) => Math.max(m, s[key] ?? 0), 0);
    result.scenario = {
      description: ('mode=load boots the pinned native strategic save '
        + 'fixture (a Geoscape save) via -load; the window is unpaused '
        + 'Geoscape idle. Frame proxy = canvas frame changes detected '
        + 'from screenshots every ~500 ms plus requestAnimationFrame '
        + 'delta statistics over the same window.'),
      windowSeconds: scenarioSeconds,
      timeToGeoscapeMs: scen.ms,
      stagingMs: scen.stagingMs,
      framesChanged,
      rafCount: raf.count,
      rafMeanMs: deltas.length ? deltas.reduce((a, b) => a + b, 0) / deltas.length : null,
      rafP95Ms: deltas.length ? deltas[Math.floor(deltas.length * 0.95)] : null,
      peakJSHeapBytes: peak('jsHeap') || null,
      peakWasmMemoryBytes: peak('wasmBytes') || null,
      peakTotalBytes: (peak('jsHeap') && peak('wasmBytes'))
        ? peak('jsHeap') + peak('wasmBytes') : null,
      failure: samples.length ? samples[samples.length - 1].failure : null,
      exit: samples.length ? samples[samples.length - 1].exit : null,
      stubCalls: samples.length ? samples[samples.length - 1].stubCalls : 0,
      samples: samples.length,
    };
    await page.screenshot({ path: join(outDir, 'scenario-end.png') }).catch(() => {});
    await page.close().catch(() => {});
  } else {
    result.scenario = { status: 'NOT_RUN', reason: 'Geoscape boot did not reach a rendered screen',
                        bootFailure: scen.failure, bootExit: scen.exit,
                        logTail: scen.logTail };
    await scen.page.close().catch(() => {});
  }
  result.menu.bootToMenu = result.menu.reachedCold ? 'PASS' : 'FAIL';
  result.status = result.menu.reachedCold ? 'PERF_MEASURED' : 'BOOT_FAILED';
  await context.close().catch(() => {});
} catch (e) {
  result.status = 'HARNESS_ERROR';
  result.errors.push(String(e));
} finally {
  await browser.close().catch(() => {});
  server.close();
}
// Pages are not JSON-serialisable; strip them before writing.
for (const key of ['cold', 'warm']) {
  if (result.menu[key]) delete result.menu[key].page;
}
await writeFile(join(outDir, `perf-${arm}.json`), JSON.stringify(result, null, 2) + '\n');
console.log(JSON.stringify({
  arm, status: result.status, chromiumVersion: result.chromiumVersion,
  menu: { coldMs: result.menu.coldMs, warmMs: result.menu.warmMs },
  scenario: result.scenario && {
    timeToGeoscapeMs: result.scenario.timeToGeoscapeMs,
    framesChanged: result.scenario.framesChanged,
    rafMeanMs: result.scenario.rafMeanMs,
    peakTotalBytes: result.scenario.peakTotalBytes,
    status: result.scenario.status,
  },
}, null, 2));
