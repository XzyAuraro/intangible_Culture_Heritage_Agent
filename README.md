# 故宫虚拟展馆 Agent

> **本地共同参观版：** 基于队友 `3cda323` 及本地稳定性修复，收拢为 StackChan 迎接、故人相遇邀约、共同进馆、人间书留念。撤下独立居所、留光驿和探索场景入口，保留九馆、地图、陶瓷首章及 MCP。详见 [本轮修改与验收](SHARED_VISIT_UPDATE.md)；前一轮稳定性记录见 [修复与验证记录](INTEGRATED_REGRESSION_FIXES.md)。尚未推送或部署。

> **2026-12-11 留光境迭代分支：** [修改顺序与进展清单](ITERATION_ORDER.md) · [首章 Demo 实现与测试交接](LIUGUANG_DEMO_HANDOFF.md) · [8022 批准功能恢复与可读性调整](APPROVED_GAMEPLAY_RESTORE_2026-12-11.md)。本分支先跑通入口、序章、静态转场和陶瓷馆回信赠笺闭环；现有虚拟故宫就是留光境，不另建独立世界。新增剧情的实体联动仍待验收，本分支不代表线上已更新。

> **2026-12-12 数字生命观察屋：** 人物居所不再按固定剧情 beat 推进，改为持续时间、人物需求、活动、关系、事件来信与朝代动作边界共同驱动的观察空间。参考“角色观察屋”的只观察机制，保留九馆讲解和 StackChan 事件互动为独立能力。实现与边界见 [留光境数字生命观察屋](LIVING_WORLD_OBSERVER_2026-12-12.md)。

> 一个面向文化遗产导览场景的虚拟博物馆 Agent：把故宫展馆地图、文物知识库、RAG 检索、角色化讲解、多 Agent 对话、语音讲解和 StackChan 实体设备联动整合成一个可演示的沉浸式 Demo。

> **2026-12-07 整合版：** 九馆统一为全屏会客厅，换入 Q 版人物与各馆独立场景，支持逐句气泡、角色声线、专题人物接话、参观记忆与乾隆赠礼。九馆 27 个馆藏条目现已接入统一只读事实卡；按人物知情范围隔离的事件记忆、未解决问题结案和受场景约束的导演行动贯穿九馆。当前来源仍主要是馆级资料，不能表述为逐件鉴定或“零幻觉”。能力与限制见 [整合版说明](LOCAL_INTEGRATION.md)。

> **阶段成果与后续交接：** [阶段成果、开发交接与执行清单](NEXT_PHASE_HANDOFF.md)，包含本阶段已完成工作、老师建议、已实现与待开发边界、陶瓷馆首个完整切片、验收标准、模型与校内服务讨论，以及答辩创新点说明。后续已决定接入官方 DeepSeek：九馆共享模型，主讲开启思考、短插话关闭思考；配置与线上验收见 [部署说明](DEPLOY.md)。

<p align="center">
  <a href="https://intangible-culture-heritage-agent.onrender.com/"><strong>在线体验 Demo</strong></a>
  ·
  <a href="#核心能力">核心能力</a>
  ·
  <a href="#技术架构">技术架构</a>
  ·
  <a href="#stackchan-联动">StackChan 联动</a>
</p>

<p align="center">
  <img src="assets/palace-map-generated.webp" alt="故宫虚拟展馆地图" width="92%">
</p>

## 项目概览

本项目从非遗/文化 Agent 原型升级为“故宫虚拟展馆”体验。用户进入网页后，可以先看到总览地图，点击不同展馆进入展馆内部，再通过横向滑动选择文物，最后进入文物详情页向对应的历史人物或讲解角色提问。

项目不仅支持网页端 AI 讲解，还接入了小智 / StackChan 的 MCP Endpoint。展示时，用户可以直接对 StackChan 说“请使用 `palace_museum_guide` 工具，讲解当前文物”，实体设备会调用后端讲解能力并说出台词；网页也会跟随 StackChan 的讲解状态自动切换展馆或文物。

## 核心能力

