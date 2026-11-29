"""Live feed regressions: authorization, durable replay, committed scans and per-user reads."""
import json
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.db import transaction
from django.test import Client, TestCase, override_settings
from courier import tests as courier_tests
from courier.models import ScanEvent, Parcel
from courier.seed import seed_unified_demo
from workspace.models import ExchangeEvent, OperationsNotification, NotificationRead
from workspace.notifications import notify_scan
from workspace.live_views import _batch, _async_stream

@override_settings(DEMO_MODE=True, SMS_PROVIDER='disabled', PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class LiveOperationsTests(TestCase):
    _auth_client = courier_tests.UnifiedPravahOSTests._auth_client
    _book_fresh = courier_tests.UnifiedPravahOSTests._book_fresh

    @classmethod
    def setUpTestData(cls):
        seed_unified_demo()

    def setUp(self):
        from courier.security import rate_limiter
        rate_limiter.clear()

    def post(self, client, path, data):
        return client.post(path, data=json.dumps(data), content_type='application/json')

    def pickup(self):
        booking=self._book_fresh()
        driver=self._auth_client('driver_raj')
        body={'waybill_or_token':booking['opaque_token'],'event_type':'PICKED_UP','client_event_id':'live-pickup'}
        response=self.post(driver,'/api/v1/scans/record',body)
        self.assertEqual(response.status_code,200,response.content)
        return booking,driver,body

    def test_live_feed_is_staff_only_including_demo_mode(self):
        for client,status in [(Client(),401),(self._auth_client('sender_meera'),403),(self._auth_client('driver_raj'),403)]:
            for path in ['/api/v1/operations/state/','/api/v1/operations/stream/']:
                self.assertEqual(client.get(path).status_code,status)
            self.assertEqual(self.post(client,'/api/v1/operations/read/',{'through':0}).status_code,status)

    def test_pickup_creates_durable_notification_and_replay_does_not_duplicate(self):
        booking,driver,body=self.pickup()
        notice=OperationsNotification.objects.get(scan__client_event_id='live-pickup')
        self.assertEqual(notice.event.shipment_id,booking['workspace_shipment_id'])
        self.assertEqual(notice.title,'Parcel picked up')
        self.assertEqual(notice.event.topic,'courier.notification')
        self.assertEqual(self.post(driver,'/api/v1/scans/record',body).status_code,200)
        self.assertEqual(OperationsNotification.objects.filter(scan=notice.scan).count(),1)
        self.assertEqual(notify_scan(notice.scan).pk,notice.pk)
        admin=self._auth_client('admin')
        state=admin.get('/api/v1/operations/state/').json()
        self.assertEqual(state['unread'],1)
        self.assertEqual(state['notifications'][0]['kind'],'PICKED_UP')
        self.assertNotIn(booking['opaque_token'],json.dumps(state))
        self.assertNotIn('otp_code',json.dumps(state))

    def test_verified_delivery_notifies_after_pod_is_created(self):
        booking,driver,_=self.pickup()
        self.post(driver,'/api/v1/scans/record',{'waybill_or_token':booking['opaque_token'],'event_type':'OUT_FOR_DELIVERY'})
        otp=self.post(driver,'/api/v1/delivery/otp/request',{'waybill_or_token':booking['opaque_token']}).json()['demo_otp_hint']
        result=self.post(driver,'/api/v1/delivery/driver/confirm-otp',{'waybill_or_token':booking['opaque_token'],'otp_code':otp})
        self.assertEqual(result.status_code,200,result.content)
        notice=OperationsNotification.objects.get(scan__parcel__opaque_token=booking['opaque_token'],scan__event_type='DELIVERED')
        self.assertEqual(notice.title,'Parcel delivered')
        self.assertTrue(notice.event.shipment.documents.filter(kind='pod',status='approved').exists())
        self.assertEqual(notice.event.shipment.status,'delivered')
        count=OperationsNotification.objects.count()
        self.post(driver,'/api/v1/delivery/driver/confirm-otp',{'waybill_or_token':booking['opaque_token'],'otp_code':'000000'})
        self.assertEqual(OperationsNotification.objects.count(),count)

    def test_notifications_roll_back_with_failed_transaction(self):
        booking=self._book_fresh();parcel=Parcel.objects.get(opaque_token=booking['opaque_token'])
        count=OperationsNotification.objects.count()
        with self.assertRaises(RuntimeError):
            with transaction.atomic():
                scan=ScanEvent.objects.create(parcel=parcel,event_type='PICKED_UP',scanner_role='driver')
                notify_scan(scan)
                raise RuntimeError('Rollback shipment operation')
        self.assertEqual(OperationsNotification.objects.count(),count)

    def test_read_state_is_per_admin_and_does_not_mark_later_events(self):
        booking,driver,_=self.pickup()
        first=self._auth_client('admin');second_user=get_user_model().objects.create_user(username='another-admin',is_staff=True)
        second=Client();second.force_login(second_user)
        cursor=first.get('/api/v1/operations/state/').json()['cursor']
        self.post(driver,'/api/v1/scans/record',{'waybill_or_token':booking['opaque_token'],'event_type':'OUT_FOR_DELIVERY'})
        self.assertEqual(self.post(first,'/api/v1/operations/read/',{'through':cursor}).json()['unread'],1)
        self.assertEqual(second.get('/api/v1/operations/state/').json()['unread'],2)
        self.assertEqual(first.get('/api/v1/operations/state/').json()['unread'],1)
        self.assertEqual(NotificationRead.objects.count(),1)

    def test_sse_replays_committed_events_after_last_event_id(self):
        admin=self._auth_client('admin')
        cursor=admin.get('/api/v1/operations/state/').json()['cursor']
        self.pickup()
        response=admin.get('/api/v1/operations/stream/?cursor=0',HTTP_LAST_EVENT_ID=str(cursor))
        self.assertEqual(response.status_code,200)
        self.assertEqual(response['X-Accel-Buffering'],'no')
        stream=iter(response.streaming_content)
        self.assertIn(b'event: connected',next(stream))
        frames=[]
        notice=OperationsNotification.objects.latest('pk')
        while not any(f'"event_id": {notice.event_id}'.encode() in frame for frame in frames):
            frames.append(next(stream))
        self.assertTrue(any(b'Parcel picked up' in frame for frame in frames))
        self.assertTrue(all(int(frame.split(b'\n')[0].split(b': ')[1])>cursor for frame in frames))
        response.close()

    def test_persisted_events_work_without_the_in_memory_event_bus(self):
        self.pickup();admin=self._auth_client('admin')
        from courier.events import event_bus
        with patch.object(event_bus,'recent_events',return_value=[]):
            response=admin.get('/api/v1/operations/state/')
            state=response.json()
            self.assertEqual(state['unread'],1)
            batch=_batch(response.wsgi_request.user.pk,0)
            self.assertTrue(any(event['notification'] for event in batch))

    def test_bad_cursors_and_revoked_permissions_are_rejected(self):
        admin=self._auth_client('admin')
        self.assertEqual(admin.get('/api/v1/operations/stream/?cursor=bad').status_code,400)
        self.assertEqual(self.post(admin,'/api/v1/operations/read/',{'through':-1}).status_code,400)
        state=admin.get('/api/v1/operations/state/')
        user_id=state.wsgi_request.user.pk
        get_user_model().objects.filter(pk=user_id).update(is_staff=False)
        self.assertIsNone(_batch(user_id,0))

    def test_asgi_stream_yields_the_same_replay_frames(self):
        from asgiref.sync import async_to_sync
        event={'pk':123,'shipment_id':1,'topic':'courier.updated','notification':None}
        async def consume():
            stream=_async_stream(1,122)
            connected=await anext(stream)
            frame=await anext(stream)
            await stream.aclose()
            return connected,frame
        with patch('workspace.live_views._batch',return_value=[event]):
            connected,frame=async_to_sync(consume)()
        self.assertIn('event: connected',connected)
        self.assertIn('id: 123',frame)
        self.assertIn('event: operations',frame)
