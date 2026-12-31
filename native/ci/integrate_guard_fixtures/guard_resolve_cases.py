"""R4M-2(#606)の場面: `stage-resolved`(群 O)と `commit`(群 P)。

原本の `stopped` などは、旧版の `merge` をレビューが要る形で止めた状態で、その JSON が `merge.json` にある。
"""
import json
import os

from guard_harness import EXCLUDE, Stop, act, point
from guard_merge_cases import CLEAR, COMMIT, SLOW, adder, commit_faults, config, prepared, runner, swap_head, together, wrote
from guard_repos import CONFLICT, SECRET_TEXT, crossed, forked, stop_for_review, text

stage, commit = runner('stage-resolved', {'stub': CLEAR}), runner('commit', {'stub': CLEAR})
FIXED = wrote('repo/f.txt', text({10: 'solved'}))
BOTH = {'stage-resolved': (stage, 'stopped', FIXED), 'commit': (commit, 'solved', None)}


def add_all(w):
    w.git('add', '-A')


def result(**fields):
    """`merge.json` の欄を替える(None なら消す。関数なら、今の値から作る)。"""
    def setup(w):
        data = w.json(w.result)
        for key, value in fields.items():
            value = value(data) if callable(value) else value
            if value is None:
                data.pop(key, None)
            else:
                data[key] = value
        w.write('merge.json', json.dumps(data))
    return setup


def raw_result(**fields):
    """`merge.json` の欄の値を、JSON の字面で替える。"""
    def setup(w):
        data = w.json(w.result)
        body = json.dumps({**data, **{key: f'@{key}@' for key in fields}}).encode()
        for key, value in fields.items():
            body = body.replace(b'"@%s@"' % key.encode(), value)
        w.write('merge.json', body)
    return setup


def stopped(*commits, **kw):
    """この commit の並びから、旧版の `merge` を止めた状態を作る。"""
    return together(prepared(*commits, **kw), stop_for_review)


def nested(depth, kind='list'):
    return b'[' * depth + b']' * depth if kind == 'list' else b'{"a":' * depth + b'1' + b'}' * depth


# 旧版が、包みなしの起動で読める、結果のファイルの欄の中の入れ子の深さ(旧版の実測)。1 つ深いと、読む側で止まる。
DEPTHS = {'list': 989, 'dict': 989}
VALUES = {'numbers': b'[1, -0, 1.0, 1e16, 1e400, -1e400, 0.1, 1E-7, 123456789012345678901234567890]', 'nan': b'[NaN, Infinity, -Infinity]', 'surrogate': rb'["\ud800", "\udcff\udc80", "\ud83d\ude00"]', 'mixed': '[null, true, {"b": 1, "a": [2]}, "日本\\n\\"", {"a": 1, "a": 2}]'.encode(),
          'odd-text': rb'["\u0000\u007f\u2028\u001f", "/", "\/", "", "<b>"]', 'empty': b'[]'}
NOT_LISTS = {'text': b'"x"', 'null': b'null', 'dict': b'{"a": [1]}', 'number': b'3', 'true': b'true'}


