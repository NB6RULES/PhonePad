# SPDX-License-Identifier: GPL-3.0-or-later
# Builds dist/PhonePad/PhonePad.exe:  pyinstaller packaging/phonepad.spec
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

ROOT = Path(SPECPATH).parent
APP = ROOT / "app"
version = (APP / "VERSION").read_text().strip()

datas = [(str(APP / "VERSION"), "."), (str(ROOT / "LICENSE"), "licenses")]
datas.append((str(APP / "android"), "android"))  # from tools/get_android.py
if (ROOT / "build/notices").is_dir():
    datas.append((str(ROOT / "build/notices"), "licenses/third-party"))
binaries, hidden = [], ["demo", "selftest", "segno", "psutil", "av", "av.codec", "av.error"]
# These load parts of themselves by name or carry data files, so take them whole.
for package in ("pymobiledevice3", "pytun_pmd3", "pmd_pytcp", "pmd_net_addr", "qh3", "pyimg4", "ipsw_parser",
                "developer_disk_image", "opack2", "bpylist2", "srptools", "ifaddr"):
    found = collect_all(package)
    datas += found[0]
    binaries += found[1]
    hidden += found[2]

info = None
if sys.platform == "win32":
    from PyInstaller.utils.win32.versioninfo import (
        FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo)

    numbers = (*map(int, version.split(".")), 0)
    info = VSVersionInfo(ffi=FixedFileInfo(filevers=numbers, prodvers=numbers), kids=[
        StringFileInfo([StringTable("040904B0", [
            StringStruct("FileDescription", "PhonePad"), StringStruct("ProductName", "PhonePad"),
            StringStruct("FileVersion", version), StringStruct("ProductVersion", version),
            StringStruct("LegalCopyright", "GPL-3.0-or-later")])]),
        VarFileInfo([VarStruct("Translation", [1033, 1200])])])

a = Analysis([str(APP / "app.py")], pathex=[str(APP)], datas=datas, binaries=binaries, hiddenimports=hidden,
             excludes=["tkinter", "matplotlib", "pytest", "numpy", "PyInstaller", "IPython", "jedi", "parso"])
exe = EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name="PhonePad", console=False, upx=False,
          icon=str(APP / "phonepad.ico"), version=info)
COLLECT(exe, a.binaries, a.datas, name="PhonePad", upx=False)
