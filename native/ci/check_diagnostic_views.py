#!/usr/bin/env python3
"""R4D-5(#487): 除外の判定・7 つの操作の観測・診断の入口の、旧版と Rust の比較器。

製品の入口ではない。Rust の検査 native/crates/cli/tests/diagnostic_views.rs が `--r4d5-compare` で起動する。

使い方:
  --native <Rust の駆動役のパス> [--only <組か条件の名前の始まり>]
      自己検査(test_diagnostic_views.py)を流した後、1 つの条件ごとに、旧版と Rust を同じ場所の同じ物に順に当てて
      結果を比べる。最後に `R4D-5 の比較: 入力 <件数> 件・不一致 0 件・<秒> 秒` を出して終了値 0。
      --only は手元で一部だけを流すとき用で、要約の行を出さない(合格とは数えない)。
  --legacy-driver <条件の JSON> <結果の JSON>
      この比較器が `python3 -I -B` で起動する。旧版の部品で 1 つの条件を実行し、結果を書く。
  --legacy-tests <both か old> <Rust の駆動役のパス> <結果の JSON> <テストのファイルの名前> [<テストの名前> ...]
      この比較器が起動する。旧版のテストを 1 本流す。both では、診断の起動を両方の版で行って比べる。

材料・本物の take・前後の検査は R4D-3b と R4D-4 の比較器の物を使う。前提もその 2 つと同じで、Linux では strace が
加わる。欠ければ失敗にする(飛ばさない)。
作る物は、実 HOME の下の新しい 0700 のフォルダ 1 つの中だけに置く。消すのも、そのフォルダだけである。
"""
import sys

import json
import os
from pathlib import Path

# 旧版の駆動役は `-I` で動くので、このフォルダを探す場所の末尾に足す。
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.append(str(Path(__file__).resolve().parent))
import check_diagnostic_plan as plans  # noqa: E402
from loop_startup_trace import join_unfinished  # noqa: E402

base = plans.base
LEGACY, EXPIRED = base.LEGACY, base.EXPIRED


# ================================================================ 旧版の駆動役

def legacy_driver(case_path, report_path):
    import hashlib
    import types
    case = json.loads(Path(case_path).read_text())
    # 部品のつなぎ方は、本物の入口 diagnostic-git.py:24-36 をそのまま使う。
    G = base.load_legacy('diagnostic-git')
    if G.BOOTSTRAP_FAILED: raise AssertionError('旧版の部品を読めない')
    R, S, P, X, D, V = G.R, G.S, G.P, G.X, G.D, G.V
    S.set = base.OrderedSet
    clock = types.SimpleNamespace(calls=0, expire=0)

    def now():
        clock.calls += 1
        return EXPIRED if clock.calls > clock.expire else 0.0

    def encoded(value): return R.encoded(value).decode('ascii')

    def text(value): return os.fsdecode(bytes.fromhex(value))

    def canonical(value):
        """Rust の駆動役の serde_json(鍵の順・空白なし)と同じ字面。"""
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')

    def records(reader):
        return {
            'files': sorted(' '.join([path.hex(), *map(str, print_), sha]) for path, (print_, sha) in reader.files.items()),
            'dirs': sorted(' '.join([path.hex(), *map(str, value)]) for path, value in reader.dirs.items()),
            'missing': sorted(path.hex() for path in reader.missing),
            'sets': sorted('%s %s' % (path.hex(), ','.join(n.hex() for n in names)) for path, names in reader.sets.items()),
            'owners': sorted('%s %d %d' % (path.hex(), *value) for path, value in reader.owners.items()),
        }

    def used(budget): return {name: count for name, count in budget.used.items() if count}

    class Driver:
        def __init__(self, view, clock, temp):
            limits = dict(R.LIMITS)
            limits.update(view['limits'])
            self.rt = R.Runtime(R.Budget(clock=clock, seconds=view['seconds'], limits=limits))
            os.mkdir(temp, 0o700)
            self.rt.temp, self.rt.git, self.rt.grep = temp, text(case['git']), text(case['grep'])
            self.args = self.state = self.plan = self.matcher = self.options = self.data = None
            self.privates = {}

        def private(self, cid):
            if cid not in self.privates: self.privates[cid] = D.Private(self.rt, self.state, self.state.contexts[cid])
            return self.privates[cid]

        def need(self, value):
            if value is None: raise plans.Skipped
            return value

        def call(self, op):
            name = op['op']
            if name == 'args':
                self.args = G.parser_input([text(item) for item in op['argv']])
                return None
            a = self.need(self.args)
            if name == 'state':
                self.state = S.State(a, self.rt)
                return None
            if name == 'reader-verify': return self.rt.reader.verify()
            state = self.need(self.state)
            if name == 'origins': return state.origins(state.origin_bytes)
            if name == 'load':
                self.plan = P.load(a.plan, a.plan_sha256, state)
                return None
            if name == 'matcher':
                self.matcher = X.Matcher(self.rt, state, self.need(self.plan), self.plan['context_id'])
                return None
            if name == 'excluded':
                found = self.need(self.matcher).excluded([bytes.fromhex(item) for item in op['names']])
                return sorted(item.hex() for item in found)
            if name == 'options':
                self.options = G.options(a)
                return None
            if name == 'scope':
                matcher = self.need(self.matcher)
                return encoded(matcher.scope(self.need(self.options)))
            if name == 'selected':
                return [X.selected(bytes.fromhex(item), self.need(self.options)) for item in op['names']]
            if name == 'observe':
                # diagnostic-git.py の main の、`run` の枝と同じ順。
                plan = self.need(self.plan)
                if plan['prepared_request'] is None: R.fail('plan-unprepared', 22)
                req = plan['prepared_request']
                R.keys(req, 'operation options resolved_revisions')
                G.validate_options(req['operation'], req['options'])
                P.verify_prepared(plan, state, self.private, a.context_id)
                if G.resolve_request(req['operation'], req['options'], self.private(a.context_id)) != req: R.fail('preparation-stale', 22)
                self.options = req['options']
                self.matcher = X.Matcher(self.rt, state, plan, a.context_id)
                data, warnings = V.observe(self.rt, state, self.private(a.context_id), self.matcher, req)
                self.data = data
                return {'data': encoded(data), 'warnings': sorted(warnings)}
            if name == 'response': return R.digest(self.rt.response_bytes(self.need(self.data)))
            raise AssertionError('知らない操作: %s' % name)

        def outcome(self, op):
            try: return {'ok': self.call(op)}
            except plans.Skipped: return {'skipped': True}
            except R.Failure as error: return {'failure': [error.reason, error.code]}
            except OSError as error: return {'os': error.errno}
            except UnicodeError: return {'unicode': True}
            except ValueError: return {'value': True}
            # 入口では、どれも `internal` になる。ほかの例外は、比較の失敗にする。
            except (TypeError, AttributeError, RecursionError, KeyError): return {'internal': True}

        def run(self, op):
            name = op['op']
            if name == 'change': return base.apply_change(op)
            if name == 'stop': return self.rt.stop()
            if name == 'git-path': self.rt.git = text(op['path']); return None
            if name == 'grep-path': self.rt.grep = text(op['path']); return None
            return self.outcome(op)

    def view(turn, one):
        temp = bytes.fromhex(case['temp']) + b'/%d' % turn
        if one['sweep'] is None:
            driver = Driver(one, None, temp)
            results = [driver.run(op) for op in one['ops']]
            children = driver.rt.children
            return {'ops': results, 'used': used(driver.rt.budget), 'children': [child.poll() for child in children],
                    'pids': [child.pid for child in children], 'reader': records(driver.rt.reader), 'debug': []}
        os.mkdir(temp)
        rows = []
        for n in range(1, one['sweep'] + 1):
            clock.calls, clock.expire = 0, n
            driver = Driver(one, now, temp + b'/%d' % n)
            for op in one['ops']:
                result = driver.run(op)
                if result is not None and 'ok' not in result: break
            calls = clock.calls - 1
            rows.append({'n': n, 'result': result, 'used': used(driver.rt.budget), 'clocks': calls,
                         'reader': hashlib.sha256(canonical(records(driver.rt.reader))).hexdigest(),
                         'children': len(driver.rt.children)})
            if calls < n: return {'rows': rows}
        raise AssertionError('期限の回数が上限を超えた: %d' % one['sweep'])

    Path(report_path).write_text(json.dumps({'views': [view(turn, one) for turn, one in enumerate(case['views'])]}))
    return 0


if __name__ == '__main__' and sys.argv[1:2] == ['--legacy-driver']:
    sys.exit(legacy_driver(*sys.argv[2:]))


# ================================================================ 旧版のテストの駆動役

class Launches:
    """旧版のテストの起動を受ける。診断の公開 CLI の起動だけを、両方の版で行う。"""

    def __init__(self, native, script):
        import subprocess
        import threading
        self.native, self.script = native, os.path.realpath(script)
        self.run, self.popen, self.pipe = subprocess.run, subprocess.Popen, subprocess.PIPE
        # `subprocess.run` は中で `Popen` を使う。その起動は置き換えない。
        self.inside = threading.local()
        self.test, self.compared, self.alone, self.others, self.problems = None, [], [], [], []

    def arguments(self, argv):
        """`Python・旗・diagnostic-git.py・引数` の形なら、引数を返す。"""
        if not isinstance(argv, (list, tuple)) or not argv or os.fspath(argv[0]) != sys.executable: return None
        rest = [os.fsencode(item) for item in argv[1:]]
        while rest and rest[0] in (b'-I', b'-S', b'-B'): del rest[0]
        if not rest or os.path.realpath(rest[0]) != os.fsencode(self.script): return None
        return rest[1:]

    def note(self, argv):
        """置き換えの対象外で、引数に `diagnostic-*.py` がある起動を控える。"""
        items = [os.fsencode(item) for item in argv] if isinstance(argv, (list, tuple)) else [os.fsencode(argv)]
        names = [os.path.basename(item) for item in items]
        if any(name.startswith(b'diagnostic-') and name.endswith(b'.py') for name in names): self.others.append(self.test)

    @staticmethod
    def quiet(argv):
        """`-I` の Python は環境変数を読まず、`plugins/` の下に `.pyc` を書く。`-B` を足して止める。"""
        python = isinstance(argv, (list, tuple)) and argv and os.fspath(argv[0]) == sys.executable
        return [argv[0], '-B', *argv[1:]] if python else argv

    def real(self, argv, **options):
        self.inside.on = True
        try: return self.run(argv, **options)
        finally: self.inside.on = False

    @staticmethod
    def made(path):
        """作った計画の、種類と権限と中身。無ければ None。"""
        if path is None or not os.path.lexists(path): return None
        info = os.lstat(path)
        with open(path, 'rb') as handle: return [info.st_mode, handle.read().hex()] if os.path.isfile(path) else [info.st_mode, None]

    def both(self, argv, **options):
        rest = self.arguments(argv)
        if rest is None:
            self.note(argv)
            return self.real(self.quiet(argv), **options)
        streams = [options.get(name) for name in ('stdin', 'stdout', 'stderr')]
        if any(hasattr(stream, 'fileno') or (isinstance(stream, int) and stream >= 0) for stream in streams) or options.get('check'):
            raise AssertionError('2 回起動できない受け方: %s' % self.test)
        out = next((os.path.join(os.fsencode(options.get('cwd') or os.getcwd()), rest[n + 1]) for n, item in enumerate(rest[:-1]) if item == b'--out'), None)
        held = os.path.lexists(out) if out else False
        first = self.made(out) if held and os.path.isfile(out) else None
        old = self.real(self.quiet(argv), **options)
        plan = None if held else self.made(out)
        if plan: os.unlink(out)
        new = self.real([self.native, 'diagnostic-git', *rest], **options)
        pairs = [('終了値', old.returncode, new.returncode), ('標準出力', old.stdout, new.stdout), ('標準エラー', old.stderr, new.stderr)]
        if not held: pairs.append(('作った計画', plan, self.made(out)))
        elif first: pairs.append(('前から在る出力先', first, self.made(out)))
        self.problems += ['%s: %s が違う: 旧版 %r / Rust %r' % (self.test, name, a, b) for name, a, b in pairs if a != b]
        self.compared.append(self.test)
        return new

    def start(self, argv, **options):
        if getattr(self.inside, 'on', False): return self.popen(argv, **options)
        rest = self.arguments(argv)
        if rest is None:
            self.note(argv)
            return self.popen(self.quiet(argv), **options)
        self.alone.append(self.test)
        return self.popen([self.native, 'diagnostic-git', *rest], **options)


def legacy_tests(mode, native, report, stem, *names):
    """旧版のテストのファイル 1 本を流す。mode が `both` なら、診断の起動を両方の版で行う。names は、流すテストの名前。"""
    import subprocess
    import unittest
    sys.path.insert(0, str(base.ROOT / 'scripts'))
    import diagnostic_test_support
    launches, results = Launches(native, diagnostic_test_support.DIAGNOSTIC), {}

    class Result(unittest.TextTestResult):
        def startTest(self, test):
            launches.test = test.id()
            results[test.id()] = 'ok'
            super().startTest(test)

        def mark(self, test, kind):
            # 部分のテストの失敗は、元のテストの失敗にする。
            results[getattr(test, 'test_case', test).id()] = kind

        def addError(self, test, error): self.mark(test, 'error'); super().addError(test, error)

        def addFailure(self, test, error): self.mark(test, 'failure'); super().addFailure(test, error)

        def addSubTest(self, test, subtest, error):
            if error is not None: self.mark(subtest, 'failure')
            super().addSubTest(test, subtest, error)

        def addSkip(self, test, reason): self.mark(test, 'skip'); super().addSkip(test, reason)

    if mode == 'both': subprocess.run, subprocess.Popen = launches.both, launches.start
    loader = unittest.defaultTestLoader
    suite = loader.loadTestsFromNames(names) if names else loader.loadTestsFromName(stem)
    unittest.TextTestRunner(resultclass=Result, verbosity=0).run(suite)
    Path(report).write_text(json.dumps({'results': results, 'compared': launches.compared, 'alone': launches.alone, 'others': launches.others,
                                        'problems': launches.problems}))
    return 0


if __name__ == '__main__' and sys.argv[1:2] == ['--legacy-tests']:
    sys.exit(legacy_tests(*sys.argv[2:]))


# ================================================================ 比較器

import argparse  # noqa: E402
import base64  # noqa: E402
from concurrent.futures import ThreadPoolExecutor  # noqa: E402
import contextlib  # noqa: E402
import hashlib  # noqa: E402
import re  # noqa: E402
import select  # noqa: E402
import shutil  # noqa: E402
import signal  # noqa: E402
import socket  # noqa: E402
import stat  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402

CheckError, LINUX, MIB, hexed = base.CheckError, base.LINUX, base.MIB, base.hexed
Plan, listed, setting, removing = plans.Plan, plans.listed, plans.setting, plans.removing
SELFTEST = Path(__file__).with_name('test_diagnostic_views.py')
GIT_SOURCE = Path(__file__).with_name('r4d5_git.c')
ENTRY = LEGACY / 'diagnostic-git.py'

GROUPS = ('selection', 'status', 'files', 'diff', 'show', 'log', 'refs', 'stashes', 'selection-errors', 'git-answer', 'change',
          'limits', 'config', 'stale', 'entry', 'legacy-tests')
# 組ごとの件数の下限(両 OS に共通の件数。観測・入口の起動・比べた起動の数で数える)。割れば失敗にする。
MINIMUM = dict(zip(GROUPS, (11, 67, 23, 51, 26, 36, 9, 10, 62, 162, 24, 56, 13, 24, 200, 732)))
# Mac で流さない条件の閉じた一覧と、その件数(APFS は UTF-8 でない名前を作れない。/dev/full は Linux だけに在る)。
LINUX_ONLY = {'entry/full': 3, 'entry/bytes': 12}
# Linux だけで増える、旧版のテストの起動(UTF-8 でない名前の `extend-plan` と `run`)。
LEGACY_LINUX_ONLY = 2

VIEW_FIELDS = ('ops', 'used', 'children', 'reader')
ROW_FIELDS = ('n', 'result', 'used', 'clocks', 'reader', 'children')
ENTRY_FIELDS = ('exit', 'stdout', 'stderr', 'temp', 'out')
FIELDS = ('views', 'entries', 'exit', 'output', 'tree', 'git', 'grep', 'source', 'leftover')
OBSERVED = ('data', 'warnings')
GREP_ENVIRONMENT = plans.GREP_ENVIRONMENT
# 観測だけが使う Git のコマンド。
OBSERVING = {'ls-files', 'ls-tree', 'log', 'diff', 'diff-tree', 'reflog', 'hash-object'}
# 本文を読む Git のコマンドの形。
BODY = ({'cat-file', '-s'}, {'cat-file', 'blob'})

# 除外に当たる名前と中身に入れる目印。plans.SECRET は、R4D-4 の材料が作る `.env` の中身の目印。
SECRET = 'R4D5SECRETMARK'
MARKS = (SECRET, plans.SECRET)
# 誤った指定に書く目印。失敗の文に出てはいけない。
WRONG = plans.WRONG
LATE = {'failure': ['time-limit', 20]}


# ---------------------------------------------------------------- 前提

def can_trace(strace='strace'):
    """strace で、子の `open` を 1 回記録できるか。"""
    with tempfile.TemporaryDirectory() as folder:
        log = Path(folder) / 'log'
        try: result = base.run_command([strace, '-f', '-qq', '-e', 'trace=openat,open', '-o', str(log), 'cat', '/dev/null'], cwd='/', timeout=30)
        except OSError: return False
        return result.returncode == 0 and log.exists() and '"/dev/null"' in log.read_text()


def check_prerequisites(shared=plans.check_prerequisites, trace=can_trace, linux=LINUX):
    """前提が欠ければ CheckError(飛ばさない)。使う cc のパスを返す。"""
    compiler = shared()
    if linux and not trace(): raise CheckError('R4D-5 の前提が満たされない: 記録のできる strace が要る')
    return compiler


def required(group, linux=LINUX):
    """組の件数の下限。"""
    if not linux: return MINIMUM[group]
    more = sum(count for name, count in LINUX_ONLY.items() if name.startswith(group + '/'))
    return MINIMUM[group] + more + (LEGACY_LINUX_ONLY if group == 'legacy-tests' else 0)


def check_counts(counts, skipped=(), linux=LINUX):
    """組ごとの件数の下限と、流さなかった条件の一覧。問題の説明を返す(空なら合格)。"""
    problems = []
    for group in GROUPS:
        need = required(group, linux)
        if counts.get(group, 0) < need:
            problems.append('組 %s の件数が足りない: %d 件(下限 %d 件)' % (group, counts.get(group, 0), need))
    problems += ['知らない組: %s' % group for group in counts if group not in GROUPS]
    if set(skipped) != (set() if linux else set(LINUX_ONLY)):
        problems.append('流さなかった条件が、決めた一覧と違う: %s' % sorted(skipped))
    return problems


# ---------------------------------------------------------------- 結果の整え方と比べ方

def normalize_view(raw, touched=(), produced=()):
    """1 つの観測の結果を、比べる形にする。"""
    if 'rows' in raw: return raw
    return plans.normalize(raw, touched, produced)


def grep_line(raw, added):
    """偽の grep の 1 行。渡した名前は、集合として比べる(旧版は、集合の順で渡す)。"""
    line = base.git_line(raw, added)
    names = line['stdin'].split('\0')
    if names.pop() != '': raise CheckError('grep へ渡した名前が NUL で終わっていない')
    if len(set(names)) != len(names): raise CheckError('grep へ同じ名前を 2 回渡した')
    return dict(line, stdin=sorted(names))


def shape_problems(value):
    """結果の欄がそろっているか。両版で同じ欄が欠けても、合格にしない。"""
    out = []

    def fields(label, item, names):
        if not isinstance(item, dict) or set(item) != set(names):
            out.append('%s の欄が違う: %s' % (label, sorted(item) if isinstance(item, dict) else item))
    fields('結果', value, FIELDS)
    if out: return out
    for one in value['views']:
        if 'rows' in one:
            for row in one['rows']: fields('期限の行', row, ROW_FIELDS)
            continue
        fields('観測', one, VIEW_FIELDS)
        if out: return out
        fields('Reader の記録', one['reader'], base.READER_FIELDS)
        for result in one['ops']:
            if isinstance(result, dict) and isinstance(result.get('ok'), dict): fields('観測の値', result['ok'], OBSERVED)
    for one in value['entries']: fields('入口', one, ENTRY_FIELDS)
    for name in ('git', 'grep'):
        for line in value[name]: fields(name + ' の記録', line, base.GIT_FIELDS)
    return out


