#!/usr/bin/env python3
"""機密指定の共通の部品(`core/src/s3d_profile/union.rs`)の固定の期待を、旧 `secret-profiles.py` から作る(#615)。

旧版のモジュールを読み込み、`ref_profile_backend`・`paths_from_yaml`・`hash_length`・`commit_ref`・`main` を直に呼ぶ。
git は起動せず、決めた答えに差し替える。S3D の側(`diff_snapshot/secret_profiles.rs`)の場面だけは、旧版を子として起動し、
決めた答えを返す偽の git(`secret_union_git.sh`)を呼ばせて、出力・文・呼び出しの順を取る。CI では流さない。旧版か場面を変えたら流し直す。
深い入れ子は、直に呼ぶと残りの段数が変わるので入れない(`recursion_cases.json` が受け持つ)。

使い方(リポジトリ直下。CPython 3.10.11・PyYAML 6.0.3):
  python3 -B native/ci/secret_union_cases.py --helper plugins/dev-workflow/skills/do-task/scripts/secret-profiles.py [--check]
"""
import argparse
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest import mock

import yaml

OUT = Path(__file__).resolve().parents[1] / 'crates/core/src/s3d_profile/union_cases.json'
A, B = '0123456789abcdef0123456789abcdef01234567', 'fedcba9876543210fedcba9876543210fedcba98'
LONG = '0123456789abcdef' * 4
PATH = b'.claude/project-profile.yml'
LIMIT = 1024 * 1024
BLANKS = {'space': b' ', 'tab': b'\t', 'lf': b'\n', 'cr': b'\r', 'vt': b'\x0b', 'ff': b'\x0c'}
# 空白に数えない物(NUL は ls-tree の答えでは項目の終わりになる)。
OTHERS = {'fs': b'\x1c', 'us': b'\x1f', 'nel': b'\x85', 'nbsp': b'\xa0', 'wide': '\u3000'.encode()}
KINDS = {
    '基準 profile の形式を確認できない': 'Listing', '基準 profile が通常ファイルでない': 'NotRegular',
    '基準 profile の大きさを確認できない': 'Size', '基準 profile の大きさが一致しない': 'Body',
}


