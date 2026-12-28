#!/usr/bin/env bash
# 配布済みの implement-guard.sh の bounded_config_stdout と stat_size を、字面のまま取り出して繰り返す。引数: <implement-guard.sh> <作業フォルダ> <秒>
set -u
src=$1 dir=$2 end=$((SECONDS + $3)); mkdir -p "$dir"
for f in stat_size bounded_config_stdout; do awk -v n="$f" 'index($0, n "()") == 1 {p=1} p {print} p && (/^}/ || /}[ ]*(#.*)?$/ && NR == start) {exit} index($0, n "()") == 1 && /}[ ]*(#.*)?$/ {exit}' "$src"; done > "$dir/fn.sh"
. "$dir/fn.sh"
WORK=$dir TOP=$dir/repo CONFIG_PARSE_SEQ=0 GIT_PRE=(--no-pager) BOUNDED_SIZE=
git init -q "$TOP"; git -C "$TOP" config --null --show-origin --name-only --includes --list > "$dir/want"
if stat -c %s . >/dev/null 2>&1; then STAT_FLAVOR=gnu; else STAT_FLAVOR=bsd; fi
[ -z "${FAKE_GIT:-}" ] || { PATH="$FAKE_GIT:$PATH"; git > "$dir/want"; }
n=0 bad=0; PS4="+\${LINENO}: "
while [ $SECONDS -lt $end ]; do
  n=$((n + 1)); CONFIG_PARSE_SEQ=$n; echo $n > "$dir/round"
  exec 2>"$dir/trace"; set -x
  bounded_config_stdout "$dir/out" $((200 * 1024 * 1024)) effective config --null --show-origin --name-only --includes --list; rc=$?
  { set +x; } 2>/dev/null
  { [ $rc = 0 ] && cmp -s "$dir/out" "$dir/want"; } || { bad=$((bad + 1)); [ $bad -gt 5 ] || echo "${LABEL:-} 失敗 ${n} 回目 rc=${rc} 大きさ $(stat_size "$dir/out") 期待 $(stat_size "$dir/want")"; [ $bad -gt 1 ] || sed "s/^/  | /" "$dir/trace"; }
done
echo "${LABEL:-} BOUNDED ${n} 回 失敗 ${bad} 回(bash ${BASH_VERSION} dd $(command -v dd))"
