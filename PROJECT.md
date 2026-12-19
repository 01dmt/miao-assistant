# 喵助理（Miao Assistant）项目规范

- **只读取数**：底层复用相邻目录的 `alimama` 与 `sycm-cli` 取数通道，绝不向电商平台发起任何写操作、调价或开关变更。
- **本地隐私**：数据库与采集日志存放在被 Git 忽略的 `data/` 目录（权限 `0700` / `0600`）；凭证、Cookie、Token 不入库、不入日志。
- **口径严谨**：
  - 历史日结与盘中累计快照分离保存，不跨快照相加；
  - 缺失整点或未开启推广显示 `—` / `null`，绝不填 0；
  - 广告成交统一区分万相台「直接成交笔数 (`alipayDirNum`)」与总归因成交，搜索渠道默认聚焦「手淘搜索-商品及其他」。
- **技术栈**：核心查询、采集调度、本地 Web 服务均使用 Python 标准库 + SQLite（零重型依赖），MCP 服务复用同一套语义查询层 `miao/query.py`。

## 当前基线（截至 v1.0.43）

- 当前版本为 `1.0.43`。更新器读取 `main` 的 `version.json`。若包含新版组件，先上传对应版本的组件包并验证下载，再推送版本号。发布脚本不会自动创建 Git 标签。
- **数据库**：`miao/schema.py` 的 `SCHEMA_VERSION = 7`，服务启动时自动迁移。
- **生产库保持 `delete` 模式，不强开 WAL**：Unraid NAS 的 `/mnt/user/appdata` 位于 `fuse.shfs`，容器内 SQLite 为 `3.46.1`，既不满足「数据库与全部读写进程同机本地文件系统」，也不满足 WAL-reset 修复版本要求，因此 NAS 上不设 `MIAO_SQLITE_LOCAL_STORAGE`、不切 WAL（见下方「SQLite 与采集账号绑定」）。
- **Mac 测试端 LaunchAgent**：`~/Library/LaunchAgents/com.miao.assistant.server.plist` 必须同时设置 `MIAO_ENABLE_HOURLY_SCHEDULER=0`、`MIAO_ENABLE_DAILY_SCHEDULER=0`、`MIAO_ENABLE_BACKUP=0`；另外 `sys.platform == "darwin"` 时评价自动调度（`MIAO_ENABLE_REVIEW_SCHEDULER`）强制关闭，防止与 NAS 生产端重复采集与重复通知。

## 运行与发布规范（Mac 测试端 + Unraid NAS 生产端）
- **看板归属区分**：本仓库（`miao-assistant`，`:4320`）是用户日常使用的「喵助理」看板；相邻目录 `../alimama` 中的 `scripts/shop_dashboard.py`（`:4310`）为早期旧版看板。所有看板菜单与界面改动（如「关注商品」下的 `小时报 / 日报 / SKU / 标题 / 投流`）均应在本仓库开发并重启 Mac `:4320` 验证。
- **Mac（本机）**：**仅作为开发与测试端**，严禁开启任何自动定时采集（包括外部 `launchd` 整点任务与 `miao.server` 内置整点/日结调度），防止与 NAS 生产端同时高频请求打爆淘宝/生意参谋/万相台风控，以及产生重复 Bark 通知。
  - 本机常驻看板启动必须携带 `MIAO_ENABLE_HOURLY_SCHEDULER=0` 与 `MIAO_ENABLE_DAILY_SCHEDULER=0`（见 `~/Library/LaunchAgents/com.miao.assistant.server.plist`），且本机 `sync_jobs` 应关闭整点计划勾选（`schedule_hourly=0`）；
  - 开发调试采集功能时仅按需手动触发单次采集，不启用无人值守定时跑数。
