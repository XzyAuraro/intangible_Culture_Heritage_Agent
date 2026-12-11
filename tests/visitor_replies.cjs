const assert = require('node:assert/strict');
const fs = require('node:fs');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const base = process.env.TEST_BASE_URL;
fs.mkdirSync('output/visitor-replies', { recursive: true });
(async () => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROME_PATH, headless: true });
  try {
    for (const viewport of [{ width: 1440, height: 900 }, { width: 2544, height: 1336 },
      { width: 390, height: 844 }, { width: 320, height: 740 }, { width: 844, height: 390 }]) {
      const page = await browser.newPage({ viewport, serviceWorkers: 'block' });
      const errors = [], requests = [];
      page.on('pageerror', (error) => errors.push(error.message));
      await page.addInitScript(() => localStorage.setItem('palaceAgentFontScale', '1.4'));
      await page.route('**/api/world/tts', (route) => route.fulfill({ json: { turns: [] } }));
      await page.route('**/api/world/chat/stream', (route) => {
        requests.push(route.request().postDataJSON());
        const data = { speaker_id: 'qianlong', text: '来客的看法，朕听到了。不妨再看一处细节。',
          turns: [{ speaker_id: 'qianlong', to: 'visitor', text: '来客的看法，朕听到了。不妨再看一处细节。' }], source: 'llm', verification: 'unscoped' };
        return route.fulfill({ contentType: 'text/event-stream', body: `event: done\ndata: ${JSON.stringify(data)}\n\n` });
      });
      const session = `visitor-replies-${viewport.width}-${Date.now()}`;
      await page.goto(`${base}/?session=${session}`, { waitUntil: 'networkidle' });
      assert.equal(await page.locator('#storyEntryBtn').count(), 0);
      await page.click('#enterBtn'); await page.click('#wiBeginBtn');
      await page.waitForSelector('#wiWelcome:not([hidden])');
      assert((await page.locator('#wiDialogue').innerText()).includes('连接时空的机器人'));
      for (let step = 0; step < 4; step += 1) await page.click('#wiNextBtn');
      assert.equal(await page.locator('#wiVisitorReplies [data-reply-option]').count(), 3);
      await page.click('#wiVisitorReplies [data-reply-option="custom"]');
      await page.fill('#wiVisitorReplies input', '我更在意它有没有陪伴过某个人。');
      const introBounds = await page.locator('.wi-conversation').boundingBox();
      assert(introBounds.y >= 70 && introBounds.y + introBounds.height <= viewport.height + 1, JSON.stringify({ viewport, introBounds }));
      await page.screenshot({ path: `output/visitor-replies/${viewport.width}-opening-custom.png` });
      await page.locator('#wiVisitorReplies form').evaluate((form) => form.requestSubmit());
      await page.waitForFunction(() => document.getElementById('wiVisitorReplies').hidden);
      assert((await page.locator('#wiDialogue').innerText()).includes('朕听到了'));
      const state = await (await page.request.get(`${base}/api/world/state?session_id=${session}`)).json();
      assert(state.event_log.some((event) => event.type === 'opening_visitor_reply' && event.text === '我更在意它有没有陪伴过某个人。'));
      assert.equal((state.human_book?.entries || []).length, 0);
      await page.click('#wiReturnBtn');
      await page.evaluate(() => {
        openGallery('ceramics'); storyStage.voice = false; visitRoom.mode('talk');
        storyStage.start([{ character_id: 'qianlong', to: 'visitor', text: '看一件器物，你更在意外观还是背后的手艺？' }]);
      });
      assert.equal(requests.length, 0, 'displaying choices must not submit anything');
      assert.equal(await page.locator('#roomVisitorReplies [data-reply-option]').count(), 3);
      await page.waitForTimeout(850);
      const bounds = await page.evaluate(() => {
        const bubble = document.querySelector('.speaking .story-speech').getBoundingClientRect();
        const replies = document.getElementById('roomVisitorReplies').getBoundingClientRect();
        return { bubble: bubble.toJSON(), replies: replies.toJSON(), scene: document.getElementById('storyScene').getBoundingClientRect().toJSON(), overflow: document.documentElement.scrollWidth - innerWidth };
      });
      assert(bounds.overflow <= 1 && bounds.replies.bottom <= viewport.height && bounds.bubble.top >= bounds.scene.top - 1,
        JSON.stringify({ viewport, bounds }));
      await page.screenshot({ path: `output/visitor-replies/${viewport.width}-gallery-options.png` });
      await page.click('#roomVisitorReplies [data-reply-option="1"]');
      await page.waitForFunction(() => !visitRoom.busy);
      assert.equal(requests.length, 1);
      assert.equal(requests[0].target_character_id, 'qianlong');
      assert(requests[0].visitor_reply_to.includes('外观还是背后的手艺'));
      assert(!requests[0].text.startsWith('B'));
      await page.evaluate(() => storyStage.start([{ character_id: 'qianlong', to: 'visitor', text: '你会更在意是否顺手，还是它的外观？' }]));
      await page.click('#roomVisitorReplies [data-reply-option="custom"]');
      assert.equal(await page.evaluate(() => document.activeElement.id), 'roomQuestion');
      await page.fill('#roomQuestion', '');
      await page.click('#roomSendBtn');
      assert.equal(requests.length, 1, 'blank custom reply must not submit');
      await page.fill('#roomQuestion', '我的想法不太一样，我更在意这件东西对人的意义。');
      await page.click('#roomSendBtn');
      await page.waitForFunction(() => !visitRoom.busy);
      assert.equal(requests.length, 2);
      assert.equal(requests[1].text, '我的想法不太一样，我更在意这件东西对人的意义。');
      assert(requests[1].visitor_reply_to.includes('顺手'));
      await page.locator('.room-menu summary').click(); await page.click('#roomStoryBtn');
      await page.evaluate(() => storyStage.present(storyStage.lines.length - 1));
      await page.waitForSelector('#roomVisitorReplies:not([hidden])');
      await page.click('#roomVisitorReplies [data-reply-option="1"]');
      await page.getByRole('button', { name: '继续参观 →', exact: true }).waitFor();
      await page.getByRole('button', { name: '继续参观 →', exact: true }).click();
      await page.getByRole('button', { name: '请唐英讲讲分工', exact: true }).waitFor();
      await page.evaluate(() => {
        storyStage.start([{ character_id: 'qianlong', to: 'visitor', text: '你喜欢哪一种？' }]);
        openGallery('clocks');
      });
      assert(!(await page.locator('#roomVisitorReplies').isVisible()));
      assert.deepEqual(errors, []);
      await page.close();
    }
    console.log('Visitor replies passed: shared entry, robot introduction, optional A/B/C, original custom text, question context, no automatic consent and responsive bounds.');
  } finally { await browser.close(); }
})().catch((error) => { console.error(error); process.exitCode = 1; });
