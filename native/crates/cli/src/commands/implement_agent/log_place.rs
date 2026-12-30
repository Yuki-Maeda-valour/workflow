//! ログの置き場の固定と開く(735〜862 行): `open_log`・`pin_dir`・既定名の番号・`--log-file` の基点の探し方・
//! 起動時の cwd へ戻る操作。
//!
//! 置き場は外部の書き込み範囲の中にあるので、検査と操作の間に差し替えられうる。旧版は、実際に `cd` したフォルダ
//! から相対の名前で作り・開く。Rust も、固定したフォルダ(platform の `Cwd`)から相対の名前で操作し、検査と操作の
//! 順を旧版と同じにする(順を変えると、差し替えたときの結果が変わる)。
use super::shell::{Exit, Flow, Point, Shell};
use super::sites;
use super::{Context, LOG_PREFIX};
use super::{common_state, paths};
use dev_workflow_platform::implement_agent as os;
use std::os::fd::AsFd;

/// 固定のための値(旧版の `PIN_LABEL` など)。
struct Pin {
    label: Vec<u8>,
    /// `PIN_DIR`。
    dir: Vec<u8>,
}

/// 字と値を交互につないだ文。
fn text(parts: &[&[u8]]) -> Vec<u8> {
    parts.concat()
}

/// `<親>/<名前>`(親が `/` のときに `//` を作らない)。
fn join(parent: &[u8], name: &[u8]) -> Vec<u8> {
    [parent.strip_suffix(b"/").unwrap_or(parent), b"/", name].concat()
}

/// 先頭の階層と残り(`${x%%/*}` と `${x#*/}`)。
fn split(rest: &[u8]) -> (Vec<u8>, Vec<u8>) {
    match rest.iter().position(|b| *b == b'/') {
        Some(slash) => (
            rest.get(..slash).unwrap_or_default().to_vec(),
            rest.get(slash + 1..).unwrap_or_default().to_vec(),
        ),
        None => (rest.to_vec(), Vec::new()),
    }
}

/// `open_log` の結果。
enum Opened {
    Yes,
    /// 開けない(呼び出し側が、そのパスの有無で理由を分ける)。
    No,
}

/// bash 5.2.21 の `noclobber_open`: 通常ファイルが在れば開かない。何も無ければ `O_EXCL` で作る。通常ファイルでない
/// 物が在れば `O_EXCL` なしで開き、開いた物が調べた物と違うか、通常ファイルなら閉じる。
fn noclobber_open(shell: &mut Shell, name: &[u8]) -> std::io::Result<std::os::fd::OwnedFd> {
    let exists = || std::io::Error::from_raw_os_error(os::errno::EEXIST);
    let before = shell.world.place.here.stat(name, true).ok();
    if before.is_some_and(|stat| stat.kind == os::EntryKind::File) {
        return Err(exists());
    }
    shell.point("open-gap");
    let fd = shell.world.place.here.open_log(name, before.is_none())?;
    let Some(before) = before else {
        return Ok(fd);
    };
    let after = os::fd_stat(fd.as_fd())?;
    if after.kind == os::EntryKind::File || (after.dev, after.ino) != (before.dev, before.ino) {
        return Err(exists());
    }
    Ok(fd)
}

/// `open_log`(735〜746 行)。
fn open_log(shell: &mut Shell, pin: &Pin, name: &[u8]) -> Flow<Opened> {
    shell.world.extra.set("ol_path", name);
    shell.stop_before(Point::OpenBefore);
    let opened = noclobber_open(shell, name);
    // 読み手を待つ間に届いた信号は、ここで罠へ進む(`open` をやり直さない)。
    shell.checkpoint()?;
    let Ok(fd) = opened else {
        return Ok(Opened::No);
    };
    // 740 行の `[ -f /dev/fd/7 ]`。
    match os::fd_stat(fd.as_fd()) {
        Ok(stat) if stat.kind == os::EntryKind::File => {
            shell.attach_log(fd, (stat.dev, stat.ino));
            Ok(Opened::Yes)
        }
        _ => {
            drop(fd);
            Err(shell.fail_usage_in_condition(&text(&[
                &pin.label,
                " のログを開けたが通常ファイルでない: ".as_bytes(),
                name,
                "(検査と作成の間に差し替えられたか、この環境では /dev/fd で開いたファイルを確かめられない)".as_bytes(),
            ])))
        }
    }
}

