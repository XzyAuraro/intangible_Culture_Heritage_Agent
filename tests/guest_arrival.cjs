const assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROME_PATH });
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 720 }, serviceWorkers: 'block' });
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    const session = 'arrival-' + Date.now();
    await page.route('**/api/world/tts', route => route.fulfill({ json: { turns: [] } }));
    await page.goto(process.env.TEST_BASE_URL + '/?session=' + session, {waitUntil: 'networkidle'});
    await page.click('#enterBtn');
    await page.evaluate(() => worldIntro.skip());
    await page.waitForFunction(() => !!worldLife.living);
    await page.evaluate(async () => {
      storyStage.voice = false;
      for (const characterId of ['tang_ying', 'qianlong'])
        await worldLife.livingAction('host', {characterId, locationId: 'furniture'});
      openGallery('ceramics');
    });
    assert.match(await page.locator('#storyActors .speaking p').textContent(), /唐先生暂时不在/);
    await page.waitForSelector('.visitor-arrival[data-actor=tang_ying]');
    await page.waitForTimeout(620);
    await page.screenshot({path:'output/review/gameplay/walking.png'});
    await page.waitForFunction(() => worldLife.living.actors.tang_ying.location_id === 'ceramics');
    assert.equal(await page.locator('#storyActors').getAttribute('data-speaker'), 'tang_ying');
    const tang = await page.locator('#storyActors .speaking').elementHandle();
    const stream = '**/api/world/chat/stream';
    await page.route(stream, async route => {
      await page.waitForTimeout(500);
      await route.continue();
    }, { times: 1 });
    await page.fill('#roomQuestion', '瓷器的釉色是怎样烧出来的？');
    const pending = page.waitForRequest(stream);
    await page.click('#roomSendBtn');
    await pending;
    assert(await tang.evaluate(node => node.isConnected && node.classList.contains('speaking')));
    assert.equal(await page.locator('#storyActors [data-character-id=stackchan]').count(), 0);
    await page.waitForFunction(() => !visitRoom.busy);
    await page.click('.room-menu summary');
    await page.click('#roomStationBtn');
    await page.click('[data-actor=qianlong] [data-action="请他过来"]');
    await page.waitForSelector('.visitor-arrival[data-actor=qianlong]');
    await page.evaluate(() => openGallery('clocks'));
    await page.waitForTimeout(1800);
    assert.equal(await page.locator('.visitor-arrival[data-actor=qianlong]').count(), 0);
    const state = await page.request.get(process.env.TEST_BASE_URL + '/api/world/living?session_id=' + session);
    const qianlong = (await state.json()).actors.qianlong;
    assert.notEqual(qianlong.location_id, 'clocks', 'interrupted walk must not move Qianlong to the new gallery');
    assert.notEqual(qianlong.activity_id, 'hosting', 'switching galleries must release the prior host');
    await page.evaluate(async () => {
      await fetch('/api/web/state', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: sessionId, gallery_id: 'furniture' }) });
      await worldLife.livingAction('host', {characterId: 'display_officer', locationId: 'furniture'});
      openGallery('furniture');
    });
    assert.doesNotMatch(await page.locator('#storyActors .speaking p').textContent(), /暂时不在/);
    await page.click('#storyNextBtn');
    assert.equal(await page.locator('.visitor-arrival').count(), 0);
    assert.equal(await page.locator('#storyActors').getAttribute('data-speaker'), 'display_officer');
    assert.match(await page.locator('#storyActors .speaking p').textContent(), /椅子/);
    assert.deepEqual(errors, []);
    console.log('Arrival, invitation and interrupted travel passed.');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
