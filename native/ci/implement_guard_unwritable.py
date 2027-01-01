"""作業用の置き場所に書けなくなったときの、旧版と Rust の比較(#596)。check_implement_guard_take.py の群の 1 つ。

git の k 回目の起動の直前に、作業用のフォルダ(.work・.work-*)の権限を 0500 にして、旧版と Rust を 1 地点ずつ
並べる。k は 1 から、起動の数まで全部。書けないので片付けの削除もできず、作業用の物が残る。

そろえるのは、残った `config-stream-<番号>-<pid>` の種類(旧版は普通のファイル、Rust は FIFO)と、git に渡す環境を作る補助の
一時のフォルダの名前(Rust の `git-env.d` にそろえる)だけ。
そろえた地点の数は固定し、旧版のファイルの中身が空か数字だけであることも確かめる。ほかの残り方の違いは、#596 より前の
旧版との間にもあった物で、地点ごとに固定する(unwritable.json)。終了値と標準出力は、全部の地点で同じでなければならない。
"""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import stat
import time

SUBS = ('take', 'config-check', 'compare')
STREAM_POINTS = {'take': 7, 'config-check': 4, 'compare': 4}     # config-stream の種類をそろえる地点の数
STREAM = re.compile(r'(?:^|/)config-stream-\d+-<pid>$')
HELPER = re.compile(rb'(/\.work(?:-<n>)?/)tmp\.[A-Za-z0-9]{10}(?=/|$)')     # 旧版の補助の一時のフォルダ。Rust は名前を固定する
SIZE_ONLY = re.compile(rb'(?:\d+\n)?')
KINDS = {stat.S_IFIFO: 'fifo', stat.S_IFREG: 'file', stat.S_IFDIR: 'dir', stat.S_IFLNK: 'link'}
FAKE_GIT = '''#!/bin/sh
read -r n <{side}/count; n=$((n+1)); echo "$n" >{side}/count
read -r k <{side}/at
[ "$n" != "$k" ] || {{ : >{side}/hit; /bin/chmod 0500 {place}/guard-*/.work*; }}
unset n k
exec {real} "$@"
'''


def reopen(place):
    """0500 にしたフォルダを、読んで消せるように戻す。"""
    for current, dirs, _ in os.walk(place):
        for name in dirs:
            path = os.path.join(current, name)
            if not os.path.islink(path):
                os.chmod(path, stat.S_IMODE(os.lstat(path).st_mode) | 0o700)


def listing(place):
    """置き場の中の物の {名前: (種類, 権限, 中身)}。毎回変わる名前と番号はそろえる。"""
    ids = []
    for guard in place.glob('guard-*'):
        info = guard.stat()
        ids += [(b'%d:%d' % (info.st_dev, info.st_ino), b'<id>'), (b'\t%d\n' % info.st_ino, b'\t<ino>\n')]

    def plain(data):
        for old, new in ids:
            data = data.replace(old, new)
        data = re.sub(rb'(guard|owner)-[A-Za-z0-9]{6}', rb'\1-<n>', data)
        data = re.sub(rb'\.work-[A-Za-z0-9]{6}', b'.work-<n>', data)
        data = HELPER.sub(rb'\1git-env.d', data)
        return re.sub(rb'(config-stream-\d+-)\d+', rb'\1<pid>', data)
    out = {}
    for path in sorted(place.rglob('*')):
        info = path.lstat()
        kind = KINDS.get(stat.S_IFMT(info.st_mode), 'other')
        data = path.read_bytes() if kind == 'file' else os.fsencode(os.readlink(path)) if kind == 'link' else b''
        out[plain(os.fsencode(str(path.relative_to(place)))).decode()] = (kind, stat.S_IMODE(info.st_mode), plain(data))
    return out


def judge_point(old, new):
    """(そろえた config-stream の数, 残った違い, 問題)。old・new は {'rc','out','files'}。"""
    problems = [f'{label}が違う: 旧 {old[key]!r}・Rust {new[key]!r}'
                for key, label in (('rc', '終了値'), ('out', '標準出力')) if old[key] != new[key]]
    aligned, rest = 0, {}
    for name in sorted({*old['files'], *new['files']}):
        a, b = old['files'].get(name), new['files'].get(name)
        if a == b:
            continue
        if a and b and STREAM.search(name) and (a[0], b[0]) == ('file', 'fifo') and a[1] == b[1]:
            if SIZE_ONLY.fullmatch(a[2]):
                aligned += 1
            else:
                problems.append(f'旧版の {name} の中身が、空でも数字だけでもない')
            continue
        rest[name] = [a[0] if a else None, b[0] if b else None]
    return aligned, rest, problems


