#!/usr/bin/env python3
"""R4X-5専用比較。旧版 review-agent.sh を最後まで流し、検査専用入口 review_agent_contract と全部を比べる。

骨組み(信号の送り方・時間の判定・並列・Mac の固定期待)は check_implement_agent_run.py を、ケースの環境と文字コードの決め方は
check_review_agent.py を、それぞれこの比較器だけの写しとして読み込んで使う。ここが持つのは、違う所だけである。

- 偽のランナー(runner.c)を `codex`・`gemini`・`cursor-agent`・`foo` の名前で PATH に置く。段は本文で見分ける。
- python3 と jq は「記録してから本物を呼ぶ」包み。Rust の側の python3 には本物が無く、起動されたら印を残す(在れば不合格)。
- 土台は「道 1・道 2」×「python3 が在る・jq だけ・どちらも無い」。正規化の群は道 1 で流し、Mac の期待を作る分だけ道 2 でも流す。
- 文字コードの設定で旧版と分かれる件は、python3 の子だけを C.UTF-8 にした旧版と比べる。件の環境のままの旧版が、終了値 10 で
  止まるか、同じ stdout で終わることも確かめる。
- 「正規化で作るファイル」の一部は、Rust を、手で決めた期待(rust_expected.json)と比べる。自動では作り直さない。
  道 2 の分は、Mac でも同じ期待と比べる。
- 件の名前と数・旧版が通った道・認めた差の件数を固定する。違えば不合格。
- 最後の行は `合格: <N> 件(未実施 <M> 件)` か `不合格: …`。群を選んだ回と分けた回は、不一致が無ければ終了値 3。
- `--awk gawk` は別の検査で、件数にも終了値にも混ざらない。gawk の旧版が字を壊すと決まっている 2 件(gawk.json)だけを流し、Rust が
  正しい字のままで、gawk の旧版が決まった形に壊れ、ほかは同じことを確かめる。最後の行は `合格(gawk): 2 件(不一致 0 件)` か `不合格(gawk): …`。
"""
import argparse
import collections
import ctypes
import dataclasses
import functools
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import random
import re
import shutil
import signal
import struct
import subprocess
import sys
import sysconfig
import tempfile
import threading
import time
import traceback

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / 'review_agent_run_fixtures'


def load(name, path, **names):
    """比較器を、この比較器だけの写しとして読み込む。names は、読み込む間だけ替える module の名前。"""
    spec = importlib.util.spec_from_file_location(name, HERE / path)
    module = importlib.util.module_from_spec(spec)
    before = {key: sys.modules.get(key) for key in names}
    sys.modules.update({name: module, **names})
    try:
        spec.loader.exec_module(module)
    finally:
        for key, value in before.items():
            if value is None:
                del sys.modules[key]
            else:
                sys.modules[key] = value
    return module


rev = load('review_agent_run_rev', 'check_review_agent.py')
base = rev.base
run = load('review_agent_run_run', 'check_implement_agent_run.py', check_implement_agent=base)

PREFIX = run.PREFIX = 'R4X-5'
SIMULATE_MAC = os.environ.get('R4X5_SIMULATE_MAC') == '1'
LINUX_REAL = sys.platform.startswith('linux')
CASE_LISTS = FIXTURES / 'case_lists.json'
INHERITED = FIXTURES / 'inherited.json'
NOTICES = FIXTURES / 'notices.json'
RUST_EXPECTED = FIXTURES / 'rust_expected.json'
GAWK_CASES = FIXTURES / 'gawk.json'
MAC_FIXED = run.MAC_FIXED = FIXTURES / 'mac_fixed.json'
JQ_VERSION = '1.7.1-3ubuntu0.24.04.4'
# 旧版に渡す本物の awk は、基準の道具(mawk)に固定する。`awk` の名前の先は機械で違い(基準の容器は mawk、CI の
# Linux は gawk 5.2.1〈run 52324089580 で確認〉)、EUC-JP の設定の gawk は、
# 旧版の側の UTF-8 の字を壊す(同じ入力で、mawk は壊さない)。
MAWK = '/usr/bin/mawk'
MAWK_VERSION = '1.3.4.20240123-1build1'
# `--awk gawk` の検査だけが使う gawk。
GAWK = '/usr/bin/gawk'
GAWK_VERSION = '1:5.2.1-2ubuntu0.1'
GAWK_COUNT = 2
PYTHON = os.path.realpath(sys.executable)
LIBRARY = os.path.realpath(sysconfig.get_path('stdlib'))
OLD = rev.OLD
SIGNALS = run.SIGNALS
P, W, VALID = rev.P, rev.W, rev.VALID
text_of, out, err, sh = run.text_of, run.out, run.err, run.sh
PART, OBEY, IGNORE, HOLD, LADDER = run.PART, run.OBEY, run.IGNORE, run.HOLD, run.LADDER
KNOWN = ('codex', 'gemini', 'cursor-agent')
FLAGS = {'codex': (b'--sandbox', b'read-only'), 'gemini': (b'--approval-mode', b'plan'), 'cursor-agent': (b'--mode', b'ask')}
TMP = "'@R/tmp'/tmp.*"
LOG = f'@R/{base.FIRST_LOG}'
# 旧版が PATH から起動する道具(python3・jq・timeout は、ケースごとに置くかを決める)。
TOOL_NAMES = ('cat', 'cut', 'dirname', 'basename', 'mkdir', 'date', 'wc', 'tr', 'sed', 'mktemp', 'rm', 'grep', 'awk', 'sleep', 'pkill')
PLAIN_TOOLS = (*TOOL_NAMES, 'chmod', 'true', 'sh', 'bash')
NEVER = ('date', 'sleep', 'pkill', 'tr', 'cut', 'python3', 'awk', 'sed', 'mkdir', 'wc')
STOPPED_CODES = (5, 6, 7, 8, 9, 10, 129, 130, 143)   # 指摘を出さずに止まる終了値(stdout は空)
CURRENT = None      # 今のプロセスが流しているケース(stderr のそろえ方が読む)

base.STATE_NAME = re.compile(rb'(/tmp\.)([A-Za-z0-9]{10})(?![A-Za-z0-9])')
base.STATE_CUT = re.compile(rb'(/tmp\.)([A-Za-z0-9]{1,9})$')
base.TEMPLATE_NAME = b'XXXXXXXXXX'
base.PID_NOTICE = re.compile(rb'^(review-agent\.sh: line [0-9]+: )( *)([0-9]+)( )', re.M)
WRAPPER_POINTS = base.WRAPPER_POINTS
base.SIMULATE_MAC = SIMULATE_MAC
base.prepare = lambda case, root: None      # 配置は Run.prepare が全部行う
base.locale_codeset = lambda entries: rev.error_codeset(CURRENT)
run.STATE, run.HELP, run.VALID = '@R/tmp', b'usage --sandbox <read-only>\n', VALID


def limit_of(case, stage):
    """その段の期限(秒)。本実行の既定は 600 秒。"""
    if stage in ('help', 'subhelp'):
        return 20
    value = rev.last_value(case.args, b'--probe-timeout' if stage == 'probe' else b'--run-timeout')
    return int(value) if value and value.isdigit() else 60 if stage == 'probe' else 600


run.limit_of = limit_of


# ---- 旧版の stderr のそろえ方 ----

TRACEBACK = re.compile(rb'(?:^Exception ignored in: [^\n]*\n)?^Traceback \(most recent call last\):\n(?:  [^\n]*\n)+([A-Za-z.]+)[^\n]*\n', re.M)
IGNORED = re.compile(rb"^Exception ignored in: <_io\.TextIOWrapper name='<stdout>'[^\n]*\n(?:OSError|BrokenPipeError): [^\n]*\n", re.M)
# 罠の中の bash は、前面の子が信号で死んだことを、番号も行も無い 1 行で書く。Rust には子が無い。
DEAD_PYTHON = re.compile(rb'^(?:Terminated|Hangup)\n(?=ERROR \[aborted\] )', re.M)
WRITE_ERRORS = (b'PermissionError', b'OSError', b'IsADirectoryError', b'FileNotFoundError', b'BrokenPipeError')


def without_python(text, kind):
    """認めた差: 旧版の python3 だけが出す文を外す。kind が '書き込み' なら書き込みの失敗の呼出履歴だけ、'中断' なら、信号で止まった
    python3 の呼出履歴と bash の知らせの行。"""
    if kind == '書き込み':
        text = TRACEBACK.sub(lambda found: b'' if found[1] in WRITE_ERRORS else found[0], text)
        return IGNORED.sub(b'', text)
    return DEAD_PYTHON.sub(b'', TRACEBACK.sub(b'', text))


plain_normalize = base.normalize_old


def normalize_old(stderr, codeset='UTF-8'):
    """標準ライブラリのパスを固定名(`json/decoder.py` の形)にし、認めた差の文を外す。"""
    text = plain_normalize(stderr.replace(b'"' + LIBRARY.encode() + b'/', b'"'), codeset)
    return without_python(text, CURRENT.trace) if CURRENT is not None and CURRENT.trace else text


base.normalize_old = normalize_old


# ---- ケース ----

@dataclasses.dataclass
class ReviewCase(run.RunCase, rev.Case):
    """最後まで流す比較のケース。"""

    runners: tuple = (*KNOWN, 'foo')
    python: str = 'real'     # 'real'・None(PATH に無い)・BROKEN の名前(旧版の側だけ、動かない python3 を置く)
    jq: object = True        # True・False(PATH に無い)・偽の jq の答えの並び ((終了値, 出力), …)
    utf8: bool = False       # 文字コードの設定で旧版と分かれる値(python3 の子だけを C.UTF-8 にした旧版と比べる)
    code: int = None         # 旧版の終了値(ケースが狙った道を通ることの確かめ)
    only: bool = False       # Rust だけを、rust_expected.json か expect と比べる
    trace: str = None        # 旧版の python3 だけが出す文の種類('書き込み'・'中断')
    calc: float = None       # `normalize` の合図のこの秒数の後に、本体へ TERM を送る(計算の途中)
    hold: str = None         # グループへの信号を、`cat`(Rust は代わりの子)が待っている間に送る。HOLDS の名前
    hold_signal: str = None  # hold のときに送る信号(placed_stop が決める)

    def __post_init__(self):
        if (self.python is None or self.road == 2) and 'PATH' not in (self.env or {}) and self.raw_env is None:
            self.env = {**(self.env or {}), 'PATH': run.ROAD_2}
        self.eucjp = rev.tools_launched(self)

    @property
    def other_utf8(self):
        """旧版の python3 の子だけを C.UTF-8 にして比べる件か。"""
        return self.python == 'real' and (self.utf8 or rev.bash_codeset(self) not in ('UTF-8', 'ASCII'))


# グループへの信号を、両方の側に子が居る時に送るための仕組み。
# - 理由: 旧版の止め所は、`cat` の包み(子)の中にある。Rust の止め所は、`cat` の代わりの子を置く前にある。止め所でグループへ
#   信号を送ると、旧版では本体と子の両方に、Rust では本体だけに届き、違う場面を比べてしまう。
# - 仕方: 止め所を過ぎた後に、子を次のどれかで待たせる。子が HOLD_SECONDS の間ずっと眠っているのを見てから、信号を送る。
#   - open: `raw.txt` を FIFO に替え、開く所で待たせる
#   - write: 標準出力のパイプを読まずにおき、書く所で待たせる(出力はパイプの容量より大きくする)
#   - fork: 置いたばかりの子を ptrace で止める(Linux だけ。旧版の子は、いつもの包みで止まる)
# - 信号を送れなかった回は、不合格にする(Run.before_mask)。
HOLDS = ('open', 'write', 'fork')
HOLD_SECONDS = 0.5
# 立っている間だけ、標準出力と標準エラーのパイプを読む。write の件では、始める前に下ろし、信号で子が死んだのを確かめてから立てる。
# 先に立てると、子が死ぬ前に続きを書き、出る量が回ごとに変わる。
GATE = threading.Event()
GATE.set()


class Collector(base.Collector):
    def collect(self):
        GATE.wait()
        super().collect()


base.Collector = Collector

BROKEN = {'終了値1': 'exit 1', '無い解釈器': None, 'KILLで死ぬ': 'kill -9 $$', '正しい出力の後に終了値3': '"$REAL" "$@"; exit 3',
          '終了値0で何も出さない': 'exit 0', '終了値0でJSONでない文': '[ "$1 $2 $3" = "-I -B -" ] || exec "$REAL" "$@"; echo hello', '形の確かめだけ失敗': '[ "$1 $2 $3" = "-I -B -" ] && exec "$REAL" "$@"; exit 1'}
BROKEN_TEXTS = {name: ('指摘 JSON を取り出せない' if index < 4 else '正規化結果が指摘 JSON の形になっていない').encode()
                for index, name in enumerate(BROKEN)}


def tmp_of(root):
    """ケースの専用の TMPDIR の中の、ただ 1 つの一時フォルダ。"""
    found = sorted((root / 'tmp').glob('tmp.*'))
    if len(found) != 1:
        raise AssertionError(f'一時フォルダがただ 1 つでない: {found}')
    return found[0]


def real_tool(name):
    """旧版に渡す本物の道具。Linux(Mac の経路の模擬も)の awk は、基準の mawk。無ければ、ほかの awk で代えずに止まる。"""
    if name != 'awk' or not LINUX_REAL:
        return base.real_tool(name)
    return fixed_awk(MAWK, 'mawk')


def fixed_awk(path, name):
    if not os.path.isfile(path) or not os.access(path, os.X_OK):
        raise AssertionError(f'基準の awk が無い: {path}({name} を入れる)')
    if os.path.realpath(path) != path:
        raise AssertionError(f'基準の awk が {name} でない: {path} の先は {os.path.realpath(path)}')
    return path


class Tools:
    """包みと起動の包みと偽のランナーを組む。"""

    def __init__(self, folder):
        folder.mkdir(parents=True)
        self.observer, self.launcher, self.runner = (folder / name for name in ('observer', 'launcher', 'runner'))
        for source, target in ((FIXTURES / 'observer.c', self.observer), (base.FIXTURES / 'launcher.c', self.launcher),
                               (FIXTURES / 'runner.c', self.runner)):
            done = subprocess.run([shutil.which('cc') or 'cc', '-O2', '-w', '-o', str(target), str(source)], capture_output=True)
            if done.returncode:
                raise AssertionError(f'{source.name} を組めない: {done.stderr.decode(errors="replace")[:400]}')
        self.real = {tool: real_tool(tool) for tool in TOOL_NAMES}
        found = shutil.which('timeout', path='/usr/bin:/bin')
        self.real.update({tool: found for tool in run.RUNNERS if found})
        found = shutil.which('jq', path='/usr/bin:/bin')
        self.real.update({'jq': found} if found else {})


FAKE_JQ = """#!/bin/sh
n=$(($(/bin/cat '{obs}/jq-count') + 1))
echo $n >'{obs}/jq-count'
/bin/cat >'{work}/jq-stdin-'$n
[ -f '{obs}/jq-out.'$n ] || exit 99
/bin/cat '{obs}/jq-out.'$n
exit "$(/bin/cat '{obs}/jq-code.'$n)"
"""