| 模块 | 能力 | 说明 |
| --- | --- | --- |
| 虚拟展馆 | 九馆地图、路线、文物详情 | 支持书画、雕塑、青铜、陶瓷、钟表、珍宝、家具、古建和原状陈列，文物滑动选择与详情展示 |
| 随机观物凭笺 | 展馆内容随机重组 | 每次进入展馆重新抽取文物、知识要点、观察线索和探索编号，可下载为 PNG |
| 证据透镜 | 可见、互证、待判断 | 在文物画面上点击观察热区，区分直接看见的线索、资料能够互证的解释和仍需保留的判断边界 |
| 三席会审 | 三位角色独立观点 | 文物主人、制度管理者与工艺管理者分别发言，再由场景导演整理成可语音播放的短会审 |
| 路线奏折 | 主题路线与个人行迹 | 按“看权力、看工艺、看日常”重绘路线，并汇总已访问展馆与观物凭笺数量 |
| 九馆小世界章节 | 连续剧情与用户接管 | 九个展馆都有可播放章节；乾隆统一接待，地方角色按馆接话，游客可选择文物、追问、纠错、打断或自由探索 |
| 世界状态 | SQLite 会话记忆 | 保存剧情节点、问题、选择、纠正、关系、凭笺、路线事件、人物事件记忆、未解决问题和导演动作 |
| RAG 讲解 | 本地知识增强 | 基于展馆数据和人物语料构建轻量检索，回答尽量依据可追溯资料 |
| 角色系统 | 三条稳定人物主线 | 乾隆皇帝、内务府总管、造办处总管负责审美、宫廷事务与工艺制度；御窑厂督陶官等专业人物保留独立讲解视角 |
| 多 Agent | 双人讲解与场景导演 | 两个角色分别输出观点，再整合为适合语音播放的对话 |
| 语音体验 | 浏览器语音识别 + TTS | 支持麦克风转文字和 `edge-tts` 讲解音频生成 |
| AR 导览原型 | 摄像头叠加 + 模拟识别 | 预留面向展厅实景导览的交互入口，当前为模拟识别效果 |
| StackChan | MCP 讲解与单次观察 | 角色讲解、观察请求与来源标记；不控制舵机、灯光、表情或音量 |
| 状态同步 | 按会话隔离的设备联动 | 使用 SQLite 保存 `session_id` 状态；StackChan 与网页可在同一会话内同步 |
| 部署 | Render 云端部署 | 支持公开访问，密钥通过环境变量配置 |

## 体验流程

```mermaid
flowchart LR
    A["进入 Demo"] --> B["故宫总览地图"]
    B --> C["选择展馆"]
    C --> D["横向滑动选择文物"]
    D --> E["文物详情页"]
    E --> F["向角色提问"]
    F --> G["RAG 检索展馆资料"]
    G --> H["模型生成讲解"]
    H --> I["文字与音频输出"]
```

## StackChan 联动流程

```mermaid
sequenceDiagram
    participant User as 用户
    participant StackChan as StackChan / 小智
    participant MCP as palace_museum_guide
    participant API as FastAPI 后端
    participant Web as 网页展馆

    User->>StackChan: 请讲解当前文物
    StackChan->>MCP: 调用 MCP 工具
    MCP->>API: POST /api/stackchan/guide（设备鉴权）
    API->>API: 绑定网页上下文、角色路由、事实核验、生成台词
    API-->>MCP: 角色 turns、逐句 ID、未确认播放
    MCP-->>StackChan: 返回角色台词
    StackChan-->>User: 小智原生语音（需真机验证）
    Web->>API: 轮询 /api/stackchan/state
    API-->>Web: 最新讲解状态
    Web-->>User: 显示对应角色台词，不重复播音
    opt 固件支持真实播放回执
        StackChan->>API: /api/stackchan/playback-ack
        API-->>Web: 实际播放状态
    end
```

## 技术架构

```mermaid
flowchart TB
    subgraph Frontend["前端 index.html"]
        M["故宫地图"]
        G["展馆与文物详情"]
        V["语音识别与播放器"]
        S1["StackChan 状态轮询"]
    end

    subgraph Backend["FastAPI app.py"]
        API["REST API"]
        RAG["RAG 检索"]
        LLM["MiniMax M4"]
        TTS["edge-tts"]
        State["web_state / stackchan_state"]
    end

    subgraph Device["实体设备联动"]
        Bridge["xiaozhi_mcp_bridge.py"]
        Tool["stackchan_mcp_server.py"]
        SC["StackChan"]
    end

    Frontend --> API
    API --> RAG
    RAG --> LLM
    API --> TTS
    Frontend <--> State
    SC <--> Bridge
    Bridge <--> Tool
    Tool <--> State
    Tool --> RAG
```

## 主要文件

