const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const vm = require('node:vm');

function fixture() {
  const requests = [];
  const audio = {
    src: '', readyState: 2, pause() {}, load() {}, removeAttribute() { this.src = ''; },
    getAttribute() { return this.src; }, play: () => Promise.resolve(),
    addEventListener() {}, removeEventListener() {},
  };
  const element = { querySelectorAll: () => [], querySelector: () => null, replaceChildren() {}, dataset: {} };
  const document = {
    getElementById: (id) => id === 'storyAudio' ? audio : element,
    documentElement: element, fonts: { ready: Promise.resolve() },
  };
  const context = {
    window: {}, document, URL, AbortController, setTimeout, clearTimeout,
    ResizeObserver: class { observe() {} }, MutationObserver: class { observe() {} },
    fetch: (url, options) => new Promise((resolve) => requests.push({
      text: JSON.parse(options.body).turns[0].text, signal: options.signal,
      finish: () => resolve({ ok: true, json: async () => ({ turns: [{ audio_url: '/test.wav' }] }) }),
    })),
  };
  vm.runInNewContext(fs.readFileSync('web/story-stage.js', 'utf8'), context);
  const stage = new context.window.PalaceStoryStage({
    character: (id) => ({ name: id }), apiBase: 'http://localhost',
    onLine() {}, onPlayback() {}, onComplete() {},
  });
  stage.render = () => {};
  stage.fitSpeech = () => {};
  stage.status = (text) => { stage.lastStatus = text; };
  return { stage, requests, audio };
}
const flush = () => new Promise((resolve) => setImmediate(resolve));
const line = (text) => ({ character_id: 'stackchan', text });

test('late voice preparation cannot replace the first line after two gallery switches', async () => {
  const { stage, requests, audio } = fixture();
  stage.start([line('old')]);
  stage.start([line('middle')]);
  stage.start([line('new first line')]);
  assert(requests[0].signal.aborted);
  assert(requests[1].signal.aborted);
  requests[2].finish(); await flush();
  const src = audio.src;
  requests[0].finish(); requests[1].finish(); await flush();
  assert.equal(audio.src, src);
  assert.equal(stage.lines[stage.index].text, 'new first line');
  assert.equal(stage.index, 0);
  stage.clear();
});

test('a rejected resume from the previous gallery cannot pause the next gallery', async () => {
  const { stage, requests, audio } = fixture();
  stage.start([line('old')]); requests[0].finish(); await flush();
  stage.togglePause();
  let rejectOld;
  audio.play = () => new Promise((resolve, reject) => { rejectOld = reject; });
  stage.togglePause();
  audio.play = () => Promise.resolve();
  stage.start([line('new first line')]); requests[1].finish(); await flush();
  rejectOld(new Error('Interrupted by load')); await flush();
  assert.equal(stage.paused, false, 'stale play rejection paused the new scene');
  assert(!stage.lastStatus.includes('继续播放'));
  stage.clear();
});
