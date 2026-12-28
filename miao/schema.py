"""SQLite schema extensions for 喵助理 (fully compatible with migrated shop_data.sqlite3)."""
from __future__ import annotations

from datetime import datetime
import json
import sqlite3
from typing import Any

from .config import CN
from .db import immediate_transaction

BASE_WAREHOUSE_SCHEMA = """
CREATE TABLE IF NOT EXISTS dataset_catalog (
    dataset TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    grain TEXT NOT NULL,
    boundary TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS metric_dictionary (
    metric_code TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    unit TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS live_item_batch (
    shop_id TEXT NOT NULL,
    shop_name TEXT NOT NULL,
    snapshot_at TEXT NOT NULL,
    fetched_at TEXT,
    report_date TEXT NOT NULL,
    declared_count INTEGER NOT NULL,
    row_count INTEGER NOT NULL,
    PRIMARY KEY (shop_id, snapshot_at)
);
CREATE TABLE IF NOT EXISTS live_item (
    shop_id TEXT NOT NULL,
    snapshot_at TEXT NOT NULL,
    item_id TEXT NOT NULL,
    title TEXT NOT NULL,
    position INTEGER NOT NULL,
    PRIMARY KEY (shop_id, snapshot_at, item_id)
);
CREATE TABLE IF NOT EXISTS live_item_metric (
    shop_id TEXT NOT NULL,
    snapshot_at TEXT NOT NULL,
    item_id TEXT NOT NULL,
    metric_code TEXT NOT NULL,
    value NUMERIC NOT NULL,
    comparison_raw NUMERIC,
    PRIMARY KEY (shop_id, snapshot_at, item_id, metric_code)
);
CREATE TABLE IF NOT EXISTS warehouse_batch (
    shop TEXT NOT NULL,
    dataset TEXT NOT NULL,
    report_date TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    scope TEXT NOT NULL,
    row_count INTEGER NOT NULL CHECK(row_count>=0),
    source_count INTEGER,
    status TEXT NOT NULL CHECK(status IN ('matched_count','returned','empty','partial','missing','error')),
    note TEXT NOT NULL,
    PRIMARY KEY(shop, dataset, report_date, scope)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS warehouse_row (
    shop TEXT NOT NULL,
    dataset TEXT NOT NULL,
    report_date TEXT NOT NULL,
    scope TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    title TEXT,
    attrs TEXT NOT NULL CHECK(json_valid(attrs)),
    PRIMARY KEY(shop, dataset, report_date, scope, entity_id),
    FOREIGN KEY(shop, dataset, report_date, scope) REFERENCES warehouse_batch(shop, dataset, report_date, scope) ON DELETE CASCADE
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS warehouse_metric (
    shop TEXT NOT NULL,
    dataset TEXT NOT NULL,
    report_date TEXT NOT NULL,
    scope TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    metric TEXT NOT NULL,
    value NUMERIC NOT NULL,
    cycle_raw NUMERIC,
    sync_raw NUMERIC,
    year_sync_raw NUMERIC,
    PRIMARY KEY(shop, dataset, report_date, scope, entity_id, metric),
    FOREIGN KEY(shop, dataset, report_date, scope, entity_id) REFERENCES warehouse_row(shop, dataset, report_date, scope, entity_id) ON DELETE CASCADE
) WITHOUT ROWID;
CREATE VIEW IF NOT EXISTS warehouse_entities AS
    SELECT r.*, b.observed_at, b.status AS coverage_status
    FROM warehouse_row r JOIN warehouse_batch b USING(shop, dataset, report_date, scope);
CREATE VIEW IF NOT EXISTS warehouse_values AS
    SELECT m.*, r.title, b.observed_at
    FROM warehouse_metric m
    JOIN warehouse_row r USING(shop, dataset, report_date, scope, entity_id)
    JOIN warehouse_batch b USING(shop, dataset, report_date, scope);
CREATE VIEW IF NOT EXISTS live_item_snapshot AS
    SELECT b.shop_name, b.shop_id, b.report_date, b.snapshot_at, b.fetched_at,
           b.declared_count, b.row_count, (b.row_count = b.declared_count) AS covers_returned_rank,
           i.position, i.item_id, i.title,
           MAX(CASE WHEN m.metric_code = 'itmUv' THEN m.value END) AS itmUv,
           MAX(CASE WHEN m.metric_code = 'itmPv' THEN m.value END) AS itmPv,
           MAX(CASE WHEN m.metric_code = 'payAmt' THEN m.value END) AS payAmt,
           MAX(CASE WHEN m.metric_code = 'payByrCnt' THEN m.value END) AS payByrCnt,
           MAX(CASE WHEN m.metric_code = 'payItmCnt' THEN m.value END) AS payItmCnt,
           MAX(CASE WHEN m.metric_code = 'payRate' THEN m.value END) AS payRate,
           MAX(CASE WHEN m.metric_code = 'itemCartCnt' THEN m.value END) AS itemCartCnt,
           MAX(CASE WHEN m.metric_code = 'itemCartByrCnt' THEN m.value END) AS itemCartByrCnt,
           MAX(CASE WHEN m.metric_code = 'itemCltByrCnt' THEN m.value END) AS itemCltByrCnt,
           MAX(CASE WHEN m.metric_code = 'payPct' THEN m.value END) AS payPct,
           MAX(CASE WHEN m.metric_code = 'visitCartRate' THEN m.value END) AS visitCartRate,
           MAX(CASE WHEN m.metric_code = 'visitCltRate' THEN m.value END) AS visitCltRate,
           MAX(CASE WHEN m.metric_code = 'taoSeUv' THEN m.value END) AS taoSeUv,
           MAX(CASE WHEN m.metric_code = 'taoRecUv' THEN m.value END) AS taoRecUv
    FROM live_item AS i JOIN live_item_batch AS b USING (shop_id, snapshot_at)
    LEFT JOIN live_item_metric AS m USING (shop_id, snapshot_at, item_id)
    GROUP BY i.shop_id, i.snapshot_at, i.item_id;
CREATE VIEW IF NOT EXISTS latest_qn_catalog AS
    SELECT e.shop, e.observed_at, e.entity_id AS item_id, e.title,
           json_extract(e.attrs, '$.state') AS state,
           json_extract(e.attrs, '$.price') AS price,
           json_extract(e.attrs, '$.stock') AS stock,
           json_extract(e.attrs, '$.sales_30d') AS sales_30d,
           e.attrs
    FROM warehouse_entities e
    WHERE e.dataset = 'qn.item_catalog' AND e.scope = (
      SELECT MAX(b.scope) FROM warehouse_batch b
      WHERE b.shop = e.shop AND b.dataset = e.dataset AND instr(b.scope, '/') = 0 AND b.status IN ('matched_count', 'empty')
    );
CREATE VIEW IF NOT EXISTS latest_ad_campaign_live AS
    SELECT e.shop, e.report_date, e.observed_at, e.entity_id AS campaign_id, e.title,
           json_extract(e.attrs, '$.originalSceneName') AS scene,
           MAX(CASE WHEN v.metric = 'charge' THEN v.value END) AS spend,
           MAX(CASE WHEN v.metric = 'adPv' THEN v.value END) AS impressions,
           MAX(CASE WHEN v.metric = 'click' THEN v.value END) AS clicks,
           MAX(CASE WHEN v.metric = 'alipayInshopAmt' THEN v.value END) AS attributed_amount
    FROM warehouse_entities e LEFT JOIN warehouse_metric v USING(shop, dataset, report_date, scope, entity_id)
    WHERE e.dataset = 'alimama.live_campaigns' AND e.scope = (
      SELECT MAX(b.scope) FROM warehouse_batch b
      WHERE b.shop = e.shop AND b.dataset = e.dataset AND b.status = 'matched_count'
    )
    GROUP BY e.shop, e.report_date, e.observed_at, e.entity_id, e.title, e.attrs;
CREATE VIEW IF NOT EXISTS warehouse_coverage AS
    SELECT c.dataset, c.source, c.grain, c.boundary,
           MIN(CASE WHEN b.row_count > 0 THEN b.report_date END) AS first_date,
           MAX(CASE WHEN b.row_count > 0 THEN b.report_date END) AS last_date,
           COALESCE(SUM(b.row_count), 0) AS row_count,
           COUNT(CASE WHEN b.status = 'matched_count' THEN 1 END) AS counted_batches,
           COUNT(CASE WHEN b.status = 'returned' THEN 1 END) AS reported_batches,
           COUNT(CASE WHEN b.status = 'empty' THEN 1 END) AS empty_batches,
           COUNT(CASE WHEN b.status IN ('partial', 'missing', 'error') THEN 1 END) AS gap_batches
    FROM dataset_catalog c LEFT JOIN warehouse_batch b USING(dataset)
    WHERE c.dataset != 'sycm.live_item_rank' GROUP BY c.dataset
    UNION ALL
    SELECT c.dataset, c.source, c.grain, c.boundary, MIN(b.report_date), MAX(b.report_date),
           COALESCE(SUM(b.row_count), 0),
           COUNT(CASE WHEN b.row_count = b.declared_count THEN 1 END), 0, 0,
           COUNT(CASE WHEN b.row_count < b.declared_count THEN 1 END)
    FROM dataset_catalog c LEFT JOIN live_item_batch b ON c.dataset = 'sycm.live_item_rank'
    WHERE c.dataset = 'sycm.live_item_rank' GROUP BY c.dataset;
"""

