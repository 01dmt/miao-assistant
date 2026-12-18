import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch
from contextlib import nullcontext

from miao import auth, platform_checks as checks, reviews, review_bridge, review_taobao
from miao.schema import ensure_miao_schema


class PlatformChecksTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(auth, "current_platform", return_value="macos"))
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "accounts.sqlite3"
        with sqlite3.connect(self.db) as c:
            ensure_miao_schema(c)
            c.execute("INSERT INTO watched_items(shop,item_id,added_at) VALUES ('店','123','today')")
            c.execute("INSERT INTO review_shop_bindings(shop,instance_id,uid) VALUES ('店','instance-A','223345579')")
        self.seller = Mock()
        self.seller._bridge.browser = "Chrome 158.0.0.0"
        self.seller._bridge.instance_id = "instance-A"
        self.seller.page.return_value.payload = {"data":{"data":{"dataSource":[], "pagination":{
            "current":1, "pageSize":reviews.PAGE_SIZE, "total":0}}}}
        self.seller.page.return_value.after.operator_id = "223345579"
        self.buyer = Mock(uid="223345579")
        self.buyer._bridge.browser = "Chrome 158.0"
        self.buyer._bridge.instance_id = "instance-A"
        self.buyer.token.return_value = "private"
        def start(p):
            self.addCleanup(p.stop)
            return p.start()
        start(patch.dict("os.environ", {review_taobao.INSTANCE_ENV:""}))
        self.qn = start(patch.object(review_bridge, "open_transport", return_value=nullcontext(self.seller)))
        self.tb = start(patch.object(review_taobao, "_open_session", return_value=nullcontext(self.buyer)))
        self.scan = start(patch.object(review_taobao, "_scan_one", return_value=("complete", [], [])))
        start(patch.object(auth, "_fetch_shop_profile", return_value={}))
        start(patch.object(auth, "_ensure_account_avatar", return_value={}))
        start(patch.object(auth, "_run_tb", side_effect=lambda key,*a,**k:
                     (0,"checkAccess 通过" if key=="alimama" else "probe = ok")))
        auth.save_auth_config(self.db, {"mode":"cookies"})

    def run_check(self, shop="店"):
        return auth.check_auth_status(self.db,shop=shop)["platform_checks"]

    def test_four_probes_read_only_and_no_secret_or_review_persistence(self):
        result = self.run_check()
        self.assertEqual(result, auth.get_last_auth_check(self.db)["platform_checks"])
        self.assertTrue(result["ready"])
        rows=result["platforms"]
        self.assertEqual(set(rows), {"qianniu","taobao","sycm","alimama"})
        self.assertEqual(rows["alimama"]["browser"], "Chrome")
        self.assertEqual(rows["sycm"]["method"], "直读")
        self.assertEqual(rows["qianniu"]["browser"], "Chrome 158")
        self.seller.page.assert_called_once_with(1)
        self.tb.assert_called_once_with("instance-A")
        self.assertEqual(self.scan.call_args.args[1], "123")
        for s in ("private","instance-A","223345579"):
            self.assertNotIn(s, json.dumps(result))
        with sqlite3.connect(self.db) as c:
            for table in ("watched_reviews","review_alert_events","sync_runs"):
                self.assertEqual(c.execute("select count(*) from "+table).fetchone()[0],0)
        auth.save_auth_config(self.db, {"mode":"extension"})
        self.assertNotIn("platform_checks", auth.get_last_auth_check(self.db))

    def test_other_shop_does_not_use_first_binding_or_first_item(self):
        rows=self.run_check("其他")["platforms"]
        self.assertEqual(rows["qianniu"]["status"],"unbound")
        self.assertEqual(rows["taobao"]["status"],"no_item")
        self.qn.assert_not_called()
        self.tb.assert_not_called()

    def test_risk_does_not_retry_shared_instance(self):
        self.seller.page.side_effect=reviews.ReviewFailure("risk")
        result=self.run_check()
        self.assertFalse(result["ready"])
        self.assertEqual(result["platforms"]["qianniu"]["status"],"risk")
        self.assertEqual(result["platforms"]["taobao"]["status"],"skipped")
        self.tb.assert_not_called()

    def test_separate_buyer_and_seller_browser_and_login(self):
        self.buyer._bridge.browser="Edge 136.0"
        self.buyer._bridge.instance_id="instance-B"
        self.seller.page.side_effect=reviews.ReviewFailure("login")
        with patch.dict("os.environ",{review_taobao.INSTANCE_ENV:"instance-B"}):
            rows=self.run_check()["platforms"]
        self.tb.assert_called_once_with("instance-B")
        self.assertEqual(rows["qianniu"]["status"],"login")
        self.assertEqual(rows["taobao"]["browser"],"Edge 136")
        self.assertTrue(rows["taobao"]["ok"])

    def test_unknown_or_invalid_page_is_not_login_success(self):
        self.buyer._bridge.browser="Chrome private"
        self.scan.return_value=("failed", [], [])
        self.seller.page.return_value.payload={}
        rows=self.run_check()["platforms"]
        self.assertEqual(rows["taobao"]["browser"],"")
        for key in ("qianniu","taobao"):
            self.assertEqual(rows[key]["status"],"fetch_failed")

    def test_extension_labels_are_not_taken_from_an_unrelated_browser(self):
        doctors={k:{"ok":True,"checked_at":"now","detail":"ok"} for k in ("sycm","alimama")}
        env={"ALIMAMA_MODE":"extension","SYCM_MODE":"extension","TB_BROWSER":"other"}
        listed={"browser_binding":"other","browser":"Edge 145.1"}
        rows=checks.check_platforms(self.db,"店",doctors,env,True,listed)["platforms"]
        self.assertEqual(rows["sycm"]["browser"],"Edge 145")
        self.assertEqual(rows["qianniu"]["browser"],"Chrome 158")


    def test_doctor_failure_distinguishes_expiry_from_unreachable_service(self):
        with patch.object(auth, "_run_tb", side_effect=[(1, "connection refused"), (1, "code=5810")]):
            rows = self.run_check()["platforms"]
        self.assertEqual(rows["alimama"]["status"], "fetch_failed")
        self.assertEqual(rows["sycm"]["status"], "login")
        self.assertTrue(rows["qianniu"]["ok"])
