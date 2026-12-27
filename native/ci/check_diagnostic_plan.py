#!/usr/bin/env python3
"""R4D-4(#486): 引数と依頼の検査・機密指定の読み取り・式の検査・除外の計画の、旧版と Rust の比較器。

製品の入口ではない。Rust の検査 native/crates/cli/tests/diagnostic_plan.rs が `--r4d4-compare` で起動する。

使い方:
  --native <Rust の駆動役のパス> [--only <組か条件の名前の始まり>]
      自己検査(test_diagnostic_plan.py)を流した後、1 つの条件ごとに、旧版と Rust の駆動役を同じ場所の同じ物に
      順に当てて結果を比べる。最後に `R4D-4 の比較: 入力 <件数> 件・不一致 0 件・<秒> 秒` を出して終了値 0。
      --only は手元で一部だけを流すとき用で、要約の行を出さない(合格とは数えない)。
  --legacy-driver <条件の JSON> <結果の JSON>
      この比較器が `python3 -I -B` で起動する。旧版の部品で 1 つの条件を実行し、結果を書く。

材料・本物の take・偽の Git・前後の検査は、R4D-3b の比較器 check_diagnostic_private.py の物を使う。
前提も R4D-3b と同じで、PyYAML 6.0.3 と、整数の桁の上限 4300 が加わる。欠ければ失敗にする(飛ばさない)。
作る物は、実 HOME の下の新しい 0700 のフォルダ 1 つの中だけに置く。消すのも、そのフォルダだけである。
"""
import sys

import json
import os
from pathlib import Path

# 旧版の駆動役は `-I` で動くので、このフォルダを探す場所の末尾に足す。
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.append(str(Path(__file__).resolve().parent))
import check_diagnostic_private as base  # noqa: E402

LEGACY = base.LEGACY
EXPIRED = base.EXPIRED
# 計画の字面を、そのまま結果に入れる長さの上限(Rust の駆動役の WHOLE と同じ)。
WHOLE = 300000
ARGUMENT_NAMES = ('mode', 'cwd', 'state', 'manifest_sha256', 'snapshot_sha256', 'context_id', 'plan', 'plan_sha256', 'out',
                  'base_ref', 'start_ref', 'start_kind', 'branch_ref', 'exclude_root', 'context_start', 'carry_plan',
                  'profile_ref', 'exclude_glob', 'exclude', 'operation')


# ================================================================ 旧版の駆動役

class Skipped(Exception):
    """前の操作の失敗で、使う値が無い。"""


def depth():
    """呼んだ関数の深さ(モジュールの本体を 1 と数える)。"""
    frame, count = sys._getframe(1), 0
    while frame is not None: frame, count = frame.f_back, count + 1
    return count


def legacy_driver(case_path, report_path):
    import hashlib
    import resource
    import types
    case = json.loads(Path(case_path).read_text())
    # 部品のつなぎ方は、本物の入口 diagnostic-git.py:24-36 をそのまま使う。
    G = base.load_legacy('diagnostic-git')
    if G.BOOTSTRAP_FAILED: raise AssertionError('旧版の部品を読めない')
    R, S, P, X, D = G.R, G.S, G.P, G.X, G.D
    S.set = base.OrderedSet
    profiles = P.P
    clock = types.SimpleNamespace(calls=0, expire=None)

    def now():
        clock.calls += 1
        return EXPIRED if clock.expire is not None and clock.calls >= clock.expire else 0.0

    def restart(expire): clock.calls, clock.expire = 0, expire

    def encoded(value): return R.encoded(value).decode('ascii')

    def text(value): return os.fsdecode(bytes.fromhex(value))

    def canonical(value):
        """Rust の駆動役の serde_json(鍵の順・空白なし)と同じ字面。"""
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')

    def whole(plan):
        raw = R.encoded(plan)
        return {'len': len(raw), 'sha': R.digest(raw), 'text': raw.decode('ascii') if len(raw) <= WHOLE else None}

    def nominal(level, call, *args):
        """`call` が、旧版の入口から呼ばれるときと同じ深さ(level)で動いたときと同じ残りの深さで呼ぶ。"""
        limit = sys.getrecursionlimit()
        sys.setrecursionlimit(1000 + depth() + 1 - level)
        try: return call(*args)
        finally: sys.setrecursionlimit(limit)

    def records(reader):
        return {
            'files': sorted(' '.join([path.hex(), *map(str, print_), sha]) for path, (print_, sha) in reader.files.items()),
            'dirs': sorted(' '.join([path.hex(), *map(str, value)]) for path, value in reader.dirs.items()),
            'missing': sorted(path.hex() for path in reader.missing),
            'sets': sorted('%s %s' % (path.hex(), ','.join(n.hex() for n in names)) for path, names in reader.sets.items()),
            'owners': sorted('%s %d %d' % (path.hex(), *value) for path, value in reader.owners.items()),
        }

    def used(budget): return {name: count for name, count in budget.used.items() if count}

    def arguments(a):
        """解析した引数の全部。どの引数も、副命令に無ければ既定の値(空)とする。"""
        def path(name):
            value = getattr(a, name, None)
            return None if value is None else os.fsencode(value).hex()
        out = {name: getattr(a, name, None) for name in ARGUMENT_NAMES}
        out.update({name: path(name) for name in ('cwd', 'state', 'plan', 'out')})
        out.update({name: out[name] or [] for name in ('profile_ref', 'exclude_glob', 'exclude')})
        out['context_start'] = bool(out['context_start'])
        if out['carry_plan'] is not None: out['carry_plan'] = [os.fsencode(out['carry_plan'][0]).hex(), out['carry_plan'][1]]
        if out['operation'] is not None:
            names = [n for n in G.OPTION_KEYS[a.operation].split() if not n.endswith('_b64')]
            out['operation'] = dict({n: getattr(a, n) for n in names}, operation=a.operation, path=getattr(a, 'path', []),
                                    under=getattr(a, 'under', []))
        return encoded(out)

    class Driver:
        def __init__(self, temp):
            limits = dict(R.LIMITS)
            limits.update(case['limits'])
            self.rt = R.Runtime(R.Budget(clock=now if case['clock'] else None, seconds=300.0, limits=limits))
            self.rt.temp, self.rt.git, self.rt.grep = temp, text(case['git']), text(case['grep'])
            self.args = self.state = self.plan = self.request = self.matcher = self.old_limit = None
            self.privates, self.turn = {}, 0
            restart(None)

        def private(self, cid):
            if cid not in self.privates: self.privates[cid] = D.Private(self.rt, self.state, self.state.contexts[cid])
            return self.privates[cid]

        def one(self, name, value):
            if name == 'parse': return arguments(G.parser_input([text(item) for item in value]))
            if name == 'options': return encoded(G.options(G.parser_input([text(item) for item in value])))
            if name == 'validate-options': return G.validate_options(R.decode(value[0].encode()), R.decode(value[1].encode()))
            if name == 'validate-request': return G.validate_request(R.decode(value[0].encode()), value[1])
            if name == 'same': return R.decode(value[0].encode()) == R.decode(value[1].encode())
            if name == 'glob-ere': return X.glob_ere(R.decode(value.encode())).hex()
            if name == 'glob-check': return profiles.validate_glob(R.decode(value.encode()), '診断')
            # `<module>`・main・prepare_initial(か extend)・add_source・paths_from_yaml の深さ。
            if name == 'patterns': return encoded(nominal(5, profiles.paths_from_yaml, bytes.fromhex(value), '診断'))
            if name == 'load': return self.load(text(value[0]), value[1])
            raise AssertionError('知らない操作: %s' % name)

        def load(self, path, sha):
            self.plan = None
            if self.state is None: raise Skipped
            self.plan = nominal(3, P.load, path, sha, self.state)
            return whole(self.plan)

        def call(self, op):
            name = op['op']
            if name == 'args':
                self.args = None
                self.args = G.parser_input([text(item) for item in op['argv']])
                return None
            a = self.args
            if a is None: raise Skipped
            if name == 'state':
                self.state = None
                self.state = S.State(a, self.rt)
                return None
            if name == 'verify': return self.rt.reader.verify()
            if self.state is None: raise Skipped
            if name == 'origins': return self.state.origins(self.state.origin_bytes)
            if name == 'load': return self.load(a.plan, a.plan_sha256)
            if name == 'current':
                if self.plan is None: raise Skipped
                raw, record = P.current(self.plan['policies'][op['policy']], self.state)
                return {'sha': None if raw is None else R.digest(raw), 'record': encoded(record)}
            if name == 'prepare':
                self.plan = None
                self.plan = nominal(3, P.prepare_initial, a, self.state, self.private)
                return whole(self.plan)
            if name == 'resolve':
                self.request = None
                self.request = G.request(a, self.private(a.context_id))
                return encoded(self.request)
            if name == 'extend':
                self.plan = None
                if self.request is None: raise Skipped
                self.plan = nominal(3, P.extend, a, self.state, self.private, self.request)
                return whole(self.plan)
            if name == 'verify-prepared':
                if self.plan is None: raise Skipped
                return encoded(P.verify_prepared(self.plan, self.state, self.private, a.context_id))
            if name == 'matcher':
                self.matcher = None
                if self.plan is None: raise Skipped
                # 旧版の入口と同じく、計画の番号と渡された番号は同じである。
                self.matcher = X.Matcher(self.rt, self.state, self.plan, self.plan['context_id'])
                return [[item.hex() for item in row] for row in self.matcher.compiled]
            if name == 'effective':
                if self.plan is None: raise Skipped
                return P.effective(self.plan)
            if name == 'publish':
                if self.matcher is None: raise Skipped
                out = a.out + '/%d/plan.json' % self.turn if op.get('each') else a.out
                path, sha = P.publish(self.plan, out, self.state)
                return [path.hex(), sha]
            raise AssertionError('知らない操作: %s' % name)

        def outcome(self, call, *args):
            try: return {'ok': call(*args)}
            except Skipped: return {'skipped': True}
            except profiles.ProfileError: return {'invalid': True}
            except R.Failure as error: return {'failure': [error.reason, error.code]}
            except OSError as error: return {'os': error.errno}
            except UnicodeError: return {'unicode': True}
            except ValueError: return {'value': True}
            # 入口では、どれも `internal` になる。ほかの例外は、比較の失敗にする。
            except (TypeError, AttributeError, RecursionError): return {'internal': True}

        def run(self, op):
            name = op['op']
            if name == 'change': return base.apply_change(op)
            if name == 'stop': return self.rt.stop()
            if name == 'git-path': self.rt.git = text(op['path']); return None
            if name == 'grep-path': self.rt.grep = text(op['path']); return None
            if name == 'file-size': return self.file_size(op['limit'])
            if name == 'sweep': return self.sweep(op)
            if 'inputs' in op: return {'rows': [self.outcome(self.one, name, value) for value in op['inputs']]}
            return self.outcome(self.call, op)

        def file_size(self, limit):
            if (limit is None) == (self.old_limit is None): raise AssertionError('ファイルの大きさの上限の並びが違う')
            if limit is None:
                resource.setrlimit(resource.RLIMIT_FSIZE, self.old_limit)
                self.old_limit = None
            else:
                self.old_limit = resource.getrlimit(resource.RLIMIT_FSIZE)
                resource.setrlimit(resource.RLIMIT_FSIZE, (limit, self.old_limit[1]))

        def sweep(self, op):
            rows = []
            for n in range(1, op['most'] + 1):
                driver = self
                if op['fresh']:
                    # 前の回の期限切れの時計で、新しい予算の期限を決めない。
                    restart(None)
                    temp = bytes.fromhex(case['temp']) + b'/%d' % n
                    os.mkdir(temp, 0o700)
                    driver = Driver(temp)
                driver.turn = n
                restart(n)
                for item in op['ops']:
                    result = driver.run(item)
                    if result is None or 'ok' not in result: break
                calls = clock.calls
                if result is not None and 'ok' in result:
                    # 成功の中身は長いので、確認用の値にする。
                    result = {'ok': hashlib.sha256(canonical(result['ok'])).hexdigest()}
                rows.append({'n': n, 'result': result, 'used': used(driver.rt.budget), 'clocks': calls,
                             'reader': hashlib.sha256(canonical(records(driver.rt.reader))).hexdigest()})
                if calls < n:
                    restart(None)
                    return rows
            raise AssertionError('期限の回数が上限を超えた: %d' % op['most'])

    driver = Driver(bytes.fromhex(case['temp']))
    results = [driver.run(op) for op in case['ops']]
    if driver.old_limit is not None: driver.file_size(None)
    Path(report_path).write_text(json.dumps({
        'ops': results, 'used': used(driver.rt.budget), 'clocks': clock.calls if case['clock'] else None,
        'children': [child.poll() for child in driver.rt.children], 'pids': [child.pid for child in driver.rt.children],
        'reader': records(driver.rt.reader), 'debug': []}))
    return 0


if __name__ == '__main__' and sys.argv[1:2] == ['--legacy-driver']:
    sys.exit(legacy_driver(*sys.argv[2:]))


# ================================================================ 比較器

import argparse  # noqa: E402
import base64  # noqa: E402
import collections  # noqa: E402
from concurrent.futures import ThreadPoolExecutor  # noqa: E402
import copy  # noqa: E402
import hashlib  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import stat  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402

CheckError, LINUX, MIB, hexed = base.CheckError, base.LINUX, base.MIB, base.hexed
SELFTEST = Path(__file__).with_name('test_diagnostic_plan.py')
ENTRY = LEGACY / 'diagnostic-git.py'
FIXTURES = base.ROOT / 'native/fixtures/r4s/cases.json'
RECURSION = base.ROOT / 'native/crates/core/src/s3d_profile'

GROUPS = ('args', 'options', 'glob', 'yaml', 'profile', 'matcher', 'plan-error', 'prepare', 'extend', 'prepared', 'publish',
          'cli', 'deadline')
# 組ごとの件数の下限(両 OS に共通の件数。入力だけの条件は、入力の数で数える)。割れば失敗にする。
MINIMUM = dict(zip(GROUPS, (1742, 3155, 2216, 1256, 93, 28, 3068, 83, 64, 51, 61, 76, 7)))
# Mac で流さない条件の閉じた一覧(APFS は UTF-8 でない名前を作れない)。
LINUX_ONLY = ('publish/non-utf8-name',)

GREP_ENVIRONMENT = ('LC_ALL=C', 'PATH=/bin:/usr/bin')
DRIVER_FIELDS = ('ops', 'used', 'clocks', 'children', 'reader')
OUTSIDE_FIELDS = ('exit', 'output', 'tree', 'out', 'git', 'grep', 'source', 'leftover')
FIELDS = DRIVER_FIELDS + OUTSIDE_FIELDS
PLAN_FIELDS = ('len', 'sha', 'text')
CURRENT_FIELDS = ('sha', 'record')
COMMAND_FIELDS = ('exit', 'stdout', 'stderr')

# 機密のファイルと、機密指定の「secret_paths でない所」に書く目印。どの結果にも出てはいけない。
SECRET = 'R4D4SECRETMARK'
# 誤った指定と YAML に書く目印。失敗の文に出てはいけない。
WRONG = 'R4D4WRONGMARK'


# ---------------------------------------------------------------- 前提

def yaml_version():
    """旧版の駆動役と同じ `python3 -I -B` で読める PyYAML の版(無ければ None)と、整数の桁の上限。"""
    code = ('import json,sys\ntry:\n import yaml; version=yaml.__version__\nexcept ImportError: version=None\n'
            'print(json.dumps([version,getattr(sys,"get_int_max_str_digits",lambda:None)()]))')
    result = base.run_command([sys.executable, '-I', '-B', '-c', code], cwd='/', timeout=30, env={})
    return tuple(json.loads(result.stdout)) if result.returncode == 0 else (None, None)


def check_prerequisites(shared=base.check_prerequisites, versions=yaml_version):
    """前提が欠ければ CheckError(飛ばさない)。使う cc のパスを返す。"""
    compiler = shared()
    version, digits = versions()
    problems = []
    if version != '6.0.3': problems.append('PyYAML 6.0.3 が要る(今は %s)' % version)
    if digits != 4300: problems.append('整数の桁の上限が 4300 の Python が要る(今は %s)' % digits)
    if problems: raise CheckError('R4D-4 の前提が満たされない: ' + ' / '.join(problems))
    return compiler


def check_counts(counts, skipped=(), linux=LINUX):
    """組ごとの件数の下限と、流さなかった条件の一覧。問題の説明を返す(空なら合格)。"""
    problems = []
    for group in GROUPS:
        need = MINIMUM[group] + (sum(name.startswith(group + '/') for name in LINUX_ONLY) if linux else 0)
        if counts.get(group, 0) < need:
            problems.append('組 %s の件数が足りない: %d 件(下限 %d 件)' % (group, counts.get(group, 0), need))
    problems += ['知らない組: %s' % group for group in counts if group not in GROUPS]
    if set(skipped) != (set() if linux else set(LINUX_ONLY)):
        problems.append('流さなかった条件が、決めた一覧と違う: %s' % sorted(skipped))
    return problems


# ---------------------------------------------------------------- 結果の整え方と比べ方

def outcome(result):
    """1 つの操作の結果の短い形。"""
    if isinstance(result, dict):
        for name in ('rows', 'internal', 'skipped', 'invalid'):
            if name in result: return name
    return base.outcome(result)


def normalize(raw, touched=(), produced=()):
    """駆動役の結果を、比べる形にする。

    touched は、途中で名前を変えて触ったパス(ファイルの記録と `current` の値の ctime だけを外す)。
    produced は、流している間に作って読み直す計画ファイル(ファイルの記録の ino・mtime・ctime だけを外す)。
    """
    raw = {name: item for name, item in raw.items() if name != 'debug'}
    names = {os.fsencode(path).hex() for path in produced}
    rows = [row.split(' ') for row in raw['reader']['files']]
    rows = [row[:2] + ['-'] + row[3:5] + ['-', '-'] + row[7:] if row[0] in names else row for row in rows]
    raw['reader'] = dict(raw['reader'], files=[' '.join(row) for row in rows])
    if touched: raw['ops'] = [without_ctime(result) for result in raw['ops']]
    return base.normalize(raw, touched)


def without_ctime(result):
    inner = result.get('ok') if isinstance(result, dict) else None
    if not isinstance(inner, dict) or 'record' not in inner: return result
    record = json.loads(inner['record'])
    if record['metadata'] is not None: record['metadata']['ctime_ns'] = '-'
    return {'ok': dict(inner, record=record)}


