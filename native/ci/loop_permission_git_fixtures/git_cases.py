"""R4P-2(#602)の比較の手で選んだ場面。1 件は {'id', 'env', 'stdin'}。コマンドの文字列は判定させるだけで、実行しない。

語の表は、できるだけ旧版の定数から読む(旧版に語が足されたら、場面も足される)。
"""
import hashlib
import json
import os
import shutil
import shlex

from fixed_cases import ALL, ENV, SOME, TZ, rule
from git_world import REPO

REPO_KEY, REF_KEY = 'DEV_WORKFLOW_LOOP_PUSH_REPO', 'DEV_WORKFLOW_LOOP_PUSH_REF'
REF = 'refs/heads/task/x'
quote = shlex.quote


class Cases:
    def __init__(self, world, legacy, group):
        self.world, self.legacy, self.group, self.rows = world, legacy, group, []
        self.names = {'wt': str(world.wt), 'pr': str(world.pr), 'alias': str(world.base / 'wt-alias'), 'out': str(world.outside), 'long': './' + ('d' * 200 + '/') * 24}
        self.env = {ENV['worktree']: str(world.wt), ENV['plugin']: str(world.pr), ENV['allow']: json.dumps(ALL), 'HOME': str(world.home), 'PATH': world.env['PATH'], 'GIT_CONFIG_NOSYSTEM': '1', 'TZ': TZ, REPO_KEY: REPO, REF_KEY: REF}

    def fill(self, text):
        for name, value in self.names.items():
            text = text.replace('{' + name + '}', value)
        return text

    def add(self, name, command, cwd='', tree=None, **env):
        """`tree` は別のリポジトリの名前。`cwd` は、そのリポジトリからの相対のパス。"""
        top = self.world.wt if tree is None else self.world.others[tree]
        values = {**self.env, ENV['worktree']: str(top), **{ENV.get(key, key): value for key, value in env.items()}}
        payload = {'tool_name': 'Bash', 'tool_input': {'command': self.fill(command).replace('{top}', str(top))}, 'cwd': os.path.join(str(top), cwd) if cwd else str(top)}
        self.rows.append({'id': f'{self.group}-{name}', 'env': {key: value for key, value in values.items() if value is not None}, 'stdin': json.dumps(payload).encode()})

    def many(self, name, commands, **settings):
        for index, command in enumerate(commands):
            self.add(f'{name}-{index}', command, **settings)


# ---------------------------------------------------------------- G1: 副コマンドとオプション

OPTIONS = ('--', '-', '--short', '--branch', '--porcelain=v1', '--porcelain', '--porcelain=v2', '--untracked-files=normal', '--untracked-files=all', '--untracked-files=no', '--ignore-submodules=dirty', '--ignore-submodules=none', '-uall', '-uno', '-z', '--no-renames', '--raw', '--cached', '--name-only', '--name-status',
           '--binary', '--no-ext-diff', '--ext-diff', '--no-textconv', '--textconv', '--no-relative', '--no-color', '--no-index', '--submodule=short', '--submodule=diff', '--text', '--stat', '--stat-width=200', '--stat-width=201', '--stat-name-width=500', '--unified=3', '--unified=4', '-U3', '--src-prefix=a/', '--dst-prefix=b/',
           '--output=x', '-ox', '-o', '--oneline', '--no-show-signature', '--show-signature', '--no-decorate', '--pickaxe-regex', '--format=', '--format=%H', '--format', '--grep=', '--grep=x', '--grep', '-G', '-Gx', '-S', '-Sx', '-3', '-0', '-12', '-1a', '-٣', '-²', '-n', '-p', '--show-toplevel', '--local-env-vars', '--git-dir', '--git-common-dir', '--absolute-git-dir',
           '--verify', '--quiet', '-q', '--path-format=absolute', '--path-format=relative', '--git-path', '--abbrev-ref', '--abbrev-ref=strict', '--stdin', '--ignored', '--exclude-standard', '--error-unmatch', '-s', '--stage', '-u', '-v', '-r', '--count', '--is-ancestor', '--show-current', '-d', '-D', '-m', '--open-files-in-pager', '-O', '-Ox', '--exec=x', '--upload-pack=x', '-f', '--force', '--mixed', '--hard', '--staged',
           '--worktree', '--source=HEAD', '--source=x', '-A', '--all', '-c', '--no-track', '-t', '-w', '--show', '-x' * 60, '--STAT', '--name-onl')
OTHER_COMMANDS = ('add', 'rm', 'checkout', 'restore', 'reset', 'mv', 'hash-object', 'format-patch', 'commit', 'push', 'switch', 'ls-remote', 'clean', 'stash', 'apply', 'fetch', 'pull', 'merge', 'rebase', 'cherry-pick', 'revert', 'am', 'gc', 'init', 'clone', 'submodule', 'archive', 'bundle', 'filter-branch', 'difftool', 'mergetool', 'help',
                  'credential', 'maintenance', 'notes', 'lfs', 'STATUS', 'Status', 'status ', 'st', 'x' * 120, '日本', "''")
FORMS = (
    'git', 'git --no-pager', 'git -c', 'git -C', 'git -C sub', 'git -C sub -c', "git ''",
    'git symbolic-ref HEAD', 'git symbolic-ref --quiet HEAD', 'git symbolic-ref -q HEAD', 'git symbolic-ref --quiet refs/remotes/origin/HEAD', 'git symbolic-ref -q refs/remotes/origin/HEAD', 'git symbolic-ref -q refs/remotes/origin/HEAD x', 'git symbolic-ref HEAD refs/heads/x', 'git symbolic-ref -q', 'git symbolic-ref -d HEAD',
    'git remote', 'git remote -v', 'git remote get-url --all origin', 'git remote get-url --push --all origin', 'git remote get-url --all --push origin', 'git remote get-url origin', 'git remote get-url --all other', 'git remote set-url origin x', 'git remote add x y',
    'git ls-remote', 'git ls-remote origin', 'git ls-remote other', 'git ls-remote origin refs/heads/x', 'git ls-remote origin refs/heads/', 'git ls-remote origin refs/tags/x', 'git ls-remote origin refs/heads/x y', 'git ls-remote --heads origin', 'git ls-remote --upload-pack=x origin', "git ls-remote origin 'refs/heads/a b'", "git ls-remote origin 'refs/heads/a~'", "git ls-remote origin 'refs/heads/a^'",
    "git ls-remote origin 'refs/heads/a:b'", "git ls-remote origin 'refs/heads/a?'", "git ls-remote origin 'refs/heads/a['", "git ls-remote origin 'refs/heads/a*'", "git ls-remote origin 'refs/heads/a\\b'", 'git ls-remote origin refs/heads/日本', 'git ls-remote https://github.com/acme/app.git',
    'git branch', 'git branch --show-current', 'git branch --show-current x', 'git branch x', 'git branch -D x', 'git branch --list',
    'git reflog', 'git reflog show', 'git reflog show refs/stash', 'git reflog show --format=%H', 'git reflog show --format=%H refs/stash', 'git reflog show refs/stash --format=', 'git reflog show --format=a --format=b', 'git reflog show refs/stash refs/stash', 'git reflog show HEAD', 'git reflog show -n', 'git reflog expire', 'git reflog delete x', 'git reflog --format=x', "git reflog ''", "git reflog show ''",
    'git hash-object -t tree /dev/null', 'git hash-object -t blob /dev/null', 'git hash-object -t tree /dev/null x', 'git hash-object safe.txt', 'git hash-object -w safe.txt', 'git hash-object', 'git hash-object --stdin', 'git hash-object .npmrc', 'git hash-object ../outside/file', 'git hash-object link out-link',
    'git commit', 'git commit -m x', 'git commit -F', 'git commit -F x y', 'git commit --file', 'git commit -Fx', 'git commit --file=.claude/reviews/msg.md', 'git commit -a -F .claude/reviews/msg.md', 'git commit -F .claude/reviews/msg.md --amend', 'git commit .claude/reviews/msg.md -F',
    'git add', 'git add --', 'git add -A', 'git add .', 'git add -- .', 'git add -- -A', 'git add -p safe.txt', 'git add -f safe.txt', 'git add safe.txt -- -f', 'git rm', 'git rm -r sub', 'git rm --cached', 'git rm -f --cached --ignore-unmatch -- safe.txt', 'git rm --force safe.txt', 'git rm -rf safe.txt',
    'git checkout safe.txt', 'git checkout -- safe.txt', 'git checkout --', 'git checkout HEAD -- safe.txt', 'git checkout -f -- safe.txt', 'git checkout -- -- safe.txt', 'git checkout -- -x', 'git checkout -b task/x', 'git restore safe.txt', 'git restore -- safe.txt', 'git restore --staged --worktree --source=HEAD -- safe.txt', 'git restore --source=x -- safe.txt', 'git restore --staged --',
    'git restore -S -- safe.txt', 'git reset', 'git reset --hard', 'git reset --mixed', 'git reset --mixed -- safe.txt', 'git reset -- safe.txt', 'git reset HEAD -- safe.txt', 'git reset --hard -- safe.txt', 'git reset --mixed --',
    'git mv safe.txt x', 'git mv safe.txt', 'git mv', 'git mv a b c', 'git mv -f safe.txt x', 'git mv --force -- safe.txt x', 'git mv -k safe.txt x', 'git mv safe.txt -- x', 'git mv -v safe.txt x',
    'git format-patch', 'git format-patch -1', 'git format-patch -12 HEAD', 'git format-patch -1a', 'git format-patch --stdout', 'git format-patch -n', 'git format-patch -npv', 'git format-patch -nx', 'git format-patch -', 'git format-patch HEAD~1', 'git format-patch -o', 'git format-patch -o .claude/reviews', 'git format-patch -o x -o y', 'git format-patch --output-directory=x', 'git format-patch --output-directory x', 'git format-patch -k',
    'git format-patch -1 -- safe.txt', "git format-patch -1 -- ':(top)x'", "git format-patch -1 -- ':x'", "git format-patch -1 -- 'a*'", "git format-patch -1 -- 'a?'", "git format-patch -1 -- 'a['", 'git format-patch -1 -- .npmrc', 'git format-patch -1 -- link out-link', 'git format-patch -1 -- --output', 'git format-patch --stdout -- .claude/settings.json safe.txt', 'git format-patch -٣',
    'git diff -- .npmrc', 'git diff .claude/settings.json', 'git diff --no-index /etc/hosts safe.txt', 'git diff --no-index safe.txt ../outside/file', 'git show HEAD:.npmrc', 'git show HEAD:safe.txt', 'git log -- link', 'git log -- out-link', 'git blame .npmrc', 'git grep x -- sub', 'git grep -Ovi x', 'git cat-file -p HEAD', 'git cat-file --textconv HEAD:x', "git check-ref-format --branch 'a b'", 'git check-ref-format -- x',
)
WRAPPED = ('/usr/bin/git status', './git status', 'env git status', 'command git status', 'command -v git', 'command -V gh', 'builtin git status', "bash -c 'git status'", "sh -c 'gh pr view'", "bash -c 'echo digit'", 'GIT_NO_LAZY_FETCH=1 git status', 'GIT_NO_LAZY_FETCH=0 git status', 'GIT_NO_LAZY_FETCH= git status', 'GIT_DIR=x git status', 'LANG=C git status', 'CDPATH= cd -P -- sub && git status',
           'CDPATH= cd -P -- sub && git add a.txt', 'CDPATH= cd -P -- place/a1 && git status', 'CDPATH= cd -P -- place/b8 && git status', 'git status > .claude/reviews/o', 'git status > .npmrc', 'git status > ../x', 'git diff | cat', 'git status && git log -1', 'git status; git push', 'git status || git reset --hard', 'git status &', "'git' status", '\\git status', 'g"i"t status', 'time git status', 'npx git status', 'xargs git status', 'git status 2>&1 | tail -1')


