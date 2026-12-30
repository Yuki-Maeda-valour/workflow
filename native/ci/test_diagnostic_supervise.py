"""R4D-2b(#541)の比較器 check_diagnostic_supervise.py の自己検査。違う結果・足りない件数・欠けた前提を合格にしない。

比較器が、比較の始めに `python3 -B test_diagnostic_supervise.py` で流す。旧版のテスト
scripts/test_diagnostic_runtime.py とは別の物で、旧版も Rust も起動しない。
"""
import contextlib
import copy
import io
import json
import os
import signal
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.dont_write_bytecode = True
import check_diagnostic_supervise as checker  # noqa: E402


def hexed(text):
    return text.encode('latin-1').hex()


STATE = {'argv': [hexed('/p'), hexed('child')], 'env': [hexed('A=1'), hexed('B=2'), hexed('A=1')], 'cwd': hexed('/w'),
         'fds': [0, 1, 2], 'stdio': ['pipe:0:0', 'pipe:1:0', 'pipe:1:0'], 'handlers': ['default', 'ignore'],
         'mask': [10], 'same_group': True, 'same_session': True, 'umask': 18}
# 探り役の項目ごとの、1 か所だけの違い。
STATE_CHANGES = {'argv': [hexed('/p')], 'env': [hexed('A=1'), hexed('B=2')], 'cwd': hexed('/x'), 'fds': [0, 1, 2, 5],
                 'stdio': ['pipe:0:0', 'pipe:1:0', 'pipe:1:1'], 'handlers': ['default', 'default'], 'mask': [],
                 'same_group': False, 'same_session': False, 'umask': 0}
TEMP = '/t/diagnostic-abcd_123'
# 旧 Python が Mac で足す項目。
ADDED = '__CF_USER_TEXT_ENCODING=0x1F5:0x0:0x0'


def raw(state=None):
    """駆動役が書く結果。"""
    # 探り役と同じく、空白を入れない。
    text = json.dumps(STATE if state is None else state, separators=(',', ':'))
    return {'ops': [{'ok': {'rc': 0, 'len': 9, 'sha': 'x', 'hex': text.encode().hex()}},
                    {'failure': ['time-limit', 20]}, {'os': 2}, {'nul': True}, None],
            'pids': [123], 'children': [0, -15], 'unreaped': False, 'output_started': True,
            'used': {'stderr': 5, 'git_output': len(text)}, 'temp': hexed(TEMP), 'temp_exists': True, 'sleeps': [0.05], 'clocks': [0.0, 1.0],
            'signals': [['TERM', 1.0]], 'mask_commit': [True] * 3, 'mask_before': False, 'mask_after': [False] * 3,
            'dirs': [hexed('/t'), hexed(TEMP)]}


def result(source=None):
    value = checker.normalize(source or raw(), state=True)
    value.update({'exit': 0, 'stdout_len': 3, 'stdout_sha': 'a', 'stderr_len': 0, 'stderr_sha': 'b', 'received': True,
                  'flags': {'stdout': [1, 1], 'stderr': [1, 1]}, 'in_time': True, 'leftover': [],
                  'records': [checker.probe_state(json.dumps(STATE))],
                  'tree': {'.': {'kind': 'directory', 'mode': 0o755, 'sha256': None}}})
    return value


# 結果の欄ごとの、1 か所だけの違い。
CHANGES = {
    'ops': [None], 'children': [0, -9], 'unreaped': True, 'output_started': False, 'used': {'stderr': 6},
    'temp': '/t/other', 'temp_exists': False, 'sleeps': [0.04], 'clocks': [0.0], 'signals': [['KILL', 1.0]],
    'mask_commit': [True, True, False], 'mask_before': True, 'mask_after': [True, False, False], 'dirs': ['/t'],
    'exit': 1, 'stdout_len': 4, 'stdout_sha': 'c', 'stderr_len': 1, 'stderr_sha': 'c', 'received': False,
    'flags': {'stdout': [1, 1], 'stderr': [2049, 2049]}, 'tree': {}, 'in_time': False, 'leftover': ['子 1'], 'records': [],
}


