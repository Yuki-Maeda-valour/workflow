"""S3Dの比較を組に分けて同時に流し、親で合わせる(#603)。

- 群を2つの側に分ける。同時に流す側は6組(PARTS)で、組ごとに別のプロセス(`--part`)で流す。順番に流す側
  (SERIAL)は、親が自分のプロセスの中で、今と同じ順に1つずつ流す。
- 組は記録(JSON)を書き、親が確かめてから合わせる(merge)。組の終了値・動かした件数・(群, 番号)の一覧の
  sha256・実行物・道具の版のどれかが違えば不合格にする。
- 上限に当たって`SIGTERM`を受けた親は、自分の子孫を`ps`で集めて全部止める(stop_on_sigterm)。
"""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time

SCHEMA = 1
# profileの場面の並びを割る数。固定の値で、CPUの数では変えない(変えると固定の件数とsha256が合わなくなる)。
PROFILE_PARTS = 4
# 同時に流す側: (組の名前, 群, profileの余り)。長い組から始める。
PARTS = tuple((f'profile-{index + 1}', ('profile',), index) for index in range(PROFILE_PARTS)) + (
    ('raw-env', ('raw-env',), None),
    ('small', ('vectors', 'read-audit', 'parser', 'platform', 'launch-table'), None),
)
NAMES = tuple(name for name, _, _ in PARTS)
# 同時に流してよい群。PARTSとは別に固定し、順番の側の群をPARTSへ移しただけの変更を止める。
CONCURRENT = frozenset({'profile', 'raw-env', 'vectors', 'read-audit', 'parser', 'platform', 'launch-table'})
# 順番に流す側と、その理由。時間と信号を確かめる群は、機械が混むと結果が変わりうる。
SERIAL = {
    'path-reduced': 'reviewとpartialの場面をもう一度流す',
    'selftest': '子を止める信号と25秒の待ちを含む',
    'publication': '公開の途中の信号を含む',
    'output-faults': 'SIGPIPEの設定を含む',
    'fd': 'SIGPIPEの設定を含む',
    'entry-signals': '入口で待つ間の信号を含む',
    'review': '時間切れを含む',
    'partial': 'SIGXFSZの設定を含む',
    'launch-cwd': '起動の間に、作業場所の権限の変更・削除・改名をする',
    'fixed-extra': '信号と実時間の上限を含み、ほかの群が動かした番号を使う',
    'full': '全部の群の結果を照らす',
}
# additionalに番号を足す群(引数なしの起動が足す順)。1つの組には、このうち1つまで。
ADDITIONAL = ('profile', 'parser', 'raw-env')
LAUNCH_TABLE_VERSION_FAILURES = ['launch-table-measured']
# 動かした場面の固定の(件数, (群, 番号)の一覧のsha256)。組とOSごと。場面を足したら、numbersとdigestで作り直す。
# Macのsmallは、read-auditの12件(場面4・変異8)が無い。straceが無いのでOSの監査は今も流しておらず、
# 記録は os_trace: unavailable・場面0件になる(型検査は別に流す)。ほかの組の番号はOSで変わらない。
_COMMON = {
    'profile-1': (223, '9e939620b5683708e2da1d0251286a7d534343afb4208387136ea67e7ab77c08'),
    'profile-2': (222, '36273b8880d5478c4d7dba6da0a4d290f367a05d515c75a09b03b695327c695e'),
    'profile-3': (222, '53541d1073bfdba104a20927c5a85cc0eec860eee153ec9c23aa73cee2ca7d60'),
    'profile-4': (222, 'c77f7741bd2d9981138e56bb7646ddb732ebe07493ef0143d4536f24b58fd1d6'),
    'raw-env': (200, '85e77c1f5544c34ae79bacceecd78a03539c847d5f879d00b9e64eaf3ad5af3a'),
}
EXPECTED = {
    'Linux': dict(_COMMON, small=(323, '1da36556ccb29721ab78be2bee28d797ba1ebb8aeeceb04937c8edb6e947ec23')),
    'Darwin': dict(_COMMON, small=(311, '898398b8ccd7b2779fbef986c949e14aa31e19e2ac61f6fe5ceabd9c72eb291f')),
}
# 同時に流す数の上限。
MAX_JOBS = 4
# SIGTERMで止めた親の終了値(128 + 15)。
STOPPED = 128 + signal.SIGTERM
# 止めるときの出力に使う秒の上限(s3d_ci.STOP_GRACE_SECONDSの30秒の中で、後始末まで終える)。
WRITE_SECONDS = 5
# 記録に要る項目。
FIELDS = ('schema', 'part', 'completed', 'count', 'ids_sha256', 'group_failures', 'external', 'additional', 'platform',
          'read_audit', 'launch_table', 'not_run', 'version_hits', 'version_masked', 'version_failures', 'environments',
          'cases', 'mac_cf_user_text_encoding', 'pretend', 'identity', 'scope_seconds', 'seconds')


