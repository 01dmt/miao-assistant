"""Optional, local-only wakeup for explicitly mapped macOS Chrome profiles."""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import sys
import threading
import time

_BINARY = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
_CONFIG = Path.home() / "Library/Application Support/Miao Assistant/quiet-chrome.json"
_ROOT = Path.home() / "Library/Application Support/Google/Chrome"
_lock = threading.Lock()
_last: dict[str, float] = {}


def enabled(instance: str | None) -> bool:
    return (sys.platform == "darwin" and bool(instance and re.fullmatch("[0-9a-f]{8}", instance))
            and _CONFIG.is_file())


def wake(instance: str | None) -> None:
    """Start the existing profile without a startup window. Never guess a profile."""
    if not enabled(instance):
        return
    try:
        profiles = json.loads(_CONFIG.read_text(encoding="utf-8"))
        if not isinstance(profiles, dict):
            return
        profile = profiles.get(instance)
        if not isinstance(profile, str) or not re.fullmatch(r"Default|Profile [1-9][0-9]*", profile):
            return
        if not (_ROOT / profile / "Preferences").is_file() or not _BINARY.is_file():
            return
        with _lock:
            now = time.monotonic()
            if now - _last.get(profile, -60) < 5:
                return
            proc = subprocess.Popen(
                [str(_BINARY), "--no-startup-window", "--profile-directory=" + profile],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True, close_fds=True,
            )
            _last[profile] = now
            threading.Thread(target=proc.wait, daemon=True, name="chrome-wake").start()
    except (OSError, ValueError):
        # Existing bridge timeout/identity checks remain authoritative.
        return
