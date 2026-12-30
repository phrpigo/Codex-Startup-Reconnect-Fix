"""Run with python -B -m unittest -v test_proxy_check. Uses temporary data."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import proxy_check as check


ADDR = "127.0.0.1:7897"
FILE = f"HTTP_PROXY=http://{ADDR}\nHTTPS_PROXY=http://{ADDR}\n"


def compare(server=ADDR, data=FILE):
    return check.Snapshot(None, check.parse_system(True, server),
                          check.Settings("found", check.parse_env(data)), "unknown")


class ProxyTests(unittest.TestCase):
    def test_match(self):
        self.assertEqual(compare().result, "match")

    def test_split_rules(self):
        rules = f"HTTPS={ADDR}; HTTP=localhost:8080; socks=127.0.0.1:3000;"
        self.assertEqual(compare(rules).result, "different")
        self.assertEqual(compare(rules, FILE.replace(ADDR, "localhost:8080", 1)).result, "match")

    def test_stale_disabled_proxy(self):
        self.assertEqual(check.parse_system(False, ADDR).state, "off")
        self.assertEqual(check.parse_system(True, ADDR, True).state, "pac")
        self.assertEqual(check.parse_system(False, "", True).state, "pac")

    def test_socks_only(self):
        self.assertEqual(compare("socks=" + ADDR).result, "unsupported")
        self.assertEqual(compare(data=FILE.replace("http://", "socks5://")).result, "review")

    def test_ports(self):
        for port in ("-1", "0", "65536", "7897/junk", "abc", "7897?token=secret"):
            self.assertFalse(check.endpoint("127.0.0.1:" + port).address)
        self.assertEqual(check.endpoint("http://[::1]:65535/").address, "[::1]:65535")

    def test_private_data_is_never_returned(self):
        secret = "DO_NOT_DISPLAY"
        data = f"OPENAI_API_KEY={secret}\nHTTP_PROXY=http://user:{secret}@{ADDR}"
        result = compare("http://user:" + secret + "@" + ADDR, data)
        self.assertNotIn(secret, repr(result))
        self.assertNotIn("proxy.example", repr(compare("proxy.example:3010")))
        self.assertNotEqual(result.result, "match")

    def test_quotes_and_comments(self):
        text = (f"\ufeff# comment\r\n export http_proxy = 'http://{ADDR}' # current\r\n"
                f'HTTPS_PROXY = "http://{ADDR}/"\r\nOTHER_VAR="a#b"')
        self.assertEqual(compare(data=text).result, "match")

    def test_ambiguous(self):
        for data in (FILE + "http_proxy=\n", "HTTPS_PROXY=" + ADDR,
                     "HTTP_PROXY=$HOST:7897", "HTTP_PROXY="):
            self.assertEqual(compare(data=data).result, "review")
        self.assertEqual(compare(data="# " + FILE.splitlines()[0]).result, "unconfigured")

    def test_missing_or_unreadable(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / ".env"
            self.assertEqual(check.read_env(path).state, "missing")
            self.assertFalse(path.exists())
            self.assertEqual(check.read_env(Path(folder)).state, "not_regular")
            for bad in (b"\xff", b"\0", b'OTHER="a\nHTTP_PROXY=127.0.0.1:7897\nb"'):
                path.write_bytes(bad)
                self.assertEqual(check.read_env(path).state, "format")
            with patch.object(Path, "open", side_effect=PermissionError):
                self.assertEqual(check.read_env(path).state, "forbidden")

    def test_codex_home_and_refresh_without_writes(self):
        with TemporaryDirectory() as folder, patch.dict(
            check.os.environ, {"CODEX_HOME": folder,
                               "HTTP_PROXY": "http://localhost:7890"}, clear=True
        ), patch.object(check, "windows_proxy", return_value=check.parse_system(True, ADDR)), \
                patch.object(check, "listener_for", return_value=("unknown", "")):
            path = Path(folder) / ".env"
            self.assertEqual(check.inspect_config().result, "missing")
            path.write_bytes(FILE.encode())
            before = path.stat().st_mtime_ns
            self.assertEqual(check.inspect_config().result, "conflict")
            del check.os.environ["HTTP_PROXY"]
            self.assertEqual(check.inspect_config().result, "match")
            self.assertEqual(path.stat().st_mtime_ns, before)
            self.assertEqual(path.read_bytes(), FILE.encode())
            path.write_bytes(FILE.replace("7897", "7890").encode())
            self.assertEqual(check.inspect_config().result, "different")
            self.assertEqual(list(Path(folder).iterdir()), [path])

    def test_default_directory(self):
        with patch.dict(check.os.environ, {"CODEX_HOME": ""}):
            self.assertEqual(check.config_path(), Path.home() / ".codex" / ".env")
        for unsafe in ("relative", r"\\server\share"):
            with patch.dict(check.os.environ, {"CODEX_HOME": unsafe}):
                self.assertIsNone(check.config_path())

    def test_listener(self):
        target = check.endpoint(ADDR)
        conn = SimpleNamespace(status="LISTEN", laddr=SimpleNamespace(ip="0.0.0.0", port=7897), pid=42)
        with patch.object(check.psutil, "net_connections", return_value=[conn]), \
                patch.object(check.psutil, "Process") as proc:
            proc.return_value.name.return_value = "test.exe"
            self.assertEqual(check.listener_for(target), ("listening", "test.exe"))
            conn.laddr.ip = "::"
            self.assertEqual(check.listener_for(target)[0], "wildcard")
            conn.laddr.port = 8888
            self.assertEqual(check.listener_for(target)[0], "not_seen")
        with patch.object(check.psutil, "net_connections", side_effect=RuntimeError):
            self.assertEqual(check.listener_for(target), ("unknown", ""))


if __name__ == "__main__":
    unittest.main()
