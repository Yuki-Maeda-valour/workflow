"""R4V-1(#590)の場面: 群 A(素の起動)・B・C・D・E(`seal` の前まで)・F・G・H・I。

場面を足す・消すときは、`EXPECTED_COUNTS`・`expected/r4v1.json`(旧版の固定の期待)・`lines.json`(群 D の行の一覧)を直す。
"""
import json
import os
import re
import shutil

from harness import Case, DIFF_SNAPSHOT, EXCLUDE, PROBE_STUB, Step, act, apply, point
from repos import (CHANGES, TASK, commit, extra, external_args, init, json_bytes, seal_args, secret_values, start_args,
                   take_args)

EXPECTED_COUNTS = {'linux': {'A': 3388, 'B': 90, 'C': 67, 'D': 178, 'E': 327, 'F': 480, 'G': 81, 'H': 23, 'I': 143}, 'mac': {'A': 3388, 'B': 88, 'C': 67, 'D': 178, 'E': 327, 'F': 480, 'G': 81, 'H': 23, 'I': 137}}
# Mac の CI は 2 つのジョブで流す(2026-12-28 の管理担当の決定 A)。群 → thin・universal・both。`PART_OVERRIDES` は件の名前 → 同じ値。
PARTS = {'A': 'both', 'B': 'both', 'C': 'thin', 'D': 'universal', 'E': 'thin', 'F': 'universal', 'G': 'universal', 'H': 'universal', 'I': 'universal'}
PART_OVERRIDES = {}
EXPECTED_PART_COUNTS = {'linux': {'thin': 3872, 'universal': 4383}, 'mac': {'thin': 3870, 'universal': 4375}}
OK_STUB = 'exit 0\n'
# 旧版の `diff-snapshot.sh --git-env` が、git のほかに起動する道具。
GIT_ENV_TOOLS = ('mktemp', 'timeout', 'gtimeout', 'rm')
CASES = []


def add(name, group, *steps, **kw):
    CASES.append(Case(name, group, list(steps), **kw))


def start(*more, **kw):
    options = {key: kw.pop(key) for key in ('exclude', 'state', 'task', 'cwd_arg') if key in kw}
    if 'cwd_arg' in options:
        options['cwd'] = options.pop('cwd_arg')

    def args(w):
        values = {key: value(w) if callable(value) else value for key, value in options.items()}
        return w.start(*[m(w) if callable(m) else m for m in more], **values)
    return Step(args, **kw)


def take(*more, **kw):
    options = {key: kw.pop(key) for key in ('exclude', 'state', 'task', 'sha', 'start_state') if key in kw}
    return Step(lambda w: w.take(*[m(w) if callable(m) else m for m in more],
                                 **{key: value(w) if callable(value) else value for key, value in options.items()}), **kw)


def seal(*more, **kw):
    options = {key: kw.pop(key) for key in ('exclude', 'state', 'sha', 'reviews') if key in kw}
    return Step(lambda w: w.seal(*[m(w) if callable(m) else m for m in more],
                                 **{key: value(w) if callable(value) else value for key, value in options.items()}), **kw)


COMMAND_STEPS = {'start': (start, 'mini'), 'take': (take, 'mini-started'), 'seal': (seal, 'mini-taken')}


def rule(tool, n, text, action, value):
    return '\t'.join((tool, str(n), text, action, value))


def out_rule(tool, n, text, data):
    return rule(tool, n, text, 'out', data.hex())


# ---------------------------------------------------------------- 群 A(素の起動。まとめて流す分は args_cases.py)

def group_a():
    from args_cases import COMMANDS, required
    argvs = [('top', []), ('help', ['-h']), ('bogus', ['bogus']), ('odd', ['verify\udcff'])]
    for command in COMMANDS:
        argvs += [(f'{command}-help', [command, '-h']), (f'{command}-missing', [command]),
                  (f'{command}-odd', [command] + required(command) + ['--b\udcff'])]
    for name, argv in argvs:
        add(f'A-real-{name}', 'A', Step(argv, raw=True, env={'COLUMNS': '70'}, calls=False))
    for command in COMMANDS:
        add(f'A-parsed-{command}', 'A', Step([command] + required(command), contract={'ARGS': '1'}))
        add(f'A-optimize-{command}', 'A', Step([command, '-h'], raw=True, env={'PYTHONOPTIMIZE': '2'}))
    add('A-optimize-top', 'A', Step(['-h'], raw=True, env={'PYTHONOPTIMIZE': '2'}))
    add('A-timeout-parsed', 'A', Step(['run-checks'] + required('run-checks') + ['--timeout', '9' * 60], contract={'ARGS': '1'}))


# S3D の部品の不具合が直るのを待つ件(名前と Issue)。今は無い(#593 は直した)。待つ件は `check='awaiting'` の場面で、
# 名前がこの表と違えば不合格(印の付け忘れと外し忘れを止める)。
AWAITING_S3D_FIX = {}

# Mac だけの期待を持つ件(名前と理由)。旧版か Rust が Mac の OS で Linux と違う動きをする。場面の `mac` と同じ名前でなければ不合格。
# 終了値は Mac の旧版の実測(2026-12-27 の Intel Mac。run 52145169357)。`B-sigchld-*` の文と行は、その終了値と旧版の本文から決めた。
MAC_ONLY = {
    'B-launch-unreadable-cwd': 'Mac の旧版は終了 2 で止まる(Linux と違う)。ふつうの比べ',
    'B-launch-unreadable-parent': 'Mac の旧版は終了 2 で止まる(Linux と違う)。ふつうの比べ',
    'B-sigchld-git-fails': 'SIGCHLD を無視していても、旧版が子の失敗を見落とさない。ふつうの比べ',
    'B-sigchld-precheck-killed': 'SIGCHLD を無視していても、旧版が子の失敗を見落とさない。ふつうの比べ',
    'B-sigchld-precheck-refused': 'SIGCHLD を無視していても、旧版が子の失敗を見落とさない。ふつうの比べ',
}


# ---------------------------------------------------------------- 群 B(事前検査と起動の場面。境界の印は r4v2・r4v3)

def suspicious(w):
    """事前検査が承認を求める構成(clean の filter)。"""
    w.git('config', 'filter.x.clean', 'cat')
    w.write('repo/.gitattributes', '*.bin filter=x\n')


def refused(w):
    """事前検査が拒む構成(skip-worktree の印)。"""
    w.git('update-index', '--skip-worktree', 'source.txt')


