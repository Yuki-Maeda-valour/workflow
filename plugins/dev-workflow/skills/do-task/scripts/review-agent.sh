#!/usr/bin/env bash
# 外部 CLI をレビュアーとして起動する共有アダプタ(dev-workflow)。
# 仕様は ../references/external-runners.md。呼び出し側(skill)が設定を解決し、
# このスクリプトには引数で渡す(**このスクリプトは YAML を読まない**)。
#
# 信頼モデル(external-runners.md §1・design §7-2):
#   `.claude/project-profile.yml` は commit される共有ファイルであり、リポジトリ側が書ける値から
#   実行されるコマンドが変わってはならない。したがって
#     - 既定表のランナー名(--runner)は「選ぶだけ」で任意コマンドにならない
#     - **既定表のランナーには --command / --readonly-flag を指定できない**(usage エラー)。
#       任意コマンド文字列を検査して「読み取り専用である」と保証するのは原理的に困難なため、
#       上書き経路そのものを既定表ランナーから外している(差し替えは {model} のみ)
#     - 既定表に無いランナーは --command + --readonly-flag が必須。**その保証はユーザー責任**
#
# 使い方:
#   bash review-agent.sh --runner <名前> --prompt-file <パス> --cwd <ディレクトリ> [オプション]
#
# オプション:
#   --runner <名前>         ランナー名(既定表: cursor-agent / gemini / codex)
#   --command "<テンプレ>"  起動コマンド(空白区切り。{model} / {prompt} をプレースホルダとして使う)。
#                           **既定表に無いランナーでのみ指定でき、必須**(既定表ランナーに渡すと usage エラー)
#   --model <名前>          ランナーへ渡すモデル名(省略時はモデル指定フラグごと落とす)。
#                           実行記録の「モデル」の行は、渡したときはその名前、渡さないときはプローブの出力から読めた名前
#                           (読んだ所を添える。読めなければ「ランナー既定(未確認)」)。「CLI の版」の行もプローブの出力から読む
#                           (読む形は既定表。読んだ値は表示だけに使い、判定には使わない。external-runners.md §4・§7)
#   --readonly-flag "<語>"  読み取り専用フラグ。**既定表に無いランナーでのみ指定でき、必須**
#   --prompt-file <パス>    レビュー依頼プロンプト(必須)。出力形式(指摘 JSON)の指示はスクリプトが末尾に付ける
#                           (呼び出し側は不要。付与ブロックのバイト数も prompt-too-large の上限判定に含まれる)
#   --target <パス>         レビュー対象(繰り返し可。プロンプト末尾・出力形式の指示の前に付記しログに残す)
#   --cwd <ディレクトリ>    ランナーの実行ディレクトリ。**必須**(--dry-run を除く)。機密ガードの一時ツリーを渡す
#                           (external-runners.md §9-1)。空・未指定は usage(2)で、ログを作る前に止まる。
#   --probe-timeout <秒>    疎通プローブのタイムアウト(既定 60。0 は不可)
#   --run-timeout <秒>      本実行のタイムアウト(既定 600。0 は不可)
#   --log-file <パス>       ログ出力先(既定 .claude/reviews/reviewer-<runner>-iter<N>.md。起動時の cwd の下)。既にエントリが在るパスは usage
#                           (語彙的に正規化したパスで見る)。既定名は、その番号の名前にエントリ(FIFO・symlink を含む)が在れば次の番号へ進む。
#                           ログのパス・置き場に関わる usage の失敗(置き場が symlink・差し替え・作れない・書けない・名前に既に
#                           エントリが在る)は、どれも stderr の ERROR [usage] の行に「既定のログ置き場」か「--log-file の置き場」の語を含む。
#                           置き場は物理パスで固定してから開く: 起動時の pwd -P を基点に、その下の階層(既定名なら .claude と
#                           .claude/reviews。明示なら語彙的に正規化した置き場のうち、浅い順に最初に基点と物理的に一致した接頭辞より
#                           後ろ)を階層ごとに symlink を拒み、cd -P の後の pwd -P の照合で固定し、その中で相対名で開く。経路が
#                           symlink か差し替えられていれば usage(2)で止まり、ランナーは起動しない。基点の外の --log-file は
#                           信頼して mkdir -p で作る。相対の --log-file は起動時の cwd の下と読む(plain.md・./x.md は起動時の
#                           cwd の直下、../x.md はその親)。
#                           ログは作るときに 1 回だけ開き(noclobber)、以後の書き込みはすべてその fd に行う
#                           (開いたものが通常ファイルでなければ usage)。開いたら stderr に "NOTE: ログ: <パス>" を出す
#                           (基点の中なら固定した物理パス、基点の外なら語彙的に正規化した絶対パス)。
#                           ログを開く前の失敗(使い方の誤り・初期化より前の失敗)はログに書かず、stderr だけに出す
#   --dry-run               静的検査(プロンプトの大きさの判定を含む)のみ行い、解決したコマンドを表示して終了(起動しない)
#
# 出力契約:
#   exit 0  stdout = 指摘 JSON(既存スキーマへ正規化済み)
#           jq も python3 も無い環境に限り stdout = 生出力・stderr に normalized:false
#   exit>0  stderr に "ERROR [理由コード] 説明"
#   stderr には診断用の "NOTE:" 行も出る(ログを開いたら "NOTE: ログ: <パス>" — 基点の中なら固定した物理パス、
#   基点の外なら語彙的に正規化した絶対パス。記録のパスはここから取る。
#   走行中にログのパスが差し替えられたら "NOTE: ログのパスが走行中に差し替えられた: <パス>…")
#
# 終了コード: 2=usage 3=not-found 4=self-host 5=no-readonly 6=probe-failed
#             7=probe-timeout 8=run-failed 9=run-timeout 10=parse-failed
#             12=prompt-too-large 20=internal 128+N=aborted(シグナル N で中止。走行中の外部ランナーのプロセスグループと
#             直接の子プロセスに終了のシグナルを送る。止まったことは確かめない)
#
# 空文字の扱い: --model "" / --target "" / --cwd "" / --log-file "" は「省略」として扱う
#               (--cwd は必須なので、空は usage(2)になる)。
#               --runner / --prompt-file、既定表に無いランナーの --command が空・未指定なら usage(2)。
#               既定表に無いランナーで --readonly-flag が空・未指定なら no-readonly(5)。
#
# 副作用: ログファイルの書き出しのみ(冪等)。ランナーは読み取り専用フラグを付けた形でのみ起動する。
#         ただし「そのフラグで本当に書き込まない」ことはランナー側の実装への信頼であり、
#         このスクリプトが保証できるものではない(保証範囲は external-runners.md §3 の表)。
#         機構として封じるため --cwd に使い捨ての一時ツリーを必ず渡す(同 §9)。
# --- end usage ---
# POSIX モード(環境の POSIXLY_CORRECT・bash --posix)では、特殊組み込み(exec・:)のリダイレクトの失敗で、
# if の中でも非対話シェルが終わる。ログを開けないときに止まり方を選べるように、bash の既定の意味で動かす。
# bash は `set +o posix` で環境の `POSIXLY_CORRECT` を外すので、外部 CLI と子プロセスのコマンドにもこの変数は渡らない
set +o posix
set -eEuo pipefail
# export された CDPATH があると、素の `cd` が行き先を stdout へ出す(パスの正規化が 2 行に化け、
# stdout は指摘 JSON / 生出力だけ、という出力契約も崩れる)。このスクリプトの `cd` はすべて明示パスなので要らない
unset CDPATH

RUNNER=""
COMMAND_TMPL=""
MODEL=""
READONLY_FLAG_ARG=""
READONLY_FLAG=""
PROMPT_FILE=""
CWD=""
LOG_FILE=""
PROBE_TIMEOUT=60
RUN_TIMEOUT=600
HELP_TIMEOUT=20        # ヘルプ検査は短く抑える(合計滞在時間を Bash 上限に近づけないため)
KILL_GRACE=5           # TERM → KILL の猶予(3 経路で共通)
MAX_PROMPT_BYTES=100000  # argv 1 個の上限(Linux の MAX_ARG_STRLEN 128KiB)に対する安全側の閾値
DRY_RUN=0
TARGETS=()
CMD=()
RO_TOKENS=()

