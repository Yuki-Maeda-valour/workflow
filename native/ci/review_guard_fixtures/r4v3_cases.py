"""R4V-3(#592)の場面: `run-checks` と監督の子の入口の群 B〜J。

- 場面を足す・消すときは、`EXPECTED_COUNTS`・`EXPECTED_PART_COUNTS`・`expected/r4v3.json`・`r4v3_lines.json`(条件の一覧)・
  `mutations/r4v3.json`・`tracebacks.json` を直す。
- 起動の後に、両方の版で `observe` を動かし、一時フォルダの置き場に残った物と、品質コマンドが番号を書いたプロセスの残りを比べる。
  残るフォルダとプロセスは、場面ごとに `left`・`alive` で書き、旧版の回で確かめる(`run_checks`)。
- 一時フォルダの名前は、ふつうは固定する(`R4V_CONTRACT_TEMP_NAMES`)。包みを通さない件(`raw`)は乱数のままで、名前を伏せて比べる。
"""
import json
import os
from pathlib import Path
import re
import runpy
import shlex
import shutil
import signal
import subprocess
import sys
import time

import harness
import r4v3_mask
import receipts
import repos
from harness import IS_LINUX, LEGACY, PY, Case, Mismatch, Step, act, apply, changed, point, tree
from r4v1_cases import JSON_TEXTS, changing_setup, forge_manifest, nest, refused, rule
from r4v2_cases import FLOW, HOLD, INDEX, WHOLE, Flow, answer, both, drop, evidence_args, expect, expected_args, move, odd_zone, offset_for, put, record_commit, stage, touch, zone, zone_file
from repos import CHANGES, secret_values

EXPECTED_COUNTS = {'linux': {'B': 50, 'C': 107, 'D': 56, 'E': 142, 'F': 104, 'G': 90, 'H': 24, 'I': 124, 'J': 3},
                   'mac': {'B': 28, 'C': 107, 'D': 56, 'E': 142, 'F': 103, 'G': 89, 'H': 24, 'I': 111, 'J': 3}}
# Mac の CI の 2 つのジョブの分け方(r4v1_cases.py の PARTS と同じ形)。
PARTS = {'B': 'both', 'C': 'thin', 'D': 'universal', 'E': 'thin', 'F': 'universal', 'G': 'universal', 'H': 'universal', 'I': 'universal', 'J': 'both'}
PART_OVERRIDES = {}
EXPECTED_PART_COUNTS = {'linux': {'thin': 302, 'universal': 451}, 'mac': {'thin': 280, 'universal': 414}}
# Mac だけの期待を持つ件。認めた差(旧版より少なく伏せる)の印 `Step.encoding_line` も、この件だけが持つ。
MAC_ONLY = {'C-child-state'}
FOLDER = Path(__file__).resolve().parent
CHECK_PROCESS = LEGACY.with_name('check-process.py')
MONITOR = '--review-guard-check-process'
CASES = []

NAMES = ('clean_01', 'check_01')
PREFIXES = {'clean': 'review-guard-clean-', 'checks': 'review-guard-checks-'}
BOTH = ('clean', 'checks')
MARK = 'r4v3-mark'  # 番号を書くプロセスの起動の列に入れる印。番号が使い回されても、別のプロセスを数えない
LINUX_ONLY = {
    'sigchld': 'Mac の旧版は、SIGCHLD を無視していても子の失敗を見落とさないので、この差が無い',
    'record': 'Mac の監督の方式には、回収の記録のファイルが無い',
    'subreaper': 'Linux だけの監督の方式を直接呼ぶ',
    'full': '/dev/full が無い',
}


def add(name, group, *steps, setup=None, **kw):
    """`TZ` は、準備で 1 回だけ計算する(`attest` の日付が、版ごとの回でずれないように)。"""
    def prepare(w):
        w.offset = offset_for(12 * 60)
        w.tz = zone(w.offset)
        (setup or (lambda w: None))(w)
    CASES.append(Case(name, group, list(steps), setup=prepare, **{'template': 'mini-sealed', **kw}))


# ---------------------------------------------------------------- 起動の後に調べる物

def left_name(name):
    """固定した名前はそのまま、乱数の名前は、形を確かめて伏せる。"""
    for prefix in PREFIXES.values():
        rest = name[len(prefix):]
        if name.startswith(prefix) and rest not in NAMES and re.fullmatch('[a-z0-9_]{8}', rest):
            return prefix + '<8>'
    return name


