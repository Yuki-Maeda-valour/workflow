#!/usr/bin/env python3
"""R4H-2(#548)専用の比較器。旧版 host-check.py の frontmatter の読み取りと許可の規則の判定を、Rust の部品と全件比べる。

  <本家 CPython 3.10.11> -B native/ci/check_r4h2.py --fixture <r4h_contract の絶対パス>
  <…> --fixture <…> --seed <数> [--scale <倍>]   # 別の種。固定した件数と一覧との比較だけを省く
  <…> --fixture <…> --record                     # 旧テストの入力(r4h2_cases.json)を記録し直す(手動)
  <…> --fixture <…> --write-d5                   # D5の差の一覧(r4h2_d5.json)を作り直す(手動)

- 旧版は 2 つの環境で流す。旧版 on は PyYAML 6.0.3 を読める環境、旧版 off は `import yaml` が本当に失敗する環境。
  Rust も、YAML との照らし合わせをする形と省く形の 2 つを流す。on と「する形」、off と「省く形」を全件比べ、差は認めない。
- D5の差(旧版 off が通し、旧版 on と Rust が照らし合わせで止める入力の差)は `r4h_fixtures/r4h2_d5.json` に固定する。
  印があるのに差が出ない・印の無い差が出る・理由が照らし合わせの文でない・逆向き(off が止めて on が通す)は、どれも失敗。
- 場面の組: A 旧テストの入力・B 手で選んだ境目・C 決まった種から作る frontmatter・D 決まった種から作る規則と設定・
  E 全部の文字番号の走査。組ごとの件数を固定する。
- 旧版の `raise` は、行の番号ごとに 1 回以上通す。到達できない物は `UNREACHABLE` に理由つきで固定する。
- 拒否の理由に、入力の印(`SECRET_R4H2`)が出ないことを全件で確かめる。
- 比較の前に、比較器自身の検査(`test_r4h2.py`)を必ず流す。
- 最後の行が `R4H-2: 合格` で終了 0 なら合格。別の種の回の最後の行は `R4H-2(別の種): 不一致 0`。
"""
import argparse
import ast
import collections
import concurrent.futures
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import random
import sys
import time
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import stages  # noqa: E402
from support_native import run_command  # noqa: E402

FIXTURES = HERE / 'r4h_fixtures'
LEGACY = ROOT / 'plugins/dev-workflow/skills/ship-task/scripts/host-check.py'
LEGACY_SHA256 = '62f3bed9364717214563661298d1d148209d9d75f125cd149e9ae515b923a68d'
OLD_TESTS = ROOT / 'scripts/test_host_check.py'
DRIVER = FIXTURES / 'r4h2_driver.py'
CASES_JSON = FIXTURES / 'r4h2_cases.json'
D5_JSON = FIXTURES / 'r4h2_d5.json'
# 比較器自身の検査と比較の合計の期限(秒)。build.py の R4H2_TIMEOUT(4 分)より短い。
INNER_TIMEOUT = 220
WORKERS = min(4, os.cpu_count() or 1)
BATCH = 20000
SEED = 548
COUNT_C = 20000
COUNT_D = 16000
DEPTHS = (5, 6, 7)
MARK = 'SECRET_R4H2'
FIXTURE = None
DEADLINE = None


class Mismatch(AssertionError):
    """旧版と Rust の結果か、固定した印が違う。"""


def load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


driver = load_module(DRIVER, 'r4h2_driver')


def points(value):
    return list(map(ord, value))


def value(item):
    """設定の値を、入口へ渡す形にする。"""
    return driver.value_out(item)


# ---------------------------------------------------------------- 前提

def python_requirements(*, version=None, implementation=None, euid=None, yaml_version=None):
    """本家 CPython 3.10.11・root 以外・PyYAML 6.0.3 でなければ、比較の前に止める。"""
    version = tuple(sys.version_info[:3]) if version is None else version
    implementation = sys.implementation.name if implementation is None else implementation
    euid = os.geteuid() if euid is None else euid
    if yaml_version is None:
        try:
            import yaml
            yaml_version = yaml.__version__
        except ImportError:
            yaml_version = 'なし'
    if implementation != 'cpython' or version != (3, 10, 11):
        raise RuntimeError(f'本家の CPython 3.10.11 が要る(今は {implementation} {version})')
    if euid == 0:
        raise RuntimeError('root 以外の通常の利用者で流す')
    if yaml_version != driver.PYYAML_VERSION:
        raise RuntimeError(f'PyYAML {driver.PYYAML_VERSION} が要る(今は {yaml_version})')


def legacy_requirements(path=None):
    if hashlib.sha256((path or LEGACY).read_bytes()).hexdigest() != LEGACY_SHA256:
        raise RuntimeError('旧版 host-check.py の SHA-256 が固定した値と違う')


def fixture_path(text):
    path = Path(text)
    if not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK):
        raise RuntimeError('--fixture は、今回作った r4h_contract の絶対パスにする')
    return path


# ---------------------------------------------------------------- 起動

def remaining():
    if DEADLINE is None:
        return INNER_TIMEOUT
    left = DEADLINE - time.monotonic()
    if left <= 0:
        raise RuntimeError(f'内側の期限({INNER_TIMEOUT} 秒)を過ぎた')
    return left


def parse_replies(run, rows, label):
    """子の結果を `id` の順に読む。失敗・件数の不足・`id` の欠けと重複は、比べる前に止める。"""
    if run.timed_out or run.returncode != 0 or run.stderr:
        raise RuntimeError(f'{label} の失敗: 終了 {run.returncode}・時間切れ {run.timed_out}・{run.stderr[-2000:]!r}')
    replies = [json.loads(line) for line in run.stdout.splitlines()]
    if [reply.get('id') for reply in replies] != [row['id'] for row in rows]:
        raise RuntimeError(f'{label} の結果の id が、渡した行と違う(渡した {len(rows)} 件・返った {len(replies)} 件)')
    if any(('ok' in reply) == ('error' in reply) for reply in replies):
        raise RuntimeError(f'{label} の結果の形が違う')
    return replies


