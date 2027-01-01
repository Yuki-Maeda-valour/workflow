"""R4M-2(#606)の場面: 3 つのコマンド(`merge`・`stage-resolved`・`commit`)を、R4M-1 の群 A・B・G・H・I・J へ足す分。

群 L〜P は `guard_merge_cases.py`・`guard_resolve_cases.py` にある。ここは、止まり方・途中の変化・信号・道具の有無・版をまたぐ流れ。
"""
import os
import re
import signal

from guard_cases import (CHANGED_TEXT, DEFAULT_GLOBS, INI, PRECHECK_TEXT, both, check, exclude, foretold, moves, passed, refusal, refused, rule, suspicious, worktree)
from guard_harness import DIFF_SNAPSHOT, EXCLUDE, ORIGIN, PROGRAM, Stop, Step, act, point
from guard_merge_cases import ABORT, COMMIT, GOOD, MERGE, SLOW, answered, merge, prepared, together, wrote
from guard_repos import CONFLICT, SECRET_TEXT, THEIRS, WORK, forked, text
from guard_resolve_cases import FIXED, commit, files, stage, stopped

# (コマンドの作り方, 原本, 準備)
MAKERS = {'merge': (merge, 'merge', None), 'stage-resolved': (stage, 'stopped', FIXED), 'commit': (commit, 'solved', None)}
PROOF = lambda w: act('utime', w.repo / '.git/MERGE_HEAD', mtime_ns=5)  # その時点に MERGE_HEAD があることの証明(無ければ、差し込みが失敗する)
# 取り込みを中断した後に残る変化。2 回目の事前検査が拒んだときの旧版(`N-precheck-again-refused`)と同じ。
MERGING = sorted(['repo/.git/AUTO_MERGE', 'repo/.git/MERGE_HEAD', 'repo/.git/MERGE_MODE', 'repo/.git/MERGE_MSG', 'repo/.git/index', 'repo/.git/logs/refs/remotes/origin/main', 'repo/.git/objects/<object>', 'repo/.git/refs/remotes/origin/main', 'repo/f.txt', 'repo/their.txt', 'repo/version.txt'])
ERRNO = lambda name: act('errno', name=name)
HIDDEN = lambda w: [SECRET_TEXT.strip().encode()]


def ready(name, *more):
    """`name` のコマンドの準備に、`more` を続けた物。"""
    return both(MAKERS[name][2], *more)


def adder(add, group):
    def one(label, name, step, *more, template=None, **kw):
        add(f'{group}-{label}', group, *(step if isinstance(step, list) else [step]), setup=ready(name, *more), template=template or MAKERS[name][1], **kw)
    return one


# ---------------------------------------------------------------- 群 A(通信の上限)

def group_a(add):
    a = adder(add, 'A')
    for value in ('1', '120', '001'):
        env, label = {'INTEGRATE_GUARD_NET_TIMEOUT': value}, 'three-digits' if value == '001' else value
        short = value != '120'
        asleep = lambda words, merging: dict(stops=(Stop(words, 'before', 'sleep', 30, merging, status=None),), timeout=30) if short else {}
        a(f'net-{label}-merge', 'merge', merge(env=env, **asleep(' fetch ', False)))
        a(f'net-{label}-stage-resolved', 'stage-resolved', stage(env=env))
        a(f'net-{label}-commit', 'commit', commit(env=env, **asleep(COMMIT, True)))


# ---------------------------------------------------------------- 群 B(子の起動)

def report(name):
    """子が受け取った引数・環境・今のフォルダ・標準入力を、作業場所へ書くスクリプト。"""
    return ("{ for a in \"$@\"; do printf '[%s]' \"$a\"; done; echo; env | sort; pwd; for n in 3 4 5 6 7 8 9; do if ( : >&$n ) 2>/dev/null; then echo open $n; fi; done; cat; } "
            f'> "$REPORT/child-{name}"\n')


def group_b(add):
    b = adder(add, 'B')
    where = lambda w: {'REPORT': str(w.root), 'GIT_NO_LAZY_FETCH': '0', 'GIT_TERMINAL_PROMPT': '1', 'GIT_LITERAL_PATHSPECS': None}
    for name, (make, _, _) in MAKERS.items():
        b(f'precheck-refused-{name}', name, make(full=True), refused)
        b(f'precheck-needs-accept-{name}', name, make(full=True), suspicious)
        b(f'precheck-not-repository-{name}', name, make(args=lambda w: {'dir': w.home}, full=True))
        b(f'precheck-subdirectory-{name}', name, make(args=lambda w: {'dir': w.repo / 'sub'}, full=True))
        b(f'precheck-cannot-start-{name}', name, make(at=[point('run', 'before', 1, ERRNO('ENOENT'), subject='diff-snapshot.sh')]))
        b(f'precheck-timeout-{name}', name, make(stub='exec sleep 20\n', contract={'PRECHECK_TIMEOUT': 1}, timeout=30))
        b(f'child-precheck-{name}', name, make(stub=report('precheck'), env=where, stdin=b'kept\n'))
    b('child-origin-merge', 'merge', merge(origin_stub=report('origin') + answered(GOOD), env=where, stdin=b'kept\n'))
    b('child-secret-merge', 'merge', merge(secret_stub='[ "$REPORT" ] && ' + report('secret') + "printf '.env\\0.env.*\\0.dev.vars\\0'\n", env=where, stdin=b'kept\n'))
    group_b_ignored(b)
    group_b_layout(b)
    group_b_exe(b)


