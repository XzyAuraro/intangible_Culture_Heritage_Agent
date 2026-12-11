const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const base = process.env.TEST_BASE_URL || 'http://127.0.0.1:8020';
const output = path.resolve('output/immersive-story');
fs.mkdirSync(output, { recursive: true });

function wave() {
  const b = Buffer.alloc(44 + 64000);
  b.write('RIFF'); b.writeUInt32LE(b.length - 8, 4); b.write('WAVEfmt ', 8);
  b.writeUInt32LE(16, 16); b.writeUInt16LE(1, 20); b.writeUInt16LE(1, 22);
  b.writeUInt32LE(16000, 24); b.writeUInt32LE(32000, 28);
  b.writeUInt16LE(2, 32); b.writeUInt16LE(16, 34); b.write('data', 36); b.writeUInt32LE(64000, 40);
  return b;
}

async function cast(page) {
  return page.locator('#storyActors .story-actor').evaluateAll((actors) => actors.map((a) => a.dataset.characterId).sort());
}

async function checkBounds(page, label) {
  const info = await page.evaluate(() => {
    const r = document.querySelector('.story-shell').getBoundingClientRect();
    const bubble = document.querySelector('.story-speech:not([hidden])').getBoundingClientRect();
    const controls = document.querySelector('.story-choice-panel').getBoundingClientRect();
    return { full: r.left === 0 && r.top === 0 && Math.abs(r.width - innerWidth) < 2 && Math.abs(r.height - innerHeight) < 2,
      bubble: bubble.toJSON(), controls: controls.toJSON(), width: innerWidth, height: innerHeight };
  });
  assert(info.full, `${label}: scene is not full viewport`);
  assert(info.bubble.left >= -1 && info.bubble.right <= info.width + 1 && info.bubble.top >= 0,
    `${label}: bubble clipped ${JSON.stringify(info)}`);
  assert(info.bubble.bottom <= info.controls.top, `${label}: bubble covers controls`);
}

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROME_PATH, headless: true });
  const results = [];
  try {
    for (const viewport of [{ width: 1440, height: 900 }, { width: 390, height: 844 }, { width: 320, height: 740 }, { width: 844, height: 390 }]) {
      const label = `${viewport.width}x${viewport.height}`;
      const page = await browser.newPage({ viewport, serviceWorkers: 'block' });
      const errors = [];
      page.on('pageerror', (error) => errors.push(error.message));
      await page.route('**/api/world/tts', async (route) => {
        const turns = route.request().postDataJSON().turns;
        assert(turns.every((turn) => !turn.text.startsWith(`${turn.speaker_id}:`)));
        await new Promise((resolve) => setTimeout(resolve, 350));
        await route.fulfill({ json: { turns: turns.map((turn) => ({ speaker_id: turn.speaker_id, audio_url: '/story-test.wav' })) } }).catch(() => {});
      });
      await page.route('**/story-test.wav', (route) => route.fulfill({ contentType: 'audio/wav', body: wave() }));
      await page.goto(`${base}/?session=immersive-${label}-${Date.now()}`, { waitUntil: 'networkidle' });
      await page.click('#enterBtn');
      await page.waitForSelector('.map-pin');
      await page.evaluate(() => { openGallery('ceramics'); cancelNftReveal(); });
      await page.locator('.room-menu summary').click();
      await page.click('#roomStoryBtn');
      await page.waitForSelector('#storyActors [data-character-id="stackchan"]');
      await page.waitForTimeout(750);
      await checkBounds(page, label);
      assert.deepEqual(await cast(page), ['stackchan', 'visitor']);
      assert.equal(await page.locator('#storyHistory').isVisible(), false);
      await page.screenshot({ path: path.join(output, `${label}-arrival.png`) });
      if (viewport.width === 1440) await page.waitForFunction(() => document.querySelector('#storyActors').dataset.speaker === 'qianlong');
      else await page.click('#storyNextBtn');
      assert.deepEqual(await cast(page), ['qianlong', 'stackchan']);
      assert.equal(await page.locator('#storyActors [data-character-id="qianlong"]').getAttribute('data-motion'), 'curious');
      await page.waitForTimeout(700);
      await checkBounds(page, label);
      await page.screenshot({ path: path.join(output, `${label}-qianlong.png`) });
      await page.click('#storyHistoryBtn');
      assert(await page.locator('#storyDialogue').innerText().then((text) => text.includes('小使者')));
      await page.keyboard.press('Escape');
      assert(await page.locator('#storyOverlay').isVisible());
      assert.equal(await page.locator('#storyHistory').isVisible(), false);
      await page.evaluate(() => document.querySelector('#storyVoiceBtn').click());
      await page.click('#storyNextBtn');
      assert.equal(await page.locator('#storyActors [data-character-id="stackchan"]').getAttribute('data-motion'), 'bow');
      await page.evaluate(async () => chooseStoryOption('arrival', { label: '看清宫御用瓷', next: 'porcelain_choice', artifact_id: 'qing_imperial_porcelain' }));
      assert.deepEqual(await cast(page), ['qianlong', 'tang_ying']);
      assert.equal(await page.locator('#storyActors').getAttribute('data-speaker'), 'qianlong');
      await page.click('#storyNextBtn');
      assert.deepEqual(await cast(page), ['qianlong', 'tang_ying']);
      assert.equal(await page.locator('#storyActors [data-character-id="tang_ying"]').getAttribute('data-motion'), 'bow');
      await page.waitForTimeout(750);
      await checkBounds(page, label);
      await page.screenshot({ path: path.join(output, `${label}-tangying.png`) });
      await page.evaluate(() => document.querySelector('#storyVoiceBtn').click());
      await page.waitForFunction(() => document.querySelector('#storyAudio').currentTime > .05);
      await page.click('#storyPlayBtn');
      assert(await page.locator('#storyAudio').evaluate((a) => a.paused));
      await page.click('#storyPlayBtn');
      await page.waitForFunction(() => !document.querySelector('#storyAudio').paused);
      await page.click('#storyCloseBtn');
      await page.waitForTimeout(700);
      assert(await page.locator('#storyAudio').evaluate((a) => a.paused && !a.getAttribute('src')));
      if (viewport.width === 1440) {
        let failOnce = true;
        await page.route('**/api/world/tts', async (route) => {
          const turns = route.request().postDataJSON().turns;
          const failed = failOnce;
          failOnce = false;
          await route.fulfill({ json: { turns: turns.map((turn) => ({ speaker_id: turn.speaker_id,
            audio_url: failed ? '' : '/story-test.wav' })) } });
        });
        await page.evaluate(() => { openGallery('ceramics'); visitRoom.chapter = true; visitRoom.mode('talk'); renderStoryBeat('arrival'); });
        await page.waitForFunction(() => document.querySelector('#storyTurn').textContent.includes('语音暂不可用'));
        assert((await page.locator('.story-speech:not([hidden])').innerText()).includes('你来得正好'));
        await page.click('#storyReplayBtn');
        await page.waitForFunction(() => document.querySelector('#storyAudio').currentTime > .05);
        await page.route('**/api/world/tts', async (route) => {
          await new Promise((resolve) => setTimeout(resolve, 1200));
          await route.fulfill({ json: { turns: [] } }).catch(() => {});
        });
        await page.evaluate(() => renderStoryBeat('arrival'));
        await page.click('#storyCloseBtn');
        await page.waitForTimeout(1500);
        assert(await page.locator('#storyAudio').evaluate((a) => a.paused && !a.getAttribute('src')));
      }
      assert.equal(errors.length, 0, errors.join('\n'));
      results.push({ viewport: label, fullScreen: true, stagedCast: true, bubbles: true, history: true, audio: true, interruption: true });
      await page.close();
    }
    fs.writeFileSync(path.join(output, 'results.json'), JSON.stringify(results, null, 2));
    console.log(JSON.stringify(results));
  } finally { await browser.close(); }
})().catch((error) => { console.error(error); process.exitCode = 1; });
