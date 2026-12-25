# SPDX-License-Identifier: GPL-3.0-or-later
"""PhonePad: a phone-shaped window that shows and controls your iPhone or Android phone."""

from __future__ import annotations

import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from PySide6.QtCore import QByteArray, QPoint, QPointF, QRectF, QSettings, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QActionGroup, QColor, QFont, QIcon, QImage, QPainter, QDesktopServices, QPainterPath, QPen, QPixmap, QTransform
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QToolButton, QWidget

from commands import HELP, CommandError, parse
from engine import Engine
from network import allow_in_firewall, ask_for_firewall
from remote import Remote
from updater import RELEASES, VERSION, Updater, can_install, install_after_exit

NAME = "PhonePad"
DATA = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local/share") / NAME
APPLE_DEVICES = "ms-windows-store://pdp/?ProductId=9NP83LWLPZ9K"
DEFAULT_ASPECT = 1320 / 2868
SIZES = {"Small": 640, "Medium": 780, "Large": 920}

INK = QColor("#f2f2f4")
DIM = QColor("#a3a3ab")
BODY = QColor("#17181b")
EDGE = QColor("#4b4d55")
ACCENT = "#ffb340"

ICONS = {
    "home": '<path d="M4 11.5 12 4.5l8 7M6.5 10v9h11v-9"/>',
    "back": '<path d="M14.500 6 8.500 12l6 6"/>',
    "apps": '<rect x="4" y="7" width="11" height="13" rx="2.5"/><path d="M9 4h8.5A2.5 2.5 0 0 1 20 6.500V16"/>',
    "rotate": '<path d="M19.500 12a7.500 7.500 0 1 1-2.300-5.400M19.500 3.500v4h-4"/>',
    "lock": '<rect x="5.500" y="11" width="13" height="9" rx="2.200"/><path d="M8.500 11V8a3.500 3.500 0 0 1 7 0v3"/>',
    "volume-down": '<path d="M4 9.500v5h3.500L12 18.500v-13L7.500 9.500zM16 12h5"/>',
    "volume-up": '<path d="M4 9.500v5h3.500L12 18.500v-13L7.500 9.500zM16 12h5M18.500 9.500v5"/>',
    "mute": '<path d="M4 9.500v5h3.500L12 18.500v-13L7.500 9.500zM16.500 9.800l4.500 4.500M21 9.800l-4.500 4.500"/>',
    "menu": '<path d="M5 8h14M5 12h14M5 16h14"/>',
    "minimise": '<path d="M6 16h12"/>',
    "close": '<path d="M7 7l10 10M17 7 7 17"/>',
}


def icon(name: str, size: int = 22, colour: str = "#f2f2f4") -> QIcon:
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{colour}" '
        f'stroke-width="1.700" stroke-linecap="round" stroke-linejoin="round">{ICONS[name]}</svg>'
    )
    pixmap = QPixmap(size * 3, size * 3)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(QByteArray(svg.encode())).render(painter)
    painter.end()
    return QIcon(pixmap)


def qr_picture(text: str) -> QImage:
    """One pixel per module, with the quiet border scanners need."""
    import segno

    rows = [bytes(row) for row in segno.make(text, micro=False, error="m").matrix_iter(border=3)]
    picture = QImage(len(rows), len(rows), QImage.Format_RGB32)
    for y, row in enumerate(rows):
        for x, dark in enumerate(row):
            picture.setPixelColor(x, y, QColor("#101114" if dark else "#ffffff"))
    return picture


def app_icon() -> QIcon:
    pixmap = QPixmap(256, 256)
    pixmap.fill(Qt.transparent)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(EDGE, 10))
    p.setBrush(BODY)
    p.drawRoundedRect(QRectF(66, 14, 124, 228), 34, 34)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(ACCENT))
    p.drawEllipse(QPointF(128, 134), 25, 25)
    p.end()
    return QIcon(pixmap)


# ----- keyboard ---------------------------------------------------------------

LEFT_CTRL, LEFT_SHIFT, LEFT_ALT, LEFT_GUI = 0xE0, 0xE1, 0xE2, 0xE3
SPECIAL_KEYS = {
    Qt.Key_Return: 0x28, Qt.Key_Enter: 0x28, Qt.Key_Escape: 0x29, Qt.Key_Backspace: 0x2A,
    Qt.Key_Tab: 0x2B, Qt.Key_Backtab: 0x2B, Qt.Key_Space: 0x2C, Qt.Key_Delete: 0x4C,
    Qt.Key_Right: 0x4F, Qt.Key_Left: 0x50, Qt.Key_Down: 0x51, Qt.Key_Up: 0x52,
    Qt.Key_Home: 0x4A, Qt.Key_End: 0x4D, Qt.Key_PageUp: 0x4B, Qt.Key_PageDown: 0x4E,
}


