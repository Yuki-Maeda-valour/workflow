"""R4P(#601)の比較の組 C: 決まった種から作る場面。許される骨組みを作り、半分ほどは 1〜3 か所を崩す。

部品は空白で区切ってつなぐ。コマンドの名前になる所には `NAMES` の語だけを置く。コマンドの文字列は判定させるだけで、実行しない。
"""
import json
import random

from fixed_cases import ALL, ENV, PROTECTED, RESERVED, SOME, TZ, rule

NAMES = ('echo', 'cat', 'ls', 'grep', 'test', 'python3')
PLAIN = ('a', 'b.txt', 'x-y', '-n', '-la', '-v', '--color', '--x=y', '--depth=3', '12', '0', "'a b'", '"c d"', 'e\\ f', '日本', 'é', "'*'", '"[a]"', "'$x'", 'a=b', 'a:b', '%s', '-', '-1', "'(x)'", "'{a}'", "''", 'é\u3000x', 'a\u00a0b', '😀', '@{upstream}', 'x,y', '+x', 'if', 'cd')
SAFE = ('safe.txt', './safe.txt', 'sub/x.txt', './sub/../b.txt', 'ordinary/deep/file.txt', "'with space.txt'", '日本.txt', 'safe-link', 'dir-link/a.txt', './missing/x', '.claude/reviews/out.md', '.claude/reviews/new', '.claude/grasp.md', '.claude/worktrees/w1/f', '{wt}/safe.txt', '{wt}/sub', '{alias}/b.txt', '.', './', '/dev/null', '.config/other/x', 'sub//x.txt', '"sub/x.txt"')
PLUGIN = ('{pr}/skills/x.md', '{pr}', 'plugin-link/x.md', '{pr}/to-safe', '{pralias}/skills')
BAD = ('../outside/file', '/etc/hosts', '..', '/', 'one', './one', 'multi', 'out-link', 'out-dir/file', 'claude-link/settings.json', '.claude/settings.json', '.claude', '.git/config', 'sub/.git/x', '.npmrc', '.config/git/x', 'nested/.claude/x', '{near}/x', '{pr}/to-out', '{pr}/to-protected', '.claude/reviews/protected-link', 'dangling-protected', '--x=/etc', '--x=.git', '--x=one', '-o.git',
       '-ko.mcp.json', '-a/b', "-o'~'x", 'loop', 'null-link', 'out-dir', '{pr}/x', *(f'sub/{name}' for name in PROTECTED[::7]))
