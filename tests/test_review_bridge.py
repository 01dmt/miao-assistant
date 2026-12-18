import copy
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from miao import review_bridge, reviews
from miao.collection_lock import try_acquire_file_lock


EXTENSION = "gifdenhgccikkfbodclkdbohicghfhco"
BINDING = reviews.ShopBinding("shop-id", "chrome-instance")
WHO = {"tenant_id": BINDING.tenant_id, "uid": "operator-id"}
TOKEN = {"instance": BINDING.instance_id, "who": WHO, "whoAfter": WHO, "value": "sampleToken_1730000000000"}
EMPTY_TOKEN = {**TOKEN, "value": ""}
EMPTY_PAGE = {"ret": ["SUCCESS::成功"], "data": {"data": {
    "pagination": {"current": 1, "pageSize": 20, "total": 0}, "dataSource": [],
}}}


def result(**changes):
    return {
        "instance": BINDING.instance_id, "who": WHO, "whoAfter": WHO,
        "status": 200, "text": json.dumps(EMPTY_PAGE), **changes,
    }


class ReviewTransportTests(unittest.TestCase):
    def transport(self, *replies, token_launch=review_bridge._QN):
        bridge = Mock(submit=Mock(side_effect=replies))
        return bridge, review_bridge._Transport(bridge, BINDING, token_launch)

    def test_form_and_known_mtop_signature(self):
        job = review_bridge._list_job(1, "sampleToken", "1730000000000")
        url = urlsplit(job["url"])
        self.assertEqual((url.scheme, url.netloc, url.path), (
            "https", "h5api.m.taobao.com", "/h5/mtop.rm.sellercenter.list.data.pc/1.0/",
        ))
        self.assertEqual(parse_qs(url.query), {
            "jsv": ["2.7.2"], "appKey": ["12574478"], "t": ["1730000000000"],
            "sign": ["c9e14ebe770b01efffeb9d52566526c1"], "api": ["mtop.rm.sellercenter.list.data.pc"],
            "v": ["1.0"], "type": ["originaljson"], "dataType": ["json"],
        })
        form = parse_qs(job["body"])
        self.assertEqual(list(form), ["data"])
        self.assertEqual(json.loads(form["data"][0]), {
            "jsonBody": '{"pageType":"rateWait4PC","pagination":{"current":1,"pageSize":20}}',
        })
        self.assertEqual({k: job[k] for k in ("launch", "method", "form", "noRetry")},
                         {"launch": review_bridge._QN, "method": "POST", "form": True, "noRetry": True})
        for invalid in (0, 2, 4, True, "1"):
            with self.assertRaises(ValueError):
                review_bridge._list_job(invalid, "sampleToken", "1730000000000")

    def test_page_normalizes_mtop_envelope_and_keeps_unverified_classification_unknown(self):
        envelope = copy.deepcopy(EMPTY_PAGE)
        page = envelope["data"]["data"]
        page["pagination"]["total"] = 1
        page["dataSource"].append({
            "itemInfo": {"itemId": "item-a"}, "rateContent": {"mainRate": {"feedId": "rate-a"}},
            "emotionType": {"status": 13},
        })
        mocked, transport = self.transport(TOKEN, TOKEN, result(text=json.dumps(envelope)), TOKEN)
        scan = reviews._scan(transport, BINDING, set(), False)
        self.assertEqual(scan.coverage, "complete")
        self.assertEqual(scan.reviews[0].source["emotion_code"], "13")
        self.assertNotIn("emotion", scan.reviews[0].source)
        jobs = [call.args[0] for call in mocked.submit.call_args_list]
        self.assertEqual(jobs[0], {"launch": review_bridge._QN, "cookie": "_m_h5_tk"})
        self.assertEqual([job.get("method") for job in jobs], [None, None, "POST", None])
        self.assertTrue(all("account" not in job for job in jobs))

    def test_configured_alternative_launch_is_only_used_to_read_the_token(self):
        bridge, transport = self.transport(TOKEN, result(), token_launch=review_bridge._MYSELLER)
        self.assertEqual(transport.page(1), reviews.PageReply(
            EMPTY_PAGE, reviews.Identity("shop-id", "chrome-instance", "operator-id"),
            reviews.Identity("shop-id", "chrome-instance", "operator-id"),
        ))
        cookie_job, list_job = [call.args[0] for call in bridge.submit.call_args_list]
        self.assertEqual(cookie_job["launch"], review_bridge._MYSELLER)
        self.assertEqual(list_job["launch"], review_bridge._QN)

    def test_operator_id_or_missing_after_cannot_attest_the_tenant(self):
        for token in (
            {**TOKEN, "who": {"uid": BINDING.tenant_id}, "whoAfter": {"uid": BINDING.tenant_id}},
            {key: value for key, value in TOKEN.items() if key != "whoAfter"},
            {**TOKEN, "instance": "another-browser"},
            {**TOKEN, "who": {**WHO, "tenant_id": "another-shop"}},
        ):
            with self.subTest(token_keys=tuple(token)):
                bridge, transport = self.transport(token)
                with self.assertRaisesRegex(reviews.ReviewFailure, "^identity_unverified$"):
                    transport.page(1)
                self.assertEqual(bridge.submit.call_count, 1)

    def test_whoafter_operator_or_tenant_drift_aborts_the_whole_scan(self):
        for after in (
            {**WHO, "uid": "other-operator"}, {**WHO, "tenant_id": "other-shop"}, {"uid": ""},
        ):
            with self.subTest(after=after):
                bridge, transport = self.transport(TOKEN, TOKEN, result(whoAfter=after))
                with self.assertRaisesRegex(reviews.ReviewFailure, "^identity_unverified$"):
                    reviews._scan(transport, BINDING, set(), False)
                self.assertEqual(bridge.submit.call_count, 3)

    def test_detects_account_change_between_individually_stable_jobs(self):
        other = {**WHO, "uid": "other-operator"}
        _, transport = self.transport(TOKEN, TOKEN, result(who=other, whoAfter=other))
        with self.assertRaisesRegex(reviews.ReviewFailure, "^identity_unverified$"):
            reviews._scan(transport, BINDING, set(), False)

    def test_explicit_single_shop_accepts_legacy_stable_uid(self):
        binding = reviews.ShopBinding(None, "chrome-instance", "operator-id")
        token = {"instance": binding.instance_id, "who": {"uid": binding.uid}, "value": TOKEN["value"]}
        page = {"instance": binding.instance_id, "who": {"uid": binding.uid}, "status": 200,
                "text": json.dumps(EMPTY_PAGE)}
        bridge = Mock(submit=Mock(side_effect=[token, token, page, token]))
        transport = review_bridge._Transport(bridge, binding, review_bridge._QN)
        self.assertEqual(reviews._scan(transport, binding, set(), False).coverage, "complete")

    def test_explicit_single_shop_rejects_uid_drift_or_missing_uid(self):
        binding = reviews.ShopBinding(None, "chrome-instance", "operator-id")
        token = {"instance": binding.instance_id, "who": {"uid": binding.uid}, "value": TOKEN["value"]}
        for before, after in (({"uid": binding.uid}, {"uid": "other"}), ({}, {}),
                              ({"uid": "other"}, {"uid": "other"})):
            with self.subTest(before=before, after=after):
                page = result(who=before, whoAfter=after)
                bridge = Mock(submit=Mock(side_effect=[token, token, page]))
                transport = review_bridge._Transport(bridge, binding, review_bridge._QN)
                with self.assertRaisesRegex(reviews.ReviewFailure, "^identity_unverified$"):
                    reviews._scan(transport, binding, set(), False)
                self.assertEqual(bridge.submit.call_count, 3)

    def test_landed_and_gateway_failures_do_not_retry(self):
        for outcome, code in (
            (result(landed="https://login.taobao.com/?private=fixture"), "login"),
            (result(landed="https://h5api.m.taobao.com/challenge"), "risk"),
            (result(redirectedAway=True, status=0), "risk"),
            (result(notLanded=True), "login"),
            (result(status=429), "risk"),
            (result(text='{"ret":["FAIL_SYS_RGV587::fixture"]}'), "risk"),
            (result(text='{"ret":["FAIL_SYS_SESSION_EXPIRED::fixture"]}'), "login"),
            (result(text='{"ret":["FAIL_SYS_TOKEN_EXOIRED::fixture"]}'), "login"),
            (result(text='{"ret":["FAIL_SYS_UNKNOWN::fixture"]}'), "fetch_failed"),
            (result(text='{"data":{}}'), "fetch_failed"),
            (result(text='<html>fixture</html>'), "fetch_failed"),
            (result(text="[" * 2000), "fetch_failed"),
        ):
            with self.subTest(code=code):
                bridge, transport = self.transport(TOKEN, outcome)
                with self.assertRaisesRegex(reviews.ReviewFailure, f"^{code}$"):
                    transport.page(1)
                self.assertEqual(bridge.submit.call_count, 2)

    def test_empty_login_stops_before_platform_post(self):
        for token in ({"instance": BINDING.instance_id, "who": {"uid": ""}},
                      {"instance": BINDING.instance_id, "notLanded": True}):
            bridge, transport = self.transport(token)
            with self.assertRaisesRegex(reviews.ReviewFailure, "^login$"):
                transport.page(1)
            bridge.submit.assert_called_once()

    def test_empty_token_bootstraps_once_and_resigns_after_reread(self):
        for code in ("FAIL_SYS_TOKEN_EMPTY", "FAIL_SYS_TOKEN_EXPIRED", "FAIL_SYS_TOKEN_EXOIRED"):
            with self.subTest(code=code):
                bootstrap = result(text=json.dumps({"ret": [f"{code}::fixture"]}))
                bridge, transport = self.transport(EMPTY_TOKEN, EMPTY_TOKEN, bootstrap, TOKEN, result(), TOKEN)
                with patch.object(review_bridge.time, "time_ns", side_effect=[1730000000000000000, 1730000000001000000]):
                    self.assertEqual(reviews._scan(transport, BINDING, set(), False).coverage, "complete")
                cookie = {"launch": review_bridge._QN, "cookie": "_m_h5_tk"}
                self.assertEqual([call.args[0] for call in bridge.submit.call_args_list], [
                    cookie, cookie, review_bridge._list_job(1, "", "1730000000000"),
                    cookie, review_bridge._list_job(1, "sampleToken", "1730000000001"), cookie,
                ])

    def test_empty_token_after_bootstrap_stops_without_a_second_post(self):
        bootstrap = result(text='{"ret":["FAIL_SYS_TOKEN_EMPTY::fixture"]}')
        bridge, transport = self.transport(EMPTY_TOKEN, bootstrap, EMPTY_TOKEN)
        with self.assertRaisesRegex(reviews.ReviewFailure, "^login$"):
            transport.page(1)
        self.assertEqual([call.args[0].get("method") for call in bridge.submit.call_args_list], [None, "POST", None])

    def test_bootstrap_rejects_login_risk_or_account_changes_without_rereading(self):
        for outcome, code in (
            (result(landed="https://login.taobao.com/"), "login"),
            (result(whoAfter={**WHO, "uid": "other"}, text='{"ret":["FAIL_SYS_TOKEN_EMPTY"]}'), "identity_unverified"),
            (result(text='{"ret":["FAIL_SYS_TOKEN_EMPTY","FAIL_SYS_RGV587"]}'), "risk"),
            (result(text='{"ret":["FAIL_SYS_TOKEN_EMPTY","FAIL_SYS_SESSION_EXPIRED"]}'), "login"),
            (result(text='{"ret":["FAIL_SYS_TOKEN_EMPTY","FAIL_SYS_UNKNOWN"]}'), "fetch_failed"),
            (result(status=500, text='{"ret":["FAIL_SYS_TOKEN_EMPTY"]}'), "fetch_failed"),
            (result(), "fetch_failed"),
        ):
            with self.subTest(code=code):
                bridge, transport = self.transport(EMPTY_TOKEN, outcome)
                with self.assertRaisesRegex(reviews.ReviewFailure, f"^{code}$"):
                    transport.page(1)
                self.assertEqual(bridge.submit.call_count, 2)

    def test_token_failure_after_a_successful_bootstrap_does_not_prime_again(self):
        bootstrap = result(text='{"ret":["FAIL_SYS_TOKEN_EMPTY::fixture"]}')
        bridge, transport = self.transport(EMPTY_TOKEN, bootstrap, TOKEN, result(), EMPTY_TOKEN)
        transport.page(1)
        with self.assertRaisesRegex(reviews.ReviewFailure, "^login$"):
            transport.page(1)
        self.assertEqual([call.args[0].get("method") for call in bridge.submit.call_args_list],
                         [None, "POST", None, "POST", None])

    def test_bridge_uses_cli_machine_lock_without_binding_a_port_when_busy(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict("os.environ", {"TB_MACHINE_ROOT": temp}):
            lease = try_acquire_file_lock(Path(temp) / "bridge.lock")
            self.addCleanup(lease.close)
            with patch.object(review_bridge, "_BridgeServer") as listener:
                with self.assertRaisesRegex(reviews.ReviewFailure, "^bridge_unavailable$"):
                    with reviews.open_live_transport(BINDING):
                        self.fail("a busy bridge lock must not start a listener")
                listener.assert_not_called()


class LocalBridgeProtocolTests(unittest.TestCase):
    def setUp(self):
        self.bridge = self.enterContext(review_bridge._BridgeServer(BINDING.instance_id, ports=(0,)))
        server_thread = threading.Thread(target=self.bridge.serve_forever, kwargs={"poll_interval": 0.01},
                                         daemon=True)
        server_thread.start()
        self.addCleanup(server_thread.join)
        self.addCleanup(self.bridge.stop)

    def request(self, path, *, data=None, extension=EXTENSION, origin=None):
        conn = HTTPConnection("127.0.0.1", self.bridge.server_port, timeout=2)
        try:
            headers = {"X-Dmp-Bridge": extension}
            if origin is not None:
                headers["Origin"] = origin
            conn.request("GET" if data is None else "POST", path,
                         body=None if data is None else json.dumps(data), headers=headers)
            response = conn.getresponse()
            raw = response.read()
            return response.status, json.loads(raw) if raw else None
        finally:
            conn.close()

    def test_old_extension_is_rejected_and_never_claims_a_job(self):
        with ThreadPoolExecutor() as executor:
            queued = executor.submit(self.bridge.submit, {"cookie": "_m_h5_tk"}, 2)
            for version in ("0.9.99", "0.10.0"):
                with self.subTest(version=version):
                    query = f"?i={BINDING.instance_id}&v={version}&wait=0"
                    self.assertEqual(self.request("/hello" + query), (426, None))
                    self.assertEqual(self.request("/next" + query), (426, None))
            with self.assertRaisesRegex(reviews.ReviewFailure, "^bridge_upgrade_required$"):
                queued.result()

    def test_targeted_handshake_claim_and_result_with_no_requeue(self):
        query = f"?i={BINDING.instance_id}&v=0.10.2"
        self.assertEqual(self.request("/hello" + query, origin="https://example.invalid"), (403, None))
        self.assertEqual(self.request("/hello?i=other-browser&v=0.10.1"), (404, None))
        self.assertEqual(self.request("/hello" + query), (200, {"app": "qianniu-cli", "version": 1}))
        with ThreadPoolExecutor() as executor:
            queued = executor.submit(self.bridge.submit, {"cookie": "_m_h5_tk", "launch": review_bridge._QN}, 2)
            status, job = self.request("/next" + query + "&wait=1")
            self.assertEqual(status, 200)
            self.assertEqual(job, {"cookie": "_m_h5_tk", "launch": review_bridge._QN,
                                   "id": job["id"], "to": BINDING.instance_id})
            self.assertEqual(self.request("/hello" + query)[0], 200)
            self.assertEqual(self.request("/next" + query + "&wait=0"), (204, None))
            reply = {**TOKEN, "id": job["id"]}
            self.assertEqual(self.request("/result", data={**reply, "instance": "other-browser"})[0], 404)
            self.assertEqual(self.request("/result", data=reply, extension="other")[0], 403)
            self.assertEqual(self.request("/result", data=reply), (200, {}))
            self.assertEqual(queued.result(), reply)
            self.assertEqual(self.request("/result", data=reply)[0], 404)


if __name__ == "__main__":
    unittest.main()
