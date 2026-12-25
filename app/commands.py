# SPDX-License-Identifier: GPL-3.0-or-later
"""One-line jobs for the command bar, for example:

    open App Store; wait 2; tap 50 93; type clash of clans; enter

Positions are percentages of the picture as shown: 0 0 is top left, 100 100 bottom right.
Write \\; for a semicolon inside typed text.
"""

import re

HELP = (
    "open NAME, home, apps, back, lock, mute, vol+, vol-, tap X Y, hold X Y, swipe up|down|left|right, "
    "drag X1 Y1 X2 Y2, type TEXT, enter, delete N, wait SECONDS"
)
SWIPES = {
    "up": (50, 72, 50, 28), "down": (50, 28, 50, 72),
    "left": (82, 50, 18, 50), "right": (18, 50, 82, 50), "back": (0.5, 50, 65, 50),
}
SIMPLE = {
    "home": [("button", "home")], "lock": [("button", "lock")], "mute": [("button", "mute")],
    "vol+": [("button", "volume-up")], "vol-": [("button", "volume-down")],
    "apps": [("button", "home"), ("button", "home")], "enter": [("keys", [0x28])],
}
MAX_WAIT = 30.0


class CommandError(ValueError):
    pass


def _numbers(rest: str, count: int, word: str) -> list[float]:
    parts = rest.replace(",", " ").split()
    try:
        values = [float(p) for p in parts]
    except ValueError:
        values = []
    if len(values) != count or not all(0 <= v <= 100 for v in values):
        raise CommandError(f"{word} needs {count} numbers from 0 to 100")
    return values


def parse(line: str, usages_for_text) -> list[tuple]:
    """Turn a line into steps. Nothing runs unless the whole line is understood."""
    steps: list[tuple] = []
    for part in re.split(r"(?<!\\);", line):
        part = part.replace("\\;", ";").strip()
        if not part:
            continue
        word, _, rest = part.partition(" ")
        word, rest = word.lower(), rest.strip()
        if word in SIMPLE and not rest:
            steps += SIMPLE[word]
        elif word == "open" and rest:
            steps.append(("open", rest))
        elif word == "tap":
            x, y = _numbers(rest, 2, "tap")
            steps.append(("drag", x, y, x, y, 0.06))
        elif word == "hold":
            x, y = _numbers(rest, 2, "hold")
            steps.append(("drag", x, y, x, y, 0.9))
        elif word == "drag":
            steps.append(("drag", *_numbers(rest, 4, "drag"), 0.45))
        elif word == "swipe" and rest.lower() in SWIPES:
            steps.append(("drag", *SWIPES[rest.lower()], 0.28))
        elif word == "back" and not rest:
            steps.append(("drag", *SWIPES["back"], 0.28))
        elif word == "type" and rest:
            for ch in rest:
                usages = usages_for_text(ch)
                if usages is None:
                    raise CommandError(f"can't type {ch}")
                steps.append(("keys", usages))
        elif word == "delete":
            count = int(rest) if rest.isdigit() else 1
            steps += [("keys", [0x2A])] * min(count, 200)
        elif word == "wait":
            try:
                steps.append(("wait", min(MAX_WAIT, max(0.0, float(rest or 1)))))
            except ValueError:
                raise CommandError("wait needs a number of seconds") from None
        else:
            raise CommandError(f"don't know: {part}")
    return steps


def find_app(apps: list[dict], wanted: str) -> str:
    """Bundle identifier of the app called ``wanted``. A bundle identifier works too."""
    want = wanted.casefold()
    names = [(str(a.get("name") or "").casefold(), str(a.get("bundleIdentifier") or "")) for a in apps]
    names = [(n, b) for n, b in names if b]
    for test in (lambda n, b: b.casefold() == want, lambda n, b: n == want):
        for name, bundle in names:
            if test(name, bundle):
                return bundle
    near = sorted({(n, b) for n, b in names if n.startswith(want)})
    if len(near) == 1:
        return near[0][1]
    if near:
        raise CommandError(f"several apps match {wanted}")
    raise CommandError(f"no app called {wanted}")
