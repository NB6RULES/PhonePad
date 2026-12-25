import asyncio, os, socket, sys
from pathlib import Path
from types import SimpleNamespace as N
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import network

def adapter(name, *ips): return N(nice_name=name, ips=[N(ip=i, nice_name=name) for i in ips])

def test_only_real_adapters_are_offered():
    wifi = adapter("Intel(R) Wi-Fi 6 AX201", "192.168.1.20", ("fe80::1", 0, 3))
    fakes = [adapter("Hyper-V Virtual Ethernet Adapter", "172.28.0.1"), adapter("ProtonVPN Tunnel", "10.2.0.2"),
             adapter("Realtek PCIe GbE", "169.254.3.4"), adapter("Software Loopback", "127.0.0.1")]
    assert network.reachable([*fakes, wifi]) == [(socket.AF_INET, "192.168.1.20")]
    assert network.reachable([fakes[1]]) == [(socket.AF_INET, "10.2.0.2")]  # better than nothing

def test_keeps_announcing_and_stops(monkeypatch):
    network.prepare()
    from pymobiledevice3 import bonjour
    from pymobiledevice3.remote import tunnel_service
    sent = []; monkeypatch.setattr(bonjour.MDNSResponder, "_announce", lambda self, ttl=None: sent.append(ttl))
    async def go():
        async with tunnel_service.MDNSResponder("_x._tcp.local.", "me", 1, {}): await asyncio.sleep(2.4)
        n = len(sent); await asyncio.sleep(2.2); return n
    assert asyncio.run(go()) == len(sent) and len(sent) == 4 and sent[-1] == 0

def test_firewall_rule_is_local_only():
    drop, add = network.firewall_commands(r"C:\a b\PhonePad.exe")
    assert "delete" in drop and r"program=C:\a b\PhonePad.exe" in drop and "remoteip=localsubnet" in add and "action=allow" in add

def test_help_appears_when_nothing_answers(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    q = QApplication.instance() or QApplication([])
    import app, demo
    w = app.Phone(demo.DemoEngine(), QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)); w.show()
    asked = []; monkeypatch.setattr(app, "ask_for_firewall", lambda: asked.append(1) or True)
    w.on_state("pairing", "MY-PC"); assert w.not_found.isActive() and not asked
    w.not_found.timeout.emit(); assert "MY-PC" in w.card.title and not asked
    w.card.main.click(); assert asked
    w.on_code("123456"); assert not w.not_found.isActive() and w.card.code == "123456"; w.hide()
