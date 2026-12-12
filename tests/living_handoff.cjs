const assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const base = process.env.TEST_BASE_URL;

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROME_PATH, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, serviceWorkers: 'block' });
    await page.route('**/api/world/tts', (route) => route.fulfill({ json: { turns: [] } }));
    await page.goto(`${base}/?session=living-handoff-${Date.now()}`, { waitUntil: 'networkidle' });
    await page.click('#enterBtn'); await page.evaluate(() => worldIntro.skip());
    await page.waitForFunction(() => Boolean(worldLife.living));
    await page.evaluate(() => {
      worldLife.openHub();
      window.reviewVoices = [];
      worldLife.playAudio = (line) => window.reviewVoices.push(line.text);
    });
    for (const destination of ['close', 'history', 'gallery']) {
      await page.evaluate(() => worldLife.openHub());
      let release;
      let received;
      const pending = new Promise((resolve) => { release = resolve; });
      const requested = new Promise((resolve) => { received = resolve; });
      await page.route('**/api/world/living/action', async (route) => {
        if (route.request().postDataJSON().action === 'hover') return route.fulfill({ json: {} });
        received();
        await pending;
        await route.fulfill({ json: { utterance: { actor_id: 'qianlong', text: '迟到的旧居所回答' } } });
      });
      await page.evaluate(() => { window.pendingLivingReview = worldLife.focusResident('qianlong'); });
      await requested;
      await page.evaluate((destination) => {
        if (destination === 'history') worldLife.openHistory();
        else if (destination === 'gallery') openGallery('ceramics');
        else worldLife.close();
        document.querySelector('#worldLifeLine').textContent = '保持当前新场景';
      }, destination);
      release();
      await page.evaluate(() => window.pendingLivingReview);
      assert.deepEqual(await page.evaluate(() => window.reviewVoices), [], `${destination} must invalidate pending dialogue audio`);
      assert.equal(await page.locator('#worldLifeLine').innerText(), '保持当前新场景');
      await page.unroute('**/api/world/living/action');
    }
    console.log('Living handoff passed: closing, changing views and entering galleries invalidate late dialogue and audio.');
  } finally { await browser.close(); }
})().catch((error) => { console.error(error); process.exitCode = 1; });
