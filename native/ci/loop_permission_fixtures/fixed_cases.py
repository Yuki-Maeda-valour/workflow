"""R4P(#601)の比較の組 B: 手で選んだ場面。拒否の行・境目・許す種類のそれぞれに 1 件以上を置く。

1 件は {'id', 'env', 'stdin'}。`env` の値は文字列かバイト列(`None` は無い変数)。記録のパスは比較器が足す。
コマンドの文字列は判定させるだけで、実行しない。
"""
import json
import os


def rule(kind, *words):
    return {'kind': kind, 'words': list(words)}


ALL = [rule('all')]
SOME = [rule('prefix', word) for word in ('echo', 'cat', 'ls', 'sed', 'find', 'awk', 'command', 'builtin', 'python3', 'bash', 'grep', 'test')] + [
    rule('prefix', 'npm', 'test'), rule('exact', 'pwd', '-P'), rule('exact', 'npm', 'ci')]
ENV = {'worktree': 'DEV_WORKFLOW_LOOP_WORKTREE', 'plugin': 'DEV_WORKFLOW_LOOP_PLUGIN_ROOT', 'allow': 'DEV_WORKFLOW_LOOP_ALLOW',
       'log': 'DEV_WORKFLOW_LOOP_PERMLOG', 'state': 'DEV_WORKFLOW_ENV_STATE', 'state_sha': 'DEV_WORKFLOW_ENV_SHA256',
       'guard': 'DEV_WORKFLOW_ENV_GUARD', 'guard_sha': 'DEV_WORKFLOW_ENV_GUARD_SHA256'}
TZ = 'JST-9'

RESERVED = ('!', 'time', 'if', 'then', 'elif', 'else', 'fi', 'for', 'while', 'until', 'do', 'done', 'select', 'case', 'esac', 'in', 'function', 'coproc')
PROTECTED = ('.git', '.vscode', '.idea', '.husky', '.cargo', '.devcontainer', '.yarn', '.mvn', '.claude', '.gitconfig', '.gitmodules', '.bashrc', '.bash_profile', '.bash_login', '.bash_aliases',
             '.bash_logout', '.zshrc', '.zprofile', '.zshenv', '.zlogin', '.zlogout', '.profile', '.envrc', '.npmrc', '.yarnrc', '.yarnrc.yml', '.pnp.cjs', '.pnp.loader.mjs', '.pnpmfile.cjs',
             'bunfig.toml', '.bunfig.toml', '.bazelrc', '.bazelversion', '.bazeliskrc', '.pre-commit-config.yaml', 'lefthook.yml', 'lefthook.yaml', '.lefthook.yml', '.lefthook.yaml',
             'gradle-wrapper.properties', 'maven-wrapper.properties', '.devcontainer.json', '.ripgreprc', 'pyrightconfig.json', '.mcp.json', '.claude.json')

# 字句と構文
LEX = ('echo a', "echo 'a b' c", 'echo "a b"', 'echo a\\ b', "echo ''", 'echo ""', "echo a''b", 'echo "a\\"b\\\\c\\d"', "echo 'a", 'echo "a', 'echo "a\\', 'echo "$x"', 'echo "`x`"', 'echo "a\nb"', "echo 'a\nb'",
       'echo a\\', 'echo a\\\nb', 'echo \\$x', 'echo \\`x', 'echo\ta', 'echo a\nb', 'echo a\rb', 'echo $x', 'echo `x`', "echo '$x' '`y`'", 'echo ~', 'echo a~b', "echo '~'", 'echo "~/x"', 'echo \\~/x', 'echo ~/x',
       'echo @{upstream}', 'echo a@{upstream}b', 'echo @{u}', 'echo (a)', 'echo a)', 'echo {a,b}', 'echo }', "echo '(){}'", 'echo # c', 'echo a#b', "echo '#'", 'echo a #', '#', 'echo a &', 'echo a & echo b',
       'echo a&&echo b', 'echo a && echo b', 'echo a &> o', 'echo a &>o', 'echo a &>> o', 'echo a || echo b', 'echo a |& cat', 'echo a | cat', 'echo a|cat', 'echo a;echo b', 'echo a;; echo b', 'echo a ;', 'echo a ; ; echo b',
       '&& echo a', '; echo a', '| cat', 'echo a &&', 'echo a |', 'echo a && && echo b', '', ' ', '\t', '> o', '2>&1', 'echo a > o', 'echo a >o', 'echo a>o', 'echo a >> o', 'echo a >| o', 'echo a > ', 'echo a > && echo b', 'echo a > > o',
       'echo a 2>o', 'echo a 2> o', 'echo a 2>>o', 'echo a 2>|o', 'echo a 2>&1', 'echo a >&2', 'echo a >&2;echo b', 'echo a >&2&&echo b', 'echo a >&2|cat', 'echo a 2>&1 | cat', 'echo a >&o', 'echo a >&1x', 'echo a >& 1', 'echo a >&', 'echo a >(cat)',
       'echo a 2>(cat)', 'echo a > (cat)', 'echo a >&1(', 'echo a1>o', 'echo 1 >o', "echo '2'>o", 'echo 12>o', 'echo a > o > sub/p', 'echo a << x', 'echo a <<< x', 'cat <(ls)', 'cat <&3', 'cat <> x', 'cat < safe.txt', 'cat <safe.txt',
       'cat < safe.txt < b.txt', 'cat <', 'cat a<safe.txt', '>o echo a', '< safe.txt cat', '2>&1 echo a', 'echo a > "o p"', "echo a > ''", 'echo \u3000a', 'echo a\u3000b', 'echo a\u00a0b', 'echo 日本 é 😀', 'echo ٣ ²', 'echo a\x0bb', 'echo a\x0cb', 'echo a\x7fb', 'echo a\x01b',
       'echo a=b', 'echo a+=b', 'echo -', 'echo --', 'echo ,;echo .', 'echo %', "echo 'a'\"b\"\\c", 'echo ^a', 'echo a^', 'echo a!b')
