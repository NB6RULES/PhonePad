import asyncio, os, sys
os.environ["QT_QPA_PLATFORM"]="offscreen"; APP=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),"app"); sys.path.insert(0,APP)
import pytest
from PySide6.QtCore import Qt, QPoint, QSettings, QPointF
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QColor
qt=QApplication.instance() or QApplication([])
import app, engine, demo
from pymobiledevice3.remote.core_device import hid_service as H

@pytest.fixture
def win(tmp_path):
    e=demo.DemoEngine(); w=app.Phone(e,QSettings(str(tmp_path/"s.ini"),QSettings.IniFormat)); w.show(); e.draw(); qt.processEvents(); yield w; w.hide()

def test_ascii_matches_library():
    for ch,want in H.ASCII_TO_HID.items():
        if ch in "\n\t": continue
        assert app.usage_for_character(ch)==want, ch
    assert app.usage_for_character("£") is None

def test_tap(win):
    s=win.screen_view; QTest.mouseClick(s,Qt.LeftButton,pos=QPoint(s.width()//4,s.height()//2))
    log=win.engine.log; assert [l[0] for l in log]==["down","up"]
    assert abs(log[0][1]-.25)<.01 and abs(log[0][2]-.5)<.01

@pytest.mark.parametrize("turns",[1,2,3])
def test_mark_lands_under_cursor_when_rotated(win,turns):
    for _ in range(turns): win.rotate()
    qt.processEvents(); s=win.screen_view; pos=QPoint(round(s.width()*.3),round(s.height()*.62))
    QTest.mouseClick(s,Qt.LeftButton,pos=pos); qt.processEvents()
    c=s.grab().toImage().pixelColor(pos); assert min(c.red(),c.green(),c.blue())>240, (turns,c.getRgb())

def test_drag_and_buttons(win):
    s=win.screen_view; QTest.mousePress(s,Qt.LeftButton,pos=QPoint(50,500)); QTest.mouseMove(s,QPoint(50,300)); QTest.mouseRelease(s,Qt.LeftButton,pos=QPoint(50,200))
    k=[l[0] for l in win.engine.log]; assert k[0]=="down" and k[-1]=="up"
    win.engine.log.clear()
    for n in ("home","lock","volume-up","volume-down","mute"): win.tools[n].click()
    for n in win.side: win.side[n].click()
    assert [l[1] for l in win.engine.log]==["home","lock","volume-up","volume-down","mute","mute","volume-up","volume-down","lock"]
    assert set(engine.BUTTONS)>={"home","lock","volume-up","volume-down","mute"}

def test_keys(win):
    s=win.screen_view; s.setFocus(); QTest.keyClicks(s,"aB1!"); QTest.keyClick(s,Qt.Key_Return); QTest.keyClick(s,Qt.Key_Tab); QTest.keyClick(s,Qt.Key_H,Qt.ControlModifier)
    assert [l[1] for l in win.engine.log]==[[4],[0xE1,5],[0x1E],[0xE1,0x1E],[0x28],[0x2B],[0xE3,0x0B]]

def test_cursor_is_never_grabbed(win):
    src=open(os.path.join(APP,"app.py"),encoding="utf-8").read()
    assert "grabMouse" not in src and "setPos(" not in src and "ClipCursor" not in src

def test_queue_collapses_moves():
    async def go():
        q=engine.InputQueue()
        for i in [("down",0,0),("move",1,1),("move",2,2),("up",2,2),("key",[4])]: q.put(i)
        return [await q.get() for _ in range(4)]
    assert asyncio.run(go())==[("down",0,0),("move",2,2),("up",2,2),("key",[4])]

def test_real_hevc_through_stream():
    """Encode video, run it through our decoder path, check size and colour."""
    import av, numpy as np, time
    out=[]
    cls=engine._build_stream_class()
    class Svc: address=("127.0.0.1",0)
    class Rsd: service=Svc()
    async def go():
        st=cls(Rsd(),lambda *a: out.append(a),lambda:400); st._loop=asyncio.get_running_loop(); st._display_size=(440,952)
        enc=av.CodecContext.create("libx265","w"); enc.width,enc.height,enc.pix_fmt=448,960,"yuv420p"; enc.time_base=__import__("fractions").Fraction(1,30); enc.options={"x265-params":"log-level=none:bframes=0:repeat-headers=1","tune":"zerolatency"}
        img=np.zeros((960,448,3),np.uint8); img[:]=(200,40,40); pk=[]
        for i in range(8):
            f=av.VideoFrame.from_ndarray(img,format="rgb24").reformat(format="yuv420p"); f.pts=i; pk+= [bytes(p) for p in enc.encode(f)]
        pk+=[bytes(p) for p in enc.encode(None)]
        nals=[n for n in pk[0].replace(b"\0\0\0\1",b"\0\0\1").split(b"\0\0\1") if n]; by={(n[0]>>1)&63:n for n in nals}
        t=st._new_transcoder(by[32],by[33],by[34]); assert (t.width,t.height)==(448,960)
        for p in pk: t.feed(p)
        for _ in range(40):
            await asyncio.sleep(.05)
            if len(out)>=6: break
        t.close()
    asyncio.run(go())
    d,w,h,crop,rot=out[-1]; assert h==400 and len(d)==w*h*4 and abs(crop[0]-440/448)<.001 and rot==0
    b,g,r=d[(200*w+50)*4:(200*w+50)*4+3]; assert r>170 and b<80

import commands
def P(l): return commands.parse(l,lambda c: app.usages_for_key(0,c,Qt.NoModifier))
def test_parse():
    s=P(r"open App Store; wait 2; tap 50 93; type a\;B; enter; swipe up; back; vol+")
    assert [x[0] for x in s]==["open","wait","drag","keys","keys","keys","keys","drag","drag","button"]
    assert s[4]==("keys",[0x33]) and s[0][1]=="App Store"
    for bad in ("tap 50","tap 5 500","fly","type é","swipe sideways","home; nope"):
        with pytest.raises(commands.CommandError): P(bad)
def test_find_app():
    a=[{"name":"App Store","bundleIdentifier":"com.apple.AppStore"},{"name":"Settings","bundleIdentifier":"x.s"},{"name":"Clash Royale","bundleIdentifier":"r"},{"name":"Clash of Clans","bundleIdentifier":"c"}]
    assert commands.find_app(a,"app store")=="com.apple.AppStore" and commands.find_app(a,"sett")=="x.s"
    for n in ("clash","zzz"):
        with pytest.raises(commands.CommandError): commands.find_app(a,n)
def test_bar(win):
    win.command.setText("home; tap 10 20"); win.go.click()
    assert win.engine.log[-1][0]=="steps" and win.command.text()=="" and win.command.placeholderText()=="Done"
    win.command.setText("home; fly"); n=len(win.engine.log); win.go.click(); assert len(win.engine.log)==n
    win.command.setFocus(); n=len(win.engine.log); QTest.keyClick(win.command,Qt.Key_Escape); QTest.keyClicks(win.command,"home"); assert len(win.engine.log)==n
def test_steps_reach_phone_and_always_lift():
    sent=[]
    class S:
        _rsd=None
        async def touch(self,d,x,y):
            sent.append((d,x,y))
            if len(sent)==3: raise OSError("gone")
        async def key(self,u): sent.append(u)
        async def button(self,n): sent.append(n)
        async def reset(self): sent.append("reset")
    e=engine.Engine(); told=[]; e.told.connect(told.append)
    asyncio.run(e._run_steps(S(),P("drag 0 0 100 100; home"),0))
    assert sent[3][0] is False and sent[-1]=="reset" and "home" not in sent and told[-1].startswith("Stopped at step 1")
    sent[:]=[]; asyncio.run(e._run_steps(S(),P("tap 25 50; type a; home"),90))
    assert sent[0]==(True,32768,49151) and sent[1][0] is False and sent[2]==[4] and sent[3]=="home" and told[-1]=="Done"

def test_cable_without_apple_devices(win, monkeypatch, tmp_path):
    opened=[]; monkeypatch.setattr(app.QDesktopServices,"openUrl",lambda u: opened.append(u.toString()))
    win.on_state("apple","missing"); assert "Get Apple Devices"==win.card.title; win.card.main.click(); assert "9NP83LWLPZ9K" in opened[0]
    win.on_state("apple","installed"); assert win.card.title=="Open Apple Devices"
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path)); assert not engine.apple_devices_installed()
    (tmp_path/"Packages/AppleInc.AppleDevices_abc").mkdir(parents=True); assert engine.apple_devices_installed()
    # It asks, waits, and goes on by itself once the service answers. Wi-Fi never asks.
    for mode,want in (("usb",["apple","connecting"]),("wifi",["connecting"])):
        e=engine.Engine(mode,kind="iphone"); seen=[]; e.state.connect(lambda a,b: seen.append(a)); answers=iter([False,True])
        monkeypatch.setattr(engine,"apple_driver_answers",lambda: next(answers))
        def stop(self): raise RuntimeError("stop")
        monkeypatch.setattr(engine.Engine,"_tunnel",stop)
        async def skip(self): pass
        monkeypatch.setattr(engine.Engine,"_set_up_wifi_by_cable",skip); monkeypatch.setattr(engine.Engine,"_developer_mode",skip)
        with pytest.raises(RuntimeError): asyncio.run(e._session())
        assert seen==want

