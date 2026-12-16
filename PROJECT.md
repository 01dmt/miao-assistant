# 喵助理（Miao Assistant）项目规范

- **只读取数**：底层复用相邻目录的 `alimama` 与 `sycm-cli` 取数通道，绝不向电商平台发起任何写操作、调价或开关变更。
- **本地隐私**：数据库与采集日志存放在被 Git 忽略的 `data/` 目录（权限 `0700` / `0600`）；凭证、Cookie、Token 不入库、不入日志。
- **口径严谨**：
  - 历史日结与盘中累计快照分离保存，不跨快照相加；
  - 缺失整点或未开启推广显示 `—` / `null`，绝不填 0；
  - 广告成交统一区分万相台「直接成交笔数 (`alipayDirNum`)」与总归因成交，搜索渠道默认聚焦「手淘搜索-商品及其他」。
- **技术栈**：核心查询、采集调度、本地 Web 服务均使用 Python 标准库 + SQLite（零重型依赖），MCP 服务复用同一套语义查询层 `miao/query.py`。

## 当前基线（截至 v1.0.42）

- **版本**：`version.json` = `1.0.42`；发布由 `./scripts/publish.sh <版本> "<说明>" --push` 打 tag 并推送 `01dmt/miao-assistant`。
- **数据库**：`miao/schema.py` 的 `SCHEMA_VERSION = 4`，服务启动时自动迁移。
- **生产库保持 `delete` 模式，不强开 WAL**：Unraid NAS 的 `/mnt/user/appdata` 位于 `fuse.shfs`，容器内 SQLite 为 `3.46.1`，既不满足「数据库与全部读写进程同机本地文件系统」，也不满足 WAL-reset 修复版本要求，因此 NAS 上不设 `MIAO_SQLITE_LOCAL_STORAGE`、不切 WAL（见下方「SQLite 与采集账号绑定」）。
- **Mac 测试端 LaunchAgent**：`~/Library/LaunchAgents/com.miao.assistant.server.plist` 必须同时设置 `MIAO_ENABLE_HOURLY_SCHEDULER=0`、`MIAO_ENABLE_DAILY_SCHEDULER=0`、`MIAO_ENABLE_BACKUP=0`；另外 `sys.platform == "darwin"` 时评价自动调度（`MIAO_ENABLE_REVIEW_SCHEDULER`）强制关闭，防止与 NAS 生产端重复采集与重复通知。

## 运行与发布规范（Mac 测试端 + Unraid NAS 生产端）
- **看板归属区分**：本仓库（`miao-assistant`，`:4320`）是用户日常使用的「喵助理」看板；相邻目录 `../alimama` 中的 `scripts/shop_dashboard.py`（`:4310`）为早期旧版看板。所有看板菜单与界面改动（如「关注商品」下的 `小时报 / 日报 / SKU / 标题 / 投流`）均应在本仓库开发并重启 Mac `:4320` 验证。
- **Mac（本机）**：**仅作为开发与测试端**，严禁开启任何自动定时采集（包括外部 `launchd` 整点任务与 `miao.server` 内置整点/日结调度），防止与 NAS 生产端同时高频请求打爆淘宝/生意参谋/万相台风控，以及产生重复 Bark 通知。
  - 本机常驻看板启动必须携带 `MIAO_ENABLE_HOURLY_SCHEDULER=0` 与 `MIAO_ENABLE_DAILY_SCHEDULER=0`（见 `~/Library/LaunchAgents/com.miao.assistant.server.plist`），且本机 `sync_jobs` 应关闭整点计划勾选（`schedule_hourly=0`）；
  - 开发调试采集功能时仅按需手动触发单次采集，不启用无人值守定时跑数。
- **Unraid NAS（`codex-unraid` / `10.10.10.3`）**：作为 24 小时生产端，目录 `/mnt/user/appdata/miao-assistant`，运行 `miao-chromium`（`:4321` HTTPS）+ `miao-assistant`（`:4320`），承担整点采集、09:05/12:05 自动日结与 Bark 推送。
- **发布流程**：新功能先在 Mac 本地测试验证通过后，再通过 `./scripts/publish.sh <版本> "<说明>" --push` 发布给共享朋友，并通过 `./scripts/deploy_nas.sh`（或在 NAS 网页点「一键更新」）上线到 NAS 生产端（严格不覆盖 NAS `data/`）。`deploy_nas.sh` 同时把 `../alimama/extension/unpacked` 同步到 NAS 的取数桥扩展目录，扩展升级后需在 NAS Chrome 里重新加载取数桥。

