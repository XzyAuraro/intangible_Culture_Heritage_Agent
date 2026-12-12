const assert = require('node:assert/strict');
const fs = require('node:fs');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const base = process.env.TEST_BASE_URL || 'http://127.0.0.1:8020';

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROME_PATH, headless: true });
  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, serviceWorkers: 'block' });
    const page = await context.newPage();
    const session = 'public-demo';
    const errors = [];
    let localVoices = 0;
    page.on('pageerror', (error) => errors.push(error.message));
    await page.route('**/api/world/tts', (route) => {
      localVoices += 1;
      return route.fulfill({ json: { turns: [] } });
    });
    await page.goto(base, { waitUntil: 'networkidle' });
    await page.click('#stackchanEnterBtn');
    await page.waitForFunction(id => typeof sessionId !== 'undefined' && sessionId === id && document.body.dataset.screen === 'mapScreen', session);
    await page.waitForFunction(() => window.worldIntro?.isOpen());
    await page.click('#wiBeginBtn');
    await page.waitForFunction(() => worldIntro.phase === 'welcome');
    assert.match(await page.locator('#wiDialogue').innerText(), /连接时空/);
    assert.equal(localVoices, 0);
    assert.equal(new URL(page.url()).search, '');
    assert.equal(await page.locator('#storyVoiceBtn').isEnabled(), false);
    const ordinary = await page.context().newPage();
    await ordinary.goto(base, { waitUntil: 'domcontentloaded' });
    await ordinary.waitForFunction(() => typeof sessionId !== 'undefined');
    assert.notEqual(await ordinary.evaluate(() => sessionId), session);
    const first = await speak('小智，带我参观故宫吧');
    assert.equal(first.scene_action, 'opening');
    try {
      await page.waitForFunction(() => worldIntro.phase === 'welcome' && worldIntro.deviceLines?.length, null, { timeout: 12000 });
    } catch (error) {
      const state = await (await page.request.get(`${base}/api/stackchan/state?session_id=${session}`)).json();
      throw new Error(`Opening did not display: ${JSON.stringify({ active: state.active, action: state.scene_action, errors })}`, { cause: error });
    }
    await speak('带我参观陶瓷馆');
    await page.waitForFunction(() => visitRoom.active && visitRoom.gallery.id === 'ceramics');
    assert.equal(await ordinary.evaluate(() => visitRoom.active || worldIntro.isOpen()), false);
    await ordinary.close();
    await page.waitForFunction(async (sessionId) => {
      const response = await fetch(`/api/web/state?session_id=${encodeURIComponent(sessionId)}`);
      const state = await response.json();
      return state.active && state.gallery_id === 'ceramics';
    }, session);
    const before = localVoices;
    const response = await page.request.post(`${base}/api/stackchan/guide`, {
      headers: { 'X-Device-Token': 'browser-hardware-fixture' },
      data: { session_id: session, text: 'Explain the current gallery', target_character_id: 'tang_ying' },
    });
    assert.equal(response.status(), 200, await response.text());
    const turn = await response.json();
    await page.waitForFunction((eventId) => visitRoom.deviceTurn?.event_id === eventId, turn.event_id, { timeout: 10000 });
    assert.equal(await page.locator('#storyOverlay').getAttribute('data-room-source'), 'stackchan');
    assert.equal(await page.evaluate(() => visitRoom.artifact), null);
    const pages = await page.evaluate(() => visitRoom.devicePages.map(p => p.text));
    assert.equal(pages.join(''), turn.turns.map(t => t.text).join(''));
    assert.equal(await page.locator('.story-actor.speaking .story-speech p').textContent(), pages[0]);
    assert.equal(localVoices, before, 'device dialogue must not request browser speech');
    const line = turn.turns[0];
    const ack = await page.request.post(`${base}/api/stackchan/playback-ack`, {
      headers: { 'X-Device-Token': 'browser-hardware-fixture' },
      data: { session_id: session, event_id: turn.event_id, line_id: line.delivery_id, status: 'started' },
    });
    assert.equal(ack.status(), 200);
    await page.waitForFunction(() => document.querySelector('#storyTurn').textContent.includes('StackChan 正在播放'), null, { timeout: 10000 });
    const state = await (await page.request.get(`${base}/api/world/state?session_id=${session}`)).json();
    assert(state.memory_events.some((event) => event.type === 'answer_given' && event.status === 'started'));
    fs.mkdirSync('output/stackchan-room', { recursive: true });
    await page.screenshot({ path: 'output/stackchan-room/device-speaking.png' });
    const interrupted = page.waitForResponse((reply) => {
      if (!reply.url().includes('/api/world/state') || reply.request().method() !== 'POST') return false;
      return reply.request().postDataJSON()?.playback?.status === 'interrupted' && reply.ok();
    });
    await page.click('#storyCloseBtn');
    await interrupted;
    const commands = await (await page.request.get(`${base}/api/stackchan/commands?session_id=${session}`, {
      headers: { 'X-Device-Token': 'browser-hardware-fixture' },
    })).json();
    assert.equal(commands.command, 'stop');
    assert.equal(commands.turns.length, 0);
    async function speak(text) {
      const res = await page.request.post(`${base}/api/stackchan/guide`, {
        headers: { 'X-Device-Token': 'browser-hardware-fixture' },
        data: { session_id: session, text },
      });
      assert.equal(res.status(), 200, await res.text());
      return res.json();
    }
    const voices = localVoices;
    const opening = await speak('带我参观故宫');
    await page.waitForFunction(() => worldIntro.phase === 'welcome' && worldIntro.deviceLines?.length);
    assert.match(await page.locator('#wiDialogue').innerText(), /连接时空/);
    assert.match(opening.speech_text, /想从哪一馆看起/);
    const count = await page.evaluate(() => worldIntro.deviceLines.length);
    for (let index = 1; index < count; index++) await page.locator('#wiNextBtn').click();
    assert.equal(await page.evaluate(() => worldIntro.meeting), true);
    assert.match(await page.locator('#wiDialogue').innerText(), /想从哪一馆看起/);
    await speak('雕塑馆');
    await page.waitForFunction(() => !worldIntro.isOpen());
    await page.waitForFunction(() => visitRoom.active && visitRoom.gallery.id === 'sculpture');
    await page.waitForFunction(() => storyStage.root.dataset.speaker === 'sculptor');
    const guest = await speak('能不能叫唐英来讲');
    await page.waitForFunction(id => visitRoom.deviceTurn?.event_id === id, guest.event_id);
    await page.waitForFunction(() => storyStage.root.dataset.speaker === 'tang_ying');
    await page.waitForFunction(() => storyStage.root.dataset.speaker === 'sculptor');
    assert.equal(await page.locator('#roomTarget').inputValue(), 'sculptor');
    assert.equal(localVoices, voices, 'MCP sequence stays silent in browser');
    const destination = await speak('我想去钟表馆');
    await page.waitForFunction(() => visitRoom.gallery.id === 'clocks');
    await page.waitForFunction(() => storyStage.root.dataset.speaker === 'clockmaker');
    const synced = await (await page.request.get(`${base}/api/stackchan/state?session_id=${session}`)).json();
    assert.equal(synced.event_id, destination.event_id);
    assert.equal(synced.active, true);
    const location = await speak('StackChan，我们现在在哪个馆？');
    assert.equal(location.speech_text, '我们现在在钟表馆。');
    await page.waitForFunction(id => visitRoom.deviceTurn?.event_id === id, location.event_id);
    assert.equal(await page.locator('#storyActors').getAttribute('data-speaker'), 'stackchan');
    assert.equal(await page.locator('#roomTarget').inputValue(), 'clockmaker');
    const guide = await speak('请钟表馆的讲解人员来');
    await page.waitForFunction(id => visitRoom.deviceTurn?.event_id === id, guide.event_id);
    assert.equal(guide.character_id, 'clockmaker');
    await page.setViewportSize({ width: 1272, height: 668 });
    await page.evaluate(() => {
      visitRoom.cancel();
      visitRoom.artifact = visitRoom.gallery.artifacts[0];
      visitRoom.object();
      const line = { character_id: 'qianlong', to: 'visitor', text: '朕看金银器，先看它与哪些器物成组。'.repeat(12) + '你怎么看？' };
      visitRoom.showVisitorReply(line);
      storyStage.render(line);
    });
    const bubble = page.locator('.story-actor.speaking .story-speech');
    const pager = bubble.locator('.story-speech-pages');
    await pager.locator('button:last-child').click({ timeout: 4000 });
    assert.match(await pager.innerText(), /2\s*\//);
    await pager.locator('button:first-child').click();
    assert.match(await pager.innerText(), /1\s*\//);
    await page.screenshot({ path: 'output/stackchan-room/pager.png', animations: 'disabled' });
    const box = await bubble.boundingBox();
    assert.ok((await page.locator('#roomObjectImage').boundingBox()).y >= box.y + box.height);
    const manual = await page.evaluate(async () => {
      openGallery('ceramics');
      await webStateSync;
      return { gallery: visitRoom.gallery.id, voice: storyStage.voiceEnabled };
    });
    assert.deepEqual(manual, { gallery: 'ceramics', voice: false });
    assert.equal(localVoices, voices, 'manual gallery entry in the paired channel must stay silent');
    await page.evaluate(() => showScreen('gateScreen'));
    await page.click('#enterBtn');
    await page.waitForFunction(id => typeof sessionId !== 'undefined' && sessionId !== id && browserVoiceAllowed() && document.body.dataset.screen === 'mapScreen', session);
    assert.equal(new URL(page.url()).search, '');
    assert.deepEqual(errors, []);
    console.log(JSON.stringify({ status: 'passed', backend: 'real', hardware: 'simulated', noDuplicateBrowserVoice: true, playbackReceipt: true, stopRequest: true }));
  } finally { await browser.close(); }
})().catch((error) => { console.error(error); process.exitCode = 1; });
