/* Exercise an actual controlling worker, not the cache-blocked visual test path. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const base = process.env.TEST_BASE_URL || 'http://127.0.0.1:8020';
(async () => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROME_PATH, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 2544, height: 1336 }, serviceWorkers: 'allow' });
    await page.route('**/cache-seed', (route) => route.fulfill({ contentType: 'text/html', body: '<!doctype html><title>Cache migration fixture</title>' }));
    await page.route('**/api/world/tts', (route) => route.fulfill({ json: { turns: [] } }));
    await page.goto(`${base}/cache-seed`);
    const saved = await page.evaluate(async () => {
      const session = `cache-migration-${Date.now()}`;
      localStorage.setItem('palaceAgentSessionId', session);
      const visitKey = `palaceAgentVisitTrail:${session}`;
      const visits = JSON.stringify({ trail: [{ gallery_id: 'ceramics', at: Date.now() }] });
      localStorage.setItem(visitKey, visits);
      await navigator.serviceWorker.register('/sw.js');
      await navigator.serviceWorker.ready;
      const html = new DOMParser().parseFromString(await (await fetch('/index.html')).text(), 'text/html');
      const styleUrl = new URL(html.querySelector('link[href*="story-stage.css"]').getAttribute('href'), location.href).href;
      const css = await (await fetch(styleUrl)).text();
      const cacheName = (await caches.keys()).find((key) => key.startsWith('palace-'));
      const cache = await caches.open(cacheName);
      await cache.put(styleUrl, new Response(css + '\n#storyOverlay .story-scene { background-image: url("/assets/scenes/palace-colonnade-v1.webp") !important; }', {
        headers: { 'Content-Type': 'text/css' },
      }));
      const unrelated = await caches.open('unrelated-preview-fixture');
      await unrelated.put('/unrelated-fixture', new Response('keep'));
      return { visitKey, visits, session, cacheName };
    });
    await page.waitForFunction(() => Boolean(navigator.serviceWorker.controller));
    assert(await page.evaluate(() => navigator.serviceWorker.controller.scriptURL.endsWith('/sw.js')));
    // Cache migration reloads once; wait for its second main-frame navigation.
    let rootNavigations = 0;
    const migrated = page.waitForEvent('framenavigated', {
      predicate: (frame) => frame === page.mainFrame() && frame.url() === `${base}/`
        && ++rootNavigations === 2,
    });
    await page.goto(`${base}/`, { waitUntil: 'domcontentloaded' });
    await migrated;
    await page.waitForLoadState('networkidle');
    await page.waitForFunction(async () => !navigator.serviceWorker.controller
      && (await navigator.serviceWorker.getRegistrations()).length === 0
      && !(await caches.keys()).some((key) => key.startsWith('palace-')));
    assert.equal(await page.evaluate(() => localStorage.getItem('palaceAgentSessionId')), saved.session);
    assert.equal(await page.evaluate((key) => localStorage.getItem(key), saved.visitKey), saved.visits);
    assert(await page.evaluate(async () => (await caches.keys()).includes('unrelated-preview-fixture')));
    await page.click('#enterBtn'); await page.waitForSelector('.map-pin');
    const ids = await page.evaluate(() => galleries.map((gallery) => gallery.id));
    const out = path.resolve('output/local-preview'); fs.mkdirSync(out, { recursive: true });
    for (const id of ids) {
      await page.evaluate((gallery) => { storyStage.voice = false; openGallery(gallery); }, id);
      await page.locator('#roomBackdrop').evaluate((image) => image.decode());
      assert.equal(await page.locator('#storyScene').evaluate((scene) => getComputedStyle(scene).backgroundImage), 'none');
      assert.equal(await page.locator('#roomBackdrop').evaluate((image) => getComputedStyle(image).objectFit), 'contain');
      await page.waitForTimeout(700);
      await page.screenshot({ path: path.join(out, `${id}-recovered.png`) });
      await page.click('#storyCloseBtn');
    }
    console.log(JSON.stringify({ status: 'passed', actualServiceWorkerMigration: true, oldCssRemoved: true,
      localSessionAndVisitsPreserved: true, unrelatedCachePreserved: true, galleriesWithSolidMatte: ids.length }));
  } finally { await browser.close(); }
})().catch((error) => { console.error(error); process.exitCode = 1; });
