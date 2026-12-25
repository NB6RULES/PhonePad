# SPDX-License-Identifier: GPL-3.0-or-later
"""The Android side: pairing by QR code, connecting, live picture and input.

Uses adb, and the server from scrcpy (https://github.com/Genymobile/scrcpy, Apache-2.0), which
runs on the phone only while PhonePad is connected. Both are bundled in the ``android`` folder.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import secrets
import shutil
import struct
import subprocess
import sys
from pathlib import Path

from commands import CommandError

log = logging.getLogger("phonepad.android")

TOOLS = Path(__file__).resolve().parent / "android"
SERVER_VERSION = "5.2"
ON_PHONE = "/data/local/tmp/phonepad-server.jar"
PAIRING = "_adb-tls-pairing._tcp.local."
CONNECT = "_adb-tls-connect._tcp.local."
# Our own adb server, so an adb from Android Studio is left alone.
ADB_PORT = os.environ.get("PHONEPAD_ADB_PORT", "5038")

SESSION, CONFIG = 1 << 63, 1 << 62
DOWN, UP, MOVE = 0, 1, 2
FINGER = -2 & (1 << 64) - 1
KEYCODES = {
    "home": 3, "back": 4, "apps": 187, "volume-up": 24, "volume-down": 25, "lock": 26, "mute": 164,
}
SHIFT, ALT, CTRL = 0x41, 0x12, 0x3000  # meta state, each with its left key
MODIFIERS = {0xE1: SHIFT, 0xE2: ALT, 0xE3: CTRL}


def keycode_for_usage(usage: int) -> int | None:
    """Android key code for a USB keyboard usage."""
    if 0x04 <= usage <= 0x1D:
        return 29 + usage - 0x04  # A to Z
    if 0x1E <= usage <= 0x26:
        return 8 + usage - 0x1E  # 1 to 9
    return {
        0x27: 7, 0x28: 66, 0x29: 111, 0x2A: 67, 0x2B: 61, 0x2C: 62, 0x2D: 69, 0x2E: 70, 0x2F: 71, 0x30: 72,
        0x31: 73, 0x33: 74, 0x34: 75, 0x35: 68, 0x36: 55, 0x37: 56, 0x38: 76, 0x4A: 122, 0x4B: 92, 0x4C: 112,
        0x4D: 123, 0x4E: 93, 0x4F: 22, 0x50: 21, 0x51: 20, 0x52: 19,
    }.get(usage)


def key_messages(usages: list[int]) -> bytes:
    meta = 0
    codes = []
    for usage in usages:
        if usage in MODIFIERS:
            meta |= MODIFIERS[usage]
        elif (code := keycode_for_usage(usage)) is not None:
            codes.append(code)
    return b"".join(struct.pack(">BBiii", 0, action, code, 0, meta) for code in codes for action in (DOWN, UP))


def touch_message(action: int, x: int, y: int, size: tuple[int, int]) -> bytes:
    """``x`` and ``y`` run 0..65535 across the picture."""
    width, height = size
    return struct.pack(
        ">BBQiiHHHii", 2, action, FINGER, min(width - 1, x * width // 65535), min(height - 1, y * height // 65535),
        width, height, 0 if action == UP else 0xFFFF, 0, 0,
    )


def adb_path() -> str:
    own = TOOLS / ("adb.exe" if os.name == "nt" else "adb")
    found = str(own) if own.is_file() else shutil.which("adb")
    if not found:
        raise RuntimeError("Android support is missing from this copy of PhonePad.")
    return found


async def adb(*args: str, timeout: float = 20, check: bool = True) -> str:
    env = {**os.environ, "ANDROID_ADB_SERVER_PORT": ADB_PORT}
    process = await asyncio.create_subprocess_exec(
        adb_path(), *args, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )
    try:
        out, _ = await asyncio.wait_for(process.communicate(), timeout)
    except BaseException:
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        raise
    text = out.decode("utf-8", "replace").strip()
    if check and process.returncode:
        raise RuntimeError(text.splitlines()[-1] if text else "adb failed")
    return text


async def start_adb() -> None:
    """Start the background server with nothing attached: a pipe it inherits would never close."""
    process = await asyncio.create_subprocess_exec(
        adb_path(), "start-server", env={**os.environ, "ANDROID_ADB_SERVER_PORT": ADB_PORT},
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )
    await asyncio.wait_for(process.wait(), 25)


async def stop_adb() -> None:
    with contextlib.suppress(Exception):
        await adb("kill-server", timeout=4, check=False)


async def _find(service: str, wanted, timeout: float) -> tuple[str, list[str]]:
    """Wait for a phone on the network. Returns its service name and host:port addresses."""
    from pymobiledevice3 import bonjour

    end = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < end:
        for answer in await bonjour.browse_service(service, timeout=2):
            name = str(answer.instance).split("._adb-tls")[0]
            hosts = [a.full_ip for a in answer.addresses if ":" not in a.full_ip]
            if hosts and wanted(name):
                return name, [f"{host}:{answer.port}" for host in hosts]
    raise RuntimeError("Android phone not found. Unlock it and check Wireless debugging is on.")


async def pair(show) -> str:
    """Show a QR code, wait for a phone to scan it, pair, and return the phone's service name."""
    await start_adb()
    name, password = f"phonepad-{secrets.token_hex(4)}", secrets.token_hex(6)
    show(f"WIFI:T:ADB;S:{name};P:{password};;")
    _, addresses = await _find(PAIRING, lambda n: n == name, 300)
    problem = "Pairing failed. Try again."
    for address in addresses:
        text = await adb("pair", address, password, timeout=30, check=False)
        found = re.search(r"guid=([^\]\s]+)", text)
        if "Successfully paired" in text and found:
            return found.group(1)
        problem = "Pairing failed. Show a new code and scan it again."
        log.warning("adb pair: %s", text.replace(password, "***"))
    raise RuntimeError(problem)