def group_b_ignored(b):
    """SIGCHLD を無視した起動。Linux では、どちらの版も子の終わり方を受け取れない(R4V-1 の単位の判断。2026-12-28)。"""
    ignoring = {'sigchld': 'ignore'}
    # Mac の期待は、Mac で流す前に固定した見込み。違えば不合格になり、両版の実測が出る。自動では合わせない。
    # 根拠: Mac の OS は、無視していても終わった子を残すので、旧版(CPython の `subprocess` の `waitpid`)は本当の終了値を受け取る。R4M-1 の 12 件が、Mac 2 機種で
    # そうだった。だから、無視しない起動と同じ結果になる(同じ動作の件を、コメントで添える)。残る index も両版で同じになるので、固定の期待でなく、互いに比べる。
    told = lambda command, message='', line=None, made=(), tools=('git', 'grep'), **fields: {
        'step': {'check': 'same', 'calls': True, 'rust': None, 'rows': None, 'sigchld': passed(*tools)}, 'wanted': foretold(command, message, line, made, **fields)}
    heads = ['repo/.git/logs/HEAD', 'repo/.git/logs/refs/heads/task/x']
    merged = ['repo/.git/COMMIT_EDITMSG', 'repo/.git/index', *heads, 'repo/.git/logs/refs/remotes/origin/main', 'repo/.git/objects/<object>', 'repo/.git/refs/heads/task/x',
              'repo/.git/refs/remotes/origin/main', 'repo/f.txt', 'repo/their.txt', 'repo/version.txt']
    committed = ['repo/.git/AUTO_MERGE', 'repo/.git/COMMIT_EDITMSG', 'repo/.git/MERGE_HEAD', 'repo/.git/MERGE_MODE', 'repo/.git/MERGE_MSG', *heads, 'repo/.git/objects/<object>',
                 'repo/.git/refs/heads/task/x']
    # `merge` は、`MERGE_HEAD` が無いという答えも 0 と読み、必ず止まる。
    b('sigchld-merge', 'merge', merge(launch=ignoring, sigchld=passed('git')),
      # `MERGE_HEAD` が無いという答え(終了 1)が届くので、761 行を通って merge まで進む(`B-exe-unchanged-merge` と同じ)。
      mac=told('merge', made=merged, result='merged', base_sha='<oid1>', reviewed_sha='<oid2>', merge_base='<oid3>', head='<oid4>', overlap=['f.txt'], exclude_globs=DEFAULT_GLOBS))
    # 失敗する子が無いので、Linux の結果とも同じ(`B-exe-unchanged-stage-resolved`・`B-exe-unchanged-commit`)。
    b('sigchld-stage-resolved', 'stage-resolved', stage(launch=ignoring, sigchld=passed('git', 'grep')),
      mac=told('stage-resolved', made=['repo/.git/index', 'repo/.git/objects/<object>'], result='resolved', head='<oid2>', problem_paths=['f.txt']))
    b('sigchld-commit', 'commit', commit(launch=ignoring, sigchld=passed('git', 'grep')),
      mac=told('commit', made=committed, result='committed', merge_base='<oid3>', head='<oid4>', overlap=['f.txt'], problem_paths=['f.txt']))
    # 子の失敗を旧版が見落とす件は、Rust だけが止まる(R4V の決定。2026-12-27)。残る index も違うので、両版を固定の期待と比べる。
    three = together(stopped(forked({'f.txt': text({10: 'mine'}), 'a.txt': 'w\n', 'n': 'w\n'}, {'f.txt': text({10: 'theirs'}), 'a.txt': 't\n', 'n': 't\n'})), files(f__txt='s\n', a__txt='s\n', n=None))
    add_fails = lambda n: [rule('git', n, ' add -- ', 'exit', '128')]
    rows = lambda old, new: {'old': old, 'new': new}
    base = ['repo/.git/index', 'repo/.git/objects/<object>']
    index = lambda made: [name for name in base if made]
    for label, rules, message, kept, made in (
            ('add-first-fails', add_fails(1), 'git add が失敗した', rows({'f.txt': [0], 'n': []}, {}), False),
            ('add-second-fails', add_fails(2), 'git add が失敗した', rows({'a.txt': [0], 'n': []}, {'a.txt': [0]}), True),
            ('remove-fails', [rule('git', 1, ' update-index ', 'exit', '128')], 'git update-index が失敗した', rows({'a.txt': [0], 'f.txt': [0]}, {'a.txt': [0], 'f.txt': [0]}), True)):
        b(f'sigchld-stage-{label}', 'stage-resolved', stage(launch=ignoring, rules=rules, check='differ', calls=False, sigchld=passed('git', 'grep'), rows=kept, rust={**refusal(message), 'made': index(made)}), three,
          mac=told('stage-resolved', message, 173, index(made)))  # 173 行の `git()` で止まる(`O-add-first-fails`・`O-add-second-fails`・`O-remove-fails` と同じ)
    # 事前検査の終了 7 が届くので、どのコマンドも 189 行で、git を起動する前に止まる(`B-precheck-refused-*` と同じ)。
    stops = lambda command: told(command, PRECHECK_TEXT, 189, tools=())
    left = lambda message, **kw: dict(launch=ignoring, check='differ', calls=False, rust=refusal(message), rows=rows({}, {}), **kw)
    ways = lambda old, new: {'old': passed(*old)['old'], 'new': passed(*new)['new']}
    b('sigchld-stage-precheck-refused', 'stage-resolved', stage(stub='exit 7\n', sigchld=ways(('git', 'grep'), ()), **{**left(PRECHECK_TEXT), 'rows': rows({'f.txt': [0]}, {})}), mac=stops('stage-resolved'))
    b('sigchld-commit-precheck-refused', 'commit', commit(stub='exit 7\n', sigchld=ways(('git', 'grep'), ()), **left(PRECHECK_TEXT)), mac=stops('commit'))
    # commit の 3 件は、失敗した git の 173 行で止まる(`P-fails-write-tree-1`・`P-commit-fails-before`・`P-fails-ls-files-1` と同じ)。
    for label, words, message, new, made in (('write-tree-fails', ' write-tree', 'git write-tree が失敗した', ('git', 'grep'), []), ('commit-fails', COMMIT, 'git commit が失敗した', ('git', 'grep'), ['repo/.git/objects/<object>']),
                                             ('listing-fails', ' ls-files ', 'git ls-files が失敗した', ('git',), [])):
        b(f'sigchld-commit-{label}', 'commit', commit(rules=[rule('git', 1, words, 'exit', '1')], sigchld=ways(('git', 'grep'), new), **{**left(message), 'rust': {**refusal(message), 'made': made}}),
          mac=told('commit', message, 173, made, new, merge_base='<oid3>'))
    b('sigchld-merge-precheck-refused', 'merge', merge(stub='exit 7\n', sigchld=ways(('git',), ()), **left(PRECHECK_TEXT)), mac=stops('merge'))


