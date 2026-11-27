# 🐱 喵助理（Miao Assistant）

面向淘宝/天猫单店运营的本地只读实时数据工作台与 AI 数据助手：一套 SQLite 语义查询层，同时服务 **本地看板** 与 **AI Agent（MCP）**。

> 👉 **第一次使用？**
> - **让 AI Agent 自动帮你部署与对接（推荐）**：请直接让你的 Agent 阅读 **[AGENT_SETUP.md](AGENT_SETUP.md)**
> - **手动 5 分钟上手**：请阅读 **[新手首次使用指南（GUIDE.md）](GUIDE.md)**

## 核心能力
- **关注商品 · 小时监控**：手动增删关注商品，每整点自动采集单品总览、无线端实时流量来源（聚焦手淘搜索-商品及其他）与万相台计划实时（直通车/人群/全站花费、点击、直接成交笔数 `alipayDirNum`、加购、收藏），支持 **累计数据 / 增量模式** 一键切换。
- **小时异动提醒**：自动识别高花费零直接成交、花费突增、手淘搜索起量、高访客零支付，支持在看板里直接微调阈值。
- **采集中心（自定义配置）**：列出已探明边界的 6 大只读纯 API 能力，可自由组合新建/编辑自定义采集任务、开关整点自动调度，并支持在看板右上角一键 **「立即采集」**。
- **本地 MCP 服务**：让 Claude Code / Codex / Cursor / Antigravity 直接秒查本地库（零风控、零等待）。

## 快速使用

```sh
# 1. 启动喵助理看板（默认 http://127.0.0.1:4320/）
./scripts/miao.sh start --open

# 2. 管理关注商品
./scripts/miao.sh watch list
./scripts/miao.sh watch add <商品ID> 主推款
./scripts/miao.sh watch remove <商品ID>

# 3. 手动立即跑一次关注商品采集
./scripts/miao.sh sync

# 4. 管理整点定时任务（01:00 ~ 23:00，排除 00:00）
./scripts/miao.sh schedule status
./scripts/miao.sh schedule logs

# 5. 自检或启动本地 MCP 服务
./scripts/miao.sh mcp --check
```

## 接入 AI 助手（MCP 配置示例）

在你的 AI 客户端 MCP 配置中添加：

```json
{
  "mcpServers": {
    "miao-assistant": {
      "command": "/path/to/miao-assistant/scripts/miao.sh",
      "args": ["mcp"]
    }
  }
}
```
