#!/usr/bin/env python3
"""R4X-4専用。bash 5.2.21 の字の扱いと、Rust の `bash_text`(`review_agent_contract --r4x4-bash-text`)を突き合わせる。

使い方(どちらか 1 つを付ける):
  check_bash_text.py --fixture <review_agent_contract の絶対パス> --bash <bash の絶対パス>
      その場で bash を流して比べる。Mac では `--write-mac <JSON>` を足すと、bash の結果を JSON に書く。
  check_bash_text.py --fixture <…> --expected <JSON>
      Mac だけ。bash を流さず、`--write-mac` で書いた結果と比べる。

比べる物:
- 値ごとの 4 つ: `read -r -a` の語と終了値・`case` の `[[:space:]]`・`${#x}`・`cd` の失敗の文の名前。
  値は、1〜2 バイトの全部・3 バイト以上の代表・固定した種のランダムな値・旧版の `SCHEMA_BLOCK`。
- 文字コードの決め方: `LC_ALL`・`LC_CTYPE`・`LANG`・`LC_TIME` の組ごとに、両方を起動する。bash は名前を出せないので、
  先に測った目印(`MARK`)で見分ける。
- `set -u` の下の `"$v・"` と `"$v。"`: UTF-8 と EUC-JP で `unbound variable` になれば不合格(旧版の 273・713 行に効く)。
  Mac の UTF-8 では必ず `unbound variable` になる(実測。この字面のための認めた差)ので、ならなければ不合格にする。
- Mac の EUC-JP(`ja_JP.eucJP`)は、値を突き合わせない。旧版のスクリプトを bash が読めず(437 行の構文エラー)、Rust も
  終了値 20 で止まるため。代わりに、旧版を `bash -n` で読むと終了値 2 になることと、Rust が止まることを確かめる。
- Mac の選び方は、bash の結果が決まった規則(`mac_choice`。Mac で変数の組ごとに測った表と同じ)と同じことも確かめる。
- 動かさない文字コード(Linux だけ): Rust が、決まった文と終了値 20 で止まること。
- 文字コードの別名(Linux だけ。`zh_CN` のフォルダだけの所の `zh_CN.CP936` など): 固定のケースと、Rust の別名の表の全部・
  この機械の gconv の一覧にある名前の全部で、「入っている」と決める名前が bash と同じこと。
  壊れたデータ(切り詰め・0 バイト・印だけ)を調べたら、Rust が「壊れているか、この機械の glibc に合わない」の文で止まること。
  旧版と違ってよいのは `ALIAS_STOPS` の件(止まる側)だけ。
- 文字コードの名前が空のデータ(Linux だけ): 種類ごとに空にした物と `i18n_ctype` で、文字コードと警告の有無を比べる。
  `LC_CTYPE` の名前が空なら Rust は止まる。
- 標準の置き場(`/usr/lib/locale`)が空のとき(Linux だけ): LOCPATH の正しいデータで、bash と同じ文字コードになること。
  機械の glibc と項目の数の合わないデータなら、Rust が止まること。
  `mycli \xe3<改行>--ro x` と `--ro` を、旧版の `review-agent.sh --dry-run` と Rust の両方へ渡し、旧版が C で読んで
  終了値 5 で止まるときに、Rust が進まないこと。
  利用者とマウントの名前空間(`unshare -rm`)の中で、置き場に空の tmpfs を重ねる。作れなければ不合格。

地域設定は、Linux では作業フォルダの中で localedef で作り、LOCPATH で両方へ渡す。Mac では OS に入っている名前を使う。
作業フォルダは、環境変数 `R4X4_WORK`(無ければ一時フォルダの置き場)の下に作り、終わりに消す。
最後の行は `合格: <N> 件(不一致 0 件)` か `不合格: …`。件数が決まった数と違えば不合格にする。
"""
import argparse
import concurrent.futures
import hashlib
import itertools
import json
import os
from pathlib import Path
import platform
import random
import re
import shutil
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
OLD = ROOT / 'plugins/dev-workflow/skills/do-task/scripts/review-agent.sh'
ALIAS_SOURCE = ROOT / 'native/crates/cli/src/commands/implement_agent/locale.rs'
LINUX = sys.platform.startswith('linux')
MAC = sys.platform == 'darwin'
BASH_VERSION = '5.2.21'
# 決まった件数。値・地域設定・環境の組を変えたら、数え直して直す。
EXPECTED_COUNT = {'linux': 1535281, 'mac': 1099739}
JOBS = 4
TIMEOUT = 300
CHUNK = 4000
STOP_EXIT = 20
MAC_STOPPED = 'eucJP'      # Mac の Rust が止まる文に出る、EUC-JP のデータの名前
STOP_TEXT = ("ERROR [codeset] この地域設定の文字コード '{}' では動かない。UTF-8 の地域設定を付けて実行する"
             '(例: LC_ALL=C.UTF-8。Mac は LC_ALL=en_US.UTF-8)\n')
# 名前が空のときの文: データの名前だけが空・データが壊れているか機械に合わない。
NAMELESS_TEXT = ('ERROR [codeset] この地域設定のデータには文字コードの名前が無いので動かない。UTF-8 の地域設定を付けて実行する'
                 '(例: LC_ALL=C.UTF-8。Mac は LC_ALL=en_US.UTF-8)\n')
UNUSABLE_TEXT = ('ERROR [codeset] 地域設定のデータが壊れているか、この機械の glibc に合わないので動かない。機械に合う地域設定を '
                 '/usr/lib/locale に入れて LOCPATH を外すか、LC_ALL=C を付けて実行する\n')
CHECKS = ('read', '空白', '文字数', 'cdの文')
# 文字コードの名前(Rust の出す名前)ごとの、使う地域設定の名前。
NAMES = {
    'linux': {'ASCII': 'C', 'UTF-8': 'C.UTF-8', 'EUC-JP': 'ja_JP.eucJP', 'ISO-8859-1': 'en_US.ISO-8859-1'},
    'mac': {'ASCII': 'C', 'UTF-8': 'en_US.UTF-8', 'EUC-JP': 'ja_JP.eucJP', 'ISO-8859-1': 'en_US.ISO8859-1'},
}
# Linux で作る地域設定: (名前, 元, 文字コード)。
OTHER_ISO = [n for n in range(2, 17) if n != 12]
STOPPED = [('zh_CN.gbk', 'zh_CN', 'GBK'), ('ja_JP.sjis', 'ja_JP', 'SHIFT_JIS'), ('ru_RU.koi8r', 'ru_RU', 'KOI8-R'),
           ('ko_KR.euckr', 'ko_KR', 'EUC-KR'), ('bg_BG.cp1251', 'bg_BG', 'CP1251')]
BUILT = ([('ja_JP.eucJP', 'ja_JP', 'EUC-JP'), ('ja_JP', 'ja_JP', 'EUC-JP'), ('en_US', 'en_US', 'ISO-8859-1'),
          ('en_US.ISO-8859-1', 'en_US', 'ISO-8859-1')]
         + [(f'en_US.ISO-8859-{n}', 'en_US', f'ISO-8859-{n}') for n in OTHER_ISO] + STOPPED)

# 別名を調べるときの地域設定。文字コードをフォルダの名前に書かない: (名前, 元, 文字コード)。
ALIAS_BUILT = [('ja_JP', 'ja_JP', 'EUC-JP'), ('en_US', 'en_US', 'ISO-8859-1'), ('zh_CN', 'zh_CN', 'GBK'),
               ('de_DE', 'de_DE', 'UTF-8'), ('ja_JP.eucjp@f', 'ja_JP', 'EUC-JP'), ('en_US.iso88591@f', 'en_US', 'ISO-8859-1'),
               ('de_DE.utf8@f', 'de_DE', 'UTF-8'), ('ja_JP.UTF-8@g', 'ja_JP', 'UTF-8')]
# 壊れたデータ: フォルダの名前 → (元のフォルダ, 種類, 残す長さ)。60,000 と 1,000 は、文字コードの名前は読めるが、
# 後ろの項目がファイルの外を指す長さ。4 は印だけ。
BROKEN = {f'x{letter}_{category[3:]}': (source, category, size)
          for source, letters in (('ja_JP', 'abc'), ('en_US', 'def'))
          for category, middle in (('LC_CTYPE', 60000), ('LC_TIME', 1000))
          for letter, size in zip(letters, (middle, 0, 4))}
