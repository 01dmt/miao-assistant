# 喵助理（Miao Assistant）项目规范

- **只读取数**：底层复用相邻目录的 `alimama` 与 `sycm-cli` 取数通道，绝不向电商平台发起任何写操作、调价或开关变更。
- **本地隐私**：数据库与采集日志存放在被 Git 忽略的 `data/` 目录（权限 `0700` / `0600`）；凭证、Cookie、Token 不入库、不入日志。
- **口径严谨**：
  - 历史日结与盘中累计快照分离保存，不跨快照相加；
  - 缺失整点或未开启推广显示 `—` / `null`，绝不填 0；
  - 广告成交统一区分万相台「直接成交笔数 (`alipayDirNum`)」与总归因成交，搜索渠道默认聚焦「手淘搜索-商品及其他」。
- **技术栈**：核心查询、采集调度、本地 Web 服务均使用 Python 标准库 + SQLite（零重型依赖），MCP 服务复用同一套语义查询层 `miao/query.py`。

## 当前基线（截至 v1.0.45）

- 当前版本为 `1.0.45`。更新器读取 `main` 的 `version.json`。若包含新版组件，先上传对应版本的组件包并验证下载，再推送版本号。发布脚本不会自动创建 Git 标签。
- **数据库**：`miao/schema.py` 的 `SCHEMA_VERSION = 8`，服务启动时自动迁移。
- **生产库保持 `delete` 模式，不强开 WAL**：Unraid NAS 的 `/mnt/user/appdata` 位于 `fuse.shfs`，容器内 SQLite 为 `3.46.1`，既不满足「数据库与全部读写进程同机本地文件系统」，也不满足 WAL-reset 修复版本要求，因此 NAS 上不设 `MIAO_SQLITE_LOCAL_STORAGE`、不切 WAL（见下方「SQLite 与采集账号绑定」）。
- **Mac 测试端 LaunchAgent**：`~/Library/LaunchAgents/com.miao.assistant.server.plist` 必须同时设置 `MIAO_ENABLE_HOURLY_SCHEDULER=0`、`MIAO_ENABLE_DAILY_SCHEDULER=0`、`MIAO_ENABLE_BACKUP=0`；另外 `sys.platform == "darwin"` 时评价自动调度（`MIAO_ENABLE_REVIEW_SCHEDULER`）强制关闭，防止与 NAS 生产端重复采集与重复通知。

## 运行与发布规范（Mac 测试端 + Unraid NAS 生产端）
- **看板归属区分**：本仓库（`miao-assistant`，`:4320`）是用户日常使用的「喵助理」看板；相邻目录 `../alimama` 中的 `scripts/shop_dashboard.py`（`:4310`）为早期旧版看板。所有看板菜单与界面改动（如「关注商品」下的 `小时报 / 日报 / SKU / 标题 / 投流`）均应在本仓库开发并重启 Mac `:4320` 验证。
- **Mac（本机）**：**仅作为开发与测试端**，严禁开启任何自动定时采集（包括外部 `launchd` 整点任务与 `miao.server` 内置整点/日结调度），防止与 NAS 生产端同时高频请求打爆淘宝/生意参谋/万相台风控，以及产生重复 Bark 通知。
  - 本机常驻看板启动必须携带 `MIAO_ENABLE_HOURLY_SCHEDULER=0` 与 `MIAO_ENABLE_DAILY_SCHEDULER=0`（见 `~/Library/LaunchAgents/com.miao.assistant.server.plist`），且本机 `sync_jobs` 应关闭整点计划勾选（`schedule_hourly=0`）；
  - 开发调试采集功能时仅按需手动触发单次采集，不启用无人值守定时跑数。
- **Unraid NAS（`codex-unraid` / `10.10.10.3`）**：作为 24 小时生产端，目录 `/mnt/user/appdata/miao-assistant`，运行 `miao-chromium`（`:4321` HTTPS）+ `miao-assistant`（`:4320`），承担整点采集、09:05/12:05 自动日结与 Bark 推送。
  - 生意参谋单品实时总览返回成功但指标为 `{}` 时，核对同商品当日全端分时数据。仅当零点至当前小时逐时齐全，访客、浏览量、实付人数和金额均有值，全部指标均为零，且当日此前总览没有非零记录时，才按零流量正常采集。只写入经核实的计数和金额，不填比率。无线来源为空不能单独证明全端无流量。
