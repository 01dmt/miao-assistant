"""Offline regression tests for generated order-status SQL aliases and append order IDs.

Covers two audit findings:
* P2: ``order_status_sql(alias)`` internal aliases must not shadow outer aliases
  such as ``p`` / ``e`` / ``e0`` (including case variants).
* P3: ``_api_item`` must inherit a valid main-review order number when a legacy
  append row carries an invalid non-numeric placeholder, while keeping the old
  raw fallback when no valid number exists anywhere.

All shops, orders and reviews are synthetic; only temporary SQLite is used.
"""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

from miao import review_exclusions, reviews, schema
from miao.db import immediate_transaction, read_connection, write_connection

_TESTS_DIR = Path(__file__).resolve().parent
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))

import test_review_exclusions_integration as integration  # noqa: E402

ORDER_19 = integration.ORDER_19
SHOP = integration.SHOP
ITEM = integration.ITEM
qn_row = integration.qn_row

# Reuse the integration fixture (temporary SQLite, fake Qianniu/Taobao/AI/notify,
# HTTP helper) without inheriting its test methods, so unittest discover does
# not run those integration cases a second time.
_FIXTURE_METHODS = (
    "setUp", "time", "sql", "wait_idle", "run_fetch", "bind", "configure_ai",
    "configure_notify", "ai_patches", "send", "_on_run_complete", "http",
    "get_exclusions", "post_exclusions", "add_exclusions", "remove_exclusions",
    "list_reviews", "statuses", "ledger",
)


class _IntegrationFixture:
    pass


for _name in _FIXTURE_METHODS:
    setattr(_IntegrationFixture, _name,
            getattr(integration.ReviewExclusionIntegrationTests, _name))
del _name


