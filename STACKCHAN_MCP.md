# StackChan MCP 软硬件联动第一版

目标入口：游客对 StackChan 说话，网页同步显示故宫角色的回答。
本次增加单次视觉观察：云端照片分析和设备转述分开标记。真机语音、原生相机的工具串联和播放回执仍需联调，不能用软件测试代替设备验收。

## 链路与职责

```text
游客语音 -> 小智 ASR/对话 -> palace_museum_guide MCP 工具
         -> POST /api/stackchan/guide
         -> 当前会客厅角色路由、事实核验、资料检索、模型生成
         -> content 纯台词 + structuredContent 角色/回执/观察状态
         -> 小智原生 TTS -> StackChan 发声

网页 -> GET /api/stackchan/state -> 同一会话的角色台词（网页不重复发声）
```

- MCP 是薄适配层，不再导入 `app` 并独立跑另一套旧 RAG、模型和角色选择。
- 文物定位顺序：问题中明确说出的文物、明确说出的展馆、绑定网页当前选择、工具参数。网页在总览时保留 `artifact_id=null`，不默认第一件文物。
- MCP 第一版关闭可选的自主插话，先保证一次提问、角色回答和网页显示一致；必要的角色委托仍由后台决定。
- 角色直接借实体设备发言，使用本人的口吻，不读姓名标签或添加转述。实体设备先用自己的原生声线；此链路不把网页 Edge TTS 音频推送给设备。
- 小智侧仍需负责唤醒、识别、调用工具和播音。仅部署故宫后台不能替换它自己的对话模型，也不能保证它逐字照读工具结果。

## 配置与启动

在运行后台和桥接的电脑上，可把以下值放进被 Git 忽略的 `.env.stackchan.local`。环境变量优先；已在 `.env.local` 定义的同名值不会被此文件覆盖，避免重复配置。

```env
XIAOZHI_MCP_ENDPOINT=wss://api.xiaozhi.me/mcp/?token=replace_with_new_token
ENABLE_STACKCHAN_MCP_BRIDGE=true
STACKCHAN_SESSION_ID=hall-01
DEVICE_API_TOKEN=replace_with_a_long_random_secret
STACKCHAN_BACKEND_URL=http://127.0.0.1:8000
```

安装 `requirements.txt` 后启动后台：

```powershell
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

后台会在 `ENABLE_STACKCHAN_MCP_BRIDGE=true` 时自动启动桥接，不能再重复运行 `xiaozhi_mcp_bridge.py`。若手动单独运行桥接，请让后台的该开关保持 `false`。

同一个首页可选「普通参观」或「StackChan 带我参观」。普通参观由电脑播报，不接收展台指令；StackChan 通道自动使用 `STACKCHAN_SESSION_ID`，网页只显示字幕与动画，实体设备负责发声。已有的 `?session=hall-01` 展台链接也可继续使用。小智 MCP 页面应显示工具在线。

`STACKCHAN_BACKEND_URL` 是桥接进程访问后台的地址，不是机器人的 IP。后台和桥接在同一台电脑时可以用回环地址，不需要把服务暴露到局域网；若分开部署，远程后台必须使用 HTTPS。

### Render

把相同变量填入当前 Web Service 的 Environment，保存并重新部署。若桥接与后台同服务运行，可以不设置 `STACKCHAN_BACKEND_URL`，默认使用 `127.0.0.1:$PORT`；不要把本地的 `8000` 固定端口照搬到 Render。

网页用 `https://your-service.onrender.com/?session=hall-01`。免费实例休眠会导致 MCP 断线，演示前先打开网页唤醒，再确认工具在线。网页部署成功不等于真机语音联调成功。

启用内置桥接时，若未配置 `DEVICE_API_TOKEN`，后台会生成一个进程内随机令牌并只传给子适配器；普通文字和设备转述不需要额外手工分发此密钥。若要接入自定义固件的上传或播放回执，需显式设置持久的 `DEVICE_API_TOKEN`，并安全配置到设备。重启后进程内令牌会变化。关闭桥接且没有令牌时，设备写接口仍默认拒绝访问。

所有密钥只放服务端或经过适配的设备。不要把 DeepSeek Key、`DEVICE_API_TOKEN` 或完整 MCP Endpoint 放进网页、模型提示词、截图或 Git。

## 设备侧工具规则

在小智角色设置中，可补充以下不含密钥的规则：

