"""R4M の比較の群 K: 深い入れ子の profile が、旧版で読める最後の段と、読めない最初の段(`RecursionError`)。

- 42 の形の境目の段は、入口ごとに `edges.json` に固定した(旧版 3.10.11・PyYAML 6.0.3 の実測)。比較のたびに旧版も流し、
  固定した段で「成功」と「YAML を読めない」になることを確かめる。段がずれていたら不合格。
- `edges.json` の `other_reason` は、段の深さではない理由で止まる形と、その理由。外さずに、同じように比べる。
- 6 つの入口は、どれも `secret-profiles.py` を別のプロセスで動かすので、旧版の境目は入口に依らない。Rust は、`diff-snapshot.sh`
  だけが同じプロセスの中で読むので、入口ごとに全部の形を比べる。
- 読める深さは呼出しの深さで変わるので、どちらの版も、包みを通さずに素のまま起動する。
- `check` と `worktree` は profile を読まない(読むのは `exclude` だけ)。読めない profile があっても結果が変わらないことを確かめる。
"""
import hashlib
import json
import re
import subprocess
from pathlib import Path

import guard_harness as harness
import guard_repos

HERE = Path(__file__).resolve().parent
EDGES = HERE / 'edges.json'
PROFILE = '.claude/project-profile.yml'
GROUP = 'K'
LAST = '\nsecret_paths: [x]\n'
DEFAULTS = ['.env', '.env.*', '.dev.vars']


def dashes(tail, start='- '):
    return lambda n: 'a:\n ' + start * n + (tail(n) if callable(tail) else tail) + LAST


def flow(open_, inside, close):
    return lambda n: 'a: ' + open_ * n + inside + close * n + LAST


def lines(item, tail='', step=1):
    return lambda n: 'a:\n' + ''.join(' ' * (step * i + 1) + item + '\n' for i in range(n)) + (' ' * (n + 1) + tail if tail else '')


def indentless(tail):
    """最も深いキーと同じ字下げの列。"""
    return lambda n: lines('b:')(n) + ' ' * n + '- ' + (tail(n) if callable(tail) else tail) + LAST


def under(n, more=2):
    return ' ' * (2 * n + more)


# 形の名前 → 段数から profile の中身を作る関数。
SHAPES = {
    'dashes': dashes('x'), 'dashes_last': lambda n: 'secret_paths: [x]\na:\n ' + '- ' * n + 'x\n', 'dashes_q': dashes('"x"'), 'dashes_empty': dashes(''),
    'dashes_block': dashes(lambda n: '|\n' + under(n, 3) + 'x'), 'dashes_anchor': dashes('&a x'), 'dashes_tag': dashes('!!str x'), 'dashes_flow': dashes('[x]'),
    'dashcolon': dashes('b: x'), 'pc': dashes('x # c'), 'comment': dashes('#c'), 'qmark': dashes('x', '? '), 'plain_multi': dashes(lambda n: 'x\n' + under(n) + 'y'),
    'squote': dashes(lambda n: "'x\n" + under(n) + "y'"), 'keep': dashes(lambda n: '|+\n' + under(n, 3) + 'x\n'),
    'fold': dashes(lambda n: '>\n' + under(n, 3) + 'x\n' + under(n, 3) + 'y'),
    'ls': lambda n: 'a:\n ' + '- ' * n + 'x\u2028secret_paths: [x]\n', 'crlf': lambda n: 'a:\r\n ' + '- ' * n + 'x\r\nsecret_paths: [x]\r\n',
    'block': lambda n: lines('b:')(n) + LAST, 'blockv': lambda n: lines('b:', 'x')(n) + LAST, 'mapplain': lambda n: lines('b:', 'c: x')(n) + LAST,
    'dashalone': lambda n: lines('-')(n) + LAST[1:], 'dashalonex': lambda n: lines('-', 'x')(n) + LAST, 'dashmap': lambda n: lines('- b:', step=2)(n) + LAST,
    'list': flow('[', '', ']'), 'listx': flow('[', 'x', ']'), 'mixed': flow('[{a: ', '1', '}]'), 'map': flow('{a: ', '1', '}'), 'flowplain': flow('[', 'x\n y', ']'),
    'flowplaine': flow('[', 'x\n', ' ]'), 'flowbr': flow('[', '\n', ' ]'), 'mapflowbr': flow('{a: ', 'x\n', ' }'), 'mapcolbr': flow('{a:\n ', 'x', ' }'),
    'quotedbr': flow('[', '"x\n y"', ']'),
    # キーと同じ字下げの列。ほかの形と深さの偶奇が違い、数える深さが 1 多い誤りはこの形だけが見つける。
    'indentless': indentless('x'),
    # 引用符の文字列の中の空行。
    'dashes_blank': dashes(lambda n: '"x\n\n' + under(n) + 'y"'), 'indentless_blank': indentless(lambda n: "'x\n\n" + ' ' * (n + 2) + "y'"),
    # 列の中の `|` と、`%` を含むタグ。
    'indentless_block': indentless(lambda n: '|\n' + ' ' * (n + 3) + 'x'), 'indentless_escaped': indentless('!!s%74r x'), 'dashes_escaped': dashes('!!s%74r x'),
    # 後でキーになりうる項目が残っているときの確かめ。
    'dashes_pair': dashes('[a: b]'), 'indentless_flow': indentless('[x]'),
}
# 入口の名前 → (起動する物, profile を置く所)。`current` は作業ツリー、`ref` は commit の中。
ENTRIES = {'component-current': ('component', 'current'), 'component-ref': ('component', 'ref'), 'exclude-current': ('exclude', 'current'),
           'exclude-ref': ('exclude', 'ref'), 'snapshot-current': ('snapshot', 'current'), 'snapshot-ref': ('snapshot', 'ref')}
