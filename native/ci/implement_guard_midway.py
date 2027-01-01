"""git の途中で起きることの、旧版と Rust の比較(#580)。check_implement_guard_take.py の群の 1 つ。

`take`・`config-check`・`compare` を、決めた回の git の起動で止めて、次の 3 つのどれかを起こし、旧版と Rust を 1 つずつ並べる。
- その git を信号で終わらせる。KILL は、起動の全部の回で流す。ほかの信号は、回ごとに 1 つずつ替えて流す。
- 作業用のフォルダ(`.work`・`.work-*`)の中のファイルを、開けない・フォルダ・別の物へのリンクなどに替える。
- 記録か作業用のフォルダに `rm` が消せない物を置いて、本体へ罠の信号を送る(後始末の失敗)。

`compare` は、ほかの比較器が比べない 4 つの形だけを流す(Rust がメモリに持つ物・標準入力へのリンク・取り直した 5 つのファイル・git に渡す環境の組)。

途中のファイルを外から替える形は、比較の前提の外(2026-12-30 の決定。`compare` の一部の形は 2026-12-28 の決定)。
- Rust がメモリに持つ物では、Rust の結果を「何も替えない旧版」と同じに固定する。`also` のある件は、同じ時点で設定か
  追跡中のファイルも本当に変える。Rust が、変化だけを起こした旧版と同じ値で終わることを確かめる。
- 標準入力へのリンクでは、旧版は上限を超えて止まるか、終わらない。Rust の結果は、同じ所に `/dev/null` へのリンクを
  置いた旧版と比べる(Rust では、リンクの先が `/dev/null` になる)。`also` のある件は、本当の変化も同じ時点で起こす。
比べるのは、終了値・標準出力・標準エラー・git の起動の列・置き場に残った物。
伏せるのは、信号を送った git の番号・作業用のフォルダの名前・残った config-stream-* の名前の中のプロセス番号・
git に渡す環境を作る補助の一時のフォルダの名前(Rust の `git-env.d` にそろえる)だけ。
止めた git・旧版の終了値・標準エラーに出た行番号は、midway.json に固定する(狙いが外れたまま「同じ」にならないようにする)。
文の数がフォルダの深さで変わる件(STEPPED)は、数を除いて固定する。

止め方・番号の伏せ方・フォルダへの替え方は、compare の比較器(check_implement_guard_compare.py)もここの物を使う。
"""
from concurrent.futures import ThreadPoolExecutor
import dataclasses
import json
import os
from pathlib import Path
import re
import resource
import shutil
import signal
import time

SUBS = ('take', 'config-check', 'compare')
SIGNALS = ('TERM', 'HUP', 'SEGV', 'INT', 'PIPE')
WORK = re.compile(rb'\.work-[A-Za-z0-9]{6}')
STREAM = re.compile(rb'(config-stream-\d+-)\d+')
HELPER = re.compile(rb'(?<=/\.work/)tmp\.[A-Za-z0-9]{10}(?=/|$)')     # git に渡す環境を作る、旧版の補助の一時のフォルダ
LINES = re.compile(rb'(?:line |\xe8\xa1\x8c )(\d+)')       # bash の文と ERR の罠の文(「行 <番号>」)の行番号
HANG = 8            # 旧版が終わらない件の、時間の上限(秒)
LANES = 4           # 同時に流す数
LANE_CASES = 30     # 1 つの配置で続けて流す件の数の上限


# ---- compare の比較器と共用する部品 ----

def during(observer, number, change, error):
    """number 番目の git が止まったら change(その git の pid)を呼び、続きへ進める。止まった git は解放を待っているので、
    pid はまだ回収されていない。"""
    def hook(process):
        deadline = time.monotonic() + 100
        try:
            while (pid := observer.stopped(number)) is None:
                if process.poll() is not None or time.monotonic() > deadline:
                    raise error(f'{number} 番目の git に届かない')
                time.sleep(0.003)
            change(pid)
        finally:
            observer.release(number)
    return hook


def mask_notice(stderr, pid):
    """bash が信号で終わった子を知らせる行の番号のうち、信号を送った git の pid と等しい物だけを伏せる(幅は 5 桁にそろえて
    出る。git の標準エラーを引用した文では、行の途中に出る)。ほかの番号はそのまま残るので、比べる所で不一致になる。"""
    return re.sub(rb'(?m)((?:^|: )\S+: line \d+: )%5d (?=\S)' % pid, rb'\1<pid> ', stderr)