def shape_problems(value):
    """結果の欄がそろっているか。両版で同じ欄が欠けても、合格にしない。"""
    out = []

    def fields(label, item, *choices):
        if not isinstance(item, dict) or all(set(item) != set(names) for names in choices):
            out.append('%s の欄が違う: %s' % (label, sorted(item) if isinstance(item, dict) else item))
    fields('結果', value, FIELDS)
    if out: return out
    results = [row for result in value['ops'] for row in (result['rows'] if outcome(result) == 'rows' else [result])]
    for result in results:
        if isinstance(result, dict) and isinstance(result.get('ok'), dict):
            fields('操作の値', result['ok'], PLAN_FIELDS, CURRENT_FIELDS, COMMAND_FIELDS)
        if isinstance(result, list):
            for row in result: fields('期限の行', row, base.SWEEP_FIELDS)
    fields('Reader の記録', value['reader'], base.READER_FIELDS)
    for name in ('git', 'grep'):
        for line in value[name]: fields(name + ' の記録', line, base.GIT_FIELDS)
    return out


def matches(found, want):
    """結果の短い形が、決めた形か。`|` は機種で違いうる結果の区切り。want が None なら、どれでもよい。"""
    return want is None or (found is not None and found in want.split('|')) or (found is None and want == '-')


def side_problems(rule, value):
    """1 つの版だけで決まる誤り。

    rule: expect(操作の結果の短い形の並び。最初の失敗で決まる 1 つの字面でもよい)・rows(入力ごとの短い形の並び。操作の順に
    つなげる)・globs(方針の根の種類ごとの、既定の後に続く glob)・sweeps(期限の操作ごとの、N の数の下限)・cli((終了値, 理由))。
    """
    out = shape_problems(value)
    if out: return out
    names = sorted(base.GIT_ENVIRONMENT)
    out += ['Git の環境の名前が違う: %s' % base.short(line) for line in value['git']
            if sorted(item.split('=', 1)[0] for item in line['env']) != names]
    out += ['grep の環境が違う: %s' % base.short(line) for line in value['grep'] if line['env'] != list(GREP_ENVIRONMENT)]
    if value['exit'] != 0 or value['output'] != '': out.append('駆動役が失敗した: %s %s' % (value['exit'], value['output']))
    if value['source']: out.append('元の物が変わった: %s' % base.short(value['source']))
    if value['leftover']: out.append('プロセスが残った: %s' % value['leftover'])
    found = [outcome(result) for result in value['ops']]
    want = rule.get('expect')
    if isinstance(want, str):
        found = [next((item for item in found if item not in ('ok', 'sweep', 'rows', None)), 'ok')]
        want = [want]
    if want is not None and not (len(found) == len(want) and all(map(matches, found, want))):
        out.append('操作の結果が %s でない: %s' % (base.short(want), base.short(found)))
    if 'rows' in rule:
        rows = [outcome(row) for result in value['ops'] if outcome(result) == 'rows' for row in result['rows']]
        if len(rows) != len(rule['rows']): out.append('入力の数が違う: %d(決めた数 %d)' % (len(rows), len(rule['rows'])))
        out += ['入力 %d の結果が %s でない: %s' % (n, one, row) for n, (row, one) in enumerate(zip(rows, rule['rows']))
                if not matches(row, one)]
    if 'globs' in rule: out += glob_problems(rule['globs'], value['ops'])
    if 'cli' in rule: out += cli_problems(rule['cli'], value['ops'][0]['ok'])
    sweeps = [result for result in value['ops'] if isinstance(result, list)]
    least = rule.get('sweeps', [])
    if len(sweeps) != len(least): out.append('期限の操作の数が違う: %d' % len(sweeps))
    late = {'failure': ['time-limit', 20]}
    for rows, count in zip(sweeps, least):
        if not rows or rows[0]['result'] != late: out.append('最初の期限の結果が time-limit でない: %s' % base.short(rows[:1]))
        # 最後の行だけが、期限に当たらずに終わる。
        out += ['期限の結果が time-limit でない: %s' % base.short(row) for row in rows[:-1] if row['result'] != late][:3]
        if rows and rows[-1]['result'] == late: out.append('最後まで期限に当たった')
        if len(rows) < count: out.append('期限の回数が足りない: %d(下限 %d)' % (len(rows), count))
    return out


DEFAULTS = ['.env', '.env.*', '.dev.vars']


def glob_problems(want, results):
    """最後に作った計画の、方針ごとの glob が、決めた並びとちょうど同じか。

    want は、根の種類ごとの、既定の 3 件の後に続く glob。欠けも、ほかの方針の指定の混ざりも見つける。
    """
    texts = [result['ok']['text'] for result in results if isinstance(result, dict) and isinstance(result.get('ok'), dict)
             and 'text' in result['ok']]
    plans = [plan for plan in (json.loads(text) for text in texts if text) if isinstance(plan, dict) and 'policies' in plan]
    if not plans: return ['glob を確かめる計画が無い']
    found = [(policy['root_kind'], policy['globs']) for policy in plans[-1]['policies']]
    expected = [(kind, DEFAULTS + globs) for kind, globs in want.items()]
    return [] if found == expected else ['方針の glob が %s でない: %s' % (base.short(expected), base.short(found))]


def cli_problems(want, result):
    """入口の終了値・応答の種類・失敗の理由。"""
    code, reason = want
    stdout, stderr = (bytes.fromhex(result[name]) for name in ('stdout', 'stderr'))
    if result['exit'] != code: return ['入口の終了値が %d でない: %s %s' % (code, result['exit'], stderr[:200])]
    if code == 0:
        return [] if stderr == b'' and json.loads(stdout)['status'] == reason else ['応答が違う: %r' % stdout[:200]]
    good = stdout == b'' and stderr.startswith(b'ERROR [diagnostic:%s] ' % reason.encode()) and stderr.count(b'\n') == 1
    return [] if good else ['失敗の文が違う: %r' % stderr[:200]]


def compare(rule, old, new):
    """2 つの結果の違いの説明の並びを返す(空なら一致)。"""
    out = ['%s: %s' % (side, line) for side, value in (('旧版', old), ('Rust', new)) for line in side_problems(rule, value)]
    return out + base.differences('結果', old, new)


# ---------------------------------------------------------------- 安全の性質

def starts_with(new, old): return isinstance(new, list) and new[:len(old)] == old


def monotonic_problems(given, made):
    """渡した計画の方針・出典・glob・ERE が、作った計画に、同じ順で全部残るか。"""
    out = []
    if len(made['policies']) < len(given['policies']): out.append('方針が減った')
    for n, (old, new) in enumerate(zip(given['policies'], made['policies'])):
        if any(new[key] != old[key] for key in old if key not in ('sources', 'globs', 'eres')): out.append('方針 %d が変わった' % n)
        out += ['方針 %d の %s が減ったか、順が変わった' % (n, key) for key in ('sources', 'globs', 'eres')
                if not starts_with(new[key], old[key])]
    return out


def exclusion_problems(globs, eres, added):
    """渡した除外の指定が、新しく足した方針のどれか 1 つに全部入っているか。"""
    if any(set(globs) <= set(policy['globs']) and set(eres) <= set(policy['eres']) for policy in added): return []
    return ['渡した除外の指定が、足した方針に入っていない']


def published_problems(path, sha):
    """公開したファイルと、その親の形。"""
    info, parent = os.lstat(path), os.lstat(os.path.dirname(path))
    out = []
    if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600: out.append('公開したファイルが 0600 の通常のファイルでない')
    if stat.S_IMODE(parent.st_mode) != 0o700: out.append('公開した場所の親が 0700 でない')
    with open(path, 'rb') as handle:
        if hashlib.sha256(handle.read()).hexdigest() != sha: out.append('公開したファイルの sha256 が違う')
    return out