GLOBS = ('echo *', 'echo a?', 'echo [a]', "echo '*'", 'echo "a?"', 'echo \\*', 'echo a]', 'LANG=* echo a', 'cat star*.txt', "cat 'star*.txt'", 'echo a > o*', "echo a > 'o*'", 'cat < s*', 'rm *', "echo '*'*")
# 許可リスト
ALLOW = ('true', 'npm test', 'npm test a', 'npm run test', 'npm', 'npm ci', 'npm ci a', 'pwd -P', 'pwd', 'pwd -P x', 'ls', 'ls -la', 'grep -r x sub', "'echo' a", '\\echo a', 'e"ch"o a', 'echoo a', 'foo bar baz', 'foo ' + 'x' * 300, 'test -f safe.txt', '日本 a')
# パスとして読む単語
PATHS = ('cat safe.txt', 'cat ./safe.txt', 'cat sub/../safe.txt', 'cat /etc/hosts', 'cat ../outside/file', 'cat ..', 'cat .', 'cat ./', 'cat //', 'cat /', 'cat missing/x', 'cat {wt}', 'cat {wt}/', 'cat {wt}/safe.txt', 'cat {pr}/skills/x.md', 'cat {pr}',
         'cat {near}/file', 'cat {prnear}/file', 'cat {pr}/to-protected', 'cat {pr}/to-safe', 'cat {pr}/to-out', 'cat {pr}/.claude/settings.json', 'cat {alias}/safe.txt', 'cat {pralias}/skills/x.md', 'cat .claude/settings.json', 'cat .claude', 'cat .claude/reviews',
         'cat .claude/reviews/out.md', 'cat .claude/reviews/protected-link', 'cat .claude/reviews/plain-link', 'cat .claude/reviews/.git/config', 'cat .claude/worktrees', 'cat .claude/worktrees/w1/f', 'cat .claude/worktrees/.git', 'cat .claude/grasp.md', 'cat .claude/grasp.md/x',
         'cat .claude/.understand-project-done', 'cat .config/git', 'cat .config/git/config', 'cat .config/other', 'cat .config', 'cat .git', 'cat .git/config', 'cat .gitignore', 'cat sub/.git', 'cat sub/.npmrc', 'cat .npmrc/x', 'cat nested/.claude', 'cat dot/.hidden',
         'cat one', 'cat ./one', 'cat multi', 'cat dangling', 'cat dangling-protected', 'cat loop', 'cat ./loop/x', 'cat out-link', 'cat out-dir/file', 'cat plugin-link', 'cat plugin-link/x.md', 'cat claude-link', 'cat claude-link/reviews/out.md', 'cat wt-link/safe.txt', 'cat dir-link/a.txt',
         'cat reviews-link/out.md', 'cat null-link', 'cat /dev/null', 'cat //dev/null', 'cat /dev//null/', 'cat /dev/zero', 'cat -', 'cat --', 'cat -- -alias', 'cat -- -safe', 'cat -- -x/y', 'cat -a', 'cat -alias', 'cat -x/y', 'cat --x=/etc/hosts', 'cat --x=safe.txt', 'cat --x=./safe.txt', 'cat --x=.git', 'cat --x=one',
         'cat --x=', 'cat --x=a/b', 'cat --path=alias', 'cat -- --path=alias', 'cat --a/b', 'cat --x', "cat --x='~/a'", "cat '--x=~/a'", 'cat -o.git', 'cat -ko.git', 'cat -o.x', 'cat -kv', 'cat -ov', "cat -o'~'", "cat -a'~'b", 'cat -abc', 'cat -o..', 'cat -olefthook.yml', 'cat -x=y', 'cat -x=.git',
         "cat ''", "cat 'with space.txt'", 'cat 日本.txt', 'cat ' + 'n' * 300, 'cat ./' + 'n' * 300, 'cat safe.txt/x', 'cat locked/noenter/x', 'cat ./locked/noenter/../x', '{wt}/tool x', './one x', 'one x', 'v x', '../outside/tool', 'cat file name.git', 'cat .git.', 'cat a.git', 'cat -- .git', "cat '~'", "cat '~/x'", 'cat {long}')
ASSIGN = ('LANG=C echo a', 'LC_ALL=C echo a', 'LC_ALL=C', 'LANG=C LC_ALL=C echo a', 'GIT_NO_LAZY_FETCH=1 echo a', 'GIT_TERMINAL_PROMPT=0 echo a', 'CDPATH= echo a', 'CDPATH=x echo a', "CDPATH='' echo a", 'PATH=x echo a', 'FOO=1', 'LANG=.git echo a', 'LANG=sub/x echo a', 'LANG=../x echo a',
          'LANG=one echo a', "LANG='~/x' echo a", 'LANG= echo a', 'LANG=a=b echo a', 'LANG="C D" echo a', 'export LANG=C', 'export', 'export LANG', 'export LANG=C LC_ALL=C', 'export PATH=x', 'export LANG=C x', 'export LANG=/etc', 'export LANG=.git', "export 'LANG'=C", 'export LANG=one; rm one',
          'echo a LANG=C', 'LANG=/dev/null echo a', 'LANG=C > o', '_A1=x echo a', 'GIT_DIR=x echo a')
REDIRECTS = ('echo a > .claude/settings.json', 'echo a > .claude/reviews/x', 'echo a > .claude/reviews', 'echo a > .claude/reviews/plain-link', 'echo a > .claude/reviews/protected-link', 'echo a > .claude/grasp.md', 'echo a > .claude/worktrees/x', 'echo a > ../outside/x', 'echo a > /dev/null', 'echo a > null-link', 'echo a 2>/dev/null', 'echo a &> /dev/null', 'echo a > one', 'echo a > safe-link',
             'echo a > out-link', 'echo a > plugin-link/x', 'echo a > {pr}/x', 'echo a > {wt}/x', 'echo a > .', 'echo a > ..', 'echo a > loop', 'echo a > dangling', 'echo a > dangling-protected', 'echo a > .git/x > ../x', 'echo a > .git/x > .mcp.json', 'cat < ../outside/file', 'cat < /dev/null', 'cat < null-link', 'cat < {pr}/skills/x.md',
             'cat < {pr}/to-out', 'cat < one', 'cat < .claude/settings.json', 'cat < out-link', 'cat < /etc/hosts', "echo a > '~/x'", 'echo a > /dev/zero', 'echo a > /dev/null/', 'cat safe.txt > .git/x; cat .git/x', 'echo a > .git/x; cat ../x')