def core_limit(value):
    """core の上限。0 と 1 では、core を外の道具へ渡す設定の Linux で、終わり方の状態の core の印が変わる
    (1 は渡さない)。どちらも、作業フォルダへ core のファイルを作らない。"""
    def preexec():
        resource.setrlimit(resource.RLIMIT_CORE, (value, value))
    return preexec


def into_directory(path):
    path.unlink(missing_ok=True)
    path.mkdir()


def mask_record(record):
    """観測器の 1 回の記録の `.work-` の名前(実行ごとに変わる)を伏せ、take の `.work` と同じ字面にする。"""
    def mask(value):
        return WORK.sub(b'.work', value) if isinstance(value, bytes) else value
    out = dict(record, cwd=mask(record.get('cwd') or b''))
    out['argv'] = [mask(a) for a in record['argv']]
    out['env'] = [mask(e) for e in record['env']]
    out['fds'] = {k: dict(v, target=mask(v['target'])) for k, v in record['fds'].items()}
    return out


# ---- 配置と、途中で起こすこと ----

def layout_every_git(T):
    """git の起動の場所の多くを 1 回で通る配置: 下のリポジトリと stash。"""
    def change(world):
        (world.repo / 'a.txt').write_bytes(b'c\n')
        T.git(world.repo, 'stash', '-q')
    return T.with_change(T.layout_submodule, change)


def layout_module_in_index(T):
    """.gitmodules が作業ツリーに無く、index にだけ在る配置(中身を cat-file で読む)。"""
    return T.with_change(T.layout_submodule, lambda world: (world.repo / '.gitmodules').unlink())


def layouts(T):
    return {'every': layout_every_git(T), 'module': layout_module_in_index(T), 'nohead': T.layout_no_head,
            'subnohead': T.layout_sub_no_head, 'unmerged': T.layout_unmerged, 'include': T.layout_include}


def into_link(target):
    def change(path):
        link = path.with_name(path.name + '-link')      # 書き手が間に作り直さないように、名前の付け替え 1 回で替える
        link.symlink_to(target)
        link.replace(path)
    return change


def into_file(body):
    def change(path):
        fresh = path.with_name(path.name + '-new')
        fresh.write_bytes(body)
        fresh.replace(path)
    return change


CHANGES = {'gone': Path.unlink, 'dir': into_directory, 'closed': lambda path: path.chmod(0),
           'empty': into_file(b''), 'null': into_link('/dev/null')}
# 標準入力へのリンク。旧版は、自分が読むパイプへ書き戻し、上限を超えて止まるか、終わらない。Rust では、起動のときに開いた /dev/null を指す
# (どちらの版も、起動した人の標準入力を最初に /dev/null へ替えるので、起動した人のパイプや端末は指さない)
LINKS = {'stdin': into_link('/dev/stdin'), 'fd0': into_link('/proc/self/fd/0')}


# Rust が中身をメモリに持つので、ファイルを変えても結果が変わらない物(どれも作業用のフォルダの一時の物)
IN_MEMORY = re.compile(r'(?:gone|dir|closed|empty|null) \.work/(?:config-(?:before|after)-\d+|config-plan-record|hooks\.list|config-stream(?:-rc)?|untracked\.sel\.z|fsmeta\.(?:old|new)2)$')
# 旧版が、設定ファイルのパスをたどるフォルダ 1 段ごとに 1 行書く物。書けないと、同じ文が段の数だけ出る。段の数は、
# 比較の置き場(HOME の下)の深さで変わるので、文の数は固定しない。出た行番号だけを固定する(1 回も出ない・ほかの行が出る、は違い)
STEPPED = re.compile(r'(?:dir|closed) \.work/config-plan-record$')
# 標準入力へのリンクに替える物。それを書く git の 1 つ前の git で、まだ無い所にリンクを置く。書く git の所で替えると、
# 書き手が元のファイルを開いた後か前かで、旧版の結果が毎回変わる(終わらないか、止まるか)
LINKED = ('.work/context-0-head', '.work/config-keys.z', '.work/module-paths.z')
# 上限つきの読み取りの一時の物。名前は `config-stream-<番号>-<pid>` で、旧版は読めた大きさを書いて読み直す。Rust は大きさを
# メモリに持ち、同じ名前を名前つきパイプに使う。`-rc` は git の終了値で、Rust はメモリに持つ。`-over` は上限を超えたかを
# 見る物で、両方が作る。後の 2 つは git が終わった後に作られるので、git の所で先に置く
CONDITION = ('.work/condition.out', '.work/config-parse/condition', '.work/config-parse/marker')
STREAMS = 'config-stream'
OVER = f'{STREAMS}-over'
# 書いてから読むまでに git の起動が無い、メモリに持つ物。書いた後には替えられないので、
# 旧版が書くより前の git の所で、フォルダを先に置く
AHEAD = ('.work/untracked.sel.z', '.work/hooks.list', '.work/fsmeta.old2', '.work/fsmeta.new2')
GUARD_ENV = '.work/git-env.z'     # git に渡す環境の組。補助の中の git の所で替えると、読み直す所で止まる
ENDLESS = ('.work/config-keys.z', f'.work/{OVER}')     # git が何も書かないとき、旧版が終わらない物
# 同じ時点で起こす、本当の変化 {名前: (変えるファイル, 足す中身)}。sub の付く 2 つは、下のリポジトリの物(リンクの件だけで使う)
REAL = {'config': ('.git/config', b'[z]\n\tz = 1\n'), 'file': ('a.txt', b'z\n'),
        'subconfig': ('.git/modules/sub/config', b'[z]\n\tz = 1\n'), 'subfile': ('sub/x', b'z\n')}


