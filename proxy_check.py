"""Read-only comparison of Windows manual proxy settings and Codex's .env.

Only loopback HTTP proxies are comparable. Unknown values, remote hosts,
credentials and unrelated .env values are never returned to the UI.
"""
from __future__ import annotations

import ipaddress
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

import psutil


KEYS = ("HTTP_PROXY", "HTTPS_PROXY")
INTERNET_SETTINGS = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
MAX_BYTES = 1024 * 1024


@dataclass(frozen=True)
class Endpoint:
    state: str = "unset"
    host: str = ""
    port: int = 0

    @property
    def address(self) -> str:
        if self.state != "local":
            return ""
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"{host}:{self.port}"


@dataclass(frozen=True)
class Pair:
    http: Endpoint = Endpoint()
    https: Endpoint = Endpoint()

    @property
    def complete(self):
        return self.http.state == self.https.state == "local"


@dataclass(frozen=True)
class Settings:
    state: str
    pair: Pair = Pair()


@dataclass(frozen=True)
class Snapshot:
    path: Path | None
    system: Settings
    file: Settings
    listener: str
    process: str = ""
    env_conflict: bool = False

    @property
    def result(self):
        if self.file.state not in ("found", "missing"):
            return "read_error"
        if self.system.state != "manual":
            return self.system.state
        if not self.system.pair.complete:
            return "unsupported"
        if self.file.state == "missing":
            return "missing"
        if self.file.pair == Pair():
            return "unconfigured"
        if not self.file.pair.complete:
            return "review"
        if self.system.pair != self.file.pair:
            return "different"
        if self.env_conflict:
            return "conflict"
        return "match"


def endpoint(value: str) -> Endpoint:
    """Accept host:port or http://host:port, with no auth or URL parameters."""
    value = value.strip()
    if not value:
        return Endpoint("empty")
    if "@" in value:
        return Endpoint("private")
    if "://" in value and not value.lower().startswith("http://"):
        return Endpoint("scheme")
    match = re.fullmatch(
        r"(?:http://)?(\[[0-9a-f:]+\]|[a-z0-9.-]+):([0-9]{1,5})/?",
        value, re.IGNORECASE | re.ASCII,
    )
    if not match:
        return Endpoint("invalid")
    host, port = match[1].lower(), int(match[2])
    if not 1 <= port <= 65535:
        return Endpoint("invalid")
    if host != "localhost":
        try:
            ip = ipaddress.ip_address(host.strip("[]"))
        except ValueError:
            return Endpoint("external")
        if not ip.is_loopback:
            return Endpoint("external")
        host = str(ip)
    return Endpoint("local", host, port)


def parse_system(enabled: bool, server: str, pac: bool = False) -> Settings:
    if not enabled:
        return Settings("pac" if pac else "off")
    # In "https=host:port", https describes the destination protocol.
    # The proxy transport may still be ordinary HTTP.
    server = server.strip().rstrip(";")
    if "=" not in server:
        value = endpoint(server)
        pair = Pair(value, value)
    else:
        parts = {}
        for part in server.split(";"):
            name, sep, address = part.partition("=")
            name = name.strip().lower()
            if not sep or name in parts:
                return Settings("unsupported")
            parts[name] = endpoint(address)
        if not parts.keys() & {"http", "https"}:
            return Settings("unsupported")
        pair = Pair(parts.get("http", Endpoint()), parts.get("https", Endpoint()))
    return Settings("pac" if pac else "manual", pair)


def windows_proxy() -> Settings:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, INTERNET_SETTINGS,
                            0, winreg.KEY_READ) as key:
            def query(name, default):
                try:
                    return winreg.QueryValueEx(key, name)[0]
                except FileNotFoundError:
                    return default

            return parse_system(query("ProxyEnable", 0) == 1,
                                str(query("ProxyServer", "")),
                                bool(query("AutoConfigURL", "")))
    except (ImportError, OSError):
        return Settings("registry_error")