# スキーマ指示(出力形式の固定ブロック)。本実行のプロンプト末尾に必ず 1 回付与する(呼び出し側は付けない)。
# 文面は ../references/review-protocol.md「指摘 JSON 形式」とその「制約:」行の写し
# (同期義務は ../references/external-runners.md §6。selftest が集合一致を照合する)。
# 定義形式(クォート付き heredoc・両端の行)は selftest が両端アンカーで本文を抽出するため変えない。
SCHEMA_BLOCK="$(cat <<'SCHEMA_EOF'
## 出力形式(review-agent.sh が付与)
返答は次の形の JSON だけを返す(前後に説明文を置かない。```json フェンスは可)。例:
{"verdict":"CHANGES_REQUESTED","issues":[{"file":"src/example.ts","line":42,"category":"契約整合","severity":"major","description":"戻り値の型が呼び出し元の期待と一致しない","suggestion":"呼び出し元に合わせて型を修正する"}]}
制約: verdict は APPROVED / CHANGES_REQUESTED のいずれか。severity は blocker / major / minor のいずれか。category は「機能保全」「契約整合」「タスク充足」「テスト妥当性」「規約」「セキュリティ / 機密」の 6 つのいずれか(review-protocol.md の観点名。セキュリティと機密で 1 つの category)。line は行番号(不明なら 0)。指摘が無ければ {"verdict":"APPROVED","issues":[]} を返す。
SCHEMA_EOF
)"

TMP_DIR=""
cleanup() { if [ -n "$TMP_DIR" ]; then rm -rf "$TMP_DIR"; fi; }
# 元の stdout / stderr を退避する。中止ハンドラは `run_timeout … >"$RAW_OUT" 2>"$RAW_ERR"` の
# リダイレクトが効いたまま走るので、素の `>&2` では ERROR 行が消える一時ファイルへ行ってしまう
# (implement-agent.sh と同じ形)。ERR trap も同じ理由で fd 8 に書く(呼び出しの形によらず、
# stderr を一時ファイルへ向けている間に発火しても、元の stderr に残すため)
exec 9>&1 8>&2
# ログの fd(7)を開いたか。開く前は、ログに何も書かない。判定は fd の有無ではなくこのフラグで行う
# (呼び出し側から継承した fd 7 や、環境の同名の変数に当たらないように)。
# LOG_SWAP_NOTED は、走行中の差し替えの NOTE を 1 回だけ出すため。
# LOG_EF_OK は、この環境で /dev/fd/7 の -ef が使えるか(ログを開いた直後に確かめ、使えれば 1 にする)。
# LOG_SWAP_PY は、走行中の差し替えの比べ直しに使う python3。起動時に 1 回だけ決め、以後の PATH や cwd の変化に
# 左右されない。中止の処理は cd "$CWD" の下でも走るので、絶対パスでなければ(関数・PATH の相対の要素など)空にする
LOG_FD_OPEN=0
LOG_SWAP_NOTED=0
LOG_EF_OK=0
LOG_SWAP_PY="$(command -v python3 2>/dev/null || true)"
case "$LOG_SWAP_PY" in /*) : ;; *) LOG_SWAP_PY="" ;; esac
CHILD_PID=""    # 走行中の外部ランナー(またはその timeout ラッパ)の PID
RAW_OUT=""      # 中止時に「得られた分の生出力」を残すために先に宣言しておく
PROBE_OUT=""    # 同上(プローブ中の中止では RAW_OUT がまだ空)
PROBE_ERR=""    # プローブの標準エラー。モデル名と CLI の版を読む所(log_model_info)が、中止・失敗の処理からも見る
MODEL_INFO_LOGGED=0  # 実行記録の「モデル」「CLI の版」の行を書いたか(1 回だけ書く)

trap cleanup EXIT

# ログへの書き込みは、作るときに 1 回だけ開いた fd 7 に行う(パスで開き直さない)。置き場は外部の書き込み範囲の
# 中にあるので、走行中にパスを symlink・ハードリンク・FIFO に差し替えられても、外のファイルへ書かず、待たない
log_line() {
  if [ "$LOG_FD_OPEN" -eq 1 ]; then printf '%s\n' "$1" >&7; fi
}

log_block() { # $1=見出し $2=本文ファイル
  if [ "$LOG_FD_OPEN" -eq 1 ]; then
    {
      printf '\n### %s\n\n```\n' "$1"
      cat "$2" 2>/dev/null || true
      printf '\n```\n'
    } >&7
  fi
}

# ログのパスが、開いたログ(fd 7)と同じファイルを指しているか。同じなら 0。
# ログは通常ファイルとして作るので、パスが symlink なら差し替え(/dev/fd/7 を指す symlink は -ef が真になるため先に見る)。
# 次に -ef で比べる。-ef が使える環境(LOG_EF_OK=1。Linux)では、それで決める。macOS は /dev/fd/7 を調べた
# デバイス番号が開いたファイルと違い、-ef がいつも偽になるので、起動時に決めた python3 で、fd 7 の fstat と
# パスの stat の (デバイス番号, i ノード番号) を比べ直す。-I -S で起動し、PYTHON* の環境変数・利用者の site・cwd・
# site-packages(.pth を含む)を読まない。python3 が無い・比べ直せない(パスが無い・読めないなど)ときは 1(差し替えとみなす。見落とさない側)。
# 比べ直しは何も出さず、stdin を待たない
log_path_same() {
  if [ -L "$LOG_FILE" ]; then return 1; fi
  if [ /dev/fd/7 -ef "$LOG_FILE" ]; then return 0; fi
  if [ "$LOG_EF_OK" -eq 1 ]; then return 1; fi
  if [ -z "$LOG_SWAP_PY" ]; then return 1; fi
  "$LOG_SWAP_PY" -I -S -c 'import os, sys
a = os.fstat(7)
b = os.stat(sys.argv[1])
sys.exit(0 if (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino) else 1)' "$LOG_FILE" </dev/null >/dev/null 2>&1
}

# 走行中の差し替えを知らせる。ログに結果を書く前ごとに呼ぶ(NOTE は失敗を意味せず、終了コード・結果に影響しない)。
# 中止・想定外の失敗の処理は、本実行・プローブの `2>` のリダイレクトが効いたまま走るので、
# 元の stderr(fd 8)に書く(`>&2` は一時ファイルへ行って消える)
note_log_swap() {
  if [ "$LOG_FD_OPEN" -eq 1 ] && [ "$LOG_SWAP_NOTED" -eq 0 ]; then
    if ! log_path_same; then
      echo "NOTE: ログのパスが走行中に差し替えられた: $LOG_FILE(このスクリプトは開いたファイルに書き続けた。パスの中身はこの実行のログとは限らない)" >&8
      LOG_SWAP_NOTED=1
    fi
  fi
}

# 表示用の値を無害化する(diff-snapshot.sh の sanitize・cut200・disp_val と同じ扱い)。UTF-8 の C1(C2 80〜C2 9F)は
# 2 バイトで 1 個の ?、C0・DEL は 1 個の ? に置き換え、200 文字で切る(文字の途中では切らない)。
# 外部コマンドを使わない(制限した PATH でも、中止・想定外の失敗の処理の中でも、失敗しないようにする)
DISP=""
disp_val() { # $1=値 → DISP
  local LC_ALL=C s="$1" i=0 n=0 b len
  s="${s//$'\xc2'[$'\x80'-$'\x9f']/?}"
  s="${s//[[:cntrl:]]/?}"
  DISP="$s"
  while [ "$i" -lt "${#s}" ]; do
    if [ "$n" -ge 200 ]; then DISP="${s:0:i}"; return 0; fi
    b="${s:i:1}"
    case "$b" in
      [$'\xc2'-$'\xdf']) len=2 ;;
      [$'\xe0'-$'\xef']) len=3 ;;
      [$'\xf0'-$'\xf4']) len=4 ;;
      *) len=1 ;;                    # ASCII と、単独で現れた継続バイトは 1 文字として数える
    esac
    i=$((i + len))
    n=$((n + 1))
  done
}

# プローブの出力から値を 1 つ読む(external-runners.md §4 の「プローブの出力から読む形」)。
# 標準エラー → 標準出力の順に、それぞれ先頭 200 行を見て、最初に形(拡張正規表現)に合った行の 1 つ目の括弧を取る。
# 読んだ値は実行記録の表示だけに使い、判定には使わない。表示する前に disp_val で無害化する。
# $1=形(空なら読まない)→ PR_VAL(表示用の値。読めなければ空)・PR_SRC(読んだ所)
PR_VAL=""; PR_SRC=""
probe_read() {
  local LC_ALL=C re="$1" f label line n
  PR_VAL=""; PR_SRC=""
  [ -n "$re" ] || return 0
  for label in 標準エラー 標準出力; do
    if [ "$label" = 標準エラー ]; then f="$PROBE_ERR"; else f="$PROBE_OUT"; fi
    if [ -z "$f" ] || [ ! -f "$f" ] || [ ! -r "$f" ]; then continue; fi
    n=0
    while [ "$n" -lt 200 ]; do
      line=""
      IFS= read -r line || [ -n "$line" ] || break
      n=$((n + 1))
      if [[ $line =~ $re ]]; then
        disp_val "${BASH_REMATCH[1]}"
        PR_VAL="$DISP"; PR_SRC="プローブの$label"
        return 0
      fi
    done <"$f" || true
  done
  return 0
}

# 実行記録に「モデル」と「CLI の版」の行を 1 回だけ書く(プローブの直後。プローブの前に終わるときは、結果の行の前)。
# モデルは、--model を渡したときはその名前、渡さないときはプローブの出力から読めた名前(読んだ所を添える)、
# 読めなければ「ランナー既定(未確認)」。CLI の版は、読めれば読んだ所を添え、読めなければ「未確認」
log_model_info() {
  if [ "$LOG_FD_OPEN" -ne 1 ] || [ "$MODEL_INFO_LOGGED" -eq 1 ]; then return 0; fi
  MODEL_INFO_LOGGED=1
  if [ -n "$MODEL" ]; then
    mi_model="$MODEL(--model で指定)"
  else
    probe_read "$(default_probe_model_re "$RUNNER")"
    if [ -n "$PR_VAL" ]; then mi_model="$PR_VAL(ランナー既定。${PR_SRC}から読んだ)"; else mi_model="ランナー既定(未確認)"; fi
  fi
  probe_read "$(default_probe_version_re "$RUNNER")"
  if [ -n "$PR_VAL" ]; then mi_version="$PR_VAL(${PR_SRC}から読んだ)"; else mi_version="未確認"; fi
  log_line "- モデル: $mi_model"
  log_line "- CLI の版: $mi_version"
}

die() { # $1=終了コード $2=理由コード 残り=説明
  code="$1"; reason="$2"; shift 2
  note_log_swap
  log_model_info
  log_line ""
  log_line "**結果**: ERROR [$reason] $*"
  echo "ERROR [$reason] $*" >&2
  trap - ERR
  exit "$code"
}

