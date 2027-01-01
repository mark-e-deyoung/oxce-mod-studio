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
// Round 3 additions:
//   * Battlescape scenario (R3-3), for the non-split host: when
//     stage-boot.sh placed battle-fixture.asav in the serve root, the
//     harness boots it in a FRESH browser context (the server points
//     smoke-input.json's nativeSave at the battle fixture for these
//     boots only, and the immutable HTTP cache would otherwise serve
//     the Geoscape scenario's cached smoke-input.json), measures
//     time-to-Battlescape, idles in the Battlescape for the scenario
//     window, then clicks END TURN and times the full turn cycle
//     (alien phase banners dismissed by clicking) back to a rendered
//     map. A loaded battle save restores its camera over unlit space,
//     so the map area starts black even though the Battlescape is
//     live; the harness presses Tab once (unit cycle centres the
//     camera) if the map area has not rendered shortly after the
//     control bar has, and records that it did.
//   * Lazy pass (R3-2), for the split host only: after the eager
//     sequence, a fresh context repeats the menu and Geoscape boots
//     with ?lazy=1 (secondary never pre-loaded), then triggers the
//     host's on-demand secondary load and records its phase timings
//     plus any placeholder calls that arrived while unloaded.
//
// Usage: node perf-test.mjs <serve-root> <arm> <out-dir>
//          [--host engine-smoke.html] [--scenario-seconds 20]
import { createServer } from 'node:http';
import { readFile, writeFile, mkdir } from 'node:fs/promises';
import { join, extname } from 'node:path';
import { inflateSync } from 'node:zlib';
import { createHash } from 'node:crypto';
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
  scenario: null, battle: null, lazy: null, errors: [],
};