def check_table(scopes):
    """比較器の群が、2つの側に合わせて1回ずつ現れること(profileは余りがそろうこと)を確かめる。"""
    if len(set(NAMES)) != len(NAMES):
        raise AssertionError('組の名前が重複しています')
    listed, remainders = [], []
    for name, members, remainder in PARTS:
        if ('profile' in members) != (remainder is not None) or (remainder is not None and members != ('profile',)):
            raise AssertionError(f'profileの余りの指定が違います: {name}')
        if sum(scope in ADDITIONAL for scope in members) > 1:
            raise AssertionError(f'追加入力の番号を足す群が、1つの組に2つあります: {name}')
        if remainder is None:
            listed += members
        else:
            remainders.append(remainder)
    if sorted(remainders) != list(range(PROFILE_PARTS)):
        raise AssertionError(f'profileの組の余りがそろっていません: {remainders}')
    listed.append('profile')
    if len(set(listed)) != len(listed):
        raise AssertionError(f'同じ群が2つの組にあります: {sorted(listed)}')
    if set(listed) != CONCURRENT:
        raise AssertionError(f'同時に流す群が、決めた群と違います: {sorted(set(listed) ^ CONCURRENT)}')
    if set(listed) & set(SERIAL):
        raise AssertionError(f'順番に流す群が、同時に流す組にもあります: {sorted(set(listed) & set(SERIAL))}')
    if set(listed) | set(SERIAL) != set(scopes) | {'full'} or len(set(scopes)) != len(scopes):
        raise AssertionError(f'比較器の群と、2つの側の表が違います: {sorted((set(listed) | set(SERIAL)) ^ (set(scopes) | {"full"}))}')
    if any(set(expected) != set(NAMES) for expected in EXPECTED.values()):
        raise AssertionError('組の固定の件数の表が、組の一覧と違います')


def members(name):
    return next(scopes for part, scopes, _ in PARTS if part == name)


def profile_selected(name, cases):
    """この組が流すprofileの場面(並びをPROFILE_PARTSで割った余り)。profileの組でなければNone。"""
    remainder = next(value for part, _, value in PARTS if part == name)
    return None if remainder is None else cases[remainder::PROFILE_PARTS]


def numbers(name, value):
    """組が動かした(群, 番号)の一覧。親と組が、同じ結果の欄から作る。"""
    scopes, found = members(name), []
    unknown = set(scopes) - {'vectors', 'platform', 'read-audit', 'launch-table', *ADDITIONAL}
    if unknown:
        # 組の記録に欄の無い群は、親へ結果が渡らない。何も言わずに落とさない。
        raise AssertionError(f'組の記録に、番号の欄が無い群です: {sorted(unknown)}')
    additional = [scope for scope in scopes if scope in ADDITIONAL]
    found += [['vectors', case_id] for case_id in value['external']]
    if value['additional'] and not additional:
        raise AssertionError('追加入力の番号が、その群を流さない組にあります')
    found += [[additional[0], case_id] for case_id in value['additional']]
    found += [['platform', item['id']] for item in value['platform']]
    if value['read_audit']:
        found += [['read-audit', item['id']] for item in value['read_audit']['cases']]
        found += [['read-audit', case_id] for case_id in value['read_audit'].get('mutants_rejected', [])]
    if value['launch_table']:
        # 起動場所の表は場面を持たないので、確かめた行とファイルの数を番号にする。
        found += [['launch-table', f'{key}-{count}'] for key, count in sorted(value['launch_table']['shape'].items())]
    if {scope for scope, _ in found} - set(scopes):
        raise AssertionError('流さない群の番号が組の記録にあります')
    return found


