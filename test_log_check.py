"""Synthetic SQLite fixtures only. No access to the developer's Codex home."""
from pathlib import Path
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import log_check as log


START = (log.WARM, 'regular turn claimed the startup prewarm state="finished"')
WS = (log.TAGS, 'responses_websocket.stream_request{transport="responses_websocket" websocket.warmup=false}')
MESSAGE = (log.OUTPUT, 'from="output_item_done"}: Output item item_type="message"')
END = (log.END, 'post sampling token usage has_pending_input=false needs_follow_up=false')
TIMEOUT = (log.WARM, "startup websocket prewarm timed out before the first turn could use it")
FALLBACK = (log.CLIENT, 'falling back to HTTP reason="request_timeout"')
HTTP = (log.TAGS, 'responses.stream_request{transport="responses_http"}')


def retry(n, limit=5):
    return log.RETRY, (f'retrying response stream request=Sampling retries={n} '
                       f'max_retries={limit} error_kind="request_timeout"')


class LogTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.file = self.home / "logs_2.sqlite"
        self.db = sqlite3.connect(self.file)
        self.addCleanup(self.db.close)
        self.db.execute("""CREATE TABLE logs(id INTEGER PRIMARY KEY, ts INTEGER, process_uuid TEXT,
                         thread_id TEXT, target TEXT, feedback_log_body TEXT)""")
        self.ts = 1780000000

    def add(self, *events, turn="t1", process="p", thread="a"):
        for target, text in events:
            self.ts += 1
            self.db.execute("INSERT INTO logs VALUES(NULL,?,?,?,?,?)",
                            (self.ts, process, thread, target, f'turn.id="{turn}" {text}'))
        self.db.commit()

    def scan(self):
        return log.scan_logs(self.home)

    def mark_change(self):
        path = self.home / ".env"
        path.touch()
        os.utime(path, (self.ts, self.ts))

    def test_before_after_first_turns_only(self):
        self.add(START, retry(5), FALLBACK, HTTP, MESSAGE, END)
        self.ts += 2
        self.mark_change()
        self.add(START, WS, MESSAGE, END, turn="clean")
        self.add(START, WS, retry(1), MESSAGE, END, turn="retried")
        self.add(retry(5), FALLBACK, HTTP, MESSAGE, END, turn="later")
        self.add(START, WS, turn="noReply")
        data = self.scan().comparison
        self.assertEqual(data.before, log.Counts(1, 1, 1, 1, 0))
        self.assertEqual(data.after, log.Counts(2, 1, 0, 0, 2))

    def test_overlapping_turn_excluded(self):
        self.add(START, WS)
        self.mark_change()
        self.add(MESSAGE, END)
        data = self.scan().comparison
        self.assertEqual(data.overlap, 1)
        self.assertEqual(data.before.turns + data.after.turns, 0)

    def test_no_env_no_boundary(self):
        self.add(START, WS, MESSAGE, END)
        self.assertIsNone(self.scan().comparison)

    def test_before_only(self):
        self.add(START, TIMEOUT, retry(5))
        self.ts += 1
        self.mark_change()
        data = self.scan().comparison
        self.assertEqual(data.before.five, 1)
        self.assertEqual(data.after.turns, 0)

    def test_complete_ws(self):
        self.add(START, WS, MESSAGE, END)
        result = self.scan()
        self.assertEqual(result.latest.status, "ws_reply")
        self.assertEqual(result.latest.retries, 0)

    def test_retry_fallback_and_later_success(self):
        self.add(START, TIMEOUT, *(retry(n) for n in range(1, 6)), FALLBACK, HTTP, MESSAGE, END)
        self.add(START, WS, MESSAGE, END, turn="t2")
        result = self.scan()
        self.assertEqual(result.latest.status, "ws_reply")
        self.assertTrue(result.last_five.fallback and result.last_five.first)
        self.assertEqual(result.last_five.transport, "http")
        self.assertTrue(result.last_five.timed_out and result.last_five.warm_timeout)

    def test_not_a_handshake(self):
        self.add(START, (log.TAGS, 'connecting to Responses WebSocket'), MESSAGE, END)
        self.assertEqual(self.scan().latest.status, "uncertain")

    def test_partial_and_warmup(self):
        self.add(START, TIMEOUT, WS, MESSAGE)
        result = self.scan()
        self.assertIsNone(result.latest)
        self.assertEqual(result.prewarm_only, 1)

    def test_unrelated_retries_never_added(self):
        self.add(START, WS, MESSAGE, END)
        for i in range(5):
            self.add(retry(1), turn=f"other-{i}")
        self.add(retry(5), thread="b")
        self.add(retry(1), process="other")
        result = self.scan()
        self.assertFalse(result.last_five.first)
        self.assertEqual(result.latest.status, "ws_reply")

    def test_no_five_if_only_max_five(self):
        self.add(START, retry(1), retry(1), retry(1), retry(1), retry(1))
        result = self.scan()
        self.assertEqual(result.latest.retries, 1)
        self.assertIsNone(result.last_five)

    def test_pending_tools(self):
        self.add(START, WS, MESSAGE, (log.END, "post sampling token usage needs_follow_up=true"))
        self.assertIsNone(self.scan().latest)

    def test_missing_schema(self):
        self.assertEqual(log.scan_logs(self.home / "missing").state, "missing")
        self.db.execute("DROP TABLE logs")
        self.assertEqual(self.scan().state, "schema")

    def test_scan_limit_does_not_invent_first_turn(self):
        self.add(START, WS, MESSAGE, END)
        with patch.object(log, "ROW_LIMIT", 3):
            result = self.scan()
        self.assertTrue(result.limited)
        self.assertIsNone(result.latest)

    def test_private_and_unchanged(self):
        self.add(START, WS, MESSAGE, END, turn="PRIVATE_TURN", thread="PRIVATE_THREAD")
        self.add((log.RETRY, 'PRIVATE_TEXT retries=5 max_retries=5'))
        before = self.file.read_bytes()
        report = self.scan()
        self.assertNotIn("PRIVATE", repr(report))
        self.assertIsNone(report.last_five)
        self.assertEqual(self.file.read_bytes(), before)
        self.assertEqual(list(self.home.iterdir()), [self.file])

    def test_live_wal(self):
        self.db.execute("PRAGMA journal_mode=WAL")
        self.add(START, WS, MESSAGE, END)
        self.assertEqual(self.scan().latest.status, "ws_reply")
        self.add(START, retry(5), FALLBACK, turn="t2")
        self.assertEqual(self.scan().latest.status, "five")


if __name__ == "__main__":
    unittest.main()
