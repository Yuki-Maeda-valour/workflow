"""R4M-2(#606)の場面: `merge` の前提(群 L)・本体(群 M)・中断(群 N)。

原本は `guard_repos.merging` が作る。origin は手元の裸のリポジトリで、URL の問いにだけ中継が答える。
"""
import json
import os
import subprocess
import sys

from guard_harness import EXCLUDE, LEGACY, PERSON, URL, Stop, Step, act, point, tool_path
from guard_repos import BASE, CONFLICT, NEAR, SECRET_TEXT, THEIRS, WORK, crossed, edited, forked, merging, text

# origin の確かめと関係の無い件では、自分の子を、同じ答えの代わりに替えて速くする。`full=True` と、包みを通さない起動(`raw=True`)は、本物の子を通す。
CLEAR = 'exit 0\n'
QUICK = {'stub': CLEAR, 'secret_stub': "printf '.env\\0.env.*\\0.dev.vars\\0'\n"}


def runner(name, quick):
    def make(*more, args=None, full=False, **kw):
        def build(w):
            return getattr(w, name.replace('-', '_'))(*(value(w) if callable(value) else value for value in more), **(args(w) if args else {}))
        return Step(build, command=name, **{**({} if full or kw.get('raw') else quick), **kw})
    return make


merge = runner('merge', QUICK)
MERGE, ABORT, COMMIT = ' merge -s ort --no-ff ', ' merge --abort', ' commit --no-edit '
SLOW = {'NET_TIMEOUT': 5}


def index_info(*rows):
    """中継の `index` の動作に渡す中身を `index.info` に書く準備。1 行は (権限か None〈消す〉, 中身, 段, 名前)。"""
    def setup(w):
        lines = []
        for mode, data, step, name in rows:
            oid = '0' * 40 if mode is None else w.git('hash-object', '-w', '--stdin', input=data).decode().strip()
            lines.append(f'{mode or 0} {oid} {step}\t{name}\n')
        w.write('index.info', ''.join(lines))
    return setup


def adder(add, group, template):
    def one(name, step=None, setup=None, **kw):
        add(f'{group}-{name}', group, *(step if isinstance(step, list) else [step or merge()]), setup=setup, **{'template': template, **kw})
    return one


def prepared(commits, **kw):
    return lambda w: merging(w, commits, **kw) and None


def config(*args):
    return lambda w: w.git('config', *args) and None


def wrote(name, content):
    return lambda w: w.write(name, content) and None


def together(*functions):
    def setup(w):
        for function in functions:
            function(w)
    return setup


def digest(w):
    """作業のリポジトリの、固定設定ダイジェスト(旧版の部品に聞く)。"""
    return subprocess.run([sys.executable, '-B', str(LEGACY.with_name('git-config-digest.py')), '--dir', str(w.repo)], env={'PATH': tool_path(), 'HOME': str(w.home), 'GIT_CONFIG_NOSYSTEM': '1'}, check=True, stdout=subprocess.PIPE, text=True).stdout.strip()


def swap_head(w):
    w.git('update-ref', 'refs/heads/other', 'HEAD')
    w.git('symbolic-ref', 'HEAD', 'refs/heads/other')


# ---------------------------------------------------------------- 群 L(merge の前提)

SSH = {'hostname': 'github.com', 'port': '22', 'stricthostkeychecking': 'ask', 'userknownhostsfile': '/x/known', 'globalknownhostsfile': '/x/all', 'nohostauthenticationforlocalhost': 'no'}


def ssh_answer(**changes):
    return ''.join(f'{key} {value}\n' for key, value in {**SSH, **changes}.items() if value is not None)


def answered(value):
    """origin の確かめの子が、この JSON を出す代わり。"""
    data = value if isinstance(value, bytes) else json.dumps(value).encode()
    return "printf '" + ''.join('\\%03o' % byte for byte in data) + "'\n"


GOOD = {'origin': True, 'same': True, 'vcs': False, 'repo': 'github.com/o/r'}