def digest(pairs):
    return hashlib.sha256(json.dumps(pairs, ensure_ascii=True, separators=(',', ':')).encode()).hexdigest()


def record(name, result, *, completed, group_failures, version_hits, version_masked, environments, cases, identity, seconds, scope_seconds):
    """組の記録を作る。版に依る欄を未実施へ移す前の値を書く(移すのは親が1回だけ行う)。"""
    value = {'schema': SCHEMA, 'part': name, 'completed': completed, 'group_failures': group_failures,
             'external': result['external'], 'additional': result['additional'], 'platform': result['platform'],
             'read_audit': result.get('read_audit'), 'launch_table': result.get('launch_table'),
             'not_run': result['not_run'],
             'version_hits': {scope: {field: sorted(kinds) for field, kinds in fields.items()} for scope, fields in version_hits.items()},
             'version_masked': sorted(version_masked), 'version_failures': result['version_failures'],
             'environments': environments, 'cases': cases,
             'mac_cf_user_text_encoding': result['mac_cf_user_text_encoding'],
             'pretend': result['case_insensitive_store']['pretend'], 'identity': identity,
             'scope_seconds': scope_seconds, 'seconds': seconds}
    pairs = numbers(name, value)
    return dict(value, count=len(pairs), ids_sha256=digest(pairs))


def identity(result, fixtures):
    """全部の組と親で同じことを求める値: 実行物・道具の版・機種・固定入力・置き場(テスト用の印のほか)。"""
    store = {key: value for key, value in result['case_insensitive_store'].items() if key != 'pretend'}
    files = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(Path(fixtures).iterdir()) if path.is_file()}
    # 記録はJSONを通るので、比べる側も同じ形にそろえる。
    return json.loads(json.dumps({'binary_sha256': result['binary_sha256'], 'machine': result['machine'],
                                  'tool_versions': result['tool_versions'], 'tool_versions_base': result['tool_versions_base'],
                                  'fixtures_sha256': files, 'case_insensitive_store': store}))


def check_record(name, outcome, *, system, identity):
    """1つの組の結果を確かめ、問題の一覧を返す(空なら合わせてよい)。"""
    problems = []
    if outcome['returncode'] != 0:
        problems.append(f'終了値が {outcome["returncode"]} です')
    value = outcome.get('record')
    if value is None:
        return problems + ['記録が無いか読めません: ' + str(outcome.get('error'))]
    if not isinstance(value, dict) or set(value) != set(FIELDS) or value['schema'] != SCHEMA:
        return problems + ['記録の形が違います']
    if value['part'] != name:
        problems.append(f'記録の組の名前が違います: {value["part"]}')
    problems += [f'群 {item["scope"]}: {item["message"]}' for item in value['group_failures']]
    if value['completed'] is not True:
        problems.append('組が最後まで流れていません')
    problems += [f'親と違う値です: {key}' for key in sorted(set(identity) | set(value['identity']))
                 if key not in value['identity'] or key not in identity or value['identity'][key] != identity[key]]
    if problems:
        return problems
    try:
        pairs = numbers(name, value)
    except (AssertionError, KeyError, TypeError) as error:
        return [f'番号の一覧を作れません: {error}']
    count, sha256 = EXPECTED[system][name]
    if len({tuple(pair) for pair in pairs}) != len(pairs):
        problems.append('同じ番号が2回あります')
    if (len(pairs), digest(pairs)) != (count, sha256) or (value['count'], value['ids_sha256']) != (count, sha256):
        problems.append(f'動かした場面が固定の一覧と違います: 期待={count}件 {sha256[:12]} '
                        f'記録={value["count"]}件 {str(value["ids_sha256"])[:12]} 実際={len(pairs)}件 {digest(pairs)[:12]}')
    if 'read-audit' in members(name):
        audit = value['read_audit']
        if system == 'Darwin':
            if audit['os_trace'] != 'unavailable' or audit['cases'] or audit.get('mutants_rejected'):
                problems.append('Macの読取り監査に、流していないはずの場面があります')
        elif audit['os_trace'] != 'strace':
            problems.append('Linuxの読取り監査がstraceで流れていません')
    table = value['launch_table']
    expected = [] if table is None or value['identity']['tool_versions_base'] else LAUNCH_TABLE_VERSION_FAILURES
    if value['version_failures'] != expected or (table is not None and table['version_failures'] != expected):
        problems.append(f'版に依る欄の失敗が、予定と違います: 期待={expected} 実際={value["version_failures"]}')
    if any(item.get('reason') == 'version' for item in value['not_run']):
        problems.append('版に依る欄を、組が未実施へ移しています(移すのは親だけです)')
    if any(item.get('scope') not in members(name) for item in value['not_run']):
        problems.append('未実施の記録の群が、組の群と違います')
    if type(value['pretend']) is not bool:
        problems.append('置き場のテスト用の印の記録がありません')
    return problems


