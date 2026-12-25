# SPDX-License-Identifier: GPL-3.0-or-later
"""Talks to the iPhone: pairing, connection, live picture, touches, keys and buttons.

Everything runs on one asyncio loop in a background thread. The window calls the
public methods from the Qt thread and receives Qt signals back.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import platform
import secrets
import socket
import sys
import threading
import uuid
from pathlib import Path

from PySide6.QtCore import QObject, Signal

import android
import network
from commands import CommandError, find_app
from picture import to_bgra

log = logging.getLogger("phonepad")

DISPLAY_SERVICE = "com.apple.coredevice.displayservice"
FIRST_PICTURE_SECONDS = 25
RETRY_SECONDS = 4
PING_SECONDS = 6

# name -> (HID usage page, usage code, seconds held)
BUTTONS = {
    "home": (0x0C, 0x40, 0.05),
    "lock": (0x0C, 0x30, 0.05),
    "volume-up": (0x0C, 0xE9, 0.05),
    "volume-down": (0x0C, 0xEA, 0.05),
    "mute": (0x0C, 0xE2, 0.05),
}


def unrotate(u: float, v: float, rotation: int) -> tuple[float, float]:
    """Map a point on the picture as shown back to the phone's own upright screen.

    ``rotation`` is how far the picture was turned clockwise before being shown.
    """
    rotation %= 360
    if rotation == 90:
        return v, 1.0 - u
    if rotation == 180:
        return 1.0 - u, 1.0 - v
    if rotation == 270:
        return 1.0 - v, u
    return u, v


def to_hid(value: float) -> int:
    return max(0, min(65535, round(value * 65535)))


def explain(error: BaseException, cable: bool = False, vpn: bool = False) -> str:
    """A sentence the user can act on."""
    name = type(error).__name__
    text = str(error).strip()
    if type(error) is RuntimeError and text:
        return text  # ours, already written for the user
    low = f"{name} {text}".lower()
    if "developermode" in low or "developer mode" in low:
        return "Turn on Developer Mode: Settings > Privacy & Security > Developer Mode."
    if "pairingdialog" in low or "userdeniedpairing" in low:
        return "Unlock your iPhone and tap Trust. If it doesn't ask, unplug the cable and plug it in again."
    if "passwordprotected" in low or "locked" in low:
        return "Unlock your iPhone. Trying again."
    if "usbmux" in low:
        return "Windows can't reach Apple's USB driver. Open Apple Devices, or use Wi-Fi."
    if "nodevice" in low or "devicenotfound" in low or "no device" in low:
        if cable:
            return "iPhone not found. Plug it in, unlock it and tap Trust if it asks."
        where = "iPhone not found. Wake and unlock it, and check it's on the same Wi-Fi as this PC."
        return where + ("\n\nA VPN seems to be on. Turn it off, or allow local network access in it." if vpn else "")
    if "camera" in low or "microphone" in low or "media" in low and "use" in low:
        return ("Are you on a call? iOS blocks the picture while an app uses the microphone or camera. "
                "It connects by itself when you hang up or close that app.")
    if isinstance(error, (asyncio.TimeoutError, TimeoutError, OSError, EOFError)):
        return "Lost touch with the phone. Trying again."
    return text or name


def apple_driver_answers() -> bool:
    """Whether Apple's USB service is running. It comes with Apple Devices or iTunes."""
    if sys.platform != "win32":
        return True
    try:
        with socket.create_connection(("127.0.0.1", 27015), timeout=1):
            return True
    except OSError:
        return False


def apple_devices_installed() -> bool:
    packages = Path(os.environ.get("LOCALAPPDATA", "")) / "Packages"
    return any(any(packages.glob(f"AppleInc.{name}_*")) for name in ("AppleDevices", "iTunes"))


class _Viewer:
    """Stands in for a connected viewer, so the stream keeps asking for fresh pictures."""

    def __init__(self) -> None:
        self.wants_update = asyncio.Event()


