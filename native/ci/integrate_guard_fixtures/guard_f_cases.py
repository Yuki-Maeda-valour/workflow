"""群 F: 機密指定の部品(`secret-profiles.py`)だけを、旧版と直接比べる場面。`integrate-guard` は通さない。"""
import os

from guard_cases import INI, ZONES, add, both, broken_zone, output, profiles, rule, secrets, with_profile
from guard_harness import PROGRAM, Step, act, point, remove
from guard_repos import MERGED, THEIRS, WORK, graph, triple

PROFILE = '.claude/project-profile.yml'
LIMIT = 1024 * 1024
OK_PROFILE = 'secret_paths:\n  - "*.pem"\n  - ".env"\n'


def deep(kind, depth):
    return ('[' * depth + ']' * depth) if kind == 'list' else '{a: ' * depth + '1' + '}' * depth


# 名前 → profile の中身。現在の profile と `--ref` の profile の両方で流す。
YAMLS = {
    'empty-file': '', 'comment': '# x\n', 'null': 'null\n', 'tilde': '~\n', 'scalar': 'x\n', 'number': '1\n', 'list': '- a\n', 'map-without-key': 'a: 1\n', 'empty-list': 'secret_paths: []\n', 'no-value': 'secret_paths:\n',
    'null-value': 'secret_paths: null\n', 'string': 'secret_paths: x\n', 'number-value': 'secret_paths: 3\n', 'map-value': 'secret_paths: {a: b}\n', 'number-inside': 'secret_paths: [a, 1]\n', 'null-inside': 'secret_paths: [a, null]\n',
    'true-inside': 'secret_paths: [yes]\n', 'date-inside': 'secret_paths: [2001-01-01]\n', 'float-inside': 'secret_paths: [1.5]\n', 'binary-inside': 'secret_paths: [!!binary YQ==]\n', 'quoted-number': 'secret_paths: ["1"]\n',
    'nested-list': 'secret_paths: [[a]]\n', 'flow': 'secret_paths: [a, b, "c d"]\n', 'block': 'secret_paths:\n- a\n- b\n', 'repeated-values': 'secret_paths: [a, a, .env, b, a]\n', 'literal': 'secret_paths:\n  - |\n    a\n',
    'folded-strip': 'secret_paths:\n  - >-\n    a\n    b\n', 'plain-spaces': 'secret_paths:\n  - a b  \n', 'comment-after': 'secret_paths:\n  - a # b\n', 'hash-inside': 'secret_paths:\n  - a#b\n', 'explicit-string': 'secret_paths: [!!str 1]\n',
    'twice': 'secret_paths: [a]\nsecret_paths: [b]\n', 'twice-quoted': 'secret_paths: [a]\n"secret_paths": [b]\n', 'twice-explicit': 'secret_paths: [a]\n!!str secret_paths: [b]\n', 'twice-nested': 'a: {secret_paths: [x], secret_paths: [y]}\n',
    'twice-in-list': 'a:\n  - {secret_paths: 1, secret_paths: 2}\n', 'twice-in-key': '? {secret_paths: 1, secret_paths: 2}\n: x\n', 'nested-once': 'a: {secret_paths: [x]}\nsecret_paths: [y]\n', 'other-key-twice': 'a: 1\na: 2\nsecret_paths: [x]\n',
    'merge': 'base: &b {secret_paths: [m]}\n<<: *b\n', 'merge-and-own': 'base: &b {secret_paths: [m]}\n<<: *b\nsecret_paths: [o]\n', 'merge-list': 'x: &x {secret_paths: [m]}\ny: &y {secret_paths: [n]}\n<<: [*x, *y]\n',
    'merge-twice': 'x: &x {secret_paths: [m]}\ny: &y {secret_paths: [n]}\n<<: *x\n<<: *y\n', 'merge-bad': '<<: 1\nsecret_paths: [x]\n', 'merge-bad-list': '<<: [1]\n', 'merge-source-twice': 'x: &x {secret_paths: [m], secret_paths: [n]}\n<<: *x\n',
    'alias': 'a: &a [x, y]\nsecret_paths: *a\n', 'alias-item': 'a: &a x\nsecret_paths: [*a, *a]\n', 'alias-unknown': 'secret_paths: *none\n', 'alias-self': 'a: &a [*a]\nsecret_paths: [x]\n', 'alias-self-value': 'secret_paths: &a [*a]\n',
    'anchor-twice': 'a: &a x\nb: &a y\nsecret_paths: [*a]\n', 'tag-python': 'secret_paths: !!python/object/apply:os.getcwd []\n', 'tag-unknown': 'secret_paths: !x [a]\n', 'tag-elsewhere': 'a: !x 1\nsecret_paths: [a]\n', 'tag-set': 'secret_paths: !!set {a, b}\n',
    'tag-omap': 'secret_paths: !!omap [a: 1]\n', 'tag-list': 'secret_paths: !!seq [a]\n', 'key-list': '? [a]\n: 1\nsecret_paths: [x]\n', 'key-true': 'yes: 1\nsecret_paths: [x]\n', 'two-documents': 'secret_paths: [a]\n---\nsecret_paths: [b]\n',
    'document-marks': '---\nsecret_paths: [a]\n...\n', 'directive': '%YAML 1.1\n---\nsecret_paths: [a]\n', 'directive-other': '%YAML 2.0\n---\nsecret_paths: [a]\n', 'directive-tag': '%TAG ! !x\n---\na: 1\n', 'unclosed': 'secret_paths: [\n', 'bad-indent': 'a: 1\n b: 2\n',
    'tab-indent': 'a:\n\tb: 1\n', 'colon-value': 'a: b: c\n', 'at-sign': 'secret_paths: [@a]\n', 'star-plain': 'secret_paths:\n  - *.ini\n', 'star-quoted': "secret_paths:\n  - '*.ini'\n", 'percent': 'secret_paths:\n  - %a\n',
    'escape-bad': 'secret_paths: ["\\q"]\n', 'bom': '\ufeffsecret_paths: [a]\n', 'bom-inside': 'secret_paths: ["\ufeffa"]\n', 'control-raw': 'secret_paths: ["a\x01"]\n', 'delete-raw': 'secret_paths: ["a\x7f"]\n', 'next-line-raw': 'secret_paths: ["a\x85b"]\n',
    'crlf': 'secret_paths:\r\n  - a\r\n', 'carriage-return': 'secret_paths:\r  - a\r', 'line-separator-raw': 'secret_paths: ["a\u2028b"]\n', 'emoji': 'secret_paths: ["😀"]\n', 'noncharacter': 'secret_paths: ["\uffff"]\n',
    'surrogate': 'secret_paths: ["\\ud800"]\n', 'surrogate-pair': 'secret_paths: ["\\ud83d\\ude00"]\n', 'surrogate-second': 'secret_paths: ["ok", "\\udcff"]\n', 'huge-integer': 'a: ' + '9' * 5000 + '\nsecret_paths: [x]\n', 'sexagesimal': 'a: 1:60\nsecret_paths: [x]\n',
    'date-bad': 'a: 2001-13-45\nsecret_paths: [x]\n', 'float-odd': 'a: .\nsecret_paths: [x]\n', 'integer-odd': 'a: 0b\nb: 0x\nsecret_paths: [x]\n', 'octal-bad': 'a: 0o8\nb: 08\nsecret_paths: [x]\n',
    'deep-list': 'a: ' + deep('list', 100) + '\nsecret_paths: [x]\n', 'deep-list-over': 'a: ' + deep('list', 3000) + '\nsecret_paths: [x]\n', 'deep-map': 'a: ' + deep('map', 100) + '\nsecret_paths: [x]\n', 'deep-map-over': 'a: ' + deep('map', 3000) + '\n',
    'many': 'secret_paths:\n' + ''.join(f'  - p{number}\n' for number in range(3000)),
}
# 深い入れ子(ほかの形と入口は群 K)。数は、素の起動の旧版が読めた最も深い段(3.10.11 と PyYAML 6.0.3 の実測)。その次の段は `RecursionError` で止まる。
DEEP = {
    'list': (492, lambda n: 'a: ' + deep('list', n)), 'map': (490, lambda n: 'a: ' + deep('map', n)), 'mixed': (245, lambda n: 'a: ' + '[{a: ' * n + '1' + '}]' * n), 'tagged': (492, lambda n: 'a: ' + '!!seq [' * n + ']' * n),
    'dashes': (489, lambda n: 'a:\n  ' + '- ' * n + 'a'), 'block': (490, lambda n: ''.join(' ' * i + 'a:\n' for i in range(n)) + ' ' * n + 'b')}
