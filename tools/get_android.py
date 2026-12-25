# SPDX-License-Identifier: GPL-3.0-or-later
"""Downloads the Android parts into app/android: scrcpy's server and adb. Each must match its checksum."""
import hashlib
import io
import sys
import urllib.request
import zipfile
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "app/android"
TOOLS = "https://dl.google.com/android/repository/platform-tools_r37.0.4-"
SERVER = ("https://github.com/Genymobile/scrcpy/releases/download/v5.2/scrcpy-server-v5.2",
          "24c077cb675b72adfa759e9d46a561585201a999fba172e196de85c71aae7e56")
SCRCPY_LICENSE = "https://raw.githubusercontent.com/Genymobile/scrcpy/v5.2/LICENSE"
ADB = {
    "win32": (TOOLS + "win.zip", "03970b47fa3fa4115287c1ed1a47226bbee4d7af467abf42b31ddcdbac02722a",
              ("adb.exe", "AdbWinApi.dll", "AdbWinUsbApi.dll")),
    "linux": (TOOLS + "linux.zip", "dc3b78d8707b2163a510bc6a4715315e7735df71282d5112544fceeb96ad9ec8", ("adb",)),
}


def fetch(url: str, sha256: str | None = None) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as response:
        data = response.read()
    if sha256 and hashlib.sha256(data).hexdigest() != sha256:
        raise SystemExit(f"Wrong checksum: {url}")
    return data


OUT.mkdir(parents=True, exist_ok=True)
(OUT / "scrcpy-server").write_bytes(fetch(*SERVER))
(OUT / "scrcpy-LICENSE.txt").write_bytes(fetch(SCRCPY_LICENSE))
url, sha256, names = ADB[sys.platform]
with zipfile.ZipFile(io.BytesIO(fetch(url, sha256))) as archive:
    for name in names:
        (OUT / name).write_bytes(archive.read(f"platform-tools/{name}"))
        (OUT / name).chmod(0o755)
    (OUT / "adb-NOTICE.txt").write_bytes(archive.read("platform-tools/NOTICE.txt"))
print("Android parts are in", OUT)
