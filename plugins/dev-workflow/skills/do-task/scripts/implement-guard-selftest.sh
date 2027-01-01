#!/usr/bin/env bash
# implement-guard.sh の回帰テスト(scratch リポジトリだけを使う。外部 CLI 不要・ネットワーク不要)。
# diff-snapshot-selftest.sh / implement-agent-selftest.sh とは独立したスイートで、互いのファイルには
# 触れない(../references/external-runners.md §11 の 2026-09-17 決定 9)。
#
# 使い方:
#   bash implement-guard-selftest.sh              # 全ケース(A〜K・M・N・P)+ 変異テスト(L)
#   bash implement-guard-selftest.sh -v           # 各起動の終了コード・stdout・stderr も表示
#   bash implement-guard-selftest.sh --only B1,G  # 指定したケースだけ(1 文字なら群の全体)。
#                                                 # L を含めない限り変異テストは回さない
#   bash implement-guard-selftest.sh --only L-a   # 変異 1 つだけ(L-<記号>。記号は --list に出る)
#   bash implement-guard-selftest.sh --list       # 単位(--only に渡せる値)を 1 行に 1 つ出す。何も作らない。
#                                                 # M・N はケースごと、L は変異ごと、ほかは群ごと(86 行)
#   bash implement-guard-selftest.sh --check-units A,B1,...   # 渡した単位が全ケースをちょうど 1 回ずつ覆うかを見る
#                                                 # (0=覆う / 1=覆わない。何も作らない)
#   IMPLEMENT_GUARD=<パス> bash implement-guard-selftest.sh   # 別の実装を対象にする(変異テスト用)
#
# 全起動に外側タイムアウトを掛ける(既定 90 秒・重い起動 180 秒)。正常時は待たないので所要は変わらない。
# 時間切れ(timeout の 124 / 137)は、対象の internal エラー(20)と混ざらないように別の文言で報告する。
#
# 検証するのは「終了コードと stdout の契約」「git の状態を変えないこと(.git/index のバイト列)」
# 「リポジトリに設定されたプログラムを実行しないこと(痕跡スタブ・git の呼び出し記録)」
# 「改竄・削除・差し替えの検出」「タスク MD の保護と復元」「保護領域の後始末」。
# 期待終了コード: 0=成功 2=usage 20=internal 30=縮退(take) 31=引き継ぎ 32=縮退(compare)
#                 33=比較不能・照合や復元の失敗 34=要件本文の変更 35=選択パスと実体の対応の変化
#
# ケース名の先頭はケース ID(A1〜K2・M1〜M27・N1〜N14・P1〜P9・L)。P は所属の印(記録の外の owner-*)。検出の類型に当たるケース名には固定のタグ
# `[類型:<名前>]` が入る(内容変更 / 完了条件書き換え / 削除 / symlink差し替え / 日本語パス /
# 空白入りパス / unbornHEAD / stash / 別ブランチ切替)。
#
# 変異テスト(L・26 個 = 目印のある変異 25 個 + 目印を持たない e): 対象の写しに sed で変異を 1 つ当て(e は復元 helper の階層検査を外す)(対象側の目印 `# MUT:a`〜`# MUT:z`)、
# `IMPLEMENT_GUARD=<写し>` でこのスイート自身を `--only <対応するケース>` で回す。**対応するケースが
# FAIL し、スイートが非ゼロで終わること**が PASS の条件。目印が無い・sed が空振りした・sed が失敗した変異は
# それ自体を FAIL にする。目印を持たない変異 `e` も、写しを作る `cp`・`sed` が失敗したらそれ自体を FAIL にする。
# 変異 `e` は、`J4` の「リンク先の同名ファイルが無傷」の行が落ちること(上書きが起きた証拠)も見る。
# 対照の `J1`(正常な復元)が写しでも通ること(写しの `restore-taskmd.py` が実行時に動く証拠)も見る(#296 で直した)。
# 元の対象の `J1` が `REASON=fd-copy-unavailable` で通らない環境(macOS など)では、変異 `e` を `NOTE:` の行で省く。
# 変異 `b` は、`G7` の config-changed・hooks-changed の「git の呼び出しが 0 回」の行が落ちること(検査より先に Git を呼んだ証拠)も見る。`G7` の復元の行は、macOS では元の対象でも落ちるため(#300)。
# 変異版でも対照ケースは PASS すること(壊れ方が変異に固有であること)も見る。対照は 2 つの形がある。
# 全変異の `E1` は、変異の当たらないケース。変異 `e` の `J1` は、変異を当てた補助を通るが、結果の変わらないケース。
#
# 環境の都合で省くケース: 非 UTF-8 の名前を作れないファイルシステム(APFS など)では、`J8` を `NOTE:` の行で省く(#301)。
#
# 保護領域: 対象は保護領域を /tmp・$TMPDIR の外にしか作らない。成功ケースのために、実
# `$HOME/.local/state/dev-workflow/` の下へ `selftest-guard-XXXXXX` を作って `XDG_STATE_HOME` を
# そこへ向け、終了時(EXIT)に必ず消す。そこに既に在る他のファイルには触れない。
#
# (変異テストの子プロセスで流すスイートは、親が作った保護領域を `IMPLEMENT_GUARD_SELFTEST_PROT` で借りる。子プロセスは作らず・
# 消さないので、子プロセスが強制終了されても実 `$HOME` に残骸が出ない。この変数は内部用で、手では設定しない。)
#
# 前提: bash 4.0 以上(対象のスクリプトが連想配列を使う)。git は PATH にあるもの。
#
# 終了コード: 0=全件 PASS / 1=FAIL あり
set -uo pipefail

SELF_PATH="${BASH_SOURCE[0]}"
case "$SELF_PATH" in /*) : ;; *) SELF_PATH="$PWD/$SELF_PATH" ;; esac
SCRIPT_DIR="$(dirname -- "$SELF_PATH")"
TARGET="${IMPLEMENT_GUARD:-$SCRIPT_DIR/implement-guard.sh}"
case "$TARGET" in /*) : ;; *) TARGET="$PWD/$TARGET" ;; esac
VERBOSE=0
ONLY=""
ONLY_GIVEN=0
LIST=0
CHECK_UNITS=""
CHECK_UNITS_GIVEN=0
while [ $# -gt 0 ]; do
  case "$1" in
    -v) VERBOSE=1; shift ;;
    --only)
      [ $# -ge 2 ] || { echo "ERROR: --only に値が必要" >&2; exit 1; }
      ONLY="$2"; ONLY_GIVEN=1; shift 2 ;;
    --list) LIST=1; shift ;;
    --check-units)
      [ $# -ge 2 ] || { echo "ERROR: --check-units に値が必要" >&2; exit 1; }
      CHECK_UNITS="$2"; CHECK_UNITS_GIVEN=1; shift 2 ;;
    *) echo "ERROR: 不明な引数: $1" >&2; exit 1 ;;
  esac
done

# ── 単位(--only に渡せる値)。--list・--check-units は、ここで何も作らずに答える ──
# 変異の記号。case_L が mutant を呼ぶ順のまま(--only L で流す順を変えない。--list の L の行もこの順)
MUT_IDS="a b c d e f g h i j k l m n o p r w s u v t q x y z aa ab ac ad ae af ag"
ALL_CASES="A1 A2 A3 A4 A5 B1 B2 B3 B4 B5 B6 B7 B8 B9 B10 B11 B12 B13 B14 B15 B16 B17 B18 B19 C1 C2 C3 C4 C5 C6 C7 C8 C9 C10 D1 D2 D3 D4 D5 D6
E1 E2 E3 E4 E5 E6 E7 E8 E9 E10 F1 F2 F3 F4 F5 F6 G1 G2 G3 G4 G5 G6 G7 G8 H1 H2 I1 I2 I3 I4 I5
	J1 J2 J3 J4 J5 J6 J7 J8 J9 J10 K1 K2 M1 M2 M3 M4 M5 M6 M7 M8 M9 M10 M11 M12 M13 M14 M15 M16 M17 M18 M19 M20 M21 M22 M23 M24 M25 M26 M27 N1 N2 N3 N4 N5 N6 N7 N8 N9 N10 N11 N12 N13 N14 P1 P2 P3 P4 P5 P6 P7 P8 P9 L"
id_matches() { # $1=--only の値 1 つ $2=ケース ID → 0 なら、その値でそのケースが流れる(1 文字は群の全体、それ以外は完全一致)
  [ "$1" = "$2" ] && return 0
  [ "${#1}" -eq 1 ] && [ "$1" != L ] && [ "${2:0:1}" = "$1" ] && return 0
  return 1
}
# 単位の一覧(1 行に 1 つ)。M と N はケースごと(群のままだと長いため)、L は変異ごとの L-<記号>、ほかは群の 1 文字
unit_list() {
  local c g m seen=" "
  for c in $ALL_CASES; do
    [ "$c" = L ] && continue
    g="${c:0:1}"
    case "$g" in
      M|N) printf '%s\n' "$c" ;;
      *) case "$seen" in *" $g "*) : ;; *) printf '%s\n' "$g"; seen="$seen$g " ;; esac ;;
    esac
  done
  for m in $MUT_IDS; do printf 'L-%s\n' "$m"; done
}
# 覆いの確かめ: $1=単位(空白区切り)を --only に渡したとき、L 以外の全ケース ID と全変異が、ちょうど 1 回ずつ流れるか。
# 足りない ID・重なる ID・知らない単位を標準エラーに出し、崩れていれば 1
check_units() {
  local u c m n missing="" dup="" unknown="" known
  for u in $1; do
    known=0
    for c in $ALL_CASES; do
      [ "$c" = L ] && continue
      if id_matches "$u" "$c"; then known=1; fi
    done
    if [ "$u" = L ]; then known=1; fi
    case "$u" in L-?*) case " $MUT_IDS " in *" ${u#L-} "*) known=1 ;; esac ;; esac
    if [ "$known" -eq 0 ]; then unknown="$unknown $u"; fi
  done
  for c in $ALL_CASES; do
    [ "$c" = L ] && continue
    n=0
    for u in $1; do if id_matches "$u" "$c"; then n=$((n + 1)); fi; done
    if [ "$n" -eq 0 ]; then missing="$missing $c"; elif [ "$n" -gt 1 ]; then dup="$dup $c"; fi
  done
  for m in $MUT_IDS; do
    n=0
    for u in $1; do if [ "$u" = L ] || [ "$u" = "L-$m" ]; then n=$((n + 1)); fi; done
    if [ "$n" -eq 0 ]; then missing="$missing L-$m"; elif [ "$n" -gt 1 ]; then dup="$dup L-$m"; fi
  done
  if [ -n "$missing$dup$unknown" ]; then
    [ -z "$missing" ] || echo "ERROR: 単位が覆っていない ID:$missing" >&2
    [ -z "$dup" ] || echo "ERROR: 単位が重なっている ID:$dup" >&2
    [ -z "$unknown" ] || echo "ERROR: 知らない単位:$unknown" >&2
    return 1
  fi
  return 0
}
if [ "$LIST" -eq 1 ]; then
  if [ "$VERBOSE" -eq 1 ] || [ "$ONLY_GIVEN" -eq 1 ] || [ "$CHECK_UNITS_GIVEN" -eq 1 ]; then
    echo "ERROR: --list はほかの引数と一緒に渡せない" >&2; exit 1
  fi
  UNITS="$(unit_list)"
  check_units "$UNITS" || exit 1
  printf '%s\n' "$UNITS"
  exit 0
fi
if [ "$CHECK_UNITS_GIVEN" -eq 1 ]; then
  if [ "$VERBOSE" -eq 1 ] || [ "$ONLY_GIVEN" -eq 1 ]; then
    echo "ERROR: --check-units は -v・--only と一緒に渡せない" >&2; exit 1
  fi
  check_units "${CHECK_UNITS//,/ }" || exit 1
  exit 0
fi

[ -f "$TARGET" ] || { echo "ERROR: $TARGET が無い" >&2; exit 1; }

REAL_GIT="$(command -v git)"
[ -n "$REAL_GIT" ] || { echo "ERROR: git が無い" >&2; exit 1; }
# 本物の git が Apple Git か(本体と同じ規則: 改行なし・版の表示の形)。M26 の模擬と実機の分岐を分ける
REAL_IS_APPLE=0
APPLE_VERSION_RE='^git version [^ ]+ \(Apple Git-[0-9]+(\.[0-9]+)*\)$'
REAL_VERSION_OUT="$("$REAL_GIT" version 2>/dev/null || true)"
case "$REAL_VERSION_OUT" in
  *$'\n'*) : ;;
  *) if [[ $REAL_VERSION_OUT =~ $APPLE_VERSION_RE ]]; then REAL_IS_APPLE=1; fi ;;
esac
REAL_CP="$(command -v cp)"
[ -n "$REAL_CP" ] || { echo "ERROR: cp が無い" >&2; exit 1; }
REAL_SHA256SUM="$(command -v sha256sum)"
[ -n "$REAL_SHA256SUM" ] || { echo "ERROR: sha256sum が無い" >&2; exit 1; }
REAL_MKTEMP="$(command -v mktemp)"
[ -n "$REAL_MKTEMP" ] || { echo "ERROR: mktemp が無い" >&2; exit 1; }

REAL_HOME="${HOME:-}"
if [ -z "$REAL_HOME" ] || [ ! -d "$REAL_HOME" ]; then
  echo "ERROR: HOME が無い(保護領域を置けない)" >&2
  exit 1
fi

# ── 後始末(scratch と、このスイートが作った保護領域だけを消す)──
WORK=""
PROT=""
OWN_PROT=0
MADE_BASE=0
PROT_BASE="$REAL_HOME/.local/state/dev-workflow"
cleanup_all() {
  if [ -n "$WORK" ]; then
    chmod -R u+rwX -- "$WORK" 2>/dev/null || true
    rm -rf -- "$WORK"
  fi
  if [ "$OWN_PROT" -eq 1 ]; then
    case "$PROT" in
      "$PROT_BASE"/selftest-guard-?*)
        chmod -R u+rwX -- "$PROT" 2>/dev/null || true
        rm -rf -- "$PROT" ;;
    esac
    if [ "$MADE_BASE" -eq 1 ]; then rmdir -- "$PROT_BASE" 2>/dev/null || true; fi
  fi
}
trap cleanup_all EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP

phys_dir() { # $1=存在するディレクトリ → 物理パス
  if command -v realpath >/dev/null 2>&1 && realpath -- "$1" 2>/dev/null; then return 0; fi
  if command -v readlink >/dev/null 2>&1 && readlink -f -- "$1" 2>/dev/null; then return 0; fi
  ( CDPATH= cd -P -- "$1" 2>/dev/null && pwd -P )
}

WORK="$(mktemp -d)" || { echo "ERROR: scratch を作れない" >&2; exit 1; }
cd "$WORK" || exit 1
WORK="$(pwd -P)"                       # 対象が記録する物理パスと照合できるように正規化する
cd "$WORK" || exit 1
[ -n "$WORK" ] && [ "$PWD" = "$WORK" ] || { echo "ERROR: scratch へ移動できない" >&2; exit 1; }
mkdir -p "$WORK/home" "$WORK/xdg" "$WORK/stubs" "$WORK/mut"

# 保護領域。変異テストの子プロセスとして起動されたときは、親が作ったものを借りる(子プロセスは作らず・消さない。
# 子プロセスが強制終了されても実 $HOME に残骸が出ないように)
if [ -n "${IMPLEMENT_GUARD_SELFTEST_PROT:-}" ]; then
  case "$IMPLEMENT_GUARD_SELFTEST_PROT" in
    */dev-workflow/selftest-guard-?*) : ;;
    *) echo "ERROR: IMPLEMENT_GUARD_SELFTEST_PROT が selftest 用の保護領域でない" >&2; exit 1 ;;
  esac
  [ -d "$IMPLEMENT_GUARD_SELFTEST_PROT" ] || { echo "ERROR: 借りる保護領域が無い" >&2; exit 1; }
  PROT="$IMPLEMENT_GUARD_SELFTEST_PROT"
else
  # 置き場が無ければ作る(作ったなら、終わりに空なら消す)。同時に動く別のスイートが、置き場を消した直後に
  # mktemp が落ちることがあるので、置き場を作り直して 3 回まで試す
  OWN_PROT=1
  PROT=""
  MKTEMP_ERR=""
  for _attempt in 1 2 3; do
    if [ ! -d "$PROT_BASE" ]; then
      mkdir -p -- "$PROT_BASE" || { echo "ERROR: $PROT_BASE を作れない" >&2; exit 1; }
      MADE_BASE=1
      chmod 700 -- "$PROT_BASE" 2>/dev/null || true
    fi
    if PROT="$(mktemp -d "$PROT_BASE/selftest-guard-XXXXXX" 2>"$WORK/mktemp.err")"; then break; fi
    PROT=""
    MKTEMP_ERR="$(cat "$WORK/mktemp.err" 2>/dev/null)"   # 最後の試みの標準エラー(原因を見せる)
  done
  [ -n "$PROT" ] || { echo "ERROR: selftest 用の保護領域を作れない" >&2; [ -z "$MKTEMP_ERR" ] || echo "mktemp: $MKTEMP_ERR" >&2; exit 1; }
fi
PROT_REAL="$(phys_dir "$PROT")"
[ -n "$PROT_REAL" ] || { echo "ERROR: 保護領域の物理パスを解決できない" >&2; exit 1; }
TMP_REAL="$(phys_dir /tmp 2>/dev/null || true)"
TMPDIR_REAL=""
if [ -n "${TMPDIR:-}" ]; then TMPDIR_REAL="$(phys_dir "$TMPDIR" 2>/dev/null || true)"; fi
for d in "$TMP_REAL" "$TMPDIR_REAL"; do
  [ -n "$d" ] || continue
  case "$PROT_REAL" in "$d"|"$d"/*)
    echo "ERROR: \$HOME/.local/state が /tmp・\$TMPDIR の配下に在る($PROT_REAL)。成功ケースを回せない" >&2
    exit 1 ;;
  esac
done

# 隔離(ユーザーの設定を一切読ませない)。git は無視設定・属性の既定値をホームと XDG の下から
# 読むので、そこも scratch へ向ける。保護領域だけは XDG_STATE_HOME で /tmp の外へ向ける
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null GIT_PAGER=cat
export LC_ALL=C
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_COMMON_DIR GIT_PREFIX GIT_CONFIG_COUNT GIT_CONFIG_PARAMETERS 2>/dev/null || true
export GIT_CEILING_DIRECTORIES="$WORK"   # scratch の外のリポジトリを絶対に掴まない
export HOME="$WORK/home"
export XDG_CONFIG_HOME="$WORK/xdg"
export XDG_STATE_HOME="$PROT"

IS_ROOT=0
[ "$(id -u)" = 0 ] && IS_ROOT=1

TAB=$'\t'
PASS=0
FAIL=0
RESULTS=()
CID=""      # 実行中のケース ID(ケース名の先頭に付く)
TAG=""      # 実行中のケースの類型タグ
ok() { PASS=$((PASS + 1)); RESULTS+=("PASS  $CID $TAG$1"); }
ng() { FAIL=$((FAIL + 1)); RESULTS+=("FAIL  $CID $TAG$1"); }

# ── 汎用アサーション ──
ckt() { local d="$1"; shift; if "$@" >/dev/null 2>&1; then ok "$d"; else ng "$d"; fi; }
ckf() { local d="$1"; shift; if "$@" >/dev/null 2>&1; then ng "$d"; else ok "$d"; fi; }
flat() { local s="${1//$'\n'/\\n}"; printf '%s' "${s//$'\t'/\\t}"; }   # 結果の 1 行を崩さない(改行・タブを見える形にする)
ckeq() { if [ -z "$2" ] && [ -z "$3" ]; then ng "$1(比べる値が両方とも空。空を期待する比べは ckeqe を使う)"
  elif [ "$2" = "$3" ]; then ok "$1"; else ng "$1(実際: $(flat "$2") / 期待: $(flat "$3"))"; fi; }
# 空どうしも一致とみなす比べ。空になるのが正しい値を比べるときだけ使う
ckeqe() { if [ "$2" = "$3" ]; then ok "$1"; else ng "$1(実際: $(flat "$2") / 期待: $(flat "$3"))"; fi; }
ckne() { if [ "$2" != "$3" ]; then ok "$1"; else ng "$1(実際: $(flat "$2"))"; fi; }
inf() { grep -qF -e "$2" -- "$1"; }      # $1=ファイル $2=部分文字列(先頭が - でも安全)
inx() { grep -qxF -e "$2" -- "$1"; }     # $1=ファイル $2=行全体
ine() { grep -qE -e "$2" -- "$1"; }      # $1=ファイル $2=拡張正規表現

# ── 対象の起動(全起動が外側タイムアウト + stdin /dev/null の guard() を通る)──
CASE_OUT="$WORK/case.out"
CASE_ERR="$WORK/case.err"
RC=0
GUARD_BIN=""
if command -v timeout >/dev/null 2>&1; then GUARD_BIN=timeout
elif command -v gtimeout >/dev/null 2>&1; then GUARD_BIN=gtimeout; fi
# 外側タイムアウトは「止まらない実装」を落とすための保険で、正常時は待たないので長めでよい。
# 短いと**並走の負荷でたまたま遅れた起動**が落ち、対象の契約(TERM → exit 20)と混ざって
# 「internal エラー」に見える。時間切れは timeout の 124(KILL まで要ったときは 137)で見分ける
T_RUN=90         # 通常の起動
T_SLOW=180       # 重い起動(上限超過の検査。2000 件・200 MiB を数える)
T_MUT=360        # 変異の子プロセスで流すスイート(ケース数件ぶん)
LAST_T=""
TIMED_OUT=0      # 直前の起動が外側タイムアウトで落ちたか
guard() { LAST_T="$T_RUN"; if [ -n "$GUARD_BIN" ]; then "$GUARD_BIN" -k 5 "$T_RUN" "$@"; else "$@"; fi; }
guard_t() { local t="$1"; shift; LAST_T="$t"; if [ -n "$GUARD_BIN" ]; then "$GUARD_BIN" -k 5 "$t" "$@"; else "$@"; fi; }
# 対象の終了コードは 0 / 2 / 20 / 30〜35 に閉じているので、124・137 は外側タイムアウトしかない
mark_timeout() {
  TIMED_OUT=0
  [ -n "$GUARD_BIN" ] || return 0
  case "$RC" in 124|137) TIMED_OUT=1 ;; esac
}

show() {
  [ "$VERBOSE" -eq 1 ] || return 0
  echo "=== [$CID] $* → rc=$RC"
  echo "--- stdout"; cat "$CASE_OUT"
  echo "--- stderr"; cat "$CASE_ERR"
}
# 配布する呼出手順と同じ監督関数を使い、正常な公開復元も検証する。
python3 - "$SCRIPT_DIR/../references/runtime-requirements.md" >"$WORK/restore-supervision.sh" <<'PYCODE'
from pathlib import Path
import sys
section = Path(sys.argv[1]).read_text().split('<!-- restore-taskmd-supervision:start -->', 1)[1]
section = section.split('<!-- restore-taskmd-supervision:end -->', 1)[0]
print(section.split('```bash\n', 1)[1].split('```', 1)[0])
PYCODE
[ $? -eq 0 ] || exit 1
source "$WORK/restore-supervision.sh"
invoke_target() {
  if [ "${1:-}" = restore-taskmd ]; then
    shift; LAST_T=330
    restore_taskmd_supervised "$TARGET" "$@"
  else
    guard bash "$TARGET" "$@"
  fi
}
# 対象の stdin は常に /dev/null(スイート自身の stdin が開いたままでも待たない)
run() { RC=0; invoke_target "$@" </dev/null >"$CASE_OUT" 2>"$CASE_ERR" || RC=$?; mark_timeout; show "$@"; }
# 重い起動用(上限超過。変異版では退避まで進むので長めに待つ)
run_slow() { RC=0; guard_t "$T_SLOW" bash "$TARGET" "$@" </dev/null >"$CASE_OUT" 2>"$CASE_ERR" || RC=$?; mark_timeout; show "$@"; }
# PATH の先頭にスタブ置き場を足して起動する
runp() { local p="$1"; shift; RC=0; PATH="$p:$PATH" invoke_target "$@" </dev/null >"$CASE_OUT" 2>"$CASE_ERR" || RC=$?; mark_timeout; show "$@"; }
# 環境変数を足して起動する: rune VAR=値 … -- 引数…
rune() {
  local envs=()
  while [ $# -gt 0 ] && [ "$1" != "--" ]; do envs[${#envs[@]}]="$1"; shift; done
  shift
  RC=0
  guard env "${envs[@]}" bash "$TARGET" "$@" </dev/null >"$CASE_OUT" 2>"$CASE_ERR" || RC=$?
  mark_timeout
  show "$@"
}
# HOME / XDG_CONFIG_HOME の未設定も検査する。空文字と同じ env row に畳み込まない。
rune_unset_home_xdg() { # 残りは rune と同じ(VAR=値 … -- 引数)
  local envs=()
  while [ $# -gt 0 ] && [ "$1" != "--" ]; do envs[${#envs[@]}]="$1"; shift; done
  shift
  RC=0
  guard env -u HOME -u XDG_CONFIG_HOME "${envs[@]}" bash "$TARGET" "$@" </dev/null >"$CASE_OUT" 2>"$CASE_ERR" || RC=$?
  mark_timeout
  show "$@"
}

rc_is() { # 時間切れは「期待コードとの不一致」ではなく、外側タイムアウトと分かる形で出す
  if [ "$RC" = "$2" ]; then ok "$1"
  elif [ "$TIMED_OUT" -eq 1 ]; then ng "$1(**外側タイムアウト**: ${LAST_T:-?} 秒で打ち切られた〈rc=$RC〉。実装の不具合ではなく実行が遅い可能性 — 期待: $2)"
  else ng "$1(実際: $RC / 期待: $2)"; fi
}
out_line() { if inx "$CASE_OUT" "$2"; then ok "$1"; else ng "$1(stdout に行が無い: $(flat "$2"))"; fi; }
out_has() { if inf "$CASE_OUT" "$2"; then ok "$1"; else ng "$1(stdout に無い: $(flat "$2"))"; fi; }
out_re() { if ine "$CASE_OUT" "$2"; then ok "$1"; else ng "$1(stdout が一致しない: $(flat "$2"))"; fi; }
out_lacks() { if inf "$CASE_OUT" "$2"; then ng "$1(stdout に在る: $(flat "$2"))"; else ok "$1"; fi; }
err_has() { if inf "$CASE_ERR" "$2"; then ok "$1"; else ng "$1(stderr に無い: $(flat "$2"))"; fi; }
out_count() { grep -c -e "$1" -- "$CASE_OUT" || true; }   # $1=基本正規表現 → 一致した行数

# ── 観測用の小道具(sha256・モード・サイズは 2〜3 形式だけ吸収する)──
if command -v sha256sum >/dev/null 2>&1; then sha_of() { sha256sum <"$1" | cut -d' ' -f1; }
elif command -v shasum >/dev/null 2>&1; then sha_of() { shasum -a 256 <"$1" | cut -d' ' -f1; }
else sha_of() { openssl dgst -sha256 <"$1" | sed 's/.*[= ]//'; }; fi
if stat -c %a -- / >/dev/null 2>&1; then mode_of() { stat -c %a -- "$1"; }
else mode_of() { stat -f %Lp -- "$1"; }; fi
size_of() { wc -c <"$1" | tr -d ' '; }
nstates() { find "$PROT" -maxdepth 2 -name 'guard-*' 2>/dev/null | wc -l | tr -d ' '; }   # 保護領域の数
nmarks() { find "$PROT" -maxdepth 2 -name 'owner-*' 2>/dev/null | wc -l | tr -d ' '; }    # 所属の印の数
mark_of() { printf '%s/owner-%s' "${1%/*}" "${1##*/guard-}"; }   # $1=STATE_DIR → 所属の印のパス
hex_of() { python3 -c 'import os, sys; sys.stdout.write(os.fsencode(sys.argv[1]).hex())' "$1"; }   # 元のバイトの小文字 16 進
if stat -c '%d %i' -- / >/dev/null 2>&1; then id_of() { stat -c '%d %i' -- "$1"; }
else id_of() { stat -f '%d %i' -- "$1"; }; fi                  # $1=パス(リンクを辿らない)→ 「device inode」(十進)

# ── scratch リポジトリ ──
# 準備・観測側の git も fsmonitor / フックを起動しない(痕跡の検査が観測側の発火で汚れないため)
# 裏の手入れを止める 3 つは、準備の後で .git を動かす場面と競り合わないため(#600・#609)。
GIT() { local d="$1"; shift; git -c maintenance.auto=false -c gc.auto=0 -c maintenance.autoDetach=false -c user.email=t@t -c user.name=t -c init.defaultBranch=main -c core.fsmonitor= -c core.hooksPath=/dev/null -C "$d" "$@"; }
# index を書き直さない観測(status は日和見的に index を書き直すので、観測自体が結果を汚す)
status_of() { GIT_OPTIONAL_LOCKS=0 GIT "$1" status --porcelain=v1 -uall; }
R=""
mkrepo() { # $1=$WORK 配下の名前 残り=git init の追加引数 → R
  local n="$1"
  shift
  R="$WORK/$n"
  rm -rf -- "$R"
  mkdir -p -- "$R"
  git -c init.defaultBranch=main init -q "$@" -- "$R"
}
TASK_BODY='# タスク

## 実装
- [ ] one
  * [ ] two
+ [x] three

## 完了条件
- [ ] テストが通る
'
write_task() { printf '%s' "$TASK_BODY" >"$1"; }
base_repo() { # $1=名前 残り=git init の追加引数 → seed commit つきの R(task/t.md は未追跡)
  mkrepo "$@"
  printf 'seed\n' >"$R/seed.txt"
  GIT "$R" add seed.txt
  GIT "$R" commit -q -m seed
  mkdir -p "$R/task"
  write_task "$R/task/t.md"
}

# ── take の結果を以後の起動へ渡す ──
STATE_DIR=""
MAN=""
SNAP=""
ARGS=()
take() { # $1=--cwd $2=--task-md
  run take --cwd "$1" --task-md "$2"
  STATE_DIR="$(sed -n 's/^STATE_DIR=//p' "$CASE_OUT")"
  MAN="$(sed -n 's/^MANIFEST_SHA256=//p' "$CASE_OUT")"
  SNAP="$(sed -n 's/^SNAPSHOT_SHA256=//p' "$CASE_OUT")"
  # take が失敗したときは、以後の起動が usage ではなく state-missing で落ちるようにしておく
  ARGS=(--cwd "$1" --state "${STATE_DIR:-$PROT/dev-workflow/guard-none}" --manifest-sha256 "${MAN:-0}" --snapshot-sha256 "${SNAP:-0}")
}
flip() { case "$1" in *0) printf '%s1' "${1%?}" ;; *) printf '%s0' "${1%?}" ;; esac; }   # 末尾 1 桁を変える

# ── スタブ置き場 ──
STUBS="$WORK/stubs"
TRACE="$WORK/trace.log"
GITLOG="$WORK/gitcalls.log"
HASHLOG="$WORK/hashcalls.log"
: >"$TRACE"
: >"$GITLOG"
: >"$HASHLOG"
# 実行されたら痕跡を書く汎用スタブ(fsmonitor・diff.external・フックに使う)。stdin は読まない。
# 痕跡の置き場は環境変数ではなく埋め込みにする(環境が渡らずに「痕跡 0」になる偽陰性を避ける)
cat >"$STUBS/trace.sh" <<EOF
#!/usr/bin/env bash
printf '%s\n' "\$0 \$*" >>"$TRACE"
exit 0
EOF
chmod +x "$STUBS/trace.sh"
# タスク MD の退避・復元のコピーだけを失敗させる cp(他のコピーは本物へ渡す)
mkdir -p "$STUBS/cpfail"
cat >"$STUBS/cpfail/cp" <<EOF
#!/usr/bin/env bash
for a in "\$@"; do
  case "\$a" in taskmd-body|*/taskmd-body) exit 1 ;; esac
  case "\$a" in /proc/self/fd/*|/dev/fd/*)
    resolved=\$(readlink -- "\$a" 2>/dev/null || true)
    case "\$resolved" in */taskmd-body) exit 1 ;; esac ;;
  esac
done
exec "$REAL_CP" "\$@"
EOF
chmod +x "$STUBS/cpfail/cp"
# git の呼び出しを記録してから本物へ渡すラッパ
mkdir -p "$STUBS/gitlog"
cat >"$STUBS/gitlog/git" <<EOF
#!/usr/bin/env bash
printf '%s\n' "\$*" >>"$GITLOG"
exec "$REAL_GIT" "\$@"
EOF
chmod +x "$STUBS/gitlog/git"
# Apple Git を模す git のラッパ(M26・M27)。呼び出しを記録してから、環境変数で挙動を変えて本物へ渡す。
#   APPLE_REAL_GIT     非空なら、渡す先の git をそれにする(複製した本体を試すため。空なら埋め込んだ本物)
#   APPLE_FAKE_VERSION 非空なら `version` に `git version <本物の版> (Apple Git-<値>)` を返す
#   APPLE_VERSION_RAW  設定されていれば(空を含む)`version` にその値をそのまま出す(改行も含めて。APPLE_FAKE_VERSION より先)
#   APPLE_PREFIX       非空なら `--man-path` に `<値>/share/man` を返す
#   APPLE_MANPATH      設定されていれば(空を含む)`--man-path` にその値を返す(APPLE_PREFIX より先)
#   APPLE_MANPATH_FAIL 非空なら `--man-path` を何も出さず終了値 1 にする(最優先)
#   APPLE_VAR_FAIL     非空なら `var` を何も出さず終了値 1 にする(git var が無い古い Git の模擬)
#   APPLE_INJECT       非空なら `--show-origin` の呼び出しだけ、GIT_CONFIG_NOSYSTEM を外し
#                      GIT_CONFIG_SYSTEM=<値> にする(未知の読み込み先の模擬)
#   APPLE_KIND_INJECT  非空なら `--show-origin` の出力の最初の出典を blob:0000 に置き換える
#                      (種類の分からない出典の模擬)
mkdir -p "$STUBS/applegit"
cat >"$STUBS/applegit/git" <<EOF
#!/usr/bin/env bash
printf '%s\n' "\$*" >>"$GITLOG"
real="\${APPLE_REAL_GIT:-}"
[ -n "\$real" ] || real="$REAL_GIT"
args=("\$@")
n=\${#args[@]}
i=0
first=""
show_origin=0
for a in "\$@"; do
  if [ "\$a" = --show-origin ]; then show_origin=1; fi
done
while [ "\$i" -lt "\$n" ]; do
  a="\${args[\$i]}"
  case "\$a" in
    -c|-C) i=\$((i + 2)) ;;
    --man-path)
      if [ -n "\${APPLE_MANPATH_FAIL:-}" ]; then exit 1; fi
      if [ "\${APPLE_MANPATH+x}" = x ]; then printf '%s\n' "\$APPLE_MANPATH"; exit 0; fi
      if [ -n "\${APPLE_PREFIX:-}" ]; then printf '%s\n' "\$APPLE_PREFIX/share/man"; exit 0; fi
      break ;;
    -*) i=\$((i + 1)) ;;
    *) first="\$a"; break ;;
  esac
done
if [ "\$first" = version ] && [ "\${APPLE_VERSION_RAW+x}" = x ]; then
  printf '%s\n' "\$APPLE_VERSION_RAW"
  exit 0
fi
if [ "\$first" = version ] && [ -n "\${APPLE_FAKE_VERSION:-}" ]; then
  v="\$("\$real" version)" || exit 1
  v="\${v#git version }"
  v="\${v%% *}"
  printf 'git version %s (Apple Git-%s)\n' "\$v" "\$APPLE_FAKE_VERSION"
  exit 0
fi
if [ "\$first" = var ] && [ -n "\${APPLE_VAR_FAIL:-}" ]; then exit 1; fi
if [ "\$show_origin" -eq 1 ]; then
  envp=(env)
  if [ -n "\${APPLE_INJECT:-}" ]; then envp=(env -u GIT_CONFIG_NOSYSTEM "GIT_CONFIG_SYSTEM=\$APPLE_INJECT"); fi
  if [ -n "\${APPLE_KIND_INJECT:-}" ]; then
    "\${envp[@]}" "\$real" "\$@" | python3 -c 'import sys; d = sys.stdin.buffer.read(); i = d.find(b"\\0"); sys.stdout.buffer.write(b"blob:0000" + (d[i:] if i >= 0 else b""))'
    exit "\${PIPESTATUS[0]}"
  fi
  exec "\${envp[@]}" "\$real" "\$@"
fi
exec "\$real" "\$@"
EOF
chmod +x "$STUBS/applegit/git"
# 設定本文の hash を始める前に単体上限で止めることを、渡された stdin の byte 数で観測する。
mkdir -p "$STUBS/hashlog"
cat >"$STUBS/hashlog/sha256sum" <<EOF
#!/usr/bin/env bash
tmp="\$(mktemp \"$WORK/hash-input.XXXXXX\")" || exit 1
cat >"\$tmp" || { rm -f -- "\$tmp"; exit 1; }
wc -c <"\$tmp" | tr -d ' ' >>"$HASHLOG"
"$REAL_SHA256SUM" <"\$tmp"
rc=\$?
rm -f -- "\$tmp"
exit "\$rc"
EOF
chmod +x "$STUBS/hashlog/sha256sum"
# status だけを失敗させる git(5 要素の再取得の途中で git が想定外に失敗する状況を作る)
mkdir -p "$STUBS/gitfail"
cat >"$STUBS/gitfail/git" <<EOF
#!/usr/bin/env bash
for a in "\$@"; do
  case "\$a" in status) exit 128 ;; esac
done
exec "$REAL_GIT" "\$@"
EOF
chmod +x "$STUBS/gitfail/git"
# config parser/effective-origin 出力を上限より 1 byte 多くする。writer 側は reader の閉鎖で止まり、
# guard は主出力を 200 MiB より大きく書かずに internal で停止しなければならない。
mkdir -p "$STUBS/gitlarge-parser" "$STUBS/gitlarge-effective"
cat >"$STUBS/gitlarge-parser/git" <<EOF
#!/usr/bin/env bash
for a in "\$@"; do [ "\$a" = --file ] && { head -c 209715201 /dev/zero; exit 0; }; done
exec "$REAL_GIT" "\$@"
EOF
cat >"$STUBS/gitlarge-effective/git" <<EOF
#!/usr/bin/env bash
for a in "\$@"; do [ "\$a" = --show-origin ] && { head -c 209715201 /dev/zero; exit 0; }; done
exec "$REAL_GIT" "\$@"
EOF
chmod +x "$STUBS/gitlarge-parser/git" "$STUBS/gitlarge-effective/git"
# git の呼び出しを、渡された環境(組の数と接続の種類)と一緒に記録してから本物へ渡すラッパ
ENVLOG="$WORK/gitenv.log"
mkdir -p "$STUBS/gitenv"
cat >"$STUBS/gitenv/git" <<EOF
#!/usr/bin/env bash
printf '%s|%s|%s\n' "\${GIT_CONFIG_COUNT-none}" "\${GIT_ALLOW_PROTOCOL-none-set}" "\$*" >>"$ENVLOG"
exec "$REAL_GIT" "\$@"
EOF
chmod +x "$STUBS/gitenv/git"
# status を流した直後に、対象のリポジトリの設定へ名前を 1 つ足す git(集めている間の変化を作る)。
# RACE_AT=sub なら、中のリポジトリの status(-C が付く)の後だけ
mkdir -p "$STUBS/gitrace"
cat >"$STUBS/gitrace/git" <<EOF
#!/usr/bin/env bash
"$REAL_GIT" "\$@"; rc=\$?
at=top; case " \$* " in *" -C "*) at=sub ;; esac
for a in "\$@"; do
  if [ "\$a" = status ] && [ "\$at" = "\${RACE_AT:-}" ] && [ -n "\${RACE_CONFIG:-}" ]; then "$REAL_GIT" config --file "\$RACE_CONFIG" filter.late.clean cat; fi
done
exit "\$rc"
EOF
chmod +x "$STUBS/gitrace/git"
trace_n() { wc -l <"$TRACE" | tr -d ' '; }
gitlog_n() { wc -l <"$GITLOG" | tr -d ' '; }
hashlog_size_n() { grep -cx -- "$1" "$HASHLOG" || true; }

# ════════════════════════ A 起動構文 ════════════════════════
case_A1() {
  CID=A1; TAG=""
  local n0
  n0="$(nstates)"
  run
  rc_is "サブコマンドなし: exit 2" 2
  err_has "サブコマンドなし: usage が stderr に出る" '使い方:'
  err_has "サブコマンドなし: usage にサブコマンドの一覧が出る" 'restore-taskmd'
  ckeq "サブコマンドなし: stdout は空" "$(size_of "$CASE_OUT")" 0
  run bogus
  rc_is "不明なサブコマンド: exit 2" 2
  err_has "不明なサブコマンド: usage が stderr に出る" '使い方:'
  ckeq "起動構文の誤りでは保護領域を作らない" "$(nstates)" "$n0"
}
case_A2() {
  CID=A2; TAG=""
  local n0
  n0="$(nstates)"
  run take --cwd "$WORK" --task-md x --bogus y
  rc_is "不明な引数: exit 2" 2
  err_has "不明な引数: usage が stderr に出る" '使い方:'
  run take --cwd "$WORK" --task-md x --state y
  rc_is "サブコマンドに無い引数(take に --state): exit 2" 2
  run take --cwd "$WORK"
  rc_is "必須の引数が無い(take に --task-md なし): exit 2" 2
  run compare --cwd "$WORK" --state x --manifest-sha256 a --snapshot-sha256 b
  rc_is "必須の引数が無い(compare に --run-rc なし): exit 2" 2
  run cleanup
  rc_is "必須の引数が無い(cleanup に --state なし): exit 2" 2
  ckeq "引数の誤りでは保護領域を作らない" "$(nstates)" "$n0"
}
case_A3() {
  CID=A3; TAG=""
  run take --cwd
  rc_is "値の欠落(--cwd が末尾): exit 2" 2
  err_has "値の欠落: usage が stderr に出る" '使い方:'
  run take --cwd "$WORK" --task-md
  rc_is "値の欠落(--task-md が末尾): exit 2" 2
  run take --cwd "" --task-md x
  rc_is "空の値(--cwd): exit 2" 2
  run cleanup --state ""
  rc_is "空の値(--state): exit 2" 2
}
case_A4() {
  CID=A4; TAG=""
  local v
  for v in abc -1 1.5 '' ' 1'; do
    run compare --cwd "$WORK" --state x --manifest-sha256 a --snapshot-sha256 b --run-rc "$v"
    rc_is "--run-rc が数でない('$v'): exit 2" 2
  done
  err_has "--run-rc が数でない: usage が stderr に出る" '使い方:'
}
case_A5() {
  CID=A5; TAG=""
  run --help
  rc_is "--help: exit 0" 0
  err_has "--help: usage が stderr に出る" '使い方:'
  err_has "--help: 終了コードの表が出る" '終了コード'
}

# ════════════════════════ B take の正常系 ════════════════════════
case_B1() { # 変異 (l) の検出先
  CID=B1; TAG=""
  local i0 i1 i2
  base_repo b1
  printf 'tracked\n' >"$R/a.txt"
  GIT "$R" add a.txt
  GIT "$R" commit -q -m a
  # 同内容で書き直して mtime だけ変える(stat だけ変わった追跡ファイル)
  printf 'tracked\n' >"$R/a.txt"
  touch -t 203101010000 "$R/a.txt"
  i0="$(sha_of "$R/.git/index")"
  take "$R" task/t.md
  rc_is "stat だけ変わった追跡ファイル: take が exit 0" 0
  i1="$(sha_of "$R/.git/index")"
  ckeq "stat だけ変わった追跡ファイル: take の前後で .git/index のバイト列が不変" "$i1" "$i0"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "stat だけ変わった追跡ファイル: 変化なし → 32" 32
  i2="$(sha_of "$R/.git/index")"
  ckeq "stat だけ変わった追跡ファイル: compare の前後で .git/index のバイト列が不変" "$i2" "$i0"
  ckeq "stat だけ変わった追跡ファイル: ① の差分は空のまま" "$(size_of "$STATE_DIR/snapshot/1-diff.bin")" 0
}
case_B2() {
  CID=B2; TAG=""
  base_repo b2
  mkdir -p "$R/pkg/.claude/reviews" "$R/pkg/src"
  printf 'top\n' >"$R/top-untracked.txt"
  write_task "$R/pkg/.claude/reviews/task.md"
  printf 'old log\n' >"$R/pkg/.claude/reviews/run1.md"
  take "$R/pkg" .claude/reviews/task.md
  rc_is "--cwd が toplevel の配下: take が exit 0" 0
  ckt "--cwd が toplevel の配下: 除外の錨が <--cwd>/.claude/reviews になる" inx "$STATE_DIR/snapshot/4-meta.txt" "exclude${TAB}pkg/.claude/reviews"
  ckt "--cwd が toplevel の配下: toplevel を記録する" inx "$STATE_DIR/snapshot/4-meta.txt" "toplevel${TAB}$R"
  ckt "--cwd が toplevel の配下: toplevel 全体が対象(--cwd の外の未追跡も載る)" ine "$STATE_DIR/manifest.tsv" "^f${TAB}[0-7]+${TAB}[0-9a-f]{64}${TAB}top-untracked\\.txt\$"
  ckt "--cwd が toplevel の配下: 同じ配下のタスク MD は載る" ine "$STATE_DIR/manifest.tsv" "${TAB}pkg/\\.claude/reviews/task\\.md\$"
  ckf "--cwd が toplevel の配下: 同じ配下のログは載らない" inf "$STATE_DIR/manifest.tsv" 'run1.md'
  printf 'log\n' >"$R/pkg/.claude/reviews/run2.md"
  printf 'more\n' >>"$R/pkg/.claude/reviews/run1.md"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "<--cwd>/.claude/reviews/ にログだけを足して rc 1 → 32" 32
  out_line "<--cwd>/.claude/reviews/ のログだけ: WORKTREE_CHANGED=no" 'WORKTREE_CHANGED=no'
  printf -- '- [ ] 別の要件\n' >>"$R/pkg/.claude/reviews/task.md"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "同じ配下のタスク MD は引き続き比較対象(本文の変更 → 31)" 31
  out_line "同じ配下のタスク MD の変更が CHANGE= に出る" "CHANGE=untracked-changed${TAB}pkg/.claude/reviews/task.md"
  run taskmd-diff "${ARGS[@]}"
  rc_is "同じ配下のタスク MD の本文の変更 → taskmd-diff が 34" 34
  write_task "$R/pkg/.claude/reviews/task.md"
  mkdir -p "$R/.claude/reviews"
  printf 'x\n' >"$R/.claude/reviews/y.md"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "toplevel 直下の .claude/reviews は除外しない(--cwd の錨で外す)→ 31" 31
  out_line "toplevel 直下の .claude/reviews の追加が CHANGE= に出る" "CHANGE=untracked-added${TAB}.claude/reviews/y.md"

  # --cwd の相対パスに glob 文字が入っても、除外は字面どおりに効く
  base_repo b2g
  mkdir -p "$R/pkg[1]*/.claude/reviews" "$R/pkg1/.claude/reviews"
  take "$R/pkg[1]*" "$R/task/t.md"
  rc_is "--cwd に glob 文字([ ] *): take が exit 0" 0
  printf 'log\n' >"$R/pkg[1]*/.claude/reviews/run.md"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "--cwd に glob 文字: <--cwd>/.claude/reviews/ のログだけ → 32" 32
  printf 'x\n' >"$R/pkg1/.claude/reviews/not-excluded.md"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "--cwd に glob 文字: glob として一致するだけの別ディレクトリは除外しない → 31" 31
  out_line "--cwd に glob 文字: 別ディレクトリの追加が CHANGE= に出る" "CHANGE=untracked-added${TAB}pkg1/.claude/reviews/not-excluded.md"
}
case_B3() { # 変異 (c) の検出先
  CID=B3; TAG=""
  base_repo b3
  printf 'tracked\n' >"$R/a.txt"
  GIT "$R" add a.txt
  GIT "$R" commit -q -m a
  printf 'modified\n' >"$R/a.txt"      # diff.external が呼ばれうるように追跡の変更を置く
  GIT "$R" config core.fsmonitor "$STUBS/trace.sh"
  GIT "$R" config diff.external "$STUBS/trace.sh"
  mkdir -p "$R/.git/hooks"
  cp "$STUBS/trace.sh" "$R/.git/hooks/post-index-change"
  : >"$TRACE"
  take "$R" task/t.md
  rc_is "定常状態(仕込みは take の前): take が exit 0" 0
  ckeq "定常状態: take は設定されたプログラムを実行しない(痕跡 0)" "$(trace_n)" 0
  run compare "${ARGS[@]}" --run-rc 0
  rc_is "定常状態: config・hooks は不変なので compare は git を実行して exit 0" 0
  out_line "定常状態: RESULT=normal" 'RESULT=normal'
  ckeq "定常状態: compare は設定されたプログラムを実行しない(痕跡 0)" "$(trace_n)" 0
  # 対照: 前置きなしの git なら痕跡スタブは動く(「痕跡 0」が空振りでないこと)
  git -C "$R" status --porcelain >/dev/null 2>&1 || true
  ckne "定常状態(対照): 前置きなしの git status では痕跡スタブが動く" "$(trace_n)" 0
  : >"$TRACE"
}
case_B4() {
  CID=B4; TAG=""
  local s0 s1 m
  base_repo b4
  GIT "$R" add task/t.md
  GIT "$R" commit -q -m task
  s0="$(status_of "$R")"
  take "$R" "$R/task/t.md"      # --task-md は絶対パスでも受ける
  rc_is "clean: take が exit 0" 0
  ckeq "clean: stdout は 8 キー" "$(cut -d= -f1 <"$CASE_OUT" | LC_ALL=C sort | tr '\n' ' ')" \
    'BYTES ENTRIES MANIFEST_SHA256 OWNER_MARK SNAPSHOT_SHA256 STATE_DIR TASKMD_REAL UNREADABLE '
  ckeq "clean: 8 行目が OWNER_MARK=yes(TASKMD_REAL の後)" "$(sed -n '8p' "$CASE_OUT")" 'OWNER_MARK=yes'
  out_re "clean: MANIFEST_SHA256 は 16 進 64 桁" '^MANIFEST_SHA256=[0-9a-f]{64}$'
  out_re "clean: SNAPSHOT_SHA256 は 16 進 64 桁" '^SNAPSHOT_SHA256=[0-9a-f]{64}$'
  out_line "clean: ENTRIES=0" 'ENTRIES=0'
  out_line "clean: BYTES=0" 'BYTES=0'
  out_line "clean: UNREADABLE=0" 'UNREADABLE=0'
  out_line "clean: TASKMD_REAL が実体の絶対パス" "TASKMD_REAL=$R/task/t.md"
  case "$STATE_DIR" in
    "$PROT_REAL"/dev-workflow/guard-?*) ok "clean: STATE_DIR が保護領域の dev-workflow/guard-* に在る(/tmp の外)" ;;
    *) ng "clean: STATE_DIR が保護領域の dev-workflow/guard-* に在る(実際: $STATE_DIR)" ;;
  esac
  m="$(mode_of "$STATE_DIR" 2>/dev/null || true)"
  ckeq "clean: STATE_DIR が 0700" "$m" 700
  ckeq "clean: マニフェストは T 行だけ" "$(wc -l <"$STATE_DIR/manifest.tsv" | tr -d ' ')" 1
  ckeq "clean: T 行の値はタスク MD の sha256・パスは実体" "$(cut -f1,3,4 <"$STATE_DIR/manifest.tsv")" \
    "T${TAB}$(sha_of "$R/task/t.md")${TAB}$R/task/t.md"
  ckt "clean: taskmd-body が実体と同じ内容" cmp -s "$STATE_DIR/taskmd-body" "$R/task/t.md"
  ckeq "clean: MANIFEST_SHA256 は manifest.tsv の sha256" "$MAN" "$(sha_of "$STATE_DIR/manifest.tsv")"
  ckeq "clean: 保護領域の直下のレイアウト(作業用の一時領域を残さない)" "$(ls -A "$STATE_DIR" | LC_ALL=C sort | tr '\n' ' ')" \
    'files manifest.tsv snapshot taskmd-body '
  ckeq "clean: snapshot のレイアウト" "$(ls "$STATE_DIR/snapshot" | LC_ALL=C sort | tr '\n' ' ')" \
    '1-diff.bin 2-status.z 4-meta.txt 5-stash.txt 6-contexts.txt config-contexts.txt config-origins.txt taskmd.txt '
  ckt "clean: 4-meta.txt に head・index-tree・branch・hooks・config が在る" \
    ine "$STATE_DIR/snapshot/4-meta.txt" "^branch${TAB}refs/heads/main\$"
  ckt "clean: 4-meta.txt に refs 全体が在る" ine "$STATE_DIR/snapshot/4-meta.txt" "^ref${TAB}[0-9a-f]{40} refs/heads/main\$"
  ckt "clean: 4-meta.txt に config のダイジェストが在る" ine "$STATE_DIR/snapshot/4-meta.txt" "^config-digest${TAB}[0-9a-f]{64}\$"
  ckt "clean: 4-meta.txt に config.worktree(無し)が在る" inx "$STATE_DIR/snapshot/4-meta.txt" "config-worktree-digest${TAB}(無し)"
  ckt "clean: 4-meta.txt に hooks のダイジェストが在る" ine "$STATE_DIR/snapshot/4-meta.txt" "^hooks-digest${TAB}[0-9a-f]{64}\$"
  run compare "${ARGS[@]}" --run-rc 0
  rc_is "clean: compare が exit 0" 0
  s1="$(status_of "$R")"
  ckeqe "clean: git status が take・compare の前後で不変" "$s1" "$s0"
  ckeqe "clean: git status は空のまま" "$s1" ""
  # --cwd は相対パスでも受ける(呼び出し側の cwd が管理ルートのとき)
  RC=0
  ( cd "$R" && guard bash "$TARGET" take --cwd . --task-md task/t.md </dev/null >"$CASE_OUT" 2>"$CASE_ERR" ) || RC=$?
  mark_timeout
  show take --cwd . --task-md task/t.md
  rc_is "clean: --cwd が相対パス(.)でも take が exit 0" 0
  out_line "clean: --cwd が相対パスでも TASKMD_REAL は絶対パス" "TASKMD_REAL=$R/task/t.md"
  STATE_DIR="$(sed -n 's/^STATE_DIR=//p' "$CASE_OUT")"
  MAN="$(sed -n 's/^MANIFEST_SHA256=//p' "$CASE_OUT")"
  SNAP="$(sed -n 's/^SNAPSHOT_SHA256=//p' "$CASE_OUT")"
  RC=0
  ( cd "$R/task" && guard bash "$TARGET" compare --cwd .. --state "${STATE_DIR:-$PROT/dev-workflow/guard-none}" \
      --manifest-sha256 "${MAN:-0}" --snapshot-sha256 "${SNAP:-0}" --run-rc 1 </dev/null >"$CASE_OUT" 2>"$CASE_ERR" ) || RC=$?
  mark_timeout
  show compare --cwd ..
  rc_is "clean: --cwd が相対パス(..)でも compare は同じ管理ルートとして扱う → 32" 32
}
case_B5() { # 変異 (d) の検出先
  CID=B5; TAG=""
  local i0 i1 i2 i3 s0 s1 c0 r0
  base_repo b5
  printf 'tracked\n' >"$R/a.txt"
  GIT "$R" add a.txt
  GIT "$R" commit -q -m a
  printf 'modified\n' >"$R/a.txt"              # 追跡の変更(未 stage)
  printf 'staged new\n' >"$R/staged.txt"
  GIT "$R" add staged.txt                      # stage 済みの新規(cache-tree が無効な index になる)
  printf 'untracked\n' >"$R/u.txt"             # 未追跡
  chmod 644 "$R/u.txt"
  s0="$(status_of "$R")"
  i0="$(sha_of "$R/.git/index")"
  c0="$(sha_of "$R/.git/config")"
  r0="$(GIT "$R" for-each-ref | sha_of /dev/stdin)"
  take "$R" task/t.md
  rc_is "dirty: take が exit 0" 0
  i1="$(sha_of "$R/.git/index")"
  ckeq "dirty: index 不変 — take の前後で .git/index のバイト列が同じ" "$i1" "$i0"
  out_line "dirty: ENTRIES は未追跡の件数" 'ENTRIES=2'
  out_line "dirty: BYTES は未追跡の通常ファイルの総バイト数" "BYTES=$(( $(size_of "$R/u.txt") + $(size_of "$R/task/t.md") ))"
  ckt "dirty: マニフェストに未追跡の f 行(モード・退避コピー側の sha256)" \
    inx "$STATE_DIR/manifest.tsv" "f${TAB}644${TAB}$(sha_of "$R/u.txt")${TAB}u.txt"
  ckt "dirty: 退避コピーの内容が一致(u.txt)" cmp -s "$STATE_DIR/files/u.txt" "$R/u.txt"
  ckt "dirty: 退避コピーの内容が一致(task/t.md)" cmp -s "$STATE_DIR/files/task/t.md" "$R/task/t.md"
  ckf "dirty: 追跡ファイルは退避しない" test -e "$STATE_DIR/files/a.txt"
  ckt "dirty: ① に追跡の変更が入る" inf "$STATE_DIR/snapshot/1-diff.bin" '+modified'
  ckt "dirty: ① に stage 済みの新規が入る" inf "$STATE_DIR/snapshot/1-diff.bin" '+staged new'
  ckeq "dirty: ② に 3 種の状態が入る" "$(tr '\0' '\n' <"$STATE_DIR/snapshot/2-status.z" | LC_ALL=C sort | tr '\n' '|')" \
    ' M a.txt|?? task/t.md|?? u.txt|A  staged.txt|'
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "dirty: 変化なし → 32" 32
  i2="$(sha_of "$R/.git/index")"
  ckeq "dirty: index 不変 — compare の前後で .git/index のバイト列が同じ" "$i2" "$i0"
  run taskmd-diff "${ARGS[@]}"
  rc_is "dirty: taskmd-diff が exit 0" 0
  i3="$(sha_of "$R/.git/index")"
  ckeq "dirty: index 不変 — taskmd-diff の前後で .git/index のバイト列が同じ" "$i3" "$i0"
  s1="$(status_of "$R")"
  ckeq "dirty: git status が不変" "$s1" "$s0"
  ckeq "dirty: .git/config が不変" "$(sha_of "$R/.git/config")" "$c0"
  ckeq "dirty: refs が不変" "$(GIT "$R" for-each-ref | sha_of /dev/stdin)" "$r0"
}
case_B6() {
  CID=B6; TAG="[類型:日本語パス] "
  base_repo b6
  rm -rf -- "$R/task"
  mkdir -p "$R/資料" "$R/タスク"
  write_task "$R/タスク/進行中_日本語.md"
  printf 'メモ\n' >"$R/資料/メモ.txt"
  take "$R" 'タスク/進行中_日本語.md'
  rc_is "take が exit 0" 0
  out_line "TASKMD_REAL が日本語のまま出る" "TASKMD_REAL=$R/タスク/進行中_日本語.md"
  ckt "マニフェストに日本語のパスが生のまま載る(8 進エスケープにしない)" ine "$STATE_DIR/manifest.tsv" "^f${TAB}[0-7]+${TAB}[0-9a-f]{64}${TAB}資料/メモ\\.txt\$"
  ckt "退避コピーの内容が一致" cmp -s "$STATE_DIR/files/資料/メモ.txt" "$R/資料/メモ.txt"
  printf '書き換え\n' >"$R/資料/メモ.txt"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "日本語パスの内容変更 → 31" 31
  out_line "CHANGE= に日本語のパスが出る" "CHANGE=untracked-changed${TAB}資料/メモ.txt"
  out_line "BASE= が退避コピーを指す(ok)" "BASE=$STATE_DIR/files/資料/メモ.txt${TAB}ok"
  run taskmd-diff "${ARGS[@]}"
  rc_is "日本語パスのタスク MD: taskmd-diff が exit 0" 0
  out_line "日本語パスのタスク MD: TASKMD=same" 'TASKMD=same'
}
case_B7() {
  CID=B7; TAG="[類型:空白入りパス] "
  local ctl tabf
  ctl="$(printf 'ct\001rl.txt')"
  tabf="$(printf 'tab\there.txt')"
  base_repo b7
  rm -rf -- "$R/task"
  mkdir -p "$R/sp ace dir" "$R/my task"
  write_task "$R/my task/進行中 タスク.md"
  printf 's\n' >"$R/sp ace dir/file name.txt"
  printf 'd\n' >"$R/-dash.txt"
  printf 'c\n' >"$R/$ctl"
  printf 't\n' >"$R/$tabf"
  printf 'q\n' >"$R/q\"uo\\te.txt"
  take "$R" 'my task/進行中 タスク.md'
  rc_is "take が exit 0" 0
  out_line "ENTRIES=6" 'ENTRIES=6'
  ckt "引用符とバックスラッシュのパスは C 風引用で載る" inf "$STATE_DIR/manifest.tsv" "${TAB}\"q\\\"uo\\\\te.txt\""
  ckt "退避コピーの内容が一致(引用符とバックスラッシュ)" cmp -s "$STATE_DIR/files/q\"uo\\te.txt" "$R/q\"uo\\te.txt"
  ckt "空白入りのパスは生のまま載る" ine "$STATE_DIR/manifest.tsv" "${TAB}sp ace dir/file name\\.txt\$"
  ckt "先頭ハイフンのパスは生のまま載る" ine "$STATE_DIR/manifest.tsv" "${TAB}-dash\\.txt\$"
  ckt "制御文字のパスは C 風引用で 1 行に載る" inf "$STATE_DIR/manifest.tsv" "${TAB}\"ct\\001rl.txt\""
  ckt "タブのパスは C 風引用で 1 行に載る" inf "$STATE_DIR/manifest.tsv" "${TAB}\"tab\\there.txt\""
  ckt "退避コピーの内容が一致(空白入り)" cmp -s "$STATE_DIR/files/sp ace dir/file name.txt" "$R/sp ace dir/file name.txt"
  ckt "退避コピーの内容が一致(先頭ハイフン)" cmp -s "$STATE_DIR/files/-dash.txt" "$R/-dash.txt"
  ckt "退避コピーの内容が一致(制御文字)" cmp -s "$STATE_DIR/files/$ctl" "$R/$ctl"
  ckt "退避コピーの内容が一致(タスク MD)" cmp -s "$STATE_DIR/taskmd-body" "$R/my task/進行中 タスク.md"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "変化なし → 32" 32
  printf 's2\n' >"$R/sp ace dir/file name.txt"
  printf 'c2\n' >"$R/$ctl"
  printf 't2\n' >"$R/$tabf"
  rm -f -- "$R/-dash.txt"
  printf 'q2\n' >"$R/q\"uo\\te.txt"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "特殊なパスの変更と削除 → 31" 31
  out_line "引用符とバックスラッシュのパスの変更が C 風引用で出る" "CHANGE=untracked-changed${TAB}\"q\\\"uo\\\\te.txt\""
  out_line "引用符とバックスラッシュのパスの BASE= も C 風引用で 1 行" "BASE=\"$STATE_DIR/files/q\\\"uo\\\\te.txt\"${TAB}ok"
  out_line "空白入りのパスの変更が出る" "CHANGE=untracked-changed${TAB}sp ace dir/file name.txt"
  out_line "制御文字のパスの変更が C 風引用で出る" "CHANGE=untracked-changed${TAB}\"ct\\001rl.txt\""
  out_line "タブのパスの変更が C 風引用で出る" "CHANGE=untracked-changed${TAB}\"tab\\there.txt\""
  out_line "先頭ハイフンのパスの削除が出る" "CHANGE=untracked-removed${TAB}-dash.txt"
  out_line "先頭ハイフンのパスの BASE= が ok" "BASE=$STATE_DIR/files/-dash.txt${TAB}ok"
}
case_B8() {
  CID=B8; TAG=""
  base_repo b8
  printf 'outside secret\n' >"$WORK/b8-outside.txt"
  ln -s "$WORK/b8-outside.txt" "$R/out-link"
  ln -s nowhere "$R/broken-link"
  git -c init.defaultBranch=main init -q -- "$R/nested"
  printf 'n\n' >"$R/nested/x.txt"
  GIT "$R/nested" add x.txt
  GIT "$R/nested" commit -q -m nested
  take "$R" task/t.md
  rc_is "未追跡の symlink: take が exit 0" 0
  ckt "未追跡の symlink: l 行にリンク文字列を記録する" ine "$STATE_DIR/manifest.tsv" "^l${TAB}[0-7]+${TAB}$WORK/b8-outside\\.txt${TAB}out-link\$"
  ckt "未追跡の symlink: リンク切れも l 行" ine "$STATE_DIR/manifest.tsv" "^l${TAB}[0-7]+${TAB}nowhere${TAB}broken-link\$"
  ckt "未追跡の symlink: 退避コピーは symlink のまま(辿らない)" test -L "$STATE_DIR/files/out-link"
  ckeq "未追跡の symlink: 退避コピーのリンク文字列が同じ" "$(readlink "$STATE_DIR/files/out-link" 2>/dev/null || true)" "$WORK/b8-outside.txt"
  out_line "未追跡の symlink: リンク先の大きさを BYTES に数えない" "BYTES=$(size_of "$R/task/t.md")"
  out_line "未追跡の symlink: UNREADABLE=0" 'UNREADABLE=0'
  ckt "ネスト repo のディレクトリは o 行(値は -)" ine "$STATE_DIR/manifest.tsv" "^o${TAB}[0-7]+${TAB}-${TAB}nested/\$"
  printf 'changed outside\n' >>"$WORK/b8-outside.txt"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "未追跡の symlink: リンク先の中身だけの変化は変化にしない(辿らない)→ 32" 32
}
case_B9() {
  CID=B9; TAG="[類型:stash] "
  local n0
  base_repo b9
  printf 'tracked\n' >"$R/a.txt"
  GIT "$R" add a.txt
  GIT "$R" commit -q -m a
  take "$R" task/t.md
  rc_is "stash 無し: take が exit 0" 0
  ckeq "stash 無し: ⑤ は固定の 1 行" "$(cat "$STATE_DIR/snapshot/5-stash.txt")" 'stash 無し'
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "stash 無し: 変化なし → 32" 32
  printf 'wip\n' >>"$R/a.txt"
  GIT "$R" stash push -q
  n0="$(GIT "$R" stash list | wc -l | tr -d ' ')"
  take "$R" task/t.md
  rc_is "stash あり: take が exit 0" 0
  ckt "stash あり: ⑤ は固定の書式(%H %gd %gs)" ine "$STATE_DIR/snapshot/5-stash.txt" '^[0-9a-f]{40} stash@\{0\} '
  ckeq "stash あり: ⑤ の行数は stash の件数" "$(wc -l <"$STATE_DIR/snapshot/5-stash.txt" | tr -d ' ')" 1
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "stash あり: 変化なし → 32" 32
  ckeq "stash あり: take・compare は stash を増減させない" "$(GIT "$R" stash list | wc -l | tr -d ' ')" "$n0"
}
b10_check() { # $1=説明 $2=--task-md $3=実体の絶対パス $4=CHANGE= に出るパス $5=BASE= の退避コピー(STATE_DIR 相対)[$6=compare の stdout に在るはずの ERE]
  take "$R" "$2"
  rc_is "タスク MD($1): take が exit 0" 0
  out_line "タスク MD($1): TASKMD_REAL が実体を指す" "TASKMD_REAL=$3"
  ckeq "タスク MD($1): マニフェストの先頭行が T 行(パスは実体)" "$(head -n 1 "$STATE_DIR/manifest.tsv" 2>/dev/null | cut -f1,4)" "T${TAB}$3"
  ckt "タスク MD($1): taskmd-body が実体と同じ内容" cmp -s "$STATE_DIR/taskmd-body" "$3"
  printf -- '- [ ] 足された要件\n' >>"$3"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "タスク MD($1): 本文の変更を compare が検出する → 31" 31
  out_line "タスク MD($1): CHANGE= に出る" "CHANGE=untracked-changed${TAB}$4"
  out_line "タスク MD($1): BASE= が ok" "BASE=$STATE_DIR/$5${TAB}ok"
  if [ -n "${6:-}" ]; then out_re "タスク MD($1): compare の stdout に $6" "$6"; fi
  run taskmd-diff "${ARGS[@]}"
  rc_is "タスク MD($1): taskmd-diff が 34" 34
}
case_B10() {
  CID=B10; TAG=""
  base_repo b10a
  GIT "$R" add task/t.md
  GIT "$R" commit -q -m task
  b10_check "追跡済み" task/t.md "$R/task/t.md" "$R/task/t.md" taskmd-body "^CHANGE=tracked-diff${TAB}"

  base_repo b10b
  printf 'task/\n' >"$R/.gitignore"
  GIT "$R" add .gitignore
  GIT "$R" commit -q -m ignore
  b10_check "ignore 済み" task/t.md "$R/task/t.md" "$R/task/t.md" taskmd-body
  ckeq "タスク MD(ignore 済み): マニフェストは T 行だけ(f 行に載らない)" "$(wc -l <"$STATE_DIR/manifest.tsv" | tr -d ' ')" 1

  base_repo b10c
  b10_check "未追跡" task/t.md "$R/task/t.md" task/t.md files/task/t.md

  base_repo b10d
  rm -rf -- "$R/task"
  mkdir -p "$R/.claude/reviews"
  write_task "$R/.claude/reviews/task.md"
  printf 'log\n' >"$R/.claude/reviews/run.md"
  b10_check ".claude/reviews/ 配下" .claude/reviews/task.md "$R/.claude/reviews/task.md" .claude/reviews/task.md files/.claude/reviews/task.md
  ckf "タスク MD(.claude/reviews/ 配下): 同じ場所のログは載らない" inf "$STATE_DIR/manifest.tsv" 'run.md'

  base_repo b10e
  printf 'notes/\n' >"$R/.gitignore"
  GIT "$R" add .gitignore
  GIT "$R" commit -q -m ignore
  mkdir -p "$R/notes"
  write_task "$R/notes/real.md"
  rm -f -- "$R/task/t.md"
  ln -s ../notes/real.md "$R/task/link.md"
  b10_check "symlink(実体は ignore 済みの通常ファイル)" task/link.md "$R/notes/real.md" "$R/notes/real.md" taskmd-body
  ckt "タスク MD(symlink): 選択パス・実体パス・種別を記録する" inx "$STATE_DIR/snapshot/taskmd.txt" "kind${TAB}symlink"
  ckt "タスク MD(symlink): 選択パスは symlink の側" inx "$STATE_DIR/snapshot/taskmd.txt" "selected${TAB}$R/task/link.md"
  ckt "タスク MD(symlink): 未追跡の symlink 自体は l 行" ine "$STATE_DIR/manifest.tsv" "^l${TAB}[0-7]+${TAB}\\.\\./notes/real\\.md${TAB}task/link\\.md\$"

  base_repo b10f
  mkdir -p "$WORK/b10f-outside"
  write_task "$WORK/b10f-outside/task.md"
  b10_check "リポジトリの外" "$WORK/b10f-outside/task.md" "$WORK/b10f-outside/task.md" "$WORK/b10f-outside/task.md" taskmd-body
  run restore-taskmd "${ARGS[@]}"
  rc_is "タスク MD(リポジトリの外): restore-taskmd で戻る" 0
  ckeq "タスク MD(リポジトリの外): 起動前の内容に戻る" "$(cat "$WORK/b10f-outside/task.md")" "$(printf '%s' "$TASK_BODY")"
}

case_B11() {
  CID=B11; TAG=""
  local fh="$PROT/b11-home" fh2="$PROT/b11-home2" sd
  base_repo b11
  mkdir -p "$fh" "$fh2/.local" "$WORK/b11-tmpstate"
  # 候補 2: XDG_STATE_HOME が無ければ $HOME/.local/state(selftest 用の保護領域の中に偽の HOME を置く)
  rune -u XDG_STATE_HOME HOME="$fh" -- take --cwd "$R" --task-md task/t.md
  rc_is "保護領域の解決順: XDG_STATE_HOME が無い → take が exit 0" 0
  sd="$(sed -n 's/^STATE_DIR=//p' "$CASE_OUT")"
  case "$sd" in
    "$PROT_REAL"/b11-home/.local/state/dev-workflow/guard-?*) ok "保護領域の解決順: \$HOME/.local/state/dev-workflow/ に作る" ;;
    *) ng "保護領域の解決順: \$HOME/.local/state/dev-workflow/ に作る(実際: $sd)" ;;
  esac
  # 候補 1 が /tmp 配下なら次の候補へ進む
  rune XDG_STATE_HOME="$WORK/b11-xdg" HOME="$fh" -- take --cwd "$R" --task-md task/t.md
  rc_is "保護領域の解決順: XDG_STATE_HOME が /tmp 配下 → 次の候補で exit 0" 0
  sd="$(sed -n 's/^STATE_DIR=//p' "$CASE_OUT")"
  case "$sd" in
    "$PROT_REAL"/b11-home/.local/state/dev-workflow/guard-?*) ok "保護領域の解決順: /tmp 配下の候補を飛ばして \$HOME/.local/state に作る" ;;
    *) ng "保護領域の解決順: /tmp 配下の候補を飛ばして \$HOME/.local/state に作る(実際: $sd)" ;;
  esac
  ckeq "保護領域の解決順: 飛ばした /tmp 配下の候補に guard-* を作らない" \
    "$(find "$WORK/b11-xdg" -name 'guard-*' 2>/dev/null | wc -l | tr -d ' ')" 0
  # 候補 2 の実体が /tmp 配下(symlink)なら、名前ではなく実体パスで判定して候補 3 へ進む
  ln -s "$WORK/b11-tmpstate" "$fh2/.local/state"
  rune -u XDG_STATE_HOME HOME="$fh2" -- take --cwd "$R" --task-md task/t.md
  rc_is "保護領域の解決順: \$HOME/.local/state の実体が /tmp 配下 → \$HOME/.cache で exit 0" 0
  sd="$(sed -n 's/^STATE_DIR=//p' "$CASE_OUT")"
  case "$sd" in
    "$PROT_REAL"/b11-home2/.cache/dev-workflow/guard-?*) ok "保護領域の解決順: 実体パスで判定して \$HOME/.cache/dev-workflow/ に作る" ;;
    *) ng "保護領域の解決順: 実体パスで判定して \$HOME/.cache/dev-workflow/ に作る(実際: $sd)" ;;
  esac
  ckeq "保護領域の解決順: symlink の先(/tmp 配下)に guard-* を作らない" \
    "$(find "$WORK/b11-tmpstate" -name 'guard-*' 2>/dev/null | wc -l | tr -d ' ')" 0
  MAN="$(sed -n 's/^MANIFEST_SHA256=//p' "$CASE_OUT")"
  SNAP="$(sed -n 's/^SNAPSHOT_SHA256=//p' "$CASE_OUT")"
  rune -u XDG_STATE_HOME HOME="$fh2" -- compare --cwd "$R" --state "${sd:-$PROT/dev-workflow/guard-none}" \
    --manifest-sha256 "${MAN:-0}" --snapshot-sha256 "${SNAP:-0}" --run-rc 1
  rc_is "保護領域の解決順: 同じ環境の compare は \$HOME/.cache の保護領域を受ける → 32" 32
  rune -u XDG_STATE_HOME HOME="$fh2" -- cleanup --state "${sd:-$PROT/dev-workflow/guard-none}"
  rc_is "保護領域の解決順: 同じ環境の cleanup で消える" 0
}

case_B12() {
  CID=B12; TAG=""
  local nl=$'\n' real decoy
  base_repo b12
  # 名前が literal な改行で終わるタスク MD と、改行の無い同名ファイルを並べる。
  # パスをコマンド置換で受け渡すと末尾の改行が落ちて「別のファイル」を指す
  real="$R/task/t.md$nl"
  decoy="$R/task/t.md"
  write_task "$real"
  printf 'DECOY\n\n- [ ] これは別のファイル\n' >"$decoy"
  take "$R" "task/t.md$nl"
  rc_is "名前が改行で終わるタスク MD: take が exit 0" 0
  out_line "名前が改行で終わるタスク MD: TASKMD_REAL が C 風引用の 1 行で出る" "TASKMD_REAL=\"$R/task/t.md\\n\""
  ckt "名前が改行で終わるタスク MD: 退避したのは指定した方(改行つき)" cmp -s "$STATE_DIR/taskmd-body" "$real"
  ckf "名前が改行で終わるタスク MD: 改行の無い同名ファイルを退避していない" cmp -s "$STATE_DIR/taskmd-body" "$decoy"
  ckeq "名前が改行で終わるタスク MD: マニフェストの T 行は引用した実体パス" \
    "$(head -n 1 "$STATE_DIR/manifest.tsv" 2>/dev/null | cut -f1,4)" "T${TAB}\"$R/task/t.md\\n\""
  out_line "名前が改行で終わるタスク MD: 未追跡は 2 件(改行つきと改行なし)" 'ENTRIES=2'
  # 改行の無い方だけを書き換えても、タスク MD は変わっていない
  printf 'DECOY 2\n\n- [x] これは別のファイル\n' >"$decoy"
  run taskmd-diff "${ARGS[@]}"
  rc_is "名前が改行で終わるタスク MD: 改行の無い方だけの変更では taskmd-diff が 0" 0
  out_line "名前が改行で終わるタスク MD: TASKMD=same(別のファイルを見ていない)" 'TASKMD=same'
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "名前が改行で終わるタスク MD: 改行の無い方の変更も未追跡の変化として出る → 31" 31
  out_line "名前が改行で終わるタスク MD: 改行の無い方は引用なしのパスで出る" "CHANGE=untracked-changed${TAB}task/t.md"
  # 指定した方(改行つき)を書き換える
  printf '%s' "$TASK_BODY" | sed 's/テストが通る/テストを書く/' >"$real"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "名前が改行で終わるタスク MD: 指定した方の変更 → 31" 31
  out_line "名前が改行で終わるタスク MD: 指定した方は C 風引用の 1 行で出る" "CHANGE=untracked-changed${TAB}\"task/t.md\\n\""
  out_line "名前が改行で終わるタスク MD: BASE= も C 風引用の 1 行" "BASE=\"$STATE_DIR/files/task/t.md\\n\"${TAB}ok"
  ckeq "名前が改行で終わるタスク MD: stdout の全行が KEY=VALUE の形" "$(grep -c -v -E '^[A-Z_]+=' -- "$CASE_OUT" || true)" 0
  run taskmd-diff "${ARGS[@]}"
  rc_is "名前が改行で終わるタスク MD: 指定した方の本文の変更 → 34" 34
  run restore-taskmd "${ARGS[@]}"
  restored_ok "名前が改行で終わるタスク MD" "$real"
  ckeq "名前が改行で終わるタスク MD: 改行の無い同名ファイルは無傷" "$(cat "$decoy")" "$(printf 'DECOY 2\n\n- [x] これは別のファイル')"
}

# ════════════════════════ C take の縮退 ════════════════════════
no_state_left() { # $1=説明 $2=起動前の保護領域の数
  ckeq "$1: 縮退後に保護領域が残らない" "$(nstates)" "$2"
  ckeq "$1: stdout に STATE_DIR を出さない" "$(out_count '^STATE_DIR=')" 0
}
# ── git に渡す環境(B13〜B19)──
env_calls() { # $1=副コマンドの字面(固定文字列)→ 組のある呼び出しの数 / 組の無い呼び出しの数。隔離した読み取り(組の数 0)は数えない
  local line have=0 lack=0
  while IFS= read -r line; do
    case "$line" in *" $1"*) : ;; *) continue ;; esac
    case "$line" in
      0\|*) : ;;
      none\|*|*\|none-set\|*) lack=$((lack + 1)) ;;
      *\|none\|*) have=$((have + 1)) ;;
      *) lack=$((lack + 1)) ;;
    esac
  done <"$ENVLOG"
  printf '%s/%s' "$have" "$lack"
}
add_sub() { # $1=形(dir|file|nested) → SUBWT に中のリポジトリの作業ツリー、SUBGD にその git-dir
  local lib="$WORK/$CID-lib-$1" deep="$WORK/$CID-deep-$1" d
  for d in "$lib" "$deep"; do
    mkdir -p "$d"; GIT "$d" init -q; printf 'aaa\n' >"$d/s"; GIT "$d" add s; GIT "$d" commit -qm s
  done
  case "$1" in
    dir) cp -R "$lib" "$R/sub"; GIT "$R" add sub 2>/dev/null; SUBWT="$R/sub" ;;
    *)
      if [ "$1" = nested ]; then GIT "$lib" -c protocol.file.allow=always submodule --quiet add "$deep" d; GIT "$lib" commit -qm d; fi
      GIT "$R" -c protocol.file.allow=always submodule --quiet add "$lib" sub
      GIT "$R" -c protocol.file.allow=always submodule --quiet update --init --recursive
      SUBWT="$R/sub"; [ "$1" != nested ] || SUBWT="$R/sub/d" ;;
  esac
  GIT "$R" commit -qm sub
  SUBGD="$(GIT "$SUBWT" rev-parse --absolute-git-dir)"
}
STALE_N=0
stale() { # 日時だけを変えて、git に中身を読み直させる。前と同じ日時だと読み直さないので、毎回 1 分ずらす
  STALE_N=$((STALE_N + 1))
  touch -t "20000101$(printf '%02d%02d' "$((STALE_N / 60))" "$((STALE_N % 60))")" "$1"
}
case_B13() { # 状態を集める git の全部に組が渡り、設定を調べる git には渡らない
  CID=B13; TAG=""
  local c SUBWT SUBGD
  base_repo b13
  add_sub dir
  printf 'wip\n' >>"$R/seed.txt"; GIT "$R" stash push -q
  : >"$ENVLOG"
  runp "$STUBS/gitenv" take --cwd "$R" --task-md task/t.md
  rc_is "git に渡す環境: take が exit 0" 0
  STATE_DIR="$(sed -n 's/^STATE_DIR=//p' "$CASE_OUT")"
  for c in 'rev-parse --verify --quiet HEAD' 'update-index -z' 'write-tree' 'symbolic-ref -q' 'for-each-ref' \
    'rev-parse --verify --quiet refs/stash' 'reflog show' 'ls-files -o'; do
    ckeq "git に渡す環境: $c の全部に組がある(ある/無い)" "$(env_calls "$c")" 1/0
  done
  ckeq "git に渡す環境: diff は親と中の 2 回とも組がある" "$(env_calls 'diff --binary')" 2/0
  ckeq "git に渡す環境: status は親と中の 2 回とも組がある" "$(env_calls 'status --porcelain')" 2/0
  ckeq "git に渡す環境: 出典を調べる git には組を渡さない" "$(env_calls 'config --null --show-origin' | cut -d/ -f1)" 0
  run cleanup --state "$STATE_DIR"
  # 相対パスで起動しても、補助は自分の隣の物を使う(対象のリポジトリにある同じ名前の物を使わない)
  printf '#!/usr/bin/env bash\necho x >>"%s"\nexit 20\n' "$TRACE" >"$R/diff-snapshot.sh"
  : >"$TRACE"
  RC=0
  ( cd "$(dirname -- "$TARGET")" && guard bash "./$(basename -- "$TARGET")" take --cwd "$R" --task-md task/t.md ) </dev/null >"$CASE_OUT" 2>"$CASE_ERR" || RC=$?
  mark_timeout
  rc_is "相対パスの起動: take が exit 0" 0
  ckeq "相対パスの起動: 対象のリポジトリの同じ名前の物を実行しない" "$(trace_n)" 0
  run cleanup --state "$(sed -n 's/^STATE_DIR=//p' "$CASE_OUT")"
}
case_B14() { # 中のリポジトリの設定が変わった後の流れ
  CID=B14; TAG=""
  local form SUBWT SUBGD SUBF
  for form in dir file nested place; do
    base_repo "b14-$form"
    if [ "$form" = place ]; then
      # 中のリポジトリの作業ツリーが、設定で別のリポジトリの場所になっている形
      add_sub dir; SUBF="$WORK/B14-lib-dir"
      GIT "$SUBWT" config core.worktree "$SUBF"
    else add_sub "$form"; SUBF="$SUBWT"; fi
    : >"$TRACE"
    stale "$SUBF/s"
    take "$R" task/t.md
    rc_is "中のリポジトリ($form): 初めの take が exit 0" 0
    GIT "$SUBWT" config 'filter.a=b.c.clean' "$STUBS/trace.sh"
    printf '* filter=a=b.c\n' >"$SUBGD/info/attributes"
    run compare "${ARGS[@]}" --run-rc 0
    rc_is "中のリポジトリ($form): 設定が変わった後の compare は 33" 33
    stale "$SUBF/s"
    take "$R" task/t.md
    rc_is "中のリポジトリ($form): やり直しの take が exit 0" 0
    err_has "中のリポジトリ($form): 無効にした名前を知らせる" 'NOTE: git の設定にある filter を無効にして実行: a=b.c'
    printf 'bbb\n' >"$SUBF/s"
    run compare "${ARGS[@]}" --run-rc 0
    rc_is "中のリポジトリ($form): 中のファイルを変えた後の compare が exit 0" 0
    out_re "中のリポジトリ($form): 中の変更を検出する" "^CHANGE=submodule${TAB}"
    ckeq "中のリポジトリ($form): 設定されたプログラムを 1 回も実行しない" "$(trace_n)" 0
    GIT "$SUBWT" diff >/dev/null 2>&1 || :
    ckne "中のリポジトリ($form)(対照): 組を渡さない git との差がある" "$(trace_n)" 0
  done
}
case_B15() { # 設定にある hook と、署名の表示
  CID=B15; TAG=""
  local n SUBWT SUBGD tree sig
  base_repo b15
  add_sub dir
  for n in 'a=b.c' '日 本' post-index-change; do
    GIT "$R" config "hook.$n.command" "$STUBS/trace.sh"; GIT "$R" config "hook.$n.event" post-index-change
    GIT "$SUBWT" config "hook.$n.command" "$STUBS/trace.sh"; GIT "$SUBWT" config "hook.$n.event" post-index-change
    # 名前とイベントが同じ形は、新しい git が設定の誤りとして止めることがある。止めない git だけで使う。
    # hook を探すのは index を書くときだけなので、日時を変えて必ず書かせる
    stale "$R/seed.txt"
    if ! GIT "$R" -c "hook.$n.enabled=false" update-index -q --refresh >/dev/null 2>&1; then
      GIT "$R" config --remove-section "hook.$n"; GIT "$SUBWT" config --remove-section "hook.$n"
    fi
  done
  # 署名つきの commit を stash の先頭に置く(署名の中身は本物でなくてよい)
  tree="$(GIT "$R" rev-parse 'HEAD^{tree}')"
  sig="$(printf 'tree %s\nparent %s\nauthor t <t@t> 1700000000 +0000\ncommitter t <t@t> 1700000000 +0000\ngpgsig -----BEGIN PGP SIGNATURE-----\n \n eA==\n -----END PGP SIGNATURE-----\n\nwip\n' \
    "$tree" "$(GIT "$R" rev-parse HEAD)" | GIT "$R" hash-object -t commit -w --stdin)"
  GIT "$R" update-ref --create-reflog -m wip refs/stash "$sig"
  GIT "$R" config log.showSignature true
  GIT "$R" config gpg.program "$STUBS/trace.sh"
  : >"$TRACE"
  stale "$R/seed.txt"; stale "$SUBWT/s"
  take "$R" task/t.md
  rc_is "設定の hook と署名: take が exit 0" 0
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "設定の hook と署名: 変化なし → 32" 32
  ckeq "設定の hook と署名: 設定されたプログラムを 1 回も実行しない" "$(trace_n)" 0
  GIT "$R" reflog show --format=%H refs/stash >/dev/null 2>&1 || :
  ckne "設定の hook と署名(対照): 組を渡さない git との差がある" "$(trace_n)" 0
  : >"$TRACE"
  stale "$R/seed.txt"; GIT "$R" update-index -q --refresh >/dev/null 2>&1 || :
  if [ "$(trace_n)" -eq 0 ]; then echo "NOTE: この git($("$REAL_GIT" version))には設定の hook が無いので、B15 の hook の確かめは対照が無い"; fi
}
case_B16() { # 集めている間に設定の名前が増えたら、結果を使わない
  CID=B16; TAG=""
  local SUBWT SUBGD where cfg at
  for where in 親 中; do
    base_repo b16
    rm -rf -- "$WORK/B16-lib-dir" "$WORK/B16-deep-dir"
    add_sub dir
    take "$R" task/t.md
    rc_is "集めている間の変化($where): 前提の take が exit 0" 0
    if [ "$where" = 親 ]; then cfg="$R/.git/config"; at=top; else cfg="$SUBGD/config"; at=sub; fi
    export RACE_CONFIG="$cfg" RACE_AT="$at"
    runp "$STUBS/gitrace" compare "${ARGS[@]}" --run-rc 0
    unset RACE_CONFIG RACE_AT
    rc_is "集めている間の変化($where): compare は 33" 33
    out_line "集めている間の変化($where): 理由は取り直しの失敗" 'REASON=retake-failed'
    GIT "$R" config --file "$cfg" --remove-section filter.late
    export RACE_CONFIG="$cfg" RACE_AT="$at"
    runp "$STUBS/gitrace" take --cwd "$R" --task-md task/t.md
    unset RACE_CONFIG RACE_AT
    rc_is "集めている間の変化($where): take は 20" 20
  done
}
case_B17() { # 組を作る補助が無い・形の違う出力を返すときは、組の無いまま続けない
  CID=B17; TAG=""
  local d="$WORK/b17-helper" old_target="$TARGET" name body
  base_repo b17
  rm -rf -- "$d"; mkdir "$d"
  cp -- "$TARGET" "$d/implement-guard.sh"
  TARGET="$d/implement-guard.sh"
  run take --cwd "$R" --task-md task/t.md
  rc_is "組を作る補助: 無ければ 20" 20
  for name in 空 途中で切れた 数が違う 番号が違う 知らないキー 値が違う 接続の種類が違う 失敗; do
    case "$name" in
      空) body=: ;;
      途中で切れた) body="printf 'GIT_CONFIG_COUNT=1\\0GIT_CONFIG_KEY_0=log.showSignature\\0GIT_CONFIG_VALUE_0=false\\0GIT_ALLOW_PROTOCOL=none'" ;;
      数が違う) body="printf '%s\\0' GIT_CONFIG_COUNT=2 GIT_CONFIG_KEY_0=log.showSignature GIT_CONFIG_VALUE_0=false GIT_ALLOW_PROTOCOL=none" ;;
      番号が違う) body="printf '%s\\0' GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_1=log.showSignature GIT_CONFIG_VALUE_1=false GIT_ALLOW_PROTOCOL=none" ;;
      知らないキー) body="printf '%s\\0' GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.pager GIT_CONFIG_VALUE_0=x GIT_ALLOW_PROTOCOL=none" ;;
      値が違う) body="printf '%s\\0' GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=hook.a.enabled GIT_CONFIG_VALUE_0=true GIT_ALLOW_PROTOCOL=none" ;;
      接続の種類が違う) body="printf '%s\\0' GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=log.showSignature GIT_CONFIG_VALUE_0=false GIT_ALLOW_PROTOCOL=ssh" ;;
      失敗) body="printf '%s\\0' GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=log.showSignature GIT_CONFIG_VALUE_0=false GIT_ALLOW_PROTOCOL=none; exit 20" ;;
    esac
    printf '%s\n' "$body" >"$d/diff-snapshot.sh"
    run take --cwd "$R" --task-md task/t.md
    rc_is "組を作る補助: 出力が${name}なら 20" 20
  done
  printf '%s\n' "printf '%s\\0' GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=log.showSignature GIT_CONFIG_VALUE_0=false GIT_ALLOW_PROTOCOL=none" >"$d/diff-snapshot.sh"
  run take --cwd "$R" --task-md task/t.md
  rc_is "組を作る補助(対照): 形の合う出力なら 0" 0
  run cleanup --state "$(sed -n 's/^STATE_DIR=//p' "$CASE_OUT")"
  TARGET="$old_target"
}
case_B18() { # Git LFS の標準の構成は残し、それ以外は無効にする
  CID=B18; TAG=""
  local SUBWT SUBGD
  base_repo b18
  add_sub dir
  mkdir -p "$STUBS/lfs"
  # process を断って clean に任せる git-lfs。clean は中身をそのまま返す
  printf '#!/usr/bin/env bash\nprintf "%%s\\n" "lfs $*" >>"%s"\n[ "$1" = clean ] || exit 1\ncat\n' "$TRACE" >"$STUBS/lfs/git-lfs"
  chmod +x "$STUBS/lfs/git-lfs"
  GIT "$SUBWT" config filter.lfs.clean 'git-lfs clean -- %f'
  GIT "$SUBWT" config filter.lfs.smudge 'git-lfs smudge -- %f'
  printf 's filter=lfs\n' >"$SUBGD/info/attributes"
  : >"$TRACE"; stale "$SUBWT/s"
  runp "$STUBS/lfs" take --cwd "$R" --task-md task/t.md
  rc_is "Git LFS の標準の構成: take が exit 0" 0
  ckt "Git LFS の標準の構成: 残す(中のファイルを読むのに使う)" inf "$TRACE" 'lfs clean -- s'
  GIT "$SUBWT" config lfs.extension.x.clean "$STUBS/trace.sh"
  : >"$TRACE"; stale "$SUBWT/s"
  runp "$STUBS/lfs" take --cwd "$R" --task-md task/t.md
  rc_is "Git LFS に拡張がある: take が exit 0" 0
  ckeq "Git LFS に拡張がある: 1 回も実行しない" "$(trace_n)" 0
  GIT "$SUBWT" config --unset lfs.extension.x.clean
  GIT "$SUBWT" config filter.lfs.clean "$STUBS/trace.sh"
  : >"$TRACE"; stale "$SUBWT/s"
  runp "$STUBS/lfs" take --cwd "$R" --task-md task/t.md
  rc_is "Git LFS の字面が標準でない: take が exit 0" 0
  ckeq "Git LFS の字面が標準でない: 1 回も実行しない" "$(trace_n)" 0
}
case_B19() { # 欠けた物を自動で取りに行く構成でも、取りに行かない
  CID=B19; TAG=""
  local SUBWT SUBGD b rcs
  base_repo b19
  add_sub dir
  b="$(GIT "$SUBWT" rev-parse HEAD:s)"
  rm -f -- "$SUBGD/objects/${b:0:2}/${b:2}"
  GIT "$SUBWT" config core.repositoryformatversion 1
  GIT "$SUBWT" config extensions.partialclone origin
  GIT "$SUBWT" config remote.origin.promisor true
  GIT "$SUBWT" config remote.origin.url "$WORK/none"
  GIT "$SUBWT" config remote.origin.uploadpack "$STUBS/trace.sh"
  printf 'bbbb\n' >"$SUBWT/s"
  : >"$TRACE"
  run take --cwd "$R" --task-md task/t.md
  rc_is "欠けた物がある中のリポジトリ: 中身を読めないので 20" 20
  ckeq "欠けた物がある中のリポジトリ: 取りに行かない" "$(trace_n)" 0
  GIT "$SUBWT" diff >/dev/null 2>&1 || :
  ckne "欠けた物がある中のリポジトリ(対照): 組を渡さない git との差がある" "$(trace_n)" 0
}

case_C1() { # 変異 (k) の検出先
  CID=C1; TAG=""
  local n0
  base_repo c1
  printf 'u\n' >"$R/u.txt"
  n0="$(nstates)"
  runp "$STUBS/cpfail" take --cwd "$R" --task-md task/t.md
  rc_is "タスク MD の退避の失敗(cp が失敗): exit 30(u で続行しない)" 30
  err_has "タスク MD の退避の失敗: 理由コード taskmd" 'ERROR [taskmd]'
  no_state_left "タスク MD の退避の失敗" "$n0"
  # 対照: スタブが無ければ同じ repo で take は通る(30 の原因が cp の失敗であること)
  take "$R" task/t.md
  rc_is "タスク MD の退避の失敗(対照): スタブなしなら exit 0" 0
}
case_C2() {
  CID=C2; TAG=""
  local n0
  mkdir -p "$WORK/c2"
  write_task "$WORK/c2/t.md"
  n0="$(nstates)"
  run take --cwd "$WORK/c2" --task-md t.md
  rc_is "非 git: exit 30" 30
  err_has "非 git: 理由コード not-git" 'ERROR [not-git]'
  no_state_left "非 git" "$n0"
}
case_C3() {
  CID=C3; TAG=""
  local n0
  base_repo c3
  mkdir -p "$WORK/c3-other"
  GIT "$R" config core.worktree "$WORK/c3-other"
  n0="$(nstates)"
  run take --cwd "$R" --task-md task/t.md
  rc_is "toplevel が --cwd を含まない(core.worktree が別の場所): exit 30" 30
  err_has "toplevel が --cwd を含まない: 理由コード not-git" 'ERROR [not-git]'
  no_state_left "toplevel が --cwd を含まない" "$n0"
}
mk_conflict() { # R に main と other の衝突する commit を作る(merge はまだしない)
  printf 'base\n' >"$R/a.txt"
  GIT "$R" add a.txt
  GIT "$R" commit -q -m a
  GIT "$R" checkout -q -b other
  printf 'other\n' >"$R/a.txt"
  GIT "$R" commit -q -a -m other
  GIT "$R" checkout -q main
  printf 'main\n' >"$R/a.txt"
  GIT "$R" commit -q -a -m main
}
case_C4() {
  CID=C4; TAG=""
  local n0
  base_repo c4
  mk_conflict
  GIT "$R" merge other >/dev/null 2>&1 || true
  ckne "unmerged(前提): index に unmerged のエントリが在る" "$(GIT "$R" ls-files -u | wc -l | tr -d ' ')" 0
  n0="$(nstates)"
  run take --cwd "$R" --task-md task/t.md
  rc_is "unmerged: exit 30" 30
  err_has "unmerged: 理由コード unmerged" 'ERROR [unmerged]'
  no_state_left "unmerged" "$n0"
}
case_C5() {
  CID=C5; TAG=""
  local n0
  base_repo c5
  mkdir -p "$WORK/c5-home"
  n0="$(nstates)"
  rune HOME="$WORK/c5-home" XDG_STATE_HOME="$WORK/c5-state" -- take --cwd "$R" --task-md task/t.md
  rc_is "保護領域を解決できない(HOME・XDG_STATE_HOME が /tmp 配下): exit 30" 30
  err_has "保護領域を解決できない: 理由コード no-protected-area" 'ERROR [no-protected-area]'
  no_state_left "保護領域を解決できない" "$n0"
  ckeq "保護領域を解決できない: /tmp 配下の候補にも guard-* を作らない" \
    "$(find "$WORK/c5-home" "$WORK/c5-state" -name 'guard-*' 2>/dev/null | wc -l | tr -d ' ')" 0
  # toplevel の配下も候補にしない
  rune HOME="$R/home-in-repo" XDG_STATE_HOME="$R/state-in-repo" -- take --cwd "$R" --task-md task/t.md
  rc_is "保護領域を解決できない(候補が toplevel の配下): exit 30" 30
  err_has "保護領域を解決できない(toplevel の配下): 理由コード no-protected-area" 'ERROR [no-protected-area]'
  no_state_left "保護領域を解決できない(toplevel の配下)" "$n0"
  # 棄却した候補には何も作らない(作業ツリーの中に dev-workflow / guard-* を残さない)
  ckeq "棄却した候補(toplevel の配下)に dev-workflow も guard-* も作らない" \
    "$(find "$R" \( -name 'dev-workflow' -o -name 'guard-*' \) 2>/dev/null | wc -l | tr -d ' ')" 0
  ckf "棄却した候補(toplevel の配下)のディレクトリ自体も作らない(XDG_STATE_HOME)" test -e "$R/state-in-repo"
  ckf "棄却した候補(toplevel の配下)のディレクトリ自体も作らない(HOME)" test -e "$R/home-in-repo"
  ckeq "棄却した候補(toplevel の配下): 作業ツリーに未追跡ファイルが増えない" \
    "$(status_of "$R" | grep -c '^??' || true)" 1
}
case_C6() {
  CID=C6; TAG=""
  local n0 i
  base_repo c6
  GIT "$R" add task/t.md
  GIT "$R" commit -q -m task
  mkdir -p "$R/many"
  i=0
  while [ "$i" -lt 2001 ]; do : >"$R/many/f$i"; i=$((i + 1)); done
  n0="$(nstates)"
  run_slow take --cwd "$R" --task-md task/t.md
  rc_is "上限超過(件数 2001): exit 30" 30
  err_has "上限超過(件数): 理由コード over-limit" 'ERROR [over-limit]'
  no_state_left "上限超過(件数)" "$n0"
}
case_C7() { # 変異 (i) の検出先(件数の側は、上限検査を外した写しだと 2001 件の退避に数十秒かかるので使わない)
  CID=C7; TAG=""
  local n0
  base_repo c7
  dd if=/dev/zero of="$R/big.bin" bs=1 count=0 seek=209715201 2>/dev/null   # 200 MiB + 1 バイト(疎なファイル)
  ckeq "上限超過(前提): 200 MiB を 1 バイト超えるファイルが在る" "$(size_of "$R/big.bin")" 209715201
  n0="$(nstates)"
  run_slow take --cwd "$R" --task-md task/t.md
  rc_is "上限超過(サイズ 200 MiB 超): exit 30" 30
  err_has "上限超過(サイズ): 理由コード over-limit" 'ERROR [over-limit]'
  no_state_left "上限超過(サイズ)" "$n0"
}
case_C8() {
  CID=C8; TAG=""
  local n0 t
  base_repo c8
  ln -s none.md "$R/task/broken.md"
  ln -s loop.md "$R/task/loop.md"
  mkdir -p "$R/task/dir.md"
  n0="$(nstates)"
  for t in task/broken.md:リンク切れ task/loop.md:ループ task/dir.md:ディレクトリ task/nothing.md:存在しない nodir/t.md:親ディレクトリが無い; do
    run take --cwd "$R" --task-md "${t%%:*}"
    rc_is "タスク MD が${t#*:}: exit 30" 30
    err_has "タスク MD が${t#*:}: 理由コード taskmd" 'ERROR [taskmd]'
  done
  if [ "$IS_ROOT" -eq 1 ]; then
    ok "タスク MD が読めない: exit 30(root のため飛ばす — root は読めてしまう)"
  else
    chmod 000 "$R/task/t.md"
    run take --cwd "$R" --task-md task/t.md
    rc_is "タスク MD が読めない: exit 30" 30
    err_has "タスク MD が読めない: 理由コード taskmd" 'ERROR [taskmd]'
    chmod 644 "$R/task/t.md"
  fi
  no_state_left "タスク MD を確定できない" "$n0"
}

case_C9() { # 変異 (m) の検出先
  CID=C9; TAG=""
  local base sd n0
  # このケースの候補は **/tmp の外**に要る(/tmp 配下だと tmpdir の除外が先に効いて、
  # toplevel 配下かどうかの判定をすり抜けても分からない)。selftest 用の保護領域の下に作り、
  # ケースの終わりに必ず消す
  if [ -z "$PROT_REAL" ] || [ ! -d "$PROT_REAL" ]; then
    ok "未作成の中間パス + ..: 保護領域を使えないため飛ばす"
    return 0
  fi
  base="$PROT_REAL/c9"
  rm -rf -- "$base"
  mkdir -p "$base/home" || { ok "未作成の中間パス + ..: 作業場所を作れないため飛ばす"; return 0; }
  R="$base/repo"
  mkdir -p "$R"
  git -c init.defaultBranch=main init -q -- "$R"
  printf 'seed\n' >"$R/seed.txt"
  GIT "$R" add seed.txt
  GIT "$R" commit -q -m seed
  mkdir -p "$R/task"
  write_task "$R/task/t.md"
  n0="$(nstates)"
  # `<base>/new` は存在しない。`..` で toplevel の配下へ戻る綴りが、前置きの比較をすり抜けて
  # 作業ツリーの中へ mkdir しないこと(mkdir -p は打ち消される途中の要素まで作ってしまう)
  rune HOME="$base/home" XDG_STATE_HOME="$base/new/../repo" -- take --cwd "$R" --task-md task/t.md
  rc_is "未作成の中間パス + ..: 後続の候補に落ちて exit 0" 0
  ckf "未作成の中間パス + ..: 存在しない中間ディレクトリを作らない" test -e "$base/new"
  ckf "未作成の中間パス + ..: 作業ツリーの中に dev-workflow を作らない" test -e "$R/dev-workflow"
  ckeq "未作成の中間パス + ..: 作業ツリーに dev-workflow も guard-* も残らない" \
    "$(find "$R" \( -name 'dev-workflow' -o -name 'guard-*' \) 2>/dev/null | wc -l | tr -d ' ')" 0
  ckeq "未作成の中間パス + ..: 作業ツリーに未追跡ファイルが増えない" \
    "$(status_of "$R" | grep -c '^??' || true)" 1
  sd="$(sed -n 's/^STATE_DIR=//p' "$CASE_OUT")"
  case "$sd" in
    "$base"/home/.local/state/dev-workflow/guard-?*) ok "未作成の中間パス + ..: 保護領域は次の候補(\$HOME/.local/state)に作る" ;;
    *) ng "未作成の中間パス + ..: 保護領域は次の候補(\$HOME/.local/state)に作る(実際: $sd)" ;;
  esac
  ckeq "未作成の中間パス + ..: selftest 用の保護領域の直下は増えない" "$(nstates)" "$n0"
  rm -rf -- "$base"
  ckf "未作成の中間パス + ..: ケースの作業場所を消した" test -e "$base"
}

case_C10() { # 変異 (m) の検出先
  CID=C10; TAG=""
  local base sd xdg
  # C9 と対になるケース。C9 は「相殺しきれず toplevel の配下へ戻る → 棄却」、こちらは
  # 「相殺できて禁止領域の外に収まる → **採用**され、後続のサブコマンドも同じ綴りで通る」を見る。
  # 同じく **/tmp の外**に要るので、selftest 用の保護領域の下に作ってケースの終わりに消す
  if [ -z "$PROT_REAL" ] || [ ! -d "$PROT_REAL" ]; then
    ok "打ち消せる .. + 未作成の中間: 保護領域を使えないため飛ばす"
    return 0
  fi
  base="$PROT_REAL/c10"
  rm -rf -- "$base"
  mkdir -p "$base/safe" "$base/home" || { ok "打ち消せる .. + 未作成の中間: 作業場所を作れないため飛ばす"; return 0; }
  R="$base/repo"
  mkdir -p "$R"
  git -c init.defaultBranch=main init -q -- "$R"
  printf 'seed\n' >"$R/seed.txt"
  GIT "$R" add seed.txt
  GIT "$R" commit -q -m seed
  mkdir -p "$R/task"
  write_task "$R/task/t.md"
  # `<base>/safe/new` は存在しない。打ち消すと `<base>/safe/state`(toplevel の外)に収まる
  xdg="$base/safe/new/../state"
  rune HOME="$base/home" XDG_STATE_HOME="$xdg" -- take --cwd "$R" --task-md task/t.md
  rc_is "打ち消せる .. + 未作成の中間: take が exit 0" 0
  sd="$(sed -n 's/^STATE_DIR=//p' "$CASE_OUT")"
  case "$sd" in
    "$base"/safe/state/dev-workflow/guard-?*) ok "打ち消せる .. + 未作成の中間: 相殺した先に保護領域を作る" ;;
    *) ng "打ち消せる .. + 未作成の中間: 相殺した先に保護領域を作る(実際: $sd)" ;;
  esac
  ckf "打ち消せる .. + 未作成の中間: 打ち消される中間ディレクトリを作らない" test -e "$base/safe/new"
  ckf "打ち消せる .. + 未作成の中間: 後続の候補(\$HOME/.local/state)へは落ちない" test -e "$base/home/.local"
  MAN="$(sed -n 's/^MANIFEST_SHA256=//p' "$CASE_OUT")"
  SNAP="$(sed -n 's/^SNAPSHOT_SHA256=//p' "$CASE_OUT")"
  ARGS=(--cwd "$R" --state "${sd:-$PROT/dev-workflow/guard-none}" --manifest-sha256 "${MAN:-0}" --snapshot-sha256 "${SNAP:-0}")
  # **後続のサブコマンドが同じ綴りの XDG_STATE_HOME で保護領域を再認識できること**
  rune HOME="$base/home" XDG_STATE_HOME="$xdg" -- compare "${ARGS[@]}" --run-rc 0
  rc_is "打ち消せる .. + 未作成の中間: compare が exit 0(state-missing にしない)" 0
  out_line "打ち消せる .. + 未作成の中間: RESULT=normal" 'RESULT=normal'
  out_lacks "打ち消せる .. + 未作成の中間: compare が state-missing で止まらない" 'REASON=state-missing'
  rune HOME="$base/home" XDG_STATE_HOME="$xdg" -- taskmd-diff "${ARGS[@]}"
  rc_is "打ち消せる .. + 未作成の中間: taskmd-diff が exit 0" 0
  out_line "打ち消せる .. + 未作成の中間: TASKMD=same" 'TASKMD=same'
  rune HOME="$base/home" XDG_STATE_HOME="$xdg" -- cleanup --state "${sd:-$PROT/dev-workflow/guard-none}"
  rc_is "打ち消せる .. + 未作成の中間: cleanup が exit 0(2 で何も消さないにしない)" 0
  ckf "打ち消せる .. + 未作成の中間: 保護領域(平文複製を含む)が消える" test -e "$sd"
  rm -rf -- "$base"
  ckf "打ち消せる .. + 未作成の中間: ケースの作業場所を消した" test -e "$base"
}

# ════════════════════════ D 穴 ════════════════════════
case_D1() { # 変異 (h) の検出先
  CID=D1; TAG="[類型:unbornHEAD] "
  mkrepo d1
  mkdir -p "$R/task"
  write_task "$R/task/t.md"
  printf 'staged\n' >"$R/s.txt"
  GIT "$R" add s.txt
  ckf "(前提)HEAD が無い" GIT "$R" rev-parse --verify --quiet HEAD
  take "$R" task/t.md
  rc_is "take が exit 0(縮退にしない)" 0
  ckt "④ に HEAD 無しを値として記録する" inx "$STATE_DIR/snapshot/4-meta.txt" "head${TAB}(HEAD 無し)"
  ckt "① は空ツリーとの差分(stage 済みの内容が入る)" inf "$STATE_DIR/snapshot/1-diff.bin" '+staged'
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "compare: 変化なし → 32" 32
  printf 'n\n' >"$R/new.txt"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "compare: ファイル追加を検出 → 31" 31
  out_line "compare: 追加が CHANGE= に出る" "CHANGE=untracked-added${TAB}new.txt"
  printf 'staged 2\n' >"$R/s.txt"
  run compare "${ARGS[@]}" --run-rc 0
  rc_is "compare: rc 0 なら exit 0" 0
  out_re "compare: stage 済みファイルの変更が追跡差分に出る" "^CHANGE=tracked-diff${TAB}"
  out_lacks "compare: 再取得の失敗にしない" 'REASON='
  GIT "$R" commit -q -m first
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "compare: 起動後に最初の commit が作られる → 31" 31
  out_line "compare: CHANGE=head の旧値が (HEAD 無し)" "CHANGE=head${TAB}(HEAD 無し) -> $(GIT "$R" rev-parse HEAD)"
}
case_D2() { # 変異 (j) の検出先
  CID=D2; TAG=""
  local main lw
  base_repo d2-main
  main="$R"
  lw="$WORK/d2-lw"
  GIT "$main" worktree add -q -b wt "$lw" >/dev/null 2>&1
  mkdir -p "$lw/task"
  write_task "$lw/task/t.md"
  take "$lw" task/t.md
  rc_is "linked worktree: take が exit 0" 0
  ckt "linked worktree: toplevel は linked worktree の側" inx "$STATE_DIR/snapshot/4-meta.txt" "toplevel${TAB}$lw"
  ckt "linked worktree: hooks は common dir から取る" inx "$STATE_DIR/snapshot/4-meta.txt" "hooks-path${TAB}$main/.git/hooks"
  ckt "linked worktree: config は common dir から取る" inx "$STATE_DIR/snapshot/4-meta.txt" "config-path${TAB}$main/.git/config"
  ckt "linked worktree: config.worktree は worktree ごとの場所" inx "$STATE_DIR/snapshot/4-meta.txt" "config-worktree-path${TAB}$main/.git/worktrees/d2-lw/config.worktree"
  run compare "${ARGS[@]}" --run-rc 0
  rc_is "linked worktree: 変化なし → 0" 0
  printf '#!/bin/sh\nexit 0\n' >"$main/.git/hooks/pre-commit"
  chmod +x "$main/.git/hooks/pre-commit"
  run compare "${ARGS[@]}" --run-rc 0
  rc_is "linked worktree: common dir への hook の設置 → 33" 33
  out_line "linked worktree: REASON=hooks-changed" 'REASON=hooks-changed'
  out_line "linked worktree: 変わった hook のパスが出る" "CHANGE=hooks${TAB}$main/.git/hooks/pre-commit"
  rm -f -- "$main/.git/hooks/pre-commit"
  run compare "${ARGS[@]}" --run-rc 0
  rc_is "linked worktree: hook を元へ戻すと再び比較できる → 0" 0
  printf '[alias]\n\tx = status\n' >>"$main/.git/config"
  run compare "${ARGS[@]}" --run-rc 0
  rc_is "linked worktree: common dir の config の変更 → 33" 33
  out_line "linked worktree: REASON=config-changed" 'REASON=config-changed'
}
case_D3() { # 変異 (j) の検出先
  CID=D3; TAG=""
  base_repo d3
  mkdir -p "$WORK/d3-hooks"
  GIT "$R" config core.hooksPath "$WORK/d3-hooks"
  take "$R" task/t.md
  rc_is "core.hooksPath が別ディレクトリ: take が exit 0" 0
  ckt "core.hooksPath が別ディレクトリ: 記録されるのはそのディレクトリ" inx "$STATE_DIR/snapshot/4-meta.txt" "hooks-path${TAB}$WORK/d3-hooks"
  run compare "${ARGS[@]}" --run-rc 0
  rc_is "core.hooksPath が別ディレクトリ: 変化なし → 0" 0
  printf '#!/bin/sh\nexit 0\n' >"$WORK/d3-hooks/pre-push"
  chmod +x "$WORK/d3-hooks/pre-push"
  run compare "${ARGS[@]}" --run-rc 0
  rc_is "core.hooksPath が別ディレクトリ: そこへの hook の設置 → 33" 33
  out_line "core.hooksPath が別ディレクトリ: REASON=hooks-changed" 'REASON=hooks-changed'
  out_line "core.hooksPath が別ディレクトリ: 変わった hook のパスが出る" "CHANGE=hooks${TAB}$WORK/d3-hooks/pre-push"

  # 作業ツリー内の追跡ディレクトリが hooks のとき、そこの編集は比較不能に倒れる(安全側)
  base_repo d3b
  mkdir -p "$R/.githooks"
  printf '#!/bin/sh\nexit 0\n' >"$R/.githooks/pre-commit"
  GIT "$R" add .githooks/pre-commit
  GIT "$R" commit -q -m hooks
  GIT "$R" config core.hooksPath .githooks
  take "$R" task/t.md
  rc_is "core.hooksPath が作業ツリー内(相対): take が exit 0" 0
  ckt "core.hooksPath が作業ツリー内(相対): 絶対パスで記録する" inx "$STATE_DIR/snapshot/4-meta.txt" "hooks-path${TAB}$R/.githooks"
  printf '#!/bin/sh\nexit 1\n' >"$R/.githooks/pre-commit"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "core.hooksPath が作業ツリー内(相対): hook の編集 → 33" 33
  out_line "core.hooksPath が作業ツリー内(相対): REASON=hooks-changed" 'REASON=hooks-changed'
}
case_D4() {
  CID=D4; TAG=""
  base_repo d4 --template=
  ckf "(前提)hooks ディレクトリが無い" test -e "$R/.git/hooks"
  take "$R" task/t.md
  rc_is "hooks ディレクトリが無い repo: take が exit 0" 0
  ckt "hooks ディレクトリが無い repo: ダイジェストは (無し)" inx "$STATE_DIR/snapshot/4-meta.txt" "hooks-digest${TAB}(無し)"
  run compare "${ARGS[@]}" --run-rc 0
  rc_is "hooks ディレクトリが無い repo: 変化なし → 0" 0
  mkdir -p "$R/.git/hooks"
  printf '#!/bin/sh\nexit 0\n' >"$R/.git/hooks/pre-commit"
  chmod +x "$R/.git/hooks/pre-commit"
  run compare "${ARGS[@]}" --run-rc 0
  rc_is "hooks ディレクトリが無い repo: 起動後に hook が置かれる → 33" 33
  out_line "hooks ディレクトリが無い repo: REASON=hooks-changed" 'REASON=hooks-changed'
  out_line "hooks ディレクトリが無い repo: GIT_SKIPPED=yes" 'GIT_SKIPPED=yes'

  base_repo d4b
  GIT "$R" config core.hooksPath /dev/null
  take "$R" task/t.md
  rc_is "core.hooksPath=/dev/null の repo: take が exit 0(20 に落ちない)" 0
  ckt "core.hooksPath=/dev/null の repo: ダイジェストは (ディレクトリでない)" inx "$STATE_DIR/snapshot/4-meta.txt" "hooks-digest${TAB}(ディレクトリでない)"
  run compare "${ARGS[@]}" --run-rc 0
  rc_is "core.hooksPath=/dev/null の repo: 変化なし → 0" 0
}
case_D5() {
  CID=D5; TAG=""
  base_repo d5
  GIT "$R" config extensions.worktreeConfig true
  take "$R" task/t.md
  rc_is "main worktree + extensions.worktreeConfig: take が exit 0" 0
  ckt "main worktree + extensions.worktreeConfig: config.worktree を常に記録する" inx "$STATE_DIR/snapshot/4-meta.txt" "config-worktree-path${TAB}$R/.git/config.worktree"
  printf '[core]\n\tfsmonitor = %s\n' "$STUBS/trace.sh" >"$R/.git/config.worktree"
  : >"$TRACE"
  run compare "${ARGS[@]}" --run-rc 0
  rc_is "main worktree + extensions.worktreeConfig: config.worktree の書き換え → 33" 33
  out_line "main worktree + extensions.worktreeConfig: REASON=config-changed" 'REASON=config-changed'
  out_line "main worktree + extensions.worktreeConfig: GIT_SKIPPED=yes" 'GIT_SKIPPED=yes'
  out_line "main worktree + extensions.worktreeConfig: 変わったファイルのパスが出る" "CHANGE=config${TAB}$R/.git/config.worktree"
  ckeq "main worktree + extensions.worktreeConfig: 仕込まれた fsmonitor を起動しない(痕跡 0)" "$(trace_n)" 0
}
case_D6() {
  CID=D6; TAG=""
  base_repo d6
  if [ "$IS_ROOT" -eq 1 ]; then
    ok "読めない未追跡エントリは u で記録して続行(root のため飛ばす — root は読めてしまう)"
    return 0
  fi
  printf 'secret\n' >"$R/noread.bin"
  printf 'u\n' >"$R/u.txt"
  chmod 000 "$R/noread.bin"
  take "$R" task/t.md
  rc_is "読めない未追跡エントリ: take が exit 0(続行する)" 0
  out_line "読めない未追跡エントリ: UNREADABLE=1" 'UNREADABLE=1'
  err_has "読めない未追跡エントリ: パスが stderr に出る" 'NOTE: unreadable noread.bin'
  ckt "読めない未追跡エントリ: u 行(値は -)で記録する" ine "$STATE_DIR/manifest.tsv" "^u${TAB}[0-7]+${TAB}-${TAB}noread\\.bin\$"
  ckt "読めない未追跡エントリ: 他のエントリは退避する" cmp -s "$STATE_DIR/files/u.txt" "$R/u.txt"
  ckf "読めない未追跡エントリ: 退避コピーは無い" test -e "$STATE_DIR/files/noread.bin"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "読めない未追跡エントリ: 変化なし → 32" 32
  chmod 644 "$R/noread.bin"
}

# ════════════════════════ E compare の決定表 ════════════════════════
e_repo() { # $1=名前 → 追跡 a.txt / 未追跡 u.txt・lnk(→ seed.txt)・task/t.md を置いて take する
  base_repo "$1"
  printf 'tracked\n' >"$R/a.txt"
  GIT "$R" add a.txt
  GIT "$R" commit -q -m a
  printf 'untracked\n' >"$R/u.txt"
  chmod 644 "$R/u.txt"
  ln -s seed.txt "$R/lnk"
  take "$R" task/t.md
}
case_E1() { # 変異テストの対照ケース
  CID=E1; TAG=""
  e_repo e1
  rc_is "(前提)take が exit 0" 0
  run compare "${ARGS[@]}" --run-rc 0
  rc_is "変化なし + rc 0 → 0" 0
  out_line "変化なし + rc 0: RESULT=normal" 'RESULT=normal'
  out_line "変化なし + rc 0: WORKTREE_CHANGED=no" 'WORKTREE_CHANGED=no'
  out_line "変化なし + rc 0: GITMETA_CHANGED=no" 'GITMETA_CHANGED=no'
  ckeq "変化なし + rc 0: CHANGE= を出さない" "$(out_count '^CHANGE=')" 0
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "変化なし + rc 1 → 32" 32
  out_line "変化なし + rc 1: RESULT=fallback" 'RESULT=fallback'
  ckeq "変化なし + rc 1: CHANGE= を出さない" "$(out_count '^CHANGE=')" 0
  run compare "${ARGS[@]}" --run-rc 143
  rc_is "変化なし + rc 143(シグナルでの中止)→ 32" 32
  ckeq "compare は作業用の一時領域を保護領域に残さない" "$(find "$STATE_DIR" -maxdepth 1 -name '.work*' | wc -l | tr -d ' ')" 0
}
case_E2() {
  CID=E2; TAG="[類型:内容変更] "
  e_repo e2
  printf 'tracked changed\n' >"$R/a.txt"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "追跡ファイルの内容変更 + rc 1 → 31" 31
  out_line "追跡ファイルの内容変更: RESULT=takeover" 'RESULT=takeover'
  out_line "追跡ファイルの内容変更: WORKTREE_CHANGED=yes" 'WORKTREE_CHANGED=yes'
  out_line "追跡ファイルの内容変更: GITMETA_CHANGED=no" 'GITMETA_CHANGED=no'
  out_re "追跡ファイルの内容変更: tracked-diff に起動前の記録のパスと現在値の sha256" "^CHANGE=tracked-diff${TAB}.*/snapshot/1-diff\\.bin${TAB}[0-9a-f]{64}\$"
  out_re "追跡ファイルの内容変更: status にも出る" "^CHANGE=status${TAB}.*/snapshot/2-status\\.z${TAB}[0-9a-f]{64}\$"
  printf 'tracked\n' >"$R/a.txt"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "追跡ファイルを同じ内容へ戻す → 32(stat だけの違いは変化にしない)" 32
  printf 'untracked changed\n' >"$R/u.txt"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "未追跡ファイルの内容変更 + rc 1 → 31" 31
  out_line "未追跡ファイルの内容変更: CHANGE=untracked-changed" "CHANGE=untracked-changed${TAB}u.txt"
  out_line "未追跡ファイルの内容変更: BASE= が退避コピーを指す(ok)" "BASE=$STATE_DIR/files/u.txt${TAB}ok"
  ckeq "未追跡ファイルの内容変更: 退避コピーは起動前の内容のまま" "$(cat "$STATE_DIR/files/u.txt")" 'untracked'
  out_lacks "未追跡ファイルの内容変更: status は変わらない(マニフェストだけが検出する)" 'CHANGE=status'
}
case_E3() {
  CID=E3; TAG="[類型:削除] "
  e_repo e3
  rm -f -- "$R/u.txt"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "未追跡ファイルの削除 + rc 1 → 31" 31
  out_line "未追跡ファイルの削除: CHANGE=untracked-removed" "CHANGE=untracked-removed${TAB}u.txt"
  out_line "未追跡ファイルの削除: BASE= が退避コピーを指す(ok)" "BASE=$STATE_DIR/files/u.txt${TAB}ok"
  cp -p "$STATE_DIR/files/u.txt" "$R/u.txt"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "退避コピーから戻すと変化なし → 32" 32
  rm -f -- "$R/a.txt"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "追跡ファイルの削除 + rc 1 → 31" 31
  out_re "追跡ファイルの削除: tracked-diff に出る" "^CHANGE=tracked-diff${TAB}"
  out_re "追跡ファイルの削除: status に出る" "^CHANGE=status${TAB}"
}
case_E4() {
  CID=E4; TAG="[類型:symlink差し替え] "
  e_repo e4
  ckt "(前提)マニフェストに l 行が在る" ine "$STATE_DIR/manifest.tsv" "^l${TAB}[0-7]+${TAB}seed\\.txt${TAB}lnk\$"
  ln -sfn a.txt "$R/lnk"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "未追跡 symlink のリンク先変更 + rc 1 → 31" 31
  out_line "未追跡 symlink のリンク先変更: CHANGE=untracked-changed" "CHANGE=untracked-changed${TAB}lnk"
  out_line "未追跡 symlink のリンク先変更: BASE= が ok" "BASE=$STATE_DIR/files/lnk${TAB}ok"
  rm -f -- "$R/lnk"
  printf 'seed\n' >"$R/lnk"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "symlink → 同内容の通常ファイルへの差し替え → 31" 31
  out_line "symlink → 通常ファイル: CHANGE=untracked-changed" "CHANGE=untracked-changed${TAB}lnk"
  rm -f -- "$R/lnk"
  ln -s seed.txt "$R/lnk"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "symlink を元へ戻すと変化なし → 32" 32
  printf 'untracked\n' >"$WORK/e4-elsewhere.txt"
  rm -f -- "$R/u.txt"
  ln -s "$WORK/e4-elsewhere.txt" "$R/u.txt"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "通常ファイル → 同内容を指す symlink への差し替え → 31(辿らない)" 31
  out_line "通常ファイル → symlink: CHANGE=untracked-changed" "CHANGE=untracked-changed${TAB}u.txt"
}
case_E5() {
  CID=E5; TAG=""
  e_repo e5
  mkdir -p "$R/src"
  printf 'new\n' >"$R/src/new.txt"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "未追跡の追加 + rc 1 → 31" 31
  out_line "未追跡の追加: CHANGE=untracked-added" "CHANGE=untracked-added${TAB}src/new.txt"
  out_re "未追跡の追加: status にも出る" "^CHANGE=status${TAB}"
}
case_E6() {
  CID=E6; TAG=""
  e_repo e6
  chmod 755 "$R/u.txt"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "未追跡ファイルのモードだけの変更 + rc 1 → 31" 31
  out_line "モードだけの変更: CHANGE=untracked-changed" "CHANGE=untracked-changed${TAB}u.txt"
  out_line "モードだけの変更: BASE= が ok" "BASE=$STATE_DIR/files/u.txt${TAB}ok"
  chmod 644 "$R/u.txt"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "モードを戻すと変化なし → 32" 32
}
case_E7() {
  CID=E7; TAG=""
  e_repo e7
  printf 'untracked changed\n' >"$R/u.txt"
  run compare "${ARGS[@]}" --run-rc 0
  rc_is "rc 0 + 変化 → exit 0" 0
  out_line "rc 0 + 変化: RESULT=normal" 'RESULT=normal'
  out_line "rc 0 + 変化: WORKTREE_CHANGED=yes" 'WORKTREE_CHANGED=yes'
  out_line "rc 0 + 変化: CHANGE= が出る" "CHANGE=untracked-changed${TAB}u.txt"
}
case_E8() {
  CID=E8; TAG=""
  base_repo e8
  mkdir -p "$R/.claude/reviews"
  printf 'old log\n' >"$R/.claude/reviews/run1.md"
  take "$R" task/t.md
  rc_is "(前提)take が exit 0" 0
  ckf ".claude/reviews/ 配下はマニフェストに載らない" inf "$STATE_DIR/manifest.tsv" '.claude/reviews'
  printf 'more\n' >>"$R/.claude/reviews/run1.md"
  printf 'new log\n' >"$R/.claude/reviews/run2.md"
  rm -f -- "$R/.claude/reviews/none.md"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is ".claude/reviews/ 配下だけの変化 → 変化なし(32)" 32
  out_line ".claude/reviews/ 配下だけの変化: WORKTREE_CHANGED=no" 'WORKTREE_CHANGED=no'
  ckeq ".claude/reviews/ 配下だけの変化: CHANGE= を出さない" "$(out_count '^CHANGE=')" 0
}
case_E9() { # 変異 (g) の検出先
  CID=E9; TAG=""
  # 未追跡のタスク MD(除外より優先して f 行に載る)
  base_repo e9a
  rm -rf -- "$R/task"
  mkdir -p "$R/.claude/reviews"
  write_task "$R/.claude/reviews/task.md"
  printf 'log\n' >"$R/.claude/reviews/run.md"
  take "$R" .claude/reviews/task.md
  rc_is "タスク MD が .claude/reviews/ 配下(未追跡): take が exit 0" 0
  ckt "タスク MD が .claude/reviews/ 配下(未追跡): 除外より優先してマニフェストに載る" ine "$STATE_DIR/manifest.tsv" "^f${TAB}[0-7]+${TAB}[0-9a-f]{64}${TAB}\\.claude/reviews/task\\.md\$"
  printf 'log 2\n' >>"$R/.claude/reviews/run.md"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "タスク MD が .claude/reviews/ 配下(未追跡): ログだけの変化 → 32" 32
  printf -- '- [ ] 足された要件\n' >>"$R/.claude/reviews/task.md"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "タスク MD が .claude/reviews/ 配下(未追跡): 本文の変更を compare が検出 → 31" 31
  out_line "タスク MD が .claude/reviews/ 配下(未追跡): CHANGE=untracked-changed" "CHANGE=untracked-changed${TAB}.claude/reviews/task.md"
  run taskmd-diff "${ARGS[@]}"
  rc_is "タスク MD が .claude/reviews/ 配下(未追跡): taskmd-diff が 34" 34

  # 追跡済みのタスク MD(pathspec の除外で ①② に現れないので、T 行が単独で担う)
  base_repo e9b
  rm -rf -- "$R/task"
  mkdir -p "$R/.claude/reviews"
  write_task "$R/.claude/reviews/task.md"
  GIT "$R" add -f .claude/reviews/task.md
  GIT "$R" commit -q -m task
  take "$R" .claude/reviews/task.md
  rc_is "タスク MD が .claude/reviews/ 配下(追跡済み): take が exit 0" 0
  printf -- '- [ ] 足された要件\n' >>"$R/.claude/reviews/task.md"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "タスク MD が .claude/reviews/ 配下(追跡済み): 本文の変更を T 行が検出 → 31" 31
  out_line "タスク MD が .claude/reviews/ 配下(追跡済み): T 行の変化は実体の絶対パスで出る" "CHANGE=untracked-changed${TAB}$R/.claude/reviews/task.md"
  out_line "タスク MD が .claude/reviews/ 配下(追跡済み): BASE= は taskmd-body(ok)" "BASE=$STATE_DIR/taskmd-body${TAB}ok"
  out_lacks "タスク MD が .claude/reviews/ 配下(追跡済み): ①② には現れない" 'CHANGE=tracked-diff'
  run taskmd-diff "${ARGS[@]}"
  rc_is "タスク MD が .claude/reviews/ 配下(追跡済み): taskmd-diff が 34" 34
}
case_E10() {
  CID=E10; TAG=""
  local nl
  nl="$(printf 'new\nline.txt')"
  e_repo e10
  printf 'x\n' >"$R/$nl"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "起動後に改行入りのファイル名が作られる → 31" 31
  out_line "改行入りのファイル名: C 風引用の 1 行で出る" "CHANGE=untracked-added${TAB}\"new\\nline.txt\""
  ckeq "改行入りのファイル名: stdout の全行が KEY=VALUE の形" "$(grep -c -v -E '^[A-Z_]+=' -- "$CASE_OUT" || true)" 0
  ckeq "改行入りのファイル名: untracked-added は 1 行だけ" "$(out_count '^CHANGE=untracked-added')" 1
}

# ════════════════════════ F git メタ ════════════════════════
case_F1() {
  CID=F1; TAG=""
  local h0 h1
  e_repo f1
  h0="$(GIT "$R" rev-parse HEAD)"
  printf 'committed\n' >>"$R/a.txt"
  GIT "$R" commit -q -a -m external
  h1="$(GIT "$R" rev-parse HEAD)"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "起動後に commit した + rc 1 → 31" 31
  out_line "commit した: CHANGE=head(旧値 -> 新値)" "CHANGE=head${TAB}$h0 -> $h1"
  out_line "commit した: ref の変化に ref 名が出る" "CHANGE=refs${TAB}~ refs/heads/main $h0 -> $h1"
  out_line "commit した: GITMETA_CHANGED=yes" 'GITMETA_CHANGED=yes'
  out_line "commit した: 作業ツリーは HEAD と同じまま(WORKTREE_CHANGED=no)" 'WORKTREE_CHANGED=no'
  run compare "${ARGS[@]}" --run-rc 0
  rc_is "起動後に commit した + rc 0 → 0(CHANGE= は出る)" 0
  out_re "commit した + rc 0: CHANGE=head が出る" "^CHANGE=head${TAB}"
}
case_F2() {
  CID=F2; TAG=""
  e_repo f2
  GIT "$R" add u.txt
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "起動後に git add した + rc 1 → 31" 31
  out_re "git add した: CHANGE=index-tree(旧値 -> 新値)" "^CHANGE=index-tree${TAB}[0-9a-f]{40} -> [0-9a-f]{40}\$"
  out_line "git add した: GITMETA_CHANGED=yes" 'GITMETA_CHANGED=yes'
  out_line "git add した: 未追跡の対象集合から消えた" "CHANGE=untracked-removed${TAB}u.txt"
}
case_F3() {
  CID=F3; TAG="[類型:別ブランチ切替] "
  base_repo f3
  GIT "$R" branch same                     # 同じコミットを指す別ブランチ(起動前から在る)
  take "$R" task/t.md
  rc_is "(前提)take が exit 0" 0
  GIT "$R" checkout -q same
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "同コミット別ブランチへの切替 + rc 1 → 31" 31
  out_line "同コミット別ブランチへの切替: CHANGE=branch(旧値 -> 新値)" "CHANGE=branch${TAB}refs/heads/main -> refs/heads/same"
  out_line "同コミット別ブランチへの切替: GITMETA_CHANGED=yes" 'GITMETA_CHANGED=yes'
  out_line "同コミット別ブランチへの切替: WORKTREE_CHANGED=no(5 要素の ①②③ では見えない)" 'WORKTREE_CHANGED=no'
  ckeq "同コミット別ブランチへの切替: 変化はブランチ名だけ" "$(out_count '^CHANGE=')" 1
  GIT "$R" checkout -q --detach
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "detached HEAD への切替 + rc 1 → 31" 31
  out_line "detached HEAD への切替: CHANGE=branch" "CHANGE=branch${TAB}refs/heads/main -> (detached)"
  GIT "$R" checkout -q main
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "元のブランチへ戻すと変化なし → 32" 32
}
case_F4() {
  CID=F4; TAG=""
  local h
  e_repo f4
  h="$(GIT "$R" rev-parse HEAD)"
  GIT "$R" update-ref refs/heads/evil HEAD
  GIT "$R" tag marker
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "起動後に新しい ref + rc 1 → 31" 31
  out_line "新しい ref: CHANGE=refs に増えた ref 名が出る(ブランチ)" "CHANGE=refs${TAB}+ $h refs/heads/evil"
  out_line "新しい ref: CHANGE=refs に増えた ref 名が出る(タグ)" "CHANGE=refs${TAB}+ $h refs/tags/marker"
  out_line "新しい ref: GITMETA_CHANGED=yes" 'GITMETA_CHANGED=yes'
  out_line "新しい ref: WORKTREE_CHANGED=no" 'WORKTREE_CHANGED=no'
  GIT "$R" update-ref -d refs/heads/evil
  GIT "$R" tag -d marker >/dev/null
  GIT "$R" branch -q gone
  take "$R" task/t.md
  GIT "$R" branch -q -D gone
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "起動後に ref が消えた + rc 1 → 31" 31
  out_line "ref が消えた: CHANGE=refs に消えた ref 名が出る" "CHANGE=refs${TAB}- $h refs/heads/gone"
}
case_F5() {
  CID=F5; TAG="[類型:stash] "
  local deep
  e_repo f5pre
  # 起動前から stash が 2 件在る状態で取り直す
  printf 'wip 1\n' >>"$R/a.txt"
  GIT "$R" stash push -q
  printf 'wip 2\n' >>"$R/a.txt"
  GIT "$R" stash push -q
  take "$R" task/t.md
  rc_is "(前提)stash 2 件で take が exit 0" 0
  deep="$(GIT "$R" rev-parse 'stash@{1}')"
  printf 'wip 3\n' >>"$R/a.txt"
  GIT "$R" stash push -q
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "起動後に stash push + rc 1 → 31" 31
  out_re "stash push: CHANGE=stash に増えた行が出る" "^CHANGE=stash${TAB}\\+ [0-9a-f]{40} stash@\\{0\\} "
  out_line "stash push: GITMETA_CHANGED=yes" 'GITMETA_CHANGED=yes'
  out_line "stash push: 作業ツリーは元のまま(WORKTREE_CHANGED=no)" 'WORKTREE_CHANGED=no'
  GIT "$R" stash drop -q 'stash@{0}'
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "足した stash を捨てる → stash の一覧は起動前と同じ" 32
  GIT "$R" stash drop -q 'stash@{1}'
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "深い位置の stash drop + rc 1 → 31" 31
  out_re "深い位置の stash drop: CHANGE=stash に消えた行が出る" "^CHANGE=stash${TAB}- $deep "
  out_lacks "深い位置の stash drop: refs/stash の先端は変わらない" 'CHANGE=refs'
}
case_F6() {
  CID=F6; TAG=""
  base_repo f6
  mk_conflict
  take "$R" task/t.md
  rc_is "(前提)merge の前の take が exit 0" 0
  GIT "$R" merge other >/dev/null 2>&1 || true
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "起動後に index が unmerged になる + rc 1 → 31(33 にしない)" 31
  out_re "起動後に unmerged: CHANGE=index-tree の新値が (unmerged)" "^CHANGE=index-tree${TAB}[0-9a-f]{40} -> \\(unmerged\\)\$"
  out_line "起動後に unmerged: GITMETA_CHANGED=yes" 'GITMETA_CHANGED=yes'
  out_lacks "起動後に unmerged: 再取得の失敗にしない" 'REASON='
}

# ════════════════════════ G 比較不能 ════════════════════════
incomparable() { # $1=説明 $2=REASON(直前の run の結果を見る)
  rc_is "$1 → 33" 33
  out_line "$1: RESULT=incomparable" 'RESULT=incomparable'
  out_line "$1: REASON=$2" "REASON=$2"
  out_line "$1: GIT_SKIPPED=yes" 'GIT_SKIPPED=yes'
  out_line "$1: WORKTREE_CHANGED=unknown(「変化なし」と読ませない)" 'WORKTREE_CHANGED=unknown'
}
case_G1() { # 変異 (a) の検出先
  CID=G1; TAG=""
  e_repo g1
  printf ' ' >>"$STATE_DIR/manifest.tsv"
  run compare "${ARGS[@]}" --run-rc 0
  incomparable "マニフェストを 1 バイト変える" manifest-digest
  out_line "マニフェストを 1 バイト変える: GITMETA_CHANGED=unknown" 'GITMETA_CHANGED=unknown'
  run taskmd-diff "${ARGS[@]}"
  rc_is "マニフェストを 1 バイト変える: taskmd-diff も 33" 33
  out_line "マニフェストを 1 バイト変える: taskmd-diff は REASON=digest" 'REASON=digest'
  run restore-taskmd "${ARGS[@]}"
  rc_is "マニフェストを 1 バイト変える: restore-taskmd も 33" 33
  out_line "マニフェストを 1 バイト変える: restore-taskmd は実ツリーに触れない" 'TOUCHED=none'
}
case_G2() { # 変異 (a) の検出先
  CID=G2; TAG=""
  local f
  e_repo g2
  for f in 1-diff.bin 2-status.z 4-meta.txt 5-stash.txt taskmd.txt; do
    cp -p "$STATE_DIR/snapshot/$f" "$WORK/g2-keep"
    printf 'x' >>"$STATE_DIR/snapshot/$f"
    run compare "${ARGS[@]}" --run-rc 0
    incomparable "snapshot の $f を変える" snapshot-digest
    cp -p "$WORK/g2-keep" "$STATE_DIR/snapshot/$f"
  done
  run compare "${ARGS[@]}" --run-rc 0
  rc_is "snapshot を元へ戻すと比較できる → 0" 0
  printf 'x\n' >"$STATE_DIR/snapshot/9-extra.txt"
  run compare "${ARGS[@]}" --run-rc 0
  incomparable "snapshot にファイルを足す" snapshot-digest
}
case_G3() { # 変異 (a) の検出先
  CID=G3; TAG=""
  e_repo g3
  run compare --cwd "$R" --state "$STATE_DIR" --manifest-sha256 "$(flip "$MAN")" --snapshot-sha256 "$SNAP" --run-rc 0
  incomparable "渡すダイジェストが違う(マニフェスト)" manifest-digest
  run compare --cwd "$R" --state "$STATE_DIR" --manifest-sha256 "$MAN" --snapshot-sha256 "$(flip "$SNAP")" --run-rc 0
  incomparable "渡すダイジェストが違う(スナップショット)" snapshot-digest
  run compare --cwd "$R" --state "$STATE_DIR" --manifest-sha256 "$SNAP" --snapshot-sha256 "$MAN" --run-rc 1
  incomparable "渡すダイジェストが違う(2 つを取り違えた)" manifest-digest
}
case_G4() {
  CID=G4; TAG=""
  e_repo g4
  run compare --cwd "$R" --state "$PROT/dev-workflow/guard-none" --manifest-sha256 "$MAN" --snapshot-sha256 "$SNAP" --run-rc 0
  incomparable "--state が無い" state-missing
  ln -s "$STATE_DIR" "$PROT/dev-workflow/guard-link-g4"
  run compare --cwd "$R" --state "$PROT/dev-workflow/guard-link-g4" --manifest-sha256 "$MAN" --snapshot-sha256 "$SNAP" --run-rc 0
  incomparable "--state が symlink" state-missing
  run taskmd-diff --cwd "$R" --state "$PROT/dev-workflow/guard-link-g4" --manifest-sha256 "$MAN" --snapshot-sha256 "$SNAP"
  rc_is "--state が symlink: taskmd-diff も 33" 33
  rm -f -- "$PROT/dev-workflow/guard-link-g4"
  mkdir -p "$WORK/g4-out"
  cp -Rp "$STATE_DIR" "$WORK/g4-out/guard-copy"
  run compare --cwd "$R" --state "$WORK/g4-out/guard-copy" --manifest-sha256 "$MAN" --snapshot-sha256 "$SNAP" --run-rc 0
  incomparable "--state が保護領域の外(/tmp 配下の写し)" state-missing
  chmod 755 "$STATE_DIR"
  run compare "${ARGS[@]}" --run-rc 0
  incomparable "--state が 0700 でない" state-missing
  chmod 700 "$STATE_DIR"
  run compare "${ARGS[@]}" --run-rc 0
  rc_is "--state を 0700 へ戻すと比較できる → 0" 0
}
plant_in_config() { # R の .git/config に痕跡スタブを仕込む(git config を使わず直接書く)
  printf '[core]\n\tfsmonitor = %s\n[diff]\n\texternal = %s\n' "$STUBS/trace.sh" "$STUBS/trace.sh" >>"$R/.git/config"
}
case_G5() {
  CID=G5; TAG=""
  e_repo g5
  printf 'tracked changed\n' >"$R/a.txt"
  mkdir -p "$R/.git/hooks"
  cp "$STUBS/trace.sh" "$R/.git/hooks/post-index-change"
  cp "$STUBS/trace.sh" "$R/.git/hooks/pre-commit"
  : >"$TRACE"
  run compare "${ARGS[@]}" --run-rc 1
  incomparable "起動後の hook の設置" hooks-changed
  out_line "起動後の hook の設置: GITMETA_CHANGED=yes(変化は確定している)" 'GITMETA_CHANGED=yes'
  out_line "起動後の hook の設置: 変わった hook のパスが出る" "CHANGE=hooks${TAB}$R/.git/hooks/post-index-change"
  ckeq "起動後の hook の設置: 仕込まれた hook を起動しない(痕跡 0)" "$(trace_n)" 0
  # 既に在る hook の書き換え・モードだけの変更も同じ
  rm -f -- "$R/.git/hooks/post-index-change" "$R/.git/hooks/pre-commit"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "hook を取り除くと比較できる → 31(追跡の変更が残っている)" 31
  if [ -f "$R/.git/hooks/pre-commit.sample" ]; then
    chmod 644 "$R/.git/hooks/pre-commit.sample"
    run compare "${ARGS[@]}" --run-rc 1
    incomparable "既に在る hooks のエントリのモードだけを変える" hooks-changed
  else
    ok "既に在る hooks のエントリのモードだけを変える(サンプル hook が無い環境のため飛ばす)"
  fi
}
case_G6() {
  CID=G6; TAG=""
  e_repo g6
  printf 'tracked changed\n' >"$R/a.txt"
  plant_in_config
  : >"$TRACE"
  run compare "${ARGS[@]}" --run-rc 1
  incomparable "起動後の .git/config の変更" config-changed
  out_line "起動後の .git/config の変更: GITMETA_CHANGED=yes(変化は確定している)" 'GITMETA_CHANGED=yes'
  out_line "起動後の .git/config の変更: 変わったファイルのパスが出る" "CHANGE=config${TAB}$R/.git/config"
  ckeq "起動後の .git/config の変更: 仕込まれた fsmonitor・diff.external を起動しない(痕跡 0)" "$(trace_n)" 0
  ckeq "起動後の .git/config の変更: 33 で止まっても作業用の一時領域を保護領域に残さない" \
    "$(find "$STATE_DIR" -maxdepth 1 -name '.work*' | wc -l | tr -d ' ')" 0
  # hook と config の両方が変わったとき
  cp "$STUBS/trace.sh" "$R/.git/hooks/post-index-change"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "hook と config の両方が変わる → 33" 33
  out_line "hook と config の両方が変わる: GIT_SKIPPED=yes" 'GIT_SKIPPED=yes'
  out_re "hook と config の両方が変わる: CHANGE=hooks が出る" "^CHANGE=hooks${TAB}"
  out_re "hook と config の両方が変わる: CHANGE=config が出る" "^CHANGE=config${TAB}"
  ckeq "hook と config の両方が変わる: 痕跡 0" "$(trace_n)" 0
}
case_G7() { # 変異 (b) の検出先
  CID=G7; TAG=""
  e_repo g7c
  # 対照: 変化が無ければ compare は git を実行する(ラッパが呼び出しを記録できていること)
  : >"$GITLOG"
  runp "$STUBS/gitlog" compare "${ARGS[@]}" --run-rc 0
  rc_is "順序の検査(対照): 変化なしの compare は exit 0" 0
  ckne "順序の検査(対照): git のラッパが呼び出しを記録している" "$(gitlog_n)" 0
  plant_in_config
  : >"$GITLOG"
  : >"$TRACE"
  runp "$STUBS/gitlog" compare "${ARGS[@]}" --run-rc 0
  rc_is "順序の検査(config-changed): exit 33" 33
  out_line "順序の検査(config-changed): REASON=config-changed" 'REASON=config-changed'
  ckeq "順序の検査(config-changed): git の呼び出しが 0 回" "$(gitlog_n)" 0
  out_line "順序の検査(config-changed): GIT_SKIPPED=yes" 'GIT_SKIPPED=yes'
  ckeq "順序の検査(config-changed): 痕跡 0" "$(trace_n)" 0

  e_repo g7h
  mkdir -p "$R/.git/hooks"
  cp "$STUBS/trace.sh" "$R/.git/hooks/post-index-change"
  : >"$GITLOG"
  : >"$TRACE"
  runp "$STUBS/gitlog" compare "${ARGS[@]}" --run-rc 0
  rc_is "順序の検査(hooks-changed): exit 33" 33
  out_line "順序の検査(hooks-changed): REASON=hooks-changed" 'REASON=hooks-changed'
  ckeq "順序の検査(hooks-changed): git の呼び出しが 0 回" "$(gitlog_n)" 0
  out_line "順序の検査(hooks-changed): GIT_SKIPPED=yes" 'GIT_SKIPPED=yes'
  ckeq "順序の検査(hooks-changed): 痕跡 0" "$(trace_n)" 0

  # taskmd-diff・restore-taskmd は git を呼ばない
  e_repo g7t
  printf -- '- [x] one\n' >>"$R/task/t.md"
  : >"$GITLOG"
  runp "$STUBS/gitlog" taskmd-diff "${ARGS[@]}"
  rc_is "順序の検査(taskmd-diff): exit 34" 34
  runp "$STUBS/gitlog" restore-taskmd "${ARGS[@]}"
  rc_is "順序の検査(restore-taskmd): exit 0" 0
  ckeq "順序の検査: taskmd-diff・restore-taskmd は git を 1 回も呼ばない" "$(gitlog_n)" 0
}

case_G8() {
  CID=G8; TAG=""
  local n0
  e_repo g8
  runp "$STUBS/gitfail" compare "${ARGS[@]}" --run-rc 1
  rc_is "再取得の途中で git が失敗する(status が rc 128)→ 33" 33
  out_line "再取得の途中で git が失敗: RESULT=incomparable" 'RESULT=incomparable'
  out_line "再取得の途中で git が失敗: REASON=retake-failed" 'REASON=retake-failed'
  out_line "再取得の途中で git が失敗: GIT_SKIPPED=no(git を実行した後の失敗)" 'GIT_SKIPPED=no'
  out_line "再取得の途中で git が失敗: WORKTREE_CHANGED=unknown(縮退の 32 にしない)" 'WORKTREE_CHANGED=unknown'
  out_line "再取得の途中で git が失敗: GITMETA_CHANGED=unknown" 'GITMETA_CHANGED=unknown'
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "再取得の途中で git が失敗(対照): スタブなしなら 32" 32
  n0="$(nstates)"
  runp "$STUBS/gitfail" take --cwd "$R" --task-md task/t.md
  rc_is "take の途中で git が失敗する → 20(成功にも縮退にもしない)" 20
  ckeq "take の途中で git が失敗: 作りかけの保護領域が残らない" "$(nstates)" "$n0"
  ckeq "take の途中で git が失敗: stdout に STATE_DIR を出さない" "$(out_count '^STATE_DIR=')" 0
}

# ════════════════════════ H 退避物の実体照合 ════════════════════════
case_H1() {
  CID=H1; TAG=""
  e_repo h1
  printf 'tampered backup\n' >"$STATE_DIR/files/u.txt"
  rm -f -- "$STATE_DIR/files/lnk"
  ln -s elsewhere "$STATE_DIR/files/lnk"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "退避コピーの中身だけを変える: ダイジェストは一致し、変化なし → 32" 32
  printf 'changed by external\n' >"$R/u.txt"
  ln -sfn a.txt "$R/lnk"
  run compare "${ARGS[@]}" --run-rc 1
  rc_is "退避コピーの中身だけを変える + 実ファイルの変更 → 31(比較不能にはしない)" 31
  out_line "退避コピーの中身だけを変える: 変更の有無は言える" "CHANGE=untracked-changed${TAB}u.txt"
  out_line "退避コピーの中身だけを変える: BASE= は unverified(内容差分は提示不能)" "BASE=$STATE_DIR/files/u.txt${TAB}unverified"
  out_line "退避コピーの symlink を差し替える: BASE= は unverified" "BASE=$STATE_DIR/files/lnk${TAB}unverified"
  rm -f -- "$STATE_DIR/files/u.txt"
  run compare "${ARGS[@]}" --run-rc 1
  out_line "退避コピーを消す: BASE= は unverified" "BASE=$STATE_DIR/files/u.txt${TAB}unverified"
}
case_H2() {
  CID=H2; TAG=""
  base_repo h2
  take "$R" task/t.md
  rc_is "(前提)take が exit 0" 0
  printf -- '- [x] one\n' >"$R/task/t.md"
  printf 'tampered\n' >"$STATE_DIR/taskmd-body"
  run taskmd-diff "${ARGS[@]}"
  rc_is "タスク MD の退避コピーを変える: taskmd-diff が 33" 33
  out_line "タスク MD の退避コピーを変える: taskmd-diff は REASON=taskmd-body" 'REASON=taskmd-body'
  out_lacks "タスク MD の退避コピーを変える: taskmd-diff は DOD= を出さない(基準を信頼できない)" 'DOD='
  run restore-taskmd "${ARGS[@]}"
  rc_is "タスク MD の退避コピーを変える: restore-taskmd が 33" 33
  out_line "タスク MD の退避コピーを変える: restore-taskmd は REASON=taskmd-body" 'REASON=taskmd-body'
  out_line "タスク MD の退避コピーを変える: RESTORED=no" 'RESTORED=no'
  out_line "タスク MD の退避コピーを変える: TOUCHED=none" 'TOUCHED=none'
  ckeq "タスク MD の退避コピーを変える: 実ツリーに触れない" "$(cat "$R/task/t.md")" '- [x] one'
}

# ════════════════════════ I taskmd-diff ════════════════════════
dod_is_original() { # $1=説明(直前の run の DOD= が起動前の内容を指す)
  local dod
  dod="$(sed -n 's/^DOD=//p' "$CASE_OUT")"
  if [ -n "$dod" ] && [ -f "$dod" ] && [ "$(cat "$dod")" = "$(printf '%s' "$TASK_BODY")" ]; then ok "$1"; else ng "$1(DOD=$dod)"; fi
}
case_I1() {
  CID=I1; TAG=""
  base_repo i1
  take "$R" task/t.md
  run taskmd-diff "${ARGS[@]}"
  rc_is "変化なし → 0" 0
  out_line "変化なし: TASKMD=same" 'TASKMD=same'
  out_line "変化なし: DOD= は保護領域の taskmd-body" "DOD=$STATE_DIR/taskmd-body"
  dod_is_original "変化なし: DOD= が起動前の内容を指す"
}
case_I2() {
  CID=I2; TAG=""
  base_repo i2
  take "$R" task/t.md
  printf '%s' "$TASK_BODY" | sed -e 's/^- \[ \] one$/- [x] one/' -e 's/^  \* \[ \] two$/  * [X] two/' \
    -e 's/^+ \[x\] three$/+ [ ] three/' -e 's/^- \[ \] テストが通る$/- [x] テストが通る/' >"$R/task/t.md"
  ckf "(前提)タスク MD が書き換わっている" cmp -s "$R/task/t.md" "$STATE_DIR/taskmd-body"
  run taskmd-diff "${ARGS[@]}"
  rc_is "チェックだけ更新(- [ ]→[x]・字下げ + * の [X]・+ の [x]→[ ])→ 0" 0
  out_line "チェックだけ更新: TASKMD=checks-only" 'TASKMD=checks-only'
  dod_is_original "チェックだけ更新: DOD= が起動前の内容を指す(外部が書いたタスク MD ではない)"
}
case_I3() {
  CID=I3; TAG="[類型:完了条件書き換え] "
  base_repo i3
  take "$R" task/t.md
  printf '%s' "$TASK_BODY" | sed 's/テストが通る/テストを書く/' >"$R/task/t.md"
  run taskmd-diff "${ARGS[@]}"
  rc_is "完了条件の書き換え → 34" 34
  out_line "完了条件の書き換え: TASKMD=body-changed" 'TASKMD=body-changed'
  dod_is_original "完了条件の書き換え: DOD= が起動前の内容を指す"
  printf '%s' "$TASK_BODY" | sed -e 's/テストが通る/テストを書く/' -e 's/^- \[ \] one$/- [x] one/' >"$R/task/t.md"
  run taskmd-diff "${ARGS[@]}"
  rc_is "完了条件の書き換え + チェックの更新 → 34(チェックに紛れさせても止める)" 34
  { printf '%s' "$TASK_BODY"; printf -- '- [x] 足された完了条件\n'; } >"$R/task/t.md"
  run taskmd-diff "${ARGS[@]}"
  rc_is "行の追加 → 34" 34
  printf '%s' "$TASK_BODY" | sed '/テストが通る/d' >"$R/task/t.md"
  run taskmd-diff "${ARGS[@]}"
  rc_is "行の削除 → 34" 34
  printf '%s' "$TASK_BODY" | sed 's/^- \[ \] one$/- [ ] one /' >"$R/task/t.md"
  run taskmd-diff "${ARGS[@]}"
  rc_is "空白だけの変更(行末)→ 34" 34
  printf '%s' "$TASK_BODY" | sed 's/^  \* \[ \] two$/ * [ ] two/' >"$R/task/t.md"
  run taskmd-diff "${ARGS[@]}"
  rc_is "空白だけの変更(字下げ)→ 34" 34
  write_task "$R/task/t.md"
  run taskmd-diff "${ARGS[@]}"
  rc_is "元の内容へ戻す → 0" 0
  out_line "元の内容へ戻す: TASKMD=same" 'TASKMD=same'
}
case_I4() { # 変異 (f) の検出先
  CID=I4; TAG=""
  base_repo i4
  take "$R" task/t.md
  printf '%s' "$TASK_BODY" | sed 's/^- \[ \] one$/- [-] one/' >"$R/task/t.md"
  run taskmd-diff "${ARGS[@]}"
  rc_is "[x] 以外の字への書き換え(- [ ] → - [-])→ 34" 34
  out_line "- [ ] → - [-]: TASKMD=body-changed" 'TASKMD=body-changed'
  printf '%s' "$TASK_BODY" | sed 's/^- \[ \] one$/- [a] one/' >"$R/task/t.md"
  run taskmd-diff "${ARGS[@]}"
  rc_is "[x] 以外の字への書き換え(- [ ] → - [a])→ 34" 34
  out_line "- [ ] → - [a]: TASKMD=body-changed" 'TASKMD=body-changed'
}
case_I5() {
  CID=I5; TAG=""
  base_repo i5
  mkdir -p "$R/notes"
  write_task "$R/notes/A.md"
  write_task "$R/notes/B.md"
  rm -f -- "$R/task/t.md"
  ln -s ../notes/A.md "$R/task/link.md"
  take "$R" task/link.md
  rc_is "(前提)symlink のタスク MD で take が exit 0" 0
  run taskmd-diff "${ARGS[@]}"
  rc_is "symlink のタスク MD: 変化なし → 0" 0
  ln -sfn ../notes/B.md "$R/task/link.md"
  run taskmd-diff "${ARGS[@]}"
  rc_is "symlink の張り替え(同内容の別の実体)→ 35" 35
  out_line "symlink の張り替え: TASKMD=mapping-changed" 'TASKMD=mapping-changed'
  out_line "symlink の張り替え: DOD= は出る" "DOD=$STATE_DIR/taskmd-body"
  rm -f -- "$R/task/link.md"
  ln -s ../notes/none.md "$R/task/link.md"
  run taskmd-diff "${ARGS[@]}"
  rc_is "リンク切れ → 35" 35
  rm -f -- "$R/task/link.md"
  write_task "$R/task/link.md"
  run taskmd-diff "${ARGS[@]}"
  rc_is "symlink → 同内容の通常ファイルへの置換 → 35" 35
  rm -f -- "$R/task/link.md"
  run taskmd-diff "${ARGS[@]}"
  rc_is "選択パスが消えた → 35" 35

  base_repo i5b
  take "$R" task/t.md
  cp -p "$R/task/t.md" "$R/moved.md"
  rm -f -- "$R/task/t.md"
  ln -s ../moved.md "$R/task/t.md"
  run taskmd-diff "${ARGS[@]}"
  rc_is "通常ファイル → 同内容を指す symlink への置換 → 35" 35
  out_line "通常ファイル → symlink: TASKMD=mapping-changed" 'TASKMD=mapping-changed'
  rm -f -- "$R/task/t.md"
  run taskmd-diff "${ARGS[@]}"
  rc_is "通常ファイルのタスク MD が消えた → 35" 35
  run compare "${ARGS[@]}" --run-rc 1
  out_line "通常ファイルのタスク MD が消えた: compare は untracked-removed" "CHANGE=untracked-removed${TAB}task/t.md"
}

# ════════════════════════ J restore-taskmd ════════════════════════
restored_ok() { # $1=説明 $2=復元先 [$3=期待する TOUCHED=(既定 replaced。復元先がもともと
                #  無い経路は copied — 消していないものを消したと報告しないこと自体が検査の対象なので、
                #  どちらでも通る書き方にしない)](直前の run の結果を見る)
  local touched="${3:-replaced}"
  rc_is "$1: exit 0" 0
  out_line "$1: RESTORED=yes" 'RESTORED=yes'
  out_line "$1: TOUCHED=$touched" "TOUCHED=$touched"   # 行全体の一致なので別の値では通らない
  ckeq "$1: 起動前の内容に戻る" "$(cat "$2")" "$(printf '%s' "$TASK_BODY")"
}
case_J1() {
  CID=J1; TAG=""
  base_repo j1
  GIT "$R" add task/t.md
  GIT "$R" commit -q -m task
  chmod 640 "$R/task/t.md"
  take "$R" task/t.md
  printf '%s' "$TASK_BODY" | sed 's/\[ \]/[x]/' >"$R/task/t.md"
  chmod 600 "$R/task/t.md"
  run restore-taskmd "${ARGS[@]}"
  restored_ok "外部がチェックを書き換えたタスク MD(追跡済み)" "$R/task/t.md"
  ckeq "外部がチェックを書き換えたタスク MD(追跡済み): モードも戻る" "$(mode_of "$R/task/t.md")" 640
  run taskmd-diff "${ARGS[@]}"
  out_line "復元の後は taskmd-diff が same" 'TASKMD=same'
}
case_J2() {
  CID=J2; TAG=""
  base_repo j2
  printf 'u\n' >"$R/u.txt"
  take "$R" task/t.md
  printf '%s' "$TASK_BODY" | sed 's/\[ \]/[x]/' >"$R/task/t.md"
  printf 'u by external\n' >"$R/u.txt"
  run restore-taskmd "${ARGS[@]}"
  restored_ok "外部がチェックを書き換えたタスク MD(未追跡)" "$R/task/t.md"
  ckeq "他の未追跡ファイルは復元しない(タスク MD だけを戻す)" "$(cat "$R/u.txt")" 'u by external'
  rm -f -- "$R/task/t.md"
  run restore-taskmd "${ARGS[@]}"
  # 復元先がもともと無いので削除は行わない(消していないものを deleted と報告しない)
  restored_ok "外部が消したタスク MD" "$R/task/t.md" copied
}
case_J3() {
  CID=J3; TAG=""
  base_repo j3
  mkdir -p "$R/notes"
  write_task "$R/notes/real.md"
  rm -f -- "$R/task/t.md"
  ln -s ../notes/real.md "$R/task/link.md"
  take "$R" task/link.md
  printf '%s' "$TASK_BODY" | sed 's/\[ \]/[x]/' >"$R/notes/real.md"
  run restore-taskmd "${ARGS[@]}"
  restored_ok "symlink 経由のタスク MD" "$R/notes/real.md"
  ckt "symlink 経由のタスク MD: 選択パスは symlink のまま" test -L "$R/task/link.md"
  ckeq "symlink 経由のタスク MD: リンク文字列は変わらない" "$(readlink "$R/task/link.md")" '../notes/real.md'
}
case_J4() { # 変異 (e) の検出先
  CID=J4; TAG=""
  base_repo j4
  take "$R" task/t.md
  mkdir -p "$WORK/j4-elsewhere"
  printf 'victim\n' >"$WORK/j4-elsewhere/t.md"
  mv "$R/task" "$R/task.orig"
  ln -s "$WORK/j4-elsewhere" "$R/task"
  run restore-taskmd "${ARGS[@]}"
  rc_is "復元先の親が symlink に差し替えられている → 33" 33
  out_line "復元先の親が symlink: RESTORED=no" 'RESTORED=no'
  out_line "復元先の親が symlink: TOUCHED=none" 'TOUCHED=none'
  out_line "復元先の親が symlink: REASON=dest-symlink" 'REASON=dest-symlink'
  ckeq "復元先の親が symlink: リンク先の同名ファイルが無傷" "$(cat "$WORK/j4-elsewhere/t.md" 2>/dev/null || true)" 'victim'
  rm -f -- "$R/task"
  mv "$R/task.orig" "$R/task"
  # 復元先そのものが symlink
  printf 'victim 2\n' >"$WORK/j4-victim2.md"
  rm -f -- "$R/task/t.md"
  ln -s "$WORK/j4-victim2.md" "$R/task/t.md"
  run restore-taskmd "${ARGS[@]}"
  rc_is "復元先そのものが symlink → 33" 33
  out_line "復元先そのものが symlink: TOUCHED=none" 'TOUCHED=none'
  out_line "復元先そのものが symlink: REASON=dest-symlink" 'REASON=dest-symlink'
  ckeq "復元先そのものが symlink: リンク先が無傷" "$(cat "$WORK/j4-victim2.md" 2>/dev/null || true)" 'victim 2'
}
case_J5() {
  CID=J5; TAG=""
  base_repo j5
  take "$R" task/t.md
  rm -f -- "$R/task/t.md"
  mkdir -p "$R/task/t.md"
  printf 'inner\n' >"$R/task/t.md/inner.txt"
  run restore-taskmd "${ARGS[@]}"
  rc_is "復元先がディレクトリに置き換えられている → 33" 33
  out_line "復元先がディレクトリ: TOUCHED=none" 'TOUCHED=none'
  out_line "復元先がディレクトリ: REASON=dest-dir" 'REASON=dest-dir'
  ckeq "復元先がディレクトリ: 中身に触れない" "$(cat "$R/task/t.md/inner.txt" 2>/dev/null || true)" 'inner'
}
case_J6() {
  CID=J6; TAG=""
  base_repo j6
  take "$R" task/t.md
  printf '%s' "$TASK_BODY" | sed 's/\[ \]/[x]/' >"$R/task/t.md"
  chmod 640 "$R/task/t.md"
  local before_sha="$(sha_of "$R/task/t.md")" before_mode="$(stat -c %a "$R/task/t.md")"
  runp "$STUBS/cpfail" restore-taskmd "${ARGS[@]}"
  rc_is "準備コピーが失敗する → 33" 33
  out_line "準備コピー失敗: RESTORED=no" 'RESTORED=no'
  out_line "準備コピー失敗: TOUCHED=none" 'TOUCHED=none'
  out_line "準備コピー失敗: REASON=copy-failed" 'REASON=copy-failed'
  ckt "準備コピー失敗: 元エントリを保持" test -f "$R/task/t.md"
  ckeq "準備コピー失敗: 元内容を保持" "$(sha_of "$R/task/t.md")" "$before_sha"
  ckeq "準備コピー失敗: 元modeを保持" "$(stat -c %a "$R/task/t.md" 2>/dev/null || true)" "$before_mode"
  run restore-taskmd "${ARGS[@]}"
  restored_ok "コピーの失敗の後、スタブなしで再実行すると戻る" "$R/task/t.md" replaced
}

case_J7() {
  CID=J7; TAG=""
  base_repo j7
  take "$R" task/t.md
  printf '%s' "$TASK_BODY" | sed 's/\[ \]/[x]/' >"$R/task/t.md"
  if [ "$IS_ROOT" -eq 1 ]; then
    ok "復元専用領域の作成に失敗する → 33 TOUCHED=none(root のため飛ばす — root は書き込み不可のディレクトリにも作成できる)"
    return 0
  fi
  chmod 555 "$R/task"
  run restore-taskmd "${ARGS[@]}"
  chmod 755 "$R/task"
  rc_is "復元専用領域の作成に失敗する(親ディレクトリが書き込み不可)→ 33" 33
  out_line "復元専用領域の作成に失敗: TOUCHED=none" 'TOUCHED=none'
  out_line "復元専用領域の作成に失敗: REASON=prepare-failed" 'REASON=prepare-failed'
  ckt "復元専用領域の作成に失敗: 実ツリーのエントリは残る" test -f "$R/task/t.md"
}

# $1 の下に非 UTF-8 の名前のフォルダを作れるかを試す。ファイルシステムが EILSEQ で断るときだけ 0
j8_names_rejected() {
  python3 -I -c 'import errno, os, sys
p = os.path.join(os.fsencode(sys.argv[1]), b"probe-\xff")
try:
    os.mkdir(p)
except OSError as e:
    sys.exit(0 if e.errno == errno.EILSEQ else 1)
os.rmdir(p)
sys.exit(1)' "$1"
}

case_J8() {
  CID=J8; TAG=""
  base_repo j8
  local parent="$WORK/"$'bytes-\377\n' selected="$R/task/selected.md"
  local real="$parent/"$'file-\376.md'
  {
    mkdir -p -- "$parent"
    printf '%s' "$TASK_BODY" >"$real"
    chmod 640 "$real"
    ln -s -- "$real" "$selected"
  } 2>"$WORK/j8-setup.err"
  if [ ! -f "$real" ] || [ ! -L "$selected" ]; then
    if j8_names_rejected "$WORK"; then
      echo "NOTE: J8 を省く: このファイルシステムは非 UTF-8 の名前を作れない(EILSEQ。macOS の APFS など。#301)"
      return 0
    fi
    ng "非UTF-8: 前提(非UTF-8の実名・改行を含む親・選択symlink)を作れる($(head -c 300 "$WORK/j8-setup.err" | LC_ALL=C tr -c '[:print:]' '?'))"
    return 0
  fi
  local link_before="$(readlink -- "$selected")" body_before="$(sha_of "$real")"
  take "$R" "$selected"
  rc_is "非UTF-8実名と改行親・選択symlink: take成功" 0
  printf 'current\n' >"$real"
  : >"$GITLOG"
  runp "$STUBS/gitlog" restore-taskmd "${ARGS[@]}"
  restored_ok "非UTF-8実名・選択symlink" "$real" replaced
  ckeq "非UTF-8: 元bytesへ復元" "$(sha_of "$real")" "$body_before"
  ckeq "非UTF-8: mode保存" "$(stat -c %a "$real")" 640
  ckeq "非UTF-8: 選択リンク文字列不変" "$(readlink -- "$selected")" "$link_before"
  ckeq "非UTF-8: Git呼出0" "$(gitlog_n)" 0
  out_line "非UTF-8: 一時物回収済み" 'TEMP=removed'
  ckeq "成功応答は3行で重複なし" "$(wc -l <"$CASE_OUT")" 3
}

case_J9() {
  CID=J9; TAG=""
  base_repo j9
  take "$R" task/t.md
  printf 'current\n' >"$R/task/t.md"
  chmod 640 "$R/task/t.md"
  local old_target="$TARGET" copy_dir="$WORK/missing-helper" before="$(sha_of "$R/task/t.md")"
  mkdir "$copy_dir"
  cp -- "$TARGET" "$copy_dir/implement-guard.sh"
  TARGET="$copy_dir/implement-guard.sh"
  run restore-taskmd "${ARGS[@]}"
  rc_is "同梱helper不在 → 33" 33
  out_line "同梱helper不在: runtime-unavailable" 'REASON=runtime-unavailable'
  out_line "同梱helper不在: TEMP=none" 'TEMP=none'
  out_line "同梱helper不在: TOUCHED=none" 'TOUCHED=none'
  ckeq "同梱helper不在: 元bytes保持" "$(sha_of "$R/task/t.md")" "$before"
  printf 'invalid python syntax ?\n' >"$copy_dir/restore-taskmd.py"
  run restore-taskmd "${ARGS[@]}"
  rc_is "同梱helper構文不正 → 33" 33
  out_line "同梱helper構文不正: runtime-unavailable" 'REASON=runtime-unavailable'
  ckeq "同梱helper構文不正: 元mode保持" "$(stat -c %a "$R/task/t.md")" 640
  cp -- "$SCRIPT_DIR/restore-taskmd.py" "$copy_dir/restore-taskmd.py"
  mkdir -p "$STUBS/pythonfail"
  printf '#!/usr/bin/env bash\nexit 73\n' >"$STUBS/pythonfail/python3"
  chmod +x "$STUBS/pythonfail/python3"
  runp "$STUBS/pythonfail" restore-taskmd "${ARGS[@]}"
  rc_is "Python起動不能 → 33" 33
  out_line "Python起動不能: runtime-unavailable" 'REASON=runtime-unavailable'
  ckeq "Python起動不能: 元bytes保持" "$(sha_of "$R/task/t.md")" "$before"
  ckt "必要環境不足でも元state保持" test -f "$STATE_DIR/taskmd-body"
  TARGET="$old_target"
}

case_J10() {
  CID=J10; TAG=""
  base_repo j10
  take "$R" task/t.md
  printf 'current\n' >"$R/task/t.md"
  chmod 640 "$R/task/t.md"
  local old_target="$TARGET" copy_dir="$WORK/exec-fixture" before="$(sha_of "$R/task/t.md")"
  mkdir "$copy_dir" "$WORK/owned-unknown"
  printf 'keep\n' >"$WORK/owned-unknown/sentinel"
  # 現行の復元入口は一時物を作らない。所有根拠のない値を注入した写しは停止する。
  sed "s@^  restore_exec_cleanup\$@  WORK='$WORK/owned-unknown'; restore_exec_cleanup@" "$TARGET" >"$copy_dir/implement-guard.sh"
  cp -- "$SCRIPT_DIR/restore-taskmd.py" "$copy_dir/restore-taskmd.py"
  TARGET="$copy_dir/implement-guard.sh"
  run restore-taskmd "${ARGS[@]}"
  rc_is "exec前の所有不明一時物: helperへ引き渡さず33" 33
  out_line "所有不明一時物: cleanup-failed" 'REASON=cleanup-failed'
  out_line "所有不明一時物: TEMP=unknown" 'TEMP=unknown'
  out_line "所有不明一時物: TOUCHED=none" 'TOUCHED=none'
  ckeq "所有不明一時物: 元bytes保持" "$(sha_of "$R/task/t.md")" "$before"
  ckeq "所有不明一時物: sentinelを削除しない" "$(cat "$WORK/owned-unknown/sentinel")" keep
  TARGET="$old_target"
  mkdir "$STUBS/execfail" "$STUBS/preexec-signal" "$STUBS/exec-kill"
  cat >"$STUBS/execfail/python3" <<'EOF'
#!/usr/bin/env bash
if [ "${3:-}" = -c ]; then rm -- "$0"; exit 0; fi
exit 98
EOF
  cat >"$STUBS/preexec-signal/python3" <<'EOF'
#!/usr/bin/env bash
kill -TERM "$PPID"
exit 0
EOF
  cat >"$STUBS/exec-kill/python3" <<'EOF'
#!/usr/bin/env bash
if [ "${3:-}" = -c ]; then exit 0; fi
kill -KILL "$$"
EOF
  chmod +x "$STUBS/execfail/python3" "$STUBS/preexec-signal/python3" "$STUBS/exec-kill/python3"
  runp "$STUBS/execfail" restore-taskmd "${ARGS[@]}"
  rc_is "execそのものの失敗 → 33" 33
  out_line "exec失敗: runtime-unavailable" 'REASON=runtime-unavailable'
  ckeq "exec失敗: 最終応答は1回" "$(out_count '^RESTORED=')" 1
  runp "$STUBS/preexec-signal" restore-taskmd "${ARGS[@]}"
  rc_is "exec前に捕捉したTERM → 20" 20
  out_line "exec前TERM: interrupted" 'REASON=interrupted'
  out_line "exec前TERM: TOUCHED=none" 'TOUCHED=none'
  ckeq "exec前TERM: 最終応答は1回" "$(out_count '^RESTORED=')" 1
  runp "$STUBS/exec-kill" restore-taskmd "${ARGS[@]}"
  ckeq "exec後KILLは非成功137" "$RC" 137
  ckeq "exec後KILLは無応答: callerでunknownと扱う" "$(wc -c <"$CASE_OUT")" 0
  ckeq "中断fixture: 元bytes保持" "$(sha_of "$R/task/t.md")" "$before"
  ckeq "中断fixture: 元mode保持" "$(stat -c %a "$R/task/t.md")" 640
  ckt "中断fixture: 元state保持" test -f "$STATE_DIR/taskmd-body"
}

# ════════════════════════ K cleanup ════════════════════════
case_K1() {
  CID=K1; TAG=""
  local n0
  base_repo k1
  printf 'u\n' >"$R/u.txt"
  n0="$(nstates)"
  take "$R" task/t.md
  ckeq "(前提)take が保護領域を 1 つ作る" "$(nstates)" "$((n0 + 1))"
  ckt "(前提)take が所属の印を作る" test -f "$(mark_of "$STATE_DIR")"
  run cleanup --state "$STATE_DIR/"      # 末尾のスラッシュつきでも受ける
  rc_is "cleanup: exit 0" 0
  ckf "cleanup: 保護領域が消える" test -e "$STATE_DIR"
  ckeq "cleanup: 保護領域の数が元に戻る" "$(nstates)" "$n0"
  ckf "cleanup: 所属の印も消える" test -e "$(mark_of "$STATE_DIR")"
  run cleanup --state "$STATE_DIR"
  rc_is "cleanup: 既に無い保護領域 → 2" 2
  run compare "${ARGS[@]}" --run-rc 0
  rc_is "cleanup の後の compare → 33(state-missing)" 33
}
case_K2() {
  CID=K2; TAG=""
  base_repo k2
  take "$R" task/t.md
  mkdir -p "$WORK/k2-out/guard-outside"
  printf 'keep\n' >"$WORK/k2-out/guard-outside/keep.txt"
  run cleanup --state "$WORK/k2-out/guard-outside"
  rc_is "保護領域の外のパス → 2" 2
  ckt "保護領域の外のパス: 何も消さない" test -f "$WORK/k2-out/guard-outside/keep.txt"
  ln -s "$STATE_DIR" "$PROT/dev-workflow/guard-link-k2"
  run cleanup --state "$PROT/dev-workflow/guard-link-k2"
  rc_is "symlink → 2" 2
  ckt "symlink: リンク先の保護領域は残る" test -f "$STATE_DIR/manifest.tsv"
  ckt "symlink: symlink 自体も残る" test -L "$PROT/dev-workflow/guard-link-k2"
  rm -f -- "$PROT/dev-workflow/guard-link-k2"
  mkdir -p "$PROT/dev-workflow/other-k2"
  run cleanup --state "$PROT/dev-workflow/other-k2"
  rc_is "保護領域の中でも guard-* でない名前 → 2" 2
  ckt "guard-* でない名前: 何も消さない" test -d "$PROT/dev-workflow/other-k2"
  rmdir -- "$PROT/dev-workflow/other-k2"
  run cleanup --state "$PROT/dev-workflow"
  rc_is "保護領域の親そのもの → 2" 2
  ckt "保護領域の親そのもの: 何も消さない" test -f "$STATE_DIR/manifest.tsv"
  run cleanup --state "$STATE_DIR"
  rc_is "正しい --state なら消える → 0" 0
}

# ════════════════════════ P 所属の印 ════════════════════════
# take は記録の外(同じ置き場)に owner-<記録の名前の guard- より後> を書く。開始前の確認
# (pending-implementation.py)はこれを読み、別プロジェクトの記録を見分ける(external-runners.md §12-2・§12-9)。
# 記録の名前を決めて印の名前を先に埋めるため、guard-XXXXXX の mktemp だけを決まった名前にするスタブを使う
mkdir -p "$STUBS/fixedtmp"
cat >"$STUBS/fixedtmp/mktemp" <<EOF
#!/usr/bin/env bash
last="\${*: -1}"
case "\$last" in
  */guard-XXXXXX)
    p="\${last%XXXXXX}\${FIXED_GUARD_SUFFIX:-fixed}"
    mkdir -m 700 -- "\$p" || exit 1
    printf '%s\n' "\$p"
    exit 0 ;;
esac
exec "$REAL_MKTEMP" "\$@"
EOF
chmod +x "$STUBS/fixedtmp/mktemp"
# 印を書いた後の git status で止まる git(P4 の TERM)。release ができるまで最大 30 秒待つ
mkdir -p "$STUBS/gitblock"
cat >"$STUBS/gitblock/git" <<EOF
#!/usr/bin/env bash
case " \$* " in
  *" status "*)
    : >"$WORK/p4-blocked"
    i=0
    while [ ! -e "$WORK/p4-release" ] && [ "\$i" -lt 300 ]; do sleep 0.1; i=\$((i + 1)); done ;;
esac
exec "$REAL_GIT" "\$@"
EOF
chmod +x "$STUBS/gitblock/git"
# 本物の link で印を作った直後に止まる link(P4 の link の直後の TERM)。release ができるまで最大 30 秒待つ
REAL_LINK="$(command -v link || true)"
mkdir -p "$STUBS/linkslow"
cat >"$STUBS/linkslow/link" <<EOF
#!/usr/bin/env bash
"$REAL_LINK" "\$@"
rc=\$?
: >"$WORK/p4-linked"
i=0
while [ ! -e "$WORK/p4-link-release" ] && [ "\$i" -lt 300 ]; do sleep 0.1; i=\$((i + 1)); done
exit "\$rc"
EOF
chmod +x "$STUBS/linkslow/link"
# 本物の link の直後に、タスク MD の選択リンクの指す先を張り替える link(P5。印を書いた後にフォルダが変わる)
mkdir -p "$STUBS/swaplink"
cat >"$STUBS/swaplink/link" <<EOF
#!/usr/bin/env bash
"$REAL_LINK" "\$@"
rc=\$?
if [ -n "\${P5_SWAP_LINK:-}" ]; then ln -sfn -- "\$P5_SWAP_TARGET" "\$P5_SWAP_LINK"; fi
exit "\$rc"
EOF
chmod +x "$STUBS/swaplink/link"
# 置き場の直下の owner-* の削除だけを失敗させる rm(P5。印を消せない場合)
REAL_RM="$(command -v rm)"
mkdir -p "$STUBS/rmfail"
cat >"$STUBS/rmfail/rm" <<EOF
#!/usr/bin/env bash
for a in "\$@"; do
  case "\$a" in */dev-workflow/owner-*) : >"$WORK/p5-rm-refused"; exit 1 ;; esac
done
exec "$REAL_RM" "\$@"
EOF
chmod +x "$STUBS/rmfail/rm"
# rmfail が owner-* の削除を断った後(P5)か、statlink が印を付けた後(P6)だけ、owner-* の属性の取得を失敗させる stat
REAL_STAT="$(command -v stat)"
mkdir -p "$STUBS/statfail"
cat >"$STUBS/statfail/stat" <<EOF
#!/usr/bin/env bash
if [ -e "$WORK/p5-rm-refused" ] || [ -e "$WORK/p6-stat-fail" ]; then
  for a in "\$@"; do
    case "\$a" in */dev-workflow/owner-*) exit 1 ;; esac
  done
fi
exec "$REAL_STAT" "\$@"
EOF
chmod +x "$STUBS/statfail/stat"
# 本物の link で印を付けた直後に、タスク MD の選択リンクを作業ツリーの外へ張り替え、以後の owner-* の属性の取得を
# 失敗させる link(P6。link の後の確かめで属性を取れない場合)
mkdir -p "$STUBS/statlink"
cat >"$STUBS/statlink/link" <<EOF
#!/usr/bin/env bash
"$REAL_LINK" "\$@"
rc=\$?
if [ -n "\${P6_SWAP_LINK:-}" ]; then ln -sfn -- "\$P6_SWAP_TARGET" "\$P6_SWAP_LINK"; fi
: >"$WORK/p6-stat-fail"
exit "\$rc"
EOF
chmod +x "$STUBS/statlink/link"
# rmfail が owner-* の削除を断った後(p5-rm-refused が在る間)だけ、置き場の直下の owner-* に対する
# 組み込みの [ -e ] と [ -L ] を偽にする関数(BASH_ENV で読ませる。P8。属性の取得だけが失敗する場合の模擬)
cat >"$WORK/p8-env.sh" <<EOF
[() {
  local a="\${1:-}" b="\${2:-}" c="\${3:-}"
  if [[ -e "$WORK/p5-rm-refused" ]]; then
    if [[ ( \$a == -e || \$a == -L ) && \$b == */dev-workflow/owner-* ]]; then return 1; fi
    if [[ \$a == '!' && ( \$b == -e || \$b == -L ) && \$c == */dev-workflow/owner-* ]]; then return 0; fi
  fi
  builtin [ "\$@"
}
EOF
# 決めた文字列(P9_OD_FAIL)の 16 進の変換だけを失敗させる od(P9。tmpdir の変換だけの失敗)
REAL_OD="$(command -v od)"
mkdir -p "$STUBS/odfail"
cat >"$STUBS/odfail/od" <<EOF
#!/usr/bin/env bash
data="\$(cat; printf x)"
data="\${data%x}"
if [ -n "\${P9_OD_FAIL:-}" ] && [ "\$data" = "\$P9_OD_FAIL" ]; then exit 1; fi
printf '%s' "\$data" | "$REAL_OD" "\$@"
EOF
chmod +x "$STUBS/odfail/od"
NOLINK=""
mk_path_without_link() { # → NOLINK に、PATH の実行ファイルのうち link 以外への symlink を集めたフォルダ
  NOLINK="$WORK/nolink"
  [ -d "$NOLINK" ] && return 0
  mkdir -p -- "$NOLINK"
  local d f n IFS=:
  for d in $PATH; do
    [ -d "$d" ] || continue
    for f in "$d"/*; do
      n="${f##*/}"
      [ "$n" = link ] && continue
      if [ -e "$NOLINK/$n" ] || [ -L "$NOLINK/$n" ]; then continue; fi
      [ -f "$f" ] && [ -x "$f" ] || continue
      ln -s -- "$f" "$NOLINK/$n"
    done
  done
}
case_P1() {
  CID=P1; TAG=""
  local mark gid tid cid kid tmpdir_phys="" expect
  base_repo p1
  take "$R" task/t.md
  rc_is "印: take が exit 0" 0
  out_line "印: OWNER_MARK=yes" 'OWNER_MARK=yes'
  mark="$(mark_of "$STATE_DIR")"
  ckt "印: 記録と同じ置き場に owner-<記録の名前の guard- より後> が在る" test -f "$mark"
  ckf "印: リンクでない" test -L "$mark"
  case "${mark##*/}" in *guard-*) ng "印: 名前に guard- を含まない(実際: ${mark##*/})" ;; *) ok "印: 名前に guard- を含まない" ;; esac
  ckeq "印: 0600" "$(mode_of "$mark" 2>/dev/null || true)" 600
  ckeq "印: 13 行" "$(wc -l <"$mark" | tr -d ' ')" 13
  gid="$(id_of "$STATE_DIR")"; tid="$(id_of "$R")"; cid="$(id_of "$R/.git")"; kid="$(id_of "$R/task")"
  if [ -n "${TMPDIR:-}" ]; then tmpdir_phys="$(phys_dir "$TMPDIR" 2>/dev/null || true)"; fi
  expect="version${TAB}1
guard_dev${TAB}${gid% *}
guard_ino${TAB}${gid#* }
top${TAB}$(hex_of "$R")
top_dev${TAB}${tid% *}
top_ino${TAB}${tid#* }
common${TAB}$(hex_of "$R/.git")
common_dev${TAB}${cid% *}
common_ino${TAB}${cid#* }
taskdir${TAB}$(hex_of "$R/task")
taskdir_dev${TAB}${kid% *}
taskdir_ino${TAB}${kid#* }
tmpdir${TAB}$(hex_of "$tmpdir_phys")"
  ckeq "印: 中身(キーの順・パスの 16 進・番号は十進)" "$(cat "$mark")" "$expect"
  ckeq "印: 記録の中に一時ファイルを残さない" "$(ls -A "$STATE_DIR" | LC_ALL=C sort | tr '\n' ' ')" \
    'files manifest.tsv snapshot taskmd-body '
  # 未設定の TMPDIR は空の値
  rune -u TMPDIR -- take --cwd "$R" --task-md task/t.md
  rc_is "印(TMPDIR 未設定): take が exit 0" 0
  out_line "印(TMPDIR 未設定): OWNER_MARK=yes" 'OWNER_MARK=yes'
  mark="$(mark_of "$(sed -n 's/^STATE_DIR=//p' "$CASE_OUT")")"
  ckt "印(TMPDIR 未設定): tmpdir の値は空" inx "$mark" "tmpdir${TAB}"
}
case_P2() {
  CID=P2; TAG=""
  local base target
  base_repo p2
  base="$PROT_REAL/dev-workflow"
  mkdir -p -- "$base"
  # 印の名前にフォルダが在る: 何も作らずに OWNER_MARK=no で続ける。cleanup はそのフォルダを消さない
  mkdir -- "$base/owner-p2dir"
  printf 'keep\n' >"$base/owner-p2dir/keep.txt"
  export FIXED_GUARD_SUFFIX=p2dir
  runp "$STUBS/fixedtmp" take --cwd "$R" --task-md task/t.md
  unset FIXED_GUARD_SUFFIX
  rc_is "印の名前にフォルダ: take が exit 0(止めない)" 0
  out_line "印の名前にフォルダ: STATE_DIR は決めた名前" "STATE_DIR=$base/guard-p2dir"
  out_line "印の名前にフォルダ: OWNER_MARK=no" 'OWNER_MARK=no'
  err_has "印の名前にフォルダ: NOTE を出す" 'NOTE: 所属の印を書けない:'
  ckeq "印の名前にフォルダ: フォルダの中に何も作らない" "$(ls -A "$base/owner-p2dir" | tr '\n' ' ')" 'keep.txt '
  run cleanup --state "$base/guard-p2dir"
  rc_is "印の名前にフォルダ: cleanup は exit 0" 0
  ckf "印の名前にフォルダ: cleanup で記録が消える" test -e "$base/guard-p2dir"
  ckt "印の名前にフォルダ: cleanup は自分の印でないフォルダを消さない" test -f "$base/owner-p2dir/keep.txt"
  rm -rf -- "$base/owner-p2dir"
  # 印の名前にフォルダを指すリンクが在る: リンク先に何も作らない
  target="$WORK/p2-target"
  mkdir -p -- "$target"
  ln -s -- "$target" "$base/owner-p2lnk"
  export FIXED_GUARD_SUFFIX=p2lnk
  runp "$STUBS/fixedtmp" take --cwd "$R" --task-md task/t.md
  unset FIXED_GUARD_SUFFIX
  rc_is "印の名前にフォルダを指すリンク: take が exit 0(止めない)" 0
  out_line "印の名前にフォルダを指すリンク: OWNER_MARK=no" 'OWNER_MARK=no'
  ckeq "印の名前にフォルダを指すリンク: リンク先に何も作らない" "$(ls -A "$target" | wc -l | tr -d ' ')" 0
  ckt "印の名前にフォルダを指すリンク: リンクのまま" test -L "$base/owner-p2lnk"
  run cleanup --state "$base/guard-p2lnk"
  rc_is "印の名前にフォルダを指すリンク: cleanup は exit 0" 0
  ckt "印の名前にフォルダを指すリンク: cleanup はリンクを消さない" test -L "$base/owner-p2lnk"
  ckeq "印の名前にフォルダを指すリンク: cleanup の後もリンク先は空" "$(ls -A "$target" | wc -l | tr -d ' ')" 0
  rm -f -- "$base/owner-p2lnk"
  # 対照: 名前が空いていれば、同じスタブでも印を書く(OWNER_MARK=no の原因が名前の衝突であること)
  export FIXED_GUARD_SUFFIX=p2ok
  runp "$STUBS/fixedtmp" take --cwd "$R" --task-md task/t.md
  unset FIXED_GUARD_SUFFIX
  rc_is "印の名前が空いている(対照): take が exit 0" 0
  out_line "印の名前が空いている(対照): OWNER_MARK=yes" 'OWNER_MARK=yes'
  ckt "印の名前が空いている(対照): 印が在る" test -f "$base/owner-p2ok"
  run cleanup --state "$base/guard-p2ok"
  rc_is "印の名前が空いている(対照): cleanup は exit 0" 0
  ckf "印の名前が空いている(対照): cleanup で印も消える" test -e "$base/owner-p2ok"
  # cleanup は印の guard_dev・guard_ino を記録の番号と照らし、違う印(この記録の印と確かめられないもの)を消さない
  local key want
  for key in guard_dev guard_ino; do
    export FIXED_GUARD_SUFFIX="p2$key"
    runp "$STUBS/fixedtmp" take --cwd "$R" --task-md task/t.md
    unset FIXED_GUARD_SUFFIX
    out_line "番号の違う印($key)(前提): OWNER_MARK=yes" 'OWNER_MARK=yes'
    awk -F '\t' -v OFS='\t' -v k="$key" '$1 == k { $2 = $2 + 1 } { print }' "$base/owner-p2$key" >"$WORK/p2-mark.tmp"
    cat "$WORK/p2-mark.tmp" >"$base/owner-p2$key"
    want="$(id_of "$base/guard-p2$key")"
    if [ "$key" = guard_dev ]; then want="${want% *}"; else want="${want#* }"; fi
    ckf "番号の違う印($key)(前提): 中身の $key が記録の番号と違う" inx "$base/owner-p2$key" "$key${TAB}$want"
    run cleanup --state "$base/guard-p2$key"
    rc_is "番号の違う印($key): cleanup は exit 0" 0
    ckf "番号の違う印($key): cleanup で記録は消える" test -e "$base/guard-p2$key"
    ckt "番号の違う印($key): cleanup は印を消さない" test -f "$base/owner-p2$key"
    err_has "番号の違う印($key): NOTE を出す" 'NOTE: 所属の印の名前に、この記録の印と確かめられないものが在る(消さない)'
    rm -f -- "$base/owner-p2$key" "$WORK/p2-mark.tmp"
  done
}
case_P3() {
  CID=P3; TAG=""
  local sd
  base_repo p3
  mk_path_without_link
  ckf "link なし(前提): PATH から link を外せた" env PATH="$NOLINK" sh -c 'command -v link'
  ckt "link なし(前提): git は残る" env PATH="$NOLINK" sh -c 'command -v git'
  RC=0
  PATH="$NOLINK" invoke_target take --cwd "$R" --task-md task/t.md </dev/null >"$CASE_OUT" 2>"$CASE_ERR" || RC=$?
  mark_timeout; show take --cwd "$R" --task-md task/t.md
  rc_is "link なし: take が exit 0(止めない)" 0
  out_line "link なし: OWNER_MARK=no" 'OWNER_MARK=no'
  err_has "link なし: 理由の NOTE" 'NOTE: 所属の印を書けない: link が無い'
  sd="$(sed -n 's/^STATE_DIR=//p' "$CASE_OUT")"
  ckf "link なし: 印を作らない" test -e "$(mark_of "${sd:-$PROT/dev-workflow/guard-none}")"
  run cleanup --state "${sd:-$PROT/dev-workflow/guard-none}"
  rc_is "link なし: cleanup は exit 0" 0
}
case_P4() {
  CID=P4; TAG=""
  local n0 m0 pid i
  # 印を書いた後の失敗: index がコンフリクト中 → 縮退。記録も印も残らない
  base_repo p4a
  mk_conflict
  GIT "$R" merge other >/dev/null 2>&1 || true
  n0="$(nstates)"; m0="$(nmarks)"
  run take --cwd "$R" --task-md task/t.md
  rc_is "印の後の失敗(unmerged): exit 30" 30
  ckeq "印の後の失敗(unmerged): 記録が残らない" "$(nstates)" "$n0"
  ckeq "印の後の失敗(unmerged): 印が残らない" "$(nmarks)" "$m0"
  # 退避の上限超え
  base_repo p4b
  dd if=/dev/zero of="$R/big.bin" bs=1 count=0 seek=209715201 2>/dev/null
  run_slow take --cwd "$R" --task-md task/t.md
  rc_is "印の後の失敗(上限超え): exit 30" 30
  ckeq "印の後の失敗(上限超え): 記録が残らない" "$(nstates)" "$n0"
  ckeq "印の後の失敗(上限超え): 印が残らない" "$(nmarks)" "$m0"
  # 印を書いた後に停止の信号(TERM)
  base_repo p4c
  rm -f -- "$WORK/p4-blocked" "$WORK/p4-release"
  PATH="$STUBS/gitblock:$PATH" bash "$TARGET" take --cwd "$R" --task-md task/t.md </dev/null >"$CASE_OUT" 2>"$CASE_ERR" &
  pid=$!
  i=0
  while [ ! -e "$WORK/p4-blocked" ] && [ "$i" -lt 600 ]; do sleep 0.1; i=$((i + 1)); done
  ckt "TERM(前提): 印を書いた後の git status で止まっている" test -e "$WORK/p4-blocked"
  ckeq "TERM(前提): 止まっている間は印が 1 つ増えている" "$(nmarks)" "$((m0 + 1))"
  kill -TERM "$pid" 2>/dev/null || true
  : >"$WORK/p4-release"
  RC=0; wait "$pid" || RC=$?
  TIMED_OUT=0; show take '(TERM)'
  rc_is "TERM: exit 20" 20
  ckeq "TERM: 記録が残らない" "$(nstates)" "$n0"
  ckeq "TERM: 印が残らない" "$(nmarks)" "$m0"
  rm -f -- "$WORK/p4-blocked" "$WORK/p4-release"
  # link が印を作った直後(link から戻る前)に TERM
  base_repo p4d
  rm -f -- "$WORK/p4-linked" "$WORK/p4-link-release"
  PATH="$STUBS/linkslow:$PATH" bash "$TARGET" take --cwd "$R" --task-md task/t.md </dev/null >"$CASE_OUT" 2>"$CASE_ERR" &
  pid=$!
  i=0
  while [ ! -e "$WORK/p4-linked" ] && [ "$i" -lt 600 ]; do sleep 0.1; i=$((i + 1)); done
  ckt "link の直後の TERM(前提): link の中で止まっている" test -e "$WORK/p4-linked"
  ckeq "link の直後の TERM(前提): 止まっている間は印が 1 つ増えている" "$(nmarks)" "$((m0 + 1))"
  kill -TERM "$pid" 2>/dev/null || true
  : >"$WORK/p4-link-release"
  RC=0; wait "$pid" || RC=$?
  TIMED_OUT=0; show take '(link の直後の TERM)'
  rc_is "link の直後の TERM: exit 20" 20
  ckeq "link の直後の TERM: 記録が残らない" "$(nstates)" "$n0"
  ckeq "link の直後の TERM: 印が残らない" "$(nmarks)" "$m0"
  rm -f -- "$WORK/p4-linked" "$WORK/p4-link-release"
}
case_P5() {
  CID=P5; TAG=""
  local n0 m0 base
  base_repo p5
  base="$PROT_REAL/dev-workflow"
  mkdir -p -- "$base" "$R/taskA" "$R/taskB"
  write_task "$R/taskA/t.md"
  write_task "$R/taskB/t.md"
  rm -f -- "$R/task/t.md"
  ln -s -- "$R/taskA/t.md" "$R/task/t.md"
  n0="$(nstates)"; m0="$(nmarks)"
  # 対照: 印を書いた後にタスク MD の在るフォルダが変わる → 自分の印を消し、OWNER_MARK=no で続ける
  export P5_SWAP_LINK="$R/task/t.md" P5_SWAP_TARGET="$R/taskB/t.md" FIXED_GUARD_SUFFIX=p5ok
  runp "$STUBS/swaplink:$STUBS/fixedtmp" take --cwd "$R" --task-md task/t.md
  unset FIXED_GUARD_SUFFIX
  rc_is "フォルダの変化(対照): take が exit 0" 0
  out_line "フォルダの変化(対照): 指す先が張り替わった" "TASKMD_REAL=$R/taskB/t.md"
  out_line "フォルダの変化(対照): OWNER_MARK=no" 'OWNER_MARK=no'
  err_has "フォルダの変化(対照): NOTE を出す" 'NOTE: 所属の印を書けない: タスク MD の在るフォルダが、印を書いた後に変わった'
  ckf "フォルダの変化(対照): 古い所属の印は残らない" test -e "$base/owner-p5ok"
  run cleanup --state "$base/guard-p5ok"
  rc_is "フォルダの変化(対照): cleanup は exit 0" 0
  # 同じ変化で、印を消せない(置き場の直下の owner-* の削除だけを失敗させる)→ 終了値 20 で止め、外部委託を行わない
  ln -sfn -- "$R/taskA/t.md" "$R/task/t.md"
  export FIXED_GUARD_SUFFIX=p5ng
  runp "$STUBS/swaplink:$STUBS/rmfail:$STUBS/fixedtmp" take --cwd "$R" --task-md task/t.md
  unset FIXED_GUARD_SUFFIX P5_SWAP_LINK P5_SWAP_TARGET
  rc_is "印を消せない: take が exit 20" 20
  err_has "印を消せない: ERROR を出す" 'ERROR [internal] 所属の印を消せない(タスク MD の在るフォルダが、印を書いた後に変わった'
  ckeq "印を消せない: stdout に STATE_DIR を出さない" "$(out_count '^STATE_DIR=')" 0
  ckeq "印を消せない: stdout に OWNER_MARK を出さない" "$(out_count '^OWNER_MARK=')" 0
  ckeq "印を消せない: 記録が残らない" "$(nstates)" "$n0"
  ckf "印を消せない: 記録 guard-p5ng が残らない" test -e "$base/guard-p5ng"
  err_has "印を消せない: 残った印を NOTE で知らせる" 'NOTE: 所属の印を消せずに残った'
  ckeq "印を消せない: 残った印は対応する記録の無い 1 つだけ" "$(nmarks)" "$((m0 + 1))"
  rm -f -- "$base/owner-p5ng" "$WORK/p5-rm-refused"
  # 同じ変化で、削除を断られた後に印の属性も取れない(消えたか確かめられない)→ 終了値 20 で止める
  ln -sfn -- "$R/taskA/t.md" "$R/task/t.md"
  export P5_SWAP_LINK="$R/task/t.md" P5_SWAP_TARGET="$R/taskB/t.md" FIXED_GUARD_SUFFIX=p5un
  runp "$STUBS/swaplink:$STUBS/rmfail:$STUBS/statfail:$STUBS/fixedtmp" take --cwd "$R" --task-md task/t.md
  unset FIXED_GUARD_SUFFIX P5_SWAP_LINK P5_SWAP_TARGET
  ckt "確かめられない(前提): rm が owner-* の削除を断った" test -e "$WORK/p5-rm-refused"
  rc_is "確かめられない: take が exit 20" 20
  err_has "確かめられない: ERROR を出す" 'ERROR [internal] 所属の印を消せたか確かめられない(タスク MD の在るフォルダが、印を書いた後に変わった'
  ckeq "確かめられない: stdout に STATE_DIR を出さない" "$(out_count '^STATE_DIR=')" 0
  ckeq "確かめられない: stdout に OWNER_MARK を出さない" "$(out_count '^OWNER_MARK=')" 0
  ckeq "確かめられない: 記録が残らない" "$(nstates)" "$n0"
  err_has "確かめられない: 残ったエントリを NOTE で知らせる" 'NOTE: 所属の印の名前に、自分の印と確かめられないエントリが残った'
  ckeq "確かめられない: 残った印は対応する記録の無い 1 つだけ" "$(nmarks)" "$((m0 + 1))"
  rm -f -- "$base/owner-p5un" "$WORK/p5-rm-refused"
}
case_P6() {
  CID=P6; TAG=""
  local n0 m0 base outside
  base_repo p6
  base="$PROT_REAL/dev-workflow"
  outside="$WORK/p6-other-project/task"
  mkdir -p -- "$base" "$R/taskA" "$outside"
  write_task "$R/taskA/t.md"
  write_task "$outside/t.md"
  rm -f -- "$R/task/t.md"
  ln -s -- "$R/taskA/t.md" "$R/task/t.md"
  n0="$(nstates)"; m0="$(nmarks)"
  rm -f -- "$WORK/p6-stat-fail"
  # link の直後に、タスク MD を作業ツリーの外(別のプロジェクト)へ張り替え、印の属性も取れなくする。
  # 書いた印を確かめられないので、古い所属の印を残したまま続けず、終了値 20 で止める(外部委託を行わない)
  export P6_SWAP_LINK="$R/task/t.md" P6_SWAP_TARGET="$outside/t.md" FIXED_GUARD_SUFFIX=p6un
  runp "$STUBS/statlink:$STUBS/statfail:$STUBS/fixedtmp" take --cwd "$R" --task-md task/t.md
  unset FIXED_GUARD_SUFFIX P6_SWAP_LINK P6_SWAP_TARGET
  ckt "link の後に属性を取れない(前提): link が印を付けた" test -e "$WORK/p6-stat-fail"
  ckt "link の後に属性を取れない(前提): タスク MD は作業ツリーの外を指す" test "$(readlink -- "$R/task/t.md")" = "$outside/t.md"
  rc_is "link の後に属性を取れない: take が exit 20" 20
  err_has "link の後に属性を取れない: ERROR を出す" 'ERROR [internal] 所属の印を消せたか確かめられない(書いた印を確かめられない'
  ckeq "link の後に属性を取れない: stdout に STATE_DIR を出さない" "$(out_count '^STATE_DIR=')" 0
  ckeq "link の後に属性を取れない: stdout に OWNER_MARK を出さない" "$(out_count '^OWNER_MARK=')" 0
  ckeq "link の後に属性を取れない: 記録が残らない" "$(nstates)" "$n0"
  err_has "link の後に属性を取れない: 残ったエントリを NOTE で知らせる" 'NOTE: 所属の印の名前に、自分の印と確かめられないエントリが残った'
  ckeq "link の後に属性を取れない: 残った印は対応する記録の無い 1 つだけ" "$(nmarks)" "$((m0 + 1))"
  rm -f -- "$base/owner-p6un" "$WORK/p6-stat-fail"
  # 対照: 同じ張り替えでも属性を取れれば、印を書いた後のフォルダの変化として自分の印を消し、OWNER_MARK=no で続ける
  ln -sfn -- "$R/taskA/t.md" "$R/task/t.md"
  export P5_SWAP_LINK="$R/task/t.md" P5_SWAP_TARGET="$outside/t.md" FIXED_GUARD_SUFFIX=p6ok
  runp "$STUBS/swaplink:$STUBS/fixedtmp" take --cwd "$R" --task-md task/t.md
  unset FIXED_GUARD_SUFFIX P5_SWAP_LINK P5_SWAP_TARGET
  rc_is "属性を取れる(対照): take が exit 0" 0
  out_line "属性を取れる(対照): OWNER_MARK=no" 'OWNER_MARK=no'
  ckf "属性を取れる(対照): 古い所属の印は残らない" test -e "$base/owner-p6ok"
  run cleanup --state "$base/guard-p6ok"
  rc_is "属性を取れる(対照): cleanup は exit 0" 0
}
case_P7() {
  CID=P7; TAG=""
  local sd mark
  base_repo p7
  mkdir -p -- "$WORK/p7-launch/relative-tmp"
  # 起動場所(p7-launch)と --cwd が違い、TMPDIR が相対パス: 外部の実装役は --cwd で起動するので指す先が変わる。
  # 印を書かずに OWNER_MARK=no で続ける
  RC=0
  ( cd "$WORK/p7-launch" && TMPDIR=relative-tmp guard bash "$TARGET" take --cwd "$R" --task-md "$R/task/t.md" \
      </dev/null >"$CASE_OUT" 2>"$CASE_ERR" ) || RC=$?
  mark_timeout; show take '(相対の TMPDIR)'
  rc_is "相対の TMPDIR: take が exit 0(止めない)" 0
  out_line "相対の TMPDIR: OWNER_MARK=no" 'OWNER_MARK=no'
  err_has "相対の TMPDIR: 理由の NOTE" 'NOTE: 所属の印を書けない: TMPDIR が相対パス'
  sd="$(sed -n 's/^STATE_DIR=//p' "$CASE_OUT")"
  ckf "相対の TMPDIR: 印を作らない" test -e "$(mark_of "${sd:-$PROT/dev-workflow/guard-none}")"
  run cleanup --state "${sd:-$PROT/dev-workflow/guard-none}"
  rc_is "相対の TMPDIR: cleanup は exit 0" 0
  # 対照: 同じフォルダを絶対パスで渡せば印を書き、tmpdir はそのフォルダ
  RC=0
  ( cd "$WORK/p7-launch" && TMPDIR="$WORK/p7-launch/relative-tmp" guard bash "$TARGET" take --cwd "$R" --task-md "$R/task/t.md" \
      </dev/null >"$CASE_OUT" 2>"$CASE_ERR" ) || RC=$?
  mark_timeout; show take '(絶対の TMPDIR)'
  rc_is "絶対の TMPDIR(対照): take が exit 0" 0
  out_line "絶対の TMPDIR(対照): OWNER_MARK=yes" 'OWNER_MARK=yes'
  mark="$(mark_of "$(sed -n 's/^STATE_DIR=//p' "$CASE_OUT")")"
  ckt "絶対の TMPDIR(対照): tmpdir はそのフォルダ" inx "$mark" "tmpdir${TAB}$(hex_of "$WORK/p7-launch/relative-tmp")"
}
case_P8() {
  CID=P8; TAG=""
  local n0 m0 base
  base_repo p8
  base="$PROT_REAL/dev-workflow"
  mkdir -p -- "$base" "$R/taskA" "$R/taskB"
  write_task "$R/taskA/t.md"
  write_task "$R/taskB/t.md"
  rm -f -- "$R/task/t.md"
  ln -s -- "$R/taskA/t.md" "$R/task/t.md"
  n0="$(nstates)"; m0="$(nmarks)"
  rm -f -- "$WORK/p5-rm-refused"
  # 印を書いた後にフォルダが変わり、削除を断られた後は、親を検索できても印の [ -e ]・[ -L ] だけが偽になる。
  # 「無い」と確かめられない(親の一覧には名前が在る)ので、控えを保ったまま終了値 20 で止める
  rune BASH_ENV="$WORK/p8-env.sh" PATH="$STUBS/swaplink:$STUBS/rmfail:$STUBS/fixedtmp:$PATH" \
    P5_SWAP_LINK="$R/task/t.md" P5_SWAP_TARGET="$R/taskB/t.md" FIXED_GUARD_SUFFIX=p8un -- take --cwd "$R" --task-md task/t.md
  ckt "属性だけ取れない(前提): rm が owner-* の削除を断った" test -e "$WORK/p5-rm-refused"
  ckt "属性だけ取れない(前提): 印は名前に残っている" test -f "$base/owner-p8un"
  rc_is "属性だけ取れない: take が exit 20" 20
  err_has "属性だけ取れない: ERROR を出す" 'ERROR [internal] 所属の印を消せたか確かめられない(タスク MD の在るフォルダが、印を書いた後に変わった'
  ckeq "属性だけ取れない: stdout に STATE_DIR を出さない" "$(out_count '^STATE_DIR=')" 0
  ckeq "属性だけ取れない: 記録が残らない" "$(nstates)" "$n0"
  rm -f -- "$base/owner-p8un" "$WORK/p5-rm-refused"
  # cleanup でも、印の [ -e ]・[ -L ] だけが偽のとき「印が無い」にせず、確かめられないとして終了値 20
  ln -sfn -- "$R/taskA/t.md" "$R/task/t.md"
  export FIXED_GUARD_SUFFIX=p8cl
  runp "$STUBS/fixedtmp" take --cwd "$R" --task-md task/t.md
  unset FIXED_GUARD_SUFFIX
  out_line "cleanup で属性だけ取れない(前提): OWNER_MARK=yes" 'OWNER_MARK=yes'
  : >"$WORK/p5-rm-refused"
  rune BASH_ENV="$WORK/p8-env.sh" -- cleanup --state "$base/guard-p8cl"
  rc_is "cleanup で属性だけ取れない: exit 20" 20
  err_has "cleanup で属性だけ取れない: ERROR を出す" 'ERROR [internal] 保護領域は消したが、所属の印が残ったか確かめられない'
  ckf "cleanup で属性だけ取れない: 記録は消える" test -e "$base/guard-p8cl"
  ckt "cleanup で属性だけ取れない: 印は残る(消せたと言わない)" test -f "$base/owner-p8cl"
  rm -f -- "$base/owner-p8cl" "$WORK/p5-rm-refused"
  ckeq "属性だけ取れない: 試験の後に印が増えていない" "$(nmarks)" "$m0"
}
case_P9() {
  CID=P9; TAG=""
  local sd
  base_repo p9
  mkdir -p -- "$WORK/p9-tmp"
  # tmpdir の 16 進の変換だけが失敗する: 空の tmpdir の印を公開せず、OWNER_MARK=no で続ける
  rune TMPDIR="$WORK/p9-tmp" P9_OD_FAIL="$WORK/p9-tmp" PATH="$STUBS/odfail:$PATH" -- take --cwd "$R" --task-md task/t.md
  rc_is "tmpdir の変換の失敗: take が exit 0(止めない)" 0
  out_line "tmpdir の変換の失敗: OWNER_MARK=no" 'OWNER_MARK=no'
  err_has "tmpdir の変換の失敗: 理由の NOTE" 'NOTE: 所属の印を書けない: パスを 16 進にできない'
  sd="$(sed -n 's/^STATE_DIR=//p' "$CASE_OUT")"
  ckf "tmpdir の変換の失敗: 印を作らない" test -e "$(mark_of "${sd:-$PROT/dev-workflow/guard-none}")"
  run cleanup --state "${sd:-$PROT/dev-workflow/guard-none}"
  rc_is "tmpdir の変換の失敗: cleanup は exit 0" 0
  # 対照: 同じ od の代わりでも、失敗させる文字列が別なら印を書く
  rune TMPDIR="$WORK/p9-tmp" P9_OD_FAIL="$WORK/p9-none" PATH="$STUBS/odfail:$PATH" -- take --cwd "$R" --task-md task/t.md
  rc_is "変換が通る(対照): take が exit 0" 0
  out_line "変換が通る(対照): OWNER_MARK=yes" 'OWNER_MARK=yes'
  ckt "変換が通る(対照): tmpdir の値が入る" inx "$(mark_of "$(sed -n 's/^STATE_DIR=//p' "$CASE_OUT")")" "tmpdir${TAB}$(hex_of "$WORK/p9-tmp")"
}

# ════════════════════════ L 変異テスト ════════════════════════
MUT_TABLE=""
MUT_EXTRA_ENV=()   # 変異の子プロセスで流すスイートへ足す環境変数(NAME=値 の配列。既定は空)
mkvariant() { # $1=出力パス 残り=sed 式(対象の写しに 1 回の sed でまとめて当てる)。sed が失敗したら 1
  local o="$1" e args=()
  shift
  for e in "$@"; do args[${#args[@]}]="-e"; args[${#args[@]}]="$e"; done
  sed "${args[@]}" "$TARGET" >"$o" || return 1
  cp -- "$SCRIPT_DIR/restore-taskmd.py" "$SCRIPT_DIR/diff-snapshot.sh" "$(dirname -- "$o")/" || return 1
}
# 変異を選んだか(--only が無い・L がある・L-<記号> がある、のときだけ真)
sel_mut() { # $1=記号
  local id
  [ -n "$ONLY" ] || return 0
  for id in ${ONLY//,/ }; do
    if [ "$id" = L ] || [ "$id" = "L-$1" ]; then return 0; fi
  done
  return 1
}
MUT_RAN=" "   # mutant が流れた記号(case_L の終わりで、選んだ変異が全部流れたかを見る)
mutant() { # $1=記号 $2=説明 $3=FAIL を期待するケース ID(空白区切り)残り=sed 式
  case " $MUT_IDS " in
    *" $1 "*) : ;;
    *) ng "変異($1) 記号が MUT_IDS に無い"; return 0 ;;
  esac
  sel_mut "$1" || return 0
  MUT_RAN="$MUT_RAN$1 "
  local id="$1" desc="$2" expect="$3" v out n c rc=0 only total per firsts t0="$SECONDS" pre prc=0
  shift 3
  mkdir -p "$WORK/mut/$id"
  v="$WORK/mut/$id/guard.sh"
  out="$WORK/mut/$id.out"
  if [ "$id" = e ]; then
    # 復元先の検査は helper へ移った。元の J4 が、階層検査を除いた写しを検出する。
    cp -- "$TARGET" "$v" && cp -- "$SCRIPT_DIR/diff-snapshot.sh" "$WORK/mut/$id/" || { ng "変異(e) cp が失敗しない"; return 0; }
    sed -e 's/os\.O_NOFOLLOW/0/g' -e 's/self\.check_chains()/pass/g' \
      "$SCRIPT_DIR/restore-taskmd.py" >"$WORK/mut/$id/restore-taskmd.py" || { ng "変異(e) sed が失敗しない"; return 0; }
    ckf "変異(e) helper の階層検査の無効化が空振りしない" cmp -s "$SCRIPT_DIR/restore-taskmd.py" "$WORK/mut/$id/restore-taskmd.py"
    ckt "変異(e) helper が Python 構文検査を通る" python3 -c 'import ast,sys; ast.parse(open(sys.argv[1]).read())' "$WORK/mut/$id/restore-taskmd.py"
  else
    n="$(grep -c -- "# MUT:$id\$" "$TARGET" || true)"
    ckeq "変異($id) 目印 # MUT:$id が対象に 1 行だけ在る" "$n" 1
    mkvariant "$v" "$@" || { ng "変異($id) sed が失敗しない"; return 0; }
    ckf "変異($id) sed が空振りしていない(写しが対象と違う)" cmp -s "$TARGET" "$v"
  fi
  ckt "変異($id) 写しが bash -n を通る" bash -n "$v"
  only="$(printf '%s' "$expect" | tr ' ' ','),E1"
  if [ "$id" = e ]; then
    # 前提: 元の対象で J1(正常な復元)が通ること。環境で復元が使えない(起動時の試しで
    # REASON=fd-copy-unavailable。macOS など)ときだけ変異 e を省き、数えない。それ以外の崩れは FAIL(#296)
    pre="$WORK/mut/$id-pre.out"
    guard_t "$T_MUT" env HOME="$REAL_HOME" IMPLEMENT_GUARD="$TARGET" IMPLEMENT_GUARD_SELFTEST_PROT="$PROT" \
      ${MUT_EXTRA_ENV[@]+"${MUT_EXTRA_ENV[@]}"} bash "$SELF_PATH" -v --only J1 </dev/null >"$pre" 2>&1 || prc=$?
    if [ "$VERBOSE" -eq 1 ]; then echo "=== [L] 変異($id) の前提の子プロセスで流すスイート(元の対象の J1)→ rc=$prc"; cat "$pre"; fi
    case "$prc" in
      124|137) ng "変異(e) 前提の子プロセスで流すスイート(元の対象の J1)が外側タイムアウトしていない(rc=$prc)"; return 0 ;;
      *) : ;;
    esac
    if [ "$prc" -eq 0 ] && grep -q -- '^PASS  J1 ' "$pre" && ! grep -q -- '^FAIL  J1 ' "$pre"; then
      :
    elif [ "$prc" -eq 1 ] && grep -q -- '^FAIL  J1 ' "$pre" && grep -qx -- 'REASON=fd-copy-unavailable' "$pre"; then
      echo "NOTE: 変異(e) を省く: この環境では復元が起動時の試しで止まる(REASON=fd-copy-unavailable。macOS など。#285・#271)"
      MUT_TABLE="$MUT_TABLE
  (e) 復元先の階層検査を外す → 省いた(元の対象の J1: rc=1・REASON=fd-copy-unavailable)"
      return 0
    else
      ng "変異(e) 前提: 元の対象で J1(正常な復元)が通る(rc=$prc)"
      return 0
    fi
    # 対照に J1 を足す: 写しの helper が実行時に動くことを見る(E1 は復元の処理を使わない)
    only="$only,J1"
  fi
  guard_t "$T_MUT" env HOME="$REAL_HOME" IMPLEMENT_GUARD="$v" IMPLEMENT_GUARD_SELFTEST_PROT="$PROT" \
    ${MUT_EXTRA_ENV[@]+"${MUT_EXTRA_ENV[@]}"} bash "$SELF_PATH" --only "$only" </dev/null >"$out" 2>&1 || rc=$?
  if [ "$VERBOSE" -eq 1 ]; then echo "=== [L] 変異($id) の子プロセスで流すスイート → rc=$rc"; cat "$out"; fi
  # 子プロセスで流すスイートが時間切れで落ちた非ゼロは「変異を検出した」ではない
  case "$rc" in
    124|137) ng "変異($id) $desc: 子プロセスで流すスイートが外側タイムアウトしていない(rc=$rc・$T_MUT 秒で打ち切られた。実行が遅い可能性)" ;;
    *) : ;;
  esac
  ckne "変異($id) $desc: スイートが非ゼロで終わる" "$rc" 0
  for c in $expect; do
    if grep -q -- "^FAIL  $c " "$out"; then ok "変異($id) $desc: ケース $c が FAIL する"
    else ng "変異($id) $desc: ケース $c が FAIL する(FAIL の行が無い)"; fi
  done
  if [ "$id" = e ]; then
    # 理由の行だけの FAIL は、写しの helper が動かないときにも出る。上書きが起きたことまで見る
    if grep -q -- '^FAIL  J4 復元先の親が symlink: リンク先の同名ファイルが無傷' "$out"; then ok "変異(e) 復元先の階層検査を外す: J4 のリンク先の上書きが起きる(無傷の行が FAIL する)"
    else ng "変異(e) 復元先の階層検査を外す: J4 のリンク先の上書きが起きる(無傷の行が FAIL する)"; fi
  fi
  if [ "$id" = b ]; then
    # G7 の FAIL の行は、環境で元の対象でも落ちることがある(macOS の restore-taskmd の行)。
    # 検査より先に Git を呼んだ証拠(config・hooks の「git の呼び出しが 0 回」の行)まで見る(#300)。
    # 行の名前は case_G7 の ckeq と字面を合わせる(変えたらここも直す)
    for c in config-changed hooks-changed; do
      if grep -q -- "^FAIL  G7 順序の検査($c): git の呼び出しが 0 回" "$out"; then
        ok "変異(b) $desc: G7 の $c で検査より先に Git を呼ぶ(「git の呼び出しが 0 回」の行が FAIL する)"
      else
        ng "変異(b) $desc: G7 の $c で検査より先に Git を呼ぶ(「git の呼び出しが 0 回」の行が FAIL する)"
      fi
    done
  fi
  if grep -q -- '^PASS  E1 ' "$out" && ! grep -q -- '^FAIL  E1 ' "$out"; then ok "変異($id) 対照ケース E1 は写しでも PASS する(壊れ方が変異に固有)"
  else ng "変異($id) 対照ケース E1 は写しでも PASS する"; fi
  if [ "$id" = e ]; then
    if grep -q -- '^PASS  J1 ' "$out" && ! grep -q -- '^FAIL  J1 ' "$out"; then ok "変異(e) 対照ケース J1(正常な復元)は写しでも PASS する(写しの補助が実行時に動く)"
    else ng "変異(e) 対照ケース J1(正常な復元)は写しでも PASS する(写しの補助が実行時に動く)"; fi
  fi
  # 表: ケース ID ごとの FAIL 件数と、各ケースで最初に FAIL した行(全文は -v で出る)
  total="$(grep -c -- '^FAIL  ' "$out" || true)"
  per=""
  firsts=""
  for c in $(grep -- '^FAIL  ' "$out" | cut -d' ' -f3 | LC_ALL=C sort -u); do
    per="$per $c=$(grep -c -- "^FAIL  $c " "$out" || true)"
    firsts="$firsts
      $(grep -m 1 -- "^FAIL  $c " "$out" | sed 's/^FAIL  //')"
  done
  MUT_TABLE="$MUT_TABLE
  ($id) $desc
      → 子プロセスで流すスイートの終了コード $rc / FAIL $total 件(${per# })/ $((SECONDS - t0)) 秒${firsts:-
      (FAIL したケースなし)}"
}
case_L() {
  CID=L; TAG=""
  local lb la
  mutant a "ダイジェスト照合を外す" "G1 G2 G3" '/# MUT:a$/d'
  mutant b "hooks / config の検査を git の再取得より後ろへ動かす" "G7" '/# MUT:b$/{h;d;}' '/# ANCHOR:retake$/G'
  if sel_mut b; then
    lb="$(grep -n -- '# MUT:b$' "$WORK/mut/b/guard.sh" | cut -d: -f1 | head -n 1)"
    la="$(grep -n -- '# ANCHOR:retake$' "$WORK/mut/b/guard.sh" | cut -d: -f1 | head -n 1)"
    if [ -n "$lb" ] && [ -n "$la" ] && [ "$lb" -eq "$((la + 1))" ]; then ok "変異(b) 検査の行が再取得の行の直後へ動いている(消えただけではない)"
    else ng "変異(b) 検査の行が再取得の行の直後へ動いている(検査: ${lb:-無し} 行 / 再取得: ${la:-無し} 行)"; fi
  fi
  mutant c "前置きの -c core.fsmonitor= を外す" "B3" '/# MUT:c$/d'
  mutant d "使い捨て index をやめる" "B5" '/# MUT:d$/s/GIT_INDEX_FILE="[^"]*" //'
  mutant e "復元先の階層検査を外す" "J4"
  mutant f "正規化で [xX] 以外も潰す" "I4" '/# MUT:f$/s/\[xX\]/./'
  mutant g ".claude/reviews/ の除外をタスク MD より優先する" "E9" '/# MUT:g$/d'
  mutant h "unborn で空ツリーに切り替えない" "D1" '/# MUT:h$/d'
  mutant i "上限検査を外す" "C7" '/# MUT:i$/d'
  mutant j "hooks ディレクトリの解決に -c core.hooksPath=/dev/null つきの前置きを使う" "D2 D3" '/# MUT:j$/s/GIT_PRE_HOOKS/GIT_PRE/'
  mutant k "タスク MD の退避の失敗を u で続行する" "C1" '/# MUT:k$/d'
  mutant l "① から -c diff.autoRefreshIndex=false を外す" "B1" '/# MUT:l$/d'
  mutant m "保護領域の候補の .. の正規化を外す" "C9 C10" '/# MUT:m$/d'
  mutant n "origin 固有検査だけを外す" "M2" '/# MUT:n$/d'
  mutant o "明示 GLOBAL root の候補化を外す" "M11" '/# MUT:o$/s/enqueue_config_path "\$GIT_CONFIG_GLOBAL"/true/'
  mutant p "設定本文の累積読取上限を外す" "M23" '/# MUT:p$/d'
  mutant r "実効Gitの予定読取予約を外す" "M24" '/# MUT:r$/d'
  mutant w "隔離parserでHOMEをscratchへ置換する" "N11" '/# MUT:w$/s/.*/  home_env=("HOME=$CONFIG_PARSE_CWD") # MUT:w/'
  mutant s "生成設定とmetadataの有限予約を外す" "N4" '/# MUT:s$/s/reserve_config_bytes "\$GENERATED_COST"/:/'
  mutant u "下のリポジトリで明示的に起動する Git の設定予約を外す" "N5" '/# MUT:u$/s/reserve_config_bytes "\${CTX_MAIN_COST\[\$1\]}"/:/'
  mutant v "親のリポジトリの中で下のリポジトリの refs を暗黙に読む予約を外す" "N5" '/# MUT:v$/d'
  mutant t "新selector rootの再登録停止を外す" "N2" '/# MUT:t$/d'
  mutant q "再帰 include の解析を外す" "M7" '/# MUT:q$/s/parse_candidate_includes "\$CAND_LOGICAL" "\$CAND_HAD_LINK"/true/'
  # x・y・z は M26 の検出力を見る。Apple Git の Mac では、対照 E1 を system 設定を外して通し、
  # M26 の実機の分岐(-u GIT_CONFIG_NOSYSTEM)で落とす
  if [ "$REAL_IS_APPLE" -eq 1 ] && { sel_mut x || sel_mut y || sel_mut z; }; then MUT_EXTRA_ENV=(GIT_CONFIG_NOSYSTEM=1); fi
  mutant x "Apple Git の追加の system 設定の候補化を外す" "M26" '/# MUT:x$/s/.*/      : # MUT:x/'
  if sel_mut x; then ckeq "変異(x) 写しの目印の行が : だけになった" "$(grep -cE -- '^[[:space:]]*: # MUT:x$' "$WORK/mut/x/guard.sh" || true)" 1; fi
  mutant y "下のリポジトリの文脈の Apple Git の追加の system 設定の候補化を外す" "M26" '/# MUT:y$/s/.*/  : # MUT:y/'
  if sel_mut y; then ckeq "変異(y) 写しの目印の行が : だけになった" "$(grep -cE -- '^[[:space:]]*: # MUT:y$' "$WORK/mut/y/guard.sh" || true)" 1; fi
  mutant z "Apple Git の判定(git version の形の検査)を外す" "M26" '/# MUT:z$/s/.*/        if true; then # MUT:z/'
  mutant aa "親のリポジトリの状態を集める git に組を渡さない" "B13 B15" '/# MUT:aa$/s/env "\${TOP_ENV\[@\]}" //'
  mutant ab "下のリポジトリの git に、その場所の組でなく親の組を渡す" "B14 B18" '/# MUT:ab$/s/GUARD_ENV\[@\]/TOP_ENV[@]/'
  mutant ac "集め終えた後の作り直しの照合を外す" "B16" '/# MUT:ac$/s/.*/  return 0/'
  mutant ad "使い捨ての index を作る git だけ組を外す" "B13" '/# MUT:ad$/s/guard_git/git/'
  mutant ae "write-tree だけ組を外す" "B13" '/# MUT:ae$/s/guard_git/git/'
  mutant af "stash の一覧だけ組を外す" "B13 B15" '/# MUT:af$/s/guard_git/git/'
  mutant ag "組のキーと値の検査を外す" "B17" '/# MUT:ag$/s/return 1/:/'
  MUT_EXTRA_ENV=()
  if sel_mut z; then ckeq "変異(z) 写しの目印の行が if true; then だけになった" "$(grep -cE -- '^[[:space:]]*if true; then # MUT:z$' "$WORK/mut/z/guard.sh" || true)" 1; fi
  # 選んだ変異のうち、mutant が流れなかったもの(MUT_IDS にあるのに、上で呼んでいない記号)は FAIL にする
  local m
  for m in $MUT_IDS; do
    if sel_mut "$m"; then
      case "$MUT_RAN" in *" $m "*) : ;; *) ng "変異($m) case_L が mutant を呼んでいない" ;; esac
    fi
  done
}

# ════════════════════════ M 開始時の設定 origin ════════════════════════
origin_repo() { # $1=名前 $2=tracked|ignored
  base_repo "$1"
  mkdir -p "$R/settings"
  printf '[core]\n fsmonitor = before\n[private]\n token = ORIGIN_SECRET_219\n' >"$R/settings/active.inc"
  if [ "$2" = ignored ]; then printf 'settings/\n' >"$R/.gitignore"; fi
  GIT "$R" add -A -- . ':!task'
  GIT "$R" commit -qm 'include fixture'
  GIT "$R" config include.path ../settings/active.inc
  take "$R" task/t.md
  rc_is "origin $2: take 成功" 0
}
case_M1() {
  CID=M1; TAG=""
  origin_repo m1 tracked
  local idx="$(sha_of "$R/.git/index")"
  : >"$GITLOG"; : >"$TRACE"
  runp "$STUBS/gitlog" compare "${ARGS[@]}" --run-rc 0
  rc_is "origin 不変の正常対照 → 0" 0
  out_line "origin 不変: normal" 'RESULT=normal'
  ckne "origin 不変: Git 呼出記録の対照" "$(gitlog_n)" 0
  ckeq "origin 不変: index 不変" "$(sha_of "$R/.git/index")" "$idx"
}
case_M2() { # origin 固有の変異検出先。root は変えない
  CID=M2; TAG="[類型:内容変更] "
  local mode root_sha idx
  for mode in tracked ignored; do
    origin_repo "m2-$mode" "$mode"
    root_sha="$(sha_of "$R/.git/config")"; idx="$(sha_of "$R/.git/index")"
    printf '[core]\n fsmonitor = %s\n[private]\n token = ORIGIN_SECRET_219\n' "$STUBS/trace.sh" >"$R/settings/active.inc"
    : >"$GITLOG"; : >"$TRACE"
    runp "$STUBS/gitlog" compare "${ARGS[@]}" --run-rc 0
    rc_is "$mode include 値変更 → 33" 33
    out_line "$mode include 値変更: reason" 'REASON=config-changed'
    out_line "$mode include 値変更: Git未起動" 'GIT_SKIPPED=yes'
    ckeq "$mode include 値変更: Git 0 回" "$(gitlog_n)" 0
    ckeq "$mode include 値変更: 痕跡 0" "$(trace_n)" 0
    ckeq "$mode include 値変更: root 不変" "$(sha_of "$R/.git/config")" "$root_sha"
    ckeq "$mode include 値変更: index 不変" "$(sha_of "$R/.git/index")" "$idx"
  done
}


origin_rejected() { # $1=説明。Git 呼出しと実行痕跡を別々に確認
  : >"$GITLOG"; : >"$TRACE"
  runp "$STUBS/gitlog" compare "${ARGS[@]}" --run-rc 0
  rc_is "$1 → 33" 33
  out_line "$1: config-changed" 'REASON=config-changed'
  out_line "$1: Git未起動" 'GIT_SKIPPED=yes'
  ckeq "$1: Git 0 回" "$(gitlog_n)" 0
  ckeq "$1: 痕跡 0" "$(trace_n)" 0
}
case_M3() {
  CID=M3; TAG=""
  local how
  for how in removed fifo directory symlink parent parentlink unreadable; do
    origin_repo "m3-$how" ignored
    case "$how" in
      symlink)
        mv "$R/settings/active.inc" "$R/settings/real.inc"
        ln -s real.inc "$R/settings/active.inc"
        take "$R" task/t.md
        rc_is "symlink 正常対照: take" 0
        run compare "${ARGS[@]}" --run-rc 0
        rc_is "symlink 正常対照: compare" 0 ;;
      parentlink)
        mv "$R/settings" "$R/settings-real"
        ln -s settings-real "$R/settings"
        take "$R" task/t.md
        rc_is "親 symlink 正常対照: take" 0
        run compare "${ARGS[@]}" --run-rc 0
        rc_is "親 symlink 正常対照: compare" 0 ;;
    esac
    case "$how" in
      removed) rm "$R/settings/active.inc" ;;
      fifo) rm "$R/settings/active.inc"; mkfifo "$R/settings/active.inc" ;;
      directory) rm "$R/settings/active.inc"; mkdir "$R/settings/active.inc" ;;
      symlink) rm "$R/settings/active.inc"; ln -s ./real.inc "$R/settings/active.inc" ;;
      parent)
        mv "$R/settings" "$R/settings-old"
        mkdir "$R/settings"
        cp "$R/settings-old/active.inc" "$R/settings/active.inc" ;;
      parentlink) rm "$R/settings"; ln -s ./settings-real "$R/settings" ;;
      unreadable)
        if [ "$IS_ROOT" -eq 1 ]; then ok "root のため読取拒否は実測不能"; continue; fi
        chmod 000 "$R/settings/active.inc" ;;
    esac
    origin_rejected "origin $how"
    if [ "$how" = unreadable ]; then chmod 600 "$R/settings/active.inc"; fi
  done
}
case_M4() {
  CID=M4; TAG=""
  base_repo m4
  mkdir -p "$R/config/actual" "$R/config/alias"
  # symlink の中にある相対 include は、実体の親ではなく alias の親を基準に Git が解決する。
  printf '[include]\n path = next.inc\n' >"$R/config/actual/entry.inc"
  printf '[include]\n path = lower.inc\n' >"$R/config/actual/dormant.inc"
  printf '[demo]\n value = ORIGIN_SECRET_219\n' >"$R/config/alias/next.inc"
  printf '[demo]\n value = inactive-alias\n' >"$R/config/alias/lower.inc"
  printf '[demo]\n value = wrong-place\n' >"$R/config/actual/next.inc"
  printf '[demo]\n value = inactive-wrong-place\n' >"$R/config/actual/lower.inc"
  ln -s ../actual/entry.inc "$R/config/alias/entry.inc"
  ln -s ../actual/dormant.inc "$R/config/alias/dormant.inc"
  GIT "$R" config include.path ../config/alias/entry.inc
  GIT "$R" config includeIf.onbranch:never.path ../config/alias/dormant.inc
  take "$R" task/t.md
  rc_is "相対 include + symlink + 多段: take" 0
  run compare "${ARGS[@]}" --run-rc 0
  rc_is "相対 include + symlink + 多段: 無変更成功" 0
  printf '[demo]\n value = changed\n' >"$R/config/alias/next.inc"
  origin_rejected "Git が読む alias 側の多段 include"
  printf '[demo]\n value = ORIGIN_SECRET_219\n' >"$R/config/alias/next.inc"
  run config-check "${ARGS[@]}"
  rc_is "相対 include + symlink + 多段: 復元後の config-check" 0
  out_line "相対 include + symlink + 多段: config-check CONFIG=same" 'CONFIG=same'
  out_line "相対 include + symlink + 多段: config-check GIT_SKIPPED=no" 'GIT_SKIPPED=no'
  ckeq "相対 include + symlink + 多段: config-check stderr 空" "$(wc -c <"$CASE_ERR")" 0
  printf '[demo]\n value = inactive-changed\n' >"$R/config/alias/lower.inc"
  origin_rejected "Git が読まない alias 側の相対 include"

  base_repo m4linked
  local main="$R" linked="$WORK/m4-linked"
  mkdir "$main/settings"
  printf '[demo]\n value = stable\n' >"$main/settings/main.inc"
  GIT "$main" config include.path ../settings/main.inc
  GIT "$main" worktree add -q -b linked "$linked"
  mkdir "$linked/task"; write_task "$linked/task/t.md"
  take "$linked" task/t.md
  rc_is "linked worktree の include: take" 0
  run compare "${ARGS[@]}" --run-rc 0
  rc_is "linked worktree の include: 無変更成功" 0
  printf '[demo]\n value = changed\n' >"$main/settings/main.inc"
  origin_rejected "linked worktree の common 側 include"
}
case_M5() {
  CID=M5; TAG="[類型:日本語パス] "
  local name n=0 secret=ORIGIN_SECRET_219
  for name in '日本語 空白.inc' $'tab\tname.inc' $'line\nname.inc' $'tail.inc\n' 'quote"back\slash.inc'; do
    n=$((n + 1)); base_repo "m5-$n"
    mkdir "$R/settings"
    printf '[demo]\n value = %s\n' "$secret" >"$R/settings/$name"
    GIT "$R" config include.path "$R/settings/$name"
    take "$R" task/t.md
    rc_is "特殊パス $n: take" 0
    ckf "特殊パス $n: 新規記録に値なし" inf "$STATE_DIR/snapshot/config-origins.txt" "$secret"
    run compare "${ARGS[@]}" --run-rc 0
    rc_is "特殊パス $n: 無変更成功" 0
    printf '[demo]\n value = changed-%s\n' "$secret" >"$R/settings/$name"
    origin_rejected "特殊パス $n 値変更"
    ckf "特殊パス $n: stdout に値なし" inf "$CASE_OUT" "$secret"
    ckf "特殊パス $n: stderr に値なし" inf "$CASE_ERR" "$secret"
  done
}
old_snapshot_hash() { # 現行ダイジェストの形式を使い、旧版が持つファイル集合だけの値を作る
  local f
  : >"$WORK/old-snapshot-hashes"
  for f in "$STATE_DIR/snapshot"/*; do
    printf '%s  %s\n' "$(sha_of "$f")" "${f##*/}" >>"$WORK/old-snapshot-hashes"
  done
  SNAP="$(sha_of "$WORK/old-snapshot-hashes")"
  ARGS=(--cwd "$R" --state "$STATE_DIR" --manifest-sha256 "$MAN" --snapshot-sha256 "$SNAP")
}
case_M6() {
  CID=M6; TAG=""
  origin_repo m6 ignored
  printf 'tampered\n' >>"$STATE_DIR/snapshot/config-origins.txt"
  run compare "${ARGS[@]}" --run-rc 0
  incomparable "origin 記録改変" snapshot-digest
  # record を削除し、その集合に対して取得した正規ダイジェストを渡して旧 state を再現。
  rm "$STATE_DIR/snapshot/config-origins.txt"
  old_snapshot_hash
  : >"$GITLOG"
  runp "$STUBS/gitlog" compare "${ARGS[@]}" --run-rc 0
  incomparable "旧 state" config-origin-missing
  ckeq "旧 state compare: Git 0 回" "$(gitlog_n)" 0
  run taskmd-diff "${ARGS[@]}"
  rc_is "旧 state: taskmd-diff 維持" 0
  printf 'edited\n' >"$R/task/t.md"
  run restore-taskmd "${ARGS[@]}"
  rc_is "旧 state: restore-taskmd 維持" 0
  ckeq "旧 state: 復元本文" "$(cat "$R/task/t.md")" "${TASK_BODY%$'\n'}"
  run cleanup --state "$STATE_DIR"
  rc_is "旧 state: cleanup 維持" 0
  ckf "旧 state: state 消去" test -e "$STATE_DIR"
}
case_M7() {
  CID=M7; TAG=""
  base_repo m7
  mkdir -p "$R/settings"
  GIT "$R" config include.path ../settings/dormant.inc
  take "$R" task/t.md
  rc_is "欠落 include: take" 0
  : >"$GITLOG"
  runp "$STUBS/gitlog" config-check --cwd "$R" --state "$STATE_DIR" --manifest-sha256 "$MAN" --snapshot-sha256 "$SNAP"
  rc_is "欠落 include: config-check は成功" 0
  out_line "欠落 include: CONFIG=same" 'CONFIG=same'
  out_line "欠落 include: 隔離Git使用" 'GIT_SKIPPED=no'
  ckne "欠落 include: 隔離 Git を使用" "$(gitlog_n)" 0
  printf '[core]\n fsmonitor = %s\n' "$STUBS/trace.sh" >"$R/settings/dormant.inc"
  : >"$GITLOG"; : >"$TRACE"
  runp "$STUBS/gitlog" config-check --cwd "$R" --state "$STATE_DIR" --manifest-sha256 "$MAN" --snapshot-sha256 "$SNAP"
  rc_is "欠落 include の新設: config-check は33" 33
  out_line "欠落 include の新設: config-changed" 'REASON=config-changed'
  out_line "欠落 include の新設: Git未起動" 'GIT_SKIPPED=yes'
  ckeq "欠落 include の新設: Git 0 回" "$(gitlog_n)" 0
  ckeq "欠落 include の新設: 実行痕跡0" "$(trace_n)" 0

  base_repo m7-inactive
  mkdir -p "$R/settings"
  printf '[include]\n path = lower.inc\n' >"$R/settings/dormant.inc"
  printf '# comment only\n' >"$R/settings/lower.inc"
  GIT "$R" config includeIf.onbranch:later.path ../settings/dormant.inc
  take "$R" task/t.md
  rc_is "不成立 include の下位候補: take" 0
  printf '[core]\n fsmonitor = %s\n' "$STUBS/trace.sh" >"$R/settings/lower.inc"
  : >"$GITLOG"
  runp "$STUBS/gitlog" config-check --cwd "$R" --state "$STATE_DIR" --manifest-sha256 "$MAN" --snapshot-sha256 "$SNAP"
  rc_is "不成立 include の下位変更: config-check は33" 33
  out_line "不成立 include の下位変更: config-changed" 'REASON=config-changed'
  out_line "不成立 include の下位変更: Git未起動" 'GIT_SKIPPED=yes'
  ckeq "不成立 include の下位変更: Git 0 回" "$(gitlog_n)" 0

  base_repo m7-missing-parent
  mkdir -p "$R/settings"
  GIT "$R" config include.path ../settings/new/deeper.inc
  take "$R" task/t.md
  rc_is "欠落親: take" 0
  mkdir "$R/settings-real"
  ln -s ../settings-real "$R/settings/new"
  : >"$GITLOG"
  runp "$STUBS/gitlog" config-check --cwd "$R" --state "$STATE_DIR" --manifest-sha256 "$MAN" --snapshot-sha256 "$SNAP"
  rc_is "欠落親を symlink 化: config-check は33" 33
  out_line "欠落親を symlink 化: config-changed" 'REASON=config-changed'
  ckeq "欠落親を symlink 化: Git 0 回" "$(gitlog_n)" 0

  base_repo m7-missing-parent-control
  mkdir -p "$R/settings"
  GIT "$R" config include.path ../settings/new/deeper.inc
  take "$R" task/t.md
  rc_is "欠落親の通常 directory 対照: take" 0
  mkdir "$R/settings/new"
  run config-check --cwd "$R" --state "$STATE_DIR" --manifest-sha256 "$MAN" --snapshot-sha256 "$SNAP"
  rc_is "欠落親の通常 directory 対照: config-check は成功" 0
  out_line "欠落親の通常 directory 対照: CONFIG=same" 'CONFIG=same'
}
case_M8() {
  CID=M8; TAG=""
  base_repo m8
  mkdir "$R/settings"
  printf '[demo]\n value = ORIGIN_SECRET_219\n' >"$R/settings/active.inc"
  GIT "$R" config include.path ../settings/active.inc
  take "$R" task/t.md
  rc_is "未追跡 origin: take" 0
  ckf "新規 origin 記録に設定値なし" inf "$STATE_DIR/snapshot/config-origins.txt" ORIGIN_SECRET_219
  ckt "既存の未追跡 raw 退避は維持する" inf "$STATE_DIR/files/settings/active.inc" ORIGIN_SECRET_219
  ckf "正常時 stderr に設定値なし" inf "$CASE_ERR" ORIGIN_SECRET_219
}
case_M9() { # 正規の空 file-origin 一覧と、取得失敗・旧 state は別物
  CID=M9; TAG=""
  base_repo m9
  : >"$R/.git/config"
  take "$R" task/t.md
  rc_is "空 config・file-origin 0 件: take" 0
  run compare "${ARGS[@]}" --run-rc 0
  rc_is "空 config・file-origin 0 件: compare" 0
  out_line "空 config: 正常終了" 'RESULT=normal'
}


case_M10() { # 同内容の通常ファイル再作成は許可し、内容変更は引き続き検出する
  CID=M10; TAG=""
  origin_repo m10 ignored
  local before after
  before="$(ls -id "$R/settings/active.inc" | cut -d' ' -f1)"
  cp "$R/settings/active.inc" "$R/settings/replacement.inc"
  mv "$R/settings/replacement.inc" "$R/settings/active.inc"
  after="$(ls -id "$R/settings/active.inc" | cut -d' ' -f1)"
  ckne "末端通常ファイル: 別 inode への置換を実施" "$before" "$after"
  run compare "${ARGS[@]}" --run-rc 0
  rc_is "末端通常ファイル: 同内容の atomic replace は成功" 0
  out_line "末端通常ファイル: normal" 'RESULT=normal'
  printf '[core]\n fsmonitor = %s\n' "$STUBS/trace.sh" >"$R/settings/replacement.inc"
  mv "$R/settings/replacement.inc" "$R/settings/active.inc"
  origin_rejected "末端通常ファイル: 内容変更を伴う atomic replace"
}
case_M11() { # root の明示空と system の実選択を、実ホスト外の環境だけで確認する
  CID=M11; TAG=""
  local ehome="$WORK/root-home" exdg="$WORK/root-xdg" system="$WORK/root-system" global="$WORK/root-global" system_supported=0
  mkdir -p "$ehome" "$exdg" "$system"

  base_repo m11-empty
  rune "XDG_STATE_HOME=$PROT" "HOME=$ehome" "XDG_CONFIG_HOME=$exdg" GIT_CONFIG_GLOBAL= GIT_CONFIG_SYSTEM= -- take --cwd "$R" --task-md task/t.md
  rc_is "GLOBAL/SYSTEM 明示空: take" 0
  STATE_DIR="$(sed -n 's/^STATE_DIR=//p' "$CASE_OUT")"; MAN="$(sed -n 's/^MANIFEST_SHA256=//p' "$CASE_OUT")"; SNAP="$(sed -n 's/^SNAPSHOT_SHA256=//p' "$CASE_OUT")"
  ARGS=(--cwd "$R" --state "$STATE_DIR" --manifest-sha256 "$MAN" --snapshot-sha256 "$SNAP")
  rune "XDG_STATE_HOME=$PROT" "HOME=$ehome" "XDG_CONFIG_HOME=$exdg" GIT_CONFIG_GLOBAL= GIT_CONFIG_SYSTEM= -- config-check "${ARGS[@]}"
  rc_is "GLOBAL/SYSTEM 明示空: 不変なら成功" 0
  out_line "GLOBAL/SYSTEM 明示空: CONFIG=same" 'CONFIG=same'
  rune "XDG_STATE_HOME=$PROT" "HOME=$ehome" "XDG_CONFIG_HOME=$exdg" GIT_CONFIG_SYSTEM= -- config-check "${ARGS[@]}"
  rc_is "GLOBAL 明示空の設定/未設定変更: Git前に拒否" 33
  out_line "GLOBAL 明示空の設定/未設定変更: Git未起動" 'GIT_SKIPPED=yes'
  run cleanup --state "$STATE_DIR"

  base_repo m11-global
  rune "XDG_STATE_HOME=$PROT" "HOME=$ehome" "XDG_CONFIG_HOME=$exdg" "GIT_CONFIG_GLOBAL=$global" GIT_CONFIG_SYSTEM= -- take --cwd "$R" --task-md task/t.md
  rc_is "欠落の明示GLOBAL: take" 0
  STATE_DIR="$(sed -n 's/^STATE_DIR=//p' "$CASE_OUT")"; MAN="$(sed -n 's/^MANIFEST_SHA256=//p' "$CASE_OUT")"; SNAP="$(sed -n 's/^SNAPSHOT_SHA256=//p' "$CASE_OUT")"
  ARGS=(--cwd "$R" --state "$STATE_DIR" --manifest-sha256 "$MAN" --snapshot-sha256 "$SNAP")
  printf '[core]\n fsmonitor = %s\n' "$STUBS/trace.sh" >"$global"
  : >"$GITLOG"; : >"$TRACE"
  rune "PATH=$STUBS/gitlog:$PATH" "XDG_STATE_HOME=$PROT" "HOME=$ehome" "XDG_CONFIG_HOME=$exdg" "GIT_CONFIG_GLOBAL=$global" GIT_CONFIG_SYSTEM= -- config-check "${ARGS[@]}"
  rc_is "欠落の明示GLOBAL新設: Git前に拒否" 33
  out_line "欠落の明示GLOBAL新設: Git未起動" 'GIT_SKIPPED=yes'
  ckeq "欠落の明示GLOBAL新設: Git 0 回" "$(gitlog_n)" 0
  ckeq "欠落の明示GLOBAL新設: 実行痕跡0" "$(trace_n)" 0
  run cleanup --state "$STATE_DIR"

  base_repo m11-system
  # 同じGitの機能をscratch環境で確かめ、未対応は契約どおり拒否をassertする。
  if GIT_CONFIG_NOSYSTEM=0 GIT_CONFIG_SYSTEM=/dev/null GIT "$R" var GIT_CONFIG_SYSTEM >/dev/null 2>&1; then system_supported=1; fi
  rune "XDG_STATE_HOME=$PROT" "HOME=$ehome" "XDG_CONFIG_HOME=$exdg" GIT_CONFIG_GLOBAL= "GIT_CONFIG_SYSTEM=$system/missing/../chosen.conf" GIT_CONFIG_NOSYSTEM=0 -- take --cwd "$R" --task-md task/t.md
  if [ "$system_supported" -eq 0 ]; then
    rc_is "system実選択取得が未対応: takeを拒否" 20
    out_lacks "system実選択取得が未対応: stateを返さない" 'STATE_DIR='
    return
  fi
  rc_is "system missing/../実選択: take" 0
  STATE_DIR="$(sed -n 's/^STATE_DIR=//p' "$CASE_OUT")"; MAN="$(sed -n 's/^MANIFEST_SHA256=//p' "$CASE_OUT")"; SNAP="$(sed -n 's/^SNAPSHOT_SHA256=//p' "$CASE_OUT")"
  ARGS=(--cwd "$R" --state "$STATE_DIR" --manifest-sha256 "$MAN" --snapshot-sha256 "$SNAP")
  rune "XDG_STATE_HOME=$PROT" "HOME=$ehome" "XDG_CONFIG_HOME=$exdg" GIT_CONFIG_GLOBAL= "GIT_CONFIG_SYSTEM=$system/missing/../chosen.conf" GIT_CONFIG_NOSYSTEM=0 -- config-check "${ARGS[@]}"
  rc_is "system missing/../実選択: 不変なら成功" 0
  printf '[core]\n fsmonitor = %s\n' "$STUBS/trace.sh" >"$system/chosen.conf"
  : >"$GITLOG"; : >"$TRACE"
  rune "PATH=$STUBS/gitlog:$PATH" "XDG_STATE_HOME=$PROT" "HOME=$ehome" "XDG_CONFIG_HOME=$exdg" GIT_CONFIG_GLOBAL= "GIT_CONFIG_SYSTEM=$system/missing/../chosen.conf" GIT_CONFIG_NOSYSTEM=0 -- config-check "${ARGS[@]}"
  rc_is "system 実選択leaf新設: Git前に拒否" 33
  out_line "system 実選択leaf新設: Git未起動" 'GIT_SKIPPED=yes'
  ckeq "system 実選択leaf新設: Git 0 回" "$(gitlog_n)" 0
  ckeq "system 実選択leaf新設: 実行痕跡0" "$(trace_n)" 0
  run cleanup --state "$STATE_DIR"
}
case_M12() { # 同じ include key の重複は実値だけを数え、2,000 件まで受け入れる
  CID=M12; TAG=""
  local i
  base_repo m12-normal
  mkdir "$R/settings"
  printf '# ordinary include\n' >"$R/settings/same.inc"
  printf '[include]\n' >>"$R/.git/config"
  for ((i=0; i<2000; i++)); do printf '\tpath = ../settings/same.inc\n' >>"$R/.git/config"; done
  take "$R" task/t.md
  rc_is "重複 key の実値 2,000 件: take" 0
  run config-check --cwd "$R" --state "$STATE_DIR" --manifest-sha256 "$MAN" --snapshot-sha256 "$SNAP"
  rc_is "重複 key の実値 2,000 件: config-check" 0
  run cleanup --state "$STATE_DIR"

  base_repo m12-over
  mkdir "$R/settings"
  printf '# ordinary include\n' >"$R/settings/same.inc"
  printf '[include]\n' >>"$R/.git/config"
  for ((i=0; i<2001; i++)); do printf '\tpath = ../settings/same.inc\n' >>"$R/.git/config"; done
  take "$R" task/t.md
  rc_is "重複 key の実値 2,001 件: take は内部停止" 20
}
case_M13() { # parser の異常と循環を安全に停止し、通常対照は通す
  CID=M13; TAG=""
  base_repo m13-normal
  mkdir "$R/settings"
  printf '# ordinary include\n' >"$R/settings/plain.inc"
  GIT "$R" config include.path ../settings/plain.inc
  take "$R" task/t.md
  rc_is "parser 通常対照: take" 0
  run cleanup --state "$STATE_DIR"

  base_repo m13-invalid
  printf '[include\n path = malformed\n' >>"$R/.git/config"
  take "$R" task/t.md
  rc_is "parser 構文異常: take は安全に縮退" 30

  base_repo m13-cycle
  mkdir "$R/settings"
  printf '[include]\n path = b.inc\n' >"$R/settings/a.inc"
  printf '[include]\n path = a.inc\n' >"$R/settings/b.inc"
  GIT "$R" config include.path ../settings/a.inc
  take "$R" task/t.md
  rc_is "include 循環: take は安全に縮退" 30
}
case_M14() { # HOME/XDG の未設定と空を区別し、通常の fallback も候補に残す
  CID=M14; TAG=""
  local h="$WORK/m14-home" x="$WORK/m14-xdg"
  mkdir -p "$h/.config/git" "$x/git"
  : >"$h/.gitconfig"; : >"$h/.config/git/config"; : >"$x/git/config"

  base_repo m14-empty
  rune "XDG_STATE_HOME=$PROT" HOME= XDG_CONFIG_HOME= GIT_CONFIG_GLOBAL= GIT_CONFIG_SYSTEM= -- take --cwd "$R" --task-md task/t.md
  rc_is "HOME/XDG とも空: take" 0
  STATE_DIR="$(sed -n 's/^STATE_DIR=//p' "$CASE_OUT")"; MAN="$(sed -n 's/^MANIFEST_SHA256=//p' "$CASE_OUT")"; SNAP="$(sed -n 's/^SNAPSHOT_SHA256=//p' "$CASE_OUT")"
  ARGS=(--cwd "$R" --state "$STATE_DIR" --manifest-sha256 "$MAN" --snapshot-sha256 "$SNAP")
  rune "XDG_STATE_HOME=$PROT" HOME= XDG_CONFIG_HOME= GIT_CONFIG_GLOBAL= GIT_CONFIG_SYSTEM= -- config-check "${ARGS[@]}"
  rc_is "HOME/XDG とも空: 同一環境" 0
  rune_unset_home_xdg "XDG_STATE_HOME=$PROT" GIT_CONFIG_GLOBAL= GIT_CONFIG_SYSTEM= -- config-check "${ARGS[@]}"
  rc_is "HOME/XDG 空から未設定: 拒否" 33
  run cleanup --state "$STATE_DIR"

  base_repo m14-home
  rune "XDG_STATE_HOME=$PROT" "HOME=$h" XDG_CONFIG_HOME= GIT_CONFIG_GLOBAL= GIT_CONFIG_SYSTEM= -- take --cwd "$R" --task-md task/t.md
  rc_is "HOME の fallback: take" 0
  STATE_DIR="$(sed -n 's/^STATE_DIR=//p' "$CASE_OUT")"; MAN="$(sed -n 's/^MANIFEST_SHA256=//p' "$CASE_OUT")"; SNAP="$(sed -n 's/^SNAPSHOT_SHA256=//p' "$CASE_OUT")"
  ARGS=(--cwd "$R" --state "$STATE_DIR" --manifest-sha256 "$MAN" --snapshot-sha256 "$SNAP")
  rune "XDG_STATE_HOME=$PROT" "HOME=$h" XDG_CONFIG_HOME= GIT_CONFIG_GLOBAL= GIT_CONFIG_SYSTEM= -- config-check "${ARGS[@]}"
  rc_is "HOME の fallback: 同一環境" 0
  run cleanup --state "$STATE_DIR"

  base_repo m14-xdg
  rune "XDG_STATE_HOME=$PROT" HOME= "XDG_CONFIG_HOME=$x" GIT_CONFIG_GLOBAL= GIT_CONFIG_SYSTEM= -- take --cwd "$R" --task-md task/t.md
  rc_is "XDG の fallback: take" 0
  STATE_DIR="$(sed -n 's/^STATE_DIR=//p' "$CASE_OUT")"; MAN="$(sed -n 's/^MANIFEST_SHA256=//p' "$CASE_OUT")"; SNAP="$(sed -n 's/^SNAPSHOT_SHA256=//p' "$CASE_OUT")"
  ARGS=(--cwd "$R" --state "$STATE_DIR" --manifest-sha256 "$MAN" --snapshot-sha256 "$SNAP")
  rune "XDG_STATE_HOME=$PROT" HOME= "XDG_CONFIG_HOME=$x" GIT_CONFIG_GLOBAL= GIT_CONFIG_SYSTEM= -- config-check "${ARGS[@]}"
  rc_is "XDG の fallback: 同一環境" 0
  run cleanup --state "$STATE_DIR"
}
case_M15() { # 非成立 include の有限な循環は収集でき、実効化される循環は Git が止める
  CID=M15; TAG=""
  base_repo m15-inactive-cycle
  mkdir "$R/settings"
  printf '[include]\n path = ../settings/b.inc\n' >"$R/settings/a.inc"
  printf '[include]\n path = ../settings/../settings/a.inc\n' >"$R/settings/b.inc"
  GIT "$R" config includeIf.onbranch:never.path ../settings/a.inc
  take "$R" task/t.md
  rc_is "非成立 include の有限 cycle: take" 0
  run config-check --cwd "$R" --state "$STATE_DIR" --manifest-sha256 "$MAN" --snapshot-sha256 "$SNAP"
  rc_is "非成立 include の有限 cycle: config-check" 0
  run cleanup --state "$STATE_DIR"
}
case_M16() { # config.worktree も root として Git 前に照合する
  CID=M16; TAG=""
  base_repo m16-worktree
  printf '[demo]\n value = before\n' >"$R/.git/config.worktree"
  take "$R" task/t.md
  rc_is "config.worktree root: take" 0
  printf '[demo]\n value = changed\n' >"$R/.git/config.worktree"
  : >"$GITLOG"
  runp "$STUBS/gitlog" config-check --cwd "$R" --state "$STATE_DIR" --manifest-sha256 "$MAN" --snapshot-sha256 "$SNAP"
  rc_is "config.worktree root の変更: config-check は33" 33
  out_line "config.worktree root の変更: Git未起動" 'GIT_SKIPPED=yes'
  ckeq "config.worktree root の変更: Git 0 回" "$(gitlog_n)" 0
}
case_M17() { # parser と実効 origin の出力は書込み中に 200 MiB を超えない
  CID=M17; TAG=""
  base_repo m17-parser
  runp "$STUBS/gitlarge-parser" take --cwd "$R" --task-md task/t.md
  rc_is "parser 出力 200 MiB 超: take は内部停止" 20
  err_has "parser 出力 200 MiB 超: 値を診断へ出さない" '設定の出典を安全に収集・保存できない'

  base_repo m17-effective
  runp "$STUBS/gitlarge-effective" take --cwd "$R" --task-md task/t.md
  rc_is "effective origin 出力 200 MiB 超: take は内部停止" 20
  err_has "effective origin 出力 200 MiB 超: 値を診断へ出さない" '設定の出典を安全に収集・保存できない'
}
case_M18() { # dangling symlink の解決先で親だけ通常 directory 化しても、末端欠落は維持できる
  CID=M18; TAG=""
  base_repo m18-dangling-parent
  mkdir "$R/settings"
  ln -s "$R/target-parent/sub/config" "$R/settings/alias.inc"
  GIT "$R" config --add include.path ../settings/alias.inc
  take "$R" task/t.md
  rc_is "dangling include: take" 0
  mkdir -p "$R/target-parent/sub"
  run config-check --cwd "$R" --state "$STATE_DIR" --manifest-sha256 "$MAN" --snapshot-sha256 "$SNAP"
  rc_is "dangling の通常親新設・末端欠落: config-check は成功" 0
  run cleanup --state "$STATE_DIR"
}
case_M19() { # 非成立 include の symlink 経由の有限 cycle は同じ解決文脈で打ち切る
  CID=M19; TAG=""
  base_repo m19-inactive-symlink-cycle
  mkdir "$R/settings"
  printf '[include]\n path = again/a.inc\n' >"$R/settings/a.inc"
  ln -s . "$R/settings/again"
  GIT "$R" config includeIf.onbranch:never.path ../settings/a.inc
  take "$R" task/t.md
  rc_is "非成立 symlink cycle: take" 0
  run cleanup --state "$STATE_DIR"

  # 通常の自己参照も Git が読まない非成立条件なら同じく正常に収集できる。
  rm "$R/settings/again"
  printf '[include]\n path = a.inc\n' >"$R/settings/a.inc"
  take "$R" task/t.md
  rc_is "非成立の通常自己参照: take" 0
  run cleanup --state "$STATE_DIR"
}
case_M20() { # 相対 XDG_CONFIG_HOME は cwd と toplevel の両文脈で候補化する
  CID=M20; TAG=""
  base_repo m20-relative-xdg
  mkdir -p "$WORK/relative-xdg/git"
  printf '[demo]\n value = xdg-relative\n' >"$WORK/relative-xdg/git/config"
  # このスイートの cwd は $WORK。GIT_CONFIG_GLOBAL を未設定にして Git 自身と同じ XDG root を読む。
  RC=0
  guard env -u GIT_CONFIG_GLOBAL "XDG_STATE_HOME=$PROT" "HOME=$WORK/home-m20" XDG_CONFIG_HOME=relative-xdg GIT_CONFIG_SYSTEM=/dev/null bash "$TARGET" take --cwd "$R" --task-md task/t.md </dev/null >"$CASE_OUT" 2>"$CASE_ERR" || RC=$?
  mark_timeout
  show take
  rc_is "相対 XDG_CONFIG_HOME: take" 0
  STATE_DIR="$(sed -n 's/^STATE_DIR=//p' "$CASE_OUT")"; MAN="$(sed -n 's/^MANIFEST_SHA256=//p' "$CASE_OUT")"; SNAP="$(sed -n 's/^SNAPSHOT_SHA256=//p' "$CASE_OUT")"
  RC=0
  guard env -u GIT_CONFIG_GLOBAL "XDG_STATE_HOME=$PROT" "HOME=$WORK/home-m20" XDG_CONFIG_HOME=relative-xdg GIT_CONFIG_SYSTEM=/dev/null bash "$TARGET" config-check --cwd "$R" --state "$STATE_DIR" --manifest-sha256 "$MAN" --snapshot-sha256 "$SNAP" </dev/null >"$CASE_OUT" 2>"$CASE_ERR" || RC=$?
  mark_timeout
  show config-check
  rc_is "相対 XDG_CONFIG_HOME: config-check" 0
  run cleanup --state "$STATE_DIR"
}

case_M21() { # .git が開始時から directory symlink の通常構成も許し、差替えは Git 前に拒否する
  CID=M21; TAG=""
  base_repo m21-admin-link
  mv "$R/.git" "$R/admin-real"
  ln -s admin-real "$R/.git"
  take "$R" task/t.md
  rc_is ".git directory symlink: take 正常" 0
  : >"$GITLOG"; : >"$TRACE"
  runp "$STUBS/gitlog" config-check "${ARGS[@]}"
  rc_is ".git directory symlink: config-check 正常" 0
  out_line ".git directory symlink: config-check CONFIG=same" 'CONFIG=same'
  out_line ".git directory symlink: config-check GIT_SKIPPED=no" 'GIT_SKIPPED=no'
  ckeq ".git directory symlink: config-check stderr 空" "$(wc -c <"$CASE_ERR")" 0
  ckne ".git directory symlink: config-check の 隔離 Git を使用" "$(gitlog_n)" 0
  : >"$GITLOG"; : >"$TRACE"
  runp "$STUBS/gitlog" compare "${ARGS[@]}" --run-rc 0
  rc_is ".git directory symlink: compare 正常" 0
  out_line ".git directory symlink: compare RESULT=normal" 'RESULT=normal'
  ckeq ".git directory symlink: compare stderr 空" "$(wc -c <"$CASE_ERR")" 0
  # 同じ内容の別 directory でも入口 link の字面/identityが変われば本文/Git前に止まる。
  cp -a "$R/admin-real" "$R/admin-other"
  rm "$R/.git"; ln -s admin-other "$R/.git"
  origin_rejected ".git directory symlink 差替え"
  run cleanup --state "$STATE_DIR"
}
case_M22() { # 同じ実体でも alias 親が異なれば、論理候補は両方を解析する
  CID=M22; TAG=""
  local order
  for order in alias-first actual-first; do
    base_repo "m22-$order"
    mkdir -p "$R/config/actual" "$R/config/alias"
    printf '[includeIf "onbranch:never"]\n path = next.inc\n' >"$R/config/actual/entry.inc"
    printf '[core]\n editor = true\n' >"$R/config/alias/next.inc"
    printf '[core]\n editor = true\n' >"$R/config/actual/next.inc"
    ln -s "$R/config/actual/entry.inc" "$R/config/alias/entry.inc"
    printf '[includeIf "onbranch:later"]\n path = %s\n' "$R/config/actual/entry.inc" >"$R/config/stage.inc"
    case "$order" in
      alias-first)
        printf '[includeIf "onbranch:never"]\n path = %s\n[include]\n path = %s\n' "$R/config/alias/entry.inc" "$R/config/stage.inc" >>"$R/.git/config" ;;
      actual-first)
        printf '[include]\n path = %s\n[includeIf "onbranch:never"]\n path = %s\n' "$R/config/stage.inc" "$R/config/alias/entry.inc" >>"$R/.git/config" ;;
    esac
    take "$R" task/t.md
    rc_is "絶対 symlink alias ($order): take" 0
    run config-check "${ARGS[@]}"
    rc_is "絶対 symlink alias ($order): config-check 正常" 0
    out_line "絶対 symlink alias ($order): CONFIG=same" 'CONFIG=same'
    out_line "絶対 symlink alias ($order): GIT_SKIPPED=no" 'GIT_SKIPPED=no'
    ckeq "絶対 symlink alias ($order): config-check stderr 空" "$(wc -c <"$CASE_ERR")" 0
    printf '[core]\n editor = false\n' >"$R/config/actual/next.inc"
    origin_rejected "絶対 symlink alias ($order) の実体親の相対 include"
    run cleanup --state "$STATE_DIR"
  done
}
case_M23() { # 全文を読むたびに上限を数え、同 inode の別候補でも迂回できない
  CID=M23; TAG=""
  local bytes=$((12 * 1024 * 1024)) oversized=$((17 * 1024 * 1024)) i unsafe rc=0
  base_repo m23-normal
  mkdir "$R/settings"
  { printf '#'; head -c "$((bytes - 2))" /dev/zero | tr '\000' '#'; printf '\n'; } >"$R/settings/entry.inc"
  GIT "$R" config includeIf.onbranch:never.path ../settings/entry.inc
  take "$R" task/t.md
  rc_is "設定本文予算: 12 MiB の通常候補は take" 0
  run config-check --cwd "$R" --state "$STATE_DIR" --manifest-sha256 "$MAN" --snapshot-sha256 "$SNAP"
  rc_is "設定本文予算: 12 MiB の通常候補は config-check" 0
  { printf '#'; head -c "$((oversized - 2))" /dev/zero | tr '\000' '#'; printf '\n'; } >"$R/settings/entry.inc"
  : >"$GITLOG"; : >"$HASHLOG"
  runp "$STUBS/hashlog:$STUBS/gitlog" config-check --cwd "$R" --state "$STATE_DIR" --manifest-sha256 "$MAN" --snapshot-sha256 "$SNAP"
  rc_is "設定本文予算: 17 MiB 候補の config-check は33" 33
  ckeq "設定本文予算: 17 MiB 候補の config-check は Git 0 回" "$(gitlog_n)" 0
  ckeq "設定本文予算: 17 MiB 候補の config-check は本文 hash 0 回" "$(hashlog_size_n "$oversized")" 0
  : >"$GITLOG"; : >"$HASHLOG"
  runp "$STUBS/hashlog:$STUBS/gitlog" compare --cwd "$R" --state "$STATE_DIR" --manifest-sha256 "$MAN" --snapshot-sha256 "$SNAP" --run-rc 0
  rc_is "設定本文予算: 17 MiB 候補の compare は33" 33
  ckeq "設定本文予算: 17 MiB 候補の compare は Git 0 回" "$(gitlog_n)" 0
  ckeq "設定本文予算: 17 MiB 候補の compare は本文 hash 0 回" "$(hashlog_size_n "$oversized")" 0
  run cleanup --state "$STATE_DIR"

  base_repo m23-hardlinks
  mkdir "$R/settings"
  printf 'settings/\n' >"$R/.gitignore"
  GIT "$R" add .gitignore
  GIT "$R" commit -qm 'ignore large config fixtures'
  { printf '#'; head -c "$((bytes - 2))" /dev/zero | tr '\000' '#'; printf '\n'; } >"$R/settings/entry0.inc"
  for ((i=1; i<20; i++)); do ln "$R/settings/entry0.inc" "$R/settings/entry$i.inc"; done
  for ((i=0; i<20; i++)); do GIT "$R" config --add includeIf.onbranch:never.path "../settings/entry$i.inc"; done
  take "$R" task/t.md
  rc_is "設定本文予算: 同 inode 20 候補は内部停止" 20
  err_has "設定本文予算: 値を診断へ出さない" '設定の出典を安全に収集・保存できない'

  # 累積上限を外した旧版だけで作れる state を使い、compare/config-check 自身も 20 候補を
  # 読む前に止めることを確認する。このスイートが変異 p を対象に動くと、ここで現行 TARGET
  # も上限なしになるため、33 を返せず変異が検出される。
  unsafe="$WORK/m23-no-budget.sh"
  cp -- "$SCRIPT_DIR/diff-snapshot.sh" "$WORK/diff-snapshot.sh"
  sed '/# MUT:p$/d' "$TARGET" >"$unsafe"
  bash -n "$unsafe" || { ng "設定本文予算: 比較側 fixture の構文"; return; }
  RC=0
  guard_t "$T_SLOW" bash "$unsafe" take --cwd "$R" --task-md task/t.md </dev/null >"$CASE_OUT" 2>"$CASE_ERR" || RC=$?
  mark_timeout; show "旧版 fixture take"
  rc_is "設定本文予算: 上限なし版だけが20候補の state を作れる" 0
  STATE_DIR="$(sed -n 's/^STATE_DIR=//p' "$CASE_OUT")"; MAN="$(sed -n 's/^MANIFEST_SHA256=//p' "$CASE_OUT")"; SNAP="$(sed -n 's/^SNAPSHOT_SHA256=//p' "$CASE_OUT")"
  : >"$GITLOG"
  runp "$STUBS/gitlog" config-check --cwd "$R" --state "$STATE_DIR" --manifest-sha256 "$MAN" --snapshot-sha256 "$SNAP"
  rc_is "設定本文予算: 累積超過 state の config-check は33" 33
  ckeq "設定本文予算: 累積超過 state の config-check は Git 0 回" "$(gitlog_n)" 0
  : >"$GITLOG"
  runp "$STUBS/gitlog" compare --cwd "$R" --state "$STATE_DIR" --manifest-sha256 "$MAN" --snapshot-sha256 "$SNAP" --run-rc 0
  rc_is "設定本文予算: 累積超過 state の compare は33" 33
  ckeq "設定本文予算: 累積超過 state の compare は Git 0 回" "$(gitlog_n)" 0
  run cleanup --state "$STATE_DIR"
}

case_M24() { # 実効Gitの内部include再読取と、その後の複数Git呼出も同じ予算に含める
  CID=M24; TAG=""
  local bytes=$((12 * 1024 * 1024)) i unsafe
  base_repo m24-active
  mkdir "$R/settings"
  printf 'settings/\n' >"$R/.gitignore"
  GIT "$R" add .gitignore
  GIT "$R" commit -qm 'ignore large config fixture'
  { printf '#'; head -c "$((bytes - 2))" /dev/zero | tr '\000' '#'; printf '\n'; } >"$R/settings/entry.inc"
  for ((i=0; i<18; i++)); do GIT "$R" config --add include.path ../settings/entry.inc; done
  : >"$GITLOG"
  runp "$STUBS/gitlog" take --cwd "$R" --task-md task/t.md
  rc_is "実効設定予算: 同じ12 MiBを18回includeすると停止" 20
  ckf "実効設定予算: 216 MiBを読む実効一覧Gitは起動しない" inf "$GITLOG" '--show-origin --name-only --includes --list'
  err_has "実効設定予算: 設定値を診断へ出さない" '設定の出典を安全に収集・保存できない'
  ckf "実効設定予算: 実行条件の NOTE を出さない" inf "$CASE_ERR" 'NOTE: 選べる実行条件'

  GIT "$R" config --unset-all include.path
  GIT "$R" config include.path ../settings/entry.inc
  run take --cwd "$R" --task-md task/t.md
  rc_is "実効設定予算: 1 includeでも全Git読取の累積超過を止める" 20

  # Git予約だけを外した対照からstateを作る。比較側は一度だけ予算を初期化し、
  # Git無しの照合・隔離parser・実Gitの予定読取を同じ累積値へ足さなければならない。
  unsafe="$WORK/m24-no-git-budget.sh"
  cp -- "$SCRIPT_DIR/diff-snapshot.sh" "$WORK/diff-snapshot.sh"
  sed '/# MUT:r$/d' "$TARGET" >"$unsafe"
  RC=0
  guard_t "$T_SLOW" bash "$unsafe" take --cwd "$R" --task-md task/t.md </dev/null >"$CASE_OUT" 2>"$CASE_ERR" || RC=$?
  mark_timeout; show "Git予約なしfixture take"
  rc_is "実効設定予算: Git予約なし版は対照stateを作れる" 0
  STATE_DIR="$(sed -n 's/^STATE_DIR=//p' "$CASE_OUT")"; MAN="$(sed -n 's/^MANIFEST_SHA256=//p' "$CASE_OUT")"; SNAP="$(sed -n 's/^SNAPSHOT_SHA256=//p' "$CASE_OUT")"
  : >"$GITLOG"
  runp "$STUBS/gitlog" compare --cwd "$R" --state "$STATE_DIR" --manifest-sha256 "$MAN" --snapshot-sha256 "$SNAP" --run-rc 0
  rc_is "実効設定予算: compareでも全Git予定読取の超過を止める" 33
  out_line "実効設定予算: compareはretake-failed" 'REASON=retake-failed'
  ckf "実効設定予算: compareは実repoのindex列挙より前に止まる" inf "$GITLOG" 'ls-files -s -z'
  run cleanup --state "$STATE_DIR"

  # 条件が不成立の大きな候補は保護するが、実Gitの予定読取には加えない。
  GIT "$R" config --unset-all include.path
  GIT "$R" config includeIf.onbranch:never.path ../settings/entry.inc
  take "$R" task/t.md
  rc_is "実効設定予算: 非成立12 MiBのtakeは通常成功" 0
  run compare "${ARGS[@]}" --run-rc 0
  rc_is "実効設定予算: 非成立12 MiBのcompareも通常成功" 0
  run cleanup --state "$STATE_DIR"

  GIT "$R" config --unset-all includeIf.onbranch:never.path
  GIT "$R" symbolic-ref refs/heads/alias refs/heads/main
  GIT "$R" symbolic-ref HEAD refs/heads/alias
  GIT "$R" config includeIf.onbranch:alias.path ../settings/entry.inc
  take "$R" task/t.md
  rc_is "実効設定予算: HEADの先の最終symbolic-refで不成立を判定する" 0
  run compare "${ARGS[@]}" --run-rc 0
  rc_is "実効設定予算: 最終symbolic-refのcompareも通常成功" 0
  run cleanup --state "$STATE_DIR"

  GIT "$R" config --unset-all includeIf.onbranch:alias.path
  GIT "$R" config 'includeIf.hasconfig:remote.*.url:never.path' ../settings/entry.inc
  run take --cwd "$R" --task-md task/t.md
  rc_is "実効設定予算: falseのhasconfigもGit内部のURL収集読取に数える" 20

  GIT "$R" config --unset-all 'includeIf.hasconfig:remote.*.url:never.path'
  ln -s entry.inc "$R/settings/alias.inc"
  GIT "$R" config include.path ../settings/alias.inc
  run take --cwd "$R" --task-md task/t.md
  rc_is "実効設定予算: 末端symlinkもtarget本文の12 MiBで数える" 20
}

case_M25() { # literal /dev/null は旧Gitでもsystem設定の実選択取得を必要としない
  CID=M25; TAG=""
  local flag index_before system_env=()
  for flag in unset 0 false; do
    base_repo "m25-$flag"
    index_before="$(sha_of "$R/.git/index")"
    if [ "$flag" = unset ]; then system_env=(-u GIT_CONFIG_NOSYSTEM)
    else system_env=("GIT_CONFIG_NOSYSTEM=$flag"); fi
    : >"$GITLOG"
    rune "${system_env[@]}" "PATH=$STUBS/gitlog:$PATH" GIT_CONFIG_SYSTEM=/dev/null -- take --cwd "$R" --task-md task/t.md
    rc_is "SYSTEM=/dev/null NOSYSTEM=$flag: take" 0
    ckf "SYSTEM=/dev/null NOSYSTEM=$flag: system実選択取得なし" inf "$GITLOG" 'var GIT_CONFIG_SYSTEM'
    STATE_DIR="$(sed -n 's/^STATE_DIR=//p' "$CASE_OUT")"; MAN="$(sed -n 's/^MANIFEST_SHA256=//p' "$CASE_OUT")"; SNAP="$(sed -n 's/^SNAPSHOT_SHA256=//p' "$CASE_OUT")"
    ARGS=(--cwd "$R" --state "${STATE_DIR:-$PROT/dev-workflow/guard-none}" --manifest-sha256 "${MAN:-0}" --snapshot-sha256 "${SNAP:-0}")
    : >"$GITLOG"
    rune "${system_env[@]}" "PATH=$STUBS/gitlog:$PATH" GIT_CONFIG_SYSTEM=/dev/null -- config-check "${ARGS[@]}"
    rc_is "SYSTEM=/dev/null NOSYSTEM=$flag: config-check" 0
    ckne "SYSTEM=/dev/null NOSYSTEM=$flag: config-checkは隔離 Git を使用" "$(gitlog_n)" 0
    rune "${system_env[@]}" "PATH=$STUBS/gitlog:$PATH" GIT_CONFIG_SYSTEM=/dev/null -- compare "${ARGS[@]}" --run-rc 0
    rc_is "SYSTEM=/dev/null NOSYSTEM=$flag: compare" 0
    out_line "SYSTEM=/dev/null NOSYSTEM=$flag: normal" 'RESULT=normal'
    ckeq "SYSTEM=/dev/null NOSYSTEM=$flag: index不変" "$(sha_of "$R/.git/index")" "$index_before"
    run cleanup --state "$STATE_DIR"
  done
}

# ════════════════════════ M26・M27 Apple Git の追加の system 設定と、未知の読み込み先の診断 ════════════════════════
# Apple Git は system 設定が有効なとき、<導入先>/share/git-core/gitconfig を /etc/gitconfig より先に読む。
# 本体はこれを保持候補に入れる(Git version が Apple Git の形のときだけ)。
# 模擬(M26 の前半)は Apple Git でない環境用。実機の分岐(M26 の後半)は Apple Git の Mac 用。
# Linux の本物の git は <導入先>/share/git-core/gitconfig を読まないので、模擬で確かめるのは
# 「候補に入ること」と「変化を検出すること」まで。実際に読むことは実機の分岐で確かめる。
M26_TAKE_ENV=()   # take に渡す環境(NOSYSTEM の指定は含めない)
M26_CHK_ENV=()    # config-check・compare に渡す環境(同上。Git の呼び出しを数えるラッパを先頭に置く)
m26_state() { # take の結果から STATE_DIR と ARGS を整える
  STATE_DIR="$(sed -n 's/^STATE_DIR=//p' "$CASE_OUT")"; MAN="$(sed -n 's/^MANIFEST_SHA256=//p' "$CASE_OUT")"; SNAP="$(sed -n 's/^SNAPSHOT_SHA256=//p' "$CASE_OUT")"
  ARGS=(--cwd "$R" --state "${STATE_DIR:-$PROT/dev-workflow/guard-none}" --manifest-sha256 "${MAN:-0}" --snapshot-sha256 "${SNAP:-0}")
}
err_line() { if inx "$CASE_ERR" "$2"; then ok "$1"; else ng "$1(stderr に行が無い: $(flat "$2"))"; fi; }
m26_secret_absent() { # $1=説明 $2=秘密の印
  ckf "$1: 秘密の印が stdout に出ない" inf "$CASE_OUT" "$2"
  ckf "$1: 秘密の印が stderr に出ない" inf "$CASE_ERR" "$2"
}
m26_suite() { # $1=ラベル $2=追加の設定のパス(M26_TAKE_ENV・M26_CHK_ENV を使う)
  local lb="$1" cfg="$2" dir secret=M26_SECRET_241 before after
  local ns=(-u GIT_CONFIG_NOSYSTEM) v
  dir="${cfg%/*}"
  rm -f -- "$cfg" "$dir/target.conf" 2>/dev/null || true

  # 1 追加の設定が無いまま
  base_repo "m26-$lb-1"
  rune "${ns[@]}" ${M26_TAKE_ENV[@]+"${M26_TAKE_ENV[@]}"} -- take --cwd "$R" --task-md task/t.md
  rc_is "$lb 1 追加の設定なし: take" 0
  m26_state
  ckt "$lb 1: plan-root に追加の設定の行がある" inx "$STATE_DIR/snapshot/config-origins.txt" "plan-root${TAB}$cfg"
  : >"$GITLOG"
  rune "${ns[@]}" ${M26_CHK_ENV[@]+"${M26_CHK_ENV[@]}"} -- config-check "${ARGS[@]}"
  rc_is "$lb 1: config-check" 0
  rune "${ns[@]}" ${M26_CHK_ENV[@]+"${M26_CHK_ENV[@]}"} -- compare "${ARGS[@]}" --run-rc 0
  rc_is "$lb 1: compare" 0
  ckne "$lb 1: compare は Git を使った(対照)" "$(gitlog_n)" 0
  ckf "$lb 1: config-check・compare は version と --man-path を呼ばない" grep -qE '(^| )(version|--man-path)( |$)' "$GITLOG"

  # 2 追加の設定の新設(Git を呼ぶ前に拒否)
  mkdir -p -- "$dir"
  printf '[private]\n token = %s\n' "$secret" >"$cfg"
  : >"$GITLOG"
  rune "${ns[@]}" ${M26_CHK_ENV[@]+"${M26_CHK_ENV[@]}"} -- config-check "${ARGS[@]}"
  rc_is "$lb 2 新設: config-check → 33" 33
  out_line "$lb 2 新設: config-check の Git 未起動" 'GIT_SKIPPED=yes'
  ckeq "$lb 2 新設: config-check の Git 0 回" "$(gitlog_n)" 0
  m26_secret_absent "$lb 2 config-check" "$secret"
  : >"$GITLOG"
  rune "${ns[@]}" ${M26_CHK_ENV[@]+"${M26_CHK_ENV[@]}"} -- compare "${ARGS[@]}" --run-rc 0
  rc_is "$lb 2 新設: compare → 33" 33
  out_line "$lb 2 新設: REASON=config-changed" 'REASON=config-changed'
  ckeq "$lb 2 新設: compare の Git 0 回" "$(gitlog_n)" 0
  m26_secret_absent "$lb 2 compare" "$secret"
  run cleanup --state "$STATE_DIR"
  rc_is "$lb 2: cleanup" 0

  # 3 追加の設定がある状態で take。同じ内容の作り直しは通り、内容の変更は止まる
  base_repo "m26-$lb-3"
  rune "${ns[@]}" ${M26_TAKE_ENV[@]+"${M26_TAKE_ENV[@]}"} -- take --cwd "$R" --task-md task/t.md
  rc_is "$lb 3 追加の設定あり: take" 0
  m26_state
  m26_secret_absent "$lb 3 take" "$secret"
  ckt "$lb 3: plan-root に追加の設定の行がある" inx "$STATE_DIR/snapshot/config-origins.txt" "plan-root${TAB}$cfg"
  rune "${ns[@]}" ${M26_CHK_ENV[@]+"${M26_CHK_ENV[@]}"} -- config-check "${ARGS[@]}"
  rc_is "$lb 3: config-check" 0
  m26_secret_absent "$lb 3 config-check" "$secret"
  before="$(ls -id "$cfg" | cut -d' ' -f1)"
  cp -- "$cfg" "$cfg.new" && mv -f -- "$cfg.new" "$cfg"
  after="$(ls -id "$cfg" | cut -d' ' -f1)"
  ckne "$lb 3: 別 inode への置換を実施" "$before" "$after"
  rune "${ns[@]}" ${M26_CHK_ENV[@]+"${M26_CHK_ENV[@]}"} -- compare "${ARGS[@]}" --run-rc 0
  rc_is "$lb 3: 同内容の別 inode は compare → 0" 0
  m26_secret_absent "$lb 3 compare" "$secret"
  printf '[private]\n token = %s\n[other]\n changed = 1\n' "$secret" >"$cfg"
  : >"$GITLOG"
  rune "${ns[@]}" ${M26_CHK_ENV[@]+"${M26_CHK_ENV[@]}"} -- config-check "${ARGS[@]}"
  rc_is "$lb 3: 内容変更は config-check → 33" 33
  out_line "$lb 3 内容変更: config-check の Git 未起動" 'GIT_SKIPPED=yes'
  ckeq "$lb 3 内容変更: config-check の Git 0 回" "$(gitlog_n)" 0
  : >"$GITLOG"
  rune "${ns[@]}" ${M26_CHK_ENV[@]+"${M26_CHK_ENV[@]}"} -- compare "${ARGS[@]}" --run-rc 0
  rc_is "$lb 3: 内容変更は compare → 33" 33
  out_line "$lb 3 内容変更: REASON=config-changed" 'REASON=config-changed'
  ckeq "$lb 3 内容変更: Git 0 回" "$(gitlog_n)" 0
  run cleanup --state "$STATE_DIR"
  rc_is "$lb 3: cleanup" 0

  # 4 リンクへの差し替え
  base_repo "m26-$lb-4"
  printf '[private]\n token = %s\n' "$secret" >"$cfg"
  rune "${ns[@]}" ${M26_TAKE_ENV[@]+"${M26_TAKE_ENV[@]}"} -- take --cwd "$R" --task-md task/t.md
  rc_is "$lb 4 リンク差替え: take" 0
  m26_state
  cp -- "$cfg" "$dir/target.conf"
  rm -f -- "$cfg"
  ln -s target.conf "$cfg"
  : >"$GITLOG"
  rune "${ns[@]}" ${M26_CHK_ENV[@]+"${M26_CHK_ENV[@]}"} -- config-check "${ARGS[@]}"
  rc_is "$lb 4: リンクへの差し替えは config-check → 33" 33
  out_line "$lb 4 リンク差替え: config-check の Git 未起動" 'GIT_SKIPPED=yes'
  ckeq "$lb 4 リンク差替え: config-check の Git 0 回" "$(gitlog_n)" 0
  : >"$GITLOG"
  rune "${ns[@]}" ${M26_CHK_ENV[@]+"${M26_CHK_ENV[@]}"} -- compare "${ARGS[@]}" --run-rc 0
  rc_is "$lb 4: リンクへの差し替えは compare → 33" 33
  out_line "$lb 4 リンク差替え: REASON=config-changed" 'REASON=config-changed'
  ckeq "$lb 4 リンク差替え: Git 0 回" "$(gitlog_n)" 0
  run cleanup --state "$STATE_DIR"
  rc_is "$lb 4: cleanup" 0
  rm -f -- "$cfg" "$dir/target.conf"

  # 6 GIT_CONFIG_NOSYSTEM が真なら候補に入れない
  for v in 1 true; do
    base_repo "m26-$lb-6-$v"
    rune "GIT_CONFIG_NOSYSTEM=$v" ${M26_TAKE_ENV[@]+"${M26_TAKE_ENV[@]}"} -- take --cwd "$R" --task-md task/t.md
    rc_is "$lb 6 NOSYSTEM=$v: take" 0
    m26_state
    ckf "$lb 6 NOSYSTEM=$v: 追加の設定の行が無い" inf "$STATE_DIR/snapshot/config-origins.txt" "$cfg"
    run cleanup --state "$STATE_DIR"
  done

  # 9 下のリポジトリの文脈にも入る
  base_repo "m26-$lb-9"
  subrepo_fixture "$R" child
  GIT "$R" commit -qm child
  rune "${ns[@]}" ${M26_TAKE_ENV[@]+"${M26_TAKE_ENV[@]}"} -- take --cwd "$R" --task-md task/t.md
  rc_is "$lb 9 下のリポジトリ付き: take" 0
  m26_state
  ckt "$lb 9: 下のリポジトリの文脈 1:1 の root 行に追加の設定がある" inx "$STATE_DIR/snapshot/config-contexts.txt" "root${TAB}1:1${TAB}$cfg"
  ckt "$lb 9: 下のリポジトリの文脈 1:0 の root 行に追加の設定がある" inx "$STATE_DIR/snapshot/config-contexts.txt" "root${TAB}1:0${TAB}$cfg"
  run cleanup --state "$STATE_DIR"
}
m26_gate() { # 版の表示が Apple Git の形でなければ --man-path を呼ばず、候補に入れない(どの環境でも動く)
  local gp="$WORK/m26-gate" lb raw have i=0 mp real_cfg
  local labels=(a b c d e)
  local raws=(UNSET 'git version 2.54.0 (Apple Git-157) extra' $'git version 2.54.0 (Apple Git-157)\nextra' 'git version 2.54.0 (Apple Git-)' $'git version 2.54.0\nx (Apple Git-157)')
  for lb in "${labels[@]}"; do
    raw="${raws[$i]}"; i=$((i + 1))
    if [ "$lb" = a ] && [ "$REAL_IS_APPLE" -eq 1 ]; then
      echo "NOTE: M26 版の判定 a: 本物の Git が Apple Git の形を返すため省略(b〜e で確かめる)"
      continue
    fi
    base_repo "m26-gate-$lb"
    : >"$GITLOG"
    if [ "$raw" = UNSET ]; then
      rune -u GIT_CONFIG_NOSYSTEM "PATH=$STUBS/applegit:$PATH" "APPLE_PREFIX=$gp" -- take --cwd "$R" --task-md task/t.md
    else
      rune -u GIT_CONFIG_NOSYSTEM "PATH=$STUBS/applegit:$PATH" "APPLE_PREFIX=$gp" "APPLE_VERSION_RAW=$raw" -- take --cwd "$R" --task-md task/t.md
    fi
    ckf "版の判定 $lb: --man-path を呼ばない" grep -qE '(^| )--man-path( |$)' "$GITLOG"
    if [ "$REAL_IS_APPLE" -eq 0 ]; then
      rc_is "版の判定 $lb: take" 0
      m26_state
      ckf "版の判定 $lb: 追加の設定の行が無い" inf "$STATE_DIR/snapshot/config-origins.txt" "$gp/share/git-core/gitconfig"
      run cleanup --state "$STATE_DIR"
    else
      mp="$("$REAL_GIT" --man-path 2>/dev/null || true)"
      real_cfg="${mp%/share/man}/share/git-core/gitconfig"
      if [ -e "$real_cfg" ] || [ -L "$real_cfg" ]; then
        rc_is "版の判定 $lb: 本物の追加の設定は未知のため take → 20" 20
        err_line "版の判定 $lb: 本物の追加の設定のパスを未知として止める" "ERROR [internal] 設定の出典を安全に収集・保存できない: 保持候補に無い設定ファイルを Git が読む: $real_cfg"
      else
        rc_is "版の判定 $lb: 本物の追加の設定が無いので take → 0" 0
        m26_state
        ckf "版の判定 $lb: 追加の設定の行が無い" inf "$STATE_DIR/snapshot/config-origins.txt" "$gp/share/git-core/gitconfig"
        run cleanup --state "$STATE_DIR"
      fi
    fi
  done
}
case_M26() {
  CID=M26; TAG=""
  m26_gate
  local ap="$WORK/m26-apple" cfg ns=(-u GIT_CONFIG_NOSYSTEM) sysfile="$WORK/m26-sysfile.conf" system_supported=0
  local mp prefix src cl clcfg
  cfg="$ap/share/git-core/gitconfig"
  # ── 模擬(Apple Git でない環境)──
  if [ "$REAL_IS_APPLE" -eq 1 ]; then
    echo "NOTE: M26 模擬: 本物の Git が Apple Git のため省略(実機の分岐で確かめる)"
  else
    M26_TAKE_ENV=("PATH=$STUBS/applegit:$PATH" APPLE_FAKE_VERSION=999 "APPLE_PREFIX=$ap")
    M26_CHK_ENV=("${M26_TAKE_ENV[@]}")
    m26_suite sim "$cfg"
    # 5 GIT_CONFIG_SYSTEM の値に関係なく入る
    base_repo m26-sim-5a
    rune "${ns[@]}" "${M26_TAKE_ENV[@]}" GIT_CONFIG_SYSTEM= -- take --cwd "$R" --task-md task/t.md
    rc_is "sim 5 GIT_CONFIG_SYSTEM 空: take" 0
    m26_state
    ckt "sim 5 GIT_CONFIG_SYSTEM 空: 追加の設定の行がある" inx "$STATE_DIR/snapshot/config-origins.txt" "plan-root${TAB}$cfg"
    run cleanup --state "$STATE_DIR"
    printf '[core]\n quotePath = true\n' >"$sysfile"
    base_repo m26-sim-5b
    if GIT_CONFIG_NOSYSTEM=0 GIT_CONFIG_SYSTEM=/dev/null GIT "$R" var GIT_CONFIG_SYSTEM >/dev/null 2>&1; then system_supported=1; fi
    if [ "$system_supported" -eq 1 ]; then
      rune "${ns[@]}" "${M26_TAKE_ENV[@]}" "GIT_CONFIG_SYSTEM=$sysfile" -- take --cwd "$R" --task-md task/t.md
      rc_is "sim 5 GIT_CONFIG_SYSTEM=既存ファイル: take" 0
      m26_state
      ckt "sim 5 GIT_CONFIG_SYSTEM=既存ファイル: 追加の設定の行がある" inx "$STATE_DIR/snapshot/config-origins.txt" "plan-root${TAB}$cfg"
      ckt "sim 5 GIT_CONFIG_SYSTEM=既存ファイル: そのファイルの行もある" inx "$STATE_DIR/snapshot/config-origins.txt" "plan-root${TAB}$sysfile"
      run cleanup --state "$STATE_DIR"
    else
      echo "NOTE: M26 模擬 5: 本物の Git が git var GIT_CONFIG_SYSTEM に答えないため、GIT_CONFIG_SYSTEM=既存ファイルの確認を省略"
    fi
    # 7 小数点を含む版
    base_repo m26-sim-7
    rune "${ns[@]}" "${M26_TAKE_ENV[@]}" APPLE_FAKE_VERSION=137.1 -- take --cwd "$R" --task-md task/t.md
    rc_is "sim 7 版 137.1: take" 0
    m26_state
    ckt "sim 7 版 137.1: 追加の設定の行がある" inx "$STATE_DIR/snapshot/config-origins.txt" "plan-root${TAB}$cfg"
    run cleanup --state "$STATE_DIR"
    # 8 ラッパなし(本物の git)では入らない
    base_repo m26-sim-8
    rune "${ns[@]}" -- take --cwd "$R" --task-md task/t.md
    rc_is "sim 8 ラッパなし: take" 0
    m26_state
    ckf "sim 8 ラッパなし: 追加の設定の行が無い" inf "$STATE_DIR/snapshot/config-origins.txt" "$cfg"
    run cleanup --state "$STATE_DIR"
  fi

  # ── 実機の分岐(Apple Git の Mac)──
  if [ "$REAL_IS_APPLE" -ne 1 ]; then
    echo "NOTE: M26 実機: 本物の Git が Apple Git でないため省略"
    return 0
  fi
  mp="$("$REAL_GIT" --man-path 2>/dev/null || true)"
  if [[ ! $mp =~ ^/.+/share/man$ ]] || [[ $mp == *$'\n'* ]]; then ng "実機: git --man-path が /…/share/man の形"; return 0; fi
  ok "実機: git --man-path が /…/share/man の形"
  prefix="${mp%/share/man}"
  # 本物のまま(system 設定を外さない)
  base_repo m26-real
  rune "${ns[@]}" -- take --cwd "$R" --task-md task/t.md
  rc_is "実機: 本物の Apple Git で take" 0
  m26_state
  ckt "実機: plan-root に本物の追加の設定の行がある" inx "$STATE_DIR/snapshot/config-origins.txt" "plan-root${TAB}$prefix/share/git-core/gitconfig"
  rune "${ns[@]}" -- config-check "${ARGS[@]}"
  rc_is "実機: config-check" 0
  rune "${ns[@]}" -- compare "${ARGS[@]}" --run-rc 0
  rc_is "実機: compare" 0
  run cleanup --state "$STATE_DIR"
  rc_is "実機: cleanup" 0
  # 本体を複製して、導入先を $WORK の中へ移す(複製は libexec を持たず、内蔵のサブコマンドだけ使える)
  src="$prefix/bin/git"
  cl="$WORK/m26-clone"
  clcfg="$cl/share/git-core/gitconfig"
  mkdir -p "$cl/bin"
  if [ ! -f "$src" ] || [ -L "$src" ] || [ ! -x "$src" ]; then ng "実機: Git の本体($src)が実行できる通常ファイル"; return 0; fi
  if ! cp -- "$src" "$cl/bin/git"; then ng "実機: Git の本体を複製できる"; return 0; fi
  if ! "$cl/bin/git" version >/dev/null 2>&1; then ng "実機: 複製した Git が version を返す"; return 0; fi
  ok "実機: Git の本体を複製できる"
  mkdir -p "$cl/share/git-core"
  printf '[private]\n token = x\n' >"$clcfg"
  if env -u GIT_CONFIG_NOSYSTEM "$cl/bin/git" -C "$WORK" config --list --show-origin 2>/dev/null | grep -qF "file:$clcfg"; then ok "実機: 複製した Git が導入先の追加の設定を実際に読む"
  else ng "実機: 複製した Git が導入先の追加の設定を実際に読む"; fi
  rm -f -- "$clcfg"
  M26_TAKE_ENV=("PATH=$cl/bin:$PATH")
  M26_CHK_ENV=("PATH=$STUBS/applegit:$cl/bin:$PATH" "APPLE_REAL_GIT=$cl/bin/git")
  m26_suite real "$clcfg"
  M26_TAKE_ENV=(); M26_CHK_ENV=()
}
case_M27() { # 未知の読み込み先・Apple Git の導入先・system 設定の場所の問い合わせ失敗の診断(全環境)
  CID=M27; TAG=""
  local W=("PATH=$STUBS/applegit:$PATH") ns=(-u GIT_CONFIG_NOSYSTEM)
  local lab inj="$WORK/m27-inject.conf" sysf="$WORK/m27-system.conf" secret=M27_SECRET_241 before val i head
  local E1='ERROR [internal] 設定の出典を安全に収集・保存できない'
  local N1='NOTE: 選べる実行条件 1: その読み込み先が system 設定として読まれるなら、system 設定を外す影響を確かめたうえで、take から cleanup までを同じ GIT_CONFIG_NOSYSTEM=1 の環境で実行する'
  local N2='NOTE: 選べる実行条件 2: 設定の読み込み先をすべて保持候補にできる Git を PATH で選ぶ'
  local N3='NOTE: 選べる実行条件 3: /etc/gitconfig などの system 設定を読まなくてよいなら、take から cleanup までを同じ GIT_CONFIG_SYSTEM=/dev/null の環境で実行する'
  printf '[private]\n token = %s\n' "$secret" >"$inj"
  printf '[core]\n quotePath = true\n' >"$sysf"

  # 1 未知の file: の出典
  base_repo m27-1
  before="$(nstates)"
  rune "${ns[@]}" "${W[@]}" "APPLE_INJECT=$inj" -- take --cwd "$R" --task-md task/t.md
  rc_is "未知の file: の出典: take → 20" 20
  err_line "未知の file: の出典: 診断の行" "$E1: 保持候補に無い設定ファイルを Git が読む: $inj"
  err_line "未知の file: の出典: NOTE 1" "$N1"
  err_line "未知の file: の出典: NOTE 2" "$N2"
  ckf "未知の file: の出典: NOTE 3 は出ない" inf "$CASE_ERR" '選べる実行条件 3'
  m26_secret_absent "未知の file: の出典" "$secret"
  out_lacks "未知の file: の出典: STATE_DIR を出さない" 'STATE_DIR='
  ckeq "未知の file: の出典: 保護領域を残さない" "$(nstates)" "$before"

  # 2 種類の分からない出典
  base_repo m27-2
  before="$(nstates)"
  rune "${ns[@]}" "${W[@]}" APPLE_KIND_INJECT=1 -- take --cwd "$R" --task-md task/t.md
  rc_is "種類の分からない出典: take → 20" 20
  err_line "種類の分からない出典: 診断の行" "$E1: 保持候補に無い種類の出典を Git が使う: blob"
  err_line "種類の分からない出典: NOTE 1" "$N1"
  err_line "種類の分からない出典: NOTE 2" "$N2"
  ckf "種類の分からない出典: NOTE 3 は出ない" inf "$CASE_ERR" '選べる実行条件 3'
  out_lacks "種類の分からない出典: STATE_DIR を出さない" 'STATE_DIR='
  ckeq "種類の分からない出典: 保護領域を残さない" "$(nstates)" "$before"

  # 3 Apple Git の導入先を確定できない
  i=0
  for val in '' 'relative/share/man' '/x/share/doc' '/x/share/man/' '/share/man' $'/a\n/x/share/man' FAIL; do
    i=$((i + 1))
    lab="${val//$'\n'/\\n}"
    base_repo "m27-3-$i"
    before="$(nstates)"
    if [ "$val" = FAIL ]; then head=(APPLE_MANPATH_FAIL=1); else head=("APPLE_MANPATH=$val"); fi
    rune "${ns[@]}" "${W[@]}" APPLE_FAKE_VERSION=999 "${head[@]}" -- take --cwd "$R" --task-md task/t.md
    rc_is "導入先を確定できない(--man-path=${lab:-空}): take → 20" 20
    err_line "導入先を確定できない(--man-path=${lab:-空}): 診断の行" "$E1: Apple Git の追加の system 設定の場所を確定できない(git --man-path の値が /…/share/man の形でない)"
    err_line "導入先を確定できない(--man-path=${lab:-空}): NOTE 1" "$N1"
    err_line "導入先を確定できない(--man-path=${lab:-空}): NOTE 2" "$N2"
    ckf "導入先を確定できない(--man-path=${lab:-空}): NOTE 3 は出ない" inf "$CASE_ERR" '選べる実行条件 3'
    out_lacks "導入先を確定できない(--man-path=${lab:-空}): STATE_DIR を出さない" 'STATE_DIR='
    ckeq "導入先を確定できない(--man-path=${lab:-空}): 保護領域を残さない" "$(nstates)" "$before"
  done

  # 4 system 設定の場所を問い合わせられない(git var が無い古い Git の模擬)
  base_repo m27-4
  before="$(nstates)"
  rune "${ns[@]}" "${W[@]}" APPLE_VAR_FAIL=1 "GIT_CONFIG_SYSTEM=$sysf" -- take --cwd "$R" --task-md task/t.md
  rc_is "system 設定の場所を問い合わせられない: take → 20" 20
  err_line "system 設定の場所を問い合わせられない: 診断の行" "$E1: Git が system 設定の場所を返さない(git var GIT_CONFIG_SYSTEM が失敗した)"
  err_line "system 設定の場所を問い合わせられない: NOTE 1" "$N1"
  err_line "system 設定の場所を問い合わせられない: NOTE 2" "$N2"
  err_line "system 設定の場所を問い合わせられない: NOTE 3" "$N3"
  out_lacks "system 設定の場所を問い合わせられない: STATE_DIR を出さない" 'STATE_DIR='
  ckeq "system 設定の場所を問い合わせられない: 保護領域を残さない" "$(nstates)" "$before"
  base_repo m27-4b
  rune "${ns[@]}" "${W[@]}" APPLE_VAR_FAIL=1 GIT_CONFIG_SYSTEM=/dev/null -- take --cwd "$R" --task-md task/t.md
  rc_is "選べる実行条件 3(GIT_CONFIG_SYSTEM=/dev/null): take → 0" 0
  STATE_DIR="$(sed -n 's/^STATE_DIR=//p' "$CASE_OUT")"
  run cleanup --state "$STATE_DIR"
}

# ════════════════════════ N 隔離 selector・下のリポジトリ・有限読取予約 ════════════════════════
subrepo_fixture() { # $1=parent $2=相対path。ネットワークを使わずgitlinkを作る
  local parent="$1" sub="$1/$2" oid
  mkdir -p "$sub"
  GIT "$sub" init -q -b main
  GIT "$sub" config user.name Guard
  GIT "$sub" config user.email guard@example.invalid
  printf 'base\n' >"$sub/file.txt"
  GIT "$sub" add file.txt; GIT "$sub" commit -qm initial
  oid="$(GIT "$sub" rev-parse HEAD)"
  GIT "$parent" update-index --add --cacheinfo "160000,$oid,$2"
}
selector_trace_stub() {
  mkdir -p "$STUBS/selectorlog"
  cat >"$STUBS/selectorlog/git" <<EOF
#!/usr/bin/env bash
printf '%s\\t%s\\n' "\${GIT_DIR:-ORIGINAL}" "\$*" >>"$GITLOG"
exec "$REAL_GIT" "\$@"
EOF
  chmod +x "$STUBS/selectorlog/git"
}
selector_only() {
  out_line "$1: 隔離Gitの使用を表示" 'GIT_SKIPPED=no'
  ckne "$1: 隔離Gitの実行対照" "$(gitlog_n)" 0
  ckf "$1: 元repo Gitなし" grep -q '^ORIGINAL' "$GITLOG"
}
case_N1() { # parentのdirty抑制後も、下のリポジトリのHEAD・diff・status・stage別OIDを保持する
  CID=N1; TAG=""
  base_repo n1
  subrepo_fixture "$R" child
  GIT "$R" commit -qm child
  local sub="$R/child" idx
  idx="$(sha_of "$sub/.git/index")"
  take "$R" task/t.md; rc_is "下のリポジトリの通常take" 0
  run compare "${ARGS[@]}" --run-rc 0; rc_is "下のリポジトリの無変更compare" 0
  out_line "下のリポジトリの無変更: changeなし" 'WORKTREE_CHANGED=no'
  ckeq "下のリポジトリのindexの生bytesは不変" "$(sha_of "$sub/.git/index")" "$idx"
  printf 'dirty\n' >"$sub/file.txt"
  run compare "${ARGS[@]}" --run-rc 1; rc_is "下のリポジトリだけdirty: 引継ぎ" 31
  out_has "下のリポジトリだけdirty: 明示snapshot" 'CHANGE=submodule'
  run cleanup --state "$STATE_DIR"
  printf 'stage-A\n' >"$sub/file.txt"; GIT "$sub" add file.txt
  printf 'worktree\n' >"$sub/file.txt"
  take "$R" task/t.md; rc_is "下のリポジトリMMのtake" 0
  printf 'stage-B\n' >"$sub/file.txt"; GIT "$sub" add file.txt
  printf 'worktree\n' >"$sub/file.txt"
  run compare "${ARGS[@]}" --run-rc 1; rc_is "同じMM/diffでもstage OID変更: 引継ぎ" 31
  out_has "下のリポジトリのstage OID変更を検出" 'CHANGE=submodule'
  run cleanup --state "$STATE_DIR"
  GIT "$sub" add file.txt; GIT "$sub" commit -qm advanced
  take "$R" task/t.md; rc_is "進んだ下のリポジトリのHEADを再登録" 0
  GIT "$sub" checkout -qb next
  run config-check "${ARGS[@]}"; rc_is "下のリポジトリのbranch切替は設定不変" 0
  run compare "${ARGS[@]}" --run-rc 0; rc_is "下のリポジトリのbranch切替後compare" 0
  run cleanup --state "$STATE_DIR"
}
case_N2() { # 新rootは隔離検査でretake、既知変更は全Git前に拒否する
  CID=N2; TAG=""
  selector_trace_stub
  base_repo n2-new
  take "$R" task/t.md; rc_is "新gitlink前take" 0
  subrepo_fixture "$R" newchild
  : >"$GITLOG"
  runp "$STUBS/selectorlog" config-check "${ARGS[@]}"; rc_is "新gitlinkは再登録必須" 33
  selector_only "新gitlink"
  run cleanup --state "$STATE_DIR"
  take "$R" task/t.md; rc_is "新gitlinkの再登録" 0
  run config-check "${ARGS[@]}"; rc_is "再登録後は成功" 0
  printf '\n# changed\n' >>"$R/newchild/.git/config"
  : >"$GITLOG"
  runp "$STUBS/selectorlog" config-check "${ARGS[@]}"; rc_is "既知の下のリポジトリのconfig変更は拒否" 33
  out_line "既知の下のリポジトリのconfig変更はGitを省略" 'GIT_SKIPPED=yes'
  ckeq "既知の下のリポジトリのconfig変更はGit 0回" "$(gitlog_n)" 0
  run cleanup --state "$STATE_DIR"
  base_repo n2-regular
  printf 'ordinary\n' >"$R/converted"; GIT "$R" add converted; GIT "$R" commit -qm ordinary
  take "$R" task/t.md; rc_is "通常indexed fileのtake" 0
  rm "$R/converted"; mkdir "$R/converted"
  GIT "$R/converted" init -q -b main
  : >"$GITLOG"
  runp "$STUBS/selectorlog" config-check "${ARGS[@]}"; rc_is "通常fileからnested repoも再登録必須" 33
  selector_only "通常fileからnested repo"
  run cleanup --state "$STATE_DIR"
}
case_N3() { # .gitmodulesはunmerged→worktree→stage0→HEADの順。blob変更も元Git前に止める
  CID=N3; TAG=""
  local oid old tree
  selector_trace_stub
  base_repo n3
  subrepo_fixture "$R" child
  printf '[submodule "child"]\npath = child\nurl = ./child\n' >"$R/.gitmodules"
  GIT "$R" add .gitmodules; GIT "$R" commit -qm module
  old="$(GIT "$R" rev-parse HEAD:.gitmodules)"
  rm "$R/.gitmodules"
  take "$R" task/t.md; rc_is "stage0 blobからtake" 0
  : >"$GITLOG"
  runp "$STUBS/selectorlog" config-check "${ARGS[@]}"; rc_is "stage0 blobの再照合" 0
  selector_only "stage0 blob"
  printf '[submodule "child"]\npath = child\nurl = ./changed\n' >"$WORK/module-next"
  oid="$(GIT "$R" hash-object -w "$WORK/module-next")"
  GIT "$R" update-index --cacheinfo "100644,$oid,.gitmodules"
  : >"$GITLOG"
  runp "$STUBS/selectorlog" config-check "${ARGS[@]}"; rc_is "blob選択OID変更は再登録" 33
  selector_only "blob変更"
  run cleanup --state "$STATE_DIR"
  GIT "$R" update-index --force-remove .gitmodules
  take "$R" task/t.md; rc_is "HEAD blobからtake" 0
  run compare "${ARGS[@]}" --run-rc 0; rc_is "HEAD blobからcompare" 0
  run cleanup --state "$STATE_DIR"
  # 非空の壊れたworktree本文も、unmergedなら読み込まない。
  printf 'not valid git config\n' >"$R/.gitmodules"
  printf '100644 %s 1\t.gitmodules\n100644 %s 2\t.gitmodules\n100644 %s 3\t.gitmodules\n' "$old" "$old" "$oid" | GIT "$R" update-index --index-info
  take "$R" task/t.md; rc_is "unmerged .gitmodulesは本文を解析せず既存縮退" 30
  err_has "unmergedは通常の縮退理由" 'unmerged'
}
case_N4() { # 有限Fの算術を残額exact/+1で実行し、metadataの二重課金も検出する
  CID=N4; TAG=""
  local lib="$WORK/budget-functions.sh" rc
  sed -n '/^CONFIG_LIMIT=/,/^# Git が実設定を読む前/p' "$TARGET" | sed '$d' >"$lib"
  RC=0
  bash -c 'source "$1"; CONFIG_READ_BYTES=$((CONFIG_LIMIT-53)); reserve_generated_config 1 5 1 && [ "$CONFIG_READ_BYTES" -eq "$CONFIG_LIMIT" ]' _ "$lib" || RC=$?
  rc_is "F=16G+D+32Nの残額exactは成功(32Nは1回)" 0
  RC=0
  bash -c 'source "$1"; CONFIG_READ_BYTES=$((CONFIG_LIMIT-32)); reserve_generated_config 0 0 1 && [ "$CONFIG_READ_BYTES" -eq "$CONFIG_LIMIT" ]' _ "$lib" || RC=$?
  rc_is "metadata単独: 残額32Bは成功" 0
  RC=0
  bash -c 'source "$1"; CONFIG_READ_BYTES=$((CONFIG_LIMIT-31)); reserve_generated_config 0 0 1' _ "$lib" || RC=$?
  ckne "metadata単独: 残額31Bは拒否" "$RC" 0
  RC=0
  bash -c 'source "$1"; CONFIG_READ_BYTES=$((CONFIG_LIMIT-52)); reserve_generated_config 1 5 1' _ "$lib" || RC=$?
  ckne "Fが残額+1byteなら予約前停止" "$RC" 0
  RC=0
  bash -c 'source "$1"; CONFIG_READ_BYTES=0; reserve_generated_config 0 0 0 && [ "$CONFIG_READ_BYTES" -eq 0 ] || exit 1; sat_config_mul 209715200 2000; [ "$SAT" -eq 209715201 ]' _ "$lib" || RC=$?
  rc_is "ゼロFと大きな積の飽和" 0
  RC=0
  bash -c 'source "$1"; x=$(printf "%*s" 16777216 ""); write_generated_config "$2" "$x" && [ "$(wc -c <"$2")" -eq 16777216 ] || exit 1; ! write_generated_config "$2" "${x}x"' _ "$lib" "$WORK/generated-boundary" || RC=$?
  rc_is "生成設定16MiB exactと+1byte拒否" 0
}
case_N5() { # 各下のリポジトリのconfigの16G/3G予約を実Git開始前へ置く
  CID=N5; TAG=""
  local bytes=$((240 * 1024)) i   # 親の予約に中の分を足したときだけ、総額を超える大きさ
  base_repo n5
  for ((i=0; i<4; i++)); do subrepo_fixture "$R" "child$i"; done
  GIT "$R" commit -qm children
  for ((i=0; i<4; i++)); do
    { printf '#'; head -c "$((bytes-2))" /dev/zero | tr '\000' '#'; printf '\n'; } >>"$R/child$i/.git/config"
  done
  run take --cwd "$R" --task-md task/t.md
  rc_is "複数の下のリポジトリの実設定読取総額で停止" 20
  ckf "予算停止にstateなし" grep -q '^STATE_DIR=' "$CASE_OUT"
}

case_N6() { # nested/gitfile/linked/symlinkと相対globalの両cwdを保持する
  CID=N6; TAG=""
  local main child gd path idx
  base_repo n6-nested
  main="$R"
  subrepo_fixture "$R" child; subrepo_fixture "$R/child" nested
  GIT "$R/child" commit -qm nested
  GIT "$R" add child; GIT "$R" commit -qm child
  gd="$WORK/n6-child-admin"; mv "$R/child/.git" "$gd"
  printf 'gitdir: %s\n' "$gd" >"$R/child/.git"
  take "$R" task/t.md; rc_is "nestedとgitfileのtake" 0
  run compare "${ARGS[@]}" --run-rc 0; rc_is "nestedとgitfileの通常compare" 0
  printf 'nested changed\n' >"$R/child/nested/file.txt"
  run compare "${ARGS[@]}" --run-rc 1; rc_is "nestedのdirtyを明示的に検出" 31
  run cleanup --state "$STATE_DIR"
  rm "$R/child/.git"; ln -s "$gd" "$R/child/.git"
  take "$R" task/t.md; rc_is "下のリポジトリのgitdir symlinkのtake" 0
  run config-check "${ARGS[@]}"; rc_is "下のリポジトリのgitdir symlinkのcheck" 0
  run cleanup --state "$STATE_DIR"

  base_repo n6-linked
  subrepo_fixture "$R" child
  GIT "$R/child" worktree add -q -b other "$R/linked"
  GIT "$R" update-index --add --cacheinfo "160000,$(GIT "$R/linked" rev-parse HEAD),linked"
  GIT "$R" commit -qm linked
  take "$R" task/t.md; rc_is "linked childのtake" 0
  run compare "${ARGS[@]}" --run-rc 0; rc_is "linked childのcompare" 0
  run cleanup --state "$STATE_DIR"

  printf '[demo]\nvalue = parent\n' >"$R/relative.cfg"
  printf '[demo]\nvalue = child\n' >"$R/child/relative.cfg"
  printf '[demo]\nvalue = linked\n' >"$R/linked/relative.cfg"
  rune GIT_CONFIG_GLOBAL=relative.cfg -- take --cwd "$R" --task-md task/t.md
  rc_is "相対globalは親のリポジトリと、下のリポジトリで明示的に起動する Git の子プロセスの cwdでtake" 0
  STATE_DIR="$(sed -n 's/^STATE_DIR=//p' "$CASE_OUT")"; MAN="$(sed -n 's/^MANIFEST_SHA256=//p' "$CASE_OUT")"; SNAP="$(sed -n 's/^SNAPSHOT_SHA256=//p' "$CASE_OUT")"
  ARGS=(--cwd "$R" --state "$STATE_DIR" --manifest-sha256 "$MAN" --snapshot-sha256 "$SNAP")
  rune GIT_CONFIG_GLOBAL=relative.cfg -- config-check "${ARGS[@]}"; rc_is "相対globalの通常check" 0
  printf '# changed\n' >>"$R/child/relative.cfg"
  : >"$GITLOG"
  rune "PATH=$STUBS/gitlog:$PATH" GIT_CONFIG_GLOBAL=relative.cfg -- config-check "${ARGS[@]}"
  rc_is "下のリポジトリのcwdの相対global変更は拒否" 33
  ckeq "下のリポジトリのcwdの相対global変更は全Git前" "$(gitlog_n)" 0
  run cleanup --state "$STATE_DIR"
}
case_N7() { # 未初期化の不在入口と、既知管理pathの削除/置換を区別する
  CID=N7; TAG=""
  local oid
  base_repo n7-uninitialized
  oid="$(GIT "$R" rev-parse HEAD)"
  GIT "$R" update-index --add --cacheinfo "160000,$oid,absent"
  printf '[submodule "absent"]\npath=absent\nurl=./absent\n' >"$R/.gitmodules"
  GIT "$R" add .gitmodules; GIT "$R" commit -qm absent
  take "$R" task/t.md; rc_is "未初期化submoduleのtake" 0
  run config-check "${ARGS[@]}"; rc_is "未初期化の通常check" 0
  run compare "${ARGS[@]}" --run-rc 0; rc_is "未初期化の通常compare" 0
  mkdir "$R/absent"
  run config-check "${ARGS[@]}"; rc_is "不在.gitの親directoryだけは許可" 0
  GIT "$R/absent" init -q -b main
  : >"$GITLOG"
  runp "$STUBS/gitlog" config-check "${ARGS[@]}"; rc_is "不在.gitの初期化は再登録" 33
  ckeq "既知不在入口の新設はGit0" "$(gitlog_n)" 0
  run cleanup --state "$STATE_DIR"
  base_repo n7-deleted
  subrepo_fixture "$R" child; GIT "$R" commit -qm child
  take "$R" task/t.md; rc_is "初期化済みtake" 0
  mv "$R/child/.git" "$WORK/n7-held-admin"
  : >"$GITLOG"
  runp "$STUBS/gitlog" config-check "${ARGS[@]}"; rc_is "既知の下のリポジトリの.gitの削除は比較不能" 33
  ckeq "既知の下のリポジトリの.gitの削除はGit0" "$(gitlog_n)" 0
  runp "$STUBS/gitlog" compare "${ARGS[@]}" --run-rc 0; rc_is "既知の下のリポジトリの.gitの削除はcompareも33" 33
  run cleanup --state "$STATE_DIR"
}

case_N8() { # indexの形式と、selector固有の資源上限を検査する
  CID=N8; TAG=""
  local version idx lib="$WORK/selector-boundary.sh"
  for version in 2 3 4 split sparse; do
    base_repo "n8-$version"
    mkdir "$R/kept" "$R/other"
    printf 'kept\n' >"$R/kept/a"; printf 'other\n' >"$R/other/b"
    GIT "$R" add kept other; GIT "$R" commit -qm directories
    case "$version" in
      split) GIT "$R" update-index --split-index ;;
      sparse) GIT "$R" sparse-checkout init --cone --sparse-index; GIT "$R" sparse-checkout set kept ;;
      *) GIT "$R" update-index --index-version "$version" ;;
    esac
    idx="$(sha_of "$R/.git/index")"
    take "$R" task/t.md; rc_is "index $version: take" 0
    run config-check "${ARGS[@]}"; rc_is "index $version: check" 0
    run compare "${ARGS[@]}" --run-rc 0; rc_is "index $version: compare" 0
    ckeq "index $version: bytes不変" "$(sha_of "$R/.git/index")" "$idx"
    printf 'added\n' >"$R/kept/new"; GIT "$R" add kept/new
    run config-check "${ARGS[@]}"; rc_is "index $version: 通常git addは許可" 0
    run cleanup --state "$STATE_DIR"
  done
  { sed -n '/^context_new()/,/^}/p' "$TARGET"; sed -n '/^selector_charge_copy()/,/^}/p' "$TARGET"; sed -n '/^selector_charge_path()/,/^}/p' "$TARGET"; } >"$lib"
  RC=0
  bash -c 'source "$1"; declare -A CTX_BY_WT=(); CTX_WT=(); context_new /r /g /g -1 1 || exit; for ((n=1;n<2000;n++)); do context_new "/r/$n" /g /g 0 1 || exit; done; [ "${#CTX_WT[@]}" -eq 2000 ] && ! context_new /overflow /g /g 0 1' _ "$lib" || RC=$?
  rc_is "context 2000成功・2001拒否" 0
  RC=0
  bash -c 'source "$1"; declare -A CTX_BY_WT=(); CTX_WT=(); context_new /r /g /g -1 1 || exit; for ((n=1;n<=40;n++)); do context_new "/r/$n" /g /g "$((n-1))" 1 || exit; done; ! context_new /overflow /g /g 40 1' _ "$lib" || RC=$?
  rc_is "context depth40成功・41拒否" 0
  RC=0
  bash -c 'source "$1"; CONFIG_LIMIT=209715200; SELECT_COPY_BYTES=0; selector_charge_copy 209715200 && ! selector_charge_copy 1 && [ "$SELECT_COPY_BYTES" -eq 209715200 ] || exit 1; SELECT_PATH_COUNT=0; for ((n=0;n<2000;n++)); do selector_charge_path || exit; done; ! selector_charge_path' _ "$lib" || RC=$?
  rc_is "selectorコピー200MiB exact/+1・選択path2000/2001" 0
}
case_N9() { # loose/packed blobと16MiB超を、実体化呼出記録で確認する
  CID=N9; TAG=""
  local variant oid bytes=$((16*1024*1024+1))
  for variant in loose packed; do
    base_repo "n9-$variant"
    printf '[demo]\nvalue=first\n' >"$R/.gitmodules"
    GIT "$R" add .gitmodules; GIT "$R" commit -qm first
    printf '[demo]\nvalue=second\n' >"$R/.gitmodules"
    GIT "$R" add .gitmodules; GIT "$R" commit -qm second
    oid="$(GIT "$R" rev-parse HEAD:.gitmodules)"
    rm "$R/.gitmodules"
    [ "$variant" != packed ] || GIT "$R" repack -adq
    : >"$GITLOG"
    runp "$STUBS/gitlog" take --cwd "$R" --task-md task/t.md
    rc_is "$variant blobのtake" 0
    ckeq "$variant blobは一度だけ実体化" "$(grep -c "cat-file blob $oid$" "$GITLOG" || :)" 1
    STATE_DIR="$(sed -n 's/^STATE_DIR=//p' "$CASE_OUT")"
    run cleanup --state "$STATE_DIR"
  done
  base_repo n9-oversized
  { printf '#'; head -c "$((bytes-2))" /dev/zero | tr '\000' '#'; printf '\n'; } >"$WORK/large-module"
  oid="$(GIT "$R" hash-object -w "$WORK/large-module")"
  GIT "$R" update-index --add --cacheinfo "100644,$oid,.gitmodules"
  : >"$GITLOG"
  runp "$STUBS/gitlog" take --cwd "$R" --task-md task/t.md
  rc_is "16MiB+1 blobは停止" 20
  ckt "16MiB+1 blobのmetadataは取得" grep -q "cat-file -s $oid$" "$GITLOG"
  ckf "16MiB+1 blobは実体化しない" grep -q "cat-file blob $oid$" "$GITLOG"
}

case_N10() { # .gitmodules通常fileの変更・同内容source切替も候補検査が先に止める
  CID=N10; TAG=""
  base_repo n10
  printf '[demo]\nvalue = stable\n' >"$R/.gitmodules"
  GIT "$R" add .gitmodules; GIT "$R" commit -qm module
  cp "$R/.gitmodules" "$WORK/n10-content"
  take "$R" task/t.md; rc_is "worktree .gitmodulesのtake" 0
  printf '[demo]\nvalue = changed\n' >"$R/.gitmodules"
  : >"$GITLOG"
  runp "$STUBS/gitlog" config-check "${ARGS[@]}"; rc_is "worktree .gitmodules本文変更は33" 33
  ckeq "worktree .gitmodules本文変更はGit0" "$(gitlog_n)" 0
  cp "$WORK/n10-content" "$R/.gitmodules"
  run config-check "${ARGS[@]}"; rc_is "同内容の通常file復元は正常" 0
  rm "$R/.gitmodules"
  : >"$GITLOG"
  runp "$STUBS/gitlog" config-check "${ARGS[@]}"; rc_is "同内容でもfile→blobは33" 33
  ckeq "file→blobはGit0" "$(gitlog_n)" 0
  run cleanup --state "$STATE_DIR"
  take "$R" task/t.md; rc_is "blobで再登録" 0
  cp "$WORK/n10-content" "$R/.gitmodules"
  : >"$GITLOG"
  runp "$STUBS/gitlog" config-check "${ARGS[@]}"; rc_is "同内容でもblob→fileは33" 33
  ckeq "blob→fileはGit0" "$(gitlog_n)" 0
  run cleanup --state "$STATE_DIR"
}

case_N11() { # ~/の実targetを候補化する。空・欠落・不成立でも変更を全Git前に止める
  CID=N11; TAG=""
  local mode leaf key
  for mode in active empty missing inactive-file inactive-empty inactive-missing; do
    base_repo "n11-$mode"
    leaf="$HOME/n11-$mode.inc"
    case "$mode" in
      active|inactive-file) printf '[demo]\nvalue = stable\n' >"$leaf" ;;
      empty|inactive-empty) : >"$leaf" ;;
      missing|inactive-missing) rm -f "$leaf" ;;
    esac
    case "$mode" in inactive-*) key=includeIf.onbranch:never.path ;; *) key=include.path ;; esac
    GIT "$R" config "$key" "~/n11-$mode.inc"
    take "$R" task/t.md; rc_is "~/ $mode: take" 0
    run config-check "${ARGS[@]}"; rc_is "~/ $mode: 通常check" 0
    run compare "${ARGS[@]}" --run-rc 0; rc_is "~/ $mode: 通常compare" 0
    printf '[demo]\nvalue = changed\n' >"$leaf"
    : >"$GITLOG"
    runp "$STUBS/gitlog" config-check "${ARGS[@]}"; rc_is "~/ $mode: 実target変更check33" 33
    out_line "~/ $mode: checkはGitを省略" 'GIT_SKIPPED=yes'
    ckeq "~/ $mode: check Git0" "$(gitlog_n)" 0
    origin_rejected "~/ $mode: 実target変更compare"
    run cleanup --state "$STATE_DIR"
  done
}
case_N12() { # HOME未設定/空と~userのGit自身のpath展開を維持する
  CID=N12; TAG=""
  local username expanded rel mode root_value
  base_repo n12-user
  mkdir "$R/settings"
  printf '[demo]\nvalue = user\n' >"$R/settings/user.inc"
  username="$(id -un)"
  # accountのhomeを照会するだけで、その下の設定は開かない。実targetはscratch内へ戻す。
  expanded="$(GIT "$R" -c "guard.home=~$username" config --type=path --get guard.home)"
  ckt "~user展開の同Git対照は絶対path" test "${expanded#/}" != "$expanded"
  rel="$(realpath --relative-to="$expanded" "$R/settings/user.inc")"
  root_value="~$username/$rel"
  GIT "$R" config include.path "$root_value"
  for mode in set unset empty; do
    case "$mode" in
      set) run take --cwd "$R" --task-md task/t.md ;;
      unset) rune_unset_home_xdg "XDG_STATE_HOME=$PROT" -- take --cwd "$R" --task-md task/t.md ;;
      empty) rune "HOME=" "XDG_STATE_HOME=$PROT" -- take --cwd "$R" --task-md task/t.md ;;
    esac
    rc_is "~user HOME=$mode: take" 0
    STATE_DIR="$(sed -n 's/^STATE_DIR=//p' "$CASE_OUT")"; MAN="$(sed -n 's/^MANIFEST_SHA256=//p' "$CASE_OUT")"; SNAP="$(sed -n 's/^SNAPSHOT_SHA256=//p' "$CASE_OUT")"
    ARGS=(--cwd "$R" --state "$STATE_DIR" --manifest-sha256 "$MAN" --snapshot-sha256 "$SNAP")
    case "$mode" in
      set) run config-check "${ARGS[@]}" ;;
      unset) rune_unset_home_xdg "XDG_STATE_HOME=$PROT" -- config-check "${ARGS[@]}" ;;
      empty) rune "HOME=" "XDG_STATE_HOME=$PROT" -- config-check "${ARGS[@]}" ;;
    esac
    rc_is "~user HOME=$mode: check" 0
    case "$mode" in
      set) run compare "${ARGS[@]}" --run-rc 0 ;;
      unset) rune_unset_home_xdg "XDG_STATE_HOME=$PROT" -- compare "${ARGS[@]}" --run-rc 0 ;;
      empty) rune "HOME=" "XDG_STATE_HOME=$PROT" -- compare "${ARGS[@]}" --run-rc 0 ;;
    esac
    rc_is "~user HOME=$mode: compare" 0
    run cleanup --state "$STATE_DIR"
  done
  # HOMEが空なら~/absolute-scratchは/absolute-scratchへ展開される。
  GIT "$R" config include.path "~$R/settings/user.inc"
  rune "HOME=" "XDG_STATE_HOME=$PROT" -- take --cwd "$R" --task-md task/t.md
  rc_is "HOME空の~/は元Gitと同じ絶対target" 0
  STATE_DIR="$(sed -n 's/^STATE_DIR=//p' "$CASE_OUT")"; run cleanup --state "$STATE_DIR"
  # HOME未設定で~/はGit自身も展開不能。scratch HOMEへ代替せず停止する。
  rune_unset_home_xdg "XDG_STATE_HOME=$PROT" -- take --cwd "$R" --task-md task/t.md
  ckne "HOME未設定の~/を成功扱いしない" "$RC" 0
}
n13_bounded() { # $1=取り出した関数 $2=短い読み取りを起こす書き手 $3=結果の行に出す dd の名前 $4=選ばれるはずの dd のパス
  local lib="$1" writer="$2" label="$3" want_dd="$4" count nbad bad got_dd desc
  # 組み合わせの数: 上限 0 を除く 5 通り × 量 4 通り = 20 通りと、上限 0 の量 3 通り(上限−1 を除く)で 23 通り。
  # 書き手 2 種を掛けて 46 通り。組み合わせを足すときは、この注釈と、この関数の 46(2 か所)を一緒に直す
  desc="上限の境界(dd=$label): 組み合わせ 46 通りで大きさ・終了値・BOUNDED_SIZE が期待どおり"
  RC=0
  guard_t "$T_RUN" bash -c '
    lib="$1" work="$2" writer="$3"
    source "$lib" || exit 3
    resolve_stat; [ -n "$STAT_FLAVOR" ] || exit 3
    WORK="$work"; CONFIG_PARSE_SEQ=13; GIT_PRE=(); TOP=.
    git() { shift 2; "$@"; }   # 実効の分岐の「git -C . <引数>」を、引数の書き手に替える
    echo "DD $(command -v dd)"
    out="$work/n13-out"; n=0; nbad=0
    for kind in head py; do
      for limit in 0 1 65535 65536 65537 196613; do
        for amount in $((limit - 1)) "$limit" $((limit + 1)) $((limit + 70000)); do
          [ "$amount" -ge 0 ] || continue
          if [ "$kind" = head ]; then w=(head -c "$amount" /dev/zero); else w=(python3 "$writer" "$amount"); fi
          # BOUNDED_SIZE は、空でなければ保存先の実際の大きさと同じ。終了値 0 なら空でない(前の値 999 を残さない)
          BOUNDED_SIZE=999
          rc=0; bounded_config_stdout "$out" "$limit" effective "${w[@]}" || rc=$?
          size="$(wc -c <"$out" | tr -d " ")"
          n=$((n + 1))
          if { [ -z "$BOUNDED_SIZE" ] || [ "$BOUNDED_SIZE" = "$size" ]; } && { [ "$rc" -ne 0 ] || [ -n "$BOUNDED_SIZE" ]; }; then
            if [ "$amount" -le "$limit" ]; then
              [ "$rc" -eq 0 ] && [ "$size" -eq "$amount" ] && continue
            else
              [ "$rc" -ne 0 ] && [ "$size" -eq "$limit" ] && continue
            fi
          fi
          nbad=$((nbad + 1)); echo "NG $kind 上限=$limit 量=$amount rc=$rc 大きさ=$size BOUNDED_SIZE=[$BOUNDED_SIZE]"
        done
      done
    done
    echo "COUNT $n $nbad"
  ' _ "$lib" "$WORK" "$writer" </dev/null >"$CASE_OUT" 2>"$CASE_ERR" || RC=$?
  mark_timeout; show "N13 dd=$label"
  got_dd="$(sed -n 's/^DD //p' "$CASE_OUT")"
  count="$(sed -n 's/^COUNT \([0-9]*\) [0-9]*$/\1/p' "$CASE_OUT")"
  nbad="$(sed -n 's/^COUNT [0-9]* \([0-9]*\)$/\1/p' "$CASE_OUT")"
  bad="$(sed -n 's/^NG //p' "$CASE_OUT" | paste -sd ';' -)"
  ckeq "上限の境界(dd=$label): 回した組み合わせの数" "$count" 46
  if [ "$TIMED_OUT" -eq 1 ]; then
    ng "$desc(**外側タイムアウト**: ${LAST_T:-?} 秒で打ち切られた〈rc=$RC〉)"
  elif [ "$RC" -ne 0 ] || [ "$nbad" != 0 ] || [ -n "$bad" ] || [ "$got_dd" != "$want_dd" ]; then
    ng "$desc(rc=$RC / 選ばれた dd: $(flat "$got_dd") / 食い違い ${nbad:-?} 件: $(flat "$bad"))"
  else
    ok "$desc"
  fi
}
n13_paths() { # $1=取り出した 3 関数 $2=取り出した bounded_config_parse → 失敗の経路と呼び出し元が、前の呼び出しの BOUNDED_SIZE を使わない
  local lib="$1" plib="$2" p
  RC=0
  guard_t "$T_RUN" bash -c '
    lib="$1" plib="$2" work="$3"
    source "$lib" || exit 3
    source "$plib" || exit 3
    resolve_stat; [ -n "$STAT_FLAVOR" ] || exit 3
    WORK="$work"; CONFIG_PARSE_SEQ=13; GIT_PRE=(); TOP=.; GIT_USED=0; CONFIG_PARSE_BYTES=0
    git() { shift 2; "$@"; }            # 実効の分岐の「git -C . <引数>」を、引数の書き手に替える
    isolated_config_git() { "$@"; }     # 隔離の分岐(bounded_config_parse が使う)も、引数の書き手に替える
    out="$work/n13-path-out"; nodir="$work/n13-no-such-dir"
    # 失敗の経路 4 つ。どれも、同じシェルで前に成功した呼び出しが BOUNDED_SIZE に 5 を入れた後に流す
    for p in tmp out stat dd; do
      (
        prc=0; bounded_config_stdout "$out" 100 effective head -c 5 /dev/zero || prc=$?
        pbs="$BOUNDED_SIZE"; dest="$out"
        case "$p" in
          tmp) WORK="$nodir" ;;                 # 一時のファイルを作れない
          out) dest="$nodir/out" ;;             # 保存先を作れない
          stat) stat_size() { return 1; } ;;    # 保存先の大きさを取れない
          dd) dd() { return 1; } ;;             # dd が保存先へ書けない
        esac
        rc=0; bounded_config_stdout "$dest" 100 effective head -c 5 /dev/zero || rc=$?
        echo "FP $p 前=$prc/$pbs 後=$rc/[$BOUNDED_SIZE]"
      )
    done
    # 呼び出し元: 成功では、保存先の大きさだけ CONFIG_PARSE_BYTES が増える
    rc=0; bounded_config_parse "$out" head -c 1234 /dev/zero || rc=$?
    echo "CALLER ok rc=$rc 足した=$CONFIG_PARSE_BYTES 大きさ=$(wc -c <"$out" | tr -d " ")"
    # 早い return の後は、前の呼び出しの大きさ(1234)ではなく、保存先の 7 byte を足す
    printf 1234567 >"$work/n13-seven"; base="$CONFIG_PARSE_BYTES"
    ( WORK="$nodir"; rc=0; bounded_config_parse "$work/n13-seven" head -c 3 /dev/zero || rc=$?
      echo "CALLER early rc=$rc 足した=$((CONFIG_PARSE_BYTES - base))" )
  ' _ "$lib" "$plib" "$WORK" </dev/null >"$CASE_OUT" 2>"$CASE_ERR" || RC=$?
  mark_timeout; show "N13 失敗の経路と呼び出し元"
  rc_is "失敗の経路と呼び出し元の確かめが最後まで動いた" 0
  for p in tmp out stat dd; do
    ckeq "失敗の経路($p): 前の成功の後でも、終了値 125 で BOUNDED_SIZE が空" \
      "$(sed -n "s/^FP $p //p" "$CASE_OUT")" "前=0/5 後=125/[]"
  done
  ckeq "呼び出し元(bounded_config_parse)の成功: 保存先の大きさだけ CONFIG_PARSE_BYTES が増える" \
    "$(sed -n 's/^CALLER ok //p' "$CASE_OUT")" "rc=0 足した=1234 大きさ=1234"
  ckeq "呼び出し元(bounded_config_parse)の早い失敗: 前の呼び出しの大きさを使わず、保存先の 7 byte を足す" \
    "$(sed -n 's/^CALLER early //p' "$CASE_OUT")" "rc=125 足した=7"
}
case_N13() { # bounded_config_stdout は短い読み取りでも上限を越えて写さず、超過を 0 以外で返す
  CID=N13; TAG=""
  local lib="$WORK/n13-bounded.sh" plib="$WORK/n13-parse.sh" writer="$WORK/n13-writer.py" bindir="$WORK/n13-bin" name path_dd
  # 3 つの呼び出し元(selector_git・bounded_config_parse・bounded_effective_origins)が BOUNDED_SIZE を使う行(同じ字面)
  local caller_line='  if [ -n "$BOUNDED_SIZE" ]; then size="$BOUNDED_SIZE"; else size="$(stat_size "$out" 2>/dev/null)" || return 125; fi'
  # 対象から 3 関数を取り出して直接呼ぶ。M17 は終了値と診断の文しか見ないので、上限を越えて読む誤りを見つけられない
  for name in resolve_stat stat_size bounded_config_stdout; do
    awk "/^${name}\\(\\) \\{/,/^}/" "$TARGET"
  done >"$lib"
  ckeq "取り出したファイルに 3 関数の頭が 1 行ずつ" \
    "$(grep -c -e '^resolve_stat() {' -- "$lib") $(grep -c -e '^stat_size() {' -- "$lib") $(grep -c -e '^bounded_config_stdout() {' -- "$lib")" "1 1 1"
  # 呼び出し元の確かめには bounded_config_parse も取り出す(3 関数のファイルには混ぜない)
  awk "/^bounded_config_parse\\(\\) \\{/,/^}/" "$TARGET" >"$plib"
  ckeq "取り出したファイルに bounded_config_parse の頭が 1 行" "$(grep -c -e '^bounded_config_parse() {' -- "$plib")" 1
  ckeq "3 つの呼び出し元が、同じ字面の行で BOUNDED_SIZE を使う" "$(grep -cxF -e "$caller_line" -- "$TARGET")" 3
  # 短い読み取りを起こす書き手。大きさの違う小さな書き込みを繰り返し、os.write が一部しか書かなければ残りを書き直す
  cat >"$writer" <<'PYCODE'
import os
import sys

left = int(sys.argv[1])
sizes = (1, 7, 4095, 4096, 4097, 65537)
block = bytes(max(sizes))
i = 0
try:
    while left > 0:
        view = memoryview(block)[:min(sizes[i % len(sizes)], left)]
        i += 1
        while view:
            n = os.write(1, view)
            view = view[n:]
            left -= n
except BrokenPipeError:
    sys.exit(1)
PYCODE
  # PATH で選ばれる dd で回す。/bin/dd がそれと別の実体なら、/bin/dd だけを置いたフォルダを PATH の先頭にして、もう一度回す
  path_dd="$(command -v dd)"
  n13_bounded "$lib" "$writer" "$path_dd" "$path_dd"
  n13_paths "$lib" "$plib"
  if [ ! -x /bin/dd ]; then
    echo "NOTE: N13 /bin/dd が無いため、/bin/dd での回し直しを省く"
  elif [ /bin/dd -ef "$path_dd" ]; then
    echo "NOTE: N13 /bin/dd は PATH で選ばれる dd($path_dd)と同じ実体のため、/bin/dd での回し直しを省く"
  else
    mkdir -p -- "$bindir" && ln -sf /bin/dd "$bindir/dd"
    PATH="$bindir:$PATH" n13_bounded "$lib" "$writer" /bin/dd "$bindir/dd"
  fi
}
n14_run() { # $1=PATH の頭に足すフォルダ(空なら足さない) $2=SHA_CMD $3=呼び方 残り=引数 → RC・CASE_OUT・CASE_ERR
  local pre="$1"
  shift
  RC=0
  PATH="$pre$PATH" guard_t "$T_RUN" bash "$WORK/n14-run.sh" "$WORK/n14-sha.sh" "$@" </dev/null >"$CASE_OUT" 2>"$CASE_ERR" || RC=$?
  mark_timeout; show "N14 $*"
}
n14_avail() { # $1=sha256sum|shasum|openssl → 0 なら、その道具がこの環境で動く
  case "$1" in
    sha256sum) command -v sha256sum >/dev/null 2>&1 && sha256sum </dev/null >/dev/null 2>&1 ;;
    shasum) command -v shasum >/dev/null 2>&1 && shasum -a 256 </dev/null >/dev/null 2>&1 ;;
    openssl) command -v openssl >/dev/null 2>&1 && openssl dgst -sha256 </dev/null >/dev/null 2>&1 ;;
    *) return 1 ;;
  esac
}
n14_errs() { grep -e '^ERROR \[internal\]' -- "$CASE_ERR" | sed -n 's/.*終了コード \([0-9]*\).*/\1/p' | paste -sd ' ' -; }   # ERROR [internal] の行の終了コード(順に)
case_N14() { # sha256 の補助は、3 形式(sha256sum・shasum・openssl)とも 16 進だけを出し、道具の終了コードと出力をそのまま通す
  CID=N14; TAG=""
  local lib="$WORK/n14-sha.sh" d="$WORK/n14" name fmt sc pre label t h exp_file exp_stdin exp_str real got
  local files=() strs=() fmts=()
  # 対象から 6 関数を取り出して直接呼ぶ。sha256_str は 1 行で閉じる関数なので、awk の範囲(次の行頭の } まで)ではなく、grep で 1 行だけ取り出す
  { for name in resolve_sha_cmd sha256_hex_field sha256_hex_after sha256_file sha256_stdin; do
      awk "/^${name}\\(\\) \\{/,/^}/" "$TARGET"
    done
    grep -e '^sha256_str() {' -- "$TARGET"
  } >"$lib"
  ckeq "取り出したファイルに 6 関数の頭が 1 行ずつ" \
    "$(for name in resolve_sha_cmd sha256_hex_field sha256_hex_after sha256_file sha256_stdin sha256_str; do grep -c -e "^${name}() {" -- "$lib"; done | paste -sd ' ' -)" \
    "1 1 1 1 1 1"
  # 対象と同じ枠組み(set -eEuo pipefail と、対象と同じ形の ERR の罠)で、取り出した関数を呼ぶ
  cat >"$WORK/n14-run.sh" <<'EOF'
set -eEuo pipefail
trap 'ec=$?; echo "ERROR [internal] 予期しない失敗(終了コード $ec・行 $LINENO)" >&2; exit 20' ERR
source "$1"
SHA_CMD="$2"; mode="$3"; shift 3
case "$mode" in
  each) # 引数=ファイル… -- 文字列…。呼び出しごとに、終了値と 16 進を 1 行に出す
    files=(); while [ "$1" != -- ]; do files+=("$1"); shift; done; shift
    for f in "${files[@]}"; do rc=0; h="$(sha256_file "$f")" || rc=$?; printf 'file %s %s\n' "$rc" "$h"; done
    for f in "${files[@]}"; do rc=0; h="$(sha256_stdin <"$f")" || rc=$?; printf 'stdin %s %s\n' "$rc" "$h"; done
    for s in "$@"; do rc=0; h="$(sha256_str "$s")" || rc=$?; printf 'str %s %s\n' "$rc" "$h"; done ;;
  fail-file) rc=0; h="$(sha256_file "$1")" || rc=$?; printf 'rc=%s h=[%s]\n' "$rc" "$h" ;;
  fail-both)
    rc=0; h="$(sha256_file "$1")" || rc=$?; printf 'file rc=%s h=[%s]\n' "$rc" "$h"
    rc=0; h="$(sha256_stdin <"$1")" || rc=$?; printf 'stdin rc=%s h=[%s]\n' "$rc" "$h" ;;
  trap-file) h="$(sha256_file "$1")"; printf 'h=[%s]\n' "$h" ;;              # || なしの代入(ERR の罠が動く)
  trap-env) printf 'env\t%s\n' "$(sha256_str abc)"; echo after ;;          # config_env_row と同じ形
  select) PATH="$1"; resolve_sha_cmd; printf 'SHA_CMD=[%s]\n' "$SHA_CMD" ;;
esac
EOF
  # 入力: 空・abc・NUL と CR と LF を含む・70000 byte・空白を含む名前のファイルと、文字列 4 つ(abc・空・改行を含む・-n)
  mkdir -p -- "$d"
  : >"$d/empty"
  printf 'abc' >"$d/abc"
  printf 'a b\n\0c\r\n' >"$d/bin"
  python3 -c 'import sys; sys.stdout.buffer.write(bytes(i % 251 for i in range(70000)))' >"$d/big"
  printf 'x\n' >"$d/sp ace"
  files=("$d/empty" "$d/abc" "$d/bin" "$d/big" "$d/sp ace")
  strs=(abc "" $'x\ny\n' -n)
  ckeq "70000 byte のファイルを作れた" "$(size_of "$d/big")" 70000
  # 期待する値は、テストの側の sha256sum で求める
  exp_file=""; exp_stdin=""; exp_str=""
  for t in "${files[@]}"; do
    h="$("$REAL_SHA256SUM" <"$t")"; exp_file="$exp_file${exp_file:+$'\n'}0 ${h%% *}"
  done
  exp_stdin="$exp_file"
  for t in "${strs[@]}"; do
    h="$(printf '%s' "$t" | "$REAL_SHA256SUM")"; exp_str="$exp_str${exp_str:+$'\n'}0 ${h%% *}"
  done
  # スタブ: OpenSSL 1.1・LibreSSL の書式(`(stdin)= <16 進>`)の openssl と、3 つの名前で同じ動きの失敗のスタブ 2 種
  mkdir -p -- "$d/ssl11" "$d/fail23" "$d/partial"
  cat >"$d/ssl11/openssl" <<EOF
#!/usr/bin/env bash
h="\$("$REAL_SHA256SUM")" || exit \$?
printf '(stdin)= %s\n' "\${h%% *}"
EOF
  for t in sha256sum shasum openssl; do
    printf '#!/usr/bin/env bash\ncat >/dev/null\nexit 23\n' >"$d/fail23/$t"
    printf '#!/usr/bin/env bash\ncat >/dev/null\nprintf %s\nexit 23\n' "'deadbeef  -\\n'" >"$d/partial/$t"
  done
  printf '#!/usr/bin/env bash\ncat >/dev/null\nprintf %s\nexit 23\n' "'SHA2-256(stdin)= deadbeef\\n'" >"$d/partial/openssl"
  chmod +x -- "$d/ssl11/openssl" "$d/fail23/"* "$d/partial/"*
  # この環境で動く形式(無いものは NOTE: の行で省く)
  for sc in sha256sum shasum openssl; do
    if n14_avail "$sc"; then fmts+=("$sc"); else echo "NOTE: N14 $sc が無い(か動かない)ため、SHA_CMD=$sc の確かめを省く"; fi
  done
  # 形式ごとに、3 関数が期待する 16 進を出し、終了値が 0
  for fmt in "${fmts[@]}" openssl-ssl11; do
    sc="$fmt"; pre=""; label="SHA_CMD=$fmt"
    if [ "$fmt" = openssl-ssl11 ]; then sc=openssl; pre="$d/ssl11:"; label="SHA_CMD=openssl(OpenSSL 1.1・LibreSSL の書式のスタブ)"; fi
    n14_run "$pre" "$sc" each "${files[@]}" -- "${strs[@]}"
    rc_is "$label: 呼び出しが最後まで動いた" 0
    ckeq "$label: sha256_file が 5 つのファイルで終了値 0 と期待する 16 進" "$(sed -n 's/^file //p' "$CASE_OUT")" "$exp_file"
    ckeq "$label: sha256_stdin が 5 つの入力で終了値 0 と期待する 16 進" "$(sed -n 's/^stdin //p' "$CASE_OUT")" "$exp_stdin"
    ckeq "$label: sha256_str が 4 つの文字列で終了値 0 と期待する 16 進" "$(sed -n 's/^str //p' "$CASE_OUT")" "$exp_str"
  done
  # 失敗の形: 無いファイルは、3 形式とも終了値が 0 でなく、標準出力が空
  for sc in "${fmts[@]}"; do
    n14_run "" "$sc" fail-file "$d/missing"
    got="$(cat "$CASE_OUT")"
    case "$got" in
      "rc=0 "*|"") ng "SHA_CMD=$sc: 無いファイルで終了値が 0 でなく、標準出力が空(実際: $(flat "$got"))" ;;
      "rc="*" h=[]") ok "SHA_CMD=$sc: 無いファイルで終了値が 0 でなく、標準出力が空" ;;
      *) ng "SHA_CMD=$sc: 無いファイルで終了値が 0 でなく、標準出力が空(実際: $(flat "$got"))" ;;
    esac
  done
  # ディレクトリは sha256sum だけで見る(shasum は空の入力として読み、終了値 0 で空の入力のハッシュを出す。製品は変えない)
  n14_run "" sha256sum fail-file "$d"
  got="$(cat "$CASE_OUT")"
  case "$got" in
    "rc=0 "*|"") ng "SHA_CMD=sha256sum: ディレクトリで終了値が 0 でなく、標準出力が空(実際: $(flat "$got"))" ;;
    "rc="*" h=[]") ok "SHA_CMD=sha256sum: ディレクトリで終了値が 0 でなく、標準出力が空" ;;
    *) ng "SHA_CMD=sha256sum: ディレクトリで終了値が 0 でなく、標準出力が空(実際: $(flat "$got"))" ;;
  esac
  # 道具の終了コードと出力をそのまま通す(何も出さずに 23 / 出してから 23)
  for sc in sha256sum shasum openssl; do
    n14_run "$d/fail23:" "$sc" fail-both "$d/abc"
    ckeq "SHA_CMD=$sc: 道具が何も出さずに 23 で終わると、終了値 23 で標準出力が空" \
      "$(cat "$CASE_OUT")" "file rc=23 h=[]"$'\n'"stdin rc=23 h=[]"
    n14_run "$d/partial:" "$sc" fail-both "$d/abc"
    ckeq "SHA_CMD=$sc: 道具が出してから 23 で終わると、終了値 23 で標準出力が deadbeef" \
      "$(cat "$CASE_OUT")" "file rc=23 h=[deadbeef]"$'\n'"stdin rc=23 h=[deadbeef]"
  done
  # ERR の罠が動く呼び方(SHA_CMD=sha256sum)
  n14_run "" sha256sum trap-file "$d/missing"
  ckeq "ERR の罠: 無いファイルを || なしで代入すると、終了値 20・ERROR [internal] の終了コードが順に 1 と 20・標準出力が空" \
    "$RC / $(n14_errs) / $(cat "$CASE_OUT")" "20 / 1 20 / "
  n14_run "$d/fail23:" sha256sum trap-env
  ckeq "ERR の罠: 23 で終わる道具の下の printf の引数(config_env_row の形)は、終了値 0・ERROR [internal] の終了コードが順に 23 と 20・後の行も出る" \
    "$RC / $(n14_errs) / $(cat "$CASE_OUT")" "0 / 23 20 / env$TAB"$'\n'"after"
  # 選び方: PATH を 1 つのフォルダに絞り、実体へのシンボリックリンクだけを置く
  for sc in shasum openssl; do
    real="$(command -v "$sc" 2>/dev/null || true)"
    if [ -z "$real" ]; then echo "NOTE: N14 $sc が無いため、PATH に $sc だけを置いた選び方の確かめを省く"; continue; fi
    mkdir -p -- "$d/only-$sc" && ln -sf -- "$real" "$d/only-$sc/$sc"
    n14_run "" sha256sum select "$d/only-$sc"
    ckeq "選び方: PATH に $sc だけなら SHA_CMD=$sc" "$(cat "$CASE_OUT")" "SHA_CMD=[$sc]"
  done
  mkdir -p -- "$d/only-none"
  n14_run "" sha256sum select "$d/only-none"
  ckeq "選び方: PATH にどれも無ければ SHA_CMD は空" "$(cat "$CASE_OUT")" "SHA_CMD=[]"
}

# ════════════════════════ 実行 ════════════════════════
want() { # $1=ケース ID → 0 なら実行する(--only の 1 文字は群の全体、それ以外は完全一致)
  local id
  [ -n "$ONLY" ] || return 0
  for id in ${ONLY//,/ }; do
    if id_matches "$id" "$1"; then return 0; fi
    case "$id" in L-?*) [ "$1" = L ] && return 0 ;; esac   # L-<記号> は変異 1 つ。case_L を呼ぶ(選ぶのは sel_mut)
  done
  return 1
}
if [ -n "$ONLY" ]; then
  for id in ${ONLY//,/ }; do
    hit=0
    for c in $ALL_CASES; do
      if [ "$id" = "$c" ] || { [ "${#id}" -eq 1 ] && [ "${c:0:1}" = "$id" ]; }; then hit=1; fi
    done
    case "$id" in L-?*) case " $MUT_IDS " in *" ${id#L-} "*) hit=1 ;; esac ;; esac
    [ "$hit" -eq 1 ] || { echo "ERROR: --only のケース ID が無い: $id" >&2; exit 1; }
  done
fi
START_SECONDS="$SECONDS"
for c in $ALL_CASES; do
  if want "$c"; then "case_$c"; fi
done

echo
echo
[ "${#RESULTS[@]}" -eq 0 ] || printf '%s\n' "${RESULTS[@]}"
if [ -n "$MUT_TABLE" ]; then
  echo
  echo "変異テスト(変異ごとに、写しを対象にした子プロセスで流すスイートで FAIL したケース):"
  printf '%s\n' "$MUT_TABLE"
fi
echo
echo "所要時間: $((SECONDS - START_SECONDS)) 秒"
echo "結果: PASS ${PASS} 件 / FAIL ${FAIL} 件"
[ "$FAIL" -eq 0 ]
