#!/usr/bin/env python3
"""R4L: 旧 `loop-startup.py`(本家 CPython 3.10.11)と Rust の `loop_startup_contract` を、同じ物理の入力で比べる。

    python3.10 -B native/ci/check_loop_startup.py --fixture <loop_startup_contract の絶対パス> [--only E,G,K] [--no-selftest]
    python3.10 -B native/ci/check_loop_startup.py --write-mac-list      # Mac で飛ばす事例の固定の一覧(mac-unsupported.json)を作り直す(保守用)

事例 A〜L(Issue #547 の「テスト計画」)を、旧版の後に Rust 版の順で流し、終了コード・標準出力・標準エラー・保存ファイル(バイト列と mode)・
入力の無変更を比べる。Linux では strace と inotify が必須(無ければ失敗)。Mac で確かめられない事例は、名前の集合の固定の一覧
(`loop_startup_fixtures/mac-unsupported.json`)で「未実施」と数え、成功に数えない。実際の未実施の集合が一覧とちょうど同じときだけ合格にする
(一覧の外の事例が飛ばされたときも、一覧の事例が流れたときも失敗)。Linux では未実施は 0 件が必須。
始めに、受け継いだ `RLIMIT_NOFILE` の soft の上限と fd 1 のパイプの `st_blksize` を記録して出す。fd を多く使う事例は要る数を持ち、
soft の上限がそれより小さいときだけ「fd の上限による未実施」として別に数える(成功に数えない。Linux では 0 件が必須)。
最後に事例の件数と「未実施」の件数を出す。
起動は `scripts/support_native.py` の `run_command` と、起動の入口(`loop_startup_launch.py`)だけで行う。このファイルは、プロセスを止める処理・
生死の確かめ・疑似端末を読む処理を持たない。旧版は、この比較器を動かした本家 CPython 3.10.11 で動かす。
旧スクリプトの `Stop` の文は、旧スクリプトの構文木から、囲む条件の枝(`or` の各項・`any`/`all` の各キー・`for` の各名前・`except` の各型)ごとに
機械的に抜き出し、枝ごとの事例の名前の表(`STOP_TABLE`)と突き合わせる。抜き出した枝の集合と表のキーが違うとき、表の事例が流れていないとき、
その事例の旧版の出力に文が出ないときは失敗にする。
"""
import argparse
import ast
import fcntl
import hashlib
import importlib.util
import io
import itertools
import json
import os
import re
import resource
import shutil
import stat
import sys
import sysconfig
import tempfile
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(HERE))
import support_native  # noqa: E402
import loop_startup_trace as trace  # noqa: E402
import loop_startup_probe as probe  # noqa: E402

LEGACY = ROOT / 'plugins/dev-workflow/skills/ship-task/scripts/loop-startup.py'
FIXTURES = HERE / 'loop_startup_fixtures'
LAUNCH = HERE / 'loop_startup_launch.py'
HOOKS = HERE / 'loop_startup_hooks.py'
LINUX = sys.platform.startswith('linux')
PYTHON = sys.executable
# `PYTHONDONTWRITEBYTECODE`: 旧版に `.pyc` を書かせない。CI の Python は `.pyc` が古く、旧版が初めて読む部品の `.pyc` を書き直すので、
# 「1 回目の write」への故障の注入が、標準エラーでなくその write に当たる。古い `.pyc` は、比べる前に `warm_bytecode` で 1 回だけ作り直す。
BASE_ENV = {'LC_ALL': 'C.UTF-8', 'PATH': '/usr/bin:/bin:/usr/local/bin', 'PYTHONDONTWRITEBYTECODE': '1'}
LIB = sysconfig.get_paths()['stdlib']
# Mac で確かめられない事例(strace・inotify・`/dev/full`・疑似端末の先の `strace` を使う)の名前の接頭辞。固定の一覧を作るときだけ使う
# (`mac_rule_names`)。比較の中で飛ばすかどうかは、名前の集合の固定の一覧 `MAC_FIXED` だけで決める。
MAC_RULE_PREFIXES = ('L:', 'H:', 'I:full', 'I:strace', 'C:strace', 'K:strace', 'E:strace', 'I:書き出しの失敗', 'I:待たずに書くパイプ')
MAC_FIXED_FILE = FIXTURES / 'mac-unsupported.json'


class Mismatch(AssertionError):
    pass


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


GEN = load(FIXTURES / 'gen_scenarios.py', 'r4l_gen_scenarios')
ARGGEN = load(FIXTURES / 'gen_arg_cases.py', 'r4l_gen_arg_cases')


def load_mac_fixed(path=None):
    """Mac で飛ばしてよい事例の固定の一覧(名前の集合)。"""
    path = MAC_FIXED_FILE if path is None else Path(path)
    if not path.exists():
        return frozenset()
    return frozenset(json.loads(path.read_text(encoding='utf-8'))['cases'])


MAC_FIXED = load_mac_fixed()


# ---------------------------------------------------------------- 前提の確かめ

def requirements(version=None, euid=None, stdlib_dir=None):
    """比較器は Python 3.10 系・root 以外。旧版は本家 3.10.11 の標準ライブラリで動かす(SHA-256 を固定値で確かめる)。"""
    version = tuple(sys.version_info[:3]) if version is None else tuple(version)
    euid = os.geteuid() if euid is None else euid
    stdlib_dir = LIB if stdlib_dir is None else stdlib_dir
    if euid == 0:
        raise Mismatch('R4L の比較は root 以外で実行してください')
    if sys.implementation.name != 'cpython' or version != (3, 10, 11):
        raise Mismatch('R4L の比較は本家の CPython 3.10.11 で実行してください')
    expected = json.loads((FIXTURES / 'cpython-3.10.11-stdlib.json').read_text(encoding='utf-8'))['files']
    bad = []
    for name, digest in sorted(expected.items()):
        try:
            actual = hashlib.sha256((Path(stdlib_dir) / name).read_bytes()).hexdigest()
        except OSError:
            actual = None
        if actual != digest:
            bad.append(name)
    if bad:
        raise Mismatch('標準ライブラリが本家の 3.10.11 と違う: ' + ', '.join(bad))


def require_tools():
    if LINUX:
        if not shutil.which('strace'):
            raise Mismatch('Linux の比較には strace が必要です')
        try:
            import ctypes
            ctypes.CDLL(None).inotify_init1
        except (OSError, AttributeError):
            raise Mismatch('Linux の比較には inotify が必要です') from None


# 旧版が読む標準ライブラリ: 旧スクリプトの import・`argparse` が本体の中で読む物・`json` が保存ファイルの文字コードを決めて読む物。
WARM_MODULES = ('argparse', 'errno', 'fcntl', 'hashlib', 'json', 'os', 'stat', 'sys', 'time', 'gettext', 'locale', 'shutil', 'textwrap', 'traceback',
                'encodings.ascii', 'encodings.latin_1', 'encodings.utf_8', 'encodings.utf_8_sig', 'encodings.utf_16', 'encodings.utf_16_le',
                'encodings.utf_16_be', 'encodings.utf_32', 'encodings.utf_32_le', 'encodings.utf_32_be')


def warm_bytecode(env=None):
    """比べる前に 1 回だけ、旧版が読む部品を、`.pyc` を書ける形で読み込む。`.pyc` が古いままだと、起動のたびにソースを解析し直して遅くなり、
    読み込みの間の系呼出しも増える。書けない置き場では Python が黙って書かずに続ける。`.pyc` が古いままでも、比較の結果は変わらないので、問題にしない。"""
    env = {key: value for key, value in dict(BASE_ENV, **(env or {})).items() if key != 'PYTHONDONTWRITEBYTECODE'}
    result = support_native.run_command([PYTHON, '-c', 'import ' + ', '.join(WARM_MODULES)], cwd='/', env=env, timeout=120)
    if result.timed_out or result.returncode != 0:
        raise Mismatch('旧版が読む標準ライブラリを読み込めない: ' + short(result.stderr))


REFERENCE_GLIBC = '2.39'


def glibc_version():
    """この機械の glibc の版(`2.39` の形)。glibc でなければ空。"""
    try:
        return (os.confstr('CS_GNU_LIBC_VERSION') or '').replace('glibc', '').strip()
    except (AttributeError, OSError, ValueError):
        return ''


def glibc_problem(version=None):
    """C の stdio の書き方が glibc の版で変わる事例の前提。基準(CI の Ubuntu 24.04)と違う機械では、理由つきの不合格にする(飛ばさない)。"""
    version = glibc_version() if version is None else version
    if version == REFERENCE_GLIBC:
        return None
    return '基準の glibc %s でない(この機械は %s)。`fprintf` の write の区切りが版で変わるので、Ubuntu 24.04 の容器で流す' % (REFERENCE_GLIBC, version or '不明')


# ---------------------------------------------------------------- Stop の文の抜き出し

def stop_branches(source=None):
    """旧スクリプトの `raise Stop("…")` を、囲む条件の枝ごとに、機械的に抜き出す。戻りは {'LS:<行> <枝>': 文(定数でなければ None)}。
    枝の出どころは、最も内側の `if` の条件の各項・定数の並びを回る `for` の各名前・`except` の各型。複数の枝を持つ出どころが複数あれば、その組。
    枝を持つ出どころが無ければ、枝は 'one' の 1 つ。(出どころの数え方は、計装 `loop_startup_probe.py` と同じ関数を使う。)"""
    text = source if source is not None else LEGACY.read_text(encoding='utf-8')
    tree = ast.parse(text)
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    found = {}
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call) and getattr(node.exc.func, 'id', '') == 'Stop'):
            continue
        labels = ['']
        for _kind, options, _owner in probe.branch_sources(node, parents, text):
            if len(options) > 1:
                labels = [(a + ' & ' + b if a else b) for a in labels for b in options]
        argument = node.exc.args[0]
        reason = argument.value if isinstance(argument, ast.Constant) else None
        for label in labels:
            found['LS:%d %s' % (node.lineno, label or 'one')] = reason
    return found


# 旧スクリプトの `Stop` の枝 → その枝を通す事例の名前(流す事例の一覧 `plan` の名前)。届かない枝は、事例の代わりに理由の文字列を書く。
STOP_TABLE = {
    'LS:46 self.count > MAX_COMPONENTS': ['D:刻み: 513 回目で止まる'],
    'LS:46 time.monotonic() > self.deadline': ['E:clock 期限を越えた'],
    'LS:68 one': ['G:swap 親をリンクへ差し替え'],
    'LS:72 one': ['G:swap 親フォルダを検査中に差し替え'],
    'LS:88 not stat.S_ISREG(before.st_mode)': ['C:Stop: .git がリンク'],
    'LS:88 before.st_size > MAX_POINTER': ['C:.git のファイル: 65537 バイト'],
    'LS:92 one': ['G:swap .git のファイルを書き換え'],
    'LS:101 len(chunks) != before.st_size': ['G:swap 管理先のファイルを読む前に縮める'],
    'LS:101 version(before) != version(os.fstat(fd))': ['G:swap 管理先のファイルを読んだ後に同じ長さで書き換え'],
    'LS:116 before is None': ['G:swap commondir を後から作る'],
    'LS:116 after is None': ['G:swap last-verified.json を後から消す'],
    'LS:116 (version if exact else identity)(before) != (version if exact else ide': ['G:swap last-verified.json を後から書き換え'],
    'LS:122 one': ['C:.git のファイル: 接頭が違う'],
    'LS:126 not raw': ['C:.git のファイル: 空'],
    'LS:126 b"\\0" in raw': ['C:.git のファイル: NUL'],
    'LS:126 b"\\n" in raw': ['C:.git のファイル: 途中に LF'],
    'LS:126 b"\\r" in raw': ['C:.git のファイル: CR'],
    'LS:145 one': ['B:状態の置き場: lock がフォルダ'],
    'LS:149 one': ['G:swap lock を書き換え'],
    'LS:174 except:ValueError': ['F:保存ファイル: 空'],
    'LS:174 except:UnicodeError': ['F:保存ファイル: 壊れた UTF-8'],
    'LS:174 except:RecursionError': ['D:保存ファイル: 入れ子 993'],
    'LS:177 not isinstance(held, dict)': ['F:保存ファイル: 配列'],
    'LS:177 held.get("schema") != 2': ['F:保存済み: schema が true は不正'],
    'LS:177 any:input': ['F:保存済み: input が数'],
    'LS:177 any:top': ['F:保存済み: top が数'],
    'LS:177 any:repo_admin': ['F:保存済み: repo_admin が数'],
    'LS:177 any:common': ['F:保存済み: common が数'],
    'LS:179 one': ['F:保存済み: management が無い'],
    'LS:192 name not in held["management"]': ['F:保存済み: 管理入口のキーが欠けた'],
    'LS:192 held["management"][name] != value': ['F:保存済みと違う: 管理入口'],
    'LS:207 held["input"] != input_path': ['F:保存済みと違う: 入力'],
    'LS:207 held["top"] != top': ['F:保存済みと違う: 起動先'],
    # `all` の各キー: どの名前が欠けても bare にならない(下の `LS:221` に、欠けた事例を置く)。bare になる事例は、3 つとも持つ。
    'LS:214 all:HEAD': ['C:Stop: bare'],
    'LS:214 all:objects': ['C:Stop: bare'],
    'LS:214 all:refs': ['C:Stop: bare'],
    'LS:219 one': ['C:Stop: not-toplevel'],
    'LS:221 one': ['C:Stop: not-git', 'C:Stop: bare でない(HEAD が無い)', 'C:Stop: bare でない(objects が無い)', 'C:Stop: bare でない(refs が無い)'],
    'LS:227 one': ['F:保存済みと違う: 管理先'],
    'LS:234 one': ['F:保存済みと違う: 共有管理先'],
    'LS:242 one': ['F:保存済み: state_root の余分なキー', 'F:保存済み: state_root が欠けた'],
    'LS:251 for:lock': ['G:swap lock を 2 回目の stat の前にフォルダへ'],
    'LS:251 for:last-verified.json': ['B:状態の置き場: last-verified.json がリンク'],
    'LS:256 for:meta': ['B:状態の置き場: inflight に base.json だけ'],
    'LS:256 for:base.json': ['B:状態の置き場: inflight に meta だけ'],
    'LS:258 markers["inflight"] not in ("absent", "directory")': ['B:状態の置き場: inflight がファイル'],
    'LS:258 markers["stop_mark"] not in ("absent", "file")': ['B:状態の置き場: stop-mark がフォルダ'],
    'LS:273 one': ['B:bind: 期待が違う', 'B:bind: 期待が違う(top だけ)', 'B:bind: 期待が違う(repo_admin だけ)',
                   'B:bind: 期待が違う(common だけ)', 'B:bind: 期待が違う(management_sha256 だけ)'],
    # `written <= 0`: `os.write` は 0 以下を返さないので、通常は届かない。strace の `retval=0` の注入で与える。
    'LS:290 one': ['C:strace 保存の write が 0'],
    'LS:316 one': ['B:bind: 期待が足りない'],
    'LS:321 one': ['B:状態の置き場: --reject-inflight', 'B:状態の置き場: bind と --reject-inflight'],
}


# 事例の名前 → その事例が旧版で届くべき枝(`STOP_TABLE` の逆引き)。旧版の計装(`loop_startup_probe.py`)で、届いた枝と突き合わせる。
STOP_REACH = {}
for _key, _cases in STOP_TABLE.items():
    if isinstance(_cases, list):
        for _case in _cases:
            STOP_REACH.setdefault(_case, set()).add(_key)


def check_stop_table(counter, names, table=None, source=None):
    """旧スクリプトの `Stop` の枝の集合と表のキーが一致し、表の事例が計画にあり、流れ、旧版の出力にその文が出ること。違うものの一覧を返す。"""
    table = STOP_TABLE if table is None else table
    branches = stop_branches(source)
    problems = []
    for key in sorted(set(branches) - set(table)):
        problems.append('表に無い枝: %s' % key)
    for key in sorted(set(table) - set(branches)):
        problems.append('旧スクリプトに無い枝(表のキー): %s' % key)
    for key, cases in sorted(table.items()):
        reason = branches.get(key)
        if reason is None:
            if key in branches:
                problems.append('文を抜き出せない枝: %s' % key)
            continue
        if isinstance(cases, str):
            continue  # 届かない枝: 理由の文字列
        plain = re.sub(r'^(bare|not-toplevel|not-git): ', '', reason)
        for case in cases:
            if case not in names:
                problems.append('%s: 表の事例が計画に無い: %s' % (key, case))
            elif case in counter.skipped or case in counter.fd_skipped:
                continue  # Mac などの未実施の事例(未実施の集合は、固定の一覧との一致で別に確かめる。Linux では未実施は 0 件が必須)
            elif case not in counter.ran:
                problems.append('%s: 表の事例が流れていない: %s' % (key, case))
            elif plain not in counter.outputs.get(case, ''):
                problems.append('%s: 表の事例の旧版の出力に文が出ていない: %s' % (key, case))
    return problems


# ---------------------------------------------------------------- 起動

# 起動の入口(`loop_startup_launch.py`)が、アドレスの乱数化を止められなかったときに出す文の始まり。
NO_RANDOMIZE_FAILED = 'アドレスの乱数化を止められない'.encode()


class Runner:
    def __init__(self, fixture, copy_path=None):
        self.fixture = str(fixture)
        self.copy_path = copy_path
        self.work = Path(tempfile.mkdtemp(prefix='r4l-run-'))
        # 流した順の番号(作業用のファイルの名前に使う)。複数のスレッドから呼んでも、同じ番号を 2 度渡さない。
        self.numbers = itertools.count(1)

    def close(self):
        shutil.rmtree(self.work, ignore_errors=True)

    def spec_file(self, spec):
        path = self.work / ('spec%d.json' % next(self.numbers))
        path.write_text(json.dumps(spec), encoding='utf-8')
        return path

    def launch(self, spec, timeout=120):
        path = self.spec_file(spec)
        return support_native.run_command([PYTHON, '-I', '-B', str(LAUNCH), str(path)], cwd=str(self.work),
                                          env=dict(BASE_ENV), timeout=timeout)

    def run(self, who, case, root, strace_args=None):
        """`who` は 'old' か 'new'。結果は (終了コード, 標準出力, 標準エラー, 記録の行, 差し込みの記録)。
        差し込みの記録は、差し込みを渡した事例だけ `<時計を読んだ回数> <効果を行った規則の数>` の文字列。"""
        number = next(self.numbers)
        argv = [a.replace('{ROOT}', root) if isinstance(a, str) else a for a in case['argv']]
        env = dict(BASE_ENV)
        env.update(case.get('env') or {})
        cwd = os.path.join(root, case['cwd']) if case.get('cwd') is not None else root
        hooks = case.get('hooks')
        if callable(hooks):
            hooks = hooks(root)
        log = None
        if hooks is not None:
            hooks = dict(hooks)
            log = self.work / ('clock-%s-%d.txt' % (who, number))
            hooks['clock_log_hex'] = os.fsencode(str(log)).hex()
            if case.get('probe_path'):
                # 到達の確かめ(旧版だけ。計装したコピーで動かす)。
                hooks['probe_log_hex'] = os.fsencode(str(case['probe_path'])).hex()
                hooks['probe_unlimited'] = bool(case.get('probe_unlimited'))
            hooks_path = self.work / ('hooks-%s-%d.json' % (who, number))
            hooks_path.write_text(json.dumps(hooks), encoding='utf-8')
        if case.get('padding'):
            # 回数をずらすだけの差し込み(Rust だけ。差し込みの無い起動と同じ層で動く)。
            env['DEV_WORKFLOW_R4L_TEST_PADDING'] = '%s:%d' % (case['padding'], PADDING)
        if who == 'old':
            target = [PYTHON, str(HOOKS), str(LEGACY), str(hooks_path)] if hooks is not None else [PYTHON, str(LEGACY)]
        else:
            target = [self.fixture]
            if hooks is not None:
                env['DEV_WORKFLOW_R4L_TEST_HOOKS'] = str(hooks_path)
        spec = {'argv': target + argv, 'env': env, 'cwd': cwd, 'stdin': case.get('stdin', 'null'),
                'stdout': case.get('stdout', 'pipe').replace('{ROOT}', root), 'stderr': case.get('stderr', 'pipe').replace('{ROOT}', root),
                'fsize': case.get('fsize'),
                'umask': case.get('umask'), 'sigint_ignore': case.get('sigint_ignore', False), 'sigpipe_ignore': case.get('sigpipe_ignore', False),
                'sigint_blocked': case.get('sigint_blocked', False), 'sigint_pending': case.get('sigint_pending', False),
                'no_randomize': case.get('no_randomize', False),
                'strace': None}
        record = None
        if strace_args is not None:
            record = self.work / ('trace-%s-%d.txt' % (who, number))
            spec['strace'] = ['/usr/bin/strace', '-f', '-y', '-s', '4096', '-o', str(record)] + strace_args
        result = self.launch(spec, case.get('timeout', 120))
        if result.timed_out:
            raise Mismatch('%s: 時間切れ(%s)' % (case['name'], who))
        if spec['no_randomize'] and NO_RANDOMIZE_FAILED in result.stderr:
            raise Mismatch('%s: %s' % (case['name'], result.stderr.decode('utf-8', 'replace').strip()))
        lines = trace_lines(record) if record and record.exists() else None
        out, err = result.stdout, result.stderr
        if who == 'old' or self.copy_path:
            err = fix_names(err, str(LEGACY) if who == 'old' else self.copy_path)
        err = re.sub(rb'Current thread 0x[0-9a-f]+', b'Current thread 0xTHREAD', err)
        clock = log.read_text().strip() if log is not None and log.exists() else None
        return result.returncode, out, err, lines, clock

    def probe(self, case, root, unlimited=False):
        """旧版を計装したコピーで 1 回動かし、到達の記録(`ticks`・`stops`・`maxfd`)を返す。比べる対象の流しではない。
        差し込みの規則を持つ事例では、木が変わるので、呼ぶ側が木を作り直す。"""
        path = self.work / ('probe-%d.json' % next(self.numbers))
        run_case = dict(case, probe_path=str(path), probe_unlimited=unlimited)
        if run_case.get('hooks') is None:
            run_case['hooks'] = {}
        result = self.run('old', run_case, root)
        if not path.exists():
            raise Mismatch('%s: 到達の記録が出ない(%s)' % (case['name'], short(result[2], 200)))
        return json.loads(path.read_text(encoding='utf-8'))


def fix_names(data, script):
    data = data.replace(LIB.encode(), b'<CPython3.10>').replace(script.encode(), b'loop-startup.py')
    return data


# ---------------------------------------------------------------- 木と入力の無変更

def tree_state(root):
    """木の全体の記録。ファイルは lstat の値(dev・ino・mode・size・mtime_ns・ctime_ns)と内容の SHA-256、フォルダは同一性だけ。"""
    state = {}
    for path, _name, info in GEN.tree_entries(root):
        if stat.S_ISDIR(info.st_mode):
            state[path] = ('dir', info.st_dev, info.st_ino, info.st_mode)
        else:
            digest = None
            if stat.S_ISREG(info.st_mode):
                with GEN.open_path(path, 'rb') as handle:
                    digest = hashlib.sha256(handle.read()).hexdigest()
            state[path] = ('file', info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns,
                           info.st_ctime_ns, digest)
    return state


def created_files(before, after):
    """実行が作ったファイル: パスの辞書(mode と内容)。"""
    made = {}
    for path, value in after.items():
        if path not in before and value[0] == 'file':
            with GEN.open_path(path, 'rb') as handle:
                made[path] = (stat.S_IMODE(value[3]), handle.read())
    return made


def remove_created(before, after):
    for path in sorted((p for p in after if p not in before), reverse=True):
        GEN.remove_path(path)


def trace_lines(record):
    """strace の記録の行。2 行に分かれた系呼出しは、どちらの行も `parse_line` が読まずに抜けるので、読むときに必ず 1 行へ戻す(#614)。"""
    return trace.join_unfinished(record.read_text(encoding='utf-8', errors='replace').splitlines())


def normalize_trace(lines, root, sized=True):
    return trace.units(lines, root, sized)


# ---------------------------------------------------------------- 事例

SEEN = []
MATCH = []


def wanted(name):
    """`--match` の部分文字列のどれかを含む事例だけを流す(自己検査が、壊れたコピーの検査を速くするため)。"""
    return not MATCH or any(part in name for part in MATCH)


class Counter:
    def __init__(self):
        self.ok = 0
        self.skipped = []
        self.fd_skipped = []
        self.failed = []
        self.by_letter = {}
        self.ran = set()
        self.outputs = {}
        self.sweep_positions = 0
        # 書き込みの故障の事例で、旧版の狙った write に注入が当たった数(注入の組の数)。
        self.write_positions = 0
        # `SIGINT` を設計の外まで重ねた組のうち、終わり方が旧新で違うもの(1 行ずつ。合否には使わない)。
        self.stacked_differences = []
        # 読み込みの間の `SIGINT` 1 回の、注入した位置の数(旧版・Rust)と、決めた例外に当たった位置(1 行ずつ。一致とは別に必ず出す)。
        self.load_positions = [0, 0]
        self.load_exceptions = []
        # 溜めた後の位置(標準出力は全部)の数。旧版・Rust。
        self.load_after_output = [0, 0]
        # 出力の前後の SIGINT の位置(区間ごとの、旧版・Rust)と、除いた系呼出し(本体のスレッドが信号を止めた後と `exit_group`)の数(旧版・Rust)。
        self.edge_positions = {'前': [0, 0], '後': [0, 0], '既定': [0, 0]}
        self.edge_excluded = [0, 0]
        # 回数をずらす差し込みで流した位置の数(読み込みの間と、出力の前後)。
        self.shifted = 0

    def add(self, letter, ok, name, detail='', output=None):
        self.by_letter[letter] = self.by_letter.get(letter, 0) + 1
        self.ran.add(name)
        if output is not None:
            self.outputs[name] = output
        if ok:
            self.ok += 1
        else:
            self.failed.append((name, detail))


def qualified(letter, name):
    """事例の名前は、文字と `:` で始める。"""
    return name if name.startswith(letter + ':') else '%s:%s' % (letter, name)


def mac_skip(name):
    """Mac で飛ばす事例か。固定の一覧(名前の集合)に入っている事例だけ。接頭辞では決めない。"""
    return (not LINUX) and name in MAC_FIXED


def mac_rule_names(names):
    """固定の一覧を作るときの規則(名前の接頭辞)を、計画の名前に当てた集合。固定の一覧が、これと食い違えば失敗にする(自己検査)。"""
    return {name for name in names if name.startswith(MAC_RULE_PREFIXES)}