def answers():
    """(名前, パス, git の答えの並び)。中身は、`b'#'` を並べる長さか、そのままの bytes。"""
    row = b'100644 blob ' + A.encode() + b'\t' + PATH + b'\0'
    head, tail = row.split(b'\t')
    size, body = b'3\n', b'abc'

    def listed(name, raw, path=PATH):
        return 'list-' + name, path, [raw, size, body]
    yield listed('good', row)
    yield listed('nothing', b'')
    yield listed('no-end', row[:-1])
    yield listed('only-end', b'\0')
    yield listed('two-ends', row + b'\0')
    yield listed('two-rows', row * 2)
    yield listed('end-inside', row.replace(b'blob', b'bl\0ob'))
    yield listed('end-first', b'\0' + row)
    yield listed('text', b'x')
    yield listed('no-tab', row.replace(b'\t', b' '))
    yield listed('two-tabs', head + b'\t\t' + tail)
    yield listed('tab-after', row[:-1] + b'\t\0')
    yield listed('tab-first', b'\t' + row)
    yield listed('empty-name', head + b'\t\0')
    yield listed('empty-fields', b'\t' + tail)
    for name, mode in (('755', b'100755'), ('600', b'100600'), ('664', b'100664'), ('link', b'120000'), ('commit', b'160000'), ('tree', b'040000'), ('short', b'10644'), ('seven', b'0100644'), ('plus', b'+100644')):
        yield listed('mode-' + name, row.replace(b'100644', mode))
    for kind in (b'tree', b'commit', b'tag', b'Blob', b'blobs', b'\xe3\x81\x82'):
        yield listed('kind-' + kind.hex(), row.replace(b'blob', kind))
    for name, oid in (('sha256', LONG), ('39', A[1:]), ('41', A + '0'), ('63', LONG[1:]), ('65', LONG + '0'), ('0', ''), ('80', A * 2), ('upper', A.upper()), ('one-upper', 'A' + A[1:]),
                      ('sha256-upper', LONG.upper()), ('g', 'g' + A[1:]), ('minus', '-' + A[1:]), ('wide', '０' * 40), ('not-utf8', '\udcff' * 40)):
        yield listed('oid-' + name, row.replace(A.encode(), oid.encode('utf-8', 'surrogateescape')))
    for name, path in (('other', PATH + b'x'), ('less', PATH[:-1]), ('upper', PATH.upper()), ('blank-before', b' ' + PATH), ('blank-after', PATH + b' '), ('quoted', b'"' + PATH + b'"')):
        yield listed('name-' + name, head + b'\t' + path + b'\0')
    for name, path in (('one', b'a'), ('below', b'x/y/' + PATH), ('blank', b' a b\x0b'), ('tab', b'a\tb'), ('not-utf8', b'\xff/\xfe')):
        yield listed('path-' + name, head + b'\t' + path + b'\0', path)
    yield listed('fields-more', row.replace(b' blob', b' x blob'))
    yield listed('fields-after', row.replace(b'\t', b' 12\t'))
    yield listed('fields-less', row.replace(b'blob ', b''))
    for name, blank in {**BLANKS, **OTHERS}.items():
        if name != 'tab':
            yield listed('blank-between-' + name, row.replace(b' ', blank))
            yield listed('blank-around-' + name, blank + head + blank + b'\t' + tail)
            yield listed('blank-twice-' + name, row.replace(b' ', b' ' + blank))

    def sized(name, raw, content=body):
        return 'size-' + name, PATH, [row, raw, content]
    for name, raw in (('plain', b'3'), ('none', b''), ('blanks', b' \t\n\r\x0b\x0c'), ('word', b'x'), ('minus', b'-3'), ('plus', b'+3'), ('point', b'3.0'), ('hex', b'0x3'), ('under', b'0_3'), ('two', b'3 3'),
                      ('ten', b'0000000003'), ('eleven', b'00000000003'), ('ten-nines', b'9999999999'), ('eleven-nines', b'99999999999'), ('ten-blanks', b' 0000000003\n'), ('less', b'2'), ('more', b'4'),
                      ('end', b'3\0'), ('wide', '３'.encode()), ('arabic', b'\xd9\xa3'), ('not-utf8', b'\xff'), ('superscript', b'\xb3')):
        yield sized(name, raw)
    for name, blank in {**BLANKS, **OTHERS}.items():
        yield sized('blank-' + name, blank + b'3' + blank)
        yield sized('blank-inside-' + name, b'0' + blank + b'3')
    for number in (LIMIT - 1, LIMIT, LIMIT + 1, LIMIT * 2, 2 ** 32, 2 ** 32 + 3):
        yield sized(str(number), b'%d\n' % number, number if number <= LIMIT + 1 else body)
    yield sized('0-empty', b'0\n', b'')
    yield sized('0-body', b'0\n', b'x')
    yield sized('3-empty', b'3\n', b'')
    yield sized('limit-less-body', b'%d' % LIMIT, LIMIT - 1)
    yield sized('limit-more-body', b'%d' % LIMIT, LIMIT + 1)
    yield sized('body-any', b'4', b'\0\xff\n\0')
    for count, name in enumerate(('list', 'size', 'body')):
        yield 'fails-' + name, PATH, [row, size, body][:count]


class Failed(Exception):
    """差し替えた git の失敗。"""


def content(answer):
    return b'#' * answer if isinstance(answer, int) else answer


def read_ref(old, path, given):
    """旧版の `ref_profile_backend` の結果と、問い合わせた引数の並び。"""
    asked, rest = [], iter(given)

    def backend(*args):
        asked.append([(arg if isinstance(arg, bytes) else arg.encode()).hex() for arg in args])
        for answer in rest:
            return content(answer)
        raise Failed
    try:
        oid, raw = old.ref_profile_backend(backend, B, path)
        result = {'none': True} if raw is None else {'oid': oid, 'size': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}
    except Failed:
        result = {'error': 'Backend'}
    except old.ProfileError as error:
        result = {'error': KINDS[str(error)]}
    return {'answers': [{'fill': answer} if isinstance(answer, int) else answer.hex() for answer in given], 'path': path.hex(), 'asked': asked, 'result': result}


def points(values):
    return [[ord(char) for char in value] for value in values]