// ---------------------------------------------------------------- server
const types = {
  '.html': 'text/html', '.mjs': 'text/javascript', '.js': 'text/javascript',
  '.json': 'application/json', '.wasm': 'application/wasm',
  '.png': 'image/png', '.jpg': 'image/jpeg', '.svg': 'image/svg+xml',
  '.css': 'text/css', '.yml': 'text/yaml', '.txt': 'text/plain',
};
// When set, smoke-input.json is served with its nativeSave entry
// replaced (the Battlescape boots); the host pages verify the fixture
// bytes against size + sha256 from that entry, so the replacement is
// self-consistent. Cleared again after the battle boots.
let nativeSaveOverride = null;
const server = createServer(async (req, res) => {
  try {
    const name = decodeURIComponent(new URL(req.url, 'http://x').pathname).replace(/^\//, '') || hostPage;
    let body = await readFile(join(serveRoot, name));
    if (name === 'smoke-input.json' && nativeSaveOverride) {
      const input = JSON.parse(body.toString('utf8'));
      input.nativeSave = nativeSaveOverride;
      body = Buffer.from(JSON.stringify(input));
    }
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

function canvasStats(png, yFrac = 1) {
  // Input is a screenshot of the #canvas element alone, so the whole
  // image is engine output (the surrounding page chrome is white and
  // would fake a "rendered" reading). yFrac < 1 restricts sampling to
  // the top fraction of the canvas: the Battlescape checks use 0.7 so
  // the control bar (bottom ~30%) cannot fake a rendered map.
  const { width, height, channels, pixels } = decodePng(png);
  const x0 = 4, y0 = 4, w = Math.max(0, width - 2 * x0), h = Math.max(0, height - 2 * y0);
  const yEnd = y0 + Math.floor(h * yFrac);
  let sampled = 0, nonBlack = 0;
  const buckets = new Set();
  let hash = 0;
  for (let y = y0; y < yEnd; y += 4) {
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
async function bootOnce(context, mode, label, timeoutMs = 240000, extraQuery = '') {
  const page = await context.newPage();
  const evidence = { label, mode, reached: false, ms: null, stagingMs: null,
                     failure: null, exit: null, stubCalls: 0, logTail: [] };
  page.on('pageerror', (e) => result.errors.push(`${label}: ${String(e)}`));
  try {
    const tNav = Date.now();
    await page.goto(`${base}${hostPage}?mode=${mode}&variant=stock${extraQuery}`,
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

// Sample an idle window on an already-booted page: canvas frame
// changes (screenshot hash, ~500 ms cadence), rAF statistics, and
// memory peaks (JS heap + Wasm linear memory via the host pages'
// captured instance; Module.HEAPU8 is not exported by this recipe).
async function sampleIdle(page, seconds) {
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
  while (Date.now() - t0 < seconds * 1000) {
    const shot = await page.locator('#canvas').screenshot();
    const stats = canvasStats(shot);
    if (prevHash !== null && stats.hash !== prevHash) framesChanged++;
    prevHash = stats.hash;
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
  return {
    windowSeconds: seconds,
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
}

// Battlescape boot (R3-3): like bootOnce(mode=load) but "reached" is
// judged on the map area (top 70% of the canvas) rather than the whole
// canvas, because the Battlescape control bar renders before and
// independently of the map. A loaded battle save restores its camera
// over unlit space, so if the full canvas renders but the map area is
// still black 8 s later, the harness clicks the canvas centre and
// presses Tab (unit cycle): locally, that exact sequence centres the
// camera on a soldier and the map renders, while either input alone
// does not (verified across isolated probes). The interaction is
// recorded in the evidence.
async function battleBoot(context, timeoutMs = 300000) {
  const page = await context.newPage();
  const evidence = { reached: false, ms: null, stagingMs: null,
                     failure: null, exit: null, centerKeyUsed: false,
                     logTail: [] };
  page.on('pageerror', (e) => result.errors.push(`battle-boot: ${String(e)}`));
  try {
    const tNav = Date.now();
    await page.goto(`${base}${hostPage}?mode=load&variant=stock`,
                    { waitUntil: 'load', timeout: 60000 });
    await page.waitForFunction(
      () => { const b = document.querySelector('#start'); return b && !b.disabled; },
      null, { timeout: 180000 });
    evidence.stagingMs = Date.now() - tNav;
    const tClick = Date.now();
    await page.click('#start');
    let sustained = 0, barSince = null;
    while (Date.now() - tClick < timeoutMs) {
      const state = await page.evaluate(() => ({
        failure: globalThis.__failure ?? null,
        exit: globalThis.__exit ?? null,
        log: (globalThis.__output || []).slice(-40),
      }));
      evidence.failure = state.failure;
      evidence.exit = state.exit;
      evidence.logTail = state.log;
      if (state.failure || state.exit !== null) break;
      const shot = await page.locator('#canvas').screenshot();
      const full = canvasStats(shot);
      const top = canvasStats(shot, 0.7);
      if (isRendered(full) && barSince === null) barSince = Date.now();
      if (isRendered(top)) {
        sustained++;
        if (sustained >= 3) {
          evidence.reached = true;
          evidence.ms = Date.now() - tClick;
          await writeFile(join(outDir, 'battle-boot.png'), shot);
          break;
        }
      } else sustained = 0;
      if (!evidence.centerKeyUsed && barSince !== null
          && Date.now() - barSince > 8000) {
        evidence.centerKeyUsed = true;
        const box = await page.locator('#canvas').boundingBox();
        if (box) await page.mouse.click(box.x + 320, box.y + 150);
        await page.waitForTimeout(300);
        await page.keyboard.press('Tab');
      }
      await page.waitForTimeout(500);
    }
    if (!evidence.reached && !evidence.failure && evidence.exit === null) {
      evidence.failure = `timeout after ${timeoutMs} ms without a rendered Battlescape map`;
      await page.screenshot({ path: join(outDir, 'battle-boot-timeout.png') }).catch(() => {});
    }
  } catch (e) {
    evidence.failure = evidence.failure || String(e);
  }
  evidence.page = page;
  return evidence;
}

// One scripted end-turn cycle on a booted Battlescape page: click END
// TURN (canvas 518,290 in the 640x400 engine space), then watch the
// map area. Faction banners are near-uniform full-screen surfaces;
// when one persists, click it away. The cycle completes when the map
// area renders again, sustained, after at least one banner dismissal
// (or after the screen provably left and returned to the map without
// a banner). This measures the alien phase's processing on this
// fixture; it is a proxy, and the outcome vocabulary says exactly
// which path was observed.
async function endTurnCycle(page, capMs = 120000) {
  const box = await page.locator('#canvas').boundingBox();
  const t0 = Date.now();
  await page.mouse.click(box.x + 518, box.y + 290);
  let bannersDismissed = 0, bannerSustained = 0, mapSustained = 0;
  let leftMap = false, outcome = 'timeout';
  while (Date.now() - t0 < capMs) {
    await page.waitForTimeout(1000);
    const state = await page.evaluate(() => ({
      failure: globalThis.__failure ?? null,
      exit: globalThis.__exit ?? null,
    }));
    if (state.failure || state.exit !== null) { outcome = 'engine-failure'; break; }
    const shot = await page.locator('#canvas').screenshot();
    const top = canvasStats(shot, 0.7);
    // Measured on this fixture: the faction banner reads frac 0.94 /
    // 6 buckets in the top region; the rendered map reads 21-51
    // buckets. The <=8 threshold sits between the two populations.
    const bannerLike = top.nonBlackFraction >= 0.5 && top.distinctBuckets <= 8;
    if (bannerLike) {
      leftMap = true;
      bannerSustained++;
      mapSustained = 0;
      if (bannerSustained >= 2) {
        await page.mouse.click(box.x + 320, box.y + 200);
        bannersDismissed++;
        bannerSustained = 0;
        await writeFile(join(outDir, `battle-banner-${bannersDismissed}.png`), shot).catch(() => {});
      }
    } else if (isRendered(top)) {
      bannerSustained = 0;
      if (leftMap || bannersDismissed > 0) {
        mapSustained++;
        if (mapSustained >= 3) { outcome = 'completed'; break; }
      }
    } else {
      // Neither banner nor map: a transition screen (e.g. hidden
      // movement). It still proves the turn left the player's map.
      leftMap = true;
      mapSustained = 0;
    }
  }
  if (outcome === 'timeout' && !leftMap) outcome = 'no-visible-transition';
  return { clickedEndTurn: true, bannersDismissed, cycleMs: Date.now() - t0, outcome };
}

async function instrumentContext(context) {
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
  return context;
}

const browser = await chromium.launch({
  args: ['--enable-precise-memory-info', '--enable-features=WebAssemblyJSPI'],
});
result.chromiumVersion = browser.version();
try {
  const context = await instrumentContext(
    await browser.newContext({ viewport: { width: 800, height: 600 } }));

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
    const idle = await sampleIdle(page, scenarioSeconds);
    result.scenario = {
      description: ('mode=load boots the pinned native strategic save '
        + 'fixture (a Geoscape save) via -load; the window is unpaused '
        + 'Geoscape idle. Frame proxy = canvas frame changes detected '
        + 'from screenshots every ~500 ms plus requestAnimationFrame '
        + 'delta statistics over the same window.'),
      timeToGeoscapeMs: scen.ms,
      stagingMs: scen.stagingMs,
      ...idle,
    };
    await page.screenshot({ path: join(outDir, 'scenario-end.png') }).catch(() => {});
    await page.close().catch(() => {});
  } else {
    result.scenario = { status: 'NOT_RUN', reason: 'Geoscape boot did not reach a rendered screen',
                        bootFailure: scen.failure, bootExit: scen.exit,
                        logTail: scen.logTail };
    await scen.page.close().catch(() => {});
  }

  // Battlescape scenario (round 3, R3-3): non-split hosts only (the
  // re-measure set is A0/A9/A4; the split arm's budget goes to the
  // lazy pass below). Runs when stage-boot.sh staged the fixture.
  if (hostPage !== 'split-host.html') {
    let fixtureBytes = null;
    try { fixtureBytes = await readFile(join(serveRoot, 'battle-fixture.asav')); }
    catch { fixtureBytes = null; }
    if (!fixtureBytes) {
      result.battle = { status: 'NOT_RUN', reason: 'no battle-fixture.asav in the serve root' };
    } else {
      nativeSaveOverride = {
        url: 'battle-fixture.asav', size: fixtureBytes.length,
        sha256: createHash('sha256').update(fixtureBytes).digest('hex'),
      };
      // A FRESH context is load-bearing here: the server sends
      // immutable cache headers, so in the Geoscape scenario's
      // context the battle page would be served the cached
      // smoke-input.json (pointing at the Geoscape fixture) and would
      // boot the Geoscape instead of the battle — exactly what the
      // first local round-3 harness run did, end-turn clicks and all.
      const battleContext = await instrumentContext(
        await browser.newContext({ viewport: { width: 800, height: 600 } }));
      const bb = await battleBoot(battleContext);
      if (bb.reached) {
        const idle = await sampleIdle(bb.page, scenarioSeconds);
        const turn = await endTurnCycle(bb.page);
        result.battle = {
          description: ('mode=load boots the round-3 Battlescape save '
            + 'fixture (bakeoff/fixtures/native-battle-save.asav, a '
            + 'live turn-1 Signal Frontier battle) via -load; the '
            + 'window is Battlescape idle, then one scripted end-turn '
            + 'cycle is timed. timeToBattlescapeMs is Start click -> '
            + 'rendered map area (top 70% of canvas), with the '
            + 'click+Tab centring interaction recorded when needed.'),
          fixture: 'battle-fixture.asav',
          fixtureBytes: fixtureBytes.length,
          timeToBattlescapeMs: bb.ms,
          stagingMs: bb.stagingMs,
          centerKeyUsed: bb.centerKeyUsed,
          idle,
          endTurn: turn,
        };
        await bb.page.screenshot({ path: join(outDir, 'battle-end.png') }).catch(() => {});
      } else {
        result.battle = { status: 'NOT_RUN', reason: 'Battlescape boot did not reach a rendered map',
                          bootFailure: bb.failure, bootExit: bb.exit,
                          logTail: bb.logTail };
      }
      await bb.page.close().catch(() => {});
      await battleContext.close().catch(() => {});
      nativeSaveOverride = null;
    }
  }

  // Lazy pass (round 3, R3-2): split host only. Fresh context (cold
  // caches), secondary never pre-loaded: menu boot, Geoscape scenario
  // boot + idle, then the explicit on-demand secondary load.
  if (hostPage === 'split-host.html') {
    const lazyContext = await instrumentContext(
      await browser.newContext({ viewport: { width: 800, height: 600 } }));
    const lazyMenu = await bootOnce(lazyContext, 'game', 'lazy-menu-cold', 240000, '&lazy=1');
    const lazyScen = await bootOnce(lazyContext, 'load', 'lazy-scenario-boot', 240000, '&lazy=1');
    const lazy = {
      menuColdMs: lazyMenu.ms, menuReached: lazyMenu.reached,
      menuFailure: lazyMenu.failure,
      timeToGeoscapeMs: lazyScen.ms, scenarioReached: lazyScen.reached,
      scenarioFailure: lazyScen.failure,
      idle: null, onDemandLoad: null, splitLazy: null,
    };
    if (lazyScen.reached) {
      lazy.idle = await sampleIdle(lazyScen.page, scenarioSeconds);
      lazy.onDemandLoad = await lazyScen.page.evaluate(async () => {
        try {
          const rec = await globalThis.__splitLoadSecondary('harness-on-demand');
          return { ok: true, ...rec };
        } catch (e) { return { ok: false, error: String(e) }; }
      }).catch((e) => ({ ok: false, error: String(e) }));
    }
    // The lazy record is evidence even — especially — when a boot
    // failed: a placeholder call while unloaded aborts the engine, and
    // __splitLazy on the failed page names the placeholder and its
    // timing. (Round-3 run 1 lost this record by reading it only on
    // the success path.) Read from the scenario page first, then the
    // menu page; an aborted page still answers evaluate.
    for (const p of [lazyScen.page, lazyMenu.page]) {
      if (lazy.splitLazy) break;
      lazy.splitLazy = await p.evaluate(
        () => globalThis.__splitLazy).catch(() => null);
    }
    result.lazy = lazy;
    await lazyMenu.page.close().catch(() => {});
    await lazyScen.page.close().catch(() => {});
    await lazyContext.close().catch(() => {});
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
  battle: result.battle && {
    timeToBattlescapeMs: result.battle.timeToBattlescapeMs,
    idleFramesChanged: result.battle.idle?.framesChanged,
    peakTotalBytes: result.battle.idle?.peakTotalBytes,
    endTurn: result.battle.endTurn,
    status: result.battle.status,
    reason: result.battle.reason,
  },
  lazy: result.lazy && {
    menuColdMs: result.lazy.menuColdMs,
    timeToGeoscapeMs: result.lazy.timeToGeoscapeMs,
    stubCallsWhileUnloaded: result.lazy.splitLazy?.stubCallsWhileUnloaded?.length,
    onDemandLoad: result.lazy.onDemandLoad,
  },
}, null, 2));
