"""A very small QR encoder: byte mode, error level L, versions 1-6.

The Cardputer has no browser, so the fastest way to get a phone onto the same
PairDrop instance is to put the URL on the panel as a QR code.  That is the
only thing this module is for, so it carries the smallest table set that can
encode a URL: byte mode, error correction level L, and versions 1 through 6
(up to 134 bytes), which keeps the module count low enough to stay scannable
at 3 physical pixels per module on a 320x170 screen.

``encode(text)`` returns a square list of lists of bool, or ``None`` when the
text does not fit.  Nothing here allocates during drawing, so a screen can
cache the matrix and blit it every frame.
"""

from __future__ import annotations

from typing import Optional

# ---------------------------------------------------------------- GF(256)

_EXP = [0] * 512
_LOG = [0] * 256


def _build_tables() -> None:
    x = 1
    for i in range(255):
        _EXP[i] = x
        _LOG[x] = i
        x <<= 1
        if x & 0x100:
            x ^= 0x11D
    for i in range(255, 512):
        _EXP[i] = _EXP[i - 255]


_build_tables()


def _mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def _generator(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        nxt = [0] * (len(poly) + 1)
        for j, coef in enumerate(poly):
            nxt[j] ^= _mul(coef, 1)
            nxt[j + 1] ^= _mul(coef, _EXP[i])
        poly = nxt
    return poly


def _ec_codewords(data: list[int], count: int) -> list[int]:
    gen = _generator(count)
    rest = list(data) + [0] * count
    for i in range(len(data)):
        coef = rest[i]
        if coef:
            for j in range(1, len(gen)):
                rest[i + j] ^= _mul(gen[j], coef)
    return rest[len(data):]


# ------------------------------------------------------- version tables (L)

# version -> (data codewords, ec codewords per block, block count)
_VERSIONS = {
    1: (19, 7, 1),
    2: (34, 10, 1),
    3: (55, 15, 1),
    4: (80, 20, 1),
    5: (108, 26, 1),
    6: (136, 18, 2),
}

# version -> alignment pattern centre coordinates
_ALIGN = {
    1: [],
    2: [6, 18],
    3: [6, 22],
    4: [6, 26],
    5: [6, 30],
    6: [6, 34],
}

# 15-bit format information for error level L, masks 0-7
_FORMAT_L = [
    0b111011111000100,
    0b111001011110011,
    0b111110110101010,
    0b111100010011101,
    0b110011000101111,
    0b110001100011000,
    0b110110001000001,
    0b110100101110110,
]

MAX_BYTES = _VERSIONS[6][0] - 2


def _pick_version(length: int) -> Optional[int]:
    for version in sorted(_VERSIONS):
        if length <= _VERSIONS[version][0] - 2:
            return version
    return None


def _bitstream(data: bytes, version: int) -> list[int]:
    capacity, ec_per_block, blocks = _VERSIONS[version]
    bits: list[int] = []

    def put(value: int, width: int) -> None:
        for i in range(width - 1, -1, -1):
            bits.append((value >> i) & 1)

    put(0b0100, 4)          # byte mode
    put(len(data), 8)       # versions 1-9 use an 8-bit length
    for byte in data:
        put(byte, 8)
    put(0, min(4, capacity * 8 - len(bits)))
    while len(bits) % 8:
        bits.append(0)

    codewords = [int("".join(str(b) for b in bits[i:i + 8]), 2) for i in range(0, len(bits), 8)]
    pad = [0xEC, 0x11]
    i = 0
    while len(codewords) < capacity:
        codewords.append(pad[i % 2])
        i += 1

    # Split into blocks, append error correction, then interleave.
    short = capacity // blocks
    extra = capacity % blocks
    groups: list[list[int]] = []
    pos = 0
    for b in range(blocks):
        size = short + (1 if b >= blocks - extra else 0)
        groups.append(codewords[pos:pos + size])
        pos += size
    ec_groups = [_ec_codewords(g, ec_per_block) for g in groups]

    out: list[int] = []
    for i in range(max(len(g) for g in groups)):
        for g in groups:
            if i < len(g):
                out.append(g[i])
    for i in range(ec_per_block):
        for g in ec_groups:
            out.append(g[i])
    return out


# ------------------------------------------------------------- matrix build


def _mask_bit(mask: int, x: int, y: int) -> bool:
    if mask == 0:
        return (x + y) % 2 == 0
    if mask == 1:
        return y % 2 == 0
    if mask == 2:
        return x % 3 == 0
    if mask == 3:
        return (x + y) % 3 == 0
    if mask == 4:
        return (y // 2 + x // 3) % 2 == 0
    if mask == 5:
        return (x * y) % 2 + (x * y) % 3 == 0
    if mask == 6:
        return ((x * y) % 2 + (x * y) % 3) % 2 == 0
    return ((x + y) % 2 + (x * y) % 3) % 2 == 0


def _place_function_patterns(size: int, version: int):
    modules = [[False] * size for _ in range(size)]
    reserved = [[False] * size for _ in range(size)]

    def finder(ox: int, oy: int) -> None:
        for dy in range(-1, 8):
            for dx in range(-1, 8):
                x, y = ox + dx, oy + dy
                if not (0 <= x < size and 0 <= y < size):
                    continue
                ring = max(abs(dx - 3), abs(dy - 3))
                modules[y][x] = ring != 2 and ring <= 3
                reserved[y][x] = True

    finder(0, 0)
    finder(size - 7, 0)
    finder(0, size - 7)

    for i in range(size):
        if not reserved[6][i]:
            modules[6][i] = i % 2 == 0
            reserved[6][i] = True
        if not reserved[i][6]:
            modules[i][6] = i % 2 == 0
            reserved[i][6] = True

    centres = _ALIGN[version]
    for cy in centres:
        for cx in centres:
            if reserved[cy][cx]:
                continue
            for dy in range(-2, 3):
                for dx in range(-2, 3):
                    modules[cy + dy][cx + dx] = max(abs(dx), abs(dy)) != 1
                    reserved[cy + dy][cx + dx] = True

    # Format information area plus the always-dark module.
    for i in range(9):
        if i != 6:
            reserved[8][i] = True
            reserved[i][8] = True
    reserved[8][8] = True
    for i in range(8):
        reserved[size - 1 - i][8] = True
        reserved[8][size - 1 - i] = True
    modules[size - 8][8] = True
    reserved[size - 8][8] = True
    return modules, reserved


def _place_data(modules, reserved, codewords: list[int], size: int) -> None:
    bits = []
    for code in codewords:
        for i in range(7, -1, -1):
            bits.append((code >> i) & 1)
    index = 0
    col = size - 1
    while col > 0:
        if col == 6:
            col = 5
        for row_step in range(size):
            for j in range(2):
                x = col - j
                upward = ((col + 1) & 2) == 0
                y = (size - 1 - row_step) if upward else row_step
                if reserved[y][x] or index >= len(bits):
                    continue
                modules[y][x] = bits[index] == 1
                index += 1
        col -= 2


def _place_format(modules, size: int, mask: int) -> None:
    bits = _FORMAT_L[mask]

    def bit(i: int) -> bool:
        return (bits >> i) & 1 == 1

    # First copy: down the left of the top-right finder, then left along row 8.
    for i in range(6):
        modules[i][8] = bit(i)
    modules[7][8] = bit(6)
    modules[8][8] = bit(7)
    modules[8][7] = bit(8)
    for i in range(9, 15):
        modules[8][14 - i] = bit(i)
    # Second copy: right along row 8, then down column 8.
    for i in range(8):
        modules[8][size - 1 - i] = bit(i)
    for i in range(8, 15):
        modules[size - 15 + i][8] = bit(i)
    modules[size - 8][8] = True


def _penalty(modules, size: int) -> int:
    score = 0

    # Rule 1: runs of five or more same-coloured modules.
    for line in list(modules) + [list(col) for col in zip(*modules)]:
        run = 1
        for i in range(1, size):
            if line[i] == line[i - 1]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)

    # Rule 2: 2x2 blocks of one colour.
    for y in range(size - 1):
        for x in range(size - 1):
            v = modules[y][x]
            if v == modules[y][x + 1] == modules[y + 1][x] == modules[y + 1][x + 1]:
                score += 3

    # Rule 3: finder-like 1:1:3:1:1 patterns.
    pattern = [True, False, True, True, True, False, True]
    quiet = [False] * 4
    for line in list(modules) + [list(col) for col in zip(*modules)]:
        for i in range(size - 6):
            if line[i:i + 7] != pattern:
                continue
            if line[max(0, i - 4):i] == quiet[:i - max(0, i - 4)] or line[i + 7:i + 11] == quiet[:min(4, size - i - 7)]:
                score += 40

    # Rule 4: deviation from an even share of dark modules.
    dark = sum(1 for row in modules for v in row if v)
    ratio = dark * 100 // (size * size)
    score += 10 * (abs(ratio - 50) // 5)
    return score


def encode(text: str) -> Optional[list[list[bool]]]:
    """Return a QR matrix for ``text`` as rows of bools, or None if too long."""
    data = text.encode("utf-8")
    version = _pick_version(len(data))
    if version is None:
        return None
    size = 17 + 4 * version
    codewords = _bitstream(data, version)

    best = None
    best_score = None
    for mask in range(8):
        modules, reserved = _place_function_patterns(size, version)
        _place_data(modules, reserved, codewords, size)
        for y in range(size):
            for x in range(size):
                if not reserved[y][x] and _mask_bit(mask, x, y):
                    modules[y][x] = not modules[y][x]
        _place_format(modules, size, mask)
        score = _penalty(modules, size)
        if best_score is None or score < best_score:
            best_score = score
            best = modules
    return best