EXTRA_DATASETS = (
    ("alimama.live_campaigns", "万相台 / 实时报表 / 计划维度", "账户 × 采集时点 × 计划", "账户当天计划明细（直通车、人群、全站）"),
    ("alimama.campaign_status", "万相台 / 推广计划列表", "账户 × 采集时点 × 场景 × 计划", "状态筛选 start/pause/end，仅 3 个玩法；状态不代表当前有实际消耗"),
    ("alimama.promo_units", "万相台 / 推广商品单元", "账户 × 采集时点 × 单元 × 商品", "关联计划与商品 ID"),
    ("sycm.live_item_overview", "生意参谋 / 单品实时总览", "店铺 × 采集时点 × 商品", "单条链接当日累计实时总览（直调 API，含较昨日同时段对比）"),
    ("sycm.live_item_flow", "生意参谋 / 单品实时流量来源", "店铺 × 采集时点 × 商品 × 流量来源", "无线端当日累计三级流量来源树（含手淘搜索-商品及其他、短视频等）"),
    ("sycm.live_item_trend", "生意参谋 / 单品官方分时趋势", "店铺 × 日期 × 商品 × 小时", "官方 24 小时真分时数据（含每小时去重 UV 与昨日同小时对比）"),
    ("sycm.live_item_sku", "生意参谋 / 单品 SKU 实时快照", "店铺 × 采集时点 × 商品 × SKU", "SKU 实时加购、支付与当前库存快照"),
    ("sycm.live_market_rank", "生意参谋 / 市场排行（实时）", "店铺 × 日期 × 时槽 × 商品", "市场普惠版实时类目交易总量榜（不限价格·全部店铺·Top 300）"),
    ("sycm.daily_market_rank", "生意参谋 / 市场排行（日榜）", "店铺 × 日期 × 商品", "市场普惠版离线类目交易总量日榜（不限价格·全部店铺·Top 300）"),
)

MIAO_SCHEMA = """
CREATE TABLE IF NOT EXISTS watched_items (
    shop TEXT NOT NULL,
    item_id TEXT NOT NULL,
    alias TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    pict_url TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    added_at TEXT NOT NULL,
    PRIMARY KEY (shop, item_id)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS sync_jobs (
    job_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    capabilities_json TEXT NOT NULL CHECK(json_valid(capabilities_json)),
    target_mode TEXT NOT NULL DEFAULT 'watched' CHECK(target_mode IN ('watched', 'custom', 'shop')),
    custom_items TEXT NOT NULL DEFAULT '',
    schedule_hourly INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS sync_runs (
    run_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    trigger TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL CHECK(status IN ('running', 'ok', 'partial', 'error')),
    summary TEXT NOT NULL DEFAULT '',
    log_text TEXT NOT NULL DEFAULT ''
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS miao_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL CHECK(json_valid(value_json)),
    updated_at TEXT NOT NULL
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS schema_migrations (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL CHECK(json_valid(value_json)),
    updated_at TEXT NOT NULL
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS notification_delivery (
    shop TEXT NOT NULL,
    business_date TEXT NOT NULL,
    scene TEXT NOT NULL,
    event_key TEXT NOT NULL,
    instance_id TEXT NOT NULL,
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json)),
    state TEXT NOT NULL CHECK(state IN ('pending', 'sending', 'sent', 'failed', 'uncertain')),
    attempts INTEGER NOT NULL DEFAULT 0,
    lease_until REAL,
    result_json TEXT CHECK(json_valid(result_json)),
    updated_at TEXT NOT NULL,
    PRIMARY KEY(shop, business_date, scene, event_key, instance_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS notification_delivery_pending
    ON notification_delivery(shop, scene, state, business_date, event_key);

CREATE TABLE IF NOT EXISTS ab_tests (
    test_id TEXT PRIMARY KEY,
    shop TEXT NOT NULL,
    item_id TEXT NOT NULL,
    name TEXT NOT NULL,
    change_type TEXT NOT NULL DEFAULT '主图',
    start_at TEXT NOT NULL,
    end_at TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'running' CHECK(status IN ('running', 'completed')),
    verdict TEXT NOT NULL DEFAULT 'pending' CHECK(verdict IN ('pending', 'positive', 'neutral', 'negative')),
    note TEXT NOT NULL DEFAULT '',
    conclusion TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
) WITHOUT ROWID;
"""

DEFAULT_JOBS = [
    (
        "watched_hourly",
        "关注商品-小时报（含投流）",
        "每整点自动抓取关注商品的单品总览、实时流量来源，以及万相台计划实时表现、开关状态与商品映射",
        ["sycm.item_overview", "sycm.item_flow", "sycm.market_rank_live", "alimama.live_campaigns", "alimama.campaign_status", "alimama.promo_units"],
        "watched",
        "",
        1,
        1,
    ),
    (
        "watched_deep_snapshot",
        "关注商品深度快照（含官方分时 + SKU库存）",
        "手动按需采集关注商品的官方 24 小时真分时趋势与 SKU 实时库存，并刷新万相台计划-商品映射。",
        ["sycm.item_trend", "sycm.item_sku_live", "alimama.promo_units"],
        "watched",
        "",
        0,
        1,
    ),
]


