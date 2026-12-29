"""R4M-1(#605)の場面。群の意味は設計(#605)の「比較の群」のとおり。

- 1 件は `Case`。起動の引数は、作業場所(`Work`)から作る。旧版の固定の期待は `expected.json` にある。
- 群 F は `secret-profiles.py` を直に起動する(`guard_f_cases.py`)。まとめて流す引数は `guard_args_cases.py`。
"""
import json
import os
import re
import struct
import subprocess

from guard_harness import DIFF_SNAPSHOT, EXCLUDE, LEGACY, PROBE_STUB, PROGRAM, PY, Case, Step, act, point, tool_path
from guard_repos import BASE, MERGED, SECRET_TEXT, THEIRS, WORK, baseline, edited, graph, previous, text, triple

CASES = []
DEFAULT_GLOBS = ['.env', '.env.*', '.dev.vars']


def add(name, group, *steps, **kw):
    CASES.append(Case(name, group, list(steps), kw.pop('template', 'merged'), **kw))


def both(*functions):
    def setup(w):
        for function in functions:
            if function is not None:
                function(w)
    return setup


def command(name):
    """`name` のコマンドを 1 回起動する `Step` を作る関数。`args` は `Work` の同じ名前の関数へ渡す値を返す関数、`more` は足す引数。"""
    def make(*more, args=None, **kw):
        def build(w):
            return getattr(w, name)(*(value(w) if callable(value) else value for value in more), **(args(w) if args else {}))
        return Step(build, command=name, **kw)
    return make


check, exclude, worktree = command('check'), command('exclude'), command('worktree')


def secrets(*refs, cwd=None, **kw):
    return Step(lambda w: w.secrets(*(ref(w) if callable(ref) else ref for ref in refs), cwd=cwd(w) if cwd else None), command=PROGRAM, program=PROGRAM, **kw)


def rule(tool, n, words, action, value):
    return f'{tool}\t{n}\t{words}\t{action}\t{value}'


def output(n, words, data, tool='git'):
    return [rule(tool, n, words, 'out', data.hex())]


def oid(name):
    return lambda w: w.oid(name)


# ---------------------------------------------------------------- 群 A(素の起動。まとめて流す分は guard_args_cases.py)

def zone_file(offset, name):
    """型が 1 つだけの時刻帯のファイル(版 2)。"""
    block = b'TZif2' + b'\0' * 15 + struct.pack('>6l', 0, 0, 0, 0, 1, len(name) + 1) + struct.pack('>lBB', offset, 0, 0) + name + b'\0'
    return block * 2 + b'\n\n'


# 閏秒や型の壊れ方のうち、旧版と比べる物。R4V-2 で前提の外と決めた 3 種類(#591)は、Rust の単体テストの固定の期待で確かめる。
ZONES = {'far': zone_file(176400, b'FAR'), 'not-utf8': zone_file(0, b'\xff\xfe')}


def broken_zone(raw):
    return dict(env=lambda w: {'TZ': str(w.root / 'zone')}, raw=True, traceback='<module>'), (lambda w: w.write('zone', raw) and None)


NET_VALUES = {'0': '0', '1': '1', '120': '120', '121': '121', 'empty': '', 'wide': '１２', 'four-digits': '0100', 'three-digits': '001', 'zeros': '000', 'plus': '+1', 'space': ' 1', 'newline': '1\n',
              'word': 'x', 'minus': '-1', 'arabic': '١', 'float': '1.0', 'not-utf8': '\udcff', '999': '999'}


def group_a():
    from guard_args_cases import COMMANDS, required
    argvs = [('top', []), ('help', ['-h']), ('bogus', ['bogus']), ('odd', ['check\udcff'])]
    for name in COMMANDS:
        argvs += [(f'{name}-help', [name, '-h']), (f'{name}-missing', [name]), (f'{name}-odd', [name, *required(name), '--b\udcff'])]
        add(f'A-parsed-{name}', 'A', Step([name, *required(name)], contract={'ARGS': '1'}))
        add(f'A-optimize-{name}', 'A', Step([name, '-h'], raw=True, env={'PYTHONOPTIMIZE': '2'}))
    for name, argv in argvs:
        add(f'A-real-{name}', 'A', Step(argv, raw=True, env={'COLUMNS': '70'}))
    add('A-optimize-top', 'A', Step(['-h'], raw=True, env={'PYTHONOPTIMIZE': '2'}))
    for name, argv in {'top': [], 'help': ['-h'], 'odd': ['--b\udcff', '--cwd', 'x'], 'missing': ['--ref', 'x']}.items():
        add(f'A-real-secret-{name}', 'A', Step(argv, program=PROGRAM, raw=True, env={'COLUMNS': '70'}))
    add('A-optimize-secret', 'A', Step(['-h'], program=PROGRAM, raw=True, env={'PYTHONOPTIMIZE': '2'}))
    add('A-parsed-secret', 'A', Step(['--cwd', 'x', '--ref', 'a', '--ref', ''], program=PROGRAM, contract={'ARGS': '1'}))
    # 片方だけの基準。`parser.error` が `try` の外で動き、いつも最上位の使い方の行になる。
    for name, more in {'baseline': ['--baseline', 'x'], 'sha': ['--expect-baseline-sha256', 'x'], 'baseline-empty': ['--baseline', ''], 'sha-empty': ['--expect-baseline-sha256', '']}.items():
        for columns in ('20', '40', '80', '200'):
            add(f'A-pair-{name}-{columns}', 'A', Step(['worktree', *required('worktree'), *more], raw=True, env={'COLUMNS': columns}))
    add('A-pair-before-dir', 'A', worktree('--baseline', 'x', args=lambda w: {'dir': w.root / 'nowhere'}))
    folders = {'missing': lambda w: w.root / 'nowhere', 'file': lambda w: w.repo / 'a.txt', 'dangling': lambda w: w.root / 'dangling', 'empty': lambda w: '', 'loop': lambda w: w.root / 'loop',
               'below-file': lambda w: w.repo / 'a.txt/x', 'long': lambda w: 'n' * 300, 'not-utf8': lambda w: 'no\udcff'}
    for name, folder in folders.items():
        for each in COMMANDS:
            add(f'A-dir-{name}-{each}', 'A', Step(lambda w, f=folder, c=each: [c, '--dir', str(f(w)), *required(c, '--dir')], raw=name == 'missing'),
                setup=lambda w: (os.symlink('nowhere', w.root / 'dangling'), os.symlink('loop', w.root / 'loop')))
    for name, folder in {'link': lambda w: w.root / 'to-repo', 'dotdot': lambda w: f'{w.root}/repo/sub/..', 'slash': lambda w: f'{w.repo}//', 'relative': lambda w: 'repo', 'dot': lambda w: '.',
                         'link-dotdot': lambda w: f'{w.root}/to-sub/..'}.items():
        for make in (check, exclude, worktree):
            step = make(args=lambda w, f=folder: {'dir': f(w)}, cwd=lambda w, dot=name == 'dot': w.repo if dot else w.root)
            add(f'A-dir-{name}-{step.command}', 'A', step, setup=both(ready, lambda w: (os.symlink('repo', w.root / 'to-repo'), os.symlink('repo/sub', w.root / 'to-sub'))))
    for name, value in NET_VALUES.items():
        env = {'INTEGRATE_GUARD_NET_TIMEOUT': value}
        add(f'A-net-{name}-check', 'A', check(env=env))
        good = name in ('1', '120', 'three-digits')
        for each in ('merge', 'stage-resolved', 'commit', 'exclude', 'worktree'):
            if each in ('merge', 'stage-resolved', 'commit') and good:
                add(f'A-net-{name}-{each}', 'A', boundary(each, env=env))
            else:
                add(f'A-net-{name}-{each}', 'A', Step(lambda w, c=each: getattr(w, c)() if c in ('exclude', 'worktree') else [c, '--dir', str(w.repo), *required(c, '--dir')], command=each, env=env),
                    setup=ready)
    add('A-net-after-dir', 'A', check(args=lambda w: {'dir': w.root / 'nowhere'}, env={'INTEGRATE_GUARD_NET_TIMEOUT': 'x'}))
    # 壊れた時刻帯は、引数を読む前に止まる。
    for kind, raw in ZONES.items():
        fields, setup = broken_zone(raw)
        only = 'Mac の旧版は、略称が UTF-8 でなくても進む(R4V-2 の実測)' if kind == 'not-utf8' else None
        for name, args in {'help': ['-h'], 'nothing': [], **{each: [each, *required(each)] for each in COMMANDS}}.items():
            add(f'A-zone-{kind}-{name}', 'A', Step(args, **fields), setup=setup, linux_only=only)


# ---------------------------------------------------------------- 群 B(境界の印と事前検査)

def ready(w):
    """`exclude` の前の結果。機密の指定は既定の 3 つだけで、足す物が無い。"""
    previous(w, DEFAULT_GLOBS, [EXCLUDE])


def boundary(name, *more, **kw):
    """境界の印で止まる 3 コマンド。旧版は最後まで進む(この原本では、どこかで拒む)ので、Rust は固定の期待と比べる。"""
    kw = {'check': 'differ', 'boundary': True, 'calls': False,
          'rust': {'exit': 99, 'out': b'', 'err': f'ERROR [r4m-1-boundary] {name} は R4M-2 で移す\n'.encode().replace(b'[', b'\\['), 'made': []}, **kw}

    def args(w):
        value = {'--dir': str(w.repo), '--branch': 'task/x', '--reviewed-sha': w.oid('work'), '--base': 'main', '--base-sha': w.oid('theirs'), '--repo': 'github.com/o/r',
                 '--merge-result': str(w.previous), '--expect-merge-result-sha256': '0' * 64, '--exclude-ere': EXCLUDE}
        from guard_args_cases import REQUIRED
        return [name, *(part for flag in REQUIRED[name] for part in (flag, value[flag])), *more]
    return Step(args, command=name, **kw)


def refused(w):
    """事前検査が拒む構成(skip-worktree の印)。"""
    w.git('update-index', '--skip-worktree', 'a.txt')


def suspicious(w):
    """事前検査が承認を求める構成(clean の filter)。"""
    w.git('config', 'filter.x.clean', 'cat')
    w.write('repo/.git/info/attributes', '*.bin filter=x\n')


RUNS = {'check': check, 'exclude': exclude, 'worktree': worktree}


def noted(result, **fields):
    """JSON の 1 行の、`result` と指定の欄だけを確かめる正規表現。"""
    line = json.dumps({'result': result, 'reason': None})[:-1]
    return re.escape(line.encode()) + b', "base": .*' + b''.join(b'"%s": %s.*' % (key.encode(), re.escape(json.dumps(value).encode())) for key, value in fields.items()) + rb'\}\n'


def refusal(message, result='error', **fields):
    return {'exit': 1, 'out': noted(result, **fields), 'err': re.escape((message + '\n').encode()), 'made': []}


PRECHECK_TEXT = '事前検査が止めた(filter・include・textconv・インデックスの印など、承認が要る設定がある。人が取り込む)'
CHANGED_TEXT = '自分の実行ファイルが起動の後に変わった'


def passed(*tools):
    """SIGCHLD を無視した起動で、子へ渡る扱い: 旧版は無視のまま、Rust は既定(R4V-1 の単位の判断。2026-12-28)。"""
    return {'old': {tool: 'ignore' for tool in tools}, 'new': {tool: 'default' for tool in tools}}


def foretold(command, message='', line=None, made=(), **fields):
    """Mac の旧版の結果の期待。2026-12-29 に、実測の前に固定し、run 52449033355 の 2 機種(Intel・Apple)で一致した。

    固定したときの根拠は、旧版の本文と、同じ種類の R4V の件の Mac の実測(`r4v1_cases.py` の `MAC_ONLY`)。Mac の実測と違えば不合格になり、両版の実測が
    出る。違ったときは、理由を調べてから人が直す。実測に合わせて書き直すだけにしない。
    """
    known = {'check': {'base_sha': '<oid1>', 'reviewed_sha': '<oid2>', 'head': '<oid3>', 'exclude_ere': [EXCLUDE]}, 'exclude': {'base_sha': '<oid1>', 'reviewed_sha': '<oid2>'},
             'worktree': {'head': '<oid1>', 'exclude_ere': [EXCLUDE]}}[command]
    lists = ('overlap', 'problem_paths', 'binary_conflicts', 'changed_paths', 'untracked', 'exclude_ere', 'exclude_globs', 'added_globs')
    names = ('result', 'reason', 'base', 'base_sha', 'reviewed_sha', 'merge_base', 'head', 'overlap', 'problem_paths', 'binary_conflicts', 'index_sha256', 'changed_paths', 'untracked', *lists[-3:])
    data = {**{name: [] if name in lists else None for name in names}, 'result': 'error', **known, **fields}
    return {'exit': 1 if message else 0, 'out': [json.dumps(data)], 'err': message + '\n' if message else '', 'type': None if line is None else 'Stop', 'line': line, 'made': list(made)}


