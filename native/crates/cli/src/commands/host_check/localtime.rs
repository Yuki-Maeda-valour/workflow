//! `time.strftime('%Y-%m-%dT%H:%M:%S%z')`(証明の `probe.date`)。
//!
//! - Linux: 旧版の Python は glibc の `localtime_r` で時刻帯を読む。Rust の実行ファイルは musl を静的に結ぶので、
//!   glibc 2.39 の `time/tzset.c`・`time/tzfile.c`・`time/offtime.c` の手順を写す(musl の `localtime_r` は
//!   `TZ=EST5EDT` で -0400 になり、glibc の -0500 と違った)。`TZ`・`TZDIR` は入口から受け取る(環境変数を読まない)。
//!   読むファイルは glibc と同じ(`TZ` が無ければ `/etc/localtime`、相対の名前は `TZDIR` か `/usr/share/zoneinfo` の下、
//!   規則の無い夏時間は `posixrules`)。
//! - 旧版の Python(3.10.11 と Ubuntu の 3.10.12)は `HAVE_DECL_TZNAME` が 0 で、`time` の読み込みのときに、その年の
//!   1 月と 7 月の時刻で 2 回 `localtime_r` を呼ぶ(`init_timezone`)。glibc の時刻帯の状態は呼出しの間で変わりうる
//!   (末尾の POSIX の書式に規則が無いと、`posixrules` を読み直す)ので、同じ順に 3 回目の呼出しで日時を作る。
//! - Mac: 旧版の Python と同じ libc の `localtime_r` と `strftime` を platform から呼ぶ(`TZ` は libc がプロセスの環境から
//!   読む)。
//! - `import_time`: 旧版の 31 行目の `import time`(`init_timezone`)の確かめ。1 月と 7 月の時差が ±48 時間の外なら
//!   `RuntimeError: invalid GMT offset`、略称(先頭の 9 バイト)が UTF-8 でなければ `UnicodeDecodeError` で、旧版は起動の
//!   時点で止まる。型が 0 個の TZif も、2026-11-27 21:10 の管理担当の決定(R4H に限る)で、`invalid GMT offset` にする
//!   (旧版は glibc が配列の外を読み、信号か終了 1 で終わる。信号で終わる回と呼出履歴の細部は比較の前提の外)。
//!   `TZ` が無く `/etc/localtime` の型が 0 個のときも同じ(2026-11-28 10:50 の決定 (a))。
//! - `%z` は glibc の形(符号と、時と分の 4 桁。秒は切り捨てる)。`%Y` は桁を埋めない(glibc の `DO_NUMBER (1, …)`)。
use super::runtime::HostEnv;
use crate::commands::environment_guard::error::{PyException, from_io};
use crate::commands::environment_guard::pyjson::decode_utf8;
use crate::commands::environment_guard::pystr::decode_fs;

/// 旧版の `time.strftime('%Y-%m-%dT%H:%M:%S%z')` の結果。`now` は日時を作る時刻(`time(NULL)`)、`startup` は
/// `time` を読み込んだときの時刻(`init_timezone` の `time(NULL)`)。
pub fn probe_date(env: &HostEnv, now: i64, startup: i64) -> Result<Vec<u32>, PyException> {
    #[cfg(target_os = "macos")]
    {
        let _ = (env, startup);
        let bytes = dev_workflow_platform::r4h::strftime_probe_date(now)
            .map_err(|error| from_io(&error, None))?;
        Ok(decode_fs(&bytes))
    }
    #[cfg(not(target_os = "macos"))]
    {
        let mut tz = Glibc::new(env.tz.as_deref(), env.tzdir.as_deref());
        // 確かめは起動の時点(`import_time`)で済んでいる。ここでは glibc の状態を同じ順に作るためだけに呼ぶ。
        let _ = tz.init_timezone(startup);
        match tz.localtime(now) {
            Some(tm) => Ok(decode_fs(format(&tm).as_bytes())),
            None => Err(from_io(&std::io::Error::from_raw_os_error(75), None)),
        }
    }
}

/// 旧版の 31 行目の `import time` が `init_timezone` で投げる例外。`startup` は読み込んだときの時刻(`time(NULL)`)。
pub fn import_time(env: &HostEnv, startup: i64) -> Result<(), PyException> {
    #[cfg(target_os = "macos")]
    {
        let _ = env;
        let t = (startup / YEAR) * YEAR;
        let zone = |timer: i64| {
            dev_workflow_platform::r4h::local_zone(timer)
                .ok()
                .map(|(gmtoff, name)| Zone { gmtoff, name })
        };
        let jan = zone(t);
        let jul = zone(t + YEAR / 2);
        check_timezone(jan, jul)
    }
    #[cfg(not(target_os = "macos"))]
    {
        Glibc::new(env.tz.as_deref(), env.tzdir.as_deref()).init_timezone(startup)
    }
}

/// `localtime_r` の `tm_gmtoff` と `tm_zone`(NUL の前までのバイト)。
#[derive(Clone, Debug)]
struct Zone {
    gmtoff: i64,
    name: Option<Vec<u8>>,
}

/// `init_timezone` の時差の上限(`MAX_TIMEZONE`)。
const MAX_TIMEZONE: i64 = 48 * 3600;

/// `RuntimeError: invalid GMT offset`。
fn invalid_gmt_offset() -> PyException {
    PyException::new("RuntimeError", "invalid GMT offset")
}

/// CPython 3.10.11 の `init_timezone`(`HAVE_DECL_TZNAME` が無い形)の確かめの順:
/// 1 月と 7 月の時差を読み、どちらかが ±48 時間の外なら `invalid GMT offset`。次に、`janzone < julyzone`(南半球)なら
/// (7 月, 1 月)、そうでなければ(1 月, 7 月)の順に、略称の先頭の 9 バイト(`get_zone` の `strncpy`)を UTF-8 で読む
/// (`Py_BuildValue("(zz)")`。最初に読めなかった略称の `UnicodeDecodeError` になる)。`None`(`localtime_r` の失敗)は、
/// 今の時刻では起きない(年が `int` に収まる)ので、時差 0・略称なしとして扱う。
fn check_timezone(jan: Option<Zone>, jul: Option<Zone>) -> Result<(), PyException> {
    let none = || Zone {
        gmtoff: 0,
        name: None,
    };
    let (jan, jul) = (jan.unwrap_or_else(none), jul.unwrap_or_else(none));
    let (janzone, julyzone) = (-jan.gmtoff, -jul.gmtoff);
    let range = -MAX_TIMEZONE..=MAX_TIMEZONE;
    if !range.contains(&janzone) || !range.contains(&julyzone) {
        return Err(invalid_gmt_offset());
    }
    let names = if janzone < julyzone {
        [jul.name, jan.name]
    } else {
        [jan.name, jul.name]
    };
    for name in names.iter().flatten() {
        let end = name.len().min(9);
        decode_utf8(&name[..end], false)?;
    }
    Ok(())
}

/// `localtime_r` の結果のうち、書式が使う欄。
#[derive(Clone, Copy, Debug, Default, Eq, PartialEq)]
pub struct Tm {
    /// `tm_year`(1900 を引いた年)。
    pub year: i64,
    /// 0〜11。
    pub mon: i64,
    pub mday: i64,
    pub hour: i64,
    pub min: i64,
    pub sec: i64,
    pub isdst: i32,
    pub gmtoff: i64,
}

/// glibc の `strftime` の `%Y-%m-%dT%H:%M:%S%z`。
pub fn format(tm: &Tm) -> String {
    let year = (tm.year + 1900) as i32;
    let diff = tm.gmtoff as i32;
    let zone = if tm.isdst < 0 {
        String::new()
    } else {
        let sign = if diff < 0 { '-' } else { '+' };
        let minutes = diff.unsigned_abs() / 60;
        format!("{sign}{:04}", (minutes / 60) * 100 + minutes % 60)
    };
    format!(
        "{year}-{:02}-{:02}T{:02}:{:02}:{:02}{zone}",
        tm.mon + 1,
        tm.mday,
        tm.hour,
        tm.min,
        tm.sec
    )
}

const SECS_PER_HOUR: i64 = 60 * 60;
const SECS_PER_DAY: i64 = SECS_PER_HOUR * 24;
const TZDEFAULT: &[u8] = b"/etc/localtime";
const TZDIR: &[u8] = b"/usr/share/zoneinfo";
const TZDEFRULES: &[u8] = b"posixrules";
/// `init_timezone` の `YEAR`(`(365 * 24 + 6) * 3600`)。
const YEAR: i64 = (365 * 24 + 6) * 3600;

