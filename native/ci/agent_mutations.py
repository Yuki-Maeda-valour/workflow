"""implement-agent と review-agent の変異の道具(implement_agent_mutations.py・review_agent_mutations.py)の共通の部品(#582)。

変異は、Rust のソースへわざと入れる不具合である。1 つずつ当てたコピーを組み、比較器がその群で不合格になることを確かめる。

- 作業ツリーは書き換えない。`Workspace` が作るコピーの中だけで当てて、当てるたびに元へ戻す。
- 検出に数えるのは、比較器が「結果の違いが在るケース」を 1 件以上出したときだけ。時間切れと比較器の例外だけの不一致は、
  混んだ機械でも起きるので数えない。
- `--shard <K>/<N>`(K は 0 から)は、変異の一覧を N 組に分けた K 番目だけを流す。全部の組を足すと、元の一覧とちょうど同じになる。
  コピーとビルドの置き場は起動ごとに別なので、組を並べて流せる。
- `--target` は、依存をビルド済みの置き場(CARGO_TARGET_DIR)を渡す。同時に流す組には、組ごとに別の置き場を渡す
  (使用中の置き場は拒否する)。渡さなければ、コピーの隣に作って最後に消す。
- `--shard` か `--only` を付けた回は、合格に数えない(最後の行は `部分実行(合格に数えない): …`。不合格が無ければ終了値 3)。

両側の実行物を 1 回ずつ組んで、両方の比較器で確かめる道具は、`Workspace`・`comparator`・`survived` を組み合わせて作る。
"""
import argparse
import contextlib
import dataclasses
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
OLD_SKILLS = 'plugins/dev-workflow/skills'   # 単体テストが、組むときに読む旧版の置き場
PARTIAL_EXIT = 3


@dataclasses.dataclass(frozen=True)
class Set:
    """変異の一覧の 1 組と、それを確かめる比較器。"""

    folder: Path
    checker: Path
    example: str          # 比較器に渡す検査専用の実行物の名前
    groups: tuple
    expected: int
    fields: frozenset     # 必ず在る欄
    prefix: str
    optional: frozenset = frozenset()
    required: tuple = ()  # 設計が「必ず入れる」とした変異の字面


def load(kind, folder=None):
    """一覧を読み、形・件数・群・必ず入れる変異を確かめる。"""
    items = []
    for path in sorted((folder or kind.folder).glob('*.json')):
        data = json.loads(path.read_text(encoding='utf-8'))
        wrong = (kind.fields - set(data)) | (set(data) - kind.fields - kind.optional)
        if wrong:
            raise SystemExit(f'{path.name}: 欄が決まりと違う: {sorted(wrong)}')
        if path.stem != data['name']:
            raise SystemExit(f'{path.name}: 名前がファイル名と違う')
        if data['group'] not in kind.groups:
            raise SystemExit(f'{path.name}: 群が比較器の群でない: {data["group"]}')
        if (data['old'] is None) != (data['new'] is None) or data['old'] is not None and data['old'] in ('', data['new']):
            raise SystemExit(f'{path.name}: old と new は、両方を書くか、両方を null にする(同じ字面にはしない)')
        items.append(data)
    if len(items) != kind.expected:
        raise SystemExit(f'変異の数が {kind.expected} でない: {len(items)}')
    required = sorted(item['required'] for item in items if item.get('required'))
    if required != sorted(kind.required):
        raise SystemExit(f'必ず入れる変異の一覧が違う: {sorted(set(required) ^ set(kind.required))}')
    missing = set(kind.groups) - {item['group'] for item in items}
    if missing:
        raise SystemExit(f'変異の無い群がある: {sorted(missing)}')
    return items


def unwritten(items):
    """当てる差分をまだ書いていない変異の名前。"""
    return [item['name'] for item in items if item['old'] is None]


# ---- 選び方 ----

def shard(text):
    """`<K>/<N>` を (K, N) にする。K は 0 から N-1。"""
    match = re.fullmatch(r'([0-9]+)/([0-9]+)', text)
    if not match or int(match.group(1)) >= int(match.group(2)):
        raise argparse.ArgumentTypeError(f'--shard は <K>/<N>(K は 0 から N-1)で指定する: {text}')
    return int(match.group(1)), int(match.group(2))


def named(item, word):
    """`--only` の 1 語に当たるか。`-` の無い語は記号(名前の最初の `-` の前)とちょうど同じ物、在る語は名前の頭。"""
    return item['name'].startswith(word) if '-' in word else item['name'].split('-')[0] == word


def select(items, only=None, part=None):
    """`--only` で選んでから、`--shard` の組に分ける。1 件も選べない語は誤り。"""
    if only is not None:
        words = only.split(',')
        for word in words:
            if not any(named(item, word) for item in items):
                raise SystemExit(f'--only に当たる変異が無い: {word}')
        items = [item for item in items if any(named(item, word) for word in words)]
    if part is not None:
        index, count = part
        items = items[index::count]
        if not items:
            raise SystemExit(f'--shard {index}/{count} の組に変異が無い')
    return items


