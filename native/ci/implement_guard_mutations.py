#!/usr/bin/env python3
"""S3I-A: Rust のソースへ変異を 1 つずつ当てたコピーをビルドし、比較器と旧 selftest の Rust 流しが落ちることを
確かめる(selftest の群 L の代わり)。CI では流さない。実装担当が流し、結果を Issue に記録する。

変異は native/ci/implement_guard_fixtures/mutations/<記号>-<名前>.patch(リポジトリ直下からの git apply)。
  a: ダイジェストの照合を外す / f: チェックの正規化で任意の 1 文字を受ける / m: `..` の正規化を外す /
  e: R4R の段の検査を外す(旧版の変異 e と同じく、親のリンクを辿らない開き方〈O_NOFOLLOW〉と、段ごとの確かめ
     〈check_chains〉の両方を外す)
take の比較器で見張る 8 つ(t-<名前>.patch。S3I-B #475 の 7 つと、#580 の t-linked):
  t-unmerged: unmerged の検査を外す / t-limit: 上限の検査を外す / t-mark: 書いた印の確かめを外す /
  t-digest: ダイジェストの対象を減らす(snapshot の 4-meta.txt を数えない) / t-index: 使い捨てのインデックスをやめる /
  t-budget-read: 設定本文の累積の読み取りの上限を外す(旧版の `# MUT:p` と同じ考え。旧 selftest M23 の代わり) /
  t-budget-git: 実効の git の予定の読み取りの予約を外す(旧版の `# MUT:r` と同じ考え。旧 selftest M24 の代わり)
  t-linked: compare の途中で作業用のファイルがリンクに替わっていたら、変化が無かったことにする(#580)
  この 8 つは、表 TAKE_TARGETS の見張り(take の比較器の群・Rust 流しの旧 selftest の ID・Rust の単体テスト)の
  全部が落ちることを見る。どれかが落ちなければ、その変異は生き残った(不合格)。
S3I-C #476 の config-check・compare 用の 9 つ(c-<名前>.patch):
  c-hooks-skip: hooks の照合を飛ばす / c-config-skip: 設定の照合を飛ばす / c-order: 使用先の照合を hooks の照合より
  前に置く / c-dir-id: フォルダの番号の違いを許す / c-digest: 中身の sha256 の違いを許す / c-missing-link: `missing` の
  途中のリンクを許す / c-submodule: 記録に無い下のリポジトリを許す / c-oid: `.gitmodules` の blob の OID の違いを許す /
  c-git-used: `GIT_USED` を立てない
  表 COMPARE_TARGETS の見張り(S3I-C の比較器の群・Rust 流しの旧 selftest の ID)の全部が落ちることを見る。
  旧 selftest の包みは compare だけを Rust へ、config-check を旧版へ渡す(compare だけの見落としを見る)。
S3I-C2 #579 の compare の取り直しと判定用の 16 個(r-<名前>.patch):
  r-diff・r-status・r-contexts・r-manifest・r-removed・r-taskmd・r-head・r-index・r-refs・r-stash: それぞれの要素の
  比較を飛ばす / r-scope: compare の側だけ、タスク本文のパスを渡さない / r-judge: 変化があっても fallback にする /
  r-backup: 退避のコピーの確かめを必ず ok にする / r-sanitize: 表示の置き換えを外す / r-recheck: 取り直しの後の hooks と
  設定の再照合を外す / r-unmerged: compare の unmerged の検査を外す
  表 RETAKE_TARGETS の群で、compare の読みが旧版と違うことを見る。Rust の単体テストだけが落ちる変異は合格に数えない。
  件の準備の失敗(take の失敗・旧版と Rust の take の記録の違いを含む)が 1 つでもあれば「変異の誤り」で不合格。
各変異で「当てたことを確かめる(patch が当たる・ビルドが通る)」「狙った群の比較が不一致を出す」「Rust 流しの
selftest の狙ったケースが FAIL を出す」の 3 つを見る。どれかが落ちなければ、その変異は生き残った(不合格)。

使い方(リポジトリ直下。基準の容器・Python 3.10 系・root 以外・cargo 1.99.1):
  python3 -B native/ci/implement_guard_mutations.py [--only <記号>]
"""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
MUTATIONS = Path(__file__).with_name('implement_guard_fixtures') / 'mutations'
# 記号 → 比較器の群(selftest は Rust 流しの全部の範囲を流し、許す失敗の一覧の外の FAIL を数える)
TARGETS = {
    'a': '保護領域の確かめ',
    'f': 'taskmd-diff',
    'm': '保護領域の確かめ',
    'e': 'restore-taskmd',
}
# take の変異 → (take の比較器の群, Rust 流しの旧 selftest の ID, 落ちるはずの Rust の単体テストの名前)
TAKE_TARGETS = {
    't-unmerged': (('失敗',), (), ()),
    't-limit': (('失敗',), (), ()),
    't-mark': (('失敗',), (),
               ('implement_guard::take_tests::take_faults_match_the_measured_old_version',)),
    't-digest': (('記録',), (), ()),
    't-index': (('記録',), (), ()),
    't-budget-read': (('設定の出典',), ('M23',), ()),
    't-budget-git': (('設定の出典',), ('M24',), ()),
    't-linked': (('途中',), (), ()),
}
# config-check・compare の変異 → (S3I-C の比較器の群の名前の先頭の列, Rust 流しの旧 selftest の ID)
COMPARE_TARGETS = {
    'c-hooks-skip': (('D ',), ('D3', 'G')),
    'c-config-skip': (('B ',), ('M2',)),        # M7 は config-check だけを流すので、compare の見張りにならない
    'c-order': (('D ',), ()),
    'c-dir-id': (('B ', 'F '), ()),
    'c-digest': (('B ',), ()),
    'c-missing-link': (('C ',), ()),
    'c-submodule': (('E ',), ()),
    'c-oid': (('E ', 'F '), ()),
    'c-git-used': (('E ',), ()),
}
# compare の取り直しと判定の変異 → 落ちるはずの、S3I-C の比較器の群の名前の先頭の列
RETAKE_TARGETS = {
    'r-diff': ('M ',),
    'r-status': ('M ',),
    'r-contexts': ('M ',),
    'r-manifest': ('M ',),
    'r-removed': ('M ',),
    'r-taskmd': ('M ',),
    'r-scope': ('M ',),
    'r-head': ('M ',),
    'r-index': ('M ',),
    'r-refs': ('M ',),
    'r-stash': ('M ',),
    'r-judge': ('L 判定',),
    'r-backup': ('N ',),
    'r-sanitize': ('P ',),
    'r-recheck': ('O 取り直しの失敗',),
    'r-unmerged': ('M ',),
}
EXPECTED = 37       # 4 + TAKE_TARGETS + COMPARE_TARGETS + RETAKE_TARGETS


