# SPDX-License-Identifier: GPL-3.0-or-later


def to_bgra(frame, full_width: int, full_height: int, target: int) -> tuple[bytes, int, int]:
    """Scale while converting, so only the pixels the window needs are copied.

    ``target`` is the wanted length of the longer side; 0 keeps the size.
    """
    scale = min(1.0, target / max(full_width, full_height)) if target else 1.0
    width = max(16, round(full_width * scale / 8) * 8)
    height = max(16, round(full_height * scale / 2) * 2)
    shown = frame.reformat(width=width, height=height, format="bgra", interpolation="AREA")
    plane = shown.planes[0]
    data, row = bytes(plane), width * 4
    if plane.line_size != row:
        data = b"".join(data[i * plane.line_size : i * plane.line_size + row] for i in range(height))
    return data, width, height