# 読めないときの、旧版の終了値と文。
UNREADABLE = {'component': (20, ' の profile YAML を読めない\n'), 'exclude': (1, '機密の指定(profile)を読めない\n'), 
              'snapshot': (20, ' の profile YAML を読めない\nERROR [internal] secret profile の和集合を作れない\n')}
NOT_READ = ('check', 'worktree')


class Room:
    """並びの 1 本分の作業場所。"""

    def __init__(self, folder, fixture):
        self.base, self.fixture = Path(folder), fixture
        self.repo, self.home, tools = self.base / 'repo', self.base / 'home', self.base / 'bin'
        for path in (self.base, self.home, tools):
            path.mkdir()
        # `diff-snapshot.sh` が PATH で探す `python3` を、比較器を動かした Python にそろえる。
        (tools / 'python3').write_text(f'#!/bin/sh\nexec "{harness.PY}" "$@"\n', encoding='utf-8')
        (tools / 'python3').chmod(0o755)
        self.env = {'PATH': f'{tools}:{harness.tool_path()}', 'HOME': str(self.home), 'LC_ALL': 'C.UTF-8', 'GIT_CONFIG_NOSYSTEM': '1',
                    'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@example.invalid', 'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@example.invalid',
                    'GIT_AUTHOR_DATE': '1767225600 +0000', 'GIT_COMMITTER_DATE': '1767225600 +0000'}
        self.git('init', '-q', '-b', 'task/x', '--template=', str(self.repo), cwd=self.base)
        data, marks = guard_repos.stream(guard_repos.triple())
        self.git('fast-import', '--quiet', f'--export-marks={self.base / "marks"}', data=data)
        numbers = dict(line.split() for line in (self.base / 'marks').read_text().splitlines())
        self.oids = {name: numbers[f':{index}'] for name, index in marks.items()}
        self.git('update-ref', 'refs/heads/task/x', self.oids['merged'])
        self.git('reset', '-q', '--hard')
        (self.repo / '.claude').mkdir()
        (self.repo / '.git/info').mkdir(exist_ok=True)
        (self.repo / '.git/info/exclude').write_text('.claude/\n', encoding='utf-8')

    def git(self, *args, data=None, cwd=None):
        return subprocess.run(['git', *args], cwd=cwd or self.repo, env=self.env, input=data, check=True, stdout=subprocess.PIPE).stdout.decode().strip()

    def commit(self, raw):
        """profile を足した、取り込み先の commit。"""
        blob = self.git('hash-object', '-w', '--stdin', data=raw)
        folder = self.git('mktree', data=f'100644 blob {blob}\tproject-profile.yml\n'.encode())
        tree = self.git('ls-tree', self.oids['theirs']) + f'\n040000 tree {folder}\t.claude\n'
        return self.git('commit-tree', '-p', self.oids['base'], '-m', 'x', self.git('mktree', data=tree.encode()))

    def place(self, where, raw):
        """profile を置く。戻り値は、読ませる commit。"""
        path = self.repo / PROFILE
        path.unlink(missing_ok=True)
        if where == 'current':
            path.write_bytes(raw)
            return self.oids['theirs']
        return self.commit(raw)

    def arguments(self, kind, base):
        """(旧版の起動の先頭, Rust の `argv[0]`, 引数)。"""
        python = [harness.PY, '-B']
        if kind == 'component':
            return [*python, str(harness.SECRET)], 'secret-profiles.py', ['--cwd', str(self.repo), '--ref', base]
        if kind == 'snapshot':
            return (['bash', str(harness.DIFF_SNAPSHOT)], 'diff-snapshot.sh',
                    ['--cwd', str(self.repo), '--base', 'HEAD', '--out', str(self.base / 'out.md'), '--exclude-glob', 'none', '--secret-profile-ref', base])
        guard, work = [*python, str(harness.LEGACY)], ['--dir', str(self.repo)]
        if kind == 'check':
            return guard, None, ['check', *work, '--sha', self.oids['merged'], '--reviewed-sha', self.oids['work'], '--base-sha', self.oids['theirs'], '--exclude-ere', harness.EXCLUDE]
        if kind == 'worktree':
            return guard, None, ['worktree', *work, '--branch', 'task/x', '--head', self.oids['merged'], '--exclude-ere', harness.EXCLUDE]
        raw = json.dumps({'reviewed_sha': self.oids['work'], 'base_sha': base, 'exclude_globs': DEFAULTS, 'exclude_ere': []}).encode()
        (self.base / 'previous.json').write_bytes(raw)
        return guard, None, ['exclude', *work, '--reviewed-sha', self.oids['work'], '--base-sha', base, '--previous', str(self.base / 'previous.json'),
                             '--expect-previous-sha256', hashlib.sha256(raw).hexdigest()]

    def run(self, new, kind, base):
        """(終了値, 標準出力, 標準エラー, 書いたファイル)。"""
        first, name, args = self.arguments(kind, base)
        out = self.base / 'out.md'
        out.unlink(missing_ok=True)
        argv, program = ([name or str(self.fixture), *args], str(self.fixture)) if new else ([*first, *args], None)
        done = subprocess.run(argv, executable=program, env=self.env, cwd=self.base, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
        made = re.sub(rb'\d{4}-\d\d-\d\d \d\d:\d\d:\d\d', b'<time>', out.read_bytes()) if out.exists() else None
        return done.returncode, done.stdout, done.stderr, made


def state(kind, result):
    """旧版の結果を「成功」か「YAML を読めない」に分ける。どちらでもなければ None。"""
    code, _, err, _ = result
    if code == 0 and not err:
        return 'ok'
    wanted, text = UNREADABLE[kind]
    return 'unreadable' if code == wanted and err.decode('utf-8', 'replace').endswith(text) else None


def cases():
    """(名前, 入口, profile の中身を作る形, 段, 旧版の期待)。"""
    table = json.loads(EDGES.read_text(encoding='utf-8'))
    if set(table['entries']) != set(ENTRIES) or any(list(own) != list(SHAPES) for own in table['entries'].values()) or set(table['other_reason']) - set(SHAPES):
        raise AssertionError('境目の一覧に、入口か形の過不足がある')
    out = [(f'{GROUP}-{entry}-{shape}-{label}', entry, shape, edge + more, wanted) for entry, own in table['entries'].items() for shape, edge in own.items()
           for label, more, wanted in (('at', 0, 'ok'), ('over', 1, 'unreadable'))]
    return out + [(f'{GROUP}-{command}-does-not-read', command, 'dashes', table['entries']['component-current']['dashes'] + 1, 'ok') for command in NOT_READ]


def run_case(case, room):
    """旧版と Rust を流して比べる。戻り値は不一致の文(無ければ None)。Rust が無ければ、旧版の段だけを確かめる。"""
    _, entry, shape, depth, wanted = case
    kind, where = ENTRIES.get(entry, (entry, 'current'))
    base = room.place(where, SHAPES[shape](depth).encode())
    old = room.run(False, kind, base)
    found = 'ok' if kind in NOT_READ and old[0] == 0 and not old[2] else state(kind, old) if kind in UNREADABLE else None
    if found != wanted:
        return f'旧版の結果が固定の期待と違う: {depth} 段で {found or "ほかの失敗"}・期待 {wanted}: {old!r:.400}'
    if room.fixture is None:
        return None
    new = room.run(True, kind, base)
    names = ('終了値', '標準出力', '標準エラー', '書いたファイル')
    return '; '.join(f'{name}: 旧 {a!r:.300} / Rust {b!r:.300}' for name, a, b in zip(names, old, new) if a != b) or None
