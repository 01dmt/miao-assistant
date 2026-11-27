"""喵助理全局路径与环境配置。"""
from __future__ import annotations

from datetime import timedelta, timezone
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DEFAULT_DB = Path(os.environ.get("MIAO_DB") or (DATA_DIR / "miao.sqlite3")).expanduser().resolve()
LOG_DIR = DATA_DIR / "logs"

# 底层只读取数引擎目录（可通过环境变量覆盖）
ALIMAMA_ROOT = Path(os.environ.get("MIAO_ALIMAMA_ROOT") or (ROOT.parent / "alimama")).expanduser().resolve()
SYCM_ROOT = Path(os.environ.get("MIAO_SYCM_ROOT") or (ROOT.parent / "sycm-cli")).expanduser().resolve()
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
