#!/usr/bin/env python3
"""R4X-3専用比較。旧版 implement-agent.sh を最後まで流し、検査専用入口 implement_agent_contract と全部を比べる。

配置・起動の包み・伏せ方・木の取り方・stdout と stderr と木の比べ方は、R4X-1・R4X-2 の比較器(check_implement_agent.py)を
import して使う。この比較器が足すのは、次のとおり。

- 偽のランナー(runner.c)を `codex` の名前で PATH に置く。段(help・subhelp・probe・run)ごとの台本で動く。起動のたびに
  残す記録(引数・環境・cwd・開いている fd・信号の扱い・親とグループ)を、旧版と Rust で比べる。
- 道 1 は PATH に `timeout` がある形、道 2 は `timeout` も `gtimeout` も無い形。
- 時間に頼るケースは、印のファイルで合図する。ランナーの用意の印(`ready-<段>`)か、待ちに入った印(`waits` の行。旧版は
  sleep の包み、Rust は止め所の呼び返しが書く)を見てから信号を送る。用意が間に合わない回は、合格にも不合格にも数えず、
  両方を長い期限でやり直す(固定期待とは、at_first で最初の期限の秒数へ読み替えて比べる)。回数を出す。最後まで間に合わなければ失敗にする。
- 期限の下限は両方で、上限は Rust だけで確かめる。上限だけを超えた回は、ほかのケースが終わった後に 1 回だけ流し直し、
  もう一度超えたら不合格にする。
- 終わった後に残るランナーと孫は、Rust の方が多ければ不合格にする。残った物は、記録した番号だけを止める。
- bash 4.0 以上が無い Mac では、基準の容器の旧版から作った固定期待(mac_fixed.json)と、道 2 のケースを比べる。
- 最後の行は `合格: <N> 件(未実施 <M> 件)` か `不合格: …`。
"""
import argparse
import collections
import concurrent.futures
import dataclasses
import errno
import fcntl
import json
import multiprocessing
import os
from pathlib import Path
import re
import select
import shutil
import signal
import subprocess
import sys
import termios
import time
import traceback

import check_implement_agent as base

FIXTURES = Path(__file__).with_name('implement_agent_run_fixtures')
MAC_FIXED = FIXTURES / 'mac_fixed.json'
MAC_SAME_FILE = FIXTURES / 'mac_same_file.json'
MAC_SAME_COUNT = 12
MAC_LOG_COUNT = 6   # 書き先がログの形(ケースの一覧の中にある。Mac では合格に数えない)
CASE_LISTS = FIXTURES / 'case_lists.json'
PREFIX = 'R4X-3'
LINUX = sys.platform.startswith('linux')
EXTRA_TOOLS = ('cat', 'tr', 'cut', 'sleep', 'pkill')
RUNNERS = ('timeout', 'gtimeout')
# 道 2 の PATH の後ろに置くフォルダ(`timeout` が無い)へ、本物を指す symlink で置く道具。
PLAIN_TOOLS = (*base.TOOL_NAMES, *EXTRA_TOOLS, 'true', 'sh', 'bash', 'sed')
ROAD_2 = '@OBS:@R/obs/nt'
GRACE = 5            # TERM から KILL までの秒数(旧版の KILL_GRACE)
CLEAN_LIMIT = 0.015   # TERM の罠の中の後始末の子が、これより短く生きて止められたら、旧版より早く TERM を送っている
FRESH = 0.6          # 1 秒の待ちの印を見てから、この秒数より前なら、まだ待ちの中とみなして信号を送る
NAP_SLACK = 0.3      # 待ちが、決まった秒数より長くかかってよい秒数(本体が、最後の待ちの後まで居たかを見る)
P, W, VALID = base.P, base.W, base.VALID
SIGNALS = {name: getattr(signal, 'SIG' + name)
           for name in ('TERM', 'HUP', 'INT', 'QUIT', 'PIPE', 'ALRM', 'USR1', 'XFSZ', 'KILL')}
RUNNER = None
FORK = multiprocessing.get_context('fork')   # 組んだ道具と表を、そのまま受け継ぐ
CORES = FORK.Semaphore(1)   # core を残すケースは 1 件ずつ流す(core_pipe_limit を超えると、カーネルが core を残さない)
START = FORK.Semaphore(4)   # 用意(CPU を使う所)を同時に行う数。main が決め直す。


def now():
    """偽のランナーと同じ時計(C の CLOCK_MONOTONIC)。"""
    return time.clock_gettime(time.CLOCK_MONOTONIC)


# bash 自身の行のうち、この区間で新しく出るもの(原文)。
base.BASH_BODIES += (b'%s: cannot execute: required file not found', b'%s: cannot execute binary file: %s',
                     b'%s: cannot execute binary file')


# ---- ケース ----

# プロンプトの FIFO(`p.md`)を `tr` が読んでいる間に替えるやり方。書き口を閉じるのは替えた後なので、次の `cat` が必ず失敗する。
PROMPT_CHANGES = {'catの前に消す': lambda root: os.unlink(root / 'a:b.md'), 'catの前に読めなくする': lambda root: os.chmod(root / 'p.md', 0)}


@dataclasses.dataclass
class RunCase(base.Case):
    """最後まで流す比較のケース。引数の `@T` は期限の秒数に置き換える(用意が間に合わなければ延ばす)。"""

    acts: dict = None         # 段の名前 → 台本(無い段は既定の動き)
    road: int = 1             # 1: PATH に timeout がある / 2: timeout も gtimeout も無い
    plan: tuple = ()          # (いつ, 信号の名前, グループ全体へ送るか) の並び。いつ: `ready:<段>`・`tick:<段>`・`grace:<回>`・
                              # `fifo`(プロンプトの FIFO で待つ)。信号の名前が `feed`・`part` なら FIFO へ書き、
                              # PROMPT_CHANGES なら替えてから書き口を閉じる
    deadline: str = None      # 期限で止まる段
    ladder: tuple = ()        # 期限の秒数(用意が間に合わなければ、次へ進む)。`@T` の値
    before: str = None        # 期限の前に終わる段(期限の間際まで遅れたら、間に合わない回とする)
    code124: bool = False     # 期限で止まらなくても、終了値が 7・9 になるケース
    settle: float = 1.5       # 本体が終わった後、ランナーと孫が終わるのを待つ秒数
    fds: tuple = ()           # 呼び出し元が開いておく fd
    corefull: bool = False    # 子が core を残せるようにする
    one_cpu: bool = False     # CPU 1 つと SCHED_BATCH で流す(道具が、信号を送った直後に終わる順を決めるため。Linux だけ)
    tools: object = None      # tools(root): 包みを置いた後に、PATH の中身を変える
    rust_grep: bool = False   # Rust がヘルプ照合の grep を起動する(当たりの隣が ASCII でない・地域設定)
    fsize_at: tuple = None    # (目印のバイト, d): ログの目印の始め + d バイトを RLIMIT_FSIZE にする
    room: int = None          # stderr の `NOTE: ログ: …` の行の後ろに残すバイト数(RLIMIT_FSIZE。stderr は nearly)
    dying: object = None      # Dying: 自分を信号で死なせる偽の道具(1 つ)
    notice: object = None     # Notice: 認めた差(後始末の道具の知らせの行)
    cap: int = None           # 書けるファイルの大きさの上限(終わらない写しが、ディスクを使い切らないため。旧版は届かない)
    peak: int = None          # Rust の本体の常駐メモリの最大がこのバイト数を超えたら不合格(本実行の用意の印の後に測る。Linux だけ)
    drip: bool = False        # 本体が死んだ後の残りを、書き口を開いたまま DRIP 秒かけて書く
    limit: int = None         # 今の回の期限(ladder から決まる)

    @property
    def signalled(self):
        """信号か期限の段(用意が済むと、後は待つだけになる)。"""
        if self.deadline:
            return self.deadline
        for when, _, _ in self.plan:
            if ':' in when and not when.startswith('grace'):
                return when.split(':')[1]
        return None

    def at(self, limit):
        args = [base.b(a).replace(b'@T', str(limit).encode()) for a in self.args]
        return dataclasses.replace(self, args=args, limit=limit)


@dataclasses.dataclass(frozen=True)
class Dying:
    """自分を信号で死なせる偽の道具。観測用の包みが、記録を取ってから、本物の代わりに起動する。"""

    tool: str
    signal: str         # 自分を死なせる信号。None なら、死なずに終了値 0 で終わる
    guard: str = None    # この形(sh の条件)のときだけ死ぬ。ほかは本物へ渡す
    before: str = ':'    # 死ぬ前に行うこと(`@R` は根。本物は `$REAL`)

    def place(self, root):
        path = root / 'obs/dying'
        real = base.TOOLS.real[self.tool]
        lines = ['#!/bin/sh', f"REAL='{real}'"]
        if self.guard:
            lines.append(f'if {self.guard}; then :; else exec "$REAL" "$@"; fi')
        died = "echo died >>'@R/obs/died'"
        # signal が None なら、死なずに、before のすぐ後で終了値 0 で終わる(記録は before の前に取る)。
        lines += [self.before, died, f'kill -{self.signal} $$', 'sleep 5'] if self.signal else [died, self.before, 'exit 0']
        path.write_text(text_of(*lines).replace('@R', str(root)), encoding='utf-8')
        path.chmod(0o755)
        with open(root / 'obs/conf', 'a', encoding='utf-8') as conf:
            conf.write(f'real.{self.tool}={path}\n')


@dataclasses.dataclass(frozen=True)
class Notice:
    """認めた差: 後始末の道具が信号で死んだときの、知らせの行の番号と命令の字面。番号(pid)は `<pid>` と書く。"""

    kind: str            # 件数を固定する種類
    old: bytes           # where が stderr なら、違う 1 行。raw.err なら、残ったファイルの全文
    rust: bytes
    where: str = 'stderr'


def text_of(*lines):
    return '\n'.join(lines) + '\n'


def out(data):
    return 'out ' + data.hex()


def err(data):
    return 'err ' + data.hex()


def sh(command):
    return 'sh ' + command


# ---- 1 つの側の操作と観測 ----

