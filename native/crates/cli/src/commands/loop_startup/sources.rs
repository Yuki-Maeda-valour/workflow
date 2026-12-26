//! 呼出履歴に出すソースの行(`gen_sources.py` が作る。手で直さない。作った後に `(cd native && cargo fmt)` を流す)。
//!
//! 旧スクリプトの行は `loop-startup.py` から、標準ライブラリの行は本家 CPython 3.10.11 からコピーした。
//! 行頭の字下げは、旧 Python の `_Py_DisplaySourceLine` と同じく削ってある。

use super::error::Frame;

/// 旧スクリプトの `line` 行目(1 始まり)。
pub fn script_line(line: u32) -> &'static str {
    match line {
        1 => r#"#!/usr/bin/env python3"#,
        2 => r#""""Git を起動せず、現在の worktree と既存の中断印の場所を解決する。"#,
        4 => {
            r#"設定、include、中断したイテレーションの JSON/meta は読まない。返却値は現在の管理構造の"#
        }
        5 => r#"観察であり、中断記録を信頼したり、同 UID の改竄を隔離する証明ではない。"#,
        6 => r#"""""#,
        7 => r#"from __future__ import annotations"#,
        9 => r#"import argparse"#,
        10 => r#"import fcntl"#,
        11 => r#"import hashlib"#,
        12 => r#"import json"#,
        13 => r#"import os"#,
        14 => r#"import stat"#,
        15 => r#"import sys"#,
        16 => r#"import time"#,
        18 => r#"MAX_POINTER = 65536"#,
        19 => r#"MAX_COMPONENTS = 512"#,
        20 => r#"DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK"#,
        23 => r#"class Stop(RuntimeError):"#,
        24 => r#"pass"#,
        27 => r#"def identity(st):"#,
        28 => r#"return st.st_dev, st.st_ino, st.st_mode"#,
        31 => r#"def version(st):"#,
        32 => r#"return identity(st) + (st.st_size, st.st_mtime_ns, st.st_ctime_ns)"#,
        35 => r#"class Observation:"#,
        36 => r#""""親を保持し、戻る前に経路の各要素の同一性を再確認する。""""#,
        37 => r#"def __init__(self):"#,
        38 => r#"self.fds = []"#,
        39 => r#"self.edges = []"#,
        40 => r#"self.count = 0"#,
        41 => r#"self.deadline = time.monotonic() + 5"#,
        43 => r#"def tick(self):"#,
        44 => r#"self.count += 1"#,
        45 => r#"if self.count > MAX_COMPONENTS or time.monotonic() > self.deadline:"#,
        46 => r#"raise Stop("起動前の管理パス検査が上限を超えた")"#,
        48 => r#"def close(self):"#,
        49 => r#"for fd in reversed(self.fds):"#,
        50 => r#"os.close(fd)"#,
        52 => r#"def directory(self, path, missing=False):"#,
        53 => r#"path = os.path.abspath(path)"#,
        54 => r#"fd = os.open(os.path.sep, DIR_FLAGS)"#,
        55 => r#"self.fds.append(fd)"#,
        56 => r#"for name in path.split(os.path.sep)[1:]:"#,
        57 => r#"if not name:"#,
        58 => r#"continue"#,
        59 => r#"self.tick()"#,
        60 => r#"try:"#,
        61 => r#"before = os.stat(name, dir_fd=fd, follow_symlinks=False)"#,
        62 => r#"except FileNotFoundError:"#,
        63 => r#"if missing:"#,
        64 => r#"self.edges.append((fd, name, None, False))"#,
        65 => r#"return None"#,
        66 => r#"raise"#,
        67 => r#"if not stat.S_ISDIR(before.st_mode):"#,
        68 => r#"raise Stop("管理パスの親が通常ディレクトリでない")"#,
        69 => r#"child = os.open(name, DIR_FLAGS, dir_fd=fd)"#,
        70 => r#"self.fds.append(child)"#,
        71 => r#"if identity(before) != identity(os.fstat(child)):"#,
        72 => r#"raise Stop("管理パスの親が検査中に変わった")"#,
        73 => r#"self.edges.append((fd, name, before, False))"#,
        74 => r#"fd = child"#,
        75 => r#"return fd"#,
        77 => r#"def entry(self, parent, name):"#,
        78 => r#"self.tick()"#,
        79 => r#"try:"#,
        80 => r#"st = os.stat(name, dir_fd=parent, follow_symlinks=False)"#,
        81 => r#"except FileNotFoundError:"#,
        82 => r#"st = None"#,
        83 => {
            r#"self.edges.append((parent, name, st, st is not None and not stat.S_ISDIR(st.st_mode)))"#
        }
        84 => r#"return st"#,
        86 => r#"def pointer(self, parent, name, before):"#,
        87 => r#"if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_POINTER:"#,
        88 => r#"raise Stop("管理先を示すファイルが通常形式または読取上限を満たさない")"#,
        89 => r#"fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)"#,
        90 => r#"try:"#,
        91 => r#"if version(before) != version(os.fstat(fd)):"#,
        92 => r#"raise Stop("管理先を示すファイルが検査中に変わった")"#,
        93 => r#"chunks = bytearray()"#,
        94 => r#"while len(chunks) <= before.st_size:"#,
        95 => r#"self.tick()"#,
        96 => r#"part = os.read(fd, min(8192, before.st_size + 1 - len(chunks)))"#,
        97 => r#"if not part:"#,
        98 => r#"break"#,
        99 => r#"chunks.extend(part)"#,
        100 => r#"if len(chunks) != before.st_size or version(before) != version(os.fstat(fd)):"#,
        101 => r#"raise Stop("管理先を示すファイルが読取中に変わった")"#,
        102 => r#"return bytes(chunks)"#,
        103 => r#"finally:"#,
        104 => r#"os.close(fd)"#,
        106 => r#"def check(self):"#,
        107 => r#"for parent, name, before, exact in self.edges:"#,
        108 => r#"self.tick()"#,
        109 => r#"try:"#,
        110 => r#"after = os.stat(name, dir_fd=parent, follow_symlinks=False)"#,
        111 => r#"except FileNotFoundError:"#,
        112 => r#"after = None"#,
        113 => r#"if before is None and after is None:"#,
        114 => r#"continue"#,
        115 => {
            r#"if before is None or after is None or (version if exact else identity)(before) != (version if exact else identity)(after):"#
        }
        116 => r#"raise Stop("起動前の管理パスが検査中に変わった")"#,
        119 => r#"def pointer_path(raw, base, prefix=b""):"#,
        120 => r#"if prefix:"#,
        121 => r#"if not raw.startswith(prefix):"#,
        122 => r#"raise Stop("Git 管理先の指定形式を確認できない")"#,
        123 => r#"raw = raw[len(prefix):]"#,
        124 => r#"raw = raw.rstrip(b"\r\n")"#,
        125 => r#"if not raw or b"\0" in raw or b"\n" in raw or b"\r" in raw:"#,
        126 => r#"raise Stop("Git 管理先の指定形式を確認できない")"#,
        127 => r#"value = os.fsdecode(raw)"#,
        128 => {
            r#"return os.path.abspath(value if os.path.isabs(value) else os.path.join(base, value))"#
        }
        131 => r#"def kind(st):"#,
        132 => r#"if st is None:"#,
        133 => r#"return "absent""#,
        134 => r#"if stat.S_ISDIR(st.st_mode):"#,
        135 => r#"return "directory""#,
        136 => r#"if stat.S_ISREG(st.st_mode):"#,
        137 => r#"return "file""#,
        138 => r#"return "unsafe""#,
        141 => r#"def lock_is_held(parent, item):"#,
        142 => r#"if item is None:"#,
        143 => r#"return False"#,
        144 => r#"if not stat.S_ISREG(item.st_mode):"#,
        145 => r#"raise Stop("保存状態のロックが通常ファイルでない")"#,
        146 => {
            r#"fd = os.open("lock", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)"#
        }
        147 => r#"try:"#,
        148 => r#"if version(item) != version(os.fstat(fd)):"#,
        149 => r#"raise Stop("保存状態のロックが検査中に変わった")"#,
        150 => r#"try:"#,
        151 => r#"fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)"#,
        152 => r#"except BlockingIOError:"#,
        153 => r#"return True"#,
        154 => r#"fcntl.flock(fd, fcntl.LOCK_UN)"#,
        155 => r#"return False"#,
        156 => r#"finally:"#,
        157 => r#"os.close(fd)"#,
        160 => r#"def binding_path(input_path, state_base):"#,
        161 => {
            r#"return os.path.join(state_base, ".repo-bind-" + hashlib.sha256(os.fsencode(input_path)).hexdigest() + ".json")"#
        }
        164 => r#"def read_binding(observation, path):"#,
        165 => r#"parent = observation.directory(os.path.dirname(path), missing=True)"#,
        166 => r#"if parent is None:"#,
        167 => r#"return None"#,
        168 => r#"item = observation.entry(parent, os.path.basename(path))"#,
        169 => r#"if item is None:"#,
        170 => r#"return None"#,
        171 => r#"try:"#,
        172 => r#"held = json.loads(observation.pointer(parent, os.path.basename(path), item))"#,
        173 => r#"except (ValueError, UnicodeError, RecursionError) as exc:"#,
        174 => r#"raise Stop("保存した起動先の対応を読めない。前の状態を人が確認する") from exc"#,
        175 => r#"if (not isinstance(held, dict) or held.get("schema") != 2 or"#,
        176 => {
            r#"any(not isinstance(held.get(key), str) for key in ("input", "top", "repo_admin", "common"))):"#
        }
        177 => r#"raise Stop("保存した起動先の対応が不正。前の状態を人が確認する")"#,
        178 => r#"if not isinstance(held.get("management"), dict):"#,
        179 => r#"raise Stop("保存した管理入口の状態が無い")"#,
        180 => r#"return held"#,
        183 => r#"def stamp(st):"#,
        184 => r#"if st is None:"#,
        185 => r#"return None"#,
        186 => r#"return list(identity(st) if stat.S_ISDIR(st.st_mode) else version(st))"#,
        189 => r#"def held_entry(held, name, st):"#,
        190 => r#"value = stamp(st)"#,
        191 => {
            r#"if held and (name not in held["management"] or held["management"][name] != value):"#
        }
        192 => r#"raise Stop("保存した管理入口が変わった。前の状態と管理先の変更を人が確認する")"#,
        193 => r#"return value"#,
        196 => r#"def resolve(repo, state_base):"#,
        197 => r#"# 呼出側が選んだ repo 自体のリンクは従来の cd -P と同じく物理化する。"#,
        198 => r#"# その後に読む管理ファイルや親はリンクを辿らない。"#,
        199 => r#"input_path = os.path.abspath(repo)"#,
        200 => r#"top = os.path.realpath(input_path)"#,
        201 => r#"state_base = os.path.realpath(os.path.abspath(state_base))"#,
        202 => r#"observation = Observation()"#,
        203 => r#"try:"#,
        204 => r#"anchor_path = binding_path(input_path, state_base)"#,
        205 => r#"held = read_binding(observation, anchor_path)"#,
        206 => r#"if held and (held["input"] != input_path or held["top"] != top):"#,
        207 => r#"raise Stop("起動先が保存した対応と違う。前の状態と起動先の変更を人が確認する")"#,
        208 => r#"root = observation.directory(top)"#,
        209 => r#"dotgit = observation.entry(root, ".git")"#,
        210 => r#"management = {"dotgit": held_entry(held, "dotgit", dotgit)}"#,
        211 => r#"if dotgit is None:"#,
        212 => r#"# 診断だけを選ぶ。bare/subdir でも Git や config 本文は使わない。"#,
        213 => {
            r#"if all(observation.entry(root, name) is not None for name in ("HEAD", "objects", "refs")):"#
        }
        214 => r#"raise Stop("bare: bare リポジトリには使えない")"#,
        215 => r#"ancestor = os.path.dirname(top)"#,
        216 => r#"while ancestor != os.path.dirname(ancestor):"#,
        217 => r#"parent = observation.directory(ancestor)"#,
        218 => r#"if observation.entry(parent, ".git") is not None:"#,
        219 => r#"raise Stop("not-toplevel: --repo が作業ツリーのトップでない")"#,
        220 => r#"ancestor = os.path.dirname(ancestor)"#,
        221 => r#"raise Stop("not-git: 指定した場所に Git の管理入口が無い")"#,
        222 => r#"if stat.S_ISDIR(dotgit.st_mode):"#,
        223 => r#"admin = os.path.join(top, ".git")"#,
        224 => r#"else:"#,
        225 => {
            r#"admin = pointer_path(observation.pointer(root, ".git", dotgit), top, b"gitdir: ")"#
        }
        226 => r#"if held and held["repo_admin"] != admin:"#,
        227 => {
            r#"raise Stop("Git 管理先が保存した対応と違う。前の状態と管理先の変更を人が確認する")"#
        }
        228 => r#"admin_fd = observation.directory(admin)"#,
        229 => r#"management["admin"] = held_entry(held, "admin", os.fstat(admin_fd))"#,
        230 => r#"commondir = observation.entry(admin_fd, "commondir")"#,
        231 => r#"management["commondir"] = held_entry(held, "commondir", commondir)"#,
        232 => {
            r#"common = admin if commondir is None else pointer_path(observation.pointer(admin_fd, "commondir", commondir), admin)"#
        }
        233 => r#"if held and held["common"] != common:"#,
        234 => {
            r#"raise Stop("共有管理先が保存した対応と違う。前の状態と管理先の変更を人が確認する")"#
        }
        235 => r#"common_fd = observation.directory(common)"#,
        236 => r#"management["common"] = held_entry(held, "common", os.fstat(common_fd))"#,
        237 => r#"state_id = hashlib.sha256(os.fsencode(common)).hexdigest()[:16]"#,
        238 => r#"state_path = os.path.join(state_base, state_id)"#,
        239 => r#"state_fd = observation.directory(state_path, missing=True)"#,
        240 => {
            r#"state_root = {"path": state_path, "identity": None if state_fd is None else stamp(os.fstat(state_fd))}"#
        }
        241 => r#"if held and held.get("state_root") != state_root:"#,
        242 => r#"raise Stop("保存した状態の置き場が変わった。前の状態を人が確認する")"#,
        243 => r#"markers = {"inflight": "absent", "stop_mark": "absent"}"#,
        244 => r#"locked = False"#,
        245 => r#"if state_fd is not None:"#,
        246 => r#"locked = lock_is_held(state_fd, observation.entry(state_fd, "lock"))"#,
        247 => r#"markers = {"inflight": kind(observation.entry(state_fd, "inflight")),"#,
        248 => r#""stop_mark": kind(observation.entry(state_fd, "stop-mark.md"))}"#,
        249 => r#"for name in ("lock", "last-verified.json"):"#,
        250 => r#"if kind(observation.entry(state_fd, name)) not in ("absent", "file"):"#,
        251 => r#"raise Stop("保存状態の制御ファイルが通常ファイルでない")"#,
        252 => r#"if markers["inflight"] == "directory":"#,
        253 => r#"inflight_fd = observation.directory(os.path.join(state_path, "inflight"))"#,
        254 => r#"for name in ("meta", "base.json"):"#,
        255 => r#"if kind(observation.entry(inflight_fd, name)) != "file":"#,
        256 => r#"raise Stop("イテレーションの途中の印が通常ファイルを持たない")"#,
        257 => {
            r#"if markers["inflight"] not in ("absent", "directory") or markers["stop_mark"] not in ("absent", "file"):"#
        }
        258 => r#"raise Stop("中断印の種類を安全に確認できない")"#,
        259 => r#"observation.check()"#,
        260 => r#"return {"input": input_path, "top": top, "repo_admin": admin, "common": common,"#,
        261 => r#""state_id": state_id, "state_path": state_path,"#,
        262 => {
            r#""state_exists": state_fd is not None, "markers": markers, "locked": locked, "management": management, "state_root": state_root,"#
        }
        263 => r#""binding_path": anchor_path, "bound": held is not None,"#,
        264 => {
            r#""management_sha256": hashlib.sha256(json.dumps(management, sort_keys=True).encode()).hexdigest()}"#
        }
        265 => r#"finally:"#,
        266 => r#"observation.close()"#,
        269 => r#"def bind(repo, state_base, expected=None):"#,
        270 => r#""""通常の Git 検証後、呼出側が作った state-base に対応だけを初回固定する。""""#,
        271 => r#"result = resolve(repo, state_base)"#,
        272 => {
            r#"if expected is not None and any(result[key] != value for key, value in expected.items()):"#
        }
        273 => r#"raise Stop("Git 検証後に起動先が変わった")"#,
        274 => r#"if result["bound"]:"#,
        275 => r#"return result"#,
        276 => r#"observation = Observation()"#,
        277 => r#"try:"#,
        278 => r#"parent = observation.directory(os.path.dirname(result["binding_path"]))"#,
        279 => r#"name = os.path.basename(result["binding_path"])"#,
        280 => {
            r#"data = json.dumps({"schema": 2, **{k: result[k] for k in ("input", "top", "repo_admin", "common", "management", "state_root")}},"#
        }
        281 => r#"ensure_ascii=True).encode() + b"\n""#,
        282 => r#"observation.check()"#,
        283 => {
            r#"fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)"#
        }
        284 => r#"try:"#,
        285 => r#"offset = 0"#,
        286 => r#"while offset < len(data):"#,
        287 => r#"observation.tick()"#,
        288 => r#"written = os.write(fd, data[offset:])"#,
        289 => r#"if written <= 0:"#,
        290 => r#"raise Stop("起動先の対応を保存できない")"#,
        291 => r#"offset += written"#,
        292 => r#"os.fsync(fd)"#,
        293 => r#"finally:"#,
        294 => r#"os.close(fd)"#,
        295 => r#"os.fsync(parent)"#,
        296 => r#"observation.check()"#,
        297 => r#"result["bound"] = True"#,
        298 => r#"return result"#,
        299 => r#"finally:"#,
        300 => r#"observation.close()"#,
        303 => r#"def main():"#,
        304 => r#"parser = argparse.ArgumentParser(description=__doc__)"#,
        305 => r#"parser.add_argument("--repo", required=True)"#,
        306 => r#"parser.add_argument("--state-base", required=True)"#,
        307 => r#"parser.add_argument("--bind", action="store_true")"#,
        308 => r#"parser.add_argument("--reject-inflight", action="store_true")"#,
        309 => r#"for name in ("top", "repo-admin", "common", "management-sha256"):"#,
        310 => r#"parser.add_argument("--expect-" + name)"#,
        311 => r#"args = parser.parse_args()"#,
        312 => r#"try:"#,
        313 => r#"if args.bind:"#,
        314 => {
            r#"expected = {key: getattr(args, "expect_" + key) for key in ("top", "repo_admin", "common", "management_sha256")}"#
        }
        315 => r#"if any(value is None for value in expected.values()):"#,
        316 => r#"raise Stop("起動先を固定する前に Git で検証した場所が必要")"#,
        317 => r#"result = bind(args.repo, args.state_base, expected)"#,
        318 => r#"else:"#,
        319 => r#"result = resolve(args.repo, args.state_base)"#,
        320 => r#"if args.reject_inflight and result["markers"]["inflight"] != "absent":"#,
        321 => {
            r#"raise Stop("未信頼のイテレーションの途中の印がある。内容を使わず人の確認まで保存する")"#
        }
        322 => r#"print(json.dumps(result, ensure_ascii=True))"#,
        323 => r#"return 0"#,
        324 => r#"except (Stop, OSError, ValueError) as exc:"#,
        325 => r#"reason = str(exc) if isinstance(exc, Stop) else "管理パスを安全に確認できない""#,
        326 => r#"code = "startup-state""#,
        327 => r#"for candidate in ("bare", "not-toplevel", "not-git"):"#,
        328 => r#"if reason.startswith(candidate + ": "):"#,
        329 => r#"code, reason = candidate, reason[len(candidate) + 2:]"#,
        330 => r#"break"#,
        331 => r#"print("ERROR [" + code + "] " + reason, file=sys.stderr)"#,
        332 => r#"return 20"#,
        335 => r#"if __name__ == "__main__":"#,
        336 => r#"sys.exit(main())"#,
        _ => "",
    }
}