> 你是故宫角色与现实游客交流的身体，不是转述员。故宫展馆、文物讲解、点名历史人物，以及“你是谁”“继续讲”等追问，都调用 palace_museum_guide，传入游客原问题。只原样说出工具 content 的台词，不加“乾隆皇帝：”“唐英：”“某某说”“我来转述”，不自行续写历史事实，也不朗读 structuredContent 的 JSON。未明确换人时不指定 target_character_id，让后台沿用当前角色。未明确选文物时不要猜第一件。工具失败就说明暂未接通，不编造回答。工具返回不等于已播放完成。

> 当 structuredContent 中 needs_observation=true 时，先读出角色的单次拍照征询。游客同意后，若设备原生相机工具可用，调用它观察眼前器物；再调用 palace_visual_guide，传入原问题、observation_request_id 对应的 request_id、相机实际返回的可见细节。不能把游客说的话冒充相机结果。相机不可用、游客不同意或识别失败时，不能编造画面，也不能自行拍照重试。角色自然回应可见细节，不在台词前加“据设备转述”；后台仍记录 device_reported_text 和 image_seen=false，不声称云端收到了原图。游客询问信息来源时如实解释。

### 直接发声与角色保持

- 五个工具使用标准 MCP `CallToolResult`：`content` 只有可说出的文本，`structuredContent` 保留流程和角色信息，不再把整份状态 JSON 作为文本返回。
- 后台 `speech_text` 与 `text` 均为无姓名标签的台词。`turns` 仍带姓名和句 ID，供网页分角色展示，不影响已经修好的布局。
- `active_role_id` 记录本轮最后发言的人。同一场景中继续追问沿用此人；明确点名优先，切馆、换文物、网页重选或轮次中断后重新路由。多角色的必要委托仍由原有导演规则决定。
- 点名参数兼容角色登记表中的中文姓名和内部 ID：如 `乾隆`、`乾隆皇帝`、`qianlong` 均归一为同一角色。明确点名优先于上轮讲解者；未知或不能发言的角色仍会被拒绝。跨馆专属角色可以受邀到场，但本馆专业解释由本馆讲解者负责。
- 网页与 MCP 共用角色分派、馆藏资料范围和回答核对。没有明确提问殿宇旧用途，不检索建筑沿革；比较和回忆须由明确提问触发，参观记录不作史实。
- 问当前场馆或故人在哪、在忙什么，由 StackChan 直接读配对会话，不交给上一位讲解者猜；查完可继续与原讲解者对话。工具只接收本轮游客原话。新问题不注入旧对话，明确追问才取同馆同选品的对话；明确回顾仍可读取参观记录。切馆或返回地图会结束旧馆的陪同。
- 语音开场按顺序交付 StackChan 自我介绍、故人庭各角色的预写台词和最后的选馆提问。说出馆名即可进入展馆。设备应读完工具 `content` 再等待游客回复；收到完整内容本身不证明实机已经读完。
- 工具失败不再统一称为配对失败。结构化结果含安全分类 `reason` 和 `http_status`，日志记录相同分类；不返回原始上游报错或凭据。App 显示在线只确认桥接连接，不代表每次讲解成功。
- 相机识别结果仍是观察数据，不是历史事实。自然的第一人称台词不等于云端拿到了原图，也不代表设备动作和播音已完成。
- MCP 返回的是发声协议，不能强制替换小智宿主模型或固件。如果实机仍加转述前缀，把上面的规则加入 App 的 AI Agent Config 后复测。角色声线切换不属于本次改动。

## 五个 MCP 工具

| 工具 | 职责 |
| --- | --- |
| `palace_museum_guide` | 角色讲解；需要观察时只征询一次拍照，不直接拍摄 |
| `palace_request_observation` | 提出单次观察请求，等待游客授权 |
| `palace_observation_status` | 读取当次观察状态，不触发相机 |
| `palace_visual_guide` | 使用真实照片观察或明确标注的设备转述生成角色讲解 |
| `palace_device_status` | 查看云端配置；真机在线、拍照和回执未验收时返回未知或 false |

没有授权、拍照完成或播音完成的模型工具。设备确认仅走鉴权接口，不能由大模型写一段文字冒充回执。

## 单次摄像头观察

### 出厂固件：先串联原生视觉

对设备说“唐英，看看我手里的杯子”。故宫后台先生成授权征询，MCP 返回 `needs_observation` 与请求 ID。游客同意后，由小智调用其原生拍照工具，再把识别文字交给 `palace_visual_guide`。

