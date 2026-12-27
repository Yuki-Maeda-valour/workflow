#!/usr/bin/env python3
"""R4K の変異: Rust のソースの写しへ、わざと入れる不具合を 1 つずつ当てて組み、比較器が不合格にすることを確かめる。

    python3.10 -B native/ci/implementer_choice_mutations.py --work <リポジトリの外の空のフォルダ> [--only <名前の始め>] [--jobs <数>]

- リポジトリのソースは変えない。`native/` を `--work` の下へ写し、そこで 1 つずつ変えて、終わったら戻す。
- 置き換える字面は、ファイルの中にちょうど 1 か所あること。組めない変異は、見つけたことに数えない。
- 始めに、変えていない写しの実行物で、狙う件の全部が通ることを確かめる。
- 1 件でも見逃せば不合格(終了 1)。CI では流さない(手元で全部を流し、結果を Issue に記録する)。
"""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
CHECKER = ROOT / 'native/ci/check_implementer_choice.py'
R4K = 'crates/cli/src/commands/implementer_choice/'
PLATFORM = 'crates/platform/src/environment_guard.rs'


def retain(name, value):
    return f'    found.retain(|item| item.get({name}) == current.{value});\n'


def unless(condition):
    """検査を落とす(条件を、決して成り立たない形にする)。"""
    return f'if {condition} {{', f'if false && ({condition}) {{'