async def connect(guid: str) -> str:
    """Connect to a paired phone over Wi-Fi and return its adb serial."""
    await start_adb()
    _, addresses = await _find(CONNECT, lambda n: n.startswith(guid), 25)
    for address in addresses:
        text = await adb("connect", address, check=False)
        if "connected to" in text and "cannot" not in text:
            return address
        log.warning("adb connect: %s", text)
    raise RuntimeError("The phone refused the connection. Pair it again.")


async def cabled() -> str:
    """The adb serial of the phone on the cable."""
    await start_adb()
    for _ in range(4):
        rows = [line.split() for line in (await adb("devices")).splitlines()[1:] if line.strip()]
        rows = [row for row in rows if ":" not in row[0] and "._adb-tls" not in row[0]]
        if any(row[1] == "device" for row in rows):
            return next(row[0] for row in rows if row[1] == "device")
        if rows and rows[0][1] == "unauthorized":
            raise RuntimeError("Tap Allow on your phone to trust this PC.")
        await asyncio.sleep(1)
    raise RuntimeError("No Android phone on the cable. Turn on USB debugging in Developer options.")


class AndroidStream:
    """One connection to a phone. Offers the same calls as the iPhone's stream."""

    def __init__(self, serial: str, on_picture, target_height) -> None:
        self.serial = serial
        self._on_picture = on_picture
        self._target_height = target_height
        self._height = 0
        self.size = (0, 0)
        self._server = self._video = self._control = None
        self._port = ""
        self._tasks: list[asyncio.Task] = []

    async def __aenter__(self) -> AndroidStream:
        try:
            await self._open()
        except BaseException:
            await self.close()
            raise
        return self

    async def __aexit__(self, *_exc) -> None:
        await self.close()

    async def _open(self) -> None:
        await adb("-s", self.serial, "push", str(TOOLS / "scrcpy-server"), ON_PHONE, timeout=60)
        scid = f"{secrets.randbits(31):08x}"
        self._port = await adb("-s", self.serial, "forward", "tcp:0", f"localabstract:scrcpy_{scid}")
        self._server = await asyncio.create_subprocess_exec(
            adb_path(), "-s", self.serial, "shell", f"CLASSPATH={ON_PHONE}", "app_process", "/",
            "com.genymobile.scrcpy.Server", SERVER_VERSION, f"scid={scid}", "tunnel_forward=true", "audio=false",
            "video_codec=h264", "max_size=1920", "max_fps=60", "video_bit_rate=8000000", "clipboard_autosync=false",
            "stay_awake=true", "cleanup=true",
            env={**os.environ, "ANDROID_ADB_SERVER_PORT": ADB_PORT},
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        self._tasks.append(asyncio.create_task(self._log_server()))
        self._video = await self._first_socket()
        self._control = await asyncio.open_connection("127.0.0.1", int(self._port))
        self._tasks.append(asyncio.create_task(self._drain(self._control[0])))
        await asyncio.wait_for(self._video[0].readexactly(64 + 4), 15)  # phone name, codec

    async def _first_socket(self):
        # adb accepts at once, even before the server listens; the first byte says it is really there.
        for _ in range(100):
            if self._server.returncode is not None:
                break
            with contextlib.suppress(OSError, asyncio.IncompleteReadError):
                reader, writer = await asyncio.open_connection("127.0.0.1", int(self._port), limit=1 << 22)
                try:
                    await asyncio.wait_for(reader.readexactly(1), 5)
                    return reader, writer
                except BaseException:
                    writer.close()
                    raise
            await asyncio.sleep(0.1)
        raise RuntimeError("The phone didn't start sending its screen. Unlock it. Trying again.")

    async def _log_server(self) -> None:
        async for line in self._server.stdout:
            log.info("phone: %s", line.decode("utf-8", "replace").rstrip())

    @staticmethod
    async def _drain(reader) -> None:
        with contextlib.suppress(OSError):
            while await reader.read(65536):
                pass

    async def serve(self) -> None:
        """Decode pictures until the phone goes away."""
        import av

        from picture import to_bgra

        def decoder():
            made = av.CodecContext.create("h264", "r")
            made.thread_count = 1  # more threads would hold frames back
            return made

        codec, config = decoder(), b""
        reader = self._video[0]
        while True:
            head = await reader.readexactly(12)
            flags, length = struct.unpack(">QI", head)
            if flags & SESSION:  # the screen turned or changed size
                self.size = struct.unpack(">II", head[4:])
                codec, config = decoder(), b""
                continue
            data = await reader.readexactly(length)
            if flags & CONFIG:
                config = data
                continue
            data, config = config + data, b""
            try:
                frames = codec.decode(av.Packet(data))
            except av.error.FFmpegError as error:
                log.info("skipped a damaged picture: %s", error)
                continue
            for frame in frames:
                bgra, width, height = to_bgra(frame, frame.width, frame.height, self._height or self._target_height())
                self._on_picture(bgra, width, height, (1.0, 1.0), 0)

    async def close(self) -> None:
        for task in self._tasks:
            task.cancel()
        for pair_ in (self._control, self._video):
            if pair_:
                pair_[1].close()
        if self._server and self._server.returncode is None:
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._server.wait(), 1.5)  # it tidies up when the sockets close
            with contextlib.suppress(ProcessLookupError):
                self._server.kill()
        if self._port:
            with contextlib.suppress(Exception):
                await adb("-s", self.serial, "forward", "--remove", f"tcp:{self._port}", timeout=4)

    # ----- input

    async def _send(self, message: bytes) -> None:
        self._control[1].write(message)
        await self._control[1].drain()

    def set_target_height(self, height: int) -> None:
        self._height = height

    async def touch(self, down: bool, x: int, y: int) -> None:
        if not self.size[0]:
            return
        action = UP if not down else MOVE if getattr(self, "_touching", False) else DOWN
        self._touching = down
        await self._send(touch_message(action, x, y, self.size))

    async def key(self, usages: list[int]) -> None:
        await self._send(key_messages(usages))
        await asyncio.sleep(0.006)

    async def button(self, name: str) -> None:
        code = KEYCODES[name]
        for action in (DOWN, UP):
            await self._send(struct.pack(">BBiii", 0, action, code, 0, 0))
            await asyncio.sleep(0.04)

    async def open_app(self, name: str) -> None:
        # A name with a dot is a package; anything else is looked up by the app's name.
        wanted = (name if re.fullmatch(r"[\w]+(\.[\w]+)+", name) else f"?{name}").encode()
        if len(wanted) > 255:
            raise CommandError("that name is too long")
        await self._send(struct.pack(">BB", 16, len(wanted)) + wanted)
        await asyncio.sleep(2)

    async def reset(self) -> None:
        self._touching = False
