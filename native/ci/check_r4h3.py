#!/usr/bin/env python3
"""R4H-3(#549)専用の比較器。旧版 host-check.py を変えず、移した関数を、同じ入力・同じ呼び出しの深さで直接比べる。

  <本家 CPython 3.10.11> -B native/ci/check_r4h3.py --fixture <r4h_contract の絶対パス> [--seed <数>] [--scale <倍率>]

- 旧版の側は `r4h_fixtures/r4h3_driver.py`(この比較器を動かす Python で動かす)、Rust の側は `r4h_contract` の部品の検査
  (`R4H_CONTRACT_PARTS=3`)。返す値と、例外の型と文を、加工せずに比べる。
- 比べるのは、関数の分(組 A〜F。控えの読みと reader の接続・マニフェストの検査・部品の欄と安全の検査・名前空間・方針と
  init の縮約・`grants` と `component_policy` の本体)と、3 コマンドの全体の分(組 G。終了コード・標準出力・標準エラー・
  フォルダが変わらないこと)。
  - 組 A: 旧テスト(`scripts/test_host_check.py`)の 3 つのクラスが、移した関数を直接呼ぶときの入力
    (`r4h_fixtures/r4h3_cases.json`。ここでは読むだけ。旧テストを変えたら、手元で `--record` を付けて作り直す)。
    同じファイルに、3 つのクラスの全部のテストの名前を「関数の比較」「コマンドの場面」(名前 → コマンド)「対象外」(名前 →
    理由)に割り当てた一覧がある。どこにも無い名前・2 か所にある名前・旧テストに無い名前は、失敗にする。
  - 組 B: 手で選んだ境目。旧版のこの範囲の `raise` を、行の番号ごとに 1 回以上通す(通せない行は `UNREACHABLE`)。
  - 組 C: 種から作る入力。関数ごとに、成功と失敗の種類の件数の下限(`FLOORS`)を確かめる。`--scale` で増やせる。
  - 組 D: 入れ子の深さの境目。旧版で最後に通る段を測り、1 段手前から 8 段先までと、結果が変わらなくなるまでを比べる。
  - 組 E: `load_state` と `verified_*` と、それを使う `grants`・`component_policy` を、旧版の `bootstrap` が作った控えで直接比べる。環境を変える場面は、旧版の結果
    (値を返すか、どの理由か)も固定の表と照らす(場面の作り方が壊れて、何も変わらなくなったことを見つけるため)。
  - 組 F: 失敗の理由の 3 つの対応表の全部の行と、表に無い文。旧版には、その文の例外を出すコピーをハッシュ値をそろえて渡し、
    Rust は対応表の関数を呼ぶ。reader の戻りの形の確かめ(`checked_components`)も、値を返すコピーで同じように比べる。
  - 組 G: `grants`・`component-policy`・`init-sanitize` を、2 つの側で同じ引数・同じ環境で起動する。
    - 旧テスト: 「コマンドの場面」に割り当てたテストの全部を動かし、テストが呼ぶ 3 コマンドを Rust と照らす。
    - loop: `loop-selftest.sh` の、3 コマンドを使う節の全部の行を、場面か「対象外の理由」に結び付けた一覧で動かす。
    - 変化・差し込み: 控えた後と、読み取りの途中の変更(消す・リンク・書き換え・権限・`SIGINT`)。
    - コピー: `guard_sha256` を変えない、コピーだけの書き換え。
    - 標準入力・深さ: `init-sanitize` の入力の形・大きさ・壊れ方と、3 コマンドの入れ子の境目。
    - git: 保持した Git 設定の `include` で起動する `git`(無い・失敗する・偽物で見る引数と環境・地域設定の 3 通り)。
    - PyYAML: PyYAML のある旧版と同じことと、PyYAML の無い旧版との差が固定の一覧だけなこと。
    - 秘匿・名前: 値の印を、旧版が出さない所に Rust も出さないことと、UTF-8 でない名前(Mac では作れないので未実施に数える)。
  - 壊した旧版: 旧版の写しの 1 か所を変えた物を、比べる行と起動で見つける。毎回流すのは固定の件数(`MUTANTS`)で、残りは
    手元で `--mutants all` を付けて流す。
  - 比較器自身の検査: `test_r4h3.py`。件数の不足・逆向きの差・前提の外の誤った判定・子の失敗が、失敗になることを確かめる。
- 認めた差は `APPROVED_CASES` の 3 種類だけ(閉じた fd 0 と、PyYAML の無い旧版との 2 つ)。ほかの差と、逆向きの差は失敗にする。
- Mac では、素の旧 `bootstrap` が控えを作れない(`/etc` がリンク)ので、監視先だけを実パスに替えた旧版で控える。Linux では
  `R4H3_SIMULATE_MAC=1` で同じ経路を流せる(終了 3。合格にはならない)。
- 比較の前提の外は、コピーの中身が移植元の `environment-guard.py` と違い、かつ `guard_sha256` と渡すハッシュ値が、書き換えた後の
  値にそろっている入力だけ。実際のハッシュ値で判定し、件数と理由を `EXCLUDED_CASES` と照らす。通常の件数に数えない。
  この入力では、Rust の結果が、コピーを変えない控えの結果と(返す値の全部で)一致し、コピーの中の目印の処理が、旧版でだけ
  動くことを確かめる。
- 組ごとの件数を固定する。0 件・不足・子の失敗・時間切れは合格にしない。最後の行が `R4H-3: 合格` で、終了 0 なら合格。
"""
import argparse
import ast
import collections
import concurrent.futures
import contextlib
import errno
import fcntl
import functools
import hashlib
import importlib.util
import json
import multiprocessing
import multiprocessing.connection
import os
from pathlib import Path
import random
import re
import resource
import select
import shlex
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
import traceback
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from support_native import run_command  # noqa: E402

SCRIPTS = ROOT / 'plugins/dev-workflow/skills/ship-task/scripts'
LEGACY = SCRIPTS / 'host-check.py'
GUARD = SCRIPTS / 'environment-guard.py'
LEGACY_SHA256 = {
    LEGACY: '62f3bed9364717214563661298d1d148209d9d75f125cd149e9ae515b923a68d',
    GUARD: '69be485e8cad2433503123d3027154ad0aba4e87c4ad3f68203ab9ae4d7486b9',
}
CASES_JSON = HERE / 'r4h_fixtures/r4h3_cases.json'
OLD_TESTS = ROOT / 'scripts/test_host_check.py'
DRIVER = HERE / 'r4h_fixtures/r4h3_driver.py'
WRAP = HERE / 'r4h_fixtures/wrap.py'
S2E_COMMANDS = HERE / 's2e_commands.py'
LOOP_SELFTEST = SCRIPTS / 'loop-selftest.sh'
WORKERS = min(4, os.cpu_count() or 1)
# 全部の組を合わせて、同時に動かす子の数。
SLOTS = max(2, min(7, os.cpu_count() or 1))
SIMULATE = 'R4H3_SIMULATE_MAC'
SIMULATE_MAC = os.environ.get(SIMULATE) == '1'
MAC = sys.platform == 'darwin' or SIMULATE_MAC
SEED = 549
BLOCK = 500          # 組 C の 1 つの塊の件数(関数 1 つにつき)
BLOCKS = 3           # `--scale 1` のときの、関数 1 つの塊の数
INNER_TIMEOUT = 570
CHILD_TIMEOUT = 5 * 60
# 値に混ぜる印。失敗の文に出たら、旧版と同じでも失敗にする。
MARK = 'SECRET_R4H3'
KIB = 1024
MIB = 1024 * KIB
MAX_TEXT = 4 * MIB
MAX_BUNDLED_BINARY = 16 * MIB
MAX_STATE = 64 * MIB


class Mismatch(AssertionError):
    pass


def load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # `@dataclass` を持つ部品が、読み込みの途中で自分を引く
    spec.loader.exec_module(module)
    return module


driver = load_module(DRIVER, 'r4h3_driver')
points, text, value_out = driver.points, driver.text, driver.value_out


# ---------------------------------------------------------------- 前提

def python_requirements():
    if os.geteuid() == 0:
        raise ValueError('R4H-3 比較は root 以外で実行してください')
    if sys.implementation.name != 'cpython' or sys.version_info[:3] != (3, 10, 11):
        raise ValueError('R4H-3 比較は本家の CPython 3.10.11 で実行してください')


def legacy_requirements():
    for path, expected in LEGACY_SHA256.items():
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f'旧版 {path.name} の SHA-256 が違う')


def fixture_path(value):
    path = Path(value)
    if not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK):
        raise ValueError('検査入口は、実行できる通常ファイルの絶対パスで指定してください')
    return path


# ---------------------------------------------------------------- 2 つの側を流す

def base_env(home):
    """2 つの側に渡す環境。利用者の設定を読まない。"""
    return {'PATH': os.environ.get('PATH', os.defpath), 'HOME': str(home), 'XDG_CONFIG_HOME': str(home) + '/.config',
            'GIT_CONFIG_NOSYSTEM': '1', 'LC_ALL': 'en_US.UTF-8' if MAC else 'C.UTF-8'}


def show(value, limit=400):
    line = json.dumps(value, ensure_ascii=True)
    return line if len(line) <= limit else line[:limit] + f'…({len(line)} 文字)'


def classify(row, reply):
    """結果の種類。旧版が投げた `raise` は行の番号、そのほかは型の名前。"""
    if 'error' in reply:
        kind = reply['error'][0]
        return f'{kind}@{reply["lines"][0]}' if kind in ('Stop', 'Unclear') and reply['lines'] else kind
    if row['op'] in ('manifest_paths_ok', 'workflow_hook_exemptions', 'held_reference', 'manifest_reference', 'policy_digest', 'component_fields', 'manifest_grants', 'plugin_agents',
                     'plugin_agent_only_paths', 'plugin_command_names', 'judge_components'):
        return 'ok' if reply['ok'] else 'ok(空)'
    return 'ok'


class Checker:
    """行を 2 つの側に流し、違いを失敗にし、件数を数える。"""

    def __init__(self, fixture, work, legacy=LEGACY, slots=None, stop=None, deadline=None):
        self.fixture, self.work, self.legacy = fixture, work, legacy
        self.slots, self.stop = slots or threading.BoundedSemaphore(SLOTS), stop or threading.Event()
        self.deadline = deadline or time.monotonic() + INNER_TIMEOUT
        self.home = work / 'home'
        self.home.mkdir(parents=True)
        # Mac の `/etc` の実パス。模擬では、代わりの空のフォルダ。
        self.real_etc = work / 'etc' if SIMULATE_MAC else os.path.realpath('/etc')
        if SIMULATE_MAC:
            self.real_etc.mkdir()
        self.counts = collections.Counter()
        self.kinds = collections.defaultdict(collections.Counter)
        self.lines = set()
        self.excluded = collections.Counter()   # 比較の前提の外: 理由 → 件数
        self.approved = collections.Counter()   # 差を認めた場面: 種類 → 件数
        self.copies = collections.Counter()     # コピーだけの書き換え: 呼び出し → 件数
        self.not_run = []                       # Mac で作れない名前の場面
        self.mutants = (0, 0)
        self.servers = []                       # 旧版を使い回すプロセス(手の空いている物)
        self.scenes = self.tested = 0

    def merge(self, other):
        for name in ('counts', 'excluded', 'approved', 'copies'):
            getattr(self, name).update(getattr(other, name))
        for key, kinds in other.kinds.items():
            self.kinds[key].update(kinds)
        self.lines |= other.lines
        self.not_run += other.not_run
        self.scenes, self.tested = self.scenes + other.scenes, self.tested + other.tested
        self.mutants = tuple(map(sum, zip(self.mutants, other.mutants)))

    @contextlib.contextmanager
    def slot(self):
        """子を 1 つ動かす枠。全部の組で分け合う。"""
        while not self.slots.acquire(timeout=0.2):
            self.check_time()
        try:
            self.check_time()
            yield
        finally:
            self.slots.release()

    def check_time(self):
        if self.stop.is_set():
            raise Mismatch('ほかの組が失敗したので止めた')
        if time.monotonic() >= self.deadline:
            raise Mismatch('比較の全体の時間の上限に当たった')

    def run(self, argv, env, raw=None):
        with self.slot():
            run = run_command(argv, cwd=str(self.work), env=env, input=raw, timeout=max(0, min(self.deadline - time.monotonic(), CHILD_TIMEOUT)))
        if run.timed_out:
            raise Mismatch(f'子が時間切れになった: {run.stderr[-2000:]!r}')
        return run

    def child(self, argv, env, raw=None):
        run = self.run(argv, env, raw)
        if run.returncode != 0 or run.stderr:
            raise Mismatch(f'子が失敗した: 終了 {run.returncode}・{run.stderr[-2000:]!r}')
        return run.stdout

    def command(self, side, flags=('-I', '-B'), legacy=None, wrap=False):
        """コマンドの全体を起動する argv の先頭。"""
        if side == 'new':
            return [str(self.fixture)]
        return [sys.executable, *flags, *([str(WRAP)] if wrap else []), str(legacy or self.legacy)]

    def reuses(self, side, run, options):
        """旧版を使い回すプロセスで動かす起動か。標準入力の形・起動のしかた・地域設定を変える場面と、深さの境目の場面(`fresh`)は除く。"""
        return side == 'old' and not options and not run.form and not run.fresh and run.env.get('LC_ALL') == base_env(self.home)['LC_ALL']

    def launch(self, side, run, **options):
        """3 コマンドの 1 回の起動。(終了コード, 標準出力, 標準エラー) を返す。

        旧版は、`reuses` の場面では、読み込んだ旧版を使い回して、分けたプロセスで動かす(`serve`)。結果が素の起動と同じことは、
        `group_loop` が確かめる。
        """
        try:
            if self.reuses(side, run, options):
                return self.served(run)
            argv = [*self.command(side, **options), *run.args]
            if run.form:
                argv = [sys.executable, '-I', '-B', str(DRIVER), 'feed', run.form, *argv]
            done = self.run(argv, run.env, run.raw)
        except Mismatch as error:
            raise Mismatch(f'{run.name}: {error}') from error
        return done.returncode, done.stdout, done.stderr

    def served(self, run):
        with self.slot():
            try:
                server = self.servers.pop()
            except IndexError:
                # 旧版を動かす子(server の子)ごと止められるように、プロセスグループを分ける。
                server = subprocess.Popen([sys.executable, '-I', '-B', str(DRIVER), 'serve', str(self.legacy), str(GUARD)], cwd=self.work, env=base_env(self.home),
                                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0, start_new_session=True)
                server.folder = tempfile.TemporaryDirectory(dir=self.work)
                os.set_blocking(server.stdin.fileno(), False)
            try:
                paths = {name: Path(server.folder.name, name) for name in ('stdin', 'stdout', 'stderr')}
                for name, path in paths.items():
                    path.write_bytes(run.raw or b'' if name == 'stdin' else b'')
                reply = self.exchange(server, json.dumps({'args': run.args, 'env': run.env, **{name: str(path) for name, path in paths.items()}}).encode() + b'\n')
                if not re.fullmatch(rb'-?[0-9]+\n', reply):
                    raise Mismatch(f'旧版を使い回すプロセスの返事の形が違う: {reply[:200]!r}')
                found = int(reply), paths['stdout'].read_bytes(), paths['stderr'].read_bytes()
            except BaseException:
                stop_server(server)
                raise
            self.servers.append(server)
        return found

    def exchange(self, server, request):
        """`server` へ 1 行を書き、返事の 1 行を待つ。書く側が詰まるときも、読む側が来ないときも、同じ上限で止まる。"""
        limit = min(self.deadline, time.monotonic() + CHILD_TIMEOUT)
        writer, reader, reply = server.stdin.fileno(), server.stdout.fileno(), b''
        while not reply.endswith(b'\n'):
            if self.stop.is_set():
                raise Mismatch('ほかの組が失敗したので止めた')
            left = limit - time.monotonic()
            if left <= 0:
                raise Mismatch(f'旧版を使い回すプロセスが時間切れになった(書き残し {len(request)} バイト・返事 {reply[:200]!r})')
            readable, writable, _ = select.select([reader], [writer] if request else [], [], min(left, 0.2))
            if writable:
                try:
                    request = request[os.write(writer, request):]
                except BrokenPipeError:
                    request = b''  # 終わったことは、読む側の終わりで分かる
            if readable:
                part = os.read(reader, 65536)
                if not part:
                    raise Mismatch('旧版を使い回すプロセスが、返事をせずに終わった')
                reply += part
        return reply

    def side(self, argv, env, rows):
        raw = b''.join(json.dumps(row, separators=(',', ':')).encode() + b'\n' for row in rows)
        replies = [json.loads(line) for line in self.child(argv, env, raw).splitlines()]
        if [reply['id'] for reply in replies] != [row['id'] for row in rows]:
            raise Mismatch('結果の行の数か順が、入力と違う')
        return replies

    def old_argv(self, *extra):
        return [sys.executable, '-I', '-B', str(DRIVER), str(self.legacy), *extra]

    def old_side(self, rows, env=None):
        ready = [{'id': row['id'], **row.get('legacy', {'op': row['op'], 'args': row['args']})} for row in rows]
        return self.side(self.old_argv(), env or base_env(self.home), ready)

    def new_side(self, rows, env=None):
        ready = [driver.expand({'id': row['id'], 'op': row['op'], 'args': row['args']}) for row in rows]
        return self.side([str(self.fixture)], {**(env or base_env(self.home)), 'R4H_CONTRACT_PARTS': '3'}, ready)

    def spread(self, rows, env=None, *, sides, workers=WORKERS):
        """`rows` を `workers` 個のプロセスに 1 行おきに配り(重い行の偏りを減らすため)、側ごとの結果を元の順で返す。"""
        rows = [dict(row, id=index) for index, row in enumerate(rows)]
        chunks = [rows[start::workers] for start in range(min(workers, len(rows)))]
        with concurrent.futures.ThreadPoolExecutor(max(1, len(chunks) * len(sides))) as pool:
            jobs = [[pool.submit(side, chunk, env) for chunk in chunks] for side in sides]
            found = []
            for parts in jobs:
                replies = [None] * len(rows)
                for start, job in enumerate(parts):
                    replies[start::workers] = job.result()
                found.append(replies)
        return rows, *found

    def old_replies(self, rows, env=None):
        return self.spread(rows, env, sides=(self.old_side,))[1]

    def pairs(self, rows, env=None, workers=WORKERS):
        """`rows`(`op`・`args`、あれば `legacy`)を両方の側に流し、(行, 旧版の結果, Rust の結果) を返す。"""
        return list(zip(*self.spread(rows, env, sides=(self.old_side, self.new_side), workers=workers)))

    def outside(self, row):
        """比較の前提の外か。書き換えたコピーのハッシュ値が、控えと渡す値の両方にそろっているかで決める。"""
        if row['op'] not in STATE_OPS[1:]:
            return False
        return self.outside_files(*(driver.value_in(row['args'][name]) for name in ('state', 'expected')))

    def outside_files(self, state, expected):
        try:
            files = Path(state), Path(state).parent / 'environment-guard.py'
            if not all(path.is_file() for path in files):  # FIFO を開いて止まらないように、先に種類を見る
                return False
            raw = files[0].read_bytes()
            if hex_of(raw) != expected:
                return False
            copy = hex_of(files[1].read_bytes())
            return copy != LEGACY_SHA256[GUARD] and copy == json.loads(raw)['guard_sha256']
        except (OSError, ValueError, TypeError, KeyError):
            return False

    def judge(self, group, row, old, new):
        """1 件の旧版と Rust を照らして数える。"""
        self.lines.update(old.get('lines', ()))
        outcome = {name: old[name] for name in ('ok', 'error') if name in old}
        if group == 'E' and self.outside(row):
            raise Mismatch(f'比較の前提の外の入力を、ふつうの比較に混ぜた: {show(row)}')
        if outcome != {name: item for name, item in new.items() if name != 'id'}:
            raise Mismatch(f'組 {group} の {row["op"]} が違う\n入力 {show(row, 3000)}\n旧版 {show(old)}\nRust {show(new)}')
        if 'error' in new and MARK in text(new['error'][1]):
            raise Mismatch(f'組 {group} の {row["op"]} の失敗の文に、値の印が出た: {show(row)}')
        self.counts[group] += 1
        self.kinds[group, row['op'] + (f'({row["tag"]})' if 'tag' in row else '')][classify(row, old)] += 1

    def compare(self, group, rows, env=None):
        found = self.pairs(rows, env)
        for item in found:
            self.judge(group, *item)
        return found


def stop_server(server):
    """使い回すプロセスを、旧版を動かしている子ごと止めて回収する。"""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(server.pid, signal.SIGKILL)
    server.wait()
    server.stdin.close()
    server.stdout.close()
    server.folder.cleanup()


def close_servers(checker):
    # 残っているのは手の空いている物だけなので、止めてよい。
    while checker.servers:
        stop_server(checker.servers.pop())


def case(op, **args):
    return {'op': op, 'args': args}


# ---------------------------------------------------------------- 入力の部品

def part(relative, raw, *, root='/r', kind='plugin', **values):
    """部品の 1 つ。`raw` は文字列かバイト列。"""
    key = values.pop('key', None) or f'component:{kind}:{root}/{relative}'
    held = values.pop('held', None)
    item = {'key': points(key), 'kind': points(kind), 'root': points(root), 'relative': points(relative),
            'path': points(f'{root}/{relative}'), 'raw': (raw if isinstance(raw, bytes) else raw.encode('utf-8', 'surrogatepass')).hex()}
    item.update({name: value_out(value) for name, value in values.items()})
    if held is not None:
        item['held_directories'] = list(map(points, held))
    return item


PLUGIN_JSON = '.claude-plugin/plugin.json'
EMPTY_JSON = ('null', '{}', '[]', '""')
RESERVED = ('checkup', 'design', 'doctor', 'plugin-authoring')
HEX_A, HEX_B = 'a' * 64, 'b' * 64


def definition(primary, kind='personal-skill', alias=None, public=True, model=True, plugin=None, loader='skill', sha=HEX_A):
    optional = lambda value: None if value is None else points(value)
    return {'primary': points(primary), 'alias': optional(alias), 'kind': points(kind), 'loader': points(loader),
            'path': points('/r/' + 'x'), 'public': public, 'model': model, 'plugin': optional(plugin), 'content_sha256': points(sha)}


def namespace(definitions=(), routes=(), lookup=(), invocation=(), model=(), public=()):
    names = lambda values: list(map(points, values))
    return {'definitions': list(definitions), 'routes': [[points(name), points(target), user, by_model] for name, target, user, by_model in routes],
            'lookup_names': names(lookup), 'invocation_names': names(invocation), 'model_invocation_names': names(model), 'public_names': names(public)}


# ---------------------------------------------------------------- 部品の一覧(Phase 2)

def front(*lines, body='本文\n'):
    return '---\n' + ''.join(line + '\n' for line in lines) + '---\n' + body


# frontmatter の本文(`---` の間)の境目。`component_fields` と、その結果を使う 3 つの関数に渡す。
FIELD_KEYS = ('hooks', 'Hooks', 'ho-oks', 'modules', 'mcpServers', 'mcp_servers', 'MCP-SERVERS', 'permissionMode', 'permission-mode', 'skills', 'name', 'user-invocable', 'userInvocable', 'disable-model-invocation', 'description', 'a')
FIELD_VALUES = ('', '{}', '[]', 'null', '~', 'x', 'true', 'false', 'True', '"true"', "'plan'", 'plan', 'default', 'manual', 'acceptEdits', 'dontAsk', 'auto', 'bypassPermissions', '# x', 'x # y', 'plan # y', 'plan#y', '|', '>', '>-', '{a: 1}', '[a]', '[a, b]',
                '"a"', '"a', '&a x', '*a', '!x', '@x', 'a: b', ' x ', '\tx\t', 'x\ty', 'a\u3000', '\\', '-', '- a', 'é', 'A', 'a_b:c', '-a', 'yes')
FIELD_LINES = (
    ('hooks:', '  x: 1'), ('hooks:', '\tx: 1'), ('hooks:', '- x'), ('hooks:', '-'), ('hooks:', '-x'), ('hooks:', '-\tx'), ('hooks:', '', '# c', '  - x'), ('hooks:', 'x'), ('hooks: {}', '  x'), ('hooks: {}', 'a: 1', '  x: 1'),
    ('skills:', '- a', '- b'), ('skills:', '  - a', '  - b'), ('skills:', '- a', '  x'), ('skills:', '  x', '- a'), ('skills: x', '- a'), ('skills: []', '- a'), ('skills:', '- "a"', "- 'b'", '-   c  '), ('skills:', '-', '- '), ('skills:', '-a'),
    ('skills:', '- a # c'), ('skills:', '-\u3000a'), ('skills:', '- a', 'name: b'), ('skills:', '- a', 'skills: b'), ('name: a', 'name: a'), ('name: a', 'Na-me: b'), ('hooks: {}', 'Hooks: {}'), ('  hooks: x',), ('\thooks: x',), ('  a: x',), ('  a\\b',),
    ('  <<: *a',), ('<<: *a',), ('{a: b}',), ('[a: b',), ('? a: b',), ('"hooks": x',), ("'hooks': x",), ('"h\\u006foks": x',), ('"a": x',), ('a b: x',), ('hooks x: 1',), ('1a: x',), ('é: x',), ('x\\: 1',), ('hooks',), ('x hooks',), ('x\\',), ('x',), ('- hooks: x',), ('- a',),
    ('d: |', '  hooks: x', '  y', 'name: a'), ('d: >', '- hooks: x'), ('d: |', '  a', 'hooks: x'), ('d: x', '  hooks: y'), ('d: x', '  y'), ('d:', '  mcp.servers: 1'), ('d:', '  mcp servers'), ('d:', '  mcp  servers'), ('d:', '  permission\u2003mode'),
    (': x',), (' : x',), ('name : a',), ('name\u3000: a',), ('\u3000name: a',), ('\x1fname: a',), ('na\u200bme: a',), ('hook\u017f: x',), ('s\u212aills: x',), ('user\u0131nvocable: true',), ('user\u0130nvocable: true',), ('d: a\x1chooks: x',), ('d: a\x1dhooks: x',),
    ('d: a\x1ehooks: x',), ('d: a\x85hooks: x',), ('d: a\u2028hooks: x',), ('d: a\u2029b',), ('d: a\x0bb',), ('d: a\x0cb',), ('d: a\rhooks: x',), ('d: a\r', 'name: b\r'), ('d: a\x1c', '\x1chooks: {}'), ('d: a\x1c- b',), ('skills:\x1c- b',), ('hooks:\x1c x',), ('#hooks: x',), ('  # hooks',), ('hooks: #x',),
    ('user-invocable: false', 'disable-model-invocation: true', 'name: a'), ('user-invocable:', '- true'), ('user-invocable: maybe',), ('disable-model-invocation: 1',), ('name:',), ('name: "a"',), ('name: "a\\n"',), ('name: a b',), ('name: [a]',), ('permissionMode:', '  plan'), ('permissionMode: "auto"',),
    ('permissionMode: [plan]',), ('modules: x', 'hooks: {}'), ('modules: x', 'mcpServers: x'), ('hooks: x', 'modules: x', 'mcpServers: x', 'permissionMode: x'), ('mcpServers: x', 'permissionMode: auto'), ('hooks: ""',), ("hooks: ''",), ('hooks: Null',), ('hooks: {}  # x',), ('hooks: {} #',), ('hooks: { }',))
# 範囲の読み方が分かれる形(開きと閉じの `---`・先頭の空白)と、大きさの境目。
FIELD_TEXTS = ('', '-', '--', '---', '---\n', '---\n---', '---\n---\n', '---\n\n---\n', 'x', 'hooks: x', '---x\nhooks: x\n---\n', '---x\na: x\n---\n', '----\nhooks: x\n----\n', '---\nhooks: x', '---\na: x', '---\nhooks: x\n--- x\n', '---\na: x\n--- x\n', '---\nhooks: x\n---x', '---\na: b---\nhooks: x\n---\n',
               '---\na: b---c\n---\n', '---\na: b\n ---\nhooks: x\n---\n', '---\na: b\n--- \t\nhooks: x\n---\n', '--- \t\nhooks: x\n---\n', '---\u3000\nhooks: x\n---\n', '---\u3000\na: x\n---\n', '---\ufeff\nhooks: {}\n---\n', '---\r\nhooks: {}\r\n---\r\n', '---\r\nhooks: x\r\n---', '---\rhooks: x\r---\r', '\r\n---\nhooks: x\n---\n',
               ' ---\nhooks: x\n---\n', '\ufeff---\nhooks: x\n---\n', '\ufeff\ufeff\u200b \t---\nhooks: x\n---\n', '\u3000---\nhooks: x\n---\n', '\x0b---\nhooks: x\n---\n', 'a\n---\nhooks: x\n---\n', '---\n\n\nhooks: {}\n\n\n---\n', '---\n---\nhooks: x\n---\n', '---\na: 1\n...\nhooks: x\n---\n', '---\n\\---\n---\n', '---\na: ---\n---\n',
               '---\n%s\n---\n' % ('x' * 65536), '---\n%s\n---\n' % ('x' * 65537), '---\n%s\n---\n' % ('é' * 65536), '---\n%s\n---\n' % ('\U0001f600' * 65537), '---\na: \x00\n---\n', '---\nhooks\x00: x\n---\n')


def raw_hex(value):
    return (value if isinstance(value, bytes) else value.encode('utf-8', 'surrogatepass')).hex()


def field_cases(raw):
    """1 つの本文を、欄を読む 3 つの関数に渡す(`component_frontmatter_security` は 2 つの役割で)。"""
    raw = raw_hex(raw)
    yield case('component_fields', raw=raw)
    yield case('component_frontmatter', raw=raw)
    for agent in (False, True):
        yield case('component_frontmatter_security', raw=raw, agent=agent)


def field_rows():
    texts = [front(f'{key}: {value}' if value else f'{key}:') for key in FIELD_KEYS for value in FIELD_VALUES]
    texts += [front(*lines) for lines in FIELD_LINES] + [front(*lines).replace('\n', '\r\n') for lines in FIELD_LINES] + [front(*lines, 'name: z') for lines in FIELD_LINES] + list(FIELD_TEXTS)
    for raw in (*texts, b'\xff', b'---\nhooks: \xff\n---\n', b'---\na: x\n---\n\xff', b'---\nhooks: \xed\xa0\x80\n---\n'):
        yield from field_cases(raw)
    yield case('scan_marker')
    yield case('scan_fields')


JSON_FILES = ('null', '{}', '[]', '""', '0', '0.0', 'false', '1', '{"hooks": {}}', '{"hooks": []}', '{"hooks": null}', '{"hooks": {}, "a": 1}', '{"hooks": {"a": []}}', '[1]', '{', '', '{"a":1,"a":2}')
LABEL_PATHS = ('SKILL.md', 'hooks.json', 'hooks/hooks.json', 'a\\hooks.json', 'a/Hooks.json', 'xhooks.json', 'a/hooks.json.md', 'mods/a.js', 'x/modules/a.ts', 'x\\mods\\a.tsx', 'mods/.js', 'mods/a.jsx', 'mods/a.mjs', 'mods/a.cjs', 'mods/a.cts', 'mods/a.mts', 'mods/a.mtsx', 'mods/a.b.js', 'mods/a/b.js', 'xmods/a.js', 'Mods/a.js',
               'mods/a.js\n', 'mods/a\nb.js', 'mods//a.js', 'mods/a.JS', 'mods.js', 'a.js', 'plugin.json', 'a/xplugin.json', '.claude-plugin/plugin.json', 'plugin.jsonx', '')


def security_rows():
    row = lambda raw, label, agent=False, depth=4: case('component_security', raw=raw_hex(raw), label=points(label), agent=agent, depth=depth)
    for label in LABEL_PATHS:
        for raw in (*JSON_FILES, front('hooks: x'), front('hooks: {}'), '{"hooks": 1, "mods": 1}'):
            yield row(raw, label)
        yield row(front('hooks: x'), label, True)
    values = ('null', '{}', '[]', '""', '0', 'false', 'true', '1', '"x"', '{"a": 1}', '[1]', '[null]', '{"hooks": 1}', '[{"hooks": 1}]', '[[], {"x-y": {"modules": "a"}}]', '[0, 1, 2, 3, 4, 5, 6, 7, 8, 9, {"mcpServers": 0}]')
    for name in ('hooks', 'Ho_oks', 'modules', 'mcpServers', 'mcp-servers', 'x', '', 'é', '\ud800', 'hook\u017f'):
        for value in values:
            for form in ('{%s: %s}', '[{%s: %s}]', '{"a.b": [{%s: %s}]}'):
                yield row(form % (json.dumps(name), value), 'plugin.json')


