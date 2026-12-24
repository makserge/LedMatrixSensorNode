"""Made-up pictures for the tests of the page: a screenshot as a vacuum app draws it, and a grey plan. No real flat."""
from __future__ import annotations

import struct
import zlib

ROOMS = (("living", (140, 420, 500, 700), (120, 178, 240)), ("bed", (512, 420, 780, 640), (250, 190, 120)), ("kitchen", (140, 712, 500, 900), (140, 210, 130)),
         ("bath", (512, 652, 780, 900), (190, 160, 235)))
SIZE = (900, 1400)
WALL, WHITE, PAGE = (90, 95, 105), (252, 252, 252), (238, 240, 243)


def png(w: int, h: int, rgb: bytes) -> bytes:
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = b"".join(b"\0" + rgb[y * w * 3:(y + 1) * w * 3] for y in range(h))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(rows, 1)) + chunk(b"IEND", b"")


class Canvas:
    def __init__(self, w: int, h: int, colour: tuple) -> None:
        self.w, self.h, self.px = w, h, bytearray(bytes(colour) * (w * h))

    def box(self, x0: int, y0: int, x1: int, y1: int, colour: tuple) -> None:
        for y in range(y0, y1):
            self.px[(y * self.w + x0) * 3:(y * self.w + x1) * 3] = bytes(colour) * (x1 - x0)


def screenshot() -> tuple:
    """(width, height, RGB): four rooms with walls, a white cleaning path with soft edges in them, a header and a coloured button."""
    c = Canvas(*SIZE, PAGE)
    c.box(0, 0, 900, 110, WHITE)
    c.box(330, 1240, 570, 1320, (47, 124, 246))
    for _, (x0, y0, x1, y1), colour in ROOMS:
        c.box(x0 - 6, y0 - 6, x1 + 6, y1 + 6, WALL)
        c.box(x0, y0, x1, y1, colour)
    for _, (x0, y0, x1, y1), colour in ROOMS:
        soft = tuple((v + 255) // 2 for v in colour)
        for y in range(y0 + 20, y1 - 20, 24):
            c.box(x0 + 14, y - 1, x1 - 14, y + 4, soft)
            c.box(x0 + 14, y, x1 - 14, y + 3, (255, 255, 255))
    return c.w, c.h, bytes(c.px)


CHROME_ROOMS = (("wide", (60, 700, 420, 900), (120, 178, 240)), ("hall", (426, 700, 480, 900), (250, 190, 120)), ("small", (486, 700, 780, 900), (140, 210, 130)))


def busy_screenshot() -> tuple:
    """A tall phone screenshot (900 x 1950): three rooms in the middle, and close to them what an app puts there: a legend in the rooms' colours, a
    status line, and further down one coloured bar that is larger than any room."""
    c = Canvas(900, 1950, PAGE)
    c.box(60, 60, 400, 90, (40, 40, 40))
    c.box(40, 1600, 860, 1760, (47, 124, 246))
    for _, (x0, y0, x1, y1), colour in CHROME_ROOMS:
        c.box(x0 - 6, y0 - 6, x1 + 6, y1 + 6, WALL)
        c.box(x0, y0, x1, y1, colour)
    for i, (_, _, colour) in enumerate(CHROME_ROOMS):                  # 30 px under the rooms
        c.box(100 + 120 * i, 936, 160 + 120 * i, 986, colour)
    for x in range(300, 600, 12):                                      # the letters of "Docked", 24 px above them
        c.box(x, 650, x + 6, 670, (60, 60, 60))
    return c.w, c.h, bytes(c.px)


def grey_plan() -> tuple:
    c = Canvas(600, 400, (255, 255, 255))
    for x0, y0, x1, y1 in ((50, 50, 550, 56), (50, 344, 550, 350), (50, 50, 56, 350), (544, 50, 550, 350), (300, 50, 306, 350)):
        c.box(x0, y0, x1, y1, (30, 30, 30))
    return c.w, c.h, bytes(c.px)