class Run(run.Run):
    """run.Run に、配置と、この比較器だけの観測を足したもの。"""

    def __init__(self, case, legacy, expected_left=None, forced=False):
        super().__init__(case, expected_left)
        self.legacy = legacy
        self.forced = forced       # 旧版の python3 の子だけを C.UTF-8 にする
        self.calc_at = None
        self.struck = self.held_since = None

    def prepare(self, root):
        case, tools = self.case, base.TOOLS
        self.root = root
        base.remove_root(root)
        root.mkdir(parents=True)
        for name in ('obs/bin', 'obs/log', 'obs/points', 'obs/act', 'obs/nt', 'stop', 'io'):
            (root / name).mkdir(parents=True)
        placed = (*TOOL_NAMES, *run.RUNNERS[:case.road == 1], *(('python3',) if case.python else ()), *(('jq',) if case.jq else ()))
        for tool in placed:
            os.link(tools.observer, root / 'obs/bin' / tool)
        for name in case.runners:
            os.link(tools.runner, root / 'obs/bin' / name)
        for tool in PLAIN_TOOLS:
            os.symlink(real_tool(tool), root / 'obs/nt' / tool)
        lines = [f'real.{tool}={path}' for tool, path in tools.real.items()]
        if self.legacy and case.python:
            lines.append(f'real.python3={self.python(root)}')
        # `-before` の地点は、Rust が道具を起動する前に自分で止まる。同じ起動の包みをもう 1 度止めない。
        stop = case.point if case.point and (self.legacy or not (case.only or case.point.endswith('-before'))) else 'none'
        lines += [f'log={root}/obs/log', f'stop={stop}', f'nth={case.visit}', f'stopdir={root}/stop']
        lines += [f'order.{tool}={",".join(point for point, _ in order)}'
                  for tool, order in zip(('dirname', 'basename'), rev.tool_order(case)) if order]
        (root / 'obs/conf').write_text('\n'.join(lines) + '\n', encoding='utf-8')
        os.mkfifo(root / 'stop/fifo')
        if case.outside:
            base.outside_of(root).mkdir()
        (case.setup or base.default_layout)(root)
        if case.cwd == 'GONE':
            (root / 'gone').mkdir(exist_ok=True)
        for stage, text in (case.acts or {}).items():
            text = text.replace('@R', str(root))
            if case.road == 2:
                # 信号ですぐに死ぬと、旧版の知らせの行番号が、1 回目の `kill -0` に間に合ったかで揺れる。待ちに入ってから死ぬ形にする。
                text = re.sub('^die ', 'sleep 300\ndie ', text, flags=re.M)
            (root / 'obs/act' / stage).write_text(text, encoding='utf-8')
        (root / 'io/extra').write_bytes(b'extra\n')
        if isinstance(case.jq, tuple):
            self.fake_jq(root)
        if case.tools:
            case.tools(root)
        if case.dying:
            case.dying.place(root)

    def python(self, root):
        """旧版が呼ぶ python3 の本物。"""
        kind, path = self.case.python, root / 'obs/python'
        if kind == 'real' and not self.forced:
            return PYTHON
        if kind == '無い解釈器':
            wrapper = root / 'obs/bin/python3'
            wrapper.unlink()
            wrapper.write_text('#!/no/such/python\n')
            wrapper.chmod(0o755)
            return PYTHON
        body = 'LC_ALL=C.UTF-8 exec "$REAL" "$@"' if self.forced else BROKEN[kind]
        path.write_text(f"#!/bin/sh\nREAL='{PYTHON}'\n{body}\n")
        path.chmod(0o755)
        return path

    def fake_jq(self, root):
        """決まった答えを返す偽の jq(版に頼らず、起動の引数・stdin・順番・終わり方を比べる)。"""
        obs, path = root / 'obs', root / 'obs/fakejq'
        (obs / 'jq-count').write_text('0\n')
        for index, (code, data) in enumerate(self.case.jq, 1):
            (obs / f'jq-out.{index}').write_bytes(data)
            (obs / f'jq-code.{index}').write_text(f'{code}\n')
        path.write_text(FAKE_JQ.format(obs=obs, work=root / 'work'))
        path.chmod(0o755)
        with open(obs / 'conf', 'a', encoding='utf-8') as conf:
            conf.write(f'real.jq={path}\n')

    def tick(self, process):
        super().tick(process)
        if self.case.calc is not None and self.calc_at is None and (self.root / 'stop/stop-normalize').exists():
            time.sleep(self.case.calc)
            self.calc_at = run.now()
            try:
                os.kill(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        if self.case.hold and not self.struck:
            self.strike(process)

    def held_child(self):
        """待たせた `cat`(Rust は代わりの子)の番号。まだ待つ所に居なければ None。"""
        case, mark = self.case, self.root / f'stop/stop-{self.case.point}'
        text = mark.read_text().split() if mark.exists() else []
        if len(text) != 2:
            return None
        if case.hold == 'open' and not (tmp_of(self.root) / 'raw.txt').is_fifo():
            return None
        if not self.legacy:
            waits = self.waits()[0]
            return waits[-1][1] if waits and waits[-1][0] == 0 else None
        pid = int(text[1])
        try:       # 包みが本物の `cat` に替わった後
            return None if LINUX_REAL and os.readlink(f'/proc/{pid}/exe') == str(self.root / 'obs/bin/cat') else pid
        except OSError:
            return None

    def strike(self, process):
        """子が HOLD_SECONDS の間ずっと眠っていたら、グループへ信号を送る。"""
        pid = self.held_child()
        if pid is None or base.support_proc.process_state(pid) not in ('S', 'I'):
            self.held_since = None
            return
        self.held_since = self.held_since or run.now()
        if run.now() - self.held_since >= HOLD_SECONDS:
            self.struck = True
            base.send(process, SIGNALS[self.case.hold_signal], True)
            # 子が死ぬ前にパイプを読み始めると、空いた分だけ子が続きを書き、出る量が揺れる。
            if not base.wait_gone([pid], base.TIMEOUT):
                raise AssertionError('グループへ信号を送った後も、待たせた子が残っている')
            GATE.set()

    def close(self):
        GATE.set()
        super().close()

    def before_mask(self, side):
        super().before_mask(side)
        if self.case.hold and not self.struck:
            raise AssertionError(f'子を待たせられず、グループへ信号を送れなかった(終了値 {side.returncode}・{side.stderr[-300:]!r})')
        # 残った一時フォルダの raw.err・probe.err には、`2>` が効いたまま走る罠の中の、bash 自身の行が入る。
        codeset, old = rev.error_codeset(self.case), str(OLD).encode()
        for key, (kind, mode, value) in list(side.tree.items()):
            if kind == 'file' and isinstance(value, bytes) and re.search(r'/tmp\.[^/]+/(raw|probe)\.err$', key) \
                    and any(line.startswith((old, base.FIXED_NAME)) for line in value.split(b'\n')):
                value, pids = base.mask_pids(base.normalize_old(value, codeset))
                self.log_pids += pids
                side.tree[key] = (kind, mode, value)


PTRACE_CONT, PTRACE_DETACH, PTRACE_SEIZE = 7, 17, 0x4206
PTRACE_FORKS = 0x2 | 0x4 | 0x8      # PTRACE_O_TRACEFORK・TRACEVFORK・TRACECLONE


def ptrace(request, pid, data=0):
    call = ctypes.CDLL(None, use_errno=True).ptrace
    call.argtypes, call.restype = (ctypes.c_long, ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p), ctypes.c_long
    if call(request, pid, None, data) == -1:
        raise OSError(ctypes.get_errno(), f'ptrace({request})')


def wait_stopped(pid):
    """ptrace で追っている相手が止まるまで待ち、状態を返す。"""
    end = run.now() + base.TIMEOUT
    while run.now() < end:
        found, status = os.waitpid(pid, os.WNOHANG | 0x40000000)      # __WALL
        if found:
            if not os.WIFSTOPPED(status):
                raise AssertionError(f'追っている相手が終わった: {status}')
            return status
        time.sleep(0.001)
    raise AssertionError('追っている相手が止まらない')


def strike_child(root, number):
    """止め所で待つ Rust を進め、次に置いた子を、1 命令も進まないうちに止めて、グループへ信号を送る。

    この間は、本体の終わりを待つほかの処理(Popen.poll)を呼ばない(ptrace の止まりを、終わりと読むため)。"""
    main = int(next((root / 'stop').glob('stop-*')).read_text().split()[1])
    ptrace(PTRACE_SEIZE, main, PTRACE_FORKS)
    base.release(root)
    while wait_stopped(main) >> 16 not in (1, 2, 3):      # PTRACE_EVENT_FORK・VFORK・CLONE
        ptrace(PTRACE_CONT, main)
    child = int(next(iter(Path(f'/proc/{main}/task/{main}/children').read_text().split())))
    wait_stopped(child)
    ptrace(PTRACE_DETACH, main)
    base.support_proc.signal_group(main, number)
    ptrace(PTRACE_DETACH, child)


def placed_stop(case, legacy):
    """信号を送る所を、両方の側でそろえる。旧版の `cat` の地点は子の中で、Rust の地点は子を置く前なので、そのままでは違う所になる。"""
    point, name = case.stop or (None, None)
    if case.hold == 'fork':      # 旧版は、止まった包みがもう子になっている
        swap = None if legacy else functools.partial(strike_child, number=SIGNALS[name])
        return dataclasses.replace(case, hold=None, swap=swap, stop=(point, name if legacy else None))
    if case.hold:
        return dataclasses.replace(case, stop=(point, None), hold_signal=name)
    if point == 'norm-cat' and name and not legacy:
        return dataclasses.replace(case, stop=('norm-cat-child', name))
    return case


def flow_side(case, root, legacy, expected_left=None, forced=False):
    global CURRENT
    CURRENT = case
    # `jq` の地点は、両方の側の包みで止める。Rust だけの件では、Rust の中の地点(入力と出力を開く前)で止める。
    base.WRAPPER_POINTS = WRAPPER_POINTS if case.only else (*WRAPPER_POINTS, 'jq')
    case = placed_stop(case, legacy)
    found = Run(case, legacy, expected_left, forced)
    found.given = base.case_entries(case, root, legacy)
    if case.hold == 'write':
        GATE.clear()
    try:
        side = base.run_side(case, root, legacy, found)
    finally:
        GATE.set()
    side.marks = [mark.removesuffix('-child') for mark in side.marks]
    return side


run.flow_side = flow_side


def stopped_argv(case, root, old):
    """旧版が、期待した地点の起動で止まったか(形の確かめは、python3 か jq のどちらでも止まる)。"""
    want = base.b(case.point[:-len('-before')] if case.point.endswith('-before') else case.point)
    if case.point in base.FUNCTION_POINTS or case.point == 'norm-written' or not isinstance(old.run, Run):
        return []
    hits = [r for items in old.records.values() for r in items if r.get('point') == want]
    return [] if len(hits) >= case.visit else [f'止めた地点 {case.stop[0]} の起動の記録が旧版に無い']


base.stopped_argv = stopped_argv


# ---- 比べ方 ----

def launch(record, side, problems, label):
    """道具の起動の、比べる形(親は別に見る)。"""
    return {**{key: record.get(key) for key in ('argv', 'cwd', 'fd0', 'fd1', 'fd2', 'ignored', 'blocked')},
            'env': run.normal_env(record['env'], side, problems, label)}


plain_differences, plain_summary = run.differences, run.summary


def differences(label, old, rust):
    """2 つの起動の記録の違い(片方の記録が無いときは、その事だけを書く)。"""
    if not old or not rust:
        return [f'{label}: 片方に同じ起動が無い: {(old or rust or {}).get("argv")!r:.300}']
    return plain_differences(label, old, rust)


run.differences = differences


def summary(side, problems, label):
    """起動の記録と残ったプロセス。jq は、開いている fd と、親が本体かも見る。"""
    found = plain_summary(side, problems, label)
    found['jq'] = [{**launch(r, side, problems, label), 'fds': run.normal_fds(r),
                    'parent': 'main' if int(r.get('ppid', b'0')) == side.pid else 'other'} for r in side.records.get('jq', [])]
    return found


run.summary = summary
# 固定期待から戻すとき、字のまま残す項目(ほかの字は bytes に戻る)。jq の `parent` は、上の summary が字で作る。
run.KEEP = (*run.KEEP, 'parent')


def compare_tools(case, root, old, rust, inherited, problems):
    """道具の起動の比べ方。起動の前の区間は R4X-4 の決まり、後ろはこの比較器の決まり。"""
    fixed = isinstance(old.run, run.FixedRun)

    def early(side):
        kept = {'dirname': None, 'basename': None, 'cat': (b'schema-cat', b'cat')}
        records = {tool: [r for r in side.records.get(tool, []) if points is None or r.get('point') in points] for tool, points in kept.items()}
        # ランナーまで進んだ旧版の `cat: …` は、後ろの区間の文。
        text = b'' if side.records.get('codex') else side.stderr
        return dataclasses.replace(side, stderr=text, records={tool: items for tool, items in records.items() if items})

    if not fixed:
        for tool, items in old.records.items():
            if any(r.get('point') == b'unknown' for r in items):
                problems.append(f'旧版の {tool} の argv が決まった形でない: {[r["argv"] for r in items if r.get("point") == b"unknown"][:2]!r}')
        rev.compare_records(case, root, early(old), early(rust), problems)
    for tool in NEVER:
        if rust.records.get(tool):
            problems.append(f'Rust が {tool} を起動した')
    if (root / 'stop/python3-launched').exists():
        problems.append('Rust の側で python3 が起動された印がある')
    texts = [r for r in rust.records.get('cat', []) if r.get('point') not in (b'cat', b'schema-cat')]
    if texts and not case.eucjp:
        problems.append('Rust が cat を起動した(文字コードが UTF-8 か ASCII の地域設定)')
    if not texts and case.eucjp and old.records.get('codex') and re.search(rb'^cat: ', old.stderr, re.M):
        problems.append('Rust が、文を出す cat を起動しない')
    for tool in ('mktemp', 'rm'):
        ours, theirs = old.records.get(tool, []), rust.records.get(tool, [])
        if not case.eucjp and tool not in (case.launches or ()):
            problems += [f'Rust が {tool} を起動した'] if theirs else []
        elif len(ours) != len(theirs):
            problems.append(f'{tool} の起動の回数: 旧版 {len(ours)}・Rust {len(theirs)}')
        else:
            for a, z in zip(ours, theirs):
                problems += run.differences(tool, launch(a, old, problems, '旧版'), launch(z, rust, problems, 'Rust'))
                problems += [f'Rust の {tool} の親が Rust でない'] if int(z.get('ppid', b'0')) != rust.pid else []
    for side, label in ((old, '旧版'), (rust, 'Rust')):
        made = {int(r['pid']) for items in side.records.values() for r in items if 'pid' in r} | set(side.children)
        unknown = [pid for pid in side.run.log_pids if pid not in made]
        if unknown:
            problems.append(f'{label} のログの知らせの番号が、記録した子の番号でない: {unknown}')
    a, z = run.side_summary(old, problems, '旧版'), run.side_summary(rust, problems, 'Rust')
    if case.dry_run:
        # `timeout -k 1 1 true` の確かめは、`--dry-run` では Rust は流さない(結果を使わないため)。
        a = {**a, 'timeouts': []}
    # Rust の `cat`(起動の前の区間)は、上で比べた。後ろの分だけを、旧版の並びから抜き出したものかで見る。
    problems += run.compare_summaries(case, a, z)
    if len(a['jq']) != len(z['jq']):
        problems.append(f'jq の起動の回数: 旧版 {len(a["jq"])}・Rust {len(z["jq"])}')
    else:
        for index, (o, r) in enumerate(zip(a['jq'], z['jq']), 1):
            problems += run.differences(f'{index} 回目の jq', o, r)


def empty_stdout(case, side, label):
    """指摘を出さずに止まる終わり方では、stdout に何も書かない(ログに OK か normalized:false の行を
    書いた後の、最後の出力と後始末の間の信号は除く)。"""
    done = any(word.encode() in text for word in ('**結果**: OK', 'normalized:false') for text in (side.masked.texts or {}).values())
    bad = side.returncode in STOPPED_CODES and case.stdout in ('file', 'pipe') and case.group != '同じファイル' and side.stdout and not done
    return [f'{label}: 終了値 {side.returncode} なのに stdout が空でない: {side.stdout[:200]!r}'] if bad else []


def path_of(side):
    """旧版が通った道: 終了値・ランナーの段・python3・jq・awk の起動。"""
    stages = '-'.join(r['point'].decode() for r in side.records.get('codex', []))
    counts = ' '.join(f'{tool}{len(side.records[tool])}' for tool in ('python3', 'jq', 'awk') if side.records.get(tool))
    return f'{side.returncode} {stages or "起動なし"} {counts}'.strip()


@functools.lru_cache(None)
def load_json(path):
    return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}


# -- 後始末の rm の知らせの行(認めた差) --

RM_COMMAND = b'rm -rf "$TMP_DIR"'
NOTICE_LINE = re.compile(rb'^review-agent\.sh: line ([0-9]+): <pid> (.{24})(\(core dumped\) )?([^\n]*)$', re.M)
RM_LINE = 113


def notice_texts(side):
    """bash の知らせの行が入りうる物: stderr と、残った一時フォルダのファイル。(置き場, 番号を伏せた全文) の並び。"""
    found = [('stderr', base.mask_pids(base.normalize_old(side.masked.stderr, rev.error_codeset(CURRENT)))[0])]
    return found + [(re.sub(r'.*/tmp\.[^/]+/', '', key), value) for key, (kind, _, value) in sorted(side.tree.items())
                    if kind == 'file' and isinstance(value, bytes) and re.search(r'(^|/)tmp\.[^/]+/(raw|probe)\.err$', key)]


def rm_notice(side):
    """後始末の rm が信号で死んだ旧版の、最後の知らせの行。(置き場, 行) か None。"""
    for where, text in notice_texts(side):
        lines = [line for line in text.split(b'\n') if NOTICE_LINE.match(line)]
        if lines and NOTICE_LINE.match(lines[-1])[1] in (b'112', b'113', b'114'):
            return where, lines[-1]
    return None


def rust_line(line):
    """同じ知らせの、Rust の行(番号は後始末の行、命令は後始末の字面)。"""
    found = NOTICE_LINE.match(line)
    return b'review-agent.sh: line %d: <pid> %s%s%s' % (RM_LINE, found[2], found[3] or b'', RM_COMMAND)


def match_notice(case, old, rust):
    """認めた差: 固定した旧版の行と、決まった Rust の行だけが違うこと。違えば問題を返す。同じなら Rust の行を旧版の字面に替える。"""
    entry = load_json(NOTICES).get('cases', {}).get(case.name)
    now = rm_notice(old)
    if (entry is None) != (now is None) or entry and [now[0], now[1].decode()] != entry:
        return [f'後始末の rm の知らせの行が固定と違う: 固定 {entry}・旧版 {now}'], False
    if entry is None:
        return [], False
    where, line = now
    want = rust_line(line)
    if where == 'stderr':
        lines = rust.masked.stderr.split(b'\n')
        hits = [index for index, text in enumerate(lines) if base.mask_pids(text)[0] == want]
        if len(hits) != 1:
            return [f'Rust の後始末の rm の知らせの行が 1 つでない: {want!r}'], True
        pid = base.mask_pids(lines[hits[0]])[1][0]
        lines[hits[0]] = line.replace(b'<pid>', b'%5d' % pid)
        rust.masked.stderr = b'\n'.join(lines)
        return [], True
    for key, (kind, mode, value) in list(rust.tree.items()):
        if key.endswith('/' + where) and isinstance(value, bytes) and value.count(want) == 1:
            rust.tree[key] = (kind, mode, value.replace(want, line))
            rust.masked = base.mask_side(case, rust.run.root, rust)
            return [], True
    return [f'Rust の {where} に、後始末の rm の知らせの行が 1 つでない: {want!r}'], True


# -- 1 つのケース --

@dataclasses.dataclass
class Result(run.Result):
    path: str = None         # 旧版が通った道
    utf8: bool = False       # python3 の子だけを C.UTF-8 にした旧版と比べた
    split: bool = False      # そのうち、件の環境のままの旧版が違う終わり方をした
    trace: str = None        # 旧版の python3 だけの文を外した件の種類(外す文が在ったとき)
    seconds: float = 0.0


def unbound_iso(case, side):
    """ISO-8859 系で、旧版が 273 行か 713 行の長い変数名で落ちる形(認めた差。C の旧版と比べる)。"""
    return side.returncode == 1 and run.UNBOUND.findall(side.stderr) in ([b'273'], [b'713']) and rev.bash_codeset(case).startswith('ISO-8859')


def in_c(case, root):
    """同じ入力を C で流した旧版。子の環境の地域設定だけを、件の値へ戻す。"""
    side = flow_side(rev.in_c_locale(case), root, True, forced=case.python == 'real')
    names = [name.encode() for name in (*rev.LOCALE_VARIABLES, 'LOCPATH')]
    own = [e for e in base.case_entries(case, root, True) if e.split(b'=', 1)[0] in names]
    for record in (r for items in side.records.values() for r in items):
        record['env'] = [e for e in record['env'] if e.split(b'=', 1)[0] not in names] + own
    side.run.given = [e for e in side.run.given if e.split(b'=', 1)[0] not in names] + own
    return side


def broken_problems(case, root):
    """動かない python3 の旧版: 終了値 10 と決まった文で止まり、stdout は空。"""
    side = flow_side(case, root, True)
    if side.returncode != 10 or side.stdout or BROKEN_TEXTS[case.python] not in side.stderr:
        return [f'動かない python3 の旧版の終わり方が違う: {side.returncode}・{side.stdout[:80]!r}・{side.stderr[-400:]!r}']
    return []


def split_problems(case, own, forced):
    """文字コードの設定だけの差: 件の環境のままの旧版は、「取り出せない」と書いて止まるか、同じ stdout で終わる(終了値は、後始末の
    道具が信号で死ぬ件だけ 10 でない)。"""
    if own.returncode == forced.returncode and own.stdout == forced.stdout:
        return [], False
    if not own.stdout and b'[parse-failed]' in own.stderr and (own.returncode == 10 or case.dying):
        return [], True
    return [f'件の環境のままの旧版が、終了値 10 でも、同じ stdout でもない: {own.returncode}・{own.stdout[:200]!r}・{own.stderr[-300:]!r}'], True


def sized(case, root):
    """書ける大きさの上限を、この根の長さから決めたケース。"""
    if case.fsize_line is not None:
        case = dataclasses.replace(case, fsize=rev.line_offset(case, root), fsize_line=None)
    if case.fsize_at is not None:
        case = dataclasses.replace(case, fsize=run.size_at(case, root), fsize_at=None)
    if case.room is not None:
        note = f'NOTE: ログ: {root}/{base.FIRST_LOG}\n'.encode()
        case = dataclasses.replace(case, fsize=base.NEARLY + len(note) + case.room)
    return case


def legacy_side(case, root, result):
    """比べる相手の旧版を流す。(比べるケース, 旧版の側, 間に合わなかった理由)。"""
    result.accepted = result.utf8 = result.split = False
    result.trace = None
    if case.python in BROKEN:
        result.problems += broken_problems(case, root)
        case = dataclasses.replace(case, python='real')
    old = run.one_side(case, root, True)
    reason = run.lateness(case, old)
    if reason is None and unbound_iso(case, old):
        result.accepted = True
        old = in_c(case, root)
        reason = run.lateness(case, old)
    elif reason is None and case.other_utf8 and old.records.get('python3'):
        result.utf8, own = True, old
        old = flow_side(case, root, True, forced=True)
        reason = run.lateness(case, old)
        if reason is None:
            found, result.split = split_problems(case, own, old)
            result.problems += found
            if unbound_iso(case, old):
                result.accepted = True
                old = in_c(case, root)
                reason = run.lateness(case, old)
    if reason is None:
        result.path = path_of(old)
        if case.trace and without_python(old.stderr, case.trace) != old.stderr:
            result.trace = case.trace
        if case.code is not None and old.returncode != case.code:
            result.problems.append(f'旧版の終了値が、ケースの狙った {case.code} でない: {old.returncode}')
    return case, old, reason