# (名前, ((ファイル, 元の字面, 変えた字面), …), 狙う件の名前の始め)
MUTATIONS = [
    # 判定の条件を 1 つずつ落とす。
    ('judge-internal', (('choice.rs', 'if data.choice == "internal" {\n        return (Decision::Internal', 'if false {\n        return (Decision::Internal'),), 'long'),
    ('judge-runner-choice', (('choice.rs', *unless('data.choice != current.runner')),), 'long'),
    ('judge-key', (('choice.rs', '.filter(|(key, _)| key == current.key)', '.filter(|(key, _)| key == current.key || true)'),), 'long'),
    ('judge-repo-id', (('choice.rs', retain('REPO_ID', 'repo_id'), ''),), 'long'),
    ('judge-runner', (('choice.rs', retain('RUNNER', 'runner'), ''),), 'long'),
    ('judge-launch', (('choice.rs', retain('LAUNCH', 'launch'), ''),), 'long'),
    ('judge-config', (('choice.rs', retain('RUNNER_CONFIG', 'config'), ''),), 'long'),
    ('judge-unknown', (('choice.rs', *unless('current.secret == "unknown"')),), 'long'),
    ('judge-secret', (('choice.rs', retain('SECRET_SET', 'secret'), ''),), 'long'),
    ('judge-newest', (('choice.rs', 'item.get(APPROVED_AT)).max()', 'item.get(APPROVED_AT)).min()'),), 'long'),
    # 置き場と保存ファイルの検査を 1 つずつ落とす。
    ('store-owner', (('store.rs', 'if i64::from(info.uid) != euid {\n            return Err(Stop::unusable("保存ファイルの', 'if false {\n            return Err(Stop::unusable("保存ファイルの'),
                     ('store.rs', 'if i64::from(info.uid) != euid {\n        return Err(Stop::unusable("置き場の', 'if false {\n        return Err(Stop::unusable("置き場の')), 'store-owner'),
    ('store-dir-owner', (('store.rs', 'if i64::from(info.uid) != euid {\n        return', 'if false {\n        return'),), 'store-owner'),
    ('store-mode', (('store.rs', *unless('info.mode & 0o077 != 0')),), 'store-mode'),
    ('store-mode-bit', (('store.rs', 'info.mode & 0o077', 'info.mode & 0o066'),), 'store-mode'),
    ('store-dir-mode', (('store.rs', *unless('info.mode & 0o022 != 0')),), 'store-mode'),
    ('store-dir-mode-bit', (('store.rs', 'info.mode & 0o022', 'info.mode & 0o002'),), 'store-mode'),
    ('store-regular', (('files.rs', *unless('!is_regular(&before)')),), 'store-kind'),
    ('store-size', (('files.rs', *unless('before.size > limit')),), 'store-size'),
    ('store-identity-at-open', (('files.rs', 'if identity(&call(|| os::fstat(fd.as_fd()))?) != identity(&before) {', 'if false {'),
                                ('files.rs', 'if identity(&call(|| os::fstat(fd.as_fd()))?) != identity(&before)\n        || identity(&call(|| os::lstat_at(dir, name))?) != identity(&before)', 'if false')), 'race-store'),
    ('store-identity-after-read', (('files.rs', 'if identity(&call(|| os::fstat(fd.as_fd()))?) != identity(&before)\n        || identity(&call(|| os::lstat_at(dir, name))?) != identity(&before)', 'if false'),), 'race-store'),
    ('store-shorter', (('files.rs', 'return Err(Stop::unusable("読む間に短くなった"));', 'break;'),), 'race-store'),
    ('store-longer', (('files.rs', 'if call(|| os::read(fd.as_fd(), &mut buffer[..1]))? > 0 {', 'if false {'),), 'race-store'),
    ('place-tmp', (('store.rs', 'let mut forbidden = vec![files::realpath(context.hooks, b"/tmp")?];', 'let mut forbidden: Vec<Vec<u8>> = Vec::new();'),), 'place-tmp'),
    ('place-tmpdir', (('store.rs', 'forbidden.push(files::realpath(context.hooks, tmpdir)?);', 'let _ = tmpdir;'),), 'place-tmpdir'),
    ('place-tmpdir-link', (('store.rs', 'forbidden.push(files::realpath(context.hooks, tmpdir)?);', 'forbidden.push(tmpdir.to_vec());'),), 'place-tmpdir'),
    ('place-repo', (('store.rs', 'forbidden.extend(top.map(<[u8]>::to_vec));', 'let _ = top;'),), 'place-inside'),
    ('place-prefix', (('files.rs', "(path.starts_with(base) && path.get(base.len()) == Some(&b'/'))", 'path.starts_with(base)'),), 'place'),
    ('place-relative-xdg', (('store.rs', '.filter(|value| value.starts_with(b"/"))', '.filter(|value| !value.is_empty())'),), 'place'),
    ('parse-duplicate', (('store.rs', 'let strict = JsonHooks::Strict {\n        duplicate: "鍵が重なる",\n        constant: "定数",\n    };', 'let strict = JsonHooks::None;'),), 'store-text'),
    ('parse-schema', (('store.rs', 'if !matches!(top.get_str("schema"), Some(PyValue::Int(schema)) if *schema == PyInt::from_i64(SCHEMA))', 'if !matches!(top.get_str("schema"), Some(PyValue::Int(_)))'),), 'store-value'),
    ('parse-choice', (('store.rs', '.filter(|choice| choice == "internal" || runner_name(choice.as_bytes()))', '.filter(|choice| !choice.is_empty())'),), 'store-value'),
    ('parse-exact-keys', (('store.rs', 'dict.len() == keys.len() && ', ''),), 'store'),
    ('parse-key-slash', (('store.rs', "if key.first() != Some(&u32::from(b'/')) || key.contains(&0) {", 'if key.contains(&0) {'),), 'store-repos'),
    ('parse-key-nul', (('store.rs', ' || key.contains(&0) {', ' {'),), 'store-repos'),
    ('parse-no-approvals', (('store.rs', '(1..=MAX_APPROVALS)', '(0..=MAX_APPROVALS)'),), 'store-repos'),
    ('parse-repo-id', (('store.rs', '(1..=20).contains(&repo_id.len())', '(1..=21).contains(&repo_id.len())'),), 'store-field'),
    ('parse-item-runner', (('store.rs', 'if !repo_id_ok || !runner_name(value(RUNNER).as_bytes()) {', 'if !repo_id_ok {'),), 'store-field'),
    ('parse-hex', (('store.rs', 'if !hex64(value(key).as_bytes()) {', 'if value(key).is_empty() {'),), 'store-field'),
    ('parse-datetime', (('store.rs', 'if !is_datetime(fields) {', 'if false && !is_datetime(fields) {'),), 'store-field'),
    ('parse-leap', (('store.rs', '(!year.is_multiple_of(100) || year.is_multiple_of(400))', 'true'),), 'store'),
    ('runner-internal', (('store.rs', '        && value != b"internal"\n', '\n'),), 'args'),
    # 上限を 1 ずらす。
    ('limit-store-more', (('store.rs', 'MAX_STORE: i64 = 1024 * 1024;', 'MAX_STORE: i64 = 1024 * 1024 + 1;'),), 'store-size'),
    ('limit-store-less', (('store.rs', 'MAX_STORE: i64 = 1024 * 1024;', 'MAX_STORE: i64 = 1024 * 1024 - 1;'),), 'store-size'),
    ('limit-approvals-more', (('store.rs', 'MAX_APPROVALS: usize = 8;', 'MAX_APPROVALS: usize = 9;'),), 'store-repos'),
    ('limit-approvals-less', (('store.rs', 'MAX_APPROVALS: usize = 8;', 'MAX_APPROVALS: usize = 7;'),), 'store'),
    ('limit-repos-more', (('store.rs', 'MAX_REPOS: usize = 64;', 'MAX_REPOS: usize = 65;'),), 'store-repos'),
    ('limit-repos-less', (('store.rs', 'MAX_REPOS: usize = 64;', 'MAX_REPOS: usize = 63;'),), 'store'),
    ('limit-launch-more', (('choice.rs', 'MAX_LAUNCH: usize = 4096;', 'MAX_LAUNCH: usize = 4097;'),), 'args'),
    ('limit-launch-less', (('choice.rs', 'MAX_LAUNCH: usize = 4096;', 'MAX_LAUNCH: usize = 4095;'),), 'args'),
    ('limit-items-more', (('repo.rs', 'MAX_CONFIG_ITEMS: usize = 2000;', 'MAX_CONFIG_ITEMS: usize = 2001;'),), 'config-items'),
    ('limit-items-less', (('repo.rs', 'MAX_CONFIG_ITEMS: usize = 2000;', 'MAX_CONFIG_ITEMS: usize = 1999;'),), 'config-items'),
    ('limit-bytes-more', (('repo.rs', 'MAX_CONFIG_BYTES: usize = 16 * 1024 * 1024;', 'MAX_CONFIG_BYTES: usize = 16 * 1024 * 1024 + 1;'),), 'config-bytes'),
    ('limit-bytes-less', (('repo.rs', 'MAX_CONFIG_BYTES: usize = 16 * 1024 * 1024;', 'MAX_CONFIG_BYTES: usize = 16 * 1024 * 1024 - 1;'),), 'config-bytes'),
    ('limit-timeout-zero', (('part.rs', '(1..=PART_TIMEOUT)', '(0..=PART_TIMEOUT)'),), 'part-timeout'),
    # record の順・直前の照らし直し・置き換え方。
    ('order-21-22', (('choice.rs', '    if store.sha != expect {\n        return Err(store::changed());\n    }\n', ''),
                     ('choice.rs', '    let mut data = Data {\n        choice: choice.clone(),', '    if store.sha != expect {\n        return Err(store::changed());\n    }\n    let mut data = Data {\n        choice: choice.clone(),')), 'record-both'),
    ('record-tuple', (('choice.rs', 'repo.tuple_sha256(launch_sha, secret).as_ref() != Some(expect_tuple)', 'expect_tuple.is_empty()\n        && repo.tuple_sha256(launch_sha, secret).is_none()'),), 'record-tuple'),
    ('record-expect', (('choice.rs', *unless('store.sha != expect')),), 'record-store'),
    ('record-recheck', (('store.rs', *unless('current != self.sha')),), 'race-save'),
    ('record-dir-check', (('store.rs', '        check_store_dir(\n            &files::call(|| os::fstat(fd.as_fd()))?,\n            effective_uid(hooks),\n        )?;\n        hooks.at(Point::StoreRecheck);', '        hooks.at(Point::StoreRecheck);'),), 'race-save'),
    ('record-no-temporary', (('files.rs', '    let out = call(|| os::create_excl_at(dir, &tmp, 0o600))?;', '    let _ = restore_taskmd::unlink_at(dir, name);\n    let tmp = name.to_vec();\n    let out = call(|| os::create_excl_at(dir, &tmp, 0o600))?;'),), 'crash'),
    ('record-keep-temporary', (('files.rs', 'let _ = restore_taskmd::unlink_at(dir, &tmp);', ''),), 'crash-fail'),
    ('record-no-fsync', (('files.rs', '    guarded(hooks, Point::FsyncFile, || call(|| os::fsync(out.as_fd())))?;\n', ''),), 'crash-fail'),
    ('record-no-dir-fsync', (('files.rs', 'guarded(hooks, Point::FsyncDir, || call(|| os::fsync(dir)))', 'Ok(())'),), 'crash-fail'),
    ('record-no-fchmod', (('files.rs', '    call(|| os::fchmod(out.as_fd(), 0o600))?;\n', ''),), 'record-umask'),
    ('record-no-dir-fchmod', (('store.rs', 'files::call(|| os::fchmod(fd.as_fd(), 0o700))?;', ''),), 'record-umask'),
    ('record-size-after', (('choice.rs', *unless('raw.len() as i64 > MAX_STORE')),), 'record-size'),
    ('record-size-after-less', (('choice.rs', 'raw.len() as i64 > MAX_STORE', 'raw.len() as i64 >= MAX_STORE'),), 'record-size'),
    ('record-oldest-approval', (('choice.rs', '.filter(|&index| index != keep)', '.filter(|_| true)'),), 'record-ninth'),
    ('record-oldest-key', (('choice.rs', '.filter(|&index| repos[index].0 != key)', '.filter(|_| true)'),), 'record-key'),
    ('record-same-group', (('choice.rs', '.filter(|&index| items[index].same_group(&entry))', '.filter(|_| false)'),), 'record-reapprove'),
    # symlink をたどる。
    ('nofollow-dir', ((PLATFORM, 'OFlags::RDONLY | OFlags::DIRECTORY | OFlags::NOFOLLOW | OFlags::CLOEXEC,\n        Mode::empty(),\n    )\n    .map_err(errno)\n}\n\n/// 本文を', 'OFlags::RDONLY | OFlags::DIRECTORY | OFlags::CLOEXEC,\n        Mode::empty(),\n    )\n    .map_err(errno)\n}\n\n/// 本文を'),), 'place-swapped'),
    ('nofollow-file', ((PLATFORM, 'OFlags::RDONLY | OFlags::NOFOLLOW | OFlags::NONBLOCK | OFlags::CLOEXEC', 'OFlags::RDONLY | OFlags::NONBLOCK | OFlags::CLOEXEC'),), 'race-config'),
    ('config-link', (('repo.rs', 'files::S_IFLNK => Err(Stop::failure(joined(&[\n                "外部 CLI のリポジトリの設定に symlink がある(".as_bytes(),\n                &path,\n                "。リンク先の変化を値に入れられないので求められない)".as_bytes(),\n            ]))),', 'files::S_IFLNK => {\n                self.count_item()?;\n                self.add(&path, b"other", String::new());\n                Ok(())\n            }'),), 'config-link'),
    ('config-chain', (('repo.rs', 'std::iter::once(None).chain(steps.map(Some))', 'std::iter::once(None).chain(steps.map(Some)).take(1)'),), 'config-from'),
    ('config-sort', (('repo.rs', 'items.sort_by(|a, b| a.path.cmp(&b.path));', 'items.sort_by(|a, b| b.path.cmp(&a.path));'),), 'config'),
    ('repo-inside', (('repo.rs', *unless('!files::under(&project, &top)')),), 'part-toplevel-elsewhere'),
    ('relative-join', (('files.rs', 'Ok(realpath::normpath(&join(&here, &resolved)))', 'Ok(realpath::normpath(&join(&here[..1], &resolved)))'),), 'repo-relative'),
    # 子の環境・セッション・止め方。
    ('env-prefixes', (('part.rs', 'name.starts_with(prefix.as_bytes())', 'name.starts_with(prefix.as_bytes()) && false'),), 'repo-env'),
    ('env-names', (('part.rs', '    for name in REMOVED_ENV {\n        env.remove(name.as_bytes());\n    }\n', '    let _ = REMOVED_ENV;\n'),), 'repo-env'),
    ('env-added', (('part.rs', '        env.insert(name.as_bytes(), value.as_bytes());\n', '        let _ = (name, value);\n'),), 'repo-env'),
    ('env-locale', (('secret_set.rs', 'env.insert(b"LC_ALL", b"C");', 'env.insert(b"LC_ALL", b"C.UTF-8");'),), 'secret-declared'),
    ('no-setsid', (('part.rs', '        self.on_timeout == OnTimeout::GroupThenDrain\n', '        false\n'),), 'part-git-exit-1'),
    # 正規表現の子だけが、新しいセッションを作らない(記録は正しいまま。中の grep からの実測だけが見つける)。
    ('no-setsid-regex-child', (('part.rs', 'new_session: plan.new_session(),', 'new_session: plan.new_session() && plan.argv[0] != b"diff-snapshot.sh",'),), 'secret-declared'),
    # 同じ子の起動の指定そのものを変える(記録と実測の両方が見つける)。
    ('no-setsid-regex-plan', (('part.rs', '        self.on_timeout == OnTimeout::GroupThenDrain\n', '        self.on_timeout == OnTimeout::GroupThenDrain && self.argv[0] != b"diff-snapshot.sh"\n'),), 'secret-declared'),
    ('no-group-kill', (('part.rs', '        child.kill_group();\n', ''),), 'part-grandchild-holds-output'),
    ('no-limit-after-output', (('part.rs', 'child.wait(Some(until), true)', 'child.wait(None, true)'),), 'part-closed-output'),
    ('sigchld', (('mod.rs', 'if signal_set_default(SIGCHLD).is_ok() {', 'if SIGCHLD > 0 || signal_set_default(SIGCHLD).is_ok() {'),), 'runtime-sigchld'),
    ('part-exit-code', (('part.rs', '    if code != 0 {\n        return Err(Stop::failure(format!(\n            "git {}', '    if false && code != 0 {\n        return Err(Stop::failure(format!(\n            "git {}'),), 'part-ls-files-exit'),
    ('git-one-line', (('part.rs', "out.ends_with(b\"\\n\") && out.iter().filter(|&&byte| byte == b'\\n').count() == 1", 'out.ends_with(b"\\n")'),), 'part-git-output'),
    # 機密の集合。
    ('profiles-failure', (('secret_set.rs', 'if code != 0 || !out.ends_with(b"\\0") {', 'if out.len() == usize::MAX {'),), 'secret-profile-bad'),
    ('grep-end-nul', (('secret_set.rs', '(code == 0 && !out.ends_with(b"\\0"))', '(code == 0 && out.len() == usize::MAX)'),), 'part-grep-output'),
    ('grep-code', (('secret_set.rs', '!matches!(code, 0 | 1)', '!matches!(code, 0..=2)'),), 'part-grep-exit'),
    ('probe-skipped', (('secret_set.rs', '        check_grep(context, &ere, &env)?;\n', ''),), 'tools-grep'),
    ('probe-end-nul', (('secret_set.rs', 'let Some(body) = out.strip_suffix(b"\\0") else {\n        return false;\n    };', 'let body = out.strip_suffix(b"\\0").unwrap_or(out);'),
                       ('secret_set.rs', '(code == 0 && !out.ends_with(b"\\0"))', '(code == 0 && out.len() == usize::MAX)')), 'tools-grep'),
    ('hits-order', (('secret_set.rs', '    hits.sort_unstable();\n', '    hits.reverse();\n'),), 'secret-order'),
    ('hits-unique', (('secret_set.rs', '!item.is_empty() && seen.insert(*item)', '!item.is_empty() && (seen.insert(*item) || true)'),), 'part-grep-output'),
    ('listed-others', (('secret_set.rs', '&["ls-files", "-z", "--cached", "--others"]', '&["ls-files", "-z", "--cached", "--others", "--exclude-standard"]'),), 'secret-declared'),
    ('line-breaks', (('mod.rs', 'b\'\\r\' => out.extend_from_slice(b"\\\\r"),', "b'\\r' => out.push(byte),"),), 'place-xdg-newline'),
    ('line-feeds', (('mod.rs', 'b\'\\n\' => out.extend_from_slice(b"\\\\n"),', "b'\\n' => out.push(byte),"),), 'place-xdg-newline'),
]

