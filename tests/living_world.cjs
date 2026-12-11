const assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const base = process.env.TEST_BASE_URL;

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.PLAYWRIGHT_CHROME_PATH,
    headless: true,
  });
  try {
    const page = await browser.newPage({
      viewport: { width: 1440, height: 900 },
      serviceWorkers: 'block',
    });
    const session = `living-world-${Date.now()}`;
    await page.route('**/api/world/tts', (route) => route.fulfill({ json: { turns: [] } }));
    await page.goto(`${base}/?session=${session}`, { waitUntil: 'networkidle' });
    await page.click('#enterBtn');
    await page.evaluate(() => worldIntro.skip());
    await page.waitForFunction(() => Boolean(livingWorld?.clock?.label));
    assert.equal(await page.locator('#worldLifeAskInput').count(), 0);
    assert.equal(await page.evaluate(() => Boolean(worldLife.thoughtTimer)), false);

    await page.click('#worldLifeBtn');
    await page.waitForSelector('#worldLifeOverlay.active');
    const clockBefore = await page.locator('#worldLifeClock').innerText();
    assert(clockBefore.includes('留光历'));
    assert.equal(await page.locator('.residence-card').count(), 4);
    assert.equal(await page.locator('#worldLifeFeed .world-life-feed-item').count() > 0, true);

    await page.locator('.residence-card').filter({ hasText: '御赏斋' }).click();
    await page.waitForSelector('#worldLifeStoryView:not([hidden])');
    assert.equal(await page.locator('#worldLifeTitle').innerText(), '御赏斋');
    assert.equal(await page.locator('#worldLifeNextBtn').innerText(), '继续观察');
    assert((await page.locator('.world-life-observer-note').innerText()).includes('只观察'));
    assert.equal(await page.locator('#worldLifeAskInput').count(), 0);
    assert.equal(await page.locator('#worldLifeStoryChoices').count(), 0);
    const observedClock = await page.locator('#worldLifeStoryProgress').innerText();
    await page.click('#worldLifeNextBtn');
    await page.waitForFunction(
      (before) => document.querySelector('#worldLifeStoryProgress').textContent !== before,
      observedClock,
    );
    await page.click('#worldLifeCloseBtn');

    await page.click('#liuguangStationBtn');
    await page.waitForSelector('#worldLifeStationView:not([hidden])');
    assert(await page.locator('.station-letter').count() >= 1);
    assert.equal(await page.locator('#stationTimeline .station-timeline-row').count() > 0, true);
    const firstLetter = page.locator('.station-letter').first();
    await firstLetter.locator('button').click();
    await page.waitForFunction(() => document.querySelector('.station-letter')?.textContent.includes('已读'));
    const greeting = await page.locator('#stationGreeting').innerText();
    await page.click('#stationStoryBtn');
    await page.waitForFunction((before) => document.querySelector('#stationGreeting').textContent !== before, greeting);
    assert((await page.locator('#stationGreeting').innerText()).length > 0);
    await page.click('#worldLifeCloseBtn');

    const initialThought = await page.locator('#stackchanThoughtText').innerText();
    await page.click('#stackchanCompanionBtn');
    await page.waitForFunction((before) => document.querySelector('#stackchanThoughtText').textContent !== before, initialThought);
    assert((await page.locator('#stackchanThoughtText').innerText()).length > 0);

    const persisted = await page.evaluate(async (sessionId) => {
      const response = await fetch(`/api/world/living?session_id=${encodeURIComponent(sessionId)}`, { cache: 'no-store' });
      return response.json();
    }, session);
    assert.equal(persisted.session_id, session);
    assert(persisted.letters.some((letter) => letter.read));
    assert(persisted.actors.qianlong.activity_label);
    console.log(JSON.stringify({
      status: 'passed',
      clock: persisted.clock.label,
      actors: Object.keys(persisted.actors).length,
      observationOnly: true,
      noFixedStoryChoices: true,
      eventDrivenCompanion: true,
    }));
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
