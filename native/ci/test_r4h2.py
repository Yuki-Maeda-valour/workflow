#!/usr/bin/env python3
"""check_r4h2.py 自身の検査。違いを見落とさないこと、件数・印・子の失敗を合格にしないことを確かめる。

`check_r4h2.py` が比較の前に同じプロセスで流す(単独では流さない。Rust の実行ファイルの指定を比較器から受け取るため)。
"""
import concurrent.futures
import copy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from support_native import RunResult, run_command  # noqa: E402

subject = None
MUTANTS_RUN = 0

# 旧版の写しの 1 か所を変えた物: (説明, 元の字面, 変えた字面)。元の字面は、旧版にちょうど 1 回だけ出る物にする。
MUTANTS = (
    # 判定の順・境目
    ('鍵の字面の大小文字', "'[-_]*'.join('allowedtools'), re.I)", "'[-_]*'.join('allowedtools'))"),
    ('鍵の字面の区切り', "'[-_]*'.join('allowedtools')", "'[-]*'.join('allowedtools')"),
    ('鍵の字面の前の文字', "re.compile(r'(?<![A-Za-z])' +", "re.compile(r'' +"),
    ('ホストの範囲 1 の U+FEFF', r"(re.compile(r'---[\s\ufeff]*\n(.*?)---', re.S),", r"(re.compile(r'---[\s]*\n(.*?)---', re.S),"),
    ('ホストの範囲 2 の閉じ', r"\r?\n---[ \t]*(?:\r?\n|$)', re.S))", r"\r?\n---[ \t]*(?:\r*\n|$)', re.S))"),
    ('記号の一覧', "INDICATORS = set('\"\\'{[?&*!<%@`|>-:,#')", "INDICATORS = set('\"\\'{[?&*!<%@`|>-:#')"),
    ('ホストの切り方の区切り', "if not inside and ch in ' ,':", "if not inside and ch in ',':"),
    ('切り方の深さの下限', 'depth = max(0, depth - 1)', 'depth = depth - 1'),
    ('値の制御文字', "or ord(ch) < 0x20 or ord(ch) == 0x7f for ch in text):\n        raise Unclear('値に", "or ord(ch) < 0x20 for ch in text):\n        raise Unclear('値に"),
    ('二重引用のエスケープ', "or '\"' in text[1:-1] or '\\\\' in text:", "or '\"' in text[1:-1]:"),
    ('一重引用の中の引用', "or \"'\" in text[1:-1]:", 'or False:'),
    ('値の注釈', "or ' #' in text or", 'or'),
    ('値の終わりのコロン', " or text.endswith(':'):", ':'),
    ('フロー列の波括弧', "or '{' in text or '}' in text:", "or '{' in text:"),
    ('フロー列の空の要素', 'if any(not i for i in items):', 'if any(not i for i in items[:-1]):'),
    ('先頭の空白の U+200B', r"ch in '\ufeff\u200b'", r"ch in '\ufeff'"),
    ('範囲の食い違い', 'for r in regions if r is not None}) > 1:', 'for r in regions if r is not None}) > 2:'),
    ('範囲を読めないとき', 'if ours is None and (KEY_GUARD.search(text) or any(suspicious(r) for r in regions)):', 'if ours is None and KEY_GUARD.search(text):'),
    ('照らし合わせの条件', '    if suspicious(ours):\n', '    if ours and KEY_GUARD.search(ours):\n'),
    # 照らし合わせの各検査
    ('大きさの上限', 'if len(region) > 65536 or', 'if len(region) >= 65536 or'),
    ('アンカーと別名', "('&' in region and '*' in region)", "('&' in region or '*' in region)"),
    ('読み直しのタブ', "lambda m: '  ' * len(m.group(0))", "lambda m: ' ' * len(m.group(0))"),
    ('読み直しの引用', 'm.group(2).replace("\'", "\'\'")', 'm.group(2)'),
    ('読み直しをしない', 'data = load(repair_like_host(region))', 'data = load(region)'),
    ('鍵の形の検査', "if len(keys) > 1 or (keys and keys[0] != GRANT_KEY):", 'if len(keys) > 1:'),
    ('文字列でない鍵', 'if not isinstance(k, str) or re.sub(', 'if isinstance(k, str) and re.sub('),
    ('空の値', '            if value is None:\n                rules = []', '            if value is None:\n                rules = None'),
    ('値の型', 'elif isinstance(value, list) and all(isinstance(v, str) for v in value):', 'elif isinstance(value, list) and all(isinstance(v, (str, int)) for v in value):\n                value = list(map(str, value))'),
    ('対応表でない', '    elif data is not None:\n', '    elif data is not None and False:\n'),
    ('食い違い', '    if rules != found and not (rules is None and found is None):', '    if rules != found and rules and found:'),
    # 行の形の読み方
    ('範囲の正規化', ".strip('\\n')\n\n\ndef frontmatter_region", "\n\n\ndef frontmatter_region"),
    ('空の frontmatter の後ろ', 'if end == start + 1:', 'if end == start + 1 and False:'),
    ('改行の読み方が分かれる文字', r"for ch in '\r\x85\u2028\u2029\t\x0b\x0c'):", r"for ch in '\r\x85\u2028\t\x0b\x0c'):"),
    ('注釈の行', "if any(line.lstrip(' ').startswith('#') for line in block):", "if any(line.startswith('#') for line in block):"),
    ('鍵の重複', '        if found is not None:\n            raise', '        if found:\n            raise'),
    ('ブロック列の字下げ', 'elif lead != indent:', 'elif len(lead) < len(indent):'),
    ('続きの行', "if block[i].strip() and not block[i].lstrip(' \\t').startswith('#'):", "if False:"),
    ('字面の数', '!= (1 if found is not None else 0):', '< (1 if found is not None else 0):'),
    # 理由の文
    ('理由の文 1', "raise Unclear('allowed-tools に似た鍵がある')", "raise Unclear('allowed-tools に似た行がある')"),
    ('理由の文 2', "raise Unclear('YAML として読んだ allowed-tools と食い違う')", "raise Unclear('YAML として読んだ allowed-tools が食い違う')"),
    ('理由の型', "raise Stop('host-settings の利用者 source が一意でない')", "raise Unclear('host-settings の利用者 source が一意でない')"),
    # 規則
    ('道具の一覧', "'MultiEdit'))\nMCP_TOOL", "))\nMCP_TOOL"),
    ('MCP の名前', "r'mcp__[A-Za-z0-9_-]+__[A-Za-z0-9_-]+'", "r'mcp__[A-Za-z0-9_-]+'"),
    ('シェルの語の文字', "r'[A-Za-z0-9_./:=@%+,~-]+'", "r'[A-Za-z0-9_./:=@%+,-]+'"),
    ('特別な先頭の語', "'env', 'exec',", "'exec',"),
    ('欄の名前', "'dangerouslyDisableSandbox',\n", "\n"),
    ('種類の一覧', "'enterprise-agent'))", "))"),
    ('直接の許可の括弧の数', "rule.count(')') != 1:\n            stop()", "False:\n            stop()"),
    ('直接の許可の欄', "in FILE_INPUT_FIELDS[head.group(1)]:", "in FILE_INPUT_FIELDS[head.group(1)][1:]:"),
    ('設定の null', "permissions = settings.get('permissions', {})", "permissions = settings.get('permissions') or {}"),
    ('source の並び', "key=lambda item: (item['kind'], item['source'])", "key=lambda item: item['source']"),
    ('source の重複', "or identity in seen:", "or False:"),
    ('要約の JSON', "digest = sha256(json.dumps(rules, ensure_ascii=True", "digest = sha256(json.dumps(rules, ensure_ascii=True, indent=0"),
    ('許可の並び', 'return binding, cli + user', 'return binding, user + cli'),
    ('単独の /', "if not spec or (spec.startswith('/') and not spec.startswith('//')):", "if not spec or spec.startswith('/'):"),
    ('頭の語の =', "or '=' in words[0] or", 'or'),
    ('頭の終わり', "for suffix in (':*', ' *'):", "for suffix in (' *',):"),
    ('語の境目', "text.startswith(prefix + ' ')", 'text.startswith(prefix)'),
    ('分類器', "CLASSIFIER_DROPPED_TOOLS = ('Monitor',)", 'CLASSIFIER_DROPPED_TOOLS = ()'),
    ('全体の規則', "if kind[0] in ('unknown', 'all'):", "if kind[0] == 'unknown':"),
    ('字面の一致', "return ('tool', kind[1]) in parsed or rule in raw", "return ('tool', kind[1]) in parsed"),
    ('規則の重複', 'if key in seen or rule in seen:', 'if rule in seen:'),
)


