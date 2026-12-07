# StackChan MCP 安全讲解接入

这个项目通过小智/StackChan 的 MCP Endpoint 暴露一个“故宫讲解员”工具。当前版本只做文字讲解，不做任何硬件动作控制。

## 安全边界

- 只注册一个 MCP 工具：`palace_museum_guide`。
- 工具只返回讲解文本。
- 不注册、不调用舵机、动作、表情、灯光、音量、重启、网络设置等硬件控制能力。
- MCP WebSocket 地址和 token 只能放在 `.env.local` 或云端环境变量里，不要提交到 GitHub。
- 如果 token 已经出现在聊天或截图中，建议重新生成后再使用。

## 本地启动

在 `.env.local` 中加入：

```env
XIAOZHI_MCP_ENDPOINT=wss://api.xiaozhi.me/mcp/?token=replace_with_your_new_token
ENABLE_STACKCHAN_MCP_BRIDGE=true
STACKCHAN_SESSION_ID=hall-01
DEFAULT_SESSION_ID=public-demo
```

安装依赖：

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

启动桥接：

```bash
python xiaozhi_mcp_bridge.py
```

连接成功后，小智/StackChan MCP 页面应显示 Online。

## Render 云端启动

如果希望电脑不运行本地脚本，也能直接对 StackChan 说话触发讲解，需要让已部署的 Render Web Service 自动启动 MCP 桥接。

在 Render 当前 Web Service 的 Environment Variables 中加入：

```env
XIAOZHI_MCP_ENDPOINT=你的 StackChan MCP wss 地址
ENABLE_STACKCHAN_MCP_BRIDGE=true
STACKCHAN_SESSION_ID=hall-01
TRUST_PROXY_HEADERS=true
```

重新部署后，网页服务启动时会在后台连接小智 MCP。由于 Render 免费 Web Service 可能在空闲时休眠，录制演示前建议先打开网页唤醒服务，再确认 StackChan MCP 页面为 Online。

## 会话联动

设备模拟页会同时显示“当前网页会话”和“展台会话”。可以直接点击“使用展台会话”让网页切换到 `STACKCHAN_SESSION_ID`，也可以复制带 `?session=` 的配对链接。

要让某台展台的 StackChan 只跟随对应网页，也可以手动打开：

```text
https://your-service-name.onrender.com/?session=hall-01
```

并将 StackChan 环境变量设为：

```env
STACKCHAN_SESSION_ID=hall-01
```

工具也支持可选的 `session_id` 参数。不同展台应使用不同会话，避免互相切馆。

如果设备接口需要单独鉴权，在服务端设置 `DEVICE_API_TOKEN`，设备请求需携带：

```http
X-Device-Token: your-shared-device-token
```

启用该变量后，未携带令牌的 `/api/device/chat` 请求会返回 `401`。

## 触发示例

可以对 StackChan 说：

- 请做故宫讲解员，讲解钟表馆。
- 讲解活动机械钟。
- 请介绍这件文物为什么重要。
- 带我看乾清宫原状陈列。

设备侧 AI 应调用 `palace_museum_guide`，拿到一段短讲解文本，再用 StackChan 自己的语音链路说出来。