- **发布流程**：新功能先在 Mac 本地测试验证通过后，再通过 `./scripts/publish.sh <版本> "<说明>" --push` 发布给共享朋友，并通过 `./scripts/deploy_nas.sh`（或在 NAS 网页点「一键更新」）上线到 NAS 生产端（严格不覆盖 NAS `data/`）。`deploy_nas.sh` 同时把 `../alimama/extension/unpacked` 同步到 NAS 的取数桥扩展目录，扩展升级后需在 NAS Chrome 里重新加载取数桥。

## SQLite 与采集账号绑定

从业务入口追踪账号选择、队列、登录恢复、入库与报表消费，见[账号与数据源调用链](docs/architecture/account-sources.md)。多店授权通过 `/api/auth/sources` 按系统与店铺保存，经营任务锁定取数桥实例、主账号和操作员。停用后不回落到全局账号。

- 服务启动时迁移数据库。只有看板启动端可以启用 WAL。确认数据库和所有读写进程都在同一宿主机，且数据库位于该机的本地文件系统后，把 `MIAO_SQLITE_LOCAL_STORAGE` 设为该数据库的绝对路径，提供给看板和独立写入进程。SQLite 运行时还需包含 WAL-reset 修复（3.51.3 起，或 3.50.7、3.44.6 系列修复版本）。有供应商公告或发行版补丁证明运行时已回补时，可以把 `MIAO_SQLITE_WAL_RESET_BACKPORT` 设为 Python 的 `sqlite3.sqlite_version`。已有 WAL 库在条件不符时拒绝启动或写入，日志模式不会在线切换。
- 主服务默认在北京时间 00:20–00:55 的采集空闲时段把数据库热备到同级 `backups/` 目录（即应用内热备，仅落 `data/backups/`，不做宿主机脚本备份或异地备份）。可在服务启动环境中设置 `MIAO_ENABLE_BACKUP=0` 关闭（包括 Mac）。
- 未使用逐店授权的多店库取数前，通过既有 `POST /api/auth/config` 或 Python 的 `auth.save_auth_config` 配置当前平台的 `shop` 和 `shop_uid`。`shop` 使用本地店铺名，`shop_uid` 使用当前账号在生意参谋返回的 `mainUserId`（兼容 `runAsUserId`），两者都需要与实际登录账号核对。换店时先完成浏览器登录，再更新这一对绑定。补日结可在 `POST /api/sync/backfill_daily` 的 JSON 中传入 `shop`。
- 同一路径的采集及应用内账号操作共用数据库旁的 `.collection.lock` 文件。可用 `collection_is_busy(db_path)` 观察忙闲，需在整个操作内排除采集时用 `try_acquire_collection_lock(db_path)` 保持句柄开启。锁文件可在空闲时继续留在磁盘。
- 采集核对取数桥、浏览器配置、实时店铺资料和接口响应中的卖家标识。部分万相台响应未返回卖家标识，部分旧单店配置也没有独立账号标识。浏览器外部手工换号不受此锁约束，在两次核验之间换号并换回无法由这些接口可靠识别。采集中应保持浏览器登录状态稳定。
- 千牛评价多店使用 `miao.reviews.bind_shop(db_path, shop=..., tenant_id=..., instance_id=...)`。确认千牛操作员仅服务该店后，可人工登记 `bind_shop(db_path, shop=..., uid=..., instance_id=..., single_shop=True)`。UID 使用取数桥报告的 `who.uid`，实例用该 Chrome 取数桥编号。单店绑定在取数前和写入前核验数据库及账号配置，出现第二家店须改用店铺 ID 绑定。旧版扩展在两次 UID 一致时省略 `whoAfter`，单店模式依赖这一协议；多店模式要求独立的前后店铺身份。

## 已确认的业务口径与产品规范

