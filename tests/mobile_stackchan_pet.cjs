const assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const base = process.env.TEST_BASE_URL || 'http://127.0.0.1:8024';

async function enterMap(page) {
  await page.goto(`${base}/?session=stackchan-pet-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`, {
    waitUntil: 'networkidle',
  });
  await page.click('#enterBtn');
  await page.evaluate(() => worldIntro.skip());
  await page.waitForSelector('.map-pin');
  await page.waitForTimeout(1000);
}

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.PLAYWRIGHT_CHROME_PATH,
    headless: true,
  });
  try {
    const desktop = await browser.newPage({ viewport: { width: 1280, height: 800 }, serviceWorkers: 'block' });
    await enterMap(desktop);
    assert(await desktop.locator('#stackchanCompanionBubble').isVisible(),
      'desktop StackChan bubble must remain visible as before');
    await desktop.close();

    const mobile = await browser.newPage({ viewport: { width: 390, height: 844 }, serviceWorkers: 'block' });
    await enterMap(mobile);
    const companion = mobile.locator('#stackchanCompanion');
    const avatar = mobile.locator('#stackchanCompanionBtn');
    const bubble = mobile.locator('#stackchanCompanionBubble');
    assert.equal(await bubble.isVisible(), false, 'mobile bubble should start collapsed');

    await avatar.click();
    assert(await bubble.isVisible(), 'tapping StackChan should open the current bubble');
    assert((await bubble.innerText()).trim().length > 10, 'the existing bubble content should be preserved');
    await avatar.click();
    assert.equal(await bubble.isVisible(), false, 'tapping StackChan again should close the bubble');

    const before = await companion.boundingBox();
    await mobile.mouse.move(before.x + before.width / 2, before.y + before.height / 2);
    await mobile.mouse.down();
    await mobile.mouse.move(before.x - 150, before.y - 180, { steps: 8 });
    await mobile.mouse.up();
    const after = await companion.boundingBox();
    assert(Math.abs(after.x - before.x) > 80 || Math.abs(after.y - before.y) > 80,
      'mobile StackChan should be draggable');
    assert(after.x >= 0 && after.y >= 0 && after.x + after.width <= 390 && after.y + after.height <= 844,
      'dragged StackChan must remain inside the phone viewport');
    const saved = await mobile.evaluate(() => localStorage.getItem('palaceAgentStackchanCompanionPosition'));
    assert(saved, 'mobile StackChan position should persist');
    await avatar.click();
    await mobile.waitForTimeout(120);
    assert(await bubble.isVisible(), 'moved StackChan should still open its bubble');
    const bubbleBox = await bubble.boundingBox();
    assert(bubbleBox.x >= 0 && bubbleBox.y >= 0
      && bubbleBox.x + bubbleBox.width <= 390 && bubbleBox.y + bubbleBox.height <= 844,
    `opened bubble must remain inside the phone viewport: ${JSON.stringify(bubbleBox)}`);
    console.log(JSON.stringify({ status: 'passed', before, after, bubbleBox }));
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
