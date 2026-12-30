"""Preview and undo bounded edits to the two Codex proxy values.

Backups contain only changed loopback proxy values, never unrelated .env
entries. A preview has no side effects. Commit requires the same inputs.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import time
import uuid

from proxy_check import KEYS, MAX_BYTES, Snapshot, endpoint, parse_env


BACKUPS = "reconnect-backups"
# Legacy backups used a 32-character suffix. Limit new path lengths and keep
# every rename at the original length so undo can work near Windows MAX_PATH.
NAME = re.compile(r"fix-\d{20}-(?:[0-9a-f]{12}|[0-9a-f]{32})\.bak")
ASSIGN = re.compile(
    r"""([ \t]*(?:export[ \t]+)?(https?_proxy)[ \t]*=[ \t]*)(['"]?)"""
    r"""([^'"\s#]*)\3([ \t]*(?:#.*)?)""", re.ASCII | re.I)


class Blocked(Exception):
    """A display-safe reason code. No config text or credentials."""


def digest(data: bytes):
    return hashlib.sha256(data).hexdigest()


def _regular(path: Path) -> bytes | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise Blocked("file")
    with path.open("rb") as handle:
        data = handle.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES or b"\0" in data:
        raise Blocked("file")
    return data


def _local_dir(path: Path):
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise Blocked("directory")


def _check_home(path: Path):
    if path.name != ".env" or not path.is_absolute() or str(path).startswith(("\\\\", "//")):
        raise Blocked("directory")
    if not path.parent.is_dir() or path.parent.resolve() != path.parent:
        raise Blocked("directory")
    _local_dir(path.parent)


def last_backup(path: Path) -> Path | None:
    _check_home(path)
    folder = path.parent / BACKUPS
    try:
        _local_dir(folder)
    except FileNotFoundError:
        return None
    return max((p for p in folder.iterdir() if NAME.fullmatch(p.name)), default=None)


def unavailable(s: Snapshot) -> str:
    """Return why an automatic repair should be disabled, if applicable."""
    if not s.path or s.file.state not in ("found", "missing"):
        return "file"
    if s.system.state != "manual" or not s.system.pair.complete:
        return "proxy"
    if s.system.pair.http != s.system.pair.https:
        return "split"
    if s.system.pair == s.file.pair:
        return "same"
    if s.listener != "listening":
        return "listener"
    if any(item.state not in ("local", "empty", "unset")
           for item in (s.file.pair.http, s.file.pair.https)):
        return "complex"
    return ""


@dataclass(frozen=True)
class Plan:
    path: Path
    undo: bool
    changes: tuple[tuple[str, str | None, str | None], ...]
    backup: Path | None
    journal: bytes = field(repr=False)
    before: bytes | None = field(repr=False)
    after: bytes | None = field(repr=False)


def _lines(data: bytes):
    """Keep BOM, newline style, comments, casing and quoting intact."""
    try:
        text = data.decode("utf-8-sig")
        pair = parse_env(text)
    except ValueError:
        raise Blocked("complex") from None
    if any(x.state not in ("unset", "local", "empty") for x in (pair.http, pair.https)):
        raise Blocked("complex")
    lines = text.splitlines(keepends=True)
    entries = {}
    for n, line in enumerate(lines):
        body = line.rstrip("\r\n")
        if body.rstrip().endswith("\\") and not body.lstrip().startswith("#"):
            raise Blocked("complex")
        match = ASSIGN.fullmatch(body)
        if match:
            key = match[2].upper()
            value = match[4]
            if key in entries or (value and endpoint(value).state != "local"):
                raise Blocked("complex")
            entries[key] = (n, match)
        elif re.match(r"^\s*(?:export\s+)?https?_proxy\b", body, re.I):
            raise Blocked("complex")
    return lines, entries


def _encode(original: bytes, lines):
    bom = b"\xef\xbb\xbf"
    data = (bom if original.startswith(bom) else b"") + "".join(lines).encode("utf-8")
    if len(data) > MAX_BYTES:
        raise Blocked("file")
    return data


def _replace_value(lines, entry, value):
    n, match = entry
    start, end = match.span(4)
    lines[n] = lines[n][:start] + value + lines[n][end:]


def _forward(path, before, address, previous):
    raw = before or b""
    lines, entries = _lines(raw)
    new_value = "http://" + address
    if endpoint(new_value).state != "local":
        raise Blocked("proxy")
    newline = "\r\n" if b"\r\n" in raw or b"\n" not in raw else "\n"
    changes = []
    added_break = False
    for key in KEYS:
        entry = entries.get(key)
        if entry:
            old = entry[1][4]
            if old == new_value:
                continue
            _replace_value(lines, entry, new_value)
        else:
            old = None
            if lines and not lines[-1].endswith(("\n", "\r")):
                lines[-1] += newline
                added_break = True
            lines.append(f"{key}={new_value}{newline}")
        changes.append((key, old, new_value))
    if not changes:
        raise Blocked("same")
    after = _encode(raw, lines)
    pair = parse_env(after.decode("utf-8-sig"))
    if not pair.complete or pair.http.address != address or pair.https.address != address:
        raise Blocked("complex")
    journal = json.dumps({
        "version": 1, "created": before is None, "added_break": added_break,
        "changes": changes, "before": digest(raw), "after": digest(after),
    }, sort_keys=True).encode("ascii")
    return Plan(path, False, tuple(changes), previous, journal, before, after)


def _read_journal(backup):
    raw = _regular(backup)
    if not raw or len(raw) > 4096:
        raise Blocked("backup")
    try:
        meta = json.loads(raw)
        if (meta["version"] != 1 or type(meta["added_break"]) is not bool or
                type(meta["created"]) is not bool or
                not all(re.fullmatch("[0-9a-f]{64}", meta[k]) for k in ("before", "after"))):
            raise Blocked("backup")
        changes = meta["changes"]
        if not isinstance(changes, list) or not 1 <= len(changes) <= 2:
            raise Blocked("backup")
        seen = set()
        for key, old, new in changes:
            if key not in KEYS or key in seen or not isinstance(new, str):
                raise Blocked("backup")
            seen.add(key)
            if endpoint(new).state != "local" or new != "http://" + endpoint(new).address:
                raise Blocked("backup")
            if old not in ("", None) and (not isinstance(old, str) or
                    old != old.strip() or endpoint(old).state != "local"):
                raise Blocked("backup")
        if meta["created"] and (seen != set(KEYS) or any(row[1] is not None for row in changes)):
            raise Blocked("backup")
        return raw, meta
    except (ValueError, KeyError, TypeError, RecursionError):
        raise Blocked("backup") from None


def _reverse(path, before, backup):
    if not backup:
        raise Blocked("no_backup")
    if before is None:
        raise Blocked("conflict")
    journal, meta = _read_journal(backup)
    unchanged = digest(before) == meta["after"]
    lines, entries = _lines(before)
    changes = []
    for key, old, written in meta["changes"]:
        entry = entries.get(key)
        if not entry or entry[1][4] != written:
            raise Blocked("conflict")
        if old is None:
            # Don't remove a new comment that someone added on this same line.
            n = entry[0]
            if lines[n].rstrip("\r\n") != f"{key}={written}":
                raise Blocked("conflict")
            lines[n] = ""
        else:
            _replace_value(lines, entry, old)
        changes.append((key, written, old))
    after = _encode(before, lines)
    if unchanged and meta["added_break"]:
        after = after.removesuffix(b"\n").removesuffix(b"\r")
    if unchanged and digest(after) != meta["before"]:
        raise Blocked("backup")
    if meta["created"] and unchanged and after == b"":
        after = None
    return Plan(path, True, tuple(changes), backup, journal, before, after)


def preview(snapshot: Snapshot, undo=False) -> Plan:
    """Construct a reversible operation. No directories or files are created."""
    path = snapshot.path
    if not path:
        raise Blocked("directory")
    _check_home(path)
    previous = last_backup(path)
    before = _regular(path)
    if undo:
        return _reverse(path, before, previous)
    reason = unavailable(snapshot)
    if reason:
        raise Blocked(reason)
    if (before is None) != (snapshot.file.state == "missing"):
        raise Blocked("changed")
    if before is not None:
        try:
            existing = parse_env(before.decode("utf-8-sig"))
        except ValueError:
            raise Blocked("complex") from None
        if existing != snapshot.file.pair:
            raise Blocked("changed")
    return _forward(path, before, snapshot.system.pair.http.address, previous)


def _atomic(path: Path, expected: bytes | None, content: bytes | None):
    """Stage next to the target. Never truncate an existing file in place."""
    if content is None:
        if _regular(path) != expected:
            raise Blocked("changed")
        path.unlink()
        return
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".reconnect-", suffix=".tmp")
    temp = Path(tmp)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        if _regular(path) != expected:
            raise Blocked("changed")
        if expected is None:
            if os.name == "nt":
                temp.rename(path)  # On Windows this refuses an existing target.
            else:
                os.link(temp, path)
        else:
            os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def commit(plan: Plan, detector):
    """Recheck both the detected target and file after the confirmation dialog."""
    current = detector()
    if current.path != plan.path or preview(current, plan.undo) != plan:
        raise Blocked("changed")
    folder = plan.path.parent / BACKUPS
    folder.mkdir(mode=0o700, exist_ok=True)
    _local_dir(folder)
    if plan.undo:
        _atomic(plan.path, plan.before, plan.after)
        try:
            plan.backup.rename(plan.backup.with_suffix(".off"))
        except OSError:
            raise Blocked("archive") from None
    else:
        name = f"fix-{time.time_ns():020d}-{uuid.uuid4().hex[:12]}.bak"
        backup = folder / name
        _atomic(backup, None, plan.journal)
        if _regular(backup) != plan.journal:
            raise Blocked("backup")
        try:
            _atomic(plan.path, plan.before, plan.after)
        except (OSError, Blocked):
            backup.rename(backup.with_suffix(".err"))
            raise