def first_failure(results):
    """操作の並びの、最初の失敗の短い形(無ければ `ok`)。"""
    return next((found for found in map(plans.outcome, results) if found not in ('ok', None)), 'ok')


# 子の出力が上限を超えて、子を止めるときの理由。
OVERFLOWS = ('output-limit', 'git_output-limit')


def view_problems(rule, one):
    """1 つの観測の、決まっている結果との違い。

    rule: expect(最初の失敗の短い形。無ければ `ok`。`|` は、機種で違いうる結果の区切り)・has(応答に在るはずの字面)・
    lacks(在ってはいけない字面)・at(失敗する操作の番号)・rows(期限の行の数の下限)。
    """
    if 'rows' in rule:
        rows, out = one.get('rows') or [], []
        if not rows or rows[0]['result'] != LATE: return ['最初の期限の結果が time-limit でない: %s' % base.short(rows[:1])]
        # 最後の行だけが、期限に当たらずに終わる。
        out += ['期限の結果が time-limit でない: %s' % base.short(row) for row in rows[:-1] if row['result'] != LATE][:3]
        if rows[-1]['result'] == LATE: out.append('最後まで期限に当たった')
        if len(rows) < rule['rows']: out.append('期限の回数が足りない: %d(下限 %d)' % (len(rows), rule['rows']))
        if any(row['children'] for row in rows): out.append('期限を数える区間で、子を起動した')
        return out
    if 'rows' in one: return ['期限の行がある']
    found = first_failure(one['ops'])
    out = [] if plans.matches(found, rule['expect']) else ['結果が %s でない: %s' % (rule['expect'], found)]
    if found in OVERFLOWS and one['children'][-1:] != [-signal.SIGTERM]:
        out.append('上限を超えた子が、止められる前に終わった(条件の側で、信号を待つ子にする): %s' % one['children'][-3:])

    def shown(value):
        if isinstance(value, dict): return value['data'] + json.dumps(value['warnings'])
        return value if isinstance(value, str) else json.dumps(value)
    if rule.get('at') is not None:
        places = [n for n, result in enumerate(one['ops']) if plans.outcome(result) not in ('ok', None)]
        if places[:1] != [rule['at']]: out.append('失敗した操作が %d 番目でない: %s' % (rule['at'], places[:3]))
    text = ' '.join(shown(result['ok']) for result in one['ops'] if isinstance(result, dict) and 'ok' in result)
    out += ['応答に %s が無い: %s' % (part, base.short(text)) for part in rule['has'] if part not in text]
    return out + ['応答に %s が在る' % part for part in rule['lacks'] if part in text]


def entry_problems(rule, one):
    """入口の 1 回の起動の、終了値・応答の種類・失敗の理由。rule は (終了値, 理由か応答の種類か None)。終了値の None は、どの失敗でもよいこと、-1 は、どの終わり方でもよいこと。
    空の理由は、どちらの出力も空なこと。"""
    code, reason = rule
    stdout, stderr = bytes.fromhex(one['stdout']), bytes.fromhex(one['stderr'])
    if code == -1: code = one['exit']
    if code is None: code = one['exit'] if one['exit'] in (2, 20, 22, 23) else -1
    if one['exit'] != code: return ['入口の終了値が %d でない: %s %s' % (code, one['exit'], stderr[:200])]
    if reason is None: return []
    if reason == '': return ['何かを出した: %r %r' % (stdout[:200], stderr[:200])] if stdout or stderr else []
    if code == 0: return [] if stderr == b'' and b'"status":"%s"' % reason.encode() in stdout else ['応答が違う: %r' % stdout[:200]]
    lines = 1 + bool(one['temp'])
    good = stdout == b'' and stderr.startswith(b'ERROR [diagnostic:%s] ' % reason.encode()) and stderr.count(b'\n') == lines
    return [] if good else ['失敗の文が違う: %r' % stderr[:200]]


def side_problems(rule, value):
    """1 つの版だけで決まる誤り。rule は、views(観測ごとの決まり)と entries(入口の起動ごとの決まり)。"""
    out = shape_problems(value)
    if out: return out
    names = sorted(base.GIT_ENVIRONMENT)
    out += ['Git の環境の名前が違う: %s' % base.short(line) for line in value['git']
            if sorted(item.split('=', 1)[0] for item in line['env']) != names]
    out += ['grep の環境が違う: %s' % base.short(line) for line in value['grep'] if line['env'] != list(GREP_ENVIRONMENT)]
    if value['exit'] != 0 or value['output'] != '': out.append('駆動役が失敗した: %s %s' % (value['exit'], value['output']))
    if value['source']: out.append('元の物が変わった: %s' % base.short(value['source']))
    if value['leftover']: out.append('プロセスが残った: %s' % value['leftover'])
    for name, check in (('views', view_problems), ('entries', entry_problems)):
        if len(value[name]) != len(rule[name]): out.append('%s の数が違う: %d(決めた数 %d)' % (name, len(value[name]), len(rule[name])))
        out += ['%s[%d]: %s' % (name, n, line) for n, pair in enumerate(zip(rule[name], value[name])) for line in check(*pair)]
    return out


def compare(rule, old, new):
    """2 つの結果の違いの説明の並びを返す(空なら一致)。"""
    out = ['%s: %s' % (side, line) for side, value in (('旧版', old), ('Rust', new)) for line in side_problems(rule, value)]
    return out + base.differences('結果', old, new)


# ---------------------------------------------------------------- 安全の性質

def decoded(value):
    """JSON の値の中の、名前が `_b64` で終わる欄を復号した bytes の並び。`_b64` の下の並びも見る。"""
    if isinstance(value, dict):
        for name, item in value.items():
            items = item if isinstance(item, list) else [item]
            if name.endswith('_b64'): yield from (base64.b64decode(one, validate=True) for one in items if isinstance(one, str))
            yield from decoded(item)
    elif isinstance(value, list):
        for item in value: yield from decoded(item)


def leaks(label, raw, marks=MARKS):
    """bytes に、目印の字面・16 進・base64 が無いか。JSON なら、`_b64` の欄を復号した中身も見る。"""
    pieces = [raw]
    with contextlib.suppress(ValueError): pieces += decoded(json.loads(raw))
    return ['%s に、出てはいけない目印 %s がある' % (label, mark) for mark in marks
            if any(form in piece for piece in pieces for form in plans.mark_forms(mark))]


def names_in(data, *fields):
    """応答の `data` の、指定した欄の名前。"""
    return [base64.b64decode(row['path_b64']) for field in fields for row in data.get(field, []) if 'path_b64' in row]


def named_problems(data, hidden):
    """応答の `records` と `boundaries` に、除外に当たる名前が無いか。"""
    found = [name for name in names_in(data, 'records', 'boundaries') if name in hidden]
    return ['応答に、除外に当たる名前がある: %s' % found] if found else []


def body_problems(lines, hidden_oids):
    """Git の記録の引数に、除外に当たる object の名前が無いか。"""
    return ['除外に当たる object を Git に渡した: %s' % base.short(line['argv'][1:]) for line in lines
            if set(line['argv']) & set(hidden_oids)]


def command_problems(lines, allowed):
    """照合で止まる条件の Git の記録。allowed は、`none`(1 つも無い)か `check`(観測の Git が無い)。"""
    if allowed is None: return []
    if allowed == 'none': return ['照合で止まるのに、Git を起動した: %s' % base.short(lines[0]['argv'])] if lines else []
    bad = [line for line in lines if set(line['argv']) & OBSERVING or any(form <= set(line['argv']) for form in BODY)]
    out = ['照合で止まるのに、観測の Git を起動した: %s' % base.short(bad[0]['argv'])] if bad else []
    return out if lines else out + ['照合の Git の記録が無い']


def trace_problems(text, marks=MARKS):
    """strace の記録に、目印のある名前の `open` か `readlink` が無いか。2 行に分かれた呼出しは、結果の側の目印も見るため、1 行へ戻して読む(#614)。"""
    rows = [row for row in join_unfinished(text.splitlines()) if re.search(r'\b(open|openat|readlink|readlinkat)\(', row)]
    if not rows: return ['strace の記録が空である']
    return ['除外に当たる名前を開いた: %s' % row[:300] for row in rows if any(mark in row for mark in marks)][:3]


def opened(text):
    """strace(-y)の記録の、開けた物の実際のパスの集合。"""
    return {found[1] for row in text.splitlines() if (found := re.search(r'\bopen(?:at)?\b.* = [0-9]+<([^>]*)>$', row))}


def open_problems(text, unopened=(), opens=()):
    """開いてはいけないパス(unopened)と、検査が効くことの対照に開くはずのパス(opens)。"""
    seen = opened(text)
    return ['照合で止まるのに、作業ツリーの本文を開いた: %s' % path for path in map(str, unopened) if path in seen] + [
        '開いたはずのファイルが、strace の記録に無い: %s' % path for path in map(str, opens) if path not in seen]


TEMP_IN_LOG = re.compile(r'(?:^|=)(/.*?)/(diagnostic-[a-z0-9_]{8})(?=/|$)')
TEMP_IN_TRACE = re.compile(r'\bmkdir(?:at)?\((?:\w+(?:<([^>]*)>)?, )?"([^"]*?)/?(diagnostic-[a-z0-9_]{8})"')


def temps_in_log(raw):
    """偽の Git と grep の記録にある、一時フォルダの (親, 名前) の集合。後始末で消えた物も分かる。"""
    items = [item for row in raw.splitlines() for line in [base.git_line(row, [])] for item in (*line['env'], *line['argv'], line['cwd'])]
    return {(found[1], found[2]) for item in items for found in TEMP_IN_LOG.finditer(item)}


def temps_in_trace(text):
    """strace(-y)の記録にある、作ろうとした一時フォルダの (親, 名前) の集合。"""
    return {(os.path.join(found[1] or '', found[2]).rstrip('/') or '/', found[3]) for found in TEMP_IN_TRACE.finditer(text)}


def place_problems(roots, lands, *found):
    """一時フォルダの場所。roots は守る場所、lands は在るはずの親、found は記録ごとの (親, 名前) の集合。"""
    out = []
    for temps in found:
        if not temps: out.append('一時フォルダの記録が無い')
        for parent, name in sorted(temps):
            if any(os.path.commonpath((parent, root)) == root for root in roots): out.append('守る場所の中に一時フォルダを作った: %s' % parent)
            elif parent != lands: out.append('一時フォルダの親が違う: %s(決めた親 %s)' % (parent, lands))
            if os.path.lexists(os.path.join(parent, name)): out.append('一時フォルダが残った: %s/%s' % (parent, name))
    return out


def safety_problems(case, value, raw):
    """1 つの版の結果だけで確かめる、安全の性質。raw は、駆動役の結果の全部。"""
    out = []
    for n, one in enumerate(raw['views']):
        if 'rows' in one: continue
        # `excluded` の戻り値だけは、除外に当たる名前そのものである。
        results = [result for op, result in zip(case.views[n]['ops'], one['ops']) if op['op'] != 'excluded']
        for result in results:
            inner = result.get('ok') if isinstance(result, dict) else None
            if not isinstance(inner, dict): continue
            out += leaks('観測 %d の応答' % n, inner['data'].encode())
            out += named_problems(json.loads(inner['data']), case.hidden)
        out += leaks('観測 %d の結果' % n, json.dumps([results, one['debug']]).encode())
        out += leaks('観測 %d の失敗の字面' % n, json.dumps(one['debug']).encode(), (WRONG,))
    for n, one in enumerate(value['entries']):
        for name in ('stdout', 'stderr'): out += leaks('入口 %d の %s' % (n, name), bytes.fromhex(one[name]))
        out += leaks('入口 %d の stderr' % n, bytes.fromhex(one['stderr']), (WRONG,))
    out += leaks('駆動役の出力', value['output'].encode(), MARKS + (WRONG,))
    out += leaks('Git の引数', json.dumps([line['argv'] for line in value['git']]).encode())
    out += leaks('grep の引数', json.dumps([line['argv'] for line in value['grep']]).encode())
    out += body_problems(value['git'], case.hidden_oids)
    out += command_problems(value['git'], case.commands)
    for path in plans.files_below(case.temp):
        steps = path.split(b'/')
        if any(step.startswith((b'pattern-', b'context-')) for step in steps): continue
        with open(path, 'rb') as handle: out += leaks(os.fsdecode(path), handle.read())
    return out


# ---------------------------------------------------------------- 材料

class Tools(plans.Tools):
    def __init__(self, root, native, compiler):
        super().__init__(root, native, compiler)
        self.fake = self.root / 'fake-tool'
        built = base.run_command([compiler, '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-O1', '-o', str(self.fake),
                                  str(GIT_SOURCE)], cwd=self.root, timeout=base.COMMAND_TIMEOUT)
        if built.returncode != 0: raise CheckError('検査用の Git を組めない:\n' + built.stderr.decode('utf-8', 'replace'))
        # `legacy` は R4D-4 の駆動役(材料の計画を作る)。比べる旧版は `old`。
        self.drivers['old'] = [sys.executable, '-I', '-B', str(Path(__file__).resolve()), '--legacy-driver']
        self.entries = {'old': [sys.executable, '-I', '-B', str(ENTRY)], 'native': [str(self.native), 'diagnostic-git']}
        self.atime = self.keeps_atime()

    def keeps_atime(self):
        """読むと atime が変わる場所か。"""
        probe = self.root / 'atime'
        probe.write_bytes(b'x')
        os.utime(probe, ns=(10 ** 9, os.stat(probe).st_mtime_ns))
        probe.read_bytes()
        return os.stat(probe).st_atime_ns != 10 ** 9


def row(word, turn, action, first='-', second='-'):
    """偽の Git の 1 行。"""
    first = int(first) if isinstance(first, signal.Signals) else first
    return '%s %d %s %s %s' % (hexed(word), turn, action, first, second)


def reply(word, raw, code=0, turn=1): return row(word, turn, 'reply', code, raw.hex() or '-')


def altering(word, path, how, value='', turn=1):
    """`word` を含む `turn` 回目の呼び出しのときに、ファイルを変える行。"""
    value = value if how == 'mode' else hexed(value)
    return row(word, turn, 'change', hexed(path), '%s:%s' % (how, value))


STEPS = ('state', 'load', 'observe', 'reader-verify', 'origins')


def profile_text(*globs):
    """目印の無い機密指定(このファイル自身は、除外に当たらない)。"""
    return ''.join(['secret_paths:%s\n' % ('' if globs else ' []'), *('  - %s\n' % json.dumps(glob) for glob in globs)])


class ViewCase(plans.PlanCase):
    """1 つの条件。1 つの repo と保護記録に、いくつもの観測と、入口の起動を当てる。"""

    def __init__(self, tools, group, label, build):
        super().__init__(tools, group, label, build)
        self.added = {'old': [], 'native': []}
        self.looks, self.later, self.views, self.entries = [], [], [], []
        self.hidden, self.hidden_paths, self.hidden_oids = set(), [], set()
        self.commands, self.trace, self.changed, self.starts, self.ready, self.tips, self.wanted = None, False, [], {}, [], ['--all'], []
        # 開いてはいけない本文と、検査の対照に開くはずの本文と、一時フォルダを作ってはいけない場所。
        self.unopened, self.opens, self.roots = [], [], []

    def prepare(self, number):
        super().prepare(number)
        self.compile()

    def find_hidden(self):
        """除外に当たる名前の object を、履歴・索引・作業ツリーから集める。"""
        for path in self.hidden_paths:
            if path.is_file() and not path.is_symlink():
                self.hidden_oids.add(self.run_git('hash-object', '--no-filters', str(path)).decode().strip())
        rows = self.run_git('rev-list', '--objects', *self.tips).splitlines() if self.tips else []
        rows += [row.split()[1] + b' ' + row.split(b'\t', 1)[1] for row in self.run_git('ls-files', '--stage', '-z').split(b'\0')[:-1]]
        self.hidden_oids |= {row.split(b' ', 1)[0].decode() for row in rows if b' ' in row and row.split(b' ', 1)[1] in self.hidden}

    # ---- repo

    def put(self, name, data=b'x\n', root=None):
        """作業ツリーにファイルを書く。"""
        path = Path(os.fsdecode(os.fsencode(root or self.target) + b'/' + os.fsencode(name)))
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink(): path.unlink()
        path.write_bytes(data if isinstance(data, bytes) else data.encode())
        return path

    def hide(self, name, data=None, root=None):
        """除外に当たるファイルを、名前と中身に目印を入れて書く。name の `@` が目印になる。"""
        name = name.replace('@', SECRET)
        path = self.put(name, data or '%s %s\n' % (name, SECRET), root)
        self.hidden.add(os.fsencode(name))
        self.hidden_paths.append(path)
        return path

    def link(self, name, to):
        path = self.target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if os.path.lexists(path): path.unlink()
        path.symlink_to(to)
        return path

    def basis(self, *options, globs=('hide-*', 'secret-*/'), **more):
        """機密指定を置いた commit を持つ repo。`.env` も、除外に当たる。"""
        self.history(*options, base=profile_text(*globs), take=False, **more)
        self.hidden.add(b'.env')
        self.hidden_paths.append(self.repo / '.env')

    def record(self, message='change', cwd=None):
        """全部を commit し、その名前を返す。"""
        cwd = cwd or self.target
        self.run_git('add', '--all', cwd=cwd)
        self.run_git('commit', '-q', '--allow-empty', '-m', message, cwd=cwd)
        return self.run_git('rev-parse', 'HEAD', cwd=cwd).decode().strip()

    def oid(self, name, rev='HEAD'): return self.run_git('rev-parse', '%s:%s' % (rev, name)).decode().strip()

    # ---- 観測と入口

    def look(self, *operation, expect='ok', has=(), lacks=(), plan=(), limits=None, seconds=300.0, steps=STEPS, context=0, change=None,
             before=(), sweep=None, at=None, given=None):
        """1 つの操作を準備し、観測する。

        plan は偽の Git の行。change は、準備した計画を変える関数。given は、準備した計画の代わりに渡す計画を返す関数。
        at は、失敗する操作の名前(steps の中の名前)。
        """
        self.looks.append(dict(operation=[os.fsdecode(item) if isinstance(item, bytes) else str(item) for item in operation],
                               rule={'rows': sweep[0]} if sweep else {
                                   'expect': expect, 'has': has, 'lacks': lacks,
                                   'at': None if at is None else 2 + len(before) + steps.index(at)}, given=given, plan=plan, limits=limits or {},
                               seconds=seconds, steps=steps, context=context, change=change, before=list(before), sweep=sweep))

    def probe(self, names, *operation, plan=None, expect='ok', has=(), lacks=(), context=0):
        """除外の判定・頼まれた範囲の書き方・範囲の判定を、続けて行う。names は bytes の並び。"""
        def ops():
            given = plan or self.plain(context)
            argv = [hexed(arg) for arg in self.extend_args(given, *operation, context=context)]
            names_ = [name.hex() for name in names]
            return [{'op': 'args', 'argv': argv}, *({'op': name} for name in ('state', 'load', 'matcher')), {'op': 'excluded', 'names': names_},
                    {'op': 'options'}, {'op': 'scope'}, {'op': 'selected', 'names': names_}, {'op': 'reader-verify'}]
        self.looks.append(dict(ops=ops, rule={'expect': expect, 'has': has, 'lacks': lacks}, plan=(), limits={}, seconds=300.0, sweep=None))

    def plain(self, context=0):
        """操作を決めていない計画。1 回だけ作る。"""
        if context not in self.starts: self.starts[context] = self.first(name='plan-%d' % context, context=context)
        return self.starts[context]

    def want(self, *operation, context=0):
        """入口へ渡す、準備した計画。準備が終わってから値を返す関数を返す。"""
        self.wanted.append(([os.fsdecode(item) for item in operation], context))
        number = len(self.wanted)
        return lambda: self.ready[-len(self.wanted) + number - 1]

    def enter(self, argv, code=0, reason='observed', **options):
        """入口を起動する。argv は引数の並びか、準備が終わった後に引数を作る関数。"""
        self.entries.append(dict(options, argv=argv, rule=(code, reason)))

    def then(self, act): self.later.append(act)

    def compile(self):
        """観測ごとの準備した計画を、旧版で 1 回だけ作る。"""
        planned = [look for look in self.looks if 'ops' not in look]
        rows = [(look['operation'], look['context']) for look in planned] + self.wanted
        if rows: self.ready = self.many([(self.plain(context), operation, context) for operation, context in rows])
        self.find_hidden()
        for act in self.later: act()
        ready = iter(self.ready)
        for look in self.looks:
            rows = ''.join(line + '\n' for line in [self.tools.git, *look['plan']])
            ops = [{'op': 'change', 'do': 'write', 'path': hexed(self.fake.with_name('git.plan')), 'data': rows.encode().hex()}]
            if 'ops' in look: ops += look['ops']()
            else:
                plan = next(ready)
                if look['given']: plan = look['given'](plan)
                if look['change']: plan = self.variant(plan, look['change'], plan.path.stem + '-changed')
                ops += [{'op': 'args', 'argv': [hexed(arg) for arg in self.run_args(plan, look['context'])]}, *look['before']]
                ops += [step if isinstance(step, dict) else {'op': step} for step in look['steps']]
            self.views.append({'ops': ops, 'limits': look['limits'], 'seconds': look['seconds'], 'sweep': look['sweep'] and look['sweep'][1]})
        self.rule = {'views': [look['rule'] for look in self.looks], 'entries': [entry['rule'] for entry in self.entries]}
        for entry in self.entries:
            argv = entry['argv']() if callable(entry['argv']) else entry['argv']
            entry['argv'] = [os.fsencode(str(arg)) for arg in argv]

    def many(self, wanted):
        """計画の並びを、1 回の起動でまとめて作る。wanted は (元の計画, 操作, context) の並び。"""
        ops, outs = [], []
        for n, (plan, operation, context) in enumerate(wanted):
            out = self.plans / ('ready-%d.json' % n)
            names = ('load', 'resolve', 'extend', *(('matcher',) if n == 0 else ()), 'publish')
            steps = self.steps(self.extend_args(plan, *operation, context=context, out=out), *names)
            # 保護記録との結び付けと式の検査は、始めの 1 回だけで足りる。
            ops += steps if n == 0 or context != wanted[n - 1][2] else [steps[0], *steps[2:]]
            outs.append(out)
        temp, spec, report = (self.dir / ('many%s' % end) for end in ('', '.case', '.result'))
        temp.mkdir(mode=0o700)
        spec.write_text(json.dumps(dict(self.shared(), ops=ops, limits={}, clock=False, temp=hexed(temp), git=hexed(self.tools.git),
                                        grep=hexed(self.tools.grep))))
        result = base.run_command([*self.tools.drivers['legacy'], str(spec), str(report)], cwd=str(self.dir), env={},
                                  timeout=base.COMMAND_TIMEOUT)
        if result.returncode != 0: raise CheckError('計画を作れない: %s' % result.stderr.decode('utf-8', 'replace')[-600:])
        results = json.loads(report.read_text())['ops']
        for op, item in zip(ops, results):
            if plans.outcome(item) != 'ok': raise CheckError('計画を作れない: %s %s' % (op['op'], base.short(item)))
        base.remove_tree(temp)
        return [Plan(out, hashlib.sha256(out.read_bytes()).hexdigest()) for out in outs]

    def spec(self, side):
        return {'views': self.views, 'temp': hexed(self.temp), 'git': hexed(self.fake), 'grep': hexed(self.grep)}

    # ---- 観測の間に変わる物

    def will_change(self, *paths):
        """観測の間に変わるパス。1 つの版を流すごとに、元の形へ戻す。"""
        self.changed += [Path(path) for path in paths]

    def held(self): return [(path, held_form(path)) for path in self.changed]