class OrderStatusAliasTests(unittest.TestCase):
    """order_status_sql must keep working for every outer alias, case-insensitively."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "aliases.sqlite"
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)

    def add_review(self, shop, feed, rate_type="main", *, parent=None,
                   order_id=None, main_order_id=None):
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute(
                """
                INSERT INTO watched_reviews(shop, feed_id, rate_type, item_id, parent_feed_id,
                    order_id, main_order_id, content, labels_json, media_json,
                    first_seen_at, last_seen_at, sort_at, sentiment)
                VALUES (?, ?, ?, ?, ?, ?, ?, '', '[]', '[]', 't', 't',
                        '2026-01-01T00:00:00.000000+08:00', 'pending')
                """,
                (shop, feed, rate_type, ITEM, parent, order_id, main_order_id),
            )

    def rows_for(self, alias):
        expression = review_exclusions.order_status_sql(alias)
        with read_connection(self.path) as conn:
            return {
                shop: {
                    row[0]: row[1]
                    for row in conn.execute(
                        f"SELECT {alias}.feed_id, {expression} FROM watched_reviews {alias} "
                        f"WHERE {alias}.shop=? ORDER BY {alias}.feed_id",
                        (shop,),
                    )
                }
                for shop in ("shop-a", "shop-b", "shop-c")
            }

    def build_fixture(self):
        review_exclusions.update_exclusions(self.path, {
            "shop": "shop-a", "action": "add", "order_ids": ["444"],
        })
        review_exclusions.update_exclusions(self.path, {
            "shop": "shop-b", "action": "add", "order_ids": ["999"],
        })
        self.add_review("shop-a", "m-excluded", order_id="444")
        self.add_review("shop-a", "m-normal", order_id="999")
        self.add_review("shop-a", "m-missing")
        self.add_review("shop-a", "m-invalid", main_order_id="invalid")
        self.add_review("shop-a", "a-parent-excluded", rate_type="append",
                        parent="m-excluded")
        self.add_review("shop-a", "a-parent-normal", rate_type="append",
                        parent="m-normal")
        self.add_review("shop-a", "a-parent-missing", rate_type="append",
                        parent="m-missing")
        self.add_review("shop-a", "a-own-excluded", rate_type="append",
                        parent="m-normal", order_id="444")
        self.add_review("shop-a", "a-orphan", rate_type="append", parent="ghost")
        self.add_review("shop-b", "b-excluded", order_id="999")
        self.add_review("shop-b", "b-normal", order_id="123")
        # shop-c has no exclusion list: even without any order number it is normal,
        # which catches an unbound empty-list short-circuit.
        self.add_review("shop-c", "c-missing")

    def test_outer_aliases_p_e_e0_and_case_variants_do_not_shadow(self):
        self.build_fixture()
        expected = {
            "shop-a": {
                "m-excluded": "excluded",
                "m-normal": "normal",
                "m-missing": "awaiting_order",
                "m-invalid": "awaiting_order",
                "a-parent-excluded": "excluded",
                "a-parent-normal": "normal",
                "a-parent-missing": "awaiting_order",
                "a-own-excluded": "excluded",
                "a-orphan": "awaiting_order",
            },
            "shop-b": {
                "b-excluded": "excluded",
                "b-normal": "normal",
            },
            "shop-c": {
                "c-missing": "normal",
            },
        }
        for alias in ("r", "p", "e", "e0", "R", "P", "E", "E0",
                      "_miao_parent", "_miao_excl", "_miao_any", "x"):
            with self.subTest(alias=alias):
                self.assertEqual(self.rows_for(alias), expected)

    def test_embedding_with_existing_parent_join_keeps_statuses(self):
        self.build_fixture()
        expression = review_exclusions.order_status_sql("r")
        with read_connection(self.path) as conn:
            statuses = {
                row[0]: row[1]
                for row in conn.execute(
                    f"""
                    SELECT r.feed_id, {expression}
                    FROM watched_reviews r
                    LEFT JOIN watched_reviews p
                      ON p.shop=r.shop AND p.feed_id=r.parent_feed_id AND p.rate_type='main'
                    WHERE r.shop='shop-a'
                    ORDER BY r.feed_id
                    """
                )
            }
        self.assertEqual(statuses["a-parent-excluded"], "excluded")
        self.assertEqual(statuses["a-parent-normal"], "normal")
        self.assertEqual(statuses["a-parent-missing"], "awaiting_order")
        self.assertEqual(statuses["m-normal"], "normal")
        self.assertEqual(statuses["m-excluded"], "excluded")

    def test_alias_p_still_uses_primary_key_lookups(self):
        self.build_fixture()
        expression = review_exclusions.order_status_sql("p")
        with read_connection(self.path) as conn:
            plan = "\n".join(
                str(row[3]) for row in conn.execute(
                    f"EXPLAIN QUERY PLAN SELECT p.feed_id, {expression} "
                    "FROM watched_reviews p WHERE p.shop='shop-a' "
                    f"AND {expression}='excluded'"
                )
            )
        self.assertIn("USING PRIMARY KEY (shop=? AND order_id=?)", plan)
        self.assertIn("USING PRIMARY KEY (shop=? AND feed_id=? AND rate_type=?)", plan)
        self.assertNotIn("SCAN ", plan)

    def test_alias_validation_and_order_id_helper(self):
        for alias in ("", "r; DROP TABLE watched_reviews", "r.r", "1r", "r-1", None, 1):
            with self.subTest(alias=alias), self.assertRaises(ValueError):
                review_exclusions.order_status_sql(alias)
        for good in ("0", "00123", "9" * 32):
            self.assertTrue(review_exclusions.is_valid_order_id(good))
        for bad in (None, "", "1" * 33, "12a", " 123", "123 ", "１２３", 123, "invalid"):
            self.assertFalse(review_exclusions.is_valid_order_id(bad))


class AppendOrderIdApiTests(_IntegrationFixture, unittest.TestCase):
    """API copy_order_no inherits a valid parent order for legacy invalid append fields."""

    def fetch_append(self, *, parent_main, parent_order, own_main, own_order,
                     feed="append"):
        self.bind()
        self.qn.load([[
            qn_row("parent", main_order=parent_main, order=parent_order,
                   at=self.time(minutes=-3), append={"feed_id": feed}),
        ]])
        self.run_fetch()
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute(
                "UPDATE watched_reviews SET main_order_id=?, order_id=? "
                "WHERE feed_id=? AND rate_type='append'",
                (own_main, own_order, feed),
            )

    def append_item(self, **params):
        page = self.list_reviews(filter="all", handled="all", hide_default=0, **params)
        items = [item for item in page["items"] if item["rate_type"] == "append"]
        self.assertEqual(len(items), 1)
        return items[0]

    def test_invalid_legacy_append_fields_inherit_valid_parent_order(self):
        self.fetch_append(parent_main=ORDER_19, parent_order="444",
                          own_main="invalid", own_order=None)
        # Even without an exclusion list, copy_order_no must not prefer the placeholder.
        item = self.append_item()
        self.assertEqual(item["main_order_id"], ORDER_19)
        self.assertEqual(item["order_id"], "444")
        self.assertEqual(item["copy_order_no"], ORDER_19)
        self.assertEqual(item["qianniu_order_url"], reviews.ORDER_URL)
        self.assertEqual(item["order_status"], "normal")

        self.add_exclusions(SHOP, "444")
        item = self.append_item()
        self.assertEqual(item["copy_order_no"], ORDER_19)
        self.assertEqual(item["order_status"], "excluded")
        excluded = self.list_reviews(filter="excluded", handled="all", hide_default=0)
        self.assertEqual({row["feed_id"] for row in excluded["items"]},
                         {"append", "parent"})

    def test_valid_parent_order_id_is_used_when_parent_main_is_missing(self):
        self.add_exclusions(SHOP, "444")
        self.fetch_append(parent_main=None, parent_order="444",
                          own_main="invalid", own_order=None)
        item = self.append_item()
        self.assertEqual(item["order_id"], "444")
        self.assertEqual(item["copy_order_no"], "444")
        self.assertEqual(item["qianniu_order_url"], reviews.ORDER_URL)
        self.assertEqual(item["order_status"], "excluded")

    def test_valid_own_order_numbers_are_not_overwritten_by_parent(self):
        self.fetch_append(parent_main=ORDER_19, parent_order="444",
                          own_main="777", own_order="888")
        item = self.append_item()
        self.assertEqual(item["main_order_id"], "777")
        self.assertEqual(item["order_id"], "888")
        self.assertEqual(item["copy_order_no"], "777")
        self.assertEqual(item["order_status"], "normal")

    def test_legacy_non_numeric_values_keep_old_raw_fallback(self):
        # Parent also has only non-numeric legacy values: no valid number exists.
        self.fetch_append(parent_main="legacy-parent", parent_order="legacy-sub",
                          own_main="legacy-ref", own_order=None)
        item = self.append_item()
        self.assertEqual(item["main_order_id"], "legacy-ref")
        self.assertEqual(item["copy_order_no"], "legacy-ref")
        self.assertEqual(item["order_status"], "normal")

        # Missing own field still inherits the parent's raw value as before.
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute(
                "UPDATE watched_reviews SET main_order_id=NULL, order_id=NULL "
                "WHERE feed_id='append' AND rate_type='append'"
            )
        item = self.append_item()
        self.assertEqual(item["main_order_id"], "legacy-parent")
        self.assertEqual(item["order_id"], "legacy-sub")
        self.assertEqual(item["copy_order_no"], "legacy-parent")

        # Main reviews keep returning their raw non-numeric value too.
        page = self.list_reviews(filter="all", handled="all", hide_default=0)
        main_item = next(row for row in page["items"] if row["rate_type"] == "main")
        self.assertEqual(main_item["main_order_id"], "legacy-parent")
        self.assertEqual(main_item["copy_order_no"], "legacy-parent")


if __name__ == "__main__":
    unittest.main()