def tracked_files():
    done = subprocess.run(['git', '-C', str(ROOT), 'ls-files', '-z'], capture_output=True, check=True)
    return [Path(os.fsdecode(p)) for p in done.stdout.split(b'\0') if p]


def make_copy(base):
    """追跡しているファイルを写し、コピーの中だけで git に足す(build.rs が追跡の一覧を読む)。"""
    copy = base / 'copy'
    for rel in tracked_files() + untracked_needed():
        source = ROOT / rel
        if not source.exists() and not source.is_symlink():
            continue
        target = copy / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.is_symlink():
            os.symlink(os.readlink(source), target)
        else:
            shutil.copy2(source, target)
    lib = copy / 'native/crates/platform/src/lib.rs'
    text = lib.read_text()
    if 'pub mod implement_guard;' not in text:
        lib.write_text(text + '\n/// S3I-A専用(変異のコピーの中だけ)。\npub mod implement_guard;\n')
    for args in (['init', '-q'], ['add', '-A']):
        subprocess.run(['git', '-C', str(copy), *args], check=True, capture_output=True,
                       env={**os.environ, 'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_CONFIG_SYSTEM': '/dev/null'})
    return copy


def untracked_needed():
    """まだ追跡していない S3I-A の専用ファイル(共有ファイルの段の前は、作業ツリーにだけある)。"""
    done = subprocess.run(['git', '-C', str(ROOT), 'ls-files', '-z', '--others', '--exclude-standard', '--', 'native'],
                          capture_output=True, check=True)
    return [Path(os.fsdecode(p)) for p in done.stdout.split(b'\0') if p]


