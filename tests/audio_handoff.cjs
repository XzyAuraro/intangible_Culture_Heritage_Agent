const assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const base = process.env.TEST_BASE_URL;
function wave() {
  const b = Buffer.alloc(44 + 640000);
  b.write('RIFF'); b.writeUInt32LE(b.length - 8, 4); b.write('WAVEfmt ', 8);
  b.writeUInt32LE(16, 16); b.writeUInt16LE(1, 20); b.writeUInt16LE(1, 22);
  b.writeUInt32LE(16000, 24); b.writeUInt32LE(32000, 28); b.writeUInt16LE(2, 32);
  b.writeUInt16LE(16, 34); b.write('data', 36); b.writeUInt32LE(640000, 40);
  return b;
}
(async () => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROME_PATH, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, serviceWorkers: 'block' });
    await page.route('**/api/world/tts', (route) => route.fulfill({ json: { turns: [{ audio_url: '/handoff.wav' }] } }));
    await page.route('**/handoff.wav', (route) => route.fulfill({ contentType: 'audio/wav', body: wave() }));
    await page.goto(`${base}/?session=handoff-${Date.now()}`, { waitUntil: 'networkidle' });
    await page.click('#enterBtn'); await page.evaluate(() => worldIntro.skip());
    await page.evaluate(() => {
      openGallery('ceramics');
      storyStage.start([{ character_id: 'tang_ying', to: 'visitor', text: '会客厅中的长句。' }]);
    });
    await page.waitForFunction(() => !document.querySelector('#storyAudio').paused && document.querySelector('#storyAudio').currentTime > .05);
    await page.locator('.room-menu summary').click(); await page.click('#roomMemoryBookBtn');
    await page.waitForSelector('#worldLifeOverlay.active');
    assert(await page.locator('#storyAudio').evaluate((audio) => audio.paused && !audio.getAttribute('src')));
    await page.keyboard.press('Escape');
    assert(!(await page.locator('#worldLifeOverlay').isVisible()));
    assert(await page.locator('#storyOverlay').isVisible(), 'Escape must close only the upper dialog');
    assert(await page.locator('#worldLifeAudio').evaluate((audio) => audio.paused));

    await page.evaluate(() => { worldIntro.open(); worldIntro.setPhase('welcome'); worldIntro.renderLine(); });
    await page.waitForFunction(() => !document.querySelector('#worldLifeAudio').paused);
    await page.evaluate(() => applyStackchanState({ active: true, schema_version: 2,
      event_id: `handoff-device-${Date.now()}`, gallery_id: 'ceramics', artifact_id: null,
      character_id: 'tang_ying', turns: [{ speaker_id: 'tang_ying', text: '由实体发声。', delivery_id: 'fixture-device' }] }));
    assert(!(await page.locator('#worldIntroOverlay').isVisible()));
    assert(await page.locator('#worldLifeAudio').evaluate((audio) => audio.paused && !audio.getAttribute('src')));
    await page.close();

    const slow = await browser.newPage({ viewport: { width: 1440, height: 900 }, serviceWorkers: 'block' });
    let release;
    const pending = new Promise((resolve) => { release = resolve; });
    await slow.route('**/api/world/tts', (route) => route.fulfill({ json: { turns: [{ audio_url: '/pending.wav' }] } }));
    await slow.route('**/pending.wav', async (route) => {
      await pending;
      await route.fulfill({ contentType: 'audio/wav', body: wave() }).catch(() => {});
    });
    await slow.goto(`${base}/?session=pending-${Date.now()}`, { waitUntil: 'networkidle' });
    await slow.click('#enterBtn'); await slow.evaluate(() => worldIntro.skip());
    await slow.evaluate(() => { openGallery('ceramics'); storyStage.start([{ character_id: 'tang_ying', to: 'visitor', text: '等待缓冲的台词。' }]); });
    await slow.waitForFunction(() => document.querySelector('#storyAudio').getAttribute('src')?.includes('pending') && document.querySelector('#storyAudio').readyState < 2);
    await slow.click('#storyPlayBtn');
    assert(await slow.evaluate(() => storyStage.paused));
    release();
    await slow.waitForFunction(() => document.querySelector('#storyAudio').readyState >= 2);
    await slow.waitForTimeout(100);
    assert(await slow.locator('#storyAudio').evaluate((audio) => audio.paused));
    await slow.click('#storyPlayBtn');
    await slow.waitForFunction(() => !document.querySelector('#storyAudio').paused);
    console.log('Audio handoff passed: exclusive gallery/opening/device channels, memory interruption and pause during buffering.');
  } finally { await browser.close(); }
})().catch((error) => { console.error(error); process.exitCode = 1; });