const MON_YDAY: [[i64; 13]; 2] = [
    [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334, 365],
    [0, 31, 60, 91, 121, 152, 182, 213, 244, 274, 305, 335, 366],
];

fn is_leap(year: i64) -> bool {
    year % 4 == 0 && (year % 100 != 0 || year % 400 == 0)
}

/// `__mon_yday[leap][index]`。表の外(失敗した規則の解析が残した月)は、2 行が続いて置かれた配列の読み方にし、
/// それも外れたら 0 にする。2 行の配列の外(月 14 以上のうるう年・月 15 以上など)は、glibc が libc の中の関係ない
/// データを読み、その値は libc の作り方で変わる。2026-11-27 21:10 の管理担当の決定(R4H に限る)で比較の前提の外とし、
/// この読み方(0)を単体テストの固定の期待で確かめる。表の直前(月 0 の平年)は、基準の 24.04 の libc でも 0 である。
fn mon_yday(leap: bool, index: i64) -> i64 {
    let flat = i64::from(leap) * 13 + index;
    if (0..26).contains(&flat) {
        MON_YDAY[(flat / 13) as usize][(flat % 13) as usize]
    } else {
        0
    }
}

/// `__offtime(t, offset, tp)`。年が `int` に収まらなければ `None`(`EOVERFLOW`)。
fn offtime(t: i64, offset: i64, tm: &mut Tm) -> bool {
    let mut days = t / SECS_PER_DAY;
    let mut rem = t % SECS_PER_DAY;
    rem += offset;
    while rem < 0 {
        rem += SECS_PER_DAY;
        days -= 1;
    }
    while rem >= SECS_PER_DAY {
        rem -= SECS_PER_DAY;
        days += 1;
    }
    tm.hour = rem / SECS_PER_HOUR;
    rem %= SECS_PER_HOUR;
    tm.min = rem / 60;
    tm.sec = rem % 60;
    let div = |a: i64, b: i64| a / b - i64::from(a % b < 0);
    let leaps_thru_end_of = |y: i64| div(y, 4) - div(y, 100) + div(y, 400);
    let mut y: i64 = 1970;
    while days < 0 || days >= if is_leap(y) { 366 } else { 365 } {
        let yg = y + days / 365 - i64::from(days % 365 < 0);
        days -= (yg - y) * 365 + leaps_thru_end_of(yg - 1) - leaps_thru_end_of(y - 1);
        y = yg;
    }
    let year = y - 1900;
    if i32::try_from(year).is_err() {
        return false;
    }
    tm.year = year;
    let table = &MON_YDAY[usize::from(is_leap(y))];
    let mut month = 11;
    while days < table[month] {
        month -= 1;
    }
    tm.mon = month as i64;
    tm.mday = days - table[month] + 1;
    true
}

// ---------------------------------------------------------------- tzset.c

#[derive(Clone, Copy, Debug, Default, Eq, PartialEq)]
enum Kind {
    #[default]
    J0,
    J1,
    M,
}

/// `tz_rule`(名前は `%z` に効かないので持たない)。
#[derive(Clone, Copy, Debug, Default)]
struct Rule {
    kind: Kind,
    m: u16,
    n: u16,
    d: u16,
    secs: i32,
    offset: i32,
    change: i64,
    computed_for: i32,
}

fn is_space(byte: u8) -> bool {
    matches!(byte, b' ' | b'\t' | b'\n' | 0x0b | 0x0c | b'\r')
}

/// glibc の `sscanf` の `%hu` の 1 つ分(空白を飛ばし、符号を受け、10 進の数字を 1 つ以上読む)。
/// 値は `strtoul` と同じ(溢れは `ULONG_MAX`、`-` は符号なしの折り返し)を `unsigned short` に切った値。
fn scan_hu(s: &[u8], mut pos: usize) -> Option<(u16, usize)> {
    while s.get(pos).is_some_and(|b| is_space(*b)) {
        pos += 1;
    }
    let negative = s.get(pos) == Some(&b'-');
    if matches!(s.get(pos), Some(b'+' | b'-')) {
        pos += 1;
    }
    let start = pos;
    let mut value: u64 = 0;
    let mut overflow = false;
    while let Some(digit) = s.get(pos).filter(|b| b.is_ascii_digit()) {
        match value
            .checked_mul(10)
            .and_then(|v| v.checked_add(u64::from(digit - b'0')))
        {
            Some(next) => value = next,
            None => overflow = true,
        }
        pos += 1;
    }
    if pos == start {
        return None;
    }
    let value = if overflow {
        u64::MAX
    } else if negative {
        value.wrapping_neg()
    } else {
        value
    };
    Some((value as u16, pos))
}

/// `sscanf(s, "%hu%n:%hu%n:%hu%n", &hh, &consumed, &mm, &consumed, &ss, &consumed)`。
/// 戻りは(読めた数, 時, 分, 秒, consumed)。読めなかった値は `defaults` のまま。
fn scan_hms(s: &[u8], defaults: (u16, u16, u16)) -> (usize, u16, u16, u16, usize) {
    let (mut hh, mut mm, mut ss) = defaults;
    let mut consumed = 0;
    let Some((h, p)) = scan_hu(s, 0) else {
        return (0, hh, mm, ss, consumed);
    };
    hh = h;
    consumed = p;
    if s.get(p) != Some(&b':') {
        return (1, hh, mm, ss, consumed);
    }
    let Some((m, p)) = scan_hu(s, p + 1) else {
        return (1, hh, mm, ss, consumed);
    };
    mm = m;
    consumed = p;
    if s.get(p) != Some(&b':') {
        return (2, hh, mm, ss, consumed);
    }
    let Some((sec, p)) = scan_hu(s, p + 1) else {
        return (2, hh, mm, ss, consumed);
    };
    ss = sec;
    consumed = p;
    (3, hh, mm, ss, consumed)
}

fn compute_offset(ss: u16, mm: u16, hh: u16) -> u32 {
    u32::from(ss.min(59)) + u32::from(mm.min(59)) * 60 + u32::from(hh.min(24)) * 60 * 60
}

/// `parse_tzname`。名前を読めれば読んだ後の位置。
fn parse_tzname(tz: &[u8], pos: usize) -> Option<usize> {
    let mut p = pos;
    while tz.get(p).is_some_and(|b| b.is_ascii_alphabetic()) {
        p += 1;
    }
    if p - pos >= 3 {
        return Some(p);
    }
    let mut p = pos;
    if tz.get(p) != Some(&b'<') {
        return None;
    }
    p += 1;
    let start = p;
    while tz
        .get(p)
        .is_some_and(|b| b.is_ascii_alphanumeric() || *b == b'+' || *b == b'-')
    {
        p += 1;
    }
    let len = p - start;
    if tz.get(p) != Some(&b'>') || len < 3 {
        return None;
    }
    Some(p + 1)
}

/// tzfile の 1 つの型(`struct ttinfo`)。
#[derive(Clone, Copy, Debug, Default)]
struct TType {
    offset: i32,
    isdst: u8,
    /// 略称の位置(`zone_names` の中)。
    idx: u8,
    isstd: bool,
    isgmt: bool,
}

#[derive(Clone, Copy, Debug)]
struct Leap {
    transition: i64,
    change: i64,
}

#[derive(Clone, Debug, Default)]
struct TzData {
    transitions: Vec<i64>,
    type_idxs: Vec<u8>,
    types: Vec<TType>,
    /// 型の数(`__tzfile_default` は 2 に減らすが、配列は縮めない)。
    num_types: usize,
    leaps: Vec<Leap>,
    tzspec: Option<Vec<u8>>,
    /// 略称の並び(`zone_names`。本文の `chars` バイトのまま)。
    chars: Vec<u8>,
    /// glibc が `zone_names` の直後に置く、末尾の POSIX の書式の領域(版 2 以上で読めたときの `tzspec_len - 1` バイト。
    /// glibc は続けて NUL を置く)。NUL で終わらない略称は、ここへ続けて読む。
    tzspec_area: Option<Vec<u8>>,
}

/// `parse_tzfile` の結果。
enum TzFile {
    /// 読めた本文と、rule_stdoff・遷移が無いときの rule_dstoff。
    Data(TzData, i64, Option<i64>),
    /// 型が 0 個(遷移も 0 個)の本文。glibc は読めた本文として使い、型 0 を配列の外から読む(未定義)。
    NoTypes,
}

