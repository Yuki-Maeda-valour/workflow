#!/bin/bash
# probe.sh <形の測りの秒(1 組)> <比較の繰り返しの秒> : 2 回送る件だけを繰り返す
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd); O=$RUNNER_TEMP/probe-out; mkdir -p "$O"; B=$RUNNER_TEMP/bin/publish_guard_contract; P=$(python3 -c 'import sys;print(sys.executable)')
export PYTHONDONTWRITEBYTECODE=1
# 1. 形の測り。50 = 比較器と同じ間隔。ほかは書く時点を広く探す
for s in rust old; do for k in "50 50 50" "wide 1 60" "far 60 200"; do set -- "$1" "$2"; read -r n lo hi <<<"$k"
  for w in 0 1 2 3; do g=$(python3 -c "import random; random.seed('$s$n$w'); print(','.join(f'{random.uniform($lo,$hi):.3f}' for _ in range(500)))")
    python3 -B "$here/rust-forms.py" "$B" "$P" "$O/form-$s-$n-$w.jsonl" "$1" "$g" $s 2> "$O/form-$s-$n-$w.err" & done; wait
  cat "$O"/form-$s-$n-*.err; python3 -B "$here/rust-forms-sum.py" "$O/form-$s-$n-*.jsonl" > "$O/form-$s-$n.txt" 2>&1; echo "== $s $n"; head -2 "$O/form-$s-$n.txt"; done; done
grep -q "ふつう" "$O/form-rust-50.txt" && grep -q "ふつう" "$O/form-old-50.txt" || { echo "測り方の誤り: ふつうの形が無い"; exit 1; }
# 2. 比較器の run_case の繰り返し。3 本は sigint-child-group2、1 本は親だけへ 2 回送る 4 件
for w in 1 2 3; do python3 -B "$here/loop.py" "$B" "$P" "$2" "$O/loop-$w.jsonl" sigint-child-group2 2>&1 & done
python3 -B "$here/loop.py" "$B" "$P" "$2" "$O/loop-4.jsonl" sigint-git-rev-parse-twice sigint-git-cat-file-twice sigint-gh-create-twice sigint-gh-api-twice 2>&1 & wait
python3 -B "$here/loop-sum.py" "$O/loop-*.jsonl" | tee "$O/loop.txt"