REVIEW_SCHEMA = """
CREATE TABLE review_shop_bindings (
    shop TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL UNIQUE,
    instance_id TEXT NOT NULL
) WITHOUT ROWID;
CREATE TABLE review_sync_state (
    shop TEXT PRIMARY KEY,
    enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0, 1)),
    enabled_at TEXT,
    config_generation INTEGER NOT NULL DEFAULT 0,
    baseline_at TEXT,
    anchors_json TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(anchors_json)),
    last_run_id TEXT,
    last_sync_at TEXT,
    coverage TEXT CHECK(coverage IN ('complete', 'partial', 'coverage_gap')),
    paused_reason TEXT CHECK(paused_reason IN ('login', 'risk')),
    paused_at TEXT,
    last_scheduled_slot TEXT
) WITHOUT ROWID;
CREATE TABLE watched_reviews (
    shop TEXT NOT NULL,
    feed_id TEXT NOT NULL,
    rate_type TEXT NOT NULL CHECK(rate_type IN ('main', 'append')),
    item_id TEXT NOT NULL,
    item_title TEXT,
    parent_feed_id TEXT,
    order_id TEXT,
    main_order_id TEXT,
    buyer_masked TEXT,
    emotion TEXT CHECK(emotion IN ('negative', 'positive', 'neutral', 'pending')),
    emotion_code TEXT,
    labels_json TEXT NOT NULL CHECK(json_valid(labels_json)),
    content TEXT,
    media_json TEXT NOT NULL CHECK(json_valid(media_json)),
    occurred_at TEXT,
    append_days INTEGER,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    negative_first_seen_at TEXT,
    handled_at TEXT,
    sort_at TEXT NOT NULL,
    seller_replied INTEGER CHECK(seller_replied IN (0, 1)),
    reply_content TEXT,
    reply_at TEXT,
    append_absent_at TEXT,
    append_new_at TEXT,
    alert_hold TEXT CHECK(alert_hold IN ('excluded', 'awaiting_order')),
    PRIMARY KEY (shop, feed_id, rate_type)
) WITHOUT ROWID;
CREATE INDEX watched_reviews_latest ON watched_reviews(shop, sort_at DESC, feed_id DESC, rate_type DESC);
CREATE INDEX watched_reviews_item_latest ON watched_reviews(shop, item_id, sort_at DESC, feed_id DESC, rate_type DESC);
CREATE INDEX watched_reviews_unhandled_negative ON watched_reviews(shop, item_id)
    WHERE emotion='negative' AND handled_at IS NULL;
CREATE TABLE review_alert_events (
    shop TEXT NOT NULL,
    feed_id TEXT NOT NULL,
    rate_type TEXT NOT NULL,
    detected_at TEXT NOT NULL,
    silent_reason TEXT,
    batch_key TEXT NOT NULL,
    PRIMARY KEY (shop, feed_id, rate_type),
    FOREIGN KEY (shop, feed_id, rate_type) REFERENCES watched_reviews(shop, feed_id, rate_type)
) WITHOUT ROWID;
CREATE INDEX review_alert_events_eligible ON review_alert_events(shop, batch_key, feed_id, rate_type)
    WHERE silent_reason IS NULL;
"""

REVIEW_BINDING_SCHEMA = """
ALTER TABLE review_shop_bindings RENAME TO review_shop_bindings_v2;
CREATE TABLE review_shop_bindings (
    shop TEXT PRIMARY KEY,
    tenant_id TEXT UNIQUE,
    instance_id TEXT NOT NULL,
    uid TEXT,
    CHECK ((tenant_id IS NULL) <> (uid IS NULL))
) WITHOUT ROWID;
INSERT INTO review_shop_bindings (shop, tenant_id, instance_id)
SELECT shop, tenant_id, instance_id FROM review_shop_bindings_v2;
DROP TABLE review_shop_bindings_v2;
"""

SCHEMA_MIGRATIONS_SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL CHECK(json_valid(value_json)),
    updated_at TEXT NOT NULL
) WITHOUT ROWID;
"""

REVIEW_SENTIMENT_SCHEMA = """
ALTER TABLE watched_reviews ADD COLUMN sentiment TEXT NOT NULL DEFAULT 'pending'
    CHECK(sentiment IN ('positive', 'non_positive', 'pending', 'empty', 'not_applicable'));
ALTER TABLE watched_reviews ADD COLUMN alert_reason TEXT
    CHECK(alert_reason IN ('media', 'non_positive', 'media_and_non_positive'));
ALTER TABLE watched_reviews ADD COLUMN review_version INTEGER NOT NULL DEFAULT 1 CHECK(review_version >= 1);
ALTER TABLE watched_reviews ADD COLUMN ai_queued_at TEXT;
ALTER TABLE watched_reviews ADD COLUMN ai_attempted_at TEXT;
ALTER TABLE watched_reviews ADD COLUMN ai_classified_at TEXT;
ALTER TABLE watched_reviews ADD COLUMN ai_model TEXT;
ALTER TABLE watched_reviews ADD COLUMN ai_prompt_version TEXT;
ALTER TABLE watched_reviews ADD COLUMN ai_error_code TEXT;
ALTER TABLE watched_reviews ADD COLUMN notify_eligible_at TEXT;
ALTER TABLE review_alert_events ADD COLUMN alert_reason TEXT
    CHECK(alert_reason IN ('media', 'non_positive', 'media_and_non_positive'));
UPDATE watched_reviews SET
    sentiment=CASE WHEN json_array_length(media_json)>0 THEN 'not_applicable'
                   WHEN TRIM(COALESCE(content, ''), ' ' || char(9, 10, 13, 12288))='' THEN 'empty'
                   ELSE 'pending' END,
    alert_reason=CASE WHEN json_array_length(media_json)>0 THEN 'media' END;
UPDATE review_alert_events SET silent_reason='legacy_official' WHERE silent_reason IS NULL;
DROP INDEX watched_reviews_unhandled_negative;
CREATE INDEX watched_reviews_pending_ai ON watched_reviews(shop, ai_queued_at, feed_id, rate_type)
    WHERE sentiment='pending' AND ai_attempted_at IS NULL AND handled_at IS NULL AND ai_queued_at IS NOT NULL;
CREATE INDEX watched_reviews_unhandled ON watched_reviews(shop, item_id)
    WHERE handled_at IS NULL;
"""

# v1.0.43：评价采集可回退淘宝官网（按本店启用的关注商品）。千牛全店锚点（anchors_json）
# 与官网锚点（taobao_anchors_json）分开保存，互不覆盖；官网采集有自己的基线时间，
# 不冒充千牛全店基线。last_source / fallback_reason 只记录固定码，不存原始错误文本。
REVIEW_SOURCE_SCHEMA = """
ALTER TABLE review_sync_state ADD COLUMN last_source TEXT CHECK(last_source IN ('qianniu', 'taobao'));
ALTER TABLE review_sync_state ADD COLUMN fallback_reason TEXT
    CHECK(fallback_reason IN ('binding_required', 'login', 'fetch_failed', 'bridge_unavailable',
                              'bridge_upgrade_required'));