PROFILES = (
    '', '# x\n', 'null\n', '~\n', '[]\n', '[a]\n', 'x\n', '1\n', 'a: 1\n', '{}\n', 'secret_paths:\n', 'secret_paths: ~\n', 'secret_paths: []\n', 'secret_paths: {}\n', 'secret_paths: a\n', 'secret_paths: 1\n',
    'secret_paths: [b, a, b]\n', 'secret_paths: [.env, x]\n', 'secret_paths: [1]\n', 'secret_paths: [yes]\n', 'secret_paths: ["yes", \'1\']\n', 'secret_paths: [~]\n', 'secret_paths: [2026-01-01]\n', 'secret_paths: [1.5]\n',
    'secret_paths: [[a]]\n', 'secret_paths: [a, {b: c}]\n', 'secret_paths:\n- keys/**\n- "鍵/*"\n', 'secret_paths: [""]\n', 'secret_paths: [/]\n', 'secret_paths: [///]\n', 'secret_paths: [a//b]\n', 'secret_paths: [/a, b/]\n',
    *(f'secret_paths: ["a\\x{code:02x}b"]\n' for code in (0, 9, 10, 31, 32, 126, 127, 128, 160)), *(f'secret_paths: ["a\\x{ord(char):02x}b"]\n' for char in '\'"`$[]{}!*?()|\\'),
    'secret_paths: ["\\uD800"]\n', 'secret_paths: ["\\uDC00x"]\n', 'secret_paths: ["\\U0001F511"]\n', 'secret_paths: [😀]\n', 'secret_paths: [a]\nsecret_paths: [b]\n', 'x: {secret_paths: [a], secret_paths: [b]}\n',
    'a: 1\na: 2\nsecret_paths: [c]\n', 'x: &a {secret_paths: [k]}\n<<: *a\n', 'x: &a {secret_paths: [k]}\n<<: *a\nsecret_paths: [own]\n', 'l: &l [k]\nsecret_paths: *l\n', 'secret_paths: *none\n', 'secret_paths: [\n', 'a:\n\t- b\n',
    'a: 1\n---\nb: 2\n', '!!python/object/apply:os.system ["x"]\n', 'secret_paths: !!set {a}\n', '\ufeffsecret_paths: [k]\n', 'secret_paths:\r\n  - k\r\n', 'secret_paths: [a b, " c", "d "]\n', 'secret_paths: ["\\x20"]\n',
    'secret_paths: [' + 'a' * 5000 + ']\n', 'x: ' + '1' * 4300 + '\n', 'x: ' + '1' * 4301 + '\n', b'secret_paths: [\xff]\n', b'secret_paths: [\xed\xa0\x80]\n', 'secret_paths: [k]\n'.encode('utf-16'), b'a: "\0"\n',
)


def patterns(old, raw):
    try:
        result = {'values': points(old.paths_from_yaml(raw, '現在'))}
    except old.ProfileError as error:
        result = {'error': str(error).removeprefix('現在 ')}
    return {'raw': raw.hex(), 'result': result}


def width(old, raw):
    with mock.patch.object(old, 'git', lambda *_: raw):
        try:
            result = old.hash_length('.')
        except old.ProfileError:
            result = None
    return {'raw': raw.hex(), 'width': result}


def oid(old, text, size):
    """`commit_ref` が、形の検査を通すか。後の 2 回の問い合わせには、通る答えを返す。"""
    with mock.patch.object(old, 'git', lambda _cwd, command, *_: b'' if command == 'hash-object' else text.encode()):
        try:
            result = old.commit_ref('.', text, size) == text
        except old.ProfileError:
            result = False
    return {'text': text, 'width': size, 'oid': result}


def union(old, current, refs):
    """`main` の出力。今の profile と ref ごとの中身(`None` は無い)を差し替える。"""
    names = [f'{number:040x}' for number in range(len(refs))]
    found = dict(zip(names, refs))
    out = io.TextIOWrapper(io.BytesIO(), encoding='utf-8')
    argv = ['secret-profiles.py', '--cwd', '.', *(word for name in names for word in ('--ref', name))]
    with mock.patch.multiple(old, hash_length=lambda _: 40, commit_ref=lambda _cwd, ref, _length: ref, current_profile=lambda _: current, ref_profile=lambda _cwd, ref: found[ref]), \
            mock.patch.object(sys, 'argv', argv), contextlib.redirect_stdout(out):
        if old.main() != 0:
            raise SystemExit('和集合の場面が、旧版で通らない')
    values = out.buffer.getvalue().decode().split('\0')[:-1]
    given = [[] if raw is None else old.paths_from_yaml(raw, '') for raw in (current, *refs)]
    return {'given': [points(values) for values in given], 'union': points(values)}