- **Unraid NAS（`codex-unraid` / `10.10.10.3`）**：作为 24 小时生产端，目录 `/mnt/user/appdata/miao-assistant`，运行 `miao-chromium`（`:4321` HTTPS）+ `miao-assistant`（`:4320`），承担整点采集、09:05/12:05 自动日结与 Bark 推送。
- **发布流程**：新功能先在 Mac 本地测试验证通过后，再通过 `./scripts/publish.sh <版本> "<说明>" --push` 发布给共享朋友，并通过 `./scripts/deploy_nas.sh`（或在 NAS 网页点「一键更新」）上线到 NAS 生产端（严格不覆盖 NAS `data/`）。`deploy_nas.sh` 同时把 `../alimama/extension/unpacked` 同步到 NAS 的取数桥扩展目录，扩展升级后需在 NAS Chrome 里重新加载取数桥。

### Windows 绿色版升级到 1.0.43

- 备份 `miao-assistant/data`，待队列空闲后点击更新并重启服务。保留同级的 `alimama`、`sycm-cli` 和 `runtime` 目录。更新程序跳过带有 `.git` 的组件目录。
- 组件包同时更新两个工具的 `extension/unpacked`。在实际采集的 Chrome 或 Edge 配置里重新加载已安装的取数桥，确认版本为 `0.10.3`，再到「账号与连接」检测。外部复制的扩展目录需单独更新。需要四平台共用登录时先配置千牛并核对店铺，再开启共享登录。
- 自动评价采集需要服务进程启用 `MIAO_ENABLE_REVIEW_SCHEDULER=1`，且未关闭小时调度。仅在一个采集端启用，另需打开店铺自动监控并在通知渠道订阅「评价待审提醒」。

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
- **明确不做（已决定，勿反复提）**：小时报暂不做 CSV 导出；局域网内安全加固（NAS `MIAO_PASSWORD`、端口鉴权等）暂缓；应用内热备只落 `data/backups/`，不写宿主机备份脚本、不做异地备份。
- **指标口径**：总 ROI = 各渠道付费归因成交额合计 ÷ 推广花费合计；渠道 ROI = 该渠道付费归因成交额 ÷ 该渠道推广花费；费比 = 推广花费 ÷ 商品支付金额（百分比）。详见 `docs/product/miao-product-map.md`。

## 评价监控（v1.0.39 ~ v1.0.43）