ALTER TABLE review_sync_state ADD COLUMN taobao_baseline_at TEXT;
ALTER TABLE review_sync_state ADD COLUMN taobao_anchors_json TEXT NOT NULL DEFAULT '[]'
    CHECK(json_valid(taobao_anchors_json));
-- 官网单次扫描最多 MAX_ITEMS (30) 个商品：服务层按本游标轮转分批，避免超额商品永远采不到。
ALTER TABLE review_sync_state ADD COLUMN taobao_cursor INTEGER NOT NULL DEFAULT 0;
-- 最近一次失败来自哪条采集路径（千牛 / 淘宝官网）；成功清空。不能靠 last_source 推断本轮失败来源。
ALTER TABLE review_sync_state ADD COLUMN last_error_source TEXT
    CHECK(last_error_source IN ('qianniu', 'taobao'));
-- 无独立 ID 追评（官网 主评 ID + append 代用键）第一次归并时记下的独立追评 ID；
-- 之后只与同一独立 ID 归并，另一个不同 ID 按独立记录入库，不覆盖已归并的那条。
ALTER TABLE watched_reviews ADD COLUMN alias_feed_id TEXT;
"""

# v6 为平台占位句加标记，同时允许旧版带媒体的真实正文进入识别队列。
REVIEW_AI_TRIAGE_SCHEMA = """
ALTER TABLE watched_reviews ADD COLUMN is_default INTEGER NOT NULL DEFAULT 0 CHECK(is_default IN (0, 1));
CREATE INDEX IF NOT EXISTS watched_reviews_default ON watched_reviews(shop, is_default) WHERE is_default=1;
"""

SUPPLEMENTS_SCHEMA = """
CREATE TABLE IF NOT EXISTS supplement_orders (
    shop TEXT NOT NULL CHECK(length(trim(shop)) > 0),
    item_id TEXT NOT NULL CHECK(length(trim(item_id)) > 0),
    order_id TEXT NOT NULL CHECK(length(trim(order_id)) > 0),
    paid_at TEXT NOT NULL CHECK(
        paid_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]'
    ),
    amount NUMERIC NOT NULL CHECK(amount >= 0),
    units INTEGER NOT NULL CHECK(units > 0),
    buyers INTEGER NOT NULL CHECK(buyers IN (0, 1)),
    uv INTEGER NOT NULL CHECK(uv IN (0, 1)),
    channel TEXT NOT NULL DEFAULT 'none' CHECK(channel IN ('none', 'ztc', 'search')),
    group_id TEXT CHECK(group_id IS NULL OR length(trim(group_id)) > 0),
    PRIMARY KEY(shop, item_id, order_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS supplement_orders_shop_paid_at
    ON supplement_orders(shop, paid_at);

"""

SUPPLEMENT_CHANNEL_MIGRATION = """
ALTER TABLE supplement_orders ADD COLUMN channel TEXT NOT NULL DEFAULT 'none'
    CHECK(channel IN ('none', 'ztc', 'search'));
CREATE INDEX IF NOT EXISTS supplement_orders_shop_paid_at
    ON supplement_orders(shop, paid_at);
"""

SUPPLEMENT_GROUP_MIGRATION = """
ALTER TABLE supplement_orders ADD COLUMN group_id TEXT
    CHECK(group_id IS NULL OR length(trim(group_id)) > 0);
CREATE INDEX IF NOT EXISTS supplement_orders_group_id
    ON supplement_orders(group_id) WHERE group_id IS NOT NULL;
"""

# 评价管理按店铺独立的订单号排除名单。订单号是字符串（保留前导零），由服务层按
# 1..32 位 ASCII 数字校验；这里再做一层 CHECK 兜底。主键 (shop, order_id) 同时
# 覆盖「本店名单是否为空」和「本店是否包含某订单号」两种索引查找。
# 表只新增、不改旧数据；由 ensure_miao_schema 幂等补建，
# 已有 v8 库无需升版本也能在启动时自动获得此表。
REVIEW_EXCLUSIONS_SCHEMA = """
CREATE TABLE IF NOT EXISTS review_order_exclusions (
    shop TEXT NOT NULL,
    order_id TEXT NOT NULL CHECK(length(order_id) BETWEEN 1 AND 32 AND order_id NOT GLOB '*[^0-9]*'),
    created_at TEXT NOT NULL,
    PRIMARY KEY (shop, order_id)
) WITHOUT ROWID;
"""

# 评价管理按店铺 + 关注商品保存运营手工补充的优缺点，供 AI 理解商品语境。
# 只新增、不改旧数据；由 ensure_miao_schema 幂等补建，
# 已有 v8 库无需升版本也能在启动时自动获得此表。没有记录视为优缺点均为空。
REVIEW_PRODUCT_CONTEXT_SCHEMA = """
CREATE TABLE IF NOT EXISTS review_product_context (
    shop TEXT,
    item_id TEXT,
    strengths TEXT NOT NULL,
    weaknesses TEXT NOT NULL,
    PRIMARY KEY (shop, item_id)
);
"""

REVIEW_ASSET_SCHEMA = """
CREATE TABLE IF NOT EXISTS review_products (
    product_id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    short_name TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS review_products_name ON review_products(name);

CREATE TABLE IF NOT EXISTS review_styles (
    style_id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(product_id, name)
);
CREATE INDEX IF NOT EXISTS review_styles_product ON review_styles(product_id);

CREATE TABLE IF NOT EXISTS review_display_forms (
    form_id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS review_assets (
    asset_id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER,
    style_id INTEGER,
    form_id INTEGER,
    copy_text TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    used_manual INTEGER NOT NULL DEFAULT 0 CHECK(used_manual IN (0, 1)),
    original_name TEXT NOT NULL DEFAULT '',
    original_file TEXT NOT NULL,
    thumb_file TEXT NOT NULL DEFAULT '',
    mime_type TEXT NOT NULL DEFAULT '',
    file_size INTEGER NOT NULL DEFAULT 0,
    imported_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS review_assets_product ON review_assets(product_id);
CREATE INDEX IF NOT EXISTS review_assets_form ON review_assets(form_id);

CREATE TABLE IF NOT EXISTS review_links (
    link_id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    platform TEXT NOT NULL DEFAULT '',
    product_id INTEGER,
    url TEXT NOT NULL DEFAULT '',
    copy_text TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS review_asset_links (
    asset_id INTEGER NOT NULL,
    link_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(asset_id, link_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS review_asset_links_link ON review_asset_links(link_id);
"""

SCHEMA_VERSION = 8


def _seed_review_display_forms(conn: sqlite3.Connection) -> None:
    now = datetime.now(CN).isoformat(timespec="seconds")
    conn.executemany(
        "INSERT OR IGNORE INTO review_display_forms(name, sort_order, created_at) VALUES(?, ?, ?)",
        [("平铺", 0, now), ("模特", 1, now), ("场景", 2, now), ("其他", 3, now)],
    )


# 竞品监控（只读公开商品页）：按规范商品 ID 保存监控项、有限历史快照和全局采集配置。
# 只新增、不改旧数据；沿用主线 SCHEMA_VERSION=8，由 ensure_miao_schema 幂等补建，
# 旧 v7 / v6 库无需升版本也能在启动时自动获得这些表。
COMPETITOR_SCHEMA = """
CREATE TABLE IF NOT EXISTS competitor_monitors (
    item_id TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    featured_sku_id TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0, 1)),
    interval_minutes INTEGER NOT NULL DEFAULT 60 CHECK(interval_minutes BETWEEN 15 AND 1440),
    config_generation INTEGER NOT NULL DEFAULT 0 CHECK(config_generation >= 0),
    enabled_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    shop_name TEXT NOT NULL DEFAULT '',
    shop_icon TEXT NOT NULL DEFAULT '',
    cate_id TEXT NOT NULL DEFAULT '',
    cate_name TEXT NOT NULL DEFAULT '',
    latest_rank_json TEXT CHECK(json_valid(latest_rank_json)),
    last_checked_at TEXT,
    last_success_at TEXT,
    next_run_at TEXT,
    last_error TEXT
);
CREATE INDEX IF NOT EXISTS competitor_monitors_schedule
    ON competitor_monitors(enabled, next_run_at);
CREATE TABLE IF NOT EXISTS competitor_snapshots (
    snapshot_id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id TEXT NOT NULL,
    captured_at TEXT NOT NULL,
    config_generation INTEGER NOT NULL,
    buyer_fingerprint TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    main_images_1x1_json TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(main_images_1x1_json)),
    main_images_3x4_json TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(main_images_3x4_json)),
    main_video_url TEXT,
    skus_json TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(skus_json)),
    missing_json TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(missing_json)),
    changes_json TEXT CHECK(json_valid(changes_json)),
    detail_images_json TEXT CHECK(json_valid(detail_images_json)),
    market_rank_json TEXT CHECK(json_valid(market_rank_json))
);
CREATE INDEX IF NOT EXISTS competitor_snapshots_item_latest
    ON competitor_snapshots(item_id, snapshot_id DESC);
CREATE TABLE IF NOT EXISTS competitor_config (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    buyer_instance TEXT NOT NULL DEFAULT '',
    buyer_fingerprint TEXT NOT NULL DEFAULT '',
    buyer_label TEXT NOT NULL DEFAULT '',
    config_generation INTEGER NOT NULL DEFAULT 0 CHECK(config_generation >= 0),
    updated_at TEXT NOT NULL DEFAULT '',
    verified_at TEXT,
    last_error TEXT,
    paused_reason TEXT,
    paused_at TEXT
);
CREATE TABLE IF NOT EXISTS competitor_states (
    item_id TEXT NOT NULL,
    buyer_fingerprint TEXT NOT NULL DEFAULT '',
    last_checked_at TEXT,
    last_success_at TEXT,
    next_run_at TEXT,
    last_error TEXT,
    risk_stage TEXT,
    PRIMARY KEY (item_id, buyer_fingerprint)
);
"""



def _mark_default_reviews(conn: sqlite3.Connection) -> None:
    from .review_text import is_default_review_text

    conn.create_function("miao_is_default_review", 1, is_default_review_text)
    try:
        conn.execute("""
            UPDATE watched_reviews SET is_default=1
            WHERE is_default=0 AND miao_is_default_review(content)
        """)
    finally:
        conn.create_function("miao_is_default_review", 1, None)


def _migrate_review_ai_triage(conn: sqlite3.Connection) -> None:
    """schema v5 → v6 的数据迁移（在同一个事务里调用）。

    * ``is_default`` 用 Python 侧 ``review_text.is_default_review_text`` 精确判定（与运行时同一函数）；
    * 历史 ``not_applicable``（旧规则：带图一律不送 AI）且有有效文字的未处理行 → ``pending`` 待识别，
      ``ai_queued_at`` 记成最早可用的时间（保留原队列时间，没有就用资格时间 / 发生时间 / 首次看到时间），
      ``ai_attempted_at`` / ``ai_error_code`` 清空（旧规则下它们从未被送过 AI）。
    * 已有真实判定、处理状态、通知去重全部保留；不在这里调用任何模型。
    """
    _mark_default_reviews(conn)
    conn.execute("""
        UPDATE watched_reviews SET
            sentiment='pending',
            ai_queued_at=COALESCE(ai_queued_at, notify_eligible_at, occurred_at, first_seen_at),
            ai_attempted_at=NULL, ai_error_code=NULL
        WHERE sentiment='not_applicable' AND is_default=0
          AND TRIM(COALESCE(content, ''), ' ' || char(9, 10, 11, 12, 13, 160, 12288))<>''
          AND handled_at IS NULL
    """)


def _run_schema(conn: sqlite3.Connection, schema: str) -> None:
    statement = ""
    for line in schema.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            conn.execute(statement)
            statement = ""
    if statement.strip():
        raise ValueError("Incomplete SQLite schema statement")


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _ensure_review_columns(conn: sqlite3.Connection) -> None:
    """Repair older installations inside the caller's write transaction."""
    state = _columns(conn, "review_sync_state")
    if "interval_minutes" not in state:
        conn.execute("""
            ALTER TABLE review_sync_state ADD COLUMN interval_minutes INTEGER NOT NULL DEFAULT 60
                CHECK(interval_minutes BETWEEN 5 AND 1440)
        """)
    if "taobao_cursor" not in state:
        conn.execute("ALTER TABLE review_sync_state ADD COLUMN taobao_cursor INTEGER NOT NULL DEFAULT 0")
    if "last_error_source" not in state:
        conn.execute("""
            ALTER TABLE review_sync_state ADD COLUMN last_error_source TEXT
                CHECK(last_error_source IN ('qianniu', 'taobao'))
        """)
    reviews = _columns(conn, "watched_reviews")
    if "alias_feed_id" not in reviews:
        conn.execute("ALTER TABLE watched_reviews ADD COLUMN alias_feed_id TEXT")
    if "is_default" not in reviews:
        _run_schema(conn, REVIEW_AI_TRIAGE_SCHEMA)
    if "alert_hold" not in reviews:
        conn.execute("""
            ALTER TABLE watched_reviews ADD COLUMN alert_hold TEXT
                CHECK(alert_hold IN ('excluded', 'awaiting_order'))
        """)
        if not _table_exists(conn, "review_order_exclusions"):
            _ensure_review_exclusions(conn)
        _backfill_alert_hold(conn)


def _backfill_alert_hold(conn: sqlite3.Connection) -> None:
    """Mark rows already excluded / awaiting when upgrading an older database."""
    from .review_exclusions import sync_alert_hold

    sync_alert_hold(conn)


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone() is not None


def _ensure_review_exclusions(conn: sqlite3.Connection) -> None:
    """Create the per-shop review order exclusion table if it is missing (idempotent)."""
    _run_schema(conn, REVIEW_EXCLUSIONS_SCHEMA)


def _ensure_review_product_context(conn: sqlite3.Connection) -> None:
    """Create the per-shop watched-item product context table if missing (idempotent)."""
    _run_schema(conn, REVIEW_PRODUCT_CONTEXT_SCHEMA)


def _migrate_supplement_channel(conn: sqlite3.Connection) -> None:
    """Add the channel column to an existing supplement table without touching rows."""
    if "channel" not in _columns(conn, "supplement_orders"):
        _run_schema(conn, SUPPLEMENT_CHANNEL_MIGRATION)


def _migrate_supplement_group(conn: sqlite3.Connection) -> None:
    """Add the nullable group_id column to an existing supplement table."""
    if "group_id" not in _columns(conn, "supplement_orders"):
        _run_schema(conn, SUPPLEMENT_GROUP_MIGRATION)
        return
    conn.execute(
        "CREATE INDEX IF NOT EXISTS supplement_orders_group_id"
        " ON supplement_orders(group_id) WHERE group_id IS NOT NULL"
    )


def _ensure_competitor_schema(conn: sqlite3.Connection) -> None:
    """Create or repair competitor monitoring tables (idempotent, keeps v8)."""
    _run_schema(conn, COMPETITOR_SCHEMA)
    if "risk_stage" not in _columns(conn, "competitor_states"):
        conn.execute("ALTER TABLE competitor_states ADD COLUMN risk_stage TEXT")
    monitor_cols = _columns(conn, "competitor_monitors")
    if "featured_sku_id" not in monitor_cols:
        conn.execute("ALTER TABLE competitor_monitors ADD COLUMN featured_sku_id TEXT NOT NULL DEFAULT ''")
        monitor_cols.add("featured_sku_id")
    if "cate_id" not in monitor_cols:
        conn.execute("ALTER TABLE competitor_monitors ADD COLUMN cate_id TEXT NOT NULL DEFAULT ''")
        monitor_cols.add("cate_id")
    if "shop_name" not in monitor_cols:
        conn.execute("ALTER TABLE competitor_monitors ADD COLUMN shop_name TEXT NOT NULL DEFAULT ''")
        monitor_cols.add("shop_name")
    if "shop_icon" not in monitor_cols:
        conn.execute("ALTER TABLE competitor_monitors ADD COLUMN shop_icon TEXT NOT NULL DEFAULT ''")
        monitor_cols.add("shop_icon")
    if "cate_name" not in monitor_cols:
        conn.execute("ALTER TABLE competitor_monitors ADD COLUMN cate_name TEXT NOT NULL DEFAULT ''")
        monitor_cols.add("cate_name")
    if "latest_rank_json" not in monitor_cols:
        conn.execute(
            "ALTER TABLE competitor_monitors ADD COLUMN latest_rank_json TEXT CHECK(json_valid(latest_rank_json))"
        )
        monitor_cols.add("latest_rank_json")
    config_cols = _columns(conn, "competitor_config")
    if "buyer_fingerprint" not in config_cols:
        conn.execute(
            "ALTER TABLE competitor_config ADD COLUMN buyer_fingerprint TEXT NOT NULL DEFAULT ''"
        )
    if "paused_reason" not in config_cols:
        conn.execute("ALTER TABLE competitor_config ADD COLUMN paused_reason TEXT")
    if "paused_at" not in config_cols:
        conn.execute("ALTER TABLE competitor_config ADD COLUMN paused_at TEXT")
    if "buyer_label" not in config_cols:
        conn.execute(
            "ALTER TABLE competitor_config ADD COLUMN buyer_label TEXT NOT NULL DEFAULT ''"
        )
    if "verified_at" not in config_cols:
        conn.execute("ALTER TABLE competitor_config ADD COLUMN verified_at TEXT")
    if "last_error" not in config_cols:
        conn.execute("ALTER TABLE competitor_config ADD COLUMN last_error TEXT")
    # Old verified bindings (fingerprint already present) keep their verified
    # state with the last save timestamp as verified_at; old paused rows keep
    # their reason as last_error.  Pending bindings without a fingerprint stay
    # pending and get no verified_at.
    conn.execute(
        "UPDATE competitor_config SET verified_at=updated_at "
        "WHERE buyer_fingerprint<>'' AND verified_at IS NULL AND updated_at<>''"
    )
    conn.execute(
        "UPDATE competitor_config SET last_error=paused_reason "
        "WHERE paused_reason IS NOT NULL AND last_error IS NULL"
    )
    snapshot_cols = _columns(conn, "competitor_snapshots")
    if "buyer_fingerprint" not in snapshot_cols:
        conn.execute(
            "ALTER TABLE competitor_snapshots ADD COLUMN buyer_fingerprint TEXT NOT NULL DEFAULT ''"
        )
        snapshot_cols.add("buyer_fingerprint")
    if "detail_images_json" not in snapshot_cols:
        conn.execute("ALTER TABLE competitor_snapshots ADD COLUMN detail_images_json TEXT CHECK(json_valid(detail_images_json))")
        snapshot_cols.add("detail_images_json")
    if "market_rank_json" not in snapshot_cols:
        conn.execute(
            "ALTER TABLE competitor_snapshots ADD COLUMN market_rank_json TEXT CHECK(json_valid(market_rank_json))"
        )
        snapshot_cols.add("market_rank_json")
    if "changes_json" not in snapshot_cols:
        from .competitor_changes import compare_snapshots, snapshot_values

        conn.execute("ALTER TABLE competitor_snapshots ADD COLUMN changes_json TEXT CHECK(json_valid(changes_json))")
        cursor = conn.cursor()
        cursor.row_factory = sqlite3.Row
        cursor.execute("SELECT * FROM competitor_snapshots ORDER BY item_id, buyer_fingerprint, snapshot_id")
        previous_key = None
        previous = None
        updates = []
        for row in cursor:
            key = (row["item_id"], row["buyer_fingerprint"])
            current = snapshot_values(row)
            changes = compare_snapshots(previous if key == previous_key else None, current)
            updates.append((json.dumps(changes, ensure_ascii=False), row["snapshot_id"]))
            previous_key, previous = key, current
        conn.executemany("UPDATE competitor_snapshots SET changes_json=? WHERE snapshot_id=?", updates)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS competitor_snapshots_item_identity "
        "ON competitor_snapshots(item_id, buyer_fingerprint, snapshot_id DESC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS competitor_states_schedule "
        "ON competitor_states(buyer_fingerprint, next_run_at)"
    )
    # Older snapshots/states have no identity fingerprint.  Keep them under
    # the empty fingerprint so a newly bound buyer identity never mixes with
    # pre-upgrade data, while the rows themselves remain intact.
    conn.execute(
        """
        INSERT OR IGNORE INTO competitor_states(
            item_id, buyer_fingerprint, last_checked_at, last_success_at,
            next_run_at, last_error
        )
        SELECT item_id, '', last_checked_at, last_success_at, next_run_at, last_error
        FROM competitor_monitors
        WHERE last_checked_at IS NOT NULL OR last_success_at IS NOT NULL
           OR next_run_at IS NOT NULL OR last_error IS NOT NULL
        """
    )


