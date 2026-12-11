const assert = require('node:assert/strict');
const fs = require('node:fs');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const base = process.env.TEST_BASE_URL;
(async () => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROME_PATH, headless: true });
  try {
    for (const viewport of [{ width: 1440, height: 900 }, { width: 390, height: 844 }, { width: 844, height: 390 }]) {
      const page = await browser.newPage({ viewport, serviceWorkers: 'block' });
      const errors = [];
      page.on('pageerror', (error) => errors.push(error.message));
      await page.route('**/api/world/tts', (route) => route.fulfill({ json: { turns: [] } }));
      await page.goto(`${base}/?session=world-${viewport.width}-${Date.now()}`, { waitUntil: 'networkidle' });
      await page.click('#enterBtn'); await page.evaluate(() => worldIntro.skip());
      assert.equal(await page.locator('.map-building3d').count(), 9);
      for (const id of ['worldLifeBtn', 'liuguangStationBtn', 'roomStationBtn', 'roomExploreBtn']) assert.equal(await page.locator(`#${id}`).count(), 0);
      await page.click('#stackchanCompanionBtn');
      assert(!(await page.locator('#worldLifeOverlay').isVisible()));
      await page.click('#memoryBookBtn');
      await page.waitForSelector('#worldLifeOverlay.active');
      assert.equal(await page.locator('#worldLifeTitle').innerText(), '人间书');
      await page.evaluate(() => worldLife.openMemory({
        human_book: { entries: [{ text: '这句话经过我确认，才留给故人。' }] },
        memory_events: [{ type: 'visitor_question', actor_id: 'visitor', gallery_id: 'ceramics', text: '这件器物如何做成？' }],
      }));
      assert.equal(await page.locator('.memory-entry').count(), 2);
      await page.waitForFunction(() => getComputedStyle(document.getElementById('worldLifeOverlay')).opacity === '1');
      assert.equal(await page.locator('[data-type="human_letter"] p').innerText(), '这句话经过我确认，才留给故人。');
      const recordBounds = await page.locator('#worldLifeMemoryView').boundingBox();
      assert(recordBounds.x >= 0 && recordBounds.x + recordBounds.width <= viewport.width);
      assert(recordBounds.y >= 80 && recordBounds.y + recordBounds.height <= viewport.height);
      fs.mkdirSync('output/shared-memory', { recursive: true });
      await page.screenshot({ path: `output/shared-memory/${viewport.width}.png` });
      await page.keyboard.press('Escape');
      await page.evaluate(() => openGallery('furniture'));
      assert.equal(await page.evaluate(() => storyStage.autoStage), true);
      await page.click('#roomBrowseBtn');
      assert(!(await page.locator('#roomGameHud').isVisible()));
      assert.equal(await page.locator('.room-hotspot').count(), 0);
      const first = page.locator('.room-exhibit').first();
      await first.click();
      assert(await page.locator('#roomObject').isVisible());
      await page.locator('.room-menu summary').click(); await page.click('#roomMemoryBookBtn');
      await page.keyboard.press('Escape');
      assert(await page.locator('#storyOverlay').isVisible(), 'closing records keeps current gallery');
      assert.deepEqual(errors, []);
      await page.close();
    }
    console.log('Nine map entries, shared memory access, no independent residence/exploration routes and preserved gallery browsing passed.');
  } finally { await browser.close(); }
})().catch((error) => { console.error(error); process.exitCode = 1; });