YAMLS.update({f'deep-{kind}-{label}': make(edge + more) + '\nsecret_paths: [x]\n' for kind, (edge, make) in DEEP.items() for label, more in (('at', 0), ('over', 1))})
GLOBS = {'empty': '', 'double-slash': 'a//b', 'only-slash': '/', 'only-slashes': '///', 'newline': 'a\nb', 'tab': 'a\tb', 'nul': 'a\0b', 'escape': 'a\x1b', 'delete': 'a\x7f', 'quote': "a'b", 'double-quote': 'a"b', 'backquote': 'a`b', 'dollar': 'a$b',
         'bracket': 'a[b', 'bracket-close': 'a]b', 'brace': 'a{b', 'brace-close': 'a}b', 'c1': 'a\x85b', 'space': ' ', 'backslash': 'a\\b', 'dotdot': '../a', 'slash-start': '/a', 'slash-end': 'a/', 'star': '*', 'japanese': '日本/**', 'comma': 'a,b',
         'pipe': 'a|b', 'dash': '-a', 'line-separator': 'a\u2028b', 'no-break-space': '\u00a0'}


def quoted(value):
    """YAML の二重引用符の文字列。"""
    return '"' + ''.join(char if char.isalnum() and char.isascii() else f'\\x{ord(char):02x}' if ord(char) < 256 else f'\\u{ord(char):04x}' if ord(char) < 65536 else f'\\U{ord(char):08x}' for char in value) + '"'