COMMAND_ITEMS = ('1', 'null', '[]', '{}', '{"source": null}', '{"source": "./a.md"}', '{"source": "a.md"}', '{"source": "/a.md"}', '{"source": "../a.md"}', '{"source": ["a.md"]}', '{"source": 1}', '{"source": ""}', '{"content": ""}', '{"content": null}', '{"content": 1}', '{"content": "x"}',
                 '{"source": "./a.md", "content": "a"}', '{"source": "./a.md", "content": "b"}', '{"source": "./two.md"}', '{"source": "./none.md"}', '{"source": "commands"}', '{"content": "\\ud800"}', '{"allowedTools": null}', '{"allowedTools": []}', '{"allowedTools": ["Read(a)", "Bash(ls, x)"], "content": "x"}',
                 '{"allowedTools": "Read"}', '{"allowedTools": ["Read", 1]}', '{"allowedTools": ["Read(a", "b)"]}', '{"allowedTools": [""]}', '{"allowedTools": ["a b", ",", "Read(\\u00e9)"]}', *('{"content": %s}' % json.dumps(front(*lines)) for lines in (
                     ('allowed-tools: Read(a), Write(b)',), ('allowed-tools:',), ('allowed-tools: [Read(a)]',), ('allowed-tools:', '  - Read(a)', '  - Bash(ls)'), ('Allowed-Tools: x',), ('allowed-tools: x', 'allowed-tools: y'), ('a: "\\x41"',), ('hooks: x',), ('hooks: {}', 'allowed-tools: Read(a)'), ('name: A',), ('name: q',), ('user-invocable: false',), ('mcpServers: x',))))
MANIFEST_VALUES = ('null', '{}', '[]', '""', '0', 'false', 'true', '1', '"./a.md"', '"a.md"', '"./commands"', '"commands/"', '"./"', '"."', '"./skills"', '"./skills/s"', '"././skills/s/"', '"skills/s/SKILL.md"', '"./agents"', '"./agents/g.md"', '"./empty"', '"./none"', '"../x"', '"/x"', '["./a.md", "./commands"]', '["./a.md", 1]', '[1]', '["./skills", "./skills/s"]',
                   '["./SKILL.md"]', '["./custom/x"]', '["./custom"]', '["./custom/x", "./custom"]', '["./commands/d", "./a.md"]', *('{"r": %s}' % item for item in COMMAND_ITEMS), '{"P:r": {"content": "x"}}', '{"p:r": {"content": "x"}}', '{"r": {"content": "x"}, "s": {"content": "y"}}', '{"": {"content": "x"}}', '{"A": {"content": "x"}}')


def plugin_files(manifest, *, root='/p', plugin=None, source=None, extra=()):
    """plugin 1 つ分の部品。`a.md`・`commands`・`skills`・`agents`・`custom` のほか、`two.md` が 2 つ重なる。"""
    values = {name: value for name, value in (('plugin', plugin), ('source', source)) if value is not None}
    held = ['', 'commands', 'skills', 'skills/s', 'agents', 'empty', 'custom']
    files = [(PLUGIN_JSON, manifest), ('a.md', 'a'), ('two.md', '1'), ('two.md', '2'), ('SKILL.md', front('name: root')), ('commands/c.md', front('name: c2')), ('commands/d/e.MD', 'e'), ('skills/s/SKILL.md', front('name: s2')), ('skills/s/x.md', 'x'), ('agents/g.md', front('skills:', '- s')),
             ('custom/x/SKILL.md', front('name: cx')), ('custom/y/skill.md', 'y')]
    return [part(name, raw, root=root, held=held, **values) for name, raw in files] + list(extra)


TREE_OPS = ('component_manifests', 'plugin_agents', 'plugin_agent_only_paths', 'checked_component_security', 'component_namespace', 'plugin_command_names')
ALLOW = ('Read(docs/**)', 'Bash(git log *)', 'Bash(ls)')


def tree_cases(components, ops=TREE_OPS, allow=ALLOW, classifier=False, namespace_=None):
    """1 つの部品の一覧を、一覧を受ける関数の全部に渡す。`depth` は、`grants` か `component_policy` のフレームから。"""
    for op in ops:
        yield case(op, components=components, depth=3)
    yield case('agent_preloads', components=components, namespace=namespace_ or namespace(lookup=['p:s', 'p:c', 's', 'c']), depth=3)
    yield case('judge_components', held=value_out({}), components=components, allow=list(map(points, allow)), classifier=classifier, depth=3)


def manifest_trees():
    """plugin のマニフェストの形ごとの一覧。"""
    for field in ('commands', 'skills', 'agents'):
        for value in MANIFEST_VALUES:
            yield plugin_files('{"name": "p", "%s": %s}' % (field, value))
    for raw in ('', '{', 'null', '[]', '1', '{"name": "p", "name": "p"}', '{}', '{"name": 1}', '{"name": "P"}', '{"name": "q"}', '{"name": "p", "agents": "./agents/g.md", "commands": "./agents/g.md"}', '{"name": "p", "agents": "./agents/g.md", "skills": "./agents"}', '{"name": "p", "agents": "./a.md", "commands": {"r": {"source": "./a.md"}}}',
                '{"name": "p", "agents": "./skills/s/SKILL.md"}', '{"name": "p", "agents": "./SKILL.md"}', '{"name": "p", "agents": "./commands"}', '{"name": "p", "agents": "./custom/y", "skills": "./custom/y"}', '{"name": "p", "hooks": 1}', '{"name": "p", "mcpServers": 1}'):
        for plugin in (None, 'p@m', 'p', 'q@m', 'p@a@m', '@m', '', 1, 'P@m'):
            yield plugin_files(raw, plugin=plugin)


def alias_part(kind, name, alias=None, *more, body='本文\n'):
    relative = f'{name}/SKILL.md' if kind.endswith('-skill') else f'{name}.md'
    return part(relative, front(*([f'name: {alias}'] if alias else []), *more, body=body), root='/' + kind, kind=kind)


RANKED = ('personal-command', 'personal-skill', 'enterprise-command', 'enterprise-skill')


def space_trees():
    """利用者と組織の設定の、名前・別名・順位の一覧。"""
    for relative in ('a.md', 'a/b.md', '.md', 'a/.md', 'A.md', 'a.MD', 'a.txt', 'a..md', 'a/SKILL.md', 'a/skill.md', 'a/s\u212aill.md', 'a/b/SKILL.md', 'SKILL.md', '/SKILL.md', 'synced/SKILL.md', 'Synced/SKILL.md', 'synced.md', 'anthropic-skills/SKILL.md', 'Anthropic-Skills/a.md', 'anthropic-skills:x.md', 'x/anthropic-skills:y.md', 'anthropic-skillsx.md', 'a b/SKILL.md', 'é.md'):
        for kind in (*RANKED, 'personal-agent', 'plugin', 'marketplace-manifest', 'x-skill', '-command'):
            for lines in ((), ('name: z',), ('name: anthropic-skills',), ('name: Z',)):
                yield [part(relative, front(*lines), kind=kind, root='/u')] + ([part(PLUGIN_JSON, '{"name": "p"}', root='/u')] if kind == 'plugin' else [])
    for first in RANKED:
        for second in RANKED:
            for lines in ((), ('user-invocable: false',), ('disable-model-invocation: true',)):
                yield [alias_part(first, 'a'), alias_part(second, 'a', None, *lines)]
                yield [alias_part(first, 'a', 'z'), alias_part(second, 'b', 'z', *lines)]
                yield [alias_part(first, 'a', 'b'), alias_part(second, 'b', 'a', *lines)]
                yield [alias_part(first, 'a', 'z'), alias_part(second, 'a', 'y', *lines), alias_part('personal-skill', 'c', 'z')]
    for order in ((0, 1, 2, 3), (3, 2, 1, 0), (1, 3, 0, 2)):
        yield [alias_part(RANKED[index], 'abcd'[index], 'z') for index in order]
        yield [alias_part(RANKED[index], 'a', 'wxyz'[index]) for index in order]
    yield [alias_part('personal-skill', 'a', None, body='1'), alias_part('personal-skill', 'a', None, body='2')]
    yield [alias_part('personal-skill', 'a'), dict(alias_part('personal-skill', 'a'), path=points('/other'))]
    yield []


def folder_trees():
    """skill のフォルダの中の plugin と、plugin の名前の頭の決まり方の一覧。"""
    for kind in (*RANKED, 'plugin'):
        for relative in ('f/' + PLUGIN_JSON, 'f//' + PLUGIN_JSON, 'f/g/' + PLUGIN_JSON, '/' + PLUGIN_JSON, PLUGIN_JSON, 'Synced/' + PLUGIN_JSON, 'synced/' + PLUGIN_JSON, 'Anthropic-skills/' + PLUGIN_JSON, 'anthropic-skills:x/' + PLUGIN_JSON, 'fx.claude-plugin/plugin.json'):
            for raw in ('{"name": "p"}', '{"name": "P"}', '{"name": 1}', '{}', '[]', '{', '{"name": "p", "skills": "./skills", "agents": "./n.md"}'):
                yield [part(relative, raw, kind=kind, root='/u'), *(part('f/' + name, body, kind=kind, root='/u', held=['f', 'f/skills', 'g', 'f/']) for name, body in (
                    ('SKILL.md', front('name: s1')), ('skills/t/SKILL.md', front('name: t1')), ('commands/c.md', 'c'), ('n.md', front('hooks: x')), ('.mcp.json', '{}'))), part('g/SKILL.md', 'g', kind=kind, root='/u')]
    manifest = lambda name, plugin=None, root='/p', **values: part(PLUGIN_JSON, json.dumps({'name': name}), root=root, **({'plugin': plugin} if plugin is not None else {}), **values)
    skill = lambda **values: part('skills/s/SKILL.md', 's', root='/p', **values)
    yield from ([skill()], [skill(plugin='p@m')], [skill(plugin=0)], [skill(plugin=1)], [skill(plugin=['p'])], [skill(plugin='')], [manifest('p'), manifest('q'), skill()], [manifest('p'), manifest('p'), skill()], [manifest('p', 'p@m'), manifest('p', 'p@n'), skill()], [manifest('p', 'p@m'), manifest('p', 'p@m'), skill()],
                [manifest('p', 'p@m'), manifest('p', 'q@n'), skill(plugin='p')], [manifest('q', 'p@m'), skill()], [manifest(1, 'p@m'), skill()], [manifest('p', 'p@m', root='/q'), skill()], [manifest('p', ['x']), skill()], [manifest('p', {'x': 1}), manifest('p', 1), skill()], [manifest('p', 1), manifest('p', 1.0), skill()], [manifest('p', True), manifest('p', 1), skill()],
                [manifest('p', source='marketplace-source'), skill(source='marketplace-source')], [manifest('p'), manifest('p', source='marketplace-source'), skill()], [part('SKILL.md', 'x', root='/p/.x', plugin='p')], [part('SKILL.md', 'x', root='/', plugin='p')], [part('SKILL.md', 'x', root='/p/a', plugin='p', source='skill-folder-plugin')], [part('SKILL.md', front('name: z'), root='/p/A', plugin='p')],
                [part('skills/s/SKILL.md', front('name: p:s'), plugin='p')], [part('commands/p:c.md', 'x', plugin='p')], [part('commands/p.md', 'x', plugin='p')], [part('commands/pc.md', front('name: p'), plugin='p')])


def market_trees():
    """選んだ marketplace の項目を、plugin の root に結ぶ一覧。"""
    entry = {'name': 'p', 'source': './p'}
    installed = plugin_files('{"name": "p"}', root='/i', plugin='p@m')
    held = plugin_files('{"name": "p"}', root='/mk/p', plugin='p@m', source='marketplace-source')
    def market(entry=entry, source='/mk', plugin='p@m', **values):
        source = {} if source is None else {'source': source}
        return part('.claude-plugin/marketplace.json', json.dumps({'plugins': [entry]}), kind='marketplace-manifest', root='/mk', entry=[{'plugin': plugin, 'entry': entry}], **source, **values)
    for parts in ([], installed, held, [*installed, *held], [*held, *installed]):
        for value in (entry, dict(entry, source='p'), dict(entry, source='././p/'), dict(entry, source='./q'), dict(entry, source='.'), dict(entry, source=None), {'name': 'p'}, dict(entry, source=['./p']), dict(entry, source=[]), dict(entry, strict=True), dict(entry, strict=1), dict(entry, commands={'r': {'content': 'x', 'allowedTools': ['Write']}}),
                      dict(entry, commands='./commands'), dict(entry, skills=['./custom']), dict(entry, agents='./a.md'), dict(entry, name='q'), dict(entry, hooks='./a.md'), dict(entry, z=[1.5, 'é\ud800', None, True])):
            yield [market(value), *parts]
        for source in ('/mk/', '/mk//', '/', 'mk', '', '/mk/x', None, 1, ['/mk']):
            yield [market(source=source), *parts]
        yield [market(plugin='q@m'), *parts]
    yield [market(), *held, *(dict(item, plugin=value_out(['p@m'])) for item in installed)]
    yield [market(dict(entry, source='/mk/p')), *held]
    two = part('.claude-plugin/marketplace.json', json.dumps({'plugins': [entry, dict(entry, name='q', source='./q')]}), kind='marketplace-manifest', root='/mk', source='/mk', entry=[{'plugin': 'p@m', 'entry': entry}, {'plugin': 'q@m', 'entry': dict(entry, name='q', source='./q')}])
    yield [two, *held, *plugin_files('{"name": "q"}', root='/mk/q', plugin='q@m'), *installed]


def edge_trees():
    """役割の重なり・順位の置き換え・字面の大文字と小文字など、上の一覧では結果が分かれない形。"""
    manifest = lambda raw, **values: part(PLUGIN_JSON, raw, root='/p', held=['', 'commands'], **values)
    bad = front('hooks: x')
    # ID が空の部品は、同じ root のマニフェストの ID を使う。
    for plugin in ('', 0, None, False):
        for name in ('p', 'q'):
            yield [manifest('{"name": "%s"}' % name, plugin='p@m'), part('skills/s/SKILL.md', 's', root='/p', plugin=plugin)]
    # root そのものを指す参照。
    for source in ('./', '././', './commands', './commands/'):
        yield [manifest('{"name": "p", "commands": "%s"}' % source), part('a.md', 'a', root='/p'), part('commands/c.md', 'c', root='/p'), part('x/y.md', 'y', root='/p')]
    # 同じ本文を、別名のある読み方と無い読み方で登録する。
    for name in ('s', 't'):
        yield [manifest('{"name": "p", "skills": "./skills/s"}'), part('skills/s/SKILL.md', front(f'name: {name}'), root='/p')]
    # 順位の高い定義は、置き換えた先の位置に残る。別名の競合は、その並びで決まる。
    low = [alias_part('personal-skill', name, alias) for name, alias in (('a', None), ('b', 'z'), ('c', 'z'))]
    for order in ((0, 1, 2, 3), (1, 0, 2, 3), (1, 2, 0, 3), (3, 0, 1, 2), (1, 2, 3, 0)):
        yield [[*low, alias_part('enterprise-skill', 'a', 'z')][index] for index in order]
    for relative in ('agents/g.md', 'agents/G.MD', 'agents/x/g.Md', 'agents/g.txt'):
        for raw in (front('skills: [zz]'), bad, front('skills:', '- s')):
            yield [part(relative, raw, root='/p')]
            # 同じファイルを、command か skill としても読む。
            for kind, other in (('personal-command', 'g.md'), ('personal-skill', 'x/SKILL.md'), ('personal-agent', 'g.md')):
                yield [part(relative, raw, root='/p'), dict(part(other, raw, root='/p/agents', kind=kind), path=points('/p/' + relative))]
    for name in ('skill.md', 'SKILL.md', 'Skill.md', 'x/skill.md', 'xskill.md'):
        for skills in ('./' + name, './'):
            yield [manifest(json.dumps({'name': 'p', 'agents': './' + name, 'skills': skills})), part(name, bad, root='/p')]
    for name in ('x.md', 'x.MD', 'x.Md', 'x.txt', 'hooks.json', 'a/hooks.json', 'xhooks.json', 'Hooks.json', 'mods/a.js', 'modules/a.js', 'x/modules/a.ts', 'modules/a/b.js', 'modules/a.jsx', 'Modules/a.js'):
        for raw in (bad, '{"hooks": 1}', '{"hooks": {}}', '{}'):
            yield [part(name, raw, root='/p')]


def preload_rows():
    known = namespace(lookup=['a', 'b', 'p:a', ''])
    for lines in (('skills:',), ('skills: []',), ('skills: null',), ('skills: ~',), ('skills: a',), ('skills: [a]',), ('skills: [a, b]',), ('skills: ["a", \'p:a\']',), ('skills: [a',), ('skills: a]',), ('skills: []]',), ('skills: [[a]]',), ('skills: ["\\"a\\""]',), ("skills: ['\"a\"']",), ('skills: [a,]',), ('skills: [,]',), ('skills: [a, z]',), ('skills: [A]',), ('skills: [""]',),
                  ('skills:', '- a', '- b'), ('skills:', '- z'), ('skills:', '- "a"'), ('skills:', '- "a'), ('skills:', '- [a]'), ('skills:', '-'), ('skills:', '- a b'), ('skills:', '  a'), ('skills: [', '  a]'), ('skills: {}',), ('name: a',), ()):
        for kind, relative, root in (('personal-agent', 'x.md', '/u'), ('enterprise-agent', 'x', '/u'), ('plugin', 'agents/x.md', '/p'), ('plugin', 'x.md', '/p'), ('personal-skill', 'x.md', '/u')):
            yield case('agent_preloads', components=[part(relative, front(*lines), kind=kind, root=root), part(PLUGIN_JSON, '{"name": "p", "agents": ["./x.md"]}' if relative == 'x.md' else '{}', root='/p')], namespace=known, depth=3)


def grant_trees():
    """`grants` の後半の、部品ごとの判定の一覧。"""
    lines = (('allowed-tools: Read(docs/**)',), ('allowed-tools: Read',), ('allowed-tools: Bash(git log --oneline)',), ('allowed-tools: Bash(rm *), Bash(ls), Write(x)',), ('allowed-tools: Bash(ls), Monitor(x)',), ('allowed-tools: "Read(docs/**)"',), ('allowed-tools:', '  - Bash(ls)', '  - Bash(rm)'), ('allowed-tools: ',), ('allowed-tools: Read(%s)' % MARK,), ('Allowed-Tools: x',),
             ('allowed-tools: x', 'allowed-tools: y'), ('a: "\\x"',), ('a: b',))
    for item in lines:
        for relative in ('a/SKILL.md', 'a/x.md', 'a/x.MD', 'a/x.txt', 'a\\SKILL.md', 'a/.md'):
            yield [part(relative, front(*item), kind='personal-skill', root='/u')]
        yield [part('x.md', front(*item), kind='personal-command', root='/u'), part('y.md', front(*item), kind='enterprise-agent', root='/u'), part('a.txt', front(*item), kind='personal-skill', root='/u')]
    bad, wide = front('allowed-tools: x', 'allowed-tools: y'), front('allowed-tools: Bash(rm), Bash(cp)')
    for count in (24, 25, 26, 49, 50, 51, 60):
        yield [part(f'c{index}.md', bad if index % 2 else wide, kind='personal-command', root='/u') for index in range(count)]
        yield [part(f'c{index}.md', bad, kind='personal-command', root='/u') for index in range(count)]
    yield [part('b.md', bad, kind='personal-command', root='/u', key='k2'), part('a.md', wide, kind='enterprise-command', root='/u', key='k1'), part('c.md', wide, kind='personal-agent', root='/u', key='k1')]
    yield [part('x\\.claude-plugin\\plugin.json', raw, root='/p') for raw in ('{"commands": {"r": {"allowedTools": ["Write(x)"]}}}',)]
    for raw in ('{', '[]', '{"skills": 1}', '{"commands": {"r": 1}}', '{"commands": {"r": {"allowedTools": ["Bash(ls)", "Bash(rm)"]}}}'):
        yield [part('x\\.claude-plugin\\plugin.json', raw, root='/p')]


def component_rows():
    for raw in ('', '{', '[]', 'null', '{}', '{"a":1,"a":1}'):
        yield case('manifest_grants', raw=raw_hex(raw), depth=3)
    for field in ('commands', 'skills', 'agents', 'Commands'):
        for value in MANIFEST_VALUES:
            for depth in (3, 4):
                yield case('manifest_grants', raw=raw_hex('{"%s": %s}' % (field, value)), depth=depth)
    yield from preload_rows()
    for components in (*manifest_trees(), *space_trees(), *folder_trees(), *market_trees(), *edge_trees()):
        yield from tree_cases(components)
    for components in grant_trees():
        for classifier in (False, True):
            yield from list(tree_cases(components, (), classifier=classifier))[1:]


# ---------------------------------------------------------------- 組 A

OLD_CLASSES = ('ComponentPolicyTests', 'GrantsTests', 'DirectAllowTests')
ASSIGNED = ('関数の比較', 'コマンドの場面', '対象外')
COMMANDS = ('grants', 'component-policy', 'init-sanitize')


def recorded_component(item):
    """旧テストの部品。比べる関数が読まない `key`・`path` は、無ければ空にする。"""
    out = {name: points(item.get(name, '')) for name in driver.COMPONENT_TEXTS}
    out['raw'] = item['raw'].hex()
    out.update({name: value_out(item[name]) for name in driver.COMPONENT_VALUES if name in item})
    return out


def recorded_space(space):
    """名前空間。定義の `path` は、比べる関数の結果に出ないので、一時フォルダのパスを残さないように名前だけにする。"""
    definitions = [definition(item['primary'], item['kind'], item['alias'], item['public'], item['model'], item['plugin'], item['loader'], item['content_sha256']) for item in space['definitions']]
    for found, item in zip(definitions, space['definitions']):
        found['path'] = points('/' + os.path.basename(item['path']))
    routes = [(name, route['target'], route['user'], route['model']) for name, route in space['invocation_routes'].items()]
    return namespace(definitions, routes, space['lookup_names'], space['invocation_names'], space['model_invocation_names'], space['public_names'])


def recorded_off(policy):
    names = sorted(policy['skillOverrides'])
    if policy != driver.fixed_in(list(map(points, names))) or not set(names) <= set(RESERVED):
        raise ValueError('旧テストの固定の方針が、`fixed_host_policy` の作れる形でない')
    return list(map(points, names))


# 旧テストが直接呼ぶ、移した関数 → 記録する引数。
RECORDED = {
    'workflow_hook_exemptions': lambda expanded: {'components': list(map(recorded_component, expanded)), 'depth': 4},
    'marketplace_security': lambda component: {'raw': component['raw'].hex(), 'entry': value_out(component['entry']), 'depth': 5},
    'strict_plugin_mcp': lambda components: {'components': list(map(recorded_component, components)), 'depth': 4},
    'fixed_host_policy': lambda space: {'namespace': recorded_space(space)},
    'policy_digest': lambda component, space, policy, allow=None: {
        'component': value_out(component), 'namespace': recorded_space(space), 'off': recorded_off(policy), 'direct_allow': value_out(allow), 'depth': 4},
    'assert_fixed_policy': lambda settings, policy: {'settings': value_out(settings), 'off': recorded_off(policy)},
    'apply_user_skill_off': lambda space, settings: {'namespace': recorded_space(space), 'settings': value_out(settings)},
    # 2 つのハッシュ値は、一時フォルダのパスで毎回変わり、そのまま出力に写るだけなので、固定の値にする。
    'component_policy_output': lambda policy: {
        'component': value_out(HEX_A), 'policy': points(HEX_B), 'namespace': recorded_space(policy['namespace']), 'off': recorded_off(policy['fixed'])},
    'sanitize_init': lambda raw, public: {'raw': raw.hex(), 'public': list(map(points, public)), 'depth': 3},
    'sanitize_supervisor': lambda raw, public: {'raw': raw.hex(), 'public': list(map(points, public)), 'depth': 2},
}
for _op in ('component_namespace', 'plugin_command_names'):
    RECORDED[_op] = lambda components: {'components': list(map(recorded_component, components)), 'depth': 3}
RECORDED['agent_preloads'] = lambda components, space: {'components': list(map(recorded_component, components)), 'namespace': recorded_space(space), 'depth': 3}
RECORDED['component_security'] = lambda raw, label, agent=False: {'raw': raw.hex(), 'label': points(label), 'agent': agent, 'depth': 4}
# 直接呼ばれるが、記録しない関数: 名前 → 理由。これを呼ぶテストは、「関数の比較」には割り当てられない。
NOT_RECORDED = {
    'verified_host_settings': '引数が一時フォルダの控えのパスなので、記録しても動かせない。組 E が、控えを作って比べる',
    'component_policy': '引数が一時フォルダの控えのパスなので、記録しても動かせない。組 E が、控えを作って比べる',
    'validate_direct_allow_rules': 'R4H-2 の比較(`check_r4h2.py`)が、同じ呼び出しを記録して比べる',
    'read_regular': '読み取りの共通の部品。R4H-1 の比較(`check_r4h.py`)が受け持つ',
    'sha256': 'テストの中で期待の値を作るためだけに呼ぶ',
}


def old_test_calls(source):
    """3 つのクラスのテストの名前 → 直接呼ぶ `HC` の関数の名前の集合。"""
    found = {}
    for cls in ast.parse(source).body:
        for test in cls.body if isinstance(cls, ast.ClassDef) and cls.name in OLD_CLASSES else ():
            if isinstance(test, ast.FunctionDef) and test.name.startswith('test'):
                found[f'{cls.name}.{test.name}'] = {node.func.attr for node in ast.walk(test) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                                                    and isinstance(node.func.value, ast.Name) and node.func.value.id == 'HC'}
    return found


def check_old_tests(book, calls):
    """旧テストの名前の一覧と、記録した名前の確かめ。一覧ごとの件数を返す。"""
    if set(book['tests']) != set(ASSIGNED):
        raise Mismatch(f'旧テストの一覧の見出しが違う: {sorted(book["tests"])}')
    names = [name for group in book['tests'].values() for name in group]
    doubled = sorted(name for name, count in collections.Counter(names).items() if count > 1)
    if doubled or set(names) != set(calls):
        raise Mismatch(f'旧テストの割り当てが違う: 一覧に無い名前 {sorted(set(calls) - set(names))}・旧テストに無い名前 {sorted(set(names) - set(calls))}・重なった名前 {doubled}')
    for name in book['tests']['関数の比較']:
        if not calls[name] or not calls[name] <= set(RECORDED):
            raise Mismatch(f'「関数の比較」のテストが、比べていない関数を呼ぶ: {name}: {sorted(calls[name] - set(RECORDED))}')
    direct = set().union(*calls.values())
    if direct != set(RECORDED) & direct | set(NOT_RECORDED) or set(RECORDED) & set(NOT_RECORDED):
        raise Mismatch(f'旧テストが直接呼ぶ関数の扱いが違う: 決めていない {sorted(direct - set(RECORDED) - set(NOT_RECORDED))}・呼ばれない {sorted(set(NOT_RECORDED) - direct)}')
    wrong = sorted(name for name, runs in book['tests']['コマンドの場面'].items() if not runs or not set(runs) <= set(COMMANDS) or min(runs.values()) < 1)
    if wrong:
        raise Mismatch(f'「コマンドの場面」のコマンドの名前か、起動の数が違う: {wrong}')
    empty = [name for group in ('コマンドの場面', '対象外') for name, note in dict(book['tests'][group]).items() if not note]
    if empty:
        raise Mismatch(f'場面の名前か理由が空の割り当て: {empty}')
    wanted = {(name, op) for name, ops in calls.items() for op in ops & set(RECORDED)}
    recorded = {(row['test'], row['op']) for row in book['cases']}
    if wanted != recorded:
        raise Mismatch(f'旧テストの記録が古い(`--record` で作り直す): 足りない {sorted(wanted - recorded)}・余る {sorted(recorded - wanted)}')
    return {group: len(items) for group, items in book['tests'].items()}


def record_cases():
    """旧テストを流し、テストのファイルから直接呼んだ、移した関数の引数を記録する。割り当ての一覧は変えない。"""
    module, cases, current = load_module(OLD_TESTS, 'r4h3_old_tests'), [], []

    def recording(op, original):
        def called(*args, **kwargs):
            if sys._getframe(1).f_code.co_filename == str(OLD_TESTS):
                row = case(op, **RECORDED[op](*args, **kwargs))
                if row not in current:
                    current.append(row)
            return original(*args, **kwargs)
        return called
    for op in RECORDED:
        setattr(module.HC, op, recording(op, getattr(module.HC, op)))
    for name, ops in old_test_calls(OLD_TESTS.read_text(encoding='utf-8')).items():
        if not ops & set(RECORDED):
            continue
        current.clear()
        cls, method = name.split('.')
        result = unittest.TestResult()
        getattr(module, cls)(method).run(result)
        if not result.wasSuccessful() or result.skipped or not current:
            raise Mismatch(f'旧テスト {name} を記録できない: {result.errors}{result.failures}{result.skipped}')
        cases += [{'test': name, **row} for row in current]
    lines = ',\n'.join('  ' + json.dumps(row, separators=(',', ':')) for row in cases)
    head, mark, _ = CASES_JSON.read_text(encoding='utf-8').partition(' "cases": [\n')
    CASES_JSON.write_text(f'{head}{mark}{lines}\n ]\n}}\n', encoding='utf-8')
    return len(cases)


def group_a(checker):
    book = json.loads(CASES_JSON.read_text(encoding='utf-8'))
    counts = check_old_tests(book, old_test_calls(OLD_TESTS.read_text(encoding='utf-8')))
    print('旧テストの割り当て: ' + '・'.join(f'{name} {count}' for name, count in counts.items()))
    checker.compare('A', [{'op': row['op'], 'args': row['args']} for row in book['cases']])


# ---------------------------------------------------------------- 組 B

# 場面を足しても通せない `raise`(行の番号 → 理由)。
UNREACHABLE = {1340: '`component_manifests` の `strict` の確かめ。同じ値を、先に呼ぶ `marketplace_security` が止める'}
# 組 B・E・F で通す旧版の関数。ほかの関数の `raise` は、その関数を移す単位の比較が受け持つ。
COVERED_FUNCTIONS = (
    'load_state', 'verified_host_settings', 'strict_json', 'verified_components', 'verified_component_digest', 'held_reference',
    'assert_fixed_policy', 'apply_user_skill_off', 'manifest_reference', 'manifest_security', 'strict_plugin_mcp', 'sanitize_init',
    'sanitize_supervisor', 'read_bounded_stdin', 'marketplace_security', 'digest_value', 'component_fields', 'component_frontmatter', 'component_manifests', 'plugin_prefix',
    '_namespace_manifest_commands', '_namespace_manifest_skills', '_namespace_definitions', '_namespace_winners', '_namespace_routes', 'component_namespace', 'plugin_agents', 'agent_preloads',
    'plugin_agent_only_paths', 'component_frontmatter_security', 'component_security', 'manifest_grants', 'grants')


def raise_sites(source):
    tree = ast.parse(source)
    functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    return {node.lineno for name in COVERED_FUNCTIONS for node in ast.walk(functions[name]) if isinstance(node, ast.Raise) and node.exc is not None}


def check_raises(lines, sites):
    missing, extra = sites - lines - set(UNREACHABLE), set(UNREACHABLE) & lines
    if missing or extra or set(UNREACHABLE) - sites:
        raise Mismatch(f'旧版の raise の網羅が違う: 通らない行 {sorted(missing)}・通らないはずの行 {sorted(extra)}')


