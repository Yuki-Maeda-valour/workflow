#!/bin/sh
# 共通の入口。設定と配布物を確かめた後、選んだ 1 本だけを起動する。
# 名前を dwl_ で始めるのは、利用者が export した同じ名前の変数と関数を書き換えないため。

dwl_fail() {
    printf 'ERROR [%s] %s\n' "$1" "$2" >&2
    exit "$3"
}

# 未設定と空文字は別の設定として扱う。旧版では Rust 用の道具を使わない。
if [ "${DEV_WORKFLOW_ENGINE+x}" != x ]; then
    dwl_engine=legacy
else
    dwl_engine=$DEV_WORKFLOW_ENGINE
fi
case $dwl_engine in
    legacy)
        case ${1-} in
            resolve-task-dir|diff-snapshot|implement-guard) ;;
            *) dwl_fail legacy-unavailable '旧版の未登録コマンドです。試用には DEV_WORKFLOW_ENGINE=rust を指定してください。' 2 ;;
        esac
        ;;
    rust)
        # 旧版は、標準出力か標準エラーが閉じていると、途中の書き込みで失敗する。
        # Rust 版が成功で終わらないように、何もしないうちに止める。
        # 3 への複製で確かめる(bash は、同じ番号への複製を確かめずに成功にする)。
        # bash は、閉じた番号に入口のファイル自身を開くことがある。そのときも、閉じていたと見なす。
        # Mac(/proc が無い)の -ef は、/dev/fd の番号では同じファイルでも偽になる。代わりに、追記で開けるかを見る。
        # Mac の /dev/fd は元の開き方を引き継ぐので、読み取りだけの入口のファイルでは失敗する。中身は変えない。
        case ${1-} in
            diff-snapshot|implement-guard)
                { [ ! /dev/fd/1 -ef "$0" ] && (: 3>&1) &&
                    { [ -e /proc/self/fd ] || [ ! -e /dev/fd/1 ] || (: 3>>/dev/fd/1); }; } 2>/dev/null ||
                    dwl_fail stdio '標準出力が閉じています。開いた状態で起動してください。' 1
                # 2>/dev/null を付けると、閉じた標準エラーが開いてしまい、確かめにならない。
                { [ ! /dev/fd/2 -ef "$0" ] && (: 3>&2) &&
                    { [ -e /proc/self/fd ] || [ ! -e /dev/fd/2 ] || (: 3>>/dev/fd/2); }; } ||
                    dwl_fail stdio '標準エラーが閉じています。開いた状態で起動してください。' 1
                ;;
        esac
        ;;
    *) dwl_fail engine 'DEV_WORKFLOW_ENGINE は未設定・legacy・rust のいずれかにしてください。' 2 ;;
esac

