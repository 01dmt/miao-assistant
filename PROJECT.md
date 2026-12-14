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

## SQLite 与采集账号绑定

- 服务启动时迁移数据库。只有看板启动端可以启用 WAL。确认数据库和所有读写进程都在同一宿主机，且数据库位于该机的本地文件系统后，把 `MIAO_SQLITE_LOCAL_STORAGE` 设为该数据库的绝对路径，提供给看板和独立写入进程。SQLite 运行时还需包含 WAL-reset 修复（3.51.3 起，或 3.50.7、3.44.6 系列修复版本）。有供应商公告或发行版补丁证明运行时已回补时，可以把 `MIAO_SQLITE_WAL_RESET_BACKPORT` 设为 Python 的 `sqlite3.sqlite_version`。已有 WAL 库在条件不符时拒绝启动或写入，日志模式不会在线切换。
- 主服务默认在北京时间 00:20–00:55 的采集空闲时段把数据库热备到同级 `backups/` 目录。可在服务启动环境中设置 `MIAO_ENABLE_BACKUP=0` 关闭（包括 Mac）。
- 多店库取数前，通过既有 `POST /api/auth/config` 或 Python 的 `auth.save_auth_config` 配置当前平台的 `shop` 和 `shop_uid`。`shop` 使用本地店铺名，`shop_uid` 使用当前账号在生意参谋返回的 `mainUserId`（兼容 `runAsUserId`），两者都需要与实际登录账号核对。换店时先完成浏览器登录，再更新这一对绑定。补日结可在 `POST /api/sync/backfill_daily` 的 JSON 中传入 `shop`。
- 同一路径的采集及应用内账号操作共用数据库旁的 `.collection.lock` 文件。可用 `collection_is_busy(db_path)` 观察忙闲，需在整个操作内排除采集时用 `try_acquire_collection_lock(db_path)` 保持句柄开启。锁文件可在空闲时继续留在磁盘。
- 采集核对取数桥、浏览器配置、实时店铺资料和接口响应中的卖家标识。部分万相台响应未返回卖家标识，部分旧单店配置也没有独立账号标识。浏览器外部手工换号不受此锁约束，在两次核验之间换号并换回无法由这些接口可靠识别。采集中应保持浏览器登录状态稳定。
- 千牛评价多店使用 `miao.reviews.bind_shop(db_path, shop=..., tenant_id=..., instance_id=...)`。确认千牛操作员仅服务该店后，可人工登记 `bind_shop(db_path, shop=..., uid=..., instance_id=..., single_shop=True)`。UID 使用取数桥报告的 `who.uid`，实例用该 Chrome 取数桥编号。单店绑定在取数前和写入前核验数据库及账号配置，出现第二家店须改用店铺 ID 绑定。旧版扩展在两次 UID 一致时省略 `whoAfter`，单店模式依赖这一协议；多店模式要求独立的前后店铺身份。

## 后续改造计划
- **NAS 24 小时 Docker 部署**：支持 `--host 0.0.0.0`（可选访问密码）与 `docker-compose.yml`（喵助理容器 + KasmVNC 网页版 Chromium 容器共享 `127.0.0.1` 网络，配合独立只读子账号 + Bark 掉登录/滑块告警）。
- **评价与竞品模块扩展**：待获取完整版 `shopdata`（`qianniu` / `voc` / `dmp`）后，接入按商品 ID 查评价与差评监控能力。
- **通知渠道持续优化**：进一步打磨 Bark 手机端简报排版，并按需扩展企业微信 / 飞书 / 钉钉渠道。
