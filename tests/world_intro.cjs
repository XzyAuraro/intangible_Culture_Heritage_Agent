const assert = require('node:assert/strict');
const fs = require('node:fs');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const base = process.env.TEST_BASE_URL;
fs.mkdirSync('output/world-intro', { recursive: true });
(async () => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROME_PATH, headless: true });
  try {
    for (const viewport of [{ width: 1440, height: 900 }, { width: 2544, height: 1336 },
      { width: 390, height: 844 }, { width: 320, height: 740 }, { width: 844, height: 390 }]) {
      const page = await browser.newPage({ viewport, serviceWorkers: 'block' });
      const errors = [], spoken = [];
      page.on('pageerror', (error) => errors.push(error.message));
      await page.addInitScript(() => localStorage.setItem('palaceAgentFontScale', '1.4'));
      await page.route('**/api/world/tts', (route) => {
        spoken.push(route.request().postDataJSON().turns[0]);
        return route.fulfill({ json: { turns: [] } });
      });
      await page.goto(`${base}/?session=intro-${viewport.width}-${Date.now()}`, { waitUntil: 'networkidle' });
      await page.click('#enterBtn');
      await page.waitForSelector('#worldIntroOverlay.active[data-phase="arrival"]');
      await page.click('#wiBeginBtn');
      await page.waitForSelector('#worldIntroOverlay[data-phase="welcome"]');
      for (let index = 0; index < 9; index += 1) {
        if (index) await page.click('#wiNextBtn');
        await page.locator('.wi-character img').evaluateAll((images) => Promise.all(images.map((image) => image.decode())));
        const bounds = await page.evaluate(() => {
          const bubble = document.getElementById('wiSpeech').getBoundingClientRect();
          const actions = document.querySelector('.wi-encounter-actions').getBoundingClientRect();
          const cast = [...document.querySelectorAll('.wi-character img')].map((image) => image.getBoundingClientRect());
          const overlap = (a, b) => a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;
          return { bubble: bubble.toJSON(), actions: actions.toJSON(), overflow: document.documentElement.scrollWidth > innerWidth,
            cast: cast.map((rect) => rect.toJSON()),
            clipped: cast.some((rect) => rect.width <= 0 || rect.height <= 0 || rect.left < 0 || rect.right > innerWidth || rect.top < 0 || rect.bottom > innerHeight),
            overlap: cast.some((rect) => overlap(rect, bubble)),
            textScroll: document.getElementById('wiDialogue').scrollHeight > document.getElementById('wiDialogue').clientHeight + 1 };
        });
        assert(!bounds.overflow && !bounds.clipped && !bounds.overlap && !bounds.textScroll, JSON.stringify({ viewport, index, bounds }));
        assert(bounds.bubble.y >= 70 && bounds.bubble.x >= 0 && bounds.bubble.right <= viewport.width + 1);
        assert(bounds.actions.bottom <= viewport.height + 1, JSON.stringify({ viewport, index, bounds }));
        if (index === 1) assert((await page.locator('#wiDialogue').innerText()).includes('人间书'));
        if ([0, 1, 4, 8].includes(index)) await page.screenshot({ path: `output/world-intro/${viewport.width}-${index}.png` });
      }
      assert.equal(await page.locator('.wi-character').count(), 5);
      assert(await page.locator('#wiEnterBtn').isVisible());
      await page.click('#wiPrevBtn');
      assert(!(await page.locator('#wiEnterBtn').isVisible()));
      await page.click('#wiNextBtn');
      await page.click('#wiEnterBtn');
      await page.waitForSelector('#mapScreen.active');
      assert(!(await page.locator('#worldIntroOverlay').isVisible()));
      assert(spoken.some((line) => line.speaker_id === 'tang_ying'));
      await page.evaluate(() => document.getElementById('backGateBtn').click());
      await page.waitForSelector('#worldIntroOverlay.active[data-phase="ending"]');
      assert(!(await page.locator('#wiEndingDialogue').innerText()).includes('留光驿'));
      await page.click('#wiEndingCloseBtn');
      await page.waitForSelector('#gateScreen.active');
      assert.deepEqual(errors, []);
      await page.close();
    }
    console.log('Shared opening: nine lines, five cast members, unified book introduction, map handoff and five responsive layouts at 140% passed.');
  } finally { await browser.close(); }
})().catch((error) => { console.error(error); process.exitCode = 1; });