UNIONS = (
    (None, []), (b'', []), (b'secret_paths: [a, a, b, a]', []), (b'secret_paths: [.dev.vars, z, .env]', []), (b'secret_paths: [b]', [b'secret_paths: [c, b]', b'secret_paths: [a, c]']),
    (None, [None, b'secret_paths: [b, a]', b'secret_paths: [a, b]']), (b'secret_paths: [A, a, "a ", " a", a/, /a]', [b'secret_paths: [a, A]']),
    ('secret_paths: ["\\u00e9", "e\\u0301"]'.encode(), ['secret_paths: [é, 鍵]'.encode(), 'secret_paths: [鍵, é]'.encode()]), (b'a: 1', [b'secret_paths: []', b'secret_paths: [.env.*, .env.x]']),
    (b'secret_paths: [%s]' % b', '.join(b'k%d' % (n % 90) for n in range(200)), [b'secret_paths: [%s]' % b', '.join(b'k%d' % n for n in range(120, 60, -1))]),
)


TREE = '4b825dc642cb6eb9a060e54bf8d69288fbee4904'
C = '00112233445566778899aabbccddeeff00112233'
FORMAT, EMPTY = 'rev-parse --show-object-format', 'hash-object -t tree /dev/null'


def commit_of(ref): return f'rev-parse --verify --quiet {ref}^{{commit}}'


def listing_of(ref): return f'ls-tree -z {ref} -- {PATH.decode()}'