/// `__tzfile_read(file)` の結果。
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
enum Read {
    /// 読めた(`__use_tzfile` が真)。
    Used,
    /// 読めない(`goto lose` か、開けない)。
    Lost,
    /// 型が 0 個の本文(`TzFile::NoTypes`)。
    NoTypes,
}

/// glibc の時刻帯の状態(`tzset.c` と `tzfile.c` の静的変数)。
pub struct Glibc {
    tz_env: Option<Vec<u8>>,
    tzdir: Option<Vec<u8>>,
    initialized: bool,
    use_tzfile: bool,
    data: TzData,
    rule_stdoff: i64,
    rule_dstoff: i64,
    rules: [Rule; 2],
    /// 最初の `tzset` が読んだ本文が、型が 0 個の TZif だった(`import time` の失敗にする)。
    no_types: bool,
    /// 直前の `localtime` の `tm_zone`。本文の型から選んだときだけ `Some`。POSIX の書式の略称(`parse_tzname` が
    /// ASCII の英字・数字・`+`・`-` だけを受ける)は UTF-8 として必ず読めるので、`None` にする。
    zone: Option<Vec<u8>>,
}

/// tzfile の本文を読む位置。
struct Reader<'a> {
    data: &'a [u8],
    pos: usize,
}

impl Reader<'_> {
    fn take(&mut self, count: usize) -> Option<&[u8]> {
        let end = self.pos.checked_add(count)?;
        let slice = self.data.get(self.pos..end)?;
        self.pos = end;
        Some(slice)
    }
}

fn decode32(bytes: &[u8]) -> i32 {
    i32::from_be_bytes(bytes.try_into().expect("4 バイト"))
}

fn decode64(bytes: &[u8]) -> i64 {
    i64::from_be_bytes(bytes.try_into().expect("8 バイト"))
}

/// `__tzfile_read` の本文の解析(`goto lose` は `None`)。
fn parse_tzfile(data: &[u8]) -> Option<TzFile> {
    let mut reader = Reader { data, pos: 0 };
    let mut trans_width = 4usize;
    let (num_transitions, num_types, chars, num_leaps, num_isstd, num_isgmt) = loop {
        let header = reader.take(44)?;
        if &header[..4] != b"TZif" {
            return None;
        }
        let count = |at: usize| usize::try_from(decode32(&header[at..at + 4])).ok();
        let num_isgmt = count(20)?;
        let num_isstd = count(24)?;
        let num_leaps = count(28)?;
        let num_transitions = count(32)?;
        let num_types = count(36)?;
        let chars = count(40)?;
        if num_isstd > num_types || num_isgmt > num_types {
            return None;
        }
        if trans_width == 4 && header[4] != 0 {
            trans_width = 8;
            let skip =
                num_transitions * 5 + num_types * 6 + chars + num_leaps * 8 + num_isstd + num_isgmt;
            reader.pos = reader.pos.checked_add(skip)?;
            continue;
        }
        break (
            num_transitions,
            num_types,
            chars,
            num_leaps,
            num_isstd,
            num_isgmt,
        );
    };
    let tzspec_len = if trans_width == 8 {
        let rem = data.len().checked_sub(reader.pos)?;
        let fixed = num_transitions * 9 + num_types * 6 + chars;
        let mut len = rem.checked_sub(fixed)?;
        len = len.checked_sub(num_leaps * 12)?;
        len = len.checked_sub(num_isstd)?;
        if len == 0 || len - 1 < num_isgmt {
            return None;
        }
        len -= num_isgmt + 1;
        if len == 0 {
            return None;
        }
        len
    } else {
        0
    };
    let raw_transitions = reader.take(num_transitions * trans_width)?.to_vec();
    let type_idxs = reader.take(num_transitions)?.to_vec();
    if type_idxs.iter().any(|&t| usize::from(t) >= num_types) {
        return None;
    }
    let transitions: Vec<i64> = raw_transitions
        .chunks(trans_width)
        .map(|c| {
            if trans_width == 4 {
                i64::from(decode32(c))
            } else {
                decode64(c)
            }
        })
        .collect();
    let mut types = Vec::with_capacity(num_types);
    for _ in 0..num_types {
        let x = reader.take(4)?.to_vec();
        let isdst = *reader.take(1)?.first()?;
        if isdst > 1 {
            return None;
        }
        let idx = *reader.take(1)?.first()?;
        if usize::from(idx) > chars {
            return None;
        }
        types.push(TType {
            offset: decode32(&x),
            isdst,
            idx,
            isstd: false,
            isgmt: false,
        });
    }
    let names = reader.take(chars)?.to_vec();
    let mut leaps = Vec::with_capacity(num_leaps);
    for _ in 0..num_leaps {
        let x = reader.take(trans_width)?;
        let transition = if trans_width == 4 {
            i64::from(decode32(x))
        } else {
            decode64(x)
        };
        let change = i64::from(decode32(reader.take(4)?));
        leaps.push(Leap { transition, change });
    }
    for ty in types.iter_mut().take(num_isstd) {
        ty.isstd = *reader.take(1)?.first()? != 0;
    }
    for ty in types.iter_mut().take(num_isgmt) {
        ty.isgmt = *reader.take(1)?.first()? != 0;
    }
    let mut tzspec = None;
    let mut tzspec_area = None;
    if trans_width == 8 {
        let newline = reader.take(1).map(|b| b[0]);
        if newline == Some(b'\n')
            && let Some(body) = reader.take(tzspec_len - 1)
        {
            // C の文字列として読む(最初の NUL まで)。
            let end = body.iter().position(|&b| b == 0).unwrap_or(body.len());
            tzspec = Some(body[..end].to_vec());
            tzspec_area = Some(body.to_vec());
        }
    }
    if tzspec.as_ref().is_some_and(|s| s.is_empty()) {
        tzspec = None;
    }
    // glibc は型が無い本文も読めた本文として使い、型 0 を配列の外から読む(未定義。旧版は信号か終了 1 で終わる)。
    // 2026-11-27 21:10 の管理担当の決定(R4H に限る)で、`import time` の `invalid GMT offset` にする(`init_timezone`)。
    if num_types == 0 {
        return Some(TzFile::NoTypes);
    }
    let (rule_stdoff, rule_dstoff) = if num_transitions == 0 {
        (i64::from(types[0].offset), Some(i64::from(types[0].offset)))
    } else {
        let mut stdoff = 0;
        for i in (0..num_transitions).rev() {
            let ty = types[usize::from(type_idxs[i])];
            if ty.isdst == 0 {
                stdoff = i64::from(ty.offset);
                break;
            }
        }
        (stdoff, None)
    };
    Some(TzFile::Data(
        TzData {
            transitions,
            type_idxs,
            num_types,
            types,
            leaps,
            tzspec,
            chars: names,
            tzspec_area,
        },
        rule_stdoff,
        rule_dstoff,
    ))
}

impl Glibc {
    /// `TZ` と `TZDIR` の生バイト。
    pub fn new(tz: Option<&[u8]>, tzdir: Option<&[u8]>) -> Self {
        Self {
            tz_env: tz.map(<[u8]>::to_vec),
            tzdir: tzdir.map(<[u8]>::to_vec),
            initialized: false,
            use_tzfile: false,
            data: TzData::default(),
            rule_stdoff: 0,
            rule_dstoff: 0,
            rules: [Rule::default(); 2],
            no_types: false,
            zone: None,
        }
    }

    /// 読んだ本文が、型が 0 個の TZif だったか(`localtime` の後に見る。R4X-2 の記録の日時が使う)。
    #[allow(dead_code)]
    pub fn has_no_types(&self) -> bool {
        self.no_types
    }

    /// 旧 Python の `time` の読み込み(`init_timezone`)が呼ぶ 2 回の `localtime_r` と、その確かめ(`check_timezone`)。
    /// 型が 0 個の TZif を読んだときは、2 回の呼出しの後に `invalid GMT offset` にする。
    pub fn init_timezone(&mut self, now: i64) -> Result<(), PyException> {
        let t = (now / YEAR) * YEAR;
        let jan = self.localtime(t).map(|tm| Zone {
            gmtoff: tm.gmtoff,
            name: self.zone.clone(),
        });
        let jul = self.localtime(t + YEAR / 2).map(|tm| Zone {
            gmtoff: tm.gmtoff,
            name: self.zone.clone(),
        });
        if self.no_types {
            return Err(invalid_gmt_offset());
        }
        check_timezone(jan, jul)
    }