JSON_TEXTS = (
    '', ' ', '{}', '[]', 'null', 'true', '0', '-0', '1.0', '1e400', '-1e400', '1E-400', '0.1', '1e16', '123456789012345678901234567890', '01', '1.', '.5', '+1', '-',
    'NaN', 'Infinity', '-Infinity', 'nan', 'tru', '"a', '"\\', '"\\u12', '"\\ud800"', '"\\udc00\\ud800"', '"\\ud83d\\ude00"', '"\\uD83D\\u0041"',
    '"\\x"', '"\x01"', '"\x7f\x80"', '"\t"', '{"a":1,"a":2}', '{"a":{"b":1,"b":2}}', '[{"b":1,"b":1}] x', '{"a":1,"\\u0061":2}', '{"a" 1}', '{"a":}', '{"a":1,}', '{,}', '{a:1}',
    '{"a":1', '[1,]', '[1 2]', '[1', '[,', '[] []', '\ufeff{}', '\x0b1', '\xa01', '\u30001', ' \t\r\n1 \n', '1' * 4300, '1' * 4301, '-' + '1' * 4301, '1' * 4301 + '.0', '[' + '1' * 4301,
    '{"k":' + '1' * 4301 + '}', '"\ud800"', '"\u2028"', '{"":0,"":1}', '{"é":0,"é":1}', '{"é":0,"e\u0301":1}', '1_0', '0x1', 'null x', '{"__proto__":1}', '/**/1', "{'a':1}",
)
JSON_BYTES = (b'\xff', b'"\xff"', b'\xef\xbb\xbf{}', b'\xff\xfe{\x00}\x00', b'\xfe\xff\x00{\x00}', b'{\x00}\x00', b'\x00{\x00}', b'1\x00\x00\x00', b'\x00\x00\x001',
              b'\xff\xfe\x00\x001\x00\x00\x00', b'\x00\x00\xfe\xff\x00\x00\x001', b'\x00', b'\x00\x00', b'\x00\x00\x00\x00', b'1\x00', b'\x001', b'{\x00}', b'"\xed\xa0\x80"', b'"\xf4\x90\x80\x80"',
              b'"\xc0\x80"', b'"\xe3\x81"', b'"\\ud800\xed\xb0\x80"', b'[\x00\x00\x00]', b'"\x00\xd8"\x00')
LABELS = ('plugin.json', 'component manifest', 'component hooks', 'plugin MCP', 'marketplace.json', 'init', 'supervisor')
PATHS = ('', '.', './', './/', './.', '..', '../x', 'x/..', 'x/../y', './x', '././x', './/x', '/x', '//x', './/../x', 'x', 'x/', 'x//', 'x/y', 'x/y/', '..x', 'x..', 'a\\b', '\\', 'a\x00b', '...', './...',
         'x/./y', '~/x', '$X', 'é', '\ud800', 'x ', ' x', './hooks/hooks.json', 'hooks/hooks.json')
NOT_TEXTS = (None, True, False, 0, 1, 1.5, b'x', {}, {'a': 'x'}, [], [''], ['x'], ['x', ''], ['x', '/y'], ['x', 1], ['x', None], [['x']], ['x', './y'], ['..', 1], [1, '..'], [True])


def json_rows():
    for raw in [item.encode('utf-8', 'surrogatepass') for item in JSON_TEXTS] + list(JSON_BYTES):
        for label in LABELS:
            yield case('strict_json', raw=raw.hex(), label=points(label), depth=4)


def name_rows():
    for name in ('', 'a', 'Hooks', 'ho-oks', 'HO__OKS-', '-_', 'mcpServers', 'MCP_SERVERS', 'İ', 'ı', 'ſ', 'K', 'ΑΣ', 'Σ', 'ΑΣΑ', 'Α-Σ_', 'ß', 'ẞ', 'Ⅷ', '\ud800', '\U00010400', 'ǅ', 'a\nb', '－＿'):
        for depth in (3, 7, 100):
            yield case('normalized_yaml_key', value=points(name), depth=depth)
    for value in (*PATHS, *NOT_TEXTS):
        yield case('manifest_paths_ok', value=value_out(value), depth=5)
    yield case('constants')
    yield case('scan_lower')


def reference_rows():
    parts = [part('x', '1', held=['', 'd', 'd/e', 'x']), part('x/y', '2'), part('d/f', '3', root='/s', held=['q']), part('hooks/hooks.json', '{}'), part('x', '4'), part('.', '5', root='/r'),
             part('sub/' + PLUGIN_JSON, '{}'), part('sub/x', '6'), part(PLUGIN_JSON, '{}')]
    for source in (*PATHS, 'd', 'd/', './d/e', 'q', 'hooks', 'd/f', 'sub', *NOT_TEXTS):
        for root in ('/r', '/s', '/t'):
            for directory in (False, True):
                yield case('held_reference', components=parts, root=points(root), source=value_out(source), directory=directory, depth=5)
        for item in (6, 8, 0):
            yield case('manifest_reference', components=parts, item=item, reference=value_out(source), depth=5)


def manifest_rows():
    files = [part('hooks/a.json', '{"hooks": {}}'), part('hooks/b.json', '{"hooks": {"x": 1}}'), part('hooks/c.json', '{'), part('hooks/two.json', '{}'), part('hooks/two.json', '{}'),
             *[part(f'hooks/e{index}.json', raw) for index, raw in enumerate((*EMPTY_JSON, '0', 'false', '0.0', '{"hooks": []}', '{"hooks": null}', '{"hooks": {}, "x": 1}', '{"Hooks": {}}', '{"a":1,"a":2}'))],
             part('sub/hooks/a.json', '[]')]
    values = ['null', '{}', '[]', '""', '0', '0.0', 'false', 'true', '1', '{"x": 1}', '[1]', '["./hooks/a.json", 1]', '[[]]', '[null]', '[""]', '"/x"', '"../x"', '"./no.json"', '["./no.json"]',
              *[f'"./hooks/{name}.json"' for name in ('a', 'b', 'c', 'two', *[f'e{index}' for index in range(12)])], '["hooks/a.json", "./hooks/b.json"]', '["hooks/a.json", "hooks/a.json"]', '["hooks/a.json/"]']
    for relative in (PLUGIN_JSON, 'sub/' + PLUGIN_JSON):
        for value in values:
            for form in ('{"hooks": %s}', '{"Ho_oks": %s, "modules": 1}', '{"x": [{"-hooks": %s}]}', '{"modules": %s}', '{"Mod-ules": %s, "hooks": 3}', '{"mcpServers": %s}', '%s', '[%s, {"hooks": 1}]'):
                yield case('manifest_security', components=[part(relative, form % value), *files], item=0, depth=4)
    for raw in (b'', b'\xff', b'{"a":1,"a":1}', b'{"hooks":[],"hooks":[]}', '{"ＨＯＯＫＳ": 1}'.encode(), '{"hookſ": 1}'.encode(), '{"mcpServerſ": 1, "modules": {"hooks": 0}}'.encode()):
        yield case('manifest_security', components=[part(PLUGIN_JSON, raw)], item=0, depth=4)


def mcp_rows():
    files = [part('m.json', '{}'), part('n.json', '{"mcpServers": {"s": {"command": "x"}}}'), part('loop.json', '"./loop.json"'), part('p.json', '["./m.json"]'), part('q.json', '["./p.json", "./m.json"]'),
             part('bad.json', '{'), part('num.json', '7'), part('two.json', '{}'), part('two.json', '{}'), part('dup.json', '{"a":{},"a":{}}')]
    values = ['null', '{}', '[]', '""', '0', '0.0', 'false', 'true', '1', '1.5', '"m.json"', '"/m.json"', '"./../m.json"', '"./"', '"./."', '[1]', '["./m.json", null]', '["./m.json", "./m.json"]',
              *[f'"./{name}.json"' for name in ('m', 'n', 'loop', 'p', 'q', 'bad', 'num', 'two', 'dup', 'none')], '["./p.json", "./m.json"]', '{"s": 1}', '{"s": null}', '{"s": {}}', '{"s": []}',
              '{"s": {"source": "./m.json"}}', '{"s": {"source": null}}', '{"s": {"source": 1, "config": 2}}', '{"s": {"config": "./n.json", "source": "./m.json"}}', '{"s": {"config": "./m.json", "source": "./m.json"}}',
              '{"s": {"config": "x"}}', '{"mcpServers": null}', '{"mcpServers": {"mcpServers": {"s": 1}}}', '{"mcpServers": {}, "s": {}}', '{"mcpServers": 3, "s": {}}', '{"a": {}, "b": {"source": "./m.json"}, "c": 4}']
    for value in values:
        yield case('strict_plugin_mcp', components=[part(PLUGIN_JSON, '{"mcpServers": %s}' % value), *files], depth=4)
        yield case('strict_plugin_mcp', components=[*files, part('.mcp.json', value)], depth=4)
        yield case('strict_plugin_mcp', components=[part('sub/' + PLUGIN_JSON, '{}'), part('sub/.mcp.json', value), part('sub/m.json', '{}'), *files], depth=4)
        yield case('strict_plugin_mcp', components=[part(PLUGIN_JSON, '{}'), part('.mcp.json', value), part('.mcp.json', '"./m.json"'), *files], depth=4)
    for raw in ('null', '[]', '1', '"x"', 'true', '{', '{"mcpServers": 1, "mcpServers": 1}', '{"MCPSERVERS": 1}'):
        yield case('strict_plugin_mcp', components=[part(PLUGIN_JSON, raw), *files], depth=4)
        yield case('strict_plugin_mcp', components=[part('a/b/' + PLUGIN_JSON, raw), *files], depth=4)
        yield case('strict_plugin_mcp', components=[part('a/x.claude-plugin/plugin.json', raw), *files], depth=4)
        yield case('strict_plugin_mcp', components=[part('SKILL.md', raw, kind='personal-skill'), part(PLUGIN_JSON, '{}', kind='personal-skill', root='/p')], depth=4)
    yield case('strict_plugin_mcp', components=[], depth=4)


def market_rows():
    entry = lambda **values: {'plugin': 'p@m', 'entry': {'name': 'p', **values}}
    dumped = lambda *items: json.dumps({'plugins': list(items)}).encode()
    row = lambda raw, selected: case('marketplace_security', raw=(raw if isinstance(raw, bytes) else raw.encode()).hex(), entry=value_out(selected), depth=5)
    base = entry()
    for raw in ('', '{', 'null', '[]', '{}', '{"plugins": null}', '{"plugins": {}}', '{"plugins": []}', '{"plugins": [], "plugins": []}', '{"plugins": [1, null, {"name": "p"}, []]}', '{"plugins": [{"name": "p"}, {"name": "p"}]}'):
        for selected in ([base], [], None, 'x', {}, [base, base]):
            yield row(raw, selected)
    good = dumped(base['entry'])
    for selected in ([1], [None], [{}], [{'plugin': 'p@m'}], [{'plugin': 1, 'entry': {}}], [{'plugin': 'p@m', 'entry': []}], [dict(base, x=1)], [base, 1], [base, dict(base, plugin='q@m')], [dict(base, entry={})]):
        yield row(good, selected)
    for source in (*PATHS, *NOT_TEXTS[:6], *NOT_TEXTS[7:]):
        if source != '\ud800':
            yield row(dumped(entry(source=source)['entry']), [entry(source=source)])
    for name in ('strict', 'hooks', 'modules', 'Hooks', 'mcpServers'):
        for value in (None, True, False, 0, 0.0, 1, '', 'x', '/x', './x', [], [''], ['x'], ['x', '../y'], [1], {}, {'a': 1}):
            yield row(dumped(entry(**{name: value})['entry']), [entry(**{name: value})])
            yield row(dumped(entry(**{name: value}, strict=1, source='/x')['entry']) if name != 'strict' else good, [entry(**{name: value})])
    for raw, value in (('1.0', 1), ('1', 1.0), ('1e2', 100.0), ('-0', 0), ('-0.0', -0.0), ('-0.0', 0.0), ('"\\u00e9"', 'é'), ('"\\ud83d\\ude00"', '\U0001f600'), ('"\\ud800"', '\ud800'), ('1e400', float('inf')), ('NaN', float('nan')), ('true', 1),
                       ('{"b": 1, "a": 2}', {'a': 2, 'b': 1}), ('[1, 2]', [2, 1]), ('1e-7', 1e-07), ('12345678901234567890', 12345678901234567890), ('"\\u007f\\u0000/"', '\x7f\x00/')):
        yield row('{"plugins": [{"z": %s}]}' % raw, [{'plugin': 'p@m', 'entry': {'z': value}}])


def exemption_rows():
    hooks, same = bytes.fromhex(driver.HOOKS_HEX), '{"name": "dev-workflow"}'
    own = [part(PLUGIN_JSON, same, source='workflow'), part('hooks/hooks.json', hooks, source='workflow'), part('hooks/x.sh', 'x', source='workflow')]
    twin = lambda root='/s', manifest=same, script='x', name='hooks/hooks.json', body=hooks, **values: [
        part(PLUGIN_JSON, manifest, root=root, **values), part(name, body, root=root, **values), part('hooks/x.sh', script, root=root, **values)]
    sets = [[], own, own[:1], own[1:], own + twin(), own + twin(script='y'), own + twin(source='skill-folder-plugin'), own + twin(source=None), own + twin(source={'a': 1}), own + twin(source='workflow'), own + twin(kind='personal-skill'),
            own + twin(name='hooks/Hooks.json'), own + twin(body=hooks + b'\n'), own + twin()[1:], own + twin() + twin()[:1], own + twin() + [part('hooks/extra', '', root='/s')], own + twin() + [part('hooksx', '', root='/s')],
            [own[0], part('hooks/hooks.json', '{}', source='workflow'), *twin()], twin(), own + twin(root='/r/skills'), [dict(item, kind=points('personal-skill')) for item in own] + twin()]
    sets += [own + twin(manifest=raw) for raw in ('', '{', '[]', 'null', '"dev-workflow"', '{}', '{"name": 1}', '{"name": "Dev-workflow"}', '{"name": "dev-workflow", "name": "dev-workflow"}', '{"name": "x", "z": {"name": "dev-workflow"}}')]
    sets += [own + twin() + twin(root='/t') + twin(root='/u', script='z')]
    entry = lambda raw=same: [part(PLUGIN_JSON, raw, root='/s', source='selected-entry', key='entry')]
    sets += [own + twin() + entry(), own + entry() + twin(), own + twin()[1:] + entry(), own + twin()[1:] + entry() * 2, own + twin() + twin()[:1] + entry(), own + twin() + entry() * 2, own + twin(source='skill-folder-plugin') + entry(),
             own + twin(manifest='{') + entry(), own + twin(manifest='{"name": "x"}') + entry(), own + twin() + entry('{') + entry('[]'), own + entry('[]') + twin(manifest='{')]
    sets += [own + twin() + entry(raw) for raw in ('', '{', '[]', 'null', '{}', '{"name": 1}', '{"name": "other"}', '{"name": "dev-workflow", "name": "dev-workflow"}', '{"name": "dev-workflow", "hooks": {"a": 1}}')]
    for components in sets:
        yield case('workflow_hook_exemptions', components=components, depth=4)


def policy_rows(module):
    reserved = sorted(module.NATIVE_RESERVED)
    kinds = ('personal-skill', 'enterprise-skill', 'personal-command', 'enterprise-agent', 'plugin', 'plugin-skill', 'personal', 'enterprise', 'enterprise-', 'x-personal-')
    spaces = [namespace()]
    for name in (*reserved, 'other', 'Checkup'):
        for kind in kinds:
            spaces.append(namespace([definition(name, kind)]))
        spaces.append(namespace([definition('zz', alias=name)], lookup=[name]))
        spaces.append(namespace([definition('zz', alias=name)]))
        spaces.append(namespace([definition('zz', 'plugin', alias=name)], lookup=[name]))
    spaces.append(namespace([definition('zz', alias='')], lookup=['']))
    spaces.append(namespace([definition(name) for name in reserved]))
    for item in spaces:
        yield case('fixed_host_policy', namespace=item)
    full = namespace([definition('é', alias='b', plugin='p@m', public=False), definition('\ud800', 'plugin', loader='command', model=False, sha=HEX_B), definition('B')],
                     [('é', 'é', True, False), ('b', 'é', False, True), ('\ud800', '\ud800', True, True), ('Z', 'Z', False, False)], ['b', 'a', 'a'], ['z', 'é'], ['\U0001f600'], ['\x7f"\\'])
    for space in (namespace(), full):
        for component in (HEX_A, HEX_A.upper(), HEX_A[:-1], HEX_A + 'a', HEX_A + '\n', '', 'g' * 64, None, 1, True, b'a' * 64, [], {}, 'é' * 64):
            yield case('policy_digest', component=value_out(component), namespace=space, off=[], direct_allow=None, depth=4)
        for allow in (None, [], {}, {'rules': ['Read', 'é', '\ud800'], 'n': 1, 'x': None}, [1.5, True, -0.0, 10 ** 30], {'b': {'z': 1, 'a': [{}]}, 'a': ''}):
            for off in ([], reserved, reserved[1:3]):
                yield case('policy_digest', component=value_out(HEX_A), namespace=space, off=list(map(points, off)), direct_allow=value_out(allow), depth=4)
        for off in ([], reserved):
            yield case('component_policy_output', component=value_out(HEX_A), policy=points(HEX_B), namespace=space, off=list(map(points, off)))
    off = list(map(points, ('checkup', 'design')))
    sources = [None, {}, [], 0, '', 'x', True, {'x': 1}]
    sources += [{key: value} for key in ('disableBundledSkills', 'syncClaudeAiSkills', 'syncClaudeAiPlugins', 'disablebundledskills') for value in (True, False, None, 0, 1, 1.0, 'true', [], {})]
    sources += [{'skillOverrides': value} for value in (None, [], 'x', 0, {}, {'checkup': 'off'}, {'checkup': 'on'}, {'design': 'off', 'checkup': None}, {'design': 'name-only', 'checkup': 'on'}, {'x': 'on'}, {'x': MARK}, {'design': ['off']},
                                                         {'x': 'off', 'y': 'on', 'b': 'off'}, {'b': 'off', 'é': 'on'}, {'x': None}, {'x': 1.0}, {'x': 'OFF'}, {'x': {}}, {'': 'off'})]
    sources += [{'syncClaudeAiSkills': True, 'disableBundledSkills': False}, {'syncClaudeAiPlugins': True, 'skillOverrides': 1}]
    settings = [None, [], 0, 'x', {}, {'managed': []}, {'managed': [None, {}]}, {'managed': None}, {'managed': 0}, {'managed': 'ab'}, {'managed': ''}, {'managed': {}}, {'managed': {'user': 1}}, {'managed': True}, {'managed': 1.5}, {'managed': b'ab'}]
    for source in sources:
        settings += [{'user': source}, {'cache': source}, {'managed': [{}, source]}, {'user': {'skillOverrides': {'design': 'on'}}, 'cache': source}]
    for value in settings:
        yield case('assert_fixed_policy', settings=value_out(value), off=off)
        if isinstance(value, dict):
            yield case('apply_user_skill_off', namespace=full, settings=value_out(value))


def sanitize_rows():
    longest = 'a' * 200
    names = ('a', 'A', 'a:b', 'a-b_c.d', '', ' ', 'a b', 'é', 'a\n', '-a', ':a', '.a', 'a:', '1', '\ud800', longest, '日本', 'a/b', 'a@b')
    skills = [[], ['a'], ['a', 'b'], ['b', 'a'], ['a', 'a'], [1], [None], ['a', 1], [['a']], None, 'a', {}, {'a': 1}, *[[name] for name in names]]
    publics = [[], ['a'], ['a', 'b'], ['a', 'a'], [longest]]
    for value in skills:
        for public in publics:
            yield case('sanitize_init', raw=json.dumps({'type': 'init', 'skills': value}).encode().hex(), public=list(map(points, public)), depth=3)
            stream = [{'type': 'init', 'skills': value}, {'type': 'result', 'is_error': False}]
            yield case('sanitize_supervisor', raw=json.dumps(stream).encode().hex(), public=list(map(points, public)), depth=2)
    for raw in ('', '{', 'null', '[]', '1', '"x"', '{}', '{"type": "init"}', '{"skills": []}', '{"type": "init", "skills": [], "subtype": 5}', '{"type": "init", "skills": [], "x": 1}', '{"type": "Init", "skills": []}',
                '{"type": ["init"], "skills": []}', '{"type": "init", "type": "init", "skills": []}', '{"type": "init", "skills": ["a", "a "]}', '{"type": "init", "skills": ["%s"]}' % MARK):
        for public in publics[:2]:
            yield case('sanitize_init', raw=raw.encode().hex(), public=list(map(points, public)), depth=3)
            yield case('sanitize_supervisor', raw=raw.encode().hex(), public=list(map(points, public)), depth=2)
    init = {'type': 'system', 'subtype': 'init', 'skills': ['a'], 'cwd': MARK, 'session_id': MARK}
    write = {'tool_name': 'Write', 'tool_input': {'file_path': '/x', 'content': MARK}, 'tool_use_id': MARK}
    denials = [None, {}, 'x', [], [write], [write, write], [dict(write, tool_name='Edit')], [dict(write, tool_name=1)], [{}], [1], [dict(write, tool_input=[])], [dict(write, tool_input={})], [dict(write, tool_input={'file_path': 1})],
               [dict(write, tool_name='Read', tool_input={}), write], [dict(write, tool_name='Read', tool_input=None)], [dict(write, tool_input={'file_path': 'é\ud800'})], [write, 1]]
    streams = [[init, {'type': 'result', 'is_error': True, 'permission_denials': value}] for value in denials]
    streams += [[init, {'type': 'result', **extra}] for extra in ({}, {'is_error': None}, {'is_error': 0}, {'is_error': 'x'}, {'is_error': False, 'result': MARK, 'total_cost_usd': 1.5})]
    result = {'type': 'result', 'is_error': False}
    streams += [[init], [result], [init, init, result], [init, result, result], [init, result, 1], [init, result, None], [result, init], [init, {'type': 'assistant'}, {'type': None}, {}, result], [dict(init, subtype='x'), result],
                [dict(init, subtype='x'), init, result], [{'type': 'init', 'subtype': 'x', 'skills': ['a'], 'z': 1}, result], [{'type': 'system', 'subtype': 'init'}, result], [dict(init, type=['system']), result], [[init], result]]
    for stream in streams:
        yield case('sanitize_supervisor', raw=json.dumps(stream).encode().hex(), public=[points('a')], depth=2)
    for value in (init, result, dict(init, is_error=True)):
        yield case('sanitize_supervisor', raw=json.dumps(value).encode().hex(), public=[points('a')], depth=2)


# 小さい入力での、呼ぶ側のフレームの深さの掃引(失敗の文は、上限に当たった所の種類で変わる)。入力の入れ子で深い所から呼ばれる
# 関数だけを見る。いつも決まった浅い所から呼ばれる関数は、入れ子の深い入力を組 D で見る。
# 符号化ごとの JSON(文字の誤りを含む)。1 つの符号化を初めて使うときだけ、モジュールの読み込みで深くなる。
SWEEP_BYTES = tuple('1'.encode(name) for name in ('utf-16', 'utf-16-le', 'utf-16-be', 'utf-32', 'utf-32-le', 'utf-32-be')) + (b'\xff', b'"\xff"', b'"\xed\xa0\x80"', b'\xff\xfe1', b'\x00\xd81\x00', b'1\x00\x00\x00\x01', b'\xef\xbb\xbf"\xff"', b'1\x001') + tuple(
    '"\ud800"'.encode(name, 'surrogatepass') for name in ('utf-8-sig', 'utf-16', 'utf-16-le', 'utf-16-be', 'utf-32', 'utf-32-le', 'utf-32-be'))
SWEEP = range(955, 1000)


def sweep_rows():
    parts = [part(PLUGIN_JSON, '{"hooks": "./h.json", "x": [{"b": 0}], "mcpServers": {"s": {"source": "./m.json"}}}'), part('h.json', '{"hooks": {}}'), part('m.json', '{}'), part('.mcp.json', '{}')]
    for depth in SWEEP:
        for raw in ('1', '[]', '{}', '{"a": [1]}', '{"a":1,"a":1}', '{', '1.5', '"x"', 'x', '[1, {"a": "b"}]', '\ufeff1'):
            yield case('strict_json', raw=raw.encode().hex(), label=points('init'), depth=depth)
        for raw in SWEEP_BYTES:
            yield case('strict_json', raw=raw.hex(), label=points('init'), depth=depth)
        for name in ('hooks', 'A-b', ''):
            yield case('normalized_yaml_key', value=points(name), depth=depth)
        for value in ('x', ['x', 'y'], [], 1, '..', ['x', 1]):
            yield case('manifest_paths_ok', value=value_out(value), depth=depth)
        for source in ('h.json', './no', '../x', 1, './'):
            for directory in (False, True):
                yield case('held_reference', components=parts, root=points('/r'), source=value_out(source), directory=directory, depth=depth)
            yield case('manifest_reference', components=parts, item=0, reference=value_out(source), depth=depth)


FEEDS = ('wait-empty', 'wait-part', 'write-only', 'file:0', 'file:1', f'file:{MAX_TEXT}', f'file:{MAX_TEXT + 1}', f'file:{MAX_TEXT + 70000}', 'pipe:0:1', 'pipe:10:3', f'pipe:{MAX_TEXT}:65536', f'pipe:{MAX_TEXT + 1}:65536', 'pipe:200000:7777')


def stdin_cases(checker):
    """`read_bounded_stdin` を、fd 0 の形を変えて比べる。"""
    env = base_env(checker.home)

    def both(form):
        launch = [sys.executable, '-I', '-B', str(DRIVER), 'feed', form]
        return (json.loads(checker.child([*launch, *checker.old_argv('stdin')], env)),
                json.loads(checker.child([*launch, str(checker.fixture), 'stdin'], {**env, 'R4H_CONTRACT_PARTS': '3'})))
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
        results = list(pool.map(both, FEEDS))
    for form, (old, new) in zip(FEEDS, results):
        checker.judge('B', {'op': 'read_bounded_stdin', 'args': {'form': form}}, old, new)


def first_codec_cases(checker):
    """符号化を、その処理の中で初めて使う場面。モジュールの読み込みは 1 回だけなので、深さごとに別のプロセスで比べる。"""
    sets = [[case('strict_json', raw='1'.encode(name).hex(), label=points('init'), depth=depth) for name in ('utf-8-sig', 'utf-16-le', 'utf-16-be', 'utf-32-le', 'utf-32-be')]
            for depth in range(980, 1000)]
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
        for found in pool.map(lambda rows: checker.pairs(rows, workers=1), sets):
            for item in found:
                checker.judge('B', *item)


def group_b(checker, module):
    rows = [*json_rows(), *name_rows(), *reference_rows(), *manifest_rows(), *mcp_rows(), *market_rows(), *exemption_rows(), *policy_rows(module), *sanitize_rows(), *sweep_rows(), *field_rows(), *security_rows(), *component_rows()]
    checker.compare('B', rows)
    first_codec_cases(checker)
    stdin_cases(checker)


# ---------------------------------------------------------------- 組 C

NAMES = ('a', 'b', 'hooks', 'Hooks', 'ho-oks', 'HO_OKS', 'modules', 'Mod-ules', 'mcpServers', 'name', 'skills', 'İ', 'hookſ', 'é', '\ud800', '日本', 's', 'source', 'config', '', MARK)
FILES = ('hooks/hooks.json', 'h.json', 'm.json', 'n.json', '.mcp.json', 'sub/m.json', 'sub/h.json', 'sub/.mcp.json', 'x', 'd/e')
REFERENCES = ('./m.json', './n.json', './h.json', 'h.json', 'hooks/hooks.json', './hooks/hooks.json', './x', 'd/e', './m.json', './m.json', './sub/m.json', '../x', '/x', './none', '', 'd', './', '.\\x')
LEAVES = ('null', 'true', 'false', '0', '1', '-1.5', '1e5', '""', '"x"', '{}', '[]', '"é"', '"\\ud800"', '"%s"' % MARK)
CODES = (0, 9, 10, 0x20, 0x22, 0x2d, 0x5c, 0x5f, 0x41, 0x5a, 0x61, 0x7f, 0x80, 0xdf, 0xe9, 0x130, 0x131, 0x17f, 0x3a3, 0x3c3, 0x212a, 0x2028, 0x3042, 0xd800, 0xdfff, 0xff28, 0xffff, 0x10400, 0x1f600)
SKILL_NAMES = ('a', 'b', 'c', 'p:a', 'p:b', *RESERVED, 'x-y', 'A', 'é', 'a b', '')


def random_text(rng, longest=8):
    return ''.join(chr(rng.choice(CODES) if rng.random() < 0.8 else rng.randrange(0x110000)) for _ in range(rng.randrange(longest)))


def random_name(rng):
    return rng.choice(NAMES) if rng.random() < 0.9 else random_text(rng, 4)


def quoted(rng, value):
    line = json.dumps(value, ensure_ascii=rng.random() < 0.5 or any(0xd800 <= ord(char) < 0xe000 for char in value))
    return line


def random_json(rng, depth=3, leaves=LEAVES, names=random_name):
    """JSON の字面。名前の重複もまれに入る。"""
    if depth == 0 or rng.random() < 0.35:
        return rng.choice(leaves)
    space = rng.choice(('', '', ' ', '\n'))
    if rng.random() < 0.4:
        return '[' + (',' + space).join(random_json(rng, depth - 1, leaves, names) for _ in range(rng.randrange(4))) + ']'
    items = {}
    for _ in range(rng.randrange(4)):
        items[names(rng)] = random_json(rng, depth - 1, leaves, names)
    pairs = [quoted(rng, name) + ':' + space + value for name, value in items.items()]
    if pairs and rng.random() < 0.02:
        pairs.append(pairs[0])
    return '{' + (',' + space).join(pairs) + '}'


def broken(rng, line, chance=0.03):
    """まれに 1 文字を変えるか、別の符号化にする。"""
    raw = line.encode('utf-8', 'surrogatepass')
    if rng.random() >= chance or not raw:
        return raw
    index = rng.randrange(len(raw))
    return rng.choice((raw[:index] + raw[index + 1:], raw[:index] + bytes([rng.randrange(256)]) + raw[index:], raw[:index], raw + b' x', b'\xef\xbb\xbf' + raw, line.encode('utf-16', 'surrogatepass'),
                       line.encode('utf-32-be', 'surrogatepass'), line.encode('utf-16-le', 'surrogatepass')))


def random_value(rng, depth=2):
    """任意の型の値。"""
    kind = rng.randrange(11 if depth else 8)
    if kind < 3:
        return rng.choice((None, True, False))
    if kind == 3:
        return rng.choice((0, 1, -1, 3, 10 ** 20))
    if kind == 4:
        return rng.choice((0.0, 1.0, -0.5, 1e22))
    if kind < 8:
        return rng.choice(('', 'x', 'off', 'on', './x', random_text(rng)))
    if kind < 10:
        return [random_value(rng, depth - 1) for _ in range(rng.randrange(3))]
    return {random_name(rng): random_value(rng, depth - 1) for _ in range(rng.randrange(3))}


def random_path(rng):
    return ''.join(rng.choice(('.', '..', '/', './', 'x', 'd', 'h.json', '\\', '\x00', 'é', '...')) for _ in range(rng.choice((1, 1, 2, 3, 4)))) if rng.random() < 0.5 else rng.choice(REFERENCES)


def random_parts(rng, manifest, contents):
    """同じ root のマニフェストと、参照先のファイル。同じ相対パスの重なりもまれに入る。"""
    root = rng.choice(('/r', '/r', '/s'))
    prefix = 'sub/' if rng.random() < 0.15 else ''
    parts = [part(prefix + PLUGIN_JSON, broken(rng, manifest), root=root)]
    chosen = [name for name in FILES if rng.random() < 0.8]
    if rng.random() < 0.08:
        chosen.append(rng.choice(FILES))
    for name in chosen:
        parts.append(part(name, broken(rng, contents(rng), 0.01), root=root if rng.random() < 0.95 else '/other', kind=rng.choice(('plugin', 'plugin', 'plugin', 'personal-skill'))))
    if rng.random() < 0.1:
        parts.append(part(PLUGIN_JSON, '{}', root='/other'))
    order = list(range(len(parts)))
    rng.shuffle(order)
    return [parts[index] for index in order], order.index(0)


def hooks_leaf(rng):
    references = [rng.choice(REFERENCES[:7] if rng.random() < 0.8 else REFERENCES) for _ in range(rng.randrange(1, 3))]
    return rng.choice(('null', '{}', '[]', '""', json.dumps(references[0]), json.dumps(references), json.dumps(references[0]), rng.choice(LEAVES)))


def manifest_text(rng):
    items = {}
    for _ in range(rng.randrange(1, 5)):
        name = random_name(rng)
        plain = name.replace('-', '').replace('_', '').lower()
        items[name] = hooks_leaf(rng) if plain == 'hooks' else rng.choice(('null', '{}', '[]', '""', '""', '1', '{"a": 1}')) if plain == 'modules' and rng.random() < 0.9 else random_json(
            rng, 2, LEAVES, lambda inner: inner.choice(NAMES if inner.random() < 0.3 else ('a', 'b', 'é', 's')))
    return '{' + ','.join(f'{quoted(rng, name)}: {value}' for name, value in items.items()) + '}'


def hooks_contents(rng):
    return rng.choice(('{}', '[]', 'null', '{"hooks": {}}', '{"hooks": []}', '{"hooks": {}}', '{"hooks": {}}', '{"hooks": []}', '{}', '[]', '""', '{"hooks": {"x": 1}}', '0', '{'))