WRITE = ('out', './sub/new', '.claude/reviews/new', '.claude/reviews/keep/n', '.claude/grasp.md', '.claude/.understand-project-done', 'safe.txt', 'ordinary/a.txt', '{wt}/n', '.claude/worktrees/n', "'n m'", 'safe-link', 'dir-link/n', '日本')
REMOVE = ('safe.txt', 'ordinary', 'ordinary/', 'dir-link', 'dir-link/', 'missing', 'sub/x.txt', '.claude/reviews/keep', '.claude/reviews/out.md', 'tree/clean', 'tree/wtree', 'one', 'out-link', 'empty', '.claude/worktrees/w1', 'tree/void/')
REMOVE_BAD = ('tree', 'tree/prot', 'tree/two', '.', '..', '.git', '.claude', '.claude/reviews', 'reviews-link/', 'one/', 'out-dir/', 'locked/noread', 'locked/noenter', '{pr}/skills', 'wt-link/', 'tree/links', '.claude/reviews/linked')
ASSIGN = ('LANG=C', 'LC_ALL=C', 'GIT_NO_LAZY_FETCH=1', 'GIT_TERMINAL_PROMPT=0', 'CDPATH=', "LANG='a b'", 'LC_ALL=')
ASSIGN_BAD = ('PATH=x', 'CDPATH=sub', 'LANG=.git', 'LANG=/etc', 'LANG=one', 'FOO=1', 'LANG=../x')
SEDS = ('p', '1p', "'1,3p'", "'$p'", "'1,$d'", "'/a/p'", "'/a\\/b/d'", "'\\,a,p'", 's/a/b/', 's/a/b/g', "'s|a|b|gp'", "'s/a\\/b/c/2I'", "'1,2s/a/b/'", "'/x/s,a,b,'", "'s、a、b、'", "'s a b '")
SEDS_BAD = ("'w x'", "'1!p'", "'s/a/b/e'", "'p;p'", "'s/a/b'", 'q', "'s日a日b日'", "'/a'", "'1,'", "'²p'", 'sxaxbx', "'1r x'", "''", 'd12')
AWKS = ("'{print}'", "'{ print }'", "'{print $0}'", "'{ print $0 }'", "'NR==1 {print}'", "'NR==1 { print }'")
FINDS = ('-name x', "-name '*.txt'", '-type f', '-print', '-maxdepth 2', '-newer safe.txt')
FINDS_BAD = ('-delete', "-exec echo '{}'", '-fprint x', '-ok x', '-fls x')
# 後ろに名前を続けて置く区切り。
JOIN = ((' && ', 6), (' ; ', 4), (' | ', 4), (' || ', 3), (';', 1), ('&&', 1), ('|', 1), ('  &&\t', 1))
OUT = ('> {w}', '>> {w}', '2> {w}', '2>&1', '>&2', '2>/dev/null', '&> {w}', '> /dev/null', '>| {w}', '>{w}', '2>>{w}', '1>&2')
IN = ('< {r}', '<{r}')
OUT_BAD = ('> ../outside/x', '> .git/x', '> one', '> out-link', '2> .mcp.json', '>> .claude/settings.json', '> {pr}/x', '&> .claude/x', '> o*', '> .claude/reviews', '< ../outside/file', '< /etc/hosts', '< o*', '< {pr}/to-out')
# 読めない形。前後を空白で区切って差し込む。
BROKEN = ('$x', '`x`', '~', '~/x', '(', ')', '{a,b}', '#', '&', '|&', ';;', '<<', '<<<', '<(ls)', '*', 'a?', '[a]', "'", '"', '\\', '"$x"', '"`x`"', '\n', '\r', '&>> x', '>&x', '<> x', '&& &&', '| |', '; ;', '\\\n', '>&1x', '2>(x)', "x'")
LIMIT = {'all': ALL, 'some': SOME, 'names': [rule('prefix', word) for word in (*NAMES, 'sed', 'awk', 'find')], 'echo': [rule('prefix', 'echo'), rule('prefix', 'cat', 'safe.txt')], 'exact': [rule('exact', 'echo', 'a'), rule('exact', 'ls'), rule('exact', 'cat', 'safe.txt')], 'none': [],
         'long': [rule('prefix', 'echo', 'a', '12'), rule('any'), rule('prefix', 'sed', '-n'), rule('prefix', 'cat')]}
LIMIT_WEIGHTS = (('all', 40), ('some', 30), ('names', 15), ('echo', 5), ('exact', 3), ('none', 2), ('long', 5))


def pick(rng, table):
    names, weights = zip(*table)
    return rng.choices(names, weights)[0]


def redirect(rng, bad=False):
    if bad:
        return rng.choice(OUT_BAD)
    return rng.choice(OUT if rng.random() < 0.8 else IN).replace('{w}', rng.choice(WRITE)).replace('{r}', rng.choice(SAFE[:12] + PLUGIN))


