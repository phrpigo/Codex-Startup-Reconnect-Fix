"""Build and smoke-test a portable Windows x64 executable using the current venv."""
from pathlib import Path
import os
import subprocess
import sys


def main():
    if sys.platform != "win32" or sys.maxsize < 2**32:
        raise SystemExit("Run with 64-bit Python on Windows.")
    root = Path(__file__).resolve().parent
    name = "Codex-Reconnect-Fix"
    build = root / "build"
    env = os.environ.copy()
    env["PYINSTALLER_CONFIG_DIR"] = str(build / "cache")
    for key in ("PYTHONHOME", "PYTHONPATH"):
        env.pop(key, None)
    subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", "."],
                   cwd=root, env=env, check=True)
    subprocess.run([
        sys.executable, "-B", "-m", "PyInstaller", "--onefile", "--windowed",
        "--noupx", "--name", name, "--icon", str(root / "reconnect.ico"),
        "--collect-data", "customtkinter", "--add-data", str(root / "reconnect.ico") + ";.",
        "--specpath", str(build), "--workpath", str(build / "tmp"),
        "--distpath", str(root / "dist"), "--log-level", "WARN", "main.py",
    ], cwd=root, env=env, check=True)
    exe = root / "dist" / (name + ".exe")
    subprocess.run([str(exe), "--self-test"], cwd=exe.parent, env=env, check=True, timeout=90)
    print(f"Build and smoke test passed: {exe}")


if __name__ == "__main__":
    main()