def snapshots():
    """(名前, 今の profile, ref の並び, git の答え)。答えの無い呼び出しは失敗する。"""
    def scene(name, current, commits, refs=None, change=None):
        given = {FORMAT: b'sha1\n', EMPTY: TREE.encode() + b'\n'}
        for ref, raw in commits.items():
            blob = hashlib.sha1(ref.encode()).hexdigest()
            given[commit_of(ref)] = ref.encode() + b'\n'
            given[listing_of(ref)] = b'' if raw is None else b'100644 blob %s\t%s\0' % (blob.encode(), PATH)
            if raw is not None:
                given |= {f'cat-file -s {blob}': b'%d\n' % len(raw), f'cat-file blob {blob}': raw}
        given |= change or {}
        return name, current, list(commits) if refs is None else refs, {key: raw for key, raw in given.items() if raw is not None}
    one, two = b'secret_paths: [b, a, .env]\n', b'secret_paths: [c, a, "\xe9\x8d\xb5/**", b]\n'
    blob = hashlib.sha1(A.encode()).hexdigest()
    row, size, body = b'100644 blob %s\t%s\0' % (blob.encode(), PATH), f'cat-file -s {blob}', f'cat-file blob {blob}'
    yield scene('one', None, {A: one})
    yield scene('now', b'secret_paths: [n, b, n]\n', {A: one})
    yield scene('order', None, {A: one, B: two})
    yield scene('order-back', None, {B: two, A: one})
    yield scene('three', b'secret_paths: [z]\n', {A: one, B: None, C: two})
    yield scene('same-ref', None, {A: one}, [A, A])
    yield scene('nothing', None, {A: None})
    yield scene('empty-tree', None, {A: one}, [TREE, A, TREE])
    yield scene('only-empty-tree', b'secret_paths: [n]\n', {}, [TREE])
    yield scene('sha256', None, {LONG: one}, change={FORMAT: b'sha256\n'})
    yield scene('sha256-short-ref', None, {A: one}, change={FORMAT: b'sha256\n'})
    yield scene('sha1-long-ref', None, {LONG: one})
    for name, raw in (('blanks', b' \t\r\x0b\x0csha1\x0b\n'), ('md5', b'md5\n'), ('none', b''), ('upper', b'SHA1\n'), ('nel', b'sha1\x85'), ('fails', None)):
        yield scene('format-' + name, None, {A: one}, change={FORMAT: raw})
    for name, ref in (('upper', A.upper()), ('less', A[1:]), ('ten', A[:10]), ('more', A + '0'), ('word', 'HEAD'), ('g', 'g' + A[1:])):
        yield scene('ref-' + name, None, {ref: one})
    yield scene('ref-second-upper', None, {A: one, B.upper(): two})
    for name, raw in (('other', B.encode()), ('blanks', b'\x0b' + A.encode() + b' \n'), ('none', b''), ('fails', None)):
        yield scene('commit-' + name, None, {A: one}, change={commit_of(A): raw})
    yield scene('empty-tree-fails', None, {A: one}, change={EMPTY: None})
    yield scene('empty-tree-blanks', None, {A: one}, change={EMPTY: b'\x0b' + A.encode() + b'\x0c'})
    for name, raw in (('fails', None), ('no-end', row[:-1]), ('only-end', b'\0'), ('two-rows', row * 2), ('two-ends', row + b'\0'), ('no-tab', row.replace(b'\t', b' ')), ('executable', row.replace(b'100644', b'100755')),
                      ('link', row.replace(b'100644', b'120000')), ('commit', row.replace(b'100644 blob', b'160000 commit')), ('mode', row.replace(b'100644', b'100600')), ('kind', row.replace(b'blob', b'tree')),
                      ('path', row.replace(b'.yml', b'.yaml')), ('more-fields', row.replace(b' blob', b' x blob')), ('vt', row.replace(b' ', b'\x0b')), ('ff', row.replace(b' ', b' \x0c')), ('nbsp', row.replace(b' ', b'\xa0')),
                      ('upper', row.replace(blob.encode(), blob.upper().encode())), ('less', row.replace(blob.encode(), blob[1:].encode())), ('more', row.replace(blob.encode(), blob.encode() + b'0'))):
        yield scene('list-' + name, None, {A: one}, change={listing_of(A): raw})
    length = b'%d' % len(one)
    for name, raw in (('fails', None), ('blanks', b'\x0b\t' + length + b'\x0b\n'), ('ten', length.zfill(10)), ('eleven', length.zfill(11)), ('less', b'%d' % (len(one) - 1)), ('more', b'%d' % (len(one) + 1)),
                      ('limit', b'%d' % LIMIT), ('over', b'%d' % (LIMIT + 1)), ('none', b''), ('minus', b'-' + length), ('under', b'2_7'), ('wide', '27'.translate({50: 0xff12, 55: 0xff17}).encode())):
        yield scene('size-' + name, None, {A: one}, change={size: raw})
    yield scene('body-fails', None, {A: one}, change={body: None})
    yield scene('body-less', None, {A: one}, change={body: one[:-1]})
    yield scene('body-more', None, {A: one}, change={body: one + b'\n'})
    # 失敗の順: 今の profile が先で、ref は並びの順。前が読めなければ、次は問い合わせない。
    yield scene('bad-now', b'- a\n', {A: one})
    yield scene('bad-now-and-ref', b'secret_paths: [1]\n', {A: b'x'})
    yield scene('bad-first', None, {A: b'secret_paths: [a//b]\n', B: two})
    yield scene('bad-second', None, {A: one, B: b'secret_paths: [\n'})
    # UTF-8 にできない値の失敗は、全部を読んだ後に、和集合の順で最初の 1 つに出る。
    yield scene('surrogate-now', b'secret_paths: [n, "a\\uD800"]\n', {A: b'secret_paths: ["\\uDC00"]\n'})
    yield scene('surrogate-order', None, {A: b'secret_paths: [b, "xy\\uDFFF"]\n', B: b'secret_paths: ["\\uD801", "xy\\uDFFF"]\n'})
    yield scene('surrogate-order-back', None, {B: b'secret_paths: ["\\uD801", "xy\\uDFFF"]\n', A: b'secret_paths: [b, "xy\\uDFFF"]\n'})
    yield scene('surrogate-repeats', b'secret_paths: ["k\\uD800", "k\\uD800"]\n', {A: b'secret_paths: ["k\\uD800"]\n'})
    yield scene('surrogate-then-bad', b'secret_paths: ["\\uD800"]\n', {A: b'- a\n'})


