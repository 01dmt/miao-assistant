#!/bin/zsh
# 喵助理独立 QA 回归启动器（归档位置：仓库根 qa/）
# 用法：./qa/run.sh <标签> [all|scheduler|reports|pagination]
# 解释器可用 PYTHON_BIN / NODE_BIN 覆写；未设置时先探测 Homebrew，再回退 PATH。
set -eu
qa_dir=${0:A:h}
repo_dir=${qa_dir:h}
host_home=${HOME:A}
cd "$repo_dir"
export LC_ALL=C
label=${1-}
selection=${2-all}
if (( $# < 1 || $# > 2 )) || [[ ! "$label" =~ '^[A-Za-z0-9_-][A-Za-z0-9._-]*$' || \
    "$selection" != (all|scheduler|reports|pagination) ]]; then
  print -u2 '用法：./qa/run.sh <标签（ASCII 字母、数字、.、_、-，且不能以 . 开头）> [all|scheduler|reports|pagination]'
  exit 64
fi

qa_python=${PYTHON_BIN:-}
if [[ -z "$qa_python" ]]; then
  if [[ -x /opt/homebrew/bin/python3.12 ]]; then
    qa_python=/opt/homebrew/bin/python3.12
  else
    qa_python=$(command -v python3.12 || command -v python3 || true)
  fi
fi
if [[ -z "$qa_python" ]]; then
  print -u2 '找不到 Python 3.12+：请设置 PYTHON_BIN，或安装 Homebrew python3.12'
  exit 69
fi

qa_node=${NODE_BIN:-}
if [[ -z "$qa_node" ]]; then
  if [[ -x /opt/homebrew/bin/node ]]; then
    qa_node=/opt/homebrew/bin/node
  else
    qa_node=$(command -v node || true)
  fi
fi
if [[ -z "$qa_node" ]]; then
  print -u2 '找不到 node：请设置 NODE_BIN，或安装 Node'
  exit 69
fi

sha=$(git rev-parse HEAD)
out="$qa_dir/evidence/$label-$sha-$(date +%Y%m%dT%H%M%S)"
mkdir -p "$qa_dir/evidence"
mkdir -p "$out"/{home,tmp,empty-sycm,empty-alimama,config}
git status --porcelain --untracked-files=no > "$out/tracked-status.txt"
printf '%s\n' "$sha" > "$out/sha.txt"
shasum -a 256 miao/*.py web/{app.js,index.html} > "$out/source-sha256.txt"
printf 'Evidence: %s\n' "$out"
/usr/bin/env -i PATH=/usr/bin:/bin HOME="$out/home" CFFIXED_USER_HOME="$out/home" TMPDIR="$out/tmp" \
  XDG_CONFIG_HOME="$out/config" XDG_CACHE_HOME="$out/tmp" TZ=Asia/Shanghai \
  MIAO_DB="$out/unused-default.sqlite" MIAO_SYCM_ROOT="$out/empty-sycm" \
  MIAO_ALIMAMA_ROOT="$out/empty-alimama" PYTHONDONTWRITEBYTECODE=1 \
  PYTHONNOUSERSITE=1 PYTHONPATH="$repo_dir" QA_NODE="$qa_node" QA_HOST_HOME="$host_home" \
  /usr/bin/sandbox-exec -f "$qa_dir/loopback.sb" -D "QA_REPO=$repo_dir" -D "QA_HOST_HOME=$host_home" \
  "$qa_python" "$qa_dir/regression.py" "$out" "$selection" |& tee "$out/run.log"
exit ${pipestatus[1]}