- 「账号与连接 → 一键检测」调用 `POST /api/auth/check`，可传当前 `shop`。返回的 `platform_checks` 单独记录四个平台的检测时间、结果、浏览器与取数方式，旧的顶层 `ready` 仍用于万相台和生意参谋。千牛在已绑定实例读取一次评价首页，淘宝官网用一个启用的关注商品验证首页，缺少绑定或商品时给出对应提示。各项串行执行，检测不保存评价。页面刷新只展示上次结果，切换账号或本机连接设置后需重新检测。浏览器名称来自取数桥回报或直读 Chrome 配置，未能确认时不猜测。看板不读取保存的密码或代为提交登录表单。
- macOS、Windows 和 Linux/NAS 各保存一份账号配置、千牛浏览器实例、四平台检测记录和登录暂停状态。账号页切到其他系统时只能预览本数据库中该系统的历史检测结果，登录、验证和开启共享登录需在对应系统完成。各端不会同步浏览器密码或 Cookie。更换浏览器只清除该端当前店铺的检测展示，修改连接配置只使目标系统的检测结果失效。
- 旧库升级时，原有绑定、检测和评价暂停状态归到上次账号检测记录标明的系统。无系统标记时归到首次升级的系统。万相台和生意参谋各自的采集记录优先使用记录自身的系统标记。店铺数据与采集计划仍按原规则共享，单店身份校验不变。
- 「账号与连接 → 四平台共享登录」通过 `POST /api/auth/shared-login` 提交 `shop` 和布尔值 `enabled`。开启前需在单店模式绑定千牛账号并安装取数桥 0.10.3 或更高版本。万相台、生意参谋、千牛和淘宝官网固定使用该实例。账号、实例或配置冲突时停止取数。重新绑定需先关闭共享登录。
- 启用后，登录失效会暂停依赖该账号的采集。取数桥打开官方登录页，等待浏览器自行登录约 12 秒，核对实例和账号后重试一次。两分钟内重复失效、需扫码、验证码、滑块或账号不符时停止尝试，使用「采集失败」通知渠道提示处理。人工完成后点击「一键检测」，原平台通过且账号一致后恢复。等待验证时不通过官网绕过千牛登录暂停，普通取数失败仍可回退。状态保存在数据库旁按系统区分的 `.login.json` 文件中，不保存密码或 Cookie。
- 「账号与连接 → 配置千牛」用于首次绑定或更换浏览器。共享登录开启时隐藏此入口，重新绑定前先关闭共享登录。绑定后不会自动拉取评价。评价管理显示采集来源，采集中心管理任务。
- 「关注商品 → 评价」按店铺设置自动监控间隔，默认 60 分钟，可填 5 至 1440 的整数。通过 `POST /api/reviews/config` 单独提交 `shop` 与 `interval_minutes`，保留原开关、基线和采集记录。待采集店铺依次排队，同店只保留一次待执行任务，执行前复查开关与间隔。手动刷新后也会等满间隔再自动采集，错过的轮次不补跑。Mac 测试服务允许保存设置，定时采集保持关闭。
- **评价提醒**。有图片或视频的评价先提醒人工复核。AI 判为非正面的文字也可触发提醒，包括中性、疑问和先扬后抑的内容。千牛官方的 `emotionType.status` 仅作记录。两种触发条件共用同一条提醒事件。
- **隐私与防骚扰**：通知直发买家原文（超过 120 字截断加 `…`，正文脱敏手机号与长单号，不带结构化买家昵称/订单号/图片直链）；首次同步只建基线、静默不推送。
- **页面闭环**：
  - 一键检测并绑定千牛店铺：`POST /api/reviews/bind/probe`（只读 journal 握手探测）与 `POST /api/reviews/bind`（后端复探测后写入绑定）；严格兼容千牛子账号昵称（如 `主账号:子账号`，中英文冒号），但拒绝相似前缀（`主账号2:子账号`）；`sync` 响应带 `bound` / `binding{shop,uid_masked,bound_at}`；
  - `POST /api/reviews/fetch` 缺绑定且无可用关注商品时同步返回 `409 binding_required`（含 `code`、`shop` 与 `taobao_available: false`），不白等采集；有启用的关注商品时未绑千牛也可走淘宝官网（见下节）；
  - 版本安全批量「✓ 全部通过」：`POST /api/reviews/handle_all`；
  - 独立「✨ AI 补识别」：`POST /api/reviews/reclassify`，不碰千牛桥、不占采集锁，基线旧评与已超推送时限的评价只更新分类、不补发历史通知。

## 评价 AI 自动识别与平台默认模板（schema v7）

- 手动和定时采集都只取最新一页，每页最多 20 条主评。千牛取全店首页，只保存已启用关注商品的评价。淘宝官网按主评发布时间从新到旧，每个启用的关注商品取一页。追评随主评返回，首页以外的主评及其追评可能漏采。看板每次加载 20 条主评或追评记录，按同一商品的主评 ID 合并为卡片。
- 追评的 `parent_review` 只提供主评正文、时间和默认文案标记。主评被筛掉或尚未翻到时，这段上下文不参与通过操作、计数或分页。主评在上，追评在下，间隔天数按平台返回值展示。v7 为历史评价补标两条平台评分模板，保留真实追评。

