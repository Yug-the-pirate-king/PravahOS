import base64,json,re,unicodedata
from io import BytesIO
from unittest.mock import Mock,patch
from django.test import Client,TestCase,override_settings
from django.core.management import call_command
from django.core.files.base import ContentFile
from django.utils import timezone
from pypdf import PdfReader, PdfWriter
import pypdfium2 as pdfium
import cv2
import numpy as np
from courier import tests as legacy_tests
from courier.models import Parcel,DeliveryVerification,DemoMessage,EPOD
from courier.security import hash_otp,rate_limiter
from courier.seed import seed_unified_demo
from courier.pdf_engine import generate_thermal_label_pdf,generate_pickup_receipt_pdf,generate_bulk_labels_pdf,generate_pod_pdf

SMS_CONFIG={'SMS_PROVIDER':'twilio','TWILIO_ACCOUNT_SID':'AC'+'a'*32,'TWILIO_AUTH_TOKEN':'unit-test-secret','TWILIO_FROM_NUMBER':'+15005550006','TWILIO_MESSAGING_SERVICE_SID':''}

@override_settings(DEMO_MODE=True,SMS_PROVIDER='disabled',PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class SmsAndCourierDocumentTests(TestCase):
    _auth_client=legacy_tests.UnifiedPravahOSTests._auth_client
    _book_fresh=legacy_tests.UnifiedPravahOSTests._book_fresh
    @classmethod
    def setUpTestData(cls):seed_unified_demo()
    def setUp(self):rate_limiter.clear()
    def post(self,client,path,body):return client.post(path,data=json.dumps(body),content_type='application/json')
    def ready(self):
        booking=self._book_fresh();parcel=Parcel.objects.get(opaque_token=booking['opaque_token']);parcel.current_status='OUT_FOR_DELIVERY';parcel.save()
        return parcel,self._auth_client('driver_raj')
    def queued(self):return Mock(status_code=201,json=Mock(return_value={'sid':'SM'+'b'*32,'status':'queued'}))

    def test_demo_never_claims_to_send_sms(self):
        parcel,driver=self.ready()
        with patch('courier.sms.requests.post') as provider:
            response=self.post(driver,'/api/v1/delivery/otp/request',{'waybill_or_token':parcel.opaque_token})
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json()['mode'],'demo')
        self.assertIn('No SMS was sent',response.json()['detail'])
        self.assertIn('demo_otp_hint',response.json())
        provider.assert_not_called()
        page=driver.get('/s/'+parcel.opaque_token)
        self.assertContains(page,'Show demo OTP (no SMS)')
        public=Client().get('/s/'+parcel.opaque_token)
        self.assertContains(public,'No SMS is sent')

    @override_settings(DEMO_MODE=False)
    def test_no_sms_provider_is_an_actionable_failure_not_fake_success(self):
        parcel,driver=self.ready()
        before=DeliveryVerification.objects.count()
        response=self.post(driver,'/api/v1/delivery/otp/request',{'waybill_or_token':parcel.opaque_token})
        self.assertEqual(response.status_code,503)
        self.assertFalse(response.json()['sms_configured'])
        self.assertEqual(DeliveryVerification.objects.count(),before)
        self.assertContains(driver.get('/s/'+parcel.opaque_token),'SMS has not been set up')

    @override_settings(**SMS_CONFIG)
    def test_real_sms_is_submitted_to_receiver_and_code_is_never_returned(self):
        parcel,driver=self.ready();parcel.receiver_phone='98123 45678';parcel.save()
        with patch('courier.sms.requests.post',return_value=self.queued()) as provider:
            response=self.post(driver,'/api/v1/delivery/otp/request',{'waybill_or_token':parcel.opaque_token})
        self.assertEqual(response.status_code,200,response.content)
        self.assertEqual(response.json()['mode'],'sms')
        self.assertEqual(response.json()['delivery_status'],'queued')
        self.assertNotIn('demo_otp_hint',response.json())
        kwargs=provider.call_args.kwargs
        self.assertEqual(kwargs['data']['To'],'+919812345678')
        self.assertTrue(provider.call_args.args[0].startswith('https://api.twilio.com/2010-04-01/Accounts/AC'))
        code=re.search(r'code: (\d{6})',kwargs['data']['Body']).group(1)
        verification=DeliveryVerification.objects.filter(parcel=parcel,method='OTP').latest('pk')
        self.assertEqual(verification.code_hash,hash_otp(code,parcel.opaque_token))
        self.assertNotIn(code,response.content.decode())
        self.assertFalse(DemoMessage.objects.filter(waybill_number=parcel.waybill_number,template_key='DELIVERY_OTP').exists())
        confirmed=self.post(driver,'/api/v1/delivery/driver/confirm-otp',{'waybill_or_token':parcel.opaque_token,'otp_code':code})
        self.assertEqual(confirmed.status_code,200,confirmed.content)

    @override_settings(**SMS_CONFIG)
    def test_provider_rejection_invalidates_the_unsent_code(self):
        parcel,driver=self.ready()
        rejected=Mock(status_code=400,json=Mock(return_value={'code':21608,'message':'private provider detail'}))
        with patch('courier.sms.requests.post',return_value=rejected):
            response=self.post(driver,'/api/v1/delivery/otp/request',{'waybill_or_token':parcel.opaque_token})
        self.assertEqual(response.status_code,502)
        verification=DeliveryVerification.objects.filter(parcel=parcel,method='OTP').latest('pk')
        self.assertEqual(verification.delivery_status,'failed')
        self.assertLessEqual(verification.expires_at,timezone.now())
        self.assertNotIn('private provider detail',response.content.decode())

    @override_settings(**SMS_CONFIG)
    def test_uncertain_submission_does_not_cause_repeat_sms_charges(self):
        import requests
        parcel,driver=self.ready()
        with patch('courier.sms.requests.post',side_effect=requests.Timeout) as provider:
            first=self.post(driver,'/api/v1/delivery/otp/request',{'waybill_or_token':parcel.opaque_token})
            second=self.post(driver,'/api/v1/delivery/otp/request',{'waybill_or_token':parcel.opaque_token})
        self.assertEqual(first.status_code,502)
        self.assertEqual(first.json()['delivery_status'],'unknown')
        self.assertEqual(second.status_code,429)
        self.assertEqual(provider.call_count,1)

    @override_settings(**SMS_CONFIG)
    def test_sms_delivery_status_does_not_disclose_code_or_message_reference(self):
        parcel,driver=self.ready()
        with patch('courier.sms.requests.post',return_value=self.queued()):self.post(driver,'/api/v1/delivery/otp/request',{'waybill_or_token':parcel.opaque_token})
        with patch('courier.sms.requests.get',return_value=Mock(status_code=200,json=Mock(return_value={'status':'delivered'}))):
            response=Client().get('/api/v1/delivery/otp/status/'+parcel.opaque_token)
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json()['delivery_status'],'delivered')
        self.assertNotIn('SM'+'b'*32,response.content.decode())
        self.assertEqual(Client().get('/api/v1/delivery/otp/status/'+parcel.waybill_number).status_code,404)

    def test_label_has_correct_print_size_and_scannable_qr(self):
        parcel=Parcel.objects.first();url='http://192.168.29.126:8000/s/'+parcel.opaque_token
        data=generate_thermal_label_pdf(parcel,url);reader=PdfReader(BytesIO(data))
        self.assertEqual(len(reader.pages),1)
        self.assertAlmostEqual(float(reader.pages[0].mediabox.width),288,delta=1)
        self.assertAlmostEqual(float(reader.pages[0].mediabox.height),432,delta=1)
        document=pdfium.PdfDocument(data);pil=document[0].render(scale=3).to_pil().convert('RGB')
        decoded,_,_=cv2.QRCodeDetector().detectAndDecode(np.array(pil))
        self.assertEqual(decoded,url)
        document.close()

    def test_receipts_wrap_full_addresses_and_are_named_for_their_purpose(self):
        parcel=Parcel.objects.first();parcel.receiver_address='Flat 207, Example Apartments, Second Cross Street, Sector 12, New Delhi, Delhi 110001, Near Main Post Office'
        for paper in ['A4','A5']:
            reader=PdfReader(BytesIO(generate_pickup_receipt_pdf(parcel,'http://example.test/s/'+parcel.opaque_token,paper)))
            text=unicodedata.normalize('NFKC',' '.join(' '.join(page.extract_text() for page in reader.pages).split()))
            self.assertIn(parcel.receiver_address,text)
            self.assertIn('This is not a tax invoice',text)
            self.assertIn('Booking receipt',reader.metadata.title)
            self.assertEqual(len(reader.pages),1,paper)

    def test_bulk_labels_have_one_page_per_parcel(self):
        parcels=list(Parcel.objects.all()[:2]);reader=PdfReader(BytesIO(generate_bulk_labels_pdf([(parcel,'http://example.test/s/'+parcel.opaque_token) for parcel in parcels])))
        self.assertEqual(len(reader.pages),2)

    def test_pod_contains_all_history_and_hides_internal_storage_keys(self):
        proof=EPOD.objects.first();events=list(proof.parcel.scan_events.all())
        many=[]
        from copy import copy
        for index in range(80):
            event=copy(events[0]);event.event_type='CHECKPOINT_'+str(index);many.append(event)
        reader=PdfReader(BytesIO(generate_pod_pdf(proof.parcel,proof,many)))
        self.assertGreater(len(reader.pages),1)
        text=' '.join(page.extract_text() for page in reader.pages)
        self.assertIn('Checkpoint 79'.lower(),text.lower())
        self.assertNotIn('Stored Evidence Keys',text)
        self.assertIn(proof.pod_hash,text.replace('\n',''))

    def test_refresh_command_preserves_document_identity_and_is_idempotent(self):
        proof=EPOD.objects.exclude(workspace_document=None).first();doc=proof.workspace_document
        original_status=doc.status
        old=PdfWriter();old.add_blank_page(width=100,height=100);old.add_metadata({'/Title':'Old delivery proof'});buffer=BytesIO();old.write(buffer)
        doc.file.save('old-delivery-proof.pdf',ContentFile(buffer.getvalue()),save=True)
        call_command('refresh_courier_pdfs',verbosity=0)
        doc.refresh_from_db();first_file=doc.file.name
        self.assertEqual(doc.status,original_status)
        with doc.file.open('rb') as stream:self.assertEqual(PdfReader(stream).metadata.get('/Keywords'),'PravahOS Courier PDF v2')
        call_command('refresh_courier_pdfs',verbosity=0)
        doc.refresh_from_db();self.assertEqual(doc.file.name,first_file)


    def test_print_and_phone_qrs_decode_the_same_previously_failing_payload(self):
        from courier.barcodes import qr_to_png_bytes
        from PIL import Image
        parcel=Parcel.objects.first()
        url='http://192.168.29.126:8000/s/yifWkmWyfkSYfDSO7uqbAQ'
        image=np.array(Image.open(BytesIO(qr_to_png_bytes(url))).convert('RGB'))
        self.assertEqual(cv2.QRCodeDetector().detectAndDecode(image)[0],url)
        document=pdfium.PdfDocument(generate_thermal_label_pdf(parcel,url))
        try:
            image=np.array(document[0].render(scale=3).to_pil().convert('RGB'))
            self.assertEqual(cv2.QRCodeDetector().detectAndDecode(image)[0],url)
        finally:
            document.close()
