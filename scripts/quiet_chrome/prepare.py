"""Build a quiet variant of an existing unpacked bridge, preserving its key."""
from pathlib import Path
import json
import re
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent


def replace_one(src, before, after):
    if src.count(before) != 1:
        raise ValueError("Unexpected bridge source. Check the installed version.")
    return src.replace(before, after)


def prepare(source: Path, dest: Path):
    manifest = json.loads((source / "manifest.json").read_text())
    version = manifest["version"]
    if version not in ("0.10.3", "0.10.9") or manifest["background"]["service_worker"] != "background.js":
        raise ValueError("Unsupported bridge")
    src = (source / "background.js").read_text()
    if "miaoWindowId" in src:
        raise ValueError("Already patched")
    # The page may only be created inactive. No foreground retry on failure.
    src, count = re.subn(
        r"  let t;\n  try \{\n    t = await chrome\.tabs\.create\(\{ url: launchUrl, active: false \}\);"
        r"\s+\} catch \(e\) \{[^{}]+t = await chrome\.tabs\.create\(\{ url: launchUrl, active: true \}\);\n  \}",
        "  const windowId = await miaoWindowId();\n"
        "  const t = await chrome.tabs.create({ url: launchUrl, active: false, windowId });",
        src,
    )
    if count != 1:
        raise ValueError("Unexpected launchTab implementation")
    src = replace_one(src, "const tab = await chrome.tabs.create({url: login, active: true});",
                      "const tab = await chrome.tabs.create({url: login, active: false, windowId: chrome.windows ? await miaoWindowId() : undefined});")
    if version == "0.10.9":
        # Keep all ownership, activation, origin and session checks downstream.
        src = replace_one(src, "// 页面后备只允许在“本资料已有 normal 窗口”里以非激活标签打开；绝不新建窗口或抢焦点。",
                          "// 本资料没有普通窗口时，按需提供最小化窗口。")
        src = replace_one(src, "  return null;\n}\n\nasync function waitCompetitorTab(",
                         "  try { return competitorNormalWindow(await api.get(await miaoWindowId())); }\n"
                         "  catch (_) { return null; }\n}\n\nasync function waitCompetitorTab(")
    # Short-lived CLI calls disconnect between requests. A minimized page
    # cannot be relied upon for the three-second foreground heartbeat.
    src = replace_one(src, "  } finally { running = false; if (!base) state.connected = false; }",
                      """  } finally {
    running = false;
    if (!base) {
      state.connected = false;
      if (state.lastJob && Date.now() - state.lastJob < 60000) setTimeout(loop, 2000);
    }
  }""")
    src += "\n" + (HERE / "quiet.js").read_text()
    shutil.copytree(source, dest)
    (dest / "background.js").write_text(src)
    shutil.copyfile(HERE / "miao-quiet.html", dest / "miao-quiet.html")
    subprocess.run(["node", "--check", str(dest / "background.js")], check=True)


if __name__ == "__main__":
    prepare(Path(sys.argv[1]), Path(sys.argv[2]))
