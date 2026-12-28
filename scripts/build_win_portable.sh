#!/usr/bin/env bash
# 在 Mac 上交叉打包 Windows 全绿色免安装 ZIP（内置 Python 3.12 嵌入式版 + 预装全部 Windows 依赖，解压双击即用）
# 用法: ./scripts/build_win_portable.sh [输出目录，默认 /Users/liman/Developer]
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PARENT="${MIAO_PARENT_DIR:-$(cd "$ROOT/.." && pwd)}"
ALIMAMA_SRC="${MIAO_ALIMAMA_ROOT:-$ROOT/vendor/alimama}"
SYCM_SRC="${MIAO_SYCM_ROOT:-$ROOT/vendor/sycm-cli}"
if [[ ! -d "$ALIMAMA_SRC" || ! -d "$SYCM_SRC" ]]; then
  if [[ -d "$PARENT/alimama" && -d "$PARENT/sycm-cli" ]]; then
    ALIMAMA_SRC="$PARENT/alimama"
    SYCM_SRC="$PARENT/sycm-cli"
  elif [[ -d "/Users/liman/Developer/alimama" && -d "/Users/liman/Developer/sycm-cli" ]]; then
    ALIMAMA_SRC="/Users/liman/Developer/alimama"
    SYCM_SRC="/Users/liman/Developer/sycm-cli"
  fi
fi
OUT_DIR="${1:-$PARENT}"

PY_VER="3.12.8"
PY_EMBED_URL="https://www.python.org/ftp/python/${PY_VER}/python-${PY_VER}-embed-amd64.zip"
PY_EMBED_MIRROR="https://registry.npmmirror.com/-/binary/python/${PY_VER}/python-${PY_VER}-embed-amd64.zip"

VERSION="$(python3 -c "import json; print(json.load(open('$ROOT/version.json'))['version'])")"
BUNDLE_NAME="miao-assistant-win-v${VERSION}"
STAGE="$(mktemp -d /tmp/miao-win-build.XXXXXX)"
trap 'rm -rf "$STAGE"' EXIT

PKG="$STAGE/$BUNDLE_NAME"
mkdir -p "$PKG/runtime/python/Lib/site-packages" "$PKG/miao-assistant" "$PKG/alimama" "$PKG/sycm-cli"

echo "1/5 下载 Windows Python ${PY_VER} 嵌入式绿色运行环境..."
CACHE_DIR="$ROOT/.cache"
mkdir -p "$CACHE_DIR"
EMBED_ZIP="$CACHE_DIR/python-${PY_VER}-embed-amd64.zip"
if [[ ! -f "$EMBED_ZIP" ]]; then
  curl -fL --retry 2 "$PY_EMBED_MIRROR" -o "$EMBED_ZIP" || curl -fL --retry 2 "$PY_EMBED_URL" -o "$EMBED_ZIP"
fi
unzip -q "$EMBED_ZIP" -d "$PKG/runtime/python"

# Enable site-packages in python312._pth, and add sitecustomize.py so embedded Python
# honors PYTHONPATH and cwd (embedded Python ignores PYTHONPATH by default!).
PTH_FILE="$(ls "$PKG/runtime/python"/python*._pth | head -n 1)"
cat > "$PTH_FILE" <<'EOF'
python312.zip
.
Lib\site-packages
..\..\miao-assistant
import site
EOF

cat > "$PKG/runtime/python/Lib/site-packages/sitecustomize.py" <<'EOF'
import os
import sys

_cwd = os.getcwd()
if _cwd and _cwd not in sys.path:
    sys.path.insert(0, _cwd)

_pypath = os.environ.get("PYTHONPATH", "")
if _pypath:
    for _p in reversed(_pypath.split(os.pathsep)):
        _p = _p.strip()
        if _p and _p not in sys.path:
            sys.path.insert(0, _p)
EOF

echo "2/5 下载 Windows (win_amd64 / cp312) 预编译依赖包..."
WHEELS_DIR="$STAGE/win_wheels_cp312"
mkdir -p "$WHEELS_DIR"
python3 -m pip download \
  --only-binary=:all: \
  --platform win_amd64 \
  --python-version 312 \
  --implementation cp \
  -i https://pypi.tuna.tsinghua.edu.cn/simple \
  -d "$WHEELS_DIR" \
  "browser-cookie3>=0.20" "curl-cffi>=0.7" "websocket-client>=1.8" "mcp~=2.3" "openpyxl>=3.1" "xlrd>=2.0,<3" "Pillow>=10.0" "jinja2>=3.1"