/// 768・791 行の `pd_real="$(pwd -P)"`。
fn pinned_real(shell: &mut Shell, line: u32) -> Flow<Vec<u8>> {
    shell.stop_before(Point::PinPwdBefore);
    let real = common_state::pwd_comsub(shell);
    shell.checkpoint()?;
    match real {
        Some(real) => {
            shell.world.extra.set("pd_real", &real);
            Ok(real)
        }
        None => Err(shell.fail(1, line)),
    }
}

/// `pin_dir`(763〜795 行): 基点へ入り、階層ごとに、symlink なら止める・無ければ作る・入って実体を確かめる。
/// 成功すると、最後の階層に居る。
fn pin_dir(shell: &mut Shell, pin: &mut Pin, base: &[u8], relative: &[u8]) -> Flow<()> {
    if !shell.world.place.here.can_pin() {
        // Mac でフォルダを固定する関数が無いときだけ(2026-12-25 の決定)。何も書かずに止まる。
        return Err(shell.fail_usage(&text(&[
            &pin.label,
            " を固定できない。この macOS にフォルダを固定する関数が無い".as_bytes(),
        ])));
    }
    let mut expect = base.to_vec();
    let mut rest = relative.to_vec();
    shell.world.extra.set("pd_expect", &expect);
    shell.world.extra.set("pd_rem", &rest);
    shell.checkpoint()?;
    // ここから、起動時の cwd へ戻るまで固定している(途中で終わるときは、EXIT の罠が外す)。
    shell.pinned = true;
    shell.stop_before(Point::PinCdBefore);
    let entered = shell.world.place.cd_physical(&expect);
    shell.checkpoint()?;
    if entered.is_err() {
        return Err(shell.fail_usage(&text(&[
            &pin.label,
            " の基点へ入れない: ".as_bytes(),
            &expect,
        ])));
    }
    let real = pinned_real(shell, sites::PIN_BASE_PWD.line)?;
    if real != expect {
        return Err(shell.fail_usage(&text(&[
            &pin.label,
            " を固定できない。置き場の経路が symlink か差し替えられた: ".as_bytes(),
            &expect,
            "(実体: ".as_bytes(),
            &real,
            b")",
        ])));
    }
    while !rest.is_empty() {
        let (segment, tail) = split(&rest);
        rest = tail;
        shell.world.extra.set("pd_seg", &segment);
        shell.world.extra.set("pd_rem", &rest);
        if segment.is_empty() {
            continue;
        }
        let child = join(&expect, &segment);
        shell.world.extra.set("pd_child", &child);
        shell.checkpoint()?;
        pin_segment(shell, pin, &segment, &child)?;
        shell.stop_before(Point::PinCdBefore);
        // `./` を前に付ける(`-` という名前の階層を、cd が OLDPWD と読むため)。
        let entered = shell
            .world
            .place
            .cd_physical(&[b"./".as_slice(), &segment].concat());
        shell.checkpoint()?;
        if entered.is_err() {
            return Err(shell.fail_usage(&text(&[&pin.label, " へ入れない: ".as_bytes(), &child])));
        }
        expect = child;
        shell.world.extra.set("pd_expect", &expect);
        let real = pinned_real(shell, sites::PIN_SEG_PWD.line)?;
        if real != expect {
            return Err(shell.fail_usage(&text(&[
                &pin.label,
                " を固定できない。置き場の経路が symlink か差し替えられた: ".as_bytes(),
                &expect,
                "(実体: ".as_bytes(),
                &real,
                "。検査の後に差し替えられた)".as_bytes(),
            ])));
        }
    }
    shell.world.extra.set("PIN_DIR", &expect);
    pin.dir = expect;
    Ok(())
}

/// 775〜787 行: 1 つの階層の検査と作成。
fn pin_segment(shell: &mut Shell, pin: &Pin, segment: &[u8], child: &[u8]) -> Flow<()> {
    let replaced = |tail: &str| {
        text(&[
            &pin.label,
            " を固定できない。置き場の経路が symlink か差し替えられた: ".as_bytes(),
            child,
            tail.as_bytes(),
        ])
    };
    if shell.world.place.is_link(segment) {
        return Err(shell.fail_usage(&replaced("(辿らずに止まる。置き場を実ディレクトリにする)")));
    }
    if !shell.world.place.exists(segment) {
        shell.stop_before(Point::PinMkdirBefore);
        let made = shell.world.place.here.mkdir(segment, 0o777).is_ok();
        shell.stop_point(Point::PinMkdir, false)?;
        if !made {
            if shell.world.place.is_link(segment) {
                return Err(shell.fail_usage(&replaced("(検査と作成の間に置かれた)")));
            }
            if !shell.world.place.is_dir(segment) {
                return Err(shell.fail_usage(&text(&[
                    &pin.label,
                    " を作れない: ".as_bytes(),
                    child,
                    "(書けないなら --log-file で別の置き場を指定する)".as_bytes(),
                ])));
            }
        }
    } else if !shell.world.place.is_dir(segment) {
        return Err(shell.fail_usage(&text(&[
            &pin.label,
            " を固定できない。置き場の経路が通常のディレクトリでない: ".as_bytes(),
            child,
        ])));
    }
    Ok(())
}

