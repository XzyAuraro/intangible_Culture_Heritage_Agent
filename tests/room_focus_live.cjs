/* Optional real-model verification. TTS is stubbed; no hardware calls are made. */
const assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const base = process.env.TEST_BASE_URL || 'http://127.0.0.1:8020';
(async () => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROME_PATH, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, serviceWorkers: 'block' });
    await page.route('**/api/world/tts', (route) => route.fulfill({ json: { turns: [] } }));
    await page.goto(`${base}/?session=focus-live-${Date.now()}`, { waitUntil: 'networkidle' });
    await page.click('#enterBtn'); await page.waitForSelector('.map-pin');
    await page.evaluate(() => { storyStage.voice = false; openGallery('ceramics'); });
    const oldId = await page.evaluate(() => visitRoom.gallery.artifacts[0].id);
    const answers = [];
    for (const id of [oldId, 'qing_imperial_porcelain']) {
      await page.click('#roomBrowseBtn'); await page.locator(`.room-exhibit[data-artifact-id="${id}"]`).click();
      const responsePromise = page.waitForResponse((response) => response.url().endsWith('/api/world/chat/stream'));
      await page.click('#roomTalkBtn');
      const response = await responsePromise;
      const raw = await response.text();
      const event = raw.split('\n\n').find((block) => block.startsWith('event: done'));
      assert(event, 'Model answer did not finish');
      const data = JSON.parse(event.split('\n').find((line) => line.startsWith('data:')).slice(5));
      assert(['llm', 'grounded'].includes(data.source)); assert.equal(data.speaker_id, 'tang_ying');
      await page.waitForFunction(() => !visitRoom.busy);
      assert.equal(await page.locator('#roomObjectTitle').innerText(), id === oldId ? '新石器时代陶器' : '清宫御用瓷');
      if (id === 'qing_imperial_porcelain') {
        assert(/御用|御窑|宫廷|清宫/.test(data.text));
        assert(!data.text.startsWith('您瞧这新石器'));
        assert(!data.text.includes('大清乾隆年制'));
        const payload = response.request().postDataJSON();
        assert.equal(payload.artifact_id, id); assert.equal(payload.history.length, 0);
      }
      answers.push({ artifact_id: id, text: data.text, source: data.source });
    }
    console.log(JSON.stringify(answers));
    await page.click('#storyCloseBtn');
  } finally { await browser.close(); }
})().catch((error) => { console.error(error); process.exitCode = 1; });
