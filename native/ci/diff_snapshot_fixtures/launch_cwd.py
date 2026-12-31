"""起動元の作業場所の場面(群`launch-cwd`。#593)。

旧版とRustを、同じパスに作り直した同じ場面で順に流し、終了値・標準出力・標準エラー・報告・patchと、起動の後の
場面のフォルダ全体(`.git`の中を除く)を比べる。子は作業場所へ移った後に、権限の変更・削除・改名をする。
"""
import dataclasses
import os
from pathlib import Path
import platform
import shutil
import stat
import subprocess
import tempfile

from . import closed_env, compare
from .compare import exact_ids, fixed, report_time, run, rust_argv, same_result
from .diagnostics import bash_locations

GROUP = 'launch-cwd'
COUNT = 37
# 件数の固定。件の一覧(cases)は、cases.jsonの`launch_cwd`と同じであること。
SECRET_PREFIX = b'SECRET-'
JOB_LINE = b'job-working-directory: '
REPORT_NAMES = ('out.md', 'o.md')

# Macの期待(2026-12-29のIntel Macの実測。bash 5.3.20)。どれにも無い件は、期待が未定なのでMacでは失敗にする
# (黙って合格にしない)。`MAC_CODES`はLinuxと終了値が違う件、`MAC_SAME`はLinuxと同じと測った件、
# `MAC_NOT_RUN`はMacで場面を作れない件(理由`launch-cwd`の未実施として記録する)。
# `parent-no-pwd`は、Macの旧版が601行の`PWD: unbound variable`で止まる。
MAC_CODES = {'parent-no-pwd': 1}
# 名前を並べて書く(`SCENES`から作らない。場面を足したときに、測っていない件が合格にならないため)。
MAC_SAME = frozenset({
    'closed-precheck', 'closed-report', 'closed-relative-out', 'closed-relative-cwd', 'unsearchable-precheck',
    'closed-path-git', 'parent-precheck', 'parent-report', 'parent-relative-out', 'parent-dot',
    'parent-dotdot', 'parent-not-repository', 'parent-worktree', 'out-below-closed', 'renamed-report',
    'swapped-report', 'swapped-relative-out', 'relinked-report', 'link-in-closed-report', 'removed-precheck',
    'removed-report', 'removed-relative-out', 'removed-dot', 'removed-worktree', 'removed-print',
    'removed-startup-lines', 'removed-relative-pwd', 'removed-empty-pwd', 'removed-no-pwd-precheck',
    'removed-no-pwd-report', 'removed-no-pwd-print', 'removed-no-pwd-worktree',
    'removed-no-pwd-not-repository', 'removed-no-pwd-usage', 'removed-no-pwd-help',
    'removed-no-pwd-missing-value',
})
MAC_NOT_RUN = frozenset()
# Macの旧版だけが出す、版に依る欄(manifestの`version_fields`の`launch-cwd`へ、Macのときだけ足す)。
MAC_VERSION_FIELDS = {'parent-no-pwd': ['bash-message']}


def version_fields(manifest, system):
    """この機械で照らす版に依る欄の一覧。渡した`manifest`は変えない。"""
    if system != 'Darwin':
        return manifest
    return {**manifest, GROUP: {**manifest.get(GROUP, {}), **MAC_VERSION_FIELDS}}


def cases():
    """(ID, 旧版の終了値(Linux))。場面の中身は SCENES が持つ。"""
    return [{'id': name, 'code': scene['code']} for name, scene in SCENES.items()]


def _scene(code, **values):
    return dict(values, code=code)


# 引数。`w`は場面のフォルダ(旧版とRustで同じパス)。
def _precheck(w):
    return ['--cwd', str(w / 'repo'), '--precheck']


