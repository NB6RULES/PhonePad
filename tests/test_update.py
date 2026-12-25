import hashlib, io, os, shutil, subprocess, sys, time, zipfile
from pathlib import Path
os.environ["QT_QPA_PLATFORM"] = "offscreen"
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "tools")]
import pytest
import updater, build_zip

SHA = "sha256:" + "a" * 64
def release(tag, url=None, digest=SHA):
    return {"tag_name": tag, "assets": [{"name": "PhonePad.zip", "digest": digest,
            "browser_download_url": url or f"https://github.com/NB6RULES/PhonePad/releases/download/{tag}/PhonePad.zip"}]}

def test_only_newer_versions_are_offered():
    assert updater.read_release(release("v1.10.0"), "1.9.9")["version"] == "1.10.0"
    assert updater.read_release(release("v1.1.0"), "1.1.0") is None
    assert updater.read_release(release("v1.0.9"), "1.1.0") is None

@pytest.mark.parametrize("bad", [
    release("v9.0.0", "https://example.com/PhonePad.zip"),
    release("v9.0.0", "https://github.com/someone/PhonePad/releases/download/v9.0.0/PhonePad.zip"),
    release("v9.0.0", digest=None), {"tag_name": "v9.0.0", "assets": []}, {"tag_name": "nightly"}])
def test_doubtful_releases_are_refused(bad):
    with pytest.raises(updater.UpdateError): updater.read_release(bad, "1.0.0")

def zipped(files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, d in files.items(): z.writestr(n, d)
    return b.getvalue()
GOOD = {f"PhonePad/app/{n}": "x" for n in ("app.py", "apply_update.py", "requirements.txt")} | {"PhonePad/app/VERSION": "2.0.0\n"}

def test_unpack_checks(tmp_path):
    ok = zipped(GOOD); sha = hashlib.sha256(ok).hexdigest()
    updater.unpack(ok, sha, "2.0.0", tmp_path / "u"); assert (tmp_path / "u/app.py").read_text() == "x"
    for data, digest, version in ((ok, "0" * 64, "2.0.0"), (ok, sha, "2.0.1")):
        with pytest.raises(updater.UpdateError): updater.unpack(data, digest, version, tmp_path / "u")
    for name in ("PhonePad/app/../evil.py", "PhonePad/app/sub/x.py", "PhonePad/app/..\\evil.py"):
        bad = zipped(GOOD | {name: "x"})
        with pytest.raises(updater.UpdateError): updater.unpack(bad, hashlib.sha256(bad).hexdigest(), "2.0.0", tmp_path / "u")
    assert not list(tmp_path.glob("evil*"))

def test_real_zip_unpacks(tmp_path):
    data = build_zip.build(tmp_path / "PhonePad.zip").read_bytes()
    updater.unpack(data, hashlib.sha256(data).hexdigest(), updater.VERSION, tmp_path / "u")
    assert (tmp_path / "u/engine.py").read_bytes() == (ROOT / "app/engine.py").read_bytes()

APP = "import sys,time,pathlib\np=pathlib.Path(__file__).with_name('ran.log')\np.open('a').write('{v} '+sys.argv[1]+'\\n')\n{end}\n"
@pytest.mark.parametrize("end,expect,version", [("time.sleep(3)", ["new --updated"], "new"), ("raise SystemExit(3)", ["new --updated", "old --update-failed"], "old")])
def test_swap_and_roll_back(tmp_path, end, expect, version):
    home = tmp_path / "app"; new = home / "update"; new.mkdir(parents=True)
    helper = (ROOT / "app/apply_update.py").read_text(encoding="utf-8").replace("SETTLE_SECONDS = 10", "SETTLE_SECONDS = 2")
    for d, v, e in ((home, "old", ""), (new, "new", end)):
        (d / "app.py").write_text(APP.format(v=v, end=e)); (d / "requirements.txt").write_text("same"); (d / "apply_update.py").write_text(helper)
    old = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(1.5)"])
    helper_run = subprocess.Popen([sys.executable, str(home / "apply_update.py"), str(old.pid)])
    time.sleep(.6); assert not (home / "ran.log").exists(), "must wait for the old copy to close"
    old.wait(); helper_run.wait(40); time.sleep(1)
    assert (home / "ran.log").read_text().split("\n")[:-1] == expect
    assert f"'{version} '" in (home / "app.py").read_text() and not new.exists()

def test_banner_waits_for_the_user(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    q = QApplication.instance() or QApplication([])
    import app, demo
    w = app.Phone(demo.DemoEngine(), QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)); w.show()
    called = []; monkeypatch.setattr(w.updater, "download", lambda: called.append(1)); monkeypatch.setattr(app, "can_install", lambda: True)
    w.updater.found.emit("9.9.9"); assert w.banner.isVisible() and "9.9.9" in w.banner.label.text() and not called
    w.banner.later.click(); assert not w.banner.isVisible() and not called
    w.offer_update("9.9.9"); w.banner.go.click(); assert called and not w.banner.go.isVisible()
    w.update_failed("x"); assert w.banner.go.isVisible(); w.hide()