    /// `zone_names[idx]` から読む C の文字列(`__tzstring`)。`zone_names` の中に NUL が無ければ、直後の
    /// `tzspec_area` へ続けて読む。どちらにも続きが無い(版 1・末尾の書式を読めなかった・略称の位置が並びの終わり)
    /// ときは、2026-11-28 10:50 の管理担当の決定 (b)(R4H に限る)で比較の前提の外とし、`zone_names` の終わりで切る。
    /// この動きは単体テストの固定の期待で確かめる(`abbreviations_without_nul_and_continuation_end_at_the_table`)。
    fn zone_name(&self, idx: u8) -> Vec<u8> {
        let names = self.data.chars.get(usize::from(idx)..).unwrap_or(&[]);
        if let Some(end) = names.iter().position(|&b| b == 0) {
            return names[..end].to_vec();
        }
        let mut name = names.to_vec();
        if let Some(area) = &self.data.tzspec_area {
            let end = area.iter().position(|&b| b == 0).unwrap_or(area.len());
            name.extend_from_slice(&area[..end]);
        }
        name
    }

    /// `__tzfile_read(file)`。読めれば `use_tzfile` が真になる。
    fn tzfile_read(&mut self, file: &[u8]) -> Read {
        self.use_tzfile = false;
        if file.is_empty() {
            return Read::Lost;
        }
        let path = if file.first() == Some(&b'/') {
            file.to_vec()
        } else {
            let mut dir = match self.tzdir.as_deref() {
                Some(dir) if !dir.is_empty() => dir.to_vec(),
                _ => TZDIR.to_vec(),
            };
            dir.push(b'/');
            dir.extend_from_slice(file);
            dir
        };
        use std::os::unix::ffi::OsStrExt;
        let Ok(bytes) = std::fs::read(std::ffi::OsStr::from_bytes(&path)) else {
            return Read::Lost;
        };
        let (data, stdoff, dstoff) = match parse_tzfile(&bytes) {
            None => return Read::Lost,
            Some(TzFile::NoTypes) => return Read::NoTypes,
            Some(TzFile::Data(data, stdoff, dstoff)) => (data, stdoff, dstoff),
        };
        self.data = data;
        self.rule_stdoff = stdoff;
        if let Some(dstoff) = dstoff {
            self.rule_dstoff = dstoff;
        }
        self.use_tzfile = true;
        Read::Used
    }

    /// `__tzfile_default(std, dst, stdoff, dstoff)`。
    fn tzfile_default(&mut self, stdoff: i32, dstoff: i32) {
        // 型が 0 個の `posixrules` は、glibc も `num_types < 2` で使わない(下の確かめと同じ結果)。
        if self.tzfile_read(TZDEFRULES) != Read::Used {
            return;
        }
        if self.data.num_types < 2 {
            self.use_tzfile = false;
            return;
        }
        self.data.num_types = 2;
        let mut isdst = false;
        for i in 0..self.data.transitions.len() {
            let ty = self.data.types[usize::from(self.data.type_idxs[i])];
            self.data.type_idxs[i] = ty.isdst;
            if ty.isgmt {
            } else if isdst && !ty.isstd {
                self.data.transitions[i] += i64::from(dstoff) - self.rule_dstoff;
            } else {
                self.data.transitions[i] += i64::from(stdoff) - self.rule_stdoff;
            }
            isdst = ty.isdst != 0;
        }
        self.rule_stdoff = i64::from(stdoff);
        self.rule_dstoff = i64::from(dstoff);
        self.data.types[0].offset = stdoff;
        self.data.types[0].isdst = 0;
        self.data.types[1].offset = dstoff;
        self.data.types[1].isdst = 1;
        // glibc は略称を `TZ` の 2 つの名前に替える。名前は `parse_tzname` が受けた ASCII なので、UTF-8 として必ず
        // 読める。ここでは空の略称にする(`import time` の確かめの結果は変わらない)。
        self.data.types[0].idx = 0;
        self.data.types[1].idx = 0;
        self.data.chars = Vec::new();
        self.data.tzspec_area = None;
    }

    /// `parse_offset(&tz, whichrule)`。
    fn parse_offset(&mut self, tz: &[u8], pos: usize, which: usize) -> Option<usize> {
        let first = tz.get(pos).copied();
        if which == 0
            && (first.is_none()
                || (first != Some(b'+')
                    && first != Some(b'-')
                    && !first.is_some_and(|b| b.is_ascii_digit())))
        {
            return None;
        }
        let mut p = pos;
        let sign: i64 = if matches!(first, Some(b'+' | b'-')) {
            p += 1;
            if first == Some(b'-') { 1 } else { -1 }
        } else {
            -1
        };
        let (count, hh, mm, ss, consumed) = scan_hms(&tz[p..], (0, 0, 0));
        if count > 0 {
            self.rules[which].offset = (sign * i64::from(compute_offset(ss, mm, hh))) as i32;
        } else if which == 0 {
            self.rules[0].offset = 0;
            return None;
        } else {
            self.rules[1].offset = self.rules[0].offset.wrapping_add(60 * 60);
        }
        Some(p + consumed)
    }

    /// `parse_rule(&tz, whichrule)`。
    fn parse_rule(&mut self, tz: &[u8], pos: usize, which: usize) -> Option<usize> {
        let mut p = pos + usize::from(tz.get(pos) == Some(&b','));
        let at = |i: usize| tz.get(i).copied();
        let rule = &mut self.rules[which];
        if at(p) == Some(b'J') || at(p).is_some_and(|b| b.is_ascii_digit()) {
            rule.kind = if at(p) == Some(b'J') {
                Kind::J1
            } else {
                Kind::J0
            };
            if rule.kind == Kind::J1 {
                p += 1;
                if !at(p).is_some_and(|b| b.is_ascii_digit()) {
                    return None;
                }
            }
            // strtoul(tz, &end, 10)(ここでは数字で始まる)。
            let start = p;
            let mut d: u64 = 0;
            while let Some(digit) = at(p).filter(|b| b.is_ascii_digit()) {
                d = d.saturating_mul(10).saturating_add(u64::from(digit - b'0'));
                p += 1;
            }
            if p == start || d > 365 {
                return None;
            }
            if rule.kind == Kind::J1 && d == 0 {
                return None;
            }
            rule.d = d as u16;
        } else if at(p) == Some(b'M') {
            rule.kind = Kind::M;
            // sscanf(tz, "M%hu.%hu.%hu%n", …)。読めた値は、確かめる前に書かれる。
            let mut q = p + 1;
            let mut count = 0;
            let mut consumed = None;
            if let Some((m, next)) = scan_hu(tz, q) {
                rule.m = m;
                count = 1;
                q = next;
                if at(q) == Some(b'.')
                    && let Some((n, next)) = scan_hu(tz, q + 1)
                {
                    rule.n = n;
                    count = 2;
                    q = next;
                    if at(q) == Some(b'.')
                        && let Some((d, next)) = scan_hu(tz, q + 1)
                    {
                        rule.d = d;
                        count = 3;
                        consumed = Some(next);
                    }
                }
            }
            if count != 3 || rule.m < 1 || rule.m > 12 || rule.n < 1 || rule.n > 5 || rule.d > 6 {
                return None;
            }
            p = consumed.expect("3 つ読めた");
        } else if at(p).is_none() {
            rule.kind = Kind::M;
            if which == 0 {
                (rule.m, rule.n, rule.d) = (3, 2, 0);
            } else {
                (rule.m, rule.n, rule.d) = (11, 1, 0);
            }
        } else {
            return None;
        }
        match at(p) {
            None | Some(b',') => rule.secs = 2 * 60 * 60,
            Some(b'/') => {
                p += 1;
                at(p)?;
                let negative = at(p) == Some(b'-');
                p += usize::from(negative);
                let (_, hh, mm, ss, consumed) = scan_hms(&tz[p..], (2, 0, 0));
                p += consumed;
                let secs = i32::from(hh) * 60 * 60 + i32::from(mm) * 60 + i32::from(ss);
                rule.secs = if negative { -secs } else { secs };
            }
            Some(_) => return None,
        }
        rule.computed_for = -1;
        Some(p)
    }