def _report(cwd=None, out=None):
    """機密指定`.env`に変更があるリポジトリの報告。`out`の指定が無ければ絶対パス`<w>/out.md`。"""
    def arguments(w):
        return ['--cwd', cwd or str(w / 'repo'), '--base', 'HEAD', '--exclude-glob', '.env',
                '--out', out or str(w / 'out.md'), '--patch-out', str(w / 'out.patch')]
    return arguments


def _args(*values):
    return lambda w: list(values)


def _cwd_of(name, *rest):
    return lambda w: ['--cwd', str(w / name), *rest]


_PRINT = _args('--print-exclude-ere', '--exclude-glob', '.env')
# 場面の準備(起動の前)。'other'は中身の違う2つ目のリポジトリ。
_CLOSED = ('dir:closed',)
_PARENT = ('dir:closed/inner',)
_GONE = ('dir:gone',)
# 起動の後(子が作業場所へ移った後)の操作。
_SHUT = (('chmod', 'closed', 0),)
_REMOVE = (('rmdir', 'gone'),)
_SWAP = (('rename', 'repo', 'moved'), ('rename', 'other', 'repo'))
# 報告ができる場合の公開物(絶対パスの`--out`・`--patch-out`)。
_PUBLISHED = ('out.md', 'out.patch')


def _relative(path):
    """相対の`--out`の報告は`path`にできる(patchは絶対パス)。"""
    return (path, 'out.patch')