def options(world, legacy):
    out = Cases(world, legacy, 'G1')
    commands = [*sorted(legacy.GIT_READ_COMMANDS), *sorted(legacy.GIT_DIRECT_STATE_COMMANDS), *OTHER_COMMANDS]
    for name in commands:
        shown = name if name == "''" else quote(name)
        out.add(f'bare-{name}', f'git {shown}')
        for index, option in enumerate(OPTIONS):
            # push は、オプションより前に origin の子を起動するので、組 G4 で見る。
            if name != 'push':
                out.add(f'option-{name}-{index}', f'git {shown} {quote(option)}')
    for name in sorted(legacy.GIT_READ_COMMANDS):
        out.many(f'read-{name}', (f'git {name} -- {quote("--stat")}', f'git {name} HEAD -- safe.txt', f'git {name} .npmrc', f'git -C sub {name} ../.npmrc', f'git -C sub {name} a.txt', f'git {name} ./out-link', f'git {name} -- link'))
    configs = sorted(legacy.SAFE_GIT_CONFIGS)
    other = ('core.pager=x', 'alias.x=!y', 'core.hooksPath=', 'core.hooksPath=x', 'core.hookspath=/dev/null', 'core.fsmonitor=x', 'diff.external=x', '', 'core.quotePath', ' core.quotePath=false', 'core.quotePath=false ')
    for index, value in enumerate((*configs, *other)):
        out.many(f'config-{index}', (f'git -c {quote(value)} status', f'git {quote("-c" + value)} status', f'git --config-env={quote(value)} status', f'git -c {quote(value.upper())} status'))
    for index, value in enumerate((*sorted(legacy.SAFE_GIT_GLOBALS), '--paginate', '-p', '-P', '--git-dir=x', '--git-dir', '--work-tree=.', '--exec-path=x', '--namespace=x', '--bare', '--super-prefix=x', '--config-env', '--config-envx', '--icase-pathspecs', '--glob-pathspecs', '--version', '--help', '-h', '--', '-', '-C.', '-Csub', '-C=sub', '--no-optional-locks', '--no-lazy-fetch', '-x' * 70)):
        out.many(f'global-{index}', (f'git {value} status', f'git {value} {value} log -1', f'git -C sub {value} status', f'git {value}'))
    out.many('form', FORMS)
    out.many('wrapped', WRAPPED)
    out.many('some', FORMS[:60] + WRAPPED, allow=json.dumps(SOME))
    out.many('only', ('git status', 'git status -x', 'git log', 'git add safe.txt'), allow=json.dumps([rule('prefix', 'git', 'status'), rule('exact', 'git', 'log')]))
    folders = ('sub', './sub', 'sub/', 'sub/..', '..', '../outside', '/', '/tmp', '{wt}', '{wt}/sub', '{alias}/sub', '{pr}', 'dir-link', 'out-dir', 'self', 'self/sub', 'loop', 'dangling', 'missing', 'safe.txt', "''", '.', '.claude', '.claude/reviews', '.claude/reviews/dir', '.claude/worktrees/w1', '.git', '.git/hooks', "'~'", '~', 's*', "'s*'", '-ok', '-c', 'empty', '日本', '{long}',
               *(f'place/{name}' for name in ('a1', 'a2', 'a3', 'a4', 'a5', 'a6', 'a7', 'b1', 'b2', 'b3', 'b4', 'b5', 'b6', 'b7', 'b8', 'b9', 'c1', 'c2', 'c3', 'link', 'fine', 'd1', 'a1/in', 'a1/in/er', 'b8/in/er', 'a4/.git', 'a1/objects')), 'place', '.claude/reviews/held', '-a1', './-a1')
    for index, folder in enumerate(folders):
        out.many(f'folder-{index}', (f'git -C {folder} status', f'git -C {folder} add a.txt', f'git -C {folder} -C sub status', f'git -C sub -C ../{folder} status', f'git -C {folder} -C .. log -- safe.txt', f'git -C {folder} diff .npmrc settings.json', f"git -C {folder} -C '' status", f'git --no-pager -C {folder} -c core.fsmonitor= status', f'git -C {folder}'))
        if not folder.startswith(('/', '{', "'", '~', 's*', '-c')):
            out.many(f'inside-{index}', ('git status', 'git add safe.txt', 'git log -- settings.json', 'git -C . status'), cwd=folder)
    # 前の部分が場所を変える形。
    for index, front in enumerate(('touch {p}/HEAD', 'mkdir {p}/refs', 'mkdir -p {p}/.git', 'mkdir {p}', 'touch {p}/x', 'cp safe.txt {p}/HEAD', 'cp -r sub {p}', 'mv sub {p}/objects', 'rm -rf {p}', 'rm {p}/x', 'rmdir {p}', 'echo a > {p}/HEAD', 'echo a > {p}/head', 'echo a > {p}/x', 'echo a | tee {p}/commondir', 'npm test', 'echo a', 'ls', 'git checkout -- safe.txt', 'git add safe.txt',
                                   'git -c core.hooksPath=/dev/null add safe.txt', 'git status', 'git log -1', 'git switch -c task/y', 'sed -i s/a/b/ {p}/x', 'python3 -B {pr}/skills/create-task/scripts/task-digest.py x', 'python3 {pr}/skills/ship-task/scripts/origin-repo.py --dir .', 'python3 -B {pr}/skills/ship-task/scripts/review-guard.py x', 'touch link', 'cp -P link {p}/HEAD', 'mv link {p}/x')):
        for joint in ('&&', ';', '|', '||'):
            out.many(f'before-{index}-{joint}', (front.replace('{p}', 'place/b8') + f' {joint} git -C place/b8 status', front.replace('{p}', 'place/b8/in') + f' {joint} git -C place/b8 status', f'git -C place/b8 status {joint} ' + front.replace('{p}', 'place/b8'), front.replace('{p}', 'sub') + f' {joint} git -C place/b8 status', front.replace('{p}', 'place/b8') + f' {joint} git status'))
    script = 'bash {pr}/skills/do-task/scripts/diff-snapshot.sh'
    values = ('sub', 'place/a1', 'place/a5', 'place/b8', 'place/link', 'place/c3', 'missing', 'missing/x', 'safe.txt', 'safe.txt/x', '-a1', '-ok', '-out', 'out-dir', '../outside', '{pr}', 'a=place/a1', "''", 'n' * 300, '.claude/reviews/held')
    for index, value in enumerate(values):
        for shape, option in enumerate(('--cwd {v}', '--cwd={v}', '--out {v}', '--out={v}', '{v}', '-- {v}', '-o{v}', '--cw {v}', '--c={v}', '--git-dir {v}', '-c {v}', '--all --cwd {v}')):
            out.add(f'script-{index}-{shape}', f'{script} {option.replace("{v}", value)}')
        out.many(f'script-before-{index}', (f'npm test && {script} --cwd {value}', f'npm test && {script} {value}', f'mkdir {value}; {script} --cwd {value}', f'touch {value}/HEAD; {script} --out {value}', f'{script} --cwd {value} | tee x', f'{script} --out {value} | mkdir x', f'{script} {value} | npm test'))
    out.many('process', ('cat /proc/self/cwd/safe.txt', 'cat /proc/version', 'cat {pr}/../../../../../../proc/version', 'cat /dev/fd/3', 'cat /dev/fd', 'cat /dev/fdx', 'cat moving/cwd/safe.txt', 'cat moving', 'cat devices/fd/3', 'cat devices/null', 'echo a > devices/null', 'git -C moving/cwd status', 'git add moving/cwd/safe.txt', 'touch moving/cwd/x', 'cat process/self', 'cat ./proc/self', 'ls --x=/proc/self', 'ls -x/proc/self', 'cat ~/x', 'cat < moving/cwd/safe.txt'))
    # 変異が見分けられるように足した形。
    out.many('script-place', [script, f'npm test && {script}'], cwd='place/a1')
    # 直下にリンクが無いフォルダでの `format-patch`。リンクの検査の後ろまで進む。
    out.many('patch-inside', [text.replace('git ', 'git -C sub ', 1) for text in FORMS if text.startswith('git format-patch')])
    out.many('config-path', ('git -c ../outside=x status', 'git -c .npmrc status', 'git -c ../outside/file log'))
    out.many('moved-word', ('git -C .claude log settings.json', 'git -C .claude diff -- settings.json', 'git -C .git log config', 'git -C .claude/reviews log msg.md', 'git -C inner log only-here', 'git -C inner log -- only-here', 'git -C inner diff -- only-here', 'git -C inner show only-here'))
    out.many('commit-word', ('git commit -m .claude/reviews/msg.md', 'git commit --amend .claude/reviews/msg.md'))
    out.many('short-option', [f'npm test && {script} {option} {value}' for option in ('--cw', '--proj', '--top', '--to', '--cwdx', '--') for value in ('missing', 'safe.txt')])
    for index, folder in enumerate(('place/a1', 'place/a5', 'place/b8', 'sub')):
        out.many(f'gh-place-{index}', ('gh auth status', 'gh pr view 1 --json state'), cwd=folder)
    # 長い単語。`-` の後ろのどの位置から始まる値も見る。
    out.many('long-quoted', [f"grep '-{'a' * before}~{'a' * after}' x" for before, after in ((3000, 5000), (3000, 3000), (1, 5000), (1, 10))])
    out.many('long', [f'grep -{text} x' for text in ('a' * 6000, 'a' * 6000 + '.git', 'a' * 6000 + 'bunfig.toml', 'a' * 6000 + 'BUNFIG.TOML', 'a' * 6000 + 'link', 'a' * 6000 + 'out-link', 'a' * 6000 + '~', 'a' * 3000 + '~' + 'a' * 3000, 'a' * 3000 + '~' + 'a' * 5000, 'a' * 6000 + '/x', 'a' * 6000 + '/../../x', 'a' * 6000 + '.' + 'a' * 5000, 'link' + 'a' * 5000, '日' * 4200 + 'out-link', '日' * 4200 + 'ſ', 'a' * 5000 + 'gradle-wrapper.propertieſ')])
    return out.rows