    /// `__tzset_parse_tz(tz)`。
    fn parse_tz(&mut self, tz: &[u8]) {
        self.rules = [Rule::default(); 2];
        let Some(p) = parse_tzname(tz, 0) else {
            return;
        };
        let Some(mut p) = self.parse_offset(tz, p, 0) else {
            return;
        };
        if p < tz.len() {
            if let Some(next) = parse_tzname(tz, p) {
                p = next;
                p = self.parse_offset(tz, p, 1).unwrap_or(p);
                let rest = &tz[p..];
                if rest.is_empty() || rest == b"," {
                    let (stdoff, dstoff) = (self.rules[0].offset, self.rules[1].offset);
                    self.tzfile_default(stdoff, dstoff);
                    if self.use_tzfile {
                        return;
                    }
                }
            }
            if let Some(next) = self.parse_rule(tz, p, 0) {
                let _ = self.parse_rule(tz, next, 1);
            }
        } else {
            self.rules[1].offset = self.rules[0].offset;
        }
    }

    /// `tzset_internal(0)`(最初の 1 回だけ)。
    fn tzset_internal(&mut self) {
        if self.initialized {
            return;
        }
        self.initialized = true;
        let mut tz: Option<Vec<u8>> = self.tz_env.clone();
        if tz.as_deref() == Some(b"") {
            tz = Some(b"Universal".to_vec());
        }
        if let Some(value) = tz.as_mut()
            && value.first() == Some(&b':')
        {
            value.remove(0);
        }
        // `TZ` が無ければ `/etc/localtime`。型が 0 個なら、2026-11-28 10:50 の管理担当の決定 (a) で ① と同じく止める。
        let tz = tz.unwrap_or_else(|| TZDEFAULT.to_vec());
        match self.tzfile_read(&tz) {
            Read::Used => return,
            // 型が 0 個の本文。`import time` の確かめで止める(この後の時刻は UTC の扱いで、使われない)。
            Read::NoTypes => {
                self.no_types = true;
                self.rules = [Rule::default(); 2];
                return;
            }
            Read::Lost => {}
        }
        if tz.is_empty() || tz == TZDEFAULT {
            self.rules = [Rule::default(); 2];
            self.rules[0].change = -1;
            self.rules[1].change = -1;
            return;
        }
        self.parse_tz(&tz);
    }

    /// `compute_change(rule, year)`。
    fn compute_change(rule: &mut Rule, year: i32) {
        if year != -1 && rule.computed_for == year {
            return;
        }
        let y = i64::from(year);
        let mut t: i64 = if year > 1970 {
            ((y - 1970) * 365 + ((y - 1) / 4 - 1970 / 4) - ((y - 1) / 100 - 1970 / 100)
                + ((y - 1) / 400 - 1970 / 400))
                * SECS_PER_DAY
        } else {
            0
        };
        match rule.kind {
            Kind::J1 => {
                t += (i64::from(rule.d) - 1) * SECS_PER_DAY;
                if rule.d >= 60 && is_leap(y) {
                    t += SECS_PER_DAY;
                }
            }
            Kind::J0 => t += i64::from(rule.d) * SECS_PER_DAY,
            Kind::M => {
                let leap = is_leap(y);
                let m = i64::from(rule.m);
                t += mon_yday(leap, m - 1) * SECS_PER_DAY;
                let m1 = (m + 9) % 12 + 1;
                let yy0 = if rule.m <= 2 { y - 1 } else { y };
                let yy1 = yy0 / 100;
                let yy2 = yy0 % 100;
                let mut dow = ((26 * m1 - 2) / 10 + 1 + yy2 + yy2 / 4 + yy1 / 4 - 2 * yy1) % 7;
                if dow < 0 {
                    dow += 7;
                }
                let mut d = i64::from(rule.d) - dow;
                if d < 0 {
                    d += 7;
                }
                let length = mon_yday(leap, m) - mon_yday(leap, m - 1);
                let mut i = 1;
                while i < rule.n {
                    if d + 7 >= length {
                        break;
                    }
                    d += 7;
                    i += 1;
                }
                t += d * SECS_PER_DAY;
            }
        }
        rule.change = t - i64::from(rule.offset) + i64::from(rule.secs);
        rule.computed_for = year;
    }

    /// `__tz_compute(timer, tm, 1)`。
    fn tz_compute(&mut self, timer: i64, tm: &mut Tm) {
        let year = (1900 + tm.year) as i32;
        Self::compute_change(&mut self.rules[0], year);
        Self::compute_change(&mut self.rules[1], year);
        let isdst = if self.rules[0].change > self.rules[1].change {
            timer < self.rules[1].change || timer >= self.rules[0].change
        } else {
            timer >= self.rules[0].change && timer < self.rules[1].change
        };
        tm.isdst = i32::from(isdst);
        tm.gmtoff = i64::from(self.rules[usize::from(isdst)].offset);
    }

    /// `__tzfile_compute(timer, 1, …)`。戻りは(閏秒の補正, 閏秒に当たった数)。
    fn tzfile_compute(&mut self, timer: i64, tm: &mut Tm) -> (i64, i64) {
        let num_transitions = self.data.transitions.len();
        let transitions = &self.data.transitions;
        let index = if num_transitions == 0 || timer < transitions[0] {
            let mut i = 0;
            while i < self.data.num_types && self.data.types[i].isdst != 0 {
                i += 1;
            }
            if i == self.data.num_types {
                i = 0;
            }
            Some(i)
        } else if timer >= transitions[num_transitions - 1] {
            match self.data.tzspec.clone() {
                None => Some(usize::from(self.data.type_idxs[num_transitions - 1])),
                Some(spec) => {
                    self.parse_tz(&spec);
                    if offtime(timer, 0, tm) {
                        self.tz_compute(timer, tm);
                        None
                    } else {
                        Some(usize::from(self.data.type_idxs[num_transitions - 1]))
                    }
                }
            }
        } else {
            let mut lo = 0usize;
            let mut hi = num_transitions - 1;
            let guess = (transitions[num_transitions - 1] - timer) / 15_778_476;
            let mut found = None;
            if let Ok(guess) = usize::try_from(guess)
                && guess < num_transitions
            {
                let mut i = num_transitions - 1 - guess;
                if timer < transitions[i] {
                    if i < 10 || timer >= transitions[i - 10] {
                        while timer < transitions[i - 1] {
                            i -= 1;
                        }
                        found = Some(i);
                    } else {
                        hi = i - 10;
                    }
                } else if i + 10 >= num_transitions || timer < transitions[i + 10] {
                    while timer >= transitions[i] {
                        i += 1;
                    }
                    found = Some(i);
                } else {
                    lo = i + 10;
                }
            }
            let i = found.unwrap_or_else(|| {
                while lo + 1 < hi {
                    let i = (lo + hi) / 2;
                    if timer < transitions[i] {
                        hi = i;
                    } else {
                        lo = i;
                    }
                }
                hi
            });
            Some(usize::from(self.data.type_idxs[i - 1]))
        };
        // `tm_zone` は `__tzname[isdst]`(glibc の確かめで `zone_names[info->idx]` と同じ文字列)。
        self.zone = None;
        if let Some(i) = index {
            let info = self.data.types[i];
            tm.isdst = i32::from(info.isdst);
            tm.gmtoff = i64::from(info.offset);
            self.zone = Some(self.zone_name(info.idx));
        }
        // 閏秒: TIMER 以前の最後の補正。
        let leaps = &self.data.leaps;
        let mut i = leaps.len();
        loop {
            if i == 0 {
                return (0, 0);
            }
            i -= 1;
            if timer >= leaps[i].transition {
                break;
            }
        }
        let correction = leaps[i].change;
        let mut hit = 0;
        let previous = if i == 0 { 0 } else { leaps[i - 1].change };
        if timer == leaps[i].transition && leaps[i].change > previous {
            hit = 1;
            while i > 0
                && leaps[i].transition == leaps[i - 1].transition + 1
                && leaps[i].change == leaps[i - 1].change + 1
            {
                hit += 1;
                i -= 1;
            }
        }
        (correction, hit)
    }

    /// `localtime_r(&timer, &tm)`(`__tz_convert(timer, 1, tp)`)。失敗は `None`(`EOVERFLOW`)。
    pub fn localtime(&mut self, timer: i64) -> Option<Tm> {
        self.tzset_internal();
        let mut tm = Tm::default();
        let (correction, extra) = if self.use_tzfile {
            self.tzfile_compute(timer, &mut tm)
        } else {
            self.zone = None;
            if !offtime(timer, 0, &mut tm) {
                return None;
            }
            self.tz_compute(timer, &mut tm);
            (0, 0)
        };
        if !offtime(timer, tm.gmtoff - correction, &mut tm) {
            return None;
        }
        tm.sec += extra;
        Some(tm)
    }
}

