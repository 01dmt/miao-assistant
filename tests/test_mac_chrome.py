import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from miao import mac_chrome, review_bridge


class QuietChromeTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = folder / "config.json"
        self.config.write_text(json.dumps({"abc12345": "Default", "abcd1234": "Profile 2"}))
        for name in ("Default", "Profile 2"):
            (folder / name).mkdir()
            (folder / name / "Preferences").touch()
        self.binary = folder / "Chrome"
        self.binary.touch()
        self.enterContext(patch.multiple(mac_chrome, _ROOT=folder, _BINARY=self.binary,
                                         _CONFIG=self.config, _last={}))
        self.enterContext(patch.object(mac_chrome.sys, "platform", "darwin"))
        self.launch = self.enterContext(patch.object(mac_chrome.subprocess, "Popen"))

    def test_profiles_are_pinned_and_wakes_coalesced(self):
        for key in ("abc12345", "abc12345", "abcd1234"):
            mac_chrome.wake(key)
        self.assertEqual([call.args[0] for call in self.launch.call_args_list],
                         [[str(self.binary), "--no-startup-window", "--profile-directory=" + profile]
                          for profile in ("Default", "Profile 2")])

    def test_never_guess_or_create_a_missing_profile(self):
        for key in (None, "", "wrong", "00000000"):
            mac_chrome.wake(key)
        for invalid in ("{", "null", "[]", '{"abc12345":"../Default"}',
                        '{"abc12345":"Profile 3"}', '{"abc12345":["Default"]}'):
            self.config.write_text(invalid)
            mac_chrome.wake("abc12345")
        self.config.unlink()
        mac_chrome.wake("abc12345")
        self.launch.assert_not_called()

    def test_no_wake_on_discovery_or_active_connection(self):
        for probe in (True, False):
            with review_bridge._BridgeServer("abc12345", ports=(0,), probe=probe) as server:
                if not probe:
                    server.handshake("active")
                with patch.object(server._cv, "wait_for", return_value=False):
                    with self.assertRaises(review_bridge.ReviewFailure):
                        server.submit({"journal": True}, 10)
        self.launch.assert_not_called()

    def test_wake_does_not_bypass_missing_bridge(self):
        with review_bridge._BridgeServer("abcd1234", ports=(0,)) as server:
            with patch.object(server._cv, "wait_for", return_value=False):
                with self.assertRaisesRegex(review_bridge.ReviewFailure, "bridge_unavailable"):
                    server.submit({"journal": True}, 10)
        self.launch.assert_called_once()