def mark_forms(mark):
    """目印の、字面・16 進・base64(始まりの 3 通りの位置)の、必ず現れる部分。"""
    raw = mark.encode()
    forms = [raw, raw.hex().encode()]
    for shift in range(3):
        text = base64.b64encode(b'\0' * shift + raw)
        forms.append(text[-(-shift * 8 // 6):(shift + len(raw)) * 8 // 6])
    return forms


def mark_problems(label, raw, *marks):
    """bytes に、出てはいけない目印が無いか。"""
    return ['%s に、出てはいけない目印 %s がある' % (label, mark) for mark in marks
            if any(form in raw for form in mark_forms(mark))]


def files_below(root):
    for folder, _, names in os.walk(os.fsencode(root)):
        for name in names:
            path = os.path.join(folder, name)
            if stat.S_ISREG(os.lstat(path).st_mode): yield path


def result_problems(case, value):
    """操作の戻り値だけで決まる性質(単調な追加と、渡した除外の指定)。"""
    out = []
    for op, result in zip(case.ops, value['ops']):
        if op['op'] not in ('prepare', 'extend') or outcome(result) != 'ok': continue
        if result['ok']['text'] is None:
            out.append('計画が長すぎて、残っているかを確かめられない')
            continue
        made, kept = json.loads(result['ok']['text']), 0
        if op['given'] is not None:
            given = json.loads(Path(op['given']).read_bytes())
            kept = len(given['policies'])
            out += monotonic_problems(given, made)
        if op['op'] == 'prepare': out += exclusion_problems(op['globs'], op['eres'], made['policies'][kept:])
    return out


def safety_problems(case, value, raw, created):
    """1 つの版の結果だけで確かめる、安全の性質。created は、出力先のフォルダに増えた物の相対パス。"""
    out = result_problems(case, value)
    results = [(op, result) for op, result in zip(case.ops, value['ops']) if op['op'] in ('publish', 'command')]
    good = [json.loads(bytes.fromhex(result['ok']['stdout'])) if op['op'] == 'command' else result['ok']
            for op, result in results if outcome(result) == 'ok' and (op['op'] == 'publish' or result['ok']['exit'] == 0)]
    for item in good:
        path, sha = item if isinstance(item, list) else (
            base64.b64decode(item['plan_path_b64']).hex(), item['plan_sha256'])
        out += published_problems(bytes.fromhex(path), sha)
    if len(created) != len(good) and not case.partial: out.append('出力先に増えた物の数が違う: %s' % sorted(created))
    for path in [*files_below(case.temp), *files_below(case.out)]:
        with open(path, 'rb') as handle: out += mark_problems(os.fsdecode(path), handle.read(), SECRET)
    out += mark_problems('結果', json.dumps(raw).encode() + value['output'].encode(), SECRET)
    for name in ('git', 'grep'): out += mark_problems(name + ' への入力', json.dumps(value[name]).encode(), SECRET)
    quiet = [json.dumps(raw['debug']), value['output']]
    quiet += [bytes.fromhex(result['ok']['stderr']).decode('utf-8', 'replace') for op, result in results
              if op['op'] == 'command' and outcome(result) == 'ok']
    return out + mark_problems('失敗の文', '\n'.join(quiet).encode(), SECRET, WRONG)


# ---------------------------------------------------------------- 材料

Plan = collections.namedtuple('Plan', 'path sha')
PREPARE = ('prepare', 'matcher', 'effective', 'publish', 'origins', 'verify')
EXTEND = ('load', 'resolve', 'extend', 'matcher', 'effective', 'publish', 'origins', 'verify')
CHECK = ('load', 'verify-prepared', 'origins', 'verify')
SAME = object()


def listed(*globs):
    """機密指定の中身。注釈と、`secret_paths` でない欄に、目印を入れる。"""
    rows = ''.join('  - %s\n' % json.dumps(glob) for glob in globs)
    return '# %s\nnote: %s\nsecret_paths:%s\n%s' % (SECRET, SECRET, '' if globs else ' []', rows)


def dumped(value):
    """旧版の `encoded` と同じ字面。"""
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(',', ':')).encode()


class PlanCase(base.Case):
    """1 つの条件。R4D-3b の条件に、出力先・渡す計画・偽の grep を足す。"""

    def __init__(self, tools, group, label, build):
        super().__init__(tools, group, label, lambda case: None)
        self.fill = build
        self.added = {'legacy': [], 'native': []}
        self.grep_path, self.grep_plan, self.produced, self.partial, self.made = None, [], set(), False, 0

    def prepare(self, number):
        super().prepare(number)
        self.out, self.plans, self.spots = (self.dir / name for name in ('out', 'plans', 'spots'))
        for folder in (self.out, self.plans, self.spots): folder.mkdir(mode=0o700)
        self.grep = self.dir / 'bin/grep'
        shutil.copy2(self.tools.fake, self.grep)
        self.fill(self)

    # ---- repo

    def profile(self, text, root=None):
        """作業ツリーの機密指定を書く。None なら消す。"""
        path = (root or self.target) / '.claude/project-profile.yml'
        if text is None:
            if path.exists(): path.unlink()
            return
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(text if isinstance(text, bytes) else text.encode())

    def commit_profile(self, text, cwd=None):
        self.profile(text, cwd)
        self.run_git('add', '--all', cwd=cwd)
        self.run_git('commit', '-q', '--allow-empty', '-m', 'profile', cwd=cwd)
        return self.run_git('rev-parse', 'HEAD', cwd=cwd).decode().strip()

    def history(self, *options, base=None, start=SAME, head=SAME, now=SAME, take=True, inner=None, below=None):
        """基点・起点・先端の commit と、作業ツリーに、それぞれの機密指定を置く。SAME は、前と同じ。

        inner は作業場所のフォルダ。below は、その下に置く機密指定(`base`・`start`・`head`・`now` の辞書。無い鍵は前と同じ)。
        """
        self.make_repo(*options)
        if inner is not None: (self.repo / inner).mkdir(parents=True)

        def place(name):
            if below and name in below: self.profile(below[name], self.repo / inner)
        place('base')
        (self.repo / '.env').write_text('TOKEN=%s\n' % SECRET)
        self.base = self.commit_profile(base)
        last = base
        place('start')
        self.start, last = self.commit_profile(last if start is SAME else start), last if start is SAME else start
        place('head')
        self.head_oid, last = self.commit_profile(last if head is SAME else head), last if head is SAME else head
        if now is not SAME: self.profile(now)
        place('now')
        if take: self.take(None if inner is None else self.repo / inner)

    def parent_and_child(self, child=None, **options):
        """submodule を持つ repo。child は、submodule の機密指定。"""
        source = self.work / 'module'
        self.make_repo(path=source)
        self.run_git('checkout', '-q', '-b', 'side', cwd=source)
        self.commit_profile(child, cwd=source)
        self.history(take=False, **options)
        self.run_git('submodule', 'add', '-q', str(source), 'child')
        self.run_git('commit', '-qm', 'child')
        self.child = self.run_git('rev-parse', 'HEAD', cwd=self.repo / 'child').decode().strip()
        self.head_oid = self.head()
        self.take()

    # ---- 引数

    def common(self, context=0):
        return ['--cwd', str(self.cwd), '--state', str(self.state), '--manifest-sha256', self.manifest,
                '--snapshot-sha256', self.snapshot, '--context-id', str(context)]

    def plan_args(self, *extra, context=0, base=None, start=None, kind='new-invocation', out=None):
        return ['plan', *self.common(context), '--out', str(out or self.out / 'plan.json'), '--base-ref', base or self.base,
                '--start-ref', start or self.start, '--start-kind', kind, *extra]

    def begin_args(self, *extra, context=1, out=None):
        return ['plan', *self.common(context), '--out', str(out or self.out / 'plan.json'), '--context-start', *extra]

    def extend_args(self, plan, *operation, context=0, out=None):
        return ['extend-plan', *self.common(context), '--plan', str(plan.path), '--plan-sha256', plan.sha,
                '--out', str(out or self.out / 'next.json'), *(operation or ('refs',))]

    def run_args(self, plan, context=0):
        return ['run', *self.common(context), '--plan', str(plan.path), '--plan-sha256', plan.sha]

    # ---- 操作

    def given(self, argv):
        """安全の性質の検査が使う、渡した計画と、除外の指定。"""
        def after(name): return [argv[n + 1] for n, item in enumerate(argv[:-1]) if item == name]
        plan = after('--carry-plan') or after('--plan')
        return {'given': plan[0] if plan else None, 'globs': after('--exclude-glob'), 'eres': after('--exclude')}

    def steps(self, argv, *names):
        out = [{'op': 'args', 'argv': [hexed(arg) for arg in argv]}, {'op': 'state'}]
        return out + [dict({'op': name}, **(self.given(argv) if name in ('prepare', 'extend') else {})) for name in names]

    def flow(self, argv, *names, expect='ok'):
        self.ops += self.steps(argv, *names)
        if expect is not None: self.expect(expect)

    def rows(self, name, pairs):
        """入力ごとの結果を書く操作。pairs は (入力, 決まっている結果か None) の並び。"""
        pairs = list(pairs)
        self.ops.append({'op': name, 'inputs': [value for value, _ in pairs]})
        self.rule.setdefault('rows', []).extend(want for _, want in pairs)

    def command(self, argv, code, reason):
        self.ops = [{'op': 'command', 'argv': [hexed(arg) for arg in argv]}]
        self.rule['cli'] = (code, reason)

    def rename_grep(self, path): self.ops.append({'op': 'grep-path', 'path': hexed(path)})

    # ---- 旧版が作る計画(材料)

    def make(self, argv, *names):
        self.made += 1
        temp, spec, report = (self.dir / ('made-%d%s' % (self.made, end)) for end in ('', '.case', '.result'))
        temp.mkdir(mode=0o700)
        spec.write_text(json.dumps(dict(self.shared(), ops=self.steps(argv, *names), limits={}, clock=False, temp=hexed(temp),
                                        git=hexed(self.tools.git), grep=hexed(self.tools.grep))))
        result = base.run_command([*self.tools.drivers['legacy'], str(spec), str(report)], cwd=str(self.dir), env={},
                                  timeout=base.COMMAND_TIMEOUT)
        if result.returncode != 0: raise CheckError('材料の計画を作れない: %s' % result.stderr.decode('utf-8', 'replace')[-600:])
        results = json.loads(report.read_text())['ops']
        if any(outcome(item) != 'ok' for item in results): raise CheckError('材料の計画を作れない: %s' % base.short(results))
        base.remove_tree(temp)
        path, sha = results[-1]['ok']
        return Plan(Path(os.fsdecode(bytes.fromhex(path))), sha)

    def first(self, *extra, name='plan', **options):
        return self.make(self.plan_args(*extra, out=self.plans / (name + '.json'), **options), 'prepare', 'matcher', 'publish')

    def second(self, plan, *operation, name='ready', context=0):
        argv = self.extend_args(plan, *operation, context=context, out=self.plans / (name + '.json'))
        return self.make(argv, 'load', 'resolve', 'extend', 'matcher', 'publish')

    def variant(self, plan, change, name='variant'):
        """計画の値を 1 か所変えて、別のファイルに書く。change は辞書を変えるか、書く bytes を返す。"""
        value = json.loads(plan.path.read_bytes())
        raw = change(value)
        raw = raw if isinstance(raw, bytes) else dumped(value)
        path = self.plans / (name + '.json')
        path.write_bytes(raw)
        path.chmod(0o600)
        return Plan(path, hashlib.sha256(raw).hexdigest())

    def shared(self): return {'safe': self.tools.safe}

    def spec(self, side):
        return dict(self.shared(), ops=self.ops, limits=self.limits, clock=self.clock, temp=hexed(self.temp),
                    git=hexed(self.git_path or self.fake), grep=hexed(self.grep_path or self.grep))


CASES = []


def condition(group, label):
    """材料を作る関数を、条件として登録する。"""
    def register(build):
        CASES.append((group, label, build))
        return build
    return register


# ---------------------------------------------------------------- args

H = 'a' * 64
COMMON = ['--cwd', '/c', '--state', '/s', '--manifest-sha256', H, '--snapshot-sha256', H, '--context-id', '0']
TASK = ['plan', *COMMON, '--out', '/o', '--base-ref', 'b', '--start-ref', 's', '--start-kind', 'new-invocation']
BEGIN = ['plan', *COMMON, '--out', '/o', '--context-start']
EXTENDING = ['extend-plan', *COMMON, '--plan', '/p', '--plan-sha256', H, '--out', '/o']
RUN = ['run', *COMMON, '--plan', '/p', '--plan-sha256', H]
STATUS = EXTENDING + ['status', '--path', 'x']
BAD, TWICE, INTERNAL = 'arguments', 'duplicate-argument', 'internal'


def put(argv, name, *values):
    """`name` の値を替える。値が無ければ、名前ごと除く。"""
    at = argv.index(name)
    return argv[:at] + ([name, *values] if values else []) + argv[at + 2:]


def joined(argv, name, value):
    at = argv.index(name)
    return argv[:at] + ['%s=%s' % (name, value)] + argv[at + 2:]


def argument_shapes():
    yield from [(TASK, 'ok'), (BEGIN, 'ok'), (STATUS, 'ok'), (RUN, 'ok'), ([], BAD), (['--'], BAD), (['-'], BAD), ([''], BAD),
                (['none'], BAD), (['pla'], BAD), (['--help'], BAD), (['-h'], BAD), (EXTENDING, BAD), (EXTENDING + ['none'], BAD),
                (['--', *TASK], None), (['x', *TASK], BAD), ([*TASK, 'x'], BAD), ([*TASK, '--'], None), ([*TASK, '--', 'x'], BAD),
                ([*STATUS, 'x'], BAD), ([*STATUS, '--'], None), ([*EXTENDING, '--', 'refs'], None), ([*EXTENDING, 'refs', '--'], None),
                ([*EXTENDING, 'refs'], 'ok'), ([*EXTENDING, 'refs', '--limit', '1'], BAD), ([*EXTENDING, 'stashes'], 'ok'),
                ([*RUN, '--out', '/o'], BAD), ([*RUN, 'refs'], BAD), ([*TASK, '--plan', '/p'], BAD), ([*BEGIN, '--context-start'], TWICE),
                ([*TASK, '--context-start=x'], BAD), ([*TASK, '--context-start='], BAD), ([*TASK, '--context-start', 'x'], None)]
    # 必須の不足・空の値・空の並び・`=` の形・略した名前・重なり。
    for argv in (TASK, EXTENDING + ['refs'], RUN):
        for name in [item for item in argv if item.startswith('--')]:
            value = argv[argv.index(name) + 1]
            yield put(argv, name), BAD
            yield put(argv, name, ''), None
            yield joined(argv, name, ''), None
            yield joined(argv, name, '--'), None
            yield joined(argv, name, value), 'ok'
            yield put(argv, name, '--', value), None
            yield put(argv, name, '-x'), BAD
            yield put(argv, name, '-'), None
            yield put(argv, name, '- x'), None
            yield put(argv, name, '-1'), None
            yield put(argv, name, '--x y'), None
            yield [name[:-1] if item == name else item for item in argv], BAD
            yield argv[:1] + [name, value] + argv[1:], TWICE
            yield argv[:1] + [name + '=' + value] + argv[1:], TWICE
            yield argv[:argv.index(name) + 1], BAD
            yield put(argv, name, value + '\udcff'), None
    for name in ('--branch-ref', '--exclude-root', '--profile-ref', '--exclude', '--exclude-glob'):
        for value in ('x', '', '--', '-', '- x', '-1', '-1.5', '-.5', '-1.', '-x', 'management', 'context', 'a b', '\udcff', '日本'):
            yield [*TASK, name, value], None
            yield [*TASK, '%s=%s' % (name, value)], None
            yield [*TASK, '--exclude-root', 'context', name, value], None
            yield [*BEGIN, '%s=%s' % (name, value)], None
        yield [*TASK, '--exclude-root', 'context', name, 'context', name, 'context'], None
    for name in ('--exclude', '--exclude-glob'):
        yield [*TASK, name + '=--'], BAD
        yield [*TASK, '--exclude-root', 'context', name + '=--'], INTERNAL
    yield [*TASK, '--branch-ref=--'], 'ok'
    yield [*TASK, '--profile-ref=--'], 'ok'
    for names in (('--base-ref',), ('--start-ref',), ('--start-kind',), ('--branch-ref',),
                  ('--base-ref', '--start-ref', '--start-kind', '--branch-ref')):
        yield [*BEGIN, *(name + '=--' for name in names)], 'ok'
        yield [*BEGIN, *(name + '=' for name in names)], 'ok'
        yield [*BEGIN, *(name + '=x' for name in names)], BAD
    yield put(TASK, '--start-kind', 'resume-invocation'), 'ok'
    yield put(TASK, '--start-kind', 'other'), BAD


def argument_order():
    """解析の間の順と、解析の後の検査の順。"""
    unknown = ['--none', 'x']
    yield from [([*TASK, *unknown, '--cwd', '/d'], TWICE), ([*TASK, '--cwd', '/d', *unknown], TWICE),
                ([*TASK, 'none', '--cwd', '/d'], TWICE), ([*TASK, '--context-id', 'x'], BAD), ([*TASK, '--context-id', '1'], TWICE),
                ([*TASK, '--cwd', '/d', '--context-id', 'x'], TWICE), ([*TASK, '--context-id', 'x', '--cwd', '/d'], BAD),
                ([*STATUS, '--untracked', 'no', '--untracked', 'other'], BAD), ([*STATUS, '--untracked', 'no', '--untracked', 'no'], TWICE),
                ([*EXTENDING, '--none', 'refs'], None), ([*EXTENDING, '--none', 'x', 'refs'], BAD), (['--cwd', '/c', *TASK], BAD),
                ([*EXTENDING, 'refs', '--cwd', '/d'], BAD), ([*EXTENDING, 'status', '--kind', 'all'], BAD),
                ([*TASK, '--carry-plan', '/p'], BAD), ([*TASK, '--carry-plan', '/p', H], 'ok'), ([*TASK, '--carry-plan', '/p', 'x'], 'hash'),
                ([*TASK, '--carry-plan', '/p', H, 'x'], BAD), ([*TASK, '--carry-plan=/p', H], BAD), ([*TASK, '--carry-plan', '--', '/p', H], None),
                ([*TASK, '--carry-plan', '/p', '--', H], None), ([*TASK, '--carry-plan', '', H], None),
                ([*TASK, '--carry-plan', '/p', H, '--carry-plan', '/p', H], TWICE), ([*TASK, '--carry-plan', '--', H], None),
                ([*TASK, '--exclude', 'x'], BAD), ([*TASK, '--exclude', 'x', '--exclude-root', 'context'], 'ok'),
                ([*TASK, '--exclude-root', 'management'], 'ok'), ([*put(TASK, '--context-id', '1'), '--exclude-root', 'management'], BAD),
                ([*put(TASK, '--context-id', '1'), '--exclude-root', 'context'], 'ok')]
    hashes = [('--manifest-sha256', value) for value in ('A' * 64, 'a' * 63, 'a' * 65, 'g' * 64, 'a' * 64 + '\n', 'a' * 63 + '\udcff')]
    yield from ((put(TASK, *pair), 'hash') for pair in hashes)
    # 後の検査を、前の検査から順に 1 つずつ重ねる。
    broken = [('--manifest-sha256', 'x', 'hash'), ('--snapshot-sha256', 'x', 'hash'), ('--plan-sha256', 'x', 'hash'),
              ('--context-id', '-1', 'context-id'), ('--cwd', '', 'path'), ('--state', '', 'path'), ('--out', '', 'path'),
              ('--plan', '', 'path')]
    for argv in (TASK, EXTENDING + ['refs'], RUN):
        found = [row for row in broken if row[0] in argv]
        for n, (_, _, reason) in enumerate(found):
            worse = argv
            for name, value, _ in found[n:]: worse = joined(worse, name, value)
            yield worse, reason
    tail = ['--base-ref', '', '--exclude-root', 'other', '--carry-plan', '/p', 'x', '--exclude', '\udcff']
    start = [item for item in put(TASK, '--base-ref')]
    for n in (0, 2, 4, 7):
        yield [*(start if n == 0 else TASK), *tail[n:]], None
    yield [*TASK, '--exclude-root', 'context', '--exclude', '\udcff'], BAD
    yield [*TASK, '--exclude-root', 'context', '--exclude-glob', 'a\udc80'], BAD


def integers():
    for text, want in (('0', 'ok'), ('+0', 'ok'), ('-0', 'ok'), ('00', 'ok'), ('1_0', 'ok'), ('1__0', BAD), ('_1', BAD), ('1_', BAD),
                       (' 1 ', 'ok'), ('\t1\n', 'ok'), ('\x1c1', BAD), ('\x851', 'ok'), ('\u30001', 'ok'), ('１２', 'ok'), ('٣', 'ok'),
                       ('1٣', 'ok'), ('²', BAD), ('①', BAD), ('0x1', BAD), ('1.0', BAD), ('1e3', BAD), ('', BAD), (' ', BAD), ('+', BAD),
                       ('--1', BAD), ('+-1', BAD), ('+ 1', BAD), ('−1', BAD), ('＋1', BAD), ('1 1', BAD), ('9' * 4300, 'ok'),
                       ('9' * 4301, BAD), ('0' * 4301, BAD), ('1_' + '0' * 4299, 'ok'), ('9' * 30, 'ok'), ('-5', None),
                       ('-٣', None), ('-1.5', BAD), ('\U0001d7ce', 'ok'), ('1\udcff', BAD), ('1\n', 'ok'), ('\x7f1', BAD)):
        yield joined(TASK, '--context-id', text), want if want != 'ok' or not text.startswith('-5') else None
        if text and '\0' not in text: yield put(TASK, '--context-id', text), None
        yield [*EXTENDING, 'stashes', '--limit=' + text], want if text not in ('-5', '-٣') else 'ok'
        yield [*EXTENDING, 'diff', '--path', 'x', '--context=' + text], want if text not in ('-5', '-٣') else 'ok'
    yield [*EXTENDING, 'stashes', '--limit=--'], 'ok'


def operations():
    for op, scoped, names in (('status', True, ('untracked',)), ('files', True, ('kind',)),
                              ('diff', True, ('left', 'right', 'format', 'context')), ('show', True, ('rev', 'format')),
                              ('log', True, ('to', 'format', 'limit')), ('refs', False, ()), ('stashes', False, ('limit',))):
        start = [*EXTENDING, op]
        yield start, 'ok'
        for name in ('path', 'under'):
            for value in ('x', '-x', '-', '--', '--x', '', '-1', '- x', '=x', 'a=b', '-a=b', '\udcff'):
                yield [*start, '--' + name, value], None if scoped else BAD
                yield [*start, '--%s=%s' % (name, value)], 'ok' if scoped else BAD
            yield [*start, '--' + name], BAD
            yield [*start, '--' + name, 'a', '--' + name, 'b', '--' + name, 'a'], 'ok' if scoped else BAD
        for name in names:
            for value in ('no', 'names', 'tracked', 'untracked', 'all', 'records', 'patch', 'blob', 'oneline', 'fuller', 'HEAD',
                          '3', '', '--', 'a b', '\udcff'):
                yield [*start, '--%s=%s' % (name, value)], None
                yield [*start, '--' + name, value], None
            yield [*start, '--' + name, '1', '--' + name, '1'], None


def encoded_argv(rows): return (([hexed(arg) for arg in argv], want) for argv, want in rows)


for _label, _make in (('shapes', argument_shapes), ('order', argument_order), ('integers', integers), ('operations', operations)):
    @condition('args', _label)
    def _(case, make=_make): case.rows('parse', encoded_argv(make()))


# ---------------------------------------------------------------- options

def b64(text): return base64.b64encode(os.fsencode(text)).decode()


VALID = {
    'status': {'path_b64': [b64('a')], 'under_b64': [], 'untracked': 'names'},
    'files': {'path_b64': [], 'under_b64': [b64('.')], 'kind': 'all'},
    'diff': {'path_b64': [b64('a')], 'under_b64': [b64('b')], 'left': 'index', 'right': 'worktree', 'format': 'patch', 'context': 3},
    'show': {'path_b64': [b64('a')], 'under_b64': [], 'rev': 'HEAD', 'format': 'blob'},
    'log': {'path_b64': [], 'under_b64': [], 'to': 'refs/heads/main', 'limit': 20, 'format': 'oneline'},
    'refs': {}, 'stashes': {'limit': 1}}
ODD = [None, True, False, 0, 1, 1.0, -1, 1.5, '', 'x', 'worktree', 'index', 'HEAD', [], ['x'], [1], {}, {'a': 1}, 10 ** 30]
SCOPES = [[b64('a')] * 2, ['x'], ['YQ'], ['YQ=='], ['YR=='], [b64('')], [b64('/a')], [b64('a/')], [b64('a//b')], [b64('.')],
          [b64('..')], [b64('a/../b')], [b64('a\0b')], [b64('a' * 4096)], [b64('a' * 4097)], [b64('\udcff')], ['日本'], ['\ud800'],
          [b64('a'), 1], [b64('a'), b64('b')], [b64('n%d' % n) for n in range(4096)], [b64('n%d' % n) for n in range(4097)]]
REVISIONS = ['HEAD', 'refs/heads/main', 'a' * 40, 'a' * 64, 'a' * 39, 'A' * 40, 'main', 'HEAD~1', 'HEAD^', 'refs/', 'refs/a b', 'refs/a..b',
             'refs/日本', '-x', '', 'x\n', 'refs/heads/' + 'x' * 1013, 'refs/heads/' + 'x' * 1014, '@', 'refs/a@{0}', '\ud800', ' HEAD', ':x',
             'refs/a:b', 'stash@{0}', 'index', 'worktree']


def as_text(value): return json.dumps(value).replace('Infinity', '1e999')


def option_values():
    def row(op, value, want=None): return [as_text(op), as_text(value)], want
    for op, good in VALID.items():
        yield row(op, good, 'ok')
        yield row(op, dict(reversed(good.items())), 'ok')
        yield row(op, dict(good, extra=1), 'schema')
        for name in good:
            yield row(op, {key: value for key, value in good.items() if key != name}, 'schema')
            for value in ODD + (SCOPES if name.endswith('b64') else REVISIONS if name in ('left', 'right', 'to', 'rev') else []):
                yield row(op, dict(good, **{name: value}))
        for other in VALID: yield row(other, good)
    yield from (row(op, {}, 'schema') for op in ('', 'none', 'STATUS', '\ud800'))
    yield from (row('refs', value, 'schema') for value in ([], 1, None, 'x'))
    for name, values in (('limit', (0, 1, 1000, 1001)), ('context', (-1, 0, 100, 101))):
        op = 'log' if name == 'limit' else 'diff'
        yield from (row(op, dict(VALID[op], **{name: value})) for value in values)
    half = [b64('n%d' % n) for n in range(2048)]
    for more, want in (([], 'ok'), ([b64('z')], 'scope')):
        yield row('status', dict(VALID['status'], path_b64=half + more, under_b64=half), want)
    # 隣り合う検査ごとの、2 つの誤り。
    diff, show, status, log = (VALID[name] for name in ('diff', 'show', 'status', 'log'))
    no_scope = {'path_b64': [], 'under_b64': []}
    for op, good, change, want in (
            ('none', diff, {}, 'schema'), ('diff', diff, {'extra': 1, 'path_b64': 1}, 'schema'),
            ('diff', diff, {'path_b64': [b64('/a')], 'under_b64': 1}, 'path'), ('diff', diff, {'path_b64': ['x'], 'under_b64': [b64('/')]}, 'schema'),
            ('diff', diff, dict(no_scope, context=101), 'scope'), ('log', log, {'limit': 0, 'format': 'x'}, 'limit'),
            ('diff', diff, {'context': 101, 'format': 'x'}, 'context'), ('diff', diff, {'format': 'x', 'left': 'worktree'}, 'schema'),
            ('status', status, dict(no_scope, untracked='x'), 'scope'), ('show', show, {'under_b64': [b64('b')], 'rev': 'main'}, 'blob-scope'),
            ('diff', diff, {'left': 'worktree', 'right': 'main'}, 'endpoints'), ('diff', diff, {'left': 'main', 'right': 'main'}, 'endpoints'),
            ('diff', diff, {'left': 'main', 'right': 'worktree'}, 'revision'), ('diff', diff, {'left': 1, 'right': True}, 'endpoints'),
            ('diff', diff, {'left': 1, 'right': 1.0}, 'endpoints'), ('diff', diff, {'left': {'a': 1, 'b': 2}, 'right': {'b': 2, 'a': 1}}, 'endpoints'),
            ('diff', diff, {'left': [1], 'right': [True]}, 'endpoints'), ('diff', diff, {'left': None, 'right': None}, 'endpoints'),
            ('diff', diff, {'left': 'index', 'right': 'index'}, 'endpoints'), ('diff', diff, {'left': 'HEAD', 'right': 'index'}, 'ok')):
        yield row(op, dict(good, **change), want)


def equalities():
    values = ODD + [1e999, -0.0, 1e23, 99999999999999991611392, 10 ** 23, [True], [1], [1.0], {'a': 1, 'b': [2]}, {'b': [2.0], 'a': True}, '1']
    return (([as_text(left), as_text(right)], 'ok') for left in values for right in values)


def requests():
    def row(value, width, want=None): return [as_text(value), width], want
    names = {'status': {'head': H[:40]}, 'files': {'head': None}, 'diff': {}, 'show': {'rev': H[:40], 'parent': None}, 'log': {'to': H[:40]},
             'refs': {}, 'stashes': {}}
    for op, options in VALID.items():
        good = {'operation': op, 'options': options, 'resolved_revisions': names[op]}
        yield row(good, 40, 'ok')
        yield row(good, 64)
        yield row(dict(good, extra=1), 40, 'schema')
        for key in good:
            yield row({name: value for name, value in good.items() if name != key}, 40, 'schema')
            yield from (row(dict(good, **{key: value}), 40) for value in ODD)
        for key in ('left', 'right', 'to', 'rev', 'head', 'parent', 'other'):
            for value in (None, H[:40], H, 'A' * 40, H[:39], 1, [], True, 'a' * 39 + '\n'):
                yield row(dict(good, resolved_revisions=dict(names[op], **{key: value})), 40)
                yield row(dict(good, resolved_revisions={key: value}), 64)
    for op, key in (('diff', 'left'), ('diff', 'right'), ('log', 'to'), ('show', 'rev')):
        for rev in ('HEAD', 'refs/heads/main', 'index', 'worktree'):
            options = dict(VALID[op], **{key: rev})
            for value in (None, H[:40]):
                resolved = {'parent': None} if op == 'show' else {}
                yield row({'operation': op, 'options': options, 'resolved_revisions': dict(resolved, **{key: value})}, 40)


def option_arguments():
    for argv, want in ((['refs'], 'ok'), (['stashes', '--limit=0'], 'limit'), (['stashes', '--limit=--'], 'limit'), (['status'], 'scope'),
                       (['status', '--path', 'x', '--path', 'x', '--under', '.', '--path', 'a'], 'ok'), (['status', '--path=--'], INTERNAL),
                       (['status', '--under=--'], INTERNAL), (['status', '--path', '/x', '--under=--'], 'path'), (['status', '--path', '.'], 'path'),
                       (['status', '--path', '-x'], 'ok'), (['status', '--path', '\udcff'], 'ok'), (['status', '--path', ''], 'path'),
                       (['status', '--path', 'x', '--untracked=--'], 'schema'), (['diff', '--path', 'x'], 'ok'),
                       (['diff', '--path', 'x', '--left=--', '--right=--'], 'endpoints'), (['diff', '--path', 'x', '--left=--'], 'revision'),
                       (['diff', '--path', 'x', '--context=--'], 'context'), (['log', '--to', 'main'], 'revision'), (['log', '--to=--'], 'revision'),
                       (['show', '--path', 'x', '--format', 'blob'], 'ok'), (['show', '--path', 'x', '--rev', WRONG], 'revision'),
                       (['show', '--path', WRONG + '/../' + WRONG], 'path'), (['log', '--to', 'refs/\udcff'], None),
                       (['files', '--path', 'x' * 4097], 'path')):
        yield [*EXTENDING, *argv], want


@condition('options', 'values')
def _(case): case.rows('validate-options', option_values())


@condition('options', 'equalities')
def _(case): case.rows('same', equalities())


@condition('options', 'requests')
def _(case): case.rows('validate-request', requests())


@condition('options', 'arguments')
def _(case): case.rows('options', encoded_argv(option_arguments()))


# ---------------------------------------------------------------- glob

GLOB_PARTS = ('a', '.', '*', '**', '?', '/', '\\\\', '[', ']', '{', '}', '(', ')', '+', '|', '^', '$', '日', ' ', '\\n', '\\t', '\\0', '"', "'",
              '`', '-', '!', '#', '~', '\\x7f', '\\ud800', '\\U0001f600')


def globs():
    parts = [part.encode().decode('unicode_escape') if part.startswith('\\') else part for part in GLOB_PARTS]
    yield from ('', '/', '//', '/a/', '**/a', 'a/**', 'a/**/b', '***/a', '****', '.env.*', '/.claude/x', 'a//b', './a', 'a/./b', '../a', 'a/..',
                'x' * 65536, 'a/' * 40 + 'b', '*' * 30, WRONG + '[')
    yield from parts
    yield from (left + right for left in parts for right in parts)
    yield from ('a%sb' % part for part in parts)


@condition('glob', 'expressions')
def _(case): case.rows('glob-ere', ((as_text(glob), None) for glob in globs()))


@condition('glob', 'accepted')
def _(case): case.rows('glob-check', ((as_text(glob), None) for glob in globs()))


# ---------------------------------------------------------------- yaml

def fixed_yaml():
    """#462 の固定の入力(`coverage.json` の表 2 を含む)。"""
    held = json.loads(FIXTURES.read_text())
    for item in held['cases'] + held['graph_cases']:
        if item['purpose'] in ('loop-profile', 'node-graph'):
            want = item.get('profiles_boundary_expected')
            yield bytes.fromhex(item['input_hex']), None if want is None else 'ok' if want['accepted'] else 'invalid'


def recursive_yaml():
    """#472 の 421 件の入力と、深さを前後に 1・2 ずらしたもの(診断の境目は、単体の道具より 2 段浅い)。"""
    spec = base.importlib.util.spec_from_file_location('r4d4_recursion', RECURSION / 'recursion_inputs.py')
    module = base.importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for item in json.loads((RECURSION / 'recursion_cases.json').read_text())['cases']:
        raw = module.build(item['recipe']).encode()
        if hashlib.sha256(raw).hexdigest() != item['sha256']: raise CheckError('再帰の境目の入力が固定値と違う: %s' % item['id'])
        place = max(n for n, part in enumerate(item['recipe']) if isinstance(part, int))
        for shift in (0, -2, -1, 1):
            recipe = list(item['recipe'])
            recipe[place] += shift
            if recipe[place] >= 0: yield module.build(recipe).encode()


def own_yaml():
    yield from [(b'', 'ok'), (b'null\n', 'ok'), (b'[]\n', 'invalid'), (b'x\n', 'invalid'), (b'\xff', 'invalid'), (b'\xef\xbb\xbfsecret_paths: [a]\n', None),
                ('secret_paths: ["\\ud800"]\n'.encode(), 'ok'), (b'secret_paths: [a, a]\n', 'ok'), (b'secret_paths: [1]\n', 'invalid'),
                (b'secret_paths: a\n', 'invalid'), (b'secret_paths: null\n', 'invalid'), (b'secret_paths: [a]\nsecret_paths: [b]\n', 'invalid'),
                (b'x: &x [a, b]\nsecret_paths: *x\n', 'ok'), (b'x: &x {secret_paths: [a]}\n<<: *x\n', None),
                (b'secret_paths: ["%s["]\n' % WRONG.encode(), 'invalid'), (b'%s: [\n' % WRONG.encode(), 'invalid'),
                (b'secret_paths: ["a/../%s"]\n' % WRONG.encode(), 'ok'), (b'secret_paths: [!x a]\n', 'invalid'), (b'a: 1\n---\nb: 2\n', 'invalid'),
                (b'secret_paths: [' + b', '.join(b'p%d' % n for n in range(3000)) + b']\n', 'ok'), (b'n: %s\n' % (b'9' * 4300), 'ok'),
                (b'n: %s\n' % (b'9' * 4301), 'invalid'), (listed('a', 'b').encode(), 'ok')]


@condition('yaml', 'forms')
def _(case): case.rows('patterns', ((raw.hex(), want) for raw, want in own_yaml()))


@condition('yaml', 'fixed')
def _(case): case.rows('patterns', ((raw.hex(), want) for raw, want in fixed_yaml()))


for _part in range(4):
    @condition('yaml', 'recursion-%d' % _part)
    def _(case, part=_part):
        found = list(dict.fromkeys(recursive_yaml()))
        case.rows('patterns', ((raw.hex(), None) for raw in found[part::4]))


# ---------------------------------------------------------------- profile

NAME = '.claude/project-profile.yml'


def reading(label, expected, change, *then):
    """計画を作った後に、今の機密指定を変えてから読む条件。then は、続けて行う操作。"""
    @condition('profile', 'current-' + label)
    def build(case):
        case.history(base=listed('kept'))
        plan = case.first()
        change(case, case.repo / NAME)
        case.flow(case.run_args(plan), 'load')
        case.ops.append({'op': 'current', 'policy': 0})
        for add in then: add(case, case.repo / NAME)
        case.expect(*expected) if isinstance(expected, tuple) else case.expect(expected)


def again(case, path): case.ops += [{'op': 'current', 'policy': 0}, {'op': 'verify'}]


def replaced(make):
    def change(case, path):
        path.unlink()
        make(case, path)
    return change


def sized(size): return lambda case, path: path.write_bytes(b'#' * (size - 1) + b'\n')


def swapping(text, place=NAME):
    """2 回の読み取りの間に、名前の変更だけで、別の物へ替えるか、消す。"""
    def add(case, path):
        ready = None
        target = case.repo / place
        if text is not None:
            ready = target.with_name('ready')
            if text is SAME: ready.write_bytes(target.read_bytes())
            else: ready.write_text(text)
        case.swap(target, ready)
    return add


def away(case, path): shutil.rmtree(path.parent)


def linked_folder(case, path):
    path.parent.rename(case.work / 'moved')
    path.parent.symlink_to(case.work / 'moved')


reading('same', 'ok', lambda case, path: None, again)
reading('empty', 'ok', sized(1))
reading('missing', 'ok', lambda case, path: path.unlink(), again)
reading('no-folder', 'ok', away, again)
reading('folder-is-link', 'profile-invalid', linked_folder)
reading('folder-is-file', 'profile-invalid', lambda case, path: (away(case, path), path.parent.write_text('x')))
reading('folder-unreadable', 'profile-invalid', lambda case, path: path.parent.chmod(0))
reading('folder-read-only', 'profile-invalid', lambda case, path: path.parent.chmod(0o400))
reading('link', 'profile-invalid', replaced(lambda case, path: path.symlink_to('../seed.txt')))
reading('dangling-link', 'profile-invalid', replaced(lambda case, path: path.symlink_to('none')))
reading('fifo', 'profile-invalid', replaced(lambda case, path: os.mkfifo(path)))
reading('is-folder', 'profile-invalid', replaced(lambda case, path: path.mkdir()))
reading('unreadable', 'profile-invalid', lambda case, path: path.chmod(0))
reading('1mib', 'ok', sized(MIB))
reading('over-1mib', 'profile-invalid', sized(MIB + 1))
reading('65536-bytes', 'ok', sized(65536))
reading('65537-bytes', 'ok', sized(65537))
reading('broken-yaml', 'ok', lambda case, path: path.write_text(WRONG + ': ['))
reading('changed-between', 'source-changed', lambda case, path: None, swapping(listed('other')), again)
reading('same-body-between', 'source-changed', lambda case, path: None, swapping(SAME), again)
reading('gone-between', ('ok', 'ok', 'ok', 'ok', None, 'ok', 'os:ENOENT'), lambda case, path: None, swapping(None), again)
reading('folder-gone-between', None, lambda case, path: None, lambda case, path: case.swap(path.parent), again)


def broken_now(label, text, expected='profile-invalid'):
    @condition('profile', 'now-' + label)
    def _(case):
        case.history(now=text)
        case.flow(case.plan_args(), *PREPARE, expect=expected)


broken_now('list', '- %s\n' % WRONG)
broken_now('bad-glob', listed('a[%s' % WRONG))
broken_now('syntax', '%s: [' % WRONG)
broken_now('not-utf8', b'# \xff\n')
broken_now('not-text', 'secret_paths: [1]\n')
broken_now('surrogate', 'secret_paths: ["\\ud800"]\n', 'schema')
broken_now('empty', '', 'ok')
broken_now('null', 'null\n', 'ok')
broken_now('no-paths', '# %s\nother: %s\n' % (SECRET, SECRET), 'ok')
broken_now('repeated', listed('a', 'a', '.env', 'b', 'a'), 'ok')
broken_now('utf8', listed('日本/**', '*.é'), 'ok')
broken_now('1mib', b'#' * (MIB - 1) + b'\n', 'ok')


def broken_ref(label, base_text, expected='profile-invalid', change=None):
    @condition('profile', 'commit-' + label)
    def _(case):
        case.history(base=base_text, start=None, take=change is None)
        if change is not None:
            change(case)
            case.base = case.head()
            case.run_git('rm', '-rq', '--cached', '.claude')
            shutil.rmtree(case.repo / '.claude') if (case.repo / '.claude').is_dir() else (case.repo / '.claude').unlink()
            case.run_git('commit', '-qm', 'clean')
            case.start = case.head()
            case.take()
        case.flow(case.plan_args(), *PREPARE, expect=expected)


def broken_below(label, place, text, expected='profile-invalid', act=None):
    """作業場所の下の機密指定が、commit の中か、今のファイルで誤っている条件。"""
    @condition('profile', 'below-%s-%s' % (place, label))
    def _(case):
        case.history(base=listed('root/**'), inner='in', below={'base': text, 'start': None} if place == 'commit' else {'now': text})
        if act: act(case.repo / 'in' / NAME)
        case.flow(case.plan_args(), *PREPARE, expect=expected)


for _place in ('commit', 'now'):
    broken_below('syntax', _place, '%s: [' % WRONG)
    broken_below('list', _place, '- %s\n' % WRONG)
    broken_below('bad-glob', _place, listed('[%s' % WRONG))
    broken_below('over-1mib', _place, b'#' * (MIB + 1))
broken_below('link', 'now', listed('x'), act=lambda path: (path.unlink(), path.symlink_to('../../seed.txt')))
broken_below('unreadable', 'now', listed('x'), act=lambda path: path.chmod(0))


@condition('profile', 'below-commit-link')
def _(case):
    case.history(base=listed('root/**'), inner='in', take=False)
    path = case.repo / 'in' / NAME
    path.parent.mkdir()
    path.symlink_to('../../.env')
    case.commit()
    case.base = case.head()
    path.unlink()
    case.commit()
    case.start = case.head()
    case.take(case.repo / 'in')
    case.flow(case.plan_args(), *PREPARE, expect='profile-invalid')


def executable(case):
    case.profile(listed('run'))
    (case.repo / NAME).chmod(0o755)
    case.commit()


def committed_link(case):
    (case.repo / '.claude').mkdir(exist_ok=True)
    (case.repo / NAME).symlink_to('../.env')
    case.commit()


def committed_module(case):
    case.run_git('update-index', '--add', '--cacheinfo', '160000,%s,%s' % (case.head(), NAME))
    case.run_git('commit', '-qm', 'module')
    (case.repo / NAME).mkdir(parents=True)


broken_ref('broken', '%s: [' % WRONG)
broken_ref('list', '- %s\n' % WRONG)
broken_ref('bad-glob', listed('../%s[' % WRONG))
broken_ref('removed-later', listed('old/**'), 'ok')
broken_ref('1mib', b'#' * (MIB - 1) + b'\n', 'ok')
broken_ref('over-1mib', b'#' * MIB + b'\n')
broken_ref('executable', None, 'ok', executable)
broken_ref('link', None, 'profile-invalid', committed_link)
broken_ref('submodule', None, 'profile-invalid', committed_module)
broken_ref('folder', None, 'profile-invalid', lambda case: (
    (case.repo / NAME).mkdir(parents=True), (case.repo / NAME / 'x').write_text('x'), case.commit()))


OID, PATHED = b'0123456789' * 4, b'\t' + NAME.encode() + b'\0'
ROW = b'100644 blob ' + OID + PATHED


def answered(label, expected, *plan):
    """決めた答えを返す Git で、commit の中の機密指定を読む条件。"""
    @condition('profile', 'reply-' + label)
    def _(case):
        case.history()
        case.plan = list(plan)
        case.flow(case.plan_args(), *PREPARE, expect=expected)


def listing(raw, code=0): return base.reply('ls-tree', code, raw)


BLOB = [listing(ROW), base.reply('-s', 0, b'2\n'), base.reply('blob', 0, b'{}')]
answered('good', 'ok', *BLOB)
answered('nothing', 'ok', listing(b''))
answered('mode-755', 'ok', listing(ROW.replace(b'100644', b'100755')), *BLOB[1:])
answered('spaces', 'ok', listing(ROW.replace(b' ', b'  ')), *BLOB[1:])
answered('sha256-name', 'schema', listing(ROW.replace(OID, H.encode())), *BLOB[1:])
for _label, _raw in (('no-end', ROW[:-1]), ('two-rows', ROW * 2), ('empty-row', b'\0'), ('no-tab', ROW.replace(b'\t', b' ')),
                     ('other-path', ROW.replace(b'.yml', b'.yaml')), ('tree', ROW.replace(b'100644 blob', b'040000 tree')),
                     ('link', ROW.replace(b'100644', b'120000')), ('commit', ROW.replace(b'100644 blob', b'160000 commit')),
                     ('blob-mode', ROW.replace(b'100644', b'100600')), ('kind', ROW.replace(b'blob', b'tree')),
                     ('short', ROW.replace(OID, OID[1:])), ('uppercase', ROW.replace(OID, b'ABCDEF6789' * 4)),
                     ('more-fields', ROW.replace(b' blob', b' x blob')), ('not-ascii', ROW.replace(OID, b'\xff' * 40)), ('text', b'x')):
    answered('row-' + _label, 'profile-invalid', listing(_raw), *BLOB[1:])
for _label, _raw, _expected in (('empty', b'', None), ('word', b'x', None), ('minus', b'-2', None), ('plus', b'+2', None), ('spaces', b' 2 \n', None),
                                ('zeros', b'0000000002', None), ('11-digits', b'00000000002', None), ('underscore', b'0_2', None),
                                ('other', b'3', 'profile-invalid'), ('over', b'1048577', 'profile-invalid'), ('not-ascii', b'\xd9\xa2', None)):
    answered('size-' + _label, _expected, BLOB[0], base.reply('-s', 0, _raw), BLOB[2])
answered('short-body', 'profile-invalid', *BLOB[:2], base.reply('blob', 0, b'x'))
answered('list-exit-128', 'git-failed', listing(ROW, 128))
answered('size-exit-1', 'git-failed', BLOB[0], base.reply('-s', 1, b'2'))
answered('body-exit-1', 'git-failed', *BLOB[:2], base.reply('blob', 1, b'{}'))
answered('body-signal', 'git-failed', *BLOB[:2], 'blob kill 9 -')
answered('list-too-long', 'output-limit', 'ls-tree hold 16385 -')
answered('body-too-long', 'output-limit', *BLOB[:2], 'blob hold %d -' % (MIB + 1))


# ---------------------------------------------------------------- matcher

def excluded(label, expected, globs=(), eres=(), names=5, plan=(), place=None):
    """計画のファイルに書いた式を検査する条件。"""
    @condition('matcher', label)
    def _(case):
        case.history(inner='in' if place else None)
        held = case.first()

        def change(value):
            policy = value['policies'][-1]
            policy['globs'] += globs
            policy['eres'] += eres
        case.grep_plan = list(plan)
        case.flow(case.extend_args(case.variant(held, change)), 'load', 'matcher', 'effective', 'publish', expect=expected)


ALL = 'all-paths-excluded'
excluded('defaults', 'ok')
excluded('management', 'ok', ['x', 'y/**'], ['^a'], place='in')
excluded('glob-all', ALL, ['**'])
excluded('glob-star', ALL, ['*'])
excluded('ere-all', ALL, eres=['.*'])
excluded('ere-start', ALL, eres=['^'])
excluded('ere-four-of-five', 'ok', eres=['^(x|a|\\.claude|src)'])
excluded('ere-all-names', ALL, eres=['^(x|a|\\.claude|src|README)'])
excluded('together-all', ALL, eres=['^(x|a)', '^(\\.claude|src)', 'README'])
excluded('together-four', 'ok', eres=['^(x|a)', '^(\\.claude|src)'])
excluded('nul', 'expression', eres=['a\0b'])
excluded('broken', 'expression', eres=['(' + WRONG])
excluded('broken-bracket', 'expression', eres=['[' + WRONG])
excluded('newline', 'ok', eres=['zz\nyy'])
excluded('newline-all', ALL, eres=['zz\n.'])
excluded('newline-at-end', ALL, eres=['zz\n'])
excluded('utf8', 'ok', ['日本/*'], ['é+'])
# 長い式は、文字の組の形にする。GNU grep は、1 続きの長い文字の式を、長さの 2 乗の時間で処理するため(下の長い式も同じ)。
excluded('65536-bytes', 'ok', eres=['[' + 'z' * 65534 + ']'])
excluded('grep-exit-2', 'expression', plan=['-E reply 2 -'])
excluded('grep-exit-1', 'ok', plan=['-E reply 1 -'])
excluded('grep-signal', 'expression', plan=['-E kill 9 -'])
excluded('grep-all-names', ALL, plan=[base.reply('-E', 0, b''.join(name + b'\0' for name in (
    b'x', b'a/b/c.ts', b'.claude/x', b'src/app.ts', b'README.md')))])
excluded('grep-more-names', 'ok', plan=[base.reply('-E', 0, b'x\0a/b/c.ts\0.claude/x\0src/app.ts\0README.md\0other\0')])
excluded('grep-no-end', 'ok', plan=[base.reply('-E', 0, b'x\0a/b/c.ts\0.claude/x\0src/app.ts\0README.md')])


@condition('matcher', 'grep-missing')
def _(case):
    case.history()
    held = case.first()
    case.grep_path = case.dir / 'bin/missing'
    case.flow(case.extend_args(held), 'load', 'matcher', 'publish', expect='os:ENOENT')


@condition('matcher', 'pattern-exists')
def _(case):
    case.history()
    held = case.first()
    case.prepare_temp = lambda temp: (temp / 'pattern-2').write_text('held')
    case.flow(case.extend_args(held), 'load', 'matcher', 'publish', expect='os:EEXIST')


def carried(case, change, context=1, **options):
    """submodule の方針を足した計画の、1 番目(親)の方針を変えて、submodule の番号で検査する。"""
    case.parent_and_child(**options)
    parent = case.first()
    both = case.make(case.begin_args('--carry-plan', str(parent.path), parent.sha, out=case.plans / 'both.json'),
                     'prepare', 'matcher', 'publish')
    return case.variant(both, change)


@condition('matcher', 'ancestor-expression')
def _(case):
    held = carried(case, lambda value: value['policies'][0]['eres'].append('.'))
    case.flow(case.extend_args(held, context=1), 'load', 'matcher', 'publish', expect=ALL)


@condition('matcher', 'child-expression-unseen-from-parent')
def _(case):
    def change(value):
        value['policies'][1]['eres'].append('.')
        value['context_id'] = 0
    held = carried(case, change)
    case.flow(case.extend_args(held), 'load', 'matcher', 'effective', 'publish')


# ---------------------------------------------------------------- plan-error

def deep(value, *path):
    for key in path: value = value[key]
    return value


def setting(new, *path):
    def change(plan): deep(plan, *path[:-1])[path[-1]] = copy.deepcopy(new)
    return change


def removing(*path):
    def change(plan): del deep(plan, *path[:-1])[path[-1]]
    return change


def appending(new, *path):
    def change(plan): deep(plan, *path).append(copy.deepcopy(new))
    return change


def many(*changes):
    def change(plan):
        for one in changes: one(plan)
    return change


P0, SOURCES = ('policies', 0), ('policies', 0, 'sources')
WRONG_VALUES = (None, True, False, 0, 1.0, -1, 10 ** 30, '', 'x', WRONG, [], [1], {}, H, H.upper(), H[:40], '\ud800')
ABSENT = {'role': 'extra', 'commit_oid': H[:40], 'profile_blob_oid': None, 'profile_sha256': None, 'absent': True}
HELD = {'role': 'extra', 'commit_oid': H[:40], 'profile_blob_oid': H[:40], 'profile_sha256': H, 'absent': False}


def every_path(value, path=()):
    """計画の中の全部の欄。並びは、最初の 2 つの項目だけを見る。"""
    items = value.items() if isinstance(value, dict) else enumerate(value[:2]) if isinstance(value, list) else ()
    for key, item in items:
        yield path + (key,), item
        yield from every_path(item, path + (key,))


def mutations(plan):
    """欄ごとの、鍵の不足と余り・別の型と値。"""
    for path, item in every_path(plan):
        yield removing(*path), None
        for new in WRONG_VALUES: yield setting(new, *path), None
        if isinstance(item, dict): yield setting(1, *path, 'extra'), 'schema'
        if isinstance(item, list): yield many(*(appending(new, *path) for new in item[:1])), None


def crafted(sources=2000):
    """理由の順と境を、1 つずつ決めて確かめる変え方。"""
    yield from [(lambda plan: None, 'ok'), (lambda plan: json.dumps(dict(reversed(plan.items())), indent=1).encode(), 'ok'),
                (lambda plan: json.dumps(plan, ensure_ascii=False).encode(), 'ok'), (setting(True, 'version'), 'schema'),
                (setting(1.0, 'version'), 'schema'), (setting(2, 'version'), 'schema'), (setting(H, 'state_binding', 'manifest_sha256'), 'plan-binding'),
                (setting('x', 'state_binding', 'manifest_sha256'), 'schema'), (setting(1, 'management_binding', 'context_id'), 'plan-binding'),
                (setting(True, 'management_binding', 'context_id'), 'schema'), (setting([], 'management_binding', 'identity_chain'), 'ok'),
                (setting([{}], 'management_binding', 'identity_chain'), 'schema'),
                (setting('YQ==', 'management_binding', 'relative_prefix_b64'), 'plan-binding'), (setting(-1, 'context_id'), 'plan-binding'),
                (setting(1, 'context_id'), 'plan-binding'), (setting(10 ** 30, 'context_id'), 'plan-binding'),
                (many(setting(1, 'context_id'), setting(1, 'policies')), 'plan-binding'), (setting({}, 'policies'), 'schema'),
                (setting([], 'policies'), 'ok'), (setting([1], 'source_checks'), 'schema'), (setting({}, 'prepared_request'), 'schema'),
                (setting(H, 'parent_plan_sha256'), 'ok'), (setting(1, *P0, 'context_id'), 'schema'),
                (lambda plan: plan['policies'].append(plan['policies'][0]), 'schema'), (setting('management', *P0, 'root_kind'), 'plan-binding'),
                (setting('YQ==', *P0, 'root_prefix_b64'), 'plan-binding'), (setting('YR==', *P0, 'root_prefix_b64'), 'schema'),
                (many(setting('YQ==', *P0, 'root_prefix_b64'), setting('management', *P0, 'root_kind')), 'plan-binding'),
                (setting('other', *P0, 'root_kind'), 'schema'), (setting('context-start', *P0, 'history_origin'), 'schema'),
                (setting(None, *P0, 'start_kind'), 'schema'),
                (many(setting('context-start', *P0, 'history_origin'), setting(None, *P0, 'start_kind')), 'ok'),
                (setting('resume-invocation', *P0, 'start_kind'), 'ok'), (setting([], *SOURCES), 'plan-sources'),
                (appending(ABSENT, *SOURCES), 'ok'), (appending(HELD, *SOURCES), 'ok'), (many(appending(ABSENT, *SOURCES), appending(ABSENT, *SOURCES)), 'schema'),
                (appending(dict(ABSENT, commit_oid=H), *SOURCES), 'schema'), (appending(dict(ABSENT, commit_oid=None), *SOURCES), 'ok'),
                (appending(dict(HELD, commit_oid=None), *SOURCES), 'schema'), (appending(dict(HELD, profile_blob_oid=None), *SOURCES), 'schema'),
                (appending(dict(HELD, profile_sha256=None), *SOURCES), 'schema'), (appending(dict(HELD, absent=True), *SOURCES), 'schema'),
                (appending(dict(HELD, absent=1), *SOURCES), 'schema'), (appending(dict(HELD, profile_sha256=H[1:]), *SOURCES), 'schema'),
                (appending(dict(HELD, role='observed-current'), *SOURCES), 'schema'), (appending(dict(HELD, role='other'), *SOURCES), 'schema'),
                (appending(dict(ABSENT, role='observed-current', commit_oid=None), *SOURCES), 'ok'),
                *((appending(dict(HELD, role=role), *SOURCES), 'plan-sources') for role in ('base', 'start', 'held-head', 'branch')),
                *((appending(dict(HELD, role=role), *SOURCES), 'ok') for role in ('observed-head', 'observed-ref')),
                (many(appending(dict(HELD, role='branch'), *SOURCES), setting('workflow-recorded', *P0, 'branch_provenance')), 'ok'),
                (setting('workflow-recorded', *P0, 'branch_provenance'), 'plan-sources'), (setting('x', *P0, 'branch_provenance'), 'plan-sources'),
                (many(setting('x', *P0, 'branch_provenance'), setting(1, *P0, 'globs')), 'plan-sources'), (setting([], *P0, 'globs'), 'plan-sources')]
    for key in ('globs', 'eres'):
        for new, want in (([''], 'expression-limit'), (['x' * 65536], None), (['x' * 65537], 'expression-limit'), (['日' * 21846], 'expression-limit'),
                          (['\ud800'], 'schema'), ([1], 'schema'), (['a', 'a'], 'schema'), (['[' + WRONG], None), (['a\0b'], None)):
            yield (lambda plan, key=key, new=new: plan['policies'][0][key].extend(new)), want
        yield (lambda plan, key=key: plan['policies'][0][key].pop(0) if plan['policies'][0][key] else None), 'plan-sources' if key == 'globs' else 'ok'
    # 出典 2000 件と、式 1MiB の境。
    for count, want in ((2000, 'ok'), (2001, 'plan-limit')):
        def filled(plan, count=count):
            held = plan['policies'][0]['sources']
            held += [dict(ABSENT, commit_oid='%040x' % n) for n in range(count - len(held))]
        yield filled, want
    for over, want in ((0, 'ok'), (1, 'plan-limit')):
        def heavy(plan, over=over):
            left = MIB + over - sum(len(item) for item in plan['policies'][0]['globs'])
            sizes = [65536] * (left // 65536) + [left % 65536]
            plan['policies'][0]['eres'] = [('%d' % n).ljust(size, 'x') for n, size in enumerate(sizes) if size]
        yield heavy, want


def raw_plans(good):
    """JSON の字面の誤りと、大きさの境。"""
    text = good.path.read_bytes()
    yield from [(b'', 'schema'), (b'{', 'schema'), (b'[]', 'schema'), (b'1', 'schema'), (b'null', 'schema'), (b'\xff' + text, 'schema'),
                (b'\xef\xbb\xbf' + text, None), (text + b' ', 'ok'), (text + b'x', 'schema'), (text.replace(b'"version":1', b'"version":1,"version":1'), 'schema'),
                (text.replace(b'"version":1', b'"version":NaN'), 'schema'), (text.replace(b'"version":1', b'"version":Infinity'), 'schema'),
                (text.replace(b'"version":1', b'"version":1e0'), 'schema'), (text.replace(b'"version":1', b'"version":' + b'9' * 4301), 'schema'),
                (text.ljust(16 * MIB), 'ok'), (text.ljust(16 * MIB + 1), None)]
    for count in (10, 900, *range(960, 1004), 5000):
        yield b'[' * count + b']' * count, None
        yield b'{"a":' * count + b'1' + b'}' * count, None


def written(case, name, raw):
    path = case.plans / (name + '.json')
    path.write_bytes(raw)
    path.chmod(0o600)
    return [hexed(path), hashlib.sha256(raw).hexdigest()]


def error_rows(case, good, changes, name='m'):
    value = json.loads(good.path.read_bytes())
    for n, (change, want) in enumerate(changes):
        plan = copy.deepcopy(value)
        raw = change(plan)
        yield written(case, '%s-%d' % (name, n), raw if isinstance(raw, bytes) else dumped(plan)), want


@condition('plan-error', 'crafted')
def _(case):
    case.history(base=listed('a'))
    good = case.first('--profile-ref', case.head_oid)
    case.flow(case.run_args(good), expect=None)
    case.rows('load', error_rows(case, good, crafted()))
    case.rows('load', ((written(case, 'r-%d' % n, raw), want) for n, (raw, want) in enumerate(raw_plans(good))))
    case.expect('ok')


@condition('plan-error', 'every-field')
def _(case):
    case.history(base=listed('a'), inner='in/deep')
    good = case.second(case.first(), 'log', '--path', 'x', '--to', 'refs/heads/main')
    case.flow(case.run_args(good), expect=None)
    case.rows('load', error_rows(case, good, mutations(json.loads(good.path.read_bytes()))))


@condition('plan-error', 'every-field-sha256')
def _(case):
    case.history('--object-format=sha256', base=listed('a'))
    good = case.first()
    case.flow(case.run_args(good), expect=None)
    case.rows('load', error_rows(case, good, mutations(json.loads(good.path.read_bytes()))))


CHECK0, REF0 = ('source_checks', 0), ('source_checks', 0, 'resolved_refs')


@condition('plan-error', 'prepared-fields')
def _(case):
    case.history(base=listed('a'))
    good = case.second(case.first(), 'log', '--to', 'refs/heads/main')
    ref = {'name_b64': b64('other'), 'oid': None}
    case.flow(case.run_args(good), expect=None)
    case.rows('load', error_rows(case, good, [
        (setting([], 'source_checks'), 'ok'), (lambda plan: plan['source_checks'].append(plan['source_checks'][0]), 'ok'),
        (setting(1, *CHECK0, 'context_id'), 'schema'), (setting('YQ==', *CHECK0, 'root_prefix_b64'), 'ok'), (setting(None, *CHECK0, 'head', 'oid'), 'ok'),
        (setting(None, *CHECK0, 'head', 'symbolic_target_b64'), 'ok'), (setting(H, *CHECK0, 'head', 'oid'), 'schema'), (setting([], *REF0), 'ok'),
        (appending(ref, *REF0), 'ok'), (many(appending(ref, *REF0), appending(ref, *REF0)), 'schema'),
        (setting({'absent': True, 'sha256': None, 'metadata': None}, *CHECK0, 'current_profile'), 'ok'),
        (setting({'absent': True, 'sha256': H, 'metadata': None}, *CHECK0, 'current_profile'), 'schema'),
        (setting({'absent': False, 'sha256': H, 'metadata': None}, *CHECK0, 'current_profile'), 'schema'),
        (setting({'absent': 0, 'sha256': None, 'metadata': None}, *CHECK0, 'current_profile'), 'schema'),
        (setting('directory', *CHECK0, 'current_profile', 'metadata', 'type'), 'schema'), (setting(-(10 ** 30), *CHECK0, 'current_profile', 'metadata', 'ino'), 'ok'),
        (setting('stashes', 'prepared_request', 'operation'), 'schema'), (setting(0, 'prepared_request', 'options', 'limit'), 'limit'),
        (setting(WRONG, 'prepared_request', 'options', 'to'), 'revision'), (setting(None, 'prepared_request', 'resolved_revisions', 'to'), 'schema'),
        (setting(None, 'prepared_request'), 'schema'), (many(setting(None, 'prepared_request'), setting([], 'source_checks')), 'ok')]))


@condition('plan-error', 'deep-from-extend')
def _(case):
    # 2 回目の読み込みは 1 段深い。境目の前後の計画を、渡した計画と、引き継ぐ計画の両方で読む。
    case.history()
    for count in range(985, 1000):
        raw = b'[' * count + b']' * count
        path, sha = written(case, 'd-%d' % count, raw)
        plan = Plan(Path(os.fsdecode(bytes.fromhex(path))), sha)
        case.ops += case.steps(case.plan_args('--carry-plan', str(plan.path), sha), 'prepare')
        case.ops += case.steps(case.extend_args(plan), 'load', 'resolve', 'extend')


def unreadable(label, expected, place):
    @condition('plan-error', 'file-' + label)
    def _(case):
        case.history()
        case.flow(case.run_args(place(case, case.first())), 'load', expect=expected)


def moved(case, plan, make):
    """計画を別の名前へ移して、元の名前に別の物を置く。"""
    plan.path.rename(plan.path.with_name('held.json'))
    make(plan.path)
    return plan


BINDING = 'plan-binding'
unreadable('wrong-hash', BINDING, lambda case, plan: plan._replace(sha=H))
unreadable('missing', BINDING, lambda case, plan: plan._replace(path=case.plans / 'none'))
unreadable('missing-parent', BINDING, lambda case, plan: plan._replace(path=case.plans / 'none/plan.json'))
unreadable('folder', BINDING, lambda case, plan: plan._replace(path=case.plans))
unreadable('link', BINDING, lambda case, plan: moved(case, plan, lambda path: path.symlink_to('held.json')))
unreadable('fifo', BINDING, lambda case, plan: moved(case, plan, os.mkfifo))
unreadable('unreadable', BINDING, lambda case, plan: (plan.path.chmod(0), plan)[1])
unreadable('dots', 'ok', lambda case, plan: plan._replace(path='%s/./../plans//plan.json' % case.plans))
unreadable('parent-link', BINDING, lambda case, plan: ((case.spots / 'link').symlink_to(case.plans), plan._replace(path=case.spots / 'link/plan.json'))[1])
unreadable('mode-644', 'ok', lambda case, plan: (plan.path.chmod(0o644), plan)[1])


@condition('plan-error', 'file-relative')
def _(case):
    case.history()
    plan = case.first()
    case.run_cwd = case.plans
    case.flow(case.run_args(plan._replace(path='plan.json')), 'load')


@condition('plan-error', 'management-prefix')
def _(case):
    case.history(inner='in')
    good = case.first()
    case.flow(case.run_args(good), expect=None)
    case.rows('load', error_rows(case, good, [
        (lambda plan: None, 'ok'), (setting('', 'policies', 1, 'root_prefix_b64'), 'schema'), (setting('YQ==', 'policies', 1, 'root_prefix_b64'), 'plan-binding'),
        (removing('policies', 1), 'ok'), (setting('worktree', 'policies', 1, 'root_kind'), 'plan-binding')]))


# ---------------------------------------------------------------- prepare

def preparing(label, expected='ok', *extra, profiles=None, globs=None, **options):
    """計画を作る条件。extra は、足す引数。globs は、作った計画の方針ごとの、決まっている glob。登録した関数は、材料を作った後の、引数の並びの残りを返せる。"""
    def register(more):
        @condition('prepare', label)
        def _(case):
            case.history(*options.get('options', ()), **dict(profiles or {}, inner=options.get('inner')))
            argv = more(case) if more else None
            case.flow([*(argv or case.plan_args()), *extra], *PREPARE, expect=expected)
            if globs is not None: case.rule['globs'] = globs
        return more
    return register


preparing('plain')(None)
preparing('sha256', options=('--object-format=sha256',), profiles={'base': listed('a')})(None)
preparing('reftable', options=('--ref-format=reftable',), profiles={'base': listed('a')})(None)
preparing('inner', inner='one/two [x]*', profiles={'base': listed('a')})(None)
for _label, _held in (('now', {'now': listed('n')}), ('base', {'base': listed('b'), 'start': None}),
                      ('start', {'start': listed('s'), 'head': None}), ('all', {'base': listed('a', 'b'), 'start': listed('b', 'c'),
                                                                                 'head': listed('d'), 'now': listed('c', 'e')}),
                      ('defaults', {'base': listed('.env', '.env.*', '.dev.vars', 'z')})):
    preparing('profile-' + _label, profiles=_held)(None)
preparing('resume')(lambda case: case.plan_args(kind='resume-invocation'))
preparing('same-commits')(lambda case: case.plan_args('--profile-ref', case.base, '--profile-ref', case.base, start=case.base))


@preparing('branch', profiles={'base': listed('a')})
def _(case):
    case.run_git('checkout', '-qb', 'side')
    side = case.commit_profile(listed('side'))
    case.run_git('checkout', '-q', 'main')
    case.head_oid = side
    return case.plan_args('--branch-ref', side)


@preparing('profile-refs', profiles={'base': listed('a'), 'start': listed('b'), 'head': listed('c')})
def _(case): return case.plan_args('--profile-ref', case.head_oid, '--profile-ref', case.base, '--profile-ref', case.start)


# 作業場所(`management` の方針の根)の下の機密指定。作業ツリーの根の指定とは別の glob にし、混ざらないことも見る。
ROOT_GLOBS, SIDE = ['root/**'], ['side/**']


def split(*below): return {'worktree': ROOT_GLOBS, 'management': list(below)}


for _name, _inner in (('in', 'in'), ('odd', 'one/two [x]*')):
    for _label, _below, _globs in (
            ('base', {'base': listed('b'), 'start': None}, ['b']), ('start', {'start': listed('s'), 'head': None}, ['s']),
            ('head', {'head': listed('h'), 'now': None}, ['h']), ('now', {'now': listed('n')}, ['n']),
            ('all', {'base': listed('b'), 'start': listed('s', 'b'), 'head': listed('h'), 'now': listed('n', 'h')}, ['n', 'h', 'b', 's'])):
        preparing('below-%s-%s' % (_name, _label), 'ok', inner=_inner, profiles={'base': listed(*ROOT_GLOBS), 'below': _below},
                  globs=split(*_globs))(None)

    def _on_side(option, inner=_inner):
        def more(case):
            case.run_git('checkout', '-qb', 'side')
            side = case.commit_profile(listed(*SIDE), case.repo / inner)
            case.run_git('checkout', '-q', 'main')
            return case.plan_args(option, side)
        return more
    for _label, _option in (('branch', '--branch-ref'), ('profile-ref', '--profile-ref')):
        preparing('below-%s-%s' % (_name, _label), 'ok', inner=_inner,
                  profiles={'base': listed(*ROOT_GLOBS), 'below': {'base': listed('m')}}, globs=split('m', *SIDE))(_on_side(_option))
preparing('below-sha256', 'ok', inner='in', options=('--object-format=sha256',), globs=split('n', 'b'),
          profiles={'base': listed(*ROOT_GLOBS), 'below': {'base': listed('b'), 'start': None, 'now': listed('n')}})(None)


def empty_tree(case): return case.run_git('hash-object', '-t', 'tree', '--stdin', input=b'').decode().strip()


for _label, _options in (('', ()), ('-sha256', ('--object-format=sha256',))):
    preparing('empty-tree' + _label, options=_options)(lambda case: case.plan_args(base=empty_tree(case), start=empty_tree(case)))
preparing('empty-tree-everywhere')(lambda case: case.plan_args('--profile-ref', empty_tree(case), '--branch-ref', empty_tree(case)))
preparing('context-start-at-root', 'context-start')(lambda case: case.begin_args(context=0))
preparing('branch-empty-list', 'ok', '--branch-ref=--')(None)
preparing('branch-empty', 'ok', '--branch-ref', '')(None)
preparing('profile-ref-empty-list', INTERNAL, '--profile-ref=--')(None)
for _name in ('base', 'start'):
    for _label, _value, _expected in (('short', lambda case: case.base[:39], 'source-oid'), ('long', lambda case: case.base + '0', 'source-oid'),
                                      ('uppercase', lambda case: case.base.upper(), None), ('head', lambda case: 'HEAD', 'source-oid'),
                                      ('missing', lambda case: 'f' * 40, 'revision-unavailable'), ('tree', lambda case: case.head('HEAD^{tree}'), None),
                                      ('blob', lambda case: case.head('HEAD:seed.txt'), None), ('newline', lambda case: case.base + '\n', 'source-oid')):
        preparing('%s-%s' % (_name, _label), _expected)(lambda case, name=_name, value=_value: case.plan_args(**{name: value(case)}))


@preparing('tag-object', None)
def _(case):
    case.run_git('tag', '-m', 'note', 'heavy')
    return case.plan_args('--profile-ref', case.head('heavy'))


for _place, _inner in (('root', None), ('inner', 'in')):
    for _root in ('context', 'management'):
        for _label, _extra in (('globs', ('--exclude-glob', 'g1/**', '--exclude-glob', 'g2')), ('eres', ('--exclude', '^e1$', '--exclude', 'e2')),
                               ('both', ('--exclude', 'e', '--exclude-glob', 'g', '--exclude', 'e', '--exclude-glob', '.env')), ('none', ())):
            preparing('exclude-%s-%s-%s' % (_place, _root, _label), 'ok', '--exclude-root', _root, *_extra, inner=_inner,
                      profiles={'base': listed('a')})(None)
preparing('exclude-bad-glob', 'profile-invalid', '--exclude-root', 'context', '--exclude-glob', '[' + WRONG)(None)
preparing('exclude-bad-ere', 'expression', '--exclude-root', 'context', '--exclude', '(' + WRONG)(None)
preparing('exclude-empty', 'expression-limit', '--exclude-root', 'context', '--exclude', '')(None)
preparing('exclude-all', ALL, '--exclude-root', 'context', '--exclude', '.')(None)


@condition('prepare', 'linked')
def _(case):
    case.history(base=listed('a'), take=False)
    case.target = case.work / 'linked'
    case.run_git('worktree', 'add', '-q', '-b', 'linked', str(case.target))
    case.profile(listed('own'))
    case.take()
    case.flow(case.plan_args(), *PREPARE)


@condition('prepare', 'unborn')
def _(case):
    case.make_repo(commit=False)
    case.profile(listed('u'))
    case.take()
    tree = empty_tree(case)
    case.flow(case.plan_args(base=tree, start=tree), *PREPARE)


@condition('prepare', 'carry')
def _(case):
    case.parent_and_child(child=listed('c'), base=listed('p'))
    plan = case.first('--exclude-root', 'context', '--exclude', 'kept')
    case.flow(case.begin_args('--carry-plan', str(plan.path), plan.sha, '--exclude-root', 'context', '--exclude', 'more'), *PREPARE)


@condition('prepare', 'carry-with-task-history')
def _(case):
    case.parent_and_child(child=listed('c'), inner='in')
    plan = case.first()
    case.flow(case.plan_args('--carry-plan', str(plan.path), plan.sha, '--branch-ref', case.child, context=1, base=case.child, start=case.child),
              *PREPARE)


@condition('prepare', 'carry-prepared')
def _(case):
    # 準備した計画を引き継いでも、準備した操作は引き継がない。
    case.parent_and_child()
    plan = case.second(case.first())
    case.flow(case.begin_args('--carry-plan', str(plan.path), plan.sha), *PREPARE)


@condition('prepare', 'carry-with-empty-base')
def _(case):
    # 空の並びの `--base-ref=--` は、指定が無いのと同じに扱われる。
    case.parent_and_child()
    plan = case.first()
    case.flow(case.begin_args('--base-ref=--', '--carry-plan', str(plan.path), plan.sha), *PREPARE)


@condition('prepare', 'no-carry')
def _(case):
    case.parent_and_child()
    case.flow(case.begin_args(), *PREPARE, expect='missing-ancestor-policy')


@condition('prepare', 'carry-same-context')
def _(case):
    case.history()
    plan = case.first()
    case.flow(case.plan_args('--carry-plan', str(plan.path), plan.sha), *PREPARE, expect='duplicate-context')


@condition('prepare', 'carry-of-another-record')
def _(case):
    case.history()
    plan = case.first()
    case.commit_profile(listed('another'))
    case.take()
    case.flow(case.plan_args('--carry-plan', str(plan.path), plan.sha), *PREPARE, expect='plan-binding')


@condition('prepare', 'carry-wrong-hash')
def _(case):
    case.parent_and_child()
    plan = case.first()
    case.flow(case.begin_args('--carry-plan', str(plan.path), H), *PREPARE, expect='plan-binding')


@condition('prepare', 'child-commit-of-parent')
def _(case):
    # 親の commit は、submodule には無い。
    case.parent_and_child()
    plan = case.first()
    case.flow(case.plan_args('--carry-plan', str(plan.path), plan.sha, context=1), *PREPARE, expect='revision-unavailable')


# ---------------------------------------------------------------- extend

def extending(label, expected, *operation, profiles=None, inner=None, options=(), steps=EXTEND, globs=None):
    """計画を広げる条件。登録した関数は、計画を作る前(before)に材料を変え、作った後(戻り値の関数)にも変えられる。"""
    def register(more):
        @condition('extend', label)
        def _(case):
            case.history(*options, **dict(profiles or {'base': listed('a')}), inner=inner)
            after = more(case) if more else None
            plan = case.first()
            if after: after()
            case.flow(case.extend_args(plan, *(getattr(case, 'operation', None) or operation)), *steps, expect=expected)
            if globs is not None: case.rule['globs'] = globs
        return more
    return register


for _label, _operation in (
        ('status', ('status', '--path', 'seed.txt', '--under', '.')), ('files', ('files', '--under', 'a', '--kind', 'all')),
        ('diff', ('diff', '--path', 'seed.txt')), ('show', ('show', '--path', 'seed.txt')), ('log', ('log',)), ('refs', ('refs',)),
        ('stashes', ('stashes', '--limit', '5')), ('diff-revisions', ('diff', '--path', 'x', '--left', 'refs/heads/main', '--right', 'HEAD')),
        ('diff-same-target', ('diff', '--path', 'x', '--left', 'HEAD', '--right', 'index')), ('log-ref', ('log', '--to', 'refs/heads/main')),
        ('show-blob', ('show', '--path', 'seed.txt', '--format', 'blob')), ('utf8-path', ('status', '--path', '日本')),
        ('non-utf8-path', ('status', '--path', '\udcff'))):
    extending('operation-' + _label, 'ok', *_operation)(None)
    extending('inner-' + _label, 'ok', *_operation, inner='in')(None)
extending('sha256', 'ok', 'show', '--path', 'x', options=('--object-format=sha256',))(None)
extending('reftable', 'ok', 'log', '--to', 'refs/heads/main', options=('--ref-format=reftable',))(None)


@extending('full-name', 'ok')
def _(case): case.operation = ('show', '--path', 'x', '--rev', case.base)


@extending('no-parent', 'ok')
def _(case): case.operation = ('show', '--path', 'x', '--rev', case.head('HEAD~3'))


@extending('merge-parents', 'ok', 'show', '--path', 'x')
def _(case):
    case.run_git('checkout', '-qb', 'side', case.base)
    case.commit_profile(listed('side'))
    case.run_git('checkout', '-q', 'main')
    case.run_git('merge', '-q', '-s', 'ours', '-m', 'merge', 'side')


@extending('observed-ref-profile', 'ok', 'diff', '--path', 'x', '--left', 'refs/heads/side', '--right', 'refs/heads/main')
def _(case):
    case.run_git('checkout', '-qb', 'side')
    case.commit_profile(listed('only-on-side'))
    case.run_git('checkout', '-q', 'main')


extending('unknown-ref', 'revision-unavailable', 'log', '--to', 'refs/heads/none')(None)
extending('unknown-name', 'revision-unavailable', 'log', '--to', 'e' * 40)(None)
extending('other-width', None, 'log', '--to', 'e' * 64)(None)
extending('bad-revision', 'revision', 'log', '--to', WRONG)(None)
extending('no-scope', 'scope', 'status')(None)
extending('name-1025-bytes', 'revision', 'log', '--to', 'refs/heads/' + 'x' * 1014)(None)


def long_ref(size, loose):
    """長い名前の参照。loose でなければ `packed-refs` に置く(1 つの段は 255 バイトまでなので、段に分ける)。"""
    def more(case):
        name = 'refs/heads/' + 'x' * 199
        while len(name) + 200 <= size: name += '/' + 'x' * 199
        name += '/' + 'x' * (size - len(name) - 1) if len(name) < size else ''
        assert len(name) == size
        def after():
            with open(case.repo / '.git/packed-refs', 'a') as handle: handle.write('%s %s\n' % (case.base, name))
        case.operation = ('log', '--to', name) if size <= 1024 else ('log',)
        return after
    return more


extending('packed-name-1024-bytes', 'ok')(long_ref(1024, False))
extending('packed-name-1025-bytes', 'invalid-ref')(long_ref(1025, False))


def profile_then(text):
    """計画を作った後に、今の機密指定を変える。"""
    return lambda case: lambda: case.profile(text)


extending('profile-shrunk', 'ok', 'status', '--path', 'x', profiles={'base': listed('a', 'b')})(profile_then(listed('b')))
extending('profile-emptied', 'ok', 'status', '--path', 'x', profiles={'base': listed('a', 'b')})(profile_then(listed()))
extending('profile-grown', 'ok', 'status', '--path', 'x')(profile_then(listed('a', 'more')))
extending('profile-removed', 'ok', 'status', '--path', 'x')(profile_then(None))
extending('profile-broken', 'profile-invalid', 'status', '--path', 'x')(profile_then('%s: [' % WRONG))
extending('head-moved', 'ok', 'status', '--path', 'x')(lambda case: lambda: case.commit_profile(listed('after')))
extending('grown-to-all', ALL, 'status', '--path', 'x')(profile_then(listed('**')))


def extending_below(label, expected, globs, change, below=None, operation=('status', '--path', 'x')):
    """計画の後に、作業場所の下の機密指定だけを変えて広げる条件。change は、作業場所のフォルダを受ける。"""
    extending('below-' + label, expected, *operation, inner='in', globs=globs,
              profiles={'base': listed(*ROOT_GLOBS), 'below': below or {'base': listed('a', 'b')}})(
        lambda case: lambda: change(case, case.repo / 'in'))


def committed_below(case, inner):
    """`HEAD` の commit の中だけを変え、今のファイルは元に戻す。"""
    case.commit_profile(listed('c'), inner)
    case.profile(listed('a', 'b'), inner)


def side_below(case, inner):
    """操作が使う参照の commit の中だけに、別の指定を置く。"""
    case.run_git('checkout', '-qb', 'side')
    case.commit_profile(listed(*SIDE), inner)
    case.run_git('checkout', '-q', 'main')


extending_below('same', 'ok', split('a', 'b'), lambda case, inner: None)
extending_below('grown', 'ok', split('a', 'b', 'c'), lambda case, inner: case.profile(listed('a', 'b', 'c'), inner))
extending_below('shrunk', 'ok', split('a', 'b'), lambda case, inner: case.profile(listed('b'), inner))
extending_below('removed', 'ok', split('a', 'b'), lambda case, inner: case.profile(None, inner))
extending_below('appeared', 'ok', split('n'), lambda case, inner: case.profile(listed('n'), inner), {'now': None})
extending_below('broken', 'profile-invalid', None, lambda case, inner: case.profile('%s: [' % WRONG, inner))
extending_below('head-moved', 'ok', split('a', 'b', 'c'), committed_below)
extending_below('head-broken', 'profile-invalid', None, lambda case, inner: (
    case.commit_profile('- %s\n' % WRONG, inner), case.profile(listed('a', 'b'), inner)))
extending_below('observed-ref', 'ok', split('a', 'b', *SIDE), side_below, operation=('log', '--to', 'refs/heads/side'))


@condition('extend', 'twice')
def _(case):
    case.history(base=listed('a'))
    plan = case.first()
    case.produced = {str(case.out / 'next.json')}
    case.flow(case.extend_args(plan, 'status', '--path', 'x'), *EXTEND)
    # 式のファイルの番号は 1 から付け直すので、1 回目の物の名前を変えておく。
    for n in range(1, 6): case.change('rename', case.temp / ('pattern-%d' % n), to=case.temp / ('held-%d' % n))
    # 2 回目の確認用の値は、旧版で前もって作った同じ計画から求める。
    sha = case.second(plan, 'status', '--path', 'x', name='same').sha
    case.flow(case.extend_args(Plan(case.out / 'next.json', sha), 'log', out=case.out / 'last.json'), *EXTEND)


@condition('extend', 'prepared-again')
def _(case):
    case.history(base=listed('a', 'b'))
    plan = case.second(case.first(), 'log')
    case.profile(listed('b'))
    case.flow(case.extend_args(plan, 'status', '--path', 'x'), *EXTEND)


def child_plan(case, **options):
    case.parent_and_child(child=listed('c'), base=listed('p'), **options)
    parent = case.first()
    return case.make(case.begin_args('--carry-plan', str(parent.path), parent.sha, out=case.plans / 'both.json'), 'prepare', 'matcher', 'publish')


@condition('extend', 'submodule')
def _(case):
    # 先祖の profile も、もう 1 度読んで足す。
    plan = child_plan(case, inner='in')
    case.profile(listed('later'))
    case.flow(case.extend_args(plan, 'show', '--path', 'x', context=1), *EXTEND)


@condition('extend', 'submodule-from-parent')
def _(case): case.flow(case.extend_args(child_plan(case), 'show', '--path', 'x'), *EXTEND)


def without_policy(label, expected, index, inner=None, context=1):
    @condition('extend', label)
    def _(case):
        plan = case.variant(child_plan(case, inner=inner), removing('policies', index))
        case.flow(case.extend_args(plan, 'log', context=context), *EXTEND, expect=expected)


without_policy('no-ancestor-policy', 'missing-ancestor-policy', 0)
without_policy('no-own-policy', 'missing-ancestor-policy', 1)


@condition('extend', 'no-management-policy')
def _(case):
    case.history(inner='in')
    plan = case.variant(case.first(), removing('policies', 1))
    case.flow(case.extend_args(plan), *EXTEND, expect='missing-management-policy')


@condition('extend', 'changed-plan')
def _(case):
    case.history()
    plan = case.first()
    case.flow(case.extend_args(plan._replace(sha=H)), *EXTEND, expect='plan-binding')


# ---------------------------------------------------------------- prepared

OPERATION = ('diff', '--path', 'x', '--left', 'refs/heads/side', '--right', 'HEAD')


def prepared(label, expected, change=None, operation=OPERATION, context=0, edit=None, **options):
    """準備した計画を、材料を変えた後に照らす条件。change は材料、edit は計画の値を変える。"""
    @condition('prepared', label)
    def _(case):
        case.history(**dict({'base': listed('a', 'b')}, **options))
        case.run_git('branch', 'side', case.base)
        case.run_git('branch', 'other')
        plan = case.second(case.first(), *operation)
        if change: change(case)
        if edit: plan = case.variant(plan, edit)
        case.flow(case.run_args(plan), *CHECK, expect=expected)


STALE, UNPREPARED = 'preparation-stale', 'plan-unprepared'


def on_profile(act): return lambda case: act(case.repo / NAME)


def rewritten(path):
    raw = path.read_bytes()
    path.unlink()
    path.write_bytes(raw)


prepared('unchanged', 'ok')
prepared('unchanged-inner', 'ok', inner='in')
prepared('profile-body', STALE, on_profile(lambda path: path.write_text(listed('a', 'c'))))
prepared('profile-shrunk', STALE, on_profile(lambda path: path.write_text(listed('a'))))
prepared('profile-mode', STALE, on_profile(lambda path: path.chmod(0o600)))
prepared('profile-times', STALE, on_profile(lambda path: os.utime(path, ns=(1, 1))))
prepared('profile-remade', STALE, on_profile(rewritten))
prepared('profile-gone', STALE, on_profile(lambda path: path.unlink()))
prepared('profile-appeared', STALE, lambda case: case.profile(listed()), base=None)
prepared('profile-broken', STALE, on_profile(lambda path: path.write_text(WRONG + ': [')))
prepared('profile-link', 'profile-invalid', on_profile(lambda path: (path.unlink(), path.symlink_to('../seed.txt'))))
for _label, _expected, _change in (
        ('unchanged', 'ok', None), ('body', STALE, lambda path: path.write_text(listed('p'))), ('mode', STALE, lambda path: path.chmod(0o600)),
        ('times', STALE, lambda path: os.utime(path, ns=(1, 1))), ('remade', STALE, rewritten), ('gone', STALE, lambda path: path.unlink())):
    # 作業場所の下の機密指定だけを変える。作業ツリーの根の指定は、準備したときと同じ。
    prepared('below-' + _label, _expected, (lambda case, act=_change: act(case.repo / 'in' / NAME)) if _change else None,
             inner='in', below={'base': listed('q')})
prepared('below-appeared', STALE, lambda case: case.profile(listed('q'), case.repo / 'in'), inner='in')
prepared('head-commit', STALE, lambda case: case.run_git('commit', '-q', '--allow-empty', '-m', 'next'))
prepared('head-branch', STALE, lambda case: case.run_git('symbolic-ref', 'HEAD', 'refs/heads/other'))
prepared('head-detached', STALE, lambda case: case.run_git('checkout', '-q', '--detach'))
prepared('ref-moved', STALE, lambda case: case.run_git('update-ref', 'refs/heads/side', case.head_oid + '^'), start=listed('q'))
prepared('ref-gone', 'revision-unavailable', lambda case: case.run_git('branch', '-qD', 'side'))
prepared('other-ref-moved', 'ok', lambda case: case.run_git('update-ref', 'refs/heads/other', case.base))
prepared('ref-packed', 'ok', lambda case: case.run_git('pack-refs', '--all'))
prepared('no-refs', 'ok', operation=('refs',))
prepared('no-refs-head-moved', STALE, lambda case: case.run_git('commit', '-q', '--allow-empty', '-m', 'next'), operation=('refs',))
prepared('no-checks', UNPREPARED, edit=setting([], 'source_checks'))
prepared('missing-check', UNPREPARED, edit=removing('source_checks', 1), inner='in')
prepared('more-checks', UNPREPARED, edit=lambda plan: plan['source_checks'].append(dict(plan['source_checks'][0], root_prefix_b64='YQ==')))
prepared('same-check-twice', 'schema', edit=lambda plan: plan['source_checks'].append(plan['source_checks'][0]))
prepared('checks-reversed', 'ok', edit=lambda plan: plan['source_checks'].reverse(), inner='in')
prepared('not-prepared', UNPREPARED, edit=many(setting(None, 'prepared_request'), setting([], 'source_checks')))
prepared('ref-name', UNPREPARED, edit=setting(b64('refs/heads/other'), *REF0, 0, 'name_b64'))
prepared('ref-value', UNPREPARED, edit=setting('f' * 40, *REF0, 0, 'oid'))
prepared('ref-missing', UNPREPARED, edit=removing(*REF0, 0))
prepared('refs-reversed', UNPREPARED, edit=lambda plan: plan['source_checks'][0]['resolved_refs'].reverse())
prepared('ref-value-in-both', STALE, edit=many(setting('f' * 40, *REF0, 0, 'oid'), setting('f' * 40, 'prepared_request', 'resolved_revisions', 'left')))
prepared('head-value', STALE, edit=setting('f' * 40, *CHECK0, 'head', 'oid'))
prepared('head-target', STALE, edit=setting(b64('refs/heads/other'), *CHECK0, 'head', 'symbolic_target_b64'))
prepared('profile-hash', STALE, edit=setting(H, *CHECK0, 'current_profile', 'sha256'))
for _name in ('dev', 'ino', 'mode', 'size', 'mtime_ns', 'ctime_ns'):
    prepared('recorded-' + _name, STALE, edit=lambda plan, name=_name: plan['source_checks'][0]['current_profile']['metadata'].__setitem__(
        name, plan['source_checks'][0]['current_profile']['metadata'][name] + 1))


@condition('prepared', 'another-context')
def _(case):
    plan = case.second(child_plan(case), 'log')
    case.flow(case.run_args(plan, 1), *CHECK, expect=UNPREPARED)


@condition('prepared', 'submodule')
def _(case):
    plan = case.second(child_plan(case, inner='in'), 'log', context=1)
    case.flow(case.run_args(plan, 1), *CHECK)


@condition('prepared', 'submodule-parent-changed')
def _(case):
    plan = case.second(child_plan(case), 'log', context=1)
    case.profile(listed('later'))
    case.flow(case.run_args(plan, 1), *CHECK, expect=STALE)


@condition('prepared', 'exclusions-stay-after-shrinking')
def _(case):
    # profile を減らした後に広げても、減らす前の除外が全部残る。広げた計画は、減らした後の profile と一致する。
    case.history(base=listed('a', 'b'))
    plan = case.first()
    case.profile(listed('b'))
    ready = case.second(plan, 'log')
    held = json.loads(ready.path.read_bytes())['policies'][0]['globs']
    if not {'a', 'b'} <= set(held): raise CheckError('減らした除外が残っていない: %s' % held)
    case.flow(case.run_args(ready), 'load', 'verify-prepared', 'matcher', 'effective', 'origins', 'verify')


# ---------------------------------------------------------------- publish

def publishing(label, expected, place=None, big=0, partial=False, **options):
    """読んだ計画を、いろいろな場所へ公開する条件。place は、出力先を決め、材料も変える関数。"""
    @condition('publish', label)
    def _(case):
        case.history(**options)
        plan = case.first()
        if big: plan = case.variant(plan, lambda value: value['policies'][0]['eres'].extend('%d[' % n + 'z' * 59998 + ']' for n in range(big)))
        case.partial = partial
        out = place(case) if place else None
        argv = case.extend_args(plan, out=case.out / 'next.json' if out is None else out)
        case.flow(argv, 'load', 'matcher', *getattr(case, 'before', ()), 'publish', 'verify', expect=expected)


def held(make):
    """出力先に、前もって物を置く。"""
    def place(case): make(case.out / 'next.json')
    return place


def beside(mode, name='open'):
    def place(case):
        (case.spots / name).mkdir()
        (case.spots / name).chmod(mode)
        return case.spots / name / 'plan.json'
    return place


OUTSIDE, EXISTS, PARENT = 'out-location', 'out-exists', 'out-parent'
publishing('new', 'ok')
publishing('70000-bytes', 'ok', big=1)
publishing('200000-bytes', 'ok', big=3)
publishing('exists', EXISTS, held(lambda path: path.write_text('held')))
publishing('exists-empty', EXISTS, held(lambda path: path.touch()))
publishing('exists-folder', EXISTS, held(lambda path: path.mkdir()))
publishing('exists-link', EXISTS, held(lambda path: path.symlink_to('../plans/plan.json')))
publishing('exists-dangling-link', EXISTS, held(lambda path: path.symlink_to('none')))
publishing('exists-fifo', EXISTS, held(os.mkfifo))
for _mode in (0o755, 0o701, 0o770, 0o1700, 0o2700, 0o500):
    publishing('parent-%o' % _mode, PARENT, beside(_mode))
publishing('parent-link', None, lambda case: ((case.spots / 'link').symlink_to(case.out), case.spots / 'link/plan.json')[1])
publishing('parent-missing', 'os:ENOENT', lambda case: case.out / 'none/plan.json')
publishing('parent-file', 'os:ENOTDIR', lambda case: ((case.spots / 'file').write_text('x'), case.spots / 'file/plan.json')[1])
publishing('root-folder', 'ownership|' + PARENT, lambda case: '/plan.json')
publishing('root', 'ownership|' + PARENT + '|' + OUTSIDE, lambda case: '/')
publishing('dots', 'ok', lambda case: '%s/./../out//next.json' % case.out)
publishing('trailing-slash', 'ok', lambda case: '%s/next.json/' % case.out)
publishing('out-itself', PARENT + '|' + EXISTS, lambda case: case.out)
publishing('name-255-bytes', 'ok', lambda case: case.out / ('n' * 255))
publishing('name-256-bytes', 'os:ENAMETOOLONG', lambda case: case.out / ('n' * 256))
publishing('worktree', OUTSIDE, lambda case: case.repo / 'plan.json')
publishing('worktree-itself', OUTSIDE, lambda case: case.repo)
publishing('worktree-missing-folder', OUTSIDE, lambda case: case.repo / 'none/plan.json')
publishing('worktree-0700', OUTSIDE, lambda case: ((case.repo / 'mine').mkdir(mode=0o700), case.repo / 'mine/plan.json')[1])
publishing('gitdir', OUTSIDE, lambda case: case.repo / '.git/plan.json')
publishing('gitdir-itself', OUTSIDE, lambda case: case.repo / '.git')
publishing('state', OUTSIDE, lambda case: case.state / 'plan.json')
publishing('state-itself', OUTSIDE, lambda case: case.state)
publishing('state-snapshot', OUTSIDE, lambda case: case.state / 'snapshot/plan.json')
publishing('through-link-into-worktree', OUTSIDE, lambda case: ((case.spots / 'link').symlink_to(case.repo), case.spots / 'link/plan.json')[1])
publishing('through-link-into-state', OUTSIDE, lambda case: ((case.spots / 'link').symlink_to(case.state), case.spots / 'link/x/plan.json')[1])
publishing('through-dots-into-worktree', OUTSIDE, lambda case: '%s/../work/repo/plan.json' % case.out)
publishing('non-utf8-name', 'ok', lambda case: '%s/\udcff.json' % case.out)


@condition('publish', 'relative')
def _(case):
    case.history()
    plan = case.first()
    case.run_cwd = case.out
    case.flow(case.extend_args(plan, out='next.json'), 'load', 'matcher', 'publish', 'verify')


for _umask in (0o022, 0o077, 0o177, 0o277):
    @condition('publish', 'umask-%o' % _umask)
    def _(case, umask=_umask):
        case.history()
        plan = case.first()
        case.umask = umask
        case.flow(case.extend_args(plan), 'load', 'matcher', 'publish', 'verify')


for _limit in (0, 100, 65536, 65537):
    @condition('publish', 'file-size-%d' % _limit)
    def _(case, limit=_limit):
        case.history()
        plan = case.variant(case.first(), lambda value: value['policies'][0]['eres'].append('[' + 'z' * 64998 + 'y' * 500 + ']'))
        case.partial = True
        ops = case.steps(case.extend_args(plan), 'load', 'matcher', 'publish', 'verify')
        ops.insert(4, {'op': 'file-size', 'limit': limit})
        ops.insert(6, {'op': 'file-size', 'limit': None})
        case.ops += ops
        case.expect('ok', 'ok', 'ok', 'ok', None, 'os:EFBIG', None, 'ok')


def from_linked(label, expected, place, name='linked'):
    """別に取り出した作業ツリーからの公開。共通の管理の場所と、自分の管理の場所と、自分の作業ツリーを守る。"""
    @condition('publish', 'linked-' + label)
    def _(case):
        case.history(take=False)
        case.target = case.dir / name
        case.run_git('worktree', 'add', '-q', '-b', 'linked', str(case.target), cwd=case.repo)
        case.take()
        case.flow(case.extend_args(case.first(), out=place(case)), 'load', 'matcher', 'publish', expect=expected)


from_linked('common', OUTSIDE, lambda case: case.repo / '.git/plan.json')
from_linked('own-gitdir', OUTSIDE, lambda case: case.repo / '.git/worktrees/linked/plan.json')
from_linked('worktree', OUTSIDE, lambda case: case.target / 'plan.json')
# 作業ツリーの名前が、出力先のフォルダの名前の始まりと同じでも、中とは見なさない。
from_linked('name-is-start-of-out', 'ok', lambda case: case.out / 'next.json', 'ou')


def inactive(label, deinit, expected, place):
    """使っていない submodule(計画に方針が無い context)の中への公開。"""
    @condition('publish', 'submodule-%s-%s' % (deinit, label))
    def _(case):
        case.parent_and_child()
        if deinit == 'deinitialized':
            case.run_git('submodule', '-q', 'deinit', '-f', '--', 'child')
            case.take()
        case.flow(case.extend_args(case.first(), out=place(case)), 'load', 'matcher', 'publish', expect=expected)


for _state in ('unselected', 'deinitialized'):
    inactive('inside', _state, OUTSIDE, lambda case: case.repo / 'child/plan.json')
    inactive('itself', _state, OUTSIDE, lambda case: case.repo / 'child')
    inactive('gitdir', _state, OUTSIDE, lambda case: case.repo / '.git/modules/child/plan.json')
    inactive('elsewhere', _state, 'ok', lambda case: case.out / 'next.json')


@condition('publish', 'unselected-context-elsewhere')
def _(case):
    # 選ばない context の管理の場所だけが、ほかの context の外にある形。
    case.parent_and_child()
    outside = case.spots / 'admin'
    (case.repo / '.git/modules/child').rename(outside)
    (case.repo / 'child/.git').write_text('gitdir: %s\n' % outside)
    case.run_git('config', '-f', str(outside / 'config'), 'core.worktree', str(case.repo / 'child'))
    case.take()
    plan = case.first()
    outside.chmod(0o700)
    case.flow(case.extend_args(plan, out=outside / 'plan.json'), 'load', 'matcher', 'publish', expect=OUTSIDE)


def at_limit(label, total, expected):
    # 式を ASCII でない文字でそのまま書いた計画は、書き直すと長くなる。読める 16MiB 以内の計画が、書くときに境を超える。
    def change(value):
        """書き直した長さがちょうど total になる計画。中の参照の名前を長くする。"""
        value['policies'][0]['eres'] = ['[' + '日' * 21000 + ']']
        ref = value['source_checks'][0]['resolved_refs'][0]
        ref['name_b64'] = ''
        left = total - len(dumped(value))
        # base64 は 4 文字ずつなので、端数は式の長さで合わせる。
        value['policies'][0]['eres'][0] += 'z' * (left % 4)
        ref['name_b64'] = 'QUFB' * (left // 4)
        if len(dumped(value)) != total: raise CheckError('長さを合わせられない')
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()

    @condition('publish', label)
    def _(case):
        case.history()
        plan = case.variant(case.second(case.first(), 'log', '--to', 'refs/heads/main'), change)
        if plan.path.stat().st_size >= 16 * MIB: raise CheckError('読める大きさでない')
        case.flow(case.extend_args(plan), 'load', 'matcher', 'publish', expect=expected)


at_limit('16mib', 16 * MIB, 'ok')
at_limit('over-16mib', 16 * MIB + 1, 'plan-limit')


# ---------------------------------------------------------------- cli

def entering(label, code, reason, build):
    """旧版の本物の入口との比較。build は、材料を作って引数の並びを返す。"""
    @condition('cli', label)
    def _(case):
        argv = build(case)
        # 実体の名前は `ggrep` などのことがある。`git` と `grep` の名前のリンクだけを置いたフォルダを PATH にする。
        path = case.dir / 'path'
        path.mkdir()
        for name, tool in (('git', case.tools.git), ('grep', case.tools.grep)): (path / name).symlink_to(tool)
        case.env = {'PATH': str(path),
                    'TMPDIR': str(case.dir / 'tmp'), 'HOME': str(case.dir / 'home')}
        case.command(argv, code, reason)


def started(*extra, inner=None, options=(), **profiles):
    def build(case):
        case.history(*options, inner=inner, **dict({'base': listed('a')}, **profiles))
        return case.plan_args(*extra)
    return build


def grown(*operation, change=None, **options):
    def build(case):
        started(**options)(case)
        plan = case.first()
        plan = change(case, plan) or plan if change else plan
        return case.extend_args(plan, *operation)
    return build


def linked_plan(case):
    case.history(take=False)
    case.target = case.work / 'linked'
    case.run_git('worktree', 'add', '-q', '-b', 'linked', str(case.target))
    case.take()
    return case.plan_args()


def carrying(case):
    case.parent_and_child(child=listed('c'), base=listed('p'))
    plan = case.first()
    return case.begin_args('--carry-plan', str(plan.path), plan.sha)


CREATED, EXTENDED = 'plan-created', 'plan-extended'
entering('plan-files', 0, CREATED, started())
entering('plan-management', 0, CREATED, started('--exclude-root', 'management', '--exclude', 'x$', inner='in'))
entering('plan-linked', 0, CREATED, linked_plan)
entering('plan-submodule', 0, CREATED, carrying)
entering('plan-sha256', 0, CREATED, started(options=('--object-format=sha256',)))
for _operation in (('status', '--path', 'x'), ('files', '--under', '.'), ('diff', '--path', 'x', '--left', 'HEAD'), ('show', '--path', 'x'),
                   ('log', '--to', 'refs/heads/main'), ('refs',), ('stashes',)):
    entering('extend-' + _operation[0], 0, EXTENDED, grown(*_operation))
entering('extend-submodule', 0, EXTENDED, lambda case: case.extend_args(child_plan(case), 'log', context=1))


def spoiled(change):
    """計画の値を変える。"""
    return lambda case, plan: case.variant(plan, change)


def out_at(place):
    def build(case):
        started()(case)
        return case.plan_args(out=place(case))
    return build


for _label, _code, _reason, _build in (
        ('arguments', 2, BAD, lambda case: (started()(case), ['plan', '--' + WRONG])[1]), ('no-arguments', 2, BAD, lambda case: (started()(case), [])[1]),
        ('duplicate-argument', 2, TWICE, lambda case: (started()(case), case.plan_args('--context-id', '0'))[1]),
        ('hash', 2, 'hash', lambda case: put(started()(case), '--manifest-sha256', WRONG)),
        ('context-id', 2, 'context-id', lambda case: joined(started()(case), '--context-id', '-1')),
        ('context-binding', 22, 'context-binding', lambda case: put(started()(case), '--context-id', '9')),
        ('path', 2, 'path', lambda case: put(started()(case), '--out', '')), ('profile-now', 23, 'profile-invalid', started(now='- %s' % WRONG)),
        ('internal', 20, INTERNAL, started('--profile-ref=--')), ('exclude-empty-list', 20, INTERNAL, started('--exclude-root', 'context', '--exclude=--')),
        ('source-oid', 2, 'source-oid', started('--branch-ref', WRONG)), ('revision-unavailable', 23, 'revision-unavailable', started('--branch-ref', 'f' * 40)),
        ('context-start', 2, 'context-start', lambda case: (started()(case), case.begin_args(context=0))[1]),
        ('expression', 2, 'expression', started('--exclude-root', 'context', '--exclude', '(' + WRONG)),
        ('all-paths-excluded', 2, ALL, started('--exclude-root', 'context', '--exclude', '.')),
        ('glob', 2, 'profile-invalid', started('--exclude-root', 'context', '--exclude-glob', '[' + WRONG)),
        ('expression-limit', 20, 'expression-limit', started('--exclude-root', 'context', '--exclude', '')),
        ('out-exists', 2, EXISTS, out_at(lambda case: ((case.out / 'held').write_text('x'), case.out / 'held')[1])),
        ('out-location', 2, OUTSIDE, out_at(lambda case: case.repo / WRONG)), ('out-parent', 2, PARENT, out_at(lambda case: beside(0o755)(case))),
        ('io', 20, 'io', out_at(lambda case: case.out / 'none' / WRONG)),
        ('missing-ancestor', 22, 'missing-ancestor-policy', lambda case: (case.parent_and_child(), case.begin_args())[1]),
        ('duplicate-context', 22, 'duplicate-context', lambda case: (started()(case), case.plan_args('--carry-plan', *map(str, case.first())))[1]),
        ('plan-schema', 2, 'schema', grown('log', change=spoiled(setting(WRONG, 'policies')))),
        ('plan-binding', 22, 'plan-binding', grown('log', change=lambda case, plan: plan._replace(sha=H))),
        ('plan-sources', 22, 'plan-sources', grown('log', change=spoiled(setting([], *SOURCES)))),
        ('plan-limit', 20, 'plan-limit', grown('log', change=spoiled(lambda plan: plan['policies'][0]['eres'].extend(
            '%d' % n + 'x' * 65000 for n in range(17))))),
        ('plan-deep', 20, INTERNAL, grown('log', change=spoiled(lambda plan: b'[' * 5000 + b']' * 5000))),
        ('scope', 2, 'scope', grown('status')), ('limit', 2, 'limit', grown('stashes', '--limit', '0')), ('revision', 2, 'revision', grown('log', '--to', WRONG)),
        ('operation-path', 2, 'path', grown('status', '--path', '/' + WRONG)), ('operation-empty-list', 20, INTERNAL, grown('status', '--path=--')),
        ('endpoints', 2, 'endpoints', grown('diff', '--path', 'x', '--left', 'worktree')), ('blob-scope', 2, 'blob-scope', grown('show', '--under', 'x', '--format', 'blob')),
        ('context', 2, 'context', grown('diff', '--path', 'x', '--context', '101')),
        ('missing-management', 22, 'missing-management-policy', grown('log', inner='in', change=spoiled(removing('policies', 1))))):
    entering('error-' + _label, _code, _reason, _build)


# JSON の深さの境目を、本物の入口で確かめる。1 回目(load)と、2 回目(extend の中)の深さは違うが、入口では 1 回目が先に落ちる。
for _count in range(988, 998):
    entering('deep-plan-%d' % _count, *((20, INTERNAL) if _count > 992 else (2, 'schema')),
             grown('log', change=spoiled(lambda plan, count=_count: b'[' * count + b']' * count)))
    entering('deep-carry-%d' % _count, *((20, INTERNAL) if _count > 991 else (2, 'schema')),
             lambda case, count=_count: (started()(case), case.plan_args('--carry-plan', *map(str, case.variant(
                 case.first(), lambda plan: b'[' * count + b']' * count))))[1])
for _count in range(488, 494):
    entering('deep-profile-%d' % _count, 0 if _count <= 491 else 23, CREATED if _count <= 491 else 'profile-invalid',
             started(now='x: ' + '[' * _count + ']' * _count))


# ---------------------------------------------------------------- deadline

def expiring(label, least, *names, build=None, fresh=False, limited=()):
    """期限が切れる時点を 1 回ずつずらす条件。names の最後の操作だけを、期限を動かして流す。"""
    @condition('deadline', label)
    def _(case):
        argv = build(case)
        case.clock = True
        if fresh: case.git_path = case.dir / 'bin/missing'
        steps = case.steps(argv, *names)
        if fresh: case.sweep(least, *steps, fresh=True)
        else:
            case.ops += steps[:-1]
            if names[-1] == 'publish':
                steps[-1]['each'] = True
                case.partial = True
            case.sweep(least, steps[-1])


def reading_plan(big=0):
    def build(case):
        case.history(base=listed('a'))
        plan = case.first()
        if big: plan = case.variant(plan, lambda value: value['policies'][0]['eres'].extend('%d[' % n + 'z' * 59998 + ']' for n in range(big)))
        return case.run_args(plan)
    return build


def publishing_each(big):
    def build(case):
        argv = reading_plan(big)(case)
        # 回ごとの出力先を、材料を作る段階で作る。
        for n in range(1, 400): (case.out / str(n)).mkdir(mode=0o700)
        return case.extend_args(Plan(Path(argv[-3]), argv[-1]), out=case.out)
    return build


expiring('load', 10, 'load', build=reading_plan())
expiring('load-200000-bytes', 10, 'load', build=reading_plan(3))
expiring('publish', 10, 'load', 'matcher', 'publish', build=publishing_each(0))
expiring('publish-200000-bytes', 10, 'load', 'matcher', 'publish', build=publishing_each(3))
expiring('prepare-before-git', 100, 'prepare', build=started(), fresh=True)


@condition('deadline', 'current')
def _(case):
    case.history(base=b'#' * 200000 + b'\n')
    plan = case.first()
    case.clock = True
    case.ops += case.steps(case.run_args(plan), 'load')
    case.sweep(10, {'op': 'current', 'policy': 0})


@condition('deadline', 'stopped')
def _(case):
    # 本物の Git と grep を起動するので、時計の回数は比べない。
    case.history(base=listed('a'))
    plan = case.second(case.first(), 'log')
    case.flow(case.run_args(plan), 'load', 'matcher', expect=None)
    case.ops.append({'op': 'stop'})
    case.ops += case.steps(case.extend_args(plan, 'log'), 'verify-prepared', 'matcher', 'effective', 'publish', 'origins', 'verify')[2:]
    case.ops.append({'op': 'current', 'policy': 0})
    case.ops += case.steps(case.extend_args(plan, 'log'), 'load', 'resolve')
    case.expect(None)


# ---------------------------------------------------------------- 流し方

class Tools(base.Tools):
    def __init__(self, root, native, compiler):
        super().__init__(root, native, compiler)
        self.grep = os.path.realpath(shutil.which('grep'))
        self.drivers['legacy'] = [sys.executable, '-I', '-B', str(Path(__file__).resolve()), '--legacy-driver']


def move_created(case, side, before):
    """できたファイルだけを、別の場所へ移す(出力先のフォルダは、両版で同じ物を使う)。値は、増えた物の相対パス。"""
    kept = case.dir / ('out.' + side)
    kept.mkdir(mode=0o700)
    created = sorted(set(base.snapshot([case.out], times=False)) - set(before))
    for n, name in enumerate(created): os.rename(os.fsencode(case.out) + b'/' + name.encode('latin-1')[2:], kept / str(n))
    return created


def run_side(case, side, before, before_out):
    base.remove_tree(case.temp)
    case.temp.mkdir(mode=0o700)
    case.prepare_temp(case.temp)
    for fake, real, plan in ((case.fake, case.tools.git, case.plan), (case.grep, case.tools.grep, case.grep_plan)):
        # umask 0277 の条件でも書き足せて読めるよう、先に作っておく。
        fake.with_name(fake.name + '.log').write_bytes(b'')
        fake.with_name(fake.name + '.plan').write_text(''.join(line + '\n' for line in [real, *plan]))
    spec, report = case.dir / (side + '.case'), case.dir / (side + '.result')
    if side == 'legacy' and 'cli' in case.rule:
        raw, code, output, leftover = run_entry(case, spec)
    else:
        spec.write_text(json.dumps(case.spec(side)))
        report.write_bytes(b'')
        code, output, leftover = base.execute(case, case.tools.drivers[side] + [str(spec), str(report)], side)
        text = report.read_text()
        if not text: raise CheckError('%s の駆動役が結果を書かずに終わった(終了値 %s): %s' % (side, code, output))
        raw = json.loads(text)
        leftover += ['子 %d' % pid for pid in raw['pids'] if not base.support_proc.wait_absent(pid, timeout=10)]
        # 入口の比較では、駆動役が前もって作った物(使っていない予算など)を比べない。
        if 'cli' in case.rule: raw.update(blank())
    tree = base.row_trees(case, raw)
    os.chmod(case.temp, 0o700)
    for source, target in reversed(case.restore):
        if os.path.lexists(target): os.rename(target, source)
    touched = {os.path.relpath(path, case.dir) for path in case.touched}
    value = normalize(raw, case.touched, case.produced)
    logs = {name: [base.git_line(line, case.added[side]) for line in (case.dir / 'bin' / (name + '.log')).read_bytes().splitlines()]
            for name in ('git', 'grep')}
    after_out = base.snapshot([case.out], times=True)
    changed = [name for name, item in before_out.items() if name not in after_out or any(
        after_out[name][key] != item[key] for key in item if item['kind'] != 'directory' or key in ('kind', 'mode'))]
    value.update(exit=code, output=output, leftover=leftover, tree=tree, out=base.snapshot([case.out], times=False),
                 source=['出力先に前から在る物が変わった: %s' % name for name in changed] + base.source_changes(
                     before, base.snapshot([case.work, case.keep, case.plans, case.spots], times=True), touched=touched), **logs)
    problems = safety_problems(case, value, raw, sorted(set(after_out) - set(before_out)))
    move_created(case, side, before_out)
    # 旧版の後の木は、同じパスで次を流せるよう、別の名前へ変えておく。
    case.temp.rename(case.dir / ('temp.' + side))
    return value, problems


def blank():
    return {'used': {}, 'clocks': None, 'children': [], 'pids': [], 'reader': {name: [] for name in base.READER_FIELDS}}


def run_entry(case, spec):
    """本物の入口 diagnostic-git.py を、駆動役と同じ環境で流す。"""
    argv = [bytes.fromhex(arg) for arg in case.ops[0]['argv']]
    out, err = (case.dir / ('entry.' + name) for name in ('stdout', 'stderr'))
    with open(out, 'wb') as stdout, open(err, 'wb') as stderr:
        process = subprocess.Popen([sys.executable, '-I', '-B', str(ENTRY), *argv], cwd=str(case.run_cwd or case.dir), env=case.env,
                                   start_new_session=True, umask=case.umask, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr)
        leftover = []
        try:
            try: process.wait(timeout=base.DRIVER_TIMEOUT)
            except subprocess.TimeoutExpired: leftover.append('時間切れ')
            if not leftover and not base.group_ended(process.pid)[0]: leftover.append('群 %d' % process.pid)
        finally:
            if leftover or process.returncode is None: base.stop_group(process)
    result = {'exit': process.returncode, 'stdout': out.read_bytes().hex(), 'stderr': err.read_bytes().hex()}
    return dict(blank(), ops=[{'ok': result}], debug=[]), 0, '', leftover


def run_case(numbered):
    number, case = numbered
    started = time.monotonic()
    try:
        case.prepare(number)
        before = base.snapshot([case.work, case.keep, case.plans, case.spots], times=True)
        before_out = base.snapshot([case.out], times=True)
        old, old_problems = run_side(case, 'legacy', before, before_out)
        new, new_problems = run_side(case, 'native', before, before_out)
        problems = compare(case.rule, old, new)
        problems += ['旧版の安全の性質: ' + line for line in old_problems] + ['Rust の安全の性質: ' + line for line in new_problems]
        case.lengths = [len(rows) for rows in old['ops'] if isinstance(rows, list)]
    except (CheckError, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        problems = ['流せなかった: %s: %s' % (type(error).__name__, error)]
    finally:
        if case.dir is not None: base.remove_tree(case.dir)
    return case, problems, time.monotonic() - started


def inputs(case):
    """条件の件数。入力ごとに結果を書く操作は、入力の数で数える。"""
    return len(case.rule.get('rows', ())) or 1


def run_selftest():
    """比較器の自己検査。1 件も流れないか、1 件でも落ちれば失敗。"""
    result = base.run_command([sys.executable, '-B', str(SELFTEST)], cwd=base.ROOT, timeout=300)
    text = result.stderr.decode('utf-8', 'replace')
    ran = re.search(r'^Ran ([0-9]+) tests? in ', text, re.MULTILINE)
    if result.returncode != 0 or not ran or int(ran[1]) == 0 or not re.search(r'^OK$', text, re.MULTILINE):
        raise CheckError('比較器の自己検査が通らない:\n' + text)
    print('R4D-4 の自己検査: %s 件合格' % ran[1], flush=True)


def run_all(native, only):
    started = time.monotonic()
    compiler = check_prerequisites()
    native = Path(native).resolve(strict=True)
    if only is None: run_selftest()
    # 本物の take は /tmp の下の保護領域を拒むので、実 HOME の下に作る。
    root = Path(tempfile.mkdtemp(prefix='r4d4-', dir=os.path.realpath(Path.home())))
    mismatched, total, spent, counts = 0, 0, dict.fromkeys(GROUPS, 0.0), {}
    try:
        tools = Tools(root, native, compiler)
        cases = [PlanCase(tools, *entry) for entry in CASES]
        names = [case.name for case in cases]
        if len(set(names)) != len(names): raise CheckError('同じ名前の条件がある')
        skipped = [] if LINUX else [name for name in names if name in LINUX_ONLY]
        cases = [case for case in cases if case.name not in skipped]
        if only is not None: cases = [case for case in cases if case.name.startswith(only)]
        with ThreadPoolExecutor(base.WORKERS) as pool:
            for case, problems, seconds in pool.map(run_case, enumerate(cases)):
                counts[case.group] = counts.get(case.group, 0) + inputs(case)
                total += inputs(case)
                spent[case.group] += seconds
                if problems:
                    mismatched += 1
                    print('不一致 %s:\n  %s' % (case.name, '\n  '.join(problems)), file=sys.stderr, flush=True)
                if only is not None: print('%s: %d 件 %.1f 秒 %s' % (case.name, inputs(case), seconds, getattr(case, 'lengths', '')))
        for group in GROUPS:
            if group in counts: print('R4D-4 の組 %s: %d 件・のべ %.1f 秒' % (group, counts[group], spent[group]), flush=True)
        if not LINUX: print(base.added_line(cases).replace('R4D-3b', 'R4D-4'), flush=True)
        shortage = check_counts(counts, skipped, LINUX) if only is None else []
        for problem in shortage: print(problem, file=sys.stderr, flush=True)
    finally:
        base.remove_tree(root)
    seconds = time.monotonic() - started
    if only is not None:
        print('R4D-4 の一部だけを流した: %d 件・不一致 %d 件・%.1f 秒' % (total, mismatched, seconds))
        return 0 if cases and not mismatched else 1
    print('R4D-4 の比較: 入力 %d 件・不一致 %d 件・%.1f 秒' % (total, mismatched, seconds), flush=True)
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