def simple(rng):
    """1 つのコマンドの (名前より前の語, 名前, 後ろの語, 末尾の印)。"""
    shape = rng.random()
    if shape < 0.40:
        name, words = rng.choice(NAMES), [rng.choice(PLAIN) if rng.random() < 0.6 else rng.choice(SAFE + PLUGIN) for _ in range(rng.randrange(5))]
    elif shape < 0.47:
        name, words = rng.choice(('touch', 'mkdir', 'tee')), [rng.choice(WRITE) for _ in range(rng.randrange(1, 4))]
        if name == 'tee' and rng.random() < 0.3:
            words.insert(0, '-a')
    elif shape < 0.56:
        name = 'rm'
        words = [*rng.choice(((), ('-f',), ('-rf',), ('-r',), ('-R', '-v'), ('--',), ('-rf', '--'))), *(rng.choice(REMOVE) for _ in range(rng.randrange(1, 3)))]
    elif shape < 0.63:
        name = rng.choice(('cp', 'mv'))
        words = [*rng.choice(((), ('-f',), ('-rf',), ('-pv',), ('--',))), *(rng.choice(SAFE[:12] if name == 'mv' else SAFE[:12] + PLUGIN) for _ in range(rng.randrange(1, 3))), rng.choice(WRITE + ('sub', 'ordinary/', '.claude/reviews'))]
    elif shape < 0.73:
        name, words = 'sed', [*rng.choice(((), ('-n',), ('-E',), ('--sandbox', '-n'), ('-i',), ('--in-place',)))]
        words += [rng.choice(SEDS)] if rng.random() < 0.7 else [word for _ in range(rng.randrange(1, 3)) for word in ('-e', rng.choice(SEDS))]
        words += [rng.choice(WRITE if '-i' in words or '--in-place' in words else SAFE) for _ in range(rng.randrange(1, 3))]
    elif shape < 0.78:
        name, words = 'awk', [rng.choice(AWKS), *(rng.choice(SAFE) for _ in range(rng.randrange(3)))]
    elif shape < 0.84:
        name, words = 'find', [rng.choice(('.', 'sub', './ordinary', '{pr}/skills')), *(word for _ in range(rng.randrange(3)) for word in rng.choice(FINDS).split(' '))]
    elif shape < 0.89:
        name, words = rng.choice(('command', 'builtin')), [*rng.choice(((), ('--',))), rng.choice(NAMES), *(rng.choice(PLAIN) for _ in range(rng.randrange(3)))]
        if name == 'command' and rng.random() < 0.4:
            words = [rng.choice(('-v', '-V', '-p')), rng.choice(NAMES + ('git', 'cd'))]
    elif shape < 0.92:
        name, words = 'export', [rng.choice(ASSIGN) for _ in range(rng.randrange(1, 3))]
    elif shape < 0.95:
        name, words = rng.choice(('bash', 'sh')), ['-c', rng.choice(("'echo a'", "'ls sub; cat x'", '"echo b"', "'echo a && ls'", "'git x'", "'echo digit'", "'x $y'"))]
    elif shape < 0.975:
        name, words = rng.choice(('git', 'gh')), [rng.choice(('status', 'log', 'pr', 'push', '-C', 'x')), *(rng.choice(PLAIN) for _ in range(rng.randrange(3)))]
    else:
        name, words = rng.choice(('foo', 'npm', './tool', 'make', '日本', '{wt}/sub/tool', 'pwd')), [rng.choice(PLAIN) for _ in range(rng.randrange(3))]
    front = [rng.choice(ASSIGN) for _ in range(rng.choice((0, 0, 0, 0, 0, 0, 1, 1, 2)))]
    if rng.random() < 0.18:
        words.insert(rng.randrange(len(words) + 1), redirect(rng))
    if rng.random() < 0.03:
        front.append(redirect(rng))
    return front, name, words, ''


def damage(rng, command):
    """1 つのコマンドの 1 か所を崩す。"""
    front, name, words, tail = command
    kind = rng.randrange(12)
    at = rng.randrange(len(words) + 1)
    if kind == 0:
        words.insert(at, rng.choice(BAD))
    elif kind == 1:
        words.insert(at, redirect(rng, bad=True))
    elif kind == 2:
        words.insert(at, rng.choice(BROKEN))
    elif kind == 3:
        front.append(rng.choice(ASSIGN_BAD))
    elif kind == 4:
        name = rng.choice(('git', 'gh', 'env', '/usr/bin/git', 'cd', 'pushd', 'popd', './one', '../x', 'command', 'builtin', 'touch', 'rm', 'sed', 'awk', 'cp', 'export', 'foo'))
    elif kind == 5:
        front.append(rng.choice(RESERVED))
    elif kind == 6 and words:
        del words[rng.randrange(len(words))]
    elif kind == 7:
        words.insert(at, rng.choice(('-rf', '--force', '-i', '-e', '--', '-x', '-delete', '-f', '--in-place=x')))
    elif kind == 8:
        words.insert(at, rng.choice(SEDS_BAD if name == 'sed' else FINDS_BAD if name == 'find' else REMOVE_BAD if name in ('rm', 'mv') else BAD))
    elif kind == 9 and words:
        words[rng.randrange(len(words))] = rng.choice(BAD + REMOVE_BAD)
    elif kind == 10:
        words.append('x' * rng.choice((90, 200, 520)))
    else:
        tail = rng.choice(('> ', '2>', '&&', '|', ';', '||', "'", '\\'))
    return front, name, words, tail


