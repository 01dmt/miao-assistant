from contextlib import nullcontext
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from miao import account_cache, competitor_source as buyer, login_recovery, reviews


class AccountCacheTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        config = root / "cache.json"
        self.enterContext(patch.object(account_cache, "CONFIG", config))
        self.uid = "123456789"
        self.instance = "ab123456"
        self.entry = {"uid": self.uid, "name": "test", "expired": False,
                      "scope": "taobao", "active": False}
        config.write_text(json.dumps({role: {"name": "test", "instance": self.instance}
                                      for role in ("buyer", "shop")}))
        self.live = {"loggedIn": False, "uid": "", "nick": ""}
        self.journal = {"instance": self.instance, "version": "0.10.9",
                        "current": {"taobao": self.live}, "accounts": {"taobao": [self.entry]}}
        self.used = {"instance": self.instance, "account": dict(self.entry, failed=0)}
        self.bridge = Mock(instance_id=self.instance, probe=False)
        self.bridge.submit.return_value = self.used
        self.binding = reviews.ShopBinding("tenant", self.instance, self.uid)
        self.enterContext(patch.object(login_recovery.review_taobao, "_open_session",
                                      return_value=nullcontext(Mock(_bridge=self.bridge))))
        self.enterContext(patch.object(buyer, "_open_bridge", return_value=nullcontext(self.bridge)))
        self.fingerprint = buyer.buyer_fingerprint(self.uid)

    def test_only_restore_empty_and_unexpired_matching_target(self):
        for live in ({"loggedIn": True, "uid": "unrelated"}, {"uid": ""}, {"uid": "123", "loggedIn": False}):
            self.assertFalse(account_cache.restore(self.bridge, "shop", self.instance, self.uid,
                journal=dict(self.journal, current={"taobao":live})))
        for invalid in ({"expired": True}, {"uid": "other"}, {"name": "other"}, {"active": True}):
            self.assertFalse(account_cache.restore(self.bridge, "shop", self.instance, self.uid,
                journal=dict(self.journal, accounts={"taobao":[dict(self.entry, **invalid)]})))
        self.assertFalse(account_cache.restore(self.bridge, "shop", "unknown", self.uid))
        self.assertFalse(account_cache.restore(self.bridge, "buyer", self.instance,
                                              buyer.buyer_fingerprint("other"), journal=self.journal))
        self.bridge.probe = True
        self.assertFalse(account_cache.restore(self.bridge, "shop", self.instance, self.uid))
        self.bridge.submit.assert_not_called()

    def test_shop_rechecks_identity_without_opening_login(self):
        for uid in (self.uid, "different"):
            after = dict(self.journal, current={"taobao":{"uid": uid,"loggedIn": True}})
            self.bridge.submit.side_effect = [self.journal, self.used, after]
            with patch.object(login_recovery, "selected", return_value=self.binding), \
                 patch.object(login_recovery, "_assist") as assist, \
                 patch.object(login_recovery, "_save"), patch("miao.notify.dispatch_notification"):
                row = {"shop": "shop"}
                if uid == self.uid:
                    result = login_recovery._recover(None, row, "sycm", None)
                    self.assertEqual(result["current"]["uid"], uid)
                else:
                    with self.assertRaises(login_recovery.Paused):
                        login_recovery._recover(None, row, "sycm", None)
                assist.assert_not_called()

    def test_buyer_rechecks_before_page_fetch(self):
        for uid in (self.uid, "different"):
            self.bridge.reset_mock()
            self.bridge.submit.side_effect = [
                {"instance":self.instance, "who":{"uid":""}}, self.journal, self.used,
                {"instance":self.instance, "who":{"uid":uid}},
                {"instance":self.instance, "status":429}]
            with self.assertRaises(buyer.CompetitorSourceError) as exc:
                buyer.fetch_competitor("https://item.taobao.com/item.htm?id=123456789",
                                       buyer_instance=self.instance,
                                       expected_buyer_fingerprint=self.fingerprint)
            self.assertEqual(exc.exception.code, "risk" if uid == self.uid else "identity_unverified")
            jobs = [call.args[0] for call in self.bridge.submit.call_args_list]
            self.assertEqual(jobs[2], {"account":{"op":"use","scope":"taobao","name":"test"}})
            self.assertEqual(jobs[0], jobs[3])
            self.assertEqual(len(jobs), 5 if uid == self.uid else 4)

    def test_partial_restore_is_not_success(self):
        self.used["account"]["failed"] = 1
        with self.assertRaises(reviews.ReviewFailure):
            account_cache.restore(self.bridge, "shop", self.instance, self.uid, journal=self.journal)