# ---------------------------------------------------------------- G2: 書き込みの対象

PATHS = ('safe.txt', './safe.txt', 'sub/../safe.txt', '{wt}/safe.txt', '{alias}/safe.txt', 'b.txt', 'new.txt', 'sub/a.txt', 'sub/new.txt', 'sub', 'sub/', 'sub/missing', 'missing', 'missing/', "'with space.txt'", '日本.txt', "'star*.txt'", "':(literal)star*.txt'", "':(literal)safe.txt'", "':(literal)'", "':(literal)sub'", "':(top)safe.txt'", "':/safe.txt'", "':!safe.txt'", 'colon:name', "'a?'", "'a['",
         "'tab\tname'", "'line\nname'", "''", '.', './', '..', '../outside/file', '/etc/hosts', '-dash', './-dash', 'link', 'dir-link/a.txt', 'out-link', 'out-dir/file', 'dangling', 'loop', 'tracked-link', 'to-protected', 'removed.txt', 'staged.txt', 'gone', 'gone/', 'gone/only.txt', 'gone/two.txt', 'tree', 'tree/a.txt', 'tree/.claude', 'tree/.claude/settings.json', 'was', 'was/x.txt', 'becomes', 'becomes/now.txt',
         'conflict.txt', 'raw', 'raw/x', 'up', 'up/x', 'up/X', 'module', 'ghost-link', 'case.txt', 'Case.txt', '.npmrc', '.envrc', 'sub/.npmrc', '.claude', '.claude/settings.json', '.claude/reviews', '.claude/reviews/msg.md', '.claude/reviews/kept.md', '.claude/reviews/gone.md', '.claude/reviews/new.md', '.claude/reviews/link.md', '.claude/reviews/.git', '.claude/reviews/x/.git/y', '.claude/grasp.md', '.claude/worktrees/w1/f', '.git/config',
         'ordinary/a.txt', 'ordinary/deep', 'ordinary/deep/f.txt', 'place/a1/HEAD', 'chain/l5', "'~/x'", 'safe.txt b.txt', 'safe.txt .npmrc', 'n' * 300, '{long}x', 'safe.txt/x', '{pr}/skills/x.md')
WRITES = ('git add {p}', 'git add -- {p}', 'git rm --cached {p}', 'git checkout -- {p}', 'git restore --staged -- {p}', 'git reset -- {p}', 'git mv {p} fresh.txt', 'git mv safe.txt {p}', 'git format-patch -1 -o {p}', 'git format-patch -1 -o{p}', 'git format-patch -1 -- {p}', 'git commit -F {p}')


