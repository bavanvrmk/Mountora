"""Fault injection at the HTTP boundary. No mount, phone or user data."""
import hashlib
from io import BytesIO
from types import SimpleNamespace
import unittest

from beta_session_state import BetaSessionState
from webdav import CHUNK, MAX_RESPONSE, Failure, Identity, Node, Response, send


class Wire(BytesIO):
    reset = False

    def abort(self):
        pass

    def abort_incomplete(self):
        self.reset = True


class DownloadIntegrity(unittest.TestCase):
    def transfer(self, length, fault=None, offset=0, *, change_after_flush=False):
        node = Node(Identity('fixture', 'test', 1, 7), 'fixture', False, length + offset)
        valid = True

        class TransferWire(Wire):
            def flush(self):
                nonlocal valid
                super().flush()
                if change_after_flush:
                    valid = False

        wire = TransferWire()
        block = bytes(range(256)) * (CHUNK // 256)
        expected = hashlib.sha256()

        def stream(item, start, count, cancel, request_id):
            nonlocal valid
            self.assertEqual((start, count), (offset, length))
            for position in range(0, count, CHUNK):
                data = block[:count - position]
                expected.update(data)
                if fault == 'short' and position + len(data) == count:
                    return
                yield memoryview(data)
            if fault == 'late':
                raise Failure(502, 'final readback failed')
            if fault == 'extra':
                yield b'x'
            if fault == 'changed':
                valid = False

        handler = SimpleNamespace(metadata=SimpleNamespace(current=lambda _: valid),
                                  content=SimpleNamespace(supports_streaming=True, stream_with_request_id=stream))
        response = Response(206 if offset else 200, node=node, offset=offset, count=length)
        result = send(handler, response, wire, close=True)
        head, body = wire.getvalue().split(b'\r\n\r\n', 1)
        self.assertEqual(head.count(b'HTTP/1.1'), 1)
        self.assertEqual(len(body), result.sent)
        if fault is None:
            self.assertEqual(result.status, response.status)
            self.assertTrue(result.complete)
            self.assertEqual(len(body), length)
            self.assertEqual(hashlib.sha256(body).digest(), expected.digest())
        else:
            self.assertFalse(result.complete)
            if length <= MAX_RESPONSE:
                self.assertEqual(result.status, 409 if fault == 'changed' else 502)
                self.assertEqual(body, b'')
            else:
                self.assertTrue(wire.reset)
                self.assertLess(len(body), length)
                self.assertGreater(len(body), 0)
        return result

    def test_exact_length_and_sha256(self):
        for length in (0, 1, CHUNK, CHUNK + 1, MAX_RESPONSE, MAX_RESPONSE + 1):
            with self.subTest(length=length):
                self.transfer(length, offset=13 if length % 2 else 0)

    def test_delivered_stream_survives_identity_change_after_flush(self):
        for length in (0, CHUNK, MAX_RESPONSE + CHUNK):
            with self.subTest(length=length):
                self.transfer(length, change_after_flush=True)

    def test_no_success_headers_for_failed_bounded_reads(self):
        for fault in ('short', 'late', 'extra', 'changed'):
            for offset in (0, 4096):
                with self.subTest(fault=fault, offset=offset):
                    self.transfer(CHUNK + 7, fault, offset)
        self.transfer(0, 'extra')
        self.transfer(MAX_RESPONSE, 'late')

    def test_large_response_never_delivers_final_fragment_on_failure(self):
        for fault in ('short', 'late', 'extra', 'changed'):
            with self.subTest(fault=fault):
                self.transfer(MAX_RESPONSE + CHUNK, fault, offset=4096)

    def test_interruption_survives_later_success_without_flagging_preview_cancel(self):
        state = BetaSessionState()
        for reason, category in [('cancelled', 'http_failure'), ('BrokenPipeError', 'client_disconnect')]:
            state.record_delivery(SimpleNamespace(status=200, sent=12, complete=False,
                                                  failure=reason, failure_category=category))
        self.assertNotIn('downloadInterrupted', state.snapshot())
        state.record_delivery(self.transfer(CHUNK, 'late'))
        state.record_delivery(self.transfer(42))
        self.assertTrue(state.snapshot()['downloadInterrupted'])
        self.assertEqual(state.snapshot()['sentToFinder'], 66)
        self.assertNotIn('downloadInterrupted', BetaSessionState().snapshot())