# 当てても結果が変わらないので、一覧に入れない変異(流した最後に、必ず表示する)。
UNSEEN = {
    '機密の型を読む子の、終わりの NUL だけを見ない': '子は自分の実行物で、成功したときの出力は必ず NUL で終わる(検査の全部を省く変異 profiles-failure は見つける)',
    '読んだ後の、名前の側の見直しだけを省く': '改名も削除も、開いているファイルの ctime を変えるので、fd の側の見直しが先に気づく(両方を省く変異 store-identity-after-read は見つける)',
}


def path_of(name):
    return name if '/' in name else R4K + name


def check_list():
    names = [name for name, _, _ in MUTATIONS]
    if len(set(names)) != len(names):
        raise SystemExit('変異の名前が重なる')


def applied(source, edits):
    """変える前の中身を返す(戻すため)。字面が 1 か所でなければ止める。"""
    kept = {}
    for name, old, new in edits:
        path = source / path_of(name)
        text = path.read_text(encoding='utf-8')
        kept.setdefault(path, text)
        if text.count(old) != 1 or old == new:
            for item, before in kept.items():
                item.write_text(before, encoding='utf-8')
            raise SystemExit(f'変える字面が 1 か所でない({text.count(old)} か所): {name}: {old[:80]!r}')
        path.write_text(text.replace(old, new), encoding='utf-8')
    return kept