def group_b_layout(b):
    """`bash`・隣のスクリプト・PyYAML が無い配置。旧版は止まり、Rust は、ふつうの配置の旧版と同じ(2026-11-11 23:19・12-25 の決定)。"""
    lacking = lambda name: lambda w: setattr(w.slot, 'missing', name)
    tools = '道具(2026-11-11 23:19)'
    for name, (make, _, _) in MAKERS.items():
        for label, layout, before in (('no-bash', 'no-bash', None), ('no-snapshot-script', 'no-script', lacking(DIFF_SNAPSHOT.name))):
            b(f'layout-{label}-{name}', name, make(full=True, check='layout', layout=layout, reference=0, before=before, accept=tools))
            b(f'layout-{label}-{name}-refused', name, make(full=True, check='layout', layout=layout, reference=1, before=before), refused)
    for label, script in (('origin', ORIGIN), ('secret', PROGRAM)):
        b(f'layout-no-{label}-script-merge', 'merge', merge(full=True, check='layout', layout='no-script', reference=0, before=lacking(script), accept=tools))
    other = lambda w: w.git('config', 'remote.origin.mirror', 'true') and None
    b('layout-no-origin-script-merge-refused', 'merge', merge(full=True, check='layout', layout='no-script', reference=1, before=lacking(ORIGIN), args=lambda w: {'repo': 'github.com/o/other'}), other)
    profile = prepared(forked({**WORK, '.claude/project-profile.yml': INI}, THEIRS))
    b('layout-no-yaml-merge', 'merge', merge(full=True, check='layout', layout='no-yaml', reference=0, accept='PyYAML(2026-12-25)'), profile)
    b('layout-no-yaml-merge-bad', 'merge', merge(full=True, check='layout', layout='no-yaml', reference=1), prepared(forked({**WORK, '.claude/project-profile.yml': 'a: [\n'}, THEIRS)))


def group_b_exe(b):
    """実行物の差し替え・消失・権限の変化。Rust だけの条件(R4V の決定。2026-12-27)。旧版は最後まで進む。"""
    guard = lambda w: str(w.slot.aux / 'exe/guard')
    gone = '自分の実行ファイルを確かめられない'
    swaps = {'removed': lambda w: [act('remove', guard(w))], 'chmod': lambda w: [act('chmod', guard(w), mode=0o700)], 'touched': lambda w: [act('utime', guard(w), mtime_ns=1767225600000000000)],
             'renamed-over': lambda w: [act('write', guard(w) + '.new', data='#!/bin/sh\nexit 0\n'), act('chmod', guard(w) + '.new', mode=0o755), act('rename', guard(w) + '.new', to=guard(w))]}
    message = lambda name: gone if name == 'removed' else CHANGED_TEXT
    fields = dict(copy_exe=True, check='differ', calls=False)
    for name, actions in swaps.items():
        for when in ('before-spawn', 'after-wait'):
            b(f'exe-{name}-{when}-origin', 'merge', merge(full=True, rust=refusal(message(name)), rust_at=lambda w, a=actions, s=when: [point('exe:' + s, 'before', 1, *a(w), subject=ORIGIN)], **fields))
            for command in ('stage-resolved', 'commit'):
                b(f'exe-{name}-{when}-{command}', command, MAKERS[command][0](full=True, rust=refusal(message(name)), rust_at=lambda w, a=actions, s=when: [point('exe:' + s, 'before', 1, *a(w), subject=DIFF_SNAPSHOT.name)], **fields))
        # `git merge` の後に変わると、2 回目の事前検査の起動の前で止まる。取り消しに使う環境も作れないので、
        # 取り消しの git を動かさずに、途中のまま残す。
        b(f'exe-{name}-after-merge', 'merge', merge(full=True, rust={**refusal('取り込みの途中の状態が残った'), 'made': MERGING}, rust_at=lambda w, a=actions: [point('run', 'after', 1, PROOF(w), *a(w), subject='merge')], **fields))
    for name, (make, _, _) in MAKERS.items():
        b(f'exe-unchanged-{name}', name, make(copy_exe=True, full=True))


# ---------------------------------------------------------------- 群 G(途中の変化)

ENTRY_SITES = [('stat', 'before', 1), ('stat', 'after', 1), ('open', 'before', 1), ('open', 'after', 1), ('fstat', 'after', 1), ('read', 'before', 1), ('read', 'after', 1), ('read', 'before', 2), ('fstat', 'before', 2), ('fstat', 'after', 2),
               ('stat', 'before', 2), ('stat', 'after', 2)]
# `merge` は、取り込みの前にも同じファイルを 1 回読む。その 1 回分の呼出しの数。
FIRST_READ = {'stat': 2, 'open': 1, 'fstat': 2, 'read': 2}