for whl in "$WHEELS_DIR"/*.whl; do
  unzip -qo "$whl" -d "$PKG/runtime/python/Lib/site-packages"
done
# Remove dist-info clutter? Keep dist-info so importlib.metadata works!

echo "3/5 复制纯净代码（不含任何个人 data/ 数据与日志）..."
rsync -a --exclude='.git' --exclude='data' --exclude='.cache' --exclude='vendor' --exclude='__pycache__' --exclude='*.pyc' --exclude='.DS_Store' \
  "$ROOT/" "$PKG/miao-assistant/"
rsync -a --exclude='.git' --exclude='data' --exclude='.runtime' --exclude='.python-packages' --exclude='reports' --exclude='__pycache__' --exclude='*.pyc' --exclude='.DS_Store' \
  "$ALIMAMA_SRC/" "$PKG/alimama/"
rsync -a --exclude='.git' --exclude='data' --exclude='.runtime' --exclude='.python-packages' --exclude='reports' --exclude='__pycache__' --exclude='*.pyc' --exclude='.DS_Store' \
  "$SYCM_SRC/" "$PKG/sycm-cli/"

# Patch alimama/sycm-cli tb.cmd so they also prefer bundled runtime\python\python.exe first
python3 - "$PKG/alimama/scripts/tb.cmd" "$PKG/sycm-cli/scripts/tb.cmd" <<'PY'
import sys
from pathlib import Path

snippet = (
    'for %%I in ("%SKILL_DIR%\\..") do set "BUNDLE_ROOT=%%~fI"\r\n'
    'if exist "%BUNDLE_ROOT%\\runtime\\python\\python.exe" (\r\n'
    '  "%BUNDLE_ROOT%\\runtime\\python\\python.exe" -X utf8 -W ignore::SyntaxWarning -m tb %*\r\n'
    '  exit /b !errorlevel!\r\n'
    ')\r\n'
)
for p_str in sys.argv[1:]:
    p = Path(p_str)
    if not p.is_file():
        continue
    raw = p.read_bytes().decode("utf-8", errors="ignore").replace("\r\n", "\n")
    marker = 'cd /d "%SKILL_DIR%"\n'
    if marker in raw and "BUNDLE_ROOT" not in raw:
        raw = raw.replace(marker, marker + snippet.replace("\r\n", "\n"), 1)
        p.write_bytes(raw.replace("\n", "\r\n").encode("utf-8"))
PY

echo "4/5 生成根目录一键启动脚本与使用说明..."
python3 - "$PKG" <<'PY'
import sys
from pathlib import Path

pkg = Path(sys.argv[1])
launcher = """@echo off
setlocal EnableExtensions
rem Miao Assistant portable launcher for Windows (zero-install)
set "BUNDLE_DIR=%~dp0"
set "PATH=%BUNDLE_DIR%runtime\\python;%BUNDLE_DIR%runtime\\python\\Scripts;%PATH%"
call "%BUNDLE_DIR%miao-assistant\\scripts\\miao.cmd" --open
if errorlevel 1 (
  echo.
  echo [Miao Assistant] Startup failed with exit code %errorlevel%.
  pause
)
"""
(pkg / "START_MIAO.cmd").write_bytes(launcher.replace("\r\n", "\n").replace("\n", "\r\n").encode("ascii"))

readme = """🐱 喵助理（Windows 绿色免安装版）使用说明

无需安装 Python、无需安装 Chrome（Windows 自带 Edge 即可），3 步上手：

1. 解压整个文件夹到任意位置（例如 D:\\miao-assistant\\），不要直接在压缩包里双击。
2. 双击「START_MIAO.cmd」，浏览器会自动打开 http://127.0.0.1:4320/ ，并自动弹出「新手图文教程」。
3. 按网页里的图文教程操作：
   - 在 Edge（edge://extensions）或 Chrome（chrome://extensions）打开开发人员模式，加载 alimama\\extension\\unpacked 插件；
   - 在同一个浏览器里登录万相台与生意参谋；
   - 在网页「设置」里可一键生成桌面猫猫图标、开启开机自启与防休眠保活；
   - 以后有新版时，网页顶部会自动提示「发现新版本」，点「一键更新」即可自动升级（不会覆盖本地数据）。
"""
(pkg / "README.txt").write_text(readme, encoding="utf-8-sig")
PY

echo "5/6 打包完整 Windows 绿色版 ZIP（使用 Python zipfile 写入标准 UTF-8 标志）..."
OUT_ZIP="$OUT_DIR/${BUNDLE_NAME}.zip"
rm -f "$OUT_ZIP"
python3 - "$STAGE" "$BUNDLE_NAME" "$OUT_ZIP" <<'PY'
import os
import sys
import zipfile
from pathlib import Path

stage = Path(sys.argv[1])
bundle_name = sys.argv[2]
out_zip = Path(sys.argv[3])
pkg = stage / bundle_name

with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
    for root, dirs, files in os.walk(pkg):
        dirs.sort()
        files.sort()
        for fname in files:
            fpath = Path(root) / fname
            arcname = fpath.relative_to(stage).as_posix()
            zf.write(fpath, arcname)
PY

echo "6/6 生成轻量组件热更包（sycm-cli + alimama + 新增纯 Python 依赖，供 UI 一键热更同步）..."
COMP_STAGE="$STAGE/components"
mkdir -p "$COMP_STAGE/runtime-packages"
rsync -a "$PKG/sycm-cli/" "$COMP_STAGE/sycm-cli/"
rsync -a "$PKG/alimama/" "$COMP_STAGE/alimama/"
for whl in "$WHEELS_DIR"/xlrd-*.whl "$WHEELS_DIR"/openpyxl-*.whl "$WHEELS_DIR"/et_xmlfile-*.whl "$WHEELS_DIR"/browser_cookie3-*.whl "$WHEELS_DIR"/websocket_client-*.whl; do
  if [[ -f "$whl" ]]; then
    unzip -qo "$whl" -d "$COMP_STAGE/runtime-packages"
  fi
done
OUT_COMP_ZIP="$OUT_DIR/miao-components-v${VERSION}.zip"
rm -f "$OUT_COMP_ZIP"
python3 - "$COMP_STAGE" "$OUT_COMP_ZIP" <<'PY'
import os
import sys
import zipfile
from pathlib import Path

comp_stage = Path(sys.argv[1])
out_zip = Path(sys.argv[2])

with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
    for root, dirs, files in os.walk(comp_stage):
        dirs.sort()
        files.sort()
        for fname in files:
            fpath = Path(root) / fname
            arcname = fpath.relative_to(comp_stage).as_posix()
            zf.write(fpath, arcname)
PY
ls -lh "$OUT_ZIP" "$OUT_COMP_ZIP"
echo "✅ 打包完成：$OUT_ZIP"
echo "✅ 热更组件包：$OUT_COMP_ZIP"