def _build_stream_class():
    # Imported late: these modules are slow to load and the window should appear first.
    from pymobiledevice3.remote.core_device.hevc_av import HevcToBgraTranscoder
    from pymobiledevice3.remote.core_device.hid_service import (
        TOUCHSCREEN_STATE_CONTACT,
        TOUCHSCREEN_STATE_RELEASE,
    )
    from pymobiledevice3.remote.core_device.vnc_server import VncStreamServer, content_size

    class Transcoder(HevcToBgraTranscoder):
        """Scales while converting, so only the pixels the window needs are copied."""

        target_height = 0

        def _emit_frame(self, frame) -> None:
            data, width, height = to_bgra(frame, self.width, self.height, self.target_height)
            with contextlib.suppress(Exception):
                self._on_frame((data, width, height))

    class PhoneStream(VncStreamServer):
        """The library's screen stream, drawn in our window instead of served over the network."""

        def __init__(self, rsd, on_picture, target_height) -> None:
            super().__init__(rsd, bind="127.0.0.1", port=0, password=secrets.token_hex(4), decoder="av")
            self._transcoder_cls = Transcoder
            self._on_picture = on_picture
            self._target_height = target_height
            self._clients.add(_Viewer())
            self.crop = (1.0, 1.0)

        async def _handle_client(self, reader, writer) -> None:
            writer.close()  # nobody else may view or control the phone

        def _new_transcoder(self, vps, sps, pps):
            def on_frame(picture) -> None:
                if self._loop is None:
                    return
                self._latest_raw = picture
                self._loop.call_soon_threadsafe(self._broadcast_frame, *self._present(*picture))

            made = Transcoder(vps, sps, pps, on_frame=on_frame, on_decode_error=self._on_decode_error_from_worker)
            made.target_height = self._target_height()
            shown = content_size(made.width, made.height, self._display_size)
            self.crop = (shown[0] / made.width, shown[1] / made.height)
            return made

        def set_target_height(self, height: int) -> None:
            if self._transcoder is not None:
                self._transcoder.target_height = height

        def _present(self, bgra, width, height):
            return bgra, width, height, self._rotation

        def _broadcast_frame(self, bgra, width, height, rotation) -> None:
            super()._broadcast_frame(bgra, width, height, rotation)
            self._on_picture(bgra, width, height, self.crop, rotation % 360)

        async def touch(self, down: bool, x: int, y: int) -> None:
            await self._ensure_hid()
            state = TOUCHSCREEN_STATE_CONTACT if down else TOUCHSCREEN_STATE_RELEASE
            await self._uhs.send_touchscreen(state, x, y, service_id=self._touch_service_id)

        async def key(self, usages: list[int]) -> None:
            await self._ensure_keyboard()
            await self._uhs.send_keyboard(self._kb_service_id, usages)
            await asyncio.sleep(0.012)
            await self._uhs.send_keyboard(self._kb_service_id, [])
            await asyncio.sleep(0.008)

        async def button(self, name: str) -> None:
            if name == "apps":
                await self.button("home")
                name = "home"
            page, code, hold = BUTTONS[name]
            await self._send_hid_button(page, code, down=True)
            await asyncio.sleep(hold)
            await self._send_hid_button(page, code, down=False)

        async def open_app(self, name: str) -> None:
            from pymobiledevice3.remote.core_device.app_service import AppServiceService

            async with AppServiceService(self._rsd) as service:
                apps = await asyncio.wait_for(service.list_apps(include_app_clips=False), 20)
                await asyncio.wait_for(service.launch_application(find_app(apps, name), kill_existing=False), 20)
            await asyncio.sleep(1.2)

        async def reset(self) -> None:
            await self._stop_hid()

    return PhoneStream


class InputQueue:
    """Ordered input. Finger moves that have not been sent yet collapse into the newest one."""

    LIMIT = 400

    def __init__(self) -> None:
        self._items: list[tuple] = []
        self._ready = asyncio.Event()

    def put(self, item: tuple) -> None:
        if item[0] == "move" and self._items and self._items[-1][0] == "move":
            self._items[-1] = item
        elif len(self._items) < self.LIMIT or item[0] == "up":
            self._items.append(item)
        self._ready.set()

    async def get(self) -> tuple:
        while not self._items:
            self._ready.clear()
            await self._ready.wait()
        return self._items.pop(0)

    def clear(self) -> None:
        self._items.clear()


