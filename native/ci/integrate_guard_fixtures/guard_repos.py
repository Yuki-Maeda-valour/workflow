"""R4M の比較の、使い捨てのリポジトリの原本。

commit の並びは `git fast-import` で 1 回で作る(場面ごとに `git commit` を何回も起動しない)。番号は `oids.json` に控える。
"""
import json
import os

from guard_harness import remove

IDENTITY = b'tester <tester@example.invalid> 1767225600 +0000'
SECRET_TEXT = 'TOKEN=never-shown\n'
LINES = [f'line{number:02d}' for number in range(1, 31)]


def text(changes=None):
    """30 行のファイル。`changes` は {行の番号: 中身}。"""
    return ''.join((changes or {}).get(number, line) + '\n' for number, line in enumerate(LINES, 1))


BASE = {'a.txt': 'a\n', 'f.txt': text(), 'run.sh': ('100755', '#!/bin/sh\n'), 'link': ('120000', 'a.txt'), 'bin.dat': b'\x00\x01base', 'sub/old.txt': 'old\n',
        'sub/deep/x.txt': 'x\n', '.gitignore': '*.log\n', '.env.local': SECRET_TEXT, 'conf/secret.ini': SECRET_TEXT, 'version.txt': '1\n'}
WORK = {'work.txt': 'work\n', 'f.txt': text({2: 'work 2'})}
THEIRS = {'their.txt': 'their\n', 'f.txt': text({25: 'their 25'}), 'version.txt': '2\n'}
MERGED = {'work.txt': 'work\n', 'their.txt': 'their\n', 'f.txt': text({2: 'work 2', 25: 'their 25'}), 'version.txt': '2\n'}


def edited(files, changes):
    out = dict(files)
    for name, value in changes.items():
        if value is None:
            del out[name]
        else:
            out[name] = value
    return out


def quoted(name):
    raw = name if isinstance(name, bytes) else os.fsencode(name)
    return b'"' + b''.join(b'\\%03o' % byte if byte < 33 or byte > 126 or byte in b'"\\' else bytes([byte]) for byte in raw) + b'"'


def stream(commits):
    """(名前, 参照か None, 親の名前の一覧, ファイル) の並びを、`git fast-import` の入力にする。"""
    out, marks = [], {}
    for index, (name, ref, parents, files) in enumerate(commits, 1):
        marks[name] = index
        out.append(b'commit %s\nmark :%d\ncommitter %s\ndata %d\n%s\n' % ((ref or 'refs/heads/made-' + name).encode(), index, IDENTITY, len(name.encode()), name.encode()))
        out += [b'%s :%d\n' % (b'merge' if number else b'from', marks[parent]) for number, parent in enumerate(parents)]
        out.append(b'deleteall\n')
        for path, value in files.items():
            mode, data = value if isinstance(value, tuple) else ('100644', value)
            data = data if isinstance(data, bytes) else data.encode('utf-8', 'surrogateescape')
            if mode == '160000':
                out.append(b'M 160000 %s %s\n' % (data, quoted(path)))
            else:
                out.append(b'M %s inline %s\ndata %d\n%s\n' % (mode.encode(), quoted(path), len(data), data))
        out.append(b'\n')
    return b''.join(out), marks


def graph(w, commits, checkout='merged', algorithm=None):
    """リポジトリを作り直し、`checkout` の commit を `task/x` に取り出す。"""
    remove(w.repo)
    w.home.mkdir(exist_ok=True)
    w.repo.mkdir()
    w.git('init', '-q', '-b', 'task/x', '--template=', *([f'--object-format={algorithm}'] if algorithm else []))
    data, marks = stream(commits)
    # 1 つ前の commit と同じ参照を使うと親が付くので、commit ごとに別の参照へ入れる。
    done = w.git('fast-import', '--quiet', '--force', f'--export-marks={w.slot.base / "marks"}', input=data)
    assert not done
    numbers = dict(line.split() for line in (w.slot.base / 'marks').read_text().splitlines())
    oids = {name: numbers[f':{index}'] for name, index in marks.items()}
    w.write('oids.json', json.dumps(oids))
    if checkout is not None:
        w.git('update-ref', 'refs/heads/task/x', oids[checkout])
        w.git('reset', '-q', '--hard')
    return oids


def ancestors(commits, name):
    """`name` と、その祖先だけの並び。"""
    parents, wanted = {item[0]: item[2] for item in commits}, set()
    pending = [name]
    while pending:
        item = pending.pop()
        if item not in wanted:
            wanted.add(item)
            pending += parents[item]
    return [item for item in commits if item[0] in wanted]