WATCHED_HOURLY_REQUIRED_CAPS = (
    "alimama.campaign_status",
    "alimama.promo_units",
    "sycm.market_rank_live",
)

# Exact legacy capability sets of the built-in watched_hourly job.  Custom jobs
# (for example a user-configured job with an added capability) must never be
# rewritten by schema repairs.
WATCHED_HOURLY_LEGACY_DEFAULT_CAP_SETS = (
    frozenset({"sycm.item_overview", "sycm.item_flow", "alimama.live_campaigns"}),
    frozenset({
        "sycm.item_overview", "sycm.item_flow", "alimama.live_campaigns",
        "alimama.campaign_status", "alimama.promo_units",
    }),
)
WATCHED_HOURLY_MIGRATION_KEY = "schema_upgrade:watched_hourly_market_rank"

MARKET_RANK_DATASETS = ("sycm.live_market_rank", "sycm.daily_market_rank")


def _is_default_watched_hourly_caps(caps: Any) -> bool:
    return isinstance(caps, list) and set(caps) in WATCHED_HOURLY_LEGACY_DEFAULT_CAP_SETS


def _watched_hourly_migration_done(conn: sqlite3.Connection) -> bool:
    try:
        row = conn.execute(
            "SELECT value_json FROM schema_migrations WHERE key = ?",
            (WATCHED_HOURLY_MIGRATION_KEY,),
        ).fetchone()
    except sqlite3.OperationalError:
        return False
    if not row or row[0] is None:
        return False
    try:
        return json.loads(row[0]) == "1"
    except (TypeError, ValueError):
        return str(row[0]).strip() == '"1"'


