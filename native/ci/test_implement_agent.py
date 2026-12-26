#!/usr/bin/env python3
"""R4X-1・R4X-2 の比較器(check_implement_agent.py)の自己検査。旧版も Rust も起動せず、比べ方の誤りで比較器が不合格に
なることを確かめる(置き換えの規則・切り方・0 件・ケースの欠け・bash の行の戻し方〈行番号の 2 つの形〉・止め所の
ずれ・包みと BASH_ENV の関数の有無による旧版の結果の変化・ジョブの知らせの行・core_pattern がファイル名の場合・
保護領域の名前と日時の伏せ方・境界の木と、境界の前の stderr・読めないフォルダの中の木・比較の根の置き場)。

    python3 -B -m unittest discover -s native/ci -p 'test_implement_agent.py'
"""
import dataclasses
import importlib.util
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

    def test_stop_point_mismatch_is_found(self):
        c = case(stop=('grep', 'TERM'))
        self.assertTrue(self.compare(c, side(-15, marks=['stop-grep']), side(-15, marks=['stop-dirname'])))
        self.assertTrue(self.compare(c, side(-15, marks=[]), side(-15, marks=[])))
        self.assertEqual(self.compare(c, side(-15, marks=['stop-grep']), side(-15, marks=['stop-grep'])), [])

    def boundary(self, legacy, stderr=b'', extra=None, final=None, code=None):
        """境界に届いた側。旧版の木には空の help.txt があり、Rust は合図の後に保護領域を消す。"""
        name = 'home/implement-' + ('Ab12Cd' if legacy else 'Zz98Yx')
        tree = {'work': ('directory', 0o755, None), name: ('directory', 0o700, None)}
        if legacy:
            tree[f'{name}/help.txt'] = ('file', 0o600, b'')
        tree.update(extra or {})
        value = side(code if code is not None else (-signal.SIGKILL if legacy else 99),
                     stderr=stderr + (b'' if legacy else check.BOUNDARY_LINE), tree=tree)
        value.at_boundary = True
        if not legacy:
            value.final = final if final is not None else {k: v for k, v in tree.items() if '/implement-' not in k}
        return value

    def test_boundary_rules(self):
        note = 'NOTE: ログ: x\n'.encode()
        self.assertEqual(self.compare(case(), self.boundary(True, note), self.boundary(False, note)), [])
        # 境界の前の stderr が 1 行でも違う・欠ける。
        self.assertTrue(self.compare(case(), self.boundary(True, note), self.boundary(False)))
        self.assertTrue(self.compare(case(), self.boundary(True, note), self.boundary(False, note.replace(b'x', b'y'))))
        # 境界の行が違う・終了値が 99 でない・片方だけが境界に届いた。
        changed = self.boundary(False, note)
        changed.stderr = changed.stderr.replace(b'R4X-3', b'R4X-4')
        self.assertTrue(self.compare(case(), self.boundary(True, note), changed))
        self.assertTrue(self.compare(case(), self.boundary(True, note), self.boundary(False, note, code=0)))
        self.assertTrue(self.compare(case(), side(2), self.boundary(False)), 'Rust だけが境界に届いた')
        self.assertTrue(self.compare(case(), self.boundary(True), side(2)), '旧版だけが境界に届いた')
        self.assertTrue(self.compare(case(), side(99), side(99)), '境界に届かずに 99 で終わった')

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
        # 合図の後に、保護領域が残る・ほかの物が消える。
        good = self.boundary(False)
        self.assertTrue(self.compare(case(), self.boundary(True), self.boundary(False, final=dict(good.tree))))
        self.assertTrue(self.compare(case(), self.boundary(True), self.boundary(False, final={})))

    def test_nothing_but_the_state_folder_changes_after_the_boundary(self):
        extra = {'work/log.md': ('file', 0o644, b'log\n'), 'work/l': ('symlink', 0o777, b'a')}
        final = {'work': ('directory', 0o755, None), **extra}

        def run(final, extra=extra):
            return self.compare(case(), self.boundary(True, extra=extra), self.boundary(False, extra=extra, final=final))
        self.assertEqual(run(final), [])
        self.assertTrue(run({**final, 'work/log.md': ('file', 0o644, b'log\nmore\n')}), 'ログへ 1 行足した')
        self.assertTrue(run({**final, 'work/l': ('symlink', 0o777, b'b')}), 'リンク先が変わった')
        self.assertTrue(run({**final, 'work/new': ('file', 0o644, b'')}), 'ファイルが 1 つ増えた')
        self.assertTrue(run({k: v for k, v in final.items() if k != 'work/l'}), '1 つ減った')
        # 境界の時点で読めなかった物は、種類と mode だけを比べる。
        sealed = {'work/s': ('directory', 0o333, 'unreadable'), 'work/f': ('file', 0o200, 'unreadable')}
        opened = {'work': ('directory', 0o755, None), 'work/s': ('directory', 0o333, None),
                  'work/s/in.md': ('file', 0o644, b'x'), 'work/f': ('file', 0o200, b'y')}
        self.assertEqual(run(opened, sealed), [])
        self.assertTrue(run({**opened, 'work/s': ('directory', 0o755, None)}, sealed), 'mode が変わった')
        self.assertTrue(run({**opened, 'work/s2': ('file', 0o644, b'')}, sealed), '読めないフォルダの外に増えた')
        self.assertTrue(run({k: v for k, v in opened.items() if k != 'work/f'}, sealed), '読めない物が消えた')

    def test_split_boundary_keeps_earlier_lines(self):
        want = b'ERROR [r4x-2-boundary] abc\n'
        self.assertEqual(check.split_boundary(b'x\nERROR [r4', want), (b'x\n', b'ERROR [r4'))
        self.assertEqual(check.split_boundary(b'xERROR [r4', want), (b'xERROR [r4', b''))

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
    """足りない地域設定での認めた差(管理担当の決定 2026-12-26)が、決まった行と件より広がらないこと。"""

    setUp, compare = CompareTest.setUp, CompareTest.compare

    def named(self, name):
        group, _, label = name.partition('/')
        return case(group=group, label=label)

    def same(self, name, old, rust):
        return self.compare(self.named(name), side(6, stderr=old), side(6, stderr=rust))

    def test_only_the_warning_lines_are_left_out(self):
        rest = b'NOTE: a\nERROR [log] x\n'
        for name, value in list(check.warned_cases().items())[:3] + [(check.PAIR_WARNED + 'rmの失敗]', 'zh_CN.foo')]:
            word = value.encode()
            first = b'bash: warning: setlocale: LC_ALL: cannot change locale (' + word + b')\n'
            later = OLD_PATH + b': line 354: warning: setlocale: LC_ALL: cannot change locale (' + word + b')\n'
            old = first + b'NOTE: a\n' + later + b'ERROR [log] x\n'
            self.assertEqual(self.same(name, old, rest), [], name)
            # ほかの行・ほかの名前・ほかの変数・ほかの字面の警告は、そのまま比べる。
            for wrong in (old + b'x\n', old.replace(b'NOTE: a', b'NOTE: b'), old + first.replace(word, b'zh_CN.other'),
                          old + later.replace(b'LC_ALL', b'LC_CTYPE'), old + first[:-1] + b' x\n'):
                self.assertTrue(self.same(name, wrong, rest), wrong)
            # Rust にも警告が在る・旧版に警告が無い・先頭でないときは、認めた形でない。
            for left, right in ((old, first + rest), (rest, rest), (b'NOTE: a\n' + later + b'ERROR [log] x\n', rest)):
                self.assertTrue(any('認めた差の形でない' in found for found in self.same(name, left, right)), left)
            # 終了値・標準出力・木は、今までどおり比べる。
            c = self.named(name)
            self.assertTrue(self.compare(c, side(6, stderr=old), side(5, stderr=rest)))
            self.assertTrue(self.compare(c, side(6, stderr=old), side(6, stdout=b'x', stderr=rest)))
            self.assertTrue(self.compare(c, side(6, stderr=old), side(6, stderr=rest, tree={'work': ('directory', 0o700, None)})))
        # 一覧の外の件では、警告の行を外さない。
        first = b'bash: warning: setlocale: LC_ALL: cannot change locale (zh_CN.foo)\n'
        for name in ('地域設定/x', '引数/フォルダ[LC_ALL=zh_CN.foo]', '地域設定/置き場2つ LC_TIME=zh_CN.foo[mktempの失敗]'):
            self.assertTrue(self.same(name, first + rest, rest), name)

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
        for name in ('地域設定/置き場2つ LC_TIME=zh_CN.CP936[rmの失敗]', '地域設定/置き場2つ LC_TIME=zh_CN[rmの失敗]', '地域設定/x', check.PAIR_WARNED + 'rmの失敗]'):
            self.assertTrue(self.same(name, english[1], japanese[1]), name)

    def test_only_one_cd_line_changes_its_quotes(self):
        first = b'bash: warning: setlocale: LC_ALL: cannot change locale (zh_CN.foo)\n'
        old, new = check.QUOTED_NAME
        name = check.PAIR_QUOTED
        self.assertEqual(self.same(name, first + old, new), [])
        for left, right in ((first + new, new), (first + old * 2, new * 2), (first + old.replace(b'868', b'867'), new), (first + old, new + b'x\n')):
            self.assertTrue(self.same(name, left, right), left)
        self.assertTrue(self.same(check.PAIR_WARNED + 'rmの失敗]', first + old, new))

    def test_the_names_and_numbers_are_fixed(self):
        names = [c.name for c in check.all_cases('full')]
        check.check_admitted(names)
        for gone in (next(iter(check.warned_cases())), check.PAIR_ENGLISH[0], check.PAIR_QUOTED, check.PAIR_WARNED + 'rmの失敗]'):
            with self.subTest(gone), self.assertRaises(AssertionError):
                check.check_admitted([name for name in names if name != gone])
        with self.assertRaises(AssertionError):
            check.check_admitted([*names, check.PAIR_WARNED + '足した件]'])
        for key, value in (('WARNED_NAMES', (*check.WARNED_NAMES, 'zh_CN.bar')), ('PAIR_ENGLISH', check.PAIR_ENGLISH[1:])):
            with self.subTest(key), mock.patch.object(check, key, value), self.assertRaises(AssertionError):
                check.check_admitted(names)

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