def build(source, target):
    # 最適化なしではスタックを多く使い、深い JSON の件が変異と関係なく落ちるので、軽い最適化を付ける。
    env = {**os.environ, 'CARGO_TARGET_DIR': str(target), 'RUSTFLAGS': '-Awarnings', 'CARGO_PROFILE_DEV_OPT_LEVEL': '1'}
    done = subprocess.run(['cargo', 'build', '-q', '-j4', '--offline', '--locked', '-p', 'dev-workflow-cli', '--example', 'implementer_choice_contract'],
                          cwd=source, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return done.returncode, done.stdout.decode(errors='replace')


def compare(target, groups, jobs):
    argv = [sys.executable, '-B', str(CHECKER), '--fixture', str(target / 'debug/examples/implementer_choice_contract'), '-j', str(jobs), '--max-failures', '0']
    for group in groups:
        argv += ['--only', group]
    done = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return done.returncode, done.stdout.decode(errors='replace')


def differences(code, text):
    """変異が起こした違いの行。無ければ空(見つけたと数えない)。

    終了 1 だけでは数えない。基準と違う bash の機械の不合格・比較器の中の誤りは、変異が起こした違いではない。
    """
    lines = [line for line in text.splitlines() if line.startswith('違い: ')]
    return lines if code == 1 and not any('比較器の中の誤り' in line for line in lines) else []


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument('--work', required=True)
    parser.add_argument('--only', action='append')
    parser.add_argument('--jobs', type=int, default=4)
    options = parser.parse_args()
    check_list()
    work = Path(options.work).resolve()
    if work == ROOT or ROOT in work.parents:
        raise SystemExit('--work はリポジトリの外にする')
    work.mkdir(parents=True, exist_ok=True)
    source, target = work / 'native', work / 'target'
    if source.exists() or (work / '.git').exists():
        raise SystemExit(f'{source} か .git がもうある(前の回の写しを確かめてから消す)')
    shutil.copytree(ROOT / 'native', source, symlinks=True)
    # ビルドが、git の追跡ファイルの一覧からソースの確認用の値を作るので、写しの中だけの git を用意する(1 つだけ追跡する)。
    for args in (('init', '-q', '--template='), ('add', 'native/Cargo.toml')):
        subprocess.run(['git', '-C', str(work), *args], check=True, stdin=subprocess.DEVNULL)
    chosen = [item for item in MUTATIONS if not options.only or item[0].startswith(tuple(options.only))]
    missed = []
    try:
        for _, edits, _ in chosen:  # 組む前に、全部の字面が 1 か所にあることを確かめる
            for path, text in applied(source, edits).items():
                path.write_text(text, encoding='utf-8')
        code, text = build(source, target)
        if code:
            raise SystemExit(f'変えていない写しを組めない: {text[-1500:]}')
        code, text = compare(target, sorted({item[2] for item in chosen}), options.jobs)
        if code != 3:
            raise SystemExit(f'変えていない写しが、狙う件を通らない: {text[-1500:]}')
        for name, edits, group in chosen:
            began = time.monotonic()
            kept = applied(source, edits)
            try:
                code, text = build(source, target)
                if code:
                    missed.append(name)
                    print(f'組めない: {name}: {text[-700:]}', flush=True)
                    continue
                code, text = compare(target, [group], options.jobs)
            finally:
                for path, before in kept.items():
                    path.write_text(before, encoding='utf-8')
            lines = differences(code, text)
            if not lines:
                missed.append(name)
            print(f'{"見つけた" if lines else "見逃した"}: {name}({time.monotonic() - began:.0f} 秒): {(lines or [text[-300:]])[0][:150]}', flush=True)
    finally:
        shutil.rmtree(source)
        shutil.rmtree(work / '.git')
    for name, why in UNSEEN.items():
        print(f'見分けられない変異(数えない): {name}: {why}')
    if missed:
        print(f'不合格: {len(missed)} 件の変異を見つけていない: {"・".join(missed)}')
        return 1
    print(f'合格: {len(chosen)} 件の変異を、全部見つけた{"(一部だけ)" if options.only else ""}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