def build(copy, target_dir):
    env = {**os.environ, 'CARGO_TARGET_DIR': str(target_dir)}
    done = subprocess.run(['cargo', 'build', '--locked', '-p', 'dev-workflow-cli', '--example', 'implement_guard_contract'],
                          cwd=copy / 'native', env=env, capture_output=True)
    if done.returncode:
        raise AssertionError('変異のビルドが通らない: ' + done.stderr.decode(errors='replace')[-2000:])
    return Path(target_dir) / 'debug/examples/implement_guard_contract'


def comparator_fails(copy, fixture, group):
    done = subprocess.run([sys.executable, '-B', str(copy / 'native/ci/check_implement_guard.py'), '--fixture', str(fixture),
                           '--groups', group], capture_output=True, timeout=3600)
    text = done.stdout.decode(errors='replace') + done.stderr.decode(errors='replace')
    match = re.search(r'群 ' + re.escape(group) + r': 比べた \d+ 件・不一致 (\d+) 件', text)
    if not match:
        raise AssertionError(f'比較器の結果の行が無い: {text[-1500:]}')
    return int(match.group(1))


def allowed_lines(copy):
    data = json.loads((copy / 'native/ci/implement_guard_fixtures/selftest_allowed.json').read_text(encoding='utf-8'))
    return {(e['case'], e['line']) for e in data}


def selftest_ids(copy):
    text = (copy / 'native/ci/check_implement_guard.py').read_text(encoding='utf-8')
    match = re.search(r"SELFTEST_IDS = \(([^)]*)\)", text)
    return [item.strip().strip("'") for item in match.group(1).split(',') if item.strip()]


def selftest_fails(copy, fixture, base):
    """S3I-A の Rust 流し(S3I-B #475 から take も Rust へ渡す。比較器の包みと同じ)。"""
    log = base / 'wrapper.log'
    wrapper = base / 'wrapper.sh'
    old = copy / 'plugins/dev-workflow/skills/do-task/scripts/implement-guard.sh'
    wrapper.write_text('#!/usr/bin/env bash\ncase "${1-}" in\n  config-check|compare) exec bash \'%s\' "$@" ;;\n'
                       '  *) printf \'%%s\\n\' "${1-<none>}" >> \'%s\'; exec \'%s\' "$@" ;;\nesac\n' % (old, log, fixture))
    wrapper.chmod(0o755)
    done = subprocess.run(['bash', str(copy / 'plugins/dev-workflow/skills/do-task/scripts/implement-guard-selftest.sh'),
                           '--only', ','.join(selftest_ids(copy))], env={**os.environ, 'IMPLEMENT_GUARD': str(wrapper)},
                          capture_output=True, timeout=3600, stdin=subprocess.DEVNULL)
    allowed = allowed_lines(copy)
    key = load_module(copy / 'native/ci/check_implement_guard.py', 'mutation_s3ia').selftest_text_key
    failures = 0
    for line in done.stdout.decode(errors='replace').splitlines():
        match = re.match(r'^FAIL  (\S+) (.*)$', line)
        if match and (match.group(1), key(match.group(2))) not in allowed:
            failures += 1
    return failures, log.exists()


def load_module(path, name):
    import importlib.util
    sys.path.insert(0, str(path.parent))
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def take_group_failures(copy, fixture, group):
    # --require-strace: t-mark を見張るケースは strace で差し替える(流せない環境で「落ちた」と数えないよう、下で分ける)
    done = subprocess.run([sys.executable, '-B', str(copy / 'native/ci/check_implement_guard_take.py'), '--fixture',
                           str(fixture), '--group', group, '--skip-selftest', '--require-strace'], capture_output=True, timeout=3600)
    text = done.stdout.decode(errors='replace') + done.stderr.decode(errors='replace')
    match = re.search(r'群 ' + re.escape(group) + r': 比べた \d+ 件・失敗 (\d+) 件', text)
    if not match:
        raise AssertionError(f'take の比較器の結果の行が無い: {text[-1500:]}')
    if '(--require-strace)' in text:
        raise AssertionError('strace が無いか使えない(変異の確かめは strace のある環境で流す)')
    return int(match.group(1))