FILE_OPS = ('mkdir a', 'mkdir -p a', 'mkdir', 'mkdir --', 'mkdir -- -a', 'mkdir -', 'mkdir .claude/reviews', 'mkdir .claude/reviews/x', 'mkdir .claude', 'mkdir .git/x', 'mkdir .claude/worktrees/x', 'mkdir ../x', 'mkdir a .git/x ../y', 'mkdir claude-link', 'mkdir reviews-link',
            'touch a', 'touch', 'touch -a x', 'touch .claude/settings.json', 'touch .claude/reviews', 'touch .claude/grasp.md', 'touch /dev/null', 'touch ../x', 'touch one', 'touch a/', 'touch .', "touch ''", 'tee a', 'tee -a a', 'tee -aa a', 'tee -i a', 'tee --append a', 'tee .git/x', 'tee', 'echo a | tee o', 'echo a | tee .claude/settings.json',
            'cp safe.txt b', 'cp safe.txt', 'cp', 'cp -f safe.txt b', 'cp -rRpvf safe.txt b', 'cp -a safe.txt b', 'cp --archive safe.txt b', 'cp safe.txt sub', 'cp safe.txt sub/', 'cp safe.txt sub-link', 'cp safe.txt sub-link/', 'cp safe.txt b.txt ordinary', 'cp safe.txt .claude/reviews', 'cp safe.txt .claude/reviews/', 'cp safe.txt .claude', 'cp x/.mcp.json sub', 'cp .git/config a', 'cp one a', 'cp ../outside/file a', 'cp {pr}/skills/x.md a', 'cp safe.txt ../x', 'cp safe.txt {pr}',
            'cp safe.txt .git', 'cp safe.txt .vscode', 'cp safe.txt out-dir', 'cp safe.txt .', 'cp safe.txt ..', 'cp sub/ ordinary', 'cp / sub', 'cp -- -safe b', 'cp safe.txt /dev/null', 'cp safe.txt /', 'cp .claude/reviews/out.md .claude/grasp.md',
            'mv safe.txt b', 'mv safe.txt', 'mv -fv safe.txt b', 'mv -n safe.txt b', 'mv .git/config a', 'mv one a', 'mv one sub', 'mv safe.txt .git/x', 'mv ../outside/file a', 'mv {pr}/skills/x.md a', 'mv .claude/reviews/out.md a', 'mv .claude/reviews a', 'mv .claude/reviews/keep a', 'mv tree a', 'mv one/ a', 'mv safe-link b.txt sub', 'mv {pr}/to-safe a',
            'rmdir empty', 'rmdir', 'rmdir -p empty', 'rmdir .git', 'rmdir .claude/reviews', 'rmdir .claude/reviews/void', 'rmdir ../x', 'rmdir .',
            'rm safe.txt', 'rm', 'rm -f', 'rm -i safe.txt', 'rm --force safe.txt', 'rm -f safe.txt missing', 'rm one', 'rm one/', 'rm .git/config', 'rm .claude/reviews/out.md', 'rm .claude/reviews', 'rm .claude/reviews/void', 'rm .claude/reviews/protected-link', 'rm .claude/reviews/plain-link', 'rm .claude/grasp.md', 'rm .claude/grasp.md/', 'rm .claude/.understand-project-done', 'rm .claude/missing', 'rm .claude/worktrees/w1/f', 'rm .claude/worktrees',
            'rm ../outside/file', 'rm {pr}/skills/x.md', 'rm {pr}/to-safe', 'rm out-link', 'rm out-dir/file', 'rm safe.txt/x', 'rm locked/noenter/x', 'rm locked/noread/x', 'rm ' + 'n' * 300, 'rm -v- a', 'rm -- -alias', 'rm -', 'rm /dev/null', 'rm null-link', 'rm loop', 'rm dangling', 'rm .npmrc', 'rm sub/.npmrc',
            'cp sub/plain-link .claude/reviews', 'cp sub/plain-link .claude/reviews/', 'mv sub/plain-link .claude/reviews')
RECURSIVE = ('ordinary', 'ordinary/', 'ordinary//', 'missing', 'missing/', '.', './', '..', '{wt}', '{wt}/', 'wt-link', 'wt-link/', 'wt-link/.', 'safe.txt', 'safe.txt/', 'empty', 'tree', 'tree/prot', 'tree/gitdir', 'tree/gitconf', 'tree/name', 'tree/clean', 'tree/wtree', 'tree/two', 'tree/links', 'tree/void', '.claude', '.claude/reviews', '.claude/reviews/', '.claude/reviews/keep', '.claude/reviews/.git', '.claude/reviews/linked',
             '.claude/reviews/void', '.claude/worktrees', '.claude/worktrees/w1', '.claude/grasp.md', '.git', '.git/hooks', '.config', 'nested', 'dot', 'one', 'one/', 'multi/', 'dir-link', 'dir-link/', 'dir-multi//', 'reviews-link', 'reviews-link/', 'claude-link/', 'out-dir', 'out-dir/', 'plugin-link', 'plugin-link/', '{pr}', '{pr}/to-ordinary/', 'loop', 'loop/', 'dangling/', 'dangling-protected/',
             'locked', 'locked/noread', 'locked/noenter', 'locked/noenter/d', 'locked/fine', 'deep/file-last', 'deep/file-over', 'deep/dir-last', 'deep/dir-over', 'deep/dir-child', 'ordinary sub', 'ordinary tree/two', '/', '//', 'chain/l5', 'chain/d5/', 'null-link')
SED = ("sed -n 1p safe.txt", "sed -n '1,3p' safe.txt", "sed -n '$p' safe.txt", "sed -n '1,$p' safe.txt", "sed '/a/d' safe.txt", "sed '/a\\/b/p' safe.txt", "sed '/a' safe.txt", "sed '\\,a,p' safe.txt", "sed '\\,a\\,b,d' safe.txt", "sed '\\,a' safe.txt", "sed '\\' safe.txt", "sed '1,' safe.txt", "sed '1,xp' safe.txt", "sed '1' safe.txt", "sed '1pp' safe.txt",
       "sed 1,12d safe.txt", "sed '²p' safe.txt", "sed '1²p' safe.txt", "sed '1,²p' safe.txt", "sed '٣p' safe.txt", "sed ' p' safe.txt", "sed p safe.txt", "sed d", "sed '/a/,/b/p' safe.txt", "sed '/a/,3p' safe.txt", "sed '1!p' safe.txt", "sed 'p;p' safe.txt", "sed '' safe.txt", 'sed', "sed -n", "sed 'w x' safe.txt", "sed '1r x' safe.txt", "sed q safe.txt",
       "sed s/a/b/ safe.txt", "sed s/a/b/g safe.txt", "sed s/a/b/2gIp safe.txt", "sed s/a/b/e safe.txt", "sed 's/a/b/w x' safe.txt", "sed 's/a/b/٣' safe.txt", "sed s/a/b safe.txt", "sed s/a safe.txt", "sed s/ safe.txt", "sed s safe.txt", "sed 's/a\\/b/c/' safe.txt", "sed 's/a/b\\/' safe.txt", "sed 's/a/b/\\' safe.txt", "sed s,a,b, safe.txt", "sed 's|a|b|' safe.txt",
       "sed 's a b ' safe.txt", "sed sxaxbx safe.txt", "sed s1a1b1 safe.txt", "sed s日a日b日 safe.txt", "sed s²a²b² safe.txt", "sed 's\u3000a\u3000b\u3000' safe.txt", "sed s、a、b、 safe.txt", "sed 's\\a\\b\\' safe.txt", "sed '1s/a/b/' safe.txt", "sed '1,2s/a/b/p' safe.txt", "sed 's\ta\tb\t' safe.txt", "sed 's\x1ca\x1cb\x1c' safe.txt", "sed s_a_b_ safe.txt",
       "sed -i s/a/b/ safe.txt", "sed --in-place s/a/b/ safe.txt", "sed -i s/a/b/", "sed -i.bak s/a/b/ safe.txt", "sed --in-place=.b s/a/b/ safe.txt", "sed -i s/a/b/ .git/config", "sed -i s/a/b/ ../x", "sed -i s/a/b/ {pr}/skills/x.md", "sed -i s/a/b/ .claude/reviews/out.md", "sed -i s/a/b/ .git/config safe.txt", "sed -i s/a/b/ /dev/null", "sed -n -i p safe.txt",
       "sed -e p safe.txt", "sed -e", "sed -e p -e d safe.txt", "sed -e p d", "sed -e p -e 'w x' safe.txt", "sed -E -r --sandbox -n p safe.txt", "sed -f x safe.txt", "sed --posix p safe.txt", "sed -s p safe.txt", "sed -- p safe.txt", "sed -- -n p", "sed - safe.txt", "sed p -", "sed p -- -safe", "sed p -- -alias", "sed p ../x", "sed p .git/config", "sed p one", "sed p safe.txt -n", "sed p '~/x'",
       "sed 's/a/b/\n' safe.txt", "sed p safe.txt > .git/x", "sed 's/a;b/c/' safe.txt", "sed '/a;b/p' safe.txt", "sed 's/a\nb/c/' safe.txt", "sed 's/a\rb/c/' safe.txt")