def folders(place, name):
    """記録の中の、作業用のフォルダ(name が .work のとき)か snapshot。"""
    return [p for p in place.glob('guard-*/.work*' if name == '.work' else f'guard-*/{name}') if p.is_dir()]


def act(what, world, leader, pid, absent=False):
    """what を起こす。`<信号>`=止めた git へ送る。`hold <フォルダ> <信号>`=rm が消せない物を置いて、本体へ送る。
    `gone・dir・closed <名前>`=作業用のフォルダか snapshot の中のファイルを変える。"""
    place = world.xdg / 'dev-workflow'
    words = what.split(' ')
    if len(words) == 1:
        os.kill(pid, getattr(signal, 'SIG' + what))
        return
    if words[0] == 'hold':
        found = folders(place, words[1])
        for folder in found:
            held = folder / 'held'
            held.mkdir()
            (held / 'x').write_bytes(b'')
            held.chmod(0o500)
        os.kill(leader, getattr(signal, 'SIG' + words[2]))
    else:
        head, name = words[1].split('/', 1)
        found = [folder / name for folder in folders(place, head)]
        if name.startswith(STREAMS):
            found = [Path(f'{path}{name[len(STREAMS):]}') for folder in folders(place, head) for path in folder.glob('config-stream-*')
                     if re.fullmatch(r'config-stream-\d+-\d+', path.name)]
        if absent:              # メモリに持つ物は、Rust の作業用のフォルダに無い(在れば、件の前提が変わった)
            found = [path for path in found if not os.path.lexists(path)]
            if len(found) != 1:
                raise RuntimeError(f'{what}: Rust がこのファイルを作った')
            if words[0] in ('gone', 'closed'):      # 無い物には起こせない。ほかは、Rust が使わないことを見るために置く
                return
        for path in found:
            (CHANGES | LINKS)[words[0]](path)
    if len(found) != 1:
        raise RuntimeError(f'{what}: 当たった物が {len(found)} 個')


# ---- 流す ----

