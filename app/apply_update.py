# SPDX-License-Identifier: GPL-3.0-or-later
"""Swaps in a downloaded update, starts it, and puts the old version back if it won't run.

Runs on its own after PhonePad closes, and uses nothing but Python itself.
"""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
STAGED = HERE / "update"
BACKUP = HERE / "previous"
SETTLE_SECONDS = 10


def wait_for_exit(pid: int, seconds: float = 30) -> bool:
    if os.name == "nt":
        import ctypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = ctypes.c_void_p
        handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if not handle:
            return True
        try:
            return kernel.WaitForSingleObject(ctypes.c_void_p(handle), int(seconds * 1000)) == 0
        finally:
            kernel.CloseHandle(ctypes.c_void_p(handle))
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            os.kill(pid, 0)
        except OSError:
            return True
        time.sleep(0.1)
    return False


def install_parts() -> bool:
    print("Updating PhonePad. This can take a few minutes; it opens by itself when done.", flush=True)
    done = subprocess.run([
        sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--only-binary=:all:",
        "-r", str(HERE / "requirements.txt"),
    ])
    return done.returncode == 0


def start(note: str) -> subprocess.Popen:
    python = Path(sys.executable)
    windowed = python.with_name("pythonw.exe")
    return subprocess.Popen([str(windowed if windowed.exists() else python), str(HERE / "app.py"), note], cwd=HERE)


def copy_all(source: Path) -> None:
    for item in source.iterdir():
        if item.is_file():
            shutil.copy2(item, HERE / item.name)


def main() -> int:
    if not wait_for_exit(int(sys.argv[1])) or not STAGED.is_dir():
        return 1
    new_parts = (STAGED / "requirements.txt").read_bytes() != (HERE / "requirements.txt").read_bytes()
    shutil.rmtree(BACKUP, ignore_errors=True)
    BACKUP.mkdir()
    for item in HERE.iterdir():
        if item.is_file():
            shutil.copy2(item, BACKUP / item.name)
    works = False
    try:
        copy_all(STAGED)
        if not new_parts or install_parts():
            app = start("--updated")
            try:
                works = app.wait(SETTLE_SECONDS) == 0  # closed normally already
            except subprocess.TimeoutExpired:
                works = True  # still running
    except OSError as error:
        print(error, flush=True)
    shutil.rmtree(STAGED, ignore_errors=True)
    if not works:
        copy_all(BACKUP)
        if new_parts:
            install_parts()
        start("--update-failed")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