def missed(sub, at, old, new):
    """その回の git まで進まなかった側。進まなければ、書けなくした後を比べたことにならない。"""
    return [f'書けない/{sub}/git {at}: {label}が、この回の git を起動しなかった'
            for label, side in (('旧版', old), ('Rust', new)) if not side['hit']]


def measure(T, base, sub):
    """sub の全部の地点を流して、固定と同じ形の結果と、問題を返す。"""
    base.mkdir(parents=True)
    world = T.layout_clean(base / 'w')
    place = world.xdg / 'dev-workflow'
    side = base / 'side'
    side.mkdir()
    git = side / 'git'
    git.write_text(FAKE_GIT.format(side=side, place=place, real=shutil.which('git')))
    git.chmod(0o755)
    observer = T.OBS.Observer(base / 'watch', real={'git': str(git)})
    world.path_prefix = [str(observer.bin)]
    # /etc/gitconfig の有無は機械で違い、あると git の起動が 1 回増える。機械の物は読ませない(無いファイルを指す)。
    env = T.side_env(world, {'GIT_CONFIG_SYSTEM': str(base / 'no-system.cfg')})

    def once(legacy, at, argv, record):
        for guard in place.iterdir() if place.is_dir() else ():
            if record is None:
                reopen(place)
                if guard.is_dir():
                    T.A.make_writable(str(guard))
                    shutil.rmtree(guard)
                else:
                    guard.unlink()
        if record is not None:
            reopen(place)
            for work in Path(record).glob('.work-*'):
                shutil.rmtree(work)
        (side / 'count').write_text('0\n')
        (side / 'at').write_text(f'{at}\n')
        (side / 'hit').unlink(missing_ok=True)
        run = T.run_take(world, legacy, observer, env_entries=env, argv=argv)
        reopen(place)
        out, _ = T.text_of(run.result, run)
        return {'rc': run.result.code, 'out': out, 'files': listing(place), 'hit': (side / 'hit').exists(),
                'gits': int((side / 'count').read_text()), 'result': run.result}
    argv = record = None
    if sub != 'take':
        fields = T.stdout_fields(once(True, 0, None, None)['result'])
        argv = T.reader_argv(sub, world, fields, ['0'] if sub == 'compare' else [])
        record = argv[argv.index('--state') + 1]
    count = [once(legacy, 0, argv, record)['gits'] for legacy in (True, False)]
    got = {'gits': count, 'points': []}
    problems = [] if count[0] == count[1] else [f'書けない/{sub}: git の起動の数が、旧版 {count[0]}・Rust {count[1]}']
    for at in range(1, max(count) + 1):
        old, new = (once(legacy, at, argv, record) for legacy in (True, False))
        problems += missed(sub, at, old, new)
        aligned, rest, found = judge_point(old, new)
        problems += [f'書けない/{sub}/git {at}: {text}' for text in found]
        got['points'].append({'at': at, 'rc': old['rc'], 'stream': aligned, 'rest': rest})
    return got, problems


def judge_fixed(sub, got, want):
    """固定した地点・件数との違い。"""
    points = sum(p['stream'] > 0 for p in got['points'])
    if points != STREAM_POINTS[sub]:
        return [f'書けない/{sub}: config-stream の種類をそろえた地点が {points}(固定 {STREAM_POINTS[sub]})']
    if got == want:
        return []
    if got['gits'] != want['gits']:
        return [f'書けない/{sub}: git の起動の数が固定と違う: {got["gits"]}(固定 {want["gits"]})']
    pairs = {p['at']: p for p in want['points']}
    wrong = [p for p in got['points'] if pairs.pop(p['at'], None) != p]
    return [f'書けない/{sub}: 残る物の違いが固定と違う: {wrong}・無くなった地点 {sorted(pairs)}']


def run(T, root, outcome, fixed):
    started = time.monotonic()
    want = json.loads(Path(fixed).read_text())['subs']
    table = {}
    with ThreadPoolExecutor(len(SUBS)) as pool:     # 3 つの世界は別なので、並べて流せる
        results = list(pool.map(lambda sub: measure(T, Path(root) / 'unwritable' / sub, sub), SUBS))
    for sub, (got, problems) in zip(SUBS, results):
        table[sub] = got
        outcome.failures += problems + judge_fixed(sub, got, want.get(sub, {'gits': None, 'points': []}))
        outcome.count += len(got['points'])
    outcome.seconds += time.monotonic() - started
    return table