# cd は子のシェルで行い、呼び出した人の作業場所と CDPATH を変えない。
case $0 in
    */*) dwl_parent=${0%/*}; [ -n "$dwl_parent" ] || dwl_parent=/ ;;
    *) dwl_parent=. ;;
esac
case $dwl_parent in /*) ;; *) dwl_parent=./$dwl_parent ;; esac
dwl_bundle=$(CDPATH='' cd -P "$dwl_parent" 2>/dev/null && pwd -P) ||
    dwl_fail location '入口の物理的な位置を読み取れません。' 1

if [ "$dwl_engine" = legacy ] && [ "$1" != resolve-task-dir ]; then
    # 直接の起動と同じ文になるように、物理パスにそろえて渡す。bash の版は旧版が確かめる。
    dwl_root=$(CDPATH='' cd -P "$dwl_bundle/../.." 2>/dev/null && pwd -P) ||
        dwl_fail location '入口の物理的な位置を読み取れません。' 1
    dwl_legacy=${dwl_root%/}/skills/do-task/scripts/$1.sh
    [ -f "$dwl_legacy" ] && [ -r "$dwl_legacy" ] ||
        dwl_fail legacy-script '旧版のスクリプトが無いか、読み取れません。' 1
    command -v bash >/dev/null 2>&1 || dwl_fail bash 'bash がありません。' 1
    shift
    exec bash "$dwl_legacy" "$@"
fi

if [ "$dwl_engine" = legacy ]; then
    dwl_legacy=$dwl_bundle/../../skills/create-task/scripts/resolve-task-dir.py
    [ -f "$dwl_legacy" ] && [ -r "$dwl_legacy" ] ||
        dwl_fail legacy-script '旧版のスクリプトが無いか、読み取れません。' 1
    command -v python3 >/dev/null 2>&1 || dwl_fail python 'python3 がありません。' 1
    shift
    exec python3 -B "$dwl_legacy" "$@"
fi

dwl_os=$(uname -s 2>/dev/null) || dwl_fail platform 'OS を読み取れません。' 1
dwl_cpu=$(uname -m 2>/dev/null) || dwl_fail platform 'CPU を読み取れません。' 1
case $dwl_os/$dwl_cpu in
    Linux/x86_64) dwl_relative=linux-x86_64/dev-workflow ;;
    Linux/aarch64|Linux/arm64) dwl_relative=linux-arm64/dev-workflow ;;
    Darwin/x86_64|Darwin/arm64) dwl_relative=macos-universal/dev-workflow ;;
    *) dwl_fail platform 'この OS と CPU の組み合わせは使えません。' 1 ;;
esac

case $dwl_os in
    Linux) dwl_version=$(uname -r 2>/dev/null) || dwl_fail os-version 'Linux カーネルの版を読み取れません。' 1 ;;
    Darwin) dwl_version=$(sw_vers -productVersion 2>/dev/null) || dwl_fail os-version 'macOS の版を読み取れません。' 1 ;;
esac
# 数字をシェルの式として評価しない。Linux の配布元による接尾辞も許す。
if ! printf '%s\n' "$dwl_version" | LC_ALL=C awk -v os="$dwl_os" '
    NR != 1 { bad = 1 }
    {
        if (os == "Linux") {
            if ($0 !~ /^[0-9]+\.[0-9]+(\.[0-9]+)*([-+][a-zA-Z0-9_.+-]*)?$/) bad = 1
            split($0, parts, /[.+-]/)
            if (parts[1] + 0 < 5 || (parts[1] + 0 == 5 && parts[2] + 0 < 6)) bad = 1
        } else {
            if ($0 !~ /^[0-9]+(\.[0-9]+)*$/) bad = 1
            split($0, parts, /\./)
            if (parts[1] + 0 < 11) bad = 1
        }
    }
    END { if (bad || NR != 1) exit 1 }
' 2>/dev/null; then
    dwl_fail os-version 'OS の版を確認できないか、下限未満です。Linux 5.6 以上・macOS 11 以上が必要です。' 1
fi

dwl_checksums=$dwl_bundle/SHA256SUMS
if [ -L "$dwl_checksums" ] || [ ! -f "$dwl_checksums" ] || [ ! -r "$dwl_checksums" ]; then
    dwl_fail manifest 'SHA256SUMS はリンクでない、読み取り可能な通常ファイルが必要です。' 1
fi
for dwl_directory in linux-x86_64 linux-arm64 macos-universal; do
    if [ -L "$dwl_bundle/$dwl_directory" ] || [ -L "$dwl_bundle/$dwl_directory/dev-workflow" ]; then
        dwl_fail symlink '配布物内の OS と CPU のフォルダ・実行ファイルにリンクは使えません。' 1
    fi
done
dwl_binary=$dwl_bundle/$dwl_relative
if [ ! -f "$dwl_binary" ] || [ ! -x "$dwl_binary" ]; then
    dwl_fail binary '選んだ実行ファイルが無いか、通常ファイルでないか、実行できません。' 1
fi

# 固定 3 行の合計は 278 バイト。awk が区別しない末尾改行の欠落も拒否する。
dwl_size=$(wc -c < "$dwl_checksums" 2>/dev/null) || dwl_fail manifest 'SHA256SUMS を読み取れません。' 1
if ! [ "$dwl_size" -eq 278 ] 2>/dev/null; then
    dwl_fail manifest 'SHA256SUMS は固定の 3 行・小文字 SHA256・空白 2 個・LF の形が必要です。' 1
fi
dwl_expected=$(LC_ALL=C awk -v selected="$dwl_relative" '
    BEGIN {
        paths[1] = "linux-x86_64/dev-workflow"
        paths[2] = "linux-arm64/dev-workflow"
        paths[3] = "macos-universal/dev-workflow"
    }
    {
        hash = substr($0, 1, 64)
        if (NR > 3 || length($0) != 66 + length(paths[NR]) ||
            hash ~ /[^0-9a-f]/ || substr($0, 65) != "  " paths[NR]) bad = 1
        if (paths[NR] == selected) selected_hash = hash
    }
    END {
        if (bad || NR != 3 || length(selected_hash) != 64) exit 1
        print selected_hash
    }
' "$dwl_checksums" 2>/dev/null) ||
    dwl_fail manifest 'SHA256SUMS は固定の 3 行・小文字 SHA256・空白 2 個・LF の形が必要です。' 1

if [ "$dwl_os" = Linux ] && command -v sha256sum >/dev/null 2>&1; then
    dwl_hash_tool=sha256sum
elif [ "$dwl_os" = Darwin ] && command -v shasum >/dev/null 2>&1; then
    dwl_hash_tool=shasum
elif command -v openssl >/dev/null 2>&1; then
    dwl_hash_tool=openssl
else
    dwl_fail hash-tool 'SHA256 の道具がありません。Linux は sha256sum、Mac は shasum、代わりに openssl が必要です。' 1
fi

dwl_hash_input() {
    case $dwl_hash_tool in
        sha256sum) sha256sum ;;
        shasum) shasum -a 256 ;;
        openssl) openssl dgst -sha256 ;;
    esac
    dwl_hash_status=$?
    # POSIX sh のパイプでも道具の終了結果を確かめる。出力はシェル変数に
    # 入れず、そのまま awk へ渡す(NUL や余分な末尾改行を取り除かない)。
    printf '\nlaunch-status:%s\n' "$dwl_hash_status"
}
dwl_actual=$(dwl_hash_input 2>/dev/null < "$dwl_binary" | LC_ALL=C awk -v tool="$dwl_hash_tool" '
    NR == 1 {
        if (tool == "openssl") {
            if ($0 !~ /^SHA(2-)?256\(stdin\)= /) bad = 1
            sub(/^SHA(2-)?256\(stdin\)= /, "")
            hash = $0
        } else {
            if (substr($0, 65) != "  -" && substr($0, 65) != " *-") bad = 1
            hash = substr($0, 1, 64)
        }
        if (length(hash) != 64 || hash ~ /[^0-9a-fA-F]/) bad = 1
    }
    NR == 2 {
        if ($0 == "") gap = 1
        else if ($0 == "launch-status:0") success = 1
        else bad = 1
    }
    NR == 3 {
        if (gap && $0 == "launch-status:0") success = 1
        else bad = 1
    }
    NR > 3 { bad = 1 }
    END {
        if (bad || !success) exit 1
        print tolower(hash)
    }
' 2>/dev/null) || dwl_fail hash 'SHA256 の計算に失敗したか、道具の出力が不正です。' 1
if [ "$dwl_actual" != "$dwl_expected" ]; then
    dwl_fail hash-mismatch '実行ファイルの SHA256 が SHA256SUMS と一致しません。確認済みの配布物を入れ直してください。' 1
fi

# 引数の境界・作業場所・標準入出力・実行後の終了結果をそのまま渡す。
exec "$dwl_binary" "$@"