# 想定外の失敗(ERR)。元の stderr(fd 8)に出し、ログを開いた後ならログにも結果行を書く。
# 中止と同じく、得られた分の生出力をログの節に残す(stdout には出さない。節 → 結果行の順)
on_err() { # $1=終了コード $2=行番号
  oe_code="$1"; oe_line="$2"
  # サブシェル(コマンド置換など)の中では何も出さずに、受け取った終了コードで抜ける。
  # 置換の終了コードが親へ伝わる形では、親の ERR が同じ行で 1 回だけ報告する
  if [ "$BASH_SUBSHELL" -ne 0 ]; then exit "$oe_code"; fi
  trap - ERR
  # ハンドラの中でも set -e が効くので、以後は失敗しても止まらないように守る
  if [ -n "$CHILD_PID" ]; then kill_tree "$CHILD_PID" || true; CHILD_PID=""; fi
  echo "ERROR [internal] 予期しない失敗(終了コード $oe_code・行 $oe_line)" >&8 || true
  # ログへの書き込み(照合・節・結果行)は、LOG_FD_OPEN が 1 のときだけ行われる
  note_log_swap || true
  log_model_info || true
  if [ -n "$PROBE_OUT" ] && [ -s "$PROBE_OUT" ]; then
    log_block "プローブ生出力(想定外の失敗の時点まで)" "$PROBE_OUT" || true
  fi
  if [ -n "$RAW_OUT" ] && [ -s "$RAW_OUT" ]; then
    log_block "生出力(想定外の失敗の時点まで)" "$RAW_OUT" || true
  fi
  log_line "" || true
  log_line "**結果**: ERROR [internal] 予期しない失敗(終了コード $oe_code・行 $oe_line)" || true
  exit 20   # EXIT trap が一時領域を後始末する
}
trap 'on_err "$?" "$LINENO"' ERR

# ヘッダのコメント全体を使い方として出す(番兵で範囲が自動追従する)
usage() { sed -n '2,/^# --- end usage ---$/p' "$0" | sed '$d' >&2; }

need_val() { # $1=オプション名 $2=残り引数の個数(値そのものは空文字も許す。必須性は個別に検査する)
  if [ "$2" -lt 2 ]; then
    echo "ERROR [usage] $1 に値が必要です" >&2
    usage
    trap - ERR
    exit 2
  fi
}

while [ $# -gt 0 ]; do
  case "$1" in
    --runner) need_val "$1" "$#"; RUNNER="$2"; shift 2 ;;
    --command) need_val "$1" "$#"; COMMAND_TMPL="$2"; shift 2 ;;
    --model) need_val "$1" "$#"; MODEL="$2"; shift 2 ;;
    --readonly-flag) need_val "$1" "$#"; READONLY_FLAG_ARG="$2"; shift 2 ;;
    --prompt-file) need_val "$1" "$#"; PROMPT_FILE="$2"; shift 2 ;;
    --target) need_val "$1" "$#"; if [ -n "$2" ]; then TARGETS[${#TARGETS[@]}]="$2"; fi; shift 2 ;;
    --cwd) need_val "$1" "$#"; CWD="$2"; shift 2 ;;
    --probe-timeout) need_val "$1" "$#"; PROBE_TIMEOUT="$2"; shift 2 ;;
    --run-timeout) need_val "$1" "$#"; RUN_TIMEOUT="$2"; shift 2 ;;
    --log-file) need_val "$1" "$#"; LOG_FILE="$2"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "ERROR [usage] 不明な引数: $1" >&2; usage; trap - ERR; exit 2 ;;
  esac
done

fail_usage() { echo "ERROR [usage] $*" >&2; trap - ERR; exit 2; }

[ -n "$RUNNER" ] || fail_usage "--runner が必要です"
case "$RUNNER" in
  *[!A-Za-z0-9._-]*|"") fail_usage "--runner は英数字・ドット・ハイフン・アンダースコアのみ: '$RUNNER'" ;;
esac
# モデル名は profile(リポジトリが書ける)由来になりうる。フラグへ化けない形だけを受け付ける
if [ -n "$MODEL" ]; then
  case "$MODEL" in
    -*) fail_usage "--model に '-' で始まる値は使えない(フラグへの化けを防ぐ): '$MODEL'" ;;
    *[!A-Za-z0-9._:@/+-]*) fail_usage "--model に使える文字は英数字と . _ : @ / + - のみ: '$MODEL'" ;;
  esac
fi
[ -n "$PROMPT_FILE" ] || fail_usage "--prompt-file が必要です"
[ -f "$PROMPT_FILE" ] || fail_usage "プロンプトファイルが無い: $PROMPT_FILE"
if [ -n "$CWD" ] && [ ! -d "$CWD" ]; then fail_usage "--cwd が存在しない: $CWD"; fi
# `[ -d ]` は通るが中に入れない場所は、親シェルの cd が失敗して internal(不具合扱い)に化ける。
# 引数の誤りとして usage で返す(implement-agent.sh と同じ)
if [ -n "$CWD" ] && [ ! -x "$CWD" ]; then fail_usage "--cwd に検索(実行)権限が無くて移動できない: $CWD"; fi
# レビュー経路は一時ツリーで起動する(external-runners.md §5・§9-1)。**省略時の実リポジトリ
# 直下起動を認めない**という契約を機構として強制する。ログを作るより前に止める(usage エラーで
# ログ置き場にファイルを残さない)。--dry-run は起動しないので不要。--cwd "" は省略と同じ扱い
if [ -z "$CWD" ] && [ "$DRY_RUN" -eq 0 ]; then
  fail_usage "--cwd が必要です(レビュー経路は一時ツリーで起動する。external-runners.md §9-1 の手順で作る)"
