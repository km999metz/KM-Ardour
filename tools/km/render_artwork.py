#!/usr/bin/env python3
"""Regenerate the checked-in icon exports (requires CairoSVG 2.9.1).

This developer utility is not needed to build or run KM Ardour.
"""

import struct
from pathlib import Path

import cairosvg


assets = Path(__file__).resolve().parent / "assets"
for size in (16, 22, 32, 48, 64, 128, 256, 512, 1024):
    cairosvg.svg2png(url=str(assets / "icon.svg"),
                    output_width=size, output_height=size,
                    write_to=str(assets / ("icon_%dpx.png" % size)))
for filename, width, height in (("splash.png", 400, 348), ("small-splash.png", 100, 87)):
    cairosvg.svg2png(url=str(assets / "splash.svg"),
                    output_width=width, output_height=height,
                    write_to=str(assets / filename))

chunks = []
for tag, size in (("icp4", 16), ("icp5", 32), ("icp6", 64), ("ic07", 128),
                  ("ic08", 256), ("ic09", 512), ("ic10", 1024)):
    data = (assets / ("icon_%dpx.png" % size)).read_bytes()
    chunks.append(tag.encode("ascii") + struct.pack(">I", 8 + len(data)) + data)
payload = b"".join(chunks)
(assets / "appIcon.icns").write_bytes(b"icns" + struct.pack(">I", 8 + len(payload)) + payload)