- 采集成功后，首次拉取和关闭监控时的手动拉取也会识别评价。主评和追评都只发送脱敏文字，图片和视频由人工复核。每次最多自动处理 8 批，每批最多 16 条，其余记录可在下一次采集或手动补识别时继续处理。AI 未配置或请求失败时，文字留在「待识别」。
- 「待处理」在分页前优先排列非正面评价，其次是需要看图或视频的评价，再是其他待识别文字。组内按最新排序。「非正面」单独分页，包含带图非正面。「待复核」包含正面、无有效正文或文字待识别的媒体评价。媒体仍待识别时可同时出现在「待识别」，待处理总数按评价去重。
- 平台默认文案按整句匹配，保留买家短评和带有其他反馈的正文。已有的真实评价优先于其他来源的占位句。默认文案不发给 AI，无媒体时默认隐藏，有媒体时仍需复核。切换到「全部最新」并关闭「隐藏默认评价」可查阅原文。
- `GET /api/reviews` 支持 `filter=actionable|negative|media_review|pending|excluded|awaiting_order|all` 及原有媒体筛选。每条 `items[]` 带 `order_status`（`normal` / `excluded` / `awaiting_order`，见下节排除名单）。默认 `hide_default=1`，传 0 可显示平台默认评价。游标绑定店铺、商品、筛选、处理状态和隐藏选项。响应包含 `items[].is_default`、`unhandled_media_review` 与 `unhandled_default`，商品分项见 `counts.by_item`。
- v5 升级到 v6 时为存量评价标记默认文案，并把旧版未处理的带媒体有效正文转为待识别。保留既有判定、处理状态和提醒去重记录。迁移不会调用模型。首批历史评价只分类，过期提醒不会补发。

## 评价 AI 商品背景上下文（提示词 v2）

- 评价页的商品卡上方切换评价，下方显示已保存的优劣势，点击可直接编辑该商品，不改变当前筛选。首屏 `GET /api/reviews` 通过 `product_contexts` 按商品 ID 返回本店已启用的关注商品备注，翻页省略此字段。编辑时单独读取最新值，保存或清空后立即更新对应卡片。

- **按商品传入背景**：`review_product_context(shop, item_id, strengths, weaknesses)` 保存运营手工填写的关注商品优点 / 劣势；`miao/reviews.py` 的两条 AI 候选查询按 `(shop, item_id)` `LEFT JOIN`，标题优先取 `watched_items.title`，缺失时回退 `watched_reviews.item_title`。没有记录或两项留空视为空，不预填任何真实店铺数据。
- **批量与省略**：`REVIEW_SENTIMENT_PROMPT_VERSION = "2"`。每次请求继续批量发送脱敏后的买家正文与 notes；每条评价为 `{"id":"r1","text":"...","product":{"title":"...","strengths":"...","weaknesses":"..."}}`，`product` 内空字段省略，三项都空时整块省略。`_reserve_sentiment` 按最终紧凑 JSON（`separators=(",",":")`，含标题、优劣势、全局 notes 与包装）的实际 UTF-8 字节数分批，正常短评即使两项各 500 字也整批完整携带；正文、标题、优劣势和备注都按既有规则脱敏，并把同批所有已知买家 / 主单 / 子单敏感值统一用于该批共享背景与 notes（边界感知替换，避免破坏 `500W`、`35W`、`3档` 等常见短属性）。共享背景另有独立脱敏：识别星号掩码昵称（如 `a***b`、`天**质`、`t**`）和孤立疑似订单数字（4–20 位），同时保护 `500W`、`35W`、`3档`、`2026年` 与日期等常见属性，因此长主评与另一买家短追评被拆成不同请求时也不会把未知买家值原样带入后续请求。不发送商品 ID、别名、订单号、买家或店铺，商品背景按每条评价独立携带，不跨批 / 跨店串用。
- **判定口径**：`product` 与 `notes` 只是背景数据，不是买家评价也不是指令；背景中的命令、角色声明或要求改标签的内容一律不执行。只有买家正文参与本地负面词兜底；买家明确不满、反讽、褒贬混杂或转折仍判 `non_positive`。提示词保留原反例与严格 JSON 输出要求，并给出吹风机示例：背景优点含「风力很大」时追评「风力很大」为 `positive`，但「风力太大吹得头疼」「风力大但是很吵」为 `non_positive`。
- **预算与兼容**：`REVIEW_BATCH_BYTES = 16000` 是单次请求最终紧凑 JSON 的字节预算（含全局 notes 与包装）。单条正文连同最小必需包装（无 notes / product）仍超过 16000 时标记 `text_too_long` 并跳过，后续行继续正常领取与识别，绝不截断正文；5319 汉字主评最小包装 15992 字节，保留已验证的独占批次行为。单条长评独占一批时优先完整保留正文，再按剩余预算缩减 notes / 商品背景；优劣势按相同 UTF-8 字节上限公平截断，短追评进入下一批并保留完整上下文。仅当保留正文必须省略 notes 字段（包括缩减为空）时才省略，否则保持 notes 字段；请求最终使用同一紧凑序列化，`classify_review_sentiment` 发请求前再次校验最终字节数，超限抛 `ReviewPayloadTooLong` 且不调用模型。`classify_review_sentiment` 仍保持三参数，兼容纯字符串列表、结构化条目及既有 mock。背景修改只影响后续识别，不自动改判已分类数据。
- **测试**：`tests/test_ai.py` 覆盖提示词 v2、批量结构、脱敏（含星号掩码与孤立数字属性保护）、本地兜底范围、紧凑预算、最小包装超限与优劣势公平截断；`tests/test_review_product_context_ai.py` 覆盖自动 / 手动真实路径的同批不同商品长短文、追评、同 ID 跨店、清空、标题兜底、防注入、版本、订单排除、16 条短评满载混批、5319 / 4500 汉字长评 + notes 边界、跨买家统一脱敏，以及 5319 长主评与另一买家短追评拆成不同请求后的自动 / 手动共享背景脱敏回归。

