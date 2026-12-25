import asyncio, os, sys
from pathlib import Path
from types import SimpleNamespace as N
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import pytest
from PySide6.QtCore import QSettings
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
qt = QApplication.instance() or QApplication([])
import app, demo, engine, network
import pymobiledevice3.lockdown as L, pymobiledevice3.services.amfi as A
import pymobiledevice3.remote.userspace_tunnel as U

@pytest.fixture
def win(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "DATA", tmp_path)
    w = app.Phone(demo.DemoEngine(), QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)); w.show(); w.engine.draw()
    yield w
    w.remote.turn(False); w.hide()

def wait(path, seconds=4):
    for _ in range(int(seconds * 20)):
        QTest.qWait(50)
        if path.exists(): return path.read_text(encoding="utf-8")
    raise AssertionError(f"{path.name} never came")

def test_commands_from_a_file_only_when_allowed(win, tmp_path):
    folder = tmp_path / "remote"; command, result = folder / "command.txt", folder / "result.txt"
    folder.mkdir(); command.write_text("#1 home\n"); QTest.qWait(600); assert command.exists() and not win.engine.log
    win.use_remote(True); QTest.qWait(600); assert not command.exists() and not win.engine.log  # an old line never runs
    command.write_text("#2 home; tap 10"); QTest.qWait(600); assert command.exists() and not win.engine.log  # still being written
    command.write_text("#2 home; tap 10 20\n"); assert wait(result) == "#2 Done\n" and win.engine.log[-1][0] == "steps"
    assert (folder / "screen.jpg").stat().st_size > 1000 and not command.exists()
    n = len(win.engine.log)
    for line, want in (("#3 fly\n", "#3 Nothing ran"), ("look\n", "Done"), ("a\nb\n", "Nothing ran"), ("x" * 5000 + "\n", "Nothing ran")):
        result.unlink(); command.write_text(line); assert wait(result).startswith(want) and len(win.engine.log) == n
    win.on_state("error", "Are you on a call?"); result.unlink(); command.write_text("#4 home\n")
    assert "call" in wait(result) and len(win.engine.log) == n and not (folder / "screen.jpg").exists()
    win.use_remote(False); assert not result.exists(); command.write_text("home\n"); QTest.qWait(600); assert len(win.engine.log) == n

def test_a_command_ends_when_the_phone_goes(win, tmp_path):
    win.use_remote(True); win.engine.run = lambda *a: None
    (tmp_path / "remote/command.txt").write_text("#9 home\n"); QTest.qWait(500); win.on_state("error", "gone")
    assert wait(tmp_path / "remote/result.txt") == "#9 Stopped: the phone disconnected\n"

def test_new_iphones_start_with_the_cable(win):
    win.on_state("unpaired", ""); win.card.main.click()
    assert "cable" in win.card.main.text() and win.engine.mode == "usb" and win.engine.first_time and win.settings.value("mode") is None
    win.engine.kind = "android"; win.on_state("unpaired", ""); assert "Pair over Wi-Fi" == win.card.main.text()

def test_developer_mode_is_shown_once_then_waited_for(monkeypatch):
    status = iter([False, OSError("restarting"), False, True]); revealed = []; seen = []
    class Lock:
        udid = "P"
        async def get_developer_mode_status(self):
            now = next(status)
            if isinstance(now, Exception): raise now
            return now
        async def close(self): pass
    async def usb(**k): return Lock()
    async def quick(_): pass
    class Amfi:
        def __init__(self, lockdown): pass
        async def reveal_developer_mode_option_in_ui(self): revealed.append(1)
    monkeypatch.setattr(L, "create_using_usbmux", usb); monkeypatch.setattr(A, "AmfiService", Amfi); monkeypatch.setattr(engine.asyncio, "sleep", quick)
    e = engine.Engine("usb", kind="iphone"); e.state.connect(lambda a, b: seen.append(a)); asyncio.run(e._developer_mode())
    assert revealed == [1] and seen == ["developer"]
    async def gone(**k): raise OSError("no phone")
    monkeypatch.setattr(L, "create_using_usbmux", gone)
    with pytest.raises(OSError): asyncio.run(e._developer_mode())

def test_moves_to_wifi_once_the_cable_has_done_its_job(monkeypatch):
    monkeypatch.setattr(engine.Engine, "_paired", staticmethod(lambda: ["P"])); monkeypatch.setattr(engine, "RETRY_SECONDS", 0)
    async def go(first):
        e = engine.Engine("usb", "P", "iphone"); e.first_time = first; e._wake = asyncio.Event(); moved = []; e.moved.connect(moved.append)
        async def session():
            seen, on_picture = e._picture_sink(); on_picture(b"", 1, 1, (1, 1), 0); raise ConnectionError("unplugged")
        await e._until_poked(session()); return e.mode, moved
    assert asyncio.run(go(True)) == ("wifi", ["wifi"]) and asyncio.run(go(False)) == ("usb", [])

def test_last_address_first_then_asks_around(monkeypatch):
    asked = []
    async def reach(udid, address=None):
        asked.append(address)
        if address and address[0] == "10.0.0.9": raise OSError("nobody there")
        return N(service=N(hostname=address[0] if address else "10.0.0.5", port=49152))
    monkeypatch.setattr(U, "_create_remotepairing_tunnel_provider", reach)
    e = engine.Engine(address="10.0.0.9 49152"); found = []; e.found_at.connect(found.append)
    asyncio.run(e._reach("P")); assert asked == [("10.0.0.9", 49152), None] and found == ["10.0.0.5 49152"]
    asked.clear(); asyncio.run(e._reach("P")); assert asked == [("10.0.0.5", 49152)] and len(found) == 1
    e.address = ""; asked.clear(); asyncio.run(e._reach("P")); assert asked == [None]

def test_reasons_are_plain():
    from pymobiledevice3.exceptions import CoreDeviceError, DeviceNotFoundError, PairingDialogResponsePendingError
    assert "on a call" in engine.explain(CoreDeviceError("The device's camera or microphone is in use", code=9022))
    lost = DeviceNotFoundError("P", "did not answer")
    assert "VPN" in engine.explain(lost, vpn=True) and "VPN" not in engine.explain(lost) and "Plug" in engine.explain(lost, cable=True)
    assert "Trust" in engine.explain(PairingDialogResponsePendingError())

def test_vpn_is_noticed_only_when_connected():
    a = lambda name, ip: N(nice_name=name, ips=[N(ip=ip, nice_name=name)])
    assert network.vpn_is_on([a("Intel Wi-Fi", "192.168.1.2"), a("ProtonVPN Tunnel", "10.2.0.2")])
    assert not network.vpn_is_on([a("Intel Wi-Fi", "192.168.1.2"), a("TAP-Windows Adapter V9", "169.254.1.1"), a("Hyper-V", "172.2.0.1")])

def test_asks_the_network_several_times():
    network.prepare()
    from pymobiledevice3 import bonjour
    sent = []
    class Socket:
        family = __import__("socket").AF_INET
    old = bonjour._sendto_ipv4_each_iface; bonjour._sendto_ipv4_each_iface = lambda *a: sent.append(1) or 1
    closing = [False]; transport = N(is_closing=lambda: closing[0])
    async def go():
        assert await bonjour._send_query_all([(transport, Socket())], b"q") == 1
        await asyncio.sleep(1.4); closing[0] = True; await asyncio.sleep(1.2)
    try: asyncio.run(go())
    finally: bonjour._sendto_ipv4_each_iface = old
    assert len(sent) == 3
