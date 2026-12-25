"""R4D-2b(#541)の比較器 check_diagnostic_supervise.py の自己検査。違う結果・足りない件数・欠けた前提を合格にしない。

比較器が、比較の始めに `python3 -B test_diagnostic_supervise.py` で流す。旧版のテスト
scripts/test_diagnostic_runtime.py とは別の物で、旧版も Rust も起動しない。
"""
import copy
import json
import signal
import sys
import tempfile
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


def raw(state=None):
    """駆動役が書く結果。"""
    text = json.dumps(STATE if state is None else state)
    return {'ops': [{'ok': {'rc': 0, 'len': 9, 'sha': 'x', 'hex': text.encode().hex()}},
                    {'failure': ['time-limit', 20]}, {'os': 2}, {'nul': True}, None],
            'pids': [123], 'children': [0, -15], 'unreaped': False, 'output_started': True, 'used': {'stderr': 5},
            'temp': hexed(TEMP), 'temp_exists': True, 'sleeps': [0.05], 'clocks': [0.0, 1.0],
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
        extra = raw(dict(STATE, env=STATE['env'] + [hexed('__CF_USER_TEXT_ENCODING=0x1F5:0x0:0x0')]))
        for linux in (True, False):
            with mock.patch.object(checker, 'LINUX', linux), self.subTest(linux=linux):
                self.assertEqual(bool(checker.compare({}, result(extra), result())), linux)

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


if __name__ == '__main__':
    unittest.main()
