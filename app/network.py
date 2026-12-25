# SPDX-License-Identifier: GPL-3.0-or-later
"""Being found by the phone: which addresses to offer, how often to announce, and the firewall."""

from __future__ import annotations

import asyncio
import contextlib
import re
import socket
import subprocess
import sys

VIRTUAL = re.compile(
    r"vethernet|hyper-v|wsl|vmware|virtualbox|docker|\btap\b|tap-|wintun|wireguard|openvpn|proton|nordlynx|tailscale|"
    r"zerotier|hamachi|\bvpn\b|npcap|loopback|bluetooth", re.I)
RULE = "PhonePad"


def reachable(adapters) -> list[tuple[int, str]]:
    """Addresses a phone on the same Wi-Fi can reach, leaving out VPNs and virtual machines."""
    real, rest = [], []
    for adapter in adapters:
        for ip in adapter.ips:
            if not isinstance(ip.ip, str) or ip.ip.startswith(("127.", "0.")):
                continue
            label = f"{adapter.nice_name} {ip.nice_name}"
            poor = ip.ip.startswith("169.254.") or VIRTUAL.search(label)
            (rest if poor else real).append((socket.AF_INET, ip.ip))
    return real or rest


def prepare() -> None:
    """Adjust the library's network discovery. Call once, before using it."""
    import ifaddr
    from pymobiledevice3 import bonjour
    from pymobiledevice3.remote import tunnel_service

    async def open_sockets():
        # The library insists on IPv6, which some PCs have turned off.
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

    class Announcer(bonjour.MDNSResponder):
        """Announces itself every two seconds, so a phone that starts looking later still sees it."""

        def __init__(self, *args, **kwargs) -> None:
            kwargs.setdefault("addresses", reachable(ifaddr.get_adapters()) or None)
            super().__init__(*args, **kwargs)
            self._again: asyncio.Task | None = None

        async def __aenter__(self):
            await super().__aenter__()
            self._again = asyncio.create_task(self._keep_announcing())
            return self

        async def _keep_announcing(self) -> None:
            while True:
                await asyncio.sleep(2)
                self._announce()

        async def __aexit__(self, *exc) -> None:
            if self._again:
                self._again.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await self._again
            await super().__aexit__(*exc)

    bonjour._open_mdns_sockets = open_sockets
    tunnel_service.MDNSResponder = Announcer


def firewall_commands(program: str) -> list[list[str]]:
    """Replace any rule for this program, blocks included, with one that lets in the local network only."""
    netsh = ["netsh", "advfirewall", "firewall"]
    return [
        [*netsh, "delete", "rule", "name=all", "dir=in", f"program={program}"],
        [*netsh, "add", "rule", f"name={RULE}", "dir=in", "action=allow", f"program={program}", "profile=any",
         "remoteip=localsubnet", "enable=yes"],
    ]


def allow_in_firewall() -> int:
    """Runs in the copy Windows started with permission: PhonePad.exe --allow-firewall."""
    code = 1
    for command in firewall_commands(sys.executable):
        # The first may find nothing to delete, which is fine. The second decides.
        code = subprocess.run(command, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode
    return code


def ask_for_firewall() -> bool:
    """Show Windows' own permission prompt. False when the user says no."""
    if sys.platform != "win32":
        return False
    import ctypes

    args = "--allow-firewall" if getattr(sys, "frozen", False) else f'"{sys.argv[0]}" --allow-firewall'
    return ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, args, None, 0) > 32