class CompareTests(unittest.TestCase):
    def test_equal_results_match(self):
        self.assertEqual(checker.compare({}, result(), result()), [])

    def test_every_field_difference_is_a_mismatch(self):
        self.assertEqual(set(CHANGES), set(checker.FIELDS))
        for name, value in CHANGES.items():
            for side in (0, 1):
                pair = [result(), result()]
                self.assertNotEqual(pair[side][name], value, name)
                pair[side][name] = value
                with self.subTest(name=name, side=side):
                    self.assertTrue(checker.compare({}, *pair))

    def test_every_operation_result_difference_is_a_mismatch(self):
        for index, value in ((0, {'ok': {'rc': 0}}), (1, {'failure': ['interrupted', 20]}),
                             (1, {'failure': ['time-limit', 22]}), (2, {'os': 13}), (3, {'os': 2}), (4, {'ok': None})):
            other = result()
            other['ops'][index] = value
            with self.subTest(index=index, value=value):
                self.assertTrue(checker.compare({}, result(), other))
        for key, value in (('rc', 1), ('len', 8), ('sha', 'y'), ('hex', '00'), ('mode', 1), ('names', 1),
                           ('git', '/g'), ('grep', '/g')):
            old, new = result(), result()
            for item in (old, new):
                item['ops'][0] = {'ok': {'rc': 0, 'len': 9, 'sha': 'x', 'hex': 'ff', 'mode': 448, 'names': 0,
                                         'git': '/a', 'grep': '/b'}}
            new['ops'][0]['ok'][key] = value
            with self.subTest(key=key):
                self.assertTrue(checker.compare({}, old, new))

    def test_every_probe_item_difference_is_a_mismatch(self):
        self.assertEqual(set(STATE), set(checker.PROBE_FIELDS))
        self.assertEqual(set(STATE_CHANGES), set(checker.PROBE_FIELDS))
        for name, value in STATE_CHANGES.items():
            with self.subTest(name=name):
                self.assertTrue(checker.compare({}, result(), result(raw(dict(STATE, **{name: value})))))
                other = result()
                other['records'] = [checker.probe_state(json.dumps(dict(STATE, **{name: value})))]
                self.assertTrue(checker.compare({}, result(), other))
        # 両版で同じ項目が欠けても、合格にしない。
        for name in STATE:
            short = {key: value for key, value in STATE.items() if key != name}
            if name in ('env', 'cwd'):
                with self.assertRaises(KeyError): result(raw(short))
                continue
            old, new = result(), result()
            for value in (old, new): del value['records'][0][name]
            with self.subTest(missing_in_records=name):
                self.assertTrue(checker.compare({}, old, new))
            with self.subTest(missing=name):
                self.assertTrue(checker.compare({}, result(raw(short)), result(raw(short))))

    def test_environment_order_is_not_compared_but_duplicates_are(self):
        self.assertEqual(checker.compare({}, result(), result(raw(dict(STATE, env=STATE['env'][::-1])))), [])

    def test_only_the_mac_variable_is_removed_and_only_on_mac(self):
        extra = raw(dict(STATE, env=STATE['env'] + [hexed(ADDED)]))
        for linux in (True, False):
            with mock.patch.object(checker, 'LINUX', linux), self.subTest(linux=linux):
                self.assertEqual(bool(checker.compare({}, result(extra), result())), linux)

    def test_the_bytes_of_the_removed_items_are_subtracted_at_every_position(self):
        plain, added = STATE['env'], hexed(ADDED)
        for env, rest in (([added, *plain], plain), ([plain[0], added, *plain[1:]], plain), ([*plain, added], plain),
                          ([added], []), ([added, *plain, hexed(ADDED + '0')], plain), ([added, added], [])):
            old, new = raw(dict(STATE, env=env)), raw(dict(STATE, env=rest))
            with mock.patch.object(checker, 'LINUX', False), self.subTest(env=env):
                self.assertEqual(checker.compare({}, result(old), result(new)), [])
                # 外した項目の分のほかは、1 バイトの差でも、別の量の差でも不一致にする。
                for name, change in (('git_output', 1), ('git_output', -1), ('stderr', 1)):
                    other = copy.deepcopy(old)
                    other['used'][name] += change
                    self.assertEqual(len(checker.compare({}, result(other), result(new))), 1)
            with mock.patch.object(checker, 'LINUX', True):
                self.assertEqual(result(old)['used'], old['used'])

    def test_nothing_is_subtracted_without_the_mac_variable(self):
        for env in ([], STATE['env'], [hexed('__CF_USER_TEXT_ENCODING_X=1')], [hexed('X' + ADDED)]):
            source = raw(dict(STATE, env=env))
            with mock.patch.object(checker, 'LINUX', False), self.subTest(env=env):
                self.assertEqual(result(source)['used'], source['used'])
        # 探り役の状態として読まない出力からは引かない。
        source = raw(dict(STATE, env=[hexed(ADDED)]))
        with mock.patch.object(checker, 'LINUX', False):
            self.assertEqual(checker.normalize(source)['used'], source['used'])

    def test_missing_and_extra_fields_are_mismatches_even_on_both_sides(self):
        for name in checker.FIELDS:
            old, new = result(), result()
            del old[name], new[name]
            with self.subTest(name=name):
                self.assertTrue(checker.compare({}, old, new))
        old, new = result(), result()
        old['more'] = new['more'] = 1
        self.assertTrue(checker.compare({}, old, new))

    def test_types_are_compared(self):
        other = result()
        other['exit'] = False
        self.assertTrue(checker.compare({}, result(), other))

    def test_same_wrong_results_fail_the_fixed_expectations(self):
        for expect in ({'outcomes': ['ok']}, {'exit': 20}, {'children': [0, 0]}, {'state': {'fds': [0, 1]}},
                       {'records': []}, {'records': [{}, {}]}, {'records': [{'cwd': '/x'}]}):
            with self.subTest(expect=expect):
                self.assertTrue(checker.compare({'expect': expect}, result(), result()))
        good = {'outcomes': ['ok', 'time-limit', 'os:ENOENT', 'nul', None], 'exit': 0, 'state': {'fds': [0, 1, 2]},
                'records': [{'cwd': '/w'}]}
        self.assertEqual(checker.compare({'expect': good}, result(), result()), [])

    def test_changed_flags_late_ends_and_leftovers_fail_even_on_both_sides(self):
        for name, value in (('flags', {'stdout': [1, 2049]}), ('in_time', False), ('leftover', ['群 1'])):
            old, new = result(), result()
            old[name], new[name] = copy.deepcopy(value), copy.deepcopy(value)
            with self.subTest(name=name):
                self.assertTrue(checker.compare({}, old, new))

    def test_only_listed_alternatives_are_accepted(self):
        def with_reason(reason, used):
            value = result()
            value['ops'], value['used'] = [{'failure': [reason, 20]}], used
            return value
        first, second = with_reason('git_output-limit', {'git_output': 17}), with_reason('stderr-limit', {'stderr': 17})
        rule = {'either': [{'outcomes': ['git_output-limit'], 'used': {'git_output': 17}},
                           {'outcomes': ['stderr-limit'], 'used': {'stderr': 17}}]}
        for old in (first, second):
            for new in (first, second):
                self.assertEqual(checker.compare(rule, old, new), [])
        # 第 3 の理由・組み合わせの違う量は、片方でも両方でも不一致にする。
        for third in (with_reason('output-limit', {'git_output': 17}), with_reason('stderr-limit', {'git_output': 17})):
            for pair in ((first, third), (third, second), (third, third)):
                self.assertTrue(checker.compare(rule, *pair))
        # ほかの欄は、選べる条件でも同じことを求める。
        other = copy.deepcopy(second)
        other['children'] = [0]
        self.assertTrue(checker.compare(rule, first, other))


