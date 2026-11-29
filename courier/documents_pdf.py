"""Readable, printable courier documents with embedded fonts and vector barcodes."""
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape
from django.utils import timezone
from PIL import Image as PILImage
from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import BaseDocTemplate, Frame, PageTemplate, Paragraph, Table, TableStyle, Spacer, PageBreak, KeepInFrame, Image
from reportlab.graphics.shapes import Drawing, Rect
import qrcode
from reportlab.graphics.barcode.code128 import Code128
from courier.storage import storage

FONT_DIR=Path(__file__).with_name('fonts')
for family in ['NotoSans','NotoSansDevanagari']:
    for weight in ['Regular','Bold']:
        name=f'{family}-{weight}'
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name,str(FONT_DIR/(name+'.ttf'))))
TEAL=colors.HexColor('#087f72'); INK=colors.HexColor('#19333b'); MUTED=colors.HexColor('#617781'); LINE=colors.HexColor('#dce6e5'); LIGHT=colors.HexColor('#f1f7f5')


def _p(value, size=9, bold=False, color=INK, leading=None, align=0):
    value=str(value or '')
    family='NotoSansDevanagari' if any('\u0900'<=c<='\u097f' for c in value) else 'NotoSans'
    style=ParagraphStyle('courier',fontName=family+('-Bold' if bold else '-Regular'),fontSize=size,leading=leading or size*1.45,textColor=color,alignment=align,spaceAfter=0,shaping=1 if family=='NotoSansDevanagari' else 0,splitLongWords=True)
    return Paragraph(escape(value).replace('\n','<br/>'),style)


def _date(value):
    if not value:return '-'
    if timezone.is_naive(value):value=timezone.make_aware(value)
    return timezone.localtime(value).strftime('%d %b %Y, %I:%M %p %Z')


def _qr(value,size=38*mm):
    code=qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M,border=4)
    code.add_data(value);code.make(fit=True)
    matrix=code.get_matrix();module=size/len(matrix)
    drawing=Drawing(size,size)
    for row,line in enumerate(matrix):
        for column,black in enumerate(line):
            if black:drawing.add(Rect(column*module,size-(row+1)*module,module,module,fillColor=colors.black,strokeColor=None))
    return drawing


