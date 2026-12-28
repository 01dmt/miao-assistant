# Vendor: 取数引擎与取数桥扩展

本目录收编了喵助理依赖的只读取数引擎与 Chrome 取数桥扩展，统一随 `miao-assistant` 主仓库版本同步维护与发布：

- `vendor/alimama/`：源自上游 MIT 开源项目 `rakei076/alimama-cli`（保留原 `LICENSE`），已内置本地深度定制的取数桥扩展（`extension/unpacked`，当前版本 `v0.10.13`，支持千牛评价只读路由、自有标签页精准关闭、竞品单页切 SKU 拟人批量抓价与 `icoss!` 图文详情）。
- `vendor/sycm-cli/`：源自上游 MIT 开源项目 `rakei076/sycm-cli`（保留原 `LICENSE`），已内置商品 360 搜索词 XLS 导出等本地定制能力。

## 路径解析优先级
`miao/config.py` 与 `scripts/deploy_nas.sh`、`scripts/build_win_portable.sh` 均按以下优先级定位取数引擎：
1. 环境变量 `MIAO_ALIMAMA_ROOT` / `MIAO_SYCM_ROOT`（Docker / NAS 容器内使用 `/app/alimama`、`/app/sycm-cli`）；
2. 本仓库内置目录 `vendor/alimama`、`vendor/sycm-cli`（默认）；
3. 上级同胞目录 `../alimama`、`../sycm-cli`（兼容旧目录结构）。