FIND = ('find . -name x', 'find', "find . -name '*.txt' -print", *(f'find . {word}' for word in ('-delete', '-exec', '-execdir', '-ok', '-okdir', '-fprint', '-fprint0', '-fprintf', '-fls')), 'find . -exec echo', "find . -exec echo '{}' \\;", 'find .. -name x', 'find .git', 'find sub -execx', 'find . "-delete"')
AWK = ("awk '{print}' safe.txt", "awk '{ print }'", "awk '{print $0}' safe.txt", "awk '{ print $0 }' safe.txt", "awk 'NR==1 {print}' safe.txt", "awk 'NR==1 { print }' safe.txt", "awk '{print $1}' safe.txt", 'awk', 'awk x', "awk '{print}' -f safe.txt", "awk '{print}' -", "awk '{print}' .git/config", "awk -f x", "awk '{print}' ../x")
MOVES = ('pushd .', 'popd', 'cd sub', 'cd', 'builtin cd sub', 'builtin -- cd sub', 'command cd sub', 'command -p cd sub', 'command -pp -- builtin -- cd sub', 'command command -p -- pushd .', 'builtin command -p -- popd', 'command -v cd', 'command -V pushd', 'command -pv cd', 'command -x cd', 'command - cd', 'command', 'builtin', 'builtin --',
         'command --', 'command -p', 'command -p echo a', 'command -- echo a', 'builtin echo a', 'builtin -- -- echo a', 'echo cd pushd', "'pushd' .", '\\cd sub', "c''d sub", 'echo a && pushd .', 'echo a; command cd .', 'LANG=C cd sub', 'cd sub > o', *(f'{word} echo a' for word in RESERVED), "'!' echo a", "''time echo a", '\\if echo a', 'echo a | time echo b', 'echo if', 'command if')
# 理由が 240 文字を超える。
LONG = ' '.join(f'{{wt}}/.git/{"n" * 60}{index}' for index in range(6))
CD = ('CDPATH= cd -P -- sub && pwd -P', 'CDPATH= cd -P -- {pr} && pwd -P', 'CDPATH= cd -P -- {pr} && echo a', 'CDPATH= cd -P -- .. && pwd -P', 'CDPATH= cd -P -- missing && pwd -P', 'CDPATH= cd -P -- missing && echo a', 'CDPATH= cd -P -- safe.txt && echo a', 'CDPATH= cd -P -- sub-link && cat x.txt', 'CDPATH= cd -P -- out-dir && echo a',
      'CDPATH= cd -P -- - && pwd -P', 'CDPATH= cd -P -- -x && echo a', "CDPATH= cd -P -- '~' && pwd -P", "CDPATH= cd -P -- 'a~b' && echo a", 'CDPATH= cd -P -- su* && pwd -P', 'CDPATH= cd -P -- su* && echo a', "CDPATH= cd -P -- '' && pwd -P", "CDPATH= cd -P -- '' && echo a", 'CDPATH=x cd -P -- sub && echo a', 'LANG= cd -P -- sub && echo a', 'cd -P -- sub && echo a',
      'CDPATH= LANG=C cd -P -- sub && echo a', 'CDPATH= cd -L -- sub && echo a', 'CDPATH= cd -P sub && echo a', 'CDPATH= cd -P -- sub x && echo a', 'CDPATH= cd -P -- sub > o && echo a', 'CDPATH= cd -P -- sub && pwd -P > o', 'CDPATH= cd -P -- sub && LANG=C pwd -P', 'CDPATH= cd -P -- sub && pwd -P x', 'CDPATH= cd -P -- sub && pwd -P && echo a', 'CDPATH= cd -P -- sub',
      'CDPATH= cd -P -- sub || echo a', 'CDPATH= cd -P -- sub; echo a', 'CDPATH= cd -P -- sub | cat', 'CDPATH= cd -P -- sub && cd ..', 'CDPATH= cd -P -- sub && echo a && CDPATH= cd -P -- .. && echo b', 'echo a && CDPATH= cd -P -- sub && echo b', 'CDPATH= cd -P -- sub && cat x.txt', 'CDPATH= cd -P -- sub && cat ../safe.txt', 'CDPATH= cd -P -- sub && cat ../../outside/file',
      'CDPATH= cd -P -- .claude && cat settings.json', 'CDPATH= cd -P -- .claude && touch settings.json', 'CDPATH= cd -P -- .claude && touch grasp.md', 'CDPATH= cd -P -- .claude && touch reviews/x', 'CDPATH= cd -P -- sub && touch ../.git/x', 'CDPATH= cd -P -- sub && echo a || echo b', 'CDPATH= cd -P -- sub && echo a; echo b', 'CDPATH= cd -P -- sub && echo a | cat', 'CDPATH= cd -P -- sub && touch ../b.txt || echo b',
      'CDPATH= cd -P -- sub && echo a || touch ../b.txt', 'CDPATH= cd -P -- sub && echo a; touch ../b.txt', 'CDPATH= cd -P -- .claude && echo a || touch reviews/x', 'CDPATH= cd -P -- .claude && echo a; touch settings.json', 'CDPATH= cd -P -- sub && touch ../.git/x || touch .git/y', 'CDPATH= cd -P -- sub && touch ../.git/x; echo b', 'CDPATH= cd -P -- sub && touch ../.git/x || cat ../x',
      'CDPATH= cd -P -- sub && cat ../.git/x; touch .git/y', 'CDPATH= cd -P -- sub && foo; bar', 'CDPATH= cd -P -- sub && foo ' + 'x' * 400 + '; bar ' + 'y' * 400, 'CDPATH= cd -P -- sub && cat ../one; rm one', 'CDPATH= cd -P -- sub && echo a && echo b; echo c || echo d', 'CDPATH= cd -P -- sub && pwd -P; pwd -P', 'CDPATH= cd -P -- sub && pushd .', "CDPATH='' cd -P -- sub && pwd -P",
      'CDPATH= cd -P -- sub && LANG=C', 'CDPATH= cd -P -- sub && echo a > x; echo b > y', 'CDPATH= cd -P -- . && echo a', 'CDPATH= cd -P -- {wt} && echo a', 'CDPATH= cd -P -- {alias}/sub && echo a', 'CDPATH= cd -P -- {outwt}/sub && echo a',
      'CDPATH= cd -P -- sub && cat ' + LONG + '; cat ' + LONG, 'CDPATH= cd -P -- sub && touch ' + LONG + ' || touch ' + LONG)
