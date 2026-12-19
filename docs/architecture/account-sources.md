# 喵助理如何按账号取数

核对日期为 2026-12-20。主线以当前工作区为准，版本文件标记为 `1.0.43`，含尚未提交的改动。本机运行的 `1.0.42+quiet.4` 有额外模块，见下方“本机扩展”。本文没有改变运行配置。

**关注商品先确定所属店铺，再由该店授权的店铺账号读取后台。** 个人账号只能用于买家侧观察，不能替店铺账号读取经营数据。即使商品 ID 相同，店铺后台的 SKU 销量和买家看到的价格也要分别记录来源。

## 关注商品与店铺账号的关系

[watched_items](../../miao/schema.py#L172) 通过 `(shop, item_id)` 保存关注关系。[采集器](../../miao/collector.py) 按店铺查主档和授权，多个商品可以共用同一店铺的后台账号。千牛评价仍单独绑定。

在「账号与连接」添加店铺授权时，填写生意参谋返回的完整店名、主账号 UID 和对应的取数桥实例。首次核验以真实 `runAsShopTitle` 和主账号 UID 为准，核对取数前后的操作员 UID。重新核验同一家店可以更换操作员，不能改变主账号归属。若本地历史仅存别名，应先核清历史归属，系统不自动改名或合并历史数据。

[授权模块](../../miao/account_sources.py) 按系统把记录存入 `miao_settings` 的 `account_sources:<platform>`。GET `/api/auth/sources` 读取本系统授权及关注数量。POST 同路径提交 `bind` 或 `disable`，首次 `expected_version=0`，更新须匹配当前版本。停用保留记录，防止回落到原登录。新绑定不改变系统全局账号。

以下为设计约束。既有商品暂不做批量归属重验，批量任务仍需指定店铺。

| 关系 | 建立和使用规则 |
|---|---|
| 关注商品 → 所属店铺 | 添加时从已核验的店铺商品主档选择，手填 ID 时用该店后台核实归属。仅凭公开链接、标题或接口成功码无法确认归属。历史记录缺少证据时保留并标记待核验，禁止按当前登录批量改绑。 |
| 店铺 → 授权店铺账号 | 按稳定店铺标识和所需后台权限查找明确绑定的账号。分别记录经营主体、操作员和绑定版本。缓存仅用于恢复该账号的会话。 |
| 后台任务 → 店铺与授权 | 批量任务按店拆分。入队固定店铺、商品范围、所需权限、账号及绑定版本。执行和写入前复核，变更时停止旧任务并重新解析。缺绑定、登录失效、权限不足分别提示，只拦截受影响的任务。 |
| 竞品 → 个人账号 | 仅采集买家可见信息。即使竞品关联本店关注商品用于分析，也不继承该店后台权限。 |

验收示例：A 店商品排队后，浏览器切到 B 店。即使 B 店账号在线且具备相同平台权限，也不能用它采集 A 店商品或把结果写到 A 店。A 店重新授权同店操作员后，复核通过即可沿用原店铺历史。B 店任务与个人号竞品任务仍可独立执行。

### 多账号与固定网络出口（已预留队列接口）

一条店铺授权对应一份可核验的绑定。同一操作员服务多家店时，每家店使用独立的授权记录。多份授权可以共用一个固定出口。网络出口只描述连接环境，不参与商品归属、店铺权限、买家价格基准或业务去重。

[任务队列](../../miao/task_queue.py) 支持可选的 `TaskSpec.binding`。服务端解析授权后构造只读的 `CollectionBinding`，不从前端请求直接接受绑定。字段如下。

| 字段 | 用途 |
|---|---|
| `account_source_id` | 指向一份具体授权的本地编号，独立于触发方式 `TaskSpec.source` |
| `role`、`shop` | 后台任务使用 `shop` 角色和对应店铺，竞品任务使用 `buyer` 角色且店铺为空 |
| `egress_profile_id` | 固定网络环境的本地编号，任务中不传网络地址、Cookie 或密码 |
| `version` | 授权或网络配置改变时递增，恢复原配置也应递增 |

给 `TaskQueue` 注入只读回调 `binding_lookup(db_path, account_source_id)`，返回当前有效的绑定或 `None`。回调在持有采集锁时运行，不应重复加锁。带绑定的任务在准备和执行前校验，重试沿用原绑定。缺少回调、查询失败、绑定失效或任一字段变化，均以 `source_unverified` 停止。已有任务不传绑定时沿用原有逻辑。

**接入边界。** 当前没有启用出口管理或实际 IP 检测，应用队列已接入授权查询。固定出口仅保留 default 引用。平台限流时按平台要求退避，遇到验证时暂停对应任务。不得通过切换账号、出口或重建任务重置限制。

## 1. 看一条任务先问三个问题

| 问题 | 店铺账号 | 个人账号 |
|---|---|---|
| 这是谁的数据 | 店铺主账号代表经营主体，千牛操作员可能是子账号 | 已核验的淘宝买家，价格、优惠、页面内容可能随买家变化 |
| 怎么找到登录态 | 先查本系统每店授权，未登记时沿用原配置。千牛绑定与共享登录另行核验 | 每个数据库一条当前买家绑定，指向独立取数桥实例 |
| 换号后如何处理历史 | 同店不同操作员可接续店铺历史，换店要切换店铺范围 | 同商品只与同一买家指纹的成功快照对比，换买家重新建立基准 |

`shop_uid` 取自主账号 `mainUserId` 或 `runAsUserId`。千牛的 `tenant_id` 标识店铺，`who.uid` 标识操作员。浏览器实例 ID 只用来找连接。头像、昵称、缓存备注都不能证明当前身份。

```mermaid
flowchart TD
    A["页面操作 / 内置调度"] --> Q["任务队列"]
    A --> D["直接请求 · SKU / 标题 / 搜索排行 / 加关注"]
    Q --> S["店铺任务 · 小时 / 日结"]
    D --> S1["店铺采集会话"]
    S --> S1
    E["外部定时脚本"] --> S1
    S1 --> R["生意参谋 / 万相台"]
    R --> W["按店铺存储经营数据"]
    Q --> V["评价任务 · 按店铺绑定"]
    V --> K["千牛评价"]
    V -.符合回退条件.-> T["淘宝官网 · 关注商品公开评价"]
    K --> H["按店铺存储评价和来源"]
    T --> H
    Q --> P["竞品任务 · 个人号"]
    P --> B["独立实例 + 买家指纹校验"]
    B --> F["按商品和买家保存快照与变化"]
    W --> U["本地查询 / 报表"]
    H --> U
    F --> U
    H --> I["评价识别与通知"]
    W --> J["标题分析与经营通知"]
```

图中按业务归属分线。竞品与店铺采集共用数据库锁，但各自判断能否运行，见第 5 节。

## 2. 从入口追到落库

所有路径均相对仓库根目录。Web 入口在 [web/app.js](../../web/app.js) 与 [web/competitors.js](../../web/competitors.js)，HTTP 分发及内置调度在 [server.py](../../miao/server.py)。下表的采集入口均为 POST，查询历史另走 GET。

| 业务与入口 | 实际调用和身份 | 结果与使用方 |
|---|---|---|
| 加关注 `/api/watched` 的 add | `collector.watch_add` 先查本店商品主档，标题或图片不足时可用店铺号查生意参谋 | `watched_items`，决定后续关注商品范围和公开评价目标 |
| 小时报、投流 `/api/sync/trigger` | `_trigger_async_sync_jobs → _sync_task → run_sync_job`，读取任务配置。生意参谋按商品取概览、流量、趋势、实时 SKU，万相台按店铺取计划、计划状态、推广单元 | `sycm.live_item_*`、`alimama.live_campaigns`、`alimama.campaign_status`、`alimama.promo_units`，供小时报和投流分析 |
| 日报与日结补采 `/api/sync/backfill_daily` | `_trigger_async_daily_backfill → _sync_task → backfill_daily_settled`，同一店铺会话按业务日补齐 | `sycm.daily_items`、`sycm.daily_item_flow`、`alimama.campaigns`。日结与盘中累计快照分开 |
| SKU `/api/sku/fetch` | `fetch_item_sku_sales` 调生意参谋 | `sycm.sku_sales`，保留商品与时间窗口 |
| 标题与市场词 `/api/title/fetch`、`/api/title/search_rank/fetch` | `fetch_item_title_analysis` 可联动 `fetch_market_search_rank_for_item`，两者均用店铺号调生意参谋 | `sycm.title_analysis`、`sycm.market_search_rank`，供标题分析。市场词与个人号竞品是两条路径 |
| 本店评价 `/api/reviews/fetch` | `_submit_review_fetch → ReviewService.run_accepted → _collect_run`，优先千牛，符合条件才转官网 | `watched_reviews`、`review_sync_state`、`review_alert_events`。后续可触发识别和通知 |
| 竞品 `/api/competitors/item`、`/api/competitors/fetch` | 前者维护监控对象。后者 `submit_fetch → execute_fetch → fetch_competitor`，只认已绑定个人号 | `competitor_monitors` 存对象，`competitor_states` 存进度，`competitor_snapshots` 存主图、视频、标题、SKU、价格、详情图及变化 |
| 评价补识别 `/api/reviews/reclassify`、标题 AI `/api/title/ai_analyze` | 从本地已采数据构造输入，调用配置的 [AI 服务](../../miao/ai.py)。这里的模型实例 ID 与取数桥实例 ID 无关 | 识别标签、分析报告。模型故障单独处理 |

[collector.py](../../miao/collector.py) 的经营数据集主要写入 [schema.py](../../miao/schema.py) 的 `warehouse_batch / warehouse_row / warehouse_metric`。批次键为 `shop + dataset + report_date + scope`。账号解决授权和追溯，经营报表仍需按店铺、日期和口径聚合。缺失数据不能当成零销量。

**读历史不触发平台登录。** [query.py](../../miao/query.py)、[_base_query.py](../../miao/_base_query.py)、[report_metrics.py](../../miao/report_metrics.py)、[ab_test.py](../../miao/ab_test.py) 负责本地报表、指标和 A/B 对比。[MCP 服务](../../miao/mcp_server.py) 只读本地数据库。评价和竞品页面分别走自己的查询服务。[通知](../../miao/notify.py) 消费本地结果。AI、通知、备份、更新的失败要与淘宝登录失败分开。

## 3. 三条身份校验路径

### 店铺经营

1. 显式指定店铺时先查该店授权。没有传店铺时，先按当前系统配置或唯一的已知店铺确定目标，再核对该店授权。多店库无法确定目标就拒绝执行。
2. 经营任务在入队时记录绑定。执行时只使用已授权的取数桥实例，核对操作员 UID 和生意参谋主账号 UID。与共享登录重合时还要检查对应千牛绑定。移除 `TB_ACCOUNT`，避免子命令自行切号。
3. 从未登记授权的店铺沿用原有的 `shop + shop_uid` 和连接方式。旧配置下，非 Windows 的 `auto` 可能直读 Chrome，未固定实例时还可能尝试其他实例。

4. `_call_json_cli → _run_json_cli` 调用相邻的生意参谋和万相台工具。对显式授权的店铺，每次响应都检查身份字段。响应没有可比对的主账号 UID 时，立即再查生意参谋和操作员身份。写入前如有尚未远端复核的新请求，会补做复核。翻页和切换采集内容后不会继续沿用首批的核验结果。发现身份变化时停止该会话。没有身份字段的接口仍无法证明浏览器在两次核验之间从未短暂切换账号。

### 店铺评价

[reviews.py](../../miao/reviews.py) 按 **系统平台 + 店铺** 查 `review_shop_bindings`。多店通过租户 ID，单店可通过已确认的操作员 UID。入队记录绑定、目标集合及配置版本，[review_bridge.py](../../miao/review_bridge.py) 检查实例和请求前后身份，落库前再核对配置。

千牛登录失败、一般取数失败、取数桥不可用或版本不足时，若有有效关注商品且官网采集可用，可以回退。缺少千牛绑定但有目标时也可直接走官网。风控、身份冲突、共享登录已暂停时不能靠换账号继续。官网只覆盖关注商品的公开评价，不能推断全店无新增。

**官网评价不会自动使用竞品个人号。** 共享登录要求使用同一实例和操作员。非共享路径由 [review_taobao.py](../../miao/review_taobao.py) 按环境变量 `MIAO_REVIEW_TAOBAO_INSTANCE`、千牛实例、无绑定时探测首个响应实例的顺序解析。指定了不同的官网实例会与共享登录校验冲突。

### 个人号竞品

[competitors.py](../../miao/competitors.py) 用 `competitor_config` 的实例和买家指纹固定观察者，绑定时排除已知商家身份。入队的 `fetch_token` 带商品、URL、买家身份和两层配置版本。执行前检查配置变化和商家冲突，[competitor_source.py](../../miao/competitor_source.py) 在指定实例复核身份后读取商品，提交时再次验证。只有原买家绑定仍然有效时才能重试。换绑后须重新提交任务。

[competitor_changes.py](../../miao/competitor_changes.py) 在同一商品和买家下对比成功快照。失败只记状态，不能覆盖成功基准。通常保留最近 20 条，另保护最近一份完整详情图基准。换个人号会切换观察历史，商品监控清单仍共用。

## 4. 页面状态、缓存与恢复

| 页面操作 | 实际含义 |
|---|---|
| 打开「账号与连接」 | `GET /api/auth/sources`、`GET /api/auth/config`、`GET /api/auth/competitor-buyer` 读本地记录。页面轮询 `/api/auth/status`。头像来自本地缓存，时间表示上次检测 |
| 店铺一键检测 | `POST /api/auth/check` 调 [platform_checks.py](../../miao/platform_checks.py) 汇总两个经营平台和两个评价入口。恢复条件满足时解除店铺等待，唤起队列。不能证明竞品可读 |
| 店铺缓存查活 | `POST /api/auth/account` 的 check 检查取数桥保存的商家登录。不能据此判万相台或竞品已掉线 |
| 个人号发现、保存、重新核验 | `/api/auth/competitor-buyer/discover` 列候选，基础路径 POST 绑定或清空，`/check` 只比对已绑身份。核验成功与某个商品实际可读分别展示 |
| 查看 ID | 店铺资料区分主账号与操作员，个人号默认显示脱敏 UID。主动查看走 `/api/auth/competitor-buyer/id`，服务重启后内存缺失时可能重新核验 |

[account_cache.py](../../miao/account_cache.py) 读取本机 `~/.miao-assistant/account-cache.json` 的角色、指定实例与缓存备注。取数桥保存登录态。恢复要求当前登录为空、缓存唯一且未过期、身份匹配，恢复后重新核验。遇到其他已登录身份必须停下。打开账号页不会主动切号。

- 店铺共享登录由 [login_recovery.py](../../miao/login_recovery.py) 管理。登录失败时先尝试缓存，必要时请求浏览器辅助登录，最多重试中断的读取一次。120 秒内重复失效、风控或身份冲突可进入暂停。
- 个人号只在实际抓取前发现未登录时尝试缓存恢复。独立核验不做自动换号。买家身份问题影响该买家调度，单商品权限问题按商品暂停。
- macOS 的 [mac_chrome.py](../../miao/mac_chrome.py) 按显式映射静默唤醒，Windows 有专用浏览器管理，Linux/NAS 可连接内置浏览器。三端共用身份校验规则，唤醒方式不同。店铺配置按平台保存，竞品绑定为每库一条，迁移数据库后要核验目标机器的实例。

## 5. 队列与登录隔离

[任务队列](../../miao/task_queue.py) 用 `TaskSpec.source` 记录触发来源，用 `TaskSpec.binding` 固定本次任务的授权。数据库的采集锁仍然限制并发。

| 场景 | 行为 |
|---|---|
| 甲店共享登录暂停 | 甲店等待。明确独立授权的乙店经营任务和个人号竞品任务仍能依次执行。无法确认暂停店铺的旧状态会保守拦下店铺任务 |
| 个人号登录失效或身份冲突 | 竞品按原有买家核验和暂停机制处理，不能借用店铺实例。更换买家后须新建采集请求，旧任务不能跟随新账号重试 |
| 排队后授权变化 | 已绑定任务核验来源和版本。原来未绑定的经营任务发现新增授权也会拒绝继续 |

[双店集成测试](../../tests/test_account_source_integration.py) 用临时库和模拟平台响应覆盖添加授权、添加关注、甲店暂停、乙店与个人号先执行、甲店恢复和按店入库。

**另有两条执行路径。** SKU、标题、排行使用 `queue.observe` 跟踪，HTTP 请求直接运行，采集器自行拿锁。加关注的现场校验也直接进入采集器。[外部定时脚本](../../scripts/run_scheduled.sh) 调 `run_scheduled_jobs`，不经过 Web 队列。仅修改队列不足以统一所有入口。内置整点和日结走队列，评价与竞品另有调度开关。排队中的任务在进程内，数据库中的历史记录不等于可恢复的等待队列。

## 6. 本机扩展与改造顺序

本机测试服务额外提供补单和评价素材库，这些模块未出现在当前工作区。补单查单经 `/api/supplements/lookup → supplements.lookup_order → qianniu_orders.lookup_order`，在线路径直接使用 Chrome 配置，也支持本地导出记录。不能由共享登录卡片推断它使用同一个取数桥。评价素材导入、绑定、导出及目录搜索主要处理本地文件和店铺商品主档。合并版本时应单独核对这两个入口。

仍需单独规划按店自动生成整点和日结任务、按批次长期记录授权来源以及逐店展示实时平台状态。当前额外登记一家店不会自动为它开启定时采集。

## 维护「账号与连接」的渠道说明

页面底部的「各渠道可取数据」由 [web/app.js](../../web/app.js) 中的 `accountChannels` 统一生成。接入新渠道或增加字段时，同步更新这里的渠道名称、使用账号、实际可读字段和使用条件。一个渠道占一行。只在某个模块存在时可用的渠道，还要填写对应导航的 `tab`，例如千牛订单依赖 `watched_supplements`。在 [前端测试](../../tests/test_report_frontend.cjs) 中同步核对渠道与角色、字段的对应关系。

渠道表描述已接入的读取范围。上方账号卡展示最近一次检测结果和时间，连接区展示当前选择与默认配置。新接入的检查结果需要核对店铺、账号和浏览器实例，避免将默认连接的成功记录展示为另一家店铺的检测结果。