def held_form(path):
    """戻すための形。無い物は None。"""
    if not os.path.lexists(path): return None
    info = os.lstat(path)
    if stat.S_ISLNK(info.st_mode): return 'link', os.readlink(path), info
    return 'file', path.read_bytes(), info


def put_back(path, form):
    """ファイルを、控えた形へ戻す(ctime は戻せない)。"""
    if os.path.lexists(path) and (form is None or form[0] == 'link' or path.is_symlink()): path.unlink()
    if form is None: return
    kind, body, info = form
    if kind == 'link': path.symlink_to(body)
    else:
        if path.exists(): path.chmod(0o600)
        path.write_bytes(body)
        path.chmod(stat.S_IMODE(info.st_mode))
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns), follow_symlinks=False)


CASES = []


def condition(group, label):
    """材料を作る関数を、条件として登録する。"""
    def register(build):
        CASES.append((group, label, build))
        return build
    return register


# ---------------------------------------------------------------- selection

def b64(name): return base64.b64encode(os.fsencode(name)).decode()


def quoted(name): return json.dumps(b64(name))


NAMES = [b'plain.txt', b'.env', b'.env.local', b'a/.env', b'a/.env.x/y', b'.dev.vars', b'b/.dev.vars', b'.environment', b'.git', b'.git/config',
         b'a/.git/HEAD', b'a/.gitignore', b'a.git/x', b'x/.git', b'dir', b'dir/a', b'dir-other/a', b'dir/deep/b', b'two\nlines', b'two\n.env',
         b'bad-\xff-name', b'\xff/.env', '日本/é'.encode(), b' space ', b'-dash', b'a\\b', b'*', b'in/x', b'in', b'in2/x', b'in/hide-1', b'hide-1',
         b'plain.txt', b'.env']
WANTED = ('files', '--path', 'plain.txt', '--path', '.env', '--under', 'dir', '--under', 'a/.git', '--path', 'hide-1', '--path', 'in/hide-1')


@condition('selection', 'defaults')
def _(case):
    case.history()
    case.probe(NAMES, *WANTED, has=[b'.env'.hex(), b'a/.git/HEAD'.hex(), quoted('plain.txt')], lacks=[quoted('.env'), quoted('a/.git')])
    case.probe([], *WANTED)
    case.probe(NAMES, 'files', '--under', '.')
    case.probe(NAMES, 'files', '--under', 'dir')
    case.probe(NAMES, 'files', '--path', 'dir')
    case.probe(NAMES, 'log')
    case.probe(NAMES, 'refs')


@condition('selection', 'worktree-policy')
def _(case):
    case.basis(globs=('hide-*', '/dir/', '*/deep/**', '日本/*'))
    case.take()
    case.probe(NAMES, *WANTED, has=[b'dir/a'.hex(), b'hide-1'.hex()], lacks=[quoted('hide-1'), quoted('dir')])


@condition('selection', 'management-policy')
def _(case):
    # `in` の下にだけ当たる方針。根そのものの名前は、空の名前として照らす。
    case.history(inner='in', base=listed('worktree-only'), below={'base': listed('hide-*', '*.x')})
    held = case.first('--exclude-root', 'management', '--exclude', '^x$', '--exclude', '^$')
    case.probe(NAMES, *WANTED, plan=held, has=[b'in/x'.hex(), b'in'.hex(), b'in/hide-1'.hex(), quoted('hide-1')], lacks=[quoted('in/hide-1')])
    empty = case.first('--exclude-root', 'management', '--exclude', '^$', name='empty')
    case.probe([b'in', b'in/', b'other', b'in/a', b'inside'], 'files', '--under', 'in', plan=empty, has=[b'in'.hex()])


@condition('selection', 'ancestor-policy')
def _(case):
    # submodule の中の名前を、親の repo の方針にも照らす。
    case.parent_and_child(child=listed('own-*'), base=listed('child/up-*', 'up-*', 'child/sub/'))
    parent = case.first()
    held = case.make(case.begin_args('--carry-plan', str(parent.path), parent.sha, out=case.plans / 'both.json'), 'prepare', 'matcher', 'publish')
    names = [b'up-1', b'own-1', b'sub/x', b'child/up-1', b'plain', b'.env', b'.git', b'a/up-2']
    case.probe(names, 'files', '--path', 'up-1', '--path', 'own-1', '--under', 'sub', '--path', 'plain', plan=held, context=1,
               has=[b'up-1'.hex(), b'own-1'.hex(), b'sub/x'.hex(), quoted('plain')], lacks=[quoted('up-1'), quoted('own-1'), quoted('sub')])


# ---------------------------------------------------------------- 作業ツリーの材料

def changed_tree(case, *options):
    """追加・変更・削除・種類・権限・リンク・機密のファイルを持つ作業ツリー。"""
    case.basis(*options)
    case.put('modified', 'one\ntwo\nthree\n')
    case.put('staged', 'one\n')
    case.put('both', 'one\n')
    case.put('deleted', 'gone\n')
    case.put('unstaged-delete', 'gone\n')
    case.put('to-link', 'text\n')
    case.link('to-file', 'modified')
    case.link('link', 'modified')
    case.link('dangling', 'no/where')
    case.put('mode', '#!/bin/sh\n')
    case.put('same', 'same\n')
    case.put('empty', '')
    case.put('dir/one', '1\n')
    case.put('dir/two', '2\n')
    case.put('dir/deep/three', '3\n')
    case.put('gone/file', 'x\n')
    case.put('replaced/file', 'x\n')
    case.put('to-folder', 'x\n')
    case.put(b'line\nbreak', 'x\n')
    case.put('no-end', 'last line')
    case.put('binary', bytes(range(256)))
    case.hide('hide-@.txt')
    case.hide('dir/hide-@')
    case.hide('secret-@/key-@')
    case.record('tree')
    case.put('modified', 'one\n2\nthree\n')
    case.put('staged', 'two\n')
    case.put('both', 'two\n')
    case.put('added', 'new\n')
    case.put('intent', 'later\n')
    case.link('to-link', 'same')
    (case.target / 'to-file').unlink()
    case.put('to-file', 'modified')
    case.link('link', 'staged')
    (case.target / 'mode').chmod(0o755)
    (case.target / 'deleted').unlink()
    case.run_git('add', 'staged', 'both', 'added', 'deleted', cwd=case.target)
    case.run_git('add', '-N', 'intent', cwd=case.target)
    case.put('both', 'three\n')
    (case.target / 'unstaged-delete').unlink()
    shutil.rmtree(case.target / 'gone')
    shutil.rmtree(case.target / 'replaced')
    case.put('replaced', 'now a file\n')
    (case.target / 'to-folder').unlink()
    case.put('to-folder/inner', 'x\n')
    case.put('no-end', 'last line changed')
    case.put('binary', bytes(range(255, -1, -1)))
    case.put('empty', '')
    case.put('untracked', 'u\n')
    case.put('dir/untracked', 'u\n')
    case.hide('hide-@.txt', '%s changed\n' % SECRET)
    case.hide('secret-@/new-@')
    case.hide('dir/deep/hide-@-untracked')
    case.take()


PATHS = [part for name in ('modified', 'staged', 'both', 'deleted', 'unstaged-delete', 'to-link', 'to-file', 'link', 'dangling', 'mode', 'same',
                           'empty', 'added', 'intent', 'dir/one', 'gone/file', 'replaced/file', 'replaced', 'to-folder/inner', 'line\nbreak',
                           'untracked', 'nowhere', 'no-end', 'binary', 'hide-%s.txt' % SECRET, 'secret-%s/key-%s' % (SECRET, SECRET))
         for part in ('--path', name)]


def absent_parents(case):
    # 親ごと消した名前と、親がファイルに変わった名前。
    return ('--path', 'gone/file', '--path', 'replaced/file', '--under', 'gone', '--under', 'replaced/file', '--under', 'nowhere/deep')


# ---------------------------------------------------------------- status

@condition('status', 'changes')
def _(case):
    changed_tree(case)
    case.trace = True
    case.look('status', '--under', '.', has=['"paths-excluded"', '"settings-not-applied"', '"ignore-not-applied"', '"type-changed"', '"untracked"',
                                             '"deleted"', '"added"', '"modified"', quoted('dir/untracked')])
    case.look('status', '--under', '.', '--untracked', 'no', lacks=[quoted('dir/untracked'), '"untracked"'])
    case.look('status', *PATHS)
    case.look('status', '--under', 'dir', '--under', 'to-folder', '--path', 'same', lacks=[quoted('modified')])
    case.look('status', *absent_parents(case))
    case.look('status', '--path', 'gone/file', lacks=[quoted('gone/file')])
    case.look('status', '--under', 'secret-%s' % SECRET, '--path', 'hide-%s.txt' % SECRET, '--path', 'same')
    case.look('status', '--under', '.', '--path', 'dir/one')


def clash(case, side):
    """衝突したままにする。本物の take は衝突中の索引を拒むので、保護記録を作った後に行う。"""
    try: case.run_git('merge', '-q', side)
    except CheckError: return
    raise CheckError('衝突しなかった')


@condition('status', 'conflict')
def _(case):
    case.basis()
    for name in ('conflict', 'theirs-gone', 'ours-gone', 'plain', 'both-added'): case.put(name, 'base\n') if name != 'both-added' else None
    case.record('base')
    case.run_git('checkout', '-qb', 'side')
    case.put('conflict', 'side\n')
    case.put('ours-gone', 'side\n')
    case.put('both-added', 'side\n')
    (case.repo / 'theirs-gone').unlink()
    side = case.record('side')
    case.run_git('checkout', '-q', 'main')
    case.put('conflict', 'main\n')
    case.put('theirs-gone', 'main\n')
    case.put('both-added', 'main\n')
    (case.repo / 'ours-gone').unlink()
    case.record('main')
    case.take()
    clash(case, side)
    case.look('status', '--under', '.', has=['"unmerged"'])
    case.look('status', '--path', 'conflict', '--path', 'plain')
    case.look('files', '--under', '.', '--kind', 'all', has=['"stage":3'])
    case.look('files', '--path', 'conflict', '--path', 'theirs-gone')


def module(case, name, label='module', root=None):
    """submodule を足す。"""
    source = case.work / label
    case.make_repo(path=source)
    case.put('inside', 'inside\n', root=source)
    case.record('inside', cwd=source)
    case.run_git('submodule', 'add', '-q', '--name', label, str(source), name, cwd=root or case.target)
    return source


def boundaries(case):
    """submodule・入れ子の repo・追跡しているフォルダが後から入れ子の repo になった物・`HEAD` ではフォルダで索引では submodule の物。"""
    case.basis()
    case.put('became/file', 'x\n')
    case.put('became/sub/file', 'x\n')
    case.put('was-folder/file', 'x\n')
    case.put('deep/before', 'x\n')
    case.record('folders')
    module(case, 'child')
    module(case, 'deep/moved', 'moved')
    module(case, 'only-mod', 'only')
    module(case, 'empty-mod', 'empty')
    case.record('modules')
    case.run_git('rm', '-rqf', 'was-folder')
    module(case, 'was-folder', 'was')
    case.put('inside', 'moved\n', root=case.repo / 'deep/moved')
    case.record('moved', cwd=case.repo / 'deep/moved')
    case.put('dirty', 'x\n', root=case.repo / 'child')
    shutil.rmtree(case.repo / 'empty-mod')
    (case.repo / 'empty-mod').mkdir()
    for path in ('became', 'nested', 'deep/nested', 'only-nested'):
        case.run_git('init', '-q', str(case.repo / path))
        case.put(path + '/new', 'x\n')
    case.hidden |= {b'only-mod', b'only-nested'}
    case.take()
    # 境界の名前だけに当たる式。下の名前は、除外に当たらない。
    case.starts[0] = case.first('--exclude-root', 'context', '--exclude', '^only-(mod|nested)$')


INSIDE = ('child/inside', 'child', 'nested/new', 'nested', 'deep/moved/inside', 'deep/nested/new', 'became/file', 'became', 'was-folder/file',
          'was-folder', 'empty-mod/inside', 'empty-mod')
HIDDEN_INSIDE = ('only-mod/inside', 'only-nested/new', 'only-mod/a/b')


@condition('status', 'boundaries')
def _(case):
    boundaries(case)
    case.look('status', '--under', '.', has=['"submodule"', '"nested-repository"', '"nested-content-not-observed"', '"gitlink"', '"not-observed"'])
    case.look('status', '--under', '.', '--untracked', 'no')
    case.look('status', *(part for name in INSIDE for part in ('--path', name)), has=['"submodule"', '"nested-repository"'])
    case.look('status', *(part for name in INSIDE for part in ('--under', name)), has=['"submodule"', '"nested-repository"'])
    for name in INSIDE[:4] + ('became/file', 'was-folder/file', 'empty-mod/inside'):
        case.look('status', '--path', name)
        case.look('status', '--under', name)
    for name in HIDDEN_INSIDE:
        case.look('status', '--path', name, lacks=[quoted('only-mod'), quoted('only-nested')])
        case.look('status', '--under', name, lacks=[quoted('only-mod'), quoted('only-nested')])
        case.look('files', '--kind', 'all', '--under', name, lacks=[quoted('only-mod'), quoted('only-nested')])


def sparse(case, *options):
    """作業ツリーに一部だけを出した repo。"""
    case.basis()
    for name in ('shown/a', 'left/a', 'left/deep/b', 'top'): case.put(name, name + '\n')
    case.hide('left/hide-@')
    case.record('files')
    case.run_git('sparse-checkout', 'set', *options, 'shown')
    case.hidden_paths = [path for path in case.hidden_paths if path.exists()]
    case.take()


@condition('status', 'sparse')
def _(case):
    sparse(case, '--no-cone')
    case.look('status', '--under', '.', has=['"not-materialized"', '"sparse-not-materialized"', '"skip-worktree"'])
    case.look('status', '--path', 'left/a', '--path', 'left/deep/b', '--under', 'left')
    case.look('files', '--under', '.', '--kind', 'all', has=['"sparse-not-materialized"'])


@condition('status', 'sparse-index')
def _(case):
    sparse(case, '--cone', '--sparse-index')
    # Git は、フォルダの行を展開するとき、もう在る object の時刻を新しくする。
    case.sparse = {'work/repo/.git/objects'}
    case.look('status', '--under', '.', has=['"not-materialized"', '"skip-worktree"', quoted('left/deep/b')])
    case.look('status', '--path', 'left/a')
    case.look('files', '--under', 'left', has=[quoted('left/a')])


@condition('status', 'flags')
def _(case):
    case.basis()
    for name in ('assumed', 'skipped', 'both', 'plain', 'skipped-gone'): case.put(name, 'x\n')
    case.record()
    case.run_git('update-index', '--assume-unchanged', 'assumed', 'both')
    case.run_git('update-index', '--skip-worktree', 'skipped', 'both', 'skipped-gone')
    for name in ('assumed', 'skipped', 'both', 'plain'): case.put(name, 'changed\n')
    (case.repo / 'skipped-gone').unlink()
    case.take()
    case.look('status', '--under', '.', has=['["assume-unchanged"]', '["skip-worktree"]', '["skip-worktree","assume-unchanged"]', '"not-materialized"'])
    case.look('files', '--under', '.')


def unborn(case, *options):
    """コミットの無い repo。"""
    case.make_repo(*options, commit=False)
    case.profile(profile_text('hide-*'))
    case.hide('hide-@')
    case.put('added', 'x\n')
    case.run_git('add', 'added')
    case.take()
    tree = plans.empty_tree(case)
    case.starts[0] = case.first(base=tree, start=tree)


def small_changes(case):
    case.put('modified', 'one\n')
    case.put('gone/file', 'x\n')
    case.hide('hide-@')
    case.record()
    case.put('modified', 'two\n')
    shutil.rmtree(case.target / 'gone')
    case.put('untracked', 'x\n')


