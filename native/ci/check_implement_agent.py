#!/usr/bin/env python3
"""R4X-1・R4X-2専用比較。旧版 implement-agent.sh(sha256 9486ca07…)を変えず、同じ配置・同じ argv・同じ環境・同じ PATH・
同じ stdin・同じ umask で、検査専用入口 implement_agent_contract と比べる。

- 起動は C の起動の包み(launcher.c)。環境は並びのまま(重複・名前の無い項目も)渡す。新しいセッションを作る。
- 旧版と Rust は、同じ絶対パスの作業フォルダ(ケースごとに作り直す)で順に流す(パスの置き換えが要らない)。根は `/tmp` と
  `TMPDIR` の外に置く(旧版が保護領域の候補から外すため)。
- 比べるもの: 終了値(信号で終わればその番号)・stdout・stderr・作業フォルダと保護領域の候補の下の全エントリ
  (種類・mode・中身・リンク先)・PATH の観測用の包み(observer.c)が記録した道具の起動(argv・環境・fd 0〜2 の
  種類・信号の扱いと止め・cwd)。
- 旧版の道具の起動: どれも決まった地点と argv であることを確かめる。Rust が起動するのは決定の表の (1)(2) の場合だけで、
  そのときは旧版と Rust の argv・環境・fd・信号を比べる。ほかは Rust の起動が 0 回であることを確かめる。
- 境界(937 行の手前)に届くケース(`--dry-run` でない起動): 旧版は PATH の観測用の codex で、Rust は止め所 boundary で
  止まる。どちらも、比較器がその時点の木を取ってから SIGKILL で止め、木・stdout・stderr を比べる。境界から後は、
  R4X-3 の比較器(check_implement_agent_run.py。この比較器を import する)が、同じケースを最後まで流して比べる。境界に
  届いたケースの名前が、その比較器へ引き継ぐ一覧(implement_agent_run_fixtures/inherited.json)と同じことを確かめる。
- 伏せるのは、保護領域の名前の 6 文字(形と、1 つに揃うことを確かめる)と、ログの実行日時(形と、そのケースの時刻帯で
  始めと終わりの間にあることを、本物の date で確かめる)だけ。
- 置き換えるのは、bash の文の先頭の旧版のパス(固定名 implement-agent.sh)と、旧版の bash 自身の行の訳
  (bash.mo・libc.mo から作った表で英語へ戻す。戻せない行は失敗)と、ジョブの知らせの行の pid(伏せて、記録した
  子の pid と同じかを確かめる)だけ。
- 最後の行は `合格: <N> 件(未実施 <M> 件)` か `不合格: …`。
"""
import argparse
import concurrent.futures
import ctypes
import dataclasses
import datetime
import errno as errno_module
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / 'plugins/dev-workflow/skills/do-task/scripts'
OLD = SCRIPTS / 'implement-agent.sh'
FIXTURES = Path(__file__).with_name('implement_agent_fixtures')
USAGE_TXT = ROOT / 'native/crates/cli/src/commands/implement_agent/usage.txt'
OLD_SHA256 = '9486ca0790125567e44f047fbfe2b7db062fe63ef2145fb753f817a814891f58'
SYSTEM = 'linux' if sys.platform.startswith('linux') else 'darwin' if sys.platform == 'darwin' else 'other'
LINUX = SYSTEM == 'linux'
FIXED_NAME = b'implement-agent.sh'
VERSIONS = {'bash': '5.2.21', 'coreutils': '9.4', 'sed': '4.9', 'grep': '3.11', 'glibc': '2.39'}
TOOL_NAMES = ('grep', 'dirname', 'basename', 'mkdir', 'chmod', 'mktemp', 'date', 'wc', 'rm')
# 旧版の側の止め方が PATH の包みでない地点(BASH_ENV の関数で止める)と、その関数の名前と呼び出し元の行。
FUNCTION_POINTS = {'pin-cd-before': ('cd', (767, 789)), 'pin-pwd-before': ('pwd', (768, 791)),
                   'open-before': ('set', (737,))}
# 旧版も Rust も本物の道具を起動する地点(R4X-3)。両方を PATH の観測用の包みで止めるので、Rust の止め所には書かない。
WRAPPER_POINTS = ('timeout-check',)
# R4X-3 の比較器へ引き継ぐケース(境界に届くケース)の名前の一覧。
INHERITED = Path(__file__).with_name('implement_agent_run_fixtures') / 'inherited.json'
SIGNALS = {'TERM': signal.SIGTERM, 'HUP': signal.SIGHUP, 'INT': signal.SIGINT}
EXCLUDED_ENV = FIXTURES / 'excluded_env.json'
MAC_UNPERFORMED = FIXTURES / 'mac_unperformed.json'
MAC_FIXED = FIXTURES / 'mac_fixed.json'
MAC_LOCALE_FIXED = FIXTURES / 'mac_locale_fixed.json'
# Mac の経路の模擬(Linux で、旧版を流さない Mac と同じ流れを確かめる。合格に数えない。終了値 3)。
SIMULATE_MAC = os.environ.get('R4X1_SIMULATE_MAC') == '1'
SIMULATION_EXIT = 3
# C ライブラリの errno の文(基準の容器の glibc)。旧版の出力にあれば、Mac の固定期待に入れない。
ERRNO_TEXT = re.compile(b'|'.join(re.escape(os.strerror(n).encode()) for n in range(1, 134)
                                  if not os.strerror(n).startswith('Unknown error')))
ERRNO_LINES = {os.strerror(n).encode() for n in range(1, 134) if not os.strerror(n).startswith('Unknown error')}
CLOSED_FDS = FIXTURES / 'closed_fds.json'
PREFIX = 'R4X-1・R4X-2'

sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'native/ci'))
import check_bash_text as bash_text  # noqa: E402  (地域設定のフォルダの作り方と、別名・壊れたデータのケース)
from loop_startup_trace import join_unfinished  # noqa: E402  (strace が 2 行に分けた記録を 1 行へ戻す)
import support_proc  # noqa: E402  (比較器の共通の補助 #532: プロセスグループの止め方・状態の読み)


class Mismatch(Exception):
    """旧版と Rust の結果の不一致。"""


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    return sha256_bytes(Path(path).read_bytes())


def fixture_path(value):
    """検査入口の絶対パス。省略・空・相対・不在・通常ファイル以外・実行不能は失敗。"""
    if not value or not os.path.isabs(value):
        raise ValueError('--fixture は今回ビルドした implement_agent_contract の絶対パスで指定してください')
    path = Path(value)
    if path.is_symlink() or not path.is_file() or not os.access(path, os.X_OK):
        raise ValueError('--fixture は実行可能な通常ファイルである必要があります')
    return path


def check_sources():
    """旧版の sha256 と、使い方の文が旧版の 2 行目から番兵の前までと同じこと。"""
    if sha256_file(OLD) != OLD_SHA256:
        raise AssertionError('旧版の sha256 が違う(Rust の使い方の文と比較器を直す合図)')
    lines = OLD.read_bytes().split(b'\n')
    end = lines.index(b'# --- end usage ---')
    if b''.join(line + b'\n' for line in lines[1:end]) != USAGE_TXT.read_bytes():
        raise AssertionError('Rust の使い方の文が旧版の 2 行目から番兵の前までと違う')


# ---- 道具の版と環境 ----

