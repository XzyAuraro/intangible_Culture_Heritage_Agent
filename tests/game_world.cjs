const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');

const base = process.env.TEST_BASE_URL || 'http://127.0.0.1:8020';
const output = path.resolve('output/game-world');
fs.mkdirSync(output, { recursive: true });

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.PLAYWRIGHT_CHROME_PATH,
    headless: true,
  });
  const results = [];
  try {
    for (const viewport of [
      { width: 1440, height: 1000 },
      { width: 390, height: 844 },
      { width: 844, height: 390 },
    ]) {
      const label = `${viewport.width}x${viewport.height}`;
      const page = await browser.newPage({ viewport, serviceWorkers: 'block' });
      const errors = [];
      page.on('pageerror', (error) => errors.push(error.message));
      await page.route('**/api/world/tts', (route) => route.fulfill({ json: { turns: [] } }));
      await page.goto(`${base}/?session=game-world-${label}-${Date.now()}`, { waitUntil: 'networkidle' });
      await page.click('#enterBtn');
      await page.waitForSelector('.map-pin');
      await page.evaluate(() => worldIntro.skip());

      const map = await page.evaluate(() => ({
        transform: getComputedStyle(document.querySelector('#mapWorld')).transform,
        buildings: document.querySelectorAll('.map-building3d').length,
        pins: document.querySelectorAll('#pinLayer .map-pin').length,
      }));
      assert.equal(map.transform, 'none', 'the whole map must not tilt as one flat image');
      assert.equal(map.buildings, 9);
      assert.equal(map.pins, 9);

      await page.locator('.map-pin').first().hover();
      await page.waitForSelector('#mapPlaceStatus:not([hidden])');
      assert(await page.locator('#mapPlaceCharacters .map-status-character').count() > 0);
      assert((await page.locator('#stackchanThoughtText').innerText()).length > 5);

      await page.click('#worldLifeBtn');
      await page.waitForSelector('#worldLifeOverlay.active');
      assert.equal(await page.locator('.residence-card').count(), 4);
      await page.locator('.residence-card').filter({ hasText: '御赏斋' }).click();
      await page.waitForSelector('#worldLifeStoryView:not([hidden])');
      assert.equal(await page.locator('#worldLifeTitle').innerText(), '百年之后，谁解朕意');
      assert((await page.locator('#worldLifeLine').innerText()).includes('朕听闻'));
      await page.click('#worldLifeNextBtn');
      assert((await page.locator('#worldLifeLine').innerText()).includes('今客'));
      await page.click('#worldLifeCloseBtn');
      await page.click('#liuguangStationBtn');
      await page.waitForSelector('#worldLifeStationView:not([hidden])');
      assert.equal(await page.locator('.station-letter').count(), 3);
      await page.click('#stationMemoryBtn');
      await page.waitForSelector('#worldLifeMemoryView:not([hidden])');
      await page.click('#worldLifeCloseBtn');

      await page.evaluate(() => openGallery('furniture'));
      await page.waitForSelector('#storyOverlay.visit-room.active');
      await page.locator('#roomBackdrop').evaluate((image) => image.decode());
      assert.equal(await page.locator('#roomMoveModeBtn').count(), 0);
      assert.equal(await page.locator('.room-hotspot').count(), 3);
      assert.equal(await page.locator('#roomChapterTitle').innerText(), '一室陈设');
      assert.equal(await page.evaluate(() => storyStage.autoStage), true);

      const initialPositions = await page.evaluate(() => ({
        visitor: storyStage.actorPositions.get('visitor'),
        stackchan: storyStage.actorPositions.get('stackchan'),
      }));
      await page.click('#storyNextBtn');
      await page.waitForFunction(() => document.querySelector('#storyActors').dataset.speaker === 'qianlong');
      assert.equal(await page.evaluate(() => storyStage.autoStage), true);
      const automatic = await page.evaluate(() => ({
        qianlong: storyStage.actorPositions.get('qianlong'),
        guide: storyStage.actorPositions.get('display_officer'),
      }));
      assert(automatic.qianlong?.x > 60);
      assert(automatic.guide?.x < 40);
      assert.notDeepEqual(initialPositions.stackchan, automatic.qianlong);
      await page.waitForTimeout(900);
      const bubbleOverlap = await page.evaluate(() => {
        const bubble = document.querySelector('.story-speech:not([hidden])')?.getBoundingClientRect();
        if (!bubble) return { overlap: false };
        const images = [...document.querySelectorAll('#storyActors .story-actor img')].map((image) => {
          const rect = image.getBoundingClientRect();
          return {
            rect: rect.toJSON(),
            overlap: bubble.left < rect.right && bubble.right > rect.left
              && bubble.top < rect.bottom && bubble.bottom > rect.top,
          };
        });
        return { overlap: images.some((item) => item.overlap), bubble: bubble.toJSON(), images };
      });
      assert.equal(bubbleOverlap.overlap, false, JSON.stringify(bubbleOverlap));

      await page.click('#roomExploreBtn');
      const first = page.locator('.room-hotspot').first();
      const artifactId = await first.getAttribute('data-artifact-id');
      await first.click();
      await page.waitForSelector('#roomInspector:not([hidden])');
      assert.equal(await page.evaluate(() => visitRoom.artifact.id), artifactId);
      assert((await page.locator('#roomClueProgress').innerText()).includes('1/3'));
      await page.click('#roomInspectorClose');

      const depth = await page.evaluate(() => ({
        accent: document.querySelector('#storyScene').style.getPropertyValue('--room-accent'),
        hotspotDepth: getComputedStyle(document.querySelector('.room-hotspot')).transform,
        motes: document.querySelectorAll('#roomDepthMotes span').length,
      }));
      assert(depth.accent);
      assert(depth.hotspotDepth !== 'none');
      assert(depth.motes >= 20);
      await page.screenshot({ path: path.join(output, `${label}-furniture.png`) });
      assert.equal(errors.length, 0, errors.join('\n'));
      results.push({
        viewport: label,
        mapBuildings3d: true,
        hoverCharacterStatus: true,
        residencesSeparate: true,
        characterStory: true,
        autoActorMovement: true,
        hotspots: true,
      });
      await page.close();
    }
    fs.writeFileSync(path.join(output, 'results.json'), JSON.stringify(results, null, 2));
    console.log(JSON.stringify({ status: 'passed', results }));
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