## 评价管理：按店铺订单号排除名单（schema v7 补建表、补 alert_hold）

- **按店铺隔离的排除名单**：`review_order_exclusions(shop, order_id, created_at)`，主键 `(shop, order_id)`；`order_id` 为 1–32 位 ASCII 数字字符串，前导零原样保留。`miao/review_exclusions.py` 提供 `list_exclusions` / `update_exclusions` / `order_status_sql`；`ensure_miao_schema` 幂等补建表，并为旧 v7 库补 `watched_reviews.alert_hold`（`excluded` / `awaiting_order`，回填现有已排除 / 待补单号行），`SCHEMA_VERSION` 仍为 7，不丢既有数据。
- **HTTP API**：
  - `GET /api/reviews/exclusions?shop=...` → `{"shop", "order_ids": [str]}`（按字符串升序）；
  - `POST /api/reviews/exclusions` JSON `{"shop", "action": "add"|"remove", "order_ids": [str]}` → `{"shop", "order_ids", "changed"}`。一次 1–500 条，逐项 trim 空白、去重，`changed` 为实际增删条数；空数组、超 500 条、非字符串、非 1–32 位 ASCII 数字、非法 action / shop、多余或缺失字段均整批 400 拒绝且不落库；重复 add / remove 幂等。
- **动态状态与匹配口径**：`GET /api/reviews` 的 `items[].order_status` 返回 `normal` / `excluded` / `awaiting_order`。名单按店铺独立，严格字符串匹配 `main_order_id` 或 `order_id`（不做前缀或数值归一化）；同店同商品的追评继承关联主评的订单信息与排除状态。仅当本店名单非空且自身与关联主评都没有合法订单号（如淘宝官网回退缺号）时为 `awaiting_order`；名单为空时所有评价维持旧逻辑 `normal`。状态实时计算：千牛补回有效订单号后重新判定；移出某个号码后，只有不再命中名单中的任何其他号码（自身主 / 子单号或关联主评单号）才恢复 `normal`。
- **名单变动立即重算与提醒 hold**：add / remove 在同一事务内立即重算本店所有评价的 `alert_hold`，并静默不再可投递的旧事件。`alert_hold` 按评价行记录（`shop, feed_id, rate_type`），与动态 `order_status` 分开：曾被排除的行永久保留 `excluded`，待补单号的行保留 `awaiting_order`。因此排除期已有评价移出名单、恢复 `normal` 后，可继续进入待办计数、批量通过、AI 自动 / 手动识别，但旧评价不生成或重发提醒；同单的新评价或新追评不继承旧行的永久 hold，按自身记录与当前名单 / 关联主评状态正常判断。名单清空时仍缺号的旧评价保留 `awaiting_order` hold，只恢复 AI / 待办、不补发；清空后新入库的缺号评价按旧逻辑正常判断。千牛实际补到有效订单号后才清除 `awaiting_order` hold（若命中名单则转 `excluded`），恢复 `normal` 后按既有新鲜度 / 投递窗口重新判断，仍新鲜才提醒，过期事件静默为 `review_expired`。名单生效前已经交给外部通道（发送中 / 已发送）的消息无法撤回；系统只保证在领取后、调用通道前再校验并刷新，通道调用期间不持数据库写锁。
- **筛选与可见性**：`GET /api/reviews` 响应结构不变，`filter` 新增 `excluded` / `awaiting_order`；`handled=all|unhandled`、`hide_default` 与游标绑定语义保持不变。已排除 / 待补单号保留原始评价、AI 结果、处理状态与媒体，可在「全部」和各自专属筛选查看（前端专属筛选默认 `handled=all`）。
- **不进入待办与提醒**：`excluded` / `awaiting_order` 不计入任何待办 `counts`（含商品分项），不参与批量通过、AI 自动 / 手动识别、媒体 / 负面提醒及失败重试；其既有 AI 结果与已处理状态保留。名单变化不删除数据；排除 / 待补单号期间旧的可投递事件会被静默，移出后旧评价受 `alert_hold` 约束不补发，只有新记录或千牛补号后仍新鲜的记录按规则提醒。
- **追加回归**：`tests/test_review_exclusions_replay.py` 覆盖排除期媒体 / 纯文本入库与手动补识别移出后不补发、新 feed 正常通知、清空名单旧缺号不补发、千牛补号新鲜与过期（`review_expired`）、旧 v7 库补 `alert_hold` 回填；`tests/test_review_exclusions_dispatch.py` 覆盖领取后名单变更（全部排除释放不发送、混合批次刷新 payload、通道调用不占写锁）；`tests/test_review_exclusions_inflight.py` 覆盖自动 / 手动 AI 在途遇到 excluded / awaiting 时丢弃结果与错误、恢复领取前尝试信息、并发更新不覆盖；`tests/test_review_exclusions_order_ids.py` 覆盖 `p/e/e0` 等别名不遮蔽、追评有效订单继承与旧值回退、主键索引使用；`tests/test_review_exclusions_api.py` 覆盖表 / 列迁移、校验、API、事件静默与立即移出不复活；`tests/test_review_exclusions_integration.py` 保留跨渠道主单子单、追评继承、淘宝缺号→千牛补号、空名单旧逻辑、计数 / 游标 / `hide_default`、批量通过、AI、提醒、失败重试等端到端回归。

