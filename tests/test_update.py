import hashlib, io, os, sys
from pathlib import Path
os.environ["QT_QPA_PLATFORM"] = "offscreen"
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
import pytest
import updater

SHA = "sha256:" + "a" * 64
def release(tag, url=None, digest=SHA):
    return {"tag_name": tag, "assets": [{"name": "PhonePad-Setup.exe", "digest": digest,
            "browser_download_url": url or f"https://github.com/NB6RULES/PhonePad/releases/download/{tag}/PhonePad-Setup.exe"}]}

def test_only_newer_versions_are_offered():
    assert updater.read_release(release("v1.10.0"), "1.9.9")["version"] == "1.10.0"
    assert updater.read_release(release("v1.1.0"), "1.1.0") is None
    assert updater.read_release(release("v1.0.9"), "1.1.0") is None

@pytest.mark.parametrize("bad", [
    release("v9.0.0", "https://example.com/PhonePad-Setup.exe"),
    release("v9.0.0", "https://github.com/someone/PhonePad/releases/download/v9.0.0/PhonePad-Setup.exe"),
    release("v9.0.0", digest=None), {"tag_name": "v9.0.0", "assets": []}, {"tag_name": "nightly"}])
def test_doubtful_releases_are_refused(bad):
    with pytest.raises(updater.UpdateError): updater.read_release(bad, "1.0.0")

def test_only_the_published_file_is_kept(tmp_path):
    data = os.urandom(900_000); sha = hashlib.sha256(data).hexdigest(); target = tmp_path / "u/PhonePad-Setup-2.exe"; seen = []
    updater.save_checked(io.BytesIO(data), len(data), sha, target, seen.append)
    assert target.read_bytes() == data and seen == sorted(seen) and seen[-1] == 99
    target.unlink()
    for body in (data[:-1], data + b"x"):
        with pytest.raises(updater.UpdateError): updater.save_checked(io.BytesIO(body), len(data), sha, target)
    assert not list(target.parent.iterdir())

def test_source_copy_never_runs_an_installer():
    assert not updater.can_install()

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

def test_update_starts_the_installer_and_closes(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    q = QApplication.instance() or QApplication([])
    import app, demo
    ran = []; monkeypatch.setattr(updater.subprocess, "Popen", lambda command, **more: ran.append(command))
    w = app.Phone(demo.DemoEngine(), QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)); w.show()
    w.updater.setup = tmp_path / "PhonePad-Setup-9.9.9.exe"
    w.finish_update()
    assert ran[0][0] == str(w.updater.setup) and "/RELAUNCH=1" in ran[0] and not w.isVisible()

def test_update_says_so_when_the_installer_cannot_start(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    q = QApplication.instance() or QApplication([])
    import app, demo
    w = app.Phone(demo.DemoEngine(), QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)); w.show()
    w.updater.setup = tmp_path / "missing.exe"
    w.finish_update()
    assert w.isVisible() and w.banner.go.isVisible(); w.hide()