def group_g(add):
    g = adder(add, 'G')
    target = lambda w: w.repo / 'f.txt'
    solved = text({10: 'solved'}).encode()
    changing = lambda make, call, phase, n, actions, **kw: make(unopened=('.env.local',), at=lambda w: [point(f'read_entry:{call}', phase, n, *actions(w), subject='f.txt')], **kw)
    for call, phase, n in ENTRY_SITES:
        # 変化の種類の全部は、同じ読み取りを `worktree` で確かめている(`G-entry-*`)。ここは、読んだ結果の使い方が分かれる種類だけ。
        for change, actions in moves(target, solved, 'a.txt').items():
            if change in ('replaced', 'grown', 'removed', 'link', 'fifo'):
                g(f'stage-{call}-{phase}-{n}-{change}', 'stage-resolved', changing(stage, call, phase, n, actions), hidden=HIDDEN)
            if change in ('replaced', 'grown', 'removed', 'link'):
                g(f'commit-{call}-{phase}-{n}-{change}', 'commit', changing(commit, call, phase, n, actions), hidden=HIDDEN)
        for change, actions in moves(target, b'<<<<<<< x\n', 'a.txt').items():
            if change in ('replaced', 'removed', 'link'):
                g(f'merge-{call}-{phase}-{n}-{change}', 'merge', changing(merge, call, phase, n + FIRST_READ[call], actions), template='conflict', hidden=HIDDEN)
    for name in ('ENOENT', 'EACCES', 'EIO'):
        for command, (make, _, _) in MAKERS.items():
            first = FIRST_READ if command == 'merge' else {'stat': 0, 'open': 0, 'read': 0}
            for call in ('stat', 'open', 'read'):
                g(f'{command}-{call}-fails-{name}', command, make(at=[point(f'read_entry:{call}', 'before', 1 + first[call], ERRNO(name), subject='f.txt')]), template='conflict' if command == 'merge' else None)
    # 種類の確かめ(2 回目の読み取り)の間だけの変化。
    for change, actions in moves(target, solved, 'a.txt').items():
        g(f'commit-kind-{change}', 'commit', changing(commit, 'stat', 'before', 3, actions))
    # 結果のファイル。
    result = lambda w: w.result
    for command in ('stage-resolved', 'commit'):
        make = MAKERS[command][0]
        for call, phase, n in ENTRY_SITES[1:7] + ENTRY_SITES[8:10]:
            for change, actions in moves(result, b'{}').items():
                if change in ('replaced', 'removed', 'link'):
                    g(f'{command}-result-{call}-{phase}-{n}-{change}', command, make(at=lambda w, v=(call, phase, n), a=actions: [point(f'read_json_file:{v[0]}', v[1], v[2], *a(w), subject='merge.json')]))
        g(f'{command}-result-changes-after-reading', command, make(at=lambda w: [point('run', 'before', 1, act('write', w.result, data='{}'), subject='diff-snapshot.sh')]))
    group_g_collisions(g)
    group_g_between(g)


def group_g_collisions(g):
    """取り込み先が足すパスの確かめ(`lstat`)の間の変化。"""
    nested = prepared(forked(WORK, {**THEIRS, 'new/deep/x.txt': 'x\n'}))
    folder, name = lambda w: w.repo / 'new', lambda w: w.repo / 'their.txt'
    appears = {'file': lambda w: [act('write', name(w), data='mine\n')], 'same-file': lambda w: [act('write', name(w), data='their\n')], 'link': lambda w: [act('symlink', name(w), to='a.txt')], 'dangling': lambda w: [act('symlink', name(w), to='nowhere')],
               'folder': lambda w: [act('mkdir', name(w))]}
    # `after` は、確かめが「無い」と答えた後(`git merge` の直前)。
    when = lambda phase, path, actions: lambda w: [point('name_collisions:lstat', 'before', 1, *actions(w), subject=str(path(w))) if phase == 'before' else point('run', 'before', 1, *actions(w), subject='merge')]
    for label, actions in appears.items():
        for phase in ('before', 'after'):
            g(f'collision-{phase}-{label}', 'merge', merge(at=when(phase, name, actions)))
    parents = {'file': lambda w: [act('write', folder(w), data='mine\n')], 'link': lambda w: [act('symlink', folder(w), to='sub')], 'folder': lambda w: [act('mkdir', folder(w))]}
    for label, actions in parents.items():
        for phase in ('before', 'after'):
            g(f'collision-parent-{phase}-{label}', 'merge', merge(at=when(phase, folder, actions)), nested)
    g('collision-goes-away', 'merge', merge(at=lambda w: [point('name_collisions:lstat', 'before', 1, act('remove', name(w)), subject=str(name(w)))]), wrote('repo/their.txt', 'mine\n'))
    g('collision-folder-becomes-link', 'merge', merge(at=lambda w: [point('name_collisions:lstat', 'after', 1, act('rename', folder(w), to=w.root / 'moved'), act('symlink', folder(w), to='../moved'), subject=str(folder(w)))]), nested,
      wrote('repo/new/mine', 'x\n'))
    for error in ('ENOENT', 'EACCES', 'ENOTDIR', 'ELOOP', 'EIO'):
        g(f'collision-fails-{error}', 'merge', merge(at=lambda w, e=error: [point('name_collisions:lstat', 'before', 1, ERRNO(e), subject=str(name(w)))]))