# ---- 比較器 ----

@dataclasses.dataclass(frozen=True)
class Outcome:
    """比較器の 1 回の結果。"""

    count: int        # 比べた件数
    mismatches: int   # 不一致の件数
    real: int         # 不一致のうち、結果の違いが在るケースの件数
    tail: str         # 出力の末尾


def comparator(checker, fixture, group, case=None, repeat=None):
    """比較器をその群(と、名前に case を含むケース)だけで流す。"""
    done = subprocess.run([sys.executable, '-B', str(checker), '--fixture', str(fixture), f'--groups={group}',
                           *([f'--case={case}'] if case else []), *([f'--repeat={repeat}'] if repeat else [])],
                          capture_output=True, timeout=3600)
    text = done.stdout.decode(errors='replace') + done.stderr.decode(errors='replace')
    match = re.search(r'部分実行\(合格に数えない\): (\d+) 件・不一致 (\d+) 件', text)
    real = re.search(r'不一致のうち、結果の違いが在るケース: (\d+) 件', text)
    if not match or not real:
        raise AssertionError(f'比較器の結果の行が無い: {text[-1500:]}')
    return Outcome(int(match.group(1)), int(match.group(2)), int(real.group(1)), text[-1200:])


def survived(name, outcome):
    """検出したと数えられない理由(無ければ None)。"""
    if outcome.mismatches == 0:
        return f'{name}: 比較器が落ちない(生き残った)'
    return None if outcome.real else f'{name}: 不一致 {outcome.mismatches} 件に、結果の違いが無い(時間切れか比較器の例外だけ。検出に数えない)'


def before(kind, fixture, items):
    """変異の前の実行物で、狙う群の全部が合格することを確かめる。問題の一覧を返す。"""
    problems = []
    for group, case, repeat in sorted({(item['group'], item.get('case') or '', item.get('repeat') or 0) for item in items}):
        outcome = comparator(kind.checker, fixture, group, case, repeat)
        label = f'{group}/{case}' if case else group
        print(f'{kind.prefix}: 変異の前の {label}: {outcome.count} 件・不一致 {outcome.mismatches} 件', flush=True)
        if outcome.count == 0 or outcome.mismatches:
            problems.append(f'変異の前の比較器が {label} で合格しない(件数 {outcome.count}・不一致 {outcome.mismatches}): {outcome.tail}')
    return problems


# ---- コピーとビルド ----

def copy_native(base):
    """native と、単体テストが読む旧版だけを写し、コピーの中だけで git に足す(core の build.rs が、
    リポジトリの追跡の一覧を読むため)。ビルドは同じパスのコピーで続けて行う(差分だけを組み直す)。"""
    copy = base / 'copy'
    shutil.copytree(ROOT / 'native', copy / 'native', ignore=shutil.ignore_patterns('target', '__pycache__'))
    shutil.copytree(ROOT / OLD_SKILLS, copy / OLD_SKILLS, ignore=shutil.ignore_patterns('__pycache__'))
    env = {**os.environ, 'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_CONFIG_SYSTEM': '/dev/null'}
    for args in (['init', '-q'], ['add', '-A']):
        subprocess.run(['git', '-C', str(copy), *args], check=True, capture_output=True, env=env)
    return copy


def target_path(text):
    """`--target` の値。リポジトリの外の絶対パスだけを受け付ける。"""
    path = Path(text)
    if not path.is_absolute() or path.resolve() == ROOT or ROOT in path.resolve().parents:
        raise argparse.ArgumentTypeError(f'--target は、リポジトリの外の絶対パスで指定する: {text}')
    return path