class ReceivedStateTests(unittest.TestCase):
    def test_the_state_written_to_a_sink_or_a_log_is_compared(self):
        with tempfile.TemporaryDirectory(prefix='r4d2b-self-') as folder:
            tools = checker.Tools(folder, sys.executable, checker.check_prerequisites())
            cases = {case.name: case for case in checker.build_cases(tools)}
            # どちらの駆動役の代わりにも、探り役を直接起動する(書く役と grep の役)。
            for code, name in ((0, 'stdout'), (22, 'stderr')):
                case = cases['emit/writer-state-environment-code-%d' % code]
                case.key = case.name.replace('/', '.')
                case.dir.mkdir(parents=True)
                value = checker.execute(case, [str(tools.probe), '-I', '-B', 'state', name], name)
                with self.subTest(name=name):
                    self.assertEqual((value['exit'], value[name + '_len'], len(value['records'])), (0, None, 1))
                    self.assertEqual(set(value['records'][0]), set(checker.PROBE_FIELDS))
            case = cases['runtime-tools/grep-invocation']
            case.dir.mkdir(parents=True)
            case.setup()
            for options, code in ((['-E', '-z'], 1), (['--version'], 0)):
                done = checker.subprocess.run([str(case.dir / 'tools/grep'), *options], stdout=checker.subprocess.PIPE,
                                              timeout=30)
                self.assertEqual((done.returncode, b'(GNU grep)' in done.stdout), (code, code == 0))
            lines = [checker.probe_state(line) for line in case.state_log.read_bytes().splitlines()]
            self.assertEqual([[bytes.fromhex(a).decode() for a in line['argv'][1:]] for line in lines],
                             [['-E', '-z'], ['--version']])