- **负修订口径**：推广花费 `<= 0` 或归因成交 `< 0` 时 ROI 显示 `—`；花费 `<= 0` 时费比（`fee_ratio`）同步显示 `—`（CSV 为空）；原始金额仍原样展示，并悬浮提示「推广含负值」，不做静默裁剪。
- **涨跌色彩**：全站（含 A/B 测试）业务指标涨跌统一「红涨绿跌」；系统健康状态仍保持绿=正常、红=异常，两者不混用。
- **明确不做（已决定，勿反复提）**：短期仅做单店（不考虑多店，前端默认隐藏多店授权入口与单店未授权横幅，仅存在多店绑定记录时才显示，底层 `/api/auth/sources` 保留不动）；小时报暂不做 CSV 导出；局域网内安全加固（NAS `MIAO_PASSWORD`、端口鉴权等）暂缓；应用内热备只落 `data/backups/`，不写宿主机备份脚本、不做异地备份。
- **指标口径**：总 ROI = 各渠道付费归因成交额合计 ÷ 推广花费合计；渠道 ROI = 该渠道付费归因成交额 ÷ 该渠道推广花费；费比 = 推广花费 ÷ 商品支付金额（百分比）。详见 `docs/product/miao-product-map.md`。

## 评价监控（v1.0.39 ~ v1.0.42）

- macOS、Windows 和 Linux/NAS 各保存一份账号配置、千牛浏览器实例、四平台检测记录和登录暂停状态。账号页切到其他系统时只能预览本数据库中该系统的历史检测结果，登录、验证和开启共享登录需在对应系统完成。各端不会同步浏览器密码或 Cookie。更换浏览器只清除该端当前店铺的检测展示，修改连接配置只使目标系统的检测结果失效。
- 旧库升级时，原有绑定、检测和评价暂停状态归到上次账号检测记录标明的系统。无系统标记时归到首次升级的系统。万相台和生意参谋各自的采集记录优先使用记录自身的系统标记。店铺数据与采集计划仍按原规则共享，单店身份校验不变。
- 「账号与连接 → 四平台共享登录」通过 `POST /api/auth/shared-login` 提交 `shop` 和布尔值 `enabled`。开启前需在单店模式绑定千牛账号并安装取数桥 0.10.3 或更高版本。万相台、生意参谋、千牛和淘宝官网固定使用该实例。账号、实例或配置冲突时停止取数。重新绑定需先关闭共享登录。
- 启用后，登录失效会暂停依赖该账号的采集。取数桥打开官方登录页，等待浏览器自行登录约 12 秒，核对实例和账号后重试一次。两分钟内重复失效、需扫码、验证码、滑块或账号不符时停止尝试，使用「采集失败」通知渠道提示处理。人工完成后点击「一键检测」，原平台通过且账号一致后恢复。等待验证时不通过官网绕过千牛登录暂停，普通取数失败仍可回退。状态保存在数据库旁按系统区分的 `.login.json` 文件中，不保存密码或 Cookie。
- Mac 队列保留等待人工验证的任务，验证后继续调度。AI 识别等不依赖浏览器的任务可继续执行。后台服务重启后保留验证状态，内存中尚未执行的任务需重新发起。

- 「账号与连接 → 配置千牛」用于首次绑定或更换浏览器。共享登录开启时隐藏此入口，重新绑定前先关闭共享登录。绑定后不会自动拉取评价。评价管理显示采集来源，采集中心管理任务。
- **评价提醒**。有图片或视频的评价先提醒人工复核。AI 判为非正面的文字也可触发提醒，包括中性、疑问和先扬后抑的内容。千牛官方的 `emotionType.status` 仅作记录。两种触发条件共用同一条提醒事件。
- **隐私与防骚扰**：通知直发买家原文（超过 120 字截断加 `…`，正文脱敏手机号与长单号，不带结构化买家昵称/订单号/图片直链）；首次同步只建基线、静默不推送。
- **页面闭环**：
  - 一键检测并绑定千牛店铺：`POST /api/reviews/bind/probe`（只读 journal 握手探测）与 `POST /api/reviews/bind`（后端复探测后写入绑定）；严格兼容千牛子账号昵称（如 `主账号:子账号`，中英文冒号），但拒绝相似前缀（`主账号2:子账号`）；`sync` 响应带 `bound` / `binding{shop,uid_masked,bound_at}`；
  - `POST /api/reviews/fetch` 缺绑定且无可用关注商品时同步返回 `409 binding_required`（含 `code`、`shop` 与 `taobao_available: false`），不白等采集；有启用的关注商品时未绑千牛也可走淘宝官网（见下节）；
  - 版本安全批量「✓ 全部通过」：`POST /api/reviews/handle_all`；
  - 独立「✨ AI 补识别」：`POST /api/reviews/reclassify`，不碰千牛桥、不占采集锁，基线旧评与已超推送时限的评价只更新分类、不补发历史通知。