#[cfg(test)]
pub(super) mod tests {
    use super::super::fs::tests::Scratch;
    use super::*;

    fn offset_of(tz: Option<&str>, tzdir: Option<&str>, timer: i64) -> String {
        let mut state = Glibc::new(tz.map(str::as_bytes), tzdir.map(str::as_bytes));
        let _ = state.init_timezone(timer);
        format(&state.localtime(timer).unwrap())
    }

    /// 2026-11-27T00:00:00Z。
    const NOV: i64 = 1_795_737_600;
    /// 2026-07-01T00:00:00Z。
    const JUL: i64 = 1_782_864_000;

    #[test]
    fn utc_and_fixed_posix_strings() {
        assert_eq!(
            format(&Glibc::new(Some(b"UTC0"), None).localtime(0).unwrap()),
            "1970-01-01T00:00:00+0000"
        );
        for (tz, zone) in [
            ("Foo", "+0000"),
            ("a", "+0000"),
            (":", "+0000"),
            ("UTC0", "+0000"),
            ("JST-9", "+0900"),
            ("XXX+5:30", "-0530"),
            ("IST-5:30", "+0530"),
            ("<+0530>-5:30", "+0530"),
            ("ABC-24:59:59", "+2459"),
            ("ABC-99:99:99", "+2459"),
            ("ABC 5", "+0000"),
        ] {
            let date = offset_of(Some(tz), Some("/nonexistent-tzdir"), NOV);
            assert!(date.ends_with(zone), "{tz} {date}");
        }
        assert_eq!(
            offset_of(Some("JST-9"), Some("/nonexistent-tzdir"), NOV),
            "2026-11-27T09:00:00+0900"
        );
    }

    #[test]
    fn posix_rules_switch_daylight_time() {
        let none = Some("/nonexistent-tzdir");
        // 規則つき。
        assert!(offset_of(Some("EST5EDT,M3.2.0,M11.1.0"), none, NOV).ends_with("-0500"));
        assert!(offset_of(Some("EST5EDT,M3.2.0,M11.1.0"), none, JUL).ends_with("-0400"));
        // 規則が無く posixrules も無ければ、M3.2.0,M11.1.0。
        assert!(offset_of(Some("EST5EDT"), none, JUL).ends_with("-0400"));
        assert!(offset_of(Some("EST5EDT"), none, NOV).ends_with("-0500"));
        // 南半球(夏時間が年をまたぐ)。
        assert!(offset_of(Some("AEST-10AEDT,M10.1.0,M4.1.0/3"), none, JUL).ends_with("+1000"));
        assert!(offset_of(Some("AEST-10AEDT,M10.1.0,M4.1.0/3"), none, NOV).ends_with("+1100"));
        // 切り替えの前後(2026-03-08 07:00:00Z が EST→EDT)。
        let change = 1_772_953_200;
        assert!(offset_of(Some("EST5EDT,M3.2.0,M11.1.0"), none, change - 1).ends_with("-0500"));
        assert!(offset_of(Some("EST5EDT,M3.2.0,M11.1.0"), none, change).ends_with("-0400"));
        // Jn と n。
        assert!(offset_of(Some("AAA0BBB,J60,J300"), none, JUL).ends_with("+0100"));
        assert!(offset_of(Some("AAA0BBB,59,299"), none, JUL).ends_with("+0100"));
    }

    /// 自作の TZif(版 1〜3)。
    fn tzif(
        version: u8,
        transitions: &[(i64, u8)],
        types: &[(i32, u8)],
        leaps: &[(i64, i32)],
        footer: &str,
    ) -> Vec<u8> {
        let chars = b"AAA\0BBB\0";
        let block = |width: usize| {
            let mut out = Vec::new();
            out.extend_from_slice(b"TZif");
            out.push(version);
            out.extend_from_slice(&[0; 15]);
            for count in [
                0u32,
                0,
                leaps.len() as u32,
                transitions.len() as u32,
                types.len() as u32,
                chars.len() as u32,
            ] {
                out.extend_from_slice(&count.to_be_bytes());
            }
            for (t, _) in transitions {
                if width == 4 {
                    out.extend_from_slice(&(*t as i32).to_be_bytes());
                } else {
                    out.extend_from_slice(&t.to_be_bytes());
                }
            }
            for (_, ty) in transitions {
                out.push(*ty);
            }
            for (offset, dst) in types {
                out.extend_from_slice(&offset.to_be_bytes());
                out.push(*dst);
                out.push(if *dst == 0 { 0 } else { 4 });
            }
            out.extend_from_slice(chars);
            for (t, change) in leaps {
                if width == 4 {
                    out.extend_from_slice(&(*t as i32).to_be_bytes());
                } else {
                    out.extend_from_slice(&t.to_be_bytes());
                }
                out.extend_from_slice(&change.to_be_bytes());
            }
            out
        };
        let mut out = block(4);
        if version != 0 {
            out.extend(block(8));
            out.push(b'\n');
            out.extend_from_slice(footer.as_bytes());
            out.push(b'\n');
        }
        out
    }

    #[test]
    fn tzif_versions_footers_and_leap_seconds() {
        let scratch = Scratch::new("tzif");
        let dir = scratch.0.to_str().unwrap().to_owned();
        // 版 1: 遷移の後は最後の型。
        std::fs::write(
            scratch.path("v1"),
            tzif(0, &[(0, 1)], &[(3600, 0), (7200, 1)], &[], ""),
        )
        .unwrap();
        assert!(offset_of(Some("v1"), Some(&dir), NOV).ends_with("+0200"));
        assert!(offset_of(Some("v1"), Some(&dir), -10).ends_with("+0100"));
        // 版 2 と 3: 最後の遷移の後は末尾の POSIX の書式。
        for version in *b"23" {
            std::fs::write(
                scratch.path("v2"),
                tzif(version, &[(0, 0)], &[(3600, 0)], &[], "JST-9"),
            )
            .unwrap();
            assert!(offset_of(Some("v2"), Some(&dir), NOV).ends_with("+0900"));
            assert!(offset_of(Some(&format!("{dir}/v2")), None, NOV).ends_with("+0900"));
        }
        // 末尾の書式が無い版 2 は読めない本文として、名前を POSIX の書式として読む(`v2x` は UTC)。
        let mut bad = tzif(b'2', &[(0, 0)], &[(3600, 0)], &[], "");
        bad.truncate(bad.len() - 2);
        std::fs::write(scratch.path("v2x"), bad).unwrap();
        assert!(offset_of(Some("v2x"), Some(&dir), NOV).ends_with("+0000"));
        // 閏秒: 補正の分だけ前の時刻になり、ちょうどの時刻は 60 秒。
        std::fs::write(
            scratch.path("leap"),
            tzif(b'2', &[], &[(0, 0)], &[(1000, 1), (2000, 2)], "UTC0"),
        )
        .unwrap();
        let mut state = Glibc::new(Some(b"leap"), Some(dir.as_bytes()));
        assert_eq!(
            format(&state.localtime(1500).unwrap()),
            "1970-01-01T00:24:59+0000"
        );
        let mut state = Glibc::new(Some(b"leap"), Some(dir.as_bytes()));
        // 2000 - 2 = 1998 秒(00:33:18)に、当たった閏秒の 1 秒を足す。
        assert_eq!(
            format(&state.localtime(2000).unwrap()),
            "1970-01-01T00:33:19+0000"
        );
    }

    /// 型と略称の並びを自由に置く TZif。`types` は(時差, 夏時間か, 略称の位置)。
    pub(crate) fn tzif_raw(
        version: u8,
        transitions: &[(i64, u8)],
        types: &[(i32, u8, u8)],
        chars: &[u8],
        leaps: &[(i64, i32)],
        footer: &[u8],
    ) -> Vec<u8> {
        let block = |width: usize| {
            let mut out = Vec::new();
            out.extend_from_slice(b"TZif");
            out.push(version);
            out.extend_from_slice(&[0; 15]);
            for count in [
                0u32,
                0,
                leaps.len() as u32,
                transitions.len() as u32,
                types.len() as u32,
                chars.len() as u32,
            ] {
                out.extend_from_slice(&count.to_be_bytes());
            }
            for (t, _) in transitions {
                if width == 4 {
                    out.extend_from_slice(&(*t as i32).to_be_bytes());
                } else {
                    out.extend_from_slice(&t.to_be_bytes());
                }
            }
            for (_, ty) in transitions {
                out.push(*ty);
            }
            for (offset, dst, idx) in types {
                out.extend_from_slice(&offset.to_be_bytes());
                out.push(*dst);
                out.push(*idx);
            }
            out.extend_from_slice(chars);
            for (t, change) in leaps {
                if width == 4 {
                    out.extend_from_slice(&(*t as i32).to_be_bytes());
                } else {
                    out.extend_from_slice(&t.to_be_bytes());
                }
                out.extend_from_slice(&change.to_be_bytes());
            }
            out
        };
        let mut out = block(4);
        if version != 0 {
            out.extend(block(8));
            out.push(b'\n');
            out.extend_from_slice(footer);
            out.push(b'\n');
        }
        out
    }

