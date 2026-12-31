//! 開いたフォルダの名前の一覧(旧版の`os.scandir(fd)`)。S2E(#470)・R4K(#588)・R4V(#590)が使う(#615でまとめた)。
//!
//! - fdを複製して`fdopendir`する。読み取り権限だけのフォルダも読める(`openat(fd, ".")`の開き直しは検索権限が要るので使わない)。
//! - `.`と`..`は渡さない。順序はOSが返した順。
//! - 複製したfdは、元のfdと位置を共有する。読み終えたら、失敗したときも途中で捨てたときも、位置を先頭へ戻す
//!   (旧版の`ScandirIterator_closedir`の`rewinddir`)。
//! - `getdents`の`EINTR`は、再試行せずに誤りとして返す。
//! - 中身を読む時点はOSで違う。Linuxの[`Listing::open`]は読まない。Macの`fdopendir`は、最初の一塊を読む。
//!
//! 使い方は2つ。開いてすぐ1件ずつ渡す`environment_guard::scan_dir`(S2E・R4K)と、「開く」と「読む」の間に変化を起こす
//! 比較のために2つを分けて呼ぶ形(R4V)。
use rustix::fs::{self, Dir, SeekFrom};
use rustix::io::Errno;
use std::convert::Infallible;
use std::io;
use std::os::fd::BorrowedFd;

/// 一覧の失敗: OSの誤りか、呼び出し側の関数の失敗。
#[derive(Debug)]
pub enum ScanError<E> {
    /// fdの複製に失敗した(旧版の`os.scandir(fd)`は、ファイル名の無い`OSError`にする)。
    Dup(io::Error),
    /// `fdopendir`か読取りに失敗した(旧版は、ファイル名がfdの整数の`OSError`にする)。
    Os(io::Error),
    Callback(E),
}

/// 複製の失敗を区別しない呼び出し側のために、OSの誤りだけを取り出す。
fn plain(error: ScanError<Infallible>) -> io::Error {
    match error {
        ScanError::Dup(error) | ScanError::Os(error) => error,
        ScanError::Callback(never) => match never {},
    }
}

fn os_error(code: Errno) -> io::Error {
    io::Error::from_raw_os_error(code.raw_os_error())
}

/// 旧版の`os.scandir(fd)`の「開く」と「読む」を分けた形。
pub struct Listing<'fd> {
    fd: BorrowedFd<'fd>,
    dir: Option<Dir>,
}

impl<'fd> Listing<'fd> {
    /// fdを複製して`fdopendir`する。失敗したときは、位置を先頭へ戻さない(旧版も戻さない)。
    pub fn open(fd: BorrowedFd<'fd>) -> io::Result<Self> {
        Self::open_or_dup(fd).map_err(plain)
    }

    /// [`Listing::open`]と同じ。fdの複製の失敗を、ほかの失敗と区別して返す。
    pub fn open_or_dup<E>(fd: BorrowedFd<'fd>) -> Result<Self, ScanError<E>> {
        let dir = Some(Self::start(fd)?);
        Ok(Self { fd, dir })
    }

    fn start<E>(fd: BorrowedFd<'_>) -> Result<Dir, ScanError<E>> {
        let duplicate = rustix::io::fcntl_dupfd_cloexec(fd, 0)
            .map_err(|code| ScanError::Dup(os_error(code)))?;
        Dir::new(duplicate).map_err(|code| ScanError::Os(os_error(code)))
    }

    /// 名前をすべて読む。
    pub fn read(&mut self) -> io::Result<Vec<Vec<u8>>> {
        let mut names = Vec::new();
        self.read_each(|name| {
            names.push(name.to_vec());
            Ok(())
        })
        .map_err(plain)?;
        Ok(names)
    }

    /// 1項目を読むごとに`each`を呼ぶ(旧版の`tick(1)`と名前の追加の間に、次の項目を読まない)。`each`が失敗したら、そこで
    /// 読むのをやめる。2回目からは、開き直して先頭から読む(`EINTR`で呼び直されても、途中までの一覧を全部と取り違えない)。
    pub fn read_each<E>(
        &mut self,
        each: impl FnMut(&[u8]) -> Result<(), E>,
    ) -> Result<(), ScanError<E>> {
        if self.dir.is_none() {
            self.dir = Some(Self::start(self.fd)?);
        }
        let result = self.rest(each);
        self.close();
        result
    }

    fn rest<E>(
        &mut self,
        mut each: impl FnMut(&[u8]) -> Result<(), E>,
    ) -> Result<(), ScanError<E>> {
        while let Some(entry) = self.dir.as_mut().and_then(Dir::read) {
            let entry = entry.map_err(|code| ScanError::Os(os_error(code)))?;
            let name = entry.file_name().to_bytes();
            if name != b"." && name != b".." {
                each(name).map_err(ScanError::Callback)?;
            }
        }
        Ok(())
    }

    /// 複製したfdを閉じてから、位置を先頭へ戻す。rustixの`Dir::rewind`は次の読取りの前に巻き戻す印を持つだけなので、
    /// glibcの`rewinddir`と同じく、fdの位置を直接戻す(失敗は旧版も無視する)。
    fn close(&mut self) {
        if self.dir.take().is_some() {
            let _ = fs::seek(self.fd, SeekFrom::Start(0));
        }
    }
}

impl Drop for Listing<'_> {
    fn drop(&mut self) {
        self.close();
    }
}