def shell(rng, names):
    commands = [simple(rng) for _ in range(rng.choices((1, 2, 3, 4), (60, 25, 10, 5))[0])]
    damaged = rng.random() < 0.5
    if damaged:
        for _ in range(rng.choice((1, 1, 1, 2, 2, 3))):
            index = rng.randrange(len(commands))
            commands[index] = damage(rng, commands[index])
    text = ''
    if rng.random() < 0.15:
        place = rng.choice(('sub', 'ordinary', '.', '{wt}/sub', 'sub-link', '.claude/reviews', '.claude/worktrees'))
        lead = 'CDPATH= cd -P --'
        if damaged and rng.random() < 0.5:
            place = rng.choice(('..', 'missing', '.claude', '{pr}', '-', "'~'", 'out-dir', 's*', '.git', 'safe.txt'))
        if damaged and rng.random() < 0.15:
            lead = rng.choice(('cd -P --', 'CDPATH= cd --', 'CDPATH= cd -P', 'LANG= cd -P --', 'CDPATH= LANG=C cd -P --'))
        text = f'{lead} {place} ' + ('&& ' if rng.random() < 0.96 else rng.choice(('|| ', '; ', '| ')))
        if rng.random() < 0.08:
            commands = [([], 'pwd', ['-P'], '')]
    for index, (front, name, words, tail) in enumerate(commands):
        if index:
            text += pick(rng, JOIN)
        text += rng.choice((' ', ' ', ' ', '  ', '\t')).join([*front, name, *words, *([tail] if tail else [])])
    for key, value in names.items():
        text = text.replace('{' + key + '}', value)
    return text


TARGETS = ('.claude/reviews/x', '.claude/grasp.md', '.claude/.understand-project-done', '.claude/settings.json', 'safe.txt', '../outside/x', '.git/x', 'one', '.claude/reviews', 'reviews-link/x', '.claude/reviews/protected-link', '{wt}/.claude/reviews/日本')
READS = ('{pr}/skills/x.md', '{pr}', '{pr}/missing', 'plugin-link/x.md', 'safe.txt', '{pr}/to-out', '{pr}/../outside', '{near}/x', '{pralias}/skills')


def generate(world, seed, count, start=0):
    rng = random.Random(f'{seed}-C-{start}')
    wt = str(world.wt)
    names = {'wt': wt, 'pr': str(world.pr), 'near': str(world.base / 'worktree-near'), 'alias': str(world.base / 'wt-alias'), 'pralias': str(world.base / 'pr-alias')}
    allows = {name: json.dumps(rules) for name, rules in LIMIT.items()}
    out = []
    for index in range(count):
        cwd = wt if rng.random() < 0.8 else wt + '/' + rng.choice(('sub', 'ordinary/deep', '.claude/reviews', '.claude', '.claude/worktrees/w1', 'dir-link', '.git', 'claude-link', 'out-dir', 'missing'))
        shape = rng.random()
        if shape < 0.94:
            tool, payload = 'Bash', {'command': shell(rng, names)}
            if rng.random() < 0.01:
                payload['dangerouslyDisableSandbox'] = rng.choice((True, False, None, 0))
        else:
            tool = rng.choice(('Write', 'Edit', 'MultiEdit', 'NotebookEdit', 'Read', 'Glob', 'Grep', 'Task'))
            text = rng.choice(READS if tool in ('Read', 'Glob', 'Grep') else TARGETS)
            for key, value in names.items():
                text = text.replace('{' + key + '}', value)
            payload = {{'NotebookEdit': 'notebook_path', 'Glob': 'path', 'Grep': 'path'}.get(tool, 'file_path'): text}
        env = {ENV['worktree']: wt, ENV['plugin']: names['pr'], ENV['allow']: allows[pick(rng, LIMIT_WEIGHTS)], 'HOME': wt + '/sub', 'TZ': TZ}
        out.append({'id': f'C-{start + index}', 'env': env, 'stdin': json.dumps({'tool_name': tool, 'tool_input': payload, 'cwd': cwd}, ensure_ascii=rng.random() < 0.5).encode()})
    return out
