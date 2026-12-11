const assert = require('node:assert/strict');
const fs = require('node:fs');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const base = process.env.TEST_BASE_URL;
fs.mkdirSync('output/liuguang', { recursive: true });
(async () => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROME_PATH, headless: true });
  try {
    for (const viewport of [{ width: 1440, height: 900 }, { width: 390, height: 844 }, { width: 844, height: 390 }]) {
      const page = await browser.newPage({ viewport, serviceWorkers: 'block' });
      const errors = [];
      page.on('pageerror', (error) => errors.push(error.message));
      await page.route('**/api/world/tts', (route) => route.fulfill({ json: { turns: [] } }));
      await page.goto(`${base}/?session=entry-${viewport.width}-${Date.now()}`, { waitUntil: 'networkidle' });
      await page.waitForFunction(() => !document.querySelector('#storyEntryBtn').disabled);
      await page.screenshot({ path: `output/liuguang/${viewport.width}-entry.png` });
      assert(await page.locator('.liuguang-backdrop').first().evaluate((img) => img.naturalWidth > 0));
      await page.click('#storyEntryBtn');
      await page.waitForSelector('#liuguangScreen.active');
      await page.click('#liuguangNext');
      assert((await page.locator('#liuguangLine').innerText()).includes('虚拟故宫'));
      await page.screenshot({ path: `output/liuguang/${viewport.width}-prologue.png` });
      const bounds = await page.locator('.liuguang-dialogue').boundingBox();
      assert(bounds.x >= 0 && bounds.y >= 0 && bounds.y + bounds.height <= viewport.height + 1);
      await page.click('#liuguangSkip');
      await page.waitForFunction(() => {
        const image = document.querySelector('#liuguangBackdrop');
        return image.src.includes('passage') && image.complete && image.naturalWidth > 0;
      });
      assert(await page.locator('#liuguangBackdrop').evaluate((img) => img.naturalWidth > 0));
      await page.screenshot({ path: `output/liuguang/${viewport.width}-passage.png` });
      await page.click('#liuguangBack');
      await page.click('#liuguangSkip');
      await page.click('#liuguangNext');
      await page.waitForSelector('#storyOverlay.active[data-chapter="true"]');
      assert.equal(await page.evaluate(() => visitRoom.gallery.id), 'ceramics');
      assert.equal(await page.evaluate(() => visitRoom.artifact.id), 'qing_imperial_porcelain');
      assert.equal(await page.evaluate(() => storyChapterForGallery('ceramics').beats.arrival.lines[0].text),
        await page.evaluate(() => palace.world_story_templates.scenes.ceramics.story_graph.arrival.lines[0].text));
      assert.deepEqual(errors, []);
      await page.close();
    }
    console.log('Entry/prologue/static passage: three viewports passed, one existing palace map.');
  } finally { await browser.close(); }
})().catch((error) => { console.error(error); process.exitCode = 1; });