def run_case(case, root, expected=None):
    """旧版と Rust を流して比べる。expected は、Mac の固定期待の 1 件(旧版を流さない)。"""
    begin, result, reasons, rust = time.monotonic(), Result([]), [], None
    try:
        if case.only:
            result.problems = run_only(case, root)
            return result
        case = sized(case, root)
        for limit in case.ladder or (None,) * 3:
            now_case = case.at(limit) if limit else case
            result.problems = []
            old = reference = reason = None
            if expected is None:
                now_case, old, reason = legacy_side(now_case, root, result)
                if reason is None and base.needs_reference(now_case, old):
                    reference = run.one_side(dataclasses.replace(now_case, stderr='pipe'), root, True)
                    reference = reference if str(OLD).encode() in reference.stderr else None
            label = '旧版'
            if reason is None:
                rust = run.one_side(now_case, root, False, old.run.left if old else expected['run']['left'])
                reason, label = run.lateness(now_case, rust), 'Rust'
                early = reason and run.hasty(now_case, rust)
                if early:
                    result.problems = [f'Rust だけが早く終わった: {early}({reason})']
                    return result
            if reason is not None:
                reasons.append(reason)
                result.late += 1
                result.kinds = [*result.kinds, run.late_kind(label, reason)]
                continue
            if old is None:
                rust = run.at_first(case, limit, rust)
                entry, found = restored(now_case, root, expected, rust)
                result.problems += found
                old = run.fixed_side(entry, root, rust)
                run.sort_fixed_removals(rust)
            if now_case.dying:
                result.problems += run.died_problems(old.run.died, rust.run.died)
                if now_case.dying.tool == 'rm':
                    found, admitted = match_notice(now_case, old, rust)
                    result.problems += found
                    result.noticed = '後始末の rm' if admitted else None
            result.problems += base.compare_sides(now_case, root, old, rust, reference, compare_tools)
            if old.timed_out or rust.timed_out:
                return result
            result.problems += empty_stdout(now_case, rust, 'Rust')
            if result.accepted:
                result.problems += run.left_problems(old.run.left, rust.run.left)
            if isinstance(old.run, Run):
                result.problems += empty_stdout(now_case, old, '旧版') + run.early_problems(now_case, old, '旧版')
                if old.run.input_free != rust.run.input_free:
                    result.problems.append(f'本体が死んだ後、標準入力の読み口がすぐに無くなったか: 旧版 {old.run.input_free}・Rust {rust.run.input_free}')
            result.problems += run.memory_problems(now_case, rust.run) + run.early_problems(now_case, rust, 'Rust')
            result.problems += run.short_problems(now_case, old, rust)
            result.slower = run.slowness(now_case, old, rust)
            if expected is None:
                result.entry = run.fixed_entry(case, root, run.at_first(case, limit, old))
            return result
        result.problems = [f'用意が最後まで間に合わない: {reasons}']
    except base.Mismatch as error:
        result.problems = [str(error)]
    except Exception:  # noqa: BLE001  比較器の誤りもケースの不合格として出す
        result.problems = [f'比較器の例外: {traceback.format_exc()[-1500:]}']
    finally:
        result.seconds = time.monotonic() - begin
        base.remove_root(root)
    return result


run.run_case = run_case


# -- Rust だけの期待 --

def run_only(case, root):
    """Rust だけを流し、決まった期待と比べる。"""
    side = run.one_side(case, root, False)
    problems = ['時間切れ(Rust)'] if side.timed_out else []
    problems += side.masked.problems + empty_stdout(case, side, 'Rust')
    if any(side.records.get(tool) for tool in NEVER) or (root / 'stop/python3-launched').exists():
        problems.append(f'Rust が起動してはいけない道具を起動した: {sorted(side.records)}')
    if side.run.left:
        problems.append(f'終わった後に残ったプロセス: {side.run.left}')
    if case.stop and side.marks != [f'stop-{case.point}']:
        problems.append(f'止めた地点が違う: 期待 {case.point}・{side.marks}')
    if case.expect:
        return problems + case.expect(side, root, False)
    want = load_json(RUST_EXPECTED).get('cases', {}).get(case.name)
    if want is None:
        return problems + ['手で決めた期待が無い(rust_expected.json に足す)']
    return problems + only_problems(case, root, side, want) + target_problems(root)


def only_seen(root, side):
    """手で決めた期待と比べる形: 終了値・stdout・stderr・ログの全文・ほかに変わったエントリ。"""
    before, after = side.masked.initial, side.masked.tree
    changed = {key: list(after[key]) if key in after else None for key in sorted({*before, *after}) if before.get(key) != after.get(key)}
    log = changed.pop(base.FIRST_LOG, None)
    folders = {key for key in changed if base.FIRST_LOG.startswith(key + '/')}
    text = (side.masked.texts or {}).get(base.FIRST_LOG, b'')
    return {'returncode': side.returncode, 'stdout': base.to_fixed_text(side.masked.stdout, root), 'stderr': base.to_fixed_text(side.masked.stderr, root),
            'log': base.to_fixed_text(text, root) if log else None, 'changed': {key: value for key, value in changed.items() if key not in folders},
            'jq': len(side.records.get('jq', []))}


def only_problems(case, root, side, want):
    got = only_seen(root, side)
    return [f'{key} が、手で決めた期待と違う: 期待 {want.get(key)!r:.500}・Rust {got[key]!r:.500}' for key in got if got[key] != want.get(key)]


# ---- 群の道具 ----

def pack(value):
    return json.dumps(value, ensure_ascii=False).encode('utf-8', 'surrogatepass')


ISSUE = {'file': 'a.ts', 'line': 3, 'category': '規約', 'severity': 'minor', 'description': '名前', 'suggestion': '直す'}
CHANGES = {'verdict': 'CHANGES_REQUESTED', 'issues': [ISSUE]}
APPROVED = {'verdict': 'APPROVED', 'issues': []}
GOOD = b'```json\n' + pack(CHANGES) + b'\n```\n'
BARE = dict(python=None, jq=False)      # どちらも無い土台
JQ = dict(python=None)                  # jq だけの土台


def adder(cases, group, **common):
    def add(label, args=VALID, **kw):
        cases.append(ReviewCase(group, label, args, **{**common, **kw}))
    return add


def says(data, *more):
    """本実行が data を出す台本(16 進の 1 行)。"""
    return {'run': text_of(out(data), *more)}


def does(*commands, data=GOOD, tail=()):
    """本実行が、出力の後にファイルを変える台本。"""
    return {'run': text_of(out(data), *map(sh, commands), *tail)}


HEX_LINE = re.compile('^(out|err|fill [0-9]+ [0-9]+) ([0-9a-f]+)$', re.M)


def adapt_script(text, flag=b'--sandbox', value=b'read-only'):
    """implement-agent の比較の台本を、この比較の形にする: 読み取り専用の値・一時フォルダの置き場。"""
    def change(found):
        data = bytes.fromhex(found[2]).replace(b'workspace-write', b'read-only')
        return f'{found[1]} {data.replace(b"--sandbox", flag).replace(b"read-only", value).hex()}'
    return HEX_LINE.sub(change, text).replace('/implement-*', '/tmp.*')


LOCALE_NAMES = {'ja_JP.eucJP': 'eucjp', 'en_US.ISO-8859-1': 'iso1'}
UNEXPECTED = '想定外の失敗'


def adapt(case, runner='codex', **kw):
    """check_implement_agent_run.py のケースを、同じ名前・同じ信号・同じ時点のまま、この比較のケースにする。"""
    values = {f.name: getattr(case, f.name) for f in dataclasses.fields(run.RunCase)}
    flag, value = FLAGS[runner]
    acts = {stage: adapt_script(text, flag, value) for stage, text in (case.acts or {}).items()}
    env = dict(case.env or {})
    if env.get('LC_ALL') in LOCALE_NAMES:
        env.update(rev.loc(LC_ALL=LOCALE_NAMES[env['LC_ALL']]))
    label = case.label.replace('保護領域', '一時フォルダ')
    if UNEXPECTED in label:
        # この区間の想定外の失敗は、どちらも無い道の最後の `cat` で起こす。
        acts = {stage: ''.join(line + '\n' for line in text.splitlines() if "rm '@R/p.md'" not in line) for stage, text in acts.items()}
        acts.update(does(f'rm {TMP}/raw.txt', data=b'RAW\n'))
        kw = {**BARE, **kw}
    args = [runner if a == 'codex' else a for a in case.args]
    values.update(label=label if runner == 'codex' else f'{label}[{runner}]', acts=acts or None, env=env or None, args=args, notice=None,
                  twin=None, kind=None, like=None)
    return ReviewCase(**{**values, **kw})


def adapted(make, skip=(), **kw):
    return [adapt(case, **kw) for case in make() if not any(re.search(word, case.label) for word in skip)]


def bare(case, tail='-どちらも無い'):
    return dataclasses.replace(case, label=case.label + tail, **BARE)


# ---- 引き継ぎ・引数・起動 ----

def inherited_names():
    return load_json(INHERITED)


PROBE_TEXT = 'ping と 1 語だけ返答してください。'.encode()


def kept_argv(case, body):
    """ランナーを起動する引数の全部(段階 → 並び)。既定表のランナーは決まった並びで、上書きは、書いた語の {prompt} を本文に替えた並び。"""
    command = rev.last_value(case.args, b'--command')
    if command is None:
        words = [b'codex', b'exec', *FLAGS['codex'], b'{prompt}']
    else:
        words = base.b(command).split()
        words += [] if b'{prompt}' in words else [b'{prompt}']
    fill = lambda text: [text if word == b'{prompt}' else word for word in words]
    # 既定表に無いランナーは、ヘルプを見ない。
    return {**({b'help': [b'codex', b'--help']} if command is None else {}), b'probe': fill(PROBE_TEXT), b'run': fill(body)}


def kept_expect(case):
    """旧版の結果が毎回同じとは限らない件(R4X-4 で決めた期待と比べる件)を、最後まで流した Rust の期待。"""
    def check(side, root, legacy):
        want = rev.load_expected()[case.name]
        length, digest = want['prompt']['length'], want['prompt']['sha256']
        problems = [] if side.returncode == 0 and json.loads(side.stdout or b'null') == CHANGES else [f'指摘を返して終わらない: {side.returncode}・{side.stdout[:200]!r}']
        stderr = base.to_fixed_text(side.masked.stderr, root)
        problems += [] if stderr == want['stderr'] else [f'stderr が期待と違う: {want["stderr"]!r}・{stderr!r}']
        records = side.records.get('codex', [])
        body = next((a for r in records if r['point'] == b'run' for a in r['argv'] if len(a) == length and hashlib.sha256(a).hexdigest() == digest), None)
        if body is None:
            problems.append('本実行の引数に、期待した本文が無い')
        else:
            found, wanted = [(r['point'], r['argv']) for r in records], list(kept_argv(case, body).items())
            problems += [] if found == wanted else [f'ランナーの起動の並びか引数が期待と違う: 期待 {wanted!r:.500}・Rust {found!r:.500}']
        # 変わった物は、起動の前と同じ名前・種類・mode だけ(一時フォルダは残らない)。中身が変わるのはログだけ。
        kind = lambda tree: {key: value and list(value[:2]) for key, value in tree.items()}
        got = rev.tree_changes(side)
        if kind(got) != kind(want['tree']):
            problems.append(f'残った物が期待と違う: 期待 {kind(want["tree"])!r:.400}・Rust {kind(got)!r:.400}')
        logs = {key: value[2] for key, value in want['tree'].items() if value and value[0] == 'file'}
        for key, digest in logs.items():
            text = (side.masked.texts or {}).get(key, b'')
            ends = [at + 1 for at, byte in enumerate(text) if byte == 10]
            if not any(hashlib.sha256(text[:end]).hexdigest() == digest for end in ends):
                problems.append(f'ログ {key!a} の始めが、起動の前の期待と違う')
        return problems
    return check


def group_inherited():
    """R4X-4 の比較で境界に届くケースの全部を、最後まで流す。"""
    names = inherited_names()
    known = {case.name: case for case in rev.every_case()}
    fields = [f.name for f in dataclasses.fields(rev.Case)]
    cases = []
    for name in (*names['cases'], *names['kept']):
        case = known[name]
        values = {field: getattr(case, field) for field in fields}
        values.update(group='引き継ぎ', label=name, expect=None, repeat=1, twin=None, kept=False, mirrors=(), copy_wc=False)
        if name in names['kept']:
            cases.append(ReviewCase(**{**values, 'only': True, 'expect': kept_expect(case), 'jq': True}))
            continue
        found = ReviewCase(**values, code=0 if name not in names['ends'] else names['ends'][name])
        cases.append(found)
        path = (case.env or {}).get('PATH', '@OBS:/usr/bin:/bin')
        if case.raw_env is None and '/usr/bin:/bin' in str(path) and not any(base.b(a).strip(b'0') == b'' and a for a in case.args):
            env = {**(case.env or {}), 'PATH': path.replace('/usr/bin:/bin', '@R/obs/nt')}
            cases.append(dataclasses.replace(found, group='引き継ぎ(道 2)', road=2, env=env))
    return cases


def read_only_argv(side, root, legacy):
    """起動した引数に、判定した並びの読み取り専用のフラグが在り、本文は 1 つの引数である。"""
    problems = []
    for record in side.records.get('codex', []):
        if record['point'] in (b'probe', b'run'):
            argv, pairs = record['argv'], [b' '.join(pair) for pair in FLAGS.values()] + [b'--ro']
            joined = b'\0'.join(argv).replace(b'\0', b' ', len(argv))
            if not any(pair in joined for pair in pairs):
                problems.append(f'起動した引数に読み取り専用のフラグが無い: {argv[:6]!r}')
    return problems


def group_arguments():
    cases = []
    add = adder(cases, '引数', expect=read_only_argv, code=0)
    room = 100000 - len(rev.SCHEMA) - 2
    prompts = {'ふつう': b'hello\n', '-で始まる': b'- item\nx\n', '--で始まる': b'--help\n', '改行': b'a\n\nb\n\n\n', '空白': b' \t x  \n',
               '引用符': b'a"b\'c$(x)`y`\\\n', '切れた字': b'a\xe3\x81\nb\xe3', '不正なバイト': b'\xff\xfe x\n', 'NUL': b'a\0b\n', '付与ブロックつき': b'body\n\n' + rev.SCHEMA + b'\n',
               '日本語': 'こんにちは。指摘を\n返す\n'.encode(), '上限ちょうど': b'a' * room, '{prompt}の字': b'x {prompt} y\n'}
    models = (('', ()), ('+model', ('--model', 'gpt-5')), ('+空のmodel', ('--model', '')))
    for label, data in prompts.items():
        setup = rev.layout(prompt=data)
        for runner in KNOWN:
            for name, more in models:
                add(f'{runner}{name}[{label}]', ['--runner', runner, *VALID[2:], *more], setup=setup)
        for name, command in (('{prompt}', 'foo --ro {prompt}'), ('途中の{prompt}', 'foo {prompt} --ro --x'), ('-p={prompt}', 'foo --ro -p={prompt}'),
                              ('--prompt={prompt}', 'foo --prompt={prompt} --ro'), ('末尾に足す', 'foo --ro'), ('2つの{prompt}', 'foo --ro {prompt} {prompt}')):
            add(f'上書き {name}[{label}]', rev.over(command, dry=False), setup=setup)
    for name, more in models:
        add(f'上書き 値つきのフラグ{name}', rev.over('foo --mode ask {prompt}', '--mode ask', *more, dry=False))
        add(f'上書き =の形のフラグ{name}', rev.over('foo --mode=ask {prompt}', '--mode ask', *more, dry=False), expect=None)
    add('上書き env の下', rev.over('env A=b foo --ro {prompt}', dry=False))
    for label in ('-で始まる', '末尾に足す', '改行', '上限ちょうど'):
        data = prompts.get(label, b'x\n')
        add(f'道2[{label}]', rev.over('foo --ro', dry=False), setup=rev.layout(prompt=data), road=2)
        add(f'道2 codex[{label}]', setup=rev.layout(prompt=data), road=2)
    undecided = [case.name for case in cases if rev.cut_prompt(case) or rev.cut_backslash(case)]
    if undecided:
        raise AssertionError(f'旧版の結果が決まらない本文を入れた: {undecided}')
    return cases


GONE = 'プロンプト|プロンプトのファイル'


def catalog(texts):
    """UTF-8 の翻訳ファイル(.mo)の中身。"""
    items = sorted((key.encode(), value.encode()) for key, value in {'': 'Content-Type: text/plain; charset=UTF-8\n', **texts}.items())
    index = body = b''
    for column in (0, 1):
        for item in items:
            index += struct.pack('<2I', len(item[column]), 28 + 16 * len(items) + len(body))
            body += item[column] + b'\0'
    return struct.pack('<7I', 0x950412de, 0, len(items), 28, 28 + 8 * len(items), 0, 0) + index + body


def group_startup():
    base.SCRIPT_NAMES, run.VARIABLES = (), script_variables()
    cases = adapted(run.group_startup, skip=('^E2BIG',))
    base_cases = [case for case in cases if case.label.startswith('変数の名前')]
    cases += [dataclasses.replace(case, label=f'{case.label}-{name}', **kw) for case in base_cases for name, kw in (('jq', JQ), ('どちらも無い', BARE))]
    add = adder(cases, '起動')
    for road in (1, 2):
        for label, value, dirs in (('相対', 'reltmp', ('work/reltmp',)), ('..を含む', '@R/work/../tmp', ()), ('コロン', '@R/st:ate', ('st:ate',)),
                                   ('空白', '@R/a b', ('a b',)), ('symlink', '@R/tlink', ())):
            links = {'tlink': '@R/tmp'} if label == 'symlink' else None
            add(f'TMPDIR[{label}]-道{road}', road=road, env={'TMPDIR': value, **({'PATH': run.ROAD_2} if road == 2 else {})}, code=0,
                setup=rev.layout(dirs=dirs, links=links))
        path = {'PATH': run.ROAD_2} if road == 2 else {}
        add(f'TMPDIR[無い]-道{road}', road=road, env={'TMPDIR': '@R/none', **path}, code=20)
        add(f'TMPDIR[書けない]-道{road}', road=road, setup=rev.layout(modes={'tmp': 0o555}), code=20)
        add(f'TMPDIR[ファイル]-道{road}', road=road, env={'TMPDIR': '@R/p.md', **path}, code=20)
    for name in ('jautf8', 'eucjp'):
        add(f'TMPDIR[無い]-{name}', env={'TMPDIR': '@R/none', **rev.loc(LC_ALL=name)}, code=20)
    # 文字コードは ASCII で、失敗の文の訳に、Rust の中では ASCII へ変えられない字(é)がある。Rust も `mktemp` を起動する。
    # glibc は、`.` で始まる LANGUAGE をそのままパスに使うので、根の下に置いた訳を読ませられる。
    add('TMPDIR[無い]-ASCIIへ変えられない訳', code=20, setup=rev.layout(files={'lang/LC_MESSAGES/libc.mo': catalog({'No such file or directory': 'absent é'})}),
        env={'TMPDIR': '@R/none', 'LANG': 'C', 'LC_MESSAGES': 'ja_JP.UTF-8', 'LANGUAGE': '../../..@R/lang'}, launches=('mktemp',))
    for runner in KNOWN[1:]:
        for road in (1, 2):
            add(f'{runner}-道{road}', ['--runner', runner, *VALID[2:]], road=road, code=0)
    colon = "'@R/st:ate'/tmp.*/raw.txt"
    for label, command, tail in (('消す', f'rm {colon}', ()), ('消す-失敗', f'rm {colon}', ('exit 4',)), ('読めない', f'chmod 000 {colon}', ())):
        for name, kw in (('python3', {}), ('どちらも無い', BARE)):
            add(f'コロンのあるTMPDIRのraw.txt[{label}]-{name}', env={'TMPDIR': '@R/st:ate', **({'PATH': run.ROAD_2} if kw else {})},
                setup=rev.layout(dirs=('st:ate',)), acts=does(command, tail=tail), **kw)
    return cases