class MacTests(unittest.TestCase):
    """Mac の扱いを、LINUX を偽にして確かめる。"""

    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='r4d2b-self-')
        self.addCleanup(folder.cleanup)
        linux = mock.patch.object(checker, 'LINUX', False)
        linux.start()
        self.addCleanup(linux.stop)
        self.tools = checker.Tools(os.path.realpath(folder.name), sys.executable, checker.check_prerequisites())
        self.cases = {case.name: case for case in checker.build_cases(self.tools)}

    def side(self, case, source, act=lambda: None):
        """駆動役の代わりに act を行い、source を結果として書いて、run_side を流す。"""
        def execute(case, argv, side):
            act()
            checker.Path(argv[-1]).write_text(json.dumps(dict(source, pids=[])))
            return {'exit': 0, 'leftover': [], 'records': []}
        case.key = case.name.replace('/', '.')
        with mock.patch.object(checker, 'execute', execute):
            return checker.run_side(case, 'legacy')

    def test_the_removed_values_are_recorded_by_side(self):
        extra = dict(STATE, env=[hexed(ADDED), *STATE['env']])
        case = self.cases['spawn/locale-lang-c']
        self.side(case, dict(raw(extra), temp=None))
        self.assertEqual(case.added, {'legacy': ['0x1F5:0x0:0x0']})
        case = self.cases['runtime-tools/grep-invocation']
        self.side(case, dict(raw(), temp=None), lambda: case.state_log.write_text(json.dumps(extra) + '\n'))
        self.assertEqual(case.added, {'legacy': ['0x1F5:0x0:0x0']})
        case = self.cases['emit/writer-state-locale']
        case.key = case.name.replace('/', '.')
        case.dir.mkdir(parents=True)
        environment = self.tools.root / 'environment'
        environment.write_bytes(ADDED.encode() + b'\0')
        probe = str(self.tools.probe)
        checker.execute(case, [probe, 'launch', '--env', str(environment), '--', probe, '-I', '-B', 'state', 'stdout'],
                        'native')
        self.assertEqual(case.added, {'native': ['0x1F5:0x0:0x0']})

    def test_the_removed_values_are_printed_once_and_only_on_mac(self):
        def run_case(case):
            case.added['legacy'] += ['0x1F5:0x0:0x0', '0x0:0x1:0xE']
            return case, [], 0.0
        for linux in (False, True):
            cases = [checker.Case(self.tools, 'spawn', str(number)) for number in range(200)]
            out = io.StringIO()
            with mock.patch.multiple(checker, LINUX=linux, Tools=mock.Mock(), build_cases=lambda _: cases,
                                     run_case=run_case), contextlib.redirect_stdout(out):
                self.assertEqual(checker.run_all(sys.executable, 'spawn'), 0)
            lines = [line for line in out.getvalue().splitlines() if '__CF_USER_TEXT_ENCODING' in line]
            with self.subTest(linux=linux):
                self.assertEqual(lines, [] if linux else [
                    'R4D-2b で比較から外した __CF_USER_TEXT_ENCODING: '
                    '旧版 400 回(値 ["0x0:0x1:0xE", "0x1F5:0x0:0x0"])・Rust 0 回(値 なし)'])
        # build.py が数える要約の行とは、違う頭にする。
        self.assertFalse(checker.added_line([]).startswith('R4D-2b の比較: '))

    def test_the_unreadable_files_left_by_umask_0777_are_read_with_their_modes(self):
        case = self.cases['runtime-tmp/umask-0777']
        self.assertEqual(case.rule['expect'], {
            'outcomes': ['os:EACCES'], 'children': [], 'temp_exists': True,
            'temp': str(case.dir / 'one' / checker.TEMP_FIXED)})
        self.assertEqual([c.name for c in self.cases.values() if c.left_unreadable], [case.name])
        self.assertEqual(len(self.cases), sum(checker.MINIMUM.values()))
        temp, outside = case.dir / 'one/diagnostic-abcd_123', self.tools.root / 'outside'
        source = dict(raw(), temp=hexed(str(temp)), ops=[{'os': 13}])
        outside.write_text('x')
        outside.chmod(0o640)
        calls, chmod, link_modes = [], os.chmod, []

        def record(path, mode, **options):
            # Linux は symlink の権限を変えられないので、呼び出しだけを控える。
            if not options: return chmod(path, mode)
            calls.append((str(path), options))
            if not os.path.islink(path): chmod(path, mode)

        def leave(mode=0):
            temp.mkdir()
            (temp / 'probe').write_text('ok')
            (temp / 'probe').chmod(mode)
            (temp / 'link').symlink_to(outside)
            # Mac では umask で変わる。
            link_modes.append((temp / 'link').lstat().st_mode & 0o777)
            (temp / 'other').write_text('x')
            (temp / 'other').chmod(0o604)

        with mock.patch.object(checker.os, 'chmod', record):
            tree = self.side(case, source, leave)['tree']
            self.assertEqual(calls, [(str(temp / name), {'follow_symlinks': False}) for name in ('link', 'probe')])
            name = 'one/%s/' % checker.TEMP_FIXED
            self.assertEqual([tree[name + n]['mode'] for n in ('probe', 'link', 'other')], [0, link_modes[0], 0o604])
            self.assertEqual([tree[name + n]['kind'] for n in ('probe', 'link')], ['file', 'symlink'])
            self.assertNotEqual(tree, self.side(case, source, lambda: leave(0o200))['tree'])
            # 対象の外は変えず、後始末で全部消える。
            self.assertEqual((outside.stat().st_mode & 0o777, outside.read_text()), (0o640, 'x'))
            self.assertFalse(case.dir.exists())
            # 残っていない・種類が違う・場所が違うときは、読まずに失敗にする。
            del calls[:]
            for act in (temp.mkdir, lambda: [temp.mkdir(), (temp / 'link').write_text('x')],
                        lambda: temp.symlink_to(self.tools.root)):
                with self.assertRaises(checker.CheckError): self.side(case, source, act)
            with self.assertRaises(checker.CheckError):
                self.side(case, dict(source, temp=hexed(str(self.tools.root))))
            self.assertEqual(calls, [])

    def test_the_unreadable_files_are_removed_without_reopening(self):
        folder, outside = self.tools.root / 'left', self.tools.root / 'outside'
        (folder / 'in').mkdir(parents=True)
        outside.mkdir()
        outside.chmod(0o750)
        (folder / 'in/link').symlink_to(outside)
        (folder / 'in/probe').write_text('ok')
        (folder / 'in/probe').chmod(0)
        (folder / 'in').chmod(0)
        checker.remove_tree(folder)
        self.assertFalse(folder.exists())
        self.assertEqual(outside.stat().st_mode & 0o777, 0o750)