class Lane:
    """1 つの配置。続けて流し、記録と残り物は件ごとに消す(config-check の記録は、旧版の take で 1 回だけ作る)。"""

    def __init__(self, T, base, sub, layout):
        base.mkdir(parents=True)
        self.T, self.sub = T, sub
        self.world = layouts(T)[layout](base / 'w')
        self.observer = T.OBS.Observer(base / 'git', tools=('git',))
        self.copies = T.OBS.Observer(base / 'cp', tools=('cp',))     # git の番号に混ぜない
        self.world.path_prefix = [str(self.observer.bin), str(self.copies.bin)]
        # /etc/gitconfig の有無は機械で違い、あると git の起動が 1 回増える。機械の物は読ませない(無いファイルを指す)。
        self.env = T.side_env(self.world, {'GIT_CONFIG_SYSTEM': str(base / 'no-system.cfg')})
        self.argv = self.real_argv = self.state = self.kept = None
        if sub != 'take':
            run = T.run_take(self.world, True, self.observer, env_entries=self.env)
            if run.result.code != 0:
                raise T.Mismatch(f'旧版の take が失敗した({run.result.code}): {run.result.stderr[-300:]!r}')
            record, self.state = T.stdout_fields(run.result), run.state
            self.argv, self.real_argv = (T.reader_argv(sub, self.world, record, [code] if sub == 'compare' else []) for code in '01')

    def clear(self):
        place = self.world.xdg / 'dev-workflow'
        for path in list(place.iterdir()) if self.state is None and place.is_dir() else Path(self.state or place).glob('.work-*'):
            self.T.A.make_writable(path)
            shutil.rmtree(path) if path.is_dir() else path.unlink()

    def watch(self, count):
        """旧版を 1 回流し、count 回の git の起動ごとに止めて、変えられるファイルの一覧を集める(件の一覧を作る用)。"""
        out, names = [], ('.work', 'snapshot') if self.sub == 'take' else ('.work',)     # 読み手は、出来た記録を変えない

        def look(process):
            for number in range(1, count + 1):
                during(self.observer, number, lambda pid: out.append(in_work(self.world, names)), self.T.Mismatch)(process)
        self.T.run_take(self.world, True, self.observer, env_entries=self.env, argv=self.argv,
                        stop_at=range(1, count + 1), during=look)
        self.clear()
        return out

    def once(self, legacy, at=0, what=None, absent=False, timeout=120, also=None):
        """1 回流して、番号と名前をそろえた結果を返す。also は、同じ時点で起こす本当の変化(流した後に戻す)。
        `compare` は、変化を終了値に出すために、作業が失敗したこと(`--run-rc 1`)にして流す。"""
        if also is None:
            return self._once(legacy, at, what, absent, timeout, self.argv, lambda: None)
        path, more = self.world.repo / REAL[also][0], REAL[also][1]
        body, when = path.read_bytes(), path.stat()
        try:
            return self._once(legacy, at, what, absent, timeout, self.real_argv, lambda: path.write_bytes(body + more))
        finally:
            path.write_bytes(body)
            os.utime(path, ns=(when.st_atime_ns, when.st_mtime_ns))

    def _once(self, legacy, at, what, absent, timeout, argv, real):
        T, leader, killed, extra = self.T, [], [], {}
        if at:
            def change(pid):
                real()
                if what:
                    act(what, self.world, leader[0], pid, absent)
                killed.append(pid)
            hook = during(self.observer, at, change, T.Mismatch)

            def start(process):
                leader.append(process.pid)
                hook(process)
            extra = {'stop_at': (at,), 'during': start}
        run = T.run_take(self.world, legacy, self.observer, env_entries=self.env, argv=argv, preexec=core_limit(1),
                         timeout=timeout, **extra)
        run.state = self.state or run.state
        run.records = [mask_record(r) for r in run.records]
        out, err = (WORK.sub(b'.work', text) for text in (run.result.stdout, run.result.stderr))
        for pid in killed if what in SIGNALS or what == 'KILL' else ():
            err = mask_notice(err, pid)
        run.result = dataclasses.replace(run.result, stdout=out, stderr=err)
        run.places = [(i, STREAM.sub(rb'\1<pid>', HELPER.sub(b'git-env.d', WORK.sub(b'.work', name))), *rest) for i, name, *rest in T.place_entries(self.world)]
        run.ids = T.run_ids(run)
        self.clear()
        return run

    def outcome(self, at, what, also=None):
        """旧版の 1 回を、固定する形で返す。終わらない件の終了値は None。"""
        hangs = what.split(' ')[0] in LINKS and what.endswith(ENDLESS)
        try:
            old = self.once(True, at, what, timeout=HANG if hangs else 120, also=also)
            code, found, records = old.result.code, lines(old), old.records
        except self.T.Mismatch as error:
            if not hangs or '時間切れ' not in str(error):
                raise
            self.clear()
            old, code, found, records = None, None, [], self.observer.records()
        if STEPPED.match(what):
            found = sorted(set(found))
        return old, {'git': words(records[at - 1]) if len(records) >= at else None, 'rc': code, 'lines': found}

    @property
    def plain(self):
        """何も変えない旧版の 1 回。"""
        if self.kept is None:
            self.kept = self.once(True)
        return self.kept


def lines(run):
    return [int(n) for n in LINES.findall(run.result.stderr)]


