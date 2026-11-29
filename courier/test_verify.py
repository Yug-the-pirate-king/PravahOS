"""Verify integration checks never send real SMS or use local account credentials."""
from unittest.mock import Mock, patch

from django.test import TestCase, Client, override_settings

from courier.models import DeliveryVerification, DemoMessage
from courier.seed import seed_unified_demo
from courier.security import rate_limiter
from courier.test_sms_pdf import SmsAndCourierDocumentTests as Fixtures


@override_settings(
    DEMO_MODE=True, SMS_PROVIDER='twilio_verify',
    TWILIO_ACCOUNT_SID='AC'+'a'*32, TWILIO_AUTH_TOKEN='test-only',
    TWILIO_VERIFY_SERVICE_SID='VA'+'b'*32, TWILIO_FROM_NUMBER='',
    TWILIO_MESSAGING_SERVICE_SID='',
    PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class VerifyOtpTests(TestCase):
    _auth_client = Fixtures._auth_client
    _book_fresh = Fixtures._book_fresh
    ready = Fixtures.ready
    post = Fixtures.post

    @classmethod
    def setUpTestData(cls):
        seed_unified_demo()

    def setUp(self):
        rate_limiter.clear()

    def reply(self, status='pending', http=201):
        return Mock(status_code=http, json=Mock(return_value={
            'sid': 'VE'+'c'*32, 'status': status}))

    def issue(self, parcel, driver):
        with patch('courier.sms.requests.post', return_value=self.reply()) as provider:
            response = self.post(driver, '/api/v1/delivery/otp/request',
                                 {'waybill_or_token': parcel.opaque_token})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertNotIn('demo_otp_hint', response.json())
        self.assertEqual(provider.call_args.kwargs['data'],
                         {'To': '+919812345678', 'Channel': 'sms'})
        dv = DeliveryVerification.objects.filter(parcel=parcel).latest('pk')
        self.assertEqual(dv.code_hash, '')
        self.assertFalse(DemoMessage.objects.filter(
            waybill_number=parcel.waybill_number, template_key='DELIVERY_OTP').exists())
        return dv

    def parcel_driver(self):
        parcel, driver = self.ready()
        parcel.receiver_phone = '9812345678'
        parcel.save()
        return parcel, driver

    def test_driver_checks_provider_and_delivers_once(self):
        parcel, driver = self.parcel_driver()
        dv = self.issue(parcel, driver)
        with patch('courier.sms.requests.post', return_value=self.reply('approved', 200)) as provider:
            response = self.post(driver, '/api/v1/delivery/driver/confirm-otp', {
                'waybill_or_token': parcel.opaque_token, 'otp_code': '123456'})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(provider.call_args.kwargs['data'],
                         {'VerificationSid': dv.provider_message_id, 'Code': '123456'})
        parcel.refresh_from_db()
        self.assertEqual(parcel.current_status, 'DELIVERED')
        with patch('courier.sms.requests.post') as provider:
            again = self.post(driver, '/api/v1/delivery/driver/confirm-otp', {
                'waybill_or_token': parcel.opaque_token, 'otp_code': '123456'})
        self.assertEqual(again.status_code, 400)
        provider.assert_not_called()

    def test_wrong_code_and_provider_failure_never_deliver(self):
        import requests
        parcel, driver = self.parcel_driver()
        dv = self.issue(parcel, driver)
        for reply, expected in [(self.reply('pending', 200), 400), (requests.Timeout(), 502)]:
            with patch('courier.sms.requests.post', side_effect=reply if isinstance(reply, Exception) else None,
                       return_value=reply):
                response = self.post(driver, '/api/v1/delivery/driver/confirm-otp', {
                    'waybill_or_token': parcel.opaque_token, 'otp_code': '123456'})
            self.assertEqual(response.status_code, expected, response.content)
        dv.refresh_from_db()
        parcel.refresh_from_db()
        self.assertEqual(dv.attempts, 2)
        self.assertIsNone(dv.used_at)
        self.assertEqual(parcel.current_status, 'OUT_FOR_DELIVERY')

    def test_receiver_confirmation_and_pending_status(self):
        parcel, driver = self.parcel_driver()
        self.issue(parcel, driver)
        with patch('courier.sms.requests.get') as provider:
            response = Client().get('/api/v1/delivery/otp/status/'+parcel.opaque_token)
        self.assertEqual(response.json()['delivery_status'], 'pending')
        provider.assert_not_called()
        with patch('courier.sms.requests.post', return_value=self.reply('approved', 200)):
            response = self.post(Client(), '/api/v1/delivery/receiver/'+parcel.opaque_token+'/confirm-otp',
                                 {'otp_code': '123456'})
        self.assertEqual(response.status_code, 200, response.content)

    @override_settings(TWILIO_VERIFY_SERVICE_SID='')
    def test_missing_service_fails_closed(self):
        parcel, driver = self.parcel_driver()
        with patch('courier.sms.requests.post') as provider:
            response = self.post(driver, '/api/v1/delivery/otp/request',
                                 {'waybill_or_token': parcel.opaque_token})
        self.assertEqual(response.status_code, 503)
        provider.assert_not_called()