class Mutations(unittest.TestCase):
    """旧版の写しの 1 か所を変えると、どれも比較で見つかる。"""

    def test_every_mutation_of_the_legacy_copy_is_found(self):
        global MUTANTS_RUN
        self.assertGreaterEqual(len(MUTANTS), 30)
        source = subject.LEGACY.read_text(encoding='utf-8')
        rows = [row for row in subject.group_a() + subject.group_b_static()]
        native = subject.rust(rows)
        # 変えない写しは、同じ場面で合格する。
        subject.compare(rows, native=native)
        with tempfile.TemporaryDirectory(prefix='r4h2-') as folder:
            def found(item):
                index, (name, old, new) = item
                if source.count(old) != 1:
                    return f'{name}: 元の字面が {source.count(old)} 回出る'
                path = Path(folder) / f'{index}.py'
                path.write_text(source.replace(old, new), encoding='utf-8')
                try:
                    subject.compare(rows, source=path, native=native)
                except subject.Mismatch:
                    return None
                return f'{name}: 見つからない'
            # 1 つの写しの中は 1 本で流し、写しどうしを並べる(差し替える前の数を使う)。
            workers = subject.WORKERS
            with mock.patch.object(subject, 'WORKERS', 1), concurrent.futures.ThreadPoolExecutor(workers) as pool:
                missed = [text for text in pool.map(found, enumerate(MUTANTS)) if text]
        self.assertEqual(missed, [])
        MUTANTS_RUN = len(MUTANTS)


