#!/usr/bin/env python3
"""check_bash_text.py の自己検査。bash も Rust も流さず、決まった答えを返す代わりの物で、落ちるべき所で落ちるかを確かめる。"""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_bash_text as target  # noqa: E402

MARKS = {'ASCII': '5,0,2', 'UTF-8': '3,0,2', 'EUC-JP': '4,0,1', 'ISO-8859-1': '5,1,2'}
SMALL = [('代表', [b'a', b'\xe3\n--ro']), ('SCHEMA_BLOCK', [b'x']), ('ランダム', [b'\xa1\xa1', b'b c'])]


def answer(value):
    return (b'r0\n' + value.replace(b'\n', b' '), b'N', str(len(value)).encode(), target.cd_name(value))


def alias_of(name):
    """(データの文字コード, 頼んだ名前)。別名を全部試すフォルダのとき。"""
    base, _, wanted = name.partition('.')
    return next((codeset for codeset, folder in target.SWEEP.items() if folder == base), None), wanted


def alias_choice(pairs, folder):
    """別名のケースの代わりの答え: (文字コードの名前, 警告が出たか)。"""
    codeset, wanted = alias_of(dict(pairs).get('LC_ALL', ''))
    if codeset is None:
        return 'ASCII', False
    known = any(row[0] == codeset and wanted in row for row in target.alias_table())
    return ('ASCII' if not known or codeset.startswith('ANSI') else codeset), not known


def broken_choice(pairs, folder):
    """壊れたデータのケースの (bash が使う文字コード, 止まるか)。無ければ `None`。"""
    return next(((used, stops) for listed, used, stops in target.broken_cases() if folder and listed == pairs), None)


def codeset_of(system, pairs):
    """代わりの物の決め方(Linux は、両方の側で同じなら中身は問わない)。"""
    if system == 'mac':
        return target.mac_choice(pairs)
    names = {name: codeset for codeset, name in target.NAMES[system].items()} | {'en_US': 'ISO-8859-1'}
    for key in ('LC_ALL', 'LC_CTYPE', 'LANG'):
        if dict(pairs).get(key) in names:
            return names[dict(pairs)[key]]
    return 'ASCII'


def noname_case(pairs, folder):
    """文字コードの名前が空の件の (bash の答え, Rust の文字コード)。無ければ `None`。"""
    return next(((old, new) for name, old, new in target.noname_cases() if folder and [('LC_ALL', name)] == pairs), None)


def empty_codeset(pairs):
    """標準の置き場が空のときの、名前の文字コード。"""
    return dict(target.EMPTY_CASES)[dict(pairs)['LC_ALL']]


def empty_stop(pairs):
    """標準の置き場が空で、項目の数が合わない件の、bash の (文字コード, 警告)。無ければ `None`。"""
    return next((used for key, name, used in target.EMPTY_STOPS if [(key, name)] == pairs), None)


LINKED = {'version': '5.2.21(1)-release', 'libintl': '/opt/homebrew/opt/gettext/lib/libintl.8.dylib'}


class FakeBash:
    def __init__(self, system):
        self.system, self.marks = system, dict(MARKS)
        self.unbound_in = {'ISO-8859-1'} | ({'UTF-8'} if system == 'mac' else set())
        self.read = [2, True]    # `bash -n` の結果
        self.wrong_marks = {}    # 環境の組 → 違う文字コード
        self.found = '5.2.21(1)-release'
        self.extra = []          # 表に無いのに受ける名前
        self.nonames = {}        # 文字コードの名前が空の件の、違う答え
        self.splits = {}         # 改行を含む `--command` の、違う終わり方
        self.empty = {}          # 標準の置き場が空のときの、違う答え

    def version(self):
        return self.found

    def values(self, name, values):
        return [answer(value) for value in values]

    def mark(self, pairs):
        return self.marks[self.wrong_marks.get(tuple(pairs)) or codeset_of(self.system, pairs)]

    def choice(self, pairs, folder, start=None):
        if start is target.run_empty and (stop := empty_stop(pairs)):
            return self.marks[self.empty.get(pairs[0], stop[0])], stop[1]
        if start is target.run_empty:
            return self.marks[self.empty.get(pairs[0][1], empty_codeset(pairs))], False
        key = ' '.join(f'{name}={value}' for name, value in pairs)
        if folder and key in target.ALIAS_STOPS:
            return {**self.marks, 'GBK': target.GBK_MARK}[target.ALIAS_STOPS[key][1]], False
        if broken := broken_choice(pairs, folder):
            return self.marks[broken[0]], False
        if noname := noname_case(pairs, folder):
            used, warned = self.nonames.get(pairs[0][1], noname[0])
            return self.marks[used], warned
        name, warned = alias_choice(pairs, folder)
        warned = warned and alias_of(dict(pairs).get('LC_ALL', ''))[1] not in self.extra
        return self.marks.get(name, '0,0,0'), warned

    def split(self, name):
        return self.splits.get(name, next(old for listed, old, _ in target.SPLIT_CASES if listed == name))

    def accepted(self, folder, base, names):
        return {name for name in names if not self.choice([('LC_ALL', f'{base}.{name}')], folder)[1]}

    def unbound(self, name, script):
        return any(target.NAMES[self.system][codeset] == name for codeset in self.unbound_in)

    def syntax(self, name):
        assert (self.system, name) == ('mac', 'ja_JP.eucJP')
        return self.read