def run_side(argv, rows, label, env=None):
    """行を並びの数に分けて流し、元の順の結果を返す。"""
    if not rows:
        return []
    ids = [row['id'] for row in rows]
    if len(set(ids)) != len(ids):
        raise RuntimeError(f'{label} へ渡す id が重複している')

    def one(part):
        data = ''.join(json.dumps(row, separators=(',', ':')) + '\n' for row in part).encode()
        return parse_replies(run_command(argv, cwd='/', env=env, input=data, timeout=remaining()), part, label)
    size = max(1, -(-len(rows) // WORKERS))
    parts = [rows[at:at + size] for at in range(0, len(rows), size)]
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
        return [reply for part in pool.map(one, parts) for reply in part]


def legacy(rows, mode, source=None):
    # -S は site-packages を読まないので、off では `import yaml` が本当に失敗する(起動した側でも確かめる)。
    flags = ['-I', '-B'] + (['-S'] if mode == 'off' else [])
    return run_side([sys.executable, *flags, str(DRIVER), str(source or LEGACY), mode], rows, f'旧版 {mode}')


def rust_rows(rows):
    """Rust へ渡す行。frontmatter は、照らし合わせをする形と省く形の 2 行にする。"""
    out = []
    for row in rows:
        if row['op'] == 'frontmatter_grants':
            out += [{**row, 'id': row['id'] + mark, 'args': {**row['args'], 'cross_check': cross}}
                    for mark, cross in (('#on', True), ('#off', False))]
        else:
            out.append(row)
    return out


def rust(rows):
    env = {'PATH': os.environ.get('PATH', os.defpath), 'R4H_CONTRACT_PARTS': '1'}
    return run_side([str(FIXTURE)], rust_rows(rows), 'Rust', env)


# ---------------------------------------------------------------- 照らし

# 旧版の `cross_check_yaml` の理由の文。D5の差は、この文だけで起きる。
CROSS_REASONS = (
    'allowed-tools を持つ frontmatter が大きすぎるか、アンカーと別名を使う',
    'allowed-tools のある frontmatter を YAML として読めない',
    'エスケープのある frontmatter を YAML として読めない',
    'YAML として読むと allowed-tools の鍵が違う形で現れる',
    'YAML として読むと allowed-tools の値が文字列か文字列の列でない',
    'YAML として読むと frontmatter が対応表でない',
    'YAML として読んだ allowed-tools と食い違う',
)


def outcome(reply):
    return ('error', reply['error']) if 'error' in reply else ('ok', reply['ok'])


def show(row, old, new):
    return f"{row['id']}: {row['op']} {json.dumps(row['args'], ensure_ascii=True)[:600]}\n  旧版: {str(old)[:300]}\n  Rust: {str(new)[:300]}"


def verify(rows, on, off, native):
    """旧版 on・off と Rust を全件比べ、D5の差の `[id, 理由]` の列と、旧版が通った `raise` の行を返す。"""
    frontmatter = [row for row in rows if row['op'] == 'frontmatter_grants']
    if not rows or (len(on), len(off), len(native)) != (len(rows), len(frontmatter), len(rows) + len(frontmatter)):
        raise RuntimeError('比べる件数が違う')
    by_id = {reply['id']: outcome(reply) for reply in native}
    without = {reply['id']: outcome(reply) for reply in off}
    d5, lines, problems = [], set(), []
    for row, reply in zip(rows, on):
        old = outcome(reply)
        if old[0] == 'error':
            lines.add(reply['line'])
        two = row['op'] == 'frontmatter_grants'
        pairs = [(old, by_id[row['id'] + ('#on' if two else '')])]
        if two:
            pairs.append((without[row['id']], by_id[row['id'] + '#off']))
        for left, right in pairs:
            if left != right:
                problems.append(show(row, left, right))
            for side in (left, right):
                if side[0] == 'error' and MARK in side[1][1]:
                    problems.append(f"{row['id']}: 拒否の理由に入力の印が出た")
        if two and old != without[row['id']]:
            if without[row['id']][0] != 'ok' or old[0] != 'error':
                problems.append(f"{row['id']}: 逆向きの差(旧版 off {without[row['id']]}・旧版 on {old})")
            elif old[1][0] != 'Unclear' or old[1][1] not in CROSS_REASONS:
                problems.append(f"{row['id']}: 照らし合わせと別の原因の差: {old[1]}")
            else:
                d5.append([row['id'], old[1][1]])
    if problems:
        raise Mismatch(f'不一致 {len(problems)} 件\n' + '\n'.join(problems[:20]))
    return d5, lines


def verify_d5(found, expected, group):
    """D5の差の印と、実際に出た差の完全一致。"""
    if [list(item) for item in found] != [list(item) for item in expected]:
        have, want = {item[0] for item in found}, {item[0] for item in expected}
        raise Mismatch(f'組 {group} の D5の差が固定した一覧と違う(印だけ {sorted(want - have)[:10]}・差だけ {sorted(have - want)[:10]})')


def digest(d5):
    return {'count': len(d5), 'sha256': hashlib.sha256(json.dumps(d5, ensure_ascii=True, separators=(',', ':')).encode()).hexdigest()}


# ---------------------------------------------------------------- 旧版の `raise` の網羅

# 到達できない `raise`: {関数の名前と理由の文: 理由}
UNREACHABLE = {
    ('parse_frontmatter_lines', '値にタブがある'):
        '鍵の字面がある範囲のタブは、先に「改行の読み方が分かれうる文字かタブがある」で止まる',
    ('parse_frontmatter_lines', '字下げにタブがある'):
        '鍵の字面がある範囲のタブは、先に「改行の読み方が分かれうる文字かタブがある」で止まる',
}


def raise_sites(source):
    """移した範囲(`split_rules` から `judge_rules` まで)の `raise` と、補助の `stop()` の呼び出しの (行の範囲, 関数, 理由)。"""
    functions = [node for node in ast.parse(source).body if isinstance(node, ast.FunctionDef)]
    names = [node.name for node in functions]
    sites = []
    for function in functions[names.index('split_rules'):names.index('judge_rules') + 1]:
        helpers = [node for node in ast.walk(function) if isinstance(node, ast.FunctionDef) and node.name == 'stop']
        inside = {id(node) for helper in helpers for node in ast.walk(helper)}
        for node in ast.walk(function):
            if id(node) in inside:
                continue
            if isinstance(node, ast.Raise):
                texts = [part.value for part in ast.walk(node) if isinstance(part, ast.Constant) and isinstance(part.value, str)]
                sites.append((node.lineno, node.end_lineno, function.name, texts[-1]))
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'stop':
                sites.append((node.lineno, node.end_lineno, function.name, 'stop()'))
    return sorted(sites)


def check_raises(lines, sites):
    unreached = {(name, text) for first, last, name, text in sites if not any(first <= line <= last for line in lines)}
    if unreached != set(UNREACHABLE):
        raise Mismatch(f'通っていない raise が、到達できない物の一覧と違う: 通っていない {sorted(unreached - set(UNREACHABLE))}・'
                       f'一覧にあるのに通った {sorted(set(UNREACHABLE) - unreached)}')
    return len(sites) - len(unreached)


# ---------------------------------------------------------------- 組 A: 旧テストの入力

FULL_CLASSES = ('FrontmatterTests', 'InclusionTests', 'SplitRulesParityTests')
# skill を足すたびに変わる、実際の SKILL.md を読むテスト。
EXCLUDED_TESTS = {'FrontmatterTests.test_real_plugin_skills_parse_without_grants'}
RECORDED = {
    'frontmatter_grants': lambda raw: {'raw': raw.hex(), 'depth': 5},
    'judge_rules': lambda rules, allow, classifier=False: {
        'rules': list(map(points, rules)), 'allow': list(map(points, allow)), 'classifier': classifier},
    'host_split': lambda text: {'value': points(text)},
    'split_rules': lambda text: {'value': points(text)},
    'validate_direct_allow_rules': lambda rules, kind: {'rules': value(rules), 'kind': points(kind)},
}


def direct_tests(source):
    """記録が要る旧テストの名前。3 つのクラスは全部、`DirectAllowTests` は対象の関数を直接呼ぶ物だけ。"""
    names = set()
    for cls in (node for node in ast.parse(source).body if isinstance(node, ast.ClassDef)):
        for test in (node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name.startswith('test')):
            direct = any(isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in RECORDED
                         and isinstance(node.func.value, ast.Name) and node.func.value.id == 'HC' for node in ast.walk(test))
            if cls.name in FULL_CLASSES or (cls.name == 'DirectAllowTests' and direct):
                names.add(f'{cls.name}.{test.name}')
    return names - EXCLUDED_TESTS


def record_cases():
    """旧テストを流し、テストのファイルから直接呼んだ対象の関数の引数を記録する。"""
    module = load_module(OLD_TESTS, 'r4h2_old_tests')
    wanted = direct_tests(OLD_TESTS.read_text(encoding='utf-8'))
    cases, current = [], []

    def wrap(op, original):
        def called(*args, **kwargs):
            if sys._getframe(1).f_code.co_filename == str(OLD_TESTS):
                row = {'op': op, 'args': RECORDED[op](*args, **kwargs)}
                if row not in current:
                    current.append(row)
            return original(*args, **kwargs)
        return called
    for op in RECORDED:
        setattr(module.HC, op, wrap(op, getattr(module.HC, op)))
    for name in sorted(wanted):
        current.clear()
        cls, method = name.split('.')
        result = unittest.TestResult()
        getattr(module, cls)(method).run(result)
        if not result.wasSuccessful() or result.skipped or not current:
            raise RuntimeError(f'旧テスト {name} を記録できない: {result.errors}{result.failures}{result.skipped}')
        cases += [{'id': f'A-{name}-{index}', **row} for index, row in enumerate(current)]
    return cases


def group_a():
    cases = json.loads(CASES_JSON.read_text(encoding='utf-8'))['cases']
    check_case_names(cases, direct_tests(OLD_TESTS.read_text(encoding='utf-8')))
    return cases


def check_case_names(cases, wanted):
    names = {case['id'][2:].rsplit('-', 1)[0] for case in cases}
    if names != wanted:
        raise Mismatch(f'記録した旧テストの名前が違う(記録が無い {sorted(wanted - names)}・余り {sorted(names - wanted)})。--record で記録し直す')


# ---------------------------------------------------------------- 組 B: 手で選んだ境目

def fm_text(body, opening='---\n', closing='---\n'):
    return opening + body + closing


# `[]` と `{}` の入れ子(列の中の 1 組の対応表・`?` の鍵・閉じ忘れ・括弧の取り違え・改行・注釈)。
FLOWS = ('[a: {b: c, d: e}]', '[x, a: {b: c, d: e}]', '["a": {b: c, d: e}]', '[a: {b, c: d}]', '[a: {b: {c: d, e: f}}]', '[a: {b: c, d: e}, f: {g: h, i: j}]', '[a: {b: [c: {d: e, f: g}], h: i}]', '[a: {}, b: {c: d, e: f}]',
         '{a: [b: {c: d, e: f}]}', '[[a: {b: c, d: e}]]', '[{a: b, c: d}, e: f]', '[? a : {b: c, d: e}]', '[? a : b, c: {d: e, f: g}]', '[? a, b: {c: d, e: f}]', '[a: {? b : c, ? d : e}]', '[a: {b: c, d: e,},]', '[a: {b: c,\n  d: e}]',
         '[a: # c\n  {b: c, # d\n  d: e}]', '[a: !!map {b: c, d: e}]', '[a: {b: c, d: e}, a: f]', '["a":{"b":c,"d":e}]', '[a: [b: c, d: e]]', '[a: [b, c: {d: e, f: g}], h]', '[a: {: b, c: d}]', '[a: b: c]', '[a: {b: c: d}]', '[: a]', '[a, : b]', '[a: b, : c]', '[:]', '[?]', '[? ]', '[a:]', '[a\n  b: c]', '[a\n  : b]',
         '[[a, b]: c]', '[{a: b}: c]', '[{a: b, c: d}: e]', '[a: {b: c, d: e]', '[a: {b: c, d: e]}', '[a: {b: c, d: e}', '[a: [b: c, d: e}]', '[a: {b: c}}]', '[a: {b: c}]]', '{a: [b: c}]', '[a: {b: c d: e}]', '[a: {b: c} d: e]', '[a: {b: c}, , d: e]', '{a: b: c}', '[a: {b: c, d: e}: f]', '[a: ? b]', '[a ? b : c]')


def frontmatter_texts():
    """(名前, 文かバイト列)の列。"""
    key = 'allowed-tools: Read\n'
    escape = 'q: a\\b\n'
    out = []

    def add(name, *texts):
        out.extend((f'{name}-{index}', text) for index, text in enumerate(texts))
    # 範囲: 改行の種類・BOM・開きと閉じの行・先頭の空白
    add('empty', '', '-', '--', '---', '---\n', '---\n---', '---\n---\n', 'x---\n', '\n\n', '\ufeff', '\ufeff---')
    add('region', *(fm_text(key, opening=o, closing=c) for o in ('---\n', '---\r\n', '--- \t\n', '---\r\r\n', '---\r\r', '---\ufeff\n', '---\x0b\n',
                                                                '\ufeff---\n', '\ufeff\ufeff---\n', '\u200b---\n', ' ---\n', '\n---\n', '---\n\n', '---\n \n', '---x\n', '---\x85\n')
                    for c in ('---\n', '---', '---\r\n', '--- \n', '---\r', '---x\n', '---\r\r\n', '\n---\n', ' ---\n', '...\n')))
    add('region-escape', *(fm_text(escape, opening=o, closing=c) for o in ('---\n', '---\r\n', '---\r\r\n', '---\r\r', '---\ufeff\n', '---x\n', '\n---\n')
                           for c in ('---\n', '---', '---\r', '---x\n', '...\n', '', 'x: y --- z\n---\n')))
    add('region-plain', *(fm_text('name: x\n', opening=o, closing=c) for o in ('---\n', '---\r\r', '----\n', '---\ufeff\n')
                          for c in ('---\n', '', '---x\n', 'a --- b\n---\n')))
    add('reopen', '---\nallowed-tools: Read\n---\r\r\nx\n---\n', '---\n---\n' + key + '---\n', '---\n---\n' + key, '---\n---\nx\n---\n' + key, '---\n---\n---\n' + key, '---\n\n---\n' + key)
    add('crlf', '---\r\nallowed-tools:\r\n  - Read\r\n  - Grep\r\n---\r\n', '---\r\nname: x\r\nq: a\\b\r\n---\r\n', '---\r\nallowed-tools: Read\r\r\n---\r\n',
        '---\nname: x\rallowed-tools: Read\n---\n')
    out.append(('bytes-0', b'---\nname: \xff\xfe\nallowed-tools: Read\n---\n'))
    out.append(('bytes-1', b'---\nq: "\\x\xe3\x81"\n---\n'))
    out.append(('bytes-2', b'\xef\xbb\xbf---\nq: a\\b\xc3\n---\n\xf0\x9f'))
    # 値の形
    values = ['', 'Read', 'Read,Grep', 'Read, Grep', 'Read Grep', ' Read ', 'Bash(git add *), Read', 'Bash(a, b) Read', '"Read"', '"Read, Grep"', "'Read'", "'It''s'",
              '"a"b"', '"', "'", '""', "''", '" "', '"a', "'a", '"Read" ', '"R\\ead"', '[]', '[ ]', '[Read]', '[Read, Grep]', '[Read , "Grep", \'Edit\']', '[Read,]', '[,Read]',
              '["Read]', '["a, b"]', '[Read', 'Read]', '[Read] x', '[{a: b}]', '[[Read]]', '["Bash(a, b)", Read]', '["Bash(a b)"]', '["Read Grep"]', '[Read Grep]', '[""]', '[a"b"]',
              '|', '>', '|-', '>-', '&a Read', '*a', '!!str Read', '!x Read', '%x', '@x', '`x', '? x', ': x', '- Read', '# c', '#c', 'Read #c', 'Read # c', 'Read: x', 'Read:', 'a:b',
              '~', 'null', 'NULL', 'yes', 'true', '1', '1.5', '0x1f', '1e3', '2026-01-02', '2026-13-02', '<<', '=', 'Grep((x) Bash(y))', '((', 'a)b c', '(a b', 'Read\u00a0Grep', 'Read\u3000',
              'Read\x7f', 'Read\x01', 'Read\x1fGrep', '{Read: x}', '{}', "Bash(it's *)", 'Read,,Grep', ',', ', ,', '日本語', '\U0001f600']
    add('value', *(f'---\nname: x\nallowed-tools: {v}\n---\n' for v in values))
    add('value-item', *(f'---\nallowed-tools:\n  - {v}\nname: x\n---\n' for v in values))
    add('value-after-escape', *(f'---\nq: a\\b\nallowed-tools: {v}\n---\n' for v in ('Read', '[Read]', '"x"', '~', '1')))
    # 鍵の行
    keys = ['allowed-tools', 'allowed-tools ', 'allowed-tools  ', 'Allowed-Tools', 'allowed_tools', 'allowedtools', 'allowed--tools', '-allowed-tools', 'allowed-tools-', 'x-allowed-tools',
            'xallowed-tools', 'allowed-toolsx', 'disallowed-tools', 'allowed-tool\u017f', '\u0130allowed-tools', '\u0131allowed-tools', '\u017fallowed-tools', '\u212aallowed-tools', '\u00e9allowed-tools',
            '1allowed-tools', '_allowed-tools', '"allowed-tools"', "'allowed-tools'", '? allowed-tools', '[allowed-tools]', '{allowed-tools', '&a allowed-tools', '!!str allowed-tools', 'allowed-tools x',
            'x allowed-tools', '#allowed-tools', '# allowed-tools', ' allowed-tools', '<<', 'a.allowed-tools']
    add('key', *(f'---\nname: x\n{k}: Read\n---\n' for k in keys))
    add('key-line', *(f'---\n{line}\n---\n' for line in ('allowed-tools', 'allowed-tools:Read', 'allowed-tools:', 'allowed-tools:\n', 'allowed-tools Read', 'x: allowed-tools', 'x: y\n  allowed-tools: Read',
                                                        'allowed-tools: Read\nallowed-tools: Grep', 'allowed-tools: []\nallowed-tools: Read', 'allowed-tools: Read\nx: allowed-tools', 'x:y', 'x', 'x\nallowed-tools: Read')))
    # ブロック列と続きの行
    add('block', *(f'---\nallowed-tools:{body}\n---\n' for body in (
        '\n- Read', '\n-', '\n- ', '\n  -', '\n  - ', '\n  - Read\n  -', '\n  -Read', '\n  - Read\n - Grep', '\n  - Read\n\n  - Grep', '\n  - Read\n   \n  - Grep', '\n  x', '\n  x: y', '\n  # c\n  - Read',
        '\n  - Read # c', '\n  -  Read ', '\n  - "Read"', '\n  - - Read', '\n  - Bash(a b)', '\n  - a b', '\n  - "a b"', '\n- Read\nname: x', '\n- Read\n  name: x', ' Read\n\nname: x', ' Read\n \n  \nname: x',
        ' Read\n  Grep', ' [Read]\n  x', ' "Read\n  Grep"', ' [Read,\n  Grep]', '\nname: x', '\n\n\n', '\n  -\tRead', '\tRead', ' Read\tGrep', '\n\t- Read', '\n  - Bash((a) b)')))
    # 注釈・字下げ・記号の行・改行の読み方が分かれうる文字
    add('lines', *(f'---\n{lines}\n---\n' for lines in (
        '# c\nallowed-tools: Read', 'x: y\n  # c\nallowed-tools: Read', '# c\nq: a\\b', ' name: x\n q: a\\b', '\tname: x\n q: a\\b', '  name: x', '\n name: x', '"a": 1\nq: a\\b', '"a": 1', '[a]\nq: a\\b', '? a\n: b\nq: a\\b',
        '%x\nq: a\\b', '\u00a0\nallowed-tools: Read', '\u3000\nq: a\\b', 'q: "\\u0061"', 'q: \'\\\'', '\\: x', 'q: \\', 'x: y\nq: a\\b\nz', 'z\nq: a\\b')))
    for name, char in (('cr', '\r'), ('nel', '\x85'), ('ls', '\u2028'), ('ps', '\u2029'), ('tab', '\t'), ('vt', '\x0b'), ('ff', '\x0c'), ('fs', '\x1c'), ('nul', '\0'), ('bom', '\ufeff'), ('fffe', '\ufffe'), ('bell', '\x07')):
        add(f'char-{name}', f'---\nx: a{char}b\nallowed-tools: Read\n---\n', f'---\nx: a{char}b\nq: a\\b\n---\n', f'---\nx: a{char}b\n---\n', f'---\n{char}x: y\nq: a\\b\n---\n')
    # 照らし合わせ: 食い違い・鍵の形・大きさ・読み直し
    nested = ('meta:\n  a: |\n    x\n', 'meta:\n  a:\n  |\n    foo\n', 'meta:\n  a:\n  >\n    foo\n', 'meta:\n  a:\n  |-\n    foo\n', 'meta:\n  a:\n  |2\n    foo\n',
              'meta:\n  - a:\n    |\n      foo\n    b: c\n', 'meta:\n  - a:\n    >\n      foo\n    b: c\n', 'meta:\n  - a:\n    |-\n      foo\n    b: c\n', 'meta:\n  - a:\n    |2\n      foo\n    b: c\n',
              'meta:\n  a: x\n  |\n    foo\n', 'meta:\n  |\n    foo\n', 'meta:\n  a:\n  |\n    foo\n  : b\n', 'meta:\n  ? |\n    a\n  : b\n', 'meta:\n  <<: {a: b}\n', 'meta:\n  <<: [{a: b}, {a: c}]\n', 'meta:\n  <<: x\n',
              'meta: {a: 1, a: 2}\n', 'meta:\n  a: 1\n  a: 2\n', 'meta: [2026-02-30]\n', 'meta: [2026-02-28 24:00:00]\n', 'meta: [2026-02-28T01:02:03Z]\n', 'meta: [0b, 0x, 08, 1:60]\n', 'meta: !!int x\n',
              'meta: !!binary "a"\n', 'meta: !!omap [a: b]\n', 'meta: !!omap [a]\n', 'meta: !!set {a}\n', 'meta: !!python/none x\n', 'meta: !x y\n', 'meta: &a [b]\n', 'meta: *a\n', 'meta: {[a]: b}\n', 'meta: {? [a] : b}\n',
              'a: b: c\n', 'a: "b\n', 'a: [b\n', 'a: {b\n', '1: x\n', '~: x\n', 'yes: x\n', '1.5: x\n', '2026-01-02: x\n', 'null: x\n', '=: x\n', 'x: =\n', 'x: %y\n', 'x: @y\n', 'x: `y\n', 'x: - y\n', 'x: |\n  y\n z\n',
              'secret_paths: [a]\nsecret_paths: [b]\n', '...\n', 'x: y\n...\nz: w\n', 'x: y\n--- z\n', 'x: ' + '9' * 4300 + '\n', 'x: ' + '9' * 4301 + '\n', 'x: 0x' + 'f' * 5000 + '\n', 'k' * 1025 + ': x\n', 'k' * 1024 + ': x\n',
              'x: "\\ud800"\n', 'x: "\\uZZZZ"\n', 'x: "\\q"\n', 'x: \'a\n  b\'\n', 'x: a\n  b\n', 'x: a\n  b: c\n', 'x:\n- a\n- b\n', 'x: !!str\n', 'x: !!null y\n', 'x: !!bool y\n', 'x: !!float y\n', 'x: !!timestamp y\n')
    add('cross-key', *(f'---\n{text}{key}---\n' for text in nested), *(f'---\n{key}{text}---\n' for text in nested))
    add('cross-escape', *(f'---\n{text}{escape}---\n' for text in nested), *(f'---\n{escape}{text}---\n' for text in nested))
    add('flow-key', *(f'---\nx: {flow}\n{key}---\n' for flow in FLOWS))
    add('flow-escape', *(f'---\n{escape}x: {flow}\n---\n' for flow in FLOWS))
    add('cross-both', *(f'---\n{text}---\n' for text in (
        'x: &a b\nallowed-tools: Read\ny: *a\n', 'q: a\\b & *\n', 'q: "a\\"b"\nallowed-tools: Read, Grep\n', 'allowed-tools: Read;Grep\n', 'allowed-tools: "Read\u3000Grep"\n',
        'q: a\\b: c\n', "q: it's \\ a: b\n", "it's: \\ a: b\n", 'q:  \\n x: y\nz: "w: v"\n', 'q: [\\\n', "q: 'a\\\n", 'q: a\\b: c\nx: [\n', 'q: a\\b: c\nx: {a: b}\n', 'q: a\\b: c\nx: >\n  y: z: w\n', 'q: a\\b: c\n1: x\n',
        '日本: \\ a: b\n', 'a.b: \\ a: b\n', 'q:\n  \\ a: b: c\n', 'q: a\\b: c\n"allowed\\x2dtools": Read\n', 'q:\n  "allowed\\x2dtools": Read\n', 'x\\\n', 'x\\y\nz\n', '\\\n', 'x: \\\n  y: z\n')))
    for size in (65535, 65536, 65537):
        for name, line in (('key', key), ('escape', escape)):
            pad = size - len(line.rstrip('\n')) - len('d: \n')
            out.append((f'size-{name}-{size}', f'---\nd: {"a" * pad}\n{line}---\n'))
    # 秘匿: 印を規則・値・鍵に入れて、拒否させる
    add('mark', *(f'---\n{text}\n---\n' for text in (
        f'allowed-tools: "{MARK}\\x"', f'allowed-tools: [{MARK}, [x]]', f'allowed-tools: {MARK} # c', f'allowed-tools: {MARK}\n  x', f'allowed-tools: Read\nx: {MARK}: y: z', f'{MARK} allowed-tools: x', f'"{MARK}": allowed-tools',
        f'allowed-tools: Read\n{MARK}: allowed-tools', f'q: [\\{MARK}', f'? {MARK}\\\n: x', f'allowed-tools:\n  - {MARK} x', f'allowed-tools: Grep(({MARK}) x)', f'allowed-tools: Read\n{MARK}: *a', f'q: \\ {MARK}: x\n1: x',
        f'allowed-tools: Read;{MARK}', f'allowed-tools: 1\nx: {MARK}', f'allowed-tools: Read\nx: !{MARK} y')))
    return out


SPEC_WORDS = ('git', 'git add', 'git log', 'npm run build', 'ls', './x.sh', 'a=b', 'x a=b', 'cat a:b', 'command', 'description', 'timeout 5 x', 'find . -name x', 'echo é', 'a;b', 'a|b', '"x"', 'a\\b')
HASHES = ('0' * 64, 'a' * 64, '1' * 64, 'b' * 64)


def source_row(kind='user', source=HASHES[0], present=True, settings=None):
    return {'kind': kind, 'source': source, 'present': present, 'settings': settings}


def rule_rows():
    """規則・設定の境目の (名前, op, 引数) の列。"""
    hc = legacy_module()
    out = []

    def add(name, op, *rows):
        out.extend((f'{name}-{index}', op, args) for index, args in enumerate(rows))
    tools = sorted(hc.KNOWN_TOOLS)
    unknown = ['Agent', 'Task', 'read', 'BASH', 'Read1', 'mcp__a__b', 'mcp__a_b-1__c', 'mcp____', 'mcp__a__', 'mcp____a', 'mcp_____', 'mcp______', 'mcp__a_b', 'mcp__a__b__c', 'mcp__é__b', 'mcp__a__*', 'Mcp__a__b', '']
    specs = ['', '*', '**', ' *', ':*', 'x', 'x ', ' x', 'x:*', 'x *', 'x  *', 'x *:*', 'x:* ', 'x*', '/', '/x', '//', '//x', '~/x', './x', '$X', 'a(b', 'a)b', 'a\nb', 'a\tb', 'a\u00a0b', 'a\u3000*', 'x :*', 'x : *', '\ud800', '\udc00 *', '\ud83d\ude00', '\U0001f600',
             *SPEC_WORDS, *(word + ':*' for word in SPEC_WORDS), *(word + ' *' for word in SPEC_WORDS),
             *(head + suffix for head in sorted(hc.BASH_SPECIAL_HEADS) for suffix in ('', ' x', ' *')),
             *(field + suffix for field in sorted(hc.SHELL_INPUT_FIELDS) for suffix in (':x', ':*', ' : x', 'x:y', ' *'))]
    rules = [*tools, *unknown, *(f'{tool}({spec})' for tool in ('Bash', 'PowerShell', 'Read', 'mcp__a__b', 'Agent') for spec in specs),
             'Read()x', 'Read(', 'Read)', 'Read(x', '(x)', ' Read', 'Read ', '\u3000Read', 'Read\n', 'Bash(x)\n', '1Read', '-Read', '_Read', 'Read (x)', 'Read((x))', MARK, f'Read({MARK})', f'Bash({MARK} *)']
    add('parse', 'parse_rule', *({'rule': points(rule)} for rule in rules))
    add('known', 'known_tool', *({'tool': points(tool)} for tool in [*tools, *unknown]))
    fields = [f'{tool}({name}{suffix})' for tool, names in sorted(hc.FILE_INPUT_FIELDS.items()) for name in names for suffix in (':x', ' : x', 'x:y', '')]
    direct = [*(tool + suffix for tool in sorted(hc.DIRECT_FILE_TOOLS) for suffix in ('', '(*)', '()', '(x)', '( x)', '(x )', '(a b)', '(a\tb)', '(a\x7fb)', '(a\x01b)', '(a\u00a0b)', '(a)b', '(a)b)', '(a(b)', '(a:b)', '(:x)', '(', ')', 'x')),
              *fields, 'Bash', 'Agent(x', ' Read(x)', '\n Read', 'Read(x) ', '\u3000Edit', '1Read', '', ' ', f'Read({MARK}', f'Edit(file_path:{MARK})']
    add('direct', 'validate_direct_allow_rules', *({'rules': value([rule]), 'kind': points('cli')} for rule in direct),
        *({'rules': value(['Read']), 'kind': points(kind)} for kind in (*sorted(hc.ALLOW_SOURCE_KINDS), 'component', MARK, '', 'User', 'cli ')),
        *({'rules': value(item), 'kind': points('user')} for item in (None, True, 1, 'Read', {}, {'a': 'b'}, [], [None], ['Bash', 1], [['Read']], ['Bash', 'Read(x)'], ['Bash', 'Read'])))
    # 種類は、ただ 1 つの呼び出し元(direct_allow_policy)が先に確かめる 4 つだけを渡す。
    add('permission', 'permission_allow', *({'settings': value(item), 'kind': points(kind)} for kind in ('user', 'cache', 'managed', 'managed-drop-in') for item in (
        None, [], 'x', {}, {'permissions': None}, {'permissions': []}, {'permissions': {}}, {'permissions': {'allow': None}}, {'permissions': {'allow': []}}, {'permissions': {'allow': ['Bash']}}, {'permissions': {'allow': ['Read']}},
        {'permissions': {'allow': [1]}}, {'permissions': {'deny': ['Read']}}, {MARK: 1})))
    ok, no = {'permissions': {'allow': ['Bash(x)', 'Read(é\ud800)']}}, {}
    settings = [{}, {'permission_sources': None}, {'permission_sources': []}, {'permission_sources': {}}, *({'permission_sources': rows} for rows in (
        [None], [{}], [source_row(settings=no)], [source_row(settings=ok)], [{**source_row(settings=ok), 'x': 1}], [{k: v for k, v in source_row().items() if k != 'kind'}], [{**{k: v for k, v in source_row().items() if k != 'kind'}, 'x': 1}],
        [source_row(kind=None)], [source_row(kind='plugin')], [source_row(kind=['user'])], [source_row(present=1, settings=no)], [source_row(present=None)], [source_row(source=None)], [source_row(source='A' * 64)], [source_row(source='0' * 63)],
        [source_row(source='0' * 64 + '\n')], [source_row(settings=no), source_row('cache', settings=no)], [source_row(present=False)], [source_row(present=False, settings=no)], [source_row(settings=None)],
        [source_row('managed', settings=no)], [source_row(settings=no), source_row(source=HASHES[1], settings=no)], [source_row(settings={'permissions': 1})], [source_row(settings={'permissions': {'allow': ['Read']}})],
        [source_row('managed-drop-in', HASHES[1], settings=ok), source_row('managed', HASHES[3], settings=ok), source_row('managed', HASHES[2], False), source_row('cache', HASHES[0] [:-1] + '1', settings=ok), source_row(settings=ok)],
        [source_row(kind=MARK)], [source_row(settings={'permissions': {'allow': [f'Read({MARK}']}})]))]
    add('policy', 'direct_allow_policy', *({'settings': value(item), 'allowed_tools': []} for item in settings),
        *({'settings': value({'permission_sources': [source_row(settings=ok)]}), 'allowed_tools': list(map(points, tools))} for tools in (
            ['Bash(a b), Read(x)'], ['Bash', 'Grep(y)'], ['Read'], ['Grep((x) y)'], [''], ['a\u3000b'], ['\ud800', '\ud83d\ude00', '\U0001f600'], ['"\\\n\x01\x7f\x80'], [f'Read {MARK}'])),
        {'settings': value({}), 'allowed_tools': [points('Read')]}, {'settings': value({}), 'allowed_tools': [points('((a) b')]})
    pairs = [('git', 'git'), ('git add', 'git'), ('gitk', 'git'), ('git', 'git add'), ('', ''), ('a', ''), (' a', ''), ('git\u3000x', 'git')]
    add('prefix', 'word_prefix', *({'text': points(a), 'prefix': points(b)} for a, b in pairs))
    allow = ['Bash(git *)', 'Bash(git status)', 'Read', 'Edit(src/**)', 'Monitor', 'Bash(', 'PowerShell(x', 'Bashful', 'Read(a', 'Skill', 'mcp__a__b', 'Read(/x)', ' Bash', 'Agent']
    asked = ['Bash(git add *)', 'Bash(git status)', 'Bash(git *)', 'Bash(gitk *)', 'Bash', 'Read', 'Read(x)', 'Edit', 'Edit(src/**)', 'Edit(src/*)', 'Monitor', 'PowerShell(git *)', 'mcp__a__b', 'mcp__a__b(x)', 'Agent', 'Read(/x)']
    for flag in (False, True):
        add(f'effective-{flag}', 'effective_allow', *({'allow': list(map(points, rows)), 'classifier': flag} for rows in ([], allow, ['Bash'], ['PowerShell', 'Bash(*)'])))
        for name, rows in (('some', allow), ('all', ['Bash', 'Skill']), ('none', [])):
            add(f'covered-{name}-{flag}', 'covered', *({'rule': points(rule), 'allow': list(map(points, rows)), 'classifier': flag} for rule in asked))
        add(f'judge-{flag}', 'judge_rules', *({'rules': list(map(points, rows)), 'allow': list(map(points, allow)), 'classifier': flag} for rows in (
            asked, [], ['Read', 'Read'], ['x', 'x'], ['Bash', 'Bash(*)'], ['Bash(a:*)', 'Bash(a *)'], ['Bash(a)', 'Bash(a *)'], ['Read', ' Read'], [MARK, MARK])))
    texts = ['', 'a', 'a b', 'a,b', 'a\tb', 'a\u3000b', '(a b)', '(a (b) c)', '(a (b c) d) e', 'a)b c', ' a ', '\u3000a b', 'a\x1fb', ')(a b', '(,)', ',,', 'a\x0b,b', '\ud800 \udc00']
    for op in ('split_rules', 'host_split', 'split_both'):
        add(op, op, *({'value': points(text)} for text in texts))
    scalars = ['', 'a', '"a"', "'a'", '"', '"a', '"a"b"', '"a\\"', "'a''b'", "'", 'a: b', 'a #b', 'a:', 'a\tb', 'a\x7f', 'a\u00a0b', 'a:b', 'a#b', *(char + 'x' for char in sorted(hc.INDICATORS)), f'{MARK}: x']
    add('scalar', 'scalar', *({'text': points(text)} for text in scalars))
    flows = ['[]', '[', '[a]', '[a', '[a,b]', '[a,]', '[,]', '["a,b"]', '["a]', "['a', \"b\"]", '[a "b,c"]', '[{]', '[}]', '[[]', '[]]', '[ \u3000 ]', '[ "a" x]', f'[{MARK}, ]', '[a: b]']
    add('flow', 'flow_items', *({'text': points(text)} for text in flows))
    regions = ['', '\n', 'a', '\n\na\r\r\n\nb\r\n', '\r\n', 'a\rb', '---', '---\na\n---', '---\r\na\r\n---\r\nb', '--- \t\r\na\n--- \n', '---\n---', '\n---\na\n---', '---\r \na\n---', '\ta: b: c', '\t\tx', 'a: b', 'a: ', 'a:b', "a: it's", 'a:  \t b ',
               *(f'a: {char}' for char in '\'"[{|>&*!-?#%@`'), 'é: b', ': b', 'a_-1: b\n\tc: d', 'a: b\x0bc', 'a: b\u2028c']
    for op, name in (('normalize_region', 'region'), ('repair_like_host', 'region'), ('frontmatter_region', 'text')):
        add(op, op, *({name: points(text)} for text in regions))
    guards = ['allowed-tools', 'xallowed-tools', 'allowed-toolsallowed-tools', 'allowed-tools allowed-tools', 'ALLOWED__--TOOLS', 'aallowed-tools', 'allowed -tools', 'allowed-tool\u017f', '\u0130allowedtools', '\u212aallowedtools', 'allowedtools-allowedtools', '-_allowedtools', 'a-l-l-o-w-e-d-t-o-o-l-s', '']
    for op in ('key_guard_count', 'has_key_text'):
        add(op, op, *({'text': points(text)} for text in guards))
    return out


def legacy_module():
    """旧版の定数を読むための読み込み(場面を作るときだけ使う)。"""
    return sys.modules.get('r4h2_legacy_constants') or load_module(LEGACY, 'r4h2_legacy_constants')


def group_b_static():
    rows = []
    for name, text in frontmatter_texts():
        raw = text if isinstance(text, bytes) else text.encode()
        rows.append({'id': f'B-fm-{name}', 'op': 'frontmatter_grants', 'args': {'raw': raw.hex(), 'depth': DEPTHS[len(rows) % 3]}})
    rows += [{'id': f'B-{name}', 'op': op, 'args': args} for name, op, args in rule_rows()]
    return rows


def depth_rows():
    """深さを実測してから、深さと入れ子の形の組ごとに、旧版が最後に通す段と次の段を測る。"""
    probes = [{'id': f'probe-{depth}', 'op': 'depth_probe', 'args': {'depth': depth, 'raw': driver.nested('flow_list', 1).hex()}} for depth in DEPTHS]
    limits = [{'id': f'{depth}-{shape}', 'op': 'nesting_limit', 'args': {'depth': depth, 'shape': shape}} for depth in DEPTHS for shape in driver.SHAPES]
    replies = legacy(probes + limits, 'on')
    for row, reply in zip(probes, replies):
        if reply.get('ok') != [row['args']['depth']]:
            raise RuntimeError(f'旧版の照らし合わせのフレームの深さが違う: {reply}')
    rows = []
    for row, reply in zip(limits, replies[len(probes):]):
        if type(reply.get('ok')) is not int:
            raise RuntimeError(f'段の境目を測れない: {reply}')
        for side, n in (('last', reply['ok']), ('next', reply['ok'] + 1)):
            rows.append({'id': f'B-depth-{row["id"]}-{side}', 'op': 'frontmatter_grants',
                         'args': {'raw': driver.nested(row['args']['shape'], n).hex(), 'depth': row['args']['depth']}})
    return rows


def check_depth_sides(rows, replies):
    """深さの境目は、通る側と止まる側の両方が要る。"""
    sides = {reply['id']: outcome(reply)[0] for row, reply in zip(rows, replies) if row['id'].startswith('B-depth-')}
    wanted = {f'B-depth-{depth}-{shape}-{side}': kind for depth in DEPTHS for shape in driver.SHAPES for side, kind in (('last', 'ok'), ('next', 'error'))}
    if sides != wanted:
        raise Mismatch(f'深さの境目の両側がそろわない: {sorted(set(sides.items()) ^ set(wanted.items()))[:6]}')
    return len(wanted)


# ---------------------------------------------------------------- 組 C: 決まった種から作る frontmatter

ATOMS = ('|', '>', '|-', '>+', '|2', '>1-', '-', '?', ':', '!!str', '!!str x', '!x y', '!!int 3', '!!omap [a: b]', '!!pairs []', '!!set {a}', '!!binary aGk=', '!!seq {a}', '!!map [a]', '&a x', '*a', '<<: {a: b}', '<<: [{a: b}]', '<<: x',
         '- a', '- a: b', '- - a', '- |', '- ? a', 'a: b', 'a:', 'a: |', 'a: >-', '? a', ': b', '"x\\ny"', '"x', "'x'", "'it''s'", "'x", '"a": b', "'a': b", '[a, b]', '[a, [b, c]]', '[a: b, c]', '[a', 'a]', '{a: b}', '{a, b: c}', '{a', '{? a : b}', '[? a]', '{"a":b}',
         'foo', 'foo bar', 'foo: bar: baz', 'foo #c', 'foo#c', '# c', '...', '--- x', '%YAML 1.1', '%TAG ! x', '2026-01-02', '2026-02-30', '2026-01-02 03:04:05 +9', '1', '0x1F', '0o7', '08', '1_000', '1:30', '1:99', '1.5', '.inf', '1e3', '1.0e+3', '=', '=: x', '<<', '~', 'null', 'yes',
         'x\\y', '\\', '"\\u0041"', '"\\ud800"', '"\\x4"', '"\\', 'é', '日本', '\U0001f600', '\u00a0', '\ufeff', '@x', '`x', '%x', ',', ', a', '&', '*', '!', '!<x> y', '!<tag:yaml.org,2002:str> y', "''", '""', MARK, 'a:b', 'a :b', 'a : b', '-a', '?a', ':a', '- ', 'k' * 1030 + ': v')
VALUES = ('Read', 'Read, Grep', 'Read Grep', 'Bash(git add *)', 'Bash(a, b)', '"Read"', "'Read'", '"Read, Grep"', '[Read]', '[Read, Grep]', '["Read", \'Grep\']', '[]', '~', 'null', '1', 'yes', '1.5', '2026-01-02', '2026-02-30', '0x1f', '', '|', '# c', 'Read # c', 'Read: x',
          'Grep((x) y)', '[1, Read]', '[yes]', '[~]', 'Read\u3000Grep', '=', '<<', '!!str Read', '&a Read', f'{MARK}', f'Bash({MARK} *)', 'a;b', '"a\u00a0b"', '08', '1:30', '[a:b]', '[a: b]', 'a, "b"', "it's")
KEYS = ('allowed-tools', 'allowed-tools', 'allowed-tools', 'allowed-tools', 'allowed-tools ', 'allowed_tools', 'Allowed-Tools', '"allowed-tools"', 'disallowed-tools', 'allowed-tool\u017f', 'x allowed-tools')
NAMES = ('name', 'description', 'meta', 'a', 'b', '1', '~', 'yes', '=', '<<', 'x y', 'x\\y', '2026-01-02', '日本', 'a.b', MARK)
ALPHABET = ' \t\n\r:-#|>?&*!%@`"\'\\[]{},~=<.0a_/\x00\x07\x0b\x0c\x1c\x7f\x85\xa0\u2028\u2029\u3000\ufeff\ufffd\ufffe\U0001f600'


PLAIN_LINES = ('name: x', 'description: a b', 'meta:\n  a: b', 'meta:\n  a: |\n    x\n    y', 'meta:\n  a:\n  |\n    x', 'meta:\n  a:\n  >-\n    x', 'meta:\n  - a: b\n    c: d', 'list:\n- a\n- b', 'list:\n  - a\n  -\n    b',
               'text: >\n  a\n\n  b', "quote: 'a: b'", 'flow: {a: [b, c]}', 'date: 2026-01-02', 'n: 1', 'e:', 'meta:\n  <<: {a: b}', 'meta:\n  ? a\n  : b', 'meta:\n  !!str a: b', '1: x', '~: x', 'text: a\n  b')
SAFE_VALUES = ('Read', 'Read, Grep', 'Read Grep', 'Bash(git add *)', 'Bash(a, b) Read', '"Read"', "'Read'", '"Read, Grep"', '[Read]', '[Read, Grep]', '["Read", \'Grep\']', '["Bash(a b)"]', '[]', 'a;b', 'a, "b"', "it's", '~', 'null', '1', 'yes', '1.5', '2026-01-02',
               '0x1f', '=', '[1, Read]', '[yes]', '[a:b]', f'{MARK}', 'Read\x1fGrep', '08', '日本')


def plain_frontmatter(rng):
    """素直な形。鍵の値と、読める YAML の行を並べる(照らし合わせが通る場面と、値の食い違いを増やす)。"""
    if rng.random() < 0.08:
        lines = [rng.choice(('x\\y', 'foo \\ bar', '\\', 'x\\', 'foo\\\nbar', 'x\n  \\y'))]
    else:
        lines = [rng.choice(PLAIN_LINES) for _ in range(rng.randrange(4))]
        if rng.random() < 0.35:
            rules = [rng.choice(('Read', 'Bash(a b)', '"Read"', "'Grep'", '1', 'yes', '~', 'a;b', 'a:b', '日本')) for _ in range(rng.randrange(4))]
            pad = ' ' * rng.choice((0, 1, 2, 4))
            grant = '\n'.join(['allowed-tools:', *(f'{pad}- {rule}' for rule in rules)])
        else:
            grant = f'allowed-tools: {rng.choice(SAFE_VALUES)}'
        lines.insert(rng.randrange(len(lines) + 1), grant)
        if rng.random() < 0.3:
            lines.append(rng.choice(('q: a\\b', "q: '\\'", 'q:\n  "\\x41"')))
    newline = '\r\n' if rng.random() < 0.1 else '\n'
    return newline.join(['---', *'\n'.join(lines).split('\n'), '---', ''])


FLOW_SCALARS = ('a', 'b', 'c d', '"e"', "'f'", '1', 'x', 'é', 'g')
FLOW_GAPS = ('', '', '', '', ' ', '\n  ', ' # c\n  ')


def random_flow(rng, depth):
    """`[]` と `{}` を再帰で入れ子にする。要素は値・`鍵: 値`・`? 鍵 : 値`・値の無い鍵・鍵の無い値で、タグ・アンカー・改行・注釈・末尾の `,` を混ぜる。"""
    def node(level):
        mark = rng.choice(('&n ', '!!str ', '!x ')) if rng.random() < 0.03 else ''
        if level > 0 and rng.random() < 0.55:
            return ('&m ' if rng.random() < 0.05 else '') + random_flow(rng, level - 1)
        return mark + rng.choice(FLOW_SCALARS)
    square = rng.random() < 0.55
    items = []
    for _ in range(rng.choice((0, 1, 1, 2, 2, 3))):
        shape = rng.random()
        name = node(depth - 1) if rng.random() < 0.05 else rng.choice(FLOW_SCALARS)
        if shape < 0.5:
            item = f'{name}:{rng.choice((" ", " ", " ", chr(10) + "  "))}{node(depth)}'
        elif shape < 0.65:
            item = f'? {name} : {node(depth)}'
        elif shape < 0.7:
            item = rng.choice((f'? {name}', f'{name}:', f': {name}', '?', ':'))
        else:
            item = node(depth) if square else name
        items.append(rng.choice(FLOW_GAPS) + item + rng.choice(FLOW_GAPS))
    body = ','.join(items) + (',' if items and rng.random() < 0.1 else '')
    return ('[' if square else '{') + body + (']' if square else '}')


def flow_frontmatter(rng):
    flow = random_flow(rng, rng.choice((1, 2, 2, 3)))
    if rng.random() < 0.2:
        # 閉じ忘れ・括弧の取り違え・余分な記号。
        at = rng.randrange(len(flow))
        flow = flow[:at] + rng.choice(('', '', '[', ']', '{', '}', ',', ': ', '? ')) + flow[at + rng.randrange(2):]
    lines = [f'x: {flow}', rng.choice(('allowed-tools: Read', 'allowed-tools: [Read, Grep]', 'q: a\\b'))]
    if rng.random() < 0.5:
        lines.reverse()
    return '\n'.join(['---', *lines, '---', ''])


def random_frontmatter(rng):
    if rng.random() < 0.25:
        return flow_frontmatter(rng)
    if rng.random() < 0.3:
        return plain_frontmatter(rng)
    lines = []
    style = rng.random()
    key_line = rng.randrange(4) if style < 0.5 else -1
    escaped = style >= 0.4
    for index in range(rng.randrange(1, 5)):
        if index == key_line or (key_line >= 0 and index == 0 and rng.random() < 0.3):
            word = rng.choice(KEYS)
            if rng.random() < 0.3:
                lines.append(word + ':')
                pad = ' ' * rng.choice((0, 1, 2, 2, 4))
                lines += [pad + '- ' + rng.choice(VALUES) for _ in range(rng.randrange(1, 4))]
            else:
                lines.append(f'{word}: {rng.choice(VALUES)}')
        shape = rng.random()
        name = rng.choice(NAMES[:5]) if rng.random() < 0.8 else rng.choice(NAMES)
        if shape < 0.3:
            lines.append(f'{name}: {rng.choice(ATOMS)}')
        elif shape < 0.9:
            # 鍵の下に、任意の字下げの部品を並べる(改行と字下げの直後の記号を含む)。
            lines.append(f'{name}:' if rng.random() < 0.7 else f'{name}: {rng.choice(ATOMS)}')
            base = rng.choice((0, 1, 2, 2))
            for _ in range(rng.randrange(1, 6)):
                lines.append(' ' * max(0, base + rng.choice((0, 0, 0, 1, 2, 2, -1))) + rng.choice(ATOMS))
        else:
            lines.append(rng.choice(ATOMS))
    if escaped:
        # 1 回目が読めず、読み直しで変わる形を混ぜる。
        lines.insert(rng.randrange(len(lines) + 1), rng.choice(('q: a\\b', 'q: a\\b', 'q: a\\n b: c', "q: it's \\ a: b", 'q: "\\x41"', "q: '\\'", 'q:\n  a\\b', 'q: |\n  \\', 'q: a\\b: c: d')))
    opening = '---' if rng.random() < 0.93 else rng.choice(('---\r\r', '--- ', '---\ufeff', '--- x', '----', '\ufeff---', '\u3000---', '\n---', '---\r', '---\t'))
    closing = '---' if rng.random() < 0.95 else rng.choice(('', '--- ', '---x', '---\r', '...', ' ---'))
    newline = '\r\n' if rng.random() < 0.08 else '\n'
    body = '' if rng.random() < 0.9 else rng.choice(('body', 'allowed-tools: x\n---', '--- x', '\\'))
    text = newline.join([opening, *'\n'.join(lines).split('\n'), closing, body])
    for _ in range(rng.choice((0, 0, 0, 1, 1, 2))):
        at = rng.randrange(len(text) + 1)
        kind = rng.randrange(3)
        text = text[:at] + ('' if kind == 0 else rng.choice(ALPHABET)) + text[at + (kind != 1):]
    return text


def group_c(seed, count, start=0):
    rng = random.Random(f'{seed}-C-{start}')
    return [{'id': f'C-{start + index}', 'op': 'frontmatter_grants', 'args': {'raw': random_frontmatter(rng).encode('utf-8').hex(), 'depth': rng.choice(DEPTHS)}} for index in range(count)]


KIND_OF_REASON = {CROSS_REASONS[1]: '読めない(鍵の字面)', CROSS_REASONS[2]: '読めない(読み直しも)', CROSS_REASONS[3]: '鍵の形が違う', CROSS_REASONS[4]: 'その他の値', CROSS_REASONS[5]: '対応表でない', CROSS_REASONS[6]: '食い違う'}
# 組 C の結果の種類ごとの件数の下限。
MINIMUM_KINDS = {'読めない(鍵の字面)': 100, '読めない(読み直しも)': 500, '鍵の形が違う': 50, 'その他の値': 20, '対応表でない': 20, '食い違う': 20, 'なし': 500, '文字列': 200, '列': 100}


def result_kind(raw, reply):
    """照らし合わせを通った結果の種類。照らし合わせの前に止まった物と、鍵もエスケープも無い物は `None`。"""
    kind, result = outcome(reply)
    if kind == 'error':
        return KIND_OF_REASON.get(result[1])
    if result is None:
        return 'なし' if b'\\' in raw else None
    line = next(line for line in raw.decode('utf-8', 'replace').split('\n') if line.startswith('allowed-tools'))
    rest = line.partition(':')[2].strip()
    return '列' if not rest or rest.startswith('[') else '文字列'


def check_kinds(kinds):
    short = {name: (kinds[name], least) for name, least in MINIMUM_KINDS.items() if kinds[name] < least}
    if short:
        raise Mismatch(f'組 C の結果の種類の件数が下限に届かない: {short}')


# ---------------------------------------------------------------- 組 D: 決まった種から作る規則・許可リスト・設定

SPECS = ('git', 'git add', 'git add *', 'git:*', 'git *', 'git status', 'npm run x:*', 'a=b *', 'x a=b', 'find . *', 'sudo x', 'timeout:5', 'description:x', 'command : x', 'a(b', 'a)b', '*', '', ' ', '/x', '//x', '~/x', 'src/**', '$HOME', 'file_path:x', 'pattern : x', 'path', '-A:1',
         'x:y', 'a  b', 'a\tb', 'a\u3000b', 'a\x7f', '\ud800', '\udc00', '\ud83d\ude00', '\U0001f600', 'é', MARK, MARK + ' *')
SURROGATES = ('\ud800', '\udfff', '\ud83d\ude00')


def random_rule(rng):
    tools = random_rule.tools
    tool = rng.choice(tools) if rng.random() < 0.5 else rng.choice(('Bash', 'Bash', 'PowerShell', 'Read', 'Edit', 'Grep', 'Agent', 'mcp__a__b', 'mcp__a', 'Monitor', 'read'))
    shape = rng.random()
    rule = tool if shape < 0.25 else f'{tool}({rng.choice(SPECS)})'
    if shape > 0.9:
        at = rng.randrange(len(rule) + 1)
        rule = rule[:at] + rng.choice(('', ' ', '(', ')', ',', '\u3000', '\n', '$', '*', ':', *SURROGATES)) + rule[at + rng.randrange(2):]
    return rule


def random_policy(rng):
    sources = []
    for index in range(rng.choice((0, 1, 1, 2, 2, 3, 4))):
        allow = [random_rule(rng) if rng.random() < 0.3 else rng.choice(('Bash(git *)', 'Read(docs/**)', 'Edit(\ud800)', 'x', 'WebFetch')) for _ in range(rng.randrange(3))]
        settings = rng.choice(({'permissions': {'allow': allow}},) * 6 + ({}, {'permissions': {}}, {'permissions': None}, {'permissions': {'allow': None}}, None))
        present = rng.random() < 0.85
        row = source_row('user' if index == 0 else rng.choice(('cache', 'managed', 'managed-drop-in', 'managed', 'user')), ''.join(rng.choice('0123456789abcdef') for _ in range(64)), present, settings if present else None)
        if rng.random() < 0.05:
            row[rng.choice(tuple(row))] = rng.choice((None, True, 1, 'x', [], {}, MARK, 'plugin'))
        if rng.random() < 0.02:
            row.pop(rng.choice(tuple(row)))
        sources.append(row)
    rng.shuffle(sources)
    settings = {'permission_sources': sources} if rng.random() < 0.98 else {}
    return {'settings': value(settings), 'allowed_tools': [points(rng.choice((', ', ' ', ',')).join(random_rule(rng) for _ in range(rng.randrange(3)))) for _ in range(rng.randrange(3))]}


def group_d(seed, count, start=0):
    random_rule.tools = sorted(legacy_module().KNOWN_TOOLS)
    rng = random.Random(f'{seed}-D-{start}')
    rows = []
    for index in range(count):
        op = ('judge_rules', 'direct_allow_policy', 'validate_direct_allow_rules', 'parse_rule', 'effective_allow', 'split_both', 'host_split', 'split_rules')[index % 8]
        some = lambda most: [points(random_rule(rng)) for _ in range(rng.randrange(most))]
        if op == 'judge_rules':
            args = {'rules': some(4), 'allow': some(8), 'classifier': rng.random() < 0.3}
        elif op == 'direct_allow_policy':
            args = random_policy(rng)
        elif op == 'validate_direct_allow_rules':
            args = {'rules': value([random_rule(rng) for _ in range(rng.randrange(1, 3))]), 'kind': points(rng.choice(('cli', 'user', 'plugin', 'component', MARK)))}
        elif op == 'parse_rule':
            args = {'rule': points(random_rule(rng))}
        elif op == 'effective_allow':
            args = {'allow': some(8), 'classifier': rng.random() < 0.5}
        else:
            text = rng.choice((' ', ',', ', ', '\u3000', ')', '(')).join(random_rule(rng) for _ in range(rng.randrange(1, 4)))
            args = {'value': points(text)}
        rows.append({'id': f'D-{start + index}', 'op': op, 'args': args})
    return rows


def check_surrogates(rows):
    """単独の上位と下位・並んだ 2 つのサロゲートが、引数と規則のどちらにも入っている。"""
    for op in ('direct_allow_policy', 'judge_rules'):
        text = json.dumps([row['args'] for row in rows if row['op'] == op], separators=(',', ':'))
        missing = [name for name in SURROGATES if ','.join(map(str, points(name))) not in text]
        if missing:
            raise Mismatch(f'{op} の場面にサロゲートが無い: {missing!r}')


# ---------------------------------------------------------------- 組 E: 全部の文字番号

def group_e():
    names = ['space', 'leading_blank', 'name_start', 'name_part', 'bash_word', 'key_guard', *(f'key_letter_{index}' for index in range(12))]
    return [{'id': f'E-{name}', 'op': 'scan', 'args': {'name': name}} for name in names]


def check_lower():
    """鍵の比べ方(`-` と `_` を除いて `lower()`)で、ASCII の外の文字が鍵の 12 文字にならない(core の `names_grant_key` の前提)。"""
    letters = set('allowedtools')
    odd = [c for c in range(0x80, 0x110000) if letters & set(chr(c).lower()) and set(chr(c).lower()) <= letters]
    if odd:
        raise Mismatch(f'小文字にすると鍵の文字になる ASCII の外の文字がある: {odd}')


# ---------------------------------------------------------------- 流す

EXPECTED_COUNTS = {'A': 437, 'B': 2897, 'C': COUNT_C, 'D': COUNT_D, 'E': 18}


def check_counts(counts):
    if counts != EXPECTED_COUNTS:
        raise Mismatch(f'組ごとの件数が固定した値と違う: {counts}(固定 {EXPECTED_COUNTS})')


def compare(rows, source=None, native=None):
    """1 組を流して照らす。`source` は旧版の写し(比較器自身の検査だけが使う)。"""
    frontmatter = [row for row in rows if row['op'] == 'frontmatter_grants']
    on = legacy(rows, 'on', source)
    off = legacy(frontmatter, 'off', source)
    d5, lines = verify(rows, on, off, rust(rows) if native is None else native)
    return on, d5, lines


def run_self_checks():
    module = load_module(HERE / 'test_r4h2.py', 'r4h2_comparator_tests')
    module.subject = sys.modules[__name__]
    result = unittest.TextTestRunner(stream=sys.stderr, verbosity=1).run(unittest.defaultTestLoader.loadTestsFromModule(module))
    if not result.wasSuccessful() or result.testsRun == 0:
        raise AssertionError(f'比較器自身の検査が通らない(失敗 {len(result.failures)}・エラー {len(result.errors)}・件数 {result.testsRun})')
    if result.skipped:
        raise AssertionError('比較器自身の検査に skip がある')
    return result.testsRun, module.MUTANTS_RUN


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=True, separators=(',', ':')).replace('},{"id"', '},\n{"id"') + '\n', encoding='utf-8')