def merge(outcomes, *, system, identity, profile_order):
    """組の結果を確かめて合わせる。問題のある組の値は合わせず、その組の群の全部を失敗に入れる。"""
    problems, failed, good = [], set(), []

    def fail(name, message):
        problems.append({'scope': name, 'message': f'組 {name}: {message}'})
        if name in NAMES:
            failed.update(members(name))
    seen = [outcome['name'] for outcome in outcomes]
    for name in NAMES:
        if seen.count(name) != 1:
            fail(name, f'組の結果が1つではありません: {seen.count(name)} 個')
    for name in sorted(set(seen) - set(NAMES)):
        fail(name, '予定に無い組の結果です')
    owners = {}
    for outcome in sorted((item for item in outcomes if item['name'] in NAMES), key=lambda item: NAMES.index(item['name'])):
        name = outcome['name']
        found = check_record(name, outcome, system=system, identity=identity)
        for message in found:
            fail(name, message)
        # 件数の照合とは別に、組をまたいだ重なりを名前で知らせる。
        try:
            pairs = [tuple(pair) for pair in numbers(name, outcome['record'])]
        except (AssertionError, KeyError, TypeError):
            pairs = []
        for pair in pairs:
            if owners.setdefault(pair, name) != name:
                fail(name, f'同じ番号が組 {owners[pair]} にもあります: {pair[0]}/{pair[1]}')
        if not found:
            good.append(outcome['record'])
    result = {'external': [], 'additional': [], 'platform': [], 'not_run': [], 'version_failures': [], 'version_hits': {},
              'version_masked': set(), 'environments': {}, 'cases': {}, 'mac_cf_user_text_encoding': [], 'pretend': False,
              'scope_seconds': {}}
    additional, moved = {scope: [] for scope in ADDITIONAL}, set()
    for value in good:
        name = value['part']
        for case_id in value['additional']:
            additional[next(scope for scope in members(name) if scope in ADDITIONAL)].append(case_id)
        for key in ('external', 'platform', 'version_failures', 'mac_cf_user_text_encoding'):
            result[key] += value[key]
        for key in ('read_audit', 'launch_table'):
            if value[key] is not None:
                result[key] = value[key]
        for item in value['not_run']:
            key = item['scope'], item['id'], item['reason']
            if key in moved:
                fail(name, f'同じ未実施の記録が2回あります: {key}')
            moved.add(key)
            result['not_run'].append(item)
        for scope, fields in value['version_hits'].items():
            for field, kinds in fields.items():
                result['version_hits'].setdefault(scope, {}).setdefault(field, set()).update(kinds)
        result['version_masked'] |= set(value['version_masked'])
        for key, variables in value['environments'].items():
            if result['environments'].setdefault(key, variables) != variables:
                fail(name, f'同じ鍵の環境の記録が、組で違います: {key}')
        for case, digests in value['cases'].items():
            result['cases'].setdefault(case, []).extend(digests)
        result['pretend'] = result['pretend'] or value['pretend']
        for scope, seconds in value['scope_seconds'].items():
            result['scope_seconds'][scope] = round(result['scope_seconds'].get(scope, 0) + seconds, 3)
    # 引数なしの起動と同じ並び(profileの場面の並び → parser → raw-env)に戻す。
    order = {case_id: index for index, case_id in enumerate(profile_order)}
    additional['profile'].sort(key=order.__getitem__)
    result['additional'] = [case_id for scope in ADDITIONAL for case_id in additional[scope]]
    return dict(result, problems=problems, failed_scopes=failed)


