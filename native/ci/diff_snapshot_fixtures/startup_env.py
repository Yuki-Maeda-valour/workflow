"""bashが環境から読む変数のうち、旧版どおりに再現する部分(2026-11-12 09:58 追加の決定 3 の後の指示)。

- 起動時の警告: 範囲の外のBASH_COMPATと、整数でないか開いていない番号か読むだけの番号のBASH_XTRACEFDで、
  bash 5.2.21が出す英語の警告(先頭は固定名bash)。この変数だけをケースの許可一覧で明示して渡し、一覧の検査の
  例外にする。旧版の標準エラーの頭が固定の警告と同じことで、値が警告だけ(効果なし)の値であることを確かめる。
- 実行中に値を作る変数が子へ渡る値: 基準の容器で観測した旧版の値と比べる。RANDOM・SRANDOM・BASHPID・
  BASH_COMMAND・BASH_SUBSHELL・HISTCMD は子へ渡らない。SECONDS は受け継いだ文字列のまま渡る。
  EPOCHSECONDS・EPOCHREALTIME は06:58の決定のとおり、表記の形と実行の始めから終わりの間にあることを確かめ、
  ほかの全部を比べる。LINENO は旧版が子の環境を組み直した行の値(決まった値)になり、全バイトで比べる。
  組み直す時と行は流れで変わるので、通常・profileのほかに、組み直しの印や行が変わる流れ(LINENO_SETUPS)を
  LINENO だけを足して比べる。値は基準の bash 5.2.21 に合わせる(bash 5.1 は組み直す時が違う)。版に依る欄
  (「ID:LINENO」)として記録し、基準でない機械では欄を比べずに失敗として記録する。
"""
import hashlib
import os
from pathlib import Path
import re

from . import closed_env, review_cases
from .compare import VERSION_MASKED, note_field, run, rust_argv, same_result, unchanged, version_tolerates

GROUP = 'startup-env'
DYNAMIC = ('SECONDS', 'RANDOM', 'SRANDOM', 'BASHPID', 'EPOCHSECONDS', 'EPOCHREALTIME', 'BASH_COMMAND',
           'BASH_SUBSHELL', 'HISTCMD', 'LINENO')
TIME_FORMS = {b'EPOCHSECONDS': re.compile(rb'[0-9]+'), b'EPOCHREALTIME': re.compile(rb'[0-9]+\.[0-9]{6}')}
COMPAT = b': compatibility value out of range\n'
INVALID = b': invalid value for trace file descriptor\n'


def _warning(name, value, tail):
    return 'bash: ' + name + ': ' + value + tail.decode()


def cases():
    items = []

    def add(name, variant, **values):
        items.append(dict(id='startup-env-' + name, group=GROUP, kind='startup-env', variant=variant, **values))
    # 基準の容器(bash 5.2.21)で観測した警告。空の値は警告も効果も無い。
    for name, value in (('99', '99'), ('5-3', '5.3'), ('30', '30'), ('3-0', '3.0'), ('abc', 'abc'), ('5-10', '5.10'),
                        ('051', '051'), ('53', '53'), ('space', ' 51'), ('empty', '')):
        add('compat-' + name, 'warning', env={'BASH_COMPAT': value},
            warning=_warning('BASH_COMPAT', value, COMPAT) if value else '')
    for name, value in (('abc', 'abc'), ('closed', '99'), ('space', ' 99'), ('plus', '+99'), ('wrap', '4294967395'),
                        ('negative', '-1'), ('overflow', '99999999999999999999'), ('suffix', '2x'), ('empty', '')):
        add('xtracefd-' + name, 'warning', env={'BASH_XTRACEFD': value},
            warning=_warning('BASH_XTRACEFD', value, INVALID) if value else '')
    # 番号は比較器が読むだけで開いた番号(<FD>を実行の時に替える)。
    add('xtracefd-readonly', 'readonly', env={'BASH_XTRACEFD': '<FD>'},
        warning='bash: BASH_XTRACEFD: <FD>: cannot open as FILE\n')
    add('order', 'warning', env={'SHLVL': '999', 'BASH_XTRACEFD': 'abc', 'BASH_COMPAT': '99', 'LC_ALL': 'xx_XX.UTF-8'},
        warning='bash: warning: shell level (1000) too high, resetting to 1\n'
                + _warning('BASH_XTRACEFD', 'abc', INVALID) + _warning('BASH_COMPAT', '99', COMPAT)
                + 'bash: warning: setlocale: LC_ALL: cannot change locale (xx_XX.UTF-8)\n')
    values = {'SECONDS': '100', 'RANDOM': '5', 'SRANDOM': '6', 'BASHPID': '8', 'EPOCHSECONDS': '9',
              'EPOCHREALTIME': '10.5', 'BASH_COMMAND': 'cmd', 'BASH_SUBSHELL': '3', 'HISTCMD': '4', 'LINENO': '7'}
    add('dynamic-normal', 'dynamic', env=values)
    add('dynamic-profile', 'dynamic', env=values, profile=True)
    add('dynamic-odd', 'dynamic', env={'SECONDS': ' 7x', 'RANDOM': '', 'SRANDOM': 'x', 'BASHPID': '',
                                       'EPOCHSECONDS': '', 'EPOCHREALTIME': 'x', 'BASH_COMMAND': '',
                                       'BASH_SUBSHELL': '-1', 'HISTCMD': 'x', 'LINENO': ''})
    for setup in LINENO_SETUPS:
        add('lineno-' + setup, 'lineno', env={'LINENO': '7'}, setup=setup)
    return items


