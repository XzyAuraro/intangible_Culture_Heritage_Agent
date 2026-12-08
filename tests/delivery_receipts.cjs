const assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const base = process.env.TEST_BASE_URL || 'http://127.0.0.1:8020';

function wav(seconds) {
  const length = 32000 * seconds;
  const body = Buffer.alloc(44 + length);
  body.write('RIFF'); body.writeUInt32LE(body.length - 8, 4); body.write('WAVEfmt ', 8);
  body.writeUInt32LE(16, 16); body.writeUInt16LE(1, 20); body.writeUInt16LE(1, 22);
  body.writeUInt32LE(16000, 24); body.writeUInt32LE(32000, 28);
  body.writeUInt16LE(2, 32); body.writeUInt16LE(16, 34);
  body.write('data', 36); body.writeUInt32LE(length, 40);
  return body;
}

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROME_PATH, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, serviceWorkers: 'block' });
    const receipts = [];
    const errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    const turns = [
      { speaker_id: 'tang_ying', to: 'visitor', text: 'First verified sentence.', delivery_id: 'issued-first' },
      { speaker_id: 'tang_ying', to: 'visitor', text: 'Second verified sentence.', delivery_id: 'issued-second' },
    ];
    await page.route('**/api/world/chat/stream', (route) => {
      const event = (name, data) => `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`;
      return route.fulfill({ contentType: 'text/event-stream', body: event('done', {
        speaker_id: 'tang_ying', text: turns.map((line) => line.text).join(' '),
        source: 'llm', verification: 'source_scoped', turns,
      }) });
    });
    await page.route('**/api/world/tts', (route) => {
      const text = route.request().postDataJSON().turns[0].text;
      return route.fulfill({ json: { turns: [{ audio_url: text.startsWith('First') ? '/short.wav' : '/long.wav' }] } });
    });
    await page.route('**/short.wav', (route) => route.fulfill({ contentType: 'audio/wav', body: wav(1) }));
    await page.route('**/long.wav', (route) => route.fulfill({ contentType: 'audio/wav', body: wav(12) }));
    await page.route('**/api/world/delivery', (route) => {
      const data = route.request().postDataJSON();
      assert.deepEqual(Object.keys(data).sort(), ['line_id', 'session_id', 'status']);
      receipts.push(data);
      return route.fulfill({ json: { status: data.status, resolved_thread_count: 0 } });
    });
    await page.goto(`${base}/?session=delivery-${Date.now()}`, { waitUntil: 'networkidle' });
    await page.click('#enterBtn');
    await page.waitForSelector('.map-pin');
    await page.evaluate(() => openGallery('ceramics'));
    await page.fill('#roomQuestion', 'Receipt test');
    await page.click('#roomSendBtn');
    await page.waitForFunction(() => document.querySelector('#storyAudio').currentTime > 0);
    for (let i = 0; i < 100 && !receipts.some((r) => r.line_id === 'issued-second' && r.status === 'displayed'); i += 1) {
      await page.waitForTimeout(100);
    }
    assert(receipts.some((r) => r.line_id === 'issued-first' && r.status === 'completed'));
    assert(receipts.some((r) => r.line_id === 'issued-second' && r.status === 'displayed'));
    await page.click('#roomBrowseBtn');
    for (let i = 0; i < 50 && !receipts.some((r) => r.line_id === 'issued-second' && r.status === 'interrupted'); i += 1) {
      await page.waitForTimeout(100);
    }
    assert(receipts.some((r) => r.line_id === 'issued-second' && r.status === 'interrupted'));
    assert(!receipts.some((r) => r.line_id === 'issued-second' && r.status === 'completed'));
    assert.equal(receipts[0].status, 'displayed');
    assert.equal(errors.length, 0, errors.join('\n'));
    console.log(JSON.stringify({ status: 'passed', deliveryReceipts: receipts.map((r) => `${r.line_id}:${r.status}`) }));
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error); process.exitCode = 1; });
