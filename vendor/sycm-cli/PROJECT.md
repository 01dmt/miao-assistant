# sycm-cli（生意参谋取数命令行）项目规范

本文件是本仓库的静态项目规范；临时任务与交接记录放在 `.tasks/`（如有），验收记录写入 `docs/VALIDATION.md`。

## 1. 仓库定位与产品边界

- **是什么**：读取生意参谋（`sycm.taobao.com`）店铺数据的命令行工具（`tb/` 主逻辑 + `scripts/sycm.sh|cmd` 入口 + `extension/` 取数桥扩展 + `tb/mcp_server.py` MCP 服务），帮运营和 AI 助手看首页大盘、商品、交易退款、客服对话，并做日检、周复盘、单品诊断、测款、退货归因。
- **与主项目的关系**：本仓是 `../miao-assistant`（喵助理，`:4320`）的底层生意参谋取数依赖——喵助理通过 `SYCM_ROOT` 指向本仓，用 `scripts/tb.sh sycm …` / `scripts/sycm.sh` 取数。改动本仓前先确认不破坏喵助理的调用契约（命令行子命令、JSON 输出结构、扩展放行规则与版本号 `min_extension`）。
- **只读边界**：只读生意参谋数据，绝不向平台发起写操作、调价或开关变更；数据只交给本机，不上传。
- **上游关系**：`origin` = `rakei076/sycm-cli`（上游作者 Rakel）。本机**不推送上游**（无写权限，也不要尝试），所有定制只留在本地 `main` 提交。
- **跨仓同步**：取数桥扩展与 `../alimama`（`0.10.2`）保持同一份实现；发布由 `../miao-assistant/scripts/deploy_nas.sh` 把 `../alimama/extension/unpacked` 同步到 NAS。

## 2. 本地定制基线（相对上游）

- **取数桥扩展 `0.9.1`（标签页防误关红线）**：与 `../alimama` 的 `0.10.2` 同源同实现——`owned` 自有标签页机制：只有扩展自己 `chrome.tabs.create` 出来的发射台才允许在空闲 60 秒后被关；用户自己打开的页面（如万相台 `https://one.alimama.com/index.html`）与被用户 `onActivated` 接管的标签页永不被自动关；`scheduleClose()` 内**严禁**按 URL 批量 `chrome.tabs.query` 关页，关闭前必须 `chrome.tabs.get(id)` 复核 `tab.active !== true`；`owned` 记入 `chrome.storage.session`（包 `try/catch`），Service Worker 重启后仍只认自己建的页。**改这份后台脚本时两仓必须同步。**
- **生意参谋商品 360 官方搜索词导出**：`tb/platforms/sycm/title_export.py`（`parse_title_search_export` / `download_title_search_words`）解码取数桥回传的 `sycm-title-export;base64,<base64>` 二进制 XLS；命令入口 `item-title-export --item-id … [--date …] [--end-date …]`，输出 `{"rows": [...]}`。二进制响应必须在扩展侧用 `arrayBuffer()` 读（`response.text()` 会损坏字节），扩展侧只对 `https://sycm.taobao.com/cc/item/title/word/excel.json` 且命中 XLS 魔数或 `Content-Disposition: attachment` 时走 base64 通道。
- **新增依赖**：`xlrd>=2.0,<3`（解析官方 XLS），已同步写进 `requirements.txt`、`scripts/*.sh|cmd` 的 uv `--with` 列表与 pip 预检。

## 3. 技术栈与目录职责

- **技术栈**：Python 3.10+（本机 3.12），标准库为主；依赖见 `requirements.txt`（`browser-cookie3`、`curl-cffi`、`websocket-client`、`mcp`、`openpyxl`、`Pillow`、`jinja2`、`xlrd`）。
- **唯一运行入口**：`scripts/sycm.sh`（macOS/Linux）与 `scripts/sycm.cmd`（Windows），内部用 `uv run --no-project --with …` 自带依赖后 `python -m tb "$@"`。
- **目录**：
  - `tb/cli.py` 命令注册与总入口；`tb/mcp_server.py` MCP 服务；
  - `tb/core/` 取数底座（`auth` 登录态、`bridge` 取数桥、`transport`/`client` 请求、`accounts` 多账号、`browsers`、`extension`、`platform` 平台注册、`paths`/`runlog`/`errors`）；
  - `tb/platforms/sycm/` 生意参谋接口实现（`item.py` 商品 360、`title_export.py` 搜索词导出等）；
  - `extension/unpacked/` 取数桥扩展（`background.js`、`manifest.json`、`accounts.js`、`popup.*`）；
  - `tests/` 离线单测；`scripts/` 启动脚本；`references/`、`SKILL.md`、`功能清单.md` 说明文档。

## 4. 本地验证命令集（提交前必跑）

```bash
node --check extension/unpacked/background.js
node --test tests/owned_tabs.test.cjs        # 9 条
python3 -m unittest discover -s tests        # 8 条（内含 node 矩阵与静态守卫）
```

- 测试全部离线（替身 `chrome.tabs` / `chrome.storage.session` + 可控虚拟时钟），不联网、不开真实浏览器。
- 扩展 `scheduleClose()` 的静态守卫在 `tests/test_owned_tabs.py` 里：禁止出现 `tabs.query`、禁止遍历 `SITES`、必须按 `owned` 关闭并复核 `tab.active === true`。

## 5. AI 行为军规

1. 先读本文件再动手；模糊需求先问，不猜。
2. 最小侵入：不顺手重构、不格式化无关代码、不覆盖未提交改动。
3. 依赖管控：非必要不加包（当前唯一新增为 `xlrd`）。
4. 安全脱敏：凭证、Cookie、Token 绝不入库、不入日志、不回显。
5. 提交：交付时给建议的提交消息；仅在老板明确指示时 `git commit`，且只落本地 `main`，不推上游。
