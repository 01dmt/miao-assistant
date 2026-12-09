# 喵助理（Miao Assistant）项目规范

- **只读取数**：底层复用相邻目录的 `alimama` 与 `sycm-cli` 取数通道，绝不向电商平台发起任何写操作、调价或开关变更。
- **本地隐私**：数据库与采集日志存放在被 Git 忽略的 `data/` 目录（权限 `0700` / `0600`）；凭证、Cookie、Token 不入库、不入日志。
- **口径严谨**：
  - 历史日结与盘中累计快照分离保存，不跨快照相加；
  - 缺失整点或未开启推广显示 `—` / `null`，绝不填 0；
  - 广告成交统一区分万相台「直接成交笔数 (`alipayDirNum`)」与总归因成交，搜索渠道默认聚焦「手淘搜索-商品及其他」。
- **技术栈**：核心查询、采集调度、本地 Web 服务均使用 Python 标准库 + SQLite（零重型依赖），MCP 服务复用同一套语义查询层 `miao/query.py`。

## 运行与发布规范（Mac 测试端 + Unraid NAS 生产端）
- **看板归属区分**：本仓库（`miao-assistant`，`:4320`）是用户日常使用的「喵助理」看板；相邻目录 `../alimama` 中的 `scripts/shop_dashboard.py`（`:4310`）为早期旧版看板。所有看板菜单与界面改动（如「关注商品」下的 `小时报 / 日报 / SKU / 标题 / 投流`）均应在本仓库开发并重启 Mac `:4320` 验证。
- **Mac（本机）**：**仅作为开发与测试端**，严禁开启任何自动定时采集（包括外部 `launchd` 整点任务与 `miao.server` 内置整点/日结调度），防止与 NAS 生产端同时高频请求打爆淘宝/生意参谋/万相台风控，以及产生重复 Bark 通知。
  - 本机常驻看板启动必须携带 `MIAO_ENABLE_HOURLY_SCHEDULER=0` 与 `MIAO_ENABLE_DAILY_SCHEDULER=0`（见 `~/Library/LaunchAgents/com.miao.assistant.server.plist`），且本机 `sync_jobs` 应关闭整点计划勾选（`schedule_hourly=0`）；
  - 开发调试采集功能时仅按需手动触发单次采集，不启用无人值守定时跑数。
- **Unraid NAS（`codex-unraid` / `10.10.10.3`）**：作为 24 小时生产端，目录 `/mnt/user/appdata/miao-assistant`，运行 `miao-chromium`（`:4321` HTTPS）+ `miao-assistant`（`:4320`），承担整点采集、09:05/12:05 自动日结与 Bark 推送。
- **发布流程**：新功能先在 Mac 本地测试验证通过后，再通过 `./scripts/publish.sh <版本> "<说明>" --push` 发布给共享朋友，并通过 `./scripts/deploy_nas.sh`（或在 NAS 网页点「一键更新」）上线到 NAS 生产端（严格不覆盖 NAS `data/`）。

## 后续改造计划
- **NAS 24 小时 Docker 部署**：支持 `--host 0.0.0.0`（可选访问密码）与 `docker-compose.yml`（喵助理容器 + KasmVNC 网页版 Chromium 容器共享 `127.0.0.1` 网络，配合独立只读子账号 + Bark 掉登录/滑块告警）。
- **评价与竞品模块扩展**：待获取完整版 `shopdata`（`qianniu` / `voc` / `dmp`）后，接入按商品 ID 查评价与差评监控能力。
- **通知渠道持续优化**：进一步打磨 Bark 手机端简报排版，并按需扩展企业微信 / 飞书 / 钉钉渠道。
