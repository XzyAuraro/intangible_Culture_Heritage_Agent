const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const base = process.env.TEST_BASE_URL || 'http://127.0.0.1:8020';
const output = path.resolve('output/specialist-cast');
const expected = {
  architecture: 'yangshi_lei_craftsman', clocks: 'clockmaker', treasures: 'treasure_keeper',
  calligraphy: 'calligrapher_editor', sculpture: 'sculptor', bronzes: 'bronze_editor',
  furniture: 'display_officer', original_display: 'display_officer',
};
fs.mkdirSync(output, { recursive: true });
(async () => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROME_PATH, headless: true });
  const results = [];
  try {
    for (const viewport of [{ width: 1440, height: 1000 }, { width: 390, height: 844 }, { width: 320, height: 740 }]) {
      const label = `${viewport.width}x${viewport.height}`;
      const page = await browser.newPage({ viewport, serviceWorkers: 'block' });
      const errors = [];
      page.on('pageerror', (error) => errors.push(error.message));
      await page.route('**/api/world/tts', (route) => route.fulfill({ json: { turns: [] } }));
      await page.route('**/api/world/chat/stream', (route) => {
        const body = route.request().postDataJSON();
        const speaker = body.target_character_id || expected[body.gallery_id];
        const reply = { speaker_id: speaker, text: '先看器物的材料与结构，再把观察到的细节与资料核对。', source: 'llm', contexts: [] };
        const event = (name, value) => `event: ${name}\ndata: ${JSON.stringify(value)}\n\n`;
        return route.fulfill({ contentType: 'text/event-stream', body: event('meta', reply) + event('done', reply) });
      });
      await page.goto(`${base}/?session=cast-${label}-${Date.now()}`, { waitUntil: 'networkidle' });
      await page.click('#enterBtn'); await page.waitForSelector('.map-pin');
      for (const [galleryId, actorId] of Object.entries(expected)) {
        await page.evaluate((id) => openGallery(id), galleryId);
        await page.click('#roomBrowseBtn');
        await page.fill('#roomQuestion', '请讲一个值得看的细节。'); await page.click('#roomSendBtn');
        const actor = page.locator(`#storyActors [data-character-id="${actorId}"]`);
        await actor.waitFor();
        await actor.locator('img').evaluate((img) => img.decode());
        await page.evaluate(async () => {
          const image = document.querySelector('#roomBackdrop');
          try { await image.decode(); } catch { throw new Error(`Scene image failed to decode: ${image.src}`); }
        });
        await page.waitForTimeout(650);
        const pixels = await actor.locator('img').evaluate((img) => {
          const canvas = document.createElement('canvas'); canvas.width = 512; canvas.height = 768;
          const ctx = canvas.getContext('2d'); ctx.drawImage(img, 0, 0, 512, 768);
          const data = ctx.getImageData(0, 0, 512, 768).data;
          let opaque = 0, transparent = 0;
          for (let i = 3; i < data.length; i += 4) { if (data[i] > 10) opaque += 1; if (data[i] === 0) transparent += 1; }
          const image = img.getBoundingClientRect();
          const bubble = img.parentElement.querySelector('.story-speech').getBoundingClientRect();
          const footer = document.querySelector('.story-choice-panel').getBoundingClientRect();
          return { width: img.naturalWidth, height: img.naturalHeight, src: img.currentSrc, opaque, transparent,
            image: image.toJSON(), bubble: bubble.toJSON(), footer: footer.toJSON(), viewport: { w: innerWidth, h: innerHeight } };
        });
        assert.equal(pixels.width, 512); assert.equal(pixels.height, 768);
        assert(pixels.src.endsWith(`/${actorId}-q-v1.webp`));
        assert(pixels.opaque > 60000 && pixels.transparent > 100000, `${actorId}: blank or opaque asset`);
        assert(pixels.image.left >= 0 && pixels.image.right <= viewport.width && pixels.image.bottom <= pixels.footer.top,
          `${label}/${actorId}: portrait clipped`);
        assert(pixels.bubble.left >= 0 && pixels.bubble.right <= viewport.width && pixels.bubble.top >= 0,
          `${label}/${actorId}: bubble clipped`);
        const context = await page.evaluate((id) => {
          const gallery = galleries.find((item) => item.id === id);
          return scenePartnerPreview(gallery, gallery.artifacts[0], { character_id: 'qianlong' });
        }, galleryId);
        if (context.character_id === actorId) assert(context.portrait.endsWith(`${actorId}-q-v1.webp`));
        await page.screenshot({ path: path.join(output, `${label}-${galleryId}.png`) });
        results.push({ viewport: label, gallery: galleryId, actor: actorId, alpha: true, framing: true });
        await page.click('#storyCloseBtn');
      }
      await page.goto(`${base}/assets/characters/designs/index.html`, { waitUntil: 'networkidle' });
      assert.equal(await page.locator('.character').count(), 7);
      for (const img of await page.locator('.portrait').all()) await img.evaluate((image) => image.decode());
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
      await page.screenshot({ path: path.join(output, `${label}-design-gallery.png`), fullPage: true });
      assert.deepEqual(errors, []);
      await page.close();
    }
    fs.writeFileSync(path.join(output, 'results.json'), JSON.stringify(results, null, 2));
    console.log(JSON.stringify({ viewports: 3, galleries: 8, uniqueNewCharacters: 7, checks: results.length, status: 'passed' }));
  } finally { await browser.close(); }
})().catch((error) => { console.error(error); process.exitCode = 1; });