class FakeFixture:
    def __init__(self, system):
        self.system = system
        self.change = None       # (値, 何番目の項目)
        self.wrong_choice = None
        self.wrong_codeset = 'UTF-8'
        self.splits = {}
        self.stop_exit = target.STOP_EXIT
        self.alias_changes = {}  # 環境の組の LC_ALL → 返す答え
        self.empty = {}          # 標準の置き場が空のときの、違う答え

    def choice(self, pairs, folder, start=None):
        if start is target.run_empty and empty_stop(pairs):
            return self.empty.get(pairs[0], (target.STOP_EXIT, target.UNUSABLE_TEXT, ''))
        if start is target.run_empty:
            return self.empty.get(pairs[0][1], (0, '', empty_codeset(pairs)))
        name = dict(pairs).get('LC_ALL')
        if folder and name in self.alias_changes:
            return self.alias_changes[name]
        key = ' '.join(f'{key}={value}' for key, value in pairs)
        if folder and key in target.ALIAS_STOPS:
            return target.STOP_EXIT, target.STOP_TEXT.format(target.ALIAS_STOPS[key][0]), ''
        if noname := noname_case(pairs, folder):
            return (0, '', noname[1]) if noname[1] else (target.STOP_EXIT, target.NAMELESS_TEXT, '')
        if broken := broken_choice(pairs, folder):
            return (target.STOP_EXIT, target.UNUSABLE_TEXT, '') if broken[1] else (0, '', broken[0])
        return 0, '', alias_choice(pairs, folder)[0]

    def split(self, name):
        return self.splits.get(name, next(new for listed, _, new in target.SPLIT_CASES if listed == name))

    def values(self, name, values):
        out = [answer(value) for value in values]
        if self.change and self.change[0] in values and name == target.NAMES[self.system]['EUC-JP' if self.system == 'linux' else 'UTF-8']:
            index, item = values.index(self.change[0]), self.change[1]
            out[index] = tuple(b'?' if at == item else part for at, part in enumerate(out[index]))
        known = {target.locale_name(self.system, codeset): codeset for codeset in target.codesets(self.system)}
        return known[name], out

    def codeset(self, pairs):
        found = self.wrong_codeset if pairs == self.wrong_choice else codeset_of(self.system, pairs)
        if self.system == 'mac' and found == 'EUC-JP':
            return f'停止 {self.stop_exit}: {target.STOP_TEXT.format("eucJP")}'
        return found if found != '動いた EUC-JP' else 'EUC-JP'

    def start(self, pairs, data=b''):
        given = dict(pairs)
        charmaps = {name: charmap for name, _, charmap in target.STOPPED}
        chosen = given.get('LC_ALL') or (given.get('LC_CTYPE') if 'LC_TIME' not in given else None)
        chosen = chosen if chosen in charmaps else given.get('LANG') if 'LC_ALL' not in given else None
        if chosen in charmaps:
            text = target.STOP_TEXT.format(charmaps[chosen]).encode()
            return subprocess.CompletedProcess([], self.stop_exit, b'', text)
        return subprocess.CompletedProcess([], 0, b'UTF-8\0', b'')