def write_fd_need(runner, path=None):
    """fd を多く使う事例(入れ子の木・刻みの境目)の、要る fd の数(旧版の計装で測った、開いた fd の最大の番号 + 1)の固定値を作り直す(保守用)。
    基本の数(`FD_BASE`)を超える事例だけを書く。"""
    measured = {}
    for item in plan():
        case, name = item['case'], item['name']
        if item['kind'] not in ('cmp', 'units') or not (case.get('boundary') or any(op and op[0] == 'nest' for op in case.get('ops', []))):
            continue
        root = os.path.realpath(tempfile.mkdtemp(prefix='r4l-cmp-', dir='/tmp'))
        try:
            def build_run(argv):
                code, out, err, _, _ = runner.run('old', {'name': 'build', 'argv': argv}, root)
                return code, out.decode('utf-8', 'surrogateescape'), err
            ops, _sid = state_ops(root, case.get('ops', []))
            locks = GEN.build(root, ops, build_run)
            run_case = dict(case, argv=GEN.argv_of(root, case['argv'], build_run))
            if case.get('hooks_after_resolve') is not None:
                counted = runner.probe(dict(run_case, hooks={}), root)
                run_case = dict(run_case, hooks=case['hooks_after_resolve'](root, sum(1 for site in counted['ticks'] if 'resolve:' in site)))
            measured[name] = runner.probe(run_case, root, unlimited=bool(case.get('boundary')))['maxfd'] + 1
            for fd in locks or []:
                os.close(fd)
        finally:
            shutil.rmtree(root, ignore_errors=True)
    cases = {name: need for name, need in sorted(measured.items()) if need > FD_BASE}
    target = FD_NEED_FILE if path is None else Path(path)
    target.write_text(json.dumps({'cases': cases}, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    return cases


def write_mac_list(path=None):
    names = [item['name'] for item in plan()]
    cases = sorted(mac_rule_names(names))
    target = MAC_FIXED_FILE if path is None else Path(path)
    target.write_text(json.dumps({'cases': cases}, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    return cases


# 受け継いだ `RLIMIT_NOFILE` の soft の上限(`main` が始めに記録する)。None は未記録(自己検査が直接呼ぶとき)。
FD_SOFT = [None]
# fd を多く使う事例の要る数(旧版の観察の、開いた fd の最大の番号 + 1)。事例ごとの固定値(`fd-need.json`。`--write-fd-need` で作り直す保守用)。
# 開いたままの fd は、`--repo` と `--state-base` の各要素に 1 本ずつで、`--bind` は 2 つ目の観察でもう 1 周する。
# 固定値の無い事例は基本の数(`FD_BASE`)。入れ子の木を持つ事例は、旧版の計装で測った値が固定値と同じことを、流すたびに確かめる(`probe_problems`)。
FD_BASE = 64
FD_NEED_FILE = FIXTURES / 'fd-need.json'
MEASURE = [None]   # `--write-fd-need` のとき、{事例の名前: 測った値} の辞書


def load_fd_need(path=None):
    path = FD_NEED_FILE if path is None else Path(path)
    if not path.exists():
        return {}
    return dict(json.loads(path.read_text(encoding='utf-8'))['cases'])


FD_NEED = load_fd_need()


def fd_need(name):
    """事例が要る fd の数(固定値。無ければ基本の数)。"""
    return FD_NEED.get(name, FD_BASE)


def fd_skip(name, case, counter):
    """記録した soft の上限が、事例の要る数より小さいときだけ、「fd の上限による未実施」と数える(成功に数えない)。"""
    soft = FD_SOFT[0]
    if soft is not None and soft < fd_need(name):
        counter.fd_skipped.append(name)
        return True
    return False


def short(data, limit=1500):
    return data[:limit].decode('utf-8', 'replace') if isinstance(data, bytes) else repr(data)[:limit]


TRUNCATED_OBSERVATION = re.compile(rb'("(?:dotgit|admin|commondir|common|identity)": )\[[^\]]*(?:\]|$)')


def mask_truncated(data):
    """JSON として読めない出力(途中で切れた保存ファイルなど)で伏せる所。キーの位置で決める: `dotgit`・`admin`・`commondir`・`common`・`identity` の後の
    数の並び(`[` から `]` まで。切れていれば終わりまで)。切れが数の並びの途中でも伏せる。`common` は文字列のこともあるので、`[` が続くときだけ。
    戻りは (伏せた後のバイト列, 伏せた所の数)。"""
    return TRUNCATED_OBSERVATION.subn(rb'\1[<obs>]', data)


def mask_rebuilt(data):
    """作り直した木の出力で伏せる所。キーで決める: `management`(管理入口の観察値)・`management_sha256`(それから作る値)・
    `state_root.identity`(状態の置き場の観察値)の中身だけ。i-node と時刻の数の並びと、そこから作る値が、作り直しで変わる物だから。
    パスから作る値(`binding_path` の 64 桁・`state_id`)や、ほかのキーは伏せずに比べる。
    JSON として読めない出力は、そのまま返す(伏せた所は 0)。戻りは (伏せた後のバイト列, 伏せた所の数)。"""
    try:
        value = json.loads(data.decode('utf-8', 'surrogateescape'))
    except (ValueError, UnicodeError):
        return mask_truncated(data)
    if not isinstance(value, dict):
        return data, 0
    count = 0
    if isinstance(value.get('management'), dict):
        for key, item in value['management'].items():
            if item is not None:
                value['management'][key] = '<観察値>'
                count += 1
    if 'management_sha256' in value:
        value['management_sha256'] = '<観察値から作る値>'
        count += 1
    root = value.get('state_root')
    if isinstance(root, dict) and root.get('identity') is not None:
        root['identity'] = '<観察値>'
        count += 1
    return (json.dumps(value, ensure_ascii=True) + '\n').encode('utf-8'), count


def tree_shape(root):
    """木の形(i-node と時刻を除く): 相対パス → 種類・mode・内容の SHA-256(保存ファイルは、観察値を伏せた内容)・リンクの向き先。"""
    shape = {}
    for path, name, info in GEN.tree_entries(root):
        rel = os.path.relpath(path, root)
        if stat.S_ISDIR(info.st_mode):
            shape[rel] = ('dir', stat.S_IMODE(info.st_mode))
        elif stat.S_ISLNK(info.st_mode):
            shape[rel] = ('link', GEN.read_link(path))
        elif stat.S_ISREG(info.st_mode):
            with GEN.open_path(path, 'rb') as handle:
                data = handle.read()
            if name.startswith('.repo-bind-'):
                data = mask_rebuilt(data)[0]
            shape[rel] = ('file', stat.S_IMODE(info.st_mode), hashlib.sha256(data).hexdigest())
        else:
            shape[rel] = ('other', stat.S_IFMT(info.st_mode))
    return shape


def shape_differences(old, new):
    problems = []
    for key in sorted(set(old) | set(new)):
        if old.get(key) != new.get(key):
            problems.append('%s 旧 %s / 新 %s' % (key, old.get(key), new.get(key)))
    return problems


def needs_probe(name, case):
    """到達の確かめ(旧版の計装)を行う事例: 刻みの境目・`Stop` の枝の表の事例・fd を多く使う事例(入れ子の木)。"""
    return bool(case.get('boundary')) or name in STOP_REACH or name in FD_NEED \
        or any(op and op[0] == 'nest' for op in case.get('ops', []))


GENERAL_SENTENCE = '管理パスを安全に確認できない'.encode()


def probe_problems(name, case, result, old):
    """旧版の計装の記録を、固定値(`STOP_TABLE` の枝・`FD_NEED`・刻みの境目)と突き合わせる。"""
    if MEASURE[0] is not None:
        MEASURE[0][name] = result['maxfd'] + 1
        return []
    problems = []
    reach = STOP_REACH.get(name)
    if reach:
        reached = {label for stop in result['stops'] for label in stop['labels']}
        for key in sorted(reach - reached):
            problems.append('旧版が Stop の枝に届かない: %s(届いた枝 %s)' % (key, sorted(reached)))
    need = result['maxfd'] + 1
    fixed = FD_NEED.get(name)
    if fixed is not None and fixed != need:
        problems.append('旧版が開いた fd の最大の番号 + 1 が固定値と違う: 測った %d / 固定値 %d' % (need, fixed))
    if fixed is None and need > FD_BASE:
        problems.append('fd を多く使うのに固定値(FD_NEED)が無い: 測った %d > %d' % (need, FD_BASE))
    if (fixed or 0) > FD_BASE and GENERAL_SENTENCE in old[2] and not case.get('general_ok'):
        problems.append('fd を多く使う事例の旧版の結果が、一般の文(EMFILE の疑い): ' + short(old[2], 200))
    boundary = case.get('boundary')
    if boundary:
        ticks = result['ticks']
        if boundary.get('phase') == 'bind':
            ticks = [site for site in ticks if 'resolve:' not in site]
        at = lambda index: ticks[index] if index < len(ticks) else None
        if (at(511), at(512)) != (boundary['s511'], boundary['s512']):
            problems.append('刻みの 512 回目・513 回目の場所が固定値と違う: 測った (%s, %s) / 固定値 (%s, %s)' % (at(511), at(512), boundary['s511'], boundary['s512']))
        if len(ticks) != boundary['total']:
            problems.append('刻みの総数が固定値と違う: 測った %d / 固定値 %d' % (len(ticks), boundary['total']))
    return problems


def fault_hits(lines):
    """`write` への故障の注入が当たった行。"""
    return [line for index, line in enumerate(lines or [])
            if (trace.parse_line(line) or [''])[0] == 'write' and trace.injected_line(lines[index:index + 2]) == 0]


def fail_aim_problems(who, lines):
    """`write` への故障の注入が、標準出力か標準エラーの write に当たったこと。ほかのファイル(`.pyc` など)に当たると、狙った書き出しの失敗を確かめていない。"""
    wrong = [line for line in fault_hits(lines) if trace.split_args(trace.parse_line(line)[1])[0].split('<')[0] not in ('1', '2')]
    return ['注入が標準出力・標準エラーでない write に当たった(%s): %s' % (who, line[:200]) for line in wrong]


# 旧版の write が 1 回だけなので、2 回目の write への故障が起きない事例。
FAULT_NEVER_HITS = ('書き出しの失敗: 引数 -h --bad の 2 回目', '書き出しの失敗: 引数 -h --bad の 2 回目(PYTHONUNBUFFERED=1)')


def fault_count_problems(name, old, new):
    """故障が当たった回数が旧新で同じで、当たらないと決まった事例のほかでは 1 回以上当たったこと。"""
    hits = len(fault_hits(old)), len(fault_hits(new))
    problems = [] if hits[0] == hits[1] else ['故障が当たった回数 旧 %d / 新 %d' % hits]
    if 0 in hits and name not in FAULT_NEVER_HITS:
        problems.append('故障が 1 回も当たらなかった(旧 %d・新 %d)' % hits)
    return problems


def fired_count(log):
    """差し込みの記録 `<時計を読んだ回数> <効果を行った規則の数>` の、規則の数。"""
    try:
        return int(log.split()[1])
    except (AttributeError, IndexError, ValueError):
        return 0


TREE_EFFECTS = ('rename', 'remove', 'mkfifo', 'mkdir', 'write_file', 'symlink')


def compare_case(runner, case, counter, letter, strace_units=False, expect_equal_clock=True):
    """木を作り、旧版 → Rust の順に流して比べる。"""
    name = qualified(letter, case['name'])
    if not wanted(name):
        return
    if mac_skip(name):
        counter.skipped.append(name)
        return
    if fd_skip(name, case, counter):
        return
    root = os.path.realpath(tempfile.mkdtemp(prefix='r4l-cmp-', dir='/tmp'))
    locks = []
    try:
        def build_run(argv):
            c = {'name': 'build', 'argv': argv}
            code, out, err, _, _ = runner.run('old', c, root)
            return code, out.decode('utf-8', 'surrogateescape'), err
        ops, _sid = state_ops(root, case.get('ops', []))
        locks = GEN.build(root, ops, build_run)
        argv = GEN.argv_of(root, case['argv'], build_run)
        run_case = dict(case, argv=argv)
        before = tree_state(root)
        strace_args = ['-e', 'trace=%file,read,write,fsync,close,flock,readlink,execve,fstat,newfstatat,statx'] \
            if strace_units else case.get('strace')
        # 時計の台本や差し替えの規則を、resolve の刻みの数(旧版の計装で数える。連鎖に `resolve:` を含む刻み)に合わせて作る事例。
        if case.get('hooks_after_resolve') is not None:
            counted = runner.probe(dict(run_case, hooks={}), root)
            remove_created(before, tree_state(root))
            run_case = dict(run_case, hooks=case['hooks_after_resolve'](root, sum(1 for site in counted['ticks'] if 'resolve:' in site)))

        # 木を変える効果(rename・remove・mkfifo・mkdir・write_file・symlink)を持つ規則(事例 G など)だけ、旧版の後に木を作り直す。
        # `partial` だけの規則や時計だけの差し込みは木を変えないので、作り直さず、数を伏せずに比べる(作り直すと、切れた保存ファイルの i-node の数が違う)。
        hooks_now = run_case.get('hooks')
        has_rules = callable(hooks_now) or bool((hooks_now or {}).get('rules'))
        rebuild = callable(hooks_now) or any(effect['kind'] in TREE_EFFECTS for rule in (hooks_now or {}).get('rules', []) for effect in rule['effects'])

        def rebuild_tree():
            nonlocal locks, run_case
            for fd in locks or []:
                os.close(fd)
            clear_tree(root)
            locks = GEN.build(root, ops, build_run)
            # 作り直した木は、i-node と時刻が違う。`--expect-*` の値(管理入口の観察値の SHA-256 など)も、作り直した木から取り直す。
            # 取り直さないと、i-node が偶然同じになるかどうかで結果が揺れる(`bind` が「起動先が変わった」で止まる)。
            run_case = dict(case, argv=GEN.argv_of(root, case['argv'], build_run), hooks=run_case.get('hooks'))
        problems = []
        probed = None
        if case.get('clock_after_resolve') is not None:
            # 時計の台本は、resolve の刻みの数(旧版の計装で数える。連鎖に `resolve:` を含む刻み。`bind` の 2 つ目の `Observation` の刻みは数えない)の後に続ける。
            counted = runner.probe(run_case, root)
            remove_created(before, tree_state(root))
            resolve_ticks = sum(1 for site in counted['ticks'] if 'resolve:' in site)
            run_case = dict(run_case, hooks={'clock': [0.0] + [1.0] * resolve_ticks + list(case['clock_after_resolve'])})
        if needs_probe(name, case):
            probed = runner.probe(run_case, root, unlimited=bool(case.get('boundary')))
            if rebuild:
                rebuild_tree()
            else:
                remove_created(before, tree_state(root))
                if tree_state(root) != before:
                    raise Mismatch('%s: 旧版の計装の実行が入力を変えた' % name)
            before = tree_state(root)
        old = runner.run('old', run_case, root, strace_args)
        if run_case.get('hooks') is not None and b'Traceback' in old[2]:
            # 差し込みつきの起動は、出力に呼出履歴が出ない事例だけに使う(呼出履歴は、包みのフレームが混ざって比べられない)。
            raise Mismatch('%s: 差し込みつきの旧版の標準エラーに Traceback が出た(差し込みの事例は、呼出履歴の出ない事例にする)' % name)
        mid = tree_state(root)
        old_files = created_files(before, mid)
        old_shape = tree_shape(root) if rebuild else None
        if rebuild:
            # 差し替えは木を変える。同じ手順で作り直す(i-node などの数は変わるので、数は伏せて比べる)。
            rebuild_tree()
            before = tree_state(root)
            mid = before
        else:
            remove_created(before, mid)
            if tree_state(root) != before:
                raise Mismatch('%s: 旧版の実行が入力を変えた(作ったファイルを消しても、木が元に戻らない)' % name)
        new = runner.run('new', run_case, root, strace_args)
        after = tree_state(root)
        new_files = created_files(before, after)
        masked = {}
        if rebuild:
            # 作り直した木の出力は、i-node と時刻の数と、そこから作る値だけを、キーで決めて伏せる(`mask_rebuilt`)。伏せた所の数が旧新で同じことも確かめる。
            def mask(result):
                out, n_out = mask_rebuilt(result[1])
                return (result[0], out, result[2]) + tuple(result[3:]), n_out

            def mask_files(files):
                total, masked_files = 0, {}
                for path, (mode, content) in files.items():
                    data, n = mask_rebuilt(content)
                    total += n
                    masked_files[path] = (mode, data)
                return masked_files, total
            (old, n_old_out), (new, n_new_out) = mask(old), mask(new)
            old_files, n_old_files = mask_files(old_files)
            new_files, n_new_files = mask_files(new_files)
            masked = {'標準出力': (n_old_out, n_new_out), '保存ファイル': (n_old_files, n_new_files)}
            # 実行後の木(i-node と時刻を除く)も、旧新で同じ(差し替えの後に残る物・名前の付け替え・保存ファイルの mode と内容)。
            problems += ['実行後の木が違う: ' + line for line in shape_differences(old_shape, tree_shape(root))]
        if probed is not None:
            problems += probe_problems(name, case, probed, old)
        if case.get('expect') is not None and case['expect'] not in old[2] + old[1]:
            problems.append('旧版の出力に、期待した文が無い(差し込みが狙った所に当たっていない疑い): %s\n旧 %s' % (case['expect'].decode('utf-8', 'replace'), short(old[2] + old[1])))
        if case.get('expect_code') is not None and old[0] != case['expect_code']:
            problems.append('旧版の終了コードが期待と違う: %s / 期待 %s' % (old[0], case['expect_code']))
        if old[0] != new[0]:
            problems.append('終了コード %s / %s' % (old[0], new[0]))
        if old[1] != new[1]:
            problems.append('標準出力\n旧 %s\n新 %s' % (short(old[1]), short(new[1])))
        if old[2] != new[2]:
            problems.append('標準エラー\n旧 %s\n新 %s' % (short(old[2]), short(new[2])))
        if old_files != new_files:
            problems.append('保存ファイル 旧 %s / 新 %s' % ({k: (m, len(c)) for k, (m, c) in old_files.items()},
                                                          {k: (m, len(c)) for k, (m, c) in new_files.items()}))
        for where, (n_old, n_new) in masked.items():
            if n_old != n_new:
                problems.append('伏せた所の数(%s)が旧新で違う 旧 %d / 新 %d' % (where, n_old, n_new))
        SEEN.append(old[2] + old[1])
        if run_case.get('hooks') is not None and old[4] != new[4]:
            problems.append('時計を読んだ回数・効果を行った規則の数 旧 %s / 新 %s' % (old[4], new[4]))
        if has_rules:
            # 差し込みが働いたこと(旧新とも 1 以上)。働かなかった事例は、何も確かめていない。
            for who, result in (('旧', old), ('新', new)):
                if fired_count(result[4]) < 1:
                    problems.append('差し込みが働かなかった(%s。記録 %r)' % (who, result[4]))
        if case.get('fail') and case.get('strace'):
            for who, result in (('旧', old), ('新', new)):
                problems += fail_aim_problems(who, result[3])
            problems += fault_count_problems(case['name'], old[3], new[3])
        if strace_units:
            sized = b'Traceback' not in old[2]
            uo, un = normalize_trace(old[3] or [], root, sized), normalize_trace(new[3] or [], root, sized)
            if uo != un:
                for index, (a, b) in enumerate(zip(uo, un)):
                    if a != b:
                        problems.append('OS への操作の %d 番目 旧 %s / 新 %s' % (index, a, b))
                        break
                else:
                    problems.append('OS への操作の数 旧 %d / 新 %d' % (len(uo), len(un)))
        # 入力の無変更: Rust の実行の前後で、作ったファイル以外が変わっていない。
        if not rebuild:
            remove_created(before, after)
            if tree_state(root) != before:
                problems.append('Rust の実行が入力を変えた')
        counter.add(letter, not problems, name, '\n'.join(problems), (old[2] + old[1]).decode('utf-8', 'replace'))
    finally:
        for fd in locks or []:
            try:
                os.close(fd)
            except OSError:
                pass
        shutil.rmtree(root, ignore_errors=True)


# ---------------------------------------------------------------- 注入の位置

def succeeded_exec(line):
    parsed = trace.parse_line(line)
    return parsed is not None and parsed[0] == 'execve' and parsed[2] == '0'


def line_signature(line):
    """注入の位置が狙った行と同じかを見る字面。`read` の引数の入れ物は、成功の行では文字列、失敗の注入の行ではアドレスになり、`ioctl` の引数もアドレスなので、
    系呼出しの名前・最初の引数(fd とパス)・(`read` は最後の引数の大きさ、`ioctl` は要求の名前)だけを使う。pipe の番号は実行ごとに変わるので伏せる。
    結果の前の空白の数は、2 行に分かれた記録で変わるので落とす(#614)。"""
    text = re.sub(r'\[\d+\]', '[N]', re.sub(r'^\S+\s+', '', line).split(' = ')[0]).rstrip()
    parsed = trace.parse_line(line)
    if parsed and parsed[0] in ('read', 'ioctl'):
        parts = trace.split_args(re.sub(r'\[\d+\]', '[N]', parsed[1]))
        return '%s(%s, …, %s)' % (parsed[0], parts[0], parts[-1] if parsed[0] == 'read' else parts[1])
    return text


def collision_hint(lines, index, syscall):
    """狙った行が、最初の `execve` のスレッドと違うスレッド(Rust 版の本体のスレッド)にあるとき、`when=` がスレッドごとに数えられるので、主スレッドの同じ名前の
    系呼出しの数以下の `when=` は主スレッドに当たる。その数を添える(動的リンクのデバッグ版の example は、読み込みで openat 4 回・read 5 回。release の
    musl の example は 0 回)。"""
    first = trace.pid_of(lines[0]) if lines else None
    if first is None or trace.pid_of(lines[index]) == first:
        return ''
    main = sum(1 for line in lines if trace.pid_of(line) == first and (trace.parse_line(line) or [''])[0] == syscall)
    return '。主スレッドの %s は %d 回(本体のスレッドの `when=` がそれ以下だと主スレッドに当たる。release の example で流す)' % (syscall, main)


def place_injection(runner, who, case, root, syscall, predicate, action, occurrence=0):
    """strace の注入(`inject=<名前>:<動作>:when=N`)の位置を決める。

    注入なしで 1 回記録し、述語に当たる最初の行を探し、同じ名前の系呼出しの何回目かを数えて `when=` の初めの見積りにする。
    `when=` は strace が数える系呼出しの数で、記録の数え方とずれることがあるので、注入して `(INJECTED)` の付いた行が
    狙った行(パス・引数・順序)と同じかを確かめ、違えばずらして試す。見つからなければ失敗にする。
    """
    before = tree_state(root)

    def clean():
        remove_created(before, tree_state(root))
    code, out, err, lines, _ = runner.run(who, case, root, ['-e', 'trace=%s,execve' % syscall])
    clean()
    body = trace.after_last_execve(lines)
    target = None
    seen = 0
    matches = [index for index, line in enumerate(body) if (trace.parse_line(line) or [''])[0] == syscall and predicate(line)]
    if matches:
        target = matches[occurrence] if -len(matches) <= occurrence < len(matches) else None
    if target is None:
        raise Mismatch('%s: 注入の位置が見つからない(%s。%d 番目に当たる行)' % (case['name'], who, occurrence + 1))
    signature = line_signature(body[target])
    full_index = len(lines) - len(body) + target
    # `when=` は strace が数える回数で、スレッドごと(新しいスレッドは 0 から数える。exec をまたぐ同じスレッドは続けて数える)。
    # Rust 版の本体は別スレッドなので、本体のスレッドの数(同じ pid の数)になる。ただし、`when=` が主スレッドの読み込みの系呼出しの数以下だと、
    # 主スレッドが先に当たる(release の musl の example は、主スレッドに openat・read などの系呼出しが無い。`collision_hint`)。
    # 見積り(全体の数・対象の起動の後の数・同じ pid の数)の近くから順に試し、`(INJECTED)` の付いた行が狙った行と同じになる値を探す。
    estimates = [trace.count_before(lines, full_index, syscall), trace.count_before(body, target, syscall)]
    pid = trace.pid_of(lines[full_index])
    estimates.append(sum(1 for l in lines[:full_index + 1] if (trace.parse_line(l) or [''])[0] == syscall and trace.pid_of(l) == pid))
    candidates = []
    for base in estimates:
        for delta in range(0, 16):
            for when in (base - delta, base + delta):
                if when >= 1 and when not in candidates:
                    candidates.append(when)
    for when in candidates + list(range(1, max(estimates) + 8)):
        args = ['-e', 'trace=%s,execve' % syscall, '-e', 'inject=%s:%s:when=%d' % (syscall, action, when)]
        result = runner.run(who, case, root, args)
        clean()
        hit = trace.injected_line(result[3] or [])
        if hit is not None and line_signature(result[3][hit]) == signature:
            return args
    raise Mismatch('%s: 注入が狙った行に当たらない(%s)%s' % (case['name'], who, collision_hint(lines, full_index, syscall)))


def compare_injected(runner, case, counter, letter):
    """注入の位置を旧版と Rust のそれぞれで決め、同じ単位に注入して比べる。"""
    name = qualified(letter, case['name'])
    if not wanted(name):
        return
    if mac_skip(name):
        counter.skipped.append(name)
        return
    if fd_skip(name, case, counter):
        return
    root = os.path.realpath(tempfile.mkdtemp(prefix='r4l-cmp-', dir='/tmp'))
    try:
        def build_run(argv):
            code, out, err, _, _ = runner.run('old', {'name': 'build', 'argv': argv}, root)
            return code, out.decode('utf-8', 'surrogateescape'), err
        ops, _sid = state_ops(root, case.get('ops', []))
        locks = GEN.build(root, ops, build_run)
        run_case = dict(case, argv=GEN.argv_of(root, case['argv'], build_run))
        before = tree_state(root)
        results = {}
        for who in ('old', 'new'):
            args = place_injection(runner, who, run_case, root, case['syscall'], case['predicate'], case['action'], case.get('occurrence', 0))
            res = runner.run(who, run_case, root, args)
            after = tree_state(root)
            results[who] = (res, created_files(before, after))
            remove_created(before, after)
        (o, of), (n, nf) = results['old'], results['new']
        SEEN.append(o[2] + o[1])
        problems = []
        if o[0] != n[0]:
            problems.append('終了コード %s / %s' % (o[0], n[0]))
        key = (lambda b: b.decode('utf-8', 'replace').strip().splitlines()[-1:]) if case.get('last_line') else (lambda b: b)
        if key(o[2]) != key(n[2]):
            problems.append('標準エラー\n旧 %s\n新 %s' % (short(o[2]), short(n[2])))
        if o[1] != n[1]:
            problems.append('標準出力')
        if of != nf:
            problems.append('保存ファイル 旧 %s / 新 %s' % ({k: (m, len(c)) for k, (m, c) in of.items()}, {k: (m, len(c)) for k, (m, c) in nf.items()}))
        counter.add(letter, not problems, name, '\n'.join(problems), (o[2] + o[1]).decode('utf-8', 'replace'))
        for fd in locks or []:
            os.close(fd)
    finally:
        shutil.rmtree(root, ignore_errors=True)


# ---------------------------------------------------------------- 掃き出し: 本体の範囲のすべての系呼出しの位置に SIGINT を入れる

SWEEP_TRACE = ['-e', 'trace=%file,read,write,fsync,close,flock,readlink,execve,fstat,newfstatat,statx,ioctl']


def sweep_signature(line):
    """注入が狙った行に当たったかを見る字面: 系呼出しの名前・最初の引数(fd とパス。pipe の番号は伏せる)・2 番目の引数が名前の文字列ならその名前。"""
    parsed = trace.parse_line(line)
    if not parsed:
        return None
    parts = trace.split_args(parsed[1])
    first = re.sub(r'\[\d+\]', '[N]', parts[0]) if parts else ''
    second = parts[1] if len(parts) > 1 and parts[1].startswith('"') and parsed[0] not in ('read', 'write') else ''
    return '%s(%s%s)' % (parsed[0], first, ', ' + second if second else '')


def sweep_points(lines, root, ioctl_keep=None):
    """掃き出しの位置の一覧。要素は (ラベル, 系呼出しの名前, `when=`, 行の番号, 字面)。本体の範囲のそろえた単位(L と同じ)と、端末の幅の ioctl(順番どおり)。
    `when=` は、その行のスレッドの、同じ名前の系呼出しの回数(strace はスレッドごとに数える)。"""
    points = []
    chosen = [(unit, index) for unit, index in trace.unit_positions(lines, root)] if lines else []
    for position, (unit, index) in enumerate(chosen):
        points.append(('単位 %d %s' % (position, unit[:2]), index))
    # 端末の幅の ioctl(fd 1 の `TIOCGWINSZ`)は、順番どおりに対応させる。Rust の起動の標準入出力の確かめ(fd 0・1・2 の `TIOCGWINSZ` を 1 回ずつ)が
    # 先頭に入るので、新の側は、旧版の回数(`ioctl_keep`)だけ後ろから取る。
    indices = [index for index, line in enumerate(lines) if (trace.parse_line(line) or [''])[0] == 'ioctl' and 'TIOCGWINSZ' in line and re.search(r'ioctl\(1<', line)]
    if ioctl_keep is not None:
        indices = indices[len(indices) - ioctl_keep:] if ioctl_keep else []
    for ordinal, index in enumerate(indices):
        points.append(('端末の幅 %d' % ordinal, index))
    result = []
    for label, index in points:
        parsed = trace.parse_line(lines[index])
        pid = trace.pid_of(lines[index])
        when = sum(1 for l in lines[:index + 1] if trace.pid_of(l) == pid and (trace.parse_line(l) or [''])[0] == parsed[0])
        result.append((label, parsed[0], when, index, sweep_signature(lines[index])))
    return result


def sweep_cases():
    """掃き出しの事例(代表の 4 つ + 端末の幅の問い合わせの条件): resolve・`--bind`・`--help`・`PYTHONUNBUFFERED=1` の resolve と、
    `COLUMNS` だけ有効・`LINES` だけ有効・両方有効(旧 `shutil.get_terminal_size` は、両方が正の整数のときだけ ioctl を呼ばない)の `--help` と resolve。"""
    base = [['repo', 'r'], ['mkdir', 'state']]
    full = ['--repo', '{ROOT}/r', '--state-base', '{ROOT}/state']
    cases = [
        {'name': 'K:strace 掃き出し resolve', 'ops': base, 'argv': full, 'env': {}},
        {'name': 'K:strace 掃き出し --bind', 'ops': base, 'argv': bind_args(), 'env': {}},
        {'name': 'K:strace 掃き出し --help', 'ops': [], 'argv': ['--help'], 'env': {}},
        {'name': 'K:strace 掃き出し PYTHONUNBUFFERED=1', 'ops': base, 'argv': full, 'env': {'PYTHONUNBUFFERED': '1'}},
    ]
    for label, env in (('COLUMNS だけ', {'COLUMNS': '100'}), ('LINES だけ', {'LINES': '30'}), ('COLUMNS と LINES', {'COLUMNS': '100', 'LINES': '30'})):
        # 名前は `K:strace 掃き出し(<条件>) <事例>`(`K:strace 掃き出し resolve` の部分文字列にならない形。自己検査が `--match` で 1 つだけ選べるように)。
        cases.append({'name': 'K:strace 掃き出し(%s) --help' % label, 'ops': [], 'argv': ['--help'], 'env': env})
        cases.append({'name': 'K:strace 掃き出し(%s) resolve' % label, 'ops': base, 'argv': full, 'env': env})
    return cases


def when_of(lines, index):
    """記録の `index` 行の系呼出しが、そのスレッドの同じ名前の系呼出しの何回目か(`when=` の値)。"""
    name = (trace.parse_line(lines[index]) or [''])[0]
    pid = trace.pid_of(lines[index])
    return sum(1 for line in lines[:index + 1] if trace.pid_of(line) == pid and (trace.parse_line(line) or [''])[0] == name)


# `SIGINT` を 2 回入れる事例。1 回目は、地域設定の警告(`Python runtime initialized …`)の書き出し、2 回目は、観察の最後の close(`KeyboardInterrupt`)。
# 1 回目の `SIGINT` は捨てられない(本家 3.10.11 の実測): 溜める形では、書いた後の確かめが `KeyboardInterrupt` になり、例外を消して同じ警告を fd 2 へ
# もう 1 度書く。溜めない形では印が残り、旧スクリプトの前の確かめ(`zipimport`)が `KeyboardInterrupt` の 4 行を書く。どちらも旧スクリプトは続けて動く。
# 1 回目だけの事例は、標準エラーの全バイトを比べる。2 回目を含む事例は、2 回目の届いた行が揺れるので、最初の `Traceback` より前(溜めない形の 1 回目を
# 含む事例は、4 行の後の、次の `Traceback` より前)の全バイトと、決定 11-11 22:31 の安定した部分(終了コード・最後の行・標準出力・保存ファイル)を比べる。
DOUBLE_INTERRUPT_ENV = {'LC_ALL': 'C', 'PYTHONCOERCECLOCALE': 'warn'}


def double_interrupt_cases():
    base = [['repo', 'r'], ['mkdir', 'state']]
    full = ['--repo', '{ROOT}/r', '--state-base', '{ROOT}/state']
    return [{'name': 'K:strace SIGINT %s%s' % (label, suffix), 'ops': base, 'argv': full, 'env': dict(DOUBLE_INTERRUPT_ENV, **extra), 'which': which}
            for suffix, extra in (('', {}), (' PYTHONUNBUFFERED=1', {'PYTHONUNBUFFERED': '1'}))
            for label, which in (('2 回(警告の write と最後の close)', (0, 1)), ('1 回目だけ(警告の write)', (0,)), ('2 回目だけ(最後の close)', (1,)))]


def compare_double_interrupt(runner, case, counter, letter):
    name = case['name']
    if not wanted(name):
        return
    if mac_skip(name):
        counter.skipped.append(name)
        return
    root = os.path.realpath(tempfile.mkdtemp(prefix='r4l-cmp-', dir='/tmp'))
    locks = []
    try:
        def build_run(argv):
            code, out, err, _, _ = runner.run('old', {'name': 'build', 'argv': argv}, root)
            return code, out.decode('utf-8', 'surrogateescape'), err
        ops, _sid = state_ops(root, case.get('ops', []))
        locks = GEN.build(root, ops, build_run)
        run_case = dict(case, argv=GEN.argv_of(root, case['argv'], build_run))
        before = tree_state(root)
        results = {}
        for who in ('old', 'new'):
            # 1 つずつ位置を決める: 前の注入を入れた記録から、次の位置を数える(溜めない形の旧版は、1 回目の後の 4 行を書くときに、ソースを探す `close` が増える)。
            args = ['-e', 'trace=write,close,execve']
            for which in case['which']:
                lines = runner.run(who, run_case, root, args)[3] or []
                remove_created(before, tree_state(root))
                body = trace.after_last_execve(lines)
                offset = len(lines) - len(body)
                if which == 0:
                    targets = [i for i, line in enumerate(body) if re.search(r'write\(2<', line) and 'LC_CTYPE' in line][:1]
                else:
                    targets = [i for i, line in enumerate(body) if (trace.parse_line(line) or [''])[0] == 'close' and '</>' in line][-1:]
                if not targets:
                    raise Mismatch('%s: 警告の write か最後の close が記録に無い(%s)' % (name, who))
                args = args + ['-e', 'inject=%s:signal=SIGINT:when=%d' % ('close' if which else 'write', when_of(lines, offset + targets[0]))]
            result = runner.run(who, run_case, root, args)
            after = tree_state(root)
            files = created_files(before, after)
            remove_created(before, after)
            sent = sum(1 for line in result[3] or [] if re.search(r'--- SIGINT \{[^}]*si_code=SI_KERNEL', line))
            if sent != len(case['which']):
                raise Mismatch('%s: SIGINT が %d 回入るはずが %d 回(%s)' % (name, len(case['which']), sent, who))
            results[who] = (result, files)
        (o, of), (n, nf) = results['old'], results['new']
        last = lambda b: b.decode('utf-8', 'replace').strip().splitlines()[-1:]
        problems = []
        if o[0] != n[0]:
            problems.append('終了コード %s / %s' % (o[0], n[0]))
        if last(o[2]) != last(n[2]):
            problems.append('標準エラーの最後の行 旧 %s / 新 %s' % (last(o[2]), last(n[2])))
        if o[1] != n[1]:
            problems.append('標準出力 旧 %d バイト / 新 %d バイト' % (len(o[1]), len(n[1])))
        if of != nf:
            problems.append('保存ファイル')
        # 標準エラーの全バイト(2 回目を含む事例は、2 回目の `Traceback` より前)。
        expected_signal = 1 in case['which']
        head = lambda b: b
        if expected_signal:
            # 溜めない形の 1 回目は、`zipimport` の 4 行(自分の `Traceback` を 1 つ持つ)を書く。
            own = 1 if 0 in case['which'] and case['env'].get('PYTHONUNBUFFERED') else 0
            head = lambda b: b'Traceback'.join(b.split(b'Traceback')[:1 + own])
        if head(o[2]) != head(n[2]):
            problems.append('標準エラー%s\n旧 %s\n新 %s' % ('(2 回目の Traceback より前)' if expected_signal else '', short(head(o[2])), short(head(n[2]))))
        # 旧版の結果が、狙った形(1 回目だけなら、警告の書き直しか 4 行の後に成功・2 回目を含むと信号で終わる)であること。
        if 0 in case['which'] and o[2].count(b'LC_CTYPE') != (1 if case['env'].get('PYTHONUNBUFFERED') else 2):
            problems.append('旧版の警告の回数が狙った形でない: %d' % o[2].count(b'LC_CTYPE'))
        if (o[0] == -2) != expected_signal:
            problems.append('旧版の結果が狙った形でない(終了コード %s)' % o[0])
        counter.add(letter, not problems, name, '\n'.join(problems), (o[2] + o[1]).decode('utf-8', 'replace'))
    finally:
        for fd in locks or []:
            os.close(fd)
        shutil.rmtree(root, ignore_errors=True)


def compare_sweep(runner, case, counter, letter):
    """本体の範囲のすべての系呼出しの位置に `SIGINT` を、旧新それぞれに入れ、決定 11-11 22:31 の安定した部分(信号で終わること・終了コード・
    最後の行 `KeyboardInterrupt`・それまでの標準出力)と、残る保存ファイルを比べる。旧新の位置は、L と同じそろえた単位の並びの番号で対応させる。
    各側の `when=` は、注入なしの記録から決める。注入が狙った行(記録と同じ行の番号・同じ字面)に当たらなければ、比較器の失敗(事例の失敗)。"""
    name = case['name']
    if not wanted(name):
        return
    if mac_skip(name):
        counter.skipped.append(name)
        return
    root = os.path.realpath(tempfile.mkdtemp(prefix='r4l-cmp-', dir='/tmp'))
    locks = []
    try:
        def build_run(argv):
            code, out, err, _, _ = runner.run('old', {'name': 'build', 'argv': argv}, root)
            return code, out.decode('utf-8', 'surrogateescape'), err
        ops, _sid = state_ops(root, case.get('ops', []))
        locks = GEN.build(root, ops, build_run)
        run_case = dict(case, argv=GEN.argv_of(root, case['argv'], build_run))
        before = tree_state(root)
        recorded = {}
        for who in ('old', 'new'):
            recorded[who] = runner.run(who, run_case, root, SWEEP_TRACE)[3] or []
            remove_created(before, tree_state(root))
        points = {'old': sweep_points(recorded['old'], root)}
        points['new'] = sweep_points(recorded['new'], root, sum(1 for point in points['old'] if point[0].startswith('端末の幅')))
        labels = {who: [point[0] for point in points[who]] for who in points}
        problems = []
        if labels['old'] != labels['new'] or trace.units(recorded['old'], root, False) != trace.units(recorded['new'], root, False):
            raise Mismatch('%s: 掃き出しの位置の並びが旧新で違う(旧 %d・新 %d)' % (name, len(labels['old']), len(labels['new'])))
        for old_point, new_point in zip(points['old'], points['new']):
            results = {}
            for who, point in (('old', old_point), ('new', new_point)):
                _label, syscall, when, index, signature = point
                args = ['-e', 'trace=%s,execve' % syscall, '-e', 'inject=%s:signal=SIGINT:when=%d' % (syscall, when)]
                result = runner.run(who, run_case, root, args)
                after = tree_state(root)
                files = created_files(before, after)
                remove_created(before, after)
                hit = trace.injected_line(result[3] or [])
                if hit is None or sweep_signature(result[3][hit]) != signature:
                    raise Mismatch('%s: %s(%s)の注入が狙った行に当たらない(狙い %s / 当たった %s)' % (
                        name, old_point[0], who, signature, sweep_signature(result[3][hit]) if hit is not None else None))
                results[who] = (result, files)
            (o, of), (n, nf) = results['old'], results['new']
            last = lambda b: b.decode('utf-8', 'replace').strip().splitlines()[-1:]
            found = []
            if o[0] != n[0]:
                found.append('終了コード %s / %s' % (o[0], n[0]))
            if last(o[2]) != last(n[2]):
                found.append('標準エラーの最後の行 旧 %s / 新 %s' % (last(o[2]), last(n[2])))
            if o[1] != n[1]:
                found.append('標準出力 旧 %d バイト / 新 %d バイト' % (len(o[1]), len(n[1])))
            if of != nf:
                found.append('保存ファイル 旧 %s / 新 %s' % ({k: (m, len(c)) for k, (m, c) in of.items()}, {k: (m, len(c)) for k, (m, c) in nf.items()}))
            if found:
                problems.append('%s: %s' % (old_point[0], '; '.join(found)))
        counter.add(letter, not problems, name, '\n'.join(problems[:20]) + ('\n…(%d 件)' % len(problems) if len(problems) > 20 else ''),
                    '掃き出し %d 位置' % len(points['old']))
        counter.sweep_positions += len(points['old'])
    finally:
        for fd in locks or []:
            os.close(fd)
        shutil.rmtree(root, ignore_errors=True)


# ---------------------------------------------------------------- 書き込みの故障: fd 1・2 への write の位置に、失敗と SIGINT を入れる

# fd 1・2 は、事例ごとの専用のファイル(か `/dev/full`)へ向け、strace の `-P <パス>` で、そのファイルへの `write` だけを追う。`when=` は追った系呼出しだけを数えるので、
# 旧新とも「fd 1・2 への write の何回目か」がそのまま `when=` になり、保存ファイルへの `write` や、旧版の起動の系呼出しに当たらない。
# (パイプへの書き出しの `SIGINT` は、`K:strace 掃き出し` と `compare_injected` の事例が確かめる。)
FAULTS = {'SIGINT': 'signal=SIGINT', 'ENOSPC': 'error=ENOSPC', 'EIO': 'error=EIO', 'EINTR': 'error=EINTR', 'EAGAIN': 'error=EAGAIN',
          'EINTR+SIGINT': 'error=EINTR:signal=SIGINT', 'EIO+SIGINT': 'error=EIO:signal=SIGINT', 'ENOSPC+SIGINT': 'error=ENOSPC:signal=SIGINT'}
SINGLE_FAULTS = ('SIGINT', 'ENOSPC', 'EIO', 'EINTR+SIGINT', 'EIO+SIGINT')
WORKERS = min(4, os.cpu_count() or 1)
UNBUFFERED = {'PYTHONUNBUFFERED': '1'}
BUFFERINGS = (('溜める', {}), ('溜めない', UNBUFFERED))


class Fault:
    """fd 1・2 への write の `first` 回目から `count` 回(`None` は以後全部。`step` は間隔)に `kind` を入れる。
    `mode` は比べる範囲: `bytes`(終了コード・標準出力・標準エラーの全バイト・保存ファイル。信号が無ければ write の並びも)・
    `sized`(`bytes` に、write の 1 回ごとの大きさ〈渡した大きさと書けた大きさ〉を足したもの。文に実行ごとに変わるパスが入らない診断だけに使う)・
    `stable`(決定 11-11 22:31 の安定した部分: 終了コード・標準出力・標準エラーの最後の行・保存ファイル)・`code`(終了コード・標準出力)。
    `expect` は、旧版の結果が狙った形であることの確かめ(`rc`・`err`〈標準エラーの長さ〉・`out`〈`all`: 注入なしと同じ・`none`: 空〉)。"""

    def __init__(self, kind, first, count=1, step=1, mode=None, expect=None):
        self.kind, self.first, self.count, self.step = kind, first, count, step
        self.mode = mode or ('stable' if 'SIGINT' in kind else 'bytes')
        self.expect = expect or {}

    def when(self):
        if self.count is None:
            return '%d+' % self.first if self.step == 1 else '%d+%d' % (self.first, self.step)
        if self.count == 1:
            return '%d' % self.first
        last = self.first + (self.count - 1) * self.step
        return '%d..%d' % (self.first, last) + ('+%d' % self.step if self.step != 1 else '')

    def targets(self, total):
        """write が `total` 回あったときに、注入が当たるはずの番号の並び。"""
        last = total if self.count is None else min(total, self.first + (self.count - 1) * self.step)
        return list(range(self.first, last + 1, self.step))

    def label(self):
        return '%s when=%s' % (self.kind, self.when())


def write_records(lines):
    """記録の中の fd 1・2 への write の並び。戻りは ([(fd, 'ok' か errno の名前)], 注入の当たった番号の一覧, 各 write の行)。"""
    sequence, hits, texts = [], [], []
    for index, line in enumerate(lines):
        parsed = trace.parse_line(line)
        if not parsed or parsed[0] != 'write':
            continue
        sequence.append((trace.split_args(parsed[1])[0].split('<')[0], trace.errno_of(parsed[2], parsed[4]) or 'ok'))
        texts.append(line)
        if trace.injected_line(lines[index:index + 2]) == 0:
            hits.append(len(sequence))
    return sequence, hits, texts


def write_sizes(texts):
    """write の行の、1 回ごとの (fd, 渡した大きさ, 戻り値か errno の名前)。"""
    sizes = []
    for line in texts:
        _name, args, ret, _annotation, rest = trace.parse_line(line)
        parts = trace.split_args(args)
        sizes.append((parts[0].split('<')[0], int(parts[-1]), trace.errno_of(ret, rest) or int(ret)))
    return sizes


def run_writes(runner, who, case, root, fault=None):
    """`fault` を入れて 1 回流す。戻りは (終了コード, 標準出力, 標準エラー, write の並び, 当たった番号, write の行)。"""
    folder = Path(tempfile.mkdtemp(prefix='sink-', dir=runner.work))
    sinks = {name: folder / name for name in ('stdout', 'stderr') if not case.get(name)}
    args = []
    others = {'full': '/dev/full'}
    others = [others.get(case[name]) or case[name][len('dir:'):] for name in ('stdout', 'stderr') if case.get(name)]
    for path in list(sinks.values()) + others:
        args += ['-P', str(path)]
    args += ['-e', 'trace=write']
    if fault is not None:
        args += ['-e', 'inject=write:%s:when=%s' % (FAULTS[fault.kind], fault.when())]
    run_case = dict(case, **{name: 'file:' + str(path) for name, path in sinks.items()})
    result = runner.run(who, run_case, root, args)
    data = {name: path.read_bytes() if path.exists() else b'' for name, path in sinks.items()}
    shutil.rmtree(folder, ignore_errors=True)
    out, err = data.get('stdout', result[1]), data.get('stderr', result[2])
    if who == 'old' or runner.copy_path:
        err = fix_names(err, str(LEGACY) if who == 'old' else runner.copy_path)
    # スレッドの値は実行ごとに変わる(前の小片が欠けても、値と後ろの文の並びで見分ける)。
    err = re.sub(rb'[0-9a-f]{16}(?=\s*\(most recent call first\)|  <no Python)', b'THREAD', err)
    err = re.sub(rb'(Current thread 0x)[0-9a-f]{16}', rb'\1THREAD', err)
    sequence, hits, texts = write_records(result[3] or [])
    return result[0], out, err, sequence, hits, texts


def last_line(data):
    return data.decode('utf-8', 'replace').strip().splitlines()[-1:]


def write_differences(fault, old, new, plain):
    """1 つの注入の旧新の違いの一覧。`old`・`new` は (`run_writes` の結果, 残った保存ファイル)。`plain` は注入なしの旧版の結果。"""
    (o, old_files), (n, new_files) = old, new
    found = []
    if o[0] != n[0]:
        found.append('終了コード %s / %s' % (o[0], n[0]))
    if o[1] != n[1]:
        found.append('標準出力 旧 %d バイト / 新 %d バイト' % (len(o[1]), len(n[1])))
    if fault.mode in ('bytes', 'sized'):
        if o[2] != n[2]:
            found.append('標準エラー\n旧(%d) %s\n新(%d) %s' % (len(o[2]), short(o[2]), len(n[2]), short(n[2])))
        if 'SIGINT' not in fault.kind and o[3] != n[3]:
            found.append('write の並び\n旧 %s\n新 %s' % (o[3], n[3]))
        if fault.mode == 'sized' and write_sizes(o[5]) != write_sizes(n[5]):
            found.append('write の大きさの並び\n旧 %s\n新 %s' % (write_sizes(o[5]), write_sizes(n[5])))
    elif fault.mode == 'stable' and last_line(o[2]) != last_line(n[2]):
        found.append('標準エラーの最後の行 旧 %s / 新 %s' % (last_line(o[2]), last_line(n[2])))
    if old_files != new_files:
        found.append('保存ファイル 旧 %s / 新 %s' % tuple({path: (mode, len(data)) for path, (mode, data) in files.items()} for files in (old_files, new_files)))
    expect = fault.expect
    if 'rc' in expect and o[0] != expect['rc']:
        found.append('旧版の終了コードが狙った形でない: %s / 期待 %s' % (o[0], expect['rc']))
    if 'err' in expect and len(o[2]) != expect['err']:
        found.append('旧版の標準エラーの長さが狙った形でない: %d / 期待 %d' % (len(o[2]), expect['err']))
    if 'out' in expect and o[1] != (plain[1] if expect['out'] == 'all' else b''):
        found.append('旧版の標準出力が狙った形でない: %d バイト' % len(o[1]))
    return found


class WriteTree:
    """書き込みの故障の事例の木(作って、注入ごとに旧新を流し、消す)。"""

    def __init__(self, runner, case):
        self.runner, self.locks = runner, []
        self.root = os.path.realpath(tempfile.mkdtemp(prefix='r4l-cmp-', dir='/tmp'))

        def build_run(argv):
            code, out, err, _, _ = runner.run('old', {'name': 'build', 'argv': argv}, self.root)
            return code, out.decode('utf-8', 'surrogateescape'), err
        try:
            ops, _sid = state_ops(self.root, case.get('ops', []))
            self.locks = GEN.build(self.root, ops, build_run)
            self.case = dict(case, argv=GEN.argv_of(self.root, case['argv'], build_run))
            self.before = tree_state(self.root)
        except BaseException:
            self.close()
            raise

    def run(self, who, fault=None):
        """木を元に戻しながら 1 回流す。戻りは (`run_writes` の結果, 作ったファイル)。"""
        result = run_writes(self.runner, who, self.case, self.root, fault)
        after = tree_state(self.root)
        files = created_files(self.before, after)
        remove_created(self.before, after)
        return result, files

    def run_all(self, faults):
        """注入の一覧を、旧新それぞれに流す。戻りは [(旧, 新)]。ファイルを作らない事例は、木を変えないので並べて流す。"""
        jobs = [(who, fault) for fault in faults for who in ('old', 'new')]
        if '--bind' in self.case['argv']:
            results = [self.run(*job) for job in jobs]
        else:
            with ThreadPoolExecutor(WORKERS) as pool:
                results = [(result, {}) for result in pool.map(lambda job: run_writes(self.runner, job[0], self.case, self.root, job[1]), jobs)]
            if tree_state(self.root) != self.before:
                raise Mismatch('%s: 書き込みの故障の実行が、入力を変えたかファイルを作った' % self.case['name'])
        return list(zip(results[::2], results[1::2]))

    def close(self):
        for fd in self.locks or []:
            os.close(fd)
        shutil.rmtree(self.root, ignore_errors=True)


def check_hits(name, fault, who, result):
    """注入が、狙った番号の write にちょうど当たったこと。当たらなければ比較器の失敗。"""
    expected = fault.targets(len(result[3]))
    if not expected or result[4] != expected:
        raise Mismatch('%s: %s(%s)の注入が狙った write に当たらない(狙い %s / 当たった %s / write %d 回)' % (
            name, fault.label(), who, expected or fault.first, result[4], len(result[3])))


def write_faults_compared(tree, case, faults, counter):
    """注入の一覧を旧新に流して比べる。戻りは (問題の一覧, 旧版の標準エラーと標準出力をつないだもの)。"""
    (plain, _), (plain_new, _) = tree.run('old'), tree.run('new')
    if callable(faults):
        faults = faults(len(plain[3]))
    problems = []
    if plain[:4] != plain_new[:4]:
        problems.append('注入なしの結果が旧新で違う')
    if case.get('positions'):
        for who, result in (('旧', plain), ('新', plain_new)):
            if len(result[3]) != case['positions']:
                problems.append('注入なしの write の数(%s)が固定値と違う: %d / 固定値 %d' % (who, len(result[3]), case['positions']))
    if case.get('sizes'):
        # 旧版の write の並びが固定値(実測)と同じで、Rust も同じ区切りで書くこと。
        for who, result in (('旧', plain), ('新', plain_new)):
            sizes = [size for _fd, size, _done in write_sizes(result[5])]
            if sizes != case['sizes']:
                problems.append('注入なしの write の大きさの並び(%s)が固定値と違う: %s / 固定値 %s' % (who, sizes, case['sizes']))
    if case.get('err_sizes'):
        # 標準エラーへの write だけの並び(標準出力の大きさは、木のパスで変わる)。
        for who, result in (('旧', plain), ('新', plain_new)):
            sizes = [size for fd, size, _done in write_sizes(result[5]) if fd == '2']
            if sizes != case['err_sizes']:
                problems.append('注入なしの標準エラーへの write の大きさの並び(%s)が固定値と違う: %s / 固定値 %s' % (who, sizes, case['err_sizes']))
    if case.get('contains') and case['contains'] not in plain[2]:
        raise Mismatch('%s: 旧版の標準エラーに、狙った文が出ていない: %s' % (case['name'], case['contains'].decode('utf-8', 'replace')))
    for fault, (old, new) in zip(faults, tree.run_all(faults)):
        check_hits(case['name'], fault, 'old', old[0])
        counter.write_positions += 1
        found = write_differences(fault, old, new, plain)
        if not found:
            # 結果が違うときは、新の側の write の数も変わりうるので、当たりより先に違いを知らせる。
            check_hits(case['name'], fault, 'new', new[0])
        else:
            problems.append('%s: %s' % (fault.label(), '; '.join(found)))
    return problems, (plain[2] + plain[1]).decode('utf-8', 'replace')


def add_write_result(counter, letter, name, problems, output):
    counter.add(letter, not problems, name, '\n'.join(problems[:20]) + ('\n…(%d 件)' % len(problems) if len(problems) > 20 else ''), output)


def compare_writes(runner, case, counter, letter):
    name = case['name']
    if not wanted(name):
        return
    if mac_skip(name):
        counter.skipped.append(name)
        return
    if case.get('reference_glibc') and glibc_problem():
        counter.add(letter, False, name, glibc_problem())
        return
    tree = WriteTree(runner, case)
    try:
        add_write_result(counter, letter, name, *write_faults_compared(tree, case, case['faults'], counter))
    finally:
        tree.close()


BASE_OPS = [['repo', 'r'], ['mkdir', 'state']]
FULL_ARGV = ['--repo', '{ROOT}/r', '--state-base', '{ROOT}/state']
NONE_ARGV = ['--repo', '{ROOT}/none', '--state-base', '{ROOT}/state']
WARNING_ENV = {'LC_ALL': 'C', 'PYTHONCOERCECLOCALE': 'warn'}


def write_scenarios():
    """書き込みの故障を入れる起動: (名前, 木の手順, 引数)。使い方の誤りは、`argparse` の例外の連鎖の 3 つの形。"""
    return [('成功', BASE_OPS, FULL_ARGV), ('存在しない --repo', [['mkdir', 'state']], NONE_ARGV), ('--help', [], ['--help']),
            ('必須の欠け', [], ['--bogus']), ('値の欠け', [], ['--repo']), ('未知の引数', BASE_OPS, FULL_ARGV + ['extra']),
            ('--bind', BASE_OPS, bind_args())]


def sweep_faults(label):
    """すべての位置に、5 種類を 1 回ずつと、失敗だけを続けて 2 回・以後全部。成功と `--help` には、続けて 3〜7 回も(片付けの書き出しの回数が見える)。
    値の欠け(`ArgumentError` の処理中の `OSError`)と未知の引数の EIO+SIGINT は、呼出履歴の形が決まっているので全バイトを比べる。"""
    exact = label in ('値の欠け', '未知の引数')
    counts = (2, None) + (tuple(range(3, 8)) if label in ('成功', '--help') else ())

    def faults(total):
        out = []
        for first in range(1, total + 1):
            for kind in SINGLE_FAULTS:
                # 溜めた標準出力の最後の書き出し(`flush_io`)に届いた `SIGINT` は、終了の処理の後なので効かない(終了コード 0・全部の出力)。
                expect = {'rc': 0, 'out': 'all'} if (label, kind, total) == ('成功', 'SIGINT', 1) else None
                out.append(Fault(kind, first, mode='bytes' if exact and kind == 'EIO+SIGINT' else None, expect=expect))
            for kind in ('ENOSPC', 'EIO'):
                out += [Fault(kind, first, count) for count in counts]
        return out
    return faults


def write_cases():
    """事例 I の、fd 1・2 への write への注入(strace)。"""
    cases = []
    for label, ops, argv in write_scenarios():
        for buffering, env in BUFFERINGS:
            cases.append({'name': 'I:strace 書き込みの故障 %s %s' % (label, buffering), 'ops': ops, 'argv': argv, 'env': dict(env), 'faults': sweep_faults(label)})
    # 地域設定の警告 `Python runtime initialized with LC_CTYPE=C …` の書き出し(全バイト)。1 回目の write が警告、2 回目は、溜める形では書き直し、
    # 溜めない形では `zipimport` の 4 行の最初か、書き直し。
    pairs = [Fault(kind, 1, mode='bytes') for kind in SINGLE_FAULTS] + [Fault(kind, 1, 2, mode='bytes') for kind in ('SIGINT', 'ENOSPC', 'EIO')]
    for label, ops, argv, code in (('成功', BASE_OPS, FULL_ARGV, 0), ('ERROR の行', [['mkdir', 'state']], NONE_ARGV, 20)):
        for buffering, env in BUFFERINGS:
            both = [Fault(kind, 1, 2, mode='bytes', expect={'rc': 0, 'err': 154 if env else 390, 'out': 'all'} if code == 0 else {'rc': code})
                    for kind in ('EINTR+SIGINT', 'EIO+SIGINT')]
            # 溜めない形の、警告の write と、4 行の write k(2〜7)の 2 回の `SIGINT`: 6 までは続けて動き、7(最後の改行)は旧スクリプトを動かさずに 1 で終わる。
            marks = [Fault('SIGINT', 1, 2, step=k - 1, mode='code', expect={'rc': code, 'out': 'all'} if k < 7 else {'rc': 1, 'out': 'none'})
                     for k in range(2, 8)] if env else []
            cases.append({'name': 'I:strace 警告の書き出しの故障 %s %s' % (label, buffering), 'ops': ops, 'argv': argv, 'env': dict(WARNING_ENV, **env),
                          'contains': b'Python runtime initialized with LC_CTYPE=C', 'faults': pairs + both + marks})
    # もう 1 つの警告 `Python detected LC_CTYPE=C …`(地域設定を C.UTF-8 に替えた)は、C の `fprintf` で書く(`LC_ALL` が空でないと出ない)。
    # 基準の glibc 2.39 は、144 バイトを 128 + 16 の 2 回で書く(2.36 までは 1 回)。`SIGINT` は Python の処理を入れる前なので、信号で終わる。
    # 失敗は `EINTR` でも呼び直さず、残りを書かずに、旧スクリプトへ進む。
    for buffering, env in BUFFERINGS:
        faults = [Fault('SIGINT', at, mode='bytes', expect={'rc': -2, 'err': err, 'out': 'none'}) for at, err in ((1, 128), (2, 144))]
        faults += [Fault(kind, at, mode='bytes', expect={'rc': 0, 'err': err, 'out': 'all'}) for at, err in ((1, 0), (2, 128)) for kind in ('ENOSPC', 'EIO', 'EINTR')]
        cases.append({'name': 'I:strace 警告(地域設定の置き換え)の書き出しの故障 %s' % buffering, 'ops': BASE_OPS, 'argv': FULL_ARGV,
                      'env': dict({'LC_ALL': '', 'LANG': 'C', 'PYTHONCOERCECLOCALE': 'warn'}, **env), 'contains': b'Python detected LC_CTYPE=C',
                      'reference_glibc': True, 'err_sizes': [128, 16], 'faults': faults})
    # 旧版の、溜めない形の `--help` は、2 回目から後の write(呼出履歴)のどこに届いても終了コード 1。
    def full_faults(always_one):
        return lambda total: [Fault('SIGINT', first, mode='bytes', expect={'rc': 1} if always_one and first > 1 else None) for first in range(1, total + 1)]
    # 標準出力が `/dev/full` の成功と `--help`: すべての write の位置に `SIGINT` を 1 回ずつ(片付けの 2 回の書き出しに届くと、信号で終わる)。
    for label, ops, argv in (('成功', BASE_OPS, FULL_ARGV), ('--help', [], ['--help'])):
        for buffering, env in BUFFERINGS:
            cases.append({'name': 'I:strace 標準出力が /dev/full の SIGINT %s %s' % (label, buffering), 'ops': ops, 'argv': argv, 'env': dict(env), 'stdout': 'full',
                          'faults': full_faults(label == '--help' and bool(env))})
    # 事例 K: リンク 1000 個の連鎖の `RecursionError`(捕まえない例外)の呼出履歴の、すべての write の位置に `SIGINT` を 1 回ずつ。元の例外の終わり方
    # (終了コード 1)は変わらない。途中の行は決定 11-11 22:31 で比べない(終了コードと標準エラーの最後の行)。`positions` は旧版の write の数の実測。
    for (buffering, env), positions in zip(BUFFERINGS, (23, 46)):
        cases.append({'name': 'K:strace RecursionError の呼出履歴の SIGINT %s' % buffering, 'ops': BASE_OPS + [['chain', 'l', 1000, '{ROOT}/r']],
                      'argv': ['--repo', '{ROOT}/l/c1', '--state-base', '{ROOT}/state'], 'env': dict(env), 'positions': positions,
                      'contains': b'RecursionError: maximum recursion depth exceeded',
                      'faults': lambda total: [Fault('SIGINT', first, expect={'rc': 1}) for first in range(1, total + 1)]})
    # 設定の段階の失敗の診断(`Fatal Python error: …`)は、小片ごとの write。`EINTR` は呼び直し、ほかの失敗はその小片だけが欠ける。
    # `IsADirectoryError` の行(起動の途中の `sys.stderr`)だけは、`EAGAIN` が例外にならず(次の小片へ進む)、ほかの失敗は例外になる(改行だけを試す)。
    # write の 1 回ごとの大きさ(`sizes`。本家 3.10.11 の実測)も比べる。診断を 1 回にまとめて書く実装は、文が同じでもここで落ちる。
    # 標準エラーがディレクトリのときは、診断は出ず(どの write も EBADF)、write の並びと大きさだけが見える。
    current = [1, 17, 16, 27, 20]
    for label, extra, sizes in (
            ('PYTHONHASHSEED', {'env': {'PYTHONHASHSEED': 'abc'}}, [20, 21, 2, 70, 1, 22, 14, 1, 1]),
            ('PYTHONINTMAXSTRDIGITS', {'env': {'PYTHONINTMAXSTRDIGITS': '1'}}, [20, 30, 2, 72, 1, 22, 14, 1, 1]),
            ('標準入力がディレクトリ', {'stdin': 'dir:/tmp'}, [20, 16, 2, 39, 1, 22, 16, 1] + current),
            ('標準出力がディレクトリ', {'stdout': 'dir:/tmp'}, [20, 16, 2, 37, 1, 22, 16, 1, 17, 2, 28, 1] + current),
            ('標準エラーがディレクトリ', {'stderr': 'dir:/tmp'}, [20, 16, 2, 37, 1, 22, 16, 1, 17, 1] + current)):
        cases.append(dict({'name': 'I:strace 設定の失敗の診断の書き出しの故障 %s' % label, 'ops': BASE_OPS, 'argv': FULL_ARGV, 'env': {}, 'sizes': sizes,
                           'contains': b'' if 'stderr' in extra else b'Fatal Python error: ',
                           'faults': lambda total: [Fault(kind, first, mode='sized') for first in range(1, total + 1) for kind in SINGLE_FAULTS + ('EINTR', 'EAGAIN')]}, **extra))
    return cases


SEPARATORS = ('During handling of the above exception', 'The above exception was the direct cause')


def separator_cases():
    """連鎖の区切りの文だけが失敗し、後ろの改行は書ける形。1 回目の write(`ERROR` の行)を失敗させて呼出履歴を出し、区切りの文の write も失敗させる
    (`when=1..N+(N-1)`)。`at` は、旧版で区切りの文が当たる番号の実測(溜める形の存在しない `--repo` は 11 回目、溜めない形は 19 回目)。"""
    broken = next(case for case in scenario_cases() if case['name'] == '保存ファイル: 壊れた UTF-8')
    cases = []
    for label, ops, argv, count in (('存在しない --repo', [['mkdir', 'state']], NONE_ARGV, 1), ('壊れた保存ファイル', broken['ops'], broken['argv'], 2)):
        for buffering, env in BUFFERINGS:
            cases.append({'name': 'I:strace 区切りの文の失敗 %s %s' % (label, buffering), 'ops': ops, 'argv': argv, 'env': dict(env), 'separators': count,
                          'at': (19 if env else 11) if count == 1 else None})
    return cases


def compare_separator(runner, case, counter, letter):
    name = case['name']
    if not wanted(name):
        return
    if mac_skip(name):
        counter.skipped.append(name)
        return
    tree = WriteTree(runner, case)
    try:
        positions = {}
        for who in ('old', 'new'):
            result, _files = tree.run(who, Fault('ENOSPC', 1))
            positions[who] = [index for index, line in enumerate(result[5], 1) if any(text in line for text in SEPARATORS)]
        if positions['old'] != positions['new'] or len(positions['old']) != case['separators'] or (case['at'] and positions['old'] != [case['at']]):
            raise Mismatch('%s: 区切りの文の write の番号が狙いと違う(旧 %s・新 %s・狙い %s)' % (name, positions['old'], positions['new'], case['at'] or '%d 個' % case['separators']))
        faults = [Fault(kind, 1, 2, step=position - 1) for position in positions['old'] for kind in ('ENOSPC', 'EIO')]
        add_write_result(counter, letter, name, *write_faults_compared(tree, case, faults, counter))
    finally:
        tree.close()


def stacked_cases():
    """`SIGINT` を、設計に挙げた 2 回の組より多く重ねた組(fd 1・2 への write の全部と、最初と次の 2 回)。終わり方と文は比較の外(調整役の決定)で、安全だけを確かめる。"""
    cases = []
    for warning, warning_env in (('警告なし', {}), ('警告あり', WARNING_ENV)):
        for buffering, env in BUFFERINGS:
            for label, ops, argv in write_scenarios():
                cases.append({'name': 'K:strace 重ねた SIGINT の安全 %s %s %s' % (label, buffering, warning), 'ops': ops, 'argv': argv,
                              'env': dict(warning_env, **env), 'timeout': 60})
    return cases


def stacked_problems(label, old, new):
    """重ねた組の安全の確かめ。戻りは (問題の一覧, 終わり方の違いの行の一覧)。
    1. 旧版が 0 以外か信号で終わるなら、Rust も 0 で終わらない。
    2. Rust が残す保存ファイルは、旧版の残すものの一部で、同じパスは mode と中身が同じ。"""
    (o, old_files), (n, new_files) = old, new
    problems, notes = [], []
    if o[0] != 0 and n[0] == 0:
        problems.append('%s: 旧版は %s で終わるのに、Rust は 0 で終わる' % (label, o[0]))
    for path, value in sorted(new_files.items()):
        if old_files.get(path) != value:
            problems.append('%s: Rust の残した保存ファイルが、旧版に無いか、mode か中身が違う: %s' % (label, path))
    if o[0] != n[0]:
        notes.append('%s: 旧 %s / 新 %s' % (label, o[0], n[0]))
    if set(old_files) - set(new_files):
        notes.append('%s: 旧版は保存ファイルを残し、Rust は残さない(%d 個)' % (label, len(set(old_files) - set(new_files))))
    return problems, notes


def compare_stacked(runner, case, counter, letter):
    name = case['name']
    if not wanted(name):
        return
    if mac_skip(name):
        counter.skipped.append(name)
        return
    tree = WriteTree(runner, case)
    try:
        faults = [Fault(kind, 1, count) for kind in ('SIGINT', 'EINTR+SIGINT', 'EIO+SIGINT', 'ENOSPC+SIGINT') for count in (None, 2)]
        problems, output = [], b''
        for fault, (old, new) in zip(faults, tree.run_all(faults)):
            for who, side in (('old', old), ('new', new)):
                check_hits(name, fault, who, side[0])
            output = output or old[0][2] + old[0][1]
            found, notes = stacked_problems('%s %s' % (name.split('安全 ')[1], fault.label()), old, new)
            problems += found
            counter.stacked_differences += notes
        add_write_result(counter, letter, name, problems, output.decode('utf-8', 'replace'))
    finally:
        tree.close()


# ---------------------------------------------------------------- 本体の中の標準ライブラリの読み込みの間の SIGINT

# 旧版は、本体に入った後に、argparse が `gettext`・`locale`・`shutil` などを読む。Rust にはこの読み込みが無いので、位置を 1 対 1 に対応させず、
# それぞれの側の「この間」のすべての系呼出しに `SIGINT` を 1 回ずつ入れて、終わり方を比べる(信号は、狙った系呼出しを終えた所で届く)。
#   始まり: 旧版は `json/encoder` の `.pyc` の `close`、Rust は `SIGINT` の処理を入れる `rt_sigaction`。
#   終わり: 旧新とも、fd 1・2 への最初の write か、引数のパスへの最初の観察(`realpath` の `/tmp`)の、早い方の直前(`--help` は端末の幅の ioctl の後に `textwrap` も読む)。
#   Rust は、地域設定の警告ありの起動でも流す。警告の write は「警告の書き出しの故障」の事例で比べるので、位置からも終わりの判定からも除く。
# 旧版がまれに例外を捨てて続ける形(R4L だけの決定 2026-12-25 の、`SIGINT` 1 回の例外)は、`load_interrupt_verdict` が形を確かめ、件数を別に数えて最後に出す。
LOAD_ENCODER = re.compile(r'json/__pycache__/encoder\.[^/>]*\.pyc>')
SIGINT_HANDLED = re.compile(r'\brt_sigaction\(SIGINT, \{sa_handler=0x')
SIGINT_DEFAULT = re.compile(r'\brt_sigaction\(SIGINT, \{sa_handler=SIG_DFL')
WARNING_WRITE = re.compile(r'\bwrite\(2<[^>]*>, "Python runtime initialized with LC_CTYPE=C')
IGNORED = b'Exception ignored in: '
# 記録と注入の回で系呼出しの並びがずれた(メモリの確保の回数は、アドレスの配置で変わりうる)ときの、記録からのやり直しの上限。越えたら不合格。
LOAD_ATTEMPTS = 8


def load_signature(line):
    """系呼出しの名前と引数(アドレス・pipe の番号・読んだ中身〈`/dev/urandom` など〉は、実行ごとに変わるので伏せる)。"""
    parsed = trace.parse_line(line)
    if not parsed:
        return None
    if parsed[0] in ('read', 'getrandom'):
        parts = trace.split_args(parsed[1])
        return '%s(%s, …, %s)' % (parsed[0], re.sub(r'\[\d+\]', '[N]', parts[0]) if parsed[0] == 'read' else '…', parts[-1])
    return '%s(%s)' % (parsed[0], re.sub(r'0x[0-9a-f]+', '0xN', re.sub(r'\[\d+\]', '[N]', parsed[1].split(', {')[0])))


def is_output(unit):
    return unit[0] == 'write' and unit[1] in ('stdout', 'stderr')


def load_bounds(who, lines, root):
    """「この間」の両端の行の番号 (始まり, 終わり)。始まりは含み、終わりは含まない。無い端は None。"""
    if who == 'old':
        starts = [index for index, line in enumerate(lines) if LOAD_ENCODER.search(line) and (trace.parse_line(line) or [''])[0] == 'close']
        first = starts[-1] if starts else None
    else:
        first = next((index for index, line in enumerate(lines) if SIGINT_HANDLED.search(line)), None)
    if first is None:
        return None, None

    def ends(line):
        # 記録は長いので、範囲のパスか write を含む行だけを、そろえた単位にして見る。
        return ('/tmp' in line or 'write(' in line) and any(
            (is_output(unit) and not WARNING_WRITE.search(line)) or (unit[1] != '/' and trace.in_scope(unit[1], root))
            for unit, _index in trace.unit_positions([line], root, False))
    return first, next((index for index in range(first, len(lines)) if ends(lines[index])), None)


def thread_calls(lines, first, end):
    """`first` 行から `end` 行の前までの、`first` 行と同じスレッドの系呼出しの行の番号(読めない行・信号の行は除く)。"""
    pid = trace.pid_of(lines[first])
    return [index for index in range(first, end) if trace.pid_of(lines[index]) == pid and trace.parse_line(lines[index])]


def load_window(who, lines, root):
    """記録の中の「この間」の行の番号の並び(警告の write は除く)。両端が見つからなければ空。"""
    first, end = load_bounds(who, lines, root)
    if first is None or end is None:
        return []
    return [index for index in thread_calls(lines, first, end) if not WARNING_WRITE.search(lines[index])]


def main_thread(lines, index):
    """`index` 行のスレッドが、対象の最初のスレッドか。"""
    return trace.pid_of(lines[index]) == trace.pid_of(lines[0])


def hit_line(recorded, target, lines):
    """注入が狙った位置に当たったことの確かめ。`SIGINT` が届いた系呼出しの行の番号(当たらなければ None)。`lines` は `join_unfinished` を通したもの。
    当たり: 狙った系呼出し(同じスレッドの、同じ名前の N 回目)までの、同じスレッドの、同じ名前の系呼出しと `write`・`close`・`rt_sigaction`(前後の目印)の並びが、
    注入なしの記録と同じで、注入の `SIGINT` の行が、記録全体で 1 回だけ、そのスレッドの、狙った系呼出しの直後にある。
    狙った所でそのスレッドが `SIGINT` を止めているなら、止めを外した最初の系呼出しの直後にある。"""
    signals = [index for index, line in enumerate(lines) if re.search(r'--- SIGINT \{[^}]*si_code=SI_KERNEL', line)]
    name, ordinal = (trace.parse_line(recorded[target]) or [''])[0], when_of(recorded, target)
    same = lambda line: (trace.parse_line(line) or [''])[0] == name
    if len(signals) != 1 or main_thread(lines, signals[0]) != main_thread(recorded, target):
        return None
    pid = trace.pid_of(lines[signals[0]])
    aimed = [index for index, line in enumerate(lines) if trace.pid_of(line) == pid and same(line)][ordinal - 1:ordinal]

    def same_calls(source, index):
        names, own = {name, 'write', 'close', 'rt_sigaction'}, trace.pid_of(source[index])
        return [load_signature(line) for line in source[:index + 1] if trace.pid_of(line) == own and (trace.parse_line(line) or [''])[0] in names]
    if not aimed or same_calls(lines, aimed[0]) != same_calls(recorded, target):
        return None
    masks = trace.signal_masks(lines)
    own = [index for index in range(aimed[0], len(lines)) if trace.pid_of(lines[index]) == pid]
    landed = next((index for index in own if not trace.holds_sigint(masks[index])), None)
    return landed if landed is not None and own[own.index(landed) + 1:][:1] == signals else None


def collides(lines, target):
    """`strace` の `when=` はスレッドごとに数えるので、同じ番号は、ほかのスレッドにも当たる。その信号が、狙った所より前に届くか。
    ほかのスレッドで当たっても、狙った所より前に止めを外さなければ、届く前にプロセスが終わるか、信号がスレッドと一緒に消えるので、数えない。"""
    name, ordinal, pid = trace.parse_line(lines[target])[0], when_of(lines, target), trace.pid_of(lines[target])
    others = {trace.pid_of(line) for line in lines} - {pid}
    masks = trace.signal_masks(lines) if others else []
    for other in others:
        own = [index for index, line in enumerate(lines) if trace.pid_of(line) == other]
        same = [index for index in own if (trace.parse_line(lines[index]) or [''])[0] == name][ordinal - 1:ordinal]
        if same and any(not trace.holds_sigint(masks[index]) for index in own if same[0] <= index < target):
            return True
    return False


def mask_problems(lines, inherited='[]'):
    """Rust の、注入なしの記録(`join_unfinished` を通し、対象の起動の後だけにしたもの)の、スレッドごとの信号の止め方の問題。`inherited` は起動時に受け継いだ止め。
    主スレッドは、本体のスレッドを作る前から `join` の後まで `SIGINT` を止め、`exit_group` の時には受け継いだ形へ戻っている。
    本体のスレッドは、先頭で受け継いだ形へ戻し、`SIGINT` の処理を入れる前から、終わりに全部を止めるまで、その形のまま。"""
    masks = trace.signal_masks(lines, inherited)
    clones = [index for index, line in enumerate(lines) if (trace.parse_line(line) or [''])[0] in ('clone', 'clone3')]
    if len(clones) != 1:
        return ['スレッドを作る系呼出しが 1 回でない(%d 回)' % len(clones)]
    main, body = trace.pid_of(lines[0]), trace.parse_line(lines[clones[0]])[2]
    own = {pid: [index for index, line in enumerate(lines) if trace.pid_of(line) == pid and trace.parse_line(line)] for pid in (main, body)}
    handled = next((index for index in own[body] if SIGINT_HANDLED.search(lines[index])), None)
    ended = next((index for index in own[body] if handled is not None and index > handled and masks[index].startswith('~')), None)
    if ended is None:
        return ['本体のスレッドが、SIGINT の処理を入れて、終わりに信号を止める形でない']
    problems = []
    # スレッドを作る間の全部の止め(C のライブラリ)は、終わると元の形へ戻す。スレッドの最初の `rt_sigprocmask` は、作った側の、その前の形。
    first = next((masks[index] for index in own[body] if trace.parse_line(lines[index])[0] == 'rt_sigprocmask'), '')
    if not trace.holds_sigint(first):
        problems.append('主スレッドが、本体のスレッドを作る前に SIGINT を止めていない(本体のスレッドの始まりの形 %s)' % first)
    if any(not trace.holds_sigint(masks[index]) for index in own[main] if clones[0] < index < own[body][-1]):
        problems.append('主スレッドが、本体のスレッドの終わりより前に SIGINT の止めを外した')
    wrong = sorted({masks[index] for index in own[body] if handled <= index < ended} - {inherited})
    if wrong:
        problems.append('本体のスレッドが、受け継いだ形 %s でない: %s' % (inherited, ', '.join(wrong)))
    if trace.parse_line(lines[own[main][-1]])[0] != 'exit_group' or masks[own[main][-1]] != inherited:
        problems.append('主スレッドが、終わる時に、受け継いだ形 %s でない: %s' % (inherited, masks[own[main][-1]]))
    return problems


def load_hit(who, recorded, target, lines, root):
    """読み込みの間の注入の確かめ。戻りは (当たったか, この間の中か)。`lines` は、狙った系呼出しと、区間の両端を追った記録。"""
    hit = hit_line(recorded, target, lines)
    if hit is None:
        return False, False
    first, end = load_bounds(who, lines, root)
    return True, first is not None and first <= hit and (end is None or hit < end)


def load_interrupt_verdict(inside, old, new, plain):
    """読み込みの間の `SIGINT` 1 回の、旧新の終わり方の判定。`old`・`new` は (終了コード, 標準出力, 標準エラー, 残ったファイル)。`inside` は、旧版の注入がこの間の中か。
    `plain` は、注入なしの旧版の標準出力。戻りは (問題の一覧, 決めた例外か)。例外は、この間の中で、旧版が標準エラーに `Exception ignored in: ` で始まる行と
    `KeyboardInterrupt` の行を出して、標準出力を変えずに終了コード 0 で続け、Rust が `SIGINT` で終わり、何も出さず、何も残さないときだけ。
    ほかの形は、終わり方が旧新で同じでなければ問題にする。"""
    problems = []
    if new[0] != -2:
        problems.append('Rust が SIGINT で終わらない(終了コード %s)' % new[0])
    if new[1]:
        problems.append('Rust が標準出力へ %d バイトを書いた' % len(new[1]))
    if new[3]:
        problems.append('Rust がロックか保存ファイルを残した: %s' % sorted(new[3]))
    if not inside:
        problems.append('旧版の注入が、読み込みの間の外')
    if old[0] == -2:
        if (old[1], last_line(old[2]), old[3]) != (new[1], last_line(new[2]), new[3]):
            problems.append('SIGINT での終わり方が違う 旧 %d バイト・%s・%s / 新 %d バイト・%s・%s' % (
                len(old[1]), last_line(old[2]), sorted(old[3]), len(new[1]), last_line(new[2]), sorted(new[3])))
        return problems, False
    lines = old[2].splitlines()
    if old[0] != 0:
        problems.append('旧版の終わり方が、SIGINT でも決めた例外でもない(終了コード %s)\n旧 %s' % (old[0], short(old[2])))
    else:
        if not any(line.startswith(IGNORED) for line in lines):
            problems.append('旧版が、`Exception ignored in` の行を出さずに終了コード 0 で続けた\n旧 %s' % short(old[2]))
        if not any(line.rstrip(b': ') == b'KeyboardInterrupt' for line in lines):
            problems.append('旧版が、`KeyboardInterrupt` の行を出さずに終了コード 0 で続けた\n旧 %s' % short(old[2]))
        if old[1] != plain:
            problems.append('旧版が終了コード 0 で続けたのに、標準出力が SIGINT の無いときと違う(%d バイト / %d バイト)' % (len(old[1]), len(plain)))
    return problems, not problems


ERROR_OPS = [['mkdir', 'state']]
FIXED_WIDTH = {'COLUMNS': '80', 'LINES': '24'}
BUFFERINGS_BY_NAME = (('', {}), (' PYTHONUNBUFFERED=1', {'PYTHONUNBUFFERED': '1'}))


def load_interrupt_cases():
    return [{'name': 'K:strace 読み込みの間の SIGINT %s%s%s' % (label, width_name, buffering_name), 'ops': ops, 'argv': argv, 'env': dict(width, **buffering)}
            for label, ops, argv in (('resolve', BASE_OPS, FULL_ARGV), ('--bind', BASE_OPS, bind_args()), ('--help', [], ['--help']), ('使い方の誤り', [], ['--bogus']))
            for width_name, width in (('', {}), (' COLUMNS・LINES あり', FIXED_WIDTH)) for buffering_name, buffering in BUFFERINGS_BY_NAME]


# 衝突する位置だけに使う、回数をずらす差し込みの数(`TestHooks::padding`)。狙うスレッド(`main` か `body`)の側の、`mmap`・`munmap`・`rt_sigaction` の回数を増やす。
PADDING = 64
# 記憶域の確保と解放の系呼出し。
MEMORY_CALLS = ('mmap', 'munmap', 'brk', 'mremap')


class MissingWait(Mismatch):
    """記録に、主スレッドの `join` の待ちが無い。本体のスレッドが先に終わると、待たずに進むので、混んだ機械でまれに起きる。
    記録し直してよいのは、この理由だけ(`Shots.observe`)。"""


class Shots:
    """記録した位置の一覧(`windows`)の 1 つずつに、`SIGINT` を 1 回入れて流す。並べて流せるように、木を `WORKERS` 本に分ける(`--bind` は保存ファイルを作る)。
    `sides` は、側の名前から (旧新のどちらか, 足す環境変数)。`windows(側, 記録, 木)` は、区間の名前から行の番号の並びへの辞書を返す。
    記録と注入の回は、標準入出力の向き先を同じ(パイプ)にする。`SIGINT` を止めない、ふつうの起動で流す。
    どちらの回も、アドレスの乱数化を止めて流す(`no_randomize`)。共有ライブラリが 64KiB にそろえてある機械(arm64)では、動的リンカが前後の余りを
    `munmap` で返す回数と大きさが、置かれたアドレスで変わり、記録と注入の回の並びがそろわない。
    Rust はスレッドが 2 本あり、strace の `when=` はスレッドごとに数えるので、同じ番号がもう 1 本に先に当たる位置がある(`collides`)。
    その位置だけは、回数をずらす差し込み(検査専用の環境変数 `DEV_WORKFLOW_R4L_TEST_PADDING`)を、狙うスレッドの側に入れた起動で流す。環境変数の大きさで、記憶域の確保の回数が変わりうるので、
    ほかの位置も、何もしない同じ大きさの指定(`none`)を入れてそろえる。差し込みを入れても、注入なしの結果と、区間の系呼出しの並びが同じ
    ことを確かめる(`shifted`)。どの位置も、狙ったスレッドの狙った系呼出しに当たったことを、注入の回の記録で確かめる(`hit_line`)。"""

    def __init__(self, runner, case, sides, windows):
        self.runner, self.name, self.sides, self.windows = runner, case['name'], sides, windows
        self.trees, self.recorded, self.plains, self.padded = [], {}, {}, itertools.count()
        try:
            for _index in range(WORKERS):
                self.trees.append(WriteTree(runner, case))
            with ThreadPoolExecutor(WORKERS) as pool:
                list(pool.map(lambda tree: [self.record(tree, side) for side in sides], self.trees))
            for side in sides:
                self.check_untouched(self.trees[0], side)
        except BaseException:
            self.close()
            raise

    def close(self):
        for tree in self.trees:
            tree.close()

    def launch(self, tree, side, strace_args, padding='none'):
        """1 回流す。戻りは (終了コード, 標準出力, 標準エラー, 残ったファイル) と、対象の起動の後の記録。"""
        who, extra = self.sides[side]
        result = self.runner.run(who, dict(tree.case, env=dict(tree.case['env'], **extra), no_randomize=True, padding=padding if who == 'new' else None),
                                 tree.root, strace_args)
        after = tree_state(tree.root)
        files = created_files(tree.before, after)
        remove_created(tree.before, after)
        if tree_state(tree.root) != tree.before:
            raise Mismatch('%s: %s の実行が入力を変えた' % (self.name, side))
        return result[:3] + (files,), trace.after_last_execve(trace.join_unfinished(result[3] or []))

    def observe(self, tree, side, padding):
        """注入なしで 1 回流す。戻りは (結果, 記録, 区間)。`join` の待ちが無い記録だけは、`LOAD_ATTEMPTS` 回まで記録し直す。ほかの問題は、すぐ不合格にする。"""
        for attempt in range(1, LOAD_ATTEMPTS + 1):
            plain, lines = self.launch(tree, side, ['-e', 'trace=all'], padding)
            problems = mask_problems(lines) if self.sides[side][0] == 'new' else []
            if problems:
                raise Mismatch('%s %s: %s' % (self.name, side, '; '.join(problems)))
            try:
                return plain, lines, self.windows(side, lines, tree.root)
            except MissingWait:
                if attempt == LOAD_ATTEMPTS:
                    raise

    def record(self, tree, side, padding='none'):
        plain, lines, windows = self.observe(tree, side, padding)
        self.recorded[id(tree), side, padding] = lines, windows
        if padding == 'none':
            self.plains[id(tree), side] = plain
        elif plain != self.plains[id(tree), side]:
            raise Mismatch('%s %s: 回数をずらす差し込みで、注入なしの結果が変わった' % (self.name, side))

    def check_untouched(self, tree, side):
        """差し込みの指定(`none`)が、指定の無い起動の動きを変えないこと: 結果と、記憶域の確保と解放を除いた区間の系呼出しの並びが同じ。"""
        if self.sides[side][0] == 'old':
            return
        plain, lines, seen = self.observe(tree, side, None)
        both = [[[load_signature(source[index]) for index in windows[name] if trace.parse_line(source[index])[0] not in MEMORY_CALLS] for name in sorted(windows)]
                for source, windows in ((lines, seen), self.recorded[id(tree), side, 'none'])]
        if plain != self.plains[id(tree), side] or both[0] != both[1]:
            raise Mismatch('%s %s: 回数をずらす差し込みの指定で、動きが変わった' % (self.name, side))

    def plain(self, side):
        """最初の木の、注入なしの結果。"""
        return self.plains[id(self.trees[0]), side]

    def canonical(self, tree, side, result):
        """標準出力と残ったファイルは、木のパスから決まる値を含む。その木の注入なしの結果と同じなら、最初の木の注入なしの結果に置き換える(どの木の結果も同じ値で比べるため)。"""
        (_code, out, _err, made), first = self.plains[id(tree), side], self.plain(side)
        return result[0], first[1] if result[1] == out else result[1], result[2], first[3] if result[3] == made else result[3]

    def count(self, side, window):
        return len(self.recorded[id(self.trees[0]), side, 'none'][1][window])

    def shifted(self, tree, side, window, target):
        """回数をずらした起動の (記録, 狙う行の番号) と、ずらしたスレッド。区間の系呼出しの並びが、ずらさない起動と全部同じこと。狙うのは、その並びの同じ順番のもの。
        同じにならないか、まだ衝突するなら、1 つ目は None。"""
        padding = 'main' if main_thread(self.recorded[id(tree), side, 'none'][0], target) else 'body'
        if (id(tree), side, padding) not in self.recorded:
            self.record(tree, side, padding)
        both = []
        for one in ('none', padding):
            lines, windows = self.recorded[id(tree), side, one]
            both.append([((main_thread(lines, index), load_signature(lines[index])), index) for index in windows[window]])
        if [call for call, _index in both[0]] != [call for call, _index in both[1]]:
            return None, padding
        found = self.recorded[id(tree), side, padding][0], both[1][[index for _call, index in both[0]].index(target)][1]
        return None if collides(*found) else found, padding

    def shot(self, tree, job, count):
        """`job`(側, 区間, 順番)の系呼出しに入れて流す。戻りは (ラベル, 狙った行の (記録, 番号, 注入の回の記録, 木), 結果)。"""
        side, window, ordinal = job
        signature = None
        for _attempt in range(LOAD_ATTEMPTS):
            padding, found = 'none', None
            lines, windows = self.recorded[id(tree), side, 'none']
            if len(windows[window]) == count:
                found = lines, windows[window][ordinal]
            if found and collides(*found):
                found, padding = self.shifted(tree, side, window, found[1])
            if found:
                lines, target = found
                syscall, signature = trace.parse_line(lines[target])[0], load_signature(lines[target])
                result, shown = self.launch(tree, side, ['-e', 'trace=%s,%%file,write,close,rt_sigaction,rt_sigprocmask,clone' % syscall,
                                                         '-e', 'inject=%s:signal=SIGINT:when=%d' % (syscall, when_of(lines, target))], padding)
                if hit_line(lines, target, shown) is not None:
                    if padding != 'none':
                        next(self.padded)
                    return '%d %s' % (ordinal, signature[:160]), (lines, target, shown, tree.root), self.canonical(tree, side, result)
            for pad in ('none', 'main', 'body'):
                if (id(tree), side, pad) in self.recorded:
                    self.record(tree, side, pad)
        raise Mismatch('%s: 注入が狙った位置に当たらない(%s・%s %d 番目・%s。%d 回)' % (self.name, side, window, ordinal, signature, LOAD_ATTEMPTS))

    def run(self, windows):
        """`windows` の各 (側, 区間) のすべての位置を流す。戻りは、(側, 区間) から `shot` の戻りの並びへの辞書。"""
        counts = {key: self.count(*key) for key in windows}
        jobs = [key + (ordinal,) for key in windows for ordinal in range(counts[key])]

        def work(index):
            return [(job, self.shot(self.trees[index], job, counts[job[:2]])) for job in jobs[index::WORKERS]]
        with ThreadPoolExecutor(WORKERS) as pool:
            done = dict(pair for part in pool.map(work, range(WORKERS)) for pair in part)
        return {key: [done[key + (ordinal,)] for ordinal in range(counts[key])] for key in windows}


TRACEBACK = b'Traceback (most recent call last):'
RUNTIME_WARNING = re.compile(rb'\APython runtime initialized with LC_CTYPE=C [^\n]*\n')


def head_of(err):
    """標準エラーの、最初の `Traceback` より前(無ければ全部)。"""
    return err.split(TRACEBACK, 1)[0]


def runs_of(values):
    """続いた同じ値を 1 つにした並び。"""
    return [value for value, _group in itertools.groupby(values)]


def warning_head_problems(side, shots, warning):
    """読み込みの間の、標準エラーの頭: 空か、その起動で出る地域設定の警告の全部(`warning`。警告なしならいつも空)。位置の順に、空から警告へ、多くて 1 回だけ変わる。"""
    problems = ['%s %s: 最初の Traceback より前の標準エラーが、空でも警告の全部でもない: %s' % (side, shot[0], short(head_of(shot[2][2]), 300))
                for shot in shots if head_of(shot[2][2]) not in (b'', warning)]
    runs = runs_of(head_of(shot[2][2]) for shot in shots)
    if not problems and runs not in ([], [b''], [warning], [b'', warning]):
        problems.append('%s: 標準エラーの頭が、空から警告へ 1 回だけ変わる形でない(%s バイトの順)' % (side, [len(value) for value in runs]))
    return problems


def buffered_problems(side, calls, late, is_help):
    """読み込みの間の、出力を溜めた後(標準出力が全部)の位置の問題。`calls` は区間の系呼出しの行の並び、`late` は、溜めた後とした位置の番号。
    溜めた後があってよいのは `--help` だけ。溜め場所へ入れるのは文を作り終えてからなので、溜めた後の系呼出しは、端末の幅を見る最後の `ioctl` より後の、
    記憶域の確保と解放だけ。溜める前の位置が 1 つも無ければ問題にする。"""
    names = [trace.parse_line(line)[0] for line in calls]
    problems = []
    if late and not is_help:
        problems.append('%s: 読み込みの間なのに、標準出力が空でない位置がある: %s' % (side, late))
    if is_help and late:
        last = max((index for index, name in enumerate(names) if name == 'ioctl'), default=-1)
        problems += ['%s: 出力を溜める前の系呼出しなのに、標準出力が全部: %d %s' % (side, index, calls[index]) for index in late
                     if index <= last or names[index] not in MEMORY_CALLS]
    if len(late) >= len(calls):
        problems.append('%s: 読み込みの間に、出力を溜める前の位置が無い' % side)
    return problems


def split_by_output(side, shots, plain):
    """出力を溜める前と後に当たった位置に分ける。戻りは (前の並び, 後の並び, 問題)。標準出力は、前なら空、後なら注入なしと同じ全部で、前の後に後が続くこと。"""
    before, after, problems = [], [], []
    for shot in shots:
        output = shot[2][1]
        if output and output == plain:
            after.append(shot)
            continue
        if output:
            problems.append('%s %s: 標準出力が、空でも全部でもない(%d バイト / %d バイト)' % (side, shot[0], len(output), len(plain)))
        if after:
            problems.append('%s %s: 出力を溜めた後の位置なのに、標準出力が空' % (side, shot[0]))
        before.append(shot)
    return before, after, problems


def load_side_problems(side, who, found, plain, warning, is_help):
    """読み込みの間の、1 つの側の全位置(`Shots.run` の戻り)の問題。戻りは (溜める前の並び, 溜めた後の並び, 問題)。
    標準出力は、`--help` の溜めた後の位置(全部を書いてから `SIGINT` で終わる)のほかは、いつも空。標準エラーの頭も見る。"""
    # 旧版が終了コード 0 で続けた形(決めた例外)は、標準出力が全部でも、出力を溜めた後ではない。`load_interrupt_verdict` の判定へ回す。
    continued = [shot for shot in found if who == 'old' and shot[2][0] == 0]
    rest = [shot for shot in found if shot not in continued]
    early, late, problems = split_by_output(side, rest, plain)
    problems += warning_head_problems(side, rest, warning)
    problems += buffered_problems(side, [where[0][where[1]] for _label, where, _result in found], [found.index(shot) for shot in late], is_help)
    for label, _where, result in late:
        problems += interrupted_problems('%s %s' % (side, label), result, {})
    return early + continued, late, problems


def interrupted_problems(label, result, files, killed=None):
    """`SIGINT` で終わり、最後の行が `KeyboardInterrupt` で、残るファイルが `files` と同じこと。
    `killed` は、`SIGINT` を既定に戻した所で当たった(すぐ信号で終わり、何も書き足さない)ときの、標準エラーの全バイト。"""
    problems = []
    if result[0] != -2:
        problems.append('%s: SIGINT で終わらない(終了コード %s)' % (label, result[0]))
    elif killed is not None:
        if result[2] != killed:
            problems.append('%s: 既定に戻した所で当たったのに、標準エラーが注入なしと違う: %s' % (label, last_line(result[2])))
    elif last_line(result[2]) != ['KeyboardInterrupt']:
        problems.append('%s: 最後の行が KeyboardInterrupt でない: %s' % (label, last_line(result[2])))
    if result[3] != files:
        problems.append('%s: 残ったファイルが違う: %s / %s' % (label, sorted(result[3]), sorted(files)))
    return problems


def interrupt_case_skipped(name, counter):
    if not wanted(name):
        return True
    if mac_skip(name):
        counter.skipped.append(name)
        return True
    return False


def compare_load_interrupt(runner, case, counter, letter):
    name = case['name']
    if interrupt_case_skipped(name, counter):
        return
    sides = {'旧版': ('old', {}), 'Rust': ('new', {}), 'Rust(警告あり)': ('new', WARNING_ENV)}
    shots = Shots(runner, case, sides, lambda side, lines, root: {'load': load_window(sides[side][0], lines, root)})
    try:
        for side in sides:
            if not shots.count(side, 'load'):
                raise Mismatch('%s: 読み込みの間の両端が記録に無い(%s)' % (name, side))
        if not RUNTIME_WARNING.match(shots.plain('Rust(警告あり)')[2]):
            raise Mismatch('%s: 地域設定の警告が出ていない' % name)
        done = shots.run([(side, 'load') for side in sides])
        plain, is_help = shots.plain('旧版')[1], '--help' in case['argv']
        warning = RUNTIME_WARNING.match(shots.plain('Rust(警告あり)')[2]).group()
        problems, early, late = [], {}, {}
        for side, (who, _extra) in sides.items():
            found = done[side, 'load']
            early[side], late[side], wrong = load_side_problems(side, who, found, plain, warning if side == 'Rust(警告あり)' else b'', is_help)
            problems += wrong
        for side in ('Rust', 'Rust(警告あり)'):
            for label, where, _result in early[side]:
                if not load_hit('new', *where)[1]:
                    problems.append('%s %s: 注入が、処理を入れた所から最初の観察か write までの外' % (side, label))
        new_side = [('%s %s' % (side, label), result) for side in ('Rust', 'Rust(警告あり)') for label, _where, result in early[side]]
        for label, where, old in early['旧版']:
            inside = load_hit('old', *where)[1]
            # Rust のどの位置とも同じ終わり方であること(Rust の 1 つの位置だけの違いも見つける)。
            verdicts = [(new_label, load_interrupt_verdict(inside, old, new, plain)) for new_label, new in new_side]
            for new_label, (found, _exception) in verdicts:
                problems += ['旧 %s / %s: %s' % (label, new_label, problem) for problem in found]
            if verdicts and all(exception for _label, (_found, exception) in verdicts):
                counter.load_exceptions.append('%s %s' % (name, label))
        counter.load_positions[0] += len(done['旧版', 'load'])
        counter.load_positions[1] += len(done['Rust', 'load']) + len(done['Rust(警告あり)', 'load'])
        counter.load_after_output[0] += len(late['旧版'])
        counter.load_after_output[1] += len(late['Rust']) + len(late['Rust(警告あり)'])
        counter.shifted += next(shots.padded)
        add_write_result(counter, letter, name, problems, '')
    finally:
        shots.close()


# ---------------------------------------------------------------- 出力の前後の SIGINT

# 出力の前後の系呼出しの 1 つずつに `SIGINT` を入れる(溜める形では、fd への write は `flush_io` の 1 回)。
#   ① 最後の観察の後から、最初の write の直前まで(成功・`ERROR` の行): `SIGINT` で終わる。標準出力は、溜める前なら空、溜めた後なら全部。残る保存ファイルは旧版と同じ。
#   ② 最後の write から、`SIGINT` を既定に戻す `rt_sigaction` まで(`print` の中で書く形だけ。溜めた標準出力の `flush_io` の write は、`SIGINT` を捨てて続けるので
#      「書き込みの故障」の事例で比べる): `SIGINT` で終わる。旧版は、最後の write と `rt_sigaction` の 2 か所と比べる。
#   ③ `SIGINT` を既定に戻した後から、`exit_group` の直前まで(旧新とも): `SIGINT` で終わり、標準出力・標準エラー・残る保存ファイルは注入なしと同じ。Rust は、本体のスレッドが
#      信号を止める(`rt_sigprocmask` の `SIG_BLOCK`)前までと、主スレッドの `join` の待ちから後。主スレッドは `SIGINT` を止めているので、信号は保留になり、受け継いだ形へ戻す
#      `rt_sigprocmask` で届く。
#      本体のスレッドが信号を止めた後の系呼出しは除いて、数を出す: strace の注入はスレッド宛てなので、信号はスレッドと一緒に消える。実際の `SIGINT` はプロセス宛てで、
#      この間に届いたものは主スレッドの保留になり、主スレッドの位置の事例と同じ道を通る。`exit_group` も、戻らないので除く(旧新とも)。
#      `join` の 2 つ目の待ち(スレッドの番号が消えるのを待つ futex)は、時間しだいで有ったり無かったりするので、位置にも除いた数にも入れない。
def output_edge_cases():
    return [{'name': 'K:strace 出力の前後の SIGINT %s%s' % (label, buffering_name), 'ops': ops, 'argv': argv, 'env': dict(buffering),
             'before': label in ('resolve', '--bind', 'ERROR の行'), 'after': bool(buffering) or label in ('ERROR の行', '使い方の誤り')}
            for label, ops, argv in (('resolve', BASE_OPS, FULL_ARGV), ('--bind', BASE_OPS, bind_args()), ('ERROR の行', ERROR_OPS, NONE_ARGV),
                                     ('--help', [], ['--help']), ('使い方の誤り', [], ['--bogus']))
            for buffering_name, buffering in BUFFERINGS_BY_NAME]


def edge_windows(who, lines, root):
    """3 つの区間の行の番号。③ の、信号を止めた後と `exit_group`(数だけを数える)は `除外`。"""
    units = trace.unit_positions(lines, root, False)
    outputs = [index for unit, index in units if is_output(unit)]
    if not outputs:
        raise Mismatch('出力の write が記録に無い(%s)' % who)
    seen = [index for unit, index in units if not is_output(unit) and index < outputs[0] and unit[1] != '/' and trace.in_scope(unit[1], root)]
    default = next((index for index in range(outputs[-1], len(lines)) if SIGINT_DEFAULT.search(lines[index])), None)
    if default is None:
        raise Mismatch('SIGINT を既定に戻す rt_sigaction が記録に無い(%s)' % who)
    last_seen = seen[-1] if seen else None
    after = thread_calls(lines, outputs[-1], default + 1)
    windows = {'前': thread_calls(lines, last_seen, outputs[0])[1:] if last_seen is not None else [], '後': after if who == 'new' else [after[0], after[-1]]}
    rest = thread_calls(lines, default, len(lines))[1:]
    if who == 'new':
        block = next((index for index in rest if re.search(r'\brt_sigprocmask\(SIG_BLOCK', lines[index])), None)
        if block is None:
            raise Mismatch('本体のスレッドの終わりの rt_sigprocmask が記録に無い')
        # `join` の 1 つ目の待ちは `FUTEX_WAIT_PRIVATE`。2 つ目(`FUTEX_WAIT`)だけの記録は、1 つ目が無い記録と同じに扱う。
        futexes = [index for index in thread_calls(lines, 0, len(lines)) if trace.parse_line(lines[index])[0] == 'futex']
        wait = next((index for index in futexes if 'FUTEX_WAIT_PRIVATE' in lines[index]), None)
        if wait is None:
            raise MissingWait('主スレッドの join の待ちが記録に無い')
        joined = [index for index in thread_calls(lines, 0, len(lines)) if index >= wait and (index == wait or index not in futexes)]
        stopped, rest = [index for index in rest if index >= block], [index for index in rest if index < block] + joined
    else:
        stopped = []
    windows['既定'] = [index for index in rest if trace.parse_line(lines[index])[0] != 'exit_group']
    windows['除外'] = stopped + [index for index in rest if index not in windows['既定']]
    return windows


def edge_head_problems(window, old, new):
    """出力の前後の、最初の `Traceback` より前の標準エラー(位置の順の並び)が、旧版の同じ所と同じこと(続いた同じ値は 1 つに数える)。"""
    old, new = runs_of(old), runs_of(new)
    if old == new:
        return []
    return ['%s: 最初の Traceback より前の標準エラーの並びが違う 旧 %s / 新 %s' % (window, [short(value, 80) for value in old], [short(value, 80) for value in new])]


def compare_output_edges(runner, case, counter, letter):
    name = case['name']
    if interrupt_case_skipped(name, counter):
        return
    sides = {'旧版': ('old', {}), 'Rust': ('new', {})}
    shots = Shots(runner, case, sides, lambda side, lines, root: edge_windows(sides[side][0], lines, root))
    try:
        wanted_windows = (['前'] if case['before'] else []) + (['後'] if case['after'] else [])
        done = shots.run([(side, window) for window in wanted_windows + ['既定'] for side in sides])
        old_plain, new_plain = shots.plain('旧版'), shots.plain('Rust')
        problems = []
        if old_plain != new_plain:
            problems.append('注入なしの結果が旧新で違う')
        # `--bind` は、この区間より前に保存を終えている。残る物は、旧新とも、注入なしと同じ。
        files = old_plain[3]
        for window in wanted_windows:
            for side in sides:
                found = done[side, window]
                if window == '前' and side == 'Rust' and not found:
                    problems.append('最後の観察の後から最初の write までの系呼出しが、Rust に無い')
                before, late, wrong = split_by_output(side, found, old_plain[1])
                problems += wrong
                for label, where, result in before + late:
                    killed = old_plain[2] if SIGINT_DEFAULT.search(where[0][where[1]]) else None
                    problems += interrupted_problems('%s %s %s' % (window, side, label), result, files, killed)
                if window == '後' and before and old_plain[1]:
                    problems.append('%s: write の後なのに、標準出力が全部でない位置がある' % side)
                counter.edge_positions[window][0 if side == '旧版' else 1] += len(found)
            problems += edge_head_problems(window, *([head_of(shot[2][2]) for shot in done[side, window]] for side in sides))
        for side in sides:
            if not done[side, '既定']:
                problems.append('%s: 既定に戻した後の位置が無い' % side)
            for label, _where, result in done[side, '既定']:
                if result != (-2,) + old_plain[1:]:
                    problems.append('既定 %s %s: SIGINT での終わり方が違う(終了コード %s・標準出力 %d バイト・標準エラー %d バイト・%s)' % (
                        side, label, result[0], len(result[1]), len(result[2]), sorted(result[3])))
            counter.edge_positions['既定'][0 if side == '旧版' else 1] += len(done[side, '既定'])
            counter.edge_excluded[0 if side == '旧版' else 1] += shots.count(side, '除外')
        counter.shifted += next(shots.padded)
        add_write_result(counter, letter, name, problems, '')
    finally:
        shots.close()


# ---------------------------------------------------------------- SIGINT を止めた起動

# 呼ぶ側が `SIGINT` を止めて起動する形(止めと保留は `exec` で受け継がれる)。旧版は止めをそのままにするので、保留があっても終わりまで届かない。
HOLDS = (('止めない', {}), ('止める', {'sigint_blocked': True}), ('止めて保留 1 つ', {'sigint_blocked': True, 'sigint_pending': True}))


def held_cases():
    return [{'name': 'K:止めた SIGINT %s %s' % (label, hold), 'ops': ops, 'argv': argv, **spec}
            for label, ops, argv in (('resolve', BASE_OPS, FULL_ARGV), ('--help', [], ['--help']), ('--bind', BASE_OPS, bind_args())) for hold, spec in HOLDS[1:]]


def mask_cases():
    return [{'name': 'K:strace 信号の止め方 %s %s' % (label, hold), 'ops': ops, 'argv': argv, **spec}
            for label, ops, argv in (('resolve', BASE_OPS, FULL_ARGV), ('--help', [], ['--help'])) for hold, spec in HOLDS]


def run_and_clean(tree, who, case, strace_args=None):
    """1 回流し、作ったファイルを消す。戻りは (終了コード, 標準出力, 標準エラー, 残ったファイル) と記録。"""
    result = tree.runner.run(who, case, tree.root, strace_args)
    after = tree_state(tree.root)
    files = created_files(tree.before, after)
    remove_created(tree.before, after)
    if tree_state(tree.root) != tree.before:
        raise Mismatch('%s: %s の実行が入力を変えた' % (case['name'], who))
    return result[:3] + (files,), result[3]


def held_problems(plain, old, new):
    """`SIGINT` を止めた起動の問題。旧新とも、`SIGINT` の無いふつうの起動(`plain`。旧版)と、終了コード・標準出力・標準エラー・残ったファイルが同じ。"""
    return ['%s: ふつうの起動と違う(終了コード %s / %s・標準出力 %d / %d バイト・標準エラー %s・%s)' % (
        who, result[0], plain[0], len(result[1]), len(plain[1]), short(result[2], 200), sorted(result[3]))
        for who, result in (('旧版', old), ('Rust', new)) if result != plain]


def compare_held(runner, case, counter, letter):
    """止めた起動の結果(`held`)。`strace` の事例は、Rust の記録の止め方も見る(`mask_problems`)。"""
    name = case['name']
    if interrupt_case_skipped(name, counter):
        return
    tree = WriteTree(runner, case)
    try:
        traced = name.startswith('K:strace')
        plain, _ = run_and_clean(tree, 'old', dict(tree.case, sigint_blocked=False, sigint_pending=False))
        old, _ = run_and_clean(tree, 'old', tree.case)
        new, lines = run_and_clean(tree, 'new', tree.case, ['-e', 'trace=all'] if traced else None)
        problems = held_problems(plain, old, new)
        if traced:
            problems += mask_problems(trace.after_last_execve(trace.join_unfinished(lines)), '[INT]' if case.get('sigint_blocked') else '[]')
        add_write_result(counter, letter, name, problems, '')
    finally:
        tree.close()


# ---------------------------------------------------------------- 事例の一覧

def letter_of(name):
    if name.startswith('書き出しの失敗'):
        return 'I'
    if name.startswith(('刻み', 'リンクの連鎖')) or '入れ子' in name or '桁' in name:
        return 'D'
    if name.startswith(('保存ファイル', '保存済み')):
        return 'F'
    if name.startswith(('Stop', '.git のファイル', 'commondir')):
        return 'C'
    return 'B'


def state_ops(root, ops):
    """手順の中の `@` を、状態の置き場の名前(`common` のパスの SHA-256 の先頭 16 桁。最初の `repo` の手順の `.git`)に置き換える。"""
    repos = [op[1] for op in ops if op[0] == 'repo']
    name = repos[0] if repos else 'r'
    state_id = hashlib.sha256(os.path.join(root, name, '.git').encode()).hexdigest()[:16]
    return [[op[0], op[1].replace('@', state_id)] + list(op[2:]) if len(op) > 1 and isinstance(op[1], str) else op for op in ops], state_id


def tokens(case_hex):
    return [bytes.fromhex(h).decode('utf-8', 'surrogateescape') for h in case_hex]


def arg_cases():
    """事例 A: 引数と help(`COLUMNS`・桁の上限・`PYTHONOPTIMIZE`・端末の幅)。"""
    cases = []
    for item in ARGGEN.build_cases(60, 1):
        env = {}
        columns = item.get('columns')
        if isinstance(columns, dict):
            columns = columns['text'] * columns['times']
        if columns is not None:
            env['COLUMNS'] = columns
        if item.get('max_digits') is not None:
            env['PYTHONINTMAXSTRDIGITS'] = item['max_digits']
        label = 'args %r %r' % (tokens(item['args']), (columns or '')[:12]) + (' 長さ%d' % len(columns) if columns is not None and len(columns) > 12 else '') + (' INTMAX=%s' % item['max_digits'] if item.get('max_digits') is not None else '')
        cases.append({'name': label, 'ops': [], 'argv': tokens(item['args']), 'env': env})
    for value in ('2', '1', 'abc', '', '0'):
        for args in (['-h'], ['--bogus']):
            cases.append({'name': 'PYTHONOPTIMIZE=%s %s' % (value, args[0]), 'ops': [], 'argv': args, 'env': {'PYTHONOPTIMIZE': value}})
    return cases


def terminal_cases():
    """端末の幅: 標準出力に疑似端末をつなぎ(窓の幅 0 と、80 桁と `usage:` の折り返しが違う幅)、使い方の誤りを出す。"""
    return [{'name': 'pty width %d' % width, 'ops': [], 'argv': ['--bogus'], 'env': {}, 'stdout': 'pty:%d' % width}
            for width in (0, 40, 100)]


def scenario_cases():
    return [dict(c, letter=letter_of(c['name'])) for c in GEN.scenarios()]


def clock_cases():
    """事例 E: 台本の時計で、期限ちょうど・期限を越えた時刻を両方に同じに与え、時計を読んだ回数も比べる。"""
    base = [['repo', 'r'], ['mkdir', 'state']]
    full = ['--repo', '{ROOT}/r', '--state-base', '{ROOT}/state']
    over = 5.0000001
    cases = []
    for label, clock in (('期限ちょうど', [0.0, 5.0]), ('期限を越えた', [0.0, over]), ('2 回目で越える', [0.0, 1.0, 9.0]),
                         ('小数の足し算', [0.1, 5.1]), ('負の時刻', [-3.0, 1.5])):
        cases.append({'name': 'clock ' + label, 'ops': base, 'argv': full, 'env': {}, 'hooks': {'clock': clock}})
    # `--bind` の 2 つ目の `Observation` は、作り直した時刻 + 5 秒が期限(刻みと期限は数え直す)。resolve の刻みの数(旧版の計装で数える)の後に、
    # 2 つ目の `Observation` を作る時刻(10.0)と、その後の刻みで読む時刻を与える。最初の `Observation` の期限(5.0)を越える時刻でも、2 つ目の期限の内なら通る。
    bind = bind_args()
    for label, after, code, expect in (('期限ちょうど', [10.0, 15.0], 0, None), ('期限を越えた', [10.0, over + 10.0], 20, '起動前の管理パス検査が上限を超えた'.encode()),
                                       ('最初の期限を越えて 2 つ目の内', [10.0, 12.0], 0, None), ('小数の足し算', [0.1, 5.1], 0, None)):
        case = {'name': 'clock bind ' + label, 'ops': base, 'argv': bind, 'env': {}, 'clock_after_resolve': after, 'expect_code': code}
        if expect:
            case['expect'] = expect
        cases.append(case)
    # 513 回目の刻みでは時計を読まない。
    cases.append({'name': 'clock 513 回目', 'ops': [['nest', 'n', 51, 'r', True], ['nest', 'm', 49, 's']],
                  'argv': ['--repo', {'nested': ['n', 51, 'r']}, '--state-base', {'nested': ['m', 49, 's']}], 'env': {}, 'hooks': {'clock': [0.0, 1.0]}})
    cases.append({'name': 'clock 512 回目', 'ops': [['nest', 'n', 50, 'r', True], ['nest', 'm', 50, 's']],
                  'argv': ['--repo', {'nested': ['n', 50, 'r']}, '--state-base', {'nested': ['m', 50, 's']}], 'env': {}, 'hooks': {'clock': [0.0, 1.0]}})
    return cases


def state_id_of(root, repo='rep'):
    """状態の置き場の名前(`common` のパスの SHA-256 の先頭 16 桁)。`repo` は、根の直下の作業ツリーの名前。"""
    return hashlib.sha256(os.path.join(root, repo, '.git').encode()).hexdigest()[:16]


def swap(op, suffix, nth, effects_of):
    """`hooks` の関数: 根が決まってから、効果のパスを作る。`suffix` の `@` は、状態の置き場の名前に置き換える。
    空の `suffix`(パスの無い呼出し。`fsync` など)は、`suffix_hex` を付けない(付けると、パスの無い呼出しは数えられず、規則が働かない)。"""
    def make(root):
        rule = {'op': op, 'nth': nth, 'phase': 'after', 'effects': effects_of(root)}
        if suffix:
            rule['suffix_hex'] = suffix.replace(b'@', state_id_of(root).encode()).hex()
        return {'rules': [rule]}
    return make


def hx(path):
    return os.fsencode(path).hex()


# 差し込みの事例が、旧版で止まるはずの文(Stop の文の字面)。差し込みが狙った所に当たったことを、旧版の出力で確かめる。
CHANGED_POINTER = '管理先を示すファイルが検査中に変わった'.encode()
CHANGED_READ = '管理先を示すファイルが読取中に変わった'.encode()
CHANGED_PARENT = '管理パスの親が検査中に変わった'.encode()
CHANGED_CHECK = '起動前の管理パスが検査中に変わった'.encode()
CHANGED_LOCK = '保存状態のロックが検査中に変わった'.encode()
PARENT_NOT_DIR = '管理パスの親が通常ディレクトリでない'.encode()
CONTROL_NOT_FILE = '保存状態の制御ファイルが通常ファイルでない'.encode()
NOT_GIT = '指定した場所に Git の管理入口が無い'.encode()


def swap_cases():
    """事例 G: 検査中の差し替え(検査専用の差し込み)。各事例は、旧版が止まるはずの文(`expect`)を持つ。差し込みが働いた回数も、旧新とも 1 以上を必須にする(`compare_case`)。"""
    wt = [['mkdir', 'w'], ['file', 'w/.git', '6769746469723a202e2e2f61646d0a'], ['mkdir', 'adm'], ['mkdir', 'state']]
    wtargv = ['--repo', '{ROOT}/w', '--state-base', '{ROOT}/state']
    repo = [['repo', 'rep'], ['mkdir', 'st']]
    ra = ['--repo', '{ROOT}/rep', '--state-base', '{ROOT}/st']
    out = []

    def at(root, rel):
        return os.path.join(root, rel.replace('@', state_id_of(root)))

    def rm_fifo(rel):
        return lambda root: [{'kind': 'remove', 'path_hex': hx(at(root, rel))}, {'kind': 'mkfifo', 'path_hex': hx(at(root, rel))}]

    def replace_dir(rel):
        return lambda root: [{'kind': 'rename', 'from_hex': hx(at(root, rel)), 'to_hex': hx(at(root, rel + '.old'))},
                             {'kind': 'mkdir', 'path_hex': hx(at(root, rel))}]

    def rewrite(rel, data):
        return lambda root: [{'kind': 'write_file', 'path_hex': hx(at(root, rel)), 'data_hex': data.hex()}]
    out.append(('.git のファイルを FIFO へ', wt, wtargv, swap('stat', b'.git', 1, rm_fifo('w/.git')), CHANGED_POINTER))
    out.append(('.git のファイルを書き換え', wt, wtargv, swap('open', b'.git', 1, rewrite('w/.git', b'gitdir: ../adm!!\n')), CHANGED_POINTER))
    cd = [['mkdir', 'common'], ['repo', 'rep'], ['file', 'rep/.git/commondir', '2e2e2f2e2e2f636f6d6d6f6e0a'], ['mkdir', 'st']]
    out.append(('commondir を FIFO へ', cd, ra, swap('stat', b'commondir', 1, rm_fifo('rep/.git/commondir')), CHANGED_POINTER))
    out.append(('commondir を書き換え', cd, ra, swap('open', b'commondir', 1, rewrite('rep/.git/commondir', b'../../common!\n')), CHANGED_POINTER))
    out.append(('管理先全体を差し替え', wt, wtargv, swap('stat', b'adm', 1, replace_dir('adm')), CHANGED_PARENT))
    # 1 回目の `rep` の `stat` は `realpath` が行う(観察の前)。差し替えは、観察が始まる前の出来事で、止まらない。差し替えた先の空のフォルダは「Git の管理入口が無い」になる。
    out.append(('親フォルダを差し替え', repo, ra, swap('stat', b'rep', 1, replace_dir('rep')), NOT_GIT))
    # 観察の中の `stat`(2 回目)の後に差し替えると、開いた先と `stat` した先の同一性が違う。
    out.append(('親フォルダを検査中に差し替え', repo, ra, swap('stat', b'rep', 2, replace_dir('rep')), CHANGED_PARENT))
    out.append(('状態の置き場を差し替え', repo + [['mkdir', 'st/@']], ra, swap('stat', b'@', 1, replace_dir('st/@')), CHANGED_PARENT))
    lock = repo + [['mkdir', 'st/@'], ['file', 'st/@/lock', '']]
    out.append(('lock を FIFO へ', lock, ra, swap('stat', b'lock', 1, rm_fifo('st/@/lock')), CHANGED_LOCK))
    out.append(('lock を書き換え', lock, ra, swap('open', b'lock', 1, rewrite('st/@/lock', b'x')), CHANGED_LOCK))
    exp = []
    for key in ('top', 'repo_admin', 'common', 'management_sha256'):
        exp += ['--expect-' + key.replace('_', '-'), {'expect': key, 'repo': 'rep', 'state': 'st'}]
    bargv = ra + ['--bind'] + exp
    # 1 回目の `st` の `stat` は `realpath`、2 回目は `resolve` の観察、3 回目が `bind` の 2 つ目の観察。
    out.append(('bind の 2 つ目で親を差し替え', repo, bargv, swap('stat', b'st', 3, replace_dir('st')), CHANGED_PARENT))
    out.append(('bind の作成の後で差し替え', repo, bargv, swap('open', b'.json', 1, replace_dir('st')), CHANGED_CHECK))
    out.append(('bind の fsync の後で差し替え', repo, bargv, swap('fsync', b'', 1, replace_dir('st')), CHANGED_CHECK))
    # 親が、実体のフォルダではなくリンクへ変わる(`realpath` の後、観察の最初の `open` の前に差し替える): 「管理パスの親が通常ディレクトリでない」。
    def to_link(root):
        return {'rules': [{'op': 'open', 'nth': 1, 'phase': 'before', 'effects': [
            {'kind': 'rename', 'from_hex': hx(at(root, 'rep')), 'to_hex': hx(at(root, 'rep.old'))},
            {'kind': 'symlink', 'target_hex': hx(at(root, 'rep.old')), 'path_hex': hx(at(root, 'rep'))}]}]}

    # 管理先を示すファイルの読みの前に縮める: 「管理先を示すファイルが読取中に変わった」。
    def shrink(root):
        return {'rules': [{'op': 'read', 'nth': 1, 'phase': 'before', 'effects': [
            {'kind': 'write_file', 'path_hex': hx(at(root, 'w/.git')), 'data_hex': b'gitdir: ..'.hex()}]}]}
    # 管理先を示すファイルを、読み終えた後(2 回目の `read` の後)に、同じ長さで書き換える: 長さは同じで、版(時刻など)だけが変わる。
    def rewrite_after_read(root):
        return {'rules': [{'op': 'read', 'nth': 2, 'phase': 'after', 'effects': [
            {'kind': 'write_file', 'path_hex': hx(at(root, 'w/.git')), 'data_hex': b'gitdir: ../adm\n'.hex()}]}]}

    # 最後の `check` が見る所: 最初は無かった物が後から現れる・最初はあった物が後から消える・同じ名前のまま版が変わる。
    def create_commondir(root):
        # `commondir` は無いので、その `stat` は失敗し、「後」の差し込みは働かない。次の観察(状態の置き場の `stat`)の前に作る。
        return {'rules': [{'op': 'stat', 'suffix_hex': state_id_of(root).encode().hex(), 'nth': 1, 'phase': 'before', 'effects': [
            {'kind': 'write_file', 'path_hex': hx(at(root, 'rep/.git/commondir')), 'data_hex': b'../../common\n'.hex()}]}]}

    def remove_last_verified(root):
        return {'rules': [{'op': 'stat', 'suffix_hex': b'last-verified.json'.hex(), 'nth': 1, 'phase': 'after', 'effects': [
            {'kind': 'remove', 'path_hex': hx(at(root, 'st/@/last-verified.json'))}]}]}

    def rewrite_last_verified(root):
        return {'rules': [{'op': 'stat', 'suffix_hex': b'last-verified.json'.hex(), 'nth': 1, 'phase': 'after', 'effects': [
            {'kind': 'write_file', 'path_hex': hx(at(root, 'st/@/last-verified.json')), 'data_hex': b'{"a":1}'.hex()}]}]}

    # `lock` を、`lock_is_held` が通った後の 2 回目の `stat`(状態の置き場の制御ファイルの確かめ)の前に、フォルダへ替える。
    def lock_to_directory(root):
        return {'rules': [{'op': 'stat', 'suffix_hex': b'lock'.hex(), 'nth': 2, 'phase': 'before', 'effects': [
            {'kind': 'remove', 'path_hex': hx(at(root, 'st/@/lock'))}, {'kind': 'mkdir', 'path_hex': hx(at(root, 'st/@/lock'))}]}]}
    out.append(('親をリンクへ差し替え', repo, ra, to_link, PARENT_NOT_DIR))
    out.append(('管理先のファイルを読む前に縮める', wt, wtargv, shrink, CHANGED_READ))
    out.append(('管理先のファイルを読んだ後に同じ長さで書き換え', wt, wtargv, rewrite_after_read, CHANGED_READ))
    out.append(('commondir を後から作る', repo, ra, create_commondir, CHANGED_CHECK))
    out.append(('last-verified.json を後から消す', repo + [['mkdir', 'st/@'], ['file', 'st/@/last-verified.json', '7b7d']], ra, remove_last_verified, CHANGED_CHECK))
    out.append(('last-verified.json を後から書き換え', repo + [['mkdir', 'st/@'], ['file', 'st/@/last-verified.json', '7b7d']], ra, rewrite_last_verified, CHANGED_CHECK))
    out.append(('lock を 2 回目の stat の前にフォルダへ', lock, ra, lock_to_directory, CONTROL_NOT_FILE))
    cases = []
    for label, ops, argv, hooks, expect in out:
        cases.append({'name': 'swap ' + label, 'ops': ops, 'argv': argv, 'env': {}, 'hooks': hooks, 'timeout': 30, 'expect': expect})
    return cases


def budget_cases():
    """事例 D: 刻みの境目。`.git` のファイルが 8193 バイト(読みが 3 回で、刻みの総数が奇数になる)の作業場所で、`--repo` の深さを 1 つずつ変え、
    512 回目・513 回目の前後を通す。"""
    cases = []
    # 刻みの総数は 6t + 4k + 11(t は `--repo` の要素の数、k は `--state-base` の要素の数)。前提: `.git` がファイル(8193 バイト。読みが 3 回)の作業場所。
    # (`.git` がフォルダなら、読みが無く 4k + 6t + 12。`gen_scenarios.py` の同じ式。)k = 4 で、t = 81 が 513 回になる。
    for depth in range(78, 85):
        cases.append({'name': 'D:刻み .git のファイル 8193 バイト 深さ %d' % depth, 'ops': [['nest', 'n', depth, 'w', 'gitfile'], ['nest', 'm', 4, 'state']],
                      'argv': ['--repo', {'nested': ['n', depth, 'w']}, '--state-base', {'nested': ['m', 4, 'state']}], 'env': {}})
    return cases


# ---------------------------------------------------------------- 事例 D: 刻みの境目(全部の所)

BOUNDARY_FILE = FIXTURES / 'd-boundary.json'
BOUNDARY_KINDS = ('plain', 'gitfile', 'commondir', 'bound', 'bindf', 'marks', 'gitmarks', 'notgit', 'bind', 'bindmid')
# 状態の置き場の中身(`lock`・中断の印・`inflight` のフォルダと中のファイル・`last-verified.json`)。
STATE_ENTRIES = [['file', 'lock', ''], ['file', 'stop-mark.md', '78'], ['mkdir', 'inflight'], ['file', 'inflight/meta', '6d'],
                 ['file', 'inflight/base.json', '7b7d'], ['file', 'last-verified.json', '7b7d']]


def boundary_template(kind, t, k, partial=None):
    """刻みの境目の事例の木と引数。`t` は `--repo` の要素の数、`k` は `--state-base` の要素の数(`/` から数える)。
    kind: plain(`.git` のフォルダ)・gitfile(`.git` が 8193 バイトのファイル)・commondir(`commondir` が 8193 バイト)・bound(保存済み。`bind` を通して作る)・bindf(保存した記録の置き場所に 8193 バイトのファイル。深い置き場でも作れる)・
    marks(状態の置き場に `lock`・`inflight` など)・gitmarks(gitfile + marks)・notgit(`.git` が無い。祖先をたどる)・
    bind(`--bind`。`partial` 回までの `write` を 1 バイトずつに刻む)・bindmid(`--state-base` の途中の要素を、resolve の後に差し替えで置く)。"""
    repo, state = ['n', t, 'r'], ['m', k, 's']
    mode = {'gitfile': 'gitfile', 'gitmarks': 'gitfile', 'commondir': 'commondir', 'notgit': False}.get(kind, True)
    # bindmid: `--state-base` の最初の要素(`m`)が resolve の間は無く(`directory(missing=True)` が最初の欠けた段で止まるので、resolve の刻みは少ない)、
    # resolve の後、`bind` の 2 つ目の `Observation` を作る時計の読みの直後に、検査専用の差し込み(`rename`)で `stage` を `m` に置く。
    # 2 つ目の `Observation` の `directory` は、k 段のすべてを刻む(resolve の刻みの上限に縛られない)。
    ops = [['nest'] + repo + [mode], ['nest', 'stage', k, 's'] if kind == 'bindmid' else ['nest'] + state]
    if kind == 'bound':
        ops.append(['bindn', repo, state])
    if kind == 'bindf':
        ops.append(['bindfile', repo, state, 8193])
    if kind in ('marks', 'gitmarks'):
        ops.append(['statedir', repo, state, '' if kind == 'gitmarks' else '.git', STATE_ENTRIES])
    argv = ['--repo', {'nested': repo}, '--state-base', {'nested': state}]
    hooks = None
    if kind in ('bind', 'bindmid'):
        argv.append('--bind')
        for key in ('top', 'repo_admin', 'common', 'management_sha256'):
            argv += ['--expect-' + key.replace('_', '-'), {'expect': key, 'repo': repo, 'state': state}]
        if partial:
            # 最初の `partial` 回の `write` を 1 バイトずつにする(残りは 1 回で書く)。`write` の刻みの数を、細かく決めるため。
            hooks = {'rules': [{'op': 'write', 'nth': i, 'phase': 'before', 'effects': [{'kind': 'partial', 'bytes': 1}]}
                               for i in range(1, partial + 1)]}
    case = {'ops': ops, 'argv': argv, 'env': {}}
    if hooks is not None:
        case['hooks'] = hooks
    if kind == 'bindmid':
        def after_resolve(root, resolve_ticks):
            # 時計の読みは、resolve の `Observation` の作成(1)と刻み(resolve_ticks)の後の、`bind` の `Observation` の作成が resolve_ticks + 2 番目。
            return {'rules': [{'op': 'monotonic', 'nth': resolve_ticks + 2, 'phase': 'after', 'effects': [
                {'kind': 'rename', 'from_hex': os.fsencode(os.path.join(root, 'stage')).hex(), 'to_hex': os.fsencode(os.path.join(root, 'm')).hex()}]}]}
        case['hooks_after_resolve'] = after_resolve
    return case


def boundary_name(item):
    return 'D:境目 %s t=%d k=%d%s %s' % (item['kind'], item['t'], item['k'], ' P=%d' % item['partial'] if item.get('partial') else '', item['label'])


def boundary_cases():
    """固定の一覧(`d-boundary.json`。`gen_d_boundary.py` が旧版を計装して測った値)から、事例を作る。
    各事例は、刻みの 512 回目・513 回目が旧版のどの関数・どの行に当たるか(`s511`・`s512`)と、刻みの総数(`total`)を持つ。
    比較のたびに、旧版の計装で測り直して、固定値と同じことを確かめる(`probe_problems`)。513 回目があるなら旧版は上限で止まる。
    作り方は `loop_startup_fixtures/gen_d_boundary.py`(流し方・かかる時間・`--check` はその冒頭)。
    `--bind` の 2 つ目の `Observation` の directory(LS:59)と書く前の check(LS:282)は、`bindmid` の事例(resolve の間は `--state-base` の最初の要素が無く、resolve の刻みが
    少ない。resolve の後に差し替えで置く)で、512 回目・513 回目を確かめる(理由は `gen_d_boundary.py` の冒頭)。
    """
    if not BOUNDARY_FILE.exists():
        return []
    cases = []
    for item in json.loads(BOUNDARY_FILE.read_text(encoding='utf-8'))['cases']:
        case = boundary_template(item['kind'], item['t'], item['k'], item.get('partial'))
        case['name'] = boundary_name(item)
        # `--bind` の刻みは、2 つ目の `Observation` の分だけを数える(`Observation` ごとに数え直す)。resolve の分(連鎖に `resolve:` を含む)は外す。
        case['boundary'] = {'s511': item['s511'], 's512': item['s512'], 'total': item['total'],
                            'phase': 'bind' if item['kind'] in ('bind', 'bindmid') else 'all'}
        if item['s512'] is not None:
            case['expect'] = '起動前の管理パス検査が上限を超えた'.encode()
            case['expect_code'] = 20
        else:
            case['expect_code'] = item['code']
        cases.append(case)
    return cases


def io_cases():
    """事例 I: 標準入出力の故障(T の境目・`PYTHONUNBUFFERED`・ディレクトリ・`ulimit -f`)。"""
    cases = []
    base = [['repo', 'r'], ['mkdir', 'state']]
    full = ['--repo', '{ROOT}/r', '--state-base', '{ROOT}/state']
    for value in ('', '0', '00', '1', 'abc', '-1'):
        for target in ('full', 'closedpipe'):
            # `/dev/full` は Linux だけ(名前の接頭辞 `I:full`)。読み手のいないパイプは Mac でも流れる(`I:pipe`)。
            cases.append({'name': 'I:%s PYTHONUNBUFFERED=%r %s' % ('full' if target == 'full' else 'pipe', value, target), 'ops': base, 'argv': full,
                          'env': {'PYTHONUNBUFFERED': value}, 'stdout': target})
    cases.append({'name': 'I:full ERROR 行を /dev/full へ', 'ops': [['mkdir', 'state']], 'argv': ['--repo', '{ROOT}/none', '--state-base', '{ROOT}/state'],
                  'env': {}, 'stderr': 'full'})
    cases.append({'name': 'I:full help を /dev/full へ', 'ops': [], 'argv': ['--help'], 'env': {'PYTHONUNBUFFERED': '1'}, 'stdout': 'full'})
    cases.append({'name': 'I:full usage を /dev/full へ', 'ops': [], 'argv': ['--bogus'], 'env': {'PYTHONUNBUFFERED': '1'}, 'stderr': 'full'})
    for where in ('stdin', 'stdout', 'stderr'):
        cases.append({'name': 'I:dir %s がディレクトリ' % where, 'ops': base, 'argv': full, 'env': {}, where: 'dir:/tmp'})
    # 標準入出力の初期化の失敗(`init_sys_streams`)の診断は、旧 Python が `SIGPIPE` を無視にした後に書く。標準エラーが読み手のいないパイプでも、
    # 受け継いだ `SIGPIPE` が既定でも無視でも、信号で終わらない(旧版は終了コード 1)。
    for where in ('stdin', 'stdout'):
        for ignore in (False, True):
            cases.append({'name': 'I:pipe %s がディレクトリ・標準エラーが読み手のいないパイプ・SIGPIPE %s' % (where, '無視で受け継ぐ' if ignore else '既定'),
                          'ops': base, 'argv': full, 'env': {}, where: 'dir:/tmp', 'stderr': 'closedpipe', 'sigpipe_ignore': ignore})
    return cases


def stderr_fsize_cases():
    """事例 I: 標準エラーをファイルにして、`ulimit -f`(書けるファイルの大きさの上限)を、`ERROR` の行・呼出履歴の途中の長さにする。
    `cuts` は、固定名に置き換えた旧版の出力の長さ X に対する、上限(X の分数・X との差)。"""
    base = [['repo', 'r'], ['mkdir', 'state']]
    cases = []
    for label, ops, argv in (
            ('ERROR の行(Stop)', [['mkdir', 'x'], ['mkdir', 'state']], ['--repo', '{ROOT}/x', '--state-base', '{ROOT}/state']),
            ('ERROR の行(OSError)', [['mkdir', 'state']], ['--repo', '{ROOT}/none', '--state-base', '{ROOT}/state']),
            ('呼出履歴(RecursionError)', base + [['chain', 'l', 993, '{ROOT}/r']], ['--repo', '{ROOT}/l/c1', '--state-base', '{ROOT}/state']),
            ('呼出履歴(使い方の誤りの argparse)', [], ['--bogus'])):
        for cut in ('1', '1/4', '1/2', '3/4', '-1', '0', '+1'):
            cases.append({'name': 'I:fsize stderr %s 上限 %s' % (label, cut), 'ops': ops, 'argv': argv, 'env': {}, 'cut': cut})
    return cases


def cut_limit(cut, length):
    """上限(バイト数)。`cut` は、X の長さ `length` に対する、`1`(1 バイト)・`a/b`(分数)・`-1`・`0`・`+1`(X との差)。"""
    if '/' in cut:
        top, bottom = cut.split('/')
        return max(1, length * int(top) // int(bottom))
    if cut in ('-1', '0', '+1'):
        return max(1, length + int(cut))
    return int(cut)


def compare_stderr_fsize(runner, case, counter, letter):
    """標準エラーをファイルにし、上限を途中の長さにした事例(決定 11-11 22:26・22:38)。固定名に置き換えた旧版の出力 X(上限なしで流す)を基準にし、
    X が上限に収まるなら、期待は X と上限なしの旧版の終了コード(置き換えた書き込みは切れない)。収まらないなら、期待は X の先頭の上限のバイト数と、
    上限つきの旧版の終了コード(両方が切れる)。Rust の出力・終了コードを期待と比べる。"""
    name = case['name']
    if not wanted(name):
        return
    if mac_skip(name):
        counter.skipped.append(name)
        return
    root = os.path.realpath(tempfile.mkdtemp(prefix='r4l-cmp-', dir='/tmp'))
    locks = []
    try:
        def build_run(argv):
            code, out, err, _, _ = runner.run('old', {'name': 'build', 'argv': argv}, root)
            return code, out.decode('utf-8', 'surrogateescape'), err
        ops, _sid = state_ops(root, case.get('ops', []))
        locks = GEN.build(root, ops, build_run)
        argv = GEN.argv_of(root, case['argv'], build_run)
        sink = runner.work / 'stderr-sink'

        def run(who, limit):
            if sink.exists():
                sink.unlink()
            result = runner.run(who, dict(case, argv=argv, stderr='file:' + str(sink), fsize=limit), root)
            data = sink.read_bytes() if sink.exists() else b''
            if who == 'old':
                data = fix_names(data, str(LEGACY))
            return result[0], result[1], data
        full_code, full_out, full = run('old', None)
        limit = cut_limit(case['cut'], len(full))
        fits = len(full) <= limit
        if fits:
            expected = (full_code, full_out, full)
        else:
            cut_code, cut_out, _cut = run('old', limit)
            expected = (cut_code, cut_out, full[:limit])
        new = run('new', limit)
        problems = []
        if not full:
            problems.append('旧版の標準エラーが空(上限を当てる出力が無い)')
        if new[0] != expected[0]:
            problems.append('終了コード 旧(期待) %s / 新 %s' % (expected[0], new[0]))
        if new[1] != expected[1]:
            problems.append('標準出力 旧(期待) %s / 新 %s' % (short(expected[1]), short(new[1])))
        if new[2] != expected[2]:
            problems.append('標準エラー(上限 %d・%s)\n期待 %s\n新 %s' % (limit, '収まる' if fits else '切れる', short(expected[2]), short(new[2])))
        counter.add(letter, not problems, name, '\n'.join(problems), full.decode('utf-8', 'replace'))
    finally:
        for fd in locks or []:
            os.close(fd)
        shutil.rmtree(root, ignore_errors=True)


SIZED_LABELS = ('T=B', 'T=B+1', 'T=2B-1', 'T=2B')
SIZED_PLACEHOLDER = tuple((label, 1, 1) for label in SIZED_LABELS)


# パスの長さがこれを超えたら、1200 ごとに、制御文字だけの 200 文字の要素 1 つに代える(Mac のパイプの `st_blksize` が大きいとき。Linux では使わない)。
# JSON は制御文字の 1 文字を `\u0001` の 6 文字にするので、出力の長さは `x` の 1200 文字とほぼ同じで、要素の数が減る(`x` だけでは、刻みの上限の 512 回を超える)。
SIZED_PLAIN, SIZED_ESCAPED = 6000, 1200


def sized_rel(length):
    """出力の長さを決めるパス。200 文字ごとに区切る。"""
    escaped = max(0, -(-(length - SIZED_PLAIN) // SIZED_ESCAPED))
    length -= escaped * SIZED_ESCAPED
    return '/'.join(['\x01' * 200] * escaped + ['x' * min(200, length - start) for start in range(0, length, 200)])


def sized_tree(length, state_length):
    """パスの長さと、状態の置き場の名前の長さから、木の作り方と引数。"""
    rel, state = sized_rel(length), 's' * state_length
    return [['repo', rel + '/r'], ['mkdir', state]], ['--repo', '{ROOT}/' + rel + '/r', '--state-base', '{ROOT}/' + state]


def sized_cases(lengths):
    """出力の長さ T が、測ったバイトの段の大きさ B の前後(B・B+1・2B-1・2B)になる事例。`lengths` は (ラベル, パスの長さ, 状態の置き場の名前の長さ)。
    事例の名前は B の値を含めない(Linux の 4096 と Mac の測った値で、名前を同じにするため)。"""
    cases = []
    for label, length, state_length in lengths:
        ops, argv = sized_tree(length, state_length)
        for target in ('full', 'closedpipe'):
            for unbuffered in ({}, {'PYTHONUNBUFFERED': '1'}):
                cases.append({'name': 'I:%s %s %s %s' % ('full' if target == 'full' else 'pipe', label, target, bool(unbuffered)), 'ops': ops, 'argv': argv,
                              'env': unbuffered, 'stdout': target})
        cases.append({'name': 'I:fsize %s fsize' % label, 'ops': ops, 'argv': argv, 'env': {}, 'stdout': 'file:{ROOT}/out.txt', 'fsize': 5000})
    return cases


def pipe_blksize(runner):
    """比較器が起動する対象の fd 1(パイプ)の `st_blksize`。対象の起動と同じ入口で測る。"""
    result = runner.launch({'argv': [PYTHON, '-c', 'import os; print(os.fstat(1).st_blksize)'], 'env': dict(BASE_ENV), 'cwd': str(runner.work)})
    try:
        return int(result.stdout.decode().strip())
    except ValueError:
        raise Mismatch('fd 1 のパイプの st_blksize を測れない: ' + short(result.stderr, 200)) from None


def output_length(runner, length, state_length):
    """旧版の成功の出力の長さ T(改行を含む)。パスの長さ `length` と状態の置き場の名前の長さ `state_length` で決まる。"""
    root = os.path.realpath(tempfile.mkdtemp(prefix='r4l-cmp-', dir='/tmp'))
    try:
        ops, argv = sized_tree(length, state_length)
        GEN.build(root, ops, None)
        code, out, err, _, _ = runner.run('old', {'name': 'size', 'argv': argv}, root)
        if code != 0:
            raise Mismatch('出力の長さの測定が失敗: ' + short(err, 200))
        return len(out)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def solve_lengths(runner, blksize, measure=None):
    """`T` が B・B+1・2B-1・2B(B はパイプの `st_blksize`)に**ちょうど**なるパスの長さと状態の置き場の名前の長さを、旧版の実測から探す。
    パスの長さは 1 文字ごとに T を 4 増やし(区切りの `/` で飛ぶ所がある)、状態の置き場の名前の長さは 3 増やすので、2 つの組で全部の値に届く。
    実測の T が目標に当たらなければ失敗にする(近い値で代用しない)。B が小さく、T の最小より小さいときは、B の倍数 m×B へ上げる(m は記録に出す)。"""
    measure = measure or (lambda length, state_length: output_length(runner, length, state_length))
    if blksize <= 1:
        # CPython の `open` は、`st_blksize` が 1 以下なら、溜める箱を 8192 バイトにする。
        blksize = io.DEFAULT_BUFFER_SIZE
    floor = measure(1, 1)
    m = max(1, -(-(floor + 8) // blksize))
    targets = [(SIZED_LABELS[0], m * blksize), (SIZED_LABELS[1], m * blksize + 1), (SIZED_LABELS[2], (m + 1) * blksize - 1), (SIZED_LABELS[3], (m + 1) * blksize)]
    a, b = measure(400, 1), measure(800, 1)
    slope = (b - a) / 400.0
    result = []
    for label, target in targets:
        found = None
        for state_length in (1, 2, 3, 4):
            guess = int(400 + (target - measure(400, state_length)) / slope)
            # 長いパス(`SIZED_PLAIN` より先)は傾きが少し違うので、近くに寄せ直す(短いパスでは、当たりが範囲の中なので寄せない)。
            for _ in range(4 if guess > SIZED_PLAIN else 0):
                guess += round((target - measure(guess, state_length)) / slope)
            for length in range(max(1, guess - 20), guess + 21):
                if measure(length, state_length) == target:
                    found = (label, length, state_length)
                    break
            if found:
                break
        if not found:
            raise Mismatch('出力の長さ T=%d(%s)になるパスの長さが見つからない(実測が目標に当たらない)' % (target, label))
        result.append(found)
    return result, m


# ---------------------------------------------------------------- 待たずに書くパイプ(`O_NONBLOCK`)

# 名前つきのパイプに `O_NONBLOCK` を付けて、対象の fd 1 か fd 2 にする。比較器が先に詰めておくので、空きが足りないと write は `EAGAIN` か途中までになる。
# Linux のパイプは、4096 バイトのページの箱の並びで、別の write は(最後の箱の空きに入る小さいものを除き)新しい箱に入る。空きはページ数で決まる。
# `EAGAIN` の番号(Mac は 35)は旧新の出力の比べで見る。満杯の事例は Mac でも流す。空きをページ数で決める事例と `strace` の記録は Linux だけ。
PIPE_PAGE = 4096
PIPE_PAGES = 4
F_SETPIPE_SZ = 1031
# 成功の JSON(改行を含む)の長さ。4096(溜める箱の大きさ・1 回で書ける大きさ)の前後と、2 倍・3 倍の前後。
BLOCKED_LENGTHS = (4096, 4097, 8191, 8192, 8193, 8194, 12289, 12290)
BLOCKED_PLACEHOLDER = {length: (1, 1) for length in BLOCKED_LENGTHS}
BLOCKED_LINE = re.compile(rb"\nBlockingIOError: \[Errno \d+\] write could not complete without blocking\n\Z")
BLOCKED_DIRECTORY = '標準出力がディレクトリ(設定の失敗の診断)'


def blocked_cases(lengths):
    """事例 I: 待たずに書くパイプ。`lengths` は、JSON の長さから (パスの長さ, 状態の置き場の名前の長さ)。
    `blocked` は詰める流れ、`space` は空き(ページ数か、10 バイト)、`rc` は、溜める形で全部は入らないときの終了コード(ふつうは 120)。
    標準出力がディレクトリの事例は、設定の段階で失敗し、溜める形でも診断を直接書くので、いつも 1。"""
    page, ten = PIPE_PAGE, 10
    chain = BASE_OPS + [['chain', 'l', 1000, '{ROOT}/r']]
    rows = [('短い成功', BASE_OPS, FULL_ARGV, {}, 'stdout', (0, ten, page, 2 * page)), ('--help', [], ['--help'], {}, 'stdout', (0, ten, page)),
            ('ERROR の行', ERROR_OPS, NONE_ARGV, {}, 'stderr', (0, page)), ('使い方の誤り', [], ['--bogus'], {}, 'stderr', (0, page)),
            ('地域設定の警告(後ろは成功)', BASE_OPS, FULL_ARGV, WARNING_ENV, 'stderr', (0,)),
            ('RecursionError の呼出履歴', chain, ['--repo', '{ROOT}/l/c1', '--state-base', '{ROOT}/state'], {}, 'stderr', (0, page))]
    for total in BLOCKED_LENGTHS:
        length, state_length = lengths[total]
        ops, argv = sized_tree(length, state_length)
        rows.append(('JSON %d バイト' % total, ops, argv, {}, 'stdout', (0, page, 2 * page)))
    rows.append((BLOCKED_DIRECTORY, BASE_OPS, FULL_ARGV, {}, 'stderr', (0, ten)))
    cases = []
    for label, ops, argv, env, stream, spaces in rows:
        extra_spec = {'stdout': 'dir:/tmp', 'rc': 1} if label == BLOCKED_DIRECTORY else {}
        for space in spaces:
            # Mac で流すのは、長さを決めない満杯の事例だけ(名前の接頭辞 `I:待たずに書くパイプ` は Mac で飛ばす)。
            on_mac = space == 0 and not label.startswith('JSON')
            for buffering, extra in BUFFERINGS_BY_NAME:
                cases.append({'name': 'I:%s %s 空き %d バイト%s' % ('満杯のパイプへ待たずに書く' if on_mac else '待たずに書くパイプ', label, space, buffering),
                              'ops': ops, 'argv': argv, 'env': dict(env, **extra), 'blocked': stream, 'space': space, **extra_spec})
    return cases


def fill_pipe(path, space):
    """`path` のパイプを、空きが `space` バイトになるまで詰める。戻りは (読む側の fd, 詰めたバイト数)。読む側は、読み終わるまで開いておく。"""
    read_end = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        write_end = os.open(path, os.O_WRONLY | os.O_NONBLOCK)
        try:
            if LINUX:
                if fcntl.fcntl(write_end, F_SETPIPE_SZ, PIPE_PAGE * PIPE_PAGES) != PIPE_PAGE * PIPE_PAGES:
                    raise Mismatch('パイプの大きさを決められない')
                pages, part = divmod(PIPE_PAGE * PIPE_PAGES - space, PIPE_PAGE)
                filled = sum(os.write(write_end, b'.' * size) for size in [PIPE_PAGE] * pages + [part] * bool(part))
                if filled != PIPE_PAGE * PIPE_PAGES - space:
                    raise Mismatch('パイプを狙った大きさまで詰められない')
                return read_end, filled
            if space:
                raise Mismatch('空きを決めて詰められるのは Linux だけ')
            filled = 0
            for size in (1 << 16, PIPE_PAGE, 512, 1):
                try:
                    while True:
                        filled += os.write(write_end, b'.' * size)
                except BlockingIOError:
                    pass
            return read_end, filled
        finally:
            os.close(write_end)
    except BaseException:
        os.close(read_end)
        raise


def drain_pipe(read_end):
    parts = []
    while True:
        try:
            part = os.read(read_end, 1 << 16)
        except BlockingIOError:
            raise Mismatch('書く側が残っている(対象が終わっていない)') from None
        if not part:
            return b''.join(parts)
        parts.append(part)


def blocked_writes(lines, script):
    """fd 1・2 への write の (fd, 渡した大きさ, 結果) の並び。`script` があれば、文の中の実パスを固定名に直した大きさにする(呼出履歴のパスの長さは旧新で違う)。"""
    found = []
    for line in write_records(lines)[2]:
        fd, size, result = write_sizes([line])[0]
        text = trace.split_args(trace.parse_line(line)[1])[1].encode()
        less = len(text) - len(fix_names(text, script)) if script else 0
        if fd in ('1', '2'):
            found.append((fd, size - less, result - less if result == size else result))
    return found


def run_blocked(tree, who):
    """詰めたパイプで 1 回流す。戻りは (終了コード, 標準出力, 標準エラー, fd 1・2 への write の大きさと結果の並び〈Linux だけ〉)。"""
    runner, case = tree.runner, tree.case
    path = str(runner.work / ('pipe-%d' % next(runner.numbers)))
    os.mkfifo(path)
    read_end, filled = fill_pipe(path, case['space'])
    try:
        result = runner.run(who, dict(case, **{case['blocked']: 'fifo:' + path}), tree.root, ['-e', 'trace=write'] if LINUX else None)
        data = drain_pipe(read_end)
    finally:
        os.close(read_end)
        os.unlink(path)
    if data[:filled] != b'.' * filled:
        raise Mismatch('%s: 詰めた中身が変わった' % case['name'])
    data = data[filled:]
    script = str(LEGACY) if who == 'old' else runner.copy_path
    if case['blocked'] == 'stderr' and script:
        data = fix_names(data, script)
    out, err = (data, result[2]) if case['blocked'] == 'stdout' else (result[1], data)
    return result[0], out, err, blocked_writes(result[3], script) if LINUX else None


def blocked_problems(case, old, new, plain):
    """待たずに書くパイプの 1 つの事例の問題。`old`・`new` は `run_blocked` の戻り、`plain` は詰めない旧版の (終了コード, 標準出力, 標準エラー)。
    旧新は全部同じ(終了コード・標準出力と標準エラーの全バイト・write の並び)。旧版が狙った形になったことも確かめる: 全部入るか、溜めない形なら、終了コードは
    詰めないときと同じ。入らない溜める形は 120(事例が `rc` を持てばその値)で、標準出力を詰めたときは、標準エラーが `BlockingIOError` の行で終わる。"""
    problems = []
    for index, label in enumerate(('終了コード', '標準出力', '標準エラー', 'write の大きさと結果の並び')):
        if old[index] != new[index]:
            problems.append('%s\n旧 %s\n新 %s' % (label, short(old[index]), short(new[index])))
    stream = 1 if case['blocked'] == 'stdout' else 2
    fits, unbuffered = len(plain[stream]) <= case['space'], 'PYTHONUNBUFFERED' in case['env']
    code = plain[0] if fits or unbuffered else case.get('rc', 120)
    if old[0] != code:
        problems.append('旧版の終了コードが狙った形でない: %s / 期待 %s' % (old[0], code))
    if (old[stream] == plain[stream]) != fits:
        problems.append('旧版の詰めた流れが狙った形でない: %d バイト / 詰めないとき %d バイト・空き %d バイト' % (len(old[stream]), len(plain[stream]), case['space']))
    if stream == 1 and bool(BLOCKED_LINE.search(old[2])) != (code == 120):
        problems.append('旧版の標準エラーが狙った形でない: %s' % short(old[2]))
    if stream == 2 and old[1] != plain[1]:
        problems.append('旧版の標準出力が、詰めないときと違う')
    return problems


def compare_blocked(runner, case, counter, letter):
    name = case['name']
    if not wanted(name):
        return
    if mac_skip(name):
        counter.skipped.append(name)
        return
    tree = WriteTree(runner, case)
    try:
        plain = runner.run('old', tree.case, tree.root)
        old, new = run_blocked(tree, 'old'), run_blocked(tree, 'new')
        problems = blocked_problems(case, old, new, plain)
        if tree_state(tree.root) != tree.before:
            problems.append('実行が入力を変えた')
        if name.startswith('I:待たずに書くパイプ JSON %d ' % len(plain[1])) != ('JSON' in name):
            problems.append('JSON の長さが事例の名前と違う: %d' % len(plain[1]))
        add_write_result(counter, letter, name, problems, (old[2] + old[1]).decode('utf-8', 'replace'))
    finally:
        tree.close()


def solve_blocked_lengths(runner, measure=None):
    """`BLOCKED_LENGTHS` の長さに**ちょうど**なる (パスの長さ, 状態の置き場の名前の長さ)。パスは 1 文字(区切りも)ごとに 4、名前は 3 増える。"""
    measure = measure or (lambda length, state_length: output_length(runner, length, state_length))
    base = measure(1, 1)
    found = {}
    for target in BLOCKED_LENGTHS:
        for state_length in range(1, 10):
            rest = target - base - 3 * (state_length - 1)
            if rest % 4:
                continue
            # 200 文字ごとの区切りの分だけ、文字数は少ない。区切りをまたぐ境目では届かないので、次の名前の長さへ進む。
            length = next((length for length in range(max(1, rest // 4 - 20), rest // 4 + 2) if length + (length + 199) // 200 - 2 == rest // 4), None)
            if length is not None and measure(length, state_length) == target:
                found[target] = length, state_length
                break
        else:
            raise Mismatch('JSON の長さ %d になるパスの長さが見つからない(実測が目標に当たらない)' % target)
    return found


def env_cases():
    """事例 J: 起動の環境変数。"""
    base = [['repo', 'r'], ['mkdir', 'state']]
    full = ['--repo', '{ROOT}/r', '--state-base', '{ROOT}/state']
    cases = []
    for v in ('0', '639', '640', '641', '5000', 'abc', '', '-1', ' 700', '+700', '700 ', '4300', '4301'):
        cases.append({'name': 'J:INTMAX=%r' % v, 'ops': base, 'argv': full, 'env': {'PYTHONINTMAXSTRDIGITS': v}})
    for v in ('random', '0', '4294967295', '4294967296', '-0', '-1', 'abc', '', '+5', ' 5', '5 ', '1_0'):
        cases.append({'name': 'J:HASHSEED=%r' % v, 'ops': base, 'argv': full, 'env': {'PYTHONHASHSEED': v}})
        cases.append({'name': 'J:HASHSEED=%r+INTMAX' % v, 'ops': base, 'argv': full, 'env': {'PYTHONHASHSEED': v, 'PYTHONINTMAXSTRDIGITS': '1'}})
    # 設定の段階の失敗(旧 Python が `SIGPIPE` を無視にする前)の診断は、受け継いだ `SIGPIPE` が既定なら、読み手のいないパイプで信号で終わる。無視なら終了コード 1。
    for value in ('abc', '-1'):
        for ignore in (False, True):
            cases.append({'name': 'J:pipe HASHSEED=%r・標準エラーが読み手のいないパイプ・SIGPIPE %s' % (value, '無視で受け継ぐ' if ignore else '既定'),
                          'ops': base, 'argv': full, 'env': {'PYTHONHASHSEED': value}, 'stderr': 'closedpipe', 'sigpipe_ignore': ignore})
    cases.append({'name': 'J:重なり dir', 'ops': base, 'argv': full, 'env': {'PYTHONHASHSEED': 'x', 'PYTHONINTMAXSTRDIGITS': '1'}, 'stdin': 'dir:/tmp'})
    for v in ('0', '1', 'warn', '', 'x'):
        for loc in ({'LC_ALL': 'C'}, {'LC_ALL': 'POSIX'}, {'LC_ALL': 'C.UTF-8'}, {'LC_ALL': '', 'LC_CTYPE': 'C'}, {'LC_ALL': '', 'LC_CTYPE': 'POSIX'},
                    {'LC_ALL': '', 'LC_CTYPE': '', 'LANG': 'C'}, {'LC_ALL': '', 'LANG': 'C.UTF-8'}, {'LC_ALL': '', 'LC_CTYPE': '', 'LANG': ''}):
            env = dict(loc, PYTHONCOERCECLOCALE=v)
            cases.append({'name': 'J:COERCE=%r %r' % (v, loc), 'ops': base, 'argv': full, 'env': env})
            cases.append({'name': 'J:COERCE=%r %r 引数の誤り' % (v, loc), 'ops': [], 'argv': ['--bogus'], 'env': env})
    return cases


def bind_args(repo='r', state='state', extra=()):
    argv = ['--repo', '{ROOT}/' + repo, '--state-base', '{ROOT}/' + state, '--bind']
    for key in ('top', 'repo_admin', 'common', 'management_sha256'):
        argv += ['--expect-' + key.replace('_', '-'), {'expect': key, 'repo': repo, 'state': state}]
    return argv + list(extra)


def injected_cases():
    """事例 C(OS の故障)と K(信号)の strace の注入。"""
    base = [['repo', 'r'], ['mkdir', 'state']]
    full = ['--repo', '{ROOT}/r', '--state-base', '{ROOT}/state']
    b = bind_args()
    cases = []

    def case(letter, name, syscall, predicate, action, argv=b, ops=base, **extra):
        cases.append(dict({'letter': letter, 'name': name, 'ops': ops, 'argv': argv, 'env': {}, 'syscall': syscall,
                           'predicate': predicate, 'action': action}, **extra))
    case('C', 'C:strace O_EXCL の EEXIST', 'openat', lambda l: 'O_EXCL' in l, 'error=EEXIST')
    case('C', 'C:strace O_EXCL の EACCES', 'openat', lambda l: 'O_EXCL' in l, 'error=EACCES')
    is_file = lambda l: 'repo-bind' in l
    case('C', 'C:strace ファイルの fsync の EIO', 'fsync', is_file, 'error=EIO')
    # 親フォルダの fsync(2 回目。ファイルの fsync の後)の失敗: 全部を書いた保存ファイルが残る。
    case('C', 'C:strace 親フォルダの fsync の EIO', 'fsync', lambda l: not is_file(l), 'error=EIO')
    case('C', 'C:strace 保存の write の EIO', 'write', lambda l: re.search(r'write\(\d+<[^>]*repo-bind', l) is not None, 'error=EIO')
    case('C', 'C:strace 保存の write が 0', 'write', lambda l: re.search(r'write\(\d+<[^>]*repo-bind', l) is not None, 'retval=0')
    case('C', 'C:strace flock の ENOLCK', 'flock', lambda l: True, 'error=ENOLCK', argv=full,
         ops=base + [['mkdir', 'state/@'], ['file', 'state/@/lock', '']])
    case('C', 'C:strace LOCK_UN の失敗', 'flock', lambda l: 'LOCK_UN' in l, 'error=EIO', argv=full,
         ops=base + [['mkdir', 'state/@'], ['file', 'state/@/lock', '']])
    # `close` の失敗(旧版は glibc の CPython で、`EINTR` も `OSError`。musl の `close` は `EINTR` を成功に直す)。resolve の最後の close(`/` の fd)・
    # `--bind` の保存ファイルの close(LS:294)・`--bind` の 2 つ目の観察の親フォルダの fd の close(最後の `/state>`)。
    is_state = lambda l: re.search(r'close\(\d+</tmp/[^>]*/state>\)', l) is not None
    for errno_name in ('EINTR', 'EIO'):
        case('C', 'C:strace close の %s resolve の最後' % errno_name, 'close', lambda l: '</>' in l, 'error=' + errno_name, argv=full, occurrence=-1)
        case('C', 'C:strace close の %s 保存ファイル' % errno_name, 'close', is_file, 'error=' + errno_name)
        case('C', 'C:strace close の %s 親フォルダの fd' % errno_name, 'close', is_state, 'error=' + errno_name, occurrence=-1)
    case('C', 'C:strace open の ENOENT', 'openat', lambda l: '"state"' in l, 'error=ENOENT', argv=full)
    case('K', 'K:strace SIGINT O_EXCL の直後', 'openat', lambda l: 'O_EXCL' in l, 'signal=SIGINT', last_line=True)
    case('K', 'K:strace SIGINT 保存の write の直後', 'write', lambda l: re.search(r'write\(\d+<[^>]*repo-bind', l) is not None, 'signal=SIGINT', last_line=True)
    case('K', 'K:strace SIGINT fsync の直後', 'fsync', lambda l: True, 'signal=SIGINT', last_line=True)
    # `EINTR` で戻る系呼出しに `SIGINT` を入れる: 旧 Python は、呼び直す前に信号の印を確かめ、`KeyboardInterrupt` で止まる(呼び直して続けない)。
    eintr = 'error=EINTR:signal=SIGINT'
    case('K', 'K:strace EINTR O_EXCL の openat', 'openat', lambda l: 'O_EXCL' in l, eintr, last_line=True)
    case('K', 'K:strace EINTR ファイルの fsync', 'fsync', is_file, eintr, last_line=True)
    case('K', 'K:strace EINTR 親フォルダの fsync', 'fsync', lambda l: not is_file(l), eintr, last_line=True)
    case('K', 'K:strace EINTR flock', 'flock', lambda l: 'LOCK_EX' in l, eintr, last_line=True, argv=full,
         ops=base + [['mkdir', 'state/@'], ['file', 'state/@/lock', '']])
    case('K', 'K:strace EINTR LOCK_UN', 'flock', lambda l: 'LOCK_UN' in l, eintr, last_line=True, argv=full,
         ops=base + [['mkdir', 'state/@'], ['file', 'state/@/lock', '']])
    case('K', 'K:strace EINTR ディレクトリの openat', 'openat', lambda l: '"state"' in l and 'O_DIRECTORY' in l, eintr, last_line=True, argv=full)
    small = [['mkdir', 'w'], ['file', 'w/.git', '6769746469723a202e2e2f61646d0a'], ['mkdir', 'adm'], ['mkdir', 'state']]
    case('K', 'K:strace EINTR 指定のファイルの read', 'read', lambda l: '/w/.git' in l, eintr, last_line=True, argv=['--repo', '{ROOT}/w', '--state-base', '{ROOT}/state'],
         ops=small)
    # 系呼出しが返った後にも、待っている `SIGINT` を処理する(旧 Python は、C の呼出しが返った後の次の命令で処理する)。
    # (a) resolve の観察の最後の close(`observation.close()`・LS:50)。(b) `--bind` の最後の close。(c) `--help` の端末の幅の ioctl(最後の 1 回。Rust の起動の標準入出力の確かめの ioctl と区別するため)。
    # (d) `PYTHONUNBUFFERED=1` で、標準出力への最初の write(本文。改行の前)。
    last_close = lambda l: '</>' in l
    case('K', 'K:strace SIGINT 観察の最後の close(resolve)', 'close', last_close, 'signal=SIGINT', last_line=True, argv=full, occurrence=-1)
    case('K', 'K:strace SIGINT 観察の最後の close(--bind)', 'close', last_close, 'signal=SIGINT', last_line=True, occurrence=-1)
    case('K', 'K:strace SIGINT --help の端末の幅の ioctl(最後の 1 回)', 'ioctl', lambda l: 'TIOCGWINSZ' in l and 'ioctl(1<' in l, 'signal=SIGINT', last_line=True,
         argv=['--help'], ops=[], occurrence=-1)
    case('K', 'K:strace SIGINT PYTHONUNBUFFERED=1 の標準出力の最初の write', 'write', lambda l: re.search(r'write\(1<', l) is not None, 'signal=SIGINT',
         last_line=True, argv=full, env={'PYTHONUNBUFFERED': '1'})
    case('K', 'K:strace 無視を受け継いだ SIGINT', 'openat', lambda l: 'O_EXCL' in l, 'signal=SIGINT', sigint_ignore=True)
    case('K', 'K:strace SIGTERM', 'openat', lambda l: 'O_EXCL' in l, 'signal=SIGTERM')
    case('K', 'K:strace SIGINT 読み取りの直後', 'read', lambda l: '/w/.git' in l, 'signal=SIGINT', last_line=True, argv=['--repo', '{ROOT}/w', '--state-base', '{ROOT}/state'],
         ops=small)
    return cases


def fsize_cases():
    """ファイルの大きさの上限(`SIGXFSZ` は無視 → `EFBIG`)。保存ファイルより小さい上限で、途中まで書いた保存ファイルが残る。"""
    base = [['repo', 'r'], ['mkdir', 'state']]
    return [{'name': 'K:fsize=%d' % limit, 'ops': base, 'argv': bind_args(), 'env': {}, 'fsize': limit} for limit in (0, 1, 100, 300, 512, 700)]


def stop_cases():
    """`Stop` の枝の表(`STOP_TABLE`)のために足す事例(ほかの事例だけでは届かない枝)。"""
    base = [['repo', 'r'], ['mkdir', 'state']]
    full = ['--repo', '{ROOT}/r', '--state-base', '{ROOT}/state']
    wt = ['--repo', '{ROOT}/w', '--state-base', '{ROOT}/state']
    git = lambda hex_: [['mkdir', 'w'], ['file', 'w/.git', hex_], ['mkdir', 'adm'], ['mkdir', 'state']]
    bound = lambda key, value: base + [['bind', 'r', 'state'], ['binding_set', 'r', 'state', [[[key], value]]]]
    sp = lambda *ops: base + [['mkdir', 'state/@']] + list(ops)
    cases = [
        ('C', 'C:Stop: .git がリンク', [['mkdir', 'w'], ['symlink', 'w/.git', 'nowhere'], ['mkdir', 'state']], wt),
        ('C', 'C:.git のファイル: 途中に LF', git(b'gitdir: a\nb\n'.hex()), wt),
        ('F', 'F:保存済み: top が数', bound('top', 5), full),
        ('F', 'F:保存済み: repo_admin が数', bound('repo_admin', 5), full),
        ('F', 'F:保存済み: common が数', bound('common', 5), full),
        ('B', 'B:状態の置き場: inflight に base.json だけ', sp(['mkdir', 'state/@/inflight'], ['file', 'state/@/inflight/base.json', '7b7d']), full),
    ]
    for missing in ('HEAD', 'objects', 'refs'):
        ops = [['mkdir', 'b'], ['mkdir', 'state']] + ([['file', 'b/HEAD', '']] if missing != 'HEAD' else []) \
            + [['mkdir', 'b/' + name] for name in ('objects', 'refs') if name != missing]
        cases.append(('C', 'C:Stop: bare でない(%s が無い)' % missing, ops, ['--repo', '{ROOT}/b', '--state-base', '{ROOT}/state']))
    for key in ('top', 'repo_admin', 'common', 'management_sha256'):
        argv = bind_args()
        argv[argv.index('--expect-' + key.replace('_', '-')) + 1] = 'x'
        cases.append(('B', 'B:bind: 期待が違う(%s だけ)' % key, base, argv))
    return [dict({'name': name, 'ops': ops, 'argv': argv, 'env': {}}, letter=letter) for letter, name, ops, argv in cases]


def not_read_cases():
    """事例 H: 読まないこと。`config`・include の先・`inflight/meta` などを FIFO にしても止まらず、開かない。"""
    # 中断の印の中身は通常ファイル(`resolve` が通る形)だが、開かれない。
    marks = [['mkdir', 'state'], ['mkdir', 'state/@'], ['mkdir', 'state/@/inflight'], ['file', 'state/@/inflight/meta', '6d'],
             ['file', 'state/@/inflight/base.json', '7b7d'], ['file', 'state/@/last-verified.json', '7b7d'], ['file', 'state/@/stop-mark.md', '78']]
    full = ['--repo', '{ROOT}/r', '--state-base', '{ROOT}/state']
    include = b'[include]\n\tpath = include.cfg\n'
    wt = [['mkdir', 'w'], ['file', 'w/.git', b'gitdir: ../adm\n'.hex()], ['mkdir', 'adm'], ['fifo', 'adm/config'], ['mkdir', 'bdm'], ['fifo', 'bdm/config'], ['mkdir', 'state']]

    def swap_pointer(root):
        # `.git` のファイルを、最初の `stat` の後に、別の管理先(`bdm`)を指す同じ長さの本文へ差し替える。差し替え後の指す先の `config` も開かれない。
        return {'rules': [{'op': 'stat', 'suffix_hex': b'.git'.hex(), 'nth': 1, 'phase': 'after', 'effects': [
            {'kind': 'write_file', 'path_hex': os.fsencode(os.path.join(root, 'w', '.git')).hex(), 'data_hex': b'gitdir: ../bdm\n'.hex()}]}]}
    return [
        {'name': 'H:config 等が FIFO', 'ops': [['repo', 'r']] + marks + [['fifo', 'r/.git/config'], ['fifo', 'r/.git/include.cfg']], 'argv': full, 'env': {}, 'timeout': 30},
        # ふつうの `config` に include を書き、その先を FIFO にする(`config` を読めば include の先も開かれて、止まる)。
        {'name': 'H:config の include の先が FIFO', 'ops': [['repo', 'r']] + marks + [['file', 'r/.git/config', include.hex()], ['fifo', 'r/.git/include.cfg']],
         'argv': full, 'env': {}, 'timeout': 30},
        {'name': 'H:差し替え後の指定の先の config', 'ops': wt, 'argv': ['--repo', '{ROOT}/w', '--state-base', '{ROOT}/state'], 'env': {}, 'timeout': 30, 'hooks': swap_pointer},
    ]


FORBIDDEN = ('config', 'include.cfg', 'meta', 'base.json', 'last-verified.json', 'stop-mark.md')


class Watch:
    """inotify(ファイルへの読み書きを知らせる Linux の仕組み)で、決めたフォルダの中の `IN_OPEN`・`IN_ACCESS` を集める。"""
    IN_ACCESS, IN_OPEN = 0x1, 0x20

    def __init__(self, directories):
        import ctypes
        self.libc = ctypes.CDLL(None, use_errno=True)
        self.fd = self.libc.inotify_init1(os.O_NONBLOCK)
        for directory in directories:
            if os.path.isdir(directory):
                self.libc.inotify_add_watch(self.fd, os.fsencode(directory), self.IN_ACCESS | self.IN_OPEN)

    def names(self):
        import struct
        found = []
        try:
            data = os.read(self.fd, 1 << 20)
        except BlockingIOError:
            data = b''
        index = 0
        while index < len(data):
            _wd, mask, _cookie, length = struct.unpack_from('iIII', data, index)
            name = data[index + 16:index + 16 + length].rstrip(b'\0').decode('utf-8', 'replace')
            if name:
                found.append(name)
            index += 16 + length
        return found

    def close(self):
        os.close(self.fd)


def clear_tree(root):
    for entry in os.listdir(root):
        path = os.path.join(root, entry)
        shutil.rmtree(path) if os.path.isdir(path) and not os.path.islink(path) else os.unlink(path)


def run_not_read(runner, case, counter):
    name = qualified('H', case['name'])
    if not wanted(name):
        return
    if mac_skip(name):
        counter.skipped.append(name)
        return
    root = os.path.realpath(tempfile.mkdtemp(prefix='r4l-cmp-', dir='/tmp'))
    try:
        ops, _sid = state_ops(root, case['ops'])
        problems = []
        output = b''
        for who in ('old', 'new'):
            # 差し込みで木が変わることがあるので、旧新とも同じ手順で作り直す。
            clear_tree(root)
            GEN.build(root, ops, None)
            dirs = [os.path.join(root, 'r', '.git'), os.path.join(root, 'state', _sid), os.path.join(root, 'state', _sid, 'inflight'),
                    os.path.join(root, 'w'), os.path.join(root, 'adm'), os.path.join(root, 'bdm')]
            watch = Watch(dirs)
            result = runner.run(who, dict(case, argv=case['argv']), root, ['-e', 'trace=execve,open,openat,openat2'])
            names = [n for n in watch.names() if n in FORBIDDEN]
            watch.close()
            if who == 'old':
                output = result[2] + result[1]
            lines = result[3] or []
            body = trace.after_last_execve(lines)
            opened = [l for l in body if re.search(r'(%s)"' % '|'.join(re.escape(n) for n in FORBIDDEN), l)]
            if result[0] not in (0, 20) or names or opened:
                problems.append('%s: 終了 %s・inotify %s・開いた %s' % (who, result[0], names, opened[:2]))
            ok_execs = [l for l in lines if succeeded_exec(l)]
            # 数えるのは成功した `execve`: `strace` が起動する対象の 1 行だけ(準備は `strace` の前に済ませる 1 段の入口)。自己検査のコピーは、入口の
            # `fixture`(シェル)が Python を起動するので、もう 1 行。その後の起動(Git など)は 0 回。
            expected = 1 + (1 if who == 'new' and runner.copy_path else 0)
            if len(ok_execs) != expected:
                problems.append('%s: execve が %d 行(期待 %d。対象の起動の後に別のプログラムを起動している)' % (who, len(ok_execs), expected))
        counter.add('H', not problems, name, '\n'.join(problems), output.decode('utf-8', 'replace'))
    finally:
        shutil.rmtree(root, ignore_errors=True)


# ---------------------------------------------------------------- loop.sh の取り出し

SNIPPETS = ('import json,sys\ns=json.load(sys.stdin)\nprint(s["locked"])\nprint(s["markers"]["stop_mark"])\nprint(s["markers"]["inflight"])\n',
            'import json,sys\ns=json.load(sys.stdin)\nfor k in ("top","repo_admin","common","state_id","state_path","bound","management_sha256"):\n sys.stdout.buffer.write(str(s[k]).encode()+b"\\0")\nfor k in ("inflight","stop_mark"):\n sys.stdout.buffer.write(s["markers"][k].encode()+b"\\0")\nsys.stdout.buffer.write(str(s["locked"]).encode()+b"\\0")\n',
            'import json,sys\ns=json.load(sys.stdin)\nfor k in ("inflight","stop_mark"):\n sys.stdout.buffer.write(s["markers"][k].encode()+b"\\0")\n')


def loop_sh_values(stdout):
    """`loop.sh` の 3 つの取り出しの短い Python を、そのまま出力へ当てる。"""
    source = (LEGACY.parent / 'loop.sh').read_text(encoding='utf-8')
    for snippet in SNIPPETS:
        if snippet not in source:
            raise Mismatch('loop.sh の取り出しの Python が、この比較器の控えと違う')
    values = []
    for snippet in SNIPPETS:
        proc = support_native.run_command([PYTHON, '-c', snippet], cwd='/', env=dict(BASE_ENV), input=stdout)
        values.append((proc.returncode, proc.stdout))
    return values


def loop_sh_cases():
    """`loop.sh` の取り出しを当てる出力: 成功・ロックあり(`locked` が true)・印あり(`stop_mark`・`inflight` が absent 以外)・
    `--bind` で保存した(`bound` が true)・失敗(終了コード 20)。`expect` は、旧版の出力がその特徴を持つことの確かめ(取り出しを当てる意味の保証)。"""
    base = [['repo', 'r'], ['mkdir', 'state']]
    full = ['--repo', '{ROOT}/r', '--state-base', '{ROOT}/state']
    marks = base + [['mkdir', 'state/@'], ['mkdir', 'state/@/inflight'], ['file', 'state/@/inflight/meta', '6d'],
                    ['file', 'state/@/inflight/base.json', '7b7d'], ['file', 'state/@/stop-mark.md', '78']]
    return [
        {'name': 'L:loop.sh の取り出し 通常', 'ops': base, 'argv': full, 'expect': (0, b'"locked": false')},
        {'name': 'L:loop.sh の取り出し ロックあり', 'ops': base + [['mkdir', 'state/@'], ['file', 'state/@/lock', ''], ['lock', 'state/@/lock']], 'argv': full,
         'expect': (0, b'"locked": true')},
        {'name': 'L:loop.sh の取り出し 印あり', 'ops': marks, 'argv': full, 'expect': (0, b'"stop_mark": "file"')},
        {'name': 'L:loop.sh の取り出し inflight あり', 'ops': marks, 'argv': full, 'expect': (0, b'"inflight": "directory"')},
        {'name': 'L:loop.sh の取り出し bound', 'ops': base, 'argv': bind_args(), 'expect': (0, b'"bound": true')},
        {'name': 'L:loop.sh の取り出し 失敗', 'ops': [['mkdir', 'state']], 'argv': ['--repo', '{ROOT}/none', '--state-base', '{ROOT}/state'], 'expect': (20, b'')},
    ]


def check_loop_sh(runner, case, counter):
    name = case['name']
    if not wanted(name):
        return
    if mac_skip(name):
        counter.skipped.append(name)
        return
    root = os.path.realpath(tempfile.mkdtemp(prefix='r4l-cmp-', dir='/tmp'))
    locks = []
    try:
        def build_run(argv):
            code, out, err, _, _ = runner.run('old', {'name': 'build', 'argv': argv}, root)
            return code, out.decode('utf-8', 'surrogateescape'), err
        ops, _sid = state_ops(root, case['ops'])
        locks = GEN.build(root, ops, build_run)
        run_case = {'name': 'loop.sh', 'argv': GEN.argv_of(root, case['argv'], build_run)}
        old = runner.run('old', run_case, root)
        new = runner.run('new', run_case, root)
        code, needle = case['expect']
        problems = []
        if old[0] != code or needle not in old[1]:
            problems.append('旧版の出力が、取り出しを当てたい形でない(終了 %s・%s)' % (old[0], short(old[1], 300)))
        if old[:3] != new[:3]:
            problems.append('出力が違う 旧 %s 新 %s' % (short(old[1]), short(new[1])))
        elif loop_sh_values(old[1]) != loop_sh_values(new[1]):
            problems.append('取り出した個数と値が違う')
        counter.add('L', not problems, name, '\n'.join(problems), (old[2] + old[1]).decode('utf-8', 'replace'))
    finally:
        for fd in locks or []:
            os.close(fd)
        shutil.rmtree(root, ignore_errors=True)


# ---------------------------------------------------------------- 遅延の注入(実時間の期限)

def real_deadline(runner, counter):
    """実時間で 5 秒の期限が効くこと。strace の遅延の注入で、観察の途中の系呼出しを 6 秒止める(旧版・Rust 版とも)。"""
    name = 'E:strace 実時間の期限'
    if not wanted(name):
        return
    if mac_skip(name):
        counter.skipped.append(name)
        return
    root = os.path.realpath(tempfile.mkdtemp(prefix='r4l-cmp-', dir='/tmp'))
    try:
        GEN.build(root, [['repo', 'r'], ['mkdir', 'state']], None)
        case = {'name': 'deadline', 'argv': ['--repo', root + '/r', '--state-base', root + '/state'], 'timeout': 60}
        problems = []
        results = {}
        for who in ('old', 'new'):
            # 位置は、すぐ終わる注入(失敗)で決め、本番だけ遅延にする(遅延で試すと、1 回ごとに 6 秒かかる)。
            args = place_injection(runner, who, case, root, 'openat', lambda l: '"state"' in l, 'error=EIO')
            args = [a.replace('error=EIO', 'delay_enter=6000000') for a in args]
            results[who] = runner.run(who, case, root, args)
        for who, res in results.items():
            if res[0] != 20 or b'\xe4\xb8\x8a\xe9\x99\x90' not in res[2]:
                problems.append('%s: 期限で止まらない(%s %s)' % (who, res[0], short(res[2], 200)))
        if results['old'][:3] != results['new'][:3]:
            problems.append('旧新が違う')
        counter.add('E', not problems, name, '\n'.join(problems))
    finally:
        shutil.rmtree(root, ignore_errors=True)


# ---------------------------------------------------------------- 全体

MIN_CASES = {'A': 600, 'B': 25, 'C': 25, 'D': 15, 'E': 10, 'F': 18, 'G': 10, 'H': 1, 'I': 110, 'J': 100, 'K': 60, 'L': 80}
ALL_LETTERS = 'ABCDEFGHIJKL'


def failure_text(error):
    """事例の不合格の理由。`Mismatch` は文だけ。ほかの例外は、型・文と、起きた所の呼出履歴の終わり。"""
    if isinstance(error, Mismatch):
        return str(error)
    trail = ''.join(traceback.format_exception(type(error), error, error.__traceback__))
    return '例外で流れなかった(%s): %s\n%s' % (type(error).__name__, error, trail[-1500:])


def guarded(counter, letter, name, function, *args):
    """事例が例外(時間切れ・準備の失敗など)で流れなかったら、不一致に数えて、残りの事例へ進む(黙って飛ばさない)。`KeyboardInterrupt` は通して止める。"""
    try:
        function(*args)
    except (Exception, SystemExit) as error:
        counter.add(letter, False, name, failure_text(error))


def solved(broken, names, function, *args):
    """事例の長さを実測で決める。決められなければ、`names` の事例を不合格にする理由を `broken` に入れて None を返す(ほかの事例は流す)。"""
    try:
        return function(*args)
    except (Exception, SystemExit) as error:
        reason = '出力の長さを決められず、流せなかった\n' + failure_text(error)
        broken.update(dict.fromkeys(names, reason))
        return None


def plan(lengths=None, blocked_lengths=None):
    """流す事例の一覧。名前だけを知りたいときは、`lengths` と `blocked_lengths` を省く(長さを決める事例は仮の長さで作る。名前は B の値を含まない)。"""
    items = []

    def add(kind, letter, case, name=None):
        items.append({'kind': kind, 'letter': letter, 'name': name or qualified(letter, case['name']), 'case': case})
    for case in arg_cases() + terminal_cases():
        add('cmp', 'A', case)
    scenarios = scenario_cases()
    for case in scenarios:
        if case['letter'] != 'I':
            add('cmp', case['letter'], case)
    for case in scenarios:
        if case['letter'] != 'I':
            add('units', 'L', dict(case, name='L:' + case['name']))
    for case in loop_sh_cases():
        add('loopsh', 'L', case)
    for case in scenarios:
        if case['letter'] == 'I':
            fail = case.get('fail')
            add('cmp', 'I', dict(case, strace=['-e', 'trace=write', '-e', 'inject=write:error=ENOSPC:when=%d' % fail['at']]) if fail else case)
    for case in io_cases() + sized_cases(lengths or SIZED_PLACEHOLDER):
        add('cmp', 'I', case)
    for case in blocked_cases(blocked_lengths or BLOCKED_PLACEHOLDER):
        add('blocked', 'I', case)
    for case in stderr_fsize_cases():
        add('stderrfsize', 'I', case)
    for case in budget_cases() + boundary_cases():
        add('cmp', 'D', case)
    for case in env_cases():
        add('cmp', 'J', case)
    for case in clock_cases():
        add('cmp', 'E', case)
    add('deadline', 'E', {'name': 'E:strace 実時間の期限'})
    for case in swap_cases():
        add('cmp', 'G', case)
    for case in not_read_cases():
        add('notread', 'H', case)
    for case in stop_cases():
        add('cmp', case['letter'], case)
    for case in injected_cases():
        add('inj', case['letter'], case)
    for case in fsize_cases():
        add('cmp', 'K', case)
    for case in sweep_cases():
        add('sweep', 'K', case)
    for case in double_interrupt_cases():
        add('double', 'K', case)
    for case in write_cases():
        add('writes', case['name'][:1], case)
    for case in separator_cases():
        add('separator', 'I', case)
    for case in stacked_cases():
        add('stacked', 'K', case)
    for case in load_interrupt_cases():
        add('loading', 'K', case)
    for case in output_edge_cases():
        add('edges', 'K', case)
    for case in held_cases() + mask_cases():
        add('held', 'K', case)
    return items


def execute(runner, counter, item):
    kind, letter, case, name = item['kind'], item['letter'], item['case'], item['name']
    if kind == 'cmp':
        guarded(counter, letter, name, compare_case, runner, case, counter, letter)
    elif kind == 'units':
        guarded(counter, letter, name, compare_case, runner, case, counter, letter, True)
    elif kind == 'double':
        guarded(counter, letter, name, compare_double_interrupt, runner, case, counter, letter)
    elif kind == 'writes':
        guarded(counter, letter, name, compare_writes, runner, case, counter, letter)
    elif kind == 'blocked':
        guarded(counter, letter, name, compare_blocked, runner, case, counter, letter)
    elif kind == 'separator':
        guarded(counter, letter, name, compare_separator, runner, case, counter, letter)
    elif kind == 'loading':
        guarded(counter, letter, name, compare_load_interrupt, runner, case, counter, letter)
    elif kind == 'edges':
        guarded(counter, letter, name, compare_output_edges, runner, case, counter, letter)
    elif kind == 'held':
        guarded(counter, letter, name, compare_held, runner, case, counter, letter)
    elif kind == 'stacked':
        guarded(counter, letter, name, compare_stacked, runner, case, counter, letter)
    elif kind == 'sweep':
        guarded(counter, letter, name, compare_sweep, runner, case, counter, letter)
    elif kind == 'stderrfsize':
        guarded(counter, letter, name, compare_stderr_fsize, runner, case, counter, letter)
    elif kind == 'inj':
        guarded(counter, letter, name, compare_injected, runner, case, counter, letter)
    elif kind == 'notread':
        guarded(counter, letter, name, run_not_read, runner, case, counter)
    elif kind == 'loopsh':
        guarded(counter, letter, name, check_loop_sh, runner, case, counter)
    elif kind == 'deadline':
        guarded(counter, letter, name, real_deadline, runner, counter)
    else:
        raise ValueError(kind)


def environment_facts(runner):
    """受け継いだ `RLIMIT_NOFILE` の soft の上限と、fd 1 のパイプの `st_blksize`。"""
    soft = resource.getrlimit(resource.RLIMIT_NOFILE)[0]
    if soft == resource.RLIM_INFINITY:
        soft = 1 << 30
    return soft, pipe_blksize(runner)


def check_skips(counter, letters, names, linux=None):
    """未実施の数え方。Linux は 0 件が必須(fd の上限による未実施も)。Mac は、未実施の集合が固定の一覧とちょうど同じ(流す文字の範囲で)ときだけ合格。
    戻りは、問題の一覧。"""
    linux = LINUX if linux is None else linux
    problems = []
    if linux:
        if counter.skipped:
            problems.append('Linux に未実施がある: ' + ', '.join(sorted(counter.skipped)[:5]))
        if counter.fd_skipped:
            problems.append('Linux で、fd の上限による未実施がある(soft=%s): %s' % (FD_SOFT[0], ', '.join(sorted(counter.fd_skipped)[:5])))
        return problems
    for name in sorted(MAC_FIXED - set(names)):
        problems.append('固定の一覧にだけある事例(計画に無い): ' + name)
    expected = {name for name in MAC_FIXED if name[:1] in letters and wanted(name)}
    actual = set(counter.skipped)
    for name in sorted(actual - expected):
        problems.append('固定の一覧の外の事例が飛ばされた: ' + name)
    for name in sorted(expected - actual):
        problems.append('固定の一覧の事例が飛ばされなかった(流れたか、計画に無い): ' + name)
    return problems


def final_problems(counter, letters, names):
    """全体の確かめ: 事例の名前の重複・固定の一覧と規則の一致・未実施の数え方・(全部の文字のとき)件数と `Stop` の枝の表。"""
    problems = []
    if len(names) != len(set(names)):
        problems.append('事例の名前が重複している: ' + ', '.join(sorted({n for n in names if names.count(n) > 1})[:5]))
    if mac_rule_names(names) != set(MAC_FIXED):
        problems.append('Mac の未実施の固定の一覧(mac-unsupported.json)が、規則と食い違う(--write-mac-list で作り直す)')
    problems += check_skips(counter, letters, names)
    if set(letters) == set(ALL_LETTERS) and not MATCH:
        for letter, least in MIN_CASES.items():
            have = counter.by_letter.get(letter, 0) + sum(1 for name in counter.skipped if name.startswith(letter + ':')) \
                + sum(1 for name in counter.fd_skipped if name.startswith(letter + ':'))
            if have < least:
                problems.append('%s: 事例が少ない(%d < %d)。欠けたか、流れていない' % (letter, have, least))
        problems += ['Stop の枝: ' + problem for problem in check_stop_table(counter, set(names))]
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--fixture', default='')
    parser.add_argument('--only', default='')
    parser.add_argument('--no-selftest', action='store_true')
    parser.add_argument('--match', default='', help='事例の名前に含む部分文字列(`,` 区切り)。自己検査が使う')
    parser.add_argument('--rename-fixture', default='', help='自己検査: Rust の側の出力にも、旧版と同じ固定名の置き換えを当てる(コピーの実パス)')
    parser.add_argument('--write-fd-need', action='store_true', help='fd を多く使う事例の要る数の固定値(fd-need.json)を作り直す(保守用)')
    parser.add_argument('--write-mac-list', action='store_true', help='Mac で飛ばす事例の固定の一覧を作り直す(保守用)')
    options = parser.parse_args(argv)
    if options.write_mac_list:
        print('固定の一覧を作った: %d 件' % len(write_mac_list()))
        return 0
    if options.write_fd_need:
        runner = Runner('/bin/true')
        try:
            print('固定値を作った: %d 件' % len(write_fd_need(runner)))
        finally:
            runner.close()
        return 0
    MATCH[:] = [part for part in options.match.split(',') if part]
    if not options.fixture or not os.path.isabs(options.fixture) or not os.access(options.fixture, os.X_OK):
        print('失敗: --fixture に、実行できる loop_startup_contract の絶対パスを渡してください', file=sys.stderr)
        return 1
    started = time.monotonic()
    requirements()
    require_tools() if LINUX else None
    warm_bytecode()
    if not options.no_selftest and not options.only:
        import unittest
        suite = unittest.defaultTestLoader.discover(str(HERE), pattern='test_loop_startup.py')
        result = unittest.TextTestRunner(verbosity=0).run(suite)
        if not result.wasSuccessful():
            print('失敗: 比較器の自己検査')
            return 1
    elif options.no_selftest:
        print('比較器自身の検査は省いた(--no-selftest)')
    letters = set(filter(None, options.only.split(','))) or set(ALL_LETTERS)
    broken = {}   # 長さを決められなかった事例の名前 → 理由
    runner = Runner(options.fixture, options.rename_fixture or None)
    counter = Counter()
    try:
        soft, blksize = environment_facts(runner)
        FD_SOFT[0] = soft
        print('受け継いだ RLIMIT_NOFILE の soft の上限: %d / fd 1 のパイプの st_blksize: %d' % (soft, blksize))
        lengths = blocked_lengths = None
        if 'I' in letters and LINUX:
            blocked_lengths = solved(broken, [case['name'] for case in blocked_cases(BLOCKED_PLACEHOLDER) if ' JSON' in case['name']],
                                     solve_blocked_lengths, runner)
        found = solved(broken, [case['name'] for case in sized_cases(SIZED_PLACEHOLDER)], solve_lengths, runner, blksize) if 'I' in letters else None
        if found:
            lengths, multiple = found
            print('出力の長さ T の目標: B=%d の %d 倍から(パスの長さ・状態の置き場の名前の長さ: %s)' % (blksize, multiple, ', '.join('%s=%d/%d' % x for x in lengths)))
        items = plan(lengths, blocked_lengths)
        for item in items:
            if item['letter'] not in letters:
                continue
            if item['name'] in broken and wanted(item['name']) and not mac_skip(item['name']):
                counter.add(item['letter'], False, item['name'], broken[item['name']])
            else:
                execute(runner, counter, item)
        for problem in final_problems(counter, letters, [item['name'] for item in items]):
            counter.failed.append(('全体の確かめ', problem))
    finally:
        runner.close()
        FD_SOFT[0] = None
    total = counter.ok + len(counter.failed)
    for name, detail in counter.failed:
        print('不一致: ' + name)
        print(detail)
    print('事例: %d 件(一致 %d・不一致 %d・未実施 %d・fd の上限による未実施 %d)' % (
        len(counter.ran) + len(counter.skipped) + len(counter.fd_skipped),
        counter.ok, len(counter.failed), len(counter.skipped), len(counter.fd_skipped)))
    if counter.sweep_positions:
        print('掃き出しの位置: %d 件' % counter.sweep_positions)
    if counter.write_positions:
        print('書き込みの故障(旧版で狙った write に当たった組): %d 件' % counter.write_positions)
    if 'K' in letters:
        print('読み込みの間の SIGINT: 旧版 %d 位置・Rust %d 位置 / 決めた例外(旧版だけが例外を捨てて続けた): %d 件' % (
            counter.load_positions[0], counter.load_positions[1], len(counter.load_exceptions)))
        for line in counter.load_exceptions:
            print('  決めた例外: ' + line)
        print('読み込みの間のうち、出力を溜めた後に当たった位置(標準出力は全部): 旧版 %d・Rust %d' % tuple(counter.load_after_output))
        print('出力の前後の SIGINT(旧版/Rust): 最初の write の前 %d/%d・最後の write から既定に戻すまで %d/%d・既定に戻した後 %d/%d' % (
            *counter.edge_positions['前'], *counter.edge_positions['後'], *counter.edge_positions['既定']))
        print('  除いた系呼出し(本体のスレッドが信号を止めた後と exit_group。旧版/Rust): %d/%d / 回数をずらす差し込みで流した位置: %d' % (*counter.edge_excluded, counter.shifted))
    if any(name.startswith('K:strace 重ねた') for name in counter.ran):
        print('SIGINT を重ねた組で、終わり方が旧新で違うもの: %d 件' % len(counter.stacked_differences))
        for line in counter.stacked_differences:
            print('  ' + line)
    print('文字ごと: ' + ' '.join('%s=%d' % kv for kv in sorted(counter.by_letter.items())))
    print('所要: %.0f 秒' % (time.monotonic() - started))
    if counter.failed:
        return 1
    if total == 0:
        print('失敗: 事例が 0 件')
        return 1
    if counter.skipped:
        print('未実施(Mac。固定の一覧とちょうど同じ。成功に数えない): %d 件' % len(counter.skipped))
    if counter.fd_skipped:
        print('fd の上限による未実施(成功に数えない): ' + ', '.join(sorted(counter.fd_skipped)[:5]))
    return 0


if __name__ == '__main__':
    sys.exit(main())
