"""Exercise actual authenticated ADB and Hybrid dispatch without a USB device."""
from io import BytesIO
import unittest
from unittest.mock import Mock, patch

from adb_finder import ReadOnlyADBHandler
from adb_upload_trial import UploadTrialHandler
from finder_personal_service import reject_legacy_deletion
from hybrid_upload_trial import HybridUploadTrialHandler
from webdav import Failure


class SourceIdentityTests(unittest.TestCase):
    def test_stale_launchers_cannot_enable_path_deletion(self):
        reject_legacy_deletion({})
        for key in ('MOUNTORA_ADB_DELETE_TRIAL', 'MOUNTORA_MTP_DELETE_ADB'):
            for value in ('', '1', '/fixture/adb'):
                with self.subTest(key=key, value=value), self.assertRaises(Failure) as error:
                    reject_legacy_deletion({key: value})
                self.assertEqual(error.exception.status, 403)

    def test_unsupported_mutations_never_reach_a_transport(self):
        host = '127.0.0.1:18765'
        auth = 'Basic fixture'
        for handler_type in (ReadOnlyADBHandler, UploadTrialHandler, HybridUploadTrialHandler):
            device, adb = Mock(), Mock()
            options = {'adb_device': adb} if handler_type is HybridUploadTrialHandler else {}
            with patch.object(handler_type, '_new_journal', create=True) as journal:
                journal.return_value.load.return_value = {}
                handler = handler_type(device, authorization=auth, authority=host, **options)
            device.reset_mock()
            adb.reset_mock()
            for method, destination in [('DELETE', ''), ('MOVE', 'Download/renamed.bin'),
                                        ('MOVE', 'Other/existing.bin')]:
                for overwrite in ('T', 'F'):
                    with self.subTest(handler=handler_type.__name__, method=method,
                                      destination=destination, overwrite=overwrite):
                        head = (f'{method} /Phone/Download/file.bin HTTP/1.1\r\nHost: {host}\r\n'
                                f'Authorization: {auth}\r\nContent-Length: 0\r\n')
                        if destination:
                            head += f'Destination: http://{host}/Phone/{destination}\r\nOverwrite: {overwrite}\r\n'
                        with self.assertRaises(Failure) as error:
                            handler.dispatch(BytesIO((head + '\r\n').encode()))
                        self.assertEqual(error.exception.status, 403)
            self.assertEqual(device.mock_calls, [])
            self.assertEqual(adb.mock_calls, [])