def repository_state(w, folder):
    """残ったコピーの `.git` の、時刻で変わらない値。"""
    if not (folder / '.git').exists():
        return None
    values = {}
    for args in (('ls-files', '-s', '-z'), ('ls-tree', '-r', '-z', 'HEAD'), ('log', '--format=%s|%an|%ae|%cn|%ce|%P')):
        done = subprocess.run(['git', *args], cwd=folder, env={**w.slot.git_env(), 'GIT_CEILING_DIRECTORIES': str(folder.parent)}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        values[args[0]] = (done.returncode, done.stdout)
    return values


def recovery_shape(raw):
    """毎回変わる照合用の値(64 桁の 16 進)だけを伏せる。"""
    return re.sub(rb'("nonce": ")[0-9a-f]{64}"', rb'\1<hex64>"', raw)


def content(w, path):
    items = {name: value for name, value in tree(path).items() if not (name == b'.git' or name.startswith(b'.git/'))}
    items = {name: (kind, mode, recovery_shape(data) if name.endswith(b'/recovery.json') and isinstance(data, bytes) else data) for name, (kind, mode, data) in items.items()}
    return {'files': items, 'git': repository_state(w, path) if path.is_dir() else None}


def pids(w):
    return w.slot.aux / 'pids'


def alive(w):
    """品質コマンドが番号を書いたプロセスのうち、まだ動いている物の名前。信号は送らない。"""
    out = []
    for line in pids(w).read_text().splitlines() if pids(w).exists() else ():
        label, number = line.split()
        shown = subprocess.run(['ps', '-ww', '-o', 'stat=', '-o', 'command=', '-p', number], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout.strip()
        if shown and not shown.startswith(b'Z') and MARK.encode() in shown:
            out.append(label)
    return sorted(out)


def products(w):
    """受領書と、残した出力の全部のファイル。"""
    return sorted(path for path in w.root.iterdir() if path.name.startswith(('checks', 'later')) and path.is_file() and not path.is_symlink())


def observe(brief=False, secrets=None, more=None):
    """`Step.after`。`brief` は、残ったフォルダの中身を見ない。`secrets` の値が、受領書と残した出力に無いことも確かめる。"""
    def after(w):
        folder = w.slot.aux / 'tmp'
        names = sorted(os.listdir(folder)) if folder.is_dir() else []
        out = {'left': [left_name(name) for name in names], 'alive': alive(w)}
        if not brief:
            out['content'] = {left_name(name): content(w, folder / name) for name in names}
        for secret in secrets(w) if secrets else ():
            for path in products(w):
                if secret in path.read_bytes():
                    raise Mismatch(f'伏せる値が {path.name} に出た')
        if more is not None:
            out['more'] = more(w)
        return out
    return after


ELSEWHERE = 'elsewhere'  # `receipt` の値: 受領書を `checks.json` でない所へ書く


def left_of(names):
    return [PREFIXES[name] for name in sorted(names, key=lambda name: PREFIXES[name])]


def settled(left, alive_names, intact, receipt, inspect):
    """旧版の回で、残った物・受領書の有無・受領書の終了値・元の作業ツリーと index が、場面の狙いどおりかを確かめる。"""
    def check(w, result):
        found = [next((prefix for prefix in PREFIXES.values() if name.startswith(prefix)), name) for name in result.after['left']]
        if found != left_of(left):
            raise Mismatch(f'残ったフォルダが違う: {result.after["left"]}・期待 {left}(終了 {result.code}・{result.err!r:.500})')
        if result.after['alive'] != sorted(alive_names):
            raise Mismatch(f'残ったプロセスが違う: {result.after["alive"]}・期待 {alive_names}')
        before = tree(w.slot.pristine)
        said = b'CHECKS_SHA256=' in result.out
        wrote = b'checks.json' in changed_names(before, result.tree)
        done = result.code in (0, 1) and harness.HEADER not in result.err
        if receipt == ELSEWHERE:
            if wrote or not said or not done:
                raise Mismatch(f'受領書を別の所へ書いていない: 終了 {result.code}・{result.err!r:.500}')
        elif receipt is not None and (wrote != receipt or said and not receipt) or receipt is None and (wrote, said) != (done, done):
            raise Mismatch(f'受領書の有無が違う: 終了 {result.code}・受領書 {wrote}・成功の行 {said}・{result.err!r:.500}')
        if wrote and done:
            results = json.loads(result.tree[b'checks.json'][2])['results']
            if (result.code == 0) != all(item['exit_code'] == 0 for item in results) or any((item['exit_code'] is None) != (item.get('error') == 'timeout') for item in results):
                raise Mismatch(f'受領書の終了値と、本体の終了値が合わない: {result.code}・{results!r:.500}')
        moved = [name for name in changed_names(before, result.tree) if name == b'repo' or name.startswith(b'repo/')]
        if intact and moved:
            raise Mismatch(f'元の作業ツリーか index が変わった: {moved[:5]}')
        if inspect is not None:
            inspect(w, result)
    return check


def changed_names(before, after):
    return {os.fsencode(name) for name in changed(before, after)}


# ---------------------------------------------------------------- 計画と起動

def sh(text):
    return ['sh', '-c', text]


def python(text):
    return [PY, '-I', '-S', '-c', text + f'\n# {MARK}\n']


def plan(*commands, name='plan.json'):
    """計画を置く。要素は、argv・`{'name', 'argv'}` の辞書・作業場所からどちらかを作る関数。"""
    def setup(w):
        made = []
        for index, item in enumerate(commands):
            item = item(w) if callable(item) else item
            made.append(item if isinstance(item, dict) else {'name': f'command {index}', 'argv': item})
        w.write(name, json.dumps({'commands': made}))
    return setup


OK = sh('exit 0')
FAIL = sh('echo out; echo err >&2; exit 3')
SLOW = sh('echo begun; sleep 6')
GOOD = plan(OK, sh('echo out; echo err >&2'))


def later_mark(w):
    """流れてはいけないコマンド。流れると、作業場所に印が残る。"""
    return sh('echo ran > ' + shlex.quote(str(w.stage / 'later-command')))


def temporary(w, which, *more):
    return str(w.slot.aux.joinpath('tmp', PREFIXES[which] + NAMES[BOTH.index(which)], *more))


def run_checks(*more, flow=None, proof=False, moved=None, mode=None, sha=None, plan_name='plan.json', plan_sha=None, out='checks.json', timeout='20', left=(), alive=(), intact=True, receipt=None,
               brief=False, secrets=None, look=None, names=NAMES, inspect=None, raw=False, **kw):
    """`run-checks` の 1 回の起動。`left`・`alive` は、旧版の後に残るはずの物。"""
    def args(w):
        built = list(flow.later_args(w)) if flow else []
        built += evidence_args(w) if proof else []
        built += expected_args(moved)(w) if moved else []
        built += ['--mode', mode] if mode else []
        path = w.root / plan_name
        built += ['--checks-file', str(path), '--expect-checks-sha256', w.sha(path) if plan_sha is None else plan_sha(w) if callable(plan_sha) else plan_sha]
        built += ['--timeout', timeout] if timeout else []
        built += ['--out', out(w) if callable(out) else str(w.root / out)]
        for item in more:
            item = item(w) if callable(item) else item
            built += list(item) if isinstance(item, (list, tuple)) else [item]
        return w.later('run-checks', *built, sha=sha(w) if sha else None)
    if not raw and names is not None:
        kw['contract'] = {'TEMP_NAMES': json.dumps(names), **(kw.get('contract') or {})}
    if raw or names is None:
        kw.setdefault('calls', False)  # `git` の引数に、乱数の名前が入る
    return Step(args, raw=raw, after=observe(brief, secrets, look), inspect=settled(left, alive, intact, receipt, inspect), **kw)


def rust_only(left=(), alive=(), names=NAMES, more=None, **fields):
    """`differ` の件の、Rust の固定の期待(残った物は、名前だけを照らす)。"""
    shown = [PREFIXES[name] + (names[BOTH.index(name)] if names else '<8>') for name in sorted(left, key=lambda name: PREFIXES[name])]
    return {'exit': 2, 'out': b'', 'made': [], **fields, 'after': {'left': shown, 'alive': sorted(alive), **({} if more is None else {'more': more})}}


def places(aux=rb'/[^\n;]*'):
    """残したコピーの場所の文(正規表現)。"""
    return b'; ' + '検証用コピーを保持'.encode() + b': ' + aux + b'/tmp/review-guard-clean-clean_01; ' + '診断'.encode() + b': ' + aux + b'/tmp/review-guard-checks-check_01\n'


def inject(*items):
    """地点の指定: (地点, 段, 回, 動作を作る関数)か、対象も付けた 5 つ。"""
    def at(w):
        out = []
        for site, phase, n, actions, *subject in items:
            made = actions(w) if callable(actions) else actions if isinstance(actions, list) else [actions]
            out.append(point(site, phase, n, *made, **({'subject': subject[0](w)} if subject else {})))
        return out
    return at


SIGINT, SIGTERM = [act('sigint')], [act('sigterm')]


def custom(name, edit, build=repos.build_mini, first=None):
    """自分の構成の、`seal` まで済ませた木を置く準備。作業場所ごとに 1 回だけ作る。"""
    def base(w):
        build(w)
        if first is not None:
            first(w)
        w.legacy(*w.start())

    def sealed(w):
        edit(w)
        w.legacy(*w.take())
        w.legacy(*w.seal())

    def setup(w):
        w.slot.templates.setdefault(f'r4v3-{name}-started', (None, base))
        w.slot.templates.setdefault(f'r4v3-{name}-sealed', (f'r4v3-{name}-started', sealed))
        w.slot.load(f'r4v3-{name}-sealed')
    return setup


# ---------------------------------------------------------------- 群 B(事前検査・監督の子の入口・道具の無い配置・SIGCHLD)

IGNORING = {'launch': {'sigchld': 'ignore'}, 'sigchld': {'old': {'git': 'ignore', 'grep': 'ignore'}, 'new': {'git': 'default', 'grep': 'default'}}}


def usual_state(w):
    """受領書と残した出力・番号を書いた子の名前・まだ動いている子の名前。"""
    wrote = sorted(line.split()[0] for line in pids(w).read_text().splitlines()) if pids(w).exists() else []
    return {path.name: path.read_bytes() for path in products(w)}, wrote, alive(w)


def usual_result(expect, *commands, timeout='2', children=()):
    """計画を置き、ふつうの起動の旧版の結果を控えておく準備。`children` は、番号を書くはずの子の名前。"""
    def setup(w):
        pids(w).unlink(missing_ok=True)  # 前の場面の番号
        plan(*commands)(w)
        w.legacy(*run_checks(timeout=timeout).args(w), expect=expect)
        w.usual = usual_state(w)
        if w.usual[1] != sorted(children):
            raise Mismatch(f'ふつうの起動で、子が番号を書いていない: {w.usual[1]}・期待 {children}')
        for path in products(w):
            path.unlink()
    return setup


def like_usual(w):
    """受領書と残した出力の全バイト・番号を書いた子・残る子が、ふつうの起動の旧版と同じか。"""
    return usual_state(w) == w.usual


RECOVERY_FAILED = '品質プロセスの回収を確認できない'


def direct_run(w, args, env=None):
    """監督の子の入口を、その版の道具で直接起動する。旧版の側は旧 `check-process.py`、Rust の側は印を付けた実行ファイル。

    共通の包みと比較器は、旧 `check-process.py` の終了 97 を差し込みの失敗と区別できないので、通さない。"""
    side, fixture = w.launched
    if side == 'old':
        # 旧 `review-guard.py` へ同じ引数を渡すと、引数の誤りで止まる(監督として動くのは Rust だけ)。
        refused_by_old = direct_process(w, [PY, '-B', str(LEGACY), MONITOR, *args], {})
        ended = (0, b'usage: review-guard.py ') if '-h' in args else (2, b'usage: review-guard.py ')  # `-h` だけは、ヘルプで終わる
        if (refused_by_old[0], (refused_by_old[1] + refused_by_old[2])[:len(ended[1])]) != ended or refused_by_old[3]:
            raise Mismatch(f'旧 review-guard.py が、引数の誤りで止まらない: {refused_by_old!r:.500}')
    return direct_process(w, [PY, '-B', str(CHECK_PROCESS), *args] if side == 'old' else [str(fixture), MONITOR, *args], env or {})


def direct_process(w, argv, env):
    for path in (argv[2] if argv[0] == PY else argv[0],):
        if not Path(path).is_file():
            raise Mismatch(f'直接起動する道具が無い: {path}')
    env = {'PATH': harness.tool_path(), 'HOME': str(w.home), 'LC_ALL': 'C.UTF-8', 'TMPDIR': str(w.slot.aux / 'tmp'), 'COLUMNS': '80', **env}
    before = tree(w.root)
    done = subprocess.run(argv, cwd=w.root, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    return done.returncode, done.stdout, done.stderr, changed(before, tree(w.root))


def monitor(code, last, *args, traceback=None, **kw):
    """監督の子の入口を直接呼ぶ件。起動の欄は引数の表示だけで、直接の起動の結果を `after` の値として全部比べる。

    `code` と `last` は、終了値と標準エラーの最後の行の固定の値。`traceback` は、呼出履歴を出す件の、狙いの関数。"""
    def directly(w):
        exit_code, out, err, made = direct_run(w, [arg(w) if callable(arg) else arg for arg in args])
        if b'r4v_inject:' in err:
            raise Mismatch(f'直接の起動で、差し込みが失敗した: {err!r:.400}')
        if (harness.HEADER in err) != (traceback is not None):
            raise Mismatch(f'直接の起動の呼出履歴の有無が違う: {err!r:.600}')
        if traceback is not None:
            # R4Q の部品は、途中の行も旧版と同じ形で出す。比べるのは、見出しと最後の行(途中の行には旧版の置き場のパスが入る)。
            if f', in {traceback}\n'.encode() not in err:
                raise Mismatch(f'呼出履歴に、狙いの関数 {traceback} が無い: {err!r:.600}')
            err = harness.strip_traceback(err)
        shown = (err.decode('utf-8', 'backslashreplace').splitlines() or [''])[-1]
        if (exit_code, shown) != (code, last):
            raise Mismatch(f'直接の起動の結果が、固定の値と違う: 終了 {exit_code}・最後の行 {shown!r}・期待 {code}・{last!r}')
        return {'direct': {'exit': exit_code, 'out': out, 'err': err, 'made': made}, **observe()(w)}
    return Step(['--help'], raw=True, env={'COLUMNS': '80'}, after=directly, calls=False, **kw)


def result_path(w):
    return str(w.root / 'result.json')


LINUX_MONITOR = ('--linux', '--result', result_path, '--nonce', 'nonce-1', '--timeout', '5', '--grace', '0.2')


def changed_option(name, value):
    args = list(LINUX_MONITOR)
    args[args.index(name) + 1] = value
    return args


def broken_zone_monitor():
    """壊れた時刻帯で、監督の子の入口を直接呼ぶ。包みは壊れた時刻帯では自分の `import` で止まるので、旧版の側は、ここで旧
    `check-process.py` を同じ引数と環境で直接起動し、固定の値と照らす。Rust も同じ値と照らす。"""
    text = harness.HEADER + b'\nRuntimeError: invalid GMT offset\n'
    built = [*LINUX_MONITOR, '--', 'sh', '-c', 'echo ran > ran']
    args = lambda w: [arg(w) if callable(arg) else arg for arg in built]

    def directly(w, result):
        code, out, err, made = direct_process(w, [PY, '-B', str(CHECK_PROCESS), *args(w)], {'TZ': str(w.root / 'zone')})
        made += os.listdir(w.slot.aux / 'tmp')
        if (code, out, harness.strip_traceback(err), made) != (1, b'', text, []) or b'import time' not in err:
            raise Mismatch(f'旧 check-process.py の結果が、固定の値と違う: 終了 {code}・{out!r}・{err!r:.600}・{made}')
    add('B-monitor-broken-zone', 'B', Step(lambda w: [MONITOR, *args(w)], raw=True, traceback='<module>', check='differ', calls=False, env=lambda w: {'TZ': str(w.root / 'zone')}, after=observe(brief=True),
                                          inspect=directly, rust=rust_only(exit=1, err=re.escape(text))),
        setup=lambda w: w.write('zone', zone_file(176400, b'FAR')) and None)


def group_b():
    b = lambda name, *steps, setup=GOOD, **kw: add('B-' + name, 'B', *steps, setup=setup, **kw)
    # 事前検査の拒否は、本体が何かを読むより先に止める(git と grep を 1 回も起動しない)。
    b('precheck-first-run-checks', run_checks(stub='echo no >&2\nexit 5\n'))
    b('precheck-refused-run-checks', run_checks(), setup=both(GOOD, refused))
    for layout in ('no-bash', 'no-script'):
        # `sh` も無い PATH になるので、品質コマンドは絶対パスで書く。
        absolute = plan(['/bin/sh', '-c', 'exit 0'], ['/bin/sh', '-c', 'echo out; exit 0'])
        b(f'layout-{layout}-run-checks', run_checks(check='layout', layout=layout, reference=0, inspect=None), setup=absolute)
        b(f'layout-{layout}-run-checks-refused', run_checks(check='layout', layout=layout, reference=2), setup=both(absolute, refused))

    # 隣の `check-process.py`・`loop-supervisor.py` が無い配置。旧版は止まり、Rust は動く(2026-11-11 23:19 の決定)。
    def only_check_process(w):
        (w.slot.aux / 'alone').mkdir()
        shutil.copyfile(CHECK_PROCESS, w.slot.aux / 'alone/check-process.py')
    works = rust_only(exit=0, out=rb'CHECKS_SHA256=[0-9a-f]{64}\n', err=b'', made=['checks.json'], more=True)
    b('layout-no-check-process', run_checks(contract={'CHECK_PROCESS_FOLDER': lambda w: w.slot.aux / 'none'}, check='differ', brief=True, look=like_usual, rust=works, timeout='2'), setup=usual_result(0, OK, FAIL[:2] + ['echo out']))
    b('layout-no-loop-supervisor', run_checks(contract={'CHECK_PROCESS_FOLDER': lambda w: w.slot.aux / 'alone'}, before=only_check_process, check='differ', brief=True, look=like_usual, rust=works, left=BOTH, timeout='2'),
      setup=usual_result(0, OK, FAIL[:2] + ['echo out']), linux_only=LINUX_ONLY['subreaper'])

    # SIGCHLD を無視した起動。`git` の失敗を、旧版は見落として進み、Rust は止まる(2026-12-27 の決定)。
    failing = lambda text: ['\t'.join(('git', '1', text, 'exec-exit', '3'))]
    b('sigchld-git-fails-run-checks', run_checks(**{**IGNORING, 'rules': failing('rev-parse HEAD'), 'timeout': '2'}, check='differ', brief=True, left=BOTH, rust=rust_only(err='ERROR: git rev-parse HEAD が失敗\n'.encode())),
      linux_only=LINUX_ONLY['sigchld'])
    b('sigchld-copy-git-fails', run_checks(**{**IGNORING, 'rules': failing('commit -qm'), 'timeout': '2'}, check='differ', brief=True, left=BOTH,
                                           rust=rust_only(err=rb"ERROR: Command '\['git', '-C', '[^\n]*'commit', '-qm', 'reviewed tree'\]' returned non-zero exit status 3\.\n")), linux_only=LINUX_ONLY['sigchld'])
    # 品質コマンドを起動できた件では、旧版は必ず回収の失敗で止まり、Rust は本当の終了値を書く(2026-12-28 に管理担当が認めた)。
    said = rb'CHECKS_SHA256=[0-9a-f]{64}\n'
    kept = lambda index: ''.join(f'品質コマンドの出力を残した: "command {index}" {stream} "' + r'[^\n"]*' + rf'/checks\.json\.{index}\.{stream}"' + '\n' for stream in ('stdout', 'stderr')).encode()
    files = ['checks.json', 'checks.json.0.stderr', 'checks.json.0.stdout']
    for name, command, code, err, made in (('success', 'echo out; exit 0', 0, b'', ['checks.json']), ('failure', 'echo out; echo err >&2; exit 3', 1, kept(0), files), ('timeout', 'echo begun; sleep 6', 1, kept(0), files)):
        # どのコマンドも、子を 1 つ残して終わろうとする。
        b(f'sigchld-command-{name}', run_checks(**IGNORING, timeout='2', check='differ', brief=True, look=like_usual, left=BOTH, rust=rust_only(exit=code, out=said, err=err, made=made, more=True)), setup=usual_result(code, leaving('child', tail=command), children=('child',)),
          linux_only=LINUX_ONLY['sigchld'])
    b('sigchld-command-not-started', run_checks(**IGNORING, timeout='2'), setup=plan(['/nowhere/none']))

    # 監督の子の入口。旧 `check-process.py` を直接呼んだ結果と、全部が同じ。
    m = lambda name, code, last, *args, linux=True, setup=None, **kw: add('B-monitor-' + name, 'B', monitor(code, last, *args, **kw), template='mini', setup=setup, **({'linux_only': LINUX_ONLY['subreaper']} if linux else {}))
    ran, error = ('--', 'sh', '-c', 'echo ran > ran'), 'check-process.py: error: '
    m('no-arguments', 2, error + 'the following arguments are required: --nonce', linux=False)
    m('help', 0, '', '-h', linux=False)
    m('unknown', 2, error + 'unrecognized arguments: --other', '--nonce', 'n', '--other', linux=False)
    m('no-command', 97, RECOVERY_FAILED, '--nonce', 'n', linux=False)
    m('no-command-after-separator', 97, RECOVERY_FAILED, '--nonce', 'n', '--', linux=False)
    m('bad-number', 2, error + "argument --timeout: invalid float value: 'x'", '--nonce', 'n', '--timeout', 'x', linux=False)
    m('anchor-bad-descriptor', 97, RECOVERY_FAILED, '--nonce', 'n', '--anchor-fd', '99', *ran, linux=False)
    m('linux-success', 0, 'err', *LINUX_MONITOR, '--', 'sh', '-c', 'echo ran > ran; echo out; echo err >&2')
    m('linux-failure', 0, '', *LINUX_MONITOR, 'sh', '-c', 'exit 3')
    m('linux-signal', 0, '', *LINUX_MONITOR, '--', 'sh', '-c', 'kill -KILL $$')
    m('linux-timeout', 0, '', *changed_option('--timeout', '0.3'), '--', 'sleep', '6')
    m('linux-not-started', 0, '', *LINUX_MONITOR, '--', '/nowhere/none')
    m('linux-no-result', 1, 'TypeError: open: path should be string, bytes or os.PathLike, not NoneType', '--linux', '--nonce', 'n', '--timeout', '5', '--grace', '0.2', *ran, traceback='linux_worker')
    m('linux-no-timeout', 97, RECOVERY_FAILED, '--linux', '--result', result_path, '--nonce', 'n', '--grace', '0.2', *ran)
    m('linux-result-folder-missing', 97, RECOVERY_FAILED, *changed_option('--result', lambda w: str(w.root / 'none/result.json')), *ran)
    for name, value in (('zero', '0'), ('negative', '-1'), ('nan', 'nan'), ('infinite', 'inf')):
        m(f'linux-timeout-{name}', 97, RECOVERY_FAILED, *changed_option('--timeout', value), *ran)
    m('linux-grace-negative', 97, RECOVERY_FAILED, *changed_option('--grace', '-1'), *ran)
    m('linux-result-exists', 97, RECOVERY_FAILED, *LINUX_MONITOR, *ran, setup=lambda w: w.write('result.json', 'mine\n') and None)
    m('linux-result-link', 97, RECOVERY_FAILED, *LINUX_MONITOR, *ran, setup=lambda w: os.symlink('elsewhere', w.root / 'result.json'))
    # 旧 `review-guard.py` は、どの形も引数の誤りで止まる。先頭の完全な一致のときだけ、Rust は監督の子として動く。
    usage = lambda *args, **kw: Step(lambda w: [arg(w) if callable(arg) else arg for arg in args], raw=True, env={'COLUMNS': '80'}, calls=False, after=observe(brief=True), **kw)
    v = lambda name, *args, **kw: add('B-monitor-argument-' + name, 'B', usage(*args, **kw), template='mini')
    v('only', MONITOR, check='differ', rust=rust_only(err=re.escape(b'usage: check-process.py [-h] [--anchor-fd ANCHOR_FD] [--linux]\n                        [--result RESULT] [--timeout TIMEOUT] [--grace GRACE]\n'
                                                                   b'                        --nonce NONCE\n                        ...\n'
                                                                   b'check-process.py: error: the following arguments are required: --nonce\n')))
    command = ('--linux', '--result', result_path, '--nonce', 'n', '--timeout', '5', '--grace', '0.2', '--', 'sh', '-c', 'echo ran > ran')
    for name, args in {'second': ('run-checks', MONITOR), 'after-separator': ('--', MONITOR), 'suffix': (MONITOR + 'x',), 'prefix': ('x' + MONITOR,), 'space': (MONITOR + ' ',), 'equals': (MONITOR + '=1',), 'short': (MONITOR[:-1],),
                       'one-dash': (MONITOR[1:],), 'first-word': ('--review-guard',), 'upper': (MONITOR.upper(),)}.items():
        v(name, *args, *command)
    add('B-monitor-argument-with-command', 'B', usage(MONITOR, *command, check='differ', rust=rust_only(exit=0, err=b'', made=['ran', 'result.json'])), template='mini', linux_only=LINUX_ONLY['subreaper'])
    v('last', 'run-checks', *command[:-4], MONITOR)
    broken_zone_monitor()



# ---------------------------------------------------------------- 群 C(正常な流れ・写す物の種類・段階と遷移・値を伏せる処理)

def edit_kinds(w):
    """写す物の種類。"""
    w.write('repo/source.txt', 'changed\n')
    w.write('repo/empty', b'')
    w.write('repo/tool.sh', '#!/bin/sh\necho tool\n', 0o755)
    w.write('repo/private', 'owner only\n', 0o600)
    w.write('repo/deep/er/日本 語.txt', 'deep\n')
    w.write('repo/line\nbreak', 'name\n')
    w.write('repo/binary', bytes(range(256)))
    os.symlink('../../source.txt', w.repo / 'deep/er/up')
    os.symlink('deep/er', w.repo / 'to-folder')
    os.symlink('not-there', w.repo / 'dangling')
    (w.repo / 'second.txt').unlink()


def odd_names(w):
    w.write('repo/source.txt', 'changed\n')
    (w.repo / os.fsdecode(b'name\xff\xfe')).write_bytes(b'odd\n')
    os.symlink(os.fsdecode(b'name\xff\xfe'), w.repo / 'to-odd')
    (w.repo / os.fsdecode(b'folder\xff')).mkdir()
    (w.repo / os.fsdecode(b'folder\xff') / 'inside').write_bytes(b'inside\n')


# コピーの中身と、コピーの Git の状態を出して、わざと失敗する(出力が残り、両方の版で全バイトを比べる)。
SHOW = sh('find . -path ./.git -prune -o -print | LC_ALL=C sort; find . -path ./.git -prune -o -type f -exec cat {} +; git ls-files -s; git status --short; git log --format="%s %an %ae"; git config user.name; exit 1')
STATE = sh('env | LC_ALL=C grep -v -e "^R4V_WRAP" -e "^R4V_PROBE" -e "^PPID" | LC_ALL=C sort; pwd; umask; cat; for n in 3 4 5 6 7 8 9; do if ( : >&$n ) 2>/dev/null; then echo open $n; fi; done; exit 1')


def secret_leak(w):
    return secret_values(w)


def one_line_each(number):
    """「出力を残した」の知らせが、残した出力ごとに 1 行のまま。"""
    def inspect(w, result):
        lines = result.err.split(b'\n')
        if len(lines) != number + 1 or lines[-1] or not all(line.startswith('品質コマンドの出力を残した: "'.encode()) and line.isascii() is False for line in lines[:-1]):
            raise Mismatch(f'知らせの行が {number} 行でない: {result.err!r:.600}')
    return inspect


def masked_encoding(w, result):
    lines = [line for line in result.tree[b'checks.json.0.stdout'][2].split(b'\n') if harness.ENCODING_NAME in line]
    if lines != [harness.ENCODING_MASKED]:
        raise Mismatch(f'渡した変数の値が伏せられていない: {lines!r:.400}')


def group_c():
    c = lambda name, *steps, setup=GOOD, **kw: add('C-' + name, 'C', *steps, setup=setup, **kw)
    c('success-random-names', run_checks(names=None))
    c('success', run_checks())
    c('failed', run_checks(), setup=plan(OK, FAIL, sh('echo later'), sh('echo more; exit 255')))
    c('failed-random-names', run_checks(names=None), setup=plan(OK, FAIL, sh('echo later')))
    c('failed-by-signal', run_checks(), setup=plan(sh('echo out; kill -KILL $$'), sh('kill -TERM $$')))
    c('timeout', run_checks(timeout='2'), setup=lambda w: plan(OK, SLOW, later_mark)(w))
    c('timeout-after-failure', run_checks(timeout='2'), setup=lambda w: plan(FAIL, SLOW, later_mark)(w))
    c('timeout-default', run_checks(timeout=None))
    c('not-started', run_checks(), setup=plan(['/nowhere/none'], OK, ['no-such-command-here'], ['./source.txt'], ['.']))
    c('no-output-failed', run_checks(), setup=plan(sh('exit 1')))
    # Mac では、部品が旧 Python 自身の環境に `__CF_USER_TEXT_ENCODING` を足す。旧版はその値を伏せ、Rust は伏せない(認めた差)。
    c('child-state', run_checks(env={'GIT_SAMPLE': 'removed from the commands', 'R4V_SAMPLE': '日本 値'}), setup=plan(STATE), mac={'step': {'encoding_line': 'checks.json.0.stdout'}})
    # 起動した人の環境に初めからあれば、両版とも伏せる。
    c('child-state-given-encoding', run_checks(env={harness.ENCODING_NAME.decode(): f'0x{os.getuid():X}:0x0:0x0'}, inspect=masked_encoding), setup=plan(STATE))
    # 裏の手入れは起こさない。コピーを消すのと重なり、消した後に書き足されることがあるため(#600 と同じ指定)。
    c('writes-in-the-copy', run_checks(), setup=plan(sh('echo new > new.txt; rm source.txt; echo x > .git/x; git rm -q --cached source.txt; git -c maintenance.auto=false -c gc.auto=0 -c maintenance.autoDetach=false -c user.name=a -c user.email=b commit -qm second'), SHOW))
    c('name-lines', run_checks(inspect=one_line_each(2)), setup=plan({'name': '名前\n2 行目\u2028\r"\\', 'argv': FAIL}))
    c('out-name-lines', run_checks(out='checks 出力\n2.json', receipt=ELSEWHERE, inspect=one_line_each(2)), setup=plan(FAIL))
    c('many-commands', run_checks(), setup=plan(*[sh(f'echo {n}; exit {n % 2}') for n in range(12)]))
    c('extra-keys', run_checks(), setup=plan({'name': 'x', 'argv': OK, 'timeout': 1, 'shell': True}))
    c('empty-argument', run_checks(), setup=plan(['sh', '-c', 'echo "$#:$1:$2"; exit 1', 'x', '', ' a\nb ']))
    c('kinds', run_checks(), setup=both(custom('kinds', edit_kinds, first=lambda w: (w.write('repo/second.txt', 'second\n'), w.git('add', '-A'), w.git('commit', '-q', '-m', 'second'))[2] and None), plan(SHOW)))
    c('kinds-kept', run_checks(left=BOTH), setup=both(custom('kinds', edit_kinds, first=lambda w: (w.write('repo/second.txt', 'second\n'), w.git('add', '-A'), w.git('commit', '-q', '-m', 'second'))[2] and None),
                                                     plan(sh('kill -KILL $PPID'))))
    c('copy-odd-names', run_checks(), setup=both(custom('odd', odd_names), plan(SHOW)), odd_names=True)
    c('copy-full', run_checks(), template='full-sealed', setup=plan(SHOW), hidden=secret_leak)
    c('full-kept', run_checks(left=BOTH, secrets=secret_leak), template='full-sealed', setup=plan(sh('kill -KILL $PPID')), hidden=secret_leak)
    c('review-input-given', run_checks('--review-input', lambda w: str(w.review)))
    # 段階・遷移・外部の本文。
    for name, flow in {'flow': FLOW, 'doc': Flow('flow', 'doc'), 'hold': Flow('flow', 'hold'), 'external': Flow('external'), 'external-doc': Flow('external', 'doc'), 'external-hold': Flow('external', 'hold'),
                       'separate': Flow('separate'), 'separate-doc': Flow('separate', 'doc')}.items():
        c(f'body-{name}', run_checks(flow=flow), setup=both(flow.at('sealed'), plan(OK, SHOW)))
    for name, flow in {'flow': FLOW, 'doc': Flow('flow', 'doc'), 'hold': Flow('flow', 'hold'), 'external': Flow('external'), 'separate': Flow('separate')}.items():
        for mode, level in (('stage', 'staged'), ('commit', 'committed')):
            c(f'mode-{mode}-{name}', run_checks(flow=flow, proof=True, mode=mode), setup=both(flow.at(level), GOOD))
    for name, flow in {'external': Flow('external', move='complete'), 'external-hold': Flow('external', 'hold', 'pending'), 'separate': Flow('separate', move='complete'), 'separate-hold': Flow('separate', 'hold', 'pending')}.items():
        for mode, level in ((None, 'moved'), ('stage', 'staged'), ('commit', 'committed')):
            c(f'transition-{mode or "pre-stage"}-{name}', run_checks(flow=flow, proof=True, mode=mode, moved=flow.move), setup=both(flow.at(level), plan(OK, FAIL)))
    # 本文がリポジトリの中にあると、記録の遷移前のパスを写そうとして、必ず止まる。
    for name, flow in {'flow': Flow('flow', move='complete'), 'flow-hold': Flow('flow', 'hold', 'pending'), 'mini': Flow('mini', move='complete')}.items():
        for mode, level in ((None, 'moved'), ('stage', 'staged'), ('commit', 'committed')):
            c(f'transition-inside-{mode or "pre-stage"}-{name}', run_checks(flow=flow, proof=True, mode=mode, moved=flow.move), setup=both(flow.at(level), GOOD))
    group_c_mask()


def show(text, code=1):
    """Python で、変数の値から出力を作る(計画に、伏せる値を書かない)。`v` は変数の生の値、`o`・`e` は標準出力と標準エラー。"""
    return python('import os, sys\nv = os.environb\no, e = sys.stdout.buffer.write, sys.stderr.buffer.write\n' + text + f'\nsys.stdout.flush(); sys.stderr.flush(); os._exit({code})')


MIB = 1 << 20


def group_c_mask():
    def m(name, env, *commands, secrets=None, setup=None, **kw):
        """`secrets` は、どこにも出てはいけない値。無ければ、渡した変数の値の全部。"""
        raw = {os.fsencode(key): value if isinstance(value, bytes) else os.fsencode(value) for key, value in env.items()}
        values = list(raw.values()) if secrets is None else [os.fsencode(value) for value in secrets]
        hidden = lambda w: values
        add('C-mask-' + name, 'C', run_checks(env={os.fsdecode(key): os.fsdecode(value) for key, value in raw.items()}, secrets=hidden, **kw), setup=both(setup, plan(*commands)), hidden=hidden)
    every = lambda *names: show('\n'.join(f'o(b"[" + v[{os.fsencode(name)!r}] + b"]\\n"); e(v[{os.fsencode(name)!r}] + b" tail\\n")' for name in names))
    m('plain', {'S_ONE': 'made-up-value-1'}, every('S_ONE'))
    m('overlapping', {'S_A': 'abcdefghij', 'S_B': 'efghijklmn', 'S_C': 'ijklmnopqr'}, show('o(b"x " + v[b"S_A"] + v[b"S_B"][6:] + v[b"S_C"][6:] + b" y\\n")'))
    m('self-overlapping', {'S_A': 'abababab'}, show('o(v[b"S_A"] + b"ab" * 3 + b"a z\\n")'))
    m('contained', {'S_LONG': '0123456789abcdef', 'S_PART': '456789ab'}, every('S_LONG', 'S_PART'))
    m('contained-first', {'S_A': '456789ab', 'S_Z': '0123456789abcdef'}, every('S_A', 'S_Z'))
    m('adjacent', {'S_A': 'first-value', 'S_B': 'second-value'}, show('o(v[b"S_A"] + v[b"S_B"] + v[b"S_A"] + v[b"S_A"] + b"\\n")'))
    m('same-value', {'S_Z': 'the-same-value', 'S_A': 'the-same-value', 'S_M': 'the-same-value'}, every('S_Z'))
    m('name-order', {'S_é': 'the-same-value', 'S_z': 'the-same-value', 'S_😀': 'the-same-value'}, show('o(v[b"S_z"] + b"\\n")'))
    m('lines', {'S_KEY': 'first-line-1\nsecond-line-2\nx\nthird-line-3'}, show('o(v[b"S_KEY"] + b"\\n"); e(b"\\n".join(reversed(v[b"S_KEY"].split(b"\\n"))) + b"\\n")'),
      secrets=['first-line-1', 'second-line-2', 'third-line-3'])
    m('carriage-lines', {'S_KEY': 'first-line-1\r\nsecond-line-2\r\n'}, show('o(v[b"S_KEY"]); e(v[b"S_KEY"].replace(b"\\r", b""))'), secrets=['first-line-1', 'second-line-2'])
    m('spaces', {'S_KEY': '  \t padded-value \t\r'}, show('o(v[b"S_KEY"] + b"\\n" + v[b"S_KEY"].strip() + b"|\\n")'), secrets=['padded-value'])
    m('vertical-space', {'S_KEY': '\vpadded-value\f'}, show('o(v[b"S_KEY"] + b"\\n" + v[b"S_KEY"].strip() + b"|\\n")'))
    m('seven', {'S_7': 'seven-7', 'S_8': 'eight--8'}, every('S_7', 'S_8'), secrets=['eight--8'])
    m('seven-after-strip', {'S_7': ' seven-7\t', 'S_LINES': 'abcdefg\nabcdefgh'}, every('S_7', 'S_LINES'), secrets=['abcdefgh'])
    m('not-utf8', {'S_KEY': b'\xff\xfe-value-\x80'}, every('S_KEY'))
    m('wide', {'S_KEY': '日本語の値😀'}, every('S_KEY'))
    m('name-lines', {'S\nNA\rME': 'made-up-value-1'}, every('S\nNA\rME'))
    m('name-not-utf8', {os.fsdecode(b'S_\xff'): 'made-up-value-1'}, show('o(v[b"S_\\xff"] + b"\\n")'))
    m('git-variable', {'GIT_SAMPLE_TOKEN': 'made-up-value-1'}, show('o(b"made-up-" + b"value-1\\n"); o(str(b"GIT_SAMPLE_TOKEN" in v).encode() + b"\\n")'))
    m('replacement-is-not-masked-again', {'S_A': 'made-up-value-1', 'S_B': '<環境変数 S_A>'}, show('o(v[b"S_A"] + b"\\n" + v[b"S_B"] + b"\\n")'), secrets=['made-up-value-1'])
    m('both-streams-of-two', {'S_ONE': 'made-up-value-1'}, every('S_ONE'), OK, every('S_ONE'))
    m('not-kept-when-successful', {'S_ONE': 'made-up-value-1'}, show('o(v[b"S_ONE"] + b"\\n")', code=0))
    m('timeout', {'S_ONE': 'made-up-value-1'}, show('o(v[b"S_ONE"] + b"\\n"); sys.stdout.flush()\nimport time; time.sleep(6)'), timeout='2')
    m('end-cut', {'S_KEY': 'abcdefghijklmnop'}, show('o(b"x " + v[b"S_KEY"][:10])'), show('o(b"x " + v[b"S_KEY"][:8])'), show('o(b"x " + v[b"S_KEY"][:7])'), show('o(b"x\\n" + v[b"S_KEY"][:15])'), secrets=['abcdefgh'])
    m('end-cut-longest', {'S_A': 'abcabcabcabc', 'S_B': 'cabcabcaXYZ'}, show('o(b"x " + v[b"S_A"][:10])'), secrets=['abcabcab'])
    m('begin-cut', {'S_KEY': 'abcdefghijklmnop'}, show('o(v[b"S_KEY"][-10:] + b" x\\n")'), show('o(v[b"S_KEY"][-8:] + b" x\\n")'), show('o(v[b"S_KEY"][-7:] + b" x\\n")'), secrets=['ijklmnop'])
    m('only-the-value', {'S_KEY': 'abcdefghijklmnop'}, show('o(v[b"S_KEY"])'), show('o(v[b"S_KEY"][:12])'), show('o(v[b"S_KEY"][4:])'), secrets=['efghijkl'])
    # 残す範囲(末尾の 1 MiB)の先頭が、値の途中・行の途中に当たる。
    lines = 'first-line-1\nsecond-line-2\nthird-line-3'
    m('tail-begins-in-value', {'S_KEY': lines}, *[show(f'o(b"y" * 100 + v[b"S_KEY"] + b"\\n" + b"z" * ({MIB} - {len(lines)} - 1 + {inside}))') for inside in (4, 13, 20)], secrets=['second-line-2', 'third-line-3'])
    m('tail-begins-in-short-lines', {'S_KEY': 'aaaa-1\nbbbb-2\ncccc-3\ndddd-4'}, show(f'o(b"y" * 100 + v[b"S_KEY"] + b"\\n" + b"z" * ({MIB} - 28 + 3))'), secrets=['bbbb-2\ncccc-3'])
    size = lambda total, unit='b"0123456789abcde\\n"': show(f'o(({unit} * ({total} // 16 + 1))[-{total}:])')
    for name, total in (('exact', MIB), ('one-less', MIB - 1), ('one-more', MIB + 1), ('two', 2 * MIB + 5)):
        m(f'size-{name}', {'S_ONE': 'made-up-value-1'}, size(total))
    m('size-no-newline', {'S_ONE': 'made-up-value-1'}, show(f'o(b"x" * {MIB})'), show(f'o(b"x" * ({MIB} + 1))'), show(f'o(b"x" * {MIB} + b"\\n")'), show(f'o(b"a\\n" + b"x" * ({MIB} - 1) + b"\\n")'))
    m('size-first-newline', {'S_ONE': 'made-up-value-1'}, show(f'o(b"abc\\n" + b"x" * ({MIB} - 1))'), show(f'o(b"abc\\n" + b"x" * ({MIB} - 2) + b"\\n")'))
    # 置き換えた後に 1 MiB を超え、行の頭で狭める。
    m('grows', {'S_A_LONG_NAME_OF_A_VARIABLE': '8-bytes!'}, show(f'o((v[b"S_A_LONG_NAME_OF_A_VARIABLE"] + b" 12345\\n") * ({MIB} // 15))'))
    m('grows-one-line', {'S_A_LONG_NAME_OF_A_VARIABLE': '8-bytes!'}, show(f'o((v[b"S_A_LONG_NAME_OF_A_VARIABLE"] + b" ") * ({MIB} // 9))'))
    m('grows-value-with-newline', {'S_A_LONG_NAME_OF_A_VARIABLE': 'abcd\nefgh'}, show(f'o((v[b"S_A_LONG_NAME_OF_A_VARIABLE"] + b" 1234\\n") * ({MIB} // 15))'), secrets=['abcd\nefgh'])
    m('same-letter', {'S_KEY': 'a' * 16}, show(f'o(b"a" * {MIB})'), show(f'o(b"a" * {MIB // 2} + b"\\n" + b"a" * {MIB // 2 - 1})'))
    m('many-values', {f'S_{n:03}': f'value-{n:03}-' + 'x' * (n % 5) for n in range(120)}, show('for n in range(120): o(v[b"S_%03d" % n] + b" ")'))
    # コピーのパス。`TMPDIR` がリンクを通ると、2 つのパスになる。
    copy = lambda w: [temporary(w, 'clean').encode()]
    add('C-mask-copy-path', 'C', run_checks(secrets=copy), setup=plan(sh('pwd; pwd >&2; echo "$PWD/source.txt"; exit 1')))
    real = lambda w: [os.fsencode(w.slot.aux / 'tmp') + b'/review-guard-clean', os.fsencode(w.slot.aux / 'to-tmp') + b'/review-guard-clean']
    add('C-mask-copy-path-linked', 'C', run_checks(secrets=real, env=lambda w: {'TMPDIR': str(w.slot.aux / 'to-tmp')}, before=lambda w: os.symlink('tmp', w.slot.aux / 'to-tmp')),
        setup=plan(sh('/bin/pwd -P; /bin/pwd -P >&2; echo "$TMPDIR/review-guard-clean-clean_01/x"; exit 1')))
    add('C-mask-copy-path-is-a-value', 'C', run_checks(secrets=copy, env=lambda w: {'S_COPY': temporary(w, 'clean'), 'S_INSIDE': temporary(w, 'clean', 'source.txt')}), setup=plan(sh('echo "$S_COPY"; echo "$S_INSIDE"; pwd; exit 1')))
    add('C-mask-parts', 'C', run_checks(inspect=same_parts), setup=GOOD)


def same_parts(w, result):
    """乱数で作った表と出力を、旧版の関数に渡した結果が、Rust の単体テストが照らす固定の期待と同じ。"""
    if r4v3_mask.old_digests(runpy.run_path(str(LEGACY), run_name='legacy')) != r4v3_mask.expected():
        raise Mismatch('伏せる処理の固定の期待(r4v3_mask.json)が、旧版と違う')


# ---------------------------------------------------------------- 群 D(止まる条件)

SPECIAL = {'init': 'init -q', 'add': 'add -f --all', 'update-index': 'update-index --add --cacheinfo', 'commit': 'commit -qm'}


def link_to(target, name='inner-link'):
    """リンク 1 つを足した構成。"""
    return custom('link-' + re.sub('[^a-z]', '-', target), lambda w: os.symlink(target, w.repo / name))


def group_d():
    d = lambda name, *steps, setup=GOOD, **kw: add('D-' + name, 'D', *steps, setup=setup, **kw)
    for name, value in {'zero': '0', 'negative': '-1', 'too-large': '1' + '0' * 400, 'negative-too-large': '-1' + '0' * 400}.items():
        d(f'timeout-{name}', run_checks('--timeout=' + value, timeout=None))
    for name, value in {'largest-float': str(int(sys.float_info.max)), 'word': str(1 << 64), 'one': '1', 'spaces': ' 1_0 '}.items():
        d(f'timeout-allowed-{name}', run_checks('--timeout=' + value, timeout=None), setup=plan(OK))
    d('timeout-over-float', run_checks(f'--timeout={int(sys.float_info.max) * 2}', timeout=None))
    d('changed-before', run_checks(), setup=both(GOOD, touch('repo/source.txt', 'later\n')))
    d('run-not-sealed', run_checks(), template='mini-taken')
    d('plan-hidden', run_checks(plan_name='.env.plan'), setup=plan(OK, name='.env.plan'))
    d('plan-hidden-by-argument', Step(lambda w: w.later('run-checks', '--checks-file', str(w.root / 'plan.json'), '--expect-checks-sha256', w.sha(w.root / 'plan.json'), '--out', str(w.root / 'checks.json'), exclude=(harness.EXCLUDE, 'plan')),
                                     after=observe(), inspect=settled((), (), True, None, None)))
    for name, commands in {'missing': None, 'null': {'commands': None}, 'object': {'commands': {'a': 1}}, 'string': {'commands': 'abc'}, 'empty': {'commands': []}, 'number': {'commands': 1}}.items():
        d(f'commands-{name}', run_checks(), setup=lambda w, value=commands: w.write('plan.json', json.dumps(value or {'other': []})) and None)
    d('link-outside', run_checks(), setup=both(link_to('../../outside'), GOOD))
    d('link-absolute', run_checks(), setup=both(link_to('/etc'), GOOD))
    d('link-to-the-root', run_checks(), setup=both(link_to('.'), GOOD))
    d('link-to-the-root-by-parent', run_checks(), setup=both(custom('link-up', lambda w: ((w.repo / 'in').mkdir(), os.symlink('..', w.repo / 'in/up'))[1]), GOOD))
    # 2 つで輪になるリンクは、写す時点では相手がまだ無いので通る。写し終えた輪を指すリンクは、捕まえない例外で止まる。
    loop = lambda w: (os.symlink('loop-b', w.repo / 'loop-a'), os.symlink('loop-a', w.repo / 'loop-b'))[1]
    d('link-loop', run_checks(), setup=both(custom('link-loop', loop), GOOD))
    d('link-into-a-loop', run_checks(traceback='run_checks', left=()), setup=both(custom('link-into-a-loop', lambda w: (loop(w), os.symlink('loop-a', w.repo / 'z'))[1]), GOOD))
    d('link-through-a-copied-link', run_checks(), setup=both(custom('link-through', lambda w: ((w.repo / 'a').mkdir(), os.symlink('../tasks', w.repo / 'a/b'), os.symlink('a/b/../../source.txt', w.repo / 'z'))[2]), GOOD))
    d('link-temporary-through-a-link', run_checks(env=lambda w: {'TMPDIR': str(w.slot.aux / 'to-tmp')}, before=lambda w: os.symlink('tmp', w.slot.aux / 'to-tmp')), setup=both(link_to('source.txt'), GOOD))
    d('changed-while-copying', run_checks(at=inject(('run_checks:copy', 'before', 1, lambda w: [act('write', w.repo / 'source.txt', data='BASE\n')], source)), intact=False))
    for name, item in {'not-object': 5, 'list': ['a'], 'name-missing': {'argv': OK}, 'name-number': {'name': 5, 'argv': OK}, 'name-null': {'name': None, 'argv': OK}, 'name-empty': {'name': '', 'argv': OK},
                       'argv-missing': {'name': 'x'}, 'argv-string': {'name': 'x', 'argv': 'sh'}, 'argv-null': {'name': 'x', 'argv': None}, 'argv-object': {'name': 'x', 'argv': {'sh': 1}}, 'argv-empty': {'name': 'x', 'argv': []},
                       'argv-number': {'name': 'x', 'argv': ['sh', 5]}, 'argv-nested': {'name': 'x', 'argv': [['sh']]}, 'argv-nul': {'name': 'x', 'argv': ['sh', '-c', 'exit 0\0']}, 'argv-only-nul': {'name': 'x', 'argv': ['\0']}}.items():
        raw = lambda w, items=(item,): w.write('plan.json', json.dumps({'commands': list(items)})) and None
        d(f'command-{name}', run_checks(), setup=raw)
    # 形の誤りは、そのコマンドを流す直前に見つかる。先のコマンドは流れ、失敗していても出力は残らない。
    marked = lambda w: {'name': 'first', 'argv': sh('echo ran > ' + shlex.quote(str(w.stage / 'first-command')) + '; exit 3')}
    d('command-second-is-broken', run_checks(), setup=plan(marked, {'name': 'second', 'argv': []}, later_mark))
    for name, text in SPECIAL.items():
        d(f'git-{name}-fails', run_checks(rules=[rule('git', 1, text, 'exec-exit', '3')], left=()), template='full-sealed')
        d(f'git-{name}-cannot-start', run_checks(at=inject(('run_checks:git', 'before', list(SPECIAL).index(name) + 1, act('errno', name='EIO')))), template='full-sealed')
    for name, change in (('removed', 'rm "$P"'), ('changed', 'echo later > "$P"')):
        d(f'changed-by-the-command-{name}', run_checks(intact=False), setup=plan(lambda w, text=change: sh(f'P={shlex.quote(str(w.repo / "source.txt"))}; ' + text), FAIL))
    # 監督の失敗は、コピーを残して止まる(`I-recovery-*` も)。
    d('recovery', run_checks(left=BOTH), setup=plan(sh('kill -KILL $PPID'), later_mark))
    d('stopped-with-an-error', run_checks(left=BOTH, at=inject(('run_checks:git', 'before', 1, SIGINT), ('run_checks:git', 'before', 2, act('errno', name='EIO')))))


def source(w):
    return w.repo / 'source.txt'


# ---------------------------------------------------------------- 群 E(変化の検出)

BEFORE = ('content', 'same-size', 'chmod', 'dir-chmod', 'add', 'delete', 'link-target', 'file-to-dir', 'fifo-appears', 'untracked-content', 'quality-content', 'index-add', 'index-mode', 'index-content', 'index-gitlink', 'index-secret',
          'index-conflict', 'head-only', 'head-tree', 'head-secret', 'gitignore', 'info-exclude', 'global-default', 'excludesfile-content', 'ignored-add', 'ignored-content', 'secret-content', 'secret-add', 'task-check', 'other-task',
          'separate-task-check', 'external-body', 'gitlink-head', 'nested-content', 'review-input', 'state-area')
DURING = ('content', 'same-size', 'chmod', 'add', 'delete', 'rename', 'link-target', 'file-to-dir', 'index-add', 'index-content', 'index-secret', 'head-only', 'head-tree', 'info-exclude', 'global-default', 'secret-content', 'ignored-add',
          'task-body', 'other-task', 'gitlink-head', 'review-input', 'state-area', 'file-to-link')


def file_to_link(w):
    """通常のファイルを、同じ中身を指すリンクへ差し替える(読める中身は変わらない)。"""
    same = w.write('stage/same-content', source(w).read_bytes())
    return [act('remove', source(w)), act('symlink', source(w), to=same)]


def as_shell(w, actions):
    """動作の一覧を、同じことをするシェルの命令にする(品質コマンドが、元の作業ツリーを変える)。"""
    out = []
    for number, action in enumerate(actions):
        kind, path = action['action'], shlex.quote(str(action.get('path')))
        if kind in ('write', 'append'):
            data = w.write(w.stage / f'during-{number}', bytes.fromhex(action['data_hex']))
            out.append(f'cat {shlex.quote(str(data))} {">" if kind == "write" else ">>"} {path}')
        elif kind == 'chmod':
            out.append(f'chmod {action["mode"]:o} {path}')
        elif kind in ('rename', 'symlink'):
            out.append((f'mv -f {path} ' if kind == 'rename' else 'ln -s ') + shlex.quote(str(action['to'])) + ('' if kind == 'rename' else ' ' + path))
        else:
            out.append({'remove': 'rm -f ', 'rmtree': 'rm -rf ', 'mkdir': 'mkdir ', 'mkfifo': 'mkfifo '}[kind] + path)
    return ' && '.join(out)


def commanded(change, *more):
    """1 つ目の品質コマンドが変化を起こす計画。"""
    return lambda w: plan(sh(as_shell(w, change(w))), *more)(w)


def family_args(family):
    """家族の構成で足す引数と環境。"""
    return {'env': lambda w: repos.extra(family, w)[2]}, lambda w: repos.extra(family, w)[1]


def group_e():
    e = lambda name, *steps, setup=GOOD, **kw: add('E-' + name, 'E', *steps, setup=setup, **kw)
    for name in BEFORE:
        family, change = CHANGES[name]
        kw, more = family_args(family)
        e(f'before-{name}', run_checks(more, **kw), template=family + '-sealed', setup=both(GOOD, changing_setup(change, False)), hidden=secret_leak if family == 'full' else None)
    for name in DURING:
        family, change = {**CHANGES, 'file-to-link': ('full', file_to_link)}[name]
        kw, more = family_args(family)
        e(f'during-{name}', run_checks(more, intact=False, secrets=secret_leak, **kw), template=family + '-sealed', setup=commanded(change, FAIL), hidden=secret_leak)
    e('during-nothing', run_checks(), template='full-sealed', setup=plan(sh('exit 0'), FAIL))
    # 旧版は、流す間の記録と計画の差し替えを見つけない(最初に sha256 と照らして 1 回だけ読む)。最初の中身のまま続ける。
    e('during-plan-replaced', run_checks(), setup=commanded(lambda w: [act('write', w.root / 'plan.json', data='{"commands": [{"name": "other", "argv": ["false"]}]}')], sh('echo second')))
    e('during-plan-removed', run_checks(), setup=commanded(lambda w: [act('remove', w.root / 'plan.json')], FAIL))
    e('during-manifest-replaced', run_checks(), setup=commanded(lambda w: [act('append', w.state / 'manifest.json', data=' ')], FAIL))
    e('during-manifest-removed', run_checks(), setup=commanded(lambda w: [act('remove', w.state / 'manifest.json')], OK))
    # 流す前の時点(1 回目の比べの後・計画を読む間)。
    changed_source = lambda w: [act('write', source(w), data='BASE\n')]
    e('plan-before-reading', run_checks(at=inject(('check_current', 'after', 1, lambda w: [act('append', w.root / 'plan.json', data=' ')]))))
    e('plan-after-reading', run_checks(at=inject(('run_checks:mkdtemp', 'before', 1, lambda w: [act('write', w.root / 'plan.json', data='{}')]))))
    e('between-first-check-and-copy', run_checks(intact=False, at=inject(('check_current', 'after', 1, changed_source))))
    e('added-between-first-check-and-copy', run_checks(intact=False, at=inject(('check_current', 'after', 1, lambda w: [act('write', w.repo / 'late.txt', data='late\n')]))))
    # 写す途中。
    outside = lambda w: w.write('stage/outside', 'outside\n') and None
    copied = lambda w: temporary(w, 'clean', 'source.txt')
    copying = {
        'content': lambda w: [act('write', source(w), data='changed content\n')], 'link': lambda w: [act('remove', source(w)), act('symlink', source(w), to='tasks')],
        'link-to-same': lambda w: [act('rename', source(w), to=w.repo / 'moved.txt'), act('symlink', source(w), to='moved.txt')], 'removed': lambda w: [act('remove', source(w))],
        'folder': lambda w: [act('remove', source(w)), act('mkdir', source(w))], 'fifo': lambda w: [act('remove', source(w)), act('mkfifo', source(w))],
        'mode-only': lambda w: [act('chmod', source(w), mode=0o755)], 'same-bytes': lambda w: [act('write', source(w), data='base\n')],
        'first-in-copy-link': lambda w: [act('symlink', copied(w), to=w.stage / 'outside')], 'first-in-copy-dangling': lambda w: [act('symlink', copied(w), to=w.stage / 'made-by-copy')],
        'first-in-copy-file': lambda w: [act('write', copied(w), data='a longer content than the source\n'), act('chmod', copied(w), mode=0o600)], 'first-in-copy-folder': lambda w: [act('mkdir', copied(w))],
        'copy-replaced-by-link': lambda w: [act('rename', temporary(w, 'clean'), to=w.slot.aux / 'away'), act('symlink', temporary(w, 'clean'), to=w.slot.aux / 'away')],
        'copy-removed': lambda w: [act('rmtree', temporary(w, 'clean'))],
    }
    for name, actions in copying.items():
        kept = {'left': BOTH} if name == 'copy-replaced-by-link' else {}
        e(f'copying-{name}', run_checks(intact=False, at=inject(('run_checks:copy', 'before', 1, actions, source)), **kept), setup=both(GOOD, outside))
    for name, actions in {'content': lambda w: [act('write', copied(w), data='changed in the copy\n')], 'source': copying['content']}.items():
        e(f'copied-{name}', run_checks(intact=False, at=inject(('run_checks:copy', 'after', 1, actions, source))), setup=plan(SHOW))
    linked = lambda w: w.repo / 'link'
    e('copying-link-is-taken', run_checks(at=inject(('run_checks:copy', 'before', 1, lambda w: [act('write', temporary(w, 'clean', 'link'), data='x')], linked))), template='full-sealed')
    e('copying-gitlink-is-taken', run_checks(at=inject(('run_checks:copy', 'before', 1, lambda w: [act('write', temporary(w, 'clean', 'sub'), data='x')], lambda w: w.repo / 'sub'))), template='full-sealed')
    e('copying-gitlink-is-a-folder', run_checks(at=inject(('run_checks:copy', 'before', 1, lambda w: [act('mkdir', temporary(w, 'clean', 'sub'))], lambda w: w.repo / 'sub'))), template='full-sealed')
    e('copying-folder-is-taken', run_checks(at=inject(('run_checks:copy', 'before', 1, lambda w: [act('write', temporary(w, 'clean', 'dir'), data='x')], lambda w: w.repo / 'dir/inner.txt'))), template='full-sealed')
    e('copied-link-moves', run_checks(at=inject(('run_checks:copy', 'after', 1, lambda w: [act('remove', temporary(w, 'clean', 'link')), act('symlink', temporary(w, 'clean', 'link'), to='second.txt')], linked))), template='full-sealed',
      setup=plan(SHOW))
    # 流した後。
    for name, actions in {'content': changed_source, 'head': None, 'review': lambda w: [act('append', w.review, data='more\n')]}.items():
        if name == 'head':
            e('after-head', run_checks(intact=False, at=inject(('check_current', 'before', 2, lambda w: json.loads((w.stage / 'actions.json').read_text())))), setup=both(plan(FAIL), changing_setup(CHANGES['head-only'][1], True)))
            continue
        e(f'after-{name}', run_checks(intact=False, at=inject(('check_current', 'before', 2, actions))), setup=plan(FAIL))
        # 2 回目の比べの後の変化は、旧版も見つけない。
        e(f'after-compare-{name}', run_checks(intact=False, at=inject(('check_current', 'after', 2, actions))), setup=plan(FAIL))
    e('after-plan', run_checks(at=inject(('check_current', 'before', 2, lambda w: [act('write', w.root / 'plan.json', data='{}')]))), setup=plan(FAIL))
    e('after-manifest', run_checks(at=inject(('check_current', 'before', 2, lambda w: [act('append', w.state / 'manifest.json', data=' ')]))), setup=plan(FAIL))
    e('while-removing', run_checks(intact=False, at=inject(('run_checks:rmtree', 'after', 1, changed_source))), setup=plan(FAIL))
    e('while-commanding', run_checks(intact=False, at=inject(('run_checks:command', 'after', 1, changed_source))))
    # 段階と遷移。
    index_more = CHANGES['index-add'][1]
    empty_commit = lambda w: sh(f'cd {shlex.quote(str(w.repo))} && export GIT_AUTHOR_DATE="1767225700 +0000" GIT_COMMITTER_DATE="1767225700 +0000" && git update-ref HEAD "$(git commit-tree "HEAD^{{tree}}" -p HEAD -m more)"')
    staged_line = lambda w: apply(index_more(w))
    for name, flow in {'flow': FLOW, 'external': Flow('external', move='complete'), 'separate': Flow('separate', move='complete')}.items():
        for mode, level in (('stage', 'staged'), ('commit', 'committed')):
            options = {'flow': flow, 'proof': True, 'mode': mode, 'moved': flow.move, 'intact': False}
            e(f'{mode}-{name}-during-content', run_checks(**options), setup=both(flow.at(level), commanded(changed_source, FAIL)))
            e(f'{mode}-{name}-during-head', run_checks(**options), setup=both(flow.at(level), plan(empty_commit, FAIL)))
            e(f'{mode}-{name}-before-head', run_checks(**options), setup=both(flow.at(level), GOOD, lambda w: w.git('commit', '-q', '--allow-empty', '-m', 'more') and None))
            e(f'{mode}-{name}-during-evidence', run_checks(**options), setup=both(flow.at(level), commanded(lambda w: [act('append', w.root / 'evidence.json', data=' ')], FAIL)))
        e(f'stage-{name}-nothing-staged', run_checks(flow=flow, proof=True, mode='stage', moved=flow.move), setup=both(flow.at('moved'), GOOD))
        e(f'commit-{name}-only-staged', run_checks(flow=flow, proof=True, mode='commit', moved=flow.move), setup=both(flow.at('staged'), GOOD))
        e(f'pre-stage-{name}-staged', run_checks(flow=flow, proof=True, moved=flow.move), setup=both(flow.at('staged'), GOOD))
    e('stage-flow-during-index', run_checks(flow=FLOW, proof=True, mode='stage', intact=False), setup=both(FLOW.at('staged'), commanded(index_more, FAIL)))
    e('stage-flow-before-index', run_checks(flow=FLOW, proof=True, mode='stage'), setup=both(FLOW.at('staged'), GOOD, staged_line))
    e('stage-no-evidence', run_checks(flow=FLOW, mode='stage'), setup=both(FLOW.at('staged'), GOOD))
    for name, flow, path in (('external', Flow('external', move='complete'), lambda w: w.body), ('separate', Flow('separate', move='complete'), lambda w: w.root / 'management/tasks/完了_guard.md')):
        options = {'flow': flow, 'proof': True, 'moved': 'complete', 'intact': False}
        e(f'transition-{name}-during-task', run_checks(**options), setup=both(flow.at('moved'), commanded(lambda w, p=path: [act('append', p(w), data='more\n')], FAIL)))
        e(f'transition-{name}-during-expected', run_checks(**options), setup=both(flow.at('moved'), commanded(lambda w: [act('append', w.root / 'expected.md', data='more\n')], FAIL)))
        e(f'transition-{name}-not-moved', run_checks(**options), setup=both(flow.at('proved'), expect('complete'), GOOD))
        e(f'transition-{name}-not-given', run_checks(flow=flow), setup=both(flow.at('moved'), GOOD))


# ---------------------------------------------------------------- 群 F(記録と計画の改竄・型と値)

def held(path_of):
    """改竄の前に控えた sha256 を渡す準備と、その読み出し。"""
    def keep(w):
        (w.stage / 'held').write_text(w.sha(path_of(w)))
    return keep, lambda w: (w.stage / 'held').read_text()


def group_f():
    f = lambda name, *steps, setup=GOOD, **kw: add('F-' + name, 'F', *steps, setup=setup, **kw)
    plan_path, state_path = (lambda w: w.root / 'plan.json'), (lambda w: w.state / 'manifest.json')
    tampering = {
        'byte': lambda w, p: p.write_bytes(p.read_bytes().replace(b'c', b'C', 1)), 'space': lambda w, p: p.write_bytes(p.read_bytes() + b' '), 'gone': lambda w, p: p.unlink(),
        'link': lambda w, p: (p.rename(w.root / 'moved.json'), p.symlink_to(w.root / 'moved.json')), 'fifo': lambda w, p: (p.unlink(), os.mkfifo(p)), 'folder': lambda w, p: (p.unlink(), p.mkdir()),
    }
    for which, path in (('plan', plan_path), ('record', state_path)):
        keep, given = held(path)
        option = {'plan_sha': given} if which == 'plan' else {'sha': given}
        for name, action in tampering.items():
            f(f'{which}-{name}', run_checks(**option), setup=both(GOOD, keep, lambda w, a=action, p=path: a(w, p(w)) and None))
        f(f'{which}-unreadable', run_checks(**option, lock=((('plan.json' if which == 'plan' else 'state/manifest.json'), 0),)), setup=both(GOOD, keep))
    for name, value in {'empty': '', 'short': 'ab', 'upper': 'A' * 64, 'zeros': '0' * 64, 'newline': '0' * 64 + '\n', 'text': '日本'}.items():
        f(f'plan-sha-{name}', run_checks(plan_sha=value))
    f('plan-sha-of-state', run_checks(plan_sha=lambda w: w.sha(state_path(w))))
    f('record-sha-of-plan', run_checks(sha=lambda w: w.sha(plan_path(w))))
    f('plan-is-the-state', run_checks(plan_name='state/manifest.json'))
    f('plan-relative', Step(lambda w: w.later('run-checks', '--checks-file', 'plan.json', '--expect-checks-sha256', w.sha(plan_path(w)), '--out', 'checks.json'), contract={'TEMP_NAMES': json.dumps(NAMES)}, after=observe(), inspect=settled((), (), True, None, None)))
    f('plan-in-the-repository', run_checks(plan_name='repo/source.txt'))
    for name, raw in JSON_TEXTS.items():
        f(f'plan-json-{name}', run_checks(), setup=touch('plan.json', raw))
    for kind in ('list', 'object'):
        f(f'plan-json-deep-{kind}', run_checks(raw=True, traceback='load_json'), setup=touch('plan.json', nest(kind, 5000)))
        f(f'plan-json-nested-{kind}', run_checks(raw=True), setup=touch('plan.json', b'{"commands": [{"name": "x", "argv": ["sh", "-c", "exit 0"], "more": ' + nest(kind, 300) + b'}]}'))
    duplicate = b'{"commands": [], "commands": [{"name": "a", "name": "b", "argv": ["sh", "-c", "exit 0"]}]}'
    f('plan-duplicate-keys', run_checks(), setup=touch('plan.json', duplicate))
    # `name` と `argv` の値。
    for name, value in {'nul': 'a\0b', 'surrogate': '\ud800', 'escaped-byte': '\udcff', 'wide': '日本😀', 'space': ' ', 'long': 'n' * 3000, 'number': '5'}.items():
        f(f'name-{name}', run_checks(), setup=plan({'name': value, 'argv': FAIL}))
    f('argv-escaped-bytes', run_checks(), setup=plan(['sh', '-c', 'printf %s "$1"; exit 1', 'x', '\udcff\udc80日本']))
    # バイトへ直せない文字: 空の診断を作った後に、回収を確かめられない扱いで止まる。
    for name, argv in {'argument': ['sh', '-c', 'exit 0', '\ud800'], 'program': ['\ud800'], 'high': ['sh', '\udfff'], 'low-edge': ['sh', '\udc7f'], 'low': ['sh', '\udc00'], 'high-edge': ['sh', '\udd00'], 'pair': ['sh', '\ud83d', '\ude00'],
                       'second': ['sh', 'a\ud800', '\ud801']}.items():
        f(f'argv-surrogate-{name}', run_checks(left=BOTH), setup=plan({'name': 'x', 'argv': argv}, later_mark))
    f('argv-surrogate-after-failure', run_checks(left=BOTH), setup=plan(FAIL, {'name': 'x', 'argv': ['sh', '\ud800']}))
    f('argv-surrogate-pair-in-json', run_checks(), setup=touch('plan.json', b'{"commands": [{"name": "x", "argv": ["sh", "-c", "printf %s \\"$1\\"; exit 1", "x", "\\ud83d\\ude00"]}]}'))
    f('argv-empty-program', run_checks(), setup=plan(['']))
    f('argv-program-with-newline', run_checks(), setup=plan(['no\nsuch']))
    f('argv-too-long', run_checks(), setup=plan(['sh', '-c', 'exit 0', 'x' * 200000], OK), linux_only='1 つの引数の長さの上限が、Mac の OS で違う')
    f('argv-options', run_checks(), setup=plan(['-c'], ['--', 'sh'], ['sh', '--', 'x']))
    f('argv-monitor-words', run_checks(), setup=plan(['sh', '-c', 'printf "%s\\n" "$@"; exit 1', '--', '--linux', '--result', 'x', '--nonce', MONITOR]))
    # `commit_paths` と `review_binding_sha256` は、2 回の比べに入らない欄。改竄した記録の sha256 を渡したときの止まり方。
    for kind, value in WHOLE.items():
        f(f'record-commit_paths-{kind}', run_checks(), setup=both(forge_manifest(put('commit_paths', value)), GOOD))
        f(f'record-binding-{kind}', run_checks(), setup=both(forge_manifest(put('review_binding_sha256', value)), plan(FAIL)))
    f('record-commit_paths-missing', run_checks(), setup=both(forge_manifest(drop('commit_paths')), GOOD))
    # 結び付ける値は、出力を残した後に読む。
    f('record-binding-missing', run_checks(receipt=False), setup=both(forge_manifest(drop('review_binding_sha256')), plan(FAIL)))
    f('record-commit_paths-fewer', run_checks(), setup=both(forge_manifest(put('commit_paths', ['source.txt'])), plan(SHOW)))
    f('record-commit_paths-other', run_checks(), setup=both(forge_manifest(put('commit_paths', ['none.txt'])), GOOD))
    f('record-commit_paths-in-a-string', run_checks(), setup=both(forge_manifest(put('commit_paths', 'xsource.txtx')), plan(SHOW)))
    f('record-commit_paths-items', run_checks(), setup=both(forge_manifest(lambda data: data['commit_paths'].extend([None, 5, True, 1.5])), GOOD))
    for name, item in {'list': ['a'], 'object': {'a': 1}}.items():
        f(f'record-commit_paths-item-{name}', run_checks(), setup=both(forge_manifest(lambda data, item=item: data['commit_paths'].append(item)), GOOD))
    f('record-not-sealed-value', run_checks(), setup=both(forge_manifest(put('sealed', 'yes')), GOOD))


# ---------------------------------------------------------------- 群 G(出力先・途中の書き込みの失敗・一時フォルダ・削除)

AREA = Flow(hook='area')


def deep_folders(depth):
    return python(f'import os\nfor _ in range({depth}):\n    os.mkdir("d"); os.chdir("d")')


def swept(w):
    """深いフォルダの残り。段の数だけを数え、後の片付けが再帰しないように、ここで消す(この起動の置き場の中だけ)。"""
    out = {}
    for path in sorted((w.slot.aux / 'tmp').iterdir()):
        done = subprocess.run(['find', '.', '-name', 'd', '-type', 'd'], cwd=path, stdout=subprocess.PIPE, check=True)
        out[left_name(path.name)] = done.stdout.count(b'\n')
        subprocess.run(['rm', '-rf', str(path)], check=True)
    return out


def group_g():
    g = lambda name, *steps, setup=plan(FAIL), **kw: add('G-' + name, 'G', *steps, setup=setup, **kw)
    # 出力先は、受領書と、全部のコマンドの残す出力について、流す前に見る。
    two = plan(later_mark, OK)
    occupied = {'receipt': 'checks.json', 'first-stdout': 'checks.json.0.stdout', 'second-stderr': 'checks.json.1.stderr', 'next-index': 'checks.json.2.stdout'}
    for name, rel in occupied.items():
        free = name == 'next-index'
        g(f'taken-{name}', run_checks(receipt=free), setup=both(plan(OK, OK) if free else two, touch(rel, 'mine\n')))
    g('taken-dangling', run_checks(receipt=False), setup=both(two, lambda w: os.symlink('none', w.root / 'checks.json')))
    g('taken-dangling-output', run_checks(), setup=both(two, lambda w: os.symlink('none', w.root / 'checks.json.1.stdout')))
    g('taken-folder', run_checks(receipt=False), setup=both(two, lambda w: (w.root / 'checks.json').mkdir()))
    places_of = {
        'parent-link': lambda w: str(w.root / 'to-home/checks'), 'parent-missing': lambda w: str(w.root / 'none/checks'), 'parent-dotdot': lambda w: str(w.home) + '/../checks', 'in-repo': lambda w: str(w.repo / 'checks.json'),
        'in-git': lambda w: str(w.repo / '.git/checks.json'), 'is-root': lambda w: '/', 'is-the-plan': lambda w: str(w.root / 'plan.json'), 'name-too-long': lambda w: str(w.root / ('n' * 250)), 'receipt-name-too-long': lambda w: str(w.root / ('n' * 256)),
        'empty': lambda w: '', 'dot': lambda w: '.', 'ends-with-slash': lambda w: str(w.root / 'later') + '/', 'ends-with-dot': lambda w: str(w.root / 'later') + '/.', 'ends-with-dotdot': lambda w: str(w.home) + '/..',
    }
    for name, place in places_of.items():
        ends = name in ('ends-with-slash', 'ends-with-dot')
        g(f'place-{name}', run_checks(out=place, receipt=ELSEWHERE if ends else False), setup=both(plan(FAIL) if ends else two, lambda w: os.symlink('home', w.root / 'to-home')))
    for name, rel in {'reviews': '.claude/reviews/checks.json', 'claude': '.claude/checks.json', 'reviews-secret': '.claude/reviews/.env'}.items():
        g(f'place-in-{name}', run_checks(out=lambda w, rel=rel: str(w.repo / rel), receipt=False if name == 'claude' else ELSEWHERE, intact=name == 'claude'), setup=both(AREA.at('sealed'), plan(FAIL)))
    g('place-relative', run_checks(out=lambda w: 'checks.json'))
    g('place-strange-name', run_checks(out='checks .日本.json', receipt=ELSEWHERE))
    # 途中の書き込みの失敗。それまでに書いた出力のファイルは残る。
    for call in ('open', 'write', 'fsync'):
        for number, what in ((1, 'first'), (2, 'second'), (3, 'receipt')):
            g(f'fails-{call}-{what}', run_checks(receipt=(call, what) in (('write', 'receipt'), ('fsync', 'receipt')), at=inject((f'create_bytes:{call}', 'before', number, act('errno', name='ENOSPC')))))
    g('fails-receipt', run_checks(at=inject(('output_json', 'before', 1, act('errno', name='EIO')))))
    for site, number, name in (('kept_part', 1, 'first'), ('kept_part', 2, 'second')):
        target = lambda w, n=number: w.root / f'checks.json.0.{("stdout", "stderr")[n - 1]}'
        g(f'taken-late-{name}', run_checks(at=inject((site, 'after', number, lambda w, t=target: [act('write', t(w), data='mine\n')]))))
    g('taken-late-receipt', run_checks(receipt=True, at=inject(('output_json', 'before', 1, lambda w: [act('write', w.root / 'checks.json', data='mine\n')]))))
    g('taken-late-receipt-link', run_checks(receipt=True, at=inject(('output_json', 'before', 1, lambda w: [act('symlink', w.root / 'checks.json', to=w.root / 'elsewhere')]))))
    g('taken-at-opening', run_checks(receipt=True, at=inject(('create_bytes:open', 'before', 3, lambda w: [act('write', w.root / 'checks.json', data='mine\n')]))))
    g('place-swapped', run_checks(out=lambda w: str(w.home / 'checks'), receipt=False, at=inject(('create_bytes:fsync', 'after', 1, lambda w: [act('rename', w.home, to=w.root / 'away'), act('mkdir', w.home)]))))
    g('place-removed-by-the-command', run_checks(out=lambda w: str(w.home / 'checks'), receipt=False), setup=plan(lambda w: sh(f'mv {shlex.quote(str(w.home))} {shlex.quote(str(w.root / "away"))}; exit 1')))
    g('file-size-limit', run_checks(raw=True, names=None, receipt=True, env={'R4V_PROBE_LOG': None}, launch={'fsize': 6000}), setup=plan(['sh', '-c', 'exit 0', 'x' * 8000]))
    # 一時フォルダ。
    group_g_temp()
    group_g_remove()


ALLOWED = 'exit 0\n'  # 事前検査の道具も `TMPDIR` を使うので、使えない置き場の件では、通る代わりの物にする


def group_g_temp():
    def t(name, env, *, prepare=None, setup=None, **kw):
        """置き場は、計画の 1 つ目のコマンドの出力(伏せた後)と、残ったフォルダで見る。"""
        def past_precheck(w, result):
            if b'precheck' in result.err:
                raise Mismatch(f'事前検査で止まり、一時フォルダの置き場を試していない: {result.err!r:.400}')
        add('G-temp-' + name, 'G', run_checks(env=env, before=prepare, inspect=past_precheck, **kw), setup=setup or plan(sh('case "$PWD" in /tmp/*|/private/tmp/*) echo in /tmp;; *) echo elsewhere;; esac; exit 1')))
    aux = lambda *parts: lambda w: str(w.slot.aux.joinpath(*parts))
    t('order-tmpdir', lambda w: {'TMPDIR': aux('a')(w), 'TEMP': aux('b')(w), 'TMP': aux('c')(w)}, prepare=folders('a', 'b', 'c'), look=where('a', 'b', 'c'), setup=plan(sh('kill -KILL $PPID')), left=(), alive=())
    t('order-temp', lambda w: {'TMPDIR': None, 'TEMP': aux('b')(w), 'TMP': aux('c')(w)}, prepare=folders('b', 'c'), look=where('b', 'c'), setup=plan(sh('kill -KILL $PPID')))
    t('order-tmp', lambda w: {'TMPDIR': None, 'TEMP': None, 'TMP': aux('c')(w)}, prepare=folders('b', 'c'), look=where('b', 'c'), setup=plan(sh('kill -KILL $PPID')))
    t('empty-values', lambda w: {'TMPDIR': '', 'TEMP': '', 'TMP': aux('c')(w)}, prepare=folders('c'), look=where('c'), setup=plan(sh('kill -KILL $PPID')))
    unusable = {'missing': None, 'file': lambda w: (w.slot.aux / 'a').write_text('x') and None, 'read-only': lambda w: (w.slot.aux / 'a').mkdir(0o500), 'dangling': lambda w: os.symlink('none', w.slot.aux / 'a')}
    for name, make in unusable.items():
        t(f'unusable-{name}', lambda w: {'TMPDIR': aux('a')(w), 'TEMP': aux('b')(w)}, prepare=both(make, folders('b')), look=where('a', 'b'), stub=ALLOWED, setup=plan(sh('kill -KILL $PPID')))
    # 使える指定が無ければ `/tmp`。ほかの人と重なりうるので、乱数の名前で、消えるところまで進む件だけにする。
    t('default', {'TMPDIR': None}, names=None)
    t('default-after-unusable', lambda w: {'TMPDIR': aux('a')(w), 'TEMP': aux('a')(w), 'TMP': aux('a')(w)}, stub=ALLOWED, names=None)
    t('relative', {'TMPDIR': 'home'}, stub=ALLOWED, look=lambda w: sorted(name for name in os.listdir(w.home)), setup=plan(sh('pwd; exit 1')), secrets=lambda w: [os.fsencode(w.home / 'review-guard')])
    t('spelling', lambda w: {'TMPDIR': str(w.slot.aux) + '//tmp/../tmp/./'}, setup=plan(sh('kill -KILL $PPID')), left=BOTH)
    t('home-is-not-expanded', {'TMPDIR': '~'}, stub=ALLOWED, names=None)
    # 名前の先客。同じ関数が次の名前で作り直す。
    taken = lambda *made: lambda w: [make(w.slot.aux / 'tmp') for make in made] and None
    folder = lambda which, name: lambda base: (base / (PREFIXES[which] + name)).mkdir()
    file = lambda which, name: lambda base: (base / (PREFIXES[which] + name)).write_text('mine\n')
    link = lambda which, name: lambda base: os.symlink('none', base / (PREFIXES[which] + name))
    fatal = {'setup': plan(sh('kill -KILL $PPID'))}
    t('name-taken-folder', None, prepare=taken(folder('clean', 'taken_01')), names=('taken_01', *NAMES), left=('clean', 'clean', 'checks'), **fatal)
    t('name-taken-twice', None, prepare=taken(file('clean', 'taken_01'), link('clean', 'taken_02')), names=('taken_01', 'taken_02', *NAMES), left=('clean', 'clean', 'clean', 'checks'), **fatal)
    t('name-taken-second', None, prepare=taken(folder('checks', 'taken_01')), names=(NAMES[0], 'taken_01', NAMES[1]), left=('clean', 'checks', 'checks'), **fatal)
    t('name-taken-of-the-other', None, prepare=taken(folder('checks', NAMES[0]), folder('clean', NAMES[1])), left=('clean', 'checks'))
    t('name-shared', None, names=('same_001', 'same_001'), left=BOTH, **fatal)
    # 作れないとき。2 つ目を作れないと、1 つ目が残る。
    t('first-cannot-be-made', None, at=inject(('run_checks:mkdtemp', 'before', 1, act('errno', name='ENOSPC'))))
    t('second-cannot-be-made', None, at=inject(('run_checks:mkdtemp', 'before', 2, act('errno', name='ENOSPC'))), left=('clean',))
    t('second-place-is-gone', None, at=inject(('run_checks:mkdtemp', 'before', 2, lambda w: [act('rename', w.slot.aux / 'tmp', to=w.slot.aux / 'away')])))
    t('place-turns-into-a-link', None, at=inject(('run_checks:mkdtemp', 'after', 2, lambda w: [act('rename', w.slot.aux / 'tmp', to=w.slot.aux / 'away'), act('symlink', w.slot.aux / 'tmp', to=w.slot.aux / 'away')])))
    # 権限は、起動した側の umask に依らない(umask で狭まるだけ)。
    t('umask', None, launch={'umask': 0}, left=BOTH, **fatal)
    t('umask-narrow', None, launch={'umask': 0o077}, left=BOTH, **fatal)


def folders(*names):
    return lambda w: [(w.slot.aux / name).mkdir() for name in names] and None


def where(*names):
    """それぞれの置き場に残った物の名前。"""
    def look(w):
        return {name: sorted(os.listdir(w.slot.aux / name)) if (w.slot.aux / name).is_dir() else None for name in names}
    return look


def group_g_remove():
    r = lambda name, step, *commands, **kw: add('G-remove-' + name, 'G', step, setup=plan(*commands), **kw)
    r('kinds', run_checks(), sh('mkdir -p a/b/c; echo x > a/b/c/f; ln -s "$HOME" a/home; ln -s none a/dangling; mkfifo a/pipe; chmod 000 a/b/c/f; ln a/b/c/f a/hard'))
    r('link-to-a-folder', run_checks(), lambda w: sh(f'mkdir a; ln -s {shlex.quote(str(w.home))} a/outside; ln -s {shlex.quote(str(w.home))} outside'))
    outside = lambda w: (w.write('home/keep/file', 'keep\n'), w.write('home/keep/more/file', 'keep\n'))[1] and None
    add('G-remove-link-keeps-the-target', 'G', run_checks(), setup=both(outside, plan(lambda w: sh(f'ln -s {shlex.quote(str(w.home / "keep"))} outside'))))
    # 消せない物があれば、その誤りで止まり、残りを消しに行かない。
    r('read-only-folder', run_checks(left=BOTH), sh('mkdir a; echo x > a/f; chmod 500 a'))
    r('no-permission-folder', run_checks(left=BOTH), sh('mkdir a; echo x > a/f; chmod 000 a'))
    r('read-only-empty-folder', run_checks(), sh('mkdir b; chmod 500 b'))
    r('no-permission-empty-folder', run_checks(left=BOTH), sh('mkdir a; chmod 000 a'))
    # `closed` の件は、書けないフォルダに物が 2 つ以上ある。どれに最初に当たるかは、フォルダの並び順で決まる。
    closed = lambda *folder: {'first': True, 'look': lambda w: sorted(os.listdir(temporary(w, *folder)))}
    r('read-only-copy', run_checks(left=BOTH, **closed('clean')), sh('chmod 500 .'))
    r('after-a-broken-command', run_checks(left=BOTH), sh('mkdir a; echo x > a/f; chmod 500 a'), {'name': 'x', 'argv': []})
    r('diagnostics-read-only', run_checks(left=('checks',), **closed('checks', '0')), lambda w: sh(f'chmod 500 {shlex.quote(temporary(w, "checks", "0"))}'))
    r('copy-is-gone', run_checks(left=('checks',)), lambda w: sh(f'rm -rf {shlex.quote(temporary(w, "clean"))}'))
    r('diagnostics-are-gone', run_checks(left=('clean',)), lambda w: sh(f'cd /; mv {shlex.quote(temporary(w, "checks"))} {shlex.quote(str(w.slot.aux / "away"))}; exit 0'), linux_only=LINUX_ONLY['record'])
    r('copy-becomes-a-file', run_checks(left=BOTH), lambda w: sh(f'cd /; rm -rf {shlex.quote(temporary(w, "clean"))}; echo x > {shlex.quote(temporary(w, "clean"))}'))
    for number, left in ((1, BOTH), (2, ('checks',))):
        add(f'G-remove-fails-{number}', 'G', run_checks(left=left, at=inject(('run_checks:rmtree', 'before', number, act('errno', name='EIO')))), setup=plan(OK))
        add(f'G-remove-fails-{number}-after-an-error', 'G', run_checks(left=left, at=inject(('run_checks:rmtree', 'before', number, act('errno', name='EIO')))), setup=plan({'name': 'x', 'argv': []}))
    # 調べた後にリンクへ差し替えられたフォルダへは入らない。
    swap = lambda w: [act('rename', temporary(w, 'clean'), to=w.slot.aux / 'away'), act('symlink', temporary(w, 'clean'), to=w.home)]
    add('G-remove-swapped-for-a-link', 'G', run_checks(left=BOTH, at=inject(('run_checks:rmtree', 'before', 1, swap))), setup=both(outside, plan(OK)))
    # 旧版は 1 段ごとに再帰する。境目の深さは、包みを通さない起動で確かめる。
    r('deep', run_checks(raw=True, brief=True), deep_folders(900))
    r('deep-last', run_checks(raw=True, brief=True), deep_folders(DEEPEST))
    r('deep-over', run_checks(raw=True, brief=True, look=swept, left=BOTH, traceback='run_checks'), deep_folders(DEEPEST + 1))
    r('deep-far-over', run_checks(raw=True, brief=True, look=swept, left=BOTH, traceback='run_checks'), deep_folders(1200))


DEEPEST = 993  # 旧版が消せる、最も深い入れ子(Python 3.10 の再帰の上限 1000 から決まる。旧版で実測)


# ---------------------------------------------------------------- 群 H(相互の読み)

ORDERS = {'new': ('new', 'new'), 'new-old': ('new', 'old'), 'old-new': ('old', 'new')}
RECEIPTS = {'success': (OK, sh('echo out; echo err >&2')), 'failed': (OK, FAIL), 'timeout': (FAIL, SLOW)}


def tail_step(command, *more, flow=None, out=None, checks='checks.json', replies=('reply.json',), moved=None, proof=False, **kw):
    """`attest` から後の工程。`TZ` は準備で決めた値。"""
    def args(w):
        built = list(flow.later_args(w)) if flow else []
        if command == 'attest':
            built += ['--checks', str(w.root / checks), '--expect-checks-sha256', w.sha(w.root / checks)]
            built += [part for name in replies for part in ('--review-result', str(w.root / name), '--expect-review-sha256', w.sha(w.root / name))]
        built += evidence_args(w) if proof else []
        built += expected_args(moved)(w) if moved else []
        return w.later(command, *built, *more, *(['--out', str(w.root / out)] if out else []))
    return Step(args, env=lambda w: {'TZ': w.tz}, **kw)


def group_h():
    def h(name, steps, by, **kw):
        for index, step in enumerate(steps):
            step.new_by = by[index % len(by)]
        add('H-' + name, 'H', *steps, **kw)
    for name, commands in RECEIPTS.items():
        for order, by in ORDERS.items():
            timeout = '2' if name == 'timeout' else '20'
            # 承認の記録では、失敗のある受領書を拒む。保留の記録では読む。
            h(f'attest-{name}-{order}', [run_checks(timeout=timeout), tail_step('attest', out='evidence.json')], by, setup=both(plan(*commands), answer()))
            h(f'attest-hold-{name}-{order}', [run_checks(timeout=timeout), tail_step('attest', *HOLD, replies=(), out='evidence.json')], by, setup=plan(*commands), template='mini-hold')
    # 最後まで進む流れ。`run-checks` は、遷移の前・状態を変えた後・ステージの後・commit の後の 4 回。
    for name, flow in {'external': Flow('external', move='complete'), 'separate': Flow('separate', move='complete')}.items():
        for order, by in {'new': ('new',), 'new-old': ('new', 'old'), 'old-new': ('old', 'new')}.items():
            again = {'flow': flow, 'proof': True, 'moved': 'complete', 'intact': False, 'receipt': True, 'unstable': INDEX}
            steps = [
                run_checks(flow=flow), tail_step('attest', flow=flow, out='evidence.json'), tail_step('finalize', '--transition', 'complete', flow=flow, proof=True, out='expected.md'),
                run_checks(**{**again, 'unstable': ()}, out='later-1.json', before=move('complete')), run_checks(**again, out='later-2.json', mode='stage', before=stage), tail_step('verify', '--mode', 'stage', flow=flow, proof=True, moved='complete', unstable=INDEX),
                run_checks(**again, out='later-3.json', mode='commit', before=record_commit), tail_step('pr-evidence', flow=flow, proof=True, moved='complete', unstable=INDEX),
            ]
            h(f'chain-{name}-{order}', steps, by, setup=both(flow.at('sealed'), plan(OK, sh('echo out')), answer()))


# ---------------------------------------------------------------- 群 I(停止の信号・残ろうとする子・回収の失敗・標準の出力)

MAIN = {'launch': {}, 'env': {'R4V_PROBE_MAIN': '{pid}'}}  # 品質コマンドへ、本体の番号を渡す(記録用の包みが比べない名前)
TO_MAIN = 'kill -{} "$R4V_PROBE_MAIN"; sleep 6'
# TERM を無視するシェルは、子を待ったまま KILL される。Mac では、子が先に止まると、シェルが「Killed: 9」の行を書くことがある
# (旧版だけで 40 回中 3 回)。その行を捨てるため、待ちの前に置く。それより前のエラー出力は、今までどおり比べる。
QUIET = 'echo waiting >&2; exec 2>/dev/null'
SIGNALS = {'int': 2, 'term': 15, 'hup': 1}


def write_number(w, label):
    """シェルが自分の番号を書く命令。`( … )` の中の `$$` は親の番号なので、子の番号は `sh -c` の中で書く。"""
    return f'echo "{label} $$" >> {shlex.quote(str(pids(w)))}'


def recorded(w, label, body, then=':'):
    """番号を書いてから待つプロセス 1 つのシェルの命令。待つのは 6 秒までで、残っても自分から終わる。`then` は、番号を書いた後にすること。"""
    return f'{body}; {write_number(w, label)}; {then}; sleep 6; : {MARK}'


def written(*labels):
    """`run_checks` の `look`。狙いのプロセスが番号を書く所まで進んだことを、旧版と Rust の両方の回で確かめる。"""
    def look(w):
        found = [line.split()[0] for line in pids(w).read_text().splitlines()] if pids(w).exists() else []
        if found != list(labels):
            raise Mismatch(f'番号を書いたプロセスが違う: {found}・期待 {list(labels)}')
        return found
    return look


def waited(w):
    """`run_checks` の `look`。監督を KILL するコマンドが、番号と、待つ前の 1 行を書く所まで進んだこと(両方の回で確かめる)。"""
    path = Path(temporary(w, 'checks', '0', 'stderr'))
    said = path.read_bytes() if path.is_file() else None
    if said != b'waiting\n':
        raise Mismatch(f'待つ前の 1 行が無い: {said!r}')
    return written('main')(w)


def stopped_after_a_while(w):
    """`run_checks` の `look`。事前検査の子が、SIGINT の後の 0.25 秒の待ちの間(0.05 秒後)までは動き、待ちの後まではいないこと。

    本体は約 0.25 秒で終わる。止められずに残った子は、`soon` の 3 秒後に `late` を書くので、その 1 秒後まで待ってから見る。"""
    folder = w.slot.aux / 'stub'
    soon = folder / 'soon'
    if soon.exists():
        time.sleep(max(0.0, min(4.0, soon.stat().st_mtime + 4 - time.time())))
    found = sorted(name for name in os.listdir(folder) if name != 'bash')
    if found != ['soon']:
        raise Mismatch(f'SIGINT の後の待ちが違う: {found}')
    return found


def folders_left(w):
    """`run_checks` の `look`。一時フォルダの置き場の直下に残った、本物のフォルダの名前(ファイルとリンクは入れない)。"""
    return sorted(item.name for item in os.scandir(w.slot.aux / 'tmp') if item.is_dir(follow_symlinks=False))


def all_passed(number):
    """受領書に `number` 個の結果があり、どれも終了 0 で、時間切れが無いこと。監督の子が動かなければ、結果は残らない。"""
    def inspect(w, result):
        found = [(item['exit_code'], item.get('error')) for item in json.loads(result.tree[b'checks.json'][2])['results']]
        if result.code != 0 or found != [(0, None)] * number:
            raise Mismatch(f'品質コマンドが全部は成功していない: 終了 {result.code}・{found}')
    return inspect


def started(w, number):
    """`number` 個のプロセスが番号を書くまで待つ。"""
    return f'while [ "$(cat {shlex.quote(str(pids(w)))} 2>/dev/null | wc -l)" -lt {number} ]; do sleep 0.01; done'


def until_stopped(name, then):
    """本体へ信号を送り、監督が自分を止めに来る(`TERM` が届く)まで待つ。届いたら `then` をする。

    Linux の監督は直接の子にだけ `TERM` を送るので、シェル自身が受ける。待つのは 500 回(約 5 秒)までで、届かなければ印を残さずに終了 9 で終わる。"""
    return f'trap {shlex.quote(then)} TERM; got=; n=0; {QUIET}; kill -{name} "$R4V_PROBE_MAIN"; while [ -z "$got" ]; do n=$((n + 1)); [ "$n" -le 500 ] || exit 9; sleep 0.01; done; '


def leaving(label, body=':', tail='exit 0'):
    """子を残して終わるコマンド。"""
    return lambda w: sh(f'sh -c {shlex.quote(recorded(w, label, body))} & {started(w, 1)}; {tail}')


def escaping(w, fork_again=False):
    """新しいセッションへ逃げる孫。"""
    again = 'if os.fork(): os._exit(0)\n    ' if fork_again else ''
    return python(f'import os, time\npath = {str(pids(w))!r}\nif os.fork() == 0:\n    os.setsid()\n    {again}open(path, "a").write("escaped %d\\n" % os.getpid())\n    time.sleep(6)\n    os._exit(0)\n'
                  'while not os.path.exists(path) or not os.path.getsize(path): time.sleep(0.01)\nprint("done", flush=True)')


def not_success(late=False):
    """捕まえない例外で終わる件が、合格や成功に見えないこと。`late` は、受領書を書いた後に SIGINT が届く件。"""
    def inspect(w, result):
        if result.code == 0 or not late and (b'checks.json' in result.tree or b'CHECKS_SHA256=' in result.out):
            raise Mismatch(f'捕まえない例外の件が、成功に見える: 終了 {result.code}・{result.out!r:.200}')
        if late and len(result.log) != 1:
            raise Mismatch(f'受領書の後に届いていない: {result.log}')
    inspect.late = late
    return inspect


# 差し込みで信号を送る時点: 名前 → (地点, 段, 回, SIGINT の後に残るフォルダ, SIGTERM の後に残るフォルダ, 形)。
# 形: `dies` は既定の扱いで終わる・`stops` は次の確かめで止まる・`passes` は止まらない。`+` は受領書の後。計画は 1 つ失敗する 2 つのコマンド。
TIMES = {
    'before-folders': ('run_checks:mkdtemp', 'before', 1, (), (), 'dies'), 'after-first-folder': ('run_checks:mkdtemp', 'after', 1, ('clean',), ('clean',), 'dies'), 'after-folders': ('run_checks:mkdtemp', 'after', 2, BOTH, BOTH, 'dies'),
    'before-copy': ('run_checks:copy', 'before', 1, BOTH, BOTH, 'stops'), 'after-copy': ('run_checks:copy', 'after', 2, BOTH, BOTH, 'stops'),
    'before-git-init': ('run_checks:git', 'before', 1, BOTH, BOTH, 'stops'), 'after-git-add': ('run_checks:git', 'after', 2, BOTH, BOTH, 'stops'), 'after-git-commit': ('run_checks:git', 'after', 3, BOTH, BOTH, 'stops'),
    'before-command': ('run_checks:command', 'before', 1, BOTH, BOTH, 'stops'), 'after-command': ('run_checks:command', 'after', 1, BOTH, BOTH, 'stops'), 'after-last-command': ('run_checks:command', 'after', 2, BOTH, BOTH, 'stops'),
    'after-last-check': ('run_checks:signals', 'before', 1, BOTH, BOTH, 'passes'), 'after-recording': ('run_checks:signals', 'after', 1, (), BOTH, 'dies'),
    'before-removing': ('run_checks:rmtree', 'before', 1, BOTH, BOTH, 'dies'), 'between-removing': ('run_checks:rmtree', 'after', 1, ('checks',), ('checks',), 'dies'), 'after-removing': ('run_checks:rmtree', 'after', 2, (), (), 'dies'),
    'before-second-check': ('check_current', 'before', 2, (), (), 'dies'), 'after-second-check': ('check_current', 'after', 2, (), (), 'dies'),
    'before-kept': ('kept_part', 'before', 1, (), (), 'dies'), 'after-kept-file': ('create_bytes:write', 'after', 1, (), (), 'dies'), 'after-notice': ('print', 'after', 1, (), (), 'dies'),
    'before-receipt': ('output_json', 'before', 1, (), (), 'dies'), 'after-receipt-open': ('create_bytes:open', 'after', 3, (), (), 'dies+'), 'after-receipt-write': ('create_bytes:write', 'after', 3, (), (), 'dies+'),
    'after-receipt': ('output_json', 'after', 1, (), (), 'dies+'), 'at-return': ('main:return', 'before', 1, (), (), 'dies+'),
}


def group_i():
    i = lambda name, *steps, setup=GOOD, **kw: add('I-' + name, 'I', *steps, setup=setup, **kw)
    # コマンドの途中の信号は、品質コマンドが本体へ送る。
    for name in SIGNALS:
        i(f'signal-{name}', run_checks(**MAIN, left=BOTH), setup=plan(sh('echo out; ' + TO_MAIN.format(name.upper())), later_mark))
        i(f'signal-{name}-after-failure', run_checks(**MAIN, left=BOTH), setup=plan(FAIL, sh(TO_MAIN.format(name.upper())), later_mark))
        i(f'signal-{name}-ignored-by-the-command', run_checks(**MAIN, left=BOTH), setup=plan(lambda w, name=name: sh(f'trap "" INT TERM HUP; {write_number(w, "main")}; sh -c {shlex.quote(recorded(w, "child", QUIET))} & {started(w, 2)}; {QUIET}; {TO_MAIN.format(name.upper())}')))
    # 2 つ目は、1 つ目を受けた監督が子を止め始めた後に届く。送れたら `second` の番号を書く。
    i('signal-twice', run_checks(**MAIN, left=BOTH, look=written('second')), setup=plan(lambda w: sh(until_stopped('HUP', 'got=1') + f'kill -INT "$R4V_PROBE_MAIN" && {write_number(w, "second")}; sleep 6')))
    i('signal-int-when-ignored', run_checks(launch={'sigint': 'ignore'}, env=MAIN['env'], left=BOTH), setup=plan(sh(TO_MAIN.format('INT'))))
    # 監督が信号を記録して子を止め始めた後に、コマンド自身は 0 で終わる。そこまで進んだら `success` の番号を書く。
    i('signal-and-success', run_checks(**MAIN, left=BOTH, look=written('success')), setup=plan(lambda w: sh(until_stopped('TERM', f'trap "" TERM; {write_number(w, "success")}; exit 0')), later_mark))
    # `git` の途中の SIGINT(記録用の包みが送り、本物の `git` を動かさずに終わる)。
    for name in ('commit', 'init'):
        i(f'signal-int-in-git-{name}', run_checks(rules=[rule('git', 1, SPECIAL[name], 'sigint', '0')], left=BOTH), setup=plan(later_mark))
    for name, (site, phase, n, after_int, after_term, shape) in TIMES.items():
        late = shape.endswith('+')
        shape = shape.rstrip('+')
        for which, actions, left in (('sigint', SIGINT, after_int), ('sigterm', SIGTERM, after_term)):
            kw = {'at': inject((site, phase, n, actions)), 'left': left, 'receipt': late or None}
            if shape == 'dies':
                kw.update(calls=False, receipt=late)
                if which == 'sigint':
                    kw.update(check='signal', traceback='main' if site == 'main:return' else 'run_checks', inspect=not_success(late))
            i(f'{which}-{name}', run_checks(**kw), setup=plan(FAIL, OK))
    # 最後の確かめの直後の信号に、2 回目の比べで見つかる変化を重ねる。
    late_change = lambda w: [act('write', source(w), data='BASE\n')]
    i('after-last-check-and-changed', run_checks(left=BOTH, intact=False, at=inject(('run_checks:signals', 'before', 1, SIGTERM), ('check_current', 'before', 2, late_change))))
    i('signal-with-a-broken-command', run_checks(left=BOTH, at=inject(('run_checks:git', 'before', 3, SIGTERM), ('run_checks:signals', 'before', 1, lambda w: [act('write', w.stage / 'mark', data='x')]))), setup=plan({'name': 'x', 'argv': []}))
    i('signal-with-a-changed-copy', run_checks(left=BOTH, intact=False, at=inject(('run_checks:mkdtemp', 'after', 2, lambda w: [act('write', source(w), data='BASE\n')]), ('run_checks:copy', 'before', 1, SIGTERM))))
    CASES.append(Case('I-race-sigint-run-checks', 'I', [run_checks(raw=True, look=folders_left)], template='mini-sealed', setup=GOOD, races=RACE_COUNT, kinds=race_kind))
    # 子が動いている間の SIGINT。両版とも、子の終わりを 0.25 秒まで待ってから止める。待ちが無くなると、`soon` が残らない。止めなくなると、`late` が残る。
    # 遅い機械で、起動だけで待ちを使い切らないように、信号の後は何も起動しない。
    waiting = ('import os, signal, sys, time; mark = lambda name: open(os.path.join(os.path.dirname(sys.argv[1]), name), "w").close(); '
               'os.kill(os.getppid(), signal.SIGINT); time.sleep(0.05); mark("soon"); time.sleep(3); mark("late")')
    i('sigint-precheck-wait', run_checks(check='signal', traceback='precheck', calls=False, receipt=False, look=stopped_after_a_while, inspect=not_success(),
                                         stub=f'exec {shlex.quote(PY)} -I -c {shlex.quote(waiting)} "$0"\n'))
    # 残ろうとする子。
    survives = () if IS_LINUX else ('escaped',)
    i('child-left', run_checks(), setup=plan(leaving('child'), later_ok))
    i('child-left-after-failure', run_checks(), setup=plan(leaving('child', tail='exit 3')))
    i('child-ignores-term', run_checks(), setup=plan(leaving('child', 'trap "" TERM INT HUP; ' + QUIET)))
    i('child-closes-output', run_checks(), setup=plan(leaving('child', 'exec >&- 2>&-', tail='echo out; exit 3')))
    i('child-keeps-writing', run_checks(), setup=plan(leaving('child', 'echo begun', tail='echo done; exit 3')))
    i('child-escapes', run_checks(alive=survives), setup=plan(escaping, later_ok))
    i('child-escapes-twice', run_checks(alive=survives), setup=plan(lambda w: escaping(w, True)))
    # 番号は `trap` の後に書く。混んだ機械で、無視する前に時間切れになった回を合格にしない。
    i('timeout-ignores-term', run_checks(timeout='2', look=written('main')), setup=plan(lambda w: sh(recorded(w, 'main', 'trap "" TERM; ' + QUIET))))
    i('timeout-with-child', run_checks(timeout='2'), setup=plan(leaving('child', tail='echo out; sleep 6')))
    i('timeout-exits-on-term', run_checks(timeout='2'), setup=plan(sh('trap "echo bye; exit 0" TERM; echo out; sleep 6 & wait')))
    # 旧版が進む、ふつうでない略称の時刻帯(R4V-2 の `I-odd-zone-*` と同じ準備)。本体と監督の子の両方が、止まらずに進む。
    i('odd-zone-monitor', run_checks(raw=True, env=lambda w: {'TZ': str(w.root / 'zone')}, look=written('main'), receipt=True, inspect=all_passed(2)),
      setup=both(odd_zone, plan(OK, lambda w: sh(write_number(w, 'main')))))
    i('command-closes-its-output', run_checks(), setup=plan(sh('exec >&- 2>&-; exit 3')))
    # 回収の失敗: 終了 2・受領書なし・2 つのフォルダが残る・場所が文に出る・2 つ目のコマンドを流さない。
    # Mac の監督が最後に KILL を送るとき、相手が全部終わっていれば「Operation not permitted」、残っていれば「anchor が終了通知の前に失われた」になる。
    # 1 つ目は TERM を無視して必ず残り、2 つ目は必ず先に終わる。どちらの文も、毎回同じになる。
    killed = lambda w: sh(recorded(w, 'main', 'trap "" TERM; ' + QUIET, 'kill -KILL $PPID'))
    i('recovery-monitor-killed', run_checks(left=BOTH, alive=('main',) if IS_LINUX else (), look=waited), setup=plan(killed, later_mark))
    i('recovery-monitor-killed-after-failure', run_checks(left=BOTH), setup=plan(FAIL, sh('kill -KILL $PPID'), later_mark))
    shape = '{"clean": true, "returncode": 0, "timed_out": false, "signal": 0, "nonce": "%s"}'
    records = {
        'removed': '', 'broken': 'echo "{" > "$R"', 'nonce': f"printf '{shape % ('0' * 64)}' > \"$R\"", 'empty': ': > "$R"', 'large': 'head -c 5000 /dev/zero > "$R"', 'folder': 'mkdir "$R"', 'fifo': 'mkfifo "$R"',
        'link': f"printf '{shape % ('0' * 64)}' > \"$R.other\"; ln -s \"$R.other\" \"$R\"", 'list': 'echo "[]" > "$R"',
    }
    for name, text in records.items():
        i(f'recovery-record-{name}', run_checks(left=BOTH), setup=plan(lambda w, text=text: sh(f'R={shlex.quote(temporary(w, "checks", "0", "recovery.json"))}; rm "$R"; {text or ":"}; exit 0'), later_mark), linux_only=LINUX_ONLY['record'])
    i('recovery-record-removed-after-failure', run_checks(left=BOTH), setup=plan(FAIL, lambda w: sh(f'rm {shlex.quote(temporary(w, "checks", "1", "recovery.json"))}'), later_mark), linux_only=LINUX_ONLY['record'])
    i('diagnostics-are-taken', run_checks(), setup=plan(lambda w: sh(f'mkdir {shlex.quote(temporary(w, "checks", "1"))}'), later_mark))
    i('diagnostics-output-is-shortened', run_checks(), setup=plan(lambda w: sh(f'echo long output; : > {shlex.quote(temporary(w, "checks", "0", "stdout"))}; echo x; exit 1')))
    # 自分の実行ファイルの確かめ。Rust だけの条件で、旧版は最後まで進む。
    guard = lambda w: str(w.slot.aux / 'exe/guard')
    swaps = {
        'removed': lambda w: [act('remove', guard(w))], 'chmod': lambda w: [act('chmod', guard(w), mode=0o700)], 'touched': lambda w: [act('utime', guard(w), mtime_ns=1767225600000000000)],
        'renamed-over': lambda w: [act('write', guard(w) + '.new', data='#!/bin/sh\nexit 0\n'), act('chmod', guard(w) + '.new', mode=0o755), act('rename', guard(w) + '.new', to=guard(w))],
    }
    text = {'removed': 'ERROR: 自分の実行ファイルを確かめられない: [Errno 2] No such file or directory'}
    # 前の確かめで止まれば、そのコマンドは流れない(印が残らない)。後の確かめで止まれば、子と孫は回収済み。
    # 後の確かめの件は、狙いのコマンドを最後に置く(次のコマンドの前の確かめに、代わりに見つけさせない)。
    child = leaving('child', tail='echo out; exit 3')
    swapped = {('before', 1): plan(later_mark, OK), ('before', 2): plan(FAIL, later_mark), ('after', 1): plan(child), ('after', 2): plan(FAIL, child)}
    for name, actions in swaps.items():
        for when, site in (('before', 'exe:before-monitor'), ('after', 'exe:after-monitor')):
            for number in (1, 2):
                stopped = rust_only(left=BOTH, err=re.escape(text.get(name, 'ERROR: 自分の実行ファイルが起動の後に変わった').encode()) + places())
                i(f'exe-{name}-{when}-{number}', run_checks(copy_exe=True, check='differ', brief=True, calls=False, rust_at=lambda w, a=actions, s=site, n=number: [point(s, 'before', n, *a(w))], rust=stopped),
                  # 前の確かめで止まれば、そのコマンドは流れない。後の確かめで止まれば、子と孫は回収済み。
                  setup=swapped[when, number])
    i('exe-unchanged', run_checks(copy_exe=True), setup=plan(FAIL, OK))
    # 標準の入出力の故障。
    for state, commands in (('success', (OK,)), ('failed', (FAIL,))):
        for mode in ('pipe-closed', 'close', 'full'):
            only = {'linux_only': LINUX_ONLY['full']} if mode == 'full' else {}
            i(f'stdout-{mode}-{state}', run_checks(raw=True, launch={'stdout': mode}, inspect=None, receipt=True), setup=plan(*commands), **only)
            if state == 'failed' and mode != 'close':
                i(f'stderr-{mode}-{state}', run_checks(raw=True, launch={'stderr': mode}, receipt=False), setup=plan(*commands), **only)
    i('stdin-close-failed', run_checks(raw=True, launch={'stdin': 'close'}), setup=plan(sh('cat; echo out; exit 3')))
    i('unbuffered-failed', run_checks(raw=True, env={'PYTHONUNBUFFERED': '1'}), setup=plan(FAIL))


def later_ok(w):
    return sh('echo later')


# ---------------------------------------------------------------- 時点を決めない SIGINT

RACE_COUNT = 40
STOPPED, KILLED, PASSED, WROTE = '次の確かめで止まり、2 つのフォルダが残った', '監督が信号の準備の前に終わり、2 つのフォルダが残った', '最後の確かめの後に届き、フォルダが残って受領書を書いた', '受領書を書いた後に、信号で終わった'
# 両版とも、事前検査の途中の SIGINT では、子(`diff-snapshot`)を 0.25 秒待ってから KILL する。遅い機械では、子は自分の一時フォルダを消せない。
PRECHECK_LEFT = '信号で終わり、事前検査の一時フォルダが残った'
PLACES = '; 検証用コピーを保持: [^\n;]*/review-guard-clean-[a-z0-9_]{8}; 診断: [^\n;]*/review-guard-checks-[a-z0-9_]{8}\n'
STOPPED_TEXT, KILLED_TEXT, KILLED_ON_MAC = (re.compile(('ERROR: ' + text + PLACES).encode()) for text in (
    '終了通知 2 を受けた', '監督が正常に終了しなかった', r'品質プロセスの回収を確認できない: \[Errno 1\] Operation not permitted'))


def race_kind(side, result, before, normal):
    """`run-checks` の、時点を決めない SIGINT の結果の種類。並びに無い結果は不合格。"""
    left = [next((key for key, prefix in PREFIXES.items() if name.startswith(prefix)), name) for name in result.after['left']]
    receipt = result.tree.get(b'checks.json')
    whole = receipt is not None and receipt == normal.tree[b'checks.json']
    names = [name for name in changed(before, result.tree) if name != 'checks.json']
    refuse = Mismatch(f'SIGINT の結果が、認めた種類のどれでもない: 終了 {result.code}・{result.out!r:.200}・{result.err!r:.600}・残り {left}・受領書 {receipt!r:.100}・ほか {names}')
    folders = result.after['left']
    if len(folders) == 1 and re.fullmatch(r'tmp\.[A-Za-z0-9]{10}', folders[0]):
        lines = result.err.rstrip(b'\n').split(b'\n')
        spoken = lines[-1] == b'KeyboardInterrupt' and harness.HEADER in lines and (side == 'old' or result.err == harness.HEADER + b'\nKeyboardInterrupt\n')
        if result.code == -signal.SIGINT and spoken and not result.out and receipt is None and not names and not result.after['alive'] and result.after['more'] == folders:
            return PRECHECK_LEFT
        raise refuse
    if names or result.after['alive'] or receipt is not None and not whole and receipt[2] != b'' or set(left) - set(BOTH):
        raise refuse
    if result.code == 0 and whole and result.out == normal.out:
        if left == ['checks', 'clean'] and result.err == normal.err:
            return PASSED
        if not left and result.err == normal.err:
            return harness.FINISHED
        if side == 'old' and not left and b'Exception ignored in' in result.err and b'KeyboardInterrupt' in result.err:
            return harness.DROPPED
        raise refuse
    # 番号を 2 回閉じるのは `open_directory` だけ。受領書を書く前か、書き終えた後に起き、書く途中では起きない
    # (受領書は、無いか、完全かのどちらか。空なら不合格)。どちらでも、2 つのフォルダは残っていない。
    if side == 'old' and result.code == 2 and not result.out and not left and (receipt is None or whole) and harness.CLOSED_TWICE.fullmatch(result.err):
        return harness.TWICE
    if result.code == 2 and receipt is None and not result.out:
        if left == ['checks', 'clean'] and STOPPED_TEXT.fullmatch(result.err):
            return STOPPED
        # 本体は、受けた信号を監督へ渡す。監督が受ける準備をする前なら、監督はその信号で終わり、回収を確かめられない扱いで止まる。
        # Mac では、終わった監督だけの群への `KILL` が EPERM になり、その文で止まる(Linux では認めない)。
        if left == ['checks', 'clean'] and (KILLED_TEXT.fullmatch(result.err) or not IS_LINUX and KILLED_ON_MAC.fullmatch(result.err)):
            return KILLED
        raise refuse
    if result.code == -signal.SIGINT and normal.out.startswith(result.out):
        lines = result.err.rstrip(b'\n').split(b'\n')
        spoken = lines[-1] == b'KeyboardInterrupt' and harness.HEADER in lines and (side == 'old' or result.err == harness.HEADER + b'\nKeyboardInterrupt\n')
        if receipt is not None:
            # 受領書を書き始めるのは、2 つのフォルダを消した後だけ。成功の行を出すのは、受領書を書き終えた後だけ。
            if not left and (whole or not result.out) and (spoken or not result.err and whole and result.out == normal.out):
                return WROTE
        elif not result.out and (spoken or not result.err and not left):
            return harness.SIGNALED
    if side == 'old' and result.code == 1 and not result.out and receipt is None and not left and b'KeyboardInterrupt' in result.err and os.fsencode(LEGACY.name) not in result.err:
        return harness.STARTING
    raise refuse


# ---------------------------------------------------------------- 群 J(受領書の見本)

def shape_case(name):
    hold = receipts.load(name)['phase'] == 'hold'

    def setup(w):
        w.write('plan.json', json.dumps(receipts.plan(name)))

    def inspect(w, result):
        receipts.check_shape(name, (w.root / 'checks.json').read_bytes(), binding=w.json(w.state / 'manifest.json')['review_binding_sha256'],
                             plan_sha256=w.sha(w.root / 'plan.json'), files=w.root)
    add(f'J-run-checks-{name}', 'J', run_checks(raw=True, timeout='2', inspect=inspect), template='mini-hold' if hold else 'mini-sealed', setup=setup)


# ---------------------------------------------------------------- 条件の一覧の確かめ

RANGE = (1118, 1350)


def check_conditions():
    """条件の一覧(`r4v3_lines.json`)を、旧版の行・固定の期待・変異の一覧と照らす。"""
    table = json.loads((FOLDER / 'r4v3_lines.json').read_text(encoding='utf-8'))
    source_lines = LEGACY.read_text(encoding='utf-8').split('\n')
    lines = [number for number, line in enumerate(source_lines, 1) if RANGE[0] <= number <= RANGE[1] and re.search(r'\braise GuardError\(', line)]
    if len(lines) != 9 or sorted(int(number) for number in table['guard']) != lines:
        raise AssertionError(f'r4v3_lines.json の行が、旧版と違う: {sorted(table["guard"])}・旧版 {lines}')
    expected = json.loads((FOLDER / 'expected/r4v3.json').read_text(encoding='utf-8'))
    mutations = {item['name']: item for item in json.loads((FOLDER / 'mutations/r4v3.json').read_text(encoding='utf-8'))['mutations']}
    named = {case.name for case in CASES}
    for number, conditions in table['guard'].items():
        if not conditions:
            raise AssertionError(f'{number} 行: 条件が無い')
        for text, value in conditions.items():
            where_ = f'{number} 行の「{text}」'
            if 'unreachable' in value:
                if set(value) != {'unreachable'} or not value['unreachable']:
                    raise AssertionError(f'{where_}: 到達できない理由だけを書く')
                continue
            if not value['cases'] or not value['mutations']:
                raise AssertionError(f'{where_}: 場面か変異が無い')
            for name in value['cases']:
                if name not in named or not any((item['line'], item['type'], item['exit']) == (int(number), 'GuardError', 2) for item in expected.get(name, ())):
                    raise AssertionError(f'{where_}: 場面 {name} が、この行で止まっていない')
            for name in value['mutations']:
                if name not in mutations or not set(mutations[name]['cases']) & set(value['cases']):
                    raise AssertionError(f'{where_}: 変異 {name} が無いか、この条件の場面を狙っていない')
    late = sorted(case.name for case in CASES if case.name.startswith('I-sigint-') and any(step.at is not None and case.name[len('I-sigint-'):] in TIMES and TIMES[case.name[len('I-sigint-'):]][5].endswith('+') for step in case.steps))
    if late != sorted(table['after_output']):
        raise AssertionError(f'受領書を書き始めた後に SIGINT が届く件が、一覧と違う: {sorted(set(late) ^ set(table["after_output"]))}')
    forgotten = [case.name for case in CASES for step in case.steps if step.check == 'differ' and (step.after is None or 'after' not in step.rust)]
    if forgotten:
        raise AssertionError(f'Rust だけの期待に、起動の後の値が無い: {forgotten[:3]}')


def cases():
    CASES.clear()
    for build in (group_b, group_c, group_d, group_e, group_f, group_g, group_h, group_i):
        build()
    for name in receipts.NAMES:
        shape_case(name)
    if '--write-expected' not in sys.argv:
        check_conditions()
    return list(CASES)