# 一番後ろの項目の位置で切った物(glibc は受ける)と、その 1 バイト前で切った物(受けない)。
EDGE = {'xg_EDGE': ('LC_CTYPE', 0), 'xh_EDGE': ('LC_CTYPE', -1), 'xi_EDGE': ('LC_TIME', 0), 'xj_EDGE': ('LC_TIME', -1)}
# 別の版の glibc の形: フォルダの名前 → (元のフォルダ, 種類, 項目の数)。glibc は、自分の版と数の違うデータを受けない。
# `LC_TIME` は 2.17 と 2.26 が 111、2.27 から後が 159。
COUNTS = {'xk_COUNT': ('ja_JP', 'LC_TIME', 111), 'xl_COUNT': ('ja_JP', 'LC_TIME', 160), 'xm_COUNT': ('ja_JP', 'LC_CTYPE', 85),
          'xn_COUNT': ('de_DE', 'LC_TIME', 111), 'xo_COUNT': ('de_DE', 'LC_NUMERIC', 7), 'xp_COUNT': ('de_DE', 'LC_CTYPE', 85)}
# 文字コードの名前の項目の番号(`langinfo.h`)。
CODESET_INDEX = {'LC_CTYPE': 14, 'LC_NUMERIC': 5, 'LC_TIME': 110, 'LC_COLLATE': 18, 'LC_MONETARY': 45, 'LC_MESSAGES': 4,
                 'LC_PAPER': 2, 'LC_NAME': 6, 'LC_ADDRESS': 12, 'LC_TELEPHONE': 4, 'LC_MEASUREMENT': 1,
                 'LC_IDENTIFICATION': 15}
# `ja_JP` のデータの、文字コードの名前だけを空にした物: フォルダの名前 → 種類(`xm_NONAME` は 12 種類とも)。
NONAME = {**{f'x{letter}_NONAME': [category] for letter, category in zip('abcdefghijkl', CODESET_INDEX, strict=True)},
          'xm_NONAME': list(CODESET_INDEX)}
# 標準の置き場を空にして比べる件: (別名のフォルダの名前, 文字コード)。
EMPTY_CASES = [('de_DE', 'UTF-8'), ('ja_JP', 'EUC-JP')]
# 標準の置き場を空にして、機械の glibc と項目の数の合わないデータを使う件: (変数, フォルダ, bash の (文字コード, 警告))。
EMPTY_STOPS = [('LANG', 'xk_COUNT', ('ASCII', False)), ('LANG', 'xn_COUNT', ('ASCII', False)),
               ('LC_ALL', 'xk_COUNT', ('EUC-JP', True))]
# 標準の置き場を空にして、`SPLIT_ARGV` を流す件: (LANG のフォルダ, 旧版の終わり方, Rust の終わり方)。
# 終わり方は (終了値, ログを作ったか, `ERROR` の行の頭)。C なら `\xe3` の後の改行で切れるので、`--ro` が argv に無い。
SPLIT_ARGV = ['--dry-run', '--runner', 'my', '--command', b'mycli \xe3\n--ro x', '--readonly-flag', '--ro']
SPLIT_PASS = (0, True, '')
SPLIT_CASES = [('de_DE', SPLIT_PASS, SPLIT_PASS), ('ja_JP', SPLIT_PASS, SPLIT_PASS),
               ('xk_COUNT', (5, True, 'ERROR [no-readonly]'), (STOP_EXIT, False, 'ERROR [codeset]')),
               ('xn_COUNT', (5, True, 'ERROR [no-readonly]'), (STOP_EXIT, False, 'ERROR [codeset]'))]
# 標準の置き場を空にしてから、残りの引数を起動する前置き。空にできなければ終了値 97。
EMPTY_EXIT = 97
EMPTY_STANDARD = ['unshare', '-rm', 'sh', '-c',
                  'mount -t tmpfs r4x4-no-locale /usr/lib/locale && [ -z "$(ls -A /usr/lib/locale)" ] || exit 97; exec "$@"',
                  'r4x4-empty-standard']
# 動かす文字コードごとの、別名を全部試すフォルダの名前。
SWEEP = {codeset: f'x{chr(ord("a") + index)}_SWEEP' for index, codeset in enumerate(
    ['UTF-8', 'ANSI_X3.4-1968', 'EUC-JP', 'ISO-8859-1', *(f'ISO-8859-{n}' for n in OTHER_ISO)])}

# 別名の固定のケースのうち、Rust が止まる件: (文に出る文字コードの名前, bash が使った文字コード)。
# この一覧の外の件が止まるか、一覧の件が止まらなければ不合格。
ALIAS_STOPS = {
    # bash も、動かさない文字コードを使う件。
    'LC_ALL=zh_CN': ('GBK', 'GBK'),
    'LC_ALL=zh_CN.GBK': ('GBK', 'GBK'),
    'LC_ALL=zh_CN.gbk': ('GBK', 'GBK'),
    'LC_ALL=zh_CN.CP936': ('GBK', 'GBK'),
    'LC_ALL=zh_CN.MS936': ('GBK', 'GBK'),
    'LANG=zh_CN.CP936': ('GBK', 'GBK'),
    'LC_ALL=zh_CN.GB+K': ('GBK', 'GBK'),
    # 認めた差: bash は動かす文字コードで進むのに、Rust は「入っている」かを決められないので止まる件。
    'LC_ALL=zh_CN.foo': ('GBK', 'ASCII'),
    'LC_ALL=zh_CN.G-B-K': ('GBK', 'ASCII'),
    'LC_CTYPE=zh_CN.foo': ('GBK', 'ASCII'),
    'LC_CTYPE=ja_JP LC_TIME=zh_CN.foo': ('GBK', 'ASCII'),
    'LC_CTYPE=ja_JP LANG=zh_CN.foo': ('GBK', 'ASCII'),
    'LC_CTYPE=ja_JP LC_TIME=zh_CN.CP936': ('GBK', 'EUC-JP'),
    'LC_CTYPE=ja_JP LANG=zh_CN.CP936': ('GBK', 'EUC-JP'),
}
GBK_MARK = '3,0,1'

READ_SCRIPT = r'''
for v in "$@"; do
  T=(); read -r -a T <<<"$v"; printf 'r%s' $?
  for t in ${T[@]+"${T[@]}"}; do printf '\n%s' "$t"; done; printf '\0'
  case "$v" in *[[:space:]]*) printf 'S\0' ;; *) printf 'N\0' ;; esac
  printf '%s\0' "${#v}"
done
'''
CD_SCRIPT = 'for n in "$@"; do cd "$n"; done 2>&1'
CD_LINE = re.compile(rb'x: line 1: cd: (.*): (?:No such file or directory|File name too long|Illegal byte sequence)',
                     re.DOTALL)
# 目印: A4 A2 E3 81 82 の文字数・E9 が英字か・A4 A2 の文字数。最後の 1 つは、EUC-JP の割り当てを確かめない libc で
# UTF-8 と EUC-JP の前の 2 つが同じになっても見分けるため。
MARK = r'''x=$'\xa4\xa2\xe3\x81\x82'; y=$'\xa4\xa2'
case $'\xe9' in [[:alpha:]]) a=1 ;; *) a=0 ;; esac; printf '%s,%s,%s' "${#x}" "$a" "${#y}"'''
UNBOUND = {'・': 'set -u; v=1; echo "$v・"', '。': 'set -u; v=1; echo "$v。"'}


class Failure(Exception):
    """合格にできない前提の崩れ。"""


# ---- 値 ----

def schema_block():
    """旧版の `SCHEMA_BLOCK` の中身(コマンド置換なので末尾の改行は無い)。"""
    data = OLD.read_bytes()
    head = b"SCHEMA_BLOCK=\"$(cat <<'SCHEMA_EOF'\n"
    if data.count(head) != 1:
        raise Failure('旧版の SCHEMA_BLOCK の始まりが 1 つでない')
    return data.split(head)[1].split(b'\nSCHEMA_EOF\n')[0]


