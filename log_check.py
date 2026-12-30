"""Passive Codex desktop log diagnostics. No prompts, raw logs or IDs in results."""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import re
import sqlite3
import stat
import time


WARM = "codex_core::session::startup_prewarm"
CLIENT = "codex_core::client"
RETRY = "codex_core::responses_retry"
TAGS = "feedback_tags"
OUTPUT = "codex_core::stream_events_utils"
END = "codex_core::session::turn"
TARGETS = (WARM, CLIENT, RETRY, TAGS, OUTPUT, END)
TURN = re.compile(r'\bturn[._]id="?([A-Za-z0-9_-]{1,128})(?=["\s}]|$)')
RETRIES = re.compile(r'\bretries=(\d{1,3})\s+max_retries=(\d{1,3})\b')
ROW_LIMIT = 25_000


@dataclass(frozen=True)
class Record:
    started: int
    first: bool
    warm_timeout: bool
    timed_out: bool
    retries: int
    limit: int
    fallback: bool
    transport: str
    finished: bool

    @property
    def date(self):
        return datetime.fromtimestamp(self.started).strftime("%Y-%m-%d  %H:%M:%S")

    @property
    def five(self):
        return self.retries == self.limit == 5

    @property
    def status(self):
        if self.five:
            return "five"
        if self.fallback:
            return "fallback"
        if self.retries:
            return "retry"
        if self.timed_out or self.warm_timeout:
            return "timeout"
        if self.finished and self.transport == "ws":
            return "ws_reply"
        if self.finished and self.transport == "http":
            return "http_reply"
        return "uncertain"


@dataclass(frozen=True)
class Counts:
    turns: int = 0
    retried: int = 0
    five: int = 0
    fallback: int = 0
    ws_replies: int = 0

    def add(self, record):
        return Counts(self.turns + 1, self.retried + bool(record.retries),
                      self.five + record.five, self.fallback + record.fallback,
                      self.ws_replies + (record.transport == "ws" and
                                         record.finished and not record.fallback))


@dataclass(frozen=True)
class Comparison:
    boundary: int
    before: Counts
    after: Counts
    overlap: int

    @property
    def date(self):
        return datetime.fromtimestamp(self.boundary).strftime("%Y-%m-%d  %H:%M:%S")


@dataclass(frozen=True)
class Report:
    state: str
    latest: Record | None = None
    last_five: Record | None = None
    incomplete: int = 0
    limited: bool = False
    prewarm_only: int = 0
    comparison: Comparison | None = None


@dataclass
class _Turn:
    started: int
    last: int = 0
    first: bool = False
    warm_timeout: bool = False
    timed_out: bool = False
    retries: int = 0
    limit: int = 0
    fallback: bool = False
    ws: bool = False
    http: bool = False
    message: bool = False
    finished: bool = False

    def add(self, target, text):
        # Only explicit startup markers count. The oldest retained row in a
        # thread might be halfway through an existing conversation.
        if target == WARM:
            if "regular turn claimed the startup prewarm" in text:
                self.first = True
            if "startup websocket prewarm" in text and "timed out" in text:
                self.warm_timeout = self.first = True
        elif target == RETRY and "retrying response stream" in text:
            match = RETRIES.search(text)
            if match and "request=Sampling" in text:
                count, limit = map(int, match.groups())
                # Counters restart during subsequent sampling calls. Never sum
                # or mix counts between requests, threads or processes.
                if 0 < count <= limit and (count > self.retries or count == limit == 5):
                    if self.retries != 5 or self.limit != 5:
                        self.retries, self.limit = count, limit
                self.timed_out |= 'error_kind="request_timeout"' in text
        elif target == CLIENT and "falling back to HTTP" in text:
            self.fallback = True
            self.timed_out |= 'reason="request_timeout"' in text
        elif target == TAGS:
            if ("responses_websocket.stream_request{" in text
                    and 'transport="responses_websocket"' in text
                    and "websocket.warmup=false" in text):
                self.ws = True
            if 'transport="responses_http"' in text and "responses.stream_request{" in text:
                self.http = True
        elif target == OUTPUT and 'item_type="message"' in text and 'from="output_item_done"' in text:
            self.message = True
        elif target == END and "post sampling token usage" in text:
            # Tool calls may cause multiple sampling steps in one turn.
            self.finished = (self.message and "has_pending_input=false" in text
                             and re.search(r"\bneeds_follow_up=false\b", text) is not None)
            self.message = False

    def record(self):
        if self.ws and self.http:
            transport = "mixed"
        elif self.http:
            transport = "http"
        elif self.ws:
            transport = "ws"
        else:
            transport = "unknown"
        return Record(self.started, self.first, self.warm_timeout, self.timed_out,
                      self.retries, self.limit, self.fallback, transport, self.finished)


