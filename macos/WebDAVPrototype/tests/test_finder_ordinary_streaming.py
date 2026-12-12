import hashlib
import http.client
import io
import os
import socket
from threading import Event, RLock, Thread
import time
import unittest

from finder_ordinary_streaming import FinderOrdinaryStreamingServer, OrdinaryFinderFiles, finder_chunks
from native_mock_dav import NativeMockDevice, UploadSource
from webdav import CHUNK, Cancel, Failure, Identity, Node

WORKER = os.environ.get('MACDROIDBRIDGE_MOCK_USB_WORKER')
AUTH = 'Basic ZmluZGVyOnN5bnRoZXRpYw=='


class FramingTests(unittest.TestCase):
    def test_final_fragment_waits_for_terminal_chunk(self):
        with self.assertRaises(Failure):
            list(finder_chunks(io.BytesIO(b'3\r\nabc\r\n'), 3))
        with self.assertRaises(Failure):
            list(finder_chunks(io.BytesIO(b'4\r\nabcd\r\n0\r\n\r\n'), 3))
        self.assertEqual(list(finder_chunks(io.BytesIO(b'3\r\nabc\r\n0\r\n\r\n'), 3)), [b'abc'])

    def test_terminal_chunk_required_even_for_tiny_final_usb_pull(self):
        # At 4 GiB - 1, 4 GiB and 4 GiB + 1 the 12-byte header leaves
        # 11, 12 or 13 bytes in a final worker pull. Exercise that boundary
        # using a short literal prefix and the normal 64 KiB worker frame.
        for tail in (11, 12, 13):
            with self.subTest(tail=tail):
                n = CHUNK - 12
                body = b'x' * n + b'y' * tail
                wire = f'{n:x}\r\n'.encode() + body[:n] + b'\r\n'
                wire += f'{tail:x}\r\n'.encode() + body[n:] + b'\r\n'
                for ending in (b'', b'0\r\n\r\n'):
                    source = UploadSource(finder_chunks(io.BytesIO(wire + ending), len(body)), None, coalesce=True)
                    self.assertEqual(source.pull(n), body[:n])
                    self.assertEqual(source.pull(tail), body[n:] if ending else b'')
                    self.assertEqual(source.error is None, bool(ending))

    def test_finder_early_terminal_chunk_cannot_complete_a_sparse_upload(self):
        # Finder can terminate a sparse copy cleanly on the wire despite
        # sending less than the declared length. Do not pad missing holes.
        n = CHUNK - 12
        wire = f'{n:x}\r\n'.encode() + b'x' * n + b'\r\n0\r\n\r\n'
        for declared in (640 << 20, 10 << 30):
            source = UploadSource(finder_chunks(io.BytesIO(wire), declared), None, coalesce=True)
            self.assertEqual(len(source.pull(n)), n)
            self.assertEqual(source.pull(CHUNK), b'')
            self.assertEqual(source.error.status, 400)
            self.assertIn('length or trailer mismatch', source.error.reason)

    def test_sustained_webdavfs_smaller_chunks(self):
        chunk = b'x' * 8192
        count = 2049
        body = (b'2000\r\n' + chunk + b'\r\n') * count + b'0\r\n\r\n'
        self.assertEqual(sum(map(len, finder_chunks(io.BytesIO(body), len(chunk) * count))), len(chunk) * count)

    def test_chunk_count_and_fragment_bounds(self):
        data = b'a' * (CHUNK * 2 + 1)
        raw = f'{len(data):x}\r\n'.encode() + data + b'\r\n0\r\n\r\n'
        self.assertEqual([len(x) for x in finder_chunks(io.BytesIO(raw), len(data))], [CHUNK, CHUNK, 1])
        with self.assertRaises(Failure):
            list(finder_chunks(io.BytesIO(b'1\r\na\r\n' * 1025 + b'0\r\n\r\n'), 1025))