def mcp_text(rng, depth=2):
    pick = rng.random()
    if pick < 0.3:
        return rng.choice(('null', '{}', '[]'))
    if pick < 0.5:
        return json.dumps(rng.choice(REFERENCES if rng.random() < 0.2 else REFERENCES[:3]))
    if pick < 0.6:
        return json.dumps([rng.choice(REFERENCES[:3]) for _ in range(rng.randrange(3))])
    if pick < 0.75 and depth:
        return '{"mcpServers": %s}' % mcp_text(rng, depth - 1)
    if pick < 0.95:
        servers = {}
        for name in rng.sample(('a', 'b', 'mcpServers', 'é'), rng.randrange(1, 4)):
            servers[name] = {key: rng.choice(REFERENCES[:3]) if key in ('source', 'config') and rng.random() < 0.9 else 1 for key in ('command', 'source', 'config') if rng.random() < 0.3}
        return json.dumps(servers)
    return rng.choice(LEAVES)


def random_space(rng):
    pick = lambda count: [rng.choice(SKILL_NAMES) for _ in range(rng.randrange(count))]
    definitions, seen = [], set()
    for _ in range(rng.randrange(5)):
        name = rng.choice(SKILL_NAMES) if rng.random() < 0.7 else random_text(rng, 4)
        if name in seen:
            continue
        seen.add(name)
        definitions.append(definition(name, rng.choice(('personal-skill', 'enterprise-command', 'personal-command', 'plugin', 'plugin-skill')), rng.choice((None, '', *SKILL_NAMES)), rng.random() < 0.5, rng.random() < 0.5,
                                      rng.choice((None, 'p@m', 'é')), rng.choice(('skill', 'command')), rng.choice((HEX_A, HEX_B))))
    routes = {name: (name, rng.choice(SKILL_NAMES), rng.random() < 0.5, rng.random() < 0.5) for name in pick(6)}
    return namespace(definitions, routes.values(), pick(5), pick(5), pick(5), pick(5))


def random_off(rng):
    """`off` にする名前。`fixed_host_policy` が作れる、既知の名前の組(名前の順)だけ。"""
    return [points(name) for name in RESERVED if rng.random() < 0.6]


def random_settings(rng):
    def source():
        found = {}
        for key in ('disableBundledSkills', 'syncClaudeAiSkills', 'syncClaudeAiPlugins'):
            if rng.random() < 0.12:
                found[key] = (key == 'disableBundledSkills') if rng.random() < 0.8 else random_value(rng, 1)
        if rng.random() < 0.6:
            found['skillOverrides'] = {rng.choice(SKILL_NAMES): 'off' if rng.random() < 0.75 else 'on' if rng.random() < 0.85 else random_value(rng, 1) for _ in range(rng.randrange(4))} if rng.random() < 0.95 else random_value(rng)
        return found if rng.random() < 0.95 else random_value(rng)
    settings = {'managed': [source() for _ in range(rng.randrange(3))]} if rng.random() < 0.95 else {'managed': random_value(rng)}
    for name in ('user', 'cache'):
        if rng.random() < 0.7:
            settings[name] = source()
    return settings if rng.random() < 0.97 else random_value(rng)


def make_strict_json(rng):
    return case('strict_json', raw=broken(rng, random_json(rng, 4), 0.35).hex(), label=points(rng.choice(LABELS)), depth=4)


def make_name(rng):
    return case('normalized_yaml_key', value=points(random_name(rng) + random_text(rng, 10)), depth=5)


def make_paths(rng):
    value = random_path(rng) if rng.random() < 0.4 else [random_path(rng) if rng.random() < 0.95 else random_value(rng, 0) for _ in range(rng.randrange(4))] if rng.random() < 0.9 else random_value(rng)
    return case('manifest_paths_ok', value=value_out(value), depth=5)


def make_held(rng):
    parts = [part(rng.choice(FILES), 'x', root=rng.choice(('/r', '/r', '/s')), held=rng.sample(('', 'd', 'sub', 'x', 'hooks', 'q'), rng.randrange(4))) for _ in range(rng.randrange(1, 7))]
    source = rng.choice(('./', '')) + rng.choice((*FILES, 'sub', 'hooks/', 'd', 'x')) if rng.random() < 0.6 else random_path(rng) if rng.random() < 0.93 else random_value(rng)
    return case('held_reference', components=parts, root=points(rng.choice(('/r', '/s'))), source=value_out(source), directory=rng.random() < 0.6, depth=5)


def make_reference(rng):
    parts, item = random_parts(rng, '{}', lambda _: 'x')
    return case('manifest_reference', components=parts, item=item, reference=value_out(random_path(rng) if rng.random() < 0.8 else rng.choice(FILES) if rng.random() < 0.8 else random_value(rng)), depth=5)


def make_manifest(rng):
    parts, item = random_parts(rng, manifest_text(rng), hooks_contents)
    return case('manifest_security', components=parts, item=item, depth=4)


def make_mcp(rng):
    parts, _ = random_parts(rng, '{"mcpServers": %s, "name": "p"}' % mcp_text(rng) if rng.random() < 0.97 else random_json(rng, 2), mcp_text)
    return case('strict_plugin_mcp', components=parts, depth=4)


def make_market(rng):
    known = []
    for name in rng.sample(('p', 'q', 's', 't'), rng.randrange(1, 4)):
        entry = {'name': name}
        for key, good in (('source', './x'), ('strict', True), ('hooks', []), ('modules', ''), ('hooks', './h.json')):
            if rng.random() < 0.3:
                entry[key] = good if rng.random() < 0.93 else random_value(rng)
        if rng.random() < 0.4:
            entry[random_name(rng)] = random_value(rng)
        known.append(entry)
    selected = [{'plugin': f'{entry["name"]}@m', 'entry': dict(sorted(entry.items(), reverse=rng.random() < 0.5))} for entry in known if rng.random() < 0.7]
    pick = rng.random()
    if pick < 0.04:
        known.append(rng.choice(known))
    elif pick < 0.08:
        known.pop()
    elif pick < 0.12 and selected:
        selected.append(rng.choice((selected[0], random_value(rng), {'plugin': 'z@m', 'entry': random_value(rng)})))
    elif pick < 0.15:
        known.append(random_value(rng))
    registry = {'name': 'm', 'plugins': known if rng.random() < 0.98 else random_value(rng)}
    raw = broken(rng, json.dumps(registry, ensure_ascii=True, indent=rng.choice((None, 1))))
    return case('marketplace_security', raw=raw.hex(), entry=value_out(selected if rng.random() < 0.97 else random_value(rng)), depth=5)


def make_exemption(rng):
    hooks, parts = bytes.fromhex(driver.HOOKS_HEX), []
    for index in range(rng.randrange(1, 4)):
        root, source = '/' + 'rst'[index], 'workflow' if index == 0 and rng.random() < 0.95 or rng.random() < 0.03 else rng.choice((None, 'user', 'skill-folder-plugin'))
        values = {'root': root, 'source': source, 'kind': 'plugin' if rng.random() < 0.97 else 'personal-skill'}
        manifest = '{"name": "dev-workflow"}' if rng.random() < 0.7 else rng.choice(('{"name": "x"}', '[]', '{', '{"name": "dev-workflow", "z": %s}' % random_json(rng, 2)))
        parts.append(part(PLUGIN_JSON, manifest, **values))
        for name, body in (('hooks/hooks.json', hooks), ('hooks/t.sh', b'x'), ('skills/a/SKILL.md', b'y')):
            if rng.random() < 0.96:
                parts.append(part(name, body if rng.random() < 0.95 else body + b' ', **values))
        if rng.random() < 0.3:
            parts.append(part(PLUGIN_JSON, manifest if rng.random() < 0.8 else rng.choice(('{"name": "dev-workflow"}', '{"name": "x"}', '{')), **{**values, 'source': 'selected-entry'}))
        if rng.random() < 0.05:
            parts.append(part(rng.choice((PLUGIN_JSON, 'hooks/new')), rng.choice(('{}', manifest)), **values))
    rng.shuffle(parts)
    return case('workflow_hook_exemptions', components=parts, depth=4)


def make_fixed(rng):
    return case('fixed_host_policy', namespace=random_space(rng))


def make_digest(rng):
    component = ''.join(rng.choice('0123456789abcdef') for _ in range(64)) if rng.random() < 0.95 else rng.choice((HEX_A[1:], HEX_A.upper(), None, 1))
    return case('policy_digest', component=value_out(component), namespace=random_space(rng), off=random_off(rng), direct_allow=value_out(random_value(rng, 3)), depth=4)


def make_assert(rng):
    return case('assert_fixed_policy', settings=value_out(random_settings(rng)), off=random_off(rng))


def make_off(rng):
    settings = random_settings(rng)
    return case('apply_user_skill_off', namespace=random_space(rng), settings=value_out(settings if isinstance(settings, dict) else {}))


def make_output(rng):
    return case('component_policy_output', component=value_out(HEX_A), policy=points(HEX_B), namespace=random_space(rng), off=random_off(rng))


def random_skills(rng):
    names = rng.sample(('a', 'b', 'c', 'p:a', 'p:b', 'x-y'), rng.randrange(4))
    public = list(names) if rng.random() < 0.9 else names[1:]
    rng.shuffle(public)
    if rng.random() < 0.08:
        names.append(rng.choice((*names, '', 'a b', 1, None, MARK + '!')))
    return names if rng.random() < 0.97 else random_value(rng), list(map(points, public))


def make_init(rng):
    skills, public = random_skills(rng)
    value = {'type': 'init' if rng.random() < 0.97 else random_value(rng), 'skills': skills}
    if rng.random() < 0.3:
        value['subtype' if rng.random() < 0.9 else random_name(rng)] = random_value(rng)
    return case('sanitize_init', raw=broken(rng, json.dumps(value)).hex(), public=public, depth=3)


def make_supervisor(rng):
    skills, public = random_skills(rng)
    init = {'type': 'init', 'skills': skills} if rng.random() < 0.5 else {'type': 'system', 'subtype': 'init', 'skills': skills, 'cwd': MARK}
    result = {'type': 'result', 'is_error': rng.random() < 0.5 if rng.random() < 0.96 else random_value(rng)}
    if rng.random() < 0.6:
        denial = lambda: {'tool_name': rng.choice(('Write', 'Write', 'Edit')) if rng.random() < 0.96 else random_value(rng), 'tool_input': {'file_path': '/x' + random_text(rng, 3), 'content': MARK} if rng.random() < 0.9 else rng.choice(({}, {'command': 'ls'}, {'file_path': 1}, random_value(rng)))}
        result['permission_denials'] = [denial() if rng.random() < 0.97 else random_value(rng) for _ in range(rng.randrange(4))] if rng.random() < 0.97 else random_value(rng)
    stream = [init, result, *({'type': rng.choice(('assistant', 'user', None, 'system'))} for _ in range(rng.randrange(3)))]
    if rng.random() < 0.06:
        stream.append(rng.choice((init, result, random_value(rng))))
    rng.shuffle(stream)
    return case('sanitize_supervisor', raw=broken(rng, json.dumps(stream if rng.random() < 0.98 else stream[0])).hex(), public=public, depth=2)


def random_front(rng, chance=0.4):
    """`---` の間の本文。欄の組と、読み方が分かれる文字を混ぜる。"""
    def line():
        pick = rng.random()
        if pick < 0.62:
            key = rng.choice(FIELD_KEYS)
            if rng.random() < 0.06:
                key = key.translate(rng.choice(({0x73: 0x17f}, {0x6b: 0x212a}, {0x69: 0x130}, {0x69: 0x131}, {0x6d: '"m'}, {0x61: '\\x61'})))
            good = {'name': ('a', 'b', '"c"', 'p:a'), 'permissionMode': ('plan', 'default', '"manual"'), 'permission-mode': ('plan',), 'user-invocable': ('true', 'false'), 'userInvocable': ('true', 'false'), 'disable-model-invocation': ('true', 'false'), 'skills': ('', '[a]', '[a, "b"]')}
            value = rng.choice(good.get(key, ('', '{}', '[]', 'null', '~')) if rng.random() < 0.85 else FIELD_VALUES)
            return key + rng.choice((': ', ': ', ': ', ':', ' : ')) + value + rng.choice(('', '', '', '', ' # x', '#x', ' '))
        if pick < 0.76:
            return rng.choice(('  ', '\t', '', '', ' ')) + rng.choice(('- a', '- "b"', '-', '- hooks: x', '-x', '-\tc'))
        if pick < 0.86:
            return rng.choice(('  ', '\t')) + rng.choice(('x', 'y: 1', 'hooks: x', '<<: *a', '\\', '# hooks', 'z'))
        if pick < 0.94:
            return rng.choice(('', '# hooks: x', 'd: |', 'd: >-', 'd: x', 'x', 'x: hooks'))
        return rng.choice(('<<: *a', '{a: 1}', '[a]: 1', '? a', 'hooks', '"name": a', 'a b: 1', 'x\\', 'é: 1', '- a', '...', '---', '--- x', 'x---', '---\u3000'))
    ends = lambda: '\n' if rng.random() < 0.97 else rng.choice(('\r\n', '\r', '\x1c', '\x1d', '\x1e', '\x85', '\u2028', '\u2029', '\x0b', '\x0c', '\u3000', '\x1f'))
    text_ = ''.join(line() + ends() for _ in range(rng.choice((1, 1, 2, 3, 4) if rng.random() > chance else (2, 4, 6))))
    head = '---\n' if rng.random() < 0.94 else rng.choice(('--- \n', '---\r\n', '---x\n', '\ufeff---\n', ' ---\n', '\n---\n', 'x---\n', '---\u3000\n', '----\n'))
    tail = '---\n' if rng.random() < 0.94 else rng.choice(('', '--- \n', '---x\n', '...\n', ' ---\n', '---\r\n', '----'))
    return head + text_ + tail + rng.choice(('', '本文\n', 'hooks: x\n'))


def tidy_front(rng, *, agent=False, grants=0.3):
    """ふつうの形の frontmatter。まれに `random_front`。"""
    if rng.random() < 0.02:
        return random_front(rng)
    lines = []
    if rng.random() < 0.35:
        lines.append('name: ' + (rng.choice(PLAIN) if rng.random() < 0.97 else rng.choice(SKILL_NAMES)))
    if rng.random() < 0.15:
        lines.append('user-invocable: ' + rng.choice(('true', 'false', 'false')))
    if rng.random() < 0.15:
        lines.append('disable-model-invocation: ' + rng.choice(('true', 'false')))
    if rng.random() < (0.3 if agent else 0.04):
        lines.append(rng.choice(('hooks: {}', 'hooks: x', 'mcpServers: x', 'permissionMode: plan', 'permissionMode: auto', 'modules: []')))
    if agent and rng.random() < 0.6:
        lines += rng.choice((['skills: []'], ['skills: [a]'], ['skills: [a, b]'], ['skills:', '- a'], ['skills:', '  - p:a', '  - b'], ['skills: "a"']))
    if rng.random() < grants:
        lines.append('allowed-tools: ' + rng.choice(('Read(docs/**)', 'Bash(ls)', 'Bash(git log -1)', 'Read(docs/**), Bash(ls)', 'Write(x)', 'Bash(rm)', 'Read')))
    return front(*lines) if lines or rng.random() < 0.5 else 'x'


PLAIN = ('a', 'b', 'c', 'x-y', 'p:a')
KINDS = ('personal', 'personal', 'enterprise')


def user_parts(rng, count):
    """利用者と組織の skill・command・agent。"""
    found = []
    for _ in range(count):
        owner, name = rng.choice(KINDS), rng.choice(PLAIN) if rng.random() < 0.95 else rng.choice(('synced', 'Anthropic-skills', 'anthropic-skills:x', 'A', 'é', 'd'))
        role = rng.choice(('skill', 'skill', 'command', 'command', 'agent'))
        relative = {'skill': rng.choice((f'{name}/SKILL.md',) * 8 + (f'{name}/skill.md', f'{name}/x.md', f'{name}/b/SKILL.md', 'SKILL.md')), 'command': rng.choice((f'{name}.md',) * 5 + (f'd/{name}.md', f'{name}.MD', f'{name}.txt', '.md')), 'agent': f'{name}.md'}[role]
        found.append(part(relative, tidy_front(rng, agent=role == 'agent'), kind=f'{owner}-{role}', root=f'/{owner}/{role}'))
    return found


def random_manifest(rng, name):
    paths = {'commands': ('./commands', './a.md', './custom', './commands/a.md'), 'skills': ('./skills', './custom', './custom/x', './skills/a', './'), 'agents': ('./agents', './agents/a.md', './a.md', './custom/x/SKILL.md')}
    data = {'name': name} if rng.random() < 0.97 else rng.choice(({}, {'name': 1}, {'name': 'P'}, {'name': 'z'}))
    for field, choices in paths.items():
        pick = rng.random()
        if pick < 0.3:
            data[field] = rng.choice(choices) if rng.random() < 0.5 else [rng.choice(choices) for _ in range(rng.randrange(3))]
        elif pick < 0.33:
            data[field] = rng.choice(('./none', '../x', 1, [1], {'x': 1}, ['']))
    if rng.random() < 0.25:
        items = {}
        for _ in range(rng.randrange(1, 4)):
            item = {}
            if rng.random() < 0.5:
                item['source'] = rng.choice(('./a.md', './commands/a.md', './a.md', './none')) if rng.random() < 0.95 else random_value(rng)
            if rng.random() < 0.6 or not item:
                item['content'] = rng.choice(('x', 'x', tidy_front(rng))) if rng.random() < 0.96 else random_value(rng)
            if rng.random() < 0.3:
                item['allowedTools'] = [rng.choice(('Bash(ls)', 'Bash(rm)', 'Read(docs/**)', 'Read', '')) for _ in range(rng.randrange(3))] if rng.random() < 0.95 else random_value(rng)
            items[rng.choice(PLAIN) if rng.random() < 0.95 else random_name(rng)] = item if rng.random() < 0.98 else random_value(rng)
        data['commands'] = items
    if rng.random() < 0.05:
        data[random_name(rng)] = random_value(rng)
    return data


def plugin_tree(rng, root, name, prefix='', kind='plugin', **values):
    """plugin 1 つ分の部品。`prefix` は、skill のフォルダの中に置くときの名前。"""
    held = [prefix + item for item in ('', 'commands', 'skills', 'agents', 'custom', 'custom/x')]
    files = [('a.md', False), ('SKILL.md', False), ('commands/a.md', False), ('commands/d/b.md', False), ('skills/a/SKILL.md', False), ('skills/b/SKILL.md', False), ('agents/a.md', True), ('custom/x/SKILL.md', False), ('custom/c/skill.md', False), ('agents/n/b.md', True)]
    parts = [part(prefix + PLUGIN_JSON, broken(rng, json.dumps(random_manifest(rng, name)), 0.01), root=root, kind=kind, held=held, **values)] if rng.random() < 0.97 else []
    parts += [part(prefix + path, tidy_front(rng, agent=agent, grants=0.1), root=root, kind=kind, held=held, **values) for path, agent in files if rng.random() < 0.45]
    if rng.random() < 0.05:
        parts.append(part(prefix + rng.choice(('hooks/hooks.json', '.mcp.json', 'mods/x.js')), rng.choice(('{}', '{"hooks": {"x": 1}}', '{"s": {"command": "x"}}')), root=root, kind=kind, **values))
    return parts


def random_tree(rng):
    parts = user_parts(rng, rng.randrange(4))
    if rng.random() < 0.55:
        values = {} if rng.random() < 0.5 else {'plugin': 'p@m' if rng.random() < 0.95 else rng.choice(('q@m', 'p', '', 1))}
        parts += plugin_tree(rng, '/p', 'p', **values)
    if rng.random() < 0.2:
        folder = rng.choice(('f/', 'f/', 'f/', 'f/', 'synced/', 'f/g/'))
        parts += plugin_tree(rng, '/personal/skill', rng.choice(('p', 'f')), folder, rng.choice(('personal-skill', 'personal-skill', 'enterprise-skill')))
    if rng.random() < 0.25:
        entry = {'name': 'q', 'source': './q' if rng.random() < 0.95 else rng.choice(('./z', None, ['./q'], '../q'))}
        if rng.random() < 0.6:
            entry.update({key: value for key, value in random_manifest(rng, 'q').items() if key != 'name'})
        copied = json.dumps({'plugins': [entry, {'name': 'other'}]})
        parts.append(part('.claude-plugin/marketplace.json', broken(rng, copied, 0.01), kind='marketplace-manifest', root='/mk', source='/mk' if rng.random() < 0.97 else 'mk', entry=[{'plugin': 'q@m', 'entry': entry}]))
        parts += plugin_tree(rng, '/mk/q', 'q', plugin='q@m', source=rng.choice(('marketplace-source', 'marketplace-source', 'installed')))
        if rng.random() < 0.5:
            parts += plugin_tree(rng, '/i/q', 'q', plugin='q@m')
    if rng.random() < 0.5:
        rng.shuffle(parts)
    return parts


def make_fields(rng):
    return case('component_fields', raw=raw_hex(random_front(rng)))


def make_frontmatter(rng):
    return case('component_frontmatter', raw=raw_hex(random_front(rng)))


def make_front_security(rng):
    return case('component_frontmatter_security', raw=raw_hex(random_front(rng)), agent=rng.random() < 0.4)


def make_security(rng):
    label = rng.choice(('SKILL.md', 'hooks.json', 'x/hooks.json', 'plugin.json', 'plugin.json', '.claude-plugin/plugin.json')) if rng.random() < 0.85 else rng.choice(LABEL_PATHS)
    if label.endswith('hooks.json'):
        raw = broken(rng, hooks_contents(rng))
    elif label.endswith('.json'):
        # この枝の文は、旧版が名前をそのまま出す(コマンドからは通らない)。印は値にだけ使うので、名前から除く。
        raw = broken(rng, (manifest_text(rng) if rng.random() < 0.6 else random_json(rng, 4)).replace(MARK, 'k'))
    else:
        raw = random_front(rng)
    return case('component_security', raw=raw_hex(raw), label=points(label), agent=rng.random() < 0.3, depth=rng.choice((3, 4, 5)))


def make_grants(rng):
    return case('manifest_grants', raw=broken(rng, json.dumps(random_manifest(rng, 'p'))).hex(), depth=rng.choice((3, 4)))


def tree_maker(op):
    def make(rng):
        return case(op, components=random_tree(rng), depth=3)
    make.__name__ = 'make_' + op
    return make


def make_preloads(rng):
    return case('agent_preloads', components=random_tree(rng), namespace=namespace(lookup=[name for name in (*PLAIN, 'p:b', 'q:a') if rng.random() < 0.9]), depth=3)


def make_judge(rng):
    allow = [rule for rule in (*ALLOW, 'Bash(rm)', 'Write(x)') if rng.random() < 0.8]
    return case('judge_components', held=value_out({}), components=random_tree(rng), allow=list(map(points, allow)), classifier=rng.random() < 0.3, depth=3)


def make_winners(rng):
    """同じ主名の定義が、低い順位から高い順位へ置き換わる名前空間。ほかの名前の間に挟み、並びの保ち方も見る。"""
    low, high = sorted(rng.sample(range(4), 2))
    name = rng.choice(PLAIN[:4])
    found = [alias_part(RANKED[index], name, rng.choice((None, 'z', 'y')), *rng.choice(((), ('user-invocable: false',)))) for index in (low, high)]
    others = [alias_part(rng.choice(RANKED), other, rng.choice((None, 'z', name))) for other in rng.sample(PLAIN[:4], rng.randrange(3)) if other != name]
    rows = [*others[:1], found[0], *others[1:], found[1]]
    return {**case('component_namespace', components=rows, depth=3), 'tag': '勝者の置き換え'}


def make_aliases(rng):
    """3 つ以上の定義が同じ別名を持つ名前空間。別名の順位の置き換えと、同じ順位の衝突の両方が出る。"""
    ranks = sorted(range(4), key=lambda _: rng.random())[:rng.choice((3, 4))]
    if rng.random() < 0.5:
        ranks.sort()
    if rng.random() < 0.4:
        ranks.insert(rng.randrange(len(ranks)), rng.choice(ranks))
    names = rng.sample(('a', 'b', 'c', 'd', 'e', 'f'), len(ranks))
    return {**case('component_namespace', components=[alias_part(RANKED[rank], name, 'z', *rng.choice(((), ('user-invocable: false',), ('disable-model-invocation: true',)))) for rank, name in zip(ranks, names)], depth=3), 'tag': '3 つ以上の同じ別名'}


MAKERS = (make_strict_json, make_name, make_paths, make_held, make_reference, make_manifest, make_mcp, make_market, make_exemption, make_fixed, make_digest, make_assert, make_off, make_output, make_init, make_supervisor,
          make_fields, make_frontmatter, make_front_security, make_security, make_grants, make_preloads, make_judge, make_winners, make_aliases, *map(tree_maker, TREE_OPS))
# 組 C の関数ごとの、結果の種類(`classify`)の件数の下限(`--scale 1`。倍率に比べて増やす)。
FLOORS = {
    'agent_preloads': {'Unclear@1308': 19, 'Unclear@1384': 90, 'Unclear@1666': 70, 'Unclear@1668': 26, 'ok': 608},
    'apply_user_skill_off': {'Stop@1623': 100, 'TypeError': 8, 'ok': 766},
    'assert_fixed_policy': {'Stop@1596': 12, 'Stop@1601': 78, 'Stop@1604': 104, 'Stop@1608': 34, 'Stop@1611': 37, 'TypeError': 10, 'ok': 564},
    'checked_component_security': {'Unclear@1308': 15, 'Unclear@1376': 14, 'Unclear@1384': 199, 'Unclear@1980': 64, 'ok': 459},
    'component_fields': {'Unclear@1229': 94, 'Unclear@1234': 16, 'Unclear@1257': 63, 'Unclear@1263': 3, 'Unclear@1268': 54, 'Unclear@1273': 77, 'ok': 382, 'ok(空)': 121},
    'component_frontmatter': {'Unclear@1229': 85, 'Unclear@1234': 16, 'Unclear@1257': 59, 'Unclear@1263': 5, 'Unclear@1268': 55, 'Unclear@1273': 75, 'Unclear@1291': 2, 'Unclear@1293': 48, 'ok': 463},
    'component_frontmatter_security': {'Unclear@1229': 82, 'Unclear@1234': 8, 'Unclear@1257': 64, 'Unclear@1263': 1, 'Unclear@1268': 59, 'Unclear@1273': 79, 'Unclear@1980': 78, 'ok': 426},
    'component_manifests': {'Unclear@1308': 14, 'ok': 846},
    'component_namespace': {'Unclear@1308': 12, 'Unclear@1376': 6, 'Unclear@1384': 101, 'Unclear@1410': 6, 'Unclear@1467': 77, 'Unclear@1511': 34, 'ok': 504},
    'component_namespace(3 つ以上の同じ別名)': {'Unclear@1525': 226, 'ok': 646},
    'component_namespace(勝者の置き換え)': {'Unclear@1525': 7, 'ok': 872},
    'component_policy_output': {'ok': 900},
    'component_security': {'Unclear@1124': 2, 'Unclear@1132': 17, 'Unclear@1229': 14, 'Unclear@1257': 4, 'Unclear@1268': 3, 'Unclear@1273': 11, 'Unclear@1980': 17, 'Unclear@2028': 49, 'Unclear@2030': 7, 'Unclear@2034': 82, 'Unclear@2041': 90, 'ok': 458},
    'fixed_host_policy': {'ok': 900},
    'held_reference': {'Unclear@1376': 133, 'Unclear@1384': 604, 'ok': 109, 'ok(空)': 28},
    'judge_components': {'Stop@2151': 71, 'Unclear@1308': 15, 'Unclear@1376': 17, 'Unclear@1384': 203, 'Unclear@1467': 4, 'Unclear@1511': 2, 'Unclear@1666': 7, 'Unclear@1668': 64, 'Unclear@1980': 70, 'ok': 163, 'ok(空)': 55},
    'manifest_grants': {'Unclear@1132': 2, 'Unclear@2068': 51, 'ok': 89, 'ok(空)': 706},
    'manifest_paths_ok': {'ok': 532, 'ok(空)': 357},
    'manifest_reference': {'Unclear@1376': 31, 'Unclear@1384': 325, 'Unclear@1799': 271, 'ok': 253},
    'manifest_security': {'Unclear@1124': 6, 'Unclear@1132': 8, 'Unclear@1384': 58, 'Unclear@1815': 49, 'Unclear@1822': 7, 'Unclear@1830': 75, 'ok': 634},
    'marketplace_security': {'Unclear@1132': 1, 'Unclear@1997': 151, 'Unclear@2002': 10, 'Unclear@2008': 45, 'Unclear@2011': 11, 'Unclear@2013': 10, 'Unclear@2018': 48, 'ok': 554},
    'normalized_yaml_key': {'ok': 900},
    'plugin_agent_only_paths': {'Unclear@1308': 18, 'Unclear@1376': 17, 'Unclear@1384': 199, 'ok': 223, 'ok(空)': 338},
    'plugin_agents': {'Unclear@1308': 21, 'Unclear@1376': 4, 'Unclear@1384': 96, 'ok': 437, 'ok(空)': 252},
    'plugin_command_names': {'Unclear@1308': 18, 'Unclear@1368': 3, 'Unclear@1376': 7, 'Unclear@1384': 98, 'Unclear@1410': 3, 'Unclear@1467': 76, 'Unclear@1511': 40, 'ok': 263, 'ok(空)': 195},
    'policy_digest': {'Stop@310': 37, 'ok': 855},
    'sanitize_init': {'Stop@1903': 11, 'Stop@1905': 48, 'Stop@1910': 57, 'Stop@1913': 58, 'Unclear@1132': 2, 'ok': 685},
    'sanitize_supervisor': {'Stop@1905': 8, 'Stop@1910': 66, 'Stop@1913': 47, 'Stop@1922': 6, 'Stop@1927': 55, 'Stop@1932': 9, 'Stop@1936': 2, 'Stop@1941': 52, 'Unclear@1132': 1, 'ok': 579},
    'strict_json': {'Unclear@1124': 7, 'Unclear@1132': 124, 'ok': 727},
    'strict_plugin_mcp': {'AttributeError': 3, 'Unclear@1132': 6, 'Unclear@1376': 1, 'Unclear@1384': 205, 'Unclear@1866': 11, 'Unclear@1871': 42, 'Unclear@1874': 243, 'Unclear@1878': 1, 'ok': 331},
    'workflow_hook_exemptions': {'ok': 595, 'ok(空)': 280},
}


def group_c(checker, seed, scale):
    """関数ごとに `BLOCK` 件の塊を作る。塊の中身は、種・関数・塊の番号だけで決まる。"""
    rows = []
    for block in range(BLOCKS * scale):
        for maker in MAKERS:
            rng = random.Random(f'{seed}:{maker.__name__}:{block}')
            rows += [maker(rng) for _ in range(BLOCK)]
        if (block + 1) % 3 == 0:
            checker.compare('C', rows)
            rows = []
    checker.compare('C', rows) if rows else None


def check_floors(checker, scale):
    short = []
    for op, floors in FLOORS.items():
        found = checker.kinds['C', op]
        short += [f'{op} の {kind}: {found[kind]}(下限 {floor * scale})' for kind, floor in floors.items() if found[kind] < floor * scale]
    if short:
        raise Mismatch('組 C の結果の種類の件数が足りない: ' + '・'.join(short))


# ---------------------------------------------------------------- 組 D

AHEAD = 8            # 最後に通る段より先に、必ず比べる段の数
DEEPEST = 1100       # どの場面も、この段までに必ず再帰の上限に当たる
STEADY = 8           # 続けて同じ結果なら、もう変わらないとみなす段の数


def recursed(reply):
    message = text(reply.get('error', [None, []])[1])
    return reply.get('error', [None])[0] == 'RecursionError' or any(line in message for line in DEEP_FALLBACKS)


# 深い控えで reader の側が上限に当たると、`verified_*` は固定の理由に置き換える。深い frontmatter で PyYAML が上限に当たると、
# `cross_check_yaml` は固定の理由に置き換え、`grants` はそれも固定の行に置き換える。
DEEP_FALLBACKS = ('allowed-tools のある frontmatter を YAML として読めない', 'allowed-tools を解釈できない', 'host-settings の reader を検査できない', 'component の保持 reader を検査できない', 'component の digest を検査できない')


