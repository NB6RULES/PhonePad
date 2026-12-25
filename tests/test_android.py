import os, struct, sys
from pathlib import Path
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import pytest
import android, app, demo
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
qt = QApplication.instance() or QApplication([])

def test_messages_have_the_size_the_server_reads():
    m = android.touch_message(android.DOWN, 65535, 0, (1080, 2340))
    assert len(m) == 32 and struct.unpack(">BBqiiHHHii", m) == (2, 0, -2, 1079, 0, 1080, 2340, 65535, 0, 0)
    assert struct.unpack(">H", android.touch_message(android.UP, 1, 1, (10, 10))[22:24]) == (0,)
    m = android.key_messages([0xE1, 0x04]); assert len(m) == 28 and struct.unpack(">BBiii", m[:14]) == (0, 0, 29, 0, 0x41)

def test_everything_typable_has_an_android_key():
    import string
    for ch in string.ascii_letters + string.digits + string.punctuation + " ":
        usages = app.usages_for_key(0, ch, Qt.NoModifier)
        assert android.keycode_for_usage(usages[-1]), ch

@pytest.fixture
def win(tmp_path):
    e = demo.DemoEngine(); e.kind = "android"
    w = app.Phone(e, QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)); w.show(); e.draw(); qt.processEvents(); yield w; w.hide()

def test_back_button_only_for_android(win):
    assert win.tools["back"].isVisible(); win.tools["back"].click(); assert win.engine.log[-1] == ("button", "back")
    win.use_kind("iphone"); assert not win.tools["back"].isVisible()

def test_sideways_picture_makes_a_wide_window(win):
    tall = win.size(); i = QImage(960, 440, QImage.Format_RGB32); i.fill(QColor("red")); i.setPixelColor(700, 100, QColor("white"))
    win.engine.latest = (bytes(i.constBits()), 960, 440, (1.0, 1.0), 0); win.engine.picture.emit(); qt.processEvents()
    assert win.width() > win.height() > 0 and win.size() != tall
    s = win.screen_view; win.engine.log.clear(); QTest.mouseClick(s, Qt.LeftButton, pos=QPoint(round(s.width() * .7), round(s.height() * .2)))
    assert abs(win.engine.log[0][1] - .7) < .01 and abs(win.engine.log[0][2] - .2) < .01

def test_cards(win):
    win.on_state("choose", ""); win.card.other.click(); assert win.engine.kind == "android"
    win.on_state("pairing", "PC"); win.on_code("WIFI:T:ADB;S:phonepad-1;P:abc;;"); assert win.card.qr.width() == win.card.qr.height() > 21
    win.card.grab()