此路径不改固件，但仍要实测小智是否按顺序调用两个工具。云端只收到识别文字时标记 `source=device_reported_text`、`image_seen=false`，不能声称自己的 DeepSeek 看到了原图。设备的唤醒、小智主模型和原生视觉服务仍由其平台配置管理。

### 云端视觉：先用网页照片验收

网页进入展馆后，在“更多 → 实物观察”选择一张照片，勾选单次提交授权并分析。照片送入当前配置的 `deepseek-flash`，再把结构化可见细节交给现有角色编排。浏览器没有设备控制密钥，也不能为 StackChan 相机授权。

- 仅支持单张 JPEG、PNG、WebP，不超过 2 MB、200 万像素；拒绝动画、损坏文件和不符合要求的识别结果。
- 重新编码移除 EXIF/GPS 后发送视觉模型，关闭视觉步骤的思考模式并限制输出预算。讲解步骤保留原有思考配置。
- 项目不保存照片原图，不生成公开图片 URL；仅保留短期结构化观察与图片哈希、尺寸。第三方模型服务的数据处理遵循其自身政策，不承诺服务商立即删除。
- 观察有效期三分钟，绑定展馆、文物和场景代次；换馆后再回来也不能复用旧照片。模型等待期间取消或换馆会丢弃迟到结果。
- 只谈形状、颜色、表面细节及不确定之处，不进行人脸识别、身份分析或年代、真伪、价格鉴定，不自动认定为某件馆藏。

### 真机原图上传：协议已提供，固件兼容性待验收

| 接口 | 约束 |
| --- | --- |
| `POST /api/stackchan/camera/request` | 设备鉴权，只创建 `awaiting_consent` 请求 |
| `POST /api/stackchan/camera/consent` | 设备鉴权且实际取得游客单次同意后报告，不暴露为模型工具 |
| `GET /api/stackchan/camera/commands?session_id=...` | 只有授权后的同一请求返回 `capture_once`；设备按请求 ID 去重 |
| `POST /api/stackchan/camera/upload?session_id=...&request_id=...` | 设备鉴权、请求有效且已授权；HTTP body 为图片原始字节 |
| `POST /api/stackchan/camera/report` | 只记录设备转述，不能升级成收到照片 |
| `GET /api/world/camera/state?session_id=...` | 网页只获取状态，不返回照片或原始识别描述 |
| `POST /api/world/camera/cancel` | 取消观察；是请求失效，不宣称物理相机已经停止 |

`camera/consent` 的 JSON 字段为 `session_id`、`request_id`、`approved`；设备鉴权头为 `X-Device-Token`。原图上传成功后，返回的 `observation.id` 可传给 `palace_museum_guide` 的 `observation_id`。网页照片接口只接受浏览器上传来源，并要求 `X-Camera-Consent: single-photo`，不能用它代替设备授权。

现有 MCP Endpoint 是小智调用我们工具的连接入口，不等于我们已取得远程设备相机控制权。小智的设备工具调用 API 还需单独权限；本版不擅自修改官方视觉 URL、刷固件或自动调用远程相机。

推荐实测问题：

- 网页陶瓷馆总览：“请讲解当前展馆。”应保持总览，不跳到新石器陶器。
- 网页选清宫御用瓷：“乾隆，这是你亲手烧的吗？”应区分帝王要求与工匠制作。
- “唐英，讲讲这件瓷器的制作。”应由唐英视角解释当前选品。
- “乾隆，你是谁？”然后“那你怎么看？”应保持乾隆，不读姓名标签；“换唐英回答，你是谁？”再切到唐英。
- “唐英，看看我手里的杯子。”同意并完成真实观察后，应直接回应形状、颜色等，不先读“唐英说”或“据设备转述”。没有真实结果不能描述画面。
- “请带我看钟表馆。”网页应跟随切馆，不沿用上一件瓷器。

## 协议与播放回执

| 接口 | 用途 | 鉴权 |
| --- | --- | --- |
| `POST /api/stackchan/guide` | 复用会客厅生成本轮角色台词 | 必须有 `X-Device-Token` |
| `GET /api/stackchan/state?session_id=...` | 网页读取已提交台词与最近回执 | 同现有匿名网页会话读取机制 |
| `GET /api/stackchan/commands?session_id=...` | 支持新协议的固件获取 `speak/stop/idle` | 必须有 `X-Device-Token` |
| `POST /api/stackchan/playback-ack` | 支持新协议的固件报告真实播放状态 | v2 必须有 `X-Device-Token` |