for _label, _options in (('sha256', ('--object-format=sha256',)), ('reftable', ('--ref-format=reftable',))):
    @condition('status', _label)
    def _(case, options=_options):
        case.basis(*options)
        small_changes(case)
        case.take()
        case.look('status', '--under', '.', has=['"modified"', '"untracked"', '"deleted"'])
        case.look('diff', '--under', '.', '--format', 'patch')
        case.look('show', '--under', '.')
        case.look('log', '--under', '.')


@condition('status', 'linked')
def _(case):
    case.basis()
    case.target = case.work / 'linked'
    case.run_git('worktree', 'add', '-q', '-b', 'linked', str(case.target))
    small_changes(case)
    case.take()
    case.look('status', '--under', '.', has=['"modified"', '"untracked"'])
    case.look('diff', '--under', '.', '--left', 'refs/heads/main', '--format', 'patch')
    case.look('log')
    case.look('refs')


@condition('status', 'unborn')
def _(case):
    unborn(case)
    case.look('status', '--under', '.', has=['"added"', '"untracked"'])
    case.look('diff', '--left', 'HEAD', '--right', 'index', '--under', '.', '--format', 'patch', has=['"empty-tree:'])
    case.look('diff', '--left', 'HEAD', '--right', 'worktree', '--under', '.')
    case.look('log', has=['"unborn":true'])
    case.look('log', '--path', 'added', '--under', '.')
    case.look('refs')
    case.look('stashes')
    case.look('files', '--under', '.', '--kind', 'all')


# ---------------------------------------------------------------- files

@condition('files', 'kinds')
def _(case):
    changed_tree(case)
    case.trace = True
    for kind in ('tracked', 'untracked', 'all'):
        case.look('files', '--under', '.', '--kind', kind, has=['"sha256":null'], lacks=['"sha256":"'])
        case.look('files', '--kind', kind, *PATHS)
    case.look('files', '--under', '.', '--kind', 'untracked', has=[quoted('untracked')], lacks=[quoted('same')])
    case.look('files', '--path', 'dir', '--path', 'to-folder', '--kind', 'all', has=['"directory"'])
    case.look('files', *absent_parents(case))


@condition('files', 'boundaries')
def _(case):
    boundaries(case)
    case.look('files', '--under', '.', '--kind', 'all', has=['"submodule"', '"nested-repository"'])
    case.look('files', '--kind', 'all', *(part for name in INSIDE for part in ('--path', name)))
    for kind in ('tracked', 'untracked', 'all'): case.look('files', '--kind', kind, *(part for name in INSIDE for part in ('--under', name)))


@condition('files', 'special')
def _(case):
    case.basis()
    case.put('big', b'x' * 70000)
    case.put('unread', 'x\n')
    case.record()
    case.take()
    os.mkfifo(case.repo / 'pipe')
    with socket.socket(socket.AF_UNIX) as server: server.bind(str(case.repo / 'socket'))
    case.put('special/unread', 'x\n').chmod(0)
    (case.repo / 'unread').chmod(0)
    (case.repo / 'special/closed').mkdir()
    os.mkfifo(case.repo / 'special/pipe')
    case.look('files', '--under', '.', '--kind', 'all', limits={'body': 1}, has=['"fifo"', '"socket"', '"special-file"'])
    case.look('files', '--path', 'pipe', '--path', 'socket', '--path', 'unread', '--path', 'big', '--kind', 'all', limits={'body': 1})
    case.look('files', '--path', 'pipe')
    case.look('status', '--under', '.', expect='special-file')
    case.look('status', '--path', 'pipe', expect='special-file')
    case.look('status', '--path', 'unread', expect='os:EACCES')


@condition('files', 'depth')
def _(case):
    case.basis()
    case.take()
    # 作業ツリーの根を 0 段目と数えて、128 段目までは進む。
    for label, depth in (('d', 127), ('e', 128)):
        folder = os.fsencode(case.repo) + b'/' + label.encode()
        for _ in range(depth + 1):
            os.mkdir(folder)
            folder += b'/f'
    case.look('files', '--under', 'd', '--kind', 'all')
    case.look('files', '--under', 'e', '--kind', 'all', expect='ok')
    case.look('files', '--under', '.', '--kind', 'all', expect='worktree-depth-limit')


# ---------------------------------------------------------------- diff

for _style in ('records', 'patch'):
    @condition('diff', 'endpoints-' + _style)
    def _(case, style=_style):
        changed_tree(case)
        case.trace = True
        for pair in ((), ('--left', 'HEAD'), ('--left', case.base), ('--left', 'HEAD', '--right', 'index'), ('--left', 'index', '--right', 'HEAD'),
                     ('--left', case.base, '--right', 'HEAD'), ('--left', 'HEAD', '--right', case.base),
                     ('--left', 'HEAD', '--right', 'refs/heads/main')):
            case.look('diff', *pair, '--under', '.', '--format', style)


@condition('diff', 'paths')
def _(case):
    changed_tree(case)
    case.look('diff', *PATHS, '--format', 'patch', has=['"patch_b64":"'])
    case.look('diff', '--path', 'gone/file', '--path', 'replaced/file', '--format', 'patch')
    case.look('diff', '--under', 'gone', '--under', 'replaced/file')
    case.look('diff', '--path', 'to-folder/inner')
    case.look('diff', '--left', case.base, '--right', 'HEAD', '--path', 'dir/one', '--path', 'nowhere')


@condition('diff', 'context')
def _(case):
    case.basis()
    lines = ['line %d\n' % n for n in range(300)]
    case.put('long', ''.join(lines))
    case.put('end', 'no end')
    case.put('emptied', 'x\n')
    case.put('filled', '')
    case.put('binary', b'\0\1')
    case.record()
    lines[150] = 'changed\n'
    case.put('long', ''.join(lines))
    case.put('end', 'no end\n')
    case.put('emptied', '')
    case.put('filled', 'x')
    case.put('binary', b'\0\2')
    case.take()
    for context in ('0', '1', '3', '100'): case.look('diff', '--under', '.', '--format', 'patch', '--context', context)


@condition('diff', 'conflict')
def _(case):
    case.basis()
    case.put('conflict', 'base\n')
    case.record('base')
    case.run_git('checkout', '-qb', 'side')
    case.put('conflict', 'side\n')
    side = case.record('side')
    case.run_git('checkout', '-q', 'main')
    case.put('conflict', 'main\n')
    case.record('main')
    case.take()
    clash(case, side)
    case.look('diff', '--under', '.', expect='unmerged-index')
    case.look('diff', '--left', 'HEAD', '--right', 'index', '--path', 'conflict', expect='unmerged-index')
    case.look('diff', '--left', 'HEAD', '--path', 'conflict', '--format', 'patch')
    case.look('diff', '--left', 'HEAD', '--right', 'refs/heads/side', '--path', 'conflict', '--format', 'patch')
    case.look('diff', '--path', 'seed.txt')


@condition('diff', 'boundaries')
def _(case):
    boundaries(case)
    for pair in ((), ('--left', 'HEAD'), ('--left', case.base, '--right', 'HEAD'), ('--left', 'HEAD', '--right', 'index')):
        for style in ('records', 'patch'): case.look('diff', *pair, '--under', '.', '--format', style)
    case.look('diff', '--left', 'HEAD', *(part for name in INSIDE for part in ('--under', name)))
    case.look('diff', '--path', 'child/inside', '--path', 'nested/new', '--path', 'became/file')
    for name in HIDDEN_INSIDE: case.look('diff', '--under', name, lacks=[quoted('only-mod')])


@condition('diff', 'sparse')
def _(case):
    sparse(case, '--no-cone')
    for style in ('records', 'patch'):
        case.look('diff', '--under', '.', '--format', style, has=['"not-materialized"', '"sparse-not-materialized"', '"patch_b64":null'])
        case.look('diff', '--left', 'HEAD', '--path', 'left/a', '--format', style)


@condition('diff', 'names')
def _(case):
    case.basis()
    case.put('name', 'x\n')
    case.record('file')
    (case.repo / 'name').unlink()
    case.record('gone')
    case.put('name/inner', 'x\n')
    case.run_git('add', 'name/inner')
    case.hide('hide-@-link-target')
    case.take()
    # 索引だけでフォルダの名前は、commit どうしの比べ方では、フォルダと見ない。
    case.look('diff', '--left', case.head('HEAD~2'), '--right', case.head('HEAD~1'), '--path', 'name')
    case.look('diff', '--left', case.head('HEAD~1'), '--right', 'HEAD', '--path', 'name', '--format', 'patch', has=['"deleted"'])
    case.look('diff', '--left', 'HEAD', '--right', 'index', '--path', 'name', expect='directory-selection')
    case.look('diff', '--left', 'HEAD', '--path', 'name', expect='directory-selection')


# ---------------------------------------------------------------- show

@condition('show', 'revisions')
def _(case):
    changed_tree(case)
    case.trace = True
    root = case.run_git('rev-list', '--max-parents=0', 'HEAD').decode().strip()
    for rev in ('HEAD', root, case.base):
        for style in ('records', 'patch'): case.look('show', '--rev', rev, '--under', '.', '--format', style)


@condition('show', 'blobs')
def _(case):
    changed_tree(case)
    case.trace = True
    case.look('show', '--path', 'dir/one', '--path', 'hide-%s.txt' % SECRET, '--path', 'nowhere')
    for name in ('same', 'empty', 'binary', 'link', 'dangling', 'dir/one', 'line\nbreak'):
        case.look('show', '--path', name, '--format', 'blob', has=['"blob-v1"'])
    case.look('show', '--rev', case.base, '--path', '.claude/project-profile.yml', '--format', 'blob')
    case.look('show', '--path', 'hide-%s.txt' % SECRET, '--format', 'blob', expect='excluded-selection')
    case.look('show', '--path', 'secret-%s' % SECRET, '--format', 'blob', expect='directory-selection')
    case.look('show', '--path', 'nowhere', '--format', 'blob', expect='path-unavailable')
    case.look('show', '--path', 'untracked', '--format', 'blob', expect='path-unavailable')
    case.look('show', '--path', 'dir', '--format', 'blob', expect='directory-selection')
    case.look('show', '--path', 'dir', expect='directory-selection')


@condition('show', 'merge')
def _(case):
    case.basis()
    case.put('one', '1\n')
    case.record('one')
    case.run_git('checkout', '-qb', 'side')
    case.put('two', '2\n')
    case.record('two')
    case.run_git('checkout', '-q', 'main')
    case.put('one', '3\n')
    case.record('three')
    case.run_git('merge', '-q', '--no-ff', '-m', 'merge', 'side')
    module(case, 'child')
    case.record('child')
    case.take()
    case.look('show', '--rev', case.head('HEAD~1'), '--under', '.', has=[quoted('two')], lacks=[quoted('one')])
    case.look('show', '--under', '.', has=['"gitlink"'])
    case.look('show', '--path', 'child', '--format', 'records')
    case.look('show', '--path', 'child', '--format', 'blob', expect='blob-selection')
    case.look('show', '--rev', 'refs/heads/side', '--path', 'two', '--format', 'blob')


# ---------------------------------------------------------------- log

@condition('log', 'scopes')
def _(case):
    case.basis()
    for n in range(4): case.commits = [*getattr(case, 'commits', ()), (case.put('file', '%d\n' % n), case.record('file %d' % n))[1]]
    case.put('dir/a', 'x\n')
    case.record('dir a')
    case.put('dir/b', 'x\n')
    case.hide('dir/hide-@')
    case.record('dir b')
    case.hide('hide-@')
    case.record('hidden only')
    case.put('gone', 'x\n')
    case.record('gone added')
    (case.repo / 'gone').unlink()
    case.record('gone removed')
    case.put('turn', 'file\n')
    case.record('turn is a file')
    (case.repo / 'turn').unlink()
    case.put('turn/inner', 'x\n')
    case.record('turn is a folder')
    case.put('unicode-é', 'x\n')
    case.record('表の題\n\n本文 %s' % 'x' * 3)
    case.take()
    for style in ('oneline', 'fuller'):
        case.look('log', '--format', style)
        case.look('log', '--format', style, '--under', '.')
        case.look('log', '--format', style, '--path', 'file', '--path', 'gone')
    for limit in ('1', '3', '4', '1000'):
        case.look('log', '--limit', limit)
        case.look('log', '--limit', limit, '--path', 'file')
    case.look('log', '--path', 'gone', has=['"history-v1"'])
    case.look('log', '--path', 'turn')
    case.look('log', '--path', 'dir')
    case.look('log', '--path', 'turn', '--under', 'turn')
    case.look('log', '--under', 'dir')
    case.look('log', '--under', 'dir', '--path', 'file', '--to', case.head('HEAD~4'))
    case.look('log', '--to', case.commits[1], '--under', '.')
    case.look('log', '--path', 'hide-%s' % SECRET, '--under', 'nowhere', has=['"bytes_b64":""', '"paths-excluded"'])
    case.look('log', '--path', 'hide-%s' % SECRET, '--path', 'dir/a')
    case.look('log', '--path', 'nowhere', has=['"bytes_b64":""'])


@condition('log', 'merges')
def _(case):
    case.basis()
    case.put('a', '0\n')
    case.put('b', '0\n')
    case.put('c/x', '0\n')
    case.record('start')

    def fork(label, left, right, merged=None):
        """枝を分けて変え、まとめる。left と right は、変える名前と中身。merged は、まとめた commit だけで変える物。"""
        case.run_git('checkout', '-qb', label)
        for name, text in right.items(): case.put(name, text)
        case.record(label + ' right')
        case.run_git('checkout', '-q', 'main')
        for name, text in left.items(): case.put(name, text)
        case.record(label + ' left')
        with contextlib.suppress(CheckError): case.run_git('merge', '-q', '--no-ff', '--no-commit', label)
        for name, text in (merged or {}).items(): case.put(name, text)
        case.record(label + ' merge')
    # まとめた commit が、どの親とも違う・片方の親とだけ違う・どちらの親とも同じ・別の名前で両方の親と違う、の 4 つの形。
    fork('all', {'a': 'left\n'}, {'a': 'right\n'}, {'a': 'both\n'})
    fork('one', {'a': 'left 2\n'}, {'other': 'x\n'})
    fork('none', {'other': 'y\n'}, {'other-2': 'y\n'})
    fork('cross', {'a': 'left 3\n'}, {'b': 'right 3\n'})
    case.take()
    for names in (('a',), ('b',), ('a', 'b'), ('c/x',), ('other', 'other-2')):
        case.look('log', *(part for name in names for part in ('--path', name)))
        case.look('log', '--limit', '2', '--format', 'fuller', *(part for name in names for part in ('--path', name)))
    case.look('log', '--under', '.')
    case.look('log', '--under', 'c')


# ---------------------------------------------------------------- refs と stashes

@condition('refs', 'kinds')
def _(case):
    case.basis()
    case.put('x', 'x\n')
    case.record()
    case.run_git('tag', 'light')
    case.run_git('tag', '-a', '-m', 'note', 'noted')
    case.run_git('branch', 'side/deep')
    case.run_git('symbolic-ref', 'refs/heads/alias', 'refs/heads/main')
    case.run_git('symbolic-ref', 'refs/heads/nowhere', 'refs/heads/missing')
    case.run_git('update-ref', 'refs/other/one', 'HEAD~1')
    case.run_git('pack-refs', '--all')
    case.run_git('branch', 'loose')
    case.take()
    case.look('refs', has=['"refs-v1"', '"settings-not-applied"'])
    # 作業ツリーは見ない。
    case.look('refs', limits={'body': 0, 'worktree_entries': 0})


@condition('refs', 'broken')
def _(case):
    case.basis()
    case.tips = ['HEAD']
    case.take()
    # 中身の無い object を指す参照。どの操作も、参照の一覧を読む所で止まる。
    case.then(lambda: (case.repo / '.git/refs/heads/absent').write_text('1' * 40 + '\n'))
    for operation in (('refs',), ('status', '--under', '.'), ('log',), ('stashes',)): case.look(*operation, expect='incomplete-metadata')


@condition('refs', 'broken-later')
def _(case):
    # 計画を作った後に、参照の形が崩れる。
    case.basis()
    case.take()
    case.then(lambda: (case.repo / '.git/refs/heads/bad').write_text(WRONG + '\n'))
    case.look('refs', expect='invalid-ref')
    case.look('status', '--under', '.', expect='invalid-ref')


@condition('refs', 'reftable')
def _(case):
    case.basis('--ref-format=reftable')
    case.run_git('tag', '-a', '-m', 'note', 'noted')
    case.run_git('symbolic-ref', 'refs/heads/alias', 'refs/heads/main')
    case.take()
    case.look('refs', has=['"refs-v1"'])


def stash(case, *options, count=3):
    case.basis(*options)
    for n in range(count):
        case.put('seed.txt', 'stash %d\n' % n)
        case.run_git('stash', 'push', '-q', '-m', 'stash %d' % n)


@condition('stashes', 'present')
def _(case):
    stash(case)
    case.take()
    for limit in ('1', '2', '3', '1000'): case.look('stashes', '--limit', limit, has=['"stashes-v1"'], lacks=['"bytes_b64":""'])
    case.look('stashes', plan=[reply('reflog', b'')], expect='incomplete-metadata')


@condition('stashes', 'absent')
def _(case):
    case.basis()
    case.take()
    case.look('stashes', has=['"bytes_b64":""'])


@condition('stashes', 'reftable')
def _(case):
    stash(case, '--ref-format=reftable')
    case.take()
    case.look('stashes', lacks=['"bytes_b64":""'])
    case.look('stashes', '--limit', '1')


@condition('stashes', 'log-only')
def _(case):
    stash(case)
    log = case.repo / '.git/logs/refs/stash'
    body = log.read_bytes()
    case.run_git('update-ref', '-d', 'refs/stash')
    log.parent.mkdir(exist_ok=True)
    log.write_bytes(body)
    case.take()
    case.look('stashes', expect='incomplete-metadata')


@condition('stashes', 'ref-only')
def _(case):
    stash(case)
    (case.repo / '.git/logs/refs/stash').unlink()
    case.take()
    case.look('stashes', expect='incomplete-metadata')


# ---------------------------------------------------------------- selection-errors

@condition('selection-errors', 'worktree')
def _(case):
    case.basis()
    case.put('dir/file', 'x\n')
    case.put('real/file', 'x\n')
    case.put('real/sub/file', 'x\n')
    case.record()
    shutil.rmtree(case.repo / 'dir')
    case.link('dir', 'real')
    case.link('folder-link', 'real')
    case.hide('secret-@/inner-@')
    case.hide('hide-@')
    case.take()
    hidden_folder, hidden = 'secret-%s' % SECRET, 'hide-%s' % SECRET
    for op in (('status',), ('diff',), ('files', '--kind', 'all')):
        for how in ('--path', '--under'):
            case.look(*op, how, 'dir/file', expect='symlink-parent')
            case.look(*op, how, 'folder-link/sub/file', expect='symlink-parent')
            # 通常のファイルを `--under` で指すと、下の名前が無いので、何も足さずに続ける。
            case.look(*op, how, 'seed.txt')
            case.look(*op, how, 'seed.txt/below')
            case.look(*op, how, hidden, how, hidden_folder)
            case.look(*op, how, hidden, how, 'seed.txt')
            case.look(*op, how, hidden_folder + '/inner-%s' % SECRET)
        case.look(*op, '--under', 'folder-link', expect='symlink-parent')
        case.look(*op, '--path', 'real', expect='ok' if op[0] == 'files' else 'directory-selection')
        # 理由の順。先に頼まれた名前の誤りが勝つ。
        case.look(*op, '--path', 'real', '--path', 'dir/file', expect='symlink-parent' if op[0] == 'files' else 'directory-selection')
        case.look(*op, '--path', 'dir/file', '--path', 'real', expect='symlink-parent')
    case.look('diff', '--left', 'HEAD', '--right', 'index', '--path', 'real', expect='directory-selection')
    case.look('show', '--path', 'real', expect='directory-selection')
    steps = STEPS + ('scope',)
    case.look('status', '--path', hidden, '--under', hidden_folder, '--path', 'seed.txt', steps=steps, has=[quoted('seed.txt')], lacks=[quoted(hidden)])
    case.look('log', '--path', hidden, '--under', hidden_folder, steps=steps, has=['"redacted":true'], lacks=[quoted(hidden), quoted(hidden_folder)])


