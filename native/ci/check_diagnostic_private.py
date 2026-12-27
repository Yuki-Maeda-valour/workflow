#!/usr/bin/env python3
"""R4D-3b(#544): 保護記録の結び付けと専用の管理領域の、旧版と Rust の比較器。

製品の入口ではない。Rust の検査 native/crates/cli/tests/diagnostic_private.rs が `--r4d3b-compare` で起動する。

使い方:
  --native <Rust の駆動役のパス> [--only <組か条件の名前の始まり>]
      自己検査(test_diagnostic_private.py)を流した後、1 つの条件ごとに、旧版と Rust の駆動役を同じ場所の同じ物に
      順に当てて結果を比べる。最後に `R4D-3b の比較: 入力 <件数> 件・不一致 0 件・<秒> 秒` を出して終了値 0。
      --only は手元で一部だけを流すとき用で、要約の行を出さない(合格とは数えない)。
  --legacy-driver <条件の JSON> <結果の JSON>
      この比較器が `python3 -I -B` で起動する。旧版の部品で 1 つの条件を実行し、結果を書く。

前提: Python 3.10 系・root 以外・C コンパイラ `cc`・bash 4.0 以上・git 2.45 以上。Mac では GNU の `stat`・`find`・`grep` も。
欠ければ失敗にする(飛ばさない)。

作る物は、実 HOME の下の新しい 0700 のフォルダ 1 つの中だけに置く(本物の `take` は `/tmp` の下の保護領域を拒む)。
消すのも、そのフォルダだけである。
"""
import sys

# 旧版の駆動役は `-I` で動く。scripts/ の補助を読み込まないよう、駆動役の道では標準ライブラリだけを使う。
import errno
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import time

ROOT = Path(__file__).resolve().parents[2]
LEGACY = ROOT / 'plugins/dev-workflow/skills/do-task/scripts'
EXPIRED = 1e9
QUANTITIES = ('management_copy', 'management_output', 'management_entries', 'worktree_entries', 'body', 'patch_copy',
              'git_output', 'stderr', 'json')