class ReadWindowTests(unittest.TestCase):
    def test_binary_batches_grow_only_within_a_range_and_yield_for_browsing(self):
        from unittest.mock import patch

        class Device:
            read_window_size = CHUNK
            read_batch_windows = 4

            def current(self, node):
                return True

            def directory_waiting(self):
                return len(calls) == 4

            def read(self, node, offset, count, cancel):
                calls.append((offset, count))
                return b'x' * min(count, node.size - offset)

        calls = []
        files = OrdinaryFinderFiles(Device(), RLock())
        node = Node(Identity('one', 'mock', 77, 2), 'large', False, 2**34, 'data')
        offset = (1 << 32) - 10
        size = 12 * CHUNK + 11
        # A slow third operation halves the batch. A queued folder fetch
        # resets it. The final fragment stops exactly at the Range boundary.
        with patch('finder_ordinary_streaming.monotonic',
                   side_effect=[0, .1, 1, 1.1, 2, 2.4, 3, 3.1, 4, 4.1, 5, 5.1, 6, 6.1]):
            pieces = list(files.stream_with_request_id(node, offset, size, Cancel(), 'first'))
        self.assertTrue(all(len(part) <= CHUNK for part in pieces))
        self.assertEqual(sum(map(len, pieces)), size)
        self.assertEqual([n for _, n in calls], [CHUNK, 2*CHUNK, 4*CHUNK, 2*CHUNK, CHUNK, 2*CHUNK, 11])
        self.assertEqual(calls[-1][0] + 11, offset + size)
        cancel = Cancel()
        stream = files.stream_with_request_id(node, offset, size, cancel, 'second')
        next(stream)
        next(stream)
        cancel.cancel()
        with self.assertRaises(Failure):
            next(stream)
        self.assertEqual(calls[-2:], [(offset, CHUNK), (offset + CHUNK, 2 * CHUNK)])

    def test_link_budget_and_latency_keep_slow_devices_on_small_calls(self):
        from unittest.mock import Mock, patch
        window = 8 * CHUNK
        node = Node(Identity('one', 'mock', 77, 2), 'large', False, 10 * window, 'data')
        for speed, latency, peak in ((12_000_000, .01, 1), (480_000_000, .1, 4),
                                     (5_000_000_000, .2, 1), (None, .01, 4)):
            device = Mock(read_window_size=window, read_batch_windows=4, usb_rate=speed)
            device.directory_waiting.return_value = False
            sizes = []
            def read(node, offset, count, cancel):
                sizes.append(count)
                return bytes(count)
            device.read = device.resume_read = read
            files = OrdinaryFinderFiles(device, RLock())
            with patch('finder_ordinary_streaming.monotonic', side_effect=[0, latency] * 12):
                stream = files.stream_with_request_id(node, 0, 9 * window, Cancel(), 'link')
                self.assertEqual(sum(map(len, stream)), 9 * window)
            self.assertEqual(max(sizes), peak * window)

    def test_ranges_read_again_and_cancel_without_next_window(self):
        calls = []
        class Device:
            read_window_size = 8 * CHUNK

            def current(self, node):
                return True

            def read(self, node, offset, count, cancel):
                calls.append((offset, count))
                return b'x' * min(count, node.size - offset)

        files = OrdinaryFinderFiles(Device(), RLock())
        node = Node(Identity('one', 'mock', 77, 2), 'sample.bin', False, 12 * CHUNK, 'data')
        cancel = Cancel()
        stream = files.stream_with_request_id(node, 0, node.size, cancel, 'first')
        self.assertEqual(len(next(stream)), CHUNK)
        cancel.event.set()
        with self.assertRaises(Failure):
            next(stream)
        self.assertEqual(calls, [(0, 8 * CHUNK)])
        repeated = files.stream_with_request_id(node, CHUNK, CHUNK, Cancel(), 'repeat')
        self.assertEqual(next(repeated), b'x' * CHUNK)
        self.assertEqual(calls[-1], (CHUNK, CHUNK))

    def test_stream_uses_native_handoff_only_after_opening_the_response(self):
        calls = []

        class Device:
            read_window_size = 2 * CHUNK

            def current(self, node):
                return True

            def read(self, node, offset, count, cancel):
                calls.append(('start', offset))
                return b'x' * count

            def resume_read(self, node, offset, count, cancel):
                calls.append(('resume', offset))
                return b'x' * min(count, node.size - offset)

        files = OrdinaryFinderFiles(Device(), RLock())
        node = Node(Identity('one', 'mock', 77, 2), 'sample.mkv', False, 3 * CHUNK, 'data')
        self.assertEqual(sum(map(len, files.stream_with_request_id(node, 0, node.size, Cancel(), 'first'))), node.size)
        self.assertEqual(calls, [('start', 0), ('resume', 2 * CHUNK), ('resume', 3 * CHUNK)])


