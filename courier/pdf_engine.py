"""Printer languages and delivery-record fingerprint; PDF layout lives in documents_pdf."""
import hashlib
from courier.documents_pdf import generate_thermal_label_pdf, generate_bulk_labels_pdf, generate_pickup_receipt_pdf, generate_pod_pdf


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


def compute_pod_hash(parcel, epod, events) -> str:
    timeline_str = "|".join(f"{e.id}:{e.event_type}:{e.received_at.isoformat()}:{e.verification}" for e in events)
    canonical = f"{parcel.waybill_number}|{epod.receiver_name}|{epod.verification_method}|{epod.delivered_at.isoformat()}|{epod.signature_key or ''}|{epod.photo_key or ''}|{timeline_str}"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