def representatives():
    """3 バイト以上の字の境目・空白の字・切れた字と、その後ろに改行や `\\` が続く値。"""
    spaces = [0x85, 0xa0, 0x1680, 0x180e, *range(0x2000, 0x200c), 0x2028, 0x2029, 0x202f, 0x205f, 0x2060, 0x3000, 0xfeff]
    chars = [chr(code).encode() for code in spaces + [0x378, 0x3042, 0xd7ff, 0xe000, 0xfffd, 0xffff, 0x1f600, 0x10fffd,
                                                      0x10ffff]]
    chars += [bytes.fromhex(text) for text in (
        'e09fbf e0a080 ed9fbf eda080 edbfbf efbfbf f08fbfbf f0908080 f48fbfbf f4908080 f5808080 f7bfbfbf '
        'f887bfbfbf f888808080 fbbfbfbfbf fc83bfbfbfbf fc8480808080 fdbfbfbfbfbf fe808080 ff808080 '
        'a1a1 a4a2 a4f3 a4f4 a9a1 b0a1 cfd3 cfd4 f4a6 f4a7 fea1 a0a1 8eb1 8edf 8ee0 8fa1a1 8fa2af 8fa2ae 8fb0a1 '
        '8fede3 8fede4 8feea1 8580 85a1a1 a1a185 8d90 e9 a0').split()]
    values = []
    for char in chars:
        pieces = [char[:cut] for cut in range(1, len(char) + 1)]
        for piece in pieces:
            for value in (piece, piece + b'\n--ro', piece + b'\n' + piece + b'\nz', b'foo ' + piece, piece + b' --ro',
                          piece + b'\\', b'\\' + piece, piece + b'\\' + char, char + b'\\' + piece, piece + b'\t\n',
                          b'a' + char + piece, piece + b'/' + char, piece + b"'",
                          piece + b'\x01 --ro', piece + b'\x7f --ro', piece + b'\x01 --ro \x7f', b'\x01 ' + piece + b'\x7f'):
                values.append(value)
    values += [b'', b' ', b'\n', b'\n\n', b'a b\nc d', b' \t a \t', b'/', b"it's $x `y` @", b'\\', b'\\\\ ']
    values += [b'\x01', b'\x7f', b'\x01 \x7f', b'\x01\x7f \x7f\x01', b'\x7f\x7f',
               b'\x85\xa1\\\\\xa1\x85\x81', b'\x85\xa1\\\\\xa1\x85\x81\xa4\xa2']
    return list(dict.fromkeys(values))


def random_values(seed, kind, count=3000):
    """種を決めたランダムな値。`kind` は、多くする物(`\\` と切れた字か、bash の内部の印と同じ `01`・`7F`)。"""
    source = random.Random(seed)
    if kind == '印':
        parts = [bytes.fromhex(t) for t in '01 01 7f 7f 20 20 09 0a 61 5c e3 e381 e38182 8f 8fb0 a4 a4a2 f8 c2 ff 85'.split()]
    elif kind == '区切り':
        parts = [b'\\'] * 6 + [bytes.fromhex(t) for t in (
            '61 e38080 e28083 a1a1 a1a1 e3 81 e381 f09f b0 a1 f9 8f 8fb0 ff 80 85 a0 c2a0 0a 20').split()]
    else:
        parts = ([bytes([byte]) for byte in range(0x80, 0x100)]
                 + [b'a', b'-', b' ', b'\t', b'\n', b'0', b'1', b'\\', b'@', b'|'] * 9
                 + [bytes.fromhex(t) for t in 'e38080 e38182 e28083 a1a1 a4a2 b0a1 8fb0a1 a9a1 f4a7 c285 c2a0'.split()] * 6)
    return [b''.join(source.choice(parts) for _ in range(source.randint(1, 7))) for _ in range(count)]


def blocks(codeset):
    """文字コードごとの (塊の名前, 値の並び)。固定期待は塊ごとに持つ。"""
    single = [bytes([a]) for a in range(1, 256)]
    if codeset.startswith('ISO-8859-') and codeset != 'ISO-8859-1':
        return [('1 バイト', single), ('ランダム', random_values(3, '', 300))]
    out = [('代表', representatives()), ('SCHEMA_BLOCK', [schema_block()]), ('1 バイト', single)]
    out += [(f'2 バイト {a:02x}', [bytes([a, b]) for b in range(1, 256)]) for a in range(1, 256)]
    out += [('ランダム', random_values(1, '')), ('ランダム(切れた字と \\)', random_values(2, '区切り', 10000)),
            ('ランダム(切れた字と 01・7F)', random_values(4, '印', 10000))]
    if codeset == 'EUC-JP':
        out += [(f'3 バイト 8f {b:02x}', [bytes([0x8f, b, c]) for c in range(0xa0, 0x100)]) for b in range(0xa0, 0x100)]
    return out


def cd_name(value):
    return b'/none/' + value.replace(b'/', b'')


def input_digest(system):
    """値と環境の組の確認用の値(固定期待が、今の値で測った物かを確かめる)。"""
    digest = hashlib.sha256()
    for codeset in codesets(system):
        for name, values in blocks(codeset):
            digest.update(repr((codeset, name, values)).encode())
    digest.update(repr((combos(system), READ_SCRIPT, CD_SCRIPT, MARK, sorted(UNBOUND.items()))).encode())
    return digest.hexdigest()


def codesets(system):
    """値を突き合わせる文字コード。Mac の EUC-JP は、旧版も Rust も動かないので入れない。"""
    if system == 'mac':
        return [name for name in NAMES[system] if name != 'EUC-JP']
    return [*NAMES[system], *(f'ISO-8859-{n}' for n in OTHER_ISO)]


def locale_name(system, codeset):
    return NAMES[system].get(codeset) or f'en_US.{codeset}'


# Mac で使う名前の文字コード(OS に入っている物)。`UTF-8` は `LC_CTYPE` の種類だけが入っているので、`LC_ALL` では使えない。
MAC_INSTALLED = {**{name: codeset for codeset, name in NAMES['mac'].items()}, 'POSIX': 'ASCII', 'en_US': 'UTF-8', 'ja_JP': 'UTF-8',
                 'ja_JP.UTF-8': 'UTF-8', 'C.UTF-8': 'UTF-8', 'zh_CN.GBK': 'GBK', 'ja_JP.SJIS': 'SHIFT_JIS'}


def mac_choice(pairs):
    """Mac の bash 5.2.21 が使う文字コード(bash に入る gettext の libintl の `setlocale` の規則。Mac で変数の組ごとに測った)。
    空の値は無いのと同じ。`LC_ALL` が在れば、入っていればその値、なければ UTF-8。無ければ、`LC_CTYPE`・`LANG` の順で、`LC_CTYPE` の
    種類が入っている最初の値。どれも無ければ UTF-8。"""
    values = {name: value for name, value in dict(pairs).items() if value}
    if 'LC_ALL' in values:
        return MAC_INSTALLED.get(values['LC_ALL'], 'UTF-8')
    known = {**MAC_INSTALLED, 'UTF-8': 'UTF-8'}
    return next((known[values[name]] for name in ('LC_CTYPE', 'LANG') if values.get(name) in known), 'UTF-8')


def joined(skip=''):
    """glibc の `setlocale(LC_ALL, …)` が受ける、種類ごとの名前をつないだ形。"""
    return ';'.join(f'LC_{key}=' + ('C.UTF-8' if key == 'CTYPE' else 'C') for key in (
        'CTYPE NUMERIC TIME COLLATE MONETARY MESSAGES PAPER NAME ADDRESS TELEPHONE MEASUREMENT IDENTIFICATION').split()
        if key != skip)


def combos(system):
    """環境の組(並びも変える)。値は、未設定・空・入っている名前・`LC_CTYPE` だけの名前・入っていない名前。"""
    names = NAMES[system]
    values = [None, '', 'C', names['UTF-8'], names['EUC-JP'], 'en_US', 'UTF-8', 'xx_NONE.none']
    if system == 'mac':
        # Mac の `en_US` は、入っていても文字コードの決まり方が版で違いうるので、名前の決まった物も足す。
        values.insert(6, names['ISO-8859-1'])
    keys = ('LC_ALL', 'LC_CTYPE', 'LANG', 'LC_TIME')
    out = []
    for chosen in itertools.product(values, values, values, [None, 'xx_NONE.none', 'C']):
        pairs = [(key, value) for key, value in zip(keys, chosen) if value is not None]
        out += [pairs, pairs[::-1]] if len(pairs) > 1 else [pairs]
    extra = ['POSIX', 'C.utf8', 'C.UTF-8', 'ja_JP', 'ja_JP.EUC-JP', 'en_US.iso88591', 'en_US.UTF-8@x',
             'ja_JP.UTF-8', 'ja.eucJP', 'ja_JP.eucJP@x', 'ISO-8859-1', 'japanese.euc', 'ja_JP.ujis', 'JAPANESE',
             joined(), joined('PAPER')] if system == 'linux' else [
        'POSIX', 'ja_JP.UTF-8', 'ja_JP', 'C.UTF-8']
    return out + [[(key, value)] for key in keys[:3] for value in extra]