class Run:
    """base.run_side に渡す操作の束。偽のランナーを置き、印を見て信号を送り、残ったプロセスを数えて片付ける。"""

    def __init__(self, case, expected_left=None):
        self.case = case
        self.expected_left = expected_left   # Rust の側: 旧版で残ったもの(None は旧版の側)
        self.interval = 0.02
        self.time_limit = 60 + 2 * (case.limit or 0)
        self.root = None
        self.legacy = None
        self.step = 0
        self.sent = []
        self.looks = []      # 次の信号を送ってよいかを見た時刻(見回りが止まった時間を測る)
        self.lived = None    # 待ちの印から、本体がまだ居たと言える最後の時刻(印が無ければ None)
        self.late = None
        self.known = {}      # pid → (役の名前, pidfd か None)
        self.read = set()
        self.ended = {}
        self.runners = {}    # 偽のランナーの記録(何番目か → 記録)
        self.left = []
        self.launched = self.exited = None
        self.holding = False
        self.stalled = None
        self.naps_before = None   # 期限で止まる段のランナーを見つけた時までの、1 秒の待ちの数
        self.log_pids = []
        self.log_lines = []
        self.wait_lines = []
        self.died = 0        # 偽の道具が死んだ回数
        self.main = None     # 本体の番号(セッションの番号でもある)
        self.writer = None   # プロンプトの FIFO の書き手(途中まで書いて、開いたまま持つ)
        self.input = None    # 本体の標準入力のパイプの書き口(case.stdin が 'pipe')
        self.input_free = None   # 本体が終わった後、その読み口を持つプロセスがすぐに無くなったか
        self.peak = None     # 本実行の用意の印の後に測った、本体の常駐メモリの最大(バイト)
        self.fed = None      # 残りを書いた結果: 'all'・'broken'(読み手がいない)・'stuck'(読まれない)

    # -- 用意 --

    def prepare(self, root):
        self.root = root
        case = self.case
        tools = EXTRA_TOOLS + (RUNNERS[:1] if case.road == 1 else ())
        for tool in tools:
            os.link(base.TOOLS.observer, root / 'obs/bin' / tool)
        mark = base.TOOLS.observer.read_bytes()
        for path in (root / 'obs/bin/codex', root / 'fake/codex'):
            if path.is_file() and path.read_bytes() == mark:
                path.unlink()
                os.link(RUNNER, path)
        plain = root / 'obs/nt'
        plain.mkdir()
        for tool in PLAIN_TOOLS:
            os.symlink(base.real_tool(tool), plain / tool)
        with open(root / 'obs/conf', 'a', encoding='utf-8') as conf:
            for tool in (*EXTRA_TOOLS, *RUNNERS):
                real = base.TOOLS.real.get(tool)
                conf.write(f'real.{tool}={real}\n' if real else '')
            conf.write('order.wc=wc,prompt-wc,nonul-wc\n')
        (root / 'obs/act').mkdir()
        for stage, text in (case.acts or {}).items():
            text = text.replace('@R', str(root))
            if case.road == 2:
                # 信号ですぐに死ぬと、旧版の知らせの行番号が、1 回目の `kill -0` に間に合ったか(522 行)、間に合わないか
                # (564 行)で揺れる。待ちに入ってから死ぬ形にそろえる。
                text = re.sub('^die ', 'sleep 300\ndie ', text, flags=re.M)
            (root / 'obs/act' / stage).write_text(text, encoding='utf-8')
        (root / 'io/extra').write_bytes(b'extra\n')
        if case.tools:
            case.tools(root)
        if case.dying:
            case.dying.place(root)

    def options(self, root):
        found = ['--corefull'] if self.case.corefull else []
        found += ['--one-cpu'] if self.case.one_cpu else []
        found += ['--fsize', str(self.case.cap)] if self.case.cap else []
        for fd in self.case.fds:
            found += ['--open', f'{fd}:{root}/io/extra']
        return found

    def starting(self, legacy):
        self.legacy = legacy
        START.acquire()
        self.holding = True
        self.launched = now()

    def let_go(self):
        if self.holding:
            self.holding = False
            START.release()
            self.interval = 0.04

    # -- 流している間 --

    def add(self, role, pid):
        if pid in self.known:
            return
        fd = None
        if hasattr(os, 'pidfd_open'):
            try:
                fd = os.pidfd_open(pid)
            except ProcessLookupError:
                self.ended.setdefault(pid, now())
        self.known[pid] = (role, fd)

    def scan(self):
        """新しい記録と孫の印を読む(書いている途中の記録は、次の回に読む)。"""
        for name in os.listdir(self.root / 'obs/log'):
            tool, _, number = name.rpartition('.')
            if name in self.read or tool not in ('codex', *RUNNERS):
                continue
            try:
                record = base.read_record(self.root / 'obs/log' / name)
            except ValueError:
                continue
            if ('index' if tool == 'codex' else 'ppid') not in record:
                continue
            self.read.add(name)
            if tool == 'codex':
                self.runners[int(number)] = record
                if record['point'].decode() == self.case.deadline:
                    self.naps_before = sum(seconds == 1 for seconds, _ in self.waits()[0])
                self.add('codex:' + record['point'].decode(), int(record['pid']))
            elif record.get('point') != b'timeout-check':
                self.add(tool, int(record['pid']))
        try:
            lines = (self.root / 'stop/kids').read_text().splitlines()
        except FileNotFoundError:
            lines = []
        for line in lines:
            mode, pid = line.split()
            self.add('孫:' + mode, int(pid))

    def alive(self, pid):
        role, fd = self.known[pid]
        if pid in self.ended:
            return False
        if fd is not None:
            gone = bool(select.select([fd], [], [], 0)[0]) if fd < 1024 else self.polled(fd)
        else:
            gone = base.support_proc.process_state(pid) in base.support_proc.DEAD_STATES
        if gone:
            self.ended[pid] = now()
        return not gone

    @staticmethod
    def polled(fd):
        poller = select.poll()
        poller.register(fd, select.POLLIN)
        return bool(poller.poll(0))

    def mark(self, kind, stage):
        """印の時刻(秒)。無ければ None。"""
        try:
            return int((self.root / 'stop' / f'{kind}-{stage}').read_text().split()[1]) / 1e9
        except (FileNotFoundError, IndexError):
            return None

    def waits(self):
        """待ちに入った印の (秒数, 番号) の並びと、最後の印からの秒数。秒数 0 は、Rust が道具(`cat` など)の代わりに置いた
        子の番号で、待ちには数えない。"""
        path = self.root / 'stop/waits'
        try:
            lines = path.read_text().splitlines()
            age = time.time() - path.stat().st_mtime
        except FileNotFoundError:
            return [], 0.0
        return [tuple(map(int, line.split())) for line in lines if len(line.split()) == 2], age

    def nappers(self):
        """待ちに入った印を書いた子(旧版の `sleep` と、Rust が `sleep`・`cat` などの代わりに置いた子)のうち、生きているもの。
        番号が使い回されても数えないように、この本体のセッションに居ることも見る(本体は setsid して始まり、これらの子は離れない)。"""
        found = []
        for seconds, pid in self.waits()[0]:
            try:
                if os.getsid(pid) == self.main and base.support_proc.process_state(pid) not in (None, *base.support_proc.DEAD_STATES):
                    found.append((f'代わり:{seconds}', pid))
            except (ProcessLookupError, PermissionError):
                pass
        return found

    def settled(self, process):
        """旧版の bash が、子の待ちに入って眠っていること(fork の直後は、子が先に走ることがある)。"""
        if not self.legacy:
            return True
        if base.support_proc.process_state(process.pid) != 'S':
            return False
        try:
            channel = Path(f'/proc/{process.pid}/wchan').read_text()
        except OSError:
            channel = '0'
        return channel in ('', '0') or 'wait' in channel

    def quiet(self, process):
        """プロンプトの FIFO で待っていること(本体が、0.5 秒の間ずっと待っている)。"""
        state = base.support_proc.process_state(process.pid)
        if state != 'S' or not (self.root / 'p.md').is_fifo():
            self.stalled = None if self.legacy or state is None else self.stalled
            return False
        self.stalled = self.stalled or now()
        return now() - self.stalled >= 0.5

    def reached(self, when, process):
        kind, _, value = when.partition(':')
        if kind == 'fifo':
            return self.mark('bye', 'probe') is not None and self.quiet(process)
        if kind == 'ready':
            return self.mark('ready', value) is not None and self.settled(process)
        waits, age = self.waits()
        if kind == 'tick':
            ready = self.mark('ready', value)
            if ready is None or not waits or waits[-1][0] != 1 or age >= FRESH or now() - age <= ready:
                return False
            return self.settled(process)
        if kind == 'grace':
            if sum(1 for seconds, _ in waits if seconds == GRACE) < int(value) or not self.settled(process):
                return False
            if age > GRACE - 1:
                self.late = f'{value} 回目の {GRACE} 秒の待ちの間に、信号を送れなかった'
            return True
        raise ValueError(when)

    def drained(self):
        """書いた分が、もう読まれたか。"""
        size = bytearray(4)
        fcntl.ioctl(self.writer, termios.FIONREAD, size)
        return int.from_bytes(size, sys.byteorder) == 0

    def input_pipe(self):
        read, self.input = os.pipe()
        return read

    def input_released(self):
        """本体の標準入力の読み口を持つプロセスが、INPUT_LIMIT 秒までに無くなったか(書き手がすぐに終われるか)。"""
        poller = select.poll()
        poller.register(self.input, 0)
        return any(event & (select.POLLERR | select.POLLHUP) for _, event in poller.poll(INPUT_LIMIT * 1000))

    def feed_rest(self):
        """本体が終わった後に、パイプの容量を超える残りを書く。読まれなくなったら、上限の時間で止める。"""
        left, end = memoryview(b'a' * REST), now() + REST_LIMIT
        try:
            for _ in range(DRIPS if self.case.drip else 0):
                os.write(self.writer, b'drip\n')
                time.sleep(DRIP / DRIPS)
            while left and now() < end:
                if select.select([], [self.writer], [], 0.1)[1]:
                    try:
                        left = left[os.write(self.writer, left):]
                    except BlockingIOError:
                        time.sleep(0.01)
            self.fed = 'stuck' if left else 'all'
        except BrokenPipeError:
            self.fed = 'broken'
        finally:
            os.close(self.writer)
            self.writer = None

    def tick(self, process):
        self.main = process.pid
        case = self.case
        stage = case.signalled
        if case.peak and self.peak is None and self.mark('ready', 'run') is not None:
            self.peak = peak_memory(process.pid)
        # 待たないケースは、Linux では終わった後に 1 回だけ読む(読む処理が、流す時間の多くを占めるため)。
        if LINUX and not stage and case.road == 1 and not case.plan:
            return
        self.scan()
        for pid in self.known:
            self.alive(pid)
        if self.holding and (self.mark('ready', stage) is not None if stage else case.road == 2 and self.runners):
            self.let_go()
        while self.step < len(case.plan):
            when, name, group = case.plan[self.step]
            self.looks.append(now())
            if not self.reached(when, process):
                return
            try:
                if name == 'feed':
                    base.feed_prompt(self.root)
                elif name == 'part':
                    try:
                        self.writer = os.open(self.root / 'p.md', os.O_WRONLY | os.O_NONBLOCK)
                    except OSError as error:
                        if error.errno != errno.ENXIO:
                            raise
                        return
                    os.write(self.writer, b'part\n')
                elif self.writer is not None and not self.drained():
                    return
                elif name in PROMPT_CHANGES:
                    PROMPT_CHANGES[name](self.root)
                    os.close(self.writer)
                    self.writer = None
                else:
                    base.send(process, SIGNALS[name], group)
            except ProcessLookupError:
                return
            self.stalled = None
            self.step += 1
            self.sent.append(now())

    def finish(self, process, records):
        """本体が終わった後: ほかの道具が終わるのを待ち、残ったランナーと孫を数え、記録した番号だけを止める。"""
        self.exited, self.main = now(), process.pid
        waits, age = self.waits()
        if waits:       # 印は、待ちに入る前に書く。秒数 0 の印は、書いた時に居たことだけを示す
            self.lived = now() - age + (waits[-1][0] + NAP_SLACK if waits[-1][0] else 0)
        self.let_go()
        if self.input is not None:
            self.input_free = self.input_released()
        if self.writer is not None:
            self.feed_rest()
        short = [int(r['pid']) for tool, items in records.items() if tool not in ('codex', 'sleep', *RUNNERS)
                 for r in items if 'pid' in r]
        done = base.wait_gone(short, 30)
        extra = 0 if self.expected_left is None else 8
        while True:
            self.scan()
            left = sorted([self.known[pid][0] for pid in self.known if self.alive(pid)] + [name for name, _ in self.nappers()])
            waited = now() - self.exited
            if not left or waited >= self.case.settle + extra:
                break
            if self.expected_left is not None and waited >= self.case.settle and not more(left, self.expected_left):
                break
            time.sleep(0.02)
        self.left = left
        self.wait_lines, _ = self.waits()
        return done

    def close(self):
        self.let_go()
        for fd in (self.writer, self.input):
            if fd is not None:
                os.close(fd)
        self.writer = self.input = None
        for _, pid in self.nappers() if self.main else ():
            try:
                os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        for pid, (_, fd) in self.known.items():
            if pid not in self.ended:
                try:
                    if fd is not None:
                        signal.pidfd_send_signal(fd, signal.SIGKILL)
                    else:
                        os.kill(pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
            if fd is not None:
                os.close(fd)
        self.known = {pid: (role, None) for pid, (role, _) in self.known.items()}

    # -- 伏せる前 --

    def before_mask(self, side):
        """ログの中の bash 自身の行(ランナーの標準エラーに入った知らせ)を、stderr と同じ決まりで英語へ戻し、番号を伏せる。"""
        self.marks = {(kind, stage): self.mark(kind, stage) for kind in ('ready', 'term', 'bye', 'killed')
                      for stage in ('help', 'subhelp', 'probe', 'run')}
        side.run = self
        died = self.root / 'obs/died'
        self.died = len(died.read_text().splitlines()) if died.exists() else 0
        side.children = tuple({pid for _, pid in self.wait_lines} | set(self.known))
        made = self.root / 'stop/pids'      # 包みの代わりに置いた `timeout` の番号
        side.children += tuple(map(int, made.read_text().split())) if made.exists() else ()
        codeset = base.locale_codeset(base.case_entries(self.case, self.root, side_legacy(self)))
        old = str(base.OLD).encode() + b': '
        for key, (kind, mode, value) in list(side.tree.items()):
            if self.case.corefull and re.match(r'work/core(\.|$)', key):
                del side.tree[key]
                continue
            if kind != 'file' or not isinstance(value, bytes):
                continue
            # 残った保護領域の raw.err には、`2>` が効いたまま走る罠の中の、bash 自身の行が入る。
            kept = re.search(r'/implement-[^/]+/(raw|probe)\.err$', key) and old_or_notice(value, old)
            if not value.startswith(base.LOG_LEAD) and not kept:
                continue
            lines = value.split(b'\n')
            # 改行の無い最後の行は、書き込みが途中で切れたもの(base.normalize_old と同じく、先頭のパスだけを替える)。
            lines = [line if not line.startswith(old) else base.normalize_old(line, codeset) if index == len(lines) - 1
                     else base.normalize_old(line + b'\n', codeset)[:-1] for index, line in enumerate(lines)]
            self.log_lines += [line for line in lines
                               if line.startswith((base.FIXED_NAME, b'cat: ', b'wc: ', b'timeout: ', b'bash: '))]
            value, pids = base.mask_pids(b'\n'.join(lines))
            self.log_pids += pids
            side.tree[key] = (kind, mode, value)


def peak_memory(pid):
    """今のプログラムになってからの、常駐メモリの最大(バイト。読めなければ None)。

    子を回収するときの ru_maxrss は、exec の前の Python の大きさを含むので使わない。"""
    try:
        found = re.search(r'^VmHWM:\s+([0-9]+) kB$', Path(f'/proc/{pid}/status').read_text(), re.M)
    except (FileNotFoundError, ProcessLookupError):
        return None
    return int(found[1]) * 1024 if found else None


def memory_problems(case, run):
    """Rust の本体の常駐メモリの最大が、入力の大きさに比例しないこと。"""
    if not case.peak or not LINUX:
        return []
    if run.peak is None:
        return ['Rust の本体の常駐メモリの最大を測れない']
    return [f'Rust の本体の常駐メモリの最大が {run.peak} バイト(上限 {case.peak})'] if run.peak > case.peak else []


def old_or_notice(value, old):
    """bash 自身の行があるか(旧版はスクリプトのパスで、Rust は固定名で始まる)。"""
    return any(line.startswith((old, base.FIXED_NAME)) for line in value.split(b'\n'))


def side_legacy(run):
    return bool(run.legacy)


def more(found, allowed):
    """allowed に無いか、allowed より多いもの(同じ名前は数で比べる)。"""
    return sorted((collections.Counter(found) - collections.Counter(allowed)).elements())


# ---- 比べる形 ----

CHANGING = ('rt_start', 'rt_pid', 'CHILD_PID', 'rt_waited', 'kt_pid')


def normal_env(entries, side, problems, label):
    """子の環境: 実行ごとに変わる値の範囲を確かめて伏せる(2026-11-12 06:58 の決定)。"""
    kept, _ = base.env_parts(entries)
    given = {e.split(b'=', 1)[0]: e.split(b'=', 1)[1] for e in side.run.given if b'=' in e}
    pids = set(side.children) | {pid for pid in side.run.known}
    result = []
    for entry in kept:
        name, _, value = entry.partition(b'=')
        key = name.decode(errors='replace')
        if key in CHANGING and value not in (b'', given.get(name)):
            number = int(value) if value.isdigit() else -1
            if key == 'rt_start':
                good = side.span[0] <= number <= side.span[1]
            elif key == 'rt_waited':
                good = 0 <= number <= side.span[1] - side.span[0] + 1
            else:
                good = number in pids
            if not good:
                problems.append(f'{label}: ランナーの環境の {key} が範囲に無い: {value!r}')
            entry = name + b'=<' + name + b'>'
        result.append(entry)
    return result


def normal_fds(record):
    return [base.STATE_NAME.sub(rb'\1' + base.STATE_MASK, fd) for fd in record.get('fds', [])]


def relation(record, side, timeouts):
    pid, ppid, pgid, sid = (int(record[key]) for key in ('pid', 'ppid', 'pgid', 'sid'))
    parent = 'main' if ppid == side.pid else 'timeout' if ppid in timeouts else 'other'
    group = 'self' if pgid == pid else 'parent' if pgid == ppid else 'other'
    return [parent, group, 'main' if sid == side.pid else 'other']


def summary(side, problems, label):
    """ランナーと timeout と grep の起動の、比べる形。"""
    run = side.run
    timeouts = [r for tool in RUNNERS for r in side.records.get(tool, [])]
    pids = {int(r['pid']) for r in timeouts}
    runners = []
    for record in side.records.get('codex', []):
        # 親が先に消えた後に起動したランナー(本体の SIGKILL)は無い。親は、いつも本体か timeout。
        runners.append({'stage': record['point'], 'argv': record['argv'], 'cwd': record.get('cwd'),
                        'env': normal_env(record['env'], side, problems, label), 'fds': normal_fds(record),
                        'sigs': record.get('sigs', b''), 'relation': relation(record, side, pids)})

    def tool(record, full):
        found = {key: record.get(key) for key in ('argv', 'cwd', 'fd0', 'fd1', 'fd2', 'ignored', 'blocked')}
        found['env'] = normal_env(record['env'], side, problems, label)
        found['parent'] = 'main' if int(record.get('ppid', b'0')) == side.pid else 'other'
        if full:
            found['fds'] = normal_fds(record)
        return found

    texts = [r for name in ('cat', 'wc') for r in side.records.get(name, [])]
    return {'runners': runners,
            'timeouts': [tool(r, r.get('point') != b'timeout-check') for r in timeouts],
            'greps': [tool(r, False) for r in side.records.get('grep', []) if r.get('point') == b'help-grep'],
            # 旧版の wc の親は、コマンド置換の subshell(Rust は本体の子として起動する。下の compare_tools で確かめる)。
            'texts': [{**tool(r, False), 'parent': None} for r in texts],
            'left': run.left, 'graces': sum(1 for seconds, _ in run.wait_lines if seconds == GRACE)}


def differences(label, old, rust):
    """2 つの起動の記録の違い(項目ごとに 1 行)。"""
    problems = []
    for key in sorted(set(old) | set(rust)):
        a, z = old.get(key), rust.get(key)
        if a == z:
            continue
        if key == 'env':
            problems.append(f'{label} の環境: 旧版だけ {sorted(set(a) - set(z))[:6]!r}・Rust だけ {sorted(set(z) - set(a))[:6]!r}')
        else:
            problems.append(f'{label} の {key}: 旧版 {a!r:.300}・Rust {z!r:.300}')
    return problems


def in_order(name, old, rust):
    """Rust が決まった場合だけ起動する道具: Rust の起動の並びが、旧版の起動の並びから抜き出したものであること。"""
    at = 0
    for record in rust:
        start = at
        while at < len(old) and old[at] != record:
            at += 1
        if at == len(old):
            near = next((g for g in old[start:] if g['argv'] == record['argv']), {})
            return [f'Rust の {name} の起動が、旧版と違う: ' + ' / '.join(differences(name, near, record)[:3])]
        at += 1
    return []


NEVER = ('date', 'sleep', 'pkill', 'tr', 'cut')


def compare_summaries(case, old, rust):
    """起動の記録と、残ったプロセスと、待ちの回数の比べ方(Mac では、旧版の側が固定期待)。"""
    problems = []
    for key, name in (('runners', 'ランナー'), ('timeouts', 'timeout')):
        if len(old[key]) != len(rust[key]):
            problems.append(f'{name} の起動の回数: 旧版 {len(old[key])}・Rust {len(rust[key])}'
                            f'({[r.get("stage") for r in old[key]]}・{[r.get("stage") for r in rust[key]]})')
            continue
        for index, (a, z) in enumerate(zip(old[key], rust[key]), 1):
            problems += differences(f'{index} 回目の {name}', a, z)
    if rust['greps'] and not case.rust_grep:
        problems.append('Rust が、当たりの隣が ASCII だけなのに grep を起動した')
    if case.rust_grep and not rust['greps']:
        problems.append('Rust が、当たりの隣が ASCII でないのに grep を起動しない')
    problems += in_order('ヘルプ照合の grep', old['greps'], rust['greps']) + in_order('cat か wc', old['texts'], rust['texts'])
    extra = more(rust['left'], old['left'])
    if extra:
        problems.append(f'終わった後に残ったプロセスが Rust の方が多い: {extra}(旧版 {old["left"]})')
    if old['graces'] != rust['graces']:
        problems.append(f'{GRACE} 秒の待ちに入った回数: 旧版 {old["graces"]}・Rust {rust["graces"]}')
    return problems


def compare_tools(case, root, old, rust, inherited, problems):
    """base.compare_sides に渡す、道具の起動の比べ方。境界までの道具は base の決まり、後ろの道具はこの比較器の決まり。"""
    def early(side):
        kept = {tool: [r for r in items if tool != 'grep' or r.get('point') in (None, b'grep')]
                for tool, items in side.records.items() if tool in base.TOOL_NAMES and tool not in ('codex', 'wc')}
        return dataclasses.replace(side, records={tool: items for tool, items in kept.items() if items})

    base.compare_records(case, root, early(old), early(rust), inherited, problems)
    for tool in NEVER:
        if rust.records.get(tool):
            problems.append(f'Rust が {tool} を起動した')
    for tool in ('cat', 'wc'):
        found = rust.records.get(tool)
        if found and not case.eucjp:
            problems.append(f'Rust が {tool} を起動した(文字コードが UTF-8 か ASCII の地域設定)')
        if any(int(r.get('ppid', b'0')) != rust.pid for r in found or ()):
            problems.append(f'Rust の {tool} の親が Rust でない')
        # 文字コードがほかの地域設定では、道具が文を出すときに、旧版と同じ起動をする。
        if not found and case.eucjp and re.search(b'^' + tool.encode() + b': ', old.stderr, re.M):
            problems.append(f'Rust が、文を出す {tool} を起動しない')
    for side, label in ((old, '旧版'), (rust, 'Rust')):
        made = {int(r['pid']) for items in side.records.values() for r in items if 'pid' in r} | set(side.children)
        unknown = [pid for pid in side.run.log_pids if pid not in made]
        if unknown:
            problems.append(f'{label} のログの知らせの番号が、記録した子の番号でない: {unknown}')
    found = [side_summary(old, problems, '旧版'), side_summary(rust, problems, 'Rust')]
    if case.dry_run:
        # `timeout -k 1 1 true` の確かめ(472〜477 行)は、`--dry-run` では Rust は流さない(結果を使わないため)。
        if any(t['argv'][1:] != [b'-k', b'1', b'1', b'true'] for t in found[0]['timeouts'][:1]) or found[0]['timeouts'][1:] or found[1]['timeouts']:
            problems.append('--dry-run の timeout の起動が、旧版は確かめの 1 回まで・Rust は 0 回でない')
        found[0] = {**found[0], 'timeouts': []}
    problems += compare_summaries(case, *found)


def side_summary(side, problems, label):
    return side.run.fixed if isinstance(side.run, FixedRun) else summary(side, problems, label)


@dataclasses.dataclass
class FixedRun:
    """Mac の固定期待から作った旧版の側の観測。"""

    fixed: dict
    log_pids: tuple = ()


# ---- 時間の比べ方 ----

def origin(run, stage):
    """その段の期限の起点(ランナーを起動する前に終わった段の記録の時刻。前の段が無ければ、本体を起動する直前)。"""
    order = [run.runners[index] for index in sorted(run.runners)]
    before = run.launched
    for record in order:
        name = record['point'].decode()
        if name == stage:
            return before
        before = run.marks.get(('bye', name)) or int(record['at']) / 1e9
    return before


def runner_pid(run, stage):
    return next((int(r['pid']) for r in run.runners.values() if r['point'].decode() == stage), None)


def missed(case, side):
    """信号を送る側の見回りが止まった最も長い秒数と、それで送れる窓を逃したか。本体がランナーを待ち続け、ランナーが自分で
    終わった回だけを測る(ほかは None。#622)。

    - 本体が先に終わったかは、道 2 では、最後の待ちの印で見る(本体の終わりに気づいた時刻は、見回りが止まると遅れるため)。
      道 1 は待ちの印が無いので、気づいた時刻だけで見る。どちらも見積もりで、見逃す形は docs/testing.md に書いた。
    - 送れる窓: `ready` は、用意の印からランナーの終わりまで。`tick` は、用意の印の後に始まった 1 秒の待ちの、始めの FRESH 秒。
      1 秒の待ちは、用意の印から 1 秒の間に始まるので、窓は「ランナーの残り - 1 秒」か FRESH 秒の短い方より短くならない。
    - `tick` の窓は 1 秒ごとに来る。止まらない見回りが「1 秒 + 窓」続いた回は、その間に送れたはずなので、逃した回に数えない。"""
    run = side.run
    kind, _, stage = case.plan[run.step][0].partition(':')
    ready, term, bye = (run.marks.get((name, stage)) for name in ('ready', 'term', 'bye'))
    if kind not in ('ready', 'tick') or ready is None or term is not None or bye is None or run.exited < bye:
        return None
    if case.road == 2 and (run.lived is None or run.lived < bye):
        return None
    window = bye - ready if kind == 'ready' else min(FRESH, bye - ready - 1)
    points = [ready, *(look for look in run.looks if ready < look < bye), bye]
    gap, since, steady = 0, ready, 0      # since: 止まらない見回りが始まった時刻
    for earlier, later in zip(points, points[1:]):
        gap = max(gap, later - earlier)
        if later - earlier >= window:
            since = later
        steady = max(steady, later - since)
    return gap, 0 < window <= gap and not (kind == 'tick' and steady >= 1 + window)


def lateness(case, side):
    """用意が間に合わなかった理由(間に合っていれば None)。この回は、合格にも不合格にも数えない。"""
    run = side.run
    if side.timed_out:
        return None
    if run.late:
        return run.late
    if run.step < len(case.plan):
        gap, over = missed(case, side) or (0, False)
        stalled = f'。信号を送る側の見回りが {gap:.2f} 秒止まり、送れる窓を逃した' if over else ''
        return f'{case.plan[run.step]} の前に終わった(終了値 {side.returncode}){stalled}'
    for name in STAGES:
        lived = run.marks[('killed', name)]
        # 後始末の子が、旧版の `pkill` の起動より長く生きていた回は、順が決まらない(競り合い)。旧版で止められた回も同じ。
        if lived is not None and (run.legacy or lived >= CLEAN_LIMIT):
            return f'{name} の後始末の子が、{lived * 1000:.0f} ミリ秒かかって、直接の子への TERM に間に合わない'
    stage = case.deadline
    if stage:
        ready = run.marks[('ready', stage)]
        if ready is None or ready >= origin(run, stage) + case.limit:
            return f'{stage} の用意の印が、期限 {case.limit} 秒に間に合わない'
    elif side.returncode in (7, 9) and not case.code124:
        return f'期限で止まらないケースが、期限で止まった(終了値 {side.returncode})'
    if case.before:
        bye = run.marks[('bye', case.before)]
        if bye is None or bye >= origin(run, case.before) + case.limit - 0.5:
            return f'{case.before} が、期限の間際まで終わらない'
    return None


def limit_of(case, stage):
    """その段の期限(秒)。"""
    if stage in ('help', 'subhelp'):
        return 20
    flag, found = (b'--probe-timeout', 60) if stage == 'probe' else (b'--run-timeout', 1800)
    args = [base.b(a) for a in case.args]
    for index, arg in enumerate(args[:-1]):
        if arg == flag and args[index + 1].isdigit():
            found = int(args[index + 1])
    return found


def hasty(case, side):
    """用意が間に合わなかった回のうち、遅れが測れないもの(=早く終わったもの)の理由。Rust の側だけに起きたときは不合格にする。

    遅れが測れるのは、信号を送る側が遅れたとき(見回りが止まった時間を測る)・段の期限が本当に過ぎたとき・競り合いのときだけ。"""
    run = side.run
    if side.timed_out or run.late:
        return None

    def spent(stage):
        """その段が、期限いっぱいまで動いたか。"""
        return run.exited - origin(run, stage) >= limit_of(case, stage) - 0.05

    if case.deadline and run.marks[('ready', case.deadline)] is None:
        return None if spent(case.deadline) else f'{case.deadline} の用意が済む前に、期限も待たずに終わった(終了値 {side.returncode})'
    if case.deadline and run.marks[('ready', case.deadline)] >= origin(run, case.deadline) + case.limit:
        return None
    if run.step < len(case.plan):
        when = case.plan[run.step][0]
        kind, _, stage = when.partition(':')
        if kind == 'grace':
            start = run.sent[-1] if run.sent else origin(run, case.deadline) + case.limit if case.deadline else run.launched
            fine = run.exited - start >= GRACE - 0.1      # 5 秒を待ち切っていれば、信号を送る側が見逃した
        else:
            fine = kind in ('ready', 'tick') and spent(stage)
        gap, over = missed(case, side) or (None, False)
        measured = '' if gap is None else f'。信号を送る側の見回りが止まったのは、最も長くて {gap:.2f} 秒'
        return None if fine or over else f'{when} の信号を送る前に、待たずに終わった(終了値 {side.returncode}{measured})'
    if side.returncode in (7, 9) and not case.deadline and not case.code124:
        stage = run.runners[max(run.runners)]['point'].decode() if run.runners else 'help'
        marks = [value for value in (run.marks[('ready', stage)], run.marks[('bye', stage)]) if value is not None]
        if not spent(stage) or any(value < origin(run, stage) + limit_of(case, stage) - 0.5 for value in marks):
            return f'{stage} が期限に間に合ったのに、期限で止まった(終了値 {side.returncode})'
    if case.before and run.marks[('bye', case.before)] is None and not spent(case.before):
        return f'{case.before} が終わる前に、期限も待たずに終わった(終了値 {side.returncode})'
    return None


def late_kind(label, reason):
    """やり直した回を数える種類(側と理由。数は伏せる)。"""
    return f'{label}: ' + re.sub(r'-?[0-9]+(\.[0-9]+)?', 'N', reason)


def early_problems(case, side, label):
    """期限と 5 秒の待ちの下限(両方の側で確かめる)。"""
    run, problems = side.run, []
    stage = case.deadline
    pid = stage and runner_pid(run, stage)
    if stage and pid:
        start, term = origin(run, stage), run.marks[('term', stage)]
        end = run.ended.get(pid)
        first = term if term is not None else end
        if first is not None and first < start + case.limit - 0.05:
            problems.append(f'{label}: 期限 {case.limit} 秒より {start + case.limit - first:.2f} 秒前に、{stage} のランナーを止めた')
        if case.road == 2:
            ones = 0
            for seconds, _ in run.wait_lines:
                if seconds == GRACE:
                    break
                ones += seconds == 1
            if ones < case.limit:
                problems.append(f'{label}: 1 秒の待ちが {ones} 回で、期限の {case.limit} 回より少ない')
            # ランナーを見つけた後の待ちの数は、期限の回数を超えない(見つけるのが遅れても、少なく数えるだけ)。
            if run.naps_before is not None and ones - run.naps_before > case.limit:
                problems.append(f'{label}: {stage} の 1 秒の待ちが {ones - run.naps_before} 回で、期限の {case.limit} 回より多い')
    for name in ('help', 'subhelp', 'probe', 'run'):
        pid, term = runner_pid(run, name), run.marks[('term', name)]
        end = run.ended.get(pid) if pid else None
        # TERM を受けても走り続けるランナーは、5 秒の猶予の前に止まらない。
        if term is not None and end is not None and run.marks[('bye', name)] is None and end - term < GRACE - 0.1 \
                and not case.plan[1:]:
            problems.append(f'{label}: TERM から {end - term:.2f} 秒で {name} のランナーが止まった({GRACE} 秒の猶予が無い)')
    return problems


def slowness(case, old, rust):
    """Rust だけに当てる上限を超えたもの(1 回だけ、単独で流し直す)。"""
    run, found = rust.run, []
    stage = case.deadline
    if stage:
        pid, ready = runner_pid(run, stage), run.marks[('ready', stage)]
        end = run.ended.get(pid, run.exited + case.settle)
        # 期限の後の 5 秒の間に信号を受けると、中止の処理がもう 1 度 5 秒を待つ。
        limit = ready + case.limit + GRACE * (1 + len(case.plan)) + max(5, case.limit * 0.1)
        if end > limit and f'codex:{stage}' not in run.left:
            found.append(f'{stage} のランナーが、上限より {end - limit:.1f} 秒長く走った')
        if run.exited > limit + 1:
            found.append(f'本体が、上限より {run.exited - limit:.1f} 秒長く走った')
    if case.plan and old.run is not None and isinstance(old.run, Run):
        a, z = old.run.exited - old.run.sent[-1], run.exited - run.sent[-1]
        if z > a + 3:
            found.append(f'最後の信号から終わるまで: 旧版 {a:.1f} 秒・Rust {z:.1f} 秒')
    return found


def short_problems(case, old, rust):
    """信号の後の 5 秒の待ち: 旧版が待ち切ったなら、Rust も待ち切る。"""
    if not case.plan or not isinstance(old.run, Run):
        return []
    a, z = old.run.exited - old.run.sent[-1], rust.run.exited - rust.run.sent[-1]
    if a >= GRACE - 0.1 > z + 0.1:
        return [f'最後の信号から終わるまで: 旧版 {a:.1f} 秒・Rust {z:.1f} 秒({GRACE} 秒の待ちが無い)']
    return []


# ---- 1 つのケース ----

@dataclasses.dataclass
class Result:
    """1 つのケースの結果(別のプロセスで流すので、数えるものも値で返す)。"""

    problems: list
    slower: list = ()        # 上限だけを超えたもの(1 回だけ、単独で流し直す)
    late: int = 0            # 用意が間に合わずにやり直した回数
    kinds: list = ()         # その側と理由
    accepted: bool = False   # 290 行の認めた差に当てはまったか
    noticed: str = None      # 後始末の道具の知らせの行の、認めた差の種類
    shown: list = None       # 偽の道具が死んだケースで、`rm` の知らせの行が出たか(旧版・Rust)
    entry: object = None     # Mac の固定期待の 1 件(流さないときは、理由の文字列)
    note: str = ''           # 不一致のときに出す、道具の解決の記録(合否には使わない)


# ---- ジョブの知らせの行 ----

SECRETS = {'HIMITSU': 'himitsu-env'}   # 知らせの行に出てはいけない、展開した後の値
SECRET_PROMPT = b'himitsu-prompt\n'
SIGNAL_TEXTS = (b'Hangup', b'Terminated', b'Killed', b'File size limit exceeded', b'Segmentation fault', b'Aborted',
                b'Quit', b'Alarm clock', b'User defined signal 1', b'User defined signal 2', b'Bus error')
# 知らせの行の命令の字面は、旧版の本文の字面だけ(展開した後の値は入らない)。
NOTICE_COMMANDS = {
    b"LC_ALL=C grep -q '[^[:space:]]' \"$PROMPT_FILE\" 2> /dev/null", b'timeout -k 1 1 true > /dev/null 2>&1',
    b'gtimeout -k 1 1 true > /dev/null 2>&1', b'grep -qw -- "$WRITE_NAME" "$HELP_OUT" 2> /dev/null',
    b'grep -qw -- "$WRITE_VALUE" "$HELP_OUT" 2> /dev/null', b'cat "$2" 2> /dev/null', b'cat "$PROBE_OUT" 2> /dev/null',
    b'cat "$RAW_OUT" 1>&9 2> /dev/null', b'cat "$RAW_OUT"', b'rm -rf "$STATE_DIR"',
    b'"$TIMEOUT_BIN" -k "$KILL_GRACE" "$rt_secs" "$@" 7>&- 8>&- 9>&-', b'"$@" 7>&- 8>&- 9>&-',
    b'sleep 1', b'sleep "$KILL_GRACE"',
}


def notice_commands(text):
    """知らせの行の、命令の字面の並び。"""
    found = []
    for line in re.findall(rb'^implement-agent\.sh: line [0-9]+: +(?:[0-9]+|<pid>) (.*)$', text, re.M):
        name = max((name for name in SIGNAL_TEXTS if line.startswith(name)), key=len, default=None)
        if name is None:
            found.append(line)
            continue
        rest = line[max(len(name), 24):]
        found.append(rest[len(b'(core dumped) '):] if rest.startswith(b'(core dumped) ') else rest)
    return found


def notice_problems(rust):
    """Rust の知らせの行(stderr とログ)の命令の字面が、固定した一覧の物だけであること。"""
    texts = [rust.stderr, *(value for _, _, value in rust.tree.values() if isinstance(value, bytes))]
    return [f'知らせの行の命令の字面が、固定した一覧に無い: {command!r:.200}' for text in texts
            for command in notice_commands(text) if command not in NOTICE_COMMANDS]


def died_problems(old, rust):
    """偽の道具が死んだ回数。1 回も死ななければ、比べる前提が成り立たない。"""
    if not old or old != rust:
        return [f'偽の道具が死んだ回数: 旧版 {old}・Rust {rust}(1 回以上で、同じでなければならない)']
    return []


def match_raw_err(case, old, rust):
    """中止の処理と、罠の無い信号の後始末は、`2>raw.err` が効いたまま走る。知らせの行は、残った raw.err に入る。全文を
    固定と比べ、Rust の側を旧版の全文に替える(残りの全部を比べるため)。"""
    found = []
    for side in (old, rust):
        names = [key for key in side.tree if re.search(r'/implement-[^/]+/raw\.err$', key)]
        found.append(side.tree[names[0]][2] if len(names) == 1 else names)
    if found != [case.notice.old, case.notice.rust]:
        return [f'残った raw.err の全文が固定と違う: 期待 {[case.notice.old, case.notice.rust]!r}・実際 {found!r}']
    kind, mode, _ = rust.tree[names[0]]
    rust.tree[names[0]] = (kind, mode, case.notice.old)
    rust.masked = None
    return []


def match_notice(case, root, old, rust):
    """認めた差: 知らせの行のちょうど 1 つが、旧版も Rust も固定した字面と同じで、ほかの知らせの行は互いに同じことを確かめる。
    その後、残りの全部を比べるために、Rust のその行を旧版の字面に替える(番号は残す。行は取り除かない)。"""
    if case.notice.where != 'stderr':
        return match_raw_err(case, old, rust)
    codeset = base.locale_codeset(base.case_entries(case, root, legacy=False))
    for side in (old, rust):
        side.masked = base.mask_side(case, root, side)
    want_old, want_rust = case.notice.old, case.notice.rust

    def notices(text):
        return [line for line in base.mask_pids(text)[0].split(b'\n') if b': <pid> ' in line]

    ours, theirs = notices(base.normalize_old(old.masked.stderr, codeset)), notices(rust.masked.stderr)
    changed = [pair for pair in zip(ours, theirs) if pair[0] != pair[1]]
    if len(ours) != len(theirs) or changed != [(want_old, want_rust)]:
        return [f'知らせの行が固定と違う: 期待 {[want_old, want_rust]!r}・旧版 {ours!r}・Rust {theirs!r}']
    lines = rust.masked.stderr.split(b'\n')
    for index, line in enumerate(lines):
        text, pids = base.mask_pids(line)
        if text == want_rust:
            lines[index] = want_old.replace(b'<pid>', b'%5d' % pids[0])
    rust.masked.stderr = b'\n'.join(lines)
    return []


def check_legacy_allowed(case):
    """Mac では、読むファイルを書き先と同じファイルに替えるケースの旧版を流さない。Mac の `cat` には同じファイルの確かめが
    無く、上限まで書き続ける。Linux でも、書ける大きさの上限を必ず付ける。"""
    if case.group not in SAME_FILE_GROUPS:
        return
    if not base.LINUX or sys.platform != 'linux':
        raise AssertionError(f'Mac で旧版を流してはいけないケース(cat が書き続ける): {case.name}')
    if not case.cap:
        raise AssertionError(f'書ける大きさの上限の無い「同じファイル」のケース: {case.name}')


def one_side(case, root, legacy, expected_left=None):
    if legacy:
        check_legacy_allowed(case)
    if case.corefull:
        with CORES:
            return flow_side(case, root, legacy, expected_left)
    return flow_side(case, root, legacy, expected_left)


def flow_side(case, root, legacy, expected_left):
    run = Run(case, expected_left)
    run.given = base.case_entries(case, root, legacy)
    return base.run_side(case, root, legacy, run)


def size_at(case, root):
    """ログの目印の始め + d バイトの位置(上限の無い旧版のログから)。"""
    side = one_side(dataclasses.replace(case, fsize_at=None, fsize=None, ignore=()), root, True)
    logs = [value for _, _, value in side.tree.values() if isinstance(value, bytes) and value.startswith(base.LOG_LEAD)]
    needle, delta = case.fsize_at
    if len(logs) != 1 or logs[0].count(needle) != 1:
        raise AssertionError(f'上限の位置を決める目印がログに 1 つでない: {needle!r}')
    return logs[0].index(needle) + delta


def killed_texts(case, root, side):
    """知らせの行が入りうる物(stderr と、残った保護領域のファイル)。"""
    codeset = base.locale_codeset(base.case_entries(case, root, True))
    return [base.normalize_old(side.stderr, codeset),
            *(value for key, (_, _, value) in side.tree.items() if '/implement-' in key and isinstance(value, bytes))]


def resolution_note(case, root, side):
    """不一致のときの記録: 起動したランナーの段と、PATH の要素ごとの codex の実体(始めのフォルダから見たもの)。"""
    path = next((e.split(b'=', 1)[1] for e in side.run.given if e.startswith(b'PATH=')), b'')
    here = root / case.cwd if case.cwd != 'GONE' else root / 'gone'
    found = []
    for element in path.decode(errors='replace').split(':'):
        place = here / (element or '.') / 'codex'
        found.append(f'{element or "(空)"}: {os.path.realpath(place) if place.exists() else "無い"}')
    stages = [(r['point'].decode(), r['argv'][0].decode(errors='replace'), r.get('cwd', b'').decode(errors='replace'))
              for r in side.records.get('codex', [])]
    return f'ランナーの記録(段・argv[0]・cwd) {stages}・PATH の codex {found}'.replace(str(root), '@R')[:base.SMALL]


def sort_fixed_removals(side):
    """Mac の固定期待と比べる前に、Rust の `rm` の失敗の行を、固定期待と同じく名前の順にする。"""
    for name, value in (side.masked.removals or {}).items():
        kind, mode, _ = side.masked.tree[name]
        side.masked.tree[name] = (kind, mode, value)


# 期限の秒数が出る所: 時間切れの文と、ログの「タイムアウト」の行。
STATED = re.compile('(プローブに |本実行で |タイムアウト: プローブ | / プローブ | / 本実行 )([0-9]+)(?= 秒)'.encode())


def at_first(case, limit, side):
    """やり直しの長い期限で流した結果の秒数を、最初の期限へ読み替える(#620)。Mac の固定期待は、最初の期限で作ったためである。

    読み替えるのは、その回に渡した期限と同じ秒数だけ。始めから最初の期限の秒数が出ていれば、渡していない秒数なので、一致しない字にする。"""
    first = case.ladder[0] if case.ladder else limit
    if limit == first:
        return side

    def number(found):
        lead, value = found.group(1), found.group(2)
        if value == b'%d' % limit:
            return lead + b'%d' % first
        return lead + (value + '(渡した期限でない)'.encode() if value == b'%d' % first else value)
    masked = side.masked
    texts = {name: STATED.sub(number, text) for name, text in (masked.texts or {}).items()}
    tree, removals = dict(masked.tree), dict(masked.removals or {})
    for name, text in texts.items():
        kind, mode, _ = tree[name]
        tree[name] = (kind, mode, base.sha256_bytes(text))
        if name in removals:
            removals[name] = base.sha256_bytes(base.sorted_removals(text))
    return dataclasses.replace(side, masked=dataclasses.replace(
        masked, stdout=STATED.sub(number, masked.stdout), stderr=STATED.sub(number, masked.stderr), tree=tree, texts=texts, removals=removals))


def run_case(case, root, expected=None):
    """旧版と Rust を流して比べる。expected は、Mac の固定期待の 1 件(旧版を流さない)。"""
    result = Result([])
    reasons, rust = [], None
    try:
        if case.fsize_at is not None:
            case = dataclasses.replace(case, fsize=size_at(case, root))
        if case.room is not None:
            note = f'NOTE: ログ: {root}/{base.FIRST_LOG}\n'.encode()
            case = dataclasses.replace(case, fsize=base.NEARLY + len(note) + case.room)
        for limit in case.ladder or (None,) * 3:
            now_case = case.at(limit) if limit else case
            old = reference = reason = None
            result.accepted = False
            if expected is None:
                old = one_side(now_case, root, True)
                reason = lateness(now_case, old)
                if reason is None and stopped_at_290(old.returncode, old.stderr):
                    result.accepted = True
                    plain = dataclasses.replace(now_case, env={**now_case.env, 'LC_ALL': 'C'})
                    old = as_locale(one_side(plain, root, True), base.b(now_case.env['LC_ALL']))
                if reason is None and base.needs_reference(now_case, old):
                    reference = one_side(dataclasses.replace(now_case, stderr='pipe'), root, True)
                    reference = reference if str(base.OLD).encode() in reference.stderr else None
            label = '旧版'
            if reason is None:
                left = old.run.left if old else expected['run']['left']
                rust = one_side(now_case, root, False, left)
                reason, label = lateness(now_case, rust), 'Rust'
                early = reason and hasty(now_case, rust)
                if early:
                    result.problems = [f'Rust だけが早く終わった: {early}({reason})']
                    return result
            if reason is not None:
                reasons.append(reason)
                result.late += 1
                result.kinds = [*result.kinds, late_kind(label, reason)]
                continue
            if old is None:
                rust = at_first(case, limit, rust)
                old = fixed_side(expected, root, rust)
                sort_fixed_removals(rust)
            if now_case.dying:
                result.shown = [any(re.search(rb'^implement-agent\.sh: line (149|150): .*Killed', text, re.M) for text in texts)
                                for texts in (killed_texts(now_case, root, old), killed_texts(now_case, root, rust))]
                result.problems = died_problems(old.run.died, rust.run.died)
            if expected is None:
                result.problems += notice_problems(rust)
            if now_case.notice:
                result.problems += match_notice(now_case, root, old, rust)
                result.noticed = now_case.notice.kind
            result.problems += base.compare_sides(now_case, root, old, rust, reference, compare_tools)
            if old.timed_out or rust.timed_out:
                return result
            if result.accepted:
                result.problems += left_problems(old.run.left, rust.run.left)
            if isinstance(old.run, Run):
                result.problems += early_problems(now_case, old, '旧版')
            result.problems += memory_problems(now_case, rust.run)
            result.problems += early_problems(now_case, rust, 'Rust') + short_problems(now_case, old, rust)
            if isinstance(old.run, Run) and old.run.fed != rust.run.fed:
                result.problems.append(f'本体が死んだ後の FIFO の書き手: 旧版 {old.run.fed}・Rust {rust.run.fed}')
            if isinstance(old.run, Run) and old.run.input_free != rust.run.input_free:
                result.problems.append(f'本体が死んだ後、標準入力の読み口がすぐに無くなったか: 旧版 {old.run.input_free}・Rust {rust.run.input_free}')
            result.slower = slowness(now_case, old, rust)
            if expected is None:
                result.entry = fixed_entry(case, root, at_first(case, limit, old))
            return result
        result.problems = [f'用意が最後まで間に合わない: {reasons}']
    except base.Mismatch as error:
        result.problems = [str(error)]
    except Exception:  # noqa: BLE001  比較器の誤りもケースの不合格として出す
        result.problems = [f'比較器の例外: {traceback.format_exc()[-1500:]}']
    finally:
        if result.problems and rust is not None:
            result.note = resolution_note(case, root, rust)
        base.remove_root(root)
    return result


# ---- 群 ----

HOLD = 'hold 75'
REST, REST_LIMIT = 1_000_000, 10   # 本体が死んだ後に FIFO へ書くバイト数(パイプの容量 65,536 を超える)と、書く秒数の上限
DRIP, DRIPS = 3, 30                # 書き口を開いたまま、少しずつ書く秒数と回数
INPUT_LIMIT = 1                    # 本体が死んだ後、標準入力の読み口が無くなるのを待つ秒数(道 2 の待ちの 5 秒より短い)
PART = out(b'part\n')
OBEY = text_of(PART, 'ready', HOLD)                                    # TERM で終わる(既定の扱い)
IGNORE = text_of(PART, f'ignore {int(signal.SIGTERM)}', 'ready', HOLD)   # TERM を無視する
STAY = text_of(PART, 'onterm stay', 'ready', HOLD)                     # TERM の時刻を残して走り続ける
HELP = b'usage --sandbox <workspace-write>\n'
STAGES = ('help', 'probe', 'run')
ENDS = {'終わる': OBEY, '無視': IGNORE}
WHO = {'本体': False, 'グループ': True}


def adder(cases, group, **common):
    def add(label, args=VALID, **kw):
        road = kw.get('road', 1)
        env = kw.pop('env', None)
        if road == 2:
            env = {'PATH': ROAD_2, **(env or {})}
        cases.append(RunCase(group, label, args, env=env, **{**common, **kw}))
    return add


def both(add, label, args=VALID, **kw):
    for road in (1, 2):
        add(f'{label}-道{road}', args, road=road, **kw)


def group_inherited():
    """R4X-2 の比較器で境界に届くケースを、成功する台本で最後まで流す。"""
    names = json.loads(base.INHERITED.read_text(encoding='utf-8'))['cases']
    known = {case.name: case for case in base.all_cases('full')}
    fields = [f.name for f in dataclasses.fields(base.Case)]
    cases = []
    for name in names:
        case = known[name]
        values = {field: getattr(case, field) for field in fields}
        values.update(group='引き継ぎ', label=name, expect=None, repeat=1)
        found = RunCase(**values)
        cases.append(found)
        # 道 2 では、期限 0 秒は起動の直後に止めるので、ランナーの出力が決まらない(競り合い)。
        small = any(base.b(a).strip(b'0') == b'' and a for a in case.args)
        if base.static_mac_reason(case) is None and not small and not uses_plain_path(case):
            cases.append(dataclasses.replace(found, group='引き継ぎ(道 2)', road=2, env=second_path(case),
                                             legacy_env=None))
    return cases


def uses_plain_path(case):
    """PATH の置き換えができない形(timeout の無い PATH を自分で作っているケース)。"""
    path = (case.env or {}).get('PATH')
    return path is not None and '/usr/bin:/bin' not in str(path)


def second_path(case):
    env = dict(case.env or {})
    env['PATH'] = str(env.get('PATH', '@OBS:/usr/bin:/bin')).replace('/usr/bin:/bin', '@R/obs/nt')
    return env


def group_help():
    cases = []
    add = adder(cases, 'ヘルプ照合')
    none = text_of(out(b'none\n'))
    texts = {
        '1回目で見つかる': (HELP, None), '2回目で見つかる': (b'none\n', HELP),
        '2つに分かれる': (b'x --sandbox y\n', b'workspace-write\n'), 'フラグだけ': (b'--sandbox\n', b'none\n'),
        '値だけ': (b'none\n', b'workspace-write\n'), '前に字': (b'x--sandbox workspace-write\n', b'none\n'),
        '後ろに字': (b'--sandboxed workspace-write\n', b'none\n'), '値の後ろに-all': (b'--sandbox workspace-write-all\n', b'none\n'),
        '値の後ろに_': (b'--sandbox workspace-write_\n', b'none\n'), '値の前に_': (b'--sandbox _workspace-write\n', b'none\n'),
        '値の後ろに数': (b'--sandbox workspace-write2\n', b'none\n'), '前に-': (b'---sandbox workspace-write\n', b'none\n'),
        '同じ行の2つ目': (b'x--sandbox --sandbox workspace-writes workspace-write\n', b'none\n'),
        '改行なし': (b'--sandbox workspace-write', None), '空': (b'', b''), 'CR': (b'--sandbox\r\nworkspace-write\r\n', None),
        '2回目の始めにつながる': (b'none --sand', b'box workspace-write\n'),
        'NUL': (b'\0--sandbox\0workspace-write\0\n', None), 'NULの行': (b'a\0b\n--sandbox workspace-write\n', None),
    }
    for label, (first, second) in texts.items():
        acts = {'help': text_of(out(first))}
        if second is not None:
            acts['subhelp'] = text_of(out(second))
        add(label, acts=acts)
        if label in ('1回目で見つかる', '2回目で見つかる', '2つに分かれる', 'フラグだけ', '前に字', '空'):
            add(f'{label}-道2', acts=acts, road=2)
    add('stderrだけ', acts={'help': text_of(err(HELP))})
    add('stdoutとstderrに分かれる', acts={'help': text_of(out(b'--sandbox\n'), err(b'workspace-write\n'))})
    add('大きい', acts={'help': text_of('fill 1 40000 ' + b'padding line\n'.hex(), out(HELP))})
    add('大きい1行', acts={'help': text_of('fill 1 300000 ' + b'ab '.hex(), out(HELP))})
    add('大きいが無い', acts={'help': text_of('fill 1 40000 ' + b'padding line\n'.hex()), 'subhelp': none})
    for status in (1, 2, 126, 127, 137):
        add(f'終了値{status}', acts={'help': text_of(out(HELP), f'exit {status}')})
    add('終了値1-無い', acts={'help': text_of(out(b'none\n'), 'exit 1'), 'subhelp': none})
    add('終了値124', acts={'help': text_of(out(HELP), 'exit 124')}, code124=True)
    add('2回目の終了値124', acts={'help': none, 'subhelp': text_of(out(HELP), 'exit 124')}, code124=True)
    both(add, 'SEGVで死ぬ', acts={'help': text_of(out(HELP), f'die {int(signal.SIGSEGV)}')}, core1=True)
    both(add, 'KILLで死ぬ-無い', acts={'help': text_of(out(b'none\n'), 'die 9'), 'subhelp': none})
    both(add, 'TERMで死ぬ', acts={'help': text_of(out(HELP), 'die 15')})
    # 日本語と不正なバイトの隣(地域設定で結果が変わる)。
    beside = {'は--sandbox': 'は--sandboxの workspace-writeを\n'.encode(), '値だけ日本語': '--sandbox は workspace-write。\n'.encode(),
              '前だけ日本語': 'は--sandbox workspace-write\n'.encode(), '不正なバイト': b'\xff--sandbox workspace-write\xfe\n',
              '続きのバイト': b'\x81--sandbox workspace-write\n', '全角の空白': '\u3000--sandbox\u3000workspace-write\u3000\n'.encode()}
    for name, env in (('C', {'LC_ALL': 'C'}), ('C.UTF-8', {'LC_ALL': 'C.UTF-8'}), ('ja_JP.UTF-8', {'LC_ALL': 'ja_JP.UTF-8'}),
                      ('既定', None)):
        for label, data in beside.items():
            add(f'{label}[{name}]', acts={'help': text_of(out(data)), 'subhelp': none}, env=env, rust_grep=True)
        add(f'離れた日本語[{name}]', acts={'help': text_of(out('使い方 --sandbox workspace-write 値\n'.encode()))}, env=env)
        add(f'隣と2つ目の行[{name}]', env=env, rust_grep=True,
            acts={'help': text_of(out('は--sandboxは\n --sandbox workspace-write\n'.encode()))})
    euc = {'LOCPATH': '@LOC', 'LC_ALL': 'ja_JP.eucJP'}
    for label, data, launched in (('日本語なし', HELP, False), ('日本語あり', '使い方 --sandbox workspace-write 値\n'.encode('euc_jp'), True),
                                  ('隣が日本語', 'は--sandboxは workspace-write\n'.encode('euc_jp'), True)):
        add(f'{label}[eucJP]', acts={'help': text_of(out(data)), 'subhelp': none}, env=euc, eucjp=True, rust_grep=launched)
    for road in (1, 2):
        add(f'時間切れ-1回目-道{road}', road=road, acts={'help': OBEY}, deadline='help', ladder=(20, 20, 20))
        add(f'時間切れ-2回目-道{road}', road=road, acts={'help': none, 'subhelp': STAY}, deadline='subhelp',
            ladder=(20, 20, 20))
    return cases


def group_probe():
    cases = []
    add = adder(cases, 'プローブ')
    for status in (1, 3, 126, 127, 137, 143, 255):
        add(f'終了値{status}', acts={'probe': text_of(out(b'why\n'), err(b'reason\n'), f'exit {status}')})
    both(add, '終了値3', acts={'probe': text_of(out(b'why\n'), err(b'reason\n'), 'exit 3')})
    add('終了値124', acts={'probe': text_of(PART, 'exit 124')}, code124=True)
    both(add, '終了値124', acts={'probe': text_of(PART, 'exit 124')}, code124=True)
    both(add, '空の出力', acts={'probe': text_of('exit 0')})
    add('stderrだけ', acts={'probe': text_of(err(b'model: e-1\nonly\n'))})
    add('改行だけ', acts={'probe': text_of(out(b'\n'))})
    add('NULだけ', acts={'probe': text_of(out(b'\0'))})
    both(add, 'SEGVで死ぬ', acts={'probe': text_of(PART, f'die {int(signal.SIGSEGV)}')}, core1=True)
    both(add, 'INTで死ぬ', acts={'probe': text_of(PART, 'default 2', 'die 2')})
    version = b'OpenAI Codex v1.2.3-rc.1+b\n'
    many = b'x\n' * 199
    reads = {
        'stderrの両方': (b'pong\n', version + b'model: gpt-x\n'), 'stdoutの両方': (version + b'model: gpt-x\n', b''),
        'stderrが先': (b'model: from-out\n' + version, b'model: from-err\n'), '最初の行を取る': (b'pong\n', b'model: a\nmodel: b\n'),
        '200行目': (b'pong\n', many + b'model: at-200\n'), '201行目': (b'pong\n', many + b'x\nmodel: at-201\n'),
        '201行目からstdoutへ': (b'model: out\n', many + b'x\nmodel: at-201\n'), '空の行も数える': (b'pong\n', b'\n' * 200 + b'model: z\n'),
        '改行の無い最後の行': (b'pong\n', b'model: last'), '制御文字': (b'pong\n', b'model: a\x01b\x7fc\x1b[0m\n'),
        'C1': (b'pong\n', b'model: a\xc2\x85b\xc2\x9fc\xc2\xa0d\n'), 'NULを含む': (b'pong\n', b'mo\0del: n\0ul\n'),
        '空白で切れる': (b'pong\n', b'model: a b\nOpenAI Codex v9 z\n'), 'タブで切れる': (b'pong\n', b'model: a\tb\n'),
        '値なし': (b'pong\n', b'model: \nmodel:x\n model: y\n'), '版の形が違う': (b'pong\n', b'OpenAI Codex vX\nOpenAI Codex v\n'),
        '版の後ろ': (b'pong\n', b'OpenAI Codex v1.2_3 (x)\n'), '日本語の値': (b'pong\n', 'model: 模型—é\n'.encode()),
        '不正なバイト': (b'pong\n', b'model: \xff\xfe\x80z\n'), 'CR': (b'pong\n', b'model: a\r\n'),
    }
    for length in (199, 200, 201):
        reads[f'{length}字'] = (b'pong\n', b'model: ' + b'm' * length + b'\n')
        reads[f'{length}字の日本語'] = (b'pong\n', b'model: ' + '字'.encode() * length + b'\n')
    reads['200字の後の継続バイト'] = (b'pong\n', b'model: ' + b'm' * 199 + '字'.encode() + b'z\n')
    for label, (first, second) in reads.items():
        add(f'読み取り[{label}]', acts={'probe': text_of(out(first), err(second))})
        if label in ('stderrの両方', '制御文字', 'C1', '200字の日本語'):
            add(f'読み取り[{label}]-道2', acts={'probe': text_of(out(first), err(second))}, road=2)
    for name in ('C.UTF-8', 'ja_JP.UTF-8'):
        add(f'読み取り[日本語の値]-{name}', acts={'probe': text_of(out(b'p'), err(reads['日本語の値'][1]))}, env={'LC_ALL': name})
    model = VALID + ['--model', 'gpt-5']
    add('--modelあり', model, acts={'probe': text_of(out(b'pong\n'), err(version + b'model: other\n'))})
    add('--modelあり-失敗', model, acts={'probe': text_of(out(b'pong\n'), err(version), 'exit 1')})
    add('失敗でも読む', acts={'probe': text_of(out(b'pong\n'), err(version + b'model: m\n'), 'exit 1')})
    add('大きい出力', acts={'probe': text_of('fill 1 30000 ' + b'0123456789\n'.hex(), 'exit 2')})
    return cases


def group_run():
    cases = []
    add = adder(cases, '本実行')
    outputs = {'空': b'', 'NUL': b'a\0b\0\n', '改行なし': b'tail', '不正なバイト': b'\xff\xfe\n', '囲みと同じ字': b'```\n### x\n```\n'}
    for label, data in outputs.items():
        add(f'生出力[{label}]', acts={'run': text_of(out(data))})
        add(f'生出力[{label}]-失敗', acts={'run': text_of(out(data), err(b'E' + data), 'exit 5')})
    add('生出力[大きい]', acts={'run': text_of('fill 1 60000 ' + b'0123456789abcdef\n'.hex())})
    add('生出力[大きい]-失敗', acts={'run': text_of('fill 1 60000 ' + b'0123456789abcdef\n'.hex(), 'fill 2 9000 ' + b'err\n'.hex(), 'exit 1')})
    add('生出力[大きい]-stdoutがパイプ', acts={'run': text_of('fill 1 60000 ' + b'0123456789abcdef\n'.hex())}, stdout='pipe')
    mixed = [line for index in range(40) for line in (out(b'o%d\n' % index), err(b'e%d\n' % index))]
    add('同時に書く', acts={'run': text_of(*mixed, 'exit 1')})
    for status in (1, 2, 7, 126, 127, 137, 143, 255):
        add(f'終了値{status}', acts={'run': text_of(PART, err(b'E\n'), f'exit {status}')})
    both(add, '終了値1', acts={'run': text_of(PART, err(b'E\n'), 'exit 1')})
    both(add, '終了値124', acts={'run': text_of(PART, err(b'E\n'), 'exit 124')}, code124=True)
    # USR1 の番号は Mac と違う(終了値に出る)。BUS も同じ。
    for name in ('KILL', 'SEGV', 'ABRT', 'HUP', 'QUIT', 'TERM', 'INT', 'PIPE', 'USR1', 'XFSZ', 'ALRM'):
        number = int(getattr(signal, 'SIG' + name))
        both(add, f'{name}で死ぬ', acts={'run': text_of(PART, err(b'E\n'), f'die {number}')}, core1=True)
    for name in ('SEGV', 'ABRT'):
        number = int(getattr(signal, 'SIG' + name))
        both(add, f'{name}で死ぬ-core', acts={'run': text_of(PART, f'die {number}')}, corefull=True)
    both(add, 'SEGVで死ぬ-ja', acts={'run': text_of(PART, 'die 11')}, core1=True, env={'LANG': 'ja_JP.UTF-8'})
    prompts = {'NUL': b'a\0b\0\0c\n', 'NULだけ': b'\0', '末尾の改行': b'line\n\n\n', '改行だけ': b' \n\n', '-で始まる': b'- item\nx\n',
               '--で始まる': b'--help\n', '100000バイト': b'a' * 100000, '99999バイトと改行': b'a' * 99999 + b'\n',
               '不正なバイト': b'\xff\xfe x\n', '日本語': 'こんにちは\n'.encode(), 'タブと空白': b' \t x \t\n', 'NULと-': b'\0-x\n',
               'NULの後の改行': b'x\n\0\n\0'}
    for label, data in prompts.items():
        add(f'プロンプト[{label}]', setup=base.layout(prompt=data))
        if label in ('NUL', '末尾の改行', '-で始まる', '100000バイト'):
            add(f'プロンプト[{label}]-道2', setup=base.layout(prompt=data), road=2)
    add('プロンプト[NUL]-ja', setup=base.layout(prompt=prompts['NUL']), env={'LANG': 'ja_JP.UTF-8'})
    for label, value in (('ふつう', 'gpt-5'), ('空', ''), ('空白', 'a b'), ('-で始まる', '-m')):
        add(f'--model[{label}]', VALID + ['--model', value])
        add(f'--model[{label}]と-で始まるプロンプト', VALID + ['--model', value], setup=base.layout(prompt=b'- x\n'))
    add('--model-道2', VALID + ['--model', 'gpt-5'], road=2)
    add('--cwdを変える', acts={'run': text_of(out(b'x\n'), sh("echo made >'@R/work/new.txt'"))})
    add('stderrだけ', acts={'run': text_of(err(b'E\n'))})
    return cases


def with_time(stage):
    return VALID + [{'probe': '--probe-timeout', 'run': '--run-timeout'}[stage], '@T']


LADDER = (3, 6, 12)


def expect_child_term(side, root, legacy):
    """直接の子(孫)が、KILL まで待たされずに、TERM で終わる。"""
    run = side.run
    if not isinstance(run, Run):
        return []
    term = run.marks[('term', run.case.deadline)]
    ends = [run.ended.get(pid) for pid, (role, _) in run.known.items() if role.startswith('孫:')]
    if term is None or len(ends) != 1 or ends[0] is None or ends[0] - term > GRACE - 1:
        return [f'直接の子が TERM で終わらない(TERM {term}・終わり {ends})']
    return []


def group_deadline():
    cases = []
    add = adder(cases, '時間切れ')
    for stage in ('probe', 'run'):
        args = with_time(stage)
        for road in (1, 2):
            def one(label, text, **kw):
                add(f'{stage}-{label}-道{road}', args, road=road, acts={stage: text},
                    **{'deadline': stage, 'ladder': LADDER, **kw})

            one('TERMで終わる', text_of(PART, 'onterm exit 0', 'ready', HOLD))
            one('TERMの既定で終わる', OBEY)
            one('TERMで走り続ける', STAY)
            one('TERMを無視', IGNORE)
            for mode in ('same', 'setpgid', 'setsid'):
                # setpgid・setsid の孫には届かない(旧版と同じ。残る数を比べ、後で止める)。
                one(f'孫が{mode}', text_of(PART, f'grand {mode} default 60', 'onterm exit 0', 'ready', HOLD))
            if road == 2:
                # ランナーが TERM の後も走り続けるので、直接の子へ別に送る TERM(旧版の `pkill -P`)が、グループの違う孫に届く。
                one('孫がsetpgidで、ランナーは走り続ける', text_of(PART, 'grand setpgid default 60', 'onterm stay', 'ready', HOLD),
                    expect=expect_child_term)
            one('孫がsameで無視', text_of(PART, 'grand same ignore 60', 'onterm exit 0', 'ready', HOLD),
                settle=GRACE + 2.0)
            for status in (0, 137, 143):
                one(f'期限の後に終了値{status}', text_of(PART, f'onterm exit {status}', 'ready', HOLD))
                one(f'期限の前に終了値{status}', text_of(PART, 'ready', 'sleep 1000', f'exit {status}'), deadline=None,
                    before=stage, ladder=(5, 10, 20))
            one('stderrと一緒', text_of(PART, err(b'why\n'), 'onterm exit 3', 'ready', HOLD))
    for stage in ('probe', 'run'):
        # TERM の罠の中で、短い外部の命令を動かすランナー。旧版は、`pkill` の起動の間に、その命令が終わる。
        for number in range(3):
            add(f'{stage}-TERMの後始末-{number}-道2', with_time(stage), road=2, deadline=stage, ladder=LADDER,
                acts={stage: text_of(PART, 'onterm clean 3', 'ready', HOLD)})
        # 後始末の子が TERM の前から居ると、直接の子へすぐに TERM を送る誤りを、必ず見つけられる。
        add(f'{stage}-TERMの後始末-先に作った子-道2', with_time(stage), road=2, deadline=stage, ladder=LADDER,
            acts={stage: text_of(PART, 'onterm finish 3', 'ready', HOLD)})
    for road in (1, 2):
        add(f'実行の期限が長い-道{road}', with_time('run'), road=road, acts={'run': OBEY}, deadline='run', ladder=(11, 22))
    return cases


def plan_when(road, stage):
    return f'{"tick" if road == 2 else "ready"}:{stage}'


def expect_left(*names):
    """本体が信号ですぐに終わり、`names` を残すこと(待ってから終わる誤りを、かかった時間でなく、残った物で見つける)。"""
    def check(side, root, legacy):
        run = side.run
        lost = [name for name in names if name not in run.left] if isinstance(run, Run) else []
        return [f'本体が終わった後に、{" と ".join(lost)} が残らない: {run.left}'] if lost else []
    return check


def group_signals():
    cases = []
    add = adder(cases, '走行中の信号')
    for who, group in WHO.items():
        for road in (1, 2):
            for stage in STAGES:
                for name in ('TERM', 'HUP', 'INT'):
                    for end, text in ENDS.items():
                        add(f'{who}-道{road}-{stage}-{name}-{end}', road=road, acts={stage: text},
                            plan=((plan_when(road, stage), name, group),))
            # 中止の 5 秒の間の 2 回目の信号。道 1 は、timeout の -k 5 が残りを止める。
            for name in ('TERM', 'HUP', 'INT', 'QUIT'):
                add(f'{who}-道{road}-2回目{name}', road=road, acts={'run': IGNORE}, settle=GRACE + 2.0 if road == 1 else 1.0,
                    expect=expect_left('codex:run', f'代わり:{GRACE}') if (who, road, name) == ('本体', 2, 'TERM') else None,
                    plan=((plan_when(road, 'run'), 'TERM', group), ('grace:1', name, group)))
            for first, second in (('INT', 'INT'), ('HUP', 'TERM')):
                add(f'{who}-道{road}-{first}の後の{second}', road=road, acts={'run': IGNORE},
                    settle=GRACE + 2.0 if road == 1 else 1.0,
                    plan=((plan_when(road, 'run'), first, group), ('grace:1', second, group)))
            for status in (0, 1):
                text = text_of(PART, 'ready', 'sleep 3000', f'exit {status}')
                add(f'{who}-道{road}-走行中のQUIT-終了値{status}', road=road, acts={'run': text}, core1=True,
                    plan=((plan_when(road, 'run'), 'QUIT', group),))
            for name in ('PIPE', 'ALRM', 'USR1', 'XFSZ'):
                add(f'{who}-道{road}-走行中の{name}', road=road, acts={'run': IGNORE}, core1=True, settle=1.0,
                    plan=((plan_when(road, 'run'), name, group),))
                add(f'{who}-道{road}-5秒の間の{name}', road=road, acts={'run': IGNORE}, core1=True,
                    settle=GRACE + 2.0 if road == 1 else 1.0,
                    plan=((plan_when(road, 'run'), 'TERM', group), ('grace:1', name, group)))
        for stage in ('probe', 'run'):
            for name in ('TERM', 'HUP', 'INT', 'QUIT'):
                add(f'{who}-期限の後の5秒の間の{name}-{stage}', with_time(stage), road=2, acts={stage: IGNORE}, core1=True,
                    deadline=stage, ladder=LADDER, plan=(('grace:1', name, group),))
                # 次の信号は、中止の処理の 5 秒の間に届ける(QUIT では中止の処理へ入らないので、ここには入れない)。
                if name != 'QUIT':
                    add(f'{who}-期限の後の{name}の次のTERM-{stage}', with_time(stage), road=2, acts={stage: IGNORE},
                        deadline=stage, ladder=LADDER, settle=1.0,
                        plan=(('grace:1', name, group), ('grace:2', 'TERM', group)))
    for road in (1, 2):
        when = plan_when(road, 'run')
        for mode in ('same', 'setpgid', 'setsid'):
            for how in ('default', 'ignore'):
                add(f'孫が{mode}-{how}-道{road}', road=road, settle=GRACE + 1.0,
                    acts={'run': text_of(PART, f'grand {mode} {how} 60', 'ready', HOLD)}, plan=((when, 'TERM', False),))
        for ignored in ('TERM', 'HUP', 'INT'):
            text = text_of(PART, 'ready', 'sleep 1500', 'exit 0')
            add(f'起動時に無視{ignored}-道{road}', road=road, acts={'run': text}, ignore=(SIGNALS[ignored],),
                plan=((when, ignored, False),))
            add(f'起動時に無視{ignored}-別の信号-道{road}', road=road, acts={'run': IGNORE}, ignore=(SIGNALS[ignored],),
                plan=((when, 'HUP' if ignored == 'TERM' else 'TERM', False),))
        for blocked in ('TERM', 'INT'):
            text = text_of(PART, 'ready', 'sleep 1500', 'exit 0')
            add(f'起動時に止めた{blocked}-道{road}', road=road, acts={'run': text}, block=(SIGNALS[blocked],),
                plan=((when, blocked, False),))
        add(f'期限の後の5秒の間のINT-起動時に無視-道{road}', with_time('run'), road=road, acts={'run': IGNORE},
            ignore=(signal.SIGINT,), deadline='run', ladder=LADDER, plan=(('grace:1', 'INT', False),) if road == 2 else ())
        add(f'生出力なし-道{road}', road=road, acts={'run': text_of('ready', HOLD)}, plan=((when, 'TERM', False),))
        add(f'プローブの出力なし-道{road}', road=road, acts={'probe': text_of('ready', HOLD)},
            plan=((plan_when(road, 'probe'), 'TERM', False),))
        add(f'2回目のヘルプ-道{road}', road=road, acts={'help': text_of(out(b'none\n')), 'subhelp': OBEY},
            plan=((plan_when(road, 'subhelp'), 'TERM', False),))
        add(f'TERMで終わる値のあるランナー-道{road}', road=road, plan=((when, 'TERM', False),),
            acts={'run': text_of(PART, err(b'E\n'), 'onterm exit 0', 'ready', HOLD)})
    add('timeoutの子がsetsid', acts={'run': text_of('leave', PART, 'ready', HOLD)}, plan=(('ready:run', 'TERM', False),),
        settle=GRACE + 1.0)
    add('timeoutの子がsetsid-無視', acts={'run': text_of('leave', f'ignore {int(signal.SIGTERM)}', PART, 'ready', HOLD)},
        plan=(('ready:run', 'TERM', False),), settle=GRACE + 1.0)
    # ランナーが自分で終わるので、信号で待ちが戻らない誤りは、時間切れでなく、残ったランナーの違いになる。
    add('本体-道1-走行中のPIPE-ランナーは8秒で終わる', acts={'run': text_of(PART, 'ready', 'sleep 8000', 'exit 0')}, settle=1.0,
        plan=((plan_when(1, 'run'), 'PIPE', False),), expect=expect_left('codex:run'))
    return cases


def group_killed():
    cases = []
    add = adder(cases, '本体の SIGKILL')
    for road in (1, 2):
        for stage in ('probe', 'run'):
            for end, text in ENDS.items():
                add(f'{stage}-{end}-道{road}', with_time(stage), road=road, acts={stage: text}, ladder=LADDER,
                    settle=LADDER[0] + GRACE + 3.0 if road == 1 else LADDER[0] + 2.0,
                    plan=((plan_when(road, stage), 'KILL', False),),
                    expect=expect_killed if road == 1 else expect_survives)
    # 道 2 の 5 秒の待ちの間に本体だけが死んでも、待っている子は、本体の標準入力の書き手を待たせない(旧版の `sleep` の標準入力は
    # `/dev/null`)。
    for stage in ('probe', 'run'):
        add(f'{stage}-標準入力の書き手-道2', road=2, acts={stage: IGNORE}, stdin='pipe', settle=GRACE + 1.0,
            plan=((f'ready:{stage}', 'TERM', False), ('grace:1', 'KILL', False)))
    return cases


def expect_killed(side, root, legacy):
    """完了条件 6: 本体が SIGKILL で消えても、`timeout` がランナーを期限で止める。"""
    run = side.run
    if not isinstance(run, Run):
        return []
    stage = run.case.signalled
    problems = [f'本体の SIGKILL の後に残った: {run.left}'] if run.left else []
    end = run.ended.get(runner_pid(run, stage))
    if end is None or end < origin(run, stage) + run.case.limit - 0.05:
        problems.append('ランナーが、期限より前に止まったか、止まっていない')
    return problems


def expect_survives(side, root, legacy):
    run = side.run
    if isinstance(run, Run) and run.left != [f'codex:{run.case.signalled}']:
        return [f'道 2 で本体の SIGKILL の後に、ランナーが残らない: {run.left}']
    return []


# 旧版の全部の変数の名前(呼び出し元が同じ名前を export しているときに、子へ渡る値を比べる)。
VARIABLES = ('ap_done', 'ap_i', 'ap_n', 'ap_out', 'ap_pname', 'ap_pvalue', 'ap_tok', 'bc_last', 'bc_n', 'bc_placed',
             'bc_prompt', 'bc_words', 'cand', 'cand_real', 'code', 'eb_b', 'eb_i', 'eb_n', 'eb_tok', 'hc', 'help_found',
             'help_rc', 'iter', 'kt_pid', 'ln_out', 'mi_model', 'mi_version', 'oe_code', 'oe_line', 'ol_path', 'os_code',
             'os_sig', 'pf_code', 'pf_reason', 'qc_out', 'rc', 'reason', 'rt_pid', 'rt_rc', 'rt_secs', 'rt_start',
             'rt_waited', 'ti_i', 'ti_n', 'ti_name', 'ti_value', 'a', 'b', 'f', 'i', 'label', 'len', 'line', 'n', 're', 's',
             'w', 'BIN', 'BIN_BASE', 'EFF_BIN', 'EXCL_CWD', 'EXCL_TMP', 'EXCL_TMPDIR', 'HELP_OUT', 'HOST_CANDIDATES',
             'LOG_FILE_TRY', 'ORIG_PWD', 'PIN_BASE', 'PIN_DIR', 'PIN_LABEL', 'PIN_REL', 'PROBE_CWD', 'PROBE_FLAG',
             'PROBE_RESOLVED', 'PROMPT_BYTES', 'PROMPT_NONUL_BYTES', 'PROMPT_RAW_BYTES', 'PROMPT_TEXT', 'RAW_ERR',
             'RESOLVED', 'STATE_BASE', 'STATE_TRIED', 'SUB', 'TIMEOUT_BIN', 'TMPL', 'WRITE_FLAG', 'WRITE_NAME', 'WRITE_VALUE')


def exported(names):
    return {name: f'X{name}' for name in names if name != 'LOG_SWAP_PY'}


def fake_timeout(text, *names):
    """包みの代わりに置く、壊れた `timeout`(sh のスクリプト)。"""
    def place(root):
        for name in names or ('timeout',):
            path = root / 'obs/bin' / name
            if path.exists():
                path.unlink()
            path.write_text(f"#!/bin/sh\necho $$ >>'{root}/stop/pids'\n{text}")
            path.chmod(0o755)
    return place


def shaped_timeout(kind):
    def place(root):
        path = root / 'obs/bin/timeout'
        path.unlink()
        if kind == '実行できない':
            path.write_text('#!/bin/sh\n')
            path.chmod(0o644)
        elif kind == 'フォルダ':
            path.mkdir()
        elif kind == '空':
            path.write_text('')
            path.chmod(0o755)
        elif kind == '先の無いsymlink':
            path.symlink_to('none')
    return place


def only_gtimeout(root):
    os.link(base.TOOLS.observer, root / 'obs/bin/gtimeout')


def replaced(name, text):
    """プローブの間に `codex` を替える台本(元のランナーは、もう起動しない)。"""
    made = f"rm -f '{name}'; {text.replace('@', name)}"
    return text_of(out(b'pong\n'), sh(made))


def swapped_codex(content, mode='755'):
    """プローブの間に、`codex` を、その中身のファイルに替える。"""
    octal = ''.join(f'\\{byte:03o}' for byte in content)
    return replaced('@R/obs/bin/codex'.replace('@', '%AT%'), f"printf '{octal}' >'@'; chmod {mode} '@'").replace('%AT%', '@')


def group_startup():
    cases = []
    add = adder(cases, '起動')
    both(add, 'fd', fds=(7, 8, 9, 10), acts={stage: None for stage in ()})
    both(add, 'fd-11だけ', fds=(11,))
    both(add, '変数の名前', env=exported(VARIABLES))
    both(add, '変数の名前-ヘルプ2回', env=exported(VARIABLES), acts={'help': text_of(out(b'none\n')), 'subhelp': text_of(out(HELP))})
    both(add, '変数の名前-始めの変数', env=exported(n for n in base.SCRIPT_NAMES))
    both(add, '変数の名前-ログの置き場を渡す', VALID + ['--log-file', 'logs/x.md'], env=exported(('ln_out', 'ln_p', 'LOG_DIR', 'LOG_NAME', 'LOG_NORM', 'pf_acc', 'pf_rem', 'pf_real', 'pf_seg')))
    both(add, '変数の名前-モデル', VALID + ['--model', 'm'], env=exported(('MODEL', 'mi_model', 'bc_last', 'bc_n', 'CMD')))
    special = {name: f'v-{name}' for name in base.BASH_SPECIAL if name not in ('SECONDS', 'RANDOM', 'SRANDOM', 'BASHPID', 'PPID')}
    both(add, 'bashの特別な変数', env=special)
    both(add, 'PWDがsymlink', env={'PWD': '@R/wlink'}, setup=base.layout(links={'wlink': '@R/work'}))
    both(add, '相対の--cwd', ['--runner', 'codex', '--prompt-file', P, '--cwd', '../work/sub'], setup=base.layout(dirs=('work/sub',)))
    both(add, '--cwdがsymlink', ['--runner', 'codex', '--prompt-file', P, '--cwd', '@R/wlink'],
         setup=base.layout(links={'wlink': '@R/work'}, dirs=('work/sub',)))
    for ignored in ('TERM', 'HUP', 'INT', 'QUIT', 'PIPE'):
        both(add, f'起動時に無視{ignored}', ignore=(SIGNALS[ignored],))
    both(add, '起動時に無視CHLD', ignore=(signal.SIGCHLD,))
    both(add, '起動時に止めた', block=(signal.SIGTERM, signal.SIGCHLD, signal.SIGUSR1))
    both(add, 'stdinに中身', stdin=b'secret\n')
    # 道具の確かめ
    add('timeoutが壊れている', tools=fake_timeout('exit 125\n'))
    add('timeoutもgtimeoutも壊れている', tools=fake_timeout('exit 125\n', 'timeout', 'gtimeout'))
    for kind in ('実行できない', 'フォルダ', '空', '先の無いsymlink'):
        add(f'timeoutが{kind}', road=2, env={'PATH': '@OBS:@R/obs/nt'}, tools=lambda root, kind=kind: (
            os.link(base.TOOLS.observer, root / 'obs/bin/timeout'), shaped_timeout(kind)(root)))
    for label, names in (('timeout', ('timeout',)), ('timeoutとgtimeout', ('timeout', 'gtimeout'))):
        for name in ('SEGV', 'KILL', 'TERM', 'HUP', 'INT'):
            number = int(getattr(signal, 'SIG' + name))
            add(f'{label}が{name}で死ぬ', road=2, tools=fake_timeout(f'kill -{number} $$\n', *names), core1=True)
        add(f'{label}がSEGVで死ぬ-ja', road=2, tools=fake_timeout('kill -11 $$\n', *names), core1=True,
            env={'LANG': 'ja_JP.UTF-8'})
    add('gtimeoutだけ', road=2, tools=only_gtimeout)
    add('gtimeoutだけ-時間切れ', with_time('run'), road=2, tools=only_gtimeout, acts={'run': STAY}, deadline='run', ladder=LADDER)
    cases[-1].road = cases[-2].road = 1     # 起動の形は道 1(timeout が gtimeout になるだけ)
    # bash が環境を作り直す行で決まる値(LINENO)。
    for label, names in (('PHYS_PWD', ('PHYS_PWD',)), ('TMPL', ('TMPL',)), ('だけ', ())):
        add(f'LINENOとgtimeout[{label}]', road=2, env=exported(('LINENO', *names)),
            tools=lambda root: (fake_timeout('exit 125\n')(root), only_gtimeout(root)))
        cases[-1].road = 1
    # 確かめで見つけたパスを使い続ける(プローブの間に、PATH の前の方へ別の timeout を置く)。
    add('後から置いたtimeout', env={'PATH': '@R/front:@OBS:/usr/bin:/bin'}, setup=base.layout(dirs=('front',)),
        acts={'probe': text_of(out(b'pong\n'), sh("printf '#!/bin/sh\\necho FRONT\\n' >'@R/front/timeout'; chmod 755 '@R/front/timeout'"))})
    add('後から消えたtimeout', acts={'probe': text_of(out(b'pong\n'), sh("rm '@R/obs/bin/timeout'"))})
    add('後から実行できないtimeout', acts={'probe': text_of(out(b'pong\n'), sh("cp '@R/obs/bin/timeout' '@R/t'; chmod 644 '@R/t'; mv -f '@R/t' '@R/obs/bin/timeout'"))})
    # PATH の相対の要素(cwd が変わると、別の物を指す)。
    relative = base.layout(dirs=('work/rel', 'work/in/rel'), links={'work/rel/timeout': '@OBS/timeout', 'work/rel/codex': '@OBS/codex',
                                                                      'work/in/rel/codex': '@OBS/codex'})
    inner = ['--runner', 'codex', '--prompt-file', P, '--cwd', 'in']
    for label, path in (('相対が先', 'rel:@OBS:/usr/bin:/bin'), ('空の要素', ':@OBS:/usr/bin:/bin')):
        add(f'PATH[{label}]', inner, env={'PATH': path}, setup=relative)
        add(f'PATH[{label}]-道2', inner, env={'PATH': path.replace('/usr/bin:/bin', '@R/obs/nt')}, setup=base.layout(
            dirs=('work/rel', 'work/in/rel'), links={'work/rel/codex': '@OBS/codex', 'work/in/rel/codex': '@OBS/codex'}), road=2)
    for value in ('9223372036854775807', '200000000', '0008', '2147483648'):
        for option in ('--probe-timeout', '--run-timeout'):
            both(add, f'大きい秒数{option}[{value}]', VALID + [option, value])
    # 起動の失敗
    gone = text_of(out(b'pong\n'), sh("rm '@R/obs/bin/codex'"))
    both(add, 'codexが消える', acts={'probe': gone})
    both(add, 'codexが消える-ja', acts={'probe': gone}, env={'LANG': 'ja_JP.UTF-8'})
    contents = {
        '実行できない': (b'#!/bin/sh\necho x\n', '644'), '空のファイル': (b'', '755'), '無い解釈器': (b'#!/no/such\n', '755'),
        '字のファイル': (b'echo TEXT "$0" "$#" "$1"; exit 3\n', '755'), '字のファイル-成功': (b'echo TEXT\n', '755'),
        '1行目のNUL': (b'a\0b\n', '755'), '2行目のNUL': (b'echo LINE1\na\0b\n', '755'), 'ELFの印だけ': (b'\x7fELFxxxx\n', '755'),
        '0のバイトだけ': (b'\0' * 100, '755'), '高いバイト': (b'echo \xff\xfe X\n', '755'), '改行なしの字': (b'echo ONE', '755'),
        '空の1行目': (b'\necho TWO\n', '755'), '解釈器の無い#!': (b'#!\necho X\n', '755'),
    }
    for size in (76, 78, 79, 80, 81, 90, 126, 127, 128, 129, 200):
        contents[f'1行目の{size}バイト目のNUL'] = (b'#' * size + b'\0\necho AFTER\n', '755')
    for label, (content, mode) in contents.items():
        both(add, f'codexが{label}', acts={'probe': swapped_codex(content, mode)})
    both(add, 'codexがフォルダ', acts={'probe': replaced('@R/obs/bin/codex'.replace('@', '%AT%'), "mkdir '@'").replace('%AT%', '@')})
    both(add, 'codexが先の無いsymlink', acts={'probe': replaced('@R/obs/bin/codex'.replace('@', '%AT%'), "ln -s none '@'").replace('%AT%', '@')})
    both(add, 'E2BIG', acts={'probe': text_of(out(b'pong\n'), sh("head -c 200000 /dev/zero | tr '\\0' a >'@R/p.md'"))})
    both(add, 'E2BIG-ja', acts={'probe': text_of(out(b'pong\n'), sh("head -c 200000 /dev/zero | tr '\\0' a >'@R/p.md'"))},
         env={'LANG': 'ja_JP.UTF-8'})
    return cases


def during(stage, *commands, tail=()):
    """その段のランナーが、出力の後にファイルを変える。"""
    text = [out(b'pong\n' if stage == 'probe' else HELP if stage == 'help' else b'RAW\n')]
    return {stage: text_of(*text, *map(sh, commands), *tail)}


LOG = f"@R/{base.FIRST_LOG}"
STATE = '@R/home/.local/state/dev-workflow'


def group_swaps():
    cases = []
    add = adder(cases, '走行中の差し替え')
    logs = {'改名': f"mv '{LOG}' '@R/work/moved.md'", 'symlink': f"mv '{LOG}' '@R/work/moved.md'; ln -s '@R/work/moved.md' '{LOG}'",
            'ハードリンク': f"ln '{LOG}' '@R/work/second.md'", '消す': f"rm '{LOG}'",
            '別のファイル': f"rm '{LOG}'; echo fake >'{LOG}'", 'fd7のsymlink': f"rm '{LOG}'; ln -s /dev/fd/7 '{LOG}'"}
    for stage in STAGES:
        for label, command in logs.items():
            add(f'ログ[{label}]-{stage}', acts=during(stage, command))
    add('ログ[改名]-失敗', acts=during('run', logs['改名'], tail=('exit 2',)))
    add('ログ[改名]-道2', acts=during('run', logs['改名']), road=2)
    prompts = {'消す': "rm '@R/p.md'", 'フォルダ': "rm '@R/p.md'; mkdir '@R/p.md'", '読めない': "chmod 000 '@R/p.md'",
               '大きくする': "head -c 120000 /dev/zero | tr '\\0' b >'@R/p.md'", '中身を替える': "printf 'new\\n\\n' >'@R/p.md'",
               '空にする': ": >'@R/p.md'", '-で始まる中身': "printf -- '-n\\n' >'@R/p.md'", 'symlinkのループ': "rm '@R/p.md'; ln -s p.md '@R/p.md'"}
    for label, command in prompts.items():
        add(f'プロンプト[{label}]', acts=during('probe', command))
        if label in ('消す', 'フォルダ', '読めない'):
            add(f'プロンプト[{label}]-ja', acts=during('probe', command), env={'LANG': 'ja_JP.UTF-8'})
            add(f'プロンプト[{label}]-道2', acts=during('probe', command), road=2)
    fifo = during('probe', "rm '@R/p.md'; mkfifo '@R/p.md'")
    for who, group in WHO.items():
        for name in ('TERM', 'INT', 'HUP'):
            steps = (('fifo', name, group),) + ((('fifo', 'feed', False),) if not group else ())
            add(f'プロンプト[FIFO]-{who}{name}', acts=fifo, plan=steps)
    # 読んでいる途中で本体だけが死に、その後にパイプの容量を超える残りが届く(1022 行の `wc`・1023 行の `tr`・1029 行の `cat`)。
    for index, tool in enumerate(('wc', 'tr', 'cat')):
        for name in ('KILL', 'ALRM'):
            add(f'プロンプト[FIFO]-{tool}の途中で本体だけ{name}', acts=fifo,
                plan=(('fifo', 'feed', False),) * index + (('fifo', 'part', False), ('fifo', name, False)))
            if tool != 'cat':     # `cat` は、最初の 1 回の書き込みで死ぬ
                add(f'プロンプト[FIFO]-{tool}の途中で本体だけ{name}-ゆっくり', acts=fifo, drip=True,
                    plan=(('fifo', 'feed', False),) * index + (('fifo', 'part', False), ('fifo', name, False)))
    add('プロンプト[FIFO]-書き手', acts=fifo, plan=(('fifo', 'feed', False),) * 3)
    outside = ['--runner', 'codex', '--prompt-file', P, '--cwd', '@R/target']
    places = {'消す': "rmdir '@R/target'", '改名': "mv '@R/target' '@R/target2'", '入れない': "chmod 000 '@R/target'",
              'ファイル': "rmdir '@R/target'; echo x >'@R/target'"}
    for label, command in places.items():
        for stage in ('help', 'probe'):
            add(f'--cwd[{label}]-{stage}', outside, acts=during(stage, command), setup=base.layout(dirs=('target',)))
        add(f'--cwd[{label}]-ja', outside, acts=during('probe', command), setup=base.layout(dirs=('target',)),
            env={'LANG': 'ja_JP.UTF-8'})
    for stage in ('probe', 'run'):
        for label, command in (('改名', "mv '@R/start' '@R/start2'"), ('入れない', "chmod 000 '@R/start'"),
                               ('消す', "rm -rf '@R/start'")):
            add(f'起動時のcwd[{label}]-{stage}', outside + ['--log-file', '@R/work/x.md'], acts=during(stage, command), cwd='start',
                setup=base.layout(dirs=('target', 'start')))
    for stage in STAGES:
        add(f'保護領域を消す-{stage}', acts=during(stage, f"rm -rf '{STATE}'/implement-*"))
        add(f'保護領域を読めなくする-{stage}', acts=during(stage, f"chmod 000 '{STATE}'/implement-*"))
        add(f'保護領域を消す-{stage}-道2', acts=during(stage, f"rm -rf '{STATE}'/implement-*"), road=2)
    for name in ('raw.txt', 'raw.err'):
        add(f'{name}を消す', acts=during('run', f"rm '{STATE}'/implement-*/{name}"))
        add(f'{name}を消す-失敗', acts=during('run', f"rm '{STATE}'/implement-*/{name}", tail=('exit 4',)))
        add(f'{name}を先に置く', acts=during('probe', f"for d in '{STATE}'/implement-*; do mkdir \"$d/{name}\"; done"))
    for name in ('probe.txt', 'probe.err'):
        add(f'{name}を消す', acts=during('probe', f"rm '{STATE}'/implement-*/{name}"))
        add(f'{name}を読めない', acts=during('probe', f"chmod 000 '{STATE}'/implement-*/{name}"))
        add(f'{name}を先に置く', acts=during('help', f"for d in '{STATE}'/implement-*; do mkdir \"$d/{name}\"; done"))
    # `cat` の失敗の文は、`:` を含むパスを引用符で囲む。文と終了値を、プロンプトと生出力の両方で比べる。
    # プロンプトは FIFO への symlink にし、1023 行の `tr` が読んでいる間に替える(1029 行の `cat` だけが失敗する)。
    colon = ['--runner', 'codex', '--prompt-file', '@R/a:b.md', '--cwd', W]
    for change in PROMPT_CHANGES:
        add(f'コロンのあるプロンプト[{change}]', colon, acts=fifo, setup=base.layout(links={'a:b.md': '@R/p.md'}),
            plan=(('fifo', 'feed', False), ('fifo', 'part', False), ('fifo', change, False)))
    raw = "'@R/st:ate/dev-workflow'/implement-*/raw.txt"
    for label, command, tail in (('消す', f'rm {raw}', ()), ('消す-失敗', f'rm {raw}', ('exit 4',)), ('読めない', f'chmod 000 {raw}', ())):
        add(f'コロンのある保護領域のraw.txt[{label}]', env={'XDG_STATE_HOME': '@R/st:ate'}, acts=during('run', command, tail=tail))
    add('help.txtを消す', acts=during('help', f"rm '{STATE}'/implement-*/help.txt"))
    add('help.txtを読めない', acts=during('help', f"chmod 000 '{STATE}'/implement-*/help.txt"))
    add('相対のXDG_STATE_HOME', env={'XDG_STATE_HOME': 'state'}, setup=base.layout(dirs=('elsewhere',)),
        args=['--runner', 'codex', '--prompt-file', P, '--cwd', '@R/elsewhere'])
    return cases


LINKS = {'symlink': 'ln -sf', 'ハードリンク': 'ln -f'}
MAC_SAME = 'Mac だけの差'
SAME_FILE_GROUPS = ('同じファイル', MAC_SAME)
LINKED = "for d in '{}'/implement-*; do {} '{}' \"$d/{}\"; done".format   # 保護領域のファイルを、別のファイルへの link に替える
CAP = 4 << 20                     # 同じファイルの写しのケースで書ける大きさ
BIG, PEAK = 32 << 20, 16 << 20    # 大きい入力のバイト数と、そのときの Rust の本体の常駐メモリの上限


def kept_stdout(content):
    """生出力のファイルが標準出力と同じファイルのとき、止まった後も、元の大きさと中身のままであること。"""
    def check(side, root, legacy):
        if side.stdout == content:
            return []
        return [f'生出力(標準出力と同じファイル)の中身が変わった: 元 {len(content)} バイト・今 {len(side.stdout)} バイト '
                f'{side.stdout[:80]!r}']
    return check


def kept_log(side, root, legacy):
    """生出力やプローブの出力のファイルがログと同じファイルのとき、止まった後も、ログの前の中身が 1 回だけ残っていること。"""
    if not isinstance(side.run, Run):
        return []
    logs = [value for _, _, value in side.tree.values() if isinstance(value, bytes) and value.startswith(base.LOG_LEAD)]
    if len(logs) == 1 and logs[0].count(base.LOG_LEAD) == 1:
        return []
    return [f'ログ(出力のファイルと同じファイル)の中身が失われたか、重なった: ログの数 {len(logs)}']


FULL_STDOUT = b'z' * base.NEARLY   # stdout が nearly のときの、始めの中身


def same_stdout(add, linked, road=1):
    """生出力のファイルを、空でない標準出力のファイルに替える形(`cat` が文を出して止まる)。"""
    tail = '-道2' if road == 2 else ''
    for how, command in LINKS.items():
        link = linked(STATE, command, '@R/io/stdout', 'raw.txt')
        for label, end in (('成功', ()), ('失敗', ('exit 7',))):
            add(f'raw.txtを空でないstdoutの{how}に-{label}{tail}', stdout='nearly', acts=during('run', link, tail=end), road=road,
                expect=kept_stdout(FULL_STDOUT))
        add(f'raw.txtを位置0で空でないstdoutの{how}に{tail}', acts=during('run', "printf 'hello\\n' >>'@R/io/stdout'", link), road=road,
            expect=kept_stdout(b'hello\n'))


def mac_same_cases():
    """認めた Mac だけの差(2026-12-27 の決定): 生出力かプローブの出力のファイルと標準出力の行き先が同じファイルのとき、Mac の
    旧版は `cat` が書き続けるが、Rust は Linux と同じく止まる。Mac では旧版と比べず、固定した期待と比べる。合計には入れない。"""
    cases = []
    add = adder(cases, MAC_SAME, cap=CAP)
    same_stdout(add, LINKED, road=2)
    # `cat` の文を捨てる 3 か所(511・1006・299 行)。文を出さずに続け、終了値は中止・プローブの失敗・想定外の失敗の値になる。
    kw = dict(stdout='nearly', road=2, expect=kept_stdout(FULL_STDOUT))
    for how, command in LINKS.items():
        raw, probe = (LINKED(STATE, command, '@R/io/stdout', name) for name in ('raw.txt', 'probe.txt'))
        add(f'raw.txtを空でないstdoutの{how}に-中止-道2', acts=during('run', raw, tail=('ready', HOLD)),
            plan=((plan_when(2, 'run'), 'TERM', False),), **kw)
        add(f'probe.txtを空でないstdoutの{how}に-プローブの失敗-道2', acts=during('probe', probe, tail=('exit 7',)), **kw)
        # 本実行の前に、プロンプトが無くて止まる。299 行の `cat` だけを通る。
        add(f'raw.txtを先に空でないstdoutの{how}に-想定外の失敗-道2', acts=during('probe', raw, "rm '@R/p.md'"), **kw)
    return cases


def group_same_file():
    """読むファイルを、書き先と同じファイルに替える。旧版の `cat` は、空でなければ、写さずに止まる。"""
    cases = []
    add = adder(cases, '同じファイル', cap=CAP, expect=kept_log)
    linked = LINKED

    def acts(stage, name, how, tail=(), target=LOG, quiet=False):
        found = during(stage, linked(STATE, LINKS[how], target, name), tail=tail)
        return {stage: found[stage].split('\n', 1)[1]} if quiet else found

    for stage, names in (('run', ('raw.txt', 'raw.err')), ('probe', ('probe.txt', 'probe.err'))):
        for name in names:
            for how in LINKS:
                add(f'{name}をログの{how}に-成功', acts=acts(stage, name, how))
                add(f'{name}をログの{how}に-失敗', acts=acts(stage, name, how, tail=('exit 7',)))
                add(f'{name}をログの{how}に-出力なし', acts=acts(stage, name, how, quiet=True))
                add(f'{name}をログの{how}に-出力なしの失敗', acts=acts(stage, name, how, tail=('exit 7',), quiet=True))
            add(f'{name}をログのsymlinkに-失敗-道2', road=2, acts=acts(stage, name, 'symlink', tail=('exit 7',)))
    for how in LINKS:
        # 本実行が raw.txt を空にして開くので、旧版でもログの前の中身は残らない。
        add(f'raw.txtを先にログの{how}に', acts=acts('probe', 'raw.txt', how), expect=None)
        for road in (1, 2):
            add(f'raw.txtをログの{how}に-中止-道{road}', road=road, acts=acts('run', 'raw.txt', how, tail=('ready', HOLD)),
                plan=((plan_when(road, 'run'), 'TERM', False),))
        add(f'raw.txtをログの{how}に-時間切れ', with_time('run'), acts=acts('run', 'raw.txt', how, tail=('ready', HOLD)),
            deadline='run', ladder=LADDER)
        add(f'probe.txtをログの{how}に-想定外の失敗', acts=during(
            'probe', linked(STATE, LINKS[how], LOG, 'probe.txt'), "rm '@R/p.md'"))
        # 標準出力のファイル: 空なら写し、空でなければ(書き先の位置に依らず)文を出して止まる。
        to_stdout = dict(target='@R/io/stdout')
        for label, tail in (('成功', ()), ('失敗', ('exit 7',))):
            add(f'raw.txtを空のstdoutの{how}に-{label}', acts=acts('run', 'raw.txt', how, tail=tail, **to_stdout))
    same_stdout(add, linked)
    for label, kw in (('ja', dict(env={'LANG': 'ja_JP.UTF-8'})), ('eucJP', dict(env={'LOCPATH': '@LOC', 'LC_ALL': 'ja_JP.eucJP'}, eucjp=True))):
        add(f'raw.txtを空でないstdoutのsymlinkに-{label}', stdout='nearly', acts=acts('run', 'raw.txt', 'symlink', target='@R/io/stdout'),
            expect=kept_stdout(FULL_STDOUT), **kw)
    return cases


def group_big():
    """大きい入力。旧版と同じ結果になることと、Rust の本体が入力をためないこと。"""
    cases = []
    add = adder(cases, '大きい入力', cap=2 * BIG, peak=PEAK)
    run = text_of(out(b'RAW\n'), 'ready', 'sleep 300')
    lines, one = b'padding line pad\n', b'0123456789abcdef'
    for label, unit in (('行', lines), ('1行', one)):
        fill = f'fill 1 {BIG // len(unit)} {unit.hex()}'
        add(f'ヘルプ[{label}]-終わりで見つかる', acts={'help': text_of(fill, out(b' ' + HELP)), 'run': run})
        add(f'ヘルプ[{label}]-2回目で見つかる', acts={'help': text_of(fill), 'subhelp': text_of(out(b'\n' + HELP)), 'run': run})
        add(f'ヘルプ[{label}]-無い', acts={'help': text_of(fill), 'subhelp': text_of(out(b'none\n'))}, peak=None)
    # 語が、読む区切り(65,536 バイト)をまたぐ形。
    for at, before, found in ((-9, b' ', True), (-8, b' ', True), (-1, b' ', True), (0, b' ', True), (1, b' ', True), (0, b'x', False),
                              (0, 'は'.encode(), None), (-9, 'は'.encode(), None)):
        pad = b'p' * 31 + b'\n'
        text = pad * (65536 // 32)
        text = text[:65536 + at - len(before)] if at <= 0 else text + b' ' * (at - len(before))
        name = {b' ': '空白', b'x': '字'}.get(before, '日本語')
        add(f'区切りから{at}の語-前が{name}', peak=None, rust_grep=found is None,
            acts={'help': text_of(out(text + before + b'--sandbox workspace-write\n')), 'subhelp': text_of(out(b'none\n'))})
    # 1 行だけの大きい出力は入れない(旧版の `read` も 1 行をためる。1 件に約 40 秒かかる)。
    add('プローブの出力[行]', acts={'probe': text_of(f'fill 1 {BIG // len(lines)} {lines.hex()}', out(b'model: m-2\n')), 'run': run})
    hole = f"printf 'head\\n' >'@R/p.md'; dd if=/dev/null of='@R/p.md' bs=1 seek={BIG} 2>/dev/null"
    for label, command in (('穴だけの後ろ', hole), ('穴の後に字', hole + "; printf 'tail\\n' >>'@R/p.md'")):
        both(add, f'プロンプト[{label}]', acts={**during('probe', command), 'run': run})
    return cases


def group_faults():
    cases = []
    add = adder(cases, '書き込みの故障')
    pipe, xfsz = (signal.SIGPIPE,), (signal.SIGXFSZ,)
    ends = {'成功': None, '失敗': {'run': text_of(PART, err(b'E\n'), 'exit 7')},
            'プローブの失敗': {'probe': text_of(PART, 'exit 7')},
            '大きい': {'run': text_of('fill 1 20000 ' + b'0123456789\n'.hex())}}
    for label, acts in ends.items():
        add(f'{label}-stdoutdevfull', acts=acts, stdout='devfull')
        add(f'{label}-stdoutclosed', acts=acts, stdout='closed')
        add(f'{label}-stdoutclosed-PIPE無視', acts=acts, stdout='closed', ignore=pipe)
        add(f'{label}-stderrdevfull', acts=acts, stderr='devfull')
        add(f'{label}-stderrclosed', acts=acts, stderr='closed')
        add(f'{label}-stderrclosed-PIPE無視', acts=acts, stderr='closed', ignore=pipe)
    add('成功-stdoutdevfull-ja', stdout='devfull', env={'LANG': 'ja_JP.UTF-8'})
    add('成功-stdoutclosed-PIPE無視-ja', stdout='closed', ignore=pipe, env={'LANG': 'ja_JP.UTF-8'})
    for stream in ('devfull', 'closed'):
        add(f'時間切れ-stdout{stream}', with_time('run'), acts={'run': OBEY}, deadline='run', ladder=LADDER, stdout=stream)
        add(f'プローブの時間切れ-stdout{stream}', with_time('probe'), acts={'probe': OBEY}, deadline='probe', ladder=LADDER,
            stdout=stream)
        for road in (1, 2):
            add(f'中止-stdout{stream}-道{road}', road=road, acts={'run': OBEY}, stdout=stream,
                plan=((plan_when(road, 'run'), 'TERM', False),))
    # ログの途中で切れる(目印の始めからの位置)。
    failing = {'run': text_of(PART, err(b'E\n'), 'exit 7')}
    places = {'モデルの行': ('- モデル: '.encode(), 3), '生出力の見出しの前': ('\n### 生出力\n'.encode(), 0),
              '生出力の見出しの途中': ('\n### 生出力\n'.encode(), 6), '生出力の中': (b'part\n', 2),
              '生出力の後の囲み': (b'part\n', 6), '標準エラーの中': (b'E\n\n```', 1), '結果の行': ('**結果**: '.encode(), 5)}
    for label, place in places.items():
        for ignored in ((), xfsz):
            add(f'ログの上限[{label}]{"-XFSZ無視" if ignored else ""}', acts=failing, fsize_at=place, core1=True, ignore=ignored,
                stdout='pipe', stderr='pipe')
    for size in (0, 1, 20, 33):
        # help.txt が切れる。ランナーが信号で死ぬか、書けないまま続ける。
        for ignored in ((), xfsz):
            add(f'出力の上限[{size}]{"-XFSZ無視" if ignored else ""}', fsize=size, core1=True, ignore=ignored, stdout='pipe',
                stderr='pipe')
    big = {'run': text_of('fill 1 20000 ' + b'0123456789\n'.hex())}
    for size in (8192, 131072, 150000):
        for ignored in ((), xfsz):
            add(f'大きい生出力の上限[{size}]{"-XFSZ無視" if ignored else ""}', fsize=size, core1=True, acts=big, ignore=ignored,
                stdout='pipe', stderr='pipe')
            add(f'stdoutの上限[{size}]{"-XFSZ無視" if ignored else ""}', fsize=size, core1=True, acts=big, ignore=ignored,
                stderr='pipe')
    # stdout だけが、残り 2 バイトで上限に当たる(ログと保護領域は当たらない)。生出力の `cat` が SIGXFSZ で死ぬ。
    short, hold = out(b'RAWX\n'), text_of(out(b'RAWX\n'), 'ready', HOLD)
    near = dict(stdout='nearly', fsize=base.NEARLY + 2, core1=True)
    for ignored in ((), xfsz):
        tail = '-XFSZ無視' if ignored else ''
        for road in (1, 2):
            def one(label, args=VALID, **kw):
                add(f'stdoutの残り2バイト[{label}]{tail}-道{road}', args, road=road, ignore=ignored, **near, **kw)

            one('成功', acts={'run': text_of(short)})
            one('失敗', acts={'run': text_of(short, 'exit 3')})
            one('プローブの失敗', acts={'probe': text_of(short, 'exit 3')})
            one('時間切れ', with_time('run'), acts={'run': hold}, deadline='run', ladder=LADDER)
            one('プローブの時間切れ', with_time('probe'), acts={'probe': hold}, deadline='probe', ladder=LADDER)
            one('中止', acts={'run': hold}, plan=((plan_when(road, 'run'), 'TERM', False),))
            one('プロンプトが消える', acts=during('probe', "rm '@R/p.md'"))
    lock = f"chmod 500 '{STATE}'"
    for label, acts in (('成功', during('run', lock)), ('失敗', during('run', lock, tail=('exit 3',))),
                        ('プローブの失敗', during('probe', lock, tail=('exit 3',)))):
        add(f'保護領域を消せない-{label}', acts=acts)
    for road in (1, 2):
        add(f'保護領域を消せない-中止-道{road}', road=road, acts={'run': text_of(PART, sh(lock), 'ready', HOLD)},
            plan=((plan_when(road, 'run'), 'TERM', False),))
    add('保護領域を消せない-中止-ja', acts={'run': text_of(PART, sh(lock), 'ready', HOLD)}, env={'LANG': 'ja_JP.UTF-8'},
        plan=(('ready:run', 'TERM', False),))
    return cases


def group_locale():
    cases = []
    add = adder(cases, '地域設定')
    settings = {'C': {'LC_ALL': 'C'}, 'C.UTF-8': {'LC_ALL': 'C.UTF-8'}, 'ja_JP.UTF-8': {'LC_ALL': 'ja_JP.UTF-8'},
                'LANG=ja+MESSAGES=C': {'LANG': 'ja_JP.UTF-8', 'LC_MESSAGES': 'C'},
                '入っていないLC_ALL': {'LC_ALL': 'xx_YY.UTF-8'}, 'eucJP': {'LOCPATH': '@LOC', 'LC_ALL': 'ja_JP.eucJP'}}
    outside = ['--runner', 'codex', '--prompt-file', P, '--cwd', '@R/target']
    for name, env in settings.items():
        def one(label, args=VALID, **kw):
            add(f'{label}[{name}]', args, env=env, eucjp=name == 'eucJP', **kw)

        one('catの文-devfull', stdout='devfull')
        one('catの文-消えた', acts=during('run', f"rm '{STATE}'/implement-*/raw.txt"))
        one('wcの文-フォルダ', acts=during('probe', "rm '@R/p.md'; mkdir '@R/p.md'"))
        one('プロンプトが消えた', acts=during('probe', "rm '@R/p.md'"))
        one('cdの文', outside, acts=during('probe', "rmdir '@R/target'"), setup=base.layout(dirs=('target',)))
        for road in (1, 2):
            one(f'起動の失敗-道{road}', acts={'probe': text_of(out(b'pong\n'), sh("rm '@R/obs/bin/codex'"))}, road=road)
            one(f'知らせ-道{road}', acts={'run': text_of(PART, 'die 9')}, road=road)
            one(f'中止-道{road}', acts={'run': OBEY}, road=road, plan=((plan_when(road, 'run'), 'TERM', False),))
        one('2進のファイル', acts={'probe': swapped_codex(b'a\0b\n')}, road=2)
        one('NULの警告', setup=base.layout(prompt=b'a\0b\n'))
    # ログの置き場を求める `dirname` が NUL を出す形(Rust も `dirname` を起動する地域設定。本物は NUL を出さないので、偽物に替える)。
    add('dirnameの出力にNUL[eucJP]', VALID + ['--log-file', '@R/work/l/x.md'], env=settings['eucJP'], eucjp=True,
        dying=Dying('dirname', None, '[ "$1" = "@R/work/l/x.md" ]', "printf '@R/work/l\\0m\\n'"))
    return cases


# ---- 文字コード(Issue #583 の決定。動かすのは UTF-8・ASCII・EUC-JP・ISO-8859 系だけで、ほかは比較に入れない) ----

ISO_PARTS = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 14, 15, 16)
CHARSETS = {'C': {'LC_ALL': 'C'}, '未設定': None, 'C.UTF-8': {'LC_ALL': 'C.UTF-8'}, 'ja_JP.UTF-8': {'LC_ALL': 'ja_JP.UTF-8'},
            'eucJP': {'LOCPATH': '@LOC', 'LC_ALL': 'ja_JP.eucJP'},
            **{f'ISO-8859-{n}': {'LOCPATH': '@LOC', 'LC_ALL': f'en_US.ISO-8859-{n}'} for n in ISO_PARTS}}
CHARMAPS = {'C': 'ANSI_X3.4-1968', '未設定': 'ANSI_X3.4-1968', 'C.UTF-8': 'UTF-8', 'ja_JP.UTF-8': 'UTF-8', 'eucJP': 'EUC-JP'}
CUT = {'UTF-8の途中': b'\xe3\x81', 'EUCの1バイト目': b'\xa4', 'EUCの3バイトの途中': b'\x8f\xa4', 'UTF-8の字': b'\xe3\x81\x82',
       'EUCの字': b'\xa4\xa2', '0xa0': b'\xa0', 'C1': b'\xc2\x85', '0x85': b'\x85', '0xff': b'\xff'}


def make_charsets():
    """ISO-8859 系の地域設定を作り、全部の地域設定の `locale charmap` を確かめる。`-i POSIX` で作ると上位のバイトが英字に
    ならず、差を見落とすので、en_US から作る。"""
    def make(number):
        target = base.EUCJP / f'en_US.ISO-8859-{number}'
        done = subprocess.run(['localedef', '-c', '-i', 'en_US', '-f', f'ISO-8859-{number}', str(target)],
                              capture_output=True, timeout=300, env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'})
        if not (target / 'LC_CTYPE').is_file():
            raise AssertionError(f'{target.name} を作れない: {done.stderr.decode(errors="replace")[:300]}')

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(make, ISO_PARTS))
    for name, env in CHARSETS.items():
        env = {key: value.replace('@LOC', str(base.EUCJP)) for key, value in (env or {}).items()}
        found = subprocess.run(['locale', 'charmap'], capture_output=True, text=True, env={'PATH': '/usr/bin:/bin', **env})
        if found.stdout.strip() != CHARMAPS.get(name, name):
            raise AssertionError(f'地域設定 {name} の文字コードが違う: {found.stdout.strip()!r}')


UNBOUND = re.compile(rb': line ([0-9]+): [^\n]*: unbound variable$', re.M)
ACCEPTED_290 = 126   # 想定外の失敗の入力 9 種 × ISO-8859-3 を除く ISO-8859 系 14 種


def stopped_at_290(returncode, stderr):
    """認めた差の形: 旧版が、290 行の `$oe_code・` を長い変数名と読んで unbound variable で止まり、終了値 1 で終わる
    (Rust は、C の旧版と同じく終了値 20 まで進む)。"""
    return returncode == 1 and UNBOUND.findall(stderr) == [b'290']


def accepted_problems(count):
    return [] if count == ACCEPTED_290 else [f'290 行の認めた差に当てはまった件数が {count} 件(期待 {ACCEPTED_290} 件)']


def left_problems(old, rust):
    """認めた差のケースでは、残ったプロセスが C の旧版とちょうど同じこと(木は compare_sides が全部を比べる)。"""
    return [] if old == rust else [f'止まった後に残ったプロセスが違う: C の旧版 {old}・Rust {rust}']


def as_locale(side, value):
    """C で流した旧版の記録の LC_ALL を、ケースの値に替える(比べる入力の差は、この 1 つだけ)。"""
    for items in side.records.values():
        for record in items:
            record['env'] = [b'LC_ALL=' + value if e == b'LC_ALL=C' else e for e in record['env']]
    side.run.given = [b'LC_ALL=' + value if e == b'LC_ALL=C' else e for e in side.run.given]
    return side


def expect_read_only(side, root, legacy):
    probes = [r for r in side.records.get('codex', []) if r['point'] == b'probe']
    return [f'プローブの引数に読み取り専用の指定が無い: {r["argv"]!r}' for r in probes
            if r['argv'][1:4] != [b'exec', b'--sandbox', b'read-only']]


def group_charsets():
    cases = []
    inputs = []     # (名前, 種類, 引数, 台本, プロンプト, Rust がヘルプ照合の grep を起動するか)

    def one(label, kind='ほか', args=VALID, prompt=b'hello\n', beside=False, **acts):
        inputs.append((label, kind, args, acts, prompt, beside))

    one('ふつう')
    for name, cut in CUT.items():
        for put, where in ((err, 'stderr'), (out, 'stdout')):
            one(f'モデルの前の行の末-{where}-{name}', probe=text_of(put(b'x' + cut + b'\nmodel: m-1\nOpenAI Codex v1.2\n')))
            one(f'値の末-{where}-{name}', probe=text_of(put(b'model: m' + cut + b'\nOpenAI Codex v1.2' + cut + b'\nz\n')))
            one(f'改行なしの末-{where}-{name}', probe=text_of(put(b'a\nmodel: m' + cut)))
            one(f'値の中-{where}-{name}', probe=text_of(put(b'model: ' + cut + b'k ' + cut + b'\n' + cut + b'model: n\n')))
        one(f'200字の境-{name}', probe=text_of(err(b'model: ' + b'a' * 198 + cut * 4 + b'\n')))
        for label, prompt in (('末', b'hello' + cut + b'\n\n'), ('制御字', b'a' + cut + b'\x01b' + cut + b'\x7fc' + cut + b'\x01\n'),
                              ('-', b'-' + cut + b'\nx\n'), ('先頭', cut + b'\n- x' + cut), ('NUL', b'a' + cut + b'\0b' + cut + b'\0\n')):
            one(f'プロンプト{label}-{name}', prompt=prompt)
        for label, value in (('引数', b'm' + cut), ('制御字', b'm' + cut + b'\x01x' + cut + b'\x7f'), ('改行', b'm' + cut + b'\nq' + cut + b'\n')):
            one(f'--model{label}-{name}', args=VALID + ['--model', value])
        for label, text, beside in (('前', cut + b'--sandbox workspace-write\n', True),
                                    ('後', b'--sandbox' + cut + b' workspace-write' + cut + b'\n', True),
                                    ('行の末の後', b'z' + cut + b'\n--sandbox\n' + cut + b'\nworkspace-write\n', False),
                                    ('空白の外', cut + b' --sandbox workspace-write ' + cut + b'\n', False)):
            one(f'ヘルプ{label}-{name}', 'ヘルプ', beside=beside, help=text_of(out(text)))
        one(f'本実行の出力-{name}', run=text_of(out(b'r' + cut + b'\n\n'), err(cut)))
        one(f'本実行の失敗-{name}', run=text_of(out(b'r' + cut), err(cut + b'\n'), 'exit 3'))
        one(f'プローブの失敗-{name}', probe=text_of(out(b'r' + cut), err(b'model: ' + cut + b'\n'), 'exit 3'))
        one(f'想定外の失敗-{name}', '想定外', probe=text_of(out(b'pong' + cut), sh("rm '@R/p.md'")))
    for charset, env in CHARSETS.items():
        other = charset == 'eucJP' or charset.startswith('ISO')
        # C は道 2 で流す(文字コードの結果は道に依らない。道 2 のケースは、Mac の固定期待と比べられる)。
        road = 2 if charset == 'C' else 1
        for label, kind, args, acts, prompt, beside in inputs:
            # ISO-8859-1 のほかの 14 種と、C と同じ文字コードの未設定は、文字コードで結果が変わる入力(ヘルプ照合と想定外の
            # 失敗)と、ふつうの入力だけ。
            if (charset.startswith('ISO') and charset != 'ISO-8859-1' or charset == '未設定') and kind == 'ほか' \
                    and label != 'ふつう':
                continue
            cases.append(RunCase('文字コード', f'{label}[{charset}]', args, acts=acts, setup=base.layout(prompt=prompt), road=road,
                                 env={**({'PATH': ROAD_2} if road == 2 else {}), **(env or {})}, eucjp=other,
                                 rust_grep=beside or other and kind == 'ヘルプ', expect=expect_read_only))
    return cases


POINTS = ('timeout-check', 'help-grep', 'probe-cat', 'prompt-wc', 'block-cat', 'out-cat')


# 後始末の `rm` が信号で死んだときの、旧版の知らせの行の命令の字面(終わり方ごと。z2・z3 の実測)。中止と、罠の無い信号で
# 終わるときは、行が出ない。
RM_OLD = {'正常(dry-run)': b'exit 0', '正常(本実行)': b'cat "$RAW_OUT"', 'die': b'exit "$code"',
          '想定外の失敗': b'PROMPT_RAW_BYTES="$(wc -c < "$PROMPT_FILE" | tr -d \' \')"'}
RM_RUST = b'rm -rf "$STATE_DIR"'
NAMES = {'HUP': b'Hangup', 'KILL': b'Killed', 'XFSZ': b'File size limit exceeded'}
SIX = ('HUP', 'TERM', 'INT', 'PIPE', 'KILL', 'XFSZ')
RM_KINDS = {'何も消さない': ':', '一部を消す': '"$REAL" -f "$2/help.txt" "$2/probe.txt" "$2/raw.err"',
            'raw.errを残す': '"$REAL" -f "$2/help.txt" "$2/probe.txt" "$2/raw.txt"'}
# 本体が待ちに入って眠るまで待つ(偽の道具の中)。旧版の bash は、fork の後で待ちに入る前に INT が届くと、知らせの行を出す。ごくまれに
# 起き(旧版だけで 300 回に 1 回)、順番を決められないので、比べるのは待ちに入った後の信号だけにする。
WAITING = 'while read -r a b s rest </proc/%s/stat; [ "$s" != S ]; do /bin/sleep 0.01; done'
# 1 件でも増えるか減れば不合格。
ACCEPTED_NOTICES = {'rm-何も消さない': 8, 'rm-一部を消す': 8, 'rm-raw.errを残す': 8, 'rm-core': 4,
                    'rm-何も消さない(raw.err)': 11, 'rm-raw.errを残す(raw.err)': 11, 'rm-core(raw.err)': 4,
                    'rm-走行中の中止(raw.err)': 10, 'rm-catの間の中止': 4, 'rm-rmの間の信号': 16, 'rm-rmの間の信号(raw.err)': 9,
                    'rm-rmが送る信号': 4}


def noticed_problems(found):
    return [] if found == ACCEPTED_NOTICES else [f'知らせの行の認めた差の件数が {found}(期待 {ACCEPTED_NOTICES})']


def notice_line(line, name, command, core=False):
    return b'implement-agent.sh: line %d: <pid> %-24s%s%s' % (line, NAMES[name], b'(core dumped) ' if core else b'', command)


def rm_notice(kind, ending, name, core=False):
    """後始末の `rm` が信号で死ぬケースの、認めた差(無ければ None)。"""
    if ending in RM_OLD:
        return Notice(f'rm-{kind}', notice_line(149, name, RM_OLD[ending], core), notice_line(150, name, RM_RUST, core)) \
            if name in ('KILL', 'XFSZ') else None
    # 中止の処理は HUP の罠を外しているので、HUP も番号つきの行になる。罠の無い信号では、罠が残っている。
    if kind == '一部を消す' or name not in (('KILL', 'XFSZ') if ending == '罠の無いUSR1' else ('HUP', 'KILL', 'XFSZ')):
        return None
    texts = (notice_line(149, name, b'wait "$CHILD_PID"', core), notice_line(150, name, RM_RUST, core))
    return Notice(f'rm-{kind}(raw.err)', *(b'E\n' + text + b'\n' for text in texts), 'raw.err')


# TERM を無視したランナーが KILL で止まったときの、478 行の知らせの行(旧版も Rust も出す)。
STUBBORN = {1: b'"$TIMEOUT_BIN" -k "$KILL_GRACE" "$rt_secs" "$@" 7>&- 8>&- 9>&-', 2: b'"$@" 7>&- 8>&- 9>&-'}
WAITED = {1: b'wait "$CHILD_PID"', 2: b'sleep 1'}   # 中止の信号を受けた時点で、旧版が最後に動かした命令


def kept_notice(kind, road, before=b''):
    """走行中の中止の後に残る raw.err の、認めた差。"""
    return Notice(kind, *(b'E\n' + before + notice_line(line, 'KILL', text) + b'\n'
                          for line, text in ((149, WAITED[road]), (150, RM_RUST))), 'raw.err')


def abort_notice(road, name, stubborn):
    """走行中の中止の後の `rm`。道 2 の `sleep 1` の間に INT が届くと、後の知らせの行はどちらも出ない。"""
    if road == 2 and name == 'INT':
        return None
    before = notice_line(478, 'KILL', STUBBORN[road]) + b'\n' if stubborn else b''
    return kept_notice('rm-走行中の中止(raw.err)', road, before)


def during_rm_notice(ending, road, name, kind='rm-rmの間の信号'):
    """`rm` の間に信号が届いたとき。罠のある INT では、どちらも出ない。中止の処理が罠を外した後の INT では出る(道 2 で先に
    INT が届いていれば出ない)。罠を外した後の TERM・HUP では、本体がすぐに終わるので出ない。"""
    if ending in RM_OLD:
        return None if name == 'INT' else Notice(kind, notice_line(149, 'KILL', RM_OLD[ending]),
                                                 notice_line(150, 'KILL', RM_RUST))
    shown = name != 'INT' if ending == '罠の無いUSR1' else name == 'INT' and (road, ending) != (2, '中止INT')
    return kept_notice('rm-rmの間の信号(raw.err)', road) if shown else None


def group_notices():
    """道具が信号で死んだときの、bash の知らせの行。子が死んだ時点の罠の状態(罠の前・後・後始末の中・中止の処理が罠を外した
    後)ごとに比べる。Rust が今も起動する道具だけを、偽物に替える。"""
    cases = []
    add = adder(cases, '知らせの行', core1=True)
    euc = {'LOCPATH': '@LOC', 'LC_ALL': 'ja_JP.eucJP', **SECRETS}
    secret = base.layout(prompt=SECRET_PROMPT)

    def dash(root):
        base.default_layout(root)
        (root / 'work/-v').write_bytes(SECRET_PROMPT)

    for name in SIX:
        add(f'罠の前-grep[{name}]', ['--runner', 'codex', '--prompt-file', '-v', '--cwd', '.'], setup=dash, env=SECRETS,
            dying=Dying('grep', name))
        # 罠の後: 当たりの隣が日本語なので、Rust も grep を起動する。2 回とも死ぬので、見つからない扱いになる。
        add(f'罠の後-grep -qw[{name}]', env=SECRETS, rust_grep=True, setup=secret, dying=Dying('grep', name, '[ "$1" = -qw ]'),
            acts={'help': text_of(out('は--sandbox workspace-writeは\n'.encode())), 'subhelp': text_of(out(b'none\n'))})
        add(f'罠の後-grep -qwの値[{name}]', env=SECRETS, rust_grep=True, setup=secret, dying=Dying('grep', name, '[ "$3" = workspace-write ]'),
            acts={'help': text_of(out('は--sandbox workspace-writeは --sandbox\n'.encode())), 'subhelp': text_of(out(b'none\n'))})
        # Rust が起動するのは、文を出す `cat` だけ(読むファイルが無く、`2>/dev/null` でない)。
        add(f'罠の後-cat[{name}]', env=euc, eucjp=True, setup=secret, acts=during('run', f"rm '{STATE}'/implement-*/raw.txt"),
            dying=Dying('cat', name, '[ ! -e "$1" ] && [ ! /proc/self/fd/2 -ef /dev/null ]'))
        add(f'罠の後-wc[{name}]', env=euc, eucjp=True, setup=secret, acts=during('probe', "rm '@R/p.md'; mkdir '@R/p.md'"),
            dying=Dying('wc', name, '[ -d /proc/self/fd/0 ]'))
        # `basename codex` は、Rust は起動しない(値が既定表の名前だけなので、文が出ない)。
        for tool, guard in (('dirname', None), ('basename', '[ "$1" != codex ]'), ('mktemp', None)):
            add(f'罠の後-{tool}[{name}]', VALID + ['--log-file', '@R/work/x.md'], env=euc, eucjp=True, setup=secret,
                dying=Dying(tool, name, guard))
    waiting = {'run': text_of(PART, err(b'E\n'), 'ready', HOLD)}
    endings = {'正常(dry-run)': dict(args=VALID + ['--dry-run']), '正常(本実行)': {},
               'die': dict(acts={'run': text_of(PART, 'exit 3')}),
               '想定外の失敗': dict(acts={'probe': text_of(out(b'pong\n'), sh("rm '@R/p.md'"))}),
               '中止TERM': dict(acts=waiting, plan=(('ready:run', 'TERM', False),)),
               '中止HUP': dict(acts=waiting, plan=(('ready:run', 'HUP', False),)),
               '中止INT': dict(acts=waiting, plan=(('ready:run', 'INT', False),)),
               '罠の無いUSR1': dict(acts=waiting, plan=(('ready:run', 'USR1', False),))}
    for ending, values in endings.items():
        values = {'env': euc, 'eucjp': True, 'setup': secret, **values}
        for kind, before in RM_KINDS.items():
            for name in SIX:
                add(f'後始末-rm-{kind}-{ending}[{name}]', dying=Dying('rm', name, before=before),
                    notice=rm_notice(kind, ending, name), **values)
        add(f'後始末-rm-core-{ending}[XFSZ]', dying=Dying('rm', 'XFSZ'), core1=False, corefull=True,
            notice=rm_notice('core', ending, 'XFSZ', True), **values)
    # 走行中の中止の後始末: ランナーがすぐ止まるか、KILL で止まるか。知らせの行は、どちらも残った raw.err に入る。
    stubborn = text_of(PART, err(b'E\n'), f'ignore {int(signal.SIGTERM)}', 'ready', HOLD)
    dies = dict(env=euc, eucjp=True, setup=secret, dying=Dying('rm', 'KILL'))
    for road in (1, 2):
        for name in ('INT', 'TERM', 'HUP'):
            for label, script in (('すぐ止まる', waiting['run']), ('TERMを無視', stubborn)):
                add(f'中止の後のrm-{label}[{name}]-道{road}', road=road, acts={'run': script},
                    plan=((plan_when(road, 'run'), name, False),), notice=abort_notice(road, name, script is stubborn), **dies)
    # 前面の `cat` の間に中止の信号を受けた後の `rm`(知らせの行は stderr に出る)。
    for point in ('block-cat', 'out-cat'):
        for name in ('INT', 'TERM', 'HUP'):
            text = b'cat "$2" 2> /dev/null' if point == 'block-cat' else b'cat "$RAW_OUT"'
            add(f'catの間の中止の後のrm-{point}[{name}]', stop=(point, name), **dies, notice=None if name == 'INT' else Notice(
                'rm-catの間の中止', notice_line(149, 'KILL', text), notice_line(150, 'KILL', RM_RUST)))
    # 後始末の `rm` を待つ間に届く信号。包みが `rm` の中で止まった印を見てから送り、送った後に `rm` を死なせる。
    for road in (1, 2):
        for ending, values in endings.items():
            if 'plan' in values:
                values = {**values, 'plan': ((plan_when(road, 'run'), *values['plan'][0][1:]),)}
            for name in ('INT', 'TERM', 'HUP'):
                add(f'rmの間の信号-{ending}[{name}]-道{road}', road=road, stop=('rm', name),
                    notice=during_rm_notice(ending, road, name), **{**dies, **values})
    # 偽の `rm` が、本体へ信号を送ってから、すぐに自分を信号で死なせる。信号の方が必ず先で、間はごく短い。CPU を 1 つにして、本体が
    # 信号に気付く前に `rm` が終わる順にする(その順でだけ出る見落としを、1 回で見つけるため)。
    for road in (1, 2):
        for ending in ('正常(本実行)', '中止TERM', '中止HUP', '中止INT'):
            values = endings[ending]
            if 'plan' in values:
                values = {**values, 'plan': ((plan_when(road, 'run'), *values['plan'][0][1:]),)}
            for name in ('INT', 'TERM', 'HUP') if ending in RM_OLD else ('TERM', 'HUP'):
                add(f'rmが送る信号-{ending}[{name}]-道{road}', road=road, one_cpu=True, **{
                    **dies, **values, 'dying': Dying('rm', 'KILL', before=f'{WAITING % "$PPID"}; kill -{name} $PPID'),
                    'notice': during_rm_notice(ending, road, name, 'rm-rmが送る信号')})
    # 偽の `mktemp` が、本物でフォルダを作り、罠の無い信号を本体へ送ってから、すぐに終了値 0 で終わる。空の保護領域が残る。
    # 旧版の親は、コマンド置換のサブシェルなので、本体の番号は、セッションの番号(本体と同じ)から読む。
    main = 'read -r a b c d e MAIN rest </proc/$$/stat'
    for name in ('USR1', 'ALRM'):
        add(f'mktempが送る信号[{name}]', VALID + ['--dry-run'], one_cpu=True, env=euc, eucjp=True, setup=secret,
            dying=Dying('mktemp', None, before=f'{main}; "$REAL" "$@"; {WAITING % "$MAIN"}; kill -{name} $MAIN'))
    # UTF-8 の `rm`(Rust の中で動く)が、中止の後に、消せない文を raw.err へ書く途中で大きさの上限に当たる。
    for left in (0, 3, 60):
        filled = text_of(sh(f"chmod 500 '{STATE}'/implement-*; head -c {base.NEARLY + 2 - left} /dev/zero | tr '\\0' q >&2"), 'ready', HOLD)
        for road in (1, 2):
            for name in ('INT', 'TERM'):
                add(f'中止の後のrmの文が上限-残り{left}[{name}]-道{road}', road=road, acts={'run': filled}, fsize=base.NEARLY + 2,
                    plan=((plan_when(road, 'run'), name, False),), env=SECRETS, setup=secret)
    # 中止の TERM を受けたランナーの死に方ごとの、478 行の知らせの行。`rm` が保護領域を消せないので、raw.err が残る。
    ways = {'KILL': f'onterm die {int(signal.SIGKILL)}', 'ALRM': f'onterm die {int(signal.SIGALRM)}', 'exit3': 'onterm exit 3',
            'TERM': f'onterm die {int(signal.SIGTERM)}'}
    for way, text in ways.items():
        script = text_of(PART, err(b'E\n'), sh(f"chmod 500 '{STATE}'/implement-*"), text, 'ready', HOLD)
        for road in (1, 2):
            for name in ('INT', 'TERM'):
                add(f'中止でランナーが死ぬ-{way}[{name}]-道{road}', road=road, acts={'run': script},
                    plan=((plan_when(road, 'run'), name, False),), env=SECRETS, setup=secret)
    # ヘルプ照合の `grep` を待つ間に届く信号。当たりの隣が日本語なので、Rust も `grep` を起動する。
    for label, guard in (('語', '[ "$1" = -qw ]'), ('値', '[ "$3" = workspace-write ]')):
        for name in ('INT', 'TERM', 'HUP'):
            add(f'grepの間の信号-{label}[{name}]', env=SECRETS, rust_grep=True, setup=secret, dying=Dying('grep', 'KILL', guard),
                stop=('help-grep' if label == '語' else 'help-grep:2', name),
                acts={'help': text_of(out('は--sandbox workspace-writeは --sandbox\n'.encode())), 'subhelp': text_of(out(b'none\n'))})
    add('罠の前-grep-core[XFSZ]', ['--runner', 'codex', '--prompt-file', '-v', '--cwd', '.'], setup=dash, env=SECRETS,
        dying=Dying('grep', 'XFSZ'), core1=False, corefull=True)
    add('罠の後-cat-core[XFSZ]', env=euc, eucjp=True, setup=secret, acts=during('run', f"rm '{STATE}'/implement-*/raw.txt"),
        dying=Dying('cat', 'XFSZ', '[ ! -e "$1" ] && [ ! /proc/self/fd/2 -ef /dev/null ]'), core1=False, corefull=True)
    # 後始末の `cat` が大きさの上限で死ぬ形。直前の命令も `cat` になるように、`cat` の間に中止の信号を送る。
    near = dict(stdout='nearly', fsize=base.NEARLY + 2, env=SECRETS, setup=secret)
    for point, acts in (('block-cat', None), ('out-cat', None), ('block-cat', 'exit 3')):
        for name in ('TERM', 'HUP', 'INT'):
            for ignored in ((), (SIGNALS['XFSZ'],)):
                add(f'直前がcat-{point}{"-失敗" if acts else ""}[{name}]{"-XFSZ無視" if ignored else ""}', stop=(point, name),
                    acts={'run': text_of(out(b'RAWX\n'), *((acts,) if acts else ()))}, ignore=ignored,
                    **near)
    for road in (1, 2):
        for name in ('HUP', 'INT'):
            add(f'中止の処理のcatが上限[{name}]-道{road}', road=road, acts={'run': text_of(out(b'RAWX\n'), 'ready', HOLD)},
                plan=((plan_when(road, 'run'), name, False),), **near)
    # UTF-8 の `rm` は、Rust の中で動く。文を書く途中で上限に当たると、bash も同じ fd 2 へ知らせの行を書けない。
    for room in (0, 2, 20):
        for ignored in ((), (SIGNALS['XFSZ'],)):
            add(f'rmの文の途中で上限[{room}]{"-XFSZ無視" if ignored else ""}', acts=during('run', f"chmod 500 '{STATE}'"),
                stderr='nearly', room=room, env=SECRETS, setup=secret, ignore=ignored)
    return cases


# ---- 値の中の `\` + 途中で切れた字 + `\`(Rust だけを、固定した期待値と比べる) ----

# 旧版の bash は、`${x%…}`(lex_norm 375・376 行)の後で、切れた字から後ろを捨てる。旧版の結果は毎回同じとは限らないので、
# 旧版は流さない(実測の回数は docs/design.md)。
TRUNCATED = {'E3': b'x\\\xe3\\y', 'C2': b'x\\\xc2\\y', 'E3の後が長い': b'x\\\xe3\\yyyy zz\\w', '2つ': b'\\\xe3\\\\\xe3\\q',
             '末尾': b'x\\\xe3\\'}
WAYS = {'本実行': ((), {}), 'dry-run': (('--dry-run',), {}),
        '本実行-eucJP': ((), {'env': {'LOCPATH': '@LOC', 'LC_ALL': 'ja_JP.eucJP'}, 'eucjp': True})}
TRUNCATED_COUNT = 48   # 切れた値 16 組(UTF-8 の本実行 5・dry-run 5・EUC-JP の本実行 6)× 置き場の形 3
BEFORE = b'before\n'


def value_case(group, label, value, way, taken=None):
    """--log-file の置き場のフォルダに value を入れる。taken は、同じ名前のファイルを先に置くフォルダ(根からの相対)。"""
    extra, kw = WAYS[way]

    def setup(root):
        base.default_layout(root)
        for folder in (b'D/' + value + b'/in', *((taken,) if taken else ())):
            os.makedirs(os.fsencode(root) + b'/' + folder, exist_ok=True)
        if taken:
            with open(os.fsencode(root) + b'/' + taken + b'/log.md', 'wb') as handle:
                handle.write(BEFORE)
    return RunCase(group, label, [*VALID, '--log-file', b'@R/D/' + value + b'/in/log.md', *extra], setup=setup, **kw)


def group_values():
    """字が完全な値は、旧版と比べる(切れた値の対照)。"""
    cases = []
    for way in WAYS:
        value = b'x\\' + 'あ'.encode('euc_jp' if 'eucJP' in way else 'utf-8') + b'\\y'
        for label, taken in (('ふつう', None), ('先に在る', b'D/' + value + b'/in'), ('切れた所に先に在る', b'D/x\\')):
            cases.append(value_case('置き場の字', f'{label}[{way}]', value, way, taken))
    return cases


def truncated_problems(value, taken, side, plain):
    """切れた値の Rust の結果と、固定した期待値の違い。plain は、字が完全な値の Rust の結果(旧版と同じことを別に比べる)。"""
    place, cut = b'D/' + value + b'/in/log.md', b'D/' + value[:value.index(b'\\') + 1] + b'/log.md'
    key, cut_key = (item.decode('utf-8', 'surrogateescape') for item in (place, cut))
    root, problems = b'@R/', []
    refused = taken == 'given'
    refusal = ("ERROR [usage] --log-file のパスに既にエントリが在る: @R/{0}/log.md(--log-file の置き場 '@R/{0}' に同じ名前が先に置かれている。"
               '上書きしない。symlink やハードリンクを経由して外のファイルへ書かないため。別の名前を渡す)\n')
    want = {'returncode': 2 if refused else 0, 'stdout': b'' if refused else plain.stdout,
            'stderr': refusal.encode().replace(b'{0}', b'D/' + value + b'/in')
            if refused else 'NOTE: ログ: '.encode() + root + place + b'\n'}
    for name, value in want.items():
        found = getattr(side, name)
        if isinstance(found, bytes):
            found = found.replace(os.fsencode(str(side.run.root)) + b'/', root)
        if found != value:
            problems.append(f'{name} が固定と違う: 期待 {value!r}・実際 {found!r}')
    before, after = side.masked.initial, side.masked.tree
    if taken:
        kept = key if refused else cut_key
        if after.get(kept) != before.get(kept) or before.get(kept, ('',))[0] != 'file':
            problems.append(f'先に在ったファイルが変わった: {kept!a}')
    made = {name for name in set(before) | set(after) if before.get(name) != after.get(name)}
    log = [name for name in made if not name.startswith('home')]
    if log != ([] if refused else [key]):
        problems.append(f'変わったエントリが、渡した場所のログだけでない: {sorted(log)!a}')
    elif log:
        ours = [after[key]]
        theirs = [entry for name, entry in plain.masked.tree.items() if name.endswith('/in/log.md')]
        if ours != theirs:
            problems.append(f'ログの種類・権限・中身が、字が完全な値のログと違う: {ours}・{theirs}')
    return problems


def run_truncated(root):
    """(流した件数, 問題)。"""
    problems, count = [], 0
    for way in WAYS:
        plain = one_side(value_case('切れた字', way, b'x\\' + 'あ'.encode('euc_jp' if 'eucJP' in way else 'utf-8') + b'\\y', way),
                         root / 'cases/plain', False)
        base.remove_root(root / 'cases/plain')
        values = {**TRUNCATED, **({'C6': b'x\\\xc6\\y'} if 'eucJP' in way else {})}
        for name, value in values.items():
            places = {None: None, 'given': b'D/' + value + b'/in', 'cut': b'D/' + value[:value.index(b'\\') + 1]}
            for taken, folder in places.items():
                count += 1
                case = value_case('切れた字', f'{name}-{taken}[{way}]', value, way, folder)
                side = one_side(case, root / f'cases/t{count}', False)
                problems += [f'切れた字/{case.label}: {item}' for item in truncated_problems(value, taken, side, plain)]
                base.remove_root(root / f'cases/t{count}')
    if count != TRUNCATED_COUNT:
        problems.append(f'切れた字の件数が {count} 件(期待 {TRUNCATED_COUNT} 件)')
    return count, problems


def group_points():
    cases = []
    add = adder(cases, '止め所の信号')
    failing = {'probe': text_of(PART, 'exit 3')}
    for point in POINTS:
        for name in ('TERM', 'HUP', 'INT'):
            acts = failing if point == 'probe-cat' else None
            add(f'{point}[{name}]', stop=(point, name), acts=acts)
            if point == 'timeout-check':
                # 本物の子が前面に居るので、グループへの信号も旧版と同じ届き方になる。
                add(f'{point}[{name}]-グループ', stop=(point, name), stop_group=True)
                add(f'{point}[{name}]-無視', stop=(point, name), ignore=(SIGNALS[name],))
    add('prompt-wcで消す', stop=('prompt-wc', None), swap=base.write('p.md', b'later\n'))
    for label, command in (('改名', base.move(base.FIRST_LOG, 'work/moved.md')), ('消す', base.remove_file(base.FIRST_LOG))):
        add(f'block-catでログを{label}', stop=('block-cat', None), swap=command)
    return cases


def group_conditions():
    """完了条件 3〜7(決まった値)。6 は「本体の SIGKILL」の群で確かめる。"""
    cases = []
    add = adder(cases, '完了条件')
    args = ['--runner', 'codex', '--prompt-file', 'p.md', '--cwd', 'work']
    here = {'cwd': '.', 'setup': None}

    def log_of(side):
        texts = list((side.masked.texts or {}).values())
        return texts[0] if len(texts) == 1 else b''

    def clean(side):
        return [f'保護領域が残った: {k}' for k in side.tree if '/implement-' in k and '/dev-workflow/' in k]

    def expect(code, raw, *parts):
        def check(side, root, legacy):
            problems = clean(side) if isinstance(side.run, Run) else []
            if side.returncode != code:
                problems.append(f'終了値が {code} でない: {side.returncode}')
            if side.masked.stdout != raw:
                problems.append(f'stdout が決まった値でない: {side.masked.stdout[:200]!r}')
            if isinstance(side.run, Run):
                problems += [f'ログに無い: {part!r}' for part in parts if part not in log_of(side)]
                if side.run.left:
                    problems.append(f'ランナーが残った: {side.run.left}')
            return problems
        return check

    def no_fds(side, root, legacy):
        records = side.records.get('codex', [])
        bad = [fd for r in records for fd in r.get('fds', []) if fd.split(b' ')[0] in (b'7', b'8', b'9')]
        return [f'ランナーに 7・8・9 が渡った: {bad}'] if bad or (not records and isinstance(side.run, Run)) else []

    for road in (1, 2):
        add(f'3-道{road}', args, road=road, expect=expect(0, b'RAW\n', '**結果**: OK'.encode()), **here)
        add(f'4-道{road}', args + ['--run-timeout', '@T'], road=road, acts={'run': IGNORE}, deadline='run', ladder=LADDER,
            expect=expect(9, b'part\n', b'[run-timeout]'), **here)
        add(f'5-道{road}', args, road=road, acts={'run': OBEY}, plan=((plan_when(road, 'run'), 'TERM', False),),
            expect=expect(143, b'part\n', '**中止**: シグナル TERM を受信したため'.encode(), b'part\n'), **here)
        add(f'7-道{road}', args, road=road, fds=(7, 8, 9), expect=no_fds, **here)
    return cases


GROUPS = (group_inherited, group_help, group_probe, group_run, group_deadline, group_signals, group_killed, group_startup,
          group_swaps, group_same_file, group_big, group_faults, group_locale, group_charsets, group_notices, group_values,
          group_points, group_conditions)


def all_cases():
    cases = [case for make in GROUPS for case in make()]
    names = [case.name for case in cases]
    twice = sorted(name for name, count in collections.Counter(names).items() if count > 1)
    if twice:
        raise AssertionError(f'ケースの名前が重なる: {twice[:5]}')
    return cases


def weight(case):
    """長く待つケースほど先に始める(全体の終わりが、最後に始めた長いケースで延びないように)。"""
    seconds = (case.ladder[0] if case.ladder and case.deadline else 0) + GRACE * (len(case.plan) + bool(case.deadline))
    return seconds + (3 if case.road == 2 else 0)


# ---- Mac の固定期待 ----

def static_reason(case):
    """Mac で流さない理由(ケースの形から決まるもの)。"""
    if case.road != 2:
        return '道 1(GNU の timeout が Mac に入っているとは限らない)'
    if case.group != '引き継ぎ(道 2)':
        reason = base.static_mac_reason(case)
        if reason:
            return reason
    if case.fsize_at is not None or case.room is not None or case.corefull:
        return 'RLIMIT_FSIZE の位置か core の有無が機械に依る'
    numbers = {int(signal.SIGUSR1)}
    if any(name == 'USR1' for _, name, _ in case.plan) or any(
            f'die {number}\n' in text for number in numbers for text in (case.acts or {}).values()):
        return '信号の番号が Linux と Mac で違う(終了値に出る)'
    if case.rust_grep:
        return 'Rust も grep を起動する(Mac の BSD の grep の結果を、GNU の grep の旧版と照らせない)'
    if case.dying is not None:
        return '信号で死ぬ偽の道具の知らせの行は基準の版で測った(Mac は単体テストで確かめる)'
    if case.tools is not None:
        return '壊れた timeout の文と結果は基準の版で測った'
    if any('CHLD' in str(item) for item in (*case.ignore, *case.block)):
        return 'SIGCHLD の扱いは OS に依る'
    if case.env and any(name in case.env for name in ('BASH_VERSION', 'ap_i', 'RUNNER', 'MODEL', 'ln_out')):
        return '子の環境の表は基準の bash 5.2.21 で測った(基準の版)'
    return None


def early_records(side):
    return {tool: [r for r in items if tool != 'grep' or r.get('point') == b'grep'] for tool, items in side.records.items()
            if tool in base.TOOL_NAMES}


def fixed_value(value, root):
    if isinstance(value, bytes):
        return base.to_fixed_text(value, root)
    if isinstance(value, dict):
        return {key: fixed_value(item, root) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [fixed_value(item, root) for item in value]
    return value


def back_value(value, root, keep=()):
    if isinstance(value, str):
        return base.from_fixed_text(value, root)
    if isinstance(value, dict):
        return {key: item if key in keep else back_value(item, root, keep) for key, item in value.items()}
    if isinstance(value, list):
        return [back_value(item, root, keep) for item in value]
    return value


KEEP = ('left', 'graces', 'relation')


def fixed_entry(case, root, old):
    """旧版の結果を Mac の固定期待の形にする。入れないときは理由の文字列。"""
    reason = static_reason(case)
    if reason:
        return reason
    if old is None:
        return '旧版の結果を取れない'
    if old.run.log_lines:
        return 'ログに bash か GNU の道具の文が出る(基準の版)'
    reason = base.dynamic_mac_reason(case, old)
    # Mac だけの差では、Mac の旧版(その Mac の bash)と比べない。Rust が出す行は、機械に依らない。
    if reason and not (case.group == MAC_SAME and reason == base.BASH_LINE):
        return reason
    known = (b'No such file or directory',) if case.group == MAC_SAME else ()
    entry = base.mac_fixed_entry(case, root, dataclasses.replace(old, records=early_records(old)), known=known)
    if isinstance(entry, str):
        return entry
    for name, value in (old.masked.removals or {}).items():
        if entry['tree'].get(name):
            entry['tree'][name][2] = value
    problems = []
    found = summary(old, problems, '旧版')
    found.pop('timeouts')
    found.pop('greps')     # Rust は起動しない(rust_grep のケースは入れない)
    found.pop('texts')
    entry['run'] = fixed_value(found, root)
    if copies_onto_itself(old):
        entry['itself'] = True
    return entry


def copies_onto_itself(old):
    """旧版の `cat` が、読むファイルと同じファイルへ書こうとしたか(包みの記録)。Mac の旧版は、この形で書き続ける。"""
    return any(record.get('itself') == b'1' for record in old.records.get('cat', []))


def fixed_side(entry, root, rust):
    side = base.side_from_fixed(entry, root, rust)
    found = back_value(entry['run'], root, KEEP)
    found.update(timeouts=[], greps=[], texts=[])
    side.run = FixedRun(found)
    return side


def pack_fixed(entries):
    """固定期待のファイルの形(同じ環境の並びは、表に 1 つだけ置く)。"""
    table, cases, itself = {}, {}, {}
    for name, entry in sorted(entries.items()):
        if isinstance(entry, str):
            continue
        entry = json.loads(json.dumps(entry))
        for runner in entry['run']['runners']:
            key = base.sha256_bytes('\n'.join(runner['env']).encode('utf-8', 'surrogateescape'))[:16]
            table[key] = runner['env']
            runner['env'] = key
        (itself if entry.pop('itself', False) else cases)[name] = entry
    return {'about': 'bash 4.0 以上が無い Mac で、Rust と比べる旧版の結果(基準の容器の範囲 full で旧版を流して作る。Rust の出力は'
                     '使わない)。unperformed は、Mac で流さないケースと理由。environments は、ランナーの環境の並び。itself は、Mac だけの差として認めた形'
                     '(旧版の cat が、読むファイルと同じファイルへ書く)で、合格にも未実施にも数えない',
            'environments': dict(sorted(table.items())), 'cases': cases, 'itself': itself,
            'unperformed': {name: entry for name, entry in sorted(entries.items()) if isinstance(entry, str)}}


def load_fixed(path=None):
    data = json.loads((path or MAC_FIXED).read_text(encoding='utf-8'))
    for entry in (*data['cases'].values(), *data.get('itself', {}).values()):
        for runner in entry['run']['runners']:
            runner['env'] = data['environments'][runner['env']]
    return data


def check_fixed(entries):
    """範囲 full: 今の旧版の結果から作った固定期待が、固定したファイルと同じこと。"""
    packed = pack_fixed(entries)
    fixed = json.loads(MAC_FIXED.read_text(encoding='utf-8')) if MAC_FIXED.is_file() else {}
    problems = []
    for key in ('cases', 'itself', 'unperformed'):
        a, z = fixed.get(key, {}), packed[key]
        changed = sorted(name for name in set(a) | set(z) if a.get(name) != z.get(name))
        if changed:
            problems.append(f'Mac の固定期待({key})が今の旧版の結果と違う({len(changed)} 件): {changed[:4]}')
    return problems


def pack_same(entries):
    """Mac だけの差の固定期待(基準の容器の旧版から作る)。名前の一覧と数も持つ。"""
    refused = {name: entry for name, entry in entries.items() if isinstance(entry, str)}
    if refused:
        raise AssertionError(f'Mac だけの差の旧版の結果を固定期待にできない: {refused}')
    packed = pack_fixed(entries)
    if packed['cases']:
        raise AssertionError(f'読むファイルと同じファイルへ書かないケースが混ざっている: {sorted(packed["cases"])}')
    return {'about': 'Mac だけの差として認めた形(生出力かプローブの出力のファイルと標準出力の行き先が同じファイル)の、Rust の期待。基準の容器の'
                     '旧版(GNU の cat)を流して作る。Mac では旧版と比べない',
            'count': len(entries), 'names': sorted(entries), 'environments': packed['environments'], 'cases': packed['itself']}


def run_mac_same(root, jobs, wide, full, write=None):
    """(件数, 不一致の件数, 問題)。full(基準の容器)では旧版も流し、旧版・Rust・固定期待の 3 つが同じことを確かめる。Mac と
    その模擬では、旧版を流さず、Rust を固定期待と比べる。"""
    cases = mac_same_cases()
    fixed = None if write else load_fixed(MAC_SAME_FILE)
    if fixed is not None:
        names = sorted(case.name for case in cases)
        if not (len(names) == fixed['count'] == MAC_SAME_COUNT and names == fixed['names'] == sorted(fixed['cases'])):
            return len(cases), len(cases), [f'{MAC_SAME}: 件の名前か数が固定と違う: {names}']
    found = in_lanes(run_case, [((case, root / 'cases' / f'm{index}', None if full else fixed['cases'][case.name]), True)
                                for index, case in enumerate(cases)], jobs, wide)
    results = {case.name: result for case, result in zip(cases, found)}
    bad = {name: list(result.problems) + list(result.slower) for name, result in results.items()}
    if full:
        packed = pack_same({name: result.entry or '旧版の結果を取れない' for name, result in results.items()})
        if write:
            Path(write).write_text(json.dumps(packed, ensure_ascii=True, indent=1) + '\n', encoding='utf-8')
        elif packed != json.loads(MAC_SAME_FILE.read_text(encoding='utf-8')):
            for name in packed['cases']:
                bad[name].append('旧版の結果が固定期待と違う(固定期待を作り直す)')
    problems = [f'{name}: {item}' for name, items in bad.items() for item in items]
    problems += [f'{name}: 記録: {results[name].note}' for name, items in bad.items() if items and results[name].note]
    return len(cases), sum(bool(items) for items in bad.values()), problems


# ---- 流し方 ----

def waits_long(case):
    return bool(case.signalled or case.plan) or case.road == 2


ITEMS = []


def one_item(index):
    job, item, _ = ITEMS[index]
    return job(*item)


def in_lanes(job, items, jobs, wide):
    """items の (引数, 待つか) を、別々のプロセスで流す。CPU を使うものは jobs 本、待つだけの時間が長いものは wide 本まで
    同時に流す(1 つのプロセスのスレッドで流すと、印を読む処理が 1 本の CPU に集まって遅くなる)。"""
    global START, ITEMS
    ITEMS = [(job, item, long) for item, long in items]   # 配置の関数は渡せないので、fork で受け継ぐ
    START = FORK.Semaphore(max(jobs // 2, 1))
    pools = [concurrent.futures.ProcessPoolExecutor(max_workers=count, mp_context=FORK) for count in (jobs, wide)]
    try:
        futures = [pools[bool(long)].submit(one_item, index) for index, (_, _, long) in enumerate(ITEMS)]
        return [future.result() for future in futures]
    finally:
        for pool in pools:
            pool.shutdown(cancel_futures=True)


def run_all(cases, root, jobs, wide, fixed=None):
    """(ケースの名前 → 結果, 上限だけを超えて流し直した数)。"""
    order = sorted(cases, key=lambda case: -weight(case))
    known = {**fixed['cases'], **fixed['itself']} if fixed else {}
    expected = [known.get(case.name) for case in order]
    found = in_lanes(run_case, [((case, root / 'cases' / f'c{index}', entry), waits_long(case))
                                for index, (case, entry) in enumerate(zip(order, expected))], jobs, wide)
    results = {case.name: result for case, result in zip(order, found)}
    again = 0
    for case, entry in zip(order, expected):
        result = results[case.name]
        if result.slower and not result.problems:
            again += 1
            print(f'{PREFIX}: 上限だけを超えたので、単独で流し直す: {case.name}: {result.slower}', flush=True)
            second = run_case(case, root / 'cases' / f'r{again}', entry)
            result.problems = second.problems + [f'流し直しても上限を超えた: {item}' for item in second.slower]
            result.late += second.late
            result.kinds = [*result.kinds, *second.kinds]
    return results, again


def old_once(case, root):
    """旧版だけを 1 回流す。(比べる値, 間に合わなかった回数)。値が None なら、最後まで間に合わなかった。"""
    late = 0
    try:
        for limit in case.ladder or (None,) * 3:
            chosen = case.at(limit) if limit else case
            side = one_side(chosen, root, True)
            if lateness(chosen, side) is None:
                break
            late += 1
        else:
            return None, late
        side = at_first(case, limit, side)     # 回ごとにやり直しの回数が違っても、同じ秒数で比べる
        codeset = base.locale_codeset(base.case_entries(case, root, True))
        text = base.mask_pids(base.normalize_old(side.masked.stderr, codeset))[0].replace(str(root).encode(), b'@R')
        text = re.sub(r'(本実行で|プローブに) [0-9]+ 秒', '<期限>', text.decode(errors='surrogateescape'))
        return (side.returncode, text, side.stdout, tuple(side.run.left),
                sum(1 for seconds, _ in side.run.wait_lines if seconds == GRACE), tuple(sorted(side.masked.tree.items()))), late
    finally:
        base.remove_root(root)


def stability(cases, root, times, grace_times, jobs, wide):
    """信号の地点ごとに、旧版だけを何回も流し、結果が揺れないことを確かめる。(流した回数, 間に合わない回, 問題)。"""
    picked = [case for case in cases if case.stop or case.plan]
    runs = [case for case in picked
            for _ in range(grace_times if any(when.startswith('grace') for when, _, _ in case.plan) else times)]
    found = in_lanes(old_once, [((case, root / 'cases' / f's{index}'), waits_long(case)) for index, case in enumerate(runs)],
                     jobs, wide)
    seen = collections.defaultdict(collections.Counter)
    for case, (value, _) in zip(runs, found):
        if value is not None:
            seen[case.name][value] += 1
    problems = [f'止め所の揺れ/{name}: 旧版の結果が {len(kinds)} 通りに揺れた: '
                f'{[(value[0], value[1][-300:], value[3], value[4], count) for value, count in kinds.items()]}'
                for name, kinds in seen.items() if len(kinds) > 1]
    problems += [f'止め所の揺れ/{case.name}: 1 回も結果を取れない' for case in picked if not seen[case.name]]
    return len(runs), sum(late for _, late in found), problems


def case_lists(cases):
    groups = {}
    for case in cases:
        groups.setdefault(case.group, []).append(case.name)
    return {group: {'count': len(names), 'sha256': base.sha256_bytes('\n'.join(sorted(names)).encode())}
            for group, names in groups.items()}


def build_tools(root):
    """包みと偽のランナーを組む。"""
    global RUNNER
    base.TOOLS = base.Tools(root / 'tools')
    for tool in EXTRA_TOOLS:
        base.TOOLS.real[tool] = base.real_tool(tool)
    found = shutil.which('timeout', path='/usr/bin:/bin')
    for tool in RUNNERS:
        base.TOOLS.real[tool] = found
    RUNNER = root / 'tools/runner'
    done = subprocess.run([shutil.which('cc'), '-O2', '-w', '-o', str(RUNNER), str(FIXTURES / 'runner.c')], capture_output=True)
    if done.returncode:
        raise AssertionError(f'runner.c を組めない: {done.stderr.decode(errors="replace")[:400]}')


# 旧版と Rust の結果の違いではない問題の頭(時間切れ・間に合わなかった回・時間の上限・比較器の例外)。
NO_RESULT = (*base.NO_RESULT, '用意が最後まで間に合わない', '流し直しても上限を超えた')


def differing(failures):
    """結果の違いが在るケースの名前。変異の検出は、この件数で決める。"""
    return base.differing(failures, NO_RESULT)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--fixture', required=True)
    parser.add_argument('--scope', choices=('full', 'mac'))
    parser.add_argument('--groups', help='開発用: 指定した群だけを流す(合格に数えない。終了値 3)')
    parser.add_argument('--case', help='開発用: 名前にこの字を含むケースだけを流す(合格に数えない。終了値 3)')
    parser.add_argument('-j', type=int, default=os.cpu_count() or 4, help='用意(CPU を使う所)を同時に行う数')
    parser.add_argument('--wide', type=int, default=96, help='待っているケースを含めて同時に流す数')
    parser.add_argument('--stability', type=int, help='開発用: 旧版だけを、信号のケースごとにこの回数流す(終了値 3)')
    parser.add_argument('--grace-stability', type=int, help='開発用: 5 秒の待ちの間に送るケースの回数')
    parser.add_argument('--part', help='開発用: ケースを等分した 1 つだけを流す(例: 0/4。合格に数えない。終了値 3)')
    parser.add_argument('--repeat', type=int, help='開発用: --case で選んだケースを、この回数ずつ流す(合格に数えない。終了値 3。'
                        '不一致があれば 1)')
    parser.add_argument('--write-mac-fixed', help='開発用: Mac の固定期待を書く(合格に数えない)')
    parser.add_argument('--write-mac-same', help='開発用: Mac だけの差の固定期待を書く(基準の容器だけ。合格に数えない)')
    parser.add_argument('--write-case-lists', help='開発用: ケースの一覧の固定を書く(合格に数えない)')
    args = parser.parse_args(argv)
    if base.SIMULATE_MAC:
        if args.scope == 'full' or not LINUX:
            raise ValueError('R4X1_SIMULATE_MAC=1 は Linux で、範囲 mac だけに使う')
        base.LINUX, base.SYSTEM = False, 'darwin'
        print(f'{PREFIX}: Mac の経路の模擬(R4X1_SIMULATE_MAC=1)です。Linux の合格でも、Mac の実機の確認でもありません', flush=True)
    if sys.version_info[:2] != (3, 10) or os.geteuid() == 0:
        raise ValueError('R4X-3 の比較は Python 3.10 系・root 以外で実行してください')
    base.FIXTURE = base.fixture_path(args.fixture)
    os.umask(0o022)
    # 背景のシェルから始めると、SIGINT・SIGQUIT が無視のまま子へ渡る。いつも既定から始める。
    signal.signal(signal.SIGINT, signal.default_int_handler)
    signal.signal(signal.SIGQUIT, signal.SIG_DFL)
    scope = args.scope or ('full' if LINUX and not base.SIMULATE_MAC else 'mac')
    started = time.monotonic()
    base.BASH = None if scope == 'mac' else base.find_bash()
    base.check_sources()
    problems, unperformed = [], []
    if scope == 'full':
        missing = base.baseline()
        if missing:
            raise AssertionError(f'基準の版と違う道具がある(版に依る欄を比べられない): {missing}')
        problems += [f'範囲 full の要件: {item}' for item in base.full_requirements()]
    pattern, soft, hard = base.core_state()
    if scope == 'full' and hard == 0:
        raise AssertionError('RLIMIT_CORE の硬い上限が 0(`(core dumped)` の付くケースを流せない)')
    print(f'{PREFIX}: core_pattern: {pattern!r}・RLIMIT_CORE: {soft}/{hard}', flush=True)
    root = base.work_root()
    try:
        build_tools(root)
        if LINUX and not base.SIMULATE_MAC:
            base.EUCJP = base.make_eucjp(root)
            make_charsets()
        base.BACK = base.Back()
        cases = all_cases()
        lists = case_lists(cases)
        if args.write_case_lists:
            Path(args.write_case_lists).write_text(json.dumps(lists, ensure_ascii=False, indent=1, sort_keys=True) + '\n',
                                                   encoding='utf-8')
            return 3
        if args.write_mac_same:
            if scope != 'full':
                raise ValueError('--write-mac-same は、基準の容器の範囲 full だけに使う')
            count, bad, found = run_mac_same(root, max(args.j, 1), args.wide, True, args.write_mac_same)
            print(f'{PREFIX}: {MAC_SAME}の固定期待: {count} 件(不一致 {bad} 件){found or ""}')
            return 3 if not bad else 1
        partial = bool(args.groups or args.case or args.part)
        if not partial and json.loads(CASE_LISTS.read_text(encoding='utf-8')) != lists:
            problems.append('ケースの一覧が固定と違う')
        fixed, itself = None, set()
        if scope == 'mac':
            fixed = load_fixed()
            itself = set(fixed['itself'])
            if len(itself) != MAC_LOG_COUNT or itself != {case.name for case in cases if case.name in itself and
                                                          case.group in SAME_FILE_GROUPS}:
                problems.append(f'{MAC_SAME}(書き先がログ)の件の名前か数が固定と違う: {sorted(itself)}')
            listed = set(fixed['cases']) | itself | set(fixed['unperformed'])
            if listed != {case.name for case in cases}:
                problems.append(f'Mac の固定期待の一覧がケースと違う: {sorted(listed ^ {case.name for case in cases})[:4]}')
            unperformed += [f'{name}: {reason}' for name, reason in sorted(fixed['unperformed'].items())]
            cases = [case for case in cases if case.name in fixed['cases'] or case.name in itself]
        if args.groups:
            cases = [case for case in cases if case.group in set(args.groups.split(','))]
        if args.case:
            cases = [case for case in cases if args.case in case.name]
        if args.repeat:
            if not args.case or not cases:
                raise ValueError('--repeat は、ケースを選ぶ --case と一緒に使う')
            cases = [dataclasses.replace(case, label=f'{case.label} 回{number}') for case in cases for number in range(args.repeat)]
        if args.part:
            index, total = map(int, args.part.split('/'))
            cases = [case for case in cases if case.stop or case.plan or not args.stability][index::total]
        if args.stability:
            count, late, found = stability(cases, root, args.stability, args.grace_stability or args.stability,
                                           max(args.j, 1), args.wide)
            for item in found:
                print(f'{PREFIX}: 不一致: {item}')
            print(f'{PREFIX}: 止め所の揺れ: 旧版を {count} 回・用意が間に合わない回 {late} 回・揺れ {len(found)} 件'
                  f'(時間 {time.monotonic() - started:.1f} 秒)')
            return 3 if not found else 1
        truncated = 0
        if scope == 'full' and (not partial or args.groups == '切れた字'):
            truncated, found = run_truncated(root)
            problems += found
        same = None
        if not (partial or args.write_mac_fixed) or args.groups == MAC_SAME:
            same = run_mac_same(root, max(args.j, 1), args.wide, scope == 'full')
            problems += same[2]
        results, again = run_all(cases, root, max(args.j, 1), args.wide, fixed)
        entries = {name: result.entry or '旧版の結果を取れない' for name, result in results.items()}
        accepted = sum(result.accepted for result in results.values())
        noticed = dict(collections.Counter(result.noticed for result in results.values() if result.noticed))
        if scope == 'full' and not partial:
            if args.write_mac_fixed:
                packed = pack_fixed(entries)
                Path(args.write_mac_fixed).write_text(json.dumps(packed, ensure_ascii=True, indent=1) + '\n', encoding='utf-8')
                print(f'{PREFIX}: Mac の固定期待: {len(packed["cases"])} 件({MAC_SAME} {len(packed["itself"])} 件・流さない {len(packed["unperformed"])} 件)')
                return 3
            problems += check_fixed(entries) + accepted_problems(accepted) + noticed_problems(noticed)
    finally:
        base.make_writable(root)
        shutil.rmtree(root, ignore_errors=True)
    counted = [case for case in cases if case.name not in itself]
    groups = {}
    for case in counted:
        count = groups.setdefault(case.group, [0, 0])
        count[0] += 1
        count[1] += bool(results[case.name].problems)
    for group, (count, failed) in groups.items():
        print(f'{PREFIX}: 群 {group}: {count} 件(不一致 {failed} 件)')
    print(f'{PREFIX}: 290 行の認めた差(ISO-8859 系。C の旧版と比べた): {accepted} 件')
    for kind, count in noticed.items():
        print(f'{PREFIX}: 後始末の道具の知らせの行の認めた差({kind}): {count} 件')
    if truncated:
        print(f'{PREFIX}: 切れた字の置き場(旧版は流さず、Rust だけを固定した期待値と比べた): {truncated} 件')
    if same:
        print(f'{PREFIX}: {MAC_SAME}として認めた形(標準出力と生出力かプローブの出力が同じファイル。合格にも未実施にも数えない。'
              + ('旧版・Rust・固定期待を比べた' if scope == 'full' else '旧版とは比べず、Rust を固定期待と比べた')
              + f'): {same[0]} 件(不一致 {same[1]} 件)')
    if len(counted) != len(cases):
        bad = sum(bool(results[case.name].problems) for case in cases if case.name in itself)
        print(f'{PREFIX}: {MAC_SAME}として認めた形(ログと生出力かプローブの出力が同じファイル。合格にも未実施にも数えない。'
              f'旧版とは比べず、Rust を固定期待と比べた): {len(cases) - len(counted)} 件(不一致 {bad} 件)')
    failures = [(name, result.problems) for name, result in sorted(results.items()) if result.problems]
    for name, found in failures:
        for problem in found[:4]:
            print(f'{PREFIX}: 不一致: {name}: {problem}'.replace('\n', '⏎'))
        if results[name].note:
            print(f'{PREFIX}: 不一致の記録: {name}: {results[name].note}'.replace('\n', '⏎'))
    for problem in problems:
        print(f'{PREFIX}: 不一致: {problem}')
    for item in unperformed:
        print(f'{PREFIX}: 未実施: {item}')
    if args.repeat:
        counts = collections.defaultdict(lambda: [0, 0, 0, 0])
        for name, result in results.items():
            row = counts[name.rpartition(' 回')[0]]
            for index, value in enumerate((1, bool(result.problems), *(result.shown or (0, 0)))):
                row[index] += value
        for name, (count, failed, old, rust) in sorted(counts.items()):
            print(f'{PREFIX}: 繰り返し: {name}: {count} 回・不一致 {failed} 回・rm の知らせの行が出た回数: 旧版 {old}・Rust {rust}')
    late = {name: result.late for name, result in results.items() if result.late}
    print(f'{PREFIX}: 用意が間に合わずにやり直した回: {sum(late.values())} 回{late or ""}')
    for kind, count in sorted(collections.Counter(kind for result in results.values() for kind in result.kinds).items()):
        print(f'{PREFIX}: やり直した理由: {kind}: {count} 回')
    print(f'{PREFIX}: 上限だけを超えて流し直したケース: {again} 件')
    print(f'{PREFIX}: 時間: 全体 {time.monotonic() - started:.1f} 秒')
    print(f'{PREFIX}: 不一致のうち、結果の違いが在るケース: {len(differing(dict(failures)))} 件')
    if partial:
        print(f'{PREFIX}: 部分実行(合格に数えない): {len(counted)} 件・不一致 {len(failures) + len(problems)} 件')
        return 1 if args.repeat and failures else 3
    code, line = base.final_line(len(counted), len(failures) + len(problems), len(unperformed), scope)
    print(line)
    if base.SIMULATE_MAC and code == 0:
        print(f'{PREFIX}: 模擬の合格(Mac の経路の模擬。Mac の実機の確認でもない): {len(counted)} 件(未実施 {len(unperformed)} 件)')
        return base.SIMULATION_EXIT
    return code


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (AssertionError, ValueError, OSError) as error:
        print(f'不合格: {error}')
        sys.exit(1)