def shared(add, group):
    """2 つのコマンドに同じ形で当てる、前提と結果のファイルの照合。"""
    name, (make, template, base) = next((name, item) for name, item in BOTH.items() if item[0] is (stage if group == 'O' else commit))
    one = adder(add, group, template)
    e = lambda label, step=None, setup=None, **kw: one(label, step or make(), together(*(item for item in (base, setup) if item is not None)), **kw)
    e('full', make(full=True))
    e('raw', make(full=True, raw=True))
    e('subdirectory', make(args=lambda w: {'dir': w.repo / 'sub'}))
    other = 'f' * 40
    for flag in ('d', 'b'):
        for label, value in {'short': 'a' * 39, 'empty': '', 'upper': 'A' * 40, 'not-utf8': '\udcff', 'other': other, 'name': 'HEAD'}.items():
            e(f'oid-{flag}-{label}', make(args=lambda w, f=flag, v=value: {f: v}))
    for label, value in {'empty': '', 'dots': 'a..b', 'other': 'other', 'full': 'refs/heads/task/x', 'not-utf8': 'task/\udcff', 'dash': '-x'}.items():
        e(f'branch-{label}', make(args=lambda w, v=value: {'branch': v}))
    for label, values in {'empty': [''], 'other': ['other$'], 'more': ['first$', EXCLUDE, 'last$'], 'invalid': [EXCLUDE, '('], 'newline': [EXCLUDE, 'a\nb'], 'not-utf8': [EXCLUDE, '\udcff'], 'f-is-secret': [EXCLUDE, r'(^|/)f\.txt$']}.items():
        e(f'ere-{label}', make(args=lambda w, v=values: {'exclude': v}))
    for label, value in {'short': 'a' * 63, 'upper': 'A' * 64, 'other': '0' * 64, 'empty': '', 'not-utf8': '\udcff'}.items():
        e(f'sha256-{label}', make(args=lambda w, v=value: {'sha256': v}))
    # 結果のファイル。
    files = {'missing': lambda w: 'nowhere.json', 'folder': lambda w: 'repo', 'link': lambda w: 'to-merge.json', 'below-file': lambda w: 'merge.json/x', 'not-utf8': lambda w: 'no\udcff', 'relative': lambda w: 'home/../merge.json', 'empty': lambda w: ''}
    for label, path in files.items():
        e(f'file-{label}', make(args=lambda w, p=path: {'path': p(w), 'sha256': w.sha(w.result)}), lambda w: os.symlink('merge.json', w.root / 'to-merge.json'))
    bodies = {'not-json': b'no', 'list': b'[]', 'empty': b'', 'not-utf8': b'\xff', 'nothing': b'{}', 'bom': b'\xef\xbb\xbf{}'}
    for label, body in bodies.items():
        e(f'file-{label}-body', setup=wrote('merge.json', body))
    fields = {'base-sha-other': {'base_sha': other}, 'base-sha-missing': {'base_sha': None}, 'base-sha-number': {'base_sha': 1}, 'reviewed-sha-other': {'reviewed_sha': other}, 'reviewed-sha-list': {'reviewed_sha': ['a']}, 'result-merged': {'result': 'merged'}, 'result-missing': {'result': None},
              'result-error': {'result': 'error'}, 'problem-missing': {'problem_paths': None}, 'problem-text': {'problem_paths': 'f.txt'}, 'problem-number': {'problem_paths': ['f.txt', 1]}, 'binary-missing': {'binary_conflicts': None}, 'binary-dict': {'binary_conflicts': {}}, 'binary-null-item': {'binary_conflicts': [False]},
              'ere-missing': {'exclude_ere': None}, 'ere-text': {'exclude_ere': EXCLUDE}, 'ere-more': {'exclude_ere': [EXCLUDE, 'more$']}, 'ere-none': {'exclude_ere': []}, 'index-missing': {'index_sha256': None}, 'index-number': {'index_sha256': 1}, 'index-other': {'index_sha256': '0' * 64},
              'index-surrogate': {'index_sha256': '\ud800'}, 'extra-field': {'more': [1]}, 'reason-missing': {'reason': None}, 'binary': {'binary_conflicts': ['f.txt', 'x']}, 'binary-surrogate': {'binary_conflicts': ['\ud800', '\udcff']}}
    for label, change in fields.items():
        e(f'result-{label}', setup=result(**change))
    e('result-field-twice', setup=lambda w: w.write('merge.json', w.result.read_bytes().replace(b'{"result": "needs-review"', b'{"result": "merged", "result": "needs-review"')) and None)
    # `problem_paths` の、作業ツリーの名前にならない値。
    for label, paths in {'empty-name': [''], 'dotdot': ['..'], 'outside': ['../merge.json'], 'absolute': ['/etc'], 'nul': ['a\0b'], 'surrogate': ['\ud800'], 'odd-byte': ['x\udcff'], 'twice': ['f.txt', 'f.txt'], 'dot': ['./f.txt'], 'slashes': ['sub//old.txt'], 'slash-end': ['f.txt/'], 'missing': ['nowhere', 'f.txt'],
                         'folder': ['sub'], 'link': ['link'], 'other-file': ['a.txt', 'f.txt'], 'none': [], 'newline': ['a\nb'], 'secret': ['.env.local'], 'long': ['n' * 300], 'glob': ['*'], 'many-parts': ['/'.join('x' * 400)], 'order': ['f.txt', 'a.txt']}.items():
        e(f'problem-{label}', setup=result(problem_paths=paths), hidden=lambda w: [SECRET_TEXT.strip().encode()])
    # 確かめの順。
    broken = [('d', 'HEAD'), ('b', 'HEAD'), ('branch', 'a..b'), ('exclude', ['']), ('sha256', 'x')]
    ruins = [('fields', result(result='merged')), ('list', result(problem_paths='x')), ('index', result(index_sha256=1)), ('ere', result(exclude_ere=['more$'])), ('precheck', lambda w: w.git('update-index', '--skip-worktree', 'a.txt')),
             ('merge-head', wrote('repo/.git/MERGE_HEAD', ''))]
    for number in range(len(broken) + len(ruins) + 1):
        values, left = dict(broken[number:]), ruins[max(0, number - len(broken)):]
        label = ([key for key, _ in broken] + ['now-' + key for key, _ in ruins] + ['nothing-left'])[number]
        e(f'order-{number:02d}-{label}', make(args=lambda w, v=values: v, full=True), together(*(change for _, change in left)))
    # 事前検査・今のブランチ・MERGE_HEAD。
    e('precheck-timeout', make(stub='exec sleep 20\n', contract={'PRECHECK_TIMEOUT': 1}, timeout=30))
    e('precheck-output', make(stub='echo x\n'))
    e('precheck-cannot-start', make(at=[point('run', 'before', 1, act('errno', name='ENOENT'), subject='diff-snapshot.sh')]))
    e('head-other-branch', setup=swap_head)
    e('head-detached', setup=lambda w: w.write('repo/.git/HEAD', w.oid('work') + '\n'))
    e('head-moved', setup=lambda w: w.write('repo/.git/refs/heads/task/x', w.oid('base') + '\n'))
    for label, content in {'empty': '', 'garbage': 'x\n'}.items():
        e(f'merge-head-{label}', setup=wrote('repo/.git/MERGE_HEAD', content))
    e('merge-head-missing', setup=lambda w: (w.repo / '.git/MERGE_HEAD').unlink())
    e('merge-head-other', setup=lambda w: w.write('repo/.git/MERGE_HEAD', w.oid('base') + '\n'))
    e('merge-head-two', setup=lambda w: w.write('repo/.git/MERGE_HEAD', w.oid('theirs') + '\n' + w.oid('base') + '\n'))
    e('merge-head-fails', make(stops=(Stop('--verify MERGE_HEAD', 'before', 'exit', 128, True, status=None),)))
    # そのまま出す欄。成功と、事前検査で止まる失敗の両方。
    echoed = ('exclude_globs',) if group == 'O' else ('exclude_globs', 'overlap', 'merge_base')
    big = lambda digits: b'[' + b'9' * digits + b']'
    limits = {'4300': (big(4300), {}), '4301': (big(4301), {}), '640-at': (big(640), {'PYTHONINTMAXSTRDIGITS': '640'}), '640-over': (big(641), {'PYTHONINTMAXSTRDIGITS': '640'}), 'off': (big(5000), {'PYTHONINTMAXSTRDIGITS': '0'}), 'negative-4300': (b'[-' + b'9' * 4300 + b']', {})}
    for field in echoed:
        key = field.replace('_', '-')
        for label, value in {**VALUES, **NOT_LISTS}.items():
            e(f'echo-{key}-{label}', setup=raw_result(**{field: value}))
            e(f'echo-{key}-{label}-refused', make(stub='exit 3\n'), raw_result(**{field: value}))
        for label, (value, env) in limits.items():
            e(f'echo-{key}-digits-{label}', make(raw=True, env=env), raw_result(**{field: value}))
            e(f'echo-{key}-digits-{label}-refused', make(raw=True, env=env, args=lambda w: {'branch': 'other'}), raw_result(**{field: value}))
        for kind, depth in DEPTHS.items():
            for label, size in (('at', depth), ('over', depth + 1), ('far', 5000)):
                deep = None if label == 'at' else 'read_json_file'
                e(f'echo-{key}-{kind}-{label}', make(raw=True, traceback=deep), raw_result(**{field: nested(size, kind)}))
                e(f'echo-{key}-{kind}-{label}-refused', make(raw=True, traceback=deep, args=lambda w: {'branch': 'other'}), raw_result(**{field: nested(size, kind)}))
        e(f'echo-{key}-missing', setup=result(**{field: None}))
    e('config-driver', setup=config('merge.x.driver', 'false'))
    e('config-autocrlf', setup=config('core.autocrlf', 'true'))
    e('config-filemode-off', setup=together(config('core.fileMode', 'false'), lambda w: (w.repo / 'f.txt').chmod(0o755)))
    e('config-symlinks-off', setup=config('core.symlinks', 'false'))
    e('environment', make(env={'GIT_NO_LAZY_FETCH': '0', 'GIT_TERMINAL_PROMPT': '1', 'GIT_LITERAL_PATHSPECS': '0', 'LC_ALL': 'C'}, stdin=b'kept\n'))
    e('secret-is-not-read', make(unopened=('.env.local',)), hidden=lambda w: [SECRET_TEXT.strip().encode()])


