# SPDX-License-Identifier: GPL-3.0-or-later
"""Finds a newer PhonePad on GitHub and, once the user says so, downloads and installs it.

The download must come from this project's GitHub releases and match the SHA-256 that
GitHub publishes for it. The swap itself is done by apply_update.py after PhonePad closes.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

from PySide6.QtCore import QObject, QTimer, Signal

log = logging.getLogger("phonepad.update")

REPO = "NB6RULES/PhonePad"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES = f"https://github.com/{REPO}/releases/latest"
DOWNLOADS = f"https://github.com/{REPO}/releases/download/"
ASSET = "PhonePad.zip"
INSIDE = "PhonePad/app/"
MAX_BYTES = 30_000_000
CHECK_EVERY_MS = 6 * 60 * 60 * 1000

HERE = Path(__file__).resolve().parent
VERSION = (HERE / "VERSION").read_text(encoding="ascii").strip()


class UpdateError(RuntimeError):
    pass


def as_numbers(version: str) -> tuple[int, ...]:
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", version.strip())
    if not match:
        raise UpdateError(f"odd version: {version!r}")
    return tuple(int(part) for part in match.groups())


def read_release(release: dict, current: str = VERSION) -> dict | None:
    """The update a GitHub release offers, or None when it is not newer."""
    version = str(release.get("tag_name", "")).removeprefix("v")
    if as_numbers(version) <= as_numbers(current):
        return None
    for asset in release.get("assets", []):
        if asset.get("name") != ASSET:
            continue
        url, digest = str(asset.get("browser_download_url", "")), str(asset.get("digest") or "")
        if not url.lower().startswith(DOWNLOADS.lower()):
            raise UpdateError("the download is not from PhonePad's releases")
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            raise UpdateError("GitHub gave no checksum for the download")
        return {"version": version, "url": url, "sha256": digest.removeprefix("sha256:")}
    raise UpdateError("the release has no download yet")


def _get(url: str, limit: int) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": f"PhonePad/{VERSION}"})
    with urllib.request.urlopen(request, timeout=30) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise UpdateError("the download is too large")
    return data


def unpack(data: bytes, sha256: str, version: str, staged: Path) -> None:
    """Check the download and lay out its app files in ``staged``."""
    import io

    if hashlib.sha256(data).hexdigest() != sha256:
        raise UpdateError("the download is damaged")
    shutil.rmtree(staged, ignore_errors=True)
    staged.mkdir(parents=True)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for info in archive.infolist():
            if info.is_dir() or not info.filename.startswith(INSIDE):
                continue
            name = info.filename.removeprefix(INSIDE)
            # The app is one flat folder: anything else in there is a mistake or an attack.
            if name != PurePosixPath(name).name or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", name):
                raise UpdateError(f"unexpected file: {name}")
            if info.file_size > MAX_BYTES:
                raise UpdateError("a file is too large")
            (staged / name).write_bytes(archive.read(info))
    for needed in ("app.py", "apply_update.py", "requirements.txt", "VERSION"):
        if not (staged / needed).is_file():
            raise UpdateError(f"the download has no {needed}")
    if (staged / "VERSION").read_text(encoding="ascii").strip() != version:
        raise UpdateError("the download is a different version")


def can_install() -> bool:
    """Only the installed copy updates itself. A copy run from source is left alone."""
    return Path(sys.prefix).resolve() == HERE / "venv"


class Updater(QObject):
    found = Signal(str)  # a newer version
    nothing = Signal(str)  # answer to a check the user asked for
    failed = Signal(str)
    ready = Signal()  # downloaded and checked; close PhonePad to install

    def __init__(self) -> None:
        super().__init__()
        self.offer: dict | None = None
        self._busy = threading.Lock()
        self._timer = QTimer(self, interval=CHECK_EVERY_MS)
        self._timer.timeout.connect(self.check)

    def start(self) -> None:
        self._timer.start()
        QTimer.singleShot(3000, self.check)

    def check(self, asked: bool = False) -> None:
        self._in_background(self._check, asked)

    def download(self) -> None:
        self._in_background(self._download)

    def _in_background(self, work, *args) -> None:
        def run() -> None:
            if not self._busy.acquire(blocking=False):
                return
            try:
                work(*args)
            finally:
                self._busy.release()

        threading.Thread(target=run, name="update", daemon=True).start()

    def _check(self, asked: bool) -> None:
        try:
            self.offer = read_release(json.loads(_get(LATEST, 2_000_000)))
        except Exception as error:
            log.info("update check failed: %s", error)
            if asked:
                self.nothing.emit("Couldn't check for updates")
            return
        if self.offer:
            self.found.emit(self.offer["version"])
        elif asked:
            self.nothing.emit(f"PhonePad {VERSION} is the newest")

    def _download(self) -> None:
        offer = self.offer
        if offer is None:
            return
        try:
            data = _get(offer["url"], MAX_BYTES)
            unpack(data, offer["sha256"], offer["version"], HERE / "update")
        except Exception as error:
            log.warning("update failed", exc_info=True)
            self.failed.emit(str(error) if isinstance(error, UpdateError) else "Check your internet connection")
            return
        self.ready.emit()


def install_after_exit() -> None:
    """Start the helper that swaps the files once this process has gone."""
    python = Path(sys.prefix) / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    same = (HERE / "requirements.txt").read_bytes() == (HERE / "update/requirements.txt").read_bytes()
    flags = 0
    if os.name == "nt":
        # New parts take a minute to download, so show a window then.
        flags = subprocess.CREATE_NO_WINDOW if same else subprocess.CREATE_NEW_CONSOLE
    subprocess.Popen([str(python), str(HERE / "apply_update.py"), str(os.getpid())], cwd=HERE, creationflags=flags)
