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
    assert(clockBefore.includes('北京时间'));
    assert.equal(await page.locator('#residenceGrid article').count(), 12);
    assert.equal(await page.locator('#worldLifeFeed .world-life-feed-item').count() > 0, true);

    await page.click('[data-actor="tang_ying"] button');
    await page.waitForSelector('#worldLifeStoryView:not([hidden])');
    assert.equal(await page.locator('#worldLifeStorySpeaker').innerText(), '唐英');
    assert((await page.locator('.world-life-observer-note').innerText()).includes('观察不会中断'));
    assert.equal(await page.locator('#worldLifeAskInput').count(), 0);
    assert.equal(await page.locator('#worldLifeStoryChoices').count(), 0);
    assert(await page.locator('#worldLifeTalkInput').isVisible());
    await page.fill('#worldLifeTalkInput', '你还记得上次没有说完的那件事吗？');
    await page.click('#worldLifeTalkBtn');
    await page.waitForFunction(() => document.querySelectorAll('.world-life-conversation-line').length >= 2);
    await page.fill('#worldLifeTalkInput', '我想听你亲自讲一件今天发生的事。');
    await page.click('#worldLifeRelayBtn');
    await page.waitForFunction(() => document.querySelectorAll('.world-life-conversation-line').length >= 5
      && document.querySelector('.world-life-conversation-line.is-stackchan'));
    assert(await page.locator('.world-life-conversation-line').count() >= 5);
    await page.click('#worldLifeNextBtn');
    await page.waitForFunction(() => document.querySelector('#worldLifeLine').textContent.includes('演示'));
    await page.click('#worldLifeBackBtn');
    await page.click('.life-mail summary');
    assert(await page.locator('.station-letter').count() >= 1);
    const firstLetter = page.locator('.station-letter').first();
    await firstLetter.locator('button').click();
    await page.waitForFunction(() => document.querySelector('.station-letter')?.textContent.includes('已读'));
    await page.click('#worldLifeHistoryBtn');
    await page.waitForSelector('#worldLifeHistoryView:not([hidden])');
    assert(await page.locator('.world-life-history-actor').count() >= 3);
    const historyRows = await page.locator('.world-life-history-actor li').count();
    assert(historyRows >= 12);
    await page.locator('[data-history-minutes="60"]').click();
    assert.equal(await page.locator('[data-history-minutes="60"]').getAttribute('class'), 'active');
    assert((await page.locator('#worldLifeHistoryRange').innerText()).includes('1 小时'));
    assert(await page.locator('.world-life-history-actor li').count() > 0);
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
      freeformConversation: true,
      stackchanRelay: true,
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