## SQLite 与采集账号绑定

- 服务启动时迁移数据库。只有看板启动端可以启用 WAL。确认数据库和所有读写进程都在同一宿主机，且数据库位于该机的本地文件系统后，把 `MIAO_SQLITE_LOCAL_STORAGE` 设为该数据库的绝对路径，提供给看板和独立写入进程。SQLite 运行时还需包含 WAL-reset 修复（3.51.3 起，或 3.50.7、3.44.6 系列修复版本）。有供应商公告或发行版补丁证明运行时已回补时，可以把 `MIAO_SQLITE_WAL_RESET_BACKPORT` 设为 Python 的 `sqlite3.sqlite_version`。已有 WAL 库在条件不符时拒绝启动或写入，日志模式不会在线切换。
- 主服务默认在北京时间 00:20–00:55 的采集空闲时段把数据库热备到同级 `backups/` 目录（即应用内热备，仅落 `data/backups/`，不做宿主机脚本备份或异地备份）。可在服务启动环境中设置 `MIAO_ENABLE_BACKUP=0` 关闭（包括 Mac）。
- 多店库取数前，通过既有 `POST /api/auth/config` 或 Python 的 `auth.save_auth_config` 配置当前平台的 `shop` 和 `shop_uid`。`shop` 使用本地店铺名，`shop_uid` 使用当前账号在生意参谋返回的 `mainUserId`（兼容 `runAsUserId`），两者都需要与实际登录账号核对。换店时先完成浏览器登录，再更新这一对绑定。补日结可在 `POST /api/sync/backfill_daily` 的 JSON 中传入 `shop`。
- 同一路径的采集及应用内账号操作共用数据库旁的 `.collection.lock` 文件。可用 `collection_is_busy(db_path)` 观察忙闲，需在整个操作内排除采集时用 `try_acquire_collection_lock(db_path)` 保持句柄开启。锁文件可在空闲时继续留在磁盘。
- 采集核对取数桥、浏览器配置、实时店铺资料和接口响应中的卖家标识。部分万相台响应未返回卖家标识，部分旧单店配置也没有独立账号标识。浏览器外部手工换号不受此锁约束，在两次核验之间换号并换回无法由这些接口可靠识别。采集中应保持浏览器登录状态稳定。
- 千牛评价多店使用 `miao.reviews.bind_shop(db_path, shop=..., tenant_id=..., instance_id=...)`。确认千牛操作员仅服务该店后，可人工登记 `bind_shop(db_path, shop=..., uid=..., instance_id=..., single_shop=True)`。UID 使用取数桥报告的 `who.uid`，实例用该 Chrome 取数桥编号。单店绑定在取数前和写入前核验数据库及账号配置，出现第二家店须改用店铺 ID 绑定。旧版扩展在两次 UID 一致时省略 `whoAfter`，单店模式依赖这一协议；多店模式要求独立的前后店铺身份。

## 已确认的业务口径与产品规范

- **负修订口径**：推广花费 `<= 0` 或归因成交 `< 0` 时 ROI 显示 `—`；花费 `<= 0` 时费比（`fee_ratio`）同步显示 `—`（CSV 为空）；原始金额仍原样展示，并悬浮提示「推广含负值」，不做静默裁剪。
- **涨跌色彩**：全站（含 A/B 测试）业务指标涨跌统一「红涨绿跌」；系统健康状态仍保持绿=正常、红=异常，两者不混用。
- **明确不做（已决定，勿反复提）**：小时报暂不做 CSV 导出；局域网内安全加固（NAS `MIAO_PASSWORD`、端口鉴权等）暂缓；应用内热备只落 `data/backups/`，不写宿主机备份脚本、不做异地备份。
- **指标口径**：总 ROI = 各渠道付费归因成交额合计 ÷ 推广花费合计；渠道 ROI = 该渠道付费归因成交额 ÷ 该渠道推广花费；费比 = 推广花费 ÷ 商品支付金额（百分比）。详见 `docs/product/miao-product-map.md`。

## 评价监控（v1.0.39 ~ v1.0.42）

