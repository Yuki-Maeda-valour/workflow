#!/usr/bin/env python3
"""R4X-1・R4X-2 の比較器(check_implement_agent.py)の自己検査。旧版も Rust も起動せず、比べ方の誤りで比較器が不合格に
なることを確かめる(置き換えの規則・切り方・0 件・ケースの欠け・bash の行の戻し方〈行番号の 2 つの形〉・止め所の
ずれ・包みと BASH_ENV の関数の有無による旧版の結果の変化・ジョブの知らせの行・core_pattern がファイル名の場合・
保護領域の名前と日時の伏せ方・境界の木と stderr・R4X-3 へ引き継ぐ一覧・読めないフォルダの中の木・比較の根の置き場)。

    python3 -B -m unittest discover -s native/ci -p 'test_implement_agent.py'
"""
import dataclasses
import importlib.util
import itertools
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('check_implement_agent', HERE / 'check_implement_agent.py')
check = importlib.util.module_from_spec(SPEC)
sys.modules['check_implement_agent'] = check
SPEC.loader.exec_module(check)

OLD_PATH = str(check.OLD).encode()
JA_BASH = {
    b'%s: line %d: ': '%s: %d 行: '.encode(),
    b'line %d: ': '%d 行: '.encode(),
    b'warning: ': '警告: '.encode(),
    b'%s: integer expression expected': '%s: 整数の式が予期されます'.encode(),
    b'(core dumped) ': '(コアダンプ) '.encode(),
    b'%s: error retrieving current directory: %s: %s\n':
        '%s: カレントディレクトリの取得時にエラーが発生しました : %s: %s\n'.encode(),
    b'getcwd: cannot access parent directories': 'getcwd: 親ディレクトリにアクセスできません'.encode(),
    b'setlocale: LC_ALL: cannot change locale (%s)': 'setlocale: LC_ALL: ロケールを変更できません (%s)'.encode(),
}
JA_LIBC = {
    b'File size limit exceeded': 'ファイルサイズ制限を超過しました'.encode(),
    b'No such file or directory': 'そのようなファイルやディレクトリはありません'.encode(),
    b'Quit': '終了'.encode(),
}
CWD_LOST = b'error retrieving current directory: getcwd: cannot access parent directories: No such file or directory\n'


def side(returncode=0, stdout=b'', stderr=b'', records=None, marks=None, pid=100, tree=None):
    tree = tree if tree is not None else {'work': ('directory', 0o755, None)}
    return check.Side(returncode, stdout, stderr, tree, records or {}, marks or [], pid, False, dict(tree))


def case(**kw):
    values = dict(group='g', label='l', args=list(check.VALID))
    values.update(kw)
    return check.Case(**values)


class BackTest(unittest.TestCase):
    def setUp(self):
        check.BACK = check.Back(bash=JA_BASH, libc=JA_LIBC)
        self.addCleanup(setattr, check, 'BACK', None)

    def test_path_is_replaced_and_english_lines_stay(self):
        text = OLD_PATH + b': line 364: [: 9: integer expression expected\nERROR [usage] x\n'
        self.assertEqual(check.normalize_old(text),
                         b'implement-agent.sh: line 364: [: 9: integer expression expected\nERROR [usage] x\n')

    def test_both_line_number_forms_are_read(self):
        for local in ('364 行: ', '行 364: '):
            text = OLD_PATH + ': {}[: 9: 整数の式が予期されます\n'.format(local).encode()
            self.assertEqual(check.normalize_old(text),
                             b'implement-agent.sh: line 364: [: 9: integer expression expected\n', local)

    def test_unmapped_bash_line_fails(self):
        with self.assertRaises(check.Mismatch):
            check.normalize_old(OLD_PATH + ': 364 行: 訳の無い文\n'.encode())
        with self.assertRaises(check.Mismatch):
            check.normalize_old(OLD_PATH + b': nonumber\n')

    def test_warning_cwd_error_and_startup_lines(self):
        text = (OLD_PATH + ': 354 行: 警告: setlocale: LC_ALL: ロケールを変更できません (xx)\n'.encode() +
                'shell-init: カレントディレクトリの取得時にエラーが発生しました : getcwd: 親ディレクトリにアクセスできません:'
                ' そのようなファイルやディレクトリはありません\n'.encode())
        self.assertEqual(check.normalize_old(text),
                         b'implement-agent.sh: line 354: warning: setlocale: LC_ALL: cannot change locale (xx)\n'
                         b'shell-init: error retrieving current directory: getcwd: cannot access parent directories: '
                         b'No such file or directory\n')

    def test_job_notice_padding_is_recomputed_from_english(self):
        # ja_JP.UTF-8 では訳した信号の名前の後に空白 24 個と「(コアダンプ)」が続く。英語では詰めが無い。
        local = OLD_PATH + ': 354 行:    20 ファイルサイズ制限を超過しました'.encode() + b' ' * 24 + \
            '(コアダンプ) LC_ALL=C grep -q x\n'.encode()
        self.assertEqual(check.normalize_old(local),
                         b'implement-agent.sh: line 354:    20 File size limit exceeded(core dumped) LC_ALL=C grep -q x\n')
        short = OLD_PATH + ': 354 行:    20 終了'.encode() + b' ' * 18 + b'LC_ALL=C grep -q x\n'
        self.assertEqual(check.normalize_old(short),
                         b'implement-agent.sh: line 354:    20 Quit' + b' ' * 20 + b'LC_ALL=C grep -q x\n')
        # C の地域設定の旧版の英語の行は、そのまま残る。
        english = OLD_PATH + b': line 354:  5438 File size limit exceeded(core dumped) LC_ALL=C grep -q x\n'
        self.assertEqual(check.normalize_old(english),
                         b'implement-agent.sh: line 354:  5438 File size limit exceeded(core dumped) LC_ALL=C grep -q x\n')
        quit_line = OLD_PATH + b': line 354:    20 Quit' + b' ' * 20 + b'LC_ALL=C grep -q x\n'
        self.assertEqual(check.normalize_old(quit_line),
                         b'implement-agent.sh: line 354:    20 Quit' + b' ' * 20 + b'LC_ALL=C grep -q x\n')
        broken = OLD_PATH + ': 354 行:    20 知らない信号 LC_ALL=C\n'.encode()
        with self.assertRaises(check.Mismatch):
            check.normalize_old(broken)

    def test_grep_notice_expectation_needs_exactly_one_notice(self):
        line = b'implement-agent.sh: line 354:  5438 File size limit exceeded(core dumped) LC_ALL=C grep -q x\n'
        self.assertEqual(check.expect_grep_notice(side(stderr=line), None, False), [])
        local = OLD_PATH + ': 354 行:  5438 ファイルサイズ制限を超過しました'.encode() + b' ' * 24 + \
            '(コアダンプ) LC_ALL=C grep -q x\n'.encode()
        self.assertEqual(check.expect_grep_notice(side(stderr=local), None, True), [])
        # grep が死ななかった(知らせの行が無い)・2 つある・pid の字面が %5d の形でない、はどれも失敗。
        self.assertEqual(len(check.expect_grep_notice(side(stderr=b'ERROR [x] y\n'), None, False)), 2)
        self.assertTrue(check.expect_grep_notice(side(stderr=line * 2), None, False))
        odd = b'implement-agent.sh: line 354: 5438 File size limit exceeded LC_ALL=C grep -q x\n'
        self.assertEqual(len(check.expect_grep_notice(side(stderr=odd), None, False)), 1)

    def test_eucjp_lines_are_decoded_first(self):
        text = OLD_PATH + ': 364 行: [: 9: 整数の式が予期されます\n'.encode('euc_jp')
        self.assertEqual(check.normalize_old(text, 'EUC-JP'),
                         b'implement-agent.sh: line 364: [: 9: integer expression expected\n')

    def test_pid_mask_records_the_pids(self):
        masked, pids = check.mask_pids(b'implement-agent.sh: line 354:    42 Quit')
        self.assertEqual(pids, [42])
        self.assertIn(b'<pid>', masked)
        # `%5ld` の形でない pid は伏せない(差として残る)。
        masked, pids = check.mask_pids(b'implement-agent.sh: line 354: 42 Quit')
        self.assertEqual(pids, [])
        self.assertNotIn(b'<pid>', masked)
        masked, pids = check.mask_pids(b'implement-agent.sh: line 354: 123456 Quit')
        self.assertEqual(pids, [123456])