# 衝突の種類ごとの、解き方。(作業, 取り込み先, 解く動作)
MINE, THEIR = text({10: 'mine'}), text({10: 'theirs'})


def files(**changes):
    def change(w):
        for name, value in changes.items():
            name = name.replace('__', '.')
            if value is None:
                (w.repo / name).unlink()
            else:
                w.write('repo/' + name, value)
    return change


KINDS = {
    'removed-by-work': (({'f.txt': None}, {'f.txt': THEIR}), files(f__txt='solved\n')), 'removed-by-work-removed': (({'f.txt': None}, {'f.txt': THEIR}), files(f__txt=None)), 'removed-by-theirs': (({'f.txt': MINE}, {'f.txt': None}), files(f__txt=None)),
    'both-added': (({'n': 'w\n'}, {'n': 't\n'}), files(n='both\n')), 'both-added-removed': (({'n': 'w\n'}, {'n': 't\n'}), files(n=None)), 'two-files': (({'f.txt': MINE, 'a.txt': 'w\n'}, {'f.txt': THEIR, 'a.txt': 't\n'}), files(f__txt='1\n', a__txt=None)),
    'names': (({'a\nb': 'w\n', '"': 'w\n', ' ': 'w\n', '*': 'w\n', ':(top)x': 'w\n', '-x': 'w\n', '日本': 'w\n'}, {'a\nb': 't\n', '"': 't\n', ' ': 't\n', '*': 't\n', ':(top)x': 't\n', '-x': 't\n', '日本': 't\n'}), files(**{name: 'solved\n' for name in ('a\nb', '"', ' ', '*', ':(top)x', '-x', '日本')})),
    'ignored': (({'x.log': 'w\n'}, {'x.log': 't\n'}), files(x__log='solved\n')), 'mode': (({'f.txt': ('100755', MINE)}, {'f.txt': THEIR}), files(f__txt='solved\n')), 'with-clean-files': (CONFLICT, files(f__txt='solved\n')),
    'nested': (({'sub/deep/x.txt': 'w\n'}, {'sub/deep/x.txt': 't\n'}), files(**{'sub/deep/x__txt': None})), 'attributes': (({'f.txt': MINE, '.gitattributes': 'f.txt text\n'}, {'f.txt': THEIR}), files(f__txt='solved\r\n'))}


