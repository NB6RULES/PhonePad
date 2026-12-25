# SPDX-License-Identifier: GPL-3.0-or-later
"""Commands from a file, so Claude can work the phone without taking over the PC's screen.

Off until the user turns it on. While it is on, one command line written to ``command.txt`` runs as if it
were typed into the command bar. ``result.txt`` then says how it went and ``screen.jpg`` shows the phone.

    #7 open App Store; wait 2      ->   #7 Done

The number is optional and comes back with the answer. The line must end with a line break, so a
half-written file never runs. ``look`` only takes a picture. Nothing listens on the network.
"""

from __future__ import annotations

import contextlib
import logging
import re
from pathlib import Path

from PySide6.QtCore import QObject, QTimer

log = logging.getLogger("phonepad.remote")

MAX_BYTES = 4000
SETTLE_MS = 700  # the phone finishes its animation before the picture is taken


class Remote(QObject):
    def __init__(self, folder: Path, start, shot) -> None:
        """``start(line)`` runs a line and returns why it can't, or nothing. ``shot()`` is the picture shown."""
        super().__init__()
        self.folder = folder
        self._start = start
        self._shot = shot
        self._tag: str | None = None  # the command being run
        self._ending = False
        self._timer = QTimer(self, interval=250)
        self._timer.timeout.connect(self._look)

    @property
    def on(self) -> bool:
        return self._timer.isActive()

    def turn(self, on: bool) -> None:
        self._timer.stop()
        self._tag, self._ending = None, False
        for name in ("command.txt", "result.txt", "result.tmp", "screen.jpg"):  # never run a line left from before
            with contextlib.suppress(OSError):
                (self.folder / name).unlink(missing_ok=True)
        if on:
            self.folder.mkdir(parents=True, exist_ok=True)
            self._timer.start()

    def _look(self) -> None:
        path = self.folder / "command.txt"
        if self._tag is not None:
            return
        try:
            if path.stat().st_size > MAX_BYTES:
                path.unlink()
                self._answer("", "Nothing ran: the command is too long")
                return
            text = path.read_text(encoding="utf-8-sig")
            if not text.endswith("\n"):
                return
            path.unlink()
        except FileNotFoundError:
            return
        except (OSError, UnicodeDecodeError):
            log.warning("could not read the command", exc_info=True)
            return
        found = re.fullmatch(r"(?:#(\w{1,20})\s+)?([^\r\n]*)", text.strip())
        if found is None:
            self._answer("", "Nothing ran: write one line")
            return
        self._tag, line = found[1] or "", found[2].strip()
        log.info("command #%s", self._tag)
        if line.lower() == "look":
            self.finished("Done")
            return
        problem = self._start(line)
        if problem:
            self.finished(problem)

    def finished(self, outcome: str) -> None:
        """The line that was running has ended."""
        if self._tag is None or self._ending or not self.on:
            return
        self._ending = True
        tag = self._tag
        QTimer.singleShot(SETTLE_MS, self, lambda: self._answer(tag, outcome))

    def _answer(self, tag: str, outcome: str) -> None:
        if not self.on:
            return
        self._tag, self._ending = None, False
        try:
            picture = self._shot()
            if picture is None:
                (self.folder / "screen.jpg").unlink(missing_ok=True)
            else:
                picture.save(str(self.folder / "screen.jpg"), "JPG", 82)
            # The answer goes last and all at once: when it is there, the picture is too.
            part = self.folder / "result.tmp"
            part.write_text(f"#{tag} {outcome}\n" if tag else f"{outcome}\n", encoding="utf-8")
            part.replace(self.folder / "result.txt")
        except OSError:
            log.warning("could not write the result", exc_info=True)
