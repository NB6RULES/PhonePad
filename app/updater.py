# SPDX-License-Identifier: GPL-3.0-or-later
"""Finds a newer PhonePad on GitHub and, once the user says so, downloads and installs it.

The download must come from this project's GitHub releases and match the SHA-256 that
GitHub publishes for it. The download is the normal installer, which swaps the files after PhonePad closes.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

log = logging.getLogger("phonepad.update")

REPO = "NB6RULES/PhonePad"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES = f"https://github.com/{REPO}/releases/latest"
DOWNLOADS = f"https://github.com/{REPO}/releases/download/"
ASSET = "PhonePad-Setup.exe"
MAX_BYTES = 400_000_000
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
        return {"version": version, "url": url, "sha256": digest.removeprefix("sha256:"), "size": int(asset.get("size") or 0)}
    raise UpdateError("the release has no download yet")


def _open(url: str):
    request = urllib.request.Request(url, headers={"User-Agent": f"PhonePad/{VERSION}"})
    return urllib.request.urlopen(request, timeout=30)


def save_checked(source, size: int, sha256: str, target: Path, progress=lambda percent: None) -> None:
    """Copy ``source`` to ``target``, keeping it only when it matches the published checksum."""
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(".part")
    seen, digest, told = 0, hashlib.sha256(), -1
    try:
        with open(part, "wb") as out:
            while block := source.read(1 << 18):
                seen += len(block)
                if seen > MAX_BYTES:
                    raise UpdateError("the download is too large")
                digest.update(block)
                out.write(block)
                percent = min(99, seen * 100 // size) if size else 0
                if percent != told:
                    told = percent
                    progress(percent)
        if digest.hexdigest() != sha256:
            raise UpdateError("the download is damaged")
        part.replace(target)
    finally:
        part.unlink(missing_ok=True)


def can_install() -> bool:
    """Only the installed app updates itself. A copy run from source is left alone."""
    return sys.platform == "win32" and bool(getattr(sys, "frozen", False))


def install_after_exit(setup: Path) -> None:
    """Run the new installer. It waits for PhonePad to close, then opens the new version."""
    subprocess.Popen([str(setup), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-", "/RELAUNCH=1"])


class Updater(QObject):
    found = Signal(str)  # a newer version
    nothing = Signal(str)  # answer to a check the user asked for
    failed = Signal(str)
    ready = Signal()  # downloaded and checked; close PhonePad to install

    progress = Signal(int)

    def __init__(self, folder: Path) -> None:
        super().__init__()
        self.folder = folder / "updates"
        self.setup: Path | None = None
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

    @staticmethod
    def _latest() -> dict:
        with _open(LATEST) as response:
            return json.loads(response.read(2_000_000))

    def _check(self, asked: bool) -> None:
        try:
            self.offer = read_release(self._latest())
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
            for old in self.folder.glob("PhonePad-Setup*"):
                old.unlink(missing_ok=True)
            target = self.folder / f"PhonePad-Setup-{offer['version']}.exe"
            with _open(offer["url"]) as response:
                save_checked(response, offer["size"], offer["sha256"], target, self.progress.emit)
            self.setup = target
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