@condition('selection-errors', 'hidden-folder')
def _(case):
    # 除外に当たるフォルダを、commit どうしの比べ方で指す。
    case.basis()
    case.hide('secret-@/inner-@')
    case.record()
    case.take()
    folder = 'secret-%s' % SECRET
    case.look('diff', '--left', case.base, '--right', 'HEAD', '--path', folder, expect='directory-selection')
    case.look('diff', '--left', case.base, '--right', 'HEAD', '--under', folder, has=['"excluded_count":1'])
    case.look('show', '--path', folder, expect='directory-selection')
    case.look('show', '--under', folder)


# ---------------------------------------------------------------- git-answer

A, Z = '1' * 40, '0' * 40


def row_of(oid, name=b'x', mode='100644', stage='0', end=b'\0'):
    """`ls-files --stage` の 1 行。"""
    return ('%s %s %s\t' % (mode, oid, stage)).encode() + name + end


def tree_row(oid, name=b'x', mode='100644', kind='blob', end=b'\0'):
    """`ls-tree` の 1 行。"""
    return ('%s %s %s\t' % (mode, kind, oid)).encode() + name + end


def answer_repo(case):
    case.basis()
    case.put('x', 'one\n')
    case.put('folder/inner', 'x\n')
    case.record('one')
    case.put('x', 'two\n')
    case.record('two')
    case.put('x', 'three\n')
    case.take()
    return case.oid('x')


ODD_NAMES = (b'/abs', b'a//b', b'./a', b'a/../b', b'..', b'', b'a/', b'.', b'a\nb', b'\xff')


@condition('git-answer', 'index')
def _(case):
    x = answer_repo(case)

    def index(raw, expect, code=0): case.look('status', '--under', '.', plan=[reply('--stage', raw, code)], expect=expect)
    good = row_of(x)
    for raw in (b'\0', b'x\0', good.replace(b'\t', b' '), good.replace(b' 0\t', b'\t'), good.replace(b' 0\t', b' 0 0\t'),
                row_of(x[:-1]), row_of(x + '0'), row_of(x.upper().replace('0', 'A')), row_of('g' * 40)):
        index(raw, 'index-format')
    for stage, expect in (('x', 'value'), ('-1', 'ok'), ('+1', 'ok'), ('1_0', 'ok'), ('_1', 'value'), ('٣', 'value'), ('0x1', 'value'),
                          ('9' * 30, 'ok'), ('1' * 4301, 'value'), ('00', 'ok')):
        case.look('status', '--under', '.', plan=[reply('--stage', row_of(x, stage='\0').replace(b'\0\t', stage.encode() + b'\t'))], expect=expect)
    for name in ODD_NAMES: index(row_of(x, name), {b'a\nb': 'ok', b'\xff': 'ok|os:EILSEQ'}.get(name, 'path'))
    # 終わりの NUL が無い行は、無かったことになる。
    index(good + row_of(x, b'last', end=b''), 'ok')
    index(b'', 'ok')
    index(good, 'git-failed', 1)
    for mode, expect in (('100664', 'object-type'), ('100755', 'ok'), ('120000', 'ok'), ('160000', 'ok'), ('000000', 'object-type'), ('x', 'object-type')):
        index(row_of(x, mode=mode), expect)
    index(row_of(x, mode='\xff'.encode('latin-1').decode('latin-1')), 'object-type|unicode')
    case.look('status', '--under', '.', plan=[reply('--stage', row_of(x, mode='@').replace(b'@', b'\xff'))], expect='unicode')


@condition('git-answer', 'index-trees')
def _(case):
    x = answer_repo(case)
    folder, commit = case.oid('folder'), case.head_oid
    for name in (b'folder', b'folder/', b'folder//', b'other', b'other/'):
        for operation in (('status', '--under', '.'), ('files', '--under', '.', '--kind', 'all'), ('diff', '--under', '.')):
            case.look(*operation, plan=[reply('--stage', row_of(x) + row_of(folder, name, '040000'))], expect='ok|path')
    case.look('status', '--under', '.', plan=[reply('--stage', row_of(folder, b'folder', '040000', '2'))])
    case.look('status', '--under', '.', plan=[reply('--stage', row_of('2' * 40, b'folder', '040000'))], expect='git-failed')
    case.look('status', '--under', '.', plan=[reply('--stage', row_of(commit, b'folder', '040000'))])


@condition('git-answer', 'flags')
def _(case):
    answer_repo(case)
    for raw, expect in ((b'\0', 'index-format'), (b'H\0', 'index-format'), (b'H \0', 'index-format'), (b'Hxx\0', 'index-format'), (b'HH x\0', 'index-format'),
                        (b'H x', 'ok'), (b'', 'ok'), (b's x\0', 'ok'), (b'S x\0', 'ok'), (b'h x\0', 'ok'), (b'\xff x\0', 'ok'), (b'S folder/\0', 'ok'),
                        (b'h nothing/\0', 'ok'), (b'S ../bad\0', 'ok'), (b'H x\0S x\0', 'ok')):
        case.look('status', '--under', '.', plan=[reply('-v', raw)], expect=expect)


@condition('git-answer', 'tree')
def _(case):
    x = answer_repo(case)
    good = tree_row(x)
    for raw, expect in ((b'\0', 'tree-format'), (good.replace(b'\t', b' '), 'tree-format'), (good.replace(b' blob', b''), 'tree-format'),
                        (tree_row(x[:-1]), 'tree-format'), (tree_row('G' * 40), 'tree-format'), (good + tree_row(x, b'z', end=b''), 'ok'), (b'', 'ok'),
                        (tree_row(x, mode='040000', kind='tree'), 'object-type'), (tree_row(x, mode='7', kind='any'), 'object-type'),
                        *((tree_row(x, name), 'path' if name not in (b'a\nb', b'\xff') else 'ok') for name in ODD_NAMES)):
        case.look('show', '--under', '.', plan=[reply('ls-tree', raw, turn=2)], expect=expect)
    case.look('show', '--under', '.', plan=[reply('ls-tree', good, 128, turn=1)], expect='git-failed')
    case.look('show', '--under', '.', plan=[reply('ls-tree', tree_row(x, mode='@').replace(b'@', b'\xff'), turn=1)], expect='unicode')


@condition('git-answer', 'objects')
def _(case):
    answer_repo(case)

    def body(*plan, expect, op=('show', '--path', 'x', '--format', 'blob')): case.look(*op, plan=plan, expect=expect)
    for raw, expect in ((b'4\n', 'ok'), (b' 4 \n', 'ok'), (b'', 'object-size'), (b'-4\n', 'object-size'), (b'4x\n', 'object-size'), (b'\xd9\xa3', 'object-size'),
                        (b'5\n', 'object-size'), (b'04\n', 'ok'), (b'4\n4\n', 'object-size'),
                        (b'9' * 100, 'body-limit'), (b'1' * 128, 'body-limit'), (b'1073741824\n', 'object-size'),
                        (b'1073741825\n', 'body-limit')):
        body(reply('-s', raw), expect=expect)
    body(reply('blob', b'two'), expect='object-size')
    # 量の上限を超える子は、止められるまで終わらせない(自分で先に終わると、終了値が決まらない)。
    for size, count in ((3, 4), (0, 1), (4, 5)): body(reply('-s', b'%d\n' % size), row('blob', 1, 'hold', count), expect='output-limit')
    body(row('-s', 1, 'hold', 129), expect='output-limit')
    body(reply('blob', b'six\n'), expect='ok')
    body(reply('blob', b''), expect='object-size')
    body(reply('blob', b'two\n', 1), expect='git-failed')
    body(reply('-s', b'4\n', 1), expect='git-failed')
    body(row('blob', 1, 'kill', signal.SIGKILL), expect='git-failed')
    body(row('-s', 1, 'kill', signal.SIGTERM), expect='git-failed')
    body(row('ls-tree', 2, 'kill', signal.SIGKILL), expect='git-failed')


@condition('git-answer', 'patch')
def _(case):
    answer_repo(case)
    for raw, code, expect in ((b'any', 0, 'ok'), (b'any\xff', 1, 'ok'), (b'', 1, 'ok'), (b'any', 2, 'patch-failed'), (b'', 128, 'patch-failed')):
        case.look('diff', '--under', '.', '--format', 'patch', plan=[reply('--no-index', raw, code)], expect=expect)
    case.look('diff', '--under', '.', '--format', 'patch', plan=[row('--no-index', 1, 'kill', signal.SIGKILL)], expect='patch-failed')


@condition('git-answer', 'history')
def _(case):
    answer_repo(case)
    head, first = case.head_oid.encode(), case.head(case.head_oid + '~1').encode()
    head = case.head().encode()
    under, path = ('log', '--under', '.'), ('log', '--path', 'x')

    def one(op, word, raw, expect, turn=1, code=0): case.look(*op, plan=[reply(word, raw, code, turn)], expect=expect)
    for raw, expect in ((b'', 'ok'), (b'\n', 'history-format'), (head[:-1] + b'\n', 'history-format'), (head, 'ok'), (head + b'\r' + first, 'ok'),
                        (head + b'\r\n' + first + b'\n', 'ok'), (head + b'\x0b' + first, 'history-format'), (b'x' * 40 + b'\n', 'history-format'),
                        (head + b' \n', 'history-format')):
        one(under, 'rev-list', raw, expect)
        one(path, '--format=%H', raw, expect)
    for raw, expect in ((b'', 'history-format'), (first, 'history-format'), (head, 'ok'), (head + b' ' + first, 'ok'), (head + b' x', 'history-format'),
                        (head + b'\n' + first, 'ok'), (head + b' ' + first + b' ' + first, 'ok')):
        one(path, '--max-count=1', raw, expect)
    for raw, expect in ((b'', 'ok'), (b'x', 'history-format'), (b'x\0', 'ok'), (b'x\0y', 'history-format'), (b'other\0', 'ok'), (b'\0', 'ok')):
        one(path, 'diff-tree', raw, expect)
    for op, word in ((under, 'rev-list'), (path, '--format=%H'), (path, 'diff-tree'), (path, '--max-count=1'), (('log',), '--format=oneline')):
        one(op, word, b'', 'git-failed', code=3)
    one(('log',), '--format=oneline', b'\xff any', 'ok')


# ---------------------------------------------------------------- change

def altered(case, label, how, value='', *, target='a', word='-s', turn=2, op=('diff', '--under', 'NAME'), expect='source-changed', at='observe',
            link=False):
    """`NAME/a` を読み終えた後(`NAME/z` の `cat-file` のとき)に、`target` を変える観測。"""
    folder = label
    if link:
        case.link(folder + '/a', 'one')
        case.link(folder + '/z', 'one')
    else:
        case.put(folder + '/a', 'aaa\n')
        case.put(folder + '/z', 'zzz\n')
    case.hide(folder + '/hide-@')
    path = case.repo / folder / target
    case.will_change(path)
    row_ = altering(word, path, how, value, turn)
    if how == 'remade':
        # 同じ中身の別のファイルを、名前の変更で置く。
        swap = case.put(folder + '-swap', 'aaa\n')
        case.will_change(swap)
        row_ = altering(word, swap, 'rename', str(path), turn)
    case.changes.append(dict(operation=[item.replace('NAME', folder) for item in op], expect=expect, at=at if expect != 'ok' else None,
                             plan=[row_]))


@condition('change', 'read-files')
def _(case):
    case.basis()
    case.changes = []
    altered(case, 'body', 'write', 'new\n')
    altered(case, 'same-body', 'write', 'aaa\n')
    altered(case, 'mode', 'mode', '755')
    altered(case, 'gone', 'remove')
    altered(case, 'remade', 'remade')
    altered(case, 'link', 'link', 'two', link=True)
    altered(case, 'to-link', 'link', 'z')
    altered(case, 'status', 'write', 'new\n', op=('status', '--path', 'NAME/a', '--path', 'NAME/z'), word='blob')
    # まだ読んでいない名前を変える。
    altered(case, 'early-gone', 'remove', target='z', turn=1, expect='os:ENOENT')
    altered(case, 'early-closed', 'mode', '0', target='z', turn=1, expect='os:EACCES')
    altered(case, 'early-body', 'write', 'longer body\n', target='z', turn=1)
    altered(case, 'early-to-link', 'link', 'a', target='z', turn=1, expect='not-regular')
    altered(case, 'early-link', 'link', 'other', target='z', turn=1, link=True)
    altered(case, 'early-link-gone', 'remove', target='z', turn=1, link=True, expect='os:ENOENT')
    # 下のフォルダで増える・消える。
    altered(case, 'below-more', 'write', 'x', target='new', op=('diff', '--under', 'NAME', '--path', 'NAME/a'), expect='source-changed', at='reader-verify')
    altered(case, 'path-more', 'write', 'x', target='new', op=('diff', '--path', 'NAME/a', '--path', 'NAME/z'), expect='ok')
    altered(case, 'path-hidden-gone', 'remove', target='hide-' + SECRET, op=('diff', '--path', 'NAME/a', '--path', 'NAME/z'), expect='ok')
    altered(case, 'under-hidden-gone', 'remove', target='hide-' + SECRET, at='reader-verify')
    case.record('files')
    case.take()
    for change in case.changes: case.look(*change.pop('operation'), **change)


@condition('change', 'root')
def _(case):
    case.basis()
    case.put('a', 'a\n')
    case.put('sub/a', 'a\n')
    case.put('z', 'z\n')
    case.put('w', 'w\n')
    case.record('files')
    hidden = case.hide('hide-@')
    case.take()
    root = ('diff', '--under', '.')
    new, below = case.repo / 'new', case.repo / 'sub/new'
    case.will_change(new, below, hidden, case.repo / 'w', case.repo / 'sub/a')
    # 根の一覧の後に増えたファイルと、消えた除外のファイルは、最後の照合だけが見つける。
    case.look(*root, plan=[altering('-s', new, 'write', 'x')], expect='source-changed', at='reader-verify')
    case.look(*root, plan=[altering('-s', hidden, 'remove')], expect='source-changed', at='reader-verify')
    case.look(*root, plan=[altering('-s', below, 'write', 'x', 5)], expect='source-changed', at='observe')
    case.look(*root, plan=[altering('-s', case.repo / 'sub/a', 'remove', turn=5)], expect='source-changed|os:ENOENT', at='observe')
    case.look(*root, plan=[altering('blob', case.repo / 'w', 'remove', turn=5)], expect='source-changed', at='observe')
    case.look('files', '--under', '.', plan=[altering('ls-tree', new, 'remove')])


# ---------------------------------------------------------------- limits

@condition('limits', 'amounts')
def _(case):
    case.basis()
    case.put('same-1', 's' * 100)
    case.put('same-2', 's' * 100)
    case.put('other', 'o' * 100)
    case.put('folder/a', 'x')
    case.link('link', 'same-1')
    case.record('files')
    case.put('same-1', 't' * 90)
    case.put('other', 'p' * 90)
    case.take()
    twice = ('show', '--path', 'same-1', '--path', 'same-2')
    for body, expect in ((99, 'body-limit'), (100, 'body-limit'), (199, 'body-limit'), (200, 'ok')):
        # 同じ中身の 2 つ目は数えない。それでも、残りの量は先に確かめる。
        case.look(*twice, '--format', 'records', limits={'body': body}, expect=expect)
    for body, expect in ((0, 'body-limit'), (99, 'body-limit'), (100, 'body-limit'), (189, 'body-limit'), (190, 'ok')):
        case.look('diff', '--path', 'same-1', limits={'body': body}, expect=expect)
    for body, expect in ((5, 'body-limit'), (6, 'body-limit'), (11, 'body-limit'), (12, 'body-limit'), (18, 'ok')):
        case.look('status', '--path', 'link', limits={'body': body}, expect='ok|body-limit')
    for copy, expect in ((189, 'patch_copy-limit'), (190, 'ok')):
        case.look('diff', '--path', 'same-1', '--format', 'patch', limits={'patch_copy': copy}, expect=expect)
    for entries in range(0, 13): case.look('files', '--under', '.', '--kind', 'all', limits={'worktree_entries': entries}, expect='ok|worktree_entries-limit')
    # Git の答えの合計の上限。どの呼び出しで超えても止まる。超える子は、止められるまで終わらせない。
    whole = ('status', '--under', '.')
    case.look(*whole, limits={'git_output': 5000})
    case.look(*whole, limits={'git_output': 0}, plan=[row('version', 0, 'hold', 1)], expect='git_output-limit')
    for word in ('--batch-check=%(objectname) %(objecttype)', '--stage', '-v', 'ls-tree', '-s', 'blob'):
        case.look(*whole, limits={'git_output': 5000}, plan=[row(word, 1, 'hold', 5001)], expect='git_output-limit')
    for size in (0, 1, 100, 5000):
        case.look('status', '--path', 'same-1', limits={'json': size}, steps=('state', 'load', 'observe', 'response'), expect='ok|json-limit')
    case.look('diff', '--under', '.', '--format', 'patch', steps=(*STEPS, 'response'))


def sweep_repo(case):
    case.basis()
    case.put('x', 'x\n')
    case.hide('hide-@')
    case.record()
    case.take()


@condition('limits', 'sweep-observe')
def _(case):
    # Git を起動できない所まで。最後の行だけが、期限でない失敗になる。
    sweep_repo(case)
    case.look('status', '--under', '.', before=[{'op': 'git-path', 'path': hexed(case.dir / 'bin/missing')}], sweep=(100, 20000))


@condition('limits', 'sweep-matcher')
def _(case):
    sweep_repo(case)
    lost = {'op': 'grep-path', 'path': hexed(case.dir / 'bin/missing')}
    case.look('status', '--under', '.', steps=('state', 'load', 'matcher'), before=[lost], sweep=(100, 20000))


@condition('limits', 'held')
def _(case):
    stash(case, count=1)
    case.put('x', 'x\n')
    case.record()
    case.put('x', 'y\n')
    case.take()
    for word, operation in (('--stage', ('status', '--under', '.')), ('blob', ('status', '--under', '.')), ('--no-index', ('diff', '--under', '.', '--format', 'patch')),
                            ('diff-tree', ('log', '--path', 'x')), ('reflog', ('stashes',))):
        case.look(*operation, plan=[row(word, 1, 'hold')], seconds=4.0, expect='time-limit')
        case.look(*operation, plan=[row(word, 1, 'signal', signal.SIGTERM)], expect='interrupted')
    case.look('status', '--under', '.', plan=[row('--stage', 1, 'signal', signal.SIGINT)], expect='interrupted')
    case.look('status', '--under', '.', plan=[row('--stage', 1, 'signal', signal.SIGHUP)], expect='interrupted')


# ---------------------------------------------------------------- config

HOOKS = ('post-index-change', 'reference-transaction', 'post-checkout', 'pre-commit', 'fsmonitor-watchman')


def trap_script(case, name, output=''):
    """起動されると、印のファイルを置くスクリプト。"""
    path = case.dir / 'traps' / name
    path.parent.mkdir(exist_ok=True)
    path.write_text('#!/bin/sh\n: > %s/fired-%s\n%s\n' % (case.dir / 'marks', name, output))
    path.chmod(0o755)
    return str(path)


def trap_settings(case, tag):
    """外から何かを起動させる設定の全部。"""
    def script(name, output=''): return trap_script(case, '%s-%s' % (tag, name), output)
    more = case.dir / 'traps' / (tag + '-more')
    rows = [('diff.external', script('external')), ('diff.trap.command', script('driver')), ('diff.trap.textconv', script('textconv', 'cat "$1"')),
            ('filter.trap.clean', script('clean', 'cat')), ('filter.trap.smudge', script('smudge', 'cat')), ('filter.trap.required', 'true'),
            ('filter.process.process', script('process')), ('core.fsmonitor', script('fsmonitor')), ('core.pager', script('pager', 'cat')),
            ('pager.log', script('pager-log', 'cat')), ('gpg.program', script('gpg')), ('log.showSignature', 'true'), ('core.editor', script('editor')),
            ('core.sshCommand', script('ssh')), ('credential.helper', '!' + script('credential')), ('include.path', str(more))]
    hooks = case.dir / 'traps' / (tag + '-hooks')
    hooks.mkdir()
    for name in HOOKS: shutil.copy2(script('hook-' + name), hooks / name)
    rows.append(('core.hooksPath', str(hooks)))
    more.write_text('[diff "trap"]\n\tcachetextconv = true\n[core]\n\tattributesFile = %s\n' % (case.dir / 'traps' / (tag + '-attributes')))
    (case.dir / 'traps' / (tag + '-attributes')).write_text('*.txt diff=trap filter=trap\n')
    return rows