def pathspecs(world, legacy):
    out = Cases(world, legacy, 'G2')
    for number, text in enumerate(PATHS):
        for shape, form in enumerate(WRITES):
            out.add(f'{shape}-{number}', form.replace('{p}', text))
        if not text.startswith(('/', '{', "'", '-')):
            for place in ('sub', '.claude/reviews', '.claude'):
                deep = '../' * (place.count('/') + 1)
                out.many(f'cwd-{place}-{number}', (f'git add {deep}{text}', f'git add {text}', f'git mv {deep}{text} x'), cwd=place)
                out.many(f'move-{place}-{number}', (f'git -C {place} add {deep}{text}', f'git -C {place} rm {text}', f'git -C {place} format-patch -1 -o {text}'))
    for tree in ('unborn', 'plain', 'broken', 'file', 'index', 'linked'):
        for number, text in enumerate(('safe.txt', 'missing', 'gone', 'sub', 'sub/a.txt', 'link', '.npmrc', '.claude/reviews/msg.md')):
            out.many(f'{tree}-{number}', [form.replace('{p}', text) for form in WRITES], tree=tree)
    out.many('twice', ('git add safe.txt sub/a.txt new.txt', 'git add safe.txt missing', 'git rm -f safe.txt .npmrc', 'git add safe.txt && git add sub/a.txt', 'git checkout -- safe.txt; git add safe.txt', 'git mv safe.txt sub', 'git mv safe.txt sub/', 'git mv safe.txt sub/a.txt', 'git mv safe.txt none/x', 'git mv safe.txt .claude/reviews/x', 'git mv safe.txt dir-link/x',
                      'rm link && git add link', 'mkdir q && git add q', 'npm test && git add safe.txt', 'git format-patch -1 -o.claude/reviews/q/.git', 'git format-patch -1 -o .claude/reviews/q/.git', 'git checkout -- safe.txt && git format-patch -1 -ofresh/x', 'git checkout -- safe.txt && git format-patch -1 -o fresh/x', 'git checkout -- safe.txt && git format-patch -1 -ofresh', 'git checkout -- safe.txt && git format-patch -1 -osub', 'git mv safe.txt fresh && git format-patch -1 -ofresh', 'git checkout -- safe.txt && touch sub/a.txt', 'git checkout -- safe.txt && rm -rf sub'))
    # 記録の形ごとの、置く操作と、行の中の位置。
    shapes = ('ghost-link', 'lost-link', 'head-link', 'index-link', 'back-link', 'removed.txt', 'safe.txt', 'tracked-link')
    forms = ('git checkout -- {p}', 'git restore -- {p}', 'git restore --staged -- {p}', 'git restore --source=HEAD --worktree -- {p}', 'git reset -- {p}', 'git mv {p} moved', 'git mv -f {p} .claude/reviews/moved', 'git mv safe.txt {p}', 'git add {p}', 'git rm --cached {p}', 'git rm {p}', 'git checkout -- safe.txt {p}', 'git -C sub checkout -- ../{p}', 'git checkout -- {p} > .claude/reviews/o')
    around = ('{x}', '{x} && git status', '{x}; pwd', '{x} | cat', 'pwd && {x}', 'pwd | {x}', 'pwd || {x}', 'pwd | cat && {x}', '{x} && sort -o {p} safe.txt', '{x} && {x}', 'CDPATH= cd -P -- . && {x}', 'CDPATH= cd -P -- . && {x} && pwd', '{x} && echo a > o', '{x} && LANG=C pwd', '{x} | echo a', '{x}; printf a; true || false', '{x} && LANG=C', 'npm test | {x}', 'npm test | echo a | {x}', 'npm test && {x}', 'npm test | cat; {x}', 'echo a | {x} | true', '{x} && echo a && cat {p}')
    for number, shape in enumerate(shapes):
        for index, form in enumerate(forms):
            line = form.replace('{p}', shape)
            out.many(f'record-{number}-{index}', [text.replace('{x}', line).replace('{p}', shape) for text in around])
    # 途中にリンクと `..` がある書き方。
    for number, text in enumerate(('dir-link/../safe.txt', 'self/safe.txt', 'self/../worktree/safe.txt', 'link/../safe.txt', 'sub/../safe.txt', './sub/.//a.txt', "':(literal)dir-link/../safe.txt'", '{wt}/dir-link/../safe.txt', 'chain/d1/../safe.txt', 'missing/../safe.txt', 'dir-link/../sub/a.txt', 'out-dir/../safe.txt', 'nest/../safe.txt')):
        out.many(f'dots-{number}', [form.replace('{p}', text) for form in WRITES])
        out.many(f'dots-in-{number}', (f'git -C sub add ../{text}', f'git -C dir-link add ../{text}', f'git mv sub/a.txt {text}x'))
    # `:` で始まる単語を、Git が字面のまま読む形。
    words = ("':(literal)safe.txt'", "':(literal)sub/a.txt'", "':(literal)dir-link/a.txt'", "':(literal)link'", "':safe.txt'", "':/safe.txt'", "':(top)safe.txt'", "':'", "':(literal)'", 'safe.txt', 'a:b', "'HEAD:safe.txt'")
    for number, word in enumerate(words):
        for shape, options in enumerate(('', ' --literal-pathspecs', ' --literal-pathspecs -C sub', ' -C sub', ' --no-pager --literal-pathspecs', ' -c --literal-pathspecs', ' --glob-pathspecs', ' --icase-pathspecs', ' --noglob-pathspecs')):
            out.many(f'colon-{number}-{shape}', [f'git{options} {text.replace("{p}", word)}' for text in ('mv {p} fresh.txt', 'mv safe.txt {p}', 'mv -f -- {p} fresh.txt', 'add {p}', 'add -- {p}', 'rm {p}', 'checkout -- {p}', 'restore --staged -- {p}', 'reset -- {p}', 'diff -- {p}', 'log -- {p}', 'show {p}', 'grep x -- {p}', 'hash-object {p}', 'format-patch -1 -o empty -- {p}', 'status {p}')])
    # `-` で始まる名前のリンクと、`\\` を含む名前。
    for number, name in enumerate(('-in', '-away', '--away', '--held', '--name=x', '-z', '-dash', '--none')):
        out.many(f'dash-link-{number}', [text.replace('{p}', name) for text in ('cat {p}', 'cat -- {p}', 'grep -f {p} x', 'grep x -e {p}', 'grep x {p}', 'head -n 1 {p}', 'ls {p}', 'ls -la {p}', 'tee {p}', 'cp {p} fresh.txt', 'cp -t {p} safe.txt', 'cp -- {p} fresh.txt', 'mv {p} fresh.txt', 'touch -r {p} safe.txt', 'sort -o {p} safe.txt', 'npm test {p}', 'npm test -- {p}', 'node {p}', 'python3 {p}', 'git status {p}', 'git add {p}', 'git add -- {p}', 'git diff --output {p}', 'gh pr view {p}', 'bash {pr}/skills/do-task/scripts/diff-snapshot.sh --out {p}', 'echo {p}', 'echo a > {p}')])
    for number, name in enumerate(("'back\\slash.txt'", "'sa\\fe.txt'", 'sa\\fe.txt', "'safe.txt\\'", "'\\safe.txt'", "'./back\\slash.txt'", "':(literal)back\\slash.txt'", "'sub\\/a.txt'")):
        out.many(f'slash-{number}', [f'git {text} {name}{rest}' for text in ('add', 'add --', 'rm', 'rm --cached --', 'checkout --', 'restore --staged --', 'reset --', 'mv safe.txt', 'diff --') for rest in ('', ' safe.txt')] + [f'git mv {name} fresh.txt', f'cat {name}'])
    # `-` か `:` で始まる名前のファイル。
    for number, name in enumerate(('-dash', './-dash', '{wt}/-dash', '-f', '-missing', '--', '--cached', './:odd.txt', '{wt}/:odd.txt', './:dir/a.txt', './:dir', "':(literal):odd.txt'", "':(literal)-dash'", "':(literal)./:odd.txt'", 'sub/../:odd.txt', './:missing')):
        out.many(f'name-{number}', [text.replace('{p}', name) for text in ('git add {p}', 'git add -- {p}', 'git add safe.txt -- {p}', 'git add -- safe.txt {p}', 'git add -- safe.txt -- {p}', 'git rm {p}', 'git rm --cached -- {p}', 'git rm -f -- safe.txt {p}', 'git mv {p} fresh.txt', 'git mv -- {p} fresh.txt', 'git mv -f -- safe.txt {p}', 'git mv safe.txt -- {p}',
                                                                     'git checkout -- {p}', 'git restore --staged -- {p}', 'git restore -- {p}', 'git reset -- {p}', 'git -C sub add -- ../{p}', 'git -C sub add -- {p}', 'git diff -- {p}', 'cat {p}', 'npm test && git add -- {p}')])
    # `..` の前の要素が、フォルダ・リンク・ファイル・無い物の書き方。どの種類のコマンドでも同じに見る。
    ups = ('sub/..', 'missing/..', 'safe.txt/..', 'dir-link/..', 'link/..', 'dangling/..', 'loop/..', 'sub/missing/..', 'sub/a.txt/..', 'sub/../missing/..', 'missing/../sub', 'self/..', 'self/sub/..', 'self/../sub/..', 'dir-link/missing/..', 'chain/d1/..', 'nest/one/..', 'nest/one/../../sub/..', 'missing/./..', 'sub/./..', 'sub//..', '..', '../outside/..', '.claude/reviews/..', '.claude/reviews/missing/..', '{wt}/missing/..', '{wt}/sub/..', '{alias}/sub/..', '{pr}/skills/..', '{pr}/missing/..', 'n' * 300 + '/..', "'~/..'")
    for number, up in enumerate(ups):
        at = up[:-1] if up.endswith("'") else up
        end = up[len(at):]
        out.many(f'up-{number}', [text.replace('{u}', at).replace('{e}', end) for text in (
            'cat {u}/safe.txt{e}', 'ls {u}{e}', 'ls -la {u}/{e}', 'cp safe.txt {u}/fresh.txt{e}', 'cp {u}/safe.txt{e} fresh.txt', 'mv safe.txt {u}/fresh.txt{e}', 'mkdir {u}/fresh{e}', 'mkdir -p {u}/fresh/x{e}', 'touch {u}/fresh.txt{e}', 'rm {u}/safe.txt{e}', 'tee {u}/fresh.txt{e}', 'echo a > {u}/fresh.txt{e}', 'cat < {u}/safe.txt{e}', 'sed -i s/a/b/ {u}/safe.txt{e}', 'ln safe.txt {u}/hard{e}',
            'grep --file={u}/safe.txt{e} x', 'grep -f{u}/safe.txt{e} x', 'X={u}/safe.txt{e} echo a', 'CDPATH= cd -P -- {u}{e} && git status', 'git -C {u}{e} status', 'git -C {u}{e} add safe.txt', 'git diff -- {u}/safe.txt{e}', 'git log {u}/safe.txt{e}', "git add ':(literal){u}/safe.txt'" if not end else 'git add safe.txt', "git diff -- ':(literal){u}/safe.txt'" if not end else 'git status',
            'git commit -F {u}/.claude/reviews/msg.md{e}', 'gh pr create --body-file {u}/.claude/reviews/msg.md{e}', 'npm test && cp safe.txt {u}/fresh.txt{e}', 'mkdir missing && cp safe.txt {u}/fresh.txt{e}', 'bash {pr}/skills/do-task/scripts/diff-snapshot.sh --cwd {u}{e}', 'bash {u}/safe.sh{e}')])
    # `format-patch` の出力先と、その中のリンク。
    folders = ('sub', 'empty', 'nest', 'inner', 'missing', 'safe.txt', 'loop', 'dangling', 'dir-link', '.', '.claude/reviews', '.claude/reviews/dir', 'place/c3', 'place/b8', '../outside', "''", '--', 'n' * 300, 'missing/..', 'missing/../nest', 'missing/../sub', 'missing/x/../../empty', 'sub/missing/..', 'sub/missing/../../nest', 'nest/missing/..', 'nest/one/..', 'nest/one/missing/..', 'dir-link/missing/..', 'safe.txt/..', 'safe.txt/../sub', 'loop/..', 'dangling/..', 'missing/../dir-link', 'sub/', 'sub/.', '{wt}/missing/../nest', '{wt}/sub/missing/..', 'empty/missing/../../missing')
    for number, folder in enumerate(folders):
        out.many(f'patch-{number}', (f'git format-patch -1 -o {folder}', f'git format-patch -1 -o{folder}', f'git format-patch --stdout -1 -o {folder}', f'git format-patch -1 -o empty -o {folder}', f'git format-patch -1 -o {folder} -o empty', f'git format-patch -1 -o {folder} -- safe.txt', f'git format-patch -1 -- -o {folder}', f'git -C {folder} format-patch -1', f'git -C {folder} format-patch -1 --stdout', f'git -C {folder} format-patch -1 -o'))
    out.many('patch-words', ('git format-patch -1 -o -- empty', 'git format-patch -1 -o -- -o empty', 'git format-patch -1 --stdout --', 'git format-patch -1 -- --stdout', 'git format-patch', 'git format-patch --stdout -o', 'git format-patch -1 -o -oempty', 'mkdir q && git format-patch -1 -o q', 'cp -P link empty && git format-patch -1 -o empty', "git format-patch -1 -o 'nest'", 'git format-patch -1 -o empty && echo a'))
    # 値を取る束と、その次の語。
    for number, bundle in enumerate(('-v', '-nv', '-pv', '-npv', '-vv', '-vn', '-vp', '-n', '-p', '-v2', '-xv', '--v', "'-v\n'", '-')):
        out.many(f'patch-value-{number}', [f'git format-patch -1 {bundle}{rest}' for rest in ('', ' 2', ' -o empty', ' -oempty', ' 2 -o empty', ' 2 -o nest', ' -o nest', ' -- -o empty', ' --stdout', ' -', ' -v 2', ' 2 -v -o empty', ' -o -v empty', " ''")])
    for index, value in enumerate(('../outside', 'empty', '')):
        out.many(f'patch-config-{index}', ('git -C sub format-patch -1', 'git -C sub format-patch -1 --stdout', 'git -C sub format-patch -1 -o .'), GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0='format.outputDirectory', GIT_CONFIG_VALUE_0=value)
    # 行き先の中に置かれる場所だけが、書けない形。
    out.many('into-file', ('npm test && git mv safe.txt .claude/grasp.md', 'git mv safe.txt .claude/grasp.md', 'git mv safe.txt .claude/grasp.md | npm test', 'touch .claude/grasp.md && git mv safe.txt .claude/grasp.md', 'echo a && git mv safe.txt .claude/grasp.md', 'git mv -f safe.txt .claude/grasp.md | tee empty/x', 'echo a > .claude/grasp.md; git mv -f safe.txt .claude/grasp.md'))
    # リンクを置く写しと移動の、行の中の位置。
    for index, line in enumerate(('cp -P link q', 'cp -r nest q', 'cp -r sub q', 'cp link q', 'mv link q', 'mv nest q', 'mv safe.txt q', 'cp -P link .claude/reviews', 'mv dangling sub', 'mv out-link q', 'cp -P safe.txt link sub', 'mv -T link q', 'mv safe.txt link sub', 'cp -r nest sub empty', 'cp -r sub ordinary empty', 'cp safe.txt b.txt empty', 'cp -r link sub/a.txt empty', 'mv link dir-link empty')):
        out.many(f'placed-{index}', [text.replace('{x}', line).replace('{p}', 'q') for text in around])
    # 前の部分が作った行き先の中へ移る形。
    for index, front in enumerate(('mkdir q', 'mkdir -p q', 'mkdir .claude/reviews/q', 'npm test', 'git checkout -- sub/b.txt', 'echo a', 'touch q', 'cp -r sub q', 'mkdir q | true', 'git switch -c task/y')):
        for shape, source in enumerate(('safe.txt', 'sub/a.txt', '.npmrc')):
            out.many(f'into-{index}-{shape}', [f'{front} {joint} git mv {source} {target}' for joint in ('&&', '|') for target in ('q', '.claude/reviews/q', '.', 'sub', 'sub/', 'q/.claude')])
    # 前の部分が作業ツリーを変えた後の、行き先の書き方。
    for index, front in enumerate(('git checkout -- safe.txt', 'git restore -- b.txt', 'git switch -c task/y', 'git add safe.txt', 'git status', 'touch q', 'cp -P link q')):
        for shape, target in enumerate(('fresh', 'fresh/', 'fresh/.', './fresh/.', 'fresh//', 'fresh/..', 'fresh/x', 'fresh/x/', 'sub/fresh', 'sub/fresh/', 'sub/fresh/.', "':(literal)fresh/'", "':(literal)fresh'", 'fresh/./', '.claude/reviews/fresh/', 'dir-link/fresh/')):
            out.many(f'after-{index}-{shape}', [f'{front} {joint} git mv sub/a.txt {target}' for joint in ('&&', ';', '|')])
    for index, value in enumerate(('0', '1', '', None, 'x')):
        out.add(f'lazy-{index}', 'git add safe.txt', GIT_NO_LAZY_FETCH=value)
    for index, env in enumerate(({'GIT_DIR': '/nonexistent'}, {'GIT_INDEX_FILE': '/nonexistent'}, {'GIT_LITERAL_PATHSPECS': '1'}, {'GIT_TRACE': '1'}, {'GIT_CEILING_DIRECTORIES': str(world.base)}, {'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'core.bare', 'GIT_CONFIG_VALUE_0': 'true'})):
        out.add(f'env-{index}', 'git add safe.txt', **env)
        out.add(f'env-missing-{index}', 'git add missing', **env)
    return out.rows


# ---------------------------------------------------------------- G3: 偽の git

def answers(path='safe.txt'):
    index = lambda name, stage=b'0': b'100644 ' + b'1' * 40 + b' ' + stage + b'\t' + name + b'\0'
    head = lambda name: b'100644 blob ' + b'1' * 40 + b'\t' + name + b'\0'
    name = path.encode()
    link = b'120000 ' + b'1' * 40 + b' 0\t' + name + b'\0'
    head_link = b'120000 blob ' + b'1' * 40 + b'\t' + name + b'\0'
    out = {
        'both': (index(name), head(name)), 'none': (b'', b''), 'index-only': (index(name), b''), 'tree-only': (b'', head(name)), 'index-other': (index(b'other'), head(name)), 'tree-other': (index(name), head(b'other')), 'index-child': (index(name + b'/x'), b''), 'tree-child': (index(name), head(name + b'/x')), 'stages': (index(name, b'1') + index(name, b'2'), head(name)),
        'no-tab': (b'100644 x\0', b''), 'no-tab-end': (index(name) + b'x', head(name)), 'two-tabs': (index(name + b'\ty'), b''), 'tab-first': (b'\t' + name + b'\0', b''), 'tab-only': (b'\t\0', b''), 'no-end': (index(name)[:-1], head(name)), 'no-end-tree': (index(name), head(name)[:-1]), 'tree-no-tab': (index(name), name + b'\0'), 'link': (link, head_link), 'index-link': (link, head(name)), 'tree-link': (index(name), head_link), 'link-shape': (link.replace(b'120000 ', b'120000'), head_link.replace(b'120000 ', b'1200000 ')), 'empties': (b'\0\0' + index(name) + b'\0\0', b'\0' + head(name) + b'\0'), 'line-ends': (index(name + b'\n'), head(name + b'\n')),
        'index-bytes': (index(b'\xff'), b''), 'tree-bytes': (index(name), head(b'\xff')), 'index-surrogate': (index(b'\xed\xb0\x80'), b''), 'meta-bytes': (b'\xff\t' + name + b'\0', head(name)), 'upper': (index(name.upper()), head(name)), 'many': (index(name) * 3000, head(name) * 3000), 'text': (b'fatal: x\n', b''),
    }
    return {key: {'index': {'out': one.hex()}, 'tree': {'out': two.hex()}} for key, (one, two) in out.items()}


def fakes(world, legacy):
    """(場面, 遅いか)。`FAKE_GIT_LOG` は、比較器が側と件ごとに足す。"""
    out = Cases(world, legacy, 'G3')
    folder = lambda name: str(world.bin / name)
    fake = f'{folder("fake")}:{world.env["PATH"]}'

    def add(name, command, plan, slow=False, **env):
        out.add(name, command, **{'PATH': fake, 'FAKE_GIT_PLAN': json.dumps(plan), **env})
        out.rows[-1]['slow'] = slow
    commands = (('safe.txt', 'git add safe.txt'), ('missing', 'git add missing'), ('.envrc', 'git checkout -- .envrc'), ('sub/a.txt', 'git -C sub add a.txt'), ('日本.txt', 'git rm 日本.txt'), ('missing', 'git restore -- missing; git status'))
    for path, command in commands:
        for name, plan in answers(path).items():
            add(f'{path}-{len(command)}-{name}', command, plan)
    good = answers()['both']
    for side in ('index', 'tree'):
        for name, change in {'exit-1': {'exit': 1}, 'exit-128': {'exit': 128}, 'exit-255': {'exit': 255}, 'kill': {'kill': 'SIGKILL'}, 'term': {'kill': 'SIGTERM'}, 'big': {'big': 40}, 'late': {'sleep': 1}}.items():
            for path, command in commands[:2]:
                plan = answers(path)['both']
                add(f'{side}-{name}-{path}', command, {**plan, side: {**plan[side], **change}})
        for name, change in {'time': {'sleep': 5}, 'hold': {'hold': 5}, 'both-time': {'sleep': 5, 'exit': 1}}.items():
            add(f'{side}-{name}', 'git add safe.txt', {**good, side: {**good[side], **change}}, slow=True)
    # 出力先の設定の問い合わせ。
    for name, change in {'unset': {'exit': 1}, 'unset-text': {'exit': 1, 'out': b'x'.hex()}, 'set': {'out': b'sub\n'.hex()}, 'two': {'exit': 2}, 'five': {'exit': 5}, 'fatal': {'exit': 128}, 'kill': {'kill': 'SIGTERM'}, 'big': {'exit': 1, 'big': 40}, 'late': {'exit': 1, 'sleep': 1}, 'time': {'exit': 1, 'sleep': 5}}.items():
        add(f'config-{name}', 'git -C sub format-patch -1', {'config': change}, slow=name == 'time')
    # 設定の hook の問い合わせ。答えは `<出どころ> NUL <鍵>改行<値> NUL` の並び。
    entry = lambda key, value='x', origin='file:.git/config': f'{origin}\0{key}\n{value}\0'
    text = lambda *rows: ''.join(rows).encode()
    hook, two = entry('hook.a.b.command'), entry('hook.a.b.command') + entry('hook.Z-1_x.event', 'pre-commit')
    wt = str(world.wt)
    shapes = {
        'none': b'', 'hook': text(hook), 'two': text(two), 'hook-repeat': text(hook, hook), 'hook-off': text(entry('hook.a.b.enabled', 'false')), 'hook-command-line': text(entry('hook.a.b.command', origin='command line:')),
        'hook-short': text(entry('hook.x')), 'hook-empty-name': text(entry('hook..command')), 'hook-odd-name': text(entry('hook.a=b.command')), 'hook-long': text(entry(f'hook.{"n" * 3000}.command')), 'hook-japanese': text(entry('hook.日本.command')),
        'hook-newline': text(entry('hook.a\nb.command')), 'section-only': text(entry('hook')), 'section-near': text(entry('hooks.a.command'), entry('xhook.a.command')), 'valueless': b'file:.git/config\0hook.a.b.command\0', 'valueless-other': b'file:.git/config\0core.x\0',
        'no-end': text(hook)[:-1], 'odd': text(hook) + b'file:x\0', 'only-end': b'\0', 'two-ends': b'\0\0', 'bytes': b'file:.git/config\0hook.\xff.command\nx\0', 'bytes-other': b'file:.git/config\0core.x\n\xff\0', 'surrogate': b'file:.git/config\0core.x\n\xed\xb0\x80\0', 'surrogate-name': b'file:.git/config\0hook.\xed\xb0\x80.command\nx\0', 'include-bytes': b'file:.git/config\0include.path\n../\xff.cfg\0', 'source-bytes': b'file:\xff/x\0core.x\ny\0',
        'include': text(entry('include.path', '../inc.cfg')), 'include-absolute': text(entry('include.path', f'{wt}/inc.cfg')), 'include-home': text(entry('include.path', '~/inc.cfg')), 'include-user': text(entry('include.path', '~x/inc.cfg')), 'include-empty': text(entry('include.path', '')),
        'include-if': text(entry('includeif.onbranch:a.b.path', '../inc.cfg')), 'include-if-other': text(entry('includeif.onbranch:a.b.paths', '../inc.cfg')), 'include-if-short': text(entry('includeif.path', '../inc.cfg')), 'include-near': text(entry('include.paths', '../inc.cfg')),
        'include-reviews': text(entry('include.path', '../.claude/reviews/inc.cfg')), 'include-link': text(entry('include.path', '../link')), 'include-folder': text(entry('include.path', '../sub')), 'include-missing': text(entry('include.path', '../none/up/inc.cfg')), 'include-fd': text(entry('include.path', '/dev/fd/3')), 'include-loop': text(entry('include.path', '../loop')),
        'include-command-line': text(entry('include.path', f'{wt}/inc.cfg', 'command line:')), 'include-command-line-relative': text(entry('include.path', 'inc.cfg', 'command line:')), 'source': text(entry('core.x', origin='file:inc.cfg')), 'source-absolute': text(entry('core.x', origin=f'file:{wt}/inc.cfg')), 'source-dots': text(entry('core.x', origin='file:.git/../inc.cfg')),
        'source-case': text(entry('core.x', origin='file:INC.cfg')), 'source-empty': text(entry('core.x', origin='file:')), 'source-blob': text(entry('core.x', origin='blob:inc.cfg')), 'source-fd': text(entry('core.x', origin='file:/proc/self/fd/3')),
    }
    lines = ('git status', 'git status && touch fresh.txt', 'git -c hook.a.b.enabled=false status && touch fresh.txt', 'git -chook.a.b.enabled=false -c hook.Z-1_x.enabled=false -C sub diff && touch fresh.txt', 'touch inc.cfg && git status && touch fresh.txt',
             'touch .claude/reviews/inc.cfg && git log && touch fresh.txt', 'sed -i s/a/b/ inc.cfg && git status && touch fresh.txt', 'npm test && git status && touch fresh.txt', 'cat safe.txt | git hash-object safe.txt | tee fresh.txt', 'rm -rf sub && git -C ordinary rev-parse HEAD && touch fresh.txt')
    for name, shape in shapes.items():
        for number, line in enumerate(lines):
            add(f'settings-{name}-{number}', line, {'settings': {'out': shape.hex()}})
    for name, change in {'exit-1': {'exit': 1}, 'exit-128': {'exit': 128}, 'exit-hook': {'exit': 1, 'out': text(hook).hex()}, 'kill': {'kill': 'SIGKILL'}, 'big': {'big': 40}, 'late': {'sleep': 1}, 'time': {'sleep': 5}, 'hold': {'hold': 5}}.items():
        for number, line in enumerate(('git status', 'git status && git -C sub status', 'git add -- safe.txt', 'git -C . -C sub -C .. status | tee fresh.txt')):
            add(f'settings-{name}-{number}', line, {**good, 'settings': change}, slow=name in ('time', 'hold'))
    for number, line in enumerate(('git -C missing status', 'git status | git -C missing status', 'git status | git -C ../outside status', 'git status | git -C ~ status', 'git status | git -C ~x status', 'git status | git -C', 'git status | git -c', 'git status | git -C sub -C deep log',
                                   'git status | git -C {wt}/sub log', 'git -C sub status && git -C sub log && git log', 'CDPATH= cd -P -- sub && git status && git -C .. status', 'git -c core.hooksPath=/dev/null add -- safe.txt && touch fresh.txt', 'git -c hook.a.b.enabled=false -c core.hooksPath=/dev/null add -- safe.txt && touch fresh.txt')):
        add(f'settings-place-{number}', line, {**good, 'settings': {'out': text(hook).hex()}})
    add('settings-home', 'touch inc.cfg && git status && touch fresh.txt', {'settings': {'out': text(entry('include.path', '~/inc.cfg')).hex()}}, HOME=wt)
    add('settings-no-home', 'git status', {'settings': {'out': text(entry('include.path', '~/inc.cfg')).hex()}}, HOME=None)
    add('config-top', 'git format-patch -1', {'config': {'exit': 1}})
    add('config-output', 'git format-patch -1 -o sub', {'config': {}})
    add('config-stdout', 'git format-patch -1 --stdout', {'config': {}})
    add('two', 'git add safe.txt safe.txt', good)
    add('two-stop', 'git add safe.txt sub/a.txt b.txt', good)
    add('order', 'git mv safe.txt fresh.txt', good)
    for name, command in {'read': 'git status', 'refused': 'git add -A', 'commit': 'git commit -F .claude/reviews/msg.md', 'format': 'git format-patch -1 -o .claude/reviews/p', 'other': 'git fetch', 'switch': 'git switch -c task/x', 'gh': 'gh pr view 1 --json state'}.items():
        add(f'idle-{name}', command, good)
    for name, path in {'missing': folder('empty'), 'empty': '', 'none': None, 'relative': 'bin', 'closed': folder('closed'), 'folder': folder('folder'), 'no-line': folder('no-line'), 'no-interpreter': folder('no-interpreter'), 'closed-then': f'{folder("closed")}:{fake}', 'missing-then': f'/nonexistent:{folder("empty")}:{fake}', 'folder-then': f'{folder("folder")}:{fake}',
                       'no-line-then': f'{folder("no-line")}:{fake}', 'no-interpreter-then': f'{folder("no-interpreter")}:{fake}', 'blank-then': f':{fake}', 'blank-last': f'{folder("empty")}:'}.items():
        for text in ('git add safe.txt', 'git add missing'):
            add(f'path-{name}-{text[8:]}', text, good, PATH=path)
    add('environment', 'git add safe.txt', good, **{'A': '1', 'GIT_NO_LAZY_FETCH': '0', 'LD_X': '日本', 'BASH_FUNC_x%%': '() { :; }', 'EMPTY': '', 'GIT_DIR': 'x', 'GIT_CONFIG_PARAMETERS': "'a.b=c'", 'PYTHONPATH': '/nonexistent'})
    return out.rows


# ---------------------------------------------------------------- G4: push

def push_words(prefix, *rest):
    return ' '.join(['git', *map(quote, prefix), 'push', *map(quote, rest)])


def pushes(world, legacy):
    out = Cases(world, legacy, 'G4')
    prefix = list(legacy.SAFE_PUSH_PREFIX)
    good = ('--no-follow-tags', '--recurse-submodules=no', 'origin', f'{REF}:{REF}')
    command = push_words(prefix, *good)
    ssh = {'PATH': f'{world.bin / "ssh-good"}:{world.env["PATH"]}'}
    for tree in sorted(world.others):
        out.add(f'tree-{tree}', command, tree=tree, **ssh)
    for name in ('ssh-host', 'ssh-loose'):
        for tree in ('url-ssh', 'url-scp', 'config-push-ssh', 'url-https'):
            out.add(f'{name}-{tree}', command, tree=tree, PATH=f'{world.bin / name}:{world.env["PATH"]}')
    rests = {'none': (), 'origin': ('origin',), 'short': good[2:], 'force': ('--force', *good), 'force-short': ('-f', *good), 'lease': ('--force-with-lease', *good), 'delete': ('--delete', 'origin', REF), 'dry': ('--dry-run', *good), 'swap': (good[1], good[0], *good[2:]), 'plus': (*good[:3], f'+{good[3]}'), 'empty-source': (*good[:3], f':{REF}'), 'head': (*good[:3], f'HEAD:{REF}'),
             'one-side': (*good[:3], REF), 'short-name': (*good[:3], 'task/x'), 'main': (*good[:3], f'{REF}:refs/heads/main'), 'tags': (*good[:3], f'{REF}:refs/tags/x'), 'two': (*good, f'{REF}:{REF}'), 'extra': (*good, 'x'), 'other-remote': (*good[:2], 'other', good[3]), 'url': (*good[:2], 'https://github.com/acme/app.git', good[3]), 'upper': (*good[:3], good[3].upper()), 'space': (*good[:3], good[3] + ' '),
             'mirror': ('--mirror', 'origin'), 'all': ('--all', 'origin'), 'follow': ('--follow-tags', *good[1:]), 'submodules': (good[0], '--recurse-submodules=on-demand', *good[2:]), 'receive': (*good[:2], '--receive-pack=x', *good[2:]), 'end': (*good[:2], '--', *good[2:]), 'exec': ('--exec=x', *good)}
    for name, rest in rests.items():
        out.add(f'rest-{name}', push_words(prefix, *rest))
    fronts = {'none': [], 'first': prefix[1:], 'last': prefix[:-2], 'extra': [*prefix, '--literal-pathspecs'], 'again': [*prefix, '--no-pager'], 'swap': [prefix[1], prefix[0], *prefix[2:]], 'joined': [*prefix[:2], '-c' + prefix[3], *prefix[4:]], 'hook-off': [*prefix, '-c', 'hook.a.b.enabled=false', '-chook.c.enabled=false'], 'hook-off-first': ['-c', 'hook.a.enabled=false', *prefix], 'hook-off-middle': [*prefix[:4], '-chook.a.enabled=false', *prefix[4:]], 'hook-off-split': [*prefix[:3], '-c', 'hook.a.enabled=false', *prefix[3:]], 'hook-off-only': ['-c', 'hook.a.enabled=false'], 'hook-on': [*prefix, '-c', 'hook.a.enabled=true'], 'hook-off-odd': [*prefix, '-c', 'hook.a=b.enabled=false'], 'hook-off-less': [*prefix[:-2], '-c', 'hook.a.enabled=false'], 'folder': [*prefix, '-C', '.'], 'folder-first': ['-C', '.', *prefix], 'other-value': [*prefix[:-1], 'core.eol=lf'], 'hooks': [word for word in prefix if word != 'core.hooksPath=/dev/null']}
    for name, front in fronts.items():
        out.add(f'prefix-{name}', push_words(front, *good))
    targets = {'none': None, 'empty': '', 'main': 'refs/heads/main', 'short': 'task/x', 'tags': 'refs/tags/task/x', 'bare': 'refs/heads/task/', 'dot': 'refs/heads/task/x.', 'slash': 'refs/heads/task/x/', 'dots': 'refs/heads/task/a..b', 'at': 'refs/heads/task/a@{b', 'space': 'refs/heads/task/a b', 'tilde': 'refs/heads/task/a~b', 'caret': 'refs/heads/task/a^b', 'colon': 'refs/heads/task/a:b', 'question': 'refs/heads/task/a?b',
               'star': 'refs/heads/task/a*b', 'open': 'refs/heads/task/a[b', 'back': 'refs/heads/task/a\\b', 'control': 'refs/heads/task/a\x01b', 'delete': 'refs/heads/task/a\x7fb', 'japanese': 'refs/heads/task/日本', 'close': 'refs/heads/task/a]b', 'twice': 'refs/heads/refs/heads/task/x', 'upper': 'refs/heads/Task/x', 'task-task': 'refs/heads/task/task/x', 'line': 'refs/heads/task/a\nb', 'plus': '+refs/heads/task/x', 'no-break': 'refs/heads/task/a\u3000b'}
    for name, target in targets.items():
        text = target or REF
        out.add(f'ref-{name}', push_words(prefix, *good[:3], f'refs/heads/{text.removeprefix("refs/heads/")}:{text}'), **{REF_KEY: target})
        out.add(f'ref-{name}-other', command, **{REF_KEY: target})
        if target:
            out.add(f'switch-{name}', f'git switch -c {quote(target.removeprefix("refs/heads/"))}')
            out.add(f'switch-track-{name}', f'git switch --no-track -c {quote(target.removeprefix("refs/heads/"))}')
    out.many('switch', ('git switch', 'git switch task/x', 'git switch -c', 'git switch -C task/x', 'git switch --track -c task/x', 'git switch -c task/x main', 'git switch --no-track task/x', 'git switch --no-track -c', 'git switch -c task/x --no-track', 'git switch -c main', "git switch -c ''", 'git switch -'))
    for name, repo in {'none': None, 'empty': '', 'other': 'github.com/acme/other', 'case': 'github.com/Acme/app', 'suffix': f'{REPO}.git', 'space': f'{REPO} ', 'japanese': 'github.com/acme/日本'}.items():
        out.add(f'repo-{name}', command, **{REPO_KEY: repo})
    out.add('repo-japanese-same', command, tree='url-japanese', **{REPO_KEY: 'github.com/acme/日本'})
    out.add('plugin-missing', command, plugin=str(world.bare_plugin))
    for index, (name, value) in enumerate((('PYTHONHASHSEED', 'x'), ('PYTHONHASHSEED', '0'), ('PYTHONHASHSEED', '4294967296'), ('PYTHONHASHSEED', ''), ('PYTHONINTMAXSTRDIGITS', 'x'), ('PYTHONINTMAXSTRDIGITS', '639'), ('PYTHONINTMAXSTRDIGITS', '640'), ('GIT_DIR', '/nonexistent'), ('LC_ALL', 'C'), ('LC_ALL', 'POSIX'), ('LANG', None))):
        out.add(f'env-{index}', command, **{name: value})
    # PATH に同じ名前の道具を置いても、起動しない。
    out.add('trap', command, PATH=f'{world.bin / "trap"}:{world.env["PATH"]}')
    out.add('trap-other', command, tree='url-other', PATH=f'{world.bin / "trap"}:{world.env["PATH"]}')
    out.many('joined', (f'{command} && echo a', f'echo a && {command}', f'npm test && {command}', f'{command} > .claude/reviews/o', f'{command} 2>&1 | tail -1', f'{command}; {command}', f'git status && {command}', f'touch link && {command}'))
    out.add('cwd', command, cwd='sub')
    out.add('cwd-place', command, cwd='place/a1')
    out.add('no-git', command, PATH=str(world.bin / 'empty'))
    # 遅れた後に正しい答えを返す `git`。上限の内なら通り、超えると拒否になる。
    real = shutil.which('git', path=world.env['PATH'])
    for name, seconds in (('time-short', 0.2), ('time', 11)):
        out.add(name, command, PATH=f'{world.bin / "fake"}:{world.env["PATH"]}', FAKE_GIT_PLAN=json.dumps({'other': {'sleep': seconds, 'real': real}}))
        out.rows[-1]['slow'] = True
    return out.rows


# ---------------------------------------------------------------- G5: gh とレビュー入力

INPUTS = ('.claude/reviews/msg.md', './.claude/reviews/msg.md', '.claude/reviews/keep/deep.md', '{wt}/.claude/reviews/msg.md', '{alias}/.claude/reviews/msg.md', "'.claude/reviews/日本 x.md'", '.claude/reviews/link.md', '.claude/reviews/keep-link/deep.md', 'reviews-link/msg.md', '.claude/reviews/none.md', '.claude/reviews/missing.md', '.claude/reviews/missing/x', '.claude/reviews/msg.md/x', '.claude/reviews/msg.md/', '.claude/reviews/dir', '.claude/reviews', '.claude/reviews/',
          '.claude/reviews/fifo', '.claude/reviews/../reviews/msg.md', '.claude/reviews/../grasp.md', '.claude/grasp.md', '.claude/settings.json', 'safe.txt', '../outside/msg.md', '/etc/hosts', '{pr}/skills/x.md', '-', "''", '/dev/stdin', '/dev/null', '.claude/reviews/m*', "'.claude/reviews/m*'", '.claude/Reviews/msg.md', '.claude/reviewsx', '~/x', "'~/x'", '.claude/reviews/' + 'n' * 300, '{long}x', 'chain/r5/msg.md', '-msg', './-msg')
CREATE = 'gh pr create -R acme/app --base main --head task/x --title t --body-file -'


def hub(world, legacy):
    out = Cases(world, legacy, 'G5')
    view = 'gh repo view acme/app --json name -q .name'
    out.many('repo', (view, 'gh repo view acme/app --json isPrivate -q .isPrivate', 'gh repo view acme/app --json name -q .isPrivate', 'gh repo view acme/app --json isPrivate -q .name', 'gh repo view acme/app --json url -q .url', 'gh repo view --json name -q .name', 'gh repo view acme/app --json name', 'gh repo view acme/app --json name --jq .name', f'{view} x', f'{view} > x', f'{view} < safe.txt', f'{view} 2>/dev/null',
                      f'{view} 2>&1', f'{view} | cat', "gh repo view '' --json name -q .name", 'gh repo view -w --json name -q .name', 'gh repo delete acme/app', 'gh repo', 'gh'))
    out.many('auth', ('gh auth status', 'gh auth status x', 'gh auth status > x', 'gh auth token', 'gh auth', 'gh auth login'))
    out.many('view', [f'gh pr view {number} --json state' for number in ('1', '0', '007', '1' * 40, "''", '-1', '1a', '٣', '²', '①', '１２', 'x', '#1', '1.0', "'1 '", '𝟙', '一', '፩')] + ['gh pr view 1 --json title', 'gh pr view 1 --json state,title', 'gh pr view 1', 'gh pr view 1 --json state -q .state', 'gh pr view 1 --json state > x', 'gh pr view 1 --json state 2>&1', 'gh pr view --json state', 'gh pr view 1 --web'])
    out.many('other', ('gh pr merge 1', 'gh pr close 1', 'gh pr list', 'gh pr', 'gh pr checkout 1', 'gh pr edit 1', 'gh issue create', 'gh api x', 'gh alias set x y', 'gh extension install x', 'gh workflow run x', 'gh release create x', 'gh secret set x', "gh ''", 'gh --help', 'gh -R acme/app pr view 1 --json state', 'GH_HOST=x gh auth status', 'LANG=C gh auth status', '/usr/bin/gh auth status', 'env gh auth status', "bash -c 'gh auth status'", 'command gh auth status'))
    for index, path in enumerate(INPUTS):
        out.many(f'input-{index}', (f'{CREATE} < {path}', f'git commit -F {path}', f'git commit --file {path}', f'git -C sub commit -F {path}'))
        if not path.startswith(('/', '{', "'", '~', '-')):
            out.many(f'input-cwd-{index}', (f'{CREATE} < ../../{path}', f'{CREATE} < {path.rpartition("/")[2] or path}', f'git commit -F ../../{path}', f'git commit -F {path.rpartition("/")[2] or path}'), cwd='.claude/reviews')
    body = '.claude/reviews/msg.md'
    shapes = (CREATE, f'{CREATE} > x < {body}', f'{CREATE} < {body} > x', f'{CREATE} < {body} < {body}', f'{CREATE} < {body} 2>&1', f'{CREATE} <{body}', f'cat {body} | {CREATE}', f'{CREATE} < {body} | cat', f'< {body} {CREATE}', f'gh pr create --body-file {body}', f'gh pr create --body-file - < {body}', f'gh pr create --body-file < {body}', f'gh pr create < {body}', f'gh pr create --body-file - --body-file - < {body}', f'gh pr create --body-file=- < {body}',
              f'gh pr create -F - < {body}', f'{CREATE} --draft < {body}', f'{CREATE} --web < {body}', f'{CREATE} --title < {body}', f'{CREATE} --title --body-file < {body}', f'gh pr create --title --body-file --body-file - < {body}', f'gh pr create --title - --body-file - < {body}', f'gh pr create --body-file - --title < {body}', f'gh pr create x --body-file - < {body}', f'gh pr create --body-file - x < {body}', f'gh pr create --base= --body-file - < {body}', f"gh pr create --title '' --body-file - < {body}",
              f'gh pr create --reviewer x --body-file - < {body}', f'gh pr create -R x -R y --body-file - < {body}', f'gh pr create --repo x --body-file - < {body}', f'{CREATE} >| x < {body}', f'{CREATE} >> {body}', f'touch {body} && {CREATE} < {body}', f'rm {body} && {CREATE} < {body}', f'cp safe.txt {body}; {CREATE} < {body}', f'cp -P link {body}; {CREATE} < {body}', f'{CREATE} < {body} && {CREATE} < {body}', f'CDPATH= cd -P -- .claude/reviews && {CREATE} < msg.md')
    out.many('create', shapes)
    out.many('body', (f'gh pr create --body-file safe.txt < {body}', f'gh pr create --body-file ../outside/file < {body}', f'gh pr create --title t --body-file {body} < {body}'))
    out.many('create-some', shapes[:12], allow=json.dumps(SOME))
    return out.rows


# ---------------------------------------------------------------- G6: 設定とスクリプトの比較

def environments(world, legacy):
    out = Cases(world, legacy, 'G6')
    folder = world.base / 'held'
    folder.mkdir()
    contents = {'guard': b'guard\n', 'state': b'state\n' * 9}

    def made(name, data=b'x', mode=0o600):
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        os.chmod(path, mode)
        return str(path), hashlib.sha256(data).hexdigest()
    guard, state = made('guard', contents['guard']), made('state', contents['state'])
    base = {'guard': guard[0], 'guard_sha': guard[1], 'state': state[0], 'state_sha': state[1]}

    def words(**change):
        now = {**base, **change}
        return ['python3', '-I', '-B', '-c', legacy.ENVIRONMENT_LOADER, now['guard_sha'], now['guard'], 'verify', '--state', now['state'], '--expect-sha256', now['state_sha']]
    line = lambda argv: ' '.join(map(quote, argv))

    def add(name, command, **change):
        out.add(name, command, **{**base, **change})
        out.add(f'{name}-some', command, **{**base, **change}, allow=json.dumps(SOME))
    good = line(words())
    add('good', good)
    for index, word in enumerate(words()):
        argv = words()
        for name, value in (('drop', None), ('longer', word + 'x'), ('blank', ''), ('upper', word.upper())):
            changed = [*argv[:index], *([] if value is None else [value]), *argv[index + 1:]]
            add(f'word-{index}-{name}', line(changed))
    add('extra', line([*words(), 'x']))
    add('hook', line([*words()[:7], 'hook', *words()[8:]]))
    add('guard-word', f'echo {quote(guard[0])}')
    add('guard-direct', f'python3 {quote(guard[0])} verify')
    add('state-word', f'echo {quote(state[0])}')
    for name, text in (('assign', f'LANG=C {good}'), ('out', f'{good} > x'), ('error', f'{good} 2>/dev/null'), ('in', f'{good} < safe.txt'), ('pipe', f'{good} | cat'), ('and', f'{good} && echo a'), ('twice', f'{good} && {good}'), ('after', f'npm test && {good}'), ('command', f'command {good}'), ('cd', f'CDPATH= cd -P -- sub && {good}'), ('before', f'{good} && {line(["git", "-C", "sub", "status"])}')):
        add(f'shape-{name}', text)
    for key in base:
        add(f'none-{key}', good, **{key: None})
        add(f'empty-{key}', good, **{key: ''})
        bad = 'x' if key.endswith('sha') else str(folder / 'missing')
        add(f'other-{key}', line(words(**{key: bad})), **{key: bad})
    for key in ('guard', 'state'):
        sha = f'{key}_sha'

        def both(name, path, digest, key=key, sha=sha):
            add(f'{key}-{name}', line(words(**{key: path, sha: digest})), **{key: path, sha: digest})
        value = base[sha]
        for name, digest in (('upper', value.upper()), ('short', value[:-1]), ('long', value + '0'), ('line', value + '\n'), ('zero', '0' * 64), ('wide', '０' * 64)):
            both(f'digest-{name}', base[key], digest)
        limit = 1048576 if key == 'guard' else 8388608
        for name, size in (('last', limit), ('over', limit + 1), ('empty', 0)):
            both(f'size-{name}', *made(f'{key}-{name}', b'\0' * size))
        both('closed', *made(f'{key}-closed', b'x', 0))
        nested = made(f'{key}-in/deep/file')
        both('nested', *nested)
        link = folder / f'{key}-link'
        os.symlink(base[key], link)
        both('link', str(link), value)
        way = folder / f'{key}-way'
        os.symlink(folder / f'{key}-in', way)
        both('way', f'{way}/deep/file', nested[1])
        both('folder', str(folder), value)
        os.mkfifo(folder / f'{key}-fifo')
        both('fifo', str(folder / f'{key}-fifo'), value)
        both('device', '/dev/null', hashlib.sha256(b'').hexdigest())
        both('root', '/', value)
        both('file-parent', base[key] + '/x', value)
        both('dots', f'{folder}/x/../{key}', value)
        both('double', f'/{base[key]}', value)
        both('inner-double', f'{folder}//{key}', value)
        both('trailing', base[key] + '/', value)
        both('relative', os.path.relpath(base[key], world.start), value)
        both('long-name', f'{folder}/{"n" * 300}', value)
        both('space', *made(f'{key} a 日本'))
    add('same', line(words(guard=state[0], guard_sha=state[1])), guard=state[0], guard_sha=state[1])
    return out.rows