    /// `import_time` の結果(成功は `None`、失敗は「型: 文」)。
    fn import_of(tz: &str, tzdir: Option<&str>, startup: i64) -> Option<String> {
        let env = HostEnv {
            tz: Some(tz.as_bytes().to_vec()),
            tzdir: tzdir.map(|dir| dir.as_bytes().to_vec()),
            ..HostEnv::default()
        };
        import_time(&env, startup).err().map(|error| {
            let message: String = error
                .message
                .as_codepoints()
                .iter()
                .map(|&c| char::from_u32(c).unwrap())
                .collect();
            format!("{}: {message}", error.type_name)
        })
    }

    const GMT: &str = "RuntimeError: invalid GMT offset";

    /// 2026-11-27 21:10 の管理担当の決定 ①: 型が 0 個の TZif は、`import time` の `invalid GMT offset` で止まる。
    #[cfg(not(target_os = "macos"))]
    #[test]
    fn a_tzif_without_types_fails_the_import_of_time() {
        let scratch = Scratch::new("tz-no-types");
        let dir = scratch.0.to_str().unwrap().to_owned();
        let files: [(&str, Vec<u8>); 6] = [
            ("zero-v1", tzif_raw(0, &[], &[], b"", &[], b"")),
            ("zero-v1-chars", tzif_raw(0, &[], &[], b"AAA\0", &[], b"")),
            ("zero-v2-jst", tzif_raw(b'2', &[], &[], b"", &[], b"JST-9")),
            ("zero-v2-empty", tzif_raw(b'2', &[], &[], b"", &[], b"")),
            (
                "zero-v2-dst",
                tzif_raw(b'2', &[], &[], b"", &[], b"EST5EDT,M3.2.0,M11.1.0"),
            ),
            (
                "zero-v2-leap",
                tzif_raw(b'2', &[], &[], b"", &[(1000, 1)], b"UTC0"),
            ),
        ];
        for (name, data) in &files {
            std::fs::write(scratch.path(name), data).unwrap();
            for startup in [NOV, JUL, 0] {
                assert_eq!(
                    import_of(name, Some(&dir), startup).as_deref(),
                    Some(GMT),
                    "{name}"
                );
            }
            let path = format!("{dir}/{name}");
            assert_eq!(import_of(&path, None, NOV).as_deref(), Some(GMT), "{name}");
            assert_eq!(
                import_of(&format!(":{path}"), None, NOV).as_deref(),
                Some(GMT)
            );
        }
        // 型が 0 個で遷移がある本文は、glibc も読めない本文として捨てる(名前を POSIX の書式として読み、UTC)。
        std::fs::write(
            scratch.path("zero-v2-trans"),
            tzif_raw(b'2', &[(0, 0)], &[], b"", &[], b"JST-9"),
        )
        .unwrap();
        assert_eq!(import_of("zero-v2-trans", Some(&dir), NOV), None);
        // 型が 0 個の `posixrules` は、glibc も使わない(規則の無い夏時間は M3.2.0,M11.1.0)。
        std::fs::write(
            scratch.path("posixrules"),
            tzif_raw(b'2', &[], &[], b"", &[], b"JST-9"),
        )
        .unwrap();
        assert_eq!(import_of("EST5EDT", Some(&dir), NOV), None);
        assert!(offset_of(Some("EST5EDT"), Some(&dir), JUL).ends_with("-0400"));
    }

    /// `init_timezone` の確かめ: 1 月か 7 月の時差が ±48 時間の外なら `invalid GMT offset`(ちょうど 48 時間は通る)。
    #[cfg(not(target_os = "macos"))]
    #[test]
    fn an_offset_beyond_48_hours_fails_the_import_of_time() {
        let scratch = Scratch::new("tz-range");
        let dir = scratch.0.to_str().unwrap().to_owned();
        for (offset, expected) in [
            (172_800, None),
            (-172_800, None),
            (172_801, Some(GMT)),
            (-172_801, Some(GMT)),
            (i32::MAX, Some(GMT)),
            (i32::MIN, Some(GMT)),
        ] {
            for version in [0, b'2'] {
                std::fs::write(
                    scratch.path("one"),
                    tzif_raw(version, &[], &[(offset, 0, 0)], b"ONE\0", &[], b"<ONE>0"),
                )
                .unwrap();
                assert_eq!(
                    import_of("one", Some(&dir), NOV).as_deref(),
                    expected,
                    "{offset}"
                );
            }
        }
        // 2026 年の 1 月は 1 時間、7 月だけ 48 時間を超える(遷移は 1 月と 7 月の時刻の間)。
        let types = [(3600, 0, 0), (172_801, 1, 4)];
        let half = tzif_raw(0, &[(1_775_000_000, 1)], &types, b"AAA\0BBB\0", &[], b"");
        std::fs::write(scratch.path("half"), half).unwrap();
        assert_eq!(import_of("half", Some(&dir), NOV).as_deref(), Some(GMT));
        // 起動が前の年なら、1 月も 7 月も 1 時間(遷移の前)で通る。
        assert_eq!(import_of("half", Some(&dir), NOV - YEAR), None);
    }

    /// `init_timezone` の確かめ: 略称の先頭の 9 バイトを UTF-8 で読む。読む順は、南半球なら(7 月, 1 月)、
    /// そうでなければ(1 月, 7 月)。`zone_names` に NUL が無ければ、末尾の POSIX の書式の領域へ続けて読む。
    #[cfg(not(target_os = "macos"))]
    #[test]
    fn the_abbreviations_must_be_utf8_for_the_import_of_time() {
        let scratch = Scratch::new("tz-names");
        let dir = scratch.0.to_str().unwrap().to_owned();
        let one = |name: &str, chars: &[u8], footer: &[u8]| {
            std::fs::write(
                scratch.path(name),
                tzif_raw(b'2', &[], &[(3600, 0, 0)], chars, &[], footer),
            )
            .unwrap();
            import_of(name, Some(&dir), NOV)
        };
        let decode = "UnicodeDecodeError: 'utf-8' codec can't decode";
        assert_eq!(
            one("bad", b"\xff\xfeX\0", b"X-1").unwrap(),
            format!("{decode} byte 0xff in position 0: invalid start byte")
        );
        // 9 バイトで切ると、2 バイトの文字の途中になる。
        assert_eq!(
            one("cut", "ABCDEFGHé\0".as_bytes(), b"X-1").unwrap(),
            format!("{decode} byte 0xc3 in position 8: unexpected end of data")
        );
        // 10 バイト目からの文字は読まない。
        assert_eq!(one("long", "ABCDEFGHIé\0".as_bytes(), b"X-1"), None);
        assert_eq!(one("utf8", "日本\0".as_bytes(), b"X-1"), None);
        // NUL の無い略称は、末尾の書式の領域へ続く(`AB` + `\xffQ0`)。
        assert_eq!(
            one("spill", b"AB", b"\xffQ0").unwrap(),
            format!("{decode} byte 0xff in position 2: invalid start byte")
        );
        // 2 つの型の名前の両方が読めないとき、どちらの誤りになるか。遷移は 1 月の時刻の前と、1 月と 7 月の間。
        let both = |name: &str, jan: i32, jul: i32| {
            let types = [(jul, 0, 0), (jan, 1, 2)];
            let data = tzif_raw(
                0,
                &[(1_767_225_500, 1), (1_775_000_000, 0)],
                &types,
                b"\xfb\0\xfa\0",
                &[],
                b"",
            );
            std::fs::write(scratch.path(name), data).unwrap();
            import_of(name, Some(&dir), NOV).unwrap()
        };
        // 南半球(1 月の時差が大きい): 7 月の名前(0xfb)から読む。
        assert_eq!(
            both("south", 7200, 3600),
            format!("{decode} byte 0xfb in position 0: invalid start byte")
        );
        // 北半球: 1 月の名前(0xfa)から読む。
        assert_eq!(
            both("north", 3600, 7200),
            format!("{decode} byte 0xfa in position 0: invalid start byte")
        );
        // 規則の書式の略称は ASCII だけなので、POSIX の書式では必ず通る。
        assert_eq!(
            import_of("<+0530>-5:30", Some("/nonexistent-tzdir"), NOV),
            None
        );
    }

