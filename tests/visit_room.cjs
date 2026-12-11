const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const base = process.env.TEST_BASE_URL || 'http://127.0.0.1:8020';
const output = path.resolve('output/visit-room');
fs.mkdirSync(output, { recursive: true });
function wav() {
  const b = Buffer.alloc(44 + 32000); b.write('RIFF'); b.writeUInt32LE(b.length - 8, 4); b.write('WAVEfmt ', 8);
  b.writeUInt32LE(16, 16); b.writeUInt16LE(1, 20); b.writeUInt16LE(1, 22); b.writeUInt32LE(16000, 24);
  b.writeUInt32LE(32000, 28); b.writeUInt16LE(2, 32); b.writeUInt16LE(16, 34); b.write('data', 36); b.writeUInt32LE(32000, 40); return b;
}
async function run() {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROME_PATH, headless: true });
  const results = [];
  try {
    for (const viewport of [{ width: 1440, height: 1000 }, { width: 1024, height: 768 }, { width: 390, height: 844 }, { width: 320, height: 740 }]) {
      const label = `${viewport.width}x${viewport.height}`;
      const page = await browser.newPage({ viewport, serviceWorkers: 'block' });
      const errors = []; const requests = []; let giftVoiceUnavailable = false;
      page.on('pageerror', (error) => errors.push(error.message));
      await page.addInitScript(() => {
        window.SpeechRecognition = class {
          start() { this.timer = setTimeout(() => { this.onresult?.({ results: [[{ transcript: '这件瓷器是什么材料？' }]] }); this.onend?.(); }, 70); }
          stop() { this.onend?.(); }
          abort() { clearTimeout(this.timer); }
        };
      });
      await page.route('**/api/world/tts', (route) => {
        const turns = route.request().postDataJSON().turns;
        assert(turns.every((turn) => turn.speaker_id !== 'visitor'));
        assert(turns.length <= 4 && turns.every((turn) => !/^(唐英|乾隆皇帝|宋人鉴赏者)[：:]/.test(turn.text)));
        return route.fulfill({ json: { status: 'ready', turns: turns.map((turn) => ({ speaker_id: turn.speaker_id,
          audio_url: giftVoiceUnavailable && turn.text.includes('赠你这位未来来客') ? '' : '/room-fixture.wav' })) } });
      });
      await page.route('**/room-fixture.wav', (route) => route.fulfill({ contentType: 'audio/wav', body: wav() }));
      await page.route('**/api/world/chat/stream', async (route) => {
        const body = route.request().postDataJSON(); requests.push(body);
        if (body.text.includes('故障')) return route.fulfill({ status: 503, json: { detail: '暂时无法回答，请稍后重试。' } });
        if (body.text.includes('慢回答')) await new Promise((resolve) => setTimeout(resolve, 800));
        const delegation = body.target_character_id === 'qianlong' && body.reply_style !== 'perspective' && body.text.includes('烧造')
          ? { speaker_id: 'qianlong', text: '唐英，你向来客说明其中的门道。' } : null;
        const speaker = delegation ? 'tang_ying' : body.target_character_id || 'tang_ying';
        const text = body.text.includes('慢回答') ? '过期回答，不应再出现在舞台。' : speaker === 'qianlong' ? '朕看重器形与陈设相宜，也想听听来客的眼光。' : '先看胎、釉和彩绘。御窑需要不同工种协作，督陶不等于一人亲手制器。';
        const data = { speaker_id: speaker, text, delegation, source: 'llm', contexts: [], scene_actions: [
          { action: 'clarify', target: 'stackchan', label: '没听懂，换简单点' },
          { action: 'answer', target: 'tang_ying', label: '只听本馆讲解者' },
          { action: 'invite_observe', target: 'tang_ying', label: '观察一处细节' },
        ] };
        if (body.text.includes('接话演示')) data.turns = [
          { speaker_id: 'tang_ying', text: '先看胎釉，再看器形。', to: 'visitor' },
          { speaker_id: 'qianlong', text: '朕也想听听来客看中了哪处。', to: 'tang_ying', kind: 'interjection' },
          { speaker_id: 'tang_ying', text: '接着看各个工种如何相互配合。', to: 'visitor', kind: 'continuation' },
        ];
        const event = (name, value) => `event: ${name}\ndata: ${JSON.stringify(value)}\n\n`;
        const stream = event('meta', data) + event('token', { text }) + (body.text.includes('中断') ? '' : event('done', data));
        await route.fulfill({ contentType: 'text/event-stream', body: stream }).catch(() => {});
      });
      await page.goto(`${base}/?session=room-test-${label}-${Date.now()}`, { waitUntil: 'networkidle' });
      await page.click('#enterBtn'); await page.waitForSelector('.map-pin');
      assert.equal(await page.locator('.map-pin').count(), 9);
      assert.equal(await page.locator('#worldDock').isVisible(), false);
      await page.evaluate(() => worldIntro.skip());
      await page.locator('.map-pin').filter({ hasText: '陶瓷馆' }).click();
      await page.waitForSelector('#storyOverlay.visit-room.active');
      await page.waitForFunction(() => document.querySelector('#storyTitle').textContent === '陶瓷馆');
      await page.click('#roomBrowseBtn');
      assert.equal(await page.locator('.room-exhibit').count(), 3);
      await page.waitForFunction(() => [...document.querySelectorAll('.room-exhibit .room-media')].every((image) => getComputedStyle(image).backgroundImage.includes('assets/')));
      await page.evaluate(async () => {
        const elements = [...document.querySelectorAll('.room-exhibit .room-media'), document.querySelector('#storyScene')];
        await Promise.all(elements.map(async (element) => {
          const url = getComputedStyle(element).backgroundImage.match(/url\(["']?(.*?)["']?\)/)?.[1];
          if (!url) return;
          const image = new Image(); image.src = url; await image.decode();
        }));
      });
      await page.waitForTimeout(100);
      assert.equal(await page.locator('#worldAskOverlay').isVisible(), false);
      await page.screenshot({ path: path.join(output, `${label}-collection.png`) });
      await page.locator('.room-exhibit[data-artifact-id="qing_imperial_porcelain"]').click();
      assert.equal(await page.locator('#roomObjectTitle').innerText(), '清宫御用瓷');
      await page.waitForFunction(async () => {
        const session = localStorage.getItem('palaceAgentSessionId');
        const state = await (await fetch(`/api/web/state?session_id=${session}`)).json();
        return state.artifact_id === 'qing_imperial_porcelain';
      });
      await page.click('#roomInfoBtn');
      await page.waitForSelector('#roomInspector:not([hidden])');
      assert((await page.locator('#roomInspectorTitle').innerText()).includes('清宫御用瓷'));
      await page.click('[data-evidence-layer="documented"]');
      assert((await page.locator('#roomEvidenceMount').innerText()).includes('资料'));
      assert(await page.locator('#roomInspectorSources a').count() > 0);
      await page.keyboard.press('Escape');
      assert.equal(await page.locator('#roomInspector').isVisible(), false);
      assert(await page.locator('#storyOverlay').isVisible());
      await page.fill('#roomQuestion', '这件瓷器是怎样烧造的？'); await page.click('#roomSendBtn');
      await page.waitForFunction(() => document.querySelector('#storyActors').dataset.speaker === 'tang_ying' && document.querySelector('.story-speech:not([hidden])').textContent.includes('督陶'));
      assert.equal(requests.at(-1).artifact_id, 'qing_imperial_porcelain');
      assert.equal(requests.at(-1).history.filter((line) => line.text === '这件瓷器是怎样烧造的？').length, 0);
      assert.equal(await page.locator('#roomSceneActions .story-tool').count(), 1);
      await page.locator('.room-menu summary').click();
      await page.click('#roomSimpleBtn');
      await page.waitForFunction(() => document.querySelector('#storyActors').dataset.speaker === 'stackchan');
      assert.equal(requests.at(-1).target_character_id, 'stackchan');
      assert.equal(requests.at(-1).ensemble, false);
      assert(requests.at(-1).text.includes('没听懂'));
      assert.equal(requests.at(-1).artifact_id, 'qing_imperial_porcelain');
      await page.waitForTimeout(700);
      await page.screenshot({ path: path.join(output, `${label}-conversation.png`) });
      const layout = await page.evaluate(() => {
        const r = document.querySelector('.story-shell').getBoundingClientRect();
        const b = document.querySelector('.story-speech:not([hidden])').getBoundingClientRect();
        return { full: r.width === innerWidth && r.height === innerHeight, overflow: document.documentElement.scrollWidth - innerWidth,
          bubbleInside: b.left >= 0 && b.right <= innerWidth && b.top >= 0, footer: document.querySelector('.story-choice-panel').getBoundingClientRect().top, bottom: b.bottom,
          actors: [...document.querySelectorAll('#storyActors .story-actor')].map((a) => a.getBoundingClientRect().toJSON()),
          scene: document.querySelector('#storyScene').getBoundingClientRect().toJSON() };
      });
      assert(layout.full && layout.overflow <= 1 && layout.bubbleInside && layout.bottom <= layout.footer, `${label}: ${JSON.stringify(layout)}`);
      for (const id of ['roomQuestion', 'roomSendBtn', 'roomBrowseBtn', 'roomInfoBtn']) {
        assert(await page.locator(`#${id}`).evaluate((el) => { const r = el.getBoundingClientRect(); const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2); return hit === el || el.contains(hit); }), `${label}: ${id} covered`);
      }
      await page.selectOption('#roomTarget', 'qianlong'); await page.fill('#roomQuestion', '请说说烧造工艺'); await page.click('#roomSendBtn');
      await page.waitForFunction(() => document.querySelector('#storyActors').dataset.speaker === 'qianlong');
      await page.waitForFunction(() => document.querySelector('#storyActors').dataset.speaker === 'tang_ying');
      await page.click('#storyHistoryBtn'); assert((await page.locator('#storyDialogue').innerText()).includes('唐英，你向来客'));
      await page.keyboard.press('Escape');
      await page.click('#roomBrowseBtn');
      await page.locator('.room-exhibit[data-artifact-id="song_ceramic"]').click();
      await page.selectOption('#roomTarget', '');
      await page.fill('#roomQuestion', '慢回答'); await page.click('#roomSendBtn');
      await page.click('#roomBrowseBtn');
      await page.locator('.room-exhibit[data-artifact-id="qing_imperial_porcelain"]').click();
      await page.waitForTimeout(1000);
      assert.equal(await page.locator('#roomObjectTitle').innerText(), '清宫御用瓷');
      assert(!(await page.locator('#storyDialogue').innerText()).includes('过期回答'));
      await page.locator('.room-exhibit[data-artifact-id="song_ceramic"]').click();
      await page.fill('#roomQuestion', '接话演示'); await page.click('#roomSendBtn');
      await page.waitForFunction(() => document.querySelector('#storyActors').dataset.speaker === 'qianlong');
      assert.equal(await page.locator('#storyActors .story-actor').count(), 2);
      await page.waitForFunction(() => document.querySelector('#storyActors').dataset.speaker === 'tang_ying'
        && document.querySelector('.story-speech:not([hidden])').textContent.includes('接着看'));
      assert.equal(requests.at(-1).ensemble, true);
      await page.click('#storyHistoryBtn');
      assert((await page.locator('#storyDialogue').innerText()).includes('朕也想听听来客'));
      assert(!(await page.locator('#storyDialogue').innerText()).includes('宋人鉴赏者'));
      await page.keyboard.press('Escape');
      await page.click('#roomBrowseBtn');
      await page.locator('.room-exhibit[data-artifact-id="qing_imperial_porcelain"]').click();
      const beforeMic = requests.length; await page.click('#roomMicBtn');
      await page.waitForFunction(() => document.querySelector('#roomQuestion').value.includes('是什么材料'));
      assert.equal(requests.length, beforeMic);
      await page.fill('#roomQuestion', '故障测试'); await page.click('#roomSendBtn');
      await page.waitForFunction(() => document.querySelector('#roomQuestion').value === '故障测试');
      assert((await page.locator('#storyTurn').innerText()).includes('暂时无法回答'));
      assert.equal(await page.locator('#nftOverlay').isVisible(), false);
      await page.click('#roomGiftBtn');
      assert.equal(await page.locator('#storyActors').getAttribute('data-speaker'), 'qianlong');
      await page.waitForFunction(() => {
        const bubble = document.querySelector('.story-speech:not([hidden])');
        return bubble && !bubble.classList.contains('speech-awaiting-voice')
          && bubble.textContent.includes('赠你这位未来来客');
      });
      await page.waitForSelector('#nftOverlay.active');
      assert.equal(await page.locator('#nftTitle').innerText(), '清宫御用瓷');
      assert((await page.locator('#nftPersona').innerText()).includes('乾隆皇帝'));
      assert((await page.locator('#nftGiftMessage').innerText()).includes('陶瓷馆'));
      assert.equal(await page.locator('#nftGlyph').getAttribute('data-sprite-index'), '11');
      const giftEdition = await page.locator('#nftEdition').innerText();
      if (viewport.width === 1440) {
        await page.screenshot({ path: path.join(output, `${label}-gift.png`) });
        const [download] = await Promise.all([page.waitForEvent('download'), page.click('#saveNfBtn')]);
        assert(download.suggestedFilename().startsWith('乾隆赠礼-'));
        await download.saveAs(path.join(output, 'gallery-gift.png'));
      }
      await page.click('#nftCloseBtn');
      assert.equal(await page.locator('#roomGiftBtn').innerText(), '查看赠礼');
      await page.click('#roomGiftBtn'); await page.waitForSelector('#nftOverlay.active');
      assert.equal(await page.locator('#nftEdition').innerText(), giftEdition);
      await page.click('#nftCloseBtn');
      await page.waitForFunction(async () => {
        const session = localStorage.getItem('palaceAgentSessionId');
        const state = await (await fetch(`/api/web/state?session_id=${session}`)).json();
        return state.artifact_id === 'qing_imperial_porcelain';
      });
      await page.click('#storyCloseBtn'); await page.waitForSelector('#mapScreen.active');
      assert.equal(await page.locator('#storyOverlay').isVisible(), false);
      const catalog = await page.evaluate(async () => (await fetch('/api/palace')).json());
      for (const gallery of catalog.galleries) {
        await page.evaluate((id) => openGallery(id), gallery.id); await page.click('#roomBrowseBtn');
        assert.equal(await page.locator('#storyTitle').innerText(), gallery.name);
        assert.equal(await page.locator('.room-exhibit').count(), 3);
        await page.waitForFunction(async (id) => {
          const session = localStorage.getItem('palaceAgentSessionId');
          const state = await (await fetch(`/api/web/state?session_id=${session}`)).json();
          return state.gallery_id === id && state.artifact_id === null;
        }, gallery.id);
        await page.click('#roomGiftBtn');
        if (!(await page.locator('#nftOverlay').isVisible())) await page.click('#roomGiftBtn');
        await page.waitForSelector('#nftOverlay.active');
        assert((await page.locator('#nftGallery').innerText()).includes(gallery.name));
        await page.click('#nftCloseBtn');
        await page.click('#storyCloseBtn');
      }
      if (viewport.width === 1440) {
        await page.evaluate(() => openGallery('ceramics')); await page.click('#roomBrowseBtn');
        await page.locator('.room-menu summary').click(); await page.click('#roomCardBtn');
        await page.waitForSelector('#nftOverlay.active');
        assert.equal(await page.locator('#nftEdition').innerText(), giftEdition);
        const [download] = await Promise.all([page.waitForEvent('download'), page.click('#saveNfBtn')]);
        assert(download.suggestedFilename().endsWith('.png'));
        await page.click('#nftCloseBtn');
        await page.locator('.room-menu summary').click(); await page.click('#roomStoryBtn');
        await page.waitForFunction(() => document.querySelector('#storyOverlay').dataset.chapter === 'true');
        assert(await page.locator('#storyChoices .story-choice').count() > 0);
        await page.goto(`${base}/?session=gift-failure-${Date.now()}`, { waitUntil: 'networkidle' });
        await page.click('#enterBtn');
        if (await page.locator('#resumeDialogOverlay').isVisible()) await page.click('#resumeYesBtn');
        await page.waitForSelector('.map-pin');
        await page.evaluate(() => openGallery('clocks')); await page.click('#roomBrowseBtn');
        assert.equal(await page.locator('#roomGiftBtn').innerText(), '本馆留念');
        giftVoiceUnavailable = true;
        await page.click('#roomGiftBtn');
        await page.waitForFunction(() => document.querySelector('#storyTurn').textContent.includes('语音暂不可用'));
        assert.equal(await page.locator('#nftOverlay').isVisible(), false);
        await page.click('#roomGiftBtn'); await page.waitForSelector('#nftOverlay.active');
        const savedEdition = await page.locator('#nftEdition').innerText();
        await page.waitForFunction(async () => {
          const session = localStorage.getItem('palaceAgentSessionId');
          const state = await (await fetch(`/api/world/state?session_id=${session}`)).json();
          return state.cards.length === 1;
        });
        await page.reload({ waitUntil: 'networkidle' });
        await page.click('#enterBtn');
        if (await page.locator('#resumeDialogOverlay').isVisible()) await page.click('#resumeYesBtn');
        await page.waitForSelector('.map-pin');
        await page.evaluate(() => openGallery('clocks')); await page.click('#roomBrowseBtn');
        assert.equal(await page.locator('#roomGiftBtn').innerText(), '查看赠礼');
        await page.click('#roomGiftBtn'); await page.waitForSelector('#nftOverlay.active');
        assert.equal(await page.locator('#nftEdition').innerText(), savedEdition);
        await page.click('#nftCloseBtn'); await page.click('#storyCloseBtn');
        giftVoiceUnavailable = false;
        await page.evaluate(() => openGallery('architecture')); await page.click('#roomBrowseBtn');
        await page.click('#roomGiftBtn'); await page.click('#storyCloseBtn');
        await page.waitForTimeout(1300);
        assert.equal(await page.locator('#nftOverlay').isVisible(), false);
        assert(await page.locator('#mapScreen').isVisible());
      }
      assert.equal(errors.length, 0, errors.join('\n')); results.push({ viewport: label, galleries: 9, unifiedRoom: true, roles: true, history: true, evidence: true, microphone: true, staleReply: true, galleryGifts: true });
      await page.close();
    }
    fs.writeFileSync(path.join(output, 'results.json'), JSON.stringify(results, null, 2)); console.log(JSON.stringify(results));
  } finally { await browser.close(); }
}
run().catch((error) => { console.error(error); process.exitCode = 1; });