def merging(w, commits, base='main', known='base', algorithm=None):
    """`merge` の前の形: 作業のリポジトリは `work` までだけを持ち、手元の裸の origin の `base` が `theirs` を指す。

    取り込み先の参照は、前に取ったときの `known` を指している(None なら無い)。
    """
    more = [f'--object-format={algorithm}'] if algorithm else []
    origin = w.root / 'origin.git'
    remove(origin)
    w.home.mkdir(exist_ok=True)
    w.git('init', '-q', '--bare', '-b', 'main', '--template=', *more, str(origin), cwd=w.root)
    data, marks = stream(commits)
    w.git('fast-import', '--quiet', '--force', f'--export-marks={w.slot.base / "marks"}', input=data, cwd=origin)
    numbers = dict(line.split() for line in (w.slot.base / 'marks').read_text().split('\n')[:-1])
    oids = {name: numbers[f':{index}'] for name, index in marks.items()}
    w.git('update-ref', os.fsencode(f'refs/heads/{base}'), oids['theirs'], cwd=origin)
    own = graph(w, ancestors(commits, 'work'), checkout='work', algorithm=algorithm)
    assert all(oids[name] == value for name, value in own.items())
    w.write('oids.json', json.dumps(oids))
    if known is not None:
        w.git('update-ref', os.fsencode(f'refs/remotes/origin/{base}'), oids[known])
    with open(w.repo / '.git/config', 'a', encoding='utf-8') as config:
        config.write(f'[remote "origin"]\n\turl = {origin}\n\tfetch = +refs/heads/*:refs/remotes/origin/*\n')
    return oids


def forked(work, theirs, base=None):
    """基準・作業・取り込み先の 3 つの commit。どれも、親からの違いで書く。"""
    start = edited(BASE, base or {})
    return [('base', None, [], start), ('work', None, ['base'], edited(start, work)), ('theirs', None, ['base'], edited(start, theirs))]


def crossed(work=None, theirs=None, one=None, two=None, base=None):
    """共通の祖先が 2 つの形。"""
    start = edited(BASE, base or {})
    first, second = {'one.txt': '1\n', **(one or {})}, {'two.txt': '2\n', **(two or {})}
    both = edited(edited(start, first), {**second, **{name: None for name, value in first.items() if value is None and name not in second}})
    return [('base', None, [], start), ('one', None, ['base'], edited(start, first)), ('two', None, ['base'], edited(start, second)),
            ('work', None, ['one', 'two'], edited(both, {'work.txt': 'work\n', **(work or {})})), ('theirs', None, ['two', 'one'], edited(both, {'their.txt': 'their\n', **(theirs or {})}))]


CONFLICT = ({'f.txt': text({10: 'mine'}), 'work.txt': 'work\n'}, {'f.txt': text({10: 'theirs'}), 'their.txt': 'their\n'})
NEAR = ({'f.txt': text({15: 'mine 15'})}, {'f.txt': text({17: 'theirs 17'})})


def stop_for_review(w):
    """旧版の `merge` を流し、レビューが要る形で止まった結果を `merge.json` に置く。"""
    w.write('merge.json', w.prepared(w.merge(), 3))


def solve(w):
    """衝突を解いて、ステージする。"""
    w.write('repo/f.txt', text({10: 'solved'}))
    w.git('add', 'f.txt')


def triple(work=WORK, theirs=THEIRS, merged=MERGED, base=BASE, parents=('work', 'theirs')):
    """基準・作業・取り込み先・取り込みの後の 4 つの commit。"""
    return [('base', None, [], base), ('work', None, ['base'], edited(base, work)), ('theirs', None, ['base'], edited(base, theirs)),
            ('merged', None, list(parents), edited(base, merged))]


def build_merged(w):
    graph(w, triple())


def build_sha256(w):
    graph(w, triple(), algorithm='sha256')


def templates():
    return {'merged': (None, build_merged), 'sha256': (None, build_sha256),
            'merge': (None, lambda w: merging(w, forked(WORK, THEIRS))), 'merge-sha256': (None, lambda w: merging(w, forked(WORK, THEIRS), algorithm='sha256')),
            'conflict': (None, lambda w: merging(w, forked(*CONFLICT))), 'near': (None, lambda w: merging(w, forked(*NEAR))), 'crossed': (None, lambda w: merging(w, crossed())),
            'stopped': ('conflict', stop_for_review), 'solved': ('stopped', solve), 'stopped-near': ('near', stop_for_review), 'stopped-crossed': ('crossed', stop_for_review)}


def previous(w, globs=(), eres=(), **changes):
    """`exclude` に渡す、前の結果の JSON。`changes` の値が None の欄は消す。"""
    data = {'reviewed_sha': w.oid('work'), 'base_sha': w.oid('theirs'), 'exclude_globs': list(globs), 'exclude_ere': list(eres), **changes}
    w.write('previous.json', json.dumps({key: value for key, value in data.items() if value is not None}))


def baseline(w, **changes):
    """`worktree` に渡す、基準の JSON。"""
    from guard_harness import EXCLUDE
    data = {'head': w.oid('merged'), 'exclude_ere': [EXCLUDE], 'untracked': [], **changes}
    w.write('baseline.json', json.dumps({key: value for key, value in data.items() if value is not None}))