def job_count():
    """同時に流す数と、見たCPUの数。"""
    cpus = len(os.sched_getaffinity(0)) if hasattr(os, 'sched_getaffinity') else (os.cpu_count() or 1)
    return min(MAX_JOBS, cpus), cpus


class Runner:
    """組を別々のプロセスで流す。組ごとに一時フォルダ・HOME・TMPDIR・記録・出力のファイルを分ける。"""

    def __init__(self, command, env, *, jobs):
        self.command, self.env, self.jobs = [str(item) for item in command], env, jobs
        self.folder = None
        self.running, self.failed = {}, []

    def paths(self, name):
        # パスの長さで結果が変わる場面を増やさないよう、短い名前にする。
        base = self.folder / str(NAMES.index(name) + 1)
        return {'base': base, 'home': base / 'h', 'tmp': base / 't', 'record': base / 'r.json', 'output': base / 'o.txt'}

    def output(self, name):
        try:
            return self.paths(name)['output'].read_text(errors='backslashreplace')
        except OSError as error:
            return f'(出力を読めません: {error})\n'

    def start(self, name):
        paths = self.paths(name)
        for key in ('base', 'home', 'tmp'):
            paths[key].mkdir()
        env = dict(self.env, HOME=str(paths['home']), TMPDIR=str(paths['tmp']))
        with open(paths['output'], 'wb') as stream:
            process = subprocess.Popen([*self.command, '--part', name, '--report', str(paths['record'])], env=env,
                                       stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT)
        self.running[name] = (process, time.monotonic())

    def collect(self, name, process, began):
        outcome = {'name': name, 'returncode': process.returncode, 'seconds': round(time.monotonic() - began, 3), 'record': None}
        try:
            outcome['record'] = json.loads(self.paths(name)['record'].read_text())
        except (OSError, ValueError) as error:
            outcome['error'] = f'{type(error).__name__}: {error}'
        if outcome['returncode'] != 0 or outcome['record'] is None:
            self.failed.append(name)
        return outcome

    def run(self, names=NAMES):
        """1つの組が落ちても、ほかの組は最後まで流す。途中で例外になったときは、残りの組を止める。"""
        pending, outcomes = list(names), []
        with tempfile.TemporaryDirectory(prefix='s3d-p-') as folder:
            self.folder = Path(folder)
            try:
                while pending or self.running:
                    while pending and len(self.running) < self.jobs:
                        self.start(pending.pop(0))
                    for name, (process, began) in list(self.running.items()):
                        if process.poll() is not None:
                            outcomes.append(self.collect(name, process, began))
                            del self.running[name]
                    if self.running:
                        time.sleep(0.05)
                for name in self.failed:
                    print(f'--- 落ちた組 {name} の出力 ---\n{self.output(name)}--- 組 {name} の出力の終わり ---',
                          file=sys.stderr, flush=True)
            finally:
                if self.running:
                    self.stop()
        return outcomes

    def stop(self):
        """子孫を全部止め、知らせる文を返す(問題が無ければ空)。psが使えなくても、動いている組は番号で止める。"""
        try:
            left = stop_descendants()
            return f'S3D比較: 止められない子孫があります: {left}\n' if left else ''
        except BaseException as error:
            for process, _ in list(self.running.values()):
                with contextlib.suppress(OSError):
                    process.kill()
            return ('S3D比較: 子孫の一覧を取れないので、動いている組だけを止めました(組の子は残ることがあります): '
                    f'{type(error).__name__}: {error}\n')

    def stop_text(self):
        lines = ['S3D比較: 上限で止められました。動いている組: ' + (', '.join(self.running) or 'なし')
                 + ' / 落ちた組: ' + (', '.join(self.failed) or 'なし')]
        for name in [*self.running, *self.failed]:
            lines.append(f'--- 組 {name} の出力 ---\n{self.output(name)}--- 組 {name} の出力の終わり ---')
        return '\n'.join(lines) + '\n'