/// `argparse.py` の 1833 行目(`parse_args`)。
pub const ARG_PARSE_ARGS_1833: Frame = Frame::lib(
    r#"argparse.py"#,
    r#"parse_args"#,
    1833,
    r#"args, argv = self.parse_known_args(args, namespace)"#,
);
/// `argparse.py` の 1836 行目(`parse_args`)。
pub const ARG_PARSE_ARGS_1836: Frame = Frame::lib(
    r#"argparse.py"#,
    r#"parse_args"#,
    1836,
    r#"self.error(msg % ' '.join(argv))"#,
);
/// `argparse.py` の 1866 行目(`parse_known_args`)。
pub const ARG_PARSE_KNOWN_1866: Frame = Frame::lib(
    r#"argparse.py"#,
    r#"parse_known_args"#,
    1866,
    r#"namespace, args = self._parse_known_args(args, namespace)"#,
);
/// `argparse.py` の 1869 行目(`parse_known_args`)。
pub const ARG_PARSE_KNOWN_1869: Frame = Frame::lib(
    r#"argparse.py"#,
    r#"parse_known_args"#,
    1869,
    r#"self.error(str(err))"#,
);
/// `argparse.py` の 1910 行目(`_parse_known_args`)。
pub const ARG_PARSE_KNOWN_BODY_1910: Frame = Frame::lib(
    r#"argparse.py"#,
    r#"_parse_known_args"#,
    1910,
    r#"option_tuple = self._parse_optional(arg_string)"#,
);
/// `argparse.py` の 2079 行目(`_parse_known_args`)。
pub const ARG_PARSE_KNOWN_BODY_2079: Frame = Frame::lib(
    r#"argparse.py"#,
    r#"_parse_known_args"#,
    2079,
    r#"start_index = consume_optional(start_index)"#,
);
/// `argparse.py` の 2107 行目(`_parse_known_args`)。
pub const ARG_PARSE_KNOWN_BODY_2107: Frame = Frame::lib(
    r#"argparse.py"#,
    r#"_parse_known_args"#,
    2107,
    r#"self.error(_('the following arguments are required: %s') %"#,
);
/// `argparse.py` の 2230 行目(`_parse_optional`)。
pub const ARG_PARSE_OPTIONAL_2230: Frame = Frame::lib(
    r#"argparse.py"#,
    r#"_parse_optional"#,
    2230,
    r#"self.error(msg % args)"#,
);
/// `argparse.py` の 2019 行目(`consume_optional`)。
pub const ARG_CONSUME_2019: Frame = Frame::lib(
    r#"argparse.py"#,
    r#"consume_optional"#,
    2019,
    r#"take_action(action, args, option_string)"#,
);
/// `argparse.py` の 2009 行目(`consume_optional`)。
pub const ARG_CONSUME_2009: Frame = Frame::lib(
    r#"argparse.py"#,
    r#"consume_optional"#,
    2009,
    r#"arg_count = match_argument(action, selected_patterns)"#,
);
/// `argparse.py` の 2001 行目(`consume_optional`)。
pub const ARG_CONSUME_2001: Frame = Frame::lib(
    r#"argparse.py"#,
    r#"consume_optional"#,
    2001,
    r#"raise ArgumentError(action, msg % explicit_arg)"#,
);
/// `argparse.py` の 1987 行目(`consume_optional`)。
pub const ARG_CONSUME_1987: Frame = Frame::lib(
    r#"argparse.py"#,
    r#"consume_optional"#,
    1987,
    r#"raise ArgumentError(action, msg % explicit_arg)"#,
);
/// `argparse.py` の 2174 行目(`_match_argument`)。
pub const ARG_MATCH_2174: Frame = Frame::lib(
    r#"argparse.py"#,
    r#"_match_argument"#,
    2174,
    r#"raise ArgumentError(action, msg)"#,
);
/// `argparse.py` の 1943 行目(`take_action`)。
pub const ARG_TAKE_ACTION_1943: Frame = Frame::lib(
    r#"argparse.py"#,
    r#"take_action"#,
    1943,
    r#"action(self, namespace, argument_values, option_string)"#,
);
/// `argparse.py` の 1106 行目(`__call__`)。
pub const ARG_HELP_CALL_1106: Frame = Frame::lib(
    r#"argparse.py"#,
    r#"__call__"#,
    1106,
    r#"parser.print_help()"#,
);
/// `argparse.py` の 2567 行目(`print_help`)。
pub const ARG_PRINT_HELP_2567: Frame = Frame::lib(
    r#"argparse.py"#,
    r#"print_help"#,
    2567,
    r#"self._print_message(self.format_help(), file)"#,
);
/// `argparse.py` の 2562 行目(`print_usage`)。
pub const ARG_PRINT_USAGE_2562: Frame = Frame::lib(
    r#"argparse.py"#,
    r#"print_usage"#,
    2562,
    r#"self._print_message(self.format_usage(), file)"#,
);
/// `argparse.py` の 2592 行目(`error`)。
pub const ARG_ERROR_2592: Frame = Frame::lib(
    r#"argparse.py"#,
    r#"error"#,
    2592,
    r#"self.print_usage(_sys.stderr)"#,
);
/// `argparse.py` の 2594 行目(`error`)。
pub const ARG_ERROR_2594: Frame = Frame::lib(
    r#"argparse.py"#,
    r#"error"#,
    2594,
    r#"self.exit(2, _('%(prog)s: error: %(message)s\n') % args)"#,
);
/// `argparse.py` の 2580 行目(`exit`)。
pub const ARG_EXIT_2580: Frame = Frame::lib(
    r#"argparse.py"#,
    r#"exit"#,
    2580,
    r#"self._print_message(message, _sys.stderr)"#,
);
/// `argparse.py` の 2573 行目(`_print_message`)。
pub const ARG_PRINT_MESSAGE_2573: Frame = Frame::lib(
    r#"argparse.py"#,
    r#"_print_message"#,
    2573,
    r#"file.write(message)"#,
);
/// `json/__init__.py` の 341 行目(`loads`)。
pub const JSON_LOADS_341: Frame = Frame::lib(
    r#"json/__init__.py"#,
    r#"loads"#,
    341,
    r#"s = s.decode(detect_encoding(s), 'surrogatepass')"#,
);
/// `json/__init__.py` の 346 行目(`loads`)。
pub const JSON_LOADS_346: Frame = Frame::lib(
    r#"json/__init__.py"#,
    r#"loads"#,
    346,
    r#"return _default_decoder.decode(s)"#,
);
/// `json/decoder.py` の 337 行目(`decode`)。
pub const JSON_DECODE_337: Frame = Frame::lib(
    r#"json/decoder.py"#,
    r#"decode"#,
    337,
    r#"obj, end = self.raw_decode(s, idx=_w(s, 0).end())"#,
);
/// `json/decoder.py` の 340 行目(`decode`)。
pub const JSON_DECODE_340: Frame = Frame::lib(
    r#"json/decoder.py"#,
    r#"decode"#,
    340,
    r#"raise JSONDecodeError("Extra data", s, end)"#,
);
/// `json/decoder.py` の 353 行目(`raw_decode`)。
pub const JSON_RAW_DECODE_353: Frame = Frame::lib(
    r#"json/decoder.py"#,
    r#"raw_decode"#,
    353,
    r#"obj, end = self.scan_once(s, idx)"#,
);
/// `json/decoder.py` の 355 行目(`raw_decode`)。
pub const JSON_RAW_DECODE_355: Frame = Frame::lib(
    r#"json/decoder.py"#,
    r#"raw_decode"#,
    355,
    r#"raise JSONDecodeError("Expecting value", s, err.value) from None"#,
);
/// `encodings/utf_8_sig.py` の 23 行目(`decode`)。
pub const ENC_UTF8SIG_23: Frame = Frame::lib(
    r#"encodings/utf_8_sig.py"#,
    r#"decode"#,
    23,
    r#"(output, consumed) = codecs.utf_8_decode(input, errors, True)"#,
);
/// `encodings/utf_16_le.py` の 16 行目(`decode`)。
pub const ENC_UTF16LE_16: Frame = Frame::lib(
    r#"encodings/utf_16_le.py"#,
    r#"decode"#,
    16,
    r#"return codecs.utf_16_le_decode(input, errors, True)"#,
);
/// `encodings/utf_16_be.py` の 16 行目(`decode`)。
pub const ENC_UTF16BE_16: Frame = Frame::lib(
    r#"encodings/utf_16_be.py"#,
    r#"decode"#,
    16,
    r#"return codecs.utf_16_be_decode(input, errors, True)"#,
);
/// `encodings/utf_32_le.py` の 11 行目(`decode`)。
pub const ENC_UTF32LE_11: Frame = Frame::lib(
    r#"encodings/utf_32_le.py"#,
    r#"decode"#,
    11,
    r#"return codecs.utf_32_le_decode(input, errors, True)"#,
);
/// `encodings/utf_32_be.py` の 11 行目(`decode`)。
pub const ENC_UTF32BE_11: Frame = Frame::lib(
    r#"encodings/utf_32_be.py"#,
    r#"decode"#,
    11,
    r#"return codecs.utf_32_be_decode(input, errors, True)"#,
);
