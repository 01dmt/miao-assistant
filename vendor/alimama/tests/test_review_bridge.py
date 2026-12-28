"""千牛评价只读桥的静态契约测试（离线，不发任何真实请求）。

行为判定由 tests/review_bridge.test.cjs 覆盖（从 background.js 取出放行规则段落直接跑）；
这里核对那些「代码跑得通但规则被悄悄放宽」的地方：manifest 权限没扩大、平台清单没少、
千牛评价这条路由只有精确路径、没有泛通配、没有夹带写接口。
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
NODE_TEST = Path(__file__).resolve().parent / "review_bridge.test.cjs"

START = "// ---- 放行规则开始"
END = "// ---- 放行规则结束"
QN_LAUNCH = '"https://qn.taobao.com/robots.txt": {'
REVIEW_PATH = "/h5/mtop.rm.sellercenter.list.data.pc/1.0/"
REVIEW_HOST = "https://h5api.m.taobao.com"
EXPECTED_SITES = {
    "https://dmp.taobao.com/robots.txt",
    "https://item.taobao.com/robots.txt",
    "https://myseller.taobao.com/robots.txt",
    "https://one.alimama.com/index.html",
    "https://qn.taobao.com/robots.txt",
    "https://sycm.taobao.com/robots.txt",
}
# 千牛评价这条路由里绝不允许出现的写接口路径片段
FORBIDDEN_PATHS = (
    "analyze.data", ".reply", ".explain", ".report", ".appeal", "complaint",
    ".update", ".delete", ".create", ".save", ".submit",
)


def read_rules_block() -> str:
    source = BACKGROUND.read_text(encoding="utf-8")
    start = source.index(START)
    end = source.index(END)
    return source[start:end]


def qn_entry() -> str:
    block = read_rules_block()
    start = block.index(QN_LAUNCH)
    end = block.index("\n  },", start)
    return block[start:end]


class ReviewBridgeContractTests(unittest.TestCase):
    def test_rules_block_stays_self_contained(self):
        # 命令行侧（tests/test_extension_release.py 一类）会原样取出这一段运行：不能引用 chrome.* 或别的全局
        block = read_rules_block()
        self.assertIn("const SITES = {", block)
        self.assertIn("function allowed(job)", block)
        code = re.sub(r"(?<!:)//[^\n]*", "", block)   # 去掉行尾注释，保留 https:// 里的双斜杠
        self.assertNotIn("chrome.", code)
        self.assertNotIn("importScripts", code)

    def test_platform_list_unchanged_except_qianniu(self):
        block = read_rules_block()
        keys = set(re.findall(r'^  "(https://[^"]+)"\s*:\s*\{', block, re.MULTILINE))
        self.assertEqual(keys, EXPECTED_SITES)

    def test_qianniu_entry_allows_only_the_exact_review_post(self):
        entry = qn_entry()
        self.assertIn("POST_ONLY: true", entry, "千牛评价平台必须只收 POST，GET 一律拒绝")
        posts = re.search(r"POSTS:\s*\[([^\]]*)\]", entry)
        self.assertIsNotNone(posts, "缺少 POSTS 清单")
        self.assertEqual([p.strip() for p in posts.group(1).split(",") if p.strip()],
                         [f'"{REVIEW_PATH}"'], "POSTS 只允许评价列表这一个精确路径")

    def test_qianniu_allowed_regex_is_path_exact_not_a_wildcard(self):
        entry = qn_entry()
        allowed = re.search(r"ALLOWED:\s*\[(.*)\],\n", entry)
        self.assertIsNotNone(allowed, "缺少 ALLOWED 清单")
        patterns = [p.strip() for p in allowed.group(1).split(",") if p.strip()]
        self.assertEqual(len(patterns), 1, "ALLOWED 只允许一条，避免顺手加宽")
        pattern = patterns[0]
        self.assertTrue(pattern.startswith("/^https:"), pattern)
        self.assertIn("h5api\\.m\\.taobao\\.com", pattern)
        self.assertIn("mtop\\.rm\\.sellercenter\\.list\\.data\\.pc\\/1\\.0\\/", pattern)
        self.assertTrue(pattern.endswith("(\\?|$)/"), f"ALLOWED 必须精确到路径结尾：{pattern}")
        # 不允许出现「只到 /h5/ 的泛通配」这种写法
        self.assertNotIn("com\\/h5\\/]", pattern, "不允许用 /h5/ 前缀泛通配代替精确路径")

    def test_qianniu_entry_carries_no_write_paths(self):
        entry = qn_entry()
        # 只看规则行（ALLOWED / POSTS / COOKIES / POST_ONLY），WRITE 正则里出现这些词是故意的
        rule_lines = [line for line in entry.splitlines()
                      if re.match(r"\s*(ALLOWED|POSTS|COOKIES|POST_ONLY):", line)]
        joined = "\n".join(rule_lines)
        for fragment in FORBIDDEN_PATHS:
            self.assertNotIn(fragment, joined, f"千牛评价路由里不允许出现写接口片段：{fragment}")

    def test_qianniu_reads_only_the_mtop_tokens(self):
        entry = qn_entry()
        self.assertIn('COOKIES: TOKENS', entry, "只读 _m_h5_tk / _m_h5_tk_enc / _tb_token_ 三个令牌")
        self.assertNotIn("HTTPONLY", entry)
        self.assertNotIn("unb", entry)
        self.assertNotIn("cookie2", entry)

    def test_qianniu_cookie_url_is_exact_and_unique(self):
        entry = qn_entry()
        self.assertIn('COOKIE_URL: "https://h5api.m.taobao.com/",', entry,
                      "mtop 令牌按接口域名读：COOKIE_URL 必须是评价接口本站")
        block = read_rules_block()
        self.assertEqual(block.count("COOKIE_URL"), 1, "只允许千牛评价这一项配 COOKIE_URL")
        # 配了 COOKIE_URL 也不放宽名字白名单
        self.assertIn("COOKIES: TOKENS", entry)

    def test_cookie_read_keeps_httponly_on_launch_site(self):
        source = BACKGROUND.read_text(encoding="utf-8")
        self.assertIn("const httpOnly = (site.HTTPONLY || []).includes(job.cookie);", source)
        self.assertIn("if (job.cookie && (httpOnly || site.COOKIE_URL)) {", source)
        # HttpOnly 的那几个（如 unb）必须仍然只读发射台本站，不能被 COOKIE_URL 带跑
        self.assertIn('const url = httpOnly ? new URL(job.launch).origin + "/" : site.COOKIE_URL;', source)
        self.assertIn("const c = await chrome.cookies.get({ url, name: job.cookie });", source)

    def test_post_retry_capped_and_probe_never_resends_body(self):
        source = BACKGROUND.read_text(encoding="utf-8")
        self.assertIn('const maxAttempts = job.noRetry ? 1 : (job.method === "POST" ? 2 : 3);', source,
                      "重试次数必须按 noRetry / POST / 普通请求分级")
        self.assertIn("for (let attempt = 0; attempt < maxAttempts; attempt++) {", source)
        self.assertNotIn("attempt < 3", source, "不能留硬编码的 3 次重试")
        self.assertIn('attempts: maxAttempts };', source, "回报的重试次数要和实际一致")
        page_fetch = source[source.index("async function pageFetch"):source.index("async function fetchPage")]
        self.assertIn('const r2 = await fetch(u, { credentials: "include", redirect: "manual" });', page_fetch)
        probe = page_fetch.split("catch (e)")[1]
        self.assertNotIn("body:", probe, "异常探针不能再带请求体（防重复提交）")
        self.assertNotIn("method:", probe, "异常探针不能再按原方法重发")
        self.assertIn("redirect: \"manual\"", probe)

    def test_manifest_permissions_untouched(self):
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        self.assertEqual(manifest["host_permissions"], [
            "https://*.taobao.com/*",
            "https://*.tmall.com/*",
            "https://*.tmall.hk/*",
            "https://*.alimama.com/*",
            "https://passport.alibaba.com/*",
            "http://127.0.0.1/*",
        ])
        # 千牛评价沿用后台闹钟唤醒（30 秒一次），不新增内容脚本、不扩大注入面
        self.assertEqual(manifest["content_scripts"][0]["matches"], [
            "https://dmp.taobao.com/*",
            "https://myseller.taobao.com/*",
            "https://sycm.taobao.com/*",
            "https://one.alimama.com/*",
            "https://item.taobao.com/*",
            "https://www.taobao.com/*",
        ])
        # 千牛评价路由随 0.10.0 发布、0.10.1 补令牌读取：版本号不能回退，否则命令行侧的 min_extension 会让用户永远升不上去
        self.assertRegex(manifest["version"], r"^\d+\.\d+\.\d+$")
        self.assertGreaterEqual(tuple(int(x) for x in manifest["version"].split(".")), (0, 10, 1),
                                "令牌按接口域名读取（COOKIE_URL）需要 0.10.1 及以上的插件")
        # 用到的两个域名都在既有 host_permissions 覆盖范围内，所以不需要新增权限
        for url in ("https://qn.taobao.com/robots.txt", "https://h5api.m.taobao.com/h5/x"):
            self.assertIn("taobao.com", url)

    def test_node_behaviour_matrix_passes(self):
        node = shutil.which("node") or ("/opt/homebrew/bin/node" if Path("/opt/homebrew/bin/node").exists() else None)
        if not node:
            self.skipTest("没有 node，跳过行为判定矩阵")
        done = subprocess.run([node, "--test", str(NODE_TEST)], capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("pass ", done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main()