class Comparison(unittest.TestCase):
    ROWS = [
        {'id': 'x-same', 'op': 'frontmatter_grants', 'args': {'raw': b'---\nallowed-tools: Read\n---\n'.hex(), 'depth': 5}},
        {'id': 'x-d5', 'op': 'frontmatter_grants', 'args': {'raw': b'---\nallowed-tools: 1\n---\n'.hex(), 'depth': 5}},
        {'id': 'x-rule', 'op': 'known_tool', 'args': {'tool': [82]}},
    ]
    REASON = 'YAML として読むと allowed-tools の値が文字列か文字列の列でない'

    def replies(self):
        rules = [[82, 101, 97, 100]]
        stop = ['Unclear', self.REASON]
        on = [{'id': 'x-same', 'ok': rules}, {'id': 'x-d5', 'error': stop, 'line': 9}, {'id': 'x-rule', 'ok': False}]
        off = [{'id': 'x-same', 'ok': rules}, {'id': 'x-d5', 'ok': [[49]]}]
        native = [{'id': 'x-same#on', 'ok': rules}, {'id': 'x-same#off', 'ok': rules}, {'id': 'x-d5#on', 'error': stop}, {'id': 'x-d5#off', 'ok': [[49]]}, {'id': 'x-rule', 'ok': False}]
        return on, off, native

    def test_the_expected_replies_are_the_real_ones(self):
        on, d5, lines = subject.compare(self.ROWS)
        self.assertEqual(d5, [['x-d5', self.REASON]])
        self.assertEqual(len(lines), 1)
        self.assertEqual([subject.outcome(reply) for reply in on], [subject.outcome(reply) for reply in self.replies()[0]])

    def test_every_single_difference_is_rejected(self):
        self.assertEqual(subject.verify(self.ROWS, *self.replies()), ([['x-d5', self.REASON]], {9}))
        for side in range(3):
            for index in range(len(self.replies()[side])):
                for change in ({'ok': 'x'}, {'error': ['Unclear', 'x'], 'line': 1}, {'error': ['Stop', self.REASON], 'line': 1}):
                    replies = copy.deepcopy(self.replies())
                    replies[side][index] = {'id': replies[side][index]['id'], **change}
                    with self.subTest(side=side, index=index, change=change), self.assertRaises(subject.Mismatch):
                        subject.verify(self.ROWS, *replies)

    def test_the_reverse_difference_and_another_cause_are_rejected_even_when_rust_agrees(self):
        stop, other = ['Unclear', self.REASON], ['Unclear', 'allowed-tools に似た鍵がある']
        for on_reply, off_reply, message in (({'ok': [[49]]}, {'error': stop}, '逆向き'), ({'error': other}, {'ok': [[49]]}, '別の原因'), ({'ok': [[49]]}, {'ok': [[50]]}, '逆向き'),
                                             ({'error': stop}, {'error': other}, '逆向き')):
            on, off, native = self.replies()
            on[1] = {'id': 'x-d5', 'line': 9, **on_reply}
            off[1] = {'id': 'x-d5', 'line': 9, **off_reply}
            native[2], native[3] = {'id': 'x-d5#on', **on_reply}, {'id': 'x-d5#off', **off_reply}
            with self.subTest(message=message), self.assertRaisesRegex(subject.Mismatch, message):
                subject.verify(self.ROWS, on, off, native)

    def test_the_marks_must_match_exactly(self):
        found = [['a', 'r'], ['b', 'r']]
        subject.verify_d5(found, [['a', 'r'], ['b', 'r']], 'x')
        for marks in ([['a', 'r']], [['a', 'r'], ['b', 'r'], ['c', 'r']], [['a', 'r'], ['b', 's']], [], [['b', 'r'], ['a', 'r']]):
            with self.subTest(marks=marks), self.assertRaises(subject.Mismatch):
                subject.verify_d5(found, marks, 'x')
        self.assertNotEqual(subject.digest(found), subject.digest([['a', 'r'], ['b', 's']]))

    def test_the_mark_in_a_reason_is_rejected(self):
        on, off, native = self.replies()
        text = ['Unclear', f'{subject.MARK} を読めない']
        on[2], native[4] = {'id': 'x-rule', 'error': text, 'line': 1}, {'id': 'x-rule', 'error': text}
        with self.assertRaisesRegex(subject.Mismatch, '印が出た'):
            subject.verify(self.ROWS, on, off, native)

    def test_missing_rows_are_rejected(self):
        for side in range(3):
            replies = list(self.replies())
            replies[side] = replies[side][:-1]
            with self.subTest(side=side), self.assertRaises(RuntimeError):
                subject.verify(self.ROWS, *replies)
        with self.assertRaises(RuntimeError):
            subject.verify([], [], [], [])

    def test_ids_counts_and_child_failures(self):
        rows = [{'id': 'a'}, {'id': 'b'}]
        good = b'{"id":"a","ok":1}\n{"id":"b","error":["Stop","x"]}\n'
        self.assertEqual(len(subject.parse_replies(RunResult(0, good, b'', False), rows, 'x')), 2)
        for run in (RunResult(1, good, b'', False), RunResult(0, good, b'', True), RunResult(0, good, b'warning', False), RunResult(0, b'', b'', False), RunResult(0, good[:18], b'', False),
                    RunResult(0, b'{"id":"b","ok":1}\n{"id":"a","ok":1}\n', b'', False), RunResult(0, b'{"id":"a","ok":1}\n{"id":"a","ok":1}\n', b'', False), RunResult(0, good + b'{"id":"c","ok":1}\n', b'', False),
                    RunResult(0, b'{"id":"a","ok":1}\n{"id":"b"}\n', b'', False), RunResult(0, b'{"id":"a","ok":1}\n{"id":"b","ok":1,"error":["x","y"]}\n', b'', False)):
            with self.subTest(run=run), self.assertRaises(RuntimeError):
                subject.parse_replies(run, rows, 'x')
        with self.assertRaisesRegex(RuntimeError, '重複'):
            subject.run_side(['/bin/true'], [{'id': 'a'}, {'id': 'a'}], 'x')
        for name in 'ABCDE':
            for change in (-1, 1):
                counts = {**subject.EXPECTED_COUNTS, name: subject.EXPECTED_COUNTS[name] + change}
                with self.subTest(name=name, change=change), self.assertRaises(subject.Mismatch):
                    subject.check_counts(counts)
        subject.check_counts(dict(subject.EXPECTED_COUNTS))

    def test_the_deadline_stops_the_run(self):
        with mock.patch.object(subject, 'DEADLINE', 1.0), self.assertRaisesRegex(RuntimeError, '期限'):
            subject.remaining()