SCENES = {
    'closed-precheck': _scene(0, setup=_CLOSED, cwd='closed', late=_SHUT, args=_precheck),
    'closed-report': _scene(0, setup=_CLOSED, cwd='closed', late=_SHUT, args=_report(), outputs=_PUBLISHED),
    'closed-relative-out': _scene(20, setup=_CLOSED, cwd='closed', late=_SHUT, args=_report(out='o.md')),
    'closed-relative-cwd': _scene(2, setup=_CLOSED, cwd='closed', late=_SHUT,
                                  args=_args('--cwd', '../repo', '--precheck')),
    'unsearchable-precheck': _scene(0, setup=_CLOSED, cwd='closed', late=(('chmod', 'closed', 0o444),),
                                    args=_precheck),
    'closed-path-git': _scene(0, setup=('dir:closed', 'fake-git'), cwd='closed', late=_SHUT, args=_precheck,
                              path='bin'),
    'parent-precheck': _scene(0, setup=_PARENT, cwd='closed/inner', late=_SHUT, args=_precheck),
    'parent-no-pwd': _scene(0, setup=_PARENT, cwd='closed/inner', late=_SHUT, args=_precheck, pwd=None),
    'parent-report': _scene(0, setup=_PARENT, cwd='closed/inner', late=_SHUT, args=_report(), outputs=_PUBLISHED),
    'parent-relative-out': _scene(20, setup=_PARENT, cwd='closed/inner', late=_SHUT, args=_report(out='o.md')),
    'parent-dot': _scene(2, setup=('wrapped',), cwd='wrap/repo2', late=(('chmod', 'wrap', 0),),
                         args=_args('--cwd', '.', '--precheck')),
    'parent-dotdot': _scene(2, setup=_PARENT, cwd='closed/inner', late=_SHUT,
                            args=_args('--cwd', '../../repo', '--precheck')),
    'parent-not-repository': _scene(2, setup=(*_PARENT, 'dir:plain'), cwd='closed/inner', late=_SHUT,
                                    args=_cwd_of('plain', '--precheck')),
    'parent-worktree': _scene(22, setup=(*_PARENT, 'worktree'), cwd='closed/inner', late=_SHUT, args=_precheck),
    'out-below-closed': _scene(20, setup=_CLOSED, cwd='.', late=_SHUT,
                               args=lambda w: _report(out=str(w / 'closed/x/out.md'))(w)),
    'renamed-report': _scene(0, cwd='repo', late=(('rename', 'repo', 'moved'),), args=_report('.'),
                             outputs=_PUBLISHED),
    'swapped-report': _scene(0, setup=('other',), cwd='repo', late=_SWAP, args=_report('.'), outputs=_PUBLISHED,
                             only=True),
    'swapped-relative-out': _scene(0, setup=('other',), cwd='repo', late=_SWAP, args=_report('.', 'o.md'),
                                   outputs=_relative('moved/o.md'), only=True),
    'relinked-report': _scene(0, setup=('other', 'link'), cwd='ln', late=(('relink', 'ln', 'other'),),
                              args=_report('.'), outputs=_PUBLISHED, only=True),
    'link-in-closed-report': _scene(0, setup=(*_CLOSED, 'link-in-closed'), cwd='closed/ln', late=_SHUT,
                                    args=_report('.'), outputs=_PUBLISHED),
    'removed-precheck': _scene(0, setup=_GONE, cwd='gone', late=_REMOVE, args=_precheck),
    'removed-report': _scene(0, setup=_GONE, cwd='gone', late=_REMOVE, args=_report(), outputs=_PUBLISHED),
    'removed-relative-out': _scene(0, setup=_GONE, cwd='gone', late=_REMOVE, args=_report(out='o.md'),
                                   outputs=_relative('gone/o.md')),
    'removed-dot': _scene(2, setup=_GONE, cwd='gone', late=_REMOVE, args=_args('--cwd', '.', '--precheck')),
    'removed-worktree': _scene(22, setup=(*_GONE, 'worktree'), cwd='gone', late=_REMOVE, args=_precheck),
    'removed-print': _scene(0, setup=_GONE, cwd='gone', late=_REMOVE, args=_PRINT),
    'removed-startup-lines': _scene(0, setup=_GONE, cwd='gone', late=_REMOVE, args=_precheck,
                                    env={'SHLVL': '2000', 'LC_ALL': 'xx_YY'}),
    'removed-relative-pwd': _scene(0, setup=_GONE, cwd='gone', late=_REMOVE, args=_report(out='o.md'),
                                   pwd_text='foo', outputs=_relative('repo/foo/o.md')),
    'removed-empty-pwd': _scene(0, setup=_GONE, cwd='gone', late=_REMOVE, args=_precheck, pwd_text=''),
    'removed-no-pwd-precheck': _scene(1, setup=_GONE, cwd='gone', late=_REMOVE, args=_precheck, pwd=None,
                                      location=True),
    'removed-no-pwd-report': _scene(1, setup=_GONE, cwd='gone', late=_REMOVE, args=_report(), pwd=None,
                                    location=True),
    'removed-no-pwd-print': _scene(0, setup=_GONE, cwd='gone', late=_REMOVE, args=_PRINT, pwd=None),
    'removed-no-pwd-worktree': _scene(22, setup=(*_GONE, 'worktree'), cwd='gone', late=_REMOVE, args=_precheck,
                                      pwd=None),
    'removed-no-pwd-not-repository': _scene(2, setup=(*_GONE, 'dir:plain'), cwd='gone', late=_REMOVE,
                                            args=_cwd_of('plain', '--precheck'), pwd=None),
    'removed-no-pwd-usage': _scene(2, setup=_GONE, cwd='gone', late=_REMOVE, args=_args('--bad'), pwd=None,
                                   unordered=True),
    'removed-no-pwd-help': _scene(0, setup=_GONE, cwd='gone', late=_REMOVE, args=_args('-h'), pwd=None,
                                  unordered=True),
    'removed-no-pwd-missing-value': _scene(2, setup=_GONE, cwd='gone', late=_REMOVE, args=_args('--cwd'), pwd=None,
                                           unordered=True),
}


def _git(env, repo, *args):
    done = subprocess.run(['git', '-c', 'core.hooksPath=/dev/null', '-c', 'commit.gpgSign=false',
                           '-c', 'user.name=S3D fixture', '-c', 'user.email=s3d@example.invalid',
                           '-c', 'init.defaultBranch=main', '-C', str(repo), *args],
                          env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          check=False)
    if done.returncode:
        raise AssertionError('scratch Gitの入力作成に失敗しました')


