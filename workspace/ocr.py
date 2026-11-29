"""Offline neural OCR. Documents are never sent to an external service."""
import re
from functools import lru_cache
from pathlib import Path
from PIL import Image, ImageOps

MAX_PAGES = 10
MAX_PIXELS = 20_000_000


@lru_cache(maxsize=1)
def engine():
    from rapidocr_onnxruntime import RapidOCR
    return RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)


def recognize(image):
    import numpy as np
    if image.width * image.height > MAX_PIXELS:
        raise ValueError("Image exceeds the 20 megapixel OCR limit.")
    image = ImageOps.exif_transpose(image).convert("RGB")
    result, _ = engine()(np.array(image))
    if not result:
        return "", []
    return "\n".join(str(item[1]) for item in result), [float(item[2]) for item in result]


def extract_fields(text):
    patterns = {
        "invoice_number": r"(?:invoice\s*(?:no\.?|number|#))\s*[:\-]?\s*([A-Z0-9][A-Z0-9/\-]{1,39})",
        "awb_number": r"(?:AWB|air\s*waybill|tracking\s*(?:no\.?|number))\s*[:#\-]?\s*([0-9][0-9\- ]{7,20})",
        "gstin": r"\b(\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z])\b",
        "amount": r"(?:grand\s*total|invoice\s*total|total\s*(?:amount|due)?)\s*[:\-]?\s*(?:INR|Rs\.?|₹)?\s*([0-9][0-9,]*\.\d{2})",
        "weight": r"(?:gross\s*weight|weight)\s*[:\-]?\s*([0-9]+(?:\.[0-9]+)?)\s*(?:kg|kgs)\b",
    }
    fields = {}
    for name, pattern in patterns.items():
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            fields[name] = match.group(1).strip().replace(",", "")
    return fields


def process_document(document):
    suffix = Path(document.original_name).suffix.lower()
    document.extraction_status = "processing"
    document.extraction_error = ""
    document.save(update_fields=["extraction_status", "extraction_error"])
    texts, confidences, used_ocr = [], [], False
    try:
        with document.file.open("rb") as stream:
            if suffix == ".txt":
                texts = [stream.read(100_000).decode("utf-8", errors="replace")]
            elif suffix == ".pdf":
                import pypdfium2 as pdfium
                pdf = pdfium.PdfDocument(stream.read())
                try:
                    if len(pdf) > MAX_PAGES:
                        raise ValueError(f"PDF OCR supports at most {MAX_PAGES} pages. Split the document and retry.")
                    for page in pdf:
                        try:
                            textpage = page.get_textpage()
                            try: text = textpage.get_text_range()
                            finally: textpage.close()
                            if len(text.strip()) < 20:
                                width, height = page.get_size()
                                if width * height * 4 > MAX_PIXELS:
                                    raise ValueError("PDF page exceeds the OCR pixel limit.")
                                bitmap = page.render(scale=2)
                                try: text, scores = recognize(bitmap.to_pil())
                                finally: bitmap.close()
                                confidences.extend(scores)
                                used_ocr = True
                            texts.append(text)
                        finally: page.close()
                finally: pdf.close()
            else:
                with Image.open(stream) as image:
                    text, confidences = recognize(image)
                    texts = [text]
                    used_ocr = True
        document.extracted_text = "\n\n".join(texts)[:100_000]
        document.extracted_fields = extract_fields(document.extracted_text)
        document.extraction_engine = "RapidOCR CPU" if used_ocr else "PDF/text extraction"
        document.extraction_confidence = sum(confidences) / len(confidences) if confidences else None
        document.extraction_status = "review" if document.extracted_text.strip() else "failed"
        if not document.extracted_text.strip(): document.extraction_error = "No readable text found. Upload a clearer scan."
    except Exception as error:
        document.extraction_status = "failed"
        document.extraction_error = str(error)[:300]
        document.extracted_text = ""
        document.extracted_fields = {}
        document.extraction_confidence = None
    document.save(update_fields=["extracted_text", "extracted_fields", "extraction_engine", "extraction_confidence", "extraction_status", "extraction_error"])
    return document
