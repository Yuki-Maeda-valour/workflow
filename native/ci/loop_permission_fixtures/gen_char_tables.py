#!/usr/bin/env python3
"""R4P(#601)の `str.isdigit`・`str.isalnum` の表を作る。

使い方(リポジトリの直下で):
  <CPython 3.10.11 の python> -I -B native/ci/loop_permission_fixtures/gen_char_tables.py --check
  <CPython 3.10.11 の python> -I -B native/ci/loop_permission_fixtures/gen_char_tables.py \
      --later-python <CPython 3.13.13 の python> --rustc <Rust 1.99.1 の rustc>

- 出力は native/crates/cli/src/commands/loop_permission/char_tables.rs の 1 ファイル。2 つの部分に分ける。
  - 前半(目印の行まで): CPython 3.10.11(Unicode 13.0.0)の表と、検査用の未割り当て(`Cn`)の範囲。
    `--check` は、この部分だけを照らす。
  - 後半: 13.0.0 で未割り当てで、後の版で数字・英数字になった文字。作り元は CPython 3.13.13 と、
    Rust 1.99.1 の標準の文字の表(`char::is_numeric`・`char::is_alphanumeric`)。件数と包含は、Rust の単体検査が照らす。
- 13.0.0 で割り当て済みの文字の判定が後の版で変わっていたら、何も書かずに失敗する(終了 1)。
- 版が違う Python・Rust では、何も書かずに失敗する(終了 1)。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

OUTPUT = Path(__file__).resolve().parents[2] / "crates/cli/src/commands/loop_permission/char_tables.rs"
MARK = "// ---- ここから後の版の表(`--check` は照らさない) ----\n"
LAST = 0x110000
LATER_PYTHON = ((3, 13, 13), "15.1.0")
LATER_RUST = "1.99.1"

DUMP_PYTHON = """import json, sys, unicodedata
c = [chr(i) for i in range(0x110000)]
json.dump({"python": list(sys.version_info[:3]), "unicode": unicodedata.unidata_version,
           "digit": [i for i, x in enumerate(c) if x.isdigit()],
           "alnum": [i for i, x in enumerate(c) if x.isalnum()]}, sys.stdout)
"""
DUMP_RUST = """fn main() {
    let (a, b, c) = char::UNICODE_VERSION;
    println!("{a}.{b}.{c}");
    for code in 0..0x110000u32 {
        if let Some(c) = char::from_u32(code) {
            if c.is_numeric() { println!("d {code}"); }
            if c.is_alphanumeric() { println!("a {code}"); }
        }
    }
}
"""


def ranges(codes):
    result = []
    for code in sorted(codes):
        if result and result[-1][1] == code - 1:
            result[-1][1] = code
        else:
            result.append([code, code])
    return result


def table(name, codes, doc, attribute="", public="pub "):
    lines = [f"/// {doc}\n", attribute, f"{public}const {name}: &[(u32, u32)] = &[\n"]
    lines += [f"    (0x{start:x}, 0x{end:x}),\n" for start, end in ranges(codes)]
    return "".join(lines) + "];\n\n"


def current_part(digit, alnum, unassigned):
    return (
        "#![cfg_attr(rustfmt, rustfmt::skip)]\n"
        "//! 生成物。手で直さない。作り方と確かめ方は `native/ci/loop_permission_fixtures/gen_char_tables.py` の冒頭にある。\n"
        "//! どの表も、文字番号の(最初, 最後)の範囲を小さい順に並べる。\n\n"
        + table("DIGIT", digit, f"`str.isdigit()` が真の文字(CPython 3.10.11・Unicode 13.0.0)。{len(digit)} 文字。")
        + table("ALNUM", alnum, f"`str.isalnum()` が真の文字(CPython 3.10.11・Unicode 13.0.0)。{len(alnum)} 文字。")
        + table("UNASSIGNED", unassigned, f"Unicode 13.0.0 で未割り当て(`Cn`)の文字。{len(unassigned)} 文字。検査だけが使う。", "#[cfg(test)]\n")
        + MARK
    )


def later_sets(python, rustc, digit, alnum, unassigned):
    raw = subprocess.run([python, "-I", "-B", "-c", DUMP_PYTHON], check=True, capture_output=True).stdout
    found = json.loads(raw)
    if (tuple(found["python"]), found["unicode"]) != LATER_PYTHON:
        raise SystemExit(f"--later-python の版が違う: {found['python']} / Unicode {found['unicode']}")
    version = subprocess.run([rustc, "--version"], check=True, capture_output=True, text=True).stdout.split()[1]
    if version != LATER_RUST:
        raise SystemExit(f"--rustc の版が違う: {version}")
    with tempfile.TemporaryDirectory() as folder:
        source, binary = Path(folder, "dump.rs"), Path(folder, "dump")
        source.write_text(DUMP_RUST, encoding="utf-8")
        subprocess.run([rustc, "--edition", "2024", "-O", "-o", str(binary), str(source)], check=True)
        lines = subprocess.run([str(binary)], check=True, capture_output=True, text=True).stdout.splitlines()
    rust = {kind: {int(line[2:]) for line in lines[1:] if line[0] == kind} for kind in "da"}
    for name, old in (("digit", digit), ("alnum", alnum)):
        changed = (set(found[name]) ^ old) - unassigned
        if changed:
            raise SystemExit(f"割り当て済みの文字の {name} が、後の版で変わった: {sorted(changed)[:10]}")
    return (
        (set(found["digit"]) | rust["d"]) & unassigned,
        (set(found["alnum"]) | rust["a"]) & unassigned,
        lines[0],
    )


def later_part(digit, alnum, rust_unicode):
    source = f"元: CPython 3.13.13〈Unicode 15.1.0〉と Rust {LATER_RUST}〈Unicode {rust_unicode}〉"
    return (
        "\n"
        + table("LATER_DIGIT", digit, f"13.0.0 で未割り当てで、後の版で数字になった文字。{len(digit)} 文字({source})。")
        + table("LATER_ALNUM", alnum, f"13.0.0 で未割り当てで、後の版で英数字になった文字。{len(alnum)} 文字(元は同じ)。")
        + "/// 後の版の 2 つの表の文字の数(数字, 英数字)。\n"
        + f"#[cfg(test)]\npub const LATER_COUNTS: (usize, usize) = ({len(digit)}, {len(alnum)});\n"
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--later-python")
    parser.add_argument("--rustc")
    args = parser.parse_args()
    if sys.version_info[:3] != (3, 10, 11) or unicodedata.unidata_version != "13.0.0":
        raise SystemExit(f"CPython 3.10.11(Unicode 13.0.0)で動かす: {sys.version.split()[0]}")
    codes = range(LAST)
    digit = {code for code in codes if chr(code).isdigit()}
    alnum = {code for code in codes if chr(code).isalnum()}
    unassigned = {code for code in codes if unicodedata.category(chr(code)) == "Cn"}
    current = current_part(digit, alnum, unassigned)
    if args.check:
        text = OUTPUT.read_text(encoding="utf-8")
        if text.partition(MARK)[0] + MARK != current:
            print(f"不一致: {OUTPUT}")
            return 1
        print(f"一致: {OUTPUT}")
        return 0
    if not args.later_python or not args.rustc:
        parser.error("作り直しには --later-python と --rustc が要る")
    later = later_sets(args.later_python, args.rustc, digit, alnum, unassigned)
    OUTPUT.write_text((current + later_part(*later)).rstrip("\n") + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