def take_selftest_problems(copy, fixture, base, ids):
    """take の比較器の Rust 流しを、決めた ID だけで流す(許す FAIL は、その ID の行だけに絞る)。"""
    C = load_module(copy / 'native/ci/check_implement_guard_take.py', 'mutation_take')
    root = base / 'take-selftest'
    root.mkdir()
    log = root / 'rust-launches.log'
    wrapper = root / 'wrapper.sh'
    C.write_wrapper(wrapper, fixture, log)
    old = C.A.run_selftest(None, list(ids), root)
    rust = C.A.run_selftest(wrapper, list(ids), root, log)
    data = json.loads((copy / 'native/ci/implement_guard_take_fixtures/selftest_allowed.json').read_text(encoding='utf-8'))
    allowed = {(e['case'], e['line']) for e in data['items'] if e['case'] in ids}
    return selftest_detections(old, rust, allowed, C.A.selftest_text_key)


def selftest_detections(old, rust, allowed, text_key):
    """旧 selftest の 2 通りの流しから、Rust 流しの、許す一覧の外の FAIL だけを返す。旧版流しの不合格・ケースの並びの違い・
    確かめの行の数の違い・Rust の起動が 0 回のケースは、見張りが落ちたのではなく変異の誤りなので、AssertionError にする。"""
    wrong = [] if [r[0] for r in old] == [r[0] for r in rust] and rust else ['ケースの並びが違うか、ケースが無い']
    found = []
    for (case_id, old_lines, _), (_, new_lines, launches) in zip(old, rust):
        wrong += [f'{case_id}: 旧版流しの不合格: {text}' for verdict, _, text in old_lines if verdict != 'PASS']
        if len(old_lines) != len(new_lines) or not old_lines:
            wrong.append(f'{case_id}: 確かめの行の数が違うか 0(旧 {len(old_lines)} / Rust {len(new_lines)})')
        if launches < 1:
            wrong.append(f'{case_id}: Rust の起動が 0 回')
        found += [f'{case_id}: {text}' for verdict, cid, text in new_lines
                  if verdict == 'FAIL' and (cid, text_key(text)) not in allowed]
    if wrong:
        raise AssertionError(f'変異の誤り: 旧 selftest の流しが成り立たない: {wrong[:5]}')
    return found


def unit_tests_fail(copy, target_dir):
    env = {**os.environ, 'CARGO_TARGET_DIR': str(target_dir)}
    done = subprocess.run(['cargo', 'test', '--locked', '-p', 'dev-workflow-cli', '--example', 'implement_guard_contract'],
                          cwd=copy / 'native', env=env, capture_output=True, timeout=3600)
    return failed_tests(done.returncode, done.stdout.decode(errors='replace'), done.stderr.decode(errors='replace'))


def failed_tests(code, stdout, stderr):
    """cargo test の結果から、落ちたテストの名前の一覧を返す。テストが流れずに終わった失敗(コンパイルの失敗など)は、
    見張りが落ちたのではなく変異の誤りなので、AssertionError にする。"""
    results = re.findall(r'^test result: (ok|FAILED)\.', stdout, re.M)
    if not results:
        raise AssertionError(f'変異のコピーの単体テストが流れない(変異の誤り。終了値 {code}): {stderr[-2000:]}')
    failed = re.findall(r'^test (\S+)(?: - should panic)? \.\.\. FAILED$', stdout, re.M)
    if (code != 0) != ('FAILED' in results) or bool(failed) != ('FAILED' in results):
        raise AssertionError(f'cargo test の終了値 {code} と結果の行が合わない: {stdout[-2000:]}')
    return failed


def unit_test_problems(name, expected, failed):
    """決めた単体テストの全部が落ちたか(ほかのテストが落ちただけでは、見張りが働いたと見ない)。"""
    return [f'{name}: Rust の単体テスト {test} が落ちない(生き残った。落ちたのは {failed})'
            for test in expected if test not in failed]


