"""HTTP contract tests with real SQLite and a deterministic OCR substitute."""
import base64
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Thread
from time import monotonic, sleep
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import batch_service
from server import make_server


def document(document_id, complete=True):
    return {
        'document_id': document_id,
        'type': 'certificate_11',
        'complete': complete,
        'fields': {'series': '01', 'number': '12345', 'region_code': '78'},
        'files': [{'name': f'{document_id}.pdf',
                   'data': base64.b64encode(b'%PDF-1.4\nsynthetic fixture').decode()}],
    }


class BatchApiTest(unittest.TestCase):
    def setUp(self):
        self.storage = TemporaryDirectory()
        self.addCleanup(self.storage.cleanup)
        self.ocr_calls = []
        self.start_server()
        self.addCleanup(self.stop_server)

    def start_server(self):
        self.server = make_server(0, Path(self.storage.name), api_key='test-key')
        self.server.batches.lk_processor = self.recognize
        self.server.batches.processor = lambda files, kind: {'auto_document_verified': True}
        self.address = f'http://127.0.0.1:{self.server.server_port}'
        self.thread = Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.01})
        self.thread.start()

    def stop_server(self):
        self.server.shutdown()
        self.thread.join(timeout=5)
        self.server.server_close()

    def recognize(self, files, full):
        self.ocr_calls.append(([name for name, _ in files], full))
        return {'type': 'certificate_11', 'fields': {'average_grade': '4.33'},
                'issues': {}, 'cacheable': True}

    def request(self, path, *, body=None, key=None, mime='application/json'):
        headers = {'Authorization': 'Bearer test-key'}
        if body is not None:
            headers['Content-Type'] = mime
        if key is not None:
            headers['Idempotency-Key'] = key
        request = Request(self.address + path, data=body, headers=headers)
        try:
            response = urlopen(request, timeout=8)
        except HTTPError as error:
            response = error
        with response:
            return response.code, response.headers, json.load(response)

    def submit(self, key=None, docs=None, *, reverse_keys=False):
        body = {'applicant_id': 'example-applicant',
                'documents': docs if docs is not None else [document('sample')]}
        return self.request('/api/v1/batches', key=key,
                            body=json.dumps(body, sort_keys=reverse_keys).encode())

    def settled(self, result):
        deadline = monotonic() + 5
        while monotonic() < deadline:
            code, _, current = self.request(result['results_url'])
            self.assertEqual(code, 200, current)
            if current['status'] not in ('processing', 'interrupted'):
                return current
            sleep(0.01)
        self.fail('Batch did not settle')

    def test_simultaneous_requests_create_one_batch(self):
        # Force both requests through initial lookup and staging before accepting either.
        barrier = Barrier(2, timeout=5)
        stage = batch_service.stage_submission

        def stage_together(data, path):
            result = stage(data, path)
            barrier.wait()
            return result

        with patch.object(batch_service, 'stage_submission', side_effect=stage_together):
            with ThreadPoolExecutor(max_workers=2) as executor:
                results = list(executor.map(lambda _: self.submit('same-key'), range(2)))
        (status1, headers1, first), (status2, headers2, second) = results
        self.assertEqual((status1, status2), (202, 202), results)
        self.assertEqual(first['batch_id'], second['batch_id'])
        self.assertEqual(headers1['Location'], headers2['Location'])
        self.assertEqual(self.settled(first)['documents'][0]['status'], 'ready')
        self.assertEqual(len(self.ocr_calls), 1)

    def test_json_order_does_not_change_idempotency(self):
        first = self.submit('order')[2]
        code, _, retry = self.submit('order', reverse_keys=True)
        self.assertEqual(code, 202)
        self.assertEqual(first['batch_id'], retry['batch_id'])

    def test_changed_request_conflicts_but_new_key_is_accepted(self):
        first = self.submit('edition-1')[2]
        changed = [document('sample', complete=False)]
        self.assertEqual(self.submit('edition-1', changed)[0], 409)
        code, _, second = self.submit('edition-2', changed)
        self.assertEqual(code, 202)
        self.assertNotEqual(first['batch_id'], second['batch_id'])

    def test_replay_survives_server_restart(self):
        first = self.settled(self.submit('persistent')[2])
        self.stop_server()
        self.start_server()
        code, headers, retry = self.submit('persistent')
        self.assertEqual(code, 202)
        self.assertEqual(headers['Location'], first['results_url'])
        self.assertEqual(retry['batch_id'], first['batch_id'])
        self.assertEqual(retry['status'], 'completed')

    def test_manual_review_does_not_block_next_document(self):
        _, _, first = self.submit('mixed', [document('incomplete', False), document('complete')])
        result = self.settled(first)
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['counts']['review'], 1)
        self.assertEqual(result['counts']['ready'], 1)
        manual, ready = result['documents']
        self.assertEqual(manual['status'], 'review')
        self.assertEqual(manual['fields_to_fill'], {})
        self.assertEqual(ready['fields_to_fill']['average_grade'], '4.33')
        self.assertEqual(self.ocr_calls, [(['complete.pdf'], True)])

    def test_optional_header_preserves_existing_clients(self):
        status1, _, first = self.submit()
        status2, _, second = self.submit()
        self.assertEqual((status1, status2), (202, 202))
        self.assertNotEqual(first['batch_id'], second['batch_id'])

    def test_invalid_header_is_rejected(self):
        for key in ('', 'two words', 'x' * 129):
            with self.subTest(key=key):
                self.assertEqual(self.submit(key)[0], 400)

    def test_raw_file_is_idempotent_too(self):
        path = '/api/v1/batches'
        params = {'key': 'raw', 'mime': 'application/pdf'}
        code, _, first = self.request(path, body=b'%PDF-1.4\nfixture', **params)
        self.assertEqual(code, 202, first)
        code, _, retry = self.request(path, body=b'%PDF-1.4\nfixture', **params)
        self.assertEqual(code, 202, retry)
        self.assertEqual(first['batch_id'], retry['batch_id'])
        self.assertEqual(self.request(path, body=b'%PDF-1.4\nchanged', **params)[0], 409)