## 评价 AI 自动识别与平台默认模板（schema v7）

- 淘宝官网按主评发布时间从新到旧获取每个商品的前 20 条，满页时尝试第二页，每个商品每轮最多 40 条主评。追评随主评返回。看板每次加载 20 条主评或追评记录，按同一商品的主评 ID 合并为卡片。
- 追评的 `parent_review` 只提供主评正文、时间和默认文案标记。主评被筛掉或尚未翻到时，这段上下文不参与通过操作、计数或分页。主评在上，追评在下，间隔天数按平台返回值展示。v7 为历史评价补标两条平台评分模板，保留真实追评。

- 采集成功后，首次拉取和关闭监控时的手动拉取也会识别评价。主评和追评都只发送脱敏文字，图片和视频由人工复核。每次最多自动处理 8 批，每批最多 16 条，其余记录可在下一次采集或手动补识别时继续处理。AI 未配置或请求失败时，文字留在「待识别」。
- 「待处理」在分页前优先排列非正面评价，其次是需要看图或视频的评价，再是其他待识别文字。组内按最新排序。「非正面」单独分页，包含带图非正面。「待复核」包含正面、无有效正文或文字待识别的媒体评价。媒体仍待识别时可同时出现在「待识别」，待处理总数按评价去重。
- 平台默认文案按整句匹配，保留买家短评和带有其他反馈的正文。已有的真实评价优先于其他来源的占位句。默认文案不发给 AI，无媒体时默认隐藏，有媒体时仍需复核。切换到「全部最新」并关闭「隐藏默认评价」可查阅原文。
- `GET /api/reviews` 支持 `filter=actionable|negative|media_review|pending|all` 及原有媒体筛选。默认 `hide_default=1`，传 0 可显示平台默认评价。游标绑定店铺、商品、筛选、处理状态和隐藏选项。响应包含 `items[].is_default`、`unhandled_media_review` 与 `unhandled_default`，商品分项见 `counts.by_item`。
- v5 升级到 v6 时为存量评价标记默认文案，并把旧版未处理的带媒体有效正文转为待识别。保留既有判定、处理状态和提醒去重记录。迁移不会调用模型。首批历史评价只分类，过期提醒不会补发。

## 评价监控：淘宝官网回退（v1.0.43 起，schema v5）