# LINENO の組み直しの印・行が通常の流れと変わる流れ(旧版の行)。基準の容器の旧版の値と全バイトで比べる。
LINENO_SETUPS = (
    'precheck',         # build_ere が無い: 最初の組み直しは 809
    'exclude-only',     # --exclude だけ: 752 の printf|grep
    'pre-untracked',    # 929 の read が印を付け、950 で組み直す
    'pager',            # 988 の $(sanitize …) で組み直し、1014 からはその値
    'promisor',         # 997 の $(sanitize …) で組み直し、858 の git version もその値
    'info-attributes',  # 1039 の read が印を付け、1083 で組み直す
    'filter-unset',     # 1162 の read が印を付け、1180 で組み直す(改竄の疑いで 22)
    'sparse',           # 1210・1213・1228・1488(子の一時の代入)・1489
    'accept',           # 1300 の export が印を付け、1301 で組み直す
    'subgit',           # 1790 の $(path_field …) で組み直し、1796 からはその値
    'gitignore',        # 1840 の $(path_field …) で組み直し、2 回目の 1832 はその値
)


def _lineno_args(setup, f, legacy):
    """LINENO_SETUPS の流れになるようにfixtureを整え、引数を返す。"""
    patch = ['--patch-out', str(f.patch)]
    if setup == 'precheck':
        return ['--cwd', str(f.repo), '--precheck']
    if setup == 'exclude-only':
        return ['--cwd', str(f.repo), '--base', f.base, '--out', str(f.out), '--exclude', r'(^|/)\.env($|/)', *patch]
    if setup == 'pre-untracked':
        listing = f.root / 'pre-untracked.z'
        listing.write_bytes(b'untracked.txt\0')
        digest = hashlib.sha256(listing.read_bytes()).hexdigest()
        return [*f.normal(), *patch, '--pre-untracked', str(listing), '--pre-untracked-sha256', digest]
    if setup == 'pager':
        f.git('config', 'core.pager', 'less')
    elif setup == 'promisor':
        f.git('config', 'remote.origin.promisor', 'true')
    elif setup == 'info-attributes':
        (f.repo / '.git/info').mkdir(exist_ok=True)
        (f.repo / '.git/info/attributes').write_bytes(b'*.txt text\n')
    elif setup == 'filter-unset':
        f.git('config', 'filter.unspecified.clean', 'cat')
    elif setup == 'sparse':
        review_cases.sparse(f, 3)
        (f.repo / 'seed.txt').write_bytes(b'environment probe change\n')
    elif setup == 'accept':
        f.git('config', 'filter.foo.clean', 'cat')
        first = run(['bash', str(legacy), '--cwd', str(f.repo), '--precheck'], cwd=f.root, env=f.env)
        digest = [line for line in first.stderr.decode().splitlines() if line.startswith('承認ダイジェスト: ')]
        if first.returncode != 22 or len(digest) != 1:
            raise AssertionError('承認ダイジェストを1回だけ得られません')
        return [*f.normal(), *patch, '--accept', digest[0].split(': ', 1)[1]]
    elif setup == 'subgit':
        (f.repo / 'module').mkdir()
        f.git('-C', 'module', 'init', '-q')
        f.git('-C', 'module', 'commit', '-q', '--allow-empty', '-m', 'module')
        oid = f.git('-C', 'module', 'rev-parse', 'HEAD').strip().decode()
        f.git('update-index', '--add', '--cacheinfo', f'160000,{oid},module')
        f.git('commit', '-q', '-m', 'gitlink')
        f.base = f.git('rev-parse', 'HEAD').strip().decode()
    elif setup == 'gitignore':
        (f.repo / '.gitignore').write_bytes(b'ignored.log\n')
        (f.repo / 'ignored.log').write_bytes(b'ignored\n')
    else:
        raise NotImplementedError(setup)
    return [*f.normal(), *patch]


def _names(case):
    return [name for name in case['env'] if name not in ('SHLVL', 'LC_ALL')]