def script_variables():
    """旧版の bash の部分が代入する変数の名前(python3 の本文は除く)。"""
    lines = OLD.read_text(encoding='utf-8').split('\n')
    start = next(i for i, line in enumerate(lines) if line.endswith("<<'PY'"))
    text = '\n'.join(lines[:start] + lines[lines.index('PY', start):])
    names = set(re.findall(r'(?m)(?:^|[ ;(])([A-Za-z_][A-Za-z_0-9]*)=', text)) | set(rev.VARIABLES)
    return tuple(sorted(name for name in names if name not in ('IFS', 'PATH', 'HOME', 'LC_ALL', 'LINENO', 'TMPDIR', 'PWD')))


# 土台 → `LINENO` と一緒に受け継ぐ名前。`review_agent/variables.rs` の、環境を作り直す行の決め方の枝 1 つにつき 1〜2 件を選んだ。
# `gemini-jq` は、プローブの出力を読まないランナーなので、前の区間で決まった行が `jq` まで残る。`EUC-JP` では、`mktemp`・`rm` なども起動する。
SHOWN_LINES = {
    'gemini-jq-道1': ('PIN_LABEL', 'pd_seg', 'pd_expect', 'ol_path', 'LOG_FILE', 'rt_rc', 'rt_start', 'CHILD_PID', 'rc', 'help_rc', 'TMP_DIR', 'PR_VAL', 'PR_SRC',
                      'NORM_OUT', 'RAW_VERDICT'),
    'gemini-jq-道2': ('pd_child', 'rt_secs', 'rt_start', 'rc', 'help_rc', 'PR_VAL'),
    'gemini-jq-新しい置き場-道1': ('pd_child', 'LOG_FILE'), 'gemini-jq-在る置き場-道1': ('pd_seg', 'pd_child'), 'codex-jq-道1': ('PR_VAL', 'rt_rc'),
    'EUC-JP-道1': ('rt_rc',), 'EUC-JP-失敗-道1': ('rc', 'rt_start'), 'EUC-JP-TERM-道1': ('kt_pid', 'CHILD_PID'), 'EUC-JP-TERM-道2': ('kt_pid', 'CHILD_PID')}


def group_lines():
    """`LINENO` と、旧版の変数 1 つを受け継いだときに、子に見える行の番号。

    入れない形: 道 2 の `rt_pid`(値も行も、混んだ回に旧版の側で揺れる)と、経過時間で見分ける道 1 の時間切れの後(秒の境目で揺れる)。"""
    cases = []
    add = adder(cases, 'LINENO と変数')
    for ground, names in SHOWN_LINES.items():
        road = int(ground[-1])
        kw = JQ if '-jq-' in ground else {}
        args = VALID if not ground.startswith('gemini') else ['--runner', 'gemini', *VALID[2:]]
        if '置き場' in ground:
            args = [*args, '--log-file', 'logs/a/x.md' if '新しい' in ground else 'logs/x.md']
            kw = {**kw, 'setup': rev.layout(dirs=() if '新しい' in ground else ('work/logs',))}
        if '失敗' in ground:
            kw = {**kw, 'acts': {'run': text_of('exit 3')}}
        if 'TERM' in ground:
            kw = {**kw, 'acts': {'run': OBEY}, 'plan': ((run.plan_when(road, 'run'), 'TERM', False),)}
        for name in names:
            env = {'LINENO': 'x', name: 'v', **({'PATH': run.ROAD_2} if road == 2 else {}), **(rev.loc(LC_CTYPE='eucjp') if ground.startswith('EUC') else {})}
            add(f'{ground}+{name}', args, road=road, env=env, code=143 if 'TERM' in ground else 8 if '失敗' in ground else 0, **kw)
    return cases


# ---- ランナーの区間(R4X-3 と同じ入力) ----

def group_help():
    cases = adapted(run.group_help)
    for runner in KNOWN[1:]:
        cases += adapted(run.group_help, skip=('時間切れ-2回目', '時間切れ-1回目-道2'), runner=runner)
    return cases


def group_probe():
    cases = adapted(run.group_probe)
    texts = {'stderr': {'probe': text_of(out(b'pong\n'), err(b'OpenAI Codex v1.2.3\nmodel: gpt-x\n'))},
             'stdout': {'probe': text_of(out(b'OpenAI Codex v1.2.3\nmodel: gpt-x\n'))}}
    add = adder(cases, 'プローブ', code=0)
    for label, acts in texts.items():
        for runner in KNOWN[1:]:
            add(f'{runner}のモデル[{label}]', ['--runner', runner, *VALID[2:]], acts=acts)
        add(f'上書きのモデル[{label}]', rev.over(dry=False), acts=acts)
    return cases


def group_run():
    cases = adapted(run.group_run)
    return cases + [bare(case) for case in cases if case.label.startswith('生出力') or case.label in ('同時に書く', 'stderrだけ')]


def group_deadline():
    return adapted(run.group_deadline)


def group_signals():
    return adapted(run.group_signals)


def group_killed():
    return adapted(run.group_killed)


def group_swaps():
    cases = adapted(run.group_swaps, skip=(r'^プロンプト\[', '^コロンのある', '相対のXDG'))
    add = adder(cases, '走行中の差し替え')
    logs = {'改名': f"mv '{LOG}' '@R/work/moved.md'", 'symlink': f"mv '{LOG}' '@R/work/moved.md'; ln -s '@R/work/moved.md' '{LOG}'",
            'ハードリンク': f"ln '{LOG}' '@R/work/second.md'", '消す': f"rm '{LOG}'", '別のファイル': f"rm '{LOG}'; echo fake >'{LOG}'",
            'フォルダ': f"rm '{LOG}'; mkdir '{LOG}'"}
    for label, command in logs.items():
        for name, kw in (('python3', {}), ('jq', JQ), ('どちらも無い', BARE)):
            add(f'ログ[{label}]-指摘を返す-{name}', acts=does(command), code=0, **kw)
    for name, command in (('消す', f'rm {TMP}/raw.txt'), ('読めない', f'chmod 000 {TMP}/raw.txt'), ('フォルダ', f'for d in {TMP}; do rm "$d/raw.txt"; mkdir "$d/raw.txt"; done'),
                          ('中身を替える', f"for f in {TMP}/raw.txt; do printf '{{\"verdict\":\"APPROVED\"}}' >\"$f\"; done")):
        for label, kw in (('python3', {}), ('jq', JQ), ('どちらも無い', BARE)):
            add(f'raw.txt[{name}]-指摘を返す-{label}', acts=does(command), **kw)
    return cases


def group_same_file():
    cases = adapted(run.group_same_file)
    return [bare(case, '') if 'stdoutの' in case.label else case for case in cases]


def group_big():
    return adapted(run.group_big, skip=(r'^プロンプト\[',))


def group_locale():
    cases = adapted(run.group_locale, skip=('^wcの文', '^プロンプトが消えた', '^catの文-消えた', '^dirnameの出力にNUL'))
    cases += [dataclasses.replace(case, label=case.label.replace('[eucJP]', '[ISO-8859-1]'), env={**(case.env or {}), **rev.loc(LC_ALL='iso1')})
              for case in cases if case.label.endswith('[eucJP]') or '[eucJP]' in case.label]
    add = adder(cases, '地域設定')
    settings = {'C': {'LC_ALL': 'C'}, 'C.UTF-8': {'LC_ALL': 'C.UTF-8'}, 'ja_JP.UTF-8': {'LC_ALL': 'ja_JP.UTF-8'}, 'eucJP': rev.loc(LC_ALL='eucjp'),
                'ISO-8859-1': rev.loc(LC_ALL='iso1'), '入っていないLC_ALL': {'LC_ALL': rev.BAD}}
    texts = {'日本語の指摘': GOOD, 'ASCIIの指摘': pack({'verdict': 'APPROVED', 'issues': [{'file': 'a'}]}), '指摘なし': pack(APPROVED), '列挙値でないverdict': pack({**CHANGES, 'verdict': '要修正'}),
             '見つからない': b'none\n', '深い': b'[' * 995, 'フェンスの前後に日本語': 'はい\n'.encode() + GOOD + 'です\n'.encode()}
    for name, env in settings.items():
        for label, data in texts.items():
            for tail, kw in (('python3', {}), ('jq', JQ), ('どちらも無い', BARE)):
                add(f'{label}-{tail}[{name}]', acts=says(data), env={**env, **({'PATH': run.ROAD_2} if kw else {})}, **kw)
        add(f'{UNEXPECTED}[{name}]', acts=does(f'rm {TMP}/raw.txt'), env={**env, 'PATH': run.ROAD_2}, code=20, **BARE)
        add(f'最後のcatの失敗[{name}]', stop=('out-cat', None), swap=lambda root: os.unlink(tmp_of(root) / 'normalized.json'), env=env,
            acts=says(pack(APPROVED)), code=20)
    # 行頭の全角空白の後ろに囲みの印がある形。mawk の旧版は囲みと見なさず、python3 の旧版と同じ判定になる(gawk の旧版だけが違う。設計の「認めた差」)。
    plain, asked = json.dumps(APPROVED, ensure_ascii=False, separators=(',', ':')), json.dumps(CHANGES, ensure_ascii=False, separators=(',', ':'))
    fences = {'始まりの行がJSONの全部': f'はい\n\u3000```{plain}\n```\n', '始まりの行の後に別の判定': f'はい\n\u3000```{plain}\n```\n{asked}\n',
              '終わりの行の後に別の判定': f'```json\n無し\n\u3000```{plain}\n{asked}\n'}
    for name in ('C.UTF-8', 'ja_JP.UTF-8'):
        for label, text in fences.items():
            for tail, kw in (('python3', {}), ('jq', JQ)):
                add(f'全角空白の囲み-{label}-{tail}[{name}]', acts=says(text.encode()), env={**settings[name], **({'PATH': run.ROAD_2} if kw else {})}, code=10 if '別の' in label else 0, **kw)
    return cases


def group_faults():
    cases = adapted(run.group_faults)
    cases += [bare(case) for case in cases if case.stdout != 'file' and case.fsize_at is None]
    add = adder(cases, '書き込みの故障')
    big = pack({'verdict': 'CHANGES_REQUESTED', 'issues': [{**ISSUE, 'line': n} for n in range(400)]})
    for name, kw in (('python3', {}), ('jq', JQ), ('どちらも無い', BARE)):
        for stream in ('devfull', 'closed'):
            add(f'大きい指摘-stdout{stream}-{name}', acts=says(big), stdout=stream, **kw)
            add(f'大きい指摘-stdout{stream}-PIPE無視-{name}', acts=says(big), stdout=stream, ignore=(signal.SIGPIPE,), **kw)
    # 一時フォルダに新しいファイルを作れない・在るファイルに書けない。
    lock = f'for d in {TMP}; do chmod 500 "$d"; done'
    add('一時フォルダに書けない-python3', acts=does(lock), trace='書き込み', code=1)
    add('一時フォルダに書けない-jq', acts=does(lock), code=1, **JQ)
    enveloped = pack({'result': '\n```json\n' + pack(CHANGES).decode() + '\n```\n'})
    inputs = {'指摘': pack(CHANGES), '封筒': enveloped, 'フェンス': GOOD, '見つからない': b'x {"a":1} y\n', '深い': b'[' * 995}
    for mode in ('444', '000'):
        for road, kw, files in (('python3', {}, PYTHON_FILES), ('jq', JQ, JQ_FILES)):
            for file in files:
                for label, data in inputs.items():
                    if road == 'python3' and label == '封筒' or road == 'jq' and label == '深い':
                        continue
                    add(f'{file}が書けない[{mode}]-{label}-{road}', trace='書き込み' if road == 'python3' and file == 'raw_verdict.txt' else None,
                        acts=does(f'for d in {TMP}; do echo old >"$d/{file}"; chmod {mode} "$d/{file}"; done', data=data), **kw)
    # 普通のファイルを先に置いた形(中身は残らない。jq.err だけは後ろへ足す)。
    for road, kw, files in (('python3', {}, PYTHON_FILES), ('jq', JQ, JQ_FILES)):
        for file in files:
            for label, data in inputs.items():
                add(f'{file}を先に置く-{label}-{road}', acts=does(f'for d in {TMP}; do head -c 9000 /dev/zero | tr "\\0" z >"$d/{file}"; done', data=data), **kw)
    # ログより後に作る、大きいファイルだけが、書ける大きさの上限に当たる。
    many = pack({'verdict': 'CHANGES_REQUESTED', 'issues': [{'file': 'a'}] * 4000})
    for ignored in ((), (signal.SIGXFSZ,)):
        tail = '-XFSZ無視' if ignored else ''
        for size in (100000, 150000, 262144):
            add(f'正規化の結果が上限[{size}]{tail}-python3', acts=says(many), fsize=size, core1=True, ignore=ignored, stdout='pipe', stderr='pipe', trace='書き込み')
            add(f'正規化の結果が上限[{size}]{tail}-jq', acts=says(many), fsize=size, core1=True, ignore=ignored, stdout='pipe', stderr='pipe', **JQ)
    return cases


# 読むファイルが無い最後の `cat` だけ(引数の無い 104 行の `cat` は本物へ渡す)。
LAST_CAT = '[ -n "$1" ] && [ ! -e "$1" ] && [ ! /proc/self/fd/2 -ef /dev/null ]'
NOT_HERE = ('^罠の前-grep', '^罠の後-wc', r'正常\(dry-run\)', '^mktempが送る信号')


def group_notices():
    cases = []
    for case in run.group_notices():
        if any(re.search(word, case.label) for word in NOT_HERE):
            continue
        last = case.label.startswith('罠の後-cat') or case.stop and case.stop[0] == 'out-cat'
        found = adapt(case, **(BARE if last else {}))
        if case.dying and case.dying.guard and 'workspace-write' in case.dying.guard:
            found = dataclasses.replace(found, dying=dataclasses.replace(case.dying, guard=case.dying.guard.replace('workspace-write', 'read-only')))
        if last and found.dying:
            found = dataclasses.replace(found, dying=dataclasses.replace(found.dying, guard=LAST_CAT))
        cases.append(found)
    add = adder(cases, '知らせの行', core1=True)
    main = 'read -r a b c d e MAIN rest </proc/$$/stat'
    for name in ('USR1', 'ALRM'):
        add(f'mktempが送る信号[{name}]', env=rev.loc(LC_ALL='eucjp'), one_cpu=True,
            dying=run.Dying('mktemp', None, before=f'{main}; "$REAL" "$@"; {run.WAITING % "$MAIN"}; kill -{name} $MAIN'))
    for name in run.SIX:
        add(f'最後のcat[{name}]', env=rev.loc(LC_ALL='eucjp'), acts=does(f'rm {TMP}/raw.txt'), dying=run.Dying('cat', name, LAST_CAT), **BARE)
        add(f'mktempが死ぬ[{name}]', env=rev.loc(LC_ALL='eucjp'), dying=run.Dying('mktemp', name))
    return cases


# ---- 正規化 ----

PYTHON_FILES = ('normalized.json', 'raw_verdict.txt')
JQ_FILES = ('picked.json', 'raw_verdict.txt', 'names.txt', 'normalized.json', 'inner.txt', 'inner.json', 'inner.json.defence', 'raw.json', 'raw.json.defence', 'jq.err')


def text(value):
    return pack(value).decode('utf-8', 'surrogatepass')


def shapes():
    """道に依らない、ランナーの出力の代表(名前 → バイト列)。"""
    found = {'そのまま': pack(CHANGES), '指摘なし': pack(APPROVED), 'フェンス': GOOD, '言語の無いフェンス': b'```\n' + pack(CHANGES) + b'\n```\n',
             '前後に文': b'see:\n' + GOOD + b'done\n', '文の中の裸のJSON': b'result: ' + pack(CHANGES) + b' end\n', '2つのフェンス': b'```json\n{"a":1}\n```\nx\n' + GOOD,
             '閉じないフェンス': b'```json\n' + pack(CHANGES) + b'\n', '字下げしたフェンス': b'  ```json\n' + pack(CHANGES) + b'\n  ```\n', '1行のフェンス': b'```json ' + pack(CHANGES) + b'```',
             '4つの`': b'````json\n' + pack(CHANGES) + b'\n````\n', '空のフェンス': b'``````\n' + pack(CHANGES), '空白だけのフェンス': b'```json \n\n```\n' + GOOD,
             '複数行のJSON': json.dumps(CHANGES, ensure_ascii=False, indent=4).encode(), 'CRLF': GOOD.replace(b'\n', b'\r\n'), 'CR': GOOD.replace(b'\n', b'\r'),
             'BOM': b'\xef\xbb\xbf' + pack(CHANGES), '空': b'', '改行だけ': b'\n\n', 'JSONでない': b'no issues found\n', '途中で切れた': pack(CHANGES)[:-9], 'verdictの無い辞書': b'{"a":1}\n',
             '配列': pack([CHANGES]), '配列の2つ目': pack([{'a': 1}, CHANGES]), 'JSONL': b'{"type":"start"}\n' + pack(CHANGES) + b'\n{"type":"end"}\n', '2つの指摘': pack(CHANGES) + b'\n' + pack(APPROVED),
             '2つの指摘-1行': pack(APPROVED) + pack(CHANGES), '数だけ': b'42\n', '文字列だけ': b'"x"\n', 'null': b'null\n', '見本が先': b'{"verdict":"APPROVED|CHANGES_REQUESTED","issues":[]}\n' + pack(CHANGES),
             '波かっこが多い': b'{{{}}} {x} ' + pack(CHANGES) + b' }{', '文字列の中の波かっこ': pack({'verdict': 'APPROVED', 'issues': [{'description': 'a } b { c }}'}]}),
             'NUL': b'\0' + pack(CHANGES) + b'\0', '中のNUL': pack(APPROVED)[:5] + b'\0' + pack(APPROVED)[5:], '不正なUTF-8': pack(CHANGES).replace('名前'.encode(), b'\xff\xe3\x81\xc0'),
             '重複の鍵': b'{"verdict":"APPROVED","issues":[{"file":"a","file":"b"}],"verdict":"CHANGES_REQUESTED"}', '改行の無い終わり': pack(CHANGES), 'タブと空白': b'\t ' + pack(CHANGES) + b' \t\n',
             '\\uの字': json.dumps(CHANGES).encode(), '絵文字': pack({'verdict': 'APPROVED', 'issues': [{'description': '😀字'}]}), 'エスケープ': b'{"verdict":"APPROVED","issues":[{"file":"a\\u0000\\u001f\\u007f\\n\\t\\"\\\\\\/b"}]}',
             'U+2028': pack({'verdict': 'APPROVED', 'issues': [{'file': '\u2028\u00a0\u3000x'}]}), 'シングルクォート': b"{'verdict':'APPROVED'}", '余分なカンマ': b'{"verdict":"APPROVED","issues":[],}', '注釈': b'{"verdict":"APPROVED"/*x*/}'}
    for key in ('result', 'response', 'output', 'text', 'content', 'message', 'stdout', 'other'):
        found[f'封筒[{key}]'] = pack({'a': 1, key: text(CHANGES)})
        found[f'封筒の中が辞書[{key}]'] = pack({key: CHANGES})
        found[f'封筒の中がフェンス[{key}]'] = pack({key: 'はい\n' + GOOD.decode()})
    found.update({'封筒2重': pack({'result': text({'result': text(CHANGES)})}), '封筒の順': pack({'other': text(APPROVED), 'result': text(CHANGES)}), '封筒が数': pack({'result': 3}), '封筒がnull': pack({'result': None, 'response': text(CHANGES)}),
                  '封筒が空': pack({'result': '', 'text': text(CHANGES)}), '封筒がfalse': pack({'result': False, 'output': text(CHANGES)}), '封筒が配列': pack({'content': [{'type': 'text', 'text': text(CHANGES)}]}),
                  '封筒の配列': pack([{'type': 'x'}, {'type': 'result', 'result': text(CHANGES)}]), '封筒のJSONL': b'{"type":"x"}\n' + pack({'result': GOOD.decode()}) + b'\n', '封筒の中が文': pack({'result': 'none'}),
                  '封筒の中が閉じない': pack({'result': text(CHANGES)[:-3]}), '封筒の中が複数行': pack({'result': 'a\n{\n "verdict": "APPROVED",\n "issues": []\n}\nb {'}), '封筒2つ': pack({'result': 'x'}) + b'\n' + pack({'result': text(CHANGES)}),
                  '辞書の入れ子3段': pack({'a': {'b': {'c': CHANGES}}}), '辞書の入れ子6段': pack({'a': {'b': {'c': {'d': {'e': {'f': CHANGES}}}}}}), '配列の入れ子': pack([[[[[[CHANGES]]]]]]), '文の後の封筒': b'log\n' + pack({'result': text(CHANGES)})})
    verdicts = {'小文字': 'approved', '混ざった字': 'Changes_Requested', '別の語': 'LGTM', '空': '', '前後の空白': ' APPROVED ', '末尾の改行': 'APPROVED\n', '末尾の改行-別の語': 'ok\n\n', '改行だけ': '\n', '日本語': '承認',
                '長いs': 'change\u017f_requested', '合字st': 'changes_reque\ufb06ed', '合字ſt': 'changes_reque\ufb05ed', 'ß': 'ß', 'null': None, 'true': True, 'false': False, '0': 0, '1': 1, '-0.0': -0.0, '1.5': 1.5,
                '配列': ['APPROVED'], '辞書': {'a': 1}, 'NUL': 'APPROVED\0', '中のNUL': 'a\0b', '引用符': "a'b\"c", '制御字': 'a\x01\x1b[0m', '長い': 'v' * 3000, '見本': 'APPROVED|CHANGES_REQUESTED'}
    for label, value in verdicts.items():
        found[f'verdict[{label}]'] = pack({'verdict': value, 'issues': []})
        found[f'verdict[{label}]-指摘あり'] = pack({'verdict': value, 'issues': [ISSUE]})
    found.update({'verdictの鍵が無い': pack({'issues': [ISSUE]}), 'verdictの鍵が無い-空': pack({'issues': []}), 'issuesの鍵が無い': pack({'verdict': 'APPROVED'}), 'issuesの鍵が無い-別の語': pack({'verdict': 'x'})})
    lists = {'null': None, '辞書': {'0': ISSUE}, '文字列': 'x', '数': 3, 'false': False, '文字列の列': ['a', 'b'], '混ざった列': [1, None, 'x', [ISSUE], ISSUE, {}], '空の辞書の列': [{}, {}], '入れ子の列': [[ISSUE]]}
    for label, value in lists.items():
        found[f'issues[{label}]'] = pack({'verdict': 'CHANGES_REQUESTED', 'issues': value})
        found[f'issues[{label}]-別の語'] = pack({'verdict': 'x', 'issues': value})
    values = {'0': 0, '-0.0': -0.0, '空の列': [], '空の辞書': {}, '空の字': '', 'false': False, 'true': True, 'null': None, '数': 12, '小数': 1.5, '列': [1, 'a', None, True], '辞書': {'b': 1, 'a': [2]}, '日本語の列': ['字']}
    for label, value in values.items():
        found[f'欄[{label}]'] = pack({'verdict': 'CHANGES_REQUESTED', 'issues': [{key: value for key in ISSUE}]})
        found[f'欄[{label}]の代わり'] = pack({'verdict': 'CHANGES_REQUESTED', 'issues': [{'file': value, 'path': 'p.ts', 'description': value, 'issue': 'i', 'suggestion': value, 'fix': 'f', 'severity': value, 'line': value}]})
    found.update({'代わりの鍵だけ': pack({'verdict': 'CHANGES_REQUESTED', 'issues': [{'path': 'p', 'issue': 'i', 'fix': 'f'}]}), '余分な鍵': pack({'verdict': 'APPROVED', 'issues': [{**ISSUE, 'z': 1}], 'extra': 1})})
    return found