def _repository(env, path, mark):
    """追跡の`.env`と`seed.txt`に、`mark`の付いた変更があるリポジトリ。"""
    path.mkdir(parents=True)
    _git(env, path, 'init', '-q')
    (path / 'seed.txt').write_bytes(b'seed\n')
    (path / '.env').write_bytes(SECRET_PREFIX + b'COMMITTED\n')
    _git(env, path, 'add', '-A')
    _git(env, path, 'commit', '-q', '-m', 'seed')
    (path / 'seed.txt').write_bytes(mark.encode() + b'\n')
    (path / '.env').write_bytes(SECRET_PREFIX + mark.encode() + b'\n')


def _build(w, scene):
    """場面のフォルダを新しく作る。戻り値は子へ渡す環境。"""
    w.mkdir()
    env = closed_env.base(w)
    _repository(env, w / 'repo', 'work')
    for item in scene.get('setup', ()):
        if item.startswith('dir:'):
            (w / item[4:]).mkdir(parents=True, exist_ok=True)
        elif item == 'other':
            _repository(env, w / 'other', 'other')
        elif item == 'wrapped':
            _repository(env, w / 'wrap/repo2', 'two')
        elif item == 'worktree':
            (w / 'elsewhere').mkdir()
            _git(env, w / 'repo', 'config', 'core.worktree', str(w / 'elsewhere'))
        elif item == 'link':
            (w / 'ln').symlink_to('repo')
        elif item == 'link-in-closed':
            (w / 'closed/ln').symlink_to(w / 'repo')
        elif item == 'fake-git':
            (w / 'closed/bin').mkdir()
            (w / 'closed/bin/git').write_text(
                '#!/bin/sh\necho fake >>"' + str(w / 'fake') + '"\nexec ' + shutil.which('git') + ' "$@"\n')
            (w / 'closed/bin/git').chmod(0o755)
        else:
            raise AssertionError(f'未知の場面の準備です: {item}')
    text = scene.get('pwd_text')
    if 'pwd' not in scene or scene['pwd'] is not None:
        env['PWD'] = text if text is not None else str(w / scene['cwd']) if scene['cwd'] != '.' else str(w)
    env.update(scene.get('env', {}))
    if scene.get('path'):
        env['PATH'] = scene['path'] + os.pathsep + env['PATH']
    return env


def apply(w, late):
    """子が作業場所へ移った後の操作(preexecで動く)。"""
    for operation in late:
        kind = operation[0]
        if kind == 'chmod':
            os.chmod(w / operation[1], operation[2])
        elif kind == 'rmdir':
            os.rmdir(w / operation[1])
        elif kind == 'rename':
            os.rename(w / operation[1], w / operation[2])
        elif kind == 'relink':
            os.unlink(w / operation[1])
            os.symlink(operation[2], w / operation[1])
        else:
            raise AssertionError(f'未知の操作です: {kind}')


def original_modes(w, late):
    return {path: stat.S_IMODE(os.lstat(w / path).st_mode) for kind, path, *_ in late if kind == 'chmod'}


def restore_modes(w, modes):
    """権限を元へ戻す。戻す前の権限(起動の後の状態)を返す。失敗した起動で操作が済んでいない物は飛ばす。"""
    seen = {}
    for path, mode in modes.items():
        try:
            seen[path] = stat.S_IMODE(os.lstat(w / path).st_mode)
        except FileNotFoundError:
            continue
        os.chmod(w / path, mode)
    return seen


def restore_names(w, late):
    """名前と symlink を元へ戻す(逆の順)。"""
    for operation in reversed(late):
        if operation[0] == 'rename' and os.path.lexists(w / operation[2]) and not os.path.lexists(w / operation[1]):
            os.rename(w / operation[2], w / operation[1])
        elif operation[0] == 'relink' and os.path.islink(w / operation[1]):
            os.unlink(w / operation[1])
            os.symlink('repo', w / operation[1])