class CompareTest(unittest.TestCase):
    def setUp(self):
        check.BACK = check.Back(bash={}, libc={})
        self.addCleanup(setattr, check, 'BACK', None)
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__('shutil').rmtree(self.root, ignore_errors=True))

    def compare(self, c, old, rust, reference=None):
        return check.compare_sides(c, self.root, old, rust, reference)

    def test_equal_sides_have_no_problem(self):
        self.assertEqual(self.compare(case(), side(2, stderr=b'x\n'), side(2, stderr=b'x\n')), [])

    def test_every_field_difference_is_found(self):
        self.assertTrue(self.compare(case(), side(2), side(3)))
        self.assertTrue(self.compare(case(), side(2, stderr=b'a'), side(2, stderr=b'b')))
        self.assertTrue(self.compare(case(), side(2, stdout=b'a'), side(2)))
        changed = side(2, tree={'work': ('directory', 0o700, None)})
        changed.initial = {'work': ('directory', 0o755, None)}
        self.assertTrue(self.compare(case(), side(2), changed))

    def differs(self, *sides):
        """不合格になるか(英語へ戻せない行は、`run_case` が不合格にする)。"""
        try:
            return self.compare(*sides)
        except check.Mismatch as error:
            return [str(error)]

    def test_only_the_old_side_may_show_the_warning_after_the_usage(self):
        """消えた cwd の使い方の誤り(#613): 旧版だけ、警告が使い方の文の直後に回った形を認める。ほかの形と、Rust の側は認めない。"""
        gone = case(cwd='GONE')
        warning = b'job-working-directory: ' + CWD_LOST
        start = b'shell-init: ' + CWD_LOST
        head, usage = start + 'ERROR [usage] --runner に値が必要です\n'.encode(), check.USAGE_TXT.read_bytes()
        first, late = head + warning + usage, head + usage + warning
        self.assertEqual(self.compare(gone, side(2, stderr=first), side(2, stderr=first)), [])
        self.assertEqual(self.compare(gone, side(2, stderr=late), side(2, stderr=first)), [])
        cut = usage.index(b'\n', len(usage) // 2) + 1
        wrong = {'欠けた': head + usage, '前と後の 2 回': first + warning, '後に 2 回': late + warning,
                 '前に 2 回': head + warning + warning + usage,
                 '途中の行の間': head + usage[:cut] + warning + usage[cut:],
                 '途中の行の中': head + usage[:cut - 3] + warning + usage[cut - 3:],
                 '文の中身が違う': head + usage.replace(b'CLI', b'cli', 1) + warning,
                 '文の最後の行が無い': head + usage[:usage.rindex(b'\n', 0, -1) + 1] + warning,
                 '警告の中身が違う': head + usage + warning.replace(b'getcwd', b'getwd'),
                 '警告の後に続きがある': late + b'x\n', '警告の改行が無い': late[:-1],
                 'ERROR の行が無い': start + usage + warning}
        for name, text in wrong.items():
            with self.subTest(side='旧版', form=name):
                self.assertTrue(self.differs(gone, side(2, stderr=text), side(2, stderr=first)))
        for name, text in {**wrong, '後に回った': late}.items():
            for old in (first, late):
                with self.subTest(side='Rust', form=name, old=old == late):
                    self.assertTrue(self.differs(gone, side(2, stderr=old), side(2, stderr=text)))
        self.assertTrue(self.differs(gone, side(3, stderr=late), side(2, stderr=first)))
        self.assertTrue(self.differs(case(), side(2, stderr=late), side(2, stderr=first)))

    def test_stop_point_mismatch_is_found(self):
        c = case(stop=('grep', 'TERM'))
        self.assertTrue(self.compare(c, side(-15, marks=['stop-grep']), side(-15, marks=['stop-dirname'])))
        self.assertTrue(self.compare(c, side(-15, marks=[]), side(-15, marks=[])))
        self.assertEqual(self.compare(c, side(-15, marks=['stop-grep']), side(-15, marks=['stop-grep'])), [])

    def boundary(self, legacy, stderr=b'', extra=None):
        """境界に届いた側(どちらも、境界で止めている間の木を取ってから SIGKILL で止める)。旧版の木には空の help.txt がある。"""
        name = 'home/implement-' + ('Ab12Cd' if legacy else 'Zz98Yx')
        tree = {'work': ('directory', 0o755, None), name: ('directory', 0o700, None)}
        if legacy:
            tree[f'{name}/help.txt'] = ('file', 0o600, b'')
        tree.update(extra or {})
        value = side(-signal.SIGKILL, stderr=stderr, tree=tree)
        value.at_boundary = True
        return value

    def test_boundary_rules(self):
        note = 'NOTE: ログ: x\n'.encode()
        self.assertEqual(self.compare(case(), self.boundary(True, note), self.boundary(False, note)), [])
        # 境界の前の stderr が 1 行でも違う・欠ける・増える。
        self.assertTrue(self.compare(case(), self.boundary(True, note), self.boundary(False)))
        self.assertTrue(self.compare(case(), self.boundary(True, note), self.boundary(False, note.replace(b'x', b'y'))))
        self.assertTrue(self.compare(case(), self.boundary(True, note), self.boundary(False, note + b'more\n')))
        # 片方だけが境界に届いた。
        self.assertTrue(self.compare(case(), side(2), self.boundary(False)), 'Rust だけが境界に届いた')
        self.assertTrue(self.compare(case(), self.boundary(True), side(2)), '旧版だけが境界に届いた')

    def test_boundary_tree_rules(self):
        extra = {'work/x': ('file', 0o644, b'x')}
        # 境界の木の余分なファイルは、どちらの側にあっても、保護領域の中でも見つかる。
        self.assertTrue(self.compare(case(), self.boundary(True), self.boundary(False, extra=extra)))
        self.assertTrue(self.compare(case(), self.boundary(True, extra=extra), self.boundary(False)))
        inside = {'home/implement-Zz98Yx/extra': ('file', 0o600, b'')}
        self.assertTrue(self.compare(case(), self.boundary(True), self.boundary(False, extra=inside)))
        self.assertEqual(self.compare(case(), self.boundary(True, extra=extra), self.boundary(False, extra=extra)), [])
        # 保護領域の mode。
        opened = {'home/implement-Zz98Yx': ('directory', 0o755, None)}
        self.assertTrue(self.compare(case(), self.boundary(True), self.boundary(False, extra=opened)))
        # 旧版の help.txt は、空の物がちょうど 1 つだけ。
        filled = {'home/implement-Ab12Cd/help.txt': ('file', 0o600, b'x')}
        self.assertTrue(self.compare(case(), self.boundary(True, extra=filled), self.boundary(False)))
        missing = self.boundary(True)
        del missing.tree['home/implement-Ab12Cd/help.txt']
        self.assertTrue(self.compare(case(), missing, self.boundary(False)))
        # Rust の木にだけ help.txt がある(境界を過ぎてから止めた)。
        late = {'home/implement-Zz98Yx/help.txt': ('file', 0o600, b'')}
        self.assertTrue(self.compare(case(), self.boundary(True), self.boundary(False, extra=late)))

    def test_inherited_cases_must_match_the_list(self):
        names = json.loads(check.INHERITED.read_text(encoding='utf-8'))['cases']
        self.assertEqual(check.check_inherited({'a': names[:3], 'b': names[3:]}), [])
        self.assertTrue(check.check_inherited({'a': names[1:]}), '1 件が境界に届かなくなった')
        self.assertTrue(check.check_inherited({'a': [*names, 'x']}), '1 件増えた')

    def test_cut_output_rules(self):
        # (2) 置き換えた書き込みが切れない: 故障の無い旧版に合わせ、終了値の差を認める。
        full = OLD_PATH + b': line 364: [: 9: integer expression expected\nERROR [usage] y\n'
        fixed = b'implement-agent.sh: line 364: [: 9: integer expression expected\nERROR [usage] y\n'
        c = case(fsize=len(fixed) + 5)
        faulted = side(-25, stderr=full[:len(fixed) + 5])
        self.assertEqual(self.compare(c, faulted, side(2, stderr=fixed), reference=side(2, stderr=full)), [])
        self.assertTrue(self.compare(c, faulted, side(-25, stderr=fixed), reference=side(2, stderr=full)))
        # (3) 両方が切れる: 置き換えた出力を同じバイト数で切った物。
        c = case(fsize=30)
        faulted = side(-25, stderr=full[:30])
        self.assertEqual(self.compare(c, faulted, side(-25, stderr=fixed[:30]), reference=side(2, stderr=full)), [])
        self.assertTrue(self.compare(c, faulted, side(-25, stderr=fixed[:29]), reference=side(2, stderr=full)))

    def test_tool_launch_rules(self):
        grep = {'argv': [b'grep', b'-q', b'[^[:space:]]', b'-v'], 'env': [b'A=1', b'_=/x/grep'], 'ppid': b'100',
                'pid': b'7', 'fd0': b'file', 'fd1': b'file', 'fd2': b'char', 'ignored': b'0', 'blocked': b'0',
                'cwd': b'/w'}
        launched = case(args=['--runner', 'codex', '--prompt-file', '-v', '--cwd', '.'])
        old = side(2, records={'grep': [grep]})
        rust = side(2, records={'grep': [dict(grep, ppid=b'100')]})
        self.assertEqual(self.compare(launched, old, rust), [])
        rust_env = side(2, records={'grep': [dict(grep, env=[b'A=2', b'_=/x/grep'])]})
        self.assertTrue(self.compare(launched, old, rust_env))
        self.assertTrue(self.compare(launched, old, side(2)), 'Rust が起動しなかった')
        plain = case()
        old_plain = side(2, records={'grep': [dict(grep, argv=[b'grep', b'-q', b'[^[:space:]]',
                                                               str(self.root).encode() + b'/p.md'])]})
        self.assertEqual(self.compare(plain, old_plain, side(2)), [])
        self.assertTrue(self.compare(plain, old_plain, side(2, records={'grep': [grep]})), 'Rust が起動した')
        swap = dict(grep, env=[b'A=1', b'LOG_SWAP_PY=/py', b'_=/x/grep'])
        inherit = case(args=launched.args, env={'LOG_SWAP_PY': '/py'})
        self.assertEqual(self.compare(inherit, side(2, records={'grep': [swap]}), side(2, records={'grep': [swap]})), [])
        self.assertTrue(self.compare(inherit, side(2, records={'grep': [swap]}),
                                     side(2, records={'grep': [dict(swap, env=[b'A=1', b'LOG_SWAP_PY=/other',
                                                                                 b'_=/x/grep'])]})))

    def test_wc_must_be_launched_when_the_old_one_speaks(self):
        wc = {'argv': [b'wc', b'-c'], 'env': [b'A=1', b'_=/x/wc'], 'ppid': b'100', 'pid': b'7', 'fd0': b'directory',
              'fd1': b'pipe', 'fd2': b'file', 'ignored': b'0', 'blocked': b'0', 'cwd': b'/w'}
        eucjp = case(eucjp=True)
        text = b"wc: 'standard input': Is a directory\n"

        def run(old_err, rust_records):
            return self.compare(eucjp, side(20, stderr=old_err, records={'wc': [dict(wc)]}),
                                side(20, stderr=old_err, records=rust_records))
        self.assertEqual(run(text, {'wc': [dict(wc)]}), [])
        self.assertTrue(run(text, {}), 'Rust が wc を起動しない')
        self.assertTrue(run(text, {'wc': [dict(wc, env=[b'A=2', b'_=/x/wc'])]}), '子の環境が違う')
        self.assertEqual(run(b'', {}), [], '文が出ないときは、Rust は起動しない')

    def test_expectations_are_applied_to_both_sides(self):
        c = case(args=['--runner'], expect=check.expect_condition_5)
        usage = 'ERROR [usage] --runner に値が必要です\n'.encode() + check.USAGE_TXT.read_bytes()
        self.assertEqual(self.compare(c, side(2, stderr=usage), side(2, stderr=usage)), [])
        self.assertTrue(self.compare(c, side(2, stderr=usage[:-1]), side(2, stderr=usage[:-1])))


class AdmittedTest(unittest.TestCase):
    """文字コードと地域設定の認めた差(管理担当の決定 2026-12-26)が、決まった形と件より広がらないこと。"""

    setUp, compare = CompareTest.setUp, CompareTest.compare

    def named(self, name):
        group, _, label = name.partition('/')
        return case(group=group, label=label)

    def same(self, name, old, rust):
        return self.compare(self.named(name), side(6, stderr=old), side(6, stderr=rust))

    def fixed(self, codeset='GBK', args=check.D, old=None, **kw):
        """448 行の所で止まる件の問題の一覧。kw は、Rust の側だけを変える。"""
        text = check.bash_text.UNUSABLE_TEXT if codeset == 'データ' else check.bash_text.STOP_TEXT.format(codeset)
        values = {'returncode': check.STOP_EXIT, 'stderr': text.encode(), **kw}
        rust = side(**values)
        rust.initial = {'work': ('directory', 0o755, None)}
        old = old or side(0)
        for one in (old, rust):
            one.masked = check.mask_side(case(), self.root, one)
        return check.fixed_problems(case(fixed=codeset, args=args), self.root, old, rust)

    def test_a_stopped_case_has_one_form(self):
        line = check.bash_text.STOP_TEXT.format('GBK').encode()
        self.assertEqual(self.fixed(), [])
        self.assertEqual(self.fixed('データ'), [])
        for wrong in ({'returncode': 0}, {'returncode': 2}, {'stderr': b''}, {'stderr': line * 2}, {'stderr': line + b'x\n'},
                      {'stderr': b'NOTE: a\n' + line}, {'stderr': line.replace(b'GBK', b'BIG5')}, {'stdout': b'x'},
                      {'tree': {'work': ('directory', 0o755, None), 'work/new': ('file', 0o600, b'')}}, {'tree': {}},
                      {'records': {'mktemp': [{'argv': [b'mktemp'], 'env': [], 'pid': b'1'}]}}):
            with self.subTest(wrong):
                self.assertTrue(self.fixed(**wrong))

    def test_a_stopped_case_may_show_only_the_warnings_of_the_old_one(self):
        line = check.bash_text.STOP_TEXT.format('GBK').encode()
        first = b'bash: warning: setlocale: LC_ALL: cannot change locale (xx)\n'
        later = b'implement-agent.sh: line 354: warning: setlocale: LC_ALL: cannot change locale (xx)\n'
        old = side(0, stderr=first + later.replace(b'implement-agent.sh', OLD_PATH) + b'NOTE: a\n')
        self.assertEqual(self.fixed(old=old, stderr=first + later + line), [])
        self.assertTrue(self.fixed(stderr=first + later + line), '旧版に無い警告')
        self.assertTrue(self.fixed(old=old, stderr=first + later + b'NOTE: a\n' + line), '警告でない行')

    def test_a_stopped_case_launches_only_the_two_tools_of_the_log_place(self):
        log = ['--log-file', 'a/x.md']
        both = {tool: [{'argv': [tool.encode(), b'a/x.md'], 'env': [], 'pid': b'1'}] for tool in ('dirname', 'basename')}
        self.assertEqual(self.fixed(args=log, records=both), [])
        for records in ({}, {'dirname': both['dirname']}, {**both, 'dirname': both['dirname'] * 2},
                        {**both, 'basename': [{'argv': [b'basename', b'x'], 'env': [], 'pid': b'1'}]}, {**both, 'rm': both['dirname']}):
            with self.subTest(records):
                self.assertTrue(self.fixed(args=log, records=records))
        self.assertTrue(self.fixed(records=both), '--log-file が無いのに起動した')

    def test_the_mark_of_tcvn_is_required_only_on_the_old_side(self):
        old, rust = 'ERROR [usage] 値\x01が必要です\n'.encode(), 'ERROR [usage] 値が必要です\n'.encode()
        c = case(soh=True)
        self.assertEqual(self.compare(c, side(2, stderr=old), side(2, stderr=rust)), [])
        self.assertTrue(self.compare(case(), side(2, stderr=old), side(2, stderr=rust)), '決まった件だけ')
        for left, right in ((rust, rust), (old, old), (old + b'x', rust)):
            self.assertTrue(self.compare(c, side(2, stderr=left), side(2, stderr=right)))
        # 標準エラーの文のほか(終了値・標準出力・残る物・起動)は、今までどおり比べる。
        record = {'mktemp': [{'argv': [b'mktemp'], 'env': [], 'pid': b'7', 'ppid': b'100'}]}
        for more in ({'returncode': 3}, {'stdout': b'x'}, {'tree': {'work': ('directory', 0o700, None)}}, {'records': record}):
            self.assertTrue(self.compare(c, side(2, stderr=old), side(**{'returncode': 2, 'stderr': rust, **more})), more)

    def test_the_whole_script_is_shown_by_one_case_only(self):
        lead = 'ERROR [usage] --runner に値が必要です\n'.encode()
        script = b''.join(check.OLD.read_bytes().splitlines(True)[1:-1])
        old, rust = lead + b'\x01' + script, lead + check.USAGE_TXT.read_bytes()
        group, _, label = check.WHOLE_USAGE.partition('/')
        one = case(group=group, label=label, soh=True)
        self.assertEqual(self.compare(one, side(2, stderr=old), side(2, stderr=rust)), [])
        self.assertTrue(self.compare(case(group=group, label='ほか', soh=True), side(2, stderr=old), side(2, stderr=rust)))
        for wrong in (old[:-1], old + b'x\n', old.replace(b'set -', b'set +', 1), old.replace(b'ERROR', b'error', 1),
                      lead + b'\x01' + check.USAGE_TXT.read_bytes()):
            self.assertTrue(self.compare(one, side(2, stderr=wrong), side(2, stderr=rust)))
        self.assertTrue(self.compare(one, side(2, stderr=old), side(2, stderr=rust[:-1])))
        record = {'mktemp': [{'argv': [b'mktemp'], 'env': [], 'pid': b'7', 'ppid': b'100'}]}
        for more in ({'returncode': 3}, {'stdout': b'x'}, {'tree': {'work': ('directory', 0o700, None)}}, {'records': record}):
            self.assertTrue(self.compare(one, side(2, stderr=old), side(**{'returncode': 2, 'stderr': rust, **more})), more)

    def test_the_usage_of_rust_is_the_one_of_the_old_run_in_the_c_locale(self):
        good = 'ERROR [usage] --runner に値が必要です\n'.encode() + check.USAGE_TXT.read_bytes()
        self.assertEqual(check.c_usage_forms(good, good), [])
        for old, rust in ((good, good[:-1]), (good[:-1], good), (good[:-1], good[:-1]), (good + b'x', good + b'x'), (b'', b''),
                          (good.replace(b'ERROR', b'error', 1),) * 2):
            self.assertTrue(check.c_usage_forms(old, rust))
        # 比べる相手は、件の地域設定を外して LC_ALL=C にした旧版。
        group, _, label = check.WHOLE_USAGE.partition('/')
        one = case(group=group, label=label, soh=True, env={'KEEP': '1', 'LC_ALL': 'vi_VN.TCVN', 'LOCPATH': '/x'})
        rust = side(2, stderr=good)
        rust.masked = check.mask_side(one, self.root, rust)
        with mock.patch.object(check, 'run_side', return_value=side(2, stderr=good)) as run:
            self.assertEqual(check.c_usage_problems(one, self.root, rust), [])
        self.assertEqual((run.call_args.args[0].env, run.call_args.kwargs), ({'KEEP': '1', 'LC_ALL': 'C'}, {'legacy': True}))

    def admitted(self, c, old, reference, rust):
        """旧版(件の環境のまま)・旧版(別の地域設定)・Rust の結果から、分かれると決まっている件の問題の一覧。"""
        with mock.patch.object(check, 'run_side', side_effect=[rust, reference]) as run:
            for one in (old, reference, rust):
                one.masked = check.mask_side(c, self.root, one)
            found, _, _ = check.run_admitted(c, self.root, old)
        self.assertEqual([call.kwargs['legacy'] for call in run.call_args_list], [False, True])
        self.assertEqual(run.call_args_list[1].args[0].env, {'KEEP': '1', 'LC_ALL': 'C'})
        return found

    def test_a_case_against_the_c_locale_checks_both_old_runs(self):
        c = case(env={'LC_ALL': 'cs02', 'LANG': 'x', 'KEEP': '1'}, like={'LC_ALL': 'C'}, judge_old=check.judge_unbound(290))
        unbound = OLD_PATH + b': line 290: X: unbound variable\n'
        same = dict(returncode=20, stderr=b'ERROR [x] y\n')
        self.assertEqual(self.admitted(c, side(1, stderr=unbound), side(**same), side(**same)), [])
        for old in (side(0, stderr=unbound), side(1), side(1, stderr=unbound.replace(b'290', b'792')), side(1, stderr=unbound * 2)):
            self.assertTrue(self.admitted(c, old, side(**same), side(**same)), old)
        self.assertTrue(self.admitted(c, side(1, stderr=unbound), side(**same), side(20, stderr=b'ERROR [x] z\n')))
        more = {'work': ('directory', 0o755, None), 'work/a': ('file', 0o600, b'')}
        self.assertTrue(self.admitted(c, side(1, stderr=unbound), side(**same, tree=more), side(**same, tree=more)), 'Rust の残す物が多い')

    def test_one_line_is_compared_with_the_old_run_of_the_case(self):
        c = case(env={'LC_ALL': 'cs02', 'KEEP': '1'}, like={'LC_ALL': 'C'}, judge_old=lambda *_: [], same_line=b': line 868: cd: ')
        here, in_c = (OLD_PATH + b': line 868: cd: ' + name + b': No such file or directory\n' for name in (b'\xe3', b"$'\\343'"))
        rust = here.replace(OLD_PATH, b'implement-agent.sh')
        self.assertEqual(self.admitted(c, side(1, stderr=here), side(20, stderr=in_c), side(20, stderr=rust)), [])
        self.assertTrue(self.admitted(c, side(1, stderr=here), side(20, stderr=in_c), side(20, stderr=in_c.replace(OLD_PATH, b'implement-agent.sh'))))
        self.assertTrue(self.admitted(c, side(1), side(20, stderr=in_c), side(20, stderr=rust)))

    def test_a_host_the_old_one_stops_must_stop(self):
        c = case(env={'KEEP': '1'}, like={'LC_ALL': 'C'}, judge_old=check.judge_host)
        self.assertEqual(self.admitted(c, side(0), side(4), side(4)), [])
        self.assertTrue(self.admitted(c, side(4), side(4), side(4)), '旧版も止まるなら、認めた形でない')
        for reference in (side(0), side(4)):
            found = self.admitted(c, side(4), reference, side(0))
            self.assertTrue(any('自分自身の起動を止めた' in item for item in found), found)

    def test_the_end_of_the_old_run_of_a_stopped_codeset_is_fixed(self):
        self.assertEqual(check.judge_stopped(2)(side(2), None, None), [])
        self.assertTrue(check.judge_stopped(2)(side(0), None, None))
        self.assertEqual({code for _, code in check.STOPPED_CODESETS.values()}, {0, 1, 2})

    def candidate(self, before, after, **kw):
        sides = [side(0, tree={'work': ('directory', 0o755, None), 'work/l.md': ('file', 0o600, text)}) for text in (before, after)]
        for key, value in kw.items():
            setattr(sides[1], key, value)
        for one in sides:
            one.masked = check.mask_side(case(), self.root, one)
        return check.judge_candidate(sides[0], None, sides[1])

    def test_only_the_candidate_column_may_differ(self):
        text = check.LOG_LEAD + '\n- 判定: 候補 = codex\n- 起動: x\n'.encode()
        cut = text.replace(b'codex', b'codex\xe3')
        self.assertEqual(self.candidate(text, cut), [])
        for after in (text, cut.replace('起動'.encode(), 'x'.encode()), cut + b'x\n'):
            self.assertTrue(self.candidate(text, after))
        for more in ({'returncode': 4}, {'stdout': b'x'}, {'stderr': b'x'}):
            self.assertTrue(self.candidate(text, cut, **more), more)

    def twin(self, plain_old, plain_rust, rust):
        name = b'\\\xe3\x81\\'
        c = case(args=['--log-file', name], hidden=name, twin=case(args=['--log-file', check.PLAIN_NAME]))
        with mock.patch.object(check, 'run_side', side_effect=[plain_old, plain_rust, rust]) as run:
            for one in (plain_old, plain_rust, rust):
                one.masked = check.mask_side(case(), self.root, one)
            found, _, _ = check.run_twin(c, self.root)
        # 名前に並びの在る件は、旧版に流さない。
        self.assertEqual([(call.args[0] is c.twin, call.kwargs['legacy']) for call in run.call_args_list],
                         [(True, True), (True, False), (False, False)])
        return found

    def test_a_strange_name_differs_from_the_plain_one_only_by_its_name(self):
        name, plain = b'\\\xe3\x81\\', os.fsencode(check.PLAIN_NAME)

        def made(word, **kw):
            tree = {'work': ('directory', 0o755, None), 'work/' + os.fsdecode(word): ('file', 0o600, b'x')}
            return side(**{'returncode': 0, 'stderr': b'NOTE: ' + word + b'\n', 'tree': tree, **kw})
        self.assertEqual(self.twin(made(plain), made(plain), made(name)), [])
        self.assertTrue(self.twin(made(plain), made(plain, returncode=3), made(name, returncode=3)), '普通の名前が旧版と違う')
        for wrong in ({'returncode': 3}, {'stderr': b'NOTE: x\n'}, {'stdout': b'x'}, {'marks': ['m']},
                      {'tree': made(plain).tree}, {'records': {'rm': [dict(argv=[b'rm'], env=[], cwd=b'/', fd0=b'char', fd1=b'pipe', fd2=b'pipe', pid=b'1')]}}):
            with self.subTest(wrong):
                self.assertTrue(self.twin(made(plain), made(plain), made(name, **wrong)))

    def test_the_old_one_never_runs_with_a_strange_name(self):
        strange = [c for c in check.all_cases('full') if c.twin]
        self.assertEqual(len(strange), check.CODESET_COUNTS['ログの場所'])
        with mock.patch.object(check.subprocess, 'Popen', side_effect=AssertionError('起動した')):
            for c in strange:
                with self.assertRaisesRegex(AssertionError, '^(?!起動した)'):
                    check.run_side(c, self.root, legacy=True)

    def test_only_the_tool_line_is_translated(self):
        english = (b"mktemp: failed to create directory via template '/t/tmp.XXXXXXXXXX': Permission denied\n", b"rm: cannot remove '/t/a': Permission denied\n",
                   b"wc: 'standard input': Is a directory\n")
        japanese = ('mktemp: テンプレート `/t/tmp.XXXXXXXXXX\' からディレクトリを作成できません: 許可がありません\n'.encode(),
                    "rm: '/t/a' を削除できません: 許可がありません\n".encode(), 'wc: 標準入力: ディレクトリです\n'.encode())
        for name in check.PAIR_ENGLISH:
            for one, other in zip(english, japanese):
                self.assertEqual(self.same(name, b'NOTE: a\n' + one, b'NOTE: a\n' + other), [], name)
                for old, rust in ((b'NOTE: b\n' + one, b'NOTE: a\n' + other), (one, other + b'x\n'), (one.replace(b'/t/', b'/u/').replace(b'Is a', b'Is x'), other),
                                  (one * 2, other * 2), (other, other), (one, one), (b'x' + one, b'x' + other)):
                    self.assertTrue(self.same(name, old, rust), (name, old))
        self.assertTrue(self.compare(self.named(name), side(6, stderr=one), side(5, stderr=other)))
        # 名前の 8 進の字は、元のバイトへ戻す。
        self.assertEqual(check.in_japanese(b"rm: cannot remove '/t/\\343\\201\\202': Permission denied\n", []),
                         "rm: '/t/あ' を削除できません: 許可がありません\n".encode())
        # 差の無い LC_TIME の件と、一覧の外の件では、日本語にしない。
        for name in ('地域設定/置き場2つ LC_TIME=zh_CN.CP936[rmの失敗]', '地域設定/置き場2つ LC_TIME=zh_CN[rmの失敗]', '地域設定/x', check.PAIR_STOPPED + 'rmの失敗]'):
            self.assertTrue(self.same(name, english[1], japanese[1]), name)

    def test_the_names_and_numbers_are_fixed(self):
        cases = check.all_cases('full')
        check.check_admitted(cases)
        lists = check.codeset_cases()
        for kind, count in check.STOPPED_COUNTS.items():
            self.assertEqual(len(lists[kind]), count)
        # 件が 1 つ無い・組が違う・認めた形が、決まった件の外に付いている。
        gone = [f"地域設定/{lists['データ'][0]}", f"地域設定/{lists['GBK(旧版は進む)'][0]}", check.PAIR_ENGLISH[0], check.PAIR_STOPPED + 'rmの失敗]',
                next(c.name for c in cases if c.kind == '止まる'), check.WHOLE_USAGE]
        for name in gone:
            with self.subTest(name), self.assertRaises(AssertionError):
                check.check_admitted([c for c in cases if c.name != name])
        for group, more in (('引数', {'soh': True}), ('引数', {'fixed': 'GBK'}), ('引数', {'like': {'LC_ALL': 'C'}}), ('地域設定', {'fixed': 'GBK'}),
                            ('文字コード', {'kind': '止まる', 'fixed': 'GBK'}), ('文字コード', {'kind': 'x'})):
            with self.subTest(group=group, more=more), self.assertRaises(AssertionError):
                check.check_admitted([*cases, case(group=group, label='足した件', **more)])
        name = gone[0]
        with self.subTest('別の組の形'), self.assertRaises(AssertionError):
            check.check_admitted([dataclasses.replace(c, fixed='GBK') if c.name == name else c for c in cases])
        for key in (*check.STOPPED_COUNTS, 'TCVN5712-1 の使い方の誤り'):
            for changed in (lists[key][1:], [*lists[key], '足した件'], [*lists[key][1:], lists[key][1]]):
                with self.subTest(key), mock.patch.object(check, 'codeset_cases', return_value={**lists, key: changed}), \
                        self.assertRaises(AssertionError):
                    check.check_admitted(cases)
        moved = {**lists, 'GBK(旧版も GBK)': [*lists['GBK(旧版も GBK)'][1:], lists['GBK(旧版は進む)'][0]],
                 'GBK(旧版は進む)': [*lists['GBK(旧版は進む)'][1:], lists['GBK(旧版も GBK)'][0]]}
        with self.subTest('2 つの組の入れ替え'), mock.patch.object(check, 'codeset_cases', return_value=moved), self.assertRaises(AssertionError):
            check.check_admitted(cases)
        with mock.patch.object(check, 'PAIR_ENGLISH', (*check.PAIR_ENGLISH, '地域設定/無い件')), self.assertRaises(AssertionError):
            check.check_admitted(cases)

    def test_every_codeset_case_keeps_its_values(self):
        cases = [c for c in check.all_cases('full') if c.group == '文字コード']
        self.assertEqual(len(cases), sum(check.CODESET_COUNTS.values()))
        self.assertEqual(len(check.STOPPED_CODESETS), 21)
        # Mac では流さない(理由の付いた一覧に入る)。
        self.assertTrue(all(check.static_mac_reason(c) for c in cases))
        # 認めた形の付く組。ほかの組は、件の環境のままの旧版と全部を比べる。
        shaped = {c.kind for c in cases if c.fixed or c.like or c.soh or c.twin}
        self.assertEqual(set(check.CODESET_COUNTS) - shaped, {'訳を道具に任せる'})
        ordinary = [c for c in cases if c.label.endswith('--dry-run]') and c.kind in ('ISO の普通の件', '訳を道具に任せる')]
        self.assertFalse([c.label for c in ordinary if c.fixed or c.like or c.soh])

    def test_every_count_mismatch_is_in_the_cases(self):
        names = {c.name for c in check.all_cases('full')}
        data = check.count_data()
        self.assertEqual({category for _, _, category, _, _ in data}, set(check.COUNT_KINDS))
        self.assertEqual(len({name for name, *_ in data}), len(data))
        for name, *_ in data:
            self.assertIn(f'地域設定/フォルダ[LC_ALL={name}]', names)
            self.assertIn(f'地域設定/フォルダ[LC_ALL={name} LC_CTYPE=C]', names)

    def test_launches_of_folder_locales_are_listed(self):
        # 道具を起動する件の一覧は、ケースにある名前だけで、その件だけが道具の起動を旧版と比べる。
        labels = json.loads(check.FOLDER_LAUNCHES.read_text(encoding='utf-8'))['labels']
        folder = {c.label: c.eucjp for c in check.all_cases('full') if c.label.startswith('フォルダ[')}
        self.assertEqual(len(labels), len(set(labels)))
        self.assertEqual({f'フォルダ[{label}]' for label in labels}, {label for label, launched in folder.items() if launched})
        self.assertFalse(all(folder.values()))


class MacDirectTest(unittest.TestCase):
    """Mac の実機で旧版と比べる入口(`--mac-old-bash`・`--mac-rm`)と、標準の `rm` の差の一覧。"""

    setUp = CompareTest.setUp
    LISTED = json.loads(check.MAC_RM_CASES.read_text(encoding='utf-8'))
    STOPS = '保護領域/umask[777]-置き場あり'   # C の旧版の終了値が 20 の件
    PLAIN = '保護領域/umask[777]'
    HEAD = 'NOTE: a\n'.encode()
    LOG = check.LOG_LEAD + b'\n'

    def sides(self, name, label, **change):
        """一覧の 1 つとちょうど同じ差の、旧版と Rust。change は、その値だけを変える。"""
        entry = {**self.LISTED['cases'][name][label], **change.pop('entry', {})}
        before = {'work': ('directory', 0o755, None), 'work/p.md': ('file', 0o644, b'x\n')}
        log = 'work/.claude/reviews/implementer-codex-iter1.md'
        line = entry['log'][1].encode() if entry['log'] else b''
        old_tree = {**before, log: ('file', 0, self.LOG + line), entry['folder'].replace('<state>', 'Ab12Cd'): ('directory', entry['mode'], None)}
        warnings = ''.join(('bash' if n is None else f'implement-agent.sh: line {n}') + ': warning: setlocale: LC_ALL: cannot change locale '
                           '(C/C): No such file or directory\n' for n in entry['warnings']).encode()
        old = side(entry['old'], stderr=self.HEAD + check.from_fixed_text(entry['stderr'], self.root).replace(b'<state>', b'Ab12Cd'), tree=old_tree)
        rust = side(entry['rust'], stderr=warnings + self.HEAD, tree={**before, log: ('file', 0, self.LOG)})
        for one, key in ((old, 'old_side'), (rust, 'rust_side')):
            one.initial = dict(before)
            for field, value in change.get(key, {}).items():
                setattr(one, field, value)
        return old, rust

    def found(self, name, label, **change):
        c = check.with_locale(self.named(name), label, self.LISTED['environments'][label])
        return check.mac_difference_problems(self.LISTED['cases'][name][label], c, self.root, *self.sides(name, label, **change))

    named = AdmittedTest.named

    def test_the_listed_differences_have_one_form(self):
        self.assertEqual(len(self.LISTED['cases']), 12)
        self.assertEqual(self.LISTED['environments'], {
            'LC_ALL=C': {'LC_ALL': 'C'}, 'LC_ALL=C/C': {'LC_ALL': 'C/C'}, 'LANG=xx_YY': {'LANG': 'xx_YY'}, 'LC_ALL=xx_YY': {'LC_ALL': 'xx_YY'},
            '変数なし': {}, 'LANG=en_US.UTF-8': {'LANG': 'en_US.UTF-8'}, 'LANG=ja_JP.UTF-8': {'LANG': 'ja_JP.UTF-8'},
            'LC_ALL=en_US.UTF-8': {'LC_ALL': 'en_US.UTF-8'}, 'LC_CTYPE=UTF-8': {'LC_CTYPE': 'UTF-8'}})
        stops = 0
        for name, forms in self.LISTED['cases'].items():
            goes_on = forms['LC_ALL=C']['old'] == 20
            stops += goes_on
            for label, entry in forms.items():
                utf8 = label == '変数なし' or 'UTF-8' in label
                want = ((1 if utf8 else 20), 0) if goes_on else (1, 2)
                self.assertEqual((entry['old'], entry['rust']), want, (name, label))
                # 20 の回だけログの最後の行が在り、UTF-8 の 1 の回だけ 290 行の文が在る。
                self.assertEqual(entry['log'] is not None, entry['old'] == 20, (name, label))
                self.assertEqual('line 290: ' in entry['stderr'] and 'unbound variable' in entry['stderr'], goes_on and utf8, (name, label))
                self.assertEqual(self.found(name, label), [], (name, label))
        self.assertEqual(stops, 5)

    def test_any_other_difference_fails(self):
        utf8 = '変数なし'
        twenty, one = self.LISTED['cases'][self.STOPS]['LC_ALL=C'], self.LISTED['cases'][self.STOPS][utf8]
        # 逆の値(20 の所の 1、1 の所の 20)と、その回の文が丸ごと逆の形。
        for label, code, other in (('LC_ALL=C', 1, one), ('LC_ALL=xx_YY', 1, one), (utf8, 20, twenty), ('LC_CTYPE=UTF-8', 20, twenty)):
            self.assertTrue(self.found(self.STOPS, label, old_side={'returncode': code}), label)
            self.assertTrue(self.found(self.STOPS, label, entry=other), label)
        lines = one['stderr'].splitlines(True)
        for label, change in (
                (utf8, {'entry': {'stderr': lines[0]}}), (utf8, {'entry': {'stderr': lines[1]}}),   # 290 行の文・rm の文の欠け
                (utf8, {'entry': {'stderr': one['stderr'].replace('line 290', 'line 291')}}),
                (utf8, {'entry': {'log': twenty['log']}}),            # 1 で終わる回のログの差
                ('LC_ALL=C', {'entry': {'log': None}}),               # 20 で終わる回のログの行の欠け
                ('LC_ALL=C', {'entry': {'log': [twenty['log'][0], twenty['log'][1] + 'x\n']}}),
                ('LC_ALL=C', {'entry': {'stderr': ''}}), ('LC_ALL=C', {'entry': {'mode': 0o700}}),
                ('LC_ALL=C', {'entry': {'folder': 'work/implement-<state>'}}),
                ('LC_ALL=C', {'entry': {'rust': 2}}), ('LC_ALL=C', {'entry': {'warnings': [None, 354]}}),
                ('LC_ALL=C/C', {'entry': {'warnings': []}}), ('LC_ALL=C/C', {'entry': {'warnings': [None, 354, 260]}}),
                ('LC_ALL=C', {'rust_side': {'stdout': b'x'}}), ('LC_ALL=C', {'rust_side': {'stderr': self.HEAD * 2}})):
            self.assertTrue(self.found(self.STOPS, label, **change), (label, change))

    def test_rust_removes_only_its_own_folder(self):
        _, rust = self.sides(self.PLAIN, 'LC_ALL=C')
        kept = dict(rust.tree)
        for tree in ({k: v for k, v in kept.items() if k != 'work/p.md'}, {**kept, 'work/p.md': ('file', 0o600, b'x\n')},
                     {**kept, 'work/p.md': ('file', 0o644, b'y\n')}, {**kept, 'work/new': ('file', 0o644, b'')},
                     {**kept, 'home/implement-Ab12Cd': ('directory', 0, None)}):
            self.assertTrue(self.found(self.PLAIN, 'LC_ALL=C', rust_side={'tree': tree}), tree)
        # 旧版も同じ物を消していても、流す前に在った物が無くなれば不合格。
        old, _ = self.sides(self.PLAIN, 'LC_ALL=C')
        both = [{k: v for k, v in one.items() if k != 'work/p.md'} for one in (old.tree, kept)]
        self.assertTrue(self.found(self.PLAIN, 'LC_ALL=C', old_side={'tree': both[0]}, rust_side={'tree': both[1]}))

    def chosen(self, listed=None, rm=None):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'list.json'
            path.write_text(json.dumps(listed or self.LISTED), encoding='utf-8')
            with mock.patch.object(check, 'MAC_RM_CASES', path):
                return check.mac_direct_cases(check.all_cases('mac'), rm=rm)

    def test_the_list_decides_which_cases_run(self):
        cases, entries, skipped, problems = self.chosen()
        names = [c.name for c in cases]
        self.assertEqual((problems, len(names), len(set(names)), len(entries)), ([], 920 + 96, 920 + 96, 108))
        self.assertEqual(len(skipped) + 920, len(check.all_cases('mac')))
        self.assertTrue(set(entries) <= set(names))
        self.assertTrue(all(c.env['LC_ALL'] == 'C' for c in cases[:920]))
        self.assertEqual([c.env for c in cases if c.name == f'{self.PLAIN} <変数なし>'], [{}])
        # 一覧に無い名前を足すと不合格。1 件を抜くと、その件の差をふつうの件と同じに比べるので不合格。
        extra = {**self.LISTED, 'cases': {**self.LISTED['cases'], '保護領域/無い件': self.LISTED['cases'][self.PLAIN]}}
        self.assertTrue(self.chosen(extra)[3])
        fewer = {**self.LISTED, 'cases': {k: v for k, v in self.LISTED['cases'].items() if k != self.PLAIN}}
        self.assertNotIn(self.PLAIN, self.chosen(fewer)[1])
        self.assertTrue(check.compare_sides(self.named(self.PLAIN), self.root, *self.sides(self.PLAIN, 'LC_ALL=C')))
        lost = {**self.LISTED, 'cases': {**self.LISTED['cases'], self.PLAIN: {'LC_ALL=C': self.LISTED['cases'][self.PLAIN]['LC_ALL=C']}}}
        self.assertTrue(self.chosen(lost)[3])
        # 差が無くなった件(旧版と Rust が同じ)も不合格。
        old, rust = self.sides(self.PLAIN, 'LC_ALL=C')
        self.assertTrue(check.mac_difference_problems(self.LISTED['cases'][self.PLAIN]['LC_ALL=C'], self.named(self.PLAIN), self.root, rust, rust))

    def test_another_rm_admits_nothing_and_runs_the_c_locale_only(self):
        cases, entries, _, problems = self.chosen(rm='/opt/homebrew/bin/grm')
        self.assertEqual((len(cases), entries, problems), (920, {}, []))
        self.assertEqual({c.env['LC_ALL'] for c in cases}, {'C'})

    def test_nothing_is_admitted_unless_the_option_is_given(self):
        # Linux の範囲 full でも、認める差は空のまま(表に値が入るのは --mac-old-bash の回の main だけ)。
        self.assertEqual(check.MAC_DIFFERENCES, {})
        differ = self.sides(self.PLAIN, 'LC_ALL=C')
        with mock.patch.object(check, 'run_side', side_effect=differ), mock.patch.object(check, 'remove_root'):
            self.assertTrue(check.run_case(self.named(self.PLAIN), self.root)[0])
        entry = {self.PLAIN: self.LISTED['cases'][self.PLAIN]['LC_ALL=C']}
        with mock.patch.object(check, 'run_side', side_effect=self.sides(self.PLAIN, 'LC_ALL=C')), \
                mock.patch.object(check, 'remove_root'), mock.patch.object(check, 'MAC_DIFFERENCES', entry):
            self.assertEqual(check.run_case(self.named(self.PLAIN), self.root)[0], [])

    def test_wrong_options_are_refused(self):
        def bash(version):
            path = self.root / f'bash-{version}'
            path.write_text(f'#!/bin/sh\nprintf %s {version}\n')
            path.chmod(0o755)
            return str(path)
        good = bash('5.2.21')
        self.assertEqual(check.mac_program('--mac-old-bash', good, bash=True), good)
        plain = self.root / 'plain'
        plain.write_text('')
        for args in (['--mac-rm', '/bin/rm'], ['--mac-old-bash', bash('5.3.20')], ['--mac-old-bash', bash('3.2.57')],
                     ['--mac-old-bash', 'bash'], ['--mac-old-bash', str(plain)], ['--mac-old-bash', str(self.root)],
                     ['--mac-old-bash', good, '--mac-rm', 'rm'], ['--mac-old-bash', good, '--mac-rm', str(self.root / 'none')],
                     ['--mac-old-bash', good, '--scope', 'full'], ['--mac-old-bash', '']):
            shown = args if '--scope' in args else [*args, '--scope', 'mac']
            with mock.patch('sys.stderr'), mock.patch.object(check, 'fixture_path', side_effect=AssertionError('進んだ')), \
                    self.assertRaises(SystemExit) as caught:
                check.main(['--fixture', '/none', *shown])
            self.assertEqual(caught.exception.code, 2, args)

    def test_a_mac_without_the_option_uses_the_fixed_results(self):
        # Homebrew の bash が在っても、引数が無ければ旧版を流さない。
        seen = {}

        def stop(*_):
            seen['bash'] = check.BASH
            raise KeyboardInterrupt
        with mock.patch.multiple(check, SYSTEM='darwin', LINUX=False, FIXTURE=None, BASH=None), \
                mock.patch.object(check, 'find_bash', return_value='/opt/homebrew/bin/bash'), \
                mock.patch.object(check, 'fixture_path', return_value=Path('/none')), mock.patch('builtins.print'), \
                mock.patch.object(check, 'check_sources', side_effect=stop), self.assertRaises(KeyboardInterrupt):
            check.main(['--fixture', '/none'])
        self.assertEqual(seen, {'bash': None})

    def test_the_wrapper_calls_the_given_rm(self):
        tools = check.Tools(self.root / 'a', rm='/given/rm')
        self.assertEqual(tools.real['rm'], '/given/rm')
        self.assertEqual(check.Tools(self.root / 'b').real['rm'], check.real_tool('rm'))

    @unittest.skipUnless(os.environ.get('R4X1_TEST_FIXTURE') and sys.platform.startswith('linux'),
                         'R4X1_TEST_FIXTURE(implement_agent_contract の絶対パス)を渡した Linux だけで流す')
    def test_a_rm_like_the_one_of_the_mac_gives_the_listed_differences(self):
        # Mac の標準の rm のまね(読めないフォルダを消さずに失敗する)で、本物の旧版と Rust を流す。Linux でも形が同じ 3 通り。
        root = check.work_root()
        self.addCleanup(lambda: (check.make_writable(root), __import__('shutil').rmtree(root, ignore_errors=True)))
        rm = root / 'mac-rm'
        rm.write_text('#!/bin/sh\nfor p; do case $p in -*) continue;; esac\nif [ -d "$p" ] && ! ls "$p" >/dev/null 2>&1; then\n'
                      'echo "rm: $p: Permission denied" >&2; exit 1; fi; done\nexec /bin/rm "$@"\n')
        rm.chmod(0o755)
        before = os.umask(0o022)
        self.addCleanup(os.umask, before)
        cases, entries, _, _ = self.chosen()
        labels = ('<LANG=xx_YY>', '<LC_ALL=xx_YY>')
        cases = [c for c in cases if c.name in entries and (c.name in self.LISTED['cases'] or c.label.endswith(labels))]
        self.assertEqual(len(cases), 36)

        def run(tool, admitted):
            with mock.patch.multiple(check, FIXTURE=check.fixture_path(os.environ['R4X1_TEST_FIXTURE']), BASH=check.find_bash(),
                                     TOOLS=check.Tools(root / 'tools', rm=tool), BACK=check.Back(), MAC_DIFFERENCES=admitted):
                return {name: found for name, found in check.run_cases(cases, root, 4)[0].items() if found}
        self.assertEqual(run(str(rm), entries), {})
        self.assertEqual(len(run(str(rm), {})), 36)       # 一覧が無ければ、全部が不合格
        self.assertEqual(run(None, {}), {})               # Linux の rm では、差が無い
        self.assertEqual(len(run(None, entries)), 36)     # 差が無くなっても、不合格


class MaskTest(unittest.TestCase):
    """保護領域の名前とログの実行日時の伏せ方(形・範囲・1 つに揃うこと)と、木の取り方。"""

    def setUp(self):
        check.BACK = check.Back(bash={}, libc={})
        self.addCleanup(setattr, check, 'BACK', None)
        # 実体のパスで持つ。Mac の `/var` は `/private/var` へのリンクなので、そのままだと実体の長さを照らすテストがずれる。
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(check.remove_root, self.root)
        self.moment = int(time.time())       # 日時の字と範囲を、同じ時刻から作る(間に秒が変わると、範囲を外れるため。#621)

    def problems(self, c, value):
        return check.mask_side(c, self.root, value).problems

    def log(self, date, tail=b'\nx\n'):
        value = side(tree={'work/l.md': ('file', 0o644, check.LOG_LEAD + '\n- 実行日時: '.encode() + date + tail)})
        value.span, value.zone = (self.moment, self.moment + 1), (b'UTC0', None)
        return value

    def now(self, shift=0):
        return time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(self.moment + shift)).encode()

    def test_one_name_is_masked_and_two_names_fail(self):
        one = side(stderr=b'/s/implement-Ab12Cd\n', tree={'s/implement-Ab12Cd': ('directory', 0o700, None)})
        masked = check.mask_side(case(), self.root, one)
        self.assertEqual((masked.problems, masked.names), ([], [b'Ab12Cd']))
        self.assertEqual(masked.stderr, b'/s/implement-<state>\n')
        two = side(stderr=b'/s/implement-Ab12Cd\n', tree={'s/implement-Ab12Ce': ('directory', 0o700, None)})
        self.assertTrue(self.problems(case(), two))
        # `mktemp` の雛形の字面は伏せず、長さや字の違う名前も伏せない(差として残る)。
        for text in (b'/s/implement-XXXXXX\n', b'/s/implement-Ab12C\n', b'/s/implement-Ab12Cde\n', b'/s/implement-Ab-2Cd\n'):
            self.assertEqual(check.mask_side(case(), self.root, side(stderr=text)).stderr, text)

    def test_a_cut_name_keeps_its_length(self):
        cut = case(fsize=10)
        first = check.mask_side(cut, self.root, side(stderr=b'/s/implement-Ab1')).stderr
        self.assertEqual(first, check.mask_side(cut, self.root, side(stderr=b'/s/implement-Zz9')).stderr)
        self.assertNotEqual(first, check.mask_side(cut, self.root, side(stderr=b'/s/implement-Zz')).stderr)
        self.assertNotEqual(first, check.mask_side(cut, self.root, side(stderr=b'/s/implement-Z_9')).stderr)
        # 書き込みを切っていないケースでは、途中で切れた名前を伏せない。
        self.assertEqual(check.mask_side(case(), self.root, side(stderr=b'/s/implement-Ab1')).stderr, b'/s/implement-Ab1')

    def test_date_shape_and_range(self):
        self.assertEqual(self.problems(case(), self.log(self.now())), [])
        self.assertEqual(self.problems(case(), self.log(b'')), [], '日時を取れなかった空の欄')
        self.assertTrue(self.problems(case(), self.log(b'2001-02-03 04:05:06')), '範囲の外')
        self.assertTrue(self.problems(case(), self.log(self.now().replace(b' ', b'T'))), '形の違い')
        self.assertTrue(self.problems(case(), self.log(self.now() + b' UTC')), '後ろに字がある')
        self.assertTrue(self.problems(case(), self.log(self.now()[:-1])), '切っていないのに短い')

    def test_the_edges_of_the_range(self):
        for shift, good in ((-1, False), (0, True), (1, True), (2, False)):
            with self.subTest(shift=shift):
                self.assertEqual(not self.problems(case(), self.log(self.now(shift))), good)

    def test_the_dates_do_not_depend_on_the_moving_clock(self):
        clock, plain = itertools.count(1_800_000_000), time.gmtime
        with mock.patch.object(time, 'time', lambda: float(next(clock))), \
                mock.patch.object(time, 'gmtime', lambda n=None: plain(next(clock) if n is None else n)):
            self.setUp()                     # 時計を読むたびに 1 秒進む形で、始めから流す
            self.test_date_shape_and_range()
            self.test_a_cut_date_must_be_a_prefix_of_a_real_date()
            self.test_masking_problems_reach_the_comparison()

    def test_a_cut_date_must_be_a_prefix_of_a_real_date(self):
        cut = case(fsize=10)
        self.assertEqual(self.problems(cut, self.log(self.now()[:12], tail=b'')), [])
        self.assertTrue(self.problems(cut, self.log(b'2001-02-03 0', tail=b'')))
        self.assertTrue(self.problems(cut, self.log(self.now()[:12])), '行の途中で短い')

    def test_masking_problems_reach_the_comparison(self):
        good, bad = self.log(self.now()), self.log(b'2001-02-03 04:05:06')
        good.initial = bad.initial = {}
        self.assertEqual(check.compare_sides(case(), self.root, good, self.log(self.now())), [])
        self.assertTrue(check.compare_sides(case(), self.root, good, bad))
        both = self.log(b'2001-02-03 04:05:06')
        self.assertTrue(check.compare_sides(case(), self.root, bad, both), '両方が同じ誤り')

    def locked(self, mode, data):
        """mode のフォルダの中にログのある木を取る(data が None ならログを置かない)。"""
        folder = self.root / 'work'
        folder.mkdir()
        if data is not None:
            (folder / 'l.md').write_bytes(data)
            (folder / 'l.md').chmod(0o200)
        folder.chmod(mode)
        try:
            tree = check.snapshot(self.root)
            self.assertEqual(folder.stat().st_mode & 0o7777, mode, '取った後に mode が元へ戻る')
            folder.chmod(0o700)
            if data is not None:
                self.assertEqual((folder / 'l.md').stat().st_mode & 0o7777, 0o200)
        finally:
            check.remove_root(self.root)
            self.root.mkdir()
        return side(tree=tree)

    def test_logs_in_an_unreadable_folder_are_compared(self):
        for mode in (0o333, 0o444, 0o000):
            old = self.locked(mode, b'log 1\n')
            self.assertEqual(old.tree['work'], ('directory', mode, None))
            self.assertEqual(check.compare_sides(case(), self.root, old, self.locked(mode, b'log 1\n')), [])
            old = self.locked(mode, b'log 1\n')
            self.assertTrue(check.compare_sides(case(), self.root, old, self.locked(mode, b'log 2\n')), '1 バイト違う')
            old = self.locked(mode, b'log 1\n')
            self.assertTrue(check.compare_sides(case(), self.root, old, self.locked(mode, None)), 'ログが無い')

    def test_a_tree_longer_than_the_path_limit_is_read_and_removed(self):
        total = os.pathconf('/', 'PC_PATH_MAX') + 500
        place = self.root / 'deep' / check.long_place(self.root / 'deep', total)
        self.assertEqual(len(os.fsencode(os.path.realpath(place))), total)
        (place / 'f').write_bytes(b'x')
        (place / 'f').chmod(0o640)
        place.chmod(0o333)
        tree = check.snapshot(self.root)
        self.assertEqual(stat.S_IMODE(place.stat().st_mode), 0o333)
        self.assertEqual([value for name, value in tree.items() if name.endswith('/f')], [('file', 0o640, b'x')])
        self.assertEqual(max(map(len, tree)), total - len(os.fsencode(self.root)) - 1 + len('/f'))
        check.remove_root(self.root)
        self.assertFalse(self.root.exists())

    def test_a_running_side_is_read_without_changing_modes(self):
        folder = self.root / 'work'
        folder.mkdir()
        folder.chmod(0o333)
        with mock.patch.object(check.os, 'chmod', side_effect=AssertionError('権限を変えた')):
            tree = check.snapshot(self.root, force=False)
        self.assertEqual(tree['work'], ('directory', 0o333, 'unreadable'))

    def test_root_must_be_outside_of_tmp(self):
        for path in ('/tmp', '/tmp/x/y'):
            with self.assertRaises(AssertionError):
                check.check_root(path)
        with mock.patch.dict(os.environ, {'TMPDIR': '/var/lib'}), self.assertRaises(AssertionError):
            check.check_root('/var/lib/x')
        with mock.patch.dict(os.environ, {'TMPDIR': '/tmp'}):
            check.check_root('/var/lib/x')
        with mock.patch.dict(os.environ, {'R4X1_WORK': '/tmp'}):
            before = set(os.listdir('/tmp'))
            with self.assertRaises(AssertionError):
                check.work_root()
            left = [n for n in set(os.listdir('/tmp')) - before if n.startswith('r4x1-')]
            self.assertEqual(left, [], '失敗した根を残さない')