def _mark_watched_hourly_migration(conn: sqlite3.Connection, now: str) -> None:
    conn.execute(
        "INSERT INTO schema_migrations(key, value_json, updated_at) VALUES(?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, "
        "updated_at=excluded.updated_at",
        (WATCHED_HOURLY_MIGRATION_KEY, json.dumps("1"), now),
    )


def _upgrade_watched_hourly_job(conn: sqlite3.Connection, now: str) -> None:
    """One-time upgrade of the built-in watched_hourly job's capabilities."""
    if _watched_hourly_migration_done(conn):
        return
    wh_row = conn.execute(
        "SELECT capabilities_json FROM sync_jobs WHERE job_id = 'watched_hourly'"
    ).fetchone()
    if wh_row:
        try:
            cur_caps = json.loads(wh_row[0])
        except (TypeError, ValueError):
            cur_caps = []
        if _is_default_watched_hourly_caps(cur_caps):
            changed = False
            for req_cap in WATCHED_HOURLY_REQUIRED_CAPS:
                if req_cap not in cur_caps:
                    cur_caps.append(req_cap)
                    changed = True
            if changed:
                conn.execute(
                    "UPDATE sync_jobs SET capabilities_json = ?, updated_at = ? "
                    "WHERE job_id = 'watched_hourly'",
                    (json.dumps(cur_caps, ensure_ascii=False), now),
                )
    _mark_watched_hourly_migration(conn, now)