def _table(rows,widths,padding=8,bg=None):
    table=Table(rows,colWidths=widths,hAlign='LEFT')
    commands=[('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),padding),('RIGHTPADDING',(0,0),(-1,-1),padding),('TOPPADDING',(0,0),(-1,-1),padding),('BOTTOMPADDING',(0,0),(-1,-1),padding)]
    if bg:commands.append(('BACKGROUND',(0,0),(-1,-1),bg))
    table.setStyle(TableStyle(commands));return table


def _build(story,title,pagesize,margin=16*mm,footer=True):
    target=BytesIO();width,height=pagesize
    doc=BaseDocTemplate(target,pagesize=pagesize,leftMargin=margin,rightMargin=margin,topMargin=margin,bottomMargin=margin,title=title,author='PravahOS',pageCompression=1)
    frame=Frame(margin,margin,width-2*margin,height-2*margin,leftPadding=0,rightPadding=0,topPadding=0,bottomPadding=0)
    def page(canvas,document):
        canvas.setTitle(title);canvas.setAuthor('PravahOS');canvas.setKeywords('PravahOS Courier PDF v2')
        if footer:
            canvas.setStrokeColor(LINE);canvas.line(margin,11*mm,width-margin,11*mm)
            canvas.setFont('NotoSans-Regular',6.5);canvas.setFillColor(MUTED)
            canvas.drawString(margin,7*mm,'PravahOS | '+title.split(' - ')[0])
            canvas.drawRightString(width-margin,7*mm,f'Page {document.page}')
    doc.addPageTemplates(PageTemplate(id='courier',frames=[frame],onPage=page));doc.build(story);return target.getvalue()


def _heading(parcel,kind,width,compact=False):
    right=[_p(kind.upper(),8,True,TEAL,align=2),Spacer(1,4),_p(parcel.waybill_number,11,True,align=2),_p(_date(parcel.created_at),6.8,color=MUTED,align=2)]
    left=[_p(parcel.origin_hub.brand_name,16 if not compact else 12,True,TEAL),_p('CONNECTED COURIER OPERATIONS',6.3,color=MUTED)]
    return [_table([[left,right]],[width*.49,width*.51],padding=0),Spacer(1,(4 if compact else 6)*mm),_table([[_p(parcel.origin_hub.city+'  to  '+parcel.dest_hub.city,12 if not compact else 10,True),_p(parcel.service_type.replace('_',' ').title(),9,True,align=2)]],[width*.72,width*.28],padding=7 if compact else 10,bg=LIGHT),Spacer(1,(3 if compact else 5)*mm)]


def _contact(label,name,phone,address,size=9):
    return [_p(label.upper(),7,True,TEAL),Spacer(1,6),_p(name,size+1,True),Spacer(1,3),_p(phone,size,color=MUTED),Spacer(1,5),_p(address,size)]


def _thermal_story(parcel,url):
    width=93.6*mm
    brand=_table([[_p(parcel.origin_hub.brand_name,10,True,colors.white),_p(parcel.service_type.upper(),7.5,True,colors.white,align=2)]],[width*.69,width*.31],padding=7,bg=TEAL)
    route=_table([[_p(f'{parcel.origin_hub.code} - {parcel.dest_hub.code}',19,True),[_p('CASH ON DELIVERY' if parcel.is_cod else 'PREPAID',7,True,TEAL,align=2),_p(f'INR {parcel.cod_amount:,.2f}' if parcel.is_cod else f'{parcel.pieces} parcel(s)',10,True,align=2)]]],[width*.55,width*.45],padding=6,bg=LIGHT)
    receiver=KeepInFrame(width-12,35*mm,_contact('Deliver to',parcel.receiver_name,parcel.receiver_phone,parcel.receiver_address,8),mode='shrink',hAlign='LEFT')
    sender=KeepInFrame(width*.54-12,36*mm,_contact('Sender',parcel.sender_name,parcel.sender_phone,parcel.sender_address,7),mode='shrink',hAlign='LEFT')
    qr=[_qr(url,38*mm),_p('SCAN TO TRACK / CONFIRM',5.8,True,align=1)]
    contacts=_table([[sender,qr]],[width*.54,width*.46],padding=6)
    contacts.setStyle(TableStyle([('LINEABOVE',(0,0),(-1,0),.5,LINE)]))
    probe=Code128(parcel.waybill_number,barHeight=13*mm,barWidth=1,lquiet=4*mm,rquiet=4*mm)
    barwidth=min(.45*mm,(width-8*mm)/(probe.width-8*mm))
    barcode=Code128(parcel.waybill_number,barHeight=13*mm,barWidth=barwidth,lquiet=4*mm,rquiet=4*mm,humanReadable=False)
    barcode.hAlign='CENTER'
    return [brand,Spacer(1,2*mm),route,Spacer(1,2*mm),_table([[receiver]],[width],padding=6),contacts,Spacer(1,1.5*mm),barcode,_p(parcel.waybill_number,10,True,align=1),Spacer(1,2*mm),_p(f'{parcel.weight_kg:.2f} kg actual | {parcel.chargeable_weight_kg:.2f} kg chargeable | {parcel.pieces} parcel(s)',6.4,align=1),_p('Parcel label - print at actual size (4 x 6 inches)',5.8,color=MUTED,align=1)]


def generate_thermal_label_pdf(parcel,scan_url):
    return _build(_thermal_story(parcel,scan_url),'Parcel label - '+parcel.waybill_number,(101.6*mm,152.4*mm),margin=4*mm,footer=False)


def generate_bulk_labels_pdf(items):
    story=[]
    for index,(parcel,url) in enumerate(items):
        if index:story.append(PageBreak())
        story.extend(_thermal_story(parcel,url))
    return _build(story,'Parcel labels',(101.6*mm,152.4*mm),margin=4*mm,footer=False)


def generate_pickup_receipt_pdf(parcel,scan_url,paper='A4'):
    small=paper.upper()=='A5';pagesize=(148*mm,210*mm) if small else (210*mm,297*mm)
    margin=(10 if small else 16)*mm;width=pagesize[0]-2*margin;size=8 if small else 9.3
    story=_heading(parcel,'Booking receipt',width,small)
    story.append(_p('A handover record for the sender and courier. This is not a tax invoice.',size-1,color=MUTED));story.append(Spacer(1,(2 if small else 4)*mm))
    contacts=_table([[_contact('Sender',parcel.sender_name,parcel.sender_phone,parcel.sender_address,size),_contact('Receiver',parcel.receiver_name,parcel.receiver_phone,parcel.receiver_address,size)]],[width/2,width/2],padding=6 if small else 9)
    contacts.setStyle(TableStyle([('BOX',(0,0),(-1,-1),.5,LINE),('LINEAFTER',(0,0),(0,-1),.5,LINE)]));story.extend([contacts,Spacer(1,(3 if small else 5)*mm),_p('PARCEL DETAILS',8,True,TEAL),Spacer(1,2*mm)])
    rows=[[_p('Contents',size,color=MUTED),_p(parcel.cargo_description,size)],[_p('Parcels / weight',size,color=MUTED),_p(f'{parcel.pieces} parcel(s) | {parcel.weight_kg:.2f} kg actual | {parcel.chargeable_weight_kg:.2f} kg chargeable',size)],[_p('Declared value',size,color=MUTED),_p(f'INR {parcel.declared_value:,.2f}',size)]]
    story.extend([_table(rows,[width*.29,width*.71],padding=3 if small else 5),Spacer(1,(2 if small else 4)*mm)])
    money=_table([[_p('QUOTED FREIGHT',7,True,TEAL),_p(f'INR {parcel.quoted_price:,.2f}',14,True,TEAL,align=2)],[_p('Receiver collection (merchant COD)',size,color=MUTED),_p(f'INR {parcel.cod_amount:,.2f}' if parcel.is_cod else 'No COD collection',size,True,align=2)]],[width*.60,width*.40],padding=6 if small else 9,bg=LIGHT)
    story.extend([money,Spacer(1,2*mm),_p('Freight estimate and merchant collection are separate. Applicable taxes and payment terms appear on the final invoice.',size-1,color=MUTED),Spacer(1,(3 if small else 5)*mm)])
    qrsize=(28 if small else 43)*mm
    track=[_p('TRACK & CONFIRM HANDOVER',8,True,TEAL),Spacer(1,5),_p('Scan this QR with the phone camera. Assigned drivers can sign in to confirm pickup or delivery.',size),Spacer(1,5),_p(scan_url,size-1,color=MUTED)]
    story.extend([_table([[track,_qr(scan_url,qrsize)]],[width-qrsize-10,qrsize+10],padding=4),Spacer(1,(3 if small else 6)*mm)])
    story.append(_table([[_p('Sender handover signature',size,color=MUTED),_p('Courier pickup signature',size,color=MUTED)],[_p('________________________',size),_p('________________________',size)]],[width/2,width/2],padding=3 if small else 5))
    return _build(story,'Booking receipt - '+parcel.waybill_number,pagesize,margin=margin)


def _evidence(key,label,maxwidth,maxheight):
    if not key:return [_p(label,8,True),_p('No image recorded for this verification method.',7.5,color=MUTED)]
    try:
        raw=storage.read_bytes(key)
        with PILImage.open(BytesIO(raw)) as image:
            width,height=image.size
            factor=min(maxwidth/width,maxheight/height)
        return [_p(label,8,True),Spacer(1,5),Image(BytesIO(raw),width=width*factor,height=height*factor)]
    except (OSError,ValueError,FileNotFoundError):
        return [_p(label,8,True),_p('Image could not be rendered; the delivery record remains available in the app.',7.5,color=MUTED)]


def generate_pod_pdf(parcel,epod,events):
    width=178*mm;story=_heading(parcel,'Proof of delivery',width)
    story.extend([_p('DELIVERY CONFIRMED',8,True,TEAL),Spacer(1,3*mm),_p(epod.receiver_name,17,True),_p(epod.receiver_phone or parcel.receiver_phone,9,color=MUTED),Spacer(1,5*mm)])
    methods={'OTP':'Receiver confirmation code','RECEIVER_OTP':'Receiver confirmation code','QR_HANDSHAKE':'Receiver QR confirmation','EPOD_FALLBACK':'Receiver signature / photo'}
    details=[[_p('Delivered',9,color=MUTED),_p(_date(epod.delivered_at),9,True)],[_p('Verification',9,color=MUTED),_p(methods.get(epod.verification_method,epod.verification_method.replace('_',' ').title()),9)],[_p('Delivery address',9,color=MUTED),_p(parcel.receiver_address,9)],[_p('COD collected',9,color=MUTED),_p(f'INR {epod.cod_collected:,.2f}',9,True)]]
    story.extend([_table(details,[width*.26,width*.74],padding=8,bg=LIGHT),Spacer(1,6*mm)])
    evidence=_table([[_evidence(epod.signature_key,'RECEIVER SIGNATURE',width*.44,30*mm),_evidence(epod.photo_key,'DELIVERY PHOTO',width*.44,48*mm)]],[width/2,width/2],padding=9)
    evidence.setStyle(TableStyle([('BOX',(0,0),(-1,-1),.5,LINE)]));story.extend([evidence,Spacer(1,6*mm),_p('SHIPMENT HISTORY',9,True,TEAL),Spacer(1,3*mm)])
    history=[[_p('WHEN',7,True,TEAL),_p('CHECKPOINT',7,True,TEAL),_p('CONFIRMED BY',7,True,TEAL)]]
    labels={'BOOKED':'Booking created','PICKED_UP':'Picked up from sender','HUB_IN':'Arrived at hub','HUB_OUT':'Departed hub','OUT_FOR_DELIVERY':'Out for delivery','DELIVERED':'Delivered to receiver','DELIVERY_FAILED':'Delivery attempted','RTO_INITIATED':'Return to sender initiated'}
    for event in sorted((item for item in events if item.is_valid),key=lambda item:item.received_at):
        actor=event.scanned_by.full_name if event.scanned_by_id else event.scanner_role.replace('_',' ').title()
        checkpoint=labels.get(event.event_type,event.event_type.replace('_',' ').title())
        if event.location_hub_id:checkpoint+=' - '+event.location_hub.name
        if event.is_offline_sync:checkpoint+=' (offline scan synced)'
        history.append([_p(_date(event.received_at),7.5),_p(checkpoint,8),_p(actor,7.5,color=MUTED)])
    table=_table(history,[width*.28,width*.44,width*.28],padding=7);table.repeatRows=1
    table.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),LIGHT),('LINEBELOW',(0,0),(-1,-1),.4,LINE)]))
    story.extend([table,Spacer(1,5*mm),_p('DELIVERY RECORD CHECKSUM (SHA-256)',6.5,True,MUTED),_p(epod.pod_hash,6.5,color=MUTED),_p('This checksum identifies the recorded delivery details. Keep this document with the shipment record.',7,color=MUTED)])
    return _build(story,'Proof of delivery - '+parcel.waybill_number,(210*mm,297*mm))