class Coverage(unittest.TestCase):
    def test_every_raise_is_listed_and_the_unreachable_list_is_exact(self):
        sites = subject.raise_sites(subject.LEGACY.read_text(encoding='utf-8'))
        self.assertGreater(len(sites), 45)
        lines = {first for first, _, name, text in sites if (name, text) not in subject.UNREACHABLE}
        self.assertEqual(subject.check_raises(lines, sites), len(sites) - len(subject.UNREACHABLE))
        for first, _, name, text in sites:
            changed = lines ^ {first}
            with self.subTest(name=name, text=text), self.assertRaises(subject.Mismatch):
                subject.check_raises(changed, sites)

    def test_result_kinds_and_depth_sides_have_lower_bounds(self):
        subject.check_kinds(dict(subject.MINIMUM_KINDS))
        for name, least in subject.MINIMUM_KINDS.items():
            with self.subTest(name=name), self.assertRaises(subject.Mismatch):
                subject.check_kinds({**subject.MINIMUM_KINDS, name: least - 1})
        with self.assertRaises(subject.Mismatch):
            subject.check_depth_sides([], [])

    def test_recorded_cases_cover_every_old_test(self):
        wanted = subject.direct_tests(subject.OLD_TESTS.read_text(encoding='utf-8'))
        self.assertGreater(len(wanted), 25)
        self.assertFalse(wanted & subject.EXCLUDED_TESTS)
        cases = subject.group_a()
        for name in sorted(wanted):
            with self.subTest(name=name), self.assertRaises(subject.Mismatch):
                subject.check_case_names([case for case in cases if not case['id'].startswith(f'A-{name}-')], wanted)

    def test_generated_groups_repeat_for_one_seed(self):
        for make in (subject.group_c, subject.group_d):
            self.assertEqual(make(1, 40), make(1, 40))
            self.assertNotEqual(make(1, 40), make(2, 40))
        with self.assertRaises(subject.Mismatch):
            subject.check_surrogates([])

    def test_the_seed_and_scale_arguments_do_not_reach_the_fixed_run(self):
        for extra in (['--scale', '2'], ['--seed', '1', '--write-d5'], ['--seed', '1', '--record'], ['--seed', '1', '--scale', '0']):
            with self.subTest(extra=extra), mock.patch('sys.stderr'), self.assertRaises(SystemExit):
                subject.main(['--fixture', str(subject.FIXTURE), *extra])