def group_g_between(g):
    """git の起動の間の、参照・index・作業ツリーの変化。"""
    ref = lambda w: w.repo / '.git/refs/heads/task/x'
    late = '<<<<<<< late\n'
    g('stage-file-changes-before-digest', 'stage-resolved', stage(at=lambda w: [point('run', 'before', 1, act('write', w.repo / 'f.txt', data=late), subject='ls-files')]))
    g('stage-file-changes-before-add', 'stage-resolved', stage(at=lambda w: [point('run', 'before', 1, act('write', w.repo / 'f.txt', data=late), subject='add')]))
    g('stage-file-becomes-link-before-add', 'stage-resolved', stage(at=lambda w: [point('run', 'before', 1, act('remove', w.repo / 'f.txt'), act('symlink', w.repo / 'f.txt', to='.env.local'), subject='add')]))
    g('stage-other-file-changes-before-add', 'stage-resolved', stage(at=lambda w: [point('run', 'before', 1, act('write', w.repo / 'a.txt', data='late\n'), subject='add')]))
    g('stage-merge-head-goes-before-add', 'stage-resolved', stage(at=lambda w: [point('run', 'before', 1, act('remove', w.repo / '.git/MERGE_HEAD'), subject='add')]))
    g('stage-head-moves-after-check', 'stage-resolved', stage(at=lambda w: [point('run', 'after', 2, act('write', ref(w), data=w.oid('base') + '\n'), subject='rev-parse')]))
    g('stage-config-changes-after-precheck', 'stage-resolved', stage(full=True, at=lambda w: [point('run', 'after', 1, act('append', w.repo / '.git/config', data='[core]\n\tautocrlf = true\n'), subject='diff-snapshot.sh')]))
    g('commit-merge-head-goes-before-commit', 'commit', commit(at=lambda w: [point('run', 'before', 1, act('remove', w.repo / '.git/MERGE_HEAD'), subject='commit')]))
    g('commit-merge-head-changes-before-commit', 'commit', commit(at=lambda w: [point('run', 'before', 1, act('write', w.repo / '.git/MERGE_HEAD', data=w.oid('base') + '\n'), subject='commit')]))
    g('commit-head-moves-before-commit', 'commit', commit(at=lambda w: [point('run', 'before', 1, act('write', ref(w), data=w.oid('base') + '\n'), subject='commit')]))
    g('commit-file-changes-before-commit', 'commit', commit(at=lambda w: [point('run', 'before', 1, act('write', w.repo / 'f.txt', data=late), subject='commit')]))
    g('commit-hook-appears-before-commit', 'commit', commit(at=lambda w: [point('run', 'before', 1, act('mkdir', w.repo / '.git/hooks'), act('write', w.repo / '.git/hooks/commit-msg', data='#!/bin/sh\nexit 1\n'), act('chmod', w.repo / '.git/hooks/commit-msg', mode=0o755), subject='commit')]))
    g('merge-head-moves-before-merge', 'merge', merge(at=lambda w: [point('run', 'before', 1, act('write', ref(w), data=w.oid('base') + '\n'), subject='merge')]))
    g('merge-reference-moves-before-merge', 'merge', merge(at=lambda w: [point('run', 'before', 1, act('write', w.repo / '.git/refs/remotes/origin/main', data=w.oid('base') + '\n'), subject='merge')]))
    g('merge-reference-moves-after-reading', 'merge', merge(at=lambda w: [point('run', 'after', 5, act('write', w.repo / '.git/refs/remotes/origin/main', data=w.oid('base') + '\n'), subject='rev-parse')]))
    g('merge-file-changes-before-merge', 'merge', merge(at=lambda w: [point('run', 'before', 1, act('write', w.repo / 'version.txt', data='late\n'), subject='merge')]))
    g('merge-other-file-changes-before-merge', 'merge', merge(at=lambda w: [point('run', 'before', 1, act('write', w.repo / 'a.txt', data='late\n'), subject='merge')]))
    g('merge-file-changes-after-merge', 'merge', merge(at=lambda w: [point('run', 'after', 1, act('write', w.repo / 'a.txt', data='late\n'), subject='merge')]))
    g('merge-tracked-clean-then-changes', 'merge', merge(at=lambda w: [point('run', 'after', 1, act('write', w.repo / 'a.txt', data='late\n'), subject='status')]))


# ---------------------------------------------------------------- 群 H(止める所。想定の外の出力)