| 文件 | 作用 |
| --- | --- |
| `app.py` | FastAPI 主服务，负责 API、RAG、模型熔断、音频生成、角色逻辑和状态同步 |
| `index.html` | 前端语义结构和页面入口 |
| `web/styles.css` / `web/app.js` | 外部样式与交互逻辑，支持严格 CSP |
| `data/palace_museum_demo.json` | 九个故宫展馆、二十七项展品、南入北出主线与主题路线的知识库 |
| `data/palace_persona_corpus.json` | 角色边界、知识要点、观察线索和补充来源 |
| `data/character_registry.json` | 唯一角色 ID、目标、资料范围、纠错规则、声音和立绘状态 |
| `data/world_story_templates.json` | 九馆可播放剧情图、人物活动、选择分支、证据边界和跨馆依赖 |
| `data/source_manifest.json` | 文物来源 URL、访问日期和核验状态 |
| `data/corpus_manifest.json` | 本地语料哈希、授权状态和重复文件清单 |
| `assets/characters/` | 三张固定人物形象：乾隆、内务府总管、造办处总管 |
| `assets/` | 地图、展品图、文物精灵图等视觉资源 |
| `stackchan_mcp_server.py` | 安全的 StackChan MCP 文本讲解工具 |
| `xiaozhi_mcp_bridge.py` | 小智 MCP WebSocket 与本地 MCP stdio 服务桥接 |
| `render.yaml` | Render 部署配置 |
| `sw.js` / `manifest.json` | PWA 与缓存策略 |

## API 速览

| 接口 | 用途 |
| --- | --- |
| `GET /api/palace` | 获取虚拟展馆完整数据 |
| `POST /api/palace/chat` | 单人角色讲解 / 问答 |
| `POST /api/palace/scene-chat` | 双人多 Agent 场景讲解 |
| `POST /api/device/chat` | 网页端设备模拟 |
| `GET /api/web/state?session_id=...` | 查看指定会话的网页当前展馆 / 文物 |
| `POST /api/web/state` | 写入指定会话的网页当前展馆 / 文物 |
| `GET /api/world/state?session_id=...` | 读取会话剧情、人物关系、问题、选择和事件记忆 |
| `POST /api/world/state` | 推进剧情并记录选择、纠正、凭笺和播放状态 |
| `DELETE /api/world/state?session_id=...` | 清空指定游客的小世界状态 |
| `POST /api/world/chat/stream` | 结合人物设定、当前展馆、文物与最近对话实时流式生成回答 |
| `GET /api/stackchan/state?session_id=...` | 查看指定会话的 StackChan 最近一次讲解状态 |
| `GET /api/config` | 获取默认会话、展台会话和模型配置状态 |
| `GET /api/health` | 健康检查 |

## AR 导览原型

网页中预留了一个 AR 导览入口，用于展示未来“对准展厅或文物后自动进入对应讲解”的交互方向。当前版本的实现方式是：

- 调用浏览器摄像头权限，打开一个扫描框式的摄像头叠加层。
- 在 2 秒左右的模拟识别后，展示当前展馆或默认展馆的名称与简介。
- 用户可以从 AR 结果入口回到对应展馆页面。

需要注意的是，当前 AR 导览是交互原型，不是完整的真实视觉识别系统；它没有接入图像识别模型，也不会真正判断摄像头前的文物或空间位置。正式展示时可以表述为“AR 导览原型 / 摄像头叠加演示 / 未来视觉识别入口”。

## 本地运行

需要 Python 3.13 或更新版本。首次运行时创建虚拟环境并安装开发依赖：

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
npm install
npx playwright install chromium
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Windows PowerShell 使用：

```powershell
.\.venv\Scripts\Activate.ps1
```

打开 `http://127.0.0.1:8000`。只部署运行环境时可以安装 `requirements.txt`；本地测试需要 `requirements-dev.txt`。

运行发布前检查：

```bash
python scripts/validate_data.py
python -m ruff check app.py palace_services stackchan_mcp_server.py xiaozhi_mcp_bridge.py tests scripts
python -m pytest -q
npm run test:browser
```

## 环境变量

本地可参考 `.env.example`：

