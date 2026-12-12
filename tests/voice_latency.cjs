const assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');

const base = process.env.TEST_BASE_URL || 'http://127.0.0.1:8020';

function wav() {
  const body = Buffer.alloc(44 + 32000);
  body.write('RIFF'); body.writeUInt32LE(body.length - 8, 4); body.write('WAVEfmt ', 8);
  body.writeUInt32LE(16, 16); body.writeUInt16LE(1, 20); body.writeUInt16LE(1, 22);
  body.writeUInt32LE(16000, 24); body.writeUInt32LE(32000, 28);
  body.writeUInt16LE(2, 32); body.writeUInt16LE(16, 34);
  body.write('data', 36); body.writeUInt32LE(32000, 40);
  return body;
}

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
    const ttsRequests = [];
    const ttsCompletions = [];
    const turns = [
      { speaker_id: 'tang_ying', text: '第一句先看胎釉，这是当前最明确的观察重点。', to: 'visitor' },
      { speaker_id: 'qianlong', text: '第二句是一段较晚生成的补充。', to: 'tang_ying' },
      { speaker_id: 'tang_ying', text: '第三句继续说明工序协作。', to: 'visitor' },
    ];

    await page.route('**/api/world/chat/stream', (route) => {
      const data = {
        speaker_id: 'tang_ying',
        display_name: '唐英',
        text: turns[0].text,
        source: 'llm',
        verification: 'verified',
        contexts: [],
        turns,
        scene_actions: [],
      };
      const event = (name, value) => `event: ${name}\ndata: ${JSON.stringify(value)}\n\n`;
      return route.fulfill({
        contentType: 'text/event-stream',
        body: event('meta', data)
          + event('token', { text: data.text })
          + event('done', data)
          + event('actor_line', {
            turn: { speaker_id: 'qianlong', text: '随后补一句观察。', to: 'tang_ying' },
          }),
      });
    });
    await page.route('**/api/world/tts', async (route) => {
      const request = route.request().postDataJSON();
      assert.equal(request.turns.length, 1, 'each line must request voice independently');
      ttsRequests.push(request.turns[0]);
      const started = Date.now();
      const first = request.turns[0].text.startsWith('第一句');
      if (!first) await new Promise((resolve) => setTimeout(resolve, 2800));
      else await new Promise((resolve) => setTimeout(resolve, 80));
      ttsCompletions.push({ text: request.turns[0].text, ms: Date.now() - started });
      await route.fulfill({
        json: {
          status: 'ready',
          turns: [{ speaker_id: request.turns[0].speaker_id, audio_url: '/latency.wav' }],
        },
      });
    });
    await page.route('**/latency.wav', (route) => route.fulfill({ contentType: 'audio/wav', body: wav() }));

    await page.goto(`${base}/?session=voice-latency-${Date.now()}`, { waitUntil: 'networkidle' });
    await page.click('#enterBtn');
    await page.waitForSelector('.map-pin');
    await page.evaluate(() => worldIntro.skip());
    await page.locator('.map-pin').filter({ hasText: '陶瓷馆' }).click();
    await page.waitForSelector('#storyOverlay.visit-room.active');
    // Measure independent synthesis, not the invitation and walk-in of an absent actor.
    await page.evaluate(() => {
      visitRoom.host('tang_ying');
      visitRoom.host('qianlong');
    });
    await page.fill('#roomQuestion', '延迟测试');
    ttsRequests.length = 0;
    await page.evaluate(() => {
      document.querySelector('#roomQuestionForm').addEventListener('submit', () => {
        const started = performance.now();
        document.querySelector('#storyAudio').addEventListener('playing', () => {
          window.firstVoiceMs = performance.now() - started;
        }, { once: true });
      }, { once: true, capture: true });
    });
    await page.click('#roomSendBtn');
    await page.waitForFunction(() => window.firstVoiceMs > 0, null, {
      timeout: 5000,
    });
    const elapsed = await page.evaluate(() => window.firstVoiceMs);
    const firstLine = ttsCompletions.find((item) => item.text.startsWith('第一句'));
    assert(firstLine && firstLine.ms < 1200,
      `first line TTS waited for later lines: ${firstLine?.ms ?? 'missing'}ms`);
    assert(ttsRequests.length >= 4, `expected all generated lines to request voice, got ${ttsRequests.length}`);
    assert(ttsRequests.some((turn) => turn.text.startsWith('第二句')));
    assert(ttsRequests.some((turn) => turn.text === '随后补一句观察。'));
    console.log(JSON.stringify({ status: 'passed', firstVoiceMs: elapsed, independentTtsRequests: ttsRequests.length }));
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