class StageTest(unittest.TestCase):
    def test_final_line(self):
        self.assertEqual(check.final_line(0, 0, 0), (1, '不合格: 比べた件数が 0 件'))
        self.assertEqual(check.final_line(5, 1, 0)[0], 1)
        self.assertEqual(check.final_line(5, 0, 2, 'mac'), (0, '合格: 5 件(未実施 2 件)'))
        self.assertEqual(check.final_line(5, 0, 0), (0, '合格: 5 件(未実施 0 件)'))

    def test_full_scope_fails_on_unperformed(self):
        # 範囲 full(Linux の基準)では、未実施が 1 件でもあれば不合格にする。
        code, line = check.final_line(5, 0, 2)
        self.assertEqual(code, 1)
        self.assertTrue(line.startswith('不合格: 範囲 full で未実施が 2 件ある'), line)
        self.assertEqual(check.final_line(5, 0, 2, 'full')[0], 1)

    def test_full_requirements_need_strace_ja_locale_and_zones(self):
        locales = {b'c', b'c.utf8', b'posix', b'ja_jp.utf8', b'ja_jp.eucjp'}
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        zones = Path(folder.name)
        for name in ('Asia/Tokyo', 'right/Asia/Tokyo'):
            (zones / name).parent.mkdir(parents=True)
            (zones / name).write_bytes(b'')
        patched = mock.patch.object(check, 'ZONES', zones)
        patched.start()
        self.addCleanup(patched.stop)
        with mock.patch.object(check, 'strace_usable', return_value=True), \
                mock.patch.object(check, 'installed_locales', return_value=locales):
            self.assertEqual(check.full_requirements(), [])
            # 旧版とフランス語の訳も比べる範囲 full は、fr の 3 つも要る。
            with mock.patch.object(check, 'find_mo', return_value=None):
                self.assertEqual([item.split()[0] for item in check.full_requirements(french=True)], ['locale', 'フランス語の翻訳ファイル', 'フランス語の翻訳ファイル'])
            with mock.patch.object(check, 'find_mo', return_value=Path('x.mo')), \
                    mock.patch.object(check, 'installed_locales', return_value=locales | {b'fr_fr.utf8'}):
                self.assertEqual(check.full_requirements(french=True), [])
        with mock.patch.object(check, 'strace_usable', return_value=False), \
                mock.patch.object(check, 'installed_locales', return_value=locales):
            missing = check.full_requirements()
        self.assertEqual(len(missing), 1)
        self.assertIn('strace', missing[0])
        with mock.patch.object(check, 'strace_usable', return_value=True), \
                mock.patch.object(check, 'installed_locales', return_value=locales - {b'ja_jp.utf8'}):
            missing = check.full_requirements()
        self.assertEqual(len(missing), 1)
        self.assertIn('ja_JP.utf8', missing[0])
        with mock.patch.object(check, 'strace_usable', return_value=False), \
                mock.patch.object(check, 'installed_locales', return_value=set()):
            missing = check.full_requirements()
        self.assertEqual(len(missing), 2)
        (zones / 'right/Asia/Tokyo').unlink()
        with mock.patch.object(check, 'strace_usable', return_value=True), \
                mock.patch.object(check, 'installed_locales', return_value=locales):
            found = check.full_requirements()
        self.assertEqual(len(found), 1)
        self.assertIn('tzdata-legacy', found[0])
        # 足りない要件は不一致として数え、最後の行を不合格にする(main と同じ数え方)。
        self.assertEqual(check.final_line(5, len(missing), 0), (1, '不合格: 2 件の不一致(5 件中)'))

    def test_missing_case_is_found(self):
        # 群「文字コード」が中身を借りない群を 1 つ外す。
        with mock.patch.object(check, 'GROUPS', tuple(group for group in check.GROUPS if group is not check.group_state_dir)):
            self.assertTrue(check.check_case_lists())
        self.assertEqual(check.check_case_lists(), [])

    def test_wrapper_presence_change_is_found(self):
        self.assertEqual(check.wrapper_differences(side(2, stderr=b'x'), side(2, stderr=b'x')), [])
        self.assertTrue(check.wrapper_differences(side(2, stderr=b'x'), side(2, stderr=b'y')))
        self.assertTrue(check.wrapper_differences(side(2), side(20)))

    def test_function_presence_change_is_found(self):
        # BASH_ENV の関数を置いた旧版の結果が、置かない旧版と違えば、段が不合格になる。
        def fake(changed):
            def run(c, base, legacy):
                value = side(stderr=b'y' if c.guard_functions and changed else b'x')
                value.masked = check.mask_side(c, base, value)
                return value
            return run
        with tempfile.TemporaryDirectory() as folder:
            for changed in (False, True):
                with mock.patch.object(check, 'run_side', fake(changed)):
                    count, problems = check.run_function_stage(Path(folder), 2)
                self.assertGreater(count, 0)
                self.assertEqual(len(problems), count if changed else 0)

    def test_core_pattern_file_name_sets_core_zero(self):
        cases = [case(), case(label='m')]
        self.assertTrue(all(c.core0 for c in check.apply_core_limit(cases, 'core.%p')))
        self.assertFalse(any(c.core0 for c in check.apply_core_limit(cases, '|/usr/share/apport/apport %p')))
        self.assertFalse(check.core_file_pattern('(読めない)'))

    def test_execve_env_is_read_from_strace(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'trace'
            path.write_text('12 execve("/usr/bin/grep", ["grep", "-q"], ["B=\\303\\251", "A=x\\ny", "_=/usr/bin/grep"])'
                            ' = 0\n', encoding='utf-8')
            self.assertEqual(check.execve_env(path, 'grep'), [b'A=x\ny', 'B=é'.encode()])
            self.assertIsNone(check.execve_env(Path(directory) / 'none', 'grep'))
            # ほかのプロセスの行が挟まって 2 行に分かれた起動も、同じに読む(#614)
            path.write_text('12 execve("/usr/bin/grep", ["grep"], ["A=x", "_=/usr/bin/grep"] <unfinished ...>\n'
                            '13 close(3)                          = 0\n12 <... execve resumed>)             = 0\n', encoding='utf-8')
            self.assertEqual(check.execve_env(path, 'grep'), [b'A=x'])

    def test_excluded_env_inputs_fail(self):
        check.check_input_env([b'PATH=/x', b'LANG=C'], ())
        with self.assertRaises(AssertionError):
            check.check_input_env([b'BASH_ENV=/x'], ())
        with self.assertRaises(AssertionError):
            check.check_input_env([b'BASH_FUNC_x%%=() { :; }'], ())
        check.check_input_env([b'CDPATH=/x'], ('CDPATH',))

    def test_case_names_are_unique_and_lists_match(self):
        names = [c.name for c in check.all_cases('full')]
        self.assertEqual(len(names), len(set(names)))
        data = json.loads(check.MAC_UNPERFORMED.read_text(encoding='utf-8'))['cases']
        mac = {c.name for c in check.all_cases('mac')}
        self.assertFalse(mac & set(data), 'Mac の一覧のケースを Mac の範囲で流している')
        self.assertEqual(len(mac) + len(data), len(names))

    def test_case_lists_do_not_depend_on_the_machine(self):
        # Mac で作った一覧も、Linux で作った固定の一覧と同じ(機械で分かれるケースは、範囲 mac の外し方で扱う)。
        fixed = json.loads(check.CASE_LISTS.read_text(encoding='utf-8'))
        self.assertEqual(check.case_lists(), fixed)
        linux = {scope: [c.name for c in check.all_cases(scope)] for scope in ('full', 'mac')}
        with mock.patch.object(check, 'LINUX', False), mock.patch.object(check, 'SYSTEM', 'darwin'):
            self.assertEqual(check.case_lists(), fixed)
            self.assertEqual({scope: [c.name for c in check.all_cases(scope)] for scope in ('full', 'mac')}, linux)

    def test_mac_fixed_covers_the_mac_scope(self):
        # 範囲 mac のケースは、Mac の固定期待に入れるか、理由を付けて入れないかのどちらか一方。群ごとに 1 件以上入れる。
        data = json.loads(check.MAC_FIXED.read_text(encoding='utf-8'))
        mac = {c.name: c.group for c in check.all_cases('mac')}
        self.assertFalse(set(data['cases']) & set(data['unperformed']))
        self.assertEqual(set(data['cases']) | set(data['unperformed']), set(mac))
        for group in set(mac.values()):
            self.assertTrue(any(mac[name] == group for name in data['cases']), group)
        for reason in data['unperformed'].values():
            self.assertGreater(len(reason), 10)

    def fixed_entry(self, c, root, old):
        old.masked = check.mask_side(c, root, old)
        return check.mac_fixed_entry(c, root, old)

    def test_mac_fixed_entry_round_trip_and_reasons(self):
        check.BACK = check.Back(bash={}, libc={})
        self.addCleanup(setattr, check, 'BACK', None)
        root = Path('/x/linux-root')
        records = {'grep': [{'argv': [b'grep', b'-q', b'[^[:space:]]', str(root).encode() + b'/p.md'], 'ppid': b'100',
                             'env': []}]}
        initial = {'work': ('directory', 0o755, None), 'home': ('directory', 0o700, None)}

        def tree(where):
            """旧版が変えた木(ログ 1 つ。中身に根のパスが入る)。"""
            return {**initial, 'work/l.md': ('file', 0o644, b'log ' + str(where).encode() + b'\n')}

        old = side(-signal.SIGTERM, stderr=OLD_PATH + b': x ' + str(root).encode() + b'/p.md\n', records=records,
                   marks=['stop-grep'], tree=tree(root))
        old.initial = dict(initial)
        c = case(args=list(check.VALID))
        entry = self.fixed_entry(c, root, old)
        self.assertIsInstance(entry, dict)
        self.assertEqual(entry['returncode'], 'SIGTERM')
        self.assertEqual(list(entry['tree']), ['work/l.md'])
        self.assertNotIn(str(root), json.dumps(entry))
        mac_root = Path('/private/var/folders/mac-root-longer')

        def rust(files):
            value = side(-signal.SIGTERM, stderr=b'', tree=files)
            value.initial = dict(initial)
            value.masked = check.mask_side(c, mac_root, value)
            return value

        good = rust(tree(mac_root))
        back = check.side_from_fixed(entry, mac_root, good)
        self.assertEqual(back.returncode, -signal.SIGTERM)
        self.assertEqual(back.masked.stderr, OLD_PATH + b': x ' + str(mac_root).encode() + b'/p.md\n')
        self.assertEqual(int(back.records['grep'][0]['ppid']), back.pid)
        self.assertEqual(back.marks, ['stop-grep'])
        # 根の長さが違っても、同じ中身の木は同じ。1 か所でも違えば(中身・mode・余分・欠け)不合格。
        self.assertEqual(back.masked.tree, good.masked.tree)
        silent = dict(entry, stderr='', records={})

        def compared(files):
            value = rust(files)
            return check.compare_sides(c, mac_root, check.side_from_fixed(silent, mac_root, value), value)

        self.assertEqual(compared(tree(mac_root)), [])
        self.assertTrue(compared({**tree(mac_root), 'work/l.md': ('file', 0o644, b'log\n')}))
        self.assertTrue(compared({**tree(mac_root), 'work/l.md': ('file', 0o600, tree(mac_root)['work/l.md'][2])}))
        self.assertTrue(compared({**tree(mac_root), 'work/more': ('file', 0o644, b'')}))
        self.assertTrue(compared(dict(initial)))
        # 入れないケース: Rust も grep を起動する形・`//` で始まる dirname の値・errno の文・伏せられない結果。
        dash = case(args=['--runner', 'codex', '--prompt-file', '-v', '--cwd', '.'])
        self.assertIsInstance(self.fixed_entry(dash, root, old), str)
        slash = side(20, records={'dirname': [{'argv': [b'dirname', b'//a'], 'ppid': b'1', 'env': []}]})
        self.assertIn('dirname', self.fixed_entry(c, root, slash))
        self.assertIn('errno', self.fixed_entry(c, root, side(1, stderr=b'x: No such file or directory\n')))
        names = side(1, stderr=b'/implement-Ab12Cd /implement-Ab12Ce\n')
        self.assertIn('伏せられない', self.fixed_entry(c, root, names))

    def test_mac_fixed_link_mode_is_the_mode_of_this_machine(self):
        # 固定期待の symlink の mode(Linux の 0777)だけを、この機械で作る symlink の mode に替える。リンク先・種類・
        # mode の違いは、今までどおり不合格。
        initial = {'work': ('directory', 0o755, None)}
        entry = {'returncode': 0, 'stdout': '', 'stderr': '', 'records': {}, 'marks': [], 'boundary': False,
                 'tree': {'work/l': ['symlink', 0o777, 'a'], 'work/f': ['file', 0o644, 'x']}}
        root = Path('/x/mac-root')

        def compared(link, entry=entry, plain=('file', 0o644, 'x')):
            value = side(tree={**initial, 'work/l': link, 'work/f': plain})
            value.initial = dict(initial)
            value.masked = check.mask_side(case(), root, value)
            return check.compare_sides(case(), root, check.side_from_fixed(entry, root, value), value)

        for made, other in ((0o755, 0o777), (0o777, 0o755)):
            with self.subTest(oct(made)), mock.patch.object(check, 'made_link_mode', return_value=made):
                self.assertEqual(compared(('symlink', made, 'a')), [])
                self.assertTrue(compared(('symlink', other, 'a')), 'mode が違う')
                self.assertTrue(compared(('symlink', made, 'b')), 'リンク先が違う')
                self.assertTrue(compared(('file', made, 'a')), '種類が違う')
                self.assertTrue(compared(('symlink', made, 'a'), plain=('file', 0o755, 'x')), 'ファイルの mode は替えない')
        # 固定期待の値が 0777 でなければ、替えずに止める。
        broken = {**entry, 'tree': {'work/l': ['symlink', 0o755, 'a']}}
        with self.assertRaises(check.Mismatch):
            compared(('symlink', 0o755, 'a'), entry=broken)

    def test_link_mode_is_measured_and_simulated(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve() / 'root'
            (root / 'work').mkdir(parents=True)
            os.symlink('a', root / 'work/l')
            (root / 'work/f').write_bytes(b'x')
            (root / 'work/f').chmod(0o640)
            real = (root / 'work/l').lstat().st_mode & 0o7777
            with mock.patch.object(check, 'SIMULATE_MAC', False):
                self.assertEqual(check.made_link_mode(), real)
                self.assertEqual(check.snapshot(root)['work/l'], ('symlink', real, b'a'))
            # 模擬は、symlink の mode だけを Mac の値で読む。
            with mock.patch.object(check, 'SIMULATE_MAC', True):
                self.assertEqual(check.made_link_mode(), 0o755)
                self.assertEqual(check.snapshot(root)['work/l'], ('symlink', 0o755, b'a'))
                self.assertEqual(check.snapshot(root)['work/f'], ('file', 0o640, b'x'))

    def mac_locale(self, changes, errno=True):
        """Mac の地域設定の件の期待と、期待どおりの結果に changes を当てた Rust の結果を比べる(名前 → 問題)。"""
        shapes = json.loads(check.MAC_LOCALE_FIXED.read_text(encoding='utf-8'))['shapes']
        check.BACK = check.Back(bash={}, libc={})
        self.addCleanup(setattr, check, 'BACK', None)
        listed, root, found = check.mac_locale_cases(), Path('/x/mac-root'), {}
        entries = check.mac_locale_entries(listed, shapes, errno)
        for c, _, _ in listed:
            blank = check.Side(0, b'', b'', {}, {}, [], 1, False, {}, False, masked=check.Masked(b'', b'', {}, {}, [], []))
            old, rust = (check.side_from_fixed(entries[c.name], root, blank) for _ in range(2))
            rust.records = {}
            rust.masked.stderr = changes(rust.masked.stderr.replace(str(check.OLD).encode(), check.FIXED_NAME))
            found[c.label] = check.compare_sides(c, root, old, rust)
        return found

    def test_mac_locales_are_compared_with_the_measured_rules(self):
        tail = b': No such file or directory'
        labels = {c.label for c, _, _ in check.mac_locale_cases()}
        self.assertEqual(labels, {f'Macの実測[{name}]' for name in (
            'LC_ALL=en_US.UTF-8', 'LC_ALL=ja_JP.UTF-8', 'LC_ALL=en_US', 'LC_ALL=C.UTF-8', 'LC_ALL=UTF-8', 'LC_ALL=xx_YY', 'LC_ALL=xx_YY.UTF-8',
            'LC_ALL=C', 'LC_ALL=', '変数なし', 'LANG=xx_YY')})
        warned = {f'Macの実測[LC_ALL={name}]' for name in ('UTF-8', 'xx_YY', 'xx_YY.UTF-8')}
        moved = {'Macの実測[変数なし]', 'Macの実測[LANG=xx_YY]'}
        wrong = lambda changes: {label for label, problems in self.mac_locale(changes).items() if problems}  # noqa: E731
        self.assertEqual(wrong(lambda err: err), set())
        # 警告が無い・末尾の errno の文が無い・名前が違うと、警告の 3 件が落ちる。
        self.assertEqual(wrong(lambda err: re.sub(rb'(?m)^.*warning: setlocale.*\n', b'', err)), warned)
        self.assertEqual(wrong(lambda err: re.sub(rb'(?m)(warning: .*)' + tail + b'$', rb'\1', err)), warned)
        self.assertEqual(wrong(lambda err: err.replace(b'locale (', b'locale (x')), warned)
        # 入っている地域設定に警告を出すと落ちる(直す前の Rust の形)。
        self.assertEqual(wrong(lambda err: b'bash: warning: setlocale: LC_ALL: cannot change locale (en_US.UTF-8)' + tail + b'\n' + err), labels)
        # cd の失敗の文の名前を、ASCII の引用で出すと落ちる。
        self.assertEqual(wrong(lambda err: err.replace("q'é".encode(), rb"$'q\'\303\251'")), moved)

    def test_mac_locale_shapes_are_fixed(self):
        shapes = json.loads(check.MAC_LOCALE_FIXED.read_text(encoding='utf-8'))['shapes']
        self.assertEqual(set(shapes), {shape for _, shape, _ in check.MAC_LOCALES})
        plain, warned = shapes['警告なし'], shapes['警告']
        self.assertGreater(len(check.WARNING_LINE.findall(warned['stderr'])), 1)
        self.assertEqual(dict(warned, stderr=re.sub(check.WARNING_LINE.pattern + r'\n', '', warned['stderr'])), plain)
        # 固定した型が今の旧版の結果と違えば不合格。
        with mock.patch.object(check, 'mac_locale_shapes', return_value=shapes):
            self.assertEqual(check.run_mac_locale_stage(None), (3, []))
        with mock.patch.object(check, 'mac_locale_shapes', return_value={**shapes, '警告': plain}):
            self.assertTrue(check.run_mac_locale_stage(None)[1])
        # Linux から作った「入っていない」の期待は、Mac の実機だけ末尾を足す。
        entry = {'stderr': 'bash: warning: setlocale: LC_ALL: cannot change locale (xx_YY.UTF-8)\nNOTE: a\n'}
        self.assertEqual(check.mac_warnings(entry)['stderr'], 'bash: warning: setlocale: LC_ALL: cannot change locale (xx_YY.UTF-8): '
                         'No such file or directory\nNOTE: a\n')

    def test_stale_mac_fixed_is_found(self):
        # 範囲 full の旧版の結果から作り直した Mac の固定期待が、固定したファイルと違えば不合格。群に 1 件も無くても不合格。
        entry = {'returncode': 2, 'stdout': '', 'stderr': 'ERROR [usage] x\n', 'records': {}, 'marks': []}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'mac_fixed.json'
            path.write_text(json.dumps({'cases': {'g/a': entry}, 'unperformed': {'g/b': '理由の文(十分に長い)'}}))
            with mock.patch.object(check, 'MAC_FIXED', path), \
                    mock.patch.object(check, 'MAC_OLD', {'g/a': entry, 'g/b': '理由の文(十分に長い)'}):
                self.assertEqual(check.check_mac_fixed({'g/a', 'g/b'}, {'g/a': 'g', 'g/b': 'g'}), [])
                self.assertTrue(check.check_mac_fixed({'g/a', 'g/b', 'h/c'}, {'g/a': 'g', 'g/b': 'g', 'h/c': 'h'}))
            changed = dict(entry, stderr='ERROR [usage] y\n')
            with mock.patch.object(check, 'MAC_FIXED', path), \
                    mock.patch.object(check, 'MAC_OLD', {'g/a': changed, 'g/b': '理由の文(十分に長い)'}):
                self.assertTrue(check.check_mac_fixed({'g/a', 'g/b'}, {'g/a': 'g', 'g/b': 'g'}))

    @unittest.skipUnless(os.environ.get('R4X1_TEST_FIXTURE') and sys.platform.startswith('linux'),
                         'R4X1_TEST_FIXTURE(implement_agent_contract の絶対パス)を渡した Linux だけで流す'
                         '(CI の Linux の implement-agent は build.py が渡す)')
    def test_mac_simulation_compares_rust_with_the_mac_fixed(self):
        # 旧版を流さない Mac の流れの模擬: 終了値 3(合格に数えない)・不一致 0 件・比べた件数が 0 件でない。
        env = dict(os.environ, R4X1_SIMULATE_MAC='1')
        done = subprocess.run([sys.executable, '-B', str(HERE / 'check_implement_agent.py'),
                               '--fixture', os.environ['R4X1_TEST_FIXTURE']],
                              stdin=subprocess.DEVNULL, capture_output=True, env=env, timeout=900)
        text = done.stdout.decode('utf-8', 'replace')
        self.assertEqual(done.returncode, 3, text[-3000:])
        lines = text.splitlines()
        self.assertRegex(lines[-2], r'^合格: [1-9][0-9]* 件\(未実施 [0-9]+ 件\)$')
        self.assertTrue(lines[-1].startswith(f'{check.PREFIX}: 模擬の合格'), lines[-1])
        self.assertNotIn(f'{check.PREFIX}: 不一致:', text)
        compared = re.search(r'Mac の固定期待と比べた件数: ([0-9]+) 件', text)
        self.assertTrue(compared and int(compared.group(1)) > 0, text[-3000:])

    def test_static_mac_reasons(self):
        self.assertTrue(check.static_mac_reason(case(fsize=3)))
        self.assertTrue(check.static_mac_reason(case(stderr='devfull')))
        self.assertTrue(check.static_mac_reason(case(stop=('grep', 'TERM'))))
        self.assertTrue(check.static_mac_reason(case(fsize_line=(1, 0))))
        self.assertIsNone(check.static_mac_reason(case(stop=('date', 'TERM'))))
        self.assertIsNone(check.static_mac_reason(case()))
        self.assertEqual(check.static_mac_reason(case(mac_reason='OS の動きの違い')), 'OS の動きの違い')
        # 地域設定の群は、入っていない LC_ALL の警告(errno の文が付かない形)だけを Mac でも比べる。
        self.assertTrue(check.static_mac_reason(case(group='地域設定', label='C[境界]', mac=False)))
        missing = case(group='地域設定', label='入っていない[境界]', mac=False, env={'LC_ALL': 'xx_YY.UTF-8'})
        self.assertIsNone(check.static_mac_reason(missing))
        check.BACK = check.Back(bash={}, libc={})
        self.addCleanup(setattr, check, 'BACK', None)
        warning = b': line 260: warning: setlocale: LC_ALL: cannot change locale (xx_YY.UTF-8)'
        self.assertIsNone(check.dynamic_mac_reason(missing, side(stderr=OLD_PATH + warning + b'\n')))
        self.assertTrue(check.dynamic_mac_reason(case(), side(stderr=OLD_PATH + warning + b'\n')))
        self.assertTrue(check.dynamic_mac_reason(
            missing, side(stderr=OLD_PATH + warning + b': No such file or directory\n')))
        self.assertTrue(check.dynamic_mac_reason(missing, side(stderr=b'mktemp: x\n')))

    def test_last_value_follows_old_parser(self):
        args = ['--runner', 'a', '--prompt-file', 'x', '--prompt-file', '-v', '--dry-run', '--cwd', '.']
        self.assertEqual(check.last_value(args, b'--prompt-file'), b'-v')
        self.assertIsNone(check.last_value(['--runner'], b'--runner'))
        self.assertIsNone(check.last_value(['bogus', '--runner', 'a'], b'--runner'))


if __name__ == '__main__':
    unittest.main()
