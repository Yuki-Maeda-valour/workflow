#!/usr/bin/env python3
"""R4X-4専用比較。旧版 review-agent.sh の 1〜927 行を変えず、同じ配置・同じ argv・同じ環境・同じ PATH・同じ stdin・同じ umask で、
検査専用入口 review_agent_contract と比べる。

- 土台は check_implement_agent.py(変えない)。この比較器だけの写しとして読み込み、木の読み取り・記録の読み取り・日時の
  伏せ方・bash の文の戻し方・プロセスの止め方・道具の版の確かめ・起動の包み(launcher.c)・Case と layout を使う。
- 起動・比べ方・Mac の固定期待は、この区間に合わせて書いた。観測用の包みは review_agent_fixtures/observer.c。
- 比べるもの: 終了値・stdout・stderr・作業フォルダの全エントリ(種類・mode・中身・リンク先)・組み立てたプロンプトの本文
  (853 行へ届いた全部のケースで全バイト)・止め所で止めた時の木・道具の起動の記録。
- 組み立てた本文: 旧版は 853 行の `wc -c` の標準入力を観測用の包みが写す。Rust は `--r4x4-prompt-out <ファイル>` へ書く。
- 旧版の道具の起動は、決まった地点と argv であることを確かめる。Rust が起動するのは、道具の文字コードが UTF-8 でも ASCII でも
  ない地域設定の dirname・basename と、文を出すときの cat(817 行)だけ。そのときは argv・環境・fd・信号・cwd を比べる。
- 境界(`--dry-run` でない起動): 旧版は PATH の観測用のランナーが最初に起動されたときに止まる。比較器がその時点の木を取り、
  SIGKILL で止める。Rust は止め所 boundary で止め、木を取ってから合図を出す。旧版だけにある一時フォルダは、ちょうど 1 つで
  中身が空であることを確かめて外す。
- 伏せるのは、ログの実行日時だけ(形と、始めと終わりの間にあることを、本物の date で確かめる)。
- 最後の行は `合格: <N> 件(未実施 <M> 件)` か `不合格: …`。`--old-only` は、Rust を使わずに旧版を 2 回流して比べる
  (合格に数えない。終了値 3)。
"""
import argparse
import base64
import codecs
import concurrent.futures
import dataclasses
import functools
import importlib.util
import itertools
import json
import os
from pathlib import Path
import platform
import random
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import zlib

HERE = Path(__file__).resolve().parent


def load_base():
    """check_implement_agent.py を、この比較器だけの写しとして読み込む(値を替えても、元の比較器の動きは変わらない)。"""
    spec = importlib.util.spec_from_file_location('review_agent_base', HERE / 'check_implement_agent.py')
    module = importlib.util.module_from_spec(spec)
    sys.modules['review_agent_base'] = module
    spec.loader.exec_module(module)
    return module