def pairs():
    """返答の形の組(番号 → バイト列)。"""
    more, empty = {**APPROVED, 'issues': [ISSUE]}, {**CHANGES, 'issues': []}
    line = lambda *values: b'\n'.join(map(pack, values))
    fenced = lambda *values: b''.join(b'```json\n' + pack(value) + b'\n```\n' for value in values)
    inner = lambda *values: fenced(*values).decode()
    twice = lambda first, second: b'{"result":' + first + b',"result":' + second + b'}'
    quoted = json.dumps(inner(CHANGES), ensure_ascii=False)
    space, digit, fence = b'\\"verdict\\"\\u3000: \\"verdict\\"\\u00a0: ', b'\\\\u\\u0030041 \\\\u\\u0030041', b'\n```\n'
    fill, cut = lambda data, size: data + b'x' * (size - len(data)), b'\xf0\\\\u0022verdict\\\\u0022: '
    wide = lambda note: b'{"verdict":"APPROVED","issues":[],"z":"' + note + b'"}'
    items = [line(APPROVED, APPROVED), fenced(APPROVED, APPROVED), fenced(CHANGES, CHANGES), line(APPROVED, CHANGES), fenced(APPROVED, CHANGES), fenced(CHANGES, APPROVED), line(CHANGES) + b'\n' + fenced(APPROVED), line(APPROVED) + b'\n' + fenced(CHANGES),
             pack(CHANGES)[:-1] + b',}\n' + pack(APPROVED), fenced(APPROVED) + pack(CHANGES)[:60], fenced(APPROVED) + b'{"issues":[{"file":"a"', line({'message': inner(APPROVED)}, {'result': inner(CHANGES)}), pack({'response': inner(APPROVED), 'output': inner(CHANGES)}),
             line(APPROVED, more), fenced(APPROVED, more), line(APPROVED, empty), pack({**APPROVED, 'details': CHANGES}), pack({**APPROVED, 'details': [[{'a': CHANGES}]]}), pack(inner(APPROVED)),
             b'{"verdict":"CHANGES_REQUESTED","verdict":"APPROVED","issues":[]}', b'{"verdict":"APPROVED","verdict":"CHANGES_REQUESTED","issues":[]}', b'{"verdict":"APPROVED","issues":[{"file":"a"}],"issues":[]}', b'{"\\u0076erdict":"CHANGES_REQUESTED","verdict":"APPROVED","issues":[]}',
             twice(quoted.encode(), pack(inner(APPROVED))), pack({'result': '{"verdict":"CHANGES_REQUESTED","verdict":"APPROVED","issues":[]}'}), twice(quoted.replace('\\"', '\\u0022').encode(), pack(inner(APPROVED))), twice(quoted.replace('": ', '"\\u0020\\u003a').replace('":', '"\\u003A').encode(), pack(inner(APPROVED))),
             b'{"result":' + quoted.replace('\\"', '\\u0022').encode() + b'}', pack({'a': inner(APPROVED), 'item': {'content': [{'text': inner(CHANGES)}]}}), line({'item': {'content': [{'text': inner(CHANGES)}]}}, {'a': inner(APPROVED)}), pack({'item': {'content': [{'type': 'text', 'text': text(APPROVED)}]}}),
             pack({**CHANGES, 'issues': [{**ISSUE, 'description': '`{"verdict":"APPROVED","issues":[]}` "verdict": x'}]}), pack({'result': inner({**CHANGES, 'issues': [{**ISSUE, 'description': '{"verdict":"APPROVED"} x'}]})}), 'f() { x }\n'.encode() + fenced(CHANGES), b'the verdict: "verdict"\n' + fenced(APPROVED),
             b'{"verdict":"CHANGES REQUESTED","issues":[]}', b'{"verdict":"NG","issues":["a"]}', b'{"verdict":"APPROVED","issues":{"file":"a"}}', b'"verdict": x\n' + pack(APPROVED), pack(APPROVED) + b'\n"issues" :', b'{"a":"\\u0041"}\n' + pack(APPROVED), b'{"verdict":"APPROVED","issues":[],"z":"\\u0041\\u005c"}',
             b'{"verdict":"CHANGES_REQUESTED","verdict":"APPROVED","issues":[],"z":"' + space[:-len(space) // 2] + b'"}', b'{"verdict":"APPROVED","issues":[{"file":"a"}],"issues":[],"z":"' + digit + b'"}',
             wide(space) + b'\n' + pack(CHANGES), twice(pack(text(CHANGES)), pack(wide(space).decode())), twice(pack(text(CHANGES)), pack(wide(digit).decode())), wide(digit) + b'\n' + pack(CHANGES),
             b'{"verdict":"CHANGES_REQUESTED","verdict"' + fence + b':"APPROVED","issues":[]}', b'{"verdict":"APPROVED","issues":[{"file":"a"}],"issues"' + fence + b':[]}', b'{"verdict"' + fence + b':"APPROVED","issues"' + fence + b':[]}\n' + pack(CHANGES),
             pack(CHANGES) + b'\n' + pack({'result': '{"verdict"' + fence.decode() + ':"APPROVED","issues"' + fence.decode() + ':[],"\\"verdict"' + fence.decode() + ':1,"z":"\\"verdict\\":"}'}),
             fill(b'{"verdict":"CHANGES_REQUESTED","verdict":"APPROVED","issues":[],"z":"', 4093) + b'\xf0\\"verdict\\": "}',
             pack(CHANGES) + b'\n' + fill(fill(b'{"result":"{\\"verdict\\":\\"APPROVED\\",\\"issues\\":[],\\"z\\":\\"', 4093 - len(pack(CHANGES)) - 1) + cut, 8189 - len(pack(CHANGES)) - 1) + cut + b'\\"}"}',
             pack(CHANGES) + b'\n' + pack({'result': '{"verdict"\0\n:"APPROVED","issues"\0\n:[],"\\"verdict"\0\n:1,"z":"\\"verdict\\":"}'}), pack({'result': '{"verdict":"APPROVED","issues":[{"file":"a","description":"b\0c"}]}'})]
    return {f'返答の形[{number:02d}]': data for number, data in enumerate(items, 1)}


NUMBERS = ('0', '-0', '1', '-1', '007', '1.0', '1.10', '-0.0', '0.1', '1e2', '1E+2', '1e-7', '1.5e300', '1e400', '-1e400', '1e16', '1e17', '123456789012345678', '9007199254740993', '12345678901234567890123',
           '0.30000000000000004', '1.7976931348623157e308', '5e-324', '1e-400', '100000000000000000000.0', '1.', '.5', '+1', '1e', '--1', 'NaN', 'nan', 'Infinity', '-Infinity', '0x10', '1_0')
ENVELOPE = pack({'result': GOOD.decode()})


def numbers():
    found = {}
    for value in NUMBERS:
        found[f'数[{value}]'] = f'{{"verdict":"CHANGES_REQUESTED","issues":[{{"line":{value},"file":{value}}}]}}'.encode()
        found[f'verdictが数[{value}]'] = f'{{"verdict":{value}}}'.encode()
    return found


def nest(open_, close, count, leaf=''):
    return open_ * count + leaf + close * count


def depths():
    """深さの境目(988〜997 段 × 場所)。"""
    found = {}
    for n in range(988, 998):
        square, curly = nest('[', ']', n), nest('{"a":', '}', n, '1')
        places = {'全文[': square, '全文{': curly, '閉じない[': '[' * n, '閉じない{': '{"a":' * n, '文の後{': 'x ' + curly, '文の後[': 'x ' + square, '文の後の閉じない{': 'x ' + '{"a":' * n,
                  'フェンス[': f'```json\n{square}\n```', 'フェンス{': f'```\n{curly}\n```', '封筒[': text({'result': square}), '封筒{': text({'result': curly}), '封筒の文の後{': text({'text': 'x ' + curly}),
                  '封筒2重[': text({'result': text({'result': square})}), '封筒2重の文の後{': text({'result': text({'result': 'x ' + curly})}), '配列の封筒[': text([{'result': square}]), '深い封筒の配列': text({'a': {'b': [{'result': square}]}}),
                  '葉NaN': nest('[', ']', n, 'NaN'), '文の後の葉NaN': 'x ' + nest('{"a":', '}', n, 'NaN'), '葉の誤り': nest('[', ']', n, '1 1'), '葉の制御字': nest('[', ']', n, '"\x01"'), '葉の\\x': nest('[', ']', n, '"\\x"'),
                  '文の後の葉の誤り': 'x ' + nest('{"a":', '}', n, '1 1'), '葉x': nest('[', ']', n, 'x')}
        for key in ('line', 'file', 'verdict'):
            deep = nest('[', ']', n - 3, '1e400' if key == 'line' else '')
            places[f'{key}の値'] = f'{{"verdict":{deep}}}' if key == 'verdict' else f'{{"verdict":"CHANGES_REQUESTED","issues":[{{"{key}":{deep}}}]}}'
        places['封筒のlineの値'] = text({'result': f'{{"verdict":"APPROVED","issues":[{{"line":{nest("[", "]", n - 5)}}}]}}'})
        found.update({f'{n}段[{place}]': value.encode() for place, value in places.items()})
    # 封筒の入れ子で、呼出履歴の途中の行が変わる。
    for label, value in {'辞書の中': {'a': {'b': '@'}}, '列の中': [['@']], '交ざる': {'a': [{'b': '@'}]}, '封筒2つ': {'x': 'none', 'result': '@'}}.items():
        found[f'呼出履歴[{label}]'] = text(value).replace('@', '[' * 1100).encode()
    found['1100段'], found['3000段'] = b'[' * 1100, b'[' * 3000
    return found


SURROGATES = {'d800': '\\ud800', 'dc80': '\\udc80', 'dcff': '\\udcff', 'dc7f': '\\udc7f', 'dfff': '\\udfff', '逆の並び': '\\udc00\\ud800', '正しい組': '\\ud83d\\ude00', '続けて2つ': '\\ud800\\ud801', '組の後': '\\ud83d\\ude00\\ud800'}


def surrogates():
    found = {}
    for label, value in SURROGATES.items():
        found[f'サロゲート[{label}]-verdict'] = f'{{"verdict":"{value}","issues":[]}}'.encode()
        found[f'サロゲート[{label}]-file'] = f'{{"verdict":"CHANGES_REQUESTED","issues":[{{"file":"a{value}b"}}]}}'.encode()
        found[f'サロゲート[{label}]-lineの鍵'] = f'{{"verdict":"APPROVED","issues":[{{"line":{{"{value}":1}}}}]}}'.encode()
        found[f'サロゲート[{label}]-余分な所'] = f'{{"verdict":"APPROVED","issues":[],"z":"{value}"}}'.encode()
    return found


PYTHON_ENV = {'PYTHONINTMAXSTRDIGITS=0': ('PYTHONINTMAXSTRDIGITS', '0'), 'PYTHONINTMAXSTRDIGITS=640': ('PYTHONINTMAXSTRDIGITS', '640'), 'PYTHONINTMAXSTRDIGITS=639': ('PYTHONINTMAXSTRDIGITS', '639'),
              'PYTHONINTMAXSTRDIGITS=abc': ('PYTHONINTMAXSTRDIGITS', 'abc'), 'PYTHONHASHSEED=0': ('PYTHONHASHSEED', '0'), 'PYTHONHASHSEED=random': ('PYTHONHASHSEED', 'random'), 'PYTHONHASHSEED=x': ('PYTHONHASHSEED', 'x'),
              'PYTHONUNBUFFERED=1': ('PYTHONUNBUFFERED', '1')}
# 旧版は python3 に -I -B を付けるので、PYTHON で始まるほかの変数も効かない。Rust はどれも見ない。
IGNORED_ENV = ('PYTHONIOENCODING=latin-1', 'PYTHONIOENCODING=ascii:strict', 'PYTHONIOENCODING=x', 'PYTHONUTF8=0', 'PYTHONUTF8=1', 'PYTHONUTF8=x', 'PYTHONCOERCECLOCALE=0', 'PYTHONCOERCECLOCALE=warn',
               'PYTHONWARNINGS=error', 'PYTHONOPTIMIZE=2', 'PYTHONHOME=/no/such', 'PYTHONPATH=/no/such', 'PYTHONDEVMODE=1', 'PYTHONVERBOSE=1', 'PYTHONINSPECT=1', 'PYTHONDEBUG=1', 'PYTHONMALLOC=debug',
               'PYTHONMALLOC=x', 'PYTHONTRACEMALLOC=1', 'PYTHONTRACEMALLOC=x', 'PYTHONFAULTHANDLER=1', 'PYTHONPROFILEIMPORTTIME=1', 'PYTHONNOUSERSITE=1', 'PYTHONUSERBASE=/no/such', 'PYTHONPLATLIBDIR=x',
               'PYTHONPYCACHEPREFIX=/no/such', 'PYTHONWARNDEFAULTENCODING=1', 'PYTHONDONTWRITEBYTECODE=1')
SECOND_ROAD = '-道2'


def second_road(cases, names):
    """道 2 の写し(Mac の固定期待になる分)。"""
    return [dataclasses.replace(case, label=case.label + SECOND_ROAD, road=2, env={**(case.env or {}), 'PATH': run.ROAD_2}) for case in cases if names(case)]


def group_python():
    cases = []
    add = adder(cases, 'Python の道')
    for label, data in {**shapes(), **pairs(), **numbers()}.items():
        add(label, acts=says(data))
    for label, data in {**depths(), **surrogates()}.items():
        add(label, acts=says(data))
    for name in ('dc80', 'd800', 'dcff'):
        for locale in ('ja_JP.UTF-8', 'C.UTF-8'):
            add(f'サロゲート[{name}]-file[{locale}]', acts=says(surrogates()[f'サロゲート[{name}]-file']), env={'LC_ALL': locale}, utf8=locale.startswith('ja'))
    for size in (4299, 4300, 4301):
        for label, value in (('整数', '7' * size), ('負の整数', '-' + '7' * size), ('小数', '7' * size + '.5'), ('指数', '7' * size + 'e1')):
            data = f'{{"verdict":"CHANGES_REQUESTED","issues":[{{"line":{value}}}]}}'.encode()
            add(f'{size}桁の{label}', acts=says(data))
            add(f'{size}桁の{label}の後に指摘', acts=says(data + b'\n' + pack(APPROVED)))
    for label, (name, value) in PYTHON_ENV.items():
        for size in (600, 641, 4301):
            add(f'{label}-{size}桁', acts=says(f'{{"verdict":"CHANGES_REQUESTED","issues":[{{"line":{"7" * size}}}]}}'.encode()), env={name: value})
    for item in IGNORED_ENV:
        name, _, value = item.partition('=')
        for label, data, code in (('日本語の指摘', pack(CHANGES), 0), ('指摘なし', '指摘は無い\n'.encode(), 10)):
            add(f'{item}-{label}', acts=says(data), env={name: value}, code=code)
    # 大きい入力(旧版の時間がかかる形は小さくする)。
    fill = lambda count, unit, *more: {'run': text_of(f'fill 1 {count} {unit.hex()}', *map(out, more))}
    add('大きい-{だけ', acts=fill(250000, b'{'))
    add('大きい-900段の辞書×100行', acts=says(((nest('{"a":', '}', 900, '1') + '\n') * 100).encode()))
    add('大きい-文の後に指摘', acts=fill(200000, b'line of text\n', GOOD))
    add('大きい-コード風', acts=fill(25000, b'if (a) { b(); } else c();              \n'))
    add('大きい-JSONL', acts=fill(20000, b'{"type":"event","id":12345,"data":"abcdefg"}\n', pack(CHANGES)))
    add('大きい-指摘3000件', acts=says(pack({'verdict': 'CHANGES_REQUESTED', 'issues': [{**ISSUE, 'line': n} for n in range(3000)]})))
    add('大きい-閉じないフェンス', acts={'run': text_of(out(b'```'), f'fill 1 20000 {b"x ".hex()}', out(pack(APPROVED)))})
    deep = [case for case in cases if case.label.startswith('大きい')]
    return cases + second_road(cases, lambda case: case not in deep and not (case.env or case.utf8))


def random_text(source):
    """乱数で作ったランナーの出力。"""
    def value(depth):
        kind = source.randrange(9 if depth < 3 else 6)
        if kind < 2:
            return source.choice(['a', '', '字', 'x\ny', '}', '{', '```', '\u017f', 'APPROVED', 'approved', '\u0085', '😀', '\0'])
        if kind < 4:
            return source.choice([0, 1, -1, 10 ** 20, 1.5, -0.0, 1e300, 1e-9, 3])
        if kind < 6:
            return source.choice([None, True, False])
        if kind < 8:
            return [value(depth + 1) for _ in range(source.randrange(4))]
        return {source.choice(['a', 'result', 'file', 'line', 'issues', 'text', 'verdict']): value(depth + 1) for _ in range(source.randrange(4))}

    def issue():
        keys = ('file', 'path', 'line', 'category', 'severity', 'description', 'issue', 'suggestion', 'fix', 'z')
        return {key: value(1) if source.random() < 0.5 else 'v' for key in source.sample(keys, source.randrange(len(keys)))}

    def answer():
        verdict = source.choice(['APPROVED', 'CHANGES_REQUESTED', 'approved'] if source.random() < 0.9 else ['x', '', None, value(1)])
        issues = value(1) if source.random() < 0.05 else [issue() if source.random() < 0.95 else value(1) for _ in range(source.randrange(4))]
        found = {'verdict': verdict, 'issues': issues}
        for key in list(found):
            if source.random() < 0.04:
                del found[key]
        return found

    def rendered(item):
        data = json.dumps(item, ensure_ascii=source.random() < 0.4, indent=source.choice([None, None, 2]))
        return data[:source.randrange(len(data) + 1)] if source.random() < 0.08 else data

    parts, given = [], answer()
    for _ in range(source.randrange(1, 4)):
        body = rendered((given if source.random() < 0.8 else answer()) if source.random() < 0.6 else value(0))
        for _ in range(source.choice([0, 0, 1, 1, 2])):
            body = rendered({source.choice(['result', 'response', 'message', 'text', 'k']): body} if source.random() < 0.8 else [body])
        wrap = source.randrange(6)
        parts.append(body if wrap < 2 else f'```json\n{body}\n```' if wrap < 4 else f'```{body}```' if wrap == 4 else f'文 {body} end')
    data = source.choice(['\n', '', ' ', '\r\n', 'x\n', '```\n']).join(parts).encode('utf-8', 'surrogatepass')
    if source.random() < 0.08:
        at = source.randrange(len(data) + 1)
        data = data[:at] + source.choice([b'\xff', b'\0', b'\xe3\x81', b'\xef\xbb\xbf', b'`', b'"', b'}']) + data[at:]
    return data


RANDOM_COUNT, RANDOM_SEED = 3000, 20261228


def group_random():
    source, cases = random.Random(RANDOM_SEED), []
    add = adder(cases, 'Python の道(乱数)')
    for number in range(RANDOM_COUNT):
        data = random_text(source)
        # 旧版の `$(cat …)` は bash の側の動きなので、乱数でも C.UTF-8 と未設定の両方を通す。
        add(f'{number:04d}', acts=says(data), env={'LC_ALL': 'C.UTF-8'} if number % 2 else None)
    return cases


def group_broken():
    cases = []
    add = adder(cases, '動かない python3', code=0)
    for name in BROKEN:
        add(name, python=name)
        add(f'{name}-指摘なし', python=name, acts=says(pack(APPROVED)))
    return cases


DYING_JQ = {'選び': '[ "$1" = -s ]', 'verdict': '[ "$1" = -r ] && [ "$2" != -s ]', '写像': '[ "${1#-}" = "$1" ]', '封筒': '[ "$1" = -r ] && [ "$2" = -s ]', '形の確かめ': '[ "$1" = -e ]'}


def group_jq():
    cases = []
    add = adder(cases, 'jq の道', **JQ)
    for label, data in {**shapes(), **pairs(), **numbers(), **surrogates()}.items():
        add(label, acts=says(data))
    for n in (250, 256, 257, 258, 994, 9998, 10000, 10001):
        add(f'{n}段', acts=says(nest('[', ']', n).encode()))
        add(f'{n}段の辞書の値', acts=says(f'{{"verdict":"CHANGES_REQUESTED","issues":[{{"line":{nest("[", "]", n)}}}]}}'.encode()))
    blocks = {'行の途中から': b'a {"verdict":"APPROVED"} b', '2つの塊': b'{"a":1}\n{"verdict":"APPROVED"}', '閉じが先': b'} }\n{"verdict":"APPROVED"}', '文字列の中の閉じ': b'x {"verdict":"a}","issues":[]}', '複数行': b'x\n{\n"verdict":\n"APPROVED"\n}\ny',
              'フェンスだけの行': b'```\n```\n```json\n{"verdict":"APPROVED"}\n```', 'タブのフェンス': b'\t```json\n{"verdict":"APPROVED"}\n\t```', '縦タブのフェンス': b'\v```\nx {"verdict":"APPROVED"}', '行の中の```': b'a ``` b {"verdict":"APPROVED"}',
              '途中のNUL': b'x\0y {"verdict":"APPROVED"}\n', '塊の中のNUL': b'x {"verdict":\0"APPROVED"}\n', '塊の中の不正なバイト': b'x {"verdict":"\xff\xe3\x81"}\n', '改行の無い終わり': b'x\n{"verdict":"APPROVED"', 'CRLFの塊': b'x\r\n{"verdict":"APPROVED"}\r\n',
              '空の行': b'\n\n{\n\n"verdict":"APPROVED"}\n', '長い行': b'x' * 70000 + b'{"verdict":"APPROVED"}'}
    for label, data in blocks.items():
        add(f'塊[{label}]', acts=says(data))
        add(f'封筒の中の塊[{label}]', acts=says(pack({'result': data.decode('utf-8', 'replace')})))
    add('大きい-指摘3000件', acts=says(pack({'verdict': 'CHANGES_REQUESTED', 'issues': [{**ISSUE, 'line': n} for n in range(3000)]})))
    add('大きい-文の後に指摘', acts={'run': text_of(f'fill 1 50000 {b"line of text".hex()}0a', out(GOOD))})
    for label, data in (('指摘', pack(CHANGES)), ('封筒', ENVELOPE), ('文の中', GOOD)):
        for kind, guard in DYING_JQ.items():
            if kind == '封筒' and label == '指摘':
                continue
            for name in ('KILL', 'TERM', 'SEGV', 'INT', 'HUP'):
                add(f'jqが死ぬ-{kind}[{name}]-{label}', acts=says(data), core1=True, dying=run.Dying('jq', name, guard))
            for before, tail in (('exit 5', '終了値5'), ('echo "jq: error: x" >&2; exit 1', '文を出して終了値1'), (':', '何も出さずに成功'), ('echo "[1"', '壊れた出力で成功'), ('"$REAL" "$@"; exit 4', '正しい出力の後に終了値4')):
                add(f'jqが失敗-{kind}[{tail}]-{label}', acts=says(data), dying=run.Dying('jq', None, guard, before))
    add('ふつう-道2', acts=says(ENVELOPE), road=2)
    add('jqが実行できない', acts=says(GOOD), tools=lambda root: ((root / 'obs/bin/jq').unlink(), (root / 'obs/bin/jq').write_text('#!/no/such\n'), (root / 'obs/bin/jq').chmod(0o755)))
    return cases


def group_fake_jq():
    """決まった答えを返す偽の jq。Mac の固定期待にも使う。"""
    cases = []
    add = adder(cases, '偽の jq', road=2, python=None)
    good, norm = (0, pack(APPROVED) + b'\n'), (0, json.dumps(APPROVED, indent=2).encode() + b'\n')
    word = (0, b'APPROVED\n')
    none, bad = (0, b''), (5, b'')
    chains = {'1回で選ぶ': (good, word, norm, (0, b'true\n')), '元のverdictが別の語': (good, (0, b'ok\n'), norm, (0, b'true\n')), '元のverdictが空': (good, (0, b'\n'), norm, (0, b'true\n')), '元のverdictが失敗': (good, bad, norm, (0, b'true\n')),
              '形の確かめが失敗': (good, word, norm, (1, b'false\n')), '写像が失敗': (good, word, bad, none, none), '写像が空': (good, word, none, none, none), '選びが空-封筒が空': (none, none, none),
              '選びが失敗-封筒が失敗': (bad, bad, bad), '封筒から': (none, (0, GOOD), good, word, norm, (0, b'true\n')), '封筒に塊が無い': (none, (0, b'text\n'), none), '封筒の後に全文から': (none, (0, GOOD), bad, good, word, norm, (0, b'true\n')),
              '全文から': (bad, bad, good, word, norm, (0, b'true\n')), '全部が失敗': (bad, (0, GOOD), bad, bad)}
    for label, answers in chains.items():
        add(label, jq=answers, acts=says(GOOD))
    return cases


def held_cat(point):
    """グループへの信号が届く時に、両方の側に `cat` の子が居る形。"""
    if point == 'block-cat':
        return {'hold': 'open', 'swap': raw_fifo, 'acts': says(GOOD)}
    if point == 'out-cat':
        many = {'verdict': 'CHANGES_REQUESTED', 'issues': [ISSUE] * 2000}      # パイプの容量より大きい
        return {'hold': 'write', 'stdout': 'pipe', 'acts': says(pack(many))}
    if point == 'norm-cat':
        return {'hold': 'fork'}
    return {}


def raw_fifo(root):
    path = tmp_of(root) / 'raw.txt'
    path.unlink()
    os.mkfifo(path)


def group_nothing():
    cases = []
    add = adder(cases, 'どちらも無い', **BARE)
    texts = {'空': b'', 'NUL': b'a\0b\0', '改行なし': b'tail', 'JSON': pack(CHANGES), 'フェンス': GOOD, '不正なバイト': b'\xff\xe3\x81\n', '改行だけ': b'\n\n'}
    for road in (1, 2):
        for label, data in texts.items():
            add(f'{label}-道{road}', acts=says(data), road=road, code=0)
        big = {'run': text_of('fill 1 100000 ' + b'0123456789abcdef\n'.hex())}
        add(f'大きい-道{road}', acts=big, road=road, code=0)
        for stream in ('devfull', 'closed', 'pipe', 'devnull'):
            for label, acts in (('短い', says(b'RAW\n')), ('大きい', big), ('空', says(b''))):
                add(f'{label}-stdout{stream}-道{road}', acts=acts, stdout=stream, road=road)
                if stream == 'closed':
                    add(f'{label}-stdout{stream}-PIPE無視-道{road}', acts=acts, stdout=stream, ignore=(signal.SIGPIPE,), road=road)
        add(f'stderrがdevfull-道{road}', acts=says(b'RAW\n'), stderr='devfull', road=road)
        add(f'stderrがclosed-道{road}', acts=says(b'RAW\n'), stderr='closed', road=road)
    for point in ('block-cat', 'out-cat'):
        for name in ('TERM', 'HUP', 'INT'):
            for who, whole in run.WHO.items():
                held = held_cat(point) if whole else {'acts': says(GOOD)}
                add(f'途中の信号-{point}[{name}]-{who}', stop=(point, name), stop_group=whole, **held)
    return cases


# ---- 正規化の途中 ----

def replace_raw(kind):
    def swap(root):
        path = tmp_of(root) / 'raw.txt'
        if kind == '読めない':
            path.chmod(0)
        elif kind == '中身を替える':
            path.write_bytes(pack(APPROVED))
        else:
            path.unlink()
            if kind == 'フォルダ':
                path.mkdir()
            elif kind == '別のファイル':
                path.write_bytes(pack(APPROVED))
    return swap


def group_middle():
    cases = []
    add = adder(cases, '正規化の途中')
    plain = {'help': text_of(out('は--sandboxは read-only\n'.encode())), 'subhelp': text_of(out(b'none\n'))}
    for name in ('TERM', 'HUP', 'INT'):
        for who, whole in run.WHO.items():
            for point in ('timeout-check', 'mktemp', 'mktemp-before', 'block-cat', 'normalize', 'norm-written', 'verdict-cat', 'norm-cat', 'out-cat'):
                held = held_cat(point) if whole else {}
                add(f'python3-{point}[{name}]-{who}', stop=(point, name), stop_group=whole, trace='中断' if point in ('normalize', 'norm-written') else None, **held)
            add(f'help-grep[{name}]-{who}', stop=('help-grep', name), stop_group=whole, acts=plain, rust_grep=True)
            for label, data in (('深い', b'[' * 995), ('サロゲート', b'{"verdict":"APPROVED","issues":[{"file":"\\ud800"}]}'), ('見つからない', b'none\n')):
                add(f'python3-normalize-{label}[{name}]-{who}', stop=('normalize', name), stop_group=whole, acts=says(data), trace='中断')
            for label, data, count in (('指摘', pack(CHANGES), 4), ('封筒', ENVELOPE, 6), ('文の中', GOOD, 6), ('見つからない', b'x {"a":1}\n', 3)):
                for number in range(1, count + 1):
                    add(f'jq-{label}-{number}回目[{name}]-{who}', stop=(f'jq:{number}', name), stop_group=whole, acts=says(data), **JQ)
        for point in ('normalize', 'norm-written', 'out-cat'):
            add(f'python3-{point}[{name}]-無視', stop=(point, name), ignore=(SIGNALS[name],))
        add(f'jq-1回目[{name}]-無視', stop=('jq:1', name), ignore=(SIGNALS[name],), **JQ)
    for point in ('normalize', 'block-cat'):
        for kind in ('消す', 'フォルダ', '読めない', '中身を替える', '別のファイル'):
            add(f'{point}でraw.txtを{kind}', stop=(point, None), swap=replace_raw(kind))
    for number in (1, 2):
        for kind in ('消す', '中身を替える', '別のファイル'):
            add(f'jqの{number}回目でraw.txtを{kind}', stop=(f'jq:{number}', None), swap=replace_raw(kind), acts=says(GOOD), **JQ)
    for label, command in (('改名', base.move(base.FIRST_LOG, 'work/moved.md')), ('消す', base.remove_file(base.FIRST_LOG))):
        for point in ('block-cat', 'normalize', 'norm-cat', 'out-cat'):
            add(f'{point}でログを{label}', stop=(point, None), swap=command)
    return cases


# ---- 正規化で作るファイル ----

MADE = '正規化で作るファイル'
KINDS = {'symlink': 'ln -s "@R/work/target.txt" "$d/{0}"', 'ハードリンク': 'ln "@R/work/target.txt" "$d/{0}"', 'FIFO': 'mkfifo "$d/{0}"', 'フォルダ': 'mkdir "$d/{0}"'}
ONE = f'set -- {TMP}; [ $# = 1 ] || exit 9; d=$1; '     # 専用の TMPDIR の中の、ただ 1 つのフォルダ
TARGET = {'work/target.txt': b'keep\n', 'work/other/normalized.json': b'keep\n'}
OLD_TIME = 1_000_000_000      # 置いた先のファイルの時刻(変わらないことを確かめる)


def made_layout():
    place = rev.layout(files=TARGET)

    def setup(root):
        place(root)
        for name in TARGET:
            os.utime(root / name, (OLD_TIME, OLD_TIME))
    return setup


def target_problems(root):
    """置いた先のファイルの中身・大きさ・時刻・名前の数が、置く前と同じこと。"""
    problems = []
    for name, data in TARGET.items():
        path = root / name
        if path.exists() or path.is_symlink():
            found = path.lstat()
            if (path.read_bytes(), found.st_mtime, found.st_nlink) != (data, OLD_TIME, 1):
                problems.append(f'置いた先のファイルが変わった: {name}: {found}')
        else:
            problems.append(f'置いた先のファイルが消えた: {name}')
    return problems


def reach(file):
    """その名前のファイルを、jq の道が必ず開く入力。"""
    return ENVELOPE if file.startswith('inner') else GOOD if file.startswith('raw.json') else pack(CHANGES)


def replace_made(file, kind):
    def swap(root):
        path = tmp_of(root) / file
        path.unlink()
        if kind == 'symlink':
            path.symlink_to(root / 'work/target.txt')
        elif kind == '別のファイル':
            path.write_bytes(pack(APPROVED))
        elif kind == 'FIFO':
            os.mkfifo(path)
        elif kind == 'フォルダ':
            path.mkdir()
    return swap


def replace_folder(kind):
    """一時フォルダを、別の名前へ移して、同じパスに別の物を置く。"""
    def swap(root):
        path = tmp_of(root)
        kept = root / 'work/old'
        path.rename(kept)
        if kind == '空のフォルダ':
            path.mkdir()
        elif kind == '同じ中身のフォルダ':
            shutil.copytree(kept, path)
        elif kind == 'symlink':
            path.symlink_to(root / 'work/other')
    return swap


def drop(name):
    def swap(root):
        if name:
            (tmp_of(root) / name).unlink()
        else:
            shutil.rmtree(tmp_of(root))
    return swap


FOLDER_RAW = f'{ONE}mv "$d" "@R/work/old"; mkdir "$d"; '


def indented(value):
    return json.dumps(value, ensure_ascii=False, indent=2).encode() + b'\n'


# 道 2 の件で偽の jq が返す答え(本実行の出力 → 答えの並び)。本物の jq が同じ入力に返す答えと同じ中身を、手で決めた。
MADE_ANSWERS = {pack(value): ((0, indented([value])), (0, value['verdict'].encode() + b'\n'), (0, indented(value)), (0, b'true\n')) for value in (CHANGES, APPROVED)}
MADE_ANSWERS.update({ENVELOPE: ((0, b''), (0, GOOD + b'\n')), GOOD: ((2, b''), (2, b''))})


def group_made():
    """Rust だけの件は、道 1 と、同じ形の道 2(名前の終わりが `-道2`)の両方で流す。Mac で流すのは道 2 だけ。
    道 2 の jq の件は、Mac にも同じ物を置けるように、本物の代わりに偽の jq を使う。偽の jq は受け取った標準入力を work/jq-stdin-<回> に
    残すので、道 2 の期待には、その分が増える。"""
    cases = []
    add = adder(cases, MADE, setup=made_layout())

    def rust(label, data, acts=None, **kw):
        kw.update(acts=acts or says(data), only=True)
        add(label, **kw)
        add(label + SECOND_ROAD, road=2, **{**kw, **({'jq': MADE_ANSWERS[data]} if 'python' in kw else {})})
    for road, kw, files in (('python3', {}, PYTHON_FILES), ('jq', JQ, JQ_FILES)):
        for file in files:
            for kind, command in KINDS.items():      # ① 本実行の間に名前を置く
                rust(f'本実行の間に{file}を{kind}に-{road}', reach(file), does(ONE + command.format(file), data=reach(file)), **kw)
        # ② 書いた後に、別の物へ替える
        points = [('norm-written', 'normalized.json'), ('verdict-cat', 'raw_verdict.txt'), ('norm-cat', 'normalized.json'), ('out-cat', 'normalized.json')]
        points += [('jq:2', 'picked.json'), ('jq:3', 'picked.json'), ('jq:3', 'names.txt')] if kw else []
        for point, file in points:
            for kind in ('symlink', '別のファイル', 'FIFO', 'フォルダ'):
                rust(f'{point}で{file}を{kind}に-{road}', pack(CHANGES), stop=(point, None), swap=replace_made(file, kind), **kw)
        # ③ 書いた後に消す(旧版と比べる)。jq の道の形の確かめは、旧版の包みが止まる時に入力を開き終えているので、両方の側の
        # 4 回目の `jq` の包みで止める。開く前に消した形は、Rust の決まりだけを確かめる。
        written = 'jq:4' if kw else 'norm-written'
        for point, file in ((written, 'normalized.json'), (written, 'raw_verdict.txt'), ('norm-cat', 'normalized.json'), ('out-cat', 'normalized.json')):
            add(f'{point}で{file}を消す-{road}', stop=(point, None), swap=drop(file), acts=says(pack(CHANGES)), **kw)
            if not kw:      # jq の道は、ASCII の字だけを大文字にするので、別の語では止まる
                add(f'{point}で{file}を消す-別の語-{road}', stop=(point, None), swap=drop(file), acts=says(pack({**CHANGES, 'verdict': 'change\u017f_requested'})), **kw)
        if kw:
            for label, swap in (('normalized.jsonを消す', drop('normalized.json')), ('一時フォルダを消す', drop(None)), ('一時フォルダを別の名前へ移す', replace_folder(None))):
                rust(f'norm-writtenで{label}-{road}', pack(CHANGES), stop=('norm-written', None), swap=swap, **kw)
        # ④ 一時フォルダごと替える
        points = ['norm-written', 'verdict-cat', 'norm-cat', 'out-cat'] + (['jq:2', 'jq:3'] if kw else [])
        for point in points:
            for kind in ('空のフォルダ', '同じ中身のフォルダ', 'symlink'):
                rust(f'{point}で一時フォルダを{kind}に-{road}', pack(CHANGES), stop=(point, None), swap=replace_folder(kind), **kw)
        good = "printf '%s' '" + json.dumps(APPROVED) + "' >\"$d/raw.txt\""
        rust(f'本実行の間に一時フォルダを指摘の入ったフォルダに-{road}', pack(APPROVED), does(FOLDER_RAW + good), **kw)
        add(f'本実行の間に一時フォルダを空のフォルダに-{road}', acts=does(FOLDER_RAW + ':'), code=10, **kw)
        for label, command in (('消す', 'rm -rf "$d"'), ('別の名前へ移す', 'mv "$d" "@R/work/old"')):
            add(f'本実行の間に一時フォルダを{label}-{road}', acts=does(ONE + command), code=10, **kw)
        for point in (written, 'norm-cat', 'out-cat', *(('jq:2', 'jq:3') if kw else ())):
            add(f'{point}で一時フォルダを消す-{road}', stop=(point, None), swap=drop(None), acts=says(pack(CHANGES)), **kw)
            add(f'{point}で一時フォルダを別の名前へ移す-{road}', stop=(point, None), swap=replace_folder(None), acts=says(pack(CHANGES)), **kw)
    for file, number in (('inner.json', 3), ('raw.json', 3)):
        for kind in ('symlink', '別のファイル', 'FIFO', 'フォルダ'):
            rust(f'jq:{number}で{file}を{kind}に-jq', reach(file), stop=(f'jq:{number}', None), swap=replace_made(file, kind), **JQ)
        add(f'jq:{number}で{file}を消す-jq', stop=(f'jq:{number}', None), swap=drop(file), acts=says(reach(file)), **JQ)
    return cases


# ---- 計算の時間(Rust だけ) ----

def quick(seconds, *texts):
    def check(side, root, legacy):
        spent = side.run.exited - side.run.marks[('bye', 'run')]
        print(f'{PREFIX}: 計算の時間: {side.run.case.label}: {spent:.2f} 秒', flush=True)
        problems = [f'計算に {spent:.1f} 秒かかった(上限 {seconds} 秒)'] if seconds and spent > seconds else []
        return problems + ([] if side.returncode == 10 and all(word.encode() in side.stderr for word in texts) else [f'終わり方が違う: {side.returncode}・{side.stderr[-300:]!r}'])
    return check


def stopped_soon(side, root, legacy):
    spent = side.run.exited - (side.run.calc_at or side.run.exited)
    print(f'{PREFIX}: 計算の途中の信号から終わるまで: {side.run.case.label}: {spent:.2f} 秒', flush=True)
    fine = side.returncode == 143 and spent <= 1 and b'[aborted]' in side.stderr and not list((root / 'tmp').iterdir())
    return [] if fine else [f'計算の途中の信号の後、1 秒以内に中止しない: 終了値 {side.returncode}・{spent:.2f} 秒・{side.stderr[-300:]!r}']


def group_time():
    cases = []
    add = adder(cases, '計算の時間', only=True)
    line = (nest('{"a":', '}', 900, '1') + '\n').encode()
    for size, label, limit in ((1 << 20, '1 MB', 5),):
        add(f'{{だけ {label}', acts={'run': text_of(f'fill 1 {size} 7b')}, expect=quick(limit, '指摘 JSON を取り出せない'))
    add('900段の辞書×100行', acts=says(line * 100), expect=quick(None, '指摘 JSON を取り出せない'))
    add('計算の途中のTERM', acts=says(line * 2000), stop=('normalize', None), calc=0.2, expect=stopped_soon)
    return cases


# ---- 完了条件 ----

def group_conditions():
    cases = []
    add = adder(cases, '完了条件', cwd='.')
    args = ['--runner', 'codex', '--prompt-file', 'p.md', '--cwd', 'work']
    answer = json.dumps(CHANGES, ensure_ascii=False, indent=2).encode() + b'\n'

    def expect(code, stdout, *parts, stderr=b''):
        def check(side, root, legacy):
            problems = [] if side.returncode == code else [f'終了値が {code} でない: {side.returncode}']
            problems += [] if side.masked.stdout == stdout else [f'stdout が決まった値でない: {side.masked.stdout[:200]!r}']
            if isinstance(side.run, Run):
                log = b''.join((side.masked.texts or {}).values())
                problems += [f'ログに無い: {part}' for part in parts if part.encode() not in log]
                problems += [f'stderr に無い: {stderr!r}'] if stderr not in side.stderr else []
                problems += [f'一時フォルダが残った: {key}' for key in side.tree if key.startswith('tmp/')]
                problems += [f'ランナーが残った: {side.run.left}'] if side.run.left else []
                for record in (r for r in side.records.get('codex', []) if r['point'] == b'run'):
                    argv = record['argv']
                    if [argv[i:i + 2] for i in range(len(argv))].count([b'--sandbox', b'read-only']) != 1 or sum(b'hello' in a for a in argv) != 1:
                        problems.append(f'読み取り専用の指定か本文が 1 つでない: {argv[:5]!r}')
            return problems
        return check

    for road in (1, 2):
        for name, kw in (('python3', {}), ('jq', JQ)):
            add(f'3・4-{name}-道{road}', args, road=road, expect=expect(0, answer, '**結果**: OK(正規化済み)'), **kw)
        add(f'4-どちらも無い-道{road}', args, road=road, expect=expect(0, ANSWER, 'normalized:false', stderr=b'normalized:false'), **BARE)
        for label, data in (('JSONの無い文', b'ok\n'), ('空', b''), ('途中で切れた', pack(CHANGES)[:-9])):
            add(f'5-{label}-道{road}', args, road=road, acts=says(data), expect=expect(10, b'', '[parse-failed]'))
        add(f'6-道{road}', args + ['--run-timeout', '@T'], road=road, acts={'run': IGNORE}, deadline='run', ladder=LADDER, expect=expect(9, b'', '[run-timeout]'))
        for name, code in (('TERM', 143), ('HUP', 129), ('INT', 130)):
            add(f'7-{name}-道{road}', args, road=road, acts={'run': text_of(PART, 'grand same default 60', 'ready', HOLD)}, plan=((run.plan_when(road, 'run'), name, False),),
                expect=expect(code, b'', f'**中止**: シグナル {name}'))
    return cases


# 偽のランナーが、台本の無い本実行で出す文(runner.c の ANSWER と同じ)。
ANSWER = b'```json\n' + json.dumps(CHANGES, ensure_ascii=False, separators=(',', ':')).encode() + b'\n```\n'

GROUPS = (group_inherited, group_arguments, group_help, group_probe, group_run, group_deadline, group_signals, group_killed, group_startup, group_lines, group_swaps, group_same_file, group_big,
          group_python, group_random, group_broken, group_jq, group_fake_jq, group_nothing, group_middle, group_made, group_faults, group_locale, group_notices, group_time, group_conditions)


def all_cases():
    cases = [case for make in GROUPS for case in make()]
    twice = [name for name, count in collections.Counter(case.name for case in cases).items() if count > 1]
    if twice:
        raise AssertionError(f'ケースの名前が重なる: {len(twice)} 件 {sorted(twice)[:5]}')
    return cases


# ---- Mac の固定期待 ----

plain_reason, plain_early = run.static_reason, run.early_records


def static_reason(case):
    """Mac で流さない理由(ケースの形から決まるもの)。"""
    if case.road != 2:
        return '道 1(GNU の timeout が Mac に入っているとは限らない)'
    if case.only:
        return None      # 手で決めた期待は機械に依らないので、Mac でも同じ期待と比べる
    if case.python is None and case.jq is True:
        return 'Mac の本物の jq の版は決まっていない(偽の jq の群で比べる)'
    if case.python in BROKEN:
        return '旧版の側だけに置く、動かない python3 の件'
    if case.trace or case.utf8:
        return '旧版の python3 だけが出す文を外して比べる件(基準の版)'
    if case.group == '引き継ぎ(道 2)':
        reason = rev.load_mac_list().get(case.label) or rev.static_mac_reason(case)
        if reason:
            return reason
        if case.eucjp:
            return '子の環境と道具の起動の記録は、基準の bash と道具で測った(基準の版)'      # R4X-4 の比較と同じ決まり
    return plain_reason(case)


def early_records(side):
    """起動の前の区間の道具だけの記録(後ろの区間の道具は、`run` の欄に入れる)。"""
    return {tool: items for tool in ('dirname', 'basename') if (items := side.records.get(tool))}


run.static_reason, run.early_records = static_reason, early_records

LARGE = 4096      # これより長い標準出力は、固定のファイルに、長さ・sha256・先頭だけを書く
HEAD = 200


def digest_of(text):
    """長い文字の固定の形。比べるときは、長さと sha256 の両方が同じことを確かめる(全部のバイトを見る)。"""
    data = text.encode('utf-8', 'surrogateescape')
    return {'length': len(data), 'sha256': hashlib.sha256(data).hexdigest(), 'head': text[:HEAD]}


def placed_values(case, root):
    """機械で値が変わる、地域設定の環境: 名前 → (ケースに書いた字, この機械の値)。"""
    return {name: (value, rev.expand(value, root).decode()) for name, value in (case.env or {}).items() if value and ('@LOC' in value or '@{' in value)}


def portable(case, root, entry):
    """旧版の結果を、ほかの機械でも同じ字になる固定期待にする: python3 の置き場・地域設定の値・長い標準出力。"""
    if isinstance(entry, str):
        return entry
    entry = {**entry, 'stderr': entry['stderr'].replace(f'"{LIBRARY}/', '"'), 'run': {**entry['run']}}
    placed = {f'{name}={now}': f'{name}={written}' for name, (written, now) in placed_values(case, root).items()}
    entry['run']['runners'] = [{**runner, 'env': [placed.get(item, item) for item in runner['env']]} for runner in entry['run']['runners']]
    if len(entry['stdout'].encode('utf-8', 'surrogateescape')) > LARGE:
        entry['stdout'] = digest_of(entry['stdout'])
    return entry


def restored(case, root, entry, rust):
    """(固定期待を、この機械で比べる形へ戻したもの, 問題)。長い標準出力は、Rust の出力の長さと sha256 が同じときだけ、同じ物と見る。"""
    entry, problems = {**entry, 'run': {**entry['run']}}, []
    given = dict(item.decode(errors='surrogateescape').split('=', 1) for item in rust.run.given if b'=' in item)
    placed = {f'{name}={written}': f'{name}={given[name]}' if name in given else None for name, (written, _) in placed_values(case, root).items()}
    entry['run']['runners'] = [{**runner, 'env': [now for item in runner['env'] if (now := placed.get(item, item)) is not None]} for runner in entry['run']['runners']]
    if isinstance(entry['stdout'], dict):
        want, text = entry['stdout'], base.to_fixed_text(rust.masked.stdout, root)
        found = digest_of(text)
        if found != want:
            problems.append(f'stdout が固定期待と違う: 固定 {want}・Rust {found}')
        entry['stdout'] = text
    return entry, problems


plain_entry = run.fixed_entry
run.fixed_entry = lambda case, root, old: portable(case, root, plain_entry(case, root, old))


# ---- 流し方 ----

def old_value(side, case):
    """旧版の 1 回の結果の、比べる値。"""
    text = base.mask_pids(base.normalize_old(side.masked.stderr, rev.error_codeset(case)))[0].decode(errors='surrogateescape')
    text = re.sub(r'(本実行で|プローブに) [0-9]+ 秒', '<期限>', text)
    launched = [(tool, tuple(r['argv'])) for tool in ('codex', 'jq', 'python3', 'mktemp', 'rm', 'awk') for r in side.records.get(tool, [])]
    mask = lambda value: base.STATE_NAME.sub(rb'\1' + base.STATE_MASK, value)
    launched = [(tool, tuple(re.sub(rb'^[0-9]+$', b'<n>', mask(a)) if case.ladder else mask(a) for a in argv)) for tool, argv in launched]
    return {'returncode': side.returncode, 'stdout': side.masked.stdout, 'stderr': text, 'left': tuple(side.run.left), 'graces': sum(1 for s, _ in side.run.wait_lines if s == run.GRACE),
            'tree': tuple(sorted(side.masked.tree.items())), 'launched': tuple(launched)}


def old_case(case, root, times):
    """旧版だけを times 回流し、同じ結果になることを確かめる。"""
    global CURRENT
    begin, result, first, left = time.monotonic(), Result([]), None, 0
    try:
        for _ in range(times):
            for limit in case.ladder or (None,) * 3:
                CURRENT = case
                now_case = sized(case.at(limit) if limit else case, root)
                now_case, old, reason = legacy_side(now_case, root, result)
                if reason is None:
                    break
                result.late += 1
                result.kinds = [*result.kinds, run.late_kind('旧版', reason)]
            else:
                left += 1
                continue
            if old.timed_out:
                result.problems.append('時間切れ(旧版)')
                return result
            result.problems += empty_stdout(now_case, old, '旧版') + old.masked.problems + (case.expect(old, root, True) if case.expect and not case.only else [])
            if now_case.dying and now_case.dying.tool == 'rm':
                found = rm_notice(old)
                result.note = [found[0], found[1].decode()] if found else None
            old = run.at_first(case, limit, old)     # 回ごとにやり直しの回数が違っても、同じ秒数で比べる
            now = old_value(old, case)
            if first is None:
                first = now
                result.entry = run.fixed_entry(case, root, old)
            elif now != first:
                result.problems += [f'旧版の結果が揺れた: {key}: {first[key]!r:.700} / {now[key]!r:.700}' for key in now if now[key] != first[key]]
                return result
        if left == times:
            result.problems.append(f'用意が最後まで間に合わない: {result.kinds}')
    except base.Mismatch as error:
        result.problems.append(str(error))
    except Exception:  # noqa: BLE001  比較器の誤りもケースの不合格として出す
        result.problems.append(f'比較器の例外: {traceback.format_exc()[-1500:]}')
    finally:
        result.seconds = time.monotonic() - begin
        base.remove_root(root)
    return result


OLD_TIMES = 0      # 0 でなければ、旧版だけをこの回数流す


def run_any(case, root, expected=None):
    return old_case(case, root, OLD_TIMES) if OLD_TIMES else run_case(case, root, expected)


run.run_case = run_any


def case_lists(cases):
    return run.case_lists(cases)


def route_lists(cases, records):
    """群ごとの、旧版が通った道 → 件数と、件の名前の sha256。"""
    groups = {}
    for case in cases:
        path = None if case.only else records[case.name]['path']
        if path:
            groups.setdefault(case.group, {}).setdefault(path, []).append(case.name)
    return {group: {path: {'count': len(names), 'sha256': base.sha256_bytes('\n'.join(sorted(names)).encode())} for path, names in sorted(paths.items())}
            for group, paths in groups.items()}


def admitted(records):
    """認めた差の件数。"""
    found = collections.Counter()
    for item in records.values():
        found['273 行か 713 行(ISO-8859 系。C の旧版と比べた)'] += item['accepted']
        found['python3 の子だけを C.UTF-8 にした旧版と比べた'] += item['utf8']
        found['そのうち、件の環境のままの旧版が終了値 10 で止まった'] += item['split']
        if item['trace']:
            found[f'旧版の python3 だけが出す文を外した({item["trace"]})'] += 1
        if item['noticed']:
            found[f'知らせの行の番号と字面({item["noticed"]})'] += 1
    return {name: count for name, count in sorted(found.items()) if count}


def record_of(result):
    return {'problems': [*result.problems, *(f'流し直しても上限を超えた: {item}' for item in result.slower)], 'path': result.path, 'accepted': bool(result.accepted), 'utf8': result.utf8,
            'split': result.split, 'trace': result.trace, 'noticed': result.noticed, 'late': result.late, 'kinds': list(result.kinds), 'entry': result.entry, 'note': result.note if OLD_TIMES else None, 'seconds': result.seconds}


# ---- gawk の旧版の検査(--awk gawk) ----

def gawk_problems(case, root, mawk, gawk, rust, want):
    """1 件の問題。want は gawk.json の 1 件: correct は正しい stdout、gawk は gawk の旧版が壊した stdout。"""
    problems = [f'mawk の旧版と Rust: {item}' for item in base.compare_sides(case, root, mawk, rust, None, compare_tools)]
    correct, broken = (want[key].encode() for key in ('correct', 'gawk'))
    if rust.stdout != correct:
        problems.append(f'Rust の stdout が、決まった正しい字でない: {rust.stdout!r:.400}')
    if gawk.timed_out:
        return [*problems, '時間切れ(gawk の旧版)']
    if gawk.stdout == correct:
        problems.append('gawk の旧版の字が壊れない(認めた差が消えた)')
    elif gawk.stdout != broken:
        problems.append(f'gawk の旧版の壊れ方が、決まった形と違う: {gawk.stdout!r:.400}')
    # 字のほか(終了値・stderr・起動の記録・書いた物)は、stdout と、ログに写った同じ JSON だけを正しい物へ戻して、いつもの比べ方で比べる。
    if gawk.masked is None:
        gawk.masked = base.mask_side(case, root, gawk)
    tree, texts = dict(gawk.masked.tree), dict(gawk.masked.texts or {})
    log = texts.get(base.FIRST_LOG, b'')
    if log.count(broken) != 1:
        problems.append(f'gawk の旧版のログに、壊れた JSON が 1 つでない: {log.count(broken)}')
    elif tree[base.FIRST_LOG][2] == base.sha256_bytes(log):
        texts[base.FIRST_LOG] = log.replace(broken, correct)
        tree[base.FIRST_LOG] = (*tree[base.FIRST_LOG][:2], base.sha256_bytes(texts[base.FIRST_LOG]))
    fixed = dataclasses.replace(gawk, stdout=correct, masked=dataclasses.replace(gawk.masked, stdout=correct, tree=tree, texts=texts))
    return problems + [f'gawk の旧版と Rust(壊れた字のほか): {item}' for item in base.compare_sides(case, root, fixed, rust, None, compare_tools)]


def gawk_case(case, root, want):
    """旧版(mawk)・旧版(gawk)・Rust の順に流して比べる。"""
    reasons = []
    try:
        for _ in range(3):
            sides, reason = [], None
            for awk in (fixed_awk(MAWK, 'mawk'), fixed_awk(GAWK, 'gawk')):
                base.TOOLS.real['awk'] = awk
                sides.append(run.one_side(case, root, True))
                reason = reason or run.lateness(case, sides[-1])
            sides.append(run.one_side(case, root, False, sides[0].run.left))
            reason = reason or run.lateness(case, sides[-1])
            if reason is None:
                return gawk_problems(case, root, *sides, want)
            reasons.append(reason)
        return [f'用意が最後まで間に合わない: {reasons}']
    except base.Mismatch as error:
        return [str(error)]
    except Exception:  # noqa: BLE001  比較器の誤りも不合格として出す
        return [f'比較器の例外: {traceback.format_exc()[-1500:]}']
    finally:
        base.TOOLS.real['awk'] = MAWK
        base.remove_root(root)


def gawk_check(cases, root, problems):
    """gawk.json の件だけを流し、最後の行を出す。"""
    wanted = load_json(GAWK_CASES).get('cases', {})
    found = {case.name: case for case in cases if case.name in wanted}
    problems = list(problems)
    if len(wanted) != GAWK_COUNT or found.keys() != wanted.keys():
        problems.append(f'gawk の旧版の字が壊れる件が {GAWK_COUNT} 件でない: 固定 {sorted(wanted)}・ケースの一覧に在る {sorted(found)}')
    for index, (name, case) in enumerate(sorted(found.items())):
        problems += [f'{name}: {item}' for item in gawk_case(case, root / 'cases' / f'g{index}', wanted[name])]
    for problem in problems:
        print(f'{PREFIX}: 不一致: {problem}'.replace('\n', '⏎').encode('utf-8', 'backslashreplace').decode())
    print(f'不合格(gawk): {len(problems)} 個の問題({len(found)} 件中)' if problems else f'合格(gawk): {len(found)} 件(不一致 0 件)')
    return 1 if problems else 0


def check_versions(awk=None):
    """基準の jq と mawk(`--awk gawk` では gawk も)の版。"""
    wanted = {'jq': JQ_VERSION, 'libjq1': JQ_VERSION, 'mawk': MAWK_VERSION, **({'gawk': GAWK_VERSION} if awk == 'gawk' else {})}
    done = subprocess.run(['dpkg-query', '-W', '-f', '${Package} ${Version}\n', *wanted], capture_output=True, text=True, env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'})
    found = dict(line.split(' ', 1) for line in done.stdout.splitlines())
    return [f'{name} の版が基準と違う: {found.get(name)!r}(基準 {version!r})' for name, version in wanted.items() if found.get(name) != version]


def check_lists(cases):
    """件の名前の固定と、期待のファイルの 1 対 1 の対応。"""
    problems = [] if load_json(CASE_LISTS) == case_lists(cases) else ['ケースの一覧が固定と違う']
    names = {case.name for case in cases}
    for path, wanted in ((RUST_EXPECTED, {case.name for case in cases if case.only and not case.expect}),
                         (NOTICES, set(load_json(NOTICES).get('cases', {})) & names)):
        found = set(load_json(path).get('cases', {}))
        if found != wanted:
            problems.append(f'{path.name} の件の名前が、ケースの一覧と違う: {sorted(found ^ wanted)[:4]}')
    expected = rev.load_expected()
    if sorted(name for name, value in expected.items() if value['returncode'] == '境界') != inherited_names()['kept']:
        problems.append('引き継ぎの一覧(固定期待と比べる件)が、R4X-4 の期待と違う')
    return problems


def differing(failures):
    """結果の違いが在るケース(時間切れ・間に合わなかった回・比較器の例外だけの不一致は数えない)。変異の検出は、この件数で決める。"""
    no_result = (*rev.NO_RESULT, '用意が最後まで間に合わない', '流し直しても上限を超えた')
    return [name for name, found in failures.items() if any(not problem.startswith(no_result) for problem in found)]


def finish(cases, records, problems, unperformed, scope, started, itself=(), partial=False):
    """結果を数えて、最後の行を出す。"""
    counted = [case for case in cases if case.name not in itself]
    groups = {}
    for case in counted:
        count = groups.setdefault(case.group, [0, 0, 0.0])
        count[0] += 1
        count[1] += bool(records[case.name]['problems'])
        count[2] += records[case.name]['seconds']
    for group, (count, failed, seconds) in groups.items():
        print(f'{PREFIX}: 群 {group}: {count} 件(不一致 {failed} 件・延べ {seconds:.0f} 秒)')
    for name, count in admitted(records).items():
        print(f'{PREFIX}: 認めた差: {name}: {count} 件')
    print(f'{PREFIX}: 旧版と比べず、手で決めた期待か条件で Rust を確かめた件: {sum(case.only for case in counted)} 件')
    if itself:
        print(f'{PREFIX}: Mac だけの差として認めた形(合格にも未実施にも数えない): {len(itself)} 件')
    failures = [(name, item['problems']) for name, item in sorted(records.items()) if item['problems']]
    for name, found in failures:
        for problem in found[:4]:
            print(f'{PREFIX}: 不一致: {name}: {problem}'.replace('\n', '⏎').encode('utf-8', 'backslashreplace').decode())
    for problem in problems:
        print(f'{PREFIX}: 不一致: {problem}'.encode('utf-8', 'backslashreplace').decode())
    for item in unperformed:
        print(f'{PREFIX}: 未実施: {item}')
    late = {name: item['late'] for name, item in records.items() if item['late']}
    print(f'{PREFIX}: 用意が間に合わずにやり直した回: {sum(late.values())} 回{late or ""}')
    for kind, count in sorted(collections.Counter(kind for item in records.values() for kind in item['kinds']).items()):
        print(f'{PREFIX}: やり直した理由: {kind}: {count} 回')
    print(f'{PREFIX}: 時間: 全体 {time.monotonic() - started:.1f} 秒')
    print(f'{PREFIX}: 不一致のうち、結果の違いが在るケース: {len(differing(dict(failures)))} 件')
    wrong = len(failures) + len(problems)
    if partial:
        print(f'{PREFIX}: 部分実行(合格に数えない): {len(counted)} 件・不一致 {wrong} 件')
        return 1 if wrong else 3
    code, line = base.final_line(len(counted), wrong, len(unperformed), scope)
    print(line)
    if SIMULATE_MAC and code == 0:
        print(f'{PREFIX}: 模擬の合格(Mac の経路の模擬。Mac の実機の確認でもない): {len(counted)} 件(未実施 {len(unperformed)} 件)')
        return base.SIMULATION_EXIT
    return code


def whole_problems(cases, records):
    """範囲 full の全件がそろった回だけの確かめ: 通った道・認めた差の件数・Mac の固定期待。"""
    fixed = load_json(FIXTURES / 'paths.json')
    problems = []
    now = {'groups': route_lists(cases, records), 'admitted': admitted(records)}
    for group in sorted({*fixed.get('groups', {}), *now['groups']}):
        a, z = fixed.get('groups', {}).get(group, {}), now['groups'].get(group, {})
        changed = [path for path in {*a, *z} if a.get(path) != z.get(path)]
        if changed:
            problems.append(f'旧版が通った道が固定と違う: {group}: {sorted(changed)[:4]}')
    if fixed.get('admitted') != now['admitted']:
        problems.append(f'認めた差の件数が固定と違う: 固定 {fixed.get("admitted")}・今 {now["admitted"]}')
    if load_json(run.MAC_FIXED).get('rust_only') != rust_only(cases):
        problems.append('Mac でも流す Rust だけの件の一覧が、固定と違う')
    return problems + run.check_fixed(entries_of(cases, records))


def rust_only(cases):
    """Mac でも流す、Rust だけの件の名前。期待は rust_expected.json にあるので、Mac の固定期待には名前だけを置く。"""
    return sorted(case.name for case in cases if case.only and static_reason(case) is None)


def entries_of(cases, records):
    """旧版と比べる件の、Mac の固定期待か流さない理由と、Rust だけの件の、流さない理由。Rust だけの件は、旧版だけを流した組には
    入っていないので、ケースの一覧から作る。"""
    skipped = set(rust_only(cases))
    return {case.name: static_reason(case) if case.only else records[case.name]['entry'] or '旧版の結果を取れない' for case in cases if case.name not in skipped}


def write_json(path, data):
    # 結果には UTF-8 として正しくないバイトの印が入るので、`\\u` の形で書く。
    Path(path).write_text(json.dumps(data, ensure_ascii=True, indent=1) + '\n', encoding='utf-8')


def merge(paths, cases, started, target=None):
    """分けて流した組の結果をまとめ、全部の件が 1 回ずつ流れたことを確かめる。"""
    parts = [json.loads(Path(path).read_text(encoding='utf-8')) for path in paths]
    if len({(part['total'], part['inputs']) for part in parts}) != 1:
        raise ValueError('違う分け方か、違う実行ファイル・比較器の結果が混ざっている')
    if parts[0]['inputs'] != inputs_sha256(parts[0]['fixture']):
        raise ValueError('結果を作った後に、比較器か期待のファイルが変わった')
    if sorted(part['index'] for part in parts) != list(range(parts[0]['total'])):
        raise ValueError(f'組がそろっていない: {sorted(part["index"] for part in parts)}(全部で {parts[0]["total"]} 組)')
    records = {}
    for part in parts:
        twice = records.keys() & part['records'].keys()
        if twice:
            raise ValueError(f'2 つの組に同じ件がある: {sorted(twice)[:3]}')
        records.update(part['records'])
    every, cases = cases, [case for case in cases if parts[0]['fixture'] != 'old' or not case.only]
    if records.keys() != {case.name for case in cases}:
        raise ValueError('分けた組の件の名前が、ケースの一覧と違う')
    problems = [item for part in parts for item in part['problems']]
    if parts[0]['fixture'] == 'old':
        if target:
            write_fixed(Path(target), every, records)
        return finish(cases, records, sorted(set(problems)), [], 'full', started, partial=True)
    if target:
        raise ValueError('--write-fixed は、旧版だけを流した組(--old-only)に使う')
    problems += check_lists(cases) + whole_problems(cases, records)
    return finish(cases, records, sorted(set(problems)), [], 'full', started)


def by_item(data):
    """1 件を 1 行にした JSON(件の数が多いファイルを、小さく、違いを行で見られる形にする)。"""
    parts = []
    for key, value in data.items():
        lines = ',\n'.join(f'  {json.dumps(name)}: {json.dumps(item, separators=(",", ":"))}' for name, item in value.items()) if isinstance(value, dict) else ''
        parts.append(f' {json.dumps(key)}: ' + (f'{{\n{lines}\n }}' if lines else json.dumps(value)))
    return '{\n' + ',\n'.join(parts) + '\n}'


def write_fixed(folder, cases, records):
    """旧版から作る固定(通った道・認めた差の件数・知らせの行・Mac の期待)を書く。"""
    notices = {name: item['note'] for name, item in sorted(records.items()) if item['note']}
    counts = admitted(records)
    if notices:
        counts['知らせの行の番号と字面(後始末の rm)'] = len(notices)
    packed = run.pack_fixed(entries_of(cases, records))
    for name, data in (('paths.json', {'about': '旧版が通った道(終了値・段・道具の起動の数)ごとの件数と件の名前の sha256 と、認めた差の件数', 'groups': route_lists(cases, records),
                                       'admitted': dict(sorted(counts.items()))}),
                       ('notices.json', {'about': '後始末の rm が信号で死んだときの、旧版の知らせの行(置き場と 1 行。番号は <pid>)。Rust の行は、番号が後始末の行、命令が後始末の字面になる',
                                         'cases': notices}), ('mac_fixed.json', {**packed, 'about': packed['about'] + '。rust_only は、Mac でも流す Rust だけの件の名前(期待は rust_expected.json)', 'rust_only': rust_only(cases)})):
        text = by_item(data) if name == 'mac_fixed.json' else json.dumps(data, ensure_ascii=False, indent=1)
        (folder / name).write_text(text + '\n', encoding='utf-8')


def inputs_sha256(fixture):
    """比較の入力(実行ファイル・旧版・比較器・期待のファイル)の sha256。分けた組が同じ物を比べたことの確かめに使う。"""
    digest = hashlib.sha256(fixture.encode())
    names = [HERE / name for name in ('check_implement_agent.py', 'check_implement_agent_run.py', 'check_review_agent.py', 'check_review_agent_run.py')]
    for name in [OLD, *names, *sorted(item for item in FIXTURES.iterdir() if item.is_file())]:
        digest.update(hashlib.sha256(name.read_bytes()).digest())
    return digest.hexdigest()


def arguments(argv):
    parser = argparse.ArgumentParser(description='review-agent.sh の旧版と Rust の、最後までの比較(R4X-5)')
    parser.add_argument('--fixture', help='今回ビルドした review_agent_contract の絶対パス')
    parser.add_argument('--scope', choices=('full', 'mac'))
    parser.add_argument('--awk', choices=('gawk',), help='ふだんの比較の代わりに、gawk の旧版の字が壊れる 2 件だけを確かめる(ほかの指定と一緒に使えない)')
    parser.add_argument('--groups', help='開発用: 指定した群だけを流す(`,` で区切る。合格に数えない。終了値 3)')
    parser.add_argument('--case', help='開発用: 名前にこの字を含むケースだけを流す(合格に数えない。終了値 3)')
    parser.add_argument('--shard', help='ケースを分けた 1 組だけを流す(例: 0/4。合格に数えない。終了値 3)')
    parser.add_argument('--result', help='--shard の結果を書くファイル(--merge に渡す)')
    parser.add_argument('--merge', nargs='+', metavar='結果', help='分けて流した組の結果を全部まとめ、全件の合否を出す')
    parser.add_argument('--old-only', type=int, metavar='回数', help='Rust を使わず、旧版をこの回数流して比べる(合格に数えない。終了値 3)')
    parser.add_argument('-j', type=int, default=os.cpu_count() or 4, help='用意(CPU を使う所)を同時に行う数')
    parser.add_argument('--wide', type=int, default=96, help='待っているケースを含めて同時に流す数')
    parser.add_argument('--write-case-lists', help='開発用: ケースの一覧の固定を書く(合格に数えない)')
    parser.add_argument('--write-fixed', metavar='フォルダ', help='開発用: --old-only の組を --merge でまとめ、旧版から作る固定のファイルを書く')
    parser.add_argument('--write-old', help='開発用: --old-only の結果(道・認めた差・知らせの行・Mac の固定期待の素)を書く(合格に数えない)')
    parser.add_argument('--write-seen', help='開発用: 手で期待を決めるときに見る、Rust だけの件の結果を書く(合格に数えない)')
    return parser.parse_args(argv)


def main(argv=None):
    global OLD_TIMES
    args = arguments(argv)
    if sys.version_info[:2] != (3, 10) or os.geteuid() == 0:
        raise ValueError(f'{PREFIX} の比較は Python 3.10 系・root 以外で実行してください')
    if sys.version_info[:3] != (3, 10, 11) and args.scope != 'mac':
        raise ValueError(f'{PREFIX} の範囲 full は、本家の CPython 3.10.11 で実行してください(旧版の python3 の文を比べるため)')
    if args.awk:
        others = [name for name, value in vars(args).items() if name not in ('awk', 'fixture', 'j', 'wide') and value]
        if others or SIMULATE_MAC or not LINUX_REAL:
            raise ValueError(f'--awk は、Linux の範囲 full で、ほかの指定や模擬と分けて使う: {others}')
    if SIMULATE_MAC:
        if args.scope == 'full' or not LINUX_REAL:
            raise ValueError('R4X5_SIMULATE_MAC=1 は Linux で、範囲 mac だけに使う')
        base.LINUX, base.SYSTEM, rev.LINUX = False, 'darwin', False
        print(f'{PREFIX}: Mac の経路の模擬(R4X5_SIMULATE_MAC=1)です。Linux の合格でも、Mac の実機の確認でもありません', flush=True)
    started, OLD_TIMES = time.monotonic(), args.old_only or 0
    os.umask(0o022)
    # 背景のシェルから始めると、SIGINT・SIGQUIT が無視のまま子へ渡る。いつも既定から始める。
    signal.signal(signal.SIGINT, signal.default_int_handler)
    signal.signal(signal.SIGQUIT, signal.SIG_DFL)
    if args.write_case_lists or args.merge:
        cases = all_cases()
        if args.merge:
            return merge(args.merge, cases, started, args.write_fixed)
        Path(args.write_case_lists).write_text(json.dumps(case_lists(cases), ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
        print(f'{PREFIX}: ケースの一覧: {len(cases)} 件')
        return 3
    if bool(args.shard) != bool(args.result) or args.shard and (args.groups or args.case):
        raise ValueError('--shard は、--result と一緒に、群やケースを選ばずに使う')
    if not OLD_TIMES:
        rev.FIXTURE = base.FIXTURE = base.fixture_path(args.fixture)
    scope = args.scope or ('full' if LINUX_REAL and not SIMULATE_MAC else 'mac')
    rev.BASH = base.BASH = None if scope == 'mac' else base.find_bash()
    problems, unperformed = [], []
    rev.check_sources(rust=not OLD_TIMES)
    if scope == 'full':
        missing = base.baseline()
        if missing:
            raise AssertionError(f'基準の版と違う道具がある(版に依る欄を比べられない): {missing}')
        problems += [f'範囲 full の要件: {item}' for item in base.full_requirements()] + check_versions(args.awk)
        rev.check_names()
        if base.core_state()[2] == 0:
            raise AssertionError('RLIMIT_CORE の硬い上限が 0(`(core dumped)` の付くケースを流せない)')
    root = rev.work_root()
    try:
        rev.TOOLS = base.TOOLS = Tools(root / 'tools')
        if LINUX_REAL:
            base.EUCJP = rev.make_locales(root)
        base.BACK = base.Back()
        cases = all_cases()
        if args.awk:
            return gawk_check(cases, root, problems)
        partial = bool(args.groups or args.case or args.shard or OLD_TIMES)
        problems += [] if partial and not (args.shard and not OLD_TIMES) else check_lists(cases)
        fixed, itself = None, set()
        if scope == 'mac':
            fixed = run.load_fixed()
            itself = set(fixed['itself'])
            alone = set(fixed.get('rust_only', ()))
            listed = set(fixed['cases']) | itself | alone | set(fixed['unperformed'])
            if listed != {case.name for case in cases}:
                problems.append(f'Mac の固定期待の一覧がケースと違う: {sorted(listed ^ {case.name for case in cases})[:4]}')
            unperformed += [f'{name}: {reason}' for name, reason in sorted(fixed['unperformed'].items())]
            cases = [case for case in cases if case.name in fixed['cases'] or case.name in itself or case.name in alone]
        if args.groups:
            wanted = set(args.groups.split(','))
            unknown = wanted - {case.group for case in cases}
            if unknown:
                raise ValueError(f'無い群: {sorted(unknown)}')
            cases = [case for case in cases if case.group in wanted]
        if args.case:
            cases = [case for case in cases if args.case in case.name]
        if args.write_seen:
            return write_seen([case for case in cases if case.only and not case.expect], root, args)
        if OLD_TIMES:
            cases = [case for case in cases if not case.only]
        if args.shard:
            index, total = map(int, args.shard.split('/'))
            if not 0 <= index < total:
                raise ValueError(f'--shard の形が違う: {args.shard}')
            cases = sorted(cases, key=lambda case: (-run.weight(case), case.name))[index::total]
        found, again = run.run_all(cases, root, max(args.j, 1), args.wide, fixed)
        print(f'{PREFIX}: 上限だけを超えて流し直したケース: {again} 件')
        records = {name: record_of(result) for name, result in found.items()}
    finally:
        base.make_writable(root)
        shutil.rmtree(root, ignore_errors=True)
    if args.write_old:
        write_json(args.write_old, {'records': records, 'routes': route_lists(cases, records), 'admitted': admitted(records),
                                    'notices': {name: result.note for name, result in found.items() if result.note}})
    if args.shard:
        digest = 'old' if OLD_TIMES else hashlib.sha256(Path(args.fixture).read_bytes()).hexdigest()
        write_json(args.result, {'index': index, 'total': total, 'fixture': digest, 'inputs': inputs_sha256(digest), 'problems': problems, 'records': records})
    if scope == 'full' and not partial:
        problems += whole_problems(cases, records)
    return finish(cases, records, problems, unperformed, scope, started, itself, partial)


def write_seen(cases, root, args):
    """Rust だけの件の結果を書く。期待は、これを写さず、設計と照らして手で決める。"""
    seen = {}
    for index, case in enumerate(cases):
        folder = root / 'cases' / f'w{index}'
        side = run.one_side(case, folder, False)
        seen[case.name] = only_seen(folder, side)
        base.remove_root(folder)
    write_json(args.write_seen, seen)
    print(f'{PREFIX}: Rust だけの件の結果: {len(seen)} 件')
    return 3


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (AssertionError, ValueError, OSError) as error:
        print(f'不合格: {error}')
        sys.exit(1)
