# SPDX-License-Identifier: GPL-3.0-or-later
"""A pretend phone, for trying the window without a phone: app.py --demo"""

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter

from engine import Engine, unrotate


class DemoEngine(Engine):
    def __init__(self, live: bool = True) -> None:
        super().__init__("wifi", kind="iphone")
        self.log: list[tuple] = []
        self.marks: list[tuple[float, float]] = []
        self._begin = live

    def start(self) -> None:
        if self._begin:
            QTimer.singleShot(0, self.draw)

    def stop(self) -> None:
        pass

    def touch(self, kind, u, v, rotation) -> None:
        x, y = unrotate(u, v, rotation)
        self.log.append((kind, x, y))
        self.marks.append((x, y))
        self.draw()

    def key(self, usages) -> None:
        self.log.append(("key", usages))

    def button(self, name) -> None:
        self.log.append(("button", name))

    def run(self, steps, rotation, from_file=False) -> None:
        self.log.append(("steps", steps, rotation))
        self.told.emit("Done")
        if from_file:
            self.ran.emit("Done")

    def draw(self) -> None:
        w, h = 440, 956
        image = QImage(w, h, QImage.Format_RGB32)
        image.fill(QColor("#203a43"))
        p = QPainter(image)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        for i in range(24):
            p.setBrush(QColor.fromHsv((i * 37) % 360, 120, 215))
            p.drawRoundedRect(QRectF(34 + (i % 4) * 98, 110 + (i // 4) * 116, 74, 74), 18, 18)
        p.setBrush(QColor("#ffffff"))
        for x, y in self.marks[-40:]:
            p.drawEllipse(QPointF(x * w, y * h), 9, 9)
        p.end()
        self.latest = (bytes(image.constBits()), w, h, (1.0, 1.0), 0)
        self.state.emit("live", "")
        self.picture.emit()
