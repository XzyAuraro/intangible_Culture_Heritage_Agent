const assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const base = process.env.TEST_BASE_URL || 'http://127.0.0.1:8020';
(async () => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROME_PATH, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, serviceWorkers: 'block' });
    const requests = [], errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    await page.route('**/api/world/tts', (route) => route.fulfill({ json: { turns: [] } }));
    await page.route('**/api/world/chat/stream', async (route) => {
      const body = route.request().postDataJSON(); requests.push(body);
      if (body.text.includes('迟到')) await new Promise((resolve) => setTimeout(resolve, 600));
      const text = body.artifact_id === 'qing_imperial_porcelain' ? '当前讲的是清宫御用瓷，留意御窑的分工。'
        : body.artifact_id === 'song_ceramic' ? '现在讲宋代瓷器。' : '旧文物台词：新石器时代陶器。';
      const data = { text, speaker_id: 'tang_ying', artifact_id: body.artifact_id, gallery_id: body.gallery_id, source: 'llm', contexts: [] };
      const event = (name, value) => `event: ${name}\ndata: ${JSON.stringify(value)}\n\n`;
      await route.fulfill({ contentType: 'text/event-stream', body: event('meta', data) + event('token', { text }) + event('done', data) }).catch(() => {});
    });
    await page.goto(`${base}/?session=focus-${Date.now()}`, { waitUntil: 'networkidle' });
    await page.click('#enterBtn'); await page.waitForSelector('.map-pin');
    await page.evaluate(() => { storyStage.voice = false; openGallery('ceramics'); });
    const oldId = await page.evaluate(() => visitRoom.gallery.artifacts[0].id);
    await page.click('#roomBrowseBtn');
    await page.locator(`.room-exhibit[data-artifact-id="${oldId}"]`).click();
    await page.click('#roomExplainBtn');
    await page.waitForFunction(() => document.querySelector('.story-speech:not([hidden])').textContent.includes('旧文物台词'));
    await page.click('#roomBrowseBtn');
    await page.locator('.room-exhibit[data-artifact-id="qing_imperial_porcelain"]').click();
    assert.equal(await page.evaluate(() => storyStage.lines.length), 0);
    assert.equal(await page.locator('#storyActors').innerText(), '');
    await page.click('#roomTalkBtn');
    await page.waitForFunction(() => document.querySelector('.story-speech:not([hidden])')?.textContent.includes('当前讲的是清宫御用瓷'));
    assert.equal(requests.at(-1).artifact_id, 'qing_imperial_porcelain');
    assert(requests.at(-1).text.includes('清宫御用瓷'));
    assert(!requests.at(-1).history.some((item) => item.text.includes('旧文物台词')));
    await page.fill('#roomQuestion', '继续说分工'); await page.click('#roomSendBtn');
    await page.waitForFunction(() => !visitRoom.busy);
    assert(requests.at(-1).history.some((item) => item.text.includes('当前讲的是清宫御用瓷')));
    await page.click('#storyHistoryBtn');
    assert((await page.locator('#storyDialogue').innerText()).includes('旧文物台词'));
    await page.keyboard.press('Escape');
    await page.fill('#roomQuestion', '迟到回答'); await page.click('#roomSendBtn');
    await page.waitForTimeout(60); await page.click('#roomBrowseBtn');
    await page.locator('.room-exhibit[data-artifact-id="song_ceramic"]').click();
    await page.waitForTimeout(750);
    assert.equal(await page.evaluate(() => storyStage.lines.length), 0);
    assert.equal(await page.locator('#storyActors').innerText(), '');
    await page.click('#roomTalkBtn');
    await page.waitForFunction(() => document.querySelector('.story-speech:not([hidden])')?.textContent.includes('现在讲宋代瓷器'));
    assert.equal(requests.at(-1).artifact_id, 'song_ceramic');
    assert.equal(requests.at(-1).history.length, 0);
    await page.click('#storyCloseBtn');
    const catalog = await page.evaluate(() => galleries.map((g) => ({ id: g.id, guide: palace.world_local_actors[g.id] })));
    for (const gallery of catalog) {
      await page.evaluate((id) => openGallery(id), gallery.id);
      // Re-entering the same room need not replay the arrival automatically.
      await page.evaluate(() => visitRoom.welcome({ replay: true }));
      assert.equal(await page.evaluate(() => storyStage.lines.length), 3);
      await page.click('#storyNextBtn');
      assert.equal(await page.locator(`#storyActors [data-character-id="${gallery.guide}"]`).count(), 1);
      await page.click('#storyNextBtn');
      assert.equal(await page.locator('#storyActors').getAttribute('data-speaker'), gallery.guide);
      assert.equal(await page.locator(`#storyActors [data-character-id="${gallery.guide}"]`).getAttribute('data-motion'), 'bow');
      await page.click('#storyCloseBtn');
    }
    const wave = Buffer.alloc(44 + 16000);
    wave.write('RIFF'); wave.writeUInt32LE(wave.length - 8, 4); wave.write('WAVEfmt ', 8);
    wave.writeUInt32LE(16, 16); wave.writeUInt16LE(1, 20); wave.writeUInt16LE(1, 22);
    wave.writeUInt32LE(16000, 24); wave.writeUInt32LE(32000, 28);
    wave.writeUInt16LE(2, 32); wave.writeUInt16LE(16, 34); wave.write('data', 36); wave.writeUInt32LE(16000, 40);
    await page.route('**/handoff.wav', (route) => route.fulfill({ contentType: 'audio/wav', body: wave }));
    await page.route('**/api/world/tts', (route) => route.fulfill({ json: {
      turns: route.request().postDataJSON().turns.map((turn) => ({ speaker_id: turn.speaker_id, audio_url: '/handoff.wav' })),
    } }));
    await page.evaluate(() => { storyStage.voice = true; openGallery('original_display'); visitRoom.welcome({ replay: true }); });
    await page.waitForFunction(() => document.querySelector('#storyActors').dataset.speaker === 'display_officer'
      && document.querySelector('#storyAudio').currentTime > 0, null, { timeout: 15000 });
    await page.click('#storyCloseBtn');
    assert.deepEqual(errors, []);
    console.log('Room focus passed: new selection clears old speech, talk requests current object, history is retained but scoped, late replies ignored, all nine guides answer their summons and audio hands off automatically.');
  } finally { await browser.close(); }
})().catch((error) => { console.error(error); process.exitCode = 1; });
