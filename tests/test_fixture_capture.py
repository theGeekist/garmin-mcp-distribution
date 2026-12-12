import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from scripts.fixture_capture import Recorder,sanitise

class CaptureTests(unittest.TestCase):
    def test_record_success_error_and_deduplicate(self):
        with TemporaryDirectory() as tmp:
            p=Path(tmp)/'fixtures.json';r=Recorder(p);r.scope='read_only'
            body={'ok':True,'data':[{'name':'PRIVATE NAME','distance':1234,'email':'someone@example.test','12345678-1234-1234-1234-123456789012':'token'}, {'name':'OTHER','distance':9876}, None]}
            result={'structuredContent':body,'content':[{'type':'text','text':json.dumps(body)}]}
            for _ in range(2):r.record('garmin_get_activity',{'activityId':'12345'},result,wire={'httpStatus':200})
            r.record('garmin_get_activity',{}, {'isError':True,'structuredContent':{'ok':False,'code':'GARMIN_REQUEST_FAILED','message':'private error'}})
            raw=p.read_text();data=json.loads(raw);self.assertEqual(len(data['cases']),2)
            for secret in ['PRIVATE NAME','someone@example.test','12345','private error','9876']:
                self.assertNotIn(secret,raw)
            self.assertIn('GARMIN_REQUEST_FAILED',raw)
            self.assertIsNone(data['cases'][0]['response']['structuredContent']['data'][-1])
            self.assertTrue(data['cases'][0]['response']['structuredContent']['ok'])
            self.assertFalse(data['cases'][1]['response']['structuredContent']['ok'])
    def test_preserves_array_variants_and_nulls(self):
        self.assertEqual(sanitise([{'x':1},{'x':2},{'x':None},[]]),[{'x':0},{'x':None},[]])
    def test_no_capture_path_no_write(self):
        Recorder().record('garmin_data_catalog',{}, {})

    def test_request_receipt_retains_only_safe_correlation_headers(self):
        with TemporaryDirectory() as tmp:
            p=Path(tmp)/'fixtures.json';r=Recorder(p)
            row=r.receipt('POST','/auth/garmin?secret=private',400,{'CF-Ray':'1234567890abcdef-SIN','X-Geekist-Request-Id':'12345678-1234-1234-1234-123456789012','Set-Cookie':'secret-cookie'},'2026-12-12T09:00:00Z')
            self.assertEqual(row['cfRay'],'1234567890abcdef-SIN')
            self.assertEqual(row['requestId'],'12345678-1234-1234-1234-123456789012')
            self.assertEqual(row['path'],'/auth/garmin')
            self.assertNotIn('secret-cookie',p.read_text())
            self.assertNotIn('secret=private',p.read_text())
            self.assertEqual(json.loads(p.read_text())['requestReceipts'][0]['httpStatus'],400)