def process_table():
    """動いている全部のプロセスの (番号, 親の番号, 状態) と、数えるために起動したpsの番号。"""
    # 欄は1つずつ -o で渡す(BSD系のpsは、= の後ろの文字を全部見出しとして読む)。
    process = subprocess.Popen(['ps', '-A', '-o', 'pid=', '-o', 'ppid=', '-o', 'stat='], stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        output, _ = process.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        raise
    if process.returncode:
        raise RuntimeError('psでプロセスの一覧を取れません')
    rows = [line.split() for line in output.decode('ascii', 'replace').splitlines()]
    return [(int(row[0]), int(row[1]), row[2]) for row in rows if len(row) >= 3], process.pid


def descendants(owner=None):
    """自分の子孫の番号(終わって回収を待つ物と、psを除く)。場面の子は別のプロセスグループなので、親子でたどる。"""
    owner = os.getpid() if owner is None else owner
    rows, listing = process_table()
    children, states = {}, {}
    for pid, parent, state in rows:
        children.setdefault(parent, []).append(pid)
        states[pid] = state
    found, waiting = [], [owner]
    while waiting:
        for pid in children.get(waiting.pop(), []):
            if pid not in found and pid not in (owner, listing):
                found.append(pid)
                waiting.append(pid)
    return [pid for pid in found if not states[pid].startswith('Z')]


def _send(pids, number):
    for pid in pids:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(pid, number)


def stop_descendants(wait=10):
    """自分の子孫を全部SIGKILLで止める。自分の子孫でないプロセスには送らない。

    止める途中で子を作って逃げないよう、先に全部を一時停止し、新しい子孫が無くなってから止める。
    """
    deadline = time.monotonic() + wait
    while True:
        paused = set()
        try:
            while time.monotonic() < deadline:
                fresh = set(descendants()) - paused
                if not fresh:
                    break
                _send(fresh, signal.SIGSTOP)
                paused |= fresh
            left = descendants()
        except BaseException:
            # 途中で一覧を取れなくなっても、一時停止した子孫を残さない。
            _send(paused, signal.SIGKILL)
            raise
        if not left:
            return []
        _send(left, signal.SIGKILL)
        if time.monotonic() >= deadline:
            return left
        time.sleep(0.05)


@contextlib.contextmanager
def stop_on_sigterm(runner):
    """SIGTERMを受けたら、組の名前と出力を出し、子孫を全部止めて、不合格の終了値で終わる。

    例外で戻ると、群の後始末の失敗が`GroupFailures`に集められて次の群へ進みうるので、ここで終える。
    """
    owner = os.getpid()

    def stop(number, frame):
        if os.getpid() != owner:
            # 起動の途中(execの前)の子。親の後始末はせず、既定の動きに戻す。
            signal.signal(signal.SIGTERM, signal.SIG_DFL)
            os.kill(os.getpid(), signal.SIGTERM)
            return
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        try:
            # 出力の失敗(読み手が閉じた・読まれない)で、後始末を飛ばさない。
            with contextlib.suppress(BaseException):
                write_all(runner.stop_text())
            problem = runner.stop()
            with contextlib.suppress(BaseException):
                write_all(problem)
            if runner.folder is not None:
                shutil.rmtree(runner.folder, ignore_errors=True)
        finally:
            os._exit(STOPPED)
    before = signal.signal(signal.SIGTERM, stop)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, before)


def write_all(text):
    """標準エラーへ書く。信号の処理の中では、書きかけのsys.stderrを使えない。

    読まれないパイプで止まり続けないよう、書ける所まで待つ時間に上限を置く(1回に書くのは、書けると分かった
    パイプで止まらない512byteまで)。
    """
    data, deadline = text.encode('utf-8', 'backslashreplace'), time.monotonic() + WRITE_SECONDS
    while data:
        if not select.select([], [2], [], max(0, deadline - time.monotonic()))[1]:
            raise TimeoutError('標準エラーへ書けません')
        data = data[os.write(2, data[:512]):]
