"""Zero-dependency pure-Python ISO/IEC 18004 QR Code (V1-V8, ECC M) & Code128-B generator (SVG + PNG)."""

import struct
from typing import List
import zlib


_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_gen_poly(degree: int) -> List[int]:
    poly = [1]
    for i in range(degree):
        nxt = [0] * (len(poly) + 1)
        for j, p in enumerate(poly):
            nxt[j] ^= p
            nxt[j + 1] ^= _gf_mul(p, _GF_EXP[i])
        poly = nxt
    return poly


def _rs_encode(data: List[int], ec_count: int) -> List[int]:
    gen = _rs_gen_poly(ec_count)
    buf = list(data) + [0] * ec_count
    for i in range(len(data)):
        coef = buf[i]
        if coef != 0:
            for j in range(1, len(gen)):
                buf[i + j] ^= _gf_mul(gen[j], coef)
    return buf[len(data):]


_QR_V_SPECS = [
    (1, 16, 10, 1, 16, 0, 0, []),
    (2, 28, 16, 1, 28, 0, 0, [6, 18]),
    (3, 44, 26, 1, 44, 0, 0, [6, 22]),
    (4, 64, 18, 2, 32, 0, 0, [6, 26]),
    (5, 86, 24, 2, 43, 0, 0, [6, 30]),
    (6, 108, 16, 4, 27, 0, 0, [6, 34]),
    (7, 124, 18, 4, 31, 0, 0, [6, 22, 38]),
    (8, 154, 22, 2, 38, 2, 39, [6, 24, 42]),
]


def _compute_format_bits(mask: int) -> int:
    data = (0b00 << 3) | mask
    rem = data << 10
    poly = 0b10100110111
    for bit in range(14, 9, -1):
        if rem & (1 << bit):
            rem ^= poly << (bit - 10)
    return ((data << 10) | rem) ^ 0x5412


_FORMAT_BITS_M = [_compute_format_bits(m) for m in range(8)]


