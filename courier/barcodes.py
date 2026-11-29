"""Standards-based QR matrices and SVG/PNG helpers, plus Code128 labels."""
import struct
import zlib
from typing import List
import qrcode


def generate_qr_matrix(text: str) -> List[List[int]]:
    code=qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M,border=0)
    code.add_data(text);code.make(fit=True)
    return [[int(value) for value in row] for row in code.get_matrix()]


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


def qr_to_svg(text: str, box_size: int = 6, border: int = 4) -> str:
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