class NameTests(unittest.TestCase):
    def test_only_the_eight_letters_are_replaced(self):
        for text, same in (('/t/diagnostic-zzzzzzzz', True), ('/t/diagnostic-zzzzzzz', False),
                           ('/t/diagnostic-zzzzzzzzz', False), ('/t/diagnostic-Zzzzzzzz', False),
                           ('/u/diagnostic-zzzzzzzz', False)):
            other = raw()
            other['temp'] = hexed(text)
            with self.subTest(text=text):
                self.assertEqual(checker.compare({}, result(), result(other)) == [], same)


class RequirementTests(unittest.TestCase):
    def retried(self, plans, short_budget=True):
        """旧版と Rust の結果の並びを渡して 1 件を流す。戻り値は、違い・流した版の並び・標準エラー。"""
        case = checker.Case(mock.MagicMock(), 'deadline', 'x').expect('ok', 'time-limit', 'os:ENOENT', 'nul', None,
                                                                 children=[0, -15])
        case.short_budget, ran, plans = short_budget, [], {side: list(items) for side, items in plans.items()}

        def side(_case, name):
            ran.append(name)
            return plans[name].pop(0)
        with mock.patch.object(checker, 'run_side', side), contextlib.redirect_stderr(io.StringIO()) as shown:
            return checker.run_case(case)[1], ran, shown.getvalue()

    def test_a_budget_that_ends_before_the_child_starts_is_run_again_on_both_sides(self):
        good, late, both = result(), result(dict(raw(), children=[])), ['legacy', 'native']
        self.assertEqual(self.retried({'legacy': [good], 'native': [good]}), ([], both, ''))
        for name in both:
            with self.subTest(name):
                problems, ran, shown = self.retried({side: [late if side == name else good, good] for side in both})
                self.assertEqual((problems, ran), ([], both * 2))
                self.assertIn('流し直し deadline/x', shown)
                self.assertIn('(1/3 回目)', shown)
        problems, ran, _shown = self.retried({'legacy': [good] * 3, 'native': [late] * 3})
        self.assertEqual(ran, both * 3)
        self.assertTrue(problems)

    def test_any_other_difference_is_not_run_again(self):
        good, late, both = result(), result(dict(raw(), children=[])), ['legacy', 'native']
        wrong = result(dict(raw(), children=[], temp_exists=False))
        for name, plans, short in (('ほかの欄も違う', {'legacy': [good], 'native': [wrong]}, True),
                                   ('子の終わり方が違う', {'legacy': [good], 'native': [result(dict(raw(), children=[0, 0]))]}, True),
                                   ('短い予算の条件でない', {'legacy': [good], 'native': [late]}, False)):
            with self.subTest(name):
                problems, ran, shown = self.retried(plans, short)
                self.assertTrue(problems)
                self.assertEqual((ran, shown), (both, ''))

    def test_missing_prerequisites_fail(self):
        good = {'version': (3, 10), 'euid': 1000, 'compiler': '/usr/bin/cc'}
        self.assertEqual(checker.check_prerequisites(**good), '/usr/bin/cc')
        for name, value in (('version', (3, 11)), ('version', (3, 9)), ('euid', 0), ('compiler', '')):
            with self.subTest(name=name, value=value), self.assertRaises(checker.CheckError):
                checker.check_prerequisites(**dict(good, **{name: value}))
        with mock.patch.object(checker.shutil, 'which', return_value=None), self.assertRaises(checker.CheckError):
            checker.check_prerequisites(version=(3, 10), euid=1000)

    def test_counts_below_the_minimum_fail(self):
        self.assertEqual(set(checker.MINIMUM), set(checker.GROUPS))
        self.assertEqual(len(checker.GROUPS), 12)
        for linux in (True, False):
            counts = {group: checker.MINIMUM[group] + (checker.LINUX_ONLY.get(group, 0) if linux else 0)
                      for group in checker.GROUPS}
            self.assertEqual(checker.check_counts(counts, linux), [])
            for group in checker.GROUPS:
                with self.subTest(linux=linux, group=group):
                    self.assertTrue(checker.check_counts(dict(counts, **{group: counts[group] - 1}), linux))
                    self.assertTrue(checker.check_counts({k: v for k, v in counts.items() if k != group}, linux))
            self.assertTrue(checker.check_counts(dict(counts, other=1), linux))


