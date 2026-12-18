from contextlib import nullcontext
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from miao import auth, login_recovery as recovery, reviews


class SharedLoginTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "test.sqlite3"
        self.enterContext(patch.dict(os.environ, {"MIAO_REVIEW_TAOBAO_INSTANCE": "", "TB_BROWSER": ""}))
        reviews.bind_shop(self.db, shop="店", uid="123456789", instance_id="abcdefgh", single_shop=True)
        self.notice = self.enterContext(patch("miao.notify.dispatch_notification"))
        self.journal = {"version": "0.10.3", "instance": "abcdefgh",
                        "current": {"taobao": {"loggedIn": True, "uid": "123456789"}}}
        self.bridge = Mock()
        self.reply = "landed"
        def submit(job, timeout):
            if job == {"journal": True}:
                return self.journal
            self.assertEqual(set(job), {"loginAssist"})
            return {"loginState": self.reply}
        self.bridge.submit.side_effect = submit
        self.enterContext(patch("miao.review_taobao._open_session",
                                return_value=nullcontext(Mock(_bridge=self.bridge))))
        recovery.configure(self.db, "店", True)

    def attempt(self, operation):
        return recovery.run(self.db, "店", "qianniu", operation, reviews.ReviewFailure)

    def test_success_and_cooldown(self):
        operation = Mock(side_effect=[reviews.ReviewFailure("login"), 123, reviews.ReviewFailure("login")])
        self.assertEqual(self.attempt(operation), 123)
        self.assertFalse(recovery.status(self.db)["paused"])
        self.notice.assert_not_called()
        with self.assertRaises(recovery.Paused) as ctx:
            self.attempt(operation)
        self.assertEqual(ctx.exception.reason, "cooldown")
        self.assertEqual(operation.call_count, 3)
        self.assertEqual([c.args[0] for c in self.bridge.submit.call_args_list if "loginAssist" in c.args[0]],
                         [{"loginAssist": "qianniu"}])

    def test_challenge_waits_for_successful_manual_probe(self):
        self.reply = "challenge"
        operation = Mock(side_effect=reviews.ReviewFailure("login"))
        for _ in range(2):
            with self.assertRaises(recovery.Paused):
                self.attempt(operation)
        self.assertEqual(operation.call_count, 1)
        self.notice.assert_called_once()
        self.assertEqual(self.notice.call_args.kwargs["scene"], "sync_failure")
        def verify(uid, ok):
            self.journal["current"]["taobao"]["uid"] = uid
            recovery.check_completed(self.db, {"shop": "店", "platforms": {
                "qianniu": {"ok": ok, "status": "ok" if ok else "login"}}})
            return recovery.status(self.db)["paused"]
        self.assertTrue(verify("123456789", False))
        self.assertTrue(verify("987654321", True))
        self.assertFalse(verify("123456789", True))

    def test_risk_never_opens_login(self):
        self.bridge.reset_mock()
        with self.assertRaises(recovery.Paused):
            self.attempt(Mock(side_effect=reviews.ReviewFailure("risk")))
        self.bridge.submit.assert_not_called()
        self.assertTrue(recovery.status(self.db)["paused"])

    def test_different_uid_after_redirect_never_retries(self):
        def change(*args):
            self.journal["current"]["taobao"]["uid"] = "333333"
        operation = Mock(side_effect=reviews.ReviewFailure("login"))
        with patch.object(recovery, "_assist", side_effect=change), self.assertRaises(recovery.Paused) as ctx:
            self.attempt(operation)
        self.assertEqual(ctx.exception.reason, "identity")
        operation.assert_called_once()

    def test_stop_after_one_retry(self):
        operation = Mock(side_effect=reviews.ReviewFailure("login"))
        with self.assertRaises(recovery.Paused):
            self.attempt(operation)
        self.assertEqual(operation.call_count, 2)
        self.assertTrue(recovery.status(self.db)["paused"])

    def test_pin_and_disable(self):
        env = {"TB_ACCOUNT": "example"}
        recovery.pin(self.db, env)
        self.assertEqual(env, {"TB_BROWSER": "abcdefgh", "SYCM_MODE": "extension", "ALIMAMA_MODE": "extension"})
        with self.assertRaises(recovery.Paused):
            recovery.pin(self.db, {"TB_BROWSER": "other"})
        recovery.configure(self.db, "店", False)
        with self.assertRaises(reviews.ReviewFailure):
            self.attempt(Mock(side_effect=reviews.ReviewFailure("login")))
        self.journal["version"] = "0.10.2"
        with self.assertRaises(ValueError):
            recovery.configure(self.db, "店", True)
        self.assertFalse(recovery.status(self.db)["enabled"])


    def test_shared_check_reuses_journal_and_retries_expired_platform(self):
        self.bridge.reset_mock()
        def probe(key, env):
            self.assertEqual(env["TB_BROWSER"], "abcdefgh")
            self.assertEqual(env[key.upper() + "_MODE"], "extension")
            ok = key != "alimama" or any("loginAssist" in c.args[0] for c in self.bridge.submit.call_args_list)
            return {"ok": ok, "code": int(not ok), "category": "ok" if ok else "login",
                    "summary": "登录", "checked_at": "2026-01-01", "detail": ""}
        def diagnostics(path, shop, doctors, env, ready, listed):
            self.assertEqual(listed["current"]["uid"], "123456789")
            return {"shop": shop, "platforms": {k: {"status": v["category"], "ok": v["ok"]}
                                                 for k,v in doctors.items()}}
        with patch.object(auth, "_live_list", side_effect=AssertionError("redundant list")), \
             patch.object(auth, "_doctor_result", side_effect=probe) as doctor, \
             patch.object(auth, "_ensure_account_avatar", return_value={}), \
             patch("miao.platform_checks.check_platforms", side_effect=diagnostics):
            result = auth.check_auth_status(self.db, shop="店")
        self.assertTrue(result["ready"])
        self.assertEqual(doctor.call_count, 4)
        self.assertEqual([c.args[0] for c in self.bridge.submit.call_args_list if "loginAssist" in c.args[0]],
                         [{"loginAssist": "alimama"}])
        self.assertFalse(recovery.status(self.db)["paused"])