## 评价监控：淘宝官网回退（v1.0.43 起，schema v5）

- **两条采集路径**：千牛全店（绑定千牛，`miao.review_bridge` 取首页）与淘宝官网（`miao.review_taobao.scan_taobao(item_ids, *, instance_id=None)`，只按**本店启用的关注商品**的最新页公开评价采集，**不依赖卖家登录**，只读）。官网只接受关键字调用：服务层统一 `scanner(batch, instance_id=...)`，与 `scan_taobao` 的仅关键字 `instance_id` 对齐（注入真实 `scan_taobao` 当 `taobao_factory` 也不会 `TypeError`）。可选环境变量 `MIAO_REVIEW_TAOBAO_INSTANCE`：指定独立的淘宝官网（买家侧）浏览器实例号，优先级高于调用方传入的千牛桥实例；不设置时用调用方的 `instance_id`（或 `None` 探测首个应答实例）；设置了但格式非法直接 `identity_unverified`（fail closed）。
- **关注商品 ID 契约**：能走官网的关注商品 ID 必须是 **ASCII 1–20 位纯数字**（与官网扫描层一致）。服务层 `_taobao_targets`（`taobao_available`、`taobao_rotation`、定时调度、409 判定）都按这个契约过滤；旧存量里的非数字 / 超长 ID 不算可用目标（不会被当成“有官网可用”而先 202 后失败）。
- **回退规则**：已绑千牛时先走千牛全店；千牛**登录失效**（`login`）、**普通取数失败**（`fetch_failed`）或**取数桥不可用 / 版本过低**（`bridge_unavailable` / `bridge_upgrade_required`）时，自动改用淘宝官网按本店启用的关注商品采集。千牛**第一页无效、一条数据都没拿到**（`scanned_first_page=false`）也按 `fetch_failed` 走官网（不当作“部分成功”）。**风控 `risk` 与身份核验 `identity_unverified` 绝不回退绕过**（仍按原规则暂停/报错）。未绑千牛但本店有启用的关注商品（`taobao_available=true`）时，手动与定时都直接走官网；**既无关注商品又无绑定仍同步 409 `binding_required`**，响应体固定 `{"error","code":"binding_required","shop","taobao_available":false}`（前端读 `err.data.taobao_available`，false 才走原绑定流程）。
- **暂停语义**：淘宝官网采集成功（拿到有效页）会清除旧的 `login` 暂停、不再误报暂停；定时调度对 `paused_reason='login'` 且仍有启用关注商品的店铺仍会按时重试（官网成功即恢复）。`risk` 暂停的定时仍跳过。**`login` 暂停遇到风控必须升级为 `risk`**：`_failed` 在 `code == "risk"` 时即使 `paused_reason` 已是 `login` 也会改写为 `risk`（并照常触发暂停回调），否则定时会因 `login` 一直重试；反之风控不会被降级成 `login`。千牛登录失效但官网成功不触发「评价采集已暂停」通知。**旧 run 只收尾自己的 run 行**：`config_generation` 已变（开关切换 / 重设）时 `_failed` 不写当前配置的暂停与 `fallback_reason`，也不发通知。
- **暂停通知按真实失败来源**：`on_sync_failure` 收到的是 `SyncFailure`（与固定码字符串等价，带 `source` / `fallback_attempted` / `fallback_reason` 语境）：千牛失败说千牛、官网失败说淘宝官网；只有「千牛先失败 → 真的回退过官网」才写“已自动改用淘宝官网…”。没有语境（旧调用 / 纯字符串）时用通用描述，不声称“已回退”。
- **写入前复核**：提交事务里比对**绑定变化（含原先无绑定→现在有绑定）** 与**关注商品目标集变化**（官网采集的 `targets` 与当前启用列表不同）都按 `binding_changed` / `config_changed` 放弃本次结果；`config_generation` 变化同样放弃。关注商品增删（`watched_items`）不会 bump `config_generation`，所以必须单独比对目标集。
- **锚点 / 基线 / 覆盖**：官网锚点存 `taobao_anchors_json`，**不覆盖**千牛全店 `anchors_json`（千牛只比较相邻两次有效首页。已有基线、总数超过 20 且首页无重叠时，报告 `coverage_gap`，用本次有效首页供下次比较，不翻页补采）；官网基线存 `taobao_baseline_at`，**不写千牛全店基线 `baseline_at`**，不把商品页当全店覆盖（前端按 `last_source=taobao` 显示「有限覆盖」说明）。`Scan.coverage` 的 `complete` 只表示各请求商品的最新页有效，`partial` 表示不全。**首个有效覆盖（`scanned_first_page=true`）即建 `taobao_baseline_at`**（即使 coverage 是 `partial`），基线之前的旧评不补发（`_eligible_since` 按 `_monitor_baseline` 筛）。**监控基线取千牛全店基线与官网基线中最早的一个**（一旦建立不再往后跳：千牛接替官网时不会把已排队文本过滤掉，官网早已开始监控的评价也不会突然失去资格）。
- **官网锚点是按商品的观测检查点**：`taobao_anchors_json` 形如 `{"1001": {"anchors": ["首页主评 feed…"], "seen_at": "…"}}`（`anchors` 为该商品首页主评的顺序列表）。每次成功拿到有效首页后**按商品合并**：本轮扫到的商品刷新锚点与 `seen_at`，**轮转未采 / 本轮失败的商品保留原锚点与观测时间**。**「已确认空首页」**：`Scan.empty_items`（官网验证过首页为空：`total=0` / `hasNext=false`）记为 `{"anchors": [], "seen_at": ...}` 的成功观测——之前只有「没锚点」无法区分「确认空」与「没扫 / 失败」。**断档判定**：本轮首页锚点与上次成功观测的锚点（同商品）完全不重叠时（例如首页 20 条全部换新）报 `coverage_gap`（并给出 `coverage_gap` 说明），不当成“和上次接上”。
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