def _summarize(rows, limited, boundary=None):
    turns = {}
    for ts, process, thread, target, text in rows:
        if not (process and thread and isinstance(text, str)):
            continue
        match = TURN.search(text)
        if not match or not isinstance(ts, int) or not 946684800 <= ts <= 4102444800:
            continue
        key = process, thread, match[1]
        if key not in turns:
            turns[key] = _Turn(ts)
        turns[key].started = min(ts, turns[key].started)
        turns[key].last = max(ts, turns[key].last)
        turns[key].add(target, text)

    latest = last_five = None
    incomplete = prewarm_only = 0
    before, after, overlap = Counts(), Counts(), 0
    for turn in turns.values():
        if not turn.first and not turn.retries:
            continue
        record = turn.record()
        if record.first:
            if record.finished or record.retries or record.fallback:
                if not latest or record.started >= latest.started:
                    latest = record
                if boundary is not None:
                    # Logs have second-level timestamps. Never attribute a turn
                    # which straddles the file edit to either group.
                    if turn.last < boundary:
                        before = before.add(record)
                    elif record.started > boundary:
                        after = after.add(record)
                    else:
                        overlap += 1
            else:
                incomplete += 1
                prewarm_only += int(record.warm_timeout)
        if record.five and (not last_five or record.started >= last_five.started):
            last_five = record
    comparison = Comparison(boundary, before, after, overlap) if boundary else None
    return Report("ok", latest, last_five, incomplete, limited, prewarm_only, comparison)


def _boundary(home):
    try:
        info = (home / ".env").lstat()
        if stat.S_ISREG(info.st_mode) and 946684800 <= info.st_mtime <= 4102444800:
            return int(info.st_mtime)
    except OSError:
        pass
    return None


def scan_logs(home: Path | None) -> Report:
    """Use one consistent, bounded, read-only SQLite snapshot of the newest log."""
    if home is None:
        return Report("missing")
    try:
        files = [p for p in home.glob("logs*.sqlite")
                 if re.fullmatch(r"logs(?:_\d+)?\.sqlite", p.name)
                 and not p.is_symlink() and p.is_file()]
        if not files:
            return Report("missing")

        def newest(p):
            wal = Path(str(p) + "-wal")
            return max(p.stat().st_mtime_ns, wal.stat().st_mtime_ns if wal.is_file() else 0)

        db = max(files, key=newest)
        uri = db.absolute().as_uri() + "?mode=ro"
        # Do not let SQLite create a missing -shm file for a closed WAL DB.
        if not Path(str(db) + "-shm").is_file():
            if Path(str(db) + "-wal").is_file():
                return Report("busy")
            uri += "&immutable=1"
        with closing(sqlite3.connect(uri, uri=True, timeout=.25)) as conn:
            conn.execute("PRAGMA query_only=ON")
            conn.execute("PRAGMA trusted_schema=OFF")
            deadline = time.monotonic() + 3
            conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 10000)
            conn.execute("BEGIN")
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='logs'").fetchone():
                return Report("schema")
            fields = {r[1] for r in conn.execute("PRAGMA table_info(logs)")}
            if not {"id", "ts", "process_uuid", "thread_id", "target", "feedback_log_body"} <= fields:
                return Report("schema")
            # Read a bounded tail. Neither config dumps nor chat content are needed.
            cutoff = conn.execute("SELECT id FROM logs ORDER BY id DESC LIMIT 1 OFFSET ?",
                                  (ROW_LIMIT,)).fetchone()
            rows = conn.execute("""
                SELECT ts, process_uuid, thread_id, target, feedback_log_body FROM logs
                WHERE id > ? AND thread_id IS NOT NULL
                  AND target IN (?,?,?,?,?,?)
                  AND length(CAST(feedback_log_body AS BLOB)) BETWEEN 1 AND 8192
                ORDER BY id ASC
            """, (cutoff[0] if cutoff else -1, *TARGETS))
            return _summarize(rows, cutoff is not None, _boundary(home))
    except sqlite3.OperationalError as exc:
        if getattr(exc, "sqlite_errorcode", None) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED,
                                                     sqlite3.SQLITE_INTERRUPT):
            return Report("busy")
        return Report("unavailable")
    except (OSError, sqlite3.Error, ValueError, TypeError):
        return Report("unavailable")
