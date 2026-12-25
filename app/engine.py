# SPDX-License-Identifier: GPL-3.0-or-later
"""Talks to the iPhone: pairing, connection, live picture, touches, keys and buttons.

Everything runs on one asyncio loop in a background thread. The window calls the
public methods from the Qt thread and receives Qt signals back.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import platform
import secrets
import threading
import uuid

from PySide6.QtCore import QObject, Signal

from commands import CommandError, find_app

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


def explain(error: BaseException) -> str:
    """A sentence the user can act on."""
    name = type(error).__name__
    text = str(error).strip()
    low = f"{name} {text}".lower()
    if "developermode" in low or "developer mode" in low:
        return "Turn on Developer Mode: Settings > Privacy & Security > Developer Mode."
    if "passwordprotected" in low or "locked" in low:
        return "Unlock your iPhone. Trying again."
    if "usbmux" in low:
        return "Windows can't reach Apple's USB driver. Open Apple Devices, or use Wi-Fi."
    if "nodevice" in low or "devicenotfound" in low or "no device" in low:
        return "iPhone not found. Unlock it and check it's on the same Wi-Fi as this PC."
    if "camera" in low or "microphone" in low or "media" in low and "use" in low:
        return "The iPhone is using its camera or microphone. Close that app. Trying again."
    if isinstance(error, (asyncio.TimeoutError, TimeoutError, OSError)):
        return "Lost touch with the iPhone. Trying again."
    return text or name


def allow_ipv4_only() -> None:
    """Let discovery work on PCs where IPv6 is turned off; the library insists on both."""
    from pymobiledevice3 import bonjour

    async def open_sockets():
        queue: asyncio.Queue = asyncio.Queue()
        opened, error = [], None
        for bind in (bonjour._bind_ipv4, bonjour._bind_ipv6_all_ifaces):
            try:
                opened.append(await bind(queue))
            except OSError as caught:
                error = caught
        if not opened:
            raise error
        return opened, queue

    bonjour._open_mdns_sockets = open_sockets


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
            scale = min(1.0, self.target_height / self.height) if self.target_height else 1.0
            width = max(16, round(self.width * scale / 8) * 8)
            height = max(16, round(self.height * scale / 2) * 2)
            shown = frame.reformat(width=width, height=height, format="bgra", interpolation="AREA")
            plane = shown.planes[0]
            data = bytes(plane)
            row = width * 4
            if plane.line_size != row:
                data = b"".join(
                    data[i * plane.line_size : i * plane.line_size + row] for i in range(height)
                )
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
            page, code, hold = BUTTONS[name]
            await self._send_hid_button(page, code, down=True)
            await asyncio.sleep(hold)
            await self._send_hid_button(page, code, down=False)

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
    # phase: loading, unpaired, pairing, connecting, live, error
    state = Signal(str, str)
    code = Signal(str)
    picture = Signal()
    paired = Signal(str)
    told = Signal(str)  # how a command line went

    def __init__(self, mode: str = "wifi", udid: str = "") -> None:
        super().__init__()
        self.mode = mode
        self.udid = udid
        self.latest = None  # (bytes, width, height, crop, rotation)
        self._picture_pending = False
        self._height = 1200
        self._stream = None
        self._want_pair = False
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

    def run(self, steps: list[tuple], rotation: int) -> None:
        self._send(("steps", steps, rotation))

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
        allow_ipv4_only()
        while not self._quit:
            self._wake.clear()
            if self._want_pair:
                work = self._pair()
            elif self.mode == "wifi" and not self._paired():
                self.state.emit("unpaired", "")
                await self._wake.wait()
                continue
            else:
                work = self._session()
            await self._until_poked(work)

    async def _until_poked(self, work) -> None:
        """Run ``work`` until it ends, fails, or the window asks for something else."""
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
                self.state.emit("error", explain(error))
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

    def _tunnel(self):
        from pymobiledevice3.remote.userspace_tunnel import UserspaceRsdTunnel

        if self.mode == "usb":
            return UserspaceRsdTunnel(serial=None, autopair=True, remotepairing_fallback=False)
        known = self._paired()
        udid = self.udid if self.udid in known else known[-1]
        return UserspaceRsdTunnel(serial=udid, autopair=False, remotepairing=True)

    async def _session(self) -> None:
        from pymobiledevice3.services.mobile_image_mounter import auto_mount

        where = "over Wi-Fi" if self.mode == "wifi" else "over USB"
        self.state.emit("connecting", f"Looking for your iPhone {where}")
        for attempt in range(2):
            async with self._tunnel() as rsd:
                if DISPLAY_SERVICE in (rsd.peer_info or {}).get("Services", {}):
                    await self._show(rsd)
                    return
                if attempt:
                    raise RuntimeError("The iPhone isn't offering its screen. Restart it and try again.")
                self.state.emit("connecting", "Preparing your iPhone. The first time takes a minute.")
                await auto_mount(rsd)

    async def _show(self, rsd) -> None:
        self.state.emit("connecting", "Starting the picture")
        first = asyncio.Event()

        def on_picture(data, width, height, crop, rotation) -> None:
            self.latest = (data, width, height, crop, rotation)
            if not first.is_set():
                first.set()
                self.state.emit("live", "")
            if not self._picture_pending:
                self._picture_pending = True
                self.picture.emit()

        stream = _build_stream_class()(rsd, on_picture, lambda: self._height)
        serve = asyncio.create_task(stream.serve())
        watch = asyncio.create_task(self._watch(rsd, first))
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
                await self._run_steps(stream, *args)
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
                        await stream._stop_hid()

    async def _run_steps(self, stream, steps: list[tuple], rotation: int) -> None:
        self.told.emit("Running")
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
                    await self._open_app(stream._rsd, args[0])
                else:
                    await self._drag(stream, rotation, *args)
            except CommandError as error:
                self.told.emit(f"Stopped: {error}")
                return
            except Exception as error:
                log.warning("step %d (%s) failed", number, kind, exc_info=True)
                await stream._stop_hid()
                self.told.emit(f"Stopped at step {number}: {explain(error)}")
                return
        self.told.emit("Done")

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

    async def _open_app(self, rsd, name: str) -> None:
        from pymobiledevice3.remote.core_device.app_service import AppServiceService

        async with AppServiceService(rsd) as service:
            apps = await asyncio.wait_for(service.list_apps(include_app_clips=False), 20)
            bundle = find_app(apps, name)
            await asyncio.wait_for(service.launch_application(bundle, kill_existing=False), 20)
        await asyncio.sleep(1.2)
