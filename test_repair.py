"""All repair tests operate on isolated temporary files and fake listeners."""
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from proxy_check import Snapshot, parse_system, read_env
import repair


class RepairTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name).resolve() / ".env"
        self.server = "127.0.0.1:7897"

    def scan(self):
        return Snapshot(self.path, parse_system(True, self.server),
                        read_env(self.path), "listening")

    def apply(self, undo=False):
        plan = repair.preview(self.scan(), undo)
        repair.commit(plan, self.scan)

    def test_no_writes_on_preview(self):
        repair.preview(self.scan())
        self.assertFalse(list(self.path.parent.iterdir()))

    def test_new_file_removal(self):
        self.apply()
        self.assertEqual(self.scan().result, "match")
        self.assertIsNotNone(repair.last_backup(self.path))
        self.apply(True)
        self.assertFalse(self.path.exists())
        self.assertIsNone(repair.last_backup(self.path))

    def test_exact_round_trip(self):
        for original in (b"", b"\xef\xbb\xbf", b"UNRELATED=true", b"OTHER=ok\n",
                         b"  export http_proxy='http://localhost:9000' # user note\r\nX=2",
                         b"HTTP_PROXY=\r\nhttps_proxy=\"127.0.0.1:8888\"",
                         b"\xef\xbb\xbf# comment\r\nOTHER=1\r\nHTTPS_PROXY=http://[::1]:9090"):
            with self.subTest(original=original):
                self.path.write_bytes(original)
                self.apply()
                self.assertEqual(self.scan().result, "match")
                self.apply(True)
                self.assertEqual(self.path.read_bytes(), original)

    def test_undo_does_not_lengthen_paths_and_reads_legacy(self):
        self.apply()
        journal = repair.last_backup(self.path)
        self.assertLess(len(journal.name), 45)
        legacy = journal.with_name("fix-" + "1" * 20 + "-" + "2" * 32 + ".bak")
        journal.rename(legacy)
        self.assertEqual(repair.last_backup(self.path), legacy)
        self.apply(True)
        archived = next(legacy.parent.iterdir())
        self.assertLessEqual(len(str(archived)), len(str(legacy)))
        self.assertIsNone(repair.last_backup(self.path))

    def test_no_secrets_in_backup_or_preview(self):
        self.path.write_bytes(b"TOKEN=PRIVATE\nHTTP_PROXY=localhost:8080 # PRIVATE\n")
        plan = repair.preview(self.scan())
        self.assertNotIn("PRIVATE", repr(plan))
        self.assertNotIn(b"PRIVATE", plan.journal)
        repair.commit(plan, self.scan)
        self.assertNotIn(b"PRIVATE", repair.last_backup(self.path).read_bytes())
        self.assertIn(b" # PRIVATE\n", self.path.read_bytes())

    def test_keep_later_additions(self):
        self.apply()
        with self.path.open("ab") as stream:
            stream.write(b"NEW=value\n")
        self.apply(True)
        self.assertEqual(self.path.read_bytes(), b"NEW=value\n")

    def test_preserve_new_edits(self):
        self.path.write_bytes(b"OTHER=before\nHTTP_PROXY=http://localhost:9999\n")
        self.apply()
        self.path.write_bytes(self.path.read_bytes().replace(b"before", b"after"))
        self.apply(True)
        self.assertEqual(self.path.read_bytes(), b"OTHER=after\nHTTP_PROXY=http://localhost:9999\n")

    def test_refuse_modified_proxy(self):
        self.apply()
        modified = self.path.read_bytes().replace(b"7897", b"8080", 1)
        self.path.write_bytes(modified)
        with self.assertRaisesRegex(repair.Blocked, "conflict"):
            self.apply(True)
        self.assertEqual(self.path.read_bytes(), modified)

    def test_not_our_config(self):
        self.path.write_bytes(b"HTTP_PROXY=http://127.0.0.1:7897\nHTTPS_PROXY=http://127.0.0.1:7897\n")
        with self.assertRaisesRegex(repair.Blocked, "same"):
            self.apply()
        with self.assertRaisesRegex(repair.Blocked, "no_backup"):
            self.apply(True)

    def test_new_port_and_undo_history(self):
        self.apply()
        self.server = "localhost:9000"
        self.apply()
        self.assertEqual(self.scan().result, "match")
        self.apply(True)
        self.assertEqual(self.scan().file.pair.http.port, 7897)
        self.apply(True)
        self.assertFalse(self.path.exists())

    def test_changed_during_confirmation(self):
        plan = repair.preview(self.scan())
        self.path.write_bytes(b"NEW=1")
        with self.assertRaisesRegex(repair.Blocked, "changed"):
            repair.commit(plan, self.scan)
        self.assertEqual(self.path.read_bytes(), b"NEW=1")
        plan = repair.preview(self.scan())
        self.server = "localhost:8080"
        with self.assertRaisesRegex(repair.Blocked, "changed"):
            repair.commit(plan, self.scan)

    def test_unsuitable_targets(self):
        for enabled, server, pac in [(False, self.server, False), (True, self.server, True),
                                     (True, "proxy.example:1000", False), (True, "socks=localhost:9000", False),
                                     (True, "http=localhost:9090;https=localhost:8080", False)]:
            with self.assertRaises(repair.Blocked):
                repair.preview(replace(self.scan(), system=parse_system(enabled, server, pac)))
        with self.assertRaises(repair.Blocked):
            repair.preview(replace(self.scan(), listener="unknown"))
        self.assertFalse(self.path.exists())

    def test_ambiguous_values(self):
        for text in ("HTTP_PROXY=localhost:1\nhttp_proxy=localhost:2", "HTTP_PROXY=http://name:secret@localhost:1",
                     "HTTPS_PROXY=socks5://localhost:1", "HTTP_PROXY=$HOST", 'OTHER="unterminated'):
            self.path.write_text(text, encoding="utf-8")
            with self.assertRaises(repair.Blocked):
                self.apply()
            self.assertEqual(self.path.read_text(encoding="utf-8"), text)

    def test_corrupt_backup(self):
        self.apply()
        repair.last_backup(self.path).write_bytes(b"not a journal")
        with self.assertRaisesRegex(repair.Blocked, "backup"):
            self.apply(True)
        self.assertEqual(self.scan().result, "match")

    def test_backup_failure(self):
        self.path.write_bytes(b"OTHER=ok")
        with patch.object(repair, "_atomic", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                self.apply()
        self.assertEqual(self.path.read_bytes(), b"OTHER=ok")

    def test_replace_failure(self):
        self.path.write_bytes(b"OTHER=ok")
        with patch.object(repair.os, "replace", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                self.apply()
        self.assertEqual(self.path.read_bytes(), b"OTHER=ok")
        self.assertIsNone(repair.last_backup(self.path))
        self.assertFalse(list(self.path.parent.glob("*.tmp")))


if __name__ == "__main__":
    unittest.main()
