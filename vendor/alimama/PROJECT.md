# 店铺 CLI 与本地数据项目规范

本文件是当前仓库的静态项目规范。临时任务与交接记录放在 `.tasks/`，验收记录写入 `docs/VALIDATION.md`。

## 仓库定位与看板区分（重要）

- 本仓库（`alimama/`）主要承担万相台 CLI 取数通道与本地仓库基础脚本；其自带的 `scripts/shop_dashboard.py`（`:4310`）仅为早期旧版看板。
- 用户日常使用的实时经营看板是相邻目录的 **喵助理**（`/Users/liman/Developer/miao-assistant`，Mac 本地测试端运行在 `:4320`，Unraid NAS 生产端运行在 `10.10.10.3:4320`）。
- 凡涉及「喵助理」看板页面、菜单栏（如「关注商品」下的 `小时报 / 日报 / SKU / 标题 / 投流`）、重启测试或发布上线，均应在 `/Users/liman/Developer/miao-assistant` 中修改并重启 `:4320` 验证，不要误改本仓库的旧版 `:4310` 看板。

## 范围与存储

- 保留现有 CLI、扩展及命令行为；店铺取数只读，不写平台、不外发数据。
- 本地数据默认存放在被 Git 忽略的 `data/`。凭证、Cookie、Token 不入库、不入日志、不回显。订单或客服个人信息不作为默认采集范围。
- 每个数据集单独定义统计口径、自然键和覆盖状态；欠缺数据不能填零。商品 ID 按文本保留；盘中快照按源数据时间入库，不能视为日结或跨快照累加。

## 技术与验证

- 保持已有 Python 技术栈；新增本地入库工具使用 Python 标准库 `sqlite3`，不新增依赖。不设默认对外服务或后台调度。
- 现有 `tb/` 为 CLI 主逻辑，`extension/` 为扩展，`scripts/` 为本地工具，`docs/` 为数据与验收说明，`tests/` 为新增本地工具的测试。
- 变更最小化；未明确的数据域、回补时间、定时规则先沟通。用 `python3 -m unittest discover -s tests` 和 `PRAGMA integrity_check` 验证本地库。
- 不主动执行 Git 提交或推送；交付时给出建议的提交消息（老板明确说「提交」时才提交，且只提交本地 `main`）。

## 本地定制基线（相对上游 `rakei076/alimama-cli`）

- **上游关系**：`origin` 指向上游 `rakei076/alimama-cli`，本机没有写权限，**不推送上游**；所有定制只留在本地 `main`。跨仓发布由 `../miao-assistant/scripts/deploy_nas.sh` 把 `extension/unpacked/` 同步到 NAS 的取数桥扩展目录，改完扩展需在 Chrome `chrome://extensions` 里重新加载才生效。
- **扩展 `0.10.1`**：千牛评价只读 POST 白名单（仅 `https://h5api.m.taobao.com/h5/mtop.rm.sellercenter.list.data.pc/1.0/` 精确路径）＋ 令牌按接口域名读取（`COOKIE_URL`）。`miao-assistant` 侧 `min_extension` 依赖该版本，版本号只能升不能回退。
- **扩展 `0.10.2`（标签页防误关红线）**：`owned` 自有标签页机制——只有扩展自己 `chrome.tabs.create` 出来的发射台才允许在空闲 60 秒后被关；用户自己打开的页面（如万相台 `https://one.alimama.com/index.html`）与被用户 `onActivated` 接管的标签页永不被自动关；`scheduleClose()` 内**严禁**按 URL 批量 `chrome.tabs.query` 关页，关闭前必须 `chrome.tabs.get(id)` 复核 `tab.active !== true`；`owned` 记入 `chrome.storage.session`（包 `try/catch`），Service Worker 重启后仍只认自己建的页。`../sycm-cli` 的扩展副本（`0.9.1`）与本仓保持同一份实现。
- **生意参谋搜索词 XLS 导出定制（`background.js` `pageFetch()`）**：`https://sycm.taobao.com/cc/item/title/word/excel.json` 返回的是二进制 XLS，`response.text()` 会损坏字节；命中 XLS 魔数或 `Content-Disposition: attachment` 时改读 `arrayBuffer()` 并以 `sycm-title-export;base64,<base64>` 形式回传，由 `../sycm-cli` 侧解码解析（`tb/platforms/sycm/title_export.py`）。非二进制响应仍走原来的 `r.text()`。
- **测试基线**：`node --check extension/unpacked/background.js`；`node --test tests/*.test.cjs`（`owned_tabs` 9 条 + `review_bridge` 12 条）；`python3 -m unittest discover -s tests`（Python 侧会代跑 node 用例）。放行规则段（`// ---- 放行规则开始` 至 `// ---- 放行规则结束`）必须保持自包含：测试会把这段原样抽到 vm 沙箱里跑 `allowed()` / `isPage()`。