/// そのエントリが在るか(`[ -e ] || [ -L ]`)。
fn entry(shell: &Shell, name: &[u8]) -> bool {
    shell.world.place.exists(name) || shell.world.place.is_link(name)
}

/// 既定名のログ(797〜818 行)。
fn default_name(shell: &mut Shell, context: &Context) -> Flow<Vec<u8>> {
    let place = b".claude/reviews";
    let mut pin = Pin {
        label: "既定のログ置き場 '.claude/reviews'".as_bytes().to_vec(),
        dir: Vec::new(),
    };
    shell.world.extra.set("LOG_DIR", place);
    shell.world.extra.set("PIN_LABEL", &pin.label);
    pin_dir(shell, &mut pin, &context.phys_pwd, place)?;
    let runner = shell.world.args.runner.clone();
    let mut number = 1u64;
    loop {
        shell.world.extra.set("iter", number.to_string().as_bytes());
        let name = [
            LOG_PREFIX,
            runner.as_slice(),
            format!("-iter{number}.md").as_bytes(),
        ]
        .concat();
        shell.world.extra.set("LOG_FILE_TRY", &name);
        shell.checkpoint()?;
        // FIFO・symlink を含めて、エントリが在れば開こうとせずに次の番号へ進む。
        if entry(shell, &name) {
            number += 1;
            continue;
        }
        if let Opened::Yes = open_log(shell, &pin, &name)? {
            return Ok(join(&pin.dir, &name));
        }
        // 開けなかったのにそのパスが無ければ、番号の衝突ではない。
        if !entry(shell, &name) {
            return Err(shell.fail_usage(&text(&[
                "既定のログ置き場 '".as_bytes(),
                place,
                "' に書き込めない: ".as_bytes(),
                &join(&pin.dir, &name),
                "(ログを作れない。--log-file で別の置き場を指定する)".as_bytes(),
            ])));
        }
        number += 1;
    }
}

/// `--log-file` の置き場(819〜859 行)。
fn named_file(shell: &mut Shell, context: &Context) -> Flow<Vec<u8>> {
    let dir = context.log_dir.as_slice();
    let mut pin = Pin {
        label: text(&["--log-file の置き場 '".as_bytes(), dir, b"'"]),
        dir: Vec::new(),
    };
    let extra = &mut shell.world.extra;
    extra.set("PIN_LABEL", &pin.label);
    extra.set("PIN_BASE", b"");
    extra.set("PIN_REL", b"");
    shell.place_label = Some(pin.label.clone());
    // 浅い順に見て、最初に基点の候補と一致した接頭辞より後ろの階層を全部検査する。
    let mut base: Option<(Vec<u8>, Vec<u8>)> = None;
    let mut acc = b"/".to_vec();
    let mut rest = dir.strip_prefix(b"/").unwrap_or(dir).to_vec();
    loop {
        shell.world.extra.set("pf_acc", &acc);
        shell.world.extra.set("pf_rem", &rest);
        let real = common_state::real_dir(shell, &acc).unwrap_or_default();
        shell.world.extra.set("pf_real", &real);
        shell.checkpoint()?;
        if !real.is_empty() && (real == context.phys_pwd || real == context.excl_cwd) {
            shell.world.extra.set("PIN_BASE", &real);
            shell.world.extra.set("PIN_REL", &rest);
            base = Some((real, rest));
            break;
        }
        if rest.is_empty() {
            break;
        }
        let (segment, tail) = split(&rest);
        shell.world.extra.set("pf_seg", &segment);
        acc = join(&acc, &segment);
        rest = tail;
    }
    let (file, name) = match base {
        Some((base, relative)) => {
            pin_dir(shell, &mut pin, &base, &relative)?;
            (join(&pin.dir, &context.log_name), context.log_name.clone())
        }
        None => {
            // 基点の外は信頼し、正規化したパスを作って開く。
            shell.checkpoint()?;
            shell.stop_before(Point::OutsideMkdirBefore);
            let made = common_state::mkdir_parents(shell, dir);
            shell.stop_point(Point::OutsideMkdir, false)?;
            if !made {
                return Err(shell.fail_usage(&text(&[
                    &pin.label,
                    " を作れない: ".as_bytes(),
                    &context.log_norm,
                ])));
            }
            (context.log_norm.clone(), context.log_norm.clone())
        }
    };
    shell.world.args.log_file.clone_from(&file);
    let taken = |tail: &str| {
        text(&[
            "--log-file のパスに既にエントリが在る: ".as_bytes(),
            &file,
            "(--log-file の置き場 '".as_bytes(),
            dir,
            tail.as_bytes(),
        ])
    };
    if entry(shell, &name) {
        return Err(shell.fail_usage(&taken("' に同じ名前が先に置かれている。上書きしない。symlink やハードリンクを経由して外のファイルへ書かないため。別の名前を渡す)")));
    }
    if let Opened::No = open_log(shell, &pin, &name)? {
        // 検査と作成の間に置かれた物は、開けずにここで止まる。
        if entry(shell, &name) {
            return Err(shell.fail_usage(&taken(
                "' に、検査と作成の間に同じ名前が置かれた。上書きしない。別の名前を渡す)",
            )));
        }
        return Err(shell.fail_usage(&text(&[
            &pin.label,
            " に書き込めない: ".as_bytes(),
            &file,
            "(ログを作れない。別の置き場を渡す)".as_bytes(),
        ])));
    }
    Ok(file)
}

