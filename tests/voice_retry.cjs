const assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const base = process.env.TEST_BASE_URL || 'http://127.0.0.1:8024';

function wave() {
  const body = Buffer.alloc(44 + 32000);
  body.write('RIFF'); body.writeUInt32LE(body.length - 8, 4); body.write('WAVEfmt ', 8);
  body.writeUInt32LE(16, 16); body.writeUInt16LE(1, 20); body.writeUInt16LE(1, 22);
  body.writeUInt32LE(16000, 24); body.writeUInt32LE(32000, 28);
  body.writeUInt16LE(2, 32); body.writeUInt16LE(16, 34); body.write('data', 36);
  body.writeUInt32LE(32000, 40);
  return body;
}

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.PLAYWRIGHT_CHROME_PATH,
    headless: true,
  });
  try {
    const page = await browser.newPage({ viewport: { width: 390, height: 844 }, serviceWorkers: 'block' });
    let attempts = 0;
    await page.route('**/api/world/tts', async (route) => {
      attempts += 1;
      if (attempts === 1) {
        return route.fulfill({ status: 503, json: { detail: 'temporary Edge TTS failure' } });
      }
      if (attempts === 2) {
        return route.fulfill({ status: 200, json: { status: 'unavailable', turns: [] } });
      }
      return route.fulfill({
        status: 200,
        json: { status: 'ready', turns: [{ speaker_id: 'tang_ying', audio_url: '/retry.wav' }] },
      });
    });
    await page.route('**/retry.wav', (route) => route.fulfill({ contentType: 'audio/wav', body: wave() }));
    await page.goto(`${base}/?session=voice-retry-${Date.now()}`, { waitUntil: 'networkidle' });
    await page.click('#enterBtn');
    await page.evaluate(() => worldIntro.skip());
    await page.evaluate(() => {
      openGallery('ceramics');
      storyStage.start([{ character_id: 'tang_ying', to: 'visitor', text: '语音偶发失败后应自动恢复。' }]);
    });
    await page.waitForFunction(() => document.querySelector('#storyAudio').currentTime > 0.05, null, {
      timeout: 12000,
    });
    assert(attempts >= 3, `expected automatic TTS retries, got ${attempts}`);
    assert(!(await page.locator('#storyTurn').innerText()).includes('暂不可用'));
    assert((await page.locator('.speaking p').innerText()).includes('自动恢复'));
    console.log(JSON.stringify({ status: 'passed', attempts }));
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
