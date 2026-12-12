const assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');

const base = process.env.TEST_BASE_URL || 'http://127.0.0.1:8024';
const deviceCount = Number(process.env.MULTI_DEVICE_COUNT || 20);

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.PLAYWRIGHT_CHROME_PATH,
    headless: true,
  });
  const pages = [];
  try {
    for (let index = 0; index < deviceCount; index += 1) {
      pages.push(await browser.newPage({
        viewport: { width: 390, height: 844 },
        serviceWorkers: 'block',
      }));
    }

    const started = Date.now();
    const results = await Promise.all(pages.map(async (page, index) => {
      const session = `roadshow-${index}-${Date.now()}`;
      const stateHeaders = [];
      const imageRequests = [];
      const pageErrors = [];
      page.on('pageerror', (error) => pageErrors.push(error.message));
      page.on('request', (request) => {
        if (request.url().includes('/api/world/state')) {
          stateHeaders.push(request.headers()['x-session-id'] || '');
        }
        if (/\.(?:webp|png|jpe?g)(?:\?|$)/i.test(request.url())) imageRequests.push(request.url());
      });
      await page.goto(`${base}/?session=${session}`, { waitUntil: 'domcontentloaded', timeout: 30000 });
      await page.waitForSelector('#enterBtn', { timeout: 15000 });
      await page.click('#enterBtn');
      await page.evaluate(() => window.worldIntro?.skip?.());
      await page.waitForSelector('.map-pin', { timeout: 15000 });
      await page.waitForTimeout(1100);
      const startupMs = Date.now() - started;
      const mapLayout = await page.evaluate(() => {
        const screen = document.querySelector('#mapScreen').getBoundingClientRect();
        const pins = [...document.querySelectorAll('.map-pin')].map((pin) => pin.getBoundingClientRect());
        return {
          width: screen.width,
          pinsInside: pins.every((rect) => rect.right > 0 && rect.left < innerWidth && rect.bottom > 0 && rect.top < innerHeight),
        };
      });
      assert(mapLayout.width >= 380, `mobile map width collapsed to ${mapLayout.width}px`);
      assert(mapLayout.pinsInside, `mobile map pins left the calibrated viewport on device ${index}`);
      const writes = await page.evaluate((sessionId) => Promise.all(Array.from({ length: 4 }, (_, turn) => fetch('/api/world/state', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: sessionId, gallery_id: 'ceramics', artifact_id: turn % 2 ? null : 'song_ceramic' }),
      }).then((response) => response.status))), session);
      assert.deepEqual(writes, [200, 200, 200, 200], `state traffic failed for ${session}`);
      await page.evaluate(async () => {
        openGallery('clocks');
        await document.querySelector('#roomBackdrop').decode();
      });
      const mapImage = await page.request.get(`${base}/assets/palace-map-generated.webp`);
      assert.ok(mapImage.ok(), `map image failed for ${session}`);
      assert.match(mapImage.headers()['cache-control'], /public.*max-age=604800/);
      assert.ok((await mapImage.body()).length > 0);
      assert(stateHeaders.length >= 4, `session ${index} did not emit state traffic`);
      assert(stateHeaders.every((value) => value === session),
        `session ${index} leaked another session id into rate-limit headers`);
      assert(imageRequests.some((url) => url.includes('palace-map-generated.webp')),
        `mobile device ${index} did not use the production map asset`);
      assert.deepEqual(pageErrors, []);
      return { session, startupMs, stateRequests: stateHeaders.length };
    }));

    const elapsed = Date.now() - started;
    const maxStartupMs = Math.max(...results.map((device) => device.startupMs));
    assert(maxStartupMs < 45000, `mobile map startup took ${maxStartupMs}ms`);
    console.log(JSON.stringify({ status: 'passed', deviceCount, maxStartupMs, elapsedMs: elapsed, results }));
  } finally {
    await Promise.all(pages.map((page) => page.close().catch(() => {})));
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
