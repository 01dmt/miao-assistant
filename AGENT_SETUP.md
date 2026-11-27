# 🤖 给 AI Agent 的快速对接与部署指南（喵助理）

如果你是帮用户部署并对接 **喵助理（Miao Assistant）** 的 AI Agent，请按以下步骤执行。本项目**严格只读电商平台、零外部 Python 重依赖、所有数据存本地 SQLite**。

---

## 1. 架构与依赖关系

喵助理本身只依赖 Python 3.9+ 标准库（MCP 服务需 Python 3.10+ 和 `mcp~=2.3`，通过 `uv` 自动按需拉取）。
底层数据抓取通过调用同级目录的开源只读 CLI 工具完成：
- `../alimama`（[alimama-cli](https://github.com/rakei076/alimama-cli)，负责万相台接口与「taobao-cli 取数桥」浏览器扩展）
- `../sycm-cli`（同作者的生意参谋模块，可通过 `alimama` 的 `scripts/tb.sh modules enable sycm` 安装，或独立放在同级目录）

如果这两个目录不在同级路径，设置环境变量即可：
```sh
export MIAO_ALIMAMA_ROOT="/path/to/alimama"
export MIAO_SYCM_ROOT="/path/to/sycm-cli"
export MIAO_EXTENSION_ID=""   # 留空自动匹配浏览器当前取数桥插件，或填入 32 位扩展 ID
```

---

## 2. 首次部署步骤（Agent 执行清单）

### Step 1：检查环境与底层 CLI
1. 确认 `python3` 可用（macOS / Linux / Windows 均可）；如需接入 MCP，确认已安装 `uv`。
2. 确认用户的 Chrome / Edge / Ego Lite 已加载取数桥插件（目录在 `<alimama>/extension/unpacked`），并且用户已在该浏览器登录：
   - 万相台：`https://one.alimama.com`
   - 生意参谋：`https://sycm.taobao.com`

### Step 2：初始化并启动喵助理看板
首次启动会自动在 `data/miao.sqlite3` 创建全部表结构与默认采集任务（无需手动建库）：
```sh
cd /path/to/miao-assistant
chmod +x scripts/*.sh
./scripts/miao.sh start --port 4320 --open
```
> Windows 可直接运行：`set PYTHONPATH=. && python -m miao.server --port 4320 --open`

### Step 3：检测账号与取数桥连接
打开看板 **http://127.0.0.1:4320/** → 左侧 **「账号与连接」**：
- 配置取数方式（推荐 `extension` 取数桥插件，扩展 ID 留空自动匹配）；
- 点击 **「保存并立即检测」**，确认万相台与生意参谋两项均显示「已连通」。
- 或在终端用 Python 自检：
  ```sh
  PYTHONPATH=. python3 -c "from miao import auth; print(auth.check_auth_status()['ready'])"
  ```

### Step 4：添加用户的关注商品 & 首次同步
1. 在看板 **「采集中心 → 关注商品配置」** 输入商品 ID 和备注（会自动调生意参谋接口校验 ID 是否属于本店，并抓取商品主图保存）；
   或命令行添加：
   ```sh
   ./scripts/miao.sh watch add <商品ID> <备注名>
   ```
2. **重要**：首次在新店铺使用时，建议在「采集中心」先点一次 **「关注商品深度快照」**（包含 `alimama.promo_units`，用于建立万相台计划 ID 与商品 ID 的映射），再点右上角 **「立即采集」**（执行 `watched_hourly` 3 接口采集）。

### Step 5：开启整点自动采集（每天 01:00–23:00，排除 00:00）
- **macOS**：
  ```sh
  ./scripts/miao.sh schedule install
  ./scripts/miao.sh schedule status
  ```
- **Windows**：用任务计划程序（`schtasks`）配置每小时整点（01:00–23:00）执行：
  ```bat
  python -c "import sys; from miao.collector import run_scheduled_jobs; sys.exit(run_scheduled_jobs())"
  ```

---

## 3. 接入 MCP（让 Agent 直接秒查本地库）

先运行自检：
```sh
./scripts/miao.sh mcp --check
```

在 AI 客户端（Claude Code / Codex / Cursor / Antigravity）的 MCP 配置中添加（把路径替换为用户实际解压路径）：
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

### MCP 提供的 7 个只读工具
| 工具名 | 用途 |
| --- | --- |
| `miao_watched_hourly` | 查询关注商品小时累计与单小时增量（成交额、访客、支付件数/人数、加购、收藏、手淘搜索-商品及其他、直通车/人群/全站花费与直接成交） |
| `miao_alerts` | 获取今日关注商品全部小时异动预警 |
| `miao_shop_overview` | 查询店铺历史大盘汇总与趋势 |
| `miao_products` | 查询商品历史经营与推广表现 |
| `miao_campaigns` | 查询广告计划历史与盘中表现 |
| `miao_data_status` | 查看本地库数据覆盖、关注商品、采集任务与运行日志 |
| `miao_query_sql` | 兜底只读 `SELECT` / `WITH` 查询（最多 500 行） |

---

## 4. 数据口径与安全红线（Agent 必须遵守）
- **严禁写平台**：所有接口严格只读。
- **不存凭证**：Cookie / Token 留在浏览器中，不写入 SQLite 或日志。
- **缺数不填 0**：未采集整点或未开启推广的渠道返回 `null`（展示为 `—`），不可当成 0。
- **口径明确**：
  - 搜索访客 / 搜索成交默认指「手淘搜索-商品及其他」；
  - 直通车 / 人群推广 / 全站推广成交默认指万相台「直接成交笔数 (`alipayDirNum`)」。
