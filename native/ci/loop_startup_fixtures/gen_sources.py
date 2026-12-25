#!/usr/bin/env python3
"""`loop_startup/sources.rs` を作る(R4L 用)。

呼出履歴(`Traceback (most recent call last):`)に出すソースの行は、旧スクリプトと本家 CPython 3.10.11 の
標準ライブラリのファイルから機械的にコピーする(手で書かない)。

    python3.10 -B native/ci/loop_startup_fixtures/gen_sources.py --script plugins/dev-workflow/skills/ship-task/scripts/loop-startup.py --out native/crates/cli/src/commands/loop_startup/sources.rs
    (cd native && cargo fmt)

リポジトリ直下から、本家 CPython 3.10.11 で流す(前景で流す)。出力は rustfmt を通す前の形なので、作った後に必ず `(cd native && cargo fmt)` を流す
(流すと、リポジトリの `sources.rs` と同じ中身になる)。

標準ライブラリのフレームは `LIB_FRAMES`(定数名・ファイル・関数名・行)で決める。行のソースは、本家 3.10.11 の
同じ行の文字列(行頭の字下げだけを削ったもの)。標準ライブラリが本家でない場合は、記録した SHA-256 と違うので失敗にする。
"""
import argparse
import hashlib
import os
import re
import sys
import sysconfig

# (定数名, ライブラリ内のパス, 関数, 行)
LIB_FRAMES = [
    # argparse: help と使い方の誤りの書き出しの失敗
    ('ARG_PARSE_ARGS_1833', 'argparse.py', 'parse_args', 1833),
    ('ARG_PARSE_ARGS_1836', 'argparse.py', 'parse_args', 1836),
    ('ARG_PARSE_KNOWN_1866', 'argparse.py', 'parse_known_args', 1866),
    ('ARG_PARSE_KNOWN_1869', 'argparse.py', 'parse_known_args', 1869),
    ('ARG_PARSE_KNOWN_BODY_1910', 'argparse.py', '_parse_known_args', 1910),
    ('ARG_PARSE_KNOWN_BODY_2079', 'argparse.py', '_parse_known_args', 2079),
    ('ARG_PARSE_KNOWN_BODY_2107', 'argparse.py', '_parse_known_args', 2107),
    ('ARG_PARSE_OPTIONAL_2230', 'argparse.py', '_parse_optional', 2230),
    ('ARG_CONSUME_2019', 'argparse.py', 'consume_optional', 2019),
    ('ARG_CONSUME_2009', 'argparse.py', 'consume_optional', 2009),
    ('ARG_CONSUME_2001', 'argparse.py', 'consume_optional', 2001),
    ('ARG_CONSUME_1987', 'argparse.py', 'consume_optional', 1987),
    ('ARG_MATCH_2174', 'argparse.py', '_match_argument', 2174),
    ('ARG_TAKE_ACTION_1943', 'argparse.py', 'take_action', 1943),
    ('ARG_HELP_CALL_1106', 'argparse.py', '__call__', 1106),
    ('ARG_PRINT_HELP_2567', 'argparse.py', 'print_help', 2567),
    ('ARG_PRINT_USAGE_2562', 'argparse.py', 'print_usage', 2562),
    ('ARG_ERROR_2592', 'argparse.py', 'error', 2592),
    ('ARG_ERROR_2594', 'argparse.py', 'error', 2594),
    ('ARG_EXIT_2580', 'argparse.py', 'exit', 2580),
    ('ARG_PRINT_MESSAGE_2573', 'argparse.py', '_print_message', 2573),
    # json と encodings: 保存ファイルの読み方の誤り
    ('JSON_LOADS_341', 'json/__init__.py', 'loads', 341),
    ('JSON_LOADS_346', 'json/__init__.py', 'loads', 346),
    ('JSON_DECODE_337', 'json/decoder.py', 'decode', 337),
    ('JSON_DECODE_340', 'json/decoder.py', 'decode', 340),
    ('JSON_RAW_DECODE_353', 'json/decoder.py', 'raw_decode', 353),
    ('JSON_RAW_DECODE_355', 'json/decoder.py', 'raw_decode', 355),
    ('ENC_UTF8SIG_23', 'encodings/utf_8_sig.py', 'decode', 23),
    ('ENC_UTF16LE_16', 'encodings/utf_16_le.py', 'decode', 16),
    ('ENC_UTF16BE_16', 'encodings/utf_16_be.py', 'decode', 16),
    ('ENC_UTF32LE_11', 'encodings/utf_32_le.py', 'decode', 11),
    ('ENC_UTF32BE_11', 'encodings/utf_32_be.py', 'decode', 11),
]

