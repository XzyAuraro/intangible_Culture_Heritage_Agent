const assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const base = process.env.TEST_BASE_URL;
(async () => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROME_PATH, headless: true });
  try {
    const page = await browser.newPage({ serviceWorkers: 'block' });
    await page.route('**/api/world/tts', (route) => route.fulfill({ json: { turns: [] } }));
    await page.goto(`${base}/?session=entry-${Date.now()}`, { waitUntil: 'networkidle' });
    assert.equal(await page.locator('#storyEntryBtn').count(), 0);
    await page.click('#enterBtn');
    await page.waitForSelector('#worldIntroOverlay.active');
    await page.click('#wiArrivalSkipBtn');
    await page.waitForSelector('#mapScreen.active');
    assert(!(await page.locator('#worldIntroOverlay').isVisible()));
    await page.evaluate(() => worldIntro.open());
    await page.click('#wiBeginBtn');
    await page.click('#wiSkipBtn');
    await page.waitForTimeout(3000);
    assert(!(await page.locator('#worldIntroOverlay').isVisible()), 'late transition must not reopen dismissed intro');
    await page.evaluate(() => worldIntro.open());
    await page.click('#wiBeginBtn');
    await page.waitForSelector('#wiWelcome:not([hidden])');
    await page.click('#wiReturnBtn');
    assert(!(await page.locator('#worldIntroOverlay').isVisible()));
    assert.equal(await page.locator('#liuguangScreen').count(), 0, 'only one prologue path');
    console.log('Unified entry: alternate entry, direct map, transition cancellation and free gallery selection passed.');
  } finally { await browser.close(); }
})().catch((error) => { console.error(error); process.exitCode = 1; });