/// 861〜862 行: 起動時の cwd へ戻り、戻った先の実体を確かめる。
fn go_back(shell: &mut Shell, context: &Context, origin: &[u8]) -> Flow<()> {
    let back = shell.world.place.cd_back(origin);
    // `cd` は失敗すると字面のまま移り直すので、1 回目に外せず 2 回目に外せることがある。成否に関係なく止まる。
    if shell.world.place.here.is_stuck() {
        return Err(stuck(shell));
    }
    if let Err(errno) = back {
        let mut message = paths_message(shell, origin);
        message.extend_from_slice(b": ");
        message.extend_from_slice(super::strerror(errno).as_bytes());
        shell.builtin_error(sites::CD_BACK.line, b"cd", &message);
        shell.checkpoint()?;
        return Err(shell.die(
            20,
            "internal",
            &text(&["元の作業ディレクトリへ戻れない: ".as_bytes(), origin]),
        ));
    }
    if let Ok(Some(errno)) = back {
        shell.getcwd_error(b"cd", errno);
    }
    shell.pinned = false;
    shell.checkpoint()?;
    let real = common_state::pwd_comsub(shell).unwrap_or_default();
    shell.checkpoint()?;
    if real != context.phys_pwd {
        let shown = common_state::pwd_comsub(shell).unwrap_or_default();
        return Err(shell.die(
            20,
            "internal",
            &text(&[
                "元の作業ディレクトリへ戻った先が起動時の物理パスと一致しない: ".as_bytes(),
                origin,
                "(実体: ".as_bytes(),
                &shown,
                "。起動時: ".as_bytes(),
                &context.phys_pwd,
                b")",
            ]),
        ));
    }
    Ok(())
}

/// 引用した行き先(bash の `cd` の文)。
fn paths_message(shell: &Shell, name: &[u8]) -> Vec<u8> {
    super::quoting::printable_filename(name, &shell.world.bash_codeset)
}

/// 起動時のフォルダへ戻せない(Mac のスレッドの cwd を外せないときだけ。2026-12-25 の決定)。
pub(super) fn stuck(shell: &mut Shell) -> Exit {
    let message = super::shell::STUCK_TEXT
        .strip_prefix("ERROR [internal] ")
        .unwrap_or(super::shell::STUCK_TEXT);
    shell.die(20, "internal", message.as_bytes())
}

/// ログの置き場を固定して開き、起動時の cwd へ戻る(796〜862 行)。
pub fn open(shell: &mut Shell, context: &Context) -> Flow<()> {
    let origin = shell.world.place.pwd.clone().unwrap_or_default();
    shell.world.extra.set("ORIG_PWD", &origin);
    shell.checkpoint()?;
    let file = if shell.world.args.log_file.is_empty() {
        default_name(shell, context)?
    } else {
        named_file(shell, context)?
    };
    debug_assert!(paths::is_absolute(&file));
    shell.world.args.log_file.clone_from(&file);
    shell.log.file = file;
    shell.place_label = None;
    go_back(shell, context, &origin)
}
