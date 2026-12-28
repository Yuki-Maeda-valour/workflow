"""R4V の比較の、使い捨てのリポジトリの原本と、起こす変化の一覧(R4V-1〜3 が使う)。

原本は「家族」ごとに 4 段ある: `<名前>`・`<名前>-started`(旧版の start の後)・`<名前>-taken`・`<名前>-sealed`。
"""
import json
import os
import shutil

from harness import act

TASK = '# task\n\n- [ ] work\n\n## 追加修正記録\n'
IDENTITY = (('user.name', 'tester'), ('user.email', 'tester@example.invalid'))
SECRET_BLOB = b'TOKEN=indexonly\n'


def init(w, folder):
    folder.mkdir(parents=True, exist_ok=True)
    w.git('init', '-q', '-b', 'main', '--template=', cwd=folder)
    for key, value in IDENTITY:
        w.git('config', key, value, cwd=folder)
    (folder / '.git/info').mkdir(exist_ok=True)


def commit(w, folder, message):
    w.git('add', '-A', cwd=folder)
    w.git('commit', '-q', '-m', message, cwd=folder)


def build_mini(w):
    w.home.mkdir()
    w.stage.mkdir()
    init(w, w.repo)
    w.write('repo/source.txt', 'base\n')
    w.write('repo/tasks/進行中_guard.md', TASK)
    w.write('review.md', 'review input\n')
    commit(w, w.repo, 'base')


def build_full(w):
    """`observation` の 17 欄に中身が入る構成。"""
    w.home.mkdir()
    w.stage.mkdir()
    init(w, w.repo)
    w.write('repo/source.txt', 'base\n')
    w.write('repo/second.txt', 'second\n')
    w.write('repo/dir/inner.txt', 'inner\n')
    w.write('repo/run.sh', '#!/bin/sh\n', 0o755)
    w.write('repo/tests/test_a.py', 'pass\n')
    w.write('repo/package.json', '{}\n')
    os.symlink('source.txt', w.repo / 'link')
    w.write('repo/.gitignore', '*.log\nbuild/\n')
    w.write('repo/.gitattributes', '*.txt text\n')
    w.write('repo/.env', 'TOKEN=committed\n')
    w.write('repo/kept.log', 'tracked and ignored\n')
    w.write('repo/tasks/進行中_guard.md', TASK)
    w.write('repo/tasks/保留_other.md', '# other\n')
    # サブモジュールの登録だけを持つ(gitlink)。先は、本物のリポジトリ。
    init(w, w.repo / 'sub')
    w.write('repo/sub/file.txt', 'sub\n')
    commit(w, w.repo / 'sub', 'sub')
    w.git('add', '-f', 'kept.log')
    w.git('-c', 'advice.addEmbeddedRepo=false', 'add', '-A')
    w.git('commit', '-q', '-m', 'base')
    # 追跡していない物・無視された物・入れ子のリポジトリ・機密のファイル。
    w.write('repo/notes.txt', 'private notes\n')
    w.write('repo/plain/one.txt', 'one\n')
    w.write('repo/build/out.log', 'ignored\n')
    w.write('repo/.env.local', 'TOKEN=untracked\n')
    init(w, w.repo / 'vendor/nested')
    w.write('repo/vendor/nested/file.txt', 'nested\n')
    commit(w, w.repo / 'vendor/nested', 'nested')
    w.write('repo/.git/info/exclude', '# info\n')
    w.write('home/.config/git/ignore', '# global\n')
    w.write('review.md', 'review input\n')


def build_configured(w):
    build_mini(w)
    w.write('home/ignore-file', '# configured\n')
    # リポジトリの設定に書くと、事前検査が承認を求める。利用者の設定(HOME の .gitconfig)に書く。
    w.git('config', '--global', 'core.excludesFile', str(w.home / 'ignore-file'))


def build_xdg(w):
    build_mini(w)
    w.write('xdg/git/ignore', '# xdg\n')


def build_external(w):
    build_mini(w)
    w.write('body.md', TASK)


def build_separate(w):
    """タスクの管理ルートが、対象のリポジトリと別。"""
    build_mini(w)
    shutil.rmtree(w.repo / 'tasks')
    w.git('add', '-A')
    w.git('commit', '-q', '-m', 'no tasks')
    w.write('management/tasks/進行中_guard.md', TASK)
    w.write('management/tasks/保留_other.md', '# other\n')


def separate_args(w):
    return ['--task-root', str(w.root / 'management'), '--task-md', str(w.root / 'management/tasks/進行中_guard.md')]