def load_legacy(name):
    """旧版の部品を、旧版の入口 `diagnostic-git.py` の load_module と同じ形で読み込む。"""
    spec = importlib.util.spec_from_file_location(name.replace('-', '_'), LEGACY / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# ================================================================ 旧版の駆動役

class OrderedSet(set):
    """たどる順だけを、bytes の順に決めた set(旧版が取りうる順の 1 つ)。"""

    def __iter__(self):
        return iter(sorted(super().__iter__()))


def apply_change(op):
    target = bytes.fromhex(op['path'])
    how = op['do']
    if how == 'write':
        with open(target, 'wb') as handle: handle.write(bytes.fromhex(op['data']))
    elif how == 'rename': os.rename(target, bytes.fromhex(op['to']))
    elif how == 'remove': os.unlink(target)
    elif how == 'mkdir': os.mkdir(target)
    elif how == 'symlink': os.symlink(bytes.fromhex(op['to']), target)
    elif how == 'chmod': os.chmod(target, op['mode'])
    else: raise AssertionError('知らない変え方: %s' % how)


def legacy_driver(case_path, report_path):
    import resource
    import types
    case = json.loads(Path(case_path).read_text())
    # つなぎ方は diagnostic-git.py:24-36 と同じ。
    R = load_legacy('diagnostic-runtime')
    S = load_legacy('diagnostic-state')
    S.configure(R)
    if case['sorted']: S.set = OrderedSet
    D = load_legacy('diagnostic-private')
    D.configure(R, load_legacy('implementation-git').SAFE_GIT)
    D.Private.cfield = staticmethod(S.cfield)
    D.Private.reftable = load_legacy('diagnostic-reftable')
    clock = types.SimpleNamespace(calls=0, expire=None)

    def now():
        clock.calls += 1
        return EXPIRED if clock.expire is not None and clock.calls >= clock.expire else 0.0

    def restart(expire):
        clock.calls, clock.expire = 0, expire

    def encoded(value): return R.encoded(value).decode('ascii')

    def output(raw):
        return {'len': len(raw), 'sha': hashlib.sha256(raw).hexdigest(), 'head': raw[:4096].hex()}

    def contexts(state):
        return [dict(c, wt=c['wt'].hex(), gd=c['gd'].hex(), common=c['common'].hex()) for c in state.contexts]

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
        def __init__(self, temp):
            limits = dict(R.LIMITS)
            limits.update(case['limits'])
            self.rt = R.Runtime(R.Budget(clock=now if case['clock'] else None, seconds=300.0, limits=limits))
            self.rt.temp, self.rt.git = temp, os.fsdecode(bytes.fromhex(case['git']))
            self.state = self.private = self.old_limit = None
            # 予算を作るときの呼出しは数えない。
            restart(None)

        def call(self, op):
            name = op['op']
            if name == 'state':
                state = S.State(types.SimpleNamespace(
                    state=os.fsdecode(bytes.fromhex(op['state'])), cwd=os.fsdecode(bytes.fromhex(op['cwd'])),
                    manifest_sha256=op['manifest'], snapshot_sha256=op['snapshot'], context_id=op['context']), self.rt)
                self.state = state
                return {'path': state.path.hex(), 'cwd': state.cwd.hex(),
                        'binding': [state.binding['manifest_sha256'], state.binding['snapshot_sha256']],
                        'contexts': contexts(state), 'management': encoded(state.management),
                        'origin_sha': hashlib.sha256(state.origin_bytes).hexdigest(),
                        'ancestors': [state.ancestors(n) for n in range(len(state.contexts))]}
            if name == 'origins': return self.state.origins(self.state.origin_bytes)
            if name == 'private':
                if op['context'] is not None:
                    context = self.state.contexts[op['context']]
                else:
                    context = dict(op['direct'], parent=-1, depth=0, active=True, held=None)
                    for key in ('wt', 'gd', 'common'): context[key] = bytes.fromhex(context[key])
                private = D.Private(self.rt, self.state, context)
                self.private = private
                return {'paths': [p.hex() for p in (private.path, private.gd, private.common, private.work, private.home)],
                        'env': sorted([os.fsencode(k).hex(), os.fsencode(v).hex()] for k, v in private.env.items()),
                        'safe': [os.fsencode(arg).hex() for arg in private.safe], 'width': private.width,
                        'context': private.context['id'], 'odb': [p.hex() for p in private.odb_seen]}
            if name == 'refs': return encoded(self.private.refs())
            if name == 'head': return encoded(self.private.head())
            if name == 'oid': return self.private.oid(''.join(map(chr, op['value'])), op['unborn'])
            if name == 'git':
                return output(self.private.git(*(os.fsdecode(bytes.fromhex(a)) for a in op['args']), limit=op['limit']))
            if name == 'profile_backend':
                return output(self.private.profile_backend(*(os.fsdecode(bytes.fromhex(a)) for a in op['args'])))
            if name == 'write': return self.private.write(bytes.fromhex(op['path']), b'x' * op['size'])
            if name == 'verify': return self.rt.reader.verify()
            raise AssertionError('知らない操作: %s' % name)

        def run(self, op):
            name = op['op']
            if name == 'change': return apply_change(op)
            if name == 'stop': return self.rt.stop()
            if name == 'git-path':
                self.rt.git = os.fsdecode(bytes.fromhex(op['path']))
                return None
            if name == 'file-size': return self.file_size(op['limit'])
            if name == 'sweep': return self.sweep(op)
            try: return {'ok': self.call(op)}
            except R.Failure as error: return {'failure': [error.reason, error.code]}
            except OSError as error: return {'os': error.errno}
            except UnicodeError: return {'unicode': True}
            except ValueError: return {'value': True}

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

    def canonical(value):
        """Rust の駆動役の serde_json(鍵の順・空白なし)と同じ字面。"""
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')

    driver = Driver(bytes.fromhex(case['temp']))
    results = [driver.run(op) for op in case['ops']]
    if driver.old_limit is not None: driver.file_size(None)
    Path(report_path).write_text(json.dumps({
        'ops': results, 'contexts': None if driver.state is None else contexts(driver.state),
        'used': used(driver.rt.budget), 'clocks': clock.calls if case['clock'] else None,
        'children': [child.poll() for child in driver.rt.children], 'pids': [child.pid for child in driver.rt.children],
        'reader': records(driver.rt.reader)}))
    return 0


if __name__ == '__main__' and sys.argv[1:2] == ['--legacy-driver']:
    sys.exit(legacy_driver(*sys.argv[2:]))


# ================================================================ 比較器

import argparse  # noqa: E402
from concurrent.futures import ThreadPoolExecutor  # noqa: E402
import functools  # noqa: E402
import shutil  # noqa: E402
import signal  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402

if str(ROOT / 'scripts') not in sys.path:
    # 末尾に足す。先頭に足すと、同じ名前のテストの読み込み先を変えてしまう。
    sys.path.append(str(ROOT / 'scripts'))
import support_proc  # noqa: E402
from support_native import run_command  # noqa: E402

LINUX = sys.platform.startswith('linux')
# 旧 Python が Mac で子の環境へ足す変数。これだけを比較から外す(2026-11-12 02:41 の決定)。
ADDED = '__CF_USER_TEXT_ENCODING='
WORKERS = 4
MIB = 1024 * 1024
COMMAND_TIMEOUT = 120
DRIVER_TIMEOUT = 300
SELFTEST = Path(__file__).with_name('test_diagnostic_private.py')
GIT_SOURCE = Path(__file__).with_name('r4d3b_git.c')
GUARD = LEGACY / 'implement-guard.sh'
RECORDS = ('4-meta.txt', 'config-contexts.txt', 'config-origins.txt')

GROUPS = ('bind', 'state-error', 'origins', 'management', 'env', 'private-error', 'odb', 'git-reply', 'refs', 'deadline')
# 差し替えない旧版でも流し、成功の結果と失敗の種類を照らす組。
PLAIN_GROUPS = ('bind', 'origins')
# 組ごとの件数の下限(両 OS に共通の件数)。割れば失敗にする。
MINIMUM = {'bind': 20, 'state-error': 55, 'origins': 41, 'management': 8, 'env': 13, 'private-error': 51,
           'odb': 29, 'git-reply': 46, 'refs': 93, 'deadline': 11}
# Mac で流さない条件の閉じた一覧(APFS は UTF-8 でない名前を作れない)。
LINUX_ONLY = ('bind/non-utf8-names', 'odb/non-utf8-path')

# Git に渡す環境の名前(旧版の `Private.env`)。不一致の表示では、このほかの変数の値を出さない。
GIT_ENVIRONMENT = ('PATH', 'HOME', 'LC_ALL', 'GIT_CONFIG_NOSYSTEM', 'GIT_CONFIG_SYSTEM', 'GIT_CONFIG_GLOBAL',
                   'GIT_CONFIG_COUNT', 'GIT_DIR', 'GIT_COMMON_DIR', 'GIT_INDEX_FILE', 'GIT_WORK_TREE',
                   'GIT_OBJECT_DIRECTORY', 'GIT_OPTIONAL_LOCKS', 'GIT_NO_LAZY_FETCH', 'GIT_TERMINAL_PROMPT',
                   'GIT_LITERAL_PATHSPECS', 'GIT_ATTR_NOSYSTEM')

# 駆動役が書く欄(pids は残りの確かめだけに使い、比べない)。
DRIVER_FIELDS = ('ops', 'contexts', 'used', 'clocks', 'children', 'reader')
# 比較器が外から見る欄。
OUTSIDE_FIELDS = ('exit', 'output', 'tree', 'git', 'source', 'leftover')
FIELDS = DRIVER_FIELDS + OUTSIDE_FIELDS
STATE_FIELDS = ('path', 'cwd', 'binding', 'contexts', 'management', 'origin_sha', 'ancestors')
PRIVATE_FIELDS = ('paths', 'env', 'safe', 'width', 'context', 'odb')
READER_FIELDS = ('files', 'dirs', 'missing', 'sets', 'owners')
GIT_FIELDS = ('argv', 'env', 'cwd', 'fds', 'stdin')
SWEEP_FIELDS = ('n', 'result', 'used', 'clocks', 'reader', 'tree')


class CheckError(Exception):
    """比較器の失敗。メッセージを標準エラーへ出して終了値 1 にする。"""


# ---------------------------------------------------------------- 前提

# GNU の道具の表示(`grep (GNU grep) 3.11` など)。括弧の始まりからの表記だけに一致させる。
# Mac の標準の grep は `grep (BSD grep, GNU compatible) 2.6.0-FreeBSD` と出すので、GNU の語を探すだけでは通ってしまう。
GNU_VERSION = rb'\(GNU [^)\n]*\) ([0-9]+)\.([0-9]+)'


def tool_version(argv, pattern):
    """道具の版の (大, 小)。無いか読めなければ None。"""
    # 訳した表示(日本語など)では字面が変わるので、C にする。
    try: result = run_command(argv, cwd='/', timeout=30, env=dict(os.environ, LC_ALL='C'))
    except OSError: return None
    found = re.search(pattern, result.stdout)
    return (int(found[1]), int(found[2])) if result.returncode == 0 and found else None


def check_prerequisites(version=None, euid=None, linux=LINUX, which=shutil.which, tool=tool_version):
    """前提が欠ければ CheckError(飛ばさない)。使う cc のパスを返す。"""
    version = sys.version_info[:2] if version is None else version
    euid = os.geteuid() if euid is None else euid
    problems = []
    if tuple(version) != (3, 10): problems.append('Python 3.10 系が要る(今は %d.%d)' % tuple(version))
    if euid == 0: problems.append('root 以外の利用者で動かす必要がある(権限の検査が意味を失う)')
    compiler = which('cc')
    if not compiler: problems.append('C コンパイラ cc が要る')
    for name, pattern, least in (('bash', rb'version ([0-9]+)\.([0-9]+)', (4, 0)),
                                 ('git', rb'git version ([0-9]+)\.([0-9]+)', (2, 45))):
        found = tool([name, '--version'], pattern) if which(name) else None
        if found is None or found < least: problems.append('%s %d.%d 以上が要る(今は %s)' % (name, *least, found))
    if not linux:
        for name in ('stat', 'find', 'grep'):
            if not which(name) or tool([name, '--version'], GNU_VERSION) is None:
                problems.append('GNU の %s が要る' % name)
    if problems: raise CheckError('R4D-3b の前提が満たされない: ' + ' / '.join(problems))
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

def readable(value):
    return bytes.fromhex(value).decode('latin-1')


def git_line(raw, added=None):
    """偽の Git の 1 行。環境は並びを除いた項目の集まり(重複は残す)にする。Mac で外した値は added に足す。"""
    line = json.loads(raw)
    env = [readable(item) for item in line['env']]
    if not LINUX:
        if added is not None: added += [item[len(ADDED):] for item in env if item.startswith(ADDED)]
        env = [item for item in env if not item.startswith(ADDED)]
    return dict(line, env=sorted(env), argv=[readable(item) for item in line['argv']], cwd=readable(line['cwd']),
                stdin=readable(line['stdin']))


def normalize(raw, touched=()):
    """駆動役の結果を、比べる形にする。touched は、名前の変更で触ったパス(ファイルの記録の ctime だけを外す)。"""
    value = {name: item for name, item in raw.items() if name != 'pids'}
    ops = []
    for result in value['ops']:
        inner = result.get('ok') if isinstance(result, dict) else None
        if isinstance(inner, dict) and 'odb' in inner:
            result = {'ok': dict(inner, env=['%s=%s' % (readable(k), readable(v)) for k, v in inner['env']],
                                 safe=[readable(v) for v in inner['safe']], paths=[readable(v) for v in inner['paths']],
                                 odb=[readable(v) for v in inner['odb']])}
        ops.append(result)
    value['ops'] = ops
    reader = dict(value['reader'])
    names = {os.fsencode(path).hex() for path in touched}
    files = [row.split(' ') for row in reader['files']]
    reader['files'] = [row[:6] + (['-'] if row[0] in names else row[6:7]) + row[7:] for row in files]
    reader['files'] = [' '.join([readable(row[0]), *row[1:]]) for row in reader['files']]
    for name in ('dirs', 'owners', 'sets'):
        reader[name] = [readable(row.split(' ')[0]) + ' ' + ' '.join(row.split(' ')[1:]) for row in reader[name]]
    reader['missing'] = [readable(row) for row in reader['missing']]
    value['reader'] = reader
    return value


def outcome(result):
    """1 つの操作の結果の短い形(`ok`・理由・`os:<errno の名前>`・`value`・`unicode`・`sweep`。返す物の無い操作は None)。"""
    if result is None: return None
    if isinstance(result, list): return 'sweep'
    if 'ok' in result: return 'ok'
    if 'failure' in result: return result['failure'][0]
    if 'os' in result: return 'os:' + errno.errorcode.get(result['os'], str(result['os']))
    return 'unicode' if 'unicode' in result else 'value'


def masked(value):
    """不一致の表示のための形。決めた 17 個のほかの環境変数は、名前だけにする。"""
    if isinstance(value, dict):
        out = {key: masked(item) for key, item in value.items()}
        if isinstance(value.get('env'), list): out['env'] = [masked_variable(item) for item in value['env']]
        return out
    return [masked(item) for item in value] if isinstance(value, list) else value


def masked_variable(item):
    name = str(item).split('=', 1)[0]
    return item if name in GIT_ENVIRONMENT else name + '=<値は出さない>'


def short(value):
    text = json.dumps(masked(value), ensure_ascii=False, default=repr)
    return text if len(text) <= 600 else text[:600] + '…'


def differences(path, old, new):
    if isinstance(old, dict) and isinstance(new, dict):
        out = []
        for key in sorted(old.keys() | new.keys()):
            if key not in old or key not in new: out.append('%s.%s: 片方に無い' % (path, key))
            elif key == 'env':
                left, right = ([masked_variable(item) for item in side[key]] for side in (old, new))
                if old[key] != new[key]: out.append('%s.env: 旧版 %s / Rust %s' % (path, short(left), short(right)))
            else: out += differences('%s.%s' % (path, key), old[key], new[key])
        return out
    if isinstance(old, list) and isinstance(new, list) and len(old) == len(new) and any(
            isinstance(item, (dict, list)) for item in old + new):
        return [line for n, pair in enumerate(zip(old, new)) for line in differences('%s[%d]' % (path, n), *pair)]
    if type(old) is type(new) and old == new: return []
    return ['%s: 旧版 %s / Rust %s' % (path, short(old), short(new))]


def shape_problems(value):
    """結果の欄がそろっているか。両版で同じ欄が欠けても、合格にしない。"""
    out = []

    def fields(label, item, names):
        if not isinstance(item, dict) or set(item) != set(names):
            out.append('%s の欄が違う: %s' % (label, sorted(item) if isinstance(item, dict) else item))
    fields('結果', value, FIELDS)
    if out: return out
    for result in value['ops']:
        inner = result.get('ok') if isinstance(result, dict) else None
        if isinstance(inner, dict) and 'binding' in inner: fields('保護記録', inner, STATE_FIELDS)
        elif isinstance(inner, dict) and 'len' not in inner: fields('専用の管理領域', inner, PRIVATE_FIELDS)
        if isinstance(result, list):
            for row in result: fields('期限の行', row, SWEEP_FIELDS)
    fields('Reader の記録', value['reader'], READER_FIELDS)
    for line in value['git']: fields('Git の記録', line, GIT_FIELDS)
    return out


def side_problems(rule, value):
    """1 つの版だけで決まる誤り。

    rule: expect(操作の結果の短い形の並び。最初の失敗で決まる 1 つの字面でもよい。`|` は、機種で違いうる結果の区切り)と、
    sweeps(期限の操作ごとの、N の数の下限)。
    """
    out = shape_problems(value)
    if out: return out
    names = sorted(GIT_ENVIRONMENT)
    out += ['Git の環境の名前が違う: %s' % short(line) for line in value['git']
            if sorted(item.split('=', 1)[0] for item in line['env']) != names]
    if value['exit'] != 0 or value['output'] != '': out.append('駆動役が失敗した: %s %s' % (value['exit'], value['output']))
    if value['source']: out.append('元の物が変わった: %s' % short(value['source']))
    if value['leftover']: out.append('プロセスが残った: %s' % value['leftover'])
    found = [outcome(result) for result in value['ops']]
    want = rule.get('expect')
    if isinstance(want, str):
        found = [next((item for item in found if item not in ('ok', 'sweep', None)), 'ok')]
        want = [want]
    if want is not None and not (len(found) == len(want) and all(
            item == one if one is None else item in one.split('|') for item, one in zip(found, want))): out.append('操作の結果が %s でない: %s' % (short(want), short(found)))
    sweeps = [result for result in value['ops'] if isinstance(result, list)]
    least = rule.get('sweeps', [])
    if len(sweeps) != len(least): out.append('期限の操作の数が違う: %d' % len(sweeps))
    for rows, count in zip(sweeps, least):
        if not rows or rows[0]['result'] != {'failure': ['time-limit', 20]}:
            out.append('最初の期限の結果が time-limit でない: %s' % short(rows[:1]))
        # 最後の行だけが、期限に当たらずに終わる。
        out += ['期限の結果が time-limit でない: %s' % short(row) for row in rows[:-1]
                if row['result'] != {'failure': ['time-limit', 20]}][:3]
        if rows and rows[-1]['result'] == {'failure': ['time-limit', 20]}: out.append('最後まで期限に当たった')
        if len(rows) < count: out.append('期限の回数が足りない: %d(下限 %d)' % (len(rows), count))
    return out


def compare(rule, old, new, plain=None):
    """2 つの結果の違いの説明の並びを返す(空なら一致)。plain は、差し替えない旧版の結果。"""
    out = ['%s: %s' % (side, line) for side, value in (('旧版', old), ('Rust', new)) for line in side_problems(rule, value)]
    out += differences('結果', old, new)
    if plain is not None:
        # 順を決めないので、量と記録は比べない。
        for name in ('ops', 'contexts', 'exit', 'output', 'source', 'leftover'):
            out += ['順をそろえない旧版との違い ' + line for line in differences(name, plain.get(name), old.get(name))]
    return out


# ---------------------------------------------------------------- 木

def snapshot(roots, *, times):
    """木の項目ごとの、種類・権限・中身。times が真なら、大きさ・mtime・ctime も入れる。"""
    tree = {}

    def visit(path, name):
        info = os.lstat(path)
        kind = {stat.S_IFREG: 'file', stat.S_IFDIR: 'directory', stat.S_IFLNK: 'link',
                stat.S_IFIFO: 'fifo'}.get(stat.S_IFMT(info.st_mode), 'other')
        item = {'kind': kind, 'mode': stat.S_IMODE(info.st_mode), 'body': None}
        if times: item.update(size=info.st_size, mtime=info.st_mtime_ns, ctime=info.st_ctime_ns)
        tree[name.decode('latin-1')] = item
        try:
            if kind == 'link': item['body'] = os.readlink(path).decode('latin-1')
            elif kind == 'file':
                hasher = hashlib.sha256()
                with open(path, 'rb') as handle:
                    for block in iter(lambda: handle.read(MIB), b''): hasher.update(block)
                item['body'] = hasher.hexdigest()
            elif kind == 'directory':
                for child in sorted(os.listdir(path)): visit(path + b'/' + child, name + b'/' + child)
        except PermissionError: item['body'] = '読めない'
    for root in roots:
        path = os.fsencode(root)
        visit(path, b'.' if len(roots) == 1 else os.path.basename(path))
    return tree


def source_changes(before, after, *, touched=(), sparse=()):
    """元の物の変化の説明の並び(空なら変わっていない)。

    touched は名前の変更で触ったパスで、そのパスの ctime と、親のフォルダの mtime・ctime だけを外す。
    sparse は object の置き場で、その下の通常のファイルの mtime・ctime だけを外す(git が展開するときに新しくする)。
    """
    parents = {os.path.dirname(path) for path in touched}
    out = []
    for name in sorted(before.keys() | after.keys()):
        if name not in before or name not in after:
            out.append('%s: %s' % (name, '増えた' if name in after else '消えた'))
            continue
        loose = set()
        if name in touched: loose |= {'ctime'}
        if name in parents: loose |= {'mtime', 'ctime'}
        if before[name]['kind'] == 'file' and any(name.startswith(root + '/') for root in sparse): loose |= {'mtime', 'ctime'}
        for key, value in before[name].items():
            if key not in loose and after[name][key] != value:
                out.append('%s の %s: %s → %s' % (name, key, value, after[name][key]))
    return out


def remove_tree(path):
    """この比較器が作ったフォルダを消す。読めないフォルダは、読めるようにしてから消す。"""
    if not os.path.lexists(path): return
    for folder, names, _ in os.walk(path):
        for name in names:
            item = os.path.join(folder, name)
            if not os.path.islink(item): os.chmod(item, 0o700)
    shutil.rmtree(path)


# ---------------------------------------------------------------- 材料

GIT_FIXED = {
    'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_SYSTEM': os.devnull,
    'GIT_AUTHOR_NAME': 'R4D', 'GIT_AUTHOR_EMAIL': 'r4d@example.invalid',
    'GIT_COMMITTER_NAME': 'R4D', 'GIT_COMMITTER_EMAIL': 'r4d@example.invalid',
    'GIT_AUTHOR_DATE': '2026-01-01T00:00:00Z', 'GIT_COMMITTER_DATE': '2026-01-01T00:00:00Z',
    'GIT_TERMINAL_PROMPT': '0', 'LC_ALL': 'C', 'GIT_PAGER': 'cat',
}
GIT_OPTIONS = ('-c', 'init.defaultBranch=main', '-c', 'core.fsmonitor=', '-c', 'core.hooksPath=/dev/null',
               '-c', 'maintenance.auto=false', '-c', 'gc.auto=0', '-c', 'protocol.file.allow=always')


def hexed(value):
    return os.fsencode(value).hex()


def points(text):
    return [ord(c) for c in text]


class Tools:
    """全部の条件が使う物。作る物は root の中だけに置く。"""

    def __init__(self, root, native, compiler):
        self.root, self.native = Path(root), Path(native)
        self.fake = self.root / 'fake-git'
        built = run_command([compiler, '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-O1', '-o', str(self.fake),
                             str(GIT_SOURCE)], cwd=self.root, timeout=COMMAND_TIMEOUT)
        if built.returncode != 0:
            raise CheckError('検査用の Git を組めない:\n' + built.stderr.decode('utf-8', 'replace'))
        self.git = os.path.realpath(shutil.which('git'))
        self.safe = [hexed(arg) for arg in load_legacy('implementation-git').SAFE_GIT]
        self.drivers = {side: [sys.executable, '-I', '-B', str(Path(__file__).resolve()), '--legacy-driver']
                        for side in ('plain', 'legacy')}
        self.drivers['native'] = [str(self.native), '--driver']


class Case:
    """1 つの条件。build が材料を作り、操作の並び(ops)と、決まっている結果(rule)を決める。"""

    def __init__(self, tools, group, label, build):
        self.tools, self.group, self.name, self.build = tools, group, '%s/%s' % (group, label), build
        self.added = {'plain': [], 'legacy': [], 'native': []}
        self.ops, self.rule, self.limits, self.env, self.plan = [], {}, {}, {}, []
        self.clock, self.umask, self.run_cwd, self.git_path = False, 0o022, None, None
        self.restore, self.touched, self.sparse = [], set(), set()
        self.prepare_temp = lambda temp: None
        self.dir = None

    def prepare(self, number):
        # パスの段数と長さを抑える(深さの上限と、Mac のパスの長さの上限に余裕を持たせる)。
        self.dir = self.tools.root / ('c%03d' % number)
        self.work, self.keep, self.temp = self.dir / 'work', self.dir / 'keep', self.dir / 'temp'
        for folder in (self.dir, self.work, self.keep, self.dir / 'home', self.dir / 'config', self.dir / 'tmp',
                       self.dir / 'bin'):
            folder.mkdir(mode=0o700)
        self.fake = self.dir / 'bin/git'
        shutil.copy2(self.tools.fake, self.fake)
        self.area = self.temp / 'context-0'
        self.repo = self.target = self.work / 'repo'
        self.build(self)

    # ---- repo

    def run_git(self, *args, cwd=None, input=None):
        env = dict(GIT_FIXED, PATH=os.environ.get('PATH', os.defpath), HOME=str(self.dir / 'home'))
        result = run_command([self.tools.git, *GIT_OPTIONS, *args], cwd=str(cwd or self.repo), env=env, input=input,
                             timeout=COMMAND_TIMEOUT)
        if result.returncode != 0:
            raise CheckError('git %s が失敗した: %s' % (args[0], result.stderr.decode('utf-8', 'replace')[-600:]))
        return result.stdout

    def make_repo(self, *options, commit=True, path=None):
        path = path or self.repo
        self.run_git('init', '-q', *options, str(path), cwd=self.work)
        (path / 'seed.txt').write_bytes(b'public seed\n')
        if commit:
            self.run_git('add', '--', 'seed.txt', cwd=path)
            self.run_git('commit', '-qm', 'seed', cwd=path)

    def commit(self, message='change', cwd=None):
        self.run_git('add', '--all', cwd=cwd)
        self.run_git('commit', '-qm', message, cwd=cwd)

    def head(self, name='HEAD'):
        return self.run_git('rev-parse', name).decode('ascii').strip()

    def linked(self, *options):
        """linked worktree を作り、そこを作業場所にする。どちらの側にも、専用の参照を置く。"""
        self.make_repo(*options)
        self.run_git('update-ref', 'refs/worktree/main-only', 'HEAD')
        self.target = self.work / 'linked'
        self.run_git('worktree', 'add', '-q', '-b', 'linked', str(self.target))
        self.run_git('update-ref', 'refs/worktree/own', 'HEAD', cwd=self.target)
        self.run_git('update-ref', 'refs/bisect/bad', 'HEAD', cwd=self.target)

    # ---- 保護記録

    def take(self, cwd=None):
        """本物の take で保護記録を作る(環境は native/ci/check_diagnostic_state.py の take_records と同じ)。"""
        target = self.target
        (target / 'task').mkdir(exist_ok=True)
        (target / 'task/t.md').write_bytes('# タスク\n\n- [ ] 通常の試験\n'.encode())
        env = {'PATH': os.environ.get('PATH', os.defpath), 'LC_ALL': 'C', 'HOME': str(self.dir / 'home'),
               'XDG_CONFIG_HOME': str(self.dir / 'config'), 'XDG_STATE_HOME': str(self.keep),
               'TMPDIR': str(self.dir / 'tmp'), 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_SYSTEM': os.devnull,
               'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CEILING_DIRECTORIES': str(self.work), 'GIT_PAGER': 'cat',
               'PYTHONDONTWRITEBYTECODE': '1'}
        self.cwd = Path(cwd or target)
        result = run_command(['bash', str(GUARD), 'take', '--cwd', str(self.cwd), '--task-md',
                              str(target / 'task/t.md')], cwd=str(self.work), env=env, timeout=COMMAND_TIMEOUT)
        if result.returncode != 0:
            raise CheckError('本物の take が失敗した(%d): %s' % (
                result.returncode, result.stderr.decode('utf-8', 'replace')[-600:]))
        fields = dict(line.split('=', 1) for line in result.stdout.decode('utf-8', 'surrogateescape').splitlines())
        self.state = Path(fields['STATE_DIR'])
        if self.state.parent != self.keep / 'dev-workflow' or not self.state.name.startswith('guard-'):
            raise CheckError('take の記録の場所が想定と違う: %s' % self.state)
        self.manifest, self.snapshot = fields['MANIFEST_SHA256'], fields['SNAPSHOT_SHA256']
        self.records = self.state / 'snapshot'

    def rehash(self):
        """書き換えた記録に合わせて、2 つの確認用の値を作り直す。"""
        self.manifest = hashlib.sha256((self.state / 'manifest.tsv').read_bytes()).hexdigest()
        rows = b''.join(b'%s  %s\n' % (hashlib.sha256((self.records / os.fsdecode(name)).read_bytes()).hexdigest().encode(), name)
                        for name in sorted(map(os.fsencode, os.listdir(self.records))) if not name.startswith(b'.'))
        self.snapshot = hashlib.sha256(rows).hexdigest()

    def edit(self, name, change):
        """記録の 1 つの行の並びを書き換えて、確認用の値を作り直す。change は行の並び(bytes)を受けて返す。"""
        path = self.records / name
        path.write_bytes(b''.join(row + b'\n' for row in change(path.read_bytes().split(b'\n')[:-1])))
        self.rehash()

    # ---- 操作

    def bind(self, context=0, **changes):
        op = {'op': 'state', 'state': hexed(self.state), 'cwd': hexed(self.cwd), 'manifest': self.manifest,
              'snapshot': self.snapshot, 'context': context}
        op.update(changes)
        self.ops.append(op)

    def add(self, *names):
        self.ops += [{'op': name} for name in names]

    def private(self, context=None, gd=None, common=None, format='sha1', backend='files', number=0):
        """専用の管理領域を作る。context は記録の番号。無ければ、repo の .git を指す context を直接書く。"""
        gd = gd or self.repo / '.git'
        direct = {'id': number, 'wt': hexed(self.target), 'gd': hexed(gd), 'common': hexed(common or gd),
                  'format': format, 'backend': backend}
        self.ops.append({'op': 'private', 'context': context, 'direct': None if context is not None else direct})

    def oid(self, value, unborn=False):
        self.ops.append({'op': 'oid', 'value': points(value), 'unborn': unborn})

    def git(self, *args, op='git', limit=None):
        self.ops.append({'op': op, 'args': [hexed(arg) for arg in args], 'limit': limit})

    def read_all(self):
        self.add('refs', 'head')
        self.oid('HEAD')
        self.oid('refs/heads/main')
        self.git('ls-files', '--stage', '-z')

    def change(self, do, path, **values):
        """専用の管理領域の中の物を変える。"""
        values = {key: hexed(item) if key in ('to', 'data') else item for key, item in values.items()}
        self.ops.append(dict({'op': 'change', 'do': do, 'path': hexed(path)}, **values))

    def put(self, path, data):
        self.change('write', path, data=data)

    def swap(self, path, prepared=None):
        """材料の中の物を、名前の変更だけで、先に用意した隣の物に替える(prepared が無ければ消えた形にする)。"""
        moves = [(path, path.with_name(path.name + '.old'))]
        if prepared is not None: moves.append((prepared, path))
        self.swap_moves(moves)

    def swap_moves(self, moves):
        for source, target in moves:
            self.change('rename', source, to=target)
            self.restore.append((source, target))
            self.touched |= {str(source), str(target)}

    def lose_git(self):
        """使う Git のパスを、無い物へ替える(期限を数える間に、子を起動しないため)。"""
        self.ops.append({'op': 'git-path', 'path': hexed(self.dir / 'bin/missing')})

    def sweep(self, least, *names, fresh=False, most=20000):
        """期限が切れる時点を 1 回ずつずらして流す。names は操作の名前か、操作そのもの。"""
        ops = [name if isinstance(name, dict) else {'op': name} for name in names]
        self.ops.append({'op': 'sweep', 'ops': ops, 'fresh': fresh, 'most': most})
        self.rule.setdefault('sweeps', []).append(least)

    def expect(self, *outcomes):
        """操作ごとの結果の短い形。1 つだけ渡せば、最初の失敗(無ければ `ok`)。"""
        self.rule['expect'] = outcomes[0] if len(outcomes) == 1 else list(outcomes)

    def spec(self, side):
        return {'ops': self.ops, 'limits': self.limits, 'clock': self.clock, 'temp': hexed(self.temp),
                'git': hexed(self.git_path or self.fake), 'safe': self.tools.safe, 'sorted': side != 'plain'}


CASES = []


def condition(group, label):
    """材料を作る関数を、条件として登録する。"""
    def register(build):
        CASES.append((group, label, build))
        return build
    return register


# ---------------------------------------------------------------- bind

def whole(case, *contexts, cwd=None):
    """結び付けから、終わりの照合までの全部。"""
    case.take(cwd)
    case.bind()
    for context in contexts or (0,):
        case.private(context)
        case.read_all()
    case.add('origins', 'verify')
    if 'expect' not in case.rule: case.expect('ok')


@condition('bind', 'files')
def bind_files(case):
    case.make_repo()
    whole(case)


@condition('bind', 'sha256')
def bind_sha256(case):
    case.make_repo('--object-format=sha256')
    whole(case)


@condition('bind', 'reftable')
def bind_reftable(case):
    case.make_repo('--ref-format=reftable')
    whole(case)


@condition('bind', 'reftable-sha256')
def bind_reftable_sha256(case):
    case.make_repo('--ref-format=reftable', '--object-format=sha256')
    whole(case)


@condition('bind', 'linked-files')
def bind_linked_files(case):
    case.linked()
    whole(case)


@condition('bind', 'linked-reftable')
def bind_linked_reftable(case):
    case.linked('--ref-format=reftable')
    whole(case)


@condition('bind', 'split-index')
def bind_split_index(case):
    case.make_repo()
    case.run_git('update-index', '--split-index')
    if not list((case.repo / '.git').glob('sharedindex.*')): raise CheckError('sharedindex ができない')
    whole(case)


def sparse(case, packed):
    case.make_repo()
    for name in ('in', 'out'):
        (case.repo / name).mkdir()
        (case.repo / name / 'file').write_text(name)
    case.commit()
    case.run_git('sparse-checkout', 'init', '--cone', '--sparse-index')
    case.run_git('sparse-checkout', 'set', 'in')
    if packed: case.run_git('gc', '-q', '--prune=now')
    # Git は sparse index を展開するときに、在る object のファイルの時刻を新しくする。
    case.sparse.add(str(case.repo / '.git/objects'))
    whole(case)


@condition('bind', 'sparse-loose')
def bind_sparse_loose(case): sparse(case, False)


@condition('bind', 'sparse-pack')
def bind_sparse_pack(case): sparse(case, True)


@condition('bind', 'alternates-6')
def bind_alternates(case):
    case.make_repo()
    objects = case.repo / '.git/objects'
    chain = [case.work / ('alternate-%d' % n) for n in range(6, 0, -1)]
    for store in chain: (store / 'info').mkdir(parents=True)
    # 元の object をすべて 6 段目へ移し、元 → 1 段目 → … → 6 段目とつなぐ。
    for path in list(objects.iterdir()):
        if path.name != 'info': path.rename(chain[-1] / path.name)
    for store, child in zip([objects, *chain[:-1]], chain):
        (store / 'info/alternates').write_text(str(child) + '\n')
    whole(case)


@condition('bind', 'shallow')
def bind_shallow(case):
    origin = case.work / 'origin'
    case.make_repo(path=origin)
    (origin / 'seed.txt').write_text('second\n')
    case.commit(cwd=origin)
    case.run_git('clone', '-q', '--depth', '1', origin.as_uri(), str(case.repo), cwd=case.work)
    if not (case.repo / '.git/shallow').is_file(): raise CheckError('shallow ができない')
    whole(case)


def submodule(case):
    source = case.work / 'module'
    case.make_repo(path=source)
    case.make_repo()
    case.run_git('submodule', 'add', '-q', str(source), 'child')
    case.commit()


@condition('bind', 'submodule-active')
def bind_submodule(case):
    submodule(case)
    whole(case, 0, 1)


@condition('bind', 'submodule-deinitialized')
def bind_submodule_deinit(case):
    submodule(case)
    case.run_git('submodule', 'deinit', '-q', '-f', '--', 'child')
    whole(case)


@condition('bind', 'submodule-git-link')
def bind_submodule_link(case):
    submodule(case)
    (case.repo / 'child/.git').unlink()
    (case.repo / 'child/.git').symlink_to('../.git/modules/child')
    whole(case, 1)


def git_link(case):
    case.make_repo()
    (case.repo / '.git').rename(case.work / 'admin')
    (case.repo / '.git').symlink_to(case.work / 'admin')


@condition('bind', 'git-link')
def bind_git_link(case):
    git_link(case)
    whole(case)


@condition('bind', 'unborn')
def bind_unborn(case):
    case.make_repo(commit=False)
    case.take()
    case.bind()
    case.private(0)
    case.add('refs', 'head')
    case.oid('HEAD', unborn=True)
    case.oid('HEAD')
    case.git('ls-files', '--stage', '-z')
    case.add('origins', 'verify')
    case.expect('ok', 'ok', 'ok', 'ok', 'ok', 'revision-unavailable', 'ok', 'ok', 'ok')


@condition('bind', 'detached')
def bind_detached(case):
    case.make_repo()
    case.run_git('checkout', '-q', '--detach')
    whole(case)


@condition('bind', 'packed-refs-and-tags')
def bind_packed(case):
    case.make_repo()
    case.run_git('tag', 'light')
    case.run_git('tag', '-m', 'note', 'heavy')
    case.run_git('branch', 'gone')
    case.run_git('pack-refs', '--all')
    case.run_git('branch', 'loose')
    whole(case)


@condition('bind', 'stash')
def bind_stash(case):
    case.make_repo()
    (case.repo / 'seed.txt').write_text('stashed\n')
    case.run_git('stash', 'push', '-q')
    whole(case)


@condition('bind', 'non-utf8-names')
def bind_non_utf8(case):
    case.make_repo()
    with open(os.fsencode(case.repo) + b'/\xff.txt', 'wb') as handle: handle.write(b'x')
    case.commit()
    case.run_git('branch', b'b\xfe')
    whole(case)


@condition('bind', 'inner-folder')
def bind_inner(case):
    case.make_repo()
    inner = case.repo / 'one/two [x]*'
    inner.mkdir(parents=True)
    (inner / 'file').write_text('x')
    case.commit()
    whole(case, cwd=inner)


# ---------------------------------------------------------------- state-error

def state_error(label, expected):
    """本物の記録を作った後に変える条件。変える関数は、State へ渡す値の違いを返してよい。"""
    def register(change):
        def build(case):
            case.make_repo()
            case.take()
            case.bind(**(change(case) or {}))
            # 確認用の値は、変えた後の物にする(変える関数が作り直したときだけ変わる)。
            case.expect(expected)
        CASES.append(('state-error', label, build))
        return change
    return register


def fresh_hashes(case):
    case.rehash()
    return {'manifest': case.manifest, 'snapshot': case.snapshot}


@state_error('folder-link', 'state-binding')
def _(case):
    link = case.state.with_name('guard-link')
    link.symlink_to(case.state)
    return {'state': hexed(link)}


# リンクを O_DIRECTORY と O_NOFOLLOW で開いた失敗。Linux は ENOTDIR になる。Mac の open(2) の説明は、O_NOFOLLOW で
# 最後の段がリンクなら ELOOP とする。Mac で実際に出る値は未確認なので、Mac だけ 2 つを並べる。
@state_error('parent-link', 'os:ENOTDIR' if LINUX else 'os:ENOTDIR|os:ELOOP')
def _(case):
    (case.keep / 'link').symlink_to(case.state.parent)
    return {'state': hexed(case.keep / 'link' / case.state.name)}


@state_error('trailing-slash', 'ok')
def _(case): return {'state': hexed(str(case.state) + '/')}


@state_error('dots', 'ok')
def _(case): return {'state': hexed('%s/./../%s//' % (case.state, case.state.name))}


@state_error('relative', 'ok')
def _(case):
    case.run_cwd = case.state.parent
    return {'state': hexed(case.state.name), 'cwd': hexed(os.path.relpath(case.cwd, case.state.parent))}


@state_error('mode-0755', 'state-binding')
def _(case): case.state.chmod(0o755)


@state_error('mode-sticky', 'state-binding')
def _(case): case.state.chmod(0o1700)


@state_error('other-name', 'state-binding')
def _(case):
    other = case.state.with_name('keep-' + case.state.name)
    case.state.rename(other)
    case.state = other
    return {'state': hexed(other)}


@state_error('regular-file', 'state-binding')
def _(case):
    other = case.state.with_name('guard-file')
    other.write_text('x')
    other.chmod(0o700)
    return {'state': hexed(other)}


@state_error('missing-folder', 'os:ENOENT')
def _(case): return {'state': hexed(case.state.with_name('guard-none'))}


@state_error('nul-in-path', 'value')
def _(case): return {'state': hexed(str(case.state)) + '00'}


@state_error('manifest-hash', 'state-binding')
def _(case): return {'manifest': '0' * 64}


@state_error('manifest-hash-uppercase', 'state-binding')
def _(case): return {'manifest': case.manifest.upper()}


@state_error('snapshot-hash', 'state-binding')
def _(case): return {'snapshot': '0' * 64}


@state_error('manifest-missing', 'os:ENOENT')
def _(case): (case.state / 'manifest.tsv').unlink()


def break_manifest(case):
    with open(case.state / 'manifest.tsv', 'ab') as handle: handle.write(b'x\t-\t-\tname\n')


@state_error('manifest-format', 'state-schema')
def _(case):
    break_manifest(case)
    return fresh_hashes(case)


# 値の照合は、形式の検査より先に行う。
@state_error('manifest-hash-and-format', 'state-binding')
def _(case): break_manifest(case)


@state_error('manifest-and-snapshot', 'state-schema')
def _(case):
    break_manifest(case)
    shutil.rmtree(case.records)
    return {'manifest': hashlib.sha256((case.state / 'manifest.tsv').read_bytes()).hexdigest()}


@state_error('hidden-file', 'ok')
def _(case): (case.records / '.hidden').write_text('x')


@state_error('extra-file', 'state-binding')
def _(case): (case.records / 'extra').write_text('x')


@state_error('extra-file-with-hash', 'ok')
def _(case):
    (case.records / 'extra').write_text('x')
    return fresh_hashes(case)


@state_error('snapshot-missing', 'os:ENOENT')
def _(case): shutil.rmtree(case.records)


@state_error('snapshot-file', 'os:ENOTDIR')
def _(case):
    shutil.rmtree(case.records)
    case.records.write_text('x')


def special(label, place, make):
    @state_error(label, 'not-regular')
    def _(case):
        path = case.state / place
        body = path.read_bytes() if path.exists() else b''
        if path.exists(): path.unlink()
        make(path, body)


def make_link(path, body):
    beside = path.parent.parent / 'linked-body'
    beside.write_bytes(body)
    path.symlink_to(beside)


for _name, _place in (('manifest', 'manifest.tsv'), ('entry', 'snapshot/4-meta.txt'), ('extra', 'snapshot/zz')):
    special(_name + '-fifo', _place, lambda path, body: os.mkfifo(path))
    special(_name + '-link', _place, make_link)
    special(_name + '-folder', _place, lambda path, body: path.mkdir())


def without_record(name):
    @state_error('without-' + name, 'old-state')
    def _(case):
        (case.records / name).unlink()
        return fresh_hashes(case)


for _name in RECORDS: without_record(_name)


@state_error('without-record-and-hash', 'state-binding')
def _(case): (case.records / RECORDS[0]).unlink()


def sized(label, place, size, expected):
    @state_error(label, expected)
    def _(case):
        with open(case.state / place, 'wb') as handle: handle.truncate(size)
        return fresh_hashes(case)


sized('entry-16mib', 'snapshot/extra', 16 * MIB, 'ok')
sized('entry-over-16mib', 'snapshot/extra', 16 * MIB + 1, 'file-limit')
sized('manifest-over-16mib', 'manifest.tsv', 16 * MIB + 1, 'file-limit')


@state_error('unreadable-entry', 'os:EACCES')
def _(case): (case.records / RECORDS[0]).chmod(0)


@state_error('other-folder', 'state-binding')
def _(case): return {'cwd': hexed(case.work)}


@state_error('missing-cwd', 'state-binding')
def _(case): return {'cwd': hexed(case.work / 'none')}


for _label, _number in (('context-1', 1), ('context-negative', -1), ('context-large', 5000)):
    state_error(_label, 'context-binding')(lambda case, number=_number: {'context': number})


@state_error('long-number', 'value')
def _(case):
    def change(rows):
        fields = rows[1].split(b'\t')
        fields[11] = b'0' * 4301
        return [rows[0], b'\t'.join(fields), *rows[2:]]
    case.edit('config-contexts.txt', change)
    return fresh_hashes(case)


@condition('state-error', 'inactive-context')
def _(case):
    submodule(case)
    case.run_git('submodule', 'deinit', '-q', '-f', '--', 'child')
    case.take()
    case.bind(1)
    case.expect('context-binding')


def inactive_root(label, spell, expected):
    """0 番を使用中でなくし、その作業ツリーの字面を変える。使用中の 1 番は、元の 0 番の値にする。"""
    @condition('state-error', 'inactive-root-' + label)
    def build(case):
        case.make_repo()
        case.take()
        root = os.fsencode(case.repo)
        written = spell(root)

        def contexts(rows):
            fields = rows[1].split(b'\t')
            first, second = list(fields), list(fields)
            first[4], first[5] = b'0', written
            second[1:4] = b'1', b'0', b'1'
            return [rows[0], b'\t'.join(first), b'\t'.join(second), *rows[2:]]
        case.edit('config-contexts.txt', contexts)
        case.edit('4-meta.txt', lambda rows: [b'toplevel\t' + written if row.startswith(b'toplevel\t') else row
                                              for row in rows])
        case.bind(1)
        case.expect(expected)


inactive_root('normal', lambda root: root, 'ok')
inactive_root('double-slash', lambda root: root.replace(b'/work/', b'//work/'), 'management-binding')
inactive_root('leading-slashes', lambda root: b'/' + root, 'management-binding')
inactive_root('dot', lambda root: root.replace(b'/work/', b'/./work/'), 'management-binding')
inactive_root('trailing-slash', lambda root: root + b'/', 'management-binding')
inactive_root('dot-dot', lambda root: root + b'/../repo', 'management-binding')
inactive_root('parent', lambda root: os.path.dirname(root), 'ok')
inactive_root('other', lambda root: root + b'x', 'management-binding')


# ---------------------------------------------------------------- origins

def moved(label, before, after, prepare):
    """記録の後に、材料の物を名前の変更で替える条件を 2 つ置く。before は 1 回目の前に替えたとき、after は後に替えたときの結果。

    prepare は、替える物を隣に用意し、名前の変更の並びを返す。
    """
    @condition('origins', label + '-before')
    def first(case):
        moves = prepare(case)
        for source, target in moves: os.rename(source, target)
        case.bind()
        if before == 'ok': case.add('origins')
        case.expect(before)

    @condition('origins', label + '-after')
    def second(case):
        moves = prepare(case)
        case.bind()
        case.swap_moves(moves)
        case.add('origins')
        case.expect('ok', *[None] * len(moves), after)


def exchange(case, path, make):
    """path を、make が隣に作る物へ替える名前の変更の並び。"""
    fresh = case.work / 'prepared'
    make(fresh)
    return [(path, case.work / 'replaced'), (fresh, path)]


def plain_repo(case):
    case.make_repo()
    case.take()
    return case.repo / '.git'


def linked_repo(case):
    case.linked()
    case.take()
    return case.repo / '.git/worktrees/linked'


moved('git-remade', 'entry-binding', 'entry-binding', lambda case: exchange(
    case, plain_repo(case), lambda fresh: shutil.copytree(case.repo / '.git', fresh)))
moved('gd-replaced', 'entry-binding', 'entry-binding', lambda case: exchange(
    case, linked_repo(case), lambda fresh: shutil.copytree(case.repo / '.git/worktrees/linked', fresh)))
# 設定ファイルの中身は、照合の外にある。
moved('config-body', 'ok', 'ok', lambda case: exchange(
    case, plain_repo(case) / 'config', lambda fresh: fresh.write_text('[user]\nname = other\n')))


@functools.partial(moved, 'same-body', 'ok', 'source-changed')
def _(case):
    linked_repo(case)
    return exchange(case, case.target / '.git', lambda fresh: shutil.copyfile(case.target / '.git', fresh))


@functools.partial(moved, 'file-to-folder', 'entry-binding', 'entry-binding')
def _(case):
    linked_repo(case)
    return exchange(case, case.target / '.git', lambda fresh: fresh.mkdir())


moved('folder-to-file', 'entry-binding', 'entry-binding', lambda case: exchange(
    case, plain_repo(case), lambda fresh: fresh.write_text('x')))
moved('node-missing', 'entry-binding', 'entry-binding', lambda case: [(plain_repo(case), case.work / 'replaced')])


@functools.partial(moved, 'link-target', 'entry-binding', 'entry-binding')
def _(case):
    git_link(case)
    case.take()
    shutil.copytree(case.work / 'admin', case.work / 'other')
    return exchange(case, case.repo / '.git', lambda fresh: fresh.symlink_to(case.work / 'other'))


moved('appeared-file', 'entry-binding', 'entry-binding', lambda case: (
    lambda path: exchange(case, path, lambda fresh: fresh.write_text('x'))[1:])(plain_repo(case) / 'commondir'))
moved('appeared-broken-link', 'entry-binding', 'entry-binding', lambda case: (
    lambda path: exchange(case, path, lambda fresh: fresh.symlink_to('none'))[1:])(plain_repo(case) / 'commondir'))


# 読んだ後に替えると、中身の照合より先に、Reader が替わったことを見つける。
@functools.partial(moved, 'gitfile-body', 'entry-binding', 'source-changed')
def _(case):
    linked_repo(case)
    return exchange(case, case.target / '.git', lambda fresh: fresh.write_text('gitdir: /none\n'))


moved('commondir-body', 'entry-binding', 'source-changed', lambda case: exchange(
    case, linked_repo(case) / 'commondir', lambda fresh: fresh.write_text('../../.\n')))


def recorded(label, expected, change, linked=False):
    """記録の側を変える条件。change は「論理名 → 行の並び」を受けて変える(名前は repo からの相対)。"""
    @condition('origins', 'record-' + label)
    def build(case):
        (linked_repo if linked else plain_repo)(case)
        root = os.fsencode(case.work) + b'/'

        def rewrite(rows):
            head, groups = [], []
            for row in rows:
                if row.startswith(b'candidate\t'): groups.append([row])
                else: (groups[-1] if groups else head).append(row)
            table = {group[0].split(b'\t')[1][len(root):].decode(): group for group in groups}
            change(table, root)
            return head + [row for group in table.values() for row in group]
        case.edit('config-origins.txt', rewrite)
        case.bind()
        if expected == 'ok': case.add('origins')
        case.expect(expected)


def fields(number, value, kind):
    """グループの最後の kind の行の、1 つの欄を書き換える関数を返す。"""
    def change(rows):
        at = max(n for n, row in enumerate(rows) if row.startswith(kind + b'\t'))
        cells = rows[at].split(b'\t')
        cells[number] = value(cells[number]) if callable(value) else value
        rows[at] = b'\t'.join(cells)
    return change


COMMONDIR, GITFILE, CONFIG = 'repo/.git/commondir', 'linked/.git', 'repo/.git/config'
recorded('kind-file', 'entry-binding', lambda table, root: fields(1, b'f', b'node')(table[COMMONDIR]))
recorded('kind-unknown', 'entry-binding', lambda table, root: fields(1, b'?', b'node')(table[COMMONDIR]))
recorded('folder-number', 'entry-binding', lambda table, root: fields(2, b'1:1', b'node')(table[COMMONDIR]))
recorded('file-number', 'ok', lambda table, root: fields(2, b'1:1', b'node')(table[GITFILE]), linked=True)
recorded('data-without-node', 'entry-binding', lambda table, root: table[COMMONDIR].insert(1, b'data\t' + b'0' * 64))
recorded('data-not-ascii', 'unicode', lambda table, root: fields(1, b'\xff', b'data')(table[GITFILE]), linked=True)
recorded('data-uppercase', 'entry-binding', lambda table, root: fields(1, bytes.upper, b'data')(table[GITFILE]), linked=True)
recorded('no-candidate', 'entry-binding', lambda table, root: table.pop(COMMONDIR))
recorded('dot-dot-name', 'ok', lambda table, root: table[COMMONDIR].__setitem__(
    0, b'candidate\t' + root + b'repo/none/../.git/commondir'))
recorded('two-names', 'entry-binding', lambda table, root: table.__setitem__(
    'other', [b'candidate\t' + root + b'repo/none/../.git/commondir', b'data\t' + b'0' * 64]))
recorded('quote-in-node', 'state-schema', lambda table, root: fields(4, b'"x', b'node')(table[COMMONDIR]))
recorded('quote-in-link', 'state-schema', lambda table, root: fields(3, b'"x', b'node')(table[COMMONDIR]))
recorded('quote-in-missing', 'state-schema', lambda table, root: fields(1, b'"x', b'missing')(table[COMMONDIR]))
# 引かない論理名の行の誤りは、見つからない。
recorded('quote-in-unused-node', 'ok', lambda table, root: fields(4, b'"x', b'node')(table[CONFIG]))
recorded('quote-in-unused-missing', 'ok', lambda table, root: table[CONFIG].append(b'missing\t"x'))
recorded('quote-in-candidate', 'state-schema', lambda table, root: table[CONFIG].__setitem__(0, b'candidate\t"x'))


@condition('origins', 'record-link-text')
def _(case):
    git_link(case)
    case.take()
    case.edit('config-origins.txt', lambda rows: [row.replace(b'\t' + os.fsencode(case.work / 'admin') + b'\t', b'\tother\t')
                                                  for row in rows])
    case.bind()
    case.expect('entry-binding')


# ---------------------------------------------------------------- management

def placed(label, inside, expected='ok'):
    @condition('management', label)
    def build(case):
        case.make_repo()
        cwd = case.repo / inside
        cwd.mkdir(parents=True, exist_ok=True)
        case.take(cwd)
        case.bind()
        case.expect(expected)
    return build


placed('root', '.')
placed('one', 'one')
placed('three', 'one/two/three')


@condition('management', 'through-link')
def _(case):
    case.make_repo()
    (case.repo / 'one/two').mkdir(parents=True)
    (case.work / 'link').symlink_to(case.repo / 'one')
    case.take(case.repo / 'one/two')
    case.bind(cwd=hexed(case.work / 'link/two'))
    case.expect('ok')


def outside(label, name):
    @condition('management', label)
    def build(case):
        case.make_repo()
        (case.work / 'repo-other').mkdir()
        case.take()
        cwd = case.work / name
        case.edit('4-meta.txt', lambda rows: [b'cwd\t' + os.fsencode(cwd) if row.startswith(b'cwd\t') else row for row in rows])
        case.bind(cwd=hexed(cwd))
        case.expect('management-binding')


outside('outside', '.')
outside('outside-same-start', 'repo-other')


def lost(label, expected, leave):
    @condition('management', label)
    def build(case):
        case.make_repo()
        cwd = case.repo / 'one/two'
        cwd.mkdir(parents=True)
        case.take(cwd)
        cwd.rmdir()
        leave(cwd)
        case.bind()
        case.expect(expected)


lost('folder-missing', 'os:ENOENT', lambda cwd: None)
lost('folder-is-file', 'os:ENOTDIR', lambda cwd: cwd.write_text('x'))


# ---------------------------------------------------------------- env

def surrounded(label, expected='ok', config=None, **env):
    @condition('env', label)
    def build(case):
        case.make_repo()
        case.env = env
        case.take()
        if config is not None:
            with open(case.repo / '.git/config', 'a') as handle: handle.write(config)
        case.bind()
        case.private(0)
        case.expect(expected)
        if expected != 'ok': return
        case.read_all()
        case.add('origins', 'verify')


surrounded('object-directory', 'unsupported-object-environment', GIT_OBJECT_DIRECTORY='/none')
surrounded('object-directory-empty', GIT_OBJECT_DIRECTORY='')
surrounded('alternates', 'unsupported-object-environment', GIT_ALTERNATE_OBJECT_DIRECTORIES='/none')
surrounded('alternates-empty', GIT_ALTERNATE_OBJECT_DIRECTORIES='')
surrounded('trace', GIT_TRACE='1', GIT_TRACE2='1')
surrounded('namespace', GIT_NAMESPACE='other')
surrounded('config', GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0='core.bare', GIT_CONFIG_VALUE_0='true',
           GIT_CONFIG_PARAMETERS="'core.bare=true'", GIT_CONFIG_GLOBAL='/none', GIT_CONFIG_SYSTEM='/none')
surrounded('directories', GIT_DIR='/none', GIT_WORK_TREE='/none', GIT_INDEX_FILE='/none', GIT_COMMON_DIR='/none')
surrounded('locale-c', LC_ALL='C')
surrounded('locale-other', LC_CTYPE='POSIX', LANG='ja_JP.UTF-8', LANGUAGE='ja')
surrounded('path', PATH='/none', HOME='/none', TMPDIR='/none')
surrounded('broken-config', config='[broken\n')
surrounded('newer-config', config='[core]\nrepositoryformatversion = 99\n[extensions]\nunknown = true\n')


# ---------------------------------------------------------------- private-error

def direct(group, label, expected='ok', linked=False, reftable=False, more=(), **options):
    """直接書いた context で専用の管理領域を作る条件。材料を変える関数は、repo の `.git` を受ける。more は、作った後の操作の名前。"""
    def register(change):
        @condition(group, label)
        def build(case):
            if linked: case.linked()
            else: case.make_repo(*(['--ref-format=reftable'] if reftable else []))
            git = case.repo / '.git'
            change(case, git)
            case.private(gd=git / 'worktrees/linked' if linked else git, common=git,
                         backend='reftable' if reftable else 'files', **options)
            case.add(*more)
            if 'expect' not in case.rule: case.expect(expected)
        return change
    return register


def failing(label, expected='ok', **options): return direct('private-error', label, expected, **options)


def replaced(name, make):
    """`.git` の中の name を、make が作る物へ替える。"""
    def change(case, git):
        path = git / name
        if path.is_dir() and not path.is_symlink(): shutil.rmtree(path)
        elif os.path.lexists(path): path.unlink()
        path.parent.mkdir(parents=True, exist_ok=True)
        make(path)
    return change


def to_seed(path): path.symlink_to(path.parent / 'description')


failing('head-missing', 'os:ENOENT')(replaced('HEAD', lambda path: None))
failing('head-folder', 'not-regular')(replaced('HEAD', Path.mkdir))
failing('head-link', 'not-regular')(replaced('HEAD', to_seed))
failing('head-fifo', 'not-regular')(replaced('HEAD', os.mkfifo))
failing('index-missing')(replaced('index', lambda path: None))
failing('index-folder', 'not-regular')(replaced('index', Path.mkdir))
failing('sharedindex-folder', 'not-regular')(replaced('sharedindex.x', Path.mkdir))
failing('packed-refs-link', 'not-regular')(replaced('packed-refs', to_seed))
failing('shallow-fifo', 'not-regular')(replaced('shallow', os.mkfifo))
failing('refs-inner-link', 'incomplete-metadata')(replaced('refs/heads/link', lambda path: path.symlink_to('main')))
failing('refs-inner-fifo', 'incomplete-metadata')(replaced('refs/heads/fifo', os.mkfifo))
failing('refs-file', 'incomplete-metadata')(replaced('refs', lambda path: path.write_text('x')))
failing('refs-link', 'incomplete-metadata')(replaced('refs', lambda path: path.symlink_to('objects')))
failing('refs-missing', more=['refs', 'head'])(replaced('refs', lambda path: None))
failing('reftable-file', 'incomplete-metadata')(replaced('reftable', lambda path: path.write_text('x')))
failing('logs-file', 'os:ENOTDIR')(replaced('logs', lambda path: path.write_text('x')))
failing('objects-missing', 'os:ENOENT')(replaced('objects', lambda path: None))
failing('other-number', number=7)(lambda case, git: None)
failing('linked', linked=True, more=['refs', 'head'])(lambda case, git: None)
failing('gd-missing', 'os:ENOENT', linked=True)(lambda case, git: shutil.rmtree(git / 'worktrees/linked'))


def nested(count):
    """`refs` を深さ 0 として、深さ count のフォルダまで作り、一番下に参照を置く。"""
    def change(case, git):
        folder = git.joinpath('refs', *['d'] * count)
        folder.mkdir(parents=True)
        shutil.copyfile(git / 'refs/heads/main', folder / 'x')
    return change


failing('depth-40', more=['refs'])(nested(40))
failing('depth-41', 'management-depth-limit')(nested(41))
for _name in ('HEAD', 'index', 'refs/heads/main', 'refs/heads', '.'):
    failing('unreadable-' + _name.replace('/', '-').replace('.', 'gd'), 'os:EACCES')(
        lambda case, git, name=_name: (git / name).chmod(0))


@failing('context-exists', 'os:EEXIST')
def _(case, git): case.prepare_temp = lambda temp: (temp / 'context-0').mkdir()


@failing('context-is-broken-link', 'os:EEXIST')
def _(case, git): case.prepare_temp = lambda temp: (temp / 'context-0').symlink_to('none')


@failing('temp-not-writable', 'os:EACCES')
def _(case, git): case.prepare_temp = lambda temp: temp.chmod(0o500)


@condition('private-error', 'twice')
def _(case):
    case.make_repo()
    case.private()
    case.private()
    case.private(number=1)
    case.expect('ok', 'os:EEXIST', 'ok')


for _umask, _expected in ((0o022, 'ok'), (0o077, 'ok'), (0o002, 'ok'), (0o277, 'os:EACCES')):
    @failing('stash-umask-%04o' % _umask, _expected)
    def _(case, git, umask=_umask):
        (case.repo / 'seed.txt').write_text('stashed\n')
        case.run_git('stash', 'push', '-q')
        if not (git / 'logs/refs/stash').is_file(): raise CheckError('logs/refs/stash ができない')
        case.umask = umask


for _size in (0, 65536, 65537):
    failing('index-%d-bytes' % _size)(lambda case, git, size=_size: (git / 'index').write_bytes(b'i' * size))


@failing('index-over-200mib', 'file-limit')
def _(case, git): os.truncate(git / 'index', 200 * MIB + 1)


for _limit in (65000, 65536):
    @condition('private-error', 'file-size-%d' % _limit)
    def _(case, limit=_limit):
        case.make_repo()
        (case.repo / '.git/index').write_bytes(b'i' * 65537)
        case.ops.append({'op': 'file-size', 'limit': limit})
        case.private()
        case.ops.append({'op': 'file-size', 'limit': None})
        case.expect(None, 'os:EFBIG', None)


@failing('limit-copy', 'management_copy-limit')
def _(case, git): case.limits = {'management_copy': 30}


@failing('limit-entries', 'management_entries-limit')
def _(case, git): case.limits = {'management_entries': 12}


@failing('limit-output', 'git_output-limit')
def _(case, git):
    # 書いた後に終わらない Git を使い、子の終了値を決める。
    case.limits = {'git_output': 100}
    case.plan = ['version hold 101 -']


@condition('private-error', 'write')
def _(case):
    case.make_repo()
    case.private()
    for name, size in (('worktree/a', 0), ('worktree/b/c/d', 65537), ('worktree/a', 1), ('worktree/a/b', 1), ('home/x', 1)):
        case.ops.append({'op': 'write', 'path': hexed(case.area / name), 'size': size})
    case.change('symlink', case.area / 'worktree/link', to='none')
    case.ops.append({'op': 'write', 'path': hexed(case.area / 'worktree/link'), 'size': 1})
    case.expect('ok', 'ok', 'ok', 'os:EEXIST', 'os:EEXIST', 'ok', None, 'os:EEXIST')


# NUL を含む段の手前までのフォルダは作られ、NUL の段で ValueError になる。
for _label, _name in (('leaf', b'a\0b'), ('leaf-below-new', b'new/deep/a\0b'),
                      ('step', b'a\0b/c'), ('step-below-new', b'new/deep/a\0b/c/d')):
    @condition('private-error', 'write-nul-' + _label)
    def _(case, name=_name):
        case.make_repo()
        case.private()
        case.ops.append({'op': 'write', 'path': hexed(os.fsencode(case.area / 'worktree') + b'/' + name), 'size': 1})
        case.expect('ok', 'value')


# `gd` か `common` が根。元の `/` は読むだけである。
@condition('private-error', 'gd-root')
def _(case):
    case.make_repo()
    case.private(gd='/', common=case.repo / '.git')
    case.expect('os:ENOENT')


@condition('private-error', 'common-root')
def _(case):
    # Reader の記録は、`/` に `/<名前>` をそのままつないだ `//<名前>` になる。
    case.make_repo()
    case.private(gd=case.repo / '.git', common='/')
    case.expect('os:ENOENT')


# ---------------------------------------------------------------- odb

def store(case, name, text=None):
    """object の置き場を作り、`info/alternates` を書く。"""
    path = os.path.join(os.fsencode(case.work), os.fsencode(name))
    os.makedirs(path + b'/info')
    if text is not None:
        with open(path + b'/info/alternates', 'wb') as handle: handle.write(text)
    return path


def pointing(label, expected='ok', **options):
    """元の `info/alternates` の中身を、関数が返す bytes にする条件。"""
    def register(text):
        def change(case, git):
            body = text(case)
            if body is not None: (git / 'objects/info/alternates').write_bytes(body)
        return direct('odb', label, expected, more=['refs', 'head'] if expected == 'ok' else [], **options)(change)
    return register


@pointing('absolute')
def _(case): return store(case, 'one') + b'\n' + store(case, 'two') + b'\n'


@pointing('relative')
def _(case):
    store(case, 'one', b'../two\n')
    store(case, 'two')
    return b'../../../one\n'


@pointing('no-newline')
def _(case): return store(case, 'one')


@pointing('empty')
def _(case): return b''


@pointing('empty-lines')
def _(case): return b'\n\n' + store(case, 'one') + b'\n\n'


@pointing('cr')
def _(case): return store(case, 'one') + b'\r' + store(case, 'two') + b'\r'


@pointing('crlf')
def _(case): return store(case, 'one') + b'\r\n\r\n' + store(case, 'two') + b'\r\n'


@pointing('quoted')
def _(case): return b'"' + store(case, 'a\tb').replace(b'\t', b'\\t') + b'"\n"../../../\\157ne"\n' + (store(case, 'one') and b'')


@pointing('hash-line')
def _(case):
    # 旧版は `#` の行を特別に扱わない。相対のパスとして読む。
    store(case, 'repo/.git/objects/# note')
    return b'# note\n'


pointing('hash-line-missing', 'os:ENOENT')(lambda case: b'# note\n')


@pointing('cycle')
def _(case): return store(case, 'one', os.fsencode(case.repo / '.git/objects') + b'\n../one\n') + b'\n'


@pointing('same-twice')
def _(case):
    path = store(case, 'one')
    store(case, 'two', path + b'\n')
    return path + b'\n../../../two\n' + path + b'/../one\n'


@pointing('link')
def _(case):
    path = store(case, 'one')
    (case.work / 'link').symlink_to('one')
    return os.fsencode(case.work / 'link') + b'\n' + path + b'\n'


for _label, _line in (('root', b'/\n'), ('root-twice', b'//\n/\n')):
    # 根を置き場にする。無い `info/alternates` は、`//info/alternates` として記録に残る。
    pointing(_label)(lambda case, line=_line: line)
pointing('missing-store', 'os:ENOENT')(lambda case: b'../../../none\n')
pointing('file-store', 'os:ENOTDIR')(lambda case: b'../../../repo/seed.txt\n')
pointing('nul', 'value')(lambda case: b'../../../a\0b\n')


def chained(count):
    def text(case):
        for n in range(count, 0, -1): store(case, 's%d' % n, b'../s%d\n' % (n + 1) if n < count else None)
        return b'../../../s1\n'
    return text


pointing('depth-40')(chained(40))
pointing('depth-41', 'management-depth-limit')(chained(41))


@pointing('special-characters')
def _(case): return b'"' + store(case, 'q"b\\n\nl').replace(b'\\', b'\\\\').replace(b'"', b'\\"').replace(b'\n', b'\\n') + b'"\n'


@pointing('non-utf8-path')
def _(case): return store(case, b'o\xff') + b'\n'


pointing('open-quote', 'state-schema')(lambda case: b'"../one\n')
pointing('after-quote', 'state-schema')(lambda case: b'"../one"x\n')


@pointing('store-error', 'state-schema')
def _(case): return store(case, 'one') + b'\n' + store(case, 'two', b'"x\n') + b'\n'


@direct('odb', 'objects-link', more=['refs', 'head'])
def _(case, git):
    (git / 'objects').rename(case.work / 'objects')
    (git / 'objects').symlink_to(case.work / 'objects')
    # 相対の行は、リンクを解いた置き場からの相対になる。
    store(case, 'one')
    (case.work / 'objects/info/alternates').write_text('../one\n')


def alternates_is(label, expected, make):
    direct('odb', label, expected)(lambda case, git: make(git / 'objects/info/alternates'))


alternates_is('alternates-folder', 'not-regular', Path.mkdir)
alternates_is('alternates-fifo', 'not-regular', os.mkfifo)
alternates_is('alternates-link', 'not-regular', lambda path: path.symlink_to('packs'))


def oversized(path):
    with open(path, 'wb') as handle: handle.truncate(16 * MIB + 1)


alternates_is('alternates-over-16mib', 'file-limit', oversized)


# ---------------------------------------------------------------- git-reply

def reply(word, code, body): return '%s reply %d %s' % (word, code, body.hex() or '-')


def answered(label, plan, expected, *then):
    """決めた答えを返す Git で流す条件。then は、専用の管理領域を作った後の操作を足す関数。"""
    @condition('git-reply', label)
    def build(case):
        case.make_repo()
        case.plan = [plan] if isinstance(plan, str) else list(plan)
        case.private()
        for add in then: add(case)
        case.expect('ok', expected) if then else case.expect(expected)


UNAVAILABLE = 'runtime-unavailable'
for _label, _body, _expected in (
        ('three-numbers', b'git version 2.45.0\n', 'ok'), ('two-numbers', b'git version 2.45\n', 'ok'),
        ('vendor', b'git version 2.39.5 (Apple Git-154)\n', 'ok'), ('space', b'git version 12.345 x', 'ok'),
        ('word-after-dot', b'git version 2.45.windows.1\n', 'ok'), ('no-end', b'git version 2.45', UNAVAILABLE),
        ('one-number', b'git version 2\n', UNAVAILABLE), ('not-number', b'git version 2.x\n', UNAVAILABLE),
        ('text-before', b'\ngit version 2.45.0\n', UNAVAILABLE), ('carriage-return', b'git version 2.45\r\n', UNAVAILABLE),
        ('uppercase', b'Git version 2.45.0\n', UNAVAILABLE), ('empty', b'', UNAVAILABLE),
        ('4096-bytes', b'git version 2.45.0'.ljust(4096, b'x'), 'ok')):
    answered('version-' + _label, reply('version', 0, _body), _expected)
answered('version-4097-bytes', 'version hold 4097 -', 'output-limit')
answered('version-exit-1', reply('version', 1, b'git version 2.45.0\n'), 'git-failed')
FORMAT = '--show-object-format'
for _label, _plan, _expected in (
        ('exit-128', reply(FORMAT, 128, b'sha1\n'), 'unsupported-format'), ('exit-1', reply(FORMAT, 1, b'sha1\n'), 'git-failed'),
        ('signal', FORMAT + ' kill 9 -', 'git-failed'), ('sha256', reply(FORMAT, 0, b'sha256\n'), 'unsupported-format'),
        ('empty', reply(FORMAT, 0, b''), 'unsupported-format'), ('spaces', reply(FORMAT, 0, b' \tsha1\r\n\n'), 'ok'),
        ('inner-space', reply(FORMAT, 0, b'sha 1\n'), 'unsupported-format')):
    answered('format-' + _label, _plan, _expected)


def backend(*args): return lambda case: case.git(*args, op='profile_backend')


def plain_git(*args, limit=None): return lambda case: case.git(*args, limit=limit)


answered('blob-1mib', 'blob fill 0 %d' % MIB, 'ok', backend('cat-file', 'blob', 'x'))
answered('blob-over-1mib', 'blob hold %d -' % (MIB + 1), 'output-limit', backend('cat-file', 'blob', 'x'))
answered('profile-16kib', 'config fill 0 16384', 'ok', backend('config', '--list'))
answered('profile-over-16kib', 'config hold 16385 -', 'output-limit', backend('config', '--list'))
answered('cat-file-size-over-16kib', '-s hold 16385 -', 'output-limit', backend('cat-file', '-s', 'x'))
answered('limit-exact', 'status fill 0 10', 'ok', plain_git('status', limit=10))
answered('limit-over', 'status hold 11 -', 'output-limit', plain_git('status', limit=10))
answered('large-output', 'status fill 0 300000', 'ok', plain_git('status'))
for _code in (1, 128, 255):
    answered('git-exit-%d' % _code, 'status fill %d 3' % _code, 'git-failed', plain_git('status'))
for _signal in (9, 15): answered('git-signal-%d' % _signal, 'status kill %d -' % _signal, 'git-failed', plain_git('status'))


def named(value): return lambda case: case.oid(value)


VERIFY, OID = '--verify', b'0123456789' * 4
for _label, _plan, _expected in (
        ('exact', reply(VERIFY, 0, b' ' + OID + b'\n\n'), 'ok'), ('short', reply(VERIFY, 0, OID[1:] + b'\n'), 'revision-unavailable'),
        ('uppercase', reply(VERIFY, 0, b'ABCDEF6789' * 4 + b'\n'), 'revision-unavailable'),
        ('two-lines', reply(VERIFY, 0, OID + b'\n' + OID + b'\n'), 'revision-unavailable'),
        ('not-ascii', reply(VERIFY, 0, b'\xff' * 40), 'unicode'), ('exit-1', reply(VERIFY, 1, OID), 'revision-unavailable'),
        ('exit-128', reply(VERIFY, 128, OID), 'revision-unavailable'), ('exit-2', reply(VERIFY, 2, OID), 'git-failed'),
        ('over-4096-bytes', 'x^{commit} hold 4097 -', 'output-limit')):
    answered('oid-' + _label, _plan, _expected, named('x'))


def git_at(label, expected, place):
    @condition('git-reply', label)
    def build(case):
        case.make_repo()
        case.git_path = place(case)
        case.private()
        case.expect(expected)


def not_executable(case):
    path = case.work / 'git'
    path.write_text('x')
    return path


git_at('git-missing', 'os:ENOENT', lambda case: case.dir / 'bin/none')
git_at('git-not-executable', 'os:EACCES', not_executable)


# ---------------------------------------------------------------- refs

def edited(label, *expected, linked=False, reftable=False, setup=None, after=('refs', 'head')):
    """専用の管理領域を作った後に中身を変え、参照を読む条件。expected は、変えた後の操作ごとの結果。"""
    def register(change):
        @condition('refs', label)
        def build(case):
            if linked: case.linked()
            else: case.make_repo(*(['--ref-format=reftable'] if reftable else []))
            if setup: setup(case)
            git = case.repo / '.git'
            case.private(gd=git / 'worktrees/linked' if linked else git, common=git,
                         backend='reftable' if reftable else 'files')
            start = len(case.ops)
            change(case, case.area / 'common', case.area / 'gitdir')
            changed = sum(op['op'] == 'change' for op in case.ops[start:])
            if changed != len(case.ops) - start: raise CheckError('変える操作のほかは after に書く')
            for item in after:
                if callable(item): item(case, case.area / 'common')
                else: case.add(item)
            case.expect('ok', *[None] * changed, *expected)
        return change
    return register


def packed(label, *expected, **options):
    """`packed-refs` の中身を、関数が返す bytes にする条件。"""
    return lambda text: edited(label, *expected, **options)(
        lambda case, common, gitdir: case.put(common / 'packed-refs', text(case.head().encode())))


packed('packed-names', 'ok', 'ok')(lambda oid: b'# pack-refs with: peeled \n' + oid + b' refs/tags/a\n^' + oid + b'\n' + oid + b' refs/tags/b')
packed('packed-overridden', 'ok', 'ok')(lambda oid: b'1' * 40 + b' refs/heads/main\n')
packed('packed-crlf', 'ok', 'ok')(lambda oid: oid + b' refs/tags/a\r\n')
packed('packed-empty', 'ok', 'ok')(lambda oid: b'')
packed('packed-fetch-head', 'ok', 'ok')(lambda oid: oid + b' FETCH_HEAD\n' + oid + b' HEAD\n' + oid + b' A_1\n')
for _label, _text in (('one-field', b'%s\n'), ('three-fields', b'%s refs/tags/a x\n'), ('empty-line', b'\n%s refs/tags/a\n'),
                      ('two-spaces', b'%s  refs/tags/a\n'), ('short-oid', b'1%s refs/tags/a\n'), ('lowercase-name', b'%s fetch_head\n'),
                      ('dots', b'%s refs/heads/a..b\n'), ('lock', b'%s refs/heads/a.lock\n'), ('no-name', b'%s \n'),
                      ('long-name', b'%s refs/heads/' + b'a' * 1014 + b'\n')):
    packed('packed-' + _label, 'invalid-ref', 'invalid-ref')(lambda oid, text=_text: text % oid)
packed('packed-name-1024', 'ok', 'ok')(lambda oid: oid + b' refs/heads/' + b'a' * 1013 + b'\n')
packed('packed-uppercase-oid', 'invalid-ref', 'invalid-ref')(lambda oid: b'A' * 40 + b' refs/tags/a\n')
packed('packed-unknown-object', 'incomplete-metadata', 'incomplete-metadata')(lambda oid: b'1' * 40 + b' refs/tags/a\n')


def loose(label, *expected, name='refs/heads/x', **options):
    """1 つの参照のファイルの中身を、関数が返す bytes にする条件。"""
    return lambda text: edited(label, *expected, **options)(
        lambda case, common, gitdir: case.put(common / name, text(case.head().encode())))


loose('loose-no-newline', 'ok', 'ok')(lambda oid: oid)
loose('loose-symbolic', 'ok', 'ok')(lambda oid: b'ref: refs/heads/main\n\n')
loose('loose-missing-target', 'ok', 'ok')(lambda oid: b'ref: refs/heads/none\n')
loose('loose-chain', 'ok', 'ok', name='refs/heads/main')(lambda oid: b'ref: refs/heads/none')
for _label, _text in (('empty', b''), ('short', b'1234\n'), ('two-newlines', b'%s\n\n'), ('space', b' %s\n'), ('crlf', b'%s\r\n'),
                      ('bad-target', b'ref: refs/heads/a..b\n'), ('head-target', b'ref: HEAD\n'), ('two-spaces', b'ref:  refs/heads/main\n'),
                      ('target-space', b'ref: refs/heads/main \n')):
    loose('loose-' + _label, 'invalid-ref', 'invalid-ref')(lambda oid, text=_text: text % oid if b'%' in text else text)
# 頭の 4097 バイトだけを読む。最後の 1 バイトの誤りは、4098 バイトのときだけ見えない。
for _size, _expected in ((4096, 'invalid-ref'), (4097, 'invalid-ref'), (4098, 'ok')):
    loose('loose-%d-bytes' % _size, _expected, _expected)(
        lambda oid, size=_size: b'ref: refs/heads/main'.ljust(size - 1, b'\n') + b'x')
    edited('head-%d-bytes' % _size, 'ok', _expected)(
        lambda case, common, gitdir, size=_size: case.put(gitdir / 'HEAD', b'ref: refs/heads/main'.ljust(size - 1, b'\n') + b'x'))
loose('loose-self-cycle', 'symbolic-ref-cycle', 'symbolic-ref-cycle')(lambda oid: b'ref: refs/heads/x\n')


@edited('loose-cycle', 'symbolic-ref-cycle', 'symbolic-ref-cycle')
def _(case, common, gitdir):
    for name, target in (('a', 'b'), ('b', 'c'), ('c', 'a')): case.put(common / 'refs/heads' / name, 'ref: refs/heads/%s\n' % target)


@edited('loose-shared-chain', 'ok', 'ok')
def _(case, common, gitdir):
    for name, target in (('a', 'c'), ('b', 'c'), ('c', 'main'), ('d', 'none')):
        case.put(common / 'refs/heads' / name, 'ref: refs/heads/%s\n' % target)


@edited('linked-own-names', 'ok', 'ok', linked=True)
def _(case, common, gitdir):
    # 共有の側の専用の名前と、linked worktree の側の共有の名前は、どちらも使わない。
    oid = case.head()
    for folder in (common, gitdir):
        for name in ('bisect', 'worktree', 'rewritten', 'other'):
            if not (folder.name == 'gitdir' and name in ('bisect', 'worktree')) and not (folder.name == 'common' and name == 'worktree'):
                case.change('mkdir', folder / 'refs' / name)
            case.put(folder / 'refs' / name / folder.name, oid)
    case.put(gitdir / 'packed-refs', '%s refs/worktree/packed\n%s refs/tags/packed\n' % (oid, oid))


def cat_file(label, plan, expected):
    @condition('refs', 'cat-file-' + label)
    def build(case):
        case.make_repo()
        (case.repo / 'seed.txt').write_text('second\n')
        case.run_git('tag', 'old')
        case.commit()
        first, second = sorted((case.head(), case.head('old')))
        case.plan = [plan(first.encode(), second.encode())]
        case.private()
        case.add('refs')
        case.expect('ok', expected)


INCOMPLETE = 'incomplete-metadata'
for _label, _code, _text, _expected in (
        ('all', 0, b'%s commit\n%s commit\n', 'ok'), ('types', 0, b'%s tree\r\n%s \t blob', 'ok'),
        ('one-row', 0, b'%s commit\n', INCOMPLETE), ('three-rows', 0, b'%s commit\n%s commit\nx\n', INCOMPLETE),
        ('exit-1', 1, b'%s commit\n%s commit\n', INCOMPLETE), ('unknown-type', 0, b'%s commit\n%s missing\n', INCOMPLETE),
        ('three-fields', 0, b'%s commit\n%s commit 1\n', INCOMPLETE), ('empty', 0, b'', INCOMPLETE)):
    cat_file(_label, lambda first, second, code=_code, text=_text: reply(
        'cat-file', code, text % (first, second)[:text.count(b'%s')]), _expected)
cat_file('other-order', lambda first, second: reply('cat-file', 0, b'%s commit\n%s commit\n' % (second, first)), INCOMPLETE)
cat_file('signal', lambda first, second: 'cat-file kill 9 -', INCOMPLETE)


def fix(name, text): return lambda case, common: case.put(common / name, text)


def spoil(case, common): case.put(common / 'refs/heads/bad', 'x')


# 成功は保持し、失敗は保持しない。
edited('kept-after-success', 'ok', None, 'ok', 'ok', after=('refs', spoil, 'refs', 'head'))(lambda case, common, gitdir: None)


@edited('retried-after-failure', 'invalid-ref', None, 'ok', 'ok', 'ok',
        after=('refs', fix('refs/heads/bad', 'ref: refs/heads/main'), 'refs', 'refs', 'head'))
def _(case, common, gitdir): spoil(case, common)


def reftable_table(case, common, gitdir):
    """専用の管理領域に写った reftable の表の、1 つのパス。"""
    return common / 'reftable' / (case.repo / '.git/reftable/tables.list').read_text().split()[0]


edited('reftable-list', INCOMPLETE, INCOMPLETE, reftable=True)(
    lambda case, common, gitdir: case.put(common / 'reftable/tables.list', 'x\n'))
edited('reftable-table', 'invalid-reftable', 'invalid-reftable', reftable=True)(
    lambda case, common, gitdir: case.put(reftable_table(case, common, gitdir), 'REFT'))
edited('reftable-list-missing', INCOMPLETE, INCOMPLETE, reftable=True)(
    lambda case, common, gitdir: case.change('remove', common / 'reftable/tables.list'))
edited('reftable-table-missing', INCOMPLETE, INCOMPLETE, reftable=True)(
    lambda case, common, gitdir: case.change('remove', reftable_table(case, common, gitdir)))


@edited('reftable-empty', 'ok', 'incomplete-metadata', reftable=True)
def _(case, common, gitdir):
    for folder in (common, gitdir): case.put(folder / 'reftable/tables.list', b'')


def head_file(label, expected, text, refs='ok'):
    edited('head-' + label, refs, expected)(
        lambda case, common, gitdir: case.put(gitdir / 'HEAD', text(case.head().encode())))


head_file('detached', 'ok', lambda oid: oid + b'\n')
head_file('unknown-object', 'ok', lambda oid: b'1' * 40)
head_file('missing-target', 'ok', lambda oid: b'ref: refs/heads/none\n')
head_file('garbage', 'invalid-ref', lambda oid: b'garbage\n', INCOMPLETE)
# Git が専用の管理領域を repo と認めないと、refs の object の確かめが失敗する。
head_file('empty', 'invalid-ref', lambda oid: b'', INCOMPLETE)
head_file('bad-target', 'invalid-ref', lambda oid: b'ref: refs/heads/.x\n')
head_file('short-target', 'invalid-ref', lambda oid: b'ref: main\n', INCOMPLETE)
head_file('two-newlines', 'invalid-ref', lambda oid: oid + b'\n\n')


# HEAD の中身は、refs より先に確かめる。
@edited('head-before-refs', 'invalid-ref', 'invalid-ref', after=('head', 'refs'))
def _(case, common, gitdir):
    case.put(gitdir / 'HEAD', 'x')
    spoil(case, common)


def broken(name, place, missing, folder):
    """1 つのファイルを、読めない・フォルダ・無い・リンクにする。"""
    def path(common, gitdir): return (gitdir if place == 'gitdir' else common) / name
    label = name.replace('/', '-')
    head = place == 'gitdir'

    def results(value): return (INCOMPLETE, value) if head else (value, value)
    prepared = {} if name != 'packed-refs' else {'setup': lambda case: case.run_git('pack-refs', '--all')}
    edited(label + '-unreadable', *results('os:EACCES'), **prepared)(
        lambda case, common, gitdir: case.change('chmod', path(common, gitdir), mode=0))
    edited(label + '-missing', *results(missing), **prepared)(
        lambda case, common, gitdir: case.change('remove', path(common, gitdir)))

    @edited(label + '-folder', *results(folder), **prepared)
    def _(case, common, gitdir):
        case.change('remove', path(common, gitdir))
        case.change('mkdir', path(common, gitdir))

    @edited(label + '-link', *results(INCOMPLETE if head else 'ok'), **prepared)
    def _(case, common, gitdir):
        case.change('rename', path(common, gitdir), to=case.area / 'home/moved')
        case.change('symlink', path(common, gitdir), to=case.area / 'home/moved')

    @edited(label + '-broken-link', *results(missing if name == 'packed-refs' else 'os:ENOENT'), **prepared)
    def _(case, common, gitdir):
        case.change('remove', path(common, gitdir))
        case.change('symlink', path(common, gitdir), to='none')


broken('packed-refs', 'common', 'ok', 'os:EISDIR')
broken('refs/heads/main', 'common', 'ok', 'ok')
broken('HEAD', 'gitdir', 'os:ENOENT', 'os:EISDIR')


@edited('loose-link-to-folder', 'os:EISDIR', 'os:EISDIR')
def _(case, common, gitdir): case.change('symlink', common / 'refs/heads/x', to='../tags')


@edited('refs-folder-unreadable', 'os:EACCES', 'os:EACCES')
def _(case, common, gitdir): case.change('chmod', common / 'refs/heads', mode=0)


@edited('refs-folder-missing', 'ok', 'ok')
def _(case, common, gitdir): case.change('rename', common / 'refs', to=case.area / 'home/refs')


@edited('refs-folder-is-link', 'ok', 'ok')
def _(case, common, gitdir):
    case.change('rename', common / 'refs', to=case.area / 'home/refs')
    case.change('symlink', common / 'refs', to=case.area / 'home/refs')


@edited('common-not-searchable', 'ok', 'ok')
def _(case, common, gitdir):
    # 在るかの確かめの失敗は「無い」とする。
    case.change('chmod', common, mode=0o600)


def revisions(label, *pairs, prepare=lambda case: case.make_repo()):
    """名前から commit を読む条件。pairs は (名前, unborn, 結果)。"""
    @condition('refs', 'oid-' + label)
    def build(case):
        prepare(case)
        case.private()
        for value, unborn, _ in pairs: case.oid(value(case) if callable(value) else value, unborn=unborn)
        case.expect('ok', *[expected for *_, expected in pairs])


def tagged(case):
    case.make_repo()
    case.run_git('tag', 'light')
    case.run_git('tag', '-m', 'note', 'heavy')
    case.run_git('tag', 'blob', case.head('HEAD:seed.txt'))


NO_REVISION = 'revision-unavailable'
revisions('names', ('HEAD', False, 'ok'), ('HEAD', True, 'ok'), ('refs/heads/main', False, 'ok'), ('main', False, 'ok'),
          (lambda case: case.head(), False, 'ok'), (lambda case: case.head()[:7], False, 'ok'), ('refs/', False, NO_REVISION),
          ('refs/heads/none', False, NO_REVISION), ('refs/heads/none', True, NO_REVISION), ('none', False, NO_REVISION),
          ('', False, NO_REVISION), ('--all', False, NO_REVISION), ('HEAD~9', False, NO_REVISION), ('日本', False, NO_REVISION))
revisions('tags', ('refs/tags/light', False, 'ok'), ('refs/tags/heavy', False, 'ok'), ('heavy', False, 'ok'),
          ('refs/tags/blob', False, NO_REVISION), prepare=tagged)
revisions('surrogates', ('\ud800', False, 'unicode'), ('refs/\ud800', False, 'unicode'), ('\udcff', False, NO_REVISION),
          ('refs/\udcff', False, 'unicode'))
revisions('nul', ('a\0b', False, 'value'), ('refs/a\0b', False, NO_REVISION))
revisions('unborn', ('HEAD', True, 'ok'), ('HEAD', False, NO_REVISION), ('refs/heads/main', True, NO_REVISION),
          # 参照が 1 つも無ければ、名前を変換しない。
          ('refs/\ud800', False, NO_REVISION), prepare=lambda case: case.make_repo(commit=False))


@condition('refs', 'oid-after-bad-head')
def _(case):
    case.make_repo()
    case.private()
    case.put(case.area / 'gitdir/HEAD', 'x')
    case.oid('HEAD')
    case.oid('main')
    case.expect('ok', None, 'invalid-ref', NO_REVISION)


# ---------------------------------------------------------------- deadline

def expiring(label, least, prepare, private=True):
    """記録の結び付け(と、専用の管理領域を作る所)の途中で、期限を 1 回ずつずらす条件。毎回、新しい一時フォルダを使う。"""
    @condition('deadline', label)
    def build(case):
        prepare(case)
        case.take()
        case.clock = True
        # 期限を数える間に、子を起動しない。
        case.git_path = case.dir / 'bin/missing'
        case.bind()
        case.private(0)
        ops, case.ops = case.ops[:2 if private else 1], []
        case.sweep(least, *ops, fresh=True)


def busy_repo(case):
    """`packed-refs`・loose・入れ子のフォルダを持つ repo。"""
    case.make_repo()
    for name in ('p1', 'p2'): case.run_git('branch', name)
    case.run_git('pack-refs', '--all')
    for name in ('a/b/c', 'a/d', 'z'): case.run_git('branch', name)
    case.run_git('symbolic-ref', 'refs/heads/s', 'refs/heads/z')


def with_alternates(case):
    case.make_repo()
    store(case, 'one', b'../two\n\n../three\n')
    store(case, 'two')
    store(case, 'three')
    (case.repo / '.git/objects/info/alternates').write_text('../../../one\n')


expiring('state-files', 150, busy_repo, private=False)
expiring('state-linked', 250, lambda case: case.linked(), private=False)
expiring('private-files', 600, busy_repo)
expiring('private-linked', 550, lambda case: case.linked())
expiring('private-alternates', 400, with_alternates)


def reading(label, least, prepare, **options):
    """専用の管理領域を作った後、`refs` と `head` の途中で、期限を 1 回ずつずらす条件。"""
    @condition('deadline', label)
    def build(case):
        prepare(case)
        case.clock = True
        git = case.repo / '.git'
        case.private(gd=git / 'worktrees/linked' if case.target != case.repo else git, common=git, **options)
        case.lose_git()
        case.sweep(least, 'refs')
        case.sweep(least, 'head')
        case.expect('ok', None, 'sweep', 'sweep')


reading('refs-files', 20, busy_repo)
reading('refs-linked', 10, lambda case: case.linked())
reading('refs-reftable', 60, lambda case: case.make_repo('--ref-format=reftable'), backend='reftable')
reading('refs-linked-reftable', 70, lambda case: case.linked('--ref-format=reftable'), backend='reftable')


@condition('deadline', 'oid-surrogate')
def _(case):
    case.make_repo()
    case.clock = True
    case.private()
    case.lose_git()
    case.sweep(2, {'op': 'oid', 'value': [0xd800], 'unborn': False})
    case.expect('ok', None, 'sweep')


@condition('deadline', 'stopped')
def _(case):
    # 本物の Git を起動するので、時計の回数は比べない。
    case.make_repo()
    case.take()
    case.bind()
    case.private(0)
    case.add('stop', 'refs', 'head')
    case.oid('main')
    case.git('status')
    case.add('origins', 'verify')
    case.private(number=1)
    case.bind()
    case.expect('ok', 'ok', None, *['interrupted'] * 8)


# ---------------------------------------------------------------- 流し方

def stop_group(process):
    """自分が作った群だけを止め、直接の子を回収する。"""
    try: support_proc.signal_group(process.pid, signal.SIGKILL, reap=process.poll)
    except ProcessLookupError: pass
    process.wait(timeout=30)


def group_ended(pgid, timeout=10):
    """駆動役が終わった後、その群に何も残らないか。孤児の回収は OS が行うので、短い間だけ待つ。"""
    deadline = time.monotonic() + timeout
    while True:
        gone, seen = support_proc.group_gone(pgid)
        if gone or time.monotonic() >= deadline: return gone, seen
        time.sleep(.01)


def execute(case, argv, side):
    """駆動役を 1 回流し、(終了値, 出力の終わりの部分, 残ったプロセス) を返す。環境は条件の物だけにする。"""
    output = case.dir / (side + '.output')
    leftover = []
    with open(output, 'wb') as handle:
        process = subprocess.Popen(argv, cwd=str(case.run_cwd or case.dir), env=case.env, start_new_session=True,
                                   umask=case.umask, stdin=subprocess.DEVNULL, stdout=handle, stderr=handle)
        try:
            try: process.wait(timeout=DRIVER_TIMEOUT)
            except subprocess.TimeoutExpired: leftover.append('時間切れ')
            if not leftover:
                gone, seen = group_ended(process.pid)
                if not gone: leftover.append('群 %d: %s' % (process.pid, seen))
        finally:
            if leftover or process.returncode is None: stop_group(process)
    return process.returncode, output.read_bytes().decode('utf-8', 'replace')[-3000:], leftover


def row_trees(case, raw):
    """期限の操作の行に、その回の一時フォルダの木の確認用の値を足し、全体の木を返す。"""
    tree = snapshot([case.temp], times=False)
    fresh = [op['fresh'] for op in case.ops if op['op'] == 'sweep']
    sweeps = [result for result in raw['ops'] if isinstance(result, list)]
    for each, rows in zip(fresh, sweeps):
        if not each:
            for row in rows: row['tree'] = None
            continue
        parts = {}
        for name in list(tree):
            pieces = name.split('/', 2)
            if len(pieces) > 1: parts.setdefault(pieces[1], {})['/'.join(pieces[2:])] = tree.pop(name)
        for row in rows:
            text = json.dumps(parts.pop(str(row['n'])), sort_keys=True)
            row['tree'] = hashlib.sha256(text.encode()).hexdigest()
        if parts: raise CheckError('行に無い回のフォルダがある: %s' % sorted(parts))
    return tree


def run_side(case, side, before):
    remove_tree(case.temp)
    case.temp.mkdir(mode=0o700)
    case.prepare_temp(case.temp)
    log = case.fake.with_name('git.log')
    # umask 0277 の条件でも書き足せて読めるよう、先に作っておく。
    log.write_bytes(b'')
    case.fake.with_name('git.plan').write_text(''.join(line + '\n' for line in [case.tools.git, *case.plan]))
    spec, report = case.dir / (side + '.case'), case.dir / (side + '.result')
    spec.write_text(json.dumps(case.spec(side)))
    report.write_bytes(b'')
    code, output, leftover = execute(case, case.tools.drivers[side] + [str(spec), str(report)], side)
    text = report.read_text()
    if not text: raise CheckError('%s の駆動役が結果を書かずに終わった(終了値 %s): %s' % (side, code, output))
    raw = json.loads(text)
    leftover += ['子 %d' % pid for pid in raw['pids'] if not support_proc.wait_absent(pid, timeout=10)]
    tree = row_trees(case, raw)
    os.chmod(case.temp, 0o700)
    for source, target in reversed(case.restore):
        if os.path.lexists(target): os.rename(target, source)
    touched = {os.path.relpath(path, case.dir) for path in case.touched}
    sparse = {os.path.relpath(path, case.dir) for path in case.sparse}
    value = normalize(raw, touched=case.touched)
    value.update(exit=code, output=output, leftover=leftover, tree=tree,
                 git=[git_line(line, case.added[side]) for line in log.read_bytes().splitlines()],
                 source=source_changes(before, snapshot([case.work, case.keep], times=True), touched=touched,
                                       sparse=sparse))
    # 旧版の後の木は、同じパスで次を流せるよう、別の名前へ変えておく。
    case.temp.rename(case.dir / ('temp.' + side))
    return value


def run_case(numbered):
    number, case = numbered
    started = time.monotonic()
    values = {}
    try:
        case.prepare(number)
        before = snapshot([case.work, case.keep], times=True)
        for side in ('plain', 'legacy', 'native') if case.group in PLAIN_GROUPS else ('legacy', 'native'):
            values[side] = run_side(case, side, before)
        problems = compare(case.rule, values['legacy'], values['native'], values.get('plain'))
        case.lengths = [len(rows) for rows in values['legacy']['ops'] if isinstance(rows, list)]
    except (CheckError, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        problems = ['流せなかった: %s: %s' % (type(error).__name__, error)]
    finally:
        if case.dir is not None: remove_tree(case.dir)
    return case, problems, time.monotonic() - started


def added_line(cases):
    """環境の比較から外した変数の、回数と値の種類の 1 行。"""
    parts = []
    for side, label in (('legacy', '旧版'), ('native', 'Rust')):
        values = [value for case in cases for value in case.added[side]]
        parts.append('%s %d 回(値 %s)' % (label, len(values), short(sorted(set(values))) if values else 'なし'))
    return 'R4D-3b で比較から外した %s: %s' % (ADDED[:-1], '・'.join(parts))


def run_selftest():
    """比較器の自己検査。1 件も流れないか、1 件でも落ちれば失敗。"""
    result = run_command([sys.executable, '-B', str(SELFTEST)], cwd=ROOT, timeout=300)
    text = result.stderr.decode('utf-8', 'replace')
    ran = re.search(r'^Ran ([0-9]+) tests? in ', text, re.MULTILINE)
    if result.returncode != 0 or not ran or int(ran[1]) == 0 or not re.search(r'^OK$', text, re.MULTILINE):
        raise CheckError('比較器の自己検査が通らない:\n' + text)
    print('R4D-3b の自己検査: %s 件合格' % ran[1], flush=True)


def run_all(native, only):
    started = time.monotonic()
    compiler = check_prerequisites()
    native = Path(native).resolve(strict=True)
    if only is None: run_selftest()
    # 本物の take は /tmp の下の保護領域を拒むので、実 HOME の下に作る。
    root = Path(tempfile.mkdtemp(prefix='r4d3b-', dir=os.path.realpath(Path.home())))
    mismatched, spent, counts = 0, dict.fromkeys(GROUPS, 0.0), {}
    try:
        tools = Tools(root, native, compiler)
        cases = [Case(tools, *entry) for entry in CASES]
        names = [case.name for case in cases]
        if len(set(names)) != len(names): raise CheckError('同じ名前の条件がある')
        skipped = [] if LINUX else [name for name in names if name in LINUX_ONLY]
        cases = [case for case in cases if case.name not in skipped]
        if only is not None: cases = [case for case in cases if case.name.startswith(only)]
        with ThreadPoolExecutor(WORKERS) as pool:
            for case, problems, seconds in pool.map(run_case, enumerate(cases)):
                counts[case.group] = counts.get(case.group, 0) + 1
                spent[case.group] += seconds
                if problems:
                    mismatched += 1
                    print('不一致 %s:\n  %s' % (case.name, '\n  '.join(problems)), file=sys.stderr, flush=True)
                if only is not None: print('%s: %.1f 秒 %s' % (case.name, seconds, getattr(case, 'lengths', '')))
        for group in GROUPS:
            if group in counts:
                print('R4D-3b の組 %s: %d 件・のべ %.1f 秒' % (group, counts[group], spent[group]), flush=True)
        if not LINUX: print(added_line(cases), flush=True)
        shortage = check_counts(counts, skipped, LINUX) if only is None else []
        for problem in shortage: print(problem, file=sys.stderr, flush=True)
    finally:
        remove_tree(root)
    seconds = time.monotonic() - started
    if only is not None:
        print('R4D-3b の一部だけを流した: %d 件・不一致 %d 件・%.1f 秒' % (len(cases), mismatched, seconds))
        return 0 if cases and not mismatched else 1
    print('R4D-3b の比較: 入力 %d 件・不一致 %d 件・%.1f 秒' % (len(cases), mismatched, seconds), flush=True)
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
