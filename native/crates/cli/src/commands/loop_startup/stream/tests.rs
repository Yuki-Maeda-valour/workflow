//! 書き方の単体テスト。満杯のパイプ(`EAGAIN`)の期待は、本家 3.10.11 の実測の形。
use super::*;
use crate::loop_startup::error::Exc;
use crate::loop_startup::runtime::{End, finish};
use crate::loop_startup::test_support::{Capture, Fault, Streams, stdio};
use crate::r4g_support::text::from_str;

fn again() -> i32 {
    Errno::AGAIN.raw_os_error()
}

/// 満杯のパイプの代わり。`room` ページ分(1 ページ 4096 バイト)だけ書けて、後は `EAGAIN`。
#[derive(Clone)]
struct Pipe {
    written: std::rc::Rc<std::cell::RefCell<Vec<u8>>>,
    room: usize,
}

impl Raw for Pipe {
    fn write(&mut self, bytes: &[u8]) -> Result<usize, RawError> {
        let mut written = self.written.borrow_mut();
        let count = bytes.len().min(self.room * 4096 - written.len());
        if count == 0 && !bytes.is_empty() {
            return Err(RawError::Os(Errno::AGAIN));
        }
        written.extend_from_slice(&bytes[..count]);
        Ok(count)
    }
}

fn stream(raw: Box<dyn Raw>, buffered: bool) -> TextStream {
    let config = StreamConfig {
        buffered,
        terminal: false,
        blksize: 4096,
    };
    TextStream::new(Stream::Stdout, raw, config)
}

/// `print` と同じ 2 回の `write`(T バイト。改行を含む)。戻りは(`print` が失敗したか, 最後の flush が失敗したか, 書けたバイト数)。
fn print(length: usize, room: usize, buffered: bool) -> (bool, bool, usize) {
    let pipe = Pipe {
        written: Default::default(),
        room,
    };
    let mut out = stream(Box::new(pipe.clone()), buffered);
    let failed = out
        .write(&vec![97; length - 1])
        .and_then(|()| out.write(&[10]))
        .is_err();
    let _ = out.flush();
    let blocked = blocked(&out.flush());
    let count = pipe.written.borrow().len();
    (failed, blocked, count)
}

#[test]
fn a_full_pipe_keeps_what_fits_in_the_buffer_and_fails_otherwise() {
    for (length, room, want) in [
        (818, 0, (false, true, 0)),
        (818, 1, (false, false, 818)),
        (5915, 0, (false, true, 0)),
        (5915, 1, (false, true, 4096)),
        (5915, 2, (false, false, 5915)),
        // 本文が 8192 バイト以上だと `print` の中で書く。入った後の残りが 4096 バイト以下なら溜まり、超えれば失敗する。
        (8193, 0, (true, true, 0)),
        (8193, 1, (false, true, 4096)),
        (8193, 2, (false, true, 8192)),
        (12289, 1, (true, true, 4096)),
        (12289, 2, (false, true, 8192)),
        (12290, 2, (true, true, 8192)),
    ] {
        assert_eq!(print(length, room, true), want, "{length} {room}");
        let (failed, blocked, count) = print(length, room, false);
        assert_eq!(
            (failed, blocked, count),
            (false, false, length.min(room * 4096)),
            "{length} {room} 溜めない形"
        );
    }
}

#[test]
fn a_blocked_success_ends_with_two_lines_and_code_120_or_silently_when_unbuffered() {
    let every: Vec<_> = (1..=9).map(|at| (at, Fault::Fail(again()))).collect();
    for (buffered, code, shown) in [
        (
            true,
            120,
            format!(
                "Exception ignored in: <_io.TextIOWrapper name='<stdout>' mode='w' encoding='utf-8'>\nBlockingIOError: [Errno {}] write could not complete without blocking\n",
                again()
            ),
        ),
        (false, 0, String::new()),
    ] {
        let (out, err) = (Capture::scripted(&every), Capture::default());
        let streams = Streams {
            buffered,
            ..Streams::default()
        };
        let mut io = stdio(streams, &out, &err);
        io.stdout.write(&from_str("{}\n")).unwrap();
        assert_eq!(finish(Ok(0), &mut io), End::Exit(code));
        assert_eq!((out.text(), err.text()), (String::new(), shown));
    }
}