class ProbeTests(unittest.TestCase):
    def test_launch_does_not_pass_on_the_callers_ignored_and_blocked_signals(self):
        # nohup などから流すと、比較器が SIGHUP の無視を受け継ぐ。条件の結果が、それで変わってはならない。
        def inherit():
            for number in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
                signal.signal(number, signal.SIG_IGN)
            signal.pthread_sigmask(signal.SIG_BLOCK, (signal.SIGHUP, signal.SIGUSR1))

        with tempfile.TemporaryDirectory(prefix='r4d2b-self-') as folder:
            probe = checker.Tools(folder, sys.executable, checker.check_prerequisites()).probe

            def state(*options):
                done = checker.subprocess.run([str(probe), 'launch', *options, '--', str(probe), 'child', 'state'],
                                              preexec_fn=inherit, stdout=checker.subprocess.PIPE, timeout=30, check=True)
                return json.loads(done.stdout)

            plain = state()
            self.assertNotIn('ignore', plain['handlers'])
            self.assertEqual(plain['mask'], [])
            # 条件が指定した分だけが残る。
            chosen = state('--ignore', str(int(signal.SIGHUP)), '--block', str(int(signal.SIGUSR1)))
            ignored = [index + 1 for index, kind in enumerate(chosen['handlers']) if kind == 'ignore']
            self.assertEqual((ignored, chosen['mask']), ([int(signal.SIGHUP)], [int(signal.SIGUSR1)]))


