const assert = require('node:assert/strict');
const fs = require('node:fs');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const base = process.env.TEST_BASE_URL || 'http://127.0.0.1:8020';

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROME_PATH, headless: true });
  const results = [];
  try {
    const cases = [{ width: 1272, height: 668, scale: 1 }, { width: 1272, height: 668, scale: 1.4 },
      { width: 2544, height: 1336, scale: 1 }, { width: 1024, height: 576, scale: 1.4 },
      { width: 390, height: 844, scale: 1.4 }, { width: 320, height: 740, scale: 1.4 }, { width: 844, height: 390, scale: 1 }];
    const selected = process.env.ROOM_LAYOUT_FIRST_CASE ? cases.slice(0, 1)
      : process.env.ROOM_LAYOUT_WIDTH ? cases.filter((item) => item.width === Number(process.env.ROOM_LAYOUT_WIDTH)) : cases;
    assert(selected.length > 0, 'No matching layout viewport');
    for (const viewport of selected) {
      const page = await browser.newPage({ viewport, serviceWorkers: 'block' });
      let voices = 0;
      await page.addInitScript((scale) => localStorage.setItem('palaceAgentFontScale', String(scale)), viewport.scale);
      await page.route('**/api/world/tts', (route) => { voices += 1; return route.fulfill({ json: { turns: [] } }); });
      await page.goto(`${base}/?session=layout-${viewport.width}-${viewport.scale}-${Date.now()}`, { waitUntil: 'networkidle' });
      await page.click('#enterBtn'); await page.waitForSelector('.map-pin');
      const ids = await page.evaluate(() => galleries.map((gallery) => gallery.id));
      for (const gallery of ids) {
        await page.evaluate((id) => { storyStage.voice = false; openGallery(id); visitRoom.browse(); }, gallery);
        await page.locator('#roomBackdrop').evaluate((image) => image.decode());
        const overview = await page.evaluate(() => {
          const root = document.querySelector('#roomCollection'), area = root.getBoundingClientRect();
          return { scrollHeight: root.scrollHeight, clientHeight: root.clientHeight, cards: [...root.children].map((card) => ({
            rect: card.getBoundingClientRect().toJSON(), title: card.querySelector('strong').getBoundingClientRect().toJSON(),
            media: card.querySelector('.room-media').getBoundingClientRect().toJSON(),
          })), area: area.toJSON() };
        });
        const label = `${viewport.width}x${viewport.height}/${viewport.scale}/${gallery}`;
        const problems = [];
        for (const card of overview.cards) {
          if (card.rect.top < overview.area.top - 1 || card.rect.bottom > overview.area.bottom + 1 || card.title.bottom > card.rect.bottom + 1 || card.media.bottom > card.rect.bottom + 1) problems.push('exhibit_clipped');
        }
        if (overview.scrollHeight > overview.clientHeight + 1) problems.push('vertical_collection_scroll');
        fs.mkdirSync('output/room-layout', { recursive: true });
        if (gallery === 'ceramics') await page.screenshot({ path: `output/room-layout/${viewport.width}-${viewport.height}-${viewport.scale}-collection.png` });
        await page.locator('.room-exhibit').first().click();
        const selected = await page.evaluate(() => {
          const area = document.querySelector('#storyScene').getBoundingClientRect();
          return [...document.querySelectorAll('#roomObject, #roomObjectTitle, .room-exhibit strong')].every((node) => {
            const rect = node.getBoundingClientRect(); return rect.top >= area.top - 1 && rect.bottom <= area.bottom + 1;
          });
        });
        if (!selected) problems.push('selected_exhibit_clipped');
        await page.evaluate(() => {
          visitRoom.chapter = true; visitRoom.mode('talk');
          visitRoom.renderSceneActions([
            { action: 'clarify', label: '没听懂，换简单点' },
            { action: 'answer', label: '只听本馆讲解者' },
          ]);
          document.querySelector('#roomVoiceStatus').textContent = '事实核验：本题暂无单件事实卡，只按馆藏说明回答';
          document.querySelector('#storyChoices').replaceChildren(...['随 StackChan 正式入内', '让 StackChan 先回答', '直接看看清宫御用瓷'].map((label) => {
            const button = document.createElement('button'); button.className = 'story-choice'; button.textContent = label; return button;
          }));
          storyStage.render({ character_id: 'qianlong', to: 'stackchan', text: '未来的来客？有趣。你们那个时代的人又怎样看待这些器物？不妨先说说你最留意的一处。' });
        });
        await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
        const chapter = await page.evaluate(() => {
          const p = document.querySelector('.speaking .story-speech p');
          return { sceneHeight: document.querySelector('#storyScene').clientHeight,
            footerHeight: document.querySelector('.story-choice-panel').clientHeight,
            scroll: p.scrollHeight > p.clientHeight + 1, pages: storyStage.speechPages.length,
            duplicateActions: document.querySelector('#roomSceneActions').children.length,
            portraitHeight: document.querySelector('.speaking img').clientHeight };
        });
        if (chapter.scroll) problems.push('normal_speech_scroll');
        if (chapter.duplicateActions) problems.push('duplicate_actions');
        if (viewport.width >= 1000 && viewport.scale === 1 && (chapter.sceneHeight < viewport.height * .60 || chapter.pages !== 1)) problems.push('chapter_scene_too_small');
        if (gallery === 'ceramics') {
          await page.waitForTimeout(700);
          await page.screenshot({ path: `output/room-layout/${viewport.width}-${viewport.height}-${viewport.scale}-chapter.png` });
        }
        const before = voices;
        await page.evaluate((id) => {
          const local = visitRoom.hooks.localActor(id);
          const first = '来客问得仔细。唐英，你把其中的门道说清楚。';
          const answer = '观察器物要先分清材料、器形与用途，不能只凭一个名字认定年代。'.repeat(7);
          visitRoom.receive({ schema_version: 2, event_id: `layout-${id}`, question: '请两位分别说说。', text: `乾隆皇帝：${first}\n专题人物：${answer}`,
            turns: [{ speaker_id: 'qianlong', to: local, text: first, delivery_id: 'a' }, { speaker_id: local, to: 'qianlong', text: answer, delivery_id: 'b' }] });
        }, gallery);
        const firstText = await page.locator('.story-actor.speaking .story-speech p').textContent();
        if (/乾隆皇帝：|专题人物：/.test(firstText)) problems.push('multiple_roles_in_one_bubble');
        if (!process.env.ROOM_LAYOUT_BASELINE) {
          await page.click('#roomDeviceNextBtn');
          assert.equal(await page.locator('#storyActors').getAttribute('data-speaker'), await page.evaluate(() => visitRoom.hooks.localActor(visitRoom.gallery.id)));
          await page.click('#roomDevicePrevBtn'); await page.click('#roomDeviceNextBtn');
        }
        const speech = await page.evaluate(() => ({
          scene: document.querySelector('#storyScene').getBoundingClientRect().toJSON(),
          bubble: document.querySelector('.story-actor.speaking .story-speech').getBoundingClientRect().toJSON(),
          text: document.querySelector('.story-actor.speaking .story-speech p').getBoundingClientRect().toJSON(),
          name: document.querySelector('.story-actor.speaking .story-speech strong').getBoundingClientRect().toJSON(),
          scroll: document.querySelector('.speaking .story-speech p').scrollHeight > document.querySelector('.speaking .story-speech p').clientHeight + 1,
        }));
        if (speech.scroll) problems.push('long_speech_scroll');
        if (speech.bubble.top < speech.scene.top - 1 || speech.bubble.bottom > speech.scene.bottom + 1 || speech.name.top < speech.scene.top - 1 || speech.text.top < speech.scene.top - 1) problems.push('speech_under_header');
        if (speech.bubble.left < -1 || speech.bubble.right > viewport.width + 1) problems.push('speech_horizontal_overflow');
        const castContained = await page.evaluate(() => {
          const scene = document.querySelector('#storyScene').getBoundingClientRect();
          return [...document.querySelectorAll('#storyActors .story-actor img, #storyActors .story-actor-name')].every((node) => {
            const rect = node.getBoundingClientRect();
            return rect.top >= scene.top - 1 && rect.bottom <= scene.bottom + 1 && rect.left >= -1 && rect.right <= innerWidth + 1;
          });
        });
        if (!castContained) problems.push('actor_or_name_clipped');
        const paged = await page.evaluate(() => {
          const full = storyStage.speechPages.join('');
          let contained = true;
          const scene = document.querySelector('#storyScene').getBoundingClientRect();
          for (let index = 0; index < storyStage.speechPages.length; index += 1) {
            storyStage.showSpeechPage(index);
            const p = document.querySelector('.speaking .story-speech p');
            const b = p.closest('.story-speech').getBoundingClientRect();
            if (b.top < scene.top - 1 || b.bottom > scene.bottom + 1 || p.scrollHeight > p.clientHeight + 1) contained = false;
          }
          storyStage.showSpeechPage(0);
          return { full, expected: storyStage.speechText, contained };
        });
        if (paged.full !== paged.expected || !paged.contained) problems.push('speech_page_content_or_bounds');
        assert.equal(voices, before, `${label}: no browser voice for submitted device dialogue`);
        fs.mkdirSync('output/room-layout', { recursive: true });
        if (gallery === 'ceramics') {
          await page.waitForTimeout(700);
          await page.screenshot({ path: `output/room-layout/${viewport.width}-${viewport.height}-${viewport.scale}-talk.png` });
        }
        results.push({ label, problems, overview, chapter, speech });
        await page.click('#storyCloseBtn');
      }
      await page.close();
    }
    fs.writeFileSync('output/room-layout/results.json', JSON.stringify(results, null, 2));
    console.log(JSON.stringify({ checks: results.length, failures: results.filter((r) => r.problems.length).map(({ label, problems }) => ({ label, problems })) }));
    if (!process.env.ROOM_LAYOUT_BASELINE) assert(results.every((result) => !result.problems.length), 'Room layout must contain all exhibit labels and each single-role bubble.');
  } finally { await browser.close(); }
})().catch((error) => { console.error(error); process.exitCode = 1; });