fi
# 0 は GNU timeout では「無制限」、フォールバックでは「即 kill」で意味が反転するため受け付けない
case "$PROBE_TIMEOUT" in ''|*[!0-9]*) fail_usage "--probe-timeout は正の秒数" ;; esac
case "$RUN_TIMEOUT" in ''|*[!0-9]*) fail_usage "--run-timeout は正の秒数" ;; esac
[ "$PROBE_TIMEOUT" -gt 0 ] || fail_usage "--probe-timeout に 0 は指定できない(無制限/即 kill で意味が反転する)"
[ "$RUN_TIMEOUT" -gt 0 ] || fail_usage "--run-timeout に 0 は指定できない(無制限/即 kill で意味が反転する)"
# 明示した `--log-file` は、既にエントリが在れば書かない。
# 呼び出し側がタスク名と反復番号で名前を決めると、前の反復の外部ランナーが、その名前に外のファイルを指す
# symlink やハードリンク・FIFO を先に置けるため(置き場は外部の書き込み範囲の中にある)。
# FIFO は開くと待ち続けるので、開く前にここで止める(既定表と `--readonly-flag` の検査より前に、使い方の誤りとして返す)。
# 見るのは語彙的に正規化したパス(置き場 = dirname は、相対なら起動時の pwd -P の下と読み、`.` と空の階層を捨て、
# `..` は 1 つ前の階層と相殺する。相殺する相手が無い `..` は捨てる)。ログの初期化も、この置き場と名前を使う
lex_norm() { # $1=絶対パス → LEX
  ln_rem="${1#/}"; ln_out=()
  while [ -n "$ln_rem" ]; do
    ln_seg="${ln_rem%%/*}"
    if [ "$ln_seg" = "$ln_rem" ]; then ln_rem=""; else ln_rem="${ln_rem#*/}"; fi
    case "$ln_seg" in
      ""|.) : ;;
      ..) if [ "${#ln_out[@]}" -gt 0 ]; then unset "ln_out[$((${#ln_out[@]} - 1))]"; ln_out=(${ln_out[@]+"${ln_out[@]}"}); fi ;;
      *) ln_out[${#ln_out[@]}]="$ln_seg" ;;
    esac
  done
  LEX=""
  for ln_seg in ${ln_out[@]+"${ln_out[@]}"}; do LEX="$LEX/$ln_seg"; done
  [ -n "$LEX" ] || LEX="/"
}
PHYS_PWD="$(pwd -P)"
LOG_DIR=""; LOG_NAME=""; LOG_NORM=""
if [ -n "$LOG_FILE" ]; then
  LOG_DIR="$(dirname "$LOG_FILE")"
  LOG_NAME="$(basename "$LOG_FILE")"
  case "$LOG_DIR" in /*) : ;; *) LOG_DIR="$PHYS_PWD/$LOG_DIR" ;; esac
  lex_norm "$LOG_DIR"; LOG_DIR="$LEX"
  LOG_NORM="${LOG_DIR%/}/$LOG_NAME"
  if [ -e "$LOG_NORM" ] || [ -L "$LOG_NORM" ]; then
    fail_usage "--log-file のパスに既にエントリが在る: $LOG_NORM(--log-file の置き場 '$LOG_DIR' に同じ名前が先に置かれている。上書きしない。symlink やハードリンクを経由して外のファイルへ書かないため。別の名前を渡す)"
  fi
fi

# ── 既定表(信頼の基点。ここに無いランナーは --command + --readonly-flag が必須)──
# 出典と確認日は ../references/external-runners.md の表に記載する。
default_command() {
  case "$1" in
    cursor-agent) printf '%s' 'cursor-agent --mode ask --trust --model {model} -p --output-format json' ;;
    gemini)       printf '%s' 'gemini --approval-mode plan -m {model} -o json --prompt={prompt}' ;;
    codex)        printf '%s' 'codex exec --sandbox read-only -m {model}' ;;
    *) return 1 ;;
  esac
}

default_readonly_flag() { # 「フラグ 値」のトークン列
  case "$1" in
    cursor-agent) printf '%s' '--mode ask' ;;
    gemini)       printf '%s' '--approval-mode plan' ;;
    codex)        printf '%s' '--sandbox read-only' ;;
    *) return 1 ;;
  esac
}

# 「プローブの出力から読む形」の列(拡張正規表現。1 つ目の括弧が値)。モデル名と CLI の版を、実行記録の表示のためだけに読む
# (判定には使わない)。形を持たないランナー(既定表に無いランナーを含む)は何も出さず、記録は「未確認」になる。
# **../references/external-runners.md §4 の表と二重管理になる。どちらかを変えたら必ず両方を直す**(selftest が照合する)
default_probe_model_re() {
  case "$1" in
    codex)        printf '%s' '^model: ([^[:space:]]+)' ;;
    *) : ;;
  esac
}

default_probe_version_re() {
  case "$1" in
    codex)        printf '%s' '^OpenAI Codex v([0-9][0-9A-Za-z.+-]*)' ;;
    *) : ;;
  esac
}

KNOWN=0
if default_command "$RUNNER" >/dev/null 2>&1; then KNOWN=1; fi

# ── 信頼モデルの適用(引数の受理条件)──
if [ "$KNOWN" -eq 1 ]; then
  # 既定表のランナーは既定コマンド・既定フラグをそのまま使う(差し替えは {model} のみ)。
  # 任意コマンド文字列の読み取り専用性を検査で保証するのは原理的に困難なため、上書き経路を持たない
  if [ -n "$COMMAND_TMPL" ]; then
    fail_usage "既定表のランナー '$RUNNER' には --command を指定できない(既定コマンドを使う。独自コマンドが要るなら既定表に無いランナー名を付けて --command + --readonly-flag で渡す)"
  fi
  if [ -n "$READONLY_FLAG_ARG" ]; then
    fail_usage "既定表のランナー '$RUNNER' には --readonly-flag を指定できない(既定値 '$(default_readonly_flag "$RUNNER")' を使う)"
  fi
  READONLY_FLAG="$(default_readonly_flag "$RUNNER")"
  TMPL="$(default_command "$RUNNER")"
  CMD_SOURCE="既定表"
else
  [ -n "$COMMAND_TMPL" ] || fail_usage "ランナー '$RUNNER' は既定表に無い。--command で起動コマンドを渡す(external-runners.md 参照)"
  [ -n "$READONLY_FLAG_ARG" ] || die 5 no-readonly "既定表に無いランナー '$RUNNER' では --readonly-flag が必須(読み取り専用を確立できないランナーは起動しない)"
  READONLY_FLAG="$READONLY_FLAG_ARG"
  TMPL="$COMMAND_TMPL"
  CMD_SOURCE="上書き(--command)"
fi
read -r -a RO_TOKENS <<<"$READONLY_FLAG"
[ "${#RO_TOKENS[@]}" -gt 0 ] || die 5 no-readonly "読み取り専用フラグが空"

# ホスト自身の CLI(design §5-5: 自ホストと同じ CLI をランナーとして起動しない)
# ベストエフォート判定。誤判定するときは DEV_WORKFLOW_HOST_CLI で上書きする。
host_cli() {
  if [ -n "${DEV_WORKFLOW_HOST_CLI:-}" ]; then printf '%s' "$DEV_WORKFLOW_HOST_CLI"; return 0; fi
  if [ -n "${CLAUDECODE:-}" ]; then printf '%s' 'claude'; return 0; fi
  if [ -n "${CODEX_SANDBOX:-}" ]; then printf '%s' 'codex'; return 0; fi
  if [ -n "${CURSOR_AGENT:-}" ]; then printf '%s' 'cursor-agent'; return 0; fi
  printf '%s' ''
}

TIMEOUT_BIN=""
if command -v timeout >/dev/null 2>&1 && timeout -k 1 1 true >/dev/null 2>&1; then
  TIMEOUT_BIN="timeout"
elif command -v gtimeout >/dev/null 2>&1 && gtimeout -k 1 1 true >/dev/null 2>&1; then
  TIMEOUT_BIN="gtimeout"
fi
kill_tree() { # $1=pid。TERM → KILL_GRACE 秒 → KILL(timeout -k と同じ振る舞い)
  # フォールバック経路では monitor モードで起動するため pid == プロセスグループ ID。
  # いずれかが空振りしても、グループ・直接の子プロセス・本体のどれかに届くように 3 方向へ送る(送信の失敗は無視し、
  # 止まったことは確かめない。setsid などでグループを抜けた子孫には届かない)
  kt_pid="$1"
  kill -TERM "-$kt_pid" 2>/dev/null || true
  pkill -TERM -P "$kt_pid" 2>/dev/null || true
  kill -TERM "$kt_pid" 2>/dev/null || true
  sleep "$KILL_GRACE"
  kill -KILL "-$kt_pid" 2>/dev/null || true
  pkill -KILL -P "$kt_pid" 2>/dev/null || true
  kill -KILL "$kt_pid" 2>/dev/null || true
}

# タイムアウト付き実行(3 経路すべて「TERM → KILL_GRACE 秒 → KILL」で統一)。124=タイムアウト
run_timeout() { # $1=秒 残り=コマンド
  rt_secs="$1"; shift
  rt_start="$(date +%s)"
  if [ -n "$TIMEOUT_BIN" ]; then
    rt_rc=0
    # **前景で待たずに背景 + wait にする**。前景実行だと bash はシグナルの trap を
    # 子プロセスの終了後にしか走らせず、子プロセスを道連れにできない(implement-agent.sh と同じ形)。
    # 退避した 8/9 とログの fd 7 は子プロセスへ渡さない(外部ランナーに余計な fd を継承させない。
    # ログの fd を渡すと、外部ランナーがログに偽の行を書ける)
    "$TIMEOUT_BIN" -k "$KILL_GRACE" "$rt_secs" "$@" 7>&- 8>&- 9>&- &
    CHILD_PID=$!
    wait "$CHILD_PID" || rt_rc=$?
    CHILD_PID=""
    # TERM を無視するプロセスは -k の KILL で落ちるため 137/143 で返る。
    # 経過時間が指定秒を超えていればタイムアウト(124)に正規化する
    case "$rt_rc" in
      137|143)
        if [ "$(( $(date +%s) - rt_start ))" -ge "$rt_secs" ]; then rt_rc=124; fi
        ;;
    esac
    return "$rt_rc"
  fi
  # monitor モードで起動すると、そのジョブが独立したプロセスグループのリーダーになる
  # (pgid == pid)。これでタイムアウト時にグループごと止められる
  set -m 2>/dev/null || true
  "$@" 7>&- 8>&- 9>&- &
  rt_pid=$!
  CHILD_PID="$rt_pid"   # 中止ハンドラが道連れにできるよう、この経路でも掴む
  set +m 2>/dev/null || true
  rt_waited=0
  while kill -0 "$rt_pid" 2>/dev/null; do
    if [ "$rt_waited" -ge "$rt_secs" ]; then
      kill_tree "$rt_pid"
      wait "$rt_pid" 2>/dev/null || true
      CHILD_PID=""
      return 124
    fi
    sleep 1
    rt_waited=$((rt_waited + 1))
  done
  rt_rc=0
  wait "$rt_pid" || rt_rc=$?
  CHILD_PID=""
  return "$rt_rc"
}

build_cmd() { # $1=プロンプト本文 → 配列 CMD を組む
  bc_prompt="$1"
  CMD=()
  bc_placed=0
  read -r -a bc_words <<<"$TMPL"
  for w in ${bc_words[@]+"${bc_words[@]}"}; do
    case "$w" in
      '{model}')
        if [ -n "$MODEL" ]; then
          CMD[${#CMD[@]}]="$MODEL"
        else
          bc_n=${#CMD[@]}
          if [ "$bc_n" -gt 0 ]; then
            bc_last="${CMD[$((bc_n - 1))]}"
            case "$bc_last" in
              -*) unset "CMD[$((bc_n - 1))]"; CMD=(${CMD[@]+"${CMD[@]}"}) ;;
            esac
          fi
        fi
        ;;
      # Gemini のように option と値を等号で結ぶ完全一致のプレースホルダも、本文を 1 argv にする。
      # 任意トークン内の置換はしない(テンプレートを一般的な文字列展開器にしない)。
      '--prompt={prompt}') CMD[${#CMD[@]}]="--prompt=$bc_prompt"; bc_placed=1 ;;
      '-p={prompt}') CMD[${#CMD[@]}]="-p=$bc_prompt"; bc_placed=1 ;;
      '{prompt}') CMD[${#CMD[@]}]="$bc_prompt"; bc_placed=1 ;;
      *) CMD[${#CMD[@]}]="$w" ;;
    esac
  done
  if [ "$bc_placed" -ne 1 ]; then
    # `{prompt}` を持たないテンプレでは末尾に足す。**`-` で始まるプロンプトは
    # オプションと誤認される**(実測: codex は `error: unexpected argument '- '` で拒否し、
    # `tip: to pass '- ' as a value, use '-- - '` と案内する)。箇条書き・frontmatter で
    # 始まる依頼文が通らなくなるので、その形のときだけ `--` を挟む。
    case "$bc_prompt" in
      -*) CMD[${#CMD[@]}]="--" ;;
    esac
    CMD[${#CMD[@]}]="$bc_prompt"
  fi
}

quote_cmd() { # 表示・ログ用(実行には使わない)
  qc_out=""
  for a in ${CMD[@]+"${CMD[@]}"}; do
    case "$a" in
      *[[:space:]]*) qc_out="$qc_out \"$(printf '%s' "$a" | cut -c1-60)…\"" ;;
      *) qc_out="$qc_out $a" ;;
    esac
  done
  printf '%s' "${qc_out# }"
}

# 読み取り専用フラグが argv トークン列として実在するか(表示用文字列の部分一致に頼らない)
readonly_in_argv() {
  ri_n=${#CMD[@]}
  ri_m=${#RO_TOKENS[@]}
  ri_i=0
  while [ $((ri_i + ri_m)) -le "$ri_n" ]; do
    ri_j=0
    ri_hit=1
    while [ "$ri_j" -lt "$ri_m" ]; do
      if [ "${CMD[$((ri_i + ri_j))]}" != "${RO_TOKENS[$ri_j]}" ]; then ri_hit=0; break; fi
      ri_j=$((ri_j + 1))
    done
    if [ "$ri_hit" -eq 1 ]; then return 0; fi
    ri_i=$((ri_i + 1))
  done
  if [ "$ri_m" -eq 2 ]; then
    ri_joined="${RO_TOKENS[0]}=${RO_TOKENS[1]}"
    for a in ${CMD[@]+"${CMD[@]}"}; do
      if [ "$a" = "$ri_joined" ]; then return 0; fi
    done
  fi
  return 1
}

# 実効の実行ファイル名(env / npx などのラッパーを 1 段はがす。ベストエフォート)
effective_bin() {
  eb_i=0
  eb_n=${#CMD[@]}
  while [ "$eb_i" -lt "$eb_n" ]; do
    eb_tok="${CMD[$eb_i]}"
    case "$eb_tok" in
      -*) eb_i=$((eb_i + 1)); continue ;;
    esac
    if [ "$eb_i" -gt 0 ]; then
      case "$eb_tok" in
        *=*) eb_i=$((eb_i + 1)); continue ;;
      esac
    fi
    eb_b="$(basename "$eb_tok")"
    case "$eb_b" in
      env|npx|bunx|pnpx|nice|stdbuf|command|time|xargs) eb_i=$((eb_i + 1)); continue ;;
      *) printf '%s' "$eb_b"; return 0 ;;
    esac
  done
  printf '%s' "$(basename "${CMD[0]}")"
}

# ── 中止(TERM / HUP / INT)──
# ログの初期化より前に張る(implement-agent.sh と同じ並び)。ログを開く途中で TERM を受けても、
# ERROR [aborted] で終わる(ログを開く前は、ログに書かない)
on_signal() { # $1=シグナル名 $2=終了コード(128 + シグナル番号)
  os_sig="$1"; os_code="$2"
  trap - TERM HUP INT ERR
  if [ -n "$CHILD_PID" ]; then kill_tree "$CHILD_PID"; CHILD_PID=""; fi
  note_log_swap
  log_model_info || true
  log_line ""
  log_line "**中止**: シグナル $os_sig を受信したため外部ランナーのプロセスグループと直接の子プロセスに終了のシグナルを送った(終了コード $os_code)"
  # 中止時点までに得られた生出力は残す(引き継ぎの手がかり)。
  # プローブ中の中止では RAW_OUT がまだ空なので、プローブの生出力だけが手がかりになる
  if [ -n "$PROBE_OUT" ] && [ -s "$PROBE_OUT" ]; then
    log_block "プローブ生出力(中止時点まで)" "$PROBE_OUT"
  fi
  if [ -n "$RAW_OUT" ] && [ -s "$RAW_OUT" ]; then
    log_block "生出力(中止時点まで)" "$RAW_OUT"
  fi
  echo "ERROR [aborted] シグナル $os_sig を受信したため中止した(外部ランナーのプロセスグループと直接の子プロセスに終了のシグナルを送った)" >&8
  exit "$os_code"   # EXIT trap が一時領域を後始末する
}
# 非対話 shell の非同期ジョブは SIGINT を無視するため、INT は「保険」として捕捉する
trap 'on_signal TERM 143' TERM
trap 'on_signal HUP 129' HUP
trap 'on_signal INT 130' INT

# ── ログの初期化(既定名は §7 の reviewer-{ランナー}-iter{N})──
# ログは作るときに 1 回だけ開き(noclobber)、以後の書き込みはすべてその fd(7)に行う。
# 開けたら、開いたものが通常ファイルかを /dev/fd/7 で確かめる。通常ファイルでなければ、既定名・明示の
# どちらでも止まる(開く前の検査で何も無かったのに通常ファイルでないのは、検査と作成の間の差し替えか、
# この環境では /dev/fd で確かめられないかのどちらかで、どちらも止めるのが安全側)。
# 戻り値: 0=通常ファイルを開けた / 1=開けない(そのパスの有無で、呼び出し側が番号の衝突と作れないを分ける)。
# 止まるときの行には置き場の語(PIN_LABEL。既定名・明示のどちらの呼び出しでも、呼ぶ前に設定する)を含める
open_log() { # $1=パス(固定した置き場の中で開くときは、その中の相対名)
  ol_path="$1"
  set -o noclobber
  if { exec 7>"$ol_path"; } 2>/dev/null; then
    set +o noclobber
    if [ -f /dev/fd/7 ]; then return 0; fi
    exec 7>&-
    fail_usage "$PIN_LABEL のログを開けたが通常ファイルでない: $ol_path(検査と作成の間に差し替えられたか、この環境では /dev/fd で開いたファイルを確かめられない)"
  fi
  set +o noclobber
  return 1
}
# 置き場は外部の書き込み範囲の中にある(外部 implementer は `.claude` や `.claude/reviews` を外を指す symlink に差し替えられる)。
# 置き場は物理パスで固定してから、その中で相対名で開く(pin_dir):
#   基点へ cd -P し、pwd -P が基点と一致することを確かめる → 階層ごとに、symlink なら止める / 無ければ `mkdir -- <階層名>`
#   (-p なし。失敗したらもう一度 symlink を見てから止める)/ cd -P で入り、pwd -P が「1 つ上の物理パス + / + 階層名」と
#   一致することを確かめる → 最後の置き場の中で相対名で開く → 起動時の cwd へ戻る。
# 止まるときは usage(2)で、ランナーは起動せず、ログの外への書き込みも置き場の外への mkdir も起きない。
# `cd`・`pwd` は素の名前で呼ぶ(builtin・command を付けない。selftest が BASH_ENV の関数で包んで、検査と cd の間・
# 固定と開く間の差し替えを起こすため)。
# 既定名の置き場は起動時の cwd の .claude/reviews(--cwd とは別)で、基点は起動時の pwd -P。明示の --log-file は、語彙的に
# 正規化した置き場(引数の検査で求めた LOG_DIR)の接頭辞を `/` から浅い順に見て、最初に基点と物理的に一致した接頭辞より
# 後ろの階層を全部検査する(diff-snapshot.sh の check_out_path と同じく最初の一致で決める。最も深い一致にすると、
# `.claude/reviews` を基点そのものを指す symlink にされたときに検査する範囲が空になる)。一致する接頭辞が無ければ
# 基点の外として信頼し、正規化したパスを mkdir -p で作って開く。
# ログのパス・置き場に関わる usage の失敗(symlink・差し替え・作れない・書けない・名前に既にエントリが在る)は、どれも
# ERROR [usage] の行に「既定のログ置き場」か「--log-file の置き場」の語を含める(呼び出し側は、この語で置き場の理由の
# 停止と判定し、内蔵へ縮退しない)。生の mkdir のエラーと internal(20)では理由が伝わらない
PIN_DIR=""
PIN_LABEL=""
real_dir() { ( cd "$1" 2>/dev/null && pwd -P ) || return 1; }
pin_dir() { # $1=基点(物理パス) $2=基点からの相対パス(検査する階層。空なら基点そのもの)→ PIN_DIR(cwd もそこ)
  pd_expect="$1"; pd_rem="$2"
  cd -P -- "$pd_expect" 2>/dev/null || fail_usage "$PIN_LABEL の基点へ入れない: $pd_expect"
  pd_real="$(pwd -P)"
  [ "$pd_real" = "$pd_expect" ] || fail_usage "$PIN_LABEL を固定できない。置き場の経路が symlink か差し替えられた: $pd_expect(実体: $pd_real)"
  while [ -n "$pd_rem" ]; do
    pd_seg="${pd_rem%%/*}"
    if [ "$pd_seg" = "$pd_rem" ]; then pd_rem=""; else pd_rem="${pd_rem#*/}"; fi
    [ -n "$pd_seg" ] || continue
    pd_child="${pd_expect%/}/$pd_seg"   # 基点が / のときに // を作らない
    if [ -L "$pd_seg" ]; then
      fail_usage "$PIN_LABEL を固定できない。置き場の経路が symlink か差し替えられた: $pd_child(辿らずに止まる。置き場を実ディレクトリにする)"
    fi
    if [ ! -e "$pd_seg" ]; then
      if ! mkdir -- "$pd_seg" 2>/dev/null; then
        if [ -L "$pd_seg" ]; then
          fail_usage "$PIN_LABEL を固定できない。置き場の経路が symlink か差し替えられた: $pd_child(検査と作成の間に置かれた)"
        fi
        [ -d "$pd_seg" ] || fail_usage "$PIN_LABEL を作れない: $pd_child(書けないなら --log-file で別の置き場を指定する)"
      fi
    elif [ ! -d "$pd_seg" ]; then
      fail_usage "$PIN_LABEL を固定できない。置き場の経路が通常のディレクトリでない: $pd_child"
    fi
    # `./` を前に付ける(`-` という名前の階層を、cd が `--` の後でも OLDPWD と読むため)
    cd -P -- "./$pd_seg" 2>/dev/null || fail_usage "$PIN_LABEL へ入れない: $pd_child"
    pd_expect="$pd_child"
    pd_real="$(pwd -P)"
    [ "$pd_real" = "$pd_expect" ] || fail_usage "$PIN_LABEL を固定できない。置き場の経路が symlink か差し替えられた: $pd_expect(実体: $pd_real。検査の後に差し替えられた)"
  done
  PIN_DIR="$pd_expect"
}
ORIG_PWD="$PWD"
if [ -z "$LOG_FILE" ]; then
  LOG_DIR=".claude/reviews"
  PIN_LABEL="既定のログ置き場 '$LOG_DIR'"
  pin_dir "$PHYS_PWD" "$LOG_DIR"
  # その番号の名前にエントリが在れば(FIFO・それを指す symlink・/dev/null を指す symlink を含む)、開こうとせずに
  # 次の番号へ進む(FIFO は開くと待ち続け、/dev/null を指す symlink は開けてしまいログが消える)。
  # 無ければ開く。検査と作成の間に同時に走った別プロセスが同じ番号を取りうるので、noclobber で
  # 「開けたら自分のもの」にする。名前は固定した置き場の中の相対名(開く瞬間に置き場のエントリが差し替えられても外へ行かない)
  iter=1
  while :; do
    LOG_FILE_TRY="reviewer-${RUNNER}-iter${iter}.md"
    if [ -e "$LOG_FILE_TRY" ] || [ -L "$LOG_FILE_TRY" ]; then iter=$((iter + 1)); continue; fi
    if open_log "$LOG_FILE_TRY"; then break; fi
    # 開けなかったのに**そのパスが存在しない**なら、番号の衝突ではない
    # (置き場に書き込めない等)。再採番しても解消しないので止める。
    # そのパスが在れば(リンク先の無い symlink を含む)、別プロセスとの番号の衝突として次の番号へ進む
    if [ ! -e "$LOG_FILE_TRY" ] && [ ! -L "$LOG_FILE_TRY" ]; then
      fail_usage "既定のログ置き場 '$LOG_DIR' に書き込めない: ${PIN_DIR%/}/$LOG_FILE_TRY(ログを作れない。--log-file で別の置き場を指定する)"
    fi
    iter=$((iter + 1))
  done
  LOG_FILE="${PIN_DIR%/}/$LOG_FILE_TRY"