- **两条触发铁律**：① 带图/带视频的评价一律触发「评价待审提醒（`negative_review`）」，交人工审图；② 纯文字评价走 AI `review_sentiment` 场景，严格判非正面——只有 100% 纯好评静默，先扬后抑、吐槽、疑问、中评均推送，空白内容静默。已彻底取消千牛官方 `emotionType.status="13"` 兜底（该标记延迟数天，只作原始记录留档，不再作为触发依据）。
- **隐私与防骚扰**：通知直发买家原文（超过 120 字截断加 `…`，正文脱敏手机号与长单号，不带结构化买家昵称/订单号/图片直链）；首次同步只建基线、静默不推送。
- **页面闭环**：
  - 一键检测并绑定千牛店铺：`POST /api/reviews/bind/probe`（只读 journal 握手探测）与 `POST /api/reviews/bind`（后端复探测后写入绑定）；严格兼容千牛子账号昵称（如 `主账号:子账号`，中英文冒号），但拒绝相似前缀（`主账号2:子账号`）；`sync` 响应带 `bound` / `binding{shop,uid_masked,bound_at}`；
  - `POST /api/reviews/fetch` 缺绑定同步返回 `409 binding_required`（含 `code` 与 `shop`），不白等采集；
  - 版本安全批量「✓ 全部通过」：`POST /api/reviews/handle_all`；
  - 独立「✨ AI 补识别」：`POST /api/reviews/reclassify`，不碰千牛桥、不占采集锁，基线旧评与已超推送时限的评价只更新分类、不补发历史通知。

## AI 配置（v1.0.40 起，配置结构 V3.3）

- **零迁移多模型**：`provider_instances[].config.models[]` 存多模型并沿用 `config.model` 作默认模型；旧配置读取时自动补齐，不需要迁移脚本。
- **场景模型**：`scene_models` 支持 `title_search` 与 `review_sentiment`（两者共用同一套场景模型配置，留空即跟随渠道默认模型）。
- **在用保护**：删除正被场景使用的模型返回 `409 model_in_use`，界面支持一键切回「跟随默认」。
- **缓存隔离**：标题报告缓存按 `(instance_id, effective_model)` 隔离，换模型不会串用旧结果。

## 标签页防误关红线（v1.0.41 + 扩展 0.10.2 / 0.9.1）

- `miao/browser.py` 的 `hide()` / `cleanup_heavy_tabs()` **只允许清理淘宝/天猫/阿里妈妈域名下的 HTTPS `/robots.txt` 辅助页**（`_is_bridge_launch_url`），绝不关闭万相台等用户真实业务页。
- 配套扩展 `../alimama`（`0.10.2`）与 `../sycm-cli`（`0.9.1`）使用 `owned` 自有标签集合精准关闭自己 `chrome.tabs.create` 出来的发射台：严禁 `scheduleClose()` 里按 URL 批量 `chrome.tabs.query` 关页；用户自己打开的页面、被用户 `onActivated` 接管的页面永不被自动关；关闭前还要复核 `tab.active !== true`。
- `scripts/deploy_nas.sh` 同步 `../alimama/extension/unpacked`，扩展版本升级后需在 NAS Chrome 中重新加载取数桥。

## 质量回归体系

- 仓库顶层 `qa/` 归档完整离线沙箱与 Chrome E2E 套件：
  - `./qa/repo-tests.sh`：仓库自带离线单测（Python 全量 + Node 用例），提交前必跑；
  - `./qa/run.sh`：含浏览器 E2E 的完整回归；
  - `qa/verify-final-messages.py`：校验各端最终消息文案。
- 提交前要求：`./qa/repo-tests.sh` 全绿；改动涉及采集/通知/评价时在 Mac 手动触发单次采集验证，不启用定时任务。

## 后续改造计划

- **评价与竞品模块扩展**：评价监控已落地（见上）；竞品相关能力仍需等拿到完整版 `shopdata`（`qianniu` / `voc` / `dmp`）后再接入按商品 ID 查评价与差评监控。
- **通知渠道持续优化**：进一步打磨 Bark 手机端简报排版，并按需扩展企业微信 / 飞书 / 钉钉渠道。
- **暂缓项**（已明确延后，勿主动排期）：NAS `--host 0.0.0.0` + 访问密码的局域网安全加固；小时报 CSV 导出；宿主机/异地备份脚本。