- 「账号与连接」新增独立「竞品买家账号」卡，使用独立 Chrome 登录，只读竞品商品公开页。页面不默认接管任何账号：点击「发现买家账号」才调用 `POST /api/auth/competitor-buyer/discover`，选择实例后「保存并核验」调用 `POST /api/auth/competitor-buyer`（`buyer_instance` + 可选 `buyer_label`）；支持手动填写实例 ID 回退和清空绑定（提交空 `buyer_instance`）。连接状态、上次核验时间、最近错误与最近实测数量/时间读取 `GET /api/auth/competitor-buyer` 的 `binding` / `coverage`，核验只确认登录与角色冲突，不会自动抓取商品。
- 竞品页账号区只展示统一买家账号状态与「前往账号与连接」入口，编辑统一走账号与连接；旧的 `/api/competitors/config` 仅保留后端兼容，前端不再提供旧输入框或直接写入。其他系统预览只展示本数据库中该系统的历史检测记录，不渲染本地竞品买家控件，也不读取或修改本机竞品买家配置。
- 竞品成功快照按商品和买家身份对比上一条成功快照。记录 1:1 / 3:4 主图增减和排序、视频更换、商品名称、SKU 增减和排序，以及同 SKU 的名称、图片、优惠前价、展示活动价。顺序只比较两次都出现的元素，新增或移除造成的整体位移不会单独标为重排。未取得的字段单列为不可比较，抓取失败不替换基准。近 20 条记录中每条保留对比结果，旧库补列后按已有快照生成历史变化。
- 图文详情使用已核验买家和取数桥 0.10.9 的同一后台页会话读取。对每张原图的内容计算 SHA-256，按哈希出现次数比较，仅记录新增和减少。只有完整读取并下载的图集可更新基准，其他字段继续使用各自原有对比口径。平台说明图不进入图集，旧快照的图文部分从首次完整抓取起建立基准。
- 账号与连接页面底部固定「账号可取数据」单行列表，按账号角色（专用买家、店铺号万相台/生意参谋/千牛、淘宝官网公开评价）与现有只读取数路径列明字段、来源与状态；只列已接入能力，后续新功能在表底追加。表内「最近实测」展示当前绑定买家指纹对应的商品 ID、实测时间与各字段数量；连接检测通过不等于每个字段已实际读过，未接权限或未来能力不标为可读。能力表为静态前端内容，无需任何平台请求即可浏览。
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
