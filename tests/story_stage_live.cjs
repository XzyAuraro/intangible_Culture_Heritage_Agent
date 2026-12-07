const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const base = process.env.TEST_BASE_URL || 'http://127.0.0.1:8020';

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROME_PATH, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, serviceWorkers: 'block' });
    await page.goto(`${base}/?session=story-live-${Date.now()}`, { waitUntil: 'networkidle' });
    await page.click('#enterBtn');
    await page.waitForSelector('.map-pin');
    const speechResponse = page.waitForResponse((response) => response.url().endsWith('/api/world/tts'), { timeout: 40000 });
    await page.evaluate(() => { openGallery('ceramics'); cancelNftReveal(); });
    await page.locator('.room-menu summary').click();
    await page.click('#roomStoryBtn');
    const response = await speechResponse;
    const data = await response.json();
    await page.waitForTimeout(700);
    const before = await page.locator('#storyAudio').evaluate((a) => ({
      src: a.getAttribute('src'), paused: a.paused, error: a.error?.message,
      status: document.querySelector('#storyTurn').textContent,
    }));
    console.log(JSON.stringify({ httpStatus: response.status(), synthesis: data.status, ready: data.turns?.map((t) => Boolean(t.audio_url)), detail: data.detail, before }));
    if (!response.ok()) throw new Error(`Speech request failed: ${JSON.stringify(data)}`);
    if (before.paused && before.src && !before.error) await page.click('#storyPlayBtn');
    await page.waitForFunction(() => document.querySelector('#storyAudio').currentTime > .1, null, { timeout: 15000 });
    const audio = await page.locator('#storyAudio').evaluate((a) => ({
      playing: !a.paused, currentTime: a.currentTime, duration: a.duration, error: a.error?.code || null,
    }));
    console.log(JSON.stringify({ status: response.status(), synthesis: data.status,
      turnsWithAudio: data.turns.filter((turn) => turn.audio_url).length, audio }));
    await page.click('#storyCloseBtn');
  } finally { await browser.close(); }
})().catch((error) => { console.error(error); process.exitCode = 1; });