class Engine(QObject):
    # phase: loading, choose, apple, developer, unpaired, pairing, connecting, live, error
    state = Signal(str, str)
    code = Signal(str)  # digits to type on the iPhone, or the text of a QR code for Android
    picture = Signal()
    paired = Signal(str)
    told = Signal(str)  # news for the command bar
    ran = Signal(str)  # how a command line from the file went
    moved = Signal(str)  # Wi-Fi is ready, so use it from now on
    found_at = Signal(str)  # where the iPhone was on the network

    def __init__(self, mode: str = "wifi", udid: str = "", kind: str = "", guid: str = "",
                 address: str = "") -> None:
        super().__init__()
        self.mode = mode
        self.kind = kind  # iphone, android, or empty until the user chooses
        self.udid = udid  # the paired iPhone
        self.guid = guid  # the paired Android phone
        self.address = address  # where the iPhone was last time, as "host port"
        self.first_time = False  # the cable is only here to set up Wi-Fi
        self.latest = None  # (bytes, width, height, crop, rotation)
        self._picture_pending = False
        self._height = 1200
        self._stream = None
        self._want_pair = False
        self._used_adb = False
        self._was_live = False
        self._quit = False
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake: asyncio.Event | None = None
        self._input: InputQueue | None = None
        self._thread = threading.Thread(target=self._run, name="phone", daemon=True)

    # ----- called from the window ------------------------------------------

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._quit = True
        self._poke()
        self._thread.join(timeout=9)

    def set_mode(self, mode: str) -> None:
        self.mode = mode
        self.first_time = False
        self._want_pair = False
        self._poke()

    def set_up_by_cable(self) -> None:
        """Use the cable now and Wi-Fi from then on."""
        self.set_mode("usb")
        self.first_time = True

    def set_kind(self, kind: str) -> None:
        self.kind = kind
        self._want_pair = False
        self._poke()

    def pair(self) -> None:
        self._want_pair = True
        self._poke()

    def retry(self) -> None:
        self._want_pair = False
        self._poke()

    def set_picture_height(self, height: int) -> None:
        self._height = height
        if self._stream is not None:
            self._stream.set_target_height(height)

    def take_picture(self):
        self._picture_pending = False
        return self.latest

    def touch(self, kind: str, u: float, v: float, rotation: int) -> None:
        """``kind`` is down, move or up; ``u, v`` run 0..1 across the picture as shown."""
        x, y = unrotate(u, v, rotation)
        self._send((kind, to_hid(x), to_hid(y)))

    def key(self, usages: list[int]) -> None:
        self._send(("key", usages))

    def button(self, name: str) -> None:
        self._send(("button", name))

    def run(self, steps: list[tuple], rotation: int, from_file: bool = False) -> None:
        self._send(("steps", steps, rotation, from_file))

    def _send(self, item: tuple) -> None:
        if self._stream is not None and self._loop is not None and self._input is not None:
            self._loop.call_soon_threadsafe(self._input.put, item)

    def _poke(self) -> None:
        if self._loop is not None and self._wake is not None:
            with contextlib.suppress(RuntimeError):
                self._loop.call_soon_threadsafe(self._wake.set)

    # ----- background thread ------------------------------------------------

    def _run(self) -> None:
        try:
            asyncio.run(self._main())
        except Exception as error:
            log.exception("engine stopped")
            self.state.emit("error", explain(error))

    async def _main(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._wake = asyncio.Event()
        self._input = InputQueue()
        self.state.emit("loading", "Starting")
        await asyncio.to_thread(network.prepare)
        try:
            await self._loop_until_quit()
        finally:
            if self._used_adb:
                await android.stop_adb()

    async def _loop_until_quit(self) -> None:
        while not self._quit:
            self._wake.clear()
            is_android = self.kind == "android"
            self._used_adb = self._used_adb or is_android
            if not self.kind:
                self.state.emit("choose", "")
                await self._wake.wait()
                continue
            if self._want_pair:
                work = self._pair_android() if is_android else self._pair()
            elif self.mode == "wifi" and not (self.guid if is_android else self._paired()):
                self.state.emit("unpaired", "")
                await self._wake.wait()
                continue
            else:
                work = self._android_session() if is_android else self._session()
            await self._until_poked(work)

    async def _until_poked(self, work) -> None:
        """Run ``work`` until it ends, fails, or the window asks for something else."""
        self._was_live = False
        task = asyncio.create_task(work)
        poke = asyncio.create_task(self._wake.wait())
        try:
            await asyncio.wait({task, poke}, return_when=asyncio.FIRST_COMPLETED)
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
                return
            error = task.exception()
            if error is not None:
                log.warning("connection ended", exc_info=error)
                self._want_pair = False
                if self.first_time and self.mode == "usb" and self._was_live and self.udid in self._paired():
                    self.mode, self.first_time = "wifi", False  # the cable has done its job
                    return
                cable = self.mode == "usb"
                self.state.emit("error", explain(error, cable, not cable and await asyncio.to_thread(network.vpn_is_on)))
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(asyncio.shield(poke), RETRY_SECONDS)
        finally:
            poke.cancel()

    @staticmethod
    def _paired() -> list[str]:
        from pymobiledevice3.pair_records import iter_remote_paired_identifiers

        return sorted(set(iter_remote_paired_identifiers()))

    async def _pair(self) -> None:
        from pymobiledevice3.remote.tunnel_service import PairableHostInfo, serve_pairable_host

        self.code.emit("")
        self.state.emit("pairing", platform.node())
        # A fresh identity each time: a phone that remembers an older pairing with this
        # PC would otherwise not offer to pair again.
        host = PairableHostInfo(name=platform.node(), identifier=str(uuid.uuid4()).upper())
        result = await serve_pairable_host(host, pin_callback=self.code.emit)
        self._want_pair = False
        self.udid = result.peer_device.udid
        self.paired.emit(self.udid)
        log.info("paired")

    async def _pair_android(self) -> None:
        self.state.emit("pairing", platform.node())
        self.guid = await android.pair(self.code.emit)
        self._want_pair = False
        self.paired.emit(self.guid)

    async def _android_session(self) -> None:
        over_wifi = self.mode == "wifi"
        self.state.emit("connecting", "Looking for your phone " + ("over Wi-Fi" if over_wifi else "on the cable"))
        serial = await (android.connect(self.guid) if over_wifi else android.cabled())
        self.state.emit("connecting", "Starting the picture")
        first, on_picture = self._picture_sink()
        async with android.AndroidStream(serial, on_picture, lambda: self._height) as stream:
            await self._run_stream(stream, self._first_picture(first))

    @staticmethod
    async def _first_picture(first: asyncio.Event) -> None:
        try:
            await asyncio.wait_for(first.wait(), FIRST_PICTURE_SECONDS)
        except asyncio.TimeoutError:
            raise RuntimeError("No picture yet. Unlock your phone. Trying again.") from None
        await asyncio.Event().wait()

    def _tunnel(self):
        from pymobiledevice3.remote.userspace_tunnel import UserspaceRsdTunnel

        if self.mode == "usb":
            return UserspaceRsdTunnel(serial=None, autopair=True, remotepairing_fallback=False)
        known = self._paired()
        udid = self.udid if self.udid in known else known[-1]
        return UserspaceRsdTunnel(provider_factory=lambda: self._reach(udid))

    async def _reach(self, udid: str):
        """The iPhone over Wi-Fi: at its last address if it still answers there, otherwise by asking around."""
        from pymobiledevice3.remote.userspace_tunnel import _create_remotepairing_tunnel_provider as reach

        provider = None
        host, _, port = self.address.rpartition(" ")
        if host and port.isdigit():
            try:
                async with asyncio.timeout(3):
                    provider = await reach(udid, (host, int(port)))
            except Exception as error:  # moved, asleep, or another device has that address now
                log.info("not at its last address: %s", type(error).__name__)
        if provider is None:
            provider = await reach(udid)
        now = f"{provider.service.hostname} {provider.service.port}"
        if now != self.address:
            self.address = now
            self.found_at.emit(now)
        return provider

    async def _developer_mode(self) -> None:
        """iOS hides the Developer Mode switch until a computer asks for it. Ask, then wait for the user."""
        from pymobiledevice3.lockdown import create_using_usbmux
        from pymobiledevice3.services.amfi import AmfiService

        asked = ""  # the phone restarts along the way, and gets asked once only
        while True:
            try:
                async with asyncio.timeout(60):
                    lockdown = await create_using_usbmux(autopair=True)
                    try:
                        if await lockdown.get_developer_mode_status():
                            return
                        if asked != lockdown.udid:
                            await AmfiService(lockdown).reveal_developer_mode_option_in_ui()
                            asked = lockdown.udid
                            self.state.emit("developer", "")
                    finally:
                        await lockdown.close()
            except TimeoutError:
                if not asked:
                    raise RuntimeError("Unlock your iPhone and tap Trust. Trying again.") from None
            except Exception:
                if not asked:
                    raise
            await asyncio.sleep(3)

    async def _set_up_wifi_by_cable(self) -> None:
        """A phone that trusts this PC over the cable will also pair it for Wi-Fi, without asking."""
        from pymobiledevice3.exceptions import RemotePairingCompletedError
        from pymobiledevice3.lockdown import create_using_usbmux
        from pymobiledevice3.remote.tunnel_service import RemotePairingLockdownService

        try:
            async with asyncio.timeout(60):
                lockdown = await create_using_usbmux(autopair=True)
                try:
                    if lockdown.udid not in self._paired():
                        service = await RemotePairingLockdownService.create(lockdown)
                        try:
                            with contextlib.suppress(RemotePairingCompletedError):
                                await service.connect(autopair=True)
                        finally:
                            await service.close()
                    if lockdown.udid in self._paired() and self.udid != lockdown.udid:
                        self.udid = lockdown.udid
                        self.paired.emit(self.udid)
                        self.told.emit("Wi-Fi is set up")
                finally:
                    await lockdown.close()
        except Exception:
            # The cable connection below reports its own problems; this is a bonus.
            log.warning("Wi-Fi was not set up over the cable", exc_info=True)

    async def _session(self) -> None:
        from pymobiledevice3.exceptions import AlreadyMountedError
        from pymobiledevice3.services.mobile_image_mounter import auto_mount

        if self.mode == "usb" and not await asyncio.to_thread(apple_driver_answers):
            self.state.emit("apple", "installed" if apple_devices_installed() else "missing")
            while not await asyncio.to_thread(apple_driver_answers):
                await asyncio.sleep(2)
        where = "over Wi-Fi" if self.mode == "wifi" else "over USB"
        self.state.emit("connecting", f"Looking for your iPhone {where}")
        if self.mode == "usb":
            await self._developer_mode()
            await self._set_up_wifi_by_cable()
        for attempt in range(2):
            async with self._tunnel() as rsd:
                if DISPLAY_SERVICE in (rsd.peer_info or {}).get("Services", {}):
                    await self._show(rsd)
                    return
                if attempt:
                    raise RuntimeError("The iPhone isn't offering its screen. Restart it and try again.")
                self.state.emit("connecting", "Preparing your iPhone. The first time takes a minute.")
                try:
                    await auto_mount(rsd)
                except AlreadyMountedError:
                    # An older image, from another tool, that has no screen service.
                    await auto_mount(rsd, replace=True)

    async def _show(self, rsd) -> None:
        self.state.emit("connecting", "Starting the picture")
        first, on_picture = self._picture_sink()
        stream = _build_stream_class()(rsd, on_picture, lambda: self._height)
        await self._run_stream(stream, self._watch(rsd, first))

    def _picture_sink(self):
        first = asyncio.Event()

        def on_picture(data, width, height, crop, rotation) -> None:
            self.latest = (data, width, height, crop, rotation)
            if not first.is_set():
                first.set()
                self._was_live = True
                self.state.emit("live", "")
                if self.first_time and self.udid in self._paired():
                    self.moved.emit("wifi")
                    self.told.emit("Wi-Fi is set up. You can unplug.")
            if not self._picture_pending:
                self._picture_pending = True
                self.picture.emit()

        return first, on_picture

    async def _run_stream(self, stream, watching) -> None:
        """Show and control one phone until it goes away."""
        serve = asyncio.create_task(stream.serve())
        watch = asyncio.create_task(watching)
        feed = asyncio.create_task(self._feed(stream))
        self._input.clear()
        self._stream = stream
        try:
            done, _ = await asyncio.wait({serve, watch, feed}, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
            raise ConnectionError("The picture stopped.")
        finally:
            self._stream = None
            for task in (watch, feed, serve):
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await asyncio.wait_for(task, 8)

    @staticmethod
    async def _watch(rsd, first: asyncio.Event) -> None:
        """End the session when the phone goes quiet; the stream itself would wait for ever."""
        from pymobiledevice3.remote.core_device.device_info import DeviceInfoService

        try:
            await asyncio.wait_for(first.wait(), FIRST_PICTURE_SECONDS)
        except asyncio.TimeoutError:
            raise RuntimeError("No picture yet. Unlock your iPhone. Trying again.") from None
        missed = 0
        while True:
            await asyncio.sleep(PING_SECONDS)
            try:
                async with asyncio.timeout(PING_SECONDS):
                    async with DeviceInfoService(rsd) as info:
                        await info.get_display_info()
                missed = 0
            except Exception:
                missed += 1
                if missed >= 3:
                    raise ConnectionError("The iPhone stopped answering.") from None

    async def _feed(self, stream) -> None:
        """Deliver input in order. A failed item is retried once on a fresh connection."""
        while True:
            kind, *args = await self._input.get()
            if kind == "steps":
                steps, rotation, from_file = args
                outcome = await self._run_steps(stream, steps, rotation)
                if from_file:
                    self.ran.emit(outcome)
                continue
            for attempt in range(2):
                try:
                    if kind in ("down", "move", "up"):
                        await stream.touch(kind != "up", *args)
                    elif kind == "key":
                        await stream.key(*args)
                    else:
                        await stream.button(*args)
                    break
                except Exception:
                    log.warning("%s was not delivered", kind, exc_info=True)
                    if attempt == 0:
                        await stream.reset()

    async def _run_steps(self, stream, steps: list[tuple], rotation: int) -> str:
        self.told.emit("Running")
        outcome = await self._steps(stream, steps, rotation)
        self.told.emit(outcome)
        return outcome

    async def _steps(self, stream, steps: list[tuple], rotation: int) -> str:
        for number, (kind, *args) in enumerate(steps, 1):
            try:
                if kind == "wait":
                    await asyncio.sleep(args[0])
                elif kind == "keys":
                    await stream.key(args[0])
                elif kind == "button":
                    await stream.button(args[0])
                    await asyncio.sleep(0.1)
                elif kind == "open":
                    await stream.open_app(args[0])
                else:
                    await self._drag(stream, rotation, *args)
            except CommandError as error:
                return f"Stopped: {error}"
            except Exception as error:
                log.warning("step %d (%s) failed", number, kind, exc_info=True)
                await stream.reset()
                return f"Stopped at step {number}: {explain(error)}"
        return "Done"

    @staticmethod
    async def _drag(stream, rotation: int, x1, y1, x2, y2, seconds: float) -> None:
        def at(t: float) -> tuple[int, int]:
            x, y = unrotate((x1 + (x2 - x1) * t) / 100, (y1 + (y2 - y1) * t) / 100, rotation)
            return to_hid(x), to_hid(y)

        moves = 0 if (x1, y1) == (x2, y2) else 18
        try:
            await stream.touch(True, *at(0))
            if not moves:
                await asyncio.sleep(seconds)
            for i in range(1, moves + 1):
                await asyncio.sleep(seconds / moves)
                await stream.touch(True, *at(i / moves))
        finally:
            await stream.touch(False, *at(1))
        await asyncio.sleep(0.15)