def first_line(argv):
    try:
        done = subprocess.run(argv, capture_output=True, timeout=30,
                              env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'})
    except (OSError, subprocess.TimeoutExpired):
        return ''
    return done.stdout.decode(errors='replace').splitlines()[0] if done.stdout else ''


def glibc_version():
    try:
        libc = ctypes.CDLL(None)
        function = libc.gnu_get_libc_version
        function.restype = ctypes.c_char_p
        return function().decode()
    except (OSError, AttributeError):
        return ''


def tool_versions():
    found = {
        'bash': re.search(r'version (\d+\.\d+\.\d+)', first_line([BASH or 'bash', '--version'])),
        'coreutils': re.search(r'coreutils\) (\S+)', first_line(['dirname', '--version'])),
        'sed': re.search(r'GNU sed\) (\S+)', first_line(['sed', '--version'])),
        'grep': re.search(r'GNU grep\) (\S+)', first_line(['grep', '--version'])),
    }
    versions = {name: (match.group(1) if match else '') for name, match in found.items()}
    versions['glibc'] = glibc_version()
    return versions


def baseline():
    """基準の版と違う道具の名前と版(空なら基準の環境)。"""
    versions = tool_versions()
    return {name: versions.get(name, '') for name, want in VERSIONS.items() if versions.get(name) != want}


def language_pack():
    """日本語の翻訳ファイルの在りかと sha256(版で結果は分かれないので、在ることを確かめて記録するだけ)。"""
    found = {}
    for domain in ('bash', 'coreutils', 'libc'):
        for base in ('/usr/share/locale', '/usr/share/locale-langpack'):
            path = Path(base) / 'ja/LC_MESSAGES' / f'{domain}.mo'
            if path.is_file():
                found[domain] = (str(path), sha256_file(path)[:16])
                break
    return found


def core_state():
    """機械の core_pattern と、受け継いだ RLIMIT_CORE(記録する)。"""
    pattern = ''
    try:
        pattern = Path('/proc/sys/kernel/core_pattern').read_text().strip()
    except OSError:
        pattern = '(読めない)'
    import resource
    soft, hard = resource.getrlimit(resource.RLIMIT_CORE)
    return pattern, soft, hard


def apply_core_limit(cases, pattern):
    """core_pattern がファイル名なら、core を残しうる全部のケースで RLIMIT_CORE を 0 にする(比べる木に core を混ぜない)。"""
    if core_file_pattern(pattern):
        return [dataclasses.replace(c, core0=True) for c in cases]
    return list(cases)


def core_file_pattern(pattern):
    """core_pattern がファイル名(パイプでない)なら真(比べる木に core が混ざりうる)。"""
    return bool(pattern) and not pattern.startswith('|') and pattern != '(読めない)'


BASH = None


def find_bash():
    """Linux の旧版の bash。Mac では使わない(機械に入っている物で、比べ方が変わらないように。Mac は `--mac-old-bash` で渡す)。"""
    for candidate in ('/usr/bin/bash', '/bin/bash'):
        if os.access(candidate, os.X_OK):
            done = subprocess.run([candidate, '-c', 'echo "${BASH_VERSINFO[0]}"'], capture_output=True, timeout=30)
            if done.stdout.strip().isdigit() and int(done.stdout.strip()) >= 4:
                return candidate
    return None


MAC_OLD_BASH = b'5.2.21'


def mac_program(option, path, bash=False):
    """`--mac-old-bash`・`--mac-rm` の値を確かめて返す(絶対パスの実行できるファイル。bash は版も)。"""
    if not os.path.isabs(path) or not os.path.isfile(path) or not os.access(path, os.X_OK):
        raise ValueError(f'{option} には、実行できるファイルの絶対パスを渡す: {path}')
    if bash:
        done = subprocess.run([path, '-c', 'IFS=.; printf %s "${BASH_VERSINFO[*]:0:3}"'], capture_output=True, timeout=30,
                              env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'})
        if done.stdout != MAC_OLD_BASH:
            raise ValueError(f'{option} の bash の版が {MAC_OLD_BASH.decode()} でない: {done.stdout[:80]!r}')
    return path


def real_tool(name):
    found = shutil.which(name, path='/usr/bin:/bin')
    if not found:
        raise AssertionError(f'{name} が /usr/bin:/bin に無い')
    return found


# ---- 組む道具 ----

class Tools:
    """観測用の包みと起動の包みを cc で組む。組めなければ比較全体を失敗にする。"""

    def __init__(self, base, rm=None):
        base.mkdir(parents=True, exist_ok=True)
        compiler = shutil.which('cc')
        if not compiler:
            raise AssertionError('cc が無い(観測用の包みを組めない。比較全体を失敗にする)')
        self.observer = base / 'observer'
        self.launcher = base / 'launcher'
        for source, target in ((FIXTURES / 'observer.c', self.observer), (FIXTURES / 'launcher.c', self.launcher)):
            done = subprocess.run([compiler, '-O2', '-w', '-o', str(target), str(source)], capture_output=True)
            if done.returncode != 0:
                raise AssertionError(f'{source.name} を組めない: {done.stderr.decode(errors="replace")[:400]}')
        self.real = {name: real_tool(name) for name in TOOL_NAMES}
        if rm:
            self.real['rm'] = rm   # 観測用の包みが呼ぶ本物の `rm`(`--mac-rm`)


TOOLS = None
FIXTURE = None
EUCJP = None   # 生成した ja_JP.eucJP の LOCPATH(作れなければ None)


def make_eucjp(base):
    """基準の容器と Linux の CI で、ja_JP.eucJP を localedef で作る(root 以外なので LOCPATH の下)。"""
    target = base / 'locales'
    target.mkdir(parents=True, exist_ok=True)
    done = subprocess.run(['localedef', '-i', 'ja_JP', '-f', 'EUC-JP', str(target / 'ja_JP.eucJP')],
                          capture_output=True, timeout=300, env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'})
    if not (target / 'ja_JP.eucJP' / 'LC_CTYPE').is_file():
        raise AssertionError(f'ja_JP.eucJP を作れない: {done.stderr.decode(errors="replace")[:300]}')
    return target


# ---- フォルダで配る形の地域設定(別名・壊れたデータ・項目の数が合わないデータ) ----

ALIASES = None   # 生成した別名と壊れたデータの LOCPATH(作れなければ None)
# 項目の数が合わないデータ: 種類 → (作る項目の数, 数を変えたうえで位置を 1 つだけ 4 の倍数からずらす項目の数)。元の数は基準の glibc 2.39 の値。
# `LC_TIME` の 111 は glibc 2.17〜2.26 の形。
COUNT_KINDS = {'ADDRESS': ((14,), (14,)), 'COLLATE': ((20,), (20,)), 'CTYPE': ((85,), ()), 'IDENTIFICATION': ((17,), ()), 'MEASUREMENT': ((3,), ()),
               'MESSAGES': ((6,), ()), 'MONETARY': ((47,), (47,)), 'NAME': ((8,), ()), 'NUMERIC': ((7,), (7,)), 'PAPER': ((4,), (4,)),
               'TELEPHONE': ((6,), ()), 'TIME': ((111, 158, 160, 170), (158, 160))}
COUNT_WORDS = {'ADDRESS': 6, 'COLLATE': 0, 'MONETARY': 38, 'NUMERIC': 3, 'PAPER': 0, 'TIME': 50}   # ずらす項目(数を値に持つ項目)の番号
COUNT_SOURCES = {'E': 'ja_JP', 'U': 'de_DE'}   # EUC-JP と UTF-8


def count_data():
    """項目の数が合わないデータの一覧: (フォルダの名前, 元の地域設定, 種類, 項目の数, 位置をずらすか)。"""
    return [(f'y{key}{category[:3]}_{"mis" if moved else ""}{count}', source, category, count, moved)
            for key, source in COUNT_SOURCES.items() for category, both in COUNT_KINDS.items()
            for moved, counts in enumerate(both) for count in counts]


def make_aliases(base):
    """bash の文字の読み方の比較と同じ作り方で作り、項目の数が合わないデータを足す。"""
    folder = base / 'folder-locales'
    folder.mkdir()
    bash_text.make_locales(folder)
    for name, source, category, count, moved in count_data():
        shutil.copytree(folder / 'alias' / source, folder / 'alias' / name)
        path = folder / 'alias' / name / f'LC_{category}'
        path = path / f'SYS_LC_{category}' if path.is_dir() else path
        old = path.read_bytes()
        if struct.unpack('=I', old[4:8])[0] == count:
            raise AssertionError(f'項目の数が合うデータになった: {name}')
        data = bytearray(bash_text.with_count(old, count))
        if moved:
            at = 8 + 4 * COUNT_WORDS[category]
            data[at:at + 4] = struct.pack('=I', struct.unpack('=I', data[at:at + 4])[0] + 1)
        path.unlink()
        path.write_bytes(bytes(data))
    make_codesets(folder)
    # UTF-8 の ja_JP と、文字コードの名前の無い zh_CN(GBK)だけの置き場。
    pair = folder / 'pair'
    pair.mkdir()
    shutil.copytree(folder / 'alias/zh_CN', pair / 'zh_CN')
    subprocess.run(['localedef', '-c', '-i', 'ja_JP', '-f', 'UTF-8', str(pair / 'ja_JP.utf8')], capture_output=True, timeout=300)
    if not (pair / 'ja_JP.utf8/LC_CTYPE').is_file():
        raise AssertionError('ja_JP.utf8 を作れない')
    return folder / 'alias'


# ---- 文字コードごとの地域設定(群「文字コード」) ----

# 止まる文字コード 21 種: 文字コード → (元の地域設定, 旧版の `--dry-run` の終了値)。2 は、旧版が自分の文を読み違えて構文の誤りになり、
# 1 は glibc の異常終了の後に 290 行で終わる。
STOPPED_CODESETS = {
    'GB18030': ('zh_CN', 2), 'BIG5': ('zh_TW', 2), 'BIG5-HKSCS': ('zh_HK', 2), 'JOHAB': ('ko_KR', 2), 'SHIFT_JIS': ('ja_JP', 2),
    'TCVN5712-1': ('vi_VN', 1), 'GBK': ('zh_CN', 0), 'GB2312': ('zh_CN', 0), 'EUC-KR': ('ko_KR', 0), 'EUC-TW': ('zh_TW', 0),
    'CP949': ('ko_KR', 0), 'KOI8-R': ('ru_RU', 0), 'KOI8-U': ('uk_UA', 0), 'KOI8-T': ('tg_TJ', 0), 'CP1251': ('bg_BG', 0),
    'CP1255': ('yi_US', 0), 'TIS-620': ('th_TH', 0), 'ARMSCII-8': ('hy_AM', 0), 'GEORGIAN-PS': ('ka_GE', 0), 'PT154': ('kk_KZ', 0),
    'RK1048': ('kk_KZ', 0)}
ISO_CODESETS = [f'ISO-8859-{n}' for n in (1, *bash_text.OTHER_ISO)]
# 文字コード → フォルダの名前。名前から文字コードも言語も分からない物にする(訳を引かせない)。
CODESET_FOLDERS = {codeset: f'cs{index:02d}' for index, codeset in enumerate(('UTF-8', 'EUC-JP', *ISO_CODESETS, *STOPPED_CODESETS))}


def make_codesets(folder):
    """bash の文字の読み方の比較が作った物は写し、ほかは localedef で作る。作れなければ失敗にする。"""
    made = {codeset: name for name, _, codeset in bash_text.BUILT}

    def one(item):
        codeset, name = item
        target = folder / 'cs' / name
        if codeset in made:
            shutil.copytree(folder / made[codeset], target)
        else:
            source = STOPPED_CODESETS[codeset][0] if codeset in STOPPED_CODESETS else 'en_US'
            # `-c` は警告があっても作る(終了値 1)。できたファイルで確かめる。
            subprocess.run(['localedef', '-c', '-i', source, '-f', codeset, str(target)], capture_output=True, timeout=300,
                           env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'})
        if not (target / 'LC_CTYPE').is_file() or not (target / 'LC_TIME').is_file():
            raise AssertionError(f'地域設定を作れない: {codeset}')
    (folder / 'cs').mkdir()
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        list(pool.map(one, CODESET_FOLDERS.items()))


def codeset_env(codeset):
    return {'LC_ALL': 'C'} if codeset == 'ASCII' else {'LOCPATH': '@CS', 'LC_ALL': CODESET_FOLDERS[codeset]}


def folder_label(pairs, folder=True):
    return ' '.join(f'{name}={value}' for name, value in pairs) + ('' if folder else '(機械の地域設定)')


FOLDER_LAUNCHES = FIXTURES / 'folder_launches.json'
CODESET_CASES = FIXTURES / 'codeset_cases.json'
# 今の「地域設定」の群のうち、Rust が文字コードの確かめ(448 行)で止まる件の、組ごとの名前の数。
STOPPED_COUNTS = {'データ': 205, 'GBK(旧版も GBK)': 7, 'GBK(旧版は進む)': 22}
TCVN_COUNT = 53
# 置き場に UTF-8 の ja_JP と GBK の zh_CN だけが在るときの、認めた差(管理担当の共通の条件。stderr の文だけ)。
PAIR_ENGLISH = tuple(f'地域設定/置き場2つ LC_TIME=zh_CN.foo[{label}]' for label in (
    'mktempの失敗', 'mktempの失敗-空白と引用符の名', 'rmの失敗', 'rmの失敗-長いプロンプト', 'wcの失敗'))   # 道具の文が、旧版は英語、Rust は日本語
PAIR_STOPPED = '地域設定/置き場2つ LC_ALL=zh_CN.foo['          # Rust は GBK で止まり、旧版は ASCII で進む(15 件)


def codeset_cases():
    return json.loads(CODESET_CASES.read_text(encoding='utf-8'))


def mismatched_pairs():
    """項目の数が合わないデータの件の、環境の組。"""
    codesets = {source: codeset for _, source, codeset in bash_text.BUILT[1:3] + [('', 'de_DE', 'UTF-8')]}
    out = []
    for name, (source, _, _) in bash_text.COUNTS.items():
        out += [[('LC_ALL', name)], [('LC_ALL', f'{name}.{codesets[source]}')], [('LC_ALL', name), ('LC_CTYPE', 'C')]]
    return out + [[('LC_ALL', item[0]), *rest] for item in count_data() for rest in ([], [('LC_CTYPE', 'C')])]


TOOL_ENGLISH = (     # (旧版の英語の行, 同じ事柄の日本語の行の前と後ろ)
    (rb"mktemp: failed to create directory via template '([^\n]*)': Permission denied",
     'mktemp: テンプレート `', "' からディレクトリを作成できません: 許可がありません"),
    (rb"rm: cannot remove '([^\n]*)': Permission denied", "rm: '", "' を削除できません: 許可がありません"),
    (rb"wc: '(standard input)': Is a directory", 'wc: ', ': ディレクトリです'),
)


def in_japanese(old_err, problems):
    """英語の道具の文のちょうど 1 行を、日本語の同じ文にする(8 進の字は元のバイトへ戻す)。"""
    found = [(match, head, tail) for pattern, head, tail in TOOL_ENGLISH for match in re.finditer(rb'^' + pattern + rb'$', old_err, re.M)]
    if len(found) != 1:
        problems.append(f'認めた差の形でない(道具の英語の文が 1 行でない): {old_err[:300]!r}')
        return old_err
    match, head, tail = found[0]
    name = re.sub(rb'\\([0-3][0-7]{2})', lambda item: bytes([int(item.group(1), 8)]), match.group(1))
    name = '標準入力'.encode() if name == b'standard input' else name
    return old_err[:match.start()] + head.encode() + name + tail.encode() + old_err[match.end():]


def admitted(case, old_err, problems):
    """認めた差の件だけ、旧版の stderr を、認めた行だけ Rust の形にして返す。ほかの行は、呼び出し元が全バイトで比べる。"""
    return in_japanese(old_err, problems) if case.name in PAIR_ENGLISH else old_err


def check_admitted(cases):
    """認めた差の件が、決まった名前と件数で全部在り、一覧の外の件に認めた形が付いていないこと。"""
    names = {case.name for case in cases}
    listed = codeset_cases()
    counts = {**STOPPED_COUNTS, 'TCVN5712-1 の使い方の誤り': TCVN_COUNT}
    if {key: len(set(listed[key])) for key in counts} != counts or any(len(listed[key]) != counts[key] for key in counts):
        raise AssertionError(f'文字コードで止まる件の一覧の数が、決まった {counts} でない: { {key: len(listed[key]) for key in counts} }')
    stopped = {f'地域設定/{label}': kind for kind in STOPPED_COUNTS for label in listed[kind]}
    if len(stopped) != sum(STOPPED_COUNTS.values()) or not stopped.keys() <= names or not set(PAIR_ENGLISH) <= names:
        raise AssertionError(f'認めた差の件が比較に無いか、2 つの組に在る: {sorted((stopped.keys() | set(PAIR_ENGLISH)) - names)[:5]}')
    found = {case.name: case.fixed for case in cases if case.fixed and case.group == '地域設定'}
    if found != {name: 'データ' if kind == 'データ' else 'GBK' for name, kind in stopped.items()}:
        raise AssertionError('文字コードで止まると扱う「地域設定」の件が、一覧と違う')
    # GBK のフォルダの件の分け方は、bash の文字の読み方の比較(check_bash_text.py)が本物の bash で確かめた組と同じ。
    known = {kind: {f'フォルダ[{key}]' for key, (_, used) in bash_text.ALIAS_STOPS.items() if (used == 'GBK') == (kind == 'GBK(旧版も GBK)')}
             for kind in ('GBK(旧版も GBK)', 'GBK(旧版は進む)')}
    pair = {name.partition('/')[2] for name in names if name.startswith(PAIR_STOPPED)}
    if len(pair) != 15 or set(listed['GBK(旧版も GBK)']) != known['GBK(旧版も GBK)'] or set(listed['GBK(旧版は進む)']) != known['GBK(旧版は進む)'] | pair:
        raise AssertionError('GBK の件の分け方が、check_bash_text.py の ALIAS_STOPS と違う')
    kinds = {}
    for case in cases:
        if case.group == '文字コード':
            kinds[case.kind] = kinds.get(case.kind, 0) + 1
    if kinds != CODESET_COUNTS:
        raise AssertionError(f'「文字コード」の群の組ごとの件数が、決まった数でない: {kinds}')
    plain = [case.name for case in cases if case.group not in ('地域設定', '文字コード') and (case.fixed or case.like or case.soh or case.twin)]
    if plain:
        raise AssertionError(f'認めた差の形が、決まった群の外の件に付いている: {plain[:3]}')


# ---- 比較の入力に使わない環境変数 ----

def excluded_env():
    data = json.loads(EXCLUDED_ENV.read_text(encoding='utf-8'))
    return set(data['names']), tuple(data['prefixes']) + (tuple(data.get('mac_prefixes', ())) if not LINUX else ())


def check_input_env(entries, allowed):
    names, prefixes = excluded_env()
    for entry in entries:
        name = entry.split(b'=', 1)[0].decode(errors='replace')
        if (name in names or name.startswith(prefixes)) and name not in allowed:
            raise AssertionError(f'比較の入力に使わない環境変数をケースに使った: {name}')


# ---- 旧版の bash 自身の行を英語へ戻す(2026-11-11 22:31 の決定の当て方) ----

def read_mo(path):
    """`.mo` の msgid → msgstr(単数の形)。"""
    data = Path(path).read_bytes()
    magic = data[:4]
    order = '<' if magic == b'\xde\x12\x04\x95' else '>' if magic == b'\x95\x04\x12\xde' else None
    if order is None:
        raise AssertionError(f'{path} が .mo でない')
    count, originals, translations = struct.unpack_from(order + '3I', data, 8)
    out = {}
    for index in range(count):
        length, offset = struct.unpack_from(order + '2I', data, originals + index * 8)
        length2, offset2 = struct.unpack_from(order + '2I', data, translations + index * 8)
        out[data[offset:offset + length].split(b'\0')[0]] = data[offset2:offset2 + length2].split(b'\0')[0]
    return out


def find_mo(domain, language='ja'):
    for base in ('/usr/share/locale', '/usr/share/locale-langpack'):
        path = Path(base) / language / 'LC_MESSAGES' / f'{domain}.mo'
        if path.is_file():
            return path
    return None


# 旧版の区間で bash 自身が出す文の原文(bash 5.2.21 の msgid)。訳があれば、訳から原文へ戻す。
BASH_BODIES = (
    b'%s: integer expression expected',
    b'setlocale: LC_ALL: cannot change locale (%s)',
    b'setlocale: LC_ALL: cannot change locale (%s): %s',
    b'shell level (%d) too high, resetting to 1',
    b'command substitution: ignored null byte in input',
    b'write error: %s',
    b'%s: command not found',
    b'%s: invalid option',
    b'HOME not set',
    b'OLDPWD not set',
    b"unexpected EOF while looking for matching `%c'",
)
USAGE_LEAD = b'%s: usage: '
CWD_ERROR = b'%s: error retrieving current directory: %s: %s\n'
GETCWD_ERRSTR = b'getcwd: cannot access parent directories'
CWD_LEAD = b'error retrieving current directory'
LINE_FORMS = (b'%s: line %d: ', b'line %d: ')
WARNING = b'warning: '
CORE = b'(core dumped) '
LONGEST_SIGNAL_DESC = 24
SIGNAL_DESCS = (b'Hangup', b'Interrupt', b'Quit', b'Illegal instruction', b'Trace/breakpoint trap', b'Aborted',
                b'Bus error', b'Floating point exception', b'Killed', b'User defined signal 1',
                b'Segmentation fault', b'User defined signal 2', b'Broken pipe', b'Alarm clock', b'Terminated',
                b'Stack fault', b'Child exited', b'Continued', b'Stopped (signal)', b'Stopped',
                b'Stopped (tty input)', b'Stopped (tty output)', b'Urgent I/O condition',
                b'CPU time limit exceeded', b'File size limit exceeded', b'Virtual timer expired',
                b'Profiling timer expired', b'Window changed', b'I/O possible', b'Power failure', b'Bad system call')


def template_regex(template):
    """`printf` の書式を、値を拾う正規表現にする(`%s` は最短、`%d` は数)。"""
    out = b''
    index = 0
    while index < len(template):
        if template[index:index + 1] == b'%' and index + 1 < len(template):
            conversion = template[index + 1:index + 2]
            if conversion == b's':
                out += b'(.*?)'
            elif conversion == b'c':
                out += b'(.)'
            elif conversion == b'd':
                out += b'(-?[0-9]+)'
            elif conversion == b'%':
                out += b'%'
            else:
                out += re.escape(template[index:index + 2])
            index += 2
            continue
        out += re.escape(template[index:index + 1])
        index += 1
    return re.compile(b'^' + out + b'$', re.S)


def fill(template, values):
    out = template
    for value in values:
        position = re.search(rb'%[sdc]', out)
        out = out[:position.start()] + value + out[position.end():]
    return out.replace(b'%%', b'%')


class Back:
    """旧版の bash 自身の行を英語の原文へ戻す表(基準の容器の bash.mo と libc.mo から作る)。"""

    def __init__(self, bash=None, libc=None):
        bash_path, libc_path = find_mo('bash'), find_mo('libc')
        self.bash = bash if bash is not None else (read_mo(bash_path) if bash_path else {})
        libc_table = libc if libc is not None else (read_mo(libc_path) if libc_path else {})
        self.libc_back = {}
        for msgid, msgstr in libc_table.items():
            if msgid and msgstr and b'%' not in msgid and msgstr != msgid:
                self.libc_back.setdefault(msgstr, msgid)
        # C の地域設定の旧版は英語の名前のまま出すので、英語の名前もそのまま戻せるようにする。
        self.signal_back = {desc: desc for desc in SIGNAL_DESCS}
        self.signal_back.update({libc_table.get(desc, desc): desc for desc in SIGNAL_DESCS})
        self.bodies = [(body, self.translated(body)) for body in BASH_BODIES]
        self.cwd_error = (CWD_ERROR.rstrip(b'\n'), self.translated(CWD_ERROR).rstrip(b'\n'))
        self.lines = [self.translated(form) for form in LINE_FORMS]
        self.warning = self.translated(WARNING)
        self.core = self.translated(CORE)
        self.usage = self.translated(USAGE_LEAD)

    def translated(self, msgid):
        return self.bash.get(msgid) or msgid

    def value(self, text):
        """値の中の libc の訳(strerror など)を原文へ戻す。"""
        return self.libc_back.get(text, text)

    def body(self, text):
        """`warning: ` などの後ろの本文を戻す。戻せなければ None。"""
        if text.isascii():
            for english, _ in self.bodies:
                if template_regex(english).match(text):
                    return text
        for english, local in self.bodies:
            found = template_regex(local).match(text)
            if found:
                return fill(english, [self.value(group) for group in found.groups()])
        return text if text.isascii() else None

    def notice(self, text, codeset='UTF-8'):
        """ジョブの知らせの本文(`%5d <信号の名前><詰め>[(core dumped) ]<命令>`)。"""
        found = re.match(rb'^( *[0-9]+) (.*)$', text, re.S)
        if not found:
            return None
        pid, rest = found.groups()
        for local, english in sorted(self.signal_back.items(), key=lambda item: -len(item[0])):
            if not rest.startswith(local):
                continue
            tail = rest[len(local):]
            # bash は詰めを `%*s`(負なら左寄せの幅)で出す。訳の長さ(地域設定の文字コードのバイト数)で詰めた空白を外す。
            width = LONGEST_SIGNAL_DESC - len(local if codeset != 'EUC-JP' else local.decode('utf-8').encode('euc_jp'))
            spaces = width if width >= 0 else -width
            if not tail.startswith(b' ' * spaces):
                continue
            tail = tail[spaces:]
            core = b''
            for mark in (self.core, CORE):
                if tail.startswith(mark):
                    core, tail = CORE, tail[len(mark):]
                    break
            english_width = LONGEST_SIGNAL_DESC - len(english)
            padding = b' ' * (english_width if english_width >= 0 else -english_width)
            return pid + b' ' + english + padding + core + tail
        return None

    def english(self, line, codeset='UTF-8'):
        """1 行(改行を除く)を戻す。bash 自身の行でなければそのまま。戻せない行は Mismatch。"""
        def decode(part):
            if codeset == 'EUC-JP':
                try:
                    return part.decode('euc_jp').encode('utf-8')
                except UnicodeDecodeError:
                    return part
            return part

        def raw(part):
            """decode の逆(訳でない所は、旧版が出したバイトのまま比べる)。"""
            return part if decode(part) == part and codeset != 'EUC-JP' else part.decode('utf-8').encode('euc_jp')

        head = FIXED_NAME + b': '
        if line.startswith(head):
            rest = decode(line[len(head):])
            number = None
            # 罠の文字列の構文の誤り(`trap: line 2: …`・`interrupt trap: line 2: …`)。名前は訳されない。
            for name in (b'trap: ', b'interrupt trap: '):
                if rest.startswith(name):
                    head, rest = head + name, rest[len(name):]
                    break
            for form in [b'line %d: '] + [f for f in self.lines]:
                found = template_regex(form + b'%s').match(rest)
                if found:
                    number, rest = found.group(1), found.group(2)
                    break
            if number is None:
                found = re.match('^行 ([0-9]+): (.*)$'.encode(), rest, re.S)
                if found:
                    number, rest = found.groups()
            if number is None:
                raise Mismatch(f'bash の行の番号を読めない: {line!r}')
            prefix = head + b'line ' + number + b': '
            for mark in (WARNING, self.warning):
                if rest.startswith(mark):
                    body = self.body(rest[len(mark):])
                    if body is None:
                        raise Mismatch(f'bash の警告の行を英語へ戻せない: {line!r}')
                    return prefix + WARNING + body
            if re.match(rb'^ *[0-9]+ ', rest):
                notice = self.notice(rest, codeset)
                if notice is None:
                    raise Mismatch(f'ジョブの知らせの行を英語へ戻せない: {line!r}')
                return prefix + notice
            body = self.body(rest)
            if body is None:
                # 組み込みの命令の名前の後ろの本文(`[: …`・`echo: …`)。
                found = re.match(rb'^([^:]+): (.*)$', rest, re.S)
                if found:
                    inner = self.body(found.group(2))
                    if inner is not None:
                        return prefix + found.group(1) + b': ' + inner
                # `cd: <名前>: <errno の文>`・`<パス>: <errno の文>`(後ろの文だけを戻す。名前はそのまま)。
                lead, mark, tail = rest.rpartition(b': ')
                if mark and (tail in self.libc_back or tail in ERRNO_LINES):
                    return prefix + raw(lead) + mark + self.value(tail)
                raise Mismatch(f'bash の行を英語へ戻せない: {line!r}')
            return prefix + body
        if line.startswith(b'bash: '):
            rest = decode(line[len(b'bash: '):])
            for mark in (WARNING, self.warning):
                if rest.startswith(mark):
                    body = self.body(rest[len(mark):])
                    if body is None:
                        raise Mismatch(f'bash の起動の警告を英語へ戻せない: {line!r}')
                    return b'bash: ' + WARNING + body
            if not rest.isascii():
                raise Mismatch(f'bash の起動の行を英語へ戻せない: {line!r}')
            return b'bash: ' + rest
        usage = fill(self.usage, [b'cd'])
        if line.startswith(b'cd: ') and decode(line).startswith(usage):
            return fill(USAGE_LEAD, [b'cd']) + decode(line)[len(usage):]
        for who in (b'shell-init', b'job-working-directory', b'pwd'):
            if line.startswith(who + b': '):
                # bash 5.2.21 は `<名>: ` + 「error retrieving current directory」(訳) + `: ` +
                # bash_getcwd_errstr(訳) + `: ` + strerror(libc の訳)を出す(基準の容器で測った)。
                text = decode(line)
                errstrs = b'|'.join(re.escape(e) for e in (GETCWD_ERRSTR, self.translated(GETCWD_ERRSTR)))
                for template in self.cwd_error:
                    _, _, tail = template.partition(b'%s')
                    # 書式の `%s` を順に: 名前・bash_getcwd_errstr(訳の有無の両方)・strerror。
                    parts = tail.split(b'%s')
                    if len(parts) != 3:
                        continue
                    regex = (b'^(.*?)' + re.escape(parts[0]) + b'(' + errstrs + b')' + re.escape(parts[1]) +
                             b'(.*)' + re.escape(parts[2]) + b'$')
                    found = re.match(regex, text, re.S)
                    if found:
                        return fill(self.cwd_error[0], [found.group(1), GETCWD_ERRSTR, self.value(found.group(3))])
                raise Mismatch(f'cwd の誤りの行を英語へ戻せない: {line!r}')
        return line


BACK = None


def normalize_old(stderr, codeset='UTF-8'):
    """旧版の stderr: bash の文の先頭の旧版のパスを固定名にし、bash 自身の行を英語へ戻す。"""
    stderr = stderr.replace(str(OLD).encode() + b': ', FIXED_NAME + b': ')
    lines = stderr.split(b'\n')
    out = [BACK.english(line, codeset) for line in lines[:-1]]
    out.append(lines[-1])
    return b'\n'.join(out)


JOB_LINE = re.compile(rb'job-working-directory: [^\n]*\n')


def usage_order(case, stderr, usage):
    """旧版の stderr で、使い方の文の直後に回った job-working-directory の警告を、使い方の文の直前へ戻す(#613)。

    作業フォルダが消えていて `PWD` も無い旧版は、使い方の文を出すパイプの 2 つの子を作った後に、親の bash がこの 1 行を
    出す。親と子は並行に動くので、機械が混むと、警告が使い方の文の後に回る。Rust はいつも前に出すので、旧版だけに当てる。
    戻すのは、`ERROR [usage] ` の 1 行・使い方の文の全部・警告の 1 行がこの順で並んで終わる形だけ。警告が無い形・2 回
    出た形・使い方の文の途中に割り込んだ形は、そのまま返す(差として見える)。"""
    if case.cwd != 'GONE':
        return stderr
    before, mark, warning = stderr.partition(usage)
    if not mark or not before.endswith(b'\n') or not JOB_LINE.fullmatch(warning):
        return stderr
    if not before[:-1].rpartition(b'\n')[2].startswith(b'ERROR [usage] '):
        return stderr
    return before + warning + usage


PID_NOTICE = re.compile(rb'^(implement-agent\.sh: line [0-9]+: )'
                        rb'( *)([0-9]+)( )', re.M)


def mask_pids(stderr):
    """ジョブの知らせの行の pid を伏せ、伏せた pid の並びを返す(06:58 の決定)。

    行の番号は伏せないので、違えば差になる。pid の字面が bash の `%5ld` の形(右寄せの5桁)でなければ、伏せずに残す
    (差として見えるように)。"""
    pids = []

    def replace(found):
        pid = int(found.group(3))
        if (found.group(2) + found.group(3)) != b'%5d' % pid:
            return found.group(0)
        pids.append(pid)
        return found.group(1) + b'<pid>' + found.group(4)

    masked = PID_NOTICE.sub(replace, stderr)
    return masked, pids


# ---- ケース ----

def b(value):
    return value if isinstance(value, bytes) else str(value).encode()


@dataclasses.dataclass
class Case:
    """1 つの比較。`@R` はケースの根(同じ絶対パスで旧版と Rust を順に流す)、`@OBS` は観測用の包みのフォルダ。"""

    group: str
    label: str
    args: list
    env: dict = None          # 既定の環境(PATH・HOME)に足す・上書きする値。None の値は消す
    raw_env: list = None      # 環境の項目の並び(これを渡す。重複・名前の無い項目も)
    setup: object = None      # setup(root: Path)
    cwd: str = 'work'         # 根からの相対。'GONE' は起動の前に消したフォルダ
    seal: str = None          # 根からの相対。起動の包みが cwd に入った後、exec の前に権限を 0000 にするフォルダ
    stdin: bytes = None       # None は /dev/null・'pipe' は、最後まで流す比較が書き口を持つパイプ
    stdout: str = 'file'      # 'file'・'devfull'・'closed'・'devnull'・'pipe'(RLIMIT_FSIZE の外)・'nearly'
    stderr: str = 'file'
    fsize: int = None
    core0: bool = False
    core1: bool = False       # RLIMIT_CORE を 1 にする(子が core を残さないことを決める。ジョブの知らせのケース)
    ignore: tuple = ()
    block: tuple = ()
    stop: tuple = None        # (`<地点>[:<何回目>]`, 信号の名前か None)。止めたら swap → 信号 → 合図の順
    stop_group: bool = False  # stop の信号を、本体だけでなくプロセスグループ全体へ送るか
    swap: object = None       # swap(root)(止めている間に行う差し替え・権限の変更。比較の根の中だけ)
    waits: str = None         # 'reader'(差し替えの直後に FIFO の読み手を開く)・'signal'・'ignored'(合図の後、FIFO を開いて待つ間に stop の信号を送る。'ignored' は読み手も開く。'writer' はプロンプトの FIFO を待つ間に信号を送り、その後で書き手を開く)
    umask: int = None         # 起動の umask
    fsize_line: tuple = None  # (k, d): ログの k 行目(0 から)の先頭 + d バイトを RLIMIT_FSIZE にする
    legacy_env: dict = None   # 旧版だけの環境の上書き(型が 0 個の時刻帯のファイルの 1 件だけ)
    rust_env: dict = None     # Rust だけの環境の上書き(同上)
    codex: bool = True        # 観測用の codex を obs/bin に置くか(境界で旧版を止める)
    outside: bool = False     # `@TMP`(/tmp の下の固有の名前のフォルダ)を使うか
    guard_functions: bool = False   # BASH_ENV の関数を、止まらない形で置く(自己検査の段だけ)
    eucjp: bool = False       # Rust が dirname・basename を起動する(決定の表の (2))
    allowed_env: tuple = ()   # 比較の入力に使わない環境変数のうち、このケースだけで使うもの
    mac: bool = True          # Mac の範囲で流すか
    mac_reason: str = None    # Mac で流さない理由(OS の動きの違いで決まるもの)
    gnu_rm: bool = False      # 保護領域の途中がフォルダでない(GNU の `rm -f` は成功、BSD は失敗)
    repeat: int = 1
    needs: tuple = ()         # 旧版が必ず起動する道具(比べる前提が成り立ったことの確かめ)
    close: tuple = ()         # 起動時に閉じる標準の fd(固定期待の段だけ)
    wrapper: bool = True      # PATH の観測用の包みを置くか(包みの有無の段だけ外す)
    expect: object = None     # expect(side, root, legacy) -> 問題の一覧(完了条件の決まった値)
    launches: tuple = None    # Rust が起動してよい道具(None は、eucjp と `--prompt-file` の形から決める)
    kind: str = None          # 群「文字コード」の組(組ごとの件数を固定する)
    fixed: str = None         # Rust が 448 行の所で止まる件: 文字コードの名前か 'データ'(合わないデータ)
    like: dict = None         # 認めた差の件: Rust を、この環境を足した旧版と比べる
    judge_old: object = None  # like の件で、件の環境のままの旧版を確かめる judge_old(old, reference, rust) -> 問題の一覧
    same_line: bytes = None   # like の件でも、件の環境のままの旧版と同じでなければならない行の頭
    soh: bool = False         # 旧版の stderr から 0x01 を除いて比べる(TCVN5712-1)
    twin: object = None       # 旧版を流さない件: 同じ形で、名前だけが普通の Case
    hidden: bytes = None      # twin と比べる間、同じ印に置き換える名前

    @property
    def name(self):
        return f'{self.group}/{self.label}'

    @property
    def point(self):
        """止める地点の名前(何回目かを除く)。"""
        return self.stop[0].split(':')[0] if self.stop else None

    @property
    def visit(self):
        return int((self.stop[0].split(':') + ['1'])[1]) if self.stop else 1

    @property
    def dry_run(self):
        return '--dry-run' in self.args


def base_env(root, case):
    entries = {
        'PATH': f'{root}/obs/bin:/usr/bin:/bin' if case.wrapper else '/usr/bin:/bin',
        'HOME': f'{root}/home',
    }
    if case.env:
        for key, value in case.env.items():
            if value is None:
                entries.pop(key, None)
            else:
                entries[key] = value
    return [b(key) + b'=' + b(value) for key, value in entries.items()]


def expand(value, root, wrapper=True):
    value = b(value)
    if ALIASES is not None:
        value = value.replace(b'@LOC-ALIAS', str(ALIASES).encode()).replace(b'@LOC-PAIR', str(ALIASES.parent / 'pair').encode())
    if EUCJP is not None:
        value = value.replace(b'@LOC', str(EUCJP).encode())
    if not wrapper:
        value = value.replace(b'@OBS:', b'')
    return (value.replace(b'@OBS', str(root).encode() + b'/obs/bin').replace(b'@TMP', os.fsencode(outside_of(root)))
            .replace(b'@CS', str(ALIASES.parent / 'cs').encode() if ALIASES is not None else b'@CS')
            .replace(b'@R', str(root).encode()))


def outside_of(root):
    """`@TMP`: /tmp の下の、比較の根ごとに固有の名前のフォルダ(作るのは outside のケースだけ。終わったら正確なパスだけを消す)。"""
    return Path('/tmp') / f'r4x2-{os.getpid()}-{sha256_bytes(str(root).encode())[:12]}'


def default_layout(root):
    (root / 'work').mkdir()
    (root / 'home').mkdir()
    (root / 'p.md').write_bytes(b'hello\n')


@dataclasses.dataclass
class Side:
    returncode: int
    stdout: bytes
    stderr: bytes
    tree: dict
    records: dict
    marks: list
    pid: int
    timed_out: bool = False
    initial: dict = None
    at_boundary: bool = False      # 境界に届いたか(tree と initial は、境界で止めている間の木)
    span: tuple = (0, 0)           # 起動の前と終わりの後の時刻(秒)
    zone: tuple = (None, None)     # この側に渡した TZ・TZDIR
    masked: object = None          # 伏せた後の値(Masked。固定期待から作る側は初めから持つ)
    children: tuple = ()           # 観測用の包みの記録のほかに、この側の子と分かっている pid(R4X-3 の待ちの子)
    run: object = None             # R4X-3 の比較器の観測(境界で止める比較では None)


def read_record(path):
    data = path.read_bytes()
    record = {'argv': [], 'env': []}
    index = 0
    while index < len(data):
        end = data.index(b'\n', index)
        head = data[index:end].split(b' ', 1)
        key = head[0].decode()
        value = head[1] if len(head) > 1 else b''
        index = end + 1
        if key in ('arg', 'env', 'cwd', 'point', 'fd'):
            length = int(value)
            field = data[index:index + length]
            index += length + 1
            if key == 'arg':
                record['argv'].append(field)
            elif key == 'fd':
                record.setdefault('fds', []).append(field)
            elif key == 'env':
                record['env'].append(field)
            else:
                record[key] = field
        else:
            record[key] = value
    return record


def records_of(root):
    out = {}
    log = root / 'obs' / 'log'
    for path in sorted(log.iterdir()) if log.is_dir() else []:
        tool, number = path.name.rsplit('.', 1)
        out.setdefault(tool, []).append((int(number), read_record(path)))
    return {tool: [record for _, record in sorted(items)] for tool, items in out.items()}


FIXED_LINK_MODE = 0o777   # Mac の固定期待(Linux で作る)の symlink の mode


def link_mode(info):
    """symlink の mode。Linux は常に 0777。Mac は作ったときの umask が効く(比較器の umask は 022 なので 0755)。模擬では、
    symlink の mode を取り違えた比べ方を Linux で見つけるため、Mac の値として読む。"""
    return 0o755 if SIMULATE_MAC else stat.S_IMODE(info.st_mode)


def made_link_mode():
    """この機械で、比較器が今の umask で作る symlink の mode(実際に 1 つ作って測る)。"""
    with tempfile.TemporaryDirectory() as folder:
        link = Path(folder, 'link')
        os.symlink('none', link)
        return link_mode(link.lstat())


def snapshot(root, force=True):
    """根の下の全エントリ(包み・印・入出力のフォルダを除く)の種類・mode・中身・リンク先。`@TMP` も含める。

    force: 読めないフォルダとファイルの中も取る(mode を先に記録し、所有者の読み取りと検索だけを一時的に足して、必ず元へ
    戻す。対象は根の下の通常ファイルとフォルダだけで、symlink は辿らない)。流す前と、プロセスが終わった後に使う。境界で
    止めている間は force=False(権限を変えない。読めない物は `unreadable` と記録する)。"""
    out = {}

    def opened(name, folder, mode, extra, action):
        if mode & extra == extra or not force:
            return action()
        os.chmod(name, mode | extra, dir_fd=folder)
        try:
            return action()
        finally:
            os.chmod(name, mode, dir_fd=folder)

    def visit(name, folder, key):
        """folder は、name が在るフォルダの fd(パスの長さの上限を超える木も取れるように、名前だけでたどる)。"""
        info = os.lstat(name, dir_fd=folder)
        mode = stat.S_IMODE(info.st_mode)
        if stat.S_ISLNK(info.st_mode):
            out[key] = ('symlink', link_mode(info), os.fsencode(os.readlink(name, dir_fd=folder)))
        elif stat.S_ISREG(info.st_mode):
            def read():
                with os.fdopen(os.open(name, os.O_RDONLY, dir_fd=folder), 'rb') as handle:
                    return handle.read()
            try:
                data = opened(name, folder, mode, 0o400, read)
            except PermissionError:
                data = 'unreadable'
            out[key] = ('file', mode, data)
        elif stat.S_ISDIR(info.st_mode):
            out[key] = ('directory', mode, None)

            def walk():
                inner = os.open(name, os.O_RDONLY | os.O_DIRECTORY, dir_fd=folder)
                try:
                    for child in sorted(os.listdir(inner)):
                        visit(child, inner, f'{key}/{child}')
                finally:
                    os.close(inner)
            try:
                opened(name, folder, mode, 0o500, walk)
            except PermissionError:
                out[key] = ('directory', mode, 'unreadable')
        elif stat.S_ISFIFO(info.st_mode):
            out[key] = ('fifo', mode, None)
        else:
            out[key] = ('other', mode, None)

    for item in sorted(root.iterdir()):
        if item.name in ('obs', 'stop', 'io'):
            continue
        visit(str(item), None, item.name)
    if outside_of(root).is_dir():
        visit(str(outside_of(root)), None, '@TMP')
    return out


TIMEOUT = 120


def tool_order(case):
    """旧版が dirname・basename を起動する順の地点(390・391・868・678・915 行)と argv の最後の値。"""
    prompt = last_value(case.args, b'--prompt-file') or b''
    log_file = last_value(case.args, b'--log-file') or b''
    dirname, basename = [], []
    if log_file:
        dirname.append(('dirname', log_file))
        basename.append(('basename', log_file))
    if not prompt.startswith(b'/') and not prompt.startswith(b'@R'):
        dirname.append(('prompt-dirname', prompt))
        basename.append(('prompt-basename', prompt))
    return dirname, basename + [('bin-basename', b'codex')] * 2


# BASH_ENV の関数(旧版だけ)。決まった行の呼び出しの、決まった回数目で印を書いて合図を待ち、`builtin` で本物を呼ぶ。
# 子は起動しない。コマンド置換の中では変数が戻るので、回数はファイルに置く。
FUNCTION_TEXT = """{name}() {{
  case "${{BASH_LINENO[0]}}" in
    {lines})
      builtin local r4x_n=0
      builtin read -r r4x_n <'{stop}/count' || :
      r4x_n=$((r4x_n + 1))
      builtin printf '%s\\n' "$r4x_n" >|'{stop}/count'
      if [ "$r4x_n" -eq {nth} ]; then
        {{ builtin printf 'function\\n' >|'{stop}/stop-{point}'; builtin read -r -N 1 r4x_n || :; }} <>'{stop}/fifo'
      fi ;;
  esac
  builtin {name} "$@"
}}
"""


def function_file(root, point, nth):
    name, lines = FUNCTION_POINTS[point]
    path = root / 'stop' / f'env-{name}'
    (root / 'stop/count').write_text('0\n')
    path.write_text(FUNCTION_TEXT.format(name=name, lines='|'.join(map(str, lines)), stop=root / 'stop', nth=nth,
                                         point=point))
    return path


def prepare(case, root):
    remove_root(root)
    root.mkdir(parents=True)
    for name in ('obs/bin', 'obs/log', 'obs/points', 'stop', 'io'):
        (root / name).mkdir(parents=True)
    for tool in (*TOOL_NAMES, *(('codex',) if case.codex else ())):
        shutil.copy(TOOLS.observer, root / 'obs/bin' / tool)
    dirname, basename = tool_order(case)
    lines = [f'real.{tool}={TOOLS.real[tool]}' for tool in TOOL_NAMES]
    lines += [f'log={root}/obs/log', f'stop={case.point or "none"}', f'nth={case.visit}', f'stopdir={root}/stop']
    lines += [f'order.{tool}={",".join(point for point, _ in order)}'
              for tool, order in (('dirname', dirname), ('basename', basename)) if order]
    (root / 'obs/conf').write_text('\n'.join(lines) + '\n')
    os.mkfifo(root / 'stop/fifo')
    if case.outside:
        outside_of(root).mkdir()
    (case.setup or default_layout)(root)
    if case.cwd == 'GONE':
        (root / 'gone').mkdir(exist_ok=True)


def remove_root(root):
    """比較の根と `@TMP`(このケースの正確なパスだけ)を消す。"""
    for path in (root, outside_of(root)):
        if path.exists():
            make_writable(path)
            shutil.rmtree(path, ignore_errors=True)


def make_writable(path):
    """消す前に、根の下のフォルダとファイルを読み書きできるようにする(symlink は辿らず、当てない)。"""
    def allow(name, folder, need, mode):
        try:
            info = os.lstat(name, dir_fd=folder)
            if not stat.S_ISLNK(info.st_mode) and info.st_mode & need != need:
                os.chmod(name, mode, dir_fd=folder)
        except OSError:
            pass

    try:
        # パスの長さの上限を超える木も直せるように、名前とフォルダの fd でたどる。
        for _, dirs, files, folder in os.fwalk(path):
            for name in dirs:
                allow(name, folder, 0o700, 0o755)
            for name in files:
                allow(name, folder, 0o600, 0o644)
    except OSError:
        pass
    try:
        if stat.S_ISDIR(os.lstat(path).st_mode):
            os.chmod(path, 0o755)
    except OSError:
        pass


NEARLY = 65534


def open_stream(kind, path, write=True):
    if kind == 'file':
        return os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    if kind == 'nearly':
        # 先に NEARLY バイトを書いたファイルへ足す(R4X-3。上限まで 2 バイトだけ残す)。
        path.write_bytes(b'z' * NEARLY)
        return os.open(path, os.O_WRONLY | os.O_APPEND)
    if kind == 'devfull':
        return os.open('/dev/full', os.O_WRONLY)
    if kind == 'devnull':
        return os.open('/dev/null', os.O_WRONLY)
    if kind == 'closed':
        read_end, write_end = os.pipe()
        os.close(read_end)
        return write_end
    raise ValueError(kind)


class Collector:
    """パイプの書き先: 書く側の fd と、読み切る別スレッド(RLIMIT_FSIZE はパイプに効かない)。"""

    def __init__(self):
        self.read_end, self.write_end = os.pipe()
        self.data = b''
        self.thread = threading.Thread(target=self.collect, daemon=True)
        self.thread.start()

    def collect(self):
        while True:
            part = os.read(self.read_end, 65536)
            if not part:
                os.close(self.read_end)
                return
            self.data += part

    def result(self):
        self.thread.join(TIMEOUT)
        if self.thread.is_alive():
            raise AssertionError('パイプの書き先が閉じない')
        return self.data


def args_prefix():
    return [str(OLD)]


def send(process, number, group=False):
    """比較の相手へ信号を送る(本体だけか、プロセスグループ全体)。"""
    if group:
        support_proc.signal_group(process.pid, number)
    else:
        os.kill(process.pid, number)


def stop_group(process):
    """止めるための送信(時間切れ・片付け)。この後に直接の子を回収するので reap=process.poll を渡す(#532 の使い分け)。
    プロセスグループがもう無ければ何もしない。Mac の EPERM の送り直しは support_proc.signal_group の決まりのとおり。"""
    try:
        support_proc.signal_group(process.pid, signal.SIGKILL, reap=process.poll)
    except ProcessLookupError:
        pass


def wait_gone(pids, timeout):
    """pids のプロセスが全部終わるまで、合わせて最大 timeout 秒待つ。全部が終わったら True。
    終わったかは support_proc.DEAD_STATES(None・Z・X)で、1 回の読みで決める。"""
    deadline = time.monotonic() + timeout
    for pid in pids:
        # 期限を過ぎても、少なくとも 1 回は読む(終わっているものを残っていると読まない)。
        left = max(deadline - time.monotonic(), 0.05)
        done, _ = support_proc.wait_state(pid, lambda state: state in support_proc.DEAD_STATES, left)
        if not done:
            return False
    return True


def case_entries(case, root, legacy):
    """この側に渡す環境の項目(BASH_ENV を除く)。"""
    entries = [expand(e, root, case.wrapper) for e in case.raw_env] if case.raw_env is not None else base_env(root, case)
    changes = (case.legacy_env if legacy else case.rust_env) or {}
    entries = [e for e in entries if e.split(b'=', 1)[0].decode(errors='replace') not in changes]
    entries += [b(key) + b'=' + b(value) for key, value in changes.items()]
    return [expand(e, root, case.wrapper) for e in entries]


def release(root):
    """止め所で待つ相手へ 1 バイトの合図を送る。読み手が先に終わっていれば何もしない。"""
    try:
        fd = os.open(root / 'stop' / 'fifo', os.O_WRONLY | os.O_NONBLOCK)
        try:
            os.write(fd, b'g')
        finally:
            os.close(fd)
    except OSError as error:
        # 読み手が先に終わった(ENXIO)か、開いた後に終わった(EPIPE)。
        if error.errno not in (errno_module.ENXIO, errno_module.EPIPE):
            raise


STALL_SECONDS = 0.4


def wait_stalled(process, reading=False):
    """FIFO の `open` で待っていること: 眠っている状態が STALL_SECONDS の間続く(Linux は wchan も見る)。reading なら、
    子の出力を読む管で待つ旧版(子が `open` で待つ)も認める。"""
    deadline = time.monotonic() + TIMEOUT
    since = None
    while time.monotonic() < deadline and process.poll() is None:
        asleep = support_proc.process_state(process.pid) in ('S', 'I')
        if LINUX and asleep:
            try:
                channel = Path(f'/proc/{process.pid}/wchan').read_text()
            except OSError:
                channel = '0'
            asleep = (channel in ('', '0') or 'fifo' in channel or 'wait_for_partner' in channel or
                      reading and 'pipe' in channel)
        now = time.monotonic()
        since = (since or now) if asleep else None
        if since is not None and now - since >= STALL_SECONDS:
            return True
        time.sleep(0.02)
    return False


def feed_prompt(root, data=b'x\n'):
    """プロンプトの所に置いた FIFO へ、書き手として data を書いて閉じる(読み手が開くまで待つ)。"""
    deadline = time.monotonic() + TIMEOUT
    while True:
        try:
            fd = os.open(root / 'p.md', os.O_WRONLY | os.O_NONBLOCK)
            break
        except OSError as error:
            if error.errno != errno_module.ENXIO or time.monotonic() > deadline:
                raise
            time.sleep(0.01)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)


def open_reader(root):
    """既定名のログの所に置いた FIFO の読み手を開く。"""
    return os.open(root / FIRST_LOG, os.O_RDONLY | os.O_NONBLOCK)


# Rust だけが旧版と違う動きをしたときの文。時間切れとは別の、結果の違いとして数える(`differing`)。
KEPT_OPENING = '信号の後も、ログの FIFO の open で待ち続けている'
LEFT_WRITER = '信号の後に、プロンプトの FIFO の書き手を待たずに終わった'
OPENING_SECONDS = 5


def still_opening(process, seconds=OPENING_SECONDS):
    """信号の後も、FIFO の `open` で眠った状態が、途切れずに seconds の間続いたか。本体が終われば偽。

    Linux だけで見る。Mac には、眠っている所を示す wchan が無い。眠っているだけでは、道具の終わりを待つ形などと見分けられず、
    混んだ機械で誤るので、Mac では今までどおり時間切れにする。"""
    if not LINUX:
        return False
    deadline = time.monotonic() + TIMEOUT
    since = None
    while time.monotonic() < deadline and process.poll() is None:
        try:
            channel = Path(f'/proc/{process.pid}/wchan').read_text()
        except OSError:
            channel = ''
        now = time.monotonic()
        since = (since or now) if 'fifo' in channel or 'wait_for_partner' in channel else None
        if since is not None and now - since >= seconds:
            return True
        time.sleep(0.02)
    return False


def signal_in_open(case, root, process, legacy):
    """FIFO の `open` で待つ間に、stop の信号を送る(`waits` の 'signal'・'ignored'・'writer')。開いた読み手の fd を返す。"""
    if case.waits in ('signal', 'ignored'):
        if not wait_stalled(process):
            raise AssertionError('FIFO の open で待っていることを確かめられない')
        os.kill(process.pid, SIGNALS[case.stop[1]])
        if case.waits == 'ignored':
            if not wait_stalled(process):
                raise AssertionError('無視した信号の後に、FIFO の open で待ち続けていない')
            return open_reader(root)
        if not legacy and still_opening(process):
            raise Mismatch(KEPT_OPENING)
    if case.waits == 'writer':
        for moment in ('信号の前', '信号の後'):
            if not wait_stalled(process, reading=True):
                if moment == '信号の後' and not legacy and process.poll() is not None:
                    raise Mismatch(LEFT_WRITER)
                raise AssertionError(f'{moment}に、プロンプトの FIFO の open で待っていない')
            if moment == '信号の前':
                os.kill(process.pid, SIGNALS[case.stop[1]])
        feed_prompt(root)
    return None


FIRST_LOG = 'work/.claude/reviews/implementer-codex-iter1.md'


def kill_at_boundary(process, root):
    """境界で止まっている本体と、旧版の timeout・観測用の codex を SIGKILL で止める(codex は合図を待っているので、記録の
    親の pid はまだ生きている)。"""
    os.kill(process.pid, signal.SIGKILL)
    process.wait()
    for record in records_of(root).get('codex', []):
        for key in ('ppid', 'pid'):
            pid = int(record.get(key, b'0'))
            if pid > 1 and pid != process.pid:
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass


def run_side(case, root, legacy, run=None):
    """1 つの側を流す。run は、最後まで流す比較器(R4X-3)の操作の束(prepare・options・tick・finish・before_mask・close)。
    無ければ、境界で両方をその場で止める。"""
    if legacy and case.twin is not None:
        raise AssertionError(f'旧版が終わらないかもしれない件を、旧版に流そうとした: {case.name}')
    prepare(case, root)
    if run is not None:
        run.prepare(root)
    entries = case_entries(case, root, legacy)
    check_input_env(entries, case.allowed_env)
    zone = tuple(next((e.split(b'=', 1)[1] for e in entries if e.startswith(name + b'=')), None)
                 for name in (b'TZ', b'TZDIR'))
    if legacy and (case.guard_functions or case.point in FUNCTION_POINTS):
        if case.guard_functions:
            files = [function_file(root, point, 0) for point in FUNCTION_POINTS]
            path = root / 'stop/env-all'
            path.write_text(''.join(f.read_text() for f in files))
        else:
            path = function_file(root, case.point, case.visit)
        entries.append(b'BASH_ENV=' + str(path).encode())
    initial = snapshot(root)
    plain_initial = None if case.dry_run or run is not None else snapshot(root, force=False)
    if case.cwd == 'GONE':
        # 起動の包みが exec の前に消すフォルダ(比較の前提)。
        initial.pop('gone', None)
        if plain_initial is not None:
            plain_initial.pop('gone', None)
    env_file = root / 'io' / 'env'
    env_file.write_bytes(b''.join(e + b'\0' for e in entries))
    options = []
    if case.fsize is not None:
        options += ['--fsize', str(case.fsize)]
    if case.umask is not None:
        options += ['--umask', f'{case.umask:o}']
    if case.core1:
        options += ['--core1']
    elif case.core0:
        options += ['--core0']
    for number in case.ignore:
        options += ['--ignore', str(int(number))]
    for number in case.block:
        options += ['--block', str(int(number))]
    for number in getattr(case, 'close', ()):
        options += ['--close', str(int(number))]
    if case.cwd == 'GONE':
        options += ['--rmdir', str(root / 'gone')]
    if case.seal:
        options += ['--seal', str(root / case.seal)]
    options += run.options(root) if run is not None else []
    options += ['--env-file', str(env_file)]
    args = [expand(a, root) for a in case.args]
    if legacy and getattr(case, 'strace', None):
        program = [str(TOOLS.launcher), *options, '--', shutil.which('strace'), 'strace', '-f', '-qq', '-e',
                   'trace=execve', '-e', 'signal=none', '-v', '-s', '1048576', '-o', str(case.strace),
                   BASH, *args_prefix(), *args]
    elif legacy:
        program = [str(TOOLS.launcher), *options, '--', BASH, 'bash', str(OLD), *args]
    else:
        # 境界に届きうる起動(`--dry-run` でない)では、境界でも止めて木を取る。
        points = [case.stop[0]] if case.stop and case.point not in WRAPPER_POINTS else []
        points += [] if case.dry_run or run is not None else ['boundary']
        (root / 'stop/point').write_text(''.join(f'{point}\n' for point in points))
        # 最後まで流す比較では、止め所が無くても、待ちの印(`waits`)のために渡す。
        stop = [b'--r4x1-stop', str(root / 'stop').encode()] if points or run is not None else []
        program = [str(TOOLS.launcher), *options, '--', str(FIXTURE), 'implement_agent_contract', *stop, *args]
    if case.stdin is None:
        stdin = os.open('/dev/null', os.O_RDONLY)
    elif case.stdin == 'pipe':
        stdin = run.input_pipe()
    else:
        (root / 'io' / 'stdin').write_bytes(case.stdin)
        stdin = os.open(root / 'io' / 'stdin', os.O_RDONLY)
    collectors = {name: Collector() for name in ('stdout', 'stderr') if getattr(case, name) == 'pipe'}
    stdout, stderr = (collectors[name].write_end if name in collectors else
                      open_stream(getattr(case, name), root / 'io' / name) for name in ('stdout', 'stderr'))
    cwd = root / case.cwd if case.cwd != 'GONE' else root / 'gone'
    process = None
    begin = int(time.time())
    try:
        if run is not None:
            run.starting(legacy)
        process = subprocess.Popen(program, cwd=cwd, stdin=stdin, stdout=stdout, stderr=stderr,
                                   start_new_session=True, env={})
    finally:
        for fd in (stdin, stdout, stderr):
            os.close(fd)
    timed_out = False
    at_boundary = False
    tree = None
    reader = None
    mark = root / 'stop' / f'stop-{case.point}'
    waiting = case.stop is not None
    try:
        deadline = time.monotonic() + (TIMEOUT if run is None else run.time_limit)
        while process.poll() is None:
            if waiting and mark.exists():
                waiting = False
                if case.swap:
                    case.swap(root)
                if case.waits == 'reader':
                    reader = open_reader(root)
                if case.stop[1] and not case.waits:
                    send(process, SIGNALS[case.stop[1]], case.stop_group)
                release(root)
                reader = signal_in_open(case, root, process, legacy) or reader
            if run is not None:
                run.tick(process)
            elif (root / 'stop/stop-boundary').exists():
                at_boundary = True
                tree = snapshot(root, force=False)
                kill_at_boundary(process, root)
                break
            if time.monotonic() > deadline:
                timed_out = True
                break
            time.sleep(0.003 if run is None else run.interval)
        if waiting and mark.exists():
            release(root)
        try:
            process.wait(timeout=1 if timed_out else TIMEOUT)
        except subprocess.TimeoutExpired:
            timed_out = True
            stop_group(process)
            process.wait()
        records = records_of(root)
        # 残った包みと道具が終わるのを待つ(比較の共通の補助 support_proc の状態の読み)。
        if run is not None:
            timed_out = not run.finish(process, records) or timed_out
        elif not wait_gone([int(r['pid']) for items in records.values() for r in items if 'pid' in r], TIMEOUT):
            timed_out = True
        records = records_of(root)
    finally:
        try:
            stop_group(process)
        except PermissionError:
            # 片付けの送信。止められない子が残れば、上の wait_gone が時間切れとして記録する。
            pass
        if run is not None:
            run.close()
        if reader is not None:
            os.close(reader)
    end = int(time.time())
    out, err = (collectors[name].result() if name in collectors else
                (root / 'io' / name).read_bytes() if getattr(case, name) in ('file', 'nearly') else b''
                for name in ('stdout', 'stderr'))
    marks = sorted(p.name for p in (root / 'stop').iterdir() if p.name.startswith('stop-'))
    side = Side(process.returncode, out, err, tree if at_boundary else snapshot(root), records, marks, process.pid,
                timed_out, plain_initial if at_boundary else initial, at_boundary, (begin, end), zone)
    if run is not None:
        run.before_mask(side)
    side.masked = mask_side(case, root, side)
    return side


# ---- 伏せ方(2026-11-11 22:31・2026-11-12 06:58 の決定の当て方) ----

STATE_NAME = re.compile(rb'(/implement-)([A-Za-z0-9]{6})(?![A-Za-z0-9])')
STATE_CUT = re.compile(rb'(/implement-)([A-Za-z0-9]{1,5})$')
TEMPLATE_NAME = b'XXXXXX'   # `mktemp` の文に出る字面(実行ごとに変わらない)
DATE_LINE = re.compile('^(- 実行日時: )([^\n]*)(\n|$)'.encode(), re.M)
DATE_SHAPE = re.compile(rb'[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}')
LOG_LEAD = '# 外部ランナー実行記録'.encode()
STATE_MASK = b'<state>'
DATE_MASK = b'<date>'
DATE_LENGTH = 19
DATES = {}
DATES_LOCK = threading.Lock()


def real_dates(zone, first, last):
    """本物の date が、その TZ・TZDIR で出す字面の集合(first〜last 秒)。"""
    wanted = range(first, last + 1)
    with DATES_LOCK:
        table = DATES.setdefault(zone, {})
        missing = [n for n in wanted if n not in table]
    if missing:
        env = {b'PATH': b'/usr/bin:/bin', b'LC_ALL': b'C'}
        env.update({name: value for name, value in zip((b'TZ', b'TZDIR'), zone) if value is not None})
        tool = shutil.which('date', path='/usr/bin:/bin')
        form = '+%Y-%m-%d %H:%M:%S'
        if sys.platform == 'darwin':
            lines = [subprocess.run([tool, '-r', str(n), form], capture_output=True, env=env, timeout=30,
                                    check=True).stdout.strip() for n in missing]
        else:
            done = subprocess.run([tool, '-f', '-', form], input=b''.join(b'@%d\n' % n for n in missing),
                                  capture_output=True, env=env, timeout=30, check=True)
            lines = done.stdout.splitlines()
        if len(lines) != len(missing):
            raise AssertionError(f'date の行の数が違う: {len(lines)}・{len(missing)}')
        with DATES_LOCK:
            table.update(zip(missing, lines))
    return {table[n] for n in wanted}


@dataclasses.dataclass
class Masked:
    """伏せた後の値。stdout・stderr・木(種類・mode・中身の sha256 かリンク先)と、伏せ方の誤り。"""

    stdout: bytes
    stderr: bytes
    tree: dict
    initial: dict
    problems: list
    names: list
    texts: dict = None   # ログの伏せた中身(違いを見せるため)
    small: dict = None   # 小さいファイルの伏せた中身(不一致のときに見せるため)
    removals: dict = None   # `rm` の失敗の行が 2 行以上続くファイルの、その行を並べ替えた中身の sha256(Mac の固定期待だけが使う)


SMALL = 2048   # 不一致のときに中身を見せるファイルの大きさの上限
REMOVE_LINES = re.compile(rb"(?:^rm: cannot remove '[^\n]*\n){2,}", re.M)


def sorted_removals(value):
    """続いた `rm: cannot remove …` の行を、名前の順に並べ替える。

    `rm -rf` が消す順は、フォルダを読む順(ファイルシステムが決める)なので、別の機械では並びが違う。"""
    return REMOVE_LINES.sub(lambda found: b''.join(sorted(found.group(0).splitlines(True))), value)


def mask_side(case, root, side):
    """保護領域の名前の 6 文字と、ログの実行日時を伏せる。形・時刻の範囲・名前が 1 つに揃うことを確かめる。"""
    problems = []
    names = set()
    texts, small, removals = {}, {}, {}
    marks = [(str(root).encode(), ROOT_MARK), (os.fsencode(outside_of(root)), OUTSIDE_MARK)]

    def known(found):
        if found.group(2) == TEMPLATE_NAME:
            return found.group(0)
        names.add(found.group(2))
        return found.group(1) + STATE_MASK

    def text(data):
        if case.hidden:
            data = data.replace(case.hidden, NAME_MARK)
        data = STATE_NAME.sub(known, data)
        if case.fsize is not None:
            # 欄の途中で切れた名前: 残った字の形を確かめて伏せる(長さは残す。旧版と同じ位置で切れる)。
            data = STATE_CUT.sub(lambda f: f.group(1) + b'?' * len(f.group(2)), data)
        return data

    def date(found):
        value, newline = found.group(2), found.group(3)
        if value == b'':
            return found.group(0)
        allowed = real_dates(side.zone, side.span[0], side.span[1])
        if len(value) == DATE_LENGTH and DATE_SHAPE.fullmatch(value):
            if value in allowed:
                return found.group(1) + DATE_MASK + newline
            problems.append(f'実行日時が始めと終わりの間に無い: {value!r}(date の値 {sorted(allowed)[:3]!r})')
        elif case.fsize is not None and not newline and any(item.startswith(value) for item in allowed):
            return found.group(1) + b'?' * len(value)
        else:
            problems.append(f'実行日時の形が違う: {value!r}')
        return found.group(0)

    def tree(entries):
        if entries is None:
            return None
        out = {}
        for key, (kind, mode, value) in entries.items():
            name = text(os.fsencode(key))
            if isinstance(value, bytes):
                value = text(value)
                if kind == 'file' and value.startswith(LOG_LEAD):
                    value = DATE_LINE.sub(date, value)
                for path, mark in marks:
                    value = value.replace(path, mark)
                if kind == 'file':
                    if value.startswith(LOG_LEAD):
                        texts[os.fsdecode(name)] = value
                    key = name.decode('utf-8', 'surrogateescape')
                    if len(value) <= SMALL:
                        small[key] = value
                    if REMOVE_LINES.search(value):
                        removals[key] = sha256_bytes(sorted_removals(value))
                    value = sha256_bytes(value)
                else:
                    value = value.decode('utf-8', 'surrogateescape')
            out[name.decode('utf-8', 'surrogateescape')] = (kind, mode, value)
        return out

    stdout = text(side.stdout)
    if stdout.startswith(LOG_LEAD):
        # R4X-3 の「同じファイル」: 生出力のファイルがログに替えられ、ログの中身が標準出力へ出る。
        stdout = DATE_LINE.sub(date, stdout)
    masked = Masked(stdout, text(side.stderr), tree(side.tree), tree(side.initial),
                    problems, [], texts, small, removals)
    for items in side.records.values():
        for record in items:
            record['argv'] = [text(a) for a in record['argv']]
            record['env'] = [text(e) for e in record['env']]
            if 'cwd' in record:
                record['cwd'] = text(record['cwd'])
    masked.names = sorted(names)
    if len(names) > 1:
        problems.append(f'保護領域の名前が {len(names)} つある: {sorted(names)!r}')
    return masked


# ---- 比べ方 ----

def last_value(args, name):
    """旧版の引数の解析で、その名前の最後の値(値の無い名前は None)。"""
    value = None
    words = [b(a) for a in args]
    index = 0
    names = {b'--runner', b'--prompt-file', b'--cwd', b'--model', b'--log-file', b'--probe-timeout', b'--run-timeout'}
    while index < len(words):
        word = words[index]
        if word == b'--dry-run':
            index += 1
            continue
        if word in names:
            if index + 1 >= len(words):
                return value
            if word == name:
                value = words[index + 1]
            index += 2
            continue
        return value
    return value


def locale_codeset(entries):
    """旧 bash の地域設定の文字コード(訳した行を UTF-8 へ戻すため)。"""
    env = {}
    for entry in entries:
        if b'=' in entry:
            key, value = entry.split(b'=', 1)
            env.setdefault(key, value)
    name = env.get(b'LC_ALL') or env.get(b'LC_MESSAGES') or env.get(b'LANG') or b''
    return 'EUC-JP' if b'euc' in name.lower() else 'UTF-8'


NOT_REPRODUCED = (b'LOG_SWAP_PY',)
LOCALE_NAMES = (b'LANG', b'LC_ALL', b'LOCPATH')


def env_parts(entries):
    # BASH_ENV は、旧版だけを止める道具(検査と操作の間で止める関数)。Rust には渡さない。
    kept = sorted(e for e in entries if e.split(b'=', 1)[0] not in (*NOT_REPRODUCED, b'BASH_ENV'))
    removed = {e.split(b'=', 1)[0]: e.split(b'=', 1)[1] for e in entries if e.split(b'=', 1)[0] in NOT_REPRODUCED}
    return kept, removed


RUST_NEVER = ('mkdir', 'chmod', 'date', 'codex')


def compare_records(case, root, old, rust, inherited, problems):
    prompt = last_value(case.args, b'--prompt-file') or b''
    launches = set()
    if prompt.startswith(b'-'):
        launches.add('grep')
    if case.eucjp or case.launches is not None:
        launches |= {'dirname', 'basename', 'mktemp', 'rm', 'wc'} if case.launches is None else set(case.launches)
    orders = dict(zip(('dirname', 'basename'), tool_order(case)))
    for tool in RUST_NEVER:
        if rust.records.get(tool):
            problems.append(f'Rust が {tool} を起動した')
    for record in old.records.get('mkdir', []):
        if record.get('point') == b'unknown':
            problems.append(f'旧版の mkdir の argv が決まった形でない: {record["argv"]!r}')
    for tool in ('grep', 'dirname', 'basename', 'mktemp', 'wc', 'rm'):
        old_items = old.records.get(tool, [])
        rust_items = rust.records.get(tool, [])
        if tool in orders:
            want = [[b(tool), expand(value, root)] for _, value in orders[tool]]
        elif tool == 'grep':
            want = [[b'grep', b'-q', b'[^[:space:]]', expand(prompt, root)]]
        else:
            want = None
        if len(old_items) > (len(want) if want is not None else 1):
            problems.append(f'旧版の {tool} の起動が {len(old_items)} 回')
        for index, record in enumerate(old_items):
            if want is not None and (index >= len(want) or record['argv'] != want[index]):
                problems.append(f'旧版の {tool} の argv が決まった形でない: {record["argv"]!r}')
            # dirname・basename はコマンド置換のサブシェルの子(ERR の罠を受け継ぐので exec しない)。
            if tool == 'grep' and int(record.get('ppid', b'0')) != old.pid:
                problems.append(f'旧版の {tool} の親が旧版でない')
        if tool == 'basename' and old_items and not old.records.get('dirname') and old_items[0]['argv'][1:] != [b'codex']:
            problems.append('旧版が dirname より先に basename を起動した')
        if tool not in launches:
            if rust_items:
                problems.append(f'Rust が {tool} を起動した(決定の表の (1)(2) に当たらない)')
            continue
        # 678・915 行の basename の値は既定表の実行ファイル名だけなので、文は出ない。Rust は起動しない。
        # wc は、文を出すとき(プロンプトがフォルダへ替わったとき)だけ起動する。旧版の wc が文を出したら必須。
        if tool == 'basename':
            old_items = [r for r in old_items if r.get('point') != b'bin-basename']
        if tool == 'wc' and not rust_items and not re.search(rb'^wc: ', old.stderr, re.M):
            continue
        if len(old_items) != len(rust_items):
            problems.append(f'{tool} の起動の回数: 旧版 {len(old_items)}・Rust {len(rust_items)}')
            continue
        for o, r in zip(old_items, rust_items):
            if int(r.get('ppid', b'0')) != rust.pid:
                problems.append(f'Rust の {tool} の親が Rust でない')
            for key in ('argv', 'cwd', 'fd0', 'fd1', 'fd2', 'ignored', 'blocked'):
                if o.get(key) != r.get(key):
                    problems.append(f'{tool} の {key}: 旧版 {o.get(key)!r}・Rust {r.get(key)!r}')
            old_env, old_removed = env_parts(o['env'])
            rust_env, rust_removed = env_parts(r['env'])
            if case.like:
                # 環境の地域設定だけは、わざと違う(件の環境と、比べる相手の環境)。
                old_env, rust_env = ([e for e in env if e.split(b'=', 1)[0] not in LOCALE_NAMES] for env in (old_env, rust_env))
            if old_env != rust_env:
                only_old = sorted(set(old_env) - set(rust_env))
                only_rust = sorted(set(rust_env) - set(old_env))
                problems.append(f'{tool} の子の環境: 旧版だけ {only_old[:6]!r}・Rust だけ {only_rust[:6]!r}')
            for name in NOT_REPRODUCED:
                if rust_removed.get(name) != inherited.get(name):
                    problems.append(f'{tool} の {name.decode()} が受け継いだ値と違う(14:24 の決定): '
                                    f'{rust_removed.get(name)!r}')


def tree_problems(label, old, rust, rust_side=None, old_side=None):
    if old == rust:
        return []
    keys = sorted(set(old) | set(rust))
    changed = [k for k in keys if old.get(k) != rust.get(k)]
    detail = ''.join(f' {k}: 旧版 {old.get(k)!r:.160}・Rust {rust.get(k)!r:.160};' for k in changed[:3])
    for k in changed:
        a, z = ((s.masked.texts or {}).get(k) if s else None for s in (old_side, rust_side))
        if a is not None and z is not None:
            detail += ' ' + diff_text('ログ', a, z)
            break
    for k in changed[:3]:
        for name, s in (('旧版', old_side), ('Rust', rust_side)):
            content = (s.masked.small or {}).get(k) if s else None
            if content is not None:
                detail += f' {name}の {k} の中身: {content!r};'
    return [f'{label}が違う: {changed[:8]}{detail}']


def without_help(tree, problems):
    """境界の旧版の木から、保護領域の中のちょうど 1 つの空の help.txt(939 行)を外す。"""
    found = [k for k in tree if re.search(r'/implement-<state>/help\.txt$', k)]
    if len(found) != 1 or tree[found[0]][0] != 'file' or tree[found[0]][2] != sha256_bytes(b''):
        problems.append(f'境界の旧版の保護領域に、空の help.txt がちょうど 1 つでない: {[tree[k] for k in found]!r}')
    return {k: v for k, v in tree.items() if k not in found}


def compare_sides(case, root, old, rust, reference=None, compare_tools=None):
    """問題の一覧を返す(空なら一致)。reference は、途中で切れる出力の決定(22:26・22:38)の、stderr が切れない旧版。
    compare_tools は、道具の起動の比べ方(無ければ compare_records)。"""
    problems = []
    if old.timed_out or rust.timed_out:
        problems.append(f'時間切れ(旧版 {old.timed_out}・Rust {rust.timed_out})')
        return problems
    for side in (old, rust, *((reference,) if reference else ())):
        if side.masked is None:
            side.masked = mask_side(case, root, side)
    problems += [f'旧版: {p}' for p in old.masked.problems] + [f'Rust: {p}' for p in rust.masked.problems]
    entries = case_entries(case, root, legacy=False)
    inherited = {}
    for entry in entries:
        if b'=' in entry:
            key, value = entry.split(b'=', 1)
            inherited[key] = value
    codeset = locale_codeset(entries)
    old_err = usage_order(case, normalize_old(old.masked.stderr, codeset), USAGE_TXT.read_bytes())
    expected_code = old.returncode
    if reference is not None:
        full = normalize_old(reference.masked.stderr, codeset)
        if len(full) <= case.fsize:
            # (2) 置き換えた書き込みが切れない: stderr の切れない旧版に合わせ、終了値の差を認める。
            old_err, expected_code = full, reference.returncode
        else:
            # (3) 両方が切れる: 置き換えた出力を同じバイト数で切った物。
            old_err = full[:case.fsize]
    old_err, old_pids = mask_pids(old_err)
    rust_err, rust_pids = mask_pids(rust.masked.stderr)
    old_err = admitted(case, old_err, problems)
    if case.soh:
        if SOH not in old_err or SOH in rust_err:
            problems.append(f'0x01 が旧版だけに在る形でない: 旧版 {old_err[:200]!r}・Rust {rust_err[:200]!r}')
        old_err = whole_usage(case, old_err.replace(SOH, b''), problems)
    for pids, side, label in ((old_pids, old, '旧版'), (rust_pids, rust, 'Rust')):
        recorded = [int(r['pid']) for items in side.records.values() for r in items if 'pid' in r] + list(side.children)
        for pid in pids:
            if pid not in recorded and not (side is rust and pid == rust.pid):
                problems.append(f'{label} のジョブの知らせの pid {pid} が記録した子の pid {recorded} でない')
    old_tree = old.masked.tree
    if old.at_boundary != rust.at_boundary:
        problems.append(f'境界に届いたか: 旧版 {old.at_boundary}・Rust {rust.at_boundary}'
                        f'(終了値 旧版 {old.returncode}・Rust {rust.returncode}・stderr {rust_err[-300:]!r})')
    elif rust.at_boundary:
        old_tree = without_help(old_tree, problems)
    elif expected_code != rust.returncode:
        problems.append(f'終了値: 旧版 {expected_code}・Rust {rust.returncode}')
    if old_err != rust_err:
        problems.append(diff_text('stderr', old_err, rust_err))
    if old.masked.stdout != rust.masked.stdout:
        problems.append(diff_text('stdout', old.masked.stdout, rust.masked.stdout))
    problems += tree_problems('ファイルの残り', old_tree, rust.masked.tree, rust, old)
    if case.stop:
        want = f'stop-{case.point}'
        for label, side in (('旧版', old), ('Rust', rust)):
            if [m for m in side.marks if m != 'stop-boundary'] != [want]:
                problems.append(f'止めた地点が違う: 期待 {want}・{label} {side.marks}')
        problems += stopped_argv(case, root, old)
    for tool in case.needs:
        if not old.records.get(tool):
            problems.append(f'旧版が {tool} まで進まなかった(ケースの前提が成り立たない)')
    if case.expect is not None:
        for label, side in (('旧版', old), ('Rust', rust)):
            for problem in case.expect(side, root, side is old):
                problems.append(f'{label}: {problem}')
    (compare_tools or compare_records)(case, root, old, rust, inherited, problems)
    return problems


def stopped_argv(case, root, old):
    """包みで止めた旧版の起動が、期待した地点の呼び出しか(同じ道具を何か所もが使うので、argv でも確かめる)。"""
    base = case.point[:-len('-before')] if case.point.endswith('-before') else case.point
    if case.point in FUNCTION_POINTS or not isinstance(old.records, dict):
        return []
    hits = [r for items in old.records.values() for r in items if r.get('point') == b(base)]
    if any('point' in r for items in old.records.values() for r in items) and len(hits) < case.visit:
        return [f'止めた地点 {case.stop[0]} の起動の記録が旧版に無い']
    return []


def diff_text(label, old, new, limit=500):
    at = next((i for i, (x, y) in enumerate(zip(old, new)) if x != y), min(len(old), len(new)))
    start = max(at - 80, 0)
    return (f'{label} が違う({at} バイト目から): 旧版 {old[start:start + limit]!r} / '
            f'Rust {new[start:start + limit]!r}')


def needs_reference(case, old):
    """旧版の stderr が上限まで書かれた(途中で切れたかもしれない)ときだけ、故障の無い旧版と比べる。上限より短ければ
    切れていないので、置き換えた旧版の出力とそのまま比べる(故障が子の終わり方を変えるケースを含む)。"""
    return case.fsize is not None and case.stderr == 'file' and len(old.stderr) >= case.fsize


def run_case(case, root):
    """旧版と Rust を流して比べる。(問題の一覧, 境界の印を受けたか)。"""
    try:
        if case.twin is not None:
            return run_twin(case, root)
        if case.fsize_line is not None:
            case = dataclasses.replace(case, fsize=line_offset(case, root))
        old = run_side(case, root, legacy=True)
        if case.fixed or case.like:
            return run_admitted(case, root, old)
        reference = None
        if needs_reference(case, old):
            free = dataclasses.replace(case, stderr='pipe')
            reference = run_side(free, root, legacy=True)
            if str(OLD).encode() not in reference.stderr:
                reference = None
        rust = run_side(case, root, legacy=False)
        if case.name in MAC_DIFFERENCES:
            problems = mac_difference_problems(MAC_DIFFERENCES[case.name], case, root, old, rust)
        else:
            problems = compare_sides(case, root, old, rust, reference)
        problems += self_host_problems(old, rust)
        if case.name == WHOLE_USAGE:
            problems += c_usage_problems(case, root, rust)
        return problems, rust.at_boundary, (old, rust)
    except Mismatch as error:
        return [str(error)], False, None
    except Exception:  # noqa: BLE001  比較器の誤りもケースの不合格として出す
        return [f'比較器の例外: {traceback.format_exc()[-1500:]}'], False, None
    finally:
        remove_root(root)


# ---- 文字コードで旧版と分かれる件(認めた差)の比べ方 ----

STOP_EXIT = bash_text.STOP_EXIT
SOH = b'\x01'
NAME_MARK = b'@NAME@'
SELF_HOST = 4


# TCVN5712-1 の旧版は、290 行の `sed` が番兵の行を見つけられず、使い方の文の後に、スクリプトの最後の行の手前までを出す。使い方の文を
# 出すのは、この 1 件だけ(`check_review_agent.py` の WHOLE_USAGE_CASES と同じ形)。
WHOLE_USAGE = '文字コード/TCVN の使い方の誤り[引数/値なし--runner]'


def whole_usage(case, text, problems):
    """その 1 件の旧版の stderr が「ERROR の 1 行 + スクリプトの 2 行目から最後の行の手前まで」と全バイトで同じことを確かめ、
    同じ ERROR の行と決まった使い方の文にする。ほかの件では何もしない。"""
    if case.name != WHOLE_USAGE:
        return text
    first, _, rest = text.partition(b'\n')
    if not first.startswith(b'ERROR [usage] ') or rest != b''.join(OLD.read_bytes().splitlines(True)[1:-1]):
        problems.append('旧版の使い方の文が、スクリプトの 2 行目から最後の行の手前まででない(認めた差の形でない)')
        return text
    return first + b'\n' + USAGE_TXT.read_bytes()


def c_usage_problems(case, root, rust):
    """その 1 件の Rust の stderr が、`C` で流した旧版の stderr(ERROR の 1 行 + 使い方の文の全部)と、全バイトで同じこと。"""
    env = {key: value for key, value in case.env.items() if b(key) not in LOCALE_NAMES}
    plain = dataclasses.replace(case, env={**env, 'LC_ALL': 'C'}, soh=False)
    old = run_side(plain, root, legacy=True)
    old.masked = mask_side(plain, root, old)
    return c_usage_forms(old.masked.stderr, rust.masked.stderr)


def c_usage_forms(old, rust):
    first, _, rest = rust.partition(b'\n')
    problems = [] if old == rust else [diff_text('C で流した旧版の使い方の文', old, rust)]
    if not first.startswith(b'ERROR [usage] ') or rest != USAGE_TXT.read_bytes():
        problems.append('Rust の使い方の文が、ERROR の 1 行と使い方の文の全部でない')
    return problems


def self_host_problems(old, rust):
    """自分自身を起動しないための判定: 旧版が止めた(終了値 4)のに Rust が止めない件は、認める一覧に関わらず不合格。"""
    if old.returncode == SELF_HOST and rust.returncode != SELF_HOST:
        return [f'旧版は自分自身の起動を止めた(終了値 {SELF_HOST})のに、Rust は {rust.returncode}']
    return []


def fixed_problems(case, root, old, rust):
    """448 行の所で、決まった 1 行と終了値 20 で止まり、何も書かず、何も起動しないこと(`--log-file` があるときの、390・391 行の
    `dirname` と `basename` の 1 回ずつを除く)。"""
    if old.timed_out or rust.timed_out:
        return [f'時間切れ(旧版 {old.timed_out}・Rust {rust.timed_out})']
    problems = [f'Rust: {p}' for p in rust.masked.problems]
    if rust.returncode != STOP_EXIT or rust.at_boundary:
        problems.append(f'終了値が {STOP_EXIT} でない: {rust.returncode}')
    text = bash_text.UNUSABLE_TEXT if case.fixed == 'データ' else bash_text.STOP_TEXT.format(case.fixed)
    shown, line = rust.masked.stderr, text.encode()
    # 地域設定の警告(起動時と 354 行)は、旧版にも同じ所に出ているときだけ在ってよい。
    lead = shown[:-len(line)] if shown.endswith(line) else None
    if lead is None or lead and not (LOCALE_WARNINGS.fullmatch(lead) and normalize_old(old.masked.stderr).startswith(lead)):
        problems.append(diff_text('stderr', line, shown))
    if rust.stdout:
        problems.append(f'stdout が空でない: {rust.stdout[:200]!r}')
    problems += tree_problems('ファイルの残り(流す前と後)', rust.masked.initial, rust.masked.tree)
    log_file = last_value(case.args, b'--log-file')
    want = {tool: [[b(tool), expand(log_file, root)]] for tool in ('dirname', 'basename')} if log_file else {}
    launched = {tool: [record['argv'] for record in items] for tool, items in rust.records.items()}
    if launched != want:
        problems.append(f'止まる前の道具の起動が違う: 期待 {want}・Rust {launched}')
    return problems


# 地域設定の警告だけの並び(行の全部が、入っていない LC_ALL の警告)。
LOCALE_WARNINGS = re.compile(rb'(?:(?:bash|implement-agent\.sh: line [0-9]+): warning: setlocale: LC_ALL: cannot change locale \([^()\n]*\)\n)+')


def run_admitted(case, root, old):
    """旧版と分かれると決まっている件: 止まる件は決まった形と、ほかの件は、別の地域設定の旧版と比べる。"""
    rust = run_side(case, root, legacy=False)
    if case.fixed:
        problems = fixed_problems(case, root, old, rust)
        if case.judge_old:
            problems += [f'件の環境のままの旧版: {p}' for p in case.judge_old(old, None, rust)]
        return problems, rust.at_boundary, (old, rust)
    env = {key: value for key, value in case.env.items() if b(key) not in LOCALE_NAMES}
    other = dataclasses.replace(case, env={**env, **case.like})
    reference = run_side(other, root, legacy=True)
    if case.same_line:
        pattern = re.compile(rb'^[^\n]*' + re.escape(case.same_line) + rb'[^\n]*\n', re.M)
        lines = pattern.findall(old.masked.stderr)
        if len(lines) != 1 or len(pattern.findall(reference.masked.stderr)) != 1:
            return [f'件の環境のままの旧版と比べる行が 1 行でない: {lines!r}'], rust.at_boundary, (old, rust)
        reference.masked.stderr = pattern.sub(lambda found: lines[0], reference.masked.stderr)
    problems = compare_sides(other, root, reference, rust) + self_host_problems(old, rust)
    problems += [f'件の環境のままの旧版: {p}' for p in case.judge_old(old, reference, rust)]
    return problems, rust.at_boundary, (old, rust)


def judge_unbound(line):
    """旧版が、変数の直後の `・`・`。` の 1 バイト目を変数の名前に含め、line 行で終わること。Rust の残す物は、旧版より多くない。"""
    def check(old, reference, rust):
        found = re.findall(rb': line ([0-9]+): \S+: unbound variable\n', old.masked.stderr)
        problems = [] if old.returncode == 1 and found == [b(line)] else [f'終了値 1 と {line} 行の unbound variable でない: {old.returncode} {found}']
        more = sorted(set(rust.masked.tree) - set(old.masked.tree))
        return problems + ([f'Rust の残す物が旧版より多い: {more[:5]}'] if more else [])
    return check


def judge_stopped(code):
    """止まる文字コードの旧版の終わり方が、決まった終了値のままであること。"""
    return lambda old, reference, rust: [] if old.returncode == code else [f'終了値が {code} でない: {old.returncode}']


def judge_host(old, reference, rust):
    """切れた字の直後の改行: 旧版は改行を区切りと読まずに進み(0)、Rust は止まる(4)。"""
    codes = (old.returncode, rust.returncode)
    return [] if codes == (0, SELF_HOST) else [f'終了値が 旧版 0・Rust {SELF_HOST} でない: {codes}']


CANDIDATE_LINE = '候補 ='.encode()


def judge_candidate(old, reference, rust):
    """`codex` の直後の切れた字: 違うのは、ログの候補の欄だけ。"""
    problems = [f'{key} が違う' for key in ('stdout', 'stderr') if getattr(old.masked, key) != getattr(rust.masked, key)]
    if old.returncode != rust.returncode:
        problems.append(f'終了値: 旧版 {old.returncode}・Rust {rust.returncode}')
    trees = [dict(side.masked.tree) for side in (old, rust)]
    logs = [side.masked.texts for side in (old, rust)]
    if len(logs[0]) != 1 or logs[0].keys() != logs[1].keys():
        return problems + [f'ログが 1 つでない: {[sorted(item) for item in logs]}']
    (name, before), after = *logs[0].items(), *logs[1].values()
    kinds = [tree.pop(name)[:2] for tree in trees]
    lines = [text.split(b'\n') for text in (before, after)]
    changed = [pair for pair in zip(*lines) if pair[0] != pair[1]]
    if trees[0] != trees[1] or kinds[0] != kinds[1] or len(lines[0]) != len(lines[1]) or len(changed) != 1 or CANDIDATE_LINE not in changed[0][0]:
        problems.append(f'ログの候補の欄の 1 行だけの差でない: {changed[:3]!r}')
    return problems


def run_twin(case, root):
    """旧版を流さない件(`\\` と切れた字の並びを含むログの場所)。名前だけが普通の件を旧版と比べ、その Rust と、名前を置き換えたほかは
    同じことを確かめる。"""
    plain, name, case = case.twin, case.hidden, dataclasses.replace(case, hidden=None)
    old = run_side(plain, root, legacy=True)
    known = run_side(plain, root, legacy=False)
    problems = [f'普通の名前: {p}' for p in compare_sides(plain, root, old, known)]
    rust = run_side(case, root, legacy=False)
    if case.expect is not None:
        problems += [f'Rust: {p}' for p in case.expect(rust, root, False)]
    sides = []
    for word, side in ((PLAIN_NAME, known), (name, rust)):
        masked = mask_side(dataclasses.replace(case, hidden=word), root, side)
        problems += masked.problems
        sides.append((side, masked))
    (known, left), (rust, right) = sides
    for key in ('returncode', 'marks', 'timed_out', 'at_boundary'):
        if getattr(known, key) != getattr(rust, key):
            problems.append(f'名前だけで {key} が変わった: {getattr(known, key)!r}・{getattr(rust, key)!r}')
    problems += [diff_text(f'名前だけで {key}', getattr(left, key), getattr(right, key)).replace('旧版', '普通の名前')
                 for key in ('stdout', 'stderr') if getattr(left, key) != getattr(right, key)]
    problems += [p.replace('旧版', '普通の名前') for p in tree_problems('名前だけでファイルの残り', left.tree, right.tree)]
    records = [{tool: [[record[key] for key in ('argv', 'cwd', 'fd0', 'fd1', 'fd2')] for record in items]
                for tool, items in side.records.items()} for side in (known, rust)]
    if records[0] != records[1]:
        problems.append(f'名前だけで道具の起動が変わった: {records[0]!r:.300}・{records[1]!r:.300}')
    return problems, rust.at_boundary, (old, known)


def line_offset(case, root):
    """ログの k 行目の先頭 + d バイトの位置(上限の無い旧版のログから。保護領域の名前と日時は長さが決まっている)。"""
    free = run_side(dataclasses.replace(case, fsize_line=None, fsize=None, ignore=(), stop=None), root, legacy=True)
    logs = [value[2] for value in free.tree.values() if isinstance(value[2], bytes) and value[2].startswith(LOG_LEAD)]
    if len(logs) != 1:
        raise AssertionError(f'上限の位置を決めるログが 1 つでない: {len(logs)}')
    lines = logs[0].split(b'\n')
    index, delta = case.fsize_line
    if isinstance(delta, tuple):   # ('state', n): 保護領域の名前の 6 文字の n 文字目
        delta = STATE_NAME.search(lines[index]).start(2) + delta[1]
    if index >= len(lines) or delta > len(lines[index]):
        raise AssertionError(f'ログに {index} 行目の {delta} バイト目が無い')
    return sum(len(line) + 1 for line in lines[:index]) + delta


# ---- 群 ----

P = '@R/p.md'
W = '@R/work'
VALID = ['--runner', 'codex', '--prompt-file', P, '--cwd', W]
OPTIONS = ('--runner', '--prompt-file', '--cwd', '--model', '--log-file', '--probe-timeout', '--run-timeout')


def layout(prompt=b'hello\n', files=None, dirs=(), links=None, fifos=(), modes=None, after=None):
    """既定の配置に足す。files は根からの相対パス → 中身、links は → リンク先。"""
    def setup(root):
        default_layout(root)
        if prompt is not None:
            (root / 'p.md').write_bytes(prompt)
        for name in dirs:
            (root / name).mkdir(parents=True, exist_ok=True)
        for name, data in (files or {}).items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        for name, target in (links or {}).items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            os.symlink(expand(target, root), path)
        for name in fifos:
            os.mkfifo(root / name)
        for name, mode in (modes or {}).items():
            os.chmod(root / name, mode)
        if after:
            after(root)
    return setup


def expect_cwd_resolved(side, root, legacy):
    """起動時の cwd の親が 0000: `--cwd` の実体は解け、起動時の cwd へ絶対のパスで入り直す所で止まる(前提の確かめ)。"""
    if side.returncode != 2 or 'の基点へ入れない: '.encode() not in side.stderr:
        return [f'基点へ入れずに終了値 2 で止まっていない: {side.returncode} {side.stderr[-200:]!r}']
    return []


def link_chain(folder, last, steps):
    """folder の下の、last へ着く steps 段の symlink(`n1` → last、`n2` → `n1` …)。"""
    return {f'{folder}/n{step}': f'n{step - 1}' if step > 1 else last for step in range(1, steps + 1)}


def fake_codex(root):
    """PATH の先頭の偽の codex(観測用の包みの写し。旧版が境界で起動したら、そこで止まる)。"""
    (root / 'fake').mkdir()
    shutil.copy(TOOLS.observer, root / 'fake/codex')


def expect_boundary(side, root, legacy):
    """完了条件 4(`--dry-run` でない起動): 境界まで進み、保護領域は `$HOME/.local/state/dev-workflow` の下の 1 つだけ。"""
    problems = []
    if not side.at_boundary:
        problems.append('境界に届いていない')
    states = [k for k in side.masked.tree if k.endswith('/implement-<state>')]
    if states != ['home/.local/state/dev-workflow/implement-<state>']:
        problems.append(f'境界の保護領域が決まった置き場の 1 つでない: {states!r}')
    want = 'NOTE: ログ: '.encode() + str(root / FIRST_LOG_AT_ROOT).encode() + b'\n'
    if side.stderr != want or side.stdout:
        problems.append(f'stdout か stderr が決まった形でない: {side.stderr[-300:]!r}')
    if not legacy and side.records:
        problems.append(f'Rust が道具か偽の codex を起動した: {sorted(side.records)}')
    return problems


def expect_condition_4(side, root, legacy):
    want = 'ERROR [usage] --cwd が必要です(実装経路では省略できない。書き込み範囲を呼び出し側が明示する)\n'.encode()
    problems = []
    if side.returncode != 2:
        problems.append(f'終了値が 2 でない: {side.returncode}')
    if side.stderr != want:
        problems.append(f'stderr がその 1 行だけでない: {side.stderr[:200]!r}')
    return problems


def expect_condition_5(side, root, legacy):
    want = 'ERROR [usage] --runner に値が必要です\n'.encode() + USAGE_TXT.read_bytes()
    problems = []
    if side.returncode != 2:
        problems.append(f'終了値が 2 でない: {side.returncode}')
    if side.stderr != want:
        problems.append('stderr が「--runner に値が必要です」の行と、旧版の 2〜98 行の使い方でない')
    return problems


def expect_condition_6(side, root, legacy):
    want = 'ERROR [aborted] シグナル TERM を受信したため中止した(外部ランナーのプロセスグループと直接の子プロセスに終了のシグナルを送った)\n'.encode()
    problems = []
    if side.returncode != 143:
        problems.append(f'終了値が 143 でない: {side.returncode}')
    if not side.stderr.endswith(want):
        problems.append(f'stderr の最後の行が中止の行でない: {side.stderr[-200:]!r}')
    if any('/implement-' in k for k in side.tree):
        problems.append('保護領域が残った')
    return problems


def expect_grep_notice(side, root, legacy):
    """`--help` を RLIMIT_FSIZE 1000 で起動した grep が SIGXFSZ で死に、ジョブの知らせの行がちょうど 1 つ出ること。
    環境の違いで grep が死ななくなったら、知らせの行を比べる前提が崩れたので失敗にする。"""
    text = side.stderr
    if legacy:
        try:
            text = normalize_old(text)
        except Mismatch as error:
            return [f'知らせの行を英語へ戻せない: {error}']
    _, pids = mask_pids(text)
    notices = [line for line in text.split(b"\n") if PID_NOTICE.match(line)]
    problems = []
    if len(notices) != 1 or b' File size limit exceeded' not in notices[0]:
        problems.append(f'ジョブの知らせの行(File size limit exceeded)がちょうど 1 つでない: {notices!r}')
    if len(pids) != 1:
        problems.append(f'伏せた pid が 1 つでない: {pids}')
    return problems


def expect_condition_7(side, root, legacy):
    problems = []
    if side.returncode != -signal.SIGTERM:
        problems.append(f'信号 TERM で終わっていない: {side.returncode}')
    if side.stdout or side.stderr:
        problems.append('stdout か stderr が空でない')
    return problems


def group_arguments():
    cases = []
    add = lambda label, args, **kw: cases.append(Case('引数', label, args, **kw))  # noqa: E731
    for option in OPTIONS:
        add(f'値なし{option}', [option])
        add(f'値なし{option}-後ろ', VALID + [option])
    for word in ('-h', '--help', '--command', '--writeflag', '--readonly-flag', 'foo', '', '--r4x1-stop', '-', '--',
                 '--r4x1-tool'):
        # 先頭の `--r4x1-stop` は検査専用入口の隠しの引数なので、先頭には置かない。`--r4x1-tool` は隠しの引数で
        # ないので、先頭でも旧版と同じく不明な引数になる。
        if word != '--r4x1-stop':
            add(f'不明な引数[{word}]', [word, 'x'])
        add(f'不明な引数[{word}]-後ろ', VALID + [word])
        add(f'不明な引数[{word}]-2番目', ['--dry-run', word, 'x'])
    add('空の--runner', ['--runner', '', '--prompt-file', P, '--cwd', W])
    add('空の--prompt-file', ['--runner', 'codex', '--prompt-file', '', '--cwd', W])
    add('空の--cwd', ['--runner', 'codex', '--prompt-file', P, '--cwd', ''])
    add('空の--model', VALID + ['--model', ''])
    add('空の--log-file', VALID + ['--log-file', ''])
    add('繰り返し', ['--runner', 'gemini', '--runner', 'codex', '--prompt-file', '@R/none', '--prompt-file', P, '--cwd', W])
    add('順の入れ替え', ['--cwd', W, '--prompt-file', P, '--runner', 'codex'])
    add('--dry-run', VALID + ['--dry-run'])
    add('--dry-run-先頭', ['--dry-run'] + VALID)
    add('完了条件3', VALID, env={'HOME': '@R/work/home', 'PATH': '@R/fake:@OBS:/usr/bin:/bin'},
        setup=layout(dirs=('work/home',), after=fake_codex))
    add('完了条件4-cwd省略', ['--runner', 'codex', '--prompt-file', P], expect=expect_condition_4)
    add('完了条件5-runnerだけ', ['--runner'], expect=expect_condition_5)
    add('引数なし', [])
    add('すべての引数', VALID + ['--model', 'gpt-5', '--log-file', 'log.md', '--probe-timeout', '9',
                                 '--run-timeout', '99', '--dry-run'])
    return cases


def group_runner_model():
    cases = []
    add = lambda label, args, **kw: cases.append(Case('runner と model', label, args, **kw))  # noqa: E731
    for runner in ('gemini', 'cursor-agent', 'claude', 'Codex', 'codex.', 'co_dex-1.2'):
        add(f'表に無い[{runner}]', ['--runner', runner, '--prompt-file', P, '--cwd', W])
    for runner in ('co dex', 'a/b', 'é', 'x;y', 'a*', '-'):
        add(f'使えない字[{runner}]', ['--runner', runner, '--prompt-file', P, '--cwd', W])
    for model in ('-m', '--x', 'a b', 'gpt 5', 'é', 'a;b', 'a*', 'a=b'):
        add(f'model[{model}]', VALID + ['--model', model])
    for model in ('gpt-5', 'a:b@c/d+e_f.g', 'x'):
        add(f'model通る[{model}]', VALID + ['--model', model])
    add('runnerとmodelの順', ['--model', '-x', '--runner', 'a b', '--prompt-file', P, '--cwd', W])
    return cases


SPACES = (b' ', b'\t', b'\n', b'\v', b'\f', b'\r')


def group_prompt():
    cases = []
    add = lambda label, args, **kw: cases.append(Case('プロンプトのファイル', label, args, **kw))  # noqa: E731
    with_prompt = lambda path: ['--runner', 'codex', '--prompt-file', path, '--cwd', W]  # noqa: E731
    add('不在', with_prompt('@R/none.md'))
    add('フォルダ', with_prompt('@R/work'))
    add('FIFO', with_prompt('@R/f.fifo'), setup=layout(fifos=('f.fifo',)))
    add('symlink', with_prompt('@R/l.md'), setup=layout(links={'l.md': '@R/p.md'}))
    add('先の無いsymlink', with_prompt('@R/l.md'), setup=layout(links={'l.md': '@R/none'}))
    for label, data in (('空', b''), ('改行だけ', b'\n'), ('空白6つ', b' \t\n\v\f\r'), ('NULだけ', b'\0'),
                        ('空白とNUL', b' \0\n\0\t'), ('NULの後にx', b'\0x'), ('0x80', b'\x80'), ('0xff', b'\xff\n'),
                        ('全角空白', '　'.encode()), ('x', b'x'), ('前後の空白', b'  x  \n'),
                        ('40000の後にx', b' ' * 40001 + b'x'), ('40000の後にNUL', b' ' * 40001 + b'\0'),
                        ('40000の後にNULとx', b' ' * 40001 + b'\0x'), ('NUL40000の後にx', b'\0' * 40001 + b'x'),
                        ('100000', b'a' * 100000), ('100001', b'a' * 100001)):
        add(f'中身[{label}]', with_prompt(P), setup=layout(prompt=data))
    for index, ch in enumerate(SPACES):
        for other in SPACES[index:]:
            add(f'空白の組[{ch!r}{other!r}]', with_prompt(P), setup=layout(prompt=ch + other))
    add('読めない', with_prompt(P), setup=layout(modes={'p.md': 0o000}))
    add('改行を含む名', with_prompt('@R/a\nb.md'), setup=layout(files={'a\nb.md': b'x\n'}))
    add('link/../p.md', with_prompt('@R/link/../p.md'),
        setup=layout(dirs=('d/sub',), links={'link': '@R/d/sub'}, files={'d/p.md': b'in-d\n'}))
    add('link/../p.md-空', with_prompt('@R/link/../p.md'),
        setup=layout(dirs=('d/sub',), links={'link': '@R/d/sub'}, files={'d/p.md': b' \n'}))
    for name in ('--help', '--version', '-r', '-v', '-', '--', '-e', '-f', '-q', '-c', '-s', '--colour=x', '-P'):
        for stdin_label, stdin in (('stdinなし', None), ('stdin空', b''), ('stdinに字', b'abc\n'),
                                   ('stdin空白', b'  \n')):
            files = {f'work/{name}': b'x\n'}
            add(f'-で始まる名[{name}]{stdin_label}', ['--runner', 'codex', '--prompt-file', name, '--cwd', '.'],
                setup=layout(files=files), stdin=stdin, needs=('grep',))
        add(f'-で始まる名[{name}]空白だけ', ['--runner', 'codex', '--prompt-file', name, '--cwd', '.'],
            setup=layout(files={f'work/{name}': b' \n'}), needs=('grep',))
    for name in ('-r', '-v'):
        add(f'POSIXLY_CORRECT[{name}]', ['--runner', 'codex', '--prompt-file', name, '--cwd', '.'],
            setup=layout(files={f'work/{name}': b'x\n', 'work/sub/t.txt': b'y\n'}), stdin=b'\n',
            env={'POSIXLY_CORRECT': '1'}, allowed_env=('POSIXLY_CORRECT',))
    add('-rで下にxが無い', ['--runner', 'codex', '--prompt-file', '-r', '--cwd', '.'],
        setup=layout(files={'work/-r': b' \n'}))
    add('grepがPATHに無い', ['--runner', 'codex', '--prompt-file', '-v', '--cwd', '.'],
        setup=layout(files={'work/-v': b'x\n'}), env={'PATH': '/nonexistent'}, stdin=b'x\n')
    return cases


def group_cwd():
    cases = []
    add = lambda label, args, **kw: cases.append(Case('--cwd', label, args, **kw))  # noqa: E731
    with_cwd = lambda value: ['--runner', 'codex', '--prompt-file', P, '--cwd', value]  # noqa: E731
    add('省略', ['--runner', 'codex', '--prompt-file', P])
    add('空', with_cwd(''))
    add('不在', with_cwd('@R/none'))
    add('ファイル', with_cwd('@R/p.md'))
    add('検索権限なし', with_cwd('@R/locked'), setup=layout(dirs=('locked',), modes={'locked': 0o600}))
    add('相対', with_cwd('sub'), setup=layout(dirs=('work/sub',)))
    add('相対の..', with_cwd('..'))
    add('link/..', with_cwd('link/..'), setup=layout(dirs=('d/sub',), links={'work/link': '@R/d/sub'}))
    add('末尾の/', with_cwd('@R/work/'))
    for name in ('-', '-P', '-L', '-e', '-@', '-x', '--', '-LP', '-Pe', '--help'):
        for env_label, env in (('HOME在り', {}), ('HOMEなし', {'HOME': None, 'XDG_STATE_HOME': '@R/state'}),
                               ('HOMEがファイル', {'HOME': '@R/p.md', 'XDG_STATE_HOME': '@R/state'}),
                               ('OLDPWD在り', {'OLDPWD': '@R/home'}), ('OLDPWDがファイル', {'OLDPWD': '@R/p.md'})):
            add(f'-で始まる値[{name}]{env_label}', ['--runner', 'codex', '--prompt-file', P, '--cwd', name],
                setup=layout(dirs=(f'work/{name}',)), env=env)
    add('CDPATH', with_cwd('sub'), setup=layout(dirs=('work/sub', 'cdp/sub')), env={'CDPATH': '@R/cdp'},
        allowed_env=('CDPATH',))
    add('CDPATHと-', ['--runner', 'codex', '--prompt-file', P, '--cwd', '-'], setup=layout(dirs=('work/-', 'cdp/-')),
        env={'CDPATH': '@R/cdp', 'OLDPWD': '@R/home'}, allowed_env=('CDPATH',))
    # `cd` は字面の絶対パスでは移れず、相対の値で移る。実体は、移った先の getcwd で決まる。
    for value in ('.', 'sub'):
        add(f'起動時のcwdの親が0000[{value}]', with_args(cwd=value), cwd='q/work', seal='q',
            setup=layout(dirs=('q/work/sub',)), expect=expect_cwd_resolved,
            mac_reason='起動時の cwd の親に検索の権限が無いと、Mac の getcwd は失敗する見込み(Apple の公開ソース)')
    # Linux の kernel の上限ちょうど。bash の上限(20 段)を超えるので、実体は移った先の getcwd で決まる。
    add('リンク40段', with_args(cwd='@R/n40'), setup=layout(links=link_chain('.', 'work', 40)),
        mac_reason='リンクが 40 段(Mac の kernel の上限は 32 段で、cd が失敗する)')
    return cases


def group_timeouts():
    cases = []
    add = lambda label, args, **kw: cases.append(Case('時間', label, args, **kw))  # noqa: E731
    for name in ('--probe-timeout', '--run-timeout'):
        for value in ('abc', '0', '00', '007', '1', '99999999999999999999', '9223372036854775807',
                      '9223372036854775808', '-1', '', ' 1', '1 ', '+1', '1.5', '٣'):
            add(f'{name}[{value}]', VALID + [name, value])
    add('両方0', VALID + ['--probe-timeout', '0', '--run-timeout', '0'])
    add('両方大きい', VALID + ['--probe-timeout', '99999999999999999999', '--run-timeout', '99999999999999999999'])
    add('両方大きい-ja', VALID + ['--probe-timeout', '99999999999999999999'], env={'LANG': 'ja_JP.UTF-8'},
        mac=False)
    return cases


VERSION_TEXT = None


def group_log_file():
    cases = []
    add = lambda label, args, **kw: cases.append(Case('--log-file の正規化', label, args, **kw))  # noqa: E731
    with_log = lambda value: VALID + ['--log-file', value]  # noqa: E731
    for value in ('.', '..', '/', '//', 'a//b.md', 'dir/', 'plain.md', './x.md', '../x.md', 'a/link/../x.md',
                  '@R/abs/x.md', '@R/work/./y.md', 'x\n', 'a\nb/c.md', '-', 'x/-', '*', 'é.md'):
        add(f'値[{value}]', with_log(value), setup=layout(dirs=('work/a/real',), links={'work/a/link': '@R/work/a/real'}))
    for value in ('--help', '--he', '--h', '--version', '--vers', '--v', '--help=x', '--version=', '-x', '-z', '-s',
                  '--', '--zero', '--zz', '--=x', '-zf', '-é', '--help=', '-'):
        add(f'-で始まる値[{value}]', with_log(value))
        add(f'-で始まる値[{value}]-ja', with_log(value), env={'LANG': 'ja_JP.UTF-8'}, mac=False)
    for label, setup in (('通常ファイル', layout(files={'work/plain.md': b'x'})),
                         ('フォルダ', layout(dirs=('work/plain.md',))),
                         ('symlink', layout(links={'work/plain.md': '@R/p.md'})),
                         ('先の無いsymlink', layout(links={'work/plain.md': '@R/none'})),
                         ('FIFO', layout(fifos=('work/plain.md',)))):
        add(f'既存[{label}]', with_log('plain.md'), setup=setup)
        add(f'既存[{label}]-正規化', with_log('./sub/../plain.md'), setup=setup)
    add('既存-絶対', with_log('@R/work/plain.md'), setup=layout(files={'work/plain.md': b'x'}))
    add('既存-..', with_log('../p.md'))
    add('既存-改行', with_log('a\nb'), setup=layout(files={'work/a\nb': b'x'}))
    add('既存--', with_log('-'), setup=layout(files={'work/-': b'x'}))
    for value, english in (('--version', True), ('--vers', True)):
        add(f'既存[{value}]-版の文', with_log(value), setup=version_layout('C'))
        add(f'既存[{value}]-版の文-ja', with_log(value), setup=version_layout('ja'),
            env={'LANG': 'ja_JP.UTF-8'}, mac=False)
        add(f'既存[{value}]-版の文-ascii', with_log(value), setup=version_layout('ascii'),
            env={'LANG': 'C', 'LC_MESSAGES': 'ja_JP.UTF-8'}, mac=False)
    return cases


def coreutils_version(tool, mode):
    env = {'PATH': '/usr/bin:/bin'}
    if mode == 'ja':
        env['LANG'] = 'ja_JP.UTF-8'
    elif mode == 'ascii':
        env.update(LANG='C', LC_MESSAGES='ja_JP.UTF-8')
    else:
        env['LC_ALL'] = 'C'
    return subprocess.run([tool, '--version'], capture_output=True, env=env).stdout.rstrip(b'\n')


def version_layout(mode):
    """`--log-file --version` の正規化したパスに、エントリを先に置く(版の文が見えるようにする)。"""
    def setup(root):
        default_layout(root)
        directory = coreutils_version('dirname', mode)
        name = coreutils_version('basename', mode)
        logdir = lex_norm(str(root / 'work').encode() + b'/' + directory)
        norm = logdir.rstrip(b'/') + b'/' + name
        path = Path(os.fsdecode(norm))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'x')
    return setup


def lex_norm(value):
    out = []
    for segment in value.lstrip(b'/').split(b'/') if value.startswith(b'/') else value.split(b'/'):
        if segment in (b'', b'.'):
            continue
        if segment == b'..':
            if out:
                out.pop()
            continue
        out.append(segment)
    return b'/' + b'/'.join(out) if out else b'/'


def group_candidates():
    cases = []
    add = lambda label, env, **kw: cases.append(Case('候補の解決の始め', label, VALID, env=env, **kw))  # noqa: E731
    add('XDGだけ', {'XDG_STATE_HOME': '@R/state', 'HOME': None})
    add('XDGとHOME', {'XDG_STATE_HOME': '@R/state'})
    add('XDG空', {'XDG_STATE_HOME': ''})
    add('XDG相対', {'XDG_STATE_HOME': 'rel'})
    add('XDGが/.local/state', {'XDG_STATE_HOME': '/.local/state'})
    add('XDGが/.cache', {'XDG_STATE_HOME': '/.cache', 'HOME': None})
    add('XDGがsymlink/..', {'XDG_STATE_HOME': '@R/link/..'}, setup=layout(dirs=('d/s',), links={'link': '@R/d/s'}))
    add('XDGが-x', {'XDG_STATE_HOME': '-x'})
    add('HOMEなし', {'HOME': None})
    add('HOME空', {'HOME': ''})
    add('HOMEが/', {'HOME': '/'})
    add('HOME相対', {'HOME': 'rel'})
    add('HOMEが-x', {'HOME': '-x'})
    add('HOMEとXDGなし', {'HOME': None, 'XDG_STATE_HOME': None})
    add('HOME空とXDG空', {'HOME': '', 'XDG_STATE_HOME': ''})
    add('HOMEが/とXDGが/.cache', {'HOME': '/', 'XDG_STATE_HOME': '/.cache'})
    for tmpdir in ('@R/tmp', '', 'rel', '-', '@R/none', '@R/p.md'):
        add(f'TMPDIR[{tmpdir}]', {'TMPDIR': tmpdir}, setup=layout(dirs=('tmp',)))
    add('候補なし-cwd解けない', {'HOME': None}, )
    cases.append(Case('候補の解決の始め', 'cwd解けない', ['--runner', 'codex', '--prompt-file', P, '--cwd', '-'],
                      setup=layout(dirs=('work/-',))))
    cases.append(Case('候補の解決の始め', 'cwd解けない-HOMEなし', ['--runner', 'codex', '--prompt-file', P, '--cwd', '-'],
                      setup=layout(dirs=('work/-',)), env={'HOME': None}))
    return cases


def group_signals():
    cases = []
    add = lambda label, args, **kw: cases.append(Case('中止の信号', label, args, **kw))  # noqa: E731
    add('完了条件6', VALID, env={'HOME': '@R/work/home', 'PATH': '@R/fake:@OBS:/usr/bin:/bin'}, stop=('mkdir', 'TERM'),
        setup=layout(dirs=('work/home',), after=fake_codex),
        expect=expect_condition_6)
    add('完了条件7', VALID, env={'HOME': '@R/work/home', 'PATH': '@R/fake:@OBS:/usr/bin:/bin'}, stop=('grep', 'TERM'),
        setup=layout(dirs=('work/home',), after=fake_codex),
        expect=expect_condition_7)
    for name in SIGNALS:
        add(f'grep[{name}]', VALID, stop=('grep', name))
        add(f'dirname[{name}]', VALID + ['--log-file', 'x.md'], stop=('dirname', name))
        add(f'basename[{name}]', VALID + ['--log-file', 'x.md'], stop=('basename', name))
        add(f'mkdir[{name}]', VALID, stop=('mkdir', name))
        add(f'dirname失敗[{name}]', VALID + ['--log-file', '-x'], stop=('dirname', name))
        add(f'grep起動[{name}]', ['--runner', 'codex', '--prompt-file', '-v', '--cwd', '.'],
            setup=layout(files={'work/-v': b'x\n'}), stdin=b'x\n', stop=('grep', name))
        add(f'grepとLC_ALL[{name}]', VALID, env={'LC_ALL': 'xx_YY.UTF-8'}, stop=('grep', name))
        for ignored in SIGNALS:
            add(f'mkdir[{name}]-無視{ignored}', VALID, stop=('mkdir', name), ignore=(SIGNALS[ignored],))
        for stream in ('devfull', 'closed'):
            add(f'mkdir[{name}]-stderr{stream}', VALID, stop=('mkdir', name), stderr=stream,
                mac=stream != 'devfull')
            add(f'mkdir[{name}]-stderr{stream}-PIPE無視', VALID, stop=('mkdir', name), stderr=stream,
                ignore=(signal.SIGPIPE,))
        add(f'dirname-eucJP[{name}]', VALID + ['--log-file', '-x'], stop=('dirname', name), eucjp=True,
            env={'LOCPATH': '@LOC', 'LANG': 'ja_JP.eucJP'}, mac=False)
    for ignored in SIGNALS:
        add(f'無視{ignored}-境界まで', VALID, ignore=(SIGNALS[ignored],))
        add(f'無視{ignored}-usage', ['--runner'], ignore=(SIGNALS[ignored],))
    add('全部無視-境界まで', VALID, ignore=tuple(SIGNALS.values()))
    add('CHLD止め-grep起動', ['--runner', 'codex', '--prompt-file', '-v', '--cwd', '.'],
        setup=layout(files={'work/-v': b'x\n'}), stdin=b'x\n', block=(signal.SIGCHLD, signal.SIGUSR1))
    add('CHLD無視-grep起動', ['--runner', 'codex', '--prompt-file', '-v', '--cwd', '.'],
        setup=layout(files={'work/-v': b'x\n'}), stdin=b'x\n', ignore=(signal.SIGCHLD,), needs=('grep',))
    add('CHLD無視-境界まで', VALID, ignore=(signal.SIGCHLD,))
    add('CHLD無視-dirname-eucJP', VALID + ['--log-file', '-x'], ignore=(signal.SIGCHLD,), eucjp=True,
        env={'LOCPATH': '@LOC', 'LANG': 'ja_JP.eucJP'}, mac=False, needs=('dirname',))
    add('CHLD無視-dirname-eucJP-通る', VALID + ['--log-file', 'a/b.md'], ignore=(signal.SIGCHLD,), eucjp=True,
        env={'LOCPATH': '@LOC', 'LANG': 'ja_JP.eucJP'}, mac=False, needs=('dirname', 'basename'))
    add('PIPE無視-grep起動', ['--runner', 'codex', '--prompt-file', '-v', '--cwd', '.'],
        setup=layout(files={'work/-v': b'x\n'}), stdin=b'x\n', ignore=(signal.SIGPIPE, signal.SIGQUIT))
    more_signals(add)
    return cases


def group_faults():
    cases = []
    add = lambda label, args, **kw: cases.append(Case('書き込みの故障', label, args, **kw))  # noqa: E731
    usage_args = ['--runner']
    fail_args = ['--runner', 'codex', '--prompt-file', P]
    int_args = VALID + ['--probe-timeout', '99999999999999999999']
    for label, args in (('usage', usage_args), ('fail_usage', fail_args), ('境界', VALID), ('[の文', int_args),
                        ('dirname', VALID + ['--log-file', '-x'])):
        for stream in ('stdout', 'stderr'):
            add(f'{label}-{stream}devfull', args, **{stream: 'devfull'}, mac=False)
            add(f'{label}-{stream}closed', args, **{stream: 'closed'})
            add(f'{label}-{stream}closed-PIPE無視', args, **{stream: 'closed'}, ignore=(signal.SIGPIPE,))
    usage_len = len(USAGE_TXT.read_bytes())
    for label, args, sizes in (('usage', usage_args, (0, 10, 37, 38, 39, 100, 4095, 4096, 4097, 4134, 8192,
                                                       usage_len, usage_len + 37, usage_len + 38, usage_len + 100)),
                               ('fail_usage', fail_args, (0, 5, 20, 1000)),
                               ('境界', VALID, (0, 10, 50, 1000)),
                               ('[の文', int_args, (0, 30, 60, 120, 150, 200, 1000)),
                               ('dirname', VALID + ['--log-file', '-x'], (0, 10, 31, 40, 80, 1000))):
        for size in sizes:
            add(f'{label}-FSIZE{size}', args, fsize=size, core0=True)
            add(f'{label}-FSIZE{size}-XFSZ無視', args, fsize=size, core0=True, ignore=(signal.SIGXFSZ,))
    for name in ('--help', '--version'):
        for size in (0, 100, 1000):
            add(f'grep{name}-stdoutFSIZE{size}', ['--runner', 'codex', '--prompt-file', name, '--cwd', '.'],
                setup=layout(files={f'work/{name}': b'x\n'}), fsize=size, core0=True, stderr='devnull')
            add(f'grep{name}-stdoutFSIZE{size}-XFSZ無視', ['--runner', 'codex', '--prompt-file', name, '--cwd', '.'],
                setup=layout(files={f'work/{name}': b'x\n'}), fsize=size, core0=True, ignore=(signal.SIGXFSZ,),
                stderr='devnull')
        for language, env in (('C', None), ('ja', {'LANG': 'ja_JP.UTF-8'})):
            for ignored in ((), (signal.SIGXFSZ,)):
                # 知らせの行が出るのは `--help`(1000 バイトを超える)で SIGXFSZ が既定の 2 件だけ。`--version` は
                # 1000 バイトに届かない。SIGXFSZ を無視すると、`grep -q` は書き込みに失敗しても終了値 0 で終わり、旧版は先へ
                # 進む(どちらも死なない形の確かめ)。
                # 死ぬ 2 件は RLIMIT_CORE を 1 にして、`(core dumped)` の有無を環境(core_pipe_limit など)に左右させない。
                # SIGXFSZ を無視する形は 868 行の cd の失敗の文まで進む。その行の先頭のスクリプトのパスの長さは旧版と Rust で
                # 違う(決定済みの差)ので、stderr は上限の外のパイプで受け、1000 バイトに届く行が根のパスの長さで分かれない
                # ようにする(stdout とログの上限は残る。stderr の上限は `境界-FSIZE…` などで確かめる)。
                dies = name == '--help' and not ignored
                add(f'grep{name}-知らせ-{language}{"-XFSZ無視" if ignored else ""}',
                    ['--runner', 'codex', '--prompt-file', name, '--cwd', '.'],
                    setup=layout(files={f'work/{name}': b'x\n'}), fsize=1000, core0=not dies, core1=dies,
                    ignore=ignored, env=env, needs=('grep',), stderr='pipe' if ignored else 'file',
                    expect=expect_grep_notice if dies else None)
        add(f'grep{name}-stdoutclosed', ['--runner', 'codex', '--prompt-file', name, '--cwd', '.'],
            setup=layout(files={f'work/{name}': b'x\n'}), stdout='closed')
        add(f'grep{name}-stdoutclosed-PIPE無視', ['--runner', 'codex', '--prompt-file', name, '--cwd', '.'],
            setup=layout(files={f'work/{name}': b'x\n'}), stdout='closed', ignore=(signal.SIGPIPE,))
        add(f'grep{name}-stdoutdevfull', ['--runner', 'codex', '--prompt-file', name, '--cwd', '.'],
            setup=layout(files={f'work/{name}': b'x\n'}), stdout='devfull', mac=False)
        add(f'grep{name}-stdoutFSIZE-ja', ['--runner', 'codex', '--prompt-file', name, '--cwd', '.'],
            setup=layout(files={f'work/{name}': b'x\n'}), fsize=100, core0=True, stderr='devnull',
            env={'LANG': 'ja_JP.UTF-8'}, mac=False)
    more_faults(add)
    return cases


def group_startup():
    cases = []
    add = lambda label, args, **kw: cases.append(Case('bash の起動', label, args, **kw))  # noqa: E731
    for label, pwd in (('同じ実体のsymlink', '@R/wlink'), ('/./を含む', '@R/./work'), ('違うフォルダ', '@R/home'),
                       ('相対', 'work'), ('末尾の/', '@R/work/'), ('//', '/@R/work')):
        add(f'PWD[{label}]', VALID, env={'PWD': pwd}, setup=layout(links={'wlink': '@R/work'}))
        add(f'PWD[{label}]-grep起動', ['--runner', 'codex', '--prompt-file', '-v', '--cwd', '.'], env={'PWD': pwd},
            setup=layout(links={'wlink': '@R/work'}, files={'work/-v': b'x\n'}), stdin=b'x\n')
    add('PWDなし-grep起動', ['--runner', 'codex', '--prompt-file', '-v', '--cwd', '.'],
        setup=layout(files={'work/-v': b'x\n'}), stdin=b'x\n')
    for label, old in (('フォルダ', '@R/home'), ('フォルダでない', '@R/p.md'), ('相対', 'home'), ('空', '')):
        add(f'OLDPWD[{label}]-grep起動', ['--runner', 'codex', '--prompt-file', '-v', '--cwd', '.'],
            env={'OLDPWD': old}, setup=layout(files={'work/-v': b'x\n'}), stdin=b'x\n')
        add(f'OLDPWD[{label}]-cwdが-', ['--runner', 'codex', '--prompt-file', P, '--cwd', '-'],
            env={'OLDPWD': old}, setup=layout(dirs=('work/-',)))
    for label, extra in (('PWDなし', {}), ('PWD在り', {'PWD': '@R/gone'})):
        add(f'cwdが消えた[{label}]', ['--runner', 'codex', '--prompt-file', P, '--cwd', W], cwd='GONE', env=extra)
        add(f'cwdが消えた[{label}]-相対', ['--runner', 'codex', '--prompt-file', 'p.md', '--cwd', W], cwd='GONE',
            env=extra)
        add(f'cwdが消えた[{label}]-usage', ['--runner'], cwd='GONE', env=extra)
        add(f'cwdが消えた[{label}]-LC_ALL', ['--runner', 'codex', '--prompt-file', P, '--cwd', W], cwd='GONE',
            env=dict(extra, LC_ALL='xx_YY'))
        add(f'cwdが消えた[{label}]-ja', ['--runner', 'codex', '--prompt-file', P, '--cwd', W], cwd='GONE',
            env=dict(extra, LANG='ja_JP.UTF-8'), mac=False)
    for level in ('0', '1', '998', '999', '1000', '-5', 'x', '  7  ', '99999999999'):
        add(f'SHLVL[{level}]', ['--runner'], env={'SHLVL': level})
        add(f'SHLVL[{level}]-grep起動', ['--runner', 'codex', '--prompt-file', '-v', '--cwd', '.'],
            env={'SHLVL': level}, setup=layout(files={'work/-v': b'x\n'}), stdin=b'x\n')
    for label, level in (('7LF', '7\n'), ('999LF', '999\n'), ('7CR', '7\r'), ('7TAB', '7\t'), ('LF7', '\n7')):
        add(f'SHLVL[{label}]', ['--runner'], env={'SHLVL': level})
        add(f'SHLVL[{label}]-grep起動', ['--runner', 'codex', '--prompt-file', '-v', '--cwd', '.'],
            env={'SHLVL': level}, setup=layout(files={'work/-v': b'x\n'}), stdin=b'x\n', needs=('grep',))
    for value in ('x', '99', '-1', '0', '1', '2'):
        add(f'BASH_XTRACEFD[{value}]', ['--runner'], env={'BASH_XTRACEFD': value})
    # 罠を置く前の警告の書き込みで SIGPIPE を受けると、bash はそこで死ぬ。進んでしまうと、ログのファイルが残る。
    add('BASH_XTRACEFD[99]-正常-stderrclosed', D, env={'BASH_XTRACEFD': '99'}, stderr='closed')
    for value in ('30', '53', '4.0', 'x', '5.2', '51'):
        add(f'BASH_COMPAT[{value}]', ['--runner'], env={'BASH_COMPAT': value}, allowed_env=('BASH_COMPAT',))
    for name, value in (('LC_ALL', 'xx_YY.UTF-8'), ('LC_ALL', 'C'), ('LANG', 'xx_YY.UTF-8'),
                        ('LC_CTYPE', 'xx_YY'), ('LC_MESSAGES', 'xx_YY'), ('LC_ALL', 'ja_JP'),
                        ('LC_ALL', 'a/b'), ('LC_ALL', '../x')):
        add(f'入っていない{name}[{value}]-usage', ['--runner'], env={name: value})
        add(f'入っていない{name}[{value}]-grep', VALID, env={name: value})
        add(f'入っていない{name}[{value}]-空白だけ', VALID, env={name: value}, setup=layout(prompt=b' \n'))
    add('POSIXLY_CORRECT', VALID, env={'POSIXLY_CORRECT': 'y'}, allowed_env=('POSIXLY_CORRECT',))
    add('POSIXLY_CORRECT-PWD', ['--runner', 'codex', '--prompt-file', '-v', '--cwd', '.'],
        env={'POSIXLY_CORRECT': 'y', 'PWD': '@R/./work'}, setup=layout(files={'work/-v': b'x\n'}), stdin=b'x\n',
        allowed_env=('POSIXLY_CORRECT',))
    add('同じ名前の二重', ['--runner', 'codex', '--prompt-file', '-v', '--cwd', '.'],
        raw_env=[b'PATH=@OBS:/usr/bin:/bin', b'HOME=@R/home', b'A=1', b'A=2', b'=x', b'noeq', b'a-b=3',
                 b'HOME=@R/work'], setup=layout(files={'work/-v': b'x\n'}), stdin=b'x\n')
    add('旧スクリプトの変数', ['--runner', 'codex', '--prompt-file', '-v', '--cwd', '.', '--model', 'm'],
        raw_env=[b'PATH=@OBS:/usr/bin:/bin', b'HOME=@R/home'] + [
            b(name) + b'=v-' + b(name) for name in SCRIPT_NAMES],
        setup=layout(files={'work/-v': b'x\n'}), stdin=b'x\n')
    add('旧スクリプトの変数-eucJP', VALID + ['--log-file', '-x'],
        raw_env=[b'PATH=@OBS:/usr/bin:/bin', b'HOME=@R/home', b'LOCPATH=@LOC', b'LANG=ja_JP.eucJP'] + [
            b(name) + b'=v-' + b(name) for name in SCRIPT_NAMES], eucjp=True, mac=False)
    add('bashの特別な変数', ['--runner', 'codex', '--prompt-file', '-v', '--cwd', '.'],
        raw_env=[b'PATH=@OBS:/usr/bin:/bin', b'HOME=@R/home'] + [
            b(name) + b'=v-' + b(name) for name in BASH_SPECIAL], setup=layout(files={'work/-v': b'x\n'}),
        stdin=b'x\n')
    return cases


# 旧版の 1〜391 行で代入する変数(352・390・391 行の時点で子へ渡す値を確かめる)。
SCRIPT_NAMES = ('RUNNER', 'MODEL', 'PROMPT_FILE', 'CWD', 'LOG_FILE', 'PROBE_TIMEOUT', 'RUN_TIMEOUT', 'HELP_TIMEOUT',
                'KILL_GRACE', 'MAX_PROMPT_BYTES', 'DRY_RUN', 'CMD', 'WRITE_TOKENS', 'PROBE_TOKENS', 'STATE_DIR',
                'CHILD_PID', 'RAW_OUT', 'PROBE_OUT', 'PROBE_ERR', 'MODEL_INFO_LOGGED', 'LOG_FD_OPEN',
                'LOG_SWAP_NOTED', 'LOG_EF_OK', 'LOG_SWAP_PY', 'DISP', 'PR_VAL', 'PR_SRC', 'PHYS_PWD', 'LOG_DIR',
                'LOG_NAME', 'LOG_NORM')
# bash が子へ渡す値を決め直す名前・渡さない名前(比較の入力に使ってよいもの)。
BASH_SPECIAL = ('IFS', 'OPTIND', 'OPTERR', 'LINENO', 'BASH', 'BASH_VERSION', 'PPID', 'BASHPID', 'RANDOM', 'SRANDOM',
                'BASH_SUBSHELL', 'BASH_COMMAND', 'BASH_REMATCH', 'BASH_VERSINFO', 'HISTCMD', 'COMP_WORDBREAKS',
                'PS1', 'PS2', 'PS4', 'UID', 'EUID', 'GROUPS', 'SECONDS', 'TERM', 'TZ', '_')


def group_locale():
    cases = []
    add = lambda label, args, **kw: cases.append(Case('地域設定', label, args, mac=False, **kw))  # noqa: E731
    settings = (
        ('C', {'LC_ALL': 'C'}), ('C.UTF-8', {'LC_ALL': 'C.UTF-8'}), ('ja_JP.UTF-8', {'LC_ALL': 'ja_JP.UTF-8'}),
        ('LANG=ja+MESSAGES=C', {'LANG': 'ja_JP.UTF-8', 'LC_MESSAGES': 'C'}),
        ('LANG=C+MESSAGES=ja', {'LANG': 'C', 'LC_MESSAGES': 'ja_JP.UTF-8'}),
        ('LANGUAGE=fr:ja', {'LANG': 'ja_JP.UTF-8', 'LANGUAGE': 'fr:ja'}),
        ('LANGUAGE=xx:ja', {'LANG': 'ja_JP.UTF-8', 'LANGUAGE': 'xx:ja'}),
        ('LANGUAGE=C:ja', {'LANG': 'ja_JP.UTF-8', 'LANGUAGE': 'C:ja'}),
        ('LANGUAGE=ja+C.UTF-8', {'LC_ALL': 'C.UTF-8', 'LANGUAGE': 'ja'}),
        ('入っていないLC_ALL+LANGUAGE=ja', {'LC_ALL': 'xx_YY.UTF-8', 'LANGUAGE': 'ja'}),
        ('LANG=ja_JP.utf8', {'LANG': 'ja_JP.utf8'}), ('LANG=ja', {'LANG': 'ja'}), ('LANG=japanese', {'LANG': 'japanese'}),
        ('LOCPATH-ja', {'LOCPATH': '@LOC', 'LANG': 'ja_JP.UTF-8'}),
        ('LOCPATH-C', {'LOCPATH': '@LOC', 'LANG': 'C.UTF-8'}),
        ('LC_CTYPE=C+ja', {'LANG': 'ja_JP.UTF-8', 'LC_CTYPE': 'C'}),
        ('LC_CTYPE=ja+C', {'LANG': 'C', 'LC_CTYPE': 'ja_JP.UTF-8', 'LC_MESSAGES': 'ja_JP.UTF-8'}),
        ('LANGUAGE=en:ja', {'LANG': 'ja_JP.UTF-8', 'LANGUAGE': 'en:ja'}),
        ('LANGUAGE=ja_JP', {'LANG': 'ja_JP.UTF-8', 'LANGUAGE': 'ja_JP'}),
    )
    for label, env in settings:
        for value in ('-x', '-z', '--help=x', '--zz', '-s', '--=x', '-é'):
            add(f'{label}[{value}]', VALID + ['--log-file', value], env=env)
        add(f'{label}[既存]', VALID + ['--log-file', 'plain.md'], env=env, setup=layout(files={'work/plain.md': b'x'}))
    for value in ('-x', '-z', '--help=x', '--zz', '--help', '--version', 'a/b.md', '-'):
        add(f'eucJP[{value}]', VALID + ['--log-file', value], env={'LOCPATH': '@LOC', 'LANG': 'ja_JP.eucJP'},
            eucjp=True)
        add(f'eucJP-LC_ALL[{value}]', VALID + ['--log-file', value],
            env={'LOCPATH': '@LOC', 'LC_ALL': 'ja_JP.eucJP'}, eucjp=True)
    add('eucJP[既存]', VALID + ['--log-file', 'plain.md'], env={'LOCPATH': '@LOC', 'LANG': 'ja_JP.eucJP'}, eucjp=True,
        setup=layout(files={'work/plain.md': b'x'}))
    add('eucJP-bashの行', VALID + ['--probe-timeout', '99999999999999999999'],
        env={'LOCPATH': '@LOC', 'LANG': 'ja_JP.eucJP'})
    add('eucJP-cwdが消えた', ['--runner', 'codex', '--prompt-file', P, '--cwd', W], cwd='GONE',
        env={'LOCPATH': '@LOC', 'LANG': 'ja_JP.eucJP'})
    more_locales(add)
    folder_locales(add)
    pair_locales(add)
    listed = codeset_cases()
    stopped = {label: 'データ' if kind == 'データ' else 'GBK' for kind in STOPPED_COUNTS for label in listed[kind]}
    return [dataclasses.replace(case, fixed=stopped.get(case.label)) for case in cases]


def group_unexpected():
    cases = []
    add = lambda label, args, **kw: cases.append(Case('想定外の失敗', label, args, **kw))  # noqa: E731
    add('387のpwd', ['--runner', 'codex', '--prompt-file', P, '--cwd', W], cwd='GONE')
    for value in ('-x', '-z', '--', '--help=x', '-zz9'):
        add(f'390のdirname[{value}]', VALID + ['--log-file', value])
    add('390のdirname-stderr閉', VALID + ['--log-file', '-x'], stderr='closed')
    add('390のdirname-stderr閉-PIPE無視', VALID + ['--log-file', '-x'], stderr='closed', ignore=(signal.SIGPIPE,))
    return cases


# ---- R4X-2 の群(715 行から dry-run まで) ----

D = VALID + ['--dry-run']
FAKE = {'PATH': '@R/fake:/usr/bin:/bin'}
LONG = b'a' * 100001   # 長さの上限を超えるプロンプト(ログを開いた後の `die`)
REVIEWS = 'work/.claude/reviews'
MODES = (0o333, 0o444, 0o555, 0o000, 0o755)


def with_args(prompt=P, cwd=W, *more):
    return ['--runner', 'codex', '--prompt-file', prompt, '--cwd', cwd, '--dry-run', *more]


def group_state_dir():
    cases = []
    add = lambda label, env=None, args=D, **kw: cases.append(Case('保護領域', label, args, env=env, **kw))  # noqa: E731
    xdg = {'XDG_STATE_HOME': '@R/state'}
    add('XDGが先', xdg)
    add('XDGが先-境界', xdg, args=VALID)
    add('XDGがファイル', xdg, setup=layout(files={'state': b'x'}))
    add('XDGとlocalがファイル', xdg, setup=layout(files={'state': b'x', 'home/.local': b'x'}))
    add('全部がファイル', xdg, setup=layout(files={'state': b'x', 'home/.local': b'x', 'home/.cache': b'x'}))
    add('全部がファイル-境界', xdg, args=VALID,
        setup=layout(files={'state': b'x', 'home/.local': b'x', 'home/.cache': b'x'}))
    add('XDGが書けない', xdg, setup=layout(dirs=('state',), modes={'state': 0o555}))
    add('HOMEが書けない', None, setup=layout(modes={'home': 0o555}))
    add('XDGがTMPDIRの下', {'TMPDIR': '@R/tmp', 'XDG_STATE_HOME': '@R/tmp/s'}, setup=layout(dirs=('tmp',)))
    add('候補がTMPDIRそのもの', {'TMPDIR': '@R/s/dev-workflow', 'XDG_STATE_HOME': '@R/s'},
        setup=layout(dirs=('s/dev-workflow',)))
    add('TMPDIRの字面だけ同じ頭', {'TMPDIR': '@R/s/dev', 'XDG_STATE_HOME': '@R/s'}, setup=layout(dirs=('s/dev',)))
    add('TMPDIRがsymlink', {'TMPDIR': '@R/t', 'XDG_STATE_HOME': '@R/real/s'},
        setup=layout(dirs=('real',), links={'t': '@R/real'}))
    add('XDGが--cwdの下', {'XDG_STATE_HOME': '@R/work/s'})
    add('HOMEが--cwdの下', {'HOME': '@R/work/h'}, setup=layout(dirs=('work/h',)))
    add('候補が--cwdそのもの', {'XDG_STATE_HOME': '@R/s'}, args=with_args(cwd='@R/s/dev-workflow'),
        setup=layout(dirs=('s/dev-workflow',)))
    add('--cwdが/', None, args=with_args(cwd='/'))
    add('symlinkの先が--cwdの下', {'XDG_STATE_HOME': '@R/s'}, setup=layout(dirs=('work/in',), links={'s': '@R/work/in'}))
    add('dev-workflowが--cwdの下を指す', {'XDG_STATE_HOME': '@R/s'},
        setup=layout(dirs=('s', 'work/in'), links={'s/dev-workflow': '@R/work/in'}))
    add('dev-workflowが先の無いsymlink', {'XDG_STATE_HOME': '@R/s'},
        setup=layout(dirs=('s',), links={'s/dev-workflow': '@R/none'}))
    add('symlinkの先が外', {'XDG_STATE_HOME': '@R/s'}, setup=layout(dirs=('o',), links={'s': '@R/o'}))
    add('/tmpの下', {'XDG_STATE_HOME': '@TMP/s'}, outside=True)
    add('/tmpの下だけ', {'XDG_STATE_HOME': '@TMP/s', 'HOME': None}, outside=True)
    add('symlinkの先が/tmpの下', {'XDG_STATE_HOME': '@R/s'}, setup=layout(links={'s': '@TMP'}), outside=True)
    add('-で始まる', {'XDG_STATE_HOME': '-x', 'HOME': '-y'})
    add('-で始まる-ある', {'XDG_STATE_HOME': '-x'}, setup=layout(dirs=('work/-x/dev-workflow',)))
    for mode in (0o755, 0o500, 0o000, 0o777, 0o2755, 0o4755, 0o1777):
        add(f'既にある候補の mode[{mode:o}]', xdg,
            setup=layout(dirs=('state/dev-workflow',), modes={'state/dev-workflow': mode}))
    for mask in (0o022, 0o077, 0o000, 0o333, 0o777, 0o277, 0o177, 0o700):
        add(f'umask[{mask:o}]', None, umask=mask)
        add(f'umask[{mask:o}]-XDG', {'XDG_STATE_HOME': '@R/a/b/c'}, umask=mask)
        add(f'umask[{mask:o}]-置き場あり', None, umask=mask, setup=layout(dirs=(REVIEWS,)))
    add('setgidの親', None, setup=layout(modes={'home': 0o2755}))
    add('setgidの親-umask077', {'XDG_STATE_HOME': '@R/g/a'}, setup=layout(dirs=('g',), modes={'g': 0o2770}), umask=0o077)
    add('stickyの親', None, setup=layout(modes={'home': 0o1777}))
    add('検索できない途中', {'XDG_STATE_HOME': '@R/a/b'}, setup=layout(dirs=('a/b',), modes={'a': 0o600}))
    other = with_args(cwd='@R/other')
    add('相対のXDG', {'XDG_STATE_HOME': 'rel'}, args=other, setup=layout(dirs=('other',)))
    add('相対のXDG-境界', {'XDG_STATE_HOME': 'rel'}, args=other[:-1], setup=layout(dirs=('other',)))
    add('相対のXDG-..', {'XDG_STATE_HOME': '../up/./x/..'}, args=other, setup=layout(dirs=('other', 'up')))
    add('相対のXDG-長いプロンプト', {'XDG_STATE_HOME': 'rel'}, args=other, setup=layout(dirs=('other',), prompt=LONG))
    add('相対のHOME', {'HOME': 'h'}, args=other, setup=layout(dirs=('other', 'work/h')))
    add('空白と改行を含むパス', {'XDG_STATE_HOME': '@R/a b\nc'})
    add('空白と改行を含むHOME', {'HOME': '@R/h h\n'}, setup=layout(dirs=('h h\n',)))
    add('重なった/と末尾の/', {'XDG_STATE_HOME': '@R//a///b//'})
    add('.と..を含む', {'XDG_STATE_HOME': '@R/a/./b/../c'})
    add('無い階層の後の..', {'XDG_STATE_HOME': '@R/none/../d'})
    add('ファイルの後の..', {'XDG_STATE_HOME': '@R/p.md/../d'})
    add('symlinkの後の..', {'XDG_STATE_HOME': '@R/l/../d'}, setup=layout(dirs=('q/r',), links={'l': '@R/q/r'}))
    # --cwd の `..` は字面で解く(除くのは work の下で、symlink の先の親の q ではない)。
    for label, place in (('字面の親の下', '@R/work/s'), ('実体の親の下', '@R/q/s')):
        add(f'--cwdがsymlinkの後の..-{label}', {'XDG_STATE_HOME': place}, args=with_args(cwd='l/..'),
            setup=layout(dirs=('q/r',), links={'work/l': '@R/q/r'}))
    return cases


def group_default_log():
    cases = []
    add = lambda label, args=D, **kw: cases.append(Case('既定名のログ', label, args, **kw))  # noqa: E731
    out = ('out',)
    for label, kw in (('どちらも無い', {}), ('.claudeだけ', {'dirs': ('work/.claude',)}), ('両方ある', {'dirs': (REVIEWS,)}),
                      ('.claudeがファイル', {'files': {'work/.claude': b'x'}}),
                      ('reviewsがファイル', {'files': {REVIEWS: b'x'}}),
                      ('.claudeがsymlink', {'dirs': out, 'links': {'work/.claude': '@R/out'}}),
                      ('reviewsがsymlink', {'dirs': out, 'links': {REVIEWS: '@R/out'}}),
                      ('.claudeが先の無いsymlink', {'links': {'work/.claude': '@R/none'}}),
                      ('reviewsが先の無いsymlink', {'links': {REVIEWS: '@R/none'}}),
                      ('.claudeがFIFO', {'fifos': ('work/.claude',)}),
                      ('reviewsが中のsymlink', {'dirs': ('work/.claude/r',), 'links': {REVIEWS: 'r'}})):
        add(label, setup=layout(**kw))
        add(f'{label}-境界', VALID, setup=layout(**kw))
    for mode in MODES:
        add(f'reviewsの権限[{mode:o}]', setup=layout(dirs=(REVIEWS,), modes={REVIEWS: mode}))
        add(f'.claudeの権限[{mode:o}]', setup=layout(dirs=(REVIEWS,), modes={'work/.claude': mode}))
        add(f'.claudeの権限[{mode:o}]-reviewsなし', setup=layout(dirs=('work/.claude',), modes={'work/.claude': mode}))
    # 起動時の cwd の権限は、別のフォルダを --cwd にして見る(--cwd の実体が解けないと、その前に止まるため)。
    for mode in (0o333, 0o555, 0o111):
        add(f'起動時のcwdの権限[{mode:o}]', with_args(cwd='@R/other'), setup=layout(dirs=('other',), modes={'work': mode}))
        add(f'起動時のcwdの権限[{mode:o}]-置き場あり', with_args(cwd='@R/other'),
            setup=layout(dirs=('other', REVIEWS), modes={'work': mode}))
    one = f'{REVIEWS}/implementer-codex-iter1.md'
    two = f'{REVIEWS}/implementer-codex-iter2.md'
    for label, kw in (('通常ファイル', {'files': {one: b'keep\n'}}), ('FIFO', {'dirs': (REVIEWS,), 'fifos': (one,)}),
                      ('先の無いsymlink', {'links': {one: '@R/none'}}), ('/dev/nullのsymlink', {'links': {one: '/dev/null'}}),
                      ('外のファイルのsymlink', {'links': {one: '@R/p.md'}}), ('フォルダ', {'dirs': (one,)}),
                      ('2番まで', {'files': {one: b'a', two: b'b'}}), ('2番だけ', {'files': {two: b'b'}}),
                      ('11番まで', {'files': {f'{REVIEWS}/implementer-codex-iter{n}.md': b'x' for n in range(1, 12)}})):
        add(f'番号[{label}]', setup=layout(**kw))
    add('番号[書けない置き場]', setup=layout(files={one: b'a'}, modes={REVIEWS: 0o555}))
    add('cwdがsymlinkの中', env={'PWD': '@R/wlink'}, setup=layout(links={'wlink': '@R/work'}))
    add('cwdがsymlinkの中-相対のプロンプト', ['--runner', 'codex', '--prompt-file', '../p.md', '--cwd', '.', '--dry-run'],
        env={'PWD': '@R/d/wlink'}, setup=layout(dirs=('d',), links={'d/wlink': '@R/work'}, files={'d/p.md': b'd\n'}))
    add('PWDに/./', env={'PWD': '@R/./work'})
    add('cwdが/', cwd='/')
    add('cwdが/-相対のXDG', with_args(cwd='@R/other'), cwd='/', env={'XDG_STATE_HOME': 'proc/none'}, setup=layout(dirs=('other',)))
    for mask in (0o077, 0o000, 0o333, 0o777, 0o222, 0o444, 0o111):
        add(f'umask[{mask:o}]-置き場なし', umask=mask)
        add(f'umask[{mask:o}]-両方ある', umask=mask, setup=layout(dirs=(REVIEWS,)))
    rel = {'XDG_STATE_HOME': 'rel'}
    other = with_args(cwd='@R/other')
    add('相対のXDG×reviewsがsymlink', other, env=rel, setup=layout(dirs=('other', 'out'), links={REVIEWS: '@R/out'}))
    add('相対のXDG×reviewsがsymlink-保護領域の途中がファイル', other, env=rel, gnu_rm=True,
        setup=layout(dirs=('other', 'out'), links={REVIEWS: '@R/out'}, files={'work/.claude/rel': b'x'}))
    add('相対のXDG×.claudeがファイル', other, env=rel, setup=layout(dirs=('other',), files={'work/.claude': b'x'}))
    add('相対のXDG×reviewsがファイル', other, env=rel, setup=layout(dirs=('other',), files={REVIEWS: b'x'}))
    add('相対のXDG×同じ名前が置き場の中', other, env=rel,
        setup=layout(dirs=('other', 'work/.claude/rel/dev-workflow/keep'), files={REVIEWS: b'x'}))
    for mode in MODES:
        add(f'相対のXDG×reviewsの権限[{mode:o}]', other, env=rel,
            setup=layout(dirs=('other', REVIEWS), modes={REVIEWS: mode}))
    return cases


def group_named_log():
    cases = []
    add = lambda label, value, args=D, **kw: cases.append(  # noqa: E731
        Case('--log-file の置き場', label, args + ['--log-file', value], **kw))
    target = with_args(cwd='@R/target')
    add('起動時のcwdの中', 'logs/a/b.md')
    add('起動時のcwdの中-境界', 'logs/a/b.md', VALID)
    add('起動時のcwdの中-絶対', '@R/work/logs/x.md')
    add('起動時のcwdそのもの', 'x.md')
    add('--cwdの中', '@R/target/l/m/x.md', target, setup=layout(dirs=('target',)))
    add('--cwdの中-境界', '@R/target/l/m/x.md', target[:-1], setup=layout(dirs=('target',)))
    add('--cwdそのもの', '@R/target/x.md', target, setup=layout(dirs=('target',)))
    add('--cwdがcwdの下', 'sub/l/x.md', with_args(cwd='sub'), setup=layout(dirs=('work/sub',)))
    add('--cwdがcwdの上', 'l/x.md', with_args(cwd='..'))
    add('--cwdがcwdの上-cwdの外', '../l/x.md', with_args(cwd='..'))
    add('--cwdがsymlink', '@R/tl/l/x.md', with_args(cwd='@R/tl'), setup=layout(dirs=('target',), links={'tl': '@R/target'}))
    add('--cwdがsymlink-実体', '@R/target/l/x.md', with_args(cwd='@R/tl'),
        setup=layout(dirs=('target',), links={'tl': '@R/target'}))
    add('--cwdが/', '@R/out/l/x.md', with_args(cwd='/'), setup=layout(dirs=('out',)))
    add('--cwdが/-途中がsymlink', '@R/ol/x.md', with_args(cwd='/'), setup=layout(dirs=('out',), links={'ol': '@R/out'}))
    add('外', '@R/out/l/x.md')
    add('外-境界', '@R/out/l/x.md', VALID)
    add('外-あるフォルダ', '@R/out/x.md', setup=layout(dirs=('out',)))
    add('外-途中がsymlink', '@R/ol/x.md', setup=layout(dirs=('out',), links={'ol': '@R/out'}))
    add('外-途中がsymlink-無い階層', '@R/ol/a/b/x.md', setup=layout(dirs=('out',), links={'ol': '@R/out'}))
    add('外-途中がファイル', '@R/p.md/x.md')
    add('外-先の無いsymlink', '@R/ol/x.md', setup=layout(links={'ol': '@R/none'}))
    add('外-書けない親', '@R/out/l/x.md', setup=layout(dirs=('out',), modes={'out': 0o555}))
    add('外-書けない', '@R/out/x.md', setup=layout(dirs=('out',), modes={'out': 0o555}))
    add('外-入れない', '@R/out/x.md', setup=layout(dirs=('out',), modes={'out': 0o600}))
    add('外-読めない', '@R/out/x.md', setup=layout(dirs=('out',), modes={'out': 0o333}))
    add('外からcwdを指すsymlink', '@R/wl/l/x.md', setup=layout(links={'wl': '@R/work'}))
    add('外からcwdの中を指すsymlink', '@R/wl/x.md', setup=layout(dirs=('work/in',), links={'wl': '@R/work/in'}))
    add('途中がsymlink', 'lnk/x.md', setup=layout(dirs=('out',), links={'work/lnk': '@R/out'}))
    add('途中がsymlink-深い', 'a/lnk/b/x.md', setup=layout(dirs=('out/b',), links={'work/a/lnk': '@R/out'}))
    add('途中が中のsymlink', 'lnk/x.md', setup=layout(dirs=('work/in',), links={'work/lnk': 'in'}))
    add('途中が先の無いsymlink', 'lnk/x.md', setup=layout(links={'work/lnk': '@R/none'}))
    add('途中がファイル', 'f/x.md', setup=layout(files={'work/f': b'x'}))
    add('途中がFIFO', 'f/x.md', setup=layout(fifos=('work/f',)))
    for name in ('-', '-P', '--', '-x', '--help'):
        add(f'階層の名[{name}]', f'./a/{name}/x.md', env={'OLDPWD': '@R/home'})
        add(f'階層の名[{name}]-ある', f'./a/{name}/x.md', setup=layout(dirs=(f'work/a/{name}',)))
        add(f'直下の階層の名[{name}]', f'@R/work/{name}/x.md', env={'OLDPWD': '@R/home'})
    add('ログの名が-', '@R/work/l/-')
    add('ログの名が-x', './l/-x')
    add('改行を含む名', 'a\nb/c.md')
    add('空白を含む名', 'a b/c d.md')
    add('/の直下', '/r4x2-none.md')
    add('/の直下の階層', '/r4x2-none/x.md')
    for mode in MODES:
        add(f'置き場の権限[{mode:o}]', 'l/x.md', setup=layout(dirs=('work/l',), modes={'work/l': mode}))
        add(f'途中の権限[{mode:o}]', 'k/l/x.md', setup=layout(dirs=('work/k/l',), modes={'work/k': mode}))
        add(f'途中の権限[{mode:o}]-無い階層', 'k/l/x.md', setup=layout(dirs=('work/k',), modes={'work/k': mode}))
    for mask in (0o077, 0o333, 0o777, 0o222):
        add(f'umask[{mask:o}]', 'k/l/x.md', umask=mask)
        add(f'umask[{mask:o}]-外', '@R/out/k/x.md', umask=mask)
    add('既存のフォルダ', 'l', setup=layout(dirs=('work/l',)))
    add('既存のフォルダ-末尾の/', 'l/', setup=layout(dirs=('work/l',)))
    add('相対のXDG×途中がsymlink', '@R/work/lnk/x.md', with_args(cwd='@R/other'), env={'XDG_STATE_HOME': 'rel'},
        setup=layout(dirs=('other', 'out'), links={'work/lnk': '@R/out'}))
    add('相対のXDG×外', '@R/out/x.md', with_args(cwd='@R/other'), env={'XDG_STATE_HOME': 'rel'}, setup=layout(dirs=('other',)))
    add('長いプロンプト', 'l/x.md', setup=layout(prompt=LONG))
    add('長いプロンプト-外', '@R/out/x.md', setup=layout(prompt=LONG))
    return cases


def zone_files(root):
    """時刻帯のファイル(TZif 版 2)を作る。どれも続きを読める形(範囲の外を読ませない)。"""
    real = (ZONES / 'Asia/Tokyo').read_bytes()
    folder = root / 'tz'
    folder.mkdir()
    (folder / 'Tokyo').write_bytes(real)
    (folder / 'cut').write_bytes(real[:60])
    (folder / 'magic').write_bytes(b'XXXX' + real[4:])
    (folder / 'empty').write_bytes(b'')
    (folder / 'footer').write_bytes(tzif2([(32400, 0, 0)], b'JST\0', b'<+05>-5'))
    (folder / 'nofooter').write_bytes(tzif2([(32400, 0, 0)], b'JST\0', b''))
    (folder / 'badfooter').write_bytes(tzif2([(-3600, 0, 0)], b'XXX\0', b'nonsense!'))
    (folder / 'dst').write_bytes(tzif2([(3600, 1, 0)], b'DST\0', b''))
    (folder / 'zero').write_bytes(tzif2([], b'', b''))
    (folder / 'secret').write_bytes(real)
    (folder / 'secret').chmod(0)


def tzif2(types, names, footer):
    """遷移の無い版 2 の TZif(版 1 の塊も同じ中身)。types は (差の秒, 夏時間か, 略称の位置)。"""
    head = b'TZif2' + b'\0' * 15 + struct.pack('>6l', 0, 0, 0, 0, len(types), len(names))
    body = b''.join(struct.pack('>lBB', *item) for item in types) + names
    return (head + body) * 2 + b'\n' + footer + b'\n'


def log_text(side):
    """ログの伏せる前の中身(固定期待から作った側では None。中身は sha256 で比べる)。"""
    found = [value[2] for key, value in side.tree.items() if key.endswith('/implementer-codex-iter1.md')]
    return found[0] if found else None


def expect_dry_run(side, root, legacy):
    """完了条件 3: 終了値 0・stdout の 1 行・ログが 1 つ・保護領域の置き場が空。"""
    problems = []
    if side.returncode != 0:
        problems.append(f'終了値が 0 でない: {side.returncode}')
    if side.stdout != 'codex exec --sandbox workspace-write <プロンプト>\n'.encode():
        problems.append(f'stdout が決まった 1 行でない: {side.stdout!r}')
    logs = sorted(k for k in side.masked.tree if k.startswith('.claude/reviews/'))
    if logs != ['.claude/reviews/implementer-codex-iter1.md']:
        problems.append(f'ログが決まった 1 つでない: {logs}')
    if [k for k in side.masked.tree if k.startswith('home/.local/state/dev-workflow/')]:
        problems.append('保護領域が残った')
    return problems


def expect_reviews_link(side, root, legacy):
    """完了条件 5: 既定のログ置き場が symlink なら、終了値 2 の 1 行だけで、外のフォルダに何もできない。"""
    want = "ERROR [usage] 既定のログ置き場 '.claude/reviews' を固定できない。".encode()
    problems = [] if side.returncode == 2 else [f'終了値が 2 でない: {side.returncode}']
    if not side.stderr.startswith(want) or side.stderr.count(b'\n') != 1:
        problems.append(f'stderr が決まった 1 行でない: {side.stderr!r}')
    if [k for k in side.masked.tree if k.startswith('out/')]:
        problems.append('外のフォルダに物ができた')
    return problems


def expect_not_regular(side, root, legacy):
    """完了条件 6: 開いた物が通常ファイルでなければ終了値 2。"""
    problems = [] if side.returncode == 2 else [f'終了値が 2 でない: {side.returncode}']
    if 'ログを開けたが通常ファイルでない'.encode() not in side.stderr:
        problems.append(f'通常ファイルでないという文が無い: {side.stderr!r}')
    return problems


def expect_log_abort(side, root, legacy):
    """完了条件 7: 終了値 143・ログの最後の行が中止の行・保護領域が残らない。"""
    problems = [] if side.returncode == 143 else [f'終了値が 143 でない: {side.returncode}']
    text = log_text(side)
    last = text.split(b'\n')[-2] if text else None
    if side.tree and (last is None or not last.startswith('**中止**: シグナル TERM を受信したため'.encode())
                      or not last.endswith('(終了コード 143)'.encode())):
        problems.append(f'ログの最後の行が中止の行でない: {last!r}')
    if any('/implement-' in k for k in side.masked.tree):
        problems.append('保護領域が残った')
    return problems


def expect_too_long(side, root, legacy):
    """完了条件 8: 終了値 12 で、stderr とログの結果の行が同じ。"""
    problems = [] if side.returncode == 12 else [f'終了値が 12 でない: {side.returncode}']
    line = next((x for x in side.stderr.split(b'\n') if x.startswith(b'ERROR [prompt-too-large] ')), None)
    text = log_text(side)
    if line is None:
        problems.append(f'長さの超過の行が stderr に無い: {side.stderr!r}')
    elif side.tree and (not text or line not in text.split(b'\n')[-2]):
        problems.append('stderr とログの結果の行が揃わない')
    return problems


CONDITION_ARGS = ['--runner', 'codex', '--prompt-file', 'p.md', '--cwd', 'work', '--dry-run']
CONDITION = {'args': CONDITION_ARGS, 'cwd': '.', 'env': {'PATH': '@R/fake:@OBS:/usr/bin:/bin'}}
FIRST_LOG_AT_ROOT = '.claude/reviews/implementer-codex-iter1.md'


def conditions(group, number, **kw):
    values = dict(CONDITION)
    values.update(kw)
    args = values.pop('args')
    values.setdefault('setup', layout(after=fake_codex))
    return Case(group, f'完了条件{number}', args, **values)


def group_dry_run():
    cases = [conditions('記録と dry-run', '3-R4X2', expect=expect_dry_run)]
    add = lambda label, args=D, **kw: cases.append(Case('記録と dry-run', label, args, **kw))  # noqa: E731
    add('model', D + ['--model', 'gpt-5'])
    add('model-境界', VALID + ['--model', 'gpt-5'])
    cases.append(conditions('記録と dry-run', '4-R4X2', args=CONDITION_ARGS[:-1], expect=expect_boundary))
    add('境界', VALID)
    add('時間', D + ['--probe-timeout', '007', '--run-timeout', '99999'])
    add('ログの指定と時間', D + ['--log-file', 'l.md', '--probe-timeout', '1', '--run-timeout', '1'])
    for value in ('.', '../work', '@R/./work/', '@R//work'):
        add(f'--cwdの字面[{value}]', with_args(cwd=value))
    add('--cwdが空白と改行', with_args(cwd='@R/a b\nc'), setup=layout(dirs=('a b\nc',)))
    add('--cwdが-', with_args(cwd='./-'), setup=layout(dirs=('work/-',)))
    for value in ('p2.md', './p2.md', '../p.md', 'sub/p2.md', 'sub/../p2.md', './/sub//p2.md', 'é/p2.md', 'a b/p 2.md'):
        add(f'相対のプロンプト[{value}]', with_args(value),
            setup=layout(files={'work/p2.md': b'x\n', 'work/sub/p2.md': b'y\n', 'work/é/p2.md': b'z\n', 'work/a b/p 2.md': b'w\n'}))
    for value in ('-', '--', '--help', '-x', '-P', '--version', '-/p.md', '--zero', '-/-'):
        parts = {f'work/{value}': b'x y\n'}
        add(f'-で始まるプロンプト[{value}]', with_args(value), setup=layout(files=parts), stdin=b'in\n')
        add(f'-で始まるプロンプト[{value}]-境界', with_args(value)[:-1], setup=layout(files=parts), stdin=b'in\n')
    add('./-のプロンプト', with_args('./-'), setup=layout(files={'work/-': b'x\n'}))
    add('./-/pのプロンプト', with_args('./-/p'), setup=layout(files={'work/-/p': b'x\n'}))
    link = {'links': {'work/link': '@R/d/sub'}, 'dirs': ('d/sub',)}
    add('link/../p.mdが両方', with_args('link/../p2.md'), setup=layout(files={'work/p2.md': b'w\n', 'd/p2.md': LONG}, **link))
    add('link/../p.mdが物理だけ', with_args('link/../p2.md'), setup=layout(files={'d/p2.md': b'd\n'}, **link))
    add('link/../q/p.mdが物理だけ', with_args('link/../q/p2.md'), setup=layout(files={'d/q/p2.md': b'd\n'}, **link))
    add('link/../q/p.mdが物理だけ-LC_ALL', with_args('link/../q/p2.md'), setup=layout(files={'d/q/p2.md': b'd\n'}, **link),
        env={'LC_ALL': 'xx_YY.UTF-8'})
    add('linkの中のプロンプト', with_args('link/p2.md'), setup=layout(files={'d/sub/p2.md': b'd\n'}, **link))
    add('検索だけのフォルダのプロンプト', with_args('x/p2.md'), setup=layout(files={'work/x/p2.md': b'd\n'}, modes={'work/x': 0o111}))
    # bash の上限(Linux は 20 段)を 1 つ超える置き場。実体は、起動時の cwd ではなく、移った先の getcwd で決まる。
    add('置き場がリンク21段のプロンプト', with_args('n21/p2.md'),
        setup=layout(files={'work/d/p2.md': b'd\n'}, links=link_chain('work', 'd', 21)))
    zones = (('空', ''), ('UTC', 'UTC'), ('Asia/Tokyo', 'Asia/Tokyo'), (':Asia/Tokyo', ':Asia/Tokyo'),
             ('EST5EDT', 'EST5EDT'), ('America/New_York', 'America/New_York'), ('Europe/London', 'Europe/London'),
             ('JST-9', 'JST-9'), ('<+0530>-5:30', '<+0530>-5:30'), ('EST5EDT,M3.2.0,M11.1.0', 'EST5EDT,M3.2.0,M11.1.0'),
             ('AAA3BBB,J60,300/3', 'AAA3BBB,J60,300/3'), ('AEST-10AEDT,M10.1.0,M4.1.0/3', 'AEST-10AEDT,M10.1.0,M4.1.0/3'),
             ('不正-字', 'nonsense!!'), ('不正-数', '99'), ('不正-途中', 'EST5EDT,M3'), ('無い地域', 'No/Such'),
             ('大きな差', 'XXX25'), ('月0', 'EST5EDT,M0.1.0,M11.1.0'), ('月13', 'EST5EDT,M13.1.0,M11.1.0'),
             ('週0', 'EST5EDT,M3.0.0,M11.1.0'), ('週6', 'EST5EDT,M3.6.0,M11.1.0'), ('曜日7', 'EST5EDT,M3.2.7,M11.1.0'),
             ('right/Asia/Tokyo', 'right/Asia/Tokyo'), ('right/UTC', 'right/UTC'),
             ('right/America/New_York', 'right/America/New_York'), ('../を含む', '../zoneinfo/Asia/Tokyo'),
             ('絶対', '/usr/share/zoneinfo/Asia/Tokyo'), ('フォルダ', 'Asia'))
    for label, value in zones:
        add(f'TZ[{label}]', env={'TZ': value})
    for name in ('Tokyo', 'cut', 'magic', 'empty', 'footer', 'nofooter', 'badfooter', 'dst', 'secret', 'none'):
        add(f'TZのファイル[{name}]', env={'TZ': f'@R/tz/{name}'}, setup=layout(after=zone_files))
        add(f'TZDIR[{name}]', env={'TZ': name, 'TZDIR': '@R/tz'}, setup=layout(after=zone_files))
    add('TZDIRだけ', env={'TZDIR': '@R/tz'}, setup=layout(after=zone_files))
    add('TZDIRが空', env={'TZ': 'Asia/Tokyo', 'TZDIR': ''})
    add('TZDIRが無い', env={'TZ': 'Asia/Tokyo', 'TZDIR': '@R/none'})
    # 型が 0 個のファイル(2026-12-25 の時刻帯の決定): 失敗する偽の date を使う旧版と、そのファイルを渡した Rust を比べる。
    add('TZのファイル[型が0個]', setup=layout(after=lambda root: (zone_files(root), failing_date(root))),
        legacy_env={'PATH': '@R/broken:@OBS:/usr/bin:/bin'}, rust_env={'TZ': '@R/tz/zero'})
    for name, value in (('LC_ALL', 'xx_YY.UTF-8'), ('LANG', 'xx_YY.UTF-8'), ('LC_ALL', 'C'), ('LC_ALL', 'a/b')):
        add(f'{name}[{value}]', env={name: value})
        add(f'{name}[{value}]-model', D + ['--model', 'm'], env={name: value})
        add(f'{name}[{value}]-長いプロンプト', env={name: value}, setup=layout(prompt=LONG))
    add('PWDがsymlink', env={'PWD': '@R/wl'}, setup=layout(links={'wl': '@R/work'}))
    return cases


def failing_date(root):
    (root / 'broken').mkdir()
    (root / 'broken/date').write_text('#!/bin/sh\nexit 1\n')
    (root / 'broken/date').chmod(0o755)


def group_length():
    cases = [conditions('プロンプトの長さ', '8-R4X2', expect=expect_too_long,
                        setup=layout(prompt=LONG, after=fake_codex))]
    add = lambda label, args=D, **kw: cases.append(Case('プロンプトの長さ', label, args, **kw))  # noqa: E731
    for size in (99999, 100000, 100001, 300000):
        add(f'{size}', setup=layout(prompt=b'a' * size))
        add(f'{size}-境界', VALID, setup=layout(prompt=b'a' * size))
        add(f'{size}-空白', setup=layout(prompt=b' \n' * ((size - 1) // 2) + b'x' * (size - (size - 1) // 2 * 2)))
    add('100001-NULを含む', setup=layout(prompt=b'a\0' * 50000 + b'b'))
    add('100001-相対', with_args('p2.md'), setup=layout(files={'work/p2.md': LONG}))
    add('100001-model', D + ['--model', 'm'], setup=layout(prompt=LONG))
    add('100001-codexなし', setup=layout(prompt=LONG), codex=False)
    return cases


def group_judge():
    cases = []
    add = lambda label, env=None, args=D, **kw: cases.append(Case('判定', label, args, env=env, **kw))  # noqa: E731
    add('codexが無い', codex=False)
    add('codexが無い-境界の起動', args=VALID, codex=False)
    add('codexが無い-model', args=D + ['--model', 'm'], codex=False)
    paths = '@R/fake:@OBS:/usr/bin:/bin'
    for label, kw in (('実行権限なし', {'files': {'fake/codex': b'x'}}), ('フォルダ', {'dirs': ('fake/codex',)}),
                      ('先の無いsymlink', {'links': {'fake/codex': '@R/none'}}), ('symlink', {'links': {'fake/codex': '@R/p.md'}}),
                      ('FIFO', {'dirs': ('fake',), 'fifos': ('fake/codex',)})):
        add(f'codexが{label}', {'PATH': paths}, setup=layout(**kw), codex=False)
    add('codexのフォルダに入れない', {'PATH': paths}, codex=False,
        setup=layout(files={'fake/codex': b'x'}, modes={'fake/codex': 0o755, 'fake': 0o600}))
    script = b'#!/bin/sh\nexit 0\n'
    add('PATHの要素が~', {'PATH': '~/b:@OBS:/usr/bin:/bin'}, codex=False,
        setup=layout(files={'home/b/codex': script}, modes={'home/b/codex': 0o755}))
    add('PATHの要素が~だけ', {'PATH': '~:@OBS:/usr/bin:/bin'}, codex=False,
        setup=layout(files={'home/codex': script}, modes={'home/codex': 0o755}))
    add('PATHの要素が~でHOMEなし', {'PATH': '~/b:@OBS:/usr/bin:/bin', 'HOME': None, 'XDG_STATE_HOME': '@R/s'}, codex=False,
        setup=layout(files={'home/b/codex': script}, modes={'home/b/codex': 0o755}))
    local = layout(files={'work/codex': script, 'work/b/codex': script}, modes={'work/codex': 0o755, 'work/b/codex': 0o755})
    for label, value in (('空の要素', '@OBS::/usr/bin:/bin'), ('先頭が空', ':@OBS:/usr/bin:/bin'), ('末尾が空', '@OBS:/usr/bin:/bin:'),
                         ('相対', 'b:@OBS:/usr/bin:/bin'), ('.', '.:@OBS:/usr/bin:/bin'), ('相対の..', '../work/b:@OBS:/usr/bin:/bin')):
        add(f'PATHの要素が{label}', {'PATH': value}, setup=local, codex=False)
    add('PATHなし', {'PATH': None}, codex=False)
    # 居るフォルダに codex が在っても、bash の既定の `PATH` では見つからない(空の `PATH` と違う)。
    add('PATHなし-居るフォルダにcodex', {'PATH': None}, setup=local, codex=False)
    add('PATHが無いフォルダ', {'PATH': '@R/none:/usr/bin:/bin'}, codex=False)
    for names in (('CLAUDECODE',), ('CODEX_SANDBOX',), ('CURSOR_AGENT',), ('CLAUDECODE', 'CURSOR_AGENT'),
                  ('CLAUDECODE', 'CODEX_SANDBOX'), ('CODEX_SANDBOX', 'CURSOR_AGENT'),
                  ('CLAUDECODE', 'CODEX_SANDBOX', 'CURSOR_AGENT')):
        add('+'.join(names), {name: '1' for name in names})
    add('指標が空', {'CLAUDECODE': '', 'CODEX_SANDBOX': '', 'CURSOR_AGENT': ''})
    add('境界とCLAUDECODE', {'CLAUDECODE': '1'}, args=VALID)
    for label, value in (('claude', 'claude'), ('codex', 'codex'), ('空', ''), ('複数行', 'claude\ncursor-agent'),
                         ('後ろにcodex', 'claude\ncodex'), ('空の行', '\n\nclaude\n\ngemini\n\n'), ('空の行の後にcodex', 'a\n\ncodex\nb'),
                         ('後ろの空白', 'codex '), ('前の空白', ' codex'), ('改行だけ', '\n\n'), ('大文字', 'Codex'),
                         ('逆斜線', 'a\\nb'), ('空白を含む', 'my cli'), ('é', 'é')):
        add(f'HOST_CLI[{label}]', {'DEV_WORKFLOW_HOST_CLI': value})
        add(f'HOST_CLI[{label}]-CODEX_SANDBOX', {'DEV_WORKFLOW_HOST_CLI': value, 'CODEX_SANDBOX': '1'})
    return cases


def move(source, target):
    return lambda root: os.rename(root / source, root / target)


def swapped(*actions):
    def run(root):
        for action in actions:
            action(root)
    return run


def link(name, target):
    return lambda root: os.symlink(expand(target, root), root / name)


def write(name, data=b'x\n'):
    return lambda root: (root / name).write_bytes(data)


def folder(name):
    return lambda root: (root / name).mkdir()


def fifo(name):
    return lambda root: os.mkfifo(root / name)


def mode_of(name, mode):
    return lambda root: os.chmod(root / name, mode)


def remove_file(name):
    return lambda root: os.unlink(root / name)


def remove_folder(name):
    return lambda root: os.rmdir(root / name)


def remove_tree(name):
    return lambda root: shutil.rmtree(root / name)


def expect_lost_cwd(code, *names):
    """getcwd の失敗の文が、旧版と Rust のどちらでも `names` の順に出たか(前提の確かめ)。`code` は終了値。"""
    text = b': error retrieving current directory: getcwd: cannot access parent directories: No such file or directory'

    def check(side, root, legacy):
        lines = [line for line in side.stderr.split(b'\n') if b'error retrieving current directory' in line]
        out = [] if lines == [name + text for name in names] else [f'getcwd の失敗の文が違う: {lines!r}']
        if code is not None and side.returncode != code:
            out.append(f'終了値が {code} でない: {side.returncode}')
        return out
    return check


def state_dir_of(root, base='home/.local/state/dev-workflow'):
    """止めている間の保護領域(1 つだけある)。"""
    found = [p for p in (root / base).iterdir() if p.name.startswith('implement-')]
    if len(found) != 1:
        raise AssertionError(f'保護領域が 1 つでない: {found}')
    return found[0]


STATE_BASE = 'home/.local/state/dev-workflow'


def fill_state(root):
    """保護領域の中に物を置く(読めないフォルダ・外を指す symlink)。"""
    state = state_dir_of(root)
    (state / 'a/b').mkdir(parents=True)
    (state / 'a/b/f').write_bytes(b'x')
    os.symlink(root / 'home', state / 'l')
    os.symlink(root / 'p.md', state / 'a/m')


def lock_state(root):
    """保護領域の中に、消せない物を作る(書けないフォルダの中のファイル)。"""
    state = state_dir_of(root)
    (state / 'k').mkdir()
    (state / 'k/f').write_bytes(b'x')
    os.chmod(state / 'k', 0o555)


def state_to_link(root):
    """保護領域を改名し、元の名前に外のフォルダを指す symlink を置く(symlink だけが消え、外は消えない)。"""
    state = state_dir_of(root)
    state.rename(root / 'moved')
    os.symlink(root / 'out', state)


PARENT_TO_FILE = swapped(move(STATE_BASE, 'home/moved'), write(STATE_BASE))


LONG_NAME = 'x' * 200


def long_place(place, total):
    """`place` の下に、実体のパスがちょうど `total` バイトのフォルダを作り、2 段の短いリンク(`half`・`rest`)で着けるようにする。
    根のパスの長さに依らず、同じ長さになる。値は、いちばん下へ着く `place` からの相対のパス。"""
    room = total - len(os.fsencode(place))
    names = []
    while room > 0:
        # 残りが 1 バイトだと、`/` だけで名前が無くなる。
        size = min(len(LONG_NAME), room - 1 if room - 1 <= len(LONG_NAME) else room - 3)
        names.append(LONG_NAME[:size])
        room -= size + 1
    place.mkdir()
    folder = os.open(place, os.O_RDONLY)
    for name in names:
        os.mkdir(name, dir_fd=folder)
        inner = os.open(name, os.O_RDONLY, dir_fd=folder)
        os.close(folder)
        folder = inner
    os.close(folder)
    head = len(names) // 2
    os.symlink(place.joinpath(*names[:head]), place / 'half')
    os.symlink('/'.join(names[head:]), place / 'half/rest')
    return 'half/rest'


def long_layout(total=5000, files=(), modes=None, after=None, **kw):
    """`@R/s` が、`@R/deep` の下の長いフォルダを指す。files はその中に置く。"""
    def build(root):
        os.symlink('deep/' + long_place(root / 'deep', total), root / 's')
        for name in files:
            (root / 's' / name).parent.mkdir(exist_ok=True)
            (root / 's' / name).write_bytes(b'long\n')
        if after:
            after(root)
        for name, mode in (modes or {}).items():
            os.chmod(root / name, mode)
    return layout(after=build, **kw)


LONG_REASON = 'パスの長さの上限が違う(Linux は 4096 バイト、Mac は 1024 バイト)'


def expect_code(code, *texts):
    """終了値が code で、stderr に texts が入る(前提の確かめ)。"""
    def check(side, root, legacy):
        out = [] if side.returncode == code else [f'終了値が {code} でない: {side.returncode} {side.stderr[-300:]!r}']
        return out + [f'stderr に無い: {text}' for text in texts if text.encode() not in side.stderr]
    return check


def group_long_paths():
    """実体のパスが kernel の答える長さ(4095 バイト)を超えるフォルダ。旧版は、glibc の `getcwd` の続きで値を得る。"""
    cases = []
    def add(label, args=D, setup=None, **kw):
        cases.append(Case('長いパス', label, args, setup=setup or long_layout(), mac_reason=LONG_REASON, **kw))
    # (a) `--cwd` の先が長い。
    for total in (4094, 4095, 4096, 4097, 5000):
        add(f'相対の--cwd[{total}]', with_args(cwd='../s'), setup=long_layout(total))
        add(f'起動時のcwd[{total}]', cwd='s', setup=long_layout(total))
    add('絶対の--cwd', with_args(cwd='@R/s'))
    add('相対の--cwd-境界', with_args(cwd='../s')[:-1])
    add('相対の--cwd-親が読めない', with_args(cwd='../s'), setup=long_layout(modes={'deep': 0o311}))
    add('相対の--cwd-親が検索できない', with_args(cwd='../s'), setup=long_layout(modes={'deep': 0o600}))
    add('相対の--cwdの中の候補', with_args(cwd='../s'), env={'XDG_STATE_HOME': '@R/s/state'})
    add('相対の--cwdの中のログ', with_args(cwd='../s') + ['--log-file', '../s/l/x.md'])
    add('相対の--cwdの中のログ-絶対', with_args(cwd='../s') + ['--log-file', '@R/s/l/x.md'])
    # (b) プロンプトの置き場が長い。`/.dockerenv` は、基準の容器に在る空のファイル(実体が解けないと、そちらを読む)。
    for name in ('p2.md', '.dockerenv'):
        add(f'相対のプロンプト[{name}]', with_args(f'../s/{name}'), setup=long_layout(files=(name,)),
            expect=expect_code(20, 'File name too long'))
        # 868 行まで進むように、ログは起動時の cwd の外に置く。
        add(f'相対のプロンプト[{name}]-起動時のcwdが長い', with_args(name) + ['--log-file', '@R/out/x.md'], cwd='s',
            env={'PWD': '@R/s'}, setup=long_layout(files=(name,)), expect=expect_code(20, 'File name too long'))
        add(f'相対のプロンプト[{name}]-親が読めない', with_args(f'../s/{name}'),
            setup=long_layout(files=(name,), modes={'deep': 0o311}))
    add('絶対のプロンプト', with_args('@R/s/p2.md'), setup=long_layout(files=('p2.md',)))
    # (c) 起動時の cwd が長い。
    for label, env in (('PWDなし', {}), ('PWDがリンク', {'PWD': '@R/s'}), ('PWDが違う', {'PWD': '@R/home'})):
        kw = {'cwd': 's', 'env': env}
        add(f'起動時のcwd-{label}-境界', VALID, **kw)
        add(f'起動時のcwd-{label}-置き場あり', setup=long_layout(files=('.claude/x',)), **kw)
        add(f'起動時のcwd-{label}---cwdが.', with_args(cwd='.'), **kw)
        add(f'起動時のcwd-{label}---cwdが..', with_args(cwd='..'), **kw)
        add(f'起動時のcwd-{label}-ログが中', D + ['--log-file', 'l/x.md'], **kw)
        add(f'起動時のcwd-{label}-ログが中-階層なし', D + ['--log-file', 'x.md'], **kw)
        add(f'起動時のcwd-{label}-ログがリンクの中', D + ['--log-file', '@R/s/l/x.md'], **kw)
        add(f'起動時のcwd-{label}-ログが--cwdの中', D + ['--log-file', '@R/work/l/x.md'], **kw)
        add(f'起動時のcwd-{label}-ログが外', D + ['--log-file', '@R/out/l/x.md'], **kw)
        add(f'起動時のcwd-{label}-ログが外-境界', VALID + ['--log-file', '@R/out/l/x.md'], **kw)
        add(f'起動時のcwd-{label}-grep起動', ['--runner', 'codex', '--prompt-file', '-v', '--cwd', '.'],
            setup=long_layout(files=('-v',)), stdin=b'x\n', **kw)
        add(f'起動時のcwd-{label}-usage', ['--runner'], **kw)
        rel = {**env, 'XDG_STATE_HOME': 'rel'}
        add(f'起動時のcwd-{label}-相対のXDG', cwd='s', env=rel)
        add(f'起動時のcwd-{label}-相対のXDG-ログが外', D + ['--log-file', '@R/out/x.md'], cwd='s', env=rel)
    for label, env in (('PWDなし', {}), ('PWDがリンク', {'PWD': '@R/s'})):
        # 起動の包みが cwd に入った後に、上のフォルダを 0000 にする。PWD の字でも、親からも、たどれない。
        add(f'起動時のcwd-{label}-親が0000', cwd='s', env=env, seal='deep')
        add(f'起動時のcwd-{label}-親が0000---cwdが.', with_args(cwd='.'), cwd='s', env=env, seal='deep')
        add(f'起動時のcwd-{label}-親が読めない', cwd='s', env=env, setup=long_layout(modes={'deep': 0o311}))
    return cases


def group_swaps():
    cases = [
        conditions('差し替え', '5-R4X2', expect=expect_reviews_link,
                   setup=layout(dirs=('out',), links={'.claude/reviews': '@R/out'}, after=fake_codex)),
        conditions('差し替え', '6-R4X2', expect=expect_not_regular, stop=('open-before', None),
                   swap=link(FIRST_LOG_AT_ROOT, '/dev/null')),
    ]
    add = lambda label, point, swap, args=D, **kw: cases.append(  # noqa: E731
        Case('差し替え', f'{point}[{label}]', args, stop=(point, None), swap=swap, **kw))
    out = {'setup': layout(dirs=('out',))}
    both = {'setup': layout(dirs=('out', REVIEWS))}
    local = 'home/.local'
    add('候補の親がsymlink', 'mkdir-before', link(local, '@R/out'), **out)
    add('候補の親が--cwdの下', 'mkdir-before', link(local, '@R/work'))
    add('候補の親がファイル', 'mkdir-before', write(local))
    add('2つ目の候補の前', 'mkdir-before:2', link(local, '@R/out'), env={'XDG_STATE_HOME': '@R/p.md'}, **out)
    add('候補の親を書けなく', 'mktemp-before', mode_of(STATE_BASE, 0o555))
    add('候補を消す', 'mktemp-before', remove_folder(STATE_BASE))
    add('候補をsymlinkへ', 'mktemp-before', swapped(move(STATE_BASE, 'home/moved'), link(STATE_BASE, '@R/out')), **out)
    for name, value in (('LC_ALL', 'C.UTF-8'), ('LC_ALL', 'xx_YY')):
        add(f'候補の親を書けなく-{value}', 'mktemp-before', mode_of(STATE_BASE, 0o555), env={name: value})
    for nth, place in ((1, 'work/.claude'), (2, REVIEWS)):
        point = f'pin-mkdir-before:{nth}'
        add('symlinkを置く', point, link(place, '@R/out'), **out)
        add('先の無いsymlinkを置く', point, link(place, '@R/none'))
        add('ファイルを置く', point, write(place))
        add('フォルダを置く', point, folder(place))
        add('親を書けなく', point, mode_of(os.path.dirname(place), 0o555))
    add('ファイルを置く--log-file', 'pin-mkdir-before:2', write('work/a/b'), D + ['--log-file', 'a/b/c.md'])
    add('symlinkを置く--log-file', 'pin-mkdir-before', link('work/a', '@R/out'), D + ['--log-file', 'a/b/c.md'], **out)
    outside = D + ['--log-file', '@R/o/l/x.md']
    add('ファイル', 'outside-mkdir-before', write('o'), outside)
    add('symlink', 'outside-mkdir-before', link('o', '@R/out'), outside, **out)
    add('入れないフォルダ', 'outside-mkdir-before', swapped(folder('o'), mode_of('o', 0o000)), outside)
    # pin-cd-before: 1 回目は基点、2 回目は .claude、3 回目は reviews。
    add('基点を消す', 'pin-cd-before:1', move('work', 'work2'))
    add('基点をsymlinkへ', 'pin-cd-before:1', swapped(move('work', 'work2'), link('work', '@R/work2')))
    add('基点を別の物へ', 'pin-cd-before:1', swapped(move('work', 'work2'), link('work', '@R/out')), **out)
    add('基点に入れなく', 'pin-cd-before:1', mode_of('work', 0o600))
    for nth, place in ((2, 'work/.claude'), (3, REVIEWS)):
        point = f'pin-cd-before:{nth}'
        add('消す', point, remove_folder(place) if nth == 3 else move(place, 'work/gone'), **both)
        add('外のsymlinkへ', point, swapped(move(place, 'work/moved'), link(place, '@R/out')), **both)
        add('元を指すsymlinkへ', point, swapped(move(place, 'work/moved'), link(place, '@R/work/moved')), **both)
        add('入れなく', point, mode_of(place, 0o444), **both)
        add('読めなく', point, mode_of(place, 0o333), **both)
        add('ファイルへ', point, swapped(move(place, 'work/moved'), write(place)), **both)
    for nth, place in ((1, 'work'), (2, 'work/.claude'), (3, REVIEWS)):
        point = f'pin-pwd-before:{nth}'
        add('改名してsymlink', point, swapped(move(place, 'moved'), link(place, '@R/moved')), **both)
        add('改名して外のsymlink', point, swapped(move(place, 'moved'), link(place, '@R/out')), **both)
        add('改名だけ', point, move(place, 'moved'), **both)
        add('改名して別のフォルダ', point, swapped(move(place, 'moved'), folder(place)), **both)
    one = FIRST_LOG
    add('通常ファイル', 'open-before', write(one, b'keep\n'))
    add('先の無いsymlink', 'open-before', link(one, '@R/out/none'), **out)
    add('外のファイルのsymlink', 'open-before', link(one, '@R/p.md'))
    add('/dev/nullのsymlink', 'open-before', link(one, '/dev/null'))
    add('フォルダ', 'open-before', folder(one))
    add('置き場を書けなく', 'open-before', mode_of(REVIEWS, 0o555))
    add('置き場を改名', 'open-before', move(REVIEWS, 'moved'))
    add('置き場を改名してsymlink', 'open-before', swapped(move(REVIEWS, 'moved'), link(REVIEWS, '@R/out')), **out)
    add('読み手のいるFIFO', 'open-before', fifo(one), waits='reader')
    named = D + ['--log-file', 'l/x.md']
    add('--log-fileに通常ファイル', 'open-before', write('work/l/x.md'), named)
    add('--log-fileに先の無いsymlink', 'open-before', link('work/l/x.md', '@R/none'), named)
    add('--log-fileに/dev/null', 'open-before', link('work/l/x.md', '/dev/null'), named)
    add('--log-fileの置き場を書けなく', 'open-before', mode_of('work/l', 0o555), named)
    add('--log-file-外に通常ファイル', 'open-before', write('o/l/x.md'), outside)
    add('--log-file-外の置き場をsymlinkへ', 'open-before', swapped(move('o/l', 'moved'), link('o/l', '@R/out')), outside, **out)
    add('--log-file-外の置き場を消す', 'open-before', remove_folder('o/l'), outside)
    # 起動時の cwd の改名(861・862 行)。
    add('cwdを改名', 'open-before', move('work', 'work2'))
    add('cwdを改名して別のフォルダ', 'open-before', swapped(move('work', 'work2'), folder('work')))
    add('cwdを改名して別のフォルダ-長いプロンプト', 'open-before', swapped(move('work', 'work2'), folder('work')),
        setup=layout(prompt=LONG))
    add('cwdを改名して先を指すsymlink', 'open-before', swapped(move('work', 'work2'), link('work', '@R/work2')))
    add('cwdを改名して外を指すsymlink', 'open-before', swapped(move('work', 'work2'), link('work', '@R/out')), **out)
    add('cwdを改名-外のログ', 'open-before', move('work', 'work2'), outside)
    add('cwdに入れなく', 'open-before', mode_of('work', 0o600))
    # 868 行: フォルダを消して cd を失敗させる。
    sub = with_args('sub/p2.md')
    subs = layout(files={'work/sub/p2.md': b'x\n'})
    add('プロンプトのフォルダを改名', 'prompt-dirname', move('work/sub', 'work/gone'), sub, setup=subs)
    add('プロンプトのフォルダに入れなく', 'prompt-dirname', mode_of('work/sub', 0o600), sub, setup=subs)
    add('プロンプトのフォルダを改名-LC_ALL', 'prompt-dirname', move('work/sub', 'work/gone'), sub, setup=subs,
        env={'LC_ALL': 'xx_YY'})
    # 起動時の cwd を消した後の getcwd の失敗の文(708 行の `real_dir`・862 行・868 行)。861 行の `cd` の文は、字面を
    # 整えられないのに絶対のパスで移れたときだけ出るので、止め所では起こせない。
    add('cwdを消す-相対の--cwd', 'dirname', remove_tree('work'), with_args(P, '.', '--log-file', 'l/x.md'),
        expect=expect_lost_cwd(20, b'pwd'), mac_reason='bash 自身の行が出る(文は基準の bash 5.2.21 で決まる)')
    add('cwdを消す', 'prompt-dirname', remove_tree('work'), with_args('p2.md', '@R/other'),
        setup=layout(files={'work/p2.md': b'x\n'}, dirs=('other',)), expect=expect_lost_cwd(None, b'cd', b'pwd'))
    add('cwdを消す-PWDが/proc', 'open-before', remove_tree('work'), with_args(P, '@R/other', '--log-file', '@R/o/l/x.md'),
        setup=layout(dirs=('other',)), env={'PWD': '/proc/self/cwd'}, expect=expect_lost_cwd(20, b'pwd', b'pwd'))
    # date: ログ・プロンプト・保護領域の親の差し替え。後で失敗する起動では NOTE が出る。
    logs = {'改名': move(one, 'moved.md'), '改名して改名先のsymlink': swapped(move(one, 'moved.md'), link(one, '@R/moved.md')),
            '改名して別の物のsymlink': swapped(move(one, 'moved.md'), link(one, '@R/p.md')),
            '改名してハードリンク': swapped(move(one, 'moved.md'), lambda root: os.link(root / 'moved.md', root / one)),
            '改名して別のファイル': swapped(move(one, 'moved.md'), write(one)), '消す': remove_file(one),
            '置き場を改名': move(REVIEWS, 'moved')}
    for label, action in logs.items():
        add(f'ログを{label}', 'date', action)
        add(f'ログを{label}-長いプロンプト', 'date', action, setup=layout(prompt=LONG))
        add(f'ログを{label}-境界', 'date', action, VALID)
        add(f'ログを{label}-プロンプトも消す', 'date', swapped(action, remove_file('p.md')))
    add('プロンプトを消す', 'date', remove_file('p.md'))
    add('プロンプトを消す-境界', 'date', remove_file('p.md'), VALID)
    add('プロンプトをフォルダへ', 'date', swapped(remove_file('p.md'), folder('p.md')))
    add('プロンプトを読めなく', 'date', mode_of('p.md', 0o000))
    add('プロンプトを長く', 'date', write('p.md', LONG))
    add('プロンプトを空に', 'date', write('p.md', b''))
    add('codexを消す', 'date', remove_file('obs/bin/codex'))
    base = 'home/.local/state/dev-workflow'
    add('保護領域の親を書けなく', 'date', mode_of(base, 0o555))
    add('保護領域の親を書けなく-長いプロンプト', 'date', mode_of(base, 0o555), setup=layout(prompt=LONG))
    add('保護領域の親を書けなく-プロンプトも消す', 'date', swapped(mode_of(base, 0o555), remove_file('p.md')))
    add('保護領域の親に入れなく', 'date', mode_of(base, 0o000))
    add('保護領域の中に消せない物', 'date', lock_state)
    add('保護領域の中に消せない物-長いプロンプト', 'date', lock_state, setup=layout(prompt=LONG))
    add('保護領域の中に消せない物-LC_ALL', 'date', lock_state, env={'LC_ALL': 'xx_YY'})
    add('保護領域を消す', 'date', lambda root: state_dir_of(root).rmdir())
    add('保護領域をsymlinkへ', 'date', state_to_link, **out)
    # 保護領域の途中を通常ファイルへ替える(`rm -rf` の対象が ENOTDIR になる)。
    add('保護領域の親を通常ファイルへ', 'date', PARENT_TO_FILE, gnu_rm=True)
    add('保護領域の親を通常ファイルへ-長いプロンプト', 'date', PARENT_TO_FILE, setup=layout(prompt=LONG), gnu_rm=True)
    add('中に物を置く', 'rm-before', fill_state)
    add('消せない物を置く', 'rm-before', lock_state)
    # 相対の XDG_STATE_HOME: 固定したまま終わると、保護領域は起動時の cwd の下に残る。
    rel = {'XDG_STATE_HOME': 'rel'}
    other = with_args(cwd='@R/other')
    relative = dict(env=rel, args=other)
    more = layout(dirs=('other', 'out', REVIEWS))
    bare = layout(dirs=('other', 'out'))
    add('相対のXDG×symlinkを置く', 'pin-mkdir-before:2', link(REVIEWS, '@R/out'), setup=bare, **relative)
    add('相対のXDG×外のsymlinkへ', 'pin-cd-before:3', swapped(move(REVIEWS, 'moved'), link(REVIEWS, '@R/out')), setup=more, **relative)
    add('相対のXDG×基点を消す', 'pin-cd-before:1', move('work', 'work2'), setup=more, **relative)
    add('相対のXDG×改名して外のsymlink', 'pin-pwd-before:2', swapped(move('work/.claude', 'moved'), link('work/.claude', '@R/out')),
        setup=more, **relative)
    add('相対のXDG×/dev/null', 'open-before', link(one, '/dev/null'), setup=more, **relative)
    add('相対のXDG×cwdを改名', 'open-before', move('work', 'work2'), setup=more, **relative)
    add('相対のXDG×cwdを改名して別のフォルダ', 'open-before', swapped(move('work', 'work2'), folder('work')), setup=more, **relative)
    add('相対のXDG×cwdを改名して外のsymlink', 'open-before', swapped(move('work', 'work2'), link('work', '@R/out')), setup=more,
        **relative)
    return cases


def more_signals(add):
    """止め所の表の信号の地点(715 行から後)× TERM・HUP・INT と、無視・差し替え・stderr の故障との組。"""
    outside = D + ['--log-file', '@R/o/l/x.md']
    relative = with_args('p2.md')
    points = [(p, D, {}) for p in ('chmod', 'mktemp', 'pin-mkdir', 'pin-mkdir:2', 'date', 'wc', 'bin-basename',
                                   'bin-basename:2', 'rm')]
    points += [('outside-mkdir', outside, {})]
    points += [(p, relative, {'setup': layout(files={'work/p2.md': b'x\n'})}) for p in ('prompt-dirname', 'prompt-basename')]
    add('完了条件7-R4X2', CONDITION_ARGS, cwd='.', env=CONDITION['env'], setup=layout(after=fake_codex), stop=('date', 'TERM'),
        expect=expect_log_abort)
    for name in SIGNALS:
        for point, args, kw in points:
            add(f'{point}[{name}]', args, stop=(point, name), **kw)
            add(f'{point}[{name}]-無視', args, stop=(point, name), ignore=(SIGNALS[name],), **kw)
        add(f'date[{name}]-境界の起動', VALID, stop=('date', name))
        add(f'date[{name}]-LC_ALL', D, stop=('date', name), env={'LC_ALL': 'xx_YY.UTF-8'})
        add(f'date[{name}]-model', D + ['--model', 'm'], stop=('date', name))
        add(f'date[{name}]-ログを消す', D, stop=('date', name), swap=remove_file(FIRST_LOG))
        add(f'date[{name}]-ログをsymlinkへ', D, stop=('date', name),
            swap=swapped(move(FIRST_LOG, 'moved.md'), link(FIRST_LOG, '@R/moved.md')))
        add(f'date[{name}]-消せない物', D, stop=('date', name), swap=lock_state)
        add(f'date[{name}]-保護領域の親を通常ファイルへ', D, stop=('date', name), swap=PARENT_TO_FILE, gnu_rm=True)
        # 899 行の `<` が FIFO の書き手を待つ間の信号: 罠は、書き手が来て子が終わってから走る。
        add(f'date[{name}]-プロンプトのFIFOで待つ', D, stop=('date', name), swap=swapped(remove_file('p.md'), fifo('p.md')),
            waits='writer')
        add(f'prompt-dirname[{name}]-stderrclosed', relative, stop=('prompt-dirname', name), stderr='closed',
            setup=layout(files={'work/p2.md': b'x\n'}))
        add(f'prompt-dirname[{name}]-stderrclosed-PIPE無視', relative, stop=('prompt-dirname', name), stderr='closed',
            setup=layout(files={'work/p2.md': b'x\n'}), ignore=(signal.SIGPIPE,))
        add(f'prompt-dirname[{name}]-消せない物', relative, stop=('prompt-dirname', name), swap=lock_state,
            setup=layout(files={'work/p2.md': b'x\n'}))
        add(f'prompt-dirname[{name}]-cdの失敗', with_args('sub/p2.md'), stop=('prompt-dirname', name),
            swap=move('work/sub', 'work/gone'), setup=layout(files={'work/sub/p2.md': b'x\n'}))
        add(f'rm[{name}]-長いプロンプト', D, stop=('rm', name), setup=layout(prompt=LONG))
        for stream in ('devfull', 'closed'):
            # date より後の地点へは、`NOTE: ログ: …`(875 行)の書き込みの失敗で先に終わるので届かない。
            for point in ('mktemp', 'pin-mkdir'):
                add(f'{point}[{name}]-stderr{stream}', D, stop=(point, name), stderr=stream, mac=stream != 'devfull')
                add(f'{point}[{name}]-stderr{stream}-PIPE無視', D, stop=(point, name), stderr=stream,
                    ignore=(signal.SIGPIPE,), mac=stream != 'devfull')
        # 固定の途中の信号 × 相対の XDG_STATE_HOME(保護領域が残る)。
        add(f'pin-mkdir:2[{name}]-相対のXDG', with_args(cwd='@R/other'), stop=('pin-mkdir:2', name),
            env={'XDG_STATE_HOME': 'rel'}, setup=layout(dirs=('other',)))
        add(f'mktemp[{name}]-相対のXDG', with_args(cwd='@R/other'), stop=('mktemp', name),
            env={'XDG_STATE_HOME': 'rel'}, setup=layout(dirs=('other',)))
        # 読み手のいない FIFO: open で待っている間の信号。
        add(f'open-before[{name}]-FIFOで待つ', D, stop=('open-before', name), swap=fifo(FIRST_LOG), waits='signal')
        add(f'open-before[{name}]-FIFOで待つ-無視', D, stop=('open-before', name), swap=fifo(FIRST_LOG), waits='ignored',
            ignore=(SIGNALS[name],))


def more_faults(add):
    """715 行から後の書き込みの故障。"""
    # ログの RLIMIT_FSIZE: 記録の頭の各行と、その後の log_line。k はログの行(0 から)、2 行目は空、3 行目が実行日時。
    for index in (0, *range(2, 23)):
        for label, ignore in (('', ()), ('-XFSZ無視', (signal.SIGXFSZ,))):
            add(f'ログの{index}行目{label}', D, fsize_line=(index, 5), core0=True, ignore=ignore, stderr='pipe', stdout='pipe')
    add('ログの1行目', D, fsize_line=(1, 0), core0=True, ignore=(signal.SIGXFSZ,), stderr='pipe', stdout='pipe')
    date = len('- 実行日時: '.encode())
    for delta in (0, 1, 4, 10, 18, 19):
        add(f'ログの日時の{delta}バイト', D, fsize_line=(2, date + delta), core0=True, ignore=(signal.SIGXFSZ,), stderr='pipe',
            stdout='pipe')
    for delta in (1, 3, 6):
        add(f'ログの保護領域の名前の{delta}バイト', D, fsize_line=(9, ('state', delta)), core0=True, ignore=(signal.SIGXFSZ,),
            stderr='pipe', stdout='pipe')
    add('ログの6行目-境界の起動', VALID, fsize_line=(6, 5), core0=True, ignore=(signal.SIGXFSZ,), stderr='pipe', stdout='pipe')
    add('ログの6行目-LC_ALL', D, fsize_line=(6, 5), core0=True, ignore=(signal.SIGXFSZ,), stderr='pipe', stdout='pipe',
        env={'LC_ALL': 'xx_YY'})
    add('ログの6行目-外の置き場', D + ['--log-file', '@R/o/x.md'], fsize_line=(6, 5), core0=True, ignore=(signal.SIGXFSZ,),
        stderr='pipe', stdout='pipe')
    for stream in ('devfull', 'closed'):
        for suffix, ignore in (('', ()), ('-PIPE無視', (signal.SIGPIPE,))):
            add(f'868のcdの失敗-stderr{stream}{suffix}', with_args('sub/p2.md'), stop=('prompt-dirname', None), stderr=stream,
                ignore=ignore, swap=move('work/sub', 'work/gone'), setup=layout(files={'work/sub/p2.md': b'x\n'}),
                mac=stream != 'devfull')
            add(f'dry-run-stdout{stream}{suffix}', D, stdout=stream, ignore=ignore, mac=stream != 'devfull')
            add(f'dry-run-stderr{stream}{suffix}', D, stderr=stream, ignore=ignore, mac=stream != 'devfull')
            add(f'dry-run-両方{stream}{suffix}', D, stdout=stream, stderr=stream, ignore=ignore, mac=stream != 'devfull')
            add(f'dry-run-stdout{stream}{suffix}-LC_ALL', D, stdout=stream, ignore=ignore, env={'LC_ALL': 'xx_YY'},
                mac=stream != 'devfull')
            add(f'mktemp失敗-stderr{stream}{suffix}', D, stderr=stream, ignore=ignore, stop=('mktemp-before', None),
                swap=mode_of(STATE_BASE, 0o555), mac=stream != 'devfull')
            add(f'通常ファイルでない-stderr{stream}{suffix}', D, stderr=stream, ignore=ignore, stop=('open-before', None),
                swap=link(FIRST_LOG, '/dev/null'), mac=stream != 'devfull')
            add(f'固定できない-stderr{stream}{suffix}', D, stderr=stream, ignore=ignore, mac=stream != 'devfull',
                setup=layout(links={REVIEWS: '@R/home'}))
    # 削除の失敗(150 行)と、それぞれの終わり方。
    ends = (('dry-run', D, {}, 'date', ()), ('die', D, {'setup': layout(prompt=LONG)}, 'date', ()),
            ('on_err', D, {}, 'date', (remove_file('p.md'),)), ('fail_usage', D, {}, 'open-before', (link(FIRST_LOG, '/dev/null'),)))
    for label, args, kw, point, actions in ends:
        add(f'削除の失敗-{label}', args, stop=(point, None), swap=swapped(lock_state, *actions), **kw)
    add('削除の失敗-fail_usage-stderrclosed-PIPE無視', D, stop=('open-before', None), stderr='closed',
        swap=swapped(lock_state, link(FIRST_LOG, '/dev/null')), ignore=(signal.SIGPIPE,))
    add('削除の失敗-stdoutclosed', D, stdout='closed', stop=('date', None), swap=lock_state)
    add('削除の失敗-stdoutclosed-PIPE無視', D, stdout='closed', stop=('date', None), swap=lock_state, ignore=(signal.SIGPIPE,))
    add('削除の失敗-ログの13行目', D, fsize_line=(13, 5), core0=True, stderr='pipe', stdout='pipe', stop=('date', None),
        swap=lock_state)
    add('削除の失敗-ログの13行目-XFSZ無視', D, fsize_line=(13, 5), core0=True, stderr='pipe', stdout='pipe', stop=('date', None),
        swap=lock_state, ignore=(signal.SIGXFSZ,))


LOCALES = (('C', {'LC_ALL': 'C'}), ('C.UTF-8', {'LC_ALL': 'C.UTF-8'}), ('ja', {'LC_ALL': 'ja_JP.UTF-8'}),
           ('ascii-ja', {'LANG': 'C', 'LC_MESSAGES': 'ja_JP.UTF-8'}), ('ja+LANGUAGE=C', {'LANG': 'ja_JP.UTF-8', 'LANGUAGE': 'C'}),
           ('入っていない', {'LC_ALL': 'xx_YY.UTF-8'}))
EUC = {'LOCPATH': '@LOC', 'LANG': 'ja_JP.eucJP'}


def more_locales(add, listed=None):
    """mktemp・rm・cd(868)・<(899)・wc の文。listed は、足りない地域設定で同じ件を作るとき((名前, 環境, eucjp) の並び)。"""
    for label, env, eucjp in listed or [(*item, False) for item in LOCALES] + [('eucJP', EUC, True)]:
        kw = {'env': env, 'eucjp': eucjp}
        add(f'{label}[mktempの失敗]', D, stop=('mktemp-before', None), swap=mode_of(STATE_BASE, 0o555), **kw)
        add(f'{label}[mktempの失敗-空白と引用符の名]', D, stop=('mktemp-before', None), swap=mode_of("st 'é/dev-workflow", 0o555),
            env=dict(env, XDG_STATE_HOME="@R/st 'é"), eucjp=eucjp)
        add(f'{label}[rmの失敗]', D, stop=('date', None), swap=lock_state, **kw)
        add(f'{label}[rmの失敗-長いプロンプト]', D, stop=('date', None), swap=lock_state, setup=layout(prompt=LONG), **kw)
        add(f'{label}[wcの失敗]', D, stop=('date', None), swap=swapped(remove_file('p.md'), folder('p.md')), **kw)
        if label == 'ascii-ja':
            # bash 自身の行の訳が 1 字ずつ `?` になり、英語の原文へ戻せない。道具の文だけを比べる。
            continue
        add(f'{label}[cdの失敗]', with_args('sub/p2.md'), stop=('prompt-dirname', None), swap=move('work/sub', 'work/gone'),
            setup=layout(files={'work/sub/p2.md': b'x\n'}), **kw)
        add(f'{label}[cdの失敗-名前]', with_args("q'é/p2.md"), stop=('prompt-dirname', None), swap=move("work/q'é", 'work/gone'),
            setup=layout(files={"work/q'é/p2.md": b'x\n'}), **kw)
        add(f'{label}[<の失敗]', D, stop=('date', None), swap=remove_file('p.md'), **kw)
        add(f'{label}[<の失敗-権限]', D, stop=('date', None), swap=mode_of('p.md', 0o000), **kw)
        for signal_name in ('TERM', 'INT'):
            add(f'{label}[868の間の{signal_name}]', with_args('p2.md'), stop=('prompt-dirname', signal_name),
                setup=layout(files={'work/p2.md': b'x\n'}), **kw)
        add(f'{label}[861のcdの失敗]', D, stop=('open-before', None), swap=move('work', 'work2'), **kw)
        add(f'{label}[printfの失敗]', D, stdout='devfull', **kw)
        add(f'{label}[境界]', VALID, **kw)
        add(f'{label}[長いプロンプト]', D, setup=layout(prompt=LONG), **kw)
    if listed:
        return
    scripts = b'#!/bin/sh\nshift 3\nexec "$@"\n'

    def tools(*names, plain=()):
        return layout(files={f'work/t/{n}': scripts for n in (*names, *plain)}, modes={f'work/t/{n}': 0o755 for n in names})
    exported = dict(EUC, TIMEOUT_BIN='outer')
    for label, setup, path in (('既定', None, '@OBS:/usr/bin:/bin'), ('相対の要素', tools('timeout'), 't:@OBS:/usr/bin:/bin'),
                               ('gtimeoutだけ', gtimeout_only(tools('gtimeout')), '@R/tools:t'),
                               ('実行権限なしのtimeout', gtimeout_only(tools('gtimeout', plain=('timeout',))), '@R/tools:t'),
                               ('どちらも無い', gtimeout_only(tools()), '@R/tools'),
                               ('実行権限なしだけ', gtimeout_only(tools(plain=('timeout', 'gtimeout'))), '@R/tools:t')):
        add(f'eucJP-TIMEOUT_BIN[{label}]', D, env=dict(exported, PATH=path), setup=setup, eucjp=True)
        add(f'eucJP-TIMEOUT_BIN[{label}]-相対のプロンプト', with_args('p2.md'), env=dict(exported, PATH=path), eucjp=True,
            setup=with_file(setup, 'work/p2.md'))


def folder_locales(add):
    """フォルダで配る形の地域設定の、入っている名前・別名・入っていない名前と、壊れたデータと、項目の数が合わないデータ。
    ふつうの `--dry-run` で、警告の行数を含む全部を比べる。"""
    listed = bash_text.alias_cases() + [(pairs, True) for pairs, _, _ in bash_text.broken_cases()]
    listed += [(pairs, True) for pairs in mismatched_pairs()]
    launches = set(json.loads(FOLDER_LAUNCHES.read_text(encoding='utf-8'))['labels'])
    seen = set()
    for pairs, folder in listed:
        label = folder_label(pairs, folder)
        if label not in seen:
            seen.add(label)
            add(f'フォルダ[{label}]', D, env={**({'LOCPATH': '@LOC-ALIAS'} if folder else {}), **dict(pairs)}, eucjp=label in launches)


PAIR = {'LOCPATH': '@LOC-PAIR', 'LANG': 'ja_JP.UTF-8'}
PAIR_TIMES = ('zh_CN.foo', 'zh_CN.CP936', 'zh_CN')     # LANG=ja_JP.UTF-8 と組む LC_TIME
PAIR_TOOL_CASES = ('mktempの失敗', 'mktempの失敗-空白と引用符の名', 'rmの失敗', 'rmの失敗-長いプロンプト', 'wcの失敗')


def pair_locales(add):
    """UTF-8 の ja_JP と zh_CN のフォルダだけの置き場で、道具の文と、`LC_ALL=zh_CN.foo` の全部の件。"""
    def tools_only(label, *args, **kw):
        if label.partition('[')[2][:-1] in PAIR_TOOL_CASES:
            add(label, *args, **kw)
    more_locales(tools_only, [(f'置き場2つ LC_TIME={name}', {**PAIR, 'LC_TIME': name}, False) for name in PAIR_TIMES])
    more_locales(add, [('置き場2つ LC_ALL=zh_CN.foo', {'LOCPATH': '@LOC-PAIR', 'LC_ALL': 'zh_CN.foo'}, True)])


# ---- 群「文字コード」 ----

CUTS = {'UTF-8': (b'\xe3', b'\xe3\x81', b'\xc3', b'\xf0\x9f'), 'EUC-JP': (b'\xa4', b'\x8f\xb0')}   # 途中で切れた字
HOST_FORMS = ((b'', b'\ncodex'), (b'x', b'\ncodex'), (b'other', b'\ncodex\nfoo'), (b'other\n', b'\ncodex'), (b'', b'\n', b'\ncodex'))
PLAIN_NAME = b'plain-name'
CODESET_REASON = '文字コードの群は、localedef で作る地域設定と基準の版の旧版で比べる(Mac で用意できない)'
CODESET_COUNTS = {'止まる': 63, '止まる+--log-file': 21, 'TCVN の使い方の誤り': TCVN_COUNT, 'ISO の 290・792 行': 56, 'ISO の普通の件': 30,
                  'HOST_CLI の切れた字': 30, 'HOST_CLI の普通の値': 92, 'ログの場所': 136, '変数の組': 40, '訳を道具に任せる': 9}
UNBOUND_CASES = (('ログの前', '想定外の失敗/390のdirname[-zz9]', 290), ('保護領域の後', '差し替え/prompt-dirname[プロンプトのフォルダを改名]', 290),
                 ('記録の途中', '差し替え/date[プロンプトを読めなく]', 290), ('置き場の実体', '差し替え/pin-cd-before:2[外のsymlinkへ]', 792))
VARIABLE_FORMS = (('LC_CTYPE=未導入 LANG', lambda name: {'LC_CTYPE': 'zz_ZZ.UTF-8', 'LANG': name}),
                  ('LC_ALL=未導入 LANG', lambda name: {'LC_ALL': 'zz_ZZ.UTF-8', 'LANG': name}),
                  ('LC_ALL=未導入 LC_CTYPE', lambda name: {'LC_ALL': 'zz_ZZ.UTF-8', 'LC_CTYPE': name}),
                  ('LANG=C LC_CTYPE', lambda name: {'LC_CTYPE': name, 'LANG': 'C'}),
                  ('LC_MESSAGES=未導入 LANG', lambda name: {'LC_MESSAGES': 'zz_ZZ.UTF-8', 'LANG': name}))


def cd_failure():
    """868 行の `cd` を失敗させる件(文に、引用の要る名前が出る)。"""
    return with_args("q'é/p2.md"), {'stop': ('prompt-dirname', None), 'swap': move("work/q'é", 'work/gone'),
                                    'setup': layout(files={"work/q'é/p2.md": b'x\n'})}


def after_cd(codeset):
    """`cd` に失敗した後は、899 行の想定外の失敗へ進む。3 を除く ISO-8859 系の旧版は、そこで 290 行に当たる。`cd` の文だけは、件の
    環境のままの旧版と同じことを確かめる。"""
    if codeset not in ISO_CODESETS or codeset == 'ISO-8859-3':
        return {}
    return {'like': {'LC_ALL': 'C'}, 'judge_old': judge_unbound(290), 'same_line': b': line 868: cd: '}


def group_codesets():
    cases = []

    def add(kind, label, args, env, **kw):
        cases.append(Case('文字コード', f'{kind}[{label}]', args, env=env, kind=kind, mac=False, mac_reason=CODESET_REASON, **kw))

    ready = {}
    for make in GROUPS:
        if make is not group_codesets:
            ready.update((case.name, case) for case in make())

    def again(kind, label, name, env, **kw):
        case = ready[name]
        cases.append(dataclasses.replace(case, group='文字コード', label=f'{kind}[{label}]', env={**(case.env or {}), **env}, kind=kind,
                                         mac=False, mac_reason=CODESET_REASON, **kw))

    unknown = ['--runner', 'gemini', '--prompt-file', P, '--cwd', W]
    for codeset, (_, code) in STOPPED_CODESETS.items():
        env = codeset_env(codeset)
        add('止まる', f'{codeset} --dry-run', D, env, fixed=codeset, judge_old=judge_stopped(code))
        add('止まる', f'{codeset} 付けない起動', VALID, env, fixed=codeset)
        add('止まる', f'{codeset} 使い方の誤り', unknown, env, soh=codeset == 'TCVN5712-1')
        add('止まる+--log-file', codeset, D + ['--log-file', 'a/b/x.md'], env, fixed=codeset)
    for name in codeset_cases()['TCVN5712-1 の使い方の誤り']:
        again('TCVN の使い方の誤り', name, name, codeset_env('TCVN5712-1'), soh=True, eucjp=True)
    cd_args, cd_more = cd_failure()
    for codeset in ISO_CODESETS:
        env = codeset_env(codeset)
        if codeset != 'ISO-8859-3':     # `・` と `。` の 1 バイト目が割り当ての無いバイトなので、旧版も変数の名前に含めない
            for label, name, line in UNBOUND_CASES:
                again('ISO の 290・792 行', f'{codeset} {label}', name, env, eucjp=True, like={'LC_ALL': 'C'}, judge_old=judge_unbound(line))
        add('ISO の普通の件', f'{codeset} --dry-run', D, env, eucjp=True)
        add('ISO の普通の件', f'{codeset} cdの失敗', cd_args, env, eucjp=True, **cd_more, **after_cd(codeset))
    host_cases(add)
    place_cases(add)
    for codeset in ('EUC-JP', 'UTF-8', 'ISO-8859-1', 'GB18030'):
        for index, (label, variables) in enumerate(VARIABLE_FORMS):
            env = {'LOCPATH': '@CS', **variables(CODESET_FOLDERS[codeset])}
            # LC_ALL が入っていなければ、旧版も Rust も C で進む。
            kw = {'fixed': codeset} if codeset == 'GB18030' and 'LC_ALL' not in env else {}
            # 道具の地域設定は、全部の種類が入っているときだけ C でなくなる。
            kw['eucjp'] = index == 3 and codeset not in ('UTF-8', 'GB18030')
            add('変数の組', f'{label}={codeset} --dry-run', D, env, **kw)
            add('変数の組', f'{label}={codeset} cdの失敗', cd_args, env, **kw, **cd_more, **(after_cd(codeset) if 'LC_ALL' not in env else {}))
    french = {'LC_MESSAGES': 'fr_FR.UTF-8', 'LC_CTYPE': 'C'}
    tools = ('dirname', 'basename', 'mktemp', 'rm', 'wc')
    for tool in PAIR_TOOL_CASES:
        again('訳を道具に任せる', tool, f'地域設定/C[{tool}]', {'LC_ALL': None, **french}, launches=tools)
    for value in ('-x', '--help', '--version'):
        add('訳を道具に任せる', f'--log-file {value}', D + ['--log-file', value], french, launches=tools)
    add('訳を道具に任せる', '--dry-run', D, french, launches=tools)
    return cases


def host_cases(add):
    """`DEV_WORKFLOW_HOST_CLI`(自分自身を起動しないための判定)。"""
    key = 'DEV_WORKFLOW_HOST_CLI'
    in_c = {'LC_ALL': 'C'}
    for codeset, cuts in CUTS.items():
        env, kw = codeset_env(codeset), {'eucjp': codeset == 'EUC-JP', 'like': in_c}
        for form, cut in ((form, cut) for form in HOST_FORMS for cut in cuts):
            value = cut.join(form)
            add('HOST_CLI の切れた字', f'{codeset} {value!r}', D, {**env, key: value}, judge_old=judge_host, **kw)
        for cut in cuts:
            value = b'codex' + cut
            add('HOST_CLI の普通の値', f'{codeset} {value!r}', D, {**env, key: value}, judge_old=judge_candidate, **kw)
    for codeset in ('UTF-8', 'ASCII', 'EUC-JP', *ISO_CODESETS):
        values = [b'codex', b'claude', b'claude\ncodex'] + ([] if codeset in CUTS else [b'\xe3\ncodex', b'codex\xe3'])
        for value in values:
            add('HOST_CLI の普通の値', f'{codeset} {value!r}', D, {**codeset_env(codeset), key: value}, eucjp=codeset not in ('UTF-8', 'ASCII'))


# ログの場所の件の障害: 名前 → (起動の前の配置, 止める地点, 差し替え, ほかの指定)。`{F}` は並びの在る階層までのパス、`{B}` は基点。
# 置き場は `{F}/m`、ログは `{F}/m/x.md`。
PLACE_CASES = {
    '障害なし': ({}, None, None),
    '途中がsymlink': ({'dirs': ('out',), 'links': {'{F}': '@R/out'}}, None, None),
    '末尾がsymlink': ({'dirs': ('out', '{F}'), 'links': {'{F}/m': '@R/out'}}, None, None),
    '途中が通常ファイル': ({'files': {'{F}': b'x'}}, None, None),
    '書けない': ({'dirs': ('{F}/m',), 'modes': {'{F}/m': 0o555}}, None, None),
    '同じ名前が在る': ({'files': {'{F}/m/x.md': b'old\n'}}, None, None),
    '保護領域との重なり': ({}, None, None),
    '許す場所の外': ({}, None, None),
    '基点に入れない': ({'dirs': ('{P}',)}, 'pin-cd-before', lambda place: mode_of(place['B'], 0o600)),
    '基点の実体が違う': ({'dirs': ('out', '{P}')}, 'pin-cd-before',
                 lambda place: swapped(move(place['B'], 'moved'), link(place['B'], '@R/out'))),
    '検査とmkdirの間にsymlink': ({'dirs': ('out', '{P}')}, 'pin-mkdir-before', lambda place: link(place['F'], '@R/out')),
    'pwdの前に差し替え': ({'dirs': ('{F}',)}, 'pin-pwd-before:{N}',
                  lambda place: swapped(move(place['F'], 'moved'), link(place['F'], '@R/moved'))),
    '開く直前に同じ名前': ({}, 'open-before', lambda place: write(f"{place['F']}/m/x.md")),
    '開いた物が通常ファイルでない': ({}, 'open-before', lambda place: link(f"{place['F']}/m/x.md", '/dev/null')),
    '開いた後に差し替え': ({'prompt': LONG}, 'date',
                  lambda place: swapped(move(f"{place['F']}/m/x.md", 'moved.md'), write(f"{place['F']}/m/x.md"))),
}


def expect_one_place(side, root, legacy):
    """文に出たログの場所・作ったファイル・開いたファイルが、同じ 1 つの値であること。"""
    lead = 'NOTE: ログ: '.encode()
    logs = [key for key, value in side.tree.items() if isinstance(value[2], bytes) and value[2].startswith(LOG_LEAD)]
    shown = [line[len(lead):] for line in side.stderr.split(b'\n') if line.startswith(lead)]
    if side.returncode != 0 or len(logs) != 1 or shown != [os.fsencode(root / logs[0])]:
        return [f'ログの場所が 1 つの値でない: 終了値 {side.returncode}・文 {shown!r}・ファイル {logs!r}']
    return []


def place_case(codeset, name, where, trouble):
    """ログの場所の 1 件。where は、並びを置く所('フォルダ': `--log-file` のフォルダ・'起動した場所': 相対の `--log-file` の基点)。"""
    text = os.fsdecode(name)
    base, parent = ('work', 'work/l') if where == 'フォルダ' else (f'c/{text}', f'c/{text}')
    folder = f'{parent}/{text if where == "フォルダ" else "l"}'
    place = {'B': base, 'P': parent, 'F': folder, 'N': len(Path(folder).relative_to(base).parts) + 1}

    def fill(value):
        for key, path in place.items():
            value = value.replace('{' + key + '}', str(path)) if isinstance(value, str) else value
        return value
    before, point, change = PLACE_CASES[trouble]
    more = {key: {fill(k): v for k, v in value.items()} if isinstance(value, dict) else
            tuple(fill(v) for v in value) if isinstance(value, tuple) else value for key, value in before.items()}
    env, cwd = codeset_env(codeset), W
    log = b'%s/m/x.md' % os.fsencode(str(Path(folder).relative_to(base)))
    if trouble == '許す場所の外':
        log = b'@R/o/%s/m/x.md' % name if where == 'フォルダ' else b'../o/m/x.md'
    if trouble == '保護領域との重なり':
        # 最初の候補は、ログの置き場の中(`--cwd` の下)なので使われない。
        env, cwd = {**env, 'XDG_STATE_HOME': b'@R/' + os.fsencode(folder)}, W if where == 'フォルダ' else '.'
    more['dirs'] = (base, *more.get('dirs', ()))
    return dict(args=with_args(cwd=cwd) + ['--log-file', log], env=env, cwd=base, setup=layout(**more), eucjp=codeset == 'EUC-JP',
                stop=(fill(point), None) if point else None, swap=change(place) if change else None,
                expect=expect_one_place if trouble == '障害なし' else None)


def place_cases(add):
    """`\\` と切れた字の並びを含むログの場所。旧版は終わらないことがあるので流さず、名前だけが普通の件と比べる。
    2 つの置き場所と 15 の障害の組は全部成り立つので、外した組は無い。"""
    for codeset, cuts in CUTS.items():
        for shape, lead in (('前に\\', b'\\'), ('前に無い', b'')):
            for where in ('フォルダ', '起動した場所'):
                for index, cut in enumerate(cuts):
                    name = lead + cut + b'\\'
                    # 障害との組は、文字コードごとに最初の切れた字で流す。
                    for trouble in PLACE_CASES if index == 0 else ('障害なし',):
                        twin = Case('文字コード', '普通の名前', **place_case(codeset, PLAIN_NAME, where, trouble))
                        made = place_case(codeset, name, where, trouble)
                        add('ログの場所', f'{codeset} {where} {shape} {cut.hex()} {trouble}', made.pop('args'), made.pop('env'), twin=twin,
                            hidden=name, **made)


def with_file(setup, name):
    def run(root):
        (setup or default_layout)(root)
        (root / name).write_bytes(b'x\n')
    return run


def gtimeout_only(setup):
    """timeout の無い PATH(@R/tools に、観測用の包みと、旧版が使うほかの道具だけを置く)。"""
    def run(root):
        setup(root)
        (root / 'tools').mkdir()
        for name in TOOL_NAMES + ('codex',):
            os.symlink(root / 'obs/bin' / name, root / 'tools' / name)
        for name in ('tr', 'cut', 'true', 'cat', 'sh'):
            os.symlink(real_tool(name), root / 'tools' / name)
    return run


GROUPS = (group_arguments, group_runner_model, group_prompt, group_cwd, group_timeouts, group_log_file,
          group_candidates, group_signals, group_faults, group_startup, group_locale, group_unexpected,
          group_state_dir, group_default_log, group_named_log, group_dry_run, group_length, group_judge,
          group_long_paths, group_swaps, group_codesets)


GLIBC_ZONES = ('TZのファイル[', 'TZDIR[', 'TZ[right/', 'TZ[不正-', 'TZ[大きな差]', 'TZ[月', 'TZ[週', 'TZ[曜日')


def missing_locale(case):
    """入っていない地域設定の `LC_ALL` で、260・263 行の警告を比べるケース(Mac の「地域設定」の群)。"""
    return case.group == '地域設定' and case.label.startswith('入っていない[')


# 入っていない地域設定の警告(errno の文が付かない形)。bash の版と C ライブラリに依らず、名前だけで決まる。
LOCALE_WARNING = re.compile(rb'^(?:bash|implement-agent\.sh: line [0-9]+): warning: setlocale: LC_ALL: cannot change locale \([^()]*\)$')


def static_mac_reason(case):
    """Mac で流さない理由(ケースの形から決まるもの)。無ければ None。"""
    if case.mac_reason:
        return case.mac_reason
    env = case.env or {}
    values = ' '.join(str(v) for v in env.values() if v is not None) + ' '.join(map(str, case.raw_env or ()))
    if (case.group == '地域設定' and not missing_locale(case)) or 'ja_JP' in values or 'ja' == env.get('LANGUAGE'):
        return '日本語の包みと GNU の地域設定(Mac で用意できない)'
    if case.eucjp or '@LOC' in values:
        return 'localedef で作る地域設定(Mac で用意できない)'
    if 'devfull' in (case.stdout, case.stderr):
        return '/dev/full が無い'
    if case.fsize_line is not None:
        return 'ログを RLIMIT_FSIZE で切る位置は根のパスの長さに依る(固定期待と照らせない)'
    if 'setgid' in case.label or any(f'mode[{mode}]' in case.label for mode in ('2755', '4755')):
        return 'setgid・setuid の付いたフォルダ(BSD は親の群を継ぎ、GNU の chmod は印を残す)'
    if case.legacy_env is not None or case.label.startswith(GLIBC_ZONES):
        return 'glibc に固有の時刻帯(right/・壊れたファイル・不正な書式)'
    if case.fsize is not None:
        return '書き込みの途中で切れる位置は glibc の stdio の溜め方に依る(基準の版)'
    if case.cwd == 'GONE':
        return '起動時に cwd が消えた起動の getcwd の文は glibc に依る(基準の版)'
    if case.stop and case.point in ('grep', 'dirname', 'basename'):
        return '罠の前の信号の時点は基準の bash で測った(基準の版)'
    if case.raw_env is not None:
        return '子の環境の表は基準の bash 5.2.21 で測った(基準の版)'
    if case.group == 'プロンプトのファイル' and any(word in case.label for word in ('NUL', '0x', '全角', '40000')):
        return 'GNU grep の NUL と 8 ビットの字の扱いに依る(Mac は BSD の grep)'
    if case.gnu_rm:
        return '保護領域の途中がフォルダでないとき、GNU の rm -f は成功し、BSD の rm -f は失敗する'
    if not case.mac and not missing_locale(case):
        return 'GNU の道具の文に依る(Mac は BSD の道具)'
    return None


BASH_LINE = 'bash 自身の行が出る(文は基準の bash 5.2.21 で決まる)'


def dynamic_mac_reason(case, old):
    """Linux の旧版の結果から決まる、Mac で流さない理由(基準の版の文が出るケース)。無ければ None。"""
    for line in normalize_old(old.stderr).split(b'\n'):
        if missing_locale(case) and LOCALE_WARNING.match(line):
            continue
        if line.startswith((FIXED_NAME + b': ', b'bash: ', b'shell-init: ', b'job-working-directory: ', b'pwd: ')):
            return BASH_LINE
        if line.startswith((b'dirname: ', b'basename: ', b'mktemp: ', b'rm: ', b'wc: ')):
            return 'GNU の道具の文が出る(Mac は BSD の道具)'
    if old.records.get('dirname') and last_value_any(old):
        return 'GNU の道具の文が出る(Mac は BSD の道具)'
    return None


def last_value_any(old):
    """旧版の dirname の値が `-` で始まる(GNU の選択肢の読み方に依る)。"""
    for record in old.records.get('dirname', []):
        argv = record.get('argv', [])
        if len(argv) > 1 and argv[1].startswith(b'-'):
            return True
    return False


def load_mac_list():
    if not MAC_UNPERFORMED.is_file():
        return {}
    return json.loads(MAC_UNPERFORMED.read_text(encoding='utf-8'))['cases']


def all_cases(scope):
    cases = []
    skipped = load_mac_list() if scope == 'mac' else {}
    for make in GROUPS:
        for case in make():
            if scope == 'mac' and (static_mac_reason(case) or case.name in skipped):
                continue
            cases.append(case)
    names = [case.name for case in cases]
    if scope == 'full':
        check_admitted(cases)
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        raise AssertionError(f'ケースの名前が重なる: {duplicates[:5]}')
    return cases


# ---- 道具の固定期待(390・391 行の dirname・basename。基準の容器の本物の道具で測り、Rust の単体テストが照らす) ----

TOOL_VALUES = ('a/b', '/', '//', 'a/', '-', '--', '-x', '-z', '-zf', '--help', '--he', '--h', '--version', '--vers',
               '--v', '--help=x', '--version=', '--zero', '--zz', '--=x', '-é', 'x\n', '-s', '-a', '--suffix',
               '--multiple', '--mu')
# 道具の設定ごとの、Rust の再現の入力(単体テストが ToolLocale::fixed へ渡す値。基準の容器の glibc の
# setlocale と gettext の選び方から決まる値)。codeset が UTF-8 でも ASCII でもない設定では、Rust は道具を起動する。
TOOL_SETTINGS = {
    'C': ({'LC_ALL': 'C'}, 'C', [], 'ANSI_X3.4-1968'),
    'C.UTF-8': ({'LC_ALL': 'C.UTF-8'}, 'C.UTF-8', [], 'UTF-8'),
    'ja': ({'LANG': 'ja_JP.UTF-8'}, 'ja_JP.UTF-8', ['ja_JP.UTF-8'], 'UTF-8'),
    'ascii-ja': ({'LANG': 'C', 'LC_MESSAGES': 'ja_JP.UTF-8'}, 'ja_JP.UTF-8', ['ja_JP.UTF-8'], 'ANSI_X3.4-1968'),
    # 翻訳ファイルの無い言語(xx。どの包みにも無い名前)の次に ja を使う形。
    'xx:ja': ({'LANG': 'ja_JP.UTF-8', 'LANGUAGE': 'xx:ja'}, 'ja_JP.UTF-8', ['xx', 'ja'], 'UTF-8'),
    'ja+C.UTF-8': ({'LC_ALL': 'C.UTF-8', 'LANGUAGE': 'ja'}, 'C.UTF-8', [], 'UTF-8'),
    'bad+ja': ({'LC_ALL': 'xx_YY.UTF-8', 'LANGUAGE': 'ja'}, 'C', [], 'ANSI_X3.4-1968'),
    'ja_JP.utf8': ({'LANG': 'ja_JP.utf8'}, 'ja_JP.utf8', ['ja_JP.utf8'], 'UTF-8'),
    # LOCPATH があると locale-archive を読まない。基準の容器の ja_JP.utf8 は保管庫にだけあるので C になる。
    'LOCPATH-ja': ({'LOCPATH': '@LOC', 'LANG': 'ja_JP.UTF-8'}, 'C', [], 'ANSI_X3.4-1968'),
    'en:ja': ({'LANG': 'ja_JP.UTF-8', 'LANGUAGE': 'en:ja'}, 'ja_JP.UTF-8', ['en', 'ja'], 'UTF-8'),
    'eucJP': ({'LOCPATH': '@LOC', 'LANG': 'ja_JP.eucJP'}, 'ja_JP.eucJP', ['ja_JP.eucJP'], 'EUC-JP'),
}
TOOL_FIXTURE = FIXTURES / 'tool_outputs.json'
TOOLS_RS = ROOT / 'native/crates/cli/src/commands/implement_agent/tools.rs'


def rust_byte_literals(path):
    """Rust のソースの `b"…"` の字面(`\\n`・`\\"`・`\\\\`・`\\'` を戻したもの)。訳を引く msgid の候補。"""
    text = Path(path).read_text(encoding='utf-8')
    out = set()
    for found in re.finditer(r'b"((?:[^"\\]|\\.)*)"', text):
        raw = found.group(1)
        value = raw.replace('\\\\', '\x00').replace('\\n', '\n').replace('\\"', '"').replace("\\'", "'")
        out.add(value.replace('\x00', '\\').encode('utf-8'))
    return out


def measure_tools(root):
    """本物の dirname・basename を、設定と値ごとに流した結果(固定期待の中身)。"""
    cases = []
    for tool in ('dirname', 'basename'):
        for label, (env, _, _, _) in TOOL_SETTINGS.items():
            entries = {'PATH': '/usr/bin:/bin'}
            entries.update({k: expand(v, root).decode() for k, v in env.items()})
            for value in TOOL_VALUES:
                real = subprocess.run([tool, value], executable=TOOLS.real[tool], capture_output=True, env=entries,
                                      timeout=60)
                cases.append({'tool': tool, 'setting': label, 'value': value.encode().hex(),
                              'stdout': real.stdout.hex(), 'stderr': real.stderr.hex(), 'status': real.returncode})
    return cases


def write_tool_fixture(root, path):
    """基準の容器で測った道具の結果と、Rust が引く msgid の日本語の訳(coreutils.mo・libc.mo)を固定期待に書く。"""
    wanted = rust_byte_literals(TOOLS_RS)
    catalogs = {}
    for domain in ('coreutils', 'libc'):
        table = read_mo(find_mo(domain))
        catalogs[domain] = sorted([k.hex(), v.hex()] for k, v in table.items() if k in wanted)
    data = {
        'about': '390・391 行の dirname・basename の固定期待(基準の容器の GNU coreutils 9.4・glibc 2.39・language-pack-ja '
                 'で測った)。Rust の単体テストが、catalogs から作った翻訳ファイルと settings の値で再現を照らす。'
                 '範囲 full の比較器は、本物の道具をもう一度流して cases が今も出ることを確かめる',
        'catalogs': catalogs,
        'settings': {label: {'env': env, 'messages': messages, 'languages': languages, 'codeset': codeset}
                     for label, (env, messages, languages, codeset) in TOOL_SETTINGS.items()},
        'cases': measure_tools(root),
    }
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    return len(data['cases'])


def run_tool_stage(root):
    """(照らした件数, 問題の一覧)。本物の道具をもう一度流し、固定期待の結果が今も出ることを確かめる。"""
    fixed = json.loads(TOOL_FIXTURE.read_text(encoding='utf-8'))
    problems = []
    settings = {label: {'env': env, 'messages': messages, 'languages': languages, 'codeset': codeset}
                for label, (env, messages, languages, codeset) in TOOL_SETTINGS.items()}
    if fixed['settings'] != settings:
        problems.append('道具の固定期待: 設定の表が比較器の表と違う(固定期待を作り直す)')
    wanted = rust_byte_literals(TOOLS_RS)
    for domain in ('coreutils', 'libc'):
        table = read_mo(find_mo(domain))
        now = sorted([k.hex(), v.hex()] for k, v in table.items() if k in wanted)
        if fixed['catalogs'][domain] != now:
            problems.append(f'道具の固定期待: {domain}.mo の訳が今の翻訳ファイルと違う(固定期待を作り直す)')
    measured = measure_tools(root)
    if measured != fixed['cases']:
        changed = [f"{m['tool']}/{m['setting']}[{bytes.fromhex(m['value'])!r}]"
                   for m, f in zip(measured, fixed['cases']) if m != f]
        problems.append(f'道具の固定期待: 本物の道具の結果が固定期待と違う({len(measured)} 件・固定 '
                        f'{len(fixed["cases"])} 件・違う {changed[:5]})')
    return len(measured), problems


# ---- 流し方 ----

def work_root():
    base = os.environ.get('R4X1_WORK') or os.environ.get('RUNNER_TEMP') or None
    root = Path(tempfile.mkdtemp(prefix='r4x1-', dir=base)).resolve()
    try:
        check_root(root)
    except AssertionError:
        root.rmdir()
        raise
    return root


def check_root(root):
    """比較の根は `/tmp` と `TMPDIR` の外に置く(旧版が、その下の保護領域の候補を全部飛ばすため)。"""
    root = Path(root).resolve()
    for name in ('/tmp', os.environ.get('TMPDIR') or '/tmp'):
        parent = Path(name).resolve()
        if root == parent or parent in root.parents:
            raise AssertionError(f'比較の根 {root} が {name} の下にある(R4X1_WORK で外のフォルダを指定する)')


MAC_REASONS = {}
# 範囲 full の流しで集める、範囲 mac のケースの旧版の結果(Mac の固定期待の形の dict か、入れない理由の文字列)。
MAC_OLD = {}
MAC_SCOPE_NAMES = set()


# ---- Mac の固定期待(旧版を流さない Mac。S3I-A の mac_fixed.json と同じ扱い) ----
#
# 基準の容器の範囲 full で旧版を流した結果から作る(Rust の出力は使わない)。範囲 mac のケースを、固定期待に入れる
# ケースと、入れない理由を付けたケースに分ける。`--mac-old-bash` を渡さない Mac では、Rust の結果をこの固定期待と、旧版との比較と
# 同じ置き換えの規則(compare_sides)で比べる。入れない理由は、Mac の未実施として名前と理由を出す。

ROOT_MARK = b'@ROOT@'
OUTSIDE_MARK = b'@TMP@'
OLD_MARK = b'@OLD@'


def to_fixed_text(data, root):
    data = (data.replace(str(root).encode(), ROOT_MARK).replace(os.fsencode(outside_of(root)), OUTSIDE_MARK)
            .replace(str(OLD).encode(), OLD_MARK))
    return data.decode('utf-8', 'surrogateescape')


def from_fixed_text(text, root):
    data = text.encode('utf-8', 'surrogateescape')
    return (data.replace(ROOT_MARK, str(root).encode()).replace(OUTSIDE_MARK, os.fsencode(outside_of(root)))
            .replace(OLD_MARK, str(OLD).encode()))


FIXED_TOOLS = ('grep', 'dirname', 'basename')


def mac_fixed_entry(case, root, old, errno=False, known=()):
    """旧版の結果を Mac の固定期待の形にする。入れないときは理由の文字列を返す。

    旧版が起動した道具は、Rust が起動しない形(Rust が同じ結果を中で作る形)だけを認める: 352 行の grep は
    `-` で始まらないパス(C の地域設定の `[^[:space:]]` の有無は GNU と BSD の grep で同じ。範囲 mac は NUL と
    8 ビットの字のケースを外してある)、390・391 行の dirname・basename は `-` と `//` で始まらない値(POSIX が
    結果を決めている。`//` で始まる値は処理系が決める)。errno は、errno の文を含んでよいか(MAC_LOCALES の
    `cd` の失敗の 2 件だけ。Mac の実測と差は `MAC_LOCALES` に書いた)。"""
    if old.timed_out:
        return '旧版が時間切れになった'
    unknown = sorted(set(old.records) - set(TOOL_NAMES) - {'codex'})
    if unknown:
        return f'旧版が {"・".join(unknown)} を起動した(この区間では起きない形)'
    prompt = last_value(case.args, b'--prompt-file') or b''
    if old.records.get('grep') and prompt.startswith(b'-'):
        return ('Rust も grep を起動する(Mac の BSD の grep の結果と起動の記録を、Linux の GNU の grep の旧版と'
                '照らせない)')
    for tool in ('dirname', 'basename'):
        for record in old.records.get(tool, []):
            value = record['argv'][1] if len(record['argv']) > 1 else b''
            if value.startswith((b'-', b'//')):
                return f'{tool} の値が - か // で始まる(GNU と Mac の BSD の {tool} で結果が違いうる)'
    if needs_reference(case, old):
        return '途中で切れる出力の期待に、故障の無い旧版の結果が要る'
    if old.masked.problems:
        return f'旧版の結果を伏せられない: {old.masked.problems[:2]}'
    before, after = old.masked.initial, old.masked.tree
    changes = {key: list(after[key]) if key in after else None
               for key in sorted(set(before) | set(after)) if before.get(key) != after.get(key)}
    for data in (old.stdout, old.stderr):
        for text in known:     # Mac の実機でも同じ字面だと測った文
            data = data.replace(text, b'')
        if not errno and ERRNO_TEXT.search(data):
            return 'C ライブラリの errno の文が出る(glibc と Mac の libSystem で文が違いうる)'
    code = old.returncode
    records = {}
    for tool in FIXED_TOOLS:
        for record in old.records.get(tool, []):
            records.setdefault(tool, []).append({
                'argv': [to_fixed_text(a, root) for a in record['argv']],
                'parent': 'old' if int(record.get('ppid', b'0')) == old.pid else 'other'})
    return {'returncode': code if code >= 0 else signal.Signals(-code).name,
            'stdout': to_fixed_text(old.masked.stdout, root), 'stderr': to_fixed_text(old.masked.stderr, root),
            'records': records, 'marks': list(old.marks), 'boundary': old.at_boundary, 'tree': changes}


FIXED_PID = 1   # 固定期待から作る旧版の側の pid(記録の親が旧版かを、この値で表す)


def side_from_fixed(entry, root, rust):
    """固定期待から旧版の側を作る。木は、Rust の起動前の木に、旧版が変えたエントリ(伏せた後の値)を当てたもの。

    symlink は旧版も Rust も作らず、比較器だけが作る。その mode は機械で違うので、固定期待の値(Linux の 0777)を、
    この機械で比較器が作る symlink の mode に替える。比べるのは今までどおり mode も含む。"""
    code = entry['returncode']
    code = code if isinstance(code, int) else -int(getattr(signal, code))
    records = {tool: [{'argv': [from_fixed_text(a, root) for a in item['argv']],
                       'ppid': str(FIXED_PID if item['parent'] == 'old' else 0).encode(), 'pid': b'0'}
                      for item in items]
               for tool, items in entry['records'].items()}
    tree = dict(rust.masked.initial)
    for key, value in entry['tree'].items():
        if value is None:
            tree.pop(key, None)
        else:
            kind, mode, content = value
            if kind == 'symlink':
                if mode != FIXED_LINK_MODE:
                    raise Mismatch(f'Mac の固定期待の symlink の mode が 0777 でない: {key} が {mode:04o}')
                mode = made_link_mode()
            tree[key] = (kind, mode, content)
    out, err = (from_fixed_text(entry[name], root) for name in ('stdout', 'stderr'))
    masked = Masked(out, err, tree, dict(rust.masked.initial), [], [])
    return Side(code, out, err, {}, records, list(entry['marks']), FIXED_PID, False, {}, entry['boundary'], masked=masked)


def mac_fixed_now(names):
    """範囲 full の流しで集めた結果から作った、今の Mac の固定期待(範囲 mac のケースだけ)。"""
    cases = {n: e for n, e in sorted(MAC_OLD.items()) if n in names and isinstance(e, dict)}
    unperformed = {n: e for n, e in sorted(MAC_OLD.items()) if n in names and isinstance(e, str)}
    return {'about': '旧版を流さない Mac で、Rust と比べる旧版の結果(基準の容器の範囲 full で旧版を流して作る。'
                     'Rust の出力は使わない)。unperformed は範囲 mac のうち固定期待に入れないケースと理由',
            'cases': cases, 'unperformed': unperformed}


def check_mac_fixed(names, groups):
    """範囲 full: 今の旧版の結果から作った Mac の固定期待が、固定したファイルと同じこと。群ごとに 1 件以上。"""
    problems = []
    missing = sorted(set(names) - set(MAC_OLD))
    if missing:
        problems.append(f'範囲 mac のケースの旧版の結果を集められない: {missing[:4]}')
    now = mac_fixed_now(names)
    fixed = json.loads(MAC_FIXED.read_text(encoding='utf-8')) if MAC_FIXED.is_file() else {}
    for key in ('cases', 'unperformed'):
        if fixed.get(key) != now[key]:
            changed = sorted(set(fixed.get(key, {})) ^ set(now[key]) |
                             {n for n in now[key] if fixed.get(key, {}).get(n) != now[key][n]})
            problems.append(f'Mac の固定期待({key})が今の旧版の結果と違う: {changed[:4]}')
    for group in sorted(set(groups.values())):
        if not any(groups[n] == group for n in now['cases']):
            problems.append(f'Mac の固定期待に、群 {group} のケースが 1 件も無い')
    return problems


def check_inherited(boundaries):
    """境界に届いたケースの名前が、R4X-3 の比較器へ引き継ぐ一覧と同じこと(どちらの比較器からも漏れない)。"""
    now = sorted(name for names in boundaries.values() for name in names)
    fixed = json.loads(INHERITED.read_text(encoding='utf-8'))['cases']
    if now == fixed:
        return []
    return [f'境界に届いたケース({len(now)} 件)が、R4X-3 の比較器へ引き継ぐ一覧({len(fixed)} 件)と違う: '
            f'{sorted(set(now) ^ set(fixed))[:4]}']


# ---- Mac の地域設定(実測から作る固定期待) ----
#
# Mac の旧版は、地域設定の選び方が Linux と違う(管理担当の決定 2026-12-27。#567 の質問15 の 1・2)。出どころは、Mac x86_64
# (macOS 15.8.3。Actions の run 51993153113)で、組んだ bash 5.2.21 を約 150 通りの変数の組で流した実測の表(Homebrew の 5.3.20 も同じ)。
# 期待は、基準の容器で旧版を流した 3 つの型(mac_locale_fixed.json)に、実測した警告の行を当てて作る(Rust の出力は使わない)。
#
# (変数, 型, 警告に出る名前)。警告の末尾は ENOENT の文(実測)。
MAC_LOCALES = (
    ({'LC_ALL': 'en_US.UTF-8'}, '警告なし', None), ({'LC_ALL': 'ja_JP.UTF-8'}, '警告なし', None), ({'LC_ALL': 'en_US'}, '警告なし', None),
    ({'LC_ALL': 'C.UTF-8'}, '警告なし', None), ({'LC_ALL': 'UTF-8'}, '警告', 'UTF-8'), ({'LC_ALL': 'xx_YY'}, '警告', 'xx_YY'),
    ({'LC_ALL': 'xx_YY.UTF-8'}, '警告', 'xx_YY.UTF-8'), ({'LC_ALL': 'C'}, '警告なし', None), ({'LC_ALL': ''}, '警告なし', None),
    # 変数が無いときと、入っていない LANG だけのとき、旧版は UTF-8 を選ぶ(実測)。cd の失敗の文は、小さい台本で、入れないフォルダを
    # 使って測った(2026-12-27)。LANG=xx_YY は 5.2.21 と Homebrew の 5.3.20、変数なしは 5.3.20 で、名前がそのまま出た。変数なしの
    # 5.2.21 だけは、fork した子が CoreFoundation の警告を出し、cd の文が出なかった(旧版の異常終了と推測し、差として認めた。Rust は文を出す)。
    # 868 行そのものと、ここで使う「無いフォルダ」の errno の文は、Mac の旧版では未確認。
    ({}, 'cdの失敗-UTF-8', None), ({'LANG': 'xx_YY'}, 'cdの失敗-UTF-8', None),
)
MAC_LOCALE_ENV = {'警告なし': {'LC_ALL': 'C'}, '警告': {'LC_ALL': 'xx_YY.UTF-8'}, 'cdの失敗-UTF-8': {'LC_ALL': 'C.UTF-8'}}   # 型を作るときの変数
MAC_LOCALE_SIMULATED = ('', 'C', 'C.UTF-8', 'UTF-8', 'xx_YY', 'xx_YY.UTF-8')   # Linux でも同じ選び方になる LC_ALL(模擬で流す)
WARNING_LINE = re.compile(r'(?m)^((?:bash|@OLD@: line [0-9]+): warning: setlocale: LC_ALL: cannot change locale )\(([^()\n]*)\)$')


def mac_warnings(entry, name=None, errno=True):
    """固定期待の警告の行の名前を替え、Mac の旧版の末尾(errno の文)を足す。"""
    tail = ': No such file or directory' if errno else ''
    return dict(entry, stderr=WARNING_LINE.sub(lambda m: f'{m[1]}({m[2] if name is None else name}){tail}', entry['stderr']))


def mac_locale_case(shape, env, label):
    if shape.startswith('cdの失敗'):
        return Case('地域設定', label, with_args("q'é/p2.md"), env=env, stop=('prompt-dirname', None), swap=move("work/q'é", 'work/gone'),
                    setup=layout(files={"work/q'é/p2.md": b'x\n'}))
    return Case('地域設定', label, D, env=env)


def mac_locale_cases(simulated=False):
    """Mac だけで流すケースと、固定期待の作り方: [(ケース, 型, 警告に出る名前)]。"""
    return [(mac_locale_case(shape, env, f'Macの実測[{" ".join(f"{k}={v}" for k, v in env.items()) or "変数なし"}]'), shape, name)
            for env, shape, name in MAC_LOCALES if not simulated or env.get('LC_ALL') in MAC_LOCALE_SIMULATED]


def mac_locale_shapes(root):
    """基準の容器の旧版で、固定期待の 3 つの型を作る。"""
    shapes = {}
    for index, (shape, env) in enumerate(MAC_LOCALE_ENV.items()):
        case, base = mac_locale_case(shape, env, f'型[{shape}]'), root / 'mac-locale' / f'c{index}'
        try:
            old = run_side(case, base, legacy=True)
            old.masked = mask_side(case, base, old)
            entry = mac_fixed_entry(case, base, old, errno=shape.startswith('cdの失敗'))
        finally:
            remove_root(base)
        if isinstance(entry, str):
            raise AssertionError(f'Mac の地域設定の型 {shape} を作れない: {entry}')
        shapes[shape] = entry
    return shapes


def mac_locale_text(shapes):
    return json.dumps({'about': 'Mac の地域設定の件の固定期待の型(基準の容器で旧版を流して作る。Rust の出力は使わない)。警告の名前と末尾は、'
                                'Mac の実測に合わせて比較器が当てる', 'shapes': shapes}, ensure_ascii=True, indent=1) + '\n'


def run_mac_locale_stage(root):
    """範囲 full: 今の旧版から作った型が、固定したファイルと同じこと。"""
    shapes = mac_locale_shapes(root)
    same = MAC_LOCALE_FIXED.is_file() and MAC_LOCALE_FIXED.read_text(encoding='utf-8') == mac_locale_text(shapes)
    return len(shapes), [] if same else ['Mac の地域設定の型が、今の旧版の結果と違う']


def mac_locale_entries(cases, shapes, errno=True):
    """ケースの名前 → 固定期待。"""
    return {case.name: mac_warnings(shapes[shape], name, errno) for case, shape, name in cases}


# ---- Mac の実機で旧版と比べる(`--mac-old-bash`) ----
#
# Mac の標準の `rm` は、umask が自分の読み取りを禁じるとき、旧版が作った空の一時フォルダを消せない(Linux の GNU の `rm` は消せる)。
# 決まった 12 件の名前だけ、旧版だけの差を mac_rm_cases.json のとおりに照らす。umask の値では決めない。一覧と 1 つでも違えば不合格。

MAC_RM_CASES = FIXTURES / 'mac_rm_cases.json'
MAC_DIFFERENCES = {}   # この回で認める差: 件の名前 → 一覧の値(`--mac-old-bash` だけの回のほかでは空)
MAC_DIRECT_LOCALE = 'LC_ALL=C'
CC_WARNING = re.compile(rb'(?m)^(?:bash|implement-agent\.sh: line ([0-9]+)): warning: setlocale: LC_ALL: cannot change locale '
                        rb'\(C/C\)(?:: [^\n]*)?\n')


def mac_direct_reason(case):
    """`LC_ALL=C` を足して旧版と比べない理由(無ければ None)。"""
    if case.raw_env is not None:
        return '環境の全部を件が決めるので、LC_ALL=C を足せない'
    if any(name in (case.env or {}) for name in ('LANG', 'LANGUAGE', 'LC_ALL', 'LC_CTYPE', 'LC_MESSAGES', 'LOCPATH', 'LC_TIME', 'TZ')):
        return '地域設定か時刻帯を件が決める'
    if case.fsize is not None or case.fsize_line is not None or case.group == '長さ':
        return '出力の長さの上限を件が決める'
    if case.stdout != 'file' or case.stderr != 'file':
        return '出力先がファイルでない'
    if case.waits is not None or case.repeat != 1:
        return '信号の時点を揃える件'
    return None


def with_locale(case, label, env):
    """地域設定を足した件。LC_ALL=C のほかは、名前に地域設定を付ける。"""
    name = case.label if label == MAC_DIRECT_LOCALE else f'{case.label} <{label}>'
    return dataclasses.replace(case, label=name, env={**(case.env or {}), **env})


def mac_direct_cases(cases, rm=None):
    """(流す件, 認める差, 流さない件と理由, 問題)。`--mac-rm` の回は LC_ALL=C だけを流し、差を認めない。"""
    reasons = {case.name: mac_direct_reason(case) for case in cases}
    skipped = {name: reason for name, reason in reasons.items() if reason}
    listed = json.loads(MAC_RM_CASES.read_text(encoding='utf-8'))
    locales = listed['environments']
    chosen = [with_locale(case, MAC_DIRECT_LOCALE, locales[MAC_DIRECT_LOCALE]) for case in cases if not reasons[case.name]]
    if rm:
        return chosen, {}, skipped, []
    by_name = {case.name: case for case in cases if not reasons[case.name]}
    problems = [f'Mac で認める差の一覧の件が、流す件に無い: {name}' for name in listed['cases'] if name not in by_name]
    entries = {}
    for name, forms in listed['cases'].items():
        if set(forms) != set(locales):
            problems.append(f'Mac で認める差の一覧の地域設定が揃っていない: {name}')
        for label, entry in forms.items():
            if name not in by_name or label not in locales:
                continue
            case = with_locale(by_name[name], label, locales[label])
            entries[case.name] = entry
            if label != MAC_DIRECT_LOCALE:
                chosen.append(case)
    return chosen, entries, skipped, problems


def mac_difference_problems(entry, case, root, old, rust):
    """旧版だけの差が一覧とちょうど同じことを確かめ、その差を除いた残りの全部を、ふつうの件と同じに比べる。"""
    if old.timed_out or rust.timed_out:
        return compare_sides(case, root, old, rust)
    for side in (old, rust):
        if side.masked is None:
            side.masked = mask_side(case, root, side)
    problems = []
    if (old.returncode, rust.returncode) != (entry['old'], entry['rust']):
        problems.append(f'終了値が一覧と違う: 一覧 旧版 {entry["old"]}・Rust {entry["rust"]} / 旧版 {old.returncode}・Rust {rust.returncode}')
    stderr, tail = old.masked.stderr, from_fixed_text(entry['stderr'], root)
    if not stderr.endswith(tail):
        problems.append(f'旧版の標準エラーの末尾が一覧と違う: 一覧 {tail!r}・旧版 {stderr[-len(tail) - 80:]!r}')
    warnings = [int(line) if line else None for line in CC_WARNING.findall(rust.masked.stderr)]
    if warnings != entry['warnings']:
        problems.append(f'Rust だけの警告の行が一覧と違う: 一覧 {entry["warnings"]}・Rust {warnings}')
    tree, folder = dict(old.masked.tree), entry['folder']
    left = tree.pop(folder, None)
    if left != ('directory', entry['mode'], None):
        problems.append(f'旧版だけに残るフォルダが一覧と違う: 一覧 {folder}(mode {entry["mode"]:o})・旧版 {left!r}')
    if any('/implement-<state>' in key for key in rust.masked.tree):
        problems.append('Rust の一時フォルダが残った')
    if entry['log']:
        path, line = entry['log'][0], entry['log'][1].encode()
        text = (old.masked.texts or {}).get(path, b'')
        if not text.endswith(line):
            problems.append(f'旧版のログの末尾が一覧と違う: {path}: 一覧 {line!r}・旧版 {text[-len(line) - 80:]!r}')
        else:
            tree[path] = (*tree[path][:2], sha256_bytes(text[:-len(line)]))
    # Rust が消したのは、自分の一時フォルダだけ: 流す前に在った物は、流した後も全部在り、種類・mode・中身が同じ。
    problems += [f'流す前に在った物を、Rust が変えたか消した: {key}' for key, value in rust.masked.initial.items()
                 if rust.masked.tree.get(key) != value]
    if problems:
        return problems
    plain = dataclasses.replace(old, returncode=rust.returncode,
                                masked=dataclasses.replace(old.masked, stderr=stderr[:-len(tail)], tree=tree))
    shown = rust.masked.stderr
    if entry['warnings']:
        shown = CC_WARNING.sub(b'', shown)
    return compare_sides(case, root, plain, dataclasses.replace(rust, masked=dataclasses.replace(rust.masked, stderr=shown)))


def run_mac_fixed(cases, root, jobs):
    """旧版を流さない Mac: Rust の結果を、Mac の固定期待と比べる。(比べたケース, 結果, 境界, 問題, 未実施)。"""
    fixed = json.loads(MAC_FIXED.read_text(encoding='utf-8'))
    entries, skipped = fixed['cases'], fixed['unperformed']
    names = {case.name for case in cases}
    problems = []
    if set(entries) & set(skipped) or set(entries) | set(skipped) != names:
        outside = sorted(names - set(entries) - set(skipped))
        extra = sorted((set(entries) | set(skipped)) - names)
        problems.append(f'Mac の固定期待の一覧が範囲 mac のケースと違う(固定期待に無い {outside[:4]}・範囲 mac に無い '
                        f'{extra[:4]})')
    chosen = [case for case in cases if case.name in entries]
    if sys.platform == 'darwin':
        # Mac の旧版の警告は、末尾に errno の文が付く(実測)。
        entries = {**entries, **{case.name: mac_warnings(entries[case.name]) for case in chosen if missing_locale(case)}}
    results, boundaries = compare_fixed(chosen, entries, root / 'mac', jobs)
    unperformed = [f'{name}: {reason}' for name, reason in sorted(skipped.items()) if name in names]
    return chosen, results, boundaries, problems, unperformed


def compare_fixed(chosen, entries, folder, jobs):
    """Rust の結果を、固定期待(ケースの名前 → 期待)と比べる。(結果, 境界)。"""
    results = {}
    boundaries = {}
    lock = threading.Lock()

    def one(item):
        index, case = item
        base = folder / f'c{index}'
        try:
            rust = run_side(case, base, legacy=False)
            old = side_from_fixed(entries[case.name], base, rust)
            found = compare_sides(case, base, old, rust)
            hit = rust.at_boundary
        except Mismatch as error:
            found, hit = [str(error)], False
        except Exception:  # noqa: BLE001  比較器の誤りもケースの不合格として出す
            found, hit = [f'比較器の例外: {traceback.format_exc()[-1500:]}'], False
        finally:
            remove_root(base)
        with lock:
            results[case.name] = found
            if hit:
                boundaries.setdefault(case.group, []).append(case.name)

    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        list(pool.map(one, enumerate(chosen)))
    return results, boundaries


def run_cases(cases, root, jobs):
    results = {}
    boundaries = {}
    lock = threading.Lock()

    def one(item):
        index, case = item
        found = []
        hit = False
        reason = None
        entry = None
        for attempt in range(case.repeat):
            case_root = root / 'cases' / f'c{index}'
            problems, boundary, sides = run_case(case, case_root)
            found += problems
            hit = hit or boundary
            # 回ごとに集め、最初の空でない値を採る。
            reason = reason or static_mac_reason(case) or (dynamic_mac_reason(case, sides[0]) if sides else None)
            if entry is None and case.name in MAC_SCOPE_NAMES:
                entry = mac_fixed_entry(case, case_root, sides[0]) if sides else '旧版の結果を取れない'
        with lock:
            if entry is not None:
                MAC_OLD[case.name] = entry
            results[case.name] = found
            if reason:
                MAC_REASONS[case.name] = reason
            if hit:
                boundaries.setdefault(case.group, []).append(case.name)
        return case

    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        list(pool.map(one, enumerate(cases)))
    return results, boundaries


def main(argv=None):
    global FIXTURE, TOOLS, BASH, BACK, EUCJP, ALIASES, LINUX, SYSTEM, MAC_SCOPE_NAMES, MAC_DIFFERENCES
    parser = argparse.ArgumentParser()
    parser.add_argument('--fixture', required=True)
    parser.add_argument('--scope', choices=('full', 'mac'))
    parser.add_argument('--groups', help='開発用: 指定した群だけを流す(合格に数えない。終了値 3)')
    parser.add_argument('--case', help='開発用: 名前にこの字を含むケースだけを流す(合格に数えない。終了値 3)')
    parser.add_argument('-j', type=int, default=os.cpu_count() or 4)
    parser.add_argument('--write-closed-fds', help='開発用: 起動時に閉じた fd の固定期待を書く(合格に数えない)')
    parser.add_argument('--write-case-lists', help='開発用: ケースの一覧の固定を書く(合格に数えない)')
    parser.add_argument('--stability', type=int, default=3, help='止め所の揺れの測定で旧版を流す回数')
    parser.add_argument('--write-mac-list', help='開発用: Mac で流さないケースの一覧を書く(合格に数えない)')
    parser.add_argument('--write-tool-fixture', help='開発用: 道具の固定期待(tool_outputs.json)を書く(合格に数えない)')
    parser.add_argument('--write-inherited', help='開発用: R4X-3 の比較器へ引き継ぐ一覧を書く(合格に数えない)')
    parser.add_argument('--write-mac-fixed', help='開発用: Mac の固定期待(mac_fixed.json)を書く(範囲 full の旧版から。'
                                                  '合格に数えない)')
    parser.add_argument('--write-mac-locale-fixed', help='開発用: Mac の地域設定の型(mac_locale_fixed.json)を書く(基準の容器の旧版から。'
                                                         '合格に数えない)')
    parser.add_argument('--mac-old-bash', help='Mac の実機で、LC_ALL=C の件を旧版と比べるときの bash 5.2.21 の絶対パス。無ければ、'
                                               'Mac ではいつも固定の期待と比べる')
    parser.add_argument('--mac-rm', help='--mac-old-bash の回で、旧版が起動する rm を替えるときの絶対パス(差を 1 件も認めない)')
    args = parser.parse_args(argv)
    if args.mac_rm is not None and args.mac_old_bash is None:
        parser.error('--mac-rm は、--mac-old-bash と一緒に渡す')
    if args.mac_old_bash is not None:
        if SIMULATE_MAC or (args.scope or ('full' if LINUX else 'mac')) != 'mac':
            parser.error('--mac-old-bash は、範囲 mac だけに使う(模擬では使わない)')
        try:
            mac_program('--mac-old-bash', args.mac_old_bash, bash=True)
            if args.mac_rm is not None:
                mac_program('--mac-rm', args.mac_rm)
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            parser.error(str(error))
    if SIMULATE_MAC:
        # Linux で、旧版を流さない Mac の流れ(範囲 mac・Mac の固定期待との比較)を確かめる。
        if args.scope == 'full' or not sys.platform.startswith('linux'):
            raise ValueError('R4X1_SIMULATE_MAC=1 は Linux で、範囲 mac だけに使う')
        LINUX, SYSTEM = False, 'darwin'
        print(f'{PREFIX}: Mac の経路の模擬(R4X1_SIMULATE_MAC=1)です。旧版を流さない Mac として流します。'
              'Linux の合格でも、Mac の実機の確認でもありません', flush=True)
    if sys.version_info[:2] != (3, 10) or os.geteuid() == 0:
        raise ValueError('R4X-1・R4X-2 の比較は Python 3.10 系・root 以外で実行してください')
    FIXTURE = fixture_path(args.fixture)
    os.umask(0o022)   # ケースの配置と起動の mode を機械の設定に依らせない
    scope = args.scope or ('full' if LINUX else 'mac')
    # 比較の入力に使わない環境変数は、ケースの環境を一から作るので渡らない。受け継いだ環境にあった名前を記録する。
    names, prefixes = excluded_env()
    inherited = sorted(n for n in os.environ if n in names or n.startswith(prefixes))
    print(f'{PREFIX}: 比較の入力に使わない環境変数のうち、受け継いだ環境にあって外した名前: {inherited or "なし"}', flush=True)
    started = time.monotonic()
    BASH = args.mac_old_bash or (None if SYSTEM == 'darwin' else find_bash())
    check_sources()
    excluded_env()
    unperformed = []
    problems = []
    if scope == 'full':
        missing = baseline()
        if missing:
            raise AssertionError(f'基準の版と違う道具がある(版に依る欄を比べられない): {missing}')
        pack = language_pack()
        for domain in ('bash', 'coreutils', 'libc'):
            if domain not in pack:
                raise AssertionError(f'日本語の翻訳ファイル {domain}.mo が無い(language-pack-ja を入れる)')
        print(f'{PREFIX}: 日本語の翻訳ファイル: {pack}', flush=True)
        print(f'{PREFIX}: 時刻帯のデータの版: {zone_versions()}', flush=True)
        for item in full_requirements(french=True):
            problems.append(f'範囲 full の要件: {item}')
    pattern, soft, hard = core_state()
    print(f'{PREFIX}: core_pattern: {pattern!r}・RLIMIT_CORE: {soft}/{hard}(core を残しうるケースは 0 にする)',
          flush=True)
    root = work_root()
    stage_counts = {}
    try:
        TOOLS = Tools(root / 'tools', rm=args.mac_rm)
        if LINUX:
            EUCJP = make_eucjp(root)
            ALIASES = make_aliases(root)
        BACK = Back()
        if args.write_case_lists:
            Path(args.write_case_lists).write_text(json.dumps(case_lists(), ensure_ascii=False, indent=1,
                                                              sort_keys=True) + '\n', encoding='utf-8')
            print(f'{PREFIX}: ケースの一覧を書いた')
            return 3
        if args.write_tool_fixture:
            print(f'{PREFIX}: 道具の固定期待: {write_tool_fixture(root, args.write_tool_fixture)} 件')
            return 3
        if args.write_mac_locale_fixed:
            Path(args.write_mac_locale_fixed).write_text(mac_locale_text(mac_locale_shapes(root)), encoding='utf-8')
            print(f'{PREFIX}: Mac の地域設定の型を書いた')
            return 3
        if args.write_closed_fds:
            count, _ = run_closed_stage(root, args.write_closed_fds)
            print(f'{PREFIX}: 起動時に閉じた fd の固定期待: {count} 件')
            return 3
        cases = all_cases(scope)
        if not args.groups and not args.case:
            problems += check_case_lists()
        cases = apply_core_limit(cases, pattern)
        if args.groups:
            names = set(args.groups.split(','))
            cases = [c for c in cases if c.group in names]
        if args.case:
            cases = [c for c in cases if args.case in c.name]
        complete = not args.groups and not args.case
        if scope == 'full' and complete:
            mac_cases = all_cases('mac')
            MAC_SCOPE_NAMES = {case.name for case in mac_cases}
        stage = time.monotonic()
        if BASH is None and scope == 'mac':
            # 旧版を流さない Mac: 旧版の代わりに、基準の容器で旧版を流して作った Mac の固定期待と比べる。
            cases, results, boundaries, found, skipped = run_mac_fixed(cases, root, max(args.j, 1))
            if not complete:
                found = [f for f in found if not f.startswith('Mac の固定期待の一覧が')]
            problems += found
            unperformed += skipped
            print(f'{PREFIX}: Mac の固定期待と比べた件数: {len(cases)} 件(--mac-old-bash が無い。固定期待に入れない'
                  f'範囲 mac のケース {len(skipped)} 件は未実施)', flush=True)
            print(f'{PREFIX}: 時間: Mac の固定期待 {time.monotonic() - stage:.1f} 秒', flush=True)
        elif args.mac_old_bash:
            chosen, MAC_DIFFERENCES, skipped, found = mac_direct_cases(cases, rm=args.mac_rm)
            plain = sum(not mac_direct_reason(case) for case in cases)
            cases = chosen
            problems += found if complete else []
            unperformed += [f'{name}: {reason}' for name, reason in sorted(skipped.items())]
            results, boundaries = run_cases(cases, root, max(args.j, 1))
            differ = [case.name for case in cases if results[case.name]]
            print(f'{PREFIX}: Mac で旧版と比べた件数: LC_ALL=C {plain} 件・ほかの地域設定 {len(cases) - plain} 件(認める差の一覧 '
                  f'{len(MAC_DIFFERENCES)} 件・rm は {TOOLS.real["rm"]})。一覧と合わない差 {len(differ)} 件: {differ}', flush=True)
            print(f'{PREFIX}: 時間: 群 {time.monotonic() - stage:.1f} 秒', flush=True)
        else:
            if BASH is None:
                unperformed.append(f'旧版との比較の全部({len(cases)} 件): bash 4.0 以上が無い')
                cases = []
            results, boundaries = run_cases(cases, root, max(args.j, 1))
            print(f'{PREFIX}: 時間: 群 {time.monotonic() - stage:.1f} 秒', flush=True)
        if args.mac_old_bash:
            unperformed.append('Mac の地域設定の実測の固定期待: --mac-old-bash の無い回で比べる')
        elif scope == 'mac' and SYSTEM == 'darwin':
            listed = [item for item in mac_locale_cases(SIMULATE_MAC)
                      if (not args.groups or item[0].group in names) and (not args.case or args.case in item[0].name)]
            shapes = json.loads(MAC_LOCALE_FIXED.read_text(encoding='utf-8'))['shapes']
            more = apply_core_limit([item[0] for item in listed], pattern)
            found, hits = compare_fixed(more, mac_locale_entries(listed, shapes, errno=sys.platform == 'darwin'), root / 'mac-locale', max(args.j, 1))
            cases = [*cases, *more]
            results.update(found)
            for group, count in hits.items():
                boundaries[group] = boundaries.get(group, 0) + count
            print(f'{PREFIX}: Mac の地域設定の実測の固定期待と比べた件数: {len(more)} 件', flush=True)
            if SIMULATE_MAC:
                chosen = {item[0].name for item in mac_locale_cases(True)}
                unperformed += [f'{item[0].name}: Linux では選び方が違う(Mac の実機だけ)' for item in mac_locale_cases() if item[0].name not in chosen]
        if scope == 'full' and complete:
            if args.write_inherited:
                Path(args.write_inherited).write_text(json.dumps({
                    'about': '境界に届くケースの名前。R4X-3 の比較器が、同じ配置と引数で最後まで流す(範囲 full のたびに、'
                             '今の結果と同じことを確かめる)',
                    'cases': sorted(name for names in boundaries.values() for name in names)},
                    ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
                return 3
            problems += check_inherited(boundaries)
            if args.write_mac_fixed:
                now = mac_fixed_now(MAC_SCOPE_NAMES)
                Path(args.write_mac_fixed).write_text(json.dumps(now, ensure_ascii=True, indent=1) + '\n',
                                                      encoding='utf-8')
                print(f'{PREFIX}: Mac の固定期待: {len(now["cases"])} 件(入れない範囲 mac のケース '
                      f'{len(now["unperformed"])} 件)')
                return 3
            problems += check_mac_fixed(MAC_SCOPE_NAMES, {case.name: case.group for case in mac_cases})
            listed = load_mac_list()
            if args.write_mac_list:
                Path(args.write_mac_list).write_text(json.dumps({
                    'about': 'Mac の範囲で流さないケースと理由(基準の Linux の範囲 full の結果から作る。'
                             '一覧の外の未実施は失敗。範囲 full のたびに、今の結果と同じことを確かめる)',
                    'cases': dict(sorted(MAC_REASONS.items()))}, ensure_ascii=False, indent=1) + '\n',
                    encoding='utf-8')
                print(f'{PREFIX}: Mac で流さないケース: {len(MAC_REASONS)} 件')
                return 3
            if listed != MAC_REASONS:
                changed = sorted(set(listed.items()) ^ set(MAC_REASONS.items()))
                problems.append(f'Mac で流さないケースの一覧が今の結果と違う: {changed[:4]}')
        tool_count = 0
        if scope == 'full' and not args.groups and not args.case:
            stage = time.monotonic()
            tool_count, found = run_tool_stage(root)
            problems += found
            print(f'{PREFIX}: 時間: 道具の固定期待 {time.monotonic() - stage:.1f} 秒', flush=True)
            for label, run in (('起動時に閉じた fd', lambda: run_closed_stage(root)),
                               ('Mac の地域設定の型', lambda: run_mac_locale_stage(root)),
                               ('BASH_ENV の関数の有無', lambda: run_function_stage(root, max(args.j, 1))),
                               ('止め所の揺れ', lambda: run_stability_stage(root, cases, args.stability, max(args.j, 1)))):
                stage = time.monotonic()
                count, found = run()
                stage_counts[label] = count
                problems += found
                print(f'{PREFIX}: 時間: {label} {time.monotonic() - stage:.1f} 秒', flush=True)
            stage = time.monotonic()
            count, found, traced = run_wrapper_stage(root, max(args.j, 1))
            stage_counts['包みの有無'] = count
            problems += found
            if not traced:
                unperformed.append('包みの有無の子の環境の確かめ: strace が無い')
            print(f'{PREFIX}: 時間: 包みの有無 {time.monotonic() - stage:.1f} 秒', flush=True)
        if scope == 'mac':
            for name, reason in sorted(load_mac_list().items()):
                unperformed.append(f'{name}: {reason}')
            unperformed.append('道具の固定期待の測り直し・起動時に閉じた fd・止め所の揺れ・包みの有無: 基準の版の道具で測る段'
                               '(範囲 full だけ)')
    finally:
        make_writable(root)
        shutil.rmtree(root, ignore_errors=True)
    groups = {}
    for case in cases:
        groups.setdefault(case.group, [0, 0])
        groups[case.group][0] += 1
        if results.get(case.name):
            groups[case.group][1] += 1
    for group, (count, failed) in groups.items():
        print(f'{PREFIX}: 群 {group}: {count} 件(不一致 {failed} 件・境界の印 {len(boundaries.get(group, []))} 件)')
    if tool_count:
        print(f'{PREFIX}: 道具の固定期待(本物の道具の測り直し): {tool_count} 件')
    for label, count in stage_counts.items():
        print(f'{PREFIX}: {label}: {count} 件')
    failures = [(name, found) for name, found in results.items() if found]
    for name, found in sorted(failures):
        for problem in found[:3]:
            print(f'{PREFIX}: 不一致: {name}: {problem}'.replace('\n', '⏎'))
    for problem in problems:
        print(f'{PREFIX}: 不一致: {problem}')
    for item in unperformed:
        print(f'{PREFIX}: 未実施: {item}')
    total = len(cases) + tool_count + stage_counts.get('起動時に閉じた fd', 0)
    print(f'{PREFIX}: 時間: 全体 {time.monotonic() - started:.1f} 秒')
    print(f'{PREFIX}: 不一致のうち、結果の違いが在るケース: {len(differing(results))} 件')
    if args.groups or args.case:
        print(f'{PREFIX}: 部分実行(合格に数えない): {total} 件・不一致 {len(failures) + len(problems)} 件')
        return 3
    code, line = final_line(total, len(failures) + len(problems), len(unperformed), scope)
    print(line)
    if SIMULATE_MAC and code == 0:
        # 模擬は Linux の範囲 full も Mac の実機も確かめていないので、合格に数えない。
        print(f'{PREFIX}: 模擬の合格(Mac の経路の模擬。Linux の合格でも、Mac の実機の確認でもない): {total} 件'
              f'(未実施 {len(unperformed)} 件)')
        return SIMULATION_EXIT
    return code


# 旧版と Rust の結果の違いではない問題の頭(時間切れ・比較器の例外)。
NO_RESULT = ('時間切れ', '比較器の例外: ')


def differing(results, no_result=NO_RESULT):
    """結果の違いが在るケースの名前(時間切れと比較器の例外だけの不一致は数えない)。変異の検出は、この件数で決める。"""
    return sorted(name for name, found in results.items() if any(not problem.startswith(no_result) for problem in found))


def final_line(total, mismatches, unperformed, scope='full'):
    """(終了値, 最後の行)。不一致があるか 0 件なら不合格。範囲 full(Linux の基準)では、未実施も不合格。"""
    if mismatches:
        return 1, f'不合格: {mismatches} 件の不一致({total} 件中)'
    if total == 0:
        return 1, '不合格: 比べた件数が 0 件'
    if scope == 'full' and unperformed:
        return 1, f'不合格: 範囲 full で未実施が {unperformed} 件ある({total} 件中。基準の機械では未実施にしない)'
    return 0, f'合格: {total} 件(未実施 {unperformed} 件)'


def installed_locales():
    done = subprocess.run(['locale', '-a'], capture_output=True, env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'})
    return {name.lower() for name in done.stdout.split()}


def full_requirements(french=False):
    """範囲 full に要るもののうち、足りないもの(strace で execve を記録できること・ja_JP.utf8 の地域設定・時刻帯のデータ)。
    french なら、群「文字コード」が使う fr の 3 つも要る(check_review_agent.py の比較では求めない)。"""
    missing = []
    if not strace_usable():
        missing.append('strace で execve を記録できない(包みの有無の段で grep の子の環境を照らせない)')
    if b'ja_jp.utf8' not in installed_locales():
        missing.append('locale -a に ja_JP.utf8 が無い(locales と language-pack-ja を入れる)')
    if french:
        if b'fr_fr.utf8' not in installed_locales():
            missing.append('locale -a に fr_FR.utf8 が無い(locales と language-pack-fr を入れる)')
        missing += [f'フランス語の翻訳ファイル {domain}.mo が無い(language-pack-fr と language-pack-fr-base を入れる)'
                    for domain in ('coreutils', 'libc') if find_mo(domain, 'fr') is None]
    for name in ('Asia/Tokyo', 'right/Asia/Tokyo'):
        if not (ZONES / name).is_file():
            missing.append(f'{ZONES / name} が無い(tzdata と tzdata-legacy を入れる)')
    return missing


ZONES = Path('/usr/share/zoneinfo')


def zone_versions():
    done = subprocess.run(['dpkg-query', '-W', 'tzdata', 'tzdata-legacy'], capture_output=True,
                          env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'})
    return ' '.join(done.stdout.decode(errors='replace').split()) or '(dpkg-query で読めない)'



# ---- 起動時に閉じた fd(2026-11-12 08:55 の決定: 旧版と Rust を、それぞれの固定期待で確かめ、互いには比べない) ----

CLOSED_ARGS = (
    ('usage', ['--runner'], None),
    ('fail_usage', ['--runner', 'codex', '--prompt-file', P], None),
    ('境界', VALID, None),
    ('grep起動', ['--runner', 'codex', '--prompt-file', '-v', '--cwd', '.'], {'work/-v': b'x\n'}),
)
CLOSED_SETS = ((0,), (1,), (2,), (1, 2), (0, 1, 2))


def closed_cases():
    cases = []
    for label, args, files in CLOSED_ARGS:
        for closed in CLOSED_SETS:
            cases.append(Case('起動時に閉じた fd', f'{label}-閉{"".join(map(str, closed))}', args,
                              setup=layout(files=files) if files else None, close=closed, stdin=b'x\n'))
    return cases


def observation(side, root):
    def clean(value):
        return value.replace(str(root).encode(), b'@R').decode('utf-8', 'backslashreplace')
    before, after = side.masked.initial, side.masked.tree
    records = {}
    for tool, items in sorted(side.records.items()):
        records[tool] = [{key: clean(record[key]) if isinstance(record.get(key), bytes) else
                          [clean(a) for a in record.get(key, [])]
                          for key in ('argv', 'fd0', 'fd1', 'fd2')} for record in items]
    return {'returncode': side.returncode, 'stdout': clean(side.masked.stdout),
            'stderr': clean(normalize_old(side.masked.stderr)), 'records': records, 'boundary': side.at_boundary,
            'problems': side.masked.problems,
            'tree': {key: list(after[key]) if key in after else None
                     for key in sorted(set(before) | set(after)) if before.get(key) != after.get(key)}}


def run_closed_stage(root, write=None):
    problems = []
    measured = {}
    for index, case in enumerate(closed_cases()):
        base = root / 'closed' / f'c{index}'
        try:
            measured[case.label] = {
                'old': observation(run_side(case, base, legacy=True), base),
                'rust': observation(run_side(case, base, legacy=False), base),
            }
        finally:
            remove_root(base)
    if write:
        Path(write).write_text(json.dumps({'about': '起動時に閉じた fd の固定期待(基準の容器で測った。'
                                                    '旧版と Rust は互いに比べない。2026-11-12 08:55 の決定)',
                                           'cases': measured}, ensure_ascii=False, indent=1, sort_keys=True) + '\n',
                               encoding='utf-8')
        return len(measured), problems
    fixed = json.loads(CLOSED_FDS.read_text(encoding='utf-8'))['cases']
    if sorted(fixed) != sorted(measured):
        problems.append(f'起動時に閉じた fd: ケースの一覧が固定期待と違う({len(measured)} 件・固定 {len(fixed)} 件)')
    for label, sides in measured.items():
        for side in ('old', 'rust'):
            if fixed.get(label, {}).get(side) != sides[side]:
                problems.append(f'起動時に閉じた fd/{label}: {side} が固定期待と違う: {sides[side]!r:.400}')
    return len(measured), problems


# ---- 包みの有無(比較器の自己検査): 包みが旧版の結果(stdout・stderr・終了値・子の環境)を変えないこと ----

def wrapper_cases():
    """境界まで進まない(包みの無い旧版が codex を探さない)ケースと、偽の codex を置いた `--dry-run` のケース。"""
    picked = []
    for case in group_arguments() + group_runner_model() + group_timeouts() + group_prompt() + group_unexpected():
        if case.cwd == 'GONE' or case.stop or case.raw_env is not None:
            continue
        picked.append(case)
    env = {'PATH': '@R/fake:@OBS:/usr/bin:/bin'}
    dry = VALID + ['--dry-run']
    for label, args, setup in (
            ('dry-run', dry, layout(after=fake_codex)),
            ('--log-file', dry + ['--log-file', 'l/x.md'], layout(after=fake_codex)),
            ('外の置き場', dry + ['--log-file', '@R/out/x.md'], layout(after=fake_codex)),
            ('相対のプロンプト', ['--runner', 'codex', '--prompt-file', '../p.md', '--cwd', W, '--dry-run'],
             layout(after=fake_codex)),
            ('置き場がsymlink', dry, layout(links={'work/.claude': '@R/home'}, after=fake_codex)),
            ('長いプロンプト', dry, layout(prompt=b'a' * 100001, after=fake_codex))):
        picked.append(Case('包みの有無', label, args, env=env, setup=setup))
    return picked


def wrapper_differences(with_wrapper, plain):
    """包みの有無で変わった旧版の結果の項目。"""
    found = [f'旧版の {key} が変わった' for key in ('returncode',) if getattr(with_wrapper, key) != getattr(plain, key)]
    if with_wrapper.masked is None:
        return found + [f'旧版の {key} が変わった' for key in ('stdout', 'stderr', 'tree')
                        if getattr(with_wrapper, key) != getattr(plain, key)]
    return found + [f'旧版の {key} が変わった' for key in ('stdout', 'stderr', 'tree', 'problems')
                    if getattr(with_wrapper.masked, key) != getattr(plain.masked, key)]


def execve_env(path, tool):
    """strace の記録から、その道具の execve の環境の項目を拾う(`_` を除く)。ほかのプロセスの行が挟まって 2 行に分かれた
    起動は、1 行へ戻して読む(#614)。"""
    if not path.is_file():
        return None
    for line in join_unfinished(path.read_text(encoding='utf-8', errors='surrogateescape').split('\n')):
        if 'execve("' not in line or f'["{tool}"' not in line:
            continue
        found = re.search(r'\], (\[.*\])\s*\)\s+= 0', line)
        if not found:
            continue
        items = re.findall(r'"((?:[^"\\]|\\.)*)"', found.group(1))
        values = [codecs_unescape(item) for item in items]
        return sorted(v for v in values if not v.startswith(b'_='))
    return None


def codecs_unescape(text):
    out = bytearray()
    index = 0
    raw = text.encode('utf-8', 'surrogateescape')
    while index < len(raw):
        if raw[index:index + 1] == b'\\' and index + 1 < len(raw):
            nxt = raw[index + 1:index + 2]
            simple = {b'n': b'\n', b't': b'\t', b'"': b'"', b'\\': b'\\', b'r': b'\r', b'v': b'\v', b'f': b'\f'}
            if nxt in simple:
                out += simple[nxt]
                index += 2
                continue
            if nxt == b'x':
                out.append(int(raw[index + 2:index + 4], 16))
                index += 4
                continue
            if nxt.isdigit():
                end = index + 1
                while end < len(raw) and end < index + 4 and raw[end:end + 1].isdigit():
                    end += 1
                out.append(int(raw[index + 1:end], 8))
                index = end
                continue
        out += raw[index:index + 1]
        index += 1
    return bytes(out)


def strace_usable():
    """strace で execve を記録できるか(ptrace が使えない機械では未実施と記録する。S3I-A と同じ扱い)。"""
    if not LINUX or shutil.which('strace') is None:
        return False
    with tempfile.TemporaryDirectory() as directory:
        trace = Path(directory) / 'trace'
        try:
            subprocess.run(['strace', '-f', '-qq', '-e', 'trace=execve', '-o', str(trace), '/bin/true'],
                           capture_output=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            return False
        return trace.is_file() and 'execve("/bin/true"' in trace.read_text(errors='replace')


def run_wrapper_stage(root, jobs):
    have_strace = strace_usable()
    traced_cases = []

    def one(item):
        index, case = item
        base = root / 'wrapper' / f'c{index}'
        problems = []
        try:
            with_wrapper = run_side(case, base, legacy=True)
            if case.group != '包みの有無' and with_wrapper.records.get('mkdir'):
                return 0, []
            bare = dataclasses.replace(case, wrapper=False)
            plain = run_side(bare, base, legacy=True)
            problems += [f'包みの有無/{case.name}: {p}' for p in wrapper_differences(with_wrapper, plain)]
            if have_strace and with_wrapper.records.get('grep'):
                traced = dataclasses.replace(case, wrapper=False)
                trace = root / 'wrapper' / f'strace{index}'
                object.__setattr__(traced, 'strace', trace)
                run_side(traced, base, legacy=True)
                env = execve_env(trace, 'grep')
                traced_cases.append(case.name)
                recorded = sorted(e for e in with_wrapper.records['grep'][0]['env'] if not e.startswith(b'_='))
                if env is None:
                    problems.append(f'包みの有無/{case.name}: strace の記録に grep の execve が無い')
                elif [e.replace(str(base).encode(), b'@R') for e in env] != [
                        e.replace(str(base).encode() + b'/obs/bin:', b'').replace(str(base).encode(), b'@R')
                        for e in recorded]:
                    problems.append(f'包みの有無/{case.name}: 包みで旧版の grep の子の環境が変わった')
            return 1, problems
        finally:
            remove_root(base)

    count, problems = in_pool(one, wrapper_cases(), jobs)
    if count == 0:
        problems.append('包みの有無: 比べた件数が 0 件')
    if have_strace and not traced_cases:
        problems.append('包みの有無: strace で子の環境を照らした件数が 0 件')
    print(f'{PREFIX}: 包みの有無: strace で子の環境を照らした件数 {len(traced_cases)} 件', flush=True)
    return count, problems, have_strace


# ---- BASH_ENV の関数の有無(比較器の自己検査): 止める道具の関数が、旧版の結果を変えないこと ----

def in_pool(one, items, jobs):
    """自己検査の段を、共通の枠で並べて流す。(件数, 問題の一覧) の列を合わせる(問題は元の順)。"""
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        done = list(pool.map(one, enumerate(items)))
    return sum(count for count, _ in done), [problem for _, found in done for problem in found]


def run_function_stage(root, jobs):
    picked = [case for case in group_default_log() + group_named_log() + group_dry_run()
              if case.dry_run and case.stop is None][::4]

    def one(item):
        index, case = item
        base = root / 'functions' / f'c{index}'
        try:
            plain = run_side(case, base, legacy=True)
            guarded = run_side(dataclasses.replace(case, guard_functions=True), base, legacy=True)
            return 1, [f'BASH_ENV の関数の有無/{case.name}: {p}' for p in wrapper_differences(guarded, plain)]
        finally:
            remove_root(base)

    count, problems = in_pool(one, picked, jobs)
    if count == 0:
        problems.append('BASH_ENV の関数の有無: 比べた件数が 0 件')
    return count, problems


# ---- 止め所の揺れ(2026-11-12 06:58 の追加の決定 2): 旧版を何回も流し、罠の時点が揺れないかを測る ----

def run_stability_stage(root, cases, times, jobs):
    def one(item):
        index, case = item
        base = root / 'stability' / f'c{index}'
        outcomes = set()
        try:
            for _ in range(times):
                side = run_side(case, base, legacy=True)
                codeset = locale_codeset(case_entries(case, base, legacy=True))
                masked = mask_pids(normalize_old(side.masked.stderr, codeset))[0]
                outcomes.add((side.returncode, masked.replace(str(base).encode(), b'@R'), tuple(side.marks),
                              tuple(sorted(side.masked.tree.items(), key=str))))
        finally:
            remove_root(base)
        return times, ([] if len(outcomes) == 1 else
                       [f'止め所の揺れ/{case.name}: 旧版の結果が {len(outcomes)} 通りに揺れた'])

    # 旧版が終わらないかもしれない件は流さない。like の件の旧版は、終わり方を judge_old が確かめる。
    return in_pool(one, [case for case in cases if case.stop and case.twin is None and case.like is None], jobs)


# ---- ケースの一覧の固定 ----

CASE_LISTS = FIXTURES / 'case_lists.json'


def case_lists():
    data = {}
    for scope in ('full', 'mac'):
        groups = {}
        for case in all_cases(scope):
            groups.setdefault(case.group, []).append(case.name)
        data[scope] = {group: {'count': len(names), 'sha256': sha256_bytes('\n'.join(sorted(names)).encode())}
                       for group, names in groups.items()}
    names = sorted(case.name for case, _, _ in mac_locale_cases())
    data['mac_locale'] = {'地域設定': {'count': len(names), 'sha256': sha256_bytes('\n'.join(names).encode())}}
    return data


def check_case_lists():
    fixed = json.loads(CASE_LISTS.read_text(encoding='utf-8'))
    now = case_lists()
    problems = []
    for scope in now:
        if fixed.get(scope) != now[scope]:
            changed = sorted(set(fixed.get(scope, {})) ^ set(now[scope]) |
                             {g for g in now[scope] if fixed.get(scope, {}).get(g) != now[scope][g]})
            problems.append(f'ケースの一覧が固定と違う(範囲 {scope}・群 {changed})')
    return problems


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (AssertionError, ValueError, OSError) as error:
        print(f'不合格: {error}')
        sys.exit(1)
