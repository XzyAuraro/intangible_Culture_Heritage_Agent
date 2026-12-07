// Optional: uses the configured model, but never invokes hardware or a camera.
const assert = require('node:assert/strict');
const base = process.env.TEST_BASE_URL || 'http://127.0.0.1:8020';
(async () => {
  const cases = [
    ['请简要介绍宋瓷的釉色、器形和制作工艺，讲两个观察重点。', 'qianlong'],
    ['宋瓷的釉色我没听懂，能用现代生活的比方简单解释吗？', 'stackchan'],
  ];
  for (const [text, expectedCompanion] of cases) {
    const started = Date.now();
    const response = await fetch(`${base}/api/world/chat/stream`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: `dialogue-live-${Date.now()}`, gallery_id: 'ceramics',
        artifact_id: 'song_ceramic', text, ensemble: true }), signal: AbortSignal.timeout(90000),
    });
    assert(response.ok);
    const block = (await response.text()).split('\n\n').find((item) => item.startsWith('event: done'));
    assert(block, 'Missing completed answer');
    const done = JSON.parse(block.split('\n').find((line) => line.startsWith('data:')).slice(5));
    assert.equal(done.speaker_id, 'tang_ying');
    assert.equal(done.source, 'llm');
    assert(!/宋人鉴赏者|宋代文人鉴赏者|^唐英[：:]/.test(done.text));
    const companion = done.turns.find((turn) => turn.kind === 'interjection');
    if (companion) assert.equal(companion.speaker_id, expectedCompanion);
    console.log(JSON.stringify({ elapsedSeconds: (Date.now() - started) / 1000,
      source: done.source, turns: done.turns.map((turn) => ({ speaker: turn.speaker_id, text: turn.text })),
      companionAvailable: Boolean(companion) }));
  }
})().catch((error) => { console.error(error); process.exitCode = 1; });
