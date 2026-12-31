#!/usr/bin/env bash
# selftest(implement-guard-selftest.sh・diff-snapshot-selftest.sh)に、旧版の代わりに渡す小さなスクリプト(#626)。
# 受け取った引数を、そのまま共通の入口(launch.sh)へ渡す。旧版で動くか Rust で動くかは、DEV_WORKFLOW_ENGINE で決まる。
#
# 使い方(手元で 1 つの群だけを見るとき):
#   SELFTEST_VIA_COMMAND=implement-guard IMPLEMENT_GUARD=scripts/selftest-via-launch.sh \
#     bash plugins/dev-workflow/skills/do-task/scripts/implement-guard-selftest.sh --only B
#   SELFTEST_VIA_COMMAND=diff-snapshot DIFF_SNAPSHOT=scripts/selftest-via-launch.sh \
#     bash plugins/dev-workflow/skills/do-task/scripts/diff-snapshot-selftest.sh
#
# - 入口を経ると効かない確かめは、selftest-via-launch.tsv に置く。run-all.py が、落ちた行と一覧を完全一致で照らす。
# - このファイルを別の場所へコピーして使うケースがあるので、入口の場所は SELFTEST_VIA_LAUNCH で受け取れる(run-all.py が渡す)。
case "${SELFTEST_VIA_COMMAND-}" in
  implement-guard|diff-snapshot) ;;
  *) echo 'ERROR: SELFTEST_VIA_COMMAND は implement-guard か diff-snapshot にする' >&2; exit 99 ;;
esac
# 起動のときの PATH を試すケースがあるので、bash はこの bash 自身のパスで起動する。
exec "$BASH" "${SELFTEST_VIA_LAUNCH:-${BASH_SOURCE[0]%/*}/../plugins/dev-workflow/bin/dev-workflow/launch.sh}" \
  "$SELFTEST_VIA_COMMAND" "$@"