def group_b():
    from guard_args_cases import required
    for name in ('merge', 'stage-resolved', 'commit'):
        add(f'B-boundary-{name}', 'B', boundary(name))
        add(f'B-boundary-{name}-bad-values', 'B', Step(lambda w, c=name: [c, '--dir', str(w.repo), *required(c, '--dir')], command=name, check='differ', boundary=True, calls=False,
                                                     rust=boundary(name).rust))
        add(f'B-boundary-{name}-refused-repository', 'B', boundary(name), setup=both(refused, suspicious))
        add(f'B-boundary-{name}-not-repository', 'B', Step(lambda w, c=name: [c, '--dir', str(w.home), *required(c, '--dir')], command=name, check='differ', boundary=True,
                                                         calls=False, rust=boundary(name).rust))
        add(f'B-boundary-{name}-sigchld', 'B', boundary(name, launch={'sigchld': 'ignore'}, sigchld=passed('git') | {'new': {}} if name == 'merge' else {'old': {}, 'new': {}}))
    for name, make in RUNS.items():
        add(f'B-precheck-refused-{name}', 'B', make(), setup=both(ready, refused))
        add(f'B-precheck-needs-accept-{name}', 'B', make(), setup=both(ready, suspicious))
        add(f'B-precheck-not-repository-{name}', 'B', make(args=lambda w: {'dir': w.home}), setup=ready)
        add(f'B-precheck-subdirectory-{name}', 'B', make(args=lambda w: {'dir': w.repo / 'sub'}), setup=ready)
        add(f'B-precheck-cannot-start-{name}', 'B', make(at=[point('run', 'before', 1, act('errno', name='ENOENT'), subject='diff-snapshot.sh')]), setup=ready)
        add(f'B-precheck-timeout-{name}', 'B', make(stub='exec sleep 20\n', contract={'PRECHECK_TIMEOUT': 1}, timeout=30), setup=ready)
    configs = {
        'include': lambda w: (w.write('extra-config', '[user]\n'), w.git('config', 'include.path', str(w.root / 'extra-config'))),
        'textconv': lambda w: w.git('config', 'diff.x.textconv', 'cat'), 'external-diff': lambda w: w.git('config', 'diff.external', 'cat'),
        'assume-unchanged': lambda w: w.git('update-index', '--assume-unchanged', 'a.txt'), 'fsmonitor': lambda w: w.git('config', 'core.fsmonitor', 'cat'),
        'hooks-path': lambda w: w.git('config', 'core.hooksPath', str(w.home)), 'promisor': lambda w: w.git('config', 'extensions.partialClone', 'origin'),
        'alternates': lambda w: w.write('repo/.git/objects/info/alternates', str(w.home) + '\n'), 'grafts': lambda w: w.write('repo/.git/info/grafts', w.oid('work') + '\n'),
        'replace': lambda w: w.git('replace', w.oid('work'), w.oid('theirs')), 'lfs': lambda w: w.write('repo/.git/info/attributes', '*.bin filter=lfs\n')}
    for name, change in configs.items():
        add(f'B-precheck-{name}', 'B', check(), setup=lambda w, c=change: c(w) and None)
    stubs = {
        'silent': 'exit 0\n', 'stderr-only': 'echo note >&2\n', 'output': 'echo x\n', 'one-nul': "printf '\\0'\n", 'refuse': 'echo no >&2\nexit 3\n', 'refuse-with-output': 'echo x\nexit 7\n',
        'signal-term': 'kill -TERM $$\n', 'signal-kill': 'kill -KILL $$\n', 'big-output': "i=0\nwhile [ $i -lt 3000 ]; do printf '%0100d\\n' $i; printf '%0100d\\n' $i >&2; i=$((i+1)); done\n",
        'big-errors': "i=0\nwhile [ $i -lt 3000 ]; do printf '%0100d\\n' $i >&2; i=$((i+1)); done\n", 'grandchild-short': '( sleep 1; echo late ) &\nexit 0\n',
        'secret-in-errors': f"printf '%s' '{SECRET_TEXT}' >&2\nexit 1\n"}
    for name, script in stubs.items():
        add(f'B-stub-{name}', 'B', check(stub=script), hidden=lambda w: [SECRET_TEXT.strip().encode()])
    add('B-stub-timeout-partial', 'B', check(stub='echo partial\necho partial >&2\nexec sleep 20\n', contract={'PRECHECK_TIMEOUT': 1}, timeout=30))
    add('B-stub-timeout-ignores-term', 'B', check(stub="trap '' TERM\nsleep 2\nexit 0\n", contract={'PRECHECK_TIMEOUT': 1}, timeout=30))
    add('B-stub-grandchild-timeout', 'B', check(stub='sleep 4 &\nexit 0\n', contract={'PRECHECK_TIMEOUT': 1}, timeout=30))
    # 自分の子へ渡る引数・環境・標準入力・今のフォルダ・開いたままの記述子。子が作業場所へ書いた物を、木の比べで照らす。
    report = ("{ for a in \"$@\"; do printf '[%s]' \"$a\"; done; echo; env | sort; pwd; for n in 3 4 5 6 7 8 9; do if ( : >&$n ) 2>/dev/null; then echo open $n; fi; done; cat; } > \"$REPORT/child-$$NAME\"\n")
    note = lambda name: report.replace('$$NAME', name)
    where = lambda w: {'REPORT': str(w.root), 'GIT_NO_LAZY_FETCH': '0', 'GIT_TERMINAL_PROMPT': '1', 'GIT_LITERAL_PATHSPECS': None}
    for name, make in RUNS.items():
        add(f'B-child-precheck-{name}', 'B', make(stub=note('precheck'), env=where, stdin=b'kept\n'), setup=ready)
    add('B-child-secret', 'B', exclude(secret_stub=note('secret') + "printf 'one\\0'\n", env=where, stdin=b'kept\n'), setup=lambda w: previous(w, DEFAULT_GLOBS))
    add('B-child-ere', 'B', exclude(tool_stub=note('ere') + 'echo found\n', env=where, stdin=b'kept\n'), setup=lambda w: previous(w, DEFAULT_GLOBS[:2]))
    add('B-child-git-environment', 'B', check(env={'GIT_NO_LAZY_FETCH': '0', 'GIT_TERMINAL_PROMPT': '1', 'GIT_LITERAL_PATHSPECS': '0', 'A B': '値', 'EMPTY': ''}, stdin=b'kept\n'))
    add('B-child-git-environment-exclude', 'B', exclude(env={'GIT_NO_LAZY_FETCH': '0', 'GIT_TERMINAL_PROMPT': '1', 'GIT_LITERAL_PATHSPECS': '0', 'LC_ALL': 'C.UTF-8'}), setup=lambda w: previous(w))
    # SIGCHLD を無視した起動。成功する流れは一致。子の失敗を旧版が見落とす件は、Rust だけが止まる(R4V の決定。2026-12-27)。
    ignoring = {'sigchld': 'ignore'}
    add('B-sigchld-check', 'B', check(launch=ignoring, sigchld=passed('git', 'grep')))
    add('B-sigchld-exclude', 'B', exclude(launch=ignoring, sigchld=passed('git')), setup=ready)
    add('B-sigchld-exclude-added', 'B', exclude(launch=ignoring, sigchld=passed('git', 'grep')), setup=lambda w: previous(w))
    # Linux の旧版は、`MERGE_HEAD` が無いという答えも 0 と読み、必ず止まる。
    # Mac の期待(流す前に固定し、run 52449033355 の 2 機種で一致した): Mac は、無視していても終わった子を残すので、旧版は `waitpid` で本当の終了値を受け取る(R4V の
    # `B-sigchld-git-fails` などの Mac の実測)。`MERGE_HEAD` が無い(終了 1)と読んで最後まで進み、`git status` の後の照合も通って `ok` になる。
    going = lambda *tools: {'step': {'check': 'same', 'rust': None, 'sigchld': passed(*tools)}, 'wanted': foretold('worktree', result='ok')}
    add('B-sigchld-worktree', 'B', worktree(launch=ignoring, sigchld=passed('git')), mac=going('git', 'grep'))
    for name, make, tools in (('check', check, ('git', 'grep')), ('exclude', exclude, ('git',)), ('worktree', worktree, ('git',))):
        add(f'B-sigchld-measure-{name}', 'B', make(launch=ignoring, stub=PROBE_STUB, sigchld=passed('bash', *tools)), setup=ready, mac=going('bash', 'git', 'grep') if name == 'worktree' else None)
    # Mac の期待(流す前に固定し、run 52449033355 の 2 機種で一致した): 旧版が子の本当の終了値を見て、下の行で止まる。Rust も同じ所で止まる。`head-fails` だけは、旧版の
    # `rev_parse` が失敗を「無い」と読むので、終了 0 のまま `head` が null になる(Linux の旧版は、失敗を 0 と読んで番号を返す)。
    expected = {
        'precheck-refused': foretold('check', PRECHECK_TEXT, 126), 'precheck-killed': foretold('check', PRECHECK_TEXT, 126),
        'diff-tree-fails': foretold('check', 'git diff-tree が失敗した', 110), 'merge-base-fails': foretold('check', 'git merge-base が失敗した', 282),
        'diff-fails': foretold('check', 'git diff が失敗した', 110), 'grep-fails': foretold('check', '機密除外 ERE が不正', 190),
        'secret-fails': foretold('exclude', '機密の指定(profile)を読めない', 206), 'ere-fails-after-output': foretold('exclude', '機密の glob を ERE に変えられない', 215),
        'head-fails': foretold('exclude', result='excluded', exclude_ere=[r'(^|/)\.env($|/)', r'(^|/)\.env\.[^/]*($|/)', r'(^|/)\.dev\.vars($|/)'], exclude_globs=DEFAULT_GLOBS, added_globs=DEFAULT_GLOBS),
        'commit-missing': foretold('check', 'commit が見つからない', 169)}
    failing = {
        'precheck-refused': (check, dict(stub='echo no >&2\nexit 7\n'), PRECHECK_TEXT, ('git', 'grep'), ()),
        'precheck-killed': (check, dict(stub='kill -KILL $$\n'), PRECHECK_TEXT, ('git', 'grep'), ()),
        'diff-tree-fails': (check, dict(rules=[rule('git', 1, 'diff-tree', 'exec-exit', '3')]), 'git diff-tree が失敗した', ('git', 'grep'), ('git',)),
        'merge-base-fails': (check, dict(rules=[rule('git', 1, 'merge-base', 'exec-exit', '3')]), 'git merge-base が失敗した', ('git', 'grep'), ('git',)),
        'diff-fails': (check, dict(rules=[rule('git', 2, ' diff --text', 'exec-exit', '3')]), 'git diff が失敗した', ('git', 'grep'), ('git', 'grep')),
        'grep-fails': (check, dict(rules=[rule('grep', 1, '', 'exit', '2')]), '機密除外 ERE が不正', ('git', 'grep'), ('git', 'grep')),
        'secret-fails': (exclude, dict(secret_stub='exit 20\n'), '機密の指定(profile)を読めない', ('git',), ('git',)),
        'ere-fails-after-output': (exclude, dict(tool_stub='echo x\nexit 3\n'), '機密の glob を ERE に変えられない', ('git', 'grep'), ('git',)),
        'head-fails': (exclude, dict(rules=[rule('git', 1, 'rev-parse -q --verify HEAD', 'exec-exit', '3')], check='same', rust=None), '', ('git', 'grep'), ('git', 'grep')),
        'commit-missing': (check, dict(args=lambda w: {'sha': 'f' * 40}, check='same', rust=None), '', ('git',), ('git',)),
    }
    for name, (make, fields, message, old, new) in failing.items():
        ways = {'old': passed(*old)['old'], 'new': passed(*new)['new']}
        fields = {'check': 'differ', 'calls': False, 'rust': refusal(message), **fields}
        noticed = {'step': {'check': 'same', 'rust': None, 'sigchld': {'old': dict.fromkeys(new, 'ignore'), 'new': ways['new']}}, 'wanted': expected[name]}
        add(f'B-sigchld-{name}', 'B', make(launch=ignoring, sigchld=ways, **fields), setup=lambda w: previous(w), mac=noticed)
    # `bash`・隣のスクリプト・PyYAML が無い配置。旧版は止まり、Rust は、ふつうの配置の旧版と同じ(2026-11-11 23:19・12-25 の決定)。
    def lacking(name):
        return lambda w: setattr(w.slot, 'missing', name)
    layouts = {'no-bash': ('no-bash', None), 'no-snapshot-script': ('no-script', lacking(DIFF_SNAPSHOT.name)), 'no-secret-script': ('no-script', lacking(PROGRAM))}
    for label, (layout, before) in layouts.items():
        for name, make in RUNS.items():
            if label == 'no-secret-script' and name != 'exclude':
                continue
            add(f'B-layout-{label}-{name}', 'B', make(check='layout', layout=layout, reference=0, before=before, accept='道具(2026-11-11 23:19)'), setup=lambda w: previous(w))
            if label != 'no-secret-script':
                add(f'B-layout-{label}-{name}-refused', 'B', make(check='layout', layout=layout, reference=1, before=before), setup=both(ready, refused))
    profile = 'secret_paths:\n  - "*.ini"\n'
    accept = 'PyYAML(2026-12-25)'
    add('B-layout-no-yaml-exclude', 'B', exclude(check='layout', layout='no-yaml', reference=0, accept=accept), setup=both(lambda w: previous(w), lambda w: w.write('repo/.claude/project-profile.yml', profile) and None))
    add('B-layout-no-yaml-exclude-bad', 'B', exclude(check='layout', layout='no-yaml', reference=1), setup=both(lambda w: previous(w), lambda w: w.write('repo/.claude/project-profile.yml', 'a: [\n') and None))
    add('B-no-yaml-without-profile', 'B', exclude(env=lambda w: {'PYTHONPATH': str(w.root / 'shadow')}),
        setup=both(lambda w: previous(w), lambda w: w.write('shadow/yaml.py', "raise ImportError('none')\n") and None))
    # 実行物の差し替え・消失・権限の変化。Rust だけの条件(R4V の決定。2026-12-27)。旧版は最後まで進む。
    guard = lambda w: str(w.slot.aux / 'exe/guard')
    swaps = {'removed': lambda w: [act('remove', guard(w))], 'chmod': lambda w: [act('chmod', guard(w), mode=0o700)], 'touched': lambda w: [act('utime', guard(w), mtime_ns=1767225600000000000)],
             'renamed-over': lambda w: [act('write', guard(w) + '.new', data='#!/bin/sh\nexit 0\n'), act('chmod', guard(w) + '.new', mode=0o755), act('rename', guard(w) + '.new', to=guard(w))]}
    gone = '自分の実行ファイルを確かめられない'
    for name, actions in swaps.items():
        for when, site in (('before-spawn', 'exe:before-spawn'), ('after-wait', 'exe:after-wait')):
            # 5 番目は最後の子(`.dev.vars` の変換)。後に照らす子が無いので、終わった後の照らしだけが止める。
            for child, number in (('precheck', 1), ('secret', 2), ('ere', 3), *([('last', 5)] if when == 'after-wait' else [])):
                add(f'B-exe-{name}-{when}-{child}', 'B',
                    exclude(copy_exe=True, check='differ', calls=False, rust_at=lambda w, a=actions, s=site, n=number: [point(s, 'before', n, *a(w))],
                            rust=refusal(gone if name == 'removed' else CHANGED_TEXT)), setup=lambda w: previous(w))
    add('B-exe-unchanged', 'B', exclude(copy_exe=True), setup=lambda w: previous(w))


# ---------------------------------------------------------------- 群 C(check)

def shape(work=None, theirs=None, merged=None, base=None, **kw):
    """基準・作業・取り込み先・取り込みの後の、足す違いから原本を作る準備。`base` は BASE への違い。"""
    start = edited(BASE, base or {})
    return lambda w: graph(w, triple(work or {}, theirs or {}, merged or {}, start, **kw)) and None