def words(record):
    """起動の見分けに使う引数(`--no-pager` などの共通の指定・パス・ハッシュ値を除いた、最後の 4 つ)。"""
    plain = [os.fsdecode(a) for a in record['argv'][1:] if re.fullmatch(rb'[-a-zA-Z][-a-zA-Z.:=]*', a)]
    return ' '.join(plain[-4:])


def twin(lane, case):
    """`rust` のある件で、Rust の結果と比べる旧版の 1 回。"""
    word, name = case['what'].split(' ')
    if word in LINKS:           # Rust でのリンクの先と同じ、/dev/null へのリンクを置いた旧版
        return lane.once(True, case['at'], f'null {name}', also=case.get('also'))
    if 'also' in case:          # 本当の変化だけを起こした旧版
        return lane.once(True, case['at'], also=case['also'])
    return lane.plain


def judge(T, lane, case, old, got, new):
    """1 件の問題の一覧。got は旧版の結果を固定した形にした物。"""
    problems, want = [], {key: case[key] for key in got}
    if got != want:
        problems.append(f'旧版の結果が固定と違う: {got}(固定 {want})')
    if 'rust' in case:
        old = twin(lane, case)
        if old.result.code != case['rust']:
            problems.append(f'比べる旧版の終了値が固定と違う: {old.result.code}(固定 {case["rust"]})')
    T.compare_runs(old, new, lane.world, problems)
    if sorted(old.places) != sorted(new.places):
        problems.append(f'残った物: 旧版だけ {sorted(set(old.places) - set(new.places))[:6]} / Rust だけ '
                        f'{sorted(set(new.places) - set(old.places))[:6]}')
    return problems