def group_h(add):
    h = adder(add, 'H')
    out = lambda n, words, data, tool='git': [rule(tool, n, words, 'out', data.hex())]
    row, oid = b'100644 %s %s\tf.txt\0', b'a' * 40
    rows = {'no-final-nul': row[:-1] % (oid, b'0'), 'few-fields': b'100644 0\tf.txt\0', 'many-fields': b'100644 a b 0\tf.txt\0', 'no-tab': b'100644 a 0\0', 'two-tabs': b'100644 a 0\tf\t.txt\0', 'empty-record': b'\0', 'empty': b'', 'not-utf8': b'100644 \xff 0\tf.txt\0',
            'stage-word': row % (oid, b'x'), 'stage-wide': row % (oid, '２'.encode()), 'stage-plus': row % (oid, b'+2'), 'stage-under': row % (oid, b'1_0'), 'stage-empty': row % (oid, b''), 'stage-big': row % (oid, b'9' * 30), 'stage-minus': row % (oid, b'-0'), 'stage-too-long': row % (oid, b'9' * 4301),
            'wide-space': '100644\u3000{}\u20030\tf.txt\0'.format('a' * 40).encode(), 'odd-name': b'100644 %s 1\tx\xff\0' % oid, 'twice': row % (oid, b'2') + row % (oid, b'2'), 'order': b'100644 %s 0\tz\0100644 %s 0\ta\0' % (oid, oid)}
    for label, data in rows.items():
        h(f'listing-{label}-stage-resolved', 'stage-resolved', stage(rules=out(1, ' ls-files ', data)))
        h(f'listing-last-{label}-stage-resolved', 'stage-resolved', stage(rules=out(2, ' ls-files ', data)))
        h(f'listing-{label}-commit', 'commit', commit(rules=out(1, ' ls-files ', data)))
        h(f'listing-second-{label}-commit', 'commit', commit(rules=out(2, ' ls-files ', data)))
        h(f'listing-{label}-merge', 'merge', merge(rules=out(1, ' ls-files ', data)))
    settings = {'no-final-nul': b'merge.x.driver', 'only-nul': b'\0', 'driver': b'merge.x.driver\0', 'not-utf8': b'merge.\xff.driver\0', 'other-key': b'merge.x.drive\0', 'long-s': 'merge.x.\u017fdriver\0'.encode(), 'kelvin': 'MERGE.\u212a.DRIVER\0'.encode(),
                'dotted-i': 'merge.\u0130.driver\0'.encode(), 'just-driver': b'merge.driver\0', 'space-first': b' merge.x.driver\0', 'newline': b'merge.x\n.driver\0', 'next-line': 'merge.x\u0085.driver\0'.encode(), 'second': b'merge.x.name\0MERGE.default\0'}
    for label, data in settings.items():
        h(f'config-{label}', 'merge', merge(rules=out(1, ' config ', data)))
    fetches = {'odd': b'local\0', 'no-final-nul': b'local\0core.askpass\nx', 'empty': b'', 'not-utf8': b'local\0credential.\xff.helper\nx\0', 'no-value': b'local\0core.askpass\0', 'global': b'global\0core.askpass\nx\0', 'command': b'command\0core.askpass\nx\0',
               'worktree': b'worktree\0Core.GitProxy\nx\0', 'kelvin': 'local\0\u212aore.askpass\nx\0'.encode(), 'like': b'local\0credential.helpers\nx\0', 'second': b'local\0a.b\nx\0local\0credential.helper\n\0', 'system': b'system\0credential.helper\nx\0'}
    for label, data in fetches.items():
        h(f'fetch-setting-{label}', 'merge', merge(rules=out(1, ' --show-scope ', data)))
    for label, data in {'empty': b'', 'spaces': '\u3000refs/heads/task/x\u2028\n'.encode(), 'other': b'refs/heads/task/y\n', 'not-utf8': b'\xff\n'}.items():
        for command, (make, _, _) in MAKERS.items():
            h(f'symbolic-ref-{label}-{command}', command, make(rules=out(1, ' symbolic-ref ', data)))
        h(f'symbolic-ref-after-{label}-commit', 'commit', commit(rules=out(2, ' symbolic-ref ', data)))
    for label, data in {'empty': b'', 'garbage': b'zzz\n', 'not-utf8': b'\xff\n', 'two-lines': b'a\nb\n'}.items():
        h(f'merge-head-{label}-stage-resolved', 'stage-resolved', stage(rules=out(1, '--verify MERGE_HEAD', data)))
        h(f'base-{label}-merge', 'merge', merge(rules=out(1, '--verify refs/remotes/origin/main', data)))
        h(f'write-tree-{label}-commit', 'commit', commit(rules=out(1, ' write-tree', data)))
        h(f'write-tree-{label}-merge', 'merge', merge(rules=out(1, ' write-tree', data)))
        h(f'head-after-{label}-commit', 'commit', commit(rules=out(2, '--verify HEAD', data)))
        h(f'rev-list-{label}-commit', 'commit', commit(rules=out(1, ' rev-list ', data)))
    h('rev-list-wide-spaces-commit', 'commit', commit(rules=lambda w: out(1, ' rev-list ', '\u3000'.join(('x', w.oid('work'), w.oid('theirs'))).encode())))
    h('merge-bases-empty-merge', 'merge', merge(rules=out(3, ' merge-base ', b'')))
    h('merge-bases-twice-merge', 'merge', merge(rules=lambda w: out(3, ' merge-base ', f'{w.oid("base")}\n{w.oid("base")}\n'.encode())))
    for label, data in {'short': b' M\0', 'no-space': b' Mxa.txt\0', 'no-final-nul': b' M a.txt', 'untracked-only': b'?? a.txt\0', 'staged-only': b'M  a.txt\0', 'empty-path': b' M \0', 'not-utf8': b' M \xff\0', 'renamed': b'R  a.txt\0f.txt\0'}.items():
        for command, (make, _, _) in MAKERS.items():
            h(f'status-{label}-{command}', command, make(rules=out(1, ' status ', data)))
    # 結果の書き出しの失敗。`merge` と `commit` は、commit を作った後に起きる。
    for command, (make, _, _) in MAKERS.items():
        fails = lambda *errors: [point('emit', 'before', number, ERRNO(error)) for number, error in enumerate(errors, 1)]
        h(f'emit-fails-{command}', command, make(at=fails('EIO')))
        h(f'emit-fails-twice-{command}', command, make(at=fails('EIO', 'EPIPE'), traceback='main'))
        h(f'emit-fails-after-refusal-{command}', command, make(stub='exit 3\n', at=fails('EIO'), traceback='main'))
        h(f'print-fails-{command}', command, make(stub='exit 3\n', at=[point('print', 'before', 1, ERRNO('EIO'))], traceback='main'))
        h(f'timeout-status-{command}', command, make(rules=[rule('git', 1, ' status ', 'sleep', '20')], contract={'GIT_TIMEOUT': 4}, timeout=30))
    h('emit-fails-after-secret-overlap', 'commit', commit(at=[point('emit', 'before', 1, ERRNO('EIO'))], traceback='main'), together(wrote('repo/.env.local', 'x\n'), lambda w: w.git('add', '.env.local')))


# ---------------------------------------------------------------- 群 I(信号と終わり方)