@unittest.skipUnless(WORKER, 'requires the isolated Swift mock worker')
class StreamingTests(unittest.TestCase):
    def setUp(self):
        self.device=NativeMockDevice(WORKER, mode='deny', chunked_spool_limit=0)
        self.addCleanup(self.device.close)
        self.server=FinderOrdinaryStreamingServer(self.device, authorization=AUTH)
        self.addCleanup(self.server.server_close)
        t=Thread(target=self.server.serve_forever,kwargs={'poll_interval':.01})
        t.start()
        self.addCleanup(t.join)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path, body=None, headers=None, chunked=False):
        with_client=http.client.HTTPConnection(*self.server.server_address,timeout=5)
        try:
            with_client.request(method,path,body,{'Authorization':AUTH,**(headers or {})},encode_chunked=chunked)
            response=with_client.getresponse()
            return response.status,response.read()
        finally:
            with_client.close()

    def test_unlock_waits_for_an_inflight_sidecar_lease_without_losing_token_checks(self):
        path = '/Phone/ordinary.bin'
        self.assertEqual(self.request('PUT', path, b'fixture')[0], 201)
        auth = {'Authorization': AUTH}
        with_client = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        try:
            body = (b'<D:lockinfo xmlns:D="DAV:"><D:lockscope><D:exclusive/></D:lockscope>'
                    b'<D:locktype><D:write/></D:locktype></D:lockinfo>')
            with_client.request('LOCK', path, body, {**auth, 'Depth': '0'})
            response = with_client.getresponse()
            self.assertEqual(response.status, 200)
            token = response.getheader('Lock-Token')
            response.read()
        finally:
            with_client.close()
        lease = self.server.dav_handler._lease_gate
        entered, done = Event(), Event()
        statuses = []

        def unlock():
            entered.set()
            statuses.append(self.request('UNLOCK', path, headers={'Lock-Token': token})[0])
            done.set()

        self.assertEqual(self.request('UNLOCK', path, headers={'Lock-Token': '<opaquelocktoken:wrong>'})[0], 409)
        with lease:
            worker = Thread(target=unlock)
            worker.start()
            self.assertTrue(entered.wait(1))
            self.assertFalse(done.wait(.1), 'valid unlock was rejected during temporary lease contention')
        worker.join(2)
        self.assertEqual(statuses, [204])
        self.assertEqual(self.request('DELETE', path)[0], 204)

    def test_copy_lock_waits_for_concurrent_finder_metadata(self):
        self._run_concurrent_metadata('LOCK', 200)

    def test_content_put_waits_for_concurrent_finder_metadata(self):
        self._run_concurrent_metadata('PUT', 201)

    def _run_concurrent_metadata(self, method, expected):
        handler = self.server.dav_handler
        write_metadata = handler.metadata.upload
        entered = Event()
        release = Event()
        metadata_status = []
        copy_status = []
        lock_body = (b'<D:lockinfo xmlns:D="DAV:"><D:lockscope><D:exclusive/></D:lockscope>'
                     b'<D:locktype><D:write/></D:locktype></D:lockinfo>')

        def pause_metadata(parent, name, chunks, **kwargs):
            if name == '.DS_Store':
                entered.set()
                if not release.wait(2):
                    raise AssertionError('metadata release was not signalled')
            return write_metadata(parent, name, chunks, **kwargs)

        handler.metadata.upload = pause_metadata
        sidecar = Thread(target=lambda: metadata_status.append(
            self.request('PUT', '/Phone/.DS_Store', b'local metadata')[0]))
        sidecar.start()
        try:
            self.assertTrue(entered.wait(2))
            copy = Thread(target=lambda: copy_status.append(
                self.request(method, '/Phone/copy.mkv', lock_body if method == 'LOCK' else b'content',
                             {'Depth': '0'} if method == 'LOCK' else {})[0]))
            copy.start()
            copy.join(.1)
        finally:
            release.set()
            sidecar.join(2)
        copy.join(2)
        self.assertEqual(metadata_status, [201])
        self.assertEqual(copy_status, [expected])

    def test_streamed_body_matches_hash_without_spool_and_refuses_overwrite(self):
        payload=b'q'*32768
        count=80
        length=len(payload)*count
        headers={'X-Expected-Entity-Length':str(length)}
        target='/Phone/stream.bin'
        self.assertEqual(self.request('PUT',target,(payload for _ in range(count)),headers,True)[0],201)
        status, retrieved=self.request('GET',target)
        self.assertEqual(status,200)
        sha=hashlib.sha256()
        for _ in range(count):
            sha.update(payload)
        self.assertEqual(hashlib.sha256(retrieved).digest(),sha.digest())
        self.assertEqual(self.device.peak_spool,0)
        # Reject replacement from the headers, without requiring any of the new payload.
        self.assertEqual(self.request('PUT', target, headers={
            'Transfer-Encoding': 'chunked', 'X-Expected-Entity-Length': '1'})[0], 501)
        self.assertEqual(hashlib.sha256(self.request('GET', target)[1]).digest(), sha.digest())

    def test_mixed_contents_stream_without_staging(self):
        blocks=[bytes([i])*8192 for i in range(90)]
        expected=hashlib.sha256()
        for block in blocks:
            expected.update(block)
        result=self.request('PUT','/Phone/mixed.bin',iter(blocks),
                            {'X-Expected-Entity-Length':str(90*8192)},True)
        self.assertEqual(result[0],201)
        self.assertEqual(hashlib.sha256(self.request('GET','/Phone/mixed.bin')[1]).digest(),expected.digest())
        self.assertEqual(self.device.peak_spool,0)

    def test_rejects_unbounded_and_ambiguous_bodies(self):
        target='/Phone/stream.bin'
        # These failures are decided from headers. A client sending a body
        # races the server closing the rejected connection.
        chunked = {'Transfer-Encoding': 'chunked'}
        self.assertEqual(self.request('PUT', target, headers=chunked)[0], 411)
        self.assertEqual(self.request('PUT', target, headers={
            **chunked, 'X-Expected-Entity-Length': str(1 << 32)})[0], 413)
        self.assertEqual(self.request('PUT', target, headers={
            **chunked, 'X-Expected-Entity-Length': '1', 'Content-Length': '1'})[0], 400)

    def test_sidecar_can_finish_while_file_streams(self):
        with socket.create_connection(self.server.server_address,timeout=4) as active:
            host=self.server.dav_handler.authority
            header=(f'PUT /Phone/stream.bin HTTP/1.1\r\nHost: {host}\r\nAuthorization: {AUTH}\r\n'
                    'Transfer-Encoding: chunked\r\nX-Expected-Entity-Length: 65537\r\n\r\n')
            active.sendall(header.encode()+b'10000\r\n'+b'x'*65536+b'\r\n')
            deadline=time.monotonic()+2
            while not self.device._lock.locked() and time.monotonic()<deadline:
                time.sleep(.005)
            self.assertTrue(self.device._lock.locked())
            self.assertEqual(self.request('PUT','/Phone/._stream.bin',b'attributes')[0],201)
            self.assertEqual(self.request('MKCOL','/Phone/unrelated')[0],409)
            active.sendall(b'1\r\ny\r\n0\r\n\r\n')
            self.assertIn(b'201 Created',active.recv(1024))
        self.assertEqual(self.request('GET','/Phone/stream.bin')[1],b'x'*65536+b'y')

    def test_bad_trailer_leaves_no_committed_object(self):
        target='/Phone/bad.bin'
        headers={'Transfer-Encoding':'chunked','X-Expected-Entity-Length':'3'}
        self.assertEqual(self.request('PUT',target,b'3\r\nabc\r\n0\r\nnot-empty\r\n',headers)[0],400)
        self.assertEqual(self.request('GET',target)[0],404)