def odd_profile(make):
    """現在の profile を、ふつうのファイルでない物にする。"""
    def setup(w):
        (w.repo / '.claude').mkdir()
        make(w, w.repo / PROFILE)
    return setup


def tree_profile(value):
    """取り込み先の commit の profile を、`(権限, 中身)` で決める。"""
    return lambda w: graph(w, triple(WORK, {**THEIRS, PROFILE: value}, {**MERGED, PROFILE: value})) and remove(w.repo / '.claude')


def group_f():
    theirs = lambda w: w.oid('theirs')

    def f(name, step=None, setup=None, **kw):
        add('F-' + name, 'F', step or secrets(), setup=setup, **kw)
    f('no-profile')
    f('no-profile-raw', secrets(raw=True))
    f('profile', setup=with_profile(OK_PROFILE))
    f('profile-raw', secrets(raw=True), with_profile(OK_PROFILE))
    # `--ref` の数・重なり・順。
    many = both(profiles('secret_paths: [t, both, .env]\n', 'secret_paths: [now, both]\n', work={**WORK, PROFILE: 'secret_paths: [w, both]\n'}, merged={**MERGED}, base={}))
    refs = {'one': ('theirs',), 'two': ('work', 'theirs'), 'two-reversed': ('theirs', 'work'), 'three': ('base', 'work', 'theirs'), 'same-twice': ('work', 'work'), 'without-profile': ('base',), 'merged': ('merged',)}
    for name, value in refs.items():
        f(f'refs-{name}', secrets(*(lambda w, n=ref: w.oid(n) for ref in value)), many)
        f(f'refs-{name}-sha256', secrets(*(lambda w, n=ref: w.oid(n) for ref in value)),
          lambda w: graph(w, triple({**WORK, PROFILE: 'secret_paths: [w, both]\n'}, {**THEIRS, PROFILE: 'secret_paths: [t]\n'}, {**MERGED, PROFILE: 'secret_paths: [t]\n'}), algorithm='sha256') and None)
    empty = {'sha1': '4b825dc642cb6eb9a060e54bf8d69288fbee4904', 'sha256': '6ef19b41225c5369f1c104d45d8d85efa9b057b53b14b4b9b939dd74decc5321'}
    f('ref-empty-tree', secrets(empty['sha1']), many)
    f('ref-empty-tree-and-more', secrets(empty['sha1'], theirs, empty['sha1']), many)
    f('ref-empty-tree-sha256', secrets(empty['sha256']), template='sha256')
    f('ref-empty-tree-of-other-format', secrets(empty['sha256']))
    bad = {'missing': 'f' * 40, 'upper': 'A' * 40, 'short': 'a' * 39, 'long': 'a' * 41, 'empty': '', 'name': 'HEAD', 'wide': '１' * 40, 'newline': 'a' * 40 + '\n', 'not-utf8': '\udcff' * 40, 'dash': '--all', 'zero': '0' * 40, 'length-64': 'a' * 64}
    for name, value in bad.items():
        f(f'ref-bad-{name}', Step(lambda w, v=value: ['--cwd', str(w.repo), f'--ref={v}'], command=PROGRAM, program=PROGRAM))
    f('ref-bad-after-good', secrets(theirs, 'x'), many)
    f('ref-bad-before-profile', secrets('x'), with_profile('a: [\n'))
    f('ref-tree', secrets(lambda w: w.git('rev-parse', w.oid('work') + '^{tree}').decode().strip()))
    f('ref-blob', secrets(lambda w: w.git('rev-parse', w.oid('work') + ':a.txt').decode().strip()))
    f('ref-tag', secrets(lambda w: w.git('rev-parse', 'refs/tags/annotated').decode().strip()), lambda w: w.git('tag', '-a', '-m', 'x', 'annotated', w.oid('theirs'), env={
        'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@example.invalid'}) and None)
    # 中身の全部を、現在の profile と `--ref` の両方で。
    texts = {**YAMLS, **{f'glob-{name}': f'secret_paths: ["ok", {quoted(value)}]\n' for name, value in GLOBS.items()}}
    for name, value in texts.items():
        trace = 'main' if name in ('surrogate', 'surrogate-second', 'surrogate-pair') else None
        # 深い入れ子の境目は、呼出しの深さで変わる。包みを通さずに流す。
        step = dict(raw='deep' in name or name == 'alias-self', traceback=trace)
        f(f'current-{name}', secrets(**step), with_profile(value.encode('utf-8', 'surrogatepass')))
        f(f'ref-{name}', secrets(theirs, **step), both(profiles(value.encode('utf-8', 'surrogatepass')), lambda w: (w.repo / PROFILE).unlink()))
    raws = {'not-utf8': b'secret_paths: ["\xff"]\n', 'utf-16': 'secret_paths: [a]\n'.encode('utf-16'), 'surrogate-bytes': b'secret_paths: ["\xed\xa0\x80"]\n', 'nul': b'secret_paths: [a]\n\0', 'overlong': b'a: "\xc0\x80"\n'}
    for name, value in raws.items():
        f(f'current-bytes-{name}', setup=with_profile(value))
        f(f'ref-bytes-{name}', secrets(theirs), both(profiles(value), lambda w: (w.repo / PROFILE).unlink()))
    for name, size in {'at': LIMIT, 'over': LIMIT + 1}.items():
        value = OK_PROFILE.encode() + b'#' * (size - len(OK_PROFILE))
        f(f'current-limit-{name}', setup=with_profile(value))
        f(f'ref-limit-{name}', secrets(theirs), both(profiles(value), lambda w: (w.repo / PROFILE).unlink()))
    # 現在の profile の形。
    kinds = {
        'link': lambda w, path: (w.write('elsewhere.yml', OK_PROFILE), os.symlink(w.root / 'elsewhere.yml', path)), 'dangling': lambda w, path: os.symlink('none', path), 'folder': lambda w, path: path.mkdir(), 'fifo': lambda w, path: os.mkfifo(path),
        'none': lambda w, path: None}
    for name, make in kinds.items():
        f(f'kind-{name}', setup=odd_profile(make))
    f('kind-parent-link', setup=lambda w: (w.write('away/project-profile.yml', OK_PROFILE), os.symlink('../away', w.repo / '.claude')) and None)
    f('kind-parent-file', setup=lambda w: w.write('repo/.claude', 'x') and None)
    f('kind-parent-fifo', setup=lambda w: os.mkfifo(w.repo / '.claude'))
    f('kind-unreadable', secrets(lock=((f'repo/{PROFILE}', 0),)), with_profile(OK_PROFILE))
    f('kind-parent-unreadable', secrets(lock=(('repo/.claude', 0),)), with_profile(OK_PROFILE))
    f('kind-parent-no-search', secrets(lock=(('repo/.claude', 0o600),)), with_profile(OK_PROFILE))
    f('kind-parent-search-only', secrets(lock=(('repo/.claude', 0o300),)), with_profile(OK_PROFILE))
    # `--ref` の profile の形。
    f('ref-kind-link', secrets(theirs), tree_profile(('120000', 'a.txt')))
    f('ref-kind-executable', secrets(theirs), tree_profile(('100755', OK_PROFILE)))
    f('ref-kind-gitlink', secrets(theirs), tree_profile(('160000', '1' * 40)))
    f('ref-kind-folder', secrets(theirs), lambda w: graph(w, triple(WORK, {**THEIRS, PROFILE + '/x': 'x'}, MERGED)) and None)
    # `--cwd`。
    places = {'missing': 'none', 'file': 'repo/a.txt', 'not-repository': 'home', 'subfolder': 'repo/sub', 'git-folder': 'repo/.git', 'relative': None, 'link': 'to-repo', 'empty': '', 'not-utf8': 'no\udcff', 'long': 'n' * 300, 'loop': 'loop', 'dangling': 'dangling'}
    for name, place in places.items():
        value = lambda w, n=name, p=place: 'repo' if n == 'relative' else p if n in ('empty', 'not-utf8', 'long') else str(w.root / p)
        f(f'cwd-{name}', Step(lambda w, v=value: ['--cwd', v(w)], command=PROGRAM, program=PROGRAM, traceback='main' if name == 'long' else None),
          both(with_profile(OK_PROFILE), lambda w: (os.symlink('repo', w.root / 'to-repo'), os.symlink('loop', w.root / 'loop'), os.symlink('nowhere', w.root / 'dangling'))))
    f('cwd-dot', Step(['--cwd', '.'], command=PROGRAM, program=PROGRAM, cwd=lambda w: w.repo), with_profile(OK_PROFILE))
    f('cwd-dash-c', Step(['--cwd', '-c'], command=PROGRAM, program=PROGRAM))
    f('cwd-dash-equals', Step(['--cwd=-c'], command=PROGRAM, program=PROGRAM), lambda w: (w.root / '-c').mkdir())
    # `Path` は、`./` と `//` と末尾の `/` を畳む。`..` は残す。
    f('cwd-spelling', Step(lambda w: ['--cwd', f'{w.root}//./repo/'], command=PROGRAM, program=PROGRAM), with_profile(OK_PROFILE))
    f('cwd-dotdot', Step(lambda w: ['--cwd', f'{w.root}/to-sub/..'], command=PROGRAM, program=PROGRAM), both(with_profile(OK_PROFILE), lambda w: os.symlink('repo/sub', w.root / 'to-sub')))
    f('cwd-root-link', secrets(cwd=lambda w: w.root / 'to-repo'), both(with_profile(OK_PROFILE), lambda w: os.symlink('repo', w.root / 'to-repo')))
    f('git-directory-variable', secrets(env=lambda w: {'GIT_DIR': str(w.home)}))
    # git の失敗・時間切れ・想定の外の出力。
    words = {'format': '--show-object-format', 'empty-tree': 'hash-object', 'commit': '--verify --quiet', 'ls-tree': ' ls-tree ', 'size': 'cat-file -s', 'blob': 'cat-file blob'}
    for name, text in words.items():
        step = lambda **kw: secrets(theirs, **kw)
        f(f'git-fails-{name}', step(rules=[rule('git', 1, text, 'exit', '1')]), many)
        f(f'git-fails-after-output-{name}', step(rules=[rule('git', 1, text, 'exec-exit', '3')]), many)
        f(f'git-timeout-{name}', step(rules=[rule('git', 1, text, 'sleep', '20')], contract={'SECRET_GIT_TIMEOUT': 1}, timeout=30), many)
        f(f'git-cannot-start-{name}', step(at=[point('secret_git:run', 'before', {'format': 1, 'empty-tree': 1, 'commit': 2, 'ls-tree': 1, 'size': 1, 'blob': 2}[name], act('errno', name='ENOENT'),
                                                   subject={'format': 'rev-parse', 'empty-tree': 'hash-object', 'commit': 'rev-parse', 'ls-tree': 'ls-tree'}.get(name, 'cat-file'))]), many)
    blob = '1' * 40
    row = f'100644 blob {blob}\t{PROFILE}\0'.encode()
    outputs = {
        'format-other': ('--show-object-format', b'md5\n'), 'format-empty': ('--show-object-format', b''), 'format-spaces': ('--show-object-format', b' \t\x0bsha1\x0c\r\n'), 'format-wide-space': ('--show-object-format', '\u3000sha1'.encode()),
        'format-sha256': ('--show-object-format', b'sha256\n'), 'commit-other': ('--verify --quiet', b'f' * 40 + b'\n'), 'commit-empty': ('--verify --quiet', b''),
        'ls-tree-empty': (' ls-tree ', b''), 'ls-tree-no-nul': (' ls-tree ', row[:-1]), 'ls-tree-two': (' ls-tree ', row + row), 'ls-tree-only-nul': (' ls-tree ', b'\0'), 'ls-tree-no-tab': (' ls-tree ', b'100644 blob x\0'),
        'ls-tree-name': (' ls-tree ', f'100644 blob {blob}\tother\0'.encode()), 'ls-tree-fields': (' ls-tree ', f'100644 blob {blob} x\t{PROFILE}\0'.encode()), 'ls-tree-mode': (' ls-tree ', row.replace(b'100644', b'100600')),
        'ls-tree-kind': (' ls-tree ', row.replace(b'blob', b'tree')), 'ls-tree-short-id': (' ls-tree ', row.replace(b'1' * 40, b'1' * 39)), 'ls-tree-upper-id': (' ls-tree ', row.replace(b'1' * 40, b'A' * 40)),
        'ls-tree-long-id': (' ls-tree ', row.replace(b'1' * 40, b'1' * 64)), 'ls-tree-spaces': (' ls-tree ', row.replace(b' blob ', b'  blob\x0c')),
        'size-word': ('cat-file -s', b'x\n'), 'size-empty': ('cat-file -s', b''), 'size-eleven': ('cat-file -s', b'0' * 10 + b'1\n'), 'size-ten': ('cat-file -s', b'0000000031\n'), 'size-over': ('cat-file -s', b'1048577\n'), 'size-less': ('cat-file -s', b'3\n'),
        'size-more': ('cat-file -s', b'99\n'), 'size-spaces': ('cat-file -s', b' 31 \n'), 'size-minus': ('cat-file -s', b'-1\n'), 'blob-short': ('cat-file blob', b'a'), 'blob-long': ('cat-file blob', b'#' * 200), 'blob-same-size': ('cat-file blob', b'#' * 31),
    }
    for name, (text, data) in outputs.items():
        f(f'git-output-{name}', secrets(theirs, rules=output(1, text, data)), many)
    f('git-output-empty-tree-not-ascii', secrets(theirs, rules=output(1, 'hash-object', b'\xff'), traceback='main'), many)
    f('git-output-commit-not-ascii', secrets(theirs, rules=output(1, '--verify --quiet', b'\xff'), traceback='main'), many)
    f('git-output-empty-tree-is-ref', secrets(theirs, rules=lambda w: output(1, 'hash-object', w.oid('theirs').encode())), many)
    f('git-environment', secrets(env={'GIT_NO_LAZY_FETCH': '0', 'GIT_TERMINAL_PROMPT': None}, stdin=b'kept\n'))
    # 現在の profile を読む間の変化。Rust の部品の口で起こせる地点だけ(起こせない地点は、部品の持ち主〈S3D〉の検査に任せる)。
    path = lambda w: w.repo / PROFILE
    changes = {
        'replaced': lambda w: [act('write', w.root / 'spare', data='secret_paths: [other]\n'), act('rename', w.root / 'spare', to=path(w))], 'grown': lambda w: [act('append', path(w), data='# more\n')],
        'cut': lambda w: [act('write', path(w), data='')], 'removed': lambda w: [act('remove', path(w))], 'chmod': lambda w: [act('chmod', path(w), mode=0o600)], 'touched': lambda w: [act('utime', path(w), mtime_ns=5)],
        'link': lambda w: [act('remove', path(w)), act('symlink', path(w), to='../a.txt')], 'fifo': lambda w: [act('remove', path(w)), act('mkfifo', path(w))]}
    sites = [('open', 'before', 2), ('lstat', 'after', 1), ('fstat', 'after', 1), ('read', 'before', 1), ('read', 'after', 1), ('read', 'before', 2), ('read', 'after', 2), ('fstat', 'before', 2), ('fstat', 'after', 2)]
    for call, phase, n in sites:
        for name, actions in changes.items():
            f(f'during-{call}-{phase}-{n}-{name}', secrets(at=lambda w, v=(call, phase, n), a=actions: [point(f'current_profile_fd:{v[0]}', v[1], v[2], *a(w))]), with_profile(OK_PROFILE))
    f('during-read-over-limit', secrets(at=lambda w: [point('current_profile_fd:read', 'after', 1, act('append', path(w), data=b'#' * (LIMIT + 1)))]), with_profile(OK_PROFILE))
    folder = lambda w: w.repo / '.claude'
    for name, actions in {'gone': lambda w: [act('rename', folder(w), to=w.root / 'moved')], 'link': lambda w: [act('rename', folder(w), to=w.root / 'moved'), act('symlink', folder(w), to='../moved')],
                          'file': lambda w: [act('rename', folder(w), to=w.root / 'moved'), act('write', folder(w), data='x')]}.items():
        f(f'during-parent-{name}', secrets(at=lambda w, a=actions: [point('current_profile_fd:open', 'before', 1, *a(w))]), with_profile(OK_PROFILE))
        f(f'during-parent-after-lstat-{name}', secrets(at=lambda w, a=actions: [point('current_profile_fd:lstat', 'after', 1, *a(w))]), with_profile(OK_PROFILE))
    f('during-root-gone', secrets(at=lambda w: [point('current_profile:open', 'before', 1, act('rename', w.repo, to=w.root / 'moved'))]), with_profile(OK_PROFILE))
    f('during-root-link', secrets(at=lambda w: [point('current_profile:open', 'before', 1, act('rename', w.repo, to=w.root / 'moved'), act('symlink', w.repo, to='moved'))]), with_profile(OK_PROFILE))
    f('during-root-file', secrets(at=lambda w: [point('current_profile:open', 'before', 1, act('rename', w.repo, to=w.root / 'moved'), act('write', w.repo, data='x'))]), with_profile(OK_PROFILE))
    for call, n, names in (('open', 2, ('EACCES', 'ELOOP', 'ENOENT', 'EMFILE')), ('read', 1, ('EIO', 'EISDIR')), ('read', 2, ('EIO',)), ('fstat', 2, ('EIO',)), ('open', 1, ('EACCES', 'ENOENT', 'ELOOP', 'ENOTDIR'))):
        for name in names:
            f(f'fails-{call}-{n}-{name}', secrets(at=[point(f'current_profile_fd:{call}', 'before', n, act('errno', name=name))]), with_profile(OK_PROFILE))
    for name in ('EACCES', 'ENOENT', 'ELOOP'):
        f(f'fails-root-{name}', secrets(at=[point('current_profile:open', 'before', 1, act('errno', name=name))]), with_profile(OK_PROFILE))
    # 起動と終わり方。
    for kind, raw in ZONES.items():
        fields, setup = broken_zone(raw)
        only = 'Mac の旧版は、略称が UTF-8 でなくても進む(R4V-2 の実測)' if kind == 'not-utf8' else None
        for name, args in {'help': ['-h'], 'nothing': [], 'run': ['--cwd', '.']}.items():
            f(f'zone-{kind}-{name}', Step(args, command=PROGRAM, program=PROGRAM, **fields), setup, linux_only=only)
    wide = with_profile('secret_paths:\n' + ''.join(f'  - {"p" * 90}{number}\n' for number in range(2000)))
    for mode in ('full', 'pipe-closed', 'dir', 'close'):
        only = {'linux_only': '/dev/full が無い'} if mode == 'full' else {}
        way = 'fatal' if mode == 'dir' else 'same'
        trace = 'main' if mode == 'close' else None
        f(f'stdout-{mode}', secrets(raw=True, check=way, traceback=trace, launch={'stdout': mode}), **only)
        trace = None if mode == 'dir' else 'main'  # 溜めておけない量と、溜めない設定では、書く所で失敗する
        f(f'stdout-{mode}-long', secrets(raw=True, check=way, traceback=trace, launch={'stdout': mode}), wide, **only)
        f(f'stdout-{mode}-unbuffered', secrets(raw=True, check=way, traceback=trace, launch={'stdout': mode}, env={'PYTHONUNBUFFERED': '1'}), **only)
        f(f'stderr-{mode}-refused', secrets(raw=True, launch={'stderr': mode}, cwd=lambda w: w.home), **only)
        f(f'stderr-{mode}-usage', Step([], command=PROGRAM, program=PROGRAM, raw=True, launch={'stderr': mode}), **only)
    # 権限 0 の作業場所(#593 と同じ場面)と、消えた作業場所。
    for name, inner in (('unreadable', 'closed'), ('parent-unreadable', 'closed/inner')):
        f(f'start-{name}', secrets(raw=True, launch=lambda w, p=inner: {'cwd': str(w.root / p), 'chmod': [[str(w.root / 'closed'), 0]]}), both(with_profile(OK_PROFILE), lambda w, p=inner: (w.root / p).mkdir(parents=True)))
    for name, args in (('absolute', lambda w: ['--cwd', str(w.repo)]), ('dot', ['--cwd', '.'])):
        f(f'start-removed-{name}', Step(args, command=PROGRAM, program=PROGRAM, raw=True, launch=lambda w: {'cwd': str(w.root / 'gone'), 'remove_cwd': True}),
          both(with_profile(OK_PROFILE), lambda w: (w.root / 'gone').mkdir()), linux_only='削除した今のフォルダの扱いが、Mac の OS で違う')
    f('stdin-closed', secrets(raw=True, launch={'stdin': 'close'}), with_profile(OK_PROFILE))
    for name, env in (('c', {'LC_ALL': 'C'}), ('unset', {'LC_ALL': None}), ('coerce-off', {'LC_ALL': None, 'PYTHONCOERCECLOCALE': '0'})):
        f(f'locale-{name}', secrets(raw=True, env=env), with_profile('secret_paths: ["日本"]\n'))
        f(f'locale-{name}-refused', secrets(raw=True, env=env), with_profile('secret_paths: x\n'))
    for site, phase, n in (('secret_git:run', 'before', 1), ('secret_git:run', 'after', 1), ('current_profile:open', 'before', 1), ('current_profile_fd:lstat', 'after', 1), ('current_profile_fd:read', 'after', 1), ('main:return', 'before', 1)):
        f(f'sigint-{site.replace(":", "-")}-{phase}-{n}', secrets(check='signal', traceback='main', calls=False, at=[point(site, phase, n, act('sigint'))]), with_profile(OK_PROFILE))
    f('sigint-child-git', secrets(check='signal', traceback='git', calls=False, rules=[rule('git', 1, '', 'sigint', '0')]))
    f('no-yaml', secrets(check='layout', layout='no-yaml', reference=0, accept='PyYAML(2026-12-25)'), with_profile(INI))
    f('no-yaml-of-ref', secrets(theirs, check='layout', layout='no-yaml', reference=0, accept='PyYAML(2026-12-25)'), many)
    f('no-yaml-bad-profile', secrets(check='layout', layout='no-yaml', reference=20), with_profile('a: [\n'))
    f('no-yaml-without-profile', secrets(env=lambda w: {'PYTHONPATH': str(w.root / 'shadow')}), lambda w: w.write('shadow/yaml.py', "raise ImportError('none')\n") and None)
    f('sigchld', secrets(theirs, launch={'sigchld': 'ignore'}, sigchld={'old': {'git': 'ignore'}, 'new': {'git': 'default'}}), many)