def alias_cases():
    """別名の固定のケース: (環境の組, LOCPATH を付けるか)。付けないときは、機械に入っている物(archive を含む)を使う。"""
    def group(base, codesets, folder=True):
        return [([('LC_ALL', base + (f'.{name}' if name else ''))], folder) for name in codesets]

    out = group('ja_JP', ['', 'eucJP', 'EUC-JP', 'eucjp', 'EUCJP', 'ujis', 'EUC_JP', 'e-u-c-jp', 'EU-CJP', 'UTF-8', 'foo'])
    out += group('en_US', ['', 'ISO-8859-1', 'latin1', 'L1', 'iso88591', 'ISO8859-1', 'ISO_8859-1', 'CP819', 'ISO8859_1',
                           'latin-1', '88591', 'ISO-88591', 'latin2', 'UTF-8', 'foo'])
    out += group('zh_CN', ['', 'GBK', 'gbk', 'CP936', 'MS936', 'foo', 'UTF-8', 'eucJP', 'G-B-K'])
    out += group('de_DE', ['', 'UTF-8', 'utf8', 'UTF8', 'utf-8', 'UTF_8', 'U-TF8', 'ISO-8859-1', 'foo'])
    out += [([('LC_ALL', name)], True) for name in (
        # フォルダの名前に文字コードがある物。
        'ja_JP.eucjp@f', 'ja_JP.EUC-JP@f', 'ja_JP.EUC_JP@f', 'en_US.iso88591@f', 'en_US.ISO-8859-1@f', 'en_US.ISO8859_1@f',
        'de_DE.UTF-8@f', 'de_DE.utf8@f', 'de_DE.UTF_8@f',
        # 普通の設定。C.UTF-8 は、フォルダが無ければ入っていない。
        'C', 'POSIX', 'C.UTF-8', 'C.utf8', 'xx_NONE', 'xx_NONE.UTF-8', )]
    for name in ('C', 'POSIX', 'C.UTF-8', 'C.utf8', 'C.UTF8', 'C.utf-8', 'C.UTF_8', 'en_US.UTF-8', 'en_US.utf8', 'ja_JP',
                 'ja_JP.UTF-8', 'ja_JP.utf8', 'ja_JP.UTF8', 'ja_JP.UTF_8', 'ja_JP.eucJP', 'xx_NONE.UTF-8'):
        out.append(([('LC_ALL', name)], False))
    # 記号の入った名前。glibc は、英数字と `_ - . , : /` のほかを捨ててから比べる。
    out += group('C', ['UTF+-8', 'UTF-8 ', 'utf8!', 'あUTF-8', 'UTF-8,', 'UTF:8', 'U/TF-8', 'UTF-8/', 'UTF-8//',
                       'UTF-8//TRANSLIT', '+'], False)
    out += group('de_DE', ['UTF+-8', 'UTF-8 ', 'utf8!', 'あUTF-8', 'UTF-8,', 'UTF:8', 'U/TF-8', 'UTF-8/', 'UTF-8//'])
    out += group('ja_JP', ['EUC+-JP', 'E!U!C-JP', 'EUC-JP//', 'UTF+-8', '+', '!!'])
    out += group('zh_CN', ['GB+K', 'UTF+-8', '+'])
    # LC_CTYPE のほかの種類や、使わない変数が、決められない名前のとき。
    out += [(pairs, True) for pairs in (
        [('LC_CTYPE', 'ja_JP'), ('LC_TIME', 'zh_CN.foo')], [('LC_CTYPE', 'ja_JP'), ('LC_TIME', 'zh_CN.CP936')],
        [('LC_CTYPE', 'ja_JP'), ('LC_TIME', 'zh_CN.UTF-8')],
        [('LC_CTYPE', 'ja_JP'), ('LANG', 'zh_CN.foo')], [('LC_CTYPE', 'ja_JP'), ('LANG', 'zh_CN.CP936')],
        [('LC_CTYPE', 'zh_CN.CP936'), ('LC_TIME', 'xx_NONE')],
        [('LC_CTYPE', 'zh_CN.foo')], [('LANG', 'zh_CN.CP936')], [('LC_ALL', 'ja_JP'), ('LANG', 'zh_CN.foo')],
        [('LC_CTYPE', 'zh_CN.UTF-8'), ('LANG', 'ja_JP')])]
    # 一部の種類だけが使えない名前(`LC_CTYPE` は使える)。
    for name in ('xd_MIX', 'xd_MIX.eucJP', 'xe_NOTIME', 'xe_NOTIME.ujis'):
        out += [([('LC_ALL', name), *rest], True) for rest in (
            [], [('LC_CTYPE', '')], [('LC_CTYPE', 'C')], [('LC_CTYPE', 'ja_JP')], [('LANG', 'en_US')])]
        out += [([(key, name)], True) for key in ('LANG', 'LC_CTYPE')]
    return out


def broken_cases():
    """壊れたデータのケース: (環境の組, bash が使う文字コード, Rust が止まるか)。`LOCPATH` は別名のフォルダ。"""
    out = []
    for name, (source, category, _) in {**BROKEN, **COUNTS}.items():
        codeset = {'ja_JP': 'EUC-JP', 'en_US': 'ISO-8859-1', 'de_DE': 'UTF-8'}[source]
        time = category != 'LC_CTYPE'
        # LC_CTYPE のほかの種類だけが壊れた LC_ALL では、bash は LC_CTYPE だけを同じ名前にする。
        alone = codeset if time else 'ASCII'
        out += [([('LC_ALL', name)], alone, True), ([('LC_ALL', f'{name}.{codeset}')], alone, True),
                ([('LC_ALL', name), ('LC_CTYPE', 'C')], 'ASCII', True), ([('LANG', name)], 'ASCII', True),
                ([('LANG', name), ('LC_CTYPE', source)], 'ASCII' if time else codeset, True),
                ([(category, name), ('LC_CTYPE' if time else 'LC_TIME', source)], 'ASCII', True),
                # 決めるときに見ない値の壊れでは止まらない。
                ([('LC_ALL', source), ('LANG', name)], codeset, False), ([('LC_ALL', 'C'), (category, name)], 'ASCII', False)]
        out.append(([('LC_CTYPE', name)], codeset, False) if time else ([('LC_ALL', f'{name}.UTF-8')], 'ASCII', True))
    for name, (category, offset) in EDGE.items():
        used = 'EUC-JP' if category == 'LC_TIME' or not offset else 'ASCII'
        out.append(([('LC_ALL', name)], used, bool(offset)))
    # 普通の地域設定は止まらない(機械に入っている archive の物は、`alias_cases` の LOCPATH を付けない件で見る)。
    out += [([('LC_ALL', name)], used, False) for name, used in (
        ('C', 'ASCII'), ('C.UTF-8', 'UTF-8'), ('ja_JP.UTF-8@g', 'UTF-8'), ('ja_JP.eucJP', 'EUC-JP'),
        ('en_US.ISO-8859-1', 'ISO-8859-1'))]
    return out


def noname_cases():
    """文字コードの名前が空のデータのケース: (LC_ALL の値, bash の (文字コード, 警告), Rust の文字コード。`None` は止まる)。"""
    out = []
    for name, categories in NONAME.items():
        # 指定が無ければ使える。LC_CTYPE の名前が空なら、bash はどの文字コードとも言えない(1 バイトずつ読む)ので、Rust は止まる。
        ctype = 'LC_CTYPE' in categories
        out.append((name, ('ASCII' if ctype else 'EUC-JP', False), None if ctype else 'EUC-JP'))
        # 指定が在れば、空の名前の種類は使えない。LC_CTYPE が使えれば、それだけが同じ名前になる。
        own = 'ASCII' if ctype else 'EUC-JP'
        out += [(f'{name}.eucJP', (own, True), own), (f'{name}.UTF-8', ('ASCII', True), 'ASCII'),
                (f'{name}.foo', ('ASCII', True), 'ASCII')]
    # 記号だけの指定は、捨てると空になる。空の名前とだけ同じ。
    out += [('xm_NONAME.+', ('ASCII', False), None), ('xb_NONAME.+', ('ASCII', True), 'ASCII')]
    # localedef が作る普通のデータで、LC_COLLATE の名前が空の物。
    out += [('i18n_ctype', ('UTF-8', False), 'UTF-8'), ('i18n_ctype.UTF-8', ('UTF-8', True), 'UTF-8'),
            ('i18n_ctype.foo', ('ASCII', True), 'ASCII')]
    return out


