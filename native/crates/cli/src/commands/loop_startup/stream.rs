//! 旧 Python の `sys.stdout`・`sys.stderr`(`TextIOWrapper` → `BufferedWriter` → `FileIO`)の書き方。R4L 専用。
//!
//! R4G の `python_io::TextStream` と同じ動きに、待たずに書く設定のパイプが満杯のとき(`EAGAIN`)の経路を足す。
//! ほかの単位と共有する `python_io` の動きは変えられないので、CPython 3.10 の `Modules/_io/bufferedio.c`・`textio.c` から、ここに移した。
//!
//! `EAGAIN` は、`FileIO.write` では例外にならず `None` になる。
//! - 溜めない形(`PYTHONUNBUFFERED`): `TextIOWrapper` は戻り値を見ないので、書けなかった分は黙って消える。
//! - 溜める形: `BufferedWriter` が `BlockingIOError`(`write could not complete without blocking`)にし、書けなかった分を溜め場所に残す。
//!   [`PyError::Os`] の `EAGAIN` で表す(標準入出力の失敗だけが [`PyError`] になるので、ほかの `EAGAIN` と混ざらない)。
use crate::r4g_support::python_io::{
    DEFAULT_BUFFER_SIZE, PyError, Raw, RawError, Stream, StreamConfig,
};
use crate::r4g_support::python_startup::{PythonConfig, StandardState, StartupFailure};
use crate::r4g_support::text::{encode_backslashreplace, encode_surrogateescape};
use dev_workflow_platform::r4g::Errno;

const WOULD_BLOCK: PyError = PyError::Os(Errno::AGAIN);

fn blocked<T>(result: &Result<T, PyError>) -> bool {
    result.as_ref().is_err_and(|error| *error == WOULD_BLOCK)
}

/// `BufferedWriter`(書込みだけの状態)。
struct Buffered {
    raw: Box<dyn Raw>,
    buffer: Vec<u8>,
    pos: usize,
    write_pos: usize,
    /// `None` は、書込みのバッファが無い状態(`VALID_WRITE_BUFFER` が偽)。
    write_end: Option<usize>,
}

impl Buffered {
    /// `_bufferedwriter_flush_unlocked`。失敗しても、書けた分だけ `write_pos` を進めて残りを持つ。
    fn flush(&mut self) -> Result<(), PyError> {
        if let Some(end) = self.write_end {
            while self.write_pos < end {
                self.write_pos += raw_write(&mut *self.raw, &self.buffer[self.write_pos..end])?;
                // 部分書込みは信号で戻りうるので、次に止まる前に信号を処理する。
                self.raw.check_signals()?;
            }
        }
        self.write_pos = 0;
        self.write_end = None;
        Ok(())
    }

    /// `_io_BufferedWriter_write_impl`。
    fn write(&mut self, data: &[u8]) -> Result<(), PyError> {
        if self.write_end.is_none() {
            self.pos = 0;
        }
        let size = self.buffer.len();
        if data.len() <= size - self.pos {
            self.buffer[self.pos..self.pos + data.len()].copy_from_slice(data);
            if self.write_end.is_none() || self.write_pos > self.pos {
                self.write_pos = self.pos;
            }
            self.pos += data.len();
            self.write_end = Some(self.write_end.unwrap_or(0).max(self.pos));
            return Ok(());
        }
        // まず今のバッファを書く。
        let flushed = self.flush();
        if blocked(&flushed) {
            return self.keep_after_block(data);
        }
        flushed?;
        // 次にデータそのもの。バッファは空になっている。
        let mut rest = data;
        while rest.len() > size {
            let written = raw_write(&mut *self.raw, rest);
            if blocked(&written) {
                // 全部は溜められない。溜められるだけ溜めて、失敗にする。
                self.fill(&rest[..size]);
            }
            rest = &rest[written?..];
            self.raw.check_signals()?;
        }
        self.fill(rest);
        Ok(())
    }

    /// 溜め場所を `data` だけにする。
    fn fill(&mut self, data: &[u8]) {
        self.buffer[..data.len()].copy_from_slice(data);
        self.write_pos = 0;
        self.write_end = Some(data.len());
        self.pos = data.len();
    }

    /// 今のバッファが書けずに残ったとき。残りを前へ詰め、空いた所に `data` を溜める。入りきらなければ、入る分だけ溜めて失敗にする。
    fn keep_after_block(&mut self, data: &[u8]) -> Result<(), PyError> {
        let end = self.write_end.unwrap_or(self.write_pos);
        self.buffer.copy_within(self.write_pos..end, 0);
        let kept = end - self.write_pos;
        let count = data.len().min(self.buffer.len() - kept);
        self.buffer[kept..kept + count].copy_from_slice(&data[..count]);
        self.pos = self.pos - self.write_pos + count;
        self.write_pos = 0;
        self.write_end = Some(kept + count);
        if count == data.len() {
            Ok(())
        } else {
            Err(WOULD_BLOCK)
        }
    }
}

/// `_bufferedwriter_raw_write`。
fn raw_write(raw: &mut dyn Raw, data: &[u8]) -> Result<usize, PyError> {
    let count = raw.write(data)?;
    if count > data.len() {
        return Err(PyError::InvalidLength {
            returned: count,
            requested: data.len(),
        });
    }
    Ok(count)
}