- **两条采集路径**：千牛全店（绑定千牛，`miao.review_bridge` 取数，原有语义不变）与淘宝官网（`miao.review_taobao.scan_taobao(item_ids, *, instance_id=None)`，只按**本店启用的关注商品**的最新页公开评价采集，**不依赖卖家登录**，只读）。官网只接受关键字调用：服务层统一 `scanner(batch, instance_id=...)`，与 `scan_taobao` 的仅关键字 `instance_id` 对齐（注入真实 `scan_taobao` 当 `taobao_factory` 也不会 `TypeError`）。可选环境变量 `MIAO_REVIEW_TAOBAO_INSTANCE`：指定独立的淘宝官网（买家侧）浏览器实例号，优先级高于调用方传入的千牛桥实例；不设置时用调用方的 `instance_id`（或 `None` 探测首个应答实例）；设置了但格式非法直接 `identity_unverified`（fail closed）。
- **关注商品 ID 契约**：能走官网的关注商品 ID 必须是 **ASCII 1–20 位纯数字**（与官网扫描层一致）。服务层 `_taobao_targets`（`taobao_available`、`taobao_rotation`、定时调度、409 判定）都按这个契约过滤；旧存量里的非数字 / 超长 ID 不算可用目标（不会被当成“有官网可用”而先 202 后失败）。
- **回退规则**：已绑千牛时先走千牛全店；千牛**登录失效**（`login`）、**普通取数失败**（`fetch_failed`）或**取数桥不可用 / 版本过低**（`bridge_unavailable` / `bridge_upgrade_required`）时，自动改用淘宝官网按本店启用的关注商品采集。千牛**第一页无效、一条数据都没拿到**（`scanned_first_page=false`）也按 `fetch_failed` 走官网（不当作“部分成功”）。**风控 `risk` 与身份核验 `identity_unverified` 绝不回退绕过**（仍按原规则暂停/报错）。未绑千牛但本店有启用的关注商品（`taobao_available=true`）时，手动与定时都直接走官网；**既无关注商品又无绑定仍同步 409 `binding_required`**，响应体固定 `{"error","code":"binding_required","shop","taobao_available":false}`（前端读 `err.data.taobao_available`，false 才走原绑定流程）。
- **暂停语义**：淘宝官网采集成功（拿到有效页）会清除旧的 `login` 暂停、不再误报暂停；定时调度对 `paused_reason='login'` 且仍有启用关注商品的店铺仍会按时重试（官网成功即恢复）。`risk` 暂停的定时仍跳过。**`login` 暂停遇到风控必须升级为 `risk`**：`_failed` 在 `code == "risk"` 时即使 `paused_reason` 已是 `login` 也会改写为 `risk`（并照常触发暂停回调），否则定时会因 `login` 一直重试；反之风控不会被降级成 `login`。千牛登录失效但官网成功不触发「评价采集已暂停」通知。**旧 run 只收尾自己的 run 行**：`config_generation` 已变（开关切换 / 重设）时 `_failed` 不写当前配置的暂停与 `fallback_reason`，也不发通知。
- **暂停通知按真实失败来源**：`on_sync_failure` 收到的是 `SyncFailure`（与固定码字符串等价，带 `source` / `fallback_attempted` / `fallback_reason` 语境）：千牛失败说千牛、官网失败说淘宝官网；只有「千牛先失败 → 真的回退过官网」才写“已自动改用淘宝官网…”。没有语境（旧调用 / 纯字符串）时用通用描述，不声称“已回退”。
- **写入前复核**：提交事务里比对**绑定变化（含原先无绑定→现在有绑定）** 与**关注商品目标集变化**（官网采集的 `targets` 与当前启用列表不同）都按 `binding_changed` / `config_changed` 放弃本次结果；`config_generation` 变化同样放弃。关注商品增删（`watched_items`）不会 bump `config_generation`，所以必须单独比对目标集。
- **锚点 / 基线 / 覆盖**：官网锚点存 `taobao_anchors_json`，**不覆盖**千牛全店 `anchors_json`（千牛分页重叠检测只看千牛锚点）；官网基线存 `taobao_baseline_at`，**不写千牛全店基线 `baseline_at`**，不把商品页当全店覆盖（前端按 `last_source=taobao` 显示「有限覆盖」说明）。`Scan.coverage` 的 `complete` 只表示各请求商品的最新页有效，`partial` 表示不全。**首个有效覆盖（`scanned_first_page=true`）即建 `taobao_baseline_at`**（即使 coverage 是 `partial`），基线之前的旧评不补发（`_eligible_since` 按 `_monitor_baseline` 筛）。**监控基线取千牛全店基线与官网基线中最早的一个**（一旦建立不再往后跳：千牛接替官网时不会把已排队文本过滤掉，官网早已开始监控的评价也不会突然失去资格）。
- **官网锚点是按商品的观测检查点**：`taobao_anchors_json` 形如 `{"1001": {"anchors": ["首页主评 feed…"], "seen_at": "…"}}`（`anchors` 为该商品首页主评的顺序列表）。每次成功拿到有效首页后**按商品合并**：本轮扫到的商品刷新锚点与 `seen_at`，**轮转未采 / 本轮失败的商品保留原锚点与观测时间**。**「已确认空首页」**：`Scan.empty_items`（官网验证过首页为空：`total=0` / `hasNext=false`）记为 `{"anchors": [], "seen_at": ...}` 的成功观测——之前只有「没锚点」无法区分「确认空」与「没扫 / 失败」。**断档判定**：本轮首页锚点与上次成功观测的锚点（同商品）完全不重叠时（例如高峰 >40 条超出窗口）报 `coverage_gap`（并给出 `coverage_gap` 说明），不当成“和上次接上”。
- **同日新增（date-only）规则**：真实官网 `feedbackDate` 只有年月日（当天零点）。`Review.date_only=True` 的主评在满足下列全部条件时，**按本次发现时间（`now`）判断通知**（`notify_eligible_at = now`），**不改真实评价日期**：已启用监控；同一商品以前成功观测过且上次观测时间在启用 / 关注之后；**上次观测是已确认空首页（`anchors=[]`）时本次首页的主评都是新出现的**；否则此次首页锚点须与上次首页锚点有重叠（连续），且这条 date-only 主评是**当日**的、在首页顺序里确实排在旧锚点之前（最新在前）、且本地从未有过（新行）。首次观测、历史日期、无法证实（无重叠 / 无上下文 / 不满足顺序）时保持静默。官网 date-only 的时间**不覆盖千牛已采到的精确 `occurred_at`**。官网媒体为空或为千牛已采媒体的**子集**时不覆盖已采到的更全媒体；官网较短 / 脱敏的正文不覆盖千牛原文（只有明显更长的新内容才采纳）。
- **未发送的「证据不足」可单向提升**：官网先看到 date-only 记录（零点在基线之前）被静默为 `historical_or_unproven` 之后，若千牛恢复给出精确 `occurred_at`（本次 `_eligible_since` 成立），则在同一事务里把该行 `notify_eligible_at` 从空提升为本次 `now`，并把旧的稳定事件 `review_alert_events`（`silent_reason='historical_or_unproven'`）改为 `silent_reason=NULL`、`batch_key=本轮 run_id`、`detected_at=确认时间`——本轮即可正常投递一次。**投递去重按「稳定评价事件成员」而非批号存在性**：同批投递的消息只含当时可投递的事件（同批 `silent_reason IS NULL` 且 `alert_reason IS NOT NULL`，或已 `handled` 的稳定评价事件）；因此同批其它评价已发送（`sent`）不阻拦本条提升，只有同批没有任何可归因成员（无从证实，仍保守防重）时才不提升。**无图文本行**若在静默期已由 AI 判为 `non_positive`（当时没有资格，`_store_sentiment` 不建事件），提升时补建唯一事件（`review_alert_events` 主键 `(shop, feed_id, rate_type)` INSERT OR IGNORE）。**只做这个单向提升**：已处理（`handled_at`）、首扫历史（`baseline` / `before_baseline`）、过期（`review_expired`）、已有资格/已静默为其它原因的事件**保持原决策**，不重发不重置。
- **识别与通知分开判断**。历史待识别记录即使没有排队时间或超过 48 小时，也可以参加识别。已处理、已判定、上次请求失败的评价不会自动重试。正文有变且已有模型尝试记录时，保留人工补识别入口。平台占位句换成真实反馈时，按首次取得正文处理。
- **>30 商品轮转**：`scan_taobao` 单次最多 `MAX_ITEMS = 30` 个商品。服务层按 `review_sync_state.taobao_cursor`（schema v5 新列，`INTEGER NOT NULL DEFAULT 0`）轮转分批：每批 ≤ 30 个、取模回绕，提交时推进游标（`set_config` 切换/重设时归零）。只要目标超过 30 个，本轮 coverage 就报 `partial`（不再谎称 complete），但首个有效覆盖已建基线，轮转到的商品都能采到并正常告警。轮转进度在 sync/config 视图的 `taobao_rotation` 里独立表达（`cursor` / `total` / `limit` / `rotating`）。
- **跨源去重与保留**：同一 `(feed_id, rate_type)` 双源出现时按同一行 upsert，保留已采到的丰富字段与处理状态（官网不推断追评缺失，保留千牛留下的 `append_absent_at`；`handled_at`、`sort_at`、`emotion_code`、回复等不丢；官网空 / 子集媒体不抹掉千牛实拍）。**官网较短 / 脱敏的正文不覆盖已采到的千牛原文**（只有明显更长的新内容才采纳），避免两源内容来回变→ `content_changed` → `sentiment=pending` → 反复触发 AI 补识别（`content_changed` 的行只走手动「AI 补识别」，自动队列会跳过）；`review_alert_events` 主键去重 + `notification_delivery` 投递去重（提升判定按稳定评价事件成员核验，见上条），**AI / 通知不重发**。首扫（官网或千牛）静默建基线，之后新出现的评价才按原规则提醒。**无独立 ID 的追评别名归并**：官网的追评没有独立 ID（用 主评 ID + `rate_type=append` 作代用键）。同一店 + 商品 + 父主评下**唯一**一条追评、且其中一方的追评 ID == 主评 ID 时：另一侧（千牛带独立追评 ID）再看到同一条追评会**归并到已有那一行**（反向亦然：官网代用键进来时归并到千牛独立 ID 行），不新增重复追评行、不新增告警事件、保留已处理和更全数据。**第一次归并时在行上记录已确认的独立追评 ID（`watched_reviews.alias_feed_id`，schema v5 新列，带同版本幂等补列）**：之后只与**同一**独立 ID 归并（同 ID 再来仍归并），另一个**不同**的独立 ID 按独立记录入库，不会覆盖已归并的那条（避免「官网代用键→千牛 A 归并→千牛 B 覆盖 A」）。有多条追评、或两侧都是独立 ID（确实不同的追评）时不做别名归并（不按相似文本猜）；只按「唯一一条 + 代用键 ID 等于主评 ID」这一受限条件归并，**不声称所有 ID / 全量匹配**；主评 ID 跨源不同的情况暂无实样验证，不宣称可去重。
- **同步 / 配置响应新增字段**（`/api/reviews` 的 `sync` 与 `/api/reviews/config` 顶层）：
  - `taobao_available`（bool）：本店有启用的关注商品即具备官网采集条件；
  - `last_source`：`qianniu` / `taobao` / `null`（最近一次**成功**采集来源）；
  - `last_error_source`：`qianniu` / `taobao` / `null` —— **本轮失败**实际来自哪条路径（`_failed` 写入），成功后清空（不能靠 `last_source` 推断本轮失败来源）；
  - `fallback_reason`：固定码 `binding_required` / `login` / `fetch_failed` / `bridge_unavailable` / `bridge_upgrade_required`，仅在最近一次成功采集来自官网时给出，千牛成功为 `null`；
  - `taobao_rotation`：`{"cursor": int, "total": int, "limit": int, "rotating": bool}`（官网轮转进度）；
  - 旧版前端读不到这些字段时按原行为处理（不强制绑定）。
