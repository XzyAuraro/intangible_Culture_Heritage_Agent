const assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const base = process.env.TEST_BASE_URL;
(async () => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROME_PATH, headless: true });
  try {
    for (const viewport of [{ width: 1440, height: 900 }, { width: 390, height: 844 }, { width: 320, height: 740 }]) {
      const page = await browser.newPage({ viewport, serviceWorkers: 'block' });
      await page.addInitScript(() => localStorage.setItem('palaceAgentFontScale', '1.4'));
      await page.route('**/api/world/tts', (route) => route.fulfill({ json: { turns: [] } }));
      await page.goto(`${base}/?session=motion-${viewport.width}-${Date.now()}`, { waitUntil: 'networkidle' });
      await page.click('#enterBtn'); await page.evaluate(() => worldIntro.skip());
      const failures = await page.evaluate(async () => {
        openGallery('ceramics'); storyStage.voice = false; visitRoom.mode('talk');
        const failures = [];
        const text = '请从器形与用途理解这类器物，不凭名字推定具体年代。'.repeat(6);
        for (const character_id of ['qianlong', 'tang_ying', 'stackchan', 'qianlong']) {
          storyStage.render({ character_id, text });
          for (let frame = 0; frame < 55; frame += 1) {
            await new Promise((resolve) => requestAnimationFrame(resolve));
            const bubble = document.querySelector('.speaking .story-speech').getBoundingClientRect();
            const scene = document.querySelector('#storyScene').getBoundingClientRect();
            if (bubble.left < -1 || bubble.right > innerWidth + 1 || bubble.top < scene.top - 1 || bubble.bottom > scene.bottom + 1) {
              failures.push({ character_id, frame, bubble: bubble.toJSON(), scene: scene.toJSON() }); break;
            }
          }
          if (storyStage.speechPages.join('') !== text) failures.push({ character_id, lostText: true });
        }
        return failures;
      });
      assert.deepEqual(failures, [], JSON.stringify({ viewport, failures }));
      assert(!(await page.locator('#roomGameHud').isVisible()));
      assert.equal(await page.locator('#roomExploreBtn').count(), 1);
      await page.click('#roomBrowseBtn');
      assert(await page.locator('#roomGameHud').isVisible());
      assert(await page.locator('.room-exhibit').first().isVisible());
      await page.click('#roomExploreBtn');
      assert(await page.locator('.room-hotspot').count() > 0);
      await page.close();
    }
    console.log('Staged speech remains bounded during movement at 140% font size; direct collection browsing remains available.');
  } finally { await browser.close(); }
})().catch((error) => { console.error(error); process.exitCode = 1; });
