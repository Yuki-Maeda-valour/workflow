"""原子的復元の公開結果と、実ファイル・fd・子プロセスの回収を検査する。"""
import hashlib
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

from support_cli import run_python
from support_load import load_script

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / 'plugins/dev-workflow/skills/do-task/scripts/restore-taskmd.py'
restore = load_script(HELPER, 'restore_taskmd_test_target')
CP = os.path.realpath(shutil.which('cp'))


def digest(path):
    value = hashlib.sha256()
    with open(path, 'rb') as stream:
        for block in iter(lambda: stream.read(65536), b''):
            value.update(block)
    return value.hexdigest()


def unquote_path(raw):
    """既存 C 風引用を独立に復号する。UTF-8 復号は行わない。"""
    if not raw.startswith(b'"'):
        return raw
    if not raw.endswith(b'"'):
        raise ValueError('unterminated quote')
    raw = raw[1:-1]
    output = bytearray()
    escapes = {ord('a'): 7, ord('b'): 8, ord('t'): 9, ord('n'): 10,
               ord('v'): 11, ord('f'): 12, ord('r'): 13, ord('"'): 34, ord('\\'): 92}
    i = 0
    while i < len(raw):
        if raw[i] != 92:
            output.append(raw[i]); i += 1; continue
        i += 1
        if raw[i] in escapes:
            output.append(escapes[raw[i]]); i += 1
        else:
            output.append(int(raw[i:i + 3], 8)); i += 3
    return bytes(output)


class RestoreTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name)
        self.source = self.root / 'taskmd-body'
        self.destination = self.root / 'current'
        self.source.write_bytes(b'baseline\x00\xff\n')
        self.source.chmod(0o640)
        self.destination.write_bytes(b'current\x00contents\n')
        self.destination.chmod(0o600)
        self.before = self.destination.read_bytes(), stat.S_IMODE(self.destination.stat().st_mode)
        for number in restore.SIGNALS:
            old = signal.getsignal(number)
            self.addCleanup(signal.signal, number, old)

    def argv(self, **overrides):
        values = dict(source=os.fspath(self.source), destination=os.fspath(self.destination),
                      expected_mode=format(stat.S_IMODE(self.source.stat().st_mode), 'o'),
                      expected_sha256=digest(self.source), cp=CP)
        values.update(overrides)
        result = ['restore']
        for key, value in values.items():
            result.extend(['--' + key.replace('_', '-'), value])
        return result

    def operation(self, **overrides):
        return restore.Restore(restore.parse_arguments(self.argv(**overrides)))

    def cli(self, argv=None):
        return run_python(str(HELPER), *(argv or self.argv()), flags=('-B',), text=False, timeout=30, stdin=None)

    def fields(self, rc, output):
        self.assertLessEqual(len(output), 4 * 1024 * 1024)
        self.assertTrue(output.endswith(b'\n'), output)
        lines = output.splitlines()
        self.assertTrue(all(b'=' in line for line in lines), output)
        pairs = [line.split(b'=', 1) for line in lines]
        keys = [pair[0] for pair in pairs]
        self.assertEqual(keys[:3], [b'RESTORED', b'TOUCHED', b'TEMP'])
        values = dict(pairs)
        self.assertEqual(len(values), len(pairs), output)
        self.assertIn(values[b'TOUCHED'], (b'none', b'copied', b'replaced', b'unknown'))
        self.assertIn(values[b'TEMP'], (b'none', b'removed', b'retained', b'unknown'))
        expected_keys = [b'RESTORED', b'TOUCHED', b'TEMP']
        if rc == 0:
            self.assertEqual(values[b'RESTORED'], b'yes')
            self.assertIn(values[b'TOUCHED'], (b'copied', b'replaced'))
            self.assertEqual(values[b'TEMP'], b'removed')
        else:
            self.assertIn(rc, (20, 33))
            self.assertEqual(values[b'RESTORED'], b'no')
            expected_keys.append(b'REASON')
            self.assertIn(values[b'REASON'], tuple(x.encode() for x in (
                'internal-argument', 'runtime-unavailable', 'fd-copy-unavailable', 'taskmd-body',
                'digest', 'dest-symlink', 'dest-dir', 'dest-special', 'prepare-failed', 'copy-failed',
                'replace-failed', 'verify-failed', 'cleanup-failed', 'budget-exceeded',
                'child-unreaped', 'interrupted')))
            if rc == 20:
                self.assertEqual(values[b'REASON'], b'interrupted')
        if values[b'TEMP'] == b'retained':
            expected_keys.append(b'TEMP_PATH')
            path = unquote_path(values[b'TEMP_PATH'])
            self.assertTrue(os.path.isdir(path), path)
            self.assertTrue(os.path.basename(path).startswith(b'.restore-taskmd-'), path)
        self.assertEqual(keys, expected_keys, output)
        return values

    def unchanged(self):
        self.assertEqual((self.destination.read_bytes(), stat.S_IMODE(self.destination.stat().st_mode)), self.before)

    def restored(self):
        self.assertEqual(self.destination.read_bytes(), self.source.read_bytes())
        self.assertEqual(stat.S_IMODE(self.destination.stat().st_mode), stat.S_IMODE(self.source.stat().st_mode))

    def test_normal_existing_and_absent_binary_empty_modes_and_names(self):
        for mode in (0o640, 0o444, 0o750):
            for content in (b'', b'plain\n', b'\x00\xff\x01body'):
                for exists in (False, True):
                    with self.subTest(mode=mode, content=content, exists=exists):
                        self.source.chmod(0o600); self.source.write_bytes(content); self.source.chmod(mode)
                        self.destination = self.root / '空白 日本語\nlast\xff'
                        if self.destination.exists(): self.destination.unlink()
                        if exists: self.destination.write_bytes(b'old')
                        result = self.cli()
                        fields = self.fields(result.returncode, result.stdout)
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(fields[b'TOUCHED'], b'replaced' if exists else b'copied')
                        self.assertEqual(result.stderr, b'')
                        self.restored()
                        self.assertFalse(list(self.root.glob('.restore-taskmd-*')))

    def test_strict_arguments_reject_before_file_access(self):
        valid = self.argv()
        malformed = [[], ['restore'], valid + ['--extra', 'x'], valid + ['--'],
                     valid[:-1], valid[:1] + ['--source', 'x'] + valid[3:],
                     valid[:1] + ['--destination', str(self.source)] + valid[3:]]
        for key, value in (('source', '/'), ('source', '/tmp//file'), ('source', '/tmp/../file'),
                           ('source', '/tmp/./file'), ('destination', '/tmp/file/'),
                           ('expected_mode', '10000'), ('expected_mode', '888'),
                           ('expected_sha256', 'A' * 64), ('expected_sha256', '0' * 63), ('cp', 'cp')):
            malformed.append(self.argv(**{key: value}))
        for argv in malformed:
            with self.subTest(argv=argv):
                result = self.cli(argv) if argv else subprocess.run([sys.executable, str(HELPER)], capture_output=True)
                fields = self.fields(result.returncode, result.stdout)
                self.assertEqual(result.returncode, 33)
                self.assertEqual(fields[b'REASON'], b'internal-argument')
                self.assertEqual(fields[b'TEMP'], b'none')
                self.unchanged()

    def test_source_type_mode_and_hash_fail_closed(self):
        for variant in ('mode', 'hash', 'symlink', 'fifo', 'directory'):
            with self.subTest(variant=variant):
                op = self.operation()
                original = self.source.read_bytes()
                if variant == 'mode': self.source.chmod(0o600)
                elif variant == 'hash': self.source.write_bytes(b'changed')
                else:
                    self.source.unlink()
                    if variant == 'symlink': self.source.symlink_to(self.destination)
                    elif variant == 'fifo': os.mkfifo(self.source)
                    else: self.source.mkdir()
                started = time.monotonic(); rc, output = op.run()
                fields = self.fields(rc, output)
                self.assertEqual(rc, 33); self.assertEqual(fields[b'REASON'], b'taskmd-body')
                self.assertLess(time.monotonic() - started, 20)
                self.unchanged()
                if self.source.is_dir(): self.source.rmdir()
                else: self.source.unlink()
                self.source.write_bytes(original); self.source.chmod(0o640)

    def test_destination_types_and_parent_symlink(self):
        for variant, reason in (('symlink', b'dest-symlink'), ('directory', b'dest-dir'), ('fifo', b'dest-special')):
            with self.subTest(variant=variant):
                self.destination.unlink()
                if variant == 'symlink': self.destination.symlink_to(self.source)
                elif variant == 'directory': self.destination.mkdir()
                else: os.mkfifo(self.destination)
                before = self.source.read_bytes()
                rc, output = self.operation().run(); fields = self.fields(rc, output)
                self.assertEqual(rc, 33); self.assertEqual(fields[b'REASON'], reason)
                self.assertEqual(fields[b'TOUCHED'], b'none'); self.assertEqual(self.source.read_bytes(), before)
                if self.destination.is_dir(): self.destination.rmdir()
                else: self.destination.unlink()
                self.destination.write_bytes(self.before[0]); self.destination.chmod(self.before[1])
        link = self.root / 'alias'; link.symlink_to(self.root, target_is_directory=True)
        rc, output = self.operation(destination=str(link / 'current')).run()
        self.assertEqual(self.fields(rc, output)[b'REASON'], b'dest-symlink'); self.unchanged()

    def test_metadata_matches_gnu_archive_copy(self):
        ns = 1600000000123456789
        os.utime(self.source, ns=(ns, ns))
        xattr = False
        if hasattr(os, 'setxattr'):
            try: os.setxattr(self.source, b'user.restore-test', b'attribute'); xattr = True
            except OSError: pass
        control = self.root / 'gnu-control'
        subprocess.run([CP, '-a', '--', str(self.source), str(control)], check=True)
        rc, output = self.operation().run(); self.fields(rc, output); self.assertEqual(rc, 0)
        left, right = self.destination.stat(), control.stat()
        for key in ('st_mode', 'st_uid', 'st_gid', 'st_mtime_ns'):
            self.assertEqual(getattr(left, key), getattr(right, key), key)
        if xattr: self.assertEqual(os.getxattr(self.destination, b'user.restore-test'), os.getxattr(control, b'user.restore-test'))
        self.restored()

    def test_available_posix_acl_matches_gnu_archive_copy(self):
        setter, getter = shutil.which('setfacl'), shutil.which('getfacl')
        if not setter or not getter:
            self.skipTest('POSIX ACL の設定・読取りツールがないため未確認')
        configured = subprocess.run([setter, '-m', 'u:65534:r--', str(self.source)], capture_output=True)
        if configured.returncode:
            self.skipTest('scratch filesystem が POSIX ACL の設定を受け付けないため未確認')
        control = self.root / 'acl-control'
        subprocess.run([CP, '-a', '--', str(self.source), str(control)], check=True)
        rc, output = self.operation().run(); self.fields(rc, output); self.assertEqual(rc, 0)
        expected = subprocess.run([getter, '-c', '-p', '-n', str(control)], check=True, capture_output=True).stdout
        actual = subprocess.run([getter, '-c', '-p', '-n', str(self.destination)], check=True, capture_output=True).stdout
        self.assertIn(b'user:65534:r--', actual)
        self.assertEqual(actual, expected); self.restored()

    def test_prepare_failure_keeps_original(self):
        op = self.operation()
        with mock.patch.object(op, 'prepare_directory', side_effect=restore.Failure('prepare-failed')):
            rc, output = op.run()
        self.assertEqual(self.fields(rc, output)[b'REASON'], b'prepare-failed'); self.unchanged()

    def test_copy_failure_preserves_existing_and_absent(self):
        for exists in (True, False):
            with self.subTest(exists=exists):
                if not exists: self.destination.unlink()
                op = self.operation(); real = op.copy_file
                def copy(source, destination, size, root):
                    if source == op.source_fd: raise restore.Failure('copy-failed')
                    return real(source, destination, size, root)
                with mock.patch.object(op, 'copy_file', side_effect=copy): rc, output = op.run()
                fields = self.fields(rc, output)
                self.assertEqual(rc, 33); self.assertEqual(fields[b'TOUCHED'], b'none')
                self.assertEqual(fields[b'TEMP'], b'removed'); self.assertEqual(fields[b'REASON'], b'copy-failed')
                if exists: self.unchanged()
                else: self.assertFalse(self.destination.exists())

    def test_replace_failure_preserves_original(self):
        op = self.operation(); actual = os.replace
        def replace(source, destination, **kwargs):
            if source == 'prepared': raise PermissionError('fixture')
            return actual(source, destination, **kwargs)
        with mock.patch.object(restore.os, 'replace', side_effect=replace): rc, output = op.run()
        fields = self.fields(rc, output); self.assertEqual(fields[b'REASON'], b'replace-failed')
        self.assertEqual(fields[b'TOUCHED'], b'none'); self.unchanged()

    def test_post_publish_verification_failure_is_not_rolled_back(self):
        op = self.operation()
        with mock.patch.object(op, 'verify_published', side_effect=restore.Failure('verify-failed')):
            rc, output = op.run()
        fields = self.fields(rc, output); self.assertEqual(rc, 33)
        self.assertEqual(fields[b'TOUCHED'], b'replaced'); self.restored()

    def test_signals_at_every_boundary_report_actual_change_once(self):
        before = ('start', 'before-prepare', 'probe', 'before-copy', 'copy', 'before-publish', 'publish-ready', 'replace')
        after = ('after-publish', 'after-verify', 'before-cleanup', 'before-response')
        # copy の印は、子プロセスの cp が動いている間だけ通る。子プロセスが最初の poll() より先に終わると、1 度も通らない(#362)。
        # copy の段階だけ偽の cp を使う。偽の cp は copy-gate ができるまで本物の cp に替わらない。
        # テストは合図を立てた後に copy-gate を作る。copy-gate はふつう、子プロセスを起動した後に最初に copy の印を通るときに作られる。
        # 60 秒は、copy-gate が作られないときに偽の cp を終わらせる上限。
        gate = self.root / 'copy-gate'
        held_cp = self.cp_stub("if sys.argv[1:] != ['--version']:\n"
                               " end=time.monotonic()+60\n"
                               " while not os.path.exists(" + repr(str(gate)) + "):\n"
                               "  if time.monotonic()>=end: sys.exit(70)\n"
                               "  time.sleep(.01)\n"
                               "os.execv(" + repr(CP) + ", [" + repr(CP) + "]+sys.argv[1:])\n")
        for stage in before + after:
            for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
                with self.subTest(stage=stage, number=number):
                    self.destination.write_bytes(self.before[0]); self.destination.chmod(self.before[1])
                    if gate.exists(): gate.unlink()
                    op = self.operation(cp=held_cp if stage == 'copy' else CP); actual = op.checkpoint; reached = []
                    def checkpoint(current):
                        if current == stage and not reached:
                            reached.append(current); op.on_signal(number, None)
                            if stage == 'copy': gate.touch()
                        actual(current)
                    with mock.patch.object(op, 'checkpoint', side_effect=checkpoint): rc, output = op.run()
                    self.assertTrue(reached); fields = self.fields(rc, output); self.assertEqual(rc, 20)
                    self.assertEqual(fields[b'TOUCHED'], b'replaced' if stage in after else b'none')
                    if stage in after: self.restored()
                    else: self.unchanged()

    def test_signal_during_real_replace_keeps_replaced_state(self):
        op = self.operation(); actual = os.replace
        def replace(source, destination, **kwargs):
            result = actual(source, destination, **kwargs)
            if source == 'prepared': os.kill(os.getpid(), signal.SIGTERM)
            return result
        with mock.patch.object(restore.os, 'replace', side_effect=replace): rc, output = op.run()
        fields = self.fields(rc, output); self.assertEqual(rc, 20)
        self.assertEqual(fields[b'TOUCHED'], b'replaced'); self.restored()

    def test_deadline_before_and_after_publication(self):
        for stage, touched in (('hash-before', b'none'), ('before-publish', b'none'), ('after-publish', b'replaced')):
            with self.subTest(stage=stage):
                self.destination.write_bytes(self.before[0]); self.destination.chmod(self.before[1])
                op = self.operation(); actual = op.checkpoint
                def checkpoint(current):
                    if current == stage: op.deadline = 0
                    actual(current)
                with mock.patch.object(op, 'checkpoint', side_effect=checkpoint): rc, output = op.run()
                fields = self.fields(rc, output); self.assertEqual(fields[b'REASON'], b'budget-exceeded')
                self.assertEqual(fields[b'TOUCHED'], touched)
                if touched == b'none': self.unchanged()
                else: self.restored()

    def test_source_short_read_growth_and_same_size_mutation(self):
        for variant in ('short', 'grow', 'same'):
            with self.subTest(variant=variant):
                original = b'A' * 131073
                self.source.write_bytes(original)
                op = self.operation(); actual = op.checkpoint; modified = []
                def checkpoint(stage):
                    if stage == 'hash-before' and not modified:
                        modified.append(True)
                        self.source.write_bytes(b'X' if variant == 'short' else original + b'Y' if variant == 'grow' else b'B' * len(original))
                    actual(stage)
                with mock.patch.object(op, 'checkpoint', side_effect=checkpoint): rc, output = op.run()
                self.assertEqual(self.fields(rc, output)[b'REASON'], b'taskmd-body'); self.unchanged()

    def test_hash_reads_are_chunked_and_three_passes_bounded(self):
        self.source.write_bytes(b'A' * 140000)
        op = self.operation(); original_read = os.read; reads = []
        def read(fd, size):
            if fd in (op.source_fd, op.prepared_fd): reads.append(size)
            return original_read(fd, size)
        with mock.patch.object(restore.os, 'read', side_effect=read): rc, output = op.run()
        self.fields(rc, output); self.assertEqual(rc, 0)
        self.assertTrue(reads); self.assertLessEqual(max(reads), 65536)
        self.assertEqual(sum(reads), 3 * (140000 + 1)); self.restored()

    def test_missing_static_api_is_no_temp_and_no_change(self):
        op = self.operation()
        with mock.patch.object(restore, 'resource', None): rc, output = op.run()
        fields = self.fields(rc, output); self.assertEqual(fields[b'REASON'], b'runtime-unavailable')
        self.assertEqual(fields[b'TEMP'], b'none'); self.unchanged()

    def test_missing_fd_aliases_fails_without_publication(self):
        with mock.patch.object(restore, 'FD_ROOTS', ('/missing-fd-alias',)):
            rc, output = self.operation().run()
        fields = self.fields(rc, output); self.assertEqual(fields[b'REASON'], b'fd-copy-unavailable')
        self.assertEqual(fields[b'TEMP'], b'removed'); self.unchanged()

    def run_with_probe_patch(self, op, target, attribute, side_effect):
        # check_features は os の関数そのものを比べるので、差し替えは起動時の試しの間だけ効かせる。
        actual = op.probe
        def probe():
            with mock.patch.object(target, attribute, side_effect=side_effect):
                return actual()
        with mock.patch.object(op, 'probe', side_effect=probe):
            return op.run()

    def assert_stopped_before_publication(self, rc, output, reason):
        fields = self.fields(rc, output); self.assertEqual(rc, 33)
        self.assertEqual(fields[b'REASON'], reason); self.assertEqual(fields[b'TOUCHED'], b'none')
        self.assertEqual(fields[b'TEMP'], b'removed'); self.unchanged()
        self.assertFalse(list(self.root.glob('.restore-taskmd-*')))

    def test_fd_alias_device_mismatch_is_fd_copy_unavailable(self):
        # macOS の /dev/fd の形(#285): stat は成功し、device 番号だけが開いたファイルと食い違う。
        actual = os.stat
        def shifted(path, *args, **kwargs):
            info = actual(path, *args, **kwargs)
            if isinstance(path, str) and path.startswith(('/proc/self/fd/', '/dev/fd/')):
                return types.SimpleNamespace(st_dev=info.st_dev + 1, st_ino=info.st_ino, st_mode=info.st_mode)
            return info
        rc, output = self.run_with_probe_patch(self.operation(), restore.os, 'stat', shifted)
        self.assert_stopped_before_publication(rc, output, b'fd-copy-unavailable')

    def test_cp_launch_failure_in_probe_is_runtime_unavailable(self):
        # cp を起動できないときは、次の別名へ進まず runtime-unavailable で止める(#285)。
        actual = subprocess.Popen
        def popen(argv, *args, **kwargs):
            if argv[1:] == ['--version']: return actual(argv, *args, **kwargs)
            raise OSError('fixture')
        with mock.patch.object(restore.subprocess, 'Popen', side_effect=popen):
            rc, output = self.operation().run()
        self.assert_stopped_before_publication(rc, output, b'runtime-unavailable')

    def test_probe_setup_failure_is_runtime_unavailable(self):
        # 起動時の試しの準備の失敗は fd-copy-unavailable にしない(#285)。
        actual = os.mkdir
        def mkdir(name, *args, **kwargs):
            if name == 'probe-directory': raise PermissionError('fixture')
            return actual(name, *args, **kwargs)
        rc, output = self.run_with_probe_patch(self.operation(), restore.os, 'mkdir', mkdir)
        self.assert_stopped_before_publication(rc, output, b'runtime-unavailable')

    def test_probe_rename_failure_is_runtime_unavailable(self):
        # 確かめが通った後の改名の失敗は、次の別名へ進まず runtime-unavailable で止める(#285)。
        actual = os.replace
        def replace(source, destination, **kwargs):
            if (source, destination) == ('probe-destination', 'probe-renamed'): raise PermissionError('fixture')
            return actual(source, destination, **kwargs)
        rc, output = self.run_with_probe_patch(self.operation(), restore.os, 'replace', replace)
        self.assert_stopped_before_publication(rc, output, b'runtime-unavailable')

    def test_probe_cleanup_unverified_entry_is_cleanup_failed(self):
        # 試しの片付けで、消すものが自分の作ったものと同じか確かめられないときは、
        # cleanup-failed のまま出し、次の別名へ進まない(#285)。削除そのものの失敗は対象外。
        op = self.operation(); actual = op.stat_at
        def stat_at(fd, name):
            return None if name == 'probe-renamed' else actual(fd, name)
        rc, output = self.run_with_probe_patch(op, op, 'stat_at', stat_at)
        self.assert_stopped_before_publication(rc, output, b'cleanup-failed')

    def test_second_fd_alias_candidate_can_succeed(self):
        with mock.patch.object(restore, 'FD_ROOTS', ('/missing-fd-alias', '/proc/self/fd')):
            rc, output = self.operation().run()
        self.fields(rc, output); self.assertEqual(rc, 0); self.restored()

    def test_cleanup_failure_reports_non_utf8_exact_retained_path(self):
        raw_parent = os.fsencode(self.root) + b'/nonutf-\xff\n"\\'
        os.mkdir(raw_parent)
        self.destination = Path(os.fsdecode(raw_parent + b'/file-\xfe'))
        self.destination.write_bytes(self.before[0])
        op = self.operation(); real = op.remove_entry
        def remove(name):
            if name == 'prepared': raise restore.Failure('cleanup-failed')
            return real(name)
        with mock.patch.object(op, 'publish', side_effect=restore.Failure('replace-failed')), mock.patch.object(op, 'remove_entry', side_effect=remove):
            rc, output = op.run()
        fields = self.fields(rc, output)
        self.assertEqual(fields[b'TEMP'], b'retained'); self.assertEqual(fields[b'TOUCHED'], b'none')
        self.assertEqual(unquote_path(fields[b'TEMP_PATH']), os.fsencode(op.temp_path))
        self.assertEqual(os.path.dirname(unquote_path(fields[b'TEMP_PATH'])), raw_parent)
        self.assertEqual(len(output.splitlines()), 5)
        self.assertEqual(self.destination.read_bytes(), self.before[0])
        self.assertEqual(stat.S_IMODE(os.stat(op.temp_path).st_mode), 0o700)

    def test_cleanup_after_publish_failure_is_not_success(self):
        op = self.operation()
        with mock.patch.object(op, 'cleanup', side_effect=restore.Failure('cleanup-failed')): rc, output = op.run()
        fields = self.fields(rc, output); self.assertEqual(rc, 33)
        self.assertEqual(fields[b'REASON'], b'cleanup-failed'); self.assertEqual(fields[b'TOUCHED'], b'replaced')
        self.assertEqual(fields[b'TEMP'], b'retained'); self.restored()

    def test_prepared_name_swap_is_detected_without_deleting_replacement(self):
        op = self.operation(); actual = op.checkpoint
        def checkpoint(stage):
            if stage == 'before-publish':
                prepared = Path(op.temp_path) / 'prepared'
                prepared.rename(prepared.with_name('saved'))
                prepared.write_bytes(b'foreign-sentinel')
            actual(stage)
        with mock.patch.object(op, 'checkpoint', side_effect=checkpoint): rc, output = op.run()
        fields = self.fields(rc, output); self.assertEqual(rc, 33)
        self.assertEqual(fields[b'TOUCHED'], b'none'); self.unchanged()
        self.assertEqual((Path(op.temp_path) / 'prepared').read_bytes(), b'foreign-sentinel')

    def test_target_created_after_absence_check_is_not_overwritten(self):
        self.destination.unlink(); op = self.operation(); actual = op.checkpoint
        def checkpoint(stage):
            if stage == 'before-publish': self.destination.write_bytes(b'new-sentinel')
            actual(stage)
        with mock.patch.object(op, 'checkpoint', side_effect=checkpoint): rc, output = op.run()
        self.assertEqual(self.fields(rc, output)[b'TOUCHED'], b'none')
        self.assertEqual(self.destination.read_bytes(), b'new-sentinel')

    def test_parent_swap_does_not_write_to_symlink_target(self):
        parent = self.root / 'parent'; parent.mkdir()
        self.destination = parent / 'file'; self.destination.write_bytes(b'old')
        other = self.root / 'other'; other.mkdir(); (other / 'file').write_bytes(b'sentinel')
        op = self.operation(); actual = op.checkpoint
        def checkpoint(stage):
            if stage == 'before-publish':
                parent.rename(self.root / 'held-parent'); parent.symlink_to(other, target_is_directory=True)
            actual(stage)
        with mock.patch.object(op, 'checkpoint', side_effect=checkpoint): rc, output = op.run()
        fields = self.fields(rc, output); self.assertEqual(rc, 33)
        self.assertEqual(fields[b'TOUCHED'], b'none')
        self.assertEqual((other / 'file').read_bytes(), b'sentinel')
        self.assertEqual((self.root / 'held-parent/file').read_bytes(), b'old')

    def test_larger_than_200_mib_is_allowed(self):
        size = 200 * 1024 * 1024 + 65537
        with self.source.open('wb') as stream:
            stream.truncate(size)
            stream.seek(size - 1); stream.write(b'X')
        started = time.monotonic()
        op = self.operation(); rc, output = op.run()
        self.fields(rc, output); self.assertEqual(rc, 0)
        self.assertEqual(self.destination.stat().st_size, size)
        self.assertEqual(digest(self.destination), digest(self.source))
        self.assertEqual(stat.S_IMODE(self.destination.stat().st_mode), 0o640)
        print('restore >200MiB: bytes=%d seconds=%.3f' % (size, time.monotonic() - started))

    def cp_stub(self, body):
        stub = self.root / 'cp-stub'
        stub.write_text('#!' + sys.executable + '\nimport os,sys,time,signal,resource\n' + body)
        stub.chmod(0o755)
        return str(stub)

    def test_cp_version_output_limit_and_invalid_banner(self):
        for body in ("print('x' * 8193)\n", "print('cp (different-tool) 1')\n"):
            with self.subTest(body=body):
                cp = self.cp_stub(body)
                rc, output = self.operation(cp=cp).run()
                fields = self.fields(rc, output); self.assertEqual(rc, 33)
                self.assertEqual(fields[b'REASON'], b'runtime-unavailable')
                self.assertEqual(fields[b'TEMP'], b'none'); self.unchanged()

    def test_cp_version_timeout_stops_and_reaps_direct_child(self):
        cp = self.cp_stub("print('cp (GNU coreutils) fixture', flush=True)\n"
                          "signal.signal(signal.SIGTERM, signal.SIG_IGN)\ntime.sleep(30)\n")
        op = self.operation(cp=cp); started = time.monotonic()
        with mock.patch.object(restore, 'STOP_SECONDS', .05): rc, output = op.run()
        fields = self.fields(rc, output)
        self.assertEqual(fields[b'REASON'], b'runtime-unavailable')
        self.assertLess(time.monotonic() - started, 10)
        self.assertIsNone(op.child); self.unchanged()

    def test_copy_child_limit_and_only_two_fds(self):
        cp = self.cp_stub("if sys.argv[1:] == ['--version']:\n print('cp (GNU coreutils) fixture');sys.exit(0)\n"
                          "source,destination=map(lambda x:int(x.rsplit('/',1)[1]),sys.argv[-2:])\n"
                          "held=set()\nfor name in os.listdir('/proc/self/fd'):\n"
                          " try:\n  fd=int(name);os.fstat(fd)\n  if fd>2: held.add(fd)\n"
                          " except OSError: pass\n"
                          "if held != {source,destination}: sys.exit(61)\n"
                          "if resource.getrlimit(resource.RLIMIT_FSIZE) != (os.fstat(source).st_size,)*2: sys.exit(62)\n"
                          "os.execv(" + repr(CP) + ", [" + repr(CP) + "]+sys.argv[1:])\n")
        rc, output = self.operation(cp=cp).run()
        self.fields(rc, output); self.assertEqual(rc, 0); self.restored()

    def test_cp_receives_reflink_never_under_file_size_limit(self):
        # GNU cp 9 系の形(#285): 複製の共有を禁じないと、書き込みの上限の位置で SIGXFSZ を受けて止まる。
        # Python は起動時に SIGXFSZ を無視にするので、既定に戻してから自分へ送る。core は書かせない。
        cp = self.cp_stub("if sys.argv[1:] == ['--version']:\n print('cp (GNU coreutils) fixture');sys.exit(0)\n"
                          "if '--reflink=never' not in sys.argv[1:]:\n"
                          " resource.setrlimit(resource.RLIMIT_CORE,(0,0))\n"
                          " signal.signal(signal.SIGXFSZ,signal.SIG_DFL);os.kill(os.getpid(),signal.SIGXFSZ);sys.exit(99)\n"
                          "os.execv(" + repr(CP) + ", [" + repr(CP) + "]+sys.argv[1:])\n")
        rc, output = self.operation(cp=cp).run()
        self.fields(rc, output); self.assertEqual(rc, 0); self.restored()
        self.assertFalse(list(self.root.glob('.restore-taskmd-*')))

    def test_cp_rejecting_reflink_never_is_fd_copy_unavailable(self):
        # 8.30 より前の GNU cp の形(#285): --reflink=never を受け付けず、試しのコピーが別名ごとに失敗する。
        # 書き込みの上限の下で動くので、呼び出しは中身の無いファイルの名前で記録する。
        calls = self.root / 'cp-calls'; calls.mkdir()
        cp = self.cp_stub("if sys.argv[1:] == ['--version']:\n print('cp (GNU coreutils) fixture');sys.exit(0)\n"
                          "root=sys.argv[-2].rpartition('/')[0]\n"
                          "open(os.path.join(" + repr(str(calls)) + ",'%d@%s@%s'%(os.getpid(),root.replace('/','_'),"
                          "os.path.basename(os.readlink(sys.argv[-2])))),'x').close()\n"
                          "if '--reflink=never' in sys.argv[1:]:\n"
                          " sys.stderr.write(\"cp: invalid argument 'never' for '--reflink'\\n\");sys.exit(1)\n"
                          "os.execv(" + repr(CP) + ", [" + repr(CP) + "]+sys.argv[1:])\n")
        rc, output = self.operation(cp=cp).run()
        self.assert_stopped_before_publication(rc, output, b'fd-copy-unavailable')
        recorded = sorted(tuple(name.split('@')[1:]) for name in os.listdir(calls))
        self.assertEqual(recorded, [('_dev_fd', 'probe-source'), ('_proc_self_fd', 'probe-source')])

    def test_probe_copy_content_mismatch_is_fd_copy_unavailable(self):
        # 試しのコピーの大きさと mode は合うが内容が違うときも、次の別名へ進み、最後は fd-copy-unavailable(#285)。
        cp = self.cp_stub("if sys.argv[1:] == ['--version']:\n print('cp (GNU coreutils) fixture');sys.exit(0)\n"
                          "source,destination=sys.argv[-2:]\n"
                          "if os.readlink(source).endswith('/probe-source'):\n"
                          " fd=int(destination.rsplit('/',1)[1]);info=os.stat(source)\n"
                          " os.pwrite(fd,b'X'*info.st_size,0);os.fchmod(fd,info.st_mode&0o7777);sys.exit(0)\n"
                          "os.execv(" + repr(CP) + ", [" + repr(CP) + "]+sys.argv[1:])\n")
        rc, output = self.operation(cp=cp).run()
        self.assert_stopped_before_publication(rc, output, b'fd-copy-unavailable')

    def test_copy_over_initial_size_is_stopped_and_never_published(self):
        cp = self.cp_stub("if sys.argv[1:] == ['--version']:\n print('cp (GNU coreutils) fixture');sys.exit(0)\n"
                          "source,destination=sys.argv[-2:]\n"
                          "if os.readlink(source).endswith('/taskmd-body'):\n"
                          " os.write(int(destination.rsplit('/',1)[1]),b'X'*os.stat(source).st_size);os.write(int(destination.rsplit('/',1)[1]),b'Y');sys.exit(0)\n"
                          "os.execv(" + repr(CP) + ", [" + repr(CP) + "]+sys.argv[1:])\n")
        rc, output = self.operation(cp=cp).run()
        fields = self.fields(rc, output); self.assertEqual(rc, 33)
        self.assertEqual(fields[b'REASON'], b'copy-failed'); self.assertEqual(fields[b'TEMP'], b'removed')
        self.unchanged()

    def test_copy_deadline_term_ignore_kill_and_reap(self):
        marker = self.root / 'child-pid'
        cp = self.cp_stub("if sys.argv[1:] == ['--version']:\n print('cp (GNU coreutils) fixture');sys.exit(0)\n"
                          "if os.readlink(sys.argv[-2]).endswith('/taskmd-body'):\n"
                          " signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                          " with open(" + repr(str(marker)) + ",'w') as f:f.write(str(os.getpid()))\n"
                          " time.sleep(30);sys.exit(0)\n"
                          "os.execv(" + repr(CP) + ", [" + repr(CP) + "]+sys.argv[1:])\n")
        op = self.operation(cp=cp); actual = op.copy_file
        def copy(source, destination, size, root):
            if source == op.source_fd: op.deadline = time.monotonic() + .25
            return actual(source, destination, size, root)
        started = time.monotonic()
        with mock.patch.object(op, 'copy_file', side_effect=copy), mock.patch.object(restore, 'STOP_SECONDS', .05):
            rc, output = op.run()
        fields = self.fields(rc, output)
        self.assertEqual(fields[b'REASON'], b'budget-exceeded'); self.assertEqual(fields[b'TEMP'], b'removed')
        self.assertLess(time.monotonic() - started, 5)
        pid = int(marker.read_text())
        with self.assertRaises(ChildProcessError): os.waitpid(pid, os.WNOHANG)
        self.unchanged()

    def test_unreaped_child_uses_single_stop_budget_and_retains_temp(self):
        class NeverExited:
            def __init__(self): self.calls = []
            def poll(self): return None
            def wait(self): raise AssertionError('unreaped child must not be treated as exited')
            def terminate(self): self.calls.append('TERM')
            def kill(self): self.calls.append('KILL')
        child = NeverExited(); op = self.operation(); actual = op.copy_file
        def copy(source, destination, size, root):
            if source != op.source_fd: return actual(source, destination, size, root)
            op.child = child
            op.stop_child()
            raise restore.Failure('child-unreaped')
        with mock.patch.object(op, 'copy_file', side_effect=copy), mock.patch.object(restore, 'STOP_SECONDS', .02):
            rc, output = op.run()
        fields = self.fields(rc, output)
        self.assertEqual(child.calls, ['TERM', 'KILL'])
        self.assertEqual(fields[b'REASON'], b'child-unreaped')
        self.assertEqual(fields[b'TEMP'], b'retained'); self.assertEqual(fields[b'TOUCHED'], b'none')
        self.assertTrue((Path(op.temp_path) / 'prepared').exists()); self.unchanged()

    def stop_child_trace(self, polls, stop_seconds=0, terminate_error=False, child_unreaped=False, with_child=True):
        class Recorder:
            def __init__(self): self.calls = []; self.polls = list(polls)
            def poll(self):
                self.calls.append('poll'); return self.polls.pop(0) if len(self.polls) > 1 else self.polls[0]
            def wait(self): self.calls.append('wait')
            def terminate(self):
                self.calls.append('terminate')
                if terminate_error: raise OSError('gone')
            def kill(self): self.calls.append('kill')
        child = Recorder(); op = self.operation()
        if with_child: op.child = child
        op.child_unreaped = child_unreaped
        if stop_seconds is None:
            result = op.stop_child()
        else:
            with mock.patch.object(restore, 'STOP_SECONDS', stop_seconds):
                result = op.stop_child()
        return child.calls, result, op.child is None, op.child_unreaped

    def test_stop_child_without_child_returns_true(self):
        self.assertEqual(self.stop_child_trace([None], with_child=False), ([], True, True, False))

    def test_stop_child_unreaped_flag_returns_false_without_calls(self):
        self.assertEqual(self.stop_child_trace([0], child_unreaped=True), ([], False, False, True))

    def test_stop_child_already_exited_waits_once(self):
        self.assertEqual(self.stop_child_trace([0]), (['poll', 'wait'], True, True, False))

    def test_stop_child_exits_after_terminate_without_kill(self):
        self.assertEqual(self.stop_child_trace([None, 0]),
                         (['poll', 'terminate', 'poll', 'wait'], True, True, False))

    def test_stop_child_exits_after_kill_reaped_by_final_check(self):
        self.assertEqual(self.stop_child_trace([None, None, 0]),
                         (['poll', 'terminate', 'poll', 'kill', 'poll', 'wait'], True, True, False))

    def test_stop_child_never_exits_marks_unreaped(self):
        self.assertEqual(self.stop_child_trace([None]),
                         (['poll', 'terminate', 'poll', 'kill', 'poll'], False, False, True))

    def test_stop_child_terminate_oserror_proceeds_to_kill(self):
        self.assertEqual(self.stop_child_trace([None, None, 0], terminate_error=True),
                         (['poll', 'terminate', 'poll', 'kill', 'poll', 'wait'], True, True, False))

    def test_stop_child_reaps_during_wait_loop(self):
        self.assertEqual(self.stop_child_trace([None, None, 0], stop_seconds=None),
                         (['poll', 'terminate', 'poll', 'poll', 'wait'], True, True, False))

    def test_stop_child_terminate_oserror_proceeds_to_wait_loop(self):
        self.assertEqual(self.stop_child_trace([None, None, 0], stop_seconds=None, terminate_error=True),
                         (['poll', 'terminate', 'poll', 'poll', 'wait'], True, True, False))

    def test_parent_swap_forces_unknown_temp_without_stale_path(self):
        parent = self.root / 'parent'; parent.mkdir()
        self.destination = parent / 'file'; self.destination.write_bytes(b'old')
        op = self.operation(); actual = op.checkpoint
        def checkpoint(stage):
            if stage == 'before-cleanup':
                parent.rename(self.root / 'moved'); parent.mkdir()
            actual(stage)
        with mock.patch.object(op, 'checkpoint', side_effect=checkpoint): rc, output = op.run()
        fields = self.fields(rc, output); self.assertEqual(rc, 33)
        self.assertEqual(fields[b'TEMP'], b'unknown'); self.assertNotIn(b'TEMP_PATH', fields)
        self.assertFalse((parent / 'file').exists())
        self.assertEqual((self.root / 'moved/file').read_bytes(), self.source.read_bytes())

    def test_cleanup_deadline_retains_temp(self):
        op = self.operation()
        with mock.patch.object(restore, 'CLEANUP_SECONDS', 0): rc, output = op.run()
        fields = self.fields(rc, output)
        self.assertEqual(rc, 33); self.assertEqual(fields[b'REASON'], b'cleanup-failed')
        self.assertEqual(fields[b'TEMP'], b'retained'); self.restored()

    def test_response_size_checked_before_temp_creation(self):
        op = self.operation()
        with mock.patch.object(restore, 'MAX_RESPONSE', 32): rc, output = op.run()
        fields = self.fields(rc, output)
        self.assertEqual(fields[b'REASON'], b'internal-argument')
        self.assertEqual(fields[b'TEMP'], b'none'); self.unchanged()

    def test_corrupt_prepared_bytes_are_never_published(self):
        op = self.operation(); actual = op.copy_file
        def copy(source, destination, size, root):
            result = actual(source, destination, size, root)
            if source == op.source_fd:
                os.lseek(destination, 0, os.SEEK_SET); os.write(destination, b'X')
            return result
        with mock.patch.object(op, 'copy_file', side_effect=copy): rc, output = op.run()
        fields = self.fields(rc, output)
        self.assertEqual(fields[b'REASON'], b'verify-failed'); self.assertEqual(fields[b'TOUCHED'], b'none')
        self.unchanged()

    def test_published_name_swap_reports_changed_and_preserves_foreign_inode(self):
        op = self.operation(); actual = op.checkpoint
        def checkpoint(stage):
            if stage == 'after-publish':
                self.destination.rename(self.root / 'published')
                self.destination.write_bytes(b'foreign')
            actual(stage)
        with mock.patch.object(op, 'checkpoint', side_effect=checkpoint): rc, output = op.run()
        fields = self.fields(rc, output)
        self.assertEqual(fields[b'REASON'], b'verify-failed'); self.assertEqual(fields[b'TOUCHED'], b'replaced')
        self.assertEqual(self.destination.read_bytes(), b'foreign')
        self.assertEqual((self.root / 'published').read_bytes(), self.source.read_bytes())

    def test_unexpected_exception_emits_no_traceback_or_content(self):
        op = self.operation()
        with mock.patch.object(op, 'read_source', side_effect=RuntimeError('PRIVATE-CONTENT')): rc, output = op.run()
        self.fields(rc, output); self.assertEqual(rc, 33)
        self.assertNotIn(b'PRIVATE-CONTENT', output); self.assertNotIn(b'Traceback', output)


    def test_final_response_captured_signal_before_output_is_failure(self):
        import io
        op = self.operation(); rc, result = op.run()
        op.on_signal(signal.SIGTERM, None)
        output = io.BytesIO()
        with mock.patch.object(restore.sys, 'stdout', mock.Mock(buffer=output)):
            final_rc = restore.emit_result(op, rc, result)
        fields = self.fields(final_rc, output.getvalue())
        self.assertEqual(final_rc, 20); self.assertEqual(fields[b'TOUCHED'], b'replaced')
        self.restored()

    def test_final_response_commit_masks_signal_until_single_result_written(self):
        import io
        class SignalDuringWrite(io.BytesIO):
            def __init__(self): super().__init__(); self.writes = 0
            def write(stream, payload):
                stream.writes += 1
                os.kill(os.getpid(), signal.SIGTERM)
                return super(SignalDuringWrite, stream).write(payload)
        op = self.operation(); rc, result = op.run(); output = SignalDuringWrite()
        with mock.patch.object(restore.sys, 'stdout', mock.Mock(buffer=output)):
            final_rc = restore.emit_result(op, rc, result)
        self.assertEqual(final_rc, 0); self.fields(final_rc, output.getvalue())
        self.assertEqual(output.writes, 1); self.assertEqual(op.stopped, signal.SIGTERM)
        self.restored()

    def test_final_output_failure_never_returns_success(self):
        op = self.operation(); rc, result = op.run()
        output = mock.Mock(); output.write.side_effect = BrokenPipeError()
        with mock.patch.object(restore.sys, 'stdout', mock.Mock(buffer=output)):
            self.assertEqual(restore.emit_result(op, rc, result), 33)
        self.assertEqual(output.write.call_count, 1)
        self.restored()

    def test_final_mask_setup_failure_has_no_valid_response(self):
        import io
        for error in (OSError(), ValueError(), NotImplementedError()):
            with self.subTest(error=type(error).__name__):
                op = self.operation(); rc, result = op.run(); output = io.BytesIO()
                with mock.patch.object(restore.signal, 'pthread_sigmask', side_effect=error), \
                     mock.patch.object(restore.sys, 'stdout', mock.Mock(buffer=output)):
                    self.assertNotEqual(restore.emit_result(op, rc, result), 0)
                self.assertEqual(output.getvalue(), b''); self.restored()

    def test_final_mask_restoration_failure_preserves_one_final_result(self):
        import io
        actual = signal.pthread_sigmask
        for error in (OSError(), ValueError(), NotImplementedError()):
            op = self.operation(); rc, result = op.run(); output = io.BytesIO()
            original = actual(signal.SIG_BLOCK, [])
            def mask(how, values):
                if how == signal.SIG_SETMASK: raise error
                return actual(how, values)
            try:
                with mock.patch.object(restore.signal, 'pthread_sigmask', side_effect=mask), \
                     mock.patch.object(restore.sys, 'stdout', mock.Mock(buffer=output)):
                    final_rc = restore.emit_result(op, rc, result)
                self.assertEqual(final_rc, 0); self.fields(final_rc, output.getvalue())
                self.restored()
            finally:
                actual(signal.SIG_SETMASK, original)

    def test_final_signal_mask_boundaries_generate_write_flush_and_unmask(self):
        import io
        for boundary in ('before-mask', 'after-mask', 'response', 'write', 'flush', 'unmask'):
            for number in restore.SIGNALS:
                with self.subTest(boundary=boundary, number=number):
                    op = self.operation(); rc, result = op.run()
                    actual_mask = signal.pthread_sigmask; actual_response = op.response
                    class Output(io.BytesIO):
                        writes = 0
                        def write(stream, data):
                            stream.writes += 1
                            if boundary == 'write': op.on_signal(number, None)
                            return super().write(data)
                        def flush(stream):
                            if boundary == 'flush': op.on_signal(number, None)
                            return super().flush()
                    output = Output()
                    def mask(how, values):
                        if how == signal.SIG_BLOCK and boundary == 'before-mask':
                            op.on_signal(number, None)
                        old = actual_mask(how, values)
                        if how == signal.SIG_BLOCK and boundary == 'after-mask':
                            os.kill(os.getpid(), number)
                        if how == signal.SIG_SETMASK and boundary == 'unmask':
                            op.on_signal(number, None)
                        return old
                    def response():
                        if boundary == 'response': op.on_signal(number, None)
                        return actual_response()
                    with mock.patch.object(restore.signal, 'pthread_sigmask', side_effect=mask), \
                         mock.patch.object(op, 'response', side_effect=response), \
                         mock.patch.object(restore.sys, 'stdout', mock.Mock(buffer=output)):
                        final_rc = restore.emit_result(op, rc, result)
                    self.assertEqual(final_rc, 20 if boundary == 'before-mask' else 0)
                    self.fields(final_rc, output.getvalue())
                    self.assertEqual(output.writes, 1); self.restored()

    def supervision_code(self):
        text = (ROOT / 'plugins/dev-workflow/skills/do-task/references/runtime-requirements.md').read_text()
        section = text.split('<!-- restore-taskmd-supervision:start -->', 1)[1]
        section = section.split('<!-- restore-taskmd-supervision:end -->', 1)[0]
        return section.split('```bash\n', 1)[1].split('```', 1)[0]

    def test_caller_requires_gnu_timeout_and_fixed_argv(self):
        import json
        code = self.supervision_code()
        self.assertIn('--signal=TERM --kill-after=5s 330s bash', code)
        self.assertNotIn('--foreground', code)
        bindir = self.root / 'bin'; bindir.mkdir()
        marker = self.root / 'called'; guard = self.root / 'guard'
        guard.write_text('printf touched >"$1"\n')
        runner = self.root / 'invoke'
        runner.write_text(code + '\nrestore_taskmd_supervised "$@"\n')
        env = dict(os.environ, PATH=str(bindir))
        result = subprocess.run(['/bin/bash', str(runner), str(guard), str(marker)],
                                env=env, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 125); self.assertFalse(marker.exists())
        self.assertEqual(result.stdout, b''); self.unchanged()
        # GNU表記でない実行物も、復元を起動する前に止める。
        timeout = bindir / 'timeout'
        timeout.write_text('#!/bin/bash\nprintf "unrelated version\\n"\n'); timeout.chmod(0o700)
        result = subprocess.run(['/bin/bash', str(runner), str(guard), str(marker)],
                                env=env, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 125); self.assertFalse(marker.exists())
        timeout.unlink()
        # gtimeoutだけの環境で、shell再解釈なしのargvを確認する。
        log = self.root / 'argv.json'; timeout = bindir / 'gtimeout'
        timeout.write_text('#!' + sys.executable + '\nimport sys,json\n'
            "if sys.argv[1:] == ['--version']: print('timeout (GNU coreutils) fixture')\n"
            "elif sys.argv[3] == '1s': sys.exit(0)\n"
            "else: open(" + repr(str(log)) + ",'w').write(json.dumps(sys.argv[1:]))\n")
        timeout.chmod(0o700); (bindir / 'true').symlink_to('/bin/true')
        unusual = '空白\n$(must-not-run)'
        result = subprocess.run(['/bin/bash', str(runner), str(guard), '--cwd', unusual],
                                env=env, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(log.read_text()),
                         ['--signal=TERM', '--kill-after=5s', '330s', 'bash', str(guard),
                          'restore-taskmd', '--cwd', unusual])
        self.assertFalse(marker.exists()); self.unchanged()
        # 共通入口なら、コマンド名を足す。名前の一部だけが同じファイルは、旧版の形のままにする(#626)。
        for name, expected in (('launch.sh', ['implement-guard', 'restore-taskmd']),
                               ('my-launch.sh', ['restore-taskmd']),
                               ('launch.sh.old', ['restore-taskmd'])):
            with self.subTest(guard=name):
                entry = self.root / '入口 の\n場所' / name
                entry.parent.mkdir(exist_ok=True); entry.write_text('exit 99\n'); log.unlink()
                result = subprocess.run(['/bin/bash', str(runner), str(entry), '--cwd', unusual],
                                        env=env, capture_output=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(log.read_text()),
                                 ['--signal=TERM', '--kill-after=5s', '330s', 'bash', str(entry),
                                  *expected, '--cwd', unusual])
        # GNU表記でも必要オプションを処理できなければ、起動しない。
        log.unlink(); text = timeout.read_text().replace("elif sys.argv[3] == '1s': sys.exit(0)",
                                                      "elif sys.argv[3] == '1s': sys.exit(2)")
        timeout.write_text(text); timeout.chmod(0o700)
        result = subprocess.run(['/bin/bash', str(runner), str(guard)],
                                env=env, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 125); self.assertFalse(log.exists())

    def test_real_restore_through_the_entry_and_without_it(self):
        """共通入口を経た形と、`bin/` が無い配置で旧版を直接渡す形の両方で、実際に本文が戻る(#626 の L7)。"""
        plugin = ROOT / 'plugins/dev-workflow'
        installed, bare = self.root / 'plugin', self.root / 'bare'
        scripts = 'skills/do-task/scripts'
        shutil.copytree(plugin / scripts, installed / scripts)
        shutil.copytree(plugin / scripts, bare / scripts)
        entry = installed / 'bin/dev-workflow/launch.sh'
        entry.parent.mkdir(parents=True); shutil.copy2(plugin / 'bin/dev-workflow/launch.sh', entry)
        runner = self.root / 'restore'
        runner.write_text(self.supervision_code() + '\nrestore_taskmd_supervised "$@"\n')
        env = {key: value for key, value in os.environ.items()
               if key != 'DEV_WORKFLOW_ENGINE' and not key.startswith('GIT_')}
        # /tmp の下の置き場は take が退け、次の候補の HOME の下へ書く。だから専用のフォルダをホームの下に作り、終われば消す。
        # HOME も一時の場所にして、利用者の置き場の直下に記録を残さない。
        states = Path.home() / '.local/state/dev-workflow'
        states.mkdir(parents=True, exist_ok=True)
        scratch = tempfile.TemporaryDirectory(prefix='selftest-restore-', dir=states)
        self.addCleanup(scratch.cleanup)
        state = Path(os.path.realpath(scratch.name))
        env.update(HOME=str(self.root), XDG_STATE_HOME=str(state), GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull)
        for name, guard, take in (('entry', entry, ['bash', str(entry), 'implement-guard']),
                                  ('bare', bare / scripts / 'implement-guard.sh',
                                   ['bash', str(bare / scripts / 'implement-guard.sh')])):
            with self.subTest(form=name):
                work = self.root / ('work-' + name); work.mkdir()
                subprocess.run(['git', 'init', '-q', str(work)], env=env, check=True, timeout=60)
                task = work / 'task.md'; task.write_text('# 前\n')
                taken = subprocess.run([*take, 'take', '--cwd', str(work), '--task-md', str(task)],
                                       env=env, capture_output=True, text=True, timeout=120)
                self.assertEqual(taken.returncode, 0, taken.stderr)
                record = dict(line.split('=', 1) for line in taken.stdout.splitlines())
                self.assertEqual(Path(record['STATE_DIR']).parent, state / 'dev-workflow')
                task.write_text('# 後\n')
                result = subprocess.run(['/bin/bash', str(runner), str(guard), '--cwd', str(work),
                                         '--state', record['STATE_DIR'],
                                         '--manifest-sha256', record['MANIFEST_SHA256'],
                                         '--snapshot-sha256', record['SNAPSHOT_SHA256']],
                                        env=env, capture_output=True, text=True, timeout=120)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('RESTORED=yes', result.stdout)
                self.assertEqual(task.read_text(), '# 前\n')

    def test_caller_terminates_real_full_pipe_and_reaps_fixture(self):
        # timeoutが送出中のmask区間をKILLできることを、実際に満杯のpipeで検査。
        # 本試験だけ短縮し、製品の330秒/追加5秒は上の固定argv試験で確認する。
        import ctypes
        import fcntl
        import shlex
        libc = ctypes.CDLL(None, use_errno=True); previous = ctypes.c_int()
        self.assertEqual(libc.prctl(37, ctypes.byref(previous), 0, 0, 0), 0)
        self.assertEqual(libc.prctl(36, 1, 0, 0, 0), 0)
        guard = self.root / 'guard'; pidfile = self.root / 'helper-pid'
        guard.write_text('printf "%s" "$$" >' + shlex.quote(str(pidfile)) + '\n'
                         'shift\nexec ' + shlex.quote(sys.executable) + ' -B ' +
                         shlex.quote(str(HELPER)) + ' "$@"\n')
        runner = self.root / 'supervised'
        code = self.supervision_code().replace('--kill-after=5s 330s', '--kill-after=0.5s 3s')
        runner.write_text(code + '\nrestore_taskmd_supervised "$@"\n')
        read_fd, write_fd = os.pipe(); process = None; pid = None; reaped = False
        try:
            capacity = fcntl.fcntl(write_fd, fcntl.F_GETPIPE_SZ)
            os.write(write_fd, b'x' * capacity)
            started = time.monotonic()
            process = subprocess.Popen(['/bin/bash', str(runner), str(guard), *self.argv()],
                                       stdout=write_fd, stderr=subprocess.PIPE)
            process.wait(timeout=30)
            self.assertIn(process.returncode, (124, 137))
            self.assertLess(time.monotonic() - started, 8)
            self.assertTrue(pidfile.exists()); pid = int(pidfile.read_text())
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                got, status = os.waitpid(pid, os.WNOHANG)
                if got == pid:
                    reaped = True; self.assertTrue(os.WIFSIGNALED(status))
                    self.assertEqual(os.WTERMSIG(status), signal.SIGKILL); break
                time.sleep(.01)
            self.assertTrue(reaped)
            os.close(write_fd); write_fd = None
            output = bytearray()
            for block in iter(lambda: os.read(read_fd, 65536), b''): output.extend(block)
            self.assertEqual(output, b'x' * capacity)  # 有効な応答なし→callerはunknownで停止
            self.restored(); self.assertFalse(list(self.root.glob('.restore-taskmd-*')))
            with self.assertRaises(ProcessLookupError): os.kill(pid, 0)
        finally:
            if process is not None:
                if process.poll() is None: process.kill()
                process.communicate(timeout=30)
            if pid is not None and not reaped:
                try: os.kill(pid, signal.SIGKILL)
                except ProcessLookupError: pass
                try: os.waitpid(pid, 0)
                except ChildProcessError: pass
            if write_fd is not None: os.close(write_fd)
            os.close(read_fd)
            self.assertEqual(libc.prctl(36, previous.value, 0, 0, 0), 0)

    def test_public_helper_term_int_hup_stop_copy_and_reap(self):
        marker = self.root / 'pid'
        cp = self.cp_stub("if sys.argv[1:] == ['--version']:\n print('cp (GNU coreutils) fixture');sys.exit(0)\n"
                          "if os.readlink(sys.argv[-2]).endswith('/taskmd-body'):\n"
                          " with open(" + repr(str(marker)) + ",'w') as f:f.write(str(os.getpid()))\n"
                          " time.sleep(60);sys.exit(0)\n"
                          "os.execv(" + repr(CP) + ", [" + repr(CP) + "]+sys.argv[1:])\n")
        for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            with self.subTest(number=number):
                if marker.exists(): marker.unlink()
                process = subprocess.Popen([sys.executable, '-B', str(HELPER), *self.argv(cp=cp)],
                                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                pid = None
                try:
                    deadline = time.monotonic() + 30
                    while not marker.exists() and process.poll() is None and time.monotonic() < deadline:
                        time.sleep(.01)
                    self.assertTrue(marker.exists(), process.poll())
                    pid = int(marker.read_text())
                    process.send_signal(number)
                    stdout, stderr = process.communicate(timeout=15)
                    fields = self.fields(process.returncode, stdout)
                    self.assertEqual(process.returncode, 20); self.assertEqual(fields[b'TOUCHED'], b'none')
                    self.assertEqual(fields[b'TEMP'], b'removed'); self.assertEqual(stderr, b'')
                    with self.assertRaises(ProcessLookupError): os.kill(pid, 0)
                    self.unchanged()
                finally:
                    if process.poll() is None: process.kill()
                    process.communicate(timeout=30)
                    if pid is not None:
                        try: os.kill(pid, signal.SIGKILL)
                        except ProcessLookupError: pass

    def test_public_helper_kill_has_no_claim_of_unchanged_or_success(self):
        # この試験プロセスだけを orphan の回収担当にし、fixture の子プロセスを必ず wait する。
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        original = ctypes.c_int()
        self.assertEqual(libc.prctl(37, ctypes.byref(original), 0, 0, 0), 0)
        self.assertEqual(libc.prctl(36, 1, 0, 0, 0), 0)
        marker = self.root / 'pid'; gate = self.root / 'kill-gate'
        # 偽の cp は、kill-gate ができるまで終わらない。決まった秒数だけ眠る形では、pid のファイルを見てから
        # SIGKILL を送るまでに偽の cp が先に終わり、補助スクリプトが応答を書くことがある(#367)。
        # テストは補助スクリプトが終わったのを確かめてから kill-gate を作る。
        # pid のファイルは別の名前に書いてから改名する。中身の無いファイルを読まないため。
        # 60 秒は、kill-gate が作られないときに偽の cp を終わらせる上限。
        # 偽の cp は、テスト用の一時ディレクトリが消えたときも待つのをやめる。
        # テストが落ちると、偽の cp が kill-gate を見る前に、後片付けが kill-gate を消すことがあるため。
        written = str(marker) + '.part'
        cp = self.cp_stub("if sys.argv[1:] == ['--version']:\n print('cp (GNU coreutils) fixture');sys.exit(0)\n"
                          "if os.readlink(sys.argv[-2]).endswith('/taskmd-body'):\n"
                          " with open(" + repr(written) + ",'w') as f:f.write(str(os.getpid()))\n"
                          " os.replace(" + repr(written) + "," + repr(str(marker)) + ")\n"
                          " end=time.monotonic()+60\n"
                          " while not os.path.exists(" + repr(str(gate)) + ") and os.path.isdir("
                          + repr(str(self.root)) + "):\n"
                          "  if time.monotonic()>=end: sys.exit(70)\n"
                          "  time.sleep(.01)\n"
                          " sys.exit(0)\n"
                          "os.execv(" + repr(CP) + ", [" + repr(CP) + "]+sys.argv[1:])\n")
        process = None; pid = None; reaped = False
        try:
            process = subprocess.Popen([sys.executable, '-B', str(HELPER), *self.argv(cp=cp)],
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            deadline = time.monotonic() + 30
            while not marker.exists() and time.monotonic() < deadline: time.sleep(.01)
            self.assertTrue(marker.exists()); pid = int(marker.read_text()); process.kill()
            stdout, stderr = process.communicate(timeout=30)
            gate.touch()
            self.assertEqual(process.returncode, -signal.SIGKILL)
            self.assertEqual(stdout, b''); self.assertEqual(stderr, b'')
            # caller 規則では無応答は unknown。kill-gate で終わらせた偽の cp を外側から回収する。
            # 補助スクリプトが終わった時点で、偽の cp の親はこのテストのプロセスに替わっている。
            # 偽の cp は 60 秒の上限で必ず終わるので、時間を区切らずに待つ。
            got, status = os.waitpid(pid, 0)
            if got == pid:
                reaped = True; self.assertEqual(status, 0)
            self.assertTrue(reaped)
            self.unchanged(); self.assertTrue(list(self.root.glob('.restore-taskmd-*')))
        finally:
            if process is not None:
                if process.poll() is None: process.kill()
                process.communicate(timeout=30)
            # pid が分からずに落ちた経路でも、偽の cp をすぐ終わらせる。
            try: gate.touch()
            except OSError: pass
            if pid is not None and not reaped:
                try: os.kill(pid, signal.SIGKILL)
                except ProcessLookupError: pass
                try: os.waitpid(pid, 0)
                except ChildProcessError: pass
            self.assertEqual(libc.prctl(36, original.value, 0, 0, 0), 0)


if __name__ == '__main__':
    unittest.main()
