"""发射台标签页「自有」判定的静态契约测试（离线，不发任何真实请求）。

行为判定由 tests/owned_tabs.test.cjs 覆盖（把 background.js 装进沙箱，用替身 chrome.tabs 跑一遍）；
这里守住那些「代码跑得通但会误关用户页面」的地方：manifest 版本、空闲清理只能按自有 ID、
复用的用户页面绝不进自有集合、用户接管与已关闭标签页的记录清理。
"""
import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
BACKGROUND = ROOT / "extension" / "unpacked" / "background.js"
MANIFEST = ROOT / "extension" / "unpacked" / "manifest.json"
NODE_TEST = Path(__file__).resolve().parent / "owned_tabs.test.cjs"


def between(source: str, start: str, end: str) -> str:
    from_index = source.index(start)
    return source[from_index:source.index(end, from_index)]


class OwnedTabContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = BACKGROUND.read_text(encoding="utf-8")
        cls.manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))

    def test_manifest_version_is_bumped_to_0_10_13(self):
        self.assertEqual(self.manifest["version"], "0.10.13")

    def test_idle_cleanup_only_touches_owned_tab_ids(self):
        body = between(self.source, "function scheduleClose()", "async function runInPage")
        self.assertNotIn("tabs.query", body, "空闲清理不许再按地址批量查标签页")
        self.assertNotIn("Object.keys(SITES)", body, "空闲清理不许再遍历全部平台批量关")
        self.assertIn("Object.keys(owned)", body, "只能按 owned 里的自有 ID 关闭")
        self.assertIn("chrome.tabs.get(id)", body, "关闭前要先复核标签页状态")
        self.assertIn("tab.active === true", body, "用户正看着的页面必须跳过不关")
        self.assertIn("chrome.tabs.remove(id)", body)
        self.assertEqual(body.count("chrome.tabs.remove("), 1)

    def test_reused_user_tab_never_enters_owned_set(self):
        launch = between(self.source, "async function launchTab(launchUrl)", "function waitLanded(")
        self.assertIn("if (found) { helpers[launchUrl] = found.id; return found; }", launch,
                      "复用的已有标签页只能记进 helpers，不能记进 owned")
        # 自有记录只能出现在「自己 tabs.create」之后
        self.assertEqual(launch.count("ownedAdd("), 1)
        self.assertLess(launch.index("chrome.tabs.create"), launch.index("ownedAdd("))
        self.assertIn("helpers[launchUrl] = tab.id;\n  await ownedAdd(launchUrl, tab.id);", launch)

    def test_owned_set_is_persisted_to_session_storage_with_try_catch(self):
        self.assertIn("chrome.storage.session", self.source)
        self.assertIn('const OWNED_KEY = "ownedTabs";', self.source)
        load = between(self.source, "async function ownedLoad()", "async function ownedSave()")
        save = between(self.source, "async function ownedSave()", "const ownedReady = ownedLoad();")
        for body in (load, save):
            self.assertIn("try {", body, "storage.session 调用必须包 try/catch，兼容没有它的环境")
            self.assertIn("catch (_)", body)

    def test_user_takeover_and_closed_tabs_are_forgotten(self):
        self.assertIn("chrome.tabs.onActivated.addListener(({ tabId }) => { ownedForget(tabId); });", self.source,
                      "用户切到自有标签页即接管，必须退出自有集合")
        self.assertIn("chrome.tabs.onRemoved.addListener((tabId) => { delete replacedBy[tabId]; ownedForget(tabId); });",
                      self.source, "标签页关掉后要清掉记录，避免 ID 被复用后误关")
        replaced = between(self.source, "chrome.tabs.onReplaced.addListener", "chrome.tabs.onActivated.addListener")
        self.assertIn("[helpers, owned]", replaced, "登录中转换标签页编号时，自有记录要跟着换")

    def test_failure_path_still_closes_only_the_tab_it_just_created(self):
        launch = between(self.source, "async function launchTab(launchUrl)", "function waitLanded(")
        failure = launch[launch.index("if (!tab || !tab.url"):]
        self.assertIn("await chrome.tabs.remove(tab ? tab.id : t.id)", failure)
        self.assertEqual(failure.count("chrome.tabs.remove("), 1)

    def test_node_behaviour_matrix_passes(self):
        node = shutil.which("node") or ("/opt/homebrew/bin/node" if Path("/opt/homebrew/bin/node").exists() else None)
        if not node:
            self.skipTest("没有 node，跳过行为判定矩阵")
        done = subprocess.run([node, "--test", str(NODE_TEST)], capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("pass 9", done.stdout + done.stderr)

    def test_background_script_syntax_is_valid(self):
        node = shutil.which("node") or ("/opt/homebrew/bin/node" if Path("/opt/homebrew/bin/node").exists() else None)
        if not node:
            self.skipTest("没有 node")
        done = subprocess.run([node, "--check", str(BACKGROUND)], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main()
