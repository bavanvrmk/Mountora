import io
import os
from pathlib import Path
from types import SimpleNamespace
import unittest

from beta_session_state import BetaSessionState, StopReason
from finder_write_dav import FinderMockHandler
from native_mock_dav import NativeMockDevice, UploadSource
from webdav import Failure

WORKER = os.environ.get('MACDROIDBRIDGE_MOCK_USB_WORKER')
AUTH = 'Basic ZmluZGVyOnByaXZhdGU='
HOST = '127.0.0.1:18765'


class SessionRecoveryTests(unittest.TestCase):
    def test_declared_upload_coalesces_without_overreading_or_masking_short_body(self):
        source = UploadSource([b'a' * 8192] * 8 + [b'end'], None, coalesce=True)
        self.assertEqual(source.pull(65524), b'a' * 65524)
        self.assertEqual(source.pull(15), b'a' * 12 + b'end')
        self.assertIsNone(source.error)
        incomplete = UploadSource([b'partial'], None, coalesce=True)
        self.assertEqual(incomplete.pull(8), b'')
        self.assertEqual(incomplete.error.status, 400)

    def test_read_batching_needs_authenticated_binary_capability_and_bounded_count(self):
        from unittest.mock import Mock, patch
        from native_mock_dav import GuardedUSBDevice, ORDINARY_WINDOW
        token = 'c' * 48
        for advertised, personal, binary, expected in (
                (4, True, True, 4), (None, True, True, 1), (True, True, True, 1),
                (4.0, True, True, 1), (5, True, True, 1), (4, False, True, 1),
                (4, True, False, 1)):
            hello = dict(mock=False, sessionToken=token, ordinaryReadWindow=ORDINARY_WINDOW,
                         personalStorage=personal, binaryRead=binary, readBatchWindows=advertised)
            with patch.object(GuardedUSBDevice, '_rpc', return_value=hello):
                device = GuardedUSBDevice(Mock(), session_token=token, control_output=io.BytesIO())
            self.assertEqual(device.read_batch_windows, expected)

    def test_binary_window_rejects_short_and_oversized_replies_and_stops_session(self):
        for reply in (b'{"status":200,"binaryCount":2}\nx', b'{"status":200,"binaryCount":3}\nxyz'):
            device = NativeMockDevice.__new__(NativeMockDevice)
            device._process = SimpleNamespace(stdin=io.BytesIO())
            device.session_state = BetaSessionState()
            device._binary_read = True
            device.reconnect_required = False
            device.read_window_size = 524288
            device.read_batch_windows = 1
            device._reply_limit = 65536
            device._control_output = io.BytesIO(reply)
            with self.assertRaises(Failure):
                device._rpc('read', handle=10, count=2, offset=0)
            self.assertEqual(device.session_state.snapshot()['state'], StopReason.WORKER_EXIT)
            self.assertNotIn('uncertain', device._recovery_failure().reason)

    def test_telemetry_distinguishes_forwarded_payload_and_dav_output(self):
        activity = BetaSessionState()
        activity.begin_upload(16384)
        activity.forwarded(4096)
        self.assertEqual(activity.snapshot(), {'state': 'ready', 'sentToFinder': 0,
                                              'uploadSize': 16384, 'uploadForwarded': 4096})
        activity.record_delivery(SimpleNamespace(status=206, sent=32768, complete=False))
        activity.record_delivery(SimpleNamespace(status=503, sent=512))
        self.assertEqual(activity.snapshot()['sentToFinder'], 32768)
        activity.finish_upload()
        self.assertNotIn('uploadSize', activity.snapshot())

    def test_sleep_lock_mode_change_and_disconnect_are_sticky(self):
        for reason in (StopReason.SLEEP, StopReason.LOCKED, StopReason.USB_MODE, StopReason.USB_LOST):
            with self.subTest(reason=reason):
                state = BetaSessionState()
                state.stop(reason)
                state.stop(StopReason.CLOSED)
                self.assertEqual(state.snapshot()['state'], reason)
                with self.assertRaises(Failure):
                    state.begin_upload(1)
                with self.assertRaises(Failure):
                    state.check()

    @unittest.skipUnless(WORKER, 'requires the mock USB worker')
    def test_uncertain_upload_cannot_resume_or_admit_cleanup(self):
        device = NativeMockDevice(Path(WORKER), mode='unsettled')
        self.addCleanup(device.close)
        handler = FinderMockHandler(device, authorization=AUTH, authority=HOST)
        def request(method, path, declared, data=b''):
            head = f'{method} {path} HTTP/1.1\r\nHost: {HOST}\r\nAuthorization: {AUTH}\r\nContent-Length: {declared}\r\n\r\n'
            return handler.dispatch(io.BytesIO(head.encode() + data))
        self.assertEqual(request('PUT', '/Phone/control.bin', 4, b'keep').status, 201)
        self.assertEqual(request('PUT', '/Phone/interrupted.bin', 50, b'partial').status, 503)
        self.assertEqual(device.snapshot_status()['state'], StopReason.UNCERTAIN_WRITE)
        before = device.stats()['packets']
        self.assertEqual(request('DELETE', '/Phone/control.bin', 0).status, 503)
        self.assertEqual(request('PUT', '/Phone/interrupted.bin', 4, b'else').status, 503)
        self.assertEqual(device.stats()['packets'], before)

    @unittest.skipUnless(WORKER, 'requires the mock USB worker')
    def test_mock_worker_exit_invalidates_cached_catalog(self):
        device = NativeMockDevice(Path(WORKER), mode='deny')
        self.addCleanup(device.close)
        self.assertIsNotNone(device.root())
        device._process.kill()
        device._process.wait(timeout=3)
        self.assertEqual(device.snapshot_status()['state'], StopReason.WORKER_EXIT)
        with self.assertRaises(Failure):
            device.root()

    @unittest.skipUnless(WORKER, 'requires the mock USB worker')
    def test_interrupted_download_releases_transfer_lease_and_counts_only_delivery(self):
        from webdav import send
        device = NativeMockDevice(Path(WORKER), mode='deny')
        self.addCleanup(device.close)
        handler = FinderMockHandler(device, authorization=AUTH, authority=HOST)
        fixture = b'x' * 65568
        def request(method, path, data=b''):
            head = (f'{method} {path} HTTP/1.1\r\nHost: {HOST}\r\nAuthorization: {AUTH}\r\n'
                    f'Content-Length: {len(data)}\r\n\r\n')
            return handler.dispatch(io.BytesIO(head.encode() + data))
        self.assertEqual(request('PUT', '/Phone/file.bin', fixture).status, 201)

        class DroppedClient:
            calls = 0
            aborted = False
            def write(self, data):
                self.calls += 1
                if self.calls == 1:
                    return len(data)
                if self.calls == 2:
                    return 128
                raise BrokenPipeError()
            def abort(self):
                self.aborted = True
            def flush(self):
                pass

        connection = DroppedClient()
        delivery = send(handler, request('GET', '/Phone/file.bin'), connection, close=True)
        self.assertEqual(delivery.failure_category, 'client_disconnect')
        self.assertFalse(delivery.complete)
        self.assertTrue(connection.aborted)
        device.session_state.record_delivery(delivery)
        self.assertEqual(device.snapshot_status()['sentToFinder'], 128)
        self.assertEqual(request('DELETE', '/Phone/file.bin').status, 204)