def snapshot(helper, current, refs, given):
    """旧版を子として起動した結果。例外の表示(終了値 1)は、場所の入らない最後の行だけにする。"""
    with tempfile.TemporaryDirectory(prefix='secret-union-') as name:
        root = Path(name)
        (root / 'answers').mkdir()
        (root / 'repo').mkdir()
        (root / 'git').symlink_to(Path(__file__).resolve().with_name('secret_union_git.sh'))
        for key, raw in given.items():
            (root / 'answers' / key.replace('/', '_')).write_bytes(raw)
        if current is not None:
            (root / 'repo/.claude').mkdir()
            (root / 'repo' / PATH.decode()).write_bytes(current)
        argv = [sys.executable, '-B', str(helper), '--cwd', str(root / 'repo'), *(word for ref in refs for word in ('--ref', ref))]
        env = {'PATH': f'{root}:{os.defpath}', 'LC_ALL': 'C.UTF-8'}
        done = subprocess.run(argv, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
        error = done.stderr.decode()
        if done.returncode not in (0, 20) and not (done.returncode == 1 and 'UnicodeEncodeError' in error):
            raise SystemExit(f'S3D の場面で、旧版が考えていない終わり方をした: {done.returncode} {error}')
        return {
            'current': None if current is None else current.hex(), 'refs': refs, 'answers': {key: raw.hex() for key, raw in given.items()}, 'code': done.returncode, 'stdout': done.stdout.hex(),
            'stderr': error.splitlines(True)[-1] if done.returncode == 1 else error, 'asked': (root / 'asked').read_text().splitlines(),
        }


def fixture(helper):
    if sys.version_info[:3] != (3, 10, 11) or yaml.__version__ != '6.0.3':
        raise SystemExit('CPython 3.10.11 と PyYAML 6.0.3 で流してください')
    spec = importlib.util.spec_from_file_location('old_secret_profiles', helper)
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)
    refs = {}
    for name, path, given in answers():
        if name in refs:
            raise SystemExit(f'場面の名前が重なっている: {name}')
        refs[name] = read_ref(old, path, given)
    whole = {}
    for name, *given in snapshots():
        if name in whole:
            raise SystemExit(f'場面の名前が重なっている: {name}')
        whole[name] = snapshot(helper, *given)
    formats = [b'sha1', b'sha256', b'', b'sha', b'sha11', b'SHA1', b'md5', b'sha512', b'sha1 sha256', b'sha1\0', '\u3000sha1'.encode(), *(blank + kind + blank for blank in (*BLANKS.values(), *OTHERS.values()) for kind in (b'sha1', b'sha256'))]
    texts = [A, LONG, A[1:], A + '0', LONG[1:], LONG + '0', '', 'HEAD', A.upper(), 'A' + A[1:], A[:-1] + 'g', A[:-1] + 'F', A[:-1] + '/', A[:-1] + ':', A[:-1] + '`', A + '\n', A[1:] + '\n', ' ' + A[1:], '-' + A[1:], '０' * 40, 'é' * 20, 'é' * 40, '0' * 40, '0' * 64]
    return {
        'python': '3.10.11', 'pyyaml': yaml.__version__, 'helper_sha256': hashlib.sha256(helper.read_bytes()).hexdigest(), 'ref': B,
        'defaults': points(old.DEFAULT_PATHS), 'widths': [width(old, raw) for raw in formats], 'oids': [oid(old, text, size) for text in texts for size in (40, 64)],
        'refs': refs, 'patterns': [patterns(old, raw if isinstance(raw, bytes) else raw.encode()) for raw in PROFILES], 'unions': [union(old, *given) for given in UNIONS], 'snapshots': whole,
    }


def dump(data):
    """1 場面を 1 行にする。"""
    lines = []
    for key, value in data.items():
        if isinstance(value, (list, dict)) and key != 'defaults':
            rows = [json.dumps(row) for row in value] if isinstance(value, list) else [f'{json.dumps(name)}: {json.dumps(row)}' for name, row in value.items()]
            opened, closed = '[]' if isinstance(value, list) else '{}'
            lines.append(f'{json.dumps(key)}: {opened}\n' + ',\n'.join(rows) + f'\n{closed}')
        else:
            lines.append(f'{json.dumps(key)}: {json.dumps(value)}')
    return '{\n' + ',\n'.join(lines) + '\n}\n'


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--helper', required=True, type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    data = fixture(args.helper.resolve())
    if args.check:
        if OUT.read_text(encoding='utf-8') != dump(data):
            raise SystemExit('固定の期待が、旧版から作った物と違う')
    else:
        OUT.write_text(dump(data), encoding='utf-8')
    print('機密指定の固定の期待: ' + '・'.join(f'{key} {len(value)} 件' for key, value in data.items() if key in ('widths', 'oids', 'refs', 'patterns', 'unions', 'snapshots')))


if __name__ == '__main__':
    main()