class Environment(unittest.TestCase):
    def test_requirements(self):
        good = {'version': (3, 10, 11), 'implementation': 'cpython', 'euid': 1000, 'yaml_version': '6.0.3'}
        subject.python_requirements(**good)
        for change in ({'version': (3, 10, 12)}, {'implementation': 'pypy'}, {'euid': 0}, {'yaml_version': '6.0.2'}, {'yaml_version': 'なし'}):
            with self.subTest(change=change), self.assertRaises(RuntimeError):
                subject.python_requirements(**{**good, **change})
        with self.assertRaises(RuntimeError):
            subject.legacy_requirements(Path(__file__))
        for path in ('r4h_contract', '/nonexistent', str(HERE)):
            with self.subTest(path=path), self.assertRaises(RuntimeError):
                subject.fixture_path(path)

    def test_the_two_legacy_sides_really_differ_in_pyyaml(self):
        for flags, mode in ((['-S'], 'on'), ([], 'off')):
            run = run_command([sys.executable, '-I', '-B', *flags, str(subject.DRIVER), str(subject.LEGACY), mode], cwd='/', input=b'')
            with self.subTest(mode=mode):
                self.assertNotEqual(run.returncode, 0)

    def test_the_part_entry_rejects_bad_requests(self):
        env = {'R4H_CONTRACT_PARTS': '1'}
        good = b'{"id":"a","op":"known_tool","args":{"tool":[82]}}\n'
        self.assertEqual(run_command([str(subject.FIXTURE)], cwd='/', env=env, input=good).returncode, 0)
        for argv, data in ((['same'], good), ([], good.replace(b'known_tool', b'known_tools')), ([], good.replace(b'"tool"', b'"rule"')), ([], good.replace(b'[82]', b'[82],"x":1')), ([], good.replace(b'82', b'1114112')),
                           ([], good.replace(b'82', b'"R"')), ([], b'x\n'), ([], b'{"id":"a"}\n'), ([], b'\n')):
            run = run_command([str(subject.FIXTURE), *argv], cwd='/', env=env, input=data)
            with self.subTest(argv=argv, data=data):
                self.assertEqual(run.returncode, 97)
                self.assertTrue(run.stderr.startswith('r4h_contract: '.encode()))
        # 変数が無いか、1 でないときは、今までの入口のまま。
        for env in ({}, {'R4H_CONTRACT_PARTS': '0'}, {'R4H_CONTRACT_PARTS': ''}):
            run = run_command([str(subject.FIXTURE)], cwd='/', env=env, input=good)
            with self.subTest(env=env):
                self.assertEqual((run.returncode, run.stdout), (2, b''))
                self.assertIn(b'usage: ', run.stderr)

    def test_the_comparison_only_entry_is_called_only_by_the_contract(self):
        users = {}
        for path in sorted((ROOT / 'native/crates').rglob('*.rs')):
            text = path.read_text(encoding='utf-8')
            for name in ('frontmatter_grants_for_comparison', 'CrossCheck::Skip'):
                if name in text:
                    users.setdefault(name, []).append((path.name, text.count(name)))
        # frontmatter.rs は、説明・定義と、省く側の判定と単体テストだけ。
        self.assertEqual([name for name, _ in users['frontmatter_grants_for_comparison']], ['r4h_contract.rs', 'frontmatter.rs'])
        self.assertEqual([name for name, _ in users['CrossCheck::Skip']], ['r4h_contract.rs'])
        self.assertEqual(dict(users['frontmatter_grants_for_comparison']), {'r4h_contract.rs': 1, 'frontmatter.rs': 2})
