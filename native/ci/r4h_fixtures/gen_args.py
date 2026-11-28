#!/usr/bin/env python3
"""R4H-1(#550)の引数の解析の固定期待を、旧版 host-check.py から作る。出力は同じフォルダの JSON。

  python3 -B gen_args.py            # args_cases.json を作り直す
  python3 -B gen_args.py --check    # 既存の JSON が、いまの旧版から作った内容と同じかを確かめる

旧版を同じプロセスに読み込み、`main()` を呼ぶ。`ArgumentParser.parse_args` の戻りを控えたら、コマンドの本体へ
進まずに止める(旧版のファイルは変えない)。help と使い方の誤りは、標準出力を UTF-8 と surrogateescape、標準エラーを
UTF-8 と backslashreplace で受ける(全コマンド共通の 2026-11-11 22:24 の決定と同じ)。
幅は `COLUMNS` と `LINES` で決める。標準出力が端末だと幅が端末で変わるので、端末にしないで流す。
文字列は文字番号の配列で持つ(surrogate を JSON に入れられるようにするため)。
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import io
import json
import os
import random
import sys
import unicodedata
from pathlib import Path

if sys.version_info[:2] != (3, 10) or unicodedata.unidata_version != "13.0.0":
    raise SystemExit("Python 3.10(Unicode 13.0.0)で実行する: " + sys.version.split()[0])

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
LEGACY = ROOT / "plugins/dev-workflow/skills/ship-task/scripts/host-check.py"
OUTPUT = "args_cases.json"

COMMANDS = ["identity", "same", "proof-get", "proof-match", "probe-judge", "proof-write", "grants", "component-policy", "init-sanitize"]
FLAGS = {
    "identity": ["--host"],
    "same": ["--host", "--identity", "--hash"],
    "proof-get": ["--store", "--identity", "--shape", "--component-sha256", "--policy-sha256"],
    "proof-match": ["--store", "--identity", "--shape", "--version-file", "--help-file", "--component-sha256", "--policy-sha256"],
    "probe-judge": ["--out", "--permlog", "--target"],
    "proof-write": ["--store", "--identity", "--shape", "--version-file", "--help-file", "--probe", "--plugin-version",
                    "--component-sha256", "--policy-sha256", "--init-evidence", "--public-name", "--resolver-version"],
    "grants": ["--state", "--expect-sha256", "--user-settings", "--allowed-tools", "--classifier"],
    "component-policy": ["--allowed-tools", "--state", "--expect-sha256"],
    "init-sanitize": ["--allowed-tools", "--state", "--expect-sha256"],
}
# 引数を取らない設定(store_true)。
SWITCHES = {"--hash", "--classifier"}
WIDTHS = [str(n) for n in range(1, 161)] + ["200", "300"]


def cp(text):
    return [ord(c) for c in text]


def typed(value):
    if value is None:
        return {"t": "none"}
    if isinstance(value, bool):
        return {"t": "bool", "v": value}
    if isinstance(value, int):
        sys.set_int_max_str_digits(0)
        text = str(value)
        sys.set_int_max_str_digits(4300)
        return {"t": "int", "v": text}
    if isinstance(value, list):
        return {"t": "list", "v": [typed(v) for v in value]}
    return {"t": "str", "v": cp(value)}


class Parsed(Exception):
    pass


def load_legacy():
    spec = importlib.util.spec_from_file_location("host_check_legacy", LEGACY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def make_runner():
    legacy = load_legacy()
    captured = {}
    original = argparse.ArgumentParser.parse_args

    def spy(self, *args, **kwargs):
        namespace = original(self, *args, **kwargs)
        captured["namespace"] = dict(vars(namespace))
        raise Parsed()

    argparse.ArgumentParser.parse_args = spy

    def run_case(raw_args, columns=None, lines=None):
        captured.clear()
        out = io.TextIOWrapper(io.BytesIO(), encoding="utf-8", errors="surrogateescape", newline="\n")
        err = io.TextIOWrapper(io.BytesIO(), encoding="utf-8", errors="backslashreplace", newline="\n")
        saved = (sys.stdout, sys.stderr, sys.argv, os.environ.get("COLUMNS"), os.environ.get("LINES"))
        sys.stdout, sys.stderr = out, err
        sys.argv = [str(LEGACY)] + [os.fsdecode(a) for a in raw_args]
        for name, value in (("COLUMNS", columns), ("LINES", lines)):
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = os.fsdecode(value)
        code = None
        try:
            legacy.main()
            raise AssertionError("main がコマンドの本体へ進んだ")
        except SystemExit as error:
            code = error.code
        except Parsed:
            pass
        finally:
            sys.stdout, sys.stderr, sys.argv = saved[0], saved[1], saved[2]
            for name, value in (("COLUMNS", saved[3]), ("LINES", saved[4])):
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
        out.flush()
        err.flush()
        case = {
            "args": [a.hex() for a in raw_args],
            "columns": columns.hex() if columns is not None else None,
            "lines": lines.hex() if lines is not None else None,
        }
        if code is None:
            case["exit"] = None
            case["command"] = captured["namespace"]["command"]
            case["namespace"] = {k: typed(v) for k, v in sorted(captured["namespace"].items()) if k != "command"}
        else:
            case["exit"] = code
            for name, buffer in (("stdout", out.buffer.getvalue()), ("stderr", err.buffer.getvalue())):
                try:
                    case[name] = buffer.decode("utf-8")
                except UnicodeDecodeError:
                    case[name + "_hex"] = buffer.hex()
        return case

    return run_case


def enc(parts):
    return [p.encode("utf-8", "surrogateescape") for p in parts]


def complete(command):
    """必須の設定をすべて付けた引数。"""
    values = {"--resolver-version": "1", "--identity": "{}"}
    parts = [command]
    for flag in FLAGS[command]:
        if flag in SWITCHES or flag in ("--component-sha256", "--policy-sha256") and command == "proof-get":
            continue
        if flag in ("--public-name", "--allowed-tools"):
            continue
        parts += [flag, values.get(flag, "/v")]
    return parts


def fixed_cases():
    """設計の「引数の解析」の各項目を 1 つずつ当てる場面。"""
    long_digits = "9" * 4301
    cases = [
        [], ["-h"], ["--help"], ["--he"], ["--h"], ["-hx"], ["-h=x"], ["--help=x"], ["-hh"], ["-h="], ["--"], ["--", "identity", "--host", "/x"],
        ["foo"], [""], ["iden"], ["identit"], ["IDENTITY"], ["id\udcffé"], ["identity"], ["identity", "--host"], ["identity", "--host", "-x"],
        ["identity", "--host", "--help"], ["identity", "--host", "-Infinity"], ["identity", "--host", "-1"], ["identity", "--host", "-p q"],
        ["identity", "--host", "-"], ["identity", "--host", "-h x"], ["identity", "--host", "/a", "extra"], ["identity", "--host", "/a", "a", "b", "--c"],
        ["identity", "--host", "/a", "--bogus=1"], ["--bogus", "identity", "--host", "/x"], ["identity", "--x"], ["identity", "--ho", "/x"],
        ["identity", "--host=/a=b"], ["identity", "--host="], ["identity", "--hos=/a=b"], ["identity", "--host=--"], ["identity", "--host", "--"],
        ["identity", "--host=/x", "--"], ["identity", "--", "--host", "x"], ["identity", "--host", "a", "--host", "b"], ["identity", "--bogus", "-h"],
        ["identity", "--host", "-h"], ["identity", "-h", "--bogus"], ["identity", "--host", "/x", "-h"], ["identity", "-hfoo"],
        ["same", "--h"], ["same", "--h=x"], ["same", "--ha"], ["same", "--hash=x"], ["same", "--hash=", "--host", "/h", "--identity", "i"],
        ["same", "--hash=--"], ["same", "--host", "/h", "--identity", "i", "--hash", "--hash"], ["same", "--host", "/h", "--identity", "i"],
        ["same", "--host", "/h", "--identity=", "--hash"], ["same", "--identity", "--host", "/h"],
        ["proof-match", "--hel"], ["proof-match", "--help-"], ["proof-match", "--help-f", "/x"], ["proof-match", "--help-file=/x"],
        ["proof-write", "--p"], ["proof-write", "--p=x"], ["proof-write", "--pu", "a"], ["proof-write", "--re", "1"],
        ["proof-get", "--store", "/s", "--identity", "{}", "--shape", "x", "--component-sha256", "c", "--policy-sha256", "p"],
        ["proof-get", "--store", "/s", "--identity", "{}", "--shape", "x"], ["proof-get", "--stor=/s", "--iden={}", "--sha=x", "--com=c", "--pol=p"],
        ["proof-get", "--store", "/s", "--identity", "{}", "--shape", "x", "--component-sha256=--"],
        ["probe-judge", "--out", "/o", "--permlog", "/p", "--target", "t"], ["probe-judge", "--out=/o", "--permlog=/p", "--target=--"],
        ["probe-judge", "--o", "/o", "--p", "/p", "--t", "t"], ["probe-judge", "--out", "/o", "--permlog", "/p"],
        ["grants", "--state", "s", "--expect-sha256", "e", "--user-settings", "u", "--allowed-tools", "a", "--allowed-tools=b", "--classifier"],
        ["grants", "--state", "s", "--expect-sha256", "e", "--user-settings", "u", "--classifier=x"],
        ["grants", "--state", "s", "--expect-sha256", "e", "--user-settings", "u", "--allowed-tools=--"],
        ["grants", "--c"], ["grants", "--cl"], ["grants", "--a", "x"],
        ["component-policy", "--state", "s", "--expect-sha256", "e"], ["component-policy", "--allowed-tools", "x", "--state", "s", "--expect-sha256", "e"],
        ["init-sanitize", "--state", "s", "--expect-sha256", "e"], ["init-sanitize", "--state", "s"], ["init-sanitize", "--expect-sha256", "e"],
        ["init-sanitize", "--allowed-tools"],
    ]
    pw = complete("proof-write")
    for value in ["1", " 1 ", "\t1\n", "+1", "-1", "01", "1_0", "١", "１", "0", "2", "", " ", "x", "0x1", "1.0", "1e0", "_1", "1__0", "1_",
                  "9" * 4300, long_digits, "-" + long_digits, "\udcff", "--", "-5"]:
        at = pw.index("--resolver-version")
        cases.append(pw[:at + 1] + [value] + pw[at + 2:])
    at = pw.index("--resolver-version")
    cases.append(pw[:at] + ["--resolver-version=--"] + pw[at + 2:])
    cases.append(pw[:at] + ["--resolver-version=" + long_digits] + pw[at + 2:])
    cases.append(pw + ["--public-name", "a", "--public-name=b", "--public-name=--", "--public-name", "--"])
    cases.append(pw + ["--resolver-version", "2"])
    cases.append(pw[:1] + pw[3:])
    cases.append(pw + ["--store", "/other", "--shape=y"])
    for command in COMMANDS:
        cases.append(complete(command))
        cases.append(complete(command) + ["--bogus"])
        cases.append(["--bogus"] + complete(command))
        cases.append(complete(command) + ["-h"])
        cases.append(complete(command)[:1] + ["--", "--x"])
        cases.append(complete(command) + ["--"])
        cases.append(complete(command) + ["x", "--", "y"])
    return cases


def random_cases(r, count):
    pool = ["x", "", "--", "-", "-5", "-1.5", "-.5", "-٥", "-5\n", "a b", "--bogus", "-x", "-hx", "-hh", "-hfoo", "5", "٥", "é", "/abs",
            "-0", "--he", "--s", "--st", "--st=", "--=", "---", "-h=", "--h", "--help=x", "1e3", "\udcff", " 7 ", "1_0", "+3", "0x10", "{}"]
    out = []
    for _ in range(count):
        parts = []
        command = r.choice(COMMANDS) if r.random() < 0.85 else None
        if command:
            parts.append(command)
        flags = FLAGS[command] + ["-h", "--help"] if command else ["-h", "--help", "--host"]
        for _ in range(r.randint(0, 9)):
            kind = r.random()
            if kind < 0.45:
                parts.append(r.choice(flags))
            elif kind < 0.55:
                parts.append(r.choice(flags) + "=" + r.choice(["v", "", "--", "5"]))
            elif kind < 0.62:
                flag = r.choice(flags)
                parts.append(flag[: r.randint(2, len(flag))])
            elif kind < 0.66:
                parts.append(r.choice(COMMANDS))
            else:
                parts.append(r.choice(pool))
        out.append(parts)
    return out


def build():
    if sys.__stdout__ is not None and sys.__stdout__.isatty():
        raise SystemExit("端末の幅を読まないよう、標準出力を端末にしないで流す")
    run_case = make_runner()
    cases = []
    # 10 個の help と使い方の誤り × 幅。
    for command in [None] + COMMANDS:
        for width in WIDTHS:
            columns = width.encode()
            cases.append(run_case(enc(([command] if command else []) + ["-h"]), columns))
            cases.append(run_case(enc([command] if command else []), columns))
    # 幅の読み方(`COLUMNS` と `LINES` の値)。
    column_values = [None, "", "0", "-5", "abc", "100.0", " 100 ", "1_00", "١٠٠", "+80", "　100　", "99999999999999999999999", "9" * 4301, "\udcff"]
    for command in (None, "proof-write", "same"):
        for columns in column_values:
            raw = None if columns is None else columns.encode("utf-8", "surrogateescape")
            cases.append(run_case(enc(([command] if command else []) + ["-h"]), raw))
            cases.append(run_case(enc([command] if command else []), raw))
    for lines in ("0", "-1", "x", "10", ""):
        for columns in (None, "50", "0"):
            raw = None if columns is None else columns.encode()
            cases.append(run_case(enc(["proof-get", "-h"]), raw, lines.encode()))
            cases.append(run_case(enc(["proof-get"]), raw, lines.encode()))
    for parts in fixed_cases():
        for columns in (None, b"40"):
            cases.append(run_case(enc(parts), columns))
    r = random.Random("r4h-args")
    for parts in random_cases(r, 1500):
        raw = enc(parts)
        if r.random() < 0.05 and raw:
            raw[r.randrange(len(raw))] = bytes(r.choice([0xFF, 0xC3, 0x41, 0xED, 0xA0, 0x80]) for _ in range(r.randint(1, 4)))
        columns = r.choice([None, None, b"80", b"20", b"60", b"120", b"15", b"45"])
        cases.append(run_case(raw, columns))
    return {
        "python": sys.version.split()[0],
        "legacy_sha256": hashlib.sha256(LEGACY.read_bytes()).hexdigest(),
        "cases": cases,
    }


def serialize(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True) + "\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(HERE))
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    value = build()
    # 作った Python の版は記録だけにする(3.10.11 と 3.10.12 で argparse の動きは同じ)。比べるのは版を除いた内容。
    path = Path(args.out) / OUTPUT
    text = serialize(value)
    if args.check:
        if not path.exists():
            print("不一致: " + str(path) + " が無い")
            return 1
        existing = json.loads(path.read_text(encoding="utf-8"))
        existing.pop("python", None)
        value.pop("python", None)
        if serialize(existing) != serialize(value):
            print("不一致: " + str(path))
            return 1
        print("一致: %s (%d 件)" % (path, len(value["cases"])))
        return 0
    path.write_text(text, encoding="utf-8")
    print("作成: %s (%d 件・%d バイト)" % (path, len(value["cases"]), len(text)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
