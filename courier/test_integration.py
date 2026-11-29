"""Regression coverage for courier access controls and workspace integration."""
import json
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.utils import timezone
from courier.events import event_bus
from courier.models import Parcel, MobileActor, ShipmentCost, ExceptionTicket, EPOD
from courier.notifications import send_demo_notification
from courier.security import rate_limiter, SESSION_COOKIE_NAME
from courier.seed import seed_unified_demo
from courier import tests as legacy_tests
from workspace.models import Shipment, Cost, Document, Incident, AccountingProfile, JournalEntry

@override_settings(DEMO_MODE=True, SMS_PROVIDER='disabled', PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class CourierWorkspaceIntegrationTests(TestCase):
    _auth_client = legacy_tests.UnifiedPravahOSTests._auth_client
    _book_fresh = legacy_tests.UnifiedPravahOSTests._book_fresh

    @classmethod
    def setUpTestData(cls):
        seed_unified_demo()

    def setUp(self):
        rate_limiter.clear()

    def post(self, client, path, body):
        return client.post(path, data=json.dumps(body), content_type='application/json')

    def test_booking_appears_in_own_customer_workspace_and_not_another_customer(self):
        booking = self._book_fresh()
        parcel = Parcel.objects.get(waybill_number=booking['waybill_number'])
        self.assertEqual(booking['workspace_shipment_id'], parcel.shipment_id)
        sender = MobileActor.objects.get(username='sender_meera')
        self.assertEqual(parcel.shipment.customer.user_id, sender.user_id)
        client = self._auth_client('sender_meera')
        self.assertEqual(client.get(f'/shipments/{parcel.shipment_id}/').status_code, 200)
        other = get_user_model().objects.create_user(username='other', password='test')
        client.force_login(other)
        self.assertEqual(client.get(f'/shipments/{parcel.shipment_id}/').status_code, 404)
        self.assertEqual(client.get(f'/api/v1/shipments/{parcel.waybill_number}/label').status_code, 404)

    def test_public_cannot_enumerate_waybills_or_read_labels(self):
        parcel = Parcel.objects.first()
        client = Client()
        for path in [f'/s/{parcel.waybill_number}', f'/api/v1/tracking/{parcel.waybill_number}', f'/api/v1/tracking/{parcel.waybill_id}', f'/api/v1/shipments/{parcel.waybill_number}/qr.svg']:
            self.assertEqual(client.get(path).status_code, 404, path)
        for suffix in ['label','receipt','barcode.svg']:
            self.assertEqual(client.get(f'/api/v1/shipments/{parcel.opaque_token}/{suffix}').status_code, 401)
        self.assertEqual(client.get(f'/api/v1/delivery/{parcel.opaque_token}/pod.pdf').status_code, 401)
        self.assertEqual(client.get(f'/s/{parcel.opaque_token}').status_code, 200)
        self.assertEqual(client.get(f'/api/v1/shipments/{parcel.opaque_token}/qr.svg').status_code, 200)
        self.assertNotContains(client.get('/mobile-login'), parcel.opaque_token)

    @override_settings(DEMO_MODE=False)
    def test_non_demo_otp_and_all_demo_feeds_fail_closed(self):
        parcel = Parcel.objects.first()
        Parcel.objects.filter(pk=parcel.pk).update(current_status='OUT_FOR_DELIVERY')
        client = Client()
        response = self.post(client, '/api/v1/delivery/otp/request', {'waybill_or_token':parcel.opaque_token})
        self.assertEqual(response.status_code, 503)
        for path in ['/api/v1/demo/live-events','/api/v1/demo/events/stream','/api/v1/demo/inbox','/api/v1/demo/checklist','/demo']:
            self.assertEqual(client.get(path).status_code, 403, path)
        self.assertEqual(self.post(client, '/api/v1/demo/reset', {}).status_code, 403)
        before = len(event_bus.recent_events())
        send_demo_notification(parcel=parcel, template_key='DELIVERY_OTP', recipient_phone=parcel.receiver_phone,
            recipient_name=parcel.receiver_name, otp_code='654321')
        self.assertEqual(len(event_bus.recent_events()), before)

    def test_demo_feeds_require_admin_and_reset_preserves_integrated_records(self):
        for client in [Client(), self._auth_client('sender_meera'), self._auth_client('driver_raj')]:
            self.assertIn(client.get('/api/v1/demo/live-events').status_code, [401,403])
        admin = self._auth_client('admin')
        before = (Parcel.objects.count(), Shipment.objects.count())
        self.assertEqual(self.post(admin, '/api/v1/demo/reset', {}).status_code, 409)
        self.assertEqual(before, (Parcel.objects.count(), Shipment.objects.count()))

    def test_driver_cannot_scan_or_deliver_another_drivers_parcel(self):
        booking = self._book_fresh()
        parcel = Parcel.objects.get(waybill_number=booking['waybill_number'])
        wrong = self._auth_client('driver_amit')
        self.assertEqual(self.post(wrong, '/api/v1/scans/record', {'waybill_or_token':parcel.opaque_token,'event_type':'PICKED_UP'}).status_code,403)
        for endpoint in ['driver/confirm-otp','driver/fallback-epod','driver/failed']:
            self.assertEqual(self.post(wrong, '/api/v1/delivery/'+endpoint, {'waybill_or_token':parcel.opaque_token}).status_code,403)
        self.assertEqual(wrong.get('/api/v1/scans/context/'+parcel.opaque_token).status_code,404)
        parcel.refresh_from_db()
        self.assertEqual(parcel.current_status,'BOOKED')

    def test_mobile_scans_and_verified_pod_sync_into_workspace(self):
        booking = self._book_fresh()
        parcel = Parcel.objects.get(waybill_number=booking['waybill_number'])
        driver = self._auth_client('driver_raj')
        for event in ['PICKED_UP','OUT_FOR_DELIVERY']:
            self.assertEqual(self.post(driver,'/api/v1/scans/record', {'waybill_or_token':parcel.opaque_token,'event_type':event}).status_code,200)
        parcel.shipment.refresh_from_db()
        self.assertEqual(parcel.shipment.status,'transit')
        otp=self.post(driver,'/api/v1/delivery/otp/request',{'waybill_or_token':parcel.opaque_token}).json()['demo_otp_hint']
        response=self.post(driver,'/api/v1/delivery/driver/confirm-otp',{'waybill_or_token':parcel.opaque_token,'otp_code':otp})
        self.assertEqual(response.status_code,200,response.content)
        parcel.shipment.refresh_from_db()
        self.assertEqual(parcel.shipment.status,'delivered')
        document=parcel.shipment.documents.get(kind='pod')
        self.assertEqual(document.status,'approved')
        self.assertTrue(document.file.read().startswith(b'%PDF'))
        self.assertEqual(EPOD.objects.get(parcel=parcel).workspace_document_id,document.pk)

    def test_estimated_costs_are_not_actual_and_actual_costs_and_exceptions_sync_once(self):
        parcel=Parcel.objects.first()
        before=Cost.objects.count()
        ShipmentCost.objects.create(parcel=parcel,cost_stage='ESTIMATED',category='LINEHAUL',amount=Decimal('25'))
        self.assertEqual(Cost.objects.count(),before)
        cost=ShipmentCost.objects.create(parcel=parcel,cost_stage='ACTUAL',category='LINEHAUL',amount=Decimal('40'))
        cost.refresh_from_db()
        self.assertEqual(cost.workspace_cost.amount,Decimal('40'))
        cost.amount=Decimal('45');cost.save()
        self.assertEqual(Cost.objects.count(),before+1)
        ticket=ExceptionTicket.objects.create(parcel=parcel,ticket_code='INTEGRATION-1',exception_type='DAMAGED',title='Damaged parcel',description='Seal torn',sla_due_at=timezone.now())
        ticket.refresh_from_db()
        self.assertEqual(ticket.workspace_incident.shipment_id,parcel.shipment_id)
        ticket.status='RESOLVED';ticket.save()
        ticket.workspace_incident.refresh_from_db()
        self.assertTrue(ticket.workspace_incident.resolved)

    def test_backfill_is_idempotent_and_existing_customer_ownership_is_preserved(self):
        call_command('integrate_courier',verbosity=0)
        before=(Shipment.objects.count(),Cost.objects.count(),Document.objects.count(),Incident.objects.count())
        links=list(Parcel.objects.values_list('pk','shipment_id'))
        call_command('integrate_courier',verbosity=0)
        self.assertEqual(before,(Shipment.objects.count(),Cost.objects.count(),Document.objects.count(),Incident.objects.count()))
        self.assertEqual(links,list(Parcel.objects.values_list('pk','shipment_id')))

    def test_workspace_login_opens_courier_and_mobile_login_opens_workspace(self):
        staff=get_user_model().objects.create_user(username='operator_test',password='pass',is_staff=True)
        client=Client();client.force_login(staff)
        self.assertTrue(client.get('/api/v1/auth/me').json()['authenticated'])
        self.assertEqual(client.get('/api/v1/finance/pnl').status_code,200)
        client=self._auth_client('admin')
        self.assertEqual(client.get('/').status_code,200)
        response=client.post('/accounts/logout/')
        self.assertIn(SESSION_COOKIE_NAME,response.cookies)
        self.assertFalse(client.get('/api/v1/auth/me').json()['authenticated'])

    def test_cookie_api_requires_csrf_and_phone_cookie_never_grants_ownership(self):
        client=Client(enforce_csrf_checks=True)
        client.get('/mobile-login')
        payload={'username':'sender_meera','password':'demo123'}
        self.assertEqual(self.post(client,'/api/v1/auth/login',payload).status_code,403)
        token=client.cookies['csrftoken'].value
        result=client.post('/api/v1/auth/login',data=json.dumps(payload),content_type='application/json',HTTP_X_CSRFTOKEN=token)
        self.assertEqual(result.status_code,200)
        self.assertEqual(self.post(client,'/api/v1/auth/language',{'lang':'hi'}).status_code,403)
        self.assertEqual(client.post('/api/v1/auth/language',data=json.dumps({'lang':'hi'}),content_type='application/json',HTTP_AUTHORIZATION='Bearer '+result.json()['access_token']).status_code,200)

    def test_offline_event_id_cannot_be_reused_for_another_parcel(self):
        first=self._book_fresh();second=self._book_fresh();driver=self._auth_client('driver_raj')
        body={'waybill_or_token':first['opaque_token'],'event_type':'PICKED_UP','client_event_id':'same-id'}
        self.assertEqual(self.post(driver,'/api/v1/scans/record',body).status_code,200)
        body['waybill_or_token']=second['opaque_token']
        self.assertEqual(self.post(driver,'/api/v1/scans/record',body).status_code,409)

    def test_workspace_connection_reuses_booking_and_enforces_document_gate(self):
        user=get_user_model().objects.create_user(username='dispatch_op',password='pass',is_staff=True)
        sender=MobileActor.objects.get(username='sender_meera')
        from courier.workspace_bridge import provision_actor_user
        provision_actor_user(sender)
        from workspace.models import Customer
        customer,_=Customer.objects.get_or_create(user=sender.user,defaults={'name':'Meera'})
        shipment=Shipment.objects.create(customer=customer,mode='road',origin='Mumbai',destination='Delhi',cargo='Parts',weight=2,eta=timezone.localdate(),currency='INR')
        client=Client();client.force_login(user)
        data={'origin_hub':1,'destination_hub':3,'driver':MobileActor.objects.get(username='driver_raj').pk,
            'sender_phone':'9800000000','sender_address':'Mumbai','receiver_name':'Receiver','receiver_phone':'9811111111','receiver_address':'Delhi','quoted_freight':'125','cod_amount':'0'}
        self.assertEqual(client.post(f'/shipments/{shipment.pk}/courier/',data).status_code,302)
        self.assertEqual(client.post(f'/shipments/{shipment.pk}/courier/',data).status_code,302)
        parcel=Parcel.objects.get(shipment=shipment)
        driver=self._auth_client('driver_raj')
        self.assertEqual(self.post(driver,'/api/v1/scans/record',{'waybill_or_token':parcel.opaque_token,'event_type':'PICKED_UP'}).status_code,400)
        for kind in ['invoice','packing']:
            Document.objects.create(shipment=shipment,kind=kind,file='fixture.txt',original_name='fixture.txt',status='approved')
        self.assertEqual(self.post(driver,'/api/v1/scans/record',{'waybill_or_token':parcel.opaque_token,'event_type':'PICKED_UP'}).status_code,200)
        shipment.refresh_from_db()
        self.assertEqual(shipment.status,'transit')
    def test_shared_username_does_not_link_or_elevate_a_workspace_customer(self):
        user=get_user_model().objects.create_user(username='admin',password='customer-pass')
        client=Client();client.force_login(user)
        actor=client.get('/api/v1/auth/me').json()['user']
        self.assertEqual(actor['role'],'sender')
        self.assertNotEqual(actor['id'],MobileActor.objects.get(username='admin').pk)
        self.assertEqual(client.get('/api/v1/finance/pnl').status_code,403)

    def test_manifest_costs_sync_once_and_can_be_posted_through_workspace(self):
        admin=self._auth_client('admin')
        payload={'manifest_code':'MF-BOM-DEL-01','total_linehaul_cost':'100.01'}
        response=self.post(admin,'/api/v1/finance/manifests/allocate-cost',payload)
        self.assertEqual(response.status_code,200,response.content)
        self.assertEqual(sum(Decimal(str(row['allocated_cost'])) for row in response.json()['allocations']),Decimal('100.01'))
        count=Cost.objects.count()
        self.assertTrue(self.post(admin,'/api/v1/finance/manifests/allocate-cost',payload).json()['idempotent_replay'])
        self.assertEqual(Cost.objects.count(),count)
        AccountingProfile.objects.create(name='Test Company',gstin='27ABCDE1234F1Z5',address='Mumbai',state_code='27')
        cost=ShipmentCost.objects.filter(manifest__manifest_code='MF-BOM-DEL-01',cost_stage='ACTUAL').first()
        response=admin.post(f'/costs/{cost.workspace_cost_id}/post/')
        self.assertEqual(response.status_code,302)
        entry=JournalEntry.objects.get(key=f'cost:{cost.workspace_cost_id}')
        self.assertEqual(sum(line.debit for line in entry.lines.all()),cost.amount)
        self.assertEqual(sum(line.credit for line in entry.lines.all()),cost.amount)
        cost.amount += Decimal('1')
        with self.assertRaises(ValueError):
            cost.save()
        cost.refresh_from_db()
        self.assertEqual(cost.amount,cost.workspace_cost.amount)

    def test_closed_period_rejects_courier_cost_allocation(self):
        AccountingProfile.objects.create(name='Test Company',gstin='27ABCDE1234F1Z5',address='Mumbai',state_code='27',closed_through=timezone.localdate())
        admin=self._auth_client('admin')
        count=Cost.objects.count()
        response=self.post(admin,'/api/v1/finance/manifests/allocate-cost',{'manifest_code':'MF-BOM-DEL-01','total_linehaul_cost':'100'})
        self.assertEqual(response.status_code,400)
        self.assertEqual(Cost.objects.count(),count)
    def test_demo_switch_remains_usable_after_accounts_are_integrated(self):
        call_command('integrate_courier',verbosity=0)
        client=Client()
        response=self.post(client,'/api/v1/auth/demo-switch',{'username':'sender_meera'})
        self.assertEqual(response.status_code,200,response.content)
        self.assertEqual(client.get('/').status_code,200)
        self.assertEqual(client.get('/book').status_code,200)
        self.assertEqual(self.post(client,'/api/v1/auth/demo-switch',{'username':'workspace_12345'}).status_code,404)