def group_i(add):
    i = adder(add, 'I')
    cut = lambda make, function='run', **kw: make(check='signal', traceback=function, **kw)
    send = lambda words, when, number, merging, **kw: (Stop(words, when, 'signal', int(number), merging, **kw),)
    # 本物の git を流す前と流した後の、親だけへの SIGINT。`git merge` の間と、commit の中断の間は、途中の状態が残る。
    i('sigint-in-merge-before', 'merge', cut(merge, stops=send(MERGE, 'before', signal.SIGINT, False, status=None)))
    i('sigint-in-merge-after', 'merge', cut(merge, stops=send(MERGE, 'after', signal.SIGINT, True)))
    i('sigint-in-merge-after-conflict', 'merge', cut(merge, stops=send(MERGE, 'after', signal.SIGINT, True, status=1)), template='conflict')
    i('sigint-in-fetch-before', 'merge', cut(merge, stops=send(' fetch ', 'before', signal.SIGINT, False, status=None)))
    i('sigint-in-fetch-after', 'merge', cut(merge, stops=send(' fetch ', 'after', signal.SIGINT, False)))
    i('sigint-in-first-look', 'merge', cut(merge, stops=send('--verify MERGE_HEAD', 'after', signal.SIGINT, True, n=2)))
    # 取り込んだ後の確かめと commit の間は、受け止めて中断し、終了 1 になる。
    for label, words, n in (('second-look', '--verify MERGE_HEAD', 3), ('unmerged', ' ls-files ', 2), ('write-tree', ' write-tree', 1), ('diff', ' diff --text ', 1), ('last-status', ' status ', 2)):
        i(f'sigint-in-{label}', 'merge', merge(stops=send(words, 'after', signal.SIGINT, True, n=n)))
    i('sigint-in-conflict-review', 'merge', merge(stops=send(' ls-files ', 'after', signal.SIGINT, True, n=3)), template='conflict')
    i('sigint-in-merge-commit-before', 'merge', merge(stops=send(COMMIT, 'before', signal.SIGINT, True, status=None)))
    i('sigint-in-merge-commit-after', 'merge', merge(stops=send(COMMIT, 'after', signal.SIGINT, False, tip='new')))
    i('sigint-in-merge-verify', 'merge', merge(stops=send(' rev-list ', 'after', signal.SIGINT, False, tip='new')))
    i('sigint-in-precheck-again', 'merge', merge(stub='if [ -e "$COUNT" ]; then sleep 0.5; kill -INT $PPID; exec sleep 3; fi\n: > "$COUNT"\n', env=lambda w: {'COUNT': str(w.slot.aux / 'count')}))
    i('sigint-in-grep-after-merge', 'merge', merge(rules=[rule('grep', 3, '', 'sigint', '0')]))
    # 中断の間の SIGINT は、受け止めない。
    broken = Stop(' write-tree', 'before', 'exit', 128, True, status=None)
    i('sigint-in-abort-before', 'merge', cut(merge, stops=(broken, *send(ABORT, 'before', signal.SIGINT, True, status=None))))
    i('sigint-in-abort-after', 'merge', cut(merge, stops=(broken, *send(ABORT, 'after', signal.SIGINT, False))))
    i('sigint-in-abort-look', 'merge', cut(merge, stops=(broken, *send('--verify MERGE_HEAD', 'after', signal.SIGINT, True, n=4))))
    i('sigint-in-stage-add-before', 'stage-resolved', cut(stage, stops=send(' add -- ', 'before', signal.SIGINT, True, status=None)))
    i('sigint-in-stage-add-after', 'stage-resolved', cut(stage, stops=send(' add -- ', 'after', signal.SIGINT, True)))
    i('sigint-in-stage-listing', 'stage-resolved', cut(stage, stops=send(' ls-files ', 'after', signal.SIGINT, True, n=2)))
    i('sigint-in-commit-before', 'commit', cut(commit, stops=send(COMMIT, 'before', signal.SIGINT, True, status=None)))
    i('sigint-in-commit-after', 'commit', cut(commit, stops=send(COMMIT, 'after', signal.SIGINT, False, tip='new')))
    i('sigint-in-commit-verify', 'commit', cut(commit, stops=send(' rev-list ', 'after', signal.SIGINT, False, tip='new')))
    # 偽物も、中継と同じく 0.5 秒待って送る(起動の途中に届く競り合いは比べない)。
    i('sigint-in-origin-child', 'merge', cut(merge, 'tool', origin_stub='sleep 0.5\nkill -INT $PPID\nexec sleep 3\n'))
    i('sigint-in-secret-child', 'merge', cut(merge, 'secret_globs', secret_stub='sleep 0.5\nkill -INT $PPID\nexec sleep 3\n'))
    # 事前検査が `rev-parse` を待つ間の、事前検査の子だけへの SIGINT。本体は、子の失敗を見て止まる。
    for n in (1, 2):
        i(f'sigint-to-precheck-child-{n}', 'merge', merge(full=True, child_signal=(' rev-parse ', n, signal.SIGINT), untouched=True), linux_only='送り先の子を /proc で選ぶ')
    # SIGTERM と SIGKILL は、どちらの版も後始末をせずに終わる。
    for label, number in (('sigterm', signal.SIGTERM), ('sigkill', signal.SIGKILL)):
        i(f'{label}-in-merge-before', 'merge', merge(stops=send(MERGE, 'before', number, False, status=None)))
        i(f'{label}-in-merge-after', 'merge', merge(stops=send(MERGE, 'after', number, True)))
        i(f'{label}-in-merge-commit-before', 'merge', merge(stops=send(COMMIT, 'before', number, True, status=None)))
        i(f'{label}-in-merge-commit-after', 'merge', merge(stops=send(COMMIT, 'after', number, False, tip='new')))
        i(f'{label}-in-commit-before', 'commit', commit(stops=send(COMMIT, 'before', number, True, status=None)))
        i(f'{label}-in-commit-after', 'commit', commit(stops=send(COMMIT, 'after', number, False, tip='new')))
        i(f'{label}-in-stage-add', 'stage-resolved', stage(stops=send(' add -- ', 'after', number, True)))
    group_i_sites(i)
    group_i_launch(i)


def group_i_sites(i):
    """差し込みの地点での SIGINT。`merge` の取り込みの後だけは、受け止めて中断する。"""
    at = lambda site, phase, n, *first, **kw: (lambda w: [point(site, phase, n, *(action(w) for action in first), act('sigint'), **kw)])
    cut = lambda make, spec: make(check='signal', traceback='main', at=spec)
    sites = {
        'merge': [('run', 'before', 1, {}), ('run', 'before', 1, {'subject': 'fetch'}), ('run', 'after', 1, {'subject': 'fetch'}), ('run', 'before', 1, {'subject': 'merge'}), ('run', 'after', 1, {'subject': 'merge'}), ('run', 'after', 6, {'subject': 'rev-parse'}),
                  ('name_collisions:lstat', 'before', 1, {}), ('read_entry:open', 'after', 1, {'subject': 'f.txt'}), ('emit', 'before', 1, {}), ('emit', 'after', 1, {}), ('main:return', 'before', 1, {})],
        'stage-resolved': [('run', 'before', 1, {}), ('read_json_file:read', 'after', 1, {}), ('read_entry:read', 'after', 1, {}), ('run', 'before', 1, {'subject': 'add'}), ('run', 'after', 1, {'subject': 'add'}), ('emit', 'before', 1, {}), ('emit', 'after', 1, {}),
                           ('main:return', 'before', 1, {})],
        'commit': [('run', 'before', 1, {}), ('read_json_file:read', 'after', 1, {}), ('read_entry:read', 'after', 1, {}), ('run', 'before', 1, {'subject': 'commit'}), ('run', 'after', 1, {'subject': 'commit'}), ('run', 'after', 1, {'subject': 'rev-list'}), ('emit', 'before', 1, {}),
                   ('emit', 'after', 1, {}), ('main:return', 'before', 1, {})]}
    for command, points in sites.items():
        for site, phase, n, more in points:
            label = '-'.join([site.replace(':', '-'), *([more['subject'].replace('.', '-')] if 'subject' in more else []), phase, str(n)])
            i(f'sigint-{command}-{label}', command, cut(MAKERS[command][0], at(site, phase, n, **more)))
        i(f'sigint-ignored-{command}', command, MAKERS[command][0](launch={'sigint': 'ignore'}, at=[point('run', 'after', 2, act('sigint'))]))
    for label, site, phase, n, more in (('second-look', 'run', 'before', 7, {'subject': 'rev-parse'}), ('commit-before', 'run', 'before', 1, {'subject': 'commit'}), ('write-tree-after', 'run', 'after', 1, {'subject': 'write-tree'})):
        i(f'sigint-merging-{label}', 'merge', merge(at=at(site, phase, n, PROOF, **more)))
    i('sigint-merging-commit-after', 'merge', merge(at=at('run', 'after', 1, subject='commit')))
    i('sigint-merging-read-entry', 'merge', merge(at=at('read_entry:read', 'after', 3, PROOF, subject='f.txt')), template='conflict')


