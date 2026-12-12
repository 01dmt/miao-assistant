import unittest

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
            "spend": 0, "attributed_gmv": 0, "roi": None, "fee_ratio": 0,
        })
        self.assertEqual(calculate_paid_metrics({
            "pay_amt": 1000, "ztc_active": False, "crowd_active": False, "site_active": False,
        }), {"spend": 0, "attributed_gmv": 0, "roi": None, "fee_ratio": 0})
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
            (250, -80, -3.13), (None, 80, None), (250, "NaN", None),
        ]:
            with self.subTest(gmv=gmv, spend=spend):
                self.assertEqual(round_roi(gmv, spend), expected)
        self.assertEqual(calculate_paid_metrics({
            "pay_amt": 1000, "ztc_spend": -30, "ztc_gmv": -20, "crowd_spend": 30, "crowd_gmv": 60,
        }), {"spend": 0, "attributed_gmv": 40, "roi": None, "fee_ratio": 0})
        self.assertEqual(calculate_paid_metrics({
            "pay_amt": 1000, "ztc_spend": -30, "ztc_gmv": -20,
        }), {"spend": -30, "attributed_gmv": -20, "roi": 0.67, "fee_ratio": -0.03})

    def test_decimal_amounts_are_summed_before_rounding(self):
        self.assertEqual(calculate_paid_metrics({
            "pay_amt": 1, "ztc_spend": 0.1, "ztc_gmv": 0.6975, "crowd_spend": 0.2, "crowd_gmv": 0.24,
        }), {"spend": 0.3, "attributed_gmv": 0.9375, "roi": 3.13, "fee_ratio": 0.3})
