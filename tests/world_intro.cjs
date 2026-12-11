const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');

const base = process.env.TEST_BASE_URL || 'http://127.0.0.1:8020';
const output = path.resolve('output/world-intro');
fs.mkdirSync(output, { recursive: true });

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.PLAYWRIGHT_CHROME_PATH,
    headless: true,
  });
  const results = [];
  try {
    for (const viewport of [{ width: 1440, height: 900 }, { width: 390, height: 844 }, { width: 844, height: 390 }]) {
      const label = `${viewport.width}x${viewport.height}`;
      const page = await browser.newPage({ viewport, serviceWorkers: 'block' });
      const errors = [];
      page.on('pageerror', (error) => errors.push(error.message));
      await page.goto(`${base}/?session=world-intro-${label}-${Date.now()}`, { waitUntil: 'networkidle' });
      await page.click('#enterBtn');
      await page.waitForSelector('#worldIntroOverlay.active[data-phase="arrival"]');
      assert.equal(await page.locator('#enterBtn').innerText(), '今客，赴约');
      assert.equal(await page.locator('#wiRules .wi-rule').count(), 3);
      assert(await page.locator('#wiPalaceImage').evaluate((image) => image.complete && image.naturalWidth > 0));
      assert(await page.locator('#wiRealmImage').evaluate((image) => image.complete && image.naturalWidth > 0));
      assert(await page.locator('#wiPassageImage').evaluate((image) => image.complete && image.naturalWidth > 0));
      await page.screenshot({ path: path.join(output, `${label}-arrival.png`) });

      await page.click('#wiBeginBtn');
      await page.waitForSelector('#worldIntroOverlay[data-phase="transition"]');
      assert(await page.locator('#wiTransition').isVisible());
      await page.waitForTimeout(900);
      const realmOpacity = Number(await page.locator('.wi-realm').evaluate((element) => getComputedStyle(element).opacity));
      const passageOpacity = Number(await page.locator('.wi-passage').evaluate((element) => getComputedStyle(element).opacity));
      assert(realmOpacity > 0.2, `realm should be revealing, got ${realmOpacity}`);
      assert(passageOpacity > 0.15, `passage should be revealing, got ${passageOpacity}`);
      await page.screenshot({ path: path.join(output, `${label}-transition.png`) });

      await page.waitForSelector('#worldIntroOverlay[data-phase="welcome"]', { timeout: 9000 });
      assert(await page.locator('#wiWelcome').isVisible());
      assert.equal(await page.locator('#wiDialogue p').count(), 3);
      assert.equal(await page.locator('#wiPlaces .wi-place').count(), 4);
      assert((await page.locator('#wiDialogue').innerText()).includes('嘘——你来得正好'));
      await page.screenshot({ path: path.join(output, `${label}-welcome.png`) });

      await page.click('#wiEnterBtn');
      await page.waitForSelector('#mapScreen.active');
      assert.equal(await page.locator('#worldIntroOverlay').isVisible(), false);

      await page.evaluate(() => document.getElementById('backGateBtn').click());
      await page.waitForSelector('#worldIntroOverlay.active[data-phase="ending"]');
      assert((await page.locator('#wiEndingDialogue').innerText()).includes('我会在留光驿等你'));
      await page.click('#wiEndingReturnBtn');
      await page.waitForSelector('#mapScreen.active');

      await page.evaluate(() => document.getElementById('backGateBtn').click());
      await page.waitForSelector('#worldIntroOverlay.active[data-phase="ending"]');
      await page.click('#wiEndingCloseBtn');
      await page.waitForSelector('#gateScreen.active');
      await page.click('#gateIntroReplayBtn');
      await page.waitForSelector('#worldIntroOverlay.active[data-phase="arrival"]');
      assert.equal(errors.length, 0, errors.join('\n'));
      results.push({ viewport: label, layeredTransition: true, opening: true, ending: true, replay: true });
      await page.close();
    }
    fs.writeFileSync(path.join(output, 'results.json'), JSON.stringify(results, null, 2));
    console.log(JSON.stringify(results));
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
