"""Native NTFS publication regressions; no inference or elevated privileges."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


@unittest.skipUnless(sys.platform == 'win32', 'Native Windows required')
class WindowsPublicationTests(unittest.TestCase):
    def setUp(self):
        from core import windows_fs
        self.fs = windows_fs
        temporary = tempfile.TemporaryDirectory(dir=os.environ["LOCALAPPDATA"])
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / 'candidate'
        self.target = self.root / 'record.json'
        self.source.write_bytes(b'candidate')

    def test_destination_directory_write_sharing_is_required(self):
        w = self.fs
        original = w.child_handle
        def old_guard(parent, name, access, share, **options):
            return original(parent, name, access,
                            1 if options.get('directory') else share, **options)
        # The old guard alone reproduces WinError 32, with both files closed.
        with patch.object(w, 'child_handle', side_effect=old_guard):
            with w.directory(self.root, None) as directory:
                with self.assertRaises(OSError) as caught:
                    w.replace_file(directory, self.source.name, self.target.name, exclusive=True)
                self.assertEqual(caught.exception.winerror, 32)
        with w.directory(self.root, None) as directory:
            w.replace_file(directory, self.source.name, self.target.name, exclusive=True)
        self.assertEqual(self.target.read_bytes(), b'candidate')

    def test_source_and_destination_open_handles_still_block(self):
        w = self.fs
        with w.directory(self.root, None) as directory:
            fd = w.open_file(directory, self.source.name)
            try:
                with self.assertRaises(OSError) as caught:
                    w.replace_file(directory, self.source.name, self.target.name)
                self.assertEqual(caught.exception.winerror, 32)
            finally:
                os.close(fd)
            self.target.write_bytes(b'original')
            fd = w.open_file(directory, self.target.name)
            try:
                with self.assertRaises(OSError) as caught:
                    w.replace_file(directory, self.source.name, self.target.name)
                # Legacy FileRenameInformation rejects an open target on NTFS.
                self.assertEqual(caught.exception.winerror, 5)
                self.assertEqual(self.target.read_bytes(), b'original')
            finally:
                os.close(fd)
            w.replace_file(directory, self.source.name, self.target.name)
        self.assertEqual(self.target.read_bytes(), b'candidate')

    def test_checked_directory_namespace_remains_pinned(self):
        w = self.fs
        child = self.root / 'child'
        child.mkdir()
        with w.directory(child, None):
            with self.assertRaises(OSError) as caught:
                child.rename(self.root / 'rotated')
            self.assertEqual(caught.exception.winerror, 32)
            with self.assertRaises(OSError):
                child.rmdir()

    def test_store_record_creation_and_replacement(self):
        from core.context.memory import save_record, store_directory
        binding = {'project': str(self.root), 'root_identity': [0, 0]}
        with store_directory(self.root / 'store', binding, create=True) as store:
            for version in (1, 2):
                record = {'id': 'task', 'version': version}
                save_record(store, record)
                with store[0].path.with_name('task.json').open('rb') as stream:
                    self.assertEqual(json.load(stream), record)

    def test_hardlinked_source_and_directory_destination_rejected(self):
        w = self.fs
        os.link(self.source, self.root / 'alias')
        with w.directory(self.root, None) as directory:
            with self.assertRaises(ValueError):
                w.replace_file(directory, self.source.name, self.target.name)
            (self.root / 'alias').unlink()
            self.target.mkdir()
            with self.assertRaises(OSError):
                w.replace_file(directory, self.source.name, self.target.name)
        self.assertEqual(self.source.read_bytes(), b'candidate')
        self.assertTrue(self.target.is_dir())

    def test_new_directories_have_private_dacl(self):
        w = self.fs
        with w.directory(self.root / 'private', None, create=True) as directory:
            w.require_private(directory)

    def test_directory_enumeration_has_independent_cursor(self):
        w = self.fs
        with w.directory(self.root, None) as directory:
            self.assertEqual(w.list_directory(directory), ['candidate'])
            self.assertEqual(w.list_directory(directory), ['candidate'])

    def test_short_native_command_has_no_console_descendant(self):
        from core.windows_process import execute
        with open(os.devnull, 'rb') as stdin, open(os.devnull, 'wb') as stdout:
            self.assertEqual(execute((sys.executable, '-c', 'pass'), self.root,
                                    stdin, stdout, stdout, 20, lambda: None), (0, 'PASS'))

    def test_private_file_and_user_controlled_directory_acl_boundaries(self):
        w = self.fs
        with w.directory(self.root / 'private', None, create=True) as directory:
            fd = w.open_file(directory, 'marker.json', create=True)
            try:
                w.require_private_file(fd)
            finally:
                os.close(fd)
            w.require_user_controlled(directory)
        self.assertTrue(w._grants_write_access('FA'))
        self.assertTrue(w._grants_write_access('0x1f01ff'))
        self.assertTrue(w._grants_write_access(''))
        self.assertFalse(w._grants_write_access('FR'))
        self.assertFalse(w._grants_write_access('0x1200a9'))

    def test_a101_windows_handoff_decode_accepts_workspace_attempt_and_rejects_bad_timeout(self):
        import base64
        import json
        from core.platform_support import decode_windows_handoff

        attempt = 'workspace.' + ('a' * 32) + '.' + ('b' * 64)
        valid = [
            '--project', r'C:\repo', '--contract', r'C:\state\c.json',
            '--check-id=unit', '--attempt-id', attempt,
            '--receipt', r'C:\state\r.json', '--log', r'C:\state\r.log',
            '--timeout', '60', '--task-id=task-1', '--task-store', r'C:\state\tasks',
            '--', r'C:\Python\python.exe', '-c', 'pass',
        ]
        encoded = base64.b64encode(json.dumps(valid).encode('ascii')).decode('ascii')
        self.assertEqual(decode_windows_handoff(encoded), valid)

        bad_timeout = list(valid)
        bad_timeout[12] = '-5'
        bad_encoded = base64.b64encode(json.dumps(bad_timeout).encode('ascii')).decode('ascii')
        with self.assertRaises(ValueError):
            decode_windows_handoff(bad_encoded)
