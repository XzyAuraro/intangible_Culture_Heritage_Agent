# 集成分支与 Render 部署操作说明

## 分支关系

不改我们的工作分支，也不让队友直接提交到我们的工作分支：

```text
最新 origin/main
    ├─ feat/teammate-*                  队友并行修改
    └─ feat/roadshow-mobile-performance 我们的并行修改
                 │
                 └─ integration/roadshow-20261213 合并与验收
                              │ 测试通过
                              └─ main → Render → 原正式网址
```

我们的工作分支：

```text
feat/roadshow-mobile-performance
```

该分支继续保持独立，只包含网页端路演性能、手机布局、语音重试和 StackChan 手机桌宠修改。

## 队友需要执行的步骤

### 1. 拉取所有远端分支

```bash
git fetch origin --prune
```

### 2. 从最新 main 创建集成分支

```bash
git switch -c integration/roadshow-20261213 origin/main
```

集成分支必须从最新 `origin/main` 创建，这样队友已有的 MCP、摄像头和设备配对修改会保留。

### 3. 合并我们的路演分支

```bash
git merge --no-ff origin/feat/roadshow-mobile-performance
```

如果出现冲突，在集成分支里解决。不要修改或强推 `feat/roadshow-mobile-performance`。

重点保留：

- 队友已有的 MCP、摄像头和设备配对逻辑；
- 我们的缓存头、会话限流、语音重试；
- 手机版地图的正式版背景和布局；
- 手机 StackChan 桌宠；
- 双方的测试用例。

### 4. 运行测试

```bash
.venv/bin/python -m pytest -q
```

再运行：

```bash
TEST_BASE_URL=http://127.0.0.1:8024 \
PLAYWRIGHT_CHROME_PATH="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
MULTI_DEVICE_COUNT=20 \
node tests/multi_device_smoke.cjs
```

确认集成分支测试通过后推送：

```bash
git push -u origin integration/roadshow-20261213
```

### 5. 集成分支验收后更新 main

集成分支用于双方代码合并和联调，不应长期代替 `main`。

完成测试后，在 GitHub 创建 Pull Request：

```text
源分支：integration/roadshow-20261213
目标分支：main
```

合并后，最终线上版本以 `main` 为准。

## 队友之后的修改提交到哪里

队友不要提交到：

```text
feat/roadshow-mobile-performance
```

队友应从集成分支创建自己的工作分支：

```bash
git switch -c feat/teammate-mcp-roadshow integration/roadshow-20261213
```

完成修改后：

```bash
git add <本次修改的文件>
git commit -m "说明本次修改"
git push -u origin feat/teammate-mcp-roadshow
```

然后在 GitHub 发起 Pull Request，目标分支选择：

```text
integration/roadshow-20261213
```

PR 合并后，先进入集成分支联调。集成分支验收通过并合并到 `main` 后，再由 Render 部署正式版本。

## Render 操作

1. 登录 Render。
2. 打开现有服务 `intangible-culture-heritage-agent`。
3. 进入 `Settings`。
4. 找到 `Build & Deploy`。
5. 如需提前验收集成分支，暂时把 `Branch` 改为：

```text
integration/roadshow-20261213
```

6. 保存。
7. 点击 `Manual Deploy`，等待状态变为 `Live`。
8. 验收通过、集成分支已合入 `main` 后，把 Branch 改回：

```text
main
```

9. 再次点击 `Manual Deploy`。
10. 等待状态变为 `Live`。

继续使用原来的正式网址：

```text
https://intangible-culture-heritage-agent.onrender.com/
```

不要修改数据库、API 密钥和其它环境变量。

临时部署集成分支只用于验收；正式线上版本最终必须由 `main` 部署。

## 部署后预热

```bash
python scripts/warm_roadshow_cache.py \
  --base-url https://intangible-culture-heritage-agent.onrender.com
```

预热完成后再让手机设备接入。

## 回滚

部署前记录 Render 原来的 Branch。需要回滚时：

1. 把 Branch 改回原来的分支；
2. 执行一次 `Manual Deploy`。