WRAPPERS = ('env', 'env echo a', '/usr/bin/git x', './gh', 'sub/git x', 'command -v git', 'command -V gh', 'command git x', 'command -v git x', 'command -p gh x', 'command echo /x/git', 'command -v echo', "bash -c 'echo a'", "bash -c 'git x'", "sh -c 'gh x'", "bash -c 'echo $x'", "bash -c 'echo a; /bin/git'", "bash -c 'echo a-git-b'", "bash -c 'echo a_git'",
            "bash -c 'echo digit'", "bash -c 'echo git日'", "bash -c ''", "bash -c", 'bash -c echo git', "bash -x -c 'git x'", "bash script.sh git", 'bash', "bash sub/x.sh", "sh -c \"echo 'a\"", "bash -c 'echo a' -c 'git x'", "bash -c 'echo a &&'", "bash -lc 'git x'", "python3 -c 'print(1)'", 'python3 -B {pr}/skills/ship-task/scripts/a.py', 'echo git', 'echo a | git', 'echo a/git', "bash -c 'echo git' > o")
# 判定が別のプログラムを起動しうる語。場面の `.git` は壊れているので、`git` の答えはどれも失敗になる。
PROGRAMS = ('git', 'git status', 'git add safe.txt', 'git > .git/x', 'git -C sub status', 'git push', "'git' x", 'gh', 'gh pr view 1', 'gh < one', 'gh < ../outside/file', 'LANG=C git x', 'PATH=x git x', 'git *', 'git x > *', 'git x > ../x', 'git x < ../outside/file', 'gh x > ../x', 'gh x < *', 'gh x | cat', 'gh auth status', 'gh auth status | cat', 'cat x | gh y', 'gh x; echo a | cat', 'echo a; git x', 'git x; cat ../x', 'cat ../x; git x', 'cat one; git x', 'touch .git/x; git x',
            'CDPATH= cd -P -- sub && git x', 'CDPATH= cd -P -- sub && git x; echo a', 'CDPATH= cd -P -- sub && echo a; git x', 'CDPATH= cd -P -- sub && cat ../../x; git x', 'CDPATH= cd -P -- sub && cat ../../x; echo a', 'CDPATH= cd -P -- sub && gh x || cat ../../x', 'time git x', 'command git', 'builtin git x', 'GIT_NO_LAZY_FETCH=1 git x', "echo a && 'gh' x")
MIX = ('touch .git/a; touch .npmrc', 'touch .git/a; foo', 'foo; touch .git/a', 'cat one; rm one', 'rm one; cat one', 'mv one sub/two', 'rm one one', 'cp one one', 'touch .git/a > ../x', 'touch .git/a .git/b .git/c', 'touch ' + ' '.join(f'.git/{"n" * 60}{index}' for index in range(9)), 'cat ' + ' '.join(f'.git/{"n" * 60}{index}' for index in range(9)), 'cat .git/a > .git/a', 'cat .git/a > .git/b',
       'cp .git/a .git/a', 'cp safe.txt .git/a .git', 'mv .git/a .git/b', 'sed p .git/a > .git/a', 'echo a | tee .git/x | cat', 'LANG=.git/a echo a > .git/a', 'cat ' + '日' * 250 + '/../../../x', 'touch .git/' + '日' * 250, 'echo ' + 'a' * 600, 'rm -rf tree/prot tree/name ../x', 'rm -rf tree one/', 'cat .git/a one', 'mkdir .git/' + 'a' * 210)
# 判定の途中で止まる形: 番号・代入・場所・名前の決まりと、フォルダの中身の数の上限。
SHAPES = ('echo a 0<safe.txt', 'cat 3<safe.txt', 'cat 3 <safe.txt', 'echo ٣>o', 'echo ٣ >o', 'echo a 2147483647>o', 'echo a 2147483648>o', 'echo a >&2147483647', 'echo a >&2147483648', 'echo a 0000000000002>o', 'LANG+=x echo a', "'LANG+=x' echo a", 'echo LANG+=x', 'GIT_NO_LAZY_FETCH=0 echo a', 'GIT_NO_LAZY_FETCH= echo a',
          'cat /proc/self/environ', 'cat /dev/fd/0', 'cat ./proc/x', 'echo a > /dev/fd/1', '7 a', "'a b' c", "'a=b' c", 'é a', 'cp -r ordinary new', 'cp -r tree new', 'cp -r tree/clean new', 'cp -r tree/links new', 'mv tree/clean new', 'mv tree/prot new', 'cp -r {pr}/single {pr}/many sub', 'cp -r missing new', 'mv missing new', 'touch tree/clean/x; cp -r tree/clean new', 'rm safe.txt; cp -r safe.txt new', 'cp b.txt safe.txt; mv safe.txt new', 'cp -r ordinary sub; cp -r ordinary/a.txt new', 'mv ordinary new; mv new/a.txt sub', 'cp -r safe-link new; touch other', 'mv safe-link new; touch new', 'mv . sub', 'mv ../worktree new', 'touch a | mv safe-link x', 'echo a > b | cp -r safe-link x', 'CDPATH= cd -P -- sub && mv ../sub ../new', 'cp -r locked/noread new', 'cp -r locked/noenter new')
SECTIONS = {'lex': LEX, 'glob': GLOBS, 'allow': ALLOW, 'path': PATHS, 'assign': ASSIGN, 'redirect': REDIRECTS, 'file': FILE_OPS, 'sed': SED, 'find': FIND, 'awk': AWK, 'move': MOVES, 'cd': CD, 'wrapper': WRAPPERS, 'program': PROGRAMS, 'mix': MIX, 'shape': SHAPES}
# 許可リストが「すべて」のときも流す節。
WITH_ALL = ('lex', 'path', 'find', 'awk', 'move', 'wrapper', 'program', 'glob', 'shape')


def nested(count, square=True):
    return ('[' * count + ']' * count) if square else ('{"a":' * count + '1' + '}' * count)


# 判定が起動する `git` を探す所。無いと、Mac では `/usr/bin/git`(本物の git を探してから起動する中継ぎのコマンド)を使い、探す時間が判定の上限(3 秒)に入る。
PATH = os.environ.get('PATH', '/usr/bin:/bin')


class Builder:
    def __init__(self, world):
        self.world = world
        self.cases = []
        self.names = {'wt': world.wt, 'pr': world.pr, 'near': world.base / 'worktree-near', 'prnear': world.base / 'plugin-near', 'alias': world.base / 'wt-alias', 'pralias': world.base / 'pr-alias',
                      'outwt': world.outside / 'to-wt', 'long': './' + 'd' * 200 + ('/' + 'd' * 200) * 24}
        self.env = {ENV['worktree']: str(world.wt), ENV['plugin']: str(world.pr), ENV['allow']: json.dumps(SOME), 'HOME': str(world.wt / 'sub'), 'TZ': TZ, 'PATH': PATH}

    def fill(self, text):
        for name, value in self.names.items():
            text = text.replace('{' + name + '}', str(value))
        return text

    def add(self, name, stdin, **env):
        values = {**self.env, **{ENV.get(key, key): value for key, value in env.items()}}
        self.cases.append({'id': f'B-{name}', 'env': {key: value for key, value in values.items() if value is not None}, 'stdin': stdin if isinstance(stdin, bytes) else json.dumps(stdin).encode()})

    def call(self, name, tool, payload, cwd=None, **env):
        self.add(name, {'tool_name': tool, 'tool_input': payload, 'cwd': str(self.world.wt) if cwd is None else cwd}, **env)

    def bash(self, name, command, cwd=None, **env):
        self.call(name, 'Bash', {'command': self.fill(command)}, cwd, **env)


