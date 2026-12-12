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
      const liveGallery = await page.evaluate(() => Object.values(livingWorld.locations)
        .find((location) => location.type === 'gallery' && location.actors.length));
      assert(liveGallery);
      await page.locator('.map-pin').filter({ hasText: liveGallery.name }).focus();
      await page.waitForSelector('#mapPlaceStatus:not([hidden])');
      assert(parseFloat(await page.locator('#mapPlaceCharacters .map-status-character span').first().evaluate((el) => getComputedStyle(el).fontSize)) >= 13);
      assert.equal(await page.locator('#liuguangStationBtn,#roomExploreBtn').count(), 0);
      assert.equal(await page.locator('#roomStationBtn').innerText(), '故人动态');
      await page.click('#worldLifeBtn');
      await page.waitForSelector('#worldLifeOverlay.active');
      await page.waitForFunction(() => !document.querySelector('#worldLifeClock').textContent.includes('读取'));
      assert.equal(await page.locator('#worldLifeHistoryBtn').count(), 1);
      assert.equal(await page.locator('#residenceGrid article').count(), 12);
      await page.click('[data-actor="qianlong"] button');
      await page.waitForSelector('#worldLifeStoryView:not([hidden])');
      assert.match(await page.locator('#worldLifeStorySpeaker').innerText(), /乾隆/);
      assert(await page.locator('#worldLifeTalkInput').isVisible());
      assert(await page.locator('#worldLifeRelayBtn').isVisible());
      assert((await page.locator('.world-life-observer-note').innerText()).includes('观察不会中断'));
      assert((await page.locator('#worldLifeLine').innerText()).length > 0);
      await page.click('#worldLifeBackBtn');
      await page.click('.life-mail summary');
      assert(await page.locator('.station-letter').count() >= 1);
      await page.click('#worldLifeCloseBtn');
      await page.click('#stackchanCompanionBtn');
      assert(!(await page.locator('#worldLifeOverlay').isVisible()));
      await page.click('#memoryBookBtn');
      await page.waitForSelector('#worldLifeOverlay.active');
      assert.equal(await page.locator('#worldLifeTitle').innerText(), '《人间书》');
      await page.evaluate(() => worldLife.openMemory({
        human_book: { entries: [{ text: '这句话经过我确认，才留给故人。' }] },
        memory_events: [{ type: 'visitor_question', actor_id: 'visitor', gallery_id: 'ceramics', text: '这件器物如何做成？' }],
      }));
      assert.equal(await page.locator('.memory-entry').count(), 2);
      assert(parseFloat(await page.locator('#worldLifeMemoryList .memory-entry p').first().evaluate((el) => getComputedStyle(el).fontSize)) >= 17);
      await page.waitForFunction(() => getComputedStyle(document.getElementById('worldLifeOverlay')).opacity === '1');
      assert.equal(await page.locator('[data-type="human_letter"] p').innerText(), '这句话经过我确认，才留给故人。');
      const recordBounds = await page.locator('#worldLifeMemoryView').boundingBox();
      assert(recordBounds.x >= 0 && recordBounds.x + recordBounds.width <= viewport.width);
      assert(recordBounds.y >= 80 && recordBounds.y + recordBounds.height <= viewport.height);
      fs.mkdirSync('output/shared-memory', { recursive: true });
      await page.screenshot({ path: `output/shared-memory/${viewport.width}.png` });
      await page.keyboard.press('Escape');
      await page.evaluate(() => openGallery('furniture'));
      await page.click('#storyHistoryBtn');
      assert(parseFloat(await page.locator('#storyDialogue .story-line p').first().evaluate((el) => getComputedStyle(el).fontSize)) >= 16);
      await page.click('#storyHistoryCloseBtn');
      assert.equal(await page.evaluate(() => storyStage.autoStage), true);
      await page.click('#roomBrowseBtn');
      assert(await page.locator('#roomGameHud').isVisible());
      const first = page.locator('.room-exhibit').first();
      await first.click();
      assert(await page.locator('#roomObject').isVisible());
      await page.locator('.room-menu summary').click(); await page.click('#roomMemoryBookBtn');
      await page.keyboard.press('Escape');
      assert(await page.locator('#storyOverlay').isVisible(), 'closing records keeps current gallery');
      assert.deepEqual(errors, []);
      await page.close();
    }
    console.log('Activity overview, shared memory and gallery browsing passed.');
  } finally { await browser.close(); }
})().catch((error) => { console.error(error); process.exitCode = 1; });
