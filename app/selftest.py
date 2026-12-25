# SPDX-License-Identifier: GPL-3.0-or-later
"""PhonePad.exe --self-test FILE: checks that the packaged app has all its parts. Used by the build."""

import asyncio
import sys
import time
import traceback
from fractions import Fraction


def _video() -> None:
    import av

    from engine import _build_stream_class

    shown = []

    class Service:
        address = ("127.0.0.1", 0)

    class Device:
        service = Service()

    async def go() -> None:
        stream = _build_stream_class()(Device(), lambda *a: shown.append(a), lambda: 400)
        stream._loop = asyncio.get_running_loop()
        encoder = av.CodecContext.create("libx265", "w")
        encoder.width, encoder.height, encoder.pix_fmt = 448, 960, "yuv420p"
        encoder.time_base = Fraction(1, 30)
        encoder.options = {"x265-params": "log-level=none:bframes=0:repeat-headers=1", "tune": "zerolatency"}
        packets = []
        for number in range(8):
            frame = av.VideoFrame(448, 960, "yuv420p")
            for plane, level in zip(frame.planes, (120, 128, 128)):
                plane.update(bytes([level]) * plane.buffer_size)
            frame.pts = number
            packets += [bytes(p) for p in encoder.encode(frame)]
        packets += [bytes(p) for p in encoder.encode(None)]
        parts = [n for n in packets[0].replace(b"\0\0\0\1", b"\0\0\1").split(b"\0\0\1") if n]
        kinds = {(n[0] >> 1) & 63: n for n in parts}
        decoder = stream._new_transcoder(kinds[32], kinds[33], kinds[34])
        for packet in packets:
            decoder.feed(packet)
        end = time.monotonic() + 10
        while len(shown) < 5 and time.monotonic() < end:
            await asyncio.sleep(0.05)
        decoder.close()

    asyncio.run(go())
    assert shown, "no picture came out of the decoder"


def _phone_parts() -> None:
    # What a real connection loads along the way.
    import pymobiledevice3.remote.core_device.app_service
    import pymobiledevice3.remote.core_device.device_info
    import pymobiledevice3.remote.core_device.display_service
    import pymobiledevice3.remote.userspace_tunnel
    import pymobiledevice3.services.amfi
    import pymobiledevice3.services.cryptexd
    import pymobiledevice3.services.mobile_image_mounter  # noqa: F401


def _pairing() -> None:
    """Offer to pair for a moment: opens the port and announces it on the network."""
    from pymobiledevice3.remote.tunnel_service import PairableHostInfo, serve_pairable_host

    try:
        asyncio.run(serve_pairable_host(PairableHostInfo(name="self-test"), timeout=2))
    except (asyncio.TimeoutError, TimeoutError):
        pass


def _discovery() -> None:
    from engine import Engine
    from pymobiledevice3 import bonjour

    Engine._paired()
    asyncio.run(bonjour.browse_remotepairing(timeout=1))


def _android() -> None:
    import android

    assert (android.TOOLS / "scrcpy-server").is_file(), "scrcpy-server is missing"

    async def go() -> None:
        assert "Android Debug Bridge" in await android.adb("version")
        await android.start_adb()
        assert "List of devices" in await android.adb("devices")
        await android.stop_adb()

    asyncio.run(go())


def run(path: str) -> int:
    import network

    network.prepare()
    lines, bad = [], 0
    for check in (_video, _phone_parts, _pairing, _discovery, _android):
        try:
            check()
            lines.append(f"ok {check.__name__}")
        except Exception:
            bad += 1
            lines.append(f"FAILED {check.__name__}\n{traceback.format_exc()}")
    with open(path, "w", encoding="utf-8") as out:
        out.write("\n".join([sys.version, *lines]) + "\n")
    return 1 if bad else 0