def commands(build):
    wt = build.world.wt
    everything = json.dumps(ALL)
    for section, rows in SECTIONS.items():
        for index, text in enumerate(rows):
            build.bash(f'{section}-{index}', text)
            if section in WITH_ALL:
                build.bash(f'{section}-all-{index}', text, allow=everything)
    for flag in ('-rf', '-R', '-r', '-f'):
        for index, path in enumerate(RECURSIVE):
            build.bash(f'recursive{flag}-{index}', f'rm {flag} {path}')
    for index, name in enumerate(PROTECTED):
        for shape, text in (('read', f'cat {name}'), ('write', f'touch sub/{name}'), ('under', f'touch {name}/x'), ('remove', f'rm -rf {name}'), ('option', f'cat -o{name}')):
            build.bash(f'protected-{shape}-{index}', text)
    # 作業フォルダを変える。保護パスの下では、裸の名前もパスとして読む。
    places = ('sub', '.claude', '.claude/reviews', '.claude/worktrees', '.claude/worktrees/w1', '.git', '.config/git', 'nested/.claude', 'claude-link', 'reviews-link', 'dir-link', 'sub/../sub', 'missing', 'safe.txt', '.vscode')
    texts = ('cat missing', 'cat --x=missing', 'cat -xmissing', 'cat -- -missing', 'cat x -n', 'LANG=missing echo a', 'export LANG=missing', 'touch settings.json', 'touch reviews/x', 'touch grasp.md', 'echo a', 'echo a > x', 'cat < x', 'pwd -P', 'rm -rf x', 'sed p x', 'cat ../safe.txt', 'cat ./', 'missing a',
             'CDPATH= cd -P -- . && echo a', 'CDPATH= cd -P -- .. && echo a || cat x', 'mkdir reviews', 'cp grasp.md reviews/x', "cat ''")
    for place in places:
        for index, text in enumerate(texts):
            build.bash(f'cwd-{place}-{index}', text, str(wt / place))
    for index, cwd in enumerate((str(build.world.outside), str(build.world.pr), '/', '.', 'x', '', str(build.world.base / 'worktree-near'), str(build.world.base / 'wt-alias'), str(build.world.outside / 'to-wt/sub'), str(wt) + '/', str(wt) + '//sub/.', '//' + str(wt)[1:], str(wt / 'out-dir'), str(wt / 'loop'))):
        for shape, text in enumerate(('echo a', 'cat safe.txt', 'cat ./x', 'touch a')):
            build.bash(f'cwd-form-{index}-{shape}', text, cwd)
    build.bash('home-none', 'cat safe.txt', HOME=None)


def tools(build):
    world = build.world
    paths = ['.claude/reviews/x', '.claude/reviews/out.md', '.claude/reviews', '.claude/reviews/', '.claude/reviews/../x', '.claude/reviews/protected-link', '.claude/reviews/plain-link', '.claude/reviews/.git/config', '.claude/grasp.md', '.claude/.understand-project-done', '.claude/settings.json', '.claude/worktrees/x',
             '.claude/worktrees/.git/x', '.git/config', '.npmrc', 'safe.txt', 'sub/x', 'one', 'reviews-link/x', 'claude-link/reviews/x', 'claude-link/settings.json', '../outside/x', '/etc/hosts', '/', '.', '..', '~/x', '~', 'loop', 'null-link', '/dev/null', 'out-dir/x', 'a\0b', '.claude/reviews/日本', '.config/git/x', '.claude/reviews/a b',
             'n' * 300, '.claude/reviews/' + 'n' * 300, '../outside/' + 'x' * 400, '.git/' + 'x' * 400, 'sub/' + 'x' * 400, str(world.wt), str(world.wt / '.claude/grasp.md'), str(world.pr / 'skills/x.md'), str(world.base / 'wt-alias/.claude/grasp.md'), str(world.pr), str(world.pr / 'skills'), str(world.base / 'plugin-near/file'), str(world.pr / 'to-out'), str(world.pr / 'to-safe'),
             str(world.base / 'pr-alias/skills'), 'plugin-link', 'plugin-link/x.md', str(world.pr) + '/', str(world.pr) + '/../plugin/x', str(world.pr / 'missing/x')]
    for tool, key in (('Write', 'file_path'), ('Edit', 'file_path'), ('MultiEdit', 'file_path'), ('NotebookEdit', 'notebook_path'), ('Read', 'file_path'), ('Glob', 'path'), ('Grep', 'path')):
        for index, path in enumerate(paths):
            build.call(f'tool-{tool}-{index}', tool, {key: path})
        for index, value in enumerate((None, '', 0, 1, [], ['x'], {}, True, False, 1.5)):
            build.call(f'tool-{tool}-value-{index}', tool, {key: value})
        build.call(f'tool-{tool}-none', tool, {})
        build.call(f'tool-{tool}-other-key', tool, {'notebook_path' if key != 'notebook_path' else 'file_path': '.claude/grasp.md'})
        build.call(f'tool-{tool}-plugin-cwd', tool, {}, str(world.pr))
        build.call(f'tool-{tool}-relative', tool, {key: 'skills'}, str(world.pr))
    for index, tool in enumerate(('', 'bash', 'BASH', 'Bash ', 'WebFetch', 'Task', 'Agent', 'mcp__a__b', '日本', 'a\nb"c\\', 'x' * 700)):
        build.call(f'tool-unknown-{index}', tool, {'command': 'echo a'})
    for index, value in enumerate((None, 1, ['echo'], {}, True)):
        build.call(f'command-{index}', 'Bash', {'command': value})
    build.call('command-none', 'Bash', {})
    build.call('command-nul', 'Bash', {'command': 'echo a\0b'})
    for index, value in enumerate((True, False, None, 0, 1, 'true', [], {})):
        build.call(f'sandbox-{index}', 'Bash', {'command': 'echo a', 'dangerouslyDisableSandbox': value})
        build.call(f'sandbox-denied-{index}', 'Bash', {'command': 'cat ../x', 'dangerouslyDisableSandbox': value})
        build.call(f'sandbox-write-{index}', 'Write', {'file_path': '.claude/grasp.md', 'dangerouslyDisableSandbox': value})