def accept_value(w):
    import re
    import subprocess
    done = subprocess.run(['bash', str(DIFF_SNAPSHOT), '--cwd', str(w.repo), '--precheck'], env=w.slot.git_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    found = re.search('承認ダイジェスト: ([0-9a-f]{64})'.encode(), done.stdout + done.stderr)
    if not found:
        raise AssertionError(f'承認の値が出ない: {done.returncode} {done.stderr!r}')
    return found.group(1).decode()


def group_b():
    add('B-precheck-refused', 'B', start(), setup=refused)
    add('B-precheck-needs-accept', 'B', start(), setup=suspicious)
    add('B-precheck-accepted', 'B', start('--accept', accept_value), setup=suspicious)
    add('B-precheck-wrong-accept', 'B', start('--accept', '0' * 64), setup=suspicious)
    add('B-precheck-empty-accept', 'B', start('--accept', ''), setup=suspicious)
    add('B-precheck-not-repository', 'B', start(cwd_arg=lambda w: w.home))
    add('B-precheck-missing-cwd', 'B', start(cwd_arg=lambda w: w.root / 'nowhere'))
    add('B-precheck-subdirectory', 'B', start(cwd_arg=lambda w: w.repo / 'tasks'))
    # 事前検査の出力の読み方。
    stubs = {
        'environment': "printf 'GIT_CONFIG_COUNT=1\\0GIT_CONFIG_KEY_0=core.excludesFile\\0GIT_CONFIG_VALUE_0=/dev/null/x\\0'\n",
        'environment-equals': "printf 'GIT_CONFIG_COUNT=1\\0GIT_CONFIG_KEY_0=user.name\\0GIT_CONFIG_VALUE_0=a=b\\0'\n",
        'environment-empty': "printf 'GIT_CONFIG_COUNT=\\0'\n",
        'environment-newline': "printf 'GIT_CONFIG_COUNT\\n=1\\0'\n",
        'environment-unicode-digit': "printf 'GIT_CONFIG_KEY_\\331\\243=1\\0'\n",
        'environment-other': "printf 'PATH=/x\\0'\n",
        'environment-prefix': "printf 'XGIT_CONFIG_COUNT=1\\0'\n",
        'environment-no-equals': "printf 'GIT_CONFIG_COUNT\\0'\n",
        'environment-empty-token': "printf '\\0'\n",
        'environment-not-utf8': "printf 'GIT_CONFIG_COUNT=\\377\\0'\n",
        'no-final-nul': "printf 'GIT_CONFIG_COUNT=1'\n",
        'stderr-only': "echo note >&2\n",
        'refuse': "echo '  拒否した  ' >&2\nexit 3\n",
        'refuse-silent': "exit 1\n",
        'refuse-not-utf8': "printf 'a\\377\\360\\237b\\n' >&2\nexit 1\n",
        'refuse-with-output': "printf 'PATH=/x\\0'\necho no >&2\nexit 7\n",
        'refuse-spaces': "printf '\\n\\t\\343\\200\\200x y\\302\\240\\n\\v' >&2\nexit 1\n",
        'signal-term': "kill -TERM $$\n",
        'signal-kill': "kill -KILL $$\n",
        'big-output': "i=0\nwhile [ $i -lt 3000 ]; do printf 'GIT_CONFIG_VALUE_%d=%0100d\\0' $i 0; printf '%0100d\\n' 0 >&2; i=$((i+1)); done\n",
        'big-refuse': "i=0\nwhile [ $i -lt 2000 ]; do printf '%0100d\\n' $i; printf '%0100d\\n' $i >&2; i=$((i+1)); done\nexit 2\n",
        'grandchild-short': "( sleep 1; echo late >&2 ) &\nexit 4\n",
    }
    for name, text in stubs.items():
        add(f'B-stub-{name}', 'B', start(stub=text))
    add('B-stub-timeout', 'B', start(stub='exec sleep 20\n', contract={'PRECHECK_TIMEOUT': 1}, timeout=30))
    add('B-stub-timeout-partial', 'B', start(stub="echo partial\necho partial >&2\nexec sleep 20\n", contract={'PRECHECK_TIMEOUT': 1}, timeout=30))
    add('B-stub-timeout-ignores-term', 'B', start(stub="trap '' TERM\nsleep 2\nexit 0\n", contract={'PRECHECK_TIMEOUT': 1}, timeout=30))
    add('B-stub-grandchild-timeout', 'B', start(stub="sleep 4 &\nexit 0\n", contract={'PRECHECK_TIMEOUT': 1}, timeout=30))
    add('B-stub-accept-argument', 'B', start('--accept', 'x y', stub="for a in \"$@\"; do case \"$a\" in *diff-snapshot.sh) ;; *) printf '[%s]' \"$a\" >&2 ;; esac; done\nexit 1\n"))
    add('B-stub-reads-stdin', 'B', start(stub="cat >&2\nexit 1\n", stdin=b'from the pipe\n'))
    add('B-stub-leaves-stdin', 'B', start(stub="head -c 5 >&2 < /dev/null\nexit 0\n", stdin=b'untouched\n'))
    add('B-stub-inherits-environment', 'B', start(stub="printf '%s' \"$R4V_SAMPLE\" >&2\nexit 1\n", env={'R4V_SAMPLE': '値 1'}))
    add('B-stub-directory', 'B', start(stub="pwd >&2\nexit 1\n", cwd=lambda w: w.home))
    add('B-stub-descriptors', 'B', start(stub="for n in 3 4 5 6 7 8 9; do if ( : >&$n ) 2>/dev/null; then echo open $n >&2; fi; done\nexit 1\n"))
    add('B-stub-signals', 'B', start(stub="kill -PIPE $$\necho survived >&2\nexit 1\n"))
    # 起動の形。
    for stream in ('stdin', 'stdout', 'stderr'):
        add(f'B-launch-closed-{stream}', 'B', start(raw=True, launch={stream: 'close'}))
    add('B-launch-closed-all', 'B', start(raw=True, launch={'stdin': 'close', 'stdout': 'close', 'stderr': 'close'}))
    add('B-launch-closed-stdin-stub', 'B', start(raw=True, launch={'stdin': 'close'}, stub="if read x 2>/dev/null; then echo read; else echo none; fi >&2\nexit 1\n"))
    add('B-launch-pipe-stdin', 'B', start(stdin=b'kept in the pipe\n'))
    # 今のフォルダを取れないとき、Mac の旧版は事前検査で止まる(2026-12-29 の Intel Mac の実測。文は両版で同じ)。
    stopped = {'wanted': {'exit': 2, 'out': [], 'type': None, 'line': None, 'fields': [], 'made': ['closed']}}
    add('B-launch-unreadable-parent', 'B', start(raw=True, launch=lambda w: {'cwd': str(w.root / 'closed/inner'), 'chmod': [[str(w.root / 'closed'), 0]]}),
        setup=lambda w: (w.root / 'closed/inner').mkdir(parents=True), mac=stopped)
    add('B-launch-unreadable-cwd', 'B', start(raw=True, launch=lambda w: {'cwd': str(w.root / 'closed'), 'chmod': [[str(w.root / 'closed'), 0]]}),
        setup=lambda w: (w.root / 'closed').mkdir(), mac=stopped)
    # 相対の `--cwd`。道の途中に入れないときも、作業場所は使えて親の権限が 0 のときも、両版が同じ文で止まる(Linux)。
    relative = lambda w, cwd: ['start', '--cwd', cwd, '--state', str(w.start_state), '--exclude-ere', 'x', '--task-md', str(w.task)]
    add('B-launch-unreadable-parent-relative', 'B', Step(lambda w: relative(w, '../../repo'), raw=True,
                                                         launch=lambda w: {'cwd': str(w.root / 'closed/inner'), 'chmod': [[str(w.root / 'closed'), 0]]}),
        setup=lambda w: (w.root / 'closed/inner').mkdir(parents=True))
    add('B-launch-unreadable-parent-dot', 'B', Step(lambda w: relative(w, '.'), raw=True, launch=lambda w: {'cwd': str(w.repo), 'chmod': [[str(w.root), 0]]}))
    # 消えた今のフォルダ。旧版の bash 自身の行も、Rust が同じ文を出す。
    removed = {'raw': True, 'launch': lambda w: {'cwd': str(w.root / 'gone'), 'remove_cwd': True}}
    reason = '削除した今のフォルダの扱いが、Mac の OS で違う'
    add('B-launch-removed-cwd', 'B', start(**removed), setup=lambda w: (w.root / 'gone').mkdir(), linux_only=reason)
    add('B-launch-removed-cwd-relative', 'B', Step(lambda w: ['start', '--cwd', '.', '--state', str(w.start_state), '--exclude-ere', 'x', '--task-md', 'a.md'], stub=OK_STUB, **removed),
        setup=lambda w: (w.root / 'gone').mkdir(), linux_only=reason)
    # SIGCHLD を無視した起動。成功する流れは一致。子が失敗する 3 つは、旧版が見落とし、Rust は止まる(2026-12-27 に認めた)。
    ignoring = {'sigchld': 'ignore'}
    # 子へ渡る扱いも固定する: 旧版は無視のまま、Rust は既定(R4V-1 の単位の判断。2026-12-28。harness.check_sigchld)。
    passed = lambda *tools: {'old': {tool: 'ignore' for tool in tools}, 'new': {tool: 'default' for tool in tools}}
    usual = {tool: 'default' for tool in ('bash', 'git', 'grep')}
    for command, (step, template) in COMMAND_STEPS.items():
        add(f'B-sigchld-{command}', 'B', step(launch=ignoring, sigchld=passed('git', 'grep')), template=template)
        # 事前検査の子へ渡る扱いを、代わりの物(probe.c)が直に記録する。
        add(f'B-sigchld-measure-ignored-{command}', 'B', step(launch=ignoring, stub=PROBE_STUB, sigchld=passed('bash', 'git', 'grep')), template=template)
        add(f'B-sigchld-measure-default-{command}', 'B', step(launch={}, stub=PROBE_STUB, sigchld={'old': usual, 'new': usual}), template=template)
    # Mac では、無視したままでも旧版が子の失敗を受け取り、同じ文で止まる。差が無いので、ふつうの比べにする。
    noticed = lambda line, message, **ways: {
        'step': {'check': 'same', 'rust': None, 'sigchld': {'old': dict.fromkeys(ways, 'ignore'), 'new': ways}},
        'wanted': {'exit': 2, 'out': [], 'err': f'ERROR: {message}\n', 'type': 'GuardError', 'line': line, 'fields': [], 'made': []}}
    add('B-sigchld-precheck-refused', 'B', start(launch=ignoring, stub='echo no >&2\nexit 7\n', check='differ', sigchld=passed('git', 'grep') | {'new': {}},
                                                rust={'exit': 2, 'out': b'', 'err': 'ERROR: precheck が拒否した: no\n'.encode(), 'made': []}), mac=noticed(643, 'precheck が拒否した: no'))
    add('B-sigchld-precheck-killed', 'B', start(launch=ignoring, stub='kill -KILL $$\n', check='differ', sigchld=passed('git', 'grep') | {'new': {}},
                                               rust={'exit': 2, 'out': b'', 'err': 'ERROR: precheck が拒否した: \n'.encode(), 'made': []}), mac=noticed(643, 'precheck が拒否した: '))
    add('B-sigchld-git-fails', 'B', start(launch=ignoring, rules=[rule('git', 1, 'rev-parse --show-toplevel', 'exec-exit', '3')], check='differ', sigchld=passed('git', 'grep') | {'new': {'git': 'default'}},
                                         rust={'exit': 2, 'out': b'', 'err': 'ERROR: git rev-parse --show-toplevel が失敗\n'.encode(), 'made': []}),
        mac=noticed(238, 'git rev-parse --show-toplevel が失敗', git='default'))
    # `bash` か、隣の `do-task/scripts/diff-snapshot.sh` が無い配置。旧版は事前検査を動かせずに止まり、Rust は動く。Rust の結果は、
    # ふつうの配置の旧版と同じことまで確かめる(事前検査が通る物は同じ記録、拒む物は同じ文で止まって記録なし)。
    for layout in ('no-bash', 'no-script'):
        for command, (step, template) in COMMAND_STEPS.items():
            add(f'B-layout-{layout}-{command}', 'B', step(check='layout', layout=layout, reference=0), template=template)
            add(f'B-layout-{layout}-{command}-refused', 'B', step(check='layout', layout=layout, reference=2), template=template, setup=refused)
        add(f'B-layout-{layout}-needs-accept', 'B', start(check='layout', layout=layout, reference=2), setup=suspicious)
    # 実行物の差し替え・消失・権限の変化。Rust だけの条件。旧版は最後まで進む。
    guard = lambda w: str(w.slot.aux / 'exe/guard')
    slow = 'sleep 0\nexit 0\n'
    swaps = {
        'removed': lambda w: [act('remove', guard(w))],
        'chmod': lambda w: [act('chmod', guard(w), mode=0o700)],
        'touched': lambda w: [act('utime', guard(w), mtime_ns=1767225600000000000)],
        'renamed-over': lambda w: [act('write', guard(w) + '.new', data='#!/bin/sh\nexit 0\n'), act('chmod', guard(w) + '.new', mode=0o755),
                                   act('rename', guard(w) + '.new', to=guard(w))],
    }
    changed_text = 'ERROR: 自分の実行ファイルが起動の後に変わった\n'
    texts = {'removed': 'ERROR: 自分の実行ファイルを確かめられない: [Errno 2] No such file or directory\n'}
    for name, actions in swaps.items():
        for when, site in (('before-spawn', 'exe:before-spawn'), ('after-wait', 'exe:after-wait')):
            add(f'B-exe-{name}-{when}', 'B', start(copy_exe=True, stub=slow, check='differ', calls=False,
                                                  rust_at=lambda w, a=actions, s=site: [point(s, 'before', 1, *a(w))],
                                                  rust={'exit': 2, 'out': b'', 'err': re.escape(texts.get(name, changed_text).encode()), 'made': []}))
    # 事前検査が拒んだ回でも、先に実行物の変化で止まる(後で動く子の確かめでは代わりにならない所)。
    for name in ('touched', 'removed'):
        add(f'B-exe-{name}-after-wait-refused', 'B', start(copy_exe=True, stub='echo no >&2\nexit 7\n', check='differ', calls=False,
                                                          rust_at=lambda w, a=swaps[name]: [point('exe:after-wait', 'before', 1, *a(w))],
                                                          rust={'exit': 2, 'out': b'', 'err': re.escape(texts.get(name, changed_text).encode()), 'made': []}))
    add('B-exe-unchanged', 'B', start(copy_exe=True))


# ---------------------------------------------------------------- 群 C(正常)

def through(name, family='mini', *, group='C', start_more=(), take_more=(), seal_more=(), setup=None, env=None, exclude=None, take_exclude=None,
            lock=(), reviews=None, **kw):
    """start → take → seal を、3 回とも比べる。"""
    options = {'exclude': exclude} if exclude else {}
    later = {'exclude': take_exclude} if take_exclude else options

    def environment(w):
        return {**extra(family, w)[2], **(env(w) if callable(env) else env or {})}

    def expand(items, w):
        return [item(w) if callable(item) else item for item in items]
    add(name, group,
        Step(lambda w: start_args(family, w, *expand(start_more, w), **options), env=environment, lock=lock),
        Step(lambda w: take_args(family, w, *expand(take_more, w), **later), env=environment, lock=lock),
        Step(lambda w: seal_args(family, w, *expand(seal_more, w), **later, **({'reviews': reviews(w)} if reviews else {})), env=environment, lock=lock),
        template=family, setup=setup, **kw)


def odd_names(w):
    """UTF-8 でない名前・改行・並び順が生のバイトと文字番号で違う名前。"""
    folder = os.fsencode(str(w.repo))
    for name in (b'na\xff', b'na\xffb', b'na\xc3\xa9', b'na\xf0\x9f\x98\x80', b'na\xef\xbf\xbd', b'new\nline', b'tab\there', b'quote"\\', b'z\x01', b' space ', b'-dash'):
        with open(folder + b'/' + name, 'wb') as handle:
            handle.write(b'odd\n')
    os.symlink(b'na\xff', folder + b'/odd\xfelink')


def plain_odd_names(w):
    for name in ('new\nline', 'tab\there', 'quote"\\', ' space ', '-dash', '日本語.txt', 'é', '😀', '\uffee'):
        (w.repo / name).write_bytes(b'odd\n')


def locked_files(w):
    w.write('repo/.env.local', 'TOKEN=locked\n')
    w.write('repo/skip.log', 'locked\n')
    w.write('repo/.git/info/exclude', '*.log\n')


def quality_names(w):
    for name in ('lınt', 'ſpec', 'chec\u212a', 'LİNT', 'TEST', 'latest', 'lin', 'Makefile', 'makefile', 'MAKEFILE', 'scripts/run', '.github/x.yml', 'deep/tests/data/a',
                 'project-profile.yml', 'Cargo.toml', 'selftest', 'ﬁle'):
        w.write('repo/' + name, 'x\n')


def deep(w):
    path = w.repo
    for index in range(40):
        path = path / ('d%02d' % index)
    path.mkdir(parents=True)
    (path / 'leaf').write_text('leaf\n')


def sizes(w):
    for name, size in (('empty', 0), ('one', 1), ('mib', 1 << 20), ('mib-more', (1 << 20) + 1), ('two', (2 << 20) + 17)):
        (w.repo / name).write_bytes(b'a' * size)


def modes(w):
    for mode in (0o400, 0o444, 0o600, 0o755, 0o777, 0o4755, 0o2644, 0o1644):
        path = w.repo / ('mode-%04o' % mode)
        path.write_bytes(b'x\n')
        path.chmod(mode)
    (w.repo / 'sticky').mkdir()
    (w.repo / 'sticky').chmod(0o1777)


def sub_without_repository(w):
    """gitlink の先が、フォルダだけ(取り出していないサブモジュール)と、フォルダも無い物。"""
    (w.repo / 'empty-sub').mkdir()
    for name, digit in (('empty-sub', '1'), ('no-sub', '2')):
        w.git('update-index', '--add', '--cacheinfo', '160000,%s,%s' % (digit * 40, name))


def reviews_area(w):
    w.write('repo/.claude/reviews/snap.md', 'snapshot\n')
    w.write('repo/.claude/grasp.md', 'grasp\n')
    w.write('repo/.claude/settings.local.json', '{}\n')
    w.write('repo/.claude/.understand-project-done', '\n')
    w.write('repo/.claude/project-profile.yml', 'a: 1\n')
    w.write('repo/dir/.claude/grasp.md', 'inner\n')


def group_c():
    through('C-mini')
    through('C-full', 'full', hidden=secret_values)
    for family in ('configured', 'xdg', 'external', 'separate'):
        through(f'C-{family}', family)
    for phase in ('implementation', 'doc', 'hold'):
        name = '完了_guard.md' if phase == 'doc' else '進行中_guard.md'

        def prepare(w, name=name):
            if name != w.task.name:
                w.task.rename(w.task.with_name(name))
        md = lambda w, name=name: str(w.task.with_name(name))
        steps = [start('--task-md', md), take('--task-md', md, '--phase', phase)]
        if phase != 'hold':
            steps.append(seal())
        add(f'C-phase-{phase}', 'C', *steps, setup=prepare)
        add(f'C-phase-external-{phase}', 'C', Step(lambda w: start_args('external', w)), Step(lambda w, p=phase: take_args('external', w, '--phase', p)),
            template='external')
    through('C-reviewers', take_more=('--reviewer', 'zeta', '--reviewer', 'alpha', '--reviewer', 'zeta', '--reviewer', '日本', '--reviewer', '😀'))
    through('C-reviewer-empty', take_more=('--reviewer', ''))
    through('C-quality-path', 'full', start_more=('--quality-path', lambda w: str(w.repo / 'source.txt')),
            take_more=('--quality-path', lambda w: str(w.repo / 'second.txt'), '--quality-path', lambda w: str(w.repo / 'absent.txt')))
    through('C-quality-relative', start_more=('--quality-path', 'repo/source.txt'), take_more=('--quality-path', 'repo/source.txt'))
    through('C-quality-names', setup=quality_names)
    through('C-nested-roots', 'full', setup=lambda w: (init(w, w.repo / 'build/nested'), w.write('repo/build/nested/a.txt', 'a\n'), commit(w, w.repo / 'build/nested', 'n'))[0])
    through('C-gitlink-empty', setup=sub_without_repository)
    through('C-gitlink-secret', setup=lambda w: (w.git('update-index', '--add', '--cacheinfo', '160000,%s,.env.sub' % ('3' * 40)),
                                                 w.git('update-index', '--add', '--cacheinfo', '160000,%s,.env.dir' % ('4' * 40)), (w.repo / '.env.dir').mkdir())[0])
    through('C-odd-names', setup=odd_names, odd_names=True)
    through('C-plain-odd-names', setup=plain_odd_names)
    through('C-deep', setup=deep)
    through('C-sizes', setup=sizes)
    through('C-modes', setup=modes)
    through('C-links', setup=lambda w: [os.symlink(target, w.repo / name) for name, target in (
        ('dangling', 'nowhere'), ('outside', '/etc/hosts'), ('to-dir', 'tasks'), ('loop', 'loop'), ('日本', '日本語'), ('up', '../..'))][0])
    through('C-locked-secret', setup=locked_files, lock=(('repo/.env.local', 0), ('repo/skip.log', 0)), hidden=lambda w: [b'TOKEN='])
    through('C-secret-directory', setup=lambda w: w.write('repo/.env.d/deep/value', 'TOKEN=x\n') and None)
    through('C-tracked-ignored', setup=lambda w: (w.write('repo/kept.log', 'k\n'), w.git('add', '-f', 'kept.log'), w.git('commit', '-qm', 'log'), w.write('repo/.gitignore', '*.log\n'))[0] and None)
    through('C-control-in-ignored', setup=lambda w: (w.write('repo/.gitignore', 'build/\n'), w.write('repo/build/.gitignore', '*\n'), w.write('repo/build/.gitattributes', '* text\n'),
                                                    w.write('repo/build/x', 'x\n'))[0] and None)
    through('C-reviews-area', setup=reviews_area, reviews=lambda w: [w.repo / '.claude/reviews/snap.md', w.review])
    through('C-state-in-reviews', setup=lambda w: (w.repo / '.claude/reviews').mkdir(parents=True))
    add('C-states-in-reviews', 'C', start(state=lambda w: w.repo / '.claude/reviews/a-start'),
        take(state=lambda w: w.repo / '.claude/reviews/a', start_state=lambda w: w.repo / '.claude/reviews/a-start'),
        seal(state=lambda w: w.repo / '.claude/reviews/a'), setup=lambda w: (w.repo / '.claude/reviews').mkdir(parents=True))
    through('C-more-secrets', 'full', take_exclude=(EXCLUDE, r'(^|/)(package\.json|second\.txt)$'), hidden=secret_values)
    through('C-more-secret-ignore', 'full', take_exclude=(EXCLUDE, r'\.gitattributes$'))
    through('C-patterns', exclude=(EXCLUDE, 'a{2,}', r'[[:space:]]$', 'SOURCE\\.TXT'))
    through('C-review-empty-file', reviews=lambda w: [w.write('empty.md', ''), w.review, w.review])
    through('C-review-secret-outside', reviews=lambda w: [w.write('elsewhere/.env', 'outside\n')])
    add('C-no-ignore-files', 'C', start(), setup=lambda w: shutil.rmtree(w.repo / '.git/info'))
    add('C-ignore-link', 'C', start(), setup=lambda w: (w.write('home/real', '*.x\n'), (w.home / '.config/git').mkdir(parents=True), os.symlink(w.home / 'real', w.home / '.config/git/ignore'))[2])
    through('C-xdg-empty', env={'XDG_CONFIG_HOME': ''}, setup=lambda w: w.write('repo/git/ignore', '*.root\n') and None)
    through('C-xdg-relative', env={'XDG_CONFIG_HOME': 'conf'}, setup=lambda w: w.write('repo/conf/git/ignore', '*.root\n') and None)
    through('C-home-relative', env={'HOME': 'homes/me'}, setup=lambda w: w.write('repo/homes/me/.config/git/ignore', '*.root\n') and None)
    through('C-home-empty', env={'HOME': ''})
    through('C-excludesfile-home', 'configured', setup=lambda w: w.git('config', '--global', 'core.excludesFile', '~/ignore-file') and None)
    through('C-excludesfile-relative', 'configured', setup=lambda w: (w.git('config', '--global', 'core.excludesFile', 'local-ignore'), w.write('repo/local-ignore', '*.zz\n'))[0] and None)
    through('C-excludesfile-empty', 'configured', setup=lambda w: w.git('config', '--global', 'core.excludesFile', '') and None)
    through('C-excludesfile-missing', 'configured', setup=lambda w: (w.home / 'ignore-file').unlink())
    through('C-empty-arguments', start_more=('--task-root', '', '--task-body', '', '--accept', ''), take_more=('--task-root', '', '--task-body', '', '--accept', ''),
            seal_more=('--task-root', '', '--task-body', '', '--accept', ''))
    through('C-task-id-ignored', start_more=('--task-id', 'x', '--task-dir', 'y'), take_more=('--task-id', 'z'), seal_more=('--task-id', ''))
    # 外部の本文の指定の組。
    for name, first, later in (('no-dir', dict(task_dir=None), dict(task_id=None, task_dir=None)), ('same-later', {}, {}), ('dir-root', dict(task_dir='.'), dict(task_dir='.'))):
        add(f'C-external-{name}', 'C', Step(lambda w, k=first: w.start(*external_args(w, **k), task=False)),
            Step(lambda w, k=later: w.take(*external_args(w, **k), task=False)), Step(lambda w, k=later: w.seal(*external_args(w, **k))), template='external')
    add('C-home-registered', 'C', start(env={'HOME': None}, check='same'))
    unknown = re.escape('Traceback (most recent call last):\nRuntimeError: ホームの場所が分からない。`HOME` を設定すれば進める\n'.encode())
    for name, env in (('unknown', {'HOME': None}), ('unknown-xdg', {'HOME': None, 'XDG_CONFIG_HOME': '/nonexistent'})):
        add(f'C-home-{name}', 'C', start(env=env, contract={'NO_PASSWD': '1'}, check='differ', traceback='external_ignore',
                                        rust={'exit': 1, 'out': b'', 'err': unknown, 'made': []}))
    for name, value in (('tilde', '~'), ('tilde-user', '~nobody-such/x')):
        add(f'C-home-{name}', 'C', start(env={'HOME': value}, check='differ', traceback='external_ignore', rust={'exit': 1, 'out': b'', 'err': unknown, 'made': []}))
    # 続きの start・大きな index。
    through('C-many-files', setup=lambda w: ([w.write('repo/many/f%03d' % index, '%d\n' % index) for index in range(40)], w.git('add', '-A'))[1] and None)
    through('C-sha256-repository', setup=sha256_repository)
    add('C-unicode-root', 'C', *[Step(lambda w, c=command: moved(w, c)) for command in ('start', 'take', 'seal')], setup=lambda w: w.repo.rename(w.root / '日本 語'))
    add('C-linked-worktree', 'C', *[Step(lambda w, c=command: moved(w, c, 'linked')) for command in ('start', 'take', 'seal')],
        setup=lambda w: w.git('worktree', 'add', '-q', str(w.root / 'linked'), '-b', 'side') and None)
    add('C-relative-paths', 'C', *[Step(lambda w, c=command: [item.replace(str(w.root) + '/', '') for item in moved(w, c, 'repo')]) for command in ('start', 'take', 'seal')])
    add('C-relative-dot', 'C', *[Step(lambda w, c=command: [item.replace(str(w.repo), '.') for item in moved(w, c, 'repo')], cwd=lambda w: w.repo)
                                 for command in ('start', 'take', 'seal')])
    add('C-local-excludesfile', 'C', *[Step(lambda w, c=command: getattr(w, c)('--accept', accept_value(w))) for command in ('start', 'take', 'seal')],
        setup=lambda w: (w.write('home/ignore-file', '*.zz\n'), w.git('config', 'core.excludesFile', str(w.home / 'ignore-file')))[1] and None)
    through('C-detached-no-branch', setup=lambda w: w.git('checkout', '-q', '--detach') and None)
    through('C-worktree', setup=lambda w: (w.git('worktree', 'add', '-q', str(w.repo / 'wt'), '-b', 'side'))and None)


def moved(w, command, name='日本 語'):
    """リポジトリが `name` にある時の引数。"""
    args = getattr(w, command)(cwd=w.root / name)
    return [str(w.root / name / 'tasks/進行中_guard.md') if item == str(w.task) else item for item in args]


def sha256_repository(w):
    shutil.rmtree(w.repo / '.git')
    w.git('init', '-q', '-b', 'main', '--template=', '--object-format=sha256')
    (w.repo / '.git/info').mkdir()
    for key, value in (('user.name', 'tester'), ('user.email', 't@example.invalid')):
        w.git('config', key, value)
    commit(w, w.repo, 'base')


# ---------------------------------------------------------------- 群 E(変化の検出。`seal` の後は r4v2_cases)

TIMES = {
    'before-take': ('-started', 'take', False), 'during-take': ('-started', 'take', True),
    'before-seal': ('-taken', 'seal', False), 'during-seal': ('-taken', 'seal', True),
}


def changing_step(family, command, change, inside):
    build = {'take': take_args, 'seal': seal_args}[command]
    step = Step(lambda w: build(family, w), env=lambda w: extra(family, w)[2])
    if inside:
        # 変化の準備(git のオブジェクトを足すなど)は setup で済ませ、動作だけを JSON で渡す。
        step.at = lambda w: [point('current', 'before', 2, *json.loads((w.stage / 'actions.json').read_text()))]
    return step


def changing_setup(change, inside, later=None):
    def setup(w):
        actions = change(w)
        if inside:
            (w.stage / 'actions.json').write_text(json.dumps(actions))
        else:
            apply(actions)
    return setup


READ_SITES = {
    # 名前: (地点, 段, 回, 動作)。対象は source.txt。
    'fifo-before-open': ('stat', 'after', 1, lambda w, p: [act('remove', p), act('mkfifo', p)]),
    'link-before-open': ('stat', 'after', 1, lambda w, p: [act('remove', p), act('symlink', p, to='tasks')]),
    'removed-before-open': ('stat', 'after', 1, lambda w, p: [act('remove', p)]),
    'directory-before-open': ('stat', 'after', 1, lambda w, p: [act('remove', p), act('mkdir', p)]),
    'content-before-open': ('stat', 'after', 1, lambda w, p: [act('write', p, data='BASE\n')]),
    'replaced-before-open': ('stat', 'after', 1, lambda w, p: [act('rename', w.stage / 'other', to=p)]),
    'mode-before-open': ('open', 'before', 1, lambda w, p: [act('chmod', p, mode=0o600)]),
    'mtime-before-open': ('open', 'before', 1, lambda w, p: [act('utime', p, mtime_ns=1)]),
    'content-after-open': ('open', 'after', 1, lambda w, p: [act('write', p, data='BASE\n')]),
    'replaced-after-open': ('open', 'after', 1, lambda w, p: [act('rename', w.stage / 'other', to=p)]),
    'appended-after-open': ('open', 'after', 1, lambda w, p: [act('append', p, data='more\n')]),
    'grows-after-check': ('fstat', 'after', 1, lambda w, p: [act('append', p, data='more\n')]),
    'grows-while-reading': ('read', 'after', 1, lambda w, p: [act('append', p, data='x')]),
    'shrinks-after-check': ('fstat', 'after', 1, lambda w, p: [act('write', p, data='b')]),
    'emptied-after-check': ('fstat', 'after', 1, lambda w, p: [act('write', p, data='')]),
    'content-after-check': ('fstat', 'after', 1, lambda w, p: [act('write', p, data='BASE\n')]),
    'content-while-reading': ('read', 'after', 1, lambda w, p: [act('write', p, data='BASE\n')]),
    'mode-while-reading': ('read', 'after', 1, lambda w, p: [act('chmod', p, mode=0o600)]),
    'mtime-while-reading': ('read', 'after', 1, lambda w, p: [act('utime', p, mtime_ns=1)]),
    'removed-after-read': ('read', 'after', 2, lambda w, p: [act('remove', p)]),
    'replaced-after-read': ('fstat', 'after', 2, lambda w, p: [act('rename', w.stage / 'other', to=p)]),
    'link-after-read': ('fstat', 'after', 2, lambda w, p: [act('rename', p, to=str(p) + '.old'), act('symlink', p, to='source.txt.old')]),
    'removed-before-name': ('stat', 'before', 2, lambda w, p: [act('remove', p)]),
    'time-limit': ('read', 'before', 1, lambda w, p: [act('clock', add=16)]),
    'time-limit-later': ('read', 'after', 1, lambda w, p: [act('clock', add=16)]),
    'time-within': ('read', 'before', 1, lambda w, p: [act('clock', add=5)]),
    'error-stat': ('stat', 'before', 1, lambda w, p: [act('errno', name='EIO')]),
    'error-open': ('open', 'before', 1, lambda w, p: [act('errno', name='EMFILE')]),
    'error-read': ('read', 'before', 1, lambda w, p: [act('errno', name='EIO')]),
    'error-fstat': ('fstat', 'before', 2, lambda w, p: [act('errno', name='EIO')]),
}


def staged_other(w):
    w.write('stage/other', 'base\n')
    w.write('repo/tasks/keep.txt', 'keep\n')


def group_e():
    for time_name, (suffix, command, inside) in TIMES.items():
        for name, (family, change) in CHANGES.items():
            add(f'E-{time_name}-{name}', 'E', changing_step(family, command, change, inside), template=family + suffix,
                setup=changing_setup(change, inside), hidden=secret_values if family == 'full' else None)
    for name, (site, phase, n, actions) in READ_SITES.items():
        add(f'E-reading-{name}', 'E', start(at=lambda w, v=(site, phase, n, actions): [
            point('read_regular:' + v[0], v[1], v[2], *v[3](w, w.repo / 'source.txt'), subject=w.repo / 'source.txt')], timeout=40), setup=staged_other)
    # 親フォルダの差し替え(tasks/keep.txt を読んでいる間)。
    folder = lambda w: w.repo / 'tasks'
    target = lambda w: w.repo / 'tasks/keep.txt'

    def swap(w):
        return [act('rename', folder(w), to=w.root / 'away'), act('rename', w.stage / 'tasks', to=folder(w))]

    def swap_link(w):
        return [act('rename', folder(w), to=w.root / 'away'), act('symlink', folder(w), to=w.root / 'away')]

    def prepare(w):
        staged_other(w)
        shutil.copytree(folder(w), w.stage / 'tasks')
    for name, actions in (('replaced', swap), ('link', swap_link), ('gone', lambda w: [act('rename', folder(w), to=w.root / 'away')])):
        for when, site, phase, n in (('named', 'read_regular:stat', 'after', 2), ('reading', 'read_regular:read', 'after', 1), ('before', 'read_regular', 'before', 1)):
            add(f'E-parent-{name}-{when}', 'E', start(at=lambda w, v=(site, phase, n, actions): [point(v[0], v[1], v[2], *v[3](w), subject=target(w))]), setup=prepare)
    # 走査の途中。
    walking = {
        'vanish-listed': ('safe_lstat', 'before', 1, lambda w, p: [act('remove', p)]),
        'vanish-entry': ('safe_lstat', 'before', 2, lambda w, p: [act('remove', p)]),
        'fifo-entry': ('safe_lstat', 'before', 2, lambda w, p: [act('remove', p), act('mkfifo', p)]),
        'directory-entry': ('safe_lstat', 'before', 2, lambda w, p: [act('remove', p), act('mkdir', p)]),
        'link-entry': ('safe_lstat', 'before', 2, lambda w, p: [act('remove', p), act('symlink', p, to='x')]),
        'vanish-read': ('read_regular', 'before', 1, lambda w, p: [act('remove', p)]),
    }
    for name, (site, phase, n, actions) in walking.items():
        add(f'E-walk-{name}', 'E', start(at=lambda w, v=(site, phase, n, actions): [
            point(v[0], v[1], v[2], *v[3](w, w.repo / 'source.txt'), subject=w.repo / 'source.txt')]))
    linked = lambda w: os.symlink('source.txt', w.repo / 'link')
    add('E-walk-link-vanish', 'E', start(at=lambda w: [point('safe_readlink', 'before', 1, act('remove', w.repo / 'link'), subject=w.repo / 'link')]), setup=linked)
    add('E-walk-link-to-file', 'E', start(at=lambda w: [point('safe_readlink', 'before', 1, act('remove', w.repo / 'link'), act('write', w.repo / 'link', data='x'),
                                                             subject=w.repo / 'link')]), setup=linked)
    add('E-walk-folder-vanish', 'E', start(at=lambda w: [point('walk:scandir', 'before', 2, act('rename', w.repo / 'dir', to=w.root / 'moved'))]),
        setup=lambda w: w.write('repo/dir/a', 'a\n') and None)
    add('E-walk-folder-link', 'E', start(at=lambda w: [point('open_directory', 'before', 1, act('rename', w.repo / 'dir', to=w.root / 'moved'),
                                                            act('symlink', w.repo / 'dir', to=w.root / 'moved'), subject=w.repo / 'dir')]),
        setup=lambda w: w.write('repo/dir/a', 'a\n') and None)
    add('E-walk-late-file', 'E', start(at=lambda w: [point('walk:scandir', 'after', 1, act('write', w.repo / 'late', data='late\n'))]))
    # 外部の無視の規則・タスク・レビュー入力・記録の、読む間の変化。
    add('E-reading-ignore-vanish', 'E', start(at=lambda w: [point('read_regular', 'before', 1, act('remove', w.home / '.config/git/ignore'), subject=w.home / '.config/git/ignore')]),
        template='full')
    add('E-reading-review', 'E', seal(at=lambda w: [point('read_regular:read', 'after', 1, act('append', w.review, data='x'), subject=w.review)]), template='mini-taken')
    add('E-reading-start', 'E', take(at=lambda w: [point('read_regular:read', 'after', 1, act('append', w.start_state / 'start.json', data=' '), subject=w.start_state / 'start.json')]),
        template='mini-started')
    add('E-reading-manifest', 'E', seal(at=lambda w: [point('read_regular:fstat', 'after', 1, act('append', w.state / 'manifest.json', data=' '), subject=w.state / 'manifest.json')]),
        template='mini-taken')
    add('E-secret-not-read', 'E', start(at=None, lock=(('repo/.env', 0), ('repo/.env.local', 0), ('repo/build/out.log', 0))), template='full')


# ---------------------------------------------------------------- 群 D(止める所)

def group_d():
    d = lambda name, *steps, **kw: add('D-' + name, 'D', *steps, **kw)
    # 58〜166: 安全な読み書き
    d('review-dotdot', seal(reviews=lambda w: [w.root / 'stage/../review.md']), template='mini-taken')
    d('task-missing', start('--task-md', lambda w: str(w.repo / 'tasks/無い.md')))
    d('task-is-directory', start('--task-md', lambda w: str(w.repo / 'tasks')))
    d('task-is-link', start('--task-md', lambda w: str(w.repo / 'tasks/完了_link.md')), setup=lambda w: os.symlink('進行中_guard.md', w.repo / 'tasks/完了_link.md'))
    d('review-is-directory', seal(reviews=lambda w: [w.home]), template='mini-taken')
    d('review-missing', seal(reviews=lambda w: [w.root / 'none.md']), template='mini-taken')
    d('review-is-link', seal(reviews=lambda w: [w.root / 'to-review']), template='mini-taken', setup=lambda w: os.symlink('review.md', w.root / 'to-review'))
    d('review-parent-link', seal(reviews=lambda w: [w.root / 'to-dir/a.md']), template='mini-taken',
      setup=lambda w: (w.write('real/a.md', 'a\n'), os.symlink('real', w.root / 'to-dir'))[1])
    d('review-unreadable', seal(lock=(('review.md', 0),)), template='mini-taken')

    def sparse(size):
        def make(w):
            with open(w.repo / 'big', 'wb') as handle:
                handle.truncate(size)
        return make
    d('file-over-limit', start(), setup=sparse(64 * 1024 * 1024 + 1))
    d('file-over-small-limit', start(contract={'MAX_FILE_BYTES': 1000}), setup=lambda w: w.write('repo/k', b'a' * 1001) and None)
    d('file-at-small-limit', start(contract={'MAX_FILE_BYTES': 40000}), setup=lambda w: w.write('repo/k', b'a' * 40000) and None)
    d('read-time-limit', start(contract={'MAX_READ_SECONDS': -1}))
    d('start-over-limit', start(contract={'MAX_FILE_BYTES': 1500}))
    d('state-over-limit', take(contract={'MAX_FILE_BYTES': lambda w: (w.start_state / 'start.json').stat().st_size + 50}), template='mini-started')
    # 200〜214: git に渡す組が作れない環境と、渡された組の続きの番号。
    given = {'word': {'GIT_CONFIG_COUNT': 'x'}, 'minus': {'GIT_CONFIG_COUNT': '-1'}, 'empty': {'GIT_CONFIG_COUNT': ''}, 'zero': {'GIT_CONFIG_COUNT': '0'}, 'no-key': {'GIT_CONFIG_COUNT': '1'},
             'one': {'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'r4v.x', 'GIT_CONFIG_VALUE_0': 'y'}, 'hook': {'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'hook.r4v.command', 'GIT_CONFIG_VALUE_0': 'true'}}
    for name, values in given.items():
        d(f'git-env-{name}', start(env=values))
    d('git-env-no-tmpdir', start(env=lambda w: {'TMPDIR': str(w.root / 'missing')}))
    d('git-env-hook-configured', start(), setup=lambda w: w.git('config', 'hook.r4v.command', 'true') and None)
    # 169〜262: git と grep
    empty_path = lambda w: {'PATH': str(w.slot.aux / 'stub')}
    d('git-missing', start(stub=OK_STUB, env=empty_path))
    # 旧版の補助が起動する道具(`GIT_ENV_TOOLS`)まで無いときは、旧版だけが先に止まる(2026-11-11 23:19 の決定)。
    only_git = lambda w: os.symlink(w.slot.tools.bin / 'git', w.stage / 'git')
    stage_path = lambda w: {'PATH': str(w.slot.aux / 'stub') + ':' + str(w.stage)}
    d('grep-missing', start(stub=OK_STUB, env=stage_path),
      setup=lambda w: (only_git(w), [os.symlink(shutil.which(name), w.stage / name) for name in GIT_ENV_TOOLS if shutil.which(name)])[0])
    d('helper-tools-missing', start(stub=OK_STUB, env=stage_path, check='differ', calls=False, rust={'exit': 2, 'out': b'', 'err': 'ERROR: 機密除外 ERE を実行できない\n'.encode(), 'made': []}), setup=only_git)
    d('git-timeout', start(rules=[rule('git', 1, 'rev-parse HEAD', 'sleep', '20')], contract={'CHILD_TIMEOUT': 1}, timeout=40, reach=True))
    d('grep-timeout', start(rules=[rule('grep', 2, '', 'sleep', '20')], contract={'CHILD_TIMEOUT': 1}, timeout=40, reach=True))
    failing = {'toplevel': 'rev-parse --show-toplevel', 'head': 'rev-parse HEAD', 'others': 'ls-files -o --exclude-standard', 'ignored': 'ls-files -o --ignored',
               'stage': 'ls-files --stage', 'tree': 'ls-tree -r', 'object': 'hash-object --stdin', 'exclude-path': 'rev-parse --git-path', 'config': 'config --path'}
    for name, text in failing.items():
        d(f'git-fails-{name}', start(rules=[rule('git', 1, text, 'exit', '3')]))
    d('git-config-exit-1', start(rules=[rule('git', 1, 'config --path', 'exit', '1')]))
    d('git-second-fails', start(rules=[rule('git', 2, 'ls-files -o --ignored', 'exit', '128')]))
    d('git-killed', start(rules=[rule('git', 1, 'rev-parse HEAD', 'exec-exit', '255')]))
    d('unborn-head', start(), setup=lambda w: w.write('repo/.git/HEAD', 'ref: refs/heads/none\n') and None)
    d('grep-exit-2', start(rules=[rule('grep', 3, '', 'exit', '2')]))
    d('pattern-broken', start(exclude=('(',)))
    d('pattern-joined', start(exclude=('a)|(b',)))
    d('pattern-empty', start(exclude=('',)))
    d('pattern-newline', start(exclude=('zzz\nyyy',)))
    d('grep-no-nul', start(rules=[out_rule('grep', 2, '', b'a')]))
    d('grep-unknown', start(rules=[out_rule('grep', 2, '', b'zz\0')]))
    d('grep-bad-path', start(rules=[out_rule('grep', 2, '', b'/abs\0')]))
    d('root-elsewhere', start(rules=[out_rule('git', 1, 'rev-parse --show-toplevel', b'/usr\n')]))
    d('root-parent', start(rules=lambda w: [out_rule('git', 1, 'rev-parse --show-toplevel', os.fsencode(str(w.root)) + b'\n')]))
    d('root-not-utf8', start(rules=[out_rule('git', 1, 'rev-parse --show-toplevel', b'/\xff\n')]))
    d('root-empty', start(rules=[out_rule('git', 1, 'rev-parse --show-toplevel', b'')]))
    # 198〜238: パス
    d('quality-outside', start('--quality-path', lambda w: str(w.root / 'review.md')))
    d('quality-dotdot', start('--quality-path', lambda w: str(w.repo) + '/tasks/../source.txt'))
    d('quality-hidden', start('--quality-path', lambda w: str(w.repo / '.env')))
    d('quality-parent-missing', start('--quality-path', lambda w: str(w.repo / 'none/x')))
    d('quality-parent-link', start('--quality-path', lambda w: str(w.repo / 'out/x')), setup=lambda w: os.symlink(w.home, w.repo / 'out'))
    d('take-quality-hidden', take('--quality-path', lambda w: str(w.repo / '.env')), template='mini-started')
    d('task-parent-missing', start('--task-md', lambda w: str(w.repo / 'none/a.md')))
    d('task-outside', start('--task-md', lambda w: str(w.review)))
    d('task-parent-link', start('--task-md', lambda w: str(w.repo / 'out/進行中_x.md')),
      setup=lambda w: (w.write('real/進行中_x.md', TASK), os.symlink(w.root / 'real', w.repo / 'out'))[1])
    d('others-no-nul', start(rules=[out_rule('git', 1, 'ls-files -o --exclude-standard', b'a')]))
    d('others-empty-name', start(rules=[out_rule('git', 1, 'ls-files -o --exclude-standard', b'\0')]))
    for index, value in enumerate((b'../x', b'/abs', b'.', b'a/../b')):
        d(f'others-bad-{index}', start(rules=[out_rule('git', 1, 'ls-files -o --exclude-standard', value + b'\0')]))
    d('others-odd-but-allowed', start(rules=[out_rule('git', 1, 'ls-files -o --exclude-standard', b'./a\0a//b\0nest//\0')]))
    d('others-duplicate', start(rules=[out_rule('git', 1, 'ls-files -o --ignored', b'x\0x\0')]))
    # 265〜477: 対象の集合
    d('socket-like-fifo', start(), setup=lambda w: os.mkfifo(w.repo / 'pipe'))
    d('fifo-ignored', start(), setup=lambda w: (os.mkfifo(w.repo / 'pipe.log'), w.write('repo/.gitignore', '*.log\n'))[0])
    d('fifo-secret', start(), setup=lambda w: os.mkfifo(w.repo / '.env'))
    d('fifo-in-reviews', start(), setup=lambda w: ((w.repo / '.claude/reviews').mkdir(parents=True), os.mkfifo(w.repo / '.claude/reviews/pipe'))[1])
    d('task-folder-unreadable', start(lock=(('repo/tasks', 0),)))
    d('task-folder-no-search', start(lock=(('repo/tasks', 0o600),)))
    for name, mode in (('unreadable', 0), ('no-search', 0o600), ('no-list', 0o300)):
        d(f'folder-{name}', start(lock=(('repo/closed', mode),)), setup=lambda w: w.write('repo/closed/a', 'a\n') and None)
        d(f'folder-ignored-{name}', start(lock=(('repo/closed', mode),)), setup=lambda w: (w.write('repo/closed/a', 'a\n'), w.write('repo/.gitignore', 'closed/\n'))[0] and None)
    d('file-unreadable', start(lock=(('repo/source.txt', 0),)))
    d('scandir-error', start(at=lambda w: [point('walk:scandir', 'before', 1, act('errno', name='EIO'))]))
    d('gitlink-is-file', start(), setup=lambda w: (w.git('update-index', '--add', '--cacheinfo', '160000,%s,mod' % ('1' * 40)), w.write('repo/mod', 'file\n'))[1] and None)
    d('gitlink-is-link', start(), setup=lambda w: (w.git('update-index', '--add', '--cacheinfo', '160000,%s,mod' % ('1' * 40)), os.symlink('tasks', w.repo / 'mod'))[1])
    d('gitlink-broken-repository', start(), setup=lambda w: (w.git('update-index', '--add', '--cacheinfo', '160000,%s,mod' % ('1' * 40)), w.write('repo/mod/.git', 'junk\n'))[1] and None)
    for index, value in enumerate((b'x\0', b'100644 1\tx\0', b'100644 1 0 9\tx\0', b'100644\t1 0 x\0')):
        d(f'index-output-{index}', start(rules=[out_rule('git', 1, 'ls-files --stage', value)]))
        d(f'tree-output-{index}', start(rules=[out_rule('git', 1, 'ls-tree -r', value)]))
    d('index-output-bad-path', start(rules=[out_rule('git', 1, 'ls-files --stage', b'100644 1 0\t../x\0')]))
    d('index-output-not-utf8', start(rules=[out_rule('git', 1, 'ls-files --stage', b'100644 \xff 0\tx\0')]))
    d('index-output-no-final-nul', start(rules=[out_rule('git', 1, 'ls-files --stage', b'100644 1 0\tx')]))
    d('index-conflict', start(), setup=lambda w: apply(CHANGES['index-conflict'][1](w)))
    d('gitignore-hidden', start(exclude=(r'\.gitignore$',)), setup=lambda w: w.write('repo/.gitignore', '*.x\n') and None)
    d('gitignore-hidden-deep', start(exclude=(r'^dir/',)), setup=lambda w: w.write('repo/dir/.gitignore', '*.x\n') and None)
    d('task-folder-error', start(at=lambda w: [point('task_files:scandir', 'before', 1, act('errno', name='EIO'))]))
    d('other-task-hidden', start(exclude=('保留_',)), setup=lambda w: w.write('repo/tasks/保留_other.md', '# o\n') and None)
    d('other-task-is-link', start(), setup=lambda w: os.symlink('進行中_guard.md', w.repo / 'tasks/完了_x.md'))
    d('other-task-is-directory', start(), setup=lambda w: (w.repo / 'tasks/候補_x.md').mkdir())
    d('other-task-names', start(), setup=lambda w: [w.write('repo/tasks/' + name, 'x\n') for name in ('完了_.md', '中断_a.MD', '保留_b.md.bak', '候補_.md', 'x進行中_.md', '完了_md', '.md')] and None)
    # 484〜534: current
    body = external_args
    d('body-wrong-sha', Step(lambda w: w.start('--task-body', str(w.body), '--expect-task-body-sha256', '0' * 64, '--task-id', 'T', task=False)), template='external')
    d('body-changes-between-reads', Step(lambda w: start_args('external', w), at=lambda w: [point('read_regular', 'after', 1, act('append', w.body, data='x'), subject=w.body)]),
      template='external')
    hidden_review = lambda w: [w.repo / '.claude/reviews/.env']
    d('review-hidden', start(), take(), seal(reviews=hidden_review), setup=lambda w: w.write('repo/.claude/reviews/.env', 'x\n') and None)
    hide = (EXCLUDE, r'secret\.md$')
    d('review-hidden-by-pattern', start(exclude=hide), take(exclude=hide), seal(exclude=hide, reviews=lambda w: [w.repo / '.claude/reviews/secret.md']),
      setup=lambda w: w.write('repo/.claude/reviews/secret.md', 'x\n') and None)
    d('review-parent-outside', start(), take(), seal(reviews=lambda w: [w.repo / 'out/review.md']), setup=lambda w: (w.write('real/review.md', 'r\n'), os.symlink(w.root / 'real', w.repo / 'out'))[1])
    d('review-in-repo-parent-missing', seal(reviews=lambda w: [w.repo / 'none/r.md']), template='mini-taken')
    # 541〜676: 記録の書き込み
    d('state-mkdir-fails', take(at=lambda w: [point('write_manifest:mkdir', 'before', 1, act('errno', name='EACCES'))]), template='mini-started')
    d('state-appears', take(at=lambda w: [point('write_manifest:mkdir', 'before', 1, act('mkdir', w.state))]), template='mini-started')
    d('start-mkdir-fails', start(at=lambda w: [point('start:mkdir', 'before', 1, act('errno', name='ENOSPC'))]))
    d('start-parent-unwritable', start(lock=(('locked', 0o500),), state=lambda w: w.root / 'locked/start'), setup=lambda w: (w.root / 'locked').mkdir())
    d('take-parent-unwritable', take(lock=(('locked', 0o500),), state=lambda w: w.root / 'locked/state'), setup=lambda w: (w.root / 'locked').mkdir(), template='mini-started')
    # 584〜629
    d('precheck-refused', start(stub='echo stop >&2\nexit 1\n'))
    d('task-hidden', start(exclude=('進行中_',)))
    d('ignore-rule-hidden', start(exclude=('info/exclude',)))
    d('ignore-rule-is-directory', start(), setup=lambda w: (w.home / '.config/git/ignore').mkdir(parents=True))
    d('ignore-rule-dangling', start(), setup=lambda w: ((w.home / '.config/git').mkdir(parents=True), os.symlink('none', w.home / '.config/git/ignore'))[1])
    d('ignore-rule-local-config', start(), setup=lambda w: w.git('config', 'core.excludesFile', 'none/ignore') and None)
    d('ignore-rule-inside-missing', start(), setup=lambda w: w.git('config', '--global', 'core.excludesFile', 'none/ignore') and None)
    # 632〜659 は群 F。662〜668 は群 G。
    d('body-digest-open-fence', start(), setup=lambda w: w.task.write_text('# t\n```\n') and None)
    d('body-digest-not-utf8', start(), setup=lambda w: w.task.write_bytes(b'# t \xff\n') and None)
    d('task-changes-before-digest', start(at=lambda w: [point('read_regular', 'before', 4, act('write', w.task, data='# other\n'), subject=w.task)]))
    # 722〜764: 本文の出どころ
    d('task-root-is-link', start('--task-root', lambda w: str(w.root / 'to-repo')), setup=lambda w: os.symlink('repo', w.root / 'to-repo'))
    d('task-root-is-file', start('--task-root', lambda w: str(w.review)))
    d('task-root-missing', start('--task-root', lambda w: str(w.root / 'none')))
    d('task-root-changed', take('--task-root', lambda w: str(w.home)), template='mini-started')
    d('task-root-loop', start('--task-root', lambda w: str(w.root / 'loop'), traceback='configure_source'), setup=lambda w: os.symlink('loop', w.root / 'loop'))
    d('both-sources', start('--task-body', lambda w: str(w.review), '--expect-task-body-sha256', 'x'))
    for name, more in (('no-sha', lambda w: ['--task-body', str(w.body), '--task-id', 'T']), ('bad-sha', lambda w: ['--task-body', str(w.body), '--expect-task-body-sha256', 'X' * 64]),
                       ('sha-newline', lambda w: ['--task-body', str(w.body), '--expect-task-body-sha256', w.sha(w.body) + '\n', '--task-id', 'T']),
                       ('no-id', lambda w: body(w, task_id=None)), ('empty-id', lambda w: body(w, task_id='')), ('bad-id', lambda w: body(w, task_id='a b')),
                       ('id-newline', lambda w: body(w, task_id='T\n')), ('unicode-id', lambda w: body(w, task_id='日')), ('empty-dir', lambda w: body(w)[:-1] + ['']),
                       ('dir-outside', lambda w: body(w)[:-1] + [str(w.home)]), ('dir-missing', lambda w: body(w, task_dir='none')), ('dir-file', lambda w: body(w, task_dir='source.txt')),
                       ('dir-dotdot', lambda w: body(w)[:-1] + [str(w.repo) + '/tasks/../tasks'])):
        d(f'external-{name}', Step(lambda w, m=more: w.start(*m(w), task=False)), template='external')
    d('external-dir-link', Step(lambda w: w.start(*body(w, task_dir='to-tasks'), task=False)), template='external', setup=lambda w: os.symlink('tasks', w.repo / 'to-tasks'))
    d('external-parent-link', Step(lambda w: w.start('--task-body', str(w.root / 'to-dir/b.md'), '--expect-task-body-sha256', w.sha(w.root / 'real/b.md'), '--task-id', 'T', task=False)),
      template='external', setup=lambda w: (w.write('real/b.md', TASK), os.symlink('real', w.root / 'to-dir'))[1])
    d('external-hidden', Step(lambda w: w.start('--task-body', str(w.write('.env', TASK)), '--expect-task-body-sha256', w.sha(w.root / '.env'), '--task-id', 'T', task=False)), template='external')
    d('external-missing', Step(lambda w: w.start('--task-body', str(w.root / 'none.md'), '--expect-task-body-sha256', '0' * 64, '--task-id', 'T', task=False)), template='external')
    for name, more in (('other-id', lambda w: body(w, task_id='T-2', task_dir=None)), ('empty-id', lambda w: body(w, task_id='', task_dir=None)), ('other-dir', lambda w: body(w, None, '.')),
                       ('no-body', lambda w: []), ('no-sha', lambda w: ['--task-body', str(w.body)]), ('with-md', lambda w: body(w, None, None) + ['--task-md', str(w.task)])):
        d(f'external-take-{name}', Step(lambda w, m=more: w.take(*m(w), task=False)), template='external-started')
        if name != 'with-md':
            d(f'external-seal-{name}', Step(lambda w, m=more: w.seal(*m(w))), template='external-taken')
    d('external-body-after-md', Step(lambda w: w.take('--task-body', str(w.review), '--expect-task-body-sha256', w.sha(w.review), '--task-id', 'T', task=False)), template='mini-started')
    d('no-task', Step(lambda w: w.start(task=False)))
    d('empty-task', start('--task-md', ''))
    d('other-task-md', take('--task-md', lambda w: str(w.repo / 'source.txt')), template='mini-started')
    d('take-no-task-md', take(task=False), template='mini-started')
    # 816〜899
    def second_repository(w):
        init(w, w.root / 'repo2')
        w.write('repo2/a', 'a\n')
        commit(w, w.root / 'repo2', 'a')
    d('take-other-repository', Step(lambda w: w.take(cwd=w.root / 'repo2')), template='mini-started', setup=second_repository)
    d('take-pattern-removed', Step(lambda w: w.take(exclude=('other',))), template='mini-started')
    d('take-pattern-reordered', Step(lambda w: w.take(exclude=('other', EXCLUDE))), template='mini-started')
    d('doc-needs-completed', take('--phase', 'doc'), template='mini-started')
    d('seal-other-repository', Step(lambda w: w.seal(cwd=w.root / 'repo2')), template='mini-taken', setup=second_repository)
    d('seal-pattern-added', Step(lambda w: w.seal(exclude=(EXCLUDE, 'other'))), template='mini-taken')
    d('seal-pattern-removed', Step(lambda w: w.seal(exclude=('other',))), template='mini-taken')
    d('seal-hold', seal(), template='mini-hold')
    d('seal-state-hidden', Step(lambda w: w.seal(exclude=(EXCLUDE, 'state/manifest'))), template='mini-taken')
    d('seal-twice', seal(), seal(), template='mini-taken')
    d('seal-task-body-given', Step(lambda w: w.seal('--task-body', str(w.review), '--expect-task-body-sha256', w.sha(w.review))), template='mini-taken')


# ---------------------------------------------------------------- 群 F(記録の改竄)

def digest_json(data):
    import hashlib
    return hashlib.sha256(json.dumps(data, ensure_ascii=True, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def forge_start(edit):
    """開始の記録を書き換え、呼び出し側の sha256 は、書き換えた後の値にそろえる。"""
    def setup(w):
        path = w.start_state / 'start.json'
        data = w.json(path)
        path.write_bytes(json_bytes(edit(data) or data))
    return setup


def forge_manifest(edit, own=True):
    """記録を書き換える。`own` なら、自己の値も計算し直す。"""
    def setup(w):
        path = w.state / 'manifest.json'
        data = w.json(path)
        data = edit(data) or data
        if own:
            data.pop('manifest_sha256', None)
            data['manifest_sha256'] = digest_json(data)
        path.write_bytes(json_bytes(data))
    return setup


def put(key, value):
    return lambda data: data.__setitem__(key, value)


def drop(key):
    return lambda data: data.pop(key) and None


# 欄を消した記録。`current` が作る欄と、`start`・`take` が足す欄。
START_FIELDS = ('root', 'task_root', 'task_path', 'exclude_patterns', 'quality_paths', 'task_body_digest', 'task_files', 'controls', 'external_ignore', 'ignored',
                'quality', 'preexisting_untracked', 'head_tree', 'index', 'task_source', 'version', 'target_sha256')
STATE_FIELDS = ('root', 'exclude_patterns', 'task_root', 'task_path', 'phase', 'task_sha256', 'head', 'head_tree', 'excluded_head_tree', 'index_tree', 'index', 'excluded_index',
                'worktree', 'excluded_worktree', 'ignored', 'controls', 'external_ignore', 'task_files', 'disclosures', 'commit_paths', 'sealed', 'task_source', 'review_inputs')
ITEM_TYPES = {'null': None, 'number': 5, 'list': ['a'], 'object': {'a': 1}, 'true': True}
BAD_TYPES = {'null': None, 'number': 5, 'list': [1], 'object': {'a': 1}, 'true': True, 'string': 'abc'}


def nest(kind, depth):
    return {'list': b'[' * depth + b']' * depth, 'object': b'{"a":' * depth + b'1' + b'}' * depth}[kind]


def raw_file(which, data):
    return lambda w: ((w.start_state / 'start.json') if which == 'start' else (w.state / 'manifest.json')).write_bytes(data) and None


JSON_TEXTS = {
    'empty': b'', 'broken': b'{', 'list': b'[]', 'string': b'"x"', 'null': b'null', 'number': b'1', 'object': b'{}', 'not-utf8': b'{"a": "\xff"}', 'bom': b'\xef\xbb\xbf{}',
    'utf16': '{"a": 1}'.encode('utf-16'), 'utf32': '{"a": 1}'.encode('utf-32'), 'trailing': b'{} x', 'nan': b'{"a": NaN}', 'control': b'{"a": "\x01"}', 'big-number': b'{"a": ' + b'9' * 5000 + b'}',
    'duplicate': b'{"a": 1, "a": 2}', 'surrogate': b'{"a": "\\ud800"}', 'comma': b'{"a": 1,}',
}


def group_f():
    f = lambda name, *steps, **kw: add('F-' + name, 'F', *steps, **kw)
    for which, step, template in (('start', take, 'mini-started'), ('state', seal, 'mini-taken')):
        record = lambda w, which=which: (w.start_state / 'start.json') if which == 'start' else (w.state / 'manifest.json')

        def original(w, record=record):
            """改竄の前の sha256。準備の中で控える。"""
            return (w.stage / 'sha').read_text()

        def tamper(action, record=record):
            def setup(w):
                (w.stage / 'sha').write_text(w.sha(record(w)))
                action(w, record(w))
            return setup
        f(f'{which}-byte', step(sha=original), template=template, setup=tamper(lambda w, p: p.write_bytes(p.read_bytes().replace(b'"version": 1', b'"version": 2')) and None))
        f(f'{which}-space', step(sha=original), template=template, setup=tamper(lambda w, p: p.write_bytes(p.read_bytes() + b' ') and None))
        f(f'{which}-gone', step(sha=original), template=template, setup=tamper(lambda w, p: p.unlink()))
        f(f'{which}-link', step(sha=original), template=template, setup=tamper(lambda w, p: (p.rename(w.root / 'moved.json'), p.symlink_to(w.root / 'moved.json'))[1]))
        f(f'{which}-fifo', step(sha=original, timeout=40), template=template, setup=tamper(lambda w, p: (p.unlink(), os.mkfifo(p))[1]))
        f(f'{which}-directory', step(sha=original), template=template, setup=tamper(lambda w, p: (p.unlink(), p.mkdir())[1]))
        f(f'{which}-folder-link', step(sha=original), template=template, setup=tamper(lambda w, p: (p.parent.rename(w.root / 'moved'), p.parent.symlink_to('moved'))[1]))
        f(f'{which}-folder-gone', step(sha=original), template=template, setup=tamper(lambda w, p: shutil.rmtree(p.parent)))
        f(f'{which}-folder-file', step(sha=original), template=template, setup=tamper(lambda w, p: (shutil.rmtree(p.parent), p.parent.write_text('x'))[1] and None))
        for name, value in (('empty', ''), ('short', 'ab'), ('upper', 'A' * 64), ('zeros', '0' * 64), ('newline', '0' * 64 + '\n'), ('text', 'no')):
            f(f'{which}-sha-{name}', step(sha=value), template=template)
        f(f'{which}-sha-of-other', step(sha=lambda w: w.sha(w.review)), template=template)
        for name, text in JSON_TEXTS.items():
            f(f'{which}-json-{name}', step(), template=template, setup=raw_file(which, text))
        for kind in ('list', 'object'):
            f(f'{which}-json-deep-{kind}', step(raw=True, traceback='load_json'), template=template, setup=raw_file(which, nest(kind, 5000)))
            f(f'{which}-json-nested-{kind}', step(raw=True), template=template, setup=raw_file(which, nest(kind, 300)))
    # 別の回の記録。
    f('start-of-other-run', take(start_state=lambda w: w.root / 'start-2'), template='mini-started',
      setup=lambda w: (w.write('repo/more.txt', 'more\n'), w.legacy(*w.start(state=w.root / 'start-2')), (w.repo / 'more.txt').unlink())[2])
    f('state-of-other-run', seal(state=lambda w: w.root / 'state-2'), template='mini-taken',
      setup=lambda w: (w.write('repo/more.txt', 'more\n'), w.legacy(*w.take(state=w.root / 'state-2')), (w.repo / 'more.txt').unlink())[2])
    f('state-swapped-sha', seal(sha=lambda w: w.sha(w.start_state / 'start.json')), template='mini-taken')
    f('start-given-as-state', Step(lambda w: w.seal(state=w.root / 'fake', sha=w.sha(w.start_state / 'start.json'))), template='mini-taken',
      setup=lambda w: ((w.root / 'fake').mkdir(), shutil.copy(w.start_state / 'start.json', w.root / 'fake/manifest.json'))[1] and None)
    f('state-given-as-start', Step(lambda w: w.take(state=w.root / 'state-2', start_state=w.root / 'fake', sha=w.sha(w.state / 'manifest.json'))), template='mini-taken',
      setup=lambda w: ((w.root / 'fake').mkdir(), shutil.copy(w.state / 'manifest.json', w.root / 'fake/start.json'))[1] and None)
    # 自己の値。
    f('state-own-wrong', seal(), template='mini-taken', setup=forge_manifest(put('manifest_sha256', '0' * 64), own=False))
    f('state-own-missing', seal(), template='mini-taken', setup=forge_manifest(drop('manifest_sha256'), own=False))
    f('state-own-null', seal(), template='mini-taken', setup=forge_manifest(put('manifest_sha256', None), own=False))
    f('state-own-stale', seal(), template='mini-taken', setup=forge_manifest(put('phase', 'hold'), own=False))
    # 欄の欠け。文も全部比べる。
    for key in START_FIELDS:
        f(f'start-without-{key}', take(), template='mini-started', setup=forge_start(drop(key)))
    for key in STATE_FIELDS:
        f(f'state-without-{key}', seal(), template='mini-taken', setup=forge_manifest(drop(key)))
    # 欄の値の書き換え(型は正しい)。
    other = [{'path': 'z', 'kind': 'file', 'mode': '0o644', 'sha256': '0' * 64, 'oid': '1' * 40}]
    for key, value in (('root', '/elsewhere'), ('task_root', '/usr'), ('task_path', 'tasks/x.md'), ('exclude_patterns', ['zz']), ('quality_paths', ['relative']), ('quality_paths', ['/usr/x']),
                       ('task_body_digest', 'sha256:0'), ('task_files', other), ('controls', other), ('external_ignore', []), ('ignored', ['gone']), ('quality', {'gone': None}),
                       ('quality', {'a\x00b': None}), ('preexisting_untracked', ['source.txt']), ('head_tree', []), ('task_source', {'task_id': 'T', 'task_dir': None}), ('version', 2)):
        label = f'start-value-{key}-' + str(sum(case.name.startswith(f'F-start-value-{key}-') for case in CASES))
        f(label, take(), template='mini-started', setup=forge_start(put(key, value)))
    for key, value in (('root', '/elsewhere'), ('exclude_patterns', ['zz']), ('phase', 'hold'), ('phase', 'other'), ('head', '0' * 40), ('index_tree', '0' * 64), ('index', []), ('worktree', other),
                       ('ignored', ['a']), ('controls', other), ('task_files', []), ('external_ignore', []), ('excluded_worktree', other), ('excluded_index', other), ('excluded_head_tree', other),
                       ('head_tree', other), ('commit_paths', []), ('disclosures', {}), ('sealed', True), ('task_sha256', '0' * 64), ('review_inputs', other), ('added', 1), ('task_path', 'x.md')):
        label = f'state-value-{key}-' + str(sum(case.name.startswith(f'F-state-value-{key}-') for case in CASES))
        f(label, seal(), template='mini-taken', setup=forge_manifest(put(key, value)))
    # 同じ場所を指す、別の書き方のパス。`observation` の `task_root`・`task_path` だけが違う。
    f('state-spelling-task_root', seal(), template='mini-taken', setup=lambda w: forge_manifest(put('task_root', str(w.repo) + '/.'))(w))
    f('state-spelling-task_path', seal(), template='mini-taken', setup=forge_manifest(put('task_path', 'tasks/./進行中_guard.md')))
    # 欄の型の違い(壊れた記録)。旧版が止まる件は `stops`、進む件は `same`(TYPE_PASSES に、旧版が進む件を固定する)。
    for key in START_FIELDS:
        if key in ('version', 'target_sha256', 'task_source'):
            continue
        for kind, value in BAD_TYPES.items():
            name = f'start-type-{key}-{kind}'
            f(name, take(check=type_check(name), traceback=TYPE_TRACEBACKS.get(name)), template='mini-started', setup=forge_start(put(key, value)))
    for key in STATE_FIELDS:
        for kind, value in BAD_TYPES.items():
            name = f'state-type-{key}-{kind}'
            f(name, seal(check=type_check(name)), template='mini-taken', setup=forge_manifest(put(key, value)))
    # 一覧の要素の型の違い。旧版は `set`・`in <set>`・辞書のキー・`+` で止まる。文まで全部比べる。
    add_item = lambda key, value: lambda data: data[key].append(value)
    for key in ('exclude_patterns', 'quality_paths', 'preexisting_untracked', 'ignored', 'task_files', 'controls', 'external_ignore', 'head_tree', 'index'):
        for kind, value in ITEM_TYPES.items():
            f(f'start-item-{key}-{kind}', take(), template='mini-started', setup=forge_start(add_item(key, value)))
            if key in ('controls', 'external_ignore', 'head_tree', 'index', 'task_files'):
                f(f'start-item-{key}-path-{kind}', take(), template='mini-started', setup=forge_start(add_item(key, {'path': value, 'sha256': '0' * 64})))
    # 数と文字列が混ざった `quality_paths`: 旧版は集合を並べるので、文の中の型の名前の順が、実行ごとに変わる(ハッシュの乱数)。
    # 比べないのは文の字面だけで、どちらの版の文も、出しうる 2 つのどちらかであることを確かめる(R4V-1 の単位の判断。2026-12-28)。
    unordered = lambda a, b: f"ERROR: '<' not supported between instances of '{a}' and '{b}'\n".encode()
    f('start-item-quality_paths-mixed', take(check='stops', either=(unordered('int', 'str'), unordered('str', 'int'))), template='mini-started',
      setup=forge_start(put('quality_paths', [5, 'x'])))
    for kind, value in ITEM_TYPES.items():
        for part in ('task_id', 'task_dir'):  # 外部の本文を渡した記録
            change = lambda data, part=part, value=value: data['task_source'].__setitem__(part, value)
            f(f'start-item-task_source-{part}-{kind}', Step(lambda w: take_args('external', w)), template='external-started', setup=forge_start(change))
            f(f'state-item-task_source-{part}-{kind}', Step(lambda w: seal_args('external', w)), template='external-taken', setup=forge_manifest(change))


# 型の違う記録を、旧版が最後まで読み進める件(旧版の実測)。Rust も同じ結果になることを、全部比べる。
TYPE_PASSES = {
    'start-type-ignored': ('list', 'object', 'string'),
    'start-type-preexisting_untracked': ('list', 'object', 'string'),
    'start-type-quality': ('object',),
    'state-type-commit_paths': ('list', 'null', 'number', 'object', 'string', 'true'),
    'state-type-disclosures': ('list', 'null', 'number', 'object', 'string', 'true'),
    'state-type-phase': ('list', 'null', 'number', 'object', 'string', 'true'),
    'state-type-review_inputs': ('list', 'null', 'number', 'object', 'string', 'true'),
    'state-type-sealed': ('list', 'null', 'number', 'object', 'string', 'true'),
    'state-type-task_source': ('null',),
}
# 旧版が、捕まえない例外で終わる件と、呼出履歴にある関数の名前。
TYPE_TRACEBACKS = {'start-type-quality-string': 'take'}


def type_check(name):
    field, _, kind = name.rpartition('-')
    return 'same' if kind in TYPE_PASSES.get(field, ()) else 'stops'


# ---------------------------------------------------------------- 群 G(書き込みの安全)

def group_g():
    g = lambda name, *steps, **kw: add('G-' + name, 'G', *steps, **kw)
    make = {
        'file': lambda p: p.write_text('x') and None, 'folder': lambda p: p.mkdir(), 'link': lambda p: p.symlink_to('repo'), 'dangling': lambda p: p.symlink_to('none'),
        'fifo': lambda p: os.mkfifo(p), 'loop': lambda p: p.symlink_to(p.name),
    }
    for name, create in make.items():
        g(f'start-exists-{name}', start(), setup=lambda w, c=create: c(w.start_state))
        g(f'take-exists-{name}', take(), setup=lambda w, c=create: c(w.state), template='mini-started')
    places = {
        'parent-missing': lambda w: w.root / 'none/s', 'parent-file': lambda w: w.review / 's', 'parent-link': lambda w: w.root / 'to-home/s', 'parent-dotdot': lambda w: str(w.home) + '/../s',
        'in-repo': lambda w: w.repo / 's', 'in-git': lambda w: w.repo / '.git/s', 'in-claude': lambda w: w.repo / '.claude/s', 'in-reviews-link': lambda w: w.repo / '.claude/linked/s',
        'in-dir-named-reviews': lambda w: w.repo / 'reviews/s', 'root-itself': lambda w: w.repo, 'relative': lambda w: 'relative-state', 'slash': lambda w: str(w.root) + '/trail/',
        'long-name': lambda w: w.root / ('n' * 300), 'dot': lambda w: str(w.root) + '/./dotted', 'empty': lambda w: '',
    }

    def folders(w):
        os.symlink('home', w.root / 'to-home')
        for name in ('.claude/reviews', 'reviews'):
            (w.repo / name).mkdir(parents=True)
        os.symlink('reviews', w.repo / '.claude/linked')
    for name, place in places.items():
        g(f'start-{name}', Step(lambda w, p=place: w.start(state=p(w))), setup=folders)
        g(f'take-{name}', Step(lambda w, p=place: w.take(state=p(w))), setup=folders)
        CASES[-1].steps.insert(0, start())
    # 書く途中の失敗と、残る物。
    faults = {
        'start-open': (start, 'create_bytes:open', 'mini'), 'start-write': (start, 'create_bytes:write', 'mini'), 'start-fsync': (start, 'create_bytes:fsync', 'mini'),
        'take-open-folder': (take, 'write_manifest:open', 'mini-started'), 'take-write': (take, 'write_manifest:write', 'mini-started'),
        'take-fsync': (take, 'write_manifest:fsync', 'mini-started'), 'take-replace': (take, 'write_manifest:replace', 'mini-started'),
        'seal-write': (seal, 'write_manifest:write', 'mini-taken'), 'seal-fsync': (seal, 'write_manifest:fsync', 'mini-taken'), 'seal-replace': (seal, 'write_manifest:replace', 'mini-taken'),
        'seal-open-folder': (seal, 'write_manifest:open', 'mini-taken'),
    }
    for name, (step, site, template) in faults.items():
        g(f'fails-{name}', step(at=lambda w, s=site: [point(s, 'before', 1, act('errno', name='EIO'))]), template=template)
    for name, (step, template) in {'take': (take, 'mini-started'), 'seal': (seal, 'mini-taken')}.items():
        g(f'fails-{name}-open-temporary', step(at=lambda w: [point('write_manifest:open', 'before', 2, act('errno', name='ENOSPC'))]), template=template)
        g(f'fails-{name}-unlink', step(at=lambda w: [point('write_manifest:unlink', 'before', 1, act('errno', name='EIO'))]), template=template)
        g(f'folder-swapped-{name}', step(at=lambda w: [point('write_manifest:replace', 'after', 1, act('rename', w.state, to=w.root / 'away'), act('mkdir', w.state))]), template=template)
        g(f'folder-link-{name}', step(at=lambda w: [point('write_manifest:open', 'before', 1, act('rename', w.state, to=w.root / 'away'), act('symlink', w.state, to='away'))]), template=template)
        g(f'folder-gone-{name}', step(at=lambda w: [point('write_manifest:replace', 'after', 1, act('rename', w.state, to=w.root / 'away'))]), template=template)
        g(f'target-is-folder-{name}', step(at=lambda w: [point('write_manifest:open', 'after', 1, *([act('remove', w.state / 'manifest.json')] if (w.state / 'manifest.json').exists() else []),
                                                               act('mkdir', w.state / 'manifest.json'))]), template=template)
    g('start-file-appears', start(at=lambda w: [point('create_bytes:open', 'before', 1, act('write', w.start_state / 'start.json', data='mine\n'))]))
    g('start-link-appears', start(at=lambda w: [point('create_bytes:open', 'before', 1, act('symlink', w.start_state / 'start.json', to=w.review))]))
    g('start-dangling-appears', start(at=lambda w: [point('create_bytes:open', 'before', 1, act('symlink', w.start_state / 'start.json', to=w.root / 'planted'))]))
    g('start-folder-swapped', start(at=lambda w: [point('create_bytes:fsync', 'after', 1, act('rename', w.start_state, to=w.root / 'away'), act('mkdir', w.start_state))]))
    g('start-folder-link', start(at=lambda w: [point('create_bytes', 'before', 1, act('rename', w.start_state, to=w.root / 'away'), act('symlink', w.start_state, to='away'))]))
    g('start-parent-link-late', start(state=lambda w: w.root / 'real/s', at=lambda w: [point('safe_output', 'after', 1, act('rename', w.root / 'real', to=w.root / 'away'),
                                                                                           act('symlink', w.root / 'real', to='away'))]), setup=lambda w: (w.root / 'real').mkdir())
    g('take-parent-link-late', take(state=lambda w: w.root / 'real/s', at=lambda w: [point('safe_output', 'after', 1, act('rename', w.root / 'real', to=w.root / 'away'),
                                                                                         act('symlink', w.root / 'real', to='away'))]), setup=lambda w: (w.root / 'real').mkdir(), template='mini-started')
    g('start-state-appears', start(at=lambda w: [point('start:mkdir', 'before', 1, act('mkdir', w.start_state))]))
    for mask in (0, 0o077):
        g(f'umask-{mask:03o}', start(launch={'umask': mask}))
    # 事前検査(diff-snapshot.sh)が自分の一時ファイルを読めずに止まるので、代わりの検査にして、出力の書き込みまで進める。
    g('umask-777', start(launch={'umask': 0o777}, stub='exit 0\n'))
    g('umask-take-777', take(launch={'umask': 0o777}, stub='exit 0\n'), template='mini-started')
    g('umask-take-000', take(launch={'umask': 0}), template='mini-started')
    g('fsync-reached', start(at=lambda w: [point('create_bytes:fsync', 'after', 1, act('utime', w.review, mtime_ns=10**18))]))
    g('fsync-reached-take', take(at=lambda w: [point('write_manifest:fsync', 'after', 1, act('utime', w.review, mtime_ns=10**18))]), template='mini-started')
    g('mode-of-temporary', seal(at=lambda w: [point('write_manifest:write', 'before', 1, act('chmod', w.state, mode=0o755))]), template='mini-taken')


# ---------------------------------------------------------------- 群 H(相互読み)

def json_step(command, *more, by='new', **kw):
    return Step(lambda w: w.later(command, *[m(w) if callable(m) else m for m in more]), new_by=by, **kw)


def plan(w, commands=None):
    return w.write('plan.json', json.dumps({'commands': commands or [{'name': 'normal', 'argv': ['sh', '-c', 'test -f source.txt']}]}))


def reply(w):
    binding = w.json(w.state / 'manifest.json')['review_binding_sha256']
    w.write('reply.json', json.dumps({'reviewer': 'reviewer', 'verdict': 'APPROVED', 'issues': [], 'review_binding_sha256': binding}))


def evidence_args(w):
    return ['--evidence', str(w.root / 'evidence.json'), '--expect-evidence-sha256', w.sha(w.root / 'evidence.json')]


def expected_args(w):
    return ['--task-transition', 'complete', '--expected-task', str(w.root / 'expected.md'), '--expect-task-sha256', w.sha(w.root / 'expected.md')]


def finish(w, *, stage=True, make=False):
    done = w.task.with_name('完了_guard.md')
    if w.task.exists():
        w.task.unlink()
        shutil.copyfile(w.root / 'expected.md', done)
        done.chmod(0o644)
    if stage:
        w.git('add', '-A')
    if make:
        w.git('commit', '-q', '-m', 'done')


# 準備の `git add` が、版ごとの回で書き直す索引(中に時刻が入る)。中身は、`git commit` が作る木のオブジェクトで比べる。
INDEX = (b'repo/.git/index',)


def legacy_tail(by='old'):
    """旧版の残りの 5 コマンドで、最後まで進む。"""
    L = lambda command, build, **kw: Step(lambda w: w.later(command, *build(w)), new_by=by, raw=True, calls=False, **kw)
    return [
        L('verify', lambda w: []),
        L('run-checks', lambda w: ['--checks-file', str(w.root / 'plan.json'), '--expect-checks-sha256', w.sha(w.root / 'plan.json'), '--out', str(w.root / 'checks.json')], before=plan),
        L('attest', lambda w: ['--checks', str(w.root / 'checks.json'), '--expect-checks-sha256', w.sha(w.root / 'checks.json'), '--review-result', str(w.root / 'reply.json'),
                               '--expect-review-sha256', w.sha(w.root / 'reply.json'), '--out', str(w.root / 'evidence.json')], before=reply),
        L('finalize', lambda w: evidence_args(w) + ['--transition', 'complete', '--out', str(w.root / 'expected.md')]),
        L('verify', lambda w: evidence_args(w) + expected_args(w) + ['--mode', 'stage'], before=finish, unstable=INDEX),
        L('verify', lambda w: evidence_args(w) + expected_args(w) + ['--mode', 'commit'], before=lambda w: finish(w, make=True), unstable=INDEX),
        L('pr-evidence', lambda w: evidence_args(w) + expected_args(w), unstable=INDEX),
    ]


def group_h():
    def flow(name, order, family='mini', tail=(), prepare=None):
        builders = (start_args, take_args, seal_args)
        steps = [Step(lambda w, b=build: b(family, w), env=lambda w: extra(family, w)[2], new_by=by) for build, by in zip(builders, order)]
        add('H-' + name, 'H', *steps, *tail, template=family, setup=prepare)
    for family in ('mini', 'full', 'external', 'separate', 'configured'):
        flow(f'{family}-old-new-old', ('old', 'new', 'old'), family)
        flow(f'{family}-new-old-new', ('new', 'old', 'new'), family)
        flow(f'{family}-old-old-new', ('old', 'old', 'new'), family)
        flow(f'{family}-new-new-old', ('new', 'new', 'old'), family)
    change = lambda w: (w.write('repo/source.txt', 'changed\n'), w.write('repo/new.txt', 'new\n'), os.symlink('new.txt', w.repo / 'new-link'))[2]

    def edited(w):
        w.legacy(*w.start())
        change(w)
    add('H-later-commands', 'H', take(), seal(), *legacy_tail(), template='mini', setup=edited)

    def after(w):
        plan(w)
        w.write('repo/source.txt', 'changed again\n')
    # Rust の記録を読んだ旧版が、変化を見つける。
    add('H-later-detects', 'H', start(), take(), seal(), Step(lambda w: w.later('verify'), new_by='old', raw=True, calls=False, before=after),
        Step(lambda w: w.later('run-checks', '--checks-file', str(w.root / 'plan.json'), '--expect-checks-sha256', w.sha(w.root / 'plan.json'), '--out', str(w.root / 'c.json')),
             new_by='old', raw=True, calls=False))
    add('H-hold-evidence', 'H', start(), take('--phase', 'hold'), Step(lambda w: w.later('attest', '--hold-reason', 'S1 reason', '--hold-next', 'next', '--out', str(w.root / 'evidence.json')),
                                                                     new_by='old', raw=True, calls=False),
        Step(lambda w: w.later('finalize', *evidence_args(w), '--transition', 'pending', '--out', str(w.root / 'expected.md')), new_by='old', raw=True, calls=False))


# ---------------------------------------------------------------- 群 I(起動と終わり方)

SIGINT_SITES = {
    'start': [('precheck', 'before', 1), ('precheck', 'after', 1), ('git', 'before', 1), ('git', 'after', 1), ('git', 'before', 5), ('grep', 'before', 1), ('grep', 'after', 3), ('current', 'before', 1),
              ('walk', 'before', 1), ('walk:scandir', 'after', 1), ('read_regular:open', 'after', 1), ('read_regular:read', 'after', 1), ('safe_lstat', 'before', 1), ('current', 'after', 1),
              ('body_digest', 'after', 1), ('safe_output', 'after', 1), ('start:mkdir', 'before', 1), ('start:mkdir', 'after', 1), ('create_bytes:open', 'before', 1), ('create_bytes:open', 'after', 1),
              ('create_bytes:write', 'before', 1), ('create_bytes:write', 'after', 1), ('create_bytes:fsync', 'before', 1), ('create_bytes:fsync', 'after', 1), ('create_bytes', 'after', 1),
              ('print', 'before', 1), ('print', 'after', 1), ('print', 'before', 2), ('main:return', 'before', 1)],
    'take': [('current', 'before', 2), ('current', 'after', 2), ('write_manifest', 'before', 1), ('write_manifest:mkdir', 'before', 1), ('write_manifest:mkdir', 'after', 1), ('write_manifest:open', 'before', 1),
             ('write_manifest:open', 'after', 1), ('write_manifest:open', 'after', 2), ('write_manifest:write', 'before', 1), ('write_manifest:write', 'after', 1), ('write_manifest:fsync', 'before', 1),
             ('write_manifest:fsync', 'after', 1), ('write_manifest:replace', 'before', 1), ('write_manifest:replace', 'after', 1), ('write_manifest', 'after', 1), ('print', 'before', 1), ('print', 'before', 2),
             ('main:return', 'before', 1)],
    'seal': [('current', 'before', 2), ('write_manifest:open', 'after', 2), ('write_manifest:write', 'before', 1), ('write_manifest:write', 'after', 1), ('write_manifest:replace', 'before', 1),
             ('write_manifest:replace', 'after', 1), ('write_manifest', 'after', 1), ('print', 'before', 1), ('main:return', 'before', 1)],
}
# 時点を決めずに SIGINT を送る回数(版とコマンドごと)。1 回は、写しを戻す時間を入れて 0.2 秒ほどで、3 コマンド・2 つの版で 20 回ずつ
# なら、並び 4 の全体が延びるのは 10 秒ほど。順序を決めた件(SIGINT_SITES)が決まった地点の全部を見るので、ここは起動から終わりまでを
# 5% の刻みで通れば足りる。
RACE_COUNT = 20


def group_i():
    i = lambda name, *steps, **kw: add('I-' + name, 'I', *steps, **kw)
    for command, sites in SIGINT_SITES.items():
        step, template = COMMAND_STEPS[command]
        for site, phase, n in sites:
            label = f'sigint-{command}-{site.replace(":", "-")}-{phase}-{n}'
            i(label, step(check='signal', traceback='main', calls=False, at=lambda w, v=(site, phase, n): [point(v[0], v[1], v[2], act('sigint'))]),
              template=template)
    for command, (step, template) in COMMAND_STEPS.items():
        i(f'race-sigint-{command}', step(raw=True), template=template, races=RACE_COUNT)
    for command in ('start', 'take', 'seal'):
        step, template = COMMAND_STEPS[command]
        site = 'create_bytes:write' if command == 'start' else 'write_manifest:write'
        i(f'sigterm-{command}', step(calls=False, at=lambda w, s=site: [point(s, 'after', 1, act('sigterm'))]), template=template)
        i(f'sigint-ignored-{command}', step(launch={'sigint': 'ignore'}, at=lambda w, s=site: [point(s, 'after', 1, act('sigint'))]), template=template)
        # 子が動いている間の SIGINT(子が送る)。
        i(f'sigint-child-git-{command}', step(check='signal', traceback='git', calls=False, rules=[rule('git', 3, '', 'sigint', '0')]), template=template)
        i(f'sigint-child-grep-{command}', step(check='signal', traceback='excluded_paths', calls=False, rules=[rule('grep', 2, '', 'sigint', '0')]), template=template)
        i(f'sigint-child-precheck-{command}', step(check='signal', traceback='precheck', calls=False, stub='kill -INT $PPID\nexec sleep 3\n'), template=template)
        # 標準の出力の故障。
        i(f'stdout-closed-pipe-{command}', step(raw=True, launch={'stdout': 'pipe-closed'}), template=template)
        i(f'stdout-closed-{command}', step(raw=True, launch={'stdout': 'close'}), template=template)
        i(f'stdout-full-{command}', step(raw=True, launch={'stdout': 'full'}), template=template, linux_only='/dev/full が無い')
        i(f'stdout-directory-{command}', step(raw=True, check='fatal', launch={'stdout': 'dir'}), template=template)
        # 上限は、補助が書く設定の一覧(Linux 1,381 バイト・Mac は `git init` の設定が 2 つ多く 1,442 バイト)より大きく、記録より小さい値。
        i(f'fsize-{command}', step(raw=True, calls=False, env={'R4V_PROBE_LOG': None}, launch={'fsize': 1550}), template=template)
        # 1 バイトも書けないときは、一時ファイルを使う旧版の補助が先に止まる。Rust は補助を起動しないので、記録を書く所で止まる。
        written, said = {'start': (['start', 'start/start.json'], ''), 'take': (['state'], 'state を安全に書けない: '), 'seal': ([], 'state を安全に書けない: ')}[command]
        i(f'fsize-zero-{command}', step(raw=True, calls=False, env={'R4V_PROBE_LOG': None}, launch={'fsize': 0}, stub='exit 0\n', check='differ',
                                        rust={'exit': 2, 'out': b'', 'err': re.escape(f'ERROR: {said}[Errno 27] File too large\n'.encode()), 'made': written}), template=template)
        i(f'unbuffered-{command}', step(raw=True, env={'PYTHONUNBUFFERED': '1'}), template=template)
        i(f'unbuffered-closed-pipe-{command}', step(raw=True, env={'PYTHONUNBUFFERED': '1'}, launch={'stdout': 'pipe-closed'}), template=template)
        i(f'optimize-{command}', step(raw=True, env={'PYTHONOPTIMIZE': '1'}), template=template)
    missing = {'exclude': ('(',)}
    # 起動時に閉じた標準の入出力: Rust は標準の初期化が `/dev/null` で開き直す(2026-11-12 08:55 の決定)。旧版は `None` になり、文が
    # もう片方へ出る。両版を、それぞれの固定の期待で確かめる(旧版の側は expected の固定の期待)。
    silent = lambda code: {'check': 'differ', 'rust': {'exit': code, 'out': b'', 'err': b'', 'made': []}}
    i('stderr-close-error', start(raw=True, launch={'stderr': 'close'}, **missing, **silent(2)))
    i('stderr-close-usage', Step(['start'], raw=True, launch={'stderr': 'close'}, **silent(2)))
    i('stdout-close-help', Step(['start', '-h'], raw=True, launch={'stdout': 'close'}, **silent(0)))
    for mode in ('pipe-closed', 'dir', 'full'):
        only = {'linux_only': '/dev/full が無い'} if mode == 'full' else {}
        i(f'stderr-{mode}-error', start(raw=True, launch={'stderr': mode}, **missing), **only)
        i(f'stderr-{mode}-usage', Step(['start'], raw=True, launch={'stderr': mode}, calls=False), **only)
        i(f'stdout-{mode}-help', Step(['start', '-h'], raw=True, check='fatal' if mode == 'dir' else 'same', launch={'stdout': mode}, calls=False), **only)
    i('stderr-and-stdout-closed', start(raw=True, launch={'stdout': 'close', 'stderr': 'close'}, **missing))
    for name, value in (('0', '0'), ('5', '5'), ('random', 'random'), ('bad', 'abc'), ('negative', '-1'), ('big', '4294967296')):
        bad = name in ('bad', 'negative', 'big')
        i(f'hashseed-{name}', start(raw=True, env={'PYTHONHASHSEED': value}, check='fatal' if bad else 'same'))
    for name, value in (('0', '0'), ('640', '640'), ('639', '639'), ('bad', 'x'), ('5000', '5000')):
        i(f'maxdigits-{name}', take(raw=True, env={'PYTHONINTMAXSTRDIGITS': value}, check='fatal' if name in ('639', 'bad') else 'same'), template='mini-started',
          setup=raw_file('start', JSON_TEXTS['big-number']))
        if name not in ('639', 'bad'):
            i(f'maxdigits-timeout-{name}', Step(['run-checks', '--cwd', 'x', '--timeout', '9' * 4500], raw=True, env={'PYTHONINTMAXSTRDIGITS': value}, calls=False))
    for name, env in (('c', {'LC_ALL': 'C'}), ('posix', {'LC_ALL': 'POSIX'}), ('unset', {'LC_ALL': None}), ('empty', {'LC_ALL': ''}), ('lc-ctype-c', {'LC_ALL': None, 'LC_CTYPE': 'C'}),
                      ('lang-c', {'LC_ALL': None, 'LANG': 'C'})):
        i(f'locale-{name}', start(raw=True, env=env))
        i(f'locale-{name}-error', start('--quality-path', lambda w: str(w.repo / '日本/x'), raw=True, env=env))
    i('locale-coerce-off', start(raw=True, env={'LC_ALL': None, 'PYTHONCOERCECLOCALE': '0'}))
    i('extra-environment', start(raw=True, env={'A B': 'x', '日本': '値', 'EMPTY': ''}))
    i('git-environment', start(raw=True, env={'GIT_NO_LAZY_FETCH': '0', 'GIT_TRACE2': '0'}))


def cases():
    CASES.clear()
    for build in (group_a, group_b, group_c, group_d, group_e, group_f, group_g, group_h, group_i):
        build()
    return list(CASES)