def group_l(add):
    e = adder(add, 'L', 'merge')
    oids = {'short': 'a' * 39, 'upper': 'A' * 40, 'empty': '', 'newline': 'a' * 40 + '\n', 'long': 'a' * 41, 'missing': 'f' * 40, 'sha256-form': 'a' * 64, 'name': 'HEAD', 'not-utf8': '\udcff' * 40, 'wide': '１' * 40}
    for name, value in oids.items():
        e(f'oid-{name}', merge(args=lambda w, v=value: {'d': v}))
    names = {'empty': '', 'dash': '-x', 'dots': 'a..b', 'lock': 'x.lock', 'full': 'refs/heads/task/x', 'head': 'HEAD', 'space': 'a b', 'at': 'a@{1}', 'slash': 'a/', 'front-slash': '/a', 'dot': 'a.', 'star': 'a*',
             'tilde': 'a~1', 'colon': 'a:b', 'backslash': 'a\\b', 'delete': 'a\x7f', 'tab': 'a\tb', 'bracket': 'a[b', 'question': 'a?', 'caret': 'a^', 'wide-space': 'a\u3000b', 'missing': 'nowhere', 'japanese': '日本'}
    for name, value in names.items():
        e(f'branch-{name}', merge(args=lambda w, v=value: {'branch': v}))
        e(f'base-{name}', merge(args=lambda w, v=value: {'base': v}))
    # UTF-8 でない名前: 今のブランチの照らしは予期しない失敗になり、取り込み先の名前は進む。
    e('branch-not-utf8', merge(args=lambda w: {'branch': 'task\udcff'}))
    e('branch-japanese-current', merge(args=lambda w: {'branch': '日本/枝'}), lambda w: (w.git('update-ref', 'refs/heads/日本/枝', 'HEAD'), w.git('symbolic-ref', 'HEAD', 'refs/heads/日本/枝')) and None)
    shape = forked(WORK, THEIRS)
    e('base-japanese-exists', merge(args=lambda w: {'base': '主/枝'}, full=True), prepared(shape, base='主/枝'))
    e('base-not-utf8-exists', merge(args=lambda w: {'base': 'ma\udcffin'}), prepared(shape, base='ma\udcffin', known=None), odd_names=True)
    e('base-not-utf8-missing', merge(args=lambda w: {'base': 'ma\udcffin'}))
    repos = {'two-parts': 'o/r', 'end-slash': 'github.com/o/r/', 'newline': 'github.com/o/r\n', 'upper-host': 'GitHub.com/o/r', 'upper-owner': 'github.com/O/r', 'git-suffix': 'github.com/o/r.git', 'space': 'github.com/o/r x', 'empty': '',
             'four-parts': 'github.com/o/r/x', 'port': 'github.com:22/o/r', 'japanese': 'github.com/日/r', 'not-utf8': 'github.com/o/\udcff', 'other': 'github.com/o/other', 'other-host': 'example.com/o/r', 'dots': 'github.com/../r'}
    for name, value in repos.items():
        e(f'repo-{name}', merge(args=lambda w, v=value: {'repo': v}))
    for name, values in {'empty': [''], 'newline': ['a\nb'], 'second-empty': [EXCLUDE, ''], 'invalid': ['('], 'not-utf8': [EXCLUDE, 'x\udcff'], 'two': [EXCLUDE, r'\.pem$'], 'everything': ['.*'], 'nothing': ['zzz$']}.items():
        e(f'ere-{name}', merge(args=lambda w, v=values: {'exclude': v}))
    # 確かめの順: 番号の小さい確かめから順に直し、残りは全部壊しておく。
    broken = [('d', 'HEAD'), ('branch', 'a..b'), ('base', 'a..b'), ('exclude', ['']), ('repo', 'x')]
    ruins = [('precheck', lambda w: w.git('update-index', '--skip-worktree', 'a.txt')), ('branch', swap_head), ('driver', config('merge.default', 'x')), ('merge-head', lambda w: w.write('repo/.git/MERGE_HEAD', w.oid('base') + '\n')),
             ('tracked', wrote('repo/version.txt', 'changed\n')), ('content', together(config('core.autocrlf', 'true'), wrote('repo/a.txt', 'a\r\n')))]
    for number in range(len(broken) + len(ruins) + 1):
        values, left = dict(broken[number:]), ruins[max(0, number - len(broken)):]
        name = ([key for key, _ in broken] + ['now-' + key for key, _ in ruins] + ['now-origin'])[number]
        e(f'order-{number:02d}-{name}', merge(args=lambda w, v=values: v, full=True, urls=(('https://github.com/o/other.git',),) * 2), together(*(change for _, change in left)))
    # 今のブランチと番号。
    e('head-other-branch', setup=lambda w: swap_head(w))
    e('head-detached', setup=lambda w: w.write('repo/.git/HEAD', w.oid('work') + '\n') and None)
    e('head-detached-no-branch', setup=lambda w: (w.write('repo/.git/HEAD', w.oid('work') + '\n'), w.git('update-ref', '-d', 'refs/heads/task/x')) and None)
    e('head-moved', setup=lambda w: w.git('reset', '-q', '--hard', w.oid('base')) and None)
    e('head-unborn', setup=lambda w: w.git('update-ref', '-d', 'refs/heads/task/x') and None)
    e('reviewed-is-older', merge(args=lambda w: {'d': w.oid('base')}))
    e('reviewed-sha256-form', merge(args=lambda w: {'d': '0' * 64}))
    # merge の driver の設定。
    settings = {'default': ['merge.default', 'x'], 'default-empty': ['merge.default', ''], 'driver': ['merge.x.driver', 'true %A'], 'driver-upper': ['Merge.X.DRIVER', 'true'], 'driver-plain': ['merge.driver', 'x'], 'driver-dots': ['merge.a.b.c.driver', 'x'],
                'driver-spaces': ['merge.a b.driver', 'x'], 'driver-japanese': ['merge.日本.driver', 'x'], 'driver-empty': ['merge.x.driver', ''], 'name': ['merge.x.name', 'x'], 'recursive': ['merge.x.recursive', 'text'], 'tool': ['merge.tool', 'x'],
                'like-driver': ['merge.x.drivers', 'x'], 'value-looks': ['merge.x.name', 'merge.default'], 'value-newline': ['merge.x.name', 'a\nmerge.default x'], 'value-newline-driver': ['merge.x.name', 'a\nmerge.y.driver x'], 'value-newline-other': ['merge.x.name', 'a\nb'],
                'value-not-utf8': ['merge.x.name', '\udcff'], 'mergetool': ['mergetool.x.cmd', 'x'], 'log': ['merge.log', 'true'], 'renames': ['merge.renames', 'false']}
    for name, values in settings.items():
        e(f'config-{name}', setup=config(*values))
    e('config-global-driver', setup=config('--global', 'merge.x.driver', 'x'))
    e('config-key-only', setup=lambda w: w.write('repo/.git/config', (w.repo / '.git/config').read_text() + '[merge "x"]\n\tdriver\n') and None)
    for code in (1, 2, 128):
        e(f'config-fails-{code}', merge(stops=(Stop(' config ', 'before', 'exit', code, False, status=None),)))
    e('config-answers-with-3', merge(stops=(Stop(' config ', 'after', 'exit', 3, False),)), config('merge.x.name', 'x'))
    # fetch の前に見る設定: 接続の補助がリポジトリの中にあれば、確認値(--config-digest)が要る。
    helpers = {'credential': ['credential.helper', 'x'], 'credential-url': ['credential.https://github.com.helper', 'x'], 'credential-empty': ['credential.helper', ''], 'credential-upper': ['Credential.HELPER', 'x'], 'credential-other': ['credential.username', 'x'],
               'askpass': ['core.askPass', 'x'], 'gitproxy': ['core.gitProxy', 'x'], 'like-askpass': ['core.askPasses', 'x'], 'value-looks': ['x.y', 'a\ncore.askpass=x']}
    for name, values in helpers.items():
        e(f'fetch-setting-{name}', setup=config(*values))
    e('fetch-setting-global', setup=config('--global', 'credential.helper', 'x'))
    e('fetch-setting-worktree', setup=together(config('extensions.worktreeConfig', 'true'), config('--worktree', 'credential.helper', 'x')))
    e('fetch-setting-included', setup=together(wrote('more', '[credential]\n\thelper = x\n'), lambda w: w.git('config', 'include.path', str(w.root / 'more')) and None))
    digests = {'bad-form': 'c', 'empty': '', 'upper': 'sha256:' + 'A' * 64, 'short': 'sha256:' + 'a' * 63, 'newline': 'sha256:' + 'a' * 64 + '\n', 'other': 'sha256:' + 'a' * 64}
    for name, value in digests.items():
        e(f'digest-{name}', merge('--config-digest', value))
    e('digest-same', merge('--config-digest', digest))
    e('digest-same-with-helper', merge('--config-digest', digest), config('credential.helper', 'x'))
    e('digest-other-with-helper', merge('--config-digest', digests['other']), config('credential.helper', 'x'))
    # git に渡す組が作れない環境と、渡された組の続きの番号。
    given = {'word': {'GIT_CONFIG_COUNT': 'x'}, 'minus': {'GIT_CONFIG_COUNT': '-1'}, 'empty': {'GIT_CONFIG_COUNT': ''}, 'zero': {'GIT_CONFIG_COUNT': '0'}, 'no-key': {'GIT_CONFIG_COUNT': '1'},
             'one': {'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'r4m.x', 'GIT_CONFIG_VALUE_0': 'y'}, 'hook': {'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'hook.r4m.command', 'GIT_CONFIG_VALUE_0': 'true'}}
    for name, values in given.items():
        e(f'git-env-{name}', merge(env=values))
    e('git-env-no-tmpdir', merge(env=lambda w: {'TMPDIR': str(w.root / 'missing')}))
    # 流している間に設定が変わる(無効にする名前が増える)。
    late = 'hook.r4m.command=true'
    e('late-setting-fetch', merge(stops=(Stop(' fetch ', 'after', 'config', late, False),)))
    e('late-setting-merge', merge(stops=(Stop(MERGE, 'after', 'config', late, True),)))
    e('late-setting-merge-calls', merge(full=True, stops=(Stop(MERGE, 'after', 'config', late, True),)))
    # 設定が読めなくなるのは、merge の前の最後の git(4 回目の ls-tree)の後。
    e('git-env-fails-before-merge', merge(at=lambda w: [point('run', 'after', 4, act('write', w.repo / '.git/config', data='[\n'), subject='ls-tree')]))
    # 取り消しの組を作れなければ、取り消しを打たずに途中のまま止まる。
    # 7 回目の rev-parse は、取り消しの前に途中かどうかを見る git。
    e('git-env-fails-before-abort', merge(full=True, stops=(Stop(MERGE, 'after', 'config', late, True),), at=lambda w: [point('run', 'after', 7, act('write', w.repo / '.git/config', data='[\n'), subject='rev-parse')]))
    e('late-setting-commit', merge(stops=(Stop(COMMIT, 'after', 'config', late, False, 'new'),)))
    e('late-setting-other', merge(stops=(Stop(' fetch ', 'after', 'config', 'r4m.x=y', False),)))
    # 途中の merge と、追跡の変更。
    e('merge-in-progress', merge(), lambda w: (w.git('remote', 'set-url', 'origin', str(w.root / 'origin.git')), w.write('repo/.git/MERGE_HEAD', w.oid('base') + '\n')) and None)
    e('merge-head-garbage', merge(), wrote('repo/.git/MERGE_HEAD', 'garbage\n'))
    e('merge-head-empty', merge(), wrote('repo/.git/MERGE_HEAD', ''))
    e('stopped-again', merge(), template='stopped')
    e('merge-head-is-a-branch', merge(), lambda w: w.git('update-ref', 'refs/heads/MERGE_HEAD', 'HEAD') and None)
    changes = {'modified': wrote('repo/version.txt', 'x\n'), 'staged': together(wrote('repo/version.txt', 'x\n'), lambda w: w.git('add', 'version.txt')), 'removed': lambda w: (w.repo / 'version.txt').unlink(), 'mode': lambda w: (w.repo / 'a.txt').chmod(0o755),
               'staged-removal': lambda w: w.git('rm', '-q', '--cached', 'version.txt'), 'new-staged': together(wrote('repo/new', 'x'), lambda w: w.git('add', 'new')), 'intent-to-add': together(wrote('repo/new', 'x'), lambda w: w.git('add', '-N', 'new')),
               'link-retargeted': lambda w: ((w.repo / 'link').unlink(), os.symlink('f.txt', w.repo / 'link')), 'secret-changed': wrote('repo/.env.local', 'x\n'), 'untracked': wrote('repo/mine', 'x'), 'only-touched': lambda w: os.utime(w.repo / 'a.txt', (5, 5))}
    for name, change in changes.items():
        e(f'tracked-{name}', setup=lambda w, c=change: c(w) and None)
    # 改行の変換などで、git が「変わっていない」と答える中身の違い。
    e('content-crlf', setup=together(config('core.autocrlf', 'true'), wrote('repo/a.txt', 'a\r\n')))
    e('content-crlf-attribute', setup=prepared(forked({**WORK, '.gitattributes': 'a.txt text eol=crlf\n'}, THEIRS)))
    e('content-ident', setup=prepared(forked({**WORK, '.gitattributes': 'id.txt ident\n', 'id.txt': '$Id$\n'}, THEIRS)))
    e('content-encoding', setup=prepared(forked({**WORK, '.gitattributes': 'id.txt working-tree-encoding=UTF-16\n', 'id.txt': 'x\n'}, THEIRS)))
    e('content-filemode-off', setup=together(config('core.fileMode', 'false'), lambda w: (w.repo / 'a.txt').chmod(0o755)))
    e('content-secret-is-not-read', merge(unopened=('.env.local',)), together(config('core.autocrlf', 'true'), wrote('repo/.env.local', SECRET_TEXT.replace('\n', '\r\n'))), hidden=lambda w: [SECRET_TEXT.strip().encode()])
    # origin の確かめ。
    one = lambda url: ((url,), (url,))
    urls = {'other-repo': one('https://github.com/o/other.git'), 'other-host': one('https://example.com/o/r'), 'no-suffix': one('https://github.com/o/r'), 'end-slash': one('https://github.com/o/r/'), 'user': one('https://u:p@github.com/o/r.git'),
            'upper': one('https://GitHub.com/O/R.git'), 'push-other': (('https://github.com/o/r.git',), ('https://github.com/o/other.git',)), 'push-case': (('https://github.com/o/r.git',), ('https://github.com/O/r',)), 'two-fetch': ((URL, URL), (URL,)),
            'two-push': ((URL,), (URL, URL)), 'none': ((), ()), 'http': one('http://github.com/o/r.git'), 'local': one('/x/o/r'), 'port': one('https://github.com:443/o/r'), 'ssh-other-user': one('ssh://me@github.com/o/r'), 'ssh-no-user': one('ssh://github.com/o/r'),
            'scp-other-host': one('git@example.com:o/r.git'), 'ssh-port': one('ssh://git@github.com:22/o/r')}
    for name, value in urls.items():
        e(f'origin-{name}', merge(urls=value), hidden=lambda w: [b'u:p@'])
    for form, url in {'ssh': 'ssh://git@github.com/o/r.git', 'scp': 'git@github.com:o/r.git'}.items():
        e(f'origin-{form}-accepted', merge(urls=one(url), ssh=(0, ssh_answer())))
        e(f'origin-{form}-fetch-only', merge(urls=((url,), (URL,))))
        for name, answer in {'fails': (255, ''), 'fails-with-answer': (1, ssh_answer()), 'empty': (0, ''), 'other-host': (0, ssh_answer(hostname='example.com')), 'other-port': (0, ssh_answer(port='2222')), 'no-check': (0, ssh_answer(stricthostkeychecking='no')),
                             'alias': (0, ssh_answer(hostkeyalias='x')), 'twice': (0, ssh_answer() + 'port 22\n'), 'not-utf8': (0, ssh_answer() + 'x \udcff\n')}.items():
            e(f'origin-{form}-answer-{name}', merge(urls=one(url), ssh=answer))
        e(f'origin-{form}-overridden', merge(urls=one(url), ssh=(0, ssh_answer()), env={'GIT_SSH': '/x/ssh'}))
    e('origin-vcs', setup=config('remote.origin.vcs', 'x'))
    e('origin-tls-off', setup=config('http.sslVerify', 'false'))
    e('origin-tls-variable', merge(env={'GIT_SSL_NO_VERIFY': ''}))
    e('origin-no-remote', setup=lambda w: w.git('remote', 'remove', 'origin') and None)
    values = {'fails': 'exit 1\n', 'fails-with-answer': answered(GOOD) + 'exit 2\n', 'killed': 'kill -KILL $$\n', 'nothing': CLEAR, 'not-json': answered(b'no'), 'cut': answered(b'{"origin": true'), 'two': answered(b'{} {}'), 'not-utf8': answered(b'\xff'), 'bom': answered(b'\xef\xbb\xbf{}'),
              'utf16': answered(json.dumps(GOOD).encode('utf-16')), 'utf32': answered(json.dumps(GOOD).encode('utf-32-le')), 'list': answered([GOOD]), 'null': answered(None), 'text': answered('x'), 'number': answered(1), 'empty': answered({}), 'deep': answered(b'[' * 2000 + b']' * 2000),
              'big-number': answered(b'{"a": ' + b'9' * 4301 + b'}'), 'accepted': answered(GOOD), 'accepted-more': answered({**GOOD, 'x': [1]}), 'spaces': answered(b' \n' + json.dumps(GOOD).encode() + b'\n\n'), 'later-wins': answered(b'{"same": false, ' + json.dumps(GOOD).encode()[1:]),
              'later-loses': answered(json.dumps(GOOD).encode()[:-1] + b', "same": false}'), 'escaped-repo': answered(json.dumps(GOOD).encode().replace(b'/o/r', b'\\u002fo/r'))}
    for name, script in values.items():
        e(f'origin-stub-{name}', merge(origin_stub=script, traceback='origin_checked' if name == 'deep' else None))
    fields = {'origin': (False, 1, 'true', None), 'same': (False, 1, 'true', None), 'vcs': (True, 0, None, ''), 'repo': ('github.com/o/R', None, ['github.com/o/r'], 'github.com/o/r\n')}
    for field, options in fields.items():
        for number, value in enumerate(options):
            e(f'origin-{field}-{number}', merge(origin_stub=answered({**GOOD, field: value})))
        e(f'origin-{field}-missing', merge(origin_stub=answered({key: value for key, value in GOOD.items() if key != field})))
    for number, value in enumerate((b'1.0', b'1e0', b'NaN', b'-0', b'Infinity')):
        e(f'origin-same-number-{number}', merge(origin_stub=answered(json.dumps({**GOOD, 'same': 'here'}).encode().replace(b'"here"', value))))
    e('origin-cannot-start', merge(at=[point('run', 'before', 1, act('errno', name='ENOENT'), subject='origin-repo.py')]))
    e('origin-timeout', merge(origin_stub='exec sleep 20\n', contract={'TOOL_TIMEOUT': 1}, timeout=30))
    e('origin-child', merge(origin_stub="{ for a in \"$@\"; do printf '[%s]' \"$a\"; done; echo; env | sort | grep ^GIT; pwd; cat; } > \"$REPORT/child-origin\"\n" + answered(GOOD), env=lambda w: {'REPORT': str(w.root), 'GIT_NO_LAZY_FETCH': '0', 'GIT_TERMINAL_PROMPT': '1'}, stdin=b'kept\n'))
    # fetch。
    for code in (1, 128):
        e(f'fetch-fails-{code}', merge(stops=(Stop(' fetch ', 'before', 'exit', code, False, status=None),)))
    e('fetch-fails-after', merge(stops=(Stop(' fetch ', 'after', 'exit', 1, False),)))
    e('fetch-timeout', merge(contract={'NET_TIMEOUT': 4}, stops=(Stop(' fetch ', 'after', 'sleep', 30, False),), timeout=30))
    e('fetch-cannot-start', merge(at=[point('run', 'before', 1, act('errno', name='EACCES'), subject='fetch')]))
    e('fetch-origin-gone', setup=lambda w: (w.root / 'origin.git').rename(w.root / 'moved.git') and None)
    e('fetch-first-time', merge(full=True), prepared(shape, known=None))
    e('fetch-already-there', setup=lambda w: w.git('fetch', '-q', '--no-write-fetch-head', 'origin', 'main:refs/remotes/origin/main') and None)
    e('fetch-rewound', setup=prepared([('old', None, [], edited(BASE, {})), ('ahead', None, ['old'], edited(BASE, {'ahead': 'x\n'})), ('work', None, ['ahead'], edited(BASE, {'ahead': 'x\n', 'w': 'w\n'})), ('theirs', None, ['old'], edited(BASE, THEIRS))], known='ahead'))
    e('fetch-tags-stay', setup=lambda w: w.git('update-ref', 'refs/tags/v1', w.oid('theirs'), cwd=w.root / 'origin.git') and None)
    e('fetch-prune-config', setup=config('fetch.prune', 'true'))
    e('fetch-locked-reference', setup=wrote('repo/.git/refs/remotes/origin/main.lock', ''))
    e('fetch-result-missing', merge(at=lambda w: [point('run', 'after', 1, act('remove', w.repo / '.git/refs/remotes/origin/main'), subject='fetch')]))
    # 結果の欄が増える時点の、前と後。
    e('state-1-before', merge(args=lambda w: {'repo': 'x'}))
    e('state-1-after', merge(stub='exit 3\n'))
    e('state-2-before', merge(stops=(Stop('refs/remotes/origin/main^{commit}', 'before', 'exit', 1, False, status=None),)))
    e('state-2-after', merge(secret_stub='exit 20\n'))
    grown = "case \" $* \" in *' --ref '*) printf '.env\\0*.pem\\0*.key\\0';; *) printf '.env\\0';; esac\n"
    e('state-3-before', merge(secret_stub=grown, tool_stub="case \"$*\" in *key*) exit 1;; esac\necho 'x$'\n"))
    e('state-3-after', merge(secret_stub=grown, tool_stub="echo 'x$'\n", stops=(Stop(' merge-base ', 'before', 'exit', 2, False, status=None),)))
    e('state-globs-second-fails', merge(secret_stub="case \" $* \" in *' --ref '*) exit 20;; esac\nprintf '.env\\0'\n"))
    e('state-globs-order', merge(secret_stub="case \" $* \" in *' --ref '*) printf 'b\\0a\\0c\\0b\\0';; *) printf 'c\\0z\\0';; esac\n", tool_stub="printf '^zz-%s$\\n' \"$3\"\n"))


