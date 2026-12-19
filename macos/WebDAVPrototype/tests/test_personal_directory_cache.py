from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from threading import Event
import unittest
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET

from beta_session_state import StopReason
from finder_personal_service import PersonalUSBDevice, PersonalUSBHandler, device_display_name
from native_mock_dav import GuardedUSBDevice
from webdav import Cancel, Failure, Request, send


ROOT = 0xFFFFFFFF
AUTH = 'Basic fixture'
STATFS_PROPS = (b'<?xml version="1.0" encoding="utf-8"?>'
                b'<D:propfind xmlns:D="DAV:"><D:prop>'
                b'<D:quota-available-bytes/><D:quota-used-bytes/><D:quota/><D:quotaused/>'
                b'</D:prop></D:propfind>')


def row(handle, parent=ROOT, name=None, directory=False):
    return dict(handle=handle, parent=parent, name=name or f'item-{handle}',
                format=0x3001 if directory else 0x3000, size=None if directory else (1 << 32) + handle,
                readable=not directory, modified='20261211T133000+0530')


class PersonalDirectoryCacheTests(unittest.TestCase):
    def test_display_names_preserve_unknown_custom_and_ambiguous_models(self):
        self.assertEqual(device_display_name('SM-S721B/DS'), 'Galaxy S24 FE')
        self.assertEqual(device_display_name('CPH2603'), 'OPPO CPH2603')
        self.assertEqual(device_display_name('My Tablet'), 'My Tablet')
        self.assertEqual(device_display_name('SM-S721B2'), 'SM-S721B2')

    def setUp(self):
        self.now = 100
        self.process = Mock()
        self.process.poll.return_value = None
        self.catalog = {ROOT: [row(50, directory=True), row(60, directory=True)],
                        50: [row(101, 50)], 60: [row(102, 60)]}
        self.dispatched = []
        self.block = None
        self.fail = False
        self.omit_objects = False
        self.upload_format = 0x3000
        self.native = patch.object(GuardedUSBDevice, '_rpc', autospec=True, side_effect=self.rpc)
        self.native.start()
        self.addCleanup(self.native.stop)
        clock = patch('finder_personal_service.monotonic', side_effect=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        self.device = PersonalUSBDevice(self.process, token='a' * 48, output=BytesIO())
        self.addCleanup(self.device.stop_admission, StopReason.CLOSED)
        self.handler = PersonalUSBHandler(self.device, authorization=AUTH, authority='127.0.0.1:18765')
        self.phone, = self.device.children(self.device.root()).entries

    def rpc(self, device, method, **request):
        reply = dict(generation='fixture', revision=1, quarantined=False, status=200)
        if method == 'hello':
            reply.update(rootHandle=ROOT, storage=1, personalStorage=True, deviceName='Android', writable=True, mock=False, sessionToken='a' * 48)
        elif method == 'list':
            parent = request['parent']
            self.dispatched.append(parent)
            if self.block:
                entered, resume = self.block
                entered.set()
                if not resume.wait(2):
                    raise AssertionError('test failed to release native call')
            if self.fail:
                raise Failure(503, 'fixture unavailable')
            reply['directory'] = parent
            if not self.omit_objects:
                reply['objects'] = self.catalog[parent]
        elif method == 'put':
            if self.block:
                entered, resume = self.block
                entered.set()
                if not resume.wait(3):
                    raise AssertionError('upload test stalled')
            item = dict(row(103, request['parent'], request['name']), size=request['size'],
                        format=self.upload_format)
            self.catalog[request['parent']].append(item)
            reply['uploaded'] = item
        elif method == 'read':
            reply['data'] = b64encode(b'x' * request['count']).decode('ascii')
        device._apply(reply)
        return reply

    def propfind(self, target='/Phone/', *, depth='1', body=b''):
        return self.handler.handle(Request('PROPFIND', target, {'authorization': AUTH, 'depth': depth}, body))

    def test_small_depth_one_render_is_reused_until_directory_changes(self):
        first = self.propfind()
        self.assertEqual(first.status, 207)
        cached = self.device._dav_response
        self.assertIsNotNone(cached)
        self.assertEqual(self.propfind().body, first.body)
        self.assertIs(self.device._dav_response, cached)
        self.catalog[ROOT].append(row(70, name='new-dir', directory=True))
        self.now += 30
        changed = self.propfind()
        self.assertEqual(changed.status, 207)
        self.assertIn(b'new-dir', changed.body)
        self.assertIsNot(self.device._dav_response, cached)

    def test_wrong_parent_reply_is_rejected_before_publication(self):
        self.device._expected_list_parent = ROOT
        with self.assertRaisesRegex(ValueError, 'another directory'):
            self.device._apply(dict(generation='fixture', revision=1, quarantined=False,
                                    status=200, directory=50, objects=[]))
        self.assertNotIn(50, self.device._pages)

    def test_verified_upload_can_grow_a_cached_page_past_legacy_listing_limit(self):
        self.device.directory_limit = len(self.catalog[ROOT])
        self.device.children(self.phone)
        self.device._rpc('put', parent=ROOT, name='uploaded.bin', size=512)
        entries = self.device.children(self.phone).entries
        self.assertEqual(len(entries), 3)
        self.assertEqual([node.size for node in entries if node.name == 'uploaded.bin'], [512])

    def test_verified_upload_preserves_android_media_format(self):
        self.upload_format = 0xB980
        self.device.children(self.phone)
        self.device._rpc('put', parent=ROOT, name='upload.mkv', size=1032220842)
        item = self.device.destination(self.phone, 'upload.mkv')
        self.assertEqual((item.size, item.format, item.directory), (1032220842, 0xB980, False))
        self.assertFalse(self.device.reconnect_required)

    def test_upload_completion_cannot_publish_an_association(self):
        self.upload_format = 0x3001
        self.device.children(self.phone)
        with self.assertRaises(Failure) as failure:
            self.device._rpc('put', parent=ROOT, name='upload.mkv', size=1024)
        self.assertEqual(failure.exception.status, 503)
        self.assertTrue(self.device.reconnect_required)

    def test_simultaneous_range_joins_only_the_active_verified_usb_read(self):
        parent = self.device.children(self.phone).entries[0]
        item = self.device.children(parent).entries[0]
        self.device._binary_read = True
        entered, release, joined = Event(), Event(), Event()

        def fetch(node, offset, count, cancel):
            entered.set()
            self.assertTrue(release.wait(3))
            return bytes(range(offset, offset + count))

        wait = self.device._wait_for_producer

        def observe(future, cancel):
            joined.set()
            return wait(future, cancel)

        leader_cancel = Cancel()
        with patch.object(GuardedUSBDevice, 'read', side_effect=fetch) as native, \
                patch.object(self.device, '_wait_for_producer', side_effect=observe), ThreadPoolExecutor(3) as pool:
            whole = pool.submit(self.device.read, item, 10, 8, leader_cancel)
            try:
                self.assertTrue(entered.wait(1))
                part = pool.submit(self.device.resume_read, item, 12, 4, Cancel())
                self.assertTrue(joined.wait(1))
                self.assertIsNone(self.device._join_read(item, 16, 5, Cancel()))
                self.assertIsNone(self.device._join_read(parent, 10, 2, Cancel()))
                cancelled = Cancel()
                cancelled.cancel()
                with self.assertRaises(Failure):
                    self.device.resume_read(item, 11, 2, cancelled)
                leader_cancel.cancel()
            finally:
                release.set()
            with self.assertRaises(Failure):
                whole.result(timeout=2)
            self.assertEqual(part.result(timeout=2), bytes(range(12, 16)))
            self.assertEqual(native.call_count, 1)
            self.assertEqual(self.device.read(item, 12, 4), bytes(range(12, 16)))
            self.assertEqual(native.call_count, 2)
            self.assertIsNone(self.device._active_read)

    def test_short_shared_read_fails_for_both_consumers(self):
        parent = self.device.children(self.phone).entries[0]
        item = self.device.children(parent).entries[0]
        self.device._binary_read = True
        entered, joined = Event(), Event()
        wait = self.device._wait_for_producer

        def fetch(*args):
            entered.set()
            self.assertTrue(joined.wait(2))
            return b'x'

        def observe(future, cancel):
            joined.set()
            return wait(future, cancel)

        with patch.object(GuardedUSBDevice, 'read', side_effect=fetch), \
                patch.object(self.device, '_wait_for_producer', side_effect=observe), ThreadPoolExecutor(1) as pool:
            whole = pool.submit(self.device.read, item, 0, 10)
            self.assertTrue(entered.wait(1))
            with self.assertRaisesRegex(Failure, 'native read window length'):
                self.device.resume_read(item, 0, 1, Cancel())
            with self.assertRaisesRegex(Failure, 'native read window length'):
                whole.result(timeout=2)
            self.assertIsNone(self.device._active_read)

    def test_sparse_chunk_termination_never_allocates_android_object(self):
        headers = {'authorization': AUTH, 'host': self.handler.authority,
                   'transfer-encoding': 'chunked', 'x-expected-entity-length': '5'}
        request = Request('PUT', '/Phone/item-50/test.mkv', headers)
        with patch.object(self.device, 'upload') as upload:
            for wire in (b'3\r\nabc\r\n0\r\n\r\n', b'5\r\nabcde\r\n'):
                self.assertEqual(self.handler.dispatch_request(BytesIO(wire), request, Cancel()).status, 400)
                upload.assert_not_called()
            with patch('finder_personal_service.shutil.disk_usage', return_value=Mock(free=0)):
                self.assertEqual(self.handler.dispatch_request(BytesIO(), request, Cancel()).status, 507)
                upload.assert_not_called()
            copied = []
            upload.side_effect = lambda parent, name, chunks, **kw: copied.extend(chunks)
            wire = b'5\r\nabcde\r\n0\r\n\r\n'
            self.assertEqual(self.handler.dispatch_request(BytesIO(wire), request, Cancel()).status, 201)
            self.assertEqual(copied, [b'abcde'])

    def test_read_continues_after_a_directory_transaction(self):
        parent = self.device.children(self.phone).entries[0]
        item = self.device.children(parent).entries[0]
        entered, resume = Event(), Event()
        self.block = entered, resume
        self.now += 120
        with ThreadPoolExecutor(2) as pool:
            listing = pool.submit(self.device.children, parent)
            try:
                self.assertTrue(entered.wait(1))
                read = pool.submit(self.device.resume_read, item, 0, 4, Cancel())
                with self.assertRaises(TimeoutError):
                    read.result(timeout=.05)
            finally:
                resume.set()
            listing.result(timeout=2)
            self.assertEqual(read.result(timeout=2), b'xxxx')

    def test_metadata_during_upload_is_local_even_after_cache_expiry(self):
        parent = self.device.children(self.phone).entries[0]
        self.device.children(parent)
        entered, resume = self.block = Event(), Event()
        with ThreadPoolExecutor(1) as pool:
            upload = pool.submit(self.device.upload, parent, 'movie.mkv', [b'bytes'], size=5)
            try:
                self.assertTrue(entered.wait(1))
                self.now += 30
                headers = {'authorization': AUTH, 'host': self.handler.authority}
                path = '/Phone/item-50/._movie.mkv'
                self.assertEqual(self.handler.handle(Request('PUT', path, headers, b'abc')).status, 201)
                self.assertEqual(self.handler.handle(Request('GET', path, headers)).node.size, 3)
                self.assertEqual(self.propfind(path, depth='0').status, 207)
                self.assertEqual(self.handler.handle(Request('DELETE', path, headers)).status, 204)
                self.assertIsNone(self.device._cached_page(50))
                self.assertEqual(self.dispatched, [ROOT, 50])
            finally:
                resume.set()
            upload.result(timeout=2)
        self.assertIsNone(self.device._cached_page(50))
        self.device.children(parent)
        self.assertEqual(self.dispatched[-1], 50)

    def test_active_upload_lock_refresh_and_placeholder_outlive_the_first_lock_interval(self):
        self.device.fixture_mutations = True
        path = '/Phone/item-50/movie.mkv'
        headers = {'authorization': AUTH, 'host': self.handler.authority}
        body = (b'<D:lockinfo xmlns:D="DAV:"><D:lockscope><D:exclusive/></D:lockscope>'
                b'<D:locktype><D:write/></D:locktype></D:lockinfo>')
        with patch('finder_write_dav.monotonic', side_effect=lambda: self.now):
            self.assertEqual(self.handler.handle(Request('PUT', path, headers, b'')).status, 201)
            lock = self.handler.handle(Request('LOCK', path, headers, body))
            self.assertEqual(lock.status, 200)
            token = lock.headers['Lock-Token']
            condition = {**headers, 'if': f'({token})'}
            entered, resume = self.block = Event(), Event()
            with ThreadPoolExecutor(1) as pool:
                upload = pool.submit(self.handler.dispatch_request, BytesIO(b'bytes'),
                                     Request('PUT', path, {**condition, 'content-length': '5'}), Cancel())
                try:
                    self.assertTrue(entered.wait(1))
                    self.now += 200
                    self.assertEqual(self.handler.handle(Request('LOCK', path, condition)).status, 200)
                    self.assertEqual(self.handler.handle(Request('LOCK', path, headers)).status, 412)
                    self.assertEqual(self.handler.handle(Request('LOCK', path, headers, body)).status, 409)
                    self.assertEqual(self.handler.handle(Request('DELETE', path, condition)).status, 409)
                    self.now += 150
                    self.assertEqual(self.propfind(path, depth='0').status, 207)
                    self.assertEqual(self.dispatched, [ROOT, 50])
                finally:
                    resume.set()
                self.assertEqual(upload.result(timeout=2).status, 204)
            unlock = Request('UNLOCK', path, {**headers, 'lock-token': token})
            self.assertEqual(self.handler.handle(unlock).status, 204)

    def test_expired_upload_ancestors_allow_stats_without_stalling_finder_finalization(self):
        self.check_upload_stats()

    def test_expired_spooled_upload_ancestor_stat_is_scoped_to_the_transaction(self):
        self.device._stream_listings = True
        self.catalog[ROOT].extend(row(i) for i in range(200, 330))

        def stream(device, method, **request):
            if method != 'list':
                return self.rpc(device, method, **request)
            parent = request['parent']
            self.dispatched.append(parent)
            source = self.catalog[parent]
            for i in range(0, len(source), 128):
                request['listing_batch'](dict(sequence=i // 128, directory=parent, generation='fixture',
                                              rows=source[i:i + 128]))
            return dict(directory=parent, streamCount=len(source))

        self.native.stop()
        with patch.object(GuardedUSBDevice, '_rpc', autospec=True, side_effect=stream):
            self.check_upload_stats()

    def check_upload_stats(self):
        path = '/Phone/item-50/movie.mkv'
        headers = {'authorization': AUTH, 'host': self.handler.authority}
        self.assertEqual(self.handler.handle(Request('PUT', path, headers, b'')).status, 201)
        entered, resume = self.block = Event(), Event()
        with ThreadPoolExecutor(2) as pool:
            upload = pool.submit(self.handler.dispatch_request, BytesIO(b'bytes'),
                                 Request('PUT', path, dict(headers, **{'content-length': '5'})), Cancel())
            try:
                self.assertTrue(entered.wait(1))
                self.now += 30
                for target in ('/Phone/', '/Phone/item-50/', path):
                    response = pool.submit(self.propfind, target, depth='0').result(timeout=.5)
                    self.assertEqual(response.status, 207)
                    response.validate()
                    body = response.body
                    if response.body_file:
                        with response.body_file as file:
                            file.seek(0)
                            body = file.read()
                    self.assertEqual(len(ET.fromstring(body)), 1)
                    self.assertNotIn(b'item-101', body)
                for target, depth in (('/Phone/', '1'), ('/Phone/item-50/', '1'),
                                      ('/Phone/item-60/', '0'), ('/Phone/item-50/item-101', '0')):
                    busy = pool.submit(self.propfind, target, depth=depth).result(timeout=.5)
                    self.assertEqual(busy.status, 503)
                    self.assertEqual(busy.headers['Retry-After'], '1')
                self.assertIsNone(self.device._cached_page(50))
                self.assertEqual(self.dispatched, [ROOT, 50])
            finally:
                resume.set()
            self.assertEqual(upload.result(timeout=2).status, 204)
        with self.assertRaisesRegex(Failure, 'upload changed'):
            response.validate()
        self.assertEqual(self.propfind(path, depth='0').status, 207)
        self.assertEqual(self.dispatched, [ROOT, 50, ROOT, 50])

    def test_personal_worker_refuses_existing_object_mutations_even_if_writable(self):
        # The release worker never advertises the test-only capability.
        self.assertFalse(self.device.fixture_mutations)
        headers = {'authorization': AUTH, 'host': self.handler.authority}
        path = '/Phone/item-50/item-101'
        with patch.object(GuardedUSBDevice, '_rpc') as rpc:
            options = self.handler.handle(Request('OPTIONS', '/', headers))
            self.assertEqual(options.status, 200)
            for method in ('MOVE', 'DELETE'):
                self.assertNotIn(method, options.headers['Allow'])
                with self.assertRaises(Failure) as failure:
                    self.device._rpc(method.lower(), parent=50, handle=101, destination=60)
                self.assertEqual(failure.exception.status, 403)
            for target in (None, '/Phone/item-50/renamed', '/Phone/item-60/item-102'):
                for overwrite in ('T', 'F'):
                    fields = dict(headers, overwrite=overwrite)
                    if target:
                        fields['destination'] = target
                    request = Request('MOVE' if target else 'DELETE', path, fields)
                    self.assertEqual(self.handler.handle(request).status, 403)
            rpc.assert_not_called()

    def test_read_and_mutation_include_cached_identity(self):
        self.device.fixture_mutations = True
        parent = self.device.children(self.phone).entries[0]
        item = self.device.children(parent).entries[0]
        with patch.object(GuardedUSBDevice, '_rpc', return_value={'data': b'eA=='}) as rpc:
            self.device.read(item, 0, 1)
            proof = dict(name=item.name, storage=1, parent=50, format=0x3000, size=item.size)
            self.assertEqual(rpc.call_args.kwargs['identity'], proof)
            self.device.delete(parent, item)
            self.assertEqual(rpc.call_args.kwargs['identity'], proof)
            self.assertEqual(rpc.call_args.kwargs['parentIdentity']['name'], parent.name)

    def test_overlapping_gets_share_read_access_but_block_native_mutations(self):
        self.device.fixture_mutations = True
        parent = self.device.children(self.phone).entries[0]
        item = self.device.children(parent).entries[0]
        headers = {'authorization': AUTH, 'host': self.handler.authority}
        with self.handler.object_lease(item, Cancel()):
            with ThreadPoolExecutor(1) as pool:
                def read():
                    with self.handler.object_lease(item, Cancel()):
                        return self.device.read(item, 12, 2)
                self.assertEqual(pool.submit(read).result(timeout=1), b'xx')
                local = Request('PUT', '/Phone/.DS_Store', headers, b'a')
                self.assertEqual(pool.submit(self.handler.handle, local).result(timeout=1).status, 201)
            self.assertEqual(self.handler.handle(Request('DELETE', '/Phone/item-50/item-101', headers)).status, 409)
        self.assertFalse(self.handler._native_mutation.locked())

    def test_zero_length_open_is_pending_but_explicit_creation_reaches_native(self):
        headers = {'authorization': AUTH, 'host': self.handler.authority, 'content-length': '0'}
        def create(name, headers):
            request = Request('PUT', '/Phone/' + name, headers)
            return self.handler.dispatch_request(BytesIO(), request, None)
        self.assertEqual(create('.DS_Store', headers).status, 201)
        self.assertFalse(self.handler.session_report()['pendingEmpty'])
        self.assertEqual(create('empty', {**headers, 'if-none-match': '*'}).status, 201)
        self.assertEqual(self.device.destination(self.phone, 'empty').size, 0)
        self.assertEqual(create('empty', {**headers, 'if-none-match': '*'}).status, 412)
        self.assertFalse(self.handler.session_report()['pendingEmpty'])
        self.assertEqual(create('unconfirmed', headers).status, 201)
        self.assertTrue(self.handler.session_report()['pendingEmpty'])
        self.assertIsNone(self.device.destination(self.phone, 'unconfirmed'))
        self.assertEqual(create('x' * 255, headers).status, 400)

    def test_metadata_lane_blocks_file_and_sidecar_put(self):
        self.device.writable = False
        for name in ('empty', '.DS_Store'):
            with self.subTest(name=name):
                request = Request('PUT', '/Phone/' + name,
                                  {'authorization': AUTH, 'host': self.handler.authority}, b'')
                self.assertEqual(self.handler.handle(request).status, 403)
        self.assertFalse(self.handler.metadata.has_local_files())
        self.assertEqual(self.dispatched, [])

    def test_metadata_lane_denies_content_without_advertising_reads(self):
        self.handler.metadata_only = True
        for method in ('GET', 'HEAD'):
            request = Request(method, '/Phone/preview.jpg', {'authorization': AUTH}, b'')
            response = self.handler.handle(request)
            self.assertEqual(response.status, 403)
            self.assertEqual(response.headers['Allow'], 'OPTIONS, PROPFIND')
        options = Request('OPTIONS', '*', {'authorization': AUTH}, b'')
        response = self.handler.handle(options)
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers['Allow'], 'OPTIONS, PROPFIND')
        self.assertEqual(response.headers['DAV'], '1')
        self.assertEqual(self.dispatched, [])

    def test_webdavfs_root_probe_leaves_capacity_to_standard_quota_queries(self):
        self.device.writable = False
        self.device._apply(dict(generation='fixture', revision=1, quarantined=False,
                                volumes=[dict(name='Optional', primary=False, total=800, free=300),
                                         dict(name='Internal', primary=True,
                                              total=128_000_000_000, free=96_000_000_000)]))
        root_probe = self.propfind('/', depth='0', body=STATFS_PROPS)
        self.assertEqual(root_probe.status, 207)
        root = ET.fromstring(root_probe.body)
        self.assertEqual(root.findtext('.//{DAV:}status'), 'HTTP/1.1 404 Not Found')
        self.assertEqual([item.text for item in root.findall('.//{DAV:}prop/*')], [None] * 4)

        standard = STATFS_PROPS.replace(b'<D:quota/><D:quotaused/>', b'')
        for path, body in (('/', standard), ('/Phone/', STATFS_PROPS)):
            with self.subTest(path=path):
                reply = self.propfind(path, depth='0', body=body)
                self.assertEqual(reply.status, 207)
                root = ET.fromstring(reply.body)
                available = root.find(".//{DAV:}quota-available-bytes")
                used = root.find(".//{DAV:}quota-used-bytes")
                self.assertEqual(available.text, '96000000000')
                self.assertEqual(used.text, '32000000000')
                if path == '/':
                    self.assertEqual(self.dispatched, [])

    def test_webdavfs_mount_root_does_not_invent_unknown_or_stale_quota(self):
        self.device.writable = False
        standard = STATFS_PROPS.replace(b'<D:quota/><D:quotaused/>', b'')
        for total, free, age in ((None, None, 0), (128_000_000_000, 96_000_000_000, 46)):
            with self.subTest(age=age):
                self.device._apply(dict(generation='fixture', revision=1, quarantined=False,
                                        volumes=[dict(name='Internal', primary=True, total=total, free=free)]))
                self.now += age
                reply = self.propfind('/', depth='0', body=standard)
                self.assertEqual(reply.status, 207)
                root = ET.fromstring(reply.body)
                status = root.find(".//{DAV:}status")
                self.assertEqual(status.text, 'HTTP/1.1 404 Not Found')
                self.assertIsNone(root.find(".//{DAV:}quota-available-bytes").text)
                self.assertIsNone(root.find(".//{DAV:}quota-used-bytes").text)

    def test_expired_page_is_replaced_and_failure_is_not_certified_empty(self):
        original = self.propfind()
        self.assertEqual(original.status, 207)
        self.catalog[ROOT] = [row(70)]
        self.assertEqual(self.propfind().body, original.body)
        self.now += 4
        self.fail = True
        self.assertEqual(self.propfind().status, 503)
        with self.assertRaises(Failure):
            original.validate()
        self.fail = False
        refreshed = self.propfind()
        self.assertEqual(refreshed.entry_count, 2)
        self.assertIn(b'item-70', refreshed.body)
        self.assertNotIn(b'item-50', refreshed.body)
        self.assertIn(b'4294967366', refreshed.body)
        self.assertIn(b'Fri, 11 Dec 2026 08:00:00 GMT', refreshed.body)

    def test_missing_success_dataset_never_reuses_expired_rows(self):
        self.assertEqual(self.propfind().status, 207)
        self.now += 4
        self.omit_objects = True
        self.assertEqual(self.propfind().status, 503)
        self.assertFalse(self.device._pages)

    def test_concurrent_success_and_failure_each_share_one_native_call(self):
        for should_fail, status in ((False, 207), (True, 503)):
            self.now += 4
            self.fail = should_fail
            entered, resume, waiter = Event(), Event(), Event()
            self.block = entered, resume
            with ThreadPoolExecutor(max_workers=2) as pool:
                leader = pool.submit(self.propfind)
                self.assertTrue(entered.wait(1))
                pending = self.device._pending[ROOT]
                result = pending.result

                def joined(*args, **kwargs):
                    waiter.set()
                    return result(*args, **kwargs)

                with patch.object(pending, 'result', side_effect=joined):
                    follower = pool.submit(self.propfind)
                    self.assertTrue(waiter.wait(1))
                    with self.assertRaises(Failure) as blocked:
                        self.device.read(self.phone, 0, 0)
                    self.assertEqual(blocked.exception.status, 409)
                    resume.set()
                    self.assertEqual((leader.result().status, follower.result().status), (status, status))
        self.assertEqual(self.dispatched, [ROOT, ROOT])

    def test_cached_representation_and_disconnect(self):
        self.catalog[ROOT] = [row(number) for number in range(100, 300)]
        first = self.propfind()
        second = self.propfind()
        self.assertIs(first.body, second.body)
        self.assertEqual(second.entry_count, 201)
        self.assertEqual(self.propfind('/Phone/item-299', depth='0').status, 207)
        malformed = self.propfind(body=b'<invalid')
        self.assertEqual(malformed.status, 400)
        self.assertEqual(self.dispatched, [ROOT])
        self.device.stop_admission(StopReason.USB_LOST)
        self.assertEqual(self.propfind().status, 503)
        self.assertFalse(self.device._pages or self.device._nodes or self.device._dav_response)
        with self.assertRaises(Failure):
            second.validate()

    def test_mutations_target_parents_and_moved_subtree(self):
        self.device.fixture_mutations = True
        first, second = self.device.children(self.phone).entries
        self.device.children(first)
        self.device.children(second)
        self.device._rpc('put', parent=50, name='new', size=42)
        self.assertEqual(self.device.children(first).entries[-1].size, 42)
        self.assertEqual(self.dispatched, [ROOT, 50, 60])
        self.device._rpc('move', parent=ROOT, handle=50, destination=60)
        self.assertIsNone(self.device._cached_page(ROOT))
        self.assertIsNone(self.device._cached_page(60))
        self.assertNotIn(50, self.device._pages)
        self.device.children(self.phone)
        self.device.children(second)
        self.assertEqual(self.dispatched, [ROOT, 50, 60, ROOT, 60])

    def test_streamed_directory_serves_exact_spooled_length_and_name_lookup(self):
        self.device._stream_listings = True
        source = [row(i) for i in range(100, 300)]
        source[-1] = row(299, name='Café & <tag>')
        def stream(device, method, listing_batch, **request):
            for number, start in enumerate(range(0, len(source), 128)):
                listing_batch(dict(sequence=number, directory=ROOT, generation='fixture',
                                   rows=source[start:start + 128]))
            return dict(directory=ROOT, streamCount=len(source))
        self.native.stop()
        with patch.object(GuardedUSBDevice, '_rpc', autospec=True, side_effect=stream) as native:
            response = self.propfind()
            self.assertEqual(response.entry_count, 201)
            self.assertIsNotNone(response.body_file)
            self.addCleanup(response.body_file.close)
            sink = Mock()
            sink.write.side_effect = lambda data: len(data)
            result = send(self.handler, response, sink)
            self.assertTrue(result.complete)
            self.assertEqual(result.sent, response.body_length)
            xml = b''.join(bytes(call.args[0]) for call in sink.write.call_args_list[1:])
            from xml.etree import ElementTree
            self.assertEqual(len(ElementTree.fromstring(xml)), 201)
            self.assertIn(b'<![CDATA[/Phone/Caf%C3%A9%20%26%20%3Ctag%3E]]>', xml)
            self.assertIn('Café &amp; &lt;tag&gt;'.encode(), xml)
            self.assertEqual(self.propfind('/Phone/Caf%C3%A9%20%26%20%3Ctag%3E', depth='0').status, 207)
            # Finder interleaves collection stats with full listings.
            stat = self.propfind(depth='0')
            self.addCleanup(stat.body_file.close)
            self.assertEqual((stat.status, stat.entry_count), (207, 1))
            self.assertIs(self.propfind().body_file, response.body_file)
            native.assert_called_once()
            cancelled = Cancel()
            cancelled.cancel()
            self.assertFalse(send(self.handler, response, Mock(), cancel=cancelled).complete)

    def test_spooled_quota_refresh_and_expiry_reuse_the_verified_directory(self):
        self.device._stream_listings = True
        self.device._volume_sample = self.now - 44

        def stream(device, method, listing_batch, **request):
            listing_batch(dict(sequence=0, directory=ROOT, generation='fixture',
                               rows=[row(i) for i in range(100, 228)]))
            return dict(directory=ROOT, streamCount=128)

        self.native.stop()
        with patch.object(GuardedUSBDevice, '_rpc', autospec=True, side_effect=stream) as native:
            for free, expected in [(500, '500'), (400, '400'), (400, None)]:
                if expected is None:
                    self.now += 2  # Volume sample expired, directory still fresh.
                self.device._volumes = (dict(primary=True, total=1000, free=free),)
                response = self.propfind()
                self.addCleanup(response.body_file.close)
                response.body_file.seek(0)
                root = ET.fromstring(response.body_file.read())
                self.assertEqual(root[0].findtext('.//{DAV:}quota-available-bytes'), expected)
            native.assert_called_once()

    def test_concurrent_streamed_listings_share_one_verified_snapshot(self):
        self.device._stream_listings = True
        entered, release, waiting = Event(), Event(), Event()
        source = [row(i) for i in range(100, 228)]

        def stream(device, method, listing_batch, **request):
            listing_batch(dict(sequence=0, directory=ROOT, generation='fixture', rows=source))
            entered.set()
            if not release.wait(2):
                raise AssertionError('fixture listing did not resume')
            return dict(directory=ROOT, streamCount=len(source))

        self.native.stop()
        with patch.object(GuardedUSBDevice, '_rpc', autospec=True, side_effect=stream) as native:
            with ThreadPoolExecutor(max_workers=2) as pool:
                leader = pool.submit(self.propfind)
                self.assertTrue(entered.wait(1))
                pending = self.device._pending[ROOT]
                result = pending.result

                def join(*args, **kwargs):
                    waiting.set()
                    return result(*args, **kwargs)

                with patch.object(pending, 'result', side_effect=join):
                    follower = pool.submit(self.propfind)
                    try:
                        self.assertTrue(waiting.wait(1))
                    finally:
                        release.set()
                    first, second = leader.result(), follower.result()
            self.assertEqual((first.entry_count, second.entry_count), (129, 129))
            self.assertIs(first.body_file, second.body_file)
            self.addCleanup(first.body_file.close)
            native.assert_called_once()

    def test_streamed_incomplete_or_cancelled_list_never_publishes(self):
        self.device._stream_listings = True
        cancel = Cancel()
        def stream(device, method, listing_batch, **request):
            listing_batch(dict(sequence=0, directory=ROOT, generation='fixture', rows=[row(100)]))
            return dict(directory=ROOT, streamCount=2)
        self.native.stop()
        with patch.object(GuardedUSBDevice, '_rpc', autospec=True, side_effect=stream):
            self.assertEqual(self.propfind().status, 502)
            self.assertNotIn(ROOT, self.device._pages)
            cancel.cancel()
            request = Request('PROPFIND', '/Phone/', {'authorization': AUTH, 'depth': '1'})
            self.assertEqual(self.handler.handle(request, cancel).status, 503)
            self.assertNotIn(ROOT, self.device._pages)

    def test_streamed_sequence_gap_and_duplicate_handle_fail_closed(self):
        self.device._stream_listings = True
        self.native.stop()
        for sequence, rows in ((1, [row(100)]), (0, [row(100), row(100)])):
            with self.subTest(sequence=sequence):
                def stream(device, method, listing_batch, **request):
                    listing_batch(dict(sequence=sequence, directory=ROOT, generation='fixture', rows=rows))
                    return dict(directory=ROOT, streamCount=len(rows))

                with patch.object(GuardedUSBDevice, '_rpc', autospec=True, side_effect=stream):
                    self.assertEqual(self.propfind().status, 502)
                    self.assertNotIn(ROOT, self.device._pages)

    def test_disk_full_before_serialization_sends_no_success(self):
        self.device._stream_listings = True
        source = [row(i) for i in range(100, 228)]

        def stream(device, method, listing_batch, **request):
            listing_batch(dict(sequence=0, directory=ROOT, generation='fixture', rows=source))
            return dict(directory=ROOT, streamCount=len(source))

        self.native.stop()
        with patch.object(GuardedUSBDevice, '_rpc', autospec=True, side_effect=stream), patch(
                'finder_personal_service.TemporaryFile', side_effect=OSError('disk full')):
            response = self.propfind()
        self.assertEqual(response.status, 507)
        self.assertIsNone(response.body_file)
        self.assertFalse(response.body)

    def test_response_budget_failure_retains_verified_index(self):
        from directory_spool import DISK_RESERVE
        self.device._stream_listings = True
        source = [row(i) for i in range(100, 228)]

        def stream(device, method, listing_batch, **request):
            listing_batch(dict(sequence=0, directory=ROOT, generation='fixture', rows=source))
            return dict(directory=ROOT, streamCount=len(source))

        self.native.stop()
        with patch.object(GuardedUSBDevice, '_rpc', autospec=True, side_effect=stream) as native:
            prepared = self.propfind(depth='0')
            self.assertEqual(prepared.status, 207)
            self.addCleanup(prepared.body_file.close)
            with patch('finder_personal_service.shutil.disk_usage', return_value=Mock(free=DISK_RESERVE + 1)):
                refused = self.propfind()
            self.assertEqual(refused.status, 507)
            self.assertIsNone(refused.body_file)
            self.assertFalse(refused.body)
            self.assertEqual(self.propfind('/Phone/item-100', depth='0').status, 207)
            native.assert_called_once()

    def test_spooled_appledouble_property_keeps_404_and_shared_namespace(self):
        from xml.etree import ElementTree
        self.device._stream_listings = True
        source = [row(i) for i in range(100, 228)]
        apple = 'http://www.apple.com/webdav_fs/props/'

        def stream(device, method, listing_batch, **request):
            listing_batch(dict(sequence=0, directory=ROOT, generation='fixture', rows=source))
            return dict(directory=ROOT, streamCount=len(source))

        self.native.stop()
        with patch.object(GuardedUSBDevice, '_rpc', autospec=True, side_effect=stream):
            body = f'<D:propfind xmlns:D="DAV:" xmlns:A="{apple}"><D:prop><A:appledoubleheader/></D:prop></D:propfind>'
            response = self.propfind(body=body.encode())
        self.addCleanup(response.body_file.close)
        response.body_file.seek(0)
        xml = response.body_file.read()
        namespace = f'xmlns:ns1="{apple}"'.encode()
        self.assertEqual(xml.count(namespace), 1)
        rows = ElementTree.fromstring(xml)
        self.assertEqual(len(rows), 129)
        for item in rows:
            propstat = item.find('{DAV:}propstat')
            self.assertEqual(propstat.findtext('{DAV:}status'), 'HTTP/1.1 404 Not Found')
            self.assertIsNotNone(propstat.find(f'{{DAV:}}prop/{{{apple}}}appledoubleheader'))

    def test_lru_bounds_retained_rows(self):
        self.device.cache_row_limit = 3
        first, second = self.device.children(self.phone).entries
        self.device.children(first)
        self.device.children(self.phone)
        self.device.children(second)
        self.assertEqual(list(self.device._pages), [ROOT, 60])
        self.assertEqual(self.device._row_count, 3)
        self.assertNotIn(101, self.device._nodes)
