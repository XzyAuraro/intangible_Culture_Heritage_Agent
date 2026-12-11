# Deployment

This project needs a running Python backend for RAG, LLM calls, and text-to-speech.
GitHub Pages can host only the static page, so the recommended public demo path is:

1. Push this repository to GitHub.
2. Create a Render Web Service from this GitHub repository.
3. A Render Blueprint can use `render.yaml` for defaults. For an existing Git-linked
   Web Service, configure its environment explicitly in the dashboard. The start command is:

```bash
uvicorn app:app --host 0.0.0.0 --port $PORT
```

4. For the official DeepSeek API, add these variables in Render's Environment settings:

```bash
LLM_PROVIDER=deepseek
DEEPSEEK_API_KEY=your_official_deepseek_key_here
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-flash
DEEPSEEK_THINKING=enabled
DEEPSEEK_REASONING_EFFORT=high
LLM_MAX_OUTPUT_TOKENS=4096
```

Use the official API Key, not a university gateway key or the old DashScope key.
The output budget includes thinking tokens. Primary answers use high thinking;
optional short interjections explicitly disable thinking and have a 128-token limit.
Only final answer content is sent to the visitor; reasoning content is not displayed or spoken.

Never commit keys or embed them in frontend JavaScript. Local development loads
`.env.local` and the ignored `.env.deepseek.local`; existing process environment
variables take precedence. The previously prepared DeepSeek local file now works
without copying its key into another file. With no explicit `LLM_PROVIDER`, an
available DeepSeek key selects DeepSeek; otherwise legacy DashScope configuration
is retained. Explicit DeepSeek selection never reuses the DashScope key.

`render.yaml` sets the public defaults and `healthCheckPath: /api/health`. Other variables:

```bash
EDGE_TTS_VOICE=zh-CN-YunxiNeural
ALLOWED_ORIGINS=https://your-service-name.onrender.com
DEFAULT_SESSION_ID=public-demo
STACKCHAN_SESSION_ID=public-demo
TRUST_PROXY_HEADERS=true
LLM_TIMEOUT_SECONDS=60
LLM_MAX_RETRIES=1
AI_CIRCUIT_BREAKER_SECONDS=120
AI_CIRCUIT_FAILURE_THRESHOLD=2
TTS_TIMEOUT_SECONDS=25
INTERJECTION_TIMEOUT_SECONDS=1.8
SPEAKER_INTERJECTION_COOLDOWN_SECONDS=12
AUDIO_TTL_HOURS=24
STATE_TTL_HOURS=168
DEVICE_RELATIONSHIP_TTL_DAYS=365
AI_RATE_LIMIT_PER_MINUTE=12
RATE_LIMIT_PER_MINUTE=60
DEVICE_API_TOKEN=optional_hardware_shared_token
```

After deployment, open the Render service URL. The same public URL serves the frontend and the API.

Check `/api/config` and `/api/health`: the configured provider should be `deepseek`,
model `deepseek-flash`, `thinking: true`, `reasoning_effort: high`, and
`interjection_thinking: false`. These endpoints never return the API Key. Then test
an actual `/api/world/chat/stream` answer and verify `source: llm`; configuration
alone does not prove that authentication, balance and generation succeeded.
Nine galleries share this backend configuration; they do not need separate model settings.

To roll back without changing keys, set `LLM_PROVIDER=dashscope` and retain the
existing `CULTURE_AGENT_DASHSCOPE_API_KEY` (or `DASHSCOPE_API_KEY` / `ALIYUN_API_KEY`),
`DASHSCOPE_MODEL=qwen-plus`, and the original DashScope base URL. New DeepSeek
parameters are not sent to DashScope. Restart or redeploy after environment changes.
Do not delete the previous provider's secret until the migration is verified.

普通网络或供应商错误需要连续出现两次才打开熔断；额度不足、鉴权失败和权限拒绝会立即熔断。

The frontend and API are same-origin in production. Keep `ALLOWED_ORIGINS` explicit when a separate web origin or device client must call the API; do not use `*`.

Render's free Web Service has ephemeral local storage. Do not rely on local SQLite
or generated audio surviving a restart or redeploy. For durable multi-instance
state, use a managed database and shared rate-limit store.

Local development:

```bash
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000`.

## StackChan And Single-Photo Observation

For the built-in cloud bridge, set `ENABLE_STACKCHAN_MCP_BRIDGE=true`,
`XIAOZHI_MCP_ENDPOINT` to the device's private MCP endpoint, and
`STACKCHAN_SESSION_ID=public-demo` (or another paired exhibit session).
When the bridge is explicitly enabled, a missing `DEVICE_API_TOKEN` is generated
in process memory and inherited only by the adapter. Configure a persistent token
only when custom firmware needs authenticated image uploads or playback receipts.
Do not put either secret in Git or browser code.

The bridge calls the same running backend using `127.0.0.1:$PORT` by default.
For Render, leave `STACKCHAN_BACKEND_URL` unset unless deliberately using another
HTTPS backend. A localhost URL with a fixed development port will not work there.

Health includes `stackchan_mcp.state`: `disabled`, `connecting`, `connected`, or
`retrying`. `connected` confirms the MCP bridge transport only, not a physical
camera or speaker test. Free instances can sleep and disconnect this transport.

Five tools should be listed, including `palace_visual_guide`. The website's
single-photo flow uses the configured official DeepSeek Flash vision API; raw
photos are not persisted or published. Native Xiaozhi camera descriptions are
explicitly labelled as descriptions, not images received by our cloud.
See `STACKCHAN_MCP.md` for consent, limits, firmware requirements and evening tests.

Before deployment:

```bash
python -m pip install -r requirements-dev.txt
npm install
npx playwright install chromium
python scripts/validate_data.py
python -m ruff check app.py palace_services stackchan_mcp_server.py xiaozhi_mcp_bridge.py tests scripts
python -m pytest -q
npm run test:browser
```