# ---------------------------------------------------------------- 群 M(merge の本体)

def group_m(add):
    e = adder(add, 'M', 'merge')
    e('merged', merge(full=True))
    e('merged-raw', merge(full=True, raw=True))
    e('merged-sha256', merge(full=True), template='merge-sha256')
    e('conflict', merge(full=True), template='conflict')
    e('conflict-raw', merge(full=True, raw=True), template='conflict')
    e('diff-changed', merge(full=True), template='near')
    e('multiple-merge-bases', merge(full=True), template='crossed')
    start = edited(BASE, {})
    # 祖先の関係。
    e('up-to-date-same', setup=prepared([('base', None, [], start), ('theirs', None, ['base'], edited(start, WORK)), ('work', None, ['theirs'], edited(start, WORK))], known='theirs'))
    e('up-to-date-fetches', setup=prepared([('base', None, [], start), ('theirs', None, ['base'], edited(start, THEIRS)), ('work', None, ['base', 'theirs'], edited(edited(start, THEIRS), {'w': 'w\n'}))], known='base'))
    e('up-to-date-work-is-theirs', merge(args=lambda w: {'d': w.oid('theirs')}), together(prepared([('base', None, [], start), ('theirs', None, ['base'], edited(start, THEIRS)), ('work', None, ['theirs'], edited(start, THEIRS))]), lambda w: w.git('reset', '-q', '--hard', w.oid('theirs'))))
    e('contained', setup=prepared([('base', None, [], start), ('work', None, ['base'], edited(start, WORK)), ('theirs', None, ['work'], edited(edited(start, WORK), {'t': 't\n'}))]))
    e('no-common-ancestor', setup=prepared([('base', None, [], start), ('work', None, ['base'], edited(start, WORK)), ('theirs', None, [], edited(start, THEIRS))]))
    for number, words in ((1, 'first'), (2, 'second'), (3, 'third')):
        for code in (1, 2, 128):
            e(f'merge-base-{words}-{code}', merge(stops=(Stop(' merge-base ', 'before', 'exit', code, False, status=None, n=number),)))
    e('merge-base-answers-with-1', merge(stops=(Stop(' merge-base ', 'after', 'exit', 1, False, n=3),)))
    # 機密のパス。
    hidden = lambda w: [SECRET_TEXT.strip().encode()]
    ini = 'secret_paths:\n  - "*.ini"\n'

    def secret(name, work, theirs, base=None, step=None, more=None):
        shape = prepared(forked(work, theirs, base))
        e(f'secret-{name}', step or merge(unopened=('.env.local',)), together(shape, more) if more else shape, hidden=hidden)
    secret('both-changed', {'.env.local': 'w\n'}, {'.env.local': 't\n'}, step=merge(full=True))
    secret('both-same-change', {'.env.local': 's\n'}, {'.env.local': 's\n'})
    secret('only-theirs', WORK, {**THEIRS, '.env.local': 't\n'})
    secret('only-work', {**WORK, '.env.local': 'w\n'}, THEIRS)
    secret('theirs-adds', WORK, {**THEIRS, '.env.new': SECRET_TEXT})
    secret('theirs-removes', WORK, {**THEIRS, '.env.local': None})
    secret('both-remove', {'.env.local': None}, {'.env.local': None})
    secret('remove-and-change', {'.env.local': None}, {'.env.local': 't\n'})
    secret('renamed-to-secret', {'sub/old.txt': None, '.env.moved': 'old\n'}, {'sub/old.txt': 'their old\n'})
    secret('theirs-renames-to-secret', {'sub/old.txt': 'work old\n'}, {'sub/old.txt': None, '.env.moved': 'old\n'})
    secret('secret-renamed-away', {'.env.local': None, 'plain.txt': SECRET_TEXT}, {'.env.local': 'TOKEN=other\n'})
    secret('folder-renamed', {'conf/secret.ini': None, 'moved/secret.ini': SECRET_TEXT}, {'conf/.env.new': SECRET_TEXT})
    secret('conflict-elsewhere', {**CONFLICT[0], '.env.local': 'w\n'}, CONFLICT[1])
    secret('theirs-changes-with-conflict', CONFLICT[0], {**CONFLICT[1], '.env.local': 't\n'})
    grows = {'.claude/project-profile.yml': ini}
    for name, work, theirs in (('both', {'conf/secret.ini': 'w\n'}, {'conf/secret.ini': 't\n'}), ('theirs', WORK, {**THEIRS, 'conf/secret.ini': 't\n'}), ('work', {'conf/secret.ini': 'w\n'}, THEIRS)):
        secret(f'profile-grows-{name}', work, {**theirs, **grows}, step=merge(full=True))
    secret('profile-from-work', {'conf/secret.ini': 'w\n', **grows}, {'conf/secret.ini': 't\n'}, step=merge(full=True))
    secret('profile-both', {**WORK, '.claude/project-profile.yml': 'secret_paths: ["*.pem"]\n'}, {**THEIRS, '.claude/project-profile.yml': 'secret_paths: ["*.key"]\n'}, step=merge(full=True))
    secret('profile-broken', WORK, {**THEIRS, '.claude/project-profile.yml': 'a: [\n'}, step=merge(full=True))
    secret('profile-untracked', {'conf/secret.ini': 'w\n'}, {'conf/secret.ini': 't\n'}, step=merge(full=True), more=wrote('repo/.claude/project-profile.yml', ini))
    secret('untracked-in-the-way', WORK, {**THEIRS, '.env.new': 'x\n'}, more=wrote('repo/.env.new', SECRET_TEXT))
    # 祖先が 2 つのときの、機密の重なり。
    e('secret-two-ancestors', merge(), prepared(crossed(work={'.env.local': 'w\n'}, theirs={'.env.local': 't\n'})), hidden=hidden)
    # git が取り込んだ後の index に、レビューも照合もできない機密の変更がある。
    for name, row in {'changed': ('100644', b'new', 0, '.env.local'), 'added': ('100644', b'new', 0, '.env.added'), 'mode': ('100755', SECRET_TEXT.encode(), 0, '.env.local'), 'removed': (None, None, 0, '.env.local'), 'as-theirs': ('100644', b'their', 0, '.env.local')}.items():
        shape = forked(WORK, {**THEIRS, '.env.local': 'their'}) if name == 'as-theirs' else forked(WORK, THEIRS)
        e(f'secret-index-{name}', merge(stops=(Stop(MERGE, 'after', 'index', 'index.info', True),)), together(prepared(shape), index_info(row)), hidden=hidden)
    e('secret-index-unmerged', merge(stops=(Stop(MERGE, 'after', 'index', 'index.info', True),)), index_info((None, None, 0, '.env.local'), ('100644', b'1', 2, '.env.local')))
    # 衝突の段は、中身が作業の側と同じでも通さない。
    e('secret-index-unmerged-same', merge(stops=(Stop(MERGE, 'after', 'index', 'index.info', True),)), index_info((None, None, 0, '.env.local'), ('100644', SECRET_TEXT.encode(), 2, '.env.local')), hidden=hidden)
    # 名前のぶつかり。
    plain = lambda **theirs: forked(WORK, {**THEIRS, **theirs})
    deep = {'new/in/x.txt': 'x\n'}
    clashes = {
        'file': ({'new.txt': 'n\n'}, wrote('repo/new.txt', 'n\n')), 'file-ignored': ({'new.log': 'n\n'}, wrote('repo/new.log', 'mine\n')), 'link': ({'new.txt': 'n\n'}, lambda w: os.symlink('a.txt', w.repo / 'new.txt')),
        'dangling-link': ({'new.txt': 'n\n'}, lambda w: os.symlink('nowhere', w.repo / 'new.txt')), 'folder': ({'new.txt': 'n\n'}, lambda w: (w.repo / 'new.txt').mkdir()), 'folder-with-file': ({'new.txt': 'n\n'}, wrote('repo/new.txt/x', 'x')),
        'fifo': ({'new.txt': 'n\n'}, lambda w: os.mkfifo(w.repo / 'new.txt')), 'parent-file': (deep, wrote('repo/new', 'x')), 'parent-link': (deep, lambda w: os.symlink('sub', w.repo / 'new')), 'middle-file': (deep, wrote('repo/new/in', 'x')),
        'parent-folder': (deep, wrote('repo/new/in/other', 'x')), 'parent-empty-folder': (deep, lambda w: (w.repo / 'new').mkdir()), 'three': ({'n1': '1', 'n3': '3', 'd/n2': '2'}, together(wrote('repo/n3', 'x'), wrote('repo/d', 'x'), wrote('repo/n1', 'x'))),
        'untouched-untracked': ({}, together(wrote('repo/mine.txt', 'x'), wrote('repo/mine.log', 'x'), wrote('repo/other/x', 'x'))), 'same-parent': ({'sub/new.txt': 'n\n'}, wrote('repo/sub/mine.txt', 'x')), 'nested-repository': (deep, wrote('repo/new/.git/HEAD', 'x')),
        'long-name': ({'n' * 255: 'x\n'}, lambda w: None), 'japanese': ({'日本/語.txt': 'x\n'}, wrote('repo/日本/語.txt', 'x'))}
    for name, (theirs, change) in clashes.items():
        e(f'collision-{name}', setup=together(prepared(plain(**theirs)), change))
    e('collision-work-removed', setup=together(prepared(forked({**WORK, 'a.txt': None}, {**THEIRS, 'a.txt': 'their a\n'})), wrote('repo/a.txt', 'mine\n')))
    e('collision-work-removed-unchanged', setup=together(prepared(forked({**WORK, 'a.txt': None}, THEIRS)), wrote('repo/a.txt', 'mine\n')))
    e('collision-work-has-it', setup=prepared(forked({**WORK, 'new.txt': 'same\n'}, {**THEIRS, 'new.txt': 'same\n'})))
    e('collision-unreadable-parent', merge(lock=(('repo/new', 0),)), together(prepared(plain(**deep)), lambda w: (w.repo / 'new').mkdir()))
    e('collision-no-search-parent', merge(lock=(('repo/new', 0o600),)), together(prepared(plain(**deep)), wrote('repo/new/mine', 'x')))
    e('collision-not-utf8', setup=together(prepared(plain(**{'new\udcff': 'x\n'})), wrote('repo/new\udcff', 'x')), odd_names=True)
    e('collision-case', setup=together(prepared(plain(**{'New.txt': 'x\n'})), wrote('repo/new.txt', 'x')), linux_only='Mac は、大文字と小文字だけが違う名前を区別しない')
    # 祖先が 2 つで、片方だけで足された名前。
    e('collision-one-of-two-ancestors', setup=together(prepared(crossed(work={'one.txt': None})), wrote('repo/one.txt', 'mine\n')))
    e('collision-neither-ancestor', setup=together(prepared(crossed(theirs={'late.txt': 'x\n'})), wrote('repo/late.txt', 'mine\n')))
    e('collision-both-ancestors-same', setup=together(prepared(crossed(work={'a.txt': None})), wrote('repo/a.txt', 'mine\n')))
    # 取り込みの結果の形。
    file = lambda changes, mode='100644': (mode, text(changes))
    far = {'f.txt': text({2: 'w'})}, {'f.txt': text({28: 't'})}
    shapes = {
        'no-overlap': ({'w': 'w\n'}, {'t': 't\n'}), 'same-change': ({'f.txt': text({2: 's'})}, {'f.txt': text({2: 's'})}), 'both-remove': ({'a.txt': None}, {'a.txt': None}), 'both-add-same': ({'n': 'n\n'}, {'n': 'n\n'}), 'far': far,
        'near-7': ({'f.txt': text({10: 'w'})}, {'f.txt': text({17: 't'})}), 'near-6': ({'f.txt': text({10: 'w'})}, {'f.txt': text({16: 't'})}), 'near-4': ({'f.txt': text({10: 'w'})}, {'f.txt': text({14: 't'})}), 'line-shift': ({'f.txt': text({20: 'w'})}, {'f.txt': text({1: 'x\ny\nline01'})}),
        'mode-work': ({'f.txt': file({2: 'w'}, '100755')}, {'f.txt': text({28: 't'})}), 'mode-both': ({'a.txt': ('100755', 'a\n')}, {'a.txt': ('100755', 'a\n')}), 'mode-only-theirs': ({'w': 'w\n'}, {'a.txt': ('100755', 'a\n')}),
        'theirs-renames': ({'f.txt': text({2: 'w'})}, {'f.txt': None, 'moved.txt': text()}), 'work-renames': ({'f.txt': None, 'moved.txt': text()}, {'f.txt': text({2: 't'})}), 'both-rename-same': ({'f.txt': None, 'moved.txt': text()}, {'f.txt': None, 'moved.txt': text()}),
        'folder-renamed': ({'sub/old.txt': None, 'sub/deep/x.txt': None, 'new/old.txt': 'old\n', 'new/deep/x.txt': 'x\n'}, {'sub/more.txt': 'm\n'}), 'gitlink-theirs': ({'w': 'w\n'}, {'module': ('160000', '1' * 40)}), 'link-theirs': ({'w': 'w\n'}, {'link': ('120000', 'f.txt')}),
        'file-to-link': ({'w': 'w\n'}, {'a.txt': ('120000', 'f.txt')}), 'binary-theirs': ({'w': 'w\n'}, {'bin.dat': b'\0new'}), 'empty-commit-theirs': ({'w': 'w\n'}, {}), 'empty-commit-work': ({}, {'t': 't\n'}), 'ignored-tracked': ({'w': 'w\n'}, {'kept.log': 'x\n'}),
        'crlf': ({'f.txt': text({2: 'w\r'})}, {'f.txt': text({28: 't\r'})}), 'no-final-newline': ({'f.txt': text({2: 'w'})}, {'f.txt': text({28: 't'})[:-1]}), 'markers-in-text': ({'f.txt': text({2: '<<<<<<< x'})}, {'f.txt': text({28: '>>>>>>> y'})}),
        'japanese': ({'日本/語.txt': 'w\n', 'é': 'x\n'}, {'日本/別.txt': 't\n'}), 'names': ({'a\nb': 'w\n', ' ': 'x\n'}, {'"': 't\n', '\\': 't\n', '-x': 't\n', ':(glob)*': 't\n'})}
    for name, sides in shapes.items():
        e(f'shape-{name}', setup=prepared(forked(*sides)))
    odd = ({'odd\udcff': 'w\n', 'f.txt': text({2: 'w'})}, {'odd/\udc80x': 't\n', 'f.txt': text({28: 't'})})
    e('shape-not-utf8', setup=prepared(forked(*odd)), odd_names=True)
    e('shape-work-attributes', merge(full=True), prepared(forked({'.gitattributes': 'f.txt -diff\n', 'f.txt': text({2: 'w'})}, {'f.txt': text({28: 't'})})))
    # 取り込み先が足す .gitattributes。取り込みの後の 2 回目の事前検査と、差分の照らしに効く。
    for name, line in {'binary': 'f.txt binary', 'no-diff': 'f.txt -diff', 'no-merge': 'f.txt -merge', 'union': 'f.txt merge=union', 'crlf': '*.txt text eol=crlf', 'filter-lfs': '*.txt filter=lfs', 'filter-unknown': '*.txt filter=none', 'diff-driver': '*.txt diff=x', 'secret': '.env* -diff'}.items():
        e(f'attributes-{name}', merge(full=True), prepared(forked(far[0], {**far[1], '.gitattributes': line + '\n'})), hidden=hidden)
        e(f'attributes-{name}-conflict', merge(full=True), prepared(forked(CONFLICT[0], {**CONFLICT[1], '.gitattributes': line + '\n'})), hidden=hidden)
    e('attributes-work-union', merge(full=True), prepared(forked({**CONFLICT[0], '.gitattributes': 'f.txt merge=union\n'}, CONFLICT[1])))
    # 衝突の種類。
    mine, their = text({10: 'mine'}), text({10: 'theirs'})
    kinds = {
        'work-removed': ({'f.txt': None}, {'f.txt': their}), 'theirs-removed': ({'f.txt': mine}, {'f.txt': None}), 'both-added': ({'n': 'w\n'}, {'n': 't\n'}), 'binary': ({'bin.dat': b'\0work'}, {'bin.dat': b'\0their'}), 'binary-and-text': ({'bin.dat': b'\0work', 'f.txt': mine}, {'bin.dat': b'\0their', 'f.txt': their}),
        'link': ({'link': ('120000', 'f.txt')}, {'link': ('120000', 'run.sh')}), 'link-and-file': ({'n': ('120000', 'f.txt')}, {'n': 't\n'}), 'mode': ({'f.txt': ('100755', mine)}, {'f.txt': their}), 'mode-only': ({'n': ('100755', 'x\n')}, {'n': 'x\n'}),
        'gitlink': ({'module': ('160000', '2' * 40)}, {'module': ('160000', '3' * 40)}, {'module': ('160000', '1' * 40)}), 'rename-two-ways': ({'f.txt': None, 'w.txt': text()}, {'f.txt': None, 't.txt': text()}), 'rename-and-change': ({'f.txt': None, 'w.txt': mine}, {'f.txt': their}),
        'rename-onto-added': ({'f.txt': None, 'n.txt': text()}, {'n.txt': 'other\n'}), 'folder-and-file': ({'n': 'w\n'}, {'n/x': 't\n'}), 'file-and-folder': ({'n/x': 'w\n'}, {'n': 't\n'}), 'two-files': ({'f.txt': mine, 'a.txt': 'w\n'}, {'f.txt': their, 'a.txt': 't\n'}),
        'two-places': ({'f.txt': text({5: 'w', 20: 'w'})}, {'f.txt': text({5: 't', 20: 't'})}), 'work-has-markers': ({'f.txt': text({10: '<<<<<<< x'})}, {'f.txt': their}), 'markers-in-binary': ({'bin.dat': b'<<<<<<< x\n\0w'}, {'bin.dat': b'\0t'}),
        'removed-with-markers': ({'f.txt': text({10: '<<<<<<< x'})}, {'f.txt': None}), 'japanese': ({'日本.txt': 'w\n'}, {'日本.txt': 't\n'}), 'names': ({'a\nb': 'w\n', '"': 'w\n', ' ': 'w\n', '\ue000': 'w\n', '\U00010000': 'w\n'}, {'a\nb': 't\n', '"': 't\n', ' ': 't\n', '\ue000': 't\n', '\U00010000': 't\n'}),
        'near-and-clean': ({'f.txt': mine, 'g.txt': 'w\n'}, {'f.txt': their, 'h.txt': 't\n'}), 'crlf': ({'f.txt': mine.replace('\n', '\r\n')}, {'f.txt': their})}
    for name, sides in kinds.items():
        e(f'conflict-{name}', setup=prepared(forked(*sides)))
    e('conflict-not-utf8', setup=prepared(forked({'odd\udcff': 'w\n'}, {'odd\udcff': 't\n'})), odd_names=True)
    many = {f'many/{number:03d}.txt': None for number in range(101)}
    e('conflict-101', merge(), prepared(forked({name: 'w\n' for name in many}, {name: 't\n' for name in many})))
    e('conflict-sha256', merge(), prepared(forked(*CONFLICT), algorithm='sha256'))
    e('conflict-two-ancestors', setup=prepared(crossed(work={'f.txt': mine}, theirs={'f.txt': their})))
    e('two-ancestors-base-conflicts', setup=prepared(crossed(one={'f.txt': text({10: '1'})}, two={'f.txt': text({10: '2'})}, work={'f.txt': text({10: 'both'})}, theirs={'f.txt': text({10: 'both'})})))
    # 利用者の git の設定。
    settings = {
        'rerere': ['rerere.enabled', 'true'], 'rerere-autoupdate': ['rerere.autoUpdate', 'true'], 'conflict-style': ['merge.conflictStyle', 'merge'], 'conflict-style-zdiff3': ['merge.conflictStyle', 'zdiff3'], 'gc': ['gc.auto', '1'], 'maintenance': ['maintenance.auto', 'true'],
        'ff-only': ['merge.ff', 'only'], 'no-ff': ['merge.ff', 'false'], 'autostash': ['merge.autoStash', 'true'], 'verify-signatures': ['merge.verifySignatures', 'true'], 'gpg-sign': ['commit.gpgSign', 'true'], 'gpg-program': ['gpg.program', 'false'], 'log': ['merge.log', '5'],
        'stat': ['merge.stat', 'false'], 'renames-off': ['merge.renames', 'false'], 'directory-renames': ['merge.directoryRenames', 'true'], 'cleanup': ['commit.cleanup', 'verbatim'], 'template': ['commit.template', '/nowhere'], 'verbose': ['commit.verbose', 'true'], 'into': ['merge.suppressDest', '*'],
        'abbrev': ['core.abbrev', '4'], 'color': ['color.ui', 'always'], 'quote-path': ['core.quotePath', 'true'], 'comment-char': ['core.commentChar', 'M'], 'editor': ['core.editor', 'false'], 'user': ['user.name', 'other'], 'advice': ['advice.mergeConflict', 'false'], 'pack': ['fetch.unpackLimit', '1'],
        'mnemonic': ['diff.mnemonicPrefix', 'true'], 'algorithm': ['diff.algorithm', 'patience'], 'context': ['diff.context', '0'], 'renormalize': ['merge.renormalize', 'true'], 'branch-merge': ['branch.task/x.merge', 'refs/heads/main'], 'log-all': ['core.logAllRefUpdates', 'false']}
    for name, values in settings.items():
        e(f'config-{name}', setup=config(*values))
        if name.startswith(('rerere', 'conflict-style', 'gc', 'maintenance', 'autostash', 'renames', 'ff', 'color', 'pack')):
            e(f'config-{name}-conflict', setup=config(*values), template='conflict')
    # 覚えた解決があっても、当てない。
    resolved = lambda w: (w.write('repo/.git/rr-cache/x/preimage', 'x'), config('rerere.enabled', 'true')(w)) and None
    e('config-rerere-cache-conflict', setup=resolved, template='conflict')
    # `.git/hooks` のスクリプトと、別の場所を指す設定(事前検査が止める)。
    noisy = lambda w: [w.write(f'repo/.git/hooks/{name}', '#!/bin/sh\necho ran >> "$(git rev-parse --git-dir)/../../hook-ran"\nexit 1\n', 0o755) for name in ('pre-commit', 'pre-merge-commit', 'commit-msg', 'prepare-commit-msg', 'post-commit', 'post-merge', 'reference-transaction', 'post-index-change', 'post-checkout')] and None
    e('hooks-do-not-run', merge(full=True), noisy)
    e('hooks-do-not-run-conflict', merge(full=True), noisy, template='conflict')
    e('hooks-path-config', merge(full=True), lambda w: (noisy(w), w.git('config', 'core.hooksPath', str(w.repo / '.git/hooks'))) and None)
    e('identity-missing', merge(env={f'GIT_{role}_{key}': None for role in ('AUTHOR', 'COMMITTER') for key in ('NAME', 'EMAIL')}), config('user.useConfigOnly', 'true'))
    e('environment', merge(full=True, env={'GIT_NO_LAZY_FETCH': '0', 'GIT_TERMINAL_PROMPT': '1', 'GIT_LITERAL_PATHSPECS': '0', 'LC_ALL': 'C', 'GIT_MERGE_AUTOEDIT': 'yes', 'GIT_EDITOR': 'false'}, stdin=b'kept\n'))
    e('linked-worktree', merge(args=lambda w: {'dir': w.root / 'linked', 'branch': 'side'}), lambda w: w.git('worktree', 'add', '-q', '-b', 'side', str(w.root / 'linked'), w.oid('work')) and None)
    e('subdirectory', merge(args=lambda w: {'dir': w.repo / 'sub'}, full=True))
    e('subdirectory-conflict', merge(args=lambda w: {'dir': w.repo / 'sub'}), template='conflict')
    e('long-branch-name', merge(args=lambda w: {'branch': 'b' * 200}), lambda w: (w.git('update-ref', 'refs/heads/' + 'b' * 200, 'HEAD'), w.git('symbolic-ref', 'HEAD', 'refs/heads/' + 'b' * 200)) and None)
    # commit の文は `--cleanup=strip` を通る。
    e('base-with-hash', merge(args=lambda w: {'base': '#x'}), prepared(forked(WORK, THEIRS), base='#x'))