def parse_env(text: str) -> Pair:
    """Parse single-line assignments only. Never evaluate values or load secrets."""
    values = {}
    for line in text.lstrip("\ufeff").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        assignment = re.fullmatch(
            r"\s*(?:export\s+)?([A-Za-z_]\w*)\s*=\s*(.*)", line)
        if not assignment:
            if re.match(r"\s*(?:export\s+)?https?_proxy\b", line, re.I):
                raise ValueError("Unsupported proxy assignment")
            continue
        key, raw = assignment[1].upper(), assignment[2].strip()
        if raw.startswith(("'", '"')):
            # Avoid interpreting lines inside an unrelated multiline string.
            quoted = re.fullmatch(r"""(['"])((?:\\.|(?!\1).)*)\1\s*(?:#.*)?""", raw)
            if not quoted:
                raise ValueError("Unsupported quoted value")
            raw = quoted[2]
        else:
            raw = re.split(r"\s+#", raw, maxsplit=1)[0].strip()
        if key in KEYS:
            values[key] = Endpoint("duplicate") if key in values else endpoint(raw)
    return Pair(*(values.get(key, Endpoint()) for key in KEYS))


def config_path() -> Path | None:
    """A relative or network CODEX_HOME cannot be safely resolved here."""
    try:
        home = os.environ.get("CODEX_HOME", "").strip()
        base = Path(home).expanduser() if home else Path.home() / ".codex"
        if not base.is_absolute() or str(base).startswith(("\\\\", "//")):
            return None
        return base / ".env"
    except (OSError, RuntimeError, ValueError):
        return None


def read_env(path: Path | None) -> Settings:
    if path is None:
        return Settings("path_error")
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode):
            return Settings("not_regular")
        with path.open("rb") as stream:
            data = stream.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            return Settings("large")
        if b"\0" in data:
            return Settings("format")
        return Settings("found", parse_env(data.decode("utf-8-sig")))
    except FileNotFoundError:
        return Settings("missing")
    except PermissionError:
        return Settings("forbidden")
    except ValueError:
        return Settings("format")
    except OSError:
        return Settings("io_error")


def listener_for(target: Endpoint) -> tuple[str, str]:
    """Inspect local TCP listeners passively. A listener does not prove HTTP support."""
    if target.state != "local":
        return "unknown", ""
    hosts = {target.host}
    if target.host == "localhost":
        hosts = {"127.0.0.1", "::1"}
    if any(":" not in host for host in hosts):
        hosts.add("0.0.0.0")
    if "::1" in hosts:
        hosts.add("::")
    try:
        listeners = [c for c in psutil.net_connections(kind="tcp")
                     if c.status == psutil.CONN_LISTEN and c.laddr.port == target.port]
    except (OSError, psutil.Error, RuntimeError):
        return "unknown", ""
    matches = [c for c in listeners if c.laddr.ip in hosts]
    if not matches:
        # A Windows IPv6 wildcard socket may serve both IPv4 and IPv6.
        if any(c.laddr.ip == "::" for c in listeners):
            return "wildcard", ""
        return "not_seen", ""
    pids = {c.pid for c in matches}
    if len(pids) != 1 or not matches[0].pid:
        return "listening", ""
    try:
        name = psutil.Process(matches[0].pid).name()
        return "listening", name if name.isprintable() else ""
    except (OSError, psutil.Error, RuntimeError):
        return "listening", ""


def inspect_config() -> Snapshot:
    path = config_path()
    file = read_env(path)
    system = windows_proxy()
    conflict = any(key in os.environ and endpoint(os.environ[key]) != expected
                   for key, expected in zip(KEYS, (file.pair.http, file.pair.https)))
    if system.state == "manual" and system.pair.complete and system.pair.http == system.pair.https:
        status, name = listener_for(system.pair.http)
    else:
        status, name = "skip", ""
    return Snapshot(path, system, file, status, name, conflict)
