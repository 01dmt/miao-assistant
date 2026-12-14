import json
import sqlite3

from miao import notify, query
from miao.schema import ensure_miao_schema

SHOP, ITEM, OTHER = "QA", "100000000001", "100000000002"
DAY, LIVE = "2026-11-26", "2026-11-27"
NORMAL = [(100, 400), (100, 100)]


def batch(conn, dataset, day, scope, rows, *, status="matched_count", source_count=None):
    key = (SHOP, dataset, day, scope)
    reported_count = len(rows) if source_count is None else source_count
    conn.execute(
        """INSERT INTO warehouse_batch
           (shop, dataset, report_date, observed_at, scope, row_count, source_count, status, note)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (SHOP, dataset, day, f"{day}T12:00:00+08:00", scope, len(rows), reported_count, status, "QA"),
    )
    for entity, attrs, metrics in rows:
        conn.execute(
            """INSERT INTO warehouse_row (shop, dataset, report_date, scope, entity_id, title, attrs)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (*key, entity, entity, json.dumps(attrs)),
        )
        conn.executemany(
            "INSERT INTO warehouse_metric (shop,dataset,report_date,scope,entity_id,metric,value) VALUES (?,?,?,?,?,?,?)",
            [(*key, entity, metric, value) for metric, value in metrics.items() if value is not None],
        )


def campaigns(pairs, order_id=None):
    return [
        (f"plan{i}", {"bizCode": ("onebpSearch", "onebpDisplay")[i], "fixture_order_id": order_id},
         {"charge": spend, "alipayInshopAmt": attributed, "alipayDirNum": 0})
        for i, (spend, attributed) in enumerate(pairs) if spend is not None or attributed is not None
    ]


def items(gmv, ids=(ITEM,)):
    return [(iid, {}, {"payAmt": gmv, "itmUv": 100, "payByrCnt": 10}) for iid in ids]


def watch(conn, ids):
    conn.execute("DELETE FROM watched_items")
    for i, iid in enumerate(ids, 1):
        conn.execute("INSERT INTO watched_items (shop,item_id,alias,added_at) VALUES (?,?,?,?)",
                     (SHOP, iid, f"样本{i}", f"{DAY}T00:00:0{i}+08:00"))


def scenario(out, name, final=NORMAL, *, gmv=1000, previous=(), hours=("09", "10"),
             order_id=None, second_item=False, repeat_mapping=False, live_day=LIVE):
    db = out / (name + ".sqlite")
    ids = (ITEM, OTHER) if second_item else (ITEM,)
    with sqlite3.connect(db) as conn:
        ensure_miao_schema(conn)
        watch(conn, ids)
        batch(conn, "alimama.promo_units", DAY, "map", [
            (f"{i}-{iid}-{copy}", {"campaign_id": f"plan{i}", "item_id": iid}, {})
            for i in range(2) for iid in ids for copy in range(2 if repeat_mapping else 1)
        ])
        batch(conn, "sycm.daily_items", DAY, "rank", items(gmv, ids) if gmv is not None else [])
        batch(conn, "alimama.campaigns", DAY, "15d", campaigns(final, order_id))
        for hour, pairs, pay in [(hours[0], previous, 300 if previous and gmv is not None else None),
                                 (hours[1], final, gmv)]:
            scope = f"{live_day}T{hour}:00:00+08:00"
            if pairs:
                batch(conn, "alimama.live_campaigns", live_day, scope, campaigns(pairs, order_id))
            if pay is not None:
                batch(conn, "sycm.live_item_overview", live_day, scope, items(pay, ids))
    with query.connect_ro(db) as conn:
        result = {
            "daily": query.get_watched_daily(conn, SHOP),
            "hourly": query.get_hourly_live(conn, SHOP, live_day),
            "watched": query.list_watched_items(conn, SHOP),
            "daily_message": notify.build_daily_summary_message(db, DAY),
            "hourly_message": notify.build_hourly_report_message(db),
        }
    return db, result
