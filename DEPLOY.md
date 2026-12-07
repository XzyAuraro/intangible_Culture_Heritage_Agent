# Deployment

This project needs a running Python backend for RAG, LLM calls, and text-to-speech.
GitHub Pages can host only the static page, so the recommended public demo path is:

1. Push this repository to GitHub.
2. Create a Render Web Service from this GitHub repository.
3. Render will read `render.yaml`, install dependencies, and run:

```bash
uvicorn app:app --host 0.0.0.0 --port $PORT
```

4. Add this secret in Render:

```bash
CULTURE_AGENT_DASHSCOPE_API_KEY=your_key_here
```

`render.yaml` already sets the public defaults and `healthCheckPath: /api/health`. Important optional variables:

```bash
DASHSCOPE_API_KEY=your_general_dashscope_key_if_you_do_not_use_the_project_specific_key
DASHSCOPE_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
DASHSCOPE_MODEL=qwen-plus
EDGE_TTS_VOICE=zh-CN-YunxiNeural
ALLOWED_ORIGINS=https://your-service-name.onrender.com
DEFAULT_SESSION_ID=public-demo
STACKCHAN_SESSION_ID=public-demo
TRUST_PROXY_HEADERS=true
LLM_TIMEOUT_SECONDS=35
LLM_MAX_RETRIES=1
AI_CIRCUIT_BREAKER_SECONDS=120
TTS_TIMEOUT_SECONDS=25
AUDIO_TTL_HOURS=24
STATE_TTL_HOURS=168
DEVICE_RELATIONSHIP_TTL_DAYS=365
AI_RATE_LIMIT_PER_MINUTE=12
RATE_LIMIT_PER_MINUTE=60
DEVICE_API_TOKEN=optional_hardware_shared_token
```

After deployment, open the Render service URL. The same public URL serves the frontend and the API.

The frontend and API are same-origin in production. Keep `ALLOWED_ORIGINS` explicit when a separate web origin or device client must call the API; do not use `*`.

Render's free Web Service has ephemeral local storage. SQLite state and generated audio survive normal process restarts while the instance disk persists, but can disappear after service migration or recreation. For durable multi-instance state, use a managed database and shared rate-limit store.

Local development:

```bash
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000`.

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