def group_i_launch(i):
    """標準出力・標準エラー・地域設定・今のフォルダ。素の旧版と比べるので、自分の子は本物を使う。"""
    refused_there = lambda w: {'dir': w.home}
    for command, (make, _, _) in MAKERS.items():
        plain = lambda **kw: make(raw=True, full=True, **kw)
        i(f'plain-{command}', command, plain())
        for stream in ('stdin', 'stdout', 'stderr'):
            i(f'closed-{stream}-{command}', command, plain(traceback='main' if stream == 'stdout' else None, launch={stream: 'close'}))
        i(f'stdout-pipe-closed-{command}', command, plain(launch={'stdout': 'pipe-closed'}))
        i(f'stdout-full-{command}', command, plain(launch={'stdout': 'full'}), linux_only='/dev/full が無い')
        i(f'stdout-dir-{command}', command, plain(check='fatal', launch={'stdout': 'dir'}))
        i(f'unbuffered-full-{command}', command, plain(env={'PYTHONUNBUFFERED': '1'}, traceback='main', launch={'stdout': 'full'}), linux_only='/dev/full が無い')
        i(f'unbuffered-pipe-closed-{command}', command, plain(env={'PYTHONUNBUFFERED': '1'}, traceback='main', launch={'stdout': 'pipe-closed'}))
        i(f'stderr-pipe-closed-refused-{command}', command, plain(args=refused_there, launch={'stderr': 'pipe-closed'}))
        i(f'pipe-stdin-{command}', command, plain(stdin=b'kept in the pipe\n'))
        for label, env in (('c', {'LC_ALL': 'C'}), ('unset', {'LC_ALL': None}), ('coerce-off', {'LC_ALL': None, 'PYTHONCOERCECLOCALE': '0'})):
            i(f'locale-{label}-{command}', command, plain(env=env))
        i(f'cwd-removed-{command}', command, plain(launch=lambda w: {'cwd': str(w.root / 'gone'), 'remove_cwd': True}), lambda w: (w.root / 'gone').mkdir(), linux_only='削除した今のフォルダの扱いが、Mac の OS で違う')
        # 権限 0 の作業場所: Linux では両版とも進む(#593 で S3D の部品を直した)。
        # Mac の見込み(流す前に固定): `getcwd` が失敗し、旧版も事前検査の子が止まる。3 コマンドとも事前検査は git と書き込みの前なので、R4M-1 の 6 件(Mac 2 機種で一致)と同じ形になる。
        for label, inner in (('cwd-unreadable', 'closed'), ('cwd-parent-unreadable', 'closed/inner')):
            i(f'{label}-{command}', command, plain(launch=lambda w, p=inner: {'cwd': str(w.root / p), 'chmod': [[str(w.root / 'closed'), 0]]}),
              lambda w, p=inner: (w.root / p).mkdir(parents=True), mac={'wanted': foretold(command, PRECHECK_TEXT, made=['closed'])})
    # UTF-8 でない文字・多言語の文字を、地域設定 C で出す。
    odd = prepared(forked({'日本': 'w\n'}, {'日本': 't\n'}))
    i('locale-c-japanese-conflict', 'merge', merge(raw=True, full=True, env={'LC_ALL': 'C'}), odd, template='conflict')


# ---------------------------------------------------------------- 群 J(版をまたぐ流れ)

def group_j(add):
    j = adder(add, 'J')
    keep = lambda name, *more: lambda w: (w.write(name, w.last_out), *(action(w) for action in more)) and None
    solve = files(f__txt='solved\n')
    solve_two = files(f__txt='solved\n', n=None)
    two = prepared(forked({**CONFLICT[0], 'n': 'w\n'}, {**CONFLICT[1], 'n': 't\n'}))
    orders = {'old-new-old': ('old', 'new', 'old'), 'new-old-new': ('new', 'old', 'new'), 'new-new-new': ('new', 'new', 'new')}
    for label, (first, second, third) in orders.items():
        for shape, setup, change in (('conflict', None, solve), ('removed', two, solve_two)):
            after = lambda make, by, **kw: make(new_by=by, loose_index=True, **kw)
            head = lambda w: w.git('rev-parse', 'HEAD').decode().strip()
            j(f'flow-{label}-{shape}', 'merge', [
                merge(full=True, new_by=first), stage(full=True, before=keep('merge.json', change), new_by=second), commit(full=True, new_by=third),
                after(check, first, args=lambda w: {'sha': head(w)}), after(worktree, second, args=lambda w: {'head': head(w)})], setup, template='conflict')
        reviewed = lambda name: [merge(full=True, new_by=first), commit(full=True, before=keep('merge.json'), new_by=second)]
        j(f'flow-{label}-diff-changed', 'merge', reviewed(label), template='near')
        j(f'flow-{label}-two-ancestors', 'merge', reviewed(label), template='crossed')
        # `merge` の結果を、もう一方の版の `exclude` の `--previous` にする。
        profile = lambda w: w.write('repo/.claude/project-profile.yml', 'secret_paths: ["*.pem", "日本"]\n')
        j(f'merge-to-exclude-{label}', 'merge', [merge(full=True, new_by=first), exclude(before=keep('previous.json', profile), new_by=second, loose_index=True)], template='conflict')
        j(f'merged-to-exclude-{label}', 'merge', [merge(full=True, new_by=first), exclude(before=keep('previous.json'), new_by=second, loose_index=True)])
