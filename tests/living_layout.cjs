const assert = require('node:assert/strict');
const fs = require('node:fs');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const base = process.env.TEST_BASE_URL;

(async () => {
  fs.mkdirSync('output/review/gameplay', { recursive: true });
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROME_PATH, headless: true });
  const results = [];
  try {
    for (const viewport of [{ width: 1440, height: 900 }, { width: 390, height: 844 }, { width: 844, height: 390 }]) {
      const page = await browser.newPage({ viewport, serviceWorkers: 'block' });
      const errors = [];
      page.on('pageerror', (error) => errors.push(error.message));
      await page.route('**/api/world/tts', (route) => route.fulfill({ json: { turns: [] } }));
      await page.goto(`${base}/?session=review-layout-${viewport.width}-${Date.now()}`, { waitUntil: 'networkidle' });
      await page.click('#enterBtn'); await page.evaluate(() => worldIntro.skip());
      await page.waitForFunction(() => Boolean(worldLife.living));
      for (const view of ['hub', 'story', 'station', 'history', 'ceramics']) {
        await page.evaluate(async (view) => {
          if (view === 'hub') worldLife.openHub();
          else if (view === 'story') {
            const residence = Object.entries(worldLife.living.locations).find(([id, place]) => id !== 'liuguang_yi' && place.type === 'residence' && place.actors.length);
            await worldLife.openLivingPlace(residence ? residence[0] : 'yushang_zhai');
          } else if (view === 'station') worldLife.openStation();
          else if (view === 'history') worldLife.openHistory();
          else {
            worldLife.close(); openGallery('ceramics'); storyStage.voice = false; visitRoom.mode('talk');
            storyStage.render({ character_id: 'qianlong', to: 'visitor', text: '来客，朕在。你更在意器物的形制，还是烧造它的人？' });
          }
        }, view);
        if (view !== 'ceramics') await page.waitForSelector('#worldLifeOverlay.active');
        await page.waitForTimeout(650);
        if (view === 'story') await page.locator('#worldLifeTalkInput').scrollIntoViewIfNeeded();
        const bounds = await page.evaluate((view) => {
          const ids = view === 'ceramics' ? ['storyCloseBtn', 'roomQuestion']
            : view === 'story' ? ['worldLifeCloseBtn', 'worldLifeTalkInput', 'worldLifeTalkBtn'] : ['worldLifeCloseBtn'];
          return ids.map((id) => {
            const node = document.getElementById(id), r = node.getBoundingClientRect();
            return { id, x: r.x, y: r.y, right: r.right, bottom: r.bottom, width: r.width, height: r.height };
          });
        }, view);
        if (view !== 'ceramics') {
          const overlapping = await page.evaluate((view) => {
            const header = document.querySelector('.world-life-header').getBoundingClientRect();
            const panel = document.querySelector(`#worldLife${view[0].toUpperCase() + view.slice(1)}View`).getBoundingClientRect();
            return header.bottom > panel.top + 1;
          }, view);
          assert(!overlapping, `${viewport.width}/${view}: header overlaps active panel`);
        }
        await page.screenshot({ path: `output/review/gameplay/${viewport.width}-${view}.png` });
        for (const item of bounds) {
          assert(item.width > 0 && item.height > 0 && item.x >= 0 && item.y >= 0 && item.right <= viewport.width + 1 && item.bottom <= viewport.height + 1,
            `${viewport.width}/${view}: ${JSON.stringify(item)}`);
        }
        results.push(`${viewport.width}/${view}`);
      }
      assert.deepEqual(errors, []);
      await page.close();
    }
    console.log(`Living layout passed: ${results.join(', ')}.`);
  } finally { await browser.close(); }
})().catch((error) => { console.error(error); process.exitCode = 1; });