def last_passing(checker, scenes, env=None, within=(1, DEEPEST)):
    """場面ごとに、旧版が再帰の上限に当たらない最後の段。全場面をまとめて、`within` の範囲を 12 等分ずつ狭める。"""
    ranges = {name: within for name in scenes}
    ends = [row(count) for row in scenes.values() for count in within]
    replies = checker.old_replies(ends, env)
    for index, name in enumerate(scenes):
        if recursed(replies[2 * index]) or not recursed(replies[2 * index + 1]):
            raise Mismatch(f'組 D の {name} に、通る側と失敗の側の両方が無い')
    while any(high - low > 1 for low, high in ranges.values()):
        asked = [(name, low + (high - low) * step // 12) for name, (low, high) in ranges.items() if high - low > 1 for step in range(1, 12)]
        asked = list(dict.fromkeys((name, count) for name, count in asked if ranges[name][0] < count < ranges[name][1]))
        replies = checker.old_replies([scenes[name](count) for name, count in asked], env)
        for (name, count), reply in zip(asked, replies):
            low, high = ranges[name]
            ranges[name] = (low, min(high, count)) if recursed(reply) else (max(low, count), high)
    return {name: low for name, (low, _) in ranges.items()}


def compare_depths(checker, scenes, env=None, within=(1, DEEPEST)):
    """境目の 1 段手前から `AHEAD` 段先までを比べる。結果が変わり続ける場面は、`STEADY` 段続けて同じになるまで延ばす。"""
    passing = last_passing(checker, scenes, env, within)
    pending = {name: (last - 1, last + AHEAD) for name, last in passing.items()}
    tails = collections.defaultdict(list)
    sides = collections.defaultdict(set)
    while pending:
        asked = [(name, count) for name, (first, last) in pending.items() for count in range(max(first, 0), last + 1)]
        for (name, count), (_, old, _) in zip(asked, checker.compare('D', [scenes[name](count) for name, count in asked], env)):
            sides[name].add(recursed(old))
            tails[name].append(json.dumps(old.get('error', old.get('ok'))))
        pending = {name: (last + 1, last + STEADY) for name, (_, last) in pending.items() if len(set(tails[name][-STEADY:])) > 1 and last < DEEPEST}
    if any(found != {True, False} for found in sides.values()):
        raise Mismatch('組 D の場面に、通る側と失敗の側の両方が無い')
    return passing


def group_d(checker, bed):
    groups = collections.defaultdict(dict)
    for name in driver.DEEP:
        for shape in driver.SHAPES[:1] if name in driver.ONE_SHAPE else driver.SHAPES:
            op = driver.DEEP[name][0]
            groups[driver.RANGES.get(name, driver.NEAR)][f'{name}/{shape}'] = lambda count, op=op, name=name, shape=shape: case(op, deep=[name, shape, count])
    # 境目の近くだけを探す(範囲の両端が、通る側と失敗の側かは確かめる)。
    for within, scenes in groups.items():
        compare_depths(checker, scenes, within=within)
    # 控えの JSON の中の深さ。余分な項目として足すので、reader の照合の結果は変わらない。
    def states(ops, depths):
        return {f'{op}/{shape}/{depth}': lambda count, op=op, shape=shape, depth=depth: bed.deep_state(op, shape, count, depth)
                for op in ops for shape in driver.SHAPES for depth in depths}
    loaded = compare_depths(checker, states(STATE_OPS[:1], (3, 4)), bed.env).values()
    # `verified_*` は、1 件ごとに環境の全部を照らすので重い。先に `load_state` を通るので、その境目の近くだけを探す
    # (範囲の両端が、通る側と失敗の側かは確かめる)。
    compare_depths(checker, states(STATE_OPS[1:], (3,)), bed.env, (min(loaded) - 60, max(loaded) + 1))


# ---------------------------------------------------------------- 組 E

STATE_OPS = ('load_state', 'verified_host_settings', 'verified_components', 'verified_component_digest')


def write(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw if isinstance(raw, bytes) else raw.encode())


def hex_of(raw):
    return hashlib.sha256(raw).hexdigest()


@functools.lru_cache(maxsize=None)
@functools.cache
def s2e_commands():
    return load_module(S2E_COMMANDS, 's2e_commands')


class Bed:
    """旧版の `bootstrap` が控えた、利用者の環境の 1 つ。"""

    def __init__(self, checker, name, prepare=None, bare=False, stops=False):
        """`bare` は、loop-selftest と同じ、配布物だけの環境。`stops` は、控えを作る段階で止まることを確かめる。"""
        self.checker, self.base = checker, checker.work / name
        self.home, self.plugin, self.market, self.managed = self.base / 'home', self.base / 'plugin', self.base / 'market', self.base / 'managed'
        self.config = self.base / 'config' if bare else self.home / '.claude'
        self.user = self.config / 'settings.json'
        self.env = base_env(self.home)
        if bare:
            self.env['CLAUDE_CONFIG_DIR'] = str(self.config)
            self.build_bare()
        else:
            self.build()
        if prepare:
            prepare(self)
        if stops:
            done = checker.run(self.bootstrap(), self.env)
            if done.returncode != 20 or done.stdout:
                raise Mismatch(f'控えを作る段階で止まらない: {name}: {done.returncode} {done.stderr[-500:]!r}')
            return
        run = json.loads(checker.child(self.bootstrap(), self.env))
        self.state, self.sha = Path(run['state']), run['sha256']
        self.value = json.loads(self.state.read_bytes())
        self.guard = self.state.parent / 'environment-guard.py'
        if self.guard.read_bytes() != GUARD.read_bytes() or self.value['guard_sha256'] != LEGACY_SHA256[GUARD]:
            raise Mismatch('控えのコピーが移植元と違う')
        self.variants, self.lock = 0, threading.Lock()

    def build_bare(self):
        write(self.plugin / PLUGIN_JSON, '{"name": "dev-workflow"}')
        write(self.plugin / 'skills/a/SKILL.md', '---\nname: a\ndescription: x\n---\n')
        write(self.base / 'inventory.json', '[]')
        for folder in (self.home, self.config / 'skills', self.managed):
            folder.mkdir(parents=True, exist_ok=True)

    def build(self):
        skill = '---\nname: %s\ndescription: x\n---\n本文\n'
        write(self.plugin / PLUGIN_JSON, '{"name": "dev-workflow"}')
        write(self.plugin / 'hooks/hooks.json', bytes.fromhex(driver.HOOKS_HEX))
        write(self.plugin / 'skills/a/SKILL.md', skill % 'a')
        write(self.plugin / 'skills/a/references/x.md', 'x')
        write(self.plugin / 'commands/c.md', 'c')
        write(self.plugin / 'agents/g.md', '---\nname: g\ndescription: x\n---\n')
        write(self.config / 'settings.json', json.dumps({'permissions': {'allow': ['Bash(ls)', 'Read(docs/**)']}, 'skillOverrides': {'b': 'off'}, 'env': {'A': MARK}}))
        write(self.config / 'skills/s/SKILL.md', skill % 's')
        write(self.base / 'linked/SKILL.md', skill % 'linked')
        (self.config / 'skills/link').symlink_to(self.base / 'linked')
        write(self.config / 'commands/d/e.md', 'e')
        write(self.config / 'agents/h.md', '---\nname: h\ndescription: x\n---\n')
        installed = self.config / 'plugins/cache/p'
        entry = {'name': 'p', 'source': './plugins/p', 'strict': True}
        for root in (installed, self.market / 'plugins/p'):
            write(root / PLUGIN_JSON, '{"name": "p"}')
            write(root / 'skills/q/SKILL.md', skill % 'q')
            (root / 'empty').mkdir()
        write(self.market / '.claude-plugin/marketplace.json', json.dumps({'name': 'm', 'plugins': [entry]}))
        write(self.config / 'plugins/known_marketplaces.json', json.dumps({'m': {'installLocation': str(self.market)}}))
        write(self.config / 'plugins/installed_plugins.json', json.dumps({'version': 2, 'plugins': {'p@m': [{'installPath': str(installed), 'scope': 'user'}]}}))
        write(self.base / 'inventory.json', json.dumps([{'id': 'p@m', 'installPath': str(installed), 'scope': 'user', 'enabled': True}]))
        write(self.managed / 'managed-settings.json', '{"skillOverrides": {"z": "on"}}')
        write(self.managed / 'managed-settings.d/10.json', '{"disableBundledSkills": true}')
        write(self.managed / '.claude/skills/m/SKILL.md', skill % 'm')
        write(self.home / '.gitconfig', f'[user]\n\tname = x\n[include]\n\tpath = {self.home}/more.cfg\n')
        write(self.home / 'more.cfg', '[core]\n\tpager = cat\n')

    def bootstrap(self):
        args = ['bootstrap', '--root', str(self.plugin), '--output', str(self.base / 'held'), '--inventory', str(self.base / 'inventory.json'), '--managed-dir', str(self.managed)]
        if MAC:
            # Mac の `/etc` はリンクなので、既定の監視先だけを実パスへ置き換えた旧版で控える(コピーは元のまま)。
            module = s2e_commands()
            wrapper = self.base / 'bootstrap.py'
            wrapper.write_text(module.OLD_PATCHED.replace(module.REAL_ETC_LINE, f'real = {str(self.checker.real_etc)!r}'), encoding='utf-8')
            return [sys.executable, '-I', '-B', str(wrapper), str(GUARD), *args]
        return [sys.executable, '-I', '-B', str(GUARD), *args]

    def rows(self, state=None, expected=None, ops=STATE_OPS):
        state = value_out(str(self.state) if state is None else state)
        expected = value_out(self.sha if expected is None else expected)
        return [case(op, state=state, expected=expected, depth=depth) for op in ops for depth in ((3, 4) if op == 'load_state' else (3,))]

    def variant(self, raw, copy=None, place=None):
        """控えの中身とコピーだけを替えた、別のフォルダの控え。`raw` は、バイト列か、控えの値を書き換える関数。"""
        self.variants += 1
        folder = self.base / f'v{self.variants}'
        folder.mkdir()
        if callable(raw):
            value = json.loads(self.state.read_bytes())
            raw = raw(value) or value
            raw = json.dumps(raw).encode()
        write(folder / 'environment.json', raw)
        target = folder / 'environment-guard.py'
        if place:
            place(target)
        else:
            write(target, GUARD.read_bytes() if copy is None else copy)
        return folder / 'environment.json', hex_of(raw)

    def variant_rows(self, *args, ops=STATE_OPS, **values):
        state, sha = self.variant(*args, **values)
        return self.rows(str(state), sha, ops)

    def deep_state(self, op, shape, count, depth):
        folder = self.base / f'deep-{shape}-{count}'
        state = folder / 'environment.json'
        with self.lock:  # 同じ控えを使う場面が、同時に作らないように
            if not folder.exists():
                raw = self.state.read_bytes().rstrip()
                write(state, raw[:-1] + b', "z": ' + driver.nested_json(shape, count, '0').encode() + b'}')
                write(folder / 'environment-guard.py', self.guard.read_bytes())
        return case(op, state=value_out(str(state)), expected=value_out(hex_of(state.read_bytes())), depth=depth)


def state_texts(value):
    """`load_state` の境目の、控えの中身。"""
    small = lambda **values: json.dumps({'version': 3, 'entries': {}, 'host_settings': [], 'guard_sha256': LEGACY_SHA256[GUARD], **values}).encode()
    yield from (b'', b'{', b'[]', b'null', b'3', b'{}', b'\xff', b'\xef\xbb\xbf{}', small(), small(version=3.0), small(version='3'), small(version=True), small(version=None), small(version=2), small(entries=[]), small(entries=None),
                small(z='1'), small(z=10 ** 30), small(z=float('nan')), small(z=1e400), small(z='\ud800'), small().decode().encode('utf-16'), small().decode().encode('utf-32-le'), small()[:-1], small() + b' x', small() + b' \n',
                b'{"version": 2, "version": 3, "entries": [], "entries": {}}', b'{"version": 3}', b'{"entries": {}}', b'{"version": 3, "entries": {}, "z": ' + b'1' * 4301 + b'}', b'{"version": 3, "entries": {"a": 1, "a": 2}}',
                b'{"version": 3e0, "entries": {}}', json.dumps(value, ensure_ascii=False, indent=1).encode())


def without(*names):
    def change(value):
        for name in names:
            del value[name]
    return change


def having(**values):
    return lambda value: value.update(values)


def premise_rows(bed):
    """環境を変えずに、控え・コピー・引数だけを変える場面。"""
    guard = GUARD.read_bytes()
    pad = lambda size: guard + b'#' * (size - len(guard) - 1) + b'\n'
    yield from bed.rows()
    # 渡すハッシュ値と、控えのパス
    for expected in (None, '', 0, 1, [], b'', b'a' * 64, bed.sha.upper(), bed.sha[:-1], bed.sha + '0', bed.sha + '\n', ' ' + bed.sha, HEX_A, [bed.sha], {'a': 1}, 1.5, True):
        yield from [case(op, state=value_out(str(bed.state)), expected=value_out(expected), depth=3) for op in STATE_OPS]
    folder = str(bed.state.parent)
    (bed.base / 'state-link').symlink_to(bed.state)
    (bed.base / 'folder-link').symlink_to(bed.state.parent)
    os.mkfifo(bed.base / 'state-fifo')
    write(bed.base / 'locked', bed.state.read_bytes())
    (bed.base / 'locked').chmod(0)
    for path in ('', 'environment.json', './environment.json', folder, folder + '/', folder + '/none.json', folder + '//environment.json', '/' + str(bed.state), str(bed.state) + '/', folder + '/../held/environment.json', folder + '/./environment.json',
                 str(bed.base / 'state-link'), str(bed.base / 'folder-link/environment.json'), str(bed.base / 'state-fifo'), str(bed.base / 'locked'), folder + '/a\x00b', folder + '/\ud800', '/', '/dev/null', '/proc/self/mem/x', None, 1, b'/x', [], folder + '/' + 'n' * 256):
        yield from [case(op, state=value_out(path), expected=value_out(bed.sha), depth=3) for op in STATE_OPS]
    # 控えの中身
    for raw in state_texts(bed.value):
        yield from bed.variant_rows(raw)
    exact = bed.state.read_bytes()
    yield from bed.variant_rows(exact + b' ' * (MAX_STATE - len(exact)))
    yield from bed.variant_rows(exact + b' ' * (MAX_STATE + 1 - len(exact)))
    for name in ('guard_sha256', 'host_settings', 'specs', 'root', 'copy', 'inventory'):
        yield from bed.variant_rows(without(name))
        for item in (None, 1, True, [], {}, '', 'x', [1], ['x'], {'a': 'b'}):
            yield from bed.variant_rows(having(**{name: item}))
    yield from bed.variant_rows(without('guard_sha256', 'host_settings'))
    for item in (HEX_A, HEX_A[1:], HEX_A + 'a', LEGACY_SHA256[GUARD].upper(), LEGACY_SHA256[GUARD] + '\n', 'g' * 64, [LEGACY_SHA256[GUARD]], 1.5):
        yield from bed.variant_rows(having(guard_sha256=item))
        yield from bed.variant_rows(having(guard_sha256=item, host_settings=None))
    # コピーだけの書き換え
    for copy in (b'', guard + b'\n', guard[:-1], guard.replace(b'host-settings', b'host-Settings', 1), b'x' * MAX_TEXT, pad(MAX_TEXT), pad(MAX_TEXT + 1)):
        yield from tagged(bed.variant_rows(having(), copy))
    locked = lambda target: (write(target, guard), target.chmod(0))
    for place in (lambda target: None, lambda target: target.symlink_to(bed.guard), lambda target: target.symlink_to('none'), os.mkfifo, lambda target: target.mkdir(), locked):
        yield from tagged(bed.variant_rows(having(), place=place))


def tagged(rows):
    """コピーだけの書き換えの行の印(件数を分けて出すため)。"""
    return [{**row, 'tag': 'コピーだけ'} for row in rows]


# 前提の外の場面の件数(3 つの呼び出しずつ)。
EXCLUDED_CASES = {
    'コピーの末尾に注釈を足して 4 MiB ちょうどにした': 3, 'コピーの末尾に、目印を書く処理を足した': 3, 'コピーを、目印を書いて別の値を返す物に替えた': 3,
    'コピーを 4 MiB より大きくした': 3, '別の値を返すコピー(コマンド)': 3, '例外を出すコピー(コマンド)': 3, '目印のファイルを作るコピー(コマンド)': 3,
}
TOO_LARGE = '読み取りの上限を超える'


def outcome_of(reply):
    return {name: reply[name] for name in ('ok', 'error') if name in reply}


def outside_cases(checker, bed, normal):
    """比較の前提の外: コピーと、控えの `guard_sha256` と、渡すハッシュ値を、そろえて書き換えた入力。

    Rust はコピーを実行しないので、コピーを変えない控えの結果 `normal` と、全部の値で一致する(3 つの戻りには、控えの
    パスも `guard_sha256` も入らない)。旧版は書き換えたコピーを実行するので、目印ができ、返す値はコピーが決める。
    """
    guard = GUARD.read_bytes()
    note = lambda name: f"open({str(bed.base / 'mark')!r}, 'a').write({name!r} + chr(10))"
    values = {'read_host_settings': "{'user': None}", 'read_components': '[]', 'component_policy_digest': repr(HEX_B)}
    fake = ''.join(f'def {name}(state, expected):\n    {note(name)}\n    return {value}\n' for name, value in values.items()).encode()
    faked = [{'ok': value_out({'user': None})}, {'ok': []}, {'ok': points(HEX_B)}]
    too_large = None
    for (reason, copy, old_wanted, marks) in zip(EXCLUDED_CASES, (
            guard + b'#' * (MAX_TEXT - len(guard) - 1) + b'\n', guard + note('loaded').encode() + b'\n', fake, guard + b'#' * (MAX_TEXT + 1 - len(guard))),
            (normal, normal, faked, too_large), ([], ['loaded'] * 3, sorted(values), [])):
        state, sha = bed.variant(having(guard_sha256=hex_of(copy)), copy)
        rows = [dict(row, id=index) for index, row in enumerate(bed.rows(str(state), sha, STATE_OPS[1:]))]
        if not all(map(checker.outside, rows)):
            raise Mismatch(f'前提の外の場面が、前提の外と判定されない: {reason}')
        mark = bed.base / 'mark'
        new = list(map(outcome_of, checker.new_side(rows, bed.env)))
        if mark.exists():
            raise Mismatch(f'Rust が、書き換えたコピーを実行した: {reason}')
        old = list(map(outcome_of, checker.old_side(rows, bed.env)))
        found = sorted(mark.read_text().split()) if mark.exists() else []
        mark.unlink(missing_ok=True)
        if found != marks:
            raise Mismatch(f'旧版での目印が違う: {reason}: {found}')
        if old_wanted is None:
            # 上限を超えたコピーは、ハッシュ値を見る前に、どちらも同じ文で拒む。
            matched = new == old and all(reply.get('error', [None])[0] == 'Stop' and TOO_LARGE in text(reply['error'][1]) for reply in new)
        else:
            matched = new == normal and old == old_wanted
        if not matched:
            raise Mismatch(f'前提の外の結果が違う: {reason}\n旧版 {show(old)}\nRust {show(new)}\n元の控え {show(normal)}')
        checker.excluded[reason] += len(rows)


def relink(path, target):
    path.unlink()
    path.symlink_to(target)


def replace_with(path, make):
    path.unlink()
    make(path)


def swap_link(bed):
    write(bed.base / 'other/SKILL.md', (bed.base / 'linked/SKILL.md').read_bytes())
    relink(bed.config / 'skills/link', bed.base / 'other')


def set_settings(**values):
    return lambda bed: write(bed.config / 'settings.json', json.dumps(values))


# 照合のときだけ変える環境変数: 名前 → (変数, 旧版の 3 つの呼び出しの結果)。
ENVIRONMENTS = {
    '照合のときの HOME': (lambda bed: {'HOME': str(bed.base)}, ('ok', 'ok', 'ok')),
    '照合のときの CLAUDE_CONFIG_DIR(同じ)': (lambda bed: {'CLAUDE_CONFIG_DIR': str(bed.config)}, ('ok', 'ok', 'ok')),
    '照合のときの CLAUDE_CONFIG_DIR(別)': (lambda bed: {'CLAUDE_CONFIG_DIR': '/none'}, ('ok', 'ok', 'ok')),
    '照合のときの CLAUDE_CONFIG_DIR(相対)': (lambda bed: {'CLAUDE_CONFIG_DIR': 'x'}, ('ok', 'ok', 'ok')),
    '照合のときの XDG_CONFIG_HOME': (lambda bed: {'XDG_CONFIG_HOME': '/none'}, ('ok', 'ok', 'ok')),
    '照合のときの GIT_CONFIG_GLOBAL': (lambda bed: {'GIT_CONFIG_GLOBAL': '/none'}, ('ok', 'ok', 'ok')),
    '照合のときの PATH': (lambda bed: {'PATH': '/none'}, ('host-settings の reader を検査できない', 'ok', 'ok')),
}
# 控えた後の環境の変更: 名前 → (変え方, 旧版の 3 つの呼び出しの結果)。
CHANGES = {
    '設定の中身': (set_settings(a=1), ('配布物または利用者の設定の内容が変わった', 'ok', 'ok')),
    '設定を消す': (lambda bed: (bed.config / 'settings.json').unlink(), ('配布物または利用者の設定の内容が変わった', 'ok', 'ok')),
    '設定の権限': (lambda bed: (bed.config / 'settings.json').chmod(0o600), ('配布物または利用者の設定の内容が変わった', 'ok', 'ok')),
    '設定を同じ中身で置き換え': (lambda bed: write(bed.config / 'settings.json', (bed.config / 'settings.json').read_bytes()), ('ok', 'ok', 'ok')),
    '設定をリンクに': (lambda bed: replace_with(bed.config / 'settings.json', lambda path: path.symlink_to(bed.home / 'more.cfg')), ('host-settings の reader を検査できない', 'ok', 'ok')),
    '設定をフォルダに': (lambda bed: replace_with(bed.config / 'settings.json', lambda path: path.mkdir()), ('host-settings の reader を検査できない', 'ok', 'ok')),
    '管理者の設定': (lambda bed: write(bed.managed / 'managed-settings.json', '{}'), ('配布物または利用者の設定の内容が変わった', 'ok', 'ok')),
    '管理者の設定の分割を足す': (lambda bed: write(bed.managed / 'managed-settings.d/20.json', '{}'), ('配布物または利用者の設定の内容が変わった', 'ok', 'ok')),
    '管理者の設定の分割を消す': (lambda bed: (bed.managed / 'managed-settings.d/10.json').unlink(), ('配布物または利用者の設定の内容が変わった', 'ok', 'ok')),
    '導入リンクの先': (swap_link, ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    '導入リンクを消す': (lambda bed: (bed.config / 'skills/link').unlink(), ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    '導入リンクの対象の中身': (lambda bed: write(bed.base / 'linked/SKILL.md', 'x'), ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    '導入リンクの対象に足す': (lambda bed: write(bed.base / 'linked/new.md', 'x'), ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    '導入リンクの対象を消す': (lambda bed: shutil.rmtree(bed.base / 'linked'), ('host-settings の reader を検査できない', 'component の保持 reader を検査できない', 'ok')),
    'skill の本文': (lambda bed: write(bed.config / 'skills/s/SKILL.md', 'x'), ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    'skill の本文の 1 バイト': (lambda bed: write(bed.config / 'skills/s/SKILL.md', (bed.config / 'skills/s/SKILL.md').read_bytes().replace(b's', b't', 1)), ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    'skill を足す': (lambda bed: write(bed.config / 'skills/new/SKILL.md', 'x'), ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    'skill を消す': (lambda bed: shutil.rmtree(bed.config / 'skills/s'), ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    'skill を FIFO に': (lambda bed: replace_with(bed.config / 'skills/s/SKILL.md', os.mkfifo), ('host-settings の reader を検査できない', 'component の保持 reader を検査できない', 'ok')),
    'skill の権限を外す': (lambda bed: (bed.config / 'skills/s/SKILL.md').chmod(0), ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    'command の本文': (lambda bed: write(bed.config / 'commands/d/e.md', 'x'), ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    'agent を足す': (lambda bed: write(bed.config / 'agents/i.md', 'x'), ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    '配布物の本文': (lambda bed: write(bed.plugin / 'skills/a/SKILL.md', 'x'), ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    '配布物の hook': (lambda bed: write(bed.plugin / 'hooks/hooks.json', '{}'), ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    '配布物を消す': (lambda bed: shutil.rmtree(bed.plugin), ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    '導入した plugin の本文': (lambda bed: write(bed.config / 'plugins/cache/p/skills/q/SKILL.md', 'x'), ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    '導入の一覧': (lambda bed: write(bed.config / 'plugins/installed_plugins.json', '{}'), ('配布物または利用者の設定の内容が変わった', 'ok', 'ok')),
    'marketplace の一覧': (lambda bed: write(bed.market / '.claude-plugin/marketplace.json', '{}'), ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    'marketplace の元の本文': (lambda bed: write(bed.market / 'plugins/p/skills/q/SKILL.md', 'x'), ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    'Git の設定': (lambda bed: write(bed.home / '.gitconfig', '[user]\n\tname = y\n'), ('host-settings の reader を検査できない', 'ok', 'ok')),
    'Git の include の先': (lambda bed: write(bed.home / 'more.cfg', '[core]\n\tpager = less\n'), ('host-settings の reader を検査できない', 'ok', 'ok')),
    'Git の include の先を消す': (lambda bed: (bed.home / 'more.cfg').unlink(), ('host-settings の reader を検査できない', 'ok', 'ok')),
    '監視しないファイル': (lambda bed: write(bed.home / 'unrelated', 'x'), ('ok', 'ok', 'ok')),
    '保持した配布物の写し': (lambda bed: write(bed.state.parent / 'plugin/skills/a/SKILL.md', 'x'), ('host-settings の reader を検査できない', 'ok', 'ok')),
}
# 控える前の環境の違い: 名前 → (変え方, 旧版の 3 つの呼び出しの結果)。
PREPARED = {
    'hook を止める設定': (set_settings(disableAllHooks=True), ('hooks-disabled', 'ok', 'ok')),
    '設定の env の置き換え': (set_settings(env={'CLAUDE_CONFIG_DIR': '/x'}), ('host-settings', 'ok', 'ok')),
    '設定が JSON でない': (lambda bed: write(bed.config / 'settings.json', '{'), ('host-settings', 'ok', 'ok')),
    '設定の名前の重複': (lambda bed: write(bed.config / 'settings.json', '{"a": 1, "a": 2}'), ('host-settings', 'ok', 'ok')),
    '設定が列': (lambda bed: write(bed.config / 'settings.json', '[]'), ('host-settings', 'ok', 'ok')),
    '設定が無い': (lambda bed: (bed.config / 'settings.json').unlink(), ('ok', 'ok', 'ok')),
    '設定に印と単独のサロゲート': (set_settings(skillOverrides={MARK: 'on', 'é\ud800': 'off'}, n=[1.5, -0.0, 10 ** 25, None, True]), ('ok', 'ok', 'ok')),
    '管理者の設定が壊れている': (lambda bed: write(bed.managed / 'managed-settings.d/10.json', '{'), ('host-settings', 'ok', 'ok')),
    '読めない文字の skill': (lambda bed: write(bed.config / 'skills/s/SKILL.md', b'\xff\x00'), ('ok', 'ok', 'ok')),
}


def tree_marks(base):
    """フォルダの下の、名前・種類・権限・実体・リンクの先・中身。場面の作り方が、実際に何かを変えたかを見る。"""
    found = set()
    for folder, folders, files in os.walk(base):
        for name in (*folders, *files):
            path = Path(folder, name)
            info = path.lstat()
            body = os.readlink(path) if path.is_symlink() else hex_of(path.read_bytes()) if path.is_file() and info.st_mode & 0o400 else ''
            found.add((str(path), info.st_mode, info.st_ino, info.st_mtime_ns, body))
    return found


def changed_tree(bed, change, name):
    before = tree_marks(bed.base)
    change(bed)
    if tree_marks(bed.base) == before:
        raise Mismatch(f'組 E の場面が、環境を何も変えていない: {name}')


def scene_results(checker, scene):
    """環境の場面 1 つ。控えを作り、変え、2 つの側に流す。プロセスは、どちらの側も 1 つずつ。"""
    index, name, prepare, change, extra = scene
    bed = Bed(checker, f'scene-{index}', prepare and (lambda bed: changed_tree(bed, prepare, name)))
    if change:
        changed_tree(bed, change, name)
    found = checker.pairs(bed.rows(), {**bed.env, **extra(bed)}, workers=1)
    before = tree_marks(bed.base)
    runs = bed_runs(bed, name, env=extra(bed))
    with concurrent.futures.ThreadPoolExecutor(2 * len(runs)) as pool:
        jobs = [(run, pool.submit(checker.launch, 'old', run), pool.submit(checker.launch, 'new', run)) for run in runs]
        commands = [(run, old.result(), new.result()) for run, old, new in jobs]
    if tree_marks(bed.base) != before:
        raise Mismatch(f'組 E の場面の起動が、フォルダを変えた: {name}')
    return found, commands


def judge_scene(checker, name, found, wanted):
    results = []
    for row, old, new in found:
        checker.judge('E', row, old, new)
        results.append('ok' if 'ok' in old else ': '.join([old['error'][0], text(old['error'][1])]).removeprefix('Stop: '))
    # `load_state` の 2 行は、どの場面でも通る(環境は見ないため)。
    if results[:2] != ['ok', 'ok'] or tuple(results[2:]) != wanted:
        raise Mismatch(f'組 E の場面の、旧版の結果が違う: {name}: {results}(期待 {wanted})')


def body_rows(bed):
    """`grants` と `component_policy` を、そのまま動かす。コマンドの全体の比較とは別に、引数と、控えの中の plugin の読み取りを見る。"""
    state, expected = value_out(str(bed.state)), value_out(bed.sha)
    held = str(bed.config / 'settings.json')
    tools = ([], ['Read(docs/**)'], [''], ['Read(docs/**), Bash(ls)', 'Bash(git log *)'], ['Read'], ['Bash(ls'], [MARK], ['é\ud800'])
    for allowed in tools:
        allowed = list(map(points, allowed))
        yield case('component_policy', state=state, expected=expected, allowed_tools=allowed, depth=3)
        for classifier in (False, True):
            yield case('grants', state=state, expected=expected, user_settings=value_out(held), allowed_tools=allowed, classifier=classifier, depth=3)
    for path in ('', 'settings.json', held + '/', '/none', held + '\ud800', None, [], 1, {}):
        yield case('grants', state=state, expected=expected, user_settings=value_out(path), allowed_tools=[], classifier=False, depth=3)
    for path, sha in ((str(bed.state), HEX_A), ('/none', bed.sha), ([], bed.sha), (str(bed.state), [])):
        yield case('component_policy', state=value_out(path), expected=value_out(sha), allowed_tools=[], depth=3)
        yield case('grants', state=value_out(path), expected=value_out(sha), user_settings=value_out(held), allowed_tools=[], classifier=False, depth=3)
    # 控えの中の plugin の写し。`copy` と `entries` だけを変え、読む先は、この場面のために作ったフォルダにする。
    copy = bed.base / 'copy'
    for name, raw in (('a.md', front('allowed-tools: Write(x)')), ('b.md', 'x'), ('.claude-plugin/plugin.json', '{"name": "p"}'), ('d/c.txt', 'x'), ('big.md', b'x' * (MAX_TEXT + 1)), ('empty.md', ''), ('n\n\x7fl.md', 'x')):
        write(copy / name, raw)
    (copy / 'link.md').symlink_to(copy / 'b.md')
    os.mkfifo(copy / 'fifo.md')
    good = lambda name: ['file', 420, hex_of((copy / name).read_bytes())]
    entries = [{}, {'plugin/a.md': good('a.md')}, {'plugin/b.md': good('b.md'), 'plugin/' + PLUGIN_JSON: good(PLUGIN_JSON), 'plugin/d/c.txt': good('d/c.txt'), 'plugin/d': ['directory', 493]}, {'plugin/empty.md': good('empty.md')}]
    entries += [{key: value} for key in ('plugin/b.md', 'plugin/none.md') for value in (['file', 420, HEX_A], ['file', 420, None], ['file', 420], ['file'], [], ['directory'], None, 'file', 1, {'0': 'file'}, ['File', 420, HEX_A], [['file'], 1, 2])]
    entries += [{key: ['file', 420, hex_of(b'x')]} for key in ('plugin', 'plugin/', 'pluginx/b.md', 'Plugin/b.md', 'plugin//b.md', 'plugin/../copy/b.md', 'plugin/./b.md', 'plugin/d', 'plugin/link.md', 'plugin/fifo.md', 'plugin/big.md', 'plugin/b.md\x00', 'plugin/\ud800', 'x', '')]
    entries += [{'plugin/b.md': ['file', 420, HEX_A], 'plugin/none.md': ['file', 1, HEX_A]}, {'plugin/' + name: ['file', 420, HEX_A] for name in ('b.md\n', 'd/c.txt')}, {'plugin/d/../' * 30 + 'b.md': ['file', 420, HEX_A]}]
    entries += [{key: ['file', 420, HEX_A]} for key in ('plugin/n\n\x7fl.md', *('plugin' + '/d/..' * count + '/b.md' for count in (56, 57, 58, 59, 80)))]
    for value in entries:
        for where in (str(copy), None, 1, str(copy) + '/', '', 'copy', '/none'):
            yield case('judge_components', held=value_out({'copy': where, 'entries': value}), components=[], allow=[], classifier=False, depth=3)
    # 配る実行ファイルの 3 つだけは 16 MiB まで、ほかは 4 MiB まで読む。名前の似た物・字面の違う同じファイルは 4 MiB のまま。
    bundle = 'bin/dev-workflow/'
    sizes = {'linux-x86_64/dev-workflow': MAX_TEXT + 1, 'linux-arm64/dev-workflow': MAX_BUNDLED_BINARY, 'macos-universal/dev-workflow': MAX_BUNDLED_BINARY + 1,
             'linux-x86_64/dev-workflow2': MAX_TEXT + 1, 'linux-x86_64/x/dev-workflow': MAX_TEXT + 1, 'dev-workflow': MAX_TEXT + 1, 'SHA256SUMS': MAX_TEXT}
    for name, size in sizes.items():
        write(copy / (bundle + name), b'')
        os.truncate(copy / (bundle + name), size)
    held = [{f'plugin/{bundle}{name}': good(bundle + name)} for name in sizes]
    held += [{f'plugin/{key}': good(bundle + 'linux-x86_64/dev-workflow')} for key in (f'/{bundle}linux-x86_64/dev-workflow', f'{bundle}./linux-x86_64/dev-workflow')]
    held.append({f'plugin/{bundle}linux-x86_64/dev-workflow': ['file', 493, HEX_A]})
    for value in held:
        yield case('judge_components', held=value_out({'copy': str(copy), 'entries': value}), components=[], allow=[], classifier=False, depth=3)
    yield case('judge_components', held=value_out({'entries': entries[1]}), components=[], allow=[], classifier=False, depth=3)


def allowed_settings(files=(), **settings):
    """直接の許可が検査を通る設定と、足す部品。"""
    def prepare(bed):
        write(bed.config / 'settings.json', json.dumps({'permissions': {'allow': ['Bash(ls)', 'Read(docs/**)']}, 'skillOverrides': {'s': 'off'}, **settings}))
        for name, raw in files:
            write(bed.config / name, raw)
    return prepare


# 控えの全体から `component_policy` と `grants` を最後まで動かす場面: 名前 → (準備, `component_policy` が通るか)。
POLICY_SCENES = {
    '通る設定': (allowed_settings(), True),
    '決まった名前の skill': (allowed_settings([('skills/checkup/SKILL.md', front()), ('skills/design/SKILL.md', front())]), True),
    '決まった名前の別名': (allowed_settings([('skills/w/SKILL.md', front('name: doctor')), ('skills/v/SKILL.md', front('name: checkup'))]), True),
    '決まった名前を利用者も止める': (allowed_settings([('skills/w/SKILL.md', front('name: doctor'))], skillOverrides={'doctor': 'off', 'w': 'on'}), True),
    '決まった名前を利用者が使う': (allowed_settings(skillOverrides={'doctor': 'on'}), False),
    '固定する値との競合': (allowed_settings(disableBundledSkills=False), False),
    '知らない skill を使う agent': (allowed_settings([('agents/q.md', front('skills: [zz]'))]), False),
    '知っている skill を使う agent': (allowed_settings([('agents/q.md', front('skills: [m]'))]), True),
    '広い許可': (allowed_settings(permissions={'allow': ['Read']}), False),
    '許可の要る欄': (allowed_settings([('skills/w/SKILL.md', front('hooks: x'))]), False),
    '使えない公開名': (allowed_settings([('commands/k.md', front()), ('commands/K/SKILL.md', front('name: K k'))]), False),
    '広い allowed-tools': (allowed_settings([('skills/w/SKILL.md', front('allowed-tools: Bash(rm *)'))]), True),
}


def policy_scene(checker, item):
    """場面 1 つ。`component_policy` と `grants` を、許可の渡し方を変えて比べる。"""
    index, (name, (prepare, passes)) = item
    bed = Bed(checker, f'policy-{index}', prepare)
    state, expected = value_out(str(bed.state)), value_out(bed.sha)
    rows = [case('component_policy', state=state, expected=expected, allowed_tools=list(map(points, allowed)), depth=3) for allowed in ([], ['Bash(git log *)'], ['Read'])]
    rows += [case('grants', state=state, expected=expected, user_settings=value_out(str(bed.config / 'settings.json')), allowed_tools=list(map(points, allowed)), classifier=classifier, depth=3)
             for allowed in ([], ['Bash(rm *)']) for classifier in (False, True)]
    found = checker.pairs(rows, bed.env, workers=1)
    if ('ok' in found[0][1]) != passes:
        raise Mismatch(f'組 E の場面で、旧版の結果が見込みと違う: {name}: {str(found[0][1])[:300]}')
    return found


def group_e(checker, bed):
    normal = checker.compare('E', bed.rows(ops=STATE_OPS[1:]), bed.env)
    normal = [outcome_of(old) for _, old, _ in normal]
    if any('ok' not in reply for reply in normal):
        raise Mismatch('組 E の元の控えが、旧版で通らない')
    checker.compare('E', list(premise_rows(bed)), bed.env)
    checker.compare('E', list(body_rows(bed)), bed.env)
    outside_cases(checker, bed, normal)
    nothing = lambda bed: {}
    scenes = [(name, None, None, extra, wanted) for name, (extra, wanted) in ENVIRONMENTS.items()]
    scenes += [(name, None, change, nothing, wanted) for name, (change, wanted) in CHANGES.items()]
    scenes += [(name, prepare, None, nothing, wanted) for name, (prepare, wanted) in PREPARED.items()]
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
        results = pool.map(lambda item: scene_results(checker, (item[0], *item[1][:4])), enumerate(scenes))
        launched = []
        for (name, *_, wanted), (found, commands) in zip(scenes, results):
            judge_scene(checker, name, found, wanted)
            launched.append(commands)
    group_changes(checker, launched)
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
        for found in pool.map(lambda item: policy_scene(checker, item), enumerate(POLICY_SCENES.items())):
            for row, old, new in found:
                checker.judge('E', row, old, new)
    for op, name in zip(STATE_OPS[1:], ('設定', '部品', 'digest')):
        checker.copies[f'{name}(関数)'] += sum(checker.kinds['E', f'{op}(コピーだけ)'].values())


# ---------------------------------------------------------------- 組 F

def fixed_tables(source):
    """旧版の `verified_*` の中の対応表(`fixed`)の、元の文の列。"""
    tables = {}
    for node in ast.parse(source).body:
        if isinstance(node, ast.FunctionDef) and node.name in STATE_OPS:
            tables[node.name] = [ast.literal_eval(item.value) for item in ast.walk(node) if isinstance(item, ast.Assign) and getattr(item.targets[0], 'id', None) == 'fixed']
    host, components = tables['verified_host_settings'], tables['verified_components']
    if (len(host), len(components), len(tables['verified_component_digest'])) != (1, 1, 0) or (len(host[0]), len(components[0])) != (18, 3):
        raise Mismatch('旧版の対応表の形が違う')
    return host[0], components[0]


REASON_OPS = {'verified_host_settings': ('read_host_settings', 'host_settings_reason'), 'verified_components': ('read_components', 'components_reason'),
              'verified_component_digest': ('component_policy_digest', 'component_digest_reason')}


def reply_rows(bed, copy, detail, ops=REASON_OPS, entries=None):
    """旧版は `copy` を持つ控えで `verified_*` を、Rust は対応表の関数を呼ぶ行。"""
    state, sha = bed.variant(json.dumps({'version': 3, 'entries': entries or {}, 'host_settings': [], 'guard_sha256': hex_of(copy)}).encode(), copy)
    for op in ops:
        yield {**case(REASON_OPS[op][1], detail=points(detail)), 'legacy': case(op, state=value_out(str(state)), expected=value_out(sha), depth=3)}


def raising(expression):
    return ''.join(f'def {name}(state, expected):\n    raise {expression}\n' for name, _ in REASON_OPS.values()).encode()


def reason_rows(bed):
    host, components = fixed_tables(LEGACY.read_text(encoding='utf-8'))
    known = list(dict.fromkeys([*host, *components]))
    others = ['', ' ', 'x', MARK, '/home/x/' + MARK, 'Host-settings', 'host-settings ', ' host-settings', 'host-settings\n', 'é\ud800', 'component', 'host-config-path: x', known[0][:-1], known[0] + '。', 'reader', *{*host.values(), *components.values()} - {*known}]
    for detail in (*known, *sorted(others)):
        yield from reply_rows(bed, raising(f'RuntimeError({detail!a})'), detail)
    for expression, detail in (('KeyError("host-settings")', "'host-settings'"), ('OSError(2, "x", "/y")', "[Errno 2] x: '/y'"), ('ValueError()', ''), ('ValueError("host-settings", 1)', "('host-settings', 1)"), ('RecursionError("hooks-disabled")', 'hooks-disabled'),
                               ('type("Stop", (Exception,), {})("host-settings")', 'host-settings'), ('RuntimeError("x") from ValueError("host-settings")', 'x')):
        yield from reply_rows(bed, raising(expression), detail)
    for copy in (b'', b'read_host_settings = read_components = component_policy_digest = 1\n', b'(', b'raise ValueError("host-settings-x")\n', b'\x00', b'\xff'):
        yield from reply_rows(bed, copy, 'reader')


def shape_rows(bed):
    """reader の戻りの形の確かめと、`held_directories`。旧版は値を返すコピー、Rust は `checked_components`。"""
    good = {'key': 'component:plugin:/r/a', 'kind': 'plugin', 'root': '/r', 'relative': 'a', 'path': '/r/a', 'raw': b'x\xff'}
    entries = {'component:plugin:/r': ['directory', 493], 'component:plugin:/r/d': ['directory'], 'component:plugin:/r//e/': ['directory'], 'component:plugin:/r/f': ['file'], 'component:plugin:/rx': ['directory'], 'component:plugin:/r/g': 'directory',
               'component:plugin:/r/h': [], 'component:plugin:/r/i': None, 'component:plugin:/r/k': ['x', 'directory'], 'component:plugin:/r/l': ['file', 'x', 'directory'], 'component:plugin:/r/\ud800': ['directory'], 'component:plugin:/': ['directory'], 'component:personal-skill:/r/z': ['directory'], 'plugin/d': ['directory'], 'component:plugin:/r/j': [['directory']]}
    second = dict(good, key='component:plugin:/r/b', relative='b')
    results = [None, {}, 'x', 1, [], [good], [good, good], [good, second], [good, dict(second, kind='personal-skill', key='component:personal-skill:x')], [1], [None], [{}], [good, 1], [dict(good, x=1)], [{**good, 1: 2}]]
    results += [[{key: value for key, value in good.items() if key != name}] for name in good]
    results += [[dict(good, **{name: value})] for name in good for value in (None, 1, b'x', 'x', '', [], {}, True)]
    results += [[dict(good, kind=kind, key=f'component:{kind}:x')] for kind in ('personal-skill', 'enterprise-skill', 'personal-command', 'enterprise-command', 'personal-agent', 'enterprise-agent', 'marketplace-manifest', 'personal', 'Plugin', '')]
    results += [[dict(good, **{name: value})] for name in ('source', 'plugin', 'entry') for value in (None, 'x', '', {'a': [1]}, [None], 1, True, 1.5, b'x')]
    results += [[dict(good, root=root)] for root in ('r', '/', '//r', '/r/', '/rx', '/r/d', '')] + [[dict(good, path=path)] for path in ('r', '/', '//')] + [[dict(good, key=key)] for key in ('component:plugin:', 'component:plugin', 'Component:plugin:/r')]
    for result in results:
        for held in (entries, {}):
            copy = b'def read_components(state, expected): return ' + ascii(result).encode() + b'\n'
            row, = reply_rows(bed, copy, '', ('verified_components',), held)
            yield {**row, **case('checked_components', result=value_out(result), entries=value_out(held))}


def group_f(checker, bed):
    checker.compare('F(対応表)', list(reason_rows(bed)), bed.env)
    checker.compare('F(戻りの形)', list(shape_rows(bed)), bed.env)


# ---------------------------------------------------------------- 組 G(コマンドの全体)

# コマンドの 1 回の起動。`raw` は標準入力のバイト列(無ければ空)、`form` は `feed` の形(fd 0 の付け替え)。
# `shown` は、旧版が標準出力に出す名前に印を入れた場面。
Run = collections.namedtuple('Run', 'name args env raw form shown fresh', defaults=(None, None, False, False))
PREFIX = 'ERROR [host-check] '


def command_args(command, state, sha, *, user='/none', allow=(), classifier=False):
    args = [command, '--state', str(state), '--expect-sha256', sha]
    if command == 'grants':
        args += ['--user-settings', str(user)] + ['--classifier'] * classifier
    return args + [item for rule in allow for item in ('--allowed-tools', rule)]


def bed_runs(bed, name, *, state=None, sha=None, allow=(), raw=None, env=None, commands=COMMANDS, **values):
    """1 つの控えを、3 コマンドに渡す起動。"""
    raw = init_stream([]) if raw is None else raw
    return [Run(f'{name}/{command}', command_args(command, state or bed.state, sha or bed.sha, user=bed.user, allow=allow), {**bed.env, **(env or {})}, raw if command == 'init-sanitize' else None, **values)
            for command in commands]


def init_stream(names, mode='', result='deny'):
    """loop-selftest のスタブが出す、起動時の出力。`mode` は `SELFTEST_INIT_MODE`、`result` は確認の結果の種類。"""
    init = {'type': 'system', 'subtype': 'init', 'skills': names, 'account': {'id': MARK}, 'session_id': MARK}
    denials = [{'tool_name': 'Write', 'tool_use_id': 'stub', 'tool_input': {'file_path': '/probe', 'content': MARK}}] if result == 'deny' else []
    last = {'type': 'result', 'subtype': 'error' if result == 'autherr' else 'success', 'is_error': result == 'autherr', 'result': 'DENIED' if result == 'deny' else result, 'permission_denials': denials}
    init.update({'wrong-type': {'skills': {}}, 'unknown': {'skills': [*names, 'unknown-native']}, 'duplicate-name': {'skills': ['repeat', 'repeat']}, 'large': {'account': {'id': 'x' * (5 * MIB)}}, 'extra': {'skills': [*names, 'mapped:hello']}}.get(mode, {}))
    return json.dumps({'missing': [last], 'duplicate': [init, init, last], 'missing-result': [init]}.get(mode, [init, last])).encode()


def reason_of(checker, outcome):
    """起動の結果の種類。失敗の文からは、一時フォルダのパスを除く。"""
    code, _, err = outcome
    if code == 0:
        return 'ok'
    return err.decode('utf-8', 'replace').removeprefix(PREFIX).rstrip('\n').replace(str(checker.work), '…')


def judge_run(checker, group, run, old, new):
    """1 回の起動の、旧版と Rust の (終了コード, 標準出力, 標準エラー) を照らして数える。"""
    if old != new:
        raise Mismatch(f'組 {group} の {run.name} が違う\n引数 {show(run.args, 2000)}\n旧版 {str(old)[:1500]}\nRust {str(new)[:1500]}')
    if old[0] not in (0, 20):
        raise Mismatch(f'組 {group} の {run.name} の終了コードが、見込みと違う: {str(old)[:1500]}')
    if MARK.encode() in new[2] or MARK.encode() in new[1] and not run.shown:
        raise Mismatch(f'組 {group} の {run.name} の出力に、値の印が出た: {str(new)[:600]}')
    if checker.outside_files(run.args[2], run.args[4]):
        raise Mismatch(f'比較の前提の外の入力を、ふつうの比較に混ぜた: {run.name}')
    checker.counts[group] += 1
    checker.kinds[group, run.args[0]][reason_of(checker, old)] += 1


def compare_runs(checker, group, bases, runs):
    """`runs` を両方の側で流して照らす。前後で、`bases` の下のフォルダが変わらないことも確かめる。結果(旧版の側)を返す。"""
    before = [tree_marks(base) for base in bases]
    with concurrent.futures.ThreadPoolExecutor(SLOTS) as pool:
        jobs = [(run, *(pool.submit(checker.launch, side, run) for side in ('old', 'new'))) for run in runs]
        found = [(run, old.result(), new.result()) for run, old, new in jobs]
    if [tree_marks(base) for base in bases] != before:
        raise Mismatch(f'組 {group} の起動が、フォルダを変えた')
    for run, old, new in found:
        judge_run(checker, group, run, old, new)
    return [old for _, old, _ in found]


# ---- 旧テストの場面

# 重い順。並べて流すときに、最後に 1 つだけ残らないように先に始める。
HEAVY_TESTS = ('DirectAllowTests.test_file_component_routes_and_scoped_controls', 'DirectAllowTests.test_selected_marketplace_routes_reach_shared_validator', 'DirectAllowTests.test_settings_types_are_strict_at_all_sources',
               'DirectAllowTests.test_bare_held_sources_rejected_despite_deny', 'GrantsTests.test_odd_settings_shapes_stop_with_the_contract')


def group_old_tests(checker):
    """旧テストの「コマンドの場面」の全部を動かし、テストが呼ぶ 3 コマンドを、同じ引数・同じ環境で Rust と照らす。"""
    wanted = json.loads(CASES_JSON.read_text(encoding='utf-8'))['tests']['コマンドの場面']
    heavy = [name for name in HEAVY_TESTS if name in wanted]
    rest = [name for name in wanted if name not in heavy]
    chunks = [[name] for name in heavy] + [rest[start::6] for start in range(6)]
    real_etc = str(checker.real_etc) if MAC else ''
    env = {**base_env(checker.home), 'TMPDIR': str(checker.work)}

    def one(names):
        argv = [sys.executable, '-I', '-B', str(DRIVER), 'tests', str(OLD_TESTS), str(checker.fixture), real_etc, *names]
        return [json.loads(line) for line in checker.child(argv, env).splitlines()]
    with concurrent.futures.ThreadPoolExecutor(SLOTS) as pool:
        replies = [reply for found in pool.map(one, chunks) for reply in found]
    judge_old_tests(checker, replies, wanted)


def judge_old_tests(checker, replies, wanted):
    if sorted(reply['test'] for reply in replies) != sorted(wanted):
        raise Mismatch('旧テストの結果が足りない')
    for reply in replies:
        name = reply['test']
        if reply['problem']:
            raise Mismatch(f'旧テスト {name} が通らない: {reply["problem"][0][-1500:]}')
        for command, old, new, same in reply['calls']:
            if old != new:
                raise Mismatch(f'旧テスト {name} の {command} が違う\n旧版 {old[0]} {bytes.fromhex(old[1])[:600]!r} {bytes.fromhex(old[2])[:600]!r}\nRust {new[0]} {bytes.fromhex(new[1])[:600]!r} {bytes.fromhex(new[2])[:600]!r}')
            if not same:
                raise Mismatch(f'旧テスト {name} の {command} が、フォルダを変えた')
            checker.counts['G(旧テスト)'] += 1
            checker.kinds['G(旧テスト)', command][reason_of(checker, (old[0], b'', bytes.fromhex(old[2])))] += 1
    found = {reply['test']: dict(sorted(collections.Counter(command for command, *_ in reply['calls']).items())) for reply in replies}
    if found != wanted:
        raise Mismatch('旧テストのコマンドの起動の数が、固定した値と違う: ' + json.dumps({name: runs for name, runs in found.items() if runs != wanted[name]}))
    checker.scenes = len(replies)


# ---- loop-selftest の場面

def files(texts, inventory=None):
    """控えの環境に、ファイルを足す準備。パスは控えの環境のフォルダから。`{base}` は、そのフォルダに替わる。"""
    def prepare(bed):
        for name, raw in texts.items():
            write(bed.base / name, raw.replace('{base}', str(bed.base)))
        if inventory:
            write(bed.base / 'inventory.json', json.dumps([{'scope': 'user', 'enabled': True, **item, **({'installPath': str(bed.base / item['installPath'])} if item.get('installPath') else {})} for item in inventory]))
    return prepare


def also(*steps):
    return lambda bed: [step(bed) for step in steps] and None


def link(path, target):
    def prepare(bed):
        (bed.base / path).parent.mkdir(parents=True, exist_ok=True)
        (bed.base / path).symlink_to(bed.base / target)
    return prepare


def skill_text(name, line):
    return f'---\nname: {name}\ndescription: h34\n{line}\n---\nbody\n'


WRITERS = ('Read', 'Grep', 'Glob', 'Write', 'Edit', 'NotebookEdit', 'MultiEdit')
SCOPED = ('Read(docs/**)',)
PROOF_ALLOW = ('Read(docs/**)', 'Glob(src/**)', 'Read(report:2026.txt)', 'Read(docs/report$2026.txt)')
INIT_MODES = ('missing', 'duplicate', 'wrong-type', 'unknown', 'duplicate-name', 'missing-result', 'large')


def loop_scenes():
    """場面の名前 → (控えの名前, 控える前の準備, 旧版で止まる所, 設定)。同じ控えの名前の場面は、控えを 1 つだけ作って使う。

    旧版で止まる所は、`loop.sh` が呼ぶ順(`component-policy`・`grants`・`init-sanitize`)で最初に失敗するコマンド。
    `控え` は、控えを作る段階で止まる場面。None は 3 つとも通る。設定は、`allow`(CLI の許可)・`mode` と `result`
    (起動時の出力)・`env`(照合のときだけの環境変数)・`change`(控えた後の変更)。
    """
    scenes = {}

    def add(name, prepare=None, stops=None, bed=None, **options):
        scenes[name] = (bed or name, prepare, stops, options)
    settings = lambda value, path='config/settings.json': files({path: json.dumps(value)})
    allow = lambda rule: {'permissions': {'allow': [rule]}}
    add('host/正常')
    for result in ('allow', 'autherr', 'noattempt'):
        add(f'host/確認の結果 {result}', bed='host/正常', result=result)
    add('h34/許可に含まれる skill', files({'config/skills/reader/SKILL.md': skill_text('reader', 'allowed-tools: Read(docs/**)')}), allow=SCOPED)
    add('h34/権限を足す skill', files({'config/skills/runner/SKILL.md': skill_text('runner', 'allowed-tools: Bash(node:*)')}), 'grants', allow=SCOPED)
    add('h34/権限を足す command', files({'config/commands/w.md': '---\nallowed-tools: Write\n---\n'}), 'grants')
    rescue = {'plug/commands/rescue.md': '---\ndescription: x\nallowed-tools: Bash(node:*), AskUserQuestion\n---\n'}
    add('h34/有効な plugin', files(rescue, [{'id': 'codex', 'version': '1.0', 'installPath': 'plug'}]), 'grants')
    add('h34/無効の plugin', files(rescue, [{'id': 'codex', 'version': '1.0', 'enabled': False, 'installPath': 'plug'}]))
    status = files({'config/skills/status/SKILL.md': skill_text('status', 'allowed-tools: Bash(git status)')})
    add('h34/同じ exact', status, allow=('Bash(git status)',))
    add('h34/違う exact', bed='h34/同じ exact', stops='grants', allow=('Bash(git status --short)',))
    clone = files({'clone/do-task/SKILL.md': skill_text('do-task', 'allowed-tools: Read(docs/**)'), 'clone/evil/SKILL.md': skill_text('evil', 'allowed-tools: Bash(rm *)')})
    add('h34/導入のリンク', also(clone, link('config/skills/do-task', 'clone/do-task')), allow=SCOPED)
    add('h34/権限を足すリンク先', also(clone, link('config/skills/do-task', 'clone/do-task'), link('config/skills/evil', 'clone/evil')), 'grants', allow=SCOPED)
    add('h34/FIFO', lambda bed: os.mkfifo(bed.config / 'skills/pipe.md'), '控え')
    add('h34/内側のリンク', also(clone, files({'config/skills/in/SKILL.md': skill_text('in', 'allowed-tools: Read(docs/**)')}), link('config/skills/in/other.md', 'clone/evil/SKILL.md')), '控え')
    for key in ('CLAUDE_CONFIG_DIR', 'HOME', 'XDG_CONFIG_HOME', 'CLAUDE_CODE_SIMPLE', 'CLAUDE_CODE_SAFE_MODE', 'CLAUDE_CODE_SHELL_PREFIX'):
        add(f'h50/設定の env {key}', settings({'env': {key: MARK}}), 'component-policy')
    add('h50/設定の補助', settings({'policyHelper': MARK}), 'component-policy')
    for key in ('CLAUDE_CODE_REMOTE_SETTINGS_PATH', 'CLAUDE_CODE_MANAGED_SETTINGS_PATH', 'CLAUDE_CODE_MOCK_REMOTE_SETTINGS'):
        add(f'h50/起動の環境 {key}', bed='host/正常', env={key: MARK})
        add(f'h50/空の環境 {key}', bed='host/正常', env={key: ''})
    for name, env in (('CLAUDE_CONFIG_DIR が相対', {'CLAUDE_CONFIG_DIR': 'relative'}), ('CLAUDE_CONFIG_DIR が空', {'CLAUDE_CONFIG_DIR': ''}), ('HOME が相対', {'HOME': 'relative'})):
        add(f'h50/照合のときの {name}', bed='host/正常', env=env)
        add(f'h50/控えるときの {name}', lambda bed, env=env: bed.env.update(env), '控え')
    add('h50/管理者の設定の分割', settings({'env': {'CLAUDE_CODE_SAFE_MODE': MARK}}, 'managed/managed-settings.d/a.json'), 'component-policy')
    add('h50/受け取った設定', settings({'env': {'CLAUDE_CODE_SHELL_PREFIX': MARK}}, 'config/remote-settings.json'), 'component-policy')
    add('h46/skill の hook', files({'config/skills/one/SKILL.md': f'---\nhooks:\n  PreToolUse: [{{command: {MARK}}}]\n---\nbody\n'}), 'component-policy')
    add('h46/agent の権限', files({'config/agents/unsafe.md': '---\npermissionMode: bypassPermissions\n---\nbody\n'}), 'component-policy')
    add('h46/管理者の skill', files({'managed/.claude/skills/one/SKILL.md': '---\nallowed-tools: Bash\n---\nbody\n'}), 'grants')
    add('h46/固定する設定との競合', settings({'syncClaudeAiSkills': True}), 'component-policy')
    normal = also(files({'config/skills/doctor/SKILL.md': '---\nname: doctor\nuser-invocable: false\n---\nplain\n', 'target/SKILL.md': '---\nname: linked\n---\nplain\n', 'managed/.claude/skills/team/review/SKILL.md': '---\nname: review\n---\nplain\n',
                         'managed/.claude/agents/reader.md': '---\nname: reader\ntools: Read, Grep, Glob\n---\nplain\n'}), link('middle', 'target'), link('config/skills/linked', 'middle'))
    add('h46/正常', normal)
    for mode in INIT_MODES:
        add(f'h46/不正な init {mode}', bed='h46/正常', stops='init-sanitize', mode=mode)
    add('h46/本文を変えて控え直す', also(normal, lambda bed: write(bed.base / 'target/SKILL.md', '---\nname: linked\n---\nplain\n\nchanged\n')))
    active = [{'id': 'h46-local', 'installPath': 'active'}]
    local = lambda **more: json.dumps({'name': 'h46-local', **more})
    hook = {'PreToolUse': [{'command': MARK}]}
    add('h46/有効な plugin の manifest の hook', files({f'active/{PLUGIN_JSON}': local(hooks=hook)}, active), 'component-policy')
    add('h46/有効な plugin の module', files({f'active/{PLUGIN_JSON}': local(modules=['./run.js'])}, active), 'component-policy')
    add('h46/有効な plugin の既定の hook', files({f'active/{PLUGIN_JSON}': local(), 'active/hooks/hooks.json': json.dumps({'hooks': hook})}, active), 'component-policy')
    add('h46/有効な plugin が安全', files({f'active/{PLUGIN_JSON}': local(), 'active/skills/safe/SKILL.md': '---\nname: safe\n---\nplain\n'}, active))
    add('h46/有効な plugin の本文を変えて控え直す', files({f'active/{PLUGIN_JSON}': local(), 'active/skills/safe/SKILL.md': '---\nname: safe\n---\nplain\n\nchanged\n'}, active))
    safe = {f'active/{PLUGIN_JSON}': local(), 'active/skills/safe/SKILL.md': '---\nname: safe\n---\nplain\n'}
    one, two = {'id': 'cc-plugin-one@builtin', 'version': 'unknown'}, {'id': 'cc-plugin-two@builtin', 'version': 'unknown'}
    add('h46/内蔵の plugin がある一覧', files(safe, [one, *active]))
    add('h46/内蔵の plugin の一覧の違い version', files(safe, [{**one, 'version': '2'}, *active]))
    add('h46/内蔵の plugin の一覧の違い added', files(safe, [one, *active, two]))
    add('h46/内蔵の plugin の一覧の違い null', files(safe, [one, *active, {**two, 'installPath': None}]), '控え')
    add('h46/内蔵の plugin の一覧の違い other', files(safe, [one, *active, {**two, 'id': 'cc-plugin-two@builtin2'}]), '控え')
    fixed = bytes.fromhex(driver.HOOKS_HEX).decode()
    others = {f'{{}}hooks/{name}': (ROOT / 'plugins/dev-workflow/hooks' / name).read_text(encoding='utf-8') for name in ('tool-versions.sh', 'tool-requirements.tsv')}
    own = lambda root, raw=fixed: {f'{root}/hooks/hooks.json': raw, **{name.replace('{}', f'{root}/'): body for name, body in others.items()}}
    add('h46/自身の決まった hook', files(own('plugin')))
    market = {**own('plugin'), **own('market/own'), **own('installed'), f'market/own/{PLUGIN_JSON}': '{"name":"dev-workflow"}', f'installed/{PLUGIN_JSON}': '{"name":"dev-workflow"}',
              'market/.claude-plugin/marketplace.json': '{"plugins":[{"name":"dev-workflow","source":"./own"}]}', 'config/plugins/known_marketplaces.json': '{"m": {"installLocation": "{base}/market"}}',
              'config/plugins/installed_plugins.json': '{"plugins": {"dev-workflow@m": [{"scope": "user", "installPath": "{base}/installed"}]}}'}
    listed = [{'id': 'dev-workflow@m', 'version': '1', 'installPath': 'installed'}]
    add('h46/導入元から入れた自身の hook', files(market, listed))
    recorded = {**market, 'config/plugins/installed_plugins.json': '{"plugins": {"dev-workflow@m": [{"scope": "user", "installPath": "{base}/installed"}, {"scope": "project", "installPath": "{base}/installed"}]}}'}
    add('h46/2 つの範囲に導入した自身の plugin', files(recorded, [*listed, {**listed[0], 'scope': 'project'}, one]))
    add('h46/知らない範囲の重なり', files(recorded, [*listed, {**listed[0], 'scope': 'managed'}, one]), '控え')
    add('h46/導入元から入れた自身の hook に余分なファイル', files({**market, 'installed/hooks/extra.sh': 'echo extra\n'}, listed), 'component-policy')
    add('h46/自身の hook の写し', files({**own('plugin'), **own('active'), f'active/{PLUGIN_JSON}': local()}, active), 'component-policy')
    add('h46/自身の hook の字面が違う', files(own('plugin', fixed + '\n')), 'component-policy')
    folder = {f'{PLUGIN_JSON}': '{"name":"safe-plugin","mcpServers":{"safe":{"command":"must-not-start"}}}', 'SKILL.md': 'root skill\n', 'skills/nested/SKILL.md': 'nested skill\n'}
    at = lambda root, identity, path: files({f'{root}/{name}': raw for name, raw in folder.items()}, [{'id': identity, 'installPath': path}])
    add('h46skillsdir/正常', at('config/skills/local', 'safe-plugin@skills-dir', 'config/skills/local'))
    chain = lambda identity, path: also(at('target', identity, path), link('middle', 'target'), link('config/skills/local', 'middle'))
    add('h46skillsdir/多段のリンク', chain('safe-plugin@skills-dir', 'config/skills/local'))
    add('h46skillsdir/name', chain('wrong@skills-dir', 'config/skills/local'), '控え')
    add('h46skillsdir/outside', chain('safe-plugin@skills-dir', 'target'), '控え')
    add('h46skillsdir/unknown', chain('safe-plugin@unknown', 'config/skills/local'), '控え')
    plain = files({'config/skills/plain/SKILL.md': 'plain\n'})
    add('h46recheck/正常', plain)
    add('h46recheck/控えた後の変更', plain, 'component-policy', change=lambda bed: write(bed.config / 'skills/plain/SKILL.md', 'plain\nchanged\n'))
    commands = {'allowed-tools': {'content': 'plain', 'allowedTools': ['Bash']}, 'content': {'content': '---\nallowed-tools: Bash\n---\nplain'}, 'safe': {'content': 'plain'}, 'source': {'source': './private/from-map.md'}}
    for mode, command in commands.items():
        entries = [{'name': 'mapped', 'source': './mapped', 'strict': False, 'commands': {'hello': command}}, {'name': 'inactive', 'source': './absent', 'hooks': hook}]
        texts = {'market/.claude-plugin/marketplace.json': json.dumps({'plugins': entries}), 'config/plugins/known_marketplaces.json': '{"m": {"installLocation": "{base}/market"}}',
                 'config/plugins/installed_plugins.json': '{"plugins": {"mapped@m": [{"scope": "user", "installPath": "{base}/installed"}]}}'}
        for root in ('market/mapped', 'installed'):
            texts.update({f'{root}/{PLUGIN_JSON}': '{"name":"mapped"}', f'{root}/private/from-map.md': 'plain\n'})
        passes = mode in ('safe', 'source')
        add(f'h46market/{mode}', files(texts, [{'id': 'mapped@m', 'version': '1', 'installPath': 'installed'}]), None if passes else 'grants')
        if passes:
            add(f'h46market/{mode} の init に余分な名前', bed=f'h46market/{mode}', stops='init-sanitize', mode='extra')
    for tool in WRITERS:
        for rule in (tool, f'{tool}(*)'):
            add(f'h47/CLI {rule}', bed='host/正常', stops='component-policy', allow=(rule,))
            add(f'h47/設定 {rule}', settings({'permissions': {'allow': [rule], 'deny': [rule], 'ask': [rule]}}), 'component-policy')
            add(f'h47enterprise/{rule}', files({'managed/.claude/commands/nested/one.md': f'---\nallowed-tools: {rule}\n---\nbody\n'}), 'grants')
        add(f'h47/有効な plugin {tool}', files({f'active/{PLUGIN_JSON}': '{"name":"h47-active"}', 'active/commands/one.md': f'---\nallowed-tools: {tool}(*)\n---\nbody\n'}, [{'id': 'h47-active', 'installPath': 'active'}]), 'grants')
    for name, path in (('cache', 'config/remote-settings.json'), ('managed', 'managed/managed-settings.json'), ('dropin', 'managed/managed-settings.d/one.json')):
        add(f'h47/{name}', settings(allow('Read(*)'), path), 'component-policy')
    for rule in ('Read (*)', 'Read( * )', f'Read(file_path:{MARK})', f'Edit(new_string:{MARK})', 'Read()', 'Read((docs/**))'):
        add(f'h47/あいまい {rule}', bed='host/正常', stops='component-policy', allow=(rule,))
    add('h47enterprise/hook', files({'managed/.claude/commands/nested/one.md': f'---\nhooks: {{PreToolUse: [{{command: {MARK}}}]}}\n---\nbody\n'}), 'component-policy')
    scoped = {'managed/.claude/commands/nested/one.md': '---\nallowed-tools: Read(docs/**)\n---\nenterprise\n', 'config/commands/nested/one.md': 'personal\n'}
    add('h47enterprise/正常', files(scoped), allow=SCOPED)
    add('h47enterprise/本文を変えて控え直す', files({**scoped, 'managed/.claude/commands/nested/one.md': '---\nallowed-tools: Read(docs/**)\n---\nenterprise\n\nchanged\n'}), allow=SCOPED)
    for name, rules in (('正常', PROOF_ALLOW), ('add', (*PROOF_ALLOW, 'Edit(src/**)')), ('remove', ()), ('scope', ('Read(other/**)',))):
        add(f'h47proof/CLI {name}', bed='host/正常', allow=rules)
    add('h47proof/設定を足す', settings(allow('Read(notes/**)')), allow=PROOF_ALLOW)
    add('h47proof/設定だけ', bed='h47proof/設定を足す')
    add('h47proof/設定の scope', settings(allow('Read(other/**)')), allow=PROOF_ALLOW)
    add('h47proof/控えた後の設定の変更', settings(allow('Read(notes/**)')), 'component-policy', change=lambda bed: write(bed.config / 'settings.json', json.dumps(allow('Read(**)'))))
    return scenes


def loop_lines(source, sections):
    """loop-selftest の節ごとの、起動の行と `for` の行。"""
    found, section = {name: [] for name in sections}, None
    for line in source.splitlines():
        if line.startswith('if want '):
            name = line.split()[2].rstrip(';')
            section = name if name in found else None
        elif line == 'fi':
            section = None
        elif section and line.split()[:1] and line.split()[0] in ('run_loop', 'h46_early', 'h50_rejected', 'h50_path_rejected', 'for'):
            found[section].append(line.strip())
    return found


def check_loop_lines(book, source, scenes):
    """節の行と場面の対応の一覧の確かめ。(行の数, 対象外の行の数) を返す。"""
    found = loop_lines(source, book)
    used, outside = set(), 0
    for section, rows in book.items():
        lines = [line for line, _ in rows]
        if not lines or lines != found[section]:
            raise Mismatch(f'loop-selftest の節 {section} と、場面の対応の一覧が違う: 一覧に無い行 {[line for line in found[section] if line not in lines]}・節に無い行 {[line for line in lines if line not in found[section]]}(順と数も見る)')
        for line, target in rows:
            if isinstance(target, str):
                if not target:
                    raise Mismatch(f'loop-selftest の節 {section} の行に、理由が無い: {line}')
                outside += 1
                continue
            unknown = [name for name in target if name not in scenes]
            if unknown or not target:
                raise Mismatch(f'loop-selftest の節 {section} の行の場面が無い: {line}: {unknown}')
            used.update(target)
    if used != set(scenes):
        raise Mismatch(f'loop-selftest のどの行にも結び付かない場面: {sorted(set(scenes) - used)}')
    return sum(map(len, book.values())), outside


def loop_bed(checker, item):
    """控えを 1 つ作り、その控えを使う場面を全部流す。戻りは (場面, 起動, 旧版, Rust) の列。"""
    index, scenes = item
    (_, prepare, stops, _), *_ = scenes.values()
    bed = Bed(checker, f'loop-{index}', prepare, bare=True, stops=stops == '控え')
    found = []
    for name, (_, _, stops, options) in scenes.items():
        if stops == '控え':
            found.append((name, None, None, None))
            continue
        if 'change' in options:
            changed_tree(bed, options['change'], name)
        before = tree_marks(bed.base)
        values = {'allow': options.get('allow', ()), 'env': options.get('env')}
        policy, grants = bed_runs(bed, name, commands=COMMANDS[1::-1], **values)
        rows = [(name, run, checker.launch('old', run), checker.launch('new', run)) for run in (policy, grants)]
        code, out, _ = rows[0][2]
        names = json.loads(out)['public_names'] if code == 0 else []
        run, = bed_runs(bed, name, commands=COMMANDS[2:], raw=init_stream(names, options.get('mode'), options.get('result', 'deny')), **values)
        found += [*rows, (name, run, checker.launch('old', run), checker.launch('new', run))]
        if tree_marks(bed.base) != before:
            raise Mismatch(f'loop-selftest の場面が、フォルダを変えた: {name}')
    return found


def wrong_stops(codes, scenes):
    """旧版で止まる所が、期待と違う場面。`codes` は場面ごとの `component-policy`・`grants`・`init-sanitize` の終了コード。"""
    wrong = []
    for name, (_, _, stops, _) in scenes.items():
        if stops != '控え':
            policy, grants, init = codes[name]
            good = {None: (policy, grants, init) == (0, 0, 0), 'component-policy': policy == 20 and init == 20, 'grants': (policy, grants, init) == (0, 20, 0), 'init-sanitize': (policy, grants, init) == (0, 0, 20)}[stops]
            if not good:
                wrong.append(f'{name}: {codes[name]}(期待 {stops})')
    return wrong


def group_loop(checker):
    scenes = loop_scenes()
    book = json.loads(CASES_JSON.read_text(encoding='utf-8'))['loop']
    lines, outside = check_loop_lines(book, LOOP_SELFTEST.read_text(encoding='utf-8'), scenes)
    beds = collections.defaultdict(dict)
    for name, scene in scenes.items():
        beds[scene[0]][name] = scene
    with concurrent.futures.ThreadPoolExecutor(SLOTS) as pool:
        found = [row for rows in pool.map(lambda item: loop_bed(checker, item), enumerate(beds.values())) for row in rows]
    codes = collections.defaultdict(list)
    for name, run, old, new in found:
        if run is None:
            checker.counts['G(控えで止まる)'] += 1
            continue
        judge_run(checker, 'G(loop)', run, old, new)
        codes[name].append(old[0])
    # 旧版を使い回した結果が、素の起動と同じこと(通る場面と、コマンドごとに止まる場面)。
    chosen = [item for item in found if item[0] in ('host/正常', 'h34/権限を足す skill', 'h46/skill の hook', 'h46/不正な init unknown', 'h46/正常')]
    plain = [checker.launch('old', run, flags=('-I', '-B')) for _, run, _, _ in chosen]
    if len(chosen) != 15 or plain != [old for _, _, old, _ in chosen]:
        raise Mismatch('旧版を使い回した結果が、素の起動と違う')
    wrong = wrong_stops(codes, scenes)
    if wrong:
        raise Mismatch('loop-selftest の場面の、旧版の結果が違う: ' + '・'.join(wrong))
    print(f'loop-selftest の節 {len(book)}・行 {lines}(場面に結び付けた {lines - outside}・理由を書いて外した {outside})・場面 {len(scenes)}')


# ---- 控えた後と、読み取りの途中の変更

# 組 E の環境の場面で、3 コマンドが出す失敗の文の全部。
CHANGE_REASONS = {
    'component-policy': {**dict.fromkeys(('component が UTF-8 でない', 'hooks-disabled'), 1), 'component の保持 reader を検査できない': 19, 'host-settings': 5, 'host-settings の reader を検査できない': 7, 'ok': 10, '配布物または利用者の設定の内容が変わった': 7},
    'grants': {**dict.fromkeys(('component が UTF-8 でない', 'hooks-disabled'), 1), 'host-settings': 5, 'host-settings の reader を検査できない': 9, 'ok': 10, '控えた時から component の実体が変わった': 17, '配布物または利用者の設定の内容が変わった': 7},
    'init-sanitize': {**dict.fromkeys(('component が UTF-8 でない', 'hooks-disabled'), 1), 'component の保持 reader を検査できない': 19, 'host-settings': 5, 'host-settings の reader を検査できない': 7, 'init の公開 skill 名が検査済み component と違う': 10,
                      '配布物または利用者の設定の内容が変わった': 7},
}


def group_changes(checker, scenes):
    """組 E の環境の場面の控えを使って、3 コマンドを比べた結果。"""
    for found in scenes:
        for run, old, new in found:
            judge_run(checker, 'G(変化)', run, old, new)
    check_reasons(checker, 'G(変化)', CHANGE_REASONS)


def check_reasons(checker, group, wanted):
    """旧版が出した失敗の文と、コマンドごとの件数を、固定の表と照らす。"""
    found = {command: dict(sorted(kinds.items())) for (name, command), kinds in sorted(checker.kinds.items()) if name == group}
    if found != wanted:
        raise Mismatch(f'{group} の、旧版の結果の種類が違う: {json.dumps(found, ensure_ascii=False)}\n期待 {json.dumps(wanted, ensure_ascii=False)}')


# 読み取りの途中の変更: 名前 → (地点(地点の種類, 前か後, 数え方), 動作)。数え方は、何番目の読み取り(0 から)と、
# 1 回の読み取りで開く回数から、差し込む回を返す。`open` は `/` から 1 段ずつ数え、`read` と `fstat` は 2 回ずつ。
INJECTIONS = {
    '見る前に消す': (('open', 'before', lambda index, opens: index * opens + 1), [('remove', {})], 'gone'),
    '見る前にリンクへ': (('open', 'before', lambda index, opens: index * opens + 1), [('remove', {}), ('symlink', {'to': '{spare}'})], '通常ファイルでない'),
    '見る前に書き換える': (('open', 'before', lambda index, opens: index * opens + 1), [('write', {'data_hex': b'{}'.hex()})], 'digest'),
    '見る前に権限を外す': (('open', 'before', lambda index, opens: index * opens + 1), [('chmod', {'mode': 0})], 'denied'),
    '開く前に足す': (('open', 'before', lambda index, opens: (index + 1) * opens), [('append', {'data_hex': '20'})], '開く間に変わった'),
    '開く前に差し替える': (('open', 'before', lambda index, opens: (index + 1) * opens), [('rename', {'path': '{spare}', 'to': '{path}'})], '開く間に変わった'),
    '開いた後に足す': (('open', 'after', lambda index, opens: (index + 1) * opens), [('append', {'data_hex': '20'})], '開く間に変わった'),
    '読む前に縮める': (('read', 'before', lambda index, opens: 2 * index + 1), [('truncate', {'len': 10})], '読み取り中に短くなった'),
    '読んだ後に足す': (('read', 'after', lambda index, opens: 2 * index + 1), [('append', {'data_hex': '20'})], '読み取り中に大きくなった'),
    '読んだ後に触る': (('read', 'after', lambda index, opens: 2 * index + 2), [('touch', {'mtime_ns': 10 ** 18})], '読み取り中に変わった'),
    '読む前の SIGINT': (('read', 'before', lambda index, opens: 2 * index + 1), [('sigint', {})], None),
}
STATE_FILE, GUARD_FILE = 'environment.json', 'environment-guard.py'
# コマンドごとの、控えの側の読み取りの順。`component-policy` と `init-sanitize` は、部品・設定・digest の順に、控えとコピーを読む。
READS = {'component-policy': (STATE_FILE, GUARD_FILE) * 3, 'init-sanitize': (STATE_FILE, GUARD_FILE) * 3, 'grants': (STATE_FILE,) + (STATE_FILE, GUARD_FILE) * 2}


def injected_run(checker, bed, folder, command, index, name):
    """1 つの場面。側ごとに、同じパスの控えのフォルダを作り直して流す。戻りは (起動, 旧版, Rust)。"""
    (site, phase, count), actions, _ = INJECTIONS[name]
    path, spare = folder / READS[command][index], folder / 'spare'
    fill = lambda value: value.replace('{path}', str(path)).replace('{spare}', str(spare)) if isinstance(value, str) else value
    at = [{'site': site, 'phase': phase, 'n': count(index, len(path.parts)), 'action': action, 'path': str(path), **{key: fill(value) for key, value in more.items()}} for action, more in actions]
    label = f'{command}/{index + 1} 番目の読み取り({READS[command][index]})/{name}'
    run, = bed_runs(bed, label, state=folder / STATE_FILE, commands=(command,), env={'R4H_CONTRACT_AT': json.dumps(at)})
    sides, trees = [], []
    for side in ('old', 'new'):
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir()
        for target in (folder / STATE_FILE, folder / GUARD_FILE):
            shutil.copyfile(bed.state.parent / target.name, target)
        shutil.copyfile(bed.state.parent / path.name, spare)
        sides.append(checker.launch(side, run, wrap=True))
        trees.append({item.name: (item.lstat().st_mode, os.readlink(item) if item.is_symlink() else item.read_bytes() if item.lstat().st_mode & 0o400 else b'') for item in folder.iterdir()})
    if trees[0] != trees[1]:
        raise Mismatch(f'差し込みの後のフォルダが、旧版と Rust で違う: {run.name}')
    return run, *sides


def judge_interrupt(checker, group, run, old, new):
    """待つ間か読み取りの途中の `SIGINT`。信号で終わること・それまでの出力・最後の行だけを比べる(呼び出しの履歴は比べない)。"""
    parts = []
    for code, out, err in (old, new):
        head, _, _ = err.partition(b'Traceback (most recent call last):\n')
        lines = err.rstrip(b'\n').rsplit(b'\n', 1)
        if code != -signal.SIGINT or lines[-1] != b'KeyboardInterrupt':
            raise Mismatch(f'{group} の {run.name} が、SIGINT で終わっていない: {code} {err[-300:]!r}')
        parts.append((out, head if head != err else b''))
    if parts[0] != parts[1] or MARK.encode() in new[2]:
        raise Mismatch(f'{group} の {run.name} の、SIGINT までの出力が違う: {parts}')
    checker.counts[group] += 1
    checker.kinds[group, run.args[0]]['SIGINT'] += 1


def injected_reason(name, command, index):
    """差し込みの場面の、旧版の失敗の文。"""
    kind, target = INJECTIONS[name][2], READS[command][index]
    if kind == 'digest':
        # `grants` は、設定・部品の順に読む(最初に控えだけを読む)。
        call = (1, 0)[index // 2 - 1] if command == 'grants' else index // 2
        return '環境の控えが保持値と一致しない' if target == STATE_FILE else GUARD_MISMATCH[call]
    if kind == 'gone':
        return f"検査を完了できない(FileNotFoundError: [Errno 2] No such file or directory: '{target}')"
    if kind == 'denied':
        return f"検査を完了できない(PermissionError: [Errno 13] Permission denied: '{target}')"
    return kind


# コピーの SHA-256 が合わないときの文(部品・設定・digest の順)。
GUARD_MISMATCH = ('component の保持 reader が保持値と違う', 'host-settings の reader が保持値と違う', 'component の保持 reader が保持値と違う')


def group_injections(checker, bed):
    items = [(command, index, name) for command in COMMANDS for index in range(len(READS[command])) for name in INJECTIONS
             # `init-sanitize` は `component-policy` と同じ経路を通るので、書き換えと SIGINT だけを見る。
             if command != 'init-sanitize' or name in ('見る前に書き換える', '読む前の SIGINT')]
    with concurrent.futures.ThreadPoolExecutor(SLOTS) as pool:
        found = list(pool.map(lambda item: injected_run(checker, bed, bed.base / f'inject-{item[0]}', *item[1]), enumerate(items)))
    for (command, index, name), (run, old, new) in zip(items, found):
        if INJECTIONS[name][2] is None:
            judge_interrupt(checker, 'G(差し込み)', run, old, new)
            continue
        judge_run(checker, 'G(差し込み)', run, old, new)
        if reason_of(checker, old) != injected_reason(name, command, index):
            raise Mismatch(f'差し込みの場面の、旧版の結果が違う: {run.name}: {reason_of(checker, old)}(期待 {injected_reason(name, command, index)})')
    checker.copies['digest(コマンド)'] += sum(READS[command][index] == GUARD_FILE and index == 5 and name == '見る前に書き換える' for command, index, name in items)


# ---- 書き換えたコピー

def copy_changes(bed):
    """コピーだけの書き換え(`guard_sha256` は元のまま): (名前, 中身, 置き方)。"""
    guard = GUARD.read_bytes()
    pad = lambda size: guard + b'#' * (size - len(guard) - 1) + b'\n'
    yield from (('空', b'', None), ('末尾に改行', guard + b'\n', None), ('末尾を削る', guard[:-1], None), ('1 文字を変える', guard.replace(b'host-settings', b'host-Settings', 1), None), ('別の 4 MiB', b'x' * MAX_TEXT, None), ('4 MiB ちょうど', pad(MAX_TEXT), None),
                ('4 MiB と 1 バイト', pad(MAX_TEXT + 1), None))
    yield from (('無い', None, lambda target: None), ('リンク', None, lambda target: target.symlink_to(bed.guard)), ('切れたリンク', None, lambda target: target.symlink_to('none')), ('FIFO', None, os.mkfifo), ('フォルダ', None, lambda target: target.mkdir()),
                ('権限が無い', None, lambda target: (write(target, guard), target.chmod(0))))


# 前提の外の場面: 名前 → (コピーに足すか替える処理, 旧版で変わるか)。目印は、どれも旧版でだけ作られる。
OUTSIDE_COMMANDS = ('別の値を返すコピー', '例外を出すコピー', '目印のファイルを作るコピー')


def group_copies(checker, bed):
    runs = [run for name, copy, place in copy_changes(bed) for state, sha in [bed.variant(having(), copy, place)] for run in bed_runs(bed, f'コピーだけの書き換え: {name}', state=state, sha=sha)]
    for run, (code, *_) in zip(runs, compare_runs(checker, 'G(コピー)', [bed.base], runs)):
        if code != 20:
            raise Mismatch(f'書き換えたコピーを、旧版が拒まない: {run.name}')
        checker.copies['設定(コマンド)' if run.args[0] == 'grants' else '部品(コマンド)'] += 1
    names = json.loads(checker.launch('old', bed_runs(bed, '元', commands=COMMANDS[1:2])[0])[1])['public_names']
    raw = init_stream(names)
    normal = [checker.launch('old', run) for run in bed_runs(bed, '元', raw=raw)]
    if [code for code, *_ in normal] != [0, 0, 0]:
        raise Mismatch('前提の外の場面の、元の控えが通らない')
    guard, mark = GUARD.read_bytes(), bed.base / 'mark'
    note = f"open({str(mark)!r}, 'a').write('ran' + chr(10))\n"
    # 設定だけは元の値を返す(ほかの値では、`grants` が部品を見る前に止まる)。部品は利用者の skill を隠し、digest は別の値を返す。
    values = {'read_host_settings': 'settings(state, expected)', 'read_components': "[item for item in components(state, expected) if item['kind'] != 'personal-skill']", 'component_policy_digest': repr(HEX_B)}
    table = lambda line: b'\nsettings, components = read_host_settings, read_components\n' + ''.join(f'def {name}(state, expected):\n    {note}    {line(value)}\n' for name, value in values.items()).encode()
    copies = {'別の値を返すコピー': guard + table(lambda value: f'return {value}'), '例外を出すコピー': guard + table(lambda value: f'raise ValueError({MARK!r})'), '目印のファイルを作るコピー': guard + note.encode()}
    refused = {'grants': 'host-settings の reader を検査できない', 'component-policy': 'component の保持 reader を検査できない', 'init-sanitize': 'component の保持 reader を検査できない'}
    for name in OUTSIDE_COMMANDS:
        copy = copies[name]
        state, sha = bed.variant(having(guard_sha256=hex_of(copy)), copy)
        for run, wanted in zip(bed_runs(bed, name, state=state, sha=sha, raw=raw), normal):
            if not checker.outside_files(run.args[2], run.args[4]):
                raise Mismatch(f'前提の外の場面が、前提の外と判定されない: {run.name}')
            new = checker.launch('new', run)
            if new != wanted or mark.exists():
                raise Mismatch(f'書き換えたコピーで、Rust の結果が元の控えと違うか、コピーを実行した: {run.name}: {str(new)[:600]}')
            old = checker.launch('old', run)
            ran = mark.exists()
            mark.unlink(missing_ok=True)
            good = {'別の値を返すコピー': old != wanted and (old[0] == 0 or run.args[0] == 'init-sanitize') and (run.args[0] != 'component-policy' or json.loads(old[1])['component_sha256'] == HEX_B),
                    '例外を出すコピー': old == (20, b'', f'{PREFIX}{refused[run.args[0]]}\n'.encode()), '目印のファイルを作るコピー': old == wanted}[name]
            if not ran or not good:
                raise Mismatch(f'書き換えたコピーでの、旧版の結果か目印が違う: {run.name}: 目印 {ran}・{str(old)[:600]}')
            checker.excluded[f'{name}(コマンド)'] += 1


# ---- 標準入力

def stream_texts(names):
    """標準入力の中身: 名前 → (バイト列, 旧版が通すか)。"""
    good = json.loads(init_stream(names))
    text_of = lambda value: json.dumps(value).encode()
    spaced = lambda size: init_stream(names) + b' ' * (size - len(init_stream(names)))
    yield from (('空', b'', False), ('空白だけ', b' \n', False), ('正しい', text_of(good), True), ('4 MiB ちょうど', spaced(MAX_TEXT), True), ('4 MiB と 1 バイト', spaced(MAX_TEXT + 1), False), ('大きい', spaced(MAX_TEXT + 100000), False),
                ('不正な UTF-8', text_of(good)[:-1] + b'\xff]', False), ('切れた UTF-8', text_of(good) + b'\xe3\x81', False), ('BOM', b'\xef\xbb\xbf' + text_of(good), True), ('UTF-16', text_of(good).decode().encode('utf-16'), True),
                ('重複した名前', text_of(good).replace(b'"type": "system"', b'"type": "system", "type": "system"', 1), False), ('NUL', b'\x00' * 8, False), ('途中で切れた', text_of(good)[:-1], False), ('後ろに余り', text_of(good) + b' 1', False), ('対応表', text_of(good[0]), False), ('null', b'null', False),
                ('数', b'1' * 5000, False), ('init の後に別の行', text_of([*good[:1], {'type': 'assistant', 'x': MARK}, *good[1:]]), True), ('結果が先', text_of(good[::-1]), True), ('結果が 2 つ', text_of([*good, good[1]]), False), ('誤りの結果', init_stream(names, result='autherr'), True),
                ('名前の順が違う', init_stream(names[::-1]), True), ('知らない名前', init_stream([*names, MARK]), False), ('名前が足りない', init_stream(names[1:]), False), ('名前が数', init_stream([1]), False), ('名前が無い', text_of([{**good[0], 'skills': None}, good[1]]), False))


def held_pipe(checker, side, run, data, interrupt):
    """`data` だけを書いたパイプを開いたまま渡す。`interrupt` なら、読み終えて待つところへ `SIGINT` を送る。戻りは (結果, 読み残し)。"""
    reader, writer = os.pipe()
    left = lambda: struct.unpack('i', fcntl.ioctl(reader, termios.FIONREAD, b'\0' * 4))[0]
    try:
        os.write(writer, data)
        with checker.slot(), subprocess.Popen([*checker.command(side), *run.args], cwd=checker.work, env=run.env, stdin=reader, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True) as process:
            try:
                limit = time.monotonic() + 60
                while interrupt and left() and process.poll() is None and time.monotonic() < limit:
                    time.sleep(0.005)
                if interrupt:
                    time.sleep(0.02)
                    process.send_signal(signal.SIGINT)
                out, err = process.communicate(timeout=60)
            except BaseException:
                process.kill()
                raise
        return (process.returncode, out, err), left()
    finally:
        os.close(reader)
        os.close(writer)


FORMS = ('wait-empty', 'wait-part', 'write-only', 'path:/dev/null', 'pipe:0:1', 'pipe:10:3', f'pipe:{MAX_TEXT + 1}:65536')


def group_stdin(checker, bed, stopped):
    """`init-sanitize` の標準入力。`stopped` は、方針の計算で止まる控え。"""
    policy, = bed_runs(bed, '元', commands=COMMANDS[1:2])
    names = json.loads(checker.launch('old', policy)[1])['public_names']
    init = lambda name, target=bed, **values: bed_runs(target, name, commands=COMMANDS[2:], **values)[0]
    texts = list(stream_texts(names))
    runs = [init(f'標準入力: {name}', raw=raw) for name, raw, _ in texts]
    for index, (name, raw, _) in enumerate(texts):
        write(bed.base / f'stdin/{index}', raw)
    runs += [init(f'標準入力のファイル: {name}', form=f'path:{bed.base}/stdin/{index}') for index, (name, _, _) in enumerate(texts) if name in ('正しい', '4 MiB ちょうど', '4 MiB と 1 バイト')]
    runs += [init(f'標準入力の形: {form}', form=form) for form in FORMS]
    olds = compare_runs(checker, 'G(標準入力)', [bed.base, stopped.base], runs)
    wrong = [name for (name, _, passes), (code, *_) in zip(texts, olds) if (code == 0) != passes]
    if wrong:
        raise Mismatch(f'標準入力の場面の、旧版の結果が違う: {wrong}')
    # フォルダの fd 0。どちらも起動の段階で止まる。`Current thread` の値だけは、形を確かめて伏せる(2026-11-11 17:45 の決定)。
    judge_directory(checker, *(checker.launch(side, init('フォルダの fd 0', form='path:/')) for side in ('old', 'new')))
    # 方針の計算で止まるときは、標準入力を読まない。
    run = init('方針で止まる', stopped)
    sides = [held_pipe(checker, side, run, b'x' * 100, False) for side in ('old', 'new')]
    if [left for _, left in sides] != [100, 100]:
        raise Mismatch(f'方針の計算で止まるのに、標準入力を読んだ: {sides}')
    judge_run(checker, 'G(標準入力)', run, *(outcome for outcome, _ in sides))
    if sides[0][0][0] != 20:
        raise Mismatch(f'方針の計算で止まらない: {sides[0]}')
    # 待つ間の SIGINT。
    run = init('待つ間の SIGINT')
    judge_interrupt(checker, 'G(標準入力)', run, *(held_pipe(checker, side, run, b'xxxxx', True)[0] for side in ('old', 'new')))
    # 閉じた fd 0(差を認めた場面)。旧版は `sys.stdin` が無いので `AttributeError`、Rust は `/dev/null` を渡した旧版と同じ。
    run, null = init('閉じた fd 0', form='close'), init('/dev/null', form='path:/dev/null')
    judge_closed(checker, checker.launch('old', run), checker.launch('new', run), checker.launch('old', null))
    # 方針で止まるときと、標準入力を読まない 2 つのコマンドでは、閉じた fd 0 でも同じ。
    compare_runs(checker, 'G(標準入力)', [bed.base, stopped.base], [init('閉じた fd 0 と、方針で止まる控え', stopped, form='close'), *(run for run in bed_runs(bed, '閉じた fd 0', form='close', commands=COMMANDS[:2]))])


CLOSED_OLD = (20, b'', f"{PREFIX}検査を完了できない(AttributeError: 'NoneType' object has no attribute 'buffer')\n".encode())


def judge_directory(checker, old, new):
    sides = [(code, out, re.subn(rb'\nCurrent thread 0x[0-9a-f]{16} ', b'\nCurrent thread ', err)) for code, out, err in (old, new)]
    if sides[0] != sides[1] or sides[0][0] != 1 or sides[0][2][1] != 1:
        raise Mismatch(f'フォルダの fd 0 の結果が違う: 旧版 {old}・Rust {new}')
    checker.counts['G(標準入力)'] += 1


def judge_closed(checker, old, new, null):
    if old != CLOSED_OLD:
        raise Mismatch(f'閉じた fd 0 の、旧版の結果が、固定の期待と違う: {old}')
    if new != null or null[0] != 20 or new == old:
        raise Mismatch(f'閉じた fd 0 の、Rust の結果が、固定の期待と違う: {new}(期待 {null})')
    checker.approved['閉じた fd 0'] += 1


# ---- PyYAML が無い旧版

# frontmatter の行: 名前 → (行, PyYAML との照らし合わせが止めるか)。止める入力は、`grants` で差が出る場面の固定の一覧でもある。
YAML_SCENES = {
    '同じに読める': ('allowed-tools: Read(docs/**)', False),
    '列': ('allowed-tools:\n  - Read(docs/**)', False),
    '許可リストより広い': ('allowed-tools: Bash(rm *)', False),
    '許可の欄が無く、YAML として読めない': ('description: a: b', False),
    'エスケープした鍵': ('"allowed\\u002dtools": Bash(rm *)', False),
    'YAML として読めない': ('allowed-tools: Read(docs/**)\ndescription: a: b', True),
    'タグ': ('allowed-tools: Read(docs/**)\nx: !!python/none', True),
    'アンカーと別名': ('allowed-tools: Read(docs/**)\nx: &a y\nz: *a', True),
    '大きすぎる frontmatter': ('allowed-tools: Read(docs/**)\nx: ' + 'y' * 70000, False),
}
CROSS_REFUSAL = 'kind=personal-skill: allowed-tools を解釈できない\n'


def group_no_yaml(checker):
    """PyYAML が無い旧版(`-S` で起動)と Rust。差は、`yaml=` の値と、照らし合わせが止める入力の 2 つだけを認める。"""
    def scene(item):
        index, (name, (lines, _)) = item
        bed = Bed(checker, f'yaml-{index}', files({'config/skills/one/SKILL.md': f'---\nname: one\n{lines}\n---\nbody\n'}), bare=True)
        return [(run, checker.launch('old', run), checker.launch('new', run), checker.launch('old', run, flags=('-I', '-B', '-S'))) for run in bed_runs(bed, f'PyYAML: {name}', allow=SCOPED)]
    with concurrent.futures.ThreadPoolExecutor(SLOTS) as pool:
        for (name, (_, crossed)), found in zip(YAML_SCENES.items(), pool.map(scene, enumerate(YAML_SCENES.items()))):
            for run, old, new, without in found:
                judge_run(checker, 'G(PyYAML)', run, old, new)
                judge_no_yaml(checker, run, new, without, crossed)


def judge_no_yaml(checker, run, new, without, crossed):
    """PyYAML が無い旧版 `without` との差を、固定の一覧の種類に当てはめる。逆向きの差と、一覧に無い差は失敗にする。"""
    checker.counts['G(PyYAML なし)'] += 1
    grants = run.args[0] == 'grants'
    if new[0] == 0 and without[0] != 0:
        raise Mismatch(f'逆向きの差(PyYAML が無い旧版だけが止める): {run.name}: {without}')
    if new == without:
        kind = None
    elif grants and new[0] == without[0] == 0 and new[2] == without[2] and new[1].endswith(b' yaml=on\n') and new[1].replace(b' yaml=on', b' yaml=off') == without[1]:
        kind = '`yaml=on` と `yaml=off`'
    elif grants and crossed and (new[0], without[0]) == (20, 0) and new[2].decode().endswith(CROSS_REFUSAL):
        kind = '照らし合わせが止める入力'
    else:
        raise Mismatch(f'PyYAML が無い旧版との、認めていない差: {run.name}\nRust {new}\n旧版 {without}')
    if (kind == '照らし合わせが止める入力') != (crossed and grants):
        raise Mismatch(f'PyYAML が無い旧版との差が、固定の一覧と違う: {run.name}: {kind}')
    if kind:
        checker.approved[f'PyYAML が無い旧版: {kind}'] += 1


# ---- 秘匿・UTF-8 でない名前・入れ子の深さ

SECRETS = {
    '規則': (files({'config/skills/w/SKILL.md': skill_text('w', f'allowed-tools: Bash({MARK} *)')}), {}),
    '読めない規則': (files({'config/skills/w/SKILL.md': skill_text('w', f'allowed-tools: "{MARK}')}), {}),
    '欄の値': (files({'config/skills/w/SKILL.md': skill_text('w', f'hooks: {MARK}')}), {}),
    'agent の skill': (files({'config/agents/w.md': f'---\nname: w\nskills: [{MARK}]\n---\n'}), {}),
    '設定の規則': (files({'config/settings.json': json.dumps({'permissions': {'allow': [f'Read({MARK}']}})}), {}),
    '設定の名前と値': (files({'config/settings.json': json.dumps({MARK: MARK, 'skillOverrides': {MARK: MARK}})}), {}),
    '壊れた設定': (files({'config/settings.json': f'{{"{MARK}": 1, "{MARK}": 2}}'}), {}),
    'CLI の規則': (None, {'allow': (f'Read({MARK}',)}),
    'CLI の広い規則': (None, {'allow': (f'Bash({MARK} *)', 'Write')}),
    'パス': (files({f'config/skills/{MARK}/SKILL.md': skill_text('w', 'hooks: x')}), {}),
    'command のパス': (files({f'config/commands/{MARK}/x.md': '---\nallowed-tools: Bash(rm *)\n---\n'}), {'shown': True}),
    'マニフェストの値': (files({f'active/{PLUGIN_JSON}': json.dumps({'name': 'p', 'hooks': f'./{MARK}.json', 'mcpServers': MARK})}, [{'id': 'p', 'installPath': 'active'}]), {}),
    '壊れたマニフェスト': (files({f'active/{PLUGIN_JSON}': f'{{"name": "{MARK}"'}, [{'id': 'p', 'installPath': 'active'}]), {}),
    '印の名前の skill': (files({f'config/skills/{MARK}/SKILL.md': skill_text(MARK, 'x: y')}), {'shown': True}),
}
# APFS で作れない名前(UTF-8 でないバイト)。Mac(と模擬)では、作れないことを確かめて「未実施」に数える。
ODD_NAMES = {'UTF-8 でない skill の名前': b'skills/caf\xff/SKILL.md', 'UTF-8 でない command の名前': b'commands/\xff.md'}


def odd_name(path, raw):
    """UTF-8 でない名前のファイルを作る。作れなければ False。"""
    if SIMULATE_MAC:
        return False
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as stream:
            stream.write(raw)
    except OSError as error:
        if error.errno == errno.EILSEQ and MAC:
            return False
        raise
    return True


def group_secrets(checker):
    def scene(item):
        index, (name, (prepare, options)) = item
        bed = Bed(checker, f'secret-{index}', prepare, bare=True)
        return [(run, checker.launch('old', run), checker.launch('new', run)) for run in bed_runs(bed, f'秘匿: {name}', **options)]

    def odd(item):
        index, (name, path) = item
        made = []
        bed = Bed(checker, f'odd-{index}', lambda bed: made.append(odd_name(os.path.join(os.fsencode(bed.config), path), b'---\nname: x\n---\n')), bare=True)
        return [(run, checker.launch('old', run), checker.launch('new', run)) for run in bed_runs(bed, name)] if made[0] else None
    with concurrent.futures.ThreadPoolExecutor(SLOTS) as pool:
        secrets = pool.map(scene, enumerate(SECRETS.items()))
        odds = pool.map(odd, enumerate(ODD_NAMES.items()))
        for found in secrets:
            for item in found:
                judge_run(checker, 'G(秘匿)', *item)
        for name, found in zip(ODD_NAMES, odds):
            if found is None:
                checker.not_run.append(name)
            for item in found or ():
                judge_run(checker, 'G(名前)', *item)


def group_cli_depth(checker, bed):
    """コマンドの全体での、入れ子の深さの境目。標準入力の値と、控えの JSON の余分な項目。旧版は、全部を素の起動で動かす(`fresh`)。"""
    policy, = bed_runs(bed, '元', commands=COMMANDS[1:2], fresh=True)
    names = json.loads(checker.launch('old', policy)[1])['public_names']
    init, last = json.loads(init_stream(names))

    def stdin(shape, count):
        raw = json.dumps([{**init, 'z': 'DEEP'}, last]).replace('"DEEP"', driver.nested_json(shape, count, '0')).encode()
        return bed_runs(bed, f'深さ: 標準入力/{shape}/{count}', commands=COMMANDS[2:], raw=raw, fresh=True)[0]

    def state(command, shape, count):
        row = bed.deep_state('load_state', shape, count, 3)['args']
        return bed_runs(bed, f'深さ: 控え/{command}/{shape}/{count}', raw=init_stream(names), state=driver.value_in(row['state']), sha=driver.value_in(row['expected']), commands=(command,), fresh=True)[0]
    scenes = [functools.partial(stdin, shape) for shape in ('list', 'mixed')] + [functools.partial(state, command, 'list') for command in COMMANDS]

    def edge(make):
        low, high = 900, 1000
        if checker.launch('old', make(low))[0] != 0 or checker.launch('old', make(high))[0] != 20:
            raise Mismatch(f'深さの範囲の両端が、通る側と失敗の側でない: {make(low).name}')
        while high - low > 1:
            middle = (low + high) // 2
            low, high = (middle, high) if checker.launch('old', make(middle))[0] == 0 else (low, middle)
        return low
    with concurrent.futures.ThreadPoolExecutor(SLOTS) as pool:
        edges = list(pool.map(edge, scenes))
    runs = [make(count) for make, low in zip(scenes, edges) for count in range(low - 1, low + AHEAD + 1)]
    compare_runs(checker, 'G(深さ)', [bed.base], runs)


# ---- 子の git

LOCALES = {'空': '', 'C': 'C', 'en_US.UTF-8': 'en_US.UTF-8'}
# 偽の `git`。引数・環境・標準入力を書き残してから、`{then}` をする。
FAKE_GIT = '''#!/bin/sh
{{ printf 'arg:%s\\n' "$@"; env | LC_ALL=C sort; }} >> "$R4H3_LOG"
cat > "$R4H3_LOG.in"
cat "$R4H3_LOG.in" >> "$R4H3_LOG"
{then}
'''
GIT_FAILURES = {'終了 1': f'echo {MARK} >&2; exit 1', '終了 128': 'exit 128', '読めない出力': 'printf abc', '空の出力': 'exit 0', '信号で終わる': 'kill -9 $$', '改行の無い名前': "printf 'include.path\\0'"}


def group_git(checker, bed):
    real = shutil.which('git')
    base_path = bed.env['PATH']
    installed = locale_installed('en_US.UTF-8')
    if not installed:
        raise Mismatch('地域設定 en_US.UTF-8 が無いので、子の git の場面を流せない')

    def fake(name, then):
        folder = bed.base / f'git-{name}'
        write(folder / 'git', FAKE_GIT.format(then=then))
        (folder / 'git').chmod(0o755)
        return f'{folder}{os.pathsep}{base_path}'
    passing = fake('pass', f'exec {shlex.quote(real)} "$@" < "$R4H3_LOG.in"')
    failing = {name: fake(f'fail-{index}', then) for index, (name, then) in enumerate(GIT_FAILURES.items())}
    broken = bed.base / 'git-broken'
    write(broken / 'git', 'x')
    logs = checker.work / 'git-logs'
    logs.mkdir()

    def env(locale, path):
        clean = {name: value for name, value in bed.env.items() if name not in ('LC_ALL', 'LANG', 'LC_CTYPE')}
        return {**clean, 'PATH': path, **({'LC_ALL': LOCALES[locale]} if locale else {})}

    def one(item):
        number, (name, values) = item
        rows = []
        for run in bed_runs(bed, f'git: {name}', raw=b'[]'):
            sides, seen = [], []
            for side in ('old', 'new'):
                log = logs / str(number)
                log.unlink(missing_ok=True)
                sides.append(checker.launch(side, run._replace(env={**values, 'R4H3_LOG': str(log)})))
                # Mac の Python が子の環境に足す変数は比べない(2026-11-12 02:41 の決定)。
                seen.append([line for line in log.read_bytes().split(b'\n') if not line.startswith(b'__CF_USER_TEXT_ENCODING=')] if log.exists() else [])
            rows.append((run, *sides, *seen))
        return rows
    scenes = {f'{locale}/そのまま': env(locale, base_path) for locale in LOCALES}
    scenes.update({f'{locale}/子の引数と環境': env(locale, passing) for locale in LOCALES})
    scenes['LC_ALL が無い/子の引数と環境'] = env(None, passing)
    scenes['LC_ALL が無く LANG が C/子の引数と環境'] = {**env(None, passing), 'LANG': 'C'}
    scenes.update({f'失敗: {name}': env('en_US.UTF-8', path) for name, path in failing.items()})
    scenes.update({'git が無い': env('C', str(bed.base / 'none')), 'PATH が空': env('C', ''), '実行できない git': env('C', f'{broken}{os.pathsep}{bed.base}/none')})
    before = tree_marks(bed.base)
    with concurrent.futures.ThreadPoolExecutor(SLOTS) as pool:
        found = list(pool.map(one, enumerate(scenes.items())))
    if tree_marks(bed.base) != before:
        raise Mismatch('子の git の場面が、フォルダを変えた')
    for name, rows in zip(scenes, found):
        for run, old, new, old_seen, new_seen in rows:
            judge_run(checker, 'G(git)', run, old, new)
            if old_seen != new_seen:
                raise Mismatch(f'子の git の引数か環境か標準入力が違う: {run.name}: 旧版だけ {[line for line in old_seen if line not in new_seen][:5]}・Rust だけ {[line for line in new_seen if line not in old_seen][:5]}')
            if ('子の引数' in name or '失敗' in name) and not any(line.startswith(b'arg:') for line in old_seen):
                raise Mismatch(f'偽の git が動いていない: {run.name}')
            checker.kinds['G(git の記録)', run.args[0]][f'git の起動 {sum(line == b"arg:config" for line in old_seen)} 回'] += 1
            if (old[0] == 0) != ('そのまま' in name or '子の引数' in name) and run.args[0] != 'init-sanitize':
                raise Mismatch(f'子の git の場面の、旧版の結果が違う: {run.name}: {old}')


def locale_installed(name):
    found = run_command([sys.executable, '-I', '-c', 'import locale, sys; locale.setlocale(locale.LC_CTYPE, sys.argv[1])', name], cwd='/', env={'PATH': '/usr/bin:/bin'}, timeout=60)
    return found.returncode == 0 and not found.timed_out


# ---------------------------------------------------------------- 比較器自身の検査: 旧版の 1 か所を変えた写し

# 旧版の `main` と標準入力の読みの、コマンドの全体でだけ見える所: (元の文, 替えた文)。
MAIN_MUTANTS = (
    ("print(json.dumps(component_policy_output(component_policy(a.state, a.expect_sha256, a.allowed_tools)),\n                             ensure_ascii=True, sort_keys=True))", "print(json.dumps(component_policy_output(component_policy(a.state, a.expect_sha256, a.allowed_tools)),\n                             ensure_ascii=True))"),
    ("print(json.dumps(component_policy_output(component_policy(a.state, a.expect_sha256, a.allowed_tools)),", "print(json.dumps(component_policy_output(component_policy(a.state, a.expect_sha256, [])),"),
    ("print(f\"files={files} yaml=", "print(f\"files={files + 1} yaml="),
    ("'on' if yaml_loader() else 'off'", "'off' if yaml_loader() else 'on'"),
    ("print(json.dumps(sanitize_supervisor(read_bounded_stdin(), policy['namespace']['public_names']),\n                             ensure_ascii=True, sort_keys=True))", "print(json.dumps(sanitize_supervisor(read_bounded_stdin(), policy['namespace']['public_names']),\n                             ensure_ascii=True, indent=1))"),
    ("a.user_settings, a.allowed_tools, a.classifier)", "a.user_settings, [], a.classifier)"),
    ("one_line(exc, 200)", "one_line(exc, 20)"),
    ("sys.stdin.buffer.read(limit + 1)", "sys.stdin.buffer.read(limit)"),
)


# 壊した旧版に流す、種から作る入力の、関数ごとの件数。
MUTANT_ROWS = 300


def group_mutants(checker, choice):
    """旧版の写しの 1 か所を変えた物を、Rust の結果と照らす。1 つでも見つからなければ失敗。戻りは、写しと、違いが出た関数の列。"""
    book = json.loads(CASES_JSON.read_text(encoding='utf-8'))['mutants']
    chosen = [row for row in book if choice == 'all' or row['always']]
    source = checker.legacy.read_text(encoding='utf-8')
    spans = {node.name: sum(map(len, source.splitlines(True)[:node.lineno - 1])) for node in ast.parse(source).body if isinstance(node, ast.FunctionDef)}
    bed = Bed(checker, 'mutant', allowed_settings([('skills/w/SKILL.md', front('allowed-tools: Bash(rm *)')), ('skills/checkup/SKILL.md', front())]))
    others = [Bed(checker, f'mutant-{index}', prepare) for index, prepare in enumerate((allowed_settings(disableBundledSkills=False), allowed_settings([('agents/q.md', front('skills: [zz]'))]), allowed_settings([('skills/w/SKILL.md', front('name: doctor'))], skillOverrides={'doctor': 'off', 's': 'off'}),
                                                                                       allowed_settings(permissions={'allow': ['Read']}), allowed_settings([('skills/w/SKILL.md', front('hooks: x'))]), allowed_settings([('skills/w/SKILL.md', front('name: doctor')), ('skills/v/SKILL.md', front('name: checkup'))])))]
    small = lambda row: len(row['args'].get('raw', '')) < 300000
    rows = [row for row in (*manifest_rows(), *mcp_rows(), *market_rows(), *exemption_rows(), *policy_rows(driver.load_legacy(LEGACY)), *sanitize_rows(), *reference_rows(), *name_rows(), *json_rows(), *field_rows(), *security_rows(), *component_rows()) if small(row) and 'deep' not in row['args'] and not row['op'].startswith('scan')]
    wanted = {op for row in chosen for op in row['ops']}
    for maker in MAKERS:
        rng = random.Random(f'{SEED}{maker.__name__}')
        if maker(random.Random(0))['op'] in wanted:
            rows += [maker(rng) for _ in range(MUTANT_ROWS)]
    rows += [row for row in body_rows(bed)] + [row for bed in others for row in policy_rows_of(bed)]
    rows += [row for bed in (bed, *others) for row in bed.rows()] + [row for row in premise_rows(bed) if not isinstance(driver.value_in(row['args']['state']), str) or not large(driver.value_in(row['args']['state']))]
    rows += [*reason_rows(bed), *shape_rows(bed)]
    # 組 F の行は、旧版と Rust で呼ぶ関数が違う(`legacy`)。
    rows = [row for row in rows if row.get('legacy', row)['op'] in wanted]
    rows, new = checker.spread(rows, bed.env, sides=(checker.new_side,))
    ready = [{'id': row['id'], 'op': row.get('legacy', row)['op'], 'args': row.get('legacy', row)['args'], 'new': {name: reply[name] for name in ('ok', 'error') if name in reply}} for row, reply in zip(rows, new)]
    lines = [(row['op'], f'{row["op"]}\t{json.dumps(row, separators=(",", ":"))}\n') for row in ready]
    # 同じ関数を見る写しをまとめて、その関数の行だけを渡す。
    chosen.sort(key=lambda row: row['ops'])
    parts = [chosen[len(chosen) * index // SLOTS:len(chosen) * (index + 1) // SLOTS] for index in range(SLOTS)]

    def one(mine):
        ops = sorted({op for row in mine for op in row['ops']})
        asked = [[spans[row['function']], row['old'], row['new'], row['ops']] for row in mine]
        data = ''.join([json.dumps(asked) + '\n', *(line for op, line in lines if op in ops)]).encode()
        *found, wrong = map(json.loads, checker.child([sys.executable, '-I', '-B', str(DRIVER), 'mutants', str(checker.legacy)], bed.env, data).splitlines())
        if wrong:
            raise Mismatch(f'比較器自身の検査: 変えない旧版でも、違いが見つかった: {show(ready[wrong[0]])}')
        return list(zip(mine, found))
    with concurrent.futures.ThreadPoolExecutor(SLOTS) as pool:
        mains = pool.submit(main_mutants, checker, source, bed)
        found = [item for rows in pool.map(one, parts) for item in rows]
        count = mains.result()
    missed = [f'{row["function"]}: {row["old"][:60]}' for row, at in found if at is None]
    if missed or len(found) != len(chosen):
        raise Mismatch(f'比較器自身の検査: 旧版を 1 か所変えた写しの違いを見つけられない: {missed}')
    checker.mutants = (len(found) + count, len(book) + count)
    return [(row, ready[at]['op']) for row, at in found]


def large(path):
    path = Path(path)
    try:
        return path.is_file() and path.stat().st_size > MIB
    except (OSError, ValueError):
        return False


def policy_rows_of(bed):
    state, expected, user = value_out(str(bed.state)), value_out(bed.sha), value_out(str(bed.user))
    yield case('component_policy', state=state, expected=expected, allowed_tools=[], depth=3)
    yield case('grants', state=state, expected=expected, user_settings=user, allowed_tools=[], classifier=False, depth=3)


def main_mutants(checker, source, bed):
    """`main` の中を変えた写しを、3 コマンドの全体で見つける。"""
    runs = bed_runs(bed, '壊した旧版')
    names = json.loads(checker.launch('old', runs[1])[1])['public_names']
    runs += bed_runs(bed, '壊した旧版', allow=('Bash(rm *)',), raw=init_stream(names))
    runs += bed_runs(bed, '壊した旧版', state=bed.base / ('長' * 80) / 'x', commands=COMMANDS[:1]) + bed_runs(bed, '壊した旧版', commands=COMMANDS[2:], raw=init_stream(names).ljust(MAX_TEXT + 1))

    def found(item):
        index, (old, changed) = item
        if source.count(old) != 1:
            raise Mismatch(f'比較器自身の検査: 旧版に、変える文が 1 つだけ無い: {old[:60]}')
        path = checker.work / f'mutant-{index}/host-check.py'
        write(path, source.replace(old, changed))
        return any(checker.launch('old', run, legacy=path) != wanted for run, wanted in zip(runs, new))
    with concurrent.futures.ThreadPoolExecutor(SLOTS) as pool:
        plain, new = (list(pool.map(functools.partial(checker.launch, side), runs)) for side in ('old', 'new'))
        if plain != new:
            raise Mismatch('比較器自身の検査: 変えない旧版で、違いが見つかった')
        for (_, changed), seen in zip(MAIN_MUTANTS, pool.map(found, enumerate(MAIN_MUTANTS))):
            if not seen:
                raise Mismatch(f'比較器自身の検査: `main` を変えた写しの違いを見つけられない: {changed[-60:]}')
    return len(MAIN_MUTANTS)


# ---------------------------------------------------------------- 全体

# 組ごとの件数(組 C は `--scale` に比べて増える)。組 D と「深さ」は、旧版で測った境目で決まる。
EXPECTED_COUNTS = {
    'A': 224, 'B': 30104, 'D': 3336, 'E': 1581, 'F(対応表)': 156, 'F(戻りの形)': 238,
    'G(旧テスト)': 529, 'G(loop)': 411, 'G(控えで止まる)': 11, 'G(変化)': 150, 'G(差し込み)': 133, 'G(コピー)': 39,
    'G(標準入力)': 42, 'G(git)': 51, 'G(PyYAML)': 27, 'G(PyYAML なし)': 27, 'G(秘匿)': 42, 'G(名前)': 6, 'G(深さ)': 50,
}
# Mac で違う件数。UTF-8 でない名前を作れないので、その場面を流せない(実機と模擬で同じ)。
EXPECTED_COUNTS_MAC = {'G(名前)': 0}
# 差を認めた場面(ここに無い差と、逆向きの差は、見つけた所で失敗にする)。
APPROVED_CASES = {'閉じた fd 0': 1, 'PyYAML が無い旧版: `yaml=on` と `yaml=off`': 3, 'PyYAML が無い旧版: 照らし合わせが止める入力': 3}
# コピーだけの書き換え: 呼び出しごとの件数。
COPY_CASES = {'digest(関数)': 13, 'digest(コマンド)': 2, '設定(関数)': 13, '設定(コマンド)': 13, '部品(関数)': 13, '部品(コマンド)': 26}
OLD_TEST_SCENES = 57
MUTANTS = {'always': 59, 'all': 187}


def check_counts(checker, scale, mutants='always'):
    expected = {**EXPECTED_COUNTS, **(EXPECTED_COUNTS_MAC if MAC else {}), 'C': len(MAKERS) * BLOCK * BLOCKS * scale}
    expected = {name: count for name, count in expected.items() if count}
    if dict(checker.counts) != expected:
        raise Mismatch(f'組ごとの件数が、固定した値と違う: {dict(sorted(checker.counts.items()))}(期待 {expected})')
    if checker.excluded != EXCLUDED_CASES:
        raise Mismatch(f'比較の前提の外の件数が違う: {dict(checker.excluded)}(期待 {EXCLUDED_CASES})')
    if checker.approved != APPROVED_CASES:
        raise Mismatch(f'差を認めた場面の件数が違う: {dict(checker.approved)}(期待 {APPROVED_CASES})')
    if checker.not_run != (list(ODD_NAMES) if MAC else []):
        raise Mismatch(f'作れない名前の場面が違う: {checker.not_run}')
    if checker.copies != COPY_CASES:
        raise Mismatch(f'コピーだけの書き換えの件数が違う: {dict(checker.copies)}(期待 {COPY_CASES})')
    if checker.scenes != OLD_TEST_SCENES or checker.mutants != (MUTANTS[mutants], MUTANTS['all']):
        raise Mismatch(f'旧テストの場面か、壊した旧版の数が違う: {checker.scenes}・{checker.mutants}(期待 {OLD_TEST_SCENES}・{MUTANTS})')


def group_middle(checker):
    bed = Bed(checker, 'bed')
    group_injections(checker, bed)
    group_copies(checker, bed)
    group_stdin(checker, bed, Bed(checker, 'stopped', allowed_settings(disableBundledSkills=False)))


def group_surroundings(checker):
    bed = Bed(checker, 'bed')
    group_git(checker, bed)
    group_no_yaml(checker)
    group_secrets(checker)


def groups(options):
    """組の名前 → 流す関数。どれも別のプロセスで、自分の一時フォルダだけを使う。重い順。"""
    found = {
        'C': lambda checker: group_c(checker, options.seed, options.scale),
        'D': lambda checker: group_d(checker, Bed(checker, 'bed')),
        'B': lambda checker: group_b(checker, driver.load_legacy(LEGACY)),
        'E': lambda checker: group_e(checker, Bed(checker, 'bed')),
        'G(旧テスト)': group_old_tests,
        'G(loop)': group_loop,
        'G(途中の変更・コピー・標準入力)': group_middle,
        'G(git・PyYAML・秘匿)': group_surroundings,
        'G(深さ)': lambda checker: group_cli_depth(checker, Bed(checker, 'bed')),
        '壊した旧版': lambda checker: group_mutants(checker, options.mutants),
        'F': lambda checker: group_f(checker, Bed(checker, 'bed')),
        'A': group_a,
    }
    if not options.no_selftest:
        found['比較器自身の検査'] = run_self_checks
    if options.only:
        found = {name: group for name, group in found.items() if name in options.only}
    return found


def run_self_checks(checker):
    module = load_module(HERE / 'test_r4h3.py', 'r4h3_comparator_tests')
    module.subject, module.FIXTURE, module.WORK = sys.modules[__name__], checker.fixture, checker.work
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromModule(module).run(result)
    if not result.wasSuccessful() or result.testsRun == 0 or result.skipped:
        raise Mismatch(f'比較器自身の検査が通らない(件数 {result.testsRun}): {[text for _, text in (*result.errors, *result.failures, *result.skipped)][:3]}')
    checker.tested = result.testsRun


def run_group(name, group, checker, send):
    """分けたプロセスの中で、組を 1 つ流し、件数と出力と時間を親へ送る。"""
    before, lines = time.monotonic(), []
    globals()['print'] = lambda *items: lines.append(' '.join(map(str, items)))
    error = None
    try:
        group(checker)
    except (Mismatch, ValueError) as failure:
        error = str(failure)
    except Exception:
        error = traceback.format_exc()
    close_servers(checker)
    checker.slots = checker.stop = None
    used = [round(sum(resource.getrusage(who)[:2])) for who in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN)]
    send.send((checker, lines, error, time.monotonic() - before, used))
    send.close()


def run_groups(total, found, work, slots, stop):
    """全部の組を同時に流す。子の数は、`slots` で抑える。1 つが失敗したら、ほかの組も止める。"""
    context = multiprocessing.get_context('fork')
    running, failed = {}, []
    try:
        for index, (name, group) in enumerate(found.items()):
            checker = Checker(total.fixture, work / f'g{index}', slots=slots, stop=stop, deadline=total.deadline)
            receive, send = context.Pipe(duplex=False)
            process = context.Process(target=run_group, args=(name, group, checker, send))
            process.start()
            send.close()
            running[receive] = name, process
        while running:
            for receive in multiprocessing.connection.wait(list(running)):
                name, process = running.pop(receive)
                try:
                    checker, lines, error, seconds, used = receive.recv()
                except EOFError:
                    checker, lines, error, seconds, used = None, [], '組のプロセスが、結果を返さずに終わった', 0, None
                process.join()
                for line in lines:
                    print(line)
                if error is not None:
                    stop.set()
                    failed.append((name, error))
                    continue
                total.merge(checker)
                print(f'組 {name}: ' + ('・'.join(f'{key} {count} 件一致' for key, count in sorted(checker.counts.items())) or '済み') + f' / {seconds:.1f} 秒(CPU の時間: 組 {used[0]} 秒・子 {used[1]} 秒)')
    finally:
        stop.set()
        for _, process in running.values():
            process.join()
    if failed:
        first = next((item for item in failed if '止めた' not in item[1]), failed[0])
        raise Mismatch(f'組 {first[0]}: {first[1]}')


def main(argv=None):
    parser = argparse.ArgumentParser(description='R4H-3 の比較')
    parser.add_argument('--fixture')
    parser.add_argument('--record', action='store_true', help='旧テストの入力(組 A)を記録し直す。手元だけで使う')
    parser.add_argument('--seed', type=int, default=SEED)
    parser.add_argument('--scale', type=int, default=1)
    parser.add_argument('--mutants', choices=('always', 'all'), default='always', help='壊した旧版の数。`all` は手元だけで使う')
    parser.add_argument('--no-selftest', action='store_true', help='比較器自身の検査(test_r4h3.py)を省く。手元だけで使う。合格にはならない')
    parser.add_argument('--only', action='append', help='流す組の名前。手元だけで使う。合格にはならない')
    options = parser.parse_args(argv)
    if options.scale < 1:
        parser.error('--scale は 1 以上')
    if os.environ.get(SIMULATE) not in (None, '1'):
        parser.error(f'{SIMULATE} は 1 だけを受け付ける')
    sys.stdout.reconfigure(encoding='utf-8', errors='backslashreplace', line_buffering=True)
    # 止められたときも、一時フォルダを片付ける。
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    # 場面のファイルの権限を、呼び出し元の設定で変えない。
    os.umask(0o022)
    started = time.monotonic()
    python_requirements()
    legacy_requirements()
    if options.record:
        print(f'記録した件数: {record_cases()}')
        return 0
    fixture = fixture_path(options.fixture or '')
    # 機械を起動した後の最初の `git` は、判定の時間の上限(3 秒)より長くかかる機械がある。上限の外で先に 1 回動かす。
    subprocess.run(['git', '--version'], stdout=subprocess.DEVNULL, check=True)
    driver.load_legacy(LEGACY)
    context = multiprocessing.get_context('fork')
    # 親のフォルダのリンクを通らない実パスにする(旧版は、途中のリンクを拒む)。
    work = Path(tempfile.mkdtemp(prefix='r4h3-')).resolve()
    try:
        total = Checker(fixture, work / 'total', slots=context.BoundedSemaphore(SLOTS), stop=context.Event())
        found = groups(options)
        run_groups(total, found, work, total.slots, total.stop)
    finally:
        remove_tree(work)
    for op, kinds in sorted((op, kinds) for (group, op), kinds in total.kinds.items() if group == 'C'):
        print(f'組 C の {op}: ' + '・'.join(f'{kind} {count}' for kind, count in sorted(kinds.items())))
    named = lambda counter: '・'.join(f'{name} {count}' for name, count in sorted(counter.items())) or 'なし'
    print(f'組ごとの件数: {named(total.counts)}')
    print(f'旧版との不一致: 0 件')
    print(f'コピーだけの書き換え: {named(total.copies)}')
    print(f'比較の前提の外: {named(total.excluded)}(コピーの中身が移植元と違い、控えの `guard_sha256` と渡すハッシュ値が、書き換えた後の値にそろっている)')
    print(f'差を認めた場面: {named(total.approved)}')
    print(f'逆向きの差: 0 件')
    print(f'旧テストの場面: {total.scenes} 件(場面が無い旧テスト 0 件)')
    print(f'壊した旧版: 流した {total.mutants[0]} 個・全部 {total.mutants[1]} 個(毎回流すのは always の物だけ。残りは手元で `--mutants all`)・見逃し 0')
    print(f'比較器自身の検査: {total.tested} 件')
    if total.not_run:
        print(f'未実施(作れない名前): {len(total.not_run)} 件: ' + '・'.join(total.not_run))
    partial = [name for name, given in (('--only', options.only), ('--no-selftest', options.no_selftest)) if given]
    if not options.only:
        check_raises(total.lines, raise_sites(LEGACY.read_text(encoding='utf-8')))
        check_floors(total, options.scale)
        check_counts(total, options.scale, options.mutants)
    print(f'種 {options.seed}・倍率 {options.scale}・合計 {sum(total.counts.values())} 件・不一致 0・{time.monotonic() - started:.1f} 秒')
    if partial:
        print(f'R4H-3: 一部だけ流した({"・".join(partial)})。合格にはしない')
        return 3
    if SIMULATE_MAC:
        print(f'R4H-3: 模擬: 不一致なし({SIMULATE}=1。Mac の経路を Linux で流した。正式の合格ではない)')
        return 3
    print('R4H-3: 合格')
    return 0


def remove_tree(work):
    """一時フォルダを片付ける。権限を外したフォルダがあっても残さない。"""
    def again(function, path, _):
        with contextlib.suppress(OSError):
            os.chmod(os.path.dirname(path), 0o700)
            os.chmod(path, 0o700)
            function(path)
    shutil.rmtree(work, onerror=again)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (Mismatch, ValueError) as error:
        print(f'R4H-3: 不合格: {error}', file=sys.stderr)
        sys.exit(1)
