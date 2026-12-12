# Render 部署操作说明

## 部署目标

把 GitHub 分支：

```text
feat/roadshow-mobile-performance
```

部署到现有 Render 服务：

```text
https://intangible-culture-heritage-agent.onrender.com/
```

部署时使用该分支远端的最新提交。

## Render 操作步骤

1. 登录 Render。
2. 打开现有服务 `intangible-culture-heritage-agent`。
3. 进入 `Settings`。
4. 找到 `Build & Deploy`。
5. 将 `Branch` 改为：

```text
feat/roadshow-mobile-performance
```

6. 保存设置。
7. 打开页面右上角的 `Manual Deploy`。
8. 选择 `Deploy latest commit`。
9. 等待状态从 `Deploying` 变为 `Live`。
10. 继续使用原来的正式网址，不需要新建服务或修改域名。

不要修改数据库、API 密钥或其它环境变量。

## 部署后验证

打开：

```text
https://intangible-culture-heritage-agent.onrender.com/
```

确认：

- 首页能正常进入地图。
- 手机端地图背景与现在的正式版一致。
- StackChan 在手机端默认收起气泡，可拖动，点击后显示气泡。
- 进入展馆后文字立即显示。
- 语音超过 5 秒仍会继续等待，不会出现“语音准备超时”。
- 桌面端界面没有变化。

## 路演前预热

部署状态变为 `Live` 后，在联网终端执行：

```bash
python scripts/warm_roadshow_cache.py \
  --base-url https://intangible-culture-heritage-agent.onrender.com
```

完成后即可让 20 台手机接入测试。

## 回滚

如果部署后需要恢复原来的线上版本：

1. 回到 Render 服务的 `Settings`。
2. 把 `Branch` 改回原来的部署分支。
3. 执行一次 `Manual Deploy`。

部署前请记录原来的 Branch 名称，便于回滚。

## 注意事项

该分支是从提交 `500b198` 单独建立的，没有合并 `main` 后续新增的 MCP 提交。按本次要求部署时，应直接部署该分支，不要先合并或覆盖其它分支。
