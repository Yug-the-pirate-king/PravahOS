"""Zero-dependency PDF 1.4, ZPL II, and TSPL generator for thermal labels, receipts, and tamper-evident PODs."""

import hashlib
from typing import List, Optional, Tuple
import zlib

from courier.barcodes import encode_code128b_bars, generate_qr_matrix


MM_TO_PT = 72.0 / 25.4


def _pdf_esc(text: str) -> str:
    clean = (text or "").encode("latin-1", errors="replace").decode("latin-1")
    return clean.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


class _SimplePDF:
    """Minimal multi-page PDF 1.4 writer with vector QR/Code128 drawing and Helvetica fonts."""

    def __init__(self, width_mm: float, height_mm: float) -> None:
        self.w = width_mm * MM_TO_PT
        self.h = height_mm * MM_TO_PT
        self.pages: List[List[str]] = []

    def add_page(self) -> None:
        self.pages.append([])

    def _ops(self) -> List[str]:
        return self.pages[-1]

    def _y(self, y_mm: float) -> float:
        return self.h - (y_mm * MM_TO_PT)

    def text(self, x_mm: float, y_mm: float, txt: str, size: float = 10, bold: bool = False, rgb: Tuple[float, float, float] = (0, 0, 0)) -> None:
        font = "/F2" if bold else "/F1"
        r, g, b = rgb
        self._ops().append(
            f"BT {r:.3f} {g:.3f} {b:.3f} rg {font} {size:.1f} Tf "
            f"{x_mm * MM_TO_PT:.2f} {self._y(y_mm):.2f} Td ({_pdf_esc(txt)}) Tj ET"
        )

    def rect(self, x_mm: float, y_mm: float, w_mm: float, h_mm: float, fill: Optional[Tuple[float, float, float]] = None, stroke: bool = True) -> None:
        x = x_mm * MM_TO_PT
        y = self.h - ((y_mm + h_mm) * MM_TO_PT)
        w = w_mm * MM_TO_PT
        h = h_mm * MM_TO_PT
        if fill:
            r, g, b = fill
            self._ops().append(f"{r:.3f} {g:.3f} {b:.3f} rg {x:.2f} {y:.2f} {w:.2f} {h:.2f} re f")
        if stroke:
            self._ops().append(f"0 0 0 RG 0.7 w {x:.2f} {y:.2f} {w:.2f} {h:.2f} re S")

    def line(self, x1_mm: float, y1_mm: float, x2_mm: float, y2_mm: float) -> None:
        self._ops().append(
            f"0 0 0 RG 0.6 w {x1_mm * MM_TO_PT:.2f} {self._y(y1_mm):.2f} m "
            f"{x2_mm * MM_TO_PT:.2f} {self._y(y2_mm):.2f} l S"
        )

    def draw_qr(self, data: str, x_mm: float, y_mm: float, size_mm: float) -> None:
        mat = generate_qr_matrix(data)
        n = len(mat)
        mod = (size_mm * MM_TO_PT) / (n + 4)
        ox = x_mm * MM_TO_PT + 2 * mod
        oy_top = self.h - (y_mm * MM_TO_PT) - 2 * mod
        self._ops().append("0 0 0 rg")
        for r in range(n):
            for c in range(n):
                if mat[r][c]:
                    rx = ox + c * mod
                    ry = oy_top - (r + 1) * mod
                    self._ops().append(f"{rx:.2f} {ry:.2f} {mod:.2f} {mod:.2f} re f")

    def draw_code128(self, data: str, x_mm: float, y_mm: float, w_mm: float, h_mm: float) -> None:
        widths = encode_code128b_bars(data)
        mod = (w_mm * MM_TO_PT) / sum(widths)
        cx = x_mm * MM_TO_PT
        by = self.h - ((y_mm + h_mm) * MM_TO_PT)
        bh = h_mm * MM_TO_PT
        self._ops().append("0 0 0 rg")
        for idx, bw in enumerate(widths):
            pw = bw * mod
            if idx % 2 == 0:
                self._ops().append(f"{cx:.2f} {by:.2f} {pw:.2f} {bh:.2f} re f")
            cx += pw

    def build(self) -> bytes:
        objs: List[bytes] = []
        # 1: Catalog, 2: Pages, 3: F1 Helvetica, 4: F2 Helvetica-Bold
        page_ids: List[int] = []
        content_start = 5
        for idx in range(len(self.pages)):
            page_ids.append(content_start + idx * 2)

        objs.append(b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n")
        kids = " ".join(f"{pid} 0 R" for pid in page_ids)
        objs.append(f"2 0 obj\n<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>\nendobj\n".encode("latin-1"))
        objs.append(b"3 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n")
        objs.append(b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>\nendobj\n")

        for idx, ops in enumerate(self.pages):
            pid = content_start + idx * 2
            cid = pid + 1
            stream = zlib.compress("\n".join(ops).encode("latin-1", errors="replace"))
            objs.append(
                f"{pid} 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {self.w:.2f} {self.h:.2f}] "
                f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {cid} 0 R >>\nendobj\n".encode("latin-1")
            )
            objs.append(
                f"{cid} 0 obj\n<< /Length {len(stream)} /Filter /FlateDecode >>\nstream\n".encode("latin-1")
                + stream
                + b"\nendstream\nendobj\n"
            )

        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = [0]
        for obj in objs:
            offsets.append(len(out))
            out.extend(obj)
        xref_pos = len(out)
        out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("latin-1"))
        for off in offsets[1:]:
            out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
        out.extend(
            f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1")
        )
        return bytes(out)


def _render_label_page(pdf: _SimplePDF, parcel, scan_url: str) -> None:
    pdf.add_page()
    pdf.rect(4, 4, 93.6, 14, fill=(0.07, 0.09, 0.15), stroke=False)
    pdf.text(6, 12.5, parcel.origin_hub.brand_name[:28], size=12, bold=True, rgb=(1, 1, 1))
    pdf.text(72, 12.5, parcel.service_type.upper()[:10], size=10, bold=True, rgb=(1, 1, 1))

    pdf.rect(4, 20, 93.6, 18)
    pdf.text(6, 30, f"{parcel.origin_hub.code} -> {parcel.dest_hub.code}", size=18, bold=True)
    cod_txt = f"COD INR {float(parcel.cod_amount):.0f}" if parcel.is_cod else "PREPAID"
    pdf.text(62, 28, cod_txt, size=11, bold=True)
    pdf.text(62, 34, f"{parcel.chargeable_weight_kg:.2f}kg | {parcel.pieces}pc", size=8)

    pdf.text(5, 43, "TO (RECEIVER):", size=8, bold=True)
    pdf.text(5, 48, parcel.receiver_name[:38], size=11, bold=True)
    pdf.text(5, 53, parcel.receiver_address[:48], size=8.5)
    pdf.text(5, 57.5, parcel.receiver_address[48:96], size=8.5)
    pdf.text(5, 62, f"Tel: {parcel.receiver_phone}", size=8.5)

    pdf.line(4, 65, 97.6, 65)
    pdf.text(5, 70, f"FROM: {parcel.sender_name[:26]}", size=8, bold=True)
    pdf.text(5, 74.5, parcel.sender_phone, size=8)
    pdf.text(5, 79, parcel.sender_address[:34], size=8)

    pdf.draw_qr(scan_url, x_mm=63, y_mm=67, size_mm=33)
    pdf.text(64, 103, "SCAN WITH CAMERA", size=7, bold=True)

    pdf.line(4, 106, 97.6, 106)
    pdf.draw_code128(parcel.waybill_number, x_mm=8, y_mm=109, w_mm=85.6, h_mm=19)
    pdf.text(28, 134, parcel.waybill_number, size=12, bold=True)
    pdf.text(10, 142, parcel.origin_hub.label_footer[:56], size=7)
    pdf.text(10, 147, f"Booked: {parcel.created_at.strftime('%Y-%m-%d %H:%M UTC')}", size=7)


def generate_thermal_label_pdf(parcel, scan_url: str) -> bytes:
    pdf = _SimplePDF(101.6, 152.4)
    _render_label_page(pdf, parcel, scan_url)
    return pdf.build()


def generate_bulk_labels_pdf(items: list[tuple[object, str]]) -> bytes:
    pdf = _SimplePDF(101.6, 152.4)
    for parcel, scan_url in items:
        _render_label_page(pdf, parcel, scan_url)
    return pdf.build()


def generate_zpl_label(parcel, scan_url: str) -> str:
    cod = f"COD INR {float(parcel.cod_amount):.0f}" if parcel.is_cod else "PREPAID"
    return "\n".join([
        "^XA",
        "^PW812",
        "^LL1218",
        f"^FO30,30^A0N,42,42^FD{parcel.origin_hub.brand_name[:22]}^FS",
        f"^FO560,35^A0N,30,30^FD{parcel.service_type.upper()}^FS",
        "^FO30,85^GB752,3,3^FS",
        f"^FO30,105^A0N,58,58^FD{parcel.origin_hub.code} -> {parcel.dest_hub.code}^FS",
        f"^FO500,110^A0N,34,34^FD{cod}^FS",
        f"^FO30,190^A0N,26,26^FDTO: {parcel.receiver_name[:35]}^FS",
        f"^FO30,225^A0N,24,24^FD{parcel.receiver_address[:48]}^FS",
        f"^FO30,258^A0N,24,24^FDTel: {parcel.receiver_phone}^FS",
        f"^FO30,320^A0N,22,22^FDFROM: {parcel.sender_name[:32]} ({parcel.sender_phone})^FS",
        f"^FO490,320^BQN,2,6^FDQA,{scan_url}^FS",
        "^FO40,700^BY3,3,130^BCN,130,Y,N,N",
        f"^FD{parcel.waybill_number}^FS",
        "^XZ",
    ])


def generate_tspl_label(parcel, scan_url: str) -> str:
    cod = f"COD INR {float(parcel.cod_amount):.0f}" if parcel.is_cod else "PREPAID"
    return "\n".join([
        "SIZE 101.6 mm, 152.4 mm",
        "GAP 3 mm, 0 mm",
        "DIRECTION 1",
        "CLS",
        f'TEXT 30,30,"3",0,1,1,"{parcel.origin_hub.brand_name[:22]} - {parcel.service_type.upper()}"',
        f'TEXT 30,80,"4",0,2,2,"{parcel.origin_hub.code} -> {parcel.dest_hub.code}"',
        f'TEXT 480,90,"3",0,1,1,"{cod}"',
        f'TEXT 30,180,"3",0,1,1,"TO: {parcel.receiver_name[:34]}"',
        f'TEXT 30,220,"2",0,1,1,"{parcel.receiver_address[:45]}"',
        f'QRCODE 500,310,M,6,A,0,"{scan_url}"',
        f'BARCODE 40,700,"128",120,1,0,3,6,"{parcel.waybill_number}"',
        "PRINT 1,1",
    ])


def generate_pickup_receipt_pdf(parcel, scan_url: str, paper: str = "A4") -> bytes:
    is_a5 = paper.upper() == "A5"
    pdf = _SimplePDF(148 if is_a5 else 210, 210 if is_a5 else 297)
    pdf.add_page()
    pdf.text(12, 18, f"{parcel.origin_hub.brand_name} - PICKUP RECEIPT", size=15, bold=True)
    pdf.text(12, 26, f"Waybill: {parcel.waybill_number}  |  Route: {parcel.origin_hub.code} -> {parcel.dest_hub.code}  |  {parcel.service_type.upper()}", size=10)
    pdf.line(12, 30, 136 if is_a5 else 198, 30)

    pdf.text(12, 38, "SENDER", size=10, bold=True)
    pdf.text(12, 44, f"{parcel.sender_name} ({parcel.sender_phone})", size=9)
    pdf.text(12, 49, parcel.sender_address[:55], size=9)

    pdf.text(12, 60, "RECEIVER", size=10, bold=True)
    pdf.text(12, 66, f"{parcel.receiver_name} ({parcel.receiver_phone})", size=9)
    pdf.text(12, 71, parcel.receiver_address[:55], size=9)

    pdf.text(12, 84, "PARCEL & CHARGES", size=10, bold=True)
    cod_txt = f"INR {float(parcel.cod_amount):.2f}" if parcel.is_cod else "Prepaid"
    pdf.text(12, 90, f"Weight: {parcel.weight_kg:.2f}kg (Chargeable: {parcel.chargeable_weight_kg:.2f}kg) | Pieces: {parcel.pieces}", size=9)
    pdf.text(12, 96, f"Cargo: {parcel.cargo_description} | Declared Value: INR {float(parcel.declared_value):.2f}", size=9)
    pdf.text(12, 102, f"COD: {cod_txt} | Freight Quote: INR {float(parcel.quoted_price):.2f}", size=9)

    pdf.draw_qr(scan_url, x_mm=12, y_mm=112, size_mm=34)
    pdf.text(50, 124, "Scan QR with phone camera to track:", size=9, bold=True)
    pdf.text(50, 130, scan_url[:62], size=8)
    return pdf.build()


def compute_pod_hash(parcel, epod, events) -> str:
    timeline_str = "|".join(f"{e.id}:{e.event_type}:{e.received_at.isoformat()}:{e.verification}" for e in events)
    canonical = f"{parcel.waybill_number}|{epod.receiver_name}|{epod.verification_method}|{epod.delivered_at.isoformat()}|{epod.signature_key or ''}|{epod.photo_key or ''}|{timeline_str}"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def generate_pod_pdf(parcel, epod, events) -> bytes:
    pdf = _SimplePDF(210, 297)
    pdf.add_page()
    pdf.rect(0, 0, 210, 24, fill=(0.06, 0.46, 0.43), stroke=False)
    pdf.text(12, 11, f"{parcel.origin_hub.brand_name} - TAMPER-EVIDENT ePOD", size=14, bold=True, rgb=(1, 1, 1))
    pdf.text(12, 18, f"Waybill: {parcel.waybill_number} | {parcel.origin_hub.code} -> {parcel.dest_hub.code} | Verify: {epod.verification_method}", size=9, rgb=(1, 1, 1))

    pdf.text(12, 34, f"Received By: {epod.receiver_name} ({epod.receiver_phone or parcel.receiver_phone})", size=11, bold=True)
    pdf.text(12, 41, f"Delivered At: {epod.delivered_at.strftime('%Y-%m-%d %H:%M:%S UTC')} | COD Collected: INR {float(epod.cod_collected):.2f}", size=9.5)
    pdf.text(12, 47, f"SHA-256 Tamper-Evident Seal: {epod.pod_hash}", size=8.5, bold=True)
    pdf.line(12, 52, 198, 52)

    pdf.text(12, 60, "CHAIN OF CUSTODY TIMELINE", size=10.5, bold=True)
    y = 67
    for ev in events:
        if not ev.is_valid:
            continue
        sync = " [OFFLINE SYNC]" if ev.is_offline_sync else ""
        pdf.text(14, y, f"- {ev.received_at.strftime('%Y-%m-%d %H:%M:%S')} | {ev.event_type} | role={ev.scanner_role} | verify={ev.verification}{sync}", size=8.5)
        y += 6
        if y > 265:
            break

    if epod.signature_key or epod.photo_key:
        pdf.text(12, min(y + 8, 275), f"Stored Evidence Keys: sig={epod.signature_key or 'N/A'} | photo={epod.photo_key or 'N/A'}", size=8)
    return pdf.build()