class Workspace:
    """変異を当てるコピーと、ビルドの置き場。`with` を抜けるとコピーを消す(渡された置き場は消さない)。"""

    def __init__(self, work=None, target=None):
        self.work, self.given = work, target
        self.base = self.copy = self.target = self.lock = None

    def __enter__(self):
        self.base = Path(tempfile.mkdtemp(prefix='agent-mutation-', dir=self.work))
        try:
            self.target = self.given or self.base / 'target'
            self.target.mkdir(parents=True, exist_ok=True)
            # 同じ置き場を 2 つの回で使うと、相手の変異を組んだ実行物を比べてしまう。
            self.lock = open(self.target / 'agent-mutation.lock', 'w', encoding='utf-8')
            try:
                fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise SystemExit(f'ビルドの置き場をほかの回が使っている(組ごとに別の --target を渡す): {self.target}') from None
            self.copy = copy_native(self.base)
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_):
        if self.lock:
            self.lock.close()
        shutil.rmtree(self.base, ignore_errors=True)

    @contextlib.contextmanager
    def mutated(self, item):
        """コピーの中のファイルに変異を当て、抜けるときに元へ戻す。"""
        path = self.copy / item['file']
        original = path.read_text(encoding='utf-8')
        if original.count(item['old']) != 1:
            raise AssertionError('字面がちょうど 1 か所に無い(変異を直す)')
        path.write_text(original.replace(item['old'], item['new']), encoding='utf-8')
        try:
            yield
        finally:
            path.write_text(original, encoding='utf-8')

    def build(self, *examples):
        """検査専用の実行物を 1 回の cargo で組み、名前の順にパスを返す。"""
        done = subprocess.run(['cargo', '+1.99.1', 'build', '--locked', '--offline', '-p', 'dev-workflow-cli',
                               *(word for example in examples for word in ('--example', example))],
                              cwd=self.copy / 'native', env={**os.environ, 'CARGO_TARGET_DIR': str(self.target)}, capture_output=True)
        if done.returncode:
            raise AssertionError('変異のビルドが通らない: ' + done.stderr.decode(errors='replace')[-2000:])
        return [self.target / 'debug/examples' / example for example in examples]


# ---- 流し方 ----

def add_options(parser):
    """選び方と置き場の引数(両側で確かめる道具も使う)。"""
    parser.add_argument('--only', help='選んだ変異だけを流す(`,` で区切る。記号か、`-` を含む名前の頭。合格に数えない)')
    parser.add_argument('--shard', type=shard, metavar='K/N', help='一覧を N 組に分けた K 番目(0 から)だけを流す(合格に数えない)')
    parser.add_argument('--target', type=target_path, help='ビルド済みの置き場の絶対パス(同時に流す組には別の置き場を渡す)')


def check_host():
    if sys.version_info[:2] != (3, 10) or os.geteuid() == 0:
        raise SystemExit('Python 3.10 系・root 以外で流してください')


def fixture_path(text, example, option='--fixture'):
    path = Path(text or '')
    if not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK):
        raise SystemExit(f'{option} は今回ビルドした {example} の絶対パスで指定してください')
    return path


def finish(prefix, problems, chosen, total, partial, found='比較器が結果の違いを出した'):
    """最後の行を出し、終了値を返す。一部だけを流した回は、合格に数えない。`found` は、何をもって見つけたとするか。"""
    for problem in problems:
        print(f'{prefix}: 不合格: {problem}', file=sys.stderr)
    if problems:
        print(f'{prefix}: 不合格: {len(problems)} 件')
        return 1
    if partial:
        print(f'{prefix}: 部分実行(合格に数えない): {total} 件のうち {chosen} 件の変異の全部で、{found}')
        return PARTIAL_EXIT
    print(f'{prefix}: 合格: {chosen} 件の変異の全部で、{found}')
    return 0


def main(sets, work_env, argv=None):
    """1 つの側の変異の道具の本体。`sets` は `--set` の名前ごとの一覧、`work_env` はコピーを置くフォルダの環境変数の名前。"""
    parser = argparse.ArgumentParser()
    parser.add_argument('--fixture')
    parser.add_argument('--set', choices=tuple(sets), default='args')
    parser.add_argument('--list', action='store_true')
    add_options(parser)
    args = parser.parse_args(argv)
    kind = sets[args.set]
    prefix = kind.prefix
    listed = load(kind)
    items = select(listed, args.only, args.shard)
    if args.list:
        for item in items:
            print(f'{item["name"]}\t{item["group"]}\t{"差分なし" if item["old"] is None else "差分あり"}\t{item.get("function", "")}\t{item["about"]}')
        return 0
    empty = unwritten(items)
    if empty:
        print(f'{prefix}: 不合格: 未完成(当てる差分が無い): {len(empty)} 件 {empty}')
        return 1
    check_host()
    partial = args.only is not None or args.shard is not None
    problems = before(kind, fixture_path(args.fixture, kind.example), items)
    if problems:
        return finish(prefix, problems, len(items), len(listed), partial)
    with Workspace(os.environ.get(work_env), args.target) as space:
        for item in items:
            name = item['name']
            try:
                with space.mutated(item):
                    outcome = comparator(kind.checker, *space.build(kind.example), item['group'], item.get('case'), item.get('repeat'))
            except (AssertionError, subprocess.TimeoutExpired) as error:
                print(f'{prefix} {name}: 確かめられない: {error}'.replace('\n', '⏎')[:600], flush=True)
                problems.append(f'{name}: {error}')
                continue
            print(f'{prefix} {name}: {item["group"]} の {outcome.count} 件のうち不一致 {outcome.mismatches} 件'
                  f'・うち結果の違い {outcome.real} 件({item["about"]})', flush=True)
            problem = survived(name, outcome)
            if problem:
                problems.append(problem)
    return finish(prefix, problems, len(items), len(listed), partial)