def config_repo(case, trapped):
    case.basis()
    (case.dir / 'marks').mkdir()
    case.put('one.txt', 'one\n')
    case.put('two.txt', 'two\n')
    case.put('plain', 'plain\n')
    case.put('.gitattributes', '*.txt diff=trap filter=trap\nplain filter=process\n')
    case.record('files')
    case.put('one.txt', 'changed\n')
    case.put('plain', 'changed\n')
    case.put('new.txt', 'new\n')
    if trapped:
        for name, value in trap_settings(case, 'repo'): case.run_git('config', '--file', str(case.repo / '.git/config'), name, value)
        for name in HOOKS: shutil.copy2(trap_script(case, 'repo-default-hook-' + name), case.repo / '.git/hooks' / name)
        (case.repo / '.git/info').mkdir(exist_ok=True)
        (case.repo / '.git/info/attributes').write_text('new.txt diff=trap filter=trap\n')
        for name, value in trap_settings(case, 'user'): case.run_git('config', '--file', str(case.dir / 'home/.gitconfig'), name, value)
        env = trap_settings(case, 'env')
        case.env = {'HOME': str(case.dir / 'home'), 'GIT_CONFIG_GLOBAL': str(case.dir / 'home/.gitconfig'), 'GIT_CONFIG_COUNT': str(len(env)),
                    'GIT_EXTERNAL_DIFF': trap_script(case, 'env-external-diff'), 'GIT_PAGER': trap_script(case, 'env-pager', 'cat'),
                    'PAGER': trap_script(case, 'env-pager-2', 'cat'), 'GIT_SSH_COMMAND': trap_script(case, 'env-ssh-2'),
                    'GIT_ASKPASS': trap_script(case, 'env-askpass'), 'GIT_EDITOR': trap_script(case, 'env-editor-2'),
                    'GIT_TRACE': str(case.dir / 'marks/fired-trace'), 'GIT_TRACE2_EVENT': str(case.dir / 'marks/fired-trace2')}
        for n, (name, value) in enumerate(env): case.env.update({'GIT_CONFIG_KEY_%d' % n: name, 'GIT_CONFIG_VALUE_%d' % n: value})
    case.take()
    # 本物の take が動かした分の印を消す。観測の前の印は 0 件から始める。
    case.then(lambda: [(case.dir / 'marks' / name).unlink() for name in marks(case)])
    for operation in CONFIG_LOOKS: case.look(*operation)


CONFIG_LOOKS = (('status', '--under', '.'), ('files', '--under', '.', '--kind', 'all'), ('diff', '--under', '.', '--format', 'patch'),
                ('diff', '--left', 'HEAD', '--right', 'index', '--under', '.'), ('show', '--under', '.', '--format', 'patch'),
                ('show', '--path', 'one.txt', '--format', 'blob'), ('log', '--format', 'fuller'), ('log', '--path', 'one.txt'), ('refs',), ('stashes',))
# ふつうの Git で動くことを先に確かめる仕掛けの名前の一部。
FIRING = ('external', 'textconv', 'clean', 'fsmonitor', 'pager', 'hook-', 'process')


def marks(case): return sorted(os.listdir(case.dir / 'marks'))


def fire(case):
    """ふつうの Git で、仕掛けが動くことを確かめ、印を消す。"""
    found = set()
    for env in ({'HOME': str(case.dir / 'home')}, case.env):
        for args in (('status',), ('diff',), ('diff', '--no-ext-diff', '--textconv'), ('-p', 'log', '-1'), ('add', '--renormalize', '--dry-run', '.'),
                     ('update-index', '--refresh'), ('update-ref', 'refs/other/fire', 'HEAD'), ('update-ref', '-d', 'refs/other/fire'),
                     ('hash-object', '--path', 'one.txt', 'one.txt'), ('hash-object', '--path', 'plain', 'plain')):
            # pager は、標準出力が端末のときだけ動く。
            master, slave = os.openpty()
            try:
                subprocess.run([case.tools.git, *args], cwd=str(case.repo), env=dict(env, PATH=os.environ.get('PATH', os.defpath), TERM='xterm'),
                               stdin=subprocess.DEVNULL, stdout=slave, stderr=subprocess.DEVNULL, timeout=base.COMMAND_TIMEOUT)
            finally:
                os.close(slave)
                os.close(master)
            found |= set(marks(case))
            for name in marks(case): (case.dir / 'marks' / name).unlink()
    missing = [part for part in FIRING if not any(part in name for name in found)]
    if missing: raise CheckError('ふつうの Git で動かない仕掛けがある: %s(動いた物: %s)' % (missing, sorted(found)))


@condition('config', 'trapped')
def _(case):
    # 索引と参照を触る確かめは、別の同じ repo で行う。
    probe = ViewCase(case.tools, 'config', 'probe', lambda one: config_repo(one, True))
    probe.compile = lambda: None
    clean = ViewCase(case.tools, 'config', 'clean', lambda one: config_repo(one, False))
    try:
        probe.prepare(int(case.dir.name[1:]) + 400)
        fire(probe)
        clean.prepare(int(case.dir.name[1:]) + 401)
        given, problems = run_side(clean, 'native', base.snapshot(sources(clean), times=True))
        if problems: raise CheckError('仕掛けの無い repo の観測が失敗した: %s' % problems)
    finally:
        for one in (probe, clean):
            if one.dir is not None: base.remove_tree(one.dir)
    config_repo(case, True)
    case.enter(lambda: case.run_args(case.ready[2]), env=case.env)

    def extra(value):
        out = ['仕掛けが動いた: %s' % marks(case)] if marks(case) else []
        for n, pair in enumerate(zip(given['views'], value['views'])):
            old, new = (one['ops'][4] for one in pair)
            if old != new: out.append('仕掛けの無い repo と応答が違う: %d 番目' % n)
        return out
    case.extra_problems = extra


@condition('config', 'missing-object')
def _(case):
    # 欠けた object を、設定のコマンドで取りに行かせない。
    case.basis()
    (case.dir / 'marks').mkdir()
    case.put('x', 'x\n')
    case.record()
    case.take()
    x = case.oid('x')

    def lose():
        (case.repo / '.git/objects' / x[:2] / x[2:]).unlink()
        for name, value in (('remote.origin.url', str(case.work / 'nowhere')), ('remote.origin.promisor', 'true'), ('remote.origin.partialclonefilter', 'blob:none'),
                            ('remote.origin.uploadpack', trap_script(case, 'uploadpack')), ('extensions.partialClone', 'origin'),
                            ('core.repositoryformatversion', '1')):
            case.run_git('config', '--file', str(case.repo / '.git/config'), name, value)
        (case.work / 'nowhere').mkdir()
        case.run_git('init', '-q', '--bare', str(case.work / 'nowhere'), cwd=case.work)
        subprocess.run([case.tools.git, 'cat-file', '-p', x], cwd=str(case.repo), env={'PATH': os.environ.get('PATH', os.defpath)}, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=base.COMMAND_TIMEOUT)
        if marks(case) != ['fired-uploadpack']: raise CheckError('欠けた object を取りに行く仕掛けが動かない: %s' % marks(case))
        (case.dir / 'marks/fired-uploadpack').unlink()
    case.then(lose)
    case.look('status', '--path', 'x', expect='git-failed')
    case.look('show', '--path', 'x', '--format', 'blob', expect='git-failed')
    case.extra_problems = lambda value: ['仕掛けが動いた: %s' % marks(case)] if marks(case) else []


# ---------------------------------------------------------------- stale

def stale_repo(case):
    case.basis()
    case.put('x', 'x\n')
    case.record()
    case.run_git('branch', 'side', case.base)
    case.put('x', 'y\n')
    case.take()


STATUS = ('status', '--under', '.')
SIDE_DIFF = ('diff', '--left', 'refs/heads/side', '--right', 'worktree', '--under', '.')


@condition('stale', 'given-plan')
def _(case):
    # 計画そのものの誤り。Git を 1 回も起動せずに止まる。
    stale_repo(case)
    case.commands = 'none'

    def sha(plan): return Plan(plan.path, 'f' * 64)
    case.look(*STATUS, given=sha, expect='plan-binding')
    case.look(*STATUS, given=lambda plan: case.plain(), expect='plan-unprepared')
    case.look(*STATUS, given=lambda plan: Plan(case.plans / 'missing.json', plan.sha), expect='plan-binding')
    for path, value in ((('prepared_request', 'operation'), 1), (('prepared_request', 'operation'), 'other'), (('prepared_request', 'options', 'untracked'), 1),
                        (('prepared_request', 'options', 'path_b64'), 'x'), (('prepared_request', 'options', 'under_b64'), []),
                        (('prepared_request', 'resolved_revisions'), []), (('prepared_request',), []), (('version',), 2)):
        case.look(*STATUS, change=setting(value, *path), expect='schema|scope')
    case.look(*STATUS, change=removing('prepared_request', 'options'), expect='schema')


for _label, _operation, _expect, _act in (
        ('head', STATUS, 'preparation-stale', lambda case: case.record('next')),
        ('branch', SIDE_DIFF, 'preparation-stale', lambda case: case.run_git('update-ref', 'refs/heads/side', case.head_oid + '~1')),
        ('branch-gone', SIDE_DIFF, 'revision-unavailable', lambda case: case.run_git('update-ref', '-d', 'refs/heads/side')),
        ('profile', STATUS, 'preparation-stale', lambda case: case.profile(profile_text('hide-*'))),
        ('profile-remade', STATUS, 'preparation-stale', lambda case: plans.rewritten(case.repo / '.claude/project-profile.yml'))):
    @condition('stale', _label)
    def _(case, operation=_operation, expect=_expect, act=_act):
        stale_repo(case)
        # 観測の Git も、選んだファイルの本文の読み取りも、起きる前に止まる。
        case.commands, case.trace, case.unopened = 'check', True, [case.repo / 'x']
        case.then(lambda: act(case))
        case.look(*operation, expect=expect)


for _label, _operation in (('current-head', STATUS), ('current-branch', SIDE_DIFF)):
    @condition('stale', _label)
    def _(case, operation=_operation):
        # 上の検査の対照。古くない計画では、同じファイルの本文を開く。
        stale_repo(case)
        case.trace, case.opens = True, [case.repo / 'x']
        case.look(*operation, has=[quoted('x')])


@condition('stale', 'index')
def _(case):
    # 索引だけの変化は、古い計画と見ない。
    stale_repo(case)
    case.then(lambda: (case.put('new', 'x\n'), case.run_git('add', 'new', 'x')))
    case.look(*STATUS, has=['"added"', quoted('new')])


@condition('stale', 'rewritten-request')
def _(case):
    # 操作を書き換えた計画。決めた操作のやり直しと、確かめの記録のどちらかで止まる。
    stale_repo(case)
    case.commands = 'check'
    parent = case.head(case.head_oid + '^')
    case.look('show', '--under', '.', change=setting(None, 'prepared_request', 'resolved_revisions', 'parent'), expect='preparation-stale')
    case.look('show', '--under', '.', change=setting(case.head(), 'prepared_request', 'resolved_revisions', 'parent'), expect='preparation-stale')
    # 指紋の照合を通った後の、やり直しの回だけ、違う答えを返す。
    case.look('show', '--under', '.', plan=[reply('--verify', parent.encode() + b'\n', turn=2)], expect='preparation-stale')
    case.look('show', '--under', '.', plan=[reply('--parents', case.head().encode() + b'\n')], expect='preparation-stale')


# ---------------------------------------------------------------- entry

def entry_repo(case, *options):
    case.basis(*options)
    case.put('x', 'one\n')
    case.put('folder/inner', 'x\n')
    case.hide('hide-@')
    case.put('big', bytes(range(256)) * 1200)
    case.record()
    case.run_git('stash', 'list')
    case.put('x', 'two\n')
    case.take()


SEVEN = (('status', '--under', '.', '--path', 'hide-' + SECRET), ('files', '--under', '.', '--kind', 'all'), ('diff', '--under', '.', '--format', 'patch'),
         ('show', '--under', '.', '--format', 'records'), ('log', '--path', 'x'), ('refs',), ('stashes',))


@condition('entry', 'commands')
def _(case):
    entry_repo(case)
    out = case.out / 'made.json'
    case.enter(lambda: case.plan_args(out=out), reason='plan-created')
    case.enter(lambda: case.plan_args('--exclude-root', 'management', '--exclude', '^only$', '--exclude-glob', 'more-*', out=out), reason='plan-created')
    for operation in SEVEN:
        case.enter(lambda operation=operation: case.extend_args(case.plain(), *operation, out=out), reason='plan-extended')
        plan = case.want(*operation)
        case.enter(lambda plan=plan: case.run_args(plan()))
    # 同じ場所にもう在れば、作らない。
    case.enter(lambda: case.plan_args(out=case.plain().path), code=2, reason='out-exists')


@condition('entry', 'child')
def _(case):
    case.parent_and_child(child=listed('own-*'), base=profile_text('up-*'))
    out = case.out / 'made.json'
    parent = case.first()
    case.enter(lambda: case.begin_args('--carry-plan', str(parent.path), parent.sha, out=out), reason='plan-created')
    both = case.make(case.begin_args('--carry-plan', str(parent.path), parent.sha, out=case.plans / 'both.json'), 'prepare', 'matcher', 'publish')
    case.starts[1] = both
    plan = case.want('status', '--under', '.', context=1)
    case.enter(lambda: case.run_args(plan(), 1))
    case.enter(lambda: case.begin_args(context=0, out=out), code=2, reason='context-start')
    case.enter(lambda: case.run_args(plan(), 0), code=None, reason=None)


@condition('entry', 'arguments')
def _(case):
    entry_repo(case)
    out = case.out / 'made.json'
    plan = case.want('refs')
    case.enter(['--help'], reason=None)
    for argv in (['--help', 'more'], ['--help', '--help'], ['-h'], [], [''], ['other'], ['run'], ['plan', '--help'], ['run', '--help']):
        case.enter(argv, code=2, reason='arguments')

    def run(*more, drop=0): return lambda: [*case.run_args(plan())[:len(case.run_args(plan())) - drop], *more]
    for argv in (run('--more', 'x'), run('x'), run(drop=1), run(drop=2)): case.enter(argv, code=2, reason='arguments')
    case.enter(run('--plan', 'x'), code=2, reason='duplicate-argument')
    case.enter(run('x' * 64, drop=1), code=2, reason='hash')
    case.enter(run('', '--plan-sha256', 'f' * 64, drop=3), code=2, reason='path')
    case.enter(run(b'\xff', '--plan-sha256', 'f' * 64, drop=3), code=None, reason=None)
    for operation, reason in ((('status',), 'scope'), (('status', '--path', '/x'), 'path'), (('status', '--path', '../x'), 'path'), (('log', '--limit', '0'), 'limit'),
                              (('diff', '--under', '.', '--context', '101'), 'context'), (('diff', '--under', '.', '--left', 'index', '--right', 'index'), 'endpoints'),
                              (('show', '--under', '.', '--format', 'blob'), 'blob-scope'), (('log', '--to', 'main'), 'revision'),
                              (('log', '--format', WRONG), 'arguments'), ((WRONG,), 'arguments'), (('log', '--limit', WRONG), 'arguments')):
        case.enter(lambda operation=operation: case.extend_args(case.plain(), *operation, out=out), code=2, reason=reason)
    case.enter(lambda: case.extend_args(case.plain(), 'log', '--to', 'refs/heads/' + WRONG, out=out), code=None, reason=None)
    case.enter(lambda: case.plan_args('--exclude-root', 'context', '--exclude', '(' + WRONG, out=out), code=2, reason='expression')
    case.enter(lambda: case.plan_args(out=case.state / 'inside.json'), code=None, reason=None)
    case.enter(lambda: case.plan_args(out=case.repo / 'inside.json'), code=None, reason=None)


NUL = 'a\0b'


@condition('entry', 'nul-plans')
def _(case):
    # NUL を含む計画は、どこに在っても、決まった理由の失敗になる。
    entry_repo(case)
    plan = case.want(*SEVEN[0])
    changes = (setting([b64(NUL)], 'prepared_request', 'options', 'path_b64'), setting([NUL], 'prepared_request', 'options', 'path_b64'),
               setting([b64(NUL)], 'prepared_request', 'options', 'under_b64'), setting([NUL], 'policies', 0, 'globs'), setting([NUL], 'policies', 0, 'eres'),
               setting(b64(NUL), 'policies', 0, 'root_prefix_b64'), setting(NUL, 'prepared_request', 'operation'), setting(NUL, 'prepared_request', 'resolved_revisions', 'head'),
               lambda value: b'\0' + plans.dumped(value), lambda value: plans.dumped(value) + b'\0')
    for n, change in enumerate(changes):
        case.enter(lambda n=n, change=change: case.run_args(case.variant(plan(), change, 'nul-%d' % n)), code=None, reason=None)


@condition('entry', 'nul-answers')
def _(case):
    entry_repo(case)
    plan, x = case.want('status', '--under', '.'), case.oid('x')
    case.enter(lambda: case.run_args(plan()), code=20, reason='io', plan=[reply('--stage', row_of(x, stage='x'))])
    case.then(lambda: (case.repo / '.git/objects/info/alternates').write_bytes(b'/nowhere\0/more\n'))
    case.enter(lambda: case.run_args(plan()), code=20, reason='io')


@condition('entry', 'records')
def _(case):
    # 保護記録の誤り。
    entry_repo(case)
    plan = case.want('refs')

    def run(name, value):
        def argv():
            args = case.run_args(plan())
            args[args.index(name) + 1] = value() if callable(value) else value
            return args
        return argv
    for name, value in (('--manifest-sha256', 'f' * 64), ('--snapshot-sha256', 'f' * 64), ('--state', lambda: case.work), ('--state', lambda: case.keep / 'missing'),
                        ('--cwd', lambda: case.work), ('--cwd', lambda: case.repo / 'missing'), ('--context-id', '1'), ('--context-id', '9' * 30),
                        ('--context-id', '-1'), ('--state', 'relative'), ('--plan-sha256', 'f' * 64), ('--plan', lambda: case.plans / 'missing.json'),
                        ('--plan', lambda: case.plans)):
        case.enter(run(name, value), code=None, reason=None)
    # ほかの利用者(root)が持つファイルは、確認用の値が合っていても、計画として読まない。
    foreign = Path('/etc/passwd')
    case.enter(lambda: case.run_args(Plan(foreign, hashlib.sha256(foreign.read_bytes()).hexdigest())), code=22, reason='plan-binding')


@condition('entry', 'failures')
def _(case):
    entry_repo(case)
    os.mkfifo(case.repo / 'pipe')
    case.link('to-folder', 'folder')
    for operation, code, reason in ((('status', '--path', 'pipe'), 23, 'special-file'), (('status', '--path', 'folder'), 23, 'directory-selection'),
                                    (('files', '--path', 'to-folder/inner'), 23, 'symlink-parent'),
                                    (('show', '--path', 'hide-' + SECRET, '--format', 'blob'), 23, 'excluded-selection'),
                                    (('show', '--path', 'nowhere', '--format', 'blob'), 23, 'path-unavailable')):
        plan = case.want(*operation)
        case.enter(lambda plan=plan: case.run_args(plan()), code=code, reason=reason)
    plan = case.want('status', '--path', 'x')
    for rows, code, reason in (([reply('--stage', b'x\0')], 23, 'index-format'), ([reply('-s', b'')], 23, 'object-size'), ([reply('blob', b'')], 23, 'object-size'),
                               ([row('blob', 1, 'kill', signal.SIGKILL)], None, 'git-failed'), ([row('blob', 1, 'signal', signal.SIGTERM)], 20, ''),
                               ([row('blob', 1, 'signal', signal.SIGINT)], 20, ''), ([row('blob', 1, 'signal', signal.SIGHUP)], 20, ''),
                               ([row('--stage', 1, 'trap')], 20, None), ([row('--stage', 1, 'trap'), reply('-s', b'')], 20, None)):
        case.enter(lambda: case.run_args(plan()), code=code, reason=reason, plan=rows)