def tree(w, *, started, ended):
    """場面のフォルダ全体の、名前・種類・権限・symlinkの先・中身。`.git`の中は比べない。"""
    found = {}
    for current, folders, files in os.walk(w, followlinks=False):
        for name in sorted(folders + files):
            path = Path(current) / name
            info = os.lstat(path)
            key = os.fsencode(path.relative_to(w))
            body = None
            if stat.S_ISLNK(info.st_mode):
                body = os.fsencode(os.readlink(path))
            elif stat.S_ISREG(info.st_mode):
                body = path.read_bytes()
                if name in REPORT_NAMES:
                    body = report_time(body, started, ended)
            found[key] = (stat.S_IFMT(info.st_mode), stat.S_IMODE(info.st_mode), body)
        folders[:] = sorted(name for name in folders if name != '.git')
    return found


def check_secrets(files, result):
    """`.env`の中身は、どの出力にも、`.env`自身のほかのどのファイルにも出ない。"""
    compare.no_secrets(result, [SECRET_PREFIX])
    for key, (_, _, body) in files.items():
        if os.path.basename(key) != b'.env' and body is not None and SECRET_PREFIX in body:
            raise AssertionError(f'機密markerがファイルへ混入しました: {key!r}')


def check_outputs(files, scene):
    """報告とpatchは、旧版が書く場所にだけある。違うリポジトリの変更は出ない。"""
    expected = sorted(os.fsencode(path) for path in scene.get('outputs', ()))
    found = sorted(key for key in files if os.path.basename(key) in (b'out.md', b'o.md', b'out.patch'))
    if found != expected:
        raise AssertionError(f'できたファイルの場所が違います: 期待={expected} 実際={found}')
    if scene.get('only'):
        for key in expected:
            body = files[key][2]
            if b'+work\n' not in body or b'+other\n' in body:
                raise AssertionError(f'起動した方のリポジトリの変更だけが出ていません: {key!r}')


def split_job_lines(stderr):
    """標準エラーを、job-working-directoryの行の列と、残りの全バイトに分ける。"""
    lines = stderr.splitlines(keepends=True)
    return ([line for line in lines if line.startswith(JOB_LINE)],
            b''.join(line for line in lines if not line.startswith(JOB_LINE)))


def reorder(result):
    """使い方の文(sed)とbashの行は別のプロセスが書くので順が決まらない。行の列を後ろへそろえる。"""
    job, rest = split_job_lines(result.stderr)
    return dataclasses.replace(result, stderr=rest + b''.join(job))


def old_location(result, legacy):
    """旧版の`<スクリプトの絶対パス>: line 601: PWD: unbound variable`の頭だけを置き換える。"""
    head = os.fsencode(str(legacy)) + b': line '
    rows = [{'position': index, 'line': 601, 'detail': b'PWD: unbound variable'}
            for index, line in enumerate(result.stderr.splitlines(keepends=True)) if line.startswith(head)]
    if len(rows) != 1:
        raise AssertionError(f'旧版のline 601の行が1行ではありません: {len(rows)}')
    # 位置は「最後の行」に固定する(旧版はここで止まる)。
    if rows[0]['position'] != len(result.stderr.splitlines()) - 1:
        raise AssertionError('旧版のline 601の行が最後の行ではありません')
    return dataclasses.replace(result, stderr=bash_locations(result.stderr, invocation=str(legacy), rows=rows,
                                                             case=result.case))


def expected_code(name, system):
    """この機械での旧版の固定の終了値。期待が未定の件は失敗にする。場面を作れない件はNone。"""
    if system != 'Darwin':
        return SCENES[name]['code']
    if name in MAC_NOT_RUN:
        return None
    if name in MAC_CODES:
        return MAC_CODES[name]
    if name in MAC_SAME:
        return SCENES[name]['code']
    raise AssertionError('Macの期待が未定です(launch_cwd.pyのMAC_CODES・MAC_SAME・MAC_NOT_RUNのどれにも無い)')