/// `TextIOWrapper.buffer`。標準のバッファ付きか、`PYTHONUNBUFFERED` のときの `FileIO` そのもの。
enum Binary {
    Buffered(Buffered),
    Unbuffered(Box<dyn Raw>),
}

impl Binary {
    fn write(&mut self, data: &[u8]) -> Result<(), PyError> {
        match self {
            Self::Buffered(buffered) => buffered.write(data),
            Self::Unbuffered(raw) => match raw.write(data) {
                // `FileIO.write` は `None` を返し、`TextIOWrapper` はそれを見ない。
                Ok(_) => Ok(()),
                Err(RawError::Os(errno)) if errno == Errno::AGAIN => Ok(()),
                Err(error) => Err(error.into()),
            },
        }
    }

    fn flush(&mut self) -> Result<(), PyError> {
        match self {
            Self::Buffered(buffered) => buffered.flush(),
            Self::Unbuffered(_) => Ok(()),
        }
    }
}

/// `TextIOWrapper._CHUNK_SIZE`。
const CHUNK_SIZE: usize = 8192;

/// `_io.TextIOWrapper` の 1 本(`newline='\n'`・UTF-8)。
pub struct TextStream {
    stream: Stream,
    binary: Binary,
    pending: Vec<u8>,
    /// 保留があるか。空の文を書いた後も真で、溜めない形では 0 バイトの `write` になる。
    pending_any: bool,
    line_buffering: bool,
    write_through: bool,
}

impl TextStream {
    pub fn new(stream: Stream, raw: Box<dyn Raw>, config: StreamConfig) -> Self {
        let binary = if config.buffered {
            let size = usize::try_from(config.blksize)
                .ok()
                .filter(|size| *size > 1)
                .unwrap_or(DEFAULT_BUFFER_SIZE);
            Binary::Buffered(Buffered {
                raw,
                buffer: vec![0; size],
                pos: 0,
                write_pos: 0,
                write_end: None,
            })
        } else {
            Binary::Unbuffered(raw)
        };
        Self {
            stream,
            binary,
            pending: Vec::new(),
            pending_any: false,
            line_buffering: config.buffered && (config.terminal || stream == Stream::Stderr),
            write_through: !config.buffered,
        }
    }

    /// `repr(sys.stdout)` など。
    pub fn repr(&self) -> String {
        let name = match self.stream {
            Stream::Stdout => "<stdout>",
            Stream::Stderr => "<stderr>",
        };
        format!("<_io.TextIOWrapper name='{name}' mode='w' encoding='utf-8'>")
    }

    /// `_textiowrapper_writeflush`。保留をまとめて消してから `buffer.write` へ渡す。
    fn write_flush(&mut self) -> Result<(), PyError> {
        if !std::mem::take(&mut self.pending_any) {
            return Ok(());
        }
        let data = std::mem::take(&mut self.pending);
        self.binary.write(&data)
    }

    /// `TextIOWrapper.write(text)`。
    pub fn write(&mut self, text: &[u32]) -> Result<(), PyError> {
        let flush = self.line_buffering && (text.contains(&10) || text.contains(&13));
        let encoded = match self.stream {
            Stream::Stdout => encode_surrogateescape(text).map_err(PyError::Encode)?,
            Stream::Stderr => encode_backslashreplace(text),
        };
        if self.pending.len() + encoded.len() > CHUNK_SIZE {
            // 保留を chunk_size より大きく連結しない。
            self.write_flush()?;
        }
        self.pending.extend_from_slice(&encoded);
        self.pending_any = true;
        if self.pending.len() >= CHUNK_SIZE || flush || self.write_through {
            self.write_flush()?;
        }
        if flush {
            self.binary.flush()?;
        }
        Ok(())
    }

    /// `TextIOWrapper.flush()`。
    pub fn flush(&mut self) -> Result<(), PyError> {
        self.write_flush()?;
        self.binary.flush()
    }
}

/// 標準出力と標準エラー。
pub struct PythonStdio {
    pub stdout: TextStream,
    pub stderr: TextStream,
}

/// `init_sys_streams`: 標準入力がディレクトリなら止める。標準出力と標準エラーを作る(R4G の `python_startup::stdio` と同じ順)。
pub fn stdio(
    config: PythonConfig,
    states: [StandardState; 3],
    raws: [Box<dyn Raw>; 2],
) -> Result<PythonStdio, StartupFailure> {
    if states[0].directory {
        return Err(StartupFailure::StdinIsDirectory);
    }
    if let Some(index) = (1..3).find(|index| states[*index].directory) {
        return Err(StartupFailure::StreamIsDirectory(index as i32));
    }
    let [out, err] = raws;
    let make = |stream, raw, state: &StandardState| {
        let config = StreamConfig {
            buffered: config.buffered,
            terminal: state.terminal,
            blksize: state.blksize,
        };
        TextStream::new(stream, raw, config)
    };
    Ok(PythonStdio {
        stdout: make(Stream::Stdout, out, &states[1]),
        stderr: make(Stream::Stderr, err, &states[2]),
    })
}

#[cfg(test)]
mod tests;