@condition('entry', 'changed-record')
def _(case):
    # 読み終えた保護記録のファイルが、最後の Git のときに変わる。何も出さずに失敗する。
    entry_repo(case)
    manifest = case.state / 'manifest.tsv'
    case.will_change(manifest)
    for operation, word, turn in ((('files', '--under', '.', '--kind', 'all'), 'ls-tree', 1), (('log',), '--format=oneline', 1),
                                  (('show', '--path', 'x', '--format', 'blob'), 'blob', 1)):
        plan = case.want(*operation)
        case.enter(lambda plan=plan: case.run_args(plan()), code=20, reason='source-changed', plan=[altering(word, manifest, 'write', 'other\n', turn)])
        case.enter(lambda plan=plan: case.run_args(plan()), code=20, reason='source-changed', plan=[altering(word, manifest, 'mode', '600', turn)])
        case.enter(lambda plan=plan: case.run_args(plan()), code=20, reason='io', plan=[altering(word, manifest, 'remove', turn=turn)])


@condition('entry', 'tools')
def _(case):
    entry_repo(case)
    plan, out = case.want('refs'), case.out / 'made.json'
    other = case.dir / 'traps/bsd-grep'
    other.parent.mkdir()
    other.write_text('#!/bin/sh\ncase "$*" in *--version*) echo "grep (BSD grep, GNU compatible) 2.6.0-FreeBSD";; esac\nexit 0\n')
    other.chmod(0o755)
    broken = case.dir / 'traps/broken'
    broken.write_text('#!/bin/sh\nexit 2\n')
    broken.chmod(0o755)
    plain = case.dir / 'traps/plain'
    plain.write_text('')
    for tools in ({'git': None}, {'grep': None}, {'git': None, 'grep': None}, {'grep': other}, {'grep': broken}, {'git': broken}, {'grep': plain}, {'git': plain},
                  {'git': case.dir / 'traps'}):
        case.enter(lambda: case.run_args(plan()), code=None, reason=None, tools=tools)
        case.enter(lambda: case.plan_args(out=out), code=None, reason=None, tools=tools)
        case.enter(['--help'], reason=None, tools=tools)
    # PATH が無い・空・相対のフォルダ。無いときは決まった場所を探すので、終わり方は、機械に在る道具で決まる。
    for path, code in ((None, -1), ('', None), ('path', 0), (':', None), ('/nowhere', 20)):
        case.enter(lambda: case.run_args(plan()), code=code, reason=None, env={'PATH': path})
    # 一時フォルダの置き場。
    for tmp in ('/nowhere', str(case.repo), 'tmp'): case.enter(lambda: case.run_args(plan()), env={'TMPDIR': tmp})


def guard_places(case, **roots):
    """一時フォルダの置き場に、守る場所と、それを指すリンクと、外の場所を渡す。

    守る場所を渡すと、次の候補の /tmp に作る。作ってから消した物も、Git の記録と strace の `mkdir` で見つける。
    """
    plan, links, outer = case.want('refs'), case.dir / 'links', case.dir / 'outer'
    links.mkdir()
    outer.mkdir(mode=0o700)
    case.roots = sorted({os.path.realpath(root) for root in roots.values()})
    elsewhere = os.path.realpath('/tmp')
    for name, root in roots.items():
        (links / name).symlink_to(root, target_is_directory=True)
        for place in (root, links / name): case.enter(lambda: case.run_args(plan()), env={'TMPDIR': str(place)}, lands=elsewhere)
    (links / 'outer').symlink_to(outer, target_is_directory=True)
    for place in (outer, links / 'outer'): case.enter(lambda: case.run_args(plan()), env={'TMPDIR': str(place)}, lands=os.path.realpath(outer))
    # 守る場所を中に持つフォルダは、守る場所ではない。
    case.enter(lambda: case.run_args(plan()), env={'TMPDIR': str(case.dir)}, lands=os.path.realpath(case.dir))


@condition('entry', 'places')
def _(case):
    entry_repo(case)
    guard_places(case, repo=case.repo, inner=case.repo / 'folder', state=case.state, common=case.repo / '.git')


def linked_repo(case):
    case.basis()
    case.target = case.work / 'linked'
    case.run_git('worktree', 'add', '-q', '-b', 'linked', str(case.target))


@condition('entry', 'places-linked')
def _(case):
    linked_repo(case)
    case.take()
    guard_places(case, repo=case.target, state=case.state, gitdir=case.repo / '.git/worktrees/linked', common=case.repo / '.git')


@condition('entry', 'places-gitdir')
def _(case):
    # gitdir が common の外に在る linked worktree。gitdir だけを守る場所に入れ忘れても見つかる形にする。
    linked_repo(case)
    gitdir = case.work / 'gitdir'
    (case.repo / '.git/worktrees/linked').rename(gitdir)
    (gitdir / 'commondir').write_text('%s\n' % (case.repo / '.git'))
    (case.target / '.git').write_text('gitdir: %s\n' % gitdir)
    case.take()
    guard_places(case, repo=case.target, state=case.state, gitdir=gitdir, common=case.repo / '.git')


@condition('entry', 'sinks')
def _(case):
    entry_repo(case)
    plan, small = case.want('show', '--path', 'big', '--format', 'blob'), case.want('refs')
    for one in (plan, small): case.enter(lambda one=one: case.run_args(one()), code=20, reason=None, sink='closed')
    case.enter(['--help'], code=20, reason=None, sink='closed')
    case.enter(lambda: case.run_args(plan()), sink='slow')
    case.enter(lambda: case.run_args(plan()), code=20, reason=None, sink='signal')


@condition('entry', 'full')
def _(case):
    entry_repo(case)
    plan, small = case.want('show', '--path', 'big', '--format', 'blob'), case.want('refs')
    for one in (plan, small): case.enter(lambda one=one: case.run_args(one()), code=20, reason=None, sink='full')
    case.enter(['--help'], code=20, reason=None, sink='full')


@condition('entry', 'locales')
def _(case):
    entry_repo(case)
    case.put('日本', 'x\n')
    plan, out = case.want('status', '--path', '日本', '--path', 'x'), case.out / 'made.json'
    for env in ({'LC_ALL': 'C'}, {'LC_ALL': 'POSIX'}, {'LANG': 'C'}, {'LC_ALL': 'C.UTF-8'}, {'LC_ALL': 'C', 'PYTHONCOERCECLOCALE': '0'}, {'LC_ALL': 'nowhere'}):
        case.enter(lambda: case.run_args(plan()), env=env)
        case.enter(lambda: case.extend_args(case.plain(), 'status', '--path', '日本', '--under', '.', out=out), reason='plan-extended', env=env)
        case.enter(['--help'], reason=None, env=env)
        case.enter(['日本'], code=2, reason='arguments', env=env)


@condition('entry', 'bytes')
def _(case):
    # UTF-8 でない名前(APFS では作れない)。
    entry_repo(case)
    case.put(b'bad-\xff', 'x\n')
    case.put(b'dir-\xfe/\xff', 'x\n')
    out = case.out / 'made.json'
    for operation in (('status', '--path', b'bad-\xff'), ('files', '--under', b'dir-\xfe', '--kind', 'all'), ('status', '--under', '.')):
        plan = case.want(*operation)
        for env in ({}, {'LC_ALL': 'C'}):
            case.enter(lambda plan=plan: case.run_args(plan()), env=env)
            case.enter(lambda operation=operation: case.extend_args(case.plain(), *operation, out=out), reason='plan-extended', env=env)


# ---------------------------------------------------------------- legacy-tests

# Rust へ替えられないテストの閉じた一覧(Rust を 1 回も起動しないか、同梱の部品を引数に取る別の起動を持つ)と、代わりに確かめる所。
REPLACED = {
    'test_diagnostic_contract.DiagnosticCallerContractTests.test_another_session_has_stop_and_human_held_plan_not_discovery_trust': '文書だけを見るテスト。起動する物が無い',
    'test_diagnostic_contract.DiagnosticCallerContractTests.test_changed_settings_use_separate_diagnostic_without_bypassing_resume': '文書だけを見るテスト。起動する物が無い',
    'test_diagnostic_contract.DiagnosticCallerContractTests.test_new_plan_is_kept_on_run_failure_and_unknown_extension_stops': '文書だけを見るテスト。起動する物が無い',
    'test_diagnostic_contract.DiagnosticCallerContractTests.test_plan_failure_keeps_evidence_and_is_excluded_from_normal_cleanup': '文書だけを見るテスト。起動する物が無い',
    'test_diagnostic_contract.DiagnosticCallerContractTests.test_public_plan_and_option_keys_match_fixed_cli_schema': 'R4D-4 の組 args・options(引数と操作の指定の表)',
    'test_diagnostic_contract.DiagnosticCallerContractTests.test_runtime_and_output_contract_preserve_normal_and_failure_paths': '文書だけを見るテスト。起動する物が無い',
    'test_diagnostic_contract.DiagnosticCallerContractTests.test_schema_and_each_variant_are_public_not_only_names': '文書だけを見るテスト。起動する物が無い',
    'test_diagnostic_contract.DiagnosticCallerContractTests.test_start_is_held_before_branch_and_base_is_not_replaced': '文書だけを見るテスト。起動する物が無い',
    'test_diagnostic_contract.DiagnosticCallerContractTests.test_take_plan_carry_parent_report_then_external_launch': '文書だけを見るテスト。起動する物が無い',
    'test_diagnostic_contract.DiagnosticCallerContractTests.test_the_two_tools_are_started_through_the_common_entry': '文書だけを見るテスト。起動する物が無い',
    'test_diagnostic_contract.DiagnosticCallerContractTests.test_usual_builtin_five_operations_do_not_require_new_plan': '文書だけを見るテスト。起動する物が無い',
    'test_diagnostic_input_boundaries.DiagnosticInputBoundaries.test_head_and_selected_ref_stale_fail_before_worktree_body_open': '組 stale の head・branch(選んだファイルの本文を、strace と atime で見る。対照は current-head・current-branch)',
    'test_diagnostic_io_boundaries.DiagnosticIOBoundaries.test_v01_missing_runtime_apis_git_and_grep_stop_before_observation': '組 entry の tools(git と grep が無い・GNU でない grep)。Python の機能の欠けは、Rust には無い',
    'test_diagnostic_io_boundaries.DiagnosticIOBoundaries.test_v01_missing_sibling_helper_is_runtime_failure_without_traceback': 'Rust の版は 1 本の実行物で、同梱の部品の欠けが起きない',
    'test_diagnostic_io_boundaries.DiagnosticIOBoundaries.test_v01_runtime_output_and_other_helper_load_failures_stop_without_fallback': 'Rust の版は 1 本の実行物で、同梱の部品の欠けが起きない',
    'test_diagnostic_io_boundaries.DiagnosticIOBoundaries.test_v03_publish_failures_keep_stdout_empty_and_originals_unchanged': 'R4D-4 の組 publish(書き込みの誤り)と、`plan.rs` の単体検査(0 バイトの書き込み・fsync・読み直しの不一致)',
    'test_diagnostic_io_boundaries.DiagnosticIOBoundaries.test_v12_files_never_opens_selected_body_and_status_control_does': '組 files の special(読めないファイルと、本文の上限 1 で files が通る。対照は、同じファイルの status の EACCES)',
    'test_diagnostic_io_boundaries.DiagnosticIOBoundaries.test_v27_deadline_reached_inside_confirmation_mask_never_commits_success': 'R4D-2b の組 emit の commit-before(確定のマスクの中の確かめが、停止で 20 にする)と、`budget.rs` の単体検査(同じ確かめが期限も見る)。マスクの中で期限が来る形そのものは流していない',
    'test_diagnostic_protection.DiagnosticProtection.test_postcheck_cleanup_json_and_preoutput_stop_never_emit_success': '組 entry の changed-record(最後の照合の失敗)・failures(後始末の失敗と停止の信号)と、組 limits の amounts(応答の上限)と、R4D-2b の組 emit の stopped(送出の前の停止)',
    'test_diagnostic_publication.PublicationBoundaries.test_every_context_root_is_protected_before_file_creation': 'R4D-4 の組 publish の worktree・gitdir・state・through-link・linked・submodule・unselected-context',
    'test_diagnostic_publication.PublicationBoundaries.test_external_parent_keeps_normal_output_and_does_not_check_ancestor_owner': 'R4D-4 の組 publish の new・linked-name-is-start-of-out と、`Reader` の記録(`owners`。親のフォルダだけ)',
    'test_diagnostic_reftable.DiagnosticReftableTests.test_bad_restart_prefix_unknown_value_and_unbounded_varint_fail': 'R4D-1 の組 g2-representative(block)・g1-mutate',
    'test_diagnostic_reftable.DiagnosticReftableTests.test_budget_is_charged_and_short_read_fails': 'R4D-1 の比較の「量」の条件と、`reftable.rs` の単体検査(0 バイトの読み取り)',
    'test_diagnostic_reftable.DiagnosticReftableTests.test_changed_file_after_read_is_detected': '`reftable.rs` の単体検査(読んだ後の変更。6 つの欄)',
    'test_diagnostic_reftable.DiagnosticReftableTests.test_complete_log_only_table_does_not_invent_refs': 'R4D-1 の組 g2-representative(logonly)',
    'test_diagnostic_reftable.DiagnosticReftableTests.test_empty_stack_empty_table_and_aligned_multiple_blocks': 'R4D-1 の組 g2-representative(empty-stack・empty-table・aligned)',
    'test_diagnostic_reftable.DiagnosticReftableTests.test_every_truncation_of_valid_table_is_an_explicit_failure': 'R4D-1 の組 g1-truncate',
    'test_diagnostic_reftable.DiagnosticReftableTests.test_footer_crc_header_mismatch_hash_and_section_bounds_fail': 'R4D-1 の組 g2-representative(footer・section-bounds・hash-mismatch)・g1h-field',
    'test_diagnostic_reftable.DiagnosticReftableTests.test_more_than_2000_refs_are_not_metadata_file_limit': 'R4D-1 の組 g2-representative(refs)',
    'test_diagnostic_reftable.DiagnosticReftableTests.test_newest_record_and_tombstone_win_without_losing_other_refs': 'R4D-1 の組 g2-representative(tombstone)',
    'test_diagnostic_reftable.DiagnosticReftableTests.test_unaligned_multi_block_and_two_level_ref_index': 'R4D-1 の組 g2-representative(index・t7)',
    'test_diagnostic_reftable.DiagnosticReftableTests.test_update_order_list_grammar_missing_table_and_symlink_fail': 'R4D-1 の組 g2-representative(order・list・missing-table・symlink-table)',
    'test_diagnostic_reftable.DiagnosticReftableTests.test_versions_hash_formats_and_non_utf8_symbolic_target': 'R4D-1 の組 g2-representative(versions・t4-nonutf8)',
    'test_diagnostic_review_regressions.DiagnosticReviewRegressions.test_r2_linked_worktree_external_gitdir_and_common_are_protected': '組 entry の places-linked・places-gitdir(Git の記録と、strace の mkdir)',
    'test_diagnostic_review_regressions.DiagnosticReviewRegressions.test_r2_private_temp_never_created_inside_protected_physical_roots': '組 entry の places(Git の記録と、strace の mkdir)',
    'test_diagnostic_runtime.DiagnosticBudgetTests.test_budget_uses_original_deadline_and_stop_flag': 'R4D-1 の `budget.rs` の単体検査と、R4D-2 の組 r9-budget(期限切れと停止)',
    'test_diagnostic_runtime.DiagnosticBudgetTests.test_cleanup_failure_keeps_area_and_does_not_restart_cleanup_budget': 'R4D-2b の組 cleanup の rmdir-fails・second-try',
    'test_diagnostic_runtime.DiagnosticBudgetTests.test_each_quantity_allows_boundary_and_rejects_one_more': 'R4D-1 の `budget.rs` の単体検査(9 種類の境界)と、R4D-1 の比較の予算だけの操作',
    'test_diagnostic_runtime.DiagnosticBudgetTests.test_expired_global_budget_still_reaps_and_cleans': 'R4D-2b の組 deadline の budget(期限で止めた子の回収と、一時フォルダの後始末)',
    'test_diagnostic_runtime.DiagnosticBudgetTests.test_json_limit_stops_before_a_complete_response_is_returned': 'R4D-2 の組 j5-response(json の上限)と、組 limits の amounts',
    'test_diagnostic_runtime.DiagnosticBudgetTests.test_process_output_and_stderr_budgets_stop_children': 'R4D-2b の組 limits の git-output-over・stderr-over',
    'test_diagnostic_runtime.DiagnosticBudgetTests.test_reader_catches_growth_during_read': 'R4D-2 の `reader.rs` の単体検査と、組 r8-injection(append-after-read)',
    'test_diagnostic_runtime.DiagnosticBudgetTests.test_reader_limit_and_exact_contents': 'R4D-2 の組 r1-read-limit',
    'test_diagnostic_runtime.DiagnosticBudgetTests.test_reader_refuses_final_and_parent_symlinks': 'R4D-2 の組 r3-links-types',
    'test_diagnostic_runtime.DiagnosticBudgetTests.test_reader_rejects_replacement_mode_change_missing_creation_and_set_changes': 'R4D-2 の組 r6-verify',
    'test_diagnostic_runtime.DiagnosticBudgetTests.test_reader_rejects_short_read_and_growth_at_exact_limit': 'R4D-2 の `reader.rs` の単体検査と、組 r8-injection(read-empty)',
    'test_diagnostic_runtime.DiagnosticBudgetTests.test_term_ignoring_child_is_killed_and_reaped_after_deadline': 'R4D-2b の組 deadline の term-ignored',
    'test_diagnostic_runtime.DiagnosticBudgetTests.test_unreaped_child_retains_private_area_and_does_not_restart_stop_budget': 'R4D-2b の組 reap-clock の twice と、組 cleanup の unreaped-child',
    'test_diagnostic_runtime.DiagnosticBudgetTests.test_writer_short_writes_interrupts_and_eagain': 'R4D-2b の `output.rs` の単体検査(短い書き込み・EINTR・EAGAIN・0 バイト)と、組 writer の nonblocking',
    'test_diagnostic_runtime.DiagnosticOutputTests.test_actual_signals_stop_partial_send_and_reap_direct_child': 'R4D-2b の組 emit の signal(送る間の TERM・INT・HUP)',
    'test_diagnostic_runtime.DiagnosticOutputTests.test_already_expired_budget_does_not_spawn_output_child': 'R4D-2b の組 emit の expired',
    'test_diagnostic_runtime.DiagnosticOutputTests.test_already_nonblocking_sink_retries_without_changing_flags': 'R4D-2b の組 emit の nonblocking(fd の状態の印の前後も比べる)',
    'test_diagnostic_runtime.DiagnosticOutputTests.test_complete_large_output_and_failure_exit_are_preserved': 'R4D-2b の組 emit の pipe(10 MiB と、終了値 0・22)',
    'test_diagnostic_runtime.DiagnosticOutputTests.test_full_280_mib_json_is_allowed_within_original_deadline': 'R4D-2b の組 emit の file-280mib',
    'test_diagnostic_runtime.DiagnosticOutputTests.test_partial_stdout_survives_epipe_without_second_writer': 'R4D-2b の組 emit の closed-midway',
    'test_diagnostic_runtime.DiagnosticOutputTests.test_regular_file_and_tty_are_accepted': 'R4D-2b の組 emit の file・tty',
    'test_diagnostic_runtime.DiagnosticOutputTests.test_signal_and_mask_failures_respect_commit_boundary': 'R4D-2b の組 emit の commit(確定の前後の 4 つの時点)',
    'test_diagnostic_runtime.DiagnosticOutputTests.test_stdout_and_stderr_full_pipes_are_bounded_and_flags_unchanged': 'R4D-2b の組 emit の jammed(fd の状態の印の前後も比べる)',
    'test_diagnostic_state.DiagnosticStateTests.test_output_direct_parent_owner_is_checked_without_restricting_ancestors': 'R4D-4 の組 publish の root-folder(root が持つ親)と、R4D-3b の組 bind・R4D-4 の比較が比べる `Reader` の記録(`owners`)。ほかの利用者の持ち物で止まることは、R4D-2 の組 r4-owner',
    'test_diagnostic_state.DiagnosticStateTests.test_state_and_input_plan_owners_are_effective_uid': '組 entry の records(root が持つファイルを計画に渡す)と、R4D-3b の組 bind・R4D-4 の比較が比べる `Reader` の記録(`owners`)。ほかの利用者の持ち物で止まることは、R4D-2 の組 r4-owner',
}
# Mac の旧版のテストが、自分で一部を飛ばす物(名前と理由)。Linux では、どのテストも飛ばさない。
LEGACY_SKIPS = {
    'test_diagnostic_matrix.DiagnosticMatrix.test_literal_glob_magic_dash_and_non_utf8_paths': 'APFS は UTF-8 でない名前を作れない',
}