`guide` 返回 `schema_version=2`、`event_id`、`turn_id` 和 `turns`。每句包含 `speaker_id`、`display_name`、`text`、`delivery_id`。工具请求可带 `request_id`，在最近一轮仍有效且内容相同时复用结果；不承诺跨重启或并发请求的全局 exactly-once。

初始状态为 `delivery_status=submitted`、`playback_acknowledged=false`。这只说明台词已交给工具链，不能记成游客已经听完。

支持回执的固件需在真实音频事件触发时发送：

```json
{
  "session_id": "hall-01",
  "event_id": "backend-issued-event-id",
  "line_id": "backend-issued-delivery-id",
  "status": "started"
}
```

- 音频真正开始后报 `started`，该句播放结束报 `completed`，中断或失败报 `interrupted/failed`。
- 未开始的句子不能直接报完成；未知句 ID、过期轮次、跨馆旧文物和错误 token 会被拒绝。
- `commands` 包含逐句 `line_statuses`。固件必须用事件和句 ID 去重，不得每次轮询都重播；一条完成不等于后续所有句子完成。
- 网页切馆、换文物或中断后旧轮次失效，命令返回 `stop`。这是停止请求，只有固件消费它才可能停止真机声音。
- 不暴露“上报完成”的 MCP 工具，不允许大模型伪造设备回执；浏览器不能代替设备确认实体音频已播放。
- 没有上述固件能力时，仍可测试 MCP 文本返回与网页显示，但网页必须显示“尚无实际播放回执”。

## 当前不做的能力

不注册舵机、动作、表情、灯光、音量、重启或网络设置。观察请求不等于拍照执行，不做持续录像。网页主动推送音频、角色声线切换、逐字音画同步也不属于这版已实现能力。

展台入口同样会显示开场剧情，但当前小智 MCP 接入点不会因网页提问或点击选项而主动唤醒设备。这些网页操作只显示台词；设备语音仍由设备发起的对话触发。

## 真机 code 53 排查

若 Test Service 显示小智 OTA/configuration 已连接，而 M5Stack Device API 返回 HTTP 200 / code 53，说明网络请求到达，但 M5Stack 业务校验未通过，不能据此判断故宫后台或 DeepSeek Key 错误。

[M5Stack 官方仓库 issue #134](https://github.com/m5stack/StackChan/issues/134) 有同样现象：维护者确认公开源码的鉴权函数为占位实现，自编译固件不能直接保留官方 M5Stack 服务鉴权；AI Agent 的小智连接独立，可能仍可正常使用。此原因只在对应固件条件下成立，不代表所有 code 53 都是自编译导致。

先确认固件来源、正常 AI Agent 能否对话、绑定的是哪一平台；不要先解绑、恢复出厂或刷机。我们自己的 MCP 工具也不能修复 M5Stack 官方服务的鉴权。

## 验收边界

- `tests/test_stackchan.py`：后台协议、角色与事实核验复用、会话绑定、鉴权、回执与停止状态；使用真实 MCP stdio 握手和工具调用，后台为本地测试替身。
- `tests/stackchan_room.cjs`：真实本地后台加模拟设备，检查网页同步、不重复申请网页语音、播放回执及关闭后的停止命令。
- `tests/test_vision.py`：授权、照片校验、真实图片输入格式、来源标记、过期、场景隔离、并发丢弃与不伪造结果。
- `tests/camera_observer.cjs`：1440、390、320 三档宽度，单次提交授权、失败不生成观察、角色接续、换馆清除与照片预览；视觉供应商和角色回答使用测试替身。
- 另用一张人工生成的蓝色色块实测官方 DeepSeek 图片输入和 JSON 观察结果成功；这验证模型接入，不代表真机相机已接通。
- 云站部署后，使用独立匿名测试会话上传人工生成的蓝色圆形图片，真实视觉分析与唐英角色回答均成功，最终 `source=llm`、`image_seen=true`、`observation_source=browser_upload`。未调用真机相机或扬声器，测试观察随后取消。
- `tests/cloud_camera_smoke.cjs` 是显式启用的付费接口烟测，不加入默认 CI；设置 `CLOUD_CAMERA_SMOKE_URL` 为待测 HTTPS 服务后手动执行。它仅上传人工图形，不使用真人照片。
- 以上不涉及真实设备、小智公网工具路由或真实扬声器。真机还需验证：能唤醒对话、工具在线、问题触发工具、当前文物一致、网页收到回答、实体确实发声，以及固件是否提供真实回执。
