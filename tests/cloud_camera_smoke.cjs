// Opt-in only: this exercises a live service and spends a small vision/text request.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const base = process.env.CLOUD_CAMERA_SMOKE_URL;
if (!base?.startsWith('https://')) throw new Error('Set CLOUD_CAMERA_SMOKE_URL explicitly to the deployed HTTPS service.');

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROME_PATH, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, serviceWorkers: 'block' });
    const errors = [];
    let done;
    page.on('pageerror', (error) => errors.push(error.message));
    page.on('response', async (response) => {
      if (!response.url().endsWith('/api/world/chat/stream') || !response.ok()) return;
      const body = await response.text();
      const event = body.split('\n\n').find((block) => block.startsWith('event: done\n'));
      if (event) done = JSON.parse(event.split('data: ')[1]);
    });
    const session = `cloud-photo-smoke-${Date.now()}`;
    await page.goto(`${base}/?session=${session}`, { waitUntil: 'networkidle', timeout: 90000 });
    await page.click('#enterBtn'); await page.waitForSelector('.map-pin');
    await page.evaluate(() => { storyStage.voice = false; openGallery('ceramics'); });
    await page.click('.room-menu summary'); await page.click('#roomCameraBtn');
    const image = await page.evaluate(() => {
      const canvas = document.createElement('canvas'); canvas.width = 128; canvas.height = 128;
      const ctx = canvas.getContext('2d'); ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, 128, 128);
      ctx.fillStyle = '#176ccd'; ctx.beginPath(); ctx.arc(64, 64, 38, 0, Math.PI * 2); ctx.fill();
      return canvas.toDataURL('image/png').split(',')[1];
    });
    await page.fill('#cameraQuestion', '只说这张测试图可见的形状和颜色，不判断年代。');
    await page.setInputFiles('#cameraPhoto', { name: 'synthetic-blue-circle.png', mimeType: 'image/png', buffer: Buffer.from(image, 'base64') });
    await page.check('#cameraConsent'); await page.click('#cameraSubmitBtn');
    await page.waitForFunction(() => visitRoom.observationId && !visitRoom.busy && !visitRoom.camera.busy, null, { timeout: 90000 });
    for (let attempt = 0; !done && attempt < 20; attempt += 1) await page.waitForTimeout(100);
    assert(done && done.image_seen === true);
    assert.equal(done.observation_source, 'browser_upload');
    assert.notEqual(done.source, 'fallback');
    assert.equal(done.speaker_id, 'tang_ying');
    assert.deepEqual(errors, []);
    const state = await (await page.request.get(`${base}/api/world/camera/state?session_id=${session}`)).json();
    assert.equal(state.status, 'ready');
    assert.equal(state.image_seen, true);
    assert.equal('observation' in state, false);
    fs.mkdirSync('output/cloud-camera', { recursive: true });
    await page.screenshot({ path: 'output/cloud-camera/live-role-answer.png' });
    console.log(JSON.stringify({ status: 'passed', actualVision: true, actualRoleModel: true, image: 'synthetic_non_personal', source: done.source, speaker: done.speaker_id, text: done.text, hardware: 'not_invoked' }));
    await page.request.post(`${base}/api/world/camera/cancel`, { data: { session_id: session, request_id: state.request_id, approved: false } });
  } finally { await browser.close(); }
})().catch((error) => { console.error(error); process.exitCode = 1; });
