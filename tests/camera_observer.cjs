const assert = require('node:assert/strict');
const fs = require('node:fs');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const base = process.env.TEST_BASE_URL || 'http://127.0.0.1:8020';

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROME_PATH, headless: true });
  const results = [];
  try {
    for (const viewport of [{ width: 1440, height: 1000 }, { width: 390, height: 844 }, { width: 320, height: 740 }]) {
      const page = await browser.newPage({ viewport, serviceWorkers: 'block' });
      const errors = [], uploads = [], dialogues = [];
      let failVision = true;
      page.on('pageerror', (error) => errors.push(error.message));
      await page.route('**/api/world/tts', (route) => route.fulfill({ json: { turns: [] } }));
      await page.route('**/api/world/camera/state?**', (route) => route.fulfill({ json: { active: false, status: 'idle' } }));
      await page.route('**/api/world/camera/request', (route) => route.fulfill({ json: { active: true, request_id: 'photo-fixture', status: 'awaiting_consent' } }));
      await page.route('**/api/world/camera/upload?**', (route) => {
        uploads.push({ consent: route.request().headers()['x-camera-consent'], bytes: route.request().postDataBuffer().length });
        if (failVision) return route.fulfill({ status: 503, json: { detail: 'camera_vision_unavailable' } });
        return route.fulfill({ json: { active: true, request_id: 'photo-fixture', status: 'ready', image_seen: true, observation: { id: 'observed-photo', source: 'browser_upload', visible_details: ['Blue surface'] } } });
      });
      await page.route('**/api/world/chat/stream', (route) => {
        dialogues.push(route.request().postDataJSON());
        const data = { speaker_id: 'tang_ying', text: '照片中能看见蓝色表面，底部还不清楚。', turns: [{ speaker_id: 'tang_ying', text: '照片中能看见蓝色表面，底部还不清楚。' }], verification: 'unscoped', source: 'llm' };
        return route.fulfill({ contentType: 'text/event-stream', body: `event: done\ndata: ${JSON.stringify(data)}\n\n` });
      });
      await page.goto(`${base}/?session=camera-ui-${viewport.width}-${Date.now()}`, { waitUntil: 'networkidle' });
      await page.click('#enterBtn');
      await page.waitForSelector('.map-pin');
      await page.evaluate(() => { storyStage.voice = false; openGallery('ceramics'); });
      await page.click('.room-menu summary'); await page.click('#roomCameraBtn');
      const box = await page.locator('#roomCameraPanel').boundingBox();
      assert(box.x >= 0 && box.x + box.width <= viewport.width + 1);
      assert(box.y >= 0 && box.y + box.height <= viewport.height + 1);
      const encoded = await page.evaluate(() => {
        const canvas = document.createElement('canvas'); canvas.width = 64; canvas.height = 64;
        const ctx = canvas.getContext('2d'); ctx.fillStyle = '#147d86'; ctx.fillRect(0, 0, 64, 64);
        return canvas.toDataURL('image/png').split(',')[1];
      });
      await page.setInputFiles('#cameraPhoto', { name: 'observation.png', mimeType: 'image/png', buffer: Buffer.from(encoded, 'base64') });
      await page.locator('#cameraPreview').evaluate((image) => image.decode());
      assert.equal(await page.locator('#cameraPreview').evaluate((image) => image.naturalWidth), 64);
      await page.click('#cameraSubmitBtn');
      assert.equal(uploads.length, 0, 'unchecked consent must not upload');
      await page.check('#cameraConsent');
      await page.click('#cameraSubmitBtn');
      await page.waitForFunction(() => document.querySelector('#cameraStatus').textContent.includes('视觉模型暂不可用'));
      assert.equal(await page.locator('#roomCameraPanel').isVisible(), true);
      assert.equal(dialogues.length, 0, 'failed analysis must not generate a visual answer');
      failVision = false;
      await page.click('#cameraSubmitBtn');
      await page.waitForFunction(() => visitRoom.observationId === 'observed-photo');
      await page.waitForFunction(() => document.querySelector('.story-actor.speaking .story-speech p')?.textContent.includes('蓝色表面'));
      assert.equal(dialogues[0].observation_id, 'observed-photo');
      assert(uploads.every((item) => item.consent === 'single-photo' && item.bytes > 0));
      assert.equal(await page.locator('#roomCameraPanel').isVisible(), false);
      await page.evaluate(() => openGallery('clocks'));
      assert.equal(await page.evaluate(() => visitRoom.observationId), null);
      assert.equal(await page.locator('#cameraPreview').getAttribute('src'), null);
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth), 0);
      await page.click('.room-menu summary'); await page.click('#roomCameraBtn');
      fs.mkdirSync('output/camera-observer', { recursive: true });
      await page.screenshot({ path: `output/camera-observer/${viewport.width}.png` });
      assert.deepEqual(errors, []);
      results.push({ width: viewport.width, consent: true, failureIsNotObservation: true, visualRole: true, sceneIsolation: true, originalImage: 'fixture' });
      await page.close();
    }
    console.log(JSON.stringify({ status: 'passed', vision: 'simulated', results }));
  } finally { await browser.close(); }
})().catch((error) => { console.error(error); process.exitCode = 1; });