def alias_table():
    """Rust の別名の表(`CODESET_ALIASES`)。行ごとの名前の並び。"""
    source = ALIAS_SOURCE.read_text(encoding='utf-8')
    match = re.search(r'\nconst CODESET_ALIASES: &\[&\[&str\]\] = &\[\n(.*?)\n\];\n', source, re.DOTALL)
    rows = [re.findall(r'"([^"]+)"', row) for row in re.findall(r'&\[(.*?)\]', match.group(1), re.DOTALL)] if match else []
    if [row[0] for row in rows if row] != list(SWEEP):
        raise Failure(f'別名の表を読めない: {[row[:1] for row in rows]}')
    return rows


# ---- 両方の側 ----

def run(argv, env, data=None):
    try:
        return subprocess.run(argv, env=env, input=data if data is not None else b'', capture_output=True, timeout=TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Failure(f'{argv[0]} を流せない: {error}') from error


def run_empty(argv, env):
    """標準の置き場を空にして流す。空にできなければ不合格(未実施にして合格にはしない)。"""
    done = run([*EMPTY_STANDARD, 'true'], env)
    if done.returncode:
        raise Failure(f'未実施: 標準の置き場を空にできない(unshare -rm と tmpfs が要る): 終了値 {done.returncode} '
                      f'{done.stderr.decode(errors="replace").strip()[:200]}')
    done = run([*EMPTY_STANDARD, *argv], env)
    if done.returncode == EMPTY_EXIT:
        raise Failure('未実施: 標準の置き場を空にできない')
    return done


def run_split(command, base, name):
    """標準の置き場を空にして `SPLIT_ARGV` を流し、終わり方を返す。"""
    with tempfile.TemporaryDirectory(prefix='split-', dir=base['HOME']) as folder:
        folder = Path(folder)
        (folder / 'cwd').mkdir()
        (folder / 'prompt.md').write_bytes(b'x\n')
        tool = folder / 'mycli'
        tool.write_bytes(b'#!/bin/sh\nexit 0\n')
        tool.chmod(0o755)
        env = alias_env(base, [('LANG', name), ('PATH', f'{folder}:{base["PATH"]}')], True)
        done = run_empty([*command, *SPLIT_ARGV, '--prompt-file', str(folder / 'prompt.md'), '--cwd', str(folder / 'cwd'),
                          '--log-file', str(folder / 'log.md')], env)
        errors = [line for line in done.stderr.decode(errors='replace').splitlines() if line.startswith('ERROR')]
        return done.returncode, (folder / 'log.md').exists(), ' '.join(line.partition(']')[0] + ']' for line in errors)


def split_items(data, what):
    if not data.endswith(b'\0'):
        raise Failure(f'{what} の出力が NUL で終わらない: {data[-80:]!r}')
    return data[:-1].split(b'\0')


def alias_env(base, pairs, folder):
    """別名のケースの環境。`folder` が偽なら、機械に入っている地域設定を使う。"""
    env = {**base, **dict(pairs)}
    env.pop('LOCPATH')
    return {**env, 'LOCPATH': base['LOCPATH'] + '/alias'} if folder else env


class Bash:
    """bash の側。"""

    def __init__(self, path, base):
        self.path, self.base = str(path), base

    def version(self):
        return run([self.path, '-c', 'printf %s "$BASH_VERSION"'], dict(self.base)).stdout.decode()

    def values(self, name, values):
        env = dict(self.base, LC_ALL=name)
        out = []
        for start in range(0, len(values), CHUNK):
            part = values[start:start + CHUNK]
            done = run([self.path, '-c', READ_SCRIPT, 'x', *part], env)
            items = split_items(done.stdout, 'bash')
            if done.returncode or done.stderr or len(items) != 3 * len(part):
                raise Failure(f'bash の結果の形が違う({name}): {done.returncode} {len(items)} {done.stderr[:200]!r}')
            done = run([self.path, '-c', CD_SCRIPT, 'x', *map(cd_name, part)], env)
            # 名前の改行は `\n` と出るので、1 行が 1 件になる。
            lines = done.stdout.split(b'\n')
            if len(lines) != len(part) + 1 or lines[-1]:
                raise Failure(f'cd の文の行の数が違う({name}): {len(lines) - 1} 行・{len(part)} 件')
            shown = []
            for line in lines[:-1]:
                match = CD_LINE.fullmatch(line)
                if not match:
                    raise Failure(f'cd の文の形が違う({name}): {line!r}')
                shown.append(match.group(1))
            out += [tuple(items[3 * i:3 * i + 3]) + (shown[i],) for i in range(len(part))]
        return out

    def mark(self, pairs):
        done = run([self.path, '-c', MARK], {**self.base, **dict(pairs)})
        return done.stdout.decode(errors='replace')

    def choice(self, pairs, folder, start=run):
        """(目印, 警告が出たか)。"""
        done = start([self.path, '-c', MARK], alias_env(self.base, pairs, folder))
        return done.stdout.decode(errors='replace'), b'cannot change locale' in done.stderr

    def split(self, name):
        return run_split([self.path, str(OLD)], self.base, name)

    def accepted(self, folder, base, names):
        """1 つの bash の中で `LC_ALL` を替えて、警告の出ない名前を集める。"""
        script = 'for n in "$@"; do LC_ALL=C; printf "\\0%s\\0" "$n" >&2; LC_ALL=$n; done'
        done = run([self.path, '-c', script, 'x', *(f'{base}.{name}' for name in names)], alias_env(self.base, [], folder))
        items = done.stderr.split(b'\0')
        if done.returncode or len(items) != 1 + 2 * len(names):
            raise Failure(f'別名の一覧の測定の形が違う: {done.returncode} {len(items)}')
        return {name for name, text in zip(names, items[2::2], strict=True) if b'cannot change locale' not in text}

    def unbound(self, name, script):
        done = run([self.path, '-c', script], dict(self.base, LC_ALL=name))
        found = b'unbound variable' in done.stderr
        if not found and (done.returncode or not done.stdout.startswith(b'1')):
            raise Failure(f'set -u の測定の形が違う({name}): {done.returncode} {done.stdout!r} {done.stderr!r}')
        return found

    def syntax(self, name):
        """旧版のスクリプトを `bash -n` で読んだ (終了値, 437 行の知らせか)。"""
        done = run([self.path, '-n', str(OLD)], dict(self.base, LC_ALL=name))
        return [done.returncode, re.search(rb' 437\b', done.stderr) is not None]


class Fixture:
    """Rust の側(検査専用の入口)。"""

    def __init__(self, path, base):
        self.path, self.base = str(path), base

    def start(self, pairs, data=b''):
        return run([self.path, '--r4x4-bash-text'], {**self.base, **dict(pairs)}, data)

    def values(self, name, values):
        """(文字コードの名前, 値ごとの 4 つ組)。"""
        done = self.start([('LC_ALL', name)], b''.join(value + b'\0' for value in values))
        if done.returncode or done.stderr:
            raise Failure(f'Rust が失敗した({name}): {done.returncode} {done.stderr[:200]!r}')
        items = split_items(done.stdout, 'Rust')
        if len(items) != 1 + 4 * len(values):
            raise Failure(f'Rust の項目の数が違う({name}): {len(items)}')
        return items[0].decode(), [tuple(items[1 + 4 * i:5 + 4 * i]) for i in range(len(values))]

    def choice(self, pairs, folder, start=run):
        """(終了値, 標準エラー, 文字コードの名前)。"""
        done = start([self.path, '--r4x4-bash-text'], alias_env(self.base, pairs, folder))
        name = split_items(done.stdout, 'Rust')[0].decode() if done.stdout else ''
        return done.returncode, done.stderr.decode(errors='replace'), name

    def split(self, name):
        return run_split([self.path], self.base, name)

    def codeset(self, pairs):
        done = self.start(pairs)
        if done.returncode:
            return f'停止 {done.returncode}: {done.stderr.decode(errors="replace")}'
        return split_items(done.stdout, 'Rust')[0].decode()


# ---- 地域設定 ----

def make_locales(folder):
    """localedef で作る。作れなければ不合格。"""
    def one(item):
        name, source, charmap = item
        # `-c` は警告があっても作る(終了値 1)。できたファイルで確かめる。
        subprocess.run(['localedef', '-c', '-i', source, '-f', charmap, str(folder / name)], capture_output=True,
                       timeout=TIMEOUT)
        if not (folder / name / 'LC_CTYPE').is_file() or not (folder / name / 'LC_TIME').is_file():
            raise Failure(f'地域設定を作れない: {name}({source}・{charmap})')
    with concurrent.futures.ThreadPoolExecutor(JOBS) as pool:
        list(pool.map(one, BUILT))
        (folder / 'alias').mkdir()
        listed = ALIAS_BUILT + [('i18n_ctype', 'i18n_ctype', 'UTF-8')] + [(name, 'en_US', codeset) for codeset, name in SWEEP.items()]
        list(pool.map(one, [(f'alias/{name}', source, charmap) for name, source, charmap in listed]))
    def cut(name, source, category, size_of):
        shutil.copytree(folder / 'alias' / source, folder / 'alias' / name)
        path = folder / 'alias' / name / category
        data = path.read_bytes()
        size = size_of(data)
        if not 0 <= size < len(data):
            raise Failure(f'壊れたデータを作れない: {name} {size} {len(data)}')
        path.unlink()
        path.write_bytes(data[:size])

    for name, (source, category, size) in BROKEN.items():
        cut(name, source, category, lambda data, size=size: size)
    for name, (category, offset) in EDGE.items():
        cut(name, 'ja_JP', category, lambda data, offset=offset: last_item(data) + offset)
    # LC_TIME だけが別の文字コードの物と、LC_TIME が無い物。
    for name in ('xd_MIX', 'xe_NOTIME'):
        shutil.copytree(folder / 'alias/ja_JP', folder / 'alias' / name)
        (folder / 'alias' / name / 'LC_TIME').unlink()
    shutil.copyfile(folder / 'alias/zh_CN/LC_TIME', folder / 'alias/xd_MIX/LC_TIME')

    for name, categories in NONAME.items():
        shutil.copytree(folder / 'alias/ja_JP', folder / 'alias' / name)
        for category in categories:
            path = folder / 'alias' / name / category
            path = path / f'SYS_{category}' if path.is_dir() else path
            data = without_name(path.read_bytes(), CODESET_INDEX[category])
            path.unlink()
            path.write_bytes(data)
    collate = (folder / 'alias/i18n_ctype/LC_COLLATE').read_bytes()
    at = 8 + 4 * CODESET_INDEX['LC_COLLATE']
    if collate[int.from_bytes(collate[at:at + 4], sys.byteorder):].rstrip(b'\0'):
        raise Failure('i18n_ctype の LC_COLLATE の文字コードの名前が空でない(見る形が変わった)')
    for name, (source, category, count) in COUNTS.items():
        cut(name, source, category, lambda data: 0)
        data = (folder / 'alias' / source / category).read_bytes()
        (folder / 'alias' / name / category).write_bytes(with_count(data, count))


def without_name(data, index):
    """文字コードの名前だけを空にしたデータ(項目が、後ろに足した NUL を指す)。"""
    at = 8 + 4 * index
    return data[:at] + struct.pack('=I', len(data)) + data[at + 4:] + b'\0'


def with_count(data, count):
    """項目の数だけを変えた、位置の正しいデータ。足りない項目は、最後のバイトを指す。"""
    magic, old = struct.unpack('=II', data[:8])
    table = list(struct.unpack(f'={old}I', data[8:8 + old * 4]))[:count]
    table += [len(data) - 1] * (count - len(table))
    moved = [at + (count - old) * 4 for at in table]
    # 切り詰めても、ファイルが項目の表で終わらないように 1 バイト足す。
    return struct.pack(f'={count + 2}I', magic, count, *moved) + data[8 + old * 4:] + b'\0'


def last_item(data):
    """一番後ろの項目の位置。"""
    count = int.from_bytes(data[4:8], sys.byteorder)
    return max(int.from_bytes(data[at:at + 4], sys.byteorder) for at in range(8, 8 + count * 4, 4))


def gconv_names():
    """この機械の gconv が知る名前の全部(読むだけ。リポジトリへは写さない)。"""
    done = subprocess.run(['iconv', '-l'], capture_output=True, timeout=TIMEOUT)
    names = {part for part in re.split(r'[\s,]+', done.stdout.decode(errors='replace').replace('//', ' ')) if part}
    names = sorted(name for name in names if '/' not in name)
    if done.returncode or len(names) < 500:
        raise Failure(f'gconv の名前の一覧を読めない: {done.returncode} {len(names)}')
    return names


def check_mac_locales():
    """使う名前が OS に無ければ不合格(未実施にしない)。"""
    done = subprocess.run(['/usr/bin/locale', '-a'], capture_output=True, timeout=TIMEOUT)
    have = set(done.stdout.decode(errors='replace').split())
    missing = [name for name in NAMES['mac'].values() if name not in have]
    if missing:
        raise Failure(f'Mac に地域設定が無い: {"・".join(missing)}')


# ---- 測定と比較 ----

class Report:
    """件数と不一致。"""

    def __init__(self):
        self.count, self.bad, self.lines = 0, 0, []

    def add(self, number):
        self.count += number

    def mismatch(self, line):
        self.bad += 1
        self.lines.append(line)


def digest_of(results):
    return hashlib.sha256(b'\0'.join(item for result in results for item in result)).hexdigest()


def measure_marks(bash, system):
    """文字コードの名前 → bash の目印。4 つが互いに違わなければ不合格。"""
    marks = {codeset: bash.mark([('LC_ALL', name)]) for codeset, name in NAMES[system].items()}
    check_marks(marks)
    return marks


def check_marks(marks):
    if set(marks) != set(NAMES['linux']) or not all(re.fullmatch(r'\d,\d,\d', mark) for mark in marks.values()):
        raise Failure(f'目印の形が違う: {marks}')
    if len(set(marks.values())) != len(marks):
        raise Failure(f'目印が区別できない: {marks}')


def compare_values(report, codeset, block, values, old, new):
    for value, want, got in zip(values, old, new, strict=True):
        for what, left, right in zip(CHECKS, want, got, strict=True):
            if left != right:
                report.mismatch(f'{codeset}・{block}・{what}: 値 {value!r} bash {left!r} Rust {right!r}')
    report.add(4 * len(values))


def split_blocks(listed, results):
    """つないで流した結果を、塊ごとに分ける。"""
    index = 0
    for name, values in listed:
        yield name, values, results[index:index + len(values)]
        index += len(values)


def planned_count(system):
    """値・地域設定・環境の組から数えた件数(`EXPECTED_COUNT` を直すときと、自己検査で使う)。"""
    values = sum(1 + 4 * sum(len(part) for _, part in blocks(codeset)) for codeset in codesets(system))
    count = values + len(combos(system)) + (3 * len(UNBOUND) if system == 'linux' else 2 * len(UNBOUND) + 1)
    if system == 'linux':
        count += len(STOPPED) * 6 + len(alias_cases()) + len(broken_cases()) + len(noname_cases())
        count += len(EMPTY_CASES) + len(EMPTY_STOPS) + len(SPLIT_CASES)
        count += len(SWEEP) * sum(map(len, alias_table()))
    return count


def check_values(report, system, bash, fixture, expected, record):
    def one(codeset):
        listed = blocks(codeset)
        values = [value for _, part in listed for value in part]
        name = locale_name(system, codeset)
        return codeset, listed, bash.values(name, values) if bash else None, fixture.values(name, values)

    with concurrent.futures.ThreadPoolExecutor(JOBS) as pool:
        for codeset, listed, old, (found, new) in pool.map(one, codesets(system)):
            if found != codeset:
                report.mismatch(f'{codeset}: Rust の決めた名前が違う: {found}')
            report.add(1)
            if bash:
                sides = zip(split_blocks(listed, old), split_blocks(listed, new), strict=True)
                for (block, values, left), (_, _, right) in sides:
                    compare_values(report, codeset, block, values, left, right)
                    record['values'].setdefault(codeset, {})[block] = digest_of(left)
                    if block == '代表':
                        record['representatives'][codeset] = ' '.join(digest_of([result])[:16] for result in left)
                continue
            saved = expected['values'].get(codeset, {})
            if list(saved) != [block for block, _ in listed]:
                raise Failure(f'固定期待の塊の一覧が違う: {codeset}')
            for block, values, right in split_blocks(listed, new):
                if block == '代表':
                    # 値ごとの確認用の値も持つので、どの値が違うかを出せる。
                    for value, want, got in zip(values, expected['representatives'][codeset].split(' '), right, strict=True):
                        if digest_of([got])[:16] != want:
                            report.mismatch(f'{codeset}・{block}: 値 {value!r} が固定期待と違う。Rust {got!r}')
                elif digest_of(right) != saved[block]:
                    report.mismatch(f'{codeset}・{block}: 固定期待と違う(値は --bash で流して調べる)')
                report.add(4 * len(values))


def check_choice(report, system, bash, fixture, marks, expected, record):
    """文字コードの決め方。"""
    listed = combos(system)
    with concurrent.futures.ThreadPoolExecutor(JOBS) as pool:
        old = list(pool.map(bash.mark, listed)) if bash else expected['choice'].split(' ')
        new = list(pool.map(fixture.codeset, listed))
    if len(old) != len(listed):
        raise Failure(f'固定期待の環境の組の数が違う: {len(old)}')
    record['choice'] = ' '.join(old)
    if system == 'mac':
        stopped = f'停止 {STOP_EXIT}: {STOP_TEXT.format(MAC_STOPPED)}'
        # 止まる文を出したときだけ、EUC-JP を選んだと読む(動いてしまえば不一致)。
        new = ['EUC-JP' if name == stopped else f'止まらない {name}' if name == 'EUC-JP' else name for name in new]
        for pairs, left in zip(listed, old, strict=True):
            if marks[mac_choice(pairs)] != left:
                report.mismatch(f'文字コードの決め方 {pairs}: bash の目印 {left} が、決まった規則の {mac_choice(pairs)} と違う')
    for pairs, left, right in zip(listed, old, new, strict=True):
        if marks.get(right) != left:
            report.mismatch(f'文字コードの決め方 {pairs}: bash の目印 {left}・Rust {right}(目印 {marks.get(right)})')
    if set(marks) - set(new):
        report.mismatch(f'環境の組から決まらない文字コードがある: {sorted(set(marks) - set(new))}')
    report.add(len(listed))


def check_unbound(report, system, bash, expected, record):
    """`"$v・"` の `・` の頭を、bash が変数名の続きと読むか。"""
    for codeset in ('UTF-8', 'EUC-JP', 'ISO-8859-1'):
        if system == 'mac' and codeset == 'EUC-JP':
            continue    # この字面を bash が読めない(下の `check_syntax`)
        for char, script in UNBOUND.items():
            key = f'{codeset} {char}'
            found = bash.unbound(NAMES[system][codeset], script) if bash else expected['unbound'][key]
            record['unbound'][key] = found
            print(f'set -u・{codeset}・"$v{char}": {"unbound variable" if found else "ふつうの出力"}')
            # Mac の libc は E3 を字と言うので、UTF-8 でも落ちる(認めた差。旧版の 273・713 行の 26 件)。
            if codeset != 'ISO-8859-1' and found != (system == 'mac'):
                report.mismatch(f'{key}: unbound variable に{"なる" if found else "ならない"}(決まった動きと違う。管理担当へ知らせる)')
            report.add(1)


def check_syntax(report, system, bash, expected, record):
    """Mac の EUC-JP: 旧版のスクリプトを `bash -n` で読むと、437 行の構文エラーで終了値 2 になること。"""
    record['syntax'] = bash.syntax(NAMES[system]['EUC-JP']) if bash else expected['syntax']
    if record['syntax'] != [2, True]:
        report.mismatch(f'EUC-JP で旧版を bash -n で読んだ結果が、437 行の構文エラー(終了値 2)でない: {record["syntax"]}')
    report.add(1)


def check_stopped(report, fixture):
    """動かさない文字コード(Linux だけ)。"""
    for name, _, charmap in STOPPED:
        # 決め方の順の違いで、止まる側と止まらない側の両方を作る。
        for pairs, stops in (([('LC_ALL', name)], True), ([('LC_CTYPE', name)], True),
                             ([('LANG', name)], True), ([('LC_CTYPE', 'xx_NONE'), ('LANG', name)], True),
                             ([('LC_CTYPE', name), ('LC_TIME', 'xx_NONE')], False),
                             ([('LC_ALL', 'C.UTF-8'), ('LC_CTYPE', name)], False)):
            done = fixture.start(pairs, b'a\0')
            got = (done.returncode, done.stderr.decode(errors='replace'), bool(done.stdout))
            want = (STOP_EXIT, STOP_TEXT.format(charmap), False) if stops else (0, '', True)
            if got != want:
                report.mismatch(f'動かさない文字コード {pairs}: {got}')
            report.add(1)


def same_choice(marks, old, new):
    """bash の結果と、止まらない Rust の結果が同じか(止まる件は `ALIAS_STOPS` で照らす)。"""
    code, error, name = new
    return code == 0 and not error and marks.get(name) == old[0]


def check_alias_cases(report, bash, fixture, marks):
    """別名の固定のケース。"""
    listed = alias_cases()
    with concurrent.futures.ThreadPoolExecutor(JOBS) as pool:
        old = list(pool.map(lambda case: bash.choice(*case), listed))
        new = list(pool.map(lambda case: fixture.choice(*case), listed))
    stops = {}
    for (pairs, folder), left, right in zip(listed, old, new, strict=True):
        key = ' '.join(f'{name}={value}' for name, value in pairs) + ('' if folder else '(機械の地域設定)')
        if right[0] == STOP_EXIT:
            stops[key] = (left, right)
        elif not (folder and key in ALIAS_STOPS) and not same_choice(marks, left, right):
            report.mismatch(f'別名 {key}: bash {left}・Rust {right}')
    report.add(len(listed))
    known = {**marks, 'GBK': GBK_MARK}
    for key in {**ALIAS_STOPS, **stops}:
        shown, used = ALIAS_STOPS.get(key, ('一覧に無い', None))
        got = stops.get(key)
        if got is None or got[0][0] != known.get(used) or got[1] != (STOP_EXIT, STOP_TEXT.format(shown), ''):
            report.mismatch(f'別名 {key}: 止まる件の一覧と違う。一覧 {shown!r}・{used}、結果 {got}')


def check_broken(report, bash, fixture, marks):
    """壊れたデータ。調べた種類のどれかが壊れていれば、Rust は `UNUSABLE_TEXT` の文で止まる。"""
    for pairs, used, stops in broken_cases():
        old, new = bash.choice(pairs, True), fixture.choice(pairs, True)
        want = (STOP_EXIT, UNUSABLE_TEXT, '') if stops else (0, '', used)
        if old[0] != marks[used] or new != want:
            report.mismatch(f'壊れたデータ {pairs}: bash {old}(期待 {used})・Rust {new}(期待 {want})')
        report.add(1)


def check_noname(report, bash, fixture, marks):
    """文字コードの名前が空のデータ。"""
    for name, (used, warned), want in noname_cases():
        pairs = [('LC_ALL', name)]
        old, new = bash.choice(pairs, True), fixture.choice(pairs, True)
        if old != (marks[used], warned) or new != ((STOP_EXIT, NAMELESS_TEXT, '') if want is None else (0, '', want)):
            report.mismatch(f'文字コードの名前が空 {name}: bash {old}(期待 {used}・警告 {warned})・Rust {new}(期待 {want or "停止"})')
        report.add(1)


def check_empty(report, bash, fixture, marks):
    """標準の置き場が空で、LOCPATH に、正しいデータか、機械の glibc と数の合わないデータがあるとき。"""
    for name, codeset in EMPTY_CASES:
        pairs = [('LC_ALL', name)]
        old, new = bash.choice(pairs, True, run_empty), fixture.choice(pairs, True, run_empty)
        if old != (marks[codeset], False) or new != (0, '', codeset):
            report.mismatch(f'標準の置き場が空 {pairs}: bash {old}・Rust {new}(期待 {codeset})')
        report.add(1)
    for key, name, (used, warned) in EMPTY_STOPS:
        pairs = [(key, name)]
        old, new = bash.choice(pairs, True, run_empty), fixture.choice(pairs, True, run_empty)
        if old != (marks[used], warned) or new != (STOP_EXIT, UNUSABLE_TEXT, ''):
            report.mismatch(f'標準の置き場が空で数が合わない {pairs}: bash {old}(期待 {used})・Rust {new}(期待 停止)')
        report.add(1)
    for name, want_old, want_new in SPLIT_CASES:
        old, new = bash.split(name), fixture.split(name)
        if old != want_old or new != want_new:
            report.mismatch(f'標準の置き場が空で改行を含む --command {name}: 旧版 {old}(期待 {want_old})・'
                            f'Rust {new}(期待 {want_new})')
        report.add(1)


def check_alias_sweep(report, bash, fixture, marks):
    """別名の全部: 動かす文字コードのフォルダごとに、表の名前と gconv の名前が「入っている」になるかを比べる。"""
    rows = alias_table()
    known = [name for row in rows for name in row]
    names = gconv_names()
    accepted = {}
    for codeset, base in SWEEP.items():
        accepted[codeset] = bash.accepted(True, base, names)
    # bash が受けた名前が、表に無くても比べる(足りない名前を見つける)。
    extra = sorted(set().union(*accepted.values()) - set(known))
    listed = [(codeset, name) for codeset in SWEEP for name in known + extra]

    def one(item):
        codeset, name = item
        pairs = [('LC_ALL', f'{SWEEP[codeset]}.{name}')]
        return bash.choice(pairs, True), fixture.choice(pairs, True)

    with concurrent.futures.ThreadPoolExecutor(JOBS) as pool:
        for (codeset, name), (old, new) in zip(listed, pool.map(one, listed), strict=True):
            want = 'ASCII' if old[1] or codeset == 'ANSI_X3.4-1968' else codeset
            row = next((row for row in rows if name in row), [None])
            if old[1] == (row[0] == codeset):
                report.mismatch(f'別名の表 {codeset} のデータと {name}: bash の警告 {old[1]}・表 {row[0]}')
            elif new != (0, '', want) or (want in marks and marks[want] != old[0]):
                report.mismatch(f'別名 {codeset} のデータと {name}: bash {old}・Rust {new}')
            if name in names and (name in accepted[codeset]) == old[1]:
                report.mismatch(f'別名 {codeset} のデータと {name}: 起動時と、起動した後の代入で bash の結果が違う')
    print(f'別名: 表 {len(known)} 個・gconv の一覧 {len(names)} 個・表に無く bash が受けた名前 {extra or "なし"}')
    report.add(len(SWEEP) * len(known))


def check(system, bash, fixture, expected=None):
    """全部を流す。(結果, 記録)を返す。"""
    report = Report()
    record = {'values': {}, 'representatives': {}, 'unbound': {}}
    if bash:
        version = bash.version()
        if not version.startswith(BASH_VERSION + '('):
            raise Failure(f'bash が {BASH_VERSION} でない: {version or "不明"}')
        record['bash'] = version
        marks = measure_marks(bash, system)
    else:
        marks = expected['marks']
        check_marks(marks)
    record['marks'] = marks
    record['input'] = input_digest(system)
    if expected and expected['input'] != record['input']:
        raise Failure('固定期待が、今の値と環境の組で測った物でない(Mac で測り直す)')
    check_values(report, system, bash, fixture, expected, record)
    check_choice(report, system, bash, fixture, marks, expected, record)
    check_unbound(report, system, bash, expected, record)
    if system == 'mac':
        check_syntax(report, system, bash, expected, record)
    if system == 'linux':
        check_stopped(report, fixture)
        check_alias_cases(report, bash, fixture, marks)
        check_broken(report, bash, fixture, marks)
        check_noname(report, bash, fixture, marks)
        check_empty(report, bash, fixture, marks)
        check_alias_sweep(report, bash, fixture, marks)
    return report, record


def finish(report, wanted):
    """最後の行を出し、終了値を返す。"""
    for line in report.lines[:40]:
        print(f'不一致: {line}')
    if report.bad:
        print(f'不合格: {report.count} 件のうち不一致 {report.bad} 件')
        return 1
    if report.count != wanted:
        print(f'不合格: 件数が決まった数と違う({report.count} 件・決まった数 {wanted} 件)')
        return 1
    print(f'合格: {report.count} 件(不一致 0 件)')
    return 0


# ---- Mac の比べる相手の bash ----
#
# Mac の期待は、gettext の libintl とつながった bash だけで測る(管理担当の決定 2026-12-27)。Homebrew の bash はつながっている。
# つながっていない bash は、使える地域設定が 1 つも無いときに UTF-8 でなく C を選ぶ(Mac arm64 で実測)ので、相手にしない。
# CI の Mac は bash を流さず、測った期待と比べる。だから、測った bash の記録を期待と一緒に置き、比べる前に確かめる。

LIBINTL = re.compile(r'^\s+(/\S*/libintl(?:\.[0-9]+)*\.dylib) \(', re.M)


def mac_bash_record(bash):
    """この bash の版と、つながっている libintl。つながっていなければ、測る前に止める。"""
    clean = {'PATH': '/usr/bin:/bin'}
    linked = subprocess.run(['/usr/bin/otool', '-L', bash], capture_output=True, text=True, env=clean, timeout=TIMEOUT)
    found = LIBINTL.search(linked.stdout)
    if linked.returncode != 0 or found is None:
        raise Failure(f'この bash は libintl とつながっていないので、Mac の比べる相手にしない(gettext つきで組み直す): {bash}')
    version = subprocess.run([bash, '-c', 'echo "$BASH_VERSION"'], capture_output=True, text=True, env=clean, timeout=TIMEOUT)
    return {'version': version.stdout.strip(), 'libintl': found[1]}


def bash_record_problem(record):
    """測った期待に付けた bash の記録が、libintl とつながった 5.2.21 の物でなければ、理由の文。"""
    if not isinstance(record, dict) or not isinstance(record.get('libintl'), str) \
            or not LIBINTL.match(f'\t{record["libintl"]} (') or not str(record.get('version')).startswith(BASH_VERSION + '('):
        return f'測った期待の bash の記録が、libintl とつながった bash {BASH_VERSION} でない: {record!r}'
    return None


# ---- 固定期待の読み書き ----

def load_expected(path):
    """この機種の固定期待。"""
    try:
        machines = json.loads(Path(path).read_text(encoding='utf-8'))['machines']
        expected = machines[platform.machine()]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise Failure(f'固定期待を読めない({platform.machine()}): {error!r}') from error
    problem = bash_record_problem(expected.get('bash'))
    if problem:
        raise Failure(problem)
    return expected


def write_expected(path, record, bash):
    """この機種の結果を書く。ほかの機種の結果は、同じ値で測った物なら残す。"""
    path = Path(path)
    machines = {}
    if path.exists():
        machines = {name: old for name, old in json.loads(path.read_text(encoding='utf-8'))['machines'].items()
                    if old['input'] == record['input']}
    machines[platform.machine()] = dict(record, system=platform.platform(), bash=bash)
    path.write_text(json.dumps({'machines': machines}, ensure_ascii=False, indent=1, sort_keys=False) + '\n',
                    encoding='utf-8')


def executable(value, option):
    if not value or not os.path.isabs(value) or not os.path.isfile(value) or not os.access(value, os.X_OK):
        raise Failure(f'{option} は、実行できるファイルの絶対パスで指定する')
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(description='bash と bash_text の突き合わせ')
    parser.add_argument('--fixture', required=True)
    side = parser.add_mutually_exclusive_group(required=True)
    side.add_argument('--bash')
    side.add_argument('--expected')
    parser.add_argument('--write-mac')
    args = parser.parse_args(argv)
    try:
        if not LINUX and not MAC:
            raise Failure('Linux か Mac で流す')
        if args.expected is not None and not MAC:
            raise Failure('--expected は Mac だけで使う(Linux では --bash で流す)')
        if args.write_mac is not None and (not MAC or args.bash is None):
            raise Failure('--write-mac は Mac で、--bash と一緒に使う')
        system = 'mac' if MAC else 'linux'
        fixture = executable(args.fixture, '--fixture')
        bash = executable(args.bash, '--bash') if args.bash is not None else None
        expected = load_expected(args.expected) if args.expected is not None else None
        source = mac_bash_record(bash) if MAC and bash is not None else None
        with tempfile.TemporaryDirectory(prefix='bash-text-', dir=os.environ.get('R4X4_WORK')) as work:
            base = {'PATH': '/usr/bin:/bin', 'HOME': work, 'LANGUAGE': 'en'}
            if system == 'linux':
                make_locales(Path(work))
                base['LOCPATH'] = work
            else:
                check_mac_locales()
            report, record = check(system, Bash(bash, base) if bash else None, Fixture(fixture, base), expected)
        if args.write_mac is not None:
            # 不一致があっても書く(Mac の bash の結果そのものなので)。合否は下で決める。
            write_expected(args.write_mac, record, source)
        return finish(report, EXPECTED_COUNT[system])
    except Failure as error:
        print(f'不合格: {error}')
        return 1


if __name__ == '__main__':
    sys.exit(main())