    /// 2026-11-28 10:50 の管理担当の決定 (b): NUL の無い略称で、後に読める続きが無い本文(版 1・末尾の書式を読めない
    /// 版 2・略称の位置が並びの終わり)は比較の前提の外。期待は今の Rust の結果(`zone_names` の終わりで切る)。
    #[cfg(not(target_os = "macos"))]
    #[test]
    fn abbreviations_without_nul_and_continuation_end_at_the_table() {
        let scratch = Scratch::new("tz-no-nul");
        let dir = scratch.0.to_str().unwrap().to_owned();
        // 版 2 で、末尾の書式の前の改行が無い本文(glibc は読めた本文として使い、末尾の書式だけを捨てる)。
        let mut unread = tzif_raw(b'2', &[], &[(3600, 0, 0)], b"AB", &[], b"JST-9");
        let newline = unread.len() - b"JST-9\n".len() - 1;
        assert_eq!(unread[newline], b'\n');
        unread[newline] = b'X';
        let files: [(&str, Vec<u8>, &[u8]); 3] = [
            (
                "v1",
                tzif_raw(0, &[], &[(3600, 0, 0)], b"AB", &[], b""),
                b"AB",
            ),
            // 略称の位置が並びの終わり(`idx == chars`。glibc は受ける)。
            (
                "v1-at-end",
                tzif_raw(0, &[], &[(3600, 0, 2)], b"AB", &[], b""),
                b"",
            ),
            ("v2-unread", unread, b"AB"),
        ];
        for (name, data, zone) in &files {
            std::fs::write(scratch.path(name), data).unwrap();
            assert_eq!(import_of(name, Some(&dir), NOV), None, "{name}");
            let mut state = Glibc::new(Some(name.as_bytes()), Some(dir.as_bytes()));
            let date = format(&state.localtime(NOV).unwrap());
            assert_eq!(date, "2026-11-27T01:00:00+0100", "{name}");
            assert_eq!(state.zone.as_deref(), Some(*zone), "{name}");
        }
        // 対照: 末尾の書式を読める版 2 は、続けて読む(`AB` + `JST-9`)。
        std::fs::write(
            scratch.path("v2-read"),
            tzif_raw(b'2', &[], &[(3600, 0, 0)], b"AB", &[], b"JST-9"),
        )
        .unwrap();
        let mut state = Glibc::new(Some(b"v2-read"), Some(dir.as_bytes()));
        state.localtime(NOV).unwrap();
        assert_eq!(state.zone.as_deref(), Some(&b"ABJST-9"[..]));
    }

    /// 2026-11-27 21:10 の管理担当の決定 ②: 月の番号が 2 行の表を越える規則は、表の外を 0 と読む(比較の前提の外)。
    /// 期待は今の Rust の結果(基準の 24.04 の旧版は、うるう年の `M14.5.6`・`M65535.1.0` と、`M99.1.0` で -0500)。
    /// 月 0・13 と、週・曜日が範囲の外の規則は旧版と同じ値(旧版とそのまま比べる)。
    #[test]
    fn months_beyond_the_table_read_zero() {
        let none = Some("/nonexistent-tzdir");
        // 2024-07-01・2024-02-29・2026-07-01・2026-11-27(どれも 00:00:00Z)。
        let (jul24, feb24, jul26) = (1_719_792_000, 1_709_164_800, JUL);
        for (tz, timer, expected) in [
            ("EST5EDT,M14.5.6,M11.1.0", jul24, "2024-06-30T20:00:00-0400"),
            ("EST5EDT,M14.5.6,M11.1.0", feb24, "2024-02-28T20:00:00-0400"),
            ("EST5EDT,M14.5.6,M11.1.0", jul26, "2026-06-30T20:00:00-0400"),
            ("EST5EDT,M99.1.0,M11.1.0", jul26, "2026-06-30T20:00:00-0400"),
            ("EST5EDT,M99.1.0,M11.1.0", jul24, "2024-06-30T20:00:00-0400"),
            ("EST5EDT,M99.1.0,M11.1.0", NOV, "2026-11-26T20:00:00-0400"),
            ("EST5EDT,M99.1.0,M11.1.0", feb24, "2024-02-28T20:00:00-0400"),
            (
                "EST5EDT,M65535.1.0,M11.1.0",
                jul24,
                "2024-06-30T20:00:00-0400",
            ),
            (
                "EST5EDT,M65535.1.0,M11.1.0",
                feb24,
                "2024-02-28T20:00:00-0400",
            ),
            (
                "EST5EDT,M65535.1.0,M11.1.0",
                jul26,
                "2026-06-30T20:00:00-0400",
            ),
            // 旧版と同じ値(表の中か、表の直前の 0 を読む)。
            ("EST5EDT,M0.1.0,M11.1.0", jul26, "2026-06-30T20:00:00-0400"),
            ("EST5EDT,M0.1.0,M11.1.0", jul24, "2024-06-30T19:00:00-0500"),
            ("EST5EDT,M13.1.0,M11.1.0", jul26, "2026-06-30T19:00:00-0500"),
            ("EST5EDT,M13.2.0,M11.1.0", jul26, "2026-06-30T19:00:00-0500"),
            ("EST5EDT,M3.6.0,M11.1.0", jul26, "2026-06-30T20:00:00-0400"),
            ("EST5EDT,M3.1.7,M11.1.0", jul26, "2026-06-30T20:00:00-0400"),
            ("EST5EDT,M3.2.0,M11.6.0", jul26, "2026-06-30T20:00:00-0400"),
        ] {
            assert_eq!(offset_of(Some(tz), none, timer), expected, "{tz} {timer}");
            assert_eq!(import_of(tz, none, timer), None, "{tz}");
        }
    }

    #[test]
    fn scanf_follows_glibc() {
        assert_eq!(scan_hu(b" +5x", 0), Some((5, 3)));
        assert_eq!(scan_hu(b"-1", 0), Some((65535, 2)));
        assert_eq!(scan_hu(b"99999999999999999999999", 0), Some((65535, 23)));
        assert_eq!(scan_hu(b"+", 0), None);
        assert_eq!(scan_hu(b"", 0), None);
        assert_eq!(scan_hms(b"5:30x", (0, 0, 0)), (2, 5, 30, 0, 4));
        assert_eq!(scan_hms(b"5: 30", (0, 0, 0)), (2, 5, 30, 0, 5));
        assert_eq!(scan_hms(b"5:x", (0, 0, 0)), (1, 5, 0, 0, 1));
        assert_eq!(scan_hms(b"x", (2, 0, 0)), (0, 2, 0, 0, 0));
    }

    #[test]
    fn the_z_format_truncates_seconds() {
        let tm = Tm {
            year: 126,
            mon: 10,
            mday: 27,
            hour: 1,
            min: 2,
            sec: 3,
            isdst: 0,
            gmtoff: -(5 * 3600 + 30 * 60 + 59),
        };
        assert_eq!(format(&tm), "2026-11-27T01:02:03-0530");
        assert_eq!(format(&Tm { year: -1901, ..tm }), "-1-11-27T01:02:03-0530");
        assert_eq!(format(&Tm { isdst: -1, ..tm }), "2026-11-27T01:02:03");
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn the_system_zoneinfo_follows_the_legacy_table() {
        // 作業機(Ubuntu 22.04・glibc 2.35)で旧版から取った表(`TZ` と時差)。CI の 24.04 の表は比較器が取り直す。
        let zoneinfo = std::path::Path::new("/usr/share/zoneinfo/Asia/Tokyo");
        if !zoneinfo.exists() {
            return;
        }
        for (tz, zone) in [
            ("UTC", "+0000"),
            ("", "+0000"),
            ("Asia/Nope", "+0000"),
            ("Asia/Tokyo", "+0900"),
            (":Asia/Tokyo", "+0900"),
            ("America/St_Johns", "-0330"),
            ("/usr/share/zoneinfo/Asia/Kolkata", "+0530"),
            ("EST5EDT", "-0500"),
        ] {
            let date = offset_of(Some(tz), None, NOV);
            assert!(date.ends_with(zone), "{tz} {date}");
        }
    }
}
