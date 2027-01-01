"""R4P-2(#602)の比較の組 G7: 決まった種から作る場面。通る骨組みを作り、半分ほどは 1〜3 か所を崩す。コマンドは実行しない。"""
import random
import shlex

import git_cases

quote = shlex.quote
FOLDERS = ('.', './sub', 'sub', 'ordinary/deep', '{wt}/sub', 'dir-link', 'empty', '-ok', 'place/b8', 'place/b1', 'plain/child', 'self', 'becomes', '.claude/reviews')
FOLDERS_BAD = ('..', '../outside', 'out-dir', 'missing', 'safe.txt', 'loop', '.claude', '.git', 'place/a1', 'place/a5', 'place/link', 'place/c1', 'place/a1/in', '.claude/reviews/held', '/', '{pr}', "''", '-a1', '/proc/self/cwd')
FILES = ('safe.txt', './safe.txt', 'sub/a.txt', 'sub/b.txt', 'new.txt', 'b.txt', "'with space.txt'", '日本.txt', 'removed.txt', 'staged.txt', 'ordinary/a.txt', '.claude/reviews/msg.md', '.claude/reviews/gone.md', "':(literal)star*.txt'", '{wt}/safe.txt')
FILES_BAD = ('sub', 'missing', 'gone', 'tree', 'was', 'raw', 'up/x', 'conflict.txt', '.npmrc', '.envrc', '.claude/settings.json', 'link', 'dir-link/a.txt', '../outside/file', "'*'", "':/x'", '.', '-A', 'module', 'becomes', '.claude/grasp.md', '.claude/reviews/x/.git', 'out-link', "''", '/dev/fd/0')
READS = ('status', 'status --short', 'status --porcelain=v1 -z', 'diff', 'diff --cached --name-only', 'diff --stat -- safe.txt', 'log --oneline -3', 'log --format=%H -1', 'log -Gx -- sub', 'show HEAD', 'show HEAD:safe.txt', 'rev-parse HEAD', 'rev-parse --show-toplevel', 'ls-files -z', 'ls-tree -r HEAD', 'branch --show-current', 'merge-base --is-ancestor a b', 'reflog show refs/stash', 'remote', 'ls-remote origin refs/heads/task/x', 'symbolic-ref -q HEAD', 'for-each-ref --format=%x',
         'hash-object safe.txt', 'cat-file -p HEAD', 'show-ref --verify -q refs/heads/x', 'switch -c task/y', 'switch --no-track -c task/日本', 'check-ignore -q safe.txt', 'grep x -- sub', 'version')
WRITES = ('add', 'add --', 'rm --cached', 'rm -f --', 'checkout --', 'restore --staged --', 'restore --source=HEAD --worktree --', 'reset --', 'reset --mixed --')
OTHERS = ('echo a', 'ls sub', 'npm test', 'touch sub/n', 'touch place/b8/HEAD', 'mkdir q', 'mkdir -p place/b8/refs', 'cp safe.txt sub/c', 'cp -P link sub/l', 'mv safe.txt sub/z', 'rm -rf sub', 'rm link', 'cat safe.txt', 'cat .npmrc', 'sed -n p safe.txt', 'CDPATH= cd -P -- sub', 'python3 -B {pr}/skills/create-task/scripts/task-digest.py safe.txt', 'bash {pr}/skills/do-task/scripts/diff-snapshot.sh --cwd sub',
          'bash {pr}/skills/do-task/scripts/diff-snapshot.sh --cwd place/a1 --out x', 'python3 {pr}/skills/ship-task/scripts/review-guard.py --root .', 'gh auth status', 'gh pr view 12 --json state', f'{git_cases.CREATE} < .claude/reviews/msg.md', f'{git_cases.CREATE} < safe.txt', 'gh repo view a/b --json name -q .name', 'gh pr merge 1')
HOOKS_OFF = ('hook.a.enabled=false', 'hook.b.c.enabled=false')
SETTINGS = tuple({'GIT_CONFIG_COUNT': str(len(rows)), **{f'GIT_CONFIG_{part}_{at}': text for at, row in enumerate(rows) for part, text in zip(('KEY', 'VALUE'), row)}} for rows in (
    (('hook.a.command', 'x'),), (('hook.a.command', 'x'), ('hook.b.c.event', 'pre-commit')), (('core.x', 'y'),)))
JOINTS = (' && ', ' && ', ' && ', '; ', ' | ', ' || ', '\n')


def front(rng, legacy, damaged):
    words = []
    for _ in range(rng.choice((0, 0, 1, 1, 2, 3))):
        kind = rng.random()
        if kind < 0.45:
            words += ['-C', rng.choice(FOLDERS)]
        elif kind < 0.7:
            words.append(rng.choice(sorted(legacy.SAFE_GIT_GLOBALS)))
        else:
            value = rng.choice((*sorted(legacy.SAFE_GIT_CONFIGS), *HOOKS_OFF * 3))
            words += ['-c', quote(value)] if rng.random() < 0.7 else [quote('-c' + value)]
    if damaged and rng.random() < 0.5:
        words += rng.choice((['-C', rng.choice(FOLDERS_BAD)], ['-C', rng.choice(FOLDERS_BAD)], ['-c', 'alias.x=!y'], ['--git-dir=x'], ['-Csub'], ['-p'], ['-c'], ['-C']))
    return words


def git(rng, legacy, damaged):
    head = ['git', *front(rng, legacy, damaged)]
    if rng.random() < 0.15:
        head[1:1] = [quote(word) for word in legacy.SAFE_GIT_PREFIX]
    pick = lambda: rng.choice(FILES_BAD if damaged and rng.random() < 0.5 else FILES)
    shape = rng.random()
    if shape < 0.5:
        body = [rng.choice(READS)]
    elif shape < 0.78:
        body = [rng.choice(WRITES), *(pick() for _ in range(rng.choice((1, 1, 1, 2))))]
    elif shape < 0.84:
        body = ['mv', pick(), rng.choice(('fresh.txt', 'sub/fresh.txt', 'none/x', pick()))]
    elif shape < 0.9:
        body = ['format-patch -1', rng.choice(('-o', '-o', '--stdout', '-n -o')), rng.choice(('.claude/reviews/p', 'out', 'sub', pick()))]
    else:
        body = ['commit', rng.choice(('-F', '--file')), rng.choice(('.claude/reviews/msg.md', '../.claude/reviews/msg.md', '.claude/reviews/keep/deep.md', pick()))]
    if damaged and rng.random() < 0.4:
        body.insert(rng.randrange(len(body) + 1), rng.choice(('-x', '--force', '--output=x', '--', '-', '> .npmrc', '2>/dev/null', '< safe.txt', '> .claude/reviews/o', '.npmrc', '--hard', '-A')))
    return ' '.join(head + body)


def generate(world, legacy, seed, count, start=0):
    rng = random.Random(f'{seed}-G7-{start}')
    out = git_cases.Cases(world, legacy, 'G7')
    for index in range(count):
        damaged = rng.random() < 0.5
        parts = []
        for _ in range(rng.choice((1, 1, 1, 2, 2, 3))):
            parts.append(git(rng, legacy, damaged) if rng.random() < 0.72 else rng.choice(OTHERS))
        text = parts[0]
        for part in parts[1:]:
            text += rng.choice(JOINTS) + part
        env = rng.choice((*[{}] * 5, *SETTINGS))
        out.add(str(start + index), text, **env, cwd=rng.choice(('', '', '', '', 'sub', 'ordinary/deep', '.claude/reviews', 'place/b8', 'place/a1' if damaged else '')))
    return out.rows
