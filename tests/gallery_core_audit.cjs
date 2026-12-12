const assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const base = process.env.TEST_BASE_URL;

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.PLAYWRIGHT_CHROME_PATH,
    headless: true,
  });
  try {
    const page = await browser.newPage({
      viewport: { width: 1440, height: 900 },
      serviceWorkers: 'block',
    });
    await page.route('**/api/world/tts', (route) => route.fulfill({ json: { turns: [] } }));
    await page.goto(`${base}/?session=gallery-core-${Date.now()}`, { waitUntil: 'networkidle' });
    await page.click('#enterBtn');
    await page.evaluate(() => worldIntro.skip());
    await page.waitForFunction(() => galleries.length === 9);

    let hotspotCount = 0;
    const galleries = await page.evaluate(() => galleries.map((gallery) => gallery.id));
    for (const galleryId of galleries) {
      const expected = await page.evaluate((id) => {
        const gallery = galleries.find((item) => item.id === id);
        return {
          artifacts: gallery.artifacts.map((artifact) => artifact.id),
          titles: Object.fromEntries(gallery.artifacts.map((artifact) => [artifact.id, artifact.title])),
        };
      }, galleryId);
      await page.evaluate((id) => { storyStage.voice = false; openGallery(id); }, galleryId);
      await page.click('#roomBrowseBtn');
      const hotspotIds = await page.locator('.room-exhibit').evaluateAll(
        (nodes) => nodes.map((node) => node.dataset.artifactId),
      );
      assert.equal(hotspotIds.length, 3, `${galleryId}: expected three reachable exhibits`);
      assert.deepEqual([...hotspotIds].sort(), [...expected.artifacts].sort());
      for (const artifactId of hotspotIds) {
        await page.locator(`.room-exhibit[data-artifact-id="${artifactId}"]`).click();
        await page.click('#roomObject');
        await page.waitForSelector('#roomInspector:not([hidden])');
        assert.equal(await page.locator('#roomInspectorTitle').innerText(), expected.titles[artifactId]);
        await page.click('#roomInspectorClose');
        hotspotCount += 1;
      }
      await page.click('#storyCloseBtn');
    }

    await page.evaluate(() => openGallery('treasures'));
    const targets = await page.locator('#roomTarget option').evaluateAll(
      (options) => options.map((option) => option.value),
    );
    assert(targets.includes('treasure_keeper'));
    assert(!targets.includes('neiwufu_manager'));
    await page.click('#storyCloseBtn');

    const requests = [];
    await page.route('**/api/world/chat/stream', async (route) => {
      requests.push(route.request().postDataJSON());
      const done = {
        speaker_id: 'clockmaker',
        text: '奉先殿原本是宫廷祭祀空间，今天是钟表陈列。',
        source: 'fixture',
        gallery_id: 'clocks',
        artifact_id: null,
        turns: [],
      };
      await route.fulfill({
        contentType: 'text/event-stream',
        body: `event: done\ndata: ${JSON.stringify(done)}\n\n`,
      });
    });
    await page.evaluate(() => openGallery('clocks'));
    await page.locator('.room-menu summary').click();
    const buildingRequest = page.waitForRequest('**/api/world/chat/stream');
    await page.click('#roomBuildingHistoryBtn');
    const buildingPayload = (await buildingRequest).postDataJSON();
    requests.push(buildingPayload);
    assert(requests.length >= 1);
    assert(requests.at(-1).text.includes('奉先殿'));
    assert(requests.at(-1).text.includes('主要用途'));
    assert.equal(requests.at(-1).target_character_id, 'clockmaker');

    const movement = await page.evaluate(() => {
      storyStage.enableAutoStaging();
      storyStage.render({ character_id: 'stackchan', to: 'visitor', text: '我先说。' });
      const stackchan = storyStage.actorPositions.get('stackchan');
      storyStage.render({ character_id: 'qianlong', to: 'stackchan', text: '朕补充一句。' });
      const qianlong = storyStage.actorPositions.get('qianlong');
      return { stackchan, qianlong };
    });
    assert.equal(movement.stackchan.x, 22);
    assert.equal(movement.qianlong.x, 72);

    console.log(JSON.stringify({
      status: 'passed',
      galleries: galleries.length,
      exhibits: hotspotCount,
      treasureDefault: 'treasure_keeper',
      buildingQuestion: true,
      automaticStaging: true,
    }));
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
