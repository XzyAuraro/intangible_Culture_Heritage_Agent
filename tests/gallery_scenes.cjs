const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const base = process.env.TEST_BASE_URL || 'http://127.0.0.1:8020';
const out = path.resolve('output/gallery-scenes'); fs.mkdirSync(out, { recursive: true });
(async () => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROME_PATH, headless: true });
  const results = [];
  try {
    const screens = [{ width: 2544, height: 1336 }, { width: 1440, height: 1000 }, { width: 1024, height: 768 },
      { width: 390, height: 844 }, { width: 320, height: 740 }, { width: 844, height: 390 }];
    for (const viewport of screens) {
      const label = `${viewport.width}x${viewport.height}`;
      const page = await browser.newPage({ viewport, serviceWorkers: 'block' });
      const errors = []; page.on('pageerror', (error) => errors.push(error.message));
      await page.route('**/api/world/tts', (route) => route.fulfill({ json: { turns: [] } }));
      await page.goto(`${base}/?session=scenes-${label}-${Date.now()}`, { waitUntil: 'networkidle' });
      await page.click('#enterBtn'); await page.evaluate(() => worldIntro.skip());
      await page.waitForFunction(() => !!worldLife.living);
      const catalog = await page.evaluate(() => galleries.map((g) => ({ id: g.id, name: g.name })));
      // The representative route deliberately goes from ceramics to clocks.
      catalog.sort((a, b) => (a.id === 'ceramics' ? -2 : a.id === 'clocks' ? -1 : 0) - (b.id === 'ceramics' ? -2 : b.id === 'clocks' ? -1 : 0));
      const sources = new Set();
      for (const gallery of catalog) {
        const guide = await page.evaluate((id) => {
          storyStage.voice = false;
          const characterId = visitRoom.hooks.localActor(id);
          // Arrange an absent guide without creating a hosting activity in the wrong gallery.
          worldLife.living.actors[characterId].location_id = id === 'clocks' ? 'ceramics' : 'clocks';
          openGallery(id);
          clearTimeout(storyStage.timer);
          return characterId;
        }, gallery.id);
        await page.locator('#roomBackdrop').evaluate((image) => image.decode());
        let info;
        for (let turn = 0; turn < 3; turn += 1) {
          if (turn === 0) {
            const notice = await page.locator('#storyActors .speaking p').textContent();
            assert.match(notice, /暂时不在/, gallery.id);
            if (gallery.id === 'clocks') assert(notice.includes('陶瓷馆'));
          } else if (turn === 1) {
            await page.click('#storyNextBtn');
            const walking = page.locator(`.visitor-arrival[data-actor="${guide}"]`);
            await walking.waitFor({timeout: 6000});
            const frames = await walking.evaluate(el => {
              const cycle = el.getAnimations().find(a => a.animationName === 'arrival-frames');
              const motion = el.getAnimations().find(a => !a.animationName);
              motion.pause(); motion.currentTime = 725;
              cycle.pause();
              return [0, 180, 360, 540].map(t => {
                cycle.currentTime = t;
                return getComputedStyle(el).backgroundPositionX;
              });
            });
            assert.equal(new Set(frames).size, 4, guide);
          } else {
            await page.locator('.visitor-arrival').evaluate(el => el.getAnimations().find(a => !a.animationName).finish());
            await page.waitForFunction(({guide, id}) => storyStage.root.dataset.speaker === guide &&
              worldLife.living.actors[guide].location_id === id, {guide, id: gallery.id}, {timeout: 6000});
          }
          await page.waitForTimeout(400);
          if (turn === 1) {
            await page.waitForTimeout(450);
            const gap = await page.evaluate(() => {
              const label = id => document.querySelector(`#storyActors [data-character-id="${id}"] .story-actor-name`).getBoundingClientRect();
              return label('visitor').left - label('stackchan').right;
            });
            assert(gap >= 0, `${label}/${gallery.id}: name tags overlap by ${-gap}px`);
          }
          info = await page.evaluate(() => {
            const image = document.querySelector('#roomBackdrop');
            const style = getComputedStyle(image), parent = image.parentElement.getBoundingClientRect();
            const scale = Math.min(parent.width / image.naturalWidth, parent.height / image.naturalHeight);
            const fit = { width: image.naturalWidth * scale, height: image.naturalHeight * scale };
            const actors = [...document.querySelectorAll('#storyActors .story-actor img')].map((img) => img.getBoundingClientRect().toJSON());
            const bubble = document.querySelector('.story-speech:not([hidden])')?.getBoundingClientRect().toJSON();
            return { src: image.currentSrc, width: image.naturalWidth, height: image.naturalHeight,
              backgroundImage: getComputedStyle(image.parentElement).backgroundImage,
              fit: style.objectFit, position: style.objectPosition, imageRect: image.getBoundingClientRect().toJSON(),
              parent: parent.toJSON(), rendered: fit, actors, bubble,
              footerTop: document.querySelector('.story-choice-panel').getBoundingClientRect().top,
              overflow: document.documentElement.scrollWidth - innerWidth,
              overflowElements: [...document.querySelectorAll('body *')].map((el) => ({
                id: el.id || el.className, rect: el.getBoundingClientRect().toJSON(),
              })).filter((item) => item.rect.width > 0 && item.rect.right > innerWidth + 1).slice(0, 8) };
          });
          sources.add(info.src);
          assert.equal(info.fit, 'contain'); assert.equal(info.position, '50% 0%');
          assert.equal(info.backgroundImage, 'none', 'Keep the original solid-color matte, without a second scene');
          const mobile = viewport.width <= 760;
          assert(info.src.endsWith(mobile ? '-mobile.webp' : '-fast.webp'), `${label}/${gallery.id}: wrong scene variant`);
          assert(info.width >= (mobile ? 480 : 960) && info.height >= (mobile ? 240 : 450));
          assert(info.rendered.width <= info.parent.width + 1 && info.rendered.height <= info.parent.height + 1);
          assert(!/palace-map|\.jpg$/.test(info.src), `${gallery.id}: old artifact/map background`);
          assert(info.overflow <= 1, `${label}/${gallery.id}: horizontal overflow ${JSON.stringify(info)}`);
          for (const actor of info.actors) assert(actor.left >= 0 && actor.right <= viewport.width && actor.bottom <= info.footerTop + 1,
            `${label}/${gallery.id}: actor outside stage ${JSON.stringify(info)}`);
          if (info.bubble) assert(info.bubble.top >= info.parent.top - 1 && info.bubble.left >= -1 && info.bubble.right <= viewport.width + 1 && info.bubble.bottom <= info.footerTop,
            `${label}/${gallery.id}: clipped speech ${JSON.stringify(info)}`);
          await page.screenshot({ path: path.join(out, `${label}-${gallery.id}-${['stackchan', 'arrival', 'guide'][turn]}.png`) });
        }
        await page.click('#roomBrowseBtn');
        await page.screenshot({ path: path.join(out, `${label}-${gallery.id}-collection.png`) });
        results.push({ viewport: label, gallery: gallery.id, entireImage: true, source: info.src.split('/').at(-1), arrival: true });
        await page.click('#storyCloseBtn');
      }
      assert.equal(sources.size, 9); assert.deepEqual(errors, []);
      if (viewport.width === 1440) {
        await page.evaluate(() => openGallery('ceramics'));
        const returned = await page.locator('.story-speech:not([hidden])').innerText();
        assert(returned.includes('回到陶瓷馆'));
        await page.click('#storyNextBtn');
        assert(!/来客不必拘礼|先从瓷器看起/.test(await page.locator('.story-speech:not([hidden])').innerText()));
      }
      await page.close();
    }
    fs.writeFileSync(path.join(out, 'results.json'), JSON.stringify(results, null, 2));
    console.log(JSON.stringify({ status: 'passed', galleries: 9, viewports: 6, checks: results.length, uniqueRooms: true, completeImages: true, contextualArrival: true }));
  } finally { await browser.close(); }
})().catch((error) => { console.error(error); process.exitCode = 1; });