def usage_for_character(ch: str) -> tuple[int, bool] | None:
    """HID usage and whether Shift is held, on a US layout."""
    if "a" <= ch <= "z":
        return 0x04 + ord(ch) - ord("a"), False
    if "A" <= ch <= "Z":
        return 0x04 + ord(ch) - ord("A"), True
    plain, shifted = "1234567890\n\x1b\b\t -=[]\\\x00;'`,./", '!@#$%^&*()\x00\x00\x00\x00\x00_+{}|\x00:"~<>?'
    if ch != "\x00":
        for table, shift in ((plain, False), (shifted, True)):
            if ch in table:
                return 0x1E + table.index(ch), shift
    return None


def usages_for_key(key: int, text: str, modifiers) -> list[int] | None:
    """The keys to press on the phone. Ctrl on the PC acts as Command, as iPhone shortcuts expect."""
    held = []
    ctrl = bool(modifiers & Qt.ControlModifier)
    alt = bool(modifiers & Qt.AltModifier)
    if ctrl and alt and text and text.isprintable():
        ctrl = alt = False  # AltGr
    if ctrl:
        held.append(LEFT_GUI)
    if alt:
        held.append(LEFT_ALT)
    if key in SPECIAL_KEYS:
        if modifiers & Qt.ShiftModifier or key == Qt.Key_Backtab:
            held.append(LEFT_SHIFT)
        return [*held, SPECIAL_KEYS[key]]
    ch = text
    if ctrl or alt:
        ch = chr(key).lower() if 0x20 <= key < 0x7F else ""
        if modifiers & Qt.ShiftModifier:
            held.append(LEFT_SHIFT)
    found = usage_for_character(ch) if len(ch) == 1 else None
    if found is None:
        return None
    usage, shift = found
    if shift and LEFT_SHIFT not in held:
        held.append(LEFT_SHIFT)
    return [*held, usage]


# ----- the phone's screen -----------------------------------------------------


class Screen(QWidget):
    """Shows the picture. A press here is a finger on the phone; the PC's cursor stays free."""

    def __init__(self, window: "Phone") -> None:
        super().__init__(window)
        self.phone = window
        self.image: QImage | None = None
        self.rotation = 0
        self.setAccessibleName("Phone screen")
        self.setFocusPolicy(Qt.StrongFocus)
        self._pressed = False
        self._wheel: QPointF | None = None
        self._wheel_end = QTimer(self, singleShot=True, interval=110)
        self._wheel_end.timeout.connect(self._lift_wheel)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        radius = self.phone.screen_radius
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), radius, radius)
        p.fillPath(path, QColor("#08090a"))
        if self.image is None or not self.phone.live:
            return
        p.setClipPath(path)
        w, h = self.width(), self.height()
        p.translate(w / 2, h / 2)
        p.rotate(self.rotation)
        if self.rotation % 180:
            w, h = h, w
        p.drawImage(QRectF(-w / 2, -h / 2, w, h), self.image)

    def _at(self, pos: QPointF) -> tuple[float, float]:
        u = pos.x() / max(1, self.width())
        v = pos.y() / max(1, self.height())
        return min(1.0, max(0.0, u)), min(1.0, max(0.0, v))

    def _touch(self, kind: str, pos: QPointF) -> None:
        if self.phone.live:
            self.phone.engine.touch(kind, *self._at(pos), self.rotation)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.RightButton:
            self.phone.open_menu(event.globalPosition().toPoint())
        elif event.button() == Qt.LeftButton and self.phone.live:
            self._lift_wheel()
            self._pressed = True
            self._touch("down", event.position())

    def mouseMoveEvent(self, event) -> None:
        if self._pressed:
            self._touch("move", event.position())

    def mouseReleaseEvent(self, event) -> None:
        if self._pressed and event.button() == Qt.LeftButton:
            self._pressed = False
            self._touch("up", event.position())

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.ControlModifier:
            self.phone.resize_by(1 if event.angleDelta().y() > 0 else -1)
            return
        if self._pressed or not self.phone.live:
            return
        step = QPointF(event.angleDelta().x(), event.angleDelta().y()) * 0.55
        if self._wheel is None:
            self._wheel = event.position()
            self._touch("down", self._wheel)
        moved = self._wheel + step
        inside = self.rect().adjusted(8, 40, -8, -40)
        if inside.contains(moved.toPoint()):
            self._wheel = moved
            self._touch("move", moved)
        else:
            self._lift_wheel()
        self._wheel_end.start()

    def _lift_wheel(self) -> None:
        self._wheel_end.stop()
        if self._wheel is not None:
            self._touch("up", self._wheel)
            self._wheel = None


