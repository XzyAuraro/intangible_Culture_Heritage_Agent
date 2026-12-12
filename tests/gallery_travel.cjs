const assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROME_PATH });
  try {
    const page = await browser.newPage({serviceWorkers: 'block'});
    const errors = [], chats = [];
    page.on('pageerror', e => errors.push(e.message));
    page.on('request', req => {
      if (req.url().endsWith('/api/world/chat/stream')) chats.push(req.postDataJSON());
    });
    await page.route('**/api/world/tts', r => r.fulfill({json: {turns: []}}));
    await page.goto(process.env.TEST_BASE_URL + '/?session=travel-' + Date.now(), {waitUntil:'networkidle'});
    await page.click('#enterBtn');
    await page.evaluate(() => {
      worldIntro.skip();
      storyStage.voice = false;
      openGallery('ceramics');
      visitRoom.select('neolithic_pottery');
      visitRoom.mode('talk');
      storyStage.render({character_id: 'qianlong', to:'visitor', text:'来客，朕在。'});
      for (const g of galleries) {
        if (visitRoom.destination('带我去' + g.name)?.id !== g.id) throw Error(g.name);
      }
      for (const q of ['我不想去钟表馆', '刚才钟表馆讲了什么', '去钟表馆怎么走', '陶瓷馆和钟表馆有什么不同']) {
        if (visitRoom.destination(q)) throw Error(q);
      }
    });
    await page.fill('#roomQuestion', '我想去钟表馆');
    await page.click('#roomSendBtn');
    assert.equal(await page.locator('#storyActors').getAttribute('data-speaker'), 'qianlong');
    assert.equal(await page.locator('#storyActors .speaking p').textContent(), '好，我们去钟表馆。');
    assert.equal(await page.evaluate(() => visitRoom.gallery.id), 'ceramics');
    await page.waitForFunction(() => visitRoom.gallery.id === 'clocks');
    assert.equal(await page.evaluate(() => visitRoom.artifact), null);
    assert.equal(chats.length, 0);
    await page.evaluate(() => visitRoom.ask('钟表是怎么走时的？'));
    assert.equal(chats[0].gallery_id, 'clocks');
    assert.equal(chats[0].artifact_id, null);
    await page.evaluate(async () => {
      storyStage.voice = true;
      await visitRoom.ask('乾隆，带我去书画馆吧');
      visitRoom.browse();
    });
    await page.waitForTimeout(2000);
    assert.equal(await page.evaluate(() => visitRoom.gallery.id), 'clocks');
    await page.evaluate(() => visitRoom.ask('请带我去书画馆'));
    await page.waitForFunction(() => visitRoom.gallery.id === 'calligraphy');
    assert.deepEqual(errors, []);
    console.log('Nine destinations, speaker, context, silent travel and cancellation passed.');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