# ---------------------------------------------------------------- 群 N(中断)

def group_n(add):
    e = adder(add, 'N', 'merge')
    after = lambda words, n=1, value=128, **kw: Stop(words, 'after', 'exit', value, **{'merging': True, 'n': n, **kw})
    never = lambda words, n=1, value=128, **kw: Stop(words, 'before', 'exit', value, **{'merging': True, 'n': n, 'status': None, **kw})
    before_merge = {'merging': False}
    # `git merge` 自身。
    for code in (1, 2, 128):
        e(f'merge-fails-before-{code}', merge(stops=(never(MERGE, value=code, **before_merge),)))
        e(f'merge-fails-after-{code}', merge(stops=(after(MERGE, value=code),)))
        e(f'merge-fails-after-{code}-conflict', merge(stops=(after(MERGE, value=code, status=1),)), template='conflict')
    e('merge-succeeds-with-conflict', merge(stops=(after(MERGE, value=0, status=1),)), template='conflict')
    e('merge-refuses', setup=lambda w: w.write('repo/.git/index.lock', '') and None)
    e('merge-cannot-start', merge(at=[point('run', 'before', 1, act('errno', name='ENOENT'), subject='merge')]))
    e('merge-timeout-before', merge(contract=SLOW, stops=(Stop(MERGE, 'before', 'sleep', 30, False, status=None),), timeout=30))
    e('merge-timeout-after', merge(contract=SLOW, stops=(Stop(MERGE, 'after', 'sleep', 30, True),), timeout=30))
    e('merge-timeout-after-conflict', merge(contract=SLOW, stops=(Stop(MERGE, 'after', 'sleep', 30, True, status=1),), timeout=30), template='conflict')
    # 取り込みの後に `MERGE_HEAD` が無いときの、2 通りの文。
    lose = lambda *more: lambda w: [point('run', 'after', 1, act('remove', w.repo / '.git/MERGE_HEAD'), *(action(w) for action in more), subject='merge')]
    e('no-merge-head-dirty', merge(at=lose()))
    e('no-merge-head-branch-moved', merge(stops=(never(MERGE, **before_merge),), at=lambda w: [point('run', 'after', 1, act('write', w.repo / '.git/refs/heads/task/x', data=w.oid('base') + '\n'), subject='merge')]))
    e('no-merge-head-other-head', merge(stops=(never(MERGE, **before_merge),), at=lambda w: [point('run', 'after', 1, act('write', w.repo / '.git/HEAD', data=w.oid('base') + '\n'), subject='merge')]))
    e('no-merge-head-tracked-changed', merge(stops=(never(MERGE, **before_merge),), at=lambda w: [point('run', 'after', 1, act('write', w.repo / 'version.txt', data='x\n'), subject='merge')]))
    e('no-merge-head-untracked-appears', merge(stops=(never(MERGE, **before_merge),), at=lambda w: [point('run', 'after', 1, act('write', w.repo / 'late', data='x\n'), subject='merge')]))
    # 上の確かめの中の git の失敗。中断は起きない。
    for name, words, n in (('head', '--verify HEAD', 2), ('branch', '--verify refs/heads/task/x', 2), ('status', ' status ', 2)):
        e(f'no-merge-head-{name}-fails', merge(stops=(never(MERGE, **before_merge), never(words, n=n, **before_merge))))
    e('no-merge-head-status-timeout', merge(contract={'GIT_TIMEOUT': 4}, stops=(never(MERGE, **before_merge), Stop(' status ', 'before', 'sleep', 30, False, status=None, n=2)), timeout=30))
    # 1 回目の `MERGE_HEAD` の確かめ: 失敗しても、時間切れでも、SIGINT でも、中断しない(途中が残る)。
    e('first-look-fails', merge(stops=(never('--verify MERGE_HEAD', n=2),)))
    e('first-look-timeout', merge(contract={'GIT_TIMEOUT': 4}, stops=(Stop('--verify MERGE_HEAD', 'before', 'sleep', 30, True, status=None, n=2),), timeout=30))
    # rev-parse の回数: 今のブランチ・HEAD・MERGE_HEAD・形式・取り込み先・MERGE_HEAD(取り込みの後の 1 回目・2 回目・中断の直前)。
    # `there` は、その時点に MERGE_HEAD があることの証明でもある(無ければ、差し込みが失敗して不合格になる)。
    there = lambda w: act('utime', w.repo / '.git/MERGE_HEAD', mtime_ns=5)
    look = lambda n, *actions: lambda w: [point('run', 'before', n, there(w), *(action(w) for action in actions), subject='rev-parse')]
    no_start = lambda w: act('errno', name='EACCES')
    gone = lambda w: act('remove', w.repo / '.git/MERGE_HEAD')
    e('first-look-cannot-start', merge(at=look(6, no_start)))
    e('first-look-not-utf8', merge(rules=['git\t2\t--verify MERGE_HEAD\tout\tff']))
    # 2 回目の確かめから後は、中断する。
    e('second-look-fails', merge(stops=(never('--verify MERGE_HEAD', n=3),)))
    e('second-look-other', merge(at=look(7, lambda w: act('write', w.repo / '.git/MERGE_HEAD', data=w.oid('base') + '\n'))))
    e('second-look-gone', merge(at=look(7, gone)))
    e('second-look-cannot-start', merge(at=look(7, no_start)))
    e('second-look-timeout', merge(contract={'GIT_TIMEOUT': 4}, stops=(Stop('--verify MERGE_HEAD', 'before', 'sleep', 30, True, status=None, n=3),), timeout=30))
    # 取り込んだ後の git と grep の 1 回ずつ。
    calls = {' ls-tree ': (5, 6, 7, 8), ' ls-files ': (1, 2, 3, 4, 5, 6), ' write-tree': (1, 2), ' merge-base ': (4,), ' diff-tree ': (3, 4, 5), ' diff --text ': (1, 2), ' status ': (2,)}
    for words, numbers in calls.items():
        for number in numbers:
            e(f'after-{words.split()[0]}-{number}-fails', merge(stops=(never(words, n=number),)))
        e(f'after-{words.split()[0]}-cannot-start', merge(at=lambda w, n=numbers[-1], s=words.split()[0]: [point('run', 'before', n, there(w), no_start(w), subject=s)]))
    e('after-ls-files-timeout', merge(contract={'GIT_TIMEOUT': 4}, stops=(Stop(' ls-files ', 'before', 'sleep', 30, True, status=None),), timeout=30))
    e('after-ls-files-not-utf8', merge(rules=['git\t1\t ls-files \tout\tff00']))
    for number in (3, 4, 5):
        e(f'after-grep-{number}-fails', merge(rules=[f'grep\t{number}\t\texit\t2']))
    # 2 回目の事前検査。
    twice = lambda script: "if [ -e \"$COUNT\" ]; then\n" + script + "fi\n: > \"$COUNT\"\n"
    count = lambda w: {'COUNT': str(w.slot.aux / 'count')}
    e('precheck-again-refused', merge(stub=twice('exit 3\n'), env=count))
    e('precheck-again-output', merge(stub=twice('echo x\n'), env=count))
    e('precheck-again-timeout', merge(stub=twice('exec sleep 20\n'), env=count, contract={'PRECHECK_TIMEOUT': 2}, timeout=30))
    e('precheck-again-cannot-start', merge(at=lambda w: [point('run', 'before', 2, there(w), act('errno', name='ENOENT'), subject='diff-snapshot.sh')]))
    e('precheck-again-real', merge(full=True, at=lambda w: [point('run', 'after', 1, act('append', w.repo / '.git/config', data='[filter "x"]\n\tclean = cat\n'), act('mkdir', w.repo / '.git/info'), act('write', w.repo / '.git/info/attributes', data='*.bin filter=x\n'), subject='merge')]))
    # 取り込んだ後の失敗の文ごと。
    e('merge-code-without-conflict', merge(stops=(after(MERGE, value=1),)))
    altered = lambda n, subject, *actions: merge(at=lambda w: [point('run', 'before', n, *(action(w) for action in actions), subject=subject)])
    change = lambda w: act('write', w.repo / 'version.txt', data='late\n')
    e('late-change-before-commit', altered(2, 'status', change))
    e('late-change-before-write-tree', altered(2, 'write-tree', change))
    # 中断の直前の確かめと、中断自身。
    broken = never(' write-tree')
    e('abort-look-fails', merge(stops=(broken, never('--verify MERGE_HEAD', n=4))))
    e('abort-look-cannot-start', merge(stops=(broken,), at=look(8, no_start)))
    e('abort-look-gone', merge(stops=(broken,), at=look(8, gone)))
    e('abort-look-timeout', merge(contract={'GIT_TIMEOUT': 4}, stops=(broken, Stop('--verify MERGE_HEAD', 'before', 'sleep', 30, True, status=None, n=4)), timeout=30))
    for code in (1, 128):
        e(f'abort-fails-{code}', merge(stops=(broken, never(ABORT, value=code))))
    e('abort-fails-after', merge(stops=(broken, after(ABORT, merging=False))))
    e('abort-cannot-start', merge(stops=(broken,), at=lambda w: [point('run', 'before', 2, there(w), no_start(w), subject='merge')]))
    e('abort-timeout-before', merge(contract=SLOW, stops=(broken, Stop(ABORT, 'before', 'sleep', 30, True, status=None)), timeout=30))
    e('abort-timeout-after', merge(contract=SLOW, stops=(broken, Stop(ABORT, 'after', 'sleep', 30, False)), timeout=30))
    e('abort-locked', merge(stops=(broken,), at=lambda w: [point('run', 'after', 2, act('write', w.repo / '.git/index.lock', data=''), subject='ls-files')]))
    # 終了 4 も、中断した後は 4 のまま。中断が失敗すると、終了 1 の文に替わる。
    added = index_info(('100644', b'new', 0, '.env.added'))
    indexed = lambda words, how='before', n=1: Stop(words, how, 'index', 'index.info', True, status=0 if how == 'after' else None, n=n)
    e('secret-then-abort', merge(stops=(indexed(MERGE, 'after'),)), added)
    e('secret-then-abort-fails', merge(stops=(indexed(MERGE, 'after'), never(ABORT))), added)
    # `commit_merge` の中の、同じ照合(2 回目)・衝突の残り・衝突の外の index・commit の tree。
    e('secret-at-commit', merge(stops=(indexed(' ls-tree ', n=7),)), added)
    e('unmerged-at-commit', merge(stops=(indexed(' ls-files ', n=5),)), index_info((None, None, 0, 'a.txt'), ('100644', b'1', 2, 'a.txt'), ('100644', b'2', 3, 'a.txt')))
    e('unmerged-new-at-commit', merge(stops=(indexed(' ls-files ', n=5),)), index_info(('100644', b'1', 2, 'late.txt')))
    e('index-changes-before-the-digest', merge(stops=(indexed(' ls-files ', n=6),)), index_info(('100644', b'late', 0, 'late.txt')))
    e('index-changes-before-commit', merge(stops=(indexed(COMMIT),)), index_info(('100644', b'late', 0, 'late.txt')))
    # `git commit`。
    e('commit-fails-before', merge(stops=(never(COMMIT, value=1),)))
    e('commit-fails-after', merge(stops=(after(COMMIT, value=1, merging=False, tip='new'),)))
    e('commit-cannot-start', merge(at=lambda w: [point('run', 'before', 1, there(w), no_start(w), subject='commit')]))
    e('commit-timeout-before', merge(contract=SLOW, stops=(Stop(COMMIT, 'before', 'sleep', 30, True, status=None),), timeout=30))
    e('commit-timeout-after', merge(contract=SLOW, stops=(Stop(COMMIT, 'after', 'sleep', 30, False, tip='new'),), timeout=30))
    # commit の後の確かめ。番号・ブランチ・親・tree を 1 つずつ変える。
    verified = commit_faults()
    done = dict(merging=False, tip='new')
    for name, (setup, actions) in verified.items():
        e(f'verify-{name}', merge(at=lambda w, a=actions: [point('run', 'after', 1, *a(w), subject='commit')]), setup)
    for name, words, n in (('head', '--verify HEAD', 2), ('symbolic-ref', ' symbolic-ref ', 2), ('rev-list', ' rev-list ', 1), ('tree', '--verify HEAD^{tree}', 1)):
        e(f'verify-{name}-fails', merge(stops=(never(words, n=n, **done),)))
    e('verify-timeout', merge(contract={'GIT_TIMEOUT': 4}, stops=(Stop(' rev-list ', 'before', 'sleep', 30, False, tip='new', status=None),), timeout=30))
    e('verify-parents-empty', merge(rules=['git\t1\t rev-list \tout\t']))
    e('verify-parents-not-utf8', merge(rules=['git\t1\t rev-list \tout\tff']))
    # 終了 3 では中断しない。結果の出力の失敗は、範囲の外。
    e('needs-review-then-emit-fails', merge(at=[point('emit', 'before', 1, act('errno', name='EIO'))], traceback='main'), template='conflict')
    e('merged-then-emit-fails', merge(at=[point('emit', 'before', 1, act('errno', name='EIO'))]))