def run_take_one(patch, base):
    name = patch.name[:-len('.patch')]
    groups, ids, tests = TAKE_TARGETS[name]
    copy = make_copy(base)
    applied = subprocess.run(['git', '-C', str(copy), 'apply', '--unidiff-zero', str(patch)], capture_output=True)
    if applied.returncode:
        return f'{name}: 当たらない(patch の誤り): ' + applied.stderr.decode(errors='replace')
    fixture = build(copy, base / 'target')
    seen = []
    problems = []
    for group in groups:
        failures = take_group_failures(copy, fixture, group)
        seen.append(f'take の比較器の失敗 {failures} 件({group})')
        if failures == 0:
            problems.append(f'{name}: take の比較器の群 {group} が落ちない(生き残った)')
    if ids:
        found = take_selftest_problems(copy, fixture, base, ids)
        seen.append(f'Rust 流しの旧 selftest の問題 {len(found)} 件({",".join(ids)})')
        if not found:
            problems.append(f'{name}: Rust 流しの旧 selftest({",".join(ids)})が落ちない(生き残った)')
    if tests:
        failed = unit_tests_fail(copy, base / 'target')
        seen.append(f'Rust の単体テストの失敗 {len(failed)} 件({", ".join(failed[:3])})')
        problems.extend(unit_test_problems(name, tests, failed))
    print(f'S3I-B 変異 {name}: ' + '・'.join(seen), flush=True)
    return '; '.join(problems) or None


def run_compare_group(copy, fixture, group):
    """S3I-C の比較器の群(名前の先頭が group)を流す。(stdout, stderr)。"""
    done = subprocess.run([sys.executable, '-B', str(copy / 'native/ci/check_implement_guard_compare.py'), '--fixture',
                           str(fixture), '--group', group, '--skip-self-tests', '--require-strace'],
                          capture_output=True, timeout=3600)
    return done.stdout.decode(errors='replace'), done.stderr.decode(errors='replace')


def compare_failures(group, stdout, stderr):
    rows = re.findall(r'^S3I-C: 群 ' + re.escape(group) + r'.*: (\d+) 件・組 \d+・失敗 (\d+) 件', stdout, re.M)
    if not rows or '(--require-strace)' in stdout or 'take が失敗した' in stdout:
        raise AssertionError(f'S3I-C の比較器の結果の行が無いか、strace が使えないか、take が失敗した: {(stdout + stderr)[-1500:]}')
    return sum(int(failed) for _, failed in rows)


def retake_failures(group, stdout, stderr):
    """r- の変異の比較器の結果: compare の読みが旧版と違った件の数。準備の失敗など、ほかの失敗が 1 つでもあれば、
    見張りが落ちたのではなく変異の誤りなので AssertionError にする。"""
    count = compare_failures(group, stdout, stderr)
    rows = re.findall(r'^  異常: (.*)$', stdout, re.M)
    other = [row for row in rows if not re.search(r'compare(?: --run-rc \d+)?\(記録 [OR]\)', row)]
    # 新しい git の件(reftable)は、群を絞っても流れる。失敗の行は、全部の群の失敗の数と比べる
    total = sum(int(failed) for failed in re.findall(r'^S3I-C: 群 .*: \d+ 件・組 \d+・失敗 (\d+) 件', stdout, re.M))
    if other or len(rows) != total:
        raise AssertionError(f'変異の誤り: compare の読みの違いでない失敗がある(失敗 {total} 件・行 {len(rows)}): {other[:3]}')
    return count


def compare_selftest_problems(copy, fixture, base, ids):
    """旧 selftest を、compare だけを Rust へ渡す包みで、決めた ID だけ流す。Rust 流しの、許す一覧の外の FAIL の一覧。"""
    C = load_module(copy / 'native/ci/check_implement_guard_compare.py', 'mutation_compare')
    C.T.FIXTURE = str(fixture)
    root = base / 'compare-selftest'
    root.mkdir()
    old = [C.selftest_once(i, root, False) for i in ids]
    rust = [C.selftest_once(i, root, True, ('compare',)) for i in ids]
    allowed = {(e['case'], e['line']) for e in C.fixed_json('selftest_allowed.json')['items'] if e['case'] in ids}
    return selftest_detections(old, rust, allowed, C.A.selftest_text_key)