- **测试**：`tests/test_review_taobao_fallback.py` 为离线集成测试（假千牛 transport + 假官网 scan，不联网；关注商品 ID 均为 ASCII 数字），含复核回归：409 的 `taobao_available:false`、失败来源与 `last_error_source`、`login→risk` 暂停升级与旧代次不写状态、首无效页回退、绑定/目标集变更放弃提交、>30 商品游标轮转与 `taobao_rotation`、锚点断档 `coverage_gap`、date-only 同日新增按发现时间通知与静默边界、date-only 不覆盖千牛精确时间、**已确认空首页（`empty_items`）后的当日首条 / 跨日 / 历史边界 / 轮转保留**、**官网先静默→千牛恢复精确时间的单向提升（含已通知 / 已处理 / 过期不提升；同批其它可投递事件已发不阻拦、无法归因成员仍保守阻断、`uncertain` 未知状态按成员核验；无图 AI 非正面文本提升补建唯一事件）**、**最早基线认领官网已排队的待识别文本（切源后不重跑）**、**无独立 ID 追评别名归并（双向、第一条独立 ID 记录后另一个独立 ID 不覆盖 A、多条不猜；`alias_feed_id` 迁移 / 同版本补列幂等）**、**官网空 / 子集媒体与短正文不覆盖千牛字段**、仅关键字 `instance_id`、暂停通知按真实来源措辞；既有自定义 `transport_factory` 的测试在未注入 `taobao_factory` 时不启用官网路径，不会意外联网。默认 `transport_factory`（真实千牛通道）才接真实 `miao.review_taobao.scan_taobao`（延迟导入）。

