#!/bin/zsh
# 喵助理仓库自带测试（归档位置：仓库根 qa/）
# 用法：./qa/repo-tests.sh
# 解释器可用 PYTHON_BIN / NODE_BIN 覆写；未设置时先探测 Homebrew，再回退 PATH。
set -eu
qa_dir=${0:A:h}
repo_dir=${qa_dir:h}
host_home=${HOME:A}
cd "$repo_dir"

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
out="$qa_dir/evidence/repo-tests-$sha-$(date +%Y%m%dT%H%M%S)"
mkdir -p "$qa_dir/evidence" "$out"
printf 'Evidence: %s\n' "$out"
printf '%s\n' "$sha" > "$out/sha.txt"

run_suite() {
  local suite=$1
  shift
  local area="$out/$suite"
  mkdir -p "$area"/{home,tmp,config,empty-sycm,empty-alimama}
  local result=0
  /usr/bin/env -i PATH=/usr/bin:/bin HOME="$area/home" CFFIXED_USER_HOME="$area/home" \
    TMPDIR="$area/tmp" XDG_CONFIG_HOME="$area/config" XDG_CACHE_HOME="$area/tmp" TZ=Asia/Shanghai \
    MIAO_DB="$area/unused.sqlite" MIAO_SYCM_ROOT="$area/empty-sycm" \
    MIAO_ALIMAMA_ROOT="$area/empty-alimama" PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 \
    /usr/bin/sandbox-exec -f "$qa_dir/loopback.sb" -D "QA_REPO=$repo_dir" -D "QA_HOST_HOME=$host_home" "$@" \
    > "$area/test.log" 2>&1 || result=$?
  printf '%s\n' "$result" > "$area/exit.txt"
  tail -12 "$area/test.log"
  return "$result"
}

run_suite python "$qa_python" -B -m unittest discover -s tests -v &
python_pid=$!
run_suite node "$qa_node" --test tests/test_report_frontend.cjs tests/test_supplement_ui.cjs tests/test_market_rank_frontend.cjs &
node_pid=$!
rc=0
wait "$python_pid" || rc=1
wait "$node_pid" || rc=1
exit "$rc"