def main(argv=None):
    global FIXTURE, DEADLINE
    parser = argparse.ArgumentParser(description='R4H-2 の比較器')
    parser.add_argument('--fixture', required=True)
    parser.add_argument('--seed', type=int)
    parser.add_argument('--scale', type=int, default=1, help='組 C・D の件数の倍(--seed のときだけ)')
    parser.add_argument('--record', action='store_true')
    parser.add_argument('--write-d5', action='store_true')
    args = parser.parse_args(argv)
    if args.scale < 1 or (args.scale != 1 and args.seed is None) or (args.seed is not None and (args.record or args.write_d5)):
        parser.error('--scale は 1 以上で --seed と一緒に使う。--seed は --record・--write-d5 と一緒に使わない')
    python_requirements()
    legacy_requirements()
    FIXTURE = fixture_path(args.fixture)
    started = time.monotonic()
    if args.record:
        cases = record_cases()
        write_json(CASES_JSON, {'source': 'scripts/test_host_check.py', 'cases': cases})
        print(f'作成: 旧テストの入力 {len(cases)} 件')
        return 0
    DEADLINE = started + INNER_TIMEOUT if args.seed is None else None
    fixed = args.seed is None
    seed = SEED if fixed else args.seed
    steps = stages.Stages('R4H-2')
    self_checks, mutants = (0, 0) if args.write_d5 else steps.run('自己検査', run_self_checks, (0, 0))
    self_elapsed = time.monotonic() - started
    counts, d5_all, lines, kinds = collections.Counter(), {}, set(), collections.Counter()
    refused_marks = depth_sides = 0

    def batches():
        yield 'A', group_a()
        yield 'B', group_b_static() + depth_rows()
        for name, make, count in (('C', group_c, COUNT_C), ('D', group_d, COUNT_D)):
            for start in range(0, count * args.scale, min(count, BATCH)):
                yield name, make(seed, min(count, BATCH), start)
        yield 'E', group_e()
    check_lower()
    for name, rows in batches():
        on, d5, passed = compare(rows)
        counts[name] += len(rows)
        d5_all.setdefault(name, []).extend(d5)
        if name in 'AB':
            lines |= passed
        if name == 'B':
            depth_sides = check_depth_sides(rows, on)
        if name == 'C':
            kinds.update(kind for row, reply in zip(rows, on) for kind in [result_kind(bytes.fromhex(row['args']['raw']), reply)] if kind)
        if name == 'D':
            check_surrogates(rows)
        mark_hex, mark_points = MARK.encode().hex(), ','.join(map(str, points(MARK)))
        for row, reply in zip(rows, on):
            if 'error' in reply:
                text = row['args'].get('raw') or json.dumps(row['args'], separators=(',', ':'))
                refused_marks += mark_hex in text or mark_points in text
        if not fixed:
            print(f'R4H-2: 種 {seed}: {name} {counts[name]} 件まで不一致 0({time.monotonic() - started:.1f} 秒)', flush=True)
    steps.finish()
    check_kinds(kinds)
    reached = check_raises(lines, raise_sites(LEGACY.read_text(encoding='utf-8')))
    if refused_marks == 0:
        raise Mismatch('印を入れて拒否させた場面が無い')
    current = {'fixed': d5_all['A'] + d5_all['B'], 'C': digest(d5_all['C'])}
    if args.write_d5:
        write_json(D5_JSON, current)
        print(f"作成: D5の差 A・B {len(current['fixed'])} 件・C {current['C']['count']} 件。件数 {dict(counts)}")
        return 0
    if fixed:
        check_counts(dict(counts))
        expected = json.loads(D5_JSON.read_text(encoding='utf-8'))
        verify_d5(current['fixed'], expected['fixed'], 'A・B')
        if current['C'] != expected['C']:
            raise Mismatch(f"組 C の D5の差が固定した値と違う: {current['C']}(固定 {expected['C']})")
    elsewhere = len(d5_all.get('D', [])) + len(d5_all.get('E', []))
    d5_count = len(current['fixed']) + current['C']['count']
    if elsewhere or d5_count == 0:
        raise Mismatch(f'D5の差の件数が違う(A〜C {d5_count}・D と E {elsewhere})')
    frontmatter = counts['A'] and sum(counts.values())
    print(f'R4H-2: 比較器自身の検査 {self_checks} 件(旧版の写しの 1 か所を変えた物 {mutants} 個)・{self_elapsed:.1f} 秒')
    print('R4H-2: 組ごとの件数 ' + '・'.join(f'{name} {counts[name]}' for name in 'ABCDE') + f'(計 {frontmatter})')
    print('R4H-2: 組 C の結果の種類 ' + '・'.join(f'{name} {kinds[name]}' for name in MINIMUM_KINDS))
    print(f'R4H-2: 旧版 on との不一致 0 件・旧版 off との不一致 0 件・逆向きの差 0 件')
    print(f"R4H-2: D5の差 {d5_count} 件(A・B {len(current['fixed'])}・C {current['C']['count']}。" + ('印と同じ)' if fixed else '固定の種でないので印とは比べない)'))
    print(f'R4H-2: 旧版の raise {reached} か所を通した(到達できない {len(UNREACHABLE)} か所は理由つき)・深さの境目 {depth_sides} 件・印を入れた拒否 {refused_marks} 件')
    print(f'R4H-2: 時間 {time.monotonic() - started:.1f} 秒')
    print('R4H-2: 合格' if fixed else 'R4H-2(別の種): 不一致 0')
    return 0


if __name__ == '__main__':
    sys.exit(main())