## 竞品买家账号与账号可取数据

- 竞品列表和详情的「立即抓取」以及定时任务默认只读商品 HTML。只有缺少价格且扩展支持时，再读取一次特定 SKU 的 HTML。即使缺少媒体或价格，基础抓取也不会打开商品、店铺或图文详情标签页。缺项见快照的 `missing`，未请求的图文详情标为 `changes.detail_status = not_requested`，不参与详情图比较。
- 详情页「打开页面补充」显式向 `POST /api/competitors/fetch` 提交 `{"item_id":"商品ID","rendered":true}`，可进一步读取页面价格和素材。该选项只用于手动任务，重复提交同一商品时沿用正在执行的任务。
- 同一商品保留的历史成功记录中有 5 张竖图，本次仅返回 3 张时，按疑似风控降级处理（`risk_stage=gallery_truncated`）。立即停止补充请求，不写成功快照、不触发变更提醒。没有 5 张竖图历史的商品不单凭张数判断。
- 主图网址与同页轮播图一致时，优先复用本页提供的明确尺寸。若历史有 5 张而本次不足 5 张，服务日志的「竞品首屏字段计数」会记录所选商品节点的原始图片条数、视频字段是否存在、活动价字段数和解析后数量。`unresolved_probes` 表示未确认比例的图片探测数，可能包含方图。字段数只能帮助定位数据在哪一步减少，不能据此判定平台触发规则。
- 在本机测试版目录运行 `python3 -m miao.competitor_capture page.html --item 1088705488446 --portraits 5 --skus 14` 可离线核对保留商品 JSON 的 UTF-8 网页。按实际商品调整商品编号和预期数量。工具不执行脚本或访问网络，只有同商品、同一图片路径才可沿用本地快照中一致的宽高比。图数与规格数匹配且标题、方图、主视频、每个规格的图片和两种价格齐全时，可加 `--output product.json` 导出新文件。它不核验实时买家身份、不含图文详情、不写监控历史。网页可能含有个人信息，仅在本机使用。
- 若检测到疑似访问限制，停止本轮并暂停自动任务，保留上次成功快照。检查买家浏览器并按平台提示完成验证后再手动抓取。当前买家最近一次失败的 `risk_stage` 只记录固定分类，区分身份、商品 HTML、SKU HTML、页面补充和访问异常提示。旧记录没有阶段信息，不推测具体原因。