def chunks(cases):
    """[(sub, 配置, 件の列)]。同じ配置の件を、続けて流す単位に分ける。"""
    groups = {}
    for case in cases:
        groups.setdefault((case['sub'], case['layout']), []).append(case)
    out = []
    for (sub, layout), items in groups.items():
        parts = -(-len(items) // LANE_CASES)
        out += [(sub, layout, items[i::parts]) for i in range(parts)]
    return out


def run(T, root, outcome, fixed):
    started = time.monotonic()
    cases = json.loads(Path(fixed).read_text())['cases']

    def flow(job):
        number, (sub, layout, items) = job
        found, count = [], 0
        try:
            lane = Lane(T, Path(root) / 'midway' / str(number), sub, layout)
        except Exception as error:  # noqa: BLE001 - 1 つの配置の失敗で、残りを止めない。
            return [f'途中/{sub}/{layout}: 配置を作れない: {type(error).__name__}: {error}'], 0
        for case in items:
            also = case.get('also')
            label = f'途中/{sub}/{layout}/git {case["at"]}/{case["what"]}' + (f'/本当の変化 {also}' if also else '')
            try:
                # リンクに替えた旧版の結果は、変化の無い件で固定してある。組み合わせでは、比べる旧版と Rust だけを流す
                old, got = (None, {}) if paired_link(case) else lane.outcome(case['at'], case['what'], also)
                absent = IN_MEMORY.match(case['what']) is not None and not case['what'].endswith(f'/{STREAMS}')
                problems = judge(T, lane, case, old, got, lane.once(False, case['at'], case['what'], absent, also=also))
            except Exception as error:  # noqa: BLE001 - 1 件の失敗で、残りを止めない。
                problems = [f'{type(error).__name__}: {error}']
                lane.clear()
            count += not problems
            found += [f'{label}: {text}' for text in problems[:6]]
        return found, count
    with ThreadPoolExecutor(LANES) as pool:
        for failures, count in pool.map(flow, enumerate(chunks(cases))):
            outcome.failures += failures
            outcome.count += count
    outcome.seconds += time.monotonic() - started


# ---- 件の一覧を作る(旧版だけを流す。開発用) ----

def in_work(world, names):
    """作業用のフォルダ(と、作りかけの snapshot)の中のファイルの {名前: 大きさ}。測る対象の、変えられる物の一覧。"""
    out = {}
    for name in names:
        for folder in folders(world.xdg / 'dev-workflow', name):
            for path in folder.rglob('*'):
                # 補助の一時のフォルダの中の物は、Rust がメモリに持つ(途中で替える形は、比較の前提の外)
                if path.is_file() and not path.is_symlink() and 'config-stream' not in path.name \
                        and not HELPER.search(b'/.work/' + os.fsencode(path.parent.name)):
                    out[f'{name}/{path.relative_to(folder)}'] = path.stat().st_size
    return out


def plan(lane, layout):
    """[(git の番号, 起こすこと)]。3 つ目の値は、件に足す条件。一時の物を消す件には、同じ時点の本当の変化との組み合わせも足す。"""
    if layout == 'every':
        found = events(lane, layout)
        return found + [(at, what, {'also': also}) for at, what, *_ in found if what.startswith(('gone ', f'null .work/{STREAMS}')) and IN_MEMORY.match(what)
                        for also in (('config', 'file') if lane.sub == 'compare' else ('config',))]
    return events(lane, layout)


def links(lane, records, watched):
    """作業用のファイルを、標準入力へのリンクに替える件。`compare` では、上限を超えたかを見る物も替える。"""
    out = []
    for name in LINKED:
        before = next((at for at, now in enumerate(watched) if name in now), 0)     # それを書く git の、1 つ前の番号
        out += [(before, f'{word} {name}') for word in LINKS if before]
    if lane.sub == 'compare':
        out.append((first_stream(records), f'fd0 .work/{OVER}'))
    # 本当の変化との組み合わせ。替えなくても 0 で終わる時点の件と、照合が済んだ後の変化は入れない
    return out + [(at, what, {'also': also}) for at, what in out for also in REAL
                  if what.endswith('-head') or lane.sub == 'compare' and also != 'subconfig']


def paired_link(case):
    """標準入力へのリンクと、本当の変化の組み合わせか。"""
    return 'also' in case and case['what'].split(' ')[0] in LINKS


def first_stream(records):
    """上限つきの読み取りの 1 つ目の git の番号。"""
    return next(at for at, record in enumerate(records, 1) if {b'ls-files', b'--stage'} <= set(record['argv']))


def streams(records):
    """上限つきの読み取りの一時の物を、開けない・フォルダ・/dev/null へのリンクに替える件。"""
    names = (f'closed .work/{STREAMS}', f'null .work/{STREAMS}', f'dir .work/{STREAMS}-rc', f'null .work/{STREAMS}-rc')
    return [(first_stream(records), what) for what in names]


def ahead(records, watched):
    """メモリに持つ物の所に、先にフォルダを置く件。旧版が書くより前の git の所で置く。"""
    last = max(at for at, record in enumerate(records, 1) if {b'ls-files', b'-o'} <= set(record['argv']))
    found = [(next((at for at, now in enumerate(watched) if name in now), last), name) for name in AHEAD]
    return [(at, f'dir {name}') for at, name in found if at]


def remade(at, now):
    """メモリに持つ物(設定を読む前後の控え)を、空のファイルか /dev/null へのリンクに替える件。"""
    return [(at, f'{word} {name}') for name in sorted(now) for word in ('empty', 'null')
            if IN_MEMORY.match(f'{word} {name}') and name.startswith('.work/config-') and now[name]]


def events(lane, layout):
    records = lane.once(True).records
    count = range(1, len(records) + 1)
    if lane.sub == 'compare':
        watched = lane.watch(len(records))
        out, seen = links(lane, records, watched) + streams(records) + ahead(records, watched), {}
        for at, now in zip(count, watched):
            out += [(at, f'{word} {name}') for name in sorted(now) for word in ('gone', 'dir')
                    if IN_MEMORY.match(f'{word} {name}') and seen.get(name) != now[name]]
            # 取り直した 5 つのファイル。git が標準出力へ書いている途中の物も替える
            out += [(at, f'{word} {name}') for name in sorted(now) for word in ('gone', 'dir', 'closed')
                    if name.startswith('.work/new/') and seen.get(name) != now[name]]
            out += [(at, f'{word} {GUARD_ENV}') for word in ('gone', 'dir', 'closed')
                    if GUARD_ENV in now and seen.get(GUARD_ENV) != now[GUARD_ENV]]
            seen = now
            out += remade(at, now)
        return out
    if layout != 'every':       # ほかの配置では、every で通らない起動だけ
        rare = ('cat-file', 'hash-object', '-u')
        out = [(at, 'KILL') for at in count if any(os.fsencode(w) in records[at - 1]['argv'] for w in rare)]
        if layout == 'unmerged':        # 空かを、リンクの先で見る。リンクそのものの大きさは 0 でない
            found = [at for at, now in zip(count, lane.watch(len(records))) if '.work/unmerged.z' in now]
            out += [(at, 'null .work/unmerged.z') for at in found[:1]]
        if layout == 'include':         # 条件つきの include を確かめる git が読み書きする物
            found = [(at, name) for at, now in zip(count, lane.watch(len(records))) for name in CONDITION if name in now]
            out += [(at, f'{word} {name}') for at, name in found for word in ('gone', 'dir', 'closed')]
        return out
    out = [(at, 'KILL') for at in count] + [(at, SIGNALS[at % len(SIGNALS)]) for at in count]
    # 罠が既定へ戻った副シェルの中の git(行 1728)では、知らせの行の形がほかと違う
    out += [(at, word) for at in count if b'--show-origin' in records[at - 1]['argv'] for word in ('TERM', 'HUP', 'SEGV')
            if (at, word) not in out]
    if lane.sub != 'take':
        out += [(at, SIGNALS[(at + 2) % len(SIGNALS)]) for at in count]
    stops = [at for at in count if records[at - 1]['argv'][-1] in (b'HEAD', b'-z')]
    for at in (stops[0], stops[-1]):
        for folder in ('.work', 'snapshot') if lane.sub == 'take' else ('.work',):
            out += [(at, f'hold {folder} {word}') for word in ('TERM', 'INT', 'HUP')]
    seen, watched = {}, lane.watch(len(records))
    out += links(lane, records, watched) + streams(records) + (ahead(records, watched) if lane.sub == 'take' else [])
    for at, now in zip(count, watched):       # 前の git から変わった物だけを、1 回ずつ変える
        # git の出力がパイプのときの空のファイルは、パイプの右側がこれから書く保存先。変えるのと書くのの、どちらが
        # 先になるかで、旧版の文が毎回変わる。git に渡す環境の組は、補助が始まる前に開いてあるので、空でも変わらない
        piped = records[at - 1]['fds'][1]['kind'] != 'file'
        changed = [name for name in sorted(now) if seen.get(name) != now[name] and (now[name] or not piped or name == GUARD_ENV)]
        out += [(at, f'{word} {name}') for name in changed for word in ('gone', 'dir', 'closed')] + remade(at, now)
        seen = now
    return out


def measure(T, root, fixed, subs=SUBS):
    """件の一覧を作り、旧版の結果を書く。ファイルを変えても結果が変わらない件は外す。
    消せば開けなくなる物は、権限を外す件(closed)を重ねない。"""
    def table(job):
        number, (sub, layout, items) = job
        lane, out = Lane(T, Path(root) / 'measure' / str(number), sub, layout), []
        plain = lane.plain.result
        for case in items:
            old, got = (None, {}) if paired_link(case) else lane.outcome(case['at'], case['what'], case.get('also'))
            if ' ' in case['what'] and old and (old.result.code, old.result.stderr) == (plain.code, plain.stderr):
                continue
            case |= got
            if case['what'].split(' ')[0] in LINKS or IN_MEMORY.match(case['what']):
                case['rust'] = twin(lane, case).result.code
            out.append(case)
        return out
    jobs = [('take', name) for name in layouts(T)] + [('config-check', name) for name in layouts(T) if name != 'unmerged']
    jobs = [job for job in [*jobs, ('compare', 'every')] if job[0] in subs]
    with ThreadPoolExecutor(LANES) as pool:
        plans = pool.map(lambda job: plan(Lane(T, Path(root) / 'plan' / '-'.join(job), *job), job[1]), jobs)
        cases = [{'sub': sub, 'layout': layout, 'at': at, 'what': what, **(more[0] if more else {})}
                 for (sub, layout), found in zip(jobs, plans) for at, what, *more in found]
        done = [case for part in pool.map(table, enumerate(chunks(cases))) for case in part]
    gone = {(c['sub'], c['layout'], c['at'], c['what'][5:]) for c in done if c['what'].startswith('gone ')}
    done = [c for c in done if not c['what'].startswith('closed ') or (c['sub'], c['layout'], c['at'], c['what'][7:]) not in gone]

    def key(case):
        return tuple(case.get(k) for k in ('sub', 'layout', 'at', 'what', 'also'))
    order = {key(case): i for i, case in enumerate(cases)}
    done.sort(key=lambda case: order[key(case)])
    rows = ',\n'.join('  ' + json.dumps(case, ensure_ascii=False) for case in done)
    Path(fixed).write_text('{"cases": [\n' + rows + '\n]}\n')
