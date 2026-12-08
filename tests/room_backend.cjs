const assert = require('node:assert/strict');
const fs = require('node:fs');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const base = process.env.TEST_BASE_URL || 'http://127.0.0.1:8020';

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROME_PATH, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, serviceWorkers: 'block' });
    const errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    // Keep the real chat and context endpoints; only audio is a fixture.
    await page.route('**/api/world/tts', (route) => route.fulfill({ json: { turns: [] } }));
    await page.goto(`${base}/?session=backend-${Date.now()}`, { waitUntil: 'networkidle' });
    await page.click('#enterBtn');
    await page.waitForSelector('.map-pin');
    await page.evaluate(async () => {
      storyStage.voice = false;
      const session_id = localStorage.getItem('palaceAgentSessionId');
      await fetch('/api/world/state', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id, actor: {
          character_id: 'qianlong', presence: 'on_site', location_id: 'original_display',
        } }),
      });
      openGallery('ceramics');
    });
    const manufacturing = '\u8fd9\u4e2a\u74f7\u5668\u662f\u4f60\u4eb2\u624b\u70e7\u7684\u5417';
    const checks = [];
    async function ask(target, text) {
      await page.selectOption('#roomTarget', target);
      await page.fill('#roomQuestion', text);
      const pending = page.waitForResponse((response) => response.url().endsWith('/api/world/chat/stream'));
      await page.click('#roomSendBtn');
      const response = await pending;
      assert.equal(response.status(), 200);
      const body = await response.text();
      const block = body.split('\n\n').find((item) => item.startsWith('event: done'));
      assert(block, 'real backend must finish a gallery-level answer');
      const done = JSON.parse(block.split('data: ')[1]);
      await page.waitForFunction(() => !visitRoom.busy);
      assert.equal(await page.locator('#roomQuestion').inputValue(), '');
      assert(!/speaker_not_present|target_not_present/.test(await page.locator('#storyTurn').innerText()));
      return done;
    }
    for (const target of ['qianlong', 'tang_ying']) {
      const done = await ask(target, manufacturing);
      assert.equal(done.speaker_id, target);
      assert.equal(done.delegation, null);
      checks.push({ target, galleryOverview: true, source: done.source });
    }
    const delegated = await ask('qianlong', '\u8bf7\u8bb2\u89e3\u74f7\u5668\u7684\u70e7\u9020\u5de5\u827a');
    assert.equal(delegated.delegation.speaker_id, 'qianlong');
    assert.equal(delegated.speaker_id, 'tang_ying');
    const catalog = await page.evaluate(() => galleries.map((g) => ({ id: g.id, guide: palace.world_local_actors[g.id] })));
    for (const gallery of catalog) {
      await page.evaluate((id) => openGallery(id), gallery.id);
      const done = await ask(gallery.guide, '\u8bf7\u4ecb\u7ecd\u672c\u9986\u7684\u91cd\u70b9');
      assert.equal(done.speaker_id, gallery.guide);
      const state = await page.evaluate(async () => (
        await fetch(`/api/web/state?session_id=${localStorage.getItem('palaceAgentSessionId')}`)
      ).json());
      assert.equal(state.gallery_id, gallery.id);
      assert.equal(state.artifact_id, null);
    }
    fs.mkdirSync('output/room-backend', { recursive: true });
    await page.screenshot({ path: 'output/room-backend/real-backend.png' });
    assert.deepEqual(errors, []);
    console.log(JSON.stringify({ status: 'passed', realBackend: true, galleries: catalog.length, checks }));
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error); process.exitCode = 1; });