- 「账号与连接」新增独立「竞品买家账号」卡，使用独立 Chrome 登录，只读竞品商品公开页。页面不默认接管任何账号：点击「发现买家账号」才调用 `POST /api/auth/competitor-buyer/discover`，选择实例后「保存并核验」调用 `POST /api/auth/competitor-buyer`（`buyer_instance` + 可选 `buyer_label`）；支持手动填写实例 ID 回退和清空绑定（提交空 `buyer_instance`）。连接状态、上次核验时间、最近错误与最近实测数量/时间读取 `GET /api/auth/competitor-buyer` 的 `binding` / `coverage`，核验只确认登录与角色冲突，不会自动抓取商品。
- 竞品页账号区只展示统一买家账号状态与「前往账号与连接」入口，编辑统一走账号与连接；旧的 `/api/competitors/config` 仅保留后端兼容，前端不再提供旧输入框或直接写入。其他系统预览只展示本数据库中该系统的历史检测记录，不渲染本地竞品买家控件，也不读取或修改本机竞品买家配置。
- 竞品成功快照按商品和买家身份对比上一条成功快照。记录 1:1 / 3:4 主图增减和排序、视频更换、商品名称、SKU 增减和排序，以及同 SKU 的名称、图片、优惠前价、展示活动价。顺序只比较两次都出现的元素，新增或移除造成的整体位移不会单独标为重排。未取得的字段单列为不可比较，抓取失败不替换基准。近 20 条记录中每条保留对比结果，旧库补列后按已有快照生成历史变化。
- 图文详情使用已核验买家和取数桥 0.10.9 的同一后台页会话读取。对每张原图的内容计算 SHA-256，按哈希出现次数比较，仅记录新增和减少。只有完整读取并下载的图集可更新基准，其他字段继续使用各自原有对比口径。平台说明图不进入图集，旧快照的图文部分从首次完整抓取起建立基准。
- 「账号与连接」底部按渠道列出账号、可取数据和使用条件。新增渠道时更新 web/app.js 的 `accountChannels` 和对应测试，选装模块按导航入口显示。上次检测和实测记录与渠道范围分开展示。
- 回归：`tests/test_report_frontend.cjs` 覆盖发现不自动选择、保存/核验、coverage、手填回退、清空、错误中文提示、其他系统预览只读及竞品页统一入口；隔离本地假数据验收与桌面/390px/浅暗/键盘截图记录在 `qa/evidence/`（不提交）。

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