class ClosedReaderTests(unittest.TestCase):
    """条件 limits/both-over の子が、読み口を閉じられた後に書いても、TERM で終わること。"""

    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='r4d2b-self-')
        self.addCleanup(folder.cleanup)
        self.tools = checker.Tools(folder.name, sys.executable, checker.check_prerequisites())
        self.ready = self.tools.root / 'ready'

    def end(self, first, *later):
        """first を書かせて読み、両方の読み口を閉じてから、later を行わせる。(later の `ready` に届いたか, 終了値)。"""
        self.ready.unlink(missing_ok=True)
        probe, pipe = str(self.tools.probe), checker.subprocess.PIPE
        # 子は、標準入力の終わりを見るまで(drain)先へ進まない。だから、閉じるのが必ず先になる。
        child = checker.subprocess.Popen([probe, 'launch', '--', probe, 'child', first, '17', 'drain', *later],
                                         stdin=pipe, stdout=pipe, stderr=pipe)
        try:
            source = child.stdout if first.startswith('out') else child.stderr
            self.assertEqual(source.read(17), checker.pattern(17))
            child.stdout.close()
            child.stderr.close()
            child.stdin.close()
            deadline = time.monotonic() + 30
            while child.poll() is None and not self.ready.exists():
                self.assertLess(time.monotonic(), deadline, '子が終わらず、ready にも届かない')
                time.sleep(.01)
            if child.poll() is None and later[-1] == 'pause': child.terminate()
            return self.ready.exists(), child.wait(timeout=30)
        finally:
            for stream in (child.stdin, child.stdout, child.stderr): stream.close()
            if child.poll() is None: child.kill()
            child.wait(timeout=30)

    def test_only_the_new_actions_survive_a_closed_reader(self):
        after = ('ready', str(self.ready), 'pause')
        for first, second in (('out', 'err'), ('err', 'out')):
            with self.subTest(second=second):
                self.assertEqual(self.end(first, second, '17', *after), (False, -signal.SIGPIPE))
                self.assertEqual(self.end(first + '-until-closed', second + '-until-closed', '17', *after),
                                 (True, -signal.SIGTERM))

    def test_the_sigpipe_disposition_is_restored(self):
        self.assertEqual(self.end('out', 'err-until-closed', '17', 'ready', str(self.ready), 'err', '17'),
                         (True, -signal.SIGPIPE))

    def test_other_write_failures_still_fail(self):
        for name, number in (('out', '1'), ('err', '2')):
            done = checker.subprocess.run(
                [str(self.tools.probe), 'child', 'close', number, name + '-until-closed', '17', 'exit', '0'],
                stdout=checker.subprocess.DEVNULL, stderr=checker.subprocess.DEVNULL, timeout=30)
            with self.subTest(name=name):
                self.assertEqual(done.returncode, 99)

    def test_a_child_ended_by_sigpipe_is_still_a_mismatch(self):
        case = next(c for c in checker.build_cases(self.tools) if c.name == 'limits/both-over')
        actions = [bytes.fromhex(item).decode() for item in case.ops[0]['argv'][2:]]
        self.assertEqual(actions, ['out-until-closed', '17', 'err-until-closed', '17', 'pause'])

        def ended(reason, kind, code):
            value = result()
            value.update(ops=[{'failure': [reason, 20]}], used={kind: 17}, children=[code])
            return value
        for reason, kind in (('git_output-limit', 'git_output'), ('stderr-limit', 'stderr')):
            good, bad = (ended(reason, kind, -number) for number in (signal.SIGTERM, signal.SIGPIPE))
            with self.subTest(reason=reason):
                self.assertEqual(checker.compare(case.rule, good, good), [])
                for pair in ((good, bad), (bad, good), (bad, bad)):
                    self.assertTrue(checker.compare(case.rule, *pair))


if __name__ == '__main__':
    unittest.main()
