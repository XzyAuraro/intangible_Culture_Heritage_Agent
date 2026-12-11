const assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const fs = require('node:fs');
const base = process.env.TEST_BASE_URL;
fs.mkdirSync('output/liuguang', { recursive: true });

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROME_PATH, headless: true });
  try {
    for (const viewport of [{ width: 1440, height: 900 }, { width: 390, height: 844 }]) {
      const page = await browser.newPage({ viewport, serviceWorkers: 'block' });
      const errors = [];
      page.on('pageerror', (error) => errors.push(error.message));
      await page.route('**/api/world/tts', (route) => route.fulfill({ json: { turns: [] } }));
      const session = `chapter-${viewport.width}-${Date.now()}`;
      await page.goto(`${base}/?session=${session}`, { waitUntil: 'networkidle' });
      await page.waitForSelector('.map-pin', { state: 'attached' });
      await page.evaluate(() => { showScreen('mapScreen'); openGallery('ceramics'); });
      await page.locator('.room-menu summary').click(); await page.click('#roomStoryBtn');
      await page.waitForSelector('#storyOverlay.active');
      await page.click('#storyVoiceBtn');
      await page.getByRole('button', { name: '我更好奇它怎样做成', exact: true }).click();
      await page.getByRole('button', { name: '请唐英讲讲分工', exact: true }).click();
      await page.getByRole('button', { name: '听两位把话说开', exact: true }).click();
      await page.screenshot({ path: `output/liuguang/${viewport.width}-debate.png` });
      await page.getByRole('button', { name: '听听唐先生想问什么', exact: true }).click();
      await page.getByRole('button', { name: '讲讲我的日常用杯', exact: true }).click();
      const words = '我每天用一个白色马克杯，只在意握着舒服，不知道是谁做的。';
      await page.fill('#storyVisitorReply', words);
      await page.getByRole('button', { name: '告诉唐先生', exact: false }).click();
      await page.waitForSelector('.human-letter-draft');
      assert.equal(await page.locator('.human-letter-draft p').innerText(), words);
      let state = await (await page.request.get(`${base}/api/world/state?session_id=${session}`)).json();
      assert.equal(state.human_book.entries.length, 0, 'draft was saved without consent');
      assert.equal(state.story_progress['ceramics-chapter'], 'reply_received');
      await page.screenshot({ path: `output/liuguang/${viewport.width}-letter-draft.png` });
      await page.getByRole('button', { name: '修改原话', exact: true }).click();
      assert.equal(await page.locator('#storyVisitorReply').inputValue(), words);
      await page.getByRole('button', { name: '告诉唐先生', exact: false }).click();
      await page.waitForSelector('.human-letter-draft');
      await page.getByRole('button', { name: '确认留在《人间书》', exact: true }).click();
      await page.getByRole('button', { name: '收下今日赠笺', exact: true }).waitFor();
      state = await (await page.request.get(`${base}/api/world/state?session_id=${session}`)).json();
      assert.equal(state.human_book.entries[0].text, words);
      await page.getByRole('button', { name: '收下今日赠笺', exact: true }).click();
      await page.waitForSelector('#nftOverlay.active');
      await page.screenshot({ path: `output/liuguang/${viewport.width}-keepsake.png` });
      await page.click('#nftCloseBtn');
      await page.locator('.room-menu summary').click();
      await page.click('#roomMemoryBookBtn');
      await page.waitForSelector('#worldLifeOverlay.active');
      assert.equal(await page.locator('.memory-entry[data-type="human_letter"] p').innerText(), words);
      await page.keyboard.press('Escape');
      assert(!(await page.locator('#worldLifeOverlay').isVisible()));
      assert(await page.locator('#storyOverlay').isVisible());
      await page.reload({ waitUntil: 'networkidle' });
      await page.waitForSelector('.map-pin', { state: 'attached' });
      await page.evaluate(() => { showScreen('mapScreen'); openGallery('ceramics'); });
      await page.locator('.room-menu summary').click(); await page.click('#roomStoryBtn');
      await page.locator('.room-menu summary').click(); await page.click('#roomMemoryBookBtn');
      assert.equal(await page.locator('.memory-entry[data-type="human_letter"] p').innerText(), words);
      assert.deepEqual(errors, []);
      await page.close();
    }
    console.log('Ceramics loop passed: invitation, debate, actual visitor reply, explicit consent, keepsake, reload persistence.');
  } finally { await browser.close(); }
})().catch((error) => { console.error(error); process.exitCode = 1; });