def group_o(add):
    shared(add, 'O')
    e = adder(add, 'O', 'stopped')
    for name, (sides, solve) in KINDS.items():
        e(f'solve-{name}', stage(), together(stopped(forked(*sides)), solve))
    e('solve-not-utf8', stage(), together(stopped(forked({'odd\udcff': 'w\n'}, {'odd\udcff': 't\n'})), wrote('repo/odd\udcff', 'x\n')), odd_names=True)
    many = [f'many/{number:03d}.txt' for number in range(101)]
    crowd = stopped(forked({name: 'w\n' for name in many}, {name: 't\n' for name in many}))
    e('solve-101', stage(), together(crowd, lambda w: [w.write('repo/' + name, 'solved\n') if number % 3 else (w.repo / name).unlink() for number, name in enumerate(many)]))
    e('unsolved-101', stage(), crowd)
    e('solve-sha256', stage(), together(stopped(forked(*CONFLICT), algorithm='sha256'), FIXED))
    # 衝突の印。
    for name, data in {'untouched': None, 'start': '<<<<<<< x\n', 'end': 'a\n>>>>>>> x\n', 'middle': '||||||| x\n', 'equals-only': '=======\n', 'start-no-space': '<<<<<<<\n', 'inside-line': 'a <<<<<<< x\n', 'eight': '<<<<<<<< x\n', 'after-return': 'a\r<<<<<<< x\n', 'crlf': 'a\r\n<<<<<<< x\r\n', 'last-line': 'a\n<<<<<<< ',
                       'after-nul': b'\0\n<<<<<<< x\n', 'after-form-feed': b'\x0c<<<<<<< x\n', 'tab': '<<<<<<<\tx\n', 'six': '<<<<<< x\n', 'empty-file': '', 'not-utf8': b'\xff\n>>>>>>> \n'}.items():
        e(f'marker-{name}', stage(), None if data is None else wrote('repo/f.txt', data))
    pair = ({'f.txt': MINE, 'a.txt': 'w\n', 'n': 'w\n'}, {'f.txt': THEIR, 'a.txt': 't\n', 'n': 't\n'})
    e('marker-two-of-three', stage(), together(stopped(forked(*pair)), wrote('repo/a.txt', 'solved\n')))
    # 通常ファイルでない物。
    target = lambda w: w.repo / 'f.txt'
    odd = {'link': lambda w: (target(w).unlink(), os.symlink('a.txt', target(w))), 'folder': lambda w: (target(w).unlink(), target(w).mkdir()), 'fifo': lambda w: (target(w).unlink(), os.mkfifo(target(w))), 'folder-with-file': lambda w: (target(w).unlink(), w.write('repo/f.txt/x', 'x'))}
    for name, change in odd.items():
        e(f'kind-{name}', stage(), change)
    e('kind-unreadable', stage(lock=(('repo/f.txt', 0),)), FIXED)
    e('kind-second-is-link', stage(), together(stopped(forked(*pair)), lambda w: ((w.repo / 'f.txt').unlink(), os.symlink('a.txt', w.repo / 'f.txt'))))
    e('kind-parent-is-link', stage(), together(stopped(forked(*KINDS['nested'][0])), lambda w: ((w.repo / 'sub/deep').rename(w.root / 'deep'), os.symlink('../../deep', w.repo / 'sub/deep'))))
    e('kind-gitlink', stage(), stopped(forked({'module': ('160000', '2' * 40)}, {'module': ('160000', '3' * 40)}, {'module': ('160000', '1' * 40)})))
    binary = stopped(forked({'bin.dat': b'\0work'}, {'bin.dat': b'\0their'}))
    e('kind-binary', stage(), together(binary, wrote('repo/bin.dat', b'\0solved')))
    # 衝突の外の変更。
    outside = {'work-tree': wrote('repo/version.txt', 'x\n'), 'removed': lambda w: (w.repo / 'version.txt').unlink(), 'mode': lambda w: (w.repo / 'a.txt').chmod(0o755), 'index': together(wrote('repo/version.txt', 'x\n'), lambda w: w.git('add', 'version.txt')), 'index-new': together(wrote('repo/new', 'x\n'), lambda w: w.git('add', 'new')),
               'index-removed': lambda w: w.git('rm', '-q', 'version.txt'), 'index-mode': lambda w: w.git('update-index', '--chmod=+x', 'a.txt'), 'untracked': wrote('repo/mine', 'x\n'), 'intent-to-add': together(wrote('repo/new', 'x\n'), lambda w: w.git('add', '-N', 'new')), 'secret': wrote('repo/.env.local', 'x\n'),
               'two': together(wrote('repo/version.txt', 'x\n'), wrote('repo/a.txt', 'x\n')), 'crlf': together(config('core.autocrlf', 'true'), wrote('repo/a.txt', 'a\r\n'))}
    for name, change in outside.items():
        e(f'outside-{name}', stage(), together(FIXED, change))
    e('already-staged', stage(), together(FIXED, lambda w: w.git('add', 'f.txt')))
    e('staged-then-changed', stage(), together(FIXED, lambda w: w.git('add', 'f.txt'), wrote('repo/f.txt', 'later\n')))
    e('problem-list-is-short', stage(), together(stopped(forked(*pair)), wrote('repo/f.txt', 's\n'), wrote('repo/a.txt', 's\n'), wrote('repo/n', 's\n'), result(problem_paths=['f.txt'])))
    e('problem-list-is-empty', stage(), together(FIXED, result(problem_paths=[])))
    for name, template in (('diff-changed', 'stopped-near'), ('two-ancestors', 'stopped-crossed')):
        e(f'reason-{name}', stage(), template=template)
    # 途中の `git add` と `git update-index` の失敗。前のパスはステージされたまま残る。
    solved = together(stopped(forked(*pair)), files(f__txt='s\n', a__txt='s\n', n=None))
    stop = lambda words, n=1, how='before', **kw: Stop(words, how, 'exit', 128, True, status=None if how == 'before' else 0, n=n, **kw)
    e('add-first-fails', stage(stops=(stop(' add -- ', 1),)), solved)
    e('add-second-fails', stage(stops=(stop(' add -- ', 2),)), solved)
    e('add-second-fails-after', stage(stops=(stop(' add -- ', 2, 'after'),)), solved)
    e('remove-fails', stage(stops=(stop(' update-index ', 1),)), solved)
    e('add-cannot-start', stage(at=[point('run', 'before', 2, act('errno', name='EACCES'), subject='add')]), solved)
    e('add-timeout', stage(contract={'GIT_TIMEOUT': 4}, stops=(Stop(' add -- ', 'before', 'sleep', 30, True, status=None, n=2),), timeout=30), solved)
    e('add-locked', stage(at=lambda w: [point('run', 'before', 2, act('write', w.repo / '.git/index.lock', data=''), subject='add')]), solved)
    e('add-does-nothing', stage(stops=(Stop(' add -- ', 'before', 'exit', 0, True, status=None),)), solved)
    e('add-vanished', stage(at=lambda w: [point('run', 'before', 1, act('remove', w.repo / 'a.txt'), subject='add')]), solved)
    for name, words, numbers in (('ls-files', ' ls-files ', (1, 2)), ('status', ' status ', (1,))):
        for number in numbers:
            e(f'{name}-{number}-fails', stage(stops=(stop(words, number),)), FIXED)
    e('left-then-ls-files-fails', stage(stops=(Stop(' add -- ', 'before', 'exit', 0, True, status=None), stop(' ls-files ', 3))), FIXED)
    e('grep-fails', stage(rules=['grep\t1\t\texit\t2']), FIXED)
    e('add-filter-in-attributes', stage(full=True), together(FIXED, wrote('repo/.git/info/attributes', '*.txt filter=lfs\n')))