def _ensure_device_state(conn: sqlite3.Connection) -> None:
    """Assign legacy browser evidence to one OS, never clone it to other devices."""
    from . import auth

    if "platform" in _columns(conn, "review_shop_bindings"):
        return

    def origin(key, default):
        row = conn.execute("SELECT value_json FROM miao_settings WHERE key=?", (key,)).fetchone()
        try:
            data = json.loads(row[0]) if row else {}
        except (ValueError, TypeError):
            return default
        tag = data.get("platform") if isinstance(data, dict) else None
        return tag if tag in auth.SUPPORTED_PLATFORMS else default

    owner = origin("auth_last_check", auth.current_platform())
    assert owner in auth.SUPPORTED_PLATFORMS
    conn.execute("ALTER TABLE review_shop_bindings RENAME TO review_shop_bindings_legacy")
    conn.execute(f"""
        CREATE TABLE review_shop_bindings (
            platform TEXT NOT NULL DEFAULT '{owner}' CHECK(platform IN ('macos', 'windows', 'linux')),
            shop TEXT NOT NULL,
            tenant_id TEXT,
            instance_id TEXT NOT NULL,
            uid TEXT,
            PRIMARY KEY (platform, shop),
            UNIQUE (platform, tenant_id),
            CHECK ((tenant_id IS NULL) <> (uid IS NULL))
        ) WITHOUT ROWID
    """)
    conn.execute("""INSERT INTO review_shop_bindings(platform, shop, tenant_id, instance_id, uid)
                    SELECT ?, shop, tenant_id, instance_id, uid FROM review_shop_bindings_legacy""", (owner,))
    conn.execute("DROP TABLE review_shop_bindings_legacy")
    for key in auth.DEVICE_SETTINGS:
        target = origin(key, owner) if key.startswith("auth_collection_") else owner
        conn.execute("UPDATE miao_settings SET key=? WHERE key=?", (auth.device_key(key, target), key))
    conn.execute("ALTER TABLE review_sync_state ADD COLUMN device_pauses TEXT")
    for shop, reason, at in conn.execute(
            "SELECT shop, paused_reason, paused_at FROM review_sync_state WHERE paused_reason IS NOT NULL").fetchall():
        conn.execute("UPDATE review_sync_state SET device_pauses=? WHERE shop=?",
                     (json.dumps({owner: [reason, at]}), shop))


