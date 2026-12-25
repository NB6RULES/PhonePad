# SPDX-License-Identifier: GPL-3.0-or-later
"""Builds dist/PhonePad.zip, the file people download and the app updates from."""
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def build(target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    installer = (ROOT / "Install PhonePad.bat").read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("PhonePad/Install PhonePad.bat", installer)
        archive.write(ROOT / "README.md", "PhonePad/README.md")
        archive.write(ROOT / "LICENSE", "PhonePad/LICENSE.txt")
        for item in sorted((ROOT / "app").iterdir()):
            if item.is_file() and item.suffix != ".pyc":
                archive.write(item, f"PhonePad/app/{item.name}")
    return target


if __name__ == "__main__":
    print(build(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist/PhonePad.zip"))