```env
LLM_PROVIDER=deepseek
DEEPSEEK_API_KEY=your_official_deepseek_key_here
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-flash
DEEPSEEK_THINKING=enabled
DEEPSEEK_REASONING_EFFORT=high
LLM_MAX_OUTPUT_TOKENS=4096
EDGE_TTS_VOICE=zh-CN-YunxiNeural
XIAOZHI_MCP_ENDPOINT=wss://api.xiaozhi.me/mcp/?token=replace_with_your_token
ENABLE_STACKCHAN_MCP_BRIDGE=false
ALLOWED_ORIGINS=http://127.0.0.1:8000,http://localhost:8000
DEFAULT_SESSION_ID=public-demo
STACKCHAN_SESSION_ID=public-demo
TRUST_PROXY_HEADERS=false
LLM_TIMEOUT_SECONDS=60
LLM_MAX_RETRIES=1
AI_CIRCUIT_BREAKER_SECONDS=120
AI_CIRCUIT_FAILURE_THRESHOLD=2
TTS_TIMEOUT_SECONDS=25
INTERJECTION_TIMEOUT_SECONDS=1.8
SPEAKER_INTERJECTION_COOLDOWN_SECONDS=12
AUDIO_TTL_HOURS=24
AUDIO_CLEANUP_INTERVAL_SECONDS=3600
STATE_TTL_HOURS=168
DEVICE_RELATIONSHIP_TTL_DAYS=365
AI_RATE_LIMIT_PER_MINUTE=12
RATE_LIMIT_PER_MINUTE=60
DEVICE_API_TOKEN=
```

> 不要把真实 API Key 或 MCP Token 提交到 GitHub。生产部署请在 Render 的 Environment Variables 中配置。

网页会生成并保存匿名 `session_id`，也可通过 `?session=your-session-id` 指定。设备模拟页会显示当前网页会话和 `STACKCHAN_SESSION_ID`，并提供“复制配对链接”和“使用展台会话”按钮。不同会话的网页状态和 StackChan 状态相互隔离。

当连续出现模型额度不足、权限拒绝、超时或限流时，后端会打开 AI 熔断器，在冷却期内直接使用本地 RAG，避免每个请求都等待模型失败。健康接口会返回熔断状态，但不会暴露密钥。

设置 `DEVICE_API_TOKEN` 后，`POST /api/device/chat` 会要求请求头 `X-Device-Token`。未设置时保持当前网页设备模拟器兼容。

## StackChan 安全边界

第一版入口是“对 StackChan 说话，网页同步显示角色回答”。MCP 复用网页会客厅后台，不再独立生成旧版讲解。软件协议和模拟测试不代表真机已经接通；配置、回执限制与验收步骤见 [STACKCHAN_MCP.md](STACKCHAN_MCP.md)。v2 设备写接口需要令牌：显式启用内置桥接时可使用进程内随机令牌；外部固件另行配置持久设备令牌。默认不主动连接硬件。

当前 MCP 暴露五个有界工具，不暴露模型授权或伪造设备回执的工具：

```text
palace_museum_guide
palace_request_observation
palace_observation_status
palace_visual_guide
palace_device_status
```

它们返回讲解、观察请求或状态；原图分析与设备转述严格区分。网页“更多 → 实物观察”可用单张照片测试云端视觉讲解。出厂设备的原生拍照工具串联与原图回传仍需真机验收，不注册、不调用以下能力：

- 舵机 / 动作控制
- 表情 / 灯光控制
- 音量控制
- 重启 / 网络设置
- 任何硬件级危险操作

## 展示建议

1. 提前打开在线 Demo，等待 Render 服务唤醒。
2. 确认 StackChan MCP 页面显示 `Online`，并能看到 `palace_museum_guide`。
3. 网页切到某件文物后，对 StackChan 说：

```text
请使用 palace_museum_guide 工具，讲解当前文物。
```

4. 如果要测试切馆联动，可以说：

```text
请使用 palace_museum_guide 工具，切换到陶瓷馆并讲解。
```

## 后续计划

- 继续把展馆级来源细化到重点文物的官方条目、章节与可核验短引文。
- 将当前 `gallery-level` 来源进一步细化到章节、页码和经人工核验的短引文。
- SQLite 限流已可跨同机多 worker 共享；部署到多实例或多主机时，再迁移到 PostgreSQL / Redis 等共享存储。
- 将 StackChan 讲解流程进一步包装为“展馆导览模式”和“文物问答模式”。

---

如果这个项目是一座小型数字博物馆，那么网页是展厅，RAG 是资料库，多 Agent 是讲解团队，而 StackChan 就是可以站在展台旁边开口说话的实体讲解员。