def group_c():
    add('C-match', 'C', check())
    add('C-match-raw', 'C', check(raw=True))
    add('C-match-sha256', 'C', check(), template='sha256')
    # 1 つずつの違い: (作業, 取り込み先, 取り込みの後, 基準)。
    x, y, z = {2: 'work 2'}, {25: 'their 25'}, {2: 'work 2', 25: 'their 25'}
    file = lambda changes, mode='100644': (mode, text(changes))
    shapes = {
        'only-work': ({'work.txt': 'w\n'}, {}, {'work.txt': 'w\n'}, None),
        'only-theirs': ({}, {'their.txt': 't\n'}, {'their.txt': 't\n'}, None),
        'nothing': ({}, {}, {}, None),
        'work-lost': (WORK, THEIRS, {key: value for key, value in MERGED.items() if key != 'work.txt'}, None),
        'work-changed': (WORK, THEIRS, {**MERGED, 'work.txt': 'other\n'}, None),
        'work-mode-changed': (WORK, THEIRS, {**MERGED, 'work.txt': ('100755', 'work\n')}, None),
        'extra-file': (WORK, THEIRS, {**MERGED, 'extra.txt': 'extra\n'}, None),
        'theirs-lost': (WORK, THEIRS, {key: value for key, value in MERGED.items() if key != 'version.txt'}, None),
        'theirs-reverted': (WORK, THEIRS, {**MERGED, 'their.txt': 'changed\n'}, None),
        'both-lost-work': (WORK, THEIRS, {**MERGED, 'f.txt': file(y)}, None),
        'both-lost-theirs': (WORK, THEIRS, {**MERGED, 'f.txt': file(x)}, None),
        'both-extra-line': (WORK, THEIRS, {**MERGED, 'f.txt': file({**z, 15: 'more'})}, None),
        'both-shifted': ({'f.txt': file({20: 'work 20'})}, {'f.txt': file({1: 'new\nline01'})}, {'f.txt': file({1: 'new\nline01', 20: 'work 20'})}, None),
        'both-context': ({'f.txt': file({10: 'work 10'})}, {'f.txt': file({12: 'their 12'})}, {'f.txt': file({10: 'work 10', 12: 'their 12'})}, None),
        'both-same-change': ({'f.txt': file(x)}, {'f.txt': file(x)}, {'f.txt': file(x)}, None),
        'both-same-place': ({'f.txt': file(x)}, {'f.txt': file({2: 'their 2'})}, {'f.txt': file({2: 'joined'})}, None),
        'two-overlaps': ({'f.txt': file(x), 'g.txt': file(x)}, {'f.txt': file(y), 'g.txt': file(y)}, {'f.txt': file(z), 'g.txt': file(z)}, {'g.txt': file({})}),
        'two-overlaps-one-bad': ({'f.txt': file(x), 'g.txt': file(x)}, {'f.txt': file(y), 'g.txt': file(y)}, {'f.txt': file(z), 'g.txt': file({**z, 9: 'bad'})}, {'g.txt': file({})}),
        'many-bad-order': ({'f.txt': file(x), **{name: 'w\n' for name in ('b', 'é', '\udcff', '日本', '\ue000', 'z', 'A', 'd/x', 'd-x')}}, {'f.txt': file(y)}, {'f.txt': file({})}, None),
        'mode-work': ({'f.txt': file(x, '100755')}, {'f.txt': file(y)}, {'f.txt': file(z, '100755')}, None),
        'mode-theirs': ({'f.txt': file(x)}, {'f.txt': file(y, '100755')}, {'f.txt': file(z, '100755')}, None),
        'executable-both': ({'run.sh': file(x, '100755')}, {'run.sh': file(y, '100755')}, {'run.sh': file(z, '100755')}, {'run.sh': file({}, '100755')}),
        'mode-only-work': ({'a.txt': ('100755', 'a\n')}, {}, {'a.txt': ('100755', 'a\n')}, None),
        'link-both': ({'link': ('120000', 'f.txt')}, {'link': ('120000', 'run.sh')}, {'link': ('120000', 'f.txt')}, None),
        'link-work': ({'link': ('120000', 'f.txt')}, {}, {'link': ('120000', 'f.txt')}, None),
        'type-change': ({'f.txt': ('120000', 'a.txt')}, {'f.txt': file(y)}, {'f.txt': ('120000', 'a.txt')}, None),
        'binary-both': ({'bin.dat': b'\0work' + b'x' * 50}, {'bin.dat': b'\0their' + b'x' * 50}, {'bin.dat': b'\0joined' + b'x' * 50}, None),
        'binary-both-same': ({'bin.dat': b'\x00\x01base\nw\n'}, {'bin.dat': b'\x00\x01base\nw\n'}, {'bin.dat': b'\x00\x01base\nw\n'}, None),
        'binary-lines': ({'bin.dat': b'W\n' + b'\0\xff\n' * 20}, {'bin.dat': b'\0\xff\n' * 20 + b'T\n'}, {'bin.dat': b'W\n' + b'\0\xff\n' * 20 + b'T\n'}, {'bin.dat': b'\0\xff\n' * 20}),
        'gitlink-work': ({'sub-repo': ('160000', '1' * 40)}, {}, {'sub-repo': ('160000', '1' * 40)}, None),
        'gitlink-both': ({'sub-repo': ('160000', '1' * 40)}, {'sub-repo': ('160000', '2' * 40)}, {'sub-repo': ('160000', '1' * 40)}, {'sub-repo': ('160000', '3' * 40)}),
        'gitlink-lost': ({'sub-repo': ('160000', '1' * 40)}, {}, {'sub-repo': ('160000', '2' * 40)}, None),
        'added-both': ({'new.txt': 'n\n'}, {'new.txt': 'n\n'}, {'new.txt': 'n\n'}, None),
        'added-both-differ': ({'new.txt': 'n\n'}, {'new.txt': 'm\n'}, {'new.txt': 'n\nm\n'}, None),
        'deleted-work': ({'a.txt': None}, {}, {'a.txt': None}, None),
        'deleted-both': ({'a.txt': None}, {'a.txt': None}, {'a.txt': None}, None),
        'deleted-and-changed': ({'a.txt': None}, {'a.txt': 'their\n'}, {'a.txt': 'their\n'}, None),
        'deleted-lost': ({'a.txt': None}, {}, {}, None),
        'renamed': ({'a.txt': None, 'moved.txt': 'a\n'}, THEIRS, {**THEIRS, 'a.txt': None, 'moved.txt': 'a\n'}, None),
        'secret-overlap': ({'.env.local': SECRET_TEXT + 'w\n'}, {'.env.local': 't\n' + SECRET_TEXT}, {'.env.local': 't\n' + SECRET_TEXT + 'w\n'}, None),
        'secret-only-work': ({'.env.local': SECRET_TEXT + 'w\n'}, {}, {'.env.local': SECRET_TEXT + 'w\n'}, None),
        'secret-and-open-overlap': ({'.env.local': SECRET_TEXT + 'w\n', 'f.txt': file(x)}, {'.env.local': 't\n' + SECRET_TEXT, 'f.txt': file(y)}, {'.env.local': 't\n' + SECRET_TEXT + 'w\n', 'f.txt': file(z)}, None),
        'index-line': ({'n.txt': 'index a\n' + text()}, {'n.txt': text() + 'index b\n'}, {'n.txt': 'index a\n' + text() + 'index b\n'}, {'n.txt': text()}),
        'index-line-changed': ({'n.txt': 'index a\n' + text({2: 'w'})}, {'n.txt': 'index a\n' + text({25: 't'})}, {'n.txt': 'index b\n' + text({2: 'w', 25: 't'})}, {'n.txt': 'index a\n' + text()}),
        'at-line': ({'n.txt': '@@ a\n' + text({4: 'w'})}, {'n.txt': '@@ a\n' + text({25: 't'})}, {'n.txt': '@@ b\n' + text({4: 'w', 25: 't'})}, {'n.txt': '@@ a\n' + text()}),
        'no-final-newline': ({'f.txt': text(x)[:-1]}, {'f.txt': file({3: 'their 3'})}, {'f.txt': text({**x, 3: 'their 3'})[:-1]}, None),
        'crlf': ({'c.txt': 'w\r\n' + 'x\r\n' * 20}, {'c.txt': 'x\r\n' * 20 + 't\r\n'}, {'c.txt': 'w\r\n' + 'x\r\n' * 20 + 't\r\n'}, {'c.txt': 'x\r\n' * 20}),
        'odd-names': ({'日本 語': file(x), 'a\tb\nc': 'w\n', '"q"': 'w\n'}, {'日本 語': file(y), ':(glob)*': 't\n'}, {'日本 語': file(z), 'a\tb\nc': 'w\n', '"q"': 'w\n', ':(glob)*': 't\n'}, {'日本 語': file({})}),
        'pathspec-names': ({':(glob)*': file(x), '*.txt': file(x)}, {':(glob)*': file(y), '*.txt': file(y)}, {':(glob)*': file(z), '*.txt': file(z)}, {':(glob)*': file({}), '*.txt': file({})}),
        'file-to-folder': ({'a.txt': None, 'a.txt/x': 'x\n'}, {}, {'a.txt': None, 'a.txt/x': 'x\n'}, None),
    }
    for name, (work, theirs, merged, base) in shapes.items():
        odd = name == 'many-bad-order'
        add(f'C-shape-{name}', 'C', check(), setup=shape(work, theirs, merged, base) if not odd else lambda w, v=(work, theirs, merged): graph(w, triple(*v), checkout=None) and None,
            hidden=lambda w: [SECRET_TEXT.strip().encode()])
        if name in ('two-overlaps', 'secret-overlap', 'index-line'):
            add(f'C-shape-{name}-sha256', 'C', check(), setup=lambda w, v=(work, theirs, merged, edited(BASE, base or {})): graph(w, triple(*v), algorithm='sha256') and None)
    # 親と、分かれた所の数。
    parents = {'swapped': ('theirs', 'work'), 'one': ('work',), 'three': ('work', 'theirs', 'base'), 'other': ('work', 'base'), 'none': ()}
    for name, value in parents.items():
        add(f'C-parents-{name}', 'C', check(), setup=shape(WORK, THEIRS, MERGED, parents=value))
    add('C-bases-none', 'C', check(), setup=lambda w: graph(w, [('work', None, [], {'a': 'a\n'}), ('theirs', None, [], {'b': 'b\n'}), ('merged', None, ['work', 'theirs'], {'a': 'a\n', 'b': 'b\n'})]) and None)
    add('C-bases-two', 'C', check(), setup=lambda w: graph(w, [('base', None, [], BASE), ('one', None, ['base'], edited(BASE, {'one': '1\n'})), ('two', None, ['base'], edited(BASE, {'two': '2\n'})),
                                                               ('work', None, ['one', 'two'], edited(BASE, {'one': '1\n', 'two': '2\n', 'w': 'w\n'})), ('theirs', None, ['two', 'one'], edited(BASE, {'one': '1\n', 'two': '2\n', 't': 't\n'})),
                                                               ('merged', None, ['work', 'theirs'], edited(BASE, {'one': '1\n', 'two': '2\n', 'w': 'w\n', 't': 't\n'}))]) and None)
    add('C-up-to-date', 'C', check(args=lambda w: {'d': w.oid('merged'), 'b': w.oid('theirs')}))
    add('C-same-commits', 'C', check(args=lambda w: {'sha': w.oid('work'), 'd': w.oid('work'), 'b': w.oid('work')}))
    add('C-wrong-reviewed', 'C', check(args=lambda w: {'d': w.oid('base')}))
    # 引数の形と、無い commit。
    for key, option in (('sha', 'sha'), ('d', 'reviewed'), ('b', 'base')):
        for name, value in {'short': lambda w: w.oid('merged')[:12], 'upper': lambda w: 'A' * 40, 'missing': lambda w: 'f' * 40, 'ref': lambda w: 'HEAD', 'empty': lambda w: '', 'newline': lambda w: w.oid('merged') + '\n',
                            'missing-64': lambda w: 'f' * 64, 'tree': lambda w: w.git('rev-parse', w.oid('merged') + '^{tree}').decode().strip(), 'not-utf8': lambda w: '\udcff' * 40,
                            'long': lambda w: 'a' * 41, 'wide-digits': lambda w: '１' * 40}.items():
            if name == 'empty' and key == 'sha':
                add(f'C-oid-{option}-{name}', 'C', Step(lambda w: ['check', '--dir', str(w.repo), '--sha', '', '--reviewed-sha', w.oid('work'), '--base-sha', w.oid('theirs'), '--exclude-ere', 'x'], command='check'))
            elif name != 'empty':
                add(f'C-oid-{option}-{name}', 'C', check(args=lambda w, k=key, v=value: {k: v(w)}))
    add('C-oid-tag-object', 'C', check(args=lambda w: {'sha': w.git('rev-parse', 'refs/tags/annotated').decode().strip()}),
        setup=lambda w: w.git('-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'tag', '-a', '-m', 'x', 'annotated', w.oid('merged')) and None)
    eres = {'empty': [''], 'newline': ['a\nb'], 'second-empty': ['a', ''], 'bad': ['('], 'bad-second': ['a', '['], 'class': ['[[:upper:]]'], 'case': ['F\\.TXT'], 'all': ['.*'], 'joined': ['nothing', '^f[.]txt$'],
            'not-utf8': ['\udcff'], 'back-reference': ['(f)\\1'], 'dash': ['-e'], 'brace': ['a{99999}'], 'japanese': ['日本'], 'anchors': ['^(f.txt|g)$'], 'comma': [',', ';']}
    for name, value in eres.items():
        add(f'C-ere-{name}', 'C', check(args=lambda w, v=value: {'exclude': v}))
        add(f'C-ere-{name}-equals', 'C', Step(lambda w, v=value: ['check', '--dir', str(w.repo), *(f'--exclude-ere={item}' for item in v), '--sha', w.oid('merged'), '--reviewed-sha', w.oid('work'),
                                                                '--base-sha', w.oid('theirs')], command='check'))
    # 利用者の git の設定で、結果が変わらない。
    config = {'diff.context': '9', 'diff.renames': 'copies', 'diff.noprefix': 'true', 'diff.mnemonicPrefix': 'true', 'color.ui': 'always', 'diff.algorithm': 'patience', 'core.quotePath': 'true',
              'diff.wsErrorHighlight': 'all', 'diff.interHunkContext': '20', 'diff.colorMoved': 'zebra', 'log.showSignature': 'true', 'core.pager': 'false', 'diff.orderFile': '/dev/null'}
    for name, value in config.items():
        add(f'C-config-{name}', 'C', check(), setup=lambda w, n=name, v=value: w.git('config', '--global', n, v) and None)
    add('C-attributes', 'C', check(), setup=lambda w: graph(w, triple({**WORK, '.gitattributes': 'f.txt -text diff=x\n*.dat binary\n'}, THEIRS, {**MERGED, '.gitattributes': 'f.txt -text diff=x\n*.dat binary\n'})) and None)
    add('C-config-replace-objects', 'C', check(), setup=lambda w: w.git('update-ref', 'refs/replace/' + w.oid('merged'), w.oid('work')) and None)
    add('C-dirty-worktree-is-not-read', 'C', check(), setup=lambda w: (w.write('repo/a.txt', 'dirty\n'), w.write('repo/new', 'x'), w.git('add', 'new')) and None)
    add('C-bare', 'C', check(args=lambda w: {'dir': w.repo / '.git'}))
    # ほかの作業ツリー。
    add('C-linked-worktree', 'C', check(args=lambda w: {'dir': w.root / 'linked'}), setup=lambda w: w.git('worktree', 'add', '-q', '--detach', str(w.root / 'linked'), w.oid('work')) and None)


# ---------------------------------------------------------------- 群 D(exclude)

def with_profile(content, path='repo/.claude/project-profile.yml'):
    return lambda w: w.write(path, content) and None


def profiles(profile=None, current=None, **kw):
    """取り込み先と作業ツリーに profile がある原本。"""
    def setup(w):
        change = {} if profile is None else {'.claude/project-profile.yml': profile}
        graph(w, triple(kw.get('work', WORK), {**kw.get('theirs', THEIRS), **change}, {**kw.get('merged', MERGED), **change}, edited(BASE, kw.get('base', {}))))
        if current is not None:
            w.write('repo/.claude/project-profile.yml', current)
    return setup


INI = 'secret_paths:\n  - "*.ini"\n'


def json_text(data):
    """`previous.json` の中身を、`data`(バイト列か、辞書を受け取って JSON の値を返す関数)に替える。"""
    def setup(w):
        previous(w, DEFAULT_GLOBS, [EXCLUDE])
        value = data if isinstance(data, bytes) else data(w.json(w.previous))
        w.previous.write_bytes(value if isinstance(value, bytes) else json.dumps(value).encode())
    return setup


def nested(kind, depth):
    return (b'[' * depth + b']' * depth) if kind == 'list' else b'{"a":' * depth + b'1' + b'}' * depth


def group_d():
    add('D-nothing-added', 'D', exclude(), setup=ready)
    add('D-nothing-added-raw', 'D', exclude(raw=True), setup=ready)
    add('D-one-added', 'D', exclude(), setup=both(lambda w: previous(w, DEFAULT_GLOBS, [EXCLUDE]), with_profile(INI)))
    add('D-one-added-sha256', 'D', exclude(), template='sha256', setup=both(lambda w: previous(w, DEFAULT_GLOBS[:1], [EXCLUDE])))
    add('D-all-added', 'D', exclude(), setup=lambda w: previous(w))
    add('D-many-added-order', 'D', exclude(), setup=both(profiles('secret_paths: ["z/*", "a", "*.ini", "日本", ".env"]\n', 'secret_paths: ["m", "z/*", "b c", "**/k"]\n'), lambda w: previous(w, ['b c', '.env.*'], ['one', 'two'])))
    add('D-earlier-order-kept', 'D', exclude(), setup=both(with_profile(INI), lambda w: previous(w, ['z', '.dev.vars', 'a', '.env'], ['3', '1', '2'])))
    add('D-earlier-duplicates', 'D', exclude(), setup=both(with_profile(INI), lambda w: previous(w, ['a', 'a', '.env', '.env'], ['x', 'x'])))
    odd = ['\ud800', 'nul\0', 'a\nb', '\ud83d\ude00', 'x', 'x', '\u2028', '', '日本', '\x7f', '\udcff']
    add('D-earlier-odd-values', 'D', exclude(), setup=lambda w: previous(w, DEFAULT_GLOBS + odd, odd))
    add('D-earlier-odd-values-added', 'D', exclude(), setup=both(with_profile(INI), lambda w: previous(w, DEFAULT_GLOBS + odd, odd)))
    add('D-earlier-bad-ere-is-not-used', 'D', exclude(), setup=both(with_profile(INI), lambda w: previous(w, DEFAULT_GLOBS, ['('])))
    add('D-from-current-profile', 'D', exclude(), setup=both(with_profile(INI), ready))
    add('D-from-base-profile', 'D', exclude(), setup=both(profiles(INI, 'secret_paths: []\n'), ready))
    add('D-from-both-profiles', 'D', exclude(), setup=both(profiles(INI, 'secret_paths: ["*.pem"]\n'), ready))
    # 後から当たったパス: 中身が作業か取り込み先と同じなら進み、どちらとも違えば終了 4。
    x, y = {'conf/secret.ini': SECRET_TEXT + 'work\n'}, {'conf/secret.ini': 'their\n' + SECRET_TEXT}
    joined = {'conf/secret.ini': 'their\n' + SECRET_TEXT + 'work\n'}
    overlaps = {
        'joined': (x, y, joined), 'kept-work': (x, {}, x), 'kept-theirs': ({}, y, y), 'chose-work': (x, y, x), 'chose-theirs': (x, y, y), 'unchanged': ({}, {}, {}),
        'removed-both': ({'conf/secret.ini': None}, {'conf/secret.ini': None}, {'conf/secret.ini': None}), 'removed-here': (x, y, {'conf/secret.ini': None}),
        'added-here': ({}, {}, {'new.ini': 'x\n'}), 'mode-here': ({}, {}, {'conf/secret.ini': ('100755', SECRET_TEXT)}), 'upper-name': ({}, {}, {'NEW.INI': 'x\n'}),
        'two': (x, y, {**joined, 'zz.ini': 'x\n', 'Aa.ini': 'x\n', '日本.ini': 'x\n'}), 'link': ({}, {}, {'l.ini': ('120000', 'a.txt')}),
        'not-hit': ({}, {}, {'new.ini.txt': 'x\n'})}
    for name, (work, theirs, merged) in overlaps.items():
        add(f'D-overlap-{name}', 'D', exclude(unopened=('secret.ini', '.env.local')), setup=both(profiles(None, INI, work=work, theirs=theirs, merged=merged), ready), hidden=lambda w: [SECRET_TEXT.strip().encode()])
    add('D-overlap-defaults', 'D', exclude(), setup=both(profiles(work={'.env.local': 'w\n'}, theirs={'.env.local': 't\n'}, merged={'.env.local': 'j\n'}), lambda w: previous(w)))
    add('D-overlap-known-glob', 'D', exclude(), setup=both(profiles(work={'.env.local': 'w\n'}, theirs={'.env.local': 't\n'}, merged={'.env.local': 'j\n'}), ready))
    # `--previous` の読み取り。
    add('D-previous-missing', 'D', exclude(args=lambda w: {'path': w.root / 'none.json'}), setup=ready)
    add('D-previous-folder', 'D', exclude(args=lambda w: {'path': w.home}), setup=ready)
    add('D-previous-parent-missing', 'D', exclude(args=lambda w: {'path': w.root / 'none/previous.json'}), setup=ready)
    add('D-previous-parent-file', 'D', exclude(args=lambda w: {'path': w.repo / 'a.txt/previous.json'}), setup=ready)
    add('D-previous-link', 'D', exclude(args=lambda w: {'path': w.root / 'link.json'}), setup=both(ready, lambda w: os.symlink('previous.json', w.root / 'link.json')))
    add('D-previous-parent-link', 'D', exclude(args=lambda w: {'path': w.root / 'here/previous.json'}), setup=both(ready, lambda w: os.symlink('.', w.root / 'here')))
    add('D-previous-parent-loop', 'D', exclude(args=lambda w: {'path': w.root / 'loop/previous.json'}), setup=both(ready, lambda w: os.symlink('loop', w.root / 'loop')))
    # `..` は字面で畳んでから、親を実体にする。リンクの先から見た `..` とは違う場所になる。
    add('D-previous-link-dotdot', 'D', exclude(args=lambda w: {'path': f'{w.root}/deep/../previous.json'}), setup=both(ready, lambda w: os.symlink('repo/sub/deep', w.root / 'deep')))
    add('D-previous-dotdot-other', 'D', exclude(args=lambda w: {'path': f'{w.root}/deep/../previous.json'}),
        setup=both(ready, lambda w: (os.symlink('repo/sub/deep', w.root / 'deep'), w.write('repo/sub/previous.json', w.previous.read_bytes()), w.previous.rename(w.root / 'moved.json'), w.write('previous.json', '{}'))))
    for name, path in {'relative': 'previous.json', 'relative-dot': './home/..//previous.json', 'empty': '', 'dot': '.', 'slash': 'previous.json/', 'up': '../../../../../../../../../../../previous.json', 'not-utf8': 'no\udcff',
                       'long': 'n' * 300}.items():
        add(f'D-previous-path-{name}', 'D', exclude(args=lambda w, p=path: {'path': p}), setup=ready)
    add('D-previous-relative-elsewhere', 'D', exclude(args=lambda w: {'path': 'previous.json'}, cwd=lambda w: w.home), setup=ready)
    add('D-previous-relative-in-repository', 'D', exclude(args=lambda w: {'path': '../previous.json'}, cwd=lambda w: w.repo), setup=ready)
    add('D-previous-fifo', 'D', exclude(args=lambda w: {'path': w.root / 'fifo'}), setup=both(ready, lambda w: os.mkfifo(w.root / 'fifo')))
    add('D-previous-unreadable', 'D', exclude(args=lambda w: {'sha256': '0' * 64}, lock=(('previous.json', 0),)), setup=ready)
    add('D-previous-parent-unreadable', 'D', exclude(args=lambda w: {'path': w.root / 'shut/previous.json'}, lock=(('shut', 0),)), setup=both(ready, lambda w: w.write('shut/previous.json', '{}') and None))
    for name, value in {'zero': '0' * 64, 'upper': 'A' * 64, 'short': '0' * 63, 'long': '0' * 65, 'word': 'x', 'newline': '0' * 64 + '\n', 'wide': '０' * 64}.items():
        add(f'D-previous-sha-{name}', 'D', exclude(args=lambda w, v=value: {'sha256': v}), setup=ready)
    add('D-previous-sha-uppercase-of-right', 'D', exclude(args=lambda w: {'sha256': w.sha(w.previous).upper()}), setup=ready)
    # 大きさの境目(16 MiB)。余りは空白で埋める。
    limit = 16 * 1024 * 1024
    for name, size in {'at-limit': limit, 'over-limit': limit + 1}.items():
        add(f'D-previous-{name}', 'D', exclude(), setup=json_text(lambda data, n=size: json.dumps(data).encode().ljust(n)))
    for name, size in {'at': 0, 'over': -1}.items():
        add(f'D-previous-small-limit-{name}', 'D', exclude(contract={'JSON_LIMIT': lambda w, n=size: w.previous.stat().st_size + n}), setup=ready)
    texts = {
        'empty': b'', 'not-utf8': b'{"a": "\xff"}', 'not-json': b'{', 'list': b'[]', 'null': b'null', 'number': b'1', 'string': b'"x"', 'true': b'true', 'bom': b'\xef\xbb\xbf{}', 'nan': b'NaN', 'two': b'{} {}',
        'single-quotes': b"{'a': 1}", 'trailing-comma': b'{"a": 1,}', 'control': b'{"a": "\n"}', 'surrogate-bytes': b'{"a": "\xed\xa0\x80"}', 'spaces': b' \t\r\n{}\n ', 'wide-space': b'{}\xe3\x80\x80',
        'deep-list': b'{"a": ' + nested('list', 20000) + b'}', 'deep-object': nested('object', 20000),
        # 素の起動の旧版が読めた最も深い段(3.10.11 の実測)と、その次。
        'deep-list-at': b'{"a": ' + nested('list', 991) + b'}', 'deep-list-over': b'{"a": ' + nested('list', 992) + b'}', 'deep-object-at': nested('object', 992), 'deep-object-over': nested('object', 993),
        'big-integer': b'{"a": ' + b'9' * 5000 + b'}', 'big-integer-at': b'{"a": ' + b'9' * 4300 + b'}',
        'big-integer-over': b'{"a": ' + b'9' * 4301 + b'}', 'infinity': b'{"a": -Infinity}'}
    for name, raw in texts.items():
        deep = name.startswith('deep-')
        add(f'D-json-{name}', 'D', exclude(raw=deep and name.endswith(('-at', '-over')), traceback='read_json_file' if deep and not name.endswith('-at') else None), setup=json_text(raw))
    keep = lambda **changes: lambda data: {**data, **changes}
    drop = lambda key: lambda data: {k: v for k, v in data.items() if k != key}
    for key in ('exclude_globs', 'exclude_ere'):
        for name, value in {'null': None, 'string': 'x', 'number': 1, 'object': {}, 'mixed': ['a', 1], 'nested': [['a']], 'none-inside': [None], 'true-inside': [True], 'empty': []}.items():
            add(f'D-field-{key}-{name}', 'D', exclude(), setup=json_text(keep(**{key: value})))
        add(f'D-field-{key}-missing', 'D', exclude(), setup=json_text(drop(key)))
    for key in ('reviewed_sha', 'base_sha'):
        for name, value in {'null': None, 'number': 1, 'other': 'f' * 40, 'list': []}.items():
            add(f'D-field-{key}-{name}', 'D', exclude(), setup=json_text(keep(**{key: value})))
        add(f'D-field-{key}-missing', 'D', exclude(), setup=json_text(drop(key)))
    add('D-field-extra', 'D', exclude(), setup=json_text(keep(extra={'a': [1, 2.5, None]}, result='needs-review')))
    add('D-field-twice', 'D', exclude(), setup=json_text(lambda data: json.dumps(data).encode()[:-1] + b', "exclude_ere": ["last"]}'))
    add('D-field-twice-wrong-sha', 'D', exclude(), setup=json_text(lambda data: json.dumps(data).encode()[:-1] + b', "base_sha": "x"}'))
    # commit と、`HEAD`。
    add('D-base-missing', 'D', exclude(args=lambda w: {'b': 'f' * 40}), setup=json_text(keep(base_sha='f' * 40)))
    add('D-reviewed-missing', 'D', exclude(args=lambda w: {'d': 'f' * 40}), setup=json_text(keep(reviewed_sha='f' * 40)))
    add('D-reviewed-missing-added', 'D', exclude(args=lambda w: {'d': 'f' * 40}), setup=both(json_text(keep(reviewed_sha='f' * 40)), with_profile(INI)))
    add('D-oid-shape-reviewed', 'D', exclude(args=lambda w: {'d': 'x'}), setup=ready)
    add('D-oid-shape-base', 'D', exclude(args=lambda w: {'b': 'x'}), setup=ready)
    add('D-head-unborn', 'D', exclude(), setup=both(ready, lambda w: w.git('symbolic-ref', 'HEAD', 'refs/heads/none') and None))
    add('D-head-unborn-added', 'D', exclude(), setup=both(lambda w: previous(w), lambda w: w.git('symbolic-ref', 'HEAD', 'refs/heads/none') and None))
    add('D-head-elsewhere', 'D', exclude(), setup=both(ready, lambda w: w.git('update-ref', '--no-deref', 'HEAD', w.oid('base')) and None))
    # profile の値が、子の出力と ERE の変換で落ちない。
    values = {'line-separator': '"a\\u2028b"', 'next-line': '"a\\u0085b"', 'surrogate': '"\\ud800"', 'japanese': '日本語/*', 'star-star': '"**/x"', 'question': '"a?b"', 'dot': '"a.b"', 'plus': '"a+b(c)|d^e"', 'backslash': "'a\\b'",
              'bad-glob': '"a$b"', 'empty-glob': '""', 'slash-end': '"dir/"', 'slash-start': '"/top"', 'dash': '"--cwd"', 'space': '" a "', 'emoji': '"😀"', 'long': '"' + 'n' * 3000 + '"', 'no-break-space': '"a\\u00a0"'}
    for name, value in values.items():
        add(f'D-glob-{name}', 'D', exclude(), setup=both(with_profile(f'secret_paths:\n  - {value}\n'), ready))
    bad = {'not-yaml': 'a: [\n', 'not-list': 'secret_paths: x\n', 'twice': 'secret_paths: []\nsecret_paths: []\n'}
    for name, value in bad.items():
        add(f'D-profile-{name}', 'D', exclude(), setup=both(ready, with_profile(value)))
        add(f'D-profile-{name}-of-base', 'D', exclude(), setup=both(profiles(value, 'secret_paths: []\n'), ready))
    # `ere-timeout` の上限は、先に本物で動く機密指定の子にも掛かる。混んだ機械でもその子が終わる長さにする。
    stubs = {
        'secret-no-final-nul': dict(secret_stub="printf 'a'\n"), 'secret-empty': dict(secret_stub='exit 0\n'), 'secret-one-nul': dict(secret_stub="printf '\\0'\n"), 'secret-not-utf8': dict(secret_stub="printf 'a\\377\\0'\n", tool_stub='echo x\n'),
        'secret-twice': dict(secret_stub="printf 'a\\0a\\0b\\0'\n", tool_stub='echo "$3"\n'), 'secret-fails-with-output': dict(secret_stub="printf 'a\\0'\nexit 1\n"), 'secret-killed': dict(secret_stub='kill -KILL $$\n'),
        'secret-timeout': dict(secret_stub='exec sleep 20\n', contract={'TOOL_TIMEOUT': 1}, timeout=30), 'ere-timeout': dict(tool_stub='exec sleep 20\n', contract={'TOOL_TIMEOUT': 5}, timeout=30),
        'ere-empty': dict(tool_stub='exit 0\n'), 'ere-blank': dict(tool_stub='echo\n'), 'ere-two-lines': dict(tool_stub='echo a\necho b\n'), 'ere-fails': dict(tool_stub='echo a\nexit 1\n'), 'ere-no-newline': dict(tool_stub="printf 'a'\n"),
        'ere-not-utf8': dict(tool_stub="printf 'a\\377\\n'\n"), 'ere-carriage-return': dict(tool_stub="printf 'a\\r\\n'\n"), 'ere-form-feed': dict(tool_stub="printf 'a\\fb\\n'\n"), 'ere-information-separator': dict(tool_stub="printf 'a\\034b\\n'\n"),
        'ere-unit-separator': dict(tool_stub="printf 'a\\037b\\n'\n"), 'ere-bad': dict(tool_stub="echo '('\n"), 'ere-spaces': dict(tool_stub="echo ' a '\n"), 'ere-only-carriage-return': dict(tool_stub="printf '\\r'\n"),
        'ere-invalid-tail': dict(tool_stub="printf 'a\\360\\237\\n'\n")}
    for name, fields in stubs.items():
        add(f'D-stub-{name}', 'D', exclude(**fields), setup=lambda w: previous(w))
    # この原本の、`exclude` が読まない所。
    add('D-dirty-worktree', 'D', exclude(), setup=both(ready, lambda w: w.write('repo/a.txt', 'dirty\n') and None))
    add('D-ignores-exclude-ere-argument', 'D', exclude('--exclude-ere', 'x'), setup=ready)


# ---------------------------------------------------------------- 群 E(worktree)

def untracked(*names, content='x\n'):
    return lambda w: [w.write('repo/' + name, content) for name in names] and None


STATE_FILES = ('.claude/reviews/a.md', '.claude/grasp.md', '.claude/settings.local.json', '.claude/.understand-project-done')


def replace(name, make):
    """作業ツリーの `name` を消して、`make(path)` で作り直す。"""
    def setup(w):
        path = w.repo / name
        path.unlink()
        make(path)
    return setup


def swap_parent(w):
    """`sub` を外へ移し、同じ中身のフォルダへのリンクに替える。"""
    (w.repo / 'sub').rename(w.root / 'outside')
    os.symlink('../outside', w.repo / 'sub')


def grown(files, **kw):
    return lambda w: graph(w, triple(WORK, THEIRS, {**MERGED, **files}), **kw) and None


def group_e():
    unopened = ('.env.local',)
    e = lambda name, step=None, setup=None, **kw: add('E-' + name, 'E', step or worktree(unopened=unopened), setup=setup, hidden=lambda w: [SECRET_TEXT.strip().encode()], **kw)
    based = lambda **kw: worktree(args=lambda w: {'baseline': True, **{key: value(w) if callable(value) else value for key, value in kw.items()}}, unopened=unopened)
    e('clean')
    e('clean-raw', worktree(raw=True))
    e('clean-sha256', template='sha256')
    e('clean-baseline', based(), baseline)
    changes = {
        'content': lambda w: w.write('repo/a.txt', 'changed\n'), 'same-size': lambda w: w.write('repo/a.txt', 'b\n'), 'removed': lambda w: (w.repo / 'a.txt').unlink(), 'mode-added': lambda w: (w.repo / 'a.txt').chmod(0o755),
        'mode-lost': lambda w: (w.repo / 'run.sh').chmod(0o644), 'mode-group-only': lambda w: (w.repo / 'a.txt').chmod(0o654), 'mode-owner-only': lambda w: (w.repo / 'a.txt').chmod(0o744), 'touched': lambda w: os.utime(w.repo / 'a.txt', (1, 1)),
        'link-target': replace('link', lambda path: path.symlink_to('f.txt')), 'link-to-file': replace('link', lambda path: path.write_text('a.txt')), 'file-to-link': replace('a.txt', lambda path: path.symlink_to('f.txt')),
        'file-to-folder': replace('a.txt', lambda path: path.mkdir()), 'file-to-fifo': replace('a.txt', os.mkfifo), 'parent-is-link': swap_parent, 'parent-is-file': lambda w: ((w.repo / 'sub').rename(w.root / 'outside'), w.write('repo/sub', 'x')),
        'parent-missing': lambda w: (w.repo / 'sub').rename(w.root / 'outside'), 'several': lambda w: [w.write('repo/' + name, 'changed\n') for name in ('version.txt', 'a.txt', 'sub/old.txt', 'f.txt')],
        'secret-content': lambda w: w.write('repo/.env.local', 'changed\n'), 'secret-removed': lambda w: (w.repo / '.env.local').unlink(), 'secret-is-fifo': replace('.env.local', os.mkfifo),
        'ignored-file': untracked('x.log'), 'staged-content': lambda w: (w.write('repo/a.txt', 'changed\n'), w.git('add', 'a.txt')), 'staged-new': lambda w: (w.write('repo/new.txt', 'x\n'), w.git('add', 'new.txt')),
        'staged-removed': lambda w: w.git('rm', '-q', '--cached', 'a.txt'), 'staged-mode': lambda w: w.git('update-index', '--chmod=+x', 'a.txt'), 'intent-to-add': lambda w: (w.write('repo/new.txt', 'x\n'), w.git('add', '-N', 'new.txt')),
        'staged-then-restored': lambda w: (w.write('repo/a.txt', 'changed\n'), w.git('add', 'a.txt'), w.write('repo/a.txt', 'a\n')), 'conflict': lambda w: w.git('update-index', '--index-info', input=(
            f'0 {"0" * 40}\ta.txt\n' + ''.join(f'100644 {w.git("rev-parse", "HEAD:" + name).decode().strip()} {stage}\ta.txt\n' for stage, name in ((1, 'a.txt'), (2, 'f.txt'), (3, 'version.txt')))).encode()),
    }
    for name, change in changes.items():
        setup = lambda w, c=change: c(w) and None
        e(f'change-{name}', setup=setup)
        e(f'change-{name}-baseline', based(), both(setup, baseline))
        if name not in ('touched', 'mode-group-only', 'ignored-file', 'secret-is-fifo'):
            e(f'change-{name}-allowed', worktree('--allow-path', 'a.txt', args=lambda w: {'baseline': True}), both(setup, baseline))
    # 未追跡のパスと、状態のファイル。
    e('untracked', setup=untracked('new.txt', 'dir/x', '日本'))
    e('untracked-state-files', setup=untracked(*STATE_FILES, 'sub/.claude/reviews/b', '.claude/reviews2', '.claude/other', 'x.claude/grasp.md'))
    # 大小を無視する置き場(Mac)でもぶつからない名前にする(`Z` と `z/1` は、同時に作れない)。
    e('untracked-order', based(), both(untracked('b', 'a', 'Y', 'é', '\ue000', 'z/1', 'z-1'), baseline))
    e('untracked-known', based(), both(untracked('new.txt'), lambda w: baseline(w, untracked=['new.txt'])))
    e('untracked-new', based(), both(untracked('new.txt', 'other.txt'), lambda w: baseline(w, untracked=['new.txt'])))
    e('untracked-new-allowed', worktree('--allow-path', 'other.txt', args=lambda w: {'baseline': True}), both(untracked('new.txt', 'other.txt'), lambda w: baseline(w, untracked=['new.txt'])))
    e('untracked-gone', based(), lambda w: baseline(w, untracked=['gone.txt', 'also.txt', '日本']))
    e('untracked-gone-allowed', worktree('--allow-path', 'gone.txt', args=lambda w: {'baseline': True}), lambda w: baseline(w, untracked=['gone.txt']))
    e('untracked-secret', based(), both(untracked('.env.new', content=SECRET_TEXT), baseline))
    e('untracked-secret-allowed', worktree('--allow-path', '.env.new', args=lambda w: {'baseline': True}), both(untracked('.env.new', content=SECRET_TEXT), baseline))
    e('untracked-secret-known', based(), both(untracked('.env.new', content=SECRET_TEXT), lambda w: baseline(w, untracked=['.env.new'])))
    e('tracked-secret-allowed', worktree('--allow-path', '.env.local', args=lambda w: {'baseline': True}), both(lambda w: w.write('repo/.env.local', 'changed\n') and None, baseline))
    e('untracked-secret-no-baseline', setup=untracked('.env.new', content=SECRET_TEXT))
    e('baseline-duplicates', based(), both(untracked('n'), lambda w: baseline(w, untracked=['n', 'n'])))
    e('nested-repository', setup=lambda w: ((w.repo / 'nested').mkdir(), w.git('init', '-q', '--template=', cwd=w.repo / 'nested'), w.write('repo/nested/x', 'x')) and None)
    # 許すパス。
    for name, value in {'folder': 'sub', 'dot': './a.txt', 'empty': '', 'glob': '*', 'absolute': None, 'case': 'A.txt', 'not-utf8': '\udcff'}.items():
        e(f'allow-{name}', worktree('--allow-path', lambda w, v=value: str(w.repo / 'a.txt') if v is None else v, args=lambda w: {'baseline': True}),
          both(lambda w: (w.write('repo/a.txt', 'changed\n'), w.write('repo/sub/old.txt', 'changed\n')) and None, baseline))
    e('allow-twice', worktree('--allow-path', 'a.txt', '--allow-path=f.txt', args=lambda w: {'baseline': True}), both(lambda w: (w.write('repo/a.txt', 'c\n'), w.write('repo/f.txt', 'c\n')) and None, baseline))
    e('allow-without-baseline', worktree('--allow-path', 'a.txt'), lambda w: w.write('repo/a.txt', 'changed\n') and None)
    e('allow-is-not-opened', worktree('--allow-path', 'a.txt', args=lambda w: {'baseline': True}, unopened=('a.txt', '.env.local')), both(lambda w: w.write('repo/a.txt', 'changed\n') and None, baseline))
    # ブランチと HEAD。
    e('branch-other', worktree(args=lambda w: {'branch': 'main'}))
    e('branch-current-other', setup=lambda w: (w.git('update-ref', 'refs/heads/other', 'HEAD'), w.git('symbolic-ref', 'HEAD', 'refs/heads/other')) and None)
    e('branch-prefix', worktree(args=lambda w: {'branch': 'refs/heads/task/x'}))
    e('detached', setup=lambda w: w.write('repo/.git/HEAD', w.oid('merged') + '\n') and None)
    e('unborn', worktree(args=lambda w: {'branch': 'none'}), lambda w: w.git('symbolic-ref', 'HEAD', 'refs/heads/none') and None)
    e('head-other', worktree(args=lambda w: {'head': w.oid('work')}))
    e('head-shape', worktree(args=lambda w: {'head': 'HEAD'}))
    e('head-upper', worktree(args=lambda w: {'head': w.oid('merged').upper()}))
    names = {'slash-start': '/a', 'slash-end': 'a/', 'dot-end': 'a.', 'dots': 'a..b', 'at': 'a@{b', 'control': 'a\tb', 'delete': 'a\x7f', 'space': 'a b', 'tilde': 'a~', 'caret': 'a^', 'colon': 'a:b', 'question': 'a?', 'star': 'a*',
             'bracket': 'a[', 'backslash': 'a\\b', 'japanese': '日本', 'not-utf8': '\udcff', 'lock': 'a.lock', 'at-alone': '@', 'double-slash': 'a//b', 'dot-start': '.a', 'dash': 'a-', 'c1': 'a\x85b'}
    for name, value in names.items():
        e(f'branch-name-{name}', worktree(args=lambda w, v=value: {'branch': v}))
    e('branch-name-empty', worktree(args=lambda w: {'branch': ''}))
    e('merge-in-progress', setup=lambda w: w.write('repo/.git/MERGE_HEAD', w.oid('theirs') + '\n') and None)
    e('merge-head-broken', setup=lambda w: w.write('repo/.git/MERGE_HEAD', 'x\n') and None)
    e('merge-head-other', setup=lambda w: w.write('repo/.git/MERGE_HEAD', 'f' * 40 + '\n') and None)
    e('ere-bad', worktree(args=lambda w: {'exclude': ['(']}))
    e('ere-empty', worktree(args=lambda w: {'exclude': ['']}))
    e('ere-all', worktree(args=lambda w: {'exclude': ['.*']}, unopened=('a.txt', 'f.txt', '.env.local')), lambda w: w.write('repo/a.txt', 'changed\n') and None)
    # 基準のファイル。
    fields = {'head-other': dict(head='f' * 40), 'head-missing': dict(head=None), 'head-number': dict(head=1), 'ere-missing': dict(exclude_ere=None), 'ere-more': dict(exclude_ere=[EXCLUDE, 'x']), 'ere-empty': dict(exclude_ere=[]),
              'ere-string': dict(exclude_ere='x'), 'ere-odd': dict(exclude_ere=['\ud800']), 'untracked-missing': dict(untracked=None), 'untracked-string': dict(untracked='x'), 'untracked-number': dict(untracked=[1]),
              'untracked-odd': dict(untracked=['\ud800', 'nul\0']), 'extra': dict(extra=1)}
    for name, change in fields.items():
        e(f'baseline-{name}', based(), lambda w, c=change: baseline(w, **c))
    # 確かめの順: 作業ツリーの中身の違いは、基準の `untracked` の形より先。`head` と `exclude_ere` は、さらに先。
    dirty = lambda w: w.write('repo/a.txt', 'changed\n') and None
    e('order-content-before-untracked', based(), both(dirty, lambda w: baseline(w, untracked=1)))
    e('order-head-before-content', based(), both(dirty, lambda w: baseline(w, head='x', exclude_ere=1)))
    e('order-ere-before-content', based(), both(dirty, lambda w: baseline(w, exclude_ere=['x'], untracked=1)))
    e('order-staged-before-baseline', based(), both(lambda w: (w.write('repo/n', 'x'), w.git('add', 'n')) and None, lambda w: baseline(w, head='x')))
    e('baseline-sha-other', based(sha256='0' * 64), baseline)
    e('baseline-sha-shape', based(sha256='x'), baseline)
    e('baseline-missing', based(path=lambda w: w.root / 'none', sha256='0' * 64))
    e('baseline-relative', based(path='baseline.json'), baseline)
    e('baseline-relative-dotdot', based(path='home/../baseline.json'), baseline)
    e('baseline-link', based(path=lambda w: w.root / 'link.json'), both(baseline, lambda w: os.symlink('baseline.json', w.root / 'link.json')))
    e('baseline-parent-link', based(path=lambda w: w.root / 'here/baseline.json'), both(baseline, lambda w: os.symlink('.', w.root / 'here')))
    e('baseline-not-json', based(), lambda w: w.write('baseline.json', '{') and None)
    e('baseline-in-repository', based(path='repo/baseline.json', sha256=lambda w: w.sha(w.repo / 'baseline.json')), both(baseline, lambda w: w.baseline.rename(w.repo / 'baseline.json') and None))
    # 利用者の設定と、filter・改行の変換。中身は、git の filter を通さずに比べる。
    crlf = lambda w: (w.write('repo/a.txt', 'a\r\n'), w.write('repo/.git/info/attributes', 'a.txt text eol=crlf\n')) and None
    e('crlf', setup=crlf)
    e('crlf-baseline', based(), both(crlf, baseline))
    e('autocrlf', setup=lambda w: (w.git('config', 'core.autocrlf', 'true'), w.write('repo/a.txt', 'a\r\n')) and None)
    for key, value in {'core.filemode': 'false', 'core.symlinks': 'false', 'core.ignoreCase': 'true', 'status.showUntrackedFiles': 'no', 'status.relativePaths': 'false', 'core.quotePath': 'true', 'core.untrackedCache': 'true',
                       'core.precomposeUnicode': 'true', 'status.renames': 'copies', 'core.splitIndex': 'true', 'index.version': '4', 'core.trustctime': 'false', 'core.checkStat': 'minimal'}.items():
        e(f'config-{key}', setup=lambda w, k=key, v=value: w.git('config', k, v) and None)
        e(f'config-{key}-changed', setup=lambda w, k=key, v=value: (w.git('config', k, v), (w.repo / 'a.txt').chmod(0o755), w.write('repo/日本', 'x')) and None)
    e('global-ignore', setup=lambda w: (w.write('home/.config/git/ignore', 'ignored-here\n'), w.write('repo/ignored-here', 'x')) and None)
    e('info-exclude', setup=lambda w: (w.write('repo/.git/info/exclude', 'ignored-here\n'), w.write('repo/ignored-here', 'x')) and None)
    # いろいろな中身。
    e('gitlink', setup=grown({'module': ('160000', '1' * 40)}))
    e('gitlink-is-file', setup=both(grown({'module': ('160000', '1' * 40)}), lambda w: ((w.repo / 'module').rmdir(), w.write('repo/module', 'x')) and None))
    e('gitlink-baseline', based(), both(grown({'module': ('160000', '1' * 40)}), baseline))
    e('empty-file', setup=grown({'empty': ''}))
    e('empty-file-changed', setup=both(grown({'empty': ''}), lambda w: w.write('repo/empty', 'x') and None))
    e('sizes', setup=grown({f's{size}': b'x' * size for size in (54, 55, 56, 57, 63, 64, 65, 118, 119, 120, 127, 128, 129, 65535, 65536, 1048575, 1048577)}))
    e('sizes-sha256', setup=lambda w: graph(w, triple(WORK, THEIRS, {**MERGED, **{f's{size}': b'x' * size for size in (54, 55, 56, 64, 119, 120, 1048577)}}), algorithm='sha256') and None)
    e('names', setup=grown({name: name + '\n' for name in ('日本 語', 'a\nb', '"', '\\', ' ', 'é', ':(glob)x', '-dash', 'x/日/本')}))
    e('names-changed-order', setup=both(grown({name: 'x\n' for name in ('b', 'é', '\ue000', '\U00010000', 'z', 'A', 'd/x', 'd-x')}), lambda w: [w.write('repo/' + name, 'y') for name in ('b', 'é', '\ue000', '\U00010000', 'z', 'A', 'd/x', 'd-x')] and None))
    odd = {'odd\udcff': 'x\n', 'é': 'x\n', '\ue000': 'x\n', 'odd/\udc80x': 'x\n'}
    e('names-not-utf8', setup=grown(odd), odd_names=True)
    e('names-not-utf8-changed', setup=both(grown(odd), lambda w: [w.write('repo/' + name, 'y') for name in odd] and None), odd_names=True)
    e('names-not-utf8-untracked', based(), both(untracked(*odd), baseline), odd_names=True)
    e('names-not-utf8-secret', worktree(args=lambda w: {'exclude': ['odd']}, unopened=('odd\udcff', '\udc80x')), grown(odd), odd_names=True)
    e('absent-odd-names', setup=lambda w: (graph(w, triple(WORK, THEIRS, {**MERGED, **odd}), checkout=None), w.git('update-ref', 'HEAD', w.oid('merged')), w.git('read-tree', 'HEAD'), w.git('checkout-index', 'a.txt')) and None)
    limit = 64 * 1024 * 1024
    # 作業場所には、中身の無い(ブロックを使わない)大きなファイルを置く。写しと比べを速くするため。
    for name, size in (('at', limit), ('over', limit + 1)):
        e(f'{name}-limit', setup=both(grown({'big': bytes(size)}), lambda w, n=size: ((w.repo / 'big').unlink(), (w.repo / 'big').touch(), os.truncate(w.repo / 'big', n)) and None))
    e('small-limit-at', worktree(contract={'FILE_LIMIT': 5000}), grown({'g.txt': 'x' * 5000}))
    e('small-limit-over-by-one', worktree(contract={'FILE_LIMIT': 5000}), grown({'g.txt': 'x' * 5001}))
    e('small-limit-over', worktree(contract={'FILE_LIMIT': len(text()) - 1}))
    e('unreadable-file', worktree(lock=(('repo/a.txt', 0),)))
    e('unreadable-folder', worktree(lock=(('repo/sub', 0),)))
    e('no-search-folder', worktree(lock=(('repo/sub', 0o600),)))
    e('no-list-folder', worktree(lock=(('repo/sub', 0o300),)))
    e('unreadable-secret', worktree(lock=(('repo/.env.local', 0),), unopened=unopened))
    e('unreadable-root', worktree(lock=(('repo', 0o300),)))
    e('linked-worktree', worktree(args=lambda w: {'dir': w.root / 'linked', 'branch': 'side'}), lambda w: w.git('worktree', 'add', '-q', '-b', 'side', str(w.root / 'linked'), w.oid('merged')) and None)
    e('empty-tree', worktree(args=lambda w: {'head': w.oid('merged')}), lambda w: graph(w, [('merged', None, [], {})]) and None)
    e('git-folder', worktree(args=lambda w: {'dir': w.repo / '.git'}))
    e('bare', worktree(args=lambda w: {'dir': w.repo}), lambda w: w.git('config', 'core.bare', 'true') and None)
    e('sparse', setup=lambda w: (w.git('config', 'core.sparseCheckout', 'true'), w.write('repo/.git/info/sparse-checkout', '/a.txt\n'), w.git('read-tree', '-mu', 'HEAD')) and None)


# ---------------------------------------------------------------- 群 G(途中の変化)

def moves(path, content=b'a\n', link='f.txt'):
    """作業ツリーのファイル 1 つに起こす変化。`path` は `Work` から実際のパスを作る関数。"""
    return {
        'replaced': lambda w: [act('write', w.root / 'spare', data=content), act('rename', w.root / 'spare', to=path(w))], 'grown': lambda w: [act('append', path(w), data='more\n')], 'cut': lambda w: [act('write', path(w), data='')],
        'rewritten': lambda w: [act('write', path(w), data=content)], 'removed': lambda w: [act('remove', path(w))], 'chmod': lambda w: [act('chmod', path(w), mode=0o600)], 'touched': lambda w: [act('utime', path(w), mtime_ns=5)],
        'link': lambda w: [act('remove', path(w)), act('symlink', path(w), to=link)], 'fifo': lambda w: [act('remove', path(w)), act('mkfifo', path(w))], 'folder': lambda w: [act('remove', path(w)), act('mkdir', path(w))]}


def group_g():
    unopened = ('.env.local',)

    def g(name, step, setup=None):
        add('G-' + name, 'G', step, setup=setup, hidden=lambda w: [SECRET_TEXT.strip().encode()])
    # read_entry: 調べてから読み終わるまでの、呼出しの 1 つずつの前後。
    sites = [('stat', 'before', 1), ('stat', 'after', 1), ('open', 'before', 1), ('open', 'after', 1), ('fstat', 'after', 1), ('read', 'before', 1), ('read', 'after', 1), ('read', 'before', 2), ('fstat', 'before', 2), ('fstat', 'after', 2),
             ('stat', 'before', 2), ('stat', 'after', 2)]
    target = lambda w: w.repo / 'a.txt'
    for call, phase, n in sites:
        for change, actions in moves(target).items():
            g(f'entry-{call}-{phase}-{n}-{change}', worktree(unopened=unopened, at=lambda w, v=(call, phase, n), a=actions: [point(f'read_entry:{v[0]}', v[1], v[2], *a(w), subject='a.txt')]))
    for call, errors in {'stat': ('ENOENT', 'EACCES', 'EIO', 'ELOOP'), 'open': ('ENOENT', 'EACCES', 'ELOOP', 'EMFILE', 'EINTR'), 'fstat': ('EIO', 'ENOENT'), 'read': ('EIO', 'EISDIR')}.items():
        for name in errors:
            for n in (1, 2) if call in ('stat', 'fstat', 'read') else (1,):
                g(f'entry-{call}-fails-{name}-{n}', worktree(at=[point(f'read_entry:{call}', 'before', n, act('errno', name=name), subject='a.txt')]))
    for name in ('EINVAL', 'ENOENT', 'EIO'):
        g(f'entry-readlink-fails-{name}', worktree(at=[point('read_entry:readlink', 'before', 1, act('errno', name=name), subject='link')]))
    link = lambda w: w.repo / 'link'
    for name, actions in {'retargeted': lambda w: [act('remove', link(w)), act('symlink', link(w), to='f.txt')], 'file': lambda w: [act('remove', link(w)), act('write', link(w), data='a.txt')], 'removed': lambda w: [act('remove', link(w))]}.items():
        for phase in ('before', 'after'):
            g(f'entry-readlink-{phase}-{name}', worktree(at=lambda w, a=actions, p=phase: [point('read_entry:readlink', p, 1, *a(w), subject='link')]))
    # 親のフォルダの差し替え。どの段も、リンクをたどらない。
    parent = lambda w: w.repo / 'sub'
    parents = {
        'link': lambda w: [act('rename', parent(w), to=w.root / 'outside'), act('symlink', parent(w), to='../outside')], 'file': lambda w: [act('rename', parent(w), to=w.root / 'outside'), act('write', parent(w), data='x')],
        'gone': lambda w: [act('rename', parent(w), to=w.root / 'outside')], 'other-folder': lambda w: [act('rename', parent(w), to=w.root / 'outside'), act('mkdir', parent(w))], 'locked': lambda w: [act('chmod', parent(w), mode=0)]}
    for name, actions in parents.items():
        for phase in ('before', 'after'):
            g(f'parent-{phase}-{name}', worktree(unopened=unopened, at=lambda w, a=actions, p=phase: [point('open_parent:open', p, 1, *a(w), subject='sub')]))
    for name in ('ENOENT', 'EACCES', 'ELOOP', 'ENOTDIR'):
        g(f'parent-fails-{name}', worktree(at=[point('open_parent:open', 'before', 1, act('errno', name=name), subject='deep')]))
        g(f'root-fails-{name}', worktree(at=lambda w, n=name: [point('open_parent:open', 'before', 1, act('errno', name=n), subject=str(w.repo))]))
    # 機密のファイルは、途中で名前の先が変わっても開かない(除外は名前で決まる)。
    g('entry-becomes-link-to-secret', worktree(unopened=unopened, at=lambda w: [point('read_entry:stat', 'after', 1, act('remove', target(w)), act('symlink', target(w), to='.env.local'), subject='a.txt')]))
    # read_json_file(`--previous` と `--baseline`)。
    files = {'previous': (lambda w: w.previous, lambda at: exclude(at=at), ready), 'baseline': (lambda w: w.baseline, lambda at: worktree(args=lambda w: {'baseline': True}, at=at), baseline)}
    for label, (path, make, setup) in files.items():
        name = f'{label}.json'
        # 2 回目の読み取りは、1 回目が足りなかったときだけ起きる: 開いた後に縮め、読み足す前に戻すか、変える。
        for change, data in {'restored': lambda raw: raw, 'other': lambda raw: raw.replace(b'"', b' ', 1), 'longer': lambda raw: raw + b' ', 'half': lambda raw: raw[:20], 'empty': lambda raw: b''}.items():
            g(f'{label}-read-twice-{change}', make(lambda w, p=path, s=name, d=data: [point('read_json_file:fstat', 'after', 1, act('write', p(w), data=p(w).read_bytes()[:10]), subject=s),
                                                                                       point('read_json_file:read', 'before', 2, act('write', p(w), data=d(p(w).read_bytes())), subject=s)]), setup)
        for call, phase, n in sites[1:7] + sites[8:10]:
            for change, actions in moves(path, b'{}').items():
                if label == 'baseline' and (change in ('rewritten', 'folder', 'touched')):
                    continue
                g(f'{label}-{call}-{phase}-{n}-{change}', make(lambda w, v=(call, phase, n), a=actions, s=name: [point(f'read_json_file:{v[0]}', v[1], v[2], *a(w), subject=s)]), setup)
        for call, errors in {'stat': ('ENOENT', 'EACCES'), 'open': ('ELOOP', 'EACCES'), 'fstat': ('EIO',), 'read': ('EIO',)}.items():
            for error in errors:
                g(f'{label}-{call}-fails-{error}', make([point(f'read_json_file:{call}', 'before', 1, act('errno', name=error), subject=name)]), setup)
        g(f'{label}-parent-fails', make(lambda w: [point('read_json_file:open', 'before', 1, act('errno', name='EACCES'), subject=str(w.root))]), setup)
        # 開く直前に、読める別のファイルへのリンクに替わる。リンクをたどると、開けてしまい、後の照合の文(読取り前に変わった)になる。
        g(f'{label}-open-before-1-link-to-file', make(lambda w, p=path, s=name: [point('read_json_file:open', 'before', 1, act('write', w.root / 'spare', data='{}'), act('remove', p(w)), act('symlink', p(w), to='spare'), subject=s)]), setup)
        g(f'{label}-short-read', make(lambda w, p=path, s=name: [point('read_json_file:fstat', 'after', 1, act('write', p(w), data='{'), subject=s)]), setup)
    # git の起動の間に、参照・index・設定・profile が動く。
    ref = lambda w: w.repo / '.git/refs/heads/task/x'
    g('head-moves-after-check', worktree(at=lambda w: [point('run', 'after', 2, act('write', ref(w), data=w.oid('work') + '\n'), subject='rev-parse')]), lambda w: w.write('repo/.git/refs/heads/task/x', w.oid('merged') + '\n') and None)
    g('head-moves-before-tree', worktree(at=lambda w: [point('run', 'before', 1, act('write', ref(w), data=w.oid('work') + '\n'), subject='ls-tree')]), lambda w: w.write('repo/.git/refs/heads/task/x', w.oid('merged') + '\n') and None)
    g('merge-head-appears', worktree(at=lambda w: [point('run', 'before', 2, act('write', w.repo / '.git/MERGE_HEAD', data=w.oid('theirs') + '\n'), subject='rev-parse')]))
    g('merge-head-appears-late', worktree(at=lambda w: [point('run', 'after', 2, act('write', w.repo / '.git/MERGE_HEAD', data=w.oid('theirs') + '\n'), subject='rev-parse')]))
    g('file-changes-after-status', worktree(at=lambda w: [point('run', 'after', 1, act('write', target(w), data='late\n'), subject='status')]))
    g('file-appears-after-listing', worktree(args=lambda w: {'baseline': True}, at=lambda w: [point('run', 'after', 1, act('write', w.repo / 'late', data='late\n'), subject='ls-files')]), baseline)
    g('file-appears-before-listing', worktree(args=lambda w: {'baseline': True}, at=lambda w: [point('run', 'before', 1, act('write', w.repo / 'late', data='late\n'), subject='ls-files')]), baseline)
    g('config-changes-after-precheck', check(at=lambda w: [point('run', 'after', 1, act('append', w.repo / '.git/config', data='[diff]\n\texternal = false\n[color]\n\tui = always\n'), subject='diff-snapshot.sh')]))
    g('profile-appears-before-child', exclude(at=lambda w: [point('run', 'before', 1, act('mkdir', w.repo / '.claude'), act('write', w.repo / '.claude/project-profile.yml', data=INI), subject='secret-profiles.py')]), ready)
    g('profile-appears-after-child', exclude(at=lambda w: [point('run', 'after', 1, act('mkdir', w.repo / '.claude'), act('write', w.repo / '.claude/project-profile.yml', data=INI), subject='secret-profiles.py')]), ready)
    g('previous-changes-after-reading', exclude(at=lambda w: [point('run', 'before', 1, act('write', w.previous, data='{}'), subject='secret-profiles.py')]), ready)
    for call in ('rev-list', 'merge-base', 'diff-tree', 'diff', 'rev-parse'):
        for number in (1, 2) if call in ('diff-tree', 'diff', 'rev-parse') else (1,):
            g(f'git-cannot-start-check-{call}-{number}', check(at=[point('run', 'before', number, act('errno', name='EACCES'), subject=call)]))
    for call in ('symbolic-ref', 'diff-index', 'status', 'ls-files', 'ls-tree', 'rev-parse'):
        g(f'git-cannot-start-worktree-{call}', worktree(at=[point('run', 'before', 1, act('errno', name='ENOENT'), subject=call)]))
    g('secret-cannot-start', exclude(at=[point('run', 'before', 1, act('errno', name='ENOENT'), subject='secret-profiles.py')]), ready)
    g('ere-cannot-start', exclude(at=[point('run', 'before', 2, act('errno', name='ENOENT'), subject='diff-snapshot.sh')]), lambda w: previous(w))
    g('grep-cannot-start', check(at=[point('excluded_paths:run', 'before', 1, act('errno', name='ENOENT'))]))
    g('child-profile-replaced', exclude(at=lambda w: [point('current_profile_fd:lstat', 'after', 1, act('write', w.root / 'spare', data=INI), act('rename', w.root / 'spare', to=w.repo / '.claude/project-profile.yml'))]),
      both(ready, with_profile(INI)))


# ---------------------------------------------------------------- 群 H(止める所。ほかの群で届かない行)

def group_h():
    h = lambda name, step, setup=None, **kw: add('H-' + name, 'H', step, setup=setup, **kw)
    # git と grep が、想定の外の出力や終了値を返したとき。
    for words, label in ((' rev-list ', 'rev-list'), (' diff-tree ', 'diff-tree'), (' diff --text ', 'diff')):
        h(f'git-fails-{label}', check(rules=[rule('git', 1, words, 'exit', '1')]))
    for words, label in ((' diff-index ', 'diff-index'), (' status ', 'status'), (' ls-files ', 'ls-files'), (' ls-tree ', 'ls-tree'), ('--show-object-format', 'object-format'), (' symbolic-ref ', 'symbolic-ref'), ('--verify HEAD', 'head')):
        h(f'git-fails-{label}', worktree(rules=[rule('git', 1, words, 'exit', '128')]))
        h(f'git-killed-{label}', worktree(rules=[rule('git', 1, words, 'exec-exit', '137')]))
    for code in (1, 2, 128):
        h(f'merge-base-{code}', check(rules=[rule('git', 1, ' merge-base ', 'exit', str(code))]))
    h('merge-base-answers-with-1', check(rules=[rule('git', 1, ' merge-base ', 'exec-exit', '1')]))
    for code in (1, 2, 3):
        h(f'grep-{code}', check(rules=[rule('grep', 1, '', 'exit', str(code))]))
    h('grep-answers-with-2', check(rules=[rule('grep', 1, '', 'exec-exit', '2')]))
    for name, data in {'no-final-nul': b'f.txt', 'unknown': b'other\0', 'empty-name': b'\0', 'nothing': b'', 'not-utf8': b'\xff\0', 'known': b'f.txt\0', 'twice': b'f.txt\0f.txt\0'}.items():
        h(f'grep-output-{name}', check(rules=output(1, '', data, tool='grep')))
    outputs = {
        'rev-parse-not-utf8': (check, '^{commit}', b'\xff\n'), 'rev-parse-spaces': (check, '^{commit}', None), 'rev-list-empty': (check, ' rev-list ', b''), 'rev-list-not-utf8': (check, ' rev-list ', b'\xff'),
        'merge-base-not-utf8': (check, ' merge-base ', b'\xff'), 'diff-tree-odd-count': (check, ' diff-tree ', b'a\0'), 'diff-tree-no-final-nul': (check, ' diff-tree ', b':1 1 a b M\0f.txt'),
        'diff-tree-few-fields': (check, ' diff-tree ', b':100644\0f.txt\0'), 'diff-tree-not-utf8': (check, ' diff-tree ', b':\xff\0f.txt\0'), 'diff-tree-empty': (check, ' diff-tree ', b''),
        'diff-tree-colons': (check, ' diff-tree ', b':::100644 100644 a b M\0f.txt\0'), 'diff-tree-twice': (check, ' diff-tree ', b':1 1 a b M\0x\0:1 1 a c M\0x\0'),
        'diff-empty': (check, ' diff --text ', b''), 'diff-not-utf8': (check, ' diff --text ', b'\xff\n'),
        'status-short': (worktree, ' status ', b' M\0'), 'status-empty-path': (worktree, ' status ', b' M \0'), 'status-no-space': (worktree, ' status ', b' Mxa.txt\0'), 'status-no-final-nul': (worktree, ' status ', b' M a.txt'), 'status-empty-record': (worktree, ' status ', b'\0'),
        'status-four': (worktree, ' status ', b' M x\0'), 'status-not-utf8': (worktree, ' status ', b' M \xff\0'), 'ls-files-no-final-nul': (worktree, ' ls-files ', b'x'), 'ls-files-empty-name': (worktree, ' ls-files ', b'\0'),
        'ls-files-order': (worktree, ' ls-files ', b'b\0a\0b\0\xff\0'), 'ls-tree-few-fields': (worktree, ' ls-tree ', b'100644 blob\ta.txt\0'), 'ls-tree-many-fields': (worktree, ' ls-tree ', b'100644 blob a b\ta.txt\0'),
        'ls-tree-no-tab': (worktree, ' ls-tree ', b'100644 blob a\0'), 'ls-tree-not-utf8': (worktree, ' ls-tree ', b'100644 blob \xff\ta.txt\0'), 'ls-tree-empty-record': (worktree, ' ls-tree ', b'\0'),
        'ls-tree-no-final-nul': (worktree, ' ls-tree ', b'100644 blob a\ta.txt'), 'ls-tree-empty': (worktree, ' ls-tree ', b''), 'ls-tree-dotdot': (worktree, ' ls-tree ', b'100644 blob a\t../a.txt\0'),
        'ls-tree-absolute': (worktree, ' ls-tree ', b'100644 blob a\t/a.txt\0'), 'ls-tree-empty-part': (worktree, ' ls-tree ', b'100644 blob a\tsub//old.txt\0'), 'ls-tree-empty-path': (worktree, ' ls-tree ', b'100644 blob a\t\0'),
        'ls-tree-folder': (worktree, ' ls-tree ', b'040000 tree a\tsub\0'), 'object-format-other': (worktree, '--show-object-format', b'md5\n'), 'object-format-empty': (worktree, '--show-object-format', b''),
        'object-format-not-utf8': (worktree, '--show-object-format', b'\xff'), 'object-format-sha256': (worktree, '--show-object-format', b'sha256\n'), 'object-format-spaces': (worktree, '--show-object-format', '\u3000sha1\u2028'.encode()),
        'symbolic-ref-not-utf8': (worktree, ' symbolic-ref ', b'\xff'), 'symbolic-ref-spaces': (worktree, ' symbolic-ref ', '\u00a0refs/heads/task/x\u0085\n'.encode()), 'diff-index-output': (worktree, ' diff-index ', b'a.txt\0'),
        'head-not-utf8': (worktree, '--verify HEAD', b'\xff'), 'merge-head-empty': (worktree, 'MERGE_HEAD', b''),
    }
    for name, (make, words, data) in outputs.items():
        if data is None:
            h(name, make(rules=lambda w: output(1, '^{commit}', f'\u2003{w.oid("merged")}\u3000\n'.encode())))
        else:
            h(name, make(rules=output(1, words, data)))
    h('rev-list-unicode-spaces', check(rules=lambda w: output(1, ' rev-list ', '\u3000'.join((w.oid('merged'), w.oid('work'), w.oid('theirs'))).encode())))
    h('merge-base-unicode-spaces', check(rules=lambda w: output(1, ' merge-base ', f'\u2028{w.oid("base")}\u0085'.encode())))
    h('merge-base-information-separator', check(rules=lambda w: output(1, ' merge-base ', f'{w.oid("base")}\x1f{w.oid("base")}'.encode())))
    h('diff-tree-second-fails', check(rules=[rule('git', 2, ' diff-tree ', 'exit', '1')]))
    h('diff-tree-third-odd', check(rules=output(3, ' diff-tree ', b'a\0')))
    h('exclude-ls-tree-fails', exclude(rules=[rule('git', 2, ' ls-tree ', 'exit', '1')]), lambda w: previous(w))
    h('exclude-grep-fails', exclude(rules=[rule('grep', 1, '', 'exit', '2')]), lambda w: previous(w))
    h('exclude-head-fails', exclude(rules=[rule('git', 1, '--verify HEAD', 'exit', '1')]), ready)
    # 時間切れ。どの子も、上限を短くした値で確かめる。
    slow = dict(timeout=30)
    for name, words in {'rev-parse': '^{commit}', 'rev-list': ' rev-list ', 'merge-base': ' merge-base ', 'diff-tree': ' diff-tree ', 'diff': ' diff --text '}.items():
        h(f'timeout-git-{name}', check(rules=[rule('git', 1, words, 'sleep', '20')], contract={'GIT_TIMEOUT': 1.5}, **slow))
    h('timeout-git-status', worktree(rules=[rule('git', 1, ' status ', 'sleep', '20')], contract={'GIT_TIMEOUT': 1.5}, **slow))
    h('timeout-grep', check(rules=[rule('grep', 1, '', 'sleep', '20')], contract={'GREP_TIMEOUT': 1}, **slow))
    # 記録の包みは、親が R4V_PROBE_MAIN の番号の git にだけ規則を当てる。機密指定の子が起動する git にも当たるように、親の番号に替えてから
    # 包みへ進む git を、PATH の先頭に置く(exec なので、包みから見た親は変わらない)。眠る git は、記録を書き終えている。
    inner = lambda w: w.write('inner/git', f'#!/bin/sh\nR4V_PROBE_MAIN=$PPID exec "{w.slot.tools.bin}/git" "$@"\n', 0o755) and None
    h('timeout-secret-git', exclude(rules=[rule('git', 1, ' hash-object ', 'sleep', '20')], contract={'SECRET_GIT_TIMEOUT': 1.5}, env=lambda w: {'PATH': f'{w.root}/inner:{w.slot.tools.bin}:{tool_path()}'}, **slow), both(ready, inner))
    # JSON の書き出しの失敗。1 回目が失敗すると、もう 1 回書く。2 回とも失敗すれば、呼出履歴になる。
    for name, make in RUNS.items():
        h(f'emit-fails-{name}', make(at=[point('emit', 'before', 1, act('errno', name='EIO'))]), ready)
        h(f'emit-fails-twice-{name}', make(at=[point('emit', 'before', 1, act('errno', name='EIO')), point('emit', 'before', 2, act('errno', name='EPIPE'))], traceback='main'), ready)
        h(f'emit-fails-after-refusal-{name}', make(args=lambda w: {'dir': w.home}, at=[point('emit', 'before', 1, act('errno', name='EIO'))], traceback='main'), ready)
        h(f'print-fails-{name}', make(args=lambda w: {'dir': w.home}, at=[point('print', 'before', 1, act('errno', name='EIO'))], traceback='main'), ready)
    h('exclude-secret-overlap-emit-fails', exclude(at=[point('emit', 'before', 1, act('errno', name='EIO'))], traceback='main'),
      both(profiles(work={'.env.local': 'w\n'}, theirs={'.env.local': 't\n'}, merged={'.env.local': 'j\n'}), lambda w: previous(w)))


# ---------------------------------------------------------------- 群 I(起動と終わり方)

SIGINT_SITES = {
    'check': [('run', 'before', 1), ('run', 'after', 1), ('run', 'before', 3), ('run', 'after', 6), ('run', 'after', 11), ('excluded_paths:run', 'before', 1), ('excluded_paths:run', 'after', 1), ('emit', 'before', 1), ('emit', 'after', 1),
              ('main:return', 'before', 1)],
    'exclude': [('run', 'before', 1), ('run', 'after', 1), ('read_json_file:open', 'before', 1), ('read_json_file:open', 'after', 2), ('read_json_file:read', 'after', 1), ('read_json_file:fstat', 'after', 2), ('run', 'before', 3), ('run', 'after', 3),
                ('run', 'after', 4), ('excluded_paths:run', 'after', 1), ('emit', 'before', 1), ('emit', 'after', 1), ('main:return', 'before', 1)],
    'worktree': [('run', 'before', 1), ('run', 'after', 1), ('run', 'after', 5), ('run', 'after', 7), ('excluded_paths:run', 'before', 1), ('open_parent:open', 'before', 1), ('open_parent:open', 'after', 1), ('open_parent:open', 'after', 7),
                 ('read_entry:stat', 'before', 1), ('read_entry:open', 'before', 1), ('read_entry:open', 'after', 1), ('read_entry:read', 'before', 1), ('read_entry:read', 'after', 1), ('read_entry:fstat', 'after', 2), ('read_entry:readlink', 'after', 1),
                 ('emit', 'before', 1), ('emit', 'after', 1), ('main:return', 'before', 1)],
}
RACE_COUNT = 20


def group_i():
    i = lambda name, *steps, setup=ready, **kw: add('I-' + name, 'I', *steps, setup=setup, **kw)
    # `main:return` は、機密指定の子も自分で数える。本体の 1 回だけにするため、子を代わりの物にする。
    quiet = "printf '.env\\0.env.*\\0.dev.vars\\0'\n"
    for name, sites in SIGINT_SITES.items():
        make = RUNS[name]
        setup = (lambda w: previous(w)) if name == 'exclude' else None
        for site, phase, n in sites:
            i(f'sigint-{name}-{site.replace(":", "-")}-{phase}-{n}', make(secret_stub=quiet if name == 'exclude' and site == 'main:return' else None, check='signal', traceback='main', calls=False, at=[point(site, phase, n, act('sigint'))]), setup=setup)
        i(f'race-sigint-{name}', make(raw=True), setup=setup, races=RACE_COUNT)
        i(f'sigterm-{name}', make(calls=False, at=[point('run', 'after', 2, act('sigterm'))]), setup=setup)
        i(f'sigint-ignored-{name}', make(launch={'sigint': 'ignore'}, at=[point('run', 'after', 2, act('sigint'))]), setup=setup)
        # 子が動いている間の SIGINT(子が送る)。
        i(f'sigint-child-git-{name}', make(check='signal', traceback='run', calls=False, rules=[rule('git', 2, '', 'sigint', '0')]), setup=setup)
        i(f'sigint-child-precheck-{name}', make(check='signal', traceback='precheck', calls=False, stub='kill -INT $PPID\nexec sleep 3\n'), setup=setup)
        i(f'sigint-child-grep-{name}', make(check='signal', traceback='excluded_paths', calls=False, rules=[rule('grep', 1, '', 'sigint', '0')]), setup=setup)
    i('sigint-child-secret', exclude(check='signal', traceback='secret_globs', calls=False, secret_stub='kill -INT $PPID\nexec sleep 3\n'), setup=lambda w: previous(w))
    i('sigint-child-ere', exclude(check='signal', traceback='glob_to_ere', calls=False, tool_stub='kill -INT $PPID\nexec sleep 3\n'), setup=lambda w: previous(w))
    for name, make in RUNS.items():
        for stream in ('stdin', 'stdout', 'stderr'):
            i(f'closed-{stream}-{name}', make(raw=True, traceback='main' if stream == 'stdout' else None, launch={stream: 'close'}))
        i(f'closed-all-{name}', make(raw=True, launch={'stdin': 'close', 'stdout': 'close', 'stderr': 'close'}))
        i(f'closed-stderr-refused-{name}', make(args=lambda w: {'dir': w.home}, raw=True, launch={'stderr': 'close'}))
        i(f'closed-both-refused-{name}', make(args=lambda w: {'dir': w.home}, raw=True, launch={'stdout': 'close', 'stderr': 'close'}))
        i(f'pipe-stdin-{name}', make(raw=True, stdin=b'kept in the pipe\n'))
        i(f'stdout-pipe-closed-{name}', make(raw=True, launch={'stdout': 'pipe-closed'}))
        i(f'stdout-dir-{name}', make(raw=True, check='fatal', launch={'stdout': 'dir'}))
        i(f'stdout-full-{name}', make(raw=True, launch={'stdout': 'full'}), linux_only='/dev/full が無い')
        for mode in ('pipe-closed', 'full', 'dir'):
            only = {'linux_only': '/dev/full が無い'} if mode == 'full' else {}
            i(f'stderr-{mode}-refused-{name}', make(args=lambda w: {'dir': w.home}, raw=True, launch={'stderr': mode}), **only)
            i(f'stderr-{mode}-usage-{name}', Step([name], command=name, raw=True, launch={'stderr': mode}), **only)
            i(f'stdout-{mode}-help-{name}', Step([name, '-h'], command=name, raw=True, check='fatal' if mode == 'dir' else 'same', launch={'stdout': mode}), **only)
            i(f'unbuffered-{mode}-{name}', make(raw=True, env={'PYTHONUNBUFFERED': '1'}, traceback=None if mode == 'dir' else 'main', check='fatal' if mode == 'dir' else 'same', launch={'stdout': mode}), **only)
        i(f'unbuffered-{name}', make(raw=True, env={'PYTHONUNBUFFERED': '1'}))
        i(f'optimize-{name}', make(raw=True, env={'PYTHONOPTIMIZE': '1'}))
        for label, value in (('zero', '0'), ('five', '5'), ('random', 'random'), ('bad', 'abc'), ('negative', '-1'), ('big', '4294967296')):
            i(f'hashseed-{label}-{name}', make(raw=True, env={'PYTHONHASHSEED': value}, check='fatal' if label in ('bad', 'negative', 'big') else 'same'))
        for label, env in (('c', {'LC_ALL': 'C'}), ('posix', {'LC_ALL': 'POSIX'}), ('unset', {'LC_ALL': None}), ('empty', {'LC_ALL': ''}), ('lc-ctype-c', {'LC_ALL': None, 'LC_CTYPE': 'C'}), ('lang-c', {'LC_ALL': None, 'LANG': 'C'}),
                           ('coerce-off', {'LC_ALL': None, 'PYTHONCOERCECLOCALE': '0'})):
            i(f'locale-{label}-{name}', make(raw=True, env=env))
            i(f'locale-{label}-refused-{name}', make(args=lambda w: {'dir': w.home}, raw=True, env=env))
        # 今のフォルダが使えない起動。
        i(f'cwd-removed-{name}', make(raw=True, launch=lambda w: {'cwd': str(w.root / 'gone'), 'remove_cwd': True}), setup=both(ready, lambda w: (w.root / 'gone').mkdir()), linux_only='削除した今のフォルダの扱いが、Mac の OS で違う')
        # 権限 0 の作業場所と、権限 0 の親の下: 旧版は進み、Rust は事前検査の子(S3D の部品)が止まる。#593 が直ったら印を外す。
        # Mac の期待(流す前に固定し、run 52449033355 の 2 機種で一致した): Mac の `getcwd` は、今のフォルダか親を読めないと失敗する。旧版が起動する `diff-snapshot.sh` は事前検査の
        # 途中で止まり、旧版は 126 行の文で終了 1。R4V の `B-launch-unreadable-cwd`・`-parent` が、同じ子の同じ起動で、Mac の実測で止まった。
        # Rust の子も同じ理由で止まる。子の文はどちらの版も出さないので、両版は全バイト同じになる。包みなしの起動なので、型と行は残らない。
        for label, inner in (('cwd-unreadable', 'closed'), ('cwd-parent-unreadable', 'closed/inner')):
            i(f'{label}-{name}', make(raw=True, check='awaiting', calls=False, rust={**refusal(PRECHECK_TEXT), 'made': ['closed']}, launch=lambda w, p=inner: {'cwd': str(w.root / p), 'chmod': [[str(w.root / 'closed'), 0]]}),
              setup=both(ready, lambda w, p=inner: (w.root / p).mkdir(parents=True)), mac={'step': {'check': 'same', 'calls': True, 'rust': None}, 'wanted': foretold(name, PRECHECK_TEXT, made=['closed'])})
        i(f'extra-environment-{name}', make(raw=True, env={'A B': 'x', '日本': '値', 'EMPTY': '', 'GIT_TRACE2': '0'}))
    i('cwd-removed-relative-previous', exclude(raw=True, args=lambda w: {'path': 'previous.json'}, launch=lambda w: {'cwd': str(w.root / 'gone'), 'remove_cwd': True}), setup=both(ready, lambda w: (w.root / 'gone').mkdir()),
      linux_only='削除した今のフォルダの扱いが、Mac の OS で違う')
    i('cwd-removed-relative-dir', check(raw=True, traceback='main', args=lambda w: {'dir': '.'}, launch=lambda w: {'cwd': str(w.root / 'gone'), 'remove_cwd': True}), setup=lambda w: (w.root / 'gone').mkdir(), linux_only='削除した今のフォルダの扱いが、Mac の OS で違う')
    for label, value in (('zero', '0'), ('640', '640'), ('639', '639'), ('bad', 'x'), ('5000', '5000')):
        i(f'maxdigits-{label}', exclude(raw=True, env={'PYTHONINTMAXSTRDIGITS': value}, check='fatal' if label in ('639', 'bad') else 'same'), setup=json_text(b'{"a": ' + b'9' * 4500 + b'}'))
    # 8 KiB・64 KiB を超える 1 行と、8 KiB より短い 1 行(300 個で 6,356 バイト)。
    # 閉じたパイプへ短い 1 行を書く旧版は、行がパイプの `st_blksize` に収まれば終了 120、収まらなければ終了 0 になる。Linux は 4,096 なので 0、
    # Mac は 16,384 なので 120(run 52449033355 の 2 機種の実測と一致した)。
    kept = {'exit': 120, 'out': [], 'err': "Exception ignored in: <_io.TextIOWrapper name='<stdout>' mode='w' encoding='utf-8'>\nBrokenPipeError: [Errno 32] Broken pipe\n", 'type': None, 'line': None, 'made': []}
    for count in (300, 6000):
        many = lambda w, n=count: [w.write(f'repo/many/file-{number:06d}', '') for number in range(n)] and None
        i(f'long-output-{count}', worktree(raw=True), setup=many)
        i(f'long-output-{count}-pipe-closed', worktree(raw=True, traceback='main' if count == 6000 else None, launch={'stdout': 'pipe-closed'}), setup=many, mac={'wanted': kept} if count == 300 else None)
        i(f'long-output-{count}-full', worktree(raw=True, traceback='main' if count == 6000 else None, launch={'stdout': 'full'}), setup=many, linux_only='/dev/full が無い')


# ---------------------------------------------------------------- 群 J(相互読み)

def legacy_merge(secret=None):
    """旧版の `merge` を流し、その JSON を `--previous` に使う。origin は手元の裸のリポジトリで、URL の問いにだけ偽の git が答える。"""
    def setup(w):
        start = edited(BASE, {})
        work, theirs = {'f.txt': text({2: 'work 2'}), 'w.txt': 'w\n'}, {'f.txt': text({2: 'their 2'}), 't.txt': 't\n'}
        if secret:
            theirs['.claude/project-profile.yml'] = secret
        graph(w, triple(work, theirs, {'f.txt': text({2: 'both 2'}), 'w.txt': 'w\n', **{name: value for name, value in theirs.items() if name != 'f.txt'}}, start), checkout='work')
        origin = w.root / 'origin.git'
        w.git('clone', '-q', '--bare', str(w.repo), str(origin), cwd=w.root)
        w.git('update-ref', 'refs/heads/main', w.oid('theirs'), cwd=origin)
        w.git('remote', 'add', 'origin', str(origin))
        fake = w.write('fake/git', "#!/bin/sh\ncase \" $* \" in *' remote get-url '*) echo https://github.com/o/r.git; exit 0;; esac\nPATH=${PATH#*:} exec git \"$@\"\n", 0o755)
        person = {f'GIT_{role}_{key}': value for role in ('AUTHOR', 'COMMITTER') for key, value in (('NAME', 't'), ('EMAIL', 't@example.invalid'))}
        env = {**w.slot.git_env(), **person}
        done = subprocess.run([PY, '-B', str(LEGACY), 'merge', '--dir', str(w.repo), '--branch', 'task/x', '--reviewed-sha', w.oid('work'), '--base', 'main', '--repo', 'github.com/o/r', '--exclude-ere', EXCLUDE],
                                            env={**env, 'PATH': str(fake.parent) + ':' + env['PATH']}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=w.root)
        if done.returncode != 3:
            raise AssertionError(f'準備の旧版の merge が、衝突で止まっていない: {done.returncode} {done.stderr!r} {done.stdout!r}')
        w.previous.write_bytes(done.stdout)
        # 衝突を解いた commit(原本の `merged`)へ進める。
        w.git('update-ref', 'refs/heads/task/x', w.oid('merged'))
        (w.repo / '.git/MERGE_HEAD').unlink()
        w.git('reset', '-q', '--hard')
    return setup


def group_j():
    for name, profile, current in (('defaults', None, None), ('base-profile', INI, None), ('late-profile', None, 'secret_paths: ["*.pem", "w.txt"]\n')):
        add(f'J-merge-exclude-{name}', 'J', exclude(), setup=both(legacy_merge(profile), with_profile(current) if current else None))
    keep = lambda name: lambda w: w.write(name, w.last_out) and None
    dirty = untracked('mine.txt', '日本')
    for name, first, second in (('old-to-new', 'old', 'new'), ('new-to-old', 'new', 'old'), ('new-to-new', 'new', 'new')):
        based = lambda **kw: worktree(args=lambda w: {'baseline': True}, before=keep('baseline.json'), **kw)
        add(f'J-worktree-{name}', 'J', worktree(new_by=first), based(new_by=second), setup=dirty)
        add(f'J-worktree-{name}-odd-names', 'J', worktree(new_by=first), based(new_by=second), setup=untracked('odd\udcff', 'a\nb', '😀'), odd_names=True)
        grow = lambda w: (w.write('baseline.json', w.last_out), w.write('repo/late.txt', 'x')) and None
        add(f'J-worktree-{name}-late', 'J', worktree(new_by=first), worktree(args=lambda w: {'baseline': True}, before=grow, new_by=second), setup=dirty)
        # `exclude` の結果を、次の `exclude` の `--previous` にする。2 回目は、足す物が無い。
        chained = lambda w: (w.write('previous.json', w.last_out), w.write('repo/.claude/project-profile.yml', 'secret_paths: ["*.ini", "x\\u00e9"]\n')) and None
        add(f'J-exclude-{name}', 'J', exclude(new_by=first), exclude(before=chained, new_by=second), exclude(before=keep('previous.json'), new_by=first), setup=lambda w: previous(w, ['日本', '\ud800'], ['\ud800', 'x']))


def cases():
    from guard_f_cases import group_f
    CASES.clear()
    for build in (group_a, group_b, group_c, group_d, group_e, group_f, group_g, group_h, group_i, group_j):
        build()
    return list(CASES)