def commit_faults():
    """`git commit` の直後に、参照を、用意しておいた別の commit へ動かす。(準備, 差し込みの動作) の一覧。`merge` と `commit` で使う。"""
    ref = lambda w: w.repo / '.git/refs/heads/task/x'
    ready = lambda w: w.json(w.root / 'forged.json')

    def forged(parents, tree):
        """同じ文の commit を、`parents` と `tree` で作っておく。"""
        def setup(w):
            made = tree(w)
            more = [part for name in parents for part in ('-p', w.oid(name))]
            for name in parents:
                if name == 'theirs':  # まだ取り込んでいない番号を、先に持っておく
                    w.git('fetch', '-q', '--no-write-fetch-head', str(w.root / 'origin.git'), w.oid('theirs'))
            w.write('forged.json', json.dumps(w.git('commit-tree', made, *more, '-m', 'forged', env=PERSON).decode().strip()))
        return setup

    def merged_tree(w):
        """取り込みの正しい tree。"""
        w.git('fetch', '-q', '--no-write-fetch-head', str(w.root / 'origin.git'), w.oid('theirs'))
        if (w.repo / '.git/MERGE_HEAD').exists():
            return w.git('write-tree').decode().strip()
        return w.git('merge-tree', '--write-tree', w.oid('work'), w.oid('theirs')).decode().strip()
    work_tree = lambda w: w.git('rev-parse', 'HEAD^{tree}').decode().strip()
    moved = lambda w: [act('write', ref(w), data=ready(w) + '\n')]
    return {
        'number-lost': (None, lambda w: [act('remove', ref(w))]),
        'branch-other': (None, lambda w: [act('write', w.repo / '.git/HEAD', data='ref: refs/heads/other\n'), act('write', w.repo / '.git/refs/heads/other', data=w.oid('work') + '\n')]),
        'branch-other-same-commit': (forged(['work', 'theirs'], merged_tree), lambda w: [act('write', w.repo / '.git/refs/heads/other', data=ready(w) + '\n'), act('write', w.repo / '.git/HEAD', data='ref: refs/heads/other\n')]),
        'detached': (forged(['work', 'theirs'], merged_tree), lambda w: [act('write', w.repo / '.git/HEAD', data=ready(w) + '\n')]),
        'one-parent': (forged(['work'], merged_tree), moved), 'parents-reversed': (forged(['theirs', 'work'], merged_tree), moved), 'three-parents': (forged(['work', 'theirs', 'base'], merged_tree), moved),
        'other-tree': (forged(['work', 'theirs'], work_tree), moved), 'forged-but-equal': (forged(['work', 'theirs'], merged_tree), moved)}