# 標準ライブラリのソースは、記録した SHA-256 と同じものだけを使う(本家 CPython 3.10.11)。
LIB_SHA256 = {
    'argparse.py': 'a238b700513237e10d26056e42c5b4e42d4961ea70e15ebeef4c61c76615f004',
    'json/__init__.py': 'd5d41e2c29049515d295d81a6d40b4890fbec8d8482cfb401630f8ef2f77e4d5',
    'json/decoder.py': '9f02654649816145bc76f8c210a5fe3ba1de142d4d97a1c93105732e747c285b',
    'encodings/utf_8_sig.py': '1ef3da8d8aa08149e7f274dc64dbfce2155da812e5258ca8e8f832428d3b5c2d',
    'encodings/utf_16_le.py': '3aedaf3eb49769282daef1eaedfd4fa1c31fe5eebeff67fe2307c89dc2e2fd80',
    'encodings/utf_16_be.py': '3357196f3fa52433326a6626880e34964e00c5570aee50e9a0a0a7c6d86f6e4f',
    'encodings/utf_32_le.py': '9134b91047d85b442898d59effe23e7e0cf4167ca341ae31119a731dbf880a7b',
    'encodings/utf_32_be.py': 'cbba20e1f6d0879c7c4293446c371a9f79e7c90bf3c78a77a9b8fc72b18915dd',
    'posixpath.py': '2c770bac0680a5a180b1310102d14e1e120f2f2e8e47925b1574ec808cb8ad6d',
}


def lib_path(name):
    return os.path.join(sysconfig.get_paths()['stdlib'], name)


def strip(line):
    return line.rstrip('\n').lstrip(' \t\x0c')


def raw(text):
    for hashes in range(1, 6):
        if '"' + '#' * hashes not in text:
            return 'r' + '#' * hashes + '"' + text + '"' + '#' * hashes
    raise SystemExit('raw 文字列にできない行: ' + text)


INLINE = re.compile(r'lib\(\s*"(\w+)",\s*(\d+),\s*"((?:[^"\\]|\\.)*)"\s*,?\s*\)|Frame::lib\(\s*"posixpath\.py",\s*"(\w+)",\s*(\d+),\s*"((?:[^"\\]|\\.)*)"\s*,?\s*\)')


def check_inline(paths, cache):
    """Rust のファイルに直接書いた `posixpath.py` のフレーム(関数・行・ソース)が、本家のファイルと同じか確かめる。"""
    if not paths:
        return 0
    lines = cache['posixpath.py']
    bad = 0
    seen = 0
    for path in paths:
        text = open(path, encoding='utf-8').read()
        for match in INLINE.finditer(text):
            function, line, source = (match.group(1), match.group(2), match.group(3)) if match.group(1) else \
                (match.group(4), match.group(5), match.group(6))
            seen += 1
            source = source.replace('\\"', '"').replace('\\\\', '\\')
            real = strip(lines[int(line) - 1])
            if real != source:
                bad += 1
                print('%s: posixpath.py %s 行が違う: 書いた=%r 本家=%r' % (path, line, source, real), file=sys.stderr)
    print('posixpath.py の行を %d 件確かめた(違い %d 件)' % (seen, bad))
    return 1 if bad or not seen else 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--script', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--check-inline', nargs='*', default=[],
                        help='`posixpath.py` の行を直接書いた Rust のファイル。書いた行が本家と同じことを確かめる')
    options = parser.parse_args()
    options.script = os.path.abspath(options.script)
    with open(options.script, encoding='utf-8') as handle:
        script = handle.read().split('\n')
    if script and script[-1] == '':
        script.pop()
    cache = {}
    for name, expected in LIB_SHA256.items():
        data = open(lib_path(name), 'rb').read()
        if hashlib.sha256(data).hexdigest() != expected:
            raise SystemExit(name + ' が本家 CPython 3.10.11 のものでない')
        cache[name] = data.decode('utf-8').split('\n')
    out = [
        '//! 呼出履歴に出すソースの行(`gen_sources.py` が作る。手で直さない。作った後に `(cd native && cargo fmt)` を流す)。',
        '//!',
        '//! 旧スクリプトの行は `loop-startup.py` から、標準ライブラリの行は本家 CPython 3.10.11 からコピーした。',
        '//! 行頭の字下げは、旧 Python の `_Py_DisplaySourceLine` と同じく削ってある。',
        '',
        'use super::error::Frame;',
        '',
        '/// 旧スクリプトの `line` 行目(1 始まり)。',
        'pub fn script_line(line: u32) -> &\'static str {',
        '    match line {',
    ]
    for number, text in enumerate(script, 1):
        stripped = strip(text)
        if stripped:
            out.append('        %d => %s,' % (number, raw(stripped)))
    out += ['        _ => "",', '    }', '}', '']
    for const, name, function, line in LIB_FRAMES:
        source = strip(cache[name][line - 1])
        out += [
            '/// `%s` の %d 行目(`%s`)。' % (name, line, function),
            'pub const %s: Frame = Frame::lib(%s, %s, %d, %s);' % (const, raw(name), raw(function), line, raw(source)),
        ]
    with open(options.out, 'w', encoding='utf-8') as handle:
        handle.write('\n'.join(out) + '\n')
    return check_inline(options.check_inline, cache)


if __name__ == '__main__':
    sys.exit(main())