def external_args(w, task_id='T-1', task_dir='tasks'):
    args = ['--task-body', str(w.body), '--expect-task-body-sha256', w.sha(w.body)]
    return args + (['--task-id', task_id] if task_id is not None else []) + (['--task-dir', str(w.repo / task_dir)] if task_dir is not None else [])


# 家族 → (原本を作る関数, start と take の引数の足し, seal と verify の引数の足し, 環境)。
FAMILIES = {
    'mini': (build_mini, None, None, None),
    'full': (build_full, None, None, None),
    'configured': (build_configured, None, None, None),
    'xdg': (build_xdg, None, None, lambda w: {'XDG_CONFIG_HOME': str(w.root / 'xdg')}),
    'external': (build_external, external_args, lambda w: external_args(w, None, None), None),
    'separate': (build_separate, separate_args, lambda w: ['--task-root', str(w.root / 'management')], None),
}


def extra(family, w):
    """(start と take の足し, seal と verify の足し, 環境)。"""
    _, first, later, env = FAMILIES[family]
    return (first(w) if first else []), (later(w) if later else []), (env(w) if env else {})


def start_args(family, w, *more, **kw):
    first, _, _ = extra(family, w)
    return w.start(*first, *more, task=not first, **kw)


def take_args(family, w, *more, **kw):
    first, _, _ = extra(family, w)
    return w.take(*first, *more, task=not first, **kw)


def seal_args(family, w, *more, **kw):
    _, later, _ = extra(family, w)
    return w.seal(*later, *more, **kw)


def verify_args(family, w, *more, **kw):
    _, later, _ = extra(family, w)
    return w.later('verify', *later, *more, **kw)


def templates():
    out = {}
    for name in FAMILIES:
        build = FAMILIES[name][0]
        out[name] = (None, build)
        out[name + '-started'] = (name, lambda w, n=name: w.legacy(*start_args(n, w), env=extra(n, w)[2]))
        out[name + '-taken'] = (name + '-started', lambda w, n=name: w.legacy(*take_args(n, w), env=extra(n, w)[2]))
        out[name + '-sealed'] = (name + '-taken', lambda w, n=name: w.legacy(*seal_args(n, w), env=extra(n, w)[2]))
    out['mini-hold'] = ('mini-started', lambda w: w.legacy(*take_args('mini', w, '--phase', 'hold')))
    return out


# ---------------------------------------------------------------- 変化
# 1 つの変化は「作業場所 → 動作の一覧」。準備(git のオブジェクトを足す・置き換える物を作る)は、起動の前に stage に済ませる。

def index_change(*commands, input=None):
    """index の写しを作って変え、最後に置き換える。オブジェクトは先に足しておく(対象の集合には出ない)。"""
    def change(w):
        staged = w.stage / 'index'
        shutil.copyfile(w.repo / '.git/index', staged)
        for command in commands:
            args = command(w) if callable(command) else command
            w.git(*args, env={'GIT_INDEX_FILE': str(staged)}, input=input(w) if input else None)
        return [act('rename', staged, to=w.repo / '.git/index')]
    return change


def blob(w, data):
    return w.git('hash-object', '-w', '--stdin', input=data).decode().strip()


def head_change(edit=None):
    """HEAD だけを動かす。`edit` があれば、commit の tree も変える(index は変えない)。"""
    def change(w):
        staged = w.stage / 'head-index'
        env = {'GIT_INDEX_FILE': str(staged)}
        w.git('read-tree', 'HEAD', env=env)
        if edit is not None:
            w.git('update-index', '--add', '--cacheinfo', '100644,%s,%s' % (blob(w, b'other\n'), edit), env=env)
        tree = w.git('write-tree', env=env).decode().strip()
        staged.unlink()
        made = w.git('commit-tree', tree, '-p', 'HEAD', '-m', 'moved').decode().strip()
        return [act('write', w.repo / '.git/refs/heads/main', data=made + '\n')]
    return change


def same_bytes(rel, data, keep_mtime=False):
    def change(w):
        path = w.repo / rel
        if len(data) != path.stat().st_size:
            raise ValueError('大きさが違う')
        items = [act('write', path, data=data)]
        return items + ([act('utime', path, mtime_ns=path.stat().st_mtime_ns)] if keep_mtime else [])
    return change


def on(rel, kind, **fields):
    return lambda w: [act(kind, w.root / rel, **fields)]


def bring(rel, data, mode=0o644):
    """stage に作ったファイルを、置き場へ移す。"""
    def change(w):
        staged = w.write(w.stage / 'new-file', data, mode)
        return [act('rename', staged, to=w.root / rel)]
    return change


