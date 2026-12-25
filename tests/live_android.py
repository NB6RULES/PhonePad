"""Drives a running Android phone or emulator through the real app. Run by hand or by the build."""
import os, re, subprocess, sys, time
from pathlib import Path
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT / "app"))
import logging; logging.basicConfig(level=logging.INFO)
from PySide6.QtCore import QEventLoop, QPoint, QSettings, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
qt = QApplication([])
import app, engine
out = ROOT / "dist/live"; out.mkdir(parents=True, exist_ok=True)

def sh(*a): return subprocess.run(["adb", "shell", *a], capture_output=True, text=True, timeout=60).stdout
def pump(seconds): loop = QEventLoop(); QTimer.singleShot(int(seconds * 1000), loop.quit); loop.exec()
def until(what, test, seconds=40):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        pump(.5)
        if test(): print("ok", what, flush=True); return
    w.grab().save(str(out / "failed.png")); print(texts()); raise SystemExit(f"FAILED: {what}; card: {w.card.title} {w.card.body}")
def dump():
    sh("uiautomator", "dump", "/data/local/tmp/ui.xml"); return sh("cat", "/data/local/tmp/ui.xml")
def texts(): return [t for t in re.findall(r'text="([^"]+)"', dump())]
def spot(label):
    m = re.search(rf'text="[^"]*{label}[^"]*"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', dump()); assert m, (label, texts())
    a, b, c, d = map(int, m.groups()); W, H = map(int, re.findall(r"(\d+)x(\d+)", sh("wm", "size"))[-1])
    s = w.screen_view; return QPoint(round((a + c) / 2 / W * s.width()), round((b + d) / 2 / H * s.height()))
def command(line): told.clear(); w.command.setText(line); w.go.click(); until(line, lambda: told and told[-1] != "Running"); assert told[-1] == "Done", told

told = []
e = engine.Engine("usb", kind="android"); e.told.connect(told.append)
w = app.Phone(e, QSettings(str(out / "s.ini"), QSettings.IniFormat)); w.show(); e.start()
until("a picture arrives", lambda: w.live and w.screen_view.image is not None, 120)
assert w.height() > w.width()
command("home; wait 1; open Settings; wait 2")
until("Settings opened", lambda: "com.android.settings" in sh("dumpsys window | grep mCurrentFocus"))
pump(2); w.grab().save(str(out / "settings.png"))
QTest.mouseClick(w.screen_view, Qt.LeftButton, pos=spot("Network"))
until("a click on the picture is a tap on the phone", lambda: any("Airplane" in t or t == "Internet" for t in texts()))
w.tools["back"].click()
until("the back button works", lambda: any("Search" in t for t in texts()))
pump(2); QTest.mouseClick(w.screen_view, Qt.LeftButton, pos=spot("Search settings"))
until("the search page opens", lambda: 'focused="true"' in dump() and "EditText" in dump() and "Network" not in dump())
pump(2); w.screen_view.setFocus(); QTest.keyClicks(w.screen_view, "Battery 7")
until("typing arrives, with capitals", lambda: any("Battery 7" in t for t in texts()))
sh("settings put system accelerometer_rotation 0; settings put system user_rotation 1")
until("the window turns with the phone", lambda: w.width() > w.height())
sh("settings put system user_rotation 0"); until("and back", lambda: w.height() > w.width())
command("home; wait 2")
until("home works", lambda: "auncher" in sh("dumpsys window | grep mCurrentFocus"))
pump(2); w.grab().save(str(out / "home.png"))
w.close(); assert not e._thread.is_alive(); print("ok closes cleanly"); (out / "s.ini").unlink(missing_ok=True)