else
  PIN_LABEL="--log-file の置き場 '$LOG_DIR'"
  PIN_BASE=""; PIN_REL=""
  pf_acc="/"; pf_rem="${LOG_DIR#/}"
  while :; do
    pf_real="$(real_dir "$pf_acc")" || pf_real=""
    if [ -n "$pf_real" ] && [ "$pf_real" = "$PHYS_PWD" ]; then PIN_BASE="$pf_real"; PIN_REL="$pf_rem"; break; fi
    [ -n "$pf_rem" ] || break
    pf_seg="${pf_rem%%/*}"; pf_acc="${pf_acc%/}/$pf_seg"
    if [ "$pf_seg" = "$pf_rem" ]; then pf_rem=""; else pf_rem="${pf_rem#*/}"; fi
  done
  if [ -n "$PIN_BASE" ]; then
    pin_dir "$PIN_BASE" "$PIN_REL"
    LOG_FILE="${PIN_DIR%/}/$LOG_NAME"
    if [ -e "$LOG_NAME" ] || [ -L "$LOG_NAME" ]; then
      fail_usage "--log-file のパスに既にエントリが在る: $LOG_FILE(--log-file の置き場 '$LOG_DIR' に同じ名前が先に置かれている。上書きしない。symlink やハードリンクを経由して外のファイルへ書かないため。別の名前を渡す)"
    fi
    # 検査と作成の間に置かれた通常ファイル・リンク先の無い symlink・ディレクトリは、開けずにここで止まる
    if ! open_log "$LOG_NAME"; then
      if [ -e "$LOG_NAME" ] || [ -L "$LOG_NAME" ]; then
        fail_usage "--log-file のパスに既にエントリが在る: $LOG_FILE(--log-file の置き場 '$LOG_DIR' に、検査と作成の間に同じ名前が置かれた。上書きしない。別の名前を渡す)"
      fi
      fail_usage "--log-file の置き場 '$LOG_DIR' に書き込めない: $LOG_FILE(ログを作れない。別の置き場を渡す)"
    fi
  else
    mkdir -p -- "$LOG_DIR" 2>/dev/null \
      || fail_usage "--log-file の置き場 '$LOG_DIR' を作れない: $LOG_NORM"
    LOG_FILE="$LOG_NORM"
    if [ -e "$LOG_FILE" ] || [ -L "$LOG_FILE" ]; then
      fail_usage "--log-file のパスに既にエントリが在る: $LOG_FILE(--log-file の置き場 '$LOG_DIR' に同じ名前が先に置かれている。上書きしない。symlink やハードリンクを経由して外のファイルへ書かないため。別の名前を渡す)"
    fi
    if ! open_log "$LOG_FILE"; then
      if [ -e "$LOG_FILE" ] || [ -L "$LOG_FILE" ]; then
        fail_usage "--log-file のパスに既にエントリが在る: $LOG_FILE(--log-file の置き場 '$LOG_DIR' に、検査と作成の間に同じ名前が置かれた。上書きしない。別の名前を渡す)"
      fi
      fail_usage "--log-file の置き場 '$LOG_DIR' に書き込めない: $LOG_FILE(ログを作れない。別の置き場を渡す)"
    fi
  fi