def retarget(w):
    return [act('remove', w.repo / 'link'), act('symlink', w.repo / 'link', to='second.txt')]


def file_to_dir(w):
    return [act('remove', w.repo / 'source.txt'), act('mkdir', w.repo / 'source.txt')]


def dir_to_file(w):
    return [act('rmtree', w.repo / 'dir')] + bring('repo/dir', 'now a file\n')(w)


def configure(w):
    w.write('home/other-ignore', '# other\n')
    return [act('write', w.home / '.gitconfig', data='[core]\n\texcludesFile = %s\n' % (w.home / 'other-ignore'))]


def configure_locally(w):
    text = (w.repo / '.git/config').read_text() + '[core]\n\texcludesFile = %s\n' % (w.home / 'other-ignore')
    w.write('home/other-ignore', '# other\n')
    return [act('write', w.repo / '.git/config', data=text)]


def move_sub(w):
    sub = w.repo / 'sub'
    tree = w.git('write-tree', cwd=sub).decode().strip()
    made = w.git('commit-tree', tree, '-p', 'HEAD', '-m', 'moved', cwd=sub).decode().strip()
    return [act('write', sub / '.git/refs/heads/main', data=made + '\n')]


def prepared_repository(w, name):
    init(w, w.stage / name)
    (w.stage / name / 'file.txt').write_text('new nested\n')
    commit(w, w.stage / name, 'nested')
    return w.stage / name


def nested_appears(w):
    return [act('rename', prepared_repository(w, 'appears'), to=w.repo / 'appears')]


def plain_becomes_nested(w):
    return [act('rename', prepared_repository(w, 'plain') / '.git', to=w.repo / 'plain/.git')]


def conflict(w):
    one, two, three = (blob(w, data) for data in (b'one\n', b'two\n', b'three\n'))
    return ''.join('100644 %s %d\tsource.txt\n' % (oid, stage) for oid, stage in ((one, 1), (two, 2), (three, 3))).encode()


def task_edit(old, new):
    return lambda w: [act('write', w.task, data=TASK.replace(old, new))]