def test_cable_sets_up_wifi_and_never_blocks_the_cable(monkeypatch):
    import pymobiledevice3.lockdown as L, pymobiledevice3.remote.tunnel_service as T
    from pymobiledevice3.exceptions import RemotePairingCompletedError
    known=[]; closed=[]
    class Lock:
        udid="PHONE"
        async def close(self): closed.append("lockdown")
    class Service:
        async def connect(self,autopair): known.append("PHONE"); raise RemotePairingCompletedError()
        async def close(self): closed.append("service")
        @classmethod
        async def create(cls,l): return cls()
    async def usb(**k): return Lock()
    monkeypatch.setattr(L,"create_using_usbmux",usb); monkeypatch.setattr(T,"RemotePairingLockdownService",Service)
    monkeypatch.setattr(engine.Engine,"_paired",staticmethod(lambda: list(known)))
    e=engine.Engine("usb",kind="iphone"); got=[]; e.paired.connect(got.append)
    asyncio.run(e._set_up_wifi_by_cable()); assert got==["PHONE"]==[e.udid] and closed==["service","lockdown"]
    async def broken(**k): raise OSError("no phone")
    monkeypatch.setattr(L,"create_using_usbmux",broken); asyncio.run(e._set_up_wifi_by_cable())

def test_pairing_steps_name_the_right_page(win):
    win.on_state("pairing","MY-PC"); assert "Privacy & Security > Developer Mode" in win.card.body and "MY-PC" in win.card.body
