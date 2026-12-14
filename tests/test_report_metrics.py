import unittest

from miao import ab_test
from miao.report_metrics import calculate_paid_metrics, round_roi


class ReportMetricsTests(unittest.TestCase):
    def test_normal_sample_uses_attribution_and_product_payment(self):
        metrics = {
            "pay_amt": 1000, "ztc_spend": 100, "ztc_gmv": 400,
            "crowd_spend": 100, "crowd_gmv": 100,
        }
        self.assertEqual(calculate_paid_metrics(metrics), {
            "spend": 200, "attributed_gmv": 500, "roi": 2.50, "fee_ratio": 0.20,
        })
        self.assertEqual(round_roi(metrics["ztc_gmv"], metrics["ztc_spend"]), 4.00)
        self.assertEqual(round_roi(metrics["crowd_gmv"], metrics["crowd_spend"]), 1.00)

    def test_zero_and_unknown_are_distinct(self):
        unknown = {"spend": None, "attributed_gmv": None, "roi": None, "fee_ratio": None}
        self.assertEqual(calculate_paid_metrics({"pay_amt": 1000}), unknown)
        self.assertEqual(calculate_paid_metrics({"pay_amt": 1000, "ztc_spend": 0, "ztc_gmv": 0}), {
            "spend": 0, "attributed_gmv": 0, "roi": None, "fee_ratio": None,
        })
        self.assertEqual(calculate_paid_metrics({
            "pay_amt": 1000, "ztc_active": False, "crowd_active": False, "site_active": False,
        }), {"spend": 0, "attributed_gmv": 0, "roi": None, "fee_ratio": None})
        self.assertEqual(calculate_paid_metrics({"ztc_spend": 80, "ztc_gmv": 0})["roi"], 0)
        self.assertIsNone(calculate_paid_metrics({"pay_amt": 0, "ztc_spend": 80})["fee_ratio"])

    def test_participating_channel_propagates_missing_fields(self):
        metrics = {"pay_amt": 1000, "ztc_spend": 100, "ztc_gmv": 400}
        self.assertEqual(calculate_paid_metrics({**metrics, "crowd_spend": 100}), {
            "spend": 200, "attributed_gmv": None, "roi": None, "fee_ratio": 0.20,
        })
        self.assertEqual(calculate_paid_metrics({**metrics, "crowd_gmv": 100}), {
            "spend": None, "attributed_gmv": 500, "roi": None, "fee_ratio": None,
        })
        for evidence in ({"crowd_active": True}, {"crowd_dir_orders": 0}):
            with self.subTest(evidence=evidence):
                self.assertEqual(calculate_paid_metrics({**metrics, **evidence}), {
                    "spend": None, "attributed_gmv": None, "roi": None, "fee_ratio": None,
                })
        self.assertEqual(calculate_paid_metrics({**metrics, "crowd_active": False})["roi"], 4)

    def test_decimal_midpoints_and_signed_revisions(self):
        for gmv, spend, expected in [
            (250, 80, 3.13), ("2.01", "2", 1.01), ("2.009999999", "2", 1.00),
            (250, -80, None), (-250, 80, None), (-250, -80, None),
            (None, 80, None), (250, None, None), (250, "NaN", None),
            ("Infinity", 80, None), (0, 80, 0.0),
        ]:
            with self.subTest(gmv=gmv, spend=spend):
                self.assertEqual(round_roi(gmv, spend), expected)
        self.assertEqual(calculate_paid_metrics({
            "pay_amt": 1000, "ztc_spend": -30, "ztc_gmv": -20, "crowd_spend": 30, "crowd_gmv": 60,
        }), {"spend": 0, "attributed_gmv": 40, "roi": None, "fee_ratio": None})
        self.assertEqual(calculate_paid_metrics({
            "pay_amt": 1000, "ztc_spend": -30, "ztc_gmv": -20,
        }), {"spend": -30, "attributed_gmv": -20, "roi": None, "fee_ratio": None})

    def test_total_uses_signed_channel_sums_and_fee_uses_payment(self):
        revised = {"pay_amt": 1000, "ztc_spend": -30, "ztc_gmv": -20,
                   "crowd_spend": 80, "crowd_gmv": 60}
        self.assertEqual(calculate_paid_metrics(revised), {
            "spend": 50, "attributed_gmv": 40, "roi": 0.8, "fee_ratio": 0.05,
        })
        self.assertEqual(calculate_paid_metrics({**revised, "crowd_gmv": 0}), {
            "spend": 50, "attributed_gmv": -20, "roi": None, "fee_ratio": 0.05,
        })
        self.assertIsNone(calculate_paid_metrics({**revised, "pay_amt": -1000})["fee_ratio"])
        self.assertIsNone(calculate_paid_metrics({**revised, "pay_amt": float("inf")})["fee_ratio"])

    def test_ab_ad_roi_uses_channel_and_total_amounts_before_display_rounding(self):
        metrics = ab_test._empty_metrics_dict()
        metrics.update(ztc_spend=0.1, ztc_gmv=0.6975, crowd_spend=0.2, crowd_gmv=0.24)
        point = ab_test._daily_row_to_point({"metrics": metrics})
        result = ab_test._finalize_derived_metrics(metrics)
        self.assertEqual((result["ztc_roi"], result["crowd_roi"], result["ad_roi"]), (6.98, 1.20, 3.13))
        self.assertEqual(point["ad_roi"], 3.13)
        revised = ab_test._empty_metrics_dict()
        revised.update(ztc_spend=80, ztc_gmv=-250, crowd_spend=10, crowd_gmv=0)
        result = ab_test._finalize_derived_metrics(revised)
        self.assertEqual((result["ad_spend"], result["ad_gmv"]), (90, -250))
        self.assertEqual((result["ztc_roi"], result["crowd_roi"], result["ad_roi"]), (None, 0, None))

    def test_decimal_amounts_are_summed_before_rounding(self):
        self.assertEqual(calculate_paid_metrics({
            "pay_amt": 1, "ztc_spend": 0.1, "ztc_gmv": 0.6975, "crowd_spend": 0.2, "crowd_gmv": 0.24,
        }), {"spend": 0.3, "attributed_gmv": 0.9375, "roi": 3.13, "fee_ratio": 0.3})