fi
# 起動時の cwd へ戻る(cd -P で戻すと相対パスの表示が変わるので、戻った先の物理パスの照合だけを行う)
cd "$ORIG_PWD" || die 20 internal "元の作業ディレクトリへ戻れない: $ORIG_PWD"
[ "$(pwd -P)" = "$PHYS_PWD" ] || die 20 internal "元の作業ディレクトリへ戻った先が起動時の物理パスと一致しない: $ORIG_PWD(実体: $(pwd -P)。起動時: $PHYS_PWD)"
# 本実行とプローブは cd してから起動する(子プロセスの PID を掴むためサブシェルを使えない)。相対パスのままだと、
# cd の後にプロンプトを一時ツリー基準で探して見失うので、先に絶対パスへ正規化する(implement-agent.sh と同じ形)。
# ログのパスは、基点の中なら固定した置き場の物理パス、基点の外なら語彙的に正規化した絶対パスで、
# 走行中の差し替えの照合はこのパスと比べる
case "$PROMPT_FILE" in /*) : ;;
  *) PROMPT_FILE="$(cd "$(dirname "$PROMPT_FILE")" && pwd -P)/$(basename "$PROMPT_FILE")" ;;
esac
# ログのパスが決まってから、ログへ書き始める
# この環境で /dev/fd/7 の -ef が使えるかを、ログを開いた直後(外部ランナーを起動する前)に 1 回だけ確かめる。
# 真なら(Linux)、以後は -ef だけで決め、python3 を起動しない
if [ /dev/fd/7 -ef "$LOG_FILE" ]; then LOG_EF_OK=1; fi
LOG_FD_OPEN=1
echo "NOTE: ログ: $LOG_FILE" >&2

{
  printf '# 外部ランナー実行記録: %s\n\n' "$RUNNER"
  printf -- '- 実行日時: %s\n' "$(date '+%Y-%m-%d %H:%M:%S')"
  printf -- '- ランナー: %s(既定表: %s)\n' "$RUNNER" "$(if [ "$KNOWN" -eq 1 ]; then printf 'あり'; else printf 'なし'; fi)"
  printf -- '- コマンド出所: %s\n' "$CMD_SOURCE"
  printf -- '- 上書きの承認前提: %s\n' "$(if [ -n "$COMMAND_TMPL" ]; then printf 'ユーザーの明示指定(profile 由来ではない)'; else printf '(上書きなし)'; fi)"
  printf -- '- 読み取り専用フラグ: %s\n' "$READONLY_FLAG"
  printf -- '- 実行ディレクトリ: %s\n' "${CWD:-$(pwd)}"
  printf -- '- プロンプトファイル: %s\n' "$PROMPT_FILE"
  printf -- '- タイムアウト: プローブ %s 秒 / 本実行 %s 秒(TERM → %s 秒 → KILL)\n' "$PROBE_TIMEOUT" "$RUN_TIMEOUT" "$KILL_GRACE"
  printf -- '- 渡した対象: %s\n' "$(if [ ${#TARGETS[@]} -gt 0 ]; then printf '%s ' ${TARGETS[@]+"${TARGETS[@]}"}; else printf '(--target 指定なし)'; fi)"
} >&7

if [ -n "$COMMAND_TMPL" ]; then
  echo "NOTE: 起動コマンドを上書きしています(profile 由来ではなく、ユーザーの明示指定であることが前提)" >&2
fi

# ── プロンプトの組み立てと大きさの検査(外部 CLI を起動する前)──
# 外部 CLI(ヘルプ照合・プローブ・本実行)を 1 回も起動する前に、本実行のプロンプトを組み立てて大きさを判定する
# (--dry-run でも。必ず落ちると分かっている実行のために外部 CLI を起動しない)。ログを開いた後なので、理由は記録に残る。
# 組み立ての順: ① 既存ブロックの除去 → ② --target の付記 → ③ スキーマ指示を最後に 1 回連結
PROMPT_TEXT="$(cat "$PROMPT_FILE")"
SCHEMA_NOTE="付与"
# ① 入力が付与ブロック全体で終わるなら、いったん取り除く(冪等。③ で必ず付け直すので二重にならない)。
#    判定は末尾アンカー(ブロック全体との一致)だけ。見出しや "verdict" の部分一致は使わない
#    (契約・diff・依頼文の引用で付与が黙って抑止されるため)。
#    全文ではなく末尾の窓(ブロック長 + 4096 文字。ASCII 空白なら 4 KiB)だけを見る — 全文を 1 文字ずつトリムすると末尾空白 1 万文字で
#    O(n²)(約 1.8 秒)になり、サイズ検査より前・run_timeout の外で停滞する。窓を超える末尾空白は除去対象外
#    (その場合はブロックが再付与され旧ブロックが本文中に残る = 重複。害は無い)。
#    本文が窓より短いときは全文を窓にする(負のオフセットは substring expression < 0 で落ちる)
sb_win_len=$(( ${#SCHEMA_BLOCK} + 4096 ))
if [ "${#PROMPT_TEXT}" -lt "$sb_win_len" ]; then
  sb_win="$PROMPT_TEXT"; sb_head=""
else
  sb_off=$(( ${#PROMPT_TEXT} - sb_win_len )); sb_win="${PROMPT_TEXT:sb_off}"; sb_head="${PROMPT_TEXT:0:sb_off}"
fi
while [ "${sb_win%[[:space:]]}" != "$sb_win" ]; do sb_win="${sb_win%[[:space:]]}"; done
case "$sb_win" in
  *"$SCHEMA_BLOCK")
    PROMPT_TEXT="$sb_head${sb_win%"$SCHEMA_BLOCK"}"
    SCHEMA_NOTE="入力末尾の既存ブロックを除去して付与"
    ;;
esac
# ② --target の一覧
if [ ${#TARGETS[@]} -gt 0 ]; then
  PROMPT_TEXT="$PROMPT_TEXT

## レビュー対象(このパスだけを読む)"
  for t in ${TARGETS[@]+"${TARGETS[@]}"}; do
    PROMPT_TEXT="$PROMPT_TEXT
- $t"
  done
fi
# ③ スキーマ指示を最後に 1 回だけ連結する(本実行のプロンプトは常にブロックで終わる)
printf -v PROMPT_TEXT '%s\n\n%s' "$PROMPT_TEXT" "$SCHEMA_BLOCK"
log_line "- スキーマ指示: $SCHEMA_NOTE"
# サイズ検査は連結後に行う(付与ブロックのバイト数も上限判定に含まれる)
PROMPT_BYTES="$(printf '%s' "$PROMPT_TEXT" | wc -c | tr -d ' ')"
if [ "$PROMPT_BYTES" -gt "$MAX_PROMPT_BYTES" ]; then
  die 12 prompt-too-large "プロンプトが ${PROMPT_BYTES} バイトで上限 ${MAX_PROMPT_BYTES} を超える(argv 1 個の上限 128KiB)。diff を直接貼らずパスで渡す"
fi

ensure_tmp_dir() { # 一時領域を 1 回だけ作り、物理パスにする(作成箇所をここに集める)
  [ -n "$TMP_DIR" ] && return 0
  TMP_DIR="$(mktemp -d)"
  # TMPDIR が相対だと、cd してからのリダイレクトで一時ファイルの場所がずれる。先に物理パスへ
  TMP_DIR="$(cd "$TMP_DIR" && pwd -P)"
}

# ── 判定 1: 存在 ──
build_cmd "<プロンプト>"
BIN="${CMD[0]}"
EFF_BIN="$(effective_bin)"
RESOLVED="$(quote_cmd)"
log_line "- 解決後のコマンド: \`$RESOLVED\`"
command -v "$BIN" >/dev/null 2>&1 || die 3 not-found "ランナー '$RUNNER' の実行ファイル '$BIN' が PATH に無い"

# ── 判定 2: 自ホストと別 CLI か(design §5-5)──
HOST_CLI="$(host_cli)"
if [ -n "$HOST_CLI" ]; then
  if [ "$HOST_CLI" = "$RUNNER" ] || [ "$HOST_CLI" = "$EFF_BIN" ] || [ "$HOST_CLI" = "$(basename "$BIN")" ]; then
    die 4 self-host "ホスト自身と同じ CLI('$HOST_CLI')はランナーにできない(二重課金の回避。ホストのエージェント機構を使う)"
  fi
fi
log_line "- ホスト CLI 判定(ベストエフォート): ${HOST_CLI:-(不明)}"

# ── 判定 3: 読み取り専用フラグの確立 ──
readonly_in_argv || die 5 no-readonly "起動コマンドの argv に読み取り専用フラグ '$READONLY_FLAG' が無い(上書きコマンドにも必須)"
log_line "- 読み取り専用フラグ(argv 照合): '$READONLY_FLAG' を確認"

if [ "$KNOWN" -eq 1 ] && [ "$DRY_RUN" -eq 0 ]; then
  RO_NAME="${RO_TOKENS[0]}"
  RO_VALUE="${RO_TOKENS[$((${#RO_TOKENS[@]} - 1))]}"
  ensure_tmp_dir
  HELP_OUT="$TMP_DIR/help.txt"
  : >"$HELP_OUT"
  help_rc=0
  run_timeout "$HELP_TIMEOUT" "$BIN" --help >>"$HELP_OUT" 2>&1 </dev/null || help_rc=$?
  if [ "$help_rc" -eq 124 ]; then
    die 7 probe-timeout "'$BIN --help' が ${HELP_TIMEOUT} 秒以内に応答しない(無応答)"
  fi
  help_found=0
  if grep -qw -- "$RO_NAME" "$HELP_OUT" 2>/dev/null && grep -qw -- "$RO_VALUE" "$HELP_OUT" 2>/dev/null; then help_found=1; fi
  if [ "$help_found" -eq 0 ] && [ ${#CMD[@]} -gt 1 ]; then
    SUB="${CMD[1]}"
    case "$SUB" in
      -*) : ;;
      *)
        help_rc=0
        run_timeout "$HELP_TIMEOUT" "$BIN" "$SUB" --help >>"$HELP_OUT" 2>&1 </dev/null || help_rc=$?
        if [ "$help_rc" -eq 124 ]; then
          die 7 probe-timeout "'$BIN $SUB --help' が ${HELP_TIMEOUT} 秒以内に応答しない(無応答)"
        fi
        if grep -qw -- "$RO_NAME" "$HELP_OUT" 2>/dev/null && grep -qw -- "$RO_VALUE" "$HELP_OUT" 2>/dev/null; then help_found=1; fi
        ;;
    esac
  fi
  if [ "$help_found" -ne 1 ]; then
    die 5 no-readonly "'$BIN' のヘルプに読み取り専用フラグ '$RO_NAME' と値 '$RO_VALUE' が見つからない(仕様変更の可能性。既定表を更新する)"
  fi
  log_line "- 読み取り専用フラグ(ヘルプ照合): '$RO_NAME' と値 '$RO_VALUE' を確認"
else
  log_line "- 読み取り専用フラグ(ヘルプ照合): 未実施(既定表に無いランナー、または --dry-run)"
fi

if [ "$DRY_RUN" -eq 1 ]; then
  log_model_info
  log_line "- dry-run: 静的検査のみ(起動しない)"
  printf '%s\n' "$RESOLVED"
  exit 0
fi

ensure_tmp_dir
PROBE_OUT="$TMP_DIR/probe.txt"
PROBE_ERR="$TMP_DIR/probe.err"
RAW_OUT="$TMP_DIR/raw.txt"
RAW_ERR="$TMP_DIR/raw.err"

# ── 判定 4: 疎通プローブ(タイムアウト内)──
build_cmd "ping と 1 語だけ返答してください。"
rc=0
ORIG_PWD="$PWD"
cd "${CWD:-.}" || die 20 internal "cwd へ移動できない: ${CWD:-.}"
run_timeout "$PROBE_TIMEOUT" "${CMD[@]}" </dev/null >"$PROBE_OUT" 2>"$PROBE_ERR" || rc=$?
cd "$ORIG_PWD" || die 20 internal "元の作業ディレクトリへ戻れない: $ORIG_PWD"
# モデル名と CLI の版は、プローブの成否によらず、得られた出力から読んで記録する(表示だけ。判定には使わない)
log_model_info
if [ "$rc" -eq 124 ]; then
  log_block "プローブ標準エラー" "$PROBE_ERR"
  die 7 probe-timeout "ランナー '$RUNNER' がプローブに ${PROBE_TIMEOUT} 秒以内に応答しない(無応答)"
fi
if [ "$rc" -ne 0 ]; then
  log_block "プローブ標準エラー" "$PROBE_ERR"
  die 6 probe-failed "ランナー '$RUNNER' の疎通に失敗(終了コード $rc)"
fi
if [ ! -s "$PROBE_OUT" ]; then
  log_block "プローブ標準エラー" "$PROBE_ERR"
  die 6 probe-failed "ランナー '$RUNNER' の疎通で出力が空だった"
fi
log_line "- 疎通プローブ: OK"

# ── 本実行 ──
build_cmd "$PROMPT_TEXT"
rc=0
ORIG_PWD="$PWD"
cd "${CWD:-.}" || die 20 internal "cwd へ移動できない: ${CWD:-.}"
run_timeout "$RUN_TIMEOUT" "${CMD[@]}" </dev/null >"$RAW_OUT" 2>"$RAW_ERR" || rc=$?
cd "$ORIG_PWD" || die 20 internal "元の作業ディレクトリへ戻れない: $ORIG_PWD"
log_block "生出力" "$RAW_OUT"
if [ "$rc" -eq 124 ]; then
  log_block "標準エラー" "$RAW_ERR"
  die 9 run-timeout "ランナー '$RUNNER' が本実行で ${RUN_TIMEOUT} 秒以内に完了しない"
fi
if [ "$rc" -ne 0 ]; then
  log_block "標準エラー" "$RAW_ERR"
  die 8 run-failed "ランナー '$RUNNER' の実行が失敗(終了コード $rc)"
fi

# ── 出力の正規化(既存の指摘 JSON スキーマへ)──
NORM_OUT="$TMP_DIR/normalized.json"

normalize_with_python() {
  python3 -I -B - "$RAW_OUT" "$TMP_DIR/raw_verdict.txt" >"$NORM_OUT" <<'PY'
import json, re, sys

QUOTE, SPACE, COLON = r'(?:"|\\u0022)', r"(?:[ \t\r\n]|\\+(?:[nrt]|u00(?:20|09|0[aAdD])))*", r"(?::|\\+u003[aA])"
NAMES = re.compile(QUOTE + r"(?:verdict|issues)\\*" + r'(?:"|u0022)' + SPACE + COLON)
ESCAPED = re.compile(r"\\u00(?:3[0-9]|4[1-9a-fA-F]|5[0-9aAcC]|6[1-9a-fA-F]|7[0-9aA])")
DECODER = json.JSONDecoder()
found = []

def size(text):
    return len(NAMES.findall(text)) + len(ESCAPED.findall(text))

def find(obj, depth):
    if depth > 4:
        return
    if isinstance(obj, dict) and ("verdict" in obj or "issues" in obj):
        rest = list(obj.values())
        for v in rest:
            if isinstance(v, dict) and ("verdict" in v or "issues" in v):
                sys.exit(1)
            rest.extend(v.values() if isinstance(v, dict) else v if isinstance(v, list) else ())
        found.append(obj)
    elif isinstance(obj, (dict, list)):
        for v in list(obj.values()) if isinstance(obj, dict) else obj:
            if isinstance(v, str):
                search(v, depth + 1)
            else:
                find(v, depth + 1)

def held(obj, text, depth):  # obj の中で見つけたか。text の中の名前が、見つけた物より多ければ終わる
    before = len(found)
    find(obj, depth)
    written = [json.dumps(kept, ensure_ascii=False) for kept in found[before:]]
    if written and size(text) > sum(map(size, written)):
        sys.exit(1)
    return bool(written)

def search(text, depth):
    if depth > 3:
        return
    try:
        if held(json.loads(text.strip()), text, depth + 1):
            return
    except ValueError:
        pass
    done = 0
    for m in re.finditer(r"\{", text):
        if m.start() < done:
            continue
        try:
            obj, end = DECODER.raw_decode(text[m.start():])
        except ValueError:
            continue
        if held(obj, text[m.start():][:end], depth + 1):
            if NAMES.search(text[done:m.start()]):
                sys.exit(1)
            done = m.start() + end
    if NAMES.search(text[done:]):
        sys.exit(1)

def as_text(v, default=""):
    """jq の tostring と同じ結果にそろえる(数値・真偽値も文字列化)"""
    if v is None:
        return default
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, str):
        return v
    return json.dumps(v, ensure_ascii=False)

raw = open(sys.argv[1], encoding="utf-8", errors="replace").read()
search(raw, 0)
results = []
for obj in found:
    verdict = as_text(obj.get("verdict")).upper()
    issues = [] if obj.get("issues") is None else obj["issues"]
    if verdict not in ("APPROVED", "CHANGES_REQUESTED") or type(issues) is not list or not all(type(it) is dict for it in issues):
        sys.exit(1)
    norm = [{
        "file": as_text(it.get("file") or it.get("path") or ""),
        "line": it.get("line"),
        "category": as_text(it.get("category") or ""),
        "severity": as_text(it.get("severity") or "minor"),
        "description": as_text(it.get("description") or it.get("issue") or ""),
        "suggestion": as_text(it.get("suggestion") or it.get("fix") or ""),
    } for it in issues]
    results.append(json.dumps({"verdict": verdict, "issues": norm}, ensure_ascii=False, indent=2))
if len(set(results)) != 1:
    sys.exit(1)
with open(sys.argv[2], "w", encoding="utf-8") as f:
    f.write(as_text(found[0].get("verdict")))
print(results[0])
PY
}

# jq 用の写像。入力は picked.json の配列、$raw はランナーの生出力(ASCII でないバイトと NUL は ?)。決まりは python3 の側と同じ
JQ_MAP='
def names($w): split($w) as $p | reduce range(1; $p | length) as $i (0;
  if ($p[$i - 1] | test("(?:\"|\\\\u0022)\\z")) and ($p[$i] | test("\\A\\\\*(?:\"|u0022)(?:[ \t\r\n]|\\\\+(?:[nrt]|u00(?:20|09|0[aAdD])))*(?::|\\\\+u003[aA])")) then . + 1 else . end);
def size: names("verdict") + names("issues")
  + ([split("\\u00")[1:][] | select(test("\\A(?:3[0-9]|4[1-9a-fA-F]|5[0-9aAcC]|6[1-9a-fA-F]|7[0-9aA])"))] | length);
if ($raw | size) > (map(tojson | size) | add) then error("size") else . end
| if ([.. | objects | select(has("verdict") or has("issues"))] | length) > length then error("nest") else . end
| map((.verdict | tostring | ascii_upcase) as $verdict
  | (if .issues == null then [] else .issues end) as $issues
  | if ($verdict == "APPROVED" or $verdict == "CHANGES_REQUESTED")
      and ($issues | type) == "array" and all($issues[]; type == "object") then . else error("shape") end
  | { verdict: $verdict, issues: [ $issues[] |
     { file: ((.file // .path // "") | tostring), line: (.line? // null),
       category: ((.category // "") | tostring), severity: ((.severity // "minor") | tostring),
       description: ((.description // .issue // "") | tostring),
       suggestion: ((.suggestion // .fix // "") | tostring) } ] })
| . as $all | if all(.[]; . == $all[0]) then .[0] else error("differ") end
'

# フェンスの行を ` だけに替え、最初の平衡した {...} を抜き出す(python3 が無い環境向けの近似)
extract_json_block() { # $1=入力ファイル $2=出力ファイル
  LC_ALL=C tr '\000' '\001' <"$1" | awk '
    /^[[:space:]]*```/ { print "`"; next }
    { print }
  ' >"$2.defence"
  awk '
    BEGIN { depth = 0; started = 0 }
    {
      line = $0
      out = ""
      for (i = 1; i <= length(line); i++) {
        c = substr(line, i, 1)
        if (c == "{") { depth++; started = 1 }
        if (started) out = out c
        if (c == "}") { depth--; if (depth <= 0 && started) { print out; exit } }
      }
      if (started) print out
    }
  ' "$2.defence" >"$2"
  [ -s "$2" ]
}

jq_pick_and_map() { # $1=入力ファイル。成功時のみ NORM_OUT を作る
  # 複数ドキュメント(JSONL)から、`verdict` か `issues` を持つ物だけの配列を作る
  if ! jq -s 'map(select(type == "object" and (has("verdict") or has("issues")))) | select(length > 0)' \
        <"$1" >"$TMP_DIR/picked.json" 2>>"$TMP_DIR/jq.err"; then
    return 1
  fi
  [ -s "$TMP_DIR/picked.json" ] || return 1
  jq -r '(.[0].verdict? // "") | tostring' <"$TMP_DIR/picked.json" >"$TMP_DIR/raw_verdict.txt" 2>/dev/null || : >"$TMP_DIR/raw_verdict.txt"
  # jq の失敗(型不一致など)を必ず拾う。空出力のまま exit 0 にしない
  if ! (export LC_ALL=C; tr '\000\200-\377' '?' 2>/dev/null <"$RAW_OUT" >"$TMP_DIR/names.txt") || ! jq "$JQ_MAP" --rawfile raw "$TMP_DIR/names.txt" <"$TMP_DIR/picked.json" >"$NORM_OUT" 2>>"$TMP_DIR/jq.err"; then
    return 1
  fi
  [ -s "$NORM_OUT" ] || return 1
  return 0
}

normalize_with_jq() {
  if jq_pick_and_map "$RAW_OUT"; then return 0; fi
  # 封筒(.result 等)の文字列を取り出して再挑戦
  jq_inner="$TMP_DIR/inner.txt"
  if jq -r -s 'map(select(type == "object" and (has("result") or has("response") or has("output") or has("text") or has("message") or has("content")))) | first // {} | (.result // .response // .output // .text // .message // .content // empty)' \
       <"$RAW_OUT" >"$jq_inner" 2>/dev/null && [ -s "$jq_inner" ]; then
    if extract_json_block "$jq_inner" "$TMP_DIR/inner.json" 2>/dev/null; then
      if jq_pick_and_map "$TMP_DIR/inner.json"; then return 0; fi
    fi
  fi
  # 生テキストからブロック抽出
  if extract_json_block "$RAW_OUT" "$TMP_DIR/raw.json" 2>/dev/null; then
    if jq_pick_and_map "$TMP_DIR/raw.json"; then return 0; fi
  fi
  return 1
}

if command -v python3 >/dev/null 2>&1; then
  rc=0
  normalize_with_python || rc=$?
  if [ "$rc" -ne 0 ]; then
    die 10 parse-failed "ランナー '$RUNNER' の出力から指摘 JSON を取り出せない(生出力は $LOG_FILE)"
  fi
elif command -v jq >/dev/null 2>&1; then
  rc=0
  normalize_with_jq || rc=$?
  if [ "$rc" -ne 0 ]; then
    if [ -s "$TMP_DIR/jq.err" ]; then log_block "jq のエラー出力" "$TMP_DIR/jq.err"; fi
    die 10 parse-failed "ランナー '$RUNNER' の出力から指摘 JSON を取り出せない(生出力は $LOG_FILE)"
  fi
else
  # 縮退はこの 1 条件だけ: jq も python3 も無い環境では正規化を諦めて生出力を返す
  note_log_swap
  log_line "- 正規化: normalized:false(jq / python3 が無い)"
  echo "normalized:false (jq / python3 が無いため正規化を省略。生出力をそのまま返す)" >&2
  cat "$RAW_OUT"
  exit 0
fi

# 出力契約の検証(どちらの正規化経路を通っても同じ形であること)。
# 正規化が空・壊れた形のまま exit 0 で返す事故を防ぐ最後の関門
norm_shape_ok() {
  [ -s "$NORM_OUT" ] || return 1
  if command -v python3 >/dev/null 2>&1; then
    python3 -I -B -c 'import json,sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
sys.exit(0 if isinstance(d, dict) and isinstance(d.get("verdict"), str) and isinstance(d.get("issues"), list) else 1)' "$NORM_OUT" 2>/dev/null
  else
    jq -e 'type == "object" and (.verdict | type) == "string" and (.issues | type) == "array"' >/dev/null 2>&1 <"$NORM_OUT"
  fi
}
if ! norm_shape_ok; then
  die 10 parse-failed "正規化結果が指摘 JSON の形になっていない(生出力は $LOG_FILE)"
fi

if [ -s "$TMP_DIR/raw_verdict.txt" ]; then
  RAW_VERDICT="$(cat "$TMP_DIR/raw_verdict.txt")"
  case "$(printf '%s' "$RAW_VERDICT" | tr '[:lower:]' '[:upper:]')" in
    APPROVED|CHANGES_REQUESTED) : ;;
    *) log_line "- 元の verdict: '$RAW_VERDICT'(列挙値の書き方へ読み替えた)" ;;
  esac
fi
log_block "正規化後 JSON" "$NORM_OUT"
note_log_swap
log_line ""
log_line "**結果**: OK(正規化済み)"
cat "$NORM_OUT"