def group_p(add):
    shared(add, 'P')
    e = adder(add, 'P', 'solved')
    for name, template in (('diff-changed', 'stopped-near'), ('two-ancestors', 'stopped-crossed')):
        e(f'reason-{name}', commit(full=True), template=template)
    e('reason-two-ancestors-conflict', setup=together(stopped(crossed(work={'f.txt': MINE}, theirs={'f.txt': THEIR})), FIXED, add_all), step=commit())
    for name, (sides, solve) in KINDS.items():
        e(f'solve-{name}', commit(), together(stopped(forked(*sides)), solve, add_all))
    e('solve-ignored-forced', commit(), together(stopped(forked(*KINDS['ignored'][0])), KINDS['ignored'][1], lambda w: w.git('add', '-f', 'x.log')))
    many = [f'many/{number:03d}.txt' for number in range(101)]
    e('solve-101', commit(), together(stopped(forked({name: 'w\n' for name in many}, {name: 't\n' for name in many})), lambda w: [w.write('repo/' + name, 'solved\n') for name in many], add_all))
    e('solve-sha256', commit(), together(stopped(forked(*CONFLICT), algorithm='sha256'), FIXED, add_all))
    e('solve-not-utf8', commit(), together(stopped(forked({'odd\udcff': 'w\n'}, {'odd\udcff': 't\n'})), wrote('repo/odd\udcff', 'x\n'), add_all), odd_names=True)
    e('solve-as-work', commit(), together(wrote('repo/f.txt', MINE), add_all))
    # commit の前の確かめ。1 行ずつと、その順。
    unsolved = lambda w: w.git('update-index', '--index-info', input=b''.join(b'100644 %s %d\tf.txt\n' % (w.git('hash-object', '-w', '--stdin', input=b'%d' % number).strip(), number) for number in (1, 2, 3)))
    e('unsolved', commit(), template='stopped')
    e('unsolved-fixed-not-staged', commit(), FIXED, template='stopped')
    secrets = {'changed': together(wrote('repo/.env.local', 'x\n'), add_all), 'added': together(wrote('repo/.env.new', 'x\n'), add_all), 'removed': lambda w: w.git('rm', '-q', '.env.local'), 'mode': lambda w: w.git('update-index', '--chmod=+x', '.env.local'), 'two': together(wrote('repo/.env.new', 'x\n'), wrote('repo/.env.local', 'x\n'), add_all),
               'untracked': wrote('repo/.env.new', 'x\n'), 'work-tree-only': wrote('repo/.env.local', 'x\n')}
    for name, change in secrets.items():
        e(f'secret-{name}', commit(), change, hidden=lambda w: [SECRET_TEXT.strip().encode()])
    e('secret-as-theirs', commit(), together(stopped(forked(CONFLICT[0], {**CONFLICT[1], '.env.local': 't\n'})), FIXED, add_all))
    e('secret-back-to-work', commit(), together(stopped(forked(CONFLICT[0], {**CONFLICT[1], '.env.local': 't\n'})), FIXED, wrote('repo/.env.local', SECRET_TEXT), add_all))
    e('secret-column-added', commit(args=lambda w: {'exclude': [EXCLUDE, r'\.ini$']}), together(wrote('repo/conf/secret.ini', 'x\n'), add_all))
    e('unstaged', commit(), wrote('repo/version.txt', 'x\n'))
    e('unstaged-solved-file', commit(), wrote('repo/f.txt', 'later\n'))
    e('unstaged-removed', commit(), lambda w: (w.repo / 'f.txt').unlink())
    e('unstaged-untracked', commit(), wrote('repo/mine', 'x\n'))
    e('unstaged-intent-to-add', commit(), together(wrote('repo/new', 'x\n'), lambda w: w.git('add', '-N', 'new')))
    e('outside-index', commit(), together(wrote('repo/version.txt', 'x\n'), add_all))
    e('outside-index-new', commit(), together(wrote('repo/new', 'x\n'), add_all))
    e('outside-index-removed', commit(), lambda w: w.git('rm', '-q', 'version.txt'))
    for name, data in {'start': 'a\n<<<<<<< x\n', 'middle': '||||||| x\n', 'end': '>>>>>>> x\n', 'equals': '=======\n'}.items():
        e(f'marker-{name}', commit(), together(wrote('repo/f.txt', data), add_all))
    e('marker-elsewhere', commit(), together(wrote('repo/a.txt', '<<<<<<< x\n'), add_all))
    pair = ({'f.txt': MINE, 'a.txt': 'w\n', 'n': 'w\n'}, {'f.txt': THEIR, 'a.txt': 't\n', 'n': 't\n'})
    e('marker-two', commit(), together(stopped(forked(*pair)), add_all))
    target = lambda w: w.repo / 'f.txt'
    link = together(lambda w: (target(w).unlink(), os.symlink('a.txt', target(w))), add_all)
    e('kind-link', commit(), link)
    e('kind-link-other-reason', commit(), together(link, result(reason='diff-changed')))
    e('kind-folder', commit(), together(lambda w: (target(w).unlink(), w.write('repo/f.txt/x', 'x')), add_all))
    e('kind-binary', commit(), together(stopped(forked({'bin.dat': b'\0work'}, {'bin.dat': b'\0their'})), wrote('repo/bin.dat', b'\0solved'), add_all))
    e('kind-binary-other-reason', commit(), result(binary_conflicts=['f.txt'], reason='clean'))
    e('order-secret-before-unmerged', commit(), together(wrote('repo/.env.local', 'x\n'), lambda w: w.git('add', '.env.local')), template='stopped')
    e('order-secret-problem-before-unmerged', commit(args=lambda w: {'exclude': [EXCLUDE, r'(^|/)f\.txt$']}), result(problem_paths=['a.txt', 'f.txt']), template='stopped')
    e('order-unmerged-before-unstaged', commit(), together(unsolved, wrote('repo/version.txt', 'x\n')))
    e('order-unstaged-before-index', commit(), together(wrote('repo/version.txt', 'x\n'), add_all, wrote('repo/version.txt', 'y\n')))
    e('order-index-before-marker', commit(), together(wrote('repo/version.txt', 'x\n'), wrote('repo/f.txt', '<<<<<<< x\n'), add_all))
    e('order-marker-before-kind', commit(), together(wrote('repo/f.txt', '<<<<<<< x\n'), add_all, result(binary_conflicts=['z'])))
    # git の 1 回ずつの失敗。
    never = lambda words, n=1, value=128, **kw: Stop(words, 'before', 'exit', value, **{'merging': True, 'status': None, 'n': n, **kw})
    for words, numbers in {' ls-tree ': (1, 2), ' ls-files ': (1, 2, 3), ' status ': (1,), ' write-tree': (1,), ' symbolic-ref ': (1,)}.items():
        for number in numbers:
            e(f'fails-{words.strip()}-{number}', commit(stops=(never(words, number),)))
    e('fails-second-listing', commit(stops=(never(' ls-files ', 3),)), template='stopped')
    for number in (1, 2):
        e(f'fails-grep-{number}', commit(rules=[f'grep\t{number}\t\texit\t2']))
    e('commit-fails-before', commit(stops=(never(COMMIT, value=1),)))
    e('commit-fails-after', commit(stops=(Stop(COMMIT, 'after', 'exit', 1, False, tip='new'),)))
    e('commit-timeout-before', commit(contract=SLOW, stops=(Stop(COMMIT, 'before', 'sleep', 30, True, status=None),), timeout=30))
    e('commit-timeout-after', commit(contract=SLOW, stops=(Stop(COMMIT, 'after', 'sleep', 30, False, tip='new'),), timeout=30))
    e('commit-cannot-start', commit(at=[point('run', 'before', 1, act('errno', name='EACCES'), subject='commit')]))
    e('commit-locked', commit(), wrote('repo/.git/HEAD.lock', ''))
    for name, (setup, actions) in commit_faults().items():
        e(f'verify-{name}', commit(at=lambda w, a=actions: [point('run', 'after', 1, *a(w), subject='commit')]), setup)
    for name, words, n in (('head', '--verify HEAD', 2), ('symbolic-ref', ' symbolic-ref ', 2), ('rev-list', ' rev-list ', 1), ('tree', '--verify HEAD^{tree}', 1)):
        e(f'verify-{name}-fails', commit(stops=(never(words, n, merging=False, tip='new'),)))
    # commit の文と、利用者の設定。
    for name, message in {'comments': '# note\n\nsubject  \n\n\nbody\n# end\n', 'scissors': 'subject\n# ------------------------ >8 ------------------------\nrest\n', 'japanese': '取り込み\n', 'not-utf8': b'\xff\n', 'empty': '', 'only-comments': '# x\n'}.items():
        e(f'message-{name}', commit(), wrote('repo/.git/MERGE_MSG', message))
    e('message-missing', commit(), lambda w: (w.repo / '.git/MERGE_MSG').unlink())
    for name, values in {'cleanup': ['commit.cleanup', 'verbatim'], 'comment-char': ['core.commentChar', 's'], 'template': ['commit.template', '/nowhere'], 'sign': ['commit.gpgSign', 'true'], 'verbose': ['commit.verbose', 'true'], 'rerere': ['rerere.enabled', 'true'], 'gc': ['gc.auto', '1'], 'status': ['status.showUntrackedFiles', 'all'],
                         'encoding': ['i18n.commitEncoding', 'latin1'], 'editor': ['core.editor', 'false'], 'log-all': ['core.logAllRefUpdates', 'false']}.items():
        e(f'config-{name}', commit(), config(*values))
    noisy = lambda w: [w.write(f'repo/.git/hooks/{name}', '#!/bin/sh\necho ran >> "$(git rev-parse --git-dir)/../../hook-ran"\nexit 1\n', 0o755) for name in ('pre-commit', 'commit-msg', 'prepare-commit-msg', 'post-commit', 'reference-transaction', 'post-index-change')] and None
    e('hooks-do-not-run', commit(full=True), noisy)
    e('emit-fails', commit(at=[point('emit', 'before', 1, act('errno', name='EIO'))]))
    e('state-before', commit(stops=(never('--verify MERGE_HEAD'),)))
    e('state-after', commit(stops=(never(' ls-tree '),)))
