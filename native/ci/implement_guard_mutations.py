#!/usr/bin/env python3
"""S3I-A: Rust のソースへ変異を 1 つずつ当てたコピーをビルドし、比較器と旧 selftest の Rust 流しが落ちることを
確かめる(selftest の群 L の代わり)。CI では流さない。実装担当が流し、結果を Issue に記録する。

変異は native/ci/implement_guard_fixtures/mutations/<記号>-<名前>.patch(リポジトリ直下からの git apply)。
  a: ダイジェストの照合を外す / f: チェックの正規化で任意の 1 文字を受ける / m: `..` の正規化を外す /
  e: R4R の段の検査を外す(旧版の変異 e と同じく、親のリンクを辿らない開き方〈O_NOFOLLOW〉と、段ごとの確かめ
     〈check_chains〉の両方を外す)
S3I-B #475 の take 用の 7 つ(t-<名前>.patch):
  t-unmerged: unmerged の検査を外す / t-limit: 上限の検査を外す / t-mark: 書いた印の確かめを外す /
  t-digest: ダイジェストの対象を減らす(snapshot の 4-meta.txt を数えない) / t-index: 使い捨てのインデックスをやめる /
  t-budget-read: 設定本文の累積の読み取りの上限を外す(旧版の `# MUT:p` と同じ考え。旧 selftest M23 の代わり) /
  t-budget-git: 実効の git の予定の読み取りの予約を外す(旧版の `# MUT:r` と同じ考え。旧 selftest M24 の代わり)
  take の変異は、表 TAKE_TARGETS の見張り(take の比較器の群・Rust 流しの旧 selftest の ID・Rust の単体テスト)の
  全部が落ちることを見る。どれかが落ちなければ、その変異は生き残った(不合格)。
S3I-C #476 の config-check・compare 用の 9 つ(c-<名前>.patch):
  c-hooks-skip: hooks の照合を飛ばす / c-config-skip: 設定の照合を飛ばす / c-order: 使用先の照合を hooks の照合より
  前に置く / c-dir-id: フォルダの番号の違いを許す / c-digest: 中身の sha256 の違いを許す / c-missing-link: `missing` の
  途中のリンクを許す / c-submodule: 記録に無い下のリポジトリを許す / c-oid: `.gitmodules` の blob の OID の違いを許す /
  c-git-used: `GIT_USED` を立てない
  表 COMPARE_TARGETS の見張り(S3I-C の比較器の群・Rust 流しの旧 selftest の ID)の全部が落ちることを見る。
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
}
# config-check・compare の変異 → (S3I-C の比較器の群の名前の先頭の列, Rust 流しの旧 selftest の ID)
COMPARE_TARGETS = {
    'c-hooks-skip': (('D ',), ('D3', 'G')),
    'c-config-skip': (('B ',), ('M2', 'M7')),
    'c-order': (('D ',), ()),
    'c-dir-id': (('B ', 'F '), ()),
    'c-digest': (('B ',), ()),
    'c-missing-link': (('C ',), ()),
    'c-submodule': (('E ',), ()),
    'c-oid': (('E ', 'F '), ()),
    'c-git-used': (('E ',), ()),
}
EXPECTED = 4 + len(TAKE_TARGETS) + len(COMPARE_TARGETS)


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
    match = re.search(r'群 ' + re.escape(group) + r': 比べた \d+ 件・境界 \d+ 件・不一致 (\d+) 件', text)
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
    _, _, problems = C.A.judge_selftest(old, rust, allowed, 1)
    return problems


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


def compare_group_failures(copy, fixture, group):
    """S3I-C の比較器の群(名前の先頭が group)を流し、失敗の数を返す。"""
    done = subprocess.run([sys.executable, '-B', str(copy / 'native/ci/check_implement_guard_compare.py'), '--fixture',
                           str(fixture), '--group', group, '--skip-self-tests', '--require-strace'],
                          capture_output=True, timeout=3600)
    return compare_failures(group, done.stdout.decode(errors='replace'), done.stderr.decode(errors='replace'))


def compare_failures(group, stdout, stderr):
    rows = re.findall(r'^S3I-C: 群 ' + re.escape(group) + r'.*: (\d+) 件・組 \d+・失敗 (\d+) 件', stdout, re.M)
    if not rows or '(--require-strace)' in stdout or 'take が失敗した' in stdout:
        raise AssertionError(f'S3I-C の比較器の結果の行が無いか、strace が使えないか、take が失敗した: {(stdout + stderr)[-1500:]}')
    return sum(int(failed) for _, failed in rows)


def compare_selftest_problems(copy, fixture, base, ids):
    """S3I-C の比較器の Rust 流しを、決めた ID だけで流す。(問題の一覧, 見落としの印の数)。"""
    C = load_module(copy / 'native/ci/check_implement_guard_compare.py', 'mutation_compare')
    C.T.FIXTURE = str(fixture)
    root = base / 'compare-selftest'
    root.mkdir()
    old = [C.selftest_once(i, root, False)[0] for i in ids]
    rust = [C.selftest_once(i, root, True) for i in ids]
    allowed = {(e['case'], e['line']) for e in C.fixed_json('selftest_allowed.json')['items'] if e['case'] in ids}
    _, _, problems = C.A.judge_selftest(old, [r for r, _ in rust], allowed, 1)
    return problems, sum(len(missed) for _, missed in rust)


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
        failures = compare_group_failures(copy, fixture, group)
        seen.append(f'比較器の失敗 {failures} 件(群 {group.strip()})')
        if failures == 0:
            problems.append(f'{name}: S3I-C の比較器の群 {group.strip()} が落ちない(生き残った)')
    if ids:
        found, missed = compare_selftest_problems(copy, fixture, base, ids)
        seen.append(f'Rust 流しの旧 selftest の問題 {len(found)} 件・見落としの印 {missed} 件({",".join(ids)})')
        if not found or not missed:
            problems.append(f'{name}: Rust 流しの旧 selftest({",".join(ids)})が、見落としの印つきで落ちない(生き残った)')
    print(f'S3I-C 変異 {name}: ' + '・'.join(seen), flush=True)
    return '; '.join(problems) or None


def run_one(patch, base):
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
    print('S3I-A・S3I-B・S3I-C 変異: 合格(全部の変異で、決めた見張りが落ちた)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
