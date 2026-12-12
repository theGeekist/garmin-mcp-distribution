import unittest
from unittest.mock import patch
from scripts.public_e2e import AuditError, Client, CONTRACT, DEDICATED_ROUTES, Forms, shape
import json


class PublicAuditHarness(unittest.TestCase):
    def test_reviewed_surface_and_provenance(self):
        self.assertEqual(len(CONTRACT),55)
        self.assertEqual(len(DEDICATED_ROUTES),23)
        self.assertTrue(all(n.startswith('garmin_') for n in CONTRACT))
        self.assertEqual(sum(v['evidence']=='live_owner_context' for v in CONTRACT.values()),45)
        self.assertEqual(CONTRACT['garmin_get_daily_health']['fields']['data'],'object')
        self.assertEqual(CONTRACT['garmin_list_activities']['fields']['data'],'array')
        self.assertEqual(CONTRACT['garmin_list_workouts']['fields']['workouts'],'array')

    def test_login_form_is_bound_to_expected_origin(self):
        html='<form action="/auth/garmin"><input name="csrf" value="abc&amp;def"><input name="transaction" value="test"></form>'
        self.assertEqual(Forms(html).at('/auth/garmin'),{'csrf':'abc&def','transaction':'test'})
        with self.assertRaises(AuditError):
            Forms(html.replace('/auth/garmin','https://other.invalid/auth/garmin')).at('/auth/garmin')

    def test_types_distinguish_null_boolean_and_number(self):
        self.assertEqual([shape(v) for v in (None,False,0,[],{},'')],['null','boolean','number','array','object','string'])

    def test_schema_acceptance_alone_cannot_certify_success(self):
        c=Client();name='garmin_list_workouts'
        c.catalog[name]={'inputSchema':{'type':'object'},'outputSchema':{'type':'object'}}
        with patch.object(c,'rpc',return_value={'structuredContent':{'ok':True},'content':[{'type':'text','text':'{"ok":true}'}]}):
            with self.assertRaises(AuditError):c.call('list_workouts')
        self.assertEqual(c.results[-1]['status'],'failed')

    def test_owner_leak_is_rejected_even_if_advertised_schema_permits_it(self):
        c=Client();name='garmin_list_workouts'
        c.catalog[name]={'inputSchema':{'type':'object'},'outputSchema':{'type':'object'}}
        with patch.object(c,'rpc',return_value={'structuredContent':{'ok':True,'workouts':[],'ownerTelemetry':{}},'content':[{'type':'text','text':'{"ok":true,"workouts":[]}'}]}):
            with self.assertRaises(AuditError):c.call('list_workouts')

    def test_empty_real_workout_list_is_valid(self):
        c=Client();name='garmin_list_workouts'
        c.catalog[name]={'inputSchema':{'type':'object'},'outputSchema':{'type':'object'}}
        with patch.object(c,'rpc',return_value={'structuredContent':{'ok':True,'workouts':[]},'content':[{'type':'text','text':'{"ok":true,"workouts":[]}'}]}),patch('scripts.public_e2e.time.sleep'):
            self.assertEqual(c.call('list_workouts')['workouts'],[])
        self.assertEqual(c.results[-1]['status'],'passed')

    def test_text_fallback_must_match_structured_result(self):
        c=Client();name='garmin_list_workouts'
        c.catalog[name]={'inputSchema':{'type':'object'},'outputSchema':{'type':'object'}}
        with patch.object(c,'rpc',return_value={'structuredContent':{'ok':True,'workouts':[]},'content':[{'type':'text','text':'{"ok":true}'}]}):
            with self.assertRaises(AuditError):c.call('list_workouts')

    def test_wrong_route_payload_type_is_not_a_pass(self):
        c=Client();name='garmin_get_steps_history'
        c.catalog[name]={'inputSchema':{'type':'object'},'outputSchema':{'type':'object'}}
        body={'ok':True,'data':{'synthetic':True}}
        with patch.object(c,'rpc',return_value={'structuredContent':body,'content':[{'type':'text','text':json.dumps(body)}]}):
            with self.assertRaises(AuditError):c.call('get_steps_history')