/// 残りがある所へ書き足すとき: 前へ詰めて、入るだけ溜める。
#[test]
fn the_leftover_is_shifted_and_extended_while_the_pipe_is_full() {
    let pipe = Pipe {
        written: Default::default(),
        room: 1,
    };
    let mut buffered = Buffered {
        raw: Box::new(pipe.clone()),
        buffer: vec![0; 5000],
        pos: 0,
        write_pos: 0,
        write_end: None,
    };
    buffered.write(&[b'a'; 4000]).unwrap();
    buffered.write(&[b'b'; 1000]).unwrap();
    // 4096 バイトだけ書けて、904 バイト残る。
    assert_eq!(buffered.flush(), Err(WOULD_BLOCK));
    assert_eq!(buffered.write_pos, 4096);
    buffered.write(&[b'c'; 10]).unwrap();
    assert_eq!((buffered.write_pos, buffered.write_end), (0, Some(914)));
    assert_eq!(buffered.write(&[b'd'; 5000]), Err(WOULD_BLOCK));
    assert_eq!((buffered.write_pos, buffered.write_end), (0, Some(5000)));
    assert_eq!(&buffered.buffer[..904], &[b'b'; 904]);
    assert_eq!(&buffered.buffer[904..914], &[b'c'; 10]);
    assert_eq!(&buffered.buffer[914..], &[b'd'; 4086][..]);
}

/// 満杯でないときは、共有の `python_io::TextStream` と、書き出しの区切り・失敗・残りが同じ。
#[test]
fn without_a_full_pipe_the_writes_are_the_same_as_the_shared_stream() {
    use crate::r4g_support::python_io as shared;
    let sizes = [0usize, 1, 100, 4095, 4096, 4097, 8191, 8192, 8193, 13000];
    for kind in [Stream::Stdout, Stream::Stderr] {
        for buffered in [true, false] {
            for (first, second) in sizes.iter().flat_map(|a| sizes.map(|b| (*a, b))) {
                for fail in 0..4 {
                    let config = StreamConfig {
                        buffered,
                        terminal: false,
                        blksize: 4096,
                    };
                    let raws = [(); 2].map(|()| Capture::scripted(&[(fail, Fault::Fail(28))]));
                    let mut mine = TextStream::new(kind, Box::new(raws[0].clone()), config);
                    let mut theirs =
                        shared::TextStream::new(kind, Box::new(raws[1].clone()), config);
                    let mut results = [Vec::new(), Vec::new()];
                    for size in [first, second] {
                        let mut text = vec![97u32; size];
                        text.push(10);
                        results[0].push(mine.write(&text));
                        results[1].push(theirs.write(&text).map(|_| ()));
                    }
                    for _ in 0..2 {
                        results[0].push(mine.flush());
                        results[1].push(theirs.flush());
                    }
                    let case = format!("{kind:?} {buffered} {first} {second} {fail}");
                    assert_eq!(results[0], results[1], "{case}");
                    assert_eq!(*raws[0].log.borrow(), *raws[1].log.borrow(), "{case}");
                    assert_eq!(*raws[0].bytes.borrow(), *raws[1].bytes.borrow(), "{case}");
                    assert_eq!(mine.repr(), theirs.repr());
                }
            }
        }
    }
}

#[test]
fn the_message_is_the_one_of_the_buffered_writer() {
    let exc = Exc::from_io(&WOULD_BLOCK);
    assert_eq!(exc.name, "BlockingIOError");
    let want = format!(
        "[Errno {}] write could not complete without blocking",
        again()
    );
    assert_eq!(exc.message, from_str(&want));
}
