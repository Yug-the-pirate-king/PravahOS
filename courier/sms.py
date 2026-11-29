"""Explicit SMS delivery via Twilio. Demo OTPs never masquerade as real messages."""
import re
import requests
from django.conf import settings

class SMSDeliveryError(Exception):
    def __init__(self, message, uncertain=False):
        super().__init__(message)
        self.uncertain = uncertain


def configuration():
    provider = getattr(settings, 'SMS_PROVIDER', 'disabled').lower()
    required = ['TWILIO_ACCOUNT_SID','TWILIO_AUTH_TOKEN']
    missing = [name for name in required if not getattr(settings, name, '')]
    if not getattr(settings, 'TWILIO_FROM_NUMBER', '') and not getattr(settings, 'TWILIO_MESSAGING_SERVICE_SID', ''):
        missing.append('TWILIO_FROM_NUMBER or TWILIO_MESSAGING_SERVICE_SID')
    configured = provider == 'twilio' and not missing
    mode = 'sms' if configured else ('demo' if provider == 'disabled' and settings.DEMO_MODE else 'unconfigured')
    return {'provider':provider,'configured':configured,'mode':mode,'missing':missing if provider=='twilio' else []}


def normalize_phone(value):
    clean = re.sub(r'[\s()\-]', '', value or '')
    if clean.startswith('00'):
        clean = '+' + clean[2:]
    if clean.isdigit() and len(clean)==10:
        clean = getattr(settings,'SMS_DEFAULT_COUNTRY_CODE','+91') + clean
    elif clean.isdigit() and clean.startswith('91') and len(clean)==12:
        clean = '+' + clean
    if not re.fullmatch(r'\+[1-9]\d{7,14}', clean):
        raise SMSDeliveryError('The receiver phone number must include a valid country code, such as +91.')
    return clean


def _account():
    if configuration()['mode'] != 'sms':
        raise SMSDeliveryError('SMS is not configured. Ask the administrator to connect an SMS provider.')
    account = settings.TWILIO_ACCOUNT_SID
    if not re.fullmatch(r'AC[0-9a-fA-F]{32}',account):
        raise SMSDeliveryError('The SMS account configuration is invalid.')
    return account


def _decode(response):
    try:
        data = response.json()
    except (ValueError, TypeError):
        raise SMSDeliveryError('The SMS provider returned an unreadable response.', uncertain=True)
    if not isinstance(data,dict):
        raise SMSDeliveryError('The SMS provider returned an unreadable response.',uncertain=True)
    if response.status_code >= 400:
        code = str(data.get('code') or 'request rejected')[:24]
        raise SMSDeliveryError(f'The SMS provider rejected this message (code {code}). Ask the administrator to check the sender and receiver setup.')
    if data.get('status') in {'failed','undelivered','canceled'}:
        raise SMSDeliveryError('The SMS provider could not deliver this message. Check the receiver number and provider delivery log.')
    return data


def send_delivery_otp(parcel, code, ttl_seconds):
    account = _account()
    to = normalize_phone(parcel.receiver_phone)
    data = {'To':to,'Body':f'PravahOS delivery code: {code}. Shipment {parcel.waybill_number}. Valid {max(1, ttl_seconds//60)} minutes. Share only when receiving your parcel.'}
    if settings.TWILIO_MESSAGING_SERVICE_SID:
        data['MessagingServiceSid']=settings.TWILIO_MESSAGING_SERVICE_SID
    else:
        data['From']=settings.TWILIO_FROM_NUMBER
    try:
        response=requests.post(f'https://api.twilio.com/2010-04-01/Accounts/{account}/Messages.json',
            auth=(account,settings.TWILIO_AUTH_TOKEN),data=data,timeout=(5,10))
    except requests.RequestException:
        raise SMSDeliveryError('SMS delivery could not be confirmed. Wait for the message before requesting another code.', uncertain=True)
    result=_decode(response)
    sid=result.get('sid','')
    if not re.fullmatch(r'SM[0-9a-fA-F]{32}',sid):
        raise SMSDeliveryError('SMS submission could not be confirmed. Wait before requesting another code.', uncertain=True)
    return {'sid':sid,'status':result.get('status') or 'accepted','phone':to}


def check_message(sid):
    account=_account()
    if not re.fullmatch(r'SM[0-9a-fA-F]{32}',sid or ''):
        raise SMSDeliveryError('No SMS delivery reference is available.')
    try:
        response=requests.get(f'https://api.twilio.com/2010-04-01/Accounts/{account}/Messages/{sid}.json',
            auth=(account,settings.TWILIO_AUTH_TOKEN),timeout=(5,10))
    except requests.RequestException:
        raise SMSDeliveryError('SMS delivery status is temporarily unavailable.',uncertain=True)
    result=_decode(response)
    return result.get('status') or 'accepted'