def inputs(build):
    wt = str(build.world.wt)
    good = json.dumps({'tool_name': 'Bash', 'tool_input': {'command': 'echo a'}, 'cwd': wt})
    raw = {'empty': '', 'space': ' ', 'null': 'null', 'list': '[]', 'text': '"x"', 'number': '1', 'open': '{', 'tail': good + ' x', 'two': good + good, 'around': ' \n\t\r' + good + ' \n', 'feed': '\x0c' + good, 'comma': '{"a":1,}', 'single': "{'a':1}", 'bare': '{a:1}', 'object': '{}', 'wide-space': '\u3000' + good,
           'duplicate': good[:-1] + ', "tool_name": "Read"}', 'duplicate-command': good.replace('"command": "echo a"', '"command": "cat ../x", "command": "echo a"'), 'extra': good[:-1] + ', "x": [1, 2.5, -0, 1e999, NaN, Infinity, -Infinity, true, null, "\\u00e9\\ud83d\\ude00\\n\\/"]}',
           'digits-last': good[:-1] + ', "x": ' + '1' * 4300 + '}', 'digits-over': good[:-1] + ', "x": ' + '1' * 4301 + '}', 'digits-minus-last': good[:-1] + ', "x": -' + '1' * 4300 + '}', 'digits-minus-over': good[:-1] + ', "x": -' + '1' * 4301 + '}', 'digits-float': good[:-1] + ', "x": ' + '1' * 5000 + '.0}', 'zero': good[:-1] + ', "x": 01}',
           'control': good.replace('echo a', 'echo\ta'), 'control-one': good.replace('echo a', 'echo \x01'), 'delete': good.replace('echo a', 'echo \x7f'), 'escape-bad': good.replace('echo a', 'echo \\x'), 'escape-short': good.replace('echo a', 'echo \\u12'), 'escape-tab': good.replace('echo a', 'echo\\ta'), 'unicode': good.replace('echo a', 'echo 日本 é 😀'), 'pair': good.replace('echo a', 'echo \\ud83d\\ude00'),
           'line-separator': good.replace('echo a', 'echo \u2028'), 'name-number': good.replace('"Bash"', '1'), 'name-list': good.replace('"Bash"', '["Bash", {"a": 1.50, "b": 1e3}]'), 'name-null': good.replace('"Bash"', 'null'), 'name-nan': good.replace('"Bash"', '[NaN, -Infinity, 1E400, 12345678901234567890, -0.0, 1e-7, 123456789012345680.0]'), 'name-pair': good.replace('"Bash"', '"\\ud83d\\ude00\\u007f\\u0001"'),
           'cwd-number': good.replace(json.dumps(wt), '1'), 'cwd-object': good.replace(json.dumps(wt), '{"a": {"b": []}, "a": 2}'), 'cwd-true': good.replace(json.dumps(wt), 'true'), 'cwd-null': good.replace(json.dumps(wt), 'null'), 'cwd-nul': good.replace(json.dumps(wt), '"/a\\u0000b"'), 'input-list': good.replace('{"command": "echo a"}', '[]'), 'input-null': good.replace('{"command": "echo a"}', 'null'),
           'nested-fine': good[:-1] + ', "x": ' + nested(300) + '}', 'nested-fine-map': good[:-1] + ', "x": ' + nested(300, False) + '}'}
    for name, text in raw.items():
        build.add(f'json-{name}', text.encode())
    for name, data in (('bom', b'\xef\xbb\xbf' + good.encode()), ('utf16', good.encode('utf-16')), ('latin', good.replace('echo a', 'echo \xe9').encode('latin-1')), ('surrogate-raw', good.encode().replace(b'echo a', b'echo \xed\xa0\x80')), ('cut', good.encode().replace(b'echo a', b'echo \xe3\x81')),
                       ('overlong', good.encode().replace(b'echo a', b'echo \xc0\xaf')), ('nul', good.encode() + b'\0'), ('above', good.encode().replace(b'echo a', b'echo \xf4\x90\x80\x80'))):
        build.add(f'json-{name}', data)
    for key in ('tool_name', 'tool_input', 'cwd'):
        value = json.loads(good)
        del value[key]
        build.add(f'json-without-{key}', value)
    # 応答の前に落ちる入力
    for name, text in (('nested-list', good[:-1] + ', "x": ' + nested(5000) + '}'), ('nested-map', good[:-1] + ', "x": ' + nested(5000, False) + '}')):
        build.add(f'crash-{name}', text.encode())
    build.add('crash-nested-allow', good.encode(), allow='[{"kind":"all","x":' + nested(5000) + '}]')
    for kind, code in (('high', '\\ud800'), ('low', '\\udc80'), ('last', '\\udfff')):
        for verdict, command in (('allow', 'echo a'), ('deny', 'cat ../x')):
            text = good.replace('echo a', command)
            build.add(f'crash-name-{kind}-{verdict}', text.replace('"Bash"', f'"Bash{code}"').encode())
            build.add(f'crash-cwd-{kind}-{verdict}', text.replace(json.dumps(wt), json.dumps(wt)[:-1] + f'/{code}"').encode())
            build.add(f'crash-subject-{kind}-{verdict}', text.replace(command, f'{command} {code}').encode())
            build.add(f'crash-subject-499-{kind}-{verdict}', text.replace(command, command + ' ' + 'x' * (499 - len(command) - 1) + code).encode())
            build.add(f'subject-500-{kind}-{verdict}', text.replace(command, command + ' ' + 'x' * (500 - len(command) - 1) + code).encode())
            build.add(f'subject-path-{kind}-{verdict}', text.replace(command, command + ' ' + 'x' * 500 + f' ./{code}').encode())
        build.add(f'crash-name-list-{kind}', good.replace('"Bash"', f'["{code}"]').encode())
        # cd の前置きの 1 回目の判定が、符号化できない文字で終わる(2 回目はしない)
        for shape, tail in (('second', '; cat ../x'), ('or', ' || echo a'), ('none', '')):
            build.add(f'cd-value-{shape}-{kind}', good.replace('echo a', 'CDPATH= cd -P -- sub && echo ' + 'x' * 500 + f' ./{code}{tail}').encode())
        build.add(f'cd-value-later-{kind}', good.replace('echo a', 'CDPATH= cd -P -- sub && echo ' + 'x' * 500 + f'; cat ./{code}').encode())
        build.add(f'write-{kind}', json.dumps({'tool_name': 'Write', 'tool_input': {'file_path': 'x' * 500}, 'cwd': wt}).replace('x"', f'x/{code}"').encode())


