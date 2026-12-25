# SPDX-License-Identifier: GPL-3.0-or-later
"""Collects the licence texts of everything bundled in the exe into build/notices."""
import re
import shutil
from importlib.metadata import distributions
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "build/notices"
shutil.rmtree(OUT, ignore_errors=True)
OUT.mkdir(parents=True)
listing = ["PhonePad source: https://github.com/NB6RULES/PhonePad", "Other sources: https://pypi.org/project/NAME/VERSION/", ""]
for dist in sorted(distributions(), key=lambda d: d.metadata["Name"].lower()):
    name, meta = dist.metadata["Name"], dist.metadata
    listing.append(f"{name} {dist.version}: {meta.get('License-Expression') or (meta.get('License') or 'see its files').splitlines()[0][:80]}")
    for file in dist.files or []:
        if re.match(r"(licen[cs]e|copying|notice|authors)", file.name, re.I) and file.suffix not in (".py", ".pyc"):
            source = Path(dist.locate_file(file))
            if source.is_file():
                target = OUT / f"{name}-{dist.version}"
                target.mkdir(exist_ok=True)
                shutil.copyfile(source, target / file.name)
(OUT / "PACKAGES.txt").write_text("\n".join(listing) + "\n", encoding="utf-8")