class CheckBashText(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(target, 'blocks', lambda codeset: SMALL)
        patch.start()
        self.addCleanup(patch.stop)
        table = target.alias_table()
        for name, value in (('alias_table', lambda: table),
                            ('gconv_names', lambda: ['UJIS', 'MS936', 'NEW-NAME'])):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def run_check(self, system='linux', bash=None, fixture=None, expected=None):
        """(終了値, 最後の行, 記録)。"""
        bash = bash or (None if expected else FakeBash(system))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            report, record = target.check(system, bash, fixture or FakeFixture(system), expected)
            code = target.finish(report, target.planned_count(system))
        return code, out.getvalue().splitlines()[-1], record

    def test_equal_results_pass(self):
        for system in ('linux', 'mac'):
            code, line, _ = self.run_check(system)
            self.assertEqual((code, line), (0, f'合格: {target.planned_count(system)} 件(不一致 0 件)'))

    def test_one_difference_in_each_item_fails(self):
        for block, values in SMALL:
            for item in range(4):
                fixture = FakeFixture('linux')
                fixture.change = (values[-1], item)
                code, line, _ = self.run_check(fixture=fixture)
                self.assertEqual(code, 1, (block, item))
                self.assertRegex(line, r'^不合格: \d+ 件のうち不一致 1 件$')

    def test_a_different_count_fails(self):
        report = target.Report()
        report.add(9)
        for wanted, code, text in ((9, 0, '合格: 9 件(不一致 0 件)'),
                                   (10, 1, '不合格: 件数が決まった数と違う(9 件・決まった数 10 件)'),
                                   (8, 1, '不合格: 件数が決まった数と違う(9 件・決まった数 8 件)')):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(target.finish(report, wanted), code)
            self.assertEqual(out.getvalue(), text + '\n')

    def test_marks_that_cannot_be_told_apart_fail(self):
        for codeset in MARKS:
            bash = FakeBash('linux')
            bash.marks[codeset] = next(mark for name, mark in MARKS.items() if name != codeset)
            with self.assertRaisesRegex(target.Failure, '目印が区別できない'):
                self.run_check(bash=bash)
        bash = FakeBash('linux')
        bash.marks['UTF-8'] = ''
        with self.assertRaisesRegex(target.Failure, '目印の形が違う'):
            self.run_check(bash=bash)

    def test_a_wrong_choice_of_the_codeset_fails(self):
        fixture = FakeFixture('linux')
        fixture.wrong_choice = [('LANG', 'ja_JP.eucJP'), ('LC_TIME', 'C')]
        self.assertIn(fixture.wrong_choice, target.combos('linux'))
        code, line, _ = self.run_check(fixture=fixture)
        self.assertEqual(code, 1)
        self.assertIn('不一致 1 件', line)

    def test_unbound_variable_is_allowed_only_in_iso8859(self):
        bash = FakeBash('linux')
        bash.unbound_in = set()
        self.assertEqual(self.run_check(bash=bash)[0], 0)
        for codeset in ('UTF-8', 'EUC-JP'):
            bash = FakeBash('linux')
            bash.unbound_in.add(codeset)
            code, line, _ = self.run_check(bash=bash)
            self.assertEqual(code, 1)
            self.assertIn('不一致 2 件', line)

    def test_the_mac_choice_is_the_measured_table(self):
        # Mac(x86_64)の bash 5.2.21 で、変数の組ごとに測った表から写した行。
        rows = {
            'UTF-8': """|LANG=|LANG=UTF-8|LANG=C.UTF-8|LANG=C.utf8|LANG=en_US|LANG=ja_JP|LANG=xx_YY|LC_CTYPE=C.utf8|LC_CTYPE=xx_YY|LC_ALL=|LC_ALL=UTF-8
                |LC_ALL=C.utf8|LC_ALL=xx_YY|LC_ALL=en_US|LC_TIME=C|LC_TIME=ja_JP.eucJP|LC_ALL=xx_YY LANG=C|LC_ALL=UTF-8 LANG=ja_JP.eucJP|LC_ALL=C.utf8 LC_CTYPE=C
                |LC_CTYPE=UTF-8 LANG=C|LC_CTYPE=UTF-8 LANG=ja_JP.eucJP|LC_CTYPE=xx_YY LANG=en_US.UTF-8|LC_ALL=en_US.UTF-8 LC_CTYPE=ja_JP.eucJP""",
            'ASCII': 'LANG=C|LANG=POSIX|LC_CTYPE=C|LC_ALL=C|LC_ALL=POSIX|LC_ALL=C LANG=ja_JP.eucJP|LC_CTYPE=C LANG=en_US.UTF-8|LC_CTYPE=C.utf8 LANG=C|LC_CTYPE=xx_YY LANG=C',
            'EUC-JP': """LANG=ja_JP.eucJP|LC_CTYPE=ja_JP.eucJP|LC_ALL=ja_JP.eucJP|LC_ALL=ja_JP.eucJP LC_CTYPE=C|LC_CTYPE=ja_JP.eucJP LANG=C|LC_CTYPE=ja_JP.eucJP LANG=xx_YY
                |LC_CTYPE=C.utf8 LANG=ja_JP.eucJP|LC_CTYPE=xx_YY LANG=ja_JP.eucJP""",
            'ISO-8859-1': 'LANG=en_US.ISO8859-1|LC_CTYPE=en_US.ISO8859-1|LC_ALL=en_US.ISO8859-1',
            'SHIFT_JIS': 'LANG=ja_JP.SJIS|LC_CTYPE=ja_JP.SJIS|LC_ALL=ja_JP.SJIS',
        }
        for codeset, text in rows.items():
            for row in text.split('|'):
                pairs = [tuple(part.split('=', 1)) for part in row.split()]
                self.assertEqual(target.mac_choice(pairs), codeset, row)

    def test_the_mac_leaves_out_only_the_values_of_euc_jp(self):
        self.assertEqual(target.codesets('mac'), ['ASCII', 'UTF-8', 'ISO-8859-1'])
        self.assertIn('EUC-JP', target.codesets('linux'))
        self.assertIn('EUC-JP', {target.mac_choice(pairs) for pairs in target.combos('mac')})

    def test_a_mac_choice_outside_the_rule_fails(self):
        # bash と Rust が同じでも、決まった規則と違えば不合格。
        pairs = [('LC_ALL', 'xx_NONE.none'), ('LANG', 'C')]
        self.assertIn(pairs, target.combos('mac'))
        bash, fixture = FakeBash('mac'), FakeFixture('mac')
        bash.wrong_marks[tuple(pairs)] = fixture.wrong_codeset = 'ASCII'
        fixture.wrong_choice = pairs
        code, line, _ = self.run_check('mac', bash, fixture)
        self.assertEqual(code, 1)
        self.assertIn('不一致 1 件', line)

    def test_euc_jp_that_does_not_stop_on_the_mac_fails(self):
        pairs = [('LC_ALL', 'ja_JP.eucJP')]
        for wrong in ('動いた EUC-JP', 'UTF-8', '停止 1: 別の文'):
            fixture = FakeFixture('mac')
            fixture.wrong_choice, fixture.wrong_codeset = pairs, wrong
            code, line, _ = self.run_check('mac', fixture=fixture)
            self.assertEqual(code, 1, wrong)
            self.assertIn('不一致 1 件', line)
        fixture = FakeFixture('mac')
        fixture.stop_exit = 0
        self.assertEqual(self.run_check('mac', fixture=fixture)[0], 1)

    def test_the_old_script_must_be_unreadable_in_euc_jp_on_the_mac(self):
        _, _, record = self.run_check('mac')
        self.assertEqual(record['syntax'], [2, True])
        for wrong in ([0, False], [2, False], [1, True]):
            bash = FakeBash('mac')
            bash.read = wrong
            for given in ({'bash': bash}, {'expected': dict(record, syntax=wrong)}):
                code, line, _ = self.run_check('mac', **given)
                self.assertEqual(code, 1, wrong)
                self.assertIn('不一致 1 件', line)

    def test_unbound_variable_is_required_in_utf8_on_the_mac(self):
        bash = FakeBash('mac')
        bash.unbound_in = {'ISO-8859-1'}
        code, line, _ = self.run_check('mac', bash=bash)
        self.assertEqual(code, 1)
        self.assertIn(f'不一致 {len(target.UNBOUND)} 件', line)

    def test_a_codeset_that_does_not_stop_fails(self):
        fixture = FakeFixture('linux')
        fixture.stop_exit = 0
        code, line, _ = self.run_check(fixture=fixture)
        self.assertEqual(code, 1)
        self.assertIn(f'不一致 {len(target.STOPPED) * 4} 件', line)

    def test_a_different_alias_fails(self):
        base = target.SWEEP['EUC-JP']
        stopped = (target.STOP_EXIT, target.STOP_TEXT.format('GBK'), '')
        for name, result in (
                ('zh_CN.CP936', (0, '', 'ASCII')),             # 止まるはずの件が進む
                ('zh_CN.CP936', (1, stopped[1], '')),          # 終了値が違う
                ('zh_CN.CP936', (stopped[0], target.UNUSABLE_TEXT, '')),  # 文が違う
                ('zh_CN.UTF-8', stopped),                      # 一覧に無い件が止まる
                ('xa_CTYPE.UTF-8', (0, '', 'ASCII')),          # 壊れたデータで進む
                ('xg_EDGE', stopped),                          # 正しいデータで止まる
                ('ja_JP.EUC_JP', (0, '', 'EUC-JP')),           # 固定のケースの文字コードが違う
                (f'{base}.UJIS', (0, '', 'ASCII')),            # 別名を受けない
                (f'{base}.UTF-8', (0, '', 'EUC-JP'))):         # 違う文字コードを受ける
            fixture = FakeFixture('linux')
            fixture.alias_changes[name] = result
            code, line, _ = self.run_check(fixture=fixture)
            self.assertEqual(code, 1, (name, result))
            self.assertIn('不一致 1 件', line)

    def test_an_empty_standard_folder_is_compared(self):
        self.assertEqual([codeset for _, codeset in target.EMPTY_CASES], ['UTF-8', 'EUC-JP'])
        for name, codeset in target.EMPTY_CASES:
            for answer_of in ((0, '', 'ASCII'), (target.STOP_EXIT, target.UNUSABLE_TEXT, ''), (0, '文', codeset)):
                fixture = FakeFixture('linux')
                fixture.empty[name] = answer_of
                code, line, _ = self.run_check(fixture=fixture)
                self.assertEqual(code, 1, (name, answer_of))
                self.assertIn('不一致 1 件', line)
            bash = FakeBash('linux')
            bash.empty[name] = 'ASCII'
            self.assertEqual(self.run_check(bash=bash)[0], 1)

    def test_data_without_a_codeset_name_is_compared(self):
        cases = {name: (old, new) for name, old, new in target.noname_cases()}
        self.assertEqual(len(cases), 57)
        for name in ('xb_NONAME', 'i18n_ctype', 'xd_NONAME.foo', 'xa_NONAME', 'xm_NONAME.+'):
            old, new = cases[name]
            wrong = [(target.STOP_EXIT, target.UNUSABLE_TEXT, ''), (0, '', 'ISO-8859-1')]
            wrong += [(0, '', 'ASCII')] if new != 'ASCII' else [(0, '', 'EUC-JP')]
            for answer_of in wrong:
                fixture = FakeFixture('linux')
                fixture.alias_changes[name] = answer_of
                code, line, _ = self.run_check(fixture=fixture)
                self.assertEqual(code, 1, (name, answer_of))
                self.assertIn('不一致 1 件', line)
            bash = FakeBash('linux')
            bash.nonames[name] = (old[0], not old[1])
            self.assertEqual(self.run_check(bash=bash)[0], 1)

    def test_data_of_another_glibc_must_stop(self):
        for key, name, (used, _) in target.EMPTY_STOPS:
            for answer_of in ((0, '', used), (0, '', 'UTF-8'), (target.STOP_EXIT, '別の文', '')):
                fixture = FakeFixture('linux')
                fixture.empty[key, name] = answer_of
                code, line, _ = self.run_check(fixture=fixture)
                self.assertEqual(code, 1, (key, name, answer_of))
                self.assertIn('不一致 1 件', line)
            bash = FakeBash('linux')
            bash.empty[key, name] = 'ISO-8859-1'
            self.assertEqual(self.run_check(bash=bash)[0], 1)

    def test_a_command_with_a_newline_is_compared_with_the_old_script(self):
        # 旧版が 5 で止まる件を Rust が通す・ログを作ってから止まる・別の理由で止まる。
        self.assertEqual({old[0] for _, old, _ in target.SPLIT_CASES}, {0, 5})
        for name, old, new in target.SPLIT_CASES:
            for wrong in (target.SPLIT_PASS, (5, True, 'ERROR [no-readonly]'), (20, True, 'ERROR [codeset]'),
                          (20, False, 'ERROR [internal]')):
                for make, right in ((FakeBash, old), (FakeFixture, new)):
                    if wrong == right:
                        continue
                    side = make('linux')
                    side.splits[name] = wrong
                    code, line, _ = self.run_check(**{'bash' if make is FakeBash else 'fixture': side})
                    self.assertEqual(code, 1, (name, make, wrong))
                    self.assertIn('不一致 1 件', line)

    def test_a_machine_that_cannot_empty_the_standard_folder_fails(self):
        for prefix in (['sh', '-c', 'exit 1'], ['sh', '-c', f'exit {target.EMPTY_EXIT}'], ['/nowhere/unshare']):
            with mock.patch.object(target, 'EMPTY_STANDARD', prefix):
                with self.assertRaises(target.Failure):
                    target.run_empty(['true'], {'PATH': '/usr/bin:/bin'})
        # 確かめの後に空にできなくなったとき。
        done = [subprocess.CompletedProcess([], code, b'', b'') for code in (0, target.EMPTY_EXIT)]
        with mock.patch.object(target, 'run', side_effect=done):
            with self.assertRaisesRegex(target.Failure, '未実施'):
                target.run_empty(['true'], {})

    def test_a_name_that_only_bash_knows_fails(self):
        bash = FakeBash('linux')
        bash.extra = ['NEW-NAME']
        code, line, _ = self.run_check(bash=bash)
        self.assertEqual(code, 1)
        self.assertIn(f'不一致 {len(target.SWEEP)} 件', line)

    def test_another_bash_version_fails(self):
        for version in ('5.2.37(1)-release', '5.2.210(1)-release', '3.2.57(1)-release', ''):
            bash = FakeBash('linux')
            bash.found = version
            with self.assertRaisesRegex(target.Failure, '5.2.21 でない'):
                self.run_check(bash=bash)

    def test_only_a_bash_linked_to_libintl_is_measured(self):
        line = '\t/opt/homebrew/opt/gettext/lib/libintl.8.dylib (compatibility version 13.0.0, current version 13.6.0)\n'
        other = './bash:\n\t/usr/lib/libiconv.2.dylib (compatibility version 7.0.0, current version 7.0.0)\n'

        def record(shown, code=0):
            def run(argv, **_):
                if argv[0] == '/usr/bin/otool':
                    return target.subprocess.CompletedProcess(argv, code, shown, '')
                return target.subprocess.CompletedProcess(argv, 0, '5.2.21(1)-release\n', '')
            with mock.patch.object(target.subprocess, 'run', run):
                return target.mac_bash_record('/x/bash')
        self.assertEqual(record(other + line), LINKED)
        # つながっていない・フォルダの名前にだけ在る・otool が失敗した。
        for shown, code in ((other, 0), ('/x/libintl.8.dylib/bash:\n' + other, 0), (other + line, 1), ('', 0)):
            with self.subTest(shown), self.assertRaisesRegex(target.Failure, 'つながっていない'):
                record(shown, code)
        self.assertIsNone(target.bash_record_problem(LINKED))
        for wrong in (None, {}, dict(LINKED, version='5.3.20(1)-release'), dict(LINKED, libintl=''), dict(LINKED, libintl='/usr/lib/libiconv.2.dylib')):
            self.assertIn('つながった bash', target.bash_record_problem(wrong))

    def test_the_kept_results_were_measured_with_a_linked_bash(self):
        kept = target.ROOT / 'native/ci/review_agent_fixtures/mac_bash_text.json'
        self.assertEqual(set(json.loads(kept.read_text(encoding='utf-8'))['machines']), {'arm64', 'x86_64'})
        for name in ('arm64', 'x86_64'):
            with mock.patch.object(target.platform, 'machine', return_value=name):
                self.assertTrue(target.load_expected(kept))

    def test_measured_results_are_written_and_compared(self):
        _, _, record = self.run_check('mac')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'mac.json'
            with mock.patch.object(target.platform, 'machine', return_value='arm64'):
                target.write_expected(path, record, LINKED)
                expected = target.load_expected(path)
            with mock.patch.object(target.platform, 'machine', return_value='x86_64'):
                with self.assertRaisesRegex(target.Failure, '固定期待を読めない'):
                    target.load_expected(path)
                target.write_expected(path, record, LINKED)
            self.assertEqual(sorted(json.loads(path.read_text(encoding='utf-8'))['machines']), ['arm64', 'x86_64'])
            # つながった bash の記録が無い期待とは、比べない。
            bare = json.loads(path.read_text(encoding='utf-8'))
            del bare['machines']['arm64']['bash']
            other = Path(folder) / 'bare.json'
            other.write_text(json.dumps(bare), encoding='utf-8')
            with mock.patch.object(target.platform, 'machine', return_value='arm64'), self.assertRaisesRegex(target.Failure, 'つながった bash'):
                target.load_expected(other)
            # 別の値で測った、ほかの機種の結果は残さない。
            with mock.patch.object(target.platform, 'machine', return_value='x86_64'):
                target.write_expected(path, dict(record, input='別の値'), LINKED)
            self.assertEqual(list(json.loads(path.read_text(encoding='utf-8'))['machines']), ['x86_64'])
        code, line, _ = self.run_check('mac', expected=expected)
        self.assertEqual((code, line), (0, f'合格: {target.planned_count("mac")} 件(不一致 0 件)'))
        for _, values in SMALL:
            for item in range(4):
                fixture = FakeFixture('mac')
                fixture.change = (values[-1], item)
                code, line, _ = self.run_check('mac', fixture=fixture, expected=expected)
                self.assertEqual(code, 1)
                self.assertIn('不一致 1 件', line)
        with self.assertRaisesRegex(target.Failure, '測った物でない'):
            self.run_check('mac', expected=dict(expected, input='別の値'))
        with self.assertRaisesRegex(target.Failure, '目印が区別できない'):
            self.run_check('mac', expected=dict(expected, marks=dict(MARKS, ASCII=MARKS['UTF-8'])))
        with self.assertRaisesRegex(target.Failure, '塊の一覧が違う'):
            self.run_check('mac', expected=dict(expected, values={}))
        with self.assertRaisesRegex(target.Failure, '環境の組の数が違う'):
            self.run_check('mac', expected=dict(expected, choice=expected['choice'].rsplit(' ', 1)[0]))
        code, _, _ = self.run_check('mac', expected=dict(expected, unbound=dict(expected['unbound'], **{'UTF-8 ・': False})))
        self.assertEqual(code, 1)

    def test_wrong_arguments_fail(self):
        def call(*argv):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                try:
                    return target.main(list(argv)), out.getvalue()
                except SystemExit as stop:
                    return stop.code, out.getvalue()
        shell = '/bin/sh'
        for argv in ((), ('--fixture', shell), ('--fixture', shell, '--bash', shell, '--expected', 'x')):
            self.assertEqual(call(*argv)[0], 2, argv)
        for argv in (('--fixture', 'sh', '--bash', shell), ('--fixture', shell, '--bash', ''),
                     ('--fixture', '/nowhere/x', '--bash', shell), ('--fixture', shell, '--bash', '/etc'),
                     ('--fixture', shell, '--expected', '/nowhere/x.json', '--write-mac', 'x')):
            code, text = call(*argv)
            self.assertEqual(code, 1, argv)
            self.assertTrue(text.startswith('不合格: '), text)
        if target.LINUX:
            for argv in (('--expected', 'x'), ('--bash', shell, '--write-mac', 'x')):
                code, text = call('--fixture', shell, *argv)
                self.assertEqual(code, 1)
                self.assertIn('Mac', text)


class FixedInputs(unittest.TestCase):
    def test_the_fixed_counts_match_the_inputs(self):
        self.assertEqual(target.EXPECTED_COUNT, {system: target.planned_count(system) for system in ('linux', 'mac')})

    def test_the_inputs_cover_the_required_values(self):
        for codeset in target.NAMES['linux']:
            values = {value for _, part in target.blocks(codeset) for value in part}
            self.assertFalse(any(b'\0' in value for value in values))
            self.assertTrue({bytes([a]) for a in range(1, 256)} <= values)
            self.assertTrue({bytes([a, b]) for a in range(1, 256) for b in range(1, 256)} <= values)
            # `F8`〜`FD` の後の改行(Mac の libc で違いうる)。
            self.assertTrue({b'\xf8\n--ro', b'\xfb\n--ro', b'\xfc\n--ro', b'\xfd\n--ro'} <= values)
            self.assertIn(target.schema_block(), values)
        self.assertEqual(len(target.schema_block()), 898)

    def test_the_inputs_are_the_same_every_time(self):
        self.assertEqual(target.random_values(1, ''), target.random_values(1, ''))
        self.assertNotEqual(target.random_values(1, ''), target.random_values(2, ''))
        self.assertEqual(target.input_digest('mac'), target.input_digest('mac'))
        self.assertNotEqual(target.input_digest('mac'), target.input_digest('linux'))


if __name__ == '__main__':
    unittest.main()