def load_bash_text():
    """Mac の比べる相手の bash(libintl とつながった物)の確かめを、check_bash_text.py と同じ決まりで使う。"""
    spec = importlib.util.spec_from_file_location('review_agent_bash_text', HERE / 'check_bash_text.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


base = load_base()
bash_text = load_bash_text()
Mismatch = base.Mismatch
support_proc = base.support_proc
b = base.b
sha256_bytes = base.sha256_bytes

ROOT = base.ROOT
FIXTURES = HERE / 'review_agent_fixtures'
OLD = base.SCRIPTS / 'review-agent.sh'
IMPLEMENT_OLD = base.SCRIPTS / 'implement-agent.sh'
OLD_SHA256 = '7cabe7d351626aac02d66152d28edf6958fd4804d2d94c7a7646554c2ce143a8'
SOURCES = ROOT / 'native/crates/cli/src/commands/review_agent'
FIXED_NAME = b'review-agent.sh'
ENTRY = 'review_agent_contract'
BOUNDARY = 99
BOUNDARY_LINE = 'ERROR [r4x-4-boundary] ランナーの起動から後は R4X-5 で移す\n'.encode()
CODESET_CODE = 20
PREFIX = 'R4X-4'
SIMULATE_MAC = os.environ.get('R4X4_SIMULATE_MAC') == '1'
SIMULATION_EXIT = 3
TIMEOUT = base.TIMEOUT
SIGNALS = base.SIGNALS
LINUX = base.LINUX
MAC_NAMES = sys.platform == 'darwin'   # 地域設定の名前は、模擬ではなく本物の OS で決める
BASH = None
FIXTURE = None
TOOLS = None
OLD_ONLY = False

MAC_UNPERFORMED = FIXTURES / 'mac_unperformed.json'
MAC_FIXED = FIXTURES / 'mac_fixed.json'
MAC_MEASURED = FIXTURES / 'mac_measured.json'
# Mac だけで認めた差と、件数を固定した件の名前。273 行で落ちる件の Rust の期待は、基準の容器の旧版から作る(--write-mac-unbound)。
MAC_ADMITTED = json.loads((FIXTURES / 'mac_admitted.json').read_text(encoding='utf-8'))
MAC_UNBOUND = FIXTURES / 'mac_unbound.json'
MAC_ADMITTED_COUNTS = {'unbound 273': 20, 'unbound 713': 6, 'translated': 33, 'descriptor': 13, 'euc_early': 37, 'euc_runs': 7, 'euc_usage': 2,
                       'unsupported': 1, 'euc_stops': 785}
CLOSED_FDS = FIXTURES / 'closed_fds.json'
CASE_LISTS = FIXTURES / 'case_lists.json'
# 「逆斜線 + 途中で切れた字 + 逆斜線」の件: Rust の期待と、旧版を測った記録(記録は比較に使わない)。
BACKSLASH_EXPECTED = FIXTURES / 'backslash_expected.json'
BACKSLASH_MEASURED = FIXTURES / 'backslash_measured.json'
NAMES = json.loads((FIXTURES / 'names.json').read_text(encoding='utf-8'))

# 旧版がこの区間と境界で使う道具。observer.c で包む(timeout と python3 は Mac に無いことがある)。
TOOL_NAMES = ('cat', 'cut', 'dirname', 'basename', 'mkdir', 'date', 'wc', 'tr', 'sed', 'mktemp', 'rm', 'timeout', 'python3')
OPTIONAL_TOOLS = ('timeout', 'python3')
RUST_NEVER = tuple(name for name in TOOL_NAMES if name not in ('cat', 'dirname', 'basename')) + ('runner',)
# 旧版の側の止め方が PATH の包みでない地点(BASH_ENV の関数で止める)と、その関数の名前と呼び出し元の行。
FUNCTION_POINTS = {'pin-cd-before': ('cd', (688, 710)), 'pin-pwd-before': ('pwd', (689, 712)),
                   'open-before': ('set', (657,))}
# 止め所の地点と、旧版の行・その行にある字面(自己検査が旧版の行と照らす。cat と cat-before・cut は Rust の入口が読み替える)。
POINT_LINES = {
    'dirname': ((373, 'dirname "$LOG_FILE"'),), 'basename': ((374, 'basename "$LOG_FILE"'),),
    'pin-mkdir': ((700, 'mkdir -- "$pd_seg"'),), 'outside-mkdir': ((765, 'mkdir -p -- "$LOG_DIR"'),),
    'pin-cd-before': ((688, 'cd -P -- "$pd_expect"'), (710, 'cd -P -- "./$pd_seg"')),
    'pin-pwd-before': ((689, 'pwd -P'), (712, 'pwd -P')), 'open-before': ((657, 'set -o noclobber'),),
    'prompt-dirname': ((787, 'dirname "$PROMPT_FILE"'),), 'prompt-basename': ((787, 'basename "$PROMPT_FILE"'),),
    'date': ((798, "date '+%Y-%m-%d %H:%M:%S'"),), 'cat': ((817, 'cat "$PROMPT_FILE"'),), 'wc': ((853, 'wc -c'),),
    'bin-basename': ((612, 'basename "$eb_tok"'), (618, 'basename "${CMD[0]}"'), (876, 'basename "$BIN"'),
                     (567, 'cut -c1-60')),
}
# 止めた時の木を比べない地点: 信号の地点では、旧版の包みは mkdir の前、Rust は後に止まる。
TREE_DIFFERS_AT = ('pin-mkdir', 'outside-mkdir')

# 地域設定の名前の 1 つの表: 鍵 → (Linux の名前, Mac の名前, localedef の元, 文字コード)。ケースには `@{鍵}` と書く。
# Mac の名前が None の物は、localedef と LOCPATH が要るので Mac で流さない。
LOCALES = {
    'cutf8': ('C.UTF-8', 'en_US.UTF-8', 'C', 'UTF-8'),
    'enutf8': ('en_US.UTF-8', 'en_US.UTF-8', 'en_US', 'UTF-8'),
    'jautf8': ('ja_JP.UTF-8', 'ja_JP.UTF-8', 'ja_JP', 'UTF-8'),
    'eucjp': ('ja_JP.eucJP', 'ja_JP.eucJP', 'ja_JP', 'EUC-JP'),
    'iso1': ('en_US.ISO-8859-1', 'en_US.ISO8859-1', 'en_US', 'ISO-8859-1'),
    'iso3': ('en_US.ISO-8859-3', None, 'en_US', 'ISO-8859-3'),
    'iso6': ('en_US.ISO-8859-6', None, 'en_US', 'ISO-8859-6'),
    'iso7': ('en_US.ISO-8859-7', None, 'en_US', 'ISO-8859-7'),
    'iso8': ('en_US.ISO-8859-8', None, 'en_US', 'ISO-8859-8'),
    'iso11': ('en_US.ISO-8859-11', None, 'en_US', 'ISO-8859-11'),
    'gbk': ('zh_CN.gbk', 'zh_CN.GBK', 'zh_CN', 'GBK'),
    'sjis': ('ja_JP.SHIFT_JIS', None, 'ja_JP', 'SHIFT_JIS'),
    'euckr': ('ko_KR.EUC-KR', None, 'ko_KR', 'EUC-KR'),
    'koi8r': ('ru_RU.KOI8-R', None, 'ru_RU', 'KOI8-R'),
    'cp1251': ('be_BY.CP1251', None, 'be_BY', 'CP1251'),
    'gb18030': ('zh_CN.GB18030', None, 'zh_CN', 'GB18030'),
    'tcvn': ('vi_VN.TCVN5712-1', None, 'vi_VN', 'TCVN5712-1'),
}
# 名前をそのまま書く値(文字コードの決め方の群)。Linux では localedef で作る(文字コードの付かない名前)。
PLAIN_LOCALES = {'ja_JP': ('ja_JP', 'EUC-JP'), 'en_US': ('en_US', 'ISO-8859-1'), 'C.utf8': ('C', 'UTF-8')}
NO_LOCALE = ('', 'C', 'POSIX')
# 旧版の bash が動かす文字コード(設計の「文字コードの決め方」の表)。ほかは Rust が 443 行の所で止まる。
SUPPORTED = ('UTF-8', 'ASCII', 'EUC-JP')
CATEGORIES = ('LC_CTYPE', 'LC_NUMERIC', 'LC_TIME', 'LC_COLLATE', 'LC_MONETARY', 'LC_MESSAGES')
LOCALE_VARIABLES = ('LC_ALL', 'LANG', *CATEGORIES)

base.OLD = OLD
base.FIXED_NAME = FIXED_NAME
base.FUNCTION_POINTS = FUNCTION_POINTS
base.FIRST_LOG = 'work/.claude/reviews/reviewer-codex-iter1.md'
base.SIMULATE_MAC = SIMULATE_MAC
# この区間には保護領域が無い。実行ごとに変わる名前として伏せる物も無い。
base.STATE_NAME = base.STATE_CUT = re.compile(rb'(?!)()()')


def fixture_path(value):
    """検査入口の絶対パス。省略・空・相対・不在・通常ファイル以外・実行不能は失敗。"""
    if not value or not os.path.isabs(value):
        raise ValueError(f'--fixture は今回ビルドした {ENTRY} の絶対パスで指定してください')
    path = Path(value)
    if path.is_symlink() or not path.is_file() or not os.access(path, os.X_OK):
        raise ValueError('--fixture は実行可能な通常ファイルである必要があります')
    return path


def usage_text(lines=None):
    """旧版の 2 行目から番兵の前まで(使い方の文)。"""
    lines = lines or OLD.read_bytes().split(b'\n')
    return b''.join(line + b'\n' for line in lines[1:lines.index(b'# --- end usage ---')])


def schema_text(lines=None):
    """旧版の SCHEMA_BLOCK(104 行の heredoc の中身。最後の改行は無い)。"""
    lines = lines or OLD.read_bytes().split(b'\n')
    start = lines.index(b"SCHEMA_BLOCK=\"$(cat <<'SCHEMA_EOF'")
    return b'\n'.join(lines[start + 1:lines.index(b'SCHEMA_EOF')])


USAGE = usage_text()
SCHEMA = schema_text()


def old_functions():
    """旧版が定義する関数の名前と行。"""
    found = {}
    for number, line in enumerate(OLD.read_text(encoding='utf-8').split('\n'), 1):
        match = re.match(r'([A-Za-z_][A-Za-z0-9_]*)\(\) *\{', line)
        if match:
            found[match.group(1)] = number
    return found


def check_sources(rust=True):
    """旧版の sha256・止め所の行・関数の一覧と、Rust の使い方と返答の書式の文が旧版と同じ字面であること。"""
    if base.sha256_file(OLD) != OLD_SHA256:
        raise AssertionError('旧版の sha256 が違う(Rust の文と比較器を直す合図)')
    lines = OLD.read_text(encoding='utf-8').split('\n')
    for point, places in POINT_LINES.items():
        for number, text in places:
            if text not in lines[number - 1]:
                raise AssertionError(f'止め所 {point} の旧版の {number} 行に {text!r} が無い')
    functions = old_functions()
    before = sorted(name for name, number in functions.items() if number < 871)
    after = sorted(name for name, number in functions.items() if number > 871)
    if before != sorted(NAMES['functions_before']) or after != sorted(NAMES['functions_after']):
        raise AssertionError('names.json の関数の一覧が旧版と違う')
    if not rust:
        return
    if (SOURCES / 'usage.txt').read_bytes() != USAGE:
        raise AssertionError('Rust の使い方の文(usage.txt)が旧版の 2 行目から番兵の前までと違う')
    if (SOURCES / 'schema.txt').read_bytes() not in (SCHEMA, SCHEMA + b'\n'):
        raise AssertionError('Rust の返答の書式の文(schema.txt)が旧版の 105 行からと違う')


def check_names():
    """組み込みと予約語の一覧が、基準の bash の compgen と同じこと。"""
    for option, key in (('-b', 'builtins'), ('-k', 'keywords')):
        done = subprocess.run([BASH, '-c', f'compgen {option}'], capture_output=True, timeout=30,
                              env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'})
        if sorted(done.stdout.decode().split()) != sorted(NAMES[key]):
            raise AssertionError(f'names.json の {key} が基準の bash と違う')


# ---- 組む道具と地域設定 ----

class Tools:
    """観測用の包みと起動の包みを cc で組む。組めなければ比較全体を失敗にする。"""

    def __init__(self, folder):
        folder.mkdir(parents=True, exist_ok=True)
        compiler = shutil.which('cc')
        if not compiler:
            raise AssertionError('cc が無い(観測用の包みを組めない。比較全体を失敗にする)')
        self.observer = folder / 'observer'
        self.launcher = folder / 'launcher'
        for source, target in ((FIXTURES / 'observer.c', self.observer),
                               (base.FIXTURES / 'launcher.c', self.launcher)):
            done = subprocess.run([compiler, '-O2', '-w', '-o', str(target), str(source)], capture_output=True)
            if done.returncode != 0:
                raise AssertionError(f'{source.name} を組めない: {done.stderr.decode(errors="replace")[:400]}')
        self.real = {}
        for name in TOOL_NAMES:
            if name in OPTIONAL_TOOLS and not shutil.which(name, path='/usr/bin:/bin'):
                continue
            self.real[name] = base.real_tool(name)

    def place(self, target):
        """包みを、その名前で置く(同じ中身へのハードリンク。できなければ写す)。"""
        try:
            os.link(self.observer, target)
        except OSError:
            shutil.copy(self.observer, target)


def make_locales(folder):
    """比較の根の中で、使う地域設定を localedef で全部作る。1 つでも作れなければ不合格にする。"""
    target = folder / 'locales'
    target.mkdir(parents=True)
    wanted = {names[0]: (names[2], names[3]) for names in LOCALES.values()}
    wanted.update(PLAIN_LOCALES)
    env = {'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'}

    def one(item):
        name, (source, charmap) = item
        done = subprocess.run(['localedef', '-c', '-i', source, '-f', charmap, str(target / name)],
                              capture_output=True, timeout=300, env=env)
        shown = subprocess.run(['locale', 'charmap'], capture_output=True, timeout=30,
                               env={**env, 'LC_ALL': name, 'LOCPATH': str(target)})
        if shown.stdout.strip() != charmap.encode():
            raise AssertionError(f'地域設定 {name}({charmap})を作れない: {shown.stdout!r} '
                                 f'{done.stderr.decode(errors="replace")[:300]}')

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(one, wanted.items()))
    make_folder_locales(folder, env)
    return target


# 文字コードの付かない名前のフォルダだけがある LOCPATH(@LOCDIR)と、その中のデータを壊したもの(@LOCBAD-<壊し方>)。
FOLDER_LOCALES = {'ja_JP': 'EUC-JP', 'en_US': 'ISO-8859-1', 'zh_CN': 'GBK'}
# 壊し方 → (分類のファイル, 残すバイト数。None は頭の 4 バイトだけを書き換える)。
BROKEN_DATA = {'切れたCTYPE': ('LC_CTYPE', 100), '半分のCTYPE': ('LC_CTYPE', 60000), '空のCTYPE': ('LC_CTYPE', 0), '頭が違うCTYPE': ('LC_CTYPE', None),
               '切れたTIME': ('LC_TIME', 100)}
# @LOCDIR で旧版の bash が使う文字コード(基準の容器の実測。zh_CN.UTF-8 は入っていない扱いで、警告が出る)。zh_CN.foo は、旧版では
# 入っていない扱いだが、Rust は止まる(全体の管理担当の決定で認めた、止まる側の差)。
FOLDER_CODESETS = {'ja_JP.eucJP': 'EUC-JP', 'en_US.ISO-8859-1': 'ISO-8859-1', 'en_US.latin1': 'ISO-8859-1', 'zh_CN.CP936': 'GBK', 'zh_CN.GBK': 'GBK',
                   'zh_CN.foo': 'GBK'}


def make_folder_locales(folder, env):
    for name, charmap in FOLDER_LOCALES.items():
        (folder / 'locales-DIR').mkdir(exist_ok=True)
        subprocess.run(['localedef', '-c', '-i', name, '-f', charmap, str(folder / 'locales-DIR' / name)], capture_output=True, timeout=300, env=env)
        if not (folder / 'locales-DIR' / name / 'LC_CTYPE').is_file():
            raise AssertionError(f'フォルダの形の地域設定 {name} を作れない')
    for kind, (category, keep) in BROKEN_DATA.items():
        target = folder / f'locales-BAD-{kind}'
        shutil.copytree(folder / 'locales-DIR', target)
        for name in FOLDER_LOCALES:
            data = (target / name / category).read_bytes()
            (target / name / category).unlink()
            (target / name / category).write_bytes(b'XXXX' + data[4:] if keep is None else data[:keep])


def check_mac_locales():
    """Mac で使う名前が OS に入っていること。無ければ未実施にせず不合格にする。"""
    folder = Path('/usr/share/locale')
    missing = sorted({names[1] for names in LOCALES.values() if names[1]} | {'UTF-8'})
    missing = [name for name in missing if not (folder / name / 'LC_CTYPE').exists()]
    if missing:
        raise AssertionError(f'Mac に地域設定が無い(未実施にしない): {missing}')


def locale_name(key):
    linux, mac = LOCALES[key][:2]
    return (mac if MAC_NAMES else linux) or linux


def loc(**values):
    """地域設定の環境。値は表の鍵か、そのままの名前。Linux では LOCPATH で比較の根の地域設定を渡す。"""
    out = {'LOCPATH': '@LOC'}
    for name, value in values.items():
        out[name] = '@{' + value + '}' if value in LOCALES else value
    return out


def installed(value, located):
    """その名前の文字コード。入っていなければ None(LOCPATH の有無で、見える名前が変わる)。"""
    if value in ('C', 'POSIX'):
        return 'ASCII'
    if located == '@LOCDIR':
        return FOLDER_CODESETS.get(value)
    if str(located).startswith('@LOCBAD-'):
        return 'broken'
    found = re.fullmatch(r'@\{(\w+)\}', value)
    if found:
        key = found.group(1)
        return LOCALES[key][3] if located or key in ('cutf8', 'jautf8') else None
    if value == 'C.utf8':
        return 'UTF-8'
    if located and value in PLAIN_LOCALES:
        return PLAIN_LOCALES[value][1]
    return None if located else {'C.UTF-8': 'UTF-8', 'ja_JP.UTF-8': 'UTF-8', 'ja_JP.utf8': 'UTF-8'}.get(value)


def locale_values(case):
    env = dict(case.env or {})
    for item in case.raw_env or ():
        name, _, value = b(item).partition(b'=')
        env.setdefault(name.decode('utf-8', 'replace'), value.decode('utf-8', 'surrogateescape'))
    return {name: env.get(name) or '' for name in (*LOCALE_VARIABLES, 'LOCPATH')}


def tool_codeset(case):
    """道具(setlocale(LC_ALL, ""))が使う文字コード。1 つの種類でも入っていなければ C。"""
    env = locale_values(case)
    names = [env['LC_ALL'] or env[name] or env['LANG'] or 'C' for name in CATEGORIES]
    found = [installed(name, env['LOCPATH']) for name in names]
    return found[0] if all(found) else 'ASCII'


def bash_codeset(case):
    """旧版の bash が使う文字コード(設計の「文字コードの決め方」。measure/m24.py の模型と同じ)。"""
    env = locale_values(case)
    located = env['LOCPATH']
    first = tool_codeset(case)
    if env['LC_ALL']:
        return installed(env['LC_ALL'], located) or first
    if env['LANG'] and installed(env['LANG'], located):
        return (installed(env['LC_CTYPE'], located) if env['LC_CTYPE'] else None) or installed(env['LANG'], located)
    return first


def mac_values(case):
    """地域設定の環境の値(Mac の名前)。"""
    return {name: re.sub(r'@\{(\w+)\}', lambda found: LOCALES[found.group(1)][1] or '', value) for name, value in locale_values(case).items()}


def mac_codeset(case):
    """Mac の旧版の bash が使う文字コード。規則は check_bash_text.py の `mac_choice`(Mac の実測の表と同じ)。"""
    env = mac_values(case)
    return base.bash_text.mac_choice([(name, env[name]) for name in ('LC_ALL', 'LC_CTYPE', 'LANG')])


def mac_tool_codeset(case):
    """Mac の道具(BSD。gettext を使わない)の文字コード。Rust が道具を起動するかを決める規則(locale.rs の ToolLocale)と同じ。"""
    env = mac_values(case)
    name = env['LC_ALL'] or env['LC_CTYPE'] or env['LANG'] or 'C'
    return {**base.bash_text.MAC_INSTALLED, 'UTF-8': 'UTF-8'}.get(name, 'ASCII')


def used_codeset(case):
    """いま流している機械の bash が使う文字コード。"""
    return mac_codeset(case) if MAC_NAMES else bash_codeset(case)


def tools_launched(case):
    """Rust が dirname・basename を起動する地域設定か(決定の表の「道具を起動する場合」)。"""
    return (mac_tool_codeset(case) if MAC_NAMES else tool_codeset(case)) not in ('UTF-8', 'ASCII')


# ---- ケース ----

@dataclasses.dataclass
class Case(base.Case):
    """base.Case に、この比較器の欄を足したもの。"""

    measured: bool = False      # Mac の期待を、Mac の bash で測って作る(設計の mac_measured の印)
    fixed: str = None           # 動かさない文字コードの名前: 旧版と比べず、Rust が終了値 20 で止まることを決まった期待で確かめる
    runners: tuple = ('codex', 'foo')   # 観測用のランナーとして obs/bin に置く名前
    copy_wc: bool = False       # 853 行の本文を、包みでなく BASH_ENV の関数で写す(PATH の無い起動)
    kept: bool = False          # 旧版と比べず、Rust の結果を固定した期待(backslash_expected.json)と比べる
    twin: object = None         # (並びを普通の語に替えたケース, 並び)。期待と、旧版の実測の記録を作るときに使う
    mirrors: tuple = ()         # この普通の名前の件と、名前の所だけが違う結果になるはずの、並びの名前の件
    bounded: bool = False       # 旧版の子に、CPU 時間・メモリ・作るファイルの大きさの上限を付ける

    @property
    def alone(self):
        """旧版を流さず、Rust だけを決まった期待で確かめるケースか。"""
        return bool(self.fixed) or self.kept


def expand(value, root, wrapper=True):
    value = b(value)
    for key in LOCALES:
        if b'@{' in value:
            value = value.replace(b'@{%s}' % key.encode(), locale_name(key).encode())
    if base.EUCJP is not None:
        for mark in (b'DIR', b'BAD-'):
            value = value.replace(b'@LOC' + mark, str(base.EUCJP.parent).encode() + b'/locales-' + mark)
        value = value.replace(b'@LOC', str(base.EUCJP).encode())
    if not wrapper:
        value = value.replace(b'@OBS:', b'')
    return (value.replace(b'@OBS', str(root).encode() + b'/obs/bin')
            .replace(b'@TMP', os.fsencode(base.outside_of(root))).replace(b'@R', str(root).encode()))


def base_env(root, case):
    entries = {'PATH': f'{root}/obs/bin:/usr/bin:/bin' if case.wrapper else '/usr/bin:/bin', 'HOME': f'{root}/home',
               'TMPDIR': f'{root}/tmp'}
    for key, value in (case.env or {}).items():
        if value is None:
            entries.pop(key, None)
        else:
            entries[key] = value
    return [b(key) + b'=' + b(value) for key, value in entries.items()]


def default_layout(root):
    for name in ('work', 'home', 'tmp'):
        (root / name).mkdir()
    (root / 'p.md').write_bytes(b'hello\n')


base.expand = expand
base.base_env = base_env
base.default_layout = default_layout


def layout(**kw):
    """base.layout に、印の付け忘れの検査が読む中身(プロンプト・ファイルの名前と中身・リンク)を添えたもの。"""
    setup = base.layout(**kw)
    files, links = kw.get('files') or {}, kw.get('links') or {}
    setup.prompt = kw.get('prompt')
    setup.names = [os.fsencode(name) for name in (*files, *links, *kw.get('dirs', ()), *kw.get('fifos', ()))]
    setup.contents = [kw.get('prompt') or b'', *files.values()] + [b(target) for target in links.values()]
    return setup


def case_entries(case, root, legacy):
    entries = base.case_entries(case, root, legacy)
    if MAC_NAMES:
        entries = [entry for entry in entries if not entry.startswith(b'LOCPATH=')]
    return entries


@dataclasses.dataclass
class Side(base.Side):
    prompt: bytes = None      # 853 行へ届いたときの、組み立てた本文
    stop_tree: dict = None    # 止め所で止めた時の木(比べる地点だけ)
    final: dict = None        # 境界の合図の後の木(境界で止めた旧版には無い)


def tool_order(case):
    """旧版が dirname・basename を起動する順の地点(373・374・787・612/618/876 行)と argv の最後の値(None は決めない)。"""
    prompt = last_value(case.args, b'--prompt-file') or b''
    log_file = last_value(case.args, b'--log-file') or b''
    dirname, basename = [], []
    if log_file:
        dirname.append(('dirname', log_file))
        basename.append(('basename', log_file))
    if not prompt.startswith(b'/') and not prompt.startswith(b'@R'):
        dirname.append(('prompt-dirname', prompt))
        basename.append(('prompt-basename', prompt))
    return dirname, basename + [('bin-basename', None)]


VALUE_OPTIONS = (b'--runner', b'--command', b'--model', b'--readonly-flag', b'--prompt-file', b'--target', b'--cwd',
                 b'--probe-timeout', b'--run-timeout', b'--log-file')


def last_value(args, name):
    """旧版の引数の解析で、その名前の最後の値(値の無い名前は None)。"""
    value = None
    words = [b(a) for a in args]
    index = 0
    while index < len(words):
        word = words[index]
        if word == b'--dry-run':
            index += 1
            continue
        if word not in VALUE_OPTIONS or index + 1 >= len(words):
            return value
        if word == name:
            value = words[index + 1]
        index += 2
    return value


def prepare(case, root, legacy=True, real_cut=False):
    base.remove_root(root)
    root.mkdir(parents=True)
    for name in ('obs/bin', 'obs/log', 'obs/points', 'stop', 'io'):
        (root / name).mkdir(parents=True)
    for tool in (*TOOLS.real, *case.runners):
        TOOLS.place(root / 'obs/bin' / tool)
    dirname, basename = tool_order(case)
    lines = [f'real.{tool}={path}' for tool, path in TOOLS.real.items()]
    # `-before` の地点は、Rust が道具を起動する前に自分で止まる。同じ起動の包みをもう 1 度止めない(印は 1 つ)。
    stop = case.point if case.point and (legacy or not case.point.endswith('-before')) else 'none'
    lines += [f'log={root}/obs/log', f'stop={stop}', f'nth={case.visit}', f'stopdir={root}/stop',
              f'prompt={root}/obs/prompt', *(['cut=real'] if real_cut else [])]
    lines += [f'order.{tool}={",".join(point for point, _ in order)}'
              for tool, order in (('dirname', dirname), ('basename', basename)) if order]
    (root / 'obs/conf').write_text('\n'.join(lines) + '\n')
    os.mkfifo(root / 'stop/fifo')
    if case.outside:
        base.outside_of(root).mkdir()
    (case.setup or default_layout)(root)
    if case.cwd == 'GONE':
        (root / 'gone').mkdir(exist_ok=True)


def kill_old_at_boundary(process, root):
    """境界で待つ旧版の bash・timeout・観測用のランナーを SIGKILL で止める(ランナーは合図を待っているので、記録の親の pid は
    まだ生きている)。"""
    os.kill(process.pid, signal.SIGKILL)
    process.wait()
    for record in base.records_of(root).get('runner', []):
        for key in ('ppid', 'pid'):
            pid = int(record.get(key, b'0'))
            if pid > 1 and pid != process.pid:
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass


class PromptPipe:
    """RLIMIT_FSIZE のあるケースの、Rust の本文の受け口。FIFO には上限が効かないので、比べる書き込みを変えない。"""

    def __init__(self, path):
        os.mkfifo(path)
        self.fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        self.data = b''
        self.done = threading.Event()
        self.thread = threading.Thread(target=self.collect, daemon=True)
        self.thread.start()

    def collect(self):
        while True:
            last = self.done.is_set()
            try:
                part = os.read(self.fd, 65536)
            except BlockingIOError:
                part = b''
            self.data += part
            if not part:
                if last:
                    return
                time.sleep(0.002)

    def result(self):
        self.done.set()
        self.thread.join(TIMEOUT)
        os.close(self.fd)
        return self.data or None


def launcher_options(case, root, entries):
    env_file = root / 'io' / 'env'
    env_file.write_bytes(b''.join(e + b'\0' for e in entries))
    options = []
    if case.fsize is not None:
        options += ['--fsize', str(case.fsize)]
    if case.umask is not None:
        options += ['--umask', f'{case.umask:o}']
    if case.core0:
        options += ['--core0']
    for name in ('ignore', 'block', 'close'):
        for number in getattr(case, name):
            options += [f'--{name}', str(int(number))]
    if case.cwd == 'GONE':
        options += ['--rmdir', str(root / 'gone')]
    if case.seal:
        options += ['--seal', str(root / case.seal)]
    return options + ['--env-file', str(env_file)]


# 853 行の `wc -c` の標準入力を写してから、旧版が見つける本物の wc へ渡す関数(BASH_ENV。旧版の側だけ)。
WC_FUNCTION = """wc() {{ /usr/bin/tee '{copy}' | builtin command wc "$@"; }}
"""


def run_side(case, root, legacy, limit=None, real_cut=False):
    """1 つの側を流す。"""
    prepare(case, root, legacy, real_cut)
    entries = case_entries(case, root, legacy)
    base.check_input_env(entries, case.allowed_env)
    zone = tuple(next((e.split(b'=', 1)[1] for e in entries if e.startswith(name + b'=')), None)
                 for name in (b'TZ', b'TZDIR'))
    if legacy and (case.guard_functions or case.point in FUNCTION_POINTS):
        if case.guard_functions:
            files = [base.function_file(root, point, 0) for point in FUNCTION_POINTS]
            path = root / 'stop/env-all'
            path.write_text(''.join(f.read_text() for f in files))
        else:
            path = base.function_file(root, case.point, case.visit)
        entries.append(b'BASH_ENV=' + str(path).encode())
    elif legacy and case.copy_wc:
        # PATH が無い起動では、旧版の wc は bash の既定の PATH の本物で、包みを通らない。同じ起動の中で本文を写す。
        path = root / 'stop/env-wc'
        path.write_text(WC_FUNCTION.format(copy=root / 'obs/prompt'))
        entries.append(b'BASH_ENV=' + str(path).encode())
    initial = base.snapshot(root)
    plain_initial = None if case.dry_run else base.snapshot(root, force=False)
    if case.cwd == 'GONE':
        # 起動の包みが exec の前に消すフォルダ(比較の前提)。
        for tree in (initial, plain_initial or {}):
            tree.pop('gone', None)
    options = launcher_options(case, root, entries)
    args = [expand(a, root) for a in case.args]
    pipe = None
    prompt_out = root / 'io/prompt-out'
    if legacy:
        trace = getattr(case, 'strace', None)
        tracer = [shutil.which('strace'), 'strace', '-f', '-qq', '-e', 'trace=execve', '-e', 'signal=none', '-v', '-s',
                  '1048576', '-o', str(trace), BASH] if trace else [BASH, 'bash']
        program = [str(TOOLS.launcher), *options, '--', *tracer, str(OLD), *args]
        if case.bounded:
            program = ['/bin/sh', '-c', OLD_LIMITS, 'sh', *program]
    else:
        # 境界に届きうる起動(`--dry-run` でない)では、境界でも止めて木を取る。
        points = [case.stop[0]] if case.stop else []
        points += [] if case.dry_run else ['boundary']
        (root / 'stop/point').write_text('\n'.join(points) + '\n')
        hidden = ['--r4x1-stop', str(root / 'stop')] if points else []
        if case.fsize is not None:
            pipe = PromptPipe(prompt_out)
        program = [str(TOOLS.launcher), *options, '--', str(FIXTURE), ENTRY, *hidden, '--r4x4-prompt-out',
                   str(prompt_out), *args]
    if case.stdin is None:
        stdin = os.open('/dev/null', os.O_RDONLY)
    else:
        (root / 'io' / 'stdin').write_bytes(case.stdin)
        stdin = os.open(root / 'io' / 'stdin', os.O_RDONLY)
    collectors = {name: base.Collector() for name in ('stdout', 'stderr') if getattr(case, name) == 'pipe'}
    stdout, stderr = (collectors[name].write_end if name in collectors else
                      base.open_stream(getattr(case, name), root / 'io' / name) for name in ('stdout', 'stderr'))
    cwd = root / case.cwd if case.cwd != 'GONE' else root / 'gone'
    process = None
    begin = int(time.time())
    try:
        process = subprocess.Popen(program, cwd=cwd, stdin=stdin, stdout=stdout, stderr=stderr,
                                   start_new_session=True, env={})
    finally:
        for fd in (stdin, stdout, stderr):
            os.close(fd)
    timed_out = at_boundary = False
    tree = stop_tree = reader = None
    mark = root / 'stop' / f'stop-{case.point}'
    waiting = case.stop is not None
    try:
        deadline = time.monotonic() + (limit or TIMEOUT)
        while process.poll() is None:
            if waiting and mark.exists():
                waiting = False
                if case.point not in TREE_DIFFERS_AT and case.fsize is None:
                    stop_tree = base.snapshot(root, force=False)
                reader = at_stop(case, root, process)
            if not at_boundary and (root / 'stop/stop-boundary').exists():
                at_boundary = True
                tree = base.snapshot(root, force=False)
                if legacy:
                    kill_old_at_boundary(process, root)
                    break
                base.release(root)
            if time.monotonic() > deadline:
                timed_out = True
                break
            time.sleep(0.003)
        if waiting and mark.exists():
            base.release(root)
        try:
            process.wait(timeout=1 if timed_out else TIMEOUT)
        except subprocess.TimeoutExpired:
            timed_out = True
            base.stop_group(process)
            process.wait()
        # 残った包みと道具が終わるのを待つ(比較の共通の補助 support_proc の状態の読み)。
        pids = [int(r['pid']) for items in base.records_of(root).values() for r in items if 'pid' in r]
        if not base.wait_gone(pids, TIMEOUT):
            timed_out = True
        records = base.records_of(root)
    finally:
        try:
            base.stop_group(process)
        except PermissionError:
            # 片付けの送信。止められない子が残れば、上の wait_gone が時間切れとして記録する。
            pass
        if reader is not None:
            os.close(reader)
        prompt = pipe.result() if pipe else None
    end = int(time.time())
    out, err = (collectors[name].result() if name in collectors else
                (root / 'io' / name).read_bytes() if getattr(case, name) == 'file' else b''
                for name in ('stdout', 'stderr'))
    marks = sorted(p.name for p in (root / 'stop').iterdir() if p.name.startswith('stop-'))
    copy = root / 'obs/prompt' if legacy else prompt_out
    if prompt is None and copy.is_file():
        prompt = copy.read_bytes()
    final = None if legacy and at_boundary else base.snapshot(root)
    side = Side(process.returncode, out, err, tree if at_boundary else final, records, marks, process.pid, timed_out,
                plain_initial if at_boundary else initial, at_boundary, (begin, end), zone, prompt=prompt, stop_tree=stop_tree, final=final)
    side.masked = mask_side(case, root, side)
    return side


def at_stop(case, root, process):
    """止めている間の差し替えと信号と合図。開いた読み手の fd を返す(無ければ None)。"""
    reader = None
    if case.swap:
        case.swap(root)
    if case.waits == 'reader':
        reader = base.open_reader(root)
    if case.stop[1] and not case.waits:
        os.kill(process.pid, SIGNALS[case.stop[1]])
    base.release(root)
    if case.waits in ('signal', 'ignored'):
        if not base.wait_stalled(process):
            raise AssertionError('FIFO の open で待っていることを確かめられない')
        os.kill(process.pid, SIGNALS[case.stop[1]])
        if case.waits == 'ignored':
            if not base.wait_stalled(process):
                raise AssertionError('無視した信号の後に、FIFO の open で待ち続けていない')
            reader = base.open_reader(root)
    if case.waits == 'writer':
        for moment in ('信号の前', '信号の後'):
            if not base.wait_stalled(process, reading=True):
                raise AssertionError(f'{moment}に、プロンプトの FIFO の open で待っていない')
            if moment == '信号の前':
                os.kill(process.pid, SIGNALS[case.stop[1]])
        base.feed_prompt(root)
    return reader


def mask_side(case, root, side):
    masked = base.mask_side(case, root, side)

    def masked_tree(tree):
        if tree is None:
            return None
        inner = dataclasses.replace(side, stdout=b'', stderr=b'', tree=tree, initial=None, records={}, masked=None)
        other = base.mask_side(case, root, inner)
        masked.problems += other.problems
        return other.tree
    masked.stop_tree = masked_tree(side.stop_tree)
    masked.final = masked_tree(side.final)
    return masked


# ---- 比べ方 ----

def env_parts(entries):
    return base.env_parts(entries)


def internal_names():
    """旧版が代入する変数の名前。"""
    return {name.encode() for name in re.findall(r'(?m)(?:^|[ ;(])([A-Za-z_][A-Za-z_0-9]*)=', OLD.read_text(encoding='utf-8'))}


INTERNAL = internal_names() - {b'LINENO', b'IFS', b'PATH', b'HOME', b'LC_ALL'}
LINENO_LEFT_OUT = []     # 比較から外した LINENO の記録: (ケース, 道具と地点, 旧版の値, Rust の値)
# その一覧(ケース・道具と地点。値は入れない)の固定: (件数, sha256)。範囲 full の全件のたびに照らす。
LINENO_FIXED = (36, '1fc7b751bbb27937217c5c96a373594ccdbdfb8b12cdf7762b618fd8b83b8ec8')


def lineno_list():
    names = sorted(f'{name}\t{tool}' for name, tool, *_ in LINENO_LEFT_OUT)
    return len(names), sha256_bytes('\n'.join(names).encode('utf-8', 'surrogateescape'))


def check_lineno_left_out():
    found = lineno_list()
    return [] if found == LINENO_FIXED else [f'LINENO を比べなかった件の一覧が固定と違う: 固定 {LINENO_FIXED}・今 {found}']


def lineno_left_out(case, tool, inherited):
    """子の LINENO を比べない件か(管理担当の決定 2026-12-26。3 つの条件が全部そろったときだけ): 文字コードが UTF-8 でも ASCII でも
    ない・LINENO と旧版の内部の変数を両方 export している・子が dirname か basename。"""
    return (tool_codeset(case) not in ('UTF-8', 'ASCII') and bash_codeset(case) not in ('UTF-8', 'ASCII') and b'LINENO' in inherited and
            bool(INTERNAL & set(inherited)) and tool in ('dirname', 'basename'))


def split_lineno(entries):
    values = [entry for entry in entries if entry.startswith(b'LINENO=')]
    return [entry for entry in entries if not entry.startswith(b'LINENO=')], values


def compare_launch(tool, old, rust, rust_pid, inherited, problems, case):
    """Rust が起動した道具の 1 回分を、旧版の同じ行の起動と比べる。"""
    if int(rust.get('ppid', b'0')) != rust_pid:
        problems.append(f'Rust の {tool} の親が Rust でない')
    for key in ('argv', 'cwd', 'fd0', 'fd1', 'fd2', 'ignored', 'blocked'):
        if old.get(key) != rust.get(key):
            problems.append(f'{tool} の {key}: 旧版 {old.get(key)!r}・Rust {rust.get(key)!r}')
    old_env, _ = env_parts(old['env'])
    rust_env, removed = env_parts(rust['env'])
    if lineno_left_out(case, tool, inherited):
        (old_env, old_line), (rust_env, rust_line) = split_lineno(old_env), split_lineno(rust_env)
        LINENO_LEFT_OUT.append((case.name, f'{tool}({old.get("point", b"").decode()})', *(
            '・'.join(value.decode('utf-8', 'backslashreplace') for value in found) or 'なし' for found in (old_line, rust_line))))
    if old_env != rust_env:
        only_old = sorted(set(old_env) - set(rust_env))
        only_rust = sorted(set(rust_env) - set(old_env))
        problems.append(f'{tool}({old.get("point", b"").decode()}・{old["argv"][-1:]!r})の子の環境: 旧版だけ '
                        f'{only_old[:6]!r}・Rust だけ {only_rust[:6]!r}')
    for name in base.NOT_REPRODUCED:
        if removed.get(name) != inherited.get(name):
            problems.append(f'{tool} の {name.decode()} が受け継いだ値と違う(14:24 の決定): {removed.get(name)!r}')


CAT_ERROR = re.compile(rb'^cat: ', re.M)


def wrapped(case):
    """旧版の道具が、PATH の先に置いた包みを通る起動か。"""
    if case.raw_env is not None:
        path = next((b(e) for e in case.raw_env if b(e).startswith(b'PATH=')), b'')
    else:
        path = b((case.env or {}).get('PATH', '@OBS') or '')
    return case.wrapper and b'@OBS' in path


def old_record_problems(case, root, old):
    """旧版の道具の起動が、決まった地点と argv であること。"""
    problems = []
    for tool, items in old.records.items():
        for record in items:
            if record.get('point') == b'unknown':
                problems.append(f'旧版の {tool} の argv が決まった形でない: {record["argv"]!r}')
    cats = [record for record in old.records.get('cat', []) if record.get('point') == b'schema-cat']
    # 起動時の警告の書き込みで SIGPIPE を受けて死ぬ旧版だけは、104 行へ届かない。
    if len(cats) != 1 and wrapped(case) and not (old.returncode < 0 and not old.records):
        problems.append(f'104 行の cat の起動が 1 回でない: {len(cats)} 回')
    for tool, order in zip(('dirname', 'basename'), tool_order(case)):
        want = [value for _, value in order if value is not None]
        for record, value in zip(old.records.get(tool, []), want):
            if record['argv'] != [b(tool), expand(value, root)]:
                problems.append(f'旧版の {tool} の argv が決まった形でない: {record["argv"]!r}')
    return problems


def launched_argv(root, items):
    """道具の起動ごとの argv(根は伏せる)。104 行の cat は入れない。"""
    return [[base.to_fixed_text(arg, root) for arg in item['argv']] for item in items if item.get('point') != b'schema-cat']


def measured_launches(case, root, tool, old, rust_items):
    """Mac: 道具の起動の回数と argv を、測った期待に記録した旧版の起動と比べる。argv は bash が決める物なので、道具が BSD の物でも同じ。
    環境・fd は比べない。回数の記録が無い期待では合格にしない。"""
    recorded = getattr(old, 'launched', None)
    if recorded is None or tool not in recorded:
        return [f'測った期待に {tool} の起動の記録が無い(--write-mac-measured で測り直す)']
    want, got = recorded[tool], launched_argv(root, rust_items)
    if len(want) != len(got):
        return [f'{tool} の起動の回数: 旧版 {len(want)}・Rust {len(got)}']
    return [f'{tool} の argv: 旧版 {o!r}・Rust {r!r}' for o, r in zip(want, got) if o != r]


def compare_records(case, root, old, rust, problems, measured=False):
    for tool in RUST_NEVER:
        if rust.records.get(tool):
            problems.append(f'Rust が {tool} を起動した')
    launches = {'dirname', 'basename'} if tools_launched(case) else set()
    if tools_launched(case) and CAT_ERROR.search(old.stderr):
        launches.add('cat')
    inherited = {}
    for entry in case_entries(case, root, legacy=False):
        name, mark, value = entry.partition(b'=')
        if mark:
            inherited[name] = value
    if not measured:
        problems += old_record_problems(case, root, old)
    for tool in ('dirname', 'basename', 'cat'):
        rust_items = rust.records.get(tool, [])
        if tool not in launches:
            if rust_items:
                problems.append(f'Rust が {tool} を起動した(決定の表の「道具を起動する場合」に当たらない)')
            continue
        if measured:
            problems += measured_launches(case, root, tool, old, rust_items)
            continue
        old_items = [r for r in old.records.get(tool, []) if r.get('point') != b'schema-cat']
        if len(old_items) != len(rust_items):
            problems.append(f'{tool} の起動の回数: 旧版 {len(old_items)}・Rust {len(rust_items)}')
            continue
        for o, r in zip(old_items, rust_items):
            compare_launch(tool, o, r, rust.pid, inherited, problems, case)


def split_boundary(stderr, want):
    """Rust の stderr の末尾の境界の行(途中で切れたものも。行の頭から始まる want の頭の部分)と、その前。"""
    for length in range(min(len(want), len(stderr)), 0, -1):
        at = len(stderr) - length
        if stderr[at:] == want[:length] and (at == 0 or stderr[at - 1:at] == b'\n'):
            return stderr[:at], stderr[at:]
    return stderr, b''


def after_boundary(tree, final):
    """境界で取った Rust の木と、合図の後の木の違い。境界では権限を変えずに読むので、その時点で
    読めなかった物は種類と mode だけを比べ、そのフォルダの下に増えた名前は外す。"""
    before, after = tree, final
    sealed = {k for k, v in before.items() if v[0] != 'symlink' and v[2] == 'unreadable'}
    after = {k: v for k, v in after.items() if not any(k.startswith(f'{folder}/') for folder in sealed)}
    changed = []
    for key in sorted(set(before) | set(after)):
        a, z = before.get(key), after.get(key)
        if key in sealed and a and z:
            a, z = a[:2], z[:2]
        if a != z:
            changed.append(key)
    return changed


TEMPORARY = re.compile(r'^tmp/tmp\.[A-Za-z0-9]{10}$')


def without_temporary(tree, known, problems):
    """境界の旧版の木から、一時フォルダ(862 行)を外す。ちょうど 1 つで、中のファイルが決まった名前で空であること。"""
    found = [key for key in tree if TEMPORARY.match(key)]
    want = {'help.txt'} if known else {'probe.txt', 'probe.err'}
    if len(found) != 1:
        problems.append(f'境界の旧版の一時フォルダがちょうど 1 つでない: {found!r}')
        return tree
    inside = {key[len(found[0]) + 1:]: value for key, value in tree.items() if key.startswith(found[0] + '/')}
    if tree[found[0]][:2] != ('directory', 0o700):
        problems.append(f'境界の旧版の一時フォルダの mode が 0700 でない: {tree[found[0]]!r}')
    if set(inside) != want or any(v[0] != 'file' or v[2] != sha256_bytes(b'') for v in inside.values()):
        problems.append(f'境界の旧版の一時フォルダの中身が、空の {sorted(want)} でない: {inside!r:.300}')
    return {key: value for key, value in tree.items() if key != found[0] and not key.startswith(found[0] + '/')}


def known_runner(case):
    return last_value(case.args, b'--runner') in (b'codex', b'gemini', b'cursor-agent')


UNBOUND = re.compile(rb'^.*: line ([0-9]+): ([A-Za-z_0-9]+)([\x80-\xff]?): unbound variable$', re.M)
UNBOUND_ALLOWED = {(b'273', b'oe_code', b'\xe3'), (b'713', b'pd_real', b'\xe3')}


def iso_failure(case, old):
    """ISO-8859 系の失敗のとき(設計の同名の節)に当たる旧版か。273 行か 713 行のほかの unbound variable は Mismatch。Mac では、libc が
    E3 を字と言うので UTF-8 でも同じ失敗になる。認めるのは、名前と行を固定した 26 件だけ(26 件で失敗しなければ Mismatch)。"""
    found, codeset, line = UNBOUND.findall(old.stderr), used_codeset(case), mac_unbound_line(case)
    if not found:
        if line:
            raise Mismatch(f'Mac の旧版が、決まった {line} 行の unbound variable で落ちない(件数の固定と違う)')
        return False
    allowed = (old.returncode == 1 and len(found) == 1 and found[0] in UNBOUND_ALLOWED and
               (codeset.startswith('ISO-8859') if line is None else codeset == 'UTF-8' and found[0][0] == line.encode()))
    if not allowed:
        raise Mismatch(f'認めた差の外の unbound variable: 終了値 {old.returncode}・{found!r}・{codeset}')
    return True


def mac_unbound_line(case):
    """Mac の UTF-8 で旧版が unbound variable になる、固定した 26 件の行(273 か 713)。ほかは None。"""
    return next((line for line, names in MAC_ADMITTED['unbound'].items() if case.name in names), None) if MAC_NAMES else None


# その 26 件の Rust の終了値。Rust は必ず止まる(進めば不合格)。
MAC_UNBOUND_CODES = {'273': CODESET_CODE, '713': 2}
# 基準の libc では値の区切りが Mac と違い、527 行で止まらない 2 件。Mac の旧版は 527 行の失敗から 273 行へ入る。527 行で止まる件の旧版の結果は、
# 起動コマンドの値に依らずどれも同じなので、その 1 件の結果を期待にする。
MAC_UNBOUND_SAME = {f'値の読み方/ランダム{number}-cutf8-command': '値の読み方/ランダム137-cutf8-command' for number in ('081', '129')}


@functools.lru_cache(None)
def load_unbound():
    return json.loads(MAC_UNBOUND.read_text(encoding='utf-8'))['cases'] if MAC_UNBOUND.is_file() else {}


def unbound_problems(case, root, entry, rust, expected=None):
    """Mac の UTF-8 の unbound variable の 26 件。713 行は C で流した旧版と比べる(ISO-8859 系と同じ)。273 行は、C では値の読み方が変わって
    失敗しないので、同じ入力を同じ文字コードで流した基準の容器の旧版の結果(固定した期待)と比べる。"""
    line = mac_unbound_line(case)
    if entry.get('failed_line') != int(line):
        return [f'測った期待が、決まった {line} 行の unbound variable でない(測り直す): {entry.get("failed_line")}']
    problems = []
    if rust.returncode != MAC_UNBOUND_CODES[line] or rust.at_boundary:
        problems.append(f'旧版が {line} 行で落ちる件で、Rust が終了値 {MAC_UNBOUND_CODES[line]} で止まらない: {rust.returncode}')
    plain = entry.get('plain') if line == '713' else (load_unbound() if expected is None else expected).get(case.name)
    if not plain:
        return problems + [f'{line} 行の件の、比べる相手の結果が無い']
    old = side_from_fixed(entry, root, rust)
    return problems + compare_sides(case, root, old, dataclasses.replace(rust, prompt=digest(rust.prompt, root)) if line == '273' else rust,
                                    None, side_from_fixed(plain, root, rust), measured=True)


def unbound_entries(old):
    """基準の容器の旧版の結果から、273 行の件の固定した期待を作る。"""
    return {name: old[MAC_UNBOUND_SAME.get(name, name)] for name in MAC_ADMITTED['unbound']['273']}


def check_unbound_fixed(old):
    """固定した期待が、いまの旧版の結果と同じこと。"""
    names = {MAC_UNBOUND_SAME.get(name, name) for name in MAC_ADMITTED['unbound']['273']}
    if names - set(old):
        return [f'273 行の件の旧版の結果を集められない: {sorted(names - set(old))[:4]}']
    now = unbound_entries(old)
    wrong = sorted(name for name in {*now, *load_unbound()} if now.get(name) != load_unbound().get(name))
    wrong += [name for name, entry in now.items() if not isinstance(entry, dict) or entry['returncode'] != CODESET_CODE]
    return [f'Mac の 273 行の件の固定した期待が、いまの旧版の結果と違う: {wrong[:4]}'] if wrong else []


# ---- Mac の EUC-JP(旧版が動かない) ----

MAC_EUC = base.bash_text.MAC_STOPPED       # Rust の止まる文に出る、データの名前
SYNTAX_ERROR = FIXED_NAME + b": line 437: syntax error near unexpected token `('\n"
SYNTAX_LINES = tuple(FIXED_NAME + b': ' + text.encode('euc_jp') for text in (
    "line 437: syntax error near unexpected token `('\n", "行 437: syntax error near unexpected token `('\n",
    "行 437: 予期しないトークン `(' 周辺に構文エラーがあります\n"))
EUC_USAGE_OLD = ('ERROR [usage] --runner に値が必要です\nsed: RE error: illegal byte sequence\nERROR [internal] 予期しない失敗(終了コード 1・行 290)\n').encode()
EUC_USAGE_RUST = 2       # 2026-12-27 に Mac の x86_64 と arm64 で実測


def mac_syntax_error(case, side):
    """Mac の EUC-JP で、旧版の bash が旧版のスクリプトを読めずに終わった形か(終了値 2・437 行の構文エラーだけ)。"""
    return (MAC_NAMES and mac_codeset(case) == 'EUC-JP' and side.returncode == 2 and not side.at_boundary and side.stdout == b'' and
            side.stderr.replace(str(OLD).encode() + b': ', FIXED_NAME + b': ') in SYNTAX_LINES)


def mac_euc_kind(case):
    """Mac の EUC-JP の件の扱い: 'stops'(旧版は 437 行の構文エラー)・'runs'(旧版が進む 7 件)・'usage'(使い方の 2 件)・'early'(旧版が 437 行
    より前に止まる件)。EUC-JP でなければ None。`runs` と `usage` は質問16 で認めた組(外すときは、名前の一覧と、この 2 つの行を消す)。"""
    if not MAC_NAMES or mac_codeset(case) != 'EUC-JP':
        return None
    for kind, names in (('runs', MAC_ADMITTED['euc_runs']), ('usage', MAC_ADMITTED['euc_usage']), ('early', MAC_ADMITTED['euc_early'])):
        if case.name in names:
            return kind
    return 'stops'


def euc_old_problems(case, old):
    """Mac の EUC-JP の旧版が、決まった終わり方をしたこと。"""
    kind = mac_euc_kind(case)
    broken = mac_syntax_error(case, old)
    if kind == 'stops' and not broken:
        return [f'EUC-JP の旧版が、437 行の構文エラー(終了値 2)で終わらない: {old.returncode}・{old.stderr[-200:]!r}']
    if kind in ('runs', 'usage', 'early') and broken:
        return [f'437 行の構文エラーにならないはずの件({kind})が、構文エラーで終わった']
    if kind == 'runs' and (old.returncode != MAC_ADMITTED['euc_runs'][case.name] or old.at_boundary):
        return [f'EUC-JP でも旧版が進む件の終了値が、実測の {MAC_ADMITTED["euc_runs"][case.name]} と違う: {old.returncode}']
    if kind == 'usage' and (old.returncode, old.stdout, old.stderr) != (CODESET_CODE, b'', EUC_USAGE_OLD):
        return [f'EUC-JP の使い方の件の旧版が、実測(sed の失敗で終了値 20)と違う: {old.returncode}・{old.stderr[-200:]!r}']
    return []


def euc_problems(case, root, entry, rust):
    """Mac の EUC-JP の件(`early` のほか)。旧版は決まった終わり方と、Rust は固定した期待と比べる。"""
    kind, old = mac_euc_kind(case), side_from_fixed(entry, root, rust)
    problems = euc_old_problems(case, old)
    if kind == 'stops' and (entry['tree'] or entry['marks']):
        problems.append(f'構文エラーで終わった旧版が、木を変えたか、止め所に届いた: {entry["tree"]!r:.200}・{entry["marks"]}')
    if kind == 'usage':
        want = 'ERROR [usage] --runner に値が必要です\n'.encode() + USAGE
        problems += list(rust.masked.problems) + base.tree_problems('ファイルの残り', rust.masked.initial, rust.masked.tree)
        if (rust.returncode, rust.stdout, rust.stderr) != (EUC_USAGE_RUST, b'', want) or rust.timed_out or rust.records or rust.prompt is not None:
            problems.append(f'EUC-JP の使い方の件の Rust が、固定した期待(終了値 {EUC_USAGE_RUST} と使い方の文)と違う: {rust.returncode}・{rust.stderr[:200]!r}')
        return problems
    if rust.returncode in (0, BOUNDARY) or rust.at_boundary:
        problems.append(f'EUC-JP で Rust が進んだ: 終了値 {rust.returncode}')
    return problems + fixed_problems(dataclasses.replace(case, fixed=MAC_EUC), root, rust)


# ---- Mac の旧版の bash の行を、決まった形だけ英語へ戻す ----
#
# Mac の bash は gettext の訳を出す(言語の設定・LANGUAGE・LC_ALL による)。翻訳ファイルは Mac に無いことがあるので、実測した形だけを表に持つ。
# 表に無い訳は、いままでどおり不合格になる。違うのは字面だけ(終了値・標準出力・ログ・木は、ほかの件と同じように比べる)。
# 訳のデータの有無は、その機械に Homebrew の bash が在るかなどで変わる(在る Mac と無い Mac の両方を実測した)。測るときに有無を確かめ、
# 在れば一覧の 33 件の全部で訳が出ること、無ければ 1 件も出ないことを求める。有無は、測った期待と一緒に書く。
SETLOCALE_LINE = rb'(setlocale: LC_ALL: cannot change locale \([^\n]*)$'
NUL_LINE = FIXED_NAME + b': line 817: warning: command substitution: ignored null byte in input'
MAC_LINES = tuple((re.compile(pattern, re.M), text) for pattern, text in (
    ('^bash: 警告: '.encode() + SETLOCALE_LINE, rb'bash: warning: \1'),
    (b'^' + re.escape(FIXED_NAME) + ': (?:行|line) (243|246): 警告: '.encode() + SETLOCALE_LINE, FIXED_NAME + rb': line \1: warning: \2'),
    (b'^' + re.escape(FIXED_NAME) + b': (347|780) (?:' + '行'.encode() + b'|' + '行'.encode('euc_jp') + b'): ', FIXED_NAME + rb': line \1: '),
    (b'^' + re.escape(FIXED_NAME) + b': ligne (347|780) : ', FIXED_NAME + rb': line \1: '),
    (b'^' + re.escape(FIXED_NAME) + ': 行 817: 警告: コマンド代入: 入力のヌルバイトを無視しました$'.encode(), NUL_LINE),
    (b'^' + re.escape(FIXED_NAME) + ': ligne 817: avertissement :substitution de commande: octet nul ignoré en entrée$'.encode(), NUL_LINE)))
DESCRIPTOR = (b'cannot change locale (C.utf8): Bad file descriptor\n', b'cannot change locale (C.utf8): No such file or directory\n')


TRANSLATIONS = {}   # 'found': 旧版を測った bash に、訳のデータが在ったか(測るときは probe_translations、比べるときは測った期待から入れる)


def probe_translations():
    """Mac の BASH が訳のデータを使えるか。同じ失敗の文を、C と ja_JP.UTF-8 で出して比べる。Linux(模擬)では、訳は base.Back が戻すので見ない。"""
    if not MAC_NAMES:
        return False
    texts = []
    for name in ('C', 'ja_JP.UTF-8'):
        done = subprocess.run([BASH, '-c', '[ x -eq 1 ]'], env={'PATH': '/usr/bin:/bin', 'LC_ALL': name}, capture_output=True, timeout=30)
        if done.returncode != 2 or not done.stderr.endswith(b'\n') or done.stderr.count(b'\n') != 1 or b'setlocale' in done.stderr:
            raise Mismatch(f'訳のデータの有無を確かめられない({name}): {done.returncode}・{done.stderr[:200]!r}')
        texts.append(done.stderr)
    return texts[0] != texts[1]


def translated_here(case):
    """旧版の bash の行が訳で出るはずの件か。"""
    if case.name not in MAC_ADMITTED['translated']:
        return False
    if not isinstance(TRANSLATIONS.get('found'), bool):
        raise Mismatch('旧版を測った bash に、訳のデータが在ったかが分からない(測り直す)')
    return TRANSLATIONS['found']


def mac_english(case, stderr):
    """Mac の旧版の stderr を、決まった形だけ英語の文へ戻す。戻す件は名前で固定し、ほかの件で戻るか、訳のデータが在るのに固定した件で
    戻らないか、無いのに戻れば Mismatch。"""
    text = stderr.replace(str(OLD).encode() + b': ', FIXED_NAME + b': ')
    english = text
    for pattern, shown in MAC_LINES:
        english = pattern.sub(shown, english)
    if (english != text) != translated_here(case):
        raise Mismatch(f'bash の行が訳で出る件の固定と違う(訳 {english != text}): {text[:300]!r}')
    # 末尾の errno の文だけの差(旧版 Bad file descriptor・Rust No such file or directory)。
    if (DESCRIPTOR[0] in english) != (case.name in MAC_ADMITTED['descriptor']):
        raise Mismatch(f'C.utf8 の警告の末尾の文が違う件の固定と違う: {english[:300]!r}')
    return english.replace(*DESCRIPTOR)


CD_LINE = re.compile(rb'^review-agent\.sh: line 787: cd: [^\n]*\n', re.M)


def iso_text(own, plain):
    """ISO-8859 系の失敗のときの、期待する stderr。787 行の `cd` の失敗の行は、名前の表し方が文字コードで決まるので ISO-8859 の
    旧版(own)の行、残りは C の旧版(plain)。own が失敗の行までに書いた分は、この期待の頭と全バイトで同じであること。"""
    found = UNBOUND.search(own)
    if not found:
        raise Mismatch('ISO-8859 系の失敗の行が無い')
    before = own[:found.start()]
    lines, others = CD_LINE.findall(before), CD_LINE.findall(plain)
    if len(lines) != len(others) or len(lines) > 1:
        raise Mismatch(f'787 行の cd の行の数が違う: ISO-8859 {len(lines)}・C {len(others)}')
    want = plain.replace(others[0], lines[0], 1) if lines else plain
    if not want.startswith(before):
        raise Mismatch(base.diff_text('ISO-8859 の旧版が失敗の前に書いた stderr と、C の旧版', before, want))
    return want


# 旧版の文に 0x01 が混ざる件(TCVN5712-1 の 443 行より前。管理担当の決定 2026-12-26。件数は 7 で固定)。
SOH_CASES = tuple(f'動かさない文字コード/tcvn-443行より前[{label}]' for label in (
    '値なし', '不明な引数', 'runnerなし', '時間', '既定表+command', 'flagなし', '既存の--log-file'))
# そのうち、使い方の文も違う 2 件。旧版の 290 行の sed は、TCVN5712-1 では番兵の行を見つけられず、2 行目から最後の行の手前までを
# 出す。Rust は決まった使い方の文を出す(件数は 2 で固定)。残りの 5 件の違いは 0x01 の有無だけ。
WHOLE_USAGE_CASES = tuple(f'動かさない文字コード/tcvn-443行より前[{label}]' for label in ('値なし', '不明な引数'))


def without_soh(case, text, problems):
    """SOH_CASES の旧版の stderr から 0x01 だけを除く。ほかのケースでは何もしない。"""
    if case.name not in SOH_CASES:
        return text
    if bash_codeset(case) != 'TCVN5712-1':
        problems.append(f'0x01 を除くケースの文字コードが TCVN5712-1 でない: {bash_codeset(case)}')
        return text
    if b'\x01' not in text:
        problems.append('旧版の stderr に 0x01 が無い(認めた差の前提が成り立たない)')
    return whole_usage(case, text.replace(b'\x01', b''), problems)


def whole_usage(case, text, problems):
    """WHOLE_USAGE_CASES の旧版の stderr が「ERROR の 1 行 + スクリプトの 2 行目から最後の行の手前まで」と全バイトで同じことを
    確かめ、Rust に求める全バイト(同じ ERROR の行 + 決まった使い方の文)を返す。ほかのケースでは何もしない。"""
    if case.name not in WHOLE_USAGE_CASES:
        return text
    first, _, rest = text.partition(b'\n')
    if not first.startswith(b'ERROR [usage] ') or rest != b''.join(OLD.read_bytes().splitlines(True)[1:-1]):
        problems.append('旧版の stderr が「ERROR の 1 行 + スクリプトの 2 行目から最後の行の手前まで」でない(認めた差の前提が成り立たない)')
        return text
    return first + b'\n' + USAGE


def in_c_locale(case):
    """同じ入力を C の地域設定で流すケース。"""
    env = {name: value for name, value in (case.env or {}).items() if name not in (*LOCALE_VARIABLES, 'LOCPATH')}
    return dataclasses.replace(case, env={**env, 'LC_ALL': 'C'})


def error_codeset(case):
    """旧版の bash の行の訳を UTF-8 へ戻すための文字コード。"""
    return 'EUC-JP' if used_codeset(case) == 'EUC-JP' else 'UTF-8'


def old_text(case, side):
    if mac_syntax_error(case, side):
        return SYNTAX_ERROR
    if MAC_NAMES:
        return base.normalize_old(mac_english(case, side.masked.stderr), error_codeset(case))
    return base.usage_order(case, base.normalize_old(side.masked.stderr, error_codeset(case)), USAGE)


def compare_prompts(old, rust):
    """853 行へ届いた旧版の本文と、Rust の本文を全バイトで比べる。"""
    if old is None and rust is None:
        return []
    if rust is None:
        return ['Rust の組み立てた本文の写しが無い(旧版は 853 行へ届いた)']
    if old is None:
        return ['Rust だけが組み立てた本文を書いた(旧版は 853 行へ届いていない)']
    if isinstance(old, dict) and old != rust:   # Mac の固定期待は、本文の長さと sha256 だけを持つ
        return [f'組み立てた本文が違う: 旧版 {old}・Rust {rust}']
    return [] if old == rust else [base.diff_text(f'組み立てた本文(旧版 {len(old)}・Rust {len(rust)} バイト)', old, rust)]


def compare_sides(case, root, old, rust, reference=None, plain=None, measured=False):
    """問題の一覧を返す(空なら一致)。reference は、途中で切れる出力の決定の、stderr が切れない旧版。plain は、
    ISO-8859 系の失敗のときの、同じ入力を C で流した旧版(終了値・stdout・stderr・木をこちらと比べる)。"""
    problems = []
    if any(side.timed_out for side in (old, rust, reference, plain) if side):
        return [f'時間切れ(旧版 {old.timed_out}・Rust {rust.timed_out})']
    for label, side in (('旧版', old), ('Rust', rust), ('C の旧版', plain)):
        if side is not None:
            if side.masked is None:
                side.masked = mask_side(case, root, side)
            problems += [f'{label}: {p}' for p in side.masked.problems]
    result = plain or old
    old_err = old_text(in_c_locale(case) if plain else case, result)
    if plain is not None:
        old_err = iso_text(old_text(case, old), old_err)
    old_err = without_soh(case, old_err, problems)
    expected_code = result.returncode
    if reference is not None:
        full = old_text(case, reference)
        if len(full) <= case.fsize:
            old_err, expected_code = full, reference.returncode
        else:
            old_err = full[:case.fsize]
    rust_err = rust.masked.stderr
    old_tree = result.masked.tree
    if result.at_boundary != rust.at_boundary:
        problems.append(f'境界に届いたか: 旧版 {result.at_boundary}・Rust {rust.at_boundary}'
                        f'(終了値 旧版 {result.returncode}・Rust {rust.returncode}・stderr {rust_err[-300:]!r})')
    elif rust.at_boundary:
        if not getattr(result, 'from_fixed', False):
            old_tree = without_temporary(old_tree, known_runner(case), problems)
        if rust.returncode != BOUNDARY:
            problems.append(f'境界の後の Rust の終了値が {BOUNDARY} でない: {rust.returncode}')
        before, line = split_boundary(rust_err, BOUNDARY_LINE)
        if line != BOUNDARY_LINE and case.fsize is None and case.stderr in ('file', 'pipe'):
            problems.append(f'境界の行が違う: {line!r}')
        if before != old_err:
            problems.append(base.diff_text('stderr(境界の行の前)', old_err, before))
        changed = after_boundary(rust.masked.tree, rust.masked.final)
        if changed:
            problems.append(f'境界の後に、Rust が木を変えた: {changed[:8]}')
    else:
        if rust.returncode == BOUNDARY:
            problems.append('境界に届かずに、Rust が終了値 99 で終わった')
        if expected_code != rust.returncode:
            problems.append(f'終了値: 旧版 {expected_code}・Rust {rust.returncode}')
        if old_err != rust_err:
            problems.append(base.diff_text('stderr', old_err, rust_err))
    if result.masked.stdout != rust.masked.stdout:
        problems.append(base.diff_text('stdout', result.masked.stdout, rust.masked.stdout))
    problems += base.tree_problems('ファイルの残り', old_tree, rust.masked.tree, rust, result)
    problems += compare_prompts(getattr(result, 'prompt', None), rust.prompt)
    if case.stop:
        want = f'stop-{case.point}'
        for label, side in (('旧版', old), ('Rust', rust)):
            if [m for m in side.marks if m != 'stop-boundary'] != [want]:
                problems.append(f'止めた地点が違う: 期待 {want}・{label} {side.marks}')
        problems += base.stopped_argv(case, root, old) if not measured else []
        trees = [getattr(side.masked, 'stop_tree', None) for side in (old, rust)]
        if None not in trees:
            problems += base.tree_problems('止めた時の木', *trees)
    problems += premise_problems(case, root, old)
    if case.expect is not None:
        for label, side in (('旧版', result), ('Rust', rust)):
            problems += [f'{label}: {problem}' for problem in case.expect(side, root, side is result)]
    compare_records(case, root, old, rust, problems, measured)
    return problems


def premise_problems(case, root, old):
    """ケースの前提(旧版が決まった所まで進んだこと)。"""
    return [f'旧版が {tool} まで進まなかった(ケースの前提が成り立たない)' for tool in case.needs
            if not old.records.get(tool) and not getattr(old, 'from_fixed', False)]


def compare_old(case, root, first, second):
    """旧版どうしの比較(Rust の無い自己検査)。同じ入力で同じ結果になり、比べる前提が成り立つこと。"""
    problems = []
    if first.timed_out or second.timed_out:
        return ['時間切れ(旧版)']
    problems += [f'旧版: {p}' for side in (first, second) for p in side.masked.problems]
    iso_failure(case, first) if UNBOUND.search(first.stderr) or mac_unbound_line(case) else old_text(case, first)
    # Mac の EUC-JP の旧版は 437 行で終わるので、その後の止め所・前提・期待には届かない。
    broken = mac_syntax_error(case, first)
    for key in ('returncode', 'marks', 'at_boundary', 'prompt'):
        if getattr(first, key) != getattr(second, key) and not (key == 'returncode' and first.at_boundary):
            problems.append(f'旧版の {key} が 2 回で違う: {getattr(first, key)!r:.200}・{getattr(second, key)!r:.200}')
    for key in ('stdout', 'stderr'):
        one, two = (getattr(side.masked, key) for side in (first, second))
        if key == 'stderr':
            one, two = (base.usage_order(case, text, USAGE) for text in (one, two))
        if one != two:
            problems.append(base.diff_text(f'旧版の {key}(2 回)', one, two))
    trees = [side.masked.tree for side in (first, second)]
    if first.at_boundary and second.at_boundary:
        trees = [without_temporary(tree, known_runner(case), problems) for tree in trees]
    problems += base.tree_problems('旧版の木(2 回)', *trees)
    if broken:
        return problems + ([] if tree_changes(first) == {} and not first.marks else ['構文エラーで終わった旧版が、木を変えたか、止め所に届いた'])
    if case.stop:
        want = f'stop-{case.point}'
        if [m for m in first.marks if m != 'stop-boundary'] != [want]:
            problems.append(f'止めた地点が違う: 期待 {want}・旧版 {first.marks}')
        problems += base.stopped_argv(case, root, first)
        if first.masked.stop_tree is not None and second.masked.stop_tree is not None:
            problems += base.tree_problems('旧版の止めた時の木(2 回)', first.masked.stop_tree, second.masked.stop_tree)
    problems += old_record_problems(case, root, first) + premise_problems(case, root, first)
    counts = [{tool: sorted((r.get('point'), r['argv'], env_parts(r['env'])[0]) for r in items)
               for tool, items in side.records.items()} for side in (first, second)]
    if counts[0] != counts[1]:
        problems.append(f'旧版の道具の起動が 2 回で違う: {[t for t in counts[0] if counts[0][t] != counts[1].get(t)]}')
    # Mac の UTF-8 の 273 行の件は、期待(終了値 20 など)の所より前に落ちる。落ち方は iso_failure が確かめた。期待は、固定した旧版の結果と
    # Rust に当てる(unbound_problems)。
    if case.expect is not None and mac_unbound_line(case) != '273':
        problems += [f'旧版: {problem}' for problem in case.expect(first, root, True)]
    return problems


def supported(codeset):
    return codeset in SUPPORTED or codeset.startswith('ISO-8859-')


def codeset_line(name):
    return (f"ERROR [codeset] この地域設定の文字コード '{name}' では動かない。UTF-8 の地域設定を付けて実行する"
            '(例: LC_ALL=C.UTF-8。Mac は LC_ALL=en_US.UTF-8)\n').encode()


def fixed_problems(case, root, rust):
    """動かさない文字コード: 443 行の所で、決まった 1 行と終了値 20 で止まり、何も書かず、何も起動しない。"""
    problems = list(rust.masked.problems)
    if rust.timed_out:
        return ['時間切れ(Rust)']
    if rust.returncode != CODESET_CODE:
        problems.append(f'終了値が {CODESET_CODE} でない: {rust.returncode}')
    # 壊れたデータでは、名前の代わりに、データが使えないことを知らせる決まった文で止まる(文は bash の文字の読み方の比較と同じ値)。
    line = base.bash_text.UNUSABLE_TEXT.encode() if case.fixed == 'broken' else codeset_line(case.fixed)
    shown, name = rust.stderr, locale_values(case)['LC_ALL']
    # 旧版の setlocale は失敗して C になるが、Rust は止まる件(フォルダの形の zh_CN.foo と、壊れたデータ)。旧版と同じ起動時の警告は
    # 在ってもよい。
    refused = case.fixed == 'broken' or (locale_values(case)['LOCPATH'], name) == ('@LOCDIR', 'zh_CN.foo')
    if refused:
        shown = shown.removeprefix(f'bash: warning: setlocale: LC_ALL: cannot change locale ({name})\n'.encode())
    if shown != line:
        problems.append(base.diff_text('stderr', line, shown))
    if rust.stdout:
        problems.append(f'stdout が空でない: {rust.stdout[:200]!r}')
    problems += base.tree_problems('ファイルの残り', rust.masked.initial, rust.masked.tree)
    # 443 行より前の 373・374 行(--log-file があるとき)だけは、道具を 1 回ずつ起動してよい。
    early = {'dirname': 1, 'basename': 1} if last_value(case.args, b'--log-file') else {}
    launched = {tool: len(items) for tool, items in rust.records.items()}
    if (launched != early and not (refused and not launched)) or rust.prompt is not None or rust.at_boundary:
        problems.append(f'止まる前に先へ進んだ: 道具 {launched}・本文 {rust.prompt is not None}')
    # その 1 回ずつは、旧版の 373・374 行と同じ argv(`dirname "$LOG_FILE"`・`basename "$LOG_FILE"`)と、起動した場所。
    for tool in early if launched == early else ():
        record, want = rust.records[tool][0], [b(tool), expand(last_value(case.args, b'--log-file'), root)]
        place = os.path.realpath(root / case.cwd).encode()
        if record['argv'] != want or record.get('cwd') != place:
            problems.append(f'止まる前の {tool} の argv か場所が違う: 期待 {want!r} {place!r}・Rust {record["argv"]!r} {record.get("cwd")!r}')
    return problems


# UTF-8 の、1 バイトで切れた字と逆斜線の並び。旧版は初期化していないメモリを読むと推測され、`--log-file` のフォルダと起動コマンドの表示が
# 渡した値と違う物になる(終わらない並びも、起動のたびに変わる並びもある。管理担当の決定 2026-12-26)。旧版と比べず、Rust が渡された値を
# そのまま使うことを、固定した期待で確かめる。外すのは、測って差が出た形だけ(記録は backslash_measured.json)。
CUT_LEAD = {'UTF-8': rb'[\xc2-\xf4]', 'EUC-JP': rb'[\x8e\x8f\xa1-\xfe]'}
CUT_BETWEEN = {key: re.compile(rb'\\' + lead + rb'\\') for key, lead in CUT_LEAD.items()}             # 逆斜線 + 切れた字 + 逆斜線
CUT_FIRST = {key: re.compile(rb'/' + lead + rb'\\[^/]*/') for key, lead in CUT_LEAD.items()}         # 最後でない階層の名前の頭の、切れた字 + 逆斜線
CUT_CHECK = '/逆斜線と切れた字のログの確かめ['
TOKEN = b'QZA'         # 期待を作るときに、並びの代わりに旧版へ渡す普通の語
MEASURE_LIMIT = 20     # 旧版の実測の 1 回の上限(秒)
OLD_LIMITS = 'ulimit -S -t 5; ulimit -H -t 10; ulimit -v 1048576 2>/dev/null; ulimit -f 32768; exec "$@"'   # 秒・KiB・512 バイト
OLD_LIMIT_CODES = {sign for number in (signal.SIGXCPU, signal.SIGXFSZ, signal.SIGKILL) for sign in (-number, 128 + number)}
OLD_LIMIT_TEXT = (b'cannot allocate', b'CPU time limit', b'File size limit', b'Cputime limit', b'Filesize limit')


def crosses_twice(value, codeset):
    """1 字が逆斜線を 2 回以上またぎ、旧版の値が決まらない形か。旧版は値を逆斜線で区切って字に直し、途中で切れた字を次の区切りへ持ち越す。
    持ち越したバイトに次の区切りの全部を足しても字が終わらず、その直後が逆斜線のとき、足したバイトを忘れて(持ち越しは足す前のまま)先へ進む。
    そのまま最後まで全部が字になれば、でたらめな値が使われる。どこかで不正になるか、最後の字が切れていれば、旧版は渡した値をそのまま使うので
    当たらない(`78 E3 5C 81 5C 82` など。2026-12-26 の実測)。持ち越しの無い `5C E3 81 5C` も当たらない。"""
    parts, carried, twice = value.split(b'\\'), b'', False
    for index, part in enumerate(parts):
        if not part:
            continue
        decoder = codecs.getincrementaldecoder(codeset)()
        try:
            decoder.decode(carried + part)
        except UnicodeDecodeError:
            return False
        rest = decoder.getstate()[0]    # 途中で切れた字のバイト
        if carried and rest == carried + part and index + 1 < len(parts):
            twice = True
        else:
            carried = rest
    return twice and not carried


def cut_backslash(case):
    """旧版との比較から外す並びか。見るのは、起動コマンドの表示(`--command`・`--readonly-flag`。UTF-8 だけ)と、ログの置き場(`--log-file` の
    フォルダ。相対なら、起動した場所の名前も)だけ。"""
    codeset = bash_codeset(case)
    if codeset not in CUT_LEAD:
        return False
    if codeset == 'UTF-8':
        shown = [last_value(case.args, name) or b'' for name in (b'--command', b'--readonly-flag')]
        if any(CUT_BETWEEN[codeset].search(value) or crosses_twice(value, codeset) for value in shown):
            return True
    log = last_value(case.args, b'--log-file')
    if not log:
        return False
    place = log.rpartition(b'/')[0] or b'.'
    if not log.startswith((b'/', b'@R/')):
        place = b'/' + os.fsencode(case.cwd) + b'/' + place
    return bool(CUT_BETWEEN[codeset].search(place) or CUT_FIRST[codeset].search(place)) or crosses_twice(place, codeset)


CUT_ALONE = re.compile(rb'(?:^|\\)' + CUT_LEAD['UTF-8'] + rb'\\')      # 値の始まりか逆斜線の直後の、切れた字 + 逆斜線


def unfixed(value):
    """旧版が本文を探すときに、値の決まらない並びが在るか(UTF-8)。"""
    return bool(CUT_ALONE.search(value)) or crosses_twice(value, 'UTF-8')


def prompt_window(data):
    """旧版が既存のブロックを探す末尾の窓(826〜831 行。UTF-8。不正なバイトは 1 バイトを 1 字と数える)。"""
    text = data.replace(b'\0', b'').rstrip(b'\n').decode('utf-8', 'surrogateescape')
    return text[-(len(SCHEMA.decode('utf-8')) + 4096):]


def cut_prompt(case):
    """旧版との本文の比較から外す形か(管理担当の決定 2026-12-26。UTF-8 だけ): 値の決まらない並びが末尾の窓の中に在り、かつ、末尾に
    書式のブロックが既に付いている。ほかの本文は、旧版と全バイトで比べる。"""
    if bash_codeset(case) != 'UTF-8':
        return False
    data = getattr(case.setup, 'prompt', None) or b''
    if b'\\' not in data:
        return False
    window, block = prompt_window(data).rstrip(), SCHEMA.decode('utf-8')
    return window.endswith(block) and unfixed(window[:-len(block)].encode('utf-8', 'surrogateescape'))


def limit_problems(case, old):
    """上限を付けた旧版が、上限に当たったか(当たった件は合格にしない)。"""
    if case.bounded and not old.at_boundary and (old.timed_out or old.returncode in OLD_LIMIT_CODES or any(text in old.stderr for text in OLD_LIMIT_TEXT)):
        return [f'旧版が、時間・メモリ・ファイルの大きさの上限に当たった: 終了値 {old.returncode}・{old.stderr[-200:]!r}']
    return []


@functools.lru_cache(None)
def load_expected():
    return json.loads(BACKSLASH_EXPECTED.read_text(encoding='utf-8'))['cases'] if BACKSLASH_EXPECTED.is_file() else {}


def kept_outcome(case, root, side, legacy):
    """kept のケースの結果の全部: 終了値・stdout・stderr・変わった木(ログの場所と中身の sha256)・本文・境界に届いたか。
    境界に届いた側は、旧版だけの一時フォルダと、Rust だけの境界の行を外し、終了値の欄を「境界」にする。"""
    problems, code = [], side.returncode
    stderr, tree = old_text(case, side) if legacy else side.masked.stderr, side.masked.tree
    if side.at_boundary:
        if legacy:
            tree = without_temporary(tree, known_runner(case), problems)
        else:
            if code != BOUNDARY or not stderr.endswith(BOUNDARY_LINE):
                raise Mismatch(f'境界の終わり方が違う: {code}・{stderr[-200:]!r}')
            stderr = stderr[:-len(BOUNDARY_LINE)]
            if after_boundary(side.masked.tree, side.masked.final):
                raise Mismatch('境界の後に、Rust が木を変えた')
        code = '境界'
    if problems or side.masked.problems or side.timed_out:
        raise Mismatch(f'結果を期待と比べられない: {problems + side.masked.problems}')
    before = side.masked.initial
    return {'returncode': code, 'marks': [mark for mark in side.marks if mark != 'stop-boundary'], 'stdout': base.to_fixed_text(side.masked.stdout, root), 'stderr': base.to_fixed_text(stderr, root),
            'tree': {key: list(tree[key]) if key in tree else None for key in sorted({*before, *tree}) if before.get(key) != tree.get(key)},
            'prompt': digest(side.prompt, root),
            # Rust も道具を起動する地域設定(EUC-JP)では、その引数も同じこと。
            **({'tools': {tool: [[base.to_fixed_text(arg, root) for arg in record['argv'][1:]] for record in side.records.get(tool, [])]
                          for tool in ('dirname', 'basename')}} if tools_launched(case) else {})}


def kept_problems(case, root, rust, expected=None):
    """Rust の結果を、固定した期待と全部の欄で比べる。期待が無いケースは不合格。"""
    want = (load_expected() if expected is None else expected).get(case.name)
    if want is None:
        return ['固定した期待が無い(backslash_expected.json に足す)']
    if rust.timed_out:
        return ['時間切れ(Rust)']
    got = kept_outcome(case, root, rust, legacy=False)
    problems = [f'{key} が固定した期待と違う: 期待 {want.get(key)!r:.400}・Rust {got[key]!r:.400}' for key in got if got[key] != want.get(key)]
    allowed = ('dirname', 'basename') if tools_launched(case) else ()
    if any(rust.records.get(tool) for tool in TOOL_NAMES + ('runner',) if tool not in allowed):
        problems.append(f'Rust が道具を起動した: {sorted(rust.records)}')
    if case.expect is not None:
        problems += [f'Rust: {problem}' for problem in case.expect(rust, root, False)]
    return problems


CD_NAME = re.compile(rb'(: cd: )([^\n]*' + TOKEN + rb'[^\n:]*)(: )')


def back_to_raw(side, raw):
    """普通の語で流した旧版の結果の、語を並びへ戻す(「渡した値がそのまま使われる」の意味)。bash の cd の文は、表示できないバイトの在る
    名前を `$'…'` で引用するので、その形にする。"""
    def cd_line(match):
        name = match.group(2).replace(TOKEN, raw)
        shown = b''.join(b'\\%03o' % c if c >= 0x80 else b'\\\\' if c == 0x5c else bytes([c]) for c in name)
        return match.group(1) + b"$'" + shown + b"'" + match.group(3)
    def back(value):
        return value.replace(TOKEN, raw) if isinstance(value, bytes) else value.replace(TOKEN.decode(), os.fsdecode(raw)) if isinstance(value, str) else value

    def back_tree(tree):
        return tree and {back(key): (kind, mode, back(value)) for key, (kind, mode, value) in tree.items()}
    def back_records(records):
        return {tool: [{**item, 'argv': [back(arg) for arg in item['argv']]} for item in items] for tool, items in records.items()}
    return dataclasses.replace(side, stdout=back(side.stdout), stderr=back(CD_NAME.sub(cd_line, side.stderr)), prompt=back(side.prompt), masked=None, records=back_records(side.records),
                               **{name: back_tree(getattr(side, name)) for name in ('tree', 'initial', 'final', 'stop_tree')})


def mirror_problems(case, root, old, kept, expected=None):
    """普通の名前の旧版の結果が、並びの名前の件の固定した期待と、名前の所だけ違うこと(期待は Rust と照らす)。"""
    side = back_to_raw(old, kept.twin[1])
    side.masked = mask_side(kept, root, side)
    got = kept_outcome(kept, root, side, legacy=True)
    want = (load_expected() if expected is None else expected).get(kept.name) or {}
    return [f'{kept.name} の固定した期待が、普通の名前の旧版と違う: {key}: 期待 {want.get(key)!r:.300}・旧版 {got[key]!r:.300}'
            for key in got if got[key] != want.get(key)]


def launched(side, root):
    """旧版が起動したランナーの引数(境界の包みの記録)。"""
    return [[base.to_fixed_text(arg, root) for arg in record['argv'][1:]] for record in side.records.get('runner', [])]


def write_backslash(root, jobs, times=12):
    """期待と、旧版の実測の記録を書く。期待は、並びを普通の語に替えて旧版を流し、結果の中の語を元の並びへ戻して作る(Rust の出力は
    使わない)。記録には、旧版と比べる形(差が出なかった形)も入れる。"""
    expected, measured = {}, {}

    def one(item):
        index, case = item
        plain, raw = case.twin
        folder = root / 'backslash' / f'c{index}'
        try:
            side = back_to_raw(run_side(dataclasses.replace(plain, bounded=True), folder, legacy=True), raw)
            side.masked = mask_side(case, folder, side)
            want = kept_outcome(case, folder, side, legacy=True)
            if case.kept:
                expected[case.name] = want
                if case.expect is not None:
                    found = case.expect(side, folder, True)
                    if found:
                        raise Mismatch(f'普通の語の旧版が、ケースの期待と違う: {found}')
            if CUT_CHECK in case.name:
                return 1, []    # 場所の確かめの件は、期待だけを作る(形ごとの実測は、置き場所の件で行う)
            words = [[arg.replace(TOKEN.decode(), os.fsdecode(raw)) for arg in argv] for argv in launched(side, folder)]
            seen = {}
            for _ in range(times):
                begin = time.monotonic()
                side = run_side(dataclasses.replace(case, bounded=True), folder, legacy=True, limit=MEASURE_LIMIT)
                if limit_problems(dataclasses.replace(case, bounded=True), side):
                    result = {'result': f'終わらない(CPU 5 秒か {MEASURE_LIMIT} 秒か 1 GiB の上限で止めた)', 'returncode': side.returncode}
                    seconds = round(time.monotonic() - begin, 1)
                else:
                    seconds = None
                    try:
                        got = kept_outcome(case, folder, side, legacy=True)
                        result = {'result': '渡した値のとおり' if got == want else '違う'}
                        if got != want:
                            result['differs'] = [key for key in want if got[key] != want[key]]
                            result['returncode'] = got['returncode']
                            result['tree'] = sorted(got['tree'])
                            lines = set(want['stdout'].split('\n'))
                            result['stdout'] = [line for line in got['stdout'].split('\n') if line not in lines]
                            lines = set(want['stderr'].split('\n'))
                            result['stderr'] = [line[:300] for line in got['stderr'].split('\n') if line not in lines]
                    except Mismatch as error:
                        result = {'result': '違う', 'error': str(error)[:300]}
                    if launched(side, folder) != words:
                        result['launched'] = launched(side, folder)
                key = json.dumps(result, ensure_ascii=True, sort_keys=True)
                seen.setdefault(key, []).append(seconds)
            measured[case.name] = {'compared': not case.kept, 'kinds': len(seen), 'results': [
                {'times': len(seconds), **({'seconds': max(seconds)} if None not in seconds else {}), **json.loads(key)}
                for key, seconds in list(seen.items())[:4]]}
        except Mismatch as error:
            return 1, [f'{case.name}: {error}']
        finally:
            base.remove_root(folder)
        return 1, []

    count, problems = base.in_pool(one, [case for case in every_case() if case.twin], jobs)
    version = subprocess.run([BASH, '-c', 'printf %s "$BASH_VERSION"'], capture_output=True, timeout=30).stdout.decode()
    for path, data in zip(BACKSLASH_OUT, (
            {'about': '1 バイトで切れた字と逆斜線の並びの件の、Rust の期待。並びを普通の語に替えて流した旧版の結果の、語を元の並びへ戻した物'
                      '(渡した値がそのまま使われる結果)', 'cases': dict(sorted(expected.items()))},
            {'about': '同じ並びを旧版(review-agent.sh)で測った記録。比較には使わない(旧版の結果は毎回同じとは限らない)。compared は、差が出なかった'
                      'ので旧版と比べる件。results は初めの 4 種類まで', 'date': time.strftime('%Y-%m-%d'), 'bash': version, 'times': times,
             'limits': f'CPU 5 秒・{MEASURE_LIMIT} 秒・メモリ 1 GiB・ファイル 16 MiB', 'old_sha256': OLD_SHA256,
             'cases': dict(sorted(measured.items()))})):
        # 切れた字を代理の符号で持つので、ASCII だけで書く。
        Path(path).write_text(json.dumps(data, ensure_ascii=True, indent=1) + '\n', encoding='ascii')
    return count, problems


BACKSLASH_OUT = [None, None]


def line_offset(case, root):
    """ログの k 行目の先頭 + d バイトの位置(上限の無い旧版のログから。日時は長さが決まっている)。"""
    free = run_side(dataclasses.replace(case, fsize_line=None, fsize=None, ignore=(), stop=None), root, legacy=True)
    logs = [value[2] for value in free.tree.values() if isinstance(value[2], bytes) and value[2].startswith(base.LOG_LEAD)]
    if len(logs) != 1:
        raise AssertionError(f'上限の位置を決めるログが 1 つでない: {len(logs)}')
    lines = logs[0].split(b'\n')
    index, delta = case.fsize_line
    if index >= len(lines) or delta > len(lines[index]):
        raise AssertionError(f'ログに {index} 行目の {delta} バイト目が無い')
    return sum(len(line) + 1 for line in lines[:index]) + delta


def run_case(case, root):
    """旧版と Rust を流して比べる。(問題の一覧, 境界の印を受けたか, 旧版の側か None)。"""
    try:
        if case.fsize_line is not None:
            case = dataclasses.replace(case, fsize=line_offset(case, root))
        if case.alone:
            if OLD_ONLY:
                return [], False, None
            if case.kept:
                rust = run_side(case, root, legacy=False)
                return kept_problems(case, root, rust), rust.at_boundary, None
            return fixed_problems(case, root, run_side(case, root, legacy=False)), False, None
        old = run_side(case, root, legacy=True)
        if limit_problems(case, old):
            return limit_problems(case, old), False, old
        if OLD_ONLY:
            return compare_old(case, root, old, run_side(case, root, legacy=True)), old.at_boundary, old
        reference = plain = None
        if base.needs_reference(case, old):
            reference = run_side(dataclasses.replace(case, stderr='pipe'), root, legacy=True)
            if str(OLD).encode() not in reference.stderr:
                reference = None
        if iso_failure(case, old):
            plain = run_side(in_c_locale(case), root, legacy=True)
        rust = run_side(case, root, legacy=False)
        problems = compare_sides(case, root, old, rust, reference, plain)
        for kept in case.mirrors:
            problems += mirror_problems(case, root, old, kept)
        return problems, rust.at_boundary, old
    except Mismatch as error:
        return [str(error)], False, None
    except Exception:  # noqa: BLE001  比較器の誤りもケースの不合格として出す
        return [f'比較器の例外: {traceback.format_exc()[-1500:]}'], False, None
    finally:
        base.remove_root(root)


# ---- 群の部品 ----

P = '@R/p.md'
W = '@R/work'
VALID = ['--runner', 'codex', '--prompt-file', P, '--cwd', W]
D = VALID + ['--dry-run']
REVIEWS = 'work/.claude/reviews'
FIRST_LOG = base.FIRST_LOG
LONG = b'a' * 100001     # 上限を超えるプロンプト(ログを開いた後の die 12)
MODES = (0o333, 0o444, 0o555, 0o000, 0o755)
EUC = loc(LANG='eucjp')
BAD = 'xx_YY.UTF-8'
VARIABLES = (
    'RUNNER COMMAND_TMPL MODEL READONLY_FLAG_ARG READONLY_FLAG PROMPT_FILE CWD LOG_FILE PROBE_TIMEOUT RUN_TIMEOUT '
    'HELP_TIMEOUT KILL_GRACE MAX_PROMPT_BYTES DRY_RUN TARGETS CMD RO_TOKENS SCHEMA_BLOCK TMP_DIR LOG_FD_OPEN '
    'LOG_SWAP_NOTED LOG_EF_OK LOG_SWAP_PY CHILD_PID RAW_OUT PROBE_OUT PROBE_ERR MODEL_INFO_LOGGED DISP s i n b len '
    'PR_VAL PR_SRC re f line label mi_model mi_version code reason oe_code oe_line ln_rem ln_out ln_seg LEX PHYS_PWD '
    'LOG_DIR LOG_NAME LOG_NORM KNOWN TMPL CMD_SOURCE TIMEOUT_BIN kt_pid rt_secs rt_start rt_rc rt_pid rt_waited '
    'bc_prompt bc_placed bc_words bc_n bc_last w a t qc_out ri_n ri_m ri_i ri_j ri_hit ri_joined eb_i eb_n eb_tok eb_b '
    'os_sig os_code ol_path PIN_DIR PIN_LABEL pd_expect pd_rem pd_real pd_seg pd_child ORIG_PWD iter LOG_FILE_TRY '
    'PIN_BASE PIN_REL pf_acc pf_rem pf_real pf_seg PROMPT_TEXT SCHEMA_NOTE sb_win_len sb_win sb_head sb_off '
    'PROMPT_BYTES BIN EFF_BIN RESOLVED HOST_CLI').split()
# bash が子へ渡す値を決め直す名前・渡さない名前(比較の入力に使ってよいもの)。
BASH_SPECIAL = ('IFS', 'OPTIND', 'OPTERR', 'LINENO', 'BASH', 'BASH_VERSION', 'PPID', 'BASHPID', 'RANDOM', 'SRANDOM',
                'BASH_SUBSHELL', 'BASH_COMMAND', 'BASH_REMATCH', 'BASH_VERSINFO', 'HISTCMD', 'COMP_WORDBREAKS',
                'PS1', 'PS2', 'PS4', 'UID', 'EUID', 'GROUPS', 'SECONDS', 'TERM', 'TZ', '_')

swapped, move, link, write, folder, fifo, mode_of, remove_file, remove_folder, remove_tree = (
    base.swapped, base.move, base.link, base.write, base.folder, base.fifo, base.mode_of, base.remove_file,
    base.remove_folder, base.remove_tree)


def over(command='foo --ro', flag='--ro', *more, runner='x', prompt=P, dry=True, cwd=None):
    """表に無いランナー(上書き)の引数。command・flag が None なら渡さない。"""
    args = ['--runner', runner]
    args += [] if command is None else ['--command', command]
    args += [] if flag is None else ['--readonly-flag', flag]
    args += ['--prompt-file', prompt, *more]
    args += ['--cwd', cwd or W] if cwd or not dry else []
    return args + (['--dry-run'] if dry else [])


def with_prompt(prompt, *more, cwd=W):
    return ['--runner', 'codex', '--prompt-file', prompt, '--cwd', cwd, *more, '--dry-run']


class Group:
    """群の作り手。kw は、その群の全部のケースの既定の値。"""

    def __init__(self, name, **kw):
        self.name, self.kw, self.cases = name, kw, []

    def __call__(self, label, args=D, **kw):
        case = Case(self.name, label, args, **{**self.kw, **kw})
        codeset = bash_codeset(case)
        if not supported(codeset) and not getattr(self, 'early', False):
            case.fixed, case.measured = codeset, False
        elif cut_backslash(case) or cut_prompt(case):
            case.kept, case.measured = True, False
        self.cases.append(case)
        return case


def expect_code(code, *texts, absent=()):
    """終了値と、stderr に在る字面・無い木の頭(どちらの側でも)。"""
    def check(side, root, legacy):
        problems = [] if side.returncode == code else [f'終了値が {code} でない: {side.returncode}']
        problems += [f'stderr に {text!r} が無い: {side.stderr[-300:]!r}' for text in texts if b(text) not in side.stderr]
        problems += [f'{name} ができた' for name in absent
                     if any(key == name or key.startswith(name + '/') for key in side.masked.tree)]
        return problems
    return check


def expect_both(*checks):
    return lambda side, root, legacy: [problem for check in checks for problem in check(side, root, legacy)]


def expect_job_line(count):
    """job-working-directory の行(消えた cwd で PWD の無い起動。104 行の 1 行と、使い方を出すパイプ〈290 行〉の 1 行)。"""
    def check(side, root, legacy):
        found = side.stderr.count(b'job-working-directory: ')
        return [] if found == count else [f'job-working-directory の行が {count} 行でない: {found}']
    return check


def expect_dry_run(side, root, legacy):
    """完了条件 3: 終了値 0・stdout の 1 行・ログが 1 つ。"""
    problems = [] if side.returncode == 0 else [f'終了値が 0 でない: {side.returncode}']
    if side.stdout != 'foo --ro <プロンプト>\n'.encode():
        problems.append(f'stdout が決まった 1 行でない: {side.stdout!r}')
    logs = sorted(k for k in side.masked.tree if k.startswith('.claude/reviews/'))
    return problems + ([] if logs == ['.claude/reviews/reviewer-x-iter1.md'] else [f'ログが決まった 1 つでない: {logs}'])


def expect_boundary(side, root, legacy):
    """完了条件 7: 境界まで進む(Rust は終了値 99。ランナーを起動しない)。"""
    problems = [] if side.at_boundary else ['境界に届いていない']
    if not legacy:
        if side.returncode != BOUNDARY or not side.stderr.endswith(BOUNDARY_LINE):
            problems.append(f'境界の行と終了値 99 で終わっていない: {side.returncode} {side.stderr[-200:]!r}')
        if side.records.get('runner'):
            problems.append('Rust がランナーを起動した')
    return problems


def expect_log_line(line):
    """ログに、その 1 行がある(Mac の固定期待から作った側では見ない)。"""
    def check(side, root, legacy):
        logs = [v[2] for v in (side.tree or {}).values() if isinstance(v[2], bytes) and v[2].startswith(base.LOG_LEAD)]
        if not side.tree:
            return []
        return [] if len(logs) == 1 and b(line) in logs[0].split(b'\n') else [f'ログに {line!r} の行が無い']
    return check


def expect_shown(*words):
    """改行の後ろの語まで、起動コマンドの並びと同じ順に表示(stdout の 1 行)と記録(ログの 1 行)に出る。"""
    shown = b' '.join([*words, '<プロンプト>'.encode()])

    def check(side, root, legacy):
        found = [] if side.stdout == shown + b'\n' else [f'stdout が {shown!r} の 1 行でない: {side.stdout!r}']
        return found + expect_log_line('- 解決後のコマンド: `'.encode() + shown + b'`')(side, root, legacy)
    return check


NOTE_REMOVED = '- スキーマ指示: 入力末尾の既存ブロックを除去して付与'
NOTE_ADDED = '- スキーマ指示: 付与'


def expect_body(body, note):
    """組み立てた本文の全部のバイト(body の後ろに、空行と書式のブロックを 1 回)と、記録の語。"""
    want = body + b'\n\n' + SCHEMA

    def check(side, root, legacy):
        at = next((i for i, (one, other) in enumerate(zip(want, side.prompt or b'')) if one != other), min(len(want), len(side.prompt or b'')))
        found = [] if side.prompt == want else [f'本文が期待と違う({at} バイト目から): 期待 {want[at:at + 40]!r}・実際 {(side.prompt or b"")[at:at + 40]!r}']
        return found + expect_log_line(note)(side, root, legacy)
    return check


def expect_launch(*words):
    """境界で、旧版がその並びでランナーを起動しようとした(比べるのは、最後の本文の前まで)。Rust はランナーを起動しないので、記録の行だけを見る。"""
    line = '- 解決後のコマンド: `'.encode() + b' '.join([*words, '<プロンプト>'.encode()]) + b'`'

    def check(side, root, legacy):
        found = expect_boundary(side, root, legacy) + expect_log_line(line)(side, root, legacy)
        if legacy and not getattr(side, 'from_fixed', False):
            argvs = [item['argv'][:-1] for item in side.records.get('runner', [])]
            found += [] if argvs == [list(words)] else [f'旧版の起動の並びが {words!r} でない: {argvs!r}']
        return found
    return check


def expect_host_basename(count):
    """完了条件 10: 876 行の basename が 1 回起動し、コマンド置換の中の変数の呼出元の値が渡る。"""
    def check(side, root, legacy):
        items = [r for r in side.records.get('basename', []) if r.get('point') == b'bin-basename']
        if len(items) != count:
            return [f'判定の区間の basename の起動が {count} 回でない: {len(items)}']
        missing = [name for name in (b'eb_i', b'eb_tok') if name + b'=outer-' + name not in items[-1]['env']]
        return [f'876 行の basename に、呼出元の値が渡っていない: {missing}'] if missing else []
    return check


def script_file(*names, data=b'#!/bin/sh\nexit 0\n', mode=0o755, **kw):
    return layout(files={name: data for name in names}, modes={name: mode for name in names}, **kw)


# ---- 群 ----

def group_startup():
    add = Group('起動')
    tool = D + ['--log-file', 'l/x.md']     # EUC-JP では、Rust も dirname・basename を起動する(子の環境を照らす)
    for label, extra in (('PWDなし', {}), ('PWD在り', {'PWD': '@R/gone'})):
        for name, args, env in (('境界', VALID, {}), ('dry-run', D, {}), ('usage', ['--runner'], {}),
                                ('不明な引数', ['--zz'], {}), ('fail_usage', ['--runner', 'codex'], {}),
                                ('相対', with_prompt('p.md'), {}), ('--cwd省略', D[:4] + ['--dry-run'], {}),
                                ('--log-file', D + ['--log-file', '@R/o/x.md'], {}), ('LC_ALL', D, {'LC_ALL': 'xx_YY'}),
                                ('ja', D, {'LANG': '@{jautf8}'}), ('上書き', over(), {})):
            add(f'cwdが消えた[{label}]-{name}', args, cwd='GONE', env={**extra, **env},
                expect=expect_job_line(0 if extra else 2 if name in ('usage', '不明な引数') else 1))
    for label, pwd in (('同じ実体のsymlink', '@R/wlink'), ('/./を含む', '@R/./work'), ('違うフォルダ', '@R/home'),
                       ('相対', 'work'), ('末尾の/', '@R/work/'), ('//', '/@R/work'), ('空', '')):
        links = {'links': {'wlink': '@R/work'}}
        add(f'PWD[{label}]', VALID, env={'PWD': pwd}, setup=layout(**links))
        add(f'PWD[{label}]-省略したcwd', with_prompt(P)[:4] + ['--dry-run'], env={'PWD': pwd}, setup=layout(**links))
        add(f'PWD[{label}]-道具', tool, env={**EUC, 'PWD': pwd}, setup=layout(**links))
    for label, old in (('フォルダ', '@R/home'), ('フォルダでない', '@R/p.md'), ('相対', 'home'), ('空', '')):
        add(f'OLDPWD[{label}]-道具', tool, env={**EUC, 'OLDPWD': old})
    for level in ('0', '1', '998', '999', '1000', '-5', 'x', '  7  ', '99999999999'):
        add(f'SHLVL[{level}]', ['--runner'], env={'SHLVL': level})
        add(f'SHLVL[{level}]-道具', tool, env={**EUC, 'SHLVL': level}, needs=('dirname',))
    for label, level in (('7LF', '7\n'), ('999LF', '999\n'), ('7CR', '7\r'), ('LF7', '\n7')):
        add(f'SHLVL[{label}]-道具', tool, env={**EUC, 'SHLVL': level}, needs=('dirname',))
    for value in ('x', '99', '-1', '0', '1', '2'):
        add(f'BASH_XTRACEFD[{value}]', ['--runner'], env={'BASH_XTRACEFD': value})
    for value in ('30', '53', '4.0', 'x', '5.2', '51'):
        add(f'BASH_COMPAT[{value}]', ['--runner'], env={'BASH_COMPAT': value}, allowed_env=('BASH_COMPAT',))
    for name, value in (('LC_ALL', BAD), ('LANG', BAD), ('LC_CTYPE', 'xx_YY'), ('LC_MESSAGES', 'xx_YY'),
                        ('LC_ALL', 'a/b'), ('LC_ALL', '../x')):
        add(f'入っていない{name}[{value}]-usage', ['--runner'], env={name: value})
        add(f'入っていない{name}[{value}]-dry-run', D, env={name: value})
    add('POSIXLY_CORRECT', tool, env={**EUC, 'POSIXLY_CORRECT': 'y'}, allowed_env=('POSIXLY_CORRECT',))
    lead = [b'PATH=@OBS:/usr/bin:/bin', b'HOME=@R/home', b'TMPDIR=@R/tmp', b'LOCPATH=@LOC', b'LANG=@{eucjp}']
    add('同じ名前の二重', tool, raw_env=lead + [b'A=1', b'A=2', b'=x', b'noeq', b'a-b=3', b'HOME=@R/work'])
    add('bashの特別な変数', tool, raw_env=lead + [b(n) + b'=v-' + b(n) for n in BASH_SPECIAL])
    return add.cases


def group_arguments():
    add = Group('引数')
    for option in VALUE_OPTIONS:
        name = option.decode()
        add(f'値なし[{name}]', [name])
        add(f'値なし-後ろ[{name}]', D + [name])
        add(f'空[{name}]', VALID + [name, '', '--dry-run'])
        add(f'空だけ[{name}]', [name, ''])
    for value in ('--zz', 'x', '', '-', '--', '-c', '--runner=codex', '--dry-run=1', '-x\ny', '\x01'):
        add(f'不明[{value!r}]', [value])
        add(f'不明-後ろ[{value!r}]', D + [value])
    for value in ('-h', '--help'):
        add(f'使い方[{value}]', [value])
        add(f'使い方-後ろ[{value}]', D + [value])
        add(f'使い方-誤りの後[{value}]', ['--zz', value])
        add(f'使い方-値[{value}]', ['--runner', value])
    add('引数なし', [])
    add('--dry-runだけ', ['--dry-run'])
    add('--dry-runの二重', D + ['--dry-run'])
    for label, more in (('runner', ['--runner', 'foo']), ('model', ['--model', 'a', '--model', 'b']),
                        ('modelを空へ', ['--model', 'a', '--model', '']), ('prompt', ['--prompt-file', '@R/q.md']),
                        ('cwd', ['--cwd', '@R/home']), ('cwdを空へ', ['--cwd', '']),
                        ('時間', ['--probe-timeout', '3', '--probe-timeout', '4', '--run-timeout', '5', '--run-timeout', '6']),
                        ('log-file', ['--log-file', 'a.md', '--log-file', 'b.md'])):
        add(f'繰り返し[{label}]', VALID + more + ['--dry-run'], setup=layout(files={'q.md': b'other\n'}))
    add('繰り返し[command]', over(None, None, '--command', 'bar', '--command', 'foo --ro', '--readonly-flag', '--no',
                              '--readonly-flag', '--ro'))
    for label, values in (('1つ', ['a']), ('3つ', ['a', 'b', 'c']), ('空', ['']), ('空と値', ['', 'a', '']),
                          ('同じ値', ['a', 'a']), ('指定の形', ['--dry-run'])):
        add(f'--target[{label}]', D + [word for value in values for word in ('--target', value)])
    add('順の入れ替え', ['--dry-run', '--cwd', W, '--target', 'z', '--prompt-file', P, '--runner', 'codex'])
    return add.cases


def group_runner_model():
    add = Group('ランナーとモデル')
    for value in ('codex', 'gemini', 'cursor-agent', 'foo', 'Codex', 'codex ', ' codex', 'a/b', 'a b', '-x', '.', '..',
                  'é', 'a\nb', 'x' * 200, 'x' * 260, '*', '[a]', '_', "a'b", 'codex\n'):
        add(f'runner[{value[:20]!r}{len(value)}]', ['--runner', value, '--prompt-file', P, '--dry-run'],
            runners=('codex', 'foo', 'gemini', 'cursor-agent'))
        add(f'runner-上書き[{value[:20]!r}{len(value)}]', over(runner=value))
    for name in ('codex', 'gemini', 'cursor-agent'):
        for label, more in (('', []), ('-model', ['--model', 'm-1'])):
            add(f'既定表[{name}]{label}', ['--runner', name, '--prompt-file', P, '--cwd', W, *more, '--dry-run'],
                runners=('gemini', 'cursor-agent', 'codex'))
            add(f'既定表[{name}]{label}-境界', ['--runner', name, '--prompt-file', P, '--cwd', W, *more],
                runners=('gemini', 'cursor-agent', 'codex'), expect=expect_boundary)
    for value in ('gpt-5', '-m', '--model', 'a b', 'a\tb', 'é', 'a/b:c@d+e_f.g', '*', "a'b", '$(x)', 'a\n', '', 'x' * 300, '/', '+-'):
        add(f'model[{value[:20]!r}{len(value)}]', D + ['--model', value])
        add(f'model-上書き[{value[:20]!r}{len(value)}]', over('foo -m {model} --ro', '--ro', '--model', value))
    return add.cases


def group_override():
    add = Group('上書き')
    cases = {
        '完了条件6': ['--runner', 'codex', '--command', 'x', '--prompt-file', P, '--dry-run'],
        '完了条件6-境界の起動': VALID + ['--command', 'x'],
        '既定表+flag': D + ['--readonly-flag', '--ro'], '既定表+両方': D + ['--command', 'x', '--readonly-flag', '--ro'],
        '既定表+空のcommand': D + ['--command', ''], '既定表+空のflag': D + ['--readonly-flag', ''],
        '既定表+空白のcommand': D + ['--command', ' '], '既定表+空白のflag': D + ['--readonly-flag', ' '],
        '表に無い+commandなし': over(None), '表に無い+flagなし': over(flag=None), '表に無い+どちらも無い': over(None, None),
        '表に無い+空のcommand': over(''), '表に無い+空のflag': over(flag=''),
        '表に無い+flagなし-境界の起動': over(flag=None, dry=False),
    }
    for label, args in cases.items():
        known = label.startswith('完了条件6')
        add(label, args, expect=expect_code(2, "ERROR [usage] 既定表のランナー 'codex' には --command", absent=('work/.claude',))
            if known else None)
    for name in ('gemini', 'cursor-agent'):
        add(f'既定表[{name}]+flag', ['--runner', name, '--prompt-file', P, '--readonly-flag', 'x', '--dry-run'])
    for label, value in (('空白', ' '), ('空白とタブ', ' \t '), ('改行だけ', '\n'), ('改行で始まる', '\n--ro'), ('複数行', '--ro\nfoo'),
                         ('前後の空白', '  --ro\t'), ('CR', '--ro\r'), ('VT', '\v'), ('逆斜線', '\\--ro'), ('引用符', '"--ro"'),
                         ('glob', '*'), ('後ろの改行', '--ro\n\n')):
        add(f'flag[{label}]', over(flag=value))
        command = value.replace('--ro', 'foo --ro', 1)
        add(f'command[{label}]', over(command))
        add(f'command[{label}]-境界の起動', over(command, dry=False))
    for command in ('foo   --ro\t\tb', "foo --ro 'a b'", 'foo --ro $HOME `x` $(y)', 'foo --ro ~ *', 'foo --ro a\\ b', 'foo --ro \\'):
        add(f'語の分け方[{command!r}]', over(command))
    return add.cases


READ_LOCALES = ('C', 'cutf8', 'eucjp', 'iso1')
READ_VALUES = (
    ('切れた字+改行+語', b'\xe3\n--ro'), ('切れた字で終わる', b'--ro\xe3'), ('2行目だけ', b'a\n--ro'), ('切れた字が2つ', b'\xe3\xe3\n--ro'),
    ('ただの2行', b'--ro\nb'), ('2バイト切れた字', b'\xe3\x81\n--ro'), ('4バイトの切れた字', b'\xf0\x9f\n--ro'), ('C2', b'\xc2\n--ro'),
    ('E9', b'\xe9\n--ro'), ('A4', b'\xa4\n--ro'), ('8E', b'\x8e\n--ro'), ('8F A2', b'\x8f\xa2\n--ro'), ('8F A1', b'\x8f\xa1\n--ro'),
    ('FF', b'\xff\n--ro'), ('80', b'\x80\n--ro'), ('切れた字+空白', b'\xe3 --ro'), ('切れた字+タブ', b'\xe3\t--ro'),
    ('切れた字+逆斜線+改行', b'\xe3\\\n--ro'), ('正しい字+改行', 'あ\n--ro'.encode()), ('EUCの字+改行', b'\xa4\xa2\n--ro'),
    ('2行とも切れた字', b'\xe3\n\xe3\n--ro'), ('改行の後も切れた字', b'\xe3\n--ro\xe3'), ('2行目で終わる', b'\xe3\n--ro\nz'),
    ('切れた字だけ', b'\xe3'), ('F0だけ', b'--ro \xf0'), ('F5', b'\xf5\n--ro'), ('F7', b'\xf7\n--ro'),
    *((f'{lead:02X}', bytes([lead]) + b'\n--ro') for lead in range(0xf8, 0xff)),
    ('切れた字+01+空白', b'\xe3\x01 --ro'), ('切れた字+7F', b'\xc2\x7f--ro'), ('7F', b'\x7f'), ('01+空白', b'\x01 --ro'), ('切れた字+7F+改行', b'\xe3\x7f\n--ro'),
    ('切れた字+01+改行', b'\xe3\x01\n--ro'), ('切れた字+7F+空白', b'\xe3\x7f --ro'), ('後ろに7F', b'--ro\x7f'), ('後ろに01', b'--ro\x01'),
    ('01と7F', b'\x01\x7f --ro'), ('7Fが2つ', b'\x7f\x7f--ro'), ('01が2つ', b'\x01\x01 --ro'), ('切れた字+01+7F', b'\xe3\x01\x7f --ro'),
    ('EUCの切れた字+7F', b'\xa4\x7f--ro'), ('8F+01+空白', b'\x8f\x01 --ro'), ('語の中の01と7F', b'--\x01r\x7fo'),
    *((f'{lead:02X}-1字', bytes([lead]) + b'\x88\n--ro') for lead in range(0xf8, 0xfe)),
)


def random_read_values(count=200, seed=20261226):
    """値の読み方の、固定した種のランダムな値(NUL を含まない)。"""
    source = random.Random(seed)
    parts = [b'\n', b' ', b'\t', b'--ro', b'a', b'\\', b'\xe3', b'\xe3\x81', b'\xe3\x81\x82', b'\xa4', b'\xa4\xa2', b'\xa1\xa1',
             b'\x8f', b'\x8f\xb0', b'\x8e', b'\xf0', b'\xf4\x90', b'\xf8', b'\xfc', b'\xfd', b'\xff', b'\x80', b'\xe9', b'\xc2',
             b'\xc2\xa0', b'\xe3\x80\x80', b'\r', b'\n--ro', b'\x01', b'\x7f']
    return [b''.join(source.choice(parts) for _ in range(source.randint(1, 9))) for _ in range(count)]


def read_args(option, value):
    if option == 'command':
        return over(b'foo ' + value, '--ro')
    return over(b'foo --ro \xe3 --ro', value)


# 1 字が逆斜線を 2 回またぐ並び(前に普通の字 x を置く)。
TWICE_E3, TWICE_F0, TWICE_EUC = '78 E3 5C 81 5C 81 82', '78 F0 5C 9F 5C 9F 98 80', '78 8F 5C A2 5C A2 AF'
CUT_FORMS = {
    '5C E3 5C': b'\\\xe3\\', '5C E3 5C 5C': b'\\\xe3\\\\', '5C E3 5C 61': b'\\\xe3\\a', '5C C2 5C': b'\\\xc2\\', '5C F0 5C': b'\\\xf0\\',
    'E3 5C': b'\xe3\\', 'E3 5C 5C': b'\xe3\\\\', 'E3 5C 61': b'\xe3\\a', 'C2 5C': b'\xc2\\', 'F0 5C': b'\xf0\\', '61 E3 5C': b'a\xe3\\', '5C E3': b'\\\xe3',
    'E3 81 5C': b'\xe3\x81\\', '5C E3 81 5C': b'\\\xe3\x81\\', '5C F0 9F 5C': b'\\\xf0\x9f\\', '5C FF 5C': b'\\\xff\\',
    **{form: bytes.fromhex(form) for form in (TWICE_E3, TWICE_F0)}}


def cut_places():
    """並びを置く場所: 名前 → 並びから (引数, Case の欄) を作る関数。"""
    more = lambda name: {'setup': layout(dirs=(name,)), 'cwd': name}  # noqa: E731
    name = os.fsdecode
    return {
        '-command': lambda v: (over(b'foo --ro ' + v + b' {prompt}'), {}),
        '-command-境界の起動': lambda v: (over(b'foo --ro ' + v + b' {prompt}', dry=False), {}),
        '-flag': lambda v: (over(b'foo ' + v + b' {prompt}', v), {}),
        '-flag-境界の起動': lambda v: (over(b'foo ' + v + b' {prompt}', v, dry=False), {}),
        '-flagが違う語': lambda v: (over(b'foo ' + v + b'z {prompt}', v), {}),
        '---log-file-相対': lambda v: (D + ['--log-file', v + b'/x.md'], {}),
        '---log-file-名前の途中': lambda v: (D + ['--log-file', b'l' + v + b'/x.md'], {}),
        '---log-file-深い階層': lambda v: (D + ['--log-file', b'l/' + v + b'/m/x.md'], {}),
        '---log-file-外-深い階層': lambda v: (D + ['--log-file', b'@R/o/' + v + b'/m/x.md'], {}),
        '---log-file-絶対': lambda v: (D + ['--log-file', b'@R/work/' + v + b'/x.md'], {}),
        '---log-file-外': lambda v: (D + ['--log-file', b'@R/o/' + v + b'/x.md'], {}),
        '---log-file-ファイルの名前': lambda v: (D + ['--log-file', b'l/' + v + b'.md'], {}),
        '---log-file-境界の起動': lambda v: (VALID + ['--log-file', v + b'/x.md'], {}),
        '-起動の場所': lambda v: (D + ['--log-file', 'x.md'], more(name(v))),
        '-起動の場所-階層': lambda v: (D + ['--log-file', 'l/m/x.md'], more('w/' + name(v) + '/in')),
        '-起動の場所-絶対のログ': lambda v: (D + ['--log-file', b'@R/' + v + b'/x.md'], more(name(v))),
        '-起動の場所-外のログ': lambda v: (D + ['--log-file', '@R/o/x.md'], more(name(v))),
        '-起動の場所-既定名': lambda v: (D, more(name(v))),
    }


def cut_checks(depth):
    """並びの名前でも、普通の名前と同じに働くことを見る、ログの場所の確かめの全部: 名前 → (止める地点か None, 並びから引数と欄を作る関数)。
    depth は並びの場所: `v` は `--log-file v/x.md`、`v/m` は `--log-file v/m/x.md`、`起動の場所` は、起動した場所の名前が並びで `--log-file l/x.md`。"""
    checks = {}

    def paths(v):
        """(起動した場所, 起動した場所の中の置き場, 根からの置き場)。"""
        name = os.fsdecode(v)
        cwd, folder = (name, 'l') if depth == '起動の場所' else ('work', depth.replace('v', name))
        return cwd, folder, f'{cwd}/{folder}'

    def put(label, build, point=None, log=None, args=D):
        def make(v):
            cwd, inside, place = paths(v)
            kw = dict(build(place))
            swap = kw.pop('swap', None)
            kw['dirs'] = (*kw.get('dirs', ()), cwd)
            value = log(os.fsdecode(v), inside) if log else inside + '/x.md'
            return args + ['--log-file', os.fsencode(value)], {'cwd': cwd, 'setup': layout(**kw), **({'swap': swap} if swap else {})}
        checks[label] = point, make
    entries = {'通常ファイル': lambda at: {'files': {at: b'keep'}}, 'symlink': lambda at: {'links': {at: '@R/p.md'}},
               '先の無いsymlink': lambda at: {'links': {at: '@R/none'}}, '/dev/nullのsymlink': lambda at: {'links': {at: '/dev/null'}},
               'FIFO': lambda at: {'fifos': (at,), 'dirs': (os.path.dirname(at),)}, 'フォルダ': lambda at: {'dirs': (at,)}}
    parent = os.path.dirname
    put('作る', lambda at: {})
    put('作る-境界の起動', lambda at: {}, args=VALID)
    put('あるフォルダ', lambda at: {'dirs': (at,)})
    put('..の相殺', lambda at: {}, log=lambda v, inside: f'z/../{inside}/./x.md')
    for label, make in entries.items():
        put(f'既存のエントリ[{label}]', lambda at, make=make: make(at + '/x.md'))
    put('既存のエントリ-..で', lambda at: {'files': {at + '/x.md': b'keep'}}, log=lambda v, inside: f'z/../{inside}/x.md')
    # 置き場の経路。
    for label, make in {**entries, '外のフォルダのsymlink': lambda at: {'links': {at: '@R/out'}, 'dirs': ('out',)}}.items():
        if label != 'フォルダ':
            put(f'置き場が[{label}]', make)
    put('置き場に書けない', lambda at: {'dirs': (at,), 'modes': {at: 0o555}})
    put('置き場に入れない', lambda at: {'dirs': (at,), 'modes': {at: 0o600}})
    put('置き場を作れない', lambda at: {'dirs': (parent(at),), 'modes': {parent(at): 0o555}})
    if depth == 'v/m':
        put('途中がsymlink', lambda at: {'links': {parent(at): '@R/out'}, 'dirs': ('out',)})
        put('途中がファイル', lambda at: {'files': {parent(at): b'x'}})
        put('途中に書けない', lambda at: {'dirs': (parent(at),), 'modes': {parent(at): 0o555}})
        put('途中に入れない', lambda at: {'dirs': (at,), 'modes': {parent(at): 0o600}})
    # 確かめと作成の間の差し替え(基点が 1 回目、置き場は最後の階層)。
    last = 3 if depth == 'v/m' else 2
    out = lambda at: {'dirs': ('out',)}  # noqa: E731
    both = lambda at: {'dirs': ('out', at)}  # noqa: E731

    def swap(label, point, base_of, action):
        put(f'差し替え-{label}', lambda at: {**base_of(at), 'swap': action(at)}, point=point)
    swap('作る前にsymlink', f'pin-mkdir-before:{last - 1}', out, lambda at: link(at, '@R/out'))
    swap('作る前にファイル', f'pin-mkdir-before:{last - 1}', out, lambda at: write(at))
    swap('入る前に外のsymlink', f'pin-cd-before:{last}', both, lambda at: swapped(move(at, 'moved'), link(at, '@R/out')))
    swap('入る前に消す', f'pin-cd-before:{last}', both, lambda at: remove_folder(at))
    swap('入った後に改名して外のsymlink', f'pin-pwd-before:{last}', both, lambda at: swapped(move(at, 'moved'), link(at, '@R/out')))
    swap('開く前に通常ファイル', 'open-before', out, lambda at: write(at + '/x.md'))
    swap('開く前に外のファイルのsymlink', 'open-before', out, lambda at: link(at + '/x.md', '@R/p.md'))
    swap('開く前に/dev/null', 'open-before', out, lambda at: link(at + '/x.md', '/dev/null'))
    swap('開く前に書けなく', 'open-before', out, lambda at: mode_of(at, 0o555))
    swap('開く前に起動した場所を改名', 'open-before', out, lambda at: move(at.split('/')[0], 'work2'))
    swap('開いた後にログを消す', 'date', out, lambda at: remove_file(at + '/x.md'))
    swap('開いた後にログを別のファイルへ', 'date', out, lambda at: swapped(move(at + '/x.md', 'moved.md'), write(at + '/x.md')))
    # 起動した場所の外の置き場(信頼して作る)と、外から起動した場所へ戻る経路。起動した場所の名前は絶対の値に関係しないので、フォルダの並びだけ。
    if depth != '起動の場所':
        tail = depth[1:]
        away = lambda v, inside: f'@R/o/{v}{tail}/x.md'  # noqa: E731
        outside = lambda at: 'o/' + at.partition('/')[2]  # noqa: E731
        put('外に作る', lambda at: {}, log=away)
        for label, make in entries.items():
            put(f'外の既存のエントリ[{label}]', lambda at, make=make: make(outside(at) + '/x.md'), log=away)
        put('外の置き場がファイル', lambda at: {'files': {outside(at): b'x'}}, log=away)
        put('外の置き場が先の無いsymlink', lambda at: {'links': {outside(at): '@R/none'}}, log=away)
        put('外の置き場がsymlink', lambda at: {'links': {outside(at): '@R/out'}, 'dirs': ('out',)}, log=away)
        put('外の置き場に書けない', lambda at: {'dirs': (outside(at),), 'modes': {outside(at): 0o555}}, log=away)
        put('外の親に書けない', lambda at: {'dirs': (parent(outside(at)),), 'modes': {parent(outside(at)): 0o555}}, log=away)
        put('外-差し替え-開く前に通常ファイル', lambda at: {'swap': write(outside(at) + '/x.md')}, point='open-before', log=away)
        put('外-差し替え-作る前にファイル', lambda at: {'swap': write('o')}, point='outside-mkdir-before', log=away)
        back = lambda v, inside: f'@R/wl/{v}{tail}/x.md'  # noqa: E731
        put('外から起動した場所を指すsymlink', lambda at: {'links': {'wl': '@R/work'}}, log=back)
        put('外から起動した場所を指すsymlink-置き場がsymlink', lambda at: {'links': {'wl': '@R/work', at: '@R/out'}, 'dirs': ('out',)}, log=back)
    return checks


def cut_cases(add):
    """1 バイトで切れた字と逆斜線の並び。差が出る形は固定した期待と、出ない形は旧版と比べる(cut_backslash が分ける)。"""
    def put(label, make, raw, **kw):
        args, more = make(raw)
        case = add(label, args, bounded=True, **more, **kw)
        args, more = make(TOKEN)
        case.twin = (dataclasses.replace(case, args=args, kept=False, twin=None, **more), raw)
    euc = {'5C C6 5C': b'\\\xc6\\', 'C6 5C': b'\xc6\\', '5C C6 5C 61': b'\\\xc6\\a', TWICE_EUC: bytes.fromhex(TWICE_EUC)}
    for key, forms in (('cutf8', CUT_FORMS), ('eucjp', euc)):
        for form, raw in forms.items():
            for place, make in cut_places().items():
                put(f'逆斜線と切れた字[{form}]{place}', make, raw, env=loc(LC_ALL=key))
    # ログの場所の確かめ。
    listed = [('cutf8', *item) for item in (('5C E3 5C', b'\\\xe3\\', 'v'), ('5C E3 5C', b'\\\xe3\\', 'v/m'), ('E3 5C', b'\xe3\\', 'v/m'), ('E3 5C', b'\xe3\\', '起動の場所'))]
    listed += [('eucjp', *item) for item in (('5C C6 5C', b'\\\xc6\\', 'v'), ('5C C6 5C', b'\\\xc6\\', 'v/m'), ('C6 5C', b'\xc6\\', 'v/m'), ('C6 5C', b'\xc6\\', '起動の場所'))]
    listed += [(key, form, bytes.fromhex(form), 'v') for key, form in (('cutf8', TWICE_E3), ('eucjp', TWICE_EUC))]
    mirrors = {}
    for key, form, raw, depth in listed:
        for check, (point, make) in cut_checks(depth).items():
            put(f'逆斜線と切れた字のログの確かめ[{form} {depth}]-{check}', make, raw, env=loc(LC_ALL=key),
                **({'stop': (point, None)} if point else {}))
            # 普通の名前の同じ形。旧版とも比べ、旧版の結果が、上の件の固定した期待と名前の所だけ違うことも確かめる。
            kept, plain = add.cases[-1], f'{key} {depth}]-{check}'
            if plain not in mirrors:
                mirrors[plain] = add(f'普通の名前のログの確かめ[{plain}', kept.twin[0].args, **{
                    name: getattr(kept.twin[0], name) for name in ('env', 'setup', 'cwd', 'swap', 'stop')})
            mirrors[plain].mirrors += (kept,)
    # 切れた字の範囲の端。
    edges = {'cutf8': (0xc2, 0xdf, 0xe0, 0xef, 0xf0, 0xf4), 'eucjp': (0x8e, 0x8f, 0xa1, 0xfe)}
    for key, leads in edges.items():
        for lead in leads:
            for shape, raw in (('5C {} 5C', b'\\%c\\'), ('{} 5C', b'%c\\')):
                for place in ('-command', '---log-file-深い階層'):
                    put(f'逆斜線と切れた字の端[{key} {shape.format(f"{lead:02X}")}]{place}', cut_places()[place], raw % lead, env=loc(LC_ALL=key))


def group_read():
    add = Group('値の読み方', measured=True)
    for key in READ_LOCALES:
        env = loc(LC_ALL=key)
        for option in ('command', 'flag'):
            for label, value in READ_VALUES:
                add(f'{key}-{option}[{label}]', read_args(option, value), env=env)
        add(f'{key}-commandが7Fだけ', over(b'\x7f'), env=env)
        add(f'{key}-commandの頭が7F', over(b'\x7ffoo --ro'), env=env)
    for index, value in enumerate(random_read_values()):
        key, option = READ_LOCALES[index % 4], ('command', 'flag')[index // 4 % 2]
        add(f'ランダム{index:03d}-{key}-{option}', read_args(option, value), env=loc(LC_ALL=key), bounded=True)
    line = lambda number: f'ERROR [internal] 予期しない失敗(終了コード 1・行 {number})'  # noqa: E731
    utf8 = loc(LC_ALL='cutf8')
    add('完了条件13-行527', over(b'foo \xe3', b'\xe3\n--ro'), env=utf8, expect=expect_code(20, line(527)))
    add('完了条件13-語だけ', over(b'foo \xe3 --rx', b'\xe3\n--ro'), env=utf8, expect=expect_code(5, 'ERROR [no-readonly]'))
    add('完了条件13-両方の語', over(b'foo \xe3 --ro', b'\xe3\n--ro'), env=utf8, expect=expect_code(0))
    # 途中で切れた字は、続く改行を越えて読まれる(bash 5.0〜5.2。Rust は基準の 5.2.21 と同じに固定する。管理担当の決定 2026-12-26)。
    for label, command, words in (('判定の語が改行の後ろ', b'foo \xe3\n--ro x', (b'foo', b'\xe3', b'--ro', b'x')),
                                  ('別の語が改行の後ろ', b'foo --ro \xe3\n--yolo', (b'foo', b'--ro', b'\xe3', b'--yolo'))):
        command += b' {prompt}'
        shown = expect_both(expect_code(0), expect_shown(*words))
        add(f'切れた字と改行[{label}]', over(command), env=utf8, expect=shown)
        add(f'切れた字と改行[{label}]-境界の起動', over(command, dry=False), env=utf8, expect=expect_launch(*words))
    missing = expect_code(5, 'ERROR [no-readonly]')
    add('切れた字と改行[flagの改行の後ろの語が無い]', over('foo --ro {prompt}', b'--ro \xe3\n--zz'), env=utf8, expect=missing)
    add('切れた字と改行[flagの2つ目の語が無い]', over(b'foo \xe3\n--ro {prompt}', '--ro x'), env=utf8, expect=missing)
    cut_cases(add)
    add('行443', over(flag=b'--ro\xe3'), env=utf8, expect=expect_code(20, line(443), absent=('work/.claude',)))
    return add.cases


def group_quote():
    add = Group('語の引用', measured=True)
    space = '\u3000'.encode()
    words = {
        'U+3000': b'a' + space + b'b', 'U+3000だけ': space, 'A1 A1': b'a\xa1\xa1b', 'A1が3つ': b'a\xa1\xa1\xa1b', 'U+00A0': b'a\xc2\xa0b',
        'A0': b'a\xa0b', 'U+0085': b'a\xc2\x85b', '85': b'a\x85b', 'U+2003': 'a\u2003b'.encode(), 'U+2007': 'a\u2007b'.encode(),
        'U+1680': 'a\u1680b'.encode(), 'U+2028': 'a\u2028b'.encode(), 'U+205F': 'a\u205fb'.encode(), 'CR': b'a\rb', 'VT': b'a\vb',
        'FF': b'a\fb', '制御文字': b'a\x01\x7fb', '不正+CR': b'\xff\r', '切れた字+CR': b'\xe3\r', '切れた字+U+3000': b'\xe3' + space,
        'U+3000+切れた字': space + b'\xe3', '不正+U+3000': b'\xff' + space, 'U+3000+不正': space + b'\xff', '切れた字+逆斜線': b'\xe3\\a',
        '切れた字+逆斜線+U+3000': b'\xe3\\' + space, 'U+3000+逆斜線': space + b'\\', '逆斜線+U+3000': b'\\' + space,
        '切れた字+逆斜線2つ+U+3000': b'\xe3\\\\' + space + b'\xe3', '続きだけ+逆斜線': b'\xe3\\\x80\x80', 'A1+逆斜線+A1': b'\xa1\\\xa1',
        'A1 A1+逆斜線': b'\xa1\xa1\\a', '逆斜線+A1 A1+切れた字': b'\\\xa1\xa1\xa4', '8F+A1 A1': b'\x8f\xa1\xa1', '4バイト': b'\xf0\x9f\x98\x80' + space,
        'F4 90': b'\xf4\x90\x80\x80' + space, 'ED A0': b'\xed\xa0\x80' + space, '長すぎる形': b'\xc0\x80' + space, 'é': 'é'.encode(),
        'E9': b'\xe9', '割り当てなし+A1 A1': b'\xa9\xa1\xa1\xa1', 'EUCの字+A1 A1': b'\xa4\xa2\xa1\xa1',
    }
    for total in range(57, 64):
        words[f'60バイトの境目[{total}]'] = b'a' * (total - 1) + b'\r'
        words[f'60バイトの境目-3バイトの字[{total}]'] = b'a' * (total % 3) + 'あ'.encode() * 19 + b'\r' + 'い'.encode() * 3
        words[f'60文字の境目[{total}]'] = 'あ'.encode() * (total - 1) + b'\r'
        words[f'60バイトの境目-不正[{total}]'] = b'\r' + b'\xff\xe3' * 28 + b'a' * (total - 57) + b'\xa4\xa2' * 3
    for key in ('cutf8', 'eucjp', 'iso1'):
        for label, word in words.items():
            add(f'{key}[{label}]', over(b'foo --ro ' + word), env=loc(LC_ALL=key))
    for key in ('C', 'jautf8'):
        for label in ('U+3000', 'A1 A1', 'CR', '60バイトの境目-3バイトの字[60]', '切れた字+逆斜線+U+3000'):
            add(f'{key}[{label}]', over(b'foo --ro ' + words[label]), env=loc(LC_ALL=key))
    add('先頭の語', over(space + b'foo --ro'), env=loc(LC_ALL='cutf8'))
    add('modelの前', over(b'foo -m' + space + b' {model} --ro'), env=loc(LC_ALL='cutf8'))
    return add.cases


def group_prompt_file():
    add = Group('プロンプトのファイルと --cwd')
    missing = {'無い': '@R/none.md', 'フォルダ': '@R/work', '空の名': '', '先の無いsymlink': '@R/dead', 'FIFO': '@R/pipe',
               '親が無い': '@R/none/p.md', '/dev/null': '/dev/null', '改行を含む無い名': '@R/a\nb'}
    for label, value in missing.items():
        setup = layout(links={'dead': '@R/none'}, fifos=('pipe',))
        add(f'{label}-dry-run', with_prompt(value), setup=setup)
        add(f'{label}', with_prompt(value)[:-1], setup=setup)
    unreadable = expect_code(20, 'Permission denied', 'ERROR [internal] 予期しない失敗(終了コード 1・行 817)')
    add('読めない', setup=layout(modes={'p.md': 0o000}), expect=unreadable)
    add('読めない-境界の起動', VALID, setup=layout(modes={'p.md': 0o000}), expect=unreadable)
    add('読めない-相対', with_prompt('p2.md'), setup=layout(files={'work/p2.md': b'x'}, modes={'work/p2.md': 0o000}))
    add('空', setup=layout(prompt=b''))
    add('空-境界', VALID, setup=layout(prompt=b''))
    add('symlink', with_prompt('@R/pl'), setup=layout(links={'pl': '@R/p.md'}))
    for value in ('p2.md', './p2.md', '../p.md', 'sub/p2.md', 'sub/../p2.md', './/sub//p2.md', 'é/p2.md', 'a b/p 2.md', "q'/p2.md",
                  'n\nl/p2.md'):
        files = {f'work/{name}': name.encode() for name in ('p2.md', 'sub/p2.md', 'é/p2.md', 'a b/p 2.md', "q'/p2.md", 'n\nl/p2.md')}
        add(f'相対[{value!r}]', with_prompt(value), setup=layout(files=files))
    for value in ('-', '--', '--help', '-x', '-P', '--version', '-/p.md', '--zero', '-/-', '-v', '-s'):
        setup = layout(files={f'work/{value}': b'x y\n'})
        add(f'-で始まる名[{value}]', with_prompt(value), setup=setup, stdin=b'in\n')
        add(f'-で始まる名[{value}]-境界', with_prompt(value)[:-1], setup=setup, stdin=b'in\n')
        add(f'./を付けた-で始まる名[{value}]', with_prompt('./' + value), setup=setup)
        add(f'-で始まる名[{value}]-道具', with_prompt(value), setup=setup, stdin=b'in\n', env=EUC)
    linked = {'links': {'work/link': '@R/d/sub'}, 'dirs': ('d/sub',)}
    for label, value, files in (
            ('link/../p.mdが両方', 'link/../p2.md', {'work/p2.md': b'w\n', 'd/p2.md': LONG}),
            ('link/../p.mdが物理だけ', 'link/../p2.md', {'d/p2.md': b'd\n'}),
            ('link/../q/p.mdが物理だけ', 'link/../q/p2.md', {'d/q/p2.md': b'd\n'}), ('linkの中', 'link/p2.md', {'d/sub/p2.md': b'd\n'})):
        add(label, with_prompt(value), setup=layout(files=files, **linked))
        add(f'{label}-境界', with_prompt(value)[:-1], setup=layout(files=files, **linked))
    add('検索だけのフォルダ', with_prompt('x/p2.md'), setup=layout(files={'work/x/p2.md': b'd\n'}, modes={'work/x': 0o111}))
    add('リンク21段', with_prompt('n21/p2.md'), setup=layout(files={'work/d/p2.md': b'd\n'}, links=base.link_chain('work', 'd', 21)))
    for label, value, kw in (('無い', '@R/none', {}), ('ファイル', P, {}), ('空', '', {}), ('symlink', '@R/wl', {'links': {'wl': '@R/work'}}),
                             ('先の無いsymlink', '@R/wl', {'links': {'wl': '@R/none'}}), ('相対', '../work', {}), ('.', '.', {}),
                             ('-', '-', {'dirs': ('work/-',)}), ('改行', '@R/a b\nc', {'dirs': ('a b\nc',)}), ('/', '/', {}),
                             ('末尾の/', '@R//work/', {}), ('CDPATHの相対', 'sub', {'dirs': ('work/sub', 'home/sub')})):
        env, allowed = ({'CDPATH': '@R/home'}, ('CDPATH',)) if label.startswith('CDPATH') else (None, ())
        for suffix, tail in (('-dry-run', ['--dry-run']), ('', [])):
            add(f'--cwd[{label}]{suffix}', VALID[:4] + ['--cwd', value] + tail, setup=layout(**kw), env=env, allowed_env=allowed)
    for mode in (0o000, 0o444, 0o600, 0o111, 0o333, 0o555):
        for suffix, tail in (('-dry-run', ['--dry-run']), ('', [])):
            add(f'--cwdの権限[{mode:o}]{suffix}', VALID[:4] + ['--cwd', '@R/other'] + tail,
                setup=layout(dirs=('other',), modes={'other': mode}))
    add('--cwd省略-dry-run', VALID[:4] + ['--dry-run'])
    add('--cwd省略', VALID[:4], expect=expect_code(2, 'ERROR [usage] --cwd が必要です', absent=('work/.claude',)))
    return add.cases


def group_time():
    add = Group('時間')
    values = ('', '0', '00', '1', '007', '08', '-1', '+1', 'x', '1x', '1.5', ' 1', '1 ', '1\n', '9223372036854775807', '9223372036854775808',
              '18446744073709551617', '99999999999999999999', '0x10', '１', '٣')
    for option in ('--probe-timeout', '--run-timeout'):
        for value in values:
            add(f'{option}[{value!r}]', D + [option, value])
    add('両方', D + ['--probe-timeout', '007', '--run-timeout', '99999'])
    add('両方が誤り', D + ['--probe-timeout', 'x', '--run-timeout', '0'])
    add('桁あふれ-境界の起動', VALID + ['--run-timeout', '99999999999999999999'])
    return add.cases


def group_log_file():
    add = Group('--log-file')
    named = lambda label, value, args=None, **kw: add(label, (args or D) + ['--log-file', value], **kw)  # noqa: E731
    for label, value in (('中', 'logs/a/b.md'), ('中-絶対', '@R/work/logs/x.md'), ('直下', 'x.md'), ('./', './x.md'), ('親', '../x.md'),
                         ('正規化', './a//b/../c/./x.md'), ('..が余る', '../../../../../../../../../../../../../../../../..@R/o/x.md'),
                         ('外', '@R/out/l/x.md'), ('//で始まる', '/@R/out/x.md'), ('///で始まる', '//@R/out/x.md'), ('末尾の/', 'a/'),
                         ('.だけ', '.'), ('..だけ', '..'), ('/', '/'), ('//', '//'), ('a/..', 'a/..'), ('a/.', 'a/.'), ('空白だけ', ' '),
                         ('改行を含む名', 'a\nb/c.md'), ('改行で終わる名', 'a/c.md\n'), ('改行で終わる階層', 'a\n/c.md'),
                         ('空白を含む名', 'a b/c d.md'), ('/の直下', '/r4x4-none.md'), ('/の直下の階層', '/r4x4-none/x.md'),
                         ('長い名', 'l/' + 'n' * 256), ('長い階層', 'n' * 256 + '/x.md'), ('255の名', 'l/' + 'n' * 255), ('é', 'é/ü.md')):
        named(label, value)
        named(f'{label}-道具', value, env=EUC, measured=not ascii_only(value))
    named('中-境界', 'logs/a/b.md', VALID)
    named('外-境界', '@R/out/l/x.md', VALID)
    for value in ('-', '--', '-x', '-z', '--help', '--version', '--help=x', '--zero', '-P', '-s', '-a', '--suffix=x', '-/x.md', '--/x', '-s/x'):
        named(f'-で始まる値[{value}]', value)
        named(f'-で始まる値[{value}]-道具', value, env=EUC)
        named(f'-で始まる階層[{value}]', f'./a/{value}/x.md', env={'OLDPWD': '@R/home'})
    # 既存のエントリ。
    kinds = {'通常ファイル': {'files': {'work/l/x.md': b'keep'}}, 'フォルダ': {'dirs': ('work/l/x.md',)},
             'FIFO': {'dirs': ('work/l',), 'fifos': ('work/l/x.md',)}, '先の無いsymlink': {'links': {'work/l/x.md': '@R/none'}},
             '/dev/nullのsymlink': {'links': {'work/l/x.md': '/dev/null'}}}
    for label, kw in kinds.items():
        named(f'既存[{label}]', 'l/x.md', setup=layout(**kw))
        named(f'既存[{label}]-..で', 'z/../l/x.md', setup=layout(**kw))
    # 置き場の途中。
    out = {'dirs': ('out/b',)}
    for label, value, kw in (
            ('途中がsymlink', 'lnk/x.md', {**out, 'links': {'work/lnk': '@R/out'}}),
            ('途中がsymlink-深い', 'a/lnk/b/x.md', {**out, 'links': {'work/a/lnk': '@R/out'}}),
            ('途中が中のsymlink', 'lnk/x.md', {'dirs': ('work/in',), 'links': {'work/lnk': 'in'}}),
            ('途中が先の無いsymlink', 'lnk/x.md', {'links': {'work/lnk': '@R/none'}}),
            ('途中がファイル', 'f/x.md', {'files': {'work/f': b'x'}}), ('途中がFIFO', 'f/x.md', {'fifos': ('work/f',)}),
            ('外-途中がsymlink', '@R/ol/a/x.md', {**out, 'links': {'ol': '@R/out'}}),
            ('外-途中がファイル', '@R/p.md/x.md', {}), ('外-先の無いsymlink', '@R/ol/x.md', {'links': {'ol': '@R/none'}}),
            ('外-あるフォルダ', '@R/out/x.md', out), ('外-既存', '@R/out/x.md', {'files': {'out/x.md': b'k'}}),
            ('外からcwdを指すsymlink', '@R/wl/l/x.md', {'links': {'wl': '@R/work'}}),
            ('外からcwdの中を指すsymlink', '@R/wl/x.md', {'dirs': ('work/in',), 'links': {'wl': '@R/work/in'}}),
            ('中からcwdを指すsymlink', 'back/l/x.md', {'links': {'work/back': '@R/work'}}),
            ('外-書けない親', '@R/out/l/x.md', {**out, 'modes': {'out': 0o555}}), ('外-書けない', '@R/out/x.md', {**out, 'modes': {'out': 0o555}}),
            ('外-入れない', '@R/out/x.md', {**out, 'modes': {'out': 0o600}}), ('外-読めない', '@R/out/x.md', {**out, 'modes': {'out': 0o333}})):
        named(label, value, setup=layout(**kw))
    for mode in MODES:
        named(f'置き場の権限[{mode:o}]', 'l/x.md', setup=layout(dirs=('work/l',), modes={'work/l': mode}))
        named(f'途中の権限[{mode:o}]', 'k/l/x.md', setup=layout(dirs=('work/k/l',), modes={'work/k': mode}))
        named(f'途中の権限[{mode:o}]-無い階層', 'k/l/x.md', setup=layout(dirs=('work/k',), modes={'work/k': mode}))
    for mask in (0o077, 0o333, 0o777, 0o222, 0o027):
        named(f'umask[{mask:o}]', 'k/l/x.md', umask=mask)
        named(f'umask[{mask:o}]-外', '@R/out/k/x.md', umask=mask)
    # 基点: `--cwd` の下(起動時の cwd の外)の置き場は、固定せず外の置き場として作る。
    target = with_prompt(P, cwd='@R/target')
    named('基点[--cwdの下]', '@R/target/l/m/x.md', target, setup=layout(dirs=('target',)))
    named('基点[--cwdの下-境界]', '@R/target/l/m/x.md', target[:-1], setup=layout(dirs=('target',)))
    named('基点[--cwdそのもの]', '@R/target/x.md', target, setup=layout(dirs=('target',)))
    links = layout(dirs=('target', 'out'), links={'target/lnk': '@R/out'})
    done = lambda side, root, legacy: ([] if side.returncode == 0 and 'out/x.md' in side.masked.tree  # noqa: E731
                                       else [f'symlink を辿って作っていない: {side.returncode}'])
    named('完了条件9', '@R/target/lnk/x.md', target, setup=links, expect=done)
    named('基点[--cwdの下のsymlink-深い]', '@R/target/lnk/a/x.md', target, setup=links)
    named('基点[--cwdがcwdの下]', 'sub/l/x.md', with_prompt(P, cwd='sub'), setup=layout(dirs=('work/sub',)))
    named('基点[--cwdがcwdの上]', '../l/x.md', with_prompt(P, cwd='..'))
    named('基点[--cwdが/]', '@R/out/l/x.md', with_prompt(P, cwd='/'))
    named('基点[--cwdがsymlink]', '@R/tl/l/x.md', with_prompt(P, cwd='@R/tl'), setup=layout(dirs=('target',), links={'tl': '@R/target'}))
    named('長いプロンプト', 'l/x.md', setup=layout(prompt=LONG))
    named('長いプロンプト-外', '@R/out/x.md', setup=layout(prompt=LONG))
    return add.cases


def group_default_log():
    add = Group('既定名のログ')
    for label, kw in (('どちらも無い', {}), ('.claudeだけ', {'dirs': ('work/.claude',)}), ('両方ある', {'dirs': (REVIEWS,)}),
                      ('.claudeがファイル', {'files': {'work/.claude': b'x'}}), ('reviewsがファイル', {'files': {REVIEWS: b'x'}}),
                      ('.claudeがsymlink', {'dirs': ('out',), 'links': {'work/.claude': '@R/out'}}),
                      ('reviewsがsymlink', {'dirs': ('out',), 'links': {REVIEWS: '@R/out'}}),
                      ('.claudeが先の無いsymlink', {'links': {'work/.claude': '@R/none'}}),
                      ('reviewsが先の無いsymlink', {'links': {REVIEWS: '@R/none'}}), ('.claudeがFIFO', {'fifos': ('work/.claude',)}),
                      ('reviewsが中のsymlink', {'dirs': ('work/.claude/r',), 'links': {REVIEWS: 'r'}})):
        add(label, setup=layout(**kw))
        add(f'{label}-境界', VALID, setup=layout(**kw))
    for mode in MODES:
        add(f'reviewsの権限[{mode:o}]', setup=layout(dirs=(REVIEWS,), modes={REVIEWS: mode}))
        add(f'.claudeの権限[{mode:o}]', setup=layout(dirs=(REVIEWS,), modes={'work/.claude': mode}))
        add(f'.claudeの権限[{mode:o}]-reviewsなし', setup=layout(dirs=('work/.claude',), modes={'work/.claude': mode}))
    for mode in (0o333, 0o555, 0o111):
        add(f'起動時のcwdの権限[{mode:o}]', with_prompt(P, cwd='@R/home'), setup=layout(modes={'work': mode}))
        add(f'起動時のcwdの権限[{mode:o}]-置き場あり', with_prompt(P, cwd='@R/home'), setup=layout(dirs=(REVIEWS,), modes={'work': mode}))
    name = lambda number, runner='codex': f'{REVIEWS}/reviewer-{runner}-iter{number}.md'  # noqa: E731
    for label, kw in (('通常ファイル', {'files': {name(1): b'keep\n'}}), ('FIFO', {'dirs': (REVIEWS,), 'fifos': (name(1),)}),
                      ('先の無いsymlink', {'links': {name(1): '@R/none'}}), ('/dev/nullのsymlink', {'links': {name(1): '/dev/null'}}),
                      ('外のファイルのsymlink', {'links': {name(1): '@R/p.md'}}), ('フォルダ', {'dirs': (name(1),)}),
                      ('2番まで', {'files': {name(1): b'a', name(2): b'b'}}), ('2番だけ', {'files': {name(2): b'b'}}),
                      ('11番まで', {'files': {name(n): b'x' for n in range(1, 12)}}),
                      ('別のランナー', {'files': {name(1, 'foo'): b'a', f'{REVIEWS}/implementer-codex-iter1.md': b'i'}})):
        add(f'番号[{label}]', setup=layout(**kw))
    add('番号[書けない置き場]', setup=layout(files={name(1): b'a'}, modes={REVIEWS: 0o555}))
    add('番号[表に無い名]', over(runner='x.y-z_1'), setup=layout(files={name(1, 'x.y-z_1'): b'a'}))
    add('長い名のランナー', over(runner='x' * 236))
    add('長すぎる名のランナー', over(runner='x' * 240))
    add('cwdがsymlinkの中', env={'PWD': '@R/wlink'}, setup=layout(links={'wlink': '@R/work'}))
    add('cwdがsymlinkの中-相対のプロンプト', ['--runner', 'codex', '--prompt-file', '../p.md', '--dry-run'],
        env={'PWD': '@R/d/wlink'}, setup=layout(links={'d/wlink': '@R/work'}, files={'d/p.md': b'd\n'}))
    add('cwdが/', cwd='/')
    for mask in (0o077, 0o000, 0o333, 0o777, 0o222, 0o444, 0o111):
        add(f'umask[{mask:o}]-置き場なし', umask=mask)
        add(f'umask[{mask:o}]-両方ある', umask=mask, setup=layout(dirs=(REVIEWS,)))
    add('起動時のcwdのsetgid', setup=layout(modes={'work': 0o2755}), mac_reason='setgid の付いたフォルダ(BSD は親の群を継ぐ)')
    return add.cases


CONDITION = {'cwd': '.'}
CONDITION_ARGS = ['--runner', 'x', '--command', 'foo --ro', '--readonly-flag', '--ro', '--prompt-file', 'p.md', '--target', 'a',
                  '--dry-run']


def changed(option, value):
    args = list(CONDITION_ARGS)
    args[args.index(option) + 1] = value
    return args


def group_record():
    add = Group('記録と dry-run')
    add('完了条件3', CONDITION_ARGS, expect=expect_dry_run, **CONDITION)
    lost = "ERROR [no-readonly] 起動コマンドの argv に読み取り専用フラグ '--ro' が無い(上書きコマンドにも必須)\n"
    add('完了条件4', changed('--command', 'foo'), expect=expect_code(5, lost), **CONDITION)
    add('完了条件5', changed('--command', 'foo --ro {model}'), expect=expect_code(5, lost), **CONDITION)
    add('完了条件7', CONDITION_ARGS[:-1] + ['--cwd', 'work'], expect=expect_boundary, **CONDITION)
    for label, args in (('既定表', D), ('既定表-model', D + ['--model', 'gpt-5']), ('上書き', over()), ('上書き-model', over('foo {model} --ro', '--ro', '--model', 'm')),
                        ('境界', VALID), ('境界-上書き', over(dry=False)), ('時間', D + ['--probe-timeout', '007', '--run-timeout', '99999']),
                        ('--cwd省略', VALID[:4] + ['--dry-run']), ('--log-file', D + ['--log-file', 'l.md'])):
        add(label, args)
    add('--cwd省略-PWDがsymlink', VALID[:4] + ['--dry-run'], env={'PWD': '@R/wl'}, setup=layout(links={'wl': '@R/work'}))
    for label, values in (('0個', []), ('1個', ['src/a.py']), ('2個', ['a', 'b']), ('3個', ['a', 'b', 'c']), ('空白', ['a b', ' ']), ('改行', ['a\nb', '\n']),
                          ('glob', ['*', '[a]']), ('書式', ['%s\\n', '%%']), ('指定の形', ['-n', '--']), ('é', ['é']), ('根の下', ['@R/work/a']),
                          ('不正なバイト', [b'\xff\xe3'])):
        targets = [word for value in values for word in ('--target', value)]
        add(f'対象[{label}]', D + targets)
        add(f'対象[{label}]-上書き', over('foo --ro', '--ro', *targets))
    zones = {'空': '', 'UTC': 'UTC', 'Asia/Tokyo': 'Asia/Tokyo', ':Asia/Tokyo': ':Asia/Tokyo', 'EST5EDT': 'EST5EDT', 'America/New_York': 'America/New_York',
             'Europe/London': 'Europe/London', 'JST-9': 'JST-9', '<+0530>-5:30': '<+0530>-5:30', '規則': 'EST5EDT,M3.2.0,M11.1.0',
             '規則-J': 'AAA3BBB,J60,300/3', '規則-南': 'AEST-10AEDT,M10.1.0,M4.1.0/3', '不正-字': 'nonsense!!', '不正-数': '99',
             '不正-途中': 'EST5EDT,M3', '無い地域': 'No/Such', '大きな差': 'XXX25', '月13': 'EST5EDT,M13.1.0,M11.1.0',
             '週6': 'EST5EDT,M3.6.0,M11.1.0', '曜日7': 'EST5EDT,M3.2.7,M11.1.0', 'right/Asia/Tokyo': 'right/Asia/Tokyo',
             '../を含む': '../zoneinfo/Asia/Tokyo', '絶対': '/usr/share/zoneinfo/Asia/Tokyo', 'フォルダ': 'Asia'}
    for label, value in zones.items():
        add(f'TZ[{label}]', env={'TZ': value})
    for name in ('Tokyo', 'cut', 'magic', 'empty', 'footer', 'nofooter', 'badfooter', 'dst', 'secret', 'none'):
        add(f'TZのファイル[{name}]', env={'TZ': f'@R/tz/{name}'}, setup=layout(after=base.zone_files))
        add(f'TZDIR[{name}]', env={'TZ': name, 'TZDIR': '@R/tz'}, setup=layout(after=base.zone_files))
    add('TZDIRが空', env={'TZ': 'Asia/Tokyo', 'TZDIR': ''})
    # 型が 0 個のファイル(時刻帯の決定): 失敗する偽の date を使う旧版と、そのファイルを渡した Rust を比べる。
    add('TZのファイル[型が0個]', setup=layout(after=lambda root: (base.zone_files(root), base.failing_date(root))),
        legacy_env={'PATH': '@R/broken:@OBS:/usr/bin:/bin'}, rust_env={'TZ': '@R/tz/zero'})
    for value in ('.', '../work', '@R/./work/', '@R//work', './-', '@R/a b\nc'):
        add(f'--cwdの字面[{value!r}]', with_prompt(P, cwd=value), setup=layout(dirs=('work/-', 'a b\nc')))
    return add.cases


PROMPT_LOCALES = ('C', 'cutf8', 'jautf8', 'eucjp', 'iso1')


def prompt_inputs():
    """末尾の既存ブロックと、その後ろの空白の入力(全部の地域設定に共通)。"""
    s = SCHEMA
    wide = '\u3000'.encode()
    items = {
        'ブロックなし': b'hello\n', 'ブロックあり': b'hello\n\n' + s, 'ブロックだけ': s, 'ブロック2つ': b'h\n\n' + s + b'\n\n' + s, 'ブロックが途中': s + b'\nx',
        'ブロックの直後に字': s + b'x', 'ブロックの頭が欠けた': b'h\n' + s[1:], 'ブロックの末尾が欠けた': b'h\n' + s[:-1], 'ブロック+改行': s + b'\n\n\n',
        'ブロック+ASCIIの空白': b'h ' + s + b' \t\r\v\f\n ', 'ブロックの前が空白': b'h  \n' + s, '空白だけ': b' \n\t ', '空': b'', '改行だけ': b'\n\n',
        '全角の空白だけ': wide * 3, 'ブロック+全角の空白': b'h' + s + wide * 2, 'ブロック+全角+改行': b'h' + s + wide + b'\n', 'ブロック+A1 A1': b'h' + s + b'\xa1\xa1',
        'ブロック+A1が3つ': s + b'\xa1\xa1\xa1', 'ブロック+NUL': s + b'\0', 'ブロックの途中にNUL': s[:20] + b'\0' + s[20:], 'NUL': b'a\0b\0\0c', 'NULだけ': b'\0',
        '不正+空白+ブロック': b'\xff\xfe \xe3' + s, 'ブロック+不正+空白': s + b'\xff ', 'ブロック+切れた字+空白': s + b'\xe3 ', 'ブロック+切れた字2+空白': s + b'\xe3\x80 ',
        'ブロック+続きのバイト+空白': s + b'\x80 ', 'ブロック+8F+空白': s + b'\x8f ', '切れた字+ブロック': b'\xe3' + s, '切れた字2+ブロック': b'\xe3\x81' + s,
        'F0+ブロック': b'\xf0\x9f' + s, '8F+ブロック': b'\x8f' + s, '-で始まる': b'- item\n', 'CRLF': b'a\r\n' + s.replace(b'\n', b'\r\n') + b'\r\n',
        '不正だけ': bytes(range(1, 256)), '大きなファイル': b'a' * 300000, '大きなファイル-全角': 'あ'.encode() * 40000,
    }
    for point in (0x85, 0xa0, 0x1680, 0x180e, 0x2000, 0x2006, 0x2007, 0x2008, 0x200a, 0x200b, 0x2028, 0x2029, 0x202f, 0x205f, 0x3000, 0xfeff):
        items[f'ブロック+U+{point:04X}'] = b'h' + s + chr(point).encode()
    for count in (4095, 4096, 4097):
        items[f'空白{count}'] = b'h' + s + b' ' * count
        items[f'空白{count}-長い頭'] = 'é'.encode() * 3000 + s + b'\t' * count
        items[f'全角の空白{count}'] = 'あ'.encode() * 9 + s + wide * count
        items[f'A1 A1が{count}'] = b'\xa4\xa2' * 9 + s + b'\xa1\xa1' * count
    for label, unit in (('F0 9F', b'\xf0\x9f\x98\x80'), ('F4 90', b'\xf4\x90\x80\x80'), ('F7 BF', b'\xf7\xbf\xbf\xbf'), ('F8', b'\xf8\x88\x80\x80\x80'),
                        ('ED A0', b'\xed\xa0\x80'), ('C0 80', b'\xc0\x80'), ('FF', b'\xff'), ('8F A2 AF', b'\x8f\xa2\xaf'), ('A9 A1', b'\xa9\xa1')):
        # 1 つ目は、頭の字の数え方を取り違えると窓の境目が動く形。2 つ目は、ブロックの無い長い文。
        items[f'字の数え方[{label}]'] = unit * 1201 + s + b' ' * 4096
        items[f'字の数え方[{label}]-ブロックなし'] = unit * 6001
    for total in (99999, 100000, 100001):
        size = total - 2 - len(s)
        items[f'ちょうど{total}'] = b'a' * size
        items[f'ちょうど{total}-ブロックあり'] = b'a' * (size - 1) + b'b' + s
        items[f'ちょうど{total}-全角'] = b'a' * (size % 3) + 'あ'.encode() * (size // 3)
        items[f'ちょうど{total}-NUL'] = b'\0' + b'a' * size
    return items


def random_prompts(count, seed):
    source = random.Random(seed)
    parts = [SCHEMA, b' ', b'\n', '\u3000'.encode(), b'\xa1\xa1', b'\xe3', b'\xe3\x80', b'\x8f', b'\xff', b'a', 'é'.encode(), b'\t', b'\xa4\xa2', b'\xf0\x9f',
             b' ' * 4090, 'あ'.encode() * 500, b'\xf4\x90\x80\x80', b'\xc2\x85', '\u2007'.encode(), '\u2003'.encode()]
    return [b''.join(source.choice(parts) for _ in range(source.randint(2, 8))) + source.choice((b'', SCHEMA, SCHEMA + b' ')) for _ in range(count)]


def undecided(data):
    """値の決まらない並びが、本文か窓の中に在るか。"""
    return any(unfixed(value) for value in (data, prompt_window(data).encode('utf-8', 'surrogateescape')))


def random_backslashes(count, seed):
    """逆斜線をまたぐ字を含むランダムな本文。逆斜線の手前に必ず別の字を置くので、値の決まらない並びは中に出ない。窓の始まりが切れた字に
    当たった物だけは引き直す。半分は、UTF-8 で全部が正しい字になる部品だけで作る(不正な字が残ると、並べ替えが起きないため)。"""
    source = random.Random(seed)
    parts = [b'a\\', b'a\xe3\\', b'a\xa4\\', b'\x80\x81', b'\xa1\xa1', b'\xa2', b'\xe3\x81\x82', b'\xa4\xa2', b'a', b' ', b'\n', SCHEMA, b'b' * 4090]
    valid = [b'a\\', b'a\xe3\\\x81\x82', b'a\xc3\\\xa9', 'あ'.encode(), b'a', b' ', b'\n', SCHEMA, b'b' * 4090]
    out = []
    while len(out) < count:
        data = b''.join(source.choice(valid if len(out) % 2 else parts) for _ in range(source.randint(2, 9))) + source.choice((b'', SCHEMA, SCHEMA + b' '))
        if not undecided(data):
            out.append(data)
    return out


def crossing_cases(add):
    """逆斜線をまたぐ字(切れた字の続きが、逆斜線の後ろに在る)。値は決まるので、旧版と比べる。"""
    end = b'\n\n' + SCHEMA
    for keys, form, raw, changed in ((('cutf8', 'jautf8'), 'E3 5C 80 81', b'x\xe3\\\x80\x81', b'x\\\xe3\x80\x81'), (('cutf8', 'jautf8'), 'E3 5C y z', b'x\xe3\\yz', None),
                                     (('eucjp',), 'A4 5C A2', b'x\xa4\\\xa2', None), (('eucjp',), '5C A4 5C', b'x\\\xa4\\', None),
                                     (('cutf8',), '5C E3 81 5C', b'x\\\xe3\x81\\', None), (('eucjp',), TWICE_EUC, bytes.fromhex(TWICE_EUC), None),
                                     # 2 回またいで、最後まで足すと 1 字になる形。旧版は並べ替えず、渡した値のまま使う。
                                     (('cutf8',), 'E3 5C 81 5C 82', b'x\xe3\\\x81\\\x82', None)):
        for key in keys:
            for label, data, body in (('ブロックなし', raw, raw), ('空白だけ', raw + b' ', raw + b' '), ('ブロック', raw + end, (changed or raw) + b'\n\n'),
                                      ('ブロック+空白', raw + end + b' ', (changed or raw) + b'\n\n'),
                                      ('窓の外', raw + b'a' * 5000 + end, raw + b'a' * 5000 + b'\n\n')):
                removed = label not in ('ブロックなし', '空白だけ')
                add(f'{key}[逆斜線をまたぐ {form}]-{label}', env=loc(LC_ALL=key), setup=layout(prompt=data), bounded=True,
                    expect=expect_both(expect_code(0), expect_body(body, NOTE_REMOVED if removed else NOTE_ADDED)))


def undecided_cases(add):
    """値の決まらない並び。窓の中に在り、末尾にブロックが付いている形だけ、固定した期待(渡した本文のまま)で確かめる(cut_prompt が分ける)。"""
    env, full, first = loc(LC_ALL='cutf8'), b'\\\xe3\\', b'\xe3\\'

    def put(label, make, raw, args=D, note=NOTE_REMOVED, spaces=(b'', b' '), code=0):
        for space in spaces:
            body, tail = make(raw)
            check = expect_both(expect_code(code), expect_body(body, note)) if code == 0 and '--dry-run' in args else expect_boundary if code == 0 else expect_code(code)
            case = add(f'値の決まらない並び[{label}]' + ('-空白' if space else ''), args, env=env, setup=layout(prompt=body + tail + space), bounded=True, expect=check)
            body, tail = make(TOKEN)
            case.twin = (dataclasses.replace(case, setup=layout(prompt=body + tail + space), kept=False, twin=None, expect=None), raw)
    simple = lambda head, more: lambda v: (head + v + more, SCHEMA)  # noqa: E731
    put('ブロックの直前', simple(b'x', b'\n\n'), full)
    put('ブロックに接する', simple(b'x', b''), full)
    put('値の始まり', simple(b'', b' y\n\n'), first)
    # 窓は、ブロックの字数 + 4096 字。並び(3 字)の後ろの字の数で、窓の始まりを並びの前・中・後ろに置く。
    for after in range(4091, 4098):
        put(f'窓の境 後ろに{after}字', simple(b'h' * 600, b'y' * after), full)
    put('窓の外', simple(b'h', b'y' * 6000), full)
    put('ブロックなし', lambda v: (b'x' + v, b''), full, note=NOTE_ADDED, spaces=(b'',))
    # 同じ文が本文の途中にも在る形。取り除くのは末尾の 1 つだけ。
    put('途中にもブロック-前', simple(b'x\n\n' + SCHEMA + b'\n\nm ', b'\n\n'), full)
    put('途中にもブロック-後', lambda v: (b'x ' + v + b'\n\n' + SCHEMA + b'\n\nm\n\n', SCHEMA), full)
    put('途中だけにブロック', lambda v: (b'x ' + v + b'\n\n' + SCHEMA + b'\n\nm', b''), full, note=NOTE_ADDED, spaces=(b'',))
    # 1 字が逆斜線を 2 回またぐ形。
    for form in (TWICE_E3, TWICE_F0):
        raw = bytes.fromhex(form)
        put(f'{form} ブロックの直前', simple(b'', b'\n\n'), raw)
        put(f'{form} ブロックに接する', simple(b'', b''), raw)
        put(f'{form} 窓の外', simple(b'h', b'y' * 6000), raw)
        put(f'{form} ブロックなし', lambda v: (v, b''), raw, note=NOTE_ADDED, spaces=(b'',))
        put(f'{form} 途中にもブロック', simple(b'x\n\n' + SCHEMA + b'\n\nm ', b'\n\n'), raw)
    # 読み取り専用の判定と起動コマンドは、普通の本文のときと同じ。
    for label, args, code in (('上書き', over(), 0), ('{prompt}あり', over('foo --ro {prompt} z'), 0), ('{prompt}が語の中', over('foo --ro p={prompt}'), 0),
                              ('flagなし', over('foo --rx {prompt}'), 5), ('上書き-境界の起動', over(dry=False), 0),
                              ('{prompt}あり-境界の起動', over('foo --ro {prompt} z', dry=False), 0), ('既定表-境界の起動', VALID, 0)):
        put(f'ブロックの直前 {label}', simple(b'x', b'\n\n'), full, args=args, code=code, spaces=(b'',))


def group_prompt_text():
    add = Group('プロンプトの組み立て', measured=True)
    inputs = prompt_inputs()
    for key in PROMPT_LOCALES:
        env = loc(LC_ALL=key)
        for label, data in inputs.items():
            add(f'{key}[{label}]', setup=layout(prompt=data), env=env)
        for index, data in enumerate(random_prompts(24, f'r4x4-{key}')):
            add(f'{key}[ランダム{index:02d}]', setup=layout(prompt=data), env=env, bounded=True)
        for index, data in enumerate(random_backslashes(24, f'r4x4-backslash-{key}')):
            add(f'{key}[ランダム逆斜線{index:02d}]', setup=layout(prompt=data), env=env, bounded=True)
        targets = ['--target', 'a b', '--target', 'é\nz']
        for label in ('ブロックなし', 'ブロックあり', 'ブロック2つ', 'ブロック+全角の空白', '空', 'ちょうど99999'):
            add(f'{key}[{label}]-対象', D + targets, setup=layout(prompt=inputs[label]), env=env)
        size = 100000 - 2 - len(SCHEMA) - len('\n\n## レビュー対象(このパスだけを読む)\n- a'.encode())
        for delta in (0, 1):
            add(f'{key}[対象を足してちょうど{100000 + delta}]', D + ['--target', 'a'], setup=layout(prompt=b'x' * (size + delta)), env=env)
        add(f'{key}[境界]', VALID + targets, setup=layout(prompt=inputs['ブロック+全角の空白']), env=env)
    crossing_cases(add)
    undecided_cases(add)
    add('完了条件8', D + ['--target', 'a', '--target', 'b'], env=loc(LC_ALL='cutf8'),
        setup=layout(prompt=b'h\n\n' + SCHEMA + '\u3000'.encode()), expect=expect_both(expect_code(0), expect_log_line(NOTE_REMOVED)))
    # EUC-JP の窓の境目の前後 30 文字。頭は、割り当てのある字・割り当ての無い 2 バイト・1 バイトずれる形。
    for label, head in (('あ', b'\xa4\xa2' * 700), ('割り当てなし', b'\xa9\xa1' * 700), ('ずれ', b'\x8f' + b'\xa4\xa2' * 700 + b'\xe3')):
        for delta in range(-30, 31):
            add(f'eucjp[窓の境目{delta:+d}-{label}]', env=loc(LC_ALL='eucjp'), setup=layout(prompt=head + SCHEMA + b' ' * (4096 + delta)))
    return add.cases


def group_judge_exists():
    add = Group('判定 1')
    for key in ('builtins', 'keywords', 'functions_before', 'functions_after'):
        want = expect_code(3, 'ERROR [not-found] ') if key == 'functions_after' else expect_code(0)
        for name in NAMES[key]:
            add(f'{key}[{name}]', over(f'{name} --ro'), expect=want)
    for value in ('-v', '-p', '-V', '-vp', '-pV', '-vV', '--', '-', '--help', '-x', '-vx', '--version', '-h', '-pvV', '-a'):
        add(f'選択肢だけ[{value}]', over(f'{value} --ro'))
        add(f'選択肢だけ[{value}]-1語', over(value, value))
        add(f'選択肢だけ[{value}]-HOST_CLI', over(f'{value} --ro'), env={'DEV_WORKFLOW_HOST_CLI': 'zzz'})
    for value in ('{prompt} --ro', '--prompt={prompt} --ro', '-p={prompt} --ro', '--ro', 'none --ro', 'NONE=1 --ro', "'foo' --ro", '~/b/foo --ro', '$x --ro'):
        add(f'名[{value}]', over(value))
    add('最初の語が{model}', over('{model} --ro', '--ro', '--model', 'foo'))
    add('最初の語が{model}-なし', over('{model} --ro'))
    add('印だけ', over('\nfoo', '<プロンプト>'))
    paths = script_file('t/run', 'work/run')
    for label, value, setup in (
            ('絶対', '@R/t/run', paths), ('相対', './run', paths), ('相対-..', '../t/run', paths), ('無い', '@R/none', None), ('フォルダ', '@R/work', None),
            ('実行権限なし', '@R/p.md', None), ('末尾の/', '@R/t/run/', paths), ('先の無いsymlink', '@R/dead', layout(links={'dead': '@R/none'})),
            ('FIFO', '@R/ff', layout(fifos=('ff',))), ('symlink', '@R/ln', script_file('t/run', links={'ln': '@R/t/run'}))):
        add(f'パス[{label}]', over(f'{value} --ro'), setup=setup)
    local = dict(runners=('codex',))
    for label, kw in (('実行権限なし', {'files': {'fake/foo': b'x'}}), ('フォルダ', {'dirs': ('fake/foo',)}), ('先の無いsymlink', {'links': {'fake/foo': '@R/none'}}),
                      ('symlink', {'links': {'fake/foo': '@R/p.md'}}), ('FIFO', {'dirs': ('fake',), 'fifos': ('fake/foo',)})):
        add(f'PATHの物[{label}]', over(), env={'PATH': '@R/fake:@OBS:/usr/bin:/bin'}, setup=layout(**kw), **local)
    add('PATHの物[入れないフォルダ]', over(), env={'PATH': '@R/fake:@OBS:/usr/bin:/bin'}, **local,
        setup=layout(files={'fake/foo': b'x'}, modes={'fake/foo': 0o755, 'fake': 0o600}))
    add('PATHの物[実行権限なしの後に在る]', over(), env={'PATH': '@R/fake:@R/t:@OBS:/usr/bin:/bin'}, **local,
        setup=layout(files={'fake/foo': b'x', 't/foo': b'x'}, modes={'t/foo': 0o755}))
    here = script_file('work/foo', 'work/b/foo')
    for label, value in (('空の要素', '@OBS::/usr/bin:/bin'), ('先頭が空', ':@OBS:/usr/bin:/bin'), ('相対', 'b:@OBS:/usr/bin:/bin'), ('.', '.:@OBS:/usr/bin:/bin'),
                         ('相対の..', '../work/b:@OBS:/usr/bin:/bin'), ('無いフォルダ', '@R/none:@OBS:/usr/bin:/bin'), ('ファイル', '@R/p.md:@OBS:/usr/bin:/bin')):
        add(f'PATHの要素[{label}]', over(), env={'PATH': value}, setup=here, **local)
    for label, value, env in (('~', '~/b', {}), ('~だけ', '~', {}), ('~でHOMEなし', '~/b', {'HOME': None}), ('~でHOMEが空', '~/b', {'HOME': ''})):
        add(f'PATHの要素[{label}]', over(), env={'PATH': value + ':@OBS:/usr/bin:/bin', **env}, setup=script_file('home/b/foo', 'home/foo'), **local)
    add('PATHなし', over(), env={'PATH': None}, copy_wc=True, **local)
    add('PATHなし-見つかる', over('cat --ro'), env={'PATH': None}, copy_wc=True, **local)
    add('codexが無い', D, runners=())
    add('codexが無い-境界の起動', VALID, runners=())
    add('fooが無い-境界の起動', over(dry=False), runners=())
    return add.cases


def group_judge_host():
    add = Group('判定 2')
    flags = ('CLAUDECODE', 'CODEX_SANDBOX', 'CURSOR_AGENT')
    for count in range(4):
        for names in itertools.combinations(flags, count):
            env = {name: '1' for name in names}
            for label, args in (('codex', D), ('cursor-agent', ['--runner', 'cursor-agent', '--prompt-file', P, '--dry-run']),
                                ('claude', over('claude --ro', runner='claude')), ('上書きcodex', over('codex --ro'))):
                add(f'{"+".join(names) or "なし"}-{label}', args, env=env, runners=('codex', 'cursor-agent', 'claude', 'foo'))
    add('指標が空', D, env={name: '' for name in flags})
    add('境界とCLAUDECODE', VALID, env={'CLAUDECODE': '1'})
    for label, value in (('claude', 'claude'), ('codex', 'codex'), ('空', ''), ('複数行', 'claude\ncodex'), ('後ろの改行', 'codex\n'), ('後ろの改行2つ', 'codex\n\n'),
                         ('前の改行', '\ncodex'), ('後ろの空白', 'codex '), ('改行だけ', '\n\n'), ('大文字', 'Codex'), ('逆斜線', 'a\\nb'), ('書式', '%s%d'), ('é', 'é'),
                         ('zzz', 'zzz')):
        add(f'HOST_CLI[{label}]', D, env={'DEV_WORKFLOW_HOST_CLI': value})
        add(f'HOST_CLI[{label}]-CODEX_SANDBOX', D, env={'DEV_WORKFLOW_HOST_CLI': value, 'CODEX_SANDBOX': '1'})
        add(f'HOST_CLI[{label}]-上書き', over('foo --ro'), env={'DEV_WORKFLOW_HOST_CLI': value})
    tools = ('env', 'npx', 'bunx', 'pnpx', 'nice', 'stdbuf', 'command', 'time', 'xargs')
    host = {'DEV_WORKFLOW_HOST_CLI': 'codex'}
    # stdbuf は Mac に無い。Linux では本物が見つかるので、機械に依らないように、観測用の置き場にも置く。
    more = dict(env=host, runners=('codex', 'foo', *tools[:4], 'stdbuf'))
    for tool in tools:
        add(f'包み[{tool}]', over(f'{tool} codex --ro'), **more)
        add(f'包み[{tool}]-外れ', over(f'{tool} foo --ro'), **more)
    for value in ('env A=1 codex --ro', 'env -i codex --ro', 'env env npx codex --ro', 'env -u X codex --ro', 'env A=1 --ro', 'env --ro', 'A=1 codex --ro',
                  'nice -n 5 codex --ro', '@OBS/codex --ro', 'env @OBS/codex --ro', '/usr/bin/env codex --ro', 'env ./x=1 codex --ro', 'env / --ro', 'env // --ro',
                  'npx -y codex --ro', 'env codex/ --ro', 'env <プロンプト> --ro', '-v codex --ro', '-z --ro', '-- --ro', '--help --ro', '-a -s --ro'):
        add(f'実体の名[{value}]', over(value), **more)
        add(f'実体の名[{value}]-道具', over(value), env={**host, **EUC}, runners=more['runners'], measured='プロンプト' in value)
    add('ランナーの名と同じ', over('foo --ro', runner='codex2'), env={'DEV_WORKFLOW_HOST_CLI': 'codex2'})
    add('BINの名と同じ', over('@R/t/zzz=1 --ro'), env={'DEV_WORKFLOW_HOST_CLI': 'zzz=1'}, setup=script_file('t/zzz=1'))
    add('876行だけで当たる', over('env --ro', runner='y'), env={'DEV_WORKFLOW_HOST_CLI': 'env'})
    return add.cases


def group_judge_flag():
    add = Group('判定 3')
    for label, command, flag in (
            ('1語', 'foo a --ro b', '--ro'), ('2語', 'foo --sandbox read-only', '--sandbox read-only'), ('3語', 'foo a b c d', 'a b c'),
            ('2語-離れている', 'foo --sandbox x read-only', '--sandbox read-only'), ('2語-逆', 'foo read-only --sandbox', '--sandbox read-only'),
            ('2語-a=b', 'foo --sandbox=read-only', '--sandbox read-only'), ('2語-a=bが先頭', '--sandbox=read-only', '--sandbox read-only'),
            ('3語-a=b=c', 'foo a=b=c', 'a b c'), ('3語-a=b c', 'foo a=b c', 'a b c'), ('3語-a b=c', 'foo a b=c', 'a b c'), ('1語-a=b', 'foo --ro=1', '--ro'),
            ('1語の指定-a=b', 'foo --ro 1', '--ro=1'), ('部分だけ', 'foo --rox', '--ro'), ('部分だけ-前', 'foo x--ro', '--ro'), ('2語の頭だけ', 'foo a', 'a b'),
            ('2語の末尾が印', 'foo a', 'a <プロンプト>'), ('印', 'foo', '<プロンプト>'), ('印-{prompt}', 'foo {prompt} b', '<プロンプト>'), ('最初の語', 'foo', 'foo'),
            ('全部の語', 'foo a', 'foo a <プロンプト>'), ('長すぎる指定', 'foo a', 'foo a <プロンプト> b'), ('途中から一致', 'foo a a b', 'a b'), ('空の一致なし', 'foo', '--ro'),
            ('{prompt}', 'foo --ro {prompt}', '--ro'), ('--prompt={prompt}', 'foo --ro --prompt={prompt}', '--ro'), ('-p={prompt}', 'foo --ro -p={prompt}', '--ro'),
            ('ほかの形の{prompt}', 'foo --ro --p={prompt} x{prompt}', '--ro'), ('{prompt}が2つ', 'foo {prompt} --ro {prompt}', '--ro'),
            ('--promptの印', 'foo --prompt={prompt}', '--prompt=<プロンプト>'), ('--promptの2語', 'foo --prompt={prompt}', '--prompt <プロンプト>'),
            ('{model}で消える', 'foo --ro {model}', '--ro'), ('{model}で別の語が消える', 'foo --ro -m {model}', '--ro'), ('{model}の前が値', 'foo --ro a {model}', '--ro'),
            ('{model}が2つ', 'foo --ro -m {model} {model}', '--ro'), ('{model}で2つ消える', 'foo -a --ro {model} {model}', '--ro'), ('ほかの形の{model}', 'foo --ro -m={model}', '--ro'),
            ('大文字', 'foo --RO', '--ro'), ('glob', 'foo abc', 'a*'), ('é', 'foo --é', '--é')):
        add(label, over(command, flag))
        add(f'{label}-model', over(command, flag, '--model', 'm1'))
        add(f'{label}-境界の起動', over(command, flag, dry=False))
    return add.cases


def group_swaps():
    add = Group('差し替え')
    put = lambda label, point, swap, args=None, **kw: add(  # noqa: E731
        f'{point}[{label}]', args or D, stop=(point, None), swap=swap, **kw)
    out = {'setup': layout(dirs=('out',))}
    both = {'setup': layout(dirs=('out', REVIEWS))}
    outside = D + ['--log-file', '@R/o/l/x.md']
    named = D + ['--log-file', 'l/x.md']
    put('cwdを消す', 'dirname', remove_tree('work'), named)
    put('置き場に物を置く', 'basename', swapped(folder('work/l'), write('work/l/x.md')), named)
    put('置き場をsymlinkに', 'basename', link('work/l', '@R/out'), named, **out)
    for nth, place in ((1, 'work/.claude'), (2, REVIEWS)):
        point = f'pin-mkdir-before:{nth}'
        put('symlinkを置く', point, link(place, '@R/out'), **out)
        put('先の無いsymlinkを置く', point, link(place, '@R/none'))
        put('ファイルを置く', point, write(place))
        put('フォルダを置く', point, folder(place))
        put('親を書けなく', point, mode_of(os.path.dirname(place), 0o555))
    put('ファイルを置く--log-file', 'pin-mkdir-before:2', write('work/a/b'), D + ['--log-file', 'a/b/c.md'])
    put('symlinkを置く--log-file', 'pin-mkdir-before', link('work/a', '@R/out'), D + ['--log-file', 'a/b/c.md'], **out)
    put('ファイル', 'outside-mkdir-before', write('o'), outside)
    put('symlink', 'outside-mkdir-before', link('o', '@R/out'), outside, **out)
    put('入れないフォルダ', 'outside-mkdir-before', swapped(folder('o'), mode_of('o', 0o000)), outside)
    # pin-cd-before・pin-pwd-before: 1 回目は基点、2 回目は .claude、3 回目は reviews。
    put('基点を消す', 'pin-cd-before:1', move('work', 'work2'))
    put('基点をsymlinkへ', 'pin-cd-before:1', swapped(move('work', 'work2'), link('work', '@R/work2')))
    put('基点を別の物へ', 'pin-cd-before:1', swapped(move('work', 'work2'), link('work', '@R/out')), **out)
    put('基点に入れなく', 'pin-cd-before:1', mode_of('work', 0o600))
    for nth, place in ((2, 'work/.claude'), (3, REVIEWS)):
        point = f'pin-cd-before:{nth}'
        put('消す', point, remove_folder(place) if nth == 3 else move(place, 'work/gone'), **both)
        put('外のsymlinkへ', point, swapped(move(place, 'work/moved'), link(place, '@R/out')), **both)
        put('元を指すsymlinkへ', point, swapped(move(place, 'work/moved'), link(place, '@R/work/moved')), **both)
        put('入れなく', point, mode_of(place, 0o444), **both)
        put('読めなく', point, mode_of(place, 0o333), **both)
        put('ファイルへ', point, swapped(move(place, 'work/moved'), write(place)), **both)
    for nth, place in ((1, 'work'), (2, 'work/.claude'), (3, REVIEWS)):
        point = f'pin-pwd-before:{nth}'
        put('改名してsymlink', point, swapped(move(place, 'moved'), link(place, '@R/moved')), **both)
        put('改名して外のsymlink', point, swapped(move(place, 'moved'), link(place, '@R/out')), **both)
        put('改名だけ', point, move(place, 'moved'), **both)
        put('改名して別のフォルダ', point, swapped(move(place, 'moved'), folder(place)), **both)
    one = FIRST_LOG
    put('通常ファイル', 'open-before', write(one, b'keep\n'))
    put('先の無いsymlink', 'open-before', link(one, '@R/out/none'), **out)
    put('外のファイルのsymlink', 'open-before', link(one, '@R/p.md'))
    put('/dev/nullのsymlink', 'open-before', link(one, '/dev/null'), expect=expect_code(2, 'ログを開けたが通常ファイルでない'))
    put('フォルダ', 'open-before', folder(one))
    put('置き場を書けなく', 'open-before', mode_of(REVIEWS, 0o555))
    put('置き場を改名', 'open-before', move(REVIEWS, 'moved'))
    put('置き場を改名してsymlink', 'open-before', swapped(move(REVIEWS, 'moved'), link(REVIEWS, '@R/out')), **out)
    put('読み手のいるFIFO', 'open-before', fifo(one), waits='reader')
    put('--log-fileに通常ファイル', 'open-before', write('work/l/x.md'), named)
    put('--log-fileに先の無いsymlink', 'open-before', link('work/l/x.md', '@R/none'), named)
    put('--log-fileに/dev/null', 'open-before', link('work/l/x.md', '/dev/null'), named)
    put('--log-fileの置き場を書けなく', 'open-before', mode_of('work/l', 0o555), named)
    put('--log-file-外に通常ファイル', 'open-before', write('o/l/x.md'), outside)
    put('--log-file-外の置き場をsymlinkへ', 'open-before', swapped(move('o/l', 'moved'), link('o/l', '@R/out')), outside, **out)
    put('--log-file-外の置き場を消す', 'open-before', remove_folder('o/l'), outside)
    for label, swap in (('改名', move('work', 'work2')), ('改名して別のフォルダ', swapped(move('work', 'work2'), folder('work'))),
                        ('改名して先を指すsymlink', swapped(move('work', 'work2'), link('work', '@R/work2'))),
                        ('改名して外を指すsymlink', swapped(move('work', 'work2'), link('work', '@R/out'))), ('入れなく', mode_of('work', 0o600))):
        put(f'cwdを{label}', 'open-before', swap, with_prompt(P, cwd='@R/home'), **out)
        put(f'cwdを{label}-外のログ', 'open-before', swap, with_prompt(P, '--log-file', '@R/o/l/x.md', cwd='@R/home'), **out)
    put('cwdを改名して別のフォルダ-長いプロンプト', 'open-before', swapped(move('work', 'work2'), folder('work')), setup=layout(prompt=LONG))
    put('cwdを消す-PWDが/proc', 'open-before', remove_tree('work'), with_prompt(P, '--log-file', '@R/o/l/x.md', cwd='@R/home'),
        env={'PWD': '/proc/self/cwd'}, mac_reason='/proc が無い')
    sub = with_prompt('sub/p2.md')
    subs = layout(files={'work/sub/p2.md': b'x\n'})
    for point in ('prompt-dirname', 'prompt-basename'):
        put('プロンプトのフォルダを改名', point, move('work/sub', 'work/gone'), sub, setup=subs)
        put('プロンプトのフォルダに入れなく', point, mode_of('work/sub', 0o600), sub, setup=subs)
        put('プロンプトのフォルダを改名-LC_ALL', point, move('work/sub', 'work/gone'), sub, setup=subs, env={'LC_ALL': 'xx_YY'})
        put('cwdを消す', point, remove_tree('work'), with_prompt('p2.md', cwd='@R/home'), setup=layout(files={'work/p2.md': b'x\n'}))
    logs = {'改名': move(one, 'moved.md'), '改名して改名先のsymlink': swapped(move(one, 'moved.md'), link(one, '@R/moved.md')),
            '改名して別の物のsymlink': swapped(move(one, 'moved.md'), link(one, '@R/p.md')),
            '改名してハードリンク': swapped(move(one, 'moved.md'), lambda root: os.link(root / 'moved.md', root / one)),
            '改名して別のファイル': swapped(move(one, 'moved.md'), write(one)), '消す': remove_file(one), '置き場を改名': move(REVIEWS, 'moved')}
    for label, action in logs.items():
        put(f'ログを{label}', 'date', action)
        put(f'ログを{label}-長いプロンプト', 'date', action, setup=layout(prompt=LONG))
        put(f'ログを{label}-境界', 'date', action, VALID)
        put(f'ログを{label}-プロンプトも消す', 'date', swapped(action, remove_file('p.md')))
        put(f'ログを{label}', 'cat-before', action, setup=layout(prompt=LONG))
        put(f'ログを{label}', 'wc-before', action, setup=layout(prompt=LONG))
    prompts = {'消す': remove_file('p.md'), 'フォルダへ': swapped(remove_file('p.md'), folder('p.md')), '読めなく': mode_of('p.md', 0o000),
               '長く': write('p.md', LONG), '空に': write('p.md', b''), '別のブロックに': write('p.md', b'z' + SCHEMA + b' '),
               'symlinkへ': swapped(move('p.md', 'q.md'), link('p.md', '@R/q.md'))}
    for label, action in prompts.items():
        put(f'プロンプトを{label}', 'date', action)
        put(f'プロンプトを{label}', 'cat-before', action)
        put(f'プロンプトを{label}-境界の起動', 'cat-before', action, VALID)
        put(f'プロンプトを{label}-上書き', 'cat-before', action, over('foo --ro', '--ro', '--target', 't1'))
        # 読んだ後の差し替えは、本文を変えない。旧版を読んだ後に止められる地点は 853 行の wc の前(817 行の cat の包みは、読む前に止まる)。
        put(f'プロンプトを{label}', 'wc-before', action)
    put('PATHのcodexを消す', 'wc', remove_file('obs/bin/codex'))
    put('PATHのcodexを消す', 'bin-basename', remove_file('obs/bin/codex'))
    put('PATHのfooを消す-2回目', 'bin-basename:2', remove_file('obs/bin/foo'), over('foo --ro a\rb'))
    return add.cases


def group_signals():
    add = Group('中止の信号')
    named, outside, relative = D + ['--log-file', 'l/x.md'], D + ['--log-file', '@R/o/l/x.md'], with_prompt('p2.md')
    local = {'setup': layout(files={'work/p2.md': b'x\n'})}
    quoted = over('foo --ro a\rb')
    host = {'env': {'DEV_WORKFLOW_HOST_CLI': 'zzz'}}
    points = (('dirname', named, {}), ('basename', named, {}), ('pin-mkdir', D, {}), ('pin-mkdir:2', D, {}), ('outside-mkdir', outside, {}),
              ('prompt-dirname', relative, local), ('prompt-basename', relative, local), ('date', D, {}), ('cat', D, {}), ('wc', D, {}),
              ('bin-basename', D, {}), ('bin-basename:2', D, host), ('bin-basename:2', quoted, {}))
    for name in SIGNALS:
        for index, (point, args, kw) in enumerate(points):
            tag = f'{point}{"-cut" if index == len(points) - 1 else ""}[{name}]'
            add(tag, args, stop=(point, name), **kw)
            add(f'{tag}-無視', args, stop=(point, name), ignore=(SIGNALS[name],), **kw)
        for point in ('date', 'cat', 'wc'):
            add(f'{point}[{name}]-境界の起動', VALID, stop=(point, name))
            add(f'{point}[{name}]-LC_ALL', D, stop=(point, name), env={'LC_ALL': BAD})
            add(f'{point}[{name}]-model', D + ['--model', 'm'], stop=(point, name))
            add(f'{point}[{name}]-ログを消す', D, stop=(point, name), swap=remove_file(FIRST_LOG))
            add(f'{point}[{name}]-ログをsymlinkへ', D, stop=(point, name),
                swap=swapped(move(FIRST_LOG, 'moved.md'), link(FIRST_LOG, '@R/moved.md')))
        for stream in ('devfull', 'closed'):
            add(f'pin-mkdir[{name}]-stderr{stream}', D, stop=('pin-mkdir', name), stderr=stream)
            add(f'pin-mkdir[{name}]-stderr{stream}-PIPE無視', D, stop=('pin-mkdir', name), stderr=stream, ignore=(signal.SIGPIPE,))
        add(f'cat[{name}]-読めない', D, stop=('cat', name), setup=layout(modes={'p.md': 0o000}))
        add(f'prompt-dirname[{name}]-cdの失敗', with_prompt('sub/p2.md'), stop=('prompt-dirname', name), swap=move('work/sub', 'work/gone'),
            setup=layout(files={'work/sub/p2.md': b'x\n'}))
        # 読み手のいない FIFO・書き手のいない FIFO: open で待っている間の信号。
        add(f'open-before[{name}]-FIFOで待つ', D, stop=('open-before', name), swap=fifo(FIRST_LOG), waits='signal')
        add(f'open-before[{name}]-FIFOで待つ-無視', D, stop=('open-before', name), swap=fifo(FIRST_LOG), waits='ignored', ignore=(SIGNALS[name],))
        add(f'cat-before[{name}]-プロンプトのFIFOで待つ', D, stop=('cat-before', name), swap=swapped(remove_file('p.md'), fifo('p.md')), waits='writer')
        add(f'無視{name}-境界まで', VALID, ignore=(SIGNALS[name],))
        add(f'無視{name}-usage', ['--runner'], ignore=(SIGNALS[name],))
        for ignored in SIGNALS:
            add(f'date[{name}]-無視{ignored}', D, stop=('date', name), ignore=(SIGNALS[ignored],))
        for point in ('dirname', 'prompt-dirname'):
            add(f'{point}-道具[{name}]', with_prompt('p2.md', '--log-file', 'l/x.md'), stop=(point, name), env=EUC, **local)
    tools = with_prompt('p2.md', '--log-file', 'l/x.md')
    add('全部無視-境界まで', VALID, ignore=tuple(SIGNALS.values()))
    add('CHLD無視-境界まで', VALID, ignore=(signal.SIGCHLD,))
    add('CHLD無視-道具', tools, ignore=(signal.SIGCHLD,), env=EUC, needs=('dirname', 'basename'), **local)
    add('CHLD止め-道具', tools, block=(signal.SIGCHLD, signal.SIGUSR1), env=EUC, needs=('dirname', 'basename'), **local)
    add('PIPE無視-道具', tools, ignore=(signal.SIGPIPE, signal.SIGQUIT), env=EUC, needs=('dirname', 'basename'), **local)
    return add.cases


def group_faults():
    add = Group('書き込みの故障')
    pipe, xfsz = (signal.SIGPIPE,), (signal.SIGXFSZ,)
    flows = (('usage', ['--runner'], {}), ('help', ['--help'], {}), ('fail_usage', ['--runner', 'codex'], {}), ('die5', over(flag=None), {}),
             ('[の文', D + ['--probe-timeout', '99999999999999999999'], {}), ('dirname', D + ['--log-file', '-x'], {}), ('境界', VALID, {}),
             ('dry-run', D, {}), ('dry-run-上書き', over(), {}), ('dry-run-LC_ALL', D, {'env': {'LC_ALL': 'xx_YY'}}),
             ('die12', D, {'setup': layout(prompt=LONG)}), ('817', D, {'setup': layout(modes={'p.md': 0o000})}),
             ('NUL', D, {'setup': layout(prompt=b'a\0b')}), ('basename', over('-v --ro'), {}), ('not-found', over('none --ro'), {}))
    for label, args, kw in flows:
        for stream in ('devfull', 'closed'):
            for names in (('stdout',), ('stderr',), ('stdout', 'stderr')):
                for suffix, ignore in (('', ()), ('-PIPE無視', pipe)):
                    if stream == 'devfull' and ignore:
                        continue
                    add(f'{label}-{"+".join(names)}{stream}{suffix}', args, ignore=ignore, **dict.fromkeys(names, stream), **kw)
    usage = len(USAGE)
    head = len('ERROR [usage] --runner に値が必要です\n'.encode())
    sizes = {'usage': (0, 10, head - 1, head, head + 1, 4095, 4096, 4097, head + 4096, 8192, usage, usage + head - 1, usage + head),
             'fail_usage': (0, 5, 20, 1000), 'die5': (0, 30, 1000), '境界': (0, 10, 50, 1000), 'dry-run': (0, 1, 20, 1000), '[の文': (0, 30, 120, 200),
             'dirname': (0, 10, 40, 80), 'basename': (0, 200, 900)}
    for label, args, kw in flows:
        for size in sizes.get(label, ()):
            add(f'{label}-FSIZE{size}', args, fsize=size, core0=True, **kw)
            add(f'{label}-FSIZE{size}-XFSZ無視', args, fsize=size, core0=True, ignore=xfsz, **kw)
    pipes = {'core0': True, 'stderr': 'pipe', 'stdout': 'pipe'}
    # ログの k 行目(0 から)。1 行目は空で、2 行目が実行日時。
    for index in (0, *range(2, 19)):
        for suffix, ignore in (('', ()), ('-XFSZ無視', xfsz)):
            add(f'ログの{index}行目{suffix}', D, fsize_line=(index, 5), ignore=ignore, **pipes)
    add('ログの1行目', D, fsize_line=(1, 0), ignore=xfsz, **pipes)
    for delta in (0, 1, 4, 10, 18, 19):
        add(f'ログの日時の{delta}バイト', D, fsize_line=(2, len('- 実行日時: '.encode()) + delta), ignore=xfsz, **pipes)
    add('ログの6行目-境界の起動', VALID, fsize_line=(6, 5), ignore=xfsz, **pipes)
    add('ログの6行目-LC_ALL', D, fsize_line=(6, 5), ignore=xfsz, env={'LC_ALL': 'xx_YY'}, **pipes)
    add('ログの6行目-外の置き場', D + ['--log-file', '@R/o/x.md'], fsize_line=(6, 5), ignore=xfsz, **pipes)
    for stream in ('devfull', 'closed'):
        for suffix, ignore in (('', ()), ('-PIPE無視', pipe)):
            more = {'stderr': stream, 'ignore': ignore}
            add(f'787のcdの失敗-stderr{stream}{suffix}', with_prompt('sub/p2.md'), stop=('prompt-dirname', None), swap=move('work/sub', 'work/gone'),
                setup=layout(files={'work/sub/p2.md': b'x\n'}), **more)
            add(f'通常ファイルでない-stderr{stream}{suffix}', D, stop=('open-before', None), swap=link(FIRST_LOG, '/dev/null'), **more)
            add(f'固定できない-stderr{stream}{suffix}', D, setup=layout(links={REVIEWS: '@R/home'}), **more)
    return add.cases


def all_bytes_name():
    return bytes(range(0x80, 0x100))


def group_locale():
    add = Group('地域設定', measured=True)
    settings = (
        ('C', {'LC_ALL': 'C'}), ('C.UTF-8', loc(LC_ALL='cutf8')), ('ja_JP.UTF-8', loc(LC_ALL='jautf8')), ('ja_JP.UTF-8-LOCPATHなし', {'LC_ALL': '@{jautf8}'}),
        ('LANG=ja+MESSAGES=C', loc(LANG='jautf8', LC_MESSAGES='C')), ('LANG=C+MESSAGES=ja', loc(LANG='C', LC_MESSAGES='jautf8')),
        ('LANGUAGE=fr:ja', loc(LANG='jautf8', LANGUAGE='fr:ja')), ('LANGUAGE=C:ja', loc(LANG='jautf8', LANGUAGE='C:ja')), ('入っていない', {'LC_ALL': BAD}),
        ('入っていない+LANGUAGE=ja', {'LC_ALL': BAD, 'LANGUAGE': 'ja'}), ('eucJP', EUC), ('eucJP-LC_ALL', loc(LC_ALL='eucjp')), ('ISO-8859-1', loc(LC_ALL='iso1')),
        ('en_US.UTF-8', loc(LC_ALL='enutf8')),
    )
    one = layout(files={'work/sub/p2.md': b'x\n'})
    for label, env in settings:
        for value in ('-x', '--help=x', '--zz', '-é', '--help', '--version', 'a/b.md'):
            add(f'{label}[--log-file {value}]', D + ['--log-file', value], env=env)
        for value in ('-v --ro', '-a -z --ro', '--help --ro', '-- --ro', '-é --ro'):
            add(f'{label}[basename {value}]', over(value), env=env)
        add(f'{label}[既存]', D + ['--log-file', 'plain.md'], env=env, setup=layout(files={'work/plain.md': b'x'}))
        add(f'{label}[読めないプロンプト]', env=env, setup=layout(modes={'p.md': 0o000}))
        add(f'{label}[プロンプトがフォルダへ]', env=env, stop=('cat-before', None), swap=swapped(remove_file('p.md'), folder('p.md')))
        add(f'{label}[境界]', VALID, env=env)
        add(f'{label}[長いプロンプト]', env=env, setup=layout(prompt=LONG))
        add(f'{label}[使い方]', ['--runner'], env=env)
        if label == 'LANG=C+MESSAGES=ja':
            continue   # bash 自身の行の訳が 1 字ずつ `?` になり、英語の原文へ戻せない。道具の文だけを比べる。
        add(f'{label}[787のcdの失敗]', with_prompt('sub/p2.md'), stop=('prompt-dirname', None), swap=move('work/sub', 'work/gone'), setup=one, env=env)
        add(f'{label}[780のcdの失敗]', with_prompt(P, cwd='@R/home'), stop=('open-before', None), swap=move('work', 'work2'), env=env)
        add(f'{label}[[の文]', D + ['--probe-timeout', '99999999999999999999'], env=env)
        add(f'{label}[NULの警告]', env=env, setup=layout(prompt=b'a\0b'))
        add(f'{label}[printfの失敗]', env=env, stdout='devfull')
        for name in ('TERM', 'INT'):
            add(f'{label}[817の間の{name}]', stop=('cat', name), env=env)
    # フォルダの形の地域設定: 旧版と全部同じになる 4 つの名前と、Rust が止まる名前・壊れたデータ(管理担当の決定)。
    flows = (('dry-run', D), ('語', over(CODESET_COMMAND)), ('--log-file', D + ['--log-file', '-x']), ('道具', D + ['--log-file', 'l/x.md']), ('境界', VALID),
             ('使い方', ['--runner']))
    folders = [('DIR', value) for value in (*FOLDER_CODESETS, 'zh_CN.UTF-8')]
    folders += [(f'BAD-{kind}', value) for kind in BROKEN_DATA for value in ('zh_CN', 'ja_JP', 'ja_JP.eucJP')]
    for place, value in folders:
        for label, args in flows:
            env = {'LOCPATH': f'@LOC{place}', 'LC_ALL': value}
            stops = not supported(bash_codeset(Case('', '', [], env=env)))
            if label == '使い方' and stops:
                continue   # 443 行より前の終わり方は「動かさない文字コード」の群で見る
            if label == '--log-file' and stops:
                continue   # `-x` は 373 行の dirname の文が先に出る。443 行の所の止まり方だけを見る
            add(f'フォルダの形[{place}-{value}]-{label}', args, env=env)
    # cd の失敗の文の、非 ASCII の名前。
    names = {'é': 'é'.encode(), "q'é": "q'é".encode(), 'あ い': 'あ い'.encode(), '制御文字': b'a\x01\x1b\tb', 'U+3000': '\u3000'.encode(), 'U+0085': b'\xc2\x85',
             'U+200B': '\u200b'.encode(), '絵文字': '😀'.encode(), 'E9': b'\xe9', 'FF': b'\xff', 'EUCの字': b'\xa4\xa2', 'A1 A1': b'\xa1\xa1', '切れた字': b'\xe3\x81',
             '逆斜線': b'a\\b', '全部のバイト': all_bytes_name()}
    for key in ('C', 'cutf8', 'jautf8', 'eucjp', 'iso1', 'iso3', 'iso6', 'iso7', 'iso8', 'iso11'):
        picked = names if key in ('C', 'cutf8', 'eucjp', 'iso1') else {n: names[n] for n in ('é', 'E9', '全部のバイト')}
        for label, name in picked.items():
            add(f'cdの名前-{key}[{label}]', with_prompt(name + b'/p2.md'), stop=('prompt-dirname', None), env=loc(LC_ALL=key),
                swap=move('work/' + os.fsdecode(name), 'work/gone'), setup=layout(files={'work/' + os.fsdecode(name) + '/p2.md': b'x\n'}))
    # 入っていない LC_ALL の警告(起動時と、243・246 行の probe_read)。
    for value in (BAD, 'xx_YY', 'a/b'):
        for label, args, kw in (('dry-run', D, {}), ('dry-run-model', D + ['--model', 'm'], {}), ('上書き', over(), {}), ('上書き-model', over('foo --ro {model}', '--ro', '--model', 'm'), {}),
                                ('長いプロンプト', D, {'setup': layout(prompt=LONG)}), ('長いプロンプト-model', D + ['--model', 'm'], {'setup': layout(prompt=LONG)}),
                                ('境界', VALID, {}), ('not-found', over('none --ro'), {}), ('self-host', D + ['--model', 'm'], {'env': {'CODEX_SANDBOX': '1'}})):
            add(f'入っていないLC_ALL[{value}]-{label}', args, **{**kw, 'env': {**kw.get('env', {}), 'LC_ALL': value}})
    return add.cases


# 文字コードの決め方の値。None は未設定。
CODESET_VALUES = (None, '', 'C', 'POSIX', '@{cutf8}', 'C.utf8', '@{eucjp}', 'ja_JP', 'en_US', 'UTF-8', 'xx_YY', '@{jautf8}')
GBK_VALUES = (None, '', 'C', 'POSIX', '@{cutf8}', '@{eucjp}', 'xx_YY')


def codeset_env(**values):
    return {'LOCPATH': '@LOC', **{name: value for name, value in values.items() if value is not None}}


CODESET_COMMAND = b'foo --ro a\xe3\x80\x80b a\xa1\xa1b \xe9z'
CODESET_PROMPT = 'é'.encode() * 2500 + SCHEMA + '\u3000'.encode() + b' ' * 4094 + '\u3000'.encode()


def group_codeset():
    add = Group('文字コードの決め方', measured=True)
    shown = lambda env: '・'.join(f'{k}={v}' for k, v in env.items() if k != 'LOCPATH') or 'なし'  # noqa: E731
    seen = set()

    def one(kind, env):
        name = f'{kind}[{shown(env)}]'
        if name in seen:
            return
        seen.add(name)
        if kind == '目印':
            add(name, over(CODESET_COMMAND), env=env, setup=layout(prompt=CODESET_PROMPT))
        elif kind == '切れた字':
            add(name, over(b'foo \xe3\n--ro'), env=env)
        else:
            add(name, with_prompt(b'\xe9d/p2.md'), env=env, stop=('prompt-dirname', None), swap=move('work/\udce9d', 'work/gone'),
                setup=layout(files={'work/\udce9d/p2.md': b'x\n'}))

    for value, lang in itertools.product(CODESET_VALUES, CODESET_VALUES):
        one('目印', codeset_env(LC_CTYPE=value, LANG=lang))
        one('目印', codeset_env(LC_ALL=value, LANG=lang))
        one('切れた字', codeset_env(LC_CTYPE=value, LANG=lang))
    for time_name, ctype, lang in itertools.product(('xx_YY', 'C', '@{eucjp}'), (None, '@{cutf8}', 'ja_JP', 'xx_YY'), (None, 'C', '@{eucjp}', 'en_US', 'xx_YY')):
        one('目印', codeset_env(LC_CTYPE=ctype, LANG=lang, LC_TIME=time_name))
    for value, ctype in itertools.product(('', 'xx_YY', '@{cutf8}', 'C'), ('@{eucjp}', 'UTF-8', 'C', 'en_US')):
        one('目印', codeset_env(LC_ALL=value, LC_CTYPE=ctype, LANG='ja_JP'))
    for value in CODESET_VALUES:
        for name in ('LC_ALL', 'LC_CTYPE', 'LANG'):
            one('切れた字', codeset_env(**{name: value}))
            one('cdの名前', codeset_env(**{name: value}))
    for value in GBK_VALUES:
        for env in (codeset_env(LC_ALL='@{gbk}', LANG=value), codeset_env(LC_CTYPE='@{gbk}', LANG=value), codeset_env(LC_CTYPE=value, LANG='@{gbk}'),
                    codeset_env(LC_ALL=value, LANG='@{gbk}'), codeset_env(LC_CTYPE='@{gbk}', LANG='@{gbk}', LC_TIME=value)):
            one('目印', env)
    add('完了条件14-GBK', VALID[:4] + ['--dry-run'], env=codeset_env(LC_ALL='@{gbk}'))
    add('完了条件14-LC_CTYPE=UTF-8', VALID[:4] + ['--dry-run'], env={'LC_CTYPE': 'UTF-8'}, expect=expect_code(0))
    return add.cases


UNSUPPORTED = ('sjis', 'gbk', 'euckr', 'koi8r', 'cp1251', 'gb18030', 'tcvn')


def group_unsupported():
    add = Group('動かさない文字コード')
    for key in UNSUPPORTED:
        env = loc(LC_ALL=key)
        for label, args, kw in (('普通', D, {}), ('普通-境界の起動', VALID, {}), ('上書き', over(), {}), ('上書き-境界の起動', over(dry=False), {}),
                                ('--log-file', D + ['--log-file', 'l/x.md'], {}), ('長いプロンプト', D, {'setup': layout(prompt=LONG)}),
                                ('空白だけのflag', over(flag=' '), {}), ('LANG', D, {'env': loc(LANG=key)}), ('LC_CTYPE', D, {'env': loc(LC_CTYPE=key)}),
                                ('非ASCIIの指定', over('foo --é あ', '--é'), {})):
            add(f'{key}-{label}', args, **{'env': env, **kw})
        add.early = True
        for label, args in (('値なし', ['--runner']), ('不明な引数', ['--zz']), ('runnerなし', ['--prompt-file', P]), ('プロンプトが無い', with_prompt('@R/none')),
                            ('時間', D + ['--run-timeout', '0']), ('既定表+command', D + ['--command', 'x']), ('flagなし', over(flag=None)),
                            ('既存の--log-file', D + ['--log-file', '@R/p.md'])):
            add(f'{key}-443行より前[{label}]', args, env=env, expect=expect_code(5 if label == 'flagなし' else 2))
        add.early = False
    return add.cases


def group_iso_failures():
    add = Group('ISO-8859 系の失敗', measured=True)
    unreadable = layout(modes={'p.md': 0o000})
    ready = layout(dirs=(REVIEWS,))
    for key in ('iso1', 'iso3', 'iso6', 'iso7', 'iso8', 'iso11'):
        env = loc(LC_ALL=key)
        add(f'{key}-817行', env=env, setup=unreadable)
        add(f'{key}-817行-境界の起動', VALID, env=env, setup=unreadable)
        add(f'{key}-817行-道具', with_prompt('p2.md', '--log-file', 'l/x.md'), env=env, setup=layout(files={'work/p2.md': b'x'}, modes={'work/p2.md': 0o000}))
        add(f'{key}-817行-model', D + ['--model', 'm'], env=env, setup=unreadable)
        for nth, place in ((2, 'work/.claude'), (3, REVIEWS)):
            add(f'{key}-713行[{nth}]', env=env, stop=(f'pin-pwd-before:{nth}', None), swap=move(place, 'moved'), setup=ready)
        add(f'{key}-690行', env=env, stop=('pin-pwd-before:1', None), swap=move('work', 'moved'))
        add(f'{key}-443行', over(flag=b'--ro\xe3'), env=env)
    for key in ('iso1', 'iso3'):
        for name in SIGNALS:
            for point in ('pin-mkdir', 'date', 'cat', 'wc'):
                add(f'{key}-信号[{point}-{name}]', env=loc(LC_ALL=key), stop=(point, name), measured=False)
    return add.cases


ENV_NAMES = ('TARGETS', 'CMD', 'RO_TOKENS', 'ln_out', 'bc_words', 'w', 't', 'iter', 'ln_rem', 'eb_i', 'eb_n', 'eb_tok', 'eb_b', 'a', 'qc_out')


def group_child_env():
    add = Group('子の環境')
    files = layout(files={'work/p2.md': b'x\n'})
    outer = {name: f'outer-{name}' for name in ENV_NAMES}
    tail = ['--log-file', 'l/m/x.md']
    for language, env in (('eucJP', EUC), ('ISO-8859-1', loc(LC_ALL='iso1'))):
        zzz = {**env, 'DEV_WORKFLOW_HOST_CLI': 'zzz'}
        for label, more in (('--log-fileあり', tail), ('--log-fileなし', [])):
            targets = ['--target', 't1', '--target', 't2']
            add(f'{language}-完了条件10-{label}', over('foo --ro', '--ro', *targets, *more, prompt='p2.md'), env={**zzz, **outer}, setup=files,
                needs=('basename',), expect=expect_host_basename(2))
            add(f'{language}-対象なし-{label}', over('foo --ro', '--ro', *more, prompt='p2.md'), env={**zzz, **outer}, setup=files, expect=expect_host_basename(2))
            add(f'{language}-包み-{label}', over('env -i A=1 foo --ro', '--ro', *more, prompt='p2.md'), env={**zzz, **outer}, setup=files, expect=expect_host_basename(3))
            add(f'{language}-618行-{label}', over('env --ro', '--ro', *more, prompt='p2.md'), env={**zzz, **outer}, setup=files)
            add(f'{language}-既定表-{label}', with_prompt('p2.md', *more), env={**zzz, **outer}, setup=files, expect=expect_host_basename(2))
            add(f'{language}-空の値-{label}', over('foo --ro', '--ro', *more, prompt='p2.md'), env={**zzz, **dict.fromkeys(ENV_NAMES, '')}, setup=files)
            add(f'{language}-境界-{label}', over('foo --ro', '--ro', *more, prompt='p2.md', dry=False), env={**zzz, **outer}, setup=files)
            everything = {name: f'v-{name}' for name in VARIABLES}
            add(f'{language}-旧スクリプトの全部の変数-{label}', over('foo --ro {model}', '--ro', *targets, *more, '--model', 'm', prompt='p2.md'),
                env={**zzz, **everything}, setup=files)
            add(f'{language}-番号が2-{label}', over('foo --ro', '--ro', *more, prompt='p2.md'), env={**zzz, **outer},
                setup=layout(files={'work/p2.md': b'x', f'{REVIEWS}/reviewer-x-iter1.md': b'k'}))
        # LINENO: 内部の変数と一緒に export したときだけ、dirname・basename の LINENO を外す。LINENO だけなら全部比べる。
        shown = {**zzz, 'LINENO': '9'}
        for label, extra in (('LINENOだけ', {}), ('LINENO+外の変数', {'ZZ_OUTER': 'z'}), ('LINENO+BIN', {'BIN': 'z'}), ('LINENO+CHILD_PID', {'CHILD_PID': 'z'}),
                             ('LINENO+全部の変数', {name: 'z' for name in VARIABLES})):
            add(f'{language}-{label}', over('foo --ro', '--ro', *tail, prompt='p2.md'), env={**shown, **extra}, setup=files, needs=('basename',))
    for name in ENV_NAMES:
        add(f'1つだけ[{name}]', over('foo --ro', '--ro', *tail, prompt='p2.md'), env={**EUC, 'DEV_WORKFLOW_HOST_CLI': 'zzz', name: 'only'}, setup=files)
    return add.cases


GROUPS = (group_startup, group_arguments, group_runner_model, group_override, group_read, group_quote, group_prompt_file, group_time, group_log_file,
          group_default_log, group_record, group_prompt_text, group_judge_exists, group_judge_host, group_judge_flag, group_swaps, group_signals,
          group_faults, group_locale, group_codeset, group_unsupported, group_iso_failures, group_child_env)
MEASURED_GROUPS = ('プロンプトの組み立て', '値の読み方', '語の引用', '地域設定', '文字コードの決め方', 'ISO-8859 系の失敗')


# ---- Mac の範囲と、印(mac_measured) ----

def ascii_only(value):
    return all(byte < 0x80 for byte in b(value))


def utf8_name(value):
    try:
        b(value).decode('utf-8')
        return True
    except UnicodeDecodeError:
        return False


def needs_mark(case):
    """Mac の期待を Mac の bash で測るべきケースか(設計の mac_measured の決まり)。例外は、動かさない文字コードと、ISO-8859 系の
    中止の信号と、固定した期待で確かめるケース(kept)の 3 つだけ。"""
    if case.alone:
        return False
    if case.group in MEASURED_GROUPS:
        return not (case.group == 'ISO-8859 系の失敗' and case.stop is not None and case.stop[1] is not None)
    located = [value for name, value in locale_values(case).items() if name != 'LOCPATH' and value not in NO_LOCALE]
    if not located or not supported(bash_codeset(case)):
        return False
    words = [*case.args, *(case.raw_env or ()), *((v for v in (case.env or {}).values() if v is not None)),
             *getattr(case.setup, 'names', ()), *getattr(case.setup, 'contents', ())]
    return not all(ascii_only(word) for word in words)


def missing_marks(cases):
    """印の付け忘れと、付けてはいけない印。"""
    return [case.name for case in cases if case.measured != needs_mark(case)]


GLIBC_ZONES = ('TZのファイル[', 'TZDIR[', 'TZ[right/', 'TZ[不正-', 'TZ[大きな差]', 'TZ[月', 'TZ[週', 'TZ[曜日')
OWN_LINES = (FIXED_NAME + b': ', b'bash: ', b'shell-init: ', b'job-working-directory: ', b'pwd: ')
TOOL_LINE = re.compile(rb'^(?:dirname|basename|cat|wc|cut|date|mkdir): ', re.M)


def static_mac_reason(case):
    """Mac で流さない理由(ケースの形から決まるもの)。無ければ None。"""
    if case.mac_reason:
        return case.mac_reason
    values = [b(v) for v in (*(v for v in (case.env or {}).values() if v is not None), *(case.raw_env or ()))]
    if any(b'@LOCDIR' in value or b'@LOCBAD-' in value for value in values):
        return 'localedef と LOCPATH が要る地域設定(フォルダの形・壊れたデータ)'
    if any(b'@{%s}' % key.encode() in value for key, names in LOCALES.items() if names[1] is None for value in values):
        return 'localedef で作る地域設定(Mac の OS に無い)'
    names = [*getattr(case.setup, 'names', ()), last_value(case.args, b'--log-file') or b'', last_value(case.args, b'--cwd') or b'']
    if not all(utf8_name(name) for name in names):
        return 'UTF-8 でないバイトの名前(APFS が拒む)'
    if 'devfull' in (case.stdout, case.stderr):
        return '/dev/full が無い'
    if case.fsize_line is not None:
        return 'ログを RLIMIT_FSIZE で切る位置は根のパスの長さに依る(固定期待と照らせない)'
    if case.fsize is not None:
        return '書き込みの途中で切れる位置は glibc の stdio の溜め方に依る(基準の版)'
    if case.legacy_env is not None or case.label.startswith(GLIBC_ZONES):
        return 'glibc に固有の時刻帯(right/・壊れたファイル・不正な書式)'
    if case.cwd == 'GONE':
        return '起動時に cwd が消えた起動の getcwd の文は glibc に依る(基準の版)'
    if case.measured:
        return None
    if case.stop and case.point in ('dirname', 'basename'):
        return '罠の前の信号の時点は基準の bash で測った(基準の版)'
    if case.raw_env is not None:
        return '子の環境の表は基準の bash 5.2.21 で測った(基準の版)'
    return None


def dynamic_mac_reason(case, old):
    """Linux の旧版の結果から決まる、Mac で流さない理由(基準の版の文が出るケース)。無ければ None。"""
    if TOOL_LINE.search(old.stderr) or any(r['argv'][1:2] and r['argv'][1].startswith(b'-') for r in old.records.get('dirname', [])):
        return 'GNU の道具の文が出る(Mac は BSD の道具)'
    if case.measured:
        return None
    if tools_launched(case):
        return '子の環境と道具の起動の記録は、基準の bash と道具で測った(基準の版)'
    if any(line.startswith(OWN_LINES) for line in old.stderr.replace(str(OLD).encode() + b': ', FIXED_NAME + b': ').split(b'\n')):
        return 'bash 自身の行が出る(文は基準の bash 5.2.21 で決まる)'
    return None


def load_mac_list():
    return json.loads(MAC_UNPERFORMED.read_text(encoding='utf-8'))['cases'] if MAC_UNPERFORMED.is_file() else {}


@functools.lru_cache(maxsize=None)
def every_case():
    cases = [case for make in GROUPS for case in make()]
    names = [case.name for case in cases]
    duplicates = sorted({name for name in names if names.count(name) > 1}) if len(set(names)) != len(names) else []
    if duplicates:
        raise AssertionError(f'ケースの名前が重なる: {duplicates[:5]}')
    forgotten = missing_marks(cases)
    if forgotten:
        raise AssertionError(f'mac_measured の印が決まりと違う: {len(forgotten)} 件 {forgotten[:5]}')
    if len(SOH_CASES) != 7 or set(SOH_CASES) - set(names):
        raise AssertionError(f'旧版の 0x01 を除くケースが、決まった 7 件でない: {sorted(set(SOH_CASES) - set(names))}')
    if len(WHOLE_USAGE_CASES) != 2 or set(WHOLE_USAGE_CASES) - set(SOH_CASES):
        raise AssertionError(f'使い方の文の違いを認めるケースが、決まった 2 件でない: {WHOLE_USAGE_CASES}')
    return tuple(cases)


def all_cases(scope):
    skipped = load_mac_list() if scope == 'mac' else {}
    return [case for case in every_case() if scope != 'mac' or not (static_mac_reason(case) or case.name in skipped)]


# ---- Mac の固定期待 ----
#
# - mac_fixed.json: 印の無いケース。基準の容器の範囲 full で旧版を流した結果から作る(Rust の出力は使わない)。
# - mac_measured.json: 印のあるケース。Mac の先の確かめで、組んだ bash 5.2.21 で旧版の全体を 2 回流して作る(--write-mac-measured)。
#   機種ごとに持つ。測るまでは空で、空のままの Mac の比較は不合格にする。
# どちらも、Rust の結果を compare_sides(旧版との比較と同じ規則)で比べる。

def machine():
    return 'simulated-linux' if LINUX_REAL else platform.machine()


LINUX_REAL = sys.platform.startswith('linux')
MAC_REASONS, MAC_OLD, MAC_SCOPE_NAMES = {}, {}, set()
UNBOUND_OLD = {}      # 273 行の件の、範囲 full の旧版の結果


def tree_changes(side):
    before, after = side.masked.initial, side.masked.tree
    return {key: list(after[key]) if key in after else None
            for key in sorted(set(before) | set(after)) if before.get(key) != after.get(key)}


def digest(prompt, root):
    return None if prompt is None else {'length': len(prompt.replace(str(root).encode(), base.ROOT_MARK)),
                                        'sha256': sha256_bytes(prompt.replace(str(root).encode(), base.ROOT_MARK))}


def outcome(case, root, side):
    """固定期待に書く、旧版の結果。境界の木は、旧版だけの一時フォルダを外した形。"""
    problems = list(side.masked.problems)
    if side.at_boundary:
        side.masked.tree = without_temporary(side.masked.tree, known_runner(case), problems)
    if problems or side.timed_out:
        raise Mismatch(f'旧版の結果を固定期待にできない: {problems[:2] or "時間切れ"}')
    code = side.returncode
    return {'returncode': code if code >= 0 else signal.Signals(-code).name, 'stdout': base.to_fixed_text(side.masked.stdout, root),
            'stderr': base.to_fixed_text(side.masked.stderr, root), 'marks': list(side.marks), 'boundary': side.at_boundary,
            'tree': tree_changes(side), 'prompt': digest(side.prompt, root)}


def mac_fixed_entry(case, root, old):
    """旧版の結果を Mac の固定期待の形にする。入れないときは理由の文字列を返す。"""
    for tool in ('dirname', 'basename'):
        if any(r['argv'][1:2] and r['argv'][1].startswith((b'-', b'//')) for r in old.records.get(tool, [])):
            return f'{tool} の値が - か // で始まる(GNU と Mac の BSD の {tool} で結果が違いうる)'
    if any(base.ERRNO_TEXT.search(data) for data in (old.stdout, old.stderr)):
        return 'C ライブラリの errno の文が出る(glibc と Mac の libSystem で文が違いうる)'
    try:
        return outcome(case, root, old)
    except Mismatch as error:
        return str(error)


def measured_entry(case, root):
    """印のあるケースを、この機械の bash で旧版を 2 回流して測る。"""
    old = run_side(case, root, legacy=True)
    again = run_side(case, root, legacy=True)
    problems = compare_old(case, root, old, again)
    if problems:
        raise Mismatch(f'旧版を 2 回流した結果が同じでない: {problems[:3]}')
    found = euc_old_problems(case, old)
    if found:
        raise Mismatch(found[0])
    failure = iso_failure(case, old)
    entry = outcome(case, root, old)
    entry['prompt'] = None if old.prompt is None else base64.b64encode(zlib.compress(old.prompt.replace(
        str(root).encode(), base.ROOT_MARK), 9)).decode()
    if tools_launched(case) and not mac_syntax_error(case, old):
        entry['launched'] = {tool: launched_argv(root, old.records.get(tool, [])) for tool in ('dirname', 'basename', 'cat')}
    if failure:
        entry['failed_line'] = int(UNBOUND.findall(old.stderr)[0][0])
        if mac_unbound_line(case) == '273':
            return entry    # 比べる相手は、固定した期待(mac_unbound.json)
        # ISO-8859 系の失敗と、Mac の UTF-8 の 713 行: 比べる相手は、同じ入力を C で流した旧版。どの行で終わったかも前提として書く。
        plain = run_side(in_c_locale(case), root, legacy=True)
        entry['plain'] = outcome(in_c_locale(case), root, plain)
        entry['plain']['prompt'] = None
        entry['plain']['stderr_codeset'] = 'C'
    return entry


def side_from_fixed(entry, root, rust):
    """固定期待から旧版の側を作る。木は、Rust の起動前の木に、旧版が変えたエントリ(伏せた後の値)を当てたもの。"""
    code = entry['returncode']
    code = code if isinstance(code, int) else -int(getattr(signal, code))
    tree = dict(rust.masked.initial)
    for key, value in entry['tree'].items():
        if value is None:
            tree.pop(key, None)
            continue
        kind, mode, content = value
        if kind == 'symlink' and (LINUX_REAL or mode == base.FIXED_LINK_MODE):
            mode = base.made_link_mode()   # symlink の mode は機械で違う(作るのは比較器だけ)
        tree[key] = (kind, mode, content)
    out, err = (base.from_fixed_text(entry[name], root) for name in ('stdout', 'stderr'))
    prompt = entry['prompt']
    if isinstance(prompt, str):
        prompt = zlib.decompress(base64.b64decode(prompt)).replace(base.ROOT_MARK, str(root).encode())
    masked = base.Masked(out, err, tree, dict(rust.masked.initial), [], [])
    side = Side(code, out, err, {}, {}, list(entry['marks']), 1, False, {}, entry['boundary'], masked=masked, prompt=prompt)
    side.from_fixed = True
    side.launched = entry.get('launched')
    return side


def compare_fixed(case, root, entry, rust):
    """Rust の結果を、固定期待(mac_fixed か mac_measured の 1 件)と比べる。"""
    if mac_unbound_line(case):
        return unbound_problems(case, root, entry, rust)
    if mac_euc_kind(case) in ('stops', 'runs', 'usage'):
        return euc_problems(case, root, entry, rust)
    if MAC_NAMES and not supported(mac_codeset(case)):
        # Mac でだけ、動かさない文字コードになる件。Rust は、ほかの動かさない文字コードと同じ形で止まる。
        return fixed_problems(dataclasses.replace(case, fixed=mac_codeset(case)), root, rust)
    old = side_from_fixed(entry, root, rust)
    plain = side_from_fixed(entry['plain'], root, rust) if entry.get('plain') else None
    if isinstance(old.prompt, dict):
        rust = dataclasses.replace(rust, prompt=digest(rust.prompt, root))
    return compare_sides(case, root, old, rust, None, plain, measured=True)


def mac_fixed_now(names):
    picked = {n: e for n, e in sorted(MAC_OLD.items()) if n in names}
    return {'about': 'Mac で Rust と比べる旧版の結果(基準の容器の範囲 full で旧版を流して作る。Rust の出力は使わない)。印のある'
                     'ケースは mac_measured.json に置く。unperformed は範囲 mac のうち固定期待に入れないケースと理由',
            'cases': {n: e for n, e in picked.items() if isinstance(e, dict)},
            'unperformed': {n: e for n, e in picked.items() if isinstance(e, str)}}


MAC_GROUPS = ('引数', '上書き', '--log-file', '既定名のログ', '記録と dry-run', 'プロンプトの組み立て', '判定 1', '判定 2', '判定 3', '値の読み方', '語の引用',
              '地域設定', '文字コードの決め方', 'ISO-8859 系の失敗', '差し替え', '中止の信号')


def check_mac_groups(cases):
    """Mac の範囲に、決まった群のケースが 1 件以上あること。"""
    present = {case.group for case in cases}
    return [f'Mac の範囲に、群 {group} のケースが 1 件も無い' for group in MAC_GROUPS if group not in present]


def check_mac_fixed(names):
    now = mac_fixed_now(names)
    fixed = json.loads(MAC_FIXED.read_text(encoding='utf-8')) if MAC_FIXED.is_file() else {}
    problems = []
    if set(names) - set(MAC_OLD):
        problems.append(f'範囲 mac のケースの旧版の結果を集められない: {sorted(set(names) - set(MAC_OLD))[:4]}')
    for key in ('cases', 'unperformed'):
        if fixed.get(key) != now[key]:
            names_changed = sorted(n for n in {*fixed.get(key, {}), *now[key]} if fixed.get(key, {}).get(n) != now[key].get(n))
            problems.append(f'Mac の固定期待({key})が今の旧版の結果と違う: {names_changed[:4]}')
    return problems


def check_mac_admitted(cases):
    """Mac だけで認めた差の件が、決まった名前と件数で、全部 Mac の範囲の測る件に在ること。機械に依らず確かめる。"""
    measured = {case.name: case for case in cases if case.measured}
    euc = {name for name, case in measured.items() if mac_codeset(case) == 'EUC-JP'}
    exceptions = [*MAC_ADMITTED['euc_early'], *MAC_ADMITTED['euc_runs'], *MAC_ADMITTED['euc_usage']]
    lists = {**{f'unbound {line}': names for line, names in MAC_ADMITTED['unbound'].items()},
             **{key: list(MAC_ADMITTED[key]) for key in ('translated', 'descriptor', 'euc_early', 'euc_runs', 'euc_usage', 'unsupported')},
             'euc_stops': sorted(euc - set(exceptions))}
    problems = [f'Mac で認めた差の {key} の件が無い: {sorted(set(names) - set(measured))[:4]}' for key, names in lists.items() if set(names) - set(measured)]
    counts = {key: len(set(names)) for key, names in lists.items()}
    if counts != MAC_ADMITTED_COUNTS or len(set(exceptions)) != len(exceptions):
        problems.append(f'Mac で認めた差の件数が固定と違う: {counts}')
    if set(exceptions) - euc:
        problems.append(f'EUC-JP でない件が、EUC-JP の一覧に在る: {sorted(set(exceptions) - euc)[:4]}')
    if {name for name, case in measured.items() if mac_values(case)['LC_ALL'] == 'C.utf8'} != set(MAC_ADMITTED['descriptor']):
        problems.append('LC_ALL=C.utf8 の件の一覧が違う')
    if {name for name, case in measured.items() if not supported(mac_codeset(case))} != set(MAC_ADMITTED['unsupported']):
        problems.append('Mac でだけ動かさない文字コードになる件の一覧が違う')
    if [case.name for case in cases if case.fixed and mac_codeset(case) != case.fixed]:
        problems.append('Mac で動く文字コードの件が、動かさない文字コードの期待になっている')
    if {name for name in lists['unbound 273'] + lists['unbound 713'] if name in measured and mac_codeset(measured[name]) != 'UTF-8'}:
        problems.append('unbound variable の件に、Mac の UTF-8 でない件が在る')
    return problems


def check_measured_bash(path):
    """Mac で比べる前に、この機種の期待を測った bash が、libintl とつながった 5.2.21 だったことを確かめる。違えば始めない。"""
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    problem = bash_text.bash_record_problem(data.get('bash', {}).get(machine()))
    if problem:
        raise AssertionError(f'{Path(path).name}({machine()}): {problem}')


def load_measured(path):
    """この機種の測った期待。無ければ空。測った bash に訳のデータが在ったかも読む。"""
    data = json.loads(Path(path).read_text(encoding='utf-8')) if Path(path).is_file() else {}
    found = data.get('translations', {}).get(machine())
    TRANSLATIONS.clear()
    if isinstance(found, bool):
        TRANSLATIONS['found'] = found
    return data.get('cases', {}).get(machine(), {})


def check_measured_names(cases, entries):
    """測った期待の一覧が、印のあるケースとちょうど同じこと(空なら、Mac の比較を合格にしない)。"""
    names = {case.name for case in cases if case.measured}
    if not entries:
        return [f'mac_measured.json に、この機種({machine()})の測った期待が無い(Mac で --write-mac-measured を流すまで合格にしない)']
    if set(entries) != names:
        return [f'mac_measured.json の一覧が印のあるケースと違う(無い {sorted(names - set(entries))[:4]}・余り {sorted(set(entries) - names)[:4]})']
    return []


def run_mac_fixed(cases, root, jobs, measured_path):
    """Mac: Rust の結果を固定期待と比べる。(比べたケース, 結果, 境界, 問題, 未実施)。"""
    fixed = json.loads(MAC_FIXED.read_text(encoding='utf-8'))
    measured = load_measured(measured_path)
    problems = check_measured_names(cases, measured) + check_mac_groups(cases)
    plain_names = {case.name for case in cases if not case.measured and not case.alone}
    if set(fixed['cases']) & set(fixed['unperformed']) or set(fixed['cases']) | set(fixed['unperformed']) != plain_names:
        problems.append('Mac の固定期待の一覧が、範囲 mac の印の無いケースと違う')
    entries = {**{n: e for n, e in fixed['cases'].items() if n in plain_names}, **measured}
    chosen = [case for case in cases if case.alone or case.name in entries]
    results, boundaries, lock = {}, {}, threading.Lock()

    def one(item):
        index, case = item
        folder = root / 'mac' / f'c{index}'
        hit = False
        try:
            rust = run_side(case, folder, legacy=False)
            found = kept_problems(case, folder, rust) if case.kept else fixed_problems(case, folder, rust) if case.fixed else compare_fixed(case, folder, entries[case.name], rust)
            hit = rust.at_boundary
        except Mismatch as error:
            found = [str(error)]
        except Exception:  # noqa: BLE001  比較器の誤りもケースの不合格として出す
            found = [f'比較器の例外: {traceback.format_exc()[-1500:]}']
        finally:
            base.remove_root(folder)
        with lock:
            results[case.name] = found
            if hit:
                boundaries[case.group] = boundaries.get(case.group, 0) + 1

    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        list(pool.map(one, enumerate(chosen)))
    return chosen, results, boundaries, problems, [f'{n}: {r}' for n, r in sorted(fixed['unperformed'].items()) if n in plain_names]


def write_measured(cases, root, jobs, path, source=None):
    """印のあるケースを測って書く。source は測った bash の記録(模擬では無い)。ほかの機種の値は残す。(件数, 問題の一覧)。"""
    entries, problems, lock = {}, [], threading.Lock()
    TRANSLATIONS['found'] = probe_translations()

    def one(item):
        index, case = item
        folder = root / 'measured' / f'c{index}'
        try:
            entry = measured_entry(case, folder)
            with lock:
                entries[case.name] = entry
        except Exception as error:  # noqa: BLE001  1 件ずつ理由を出す
            with lock:
                problems.append(f'{case.name}: {error}')
        finally:
            base.remove_root(folder)

    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        list(pool.map(one, enumerate(case for case in cases if case.measured)))
    target = Path(path)
    data = json.loads((target if target.is_file() else MAC_MEASURED).read_text(encoding='utf-8'))
    data['cases'][machine()] = dict(sorted(entries.items()))
    data.setdefault('translations', {})[machine()] = TRANSLATIONS['found']
    data.setdefault('bash', {})[machine()] = source
    # 測れない件が在っても、測れた分は書く(呼び出し元が終了値 1 にする。足りない期待は、比較の側が合格にしない)。
    target.write_text(json.dumps(data, ensure_ascii=True, indent=1) + '\n', encoding='utf-8')
    return len(entries), problems


def ending(side):
    """旧版か Rust の終わり方。境界(ランナーの起動)まで進んだ側は「境界」、時間切れは「時間切れ」。"""
    return '時間切れ' if side.timed_out else '境界' if side.at_boundary else side.returncode


def measured_side(side, root):
    return {'ending': ending(side), 'returncode': side.returncode, 'stdout': base.to_fixed_text(side.masked.stdout, root),
            'stderr': base.to_fixed_text(side.masked.stderr, root)}


def pair_counts(rows):
    counts = {}
    for row in rows:
        counts[row] = counts.get(row, 0) + 1
    return sorted(counts.items(), key=str)


def measure_each(cases, root, jobs, one):
    """1 件ずつ測る。(名前 → 結果, 問題の一覧)。"""
    found, problems, lock = {}, [], threading.Lock()

    def run(item):
        index, case = item
        folder = root / 'measure' / f'c{index}'
        try:
            value = one(case, folder)
            with lock:
                found[case.name] = value
        except Exception as error:  # noqa: BLE001  1 件ずつ理由を出す
            with lock:
                problems.append(f'{case.name}: 測れない: {error!r:.400}')
        finally:
            base.remove_root(folder)

    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        list(pool.map(run, enumerate(cases)))
    return dict(sorted(found.items())), problems


def rust_alone_goes(old, rust):
    """旧版が 0 以外で終わる入力で、Rust が進む(0 か境界の 99)か。境界まで進んだ旧版は、止まっていない。"""
    return old not in (0, '境界') and rust in (0, BOUNDARY, '境界')


def bash_version():
    return subprocess.run([BASH, '-c', 'printf %s "$BASH_VERSION"'], capture_output=True, timeout=30).stdout.decode(errors='replace')


def measure_unbound(root, jobs, path):
    """unbound variable の 26 件だけを、渡された bash(Homebrew の版など)で旧版の全体を流し、Rust の終わり方と並べて書く。Rust だけが進む
    件・時間切れ・測れない件が在れば、問題として返す。"""
    names = {name for names in MAC_ADMITTED['unbound'].values() for name in names}
    cases = [case for case in every_case() if case.name in names]
    found, problems = measure_each(cases, root, jobs, lambda case, folder: {
        'old': measured_side(run_side(case, folder, legacy=True), folder), 'rust': measured_side(run_side(case, folder, legacy=False), folder)})
    for name, sides in found.items():
        ends = [sides[side]['ending'] for side in ('old', 'rust')]
        if '時間切れ' in ends:
            problems.append(f'{name}: 時間切れ: 旧版 {ends[0]}・Rust {ends[1]}')
        if rust_alone_goes(*ends):
            problems.append(f'{name}: Rust だけが進んだ: 旧版 {ends[0]}・Rust {ends[1]}')
    if len(found) != sum(MAC_ADMITTED_COUNTS[f'unbound {line}'] for line in ('273', '713')):
        problems.append(f'測った件数が 26 でない: {len(found)}')
    write_json(path, {'bash': bash_version(), 'machine': machine(), 'cases': found, 'problems': problems}, ascii_only=True)
    print(f'{PREFIX}: unbound の 26 件の測定: {len(found)} 件(bash {bash_version()})')
    for (old, rust), count in pair_counts((sides['old']['ending'], sides['rust']['ending']) for sides in found.values()):
        print(f'{PREFIX}: 終わり方の組: 旧版 {old}・Rust {rust}: {count} 件')
    return problems


CUT_ERROR = b'cut: stdin: Illegal byte sequence\n'
COMMAND_LINE = re.compile(r'^- 解決後のコマンド: [^\n]*$'.encode(), re.M)


def real_cut_targets(cases):
    """本物の cut で結果が変わりうる件: 起動コマンドの値に、60 バイトを超える値か、UTF-8 として正しくないバイトが在る件。"""
    def wanted(case):
        values = [last_value(case.args, name) or b'' for name in (b'--command', b'--model', b'--readonly-flag')]
        return any(len(value) > 60 or not utf8_name(value) for value in values)
    return [case for case in cases if not case.alone and wanted(case)]


def runner_argv(side):
    return [record['argv'] for record in side.records.get('runner', [])]


def real_cut_kind(case, fixed, real):
    """LC_ALL=C の cut の旧版(fixed)と、本物の cut のままの旧版(real)の差の種類。認める差は 2 つ: 表示の行とログの「コマンド」の行だけの差
    (表示)と、本物の cut が正しくないバイトで失敗した旧版の異常終了。ほかは (別の差, 理由)。"""
    if fixed.timed_out or real.timed_out:
        return '別の差', '時間切れ'
    logs = [dict(side.masked.texts) for side in (fixed, real)]
    trees = [dict(side.masked.tree) for side in (fixed, real)]
    if fixed.at_boundary and real.at_boundary:
        problems = []
        trees = [without_temporary(tree, known_runner(case), problems) for tree in trees]
        if problems:
            return '別の差', problems[0]
    texts = [side.masked.stderr for side in (fixed, real)]
    if CUT_ERROR in texts[1]:
        # 異常終了: 0 と境界のほかで終わり、それまでの stderr は同じ。
        if ending(real) in (0, '境界') or not texts[0].startswith(texts[1].partition(CUT_ERROR)[0]):
            return '別の差', f'本物の cut が失敗したのに、旧版が異常終了しない: {ending(real)}'
        return '旧版の異常終了', None
    wrong = []
    if ending(fixed) != ending(real):
        wrong.append(f'終わり方 {ending(fixed)}・{ending(real)}')
    if texts[0] != texts[1]:
        wrong.append('stderr')
    if fixed.prompt != real.prompt:
        wrong.append('本文')
    if runner_argv(fixed) != runner_argv(real):
        wrong.append('ランナーの引数')
    shown = [side.masked.stdout.split(b'\n') for side in (fixed, real)]
    if fixed.masked.stdout != real.masked.stdout and [len(lines) for lines in shown] != [2, 2]:
        wrong.append('stdout(表示の 1 行のほか)')
    if logs[0].keys() != logs[1].keys():
        wrong.append('ログの数')
    plain = [{name: COMMAND_LINE.sub(b'- command', text) for name, text in side.items()} for side in logs]
    if plain[0] != plain[1] or any(len(COMMAND_LINE.findall(text)) > 1 for side in logs for text in side.values()):
        wrong.append('ログの「コマンド」の行のほか')
    # ログは中身(sha256)が違ってよいので、種類と mode だけを比べる。
    shapes = [{key: value[:2] if key in log else value for key, value in tree.items()} for tree, log in zip(trees, logs)]
    if shapes[0] != shapes[1]:
        wrong.append('木')
    if wrong:
        return '別の差', '・'.join(wrong)
    return ('同じ' if (fixed.masked.stdout, logs[0]) == (real.masked.stdout, logs[1]) else '表示'), None


def measure_real_cut(cases, root, jobs, path):
    """旧版の全体を、LC_ALL=C に固定した cut と、本物の cut のままの 2 通りで流し、差を書く。認める差のほかと、cut の動きの測定が決まった形でない
    とき、対象か、どちらかの種類の差が 0 件のときは、問題として返す。"""
    def one(case, folder):
        fixed = run_side(case, folder, legacy=True)
        if not fixed.records.get('cut'):
            return None      # 空白を含む語が無く、cut を起動しない
        real = run_side(case, folder, legacy=True, real_cut=True)
        kind, reason = real_cut_kind(case, fixed, real)
        rust = run_side(case, folder, legacy=False)
        return {'kind': kind, 'reason': reason, 'fixed': measured_side(fixed, folder), 'real': measured_side(real, folder), 'rust': measured_side(rust, folder)}

    targets = real_cut_targets(cases)
    found, problems = measure_each(targets, root, jobs, one)
    found = {name: value for name, value in found.items() if value}
    problems += [f'{name}: 認める差のほか: {value["reason"]}' for name, value in found.items() if value['kind'] == '別の差']
    kinds = dict(pair_counts(value['kind'] for value in found.values()))
    problems += [f'本物の cut で、{kind} の件が 0 件(測れていない)' for kind in ('表示', '旧版の異常終了') if not kinds.get(kind)]
    write_json(path, {'bash': bash_version(), 'machine': machine(), 'targets': len(targets), 'kinds': kinds, 'cases': found, 'problems': problems}, ascii_only=True)
    print(f'{PREFIX}: 本物の cut の測定: 対象 {len(targets)} 件・cut を起動した {len(found)} 件・差の種類 {kinds}')
    for (kind, old, real, rust), count in pair_counts((value['kind'], *(value[side]['ending'] for side in ('fixed', 'real', 'rust'))) for value in found.values()):
        print(f'{PREFIX}: 終わり方の組({kind}): LC_ALL=C の旧版 {old}・本物の cut の旧版 {real}・Rust {rust}: {count} 件')
    return problems


def run_cases(cases, root, jobs):
    results, boundaries, lock = {}, {}, threading.Lock()

    def one(item):
        index, case = item
        folder = root / 'cases' / f'c{index}'
        found, boundary, old = run_case(case, folder)
        reason = static_mac_reason(case) or (dynamic_mac_reason(case, old) if old else None)
        entry = None
        if old and case.name in MAC_ADMITTED['unbound']['273']:
            UNBOUND_OLD[case.name] = mac_fixed_entry(case, folder, old)
        if case.name in MAC_SCOPE_NAMES and not case.measured and not case.alone:
            entry = mac_fixed_entry(case, folder, old) if old else '旧版の結果を取れない'
        with lock:
            results[case.name] = found
            if entry is not None:
                MAC_OLD[case.name] = entry
            if reason:
                MAC_REASONS[case.name] = reason
            if boundary:
                boundaries[case.group] = boundaries.get(case.group, 0) + 1

    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        list(pool.map(one, enumerate(cases)))
    return results, boundaries


# ---- 比較器の自己検査の段(基準の容器だけ) ----

def stage_result(name, items, one, jobs):
    count, problems = base.in_pool(one, items, jobs)
    return count, problems + ([] if count else [f'{name}: 比べた件数が 0 件'])


CLOSED_SETS = base.CLOSED_SETS


def closed_cases():
    """起動時に閉じた fd(2026-11-12 08:55 の決定): 引数の誤り・fail_usage・die・dry-run・境界 × 5 つの組。"""
    kinds = (('usage', ['--runner'], None), ('fail_usage', ['--runner', 'codex'], None), ('die', D, layout(prompt=LONG)), ('dry-run', D, None),
             ('境界', VALID, None))
    return [Case('起動時に閉じた fd', f'{label}-閉{"".join(map(str, closed))}', args, setup=setup, close=closed, stdin=b'x\n')
            for label, args, setup in kinds for closed in CLOSED_SETS]


def observation(side, root):
    def clean(value):
        return value.replace(str(root).encode(), b'@R').replace(str(OLD).encode(), b'@OLD').decode('utf-8', 'backslashreplace')
    side.masked.tree = {k: v for k, v in side.masked.tree.items()}
    if side.at_boundary and side.records.get('runner'):
        side.masked.tree = without_temporary(side.masked.tree, True, side.masked.problems)
    records = {tool: [{key: clean(r[key]) if isinstance(r.get(key), bytes) else [clean(a) for a in r.get(key, [])]
                       for key in ('argv', 'fd0', 'fd1', 'fd2')} for r in items] for tool, items in sorted(side.records.items())}
    # usage() の `sed … | sed '$d'` は同時に始まり、記録の順が決まらない。上流(標準入力が FIFO でない方)を先に置く。
    if 'sed' in records:
        records['sed'].sort(key=lambda r: r['fd0'] == 'fifo')
    return {'returncode': side.returncode, 'stdout': clean(side.masked.stdout), 'stderr': clean(base.normalize_old(side.masked.stderr)),
            'records': records, 'boundary': side.at_boundary, 'problems': side.masked.problems, 'tree': tree_changes(side),
            'prompt': None if side.prompt is None else sha256_bytes(side.prompt)}


def run_closed_stage(root, jobs, write=None):
    fixed = json.loads(CLOSED_FDS.read_text(encoding='utf-8'))['cases'] if CLOSED_FDS.is_file() else {}
    measured = {}

    def one(item):
        index, case = item
        folder = root / 'closed' / f'c{index}'
        try:
            old = observation(run_side(case, folder, legacy=True), folder)
            rust = None if OLD_ONLY else observation(run_side(case, folder, legacy=False), folder)
            measured[case.label] = {'old': old, 'rust': rust}
        finally:
            base.remove_root(folder)
        return 1, []

    count, _ = base.in_pool(one, closed_cases(), jobs)
    if write:
        if OLD_ONLY:   # Rust の側は、検査入口ができてから測る。null のままの比較は不合格になる
            for label, sides in measured.items():
                sides['rust'] = fixed.get(label, {}).get('rust')
        Path(write).write_text(json.dumps({'about': '起動時に閉じた fd の固定期待(基準の容器で測った。旧版と Rust は互いに比べない。'
                                                    '2026-11-12 08:55 の決定)。rust が null の間は不合格', 'cases': measured},
                                          ensure_ascii=False, indent=1, sort_keys=True) + '\n', encoding='utf-8')
        return count, []
    problems = [] if sorted(fixed) == sorted(measured) else ['起動時に閉じた fd: ケースの一覧が固定期待と違う']
    for label, sides in sorted(measured.items()):
        for side in ('old',) if OLD_ONLY else ('old', 'rust'):
            want = fixed.get(label, {}).get(side)
            if want is None or want != sides[side]:
                keys = [k for k in sides[side] if (want or {}).get(k) != sides[side][k]]
                problems.append(f'起動時に閉じた fd/{label}: {side} が固定期待と違う({"固定期待が無い" if want is None else keys}): '
                                f'{ {k: sides[side][k] for k in keys[:2]}!r:.400}')
    return count, problems


def run_marker_stage(root, jobs):
    """文字コードの決め方の群の前提: 目印の入力で C・UTF-8・EUC-JP の旧版の結果が互いに違い、cd の文で C と ISO-8859-1 が違うこと。"""
    picks = {'C': 'C', 'UTF-8': '@{cutf8}', 'EUC-JP': '@{eucjp}', 'ISO-8859-1': 'en_US'}
    by_name = {case.name: case for case in every_case()}
    seen = {}
    # フォルダの形の地域設定が、比較器の表(FOLDER_CODESETS)のとおりの文字コードになること。
    folders = {'ja_JP.eucJP': 'EUC-JP', 'en_US.ISO-8859-1': 'ISO-8859-1', 'en_US.latin1': 'ISO-8859-1', 'zh_CN.UTF-8': 'C'}

    def one(item):
        index, (kind, name) = item
        folder = root / 'marker' / f'c{index}'
        case = by_name[f'地域設定/フォルダの形[DIR-{name}]-語' if kind == 'フォルダ' else f'文字コードの決め方/{kind}[LC_ALL={picks[name]}]']
        try:
            old = run_side(case, folder, legacy=True)
            seen[kind, name] = (old.masked.stdout, old.prompt, old_text(case, old))
        finally:
            base.remove_root(folder)
        return 1, []

    count, problems = base.in_pool(one, [*(('目印', name) for name in picks), ('cdの名前', 'C'), ('cdの名前', 'ISO-8859-1'),
                                           *(('フォルダ', name) for name in folders)], jobs)
    problems += [f'目印: フォルダの形の {name} の旧版の結果が {want} と違う' for name, want in folders.items()
                 if seen['フォルダ', name][0] != seen['目印', want][0]]
    warned = [name for name in folders if b'cannot change locale' in seen['フォルダ', name][2]]
    if warned != ['zh_CN.UTF-8']:
        problems.append(f'目印: setlocale の警告が出るのは zh_CN.UTF-8 だけでない: {warned}')
    three = [seen['目印', name] for name in ('C', 'UTF-8', 'EUC-JP')]
    if len(set(three)) != 3:
        problems.append('目印: C・UTF-8・EUC-JP の旧版の結果が互いに違わない(文字コードを見分けられない)')
    if seen['cdの名前', 'C'][2] == seen['cdの名前', 'ISO-8859-1'][2]:
        problems.append('目印: cd の失敗の文が C と ISO-8859-1 で同じ(文字コードを見分けられない)')
    return count, problems


def run_implement_stage(root, jobs):
    """基点の違い: `--cwd` の下(起動時の cwd の外)の symlink を通る --log-file を、review は辿って作り、implement は止まる。"""
    folder = root / 'implement'
    case = next(case for case in every_case() if case.label == '完了条件9')
    try:
        side = run_side(case, folder, legacy=True)
        prepare(case, folder)
        env = {e.split(b'=', 1)[0]: e.split(b'=', 1)[1] for e in case_entries(case, folder, legacy=True)}
        # 観測用の包みの表に無い道具(grep など)も使う旧版なので、PATH には偽の codex だけを足す。
        (folder / 'fake').mkdir()
        (folder / 'fake/codex').write_text('#!/bin/sh\nexit 0\n')
        (folder / 'fake/codex').chmod(0o755)
        env[b'PATH'] = f'{folder}/fake:/usr/bin:/bin'.encode()
        done = subprocess.run([BASH, str(IMPLEMENT_OLD), *(expand(a, folder) for a in case.args)], cwd=folder / 'work', env=env,
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=TIMEOUT)
        made = (folder / 'out/x.md').exists()
    finally:
        base.remove_root(folder)
    problems = [] if side.returncode == 0 and 'out/x.md' in side.masked.tree else ['implement-agent.sh との違い: review-agent.sh が symlink を辿って作らない']
    if done.returncode != 2 or made:
        problems.append(f'implement-agent.sh との違い: implement-agent.sh が終了値 2 で止まらない: {done.returncode} {done.stderr[-200:]!r}')
    return 1, problems


def run_cut_stage(root, jobs):
    """包みを通した cut が、決まった入力をバイトで切ること(Mac の BSD の cut も同じ結果になること)。比べる基準は GNU の cut(`-c` はバイトで切る)で、
    Rust もそれに合わせた。本物の Mac の cut は、UTF-8 では 60 字で切り、正しくないバイトで終了値 1 になるので、包みが LC_ALL=C に固定する
    (認めた差。管理担当の決定 2026-12-27。固定しないときの差は --measure-real-cut で測る)。"""
    folder = root / 'cut'
    try:
        prepare(Case('包み', 'cut', D), folder)
        for data, want in ((b'a' * 61, b'a' * 60), ('あ'.encode() * 21, 'あ'.encode() * 20), (b'\xff' * 59 + 'あ'.encode(), b'\xff' * 59 + b'\xe3')):
            done = subprocess.run([folder / 'obs/bin/cut', '-c1-60'], input=data, capture_output=True, timeout=30,
                                  env={'PATH': '/usr/bin:/bin', 'LC_ALL': locale_name('enutf8')})
            if done.returncode != 0 or done.stdout.rstrip(b'\n') != want:
                return 1, [f'包みを通した cut がバイトで切らない: {data[:8]!r} → {done.returncode} {done.stdout[-8:]!r}']
        return 3, []
    finally:
        base.remove_root(folder)


def picked_for_stages():
    """包みと BASH_ENV の関数が旧版の結果を変えないことを確かめるケース(止め所・故障の無い dry-run)。"""
    names = ('引数', '上書き', '--log-file', '既定名のログ', '記録と dry-run', '判定 3', '地域設定')
    return [case for case in every_case() if case.group in names and case.dry_run and case.stop is None and case.cwd == 'work'
            and case.stdout == case.stderr == 'file' and case.raw_env is None and case.legacy_env is None]


def run_function_stage(root, jobs):
    def one(item):
        index, case = item
        folder = root / 'functions' / f'c{index}'
        try:
            plain = run_side(dataclasses.replace(case, copy_wc=False), folder, legacy=True)
            guarded = run_side(case if case.copy_wc else dataclasses.replace(case, guard_functions=True), folder, legacy=True)
            missing = ['853 行の本文を写せない'] if case.copy_wc and guarded.prompt is None else []
            return 1, [f'BASH_ENV の関数の有無/{case.name}: {p}' for p in base.wrapper_differences(guarded, plain) + missing]
        finally:
            base.remove_root(folder)

    # 本文を写す wc の関数(PATH の無い起動)も、旧版の結果を変えないこと。
    copied = [case for case in every_case() if case.copy_wc]
    return stage_result('BASH_ENV の関数の有無', picked_for_stages()[::6] + copied, one, jobs)


def run_wrapper_stage(root, jobs):
    """包みの有無: 包みが旧版の結果と、道具の子の環境を変えないこと。"""
    traced = []

    def one(item):
        index, case = item
        folder = root / 'wrapper' / f'c{index}'
        trace = root / 'wrapper' / f'strace{index}'
        # 包みが無いとランナーが見つからないので、どちらの側でも本物の偽のランナーを PATH に置く。
        setup = case.setup or default_layout

        def with_fake(top):
            setup(top)
            (top / 'fake').mkdir()
            for name in ('codex', 'foo'):
                (top / 'fake' / name).write_text('#!/bin/sh\nexit 0\n')
                (top / 'fake' / name).chmod(0o755)
        case = dataclasses.replace(case, setup=with_fake, env={**(case.env or {}), 'PATH': '@R/fake:@OBS:/usr/bin:/bin'})
        try:
            with_wrapper = run_side(case, folder, legacy=True)
            bare = dataclasses.replace(case, wrapper=False)
            plain = run_side(bare, folder, legacy=True)
            # strace の下では bash の argv[0] が変わり、起動時の警告の頭が変わるので、子の環境だけを別の起動で読む。
            bare.strace = trace
            run_side(bare, folder, legacy=True)
            problems = [f'包みの有無/{case.name}: {p}' for p in base.wrapper_differences(with_wrapper, plain)]
            for tool in ('dirname', 'basename', 'cat'):
                records = with_wrapper.records.get(tool)
                if not records:
                    continue
                env = base.execve_env(trace, tool)
                if env is None:
                    problems.append(f'包みの有無/{case.name}: strace の記録に {tool} の execve が無い')
                    continue
                traced.append(case.name)
                want = sorted(e.replace(str(folder).encode() + b'/obs/bin:', b'') for e in records[0]['env'] if not e.startswith(b'_='))
                if env != want:
                    problems.append(f'包みの有無/{case.name}: 包みで旧版の {tool} の子の環境が変わった: {set(env) ^ set(want)!r:.300}')
            return 1, problems
        finally:
            base.remove_root(folder)

    # umask のケースは、strace の記録のファイルも読めなくなるので外す。
    count, problems = stage_result('包みの有無', [case for case in picked_for_stages() if case.umask is None][::9], one, jobs)
    if not traced:
        problems.append('包みの有無: strace で子の環境を照らした件数が 0 件')
    return count, problems


def run_stability_stage(root, jobs, times=2):
    """止め所の揺れ(2026-11-12 06:58 の追加の決定 2): 信号を送るケースの旧版を、本番の比較に足して何回も流す。"""
    def one(item):
        index, case = item
        folder = root / 'stability' / f'c{index}'
        outcomes = set()
        try:
            for _ in range(times):
                side = run_side(case, folder, legacy=True)
                outcomes.add((side.returncode, old_text(case, side), tuple(side.marks), tuple(sorted(side.masked.tree.items(), key=str))
                              if not side.at_boundary else ()))
        finally:
            base.remove_root(folder)
        return times, [] if len(outcomes) == 1 else [f'止め所の揺れ/{case.name}: 旧版の結果が {len(outcomes)} 通りに揺れた']

    return stage_result('止め所の揺れ', [case for case in every_case() if case.stop and case.stop[1]], one, jobs)


def run_stages(root, jobs):
    counts, problems = {}, []
    for label, run in (('目印', run_marker_stage), ('包みを通した cut', run_cut_stage), ('implement-agent.sh との違い', run_implement_stage),
                       ('起動時に閉じた fd', run_closed_stage), ('BASH_ENV の関数の有無', run_function_stage), ('包みの有無', run_wrapper_stage),
                       ('止め所の揺れ', run_stability_stage)):
        begin = time.monotonic()
        counts[label], found = run(root, jobs)
        problems += found
        print(f'{PREFIX}: 時間: {label} {time.monotonic() - begin:.1f} 秒', flush=True)
    return counts, problems


# ---- ケースの一覧の固定 ----

def case_lists():
    data = {}
    for scope in ('full', 'mac'):
        groups = {}
        for case in all_cases(scope):
            groups.setdefault(case.group, []).append(case.name)
        data[scope] = {group: {'count': len(names), 'sha256': sha256_bytes('\n'.join(sorted(names)).encode('utf-8', 'surrogateescape'))}
                       for group, names in groups.items()}
    return data


def check_case_lists(now=None):
    fixed = json.loads(CASE_LISTS.read_text(encoding='utf-8')) if CASE_LISTS.is_file() else {}
    now = now or case_lists()
    return [f'ケースの一覧が固定と違う(範囲 {scope}・群 '
            f'{sorted(g for g in {*fixed.get(scope, {}), *now[scope]} if fixed.get(scope, {}).get(g) != now[scope].get(g))})'
            for scope in ('full', 'mac') if fixed.get(scope) != now[scope]]


def work_root():
    root = Path(tempfile.mkdtemp(prefix='r4x4-', dir=os.environ.get('R4X4_WORK') or os.environ.get('RUNNER_TEMP') or None)).resolve()
    try:
        base.check_root(root)
    except AssertionError as error:
        root.rmdir()
        raise AssertionError(str(error).replace('R4X1_WORK', 'R4X4_WORK')) from None
    return root


# 旧版と Rust の結果の違いではない問題の頭(時間切れ・上限・比較器の例外)。
NO_RESULT = ('時間切れ', '比較器の例外: ', '旧版が、時間・メモリ・ファイルの大きさの上限に当たった')


def differing(results):
    """結果の違いが在るケースの名前(時間切れと比較器の例外だけの不一致は数えない)。変異の検出は、この件数で決める。"""
    return sorted(name for name, found in results.items() if any(not problem.startswith(NO_RESULT) for problem in found))


def final_line(total, mismatches, unperformed, scope='full'):
    return base.final_line(total, mismatches, unperformed, scope)


def write_json(path, data, ascii_only=False):
    """`ascii_only` は測る口が使う(UTF-8 として正しくないバイトを含む出力も書けるように、`\\u` の形にする)。"""
    Path(path).write_text(json.dumps(data, ensure_ascii=ascii_only, indent=1) + '\n', encoding='utf-8')


def arguments(argv):
    parser = argparse.ArgumentParser(description='review-agent.sh の旧版と Rust の比較(R4X-4)')
    parser.add_argument('--fixture', help=f'今回ビルドした {ENTRY} の絶対パス')
    parser.add_argument('--old-only', action='store_true', help='Rust を使わず、旧版を 2 回流して比べる(合格に数えない。終了値 3)')
    parser.add_argument('--scope', choices=('full', 'mac'))
    parser.add_argument('--groups', help='開発用: 指定した群だけを流す(`,` で区切る。合格に数えない。終了値 3)')
    parser.add_argument('--case', help='開発用: 名前にこの字を含むケースだけを流す(合格に数えない。終了値 3)')
    parser.add_argument('--stages', action='store_true', help='開発用: 自己検査の段だけを流す(合格に数えない。終了値 3)')
    parser.add_argument('--bash', help='旧版を動かす bash の絶対パス(--write-mac-measured で使う)')
    parser.add_argument('--mac-measured', default=str(MAC_MEASURED), help='模擬用: 測った期待のファイル(模擬のほかでは替えられない)')
    parser.add_argument('--measure-unbound', metavar='出力JSON', help='測定用: unbound variable の 26 件を --bash の旧版と Rust で流して書く(Rust だけが進めば終了値 1。'
                                                                 'ほかは 3)')
    parser.add_argument('--measure-real-cut', metavar='出力JSON', help='測定用(Mac だけ): 本物の cut のままの旧版と、LC_ALL=C の cut の旧版の差を書く(認める差のほかが'
                                                                  '在れば終了値 1。ほかは 3)')
    parser.add_argument('--write-backslash', nargs=2, metavar=('期待', '記録'), help='開発用: 逆斜線と切れた字の期待と、旧版の実測の記録を書く')
    parser.add_argument('-j', type=int, default=min(os.cpu_count() or 4, 8), help='同時に流す数(上限 8)')
    for name, text in (('case-lists', 'ケースの一覧の固定'), ('closed-fds', '起動時に閉じた fd の固定期待'), ('mac-list', 'Mac で流さないケースの一覧'),
                       ('mac-fixed', 'Mac の固定期待(範囲 full の旧版から)'),
                       ('mac-measured', 'Mac で測る期待(--bash が要る)'), ('mac-unbound', 'Mac の 273 行の件の期待(範囲 full の旧版から)')):
        parser.add_argument(f'--write-{name}', help=f'開発用: {text}を書く(合格に数えない)')
    return parser.parse_args(argv)


def main(argv=None):
    global FIXTURE, TOOLS, BASH, LINUX, MAC_SCOPE_NAMES, OLD_ONLY
    args = arguments(argv)
    if sys.version_info[:2] != (3, 10) or os.geteuid() == 0:
        raise ValueError(f'{PREFIX} の比較は Python 3.10 系・root 以外で実行してください')
    if SIMULATE_MAC:
        if args.scope == 'full' or not LINUX_REAL:
            raise ValueError('R4X4_SIMULATE_MAC=1 は Linux で、範囲 mac だけに使う')
        LINUX = base.LINUX = False
        base.SYSTEM = 'darwin'
        print(f'{PREFIX}: Mac の経路の模擬(R4X4_SIMULATE_MAC=1)です。Linux の合格でも、Mac の実機の確認でもありません', flush=True)
    elif args.mac_measured != str(MAC_MEASURED):
        raise ValueError('--mac-measured を替えられるのは模擬だけです')
    OLD_ONLY = args.old_only or bool(args.write_mac_measured)
    if not OLD_ONLY:
        FIXTURE = fixture_path(args.fixture)
    if args.bash and not (os.path.isabs(args.bash) and os.access(args.bash, os.X_OK)):
        raise ValueError('--bash は実行できる絶対パスで指定してください')
    if args.write_mac_measured and not args.bash:
        raise ValueError('--write-mac-measured には --bash が要ります')
    if (args.measure_unbound or args.measure_real_cut) and (not args.bash or OLD_ONLY):
        raise ValueError('--measure-unbound と --measure-real-cut には --fixture と --bash が要ります(ほかの旧版だけの口とは一緒に使えない)')
    if args.measure_real_cut and not MAC_NAMES:
        raise ValueError('--measure-real-cut は Mac だけで使う(本物の Mac の cut を測るため)')
    os.umask(0o022)   # ケースの配置と起動の mode を機械の設定に依らせない
    jobs = max(1, min(args.j, 8))
    scope = args.scope or ('full' if LINUX else 'mac')
    names, prefixes = base.excluded_env()
    inherited = sorted(n for n in os.environ if n in names or n.startswith(prefixes))
    print(f'{PREFIX}: 比較の入力に使わない環境変数のうち、受け継いだ環境にあって外した名前: {inherited or "なし"}', flush=True)
    started = time.monotonic()
    BASH = args.bash or (base.find_bash() if scope == 'full' else None)
    if scope == 'full' and BASH is None:
        raise AssertionError('範囲 full に要る bash が無い')
    base.BASH = BASH
    source = None
    if MAC_NAMES and BASH:
        # 測る口のどれでも、つながっていない bash は相手にしない。
        try:
            source = bash_text.mac_bash_record(BASH)
        except bash_text.Failure as error:
            raise AssertionError(str(error)) from error
        print(f'{PREFIX}: 比べる相手の bash: {source}', flush=True)
    if MAC_NAMES and scope == 'mac' and not (args.write_mac_measured or args.measure_unbound or args.measure_real_cut or args.write_case_lists):
        # 測る口のほかは、測った期待と比べる。`--bash` を渡されても、期待の記録を先に確かめる。
        check_measured_bash(args.mac_measured)
    check_sources(rust=not OLD_ONLY)
    problems, unperformed, stage_counts = [], [], {}
    if scope == 'full':
        missing = base.baseline()
        if missing:
            raise AssertionError(f'基準の版と違う道具がある(版に依る欄を比べられない): {missing}')
        pack = base.language_pack()
        for domain in ('bash', 'coreutils', 'libc'):
            if domain not in pack:
                raise AssertionError(f'日本語の翻訳ファイル {domain}.mo が無い(language-pack-ja を入れる)')
        print(f'{PREFIX}: 日本語の翻訳ファイル: {pack}', flush=True)
        problems += [f'範囲 full の要件: {item}' for item in base.full_requirements()]
        check_names()
    if MAC_NAMES:
        check_mac_locales()
    root = work_root()
    try:
        TOOLS = base.TOOLS = Tools(root / 'tools')
        if LINUX_REAL:
            base.EUCJP = make_locales(root)
        base.BACK = base.Back()
        if args.write_case_lists:
            write_json(args.write_case_lists, case_lists())
            print(f'{PREFIX}: ケースの一覧を書いた')
            return 3
        if args.write_closed_fds:
            count, _ = run_closed_stage(root, jobs, args.write_closed_fds)
            print(f'{PREFIX}: 起動時に閉じた fd の固定期待: {count} 件')
            return 3
        if args.write_backslash:
            BACKSLASH_OUT[:] = args.write_backslash
            count, found = write_backslash(root, jobs)
            print(f'{PREFIX}: 逆斜線と切れた字の期待: {count} 件・問題 {found}')
            return 1 if found else 3
        cases = all_cases(scope)
        if args.measure_unbound or args.measure_real_cut:
            found = measure_unbound(root, jobs, args.measure_unbound) if args.measure_unbound else []
            found += measure_real_cut(all_cases('mac'), root, jobs, args.measure_real_cut) if args.measure_real_cut else []
            for problem in found:
                print(f'{PREFIX}: 不一致: {problem}'.replace('\n', '⏎').encode('utf-8', 'backslashreplace').decode())
            print(f'{PREFIX}: 測定(合格に数えない): 問題 {len(found)} 件')
            return 1 if found else 3
        if args.write_mac_measured:
            count, found = run_cut_stage(root, jobs)
            count, more = write_measured(all_cases('mac'), root, jobs, args.write_mac_measured, source)
            for problem in found + more:
                print(f'{PREFIX}: 不一致: {problem}')
            print(f'{PREFIX}: 旧版の bash の訳のデータ: {"在る" if TRANSLATIONS["found"] else "無い"}')
            print(f'{PREFIX}: 測った期待({machine()}): {count} 件・測れない {len(found + more)} 件')
            return 1 if found or more else 3
        complete = not args.groups and not args.case and not args.stages
        if complete:
            problems += check_case_lists() + check_mac_admitted(all_cases('mac'))
        if args.write_mac_unbound:
            names = {MAC_UNBOUND_SAME.get(name, name) for name in MAC_ADMITTED['unbound']['273']}
            results, _ = run_cases([case for case in cases if case.name in names], root, jobs)
            write_json(args.write_mac_unbound, {'about': 'Mac の UTF-8 で旧版が 273 行の unbound variable になる 20 件の、Rust の期待。基準の容器の旧版の結果'
                                                         '(Rust の出力は使わない)', 'cases': unbound_entries(UNBOUND_OLD)})
            print(f'{PREFIX}: Mac の 273 行の件の期待: {len(UNBOUND_OLD)} 件から作った')
            return 1 if any(results.values()) or set(UNBOUND_OLD) != names else 3
        if args.groups:
            wanted = set(args.groups.split(','))
            unknown = wanted - {case.group for case in cases}
            if unknown:
                raise ValueError(f'無い群: {sorted(unknown)}')
            cases = [c for c in cases if c.group in wanted]
        if args.case:
            cases = [c for c in cases if args.case in c.name]
        if args.stages:
            cases = []
        if scope == 'full' and complete:
            # 一覧を書く起動では、今の一覧に頼らず、ケースの形で決まる理由だけで絞る。
            writing = args.write_mac_list or args.write_mac_fixed
            MAC_SCOPE_NAMES = {case.name for case in (all_cases('full') if writing else all_cases('mac')) if not static_mac_reason(case)}
        begin = time.monotonic()
        if scope == 'mac':
            cases, results, boundaries, found, skipped = run_mac_fixed(cases, root, jobs, args.mac_measured)
            problems += found if complete else []
            unperformed += skipped + [f'{name}: {reason}' for name, reason in sorted(load_mac_list().items())]
            unperformed.append('自己検査の段(目印・起動時に閉じた fd・包みの有無など): 基準の版の道具で測る段(範囲 full だけ)')
        else:
            results, boundaries = run_cases(cases, root, jobs)
        print(f'{PREFIX}: 時間: 群 {time.monotonic() - begin:.1f} 秒', flush=True)
        if scope == 'full' and complete:
            if args.write_mac_list:
                write_json(args.write_mac_list, {'about': 'Mac の範囲で流さないケースと理由(基準の Linux の範囲 full の旧版の結果から作る。一覧の外の未実施は'
                                                 '失敗。範囲 full のたびに、今の結果と同じことを確かめる)', 'cases': dict(sorted(MAC_REASONS.items()))})
                print(f'{PREFIX}: Mac で流さないケース: {len(MAC_REASONS)} 件')
            if args.write_mac_fixed:
                now = mac_fixed_now(MAC_SCOPE_NAMES - set(MAC_REASONS))
                Path(args.write_mac_fixed).write_text(json.dumps(now, ensure_ascii=True, indent=1) + '\n', encoding='utf-8')
                print(f'{PREFIX}: Mac の固定期待: {len(now["cases"])} 件(入れない {len(now["unperformed"])} 件)')
            if writing:
                return 3 if not any(results.values()) else 1
            problems += check_lineno_left_out()
            plain_names = {case.name for case in all_cases('mac') if not case.measured and not case.alone}
            problems += check_mac_fixed(plain_names) + check_mac_groups(all_cases('mac')) + check_unbound_fixed(UNBOUND_OLD)
            if load_mac_list() != MAC_REASONS:
                listed = load_mac_list()
                problems.append(f'Mac で流さないケースの一覧が今の結果と違う: '
                                f'{sorted(n for n in {*listed, *MAC_REASONS} if listed.get(n) != MAC_REASONS.get(n))[:4]}')
        if scope == 'full' and (complete or args.stages):
            stage_counts, found = run_stages(root, jobs)
            problems += found
    finally:
        base.make_writable(root)
        shutil.rmtree(root, ignore_errors=True)
    groups = {}
    for case in cases:
        count = groups.setdefault(case.group, [0, 0])
        count[0] += 1
        count[1] += bool(results.get(case.name))
    for group, (count, failed) in groups.items():
        print(f'{PREFIX}: 群 {group}: {count} 件(不一致 {failed} 件・境界の印 {boundaries.get(group, 0)} 件)')
    print(f'{PREFIX}: 旧版と比べず、Rust を固定した期待で確かめた件(逆斜線と切れた字): {sum(case.kept for case in cases)} 件'
          f'(うちランダムな値 {sum(case.kept and "/ランダム" in case.name for case in cases)} 件)')
    print(f'{PREFIX}: 旧版の 0x01 を除いて比べた件: {sum(case.name in SOH_CASES for case in cases)} 件'
          f'(うち使い方の文も違う件 {sum(case.name in WHOLE_USAGE_CASES for case in cases)} 件)')
    print(f'{PREFIX}: LINENO を比べない件の一覧: {lineno_list()}')
    for name, tool, old_line, rust_line in sorted(LINENO_LEFT_OUT):
        print(f'{PREFIX}: LINENO を比べない: {name}: {tool}: 旧版 {old_line}・Rust {rust_line}')
    for label, count in stage_counts.items():
        print(f'{PREFIX}: {label}: {count} 件')
    failures = sorted((name, found) for name, found in results.items() if found)
    for name, found in failures:
        for problem in found[:3]:
            print(f'{PREFIX}: 不一致: {name}: {problem}'.replace('\n', '⏎').encode('utf-8', 'backslashreplace').decode())
    for problem in problems:
        print(f'{PREFIX}: 不一致: {problem}'.encode('utf-8', 'backslashreplace').decode())
    for item in unperformed:
        print(f'{PREFIX}: 未実施: {item}'.encode('utf-8', 'backslashreplace').decode())
    total = len(cases) + stage_counts.get('起動時に閉じた fd', 0)
    wrong = len(failures) + len(problems)
    print(f'{PREFIX}: 時間: 全体 {time.monotonic() - started:.1f} 秒')
    print(f'{PREFIX}: 不一致のうち、結果の違いが在るケース: {len(differing(results))} 件')
    if OLD_ONLY or not complete:
        label = '旧版だけの確かめ' if OLD_ONLY else '部分実行'
        print(f'{PREFIX}: {label}(合格に数えない): {total} 件・不一致 {wrong} 件')
        return 1 if wrong else 3
    code, line = final_line(total, wrong, len(unperformed), scope)
    print(line)
    if SIMULATE_MAC and code == 0:
        print(f'{PREFIX}: 模擬の合格(Linux の合格でも、Mac の実機の確認でもない): {total} 件(未実施 {len(unperformed)} 件)')
        return SIMULATION_EXIT
    return code


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (AssertionError, ValueError, OSError) as error:
        print(f'不合格: {error}')
        sys.exit(1)