class MaskTest(unittest.TestCase):
    """保護領域の名前とログの実行日時の伏せ方(形・範囲・1 つに揃うこと)と、木の取り方。"""

    def setUp(self):
        check.BACK = check.Back(bash={}, libc={})
        self.addCleanup(setattr, check, 'BACK', None)
        # 実体のパスで持つ。Mac の `/var` は `/private/var` へのリンクなので、そのままだと実体の長さを照らすテストがずれる。
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(lambda: check.remove_root(self.root))

    def problems(self, c, value):
        return check.mask_side(c, self.root, value).problems

    def log(self, date, tail=b'\nx\n'):
        value = side(tree={'work/l.md': ('file', 0o644, check.LOG_LEAD + '\n- 実行日時: '.encode() + date + tail)})
        now = int(time.time())
        value.span, value.zone = (now, now + 1), (b'UTC0', None)
        return value

    def now(self):
        return time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime()).encode()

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
        with mock.patch.object(check, 'GROUPS', check.GROUPS[:-1]):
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
            blank = check.Side(0, b'', b'', {}, {}, [], 1, False, {}, False, masked=check.Masked(b'', b'', {}, {}, None, [], []))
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
        # bash 4.0 以上が無い Mac の流れの模擬: 終了値 3(合格に数えない)・不一致 0 件・比べた件数が 0 件でない。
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