@unittest.skipUnless(WORKER, 'requires the isolated Swift mock worker')
class MixedDeviceStorageTests(unittest.TestCase):
    request = StreamingTests.request
    def setUp(self):
        self.device=NativeMockDevice(WORKER,mode='disk-fixture',chunked_spool_limit=0)
        self.addCleanup(self.device.close)
        self.server=FinderOrdinaryStreamingServer(self.device,authorization=AUTH)
        self.addCleanup(self.server.server_close)
        thread=Thread(target=self.server.serve_forever,kwargs={'poll_interval':.01})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)

    def test_nested_mixed_integrity_and_bounded_buffers(self):
        for path in ('/Phone/Inbox','/Phone/Inbox/Nested','/Phone/Archive'):
            self.assertEqual(self.request('MKCOL',path)[0],201)
        blocks=288
        length=CHUNK*blocks
        digest=hashlib.sha256()
        def mixed():
            for i in range(blocks):
                row=hashlib.shake_256(str(i).encode()).digest(CHUNK)
                digest.update(row)
                yield row
        source='/Phone/Inbox/Nested/miX space.bin'
        target='/Phone/Archive/miX space.bin'
        self.assertEqual(self.request('PUT','/Phone/Inbox/Nested/small.bin',b'keep me')[0],201)
        self.assertEqual(self.request('PUT',source.replace(' ','%20'),mixed(),{'X-Expected-Entity-Length':str(length)},True)[0],201)
        output=target.replace(' ','%20')
        self.assertEqual(self.request('MOVE',source.replace(' ','%20'),headers={'Destination':output,'Overwrite':'F'})[0],201)
        self.assertNotIn(b'miX%20space.bin',self.request('PROPFIND','/Phone/Inbox/Nested',headers={'Depth':'1'})[1])
        connection=http.client.HTTPConnection(*self.server.server_address,timeout=10)
        pulled=hashlib.sha256()
        try:
            connection.request('GET',output,headers={'Authorization':AUTH})
            response=connection.getresponse()
            self.assertEqual(response.status,200)
            while chunk:=response.read(CHUNK):
                pulled.update(chunk)
        finally:
            connection.close()
        self.assertEqual(pulled.digest(),digest.digest())
        self.assertEqual(self.device.peak_spool,0)
        stats=self.device.stats()
        self.assertLessEqual(stats['maxPacket'],CHUNK)
        self.assertLessEqual(stats['maxFixtureBytes'],CHUNK)
        self.assertLess(stats['peakRSS'],96*1024*1024)
        self.assertEqual(self.request('GET','/Phone/Inbox/Nested/small.bin')[1],b'keep me')

    def test_cancelled_chunked_upload_never_commits_or_changes_existing(self):
        self.assertEqual(self.request('PUT','/Phone/control.bin',b'preserved')[0],201)
        with socket.create_connection(self.server.server_address,timeout=4) as active:
            header=(f'PUT /Phone/cancelled.bin HTTP/1.1\r\nHost: {self.server.dav_handler.authority}\r\nAuthorization: {AUTH}\r\n'
                    'Transfer-Encoding: chunked\r\nX-Expected-Entity-Length: 1048576\r\n\r\n')
            active.sendall(header.encode()+b'10000\r\n'+b'x'*CHUNK+b'\r\n')
            active.shutdown(socket.SHUT_WR)
            self.assertIn(b'400 Bad Request',active.recv(1024))
        self.assertEqual(self.request('GET','/Phone/cancelled.bin')[0],404)
        self.assertEqual(self.request('GET','/Phone/control.bin')[1],b'preserved')
        self.assertEqual(self.device.stats()['pending'],0)