def _check_warning(case, old, fd=None):
    """旧版の標準エラーの頭の、bashの行が固定の警告と同じ(値が警告だけの値である)ことを確かめる。"""
    head = b''.join(line for line in old.stderr.splitlines(keepends=True)[:4] if line.startswith(b'bash: '))
    expected = case['warning'].replace('<FD>', str(fd)).encode()
    if head != expected:
        # 基準でない機械の版に依る警告。manifestの版に依る欄を持つケースだけ、次を許して記録する(基準の機械では厳しいまま)。
        # (1) bash-startup-warning: setlocaleの警告の行が、基準の行の頭(括弧の閉じまで)の後ろに`: <理由の文>`が付く形
        #     (Darwinのlibcでは`: No such file or directory`が付く)。ほかの行・行の順は変えない。
        # (2) bash-message: 範囲の外のBASH_COMPATなどの警告が、bashの版で消える(5.3は5.3・53を範囲内とし、警告を出さない)。
        #     実際の警告の行が基準の観測の行の部分集合(警告が消えるだけ)。別の文・足された警告は落とす。
        # 旧版とRustの標準エラーは、版に依る行(`bash: `で始まる行)を除いて比べる(compare.version_masked)。
        relaxed = head
        if version_tolerates(old.case, 'bash-startup-warning'):
            relaxed = b''.join(_without_locale_reason(line) for line in head.splitlines(keepends=True))
        if relaxed == expected and relaxed != head:
            kinds = ('bash-startup-warning',)
        elif version_tolerates(old.case, 'bash-message') \
                and set(relaxed.splitlines(keepends=True)) <= set(expected.splitlines(keepends=True)):
            kinds = ('bash-message',) + (('bash-startup-warning',) if relaxed != head else ())
        else:
            raise AssertionError(f'旧版の起動時の警告が固定の文と違います: 期待={expected[:300]!r} 実際={head[:300]!r}')
        VERSION_MASKED.add(old.case)
        # 警告が消えた・文が変わった版でも、manifestの欄を観測として記録する。
        for kind in kinds:
            note_field(old.case, kind)


LOCALE_WARNING = re.compile(rb'(bash: warning: setlocale: [^\n]*?\))(?:: [^\n]+)?\n')


def _without_locale_reason(line):
    """setlocaleの警告の行だけ、括弧の閉じの後ろの`: <理由の文>`を外す。ほかの行はそのまま返す。"""
    found = LOCALE_WARNING.fullmatch(line)
    return found.group(1) + b'\n' if found else line


def _timed(calls, began, ended):
    """時刻で変わる値: 表記の形と、実行の始めから終わりの間にあることを確かめ、印へ替える。"""
    result = []
    for tool, call_args, environment in calls:
        environment = dict(environment)
        for name, form in TIME_FORMS.items():
            if name not in environment:
                continue
            value = environment[name]
            if not form.fullmatch(value):
                raise AssertionError(f'{name.decode()} の表記の形が違います: {value!r}')
            moment = float(value)
            if not began - 1e-6 <= moment <= ended + 1e-6 and not int(began) <= moment <= ended + 1:
                raise AssertionError(f'{name.decode()} が実行の始めから終わりの間にありません: {value!r}')
            environment[name] = b'<TIME>'
        result.append((tool, call_args, environment))
    return result


def run_case(case, f, binary, legacy):
    variant = case['variant']
    with closed_env.case_names(_names(case)):
        if variant == 'warning':
            old, new = review_cases.env_probe(case, f, binary, legacy)
            _check_warning(case, old)
            return old, new
        if variant == 'dynamic':
            return review_cases.env_probe(case, f, binary, legacy, varying=_timed)
        if variant == 'lineno':
            return review_cases.env_probe(case, f, binary, legacy,
                                          setup=lambda fixture: _lineno_args(case['setup'], fixture, legacy))
        if variant == 'readonly':
            return _readonly(case, f, binary, legacy)
    raise NotImplementedError(variant)


def _readonly(case, f, binary, legacy):
    """読むだけで開いた番号を渡す。fdopenの警告だけで、効果は無い。"""
    (f.repo / 'seed.txt').write_bytes(b'startup env change\n')
    args = [*f.normal(), '--patch-out', str(f.patch)]
    descriptor = os.open(os.devnull, os.O_RDONLY)
    try:
        env = dict(f.env, BASH_XTRACEFD=str(descriptor))
        results = []
        for command in (['bash', str(legacy)], rust_argv(binary)):
            f.clean_outputs()
            before = f.input_state()
            results.append(run([*command, *args], cwd=f.root, env=env, report=f.out, patch=f.patch,
                               pass_fds=(descriptor,)))
            unchanged(before, f.input_state())
    finally:
        os.close(descriptor)
    old, new = results
    _check_warning(case, old, descriptor)
    same_result(old, new)
    return old, new