def run_compare_one(patch, base):
    name = patch.name[:-len('.patch')]
    groups, ids = COMPARE_TARGETS[name]
    copy = make_copy(base)
    applied = subprocess.run(['git', '-C', str(copy), 'apply', '--unidiff-zero', str(patch)], capture_output=True)
    if applied.returncode:
        return f'{name}: 当たらない(patch の誤り): ' + applied.stderr.decode(errors='replace')
    fixture = build(copy, base / 'target')
    seen, problems = [], []
    for group in groups:
        failures = compare_failures(group, *run_compare_group(copy, fixture, group))
        seen.append(f'比較器の失敗 {failures} 件(群 {group.strip()})')
        if failures == 0:
            problems.append(f'{name}: S3I-C の比較器の群 {group.strip()} が落ちない(生き残った)')
    if ids:
        found = compare_selftest_problems(copy, fixture, base, ids)
        seen.append(f'Rust 流しの旧 selftest の、許す一覧の外の問題 {len(found)} 件({",".join(ids)})')
        if not found:
            problems.append(f'{name}: Rust 流しの旧 selftest({",".join(ids)})が落ちない(生き残った)')
    print(f'S3I-C 変異 {name}: ' + '・'.join(seen), flush=True)
    return '; '.join(problems) or None


def run_retake_one(patch, base):
    name = patch.name[:-len('.patch')]
    copy = make_copy(base)
    applied = subprocess.run(['git', '-C', str(copy), 'apply', '--unidiff-zero', str(patch)], capture_output=True)
    if applied.returncode:
        return f'{name}: 当たらない(patch の誤り): ' + applied.stderr.decode(errors='replace')
    fixture = build(copy, base / 'target')
    seen, problems = [], []
    for group in RETAKE_TARGETS[name]:
        failures = retake_failures(group, *run_compare_group(copy, fixture, group))
        seen.append(f'比較器の失敗 {failures} 件(群 {group.strip()})')
        if failures == 0:
            problems.append(f'{name}: S3I-C の比較器の群 {group.strip()} が落ちない(生き残った)')
    print(f'S3I-C2 変異 {name}: ' + '・'.join(seen), flush=True)
    return '; '.join(problems) or None


def run_one(patch, base):
    if patch.name.startswith('r-'):
        return run_retake_one(patch, base)
    if patch.name.startswith('c-'):
        return run_compare_one(patch, base)
    if patch.name.startswith('t-'):
        return run_take_one(patch, base)
    symbol = patch.name.split('-', 1)[0]
    group = TARGETS[symbol]
    copy = make_copy(base)
    applied = subprocess.run(['git', '-C', str(copy), 'apply', '--unidiff-zero', str(patch)], capture_output=True)
    if applied.returncode:
        return f'{symbol}: 当たらない(patch の誤り): ' + applied.stderr.decode(errors='replace')
    fixture = build(copy, base / 'target')
    mismatches = comparator_fails(copy, fixture, group)
    failures, used = selftest_fails(copy, fixture, base)
    print(f'S3I-A 変異 {symbol}: 比較器の不一致 {mismatches} 件({group})・Rust 流しの selftest の一覧の外の FAIL '
          f'{failures} 行(Rust の起動 {"あり" if used else "なし"})', flush=True)
    if mismatches == 0:
        return f'{symbol}: 比較器が落ちない(生き残った)'
    if failures == 0 or not used:
        return f'{symbol}: Rust 流しの selftest が落ちない(生き残った)'
    return None


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--only')
    args = parser.parse_args(argv)
    if sys.version_info[:2] != (3, 10) or os.geteuid() == 0:
        raise SystemExit('Python 3.10 系・root 以外で流してください')
    patches = sorted(MUTATIONS.glob('*.patch'))
    if len(patches) != EXPECTED:
        raise SystemExit(f'変異の数が {EXPECTED} でない: {len(patches)}')
    problems = []
    for patch in patches:
        if args.only and not (patch.name.startswith(args.only + '-') or patch.name == args.only + '.patch'):
            continue
        # 比較器と selftest が作る保護領域は /tmp・$TMPDIR の外でなければ作れないので、HOME の下に作る。
        base = Path(tempfile.mkdtemp(prefix='s3ia-mutation-', dir=str(Path.home())))
        try:
            problem = run_one(patch, base)
        finally:
            shutil.rmtree(base, ignore_errors=True)
        if problem:
            problems.append(problem)
    for problem in problems:
        print(f'S3I-A 変異: 不合格: {problem}', file=sys.stderr)
    if problems:
        return 1
    print('S3I-A・S3I-B・S3I-C・S3I-C2 変異: 合格(全部の変異で、決めた見張りが落ちた)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