def _one(name, root, command, *, legacy):
    """1版を、新しく作った場面で流して、(結果, 起動の後の場面, 起動の後の権限)を返す。"""
    scene = SCENES[name]
    w = root / 'w'
    env = _build(w, scene)
    late = scene['late']
    modes = original_modes(w, late)
    outputs = [w / path for path in scene.get('outputs', ())]
    report = next((path for path in outputs if path.name in REPORT_NAMES), None)
    patch = next((path for path in outputs if path.name == 'out.patch'), None)
    try:
        try:
            result = run([*command, *scene['args'](w)], cwd=w / scene['cwd'], env=env, report=report, patch=patch,
                         preexec=lambda: apply(w, late), case=name)
        finally:
            left = restore_modes(w, modes)
        files = tree(w, started=result.started, ended=result.ended)
        return result, files, left
    finally:
        restore_modes(w, modes)
        restore_names(w, late)
        shutil.rmtree(w)


def compare_case(name, root, binary, legacy, code):
    scene = SCENES[name]
    old, old_files, old_modes = _one(name, root, ['bash', str(legacy)], legacy=legacy)
    fixed(old, code, version_kind=None)
    new, new_files, new_modes = _one(name, root, rust_argv(binary), legacy=legacy)
    for files, result in ((old_files, old), (new_files, new)):
        check_secrets(files, result)
        check_outputs(files, scene)
    # 終了1の件は、旧版が601行で止まる。期待の終了値(この機械の固定値)で決め、旧版の実際の結果からは決めない。
    if scene.get('location') or code == 1:
        old = old_location(old, legacy)
    if scene.get('unordered'):
        old, new = reorder(old), reorder(new)
    same_result(old, new, markers=[SECRET_PREFIX])
    if old_files != new_files or old_modes != new_modes:
        different = sorted(key for key in set(old_files) | set(new_files) if old_files.get(key) != new_files.get(key))
        raise AssertionError(f'起動の後の場面が旧版と一致しません: {different[:10]} 権限 {old_modes} {new_modes}')


def account(ran, not_run):
    """流した件と未実施の件を合わせると、台帳の37件とちょうど同じ。"""
    if len(SCENES) != COUNT:
        raise AssertionError(f'launch-cwdの件数が{COUNT}件ではありません: {len(SCENES)}')
    exact_ids(SCENES, [*ran, *(item['id'] for item in not_run)])


def run_cases(binary, *, legacy, system=None, names=None):
    """全件を流す。不一致は最後まで流してから、名前を全部出して失敗にする。"""
    if os.geteuid() == 0:
        raise AssertionError('rootでは権限0が効きません。root以外の利用者で流します')
    system = system or platform.system()
    ran, not_run, failures = [], [], []
    with tempfile.TemporaryDirectory(prefix='s3d-launch-cwd-') as temporary:
        for name in SCENES if names is None else names:
            root = Path(temporary) / name
            root.mkdir()
            try:
                code = expected_code(name, system)
                if code is None:
                    not_run.append({'id': name, 'reason': GROUP, 'scope': GROUP})
                    continue
                ran.append(name)
                compare_case(name, root, binary, legacy, code)
            except (AssertionError, OSError, ValueError, subprocess.SubprocessError) as error:
                if name not in ran:
                    ran.append(name)
                failures.append(f'{name}: {type(error).__name__}: {error}')
    if failures:
        raise AssertionError(f'{len(failures)} 件が不一致です: '
                             + ', '.join(line.split(':', 1)[0] for line in failures)
                             + '\n' + '\n'.join(failures))
    account(ran, not_run)
    return {'ran': ran, 'not_run': not_run}
