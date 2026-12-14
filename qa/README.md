# 喵助理独立 QA 回归（仓库内归档）

本目录是从独立 QA worktree 提升进版本库的回归资产：启动器、用例脚本、沙箱配置与历史报告。
脚本从**仓库根目录**运行，证据写入 `qa/evidence/`（已在 `.gitignore` 中忽略，不入库）。

## 前置依赖

- macOS（依赖系统 `/usr/bin/sandbox-exec` 做断网与目录隔离）与已安装的 Google Chrome；
- Python **3.12+**（3.9 跑不动 `tests/` 里的 `TestCase.enterContext`）；
- Node（跑 `tests/test_report_frontend.cjs`）；
- 无第三方依赖，不需要 `pip install` / `npm install`。

解释器默认先探测 `/opt/homebrew/bin/python3.12`、`/opt/homebrew/bin/node`，找不到再回退 `PATH`；也可显式覆写：

```sh
PYTHON_BIN=/usr/local/bin/python3.12 NODE_BIN=/usr/local/bin/node ./qa/run.sh my-tag
```

## 标准复跑命令

```sh
# 1) 仓库自带测试（Python unittest 全量 + Node 前端测试），纯离线沙箱，退出码 0 即通过
./qa/repo-tests.sh

# 2) 独立回归（全量 104 项断言 + Chromium 真实页面），<标签> 只允许字母数字下划线连字符
./qa/run.sh <标签>                 # 等价于 ./qa/run.sh <标签> all
./qa/run.sh <标签> scheduler       # 只跑调度/通知时序
./qa/run.sh <标签> reports         # 只跑指标、消息与导出
./qa/run.sh <标签> pagination      # 只跑上游分页

# 3) 对某次证据目录核对最终消息区块（可选）
python3.12 qa/verify-final-messages.py qa/evidence/<标签>-<HEAD>-<时间戳>
```

示例：`./qa/run.sh archive-verify`。每次运行都会新建 `qa/evidence/<标签>-<HEAD>-<时间戳>/`，
保存逐案 `results.json`、`run.log`、源文件 SHA-256 与已跟踪文件状态；断言失败退出 1，运行报错带堆栈或独立日志。

## 目录结构

| 路径 | 用途 |
| --- | --- |
| `qa/run.sh` | 独立回归启动器：建证据目录 → 在 `sandbox-exec` + 空环境里跑 `regression.py` |
| `qa/repo-tests.sh` | 仓库自带测试启动器：Python 全量 unittest 与 Node 前端测试并行，各自留日志 |
| `qa/regression.py` | 回归用例主体（调度时序、通知去重、指标与展示、分页等断言） |
| `qa/browser.cjs` | 受控 Chromium 驱动（DevTools 管道），由 `regression.py` 通过 `QA_NODE` 调起 |
| `qa/verify-final-messages.py` | 从一次证据目录里核对最终消息区块 |
| `qa/loopback.sb` | macOS 沙箱配置：禁网（仅允许回环与 Chromium SingletonSocket），仓库可读、只允许写 `qa/evidence/` |
| `qa/reports/` | 历史基线/候选报告归档 |
| `qa/evidence/` | 运行时证据，**不入库**（`.gitignore` 已忽略） |

## 历史报告

| 文件 | 内容 |
| --- | --- |
| `qa/reports/v1.0.37-baseline.md` | v1.0.37 发布基线实测（HEAD `4fc393b`）：40 通过 / 48 未通过 / 10 观察 |
| `qa/reports/v1.0.38-rc1.md` | v1.0.38 首轮冻结候选（HEAD `2dcafad`）：102 通过 / 2 未通过 / 10 观察 |
| `qa/reports/v1.0.38-rc2.md` | v1.0.38 第二轮冻结候选（HEAD `b478104`）：104 通过 / 0 失败 / 10 观察，验收通过 |

报告正文是当时实测的原始记录，里面的 `./qa-regression/candidate/...` 命令与 `qa-regression/evidence/...`
链接指向归档前的独立 QA worktree；在本仓库里对应的新路径是 `./qa/run.sh` 与 `qa/evidence/`。
原始证据目录（约 154MB）未入库，只保留报告结论。

## 用例范围

| 范围 | 执行方式与证据 |
| --- | --- |
| 日报时序与通知唯一性 | `schedule-*` 含初始与独立重启进程日志和 SQLite。实际调度线程使用可控刻度，仍经正常异步补数入口和真实持久化。09:05 前已齐、09:05 补齐、09:05 部分成功且 12:05 补齐、渠道 B 早间失败午间恢复。每组均为同一昨日日期、同场景、两个虚拟 Bark 实例。正式自动调用与另库的正向发送对照分别记录。 |
| 并发 | `schedule-contention` 两个独立进程共用一库，父进程持真实 SQLite `BEGIN IMMEDIATE`，两子进程分别证明即时写锁争用并记录锁释放后的尝试，同日同渠道期待至多成功一次。 |
| 小时消息路由 | `reports/backend.json` 从实际小时查询构造有无异动，验证简报、异动、双订阅，经通知钩子捕获虚拟收件，额外验证仅计划模式手动不发。 |
| 指标与展示 | `reports/backend.json`、`browser.json`、CSV、PNG 同源。浏览器访问实际 Miao HTTP handler，点击应用原生导出并记录 Chrome 下载事件，读取真实落盘文件。日报和小时样本均为同一合成商品和业务日期；标准样本当天末次小时快照之后没有额外活动，因此该快照累计与已结算日报输入一致。另各测 250/80、零花费、显式零归因、缺整源、缺全字段和部分缺字段、单双源区间、负修订、重复映射、订单标记、计划共享、固定窗口及七款（各支付 1,000 至 1,600 元，总计 9,100 元）。 |
| 分页 | `pagination/*.json` 包含采集命令参数、来源条数、存档状态、尾页记录和恰当的完整性检查。50/51 单品、100/101 计划分别提供可翻页、上游截断不可翻页、继续返回同页三种合成响应。 |
| 历史输入 | 基线/候选报告引用的 `evidence/item-{18,19,20}.json` 与 `item-19-original.zip` 属运行期证据，未随本次入库（体积原因），结论以 `qa/reports/` 报告为准。 |

## 运行边界

启动器使用空环境、合成 HOME／数据库／采集工具目录和独立 Chrome 配置。macOS 沙箱封锁非回环连接及实际用户配置目录，测试启动时检查远端文档保留地址在内核层返回 `EPERM`，同时验证真实 Orca 配置目录不可读取。应用服务器仅绑定随机 IPv4 回环端口并拒绝 POST。独立浏览器通过 DevTools 管道受控，沙箱允许 Chromium 启动所需的本机 SingletonSocket 绑定，页面 CSP 限制资源和 API 为当前回环来源。各集成的采集与发送均替换为可审计合成输入。

负修订只核查签名差值保留和对应出口实际值，最终分母、分子和合计口径待产品确认（口径落定后在 PR-D 统一更新断言）。订单标记属于测试夹具，数据源为计划级聚合，不能验证真实重叠订单的判重、渠道归因及共享计划跨商品分配规则。15 日归因窗口来自本基线日结采集的正式 scope，合成查询同时提供 1 日和 30 日的数据以识别串窗。真实上游分页参数、真实调度环境、真实采集和收件不在本次隔离测试范围内。
