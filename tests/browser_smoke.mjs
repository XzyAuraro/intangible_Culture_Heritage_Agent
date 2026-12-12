import { spawn } from 'node:child_process';
import { existsSync, mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import net from 'node:net';

const port = await new Promise((resolve, reject) => {
  const socket = net.createServer(); socket.once('error', reject);
  socket.listen(0, '127.0.0.1', () => { const { port } = socket.address(); socket.close(() => resolve(port)); });
});
const python = process.env.PYTHON || (existsSync('.venv/Scripts/python.exe') ? '.venv/Scripts/python.exe'
  : existsSync('.venv/bin/python') ? '.venv/bin/python' : 'python3');
const base = `http://127.0.0.1:${port}`;
const stateDirectory = mkdtempSync(join(tmpdir(), 'palace-browser-smoke-'));
const server = spawn(python, ['-m', 'uvicorn', 'app:app', '--host', '127.0.0.1', '--port', String(port)], {
  env: { ...process.env, DEEPSEEK_API_KEY: '', CULTURE_AGENT_DASHSCOPE_API_KEY: '',
    PALACE_STATE_DB_PATH: join(stateDirectory, 'state.db'),
    DASHSCOPE_API_KEY: '', ALIYUN_API_KEY: '',
    DEVICE_API_TOKEN: 'browser-hardware-fixture', STACKCHAN_SESSION_ID: '',
    ENABLE_STACKCHAN_MCP_BRIDGE: 'false', RATE_LIMIT_PER_MINUTE: '1200', AI_RATE_LIMIT_PER_MINUTE: '120' },
  stdio: ['ignore', 'ignore', 'pipe'],
});
let log = ''; server.stderr.on('data', (chunk) => { log = (log + chunk.toString()).slice(-8000); });
try {
  let ready = false;
  for (let attempt = 0; attempt < 100; attempt += 1) {
    try { ready = (await fetch(`${base}/api/health`)).ok; } catch { /* Waiting for local startup. */ }
    if (ready) break;
    await new Promise((resolve) => setTimeout(resolve, 150));
  }
  if (!ready) throw new Error(`Local test server failed to start.\n${log}`);
  const cases = ['tests/world_intro.cjs', 'tests/liuguang_entry.cjs', 'tests/game_world.cjs', 'tests/living_world.cjs', 'tests/ceramics_chapter.cjs', 'tests/local_preview_cache.cjs', 'tests/visit_arrival.cjs', 'tests/voice_latency.cjs', 'tests/voice_text_sync.cjs', 'tests/voice_retry.cjs', 'tests/mobile_stackchan_pet.cjs', 'tests/story_audio_switch.cjs', 'tests/delivery_receipts.cjs', 'tests/room_context.cjs', 'tests/room_backend.cjs', 'tests/stackchan_room.cjs', 'tests/camera_observer.cjs', 'tests/visit_room.cjs', 'tests/gallery_core_audit.cjs', 'tests/specialist_cast.cjs', 'tests/gallery_scenes.cjs', 'tests/story_stage.cjs'];
  cases.push('tests/room_layout.cjs');
  cases.push('tests/audio_handoff.cjs');
  cases.push('tests/staged_speech_motion.cjs');
  cases.push('tests/visitor_replies.cjs');
  cases.push('tests/speaker_summons.cjs');
  cases.push('tests/living_handoff.cjs');
  cases.push('tests/living_layout.cjs');
  cases.push('tests/guest_arrival.cjs');
  cases.push('tests/gallery_travel.cjs');
  const requested = process.argv.slice(2);
  if (requested.some((file) => !cases.includes(file) && file !== 'tests/multi_device_smoke.cjs')) {
    throw new Error('Unknown browser test file.');
  }
  for (const file of requested.length ? requested : cases) {
    const test = spawn(process.execPath, [file], {
      env: { ...process.env, TEST_BASE_URL: base }, stdio: 'inherit',
    });
    const exit = await new Promise((resolve, reject) => { test.once('error', reject); test.once('exit', resolve); });
    if (exit !== 0) throw new Error(`Browser regression failed: ${file} (${exit}).`);
  }
  console.log('Browser smoke passed: unified room, nine complete scenes, contextual arrival, specialist art, evidence, audio, history, gifts and session context.');
} finally {
  server.kill('SIGTERM');
}