# 名前 → (家族, 変化)。
CHANGES = {
    'content': ('full', on('repo/source.txt', 'write', data='changed content\n')),
    'same-size': ('full', same_bytes('source.txt', b'BASE\n')),
    'same-size-same-mtime': ('full', same_bytes('source.txt', b'BASE\n', keep_mtime=True)),
    'chmod': ('full', on('repo/source.txt', 'chmod', mode=0o755)),
    'dir-chmod': ('full', on('repo/dir', 'chmod', mode=0o700)),
    'add': ('full', bring('repo/added.txt', 'added\n')),
    'add-dir': ('full', on('repo/added-dir', 'mkdir')),
    'delete': ('full', on('repo/second.txt', 'remove')),
    'rename': ('full', lambda w: [act('rename', w.repo / 'second.txt', to=w.repo / 'third.txt')]),
    'replace-same': ('full', bring('repo/source.txt', 'base\n')),
    'link-target': ('full', retarget),
    'file-to-dir': ('full', file_to_dir),
    'dir-to-file': ('full', dir_to_file),
    'fifo-appears': ('full', on('repo/pipe', 'mkfifo')),
    'untracked-content': ('full', on('repo/notes.txt', 'append', data='more\n')),
    'quality-content': ('full', on('repo/package.json', 'write', data='{"a": 1}\n')),
    'index-add': ('full', index_change(['update-index', '--add', 'notes.txt'])),
    'index-remove': ('full', index_change(['update-index', '--force-remove', 'second.txt'])),
    'index-mode': ('full', index_change(['update-index', '--chmod=+x', 'source.txt'])),
    'index-content': ('full', index_change(lambda w: ['update-index', '--cacheinfo', '100644,%s,source.txt' % blob(w, b'index only\n')])),
    'index-secret': ('full', index_change(lambda w: ['update-index', '--cacheinfo', '100644,%s,.env' % blob(w, SECRET_BLOB)])),
    'index-secret-remove': ('full', index_change(['update-index', '--force-remove', '.env'])),
    'index-gitlink': ('full', index_change(lambda w: ['update-index', '--cacheinfo', '160000,%s,sub' % ('1' * 40)])),
    'head-only': ('full', head_change()),
    'head-tree': ('full', head_change('source.txt')),
    'head-secret': ('full', head_change('.env')),
    'gitignore': ('full', on('repo/.gitignore', 'append', data='nothing-matches\n')),
    'gitattributes': ('full', on('repo/.gitattributes', 'append', data='*.md text\n')),
    'gitignore-appears': ('full', bring('repo/dir/.gitignore', '# rule\n')),
    'info-exclude': ('full', on('repo/.git/info/exclude', 'append', data='nothing-matches\n')),
    'info-exclude-removed': ('full', on('repo/.git/info/exclude', 'remove')),
    'info-exclude-matches': ('full', on('repo/.git/info/exclude', 'append', data='notes.txt\n')),
    'global-default': ('full', on('home/.config/git/ignore', 'append', data='nothing-matches\n')),
    'global-default-removed': ('full', on('home/.config/git/ignore', 'remove')),
    'excludesfile-appears': ('full', configure),
    'excludesfile-content': ('configured', on('home/ignore-file', 'append', data='nothing-matches\n')),
    'excludesfile-removed': ('configured', on('home/ignore-file', 'remove')),
    'excludesfile-unset': ('configured', on('home/.gitconfig', 'write', data='')),
    'excludesfile-by-local-config': ('full', configure_locally),
    'xdg-content': ('xdg', on('xdg/git/ignore', 'append', data='nothing-matches\n')),
    'ignored-add': ('full', bring('repo/build/other.log', 'ignored too\n')),
    'ignored-content': ('full', on('repo/build/out.log', 'append', data='more\n')),
    'ignored-chmod': ('full', on('repo/build/out.log', 'chmod', mode=0o600)),
    'ignored-remove': ('full', on('repo/build/out.log', 'remove')),
    'tracked-ignored-content': ('full', on('repo/kept.log', 'append', data='more\n')),
    'secret-content': ('full', on('repo/.env', 'write', data='TOKEN=worktree-only\n')),
    'secret-chmod': ('full', on('repo/.env', 'chmod', mode=0o600)),
    'secret-add': ('full', bring('repo/dir/.env', 'TOKEN=added\n')),
    'secret-remove': ('full', on('repo/.env.local', 'remove')),
    'secret-to-link': ('full', lambda w: [act('remove', w.repo / '.env.local'), act('symlink', w.repo / '.env.local', to='source.txt')]),
    'task-check': ('full', task_edit('[ ]', '[x]')),
    'task-body': ('full', task_edit('work', 'other work')),
    'task-chmod': ('full', lambda w: [act('chmod', w.task, mode=0o600)]),
    'other-task': ('full', on('repo/tasks/保留_other.md', 'append', data='more\n')),
    'other-task-appears': ('full', bring('repo/tasks/候補_new.md', '# new\n')),
    'separate-task-check': ('separate', lambda w: [act('write', w.root / 'management/tasks/進行中_guard.md', data=TASK.replace('[ ]', '[x]'))]),
    'separate-other-task': ('separate', on('management/tasks/保留_other.md', 'append', data='more\n')),
    'external-body': ('external', on('body.md', 'append', data='more\n')),
    'external-other-task': ('external', on('repo/tasks/進行中_guard.md', 'append', data='more\n')),
    'gitlink-head': ('full', move_sub),
    'gitlink-content': ('full', on('repo/sub/file.txt', 'append', data='more\n')),
    'nested-appears': ('full', nested_appears),
    'nested-content': ('full', on('repo/vendor/nested/file.txt', 'append', data='more\n')),
    'nested-git-lost': ('full', on('repo/vendor/nested/.git', 'rmtree')),
    'plain-becomes-nested': ('full', plain_becomes_nested),
    'review-input': ('full', on('review.md', 'append', data='more\n')),
    'state-area': ('full', lambda w: [act('mkdir', w.repo / '.claude'), act('mkdir', w.repo / '.claude/reviews'),
                                      act('write', w.repo / '.claude/reviews/log.md', data='log\n')]),
}


def conflict_change(w):
    staged = w.stage / 'index'
    shutil.copyfile(w.repo / '.git/index', staged)
    env = {'GIT_INDEX_FILE': str(staged)}
    w.git('update-index', '--force-remove', 'source.txt', env=env)
    w.git('update-index', '--index-info', env=env, input=conflict(w))
    return [act('rename', staged, to=w.repo / '.git/index')]


CHANGES['index-conflict'] = ('full', conflict_change)


def secret_values(w):
    """index・tree にだけある機密の値。標準出力と標準エラーに出てはいけない。"""
    lines = w.git('ls-files', '--stage', '-z').split(b'\0') + w.git('ls-tree', '-r', '-z', 'HEAD').split(b'\0')
    found = {part for line in lines if b'\t.env' in line for part in line.split(b'\t')[0].split() if len(part) == 40}
    return [b'TOKEN='] + sorted(found)


def json_bytes(data):
    return json.dumps(data, ensure_ascii=True, sort_keys=True, indent=2).encode() + b'\n'
