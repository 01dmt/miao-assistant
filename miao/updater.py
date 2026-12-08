"""喵助理零依赖自动更新模块（支持 Windows / macOS，免装 Git）。

工作方式：
1. 检查 GitHub 公开仓库的 `version.json`（直连失败时自动回退国内加速镜像）。
2. 下载分支 ZIP 压缩包，校验结构与路径安全后覆盖代码文件，
   严格跳过 `data/`、日志、数据库与本地配置，确保用户数据零损失。
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import threading
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import zipfile

from .config import ROOT

VERSION_FILE = "version.json"
LOCAL_OVERRIDE_REL = Path("data") / "update_config.json"
COMPONENTS_REV_REL = Path("data") / ".components_rev"

DEFAULT_MIRRORS = [
    "https://ghfast.top/",
    "https://gh-proxy.com/",
]

# 本地用户数据与运行产物，更新时绝对不触碰
PROTECTED_TOP_NAMES = {
    "data",
    "reports",
    ".runtime",
    ".git",
    ".venv",
    "venv",
    ".tasks",
    "__pycache__",
    ".DS_Store",
}

PROTECTED_SUFFIXES = (
    ".db",
    ".sqlite",
    ".sqlite3",
    ".sqlite3-wal",
    ".sqlite3-shm",
    ".pyc",
    ".log",
)

_APPLY_LOCK = threading.Lock()


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def parse_version(raw: str | None) -> tuple[int, ...]:
    if not raw:
        return (0,)
    nums = re.findall(r"\d+", str(raw))
    return tuple(int(n) for n in nums) if nums else (0,)


def is_newer_version(remote: str | None, local: str | None) -> bool:
    r = parse_version(remote)
    l = parse_version(local)
    max_len = max(len(r), len(l))
    return (r + (0,) * (max_len - len(r))) > (l + (0,) * (max_len - len(l)))


def load_local_version(root: Path = ROOT) -> dict[str, Any]:
    path = root / VERSION_FILE
    data: dict[str, Any] = {
        "version": "0.0.0",
        "released_at": "",
        "notes": "",
        "repo": "",
        "branch": "main",
        "mirrors": list(DEFAULT_MIRRORS),
    }
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data.update(loaded)
        except Exception:
            pass

    # 可选本地覆盖配置（位于 gitignored 的 data/update_config.json）
    override_path = root / LOCAL_OVERRIDE_REL
    if override_path.is_file():
        try:
            ov = json.loads(override_path.read_text(encoding="utf-8"))
            if isinstance(ov, dict):
                for key in ("repo", "branch", "mirrors", "version_url", "zip_url"):
                    if key in ov and ov[key] is not None:
                        data[key] = ov[key]
        except Exception:
            pass

    env_repo = os.environ.get("MIAO_UPDATE_REPO", "").strip()
    if env_repo:
        data["repo"] = env_repo
    env_branch = os.environ.get("MIAO_UPDATE_BRANCH", "").strip()
    if env_branch:
        data["branch"] = env_branch

    data["repo"] = str(data.get("repo") or "").strip().strip("/")
    data["branch"] = str(data.get("branch") or "main").strip() or "main"
    if not isinstance(data.get("mirrors"), list):
        data["mirrors"] = list(DEFAULT_MIRRORS)
    return data


def _build_candidate_urls(direct_url: str, mirrors: list[str]) -> list[tuple[str, str]]:
    urls: list[tuple[str, str]] = [("direct", direct_url)]
    for m in mirrors:
        prefix = str(m or "").strip()
        if not prefix:
            continue
        if not prefix.endswith("/"):
            prefix += "/"
        urls.append((prefix.rstrip("/"), f"{prefix}{direct_url}"))
    return urls


def _fetch_bytes(url: str, timeout: float = 10.0) -> bytes:
    req = Request(
        url,
        headers={
            "User-Agent": "miao-assistant-updater/1.0",
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
        },
    )
    with urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _fetch_with_fallback(
    candidates: list[tuple[str, str]],
    timeout: float = 10.0,
) -> tuple[str, bytes]:
    errors: list[str] = []
    for label, url in candidates:
        try:
            return label, _fetch_bytes(url, timeout=timeout)
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            errors.append(f"{label}: {exc}")
    raise RuntimeError("所有更新源均连接失败：" + " | ".join(errors))


def check_update(root: Path = ROOT, timeout: float = 8.0) -> dict[str, Any]:
    local = load_local_version(root)
    repo = local["repo"]
    branch = local["branch"]
    custom_version_url = str(local.get("version_url") or "").strip()

    res: dict[str, Any] = {
        "configured": bool(repo or custom_version_url),
        "has_update": False,
        "local_version": str(local.get("version") or "0.0.0"),
        "local_released_at": str(local.get("released_at") or ""),
        "remote_version": None,
        "released_at": "",
        "notes": "",
        "repo": repo,
        "branch": branch,
        "source_used": None,
        "checked_at": _now_iso(),
        "error": None,
    }

    if not res["configured"]:
        res["error"] = "尚未配置 GitHub 仓库地址（请在 version.json 中填写 repo）"
        return res

    bust = int(time.time())
    if custom_version_url:
        sep = "&" if "?" in custom_version_url else "?"
        candidates = [("custom", f"{custom_version_url}{sep}t={bust}")]
    else:
        direct_url = f"https://raw.githubusercontent.com/{repo}/{branch}/{VERSION_FILE}?t={bust}"
        candidates = _build_candidate_urls(direct_url, local.get("mirrors", []))

    try:
        source_used, raw = _fetch_with_fallback(candidates, timeout=timeout)
        remote = json.loads(raw.decode("utf-8"))
        if not isinstance(remote, dict) or not remote.get("version"):
            raise ValueError("远程 version.json 格式无效（缺少 version 字段）")
    except Exception as exc:
        res["error"] = str(exc)
        return res

    remote_ver = str(remote.get("version")).strip()
    res.update(
        {
            "remote_version": remote_ver,
            "released_at": str(remote.get("released_at") or ""),
            "notes": str(remote.get("notes") or ""),
            "source_used": source_used,
            "has_update": is_newer_version(remote_ver, res["local_version"]),
        }
    )
    return res


def _is_protected_relpath(rel: Path) -> bool:
    parts = rel.parts
    if not parts:
        return True
    if parts[0] in PROTECTED_TOP_NAMES:
        return True
    if any(p in {"__pycache__", ".git"} for p in parts):
        return True
    name = parts[-1]
    if name.startswith("._"):
        return True
    lower = name.lower()
    if any(lower.endswith(suf) for suf in PROTECTED_SUFFIXES):
        return True
    return False


def _copy_tree_safe(src_root: Path, dst_root: Path) -> int:
    dst_resolved = dst_root.resolve()
    updated_count = 0

    for src_path in src_root.rglob("*"):
        if src_path.is_dir() or src_path.is_symlink():
            continue
        rel = src_path.relative_to(src_root)
        if _is_protected_relpath(rel):
            continue

        target = (dst_resolved / rel).resolve()
        if dst_resolved not in target.parents and target != dst_resolved:
            raise ValueError(f"检测到非法路径，已中止更新：{rel}")

        target.parent.mkdir(parents=True, exist_ok=True)
        new_bytes = src_path.read_bytes()
        changed = True
        if target.is_file():
            try:
                if target.read_bytes() == new_bytes:
                    changed = False
            except OSError:
                changed = True

        if changed:
            tmp_target = target.with_name(target.name + ".updating")
            tmp_target.write_bytes(new_bytes)
            try:
                if os.name != "nt" and rel.suffix == ".sh":
                    tmp_target.chmod(tmp_target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
                os.replace(tmp_target, target)
            finally:
                if tmp_target.exists():
                    try:
                        tmp_target.unlink()
                    except OSError:
                        pass
            updated_count += 1

    return updated_count


def _read_installed_components_rev(root: Path, local_version: dict[str, Any]) -> str:
    marker = root / COMPONENTS_REV_REL
    if marker.is_file():
        try:
            val = marker.read_text(encoding="utf-8").strip()
            if val:
                return val
        except OSError:
            pass
    return str(local_version.get("components_rev") or "").strip()


def _write_installed_components_rev(root: Path, rev: str) -> None:
    if not rev:
        return
    marker = root / COMPONENTS_REV_REL
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(rev + "\n", encoding="utf-8")
    except OSError:
        pass


def _sync_sibling_components(
    root: Path,
    components_zip_url: str,
    mirrors: list[str],
    *,
    timeout: float = 90.0,
) -> dict[str, Any]:
    """Download and safely update sibling sycm-cli / alimama / bundled site-packages (portable/Docker only)."""
    parent = root.resolve().parent
    sycm_dst = parent / "sycm-cli"
    alimama_dst = parent / "alimama"
    site_pkgs_dst = parent / "runtime" / "python" / "Lib" / "site-packages"

    can_update_sycm = sycm_dst.is_dir() and not (sycm_dst / ".git").exists()
    can_update_alimama = alimama_dst.is_dir() and not (alimama_dst / ".git").exists()
    can_update_pkgs = site_pkgs_dst.is_dir()
    if not (can_update_sycm or can_update_alimama or can_update_pkgs):
        return {"skipped": True, "updated_files": 0, "targets": []}

    sep = "&" if "?" in components_zip_url else "?"
    bust_url = f"{components_zip_url}{sep}t={int(time.time())}"
    candidates = _build_candidate_urls(bust_url, mirrors)
    source_used, zip_bytes = _fetch_with_fallback(candidates, timeout=timeout)

    updated_total = 0
    targets_updated: list[str] = []
    with tempfile.TemporaryDirectory(prefix="miao-comp-") as tmp_dir:
        tmp_path = Path(tmp_dir)
        zip_file = tmp_path / "components.zip"
        zip_file.write_bytes(zip_bytes)
        if not zipfile.is_zipfile(zip_file):
            raise ValueError("下载的组件更新包不是有效的 ZIP 文件")

        extract_dir = tmp_path / "extracted"
        extract_dir.mkdir()
        with zipfile.ZipFile(zip_file, "r") as zf:
            for member in zf.infolist():
                m_path = Path(member.filename)
                if m_path.is_absolute() or ".." in m_path.parts:
                    raise ValueError(f"组件更新包包含非法路径：{member.filename}")
            zf.extractall(extract_dir)

        top_entries = [p for p in extract_dir.iterdir() if p.name != "__MACOSX"]
        if len(top_entries) == 1 and top_entries[0].is_dir() and not any(
            (extract_dir / name).is_dir() for name in ("sycm-cli", "alimama", "runtime-packages")
        ):
            comp_root = top_entries[0]
        else:
            comp_root = extract_dir

        if can_update_sycm and (comp_root / "sycm-cli").is_dir():
            n = _copy_tree_safe(comp_root / "sycm-cli", sycm_dst)
            updated_total += n
            targets_updated.append(f"sycm-cli({n})")
        if can_update_alimama and (comp_root / "alimama").is_dir():
            n = _copy_tree_safe(comp_root / "alimama", alimama_dst)
            updated_total += n
            targets_updated.append(f"alimama({n})")
        if can_update_pkgs and (comp_root / "runtime-packages").is_dir():
            n = _copy_tree_safe(comp_root / "runtime-packages", site_pkgs_dst)
            updated_total += n
            targets_updated.append(f"runtime-packages({n})")

    return {
        "skipped": False,
        "updated_files": updated_total,
        "targets": targets_updated,
        "source_used": source_used,
    }


def apply_update(root: Path = ROOT, timeout: float = 60.0) -> dict[str, Any]:
    if not _APPLY_LOCK.acquire(blocking=False):
        return {"ok": False, "error": "已有更新任务正在进行中，请稍候..."}

    try:
        local = load_local_version(root)
        prev_comp_rev = _read_installed_components_rev(root, local)
        repo = local["repo"]
        branch = local["branch"]
        custom_zip_url = str(local.get("zip_url") or "").strip()

        if not repo and not custom_zip_url:
            return {
                "ok": False,
                "error": "尚未配置 GitHub 仓库地址（请在 version.json 中填写 repo）",
            }

        if custom_zip_url:
            candidates = [("custom", custom_zip_url)]
        else:
            bust = int(time.time())
            direct_zip = f"https://github.com/{repo}/archive/refs/heads/{branch}.zip?t={bust}"
            candidates = _build_candidate_urls(direct_zip, local.get("mirrors", []))

        source_used, zip_bytes = _fetch_with_fallback(candidates, timeout=timeout)

        with tempfile.TemporaryDirectory(prefix="miao-update-") as tmp_dir:
            tmp_path = Path(tmp_dir)
            zip_file = tmp_path / "update.zip"
            zip_file.write_bytes(zip_bytes)

            if not zipfile.is_zipfile(zip_file):
                raise ValueError("下载的更新包不是有效的 ZIP 文件")

            extract_dir = tmp_path / "extracted"
            extract_dir.mkdir()
            with zipfile.ZipFile(zip_file, "r") as zf:
                for member in zf.infolist():
                    m_path = Path(member.filename)
                    if m_path.is_absolute() or ".." in m_path.parts:
                        raise ValueError(f"更新包包含非法路径：{member.filename}")
                zf.extractall(extract_dir)

            top_entries = [p for p in extract_dir.iterdir() if p.name != "__MACOSX"]
            if len(top_entries) == 1 and top_entries[0].is_dir():
                src_root = top_entries[0]
            else:
                src_root = extract_dir

            if not (src_root / "miao" / "server.py").is_file():
                raise ValueError("更新包结构异常（缺少 miao/server.py），已中止覆盖")

            updated_files = _copy_tree_safe(src_root, root)

        new_local = load_local_version(root)
        new_comp_rev = str(new_local.get("components_rev") or "").strip()
        comp_zip_url = str(new_local.get("components_zip_url") or "").strip()
        components_updated = 0
        components_targets: list[str] = []
        components_warning = ""
        if new_comp_rev and comp_zip_url and new_comp_rev != prev_comp_rev:
            try:
                comp_res = _sync_sibling_components(
                    root, comp_zip_url, new_local.get("mirrors", []), timeout=max(timeout, 90.0)
                )
                components_updated = int(comp_res.get("updated_files") or 0)
                components_targets = list(comp_res.get("targets") or [])
                _write_installed_components_rev(root, new_comp_rev)
            except Exception as exc:
                components_warning = f"主程序已更新，但底层组件同步失败（下次更新将自动重试）：{exc}"
        elif new_comp_rev:
            _write_installed_components_rev(root, new_comp_rev)

        return {
            "ok": True,
            "from_version": str(local.get("version") or "0.0.0"),
            "to_version": str(new_local.get("version") or local.get("version") or "0.0.0"),
            "notes": str(new_local.get("notes") or ""),
            "updated_files": updated_files + components_updated,
            "components_updated": components_updated,
            "components_targets": components_targets,
            "components_warning": components_warning,
            "source_used": source_used,
            "restart_required": True,
            "updated_at": _now_iso(),
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    finally:
        _APPLY_LOCK.release()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="检查或应用喵助理代码更新。")
    parser.add_argument("action", choices=["check", "apply"], help="check=检查新版本，apply=下载并更新")
    parser.add_argument("--json", action="store_true", dest="as_json", help="以 JSON 格式输出结果")
    args = parser.parse_args(argv)

    if args.action == "check":
        res = check_update()
        if args.as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        elif not res["configured"]:
            print(res["error"])
        elif res["error"]:
            print(f"检查更新失败：{res['error']}")
            return 1
        elif res["has_update"]:
            print(f"发现新版本：v{res['remote_version']}（当前 v{res['local_version']}）")
            if res["notes"]:
                print(f"更新说明：{res['notes']}")
        else:
            print(f"已是最新版本：v{res['local_version']}")
        return 0

    res = apply_update()
    if args.as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif res.get("ok"):
        print(f"更新成功：v{res['from_version']} -> v{res['to_version']}（更新了 {res['updated_files']} 个文件）")
    else:
        print(f"更新失败：{res.get('error')}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
