"""A small QR code encoder that draws an SVG: byte mode, error correction level M, versions 1 to 10 (up to 213 bytes).

Enough for the phone pairing link, so pairing needs no extra package. It follows ISO/IEC 18004 the way Project
Nayuki's reference encoder does. The mask is chosen with penalty rules 1, 2 and 4; rule 3 only fine-tunes scanning.
"""
from __future__ import annotations

ECC_PER_BLOCK = (0, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26)   # level M, by version
BLOCKS = (0, 1, 1, 1, 2, 2, 4, 4, 4, 5, 5)
MASKS = (lambda x, y: (x + y) % 2 == 0, lambda x, y: y % 2 == 0, lambda x, y: x % 3 == 0,
         lambda x, y: (x + y) % 3 == 0, lambda x, y: (x // 3 + y // 2) % 2 == 0,
         lambda x, y: x * y % 2 + x * y % 3 == 0, lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0,
         lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0)


def _mul(x: int, y: int) -> int:
    """Multiply in GF(256) with the QR polynomial 0x11D."""
    z = 0
    for i in range(7, -1, -1):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        z ^= ((y >> i) & 1) * x
    return z


def _rs_divisor(degree: int) -> list[int]:
    result, root = [0] * (degree - 1) + [1], 1
    for _ in range(degree):
        for j in range(degree):
            result[j] = _mul(result[j], root)
            if j + 1 < degree:
                result[j] ^= result[j + 1]
        root = _mul(root, 2)
    return result


def _rs_remainder(data: list[int], divisor: list[int]) -> list[int]:
    result = [0] * len(divisor)
    for b in data:
        factor = b ^ result.pop(0)
        result.append(0)
        for i, coef in enumerate(divisor):
            result[i] ^= _mul(coef, factor)
    return result


def _raw_modules(ver: int) -> int:
    """Modules left for data and error correction once the fixed patterns are placed."""
    n = (16 * ver + 128) * ver + 64
    if ver >= 2:
        a = ver // 7 + 2
        n -= (25 * a - 10) * a - 55
        if ver >= 7:
            n -= 36
    return n


def _align(ver: int) -> list[int]:
    if ver == 1:
        return []
    n = ver // 7 + 2
    step = -(-(ver * 4 + 4) // (n * 2 - 2)) * 2
    out, pos = [6], ver * 4 + 10
    while len(out) < n:
        out.insert(1, pos)
        pos -= step
    return out


def _codewords(data: bytes) -> tuple[int, list[int]]:
    """(version, final interleaved codewords) for the smallest version that fits."""
    for ver in range(1, 11):
        cap = _raw_modules(ver) // 8 - ECC_PER_BLOCK[ver] * BLOCKS[ver]
        count_bits = 8 if ver < 10 else 16
        if 4 + count_bits + 8 * len(data) <= cap * 8:
            break
    else:
        raise ValueError("too long for this QR encoder")
    bits = [0, 1, 0, 0] + [(len(data) >> i) & 1 for i in reversed(range(count_bits))]
    bits += [(b >> i) & 1 for b in data for i in range(7, -1, -1)]
    bits += [0] * min(4, cap * 8 - len(bits))
    bits += [0] * (-len(bits) % 8)
    words = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    words = (words + [0xEC, 0x11] * cap)[:cap]

    nblocks, ecc_len, raw = BLOCKS[ver], ECC_PER_BLOCK[ver], _raw_modules(ver) // 8
    short, short_len, div = nblocks - raw % nblocks, raw // nblocks - ecc_len, _rs_divisor(ecc_len)
    blocks, k = [], 0
    for i in range(nblocks):
        n = short_len + (i >= short)
        blocks.append((words[k:k + n], _rs_remainder(words[k:k + n], div)))
        k += n
    out = [d[i] for i in range(short_len + 1) for d, _ in blocks if i < len(d)]
    return ver, out + [e[i] for i in range(ecc_len) for _, e in blocks]


def _format(put, size: int, mask: int) -> None:
    data = mask   # level M is 0b00
    rem = data
    for _ in range(10):
        rem = (rem << 1) ^ ((rem >> 9) * 0x537)
    b = (data << 10 | rem) ^ 0x5412
    bit = lambda i: (b >> i) & 1 == 1
    for i in range(6):
        put(8, i, bit(i))
    put(8, 7, bit(6))
    put(8, 8, bit(7))
    put(7, 8, bit(8))
    for i in range(9, 15):
        put(14 - i, 8, bit(i))
    for i in range(8):
        put(size - 1 - i, 8, bit(i))
    for i in range(8, 15):
        put(8, size - 15 + i, bit(i))
    put(8, size - 8, True)


def _penalty(g: list[list[bool]]) -> int:
    n, score = len(g), 0
    for line in g + [list(c) for c in zip(*g)]:
        run = 1
        for a, b in zip(line, line[1:] + [None]):
            if a == b:
                run += 1
                continue
            score += run - 2 if run >= 5 else 0
            run = 1
    score += 3 * sum(g[y][x] == g[y][x + 1] == g[y + 1][x] == g[y + 1][x + 1] for y in range(n - 1) for x in range(n - 1))
    dark = sum(map(sum, g))
    return score + 10 * (abs(dark * 20 - n * n * 10) // (n * n))


def matrix(text: str) -> list[list[bool]]:
    """Rows of modules, True for dark, without the quiet zone."""
    ver, words = _codewords(text.encode())
    size = ver * 4 + 17
    m = [[False] * size for _ in range(size)]
    fn = [[False] * size for _ in range(size)]

    def put(x, y, dark):
        m[y][x], fn[y][x] = dark, True
    for i in range(size):
        put(6, i, i % 2 == 0)
        put(i, 6, i % 2 == 0)
    for cx, cy in ((3, 3), (size - 4, 3), (3, size - 4)):
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                if 0 <= cx + dx < size and 0 <= cy + dy < size:
                    put(cx + dx, cy + dy, max(abs(dx), abs(dy)) not in (2, 4))
    al = _align(ver)
    for i, ax in enumerate(al):
        for j, ay in enumerate(al):
            if (i, j) not in ((0, 0), (0, len(al) - 1), (len(al) - 1, 0)):
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        put(ax + dx, ay + dy, max(abs(dx), abs(dy)) != 1)
    _format(put, size, 0)   # reserves the format areas; the real bits go in per mask below
    if ver >= 7:
        rem = ver
        for _ in range(12):
            rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
        vb = ver << 12 | rem
        for i in range(18):
            a, b, dark = size - 11 + i % 3, i // 3, (vb >> i) & 1 == 1
            put(a, b, dark)
            put(b, a, dark)

    i, right = 0, size - 1
    while right >= 1:   # zigzag up and down two-module columns, skipping the vertical timing line
        if right == 6:
            right = 5
        for vert in range(size):
            for j in range(2):
                x = right - j
                y = size - 1 - vert if (right + 1) & 2 == 0 else vert
                if not fn[y][x] and i < len(words) * 8:
                    m[y][x] = (words[i >> 3] >> (7 - (i & 7))) & 1 == 1
                    i += 1
        right -= 2

    best = None
    for mask, f in enumerate(MASKS):
        g = [[m[y][x] ^ (not fn[y][x] and f(x, y)) for x in range(size)] for y in range(size)]
        _format(lambda x, y, d: g[y].__setitem__(x, d), size, mask)
        p = _penalty(g)
        if best is None or p < best[0]:
            best = (p, g)
    return best[1]


def svg(text: str, quiet: int = 4) -> str:
    g = matrix(text)
    n = len(g) + 2 * quiet
    d = "".join(f"M{x + quiet},{y + quiet}h1v1h-1z" for y, row in enumerate(g) for x, c in enumerate(row) if c)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" shape-rendering="crispEdges">'
            f'<rect width="{n}" height="{n}" fill="#fff"/><path d="{d}" fill="#000"/></svg>')