class Card(QWidget):
    """What the screen says when there is no picture: how to pair, what went wrong."""

    def __init__(self, window: "Phone") -> None:
        super().__init__(window)
        self.phone = window
        self.title = self.body = self.code = ""
        self.qr: QImage | None = None
        self.main = QPushButton(self)
        self.other = QPushButton(self)
        self.main.setFocusPolicy(Qt.NoFocus)
        self.other.setFocusPolicy(Qt.NoFocus)
        self.main.setStyleSheet(
            f"QPushButton{{background:{ACCENT};color:#1b1200;border:0;border-radius:20px;font:600 14px 'Segoe UI';}}"
            "QPushButton:hover{background:#ffc266;}"
        )
        self.quiet_style = (
            "QPushButton{background:transparent;color:#c9c9d0;border:0;font:13px 'Segoe UI';}"
            "QPushButton:hover{color:#ffffff;}"
        )
        self._actions = [None, None]
        self.main.clicked.connect(lambda: self._actions[0] and self._actions[0]())
        self.other.clicked.connect(lambda: self._actions[1] and self._actions[1]())

    def show_card(self, title: str, body: str, main=None, other=None, code: str = "", qr=None,
                  equal: bool = False) -> None:
        """``equal`` gives both buttons the same weight, for a plain choice of two."""
        self.title, self.body, self.code, self.qr, self.equal = title, body, code, qr, equal
        self.other.setStyleSheet(self.main.styleSheet() if equal else self.quiet_style)
        for index, (button, spec) in enumerate(((self.main, main), (self.other, other))):
            button.setVisible(spec is not None)
            self._actions[index] = spec[1] if spec else None
            if spec:
                button.setText(spec[0])
                button.setAccessibleName(spec[0])
        self.setAccessibleName(f"{title}. {body} {code}".strip())
        self._place()
        self.show()
        self.raise_()
        self.update()

    def _place(self) -> None:
        w, h = self.width(), self.height()
        self.main.setGeometry(28, h - 128, w - 56, 40)
        self.other.setGeometry(28, h - 80, w - 56, 40 if getattr(self, "equal", False) else 32)

    def resizeEvent(self, _event) -> None:
        self._place()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.RightButton:
            self.phone.open_menu(event.globalPosition().toPoint())
        else:
            self.phone.windowHandle().startSystemMove()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.TextAntialiasing)
        x, w = 28, self.width() - 56
        y = round(self.height() * (0.09 if self.qr else 0.2))
        p.setPen(INK)
        p.setFont(self._font(20, QFont.DemiBold))
        box = p.boundingRect(x, y, w, 400, Qt.TextWordWrap, self.title)
        p.drawText(x, y, w, 400, Qt.TextWordWrap, self.title)
        y += box.height() + 12
        if self.code:
            p.setPen(QColor(ACCENT))
            p.setFont(self._font(40, QFont.DemiBold))
            shown = f"{self.code[:3]} {self.code[3:]}"
            p.drawText(x, y, w, 60, Qt.AlignLeft | Qt.AlignVCenter, shown)
            y += 72
        if self.qr:
            side = self.qr.width() * max(3, min(w, round(self.height() * 0.32)) // self.qr.width())
            p.drawImage(QRectF(x, y, side, side), self.qr)
            y += side + 16
        p.setPen(DIM)
        p.setFont(self._font(14))
        p.drawText(x, y, w, self.height() - y - 140, Qt.TextWordWrap, self.body)

    @staticmethod
    def _font(pixels: int, weight=QFont.Normal) -> QFont:
        font = QFont("Segoe UI")
        font.setPixelSize(pixels)
        font.setWeight(weight)
        return font


class Banner(QWidget):
    """Offers a new version. Nothing is downloaded until the user presses Update."""

    def __init__(self, window: "Phone") -> None:
        super().__init__(window)
        self.setObjectName("banner")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet(
            f"#banner{{background:#2a2b31;border:1px solid {ACCENT};border-radius:20px;}}"
            "QLabel{color:#f2f2f4;font:13px 'Segoe UI';}"
            "QPushButton{background:transparent;border:0;color:#c9c9d0;font:13px 'Segoe UI';padding:4px 6px;}"
            f"QPushButton#go{{color:{ACCENT};font-weight:600;}}QPushButton:hover{{color:#ffffff;}}"
        )
        row = QHBoxLayout(self)
        row.setContentsMargins(16, 0, 8, 0)
        row.setSpacing(2)
        self.label = QLabel()
        self.go = QPushButton("Update", objectName="go")
        self.later = QPushButton("Later")
        self.later.clicked.connect(self.hide)
        for button in (self.go, self.later):
            button.setFocusPolicy(Qt.NoFocus)
        row.addWidget(self.label, 1)
        row.addWidget(self.go)
        row.addWidget(self.later)
        self.hide()

    def say(self, text: str, choice: bool) -> None:
        self.label.setText(text)
        self.go.setVisible(choice)
        self.later.setVisible(choice)
        self.show()
        self.raise_()


# ----- the phone-shaped window ------------------------------------------------


class Phone(QWidget):
    STRIP = 46
    GAP = 10
    SIDE = 9  # room beside the body for the side buttons

    def __init__(self, engine: Engine, settings: QSettings) -> None:
        super().__init__(None, Qt.Window | Qt.FramelessWindowHint)
        self.engine = engine
        self.settings = settings
        self.live = False
        self.turn = 0  # extra turn chosen with the rotate button
        self.reported = 0  # turn the phone asks for
        self.wide = False  # the picture itself is sideways, as Android sends it
        self.aspect = DEFAULT_ASPECT
        self.long_side = int(settings.value("height", SIZES["Medium"]))
        self.screen_radius = 50
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle(NAME)
        self.setWindowIcon(app_icon())
        if settings.value("on_top", "false") == "true":
            self.setWindowFlag(Qt.WindowStaysOnTopHint, True)

        self.screen_view = Screen(self)
        self.card = Card(self)
        self.side = {}
        for name, tip in (
            ("mute", "Mute"), ("volume-up", "Volume up"), ("volume-down", "Volume down"), ("lock", "Lock"),
        ):
            button = QPushButton(self)
            button.setToolTip(tip)
            button.setAccessibleName(f"Side button: {tip}")
            button.setFocusPolicy(Qt.NoFocus)
            button.setCursor(Qt.PointingHandCursor)
            button.setStyleSheet(
                "QPushButton{background:#3b3d44;border:1px solid #5a5c66;border-radius:3px;}"
                "QPushButton:hover{background:#6b6e79;}QPushButton:pressed{background:#ffb340;}"
            )
            button.clicked.connect(lambda _=False, n=name: self.engine.button(n))
            self.side[name] = button
        self._build_strip()
        self._build_bar()
        engine.told.connect(self.tell)
        self.remote = Remote(DATA / "remote", self.run_line, self.shown)
        engine.ran.connect(self.remote.finished)
        self.updater = Updater(DATA)
        self.not_found = QTimer(self, singleShot=True, interval=12_000)
        self.not_found.timeout.connect(self.offer_firewall)
        self.updating = False
        self.banner = Banner(self)
        self.banner.go.clicked.connect(self.update_now)
        self.updater.found.connect(self.offer_update)
        self.updater.nothing.connect(self.tell)
        self.updater.failed.connect(self.update_failed)
        self.updater.progress.connect(lambda percent: self.banner.say(f"Downloading {percent}%", False))
        self.updater.ready.connect(self.finish_update)

        engine.state.connect(self.on_state)
        engine.code.connect(self.on_code)
        engine.picture.connect(self.on_picture)
        engine.moved.connect(lambda mode: settings.setValue("mode", mode))
        engine.found_at.connect(lambda where: settings.setValue("address", where))
        engine.paired.connect(
            lambda who: settings.setValue("android" if engine.kind == "android" else "udid", who))
        self.fit()
        self.on_state("loading", "Starting")

    # ----- layout

    def _build_strip(self) -> None:
        self.strip = QWidget(self)
        self.strip.setObjectName("strip")
        self.strip.setAttribute(Qt.WA_StyledBackground)
        self.strip.setStyleSheet(
            "#strip{background:#1d1e22;border:1px solid #3a3b42;border-radius:23px;}"
            "QToolButton{background:transparent;border:0;border-radius:15px;}"
            "QToolButton:hover{background:#34363d;}QToolButton:pressed{background:#4b4d56;}"
        )
        row = QHBoxLayout(self.strip)
        row.setContentsMargins(9, 0, 9, 0)
        row.setSpacing(0)
        self.tools = {}
        for name, tip, act in (
            ("back", "Back", lambda: self.engine.button("back")),
            ("home", "Home", lambda: self.engine.button("home")),
            ("apps", "App switcher", lambda: self.engine.button("apps")),
            ("lock", "Lock", lambda: self.engine.button("lock")),
            ("volume-down", "Volume down", lambda: self.engine.button("volume-down")),
            ("volume-up", "Volume up", lambda: self.engine.button("volume-up")),
            ("mute", "Mute", lambda: self.engine.button("mute")),
            ("rotate", "Rotate the picture", self.rotate),
            ("menu", "Menu", lambda: self.open_menu(self.strip.mapToGlobal(QPoint(self.strip.width() - 90, 0)))),
            ("minimise", "Minimise", self.showMinimized),
            ("close", "Close", self.close),
        ):
            button = QToolButton()
            button.setIcon(icon(name))
            button.setIconSize(QSize(20, 20))
            button.setMinimumSize(24, 30)
            button.setMaximumHeight(32)
            button.setToolTip(tip)
            button.setAccessibleName(tip)
            button.setFocusPolicy(Qt.NoFocus)
            button.clicked.connect(lambda _=False, a=act: a())
            row.addWidget(button, 1)
            self.tools[name] = button

    def _build_bar(self) -> None:
        self.bar = QWidget(self)
        self.bar.setObjectName("bar")
        self.bar.setAttribute(Qt.WA_StyledBackground)
        self.bar.setStyleSheet(
            "#bar{background:#1d1e22;border:1px solid #3a3b42;border-radius:18px;}"
            "QLineEdit{background:transparent;border:0;color:#f2f2f4;font:13px 'Segoe UI';}"
            "QPushButton{background:transparent;border:0;color:#ffb340;font:600 13px 'Segoe UI';padding:0 6px;}"
            "QPushButton:hover{color:#ffd08a;}"
        )
        row = QHBoxLayout(self.bar)
        row.setContentsMargins(16, 0, 10, 0)
        self.command = QLineEdit()
        self.command.setAccessibleName("Command")
        self.command.setToolTip(HELP)
        self.command.returnPressed.connect(self.run_command)
        self.go = QPushButton("Run")
        self.go.setAccessibleName("Run command")
        self.go.setFocusPolicy(Qt.NoFocus)
        self.go.clicked.connect(self.run_command)
        row.addWidget(self.command, 1)
        row.addWidget(self.go)
        self.tell("open Settings; swipe up")

    def tell(self, text: str) -> None:
        self.command.setPlaceholderText(text)
        self.command.setAccessibleDescription(text)

    def run_command(self) -> None:
        if not self.live:
            self.tell("Connect a phone first")
            return
        line = self.command.text()
        self.command.clear()
        problem = self.run_line(line, from_file=False) if line.strip(" ;") else ""
        if problem:
            self.tell(problem)

    def run_line(self, line: str, from_file: bool = True) -> str:
        """Start a command line. Says why when it can't."""
        if not self.live:
            return f"Nothing ran: {self.card.title}. {self.card.body}".replace("\n", " ")
        try:
            steps = parse(line, lambda ch: usages_for_key(0, ch, Qt.NoModifier))
        except CommandError as error:
            return f"Nothing ran: {error}"
        if not steps:
            return "Nothing ran: the line is empty"
        self.engine.run(steps, self.rotation, from_file)
        return ""

    def shown(self) -> QImage | None:
        """The phone's screen as the window shows it, or nothing when there is no picture."""
        image = self.screen_view.image
        if image is None or not self.live:
            return None
        return image.transformed(QTransform().rotate(self.rotation)) if self.rotation else image

    def use_remote(self, on: bool) -> None:
        self.settings.setValue("remote", "true" if on else "false")
        self.remote.turn(on)
        self.tell("Claude can send commands" if on else "Commands from Claude are off")

    @property
    def bar_height(self) -> int:
        return 46 if self.settings.value("bar", "true") == "true" else 0

    def show_bar(self, on: bool) -> None:
        self.settings.setValue("bar", "true" if on else "false")
        self.fit()

    @property
    def rotation(self) -> int:
        return (self.turn + self.reported) % 360

    def fit(self) -> None:
        """Size the window to the phone. The body keeps the iPhone's proportions."""
        available = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        long = min(self.long_side, available.height() - self.STRIP - self.GAP - self.bar_height - 40)
        sideways = bool(self.rotation % 180) != self.wide
        if sideways:
            long = min(self.long_side, available.width() - 60)
        short = round(long * self.aspect)
        self.bezel = max(8, round(short * 0.032))
        self.screen_radius = short * 0.135
        w, h = (long, short) if sideways else (short, long)
        self.body = QRectF(self.SIDE, self.SIDE, w + 2 * self.bezel, h + 2 * self.bezel)
        width = round(self.body.width()) + 2 * self.SIDE
        height = round(self.body.height()) + 2 * self.SIDE + self.GAP + self.STRIP + self.bar_height
        self.setFixedSize(width, height)
        where = QPoint(self.SIDE + self.bezel, self.SIDE + self.bezel)
        for widget in (self.screen_view, self.card):
            widget.setGeometry(where.x(), where.y(), w, h)
        self.banner.setGeometry(where.x() + 12, where.y() + round(h * 0.075), w - 24, 42)
        self.tools["back"].setVisible(self.engine.kind == "android")
        strip_width = min(width - 2 * self.SIDE, 400)
        self.strip.setGeometry((width - strip_width) // 2, height - self.bar_height - self.STRIP - 1, strip_width, self.STRIP)
        self.bar.setVisible(bool(self.bar_height))
        self.bar.setGeometry((width - strip_width) // 2, height - 37, strip_width, 36)
        # Side buttons sit where the iPhone has them.
        places = {
            "mute": (0.165, 0.040, True), "volume-up": (0.235, 0.070, True),
            "volume-down": (0.320, 0.070, True), "lock": (0.255, 0.115, False),
        }
        for name, (top, size, left) in places.items():
            x = 0 if left else width - self.SIDE - 1
            self.side[name].setGeometry(
                x, round(self.SIDE + self.body.height() * top), self.SIDE + 1, round(self.body.height() * size)
            )
            self.side[name].setVisible(not sideways)
        self.screen_view.rotation = self.rotation
        self.engine.set_picture_height(round(long * self.devicePixelRatioF()))
        self.update()

    def resize_by(self, direction: int) -> None:
        self.long_side = max(480, min(1500, self.long_side + direction * 60))
        self.settings.setValue("height", self.long_side)
        self.fit()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        radius = self.screen_radius + self.bezel
        p.setPen(QPen(EDGE, 1.6))
        p.setBrush(BODY)
        p.drawRoundedRect(self.body, radius, radius)

    # ----- window behaviour

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.windowHandle().startSystemMove()  # drag by the phone's edge or the strip
        elif event.button() == Qt.RightButton:
            self.open_menu(event.globalPosition().toPoint())

    def focusNextPrevChild(self, _next: bool) -> bool:
        return False  # Tab goes to the phone

    def keyPressEvent(self, event) -> None:
        if not self.live or self.command.hasFocus():
            return
        usages = usages_for_key(event.key(), event.text(), event.modifiers())
        if usages:
            self.engine.key(usages)
        elif event.text() and event.text().isprintable():
            self.strip.setToolTip("")
            self.setWindowTitle(f"{NAME}: can't type {event.text()}")
            QTimer.singleShot(2500, lambda: self.setWindowTitle(NAME))

    def closeEvent(self, event) -> None:
        self.settings.setValue("position", self.pos())
        self.remote.turn(False)
        self.hide()
        self.engine.stop()
        event.accept()
        QApplication.quit()

    def open_menu(self, where: QPoint) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu{background:#1d1e22;color:#f2f2f4;border:1px solid #3a3b42;padding:6px;}"
            "QMenu::item{padding:6px 26px 6px 22px;}QMenu::item:selected{background:#34363d;}"
            "QMenu::separator{height:1px;background:#3a3b42;margin:5px 8px;}"
        )
        kinds = QActionGroup(menu)
        for text, kind in (("iPhone", "iphone"), ("Android", "android")):
            action = QAction(text, menu, checkable=True, checked=self.engine.kind == kind)
            action.triggered.connect(lambda _=False, k=kind: self.use_kind(k))
            kinds.addAction(action)
            menu.addAction(action)
        menu.addSeparator()
        group = QActionGroup(menu)
        for text, mode in (("Connect over Wi-Fi", "wifi"), ("Connect with a cable", "usb")):
            action = QAction(text, menu, checkable=True, checked=self.engine.mode == mode)
            action.triggered.connect(lambda _=False, m=mode: self.use_mode(m))
            group.addAction(action)
            menu.addAction(action)
        menu.addAction("Pair a phone over Wi-Fi", self.engine.pair)
        menu.addAction("Reconnect", self.engine.retry)
        menu.addAction("Allow in Windows Firewall", self.allow_firewall)
        menu.addSeparator()
        for text, size in SIZES.items():
            action = QAction(text, menu, checkable=True, checked=self.long_side == size)
            action.triggered.connect(lambda _=False, s=size: self.use_size(s))
            menu.addAction(action)
        top = QAction("Keep on top", menu, checkable=True)
        top.setChecked(bool(self.windowFlags() & Qt.WindowStaysOnTopHint))
        top.triggered.connect(self.keep_on_top)
        menu.addSeparator()
        menu.addAction(top)
        bar = QAction("Command bar", menu, checkable=True, checked=bool(self.bar_height))
        bar.triggered.connect(self.show_bar)
        menu.addAction(bar)
        claude = QAction("Let Claude send commands", menu, checkable=True, checked=self.remote.on)
        claude.triggered.connect(self.use_remote)
        menu.addAction(claude)
        menu.addSeparator()
        menu.addAction(f"Check for updates ({VERSION})", lambda: self.updater.check(True))
        menu.addAction(f"Close {NAME}", self.close)
        menu.popup(where)

    def offer_update(self, version: str) -> None:
        if not self.updating:
            self.banner.say(f"PhonePad {version} is out", True)

    def update_now(self) -> None:
        if not can_install():
            QDesktopServices.openUrl(QUrl(RELEASES))
            self.banner.hide()
            return
        self.updating = True
        self.banner.say("Downloading the update", False)
        self.updater.download()

    def update_failed(self, why: str) -> None:
        self.updating = False
        self.banner.say("Update failed. Try again?", True)
        self.tell(f"Update failed: {why}")

    def finish_update(self) -> None:
        self.banner.say("Restarting PhonePad", False)
        try:
            install_after_exit(self.updater.setup)
        except OSError as error:
            logging.getLogger("phonepad").exception("the installer did not start")
            self.update_failed(error.strerror or "The installer did not start")
            return
        self.close()

    def get_apple_devices(self) -> None:
        QDesktopServices.openUrl(QUrl(APPLE_DEVICES))

    def use_kind(self, kind: str) -> None:
        self.settings.setValue("kind", kind)
        self.turn = self.reported = 0
        self.engine.set_kind(kind)
        self.fit()

    def use_mode(self, mode: str) -> None:
        self.settings.setValue("mode", mode)
        self.engine.set_mode(mode)

    def use_size(self, size: int) -> None:
        self.long_side = size
        self.settings.setValue("height", size)
        self.fit()

    def keep_on_top(self, on: bool) -> None:
        self.settings.setValue("on_top", "true" if on else "false")
        self.setWindowFlag(Qt.WindowStaysOnTopHint, on)
        self.show()

    def rotate(self) -> None:
        self.turn = (self.turn + 90) % 360
        self.fit()

    # ----- news from the phone

    def on_picture(self) -> None:
        latest = self.engine.take_picture()
        if latest is None:
            return
        data, width, height, crop, reported = latest
        used_w, used_h = max(1, round(width * crop[0])), max(1, round(height * crop[1]))
        whole = QImage(data, width, height, width * 4, QImage.Format_RGB32)
        self.screen_view.image = whole.copy(0, 0, used_w, used_h)
        aspect = min(used_w, used_h) / max(used_w, used_h)
        wide = used_w > used_h
        if abs(aspect - self.aspect) > 0.01 or reported != self.reported or wide != self.wide:
            self.aspect, self.reported, self.wide = aspect, reported, wide
            self.fit()
        self.screen_view.update()

    def on_state(self, phase: str, text: str) -> None:
        self.not_found.stop()
        was_live, self.live = self.live, phase == "live"
        if was_live and not self.live:
            self.remote.finished("Stopped: the phone disconnected")
        for button in (*self.side.values(), *(self.tools[n] for n in (
            "back", "home", "apps", "lock", "volume-down", "volume-up", "mute"))):
            button.setEnabled(self.live)
        if self.live:
            self.card.hide()
            if not was_live:
                self.screen_view.setFocus()
        elif phase == "choose":
            self.card.show_card(
                "Which phone do you have?", "You can switch later from the menu.",
                ("iPhone", lambda: self.use_kind("iphone")), ("Android", lambda: self.use_kind("android")), equal=True)
        elif phase == "apple":
            wifi = ("Use Wi-Fi instead", lambda: self.use_mode("wifi"))
            if text == "installed":
                self.card.show_card(
                    "Open Apple Devices", "A cable needs Apple's app running on this PC. Open it and leave it open. "
                    "PhonePad then connects by itself.",
                    ("Find it in the Store", self.get_apple_devices), wifi)
            else:
                self.card.show_card(
                    "Get Apple Devices", "A cable needs Apple's free app from the Microsoft Store. Install it, open it "
                    "and tap Trust on your iPhone. PhonePad then connects by itself.\n\nWi-Fi works without it.",
                    ("Get it from the Store", self.get_apple_devices), wifi)
        elif phase == "developer":
            self.card.show_card(
                "Turn on Developer Mode",
                "On your iPhone, open Settings > Privacy & Security, scroll down to Developer Mode and turn it on.\n\n"
                "It restarts. Unlock it and tap Turn On. Keep the cable in; PhonePad goes on by itself.\n\n"
                "This also lowers some of your iPhone's protection, so only use apps and PCs you trust.",
                other=("Cancel", lambda: self.use_mode("wifi")))
        elif phase == "unpaired" and self.engine.kind != "android":
            self.card.show_card(
                "Connect your iPhone",
                "Plug it into this PC once. That sets up Wi-Fi, and you won't need the cable again.\n\n"
                "Your phone and PC need to be on the same Wi-Fi.",
                ("Set up with a cable", self.engine.set_up_by_cable),
                ("Pair without a cable", self.engine.pair))
        elif phase == "unpaired":
            self.card.show_card(
                f"Connect your {self.phone_name} over Wi-Fi",
                "You pair once, with no cable. Your phone and PC need to be on the same Wi-Fi.",
                ("Pair over Wi-Fi", self.engine.pair),
                ("Use a cable instead", lambda: self.use_mode("usb")),
            )
        elif phase == "pairing":
            self.pc_name = text
            self._pairing_card("")
            self.not_found.start()
        elif phase == "error":
            self.card.show_card(
                "Not connected", text, ("Try now", self.engine.retry),
                ("Pair again", self.engine.pair) if self.engine.mode == "wifi"
                else ("Use Wi-Fi instead", lambda: self.use_mode("wifi")),
            )
        else:
            trust = self.engine.mode == "usb" and self.engine.kind != "android"
            self.card.show_card(
                text or "Connecting", "Keep your phone unlocked." + (" Tap Trust if it asks." if trust else ""))
        self.screen_view.update()

    @property
    def phone_name(self) -> str:
        return "Android phone" if self.engine.kind == "android" else "iPhone"

    def _pairing_card(self, code: str) -> None:
        cancel = ("Cancel", self.engine.retry)
        if self.engine.kind == "android":
            if code:
                self.card.show_card(
                    "Scan this with your phone",
                    "Settings > System > Developer options > Wireless debugging > Pair device with QR code.\n\n"
                    "No Developer options? In About phone, tap Build number seven times.",
                    other=cancel, qr=qr_picture(code))
            else:
                self.card.show_card("Getting ready to pair", "", other=cancel)
        elif code:
            self.card.show_card("Type this code on your iPhone", "It works once.", code=code,
                                other=("Cancel", self.engine.retry))
        else:
            self.card.show_card(
                "On your iPhone",
                "1. Open Settings > Privacy & Security > Developer Mode and turn it on. Not there? Cancel and use a cable.\n\n"
                f"2. Tap {self.pc_name} under Other Devices, then Pair.\n\n"
                "3. Enter your iPhone passcode if it asks. The code to type next will appear here.",
                other=cancel,
            )

    def offer_firewall(self) -> None:
        """Nothing has answered for a while, and a blocked PC is the usual reason."""
        if self.engine.kind == "android":
            return  # the QR code has to stay on screen; the menu has the same button
        self.card.show_card(
            f"Can't see {self.pc_name}?",
            "Windows Firewall may be blocking it. Press the button and choose Yes.\n\n"
            "Then leave the Developer Mode page on your iPhone and open it again. Turn off any VPN on both.\n\n"
            "Still nothing? Press Cancel and set it up with a cable.",
            ("Allow in Windows Firewall", self.allow_firewall), ("Cancel", self.engine.retry))

    def allow_firewall(self) -> None:
        if ask_for_firewall():
            self.tell("Allowed in Windows Firewall")
        else:
            self.tell("The firewall wasn't changed")

    def on_code(self, code: str) -> None:
        if code:
            self.not_found.stop()
            self._pairing_card(code)


def set_up_logging() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(DATA / "phonepad.log", maxBytes=500_000, backupCount=1, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    logging.getLogger("phonepad").info("PhonePad %s", VERSION)
    if sys.stdout is None:  # a windowed app has no console
        sys.stdout = sys.stderr = open(os.devnull, "w")
    # Without a console an error in a button would vanish, so it goes to the log.
    sys.excepthook = lambda *error: logging.getLogger("phonepad").error("unexpected error", exc_info=error)


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] == "--self-test":
        import selftest

        return selftest.run(sys.argv[2])
    if sys.argv[1:] == ["--allow-firewall"]:
        return allow_in_firewall()
    set_up_logging()
    if sys.platform == "win32":
        import ctypes

        # The installer waits for this to go away. Windows drops it when PhonePad closes.
        ctypes.windll.kernel32.CreateMutexW(None, False, "PhonePadRunning")

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("PhonePad.PhonePad")
    app = QApplication(sys.argv)
    app.setApplicationName(NAME)
    settings = QSettings(str(DATA / "settings.ini"), QSettings.IniFormat)
    if "--demo" in sys.argv:
        from demo import DemoEngine

        engine = DemoEngine()
    else:
        udid = settings.value("udid", "")
        kind = settings.value("kind", "iphone" if udid else "")
        engine = Engine(settings.value("mode", "wifi"), udid, kind, settings.value("android", ""),
                        settings.value("address", ""))
    window = Phone(engine, settings)
    position = settings.value("position")
    if isinstance(position, QPoint) and any(
        s.availableGeometry().contains(position + QPoint(60, 60)) for s in app.screens()
    ):
        window.move(position)
    window.show()
    engine.start()
    if settings.value("remote", "false") == "true" and "--demo" not in sys.argv:
        window.remote.turn(True)
    if "--updated" in sys.argv:
        window.tell(f"Updated to {VERSION}")
    if "--demo" not in sys.argv:
        window.updater.start()
    if "--try-update" in sys.argv:  # the release test: go through the same steps as the Update button
        window.updater.setup = Path(sys.argv[sys.argv.index("--try-update") + 1])
        QTimer.singleShot(8000, window.updater.ready.emit)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
