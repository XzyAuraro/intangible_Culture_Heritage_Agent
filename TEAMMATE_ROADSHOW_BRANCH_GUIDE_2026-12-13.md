# 路演移动端性能分支交接说明

## 分支说明

- 分支名称：`feat/roadshow-mobile-performance`
- 分支基线：`500b198`
- 本分支只包含网页端路演性能、手机端布局、语音重试和 StackChan 手机桌宠相关修改。
- 本分支没有合并 `origin/main` 上后续新增的 MCP 测试和 MCP 实现修改。
- 本分支不会修改或覆盖 `main`。

远端 `main` 当前可能已有更新的 MCP 提交。这些提交没有进入本分支，后续如果要做集成，应另建集成分支处理，不要直接覆盖任何一侧。

## 本分支包含的修改

### 图片与首屏加载

- 删除未使用的 1.6 MB `arrival.png` 预加载。
- Service Worker 首次安装只缓存小型应用外壳，不再同时预下载全部地图、展馆和人物资源。
- 为入口、序章、默认展厅和九个展馆新增轻量 WebP。
- 新增手机端 `*-mobile.webp` 和人物 `*-thumb.webp`。
- 地图背景继续使用线上正式版的 `palace-map-generated.webp` 和原有移动端布局，没有替换地图设计。

### 缓存与 CDN

- `/assets/*`：7 天公共缓存。
- `/static/*`：哈希语音文件 30 天 immutable 缓存。
- `/web/*`：1 天缓存和 stale-while-revalidate。
- 首页和 `sw.js`：每次重新验证。
- 同时输出 `CDN-Cache-Control` 与 `Cloudflare-CDN-Cache-Control`。

### 语音

- 台词立即显示，不再等待音频进入可播放状态。
- 取消前端 5 秒语音硬超时。
- 音频加载完成后自动播放。
- 前端 TTS 临时失败最多重试 3 次。
- Edge TTS 合成失败最多重试 2 次。
- Edge TTS 全局并发上限为 6。

### 多设备

- 所有 `/api/` 请求携带 `X-Session-ID`。
- 限流按访客会话计算，不按同一场馆的公共 IP 计算。
- 手机状态写入额度为 600 次/分钟/会话。
- TTS 额度为 240 次/分钟/会话。
- 已通过 20 台手机同时接入模拟。

### 手机端 StackChan

- 手机端 StackChan 是可拖动桌宠。
- 默认收起气泡，避免遮挡展馆入口。
- 点击 StackChan 显示或收起当前气泡。
- 气泡会自动调整到桌宠上方或下方，并保持在屏幕范围内。
- 拖动后的位置按屏幕比例保存在本地。
- 桌面端 StackChan 的布局和交互保持不变。

## 队友本地查看

拉取分支：

```bash
git fetch origin
git switch feat/roadshow-mobile-performance
git pull --ff-only
```

启动本地测试：

```bash
.venv/bin/python -m uvicorn app:app --host 0.0.0.0 --port 8024
```

手机访问：

```text
http://<当前电脑的局域网 IP>:8024
```

每台手机使用独立会话即可：

```text
http://<当前电脑的局域网 IP>:8024/?session=phone1
http://<当前电脑的局域网 IP>:8024/?session=phone2
```

## 测试方法

后端测试：

```bash
.venv/bin/python -m pytest -q
```

20 台手机并发模拟：

```bash
TEST_BASE_URL=http://<局域网 IP>:8024 \
PLAYWRIGHT_CHROME_PATH="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
MULTI_DEVICE_COUNT=20 \
node tests/multi_device_smoke.cjs
```

手机 StackChan 桌宠：

```bash
TEST_BASE_URL=http://<局域网 IP>:8024 \
PLAYWRIGHT_CHROME_PATH="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
node tests/mobile_stackchan_pet.cjs
```

语音临时失败自动恢复：

```bash
TEST_BASE_URL=http://<局域网 IP>:8024 \
PLAYWRIGHT_CHROME_PATH="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
node tests/voice_retry.cjs
```

## 路演前预热

正式部署该分支后，在联网终端执行：

```bash
python scripts/warm_roadshow_cache.py \
  --base-url https://intangible-culture-heritage-agent.onrender.com
```

预热内容包括：

- 应用脚本和样式；
- 桌面与手机图片；
- 人物缩略立绘；
- 序章固定语音和 MP3 文件。

预热完成后再让 20 台手机接入。

## 集成原则

- 本分支不自动合并最新 `main`。
- 如后续需要与 MCP 分支集成，另建 `integration/*` 分支。
- 合并时保留队友的 MCP、摄像头、设备配对和讲解路由实现。
- 合并后重新运行完整后端测试和手机端测试。
- 测试未完成前不要把集成分支直接部署到正式环境。

## 结果文件

完整性能改动和原因见：

```text
ROADSHOW_PERFORMANCE_2026-12-13.md
```