def result_problems(mode, results, stem, linux=LINUX):
    """合格でないテストの説明。Mac の閉じた一覧の「飛ばした」だけを認め、一覧が古くなっても落とす。"""
    allowed = set() if linux else {name for name in LEGACY_SKIPS if name.startswith(stem + '.') and name in results}
    problems = ['%s で %s が %s になった' % (mode, name, kind) for name, kind in results.items() if kind != 'ok' and not (kind == 'skip' and name in allowed)]
    return problems + ['%s で %s が飛ばされていない(一覧が古い)' % (mode, name) for name in sorted(allowed) if results[name] == 'ok']


def legacy_files(): return sorted(path.stem for path in (base.ROOT / 'scripts').glob('test_diagnostic_*.py'))


def replaced_problems(report, replaced):
    """閉じた一覧と、実際の起動の食い違い。"""
    launched = set(report['compared']) | set(report['alone'])
    need = {name for name in report['results'] if name not in launched or name in report['others']}
    return ['Rust で確かめていないテストが一覧に無い: %s' % name for name in sorted(need - set(replaced))] + [
        '一覧のテストは、もう Rust で確かめている: %s' % name for name in sorted(set(replaced) - need)]


class LegacyFile:
    """旧版のテストのファイル 1 本。"""

    def __init__(self, tools, group, stem, build=None):
        self.tools, self.group, self.stem, self.name = tools, group, stem, '%s/%s' % (group, stem)
        self.count, self.dir = 0, None

    def replaced(self): return {name: where for name, where in REPLACED.items() if name.startswith(self.stem + '.')}

    def run_tests(self, mode, *names):
        report = self.dir / (mode + '.result')
        env = {'PATH': os.environ.get('PATH', os.defpath), 'HOME': str(self.dir / 'home'), 'TMPDIR': str(self.dir / 'tmp'), 'LC_ALL': 'C.UTF-8',
               'PYTHONDONTWRITEBYTECODE': '1'}
        result = base.run_command([sys.executable, '-B', str(Path(__file__).resolve()), '--legacy-tests', mode, str(self.tools.native), str(report),
                                   self.stem, *names], cwd=str(self.dir), env=env, timeout=1200)
        text = result.stderr.decode('utf-8', 'replace')
        if result.returncode != 0 or not report.exists(): raise CheckError('旧版のテストを流せない(%s): %s' % (result.returncode, text[-2000:]))
        report = json.loads(report.read_text())
        problems = result_problems(mode, report['results'], self.stem)
        return report, problems + (['出力の終わり: ' + text[-3000:]] if problems else [])

    def run(self, number):
        self.dir = self.tools.root / ('c%03d' % number)
        for folder in (self.dir, self.dir / 'home', self.dir / 'tmp'): folder.mkdir(mode=0o700)
        report, problems = self.run_tests('both')
        if not report['results']: problems.append('テストが 1 件も流れない')
        problems += [base.short(problem) for problem in report['problems']] + replaced_problems(report, self.replaced())
        if report['alone']:
            # `Popen` で起動するテストは、Rust だけを起動した。旧版だけでも 1 回流す。
            old, more = self.run_tests('old', *sorted(set(report['alone'])))
            problems += more + ([] if set(old['results']) == set(report['alone']) else ['旧版だけの回が、同じテストを流していない'])
        left = sorted(os.listdir(self.dir / 'home'))
        if left: problems.append('テストの置き場が残った: %s' % left)
        self.count = len(report['compared']) + len(set(report['alone']))
        return problems


# ---------------------------------------------------------------- 流し方

def execute(case, argv, side):
    """駆動役を流す。印のある条件では、Rust の駆動役を strace の下で流す。"""
    if not (LINUX and case.trace and side == 'native'): return base.execute(case, argv, side), []
    log = case.dir / 'strace.log'
    done = base.execute(case, [*tracing('?open,openat,?readlink,readlinkat', log), *argv], side)
    text = log.read_text(errors='replace')
    return done, trace_problems(text) + open_problems(text, case.unopened, case.opens)


def tracing(calls, log):
    """strace の起動。`?` は、その名前の呼び出しが無い機械(arm64)でも止まらない印。-y は、fd の実際のパスを書く。"""
    return [shutil.which('strace'), '-f', '-qq', '-y', '-s', '4096', '-e', 'trace=' + calls, '-o', str(log)]


ENTRY_TEMP = re.compile(rb'^diagnostic-[a-z0-9_]{8}$')


def left_folder(case, stderr):
    """後始末に失敗した入口の、残った一時フォルダの行を確かめ、名前を決まった字面にする。"""
    found = re.search(rb'^TEMP_PATH_B64=(.*)$', stderr, re.MULTILINE)
    if not found: return stderr, None
    path = base64.b64decode(found[1], validate=True)
    if os.path.dirname(path) != os.fsencode(case.dir / 'tmp') or not ENTRY_TEMP.match(os.path.basename(path)) or not os.path.isdir(path):
        raise CheckError('残った一時フォルダの行が違う: %r' % path)
    return stderr.replace(found[1], b'<temp>'), path


def left_tree(path):
    """残った一時フォルダの木。毎回違うのは一時フォルダの名前だけなので、中身にあるそのパスを、決まった字面にしてから比べる。"""
    tree = base.snapshot([path], times=False)
    for name, item in tree.items():
        if item['kind'] != 'file' or item['body'] == '読めない': continue
        with open(os.path.join(path, name.encode('latin-1')), 'rb') as handle: body = handle.read()
        item['body'] = hashlib.sha256(body.replace(path, b'<temp>')).hexdigest()
    return tree


def send_entry(case, entry, side, stdout, stderr):
    """入口を起動し、(終了値, 残ったプロセスの説明) を返す。stdout と stderr は、受ける fd。"""
    env = {'PATH': str(case.dir / 'path'), 'TMPDIR': str(case.dir / 'tmp'), 'HOME': str(case.dir / 'home')}
    env.update(entry.get('env', {}))
    env = {name: value for name, value in env.items() if value is not None}
    trace = tracing('?mkdir,mkdirat', case.dir / 'entry.trace') if LINUX and 'lands' in entry else []
    return subprocess.Popen([*trace, *case.tools.entries[side], *entry['argv']], cwd=str(case.dir), env=env, start_new_session=True,
                            stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr)


def wait_entry(process):
    leftover = []
    try:
        try: process.wait(timeout=base.DRIVER_TIMEOUT)
        except subprocess.TimeoutExpired: leftover.append('時間切れ')
        if not leftover and not base.group_ended(process.pid)[0]: leftover.append('群 %d' % process.pid)
    finally:
        if leftover or process.returncode is None: base.stop_group(process)
    return leftover


def run_entry(case, entry, side):
    """入口を 1 回起動する。sink は、標準出力の受け方。

    closed(読む側の無いパイプ)・full(/dev/full)・slow(詰まってから読む)・signal(詰まっている間に TERM を送る)。
    """
    sink, tmp = entry.get('sink'), case.dir / 'tmp'
    paths = [case.dir / ('entry.' + name) for name in ('stdout', 'stderr')]
    with open(paths[0], 'wb') as out, open(paths[1], 'wb') as err:
        if sink is None:
            leftover = wait_entry(process := send_entry(case, entry, side, out, err))
        elif sink == 'full':
            with open('/dev/full', 'wb') as full: leftover = wait_entry(process := send_entry(case, entry, side, full, err))
        else:
            reader, writer = os.pipe()
            try:
                if sink == 'closed':
                    os.close(reader)
                    reader = None
                process = send_entry(case, entry, side, writer, err)
                os.close(writer)
                writer = None
                if sink != 'closed':
                    # 応答はパイプより長いので、読めるようになった時には、もう書く役が詰まっている。
                    if not select.select([reader], [], [], base.DRIVER_TIMEOUT)[0]: raise CheckError('入口が何も書かない')
                    time.sleep(.3)
                    if sink == 'signal': os.kill(process.pid, signal.SIGTERM)
                    else:
                        while block := os.read(reader, 65536): out.write(block)
                leftover = wait_entry(process)
            finally:
                for fd in (reader, writer):
                    if fd is not None: os.close(fd)
    stdout, stderr = (path.read_bytes() for path in paths)
    stderr, left = left_folder(case, stderr)
    found = sorted(os.listdir(os.fsencode(tmp)))
    if found != ([] if left is None else [os.path.basename(left)]): raise CheckError('一時フォルダが残った: %s' % found)
    tree = left_tree(left) if left else {}
    if left: base.remove_tree(os.fsdecode(left))
    # 作った計画は、控えてから消す。次の起動は、出力先に何も無い所から始まる。
    made = base.snapshot([case.out], times=False)
    if len(made) > 1:
        base.remove_tree(case.out)
        case.out.mkdir(mode=0o700)
    return {'exit': process.returncode, 'stdout': stdout.hex(), 'stderr': stderr.hex(), 'temp': tree, 'out': made}, leftover


def tidy(line):
    """道具の記録の中の、入口が毎回違う名前で作る一時フォルダを、決まった字面にする。"""
    def change(value):
        if isinstance(value, str): return re.sub('/diagnostic-[a-z0-9_]{8}(?=/|$)', '/<temp>', value)
        return [change(item) for item in value] if isinstance(value, list) else value
    return {name: change(value) for name, value in line.items()}


def place_tools(case, entry):
    """入口の PATH のフォルダに、`git` と `grep` の名前のリンクを置く。"""
    folder = case.dir / 'path'
    base.remove_tree(folder)
    folder.mkdir()
    tools = dict({'git': case.fake, 'grep': case.grep}, **entry.get('tools', {}))
    for name, target in tools.items():
        if target is not None: (folder / name).symlink_to(target)
    case.fake.with_name('git.plan').write_text(''.join(line + '\n' for line in [case.tools.git, *entry.get('plan', ())]))


def sources(case): return [case.work, case.keep, case.plans]


def arm(case, before):
    """除外に当たるファイルと、開いてはいけないファイルと、対照のファイルの atime を古くする。変わった ctime は、前の木へ書き戻す。"""
    for path in (*case.hidden_paths, *case.unopened, *case.opens):
        if path in case.changed or not os.path.lexists(path): continue
        info = os.lstat(path)
        os.utime(path, ns=(10 ** 9, info.st_mtime_ns), follow_symlinks=False)
        before[os.fsencode(os.path.relpath(path, case.dir)).decode('latin-1')]['ctime'] = os.lstat(path).st_ctime_ns


def atime_problems(case):
    if not case.tools.atime: return []

    def read(paths): return [path for path in paths if path not in case.changed and os.path.lexists(path) and os.lstat(path).st_atime_ns != 10 ** 9]
    return ['除外に当たるファイルを読んだ: %s' % path.name for path in read(case.hidden_paths)] + [
        '照合で止まるのに、作業ツリーの本文を読んだ: %s' % path.name for path in read(case.unopened)] + [
        '読んだはずのファイルの atime が変わっていない: %s' % path.name for path in case.opens if path not in read(case.opens)]


def run_side(case, side, before):
    base.remove_tree(case.temp)
    case.temp.mkdir(mode=0o700)
    forms = case.held()
    for tool, real in ((case.fake, case.tools.git), (case.grep, case.tools.grep)):
        tool.with_name(tool.name + '.log').write_bytes(b'')
        tool.with_name(tool.name + '.plan').write_text(real + '\n')
    arm(case, before)
    spec, report = case.dir / (side + '.case'), case.dir / (side + '.result')
    spec.write_text(json.dumps(case.spec(side)))
    report.write_bytes(b'')
    (code, output, leftover), problems = execute(case, case.tools.drivers[side] + [str(spec), str(report)], side)
    text = report.read_text()
    if not text: raise CheckError('%s の駆動役が結果を書かずに終わった(終了値 %s): %s' % (side, code, output))
    raw = json.loads(text)
    leftover += ['子 %d' % pid for one in raw['views'] for pid in one.get('pids', ()) if not base.support_proc.wait_absent(pid, timeout=10)]
    tree = base.snapshot([case.temp], times=False)
    entries = []
    for path, form in forms: put_back(path, form)
    for entry in case.entries:
        place_tools(case, entry)
        logs = [case.dir / 'bin' / name for name in ('git.log', 'grep.log')]
        sizes = [log.stat().st_size for log in logs]
        result, rest = run_entry(case, entry, side)
        entries.append(result)
        if 'lands' in entry:
            seen = [temps_in_log(b''.join(log.read_bytes()[size:] for log, size in zip(logs, sizes)))]
            if LINUX: seen.append(temps_in_trace((case.dir / 'entry.trace').read_text(errors='replace')))
            problems += ['入口 %d: %s' % (len(entries) - 1, line) for line in place_problems(case.roots, entry['lands'], *seen)]
        leftover += rest
        for path, form in forms: put_back(path, form)
    problems += atime_problems(case)
    changed = [os.fsencode(path) for path in case.changed]
    touched = {os.path.relpath(path, os.fsencode(case.dir)).decode('latin-1') for path in changed}
    # 対照のファイルの ctime は、版ごとに atime を古くするので変わる。
    views = [normalize_view(one, touched=[*case.changed, *case.opens], produced=case.changed) for one in raw['views']]
    logs = {'git': [tidy(base.git_line(line, case.added[side])) for line in (case.dir / 'bin/git.log').read_bytes().splitlines()],
            'grep': [tidy(grep_line(line, case.added[side])) for line in (case.dir / 'bin/grep.log').read_bytes().splitlines()]}
    value = dict(views=views, entries=entries, exit=code, output=output, leftover=leftover, tree=tree,
                 source=base.source_changes(before, base.snapshot(sources(case), times=True), touched=touched, sparse=case.sparse), **logs)
    problems += safety_problems(case, value, raw)
    # 旧版の後の木は、同じパスで次を流せるよう、別の名前へ変えておく。
    case.temp.rename(case.dir / ('temp.' + side))
    return value, problems


def run_case(numbered):
    number, case = numbered
    started = time.monotonic()
    try:
        if isinstance(case, LegacyFile): return case, case.run(number), time.monotonic() - started
        case.prepare(number)
        before = base.snapshot(sources(case), times=True)
        old, old_problems = run_side(case, 'old', before)
        new, new_problems = run_side(case, 'native', before)
        problems = compare(case.rule, old, new)
        problems += ['旧版の安全の性質: ' + line for line in old_problems] + ['Rust の安全の性質: ' + line for line in new_problems]
        problems += case.extra_problems(new) if hasattr(case, 'extra_problems') else []
    except (CheckError, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        problems = ['流せなかった: %s: %s' % (type(error).__name__, error)]
    finally:
        if case.dir is not None: base.remove_tree(case.dir)
    return case, problems, time.monotonic() - started


def inputs(case):
    """条件の件数。観測と、入口の起動と、旧版のテストの中で比べた起動の数で数える。"""
    return case.count if isinstance(case, LegacyFile) else len(case.looks) + len(case.entries)


def run_selftest():
    """比較器の自己検査。1 件も流れないか、1 件でも落ちれば失敗。"""
    result = base.run_command([sys.executable, '-B', str(SELFTEST)], cwd=base.ROOT, timeout=300)
    text = result.stderr.decode('utf-8', 'replace')
    ran = re.search(r'^Ran ([0-9]+) tests? in ', text, re.MULTILINE)
    if result.returncode != 0 or not ran or int(ran[1]) == 0 or not re.search(r'^OK$', text, re.MULTILINE):
        raise CheckError('比較器の自己検査が通らない:\n' + text)
    print('R4D-5 の自己検査: %s 件合格' % ran[1], flush=True)


def added_line(cases):
    """環境の比較から外した変数の、回数と値の種類の 1 行。旧版のテストの条件は、記録を持たないので除く。"""
    parts = []
    for side, label in (('old', '旧版'), ('native', 'Rust')):
        values = [value for case in cases if not isinstance(case, LegacyFile) for value in case.added[side]]
        parts.append('%s %d 回(値 %s)' % (label, len(values), base.short(sorted(set(values))) if values else 'なし'))
    return 'R4D-5 で比較から外した %s: %s' % (base.ADDED[:-1], '・'.join(parts))


def make_root():
    """比較の物をすべて置く、新しいフォルダ。本物の take は /tmp の下の保護領域を拒むので、実 HOME の下に作る。

    Mac の Spotlight(ファイルの中身を索引にする仕組み)は、新しいファイルを読んで atime を変える。名前を `.noindex` で
    終わらせると、確かめた範囲(Apple の機械での 80 秒の実験)では、誰も読まないファイルの atime は変わらなかった。
    """
    return Path(tempfile.mkdtemp(prefix='r4d5-', suffix='.noindex', dir=os.path.realpath(Path.home())))


def run_all(native, only):
    started = time.monotonic()
    compiler = check_prerequisites()
    native = Path(native).resolve(strict=True)
    if only is None: run_selftest()
    root = make_root()
    mismatched, total, spent, counts = 0, 0, dict.fromkeys(GROUPS, 0.0), {}
    try:
        tools = Tools(root, native, compiler)
        cases = [LegacyFile(tools, 'legacy-tests', stem) for stem in legacy_files()] + [ViewCase(tools, *entry) for entry in CASES]
        names = [case.name for case in cases]
        if len(set(names)) != len(names): raise CheckError('同じ名前の条件がある')
        skipped = [] if LINUX else [name for name in names if name in LINUX_ONLY]
        cases = [case for case in cases if case.name not in skipped]
        if only is not None: cases = [case for case in cases if case.name.startswith(only)]
        if LINUX and not tools.atime: print('R4D-5: atime の付かない場所なので、atime の検査は行わない', flush=True)
        with ThreadPoolExecutor(base.WORKERS) as pool:
            for case, problems, seconds in pool.map(run_case, enumerate(cases)):
                counts[case.group] = counts.get(case.group, 0) + inputs(case)
                total += inputs(case)
                spent[case.group] += seconds
                if problems:
                    mismatched += 1
                    print('不一致 %s:\n  %s' % (case.name, '\n  '.join(problems)), file=sys.stderr, flush=True)
                if only is not None: print('%s: %d 件 %.1f 秒' % (case.name, inputs(case), seconds))
        for group in GROUPS:
            if group in counts: print('R4D-5 の組 %s: %d 件・のべ %.1f 秒' % (group, counts[group], spent[group]), flush=True)
        if not LINUX: print(added_line(cases), flush=True)
        shortage = check_counts(counts, skipped, LINUX) if only is None else []
        for problem in shortage: print(problem, file=sys.stderr, flush=True)
    finally:
        base.remove_tree(root)
    seconds = time.monotonic() - started
    if only is not None:
        print('R4D-5 の一部だけを流した: %d 件・不一致 %d 件・%.1f 秒' % (total, mismatched, seconds))
        return 0 if total and not mismatched else 1
    print('R4D-5 の比較: 入力 %d 件・不一致 %d 件・%.1f 秒' % (total, mismatched, seconds), flush=True)
    return 1 if mismatched or shortage else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--native', required=True)
    parser.add_argument('--only')
    args = parser.parse_args(argv)
    try:
        return run_all(args.native, args.only)
    except CheckError as error:
        print('ERROR: %s' % error, file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
