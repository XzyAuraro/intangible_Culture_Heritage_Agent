const assert = require('node:assert/strict');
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
      await page.goto(`${base}/?session=summon-${viewport.width}-${Date.now()}`, { waitUntil: 'networkidle' });
      await page.click('#enterBtn'); await page.evaluate(() => worldIntro.skip());
      await page.evaluate(() => { openGallery('ceramics'); visitRoom.select('neolithic_pottery'); visitRoom.mode('talk'); storyStage.voice = false; });
      await page.selectOption('#roomTarget', 'tang_ying');
      await page.fill('#roomQuestion', '乾隆皇帝呢');
      await page.click('#roomSendBtn');
      await page.waitForFunction(() => !visitRoom.busy && document.querySelector('#storyActors').dataset.speaker === 'qianlong');
      assert((await page.locator('.speaking .story-speech').innerText()).includes('朕在'));
      assert.equal(await page.locator('#roomTarget').inputValue(), 'qianlong');
      assert((await page.locator('.speaking img').getAttribute('src')).includes('qianlong-approved'));
      assert.equal(await page.evaluate(() => visitRoom.artifact.id), 'neolithic_pottery');
      await page.fill('#roomQuestion', '唐英呢'); await page.click('#roomSendBtn');
      await page.waitForFunction(() => !visitRoom.busy && document.querySelector('#storyActors').dataset.speaker === 'tang_ying');
      assert.equal(await page.locator('#roomTarget').inputValue(), 'tang_ying');
      assert((await page.locator('.speaking img').getAttribute('src')).includes('tangying-approved'));
      assert.deepEqual(errors, []);
      await page.close();
    }
    console.log('Summons passed on real backend: pottery remains selected, named actor/portrait/caption and next target switch together, including return to Tang Ying.');
  } finally { await browser.close(); }
})().catch((error) => { console.error(error); process.exitCode = 1; });