def ensure_miao_schema(conn: sqlite3.Connection) -> None:
    """Initialize or upgrade the warehouse in a single durable transaction."""
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version == SCHEMA_VERSION:
        # 同版本补列（幂等、只加不删，不碰 version）：v5 补过 taobao_cursor / last_error_source / alias_feed_id，
        # v6 补 is_default（v6 迁移前的库不会有它；真的缺时补列并回填默认模板标记）。
        # 评价订单号排除名单表同样在旧 v7 库上按需补建。
        missing = {"taobao_cursor", "last_error_source", "interval_minutes"} - _columns(conn, "review_sync_state")
        review_missing = {"alias_feed_id", "is_default", "alert_hold"} - _columns(conn, "watched_reviews")
        exclusions_missing = not _table_exists(conn, "review_order_exclusions")
        device_missing = "platform" not in _columns(conn, "review_shop_bindings")
        product_context_missing = not _table_exists(conn, "review_product_context")
        asset_missing = not _columns(conn, "review_assets")
        migrations_table_missing = not _table_exists(conn, "schema_migrations")
        market_catalog_missing = any(
            conn.execute("SELECT 1 FROM dataset_catalog WHERE dataset = ?", (dataset,)).fetchone() is None
            for dataset in MARKET_RANK_DATASETS
        )
        wh_row = conn.execute(
            "SELECT capabilities_json FROM sync_jobs WHERE job_id = 'watched_hourly'"
        ).fetchone()
        watched_hourly_migration_missing = not _watched_hourly_migration_done(conn)
        watched_hourly_missing = False
        if wh_row and watched_hourly_migration_missing:
            try:
                wh_caps = json.loads(wh_row[0])
            except (TypeError, ValueError):
                wh_caps = []
            if _is_default_watched_hourly_caps(wh_caps):
                watched_hourly_missing = any(
                    cap not in wh_caps for cap in WATCHED_HOURLY_REQUIRED_CAPS
                )
        competitor_missing = not (
            _table_exists(conn, "competitor_monitors")
            and _table_exists(conn, "competitor_snapshots")
            and _table_exists(conn, "competitor_config")
        )
        monitor_cols = _columns(conn, "competitor_monitors")
        snapshot_cols = _columns(conn, "competitor_snapshots")
        competitor_incomplete = (
            competitor_missing
            or "featured_sku_id" not in monitor_cols
            or "shop_name" not in monitor_cols
            or "shop_icon" not in monitor_cols
            or "cate_id" not in monitor_cols
            or "cate_name" not in monitor_cols
            or "latest_rank_json" not in monitor_cols
            or "risk_stage" not in _columns(conn, "competitor_states")
            or "buyer_fingerprint" not in _columns(conn, "competitor_config")
            or "paused_reason" not in _columns(conn, "competitor_config")
            or "paused_at" not in _columns(conn, "competitor_config")
            or "buyer_label" not in _columns(conn, "competitor_config")
            or "verified_at" not in _columns(conn, "competitor_config")
            or "last_error" not in _columns(conn, "competitor_config")
            or "buyer_fingerprint" not in _columns(conn, "competitor_snapshots")
            or "changes_json" not in _columns(conn, "competitor_snapshots")
            or "detail_images_json" not in _columns(conn, "competitor_snapshots")
            or "market_rank_json" not in snapshot_cols
        )
        if (missing or device_missing or review_missing or exclusions_missing or product_context_missing
                or competitor_incomplete or asset_missing or market_catalog_missing
                or migrations_table_missing
                or watched_hourly_missing or watched_hourly_migration_missing
                or not {"group_id","channel"} <= _columns(conn, "supplement_orders")):
            now = datetime.now(CN).isoformat(timespec="seconds")
            with immediate_transaction(conn):
                _run_schema(conn, SUPPLEMENTS_SCHEMA)
                if migrations_table_missing:
                    _run_schema(conn, SCHEMA_MIGRATIONS_SCHEMA)
                _migrate_supplement_channel(conn)
                _migrate_supplement_group(conn)
                _ensure_review_columns(conn)
                _ensure_device_state(conn)
                if exclusions_missing:
                    _ensure_review_exclusions(conn)
                if product_context_missing:
                    _ensure_review_product_context(conn)
                if "is_default" in review_missing:
                    _mark_default_reviews(conn)
                if asset_missing:
                    _run_schema(conn, REVIEW_ASSET_SCHEMA)
                    _seed_review_display_forms(conn)
                if competitor_incomplete:
                    _ensure_competitor_schema(conn)
                if market_catalog_missing:
                    conn.executemany(
                        "INSERT OR IGNORE INTO dataset_catalog VALUES(?,?,?,?)", EXTRA_DATASETS
                    )
                if watched_hourly_missing or watched_hourly_migration_missing:
                    _upgrade_watched_hourly_job(conn, now)
        return
    with immediate_transaction(conn):
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version == SCHEMA_VERSION:
            return
        if version > SCHEMA_VERSION:
            raise RuntimeError(f"数据库版本 {version} 高于当前支持的版本 {SCHEMA_VERSION}")
        if version == 0:
            _migrate_initial(conn)
            conn.execute("PRAGMA user_version=1")
            version = 1
        if version == 1:
            _run_schema(conn, REVIEW_SCHEMA)
            conn.execute("PRAGMA user_version=2")
            version = 2
        if version == 2:
            _run_schema(conn, REVIEW_BINDING_SCHEMA)
            conn.execute("PRAGMA user_version=3")
            version = 3
        if version == 3:
            _run_schema(conn, REVIEW_SENTIMENT_SCHEMA)
            conn.execute("PRAGMA user_version=4")
            version = 4
        if version == 4:
            _run_schema(conn, REVIEW_SOURCE_SCHEMA)
            conn.execute("PRAGMA user_version=5")
            version = 5
        if version in (5, 6):
            _ensure_review_columns(conn)
        if version == 5:
            _migrate_review_ai_triage(conn)
            conn.execute("PRAGMA user_version=6")
        # 从旧版逐级升级时，v5 迁移已经使用最新模板标记过正文。
        if version == 6:
            _mark_default_reviews(conn)
        _run_schema(conn, SUPPLEMENTS_SCHEMA)
        _migrate_supplement_channel(conn)
        _migrate_supplement_group(conn)
        if version < 7:
            conn.execute("PRAGMA user_version=7")
            version = 7
        if version == 7:
            _ensure_review_columns(conn)
            _run_schema(conn, REVIEW_ASSET_SCHEMA)
            _seed_review_display_forms(conn)
            conn.execute("PRAGMA user_version=8")
        _ensure_review_exclusions(conn)
        _ensure_review_product_context(conn)
        _ensure_competitor_schema(conn)
        _ensure_device_state(conn)
        now = datetime.now(CN).isoformat(timespec="seconds")
        conn.executemany("INSERT OR IGNORE INTO dataset_catalog VALUES(?,?,?,?)", EXTRA_DATASETS)
        _run_schema(conn, SCHEMA_MIGRATIONS_SCHEMA)
        _upgrade_watched_hourly_job(conn, now)


def _migrate_initial(conn: sqlite3.Connection) -> None:
    _run_schema(conn, BASE_WAREHOUSE_SCHEMA)
    _run_schema(conn, MIAO_SCHEMA)
    cols = _columns(conn, "watched_items")
    if "pict_url" not in cols:
        conn.execute("ALTER TABLE watched_items ADD COLUMN pict_url TEXT NOT NULL DEFAULT ''")
    if "sort_order" not in cols:
        conn.execute("ALTER TABLE watched_items ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0")
        conn.execute("""
            WITH ranked AS (
                SELECT shop, item_id,
                       ROW_NUMBER() OVER (PARTITION BY shop ORDER BY added_at, item_id) - 1 AS position
                FROM watched_items
            )
            UPDATE watched_items SET sort_order = (
                SELECT position FROM ranked
                WHERE ranked.shop = watched_items.shop AND ranked.item_id = watched_items.item_id
            )
        """)
    cols = _columns(conn, "warehouse_batch")
    if "expected_count" not in cols:
        conn.execute("ALTER TABLE warehouse_batch ADD COLUMN expected_count INTEGER")
    if "failed_items_json" not in cols:
        conn.execute("ALTER TABLE warehouse_batch ADD COLUMN failed_items_json TEXT CHECK(json_valid(failed_items_json))")
    now = datetime.now(CN).isoformat(timespec="seconds")
    conn.executemany("INSERT OR IGNORE INTO dataset_catalog VALUES(?,?,?,?)", EXTRA_DATASETS)
    for job_id, name, desc, caps, tmode, citems, sched, enabled in DEFAULT_JOBS:
        conn.execute(
            """
            INSERT OR IGNORE INTO sync_jobs
            (job_id, name, description, capabilities_json, target_mode, custom_items, schedule_hourly, enabled, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (job_id, name, desc, json.dumps(caps, ensure_ascii=False), tmode, citems, sched, enabled, now),
        )
    # Upgrade existing watched_hourly job to also refresh market rank / campaign status & promo unit mapping every hour
    _upgrade_watched_hourly_job(conn, now)
