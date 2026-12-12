const assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const base = process.env.TEST_BASE_URL;

function wave() {
  const b = Buffer.alloc(44 + 80000);
  b.write('RIFF'); b.writeUInt32LE(b.length - 8, 4); b.write('WAVEfmt ', 8);
  b.writeUInt32LE(16, 16); b.writeUInt16LE(1, 20); b.writeUInt16LE(1, 22);
  b.writeUInt32LE(16000, 24); b.writeUInt32LE(32000, 28);
  b.writeUInt16LE(2, 32); b.writeUInt16LE(16, 34); b.write('data', 36); b.writeUInt32LE(80000, 40);
  return b;
}

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROME_PATH, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, serviceWorkers: 'block' });
    await page.route('**/api/world/tts', async (route) => {
      await new Promise((resolve) => setTimeout(resolve, 1100));
      const turns = route.request().postDataJSON().turns;
      await route.fulfill({ json: { turns: turns.map((turn) => ({ speaker_id: turn.speaker_id, audio_url: '/voice-sync.wav' })) } });
    });
    await page.route('**/voice-sync.wav', (route) => route.fulfill({ contentType: 'audio/wav', body: wave() }));
    await page.goto(`${base}/?session=voice-sync-${Date.now()}`, { waitUntil: 'networkidle' });
    await page.click('#enterBtn');
    await page.evaluate(() => worldIntro.skip());
    await page.evaluate(() => { openGallery('ceramics'); visitRoom.welcome({ replay: true }); storyStage.voice = true; });
    await page.waitForFunction(() => document.querySelector('.speaking .story-speech')?.classList.contains('speech-awaiting-voice'));
    const before = await page.locator('.speaking .story-speech').evaluate((bubble) => ({
      textOpacity: getComputedStyle(bubble.querySelector('p')).opacity,
      audioTime: document.querySelector('#storyAudio').currentTime,
    }));
    assert.equal(before.textOpacity, '0');
    await page.waitForFunction(() => document.querySelector('#storyAudio').currentTime > 0.05, null, { timeout: 7000 });
    const after = await page.locator('.speaking .story-speech').evaluate((bubble) => ({
      awaiting: bubble.classList.contains('speech-awaiting-voice'),
      textOpacity: getComputedStyle(bubble.querySelector('p')).opacity,
      audioTime: document.querySelector('#storyAudio').currentTime,
    }));
    assert.equal(after.awaiting, false);
    assert.equal(after.textOpacity, '1');
    assert(after.audioTime > 0.05);
    await page.selectOption('#roomTarget', 'qianlong');
    await page.fill('#roomQuestion', '我想去钟表馆');
    await page.click('#roomSendBtn');
    await page.waitForFunction(() => storyStage.audio.currentTime > 0.1 && !storyStage.audio.paused);
    assert.equal(await page.locator('#storyActors .speaking p').textContent(), '好，我们去钟表馆。');
    await page.evaluate(() => {
      storyStage.audio.addEventListener('ended', () => { window.departureEnded = true; }, {once:true});
    });
    await page.waitForTimeout(1750);
    assert.equal(await page.evaluate(() => visitRoom.gallery.id), 'ceramics');
    await page.waitForFunction(() => visitRoom.gallery.id === 'clocks', null, {timeout: 5000});
    assert.equal(await page.evaluate(() => window.departureEnded), true);
    console.log(JSON.stringify({ status: 'passed', before, after }));
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error); process.exitCode = 1; });