def environments(build):
    wt, pr = str(build.world.wt), str(build.world.pr)
    good = {'tool_name': 'Bash', 'tool_input': {'command': 'echo a'}, 'cwd': wt}
    for key in ('worktree', 'plugin', 'allow'):
        for shape, value in (('none', None), ('empty', '')):
            build.add(f'env-{key}-{shape}', good, **{key: value})
            build.add(f'env-{key}-{shape}-bad-input', b'{', **{key: value})
    roots = {'slash': wt + '/', 'dot': wt + '/.', 'double': wt + '//', 'alias': str(build.world.base / 'wt-alias'), 'missing': wt + '/missing', 'file': wt + '/safe.txt', 'root': '/', 'relative': 'x', 'relative-up': '../worktree', 'bytes': wt.encode() + b'/\xff', 'sub': wt + '/sub', 'near': wt[:-1], 'loop': wt + '/loop'}
    for name, value in roots.items():
        for shape, text in enumerate(('echo a', 'cat safe.txt', 'cat ./safe.txt', 'touch .claude/reviews/x', 'rm -rf .')):
            build.bash(f'env-worktree-{name}-{shape}', text, worktree=value)
    for name, value in {'slash': pr + '/', 'alias': str(build.world.base / 'pr-alias'), 'root': '/', 'same': wt, 'inside': wt + '/sub', 'outside': str(build.world.outside), 'relative': '../plugin', 'bytes': b'/\xff'}.items():
        for shape, text in enumerate(('cat {pr}/skills/x.md', 'cat ../outside/file', 'cat .git/config', 'touch {pr}/x')):
            build.bash(f'env-plugin-{name}-{shape}', text, plugin=value)
        build.call(f'env-plugin-{name}-read', 'Read', {'file_path': pr + '/skills/x.md'}, plugin=value)
    lists = {'none': '[]', 'null': 'null', 'object': '{}', 'text': '"all"', 'bad': '[', 'items': '[1]', 'mixed': '[{"kind":"all"},1]', 'inner-list': '[["all"]]', 'empty-rule': '[{}]', 'all': '[{"kind":"all"}]', 'all-words': '[{"kind":"all","words":1}]', 'unknown': '[{"kind":"any","words":[]}]', 'unknown-number': '[{"kind":"any","words":1}]', 'kind-list': '[{"kind":["all"],"words":["echo"]}]',
             'kind-null': '[{"kind":null}]', 'kind-case': '[{"kind":"All"}]', 'prefix-bare': '[{"kind":"prefix"}]', 'exact-bare': '[{"kind":"exact"}]', 'duplicate': '[{"kind":"any","kind":"all"}]', 'space': ' [{"kind":"all"}] ', 'bom': '\ufeff[{"kind":"all"}]', 'digits': '[{"kind":"all","x":' + '1' * 4301 + '}]', 'digits-last': '[{"kind":"all","x":' + '1' * 4300 + '}]', 'nan': '[{"kind":"all","x":NaN}]',
             'prefix-long': json.dumps([rule('prefix', 'echo', 'a', 'b')]), 'prefix-equal': json.dumps([rule('prefix', 'echo', 'a')]), 'exact-equal': json.dumps([rule('exact', 'echo', 'a')]), 'exact-short': json.dumps([rule('exact', 'echo')]), 'exact-long': json.dumps([rule('exact', 'echo', 'a', 'b')]), 'number-word': '[{"kind":"prefix","words":["echo",1]}]', 'nested-word': '[{"kind":"prefix","words":[["echo"]]}]', 'extra': '[{"kind":"prefix","words":["echo"],"x":1}]'}
    values = {'zero': '0', 'zero-float': '0.0', 'minus-zero': '-0.0', 'false': 'false', 'null': 'null', 'empty-text': '""', 'empty-map': '{}', 'empty-list': '[]', 'one': '1', 'minus': '-1', 'float': '1.5', 'nan': 'NaN', 'infinity': 'Infinity', 'true': 'true', 'text': '"echo"', 'letter': '"e"', 'map': '{"echo":1}', 'big': '1' * 400}
    for name, value in values.items():
        for kind in ('prefix', 'exact', 'all', 'any'):
            crash = 'crash-' if kind == 'prefix' and name in ('one', 'minus', 'float', 'nan', 'infinity', 'true', 'big') else ''
            lists[f'{crash}words-{kind}-{name}'] = '[{"kind":"%s","words":%s}]' % (kind, value)
    fall, hit, miss = '{"kind":"prefix","words":1}', '{"kind":"prefix","words":["echo"]}', '{"kind":"prefix","words":["ls"]}'
    lists |= {'order-hit-first': f'[{hit},{fall}]', 'crash-order-fall-first': f'[{fall},{hit}]', 'crash-order-miss-first': f'[{miss},{fall},{hit}]', 'crash-order-fall-all': f'[{fall},{{"kind":"all"}}]', 'order-all-first': f'[{{"kind":"all"}},{fall}]', 'order-exact-number': '[{"kind":"exact","words":1},' + hit + ']'}
    for name, value in lists.items():
        build.add(('crash-' if name.startswith('crash-') else '') + f'allow-list-{name.removeprefix("crash-")}', good, allow=value)
    fallen = f'[{fall}]'
    build.bash('allow-sed-missing', 'sed p safe.txt', allow=json.dumps([rule('prefix', 'echo')]))
    build.bash('allow-fall-denied-before', 'cat ../x', allow=fallen)
    build.bash('allow-fall-file-op', 'touch a', allow=fallen)
    build.bash('allow-fall-cd-form', 'CDPATH= cd -P -- sub && pwd -P', allow=fallen)
    build.bash('crash-allow-fall-sed', 'sed p safe.txt', allow=fallen)
    build.bash('crash-allow-fall-after-write', 'touch .git/x; echo a', allow=fallen)
    build.bash('crash-allow-fall-cd', 'CDPATH= cd -P -- sub && echo a; cat ../../x', allow=fallen)
    # 設定とスクリプトの比較の 4 つの変数
    guard, state = str(build.world.base / 'held/guard.py'), str(build.world.base / 'held/state.json')
    held = {'guard': guard, 'state': state, 'guard_sha': 'a' * 64, 'state_sha': 'b' * 64}
    texts = (f'python3 -B {guard} verify', f'echo {guard}', f'sha256sum -- {guard}', f'cat {state}', 'echo a', f'echo {guard}x', f'python3 -c x {guard} > ../x', f'touch {guard}', f'sed p {guard}', f'find . {guard}', f'find . -delete {guard}', f'LANG=C echo {guard}', f'command -v {guard}', f'export LANG={guard}', f"echo '{guard}'", f'echo --x={guard}')
    for index, text in enumerate(texts):
        for allow in (SOME, ALL):
            suffix = 'all' if allow is ALL else 'some'
            build.bash(f'held-{suffix}-{index}', text, allow=json.dumps(allow), **held)
            for name in held:
                build.bash(f'held-{suffix}-{index}-without-{name}', text, allow=json.dumps(allow), **{**held, name: None if index % 2 else ''})
    build.bash('held-inside', 'echo safe.txt', guard='safe.txt', state=state, guard_sha='x', state_sha='y')
    build.bash('held-name', 'cat x', guard='cat', state=state, guard_sha='x', state_sha='y')
    build.bash('held-name-missing', 'cat x', guard='cat', state=state, guard_sha='x', state_sha=None)
    # リンクの連なり
    for name, text in (('path', 'cat ./chain/l{n}'), ('write', 'touch chain/l{n}'), ('parent', 'cat chain/d{n}/x.txt'), ('cd', 'CDPATH= cd -P -- chain/d{n} && echo a')):
        build.bash(f'chain-short-{name}', text.replace('{n}', '100'))
        build.bash(f'chain-long-{name}', text.replace('{n}', '3000'))
    build.bash('chain-remove', 'rm chain/l100')
    build.bash('chain-long-remove', 'rm chain/l3000')
    build.bash('crash-chain-worktree', 'echo a', worktree=wt + '/chain/w3000')
    build.bash('crash-chain-cwd', 'echo a', wt + '/chain/w3000')


def cases(world):
    build = Builder(world)
    commands(build)
    tools(build)
    inputs(build)
    environments(build)
    names = [case['id'] for case in build.cases]
    if len(set(names)) != len(names):
        raise SystemExit(f'場面の名前が重なる: {[name for name in names if names.count(name) > 1][:5]}')
    return build.cases