def _mask_fn(mask: int, r: int, c: int) -> bool:
    if mask == 0:
        return (r + c) % 2 == 0
    if mask == 1:
        return r % 2 == 0
    if mask == 2:
        return c % 3 == 0
    if mask == 3:
        return (r + c) % 3 == 0
    if mask == 4:
        return ((r // 2) + (c // 3)) % 2 == 0
    if mask == 5:
        return ((r * c) % 2 + (r * c) % 3) == 0
    if mask == 6:
        return (((r * c) % 2) + ((r * c) % 3)) % 2 == 0
    return (((r + c) % 2) + ((r * c) % 3)) % 2 == 0


def _penalty_score(mat: List[List[int]]) -> int:
    n = len(mat)
    score = 0
    for r in range(n):
        run = 1
        for c in range(1, n):
            if mat[r][c] == mat[r][c - 1]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)
    for c in range(n):
        run = 1
        for r in range(1, n):
            if mat[r][c] == mat[r - 1][c]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)
    for r in range(n - 1):
        for c in range(n - 1):
            v = mat[r][c]
            if v == mat[r][c + 1] == mat[r + 1][c] == mat[r + 1][c + 1]:
                score += 3
    dark = sum(sum(row) for row in mat)
    pct = (dark * 100) // (n * n)
    score += (abs(pct - 50) // 5) * 10
    return score


def generate_qr_matrix(text: str) -> List[List[int]]:
    raw = text.encode("utf-8")
    spec = None
    needed_bits = 4 + 8 + len(raw) * 8
    for s in _QR_V_SPECS:
        if needed_bits <= s[1] * 8:
            spec = s
            break
    if spec is None:
        raise ValueError(f"QR payload too long: {len(raw)} bytes")

    version, total_data_cw, ec_cw, b1, d1, b2, d2, align_centers = spec
    size = 17 + 4 * version
    bits: List[int] = []

    def push_bits(val: int, width: int) -> None:
        for i in range(width - 1, -1, -1):
            bits.append((val >> i) & 1)

    push_bits(0b0100, 4)
    push_bits(len(raw), 8)
    for b in raw:
        push_bits(b, 8)
    rem_bits = total_data_cw * 8 - len(bits)
    push_bits(0, min(4, rem_bits))
    while len(bits) % 8 != 0:
        bits.append(0)
    pad_bytes = [0xEC, 0x11]
    idx = 0
    while len(bits) < total_data_cw * 8:
        push_bits(pad_bytes[idx % 2], 8)
        idx += 1

    data_cw = [0] * total_data_cw
    for i in range(total_data_cw):
        val = 0
        for j in range(8):
            val = (val << 1) | bits[i * 8 + j]
        data_cw[i] = val

    data_blocks: List[List[int]] = []
    ec_blocks: List[List[int]] = []
    pos = 0
    for _ in range(b1):
        blk = data_cw[pos : pos + d1]
        pos += d1
        data_blocks.append(blk)
        ec_blocks.append(_rs_encode(blk, ec_cw))
    for _ in range(b2):
        blk = data_cw[pos : pos + d2]
        pos += d2
        data_blocks.append(blk)
        ec_blocks.append(_rs_encode(blk, ec_cw))

    final_cw: List[int] = []
    for i in range(max(d1, d2)):
        for blk in data_blocks:
            if i < len(blk):
                final_cw.append(blk[i])
    for i in range(ec_cw):
        for blk in ec_blocks:
            final_cw.append(blk[i])

    stream_bits: List[int] = []
    for cw in final_cw:
        for i in range(7, -1, -1):
            stream_bits.append((cw >> i) & 1)
    rem_map = {1: 0, 2: 7, 3: 7, 4: 7, 5: 7, 6: 7, 7: 0, 8: 0}
    stream_bits.extend([0] * rem_map[version])

    base = [[-1] * size for _ in range(size)]
    is_func = [[False] * size for _ in range(size)]

    def set_func(r: int, c: int, val: int) -> None:
        base[r][c] = val
        is_func[r][c] = True

    def place_finder(top: int, left: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = top + dr, left + dc
                if 0 <= r < size and 0 <= c < size:
                    if dr in (-1, 7) or dc in (-1, 7):
                        set_func(r, c, 0)
                    elif dr in (0, 6) or dc in (0, 6) or (2 <= dr <= 4 and 2 <= dc <= 4):
                        set_func(r, c, 1)
                    else:
                        set_func(r, c, 0)

    place_finder(0, 0)
    place_finder(0, size - 7)
    place_finder(size - 7, 0)

    for ar in align_centers:
        for ac in align_centers:
            if is_func[ar][ac]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    set_func(ar + dr, ac + dc, 1 if (abs(dr) == 2 or abs(dc) == 2 or (dr == 0 and dc == 0)) else 0)

    for i in range(8, size - 8):
        val = 1 if i % 2 == 0 else 0
        if not is_func[6][i]:
            set_func(6, i, val)
        if not is_func[i][6]:
            set_func(i, 6, val)

    set_func(size - 8, 8, 1)
    for i in range(9):
        if not is_func[8][i]:
            set_func(8, i, 0)
        if not is_func[i][8]:
            set_func(i, 8, 0)
    for i in range(8):
        set_func(8, size - 1 - i, 0)
        set_func(size - 1 - i, 8, 0)

    if version >= 7:
        v_bits = 0x07C94 if version == 7 else 0x085BC
        for i in range(18):
            bit = (v_bits >> i) & 1
            r = i // 3
            c = size - 11 + (i % 3)
            set_func(r, c, bit)
            set_func(c, r, bit)

    bit_idx = 0
    col = size - 1
    upward = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not is_func[r][c]:
                    base[r][c] = stream_bits[bit_idx] if bit_idx < len(stream_bits) else 0
                    bit_idx += 1
        upward = not upward
        col -= 2

    best_mat = None
    best_score = 10**9
    for mask in range(8):
        cand = [row[:] for row in base]
        for r in range(size):
            for c in range(size):
                if not is_func[r][c] and _mask_fn(mask, r, c):
                    cand[r][c] ^= 1
        fmt = _FORMAT_BITS_M[mask]
        coords1 = [(8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8), (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8)]
        for i, (r, c) in enumerate(coords1):
            cand[r][c] = (fmt >> (14 - i)) & 1
        for i in range(7):
            cand[size - 1 - i][8] = (fmt >> (14 - i)) & 1
        for i in range(8):
            cand[8][size - 8 + i] = (fmt >> (7 - i)) & 1
        sc = _penalty_score(cand)
        if sc < best_score:
            best_score = sc
            best_mat = cand
    return best_mat  # type: ignore[return-value]


def _encode_png_gray(width: int, height: int, rows_bytes: List[bytes]) -> bytes:
    """Write a valid 8-bit grayscale PNG using only Python stdlib zlib."""
    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", crc)

    raw = b"".join(b"\x00" + rb for rb in rows_bytes)
    ihdr = struct.pack("!IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw, 6))
        + chunk(b"IEND", b"")
    )


def qr_to_svg(text: str, box_size: int = 6, border: int = 3) -> str:
    mat = generate_qr_matrix(text)
    n = len(mat)
    dim = (n + 2 * border) * box_size
    rects = []
    for r in range(n):
        for c in range(n):
            if mat[r][c]:
                rects.append(f'<rect x="{(c + border) * box_size}" y="{(r + border) * box_size}" width="{box_size}" height="{box_size}"/>')
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {dim} {dim}" '
        f'width="{dim}" height="{dim}" shape-rendering="crispEdges">'
        f'<rect width="100%" height="100%" fill="#ffffff"/>'
        f'<g fill="#000000">{"".join(rects)}</g></svg>'
    )


def qr_to_png_bytes(text: str, box_size: int = 8, border: int = 4) -> bytes:
    mat = generate_qr_matrix(text)
    n = len(mat)
    dim = (n + 2 * border) * box_size
    white_row = b"\xff" * dim
    rows: List[bytes] = [white_row] * (border * box_size)
    for r in range(n):
        line = bytearray([255] * dim)
        for c in range(n):
            if mat[r][c]:
                x0 = (c + border) * box_size
                line[x0 : x0 + box_size] = b"\x00" * box_size
        row_b = bytes(line)
        rows.extend([row_b] * box_size)
    rows.extend([white_row] * (border * box_size))
    return _encode_png_gray(dim, dim, rows)


_CODE128_PATTERNS = [
    "212222", "222122", "222221", "121223", "121322", "131222", "122213", "122312",
    "132212", "221213", "221312", "231212", "112232", "122132", "122231", "113222",
    "123122", "123221", "223211", "221132", "221231", "213212", "223112", "312131",
    "311222", "321122", "321221", "312212", "322112", "322211", "212123", "212321",
    "232121", "111323", "131123", "131321", "112313", "132113", "132311", "211313",
    "231113", "231311", "112133", "112331", "132131", "113123", "113321", "133121",
    "313121", "211331", "231131", "213113", "213311", "213131", "311123", "311321",
    "331121", "312113", "312311", "332111", "314111", "221411", "431111", "111224",
    "111422", "121124", "121421", "141122", "141221", "112214", "112412", "122114",
    "122411", "142112", "142211", "241211", "221114", "413111", "241112", "134111",
    "111242", "121142", "121241", "114212", "124112", "124211", "411212", "421112",
    "421211", "212141", "214121", "412121", "111143", "111341", "131141", "114113",
    "114311", "411113", "411311", "113141", "114131", "311141", "411131", "211412",
    "211214", "211232", "2331112",
]


def encode_code128b_bars(text: str) -> List[int]:
    codes = [104]
    checksum = 104
    for pos, ch in enumerate(text, start=1):
        val = ord(ch) - 32
        if not (0 <= val <= 95):
            val = ord("?") - 32
        codes.append(val)
        checksum += pos * val
    codes.append(checksum % 103)
    codes.append(106)
    widths: List[int] = []
    for c in codes:
        widths.extend(int(d) for d in _CODE128_PATTERNS[c])
    return widths


def code128_to_svg(text: str, height: int = 56, module_w: int = 2) -> str:
    widths = encode_code128b_bars(text)
    quiet = 10 * module_w
    total_w = sum(widths) * module_w + 2 * quiet
    rects = []
    x = quiet
    for idx, w in enumerate(widths):
        pw = w * module_w
        if idx % 2 == 0:
            rects.append(f'<rect x="{x}" y="4" width="{pw}" height="{height}"/>')
        x += pw
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total_w} {height + 8}" '
        f'width="{total_w}" height="{height + 8}" shape-rendering="crispEdges">'
        f'<rect width="100%" height="100%" fill="#ffffff"/>'
        f'<g fill="#000000">{"".join(rects)}</g></svg>'
    )
