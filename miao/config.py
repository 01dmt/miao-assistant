"""喵助理全局路径与环境配置。"""
from __future__ import annotations

from datetime import timedelta, timezone
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DEFAULT_DB = Path(os.environ.get("MIAO_DB") or (DATA_DIR / "miao.sqlite3")).expanduser().resolve()
LOG_DIR = DATA_DIR / "logs"

# 底层只读取数引擎目录（优先环境变量，其次仓内 vendor/，最后兼容同级目录）
def _resolve_engine_root(env_name: str, folder: str) -> Path:
    raw = os.environ.get(env_name)
    if raw:
        return Path(raw).expanduser().resolve()
    vendored = ROOT / "vendor" / folder
    if vendored.is_dir():
        return vendored.resolve()
    return (ROOT.parent / folder).expanduser().resolve()


ALIMAMA_ROOT = _resolve_engine_root("MIAO_ALIMAMA_ROOT", "alimama")
SYCM_ROOT = _resolve_engine_root("MIAO_SYCM_ROOT", "sycm-cli")
ALIMAMA_FIELDS_PATH = ALIMAMA_ROOT / "tb" / "platforms" / "alimama" / "fields.json"

DEFAULT_EXTENSION_ID = os.environ.get("MIAO_EXTENSION_ID") or "gifdenhgccikkfbodclkdbohicghfhco"
CN = timezone(timedelta(hours=8))

DEFAULT_ALERT_THRESHOLDS = {
    "high_spend_zero_dir_orders": 80.0,   # 单小时花费 >= 80 且直接成交 = 0
    "spend_spike_ratio": 0.8,             # 单小时花费较上一小时涨幅 >= 80%
    "spend_spike_min_spend": 50.0,        # 花费突增最低门槛
    "search_uv_spike": 2,                 # 单小时手淘搜索-商品及其他访客 >= 2
    "low_cvr_min_uv": 50,                 # 单小时单品访客 >= 50 且支付人数 = 0
}
