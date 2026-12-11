const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const base = process.env.TEST_BASE_URL || 'http://127.0.0.1:8020';
const assert = require('node:assert/strict');
(async () => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROME_PATH, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, serviceWorkers: 'block' });
    await page.goto(`${base}/?session=room-live-${Date.now()}`, { waitUntil: 'networkidle' });
    await page.click('#enterBtn'); await page.waitForSelector('.map-pin');
    await page.evaluate(() => worldIntro.skip());
    await page.locator('.map-pin').filter({ hasText: '陶瓷馆' }).click();
    await page.click('#roomBrowseBtn');
    await page.locator('.room-exhibit[data-artifact-id="qing_imperial_porcelain"]').click();
    await page.selectOption('#roomTarget', 'qianlong');
    const completion = page.waitForResponse((r) => r.url().endsWith('/api/world/chat/stream'));
    await page.fill('#roomQuestion', '请用两句话介绍这件御用瓷的烧造分工。'); await page.click('#roomSendBtn');
    const response = await completion;
    const raw = await response.text();
    const block = raw.split('\n\n').find((b) => b.startsWith('event: done'));
    assert(block, 'Model response did not complete');
    const done = JSON.parse(block.split('\n').find((line) => line.startsWith('data:')).slice(5));
    assert.equal(done.speaker_id, 'tang_ying'); assert.equal(done.delegation.speaker_id, 'qianlong');
    await page.waitForFunction(() => document.querySelector('#storyActors').dataset.speaker === 'tang_ying'
      && document.querySelector('#storyAudio').currentTime > .1 && !document.querySelector('#storyAudio').paused, null, { timeout: 60000 });
    console.log(JSON.stringify({ status: response.status(), source: done.source,
      delegatedBy: done.delegation.speaker_id, answeredBy: done.speaker_id, answerLength: done.text.length,
      audio: await page.locator('#storyAudio').evaluate((a) => ({ duration: a.duration, playing: !a.paused, error: a.error?.code || null })) }));
    const personalResponse = page.waitForResponse((r) => r.url().endsWith('/api/world/chat/stream'));
    await page.fill('#roomQuestion', '这件御用瓷的纹饰，你怎么看？'); await page.click('#roomSendBtn');
    const personalRaw = await (await personalResponse).text();
    const personalBlock = personalRaw.split('\n\n').find((b) => b.startsWith('event: done'));
    const personal = JSON.parse(personalBlock.split('\n').find((line) => line.startsWith('data:')).slice(5));
    assert.equal(personal.speaker_id, 'qianlong'); assert.equal(personal.delegation, null);
    assert(personal.text.length <= 92);
    console.log(JSON.stringify({ personalSpeaker: personal.speaker_id, answerLength: personal.text.length, source: personal.source }));
    await page.click('#storyCloseBtn');
  } finally { await browser.close(); }
})().catch((error) => { console.error(error); process.exitCode = 1; });
